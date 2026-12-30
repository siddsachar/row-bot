"""C3: what the screenshot capture looks for is still in the app.

For every shot in ``docs-content/metadata/screenshots.yml``: its route is one the client's router serves
(a Settings page by its id, a Home tab by its id). Each text it expects is in a string the app has (the
capture looks for it inside the page's text) or in the demo data it seeds; each text it clicks or waits
for, and each ``aria-label`` or ``placeholder`` its selectors name, is text the app shows, or a template
the app fills with a seeded name ("Actions for Workshop agenda").
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any
from urllib.parse import parse_qs, urlsplit

import yaml

from scripts.docs.drift.common import CLIENT_ROOT, ROOT, Finding, templates, app_shows, app_text, normalise, strings

CHECK = "capture-targets"
MANIFEST = ROOT / "docs-content" / "metadata" / "screenshots.yml"
SEEDS = (
    ROOT / "scripts" / "docs" / "seed_real_app_demo_data.py",
    ROOT / "scripts" / "docs" / "seed_docs_data.py",
    ROOT / "scripts" / "docs" / "capture_real_ui_screenshots.py",
)
ATTRIBUTE = re.compile(r"""\[(aria-label|placeholder)[~*^$|]?=['"]([^'"]+)['"]\]""")
TEXT_KEYS = ("click_text", "wait_for_text")


@lru_cache(maxsize=1)
def _seeded() -> str:
    return normalise("\n".join(path.read_text(encoding="utf-8") for path in SEEDS if path.exists())).lower()


@lru_cache(maxsize=1)
def routes() -> tuple[re.Pattern[str], ...]:
    text = (CLIENT_ROOT / "main.tsx").read_text(encoding="utf-8")
    found = [re.compile("")]
    for path in re.findall(r"""\bpath=["']([^"']*)["']""", text):
        if path.strip("/") == "*":
            continue  # the page that says "not found"
        pattern = re.escape(path.strip("/")).replace(r"/\*", "(?:/.*)?").replace(r"\*", ".*")
        found.append(re.compile(re.sub(r":\w+", "[^/]+", pattern)))
    return tuple(found)


@lru_cache(maxsize=1)
def _app_strings() -> str:
    return "\n".join(strings(app_text()))


def _known_label(text: str) -> bool:
    if app_shows(text) or normalise(text).lower() in _seeded():
        return True
    for pattern, _fixed in templates():
        match = pattern.fullmatch(normalise(text))
        if match and all(value.strip().lower() in _seeded() for value in match.groups()):
            return True
    return False


def _known_part(text: str) -> bool:
    lower = " ".join(normalise(text).split()).lower()
    return lower in _app_strings() or lower in _seeded() or _known_label(text)


def route_problem(route: str) -> str:
    """Why the client doesn't serve this route, or ""."""

    from scripts.docs.collect_inventory import _home_view_path, _settings_model, _ts_const

    parts = urlsplit(route)
    path = parts.path.removeprefix("/app-v2").strip("/")
    if not any(pattern.fullmatch(path) for pattern in routes()):
        return f"no route serves /{path}"
    settings = _settings_model()
    if path.startswith("settings/"):
        leaf = path.split("/")[1]
        if leaf not in settings["labels"]:
            return f"no Settings page has the id {leaf}"
    tab = parse_qs(parts.query).get("tab", [""])[0]
    if tab and tab not in _ts_const(_home_view_path(), "homeTabs"):
        return f"Home has no tab {tab}"
    return ""


def _texts(shot: dict[str, Any]) -> tuple[list[str], list[str]]:
    """The texts a shot expects somewhere in the page, and the labels it clicks, waits for or selects."""

    parts = [str(text) for text in shot.get("expected_text") or []]
    texts: list[str] = []
    selectors = [str(shot.get(key) or "") for key in ("capture_selector", "crop_selector")]
    selectors += [str(mask) for mask in shot.get("masks") or []]
    for action in shot.get("actions") or []:
        if not isinstance(action, dict):
            continue
        texts += [str(action[key]) for key in TEXT_KEYS if action.get(key)]
        selectors += [str(action.get("click_selector") or ""), str(action.get("scroll_into_view") or "")]
        fill = action.get("fill")
        if isinstance(fill, dict):
            selectors.append(str(fill.get("selector") or ""))
    texts += [value for selector in selectors for _name, value in ATTRIBUTE.findall(selector)]
    return parts, texts


def check(manifest: dict[str, Any] | None = None) -> list[Finding]:
    data = manifest if manifest is not None else yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    page = MANIFEST.relative_to(ROOT).as_posix()
    findings = []
    for shot_id, shot in (data.get("screenshots") or {}).items():
        if not isinstance(shot, dict):
            continue
        if shot.get("route") and (problem := route_problem(str(shot["route"]))):
            findings.append(Finding(CHECK, page, 0, f"{shot_id}: {shot['route']}", problem))
        parts, labels = _texts(shot)
        for text in [text for text in parts if not _known_part(text)] + [text for text in labels if not _known_label(text)]:
            findings.append(Finding(CHECK, page, 0, f"{shot_id}: {text}", "not in the app or the demo data"))
    return findings
