"""C8: the docs pages the metadata points at are listed pages, and a Settings page goes to its own page.

Every ``docs_route``, ``docs_page``, ``docs_pages`` and how-to ``route`` in ``docs-content/metadata``
names a page in ``docs-site/docs`` that isn't ``unlisted`` (the stubs left where pages moved). A Settings
page (``settings.yml``) with its own page, ``docs-site/docs/settings/<id>.mdx``, goes there.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any, Iterator

import yaml

from scripts.docs.drift.common import DOCS_ROOT, ROOT, Finding

CHECK = "metadata-routes"
METADATA = ROOT / "docs-content" / "metadata"
FILES = ("settings.yml", "home_tabs.yml", "ui_surfaces.yml", "dialogs.yml", "screenshots.yml", "how_to_guides.yml")
KEYS = {"docs_route", "docs_page", "docs_pages"}


@lru_cache(maxsize=1)
def docs_pages() -> dict[str, bool]:
    """Each page's route (without a trailing slash), and whether it is listed."""

    from scripts.docs.schemas import public_route_for_doc

    found = {}
    for path in sorted(DOCS_ROOT.rglob("*.md*")):
        if path.suffix not in {".md", ".mdx"}:
            continue
        head = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        front = re.match(r"---\n(.*?)\n---\n", head, re.S)
        meta = yaml.safe_load(front.group(1)) if front else {}
        found[public_route_for_doc(path, DOCS_ROOT).rstrip("/")] = not (meta or {}).get("unlisted")
    return found


def _routes(data: Any, file: str) -> Iterator[tuple[str, str]]:
    """(where in the file, route) for every docs route in a metadata file."""

    def walk(node: Any, where: str) -> Iterator[tuple[str, str]]:
        if isinstance(node, dict):
            for key, value in node.items():
                here = f"{where}.{key}" if where else str(key)
                if key in KEYS or (file == "how_to_guides.yml" and key == "route"):
                    for route in value if isinstance(value, list) else [value]:
                        if isinstance(route, str):
                            yield here, route
                else:
                    yield from walk(value, here)
        elif isinstance(node, list):
            for index, item in enumerate(node):
                yield from walk(item, f"{where}[{index}]")

    yield from walk(data, "")


def route_problem(route: str) -> str:
    path = route.split("#", 1)[0].split("?", 1)[0].rstrip("/")
    if not path.startswith("/docs"):
        return ""  # not a docs page (an app route or a link elsewhere)
    listed = docs_pages().get(path)
    if listed is None:
        return "no docs page has this route"
    return "" if listed else "an unlisted stub, not the page"


def check() -> list[Finding]:
    findings = []
    for name in FILES:
        path = METADATA / name
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        rel = path.relative_to(ROOT).as_posix()
        for where, route in _routes(data, name):
            if (problem := route_problem(route)):
                findings.append(Finding(CHECK, rel, 0, f"{where}: {route}", problem))
        if name == "settings.yml":
            for leaf, page in ((data or {}).get("pages") or {}).items():
                own = f"/docs/settings/{leaf}"
                route = str((page or {}).get("docs_route") or "")
                if docs_pages().get(own) and route.split("#", 1)[0].rstrip("/") != own:
                    findings.append(Finding(CHECK, rel, 0, f"pages.{leaf}.docs_route: {route}", f"its page is {own}"))
    return findings
