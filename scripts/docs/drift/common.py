"""What the drift checks share: the pages, the app's text and the shape of a finding."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DOCS_ROOT = ROOT / "docs-site" / "docs"
CLIENT_ROOT = ROOT / "frontend" / "src"
SERVER_ROOT = ROOT / "src" / "row_bot"
# Row-Bot's own pages outside the app: the Railway sign-up relay and row-bot.ai/railway.
RELAY_ROOTS = (ROOT / "services" / "railway-relay" / "src", ROOT / "docs" / "railway")
# Generated from the code at publish; their drift is generate_mdx.py --check's.
GENERATED = DOCS_ROOT / "reference" / "generated"


@dataclass(frozen=True)
class Finding:
    check: str
    page: str  # docs-site/docs-relative, or a metadata file's repo path
    line: int
    text: str  # what is wrong, as the page writes it (the baseline matches on it)
    hint: str = ""

    def key(self) -> tuple[str, str, str]:
        return (self.check, self.page, self.text)

    def describe(self) -> str:
        where = f"{self.page}:{self.line}" if self.line else self.page
        return f"{where}: [{self.check}] {self.text}" + (f" ({self.hint})" if self.hint else "")


@dataclass(frozen=True)
class Page:
    path: Path
    rel: str
    text: str  # the source, with code blocks and comments blanked (line numbers kept)
    raw: str

    def line_of(self, offset: int) -> int:
        return self.text.count("\n", 0, offset) + 1


def _blank(match: re.Match[str]) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def prose(raw: str) -> str:
    """The page without its fenced code, comments, imports and front matter, same length."""

    text = re.sub(r"\A---\n.*?\n---\n", _blank, raw, flags=re.S)
    text = re.sub(r"^(```|~~~).*?^\1[^\n]*$", _blank, text, flags=re.S | re.M)
    text = re.sub(r"\{/\*.*?\*/\}|<!--.*?-->", _blank, text, flags=re.S)
    return re.sub(r"^import .*$", _blank, text, flags=re.M)


@lru_cache(maxsize=1)
def pages() -> tuple[Page, ...]:
    found = []
    for path in sorted(DOCS_ROOT.rglob("*.md*")):
        if path.suffix not in {".md", ".mdx"} or GENERATED in path.parents:
            continue
        raw = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        found.append(Page(path, path.relative_to(DOCS_ROOT).as_posix(), prose(raw), raw))
    return tuple(found)


def normalise(text: str) -> str:
    """Curly quotes and escaped apostrophes as plain ones, so page and code compare."""

    return (
        text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
        .replace("\\'", "'").replace("&apos;", "'").replace("&quot;", '"').replace("&amp;", "&")
        .replace("&nbsp;", " ").replace("\u00a0", " ")
    )


def _read_tree(root: Path, suffixes: tuple[str, ...]) -> str:
    parts = []
    for path in sorted(root.rglob("*")):
        if path.suffix in suffixes and path.is_file() and ".test." not in path.name and "__pycache__" not in path.parts:
            parts.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


@lru_cache(maxsize=1)
def client_text() -> str:
    return normalise(_read_tree(CLIENT_ROOT, (".ts", ".tsx")))


@lru_cache(maxsize=1)
def app_text() -> str:
    """Everything Row-Bot can show: the client, the server's strings (catalogs, messages) and its Railway
    pages."""

    texts = [_read_tree(SERVER_ROOT, (".py", ".json", ".yaml", ".yml", ".md"))]
    texts += [_read_tree(root, (".js", ".ts", ".html")) for root in RELAY_ROOTS]
    return client_text() + "\n" + normalise("\n".join(texts))


# Quoted strings and JSX text, found apart so that one can't swallow the other.
QUOTED = re.compile(r"""'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"|`([^`\n]*)`""")
JSX_TEXT = re.compile(r"(?<![=\-])>\s*([^<>{}]+?)\s*(?=[<{])", re.S)


@lru_cache(maxsize=32)
def strings(text: str) -> frozenset[str]:
    """Every string and JSX text in this code, lowercased; also without a last "(…)", and its first
    sentence (a checkbox whose label goes on to explain itself)."""

    found: set[str] = set()
    values = [next(group for group in match.groups() if group is not None) for match in QUOTED.finditer(text)]
    values += [
        value for value in JSX_TEXT.findall(text) if len(value) < 400 and not re.search(r";|=>|&&|\|\||\)\s*$", value)
    ]
    for value in values:
        value = " ".join(value.split()).lower()
        if value:
            found.add(value)
            found.add(re.sub(r"\s*\([^()]*\)$", "", value))
            found.add(value.split(". ", 1)[0].rstrip("."))
    return frozenset(found)


def literal_in(text: str, label: str) -> bool:
    """Whether this code has the label as a whole string or JSX text (not only inside a longer one)."""

    return " ".join(normalise(label).split()).lower() in strings(text)


@lru_cache(maxsize=1)
def templates() -> tuple[tuple[re.Pattern[str], int], ...]:
    """Text the app fills in, as patterns: template strings (`Connect ${name}`), JSX text with values
    (`Get pairing code for {label}`) and Python f-strings, each with the length of its fixed words."""

    found: set[str] = set()
    found.update(
        body.replace("\\`", "").replace("`", "")
        for body in re.findall(r"`((?:[^`\\\n]|\\.)*\$\{(?:[^`\\\n]|\\.)*)`", client_text())
    )
    found.update(re.findall(r">\s*([^<>\n]*\{[^{}<>\n]+\}[^<>\n]*?)\s*<", client_text()))
    found.update(body for _quote, body in re.findall(r"""\bf(["'])([^"'\n]*\{[^"'\n]*)\1""", app_text()))
    patterns = []
    for body in found:
        pieces = [piece.strip() for piece in re.split(r"\$?\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", body)]
        fixed = sum(len(piece) for piece in pieces)
        if fixed < 4:
            continue  # nothing but placeholders: it would match anything
        patterns.append((re.compile(r"\s*(.+?)\s*".join(re.escape(piece) for piece in pieces), re.I), fixed))
    return tuple(patterns)


@lru_cache(maxsize=1)
def template_starts() -> frozenset[str]:
    """The fixed words a template starts with before its first value, when they are two words or more:
    a page may name a label by them ("Switch to" for `Switch to ${version}`)."""

    starts = set()
    for pattern, _fixed in templates():
        first = re.split(r"\\s\*\(\.\+\?\)\\s\*", pattern.pattern, maxsplit=1)
        if len(first) == 2 and first[0]:
            words = re.sub(r"\\(.)", r"\1", first[0]).lower()
            if len(words.split()) >= 2:
                starts.add(words)
    return frozenset(starts)


PLACEHOLDER = re.compile(r"(?<!\w)_[^_]+_(?!\w)|…|\.\.\.")


def app_shows(label: str) -> bool:
    """Whether the app shows this text: a whole string, or text it fills in.

    A `_placeholder_` or "…" in the label stands for what the app fills in. A label with a value the app
    filled in matches a template when the template's fixed words are at least half of it, or when the
    value is a name or phrase the app has ("Connect Discord" from `Connect ${name}`, "Addresses on this
    computer…" from `Addresses on ${place.name}…`, but not "Edit brief" from `Edit ${x}`).
    """

    label = re.sub(r"^\+\s+|\s*▾$", "", normalise(label).replace("`", "").strip())  # "+ Add", "New chat ▾"
    if not PLACEHOLDER.sub("", label).strip():
        return True
    text = app_text()
    if not PLACEHOLDER.search(label):
        if literal_in(text, label):
            return True
        for pattern, fixed in templates():
            match = pattern.fullmatch(label)
            if match and (fixed >= 0.5 * len(label) or all(_a_name(value) for value in match.groups())):
                return True
        return " ".join(label.split()).lower() in template_starts()
    filled = PLACEHOLDER.sub("X", label)
    if any(pattern.fullmatch(filled) for pattern, _fixed in templates()):
        return True
    # The fixed words around a placeholder, as the start or the end of a string the app has.
    pieces = [" ".join(piece.split()).lower() for piece in PLACEHOLDER.split(label) if piece.strip()]
    known = strings(text)
    return all(
        any(value.startswith(piece) or value.endswith(piece) for value in known if piece in value) for piece in pieces
    )


def _a_name(value: str) -> bool:
    """A value the app fills in: a capitalised name, or a phrase of two words or more, it has as a string."""

    value = value.strip()
    return bool(value) and (value[0].isupper() or " " in value) and literal_in(app_text(), value)
