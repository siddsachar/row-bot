"""C1: every "Settings › Page › Section" a page writes is a path the app shows.

The page is a label in the Settings list (``leafLabels`` in ``frontend/src/features/settings/model.ts``),
not an old name the app still redirects (Providers, Devices). What follows a page is one of that page's
searchable rows (``settingsRows``) or a label in the client files that draw that page: the files that
render one of its row anchors and what they import, two levels deep; a label may leave out its last
"(…)". A page whose rows are data (Apps, Storage, Models, Voice) also takes the names the app and its
catalogs give. A group may name its page ("Settings › System › Activity"). A label the app shows only on
another page is reported with where it is now.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from scripts.docs.drift.common import CLIENT_ROOT, Finding, app_text, literal_in, normalise, pages

CHECK = "settings-paths"
ARROW = re.compile(r"\bSettings\s*(›|->|→|&gt;)\s*")
LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
STEP = re.compile(r"\s*›\s*")
IMPORT = re.compile(r"""^import\b[^;]*?\bfrom\s+['"](\.{1,2}/[^'"]+)['"]""", re.M)
# Pages that list data (apps, providers and models): a name from the catalogs follows them.
DATA_PAGES = {"apps", "models", "voice", "storage"}


@lru_cache(maxsize=1)
def _settings() -> dict:
    from scripts.docs.collect_inventory import _settings_model

    return _settings_model()


@lru_cache(maxsize=1)
def model() -> tuple[dict[str, str], dict[str, set[str]]]:
    """The Settings pages by lowercase label (to their id), and each page's row labels."""

    leaves = {normalise(label).lower(): leaf for leaf, label in _settings()["labels"].items()}
    rows: dict[str, set[str]] = {}
    for row in _settings()["rows"]:
        rows.setdefault(row["leaf"], set()).add(normalise(row["label"]).lower())
    return leaves, rows


@lru_cache(maxsize=1)
def page_text() -> dict[str, str]:
    """The client text that draws each Settings page.

    A page's files are the components its branch in ``SettingRoute.tsx`` renders, the files that render
    one of its row anchors, and what those import, two levels deep.
    """

    anchors: dict[str, set[str]] = {}
    for row in _settings()["rows"]:
        anchors.setdefault(row["anchor"], set()).add(row["leaf"])
    texts: dict[Path, str] = {}
    drawn: dict[str, set[Path]] = {}
    for path in sorted((CLIENT_ROOT / "features").rglob("*.tsx")):
        if ".test." in path.name:
            continue
        path = path.resolve()
        texts[path] = text = normalise(path.read_text(encoding="utf-8", errors="replace"))
        used = set(re.findall(r"""\banchor(?:=\{?|:\s*)\s*['"]([^'"]+)['"]""", text))
        for leaf in {leaf for anchor in used for leaf in anchors.get(anchor, ())}:
            drawn.setdefault(leaf, set()).add(path)
    for leaf, files in _route_branches(texts).items():
        drawn.setdefault(leaf, set()).update(files)
    for files in drawn.values():
        reached = set(files)
        for _depth in range(2):
            reached |= {child for path in reached for child in _imports(path, texts)}
        files |= reached
    return {leaf: "\n".join(texts[path] for path in sorted(files)) for leaf, files in drawn.items()}


def _route_branches(texts: dict[Path, str]) -> dict[str, set[Path]]:
    """The components each `leaf.id === '…'` branch of SettingRoute.tsx renders, as files."""

    route = (CLIENT_ROOT / "features" / "settings" / "SettingRoute.tsx").resolve()
    text = texts.get(route, "")
    names: dict[str, Path] = {}
    for clause, target in re.findall(r"""^import\s+(.+?)\s+from\s+['"](\.{1,2}/[^'"]+)['"]""", text, re.M | re.S):
        file = (route.parent / f"{target}.tsx").resolve()
        for name in re.findall(r"\b[A-Z]\w*\b", clause):
            names[name] = file
    branches: dict[str, set[Path]] = {}
    parts = re.split(r"leaf\.id === '([a-z-]+)'", text)
    for leaf, body in zip(parts[1::2], parts[2::2]):
        used = {names[name] for name in re.findall(r"<([A-Z]\w*)", body) if name in names}
        branches.setdefault(leaf, set()).update(path for path in used if path in texts)
    return branches


def _imports(path: Path, texts: dict[Path, str]) -> set[Path]:
    found = set()
    for target in IMPORT.findall(texts.get(path, "")):
        child = (path.parent / f"{target}.tsx").resolve()
        if child in texts:
            found.add(child)
    return found


def _display(leaf: str) -> str:
    return str(_settings()["labels"][leaf])


def _leaf_at(rest: str) -> str | None:
    leaves, _rows = model()
    lower = rest.lower()
    for label in sorted(leaves, key=len, reverse=True):
        if lower.startswith(label) and not lower[len(label):len(label) + 1].isalnum():
            return label
    return None


def _group_leaf(group_label: str, rest: str) -> str | None:
    """The page a group's name is followed by ("Settings › System › Activity"), when it is in that group."""

    members = {
        normalise(_settings()["labels"][leaf]).lower()
        for group, leaf in _settings()["leaves"]
        if normalise(str(group["label"])).lower() == group_label
    }
    inner = _leaf_at(rest)
    return inner if inner in members and inner != group_label else None


def _words(segment: str) -> list[str]:
    segment = re.split(r"[.,;:()|\"]|\s-\s|\s—\s|›", segment, maxsplit=1)[0]
    return segment.split()


def _known_on(leaf: str, label: str) -> tuple[bool, str]:
    """Whether a label can follow this page, and a page the app shows it on when not."""

    _leaves, rows = model()
    lower = label.lower()
    if lower in rows.get(leaf, set()) or literal_in(page_text().get(leaf, ""), label):
        return True, ""
    if leaf in DATA_PAGES and literal_in(app_text(), label):
        return True, ""
    elsewhere = sorted(other for other, labels in rows.items() if lower in labels)
    if not elsewhere:
        elsewhere = sorted(other for other, text in page_text().items() if literal_in(text, label))
    return False, elsewhere[0] if elsewhere else ""


def _label_at(leaf: str, segment: str) -> tuple[str | None, str]:
    words = _words(segment)
    hint = ""
    for count in range(min(len(words), 8), 0, -1):
        candidate = " ".join(words[:count]).rstrip("'")
        known, elsewhere = _known_on(leaf, candidate)
        if known:
            return candidate, ""
        hint = hint or elsewhere
    return None, hint


def _shown(rest: str, limit: int) -> str:
    return " ".join(_words(rest)[:limit])


def check_line(line: str) -> list[tuple[str, str]]:
    """What is wrong with each Settings path in one line of prose: (the path as written, why)."""

    leaves, _rows = model()
    clean = normalise(LINK.sub(r"\1", line)).replace("**", "").replace("`", "")
    problems: list[tuple[str, str]] = []
    for match in ARROW.finditer(clean):
        rest = clean[match.end():]
        if match.group(1) != "›":
            problems.append((f"Settings {match.group(1)} {_shown(rest, 3)}", "write the path with ›"))
            rest = re.sub(r"\s*(?:->|→|&gt;)\s*", " › ", rest)  # and check the path itself
        page = _leaf_at(rest)
        if page is None:
            problems.append((f"Settings › {_shown(rest, 4)}", "no Settings page has this name"))
            continue
        leaf = leaves[page]
        written = f"Settings › {rest[:len(page)]}"
        rest = rest[len(page):]
        if (step := STEP.match(rest)) and (inner := _group_leaf(page, rest[step.end():])):
            leaf = leaves[inner]
            written = f"{written} › {rest[step.end():step.end() + len(inner)]}"
            rest = rest[step.end() + len(inner):]
        while (step := STEP.match(rest)) and rest[step.end():].strip():
            rest = rest[step.end():]
            label, elsewhere = _label_at(leaf, rest)
            if label is None:
                why = f"the app shows it on Settings › {_display(elsewhere)}" if elsewhere else "not on that page"
                problems.append((f"{written} › {_shown(rest, 5)}", why))
                break
            written = f"{written} › {rest[:len(label)]}"
            rest = rest[len(label):]
    return problems


def check() -> list[Finding]:
    findings = []
    for page in pages():
        for number, line in enumerate(page.text.split("\n"), start=1):
            for text, hint in check_line(line):
                findings.append(Finding(CHECK, page.rel, number, text, hint))
    return findings
