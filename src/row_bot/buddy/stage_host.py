"""Buddy's stage in the app window's process (WP2): a click-through layer per display, and the pill.

While computer use runs, the server asks (through the launcher) for the stage. Each display gets one
transparent, always-on-top window that never takes a click or the focus, showing the overlay page as
``?surface=stage``: the spark, ghost text, cards and marks, drawn from the presence stream. One small pill
window (``?surface=pill``) holds Buddy, what Row-Bot is doing and Stop; it never takes the focus either,
so the app Row-Bot works in keeps its keyboard. While it asks for the person's OK it may grow, up to a third of the
display, to show the whole request.

The windows open hidden and show once their page says it has drawn (``stage_ready``), so a page that
can't load never leaves a blank window up; the pill page asks to move to the display Row-Bot works on, and
to the other edge when Row-Bot is about to click under it. The stage page closes everything after Row-Bot
is done (``stage_done``), and the server closes it too a moment later. Without the OS helpers (a window
that could take clicks) there is no stage: computer use keeps its Tk Stop bar.

Once Row-Bot is done, the stage's own buttons (a card's Dismiss, teach mode's Show again) take clicks: the
page says where they are (``stage_hit``), and the stage window takes clicks only while the pointer is over
one of them. While Row-Bot works the page sends none, and a new run makes every stage window click-through
again before anything else.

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
# While it asks for an OK the pill may grow to show the whole request, to this share of the display.
PILL_SHARE = 1 / 3
SIDES = ("top", "bottom")
# How often the pointer is checked while the stage has buttons, and at most how many it may have.
HIT_POLL_SECONDS = 0.04
MOST_HITS = 8


def _box(display: ScreenArea) -> str:
    return ",".join(str(int(round(value))) for value in (display.x, display.y, display.width, display.height))


def surface_url(port: int, surface: str, display: ScreenArea, displays: Iterable[ScreenArea] = (), *,
                pet: bool = False) -> str:
    """The overlay page as a stage (its display) or the pill (its display, and every display it may move to).

    ``pet``: the desktop pet is out, so the stage draws no Buddy of its own.
    """

    url = f"{buddy_overlay_url(port)}?surface={surface}&display={_box(display)}"
    every = ";".join(_box(area) for area in displays)
    url = f"{url}&displays={every}" if every else url
    return f"{url}&pet=1" if pet else url


def pill_frame(display: ScreenArea, scale: float, side: str, tall: float = PILL_HEIGHT) -> Rect:
    """The pill's frame on a display (screen units), centred at its top or bottom edge; *tall* in CSS pixels, never
    below the pill's own height or above its share of the display."""

    scale = scale if scale > 0 else 1.0
    tall = max(PILL_HEIGHT, min(tall, display.height / scale * PILL_SHARE))
    width, height, margin = PILL_WIDTH * scale, tall * scale, PILL_MARGIN * scale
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
        poll_every: float | None = HIT_POLL_SECONDS,
    ) -> None:
        self._create_window = create_window
        self._screens = screens
        self._attach = attach
        self._port = int(port)
        self._native = native
        self._log = log
        self._windows_os = (platform or sys.platform) == "win32"
        self._on_ui = on_ui_thread or _ui_thread_runner(platform or sys.platform)
        self._lock = threading.RLock()
        # Each window: (surface, display it covers or sits on).
        self._windows: dict[Any, tuple[str, ScreenArea]] = {}
        self._displays: list[ScreenArea] = []
        self._side = "top"
        # The desktop pet, which gets out of Row-Bot's way while the stage is up (acting, clear_of).
        self._pet = pet
        # The stage's buttons once Row-Bot is done (screen units), and whether each window is click-through.
        self._hits: dict[Any, list[Rect]] = {}
        self._through: dict[Any, bool] = {}
        self._poll_every = poll_every
        self._polling: threading.Event | None = None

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
                self._hits.clear()  # A new run: the stage takes no click at all.
                self.track()
                return True
            displays = [area for area in self._screens() if area.width > 0 and area.height > 0]
            if not displays:
                return False
            self._displays, self._side = displays, "top"
        self._native.float_over_apps((STAGE_TITLE, PILL_TITLE))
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
            "url": surface_url(self._port, surface, display, self._displays if pill else (),
                               pet=not pill and self._pet is not None and self._pet.out),
            "width": PILL_WIDTH if pill else 200,
            "height": PILL_HEIGHT if pill else 200,
            "frameless": True, "transparent": True, "on_top": True, "focus": False, "hidden": True,
            "resizable": False, "shadow": False, "easy_drag": False, "min_size": (100, 40),
        }
        if self._windows_os:
            # pywebview shows a transparent window as its page starts to load, hidden or not, and until
            # ``prepare`` it is a white box: it opens below the screens, and goes to its place once drawn.
            options.update(x=int(display.x), y=int(max(area.bottom for area in self._displays)))
            options["on_top"] = False  # ``reveal`` puts it on top; WinForms would activate the window to do it.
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

    def track(self) -> bool:
        """One look at the pointer: a stage window takes clicks only while it is over one of its buttons.
        Whether any stage window still has buttons."""

        native = self._native
        if native is None:
            return False
        with self._lock:
            hits = {window: list(rects) for window, rects in self._hits.items()}
            stages = [window for window, (surface, _display) in self._windows.items() if surface == "stage"]
        cursor = native.cursor() if hits else None
        for window in stages:
            over = cursor is not None and any(rect.contains(*cursor) for rect in hits.get(window, ()))
            if self._through.get(window, True) != (not over):
                native.set_click_through(window, not over)
                self._through[window] = not over
        return bool(hits)

    def _poll(self) -> None:
        if self._poll_every is None:
            return
        with self._lock:
            if self._polling is not None or not self._hits:
                return
            stop = self._polling = threading.Event()

        def run() -> None:
            while not stop.wait(self._poll_every) and self.track():
                pass
            with self._lock:
                if self._polling is stop:
                    self._polling = None

        threading.Thread(target=run, name="buddy-stage-hits", daemon=True).start()

    def hide(self) -> bool:
        with self._lock:
            if self._polling is not None:
                self._polling.set()
                self._polling = None
            self._hits.clear()
            self._through.clear()
            windows, self._windows = list(self._windows), {}
        for window in windows:
            try:
                window.destroy()
            except Exception:
                pass
        self._tell_pet("acting", False)
        return True

    def _frame(self, window: Any, surface: str, display: ScreenArea, tall: float = PILL_HEIGHT) -> Rect:
        if surface == "stage":
            return Rect(display.x, display.y, display.width, display.height)
        scale = self._native.scale(window) if self._native is not None else 1.0
        return pill_frame(display, scale, self._side, tall)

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
            native.on_every_space(window)  # It shows where Row-Bot works, whichever desktop that is on.
            # The stage never takes a click; the pill takes clicks (Stop) but never the focus.
            native.set_click_through(window, surface == "stage")
            native.place(window, self._frame(window, surface, display))
            self._on_ui(native.reveal, window)
            return {"accepted": True}
        if (action == "stage_pill" and surface == "pill" and set(payload) - {"height"} == {"action", "side", "display"}
                and payload["side"] in SIDES):
            tall = payload.get("height", PILL_HEIGHT)
            if not isinstance(tall, (int, float)) or isinstance(tall, bool) or not math.isfinite(tall):
                return None
            target = next((area for area in self._displays if _same(area, payload["display"])), None)
            if target is None:
                return None
            with self._lock:
                self._side = payload["side"]
                self._windows[window] = (surface, target)
            native.place(window, self._frame(window, surface, target, tall))
            return {"accepted": True}
        if (action == "stage_target" and surface == "pill" and set(payload) == {"action", "x", "y"}
                and all(isinstance(payload[key], (int, float)) and not isinstance(payload[key], bool)
                        and math.isfinite(payload[key]) for key in ("x", "y"))):
            self._tell_pet("clear_of", float(payload["x"]), float(payload["y"]))
            return {"accepted": True}
        if action == "stage_hit" and surface == "stage" and set(payload) == {"action", "rects"}:
            rects = _hits(payload["rects"], display)
            if rects is None:
                return None
            with self._lock:
                if rects:
                    self._hits[window] = rects
                else:
                    self._hits.pop(window, None)
            self.track()
            self._poll()
            return {"accepted": True}
        if action == "stage_done" and set(payload) == {"action"}:
            self.hide()
            return {"accepted": True}
        return None


def _hits(value: object, display: ScreenArea) -> list[Rect] | None:
    """A stage page's buttons: at most a few boxes on its own display (screen units), or None if malformed."""

    if not isinstance(value, list) or len(value) > MOST_HITS:
        return None
    rects: list[Rect] = []
    for box in value:
        if not (isinstance(box, list) and len(box) == 4 and all(
                isinstance(item, (int, float)) and not isinstance(item, bool) and math.isfinite(item) for item in box)):
            return None
        rect = Rect(*(float(item) for item in box))
        if (rect.width <= 0 or rect.height <= 0 or rect.x < display.x or rect.y < display.y
                or rect.right > display.x + display.width or rect.bottom > display.y + display.height):
            return None
        rects.append(rect)
    return rects


def stage_callback(host: StageHost, window: Any) -> Callable[[dict[str, Any]], dict[str, Any] | None]:
    """The bridge's ``buddy_pet`` for one stage or pill window: only the stage's own requests."""

    return lambda payload: host.page(window, payload)
