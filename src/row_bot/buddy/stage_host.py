"""Buddy's stage in the app window's process (WP2): a click-through layer per display, and the pill.

While computer use runs, the server asks (through the launcher) for the stage. Each display gets one
transparent, always-on-top window that never takes a click or the focus, showing the overlay page as
``?surface=stage``: the spark, ghost text, cards and marks, drawn from the presence stream. One small pill
window (``?surface=pill``) holds Buddy, what Row-Bot is doing and Stop; it never takes the focus either,
so the app Row-Bot works in keeps its keyboard.

The windows open hidden and show once their page says it has drawn (``stage_ready``), so a page that
can't load never leaves a blank window up; the pill page asks to move to the display Row-Bot works on, and
to the other edge when Row-Bot is about to click under it. The stage page closes everything after Row-Bot
is done (``stage_done``), and the server closes it too a moment later. Without the OS helpers (a window
that could take clicks) there is no stage: computer use keeps its Tk Stop bar.

The model's pictures are pictures of one app window, so the stage is never in them; computer use also
never offers these windows as apps (their titles). Row-Bot's own screen recordings show it, as they show
what Row-Bot did.
"""

from __future__ import annotations

import math
import sys
import threading
from typing import Any, Callable, Iterable

from .native_host import _ui_thread_runner, buddy_overlay_url
from .overlay import ScreenArea
from .pet import Rect
from .pet_native import PetNative

STAGE_TITLE = "Row-Bot stage"
PILL_TITLE = "Row-Bot pill"
# The pill's size and its gap from the display's edge, in CSS pixels.
PILL_WIDTH, PILL_HEIGHT, PILL_MARGIN = 480, 64, 12
SIDES = ("top", "bottom")


def _box(display: ScreenArea) -> str:
    return ",".join(str(int(round(value))) for value in (display.x, display.y, display.width, display.height))


def surface_url(port: int, surface: str, display: ScreenArea, displays: Iterable[ScreenArea] = ()) -> str:
    """The overlay page as a stage (its display) or the pill (its display, and every display it may move to)."""

    url = f"{buddy_overlay_url(port)}?surface={surface}&display={_box(display)}"
    every = ";".join(_box(area) for area in displays)
    return f"{url}&displays={every}" if every else url


def pill_frame(display: ScreenArea, scale: float, side: str) -> Rect:
    """The pill's frame on a display (screen units), centred at its top or bottom edge."""

    scale = scale if scale > 0 else 1.0
    width, height, margin = PILL_WIDTH * scale, PILL_HEIGHT * scale, PILL_MARGIN * scale
    x = display.x + (display.width - width) / 2
    y = display.y + margin if side == "top" else display.y + display.height - height - margin
    return Rect(round(x), round(y), round(width), round(height))


def _same(display: ScreenArea, box: object) -> bool:
    return (isinstance(box, list) and len(box) == 4
            and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in box)
            and [round(value) for value in box] == [display.x, display.y, display.width, display.height])


class StageHost:
    """The stage windows: opened on demand, shown when drawn, closed when Row-Bot is done."""

    def __init__(
        self,
        *,
        create_window: Callable[..., Any],
        screens: Callable[[], Iterable[ScreenArea]],
        attach: Callable[[Any], Any] | None,
        port: int,
        native: PetNative | None,
        log: Callable[[str], None] = lambda _message: None,
        platform: str | None = None,
        on_ui_thread: Callable[..., Any] | None = None,
        pet: Any = None,
    ) -> None:
        self._create_window = create_window
        self._screens = screens
        self._attach = attach
        self._port = int(port)
        self._native = native
        self._log = log
        self._on_ui = on_ui_thread or _ui_thread_runner(platform or sys.platform)
        self._lock = threading.RLock()
        # Each window: (surface, display it covers or sits on).
        self._windows: dict[Any, tuple[str, ScreenArea]] = {}
        self._displays: list[ScreenArea] = []
        self._side = "top"
        # The desktop pet, which gets out of Row-Bot's way while the stage is up (acting, clear_of).
        self._pet = pet

    def _tell_pet(self, method: str, *args: Any) -> None:
        if self._pet is not None:
            try:
                getattr(self._pet, method)(*args)
            except Exception as exc:
                self._log(f"stage couldn't move Buddy aside: {exc}")

    @property
    def open(self) -> bool:
        with self._lock:
            return bool(self._windows)

    def show(self) -> bool:
        """Open the stage on every display and the pill on the first; whether there is one."""

        if self._native is None:
            return False
        with self._lock:
            if self._windows:
                return True
            displays = [area for area in self._screens() if area.width > 0 and area.height > 0]
            if not displays:
                return False
            self._displays, self._side = displays, "top"
        opened = [self._open("stage", display) for display in displays]
        pill = self._open("pill", displays[0])
        if pill and any(opened):
            self._tell_pet("acting", True)
            return True
        self.hide()
        return False

    def _open(self, surface: str, display: ScreenArea) -> bool:
        pill = surface == "pill"
        options = {
            "title": PILL_TITLE if pill else STAGE_TITLE,
            "url": surface_url(self._port, surface, display, self._displays if pill else ()),
            "width": PILL_WIDTH if pill else 200,
            "height": PILL_HEIGHT if pill else 200,
            "frameless": True, "transparent": True, "on_top": True, "focus": False, "hidden": True,
            "resizable": False, "shadow": False, "easy_drag": False, "min_size": (100, 40),
        }
        try:
            window = self._create_window(**options)
        except Exception as exc:
            self._log(f"stage {surface} window failed: {exc}")
            return False
        with self._lock:
            self._windows[window] = (surface, display)
        try:
            window.events.closed += lambda *_args: self._forget(window)
        except Exception:
            pass
        if self._attach is not None:
            try:
                self._attach(window)
            except Exception as exc:
                self._log(f"stage bridge unavailable: {exc}")
        return True

    def _forget(self, window: Any) -> None:
        with self._lock:
            self._windows.pop(window, None)

    def hide(self) -> bool:
        with self._lock:
            windows, self._windows = list(self._windows), {}
        for window in windows:
            try:
                window.destroy()
            except Exception:
                pass
        self._tell_pet("acting", False)
        return True

    def _frame(self, window: Any, surface: str, display: ScreenArea) -> Rect:
        if surface == "stage":
            return Rect(display.x, display.y, display.width, display.height)
        scale = self._native.scale(window) if self._native is not None else 1.0
        return pill_frame(display, scale, self._side)

    def page(self, window: Any, payload: dict[str, Any]) -> dict[str, Any] | None:
        """A stage or pill page's request through its bridge."""

        with self._lock:
            known = self._windows.get(window)
        native = self._native
        if known is None or native is None:
            return None
        surface, display = known
        action = payload.get("action")
        if action == "stage_ready" and set(payload) == {"action"}:
            native.prepare(window)
            # The stage never takes a click; the pill takes clicks (Stop) but never the focus.
            native.set_click_through(window, surface == "stage")
            native.place(window, self._frame(window, surface, display))
            self._on_ui(window.show)
            return {"accepted": True}
        if (action == "stage_pill" and surface == "pill" and set(payload) == {"action", "side", "display"}
                and payload["side"] in SIDES):
            target = next((area for area in self._displays if _same(area, payload["display"])), None)
            if target is None:
                return None
            with self._lock:
                self._side = payload["side"]
                self._windows[window] = (surface, target)
            native.place(window, self._frame(window, surface, target))
            return {"accepted": True}
        if (action == "stage_target" and surface == "pill" and set(payload) == {"action", "x", "y"}
                and all(isinstance(payload[key], (int, float)) and not isinstance(payload[key], bool)
                        and math.isfinite(payload[key]) for key in ("x", "y"))):
            self._tell_pet("clear_of", float(payload["x"]), float(payload["y"]))
            return {"accepted": True}
        if action == "stage_done" and set(payload) == {"action"}:
            self.hide()
            return {"accepted": True}
        return None


def stage_callback(host: StageHost, window: Any) -> Callable[[dict[str, Any]], dict[str, Any] | None]:
    """The bridge's ``buddy_pet`` for one stage or pill window: only the stage's own requests."""

    return lambda payload: host.page(window, payload)
