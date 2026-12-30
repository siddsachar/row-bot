"""C5: every ``row-bot`` command a page shows is one the CLI has, with options it takes.

The CLI is every ``add_parser`` and ``add_argument`` in ``src/row_bot`` (the launcher, ``row-bot access``,
``row-bot run``, ``row-bot plugins``), read without running it. A command is ``row-bot`` at the start of a
command line or inline code, or after ``docker exec … <container>``; its words must be subcommands the
CLI defines in that order, and each ``--option`` on its line one the CLI takes.
"""

from __future__ import annotations

import ast
import re
from functools import lru_cache

from scripts.docs.drift.common import SERVER_ROOT, Finding, pages

CHECK = "cli"
FENCE = re.compile(r"^(```|~~~)[^\n]*\n(.*?)^\1", re.S | re.M)
INLINE = re.compile(r"`([^`\n]+)`")
START = re.compile(
    r"(?:^|[;&|]\s*|\bexec\s+(?:-\S+\s+)*\S+\s+)(?:\$\s+)?(?:sudo\s+)?(?:uv run\s+)?row-bot(?=\s|$)", re.M
)


@lru_cache(maxsize=1)
def cli() -> tuple[dict[str, set[str]], set[str]]:
    """The subcommands under each parent (``""`` for the top), and every option."""

    children: dict[str, set[str]] = {}
    options: set[str] = set()
    for path in sorted(SERVER_ROOT.rglob("*.py")):
        text = path.read_text(encoding="utf-8", errors="replace")
        if "add_parser" not in text and "add_argument" not in text:
            continue
        for scope in _scopes(ast.parse(text)):
            _read_scope(scope, children, options)
    return children, options


def _scopes(tree: ast.Module) -> list[ast.AST]:
    """The module and each function: a parser variable's name means one thing inside one of them."""

    return [tree] + [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _own_nodes(scope: ast.AST) -> list[ast.AST]:
    """The nodes of a scope, not those of the functions inside it."""

    found, todo = [], list(ast.iter_child_nodes(scope))
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        found.append(node)
        todo.extend(ast.iter_child_nodes(node))
    return found


def _read_scope(scope: ast.AST, children: dict[str, set[str]], options: set[str]) -> None:
    nodes = _own_nodes(scope)
    # Which command a parser variable is, and which command a subparsers variable adds to.
    parser_of: dict[str, str] = {}
    adds_to: dict[str, str] = {}
    assigns = [node for node in nodes if isinstance(node, ast.Assign) and len(node.targets) == 1
               and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Call)
               and isinstance(node.value.func, ast.Attribute)]
    for node in assigns:
        call = node.value
        if call.func.attr == "add_parser" and call.args[:1] and isinstance(call.args[0], ast.Constant):
            parser_of[node.targets[0].id] = str(call.args[0].value)
    for node in assigns:
        call = node.value
        if call.func.attr == "add_subparsers" and isinstance(call.func.value, ast.Name):
            adds_to[node.targets[0].id] = parser_of.get(call.func.value.id, "")
    for node in nodes:
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args):
            continue
        first = node.args[0]
        if node.func.attr == "add_parser" and isinstance(first, ast.Constant) and isinstance(first.value, str):
            children.setdefault(first.value, set())
            names = [first.value]
            for keyword in node.keywords:
                if keyword.arg == "aliases" and isinstance(keyword.value, (ast.List, ast.Tuple)):
                    names += [item.value for item in keyword.value.elts if isinstance(item, ast.Constant)]
            receiver = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
            children.setdefault(adds_to.get(receiver, ""), set()).update(names)
        elif node.func.attr == "add_argument":
            options.update(
                arg.value for arg in node.args if isinstance(arg, ast.Constant) and str(arg.value).startswith("-")
            )


def _commands(raw: str) -> list[tuple[int, str]]:
    """Each command line that runs ``row-bot`` in a page's code, with its offset."""

    spans = [(match.start(2), match.group(2)) for match in FENCE.finditer(raw)]
    spans += [(match.start(1), match.group(1)) for match in INLINE.finditer(FENCE.sub(lambda m: " " * len(m.group(0)), raw))]
    found = []
    for offset, code in spans:
        code = re.sub(r"\\\n\s*", " ", code)
        for match in START.finditer(code):
            line = code[match.end():].split("\n", 1)[0]
            found.append((offset + match.start(), "row-bot" + re.split(r"[;&|`#]", line, maxsplit=1)[0]))
    return found


def problems(command: str) -> list[str]:
    """What the CLI doesn't have in this command line."""

    children, options = cli()
    words = command.split()[1:]
    wrong = []
    known = set(children.get("", set()))
    position = 0
    while position < len(words) and not words[position].startswith("-"):
        word = words[position]
        if word.startswith(("<", "$", '"', "'")) or not known:
            break
        if word not in known:
            wrong.append(f"row-bot {' '.join(words[:position + 1])}")
            break
        known = children.get(word, set())
        position += 1
    for word in words:
        option = word.split("=", 1)[0]
        if re.fullmatch(r"--?[a-z][\w-]*", option) and option not in options:
            wrong.append(option)
    return wrong


def check() -> list[Finding]:
    findings = []
    for page in pages():
        for offset, command in _commands(page.raw):
            for wrong in problems(command):
                line = page.raw.count("\n", 0, offset) + 1
                findings.append(Finding(CHECK, page.rel, line, wrong, "the CLI has no such command or option"))
    return findings
