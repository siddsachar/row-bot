"""C4: every ``ROW_BOT_*`` variable a page names is one the code reads, and none is only for tests.

The code is Row-Bot's source, its installers, its container and cloud files (`deploy/`), the services
beside it and the shared CI actions. A name the code builds (``f"ROW_BOT_{name}_KEY"``, or a prefix such
as ``"ROW_BOT_RUN_"``) covers the variables starting with its fixed part, and a page's family
(``ROW_BOT_SECRET_<NAME>``) is right when the code reads a variable starting with it.
"""

from __future__ import annotations

import re
from functools import lru_cache

from scripts.docs.drift.common import ROOT, Finding, pages

CHECK = "env-vars"
NAME = re.compile(r"\bROW_BOT_[A-Z0-9_]*[A-Z0-9]_?(?=<|\*|\{|\b)|\bROW_BOT_(?=<|\*|\{)")
CODE = ("src", "installer", "services", "deploy", "launcher.py", "app.py", ".github/actions")
SUFFIXES = {".py", ".ps1", ".sh", ".iss", ".command", ".yml", ".yaml", ".toml", ".json", ".ts", ".js", ".cjs",
            ".mjs", ".plist", ".swift", ".cs", ".nsi", ".example", ""}


def _names_in(paths: list) -> tuple[set[str], set[str]]:
    names: set[str] = set()
    prefixes: set[str] = set()
    for path in paths:
        if not path.is_file() or path.suffix not in SUFFIXES or "node_modules" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        names.update(re.findall(r"\bROW_BOT_[A-Z0-9_]*[A-Z0-9]\b", text))
        prefixes.update(re.findall(r"\b(ROW_BOT_[A-Z0-9_]*?)(?:\{|\$\{|%s|\"\s*\+)", text))
        prefixes.update(re.findall(r"""["'](ROW_BOT_[A-Z0-9_]*_)["']""", text))
    return names, prefixes


def _files(*roots: str) -> list:
    found = []
    for name in roots:
        path = ROOT / name
        found.extend(sorted(path.rglob("*")) if path.is_dir() else [path])
    return found


@lru_cache(maxsize=1)
def known() -> tuple[set[str], set[str], set[str]]:
    """What the code reads (names, and the fixed starts of names it builds), and what only tests use."""

    names, prefixes = _names_in(_files(*CODE))
    tested, _ = _names_in(_files("tests"))
    return names, {prefix for prefix in prefixes if len(prefix) > len("ROW_BOT_")}, tested - names


def problem(name: str) -> str:
    names, prefixes, tests_only = known()
    family = name.rstrip("_") if name.endswith("_") else ""
    if family:
        if any(read.startswith(f"{family}_") for read in names) or any(p.startswith(family) for p in prefixes):
            return ""
        return "the code reads no variable starting with it"
    if name in names or any(name.startswith(prefix) for prefix in prefixes):
        return ""
    if name in tests_only:
        return "only the tests use it"
    return "the code doesn't read it"


def check() -> list[Finding]:
    findings = []
    for page in pages():
        for match in NAME.finditer(page.raw):
            name = match.group(0)
            if (why := problem(name)):
                findings.append(Finding(CHECK, page.rel, page.raw.count("\n", 0, match.start()) + 1, name, why))
    return findings
