"""Browser specs a pull request may break that the per-PR browser smoke doesn't run.

A spec finds what it checks by its words: ``getByRole('link', { name: 'Open Settings › Privacy' })``.
When a change takes such words out of the client, a spec only the nightly runs can break a day later
(#1787 renamed that link; the nightly's settings-routes spec failed). So the smoke also runs those specs:
each that names, word for word, a string the change removed from the client and that the client no longer
has anywhere. Every spec it adds is logged with the words that brought it in.

The words are a change's quoted strings and its JSX text: what sits between ``>`` and ``<`` on a line, or a
line of text alone between tags, as Prettier writes it. Words a spec builds at run time (a template string,
a regular expression) aren't matched, nor JSX text spread over several lines.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

# More than this, and the smoke lists them instead of running them all.
CAP = 6

CLIENT = "frontend/src"
SPECS = "frontend/tests/browser"

_STRING = re.compile(r"""'((?:[^'\\\n]|\\.){3,200})'|"((?:[^"\\\n]|\\.){3,200})\"""")
# Where a spec names what it looks for: a role's name, a label, its text.
_LOOKED_FOR = re.compile(
    r"""(?:\bname\s*:\s*|\b(?:getByText|getByLabel|getByPlaceholder|getByTitle|toHaveText|toContainText)\(\s*)"""
    r"""(?:'((?:[^'\\\n]|\\.)+)'|"((?:[^"\\\n]|\\.)+)")"""
)
_FILE = re.compile(r"^diff --git a/(\S+) b/(\S+)$")
# JSX text: between ">" and "<" on one line, or a line of words alone (no code around them).
_BETWEEN_TAGS = re.compile(r">([^<>{}]{3,200})<")
_KEYWORDS = frozenset({"import", "export", "from", "return", "const", "let", "var", "type", "interface",
                       "function", "if", "else", "case", "await", "async", "throw", "new", "typeof"})
_TEXT_LINE = re.compile(r"^[^\W\d_][^{}<>;=()\[\]`|&]{2,199}$")


@dataclass(frozen=True)
class Added:
    """A spec the smoke runs for this change, and the words it looks for that the change removed."""

    spec: str
    words: str


def _unescape(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text)


def _client_source(path: str) -> bool:
    return path.startswith(f"{CLIENT}/") and path.endswith((".ts", ".tsx")) and ".test." not in path


def _strings(line: str) -> set[str]:
    """The words a line of the client's code holds: its quoted strings and its JSX text."""

    words = {_unescape(single or double) for single, double in _STRING.findall(line)}
    words |= {text.strip() for text in _BETWEEN_TAGS.findall(line) if len(text.strip()) >= 3}
    if (_TEXT_LINE.match(alone := line.strip()) and not alone.endswith((",", ":"))
            and alone.split()[0] not in _KEYWORDS):
        words.add(alone)
    return words


def removed_words(diff: str, client: str) -> set[str]:
    """Strings the diff takes out of the client's code, not put back by it and found nowhere in *client*."""

    removed: set[str] = set()
    added: set[str] = set()
    source = False
    for line in diff.splitlines():
        if header := _FILE.match(line):
            source = _client_source(header.group(2)) or _client_source(header.group(1))
        elif not source or line.startswith(("---", "+++")):
            continue
        elif line.startswith("-"):
            removed |= _strings(line[1:])
        elif line.startswith("+"):
            added |= _strings(line[1:])
    return {words for words in removed - added if words not in client}


def affected_specs(diff: str, client: str, specs: dict[str, str], running: set[str]) -> list[Added]:
    """The specs outside *running* that look for words *diff* removed from the client, in name order.

    *specs* maps a spec's name (``settings-routes``) to its text; *client* is the client's code now.
    """

    gone = removed_words(diff, client)
    found: list[Added] = []
    for name in sorted(set(specs) - running):
        looked_for = {_unescape(single or double) for single, double in _LOOKED_FOR.findall(specs[name])}
        if hits := sorted(looked_for & gone):
            found.append(Added(name, hits[0]))
    return found


def _client_now(root: Path) -> str:
    return "\n".join(path.read_text(encoding="utf-8", errors="replace")
                     for path in sorted((root / CLIENT).rglob("*.ts*"))
                     if _client_source(path.relative_to(root).as_posix()))


def _specs_now(root: Path) -> dict[str, str]:
    return {path.name.removesuffix(".spec.ts"): path.read_text(encoding="utf-8", errors="replace")
            for path in sorted((root / SPECS).glob("*.spec.ts"))}


def select(base: str, root: Path, running: tuple[str, ...]) -> tuple[tuple[str, ...], list[str]]:
    """The specs to add to the smoke for the change from *base* to HEAD, and what to log about them.

    Over :data:`CAP` none is added: they're listed for the author to run. A diff that can't be read adds none.
    """

    result = subprocess.run(["git", "diff", base, "HEAD", "--", CLIENT], cwd=root, capture_output=True,
                            text=True, encoding="utf-8", errors="replace", check=False)
    if result.returncode != 0:
        return (), [f"browser-smoke: no specs added; git couldn't compare {base} with HEAD: "
                    f"{result.stderr.strip()[:200]}"]
    return plan(affected_specs(result.stdout, _client_now(root), _specs_now(root), set(running)))


def plan(found: list[Added]) -> tuple[tuple[str, ...], list[str]]:
    """The specs to add and the lines that say why; over :data:`CAP`, none added and all listed."""

    if not found:
        return (), []
    if len(found) > CAP:
        return (), [f"browser-smoke: {len(found)} specs look for words this change removed, more than the "
                    f"{CAP} it adds; run them yourself:"] + [f"  {item.spec} (it looks for {item.words!r})"
                                                             for item in found]
    return tuple(item.spec for item in found), [
        f"browser-smoke: added {item.spec} because the change removed {item.words!r}" for item in found]
