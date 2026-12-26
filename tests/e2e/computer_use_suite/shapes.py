"""Recorded app shapes (S1d): each suite app's windows and controls, in Row-Bot's own parsed form, so the fake
desktop can replay Explorer, Word, Excel, Outlook, Settings and the rest without depending on the Cua version.

Recorded on the owner's own Windows account, so a shape is scrubbed as it is made: roles and geometry stay, a
label stays only when it is in the allowlist of the apps' own UI words (``ui_labels.txt``), and every other
text (values, document and list text, other labels, titles, what a dialog says) becomes a placeholder. The
chrome labels that were replaced go to a review file outside the repository, so a real UI word can be added to
the allowlist and put back (``promote``) without recording again; that file is deleted after the review. Shapes
are read before they are committed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "row-bot-cu-shape/1"
SHAPES_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "computer_use" / "shapes"
ALLOWLIST = SHAPES_DIR / "ui_labels.txt"
# Roles whose labels are usually the app's own words (buttons, menus, tabs, ribbon groups): replaced labels of
# these go to the review file. Anything else (list and tree items, cells, documents, links, text) is content.
CHROME_ROLES = frozenset({
    "button", "menuitem", "menu", "menubar", "tab", "tabitem", "checkbox", "radiobutton", "combobox",
    "splitbutton", "toolbar", "headeritem", "header", "scrollbar", "thumb", "titlebar", "spinner", "slider",
    "group", "window", "dialog", "statusbar", "appbar", "separator",
})
_ROLE = re.compile(r"[A-Za-z]{1,40}")
_TITLE_PARTS = re.compile(r"\s+(?:-|\u2013|\u2014|\|)\s+")
_NOT_A_LABEL = re.compile(r"[\d@\\/]")


def load_allowlist(path: Path = ALLOWLIST) -> frozenset[str]:
    if not path.exists():
        return frozenset()
    return frozenset(line.strip() for line in path.read_text(encoding="utf-8").splitlines()
                     if line.strip() and not line.startswith("#"))


def _role(value: object) -> str:
    text = str(value or "")
    return text if _ROLE.fullmatch(text) else "unknown"


def _role_key(role: str) -> str:
    return role.casefold().removeprefix("ax")


@dataclass
class Scrubbed:
    shape: dict[str, Any]
    replaced: dict[str, str]  # placeholder → the chrome label it replaced (the review file; never committed)


def scrub(app: str, process: str, windows: Iterable[dict[str, Any]], allowed: frozenset[str],
          meta: dict[str, str] | None = None) -> Scrubbed:
    """*windows*: ``{"title", "bounds", "says", "elements": [CuaElement fields]}`` as recorded."""

    replaced: dict[str, str] = {}
    counter = 0

    def placeholder(kind: str, original: str, chrome: bool) -> str:
        nonlocal counter
        counter += 1
        mark = f"‹{kind} {counter}›"
        # Only short words without digits or an @ can be an app's own label worth reviewing; a name with a number,
        # an address or a sentence never goes to the review file.
        if chrome and original and len(original) <= 40 and not _NOT_A_LABEL.search(original):
            replaced[mark] = original
        return mark

    def label(role: str, text: str) -> str:
        text = " ".join(str(text or "").split())
        if not text or text in allowed:
            return text
        return placeholder(_role_key(role), text, _role_key(role) in CHROME_ROLES)

    def title(text: str) -> str:
        parts = [part for part in _TITLE_PARTS.split(" ".join(str(text or "").split())) if part]
        return " - ".join(part if part in allowed else "‹title›" for part in parts)

    out_windows = []
    for window in windows:
        elements = []
        for element in window.get("elements") or ():
            role = _role(element.get("role"))
            elements.append({
                "index": int(element.get("index") or 0),
                "role": role,
                "label": label(role, element.get("label") or ""),
                "value": "‹value›" if str(element.get("value") or "").strip() else "",
                "bounds": [round(float(value), 1) for value in element.get("bounds") or (0, 0, 0, 0)],
                "enabled": element.get("enabled"),
                "in_web_content": bool(element.get("in_web_content")),
                "in_dialog": bool(element.get("in_dialog")),
            })
        says = " ".join(str(window.get("says") or "").split())
        out_windows.append({
            "title": title(window.get("title") or ""),
            "bounds": [round(float(value), 1) for value in window.get("bounds") or (0, 0, 0, 0)],
            "says": says if not says or says in allowed else "‹text›",
            "elements": elements,
        })
    shape = {"schema": SCHEMA, "app": app, "process": process, **(meta or {}), "windows": out_windows}
    return Scrubbed(shape, replaced)


def promote(shape: dict[str, Any], replaced: dict[str, str], allowed: frozenset[str]) -> dict[str, Any]:
    """Put back the replaced chrome labels that the allowlist now holds (after the review)."""

    for window in shape["windows"]:
        for element in window["elements"]:
            original = replaced.get(element["label"])
            if original is not None and original in allowed:
                element["label"] = original
    return shape


def texts(shape: dict[str, Any]) -> set[str]:
    """Every text in a shape (titles split at their separators), for the check that only allowed words are left."""

    found: set[str] = set()
    for window in shape["windows"]:
        found.update(part for part in _TITLE_PARTS.split(window["title"]) if part)
        found.add(window["says"])
        for element in window["elements"]:
            found.update((element["label"], element["value"]))
    return {text for text in found if text}


PLACEHOLDER = re.compile(r"^‹[a-z ]+(?: \d+)?›$")


# ── Loading into the fake desktop ───────────────────────────────────────────


def fake_windows(shape: dict[str, Any], first_pid: int = 9001_0001, first_window_id: int = 9101) -> list[Any]:
    """The shape's windows as fake desktop windows (one program, one pid), controls where they were drawn."""

    from tests.fixtures.fake_desktop import INSET, FakeControl, FakeWindow

    windows = []
    for number, window in enumerate(shape["windows"]):
        x, y, width, height = (int(value) for value in window["bounds"])
        controls = []
        for element in window["elements"]:
            ex, ey, ew, eh = element["bounds"]
            controls.append(FakeControl(element["role"], element["label"],
                                        (ex - x - INSET, ey - y - INSET, ew, eh),
                                        value=element["value"], dialog=element["in_dialog"]))
        windows.append(FakeWindow(pid=first_pid, window_id=first_window_id + number, process=shape["process"],
                                  title=window["title"], bounds=(x, y, width, height), controls=controls))
    return windows


def load(path: Path) -> dict[str, Any]:
    shape = json.loads(path.read_text(encoding="utf-8"))
    if shape.get("schema") != SCHEMA:
        raise ValueError(f"{path.name} isn't a {SCHEMA} shape")
    return shape


def all_shapes() -> list[Path]:
    return sorted(SHAPES_DIR.glob("*.json"))
