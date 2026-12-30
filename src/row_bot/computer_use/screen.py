"""One window's picture as the model sees it, and the way back to the screen.

Cua Driver captures a window and may scale its picture down; its pointer
input takes coordinates in that picture and maps them to the screen itself.
Row-Bot scales the picture once more for the model (at most 1280×800).

On Windows, Cua copies the window into a bitmap the size of its frame on
screen (physical pixels, less the invisible border and a one-pixel inset) and
sends a picture point to ``frame origin + 1 + point × Cua's own ratio``. That
holds for a window that draws at its display's scale. A window Windows scales
for the display (a DPI-unaware app at 150 %: many older apps, and Tk) draws
itself at its own smaller size into that bitmap's top-left corner, the rest
black, so Cua's mapping misses by the display's scale. With the window's
``Scaling`` (Windows' own DPI facts), Row-Bot shows the model the drawn part
only, maps the model's point to the true screen point itself, and hands Cua
the picture point Cua sends to that screen point. Elsewhere (macOS), a point
maps back by one ratio: ``cua = model × cua_size / model_size``.

Controls come from the window's accessibility tree in screen coordinates;
they map into the model's picture by the inverse of the same mapping.
"""

from __future__ import annotations

import io
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from row_bot.computer_use.client import CuaElement
from row_bot.computer_use.policy import Control, role_of, secret_field

MODEL_MAX_WIDTH = 1280
MODEL_MAX_HEIGHT = 800
THUMB_MAX_WIDTH = 640

# Roles a person types into.
_FIELD_ROLES = frozenset({"edit", "textfield", "textbox", "textarea", "combobox", "searchfield"})
# The controls list leads with fields and ends with list items, so a long file list never hides a dialog's
# File name box (K3); the same group goes top to bottom, left to right.
_ORDER = {"field": 0, "search field": 0, "dropdown": 0, "number field": 0, "item": 2, "cell": 2, "option": 2}

_SHOWN_VALUE_CHARS = 40


def _shows(element: CuaElement, words: str) -> str:
    """What a dropdown shows now (`` = "Units"``), after its place: the item chosen, which a model choosing by keys
    can't see otherwise. Never a field's typed words, nor a password's, code's or card's. After the place, so that
    ``"label" x,y`` reads as before."""

    if words != "dropdown" or element.password or secret_field(element.role, element.label):
        return ""
    value = " ".join(str(element.value or "").split())[:_SHOWN_VALUE_CHARS].rstrip().replace('"', "'")
    return f' = "{value}"' if value else ""


def role_words(role: str) -> str:
    """The controls list's word for a role ("button", "field"), or "control"."""

    return _ROLE_WORDS.get(role_of(role), "control")


# Plain words for the roles the controls list names.
_ROLE_WORDS = {
    "button": "button", "splitbutton": "button", "popupbutton": "button", "menubutton": "button",
    "togglebutton": "toggle", "switch": "toggle", "hyperlink": "link", "link": "link", "menuitem": "menu item",
    "checkbox": "checkbox", "radiobutton": "radio", "radio": "radio", "tabitem": "tab", "tab": "tab",
    "listitem": "item", "treeitem": "item", "option": "option", "combobox": "dropdown", "edit": "field",
    "textfield": "field", "textbox": "field", "textarea": "field", "searchfield": "search field",
    "securetextfield": "password field", "slider": "slider", "spinner": "number field", "spinbutton": "number field",
    "menubaritem": "menu", "dataitem": "cell", "cell": "cell",
}


@dataclass(frozen=True)
class Window:
    """A top-level window on screen. ``bounds`` are the window's frame in screen coordinates."""

    pid: int
    window_id: int
    app: str
    title: str
    bounds: tuple[float, float, float, float]
    minimized: bool = False
    front: int = 0
    # A Store or Python app's window: its process hosts other apps' windows too (ApplicationFrameHost).
    hosted: bool = False
    # The name people know the app by ("Paint"), for words; ``app`` ("mspaint") is what the rules go by.
    name: str = ""
    # Its program ("acme.exe"), when only the app itself says its name: any program can say any name.
    program: str = ""
    # False: on another desktop of a Mac (an app in full screen has its own), or minimized.
    on_screen: bool = True
    # The process that shows it, as Cua names it ("PickerHost.exe"): the system's own windows go by it.
    process: str = ""

    @property
    def shown(self) -> str:
        return self.name or self.app

    @property
    def asked_as(self) -> str:
        """The app's name where the person decides: with its program when only the app itself says the name."""

        return f"{self.shown[:40].rstrip()} ({self.program})" if self.program else self.shown

    @property
    def allowed_as(self) -> str:
        """What the person's OK for the app is kept under: a title any Python program can set isn't an app."""

        return self.asked_as if self.hosted else self.app


@dataclass(frozen=True)
class Scaling:
    """How a window draws on its display (Windows): what Cua's picture of it means on the screen."""

    # The display's DPI over the window's own: 1 for an app that draws at its display's scale,
    # 1.5 for a DPI-unaware app on a 150 % display (Windows stretches it).
    scale: float = 1.0
    # The window's frame on screen less its whole rectangle's origin: the invisible border (physical pixels).
    border: tuple[float, float] = (0.0, 0.0)


@dataclass(frozen=True)
class Hit:
    """What a click at a point lands on (:meth:`Shot.hit`)."""

    on: Control | None  # the control under the point that the controls list names
    near: Control | None  # else the nearest such control within the slop
    under: Control | None  # whatever is under the point: that control, or a canvas, a document
    nearest: tuple[str, tuple[int, int]] | None  # the nearest named control anywhere, and its middle, for words


# Two pictures show the same place when this much around it (model pixels) differs less than this on average (of
# 255): a blinking caret or a hover passes, a scrolled page doesn't.
_ALIKE_REACH, _ALIKE_DIFFERENCE = 40, 6.0

# Cua crops its bitmap one pixel inside the window's frame (its DWM_CROP_INSET_PX).
_CUA_INSET = 1


@dataclass
class Shot:
    """A window's picture: the driver's, the model's (scaled once) and its controls."""

    window: Window
    cua_size: tuple[int, int]
    image: bytes = field(repr=False)
    size: tuple[int, int]
    elements: tuple[CuaElement, ...] = ()
    taken: float = field(default_factory=time.monotonic)
    # Windows: how the window draws on its display. None (macOS): Cua maps its picture to the screen itself.
    scaling: Scaling | None = None
    # The part of Cua's picture (width, height from its top-left) the model's picture shows: all of it, or
    # the part a window Windows scales for its display drew.
    shown: tuple[int, int] = (0, 0)
    # What a dialog or a message box in it says (its plain text), for the model to read beside the controls.
    says: str = field(default="", repr=False)
    # Its plain words that may say who a message goes to, for the card of a send (``CuaResponse.loose``).
    loose: tuple[tuple[int, str], ...] = field(default=(), repr=False)
    # What the model needs to know about this picture: that it is of the app's menu in front, not of the window asked,
    # or that it was cut from a picture of the window behind.
    note: str = field(default="", repr=False)
    # The revision of Cua's read this picture came with: Cua refuses an action planned on it once a later read has
    # seen the window change (S2).
    revision: int | None = field(default=None, repr=False)
    # The driver's own picture, for a closer look (zoom).
    native: bytes = field(default=b"", repr=False)
    # The ids of a menu's items that opened inside the window since its picture before (``opened_menu``): listed
    # first in the controls, in their own order, while the menu stays open.
    opened: tuple[int, ...] = field(default=(), repr=False)
    _thumb: bytes | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.shown == (0, 0):
            self.shown = self.cua_size

    # ── Coordinates ──────────────────────────────────────────────────────────

    def contains(self, x: float, y: float) -> bool:
        return 0 <= x < self.size[0] and 0 <= y < self.size[1]

    def _ratio(self) -> tuple[float, float]:
        """Cua's own ratio: its bitmap (the frame less the inset) over the picture it returned."""

        _left, _top, width, height = self.window.bounds
        return (width - 2 * _CUA_INSET) / self.cua_size[0], (height - 2 * _CUA_INSET) / self.cua_size[1]

    def _axes(self) -> tuple[tuple[float, float], tuple[float, float]]:
        """``screen = start + model × step`` on each axis."""

        left, top, width, height = self.window.bounds
        if self.scaling is None:
            return (left, width / self.size[0]), (top, height / self.size[1])
        scale, (border_x, border_y) = self.scaling.scale, self.scaling.border
        ratio_x, ratio_y = self._ratio()
        # Point p of Cua's picture is bitmap pixel p × ratio, past Cua's crop (border + inset), which the
        # window drew at its own scale from its rectangle's origin (the frame less the border).
        return ((left - border_x + (border_x + _CUA_INSET) * scale, self.shown[0] * ratio_x * scale / self.size[0]),
                (top - border_y + (border_y + _CUA_INSET) * scale, self.shown[1] * ratio_y * scale / self.size[1]))

    def to_screen(self, x: float, y: float) -> tuple[float, float]:
        """A point in the model's picture → the screen (physical pixels on Windows)."""

        (start_x, step_x), (start_y, step_y) = self._axes()
        return start_x + x * step_x, start_y + y * step_y

    def from_screen(self, sx: float, sy: float) -> tuple[int, int]:
        """A screen point → the model's picture."""

        (start_x, step_x), (start_y, step_y) = self._axes()
        if step_x <= 0 or step_y <= 0:
            return -1, -1
        return round((sx - start_x) / step_x), round((sy - start_y) / step_y)

    def to_cua(self, x: float, y: float) -> tuple[float, float]:
        """A point in the model's picture → the point of Cua's picture that Cua sends to the same screen point."""

        if self.scaling is None:
            return (round(x * self.cua_size[0] / self.size[0], 2), round(y * self.cua_size[1] / self.size[1], 2))
        sx, sy = self.to_screen(x, y)
        left, top, _width, _height = self.window.bounds
        ratio_x, ratio_y = self._ratio()
        return round((sx - left - _CUA_INSET) / ratio_x, 2), round((sy - top - _CUA_INSET) / ratio_y, 2)

    # ── Controls ─────────────────────────────────────────────────────────────

    def _box(self, element: CuaElement) -> tuple[int, int, int, int]:
        x, y, width, height = element.bounds
        left, top = self.from_screen(x, y)
        right, bottom = self.from_screen(x + width, y + height)
        return left, top, right, bottom

    def _hits(self, x: float, y: float,
              elements: tuple[CuaElement, ...] | None = None) -> tuple[list[CuaElement], CuaElement | None]:
        """The controls under a point, the smallest first, and the one a click there acts on (the smallest that a
        click acts on, else the smallest). *elements*: another window's over this one (screen coordinates)."""

        hits: list[tuple[int, CuaElement]] = []
        for element in self.elements if elements is None else elements:
            left, top, right, bottom = self._box(element)
            if left <= x < right and top <= y < bottom and right > left and bottom > top:
                hits.append(((right - left) * (bottom - top), element))
        hits.sort(key=lambda hit: hit[0])
        found = [element for _area, element in hits]
        return found, next((element for element in found if role_of(element.role) in _ROLE_WORDS),
                           found[0] if found else None)

    def control_box(self, x: float, y: float) -> tuple[float, float, float, float] | None:
        """Where on the screen the control under a point is (x, y, width, height, as Cua gives them), or None."""

        chosen = self._hits(x, y)[1]
        return None if chosen is None else (float(chosen.bounds[0]), float(chosen.bounds[1]),
                                            float(chosen.bounds[2]), float(chosen.bounds[3]))

    def control_at(self, x: float, y: float) -> Control | None:
        """The control under a point: the smallest one there that a click acts on, named by what it says."""

        found, chosen = self._hits(x, y)
        if chosen is None:
            return None
        label = chosen.label or next((element.label for element in found if element.label), "")
        return Control(role=chosen.role, label=label, password=chosen.password)

    def hit(self, x: float, y: float, slop: float, elements: tuple[CuaElement, ...] | None = None) -> "Hit":
        """What a click at a point of this picture lands on, as Row-Bot can tell before it clicks (T3).

        The control under the point that the controls list names; else the nearest such control within *slop*
        (model pixels), which a click there may well press: Cua's hit test counts a box's edges and whole pixels,
        and an app's own hit region can reach past the box it reports; else whatever is under the point (a canvas,
        a document). *elements*: those of another window over this one (a menu), in screen coordinates.
        """

        found, chosen = self._hits(x, y, elements)
        named = [element for element in (self.elements if elements is None else elements)
                 if role_of(element.role) in _ROLE_WORDS]
        on = chosen if chosen is not None and role_of(chosen.role) in _ROLE_WORDS else None
        near: tuple[float, CuaElement] | None = None
        nearest: tuple[float, CuaElement, tuple[int, int]] | None = None
        for element in named:
            left, top, right, bottom = self._box(element)
            if right <= left or bottom <= top:
                continue
            distance = math.hypot(max(left - x, 0.0, x - (right - 1)), max(top - y, 0.0, y - (bottom - 1)))
            if distance <= slop and (near is None or distance < near[0]):
                near = (distance, element)
            centre = (left + right) // 2, (top + bottom) // 2
            if element.label and self.contains(*centre) and (nearest is None or distance < nearest[0]):
                nearest = (distance, element, centre)

        def control(element: CuaElement | None) -> Control | None:
            if element is None:
                return None
            label = element.label or next((item.label for item in found if item.label), "")
            return Control(role=element.role, label=label, password=element.password)

        return Hit(on=control(on), near=None if on is not None or near is None else control(near[1]),
                   under=control(chosen),
                   nearest=None if nearest is None else (" ".join(nearest[1].label.split())[:60], nearest[2]))

    def shift_to(self, now: "Shot", point: tuple[float, float]) -> Callable[[float, float], tuple[float, float]] | None:
        """How points around *point* move from this picture to *now*, a later one of the same window: with the
        control there when it moved, or not at all when the place looks as it did. None: it isn't there any more."""

        element = self._hits(*point)[1]
        if element is not None and element.label and role_of(element.role) in _ROLE_WORDS:
            left, top, right, bottom = self._box(element)
            boxes = [now._box(item) for item in now.elements if (item.role, item.label) == (element.role, element.label)]
            boxes = [box for box in boxes if box[2] > box[0] and box[3] > box[1]
                     and now.contains((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)]
            if not boxes:
                return None
            new = min(boxes, key=lambda box: abs(box[0] - left) + abs(box[1] - top))
            wide, high = (new[2] - new[0]) / (right - left), (new[3] - new[1]) / (bottom - top)
            return lambda x, y: (new[0] + (x - left) * wide, new[1] + (y - top) * high)
        return (lambda x, y: (x, y)) if self._looks_alike(now, point) else None

    def _looks_alike(self, now: "Shot", point: tuple[float, float]) -> bool:
        if now.size != self.size:
            return False
        from PIL import Image, ImageChops, ImageStat

        x, y = point
        around = (max(0, int(x - _ALIKE_REACH)), max(0, int(y - _ALIKE_REACH)),
                  min(self.size[0], int(x + _ALIKE_REACH)), min(self.size[1], int(y + _ALIKE_REACH)))
        with Image.open(io.BytesIO(self.image)) as before, Image.open(io.BytesIO(now.image)) as after:
            difference = ImageChops.difference(before.convert("L").crop(around), after.convert("L").crop(around))
        return ImageStat.Stat(difference).mean[0] < _ALIKE_DIFFERENCE

    def controls(self, budget: int) -> str:
        """``button "Leak" 640,412; field "Postcode" 400,220`` within *budget* characters: a menu that just opened
        inside the window first (``opened``), then an open dialog's, each in their own order, as the rest of the
        window waits for them. Of two controls with one name the first is listed, never a drop-down's own arrow:
        Windows calls that "Open", and the Open dialog has two."""

        opened = set(self.opened)
        drops = [self._box(element) for element in self.elements if role_of(element.role) == "combobox"]

        def arrow(element: CuaElement) -> bool:
            if not drops or role_of(element.role) != "button":
                return False
            left, top, right, bottom = self._box(element)
            x, y = (left + right) // 2, (top + bottom) // 2
            return any(box[0] <= x < box[2] and box[1] <= y < box[3] for box in drops)

        seen: set[tuple[str, str]] = set()
        rows: list[tuple[int, int, int, int, str]] = []
        for element in sorted(self.elements,
                              key=lambda item: (item.index not in opened, not item.in_dialog, arrow(item))):
            words = "password field" if element.password else _ROLE_WORDS.get(role_of(element.role))
            label = " ".join(str(element.label or "").split())[:60]
            if not words or not label or element.enabled is False:
                continue
            left, top, right, bottom = self._box(element)
            cx, cy = (left + right) // 2, (top + bottom) // 2
            if right <= left or bottom <= top or not self.contains(cx, cy):
                continue
            if (words, label.casefold()) in seen:
                continue
            seen.add((words, label.casefold()))
            label = label.replace('"', "'")
            place = ((0, len(rows), 0, 0) if element.in_dialog or element.index in opened else
                     (1 if element.in_web_content else 2, _ORDER.get(words, 1), cy // 8, cx))
            rows.append((*place, f'[{element.index}] {words} "{label}" {cx},{cy}{_shows(element, words)}'))
        rows.sort(key=lambda row: row[:4])
        out: list[str] = []
        used = 0
        for _part, _group, _y, _x, line in rows:
            if used + len(line) + 2 > budget:
                break
            out.append(line)
            used += len(line) + 2
        if len(out) < len(rows):
            out.append(f"{len(rows) - len(out)} more")
        return "; ".join(out)

    def element(self, index: int) -> CuaElement | None:
        """The control with this id in the picture's read of the window."""

        return next((element for element in self.elements if element.index == index), None)

    def centre(self, element: CuaElement) -> tuple[int, int] | None:
        """Where a control's middle is in the model's picture, or None when it is outside the picture."""

        left, top, right, bottom = self._box(element)
        middle = (left + right) // 2, (top + bottom) // 2
        return middle if right > left and bottom > top and self.contains(*middle) else None

    def zoom(self, x1: float, y1: float, x2: float, y2: float) -> bytes:
        """A closer look at part of the model's picture, from the driver's full-size one (as a JPEG, at most twice
        the size it has on the screen), with password, code and card fields covered as in the picture."""

        from PIL import Image, ImageDraw

        left, right = sorted((max(0.0, min(x1, x2)), min(float(self.size[0]), max(x1, x2))))
        top, bottom = sorted((max(0.0, min(y1, y2)), min(float(self.size[1]), max(y1, y2))))
        if right - left < 4 or bottom - top < 4 or not self.native:
            raise ValueError("empty")
        with Image.open(io.BytesIO(self.native)) as source:
            picture = source.convert("RGB")
        across = self.shown[0] * picture.width / self.cua_size[0] / self.size[0]
        down = self.shown[1] * picture.height / self.cua_size[1] / self.size[1]
        draw = ImageDraw.Draw(picture)
        for element in self.elements:
            if element.password or secret_field(element.role, element.label):
                box_left, box_top, box_right, box_bottom = self._box(element)
                draw.rectangle((box_left * across, box_top * down, box_right * across, box_bottom * down),
                               fill=(96, 104, 116))
        part = picture.crop((round(left * across), round(top * down), round(right * across), round(bottom * down)))
        scale = min(2.0, MODEL_MAX_WIDTH / part.width, MODEL_MAX_HEIGHT / part.height)
        if scale != 1.0:
            part = part.resize((max(1, round(part.width * scale)), max(1, round(part.height * scale))), Image.LANCZOS)
        out = io.BytesIO()
        part.save(out, "JPEG", quality=85)
        return out.getvalue()

    def field_at(self, label: "re.Pattern[str]") -> tuple[int, int] | None:
        """Where a text field whose label matches is in the model's picture (its centre), or None."""

        for element in self.elements:
            if role_of(element.role) not in _FIELD_ROLES or not label.match(str(element.label or "")):
                continue
            left, top, right, bottom = self._box(element)
            centre = (left + right) // 2, (top + bottom) // 2
            if right > left and bottom > top and self.contains(*centre):
                return centre
        return None

    def has_field(self) -> bool:
        return any(role_of(element.role) in _FIELD_ROLES for element in self.elements)

    def labels(self) -> list[str]:
        return [element.label for element in self.elements if element.label]

    # ── Pictures ─────────────────────────────────────────────────────────────

    def thumbnail(self, mark: tuple[float, float] | None = None) -> bytes:
        """A small JPEG for the chat (with a ring where Row-Bot is about to act, when asked)."""

        if mark is None and self._thumb is not None:
            return self._thumb
        from PIL import Image, ImageDraw

        with Image.open(io.BytesIO(self.image)) as source:
            picture = source.convert("RGB")
        scale = min(1.0, THUMB_MAX_WIDTH / picture.width)
        if scale < 1.0:
            picture = picture.resize((max(1, round(picture.width * scale)), max(1, round(picture.height * scale))))
        if mark is not None:
            x, y = mark[0] * picture.width / self.size[0], mark[1] * picture.height / self.size[1]
            radius = max(8, picture.width // 40)
            draw = ImageDraw.Draw(picture)
            for width, colour in ((5, (255, 255, 255)), (3, (220, 38, 38))):
                draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline=colour, width=width)
        out = io.BytesIO()
        picture.save(out, "JPEG", quality=72)
        data = out.getvalue()
        if mark is None:
            self._thumb = data
        return data


# A menu's items, and the menu that holds them: what a click that opens a menu inside the window's own tree adds to
# it (Office's ribbon flyouts, which are no window of their own), wherever the app draws them.
_MENU_ITEM_ROLES = frozenset({"menuitem", "option"})
_MENU_ROLES = frozenset({"menu", "popupmenu"})
# How many of a menu's items the action's line names.
MENU_NAMED = 8


def _key(element: CuaElement) -> tuple[str, str]:
    """A control as two pictures of one window both know it: its role and its words, wherever it is."""

    return role_of(element.role), " ".join(str(element.label or "").split()).casefold()


def _listed(shot: Shot, element: CuaElement) -> bool:
    """Whether the controls list can name *element*: a named, enabled control of a listed role, inside the picture."""

    if not element.label.strip() or element.enabled is False or role_of(element.role) not in _ROLE_WORDS:
        return False
    return shot.centre(element) is not None


def _shown(shot: Shot) -> set[tuple[str, str]]:
    """The controls a picture shows, by role and words: an app may keep a closed menu's items in its tree, out of
    sight."""

    return {_key(element) for element in shot.elements if shot.centre(element) is not None}


def opened_menu(before: Shot | None, now: Shot) -> tuple[int, ...]:
    """The ids of the items of a menu open in *now* that opened inside the window since *before*, a picture of the
    same window: menu items (or any control inside a menu) that weren't in it, by role and words whatever their
    place, and those *before* already had as open while they stay. Nothing for a fresh window, a web page's
    controls, or a window whose controls mostly changed (another page, another view): that is no menu opening."""

    if before is None or before.window.window_id != now.window.window_id:
        return ()
    was = {_key(element) for element in before.elements if _listed(before, element)}
    still = {_key(element) for element in now.elements if _listed(now, element)}
    if not was or 2 * len(was & still) < len(was):
        return ()
    was_open = set(before.opened)
    kept = {_key(element) for element in before.elements if element.index in was_open}
    known = _shown(before)
    menus = [now._box(element) for element in now.elements
             if role_of(element.role) in _MENU_ROLES and _key(element) not in known]

    def in_menu(element: CuaElement) -> bool:
        if role_of(element.role) in _MENU_ITEM_ROLES:
            return True
        middle = now.centre(element)
        return middle is not None and any(box[0] <= middle[0] < box[2] and box[1] <= middle[1] < box[3]
                                          for box in menus)

    return tuple(element.index for element in now.elements
                 if not element.in_web_content and _listed(now, element)
                 and (_key(element) in kept or (_key(element) not in known and in_menu(element))))


def menu_change(before: Shot | None, now: Shot) -> str:
    """The words for what *now*'s menu (``opened_menu``) is since *before*: the items that opened, named, or that
    the menu open before closed; "" for neither."""

    if before is None or before.window.window_id != now.window.window_id:
        return ""
    known = _shown(before)
    opened = set(now.opened)
    names: list[str] = []
    for element in now.elements:
        if element.index in opened and _key(element) not in known:
            name = " ".join(element.label.split())[:40].rstrip().replace('"', "'")
            if name and name not in names:
                names.append(name)
    if names:
        shown = ", ".join(f'"{name}"' for name in names[:MENU_NAMED])
        more = f" and {len(names) - MENU_NAMED} more" if len(names) > MENU_NAMED else ""
        return f" A menu opened: {shown}{more} (listed first in the controls)."
    if before.opened and not now.opened:
        return " The menu closed."
    return ""


def drawn_part(window: Window, cua_size: tuple[int, int], scaling: Scaling) -> tuple[int, int]:
    """How much of Cua's picture (from its top-left) the window drew: all of it, unless Windows scales the
    window for its display, which draws it at its own smaller size and leaves the rest black."""

    _left, _top, width, height = window.bounds
    scale, (border_x, border_y) = scaling.scale, scaling.border
    if scale <= 1.0 or min(width, height, *cua_size) <= 0:
        return cua_size
    ratio_x, ratio_y = (width - 2 * _CUA_INSET) / cua_size[0], (height - 2 * _CUA_INSET) / cua_size[1]
    # The frame's far edges in the window's own pixels, less Cua's crop.
    right = (border_x + width) / scale - border_x - _CUA_INSET
    bottom = (border_y + height) / scale - border_y - _CUA_INSET
    return max(1, min(cua_size[0], int(right / ratio_x))), max(1, min(cua_size[1], int(bottom / ratio_y)))


def cut(shot: Shot, frame: tuple[float, float, float, float]) -> tuple[bytes, tuple[int, int]] | None:
    """The part of *shot* inside *frame* (a window's: left, top, width, height on screen), as Cua pictures a window
    with that frame on Windows: one pixel inside it, the screen's pixels 1:1. What *shot* doesn't show is black.
    A PNG and its size, or None when *shot* shows none of it."""

    from PIL import Image

    left, top, width, height = frame
    size = (round(width) - 2 * _CUA_INSET, round(height) - 2 * _CUA_INSET)
    if min(size) < 1 or min(shot.size) < 1:
        return None
    with Image.open(io.BytesIO(shot.native or shot.image)) as source:
        picture = source.convert("RGB")
    if shot.native:  # The driver's own picture: the model's, before Row-Bot cut it to the part drawn and scaled it.
        per = (shot.shown[0] * picture.width / (shot.cua_size[0] * shot.size[0]),
               shot.shown[1] * picture.height / (shot.cua_size[1] * shot.size[1]))
        limit = (shot.shown[0] * picture.width / shot.cua_size[0], shot.shown[1] * picture.height / shot.cua_size[1])
    else:
        per, limit = (1.0, 1.0), (float(picture.width), float(picture.height))
    (start_x, step_x), (start_y, step_y) = shot._axes()
    if step_x <= 0 or step_y <= 0:
        return None
    # The frame's picture, from the screen point one pixel inside its corner, in the source picture's pixels.
    x0, x1 = ((left + _CUA_INSET + offset - start_x) / step_x * per[0] for offset in (0, size[0]))
    y0, y1 = ((top + _CUA_INSET + offset - start_y) / step_y * per[1] for offset in (0, size[1]))
    shown_x0, shown_y0, shown_x1, shown_y1 = max(0.0, x0), max(0.0, y0), min(limit[0], x1), min(limit[1], y1)
    if shown_x1 - shown_x0 < 1 or shown_y1 - shown_y0 < 1:
        return None
    place = (round((shown_x0 - x0) / (x1 - x0) * size[0]), round((shown_y0 - y0) / (y1 - y0) * size[1]))
    end = (round((shown_x1 - x0) / (x1 - x0) * size[0]), round((shown_y1 - y0) / (y1 - y0) * size[1]))
    canvas = Image.new("RGB", size, (0, 0, 0))
    if end[0] > place[0] and end[1] > place[1]:
        part = picture.crop((round(shown_x0), round(shown_y0), round(shown_x1), round(shown_y1)))
        canvas.paste(part.resize((end[0] - place[0], end[1] - place[1])), place)
    out = io.BytesIO()
    canvas.save(out, "PNG")
    return out.getvalue(), size


def take(window: Window, png: bytes, cua_size: tuple[int, int], elements: tuple[CuaElement, ...],
         scaling: Scaling | None = None, says: str = "", revision: int | None = None) -> Shot:
    """The model's picture of a window: the part of the driver's the window drew, scaled to fit 1280×800
    (never up), as a JPEG.

    Password, code and card fields are covered, as the browser covers them.
    """

    from PIL import Image, ImageDraw

    with Image.open(io.BytesIO(png)) as source:
        picture = source.convert("RGB")
    shown = drawn_part(window, cua_size, scaling) if scaling is not None else cua_size
    if shown != cua_size:
        picture = picture.crop((0, 0, round(shown[0] * picture.width / cua_size[0]),
                                round(shown[1] * picture.height / cua_size[1])))
    scale = min(1.0, MODEL_MAX_WIDTH / picture.width, MODEL_MAX_HEIGHT / picture.height)
    if scale < 1.0:
        picture = picture.resize(
            (max(1, round(picture.width * scale)), max(1, round(picture.height * scale))), Image.LANCZOS,
        )
    shot = Shot(window, cua_size, b"", picture.size, elements, scaling=scaling, shown=shown, says=says,
                revision=revision, native=png)
    draw = ImageDraw.Draw(picture)
    for element in elements:
        if element.password or secret_field(element.role, element.label):
            left, top, right, bottom = shot._box(element)
            if right > left and bottom > top:
                draw.rectangle((left, top, right, bottom), fill=(96, 104, 116))
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=80)
    shot.image = out.getvalue()
    return shot
