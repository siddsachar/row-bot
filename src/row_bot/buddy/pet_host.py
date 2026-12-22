"""The desktop pet's live loop: where its window is, what takes clicks, where it goes.

``BuddyWindowHost`` owns the window's lifecycle; this owns everything that
changes many times a second while the pet is out. One daemon thread ticks at
30 Hz: click-through follows Buddy's silhouette under the cursor, the cursor's
direction feeds Buddy's gaze, eased moves step the window, and ten times a
second the follower decides whether Buddy rides with its window, falls to the
floor or hops to the window you are using. The page reports its hit mask and
whether its bubble is open, and reads the state, through the attested bridge.

The window keeps one size and Buddy one place in it (the bottom centre, with
room for the bubble on both sides), so the bubble and the menu open and close
without moving or resizing a window. Growing it for the bubble drew Buddy up
to 124 DIP (388 sideways) out of place until the page caught up.

Buddy gets out of the way (WP9): while Row-Bot uses the computer the whole
window lets clicks through, so none of Row-Bot's lands on Buddy, and Buddy
hops clear of each place Row-Bot is about to act on; while another app has
the whole screen (a video, a game, a presentation) the window hides.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import replace
from typing import Any, Callable

from .overlay import nearest_screen
from .pet import (
    FOOT,
    PET_HEIGHT,
    PET_WIDTH,
    Follower,
    HitMask,
    Move,
    OtherWindow,
    Rect,
    fall,
    clear_of,
    floor_position,
    hop,
    perch_position,
    window_under,
)
from .pet_native import PetNative

logger = logging.getLogger(__name__)

BUBBLE_WIDTH = 380
BUBBLE_HEIGHT = 236
GAP = 8
#: The bubble's shadow, past its outer side.
SHADOW = 48
#: The window, with the OS helpers that let clicks through everything but Buddy and its open bubble. The bubble's
#: foot is 56 above the window's (overlay.css).
WINDOW_WIDTH = PET_WIDTH + 2 * (GAP + BUBBLE_WIDTH + SHADOW)
WINDOW_HEIGHT = BUBBLE_HEIGHT + 56 + 28
TICK = 1 / 30
DECIDE_EVERY = 0.1
CONFIG_EVERY = 2.0


class PetController:
    def __init__(self, host: Any, native: PetNative | None, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, threaded: bool = True) -> None:
        self._host = host
        self._native = native
        self._clock = clock
        self._sleep = sleep
        self._threaded = threaded
        self._lock = threading.RLock()
        self._window: Any = None
        self._pet = (0.0, 0.0)
        self._side = "right"
        self._expanded = False
        self._mask: HitMask | None = None
        self._through: bool | None = None
        # The scale the window was last placed for, against the main screen's (DIPs here are the main screen's).
        self._ratio = 1.0
        self._follower = Follower()
        self._move: Move | None = None
        self._dragging = False
        # Where in the window the cursor holds Buddy, in the page's own pixels, while Row-Bot carries the window.
        self._grip: tuple[float, float] | None = None
        self._landed = 0
        self._cursor: tuple[float, float] | None = None
        self._cursor_moved = -1e9
        self._last_decide = -1e9
        self._last_quiet = -1e9
        self._following_enabled = True
        self._config_read = -1e9
        self._acting = False
        self._hidden = False
        self._running = False
        self._thread: threading.Thread | None = None

    # Lifecycle ----------------------------------------------------------
    def attach(self, window: Any, x: float, y: float, *, drop: bool = True) -> None:
        """A shown pet window, with Buddy's box at (x, y); it lands where it is unless told otherwise."""
        with self._lock:
            self._window = window
            self._pet = (float(x), float(y))
            self._expanded = False
            self._through = None  # the page's mask stays: it is sent once, perhaps before the window shows
            self._follower = Follower()
            self._move = None
            self._dragging = False
            self._hidden = False
            self._place()
            if self._native is not None:
                self._native.keep_on_top(window)  # put on top again each time it shows
            if drop:
                self._drop(by_hand=False)
            if self._threaded and not self._running:
                self._running = True
                self._thread = threading.Thread(target=self._loop, daemon=True, name="buddy-pet")
                self._thread.start()

    def detach(self, *, closed: bool = False) -> None:
        with self._lock:
            self._running = False
            self._window = None
            self._move = None
            if closed:
                self._mask = None

    def _loop(self) -> None:
        while True:
            with self._lock:
                if not self._running:
                    return
            try:
                self.tick(self._clock())
            except Exception:
                logger.debug("Buddy pet tick failed", exc_info=True)
            self._sleep(TICK)

    # Geometry -----------------------------------------------------------
    def _screens(self):
        return self._host.screen_areas()

    def _factor(self) -> float:
        return self._host._factor()

    def window_at(self, x: float, y: float) -> Rect:
        """The window in DIPs with Buddy's box at (x, y): Buddy stands at its bottom centre.

        Its page is drawn at the scale of the screen it is on, so the window is sized by that scale and
        Buddy's middle and feet stay where they are. Without the OS helpers the room around Buddy would
        take clicks, so that window is only as big as Buddy while nothing is open.
        """
        if self._native is None and not self._expanded:
            return Rect(x, y, PET_WIDTH, PET_HEIGHT)
        ratio, middle = self._ratio, x + PET_WIDTH / 2
        if ratio > 1 and not self._dragging:  # drawn larger than its box: still whole at a screen's edge
            screen = nearest_screen(middle, y + PET_HEIGHT / 2, self._screens())
            half = PET_WIDTH / 2 * ratio
            middle = min(max(middle, screen.x + half), screen.right - half)
        bottom = y + PET_HEIGHT - FOOT + FOOT * ratio
        return Rect(middle - WINDOW_WIDTH * ratio / 2, bottom - WINDOW_HEIGHT * ratio,
                    WINDOW_WIDTH * ratio, WINDOW_HEIGHT * ratio)

    def _scale_ratio(self) -> float:
        return self._native.scale(self._window) / self._factor() if self._native is not None else 1.0

    def _place(self) -> None:
        if self._window is None:
            return
        self._ratio = self._scale_ratio()
        frame = self.window_at(*self._pet)
        if self._native is not None:
            factor = self._factor()
            self._native.place(self._window, Rect(frame.x * factor, frame.y * factor,
                                                  frame.width * factor, frame.height * factor))
        else:
            self._host._on_ui(self._window.move, round(frame.x), round(frame.y))

    def _others(self) -> list[OtherWindow]:
        if self._native is None:
            return []
        factor = self._factor()
        return [OtherWindow(window.id, Rect(window.frame.x / factor, window.frame.y / factor,
                                            window.frame.width / factor, window.frame.height / factor))
                for window in self._native.windows()]

    def _drop(self, *, by_hand: bool = True) -> None:
        """Land on whatever is under Buddy's feet: a window's top edge, else the floor."""
        x, y = self._pet
        feet = (x + PET_WIDTH / 2, y + PET_HEIGHT - FOOT)
        others = self._others()
        target = window_under(feet[0], feet[1], others)
        spot = perch_position(target.frame, x, self._screens()) if target else None
        if spot is None:
            target = None
            spot = floor_position(x, self._screens())
        self._follower.dropped(target, spot[0], by_hand=by_hand)
        if abs(spot[0] - x) + abs(spot[1] - y) < 3:
            return  # already resting there: no landing to replay
        self._move = fall(self._pet, spot, self._clock()) if spot[1] >= y else hop(self._pet, spot, self._clock())

    # Row-Bot at work (from the stage) -------------------------------------
    def acting(self, on: bool) -> None:
        """Row-Bot started or stopped using the computer: no click of its lands on Buddy meanwhile."""
        with self._lock:
            self._acting = bool(on)
            if on and self._window is not None and self._native is not None:
                if self._native.set_click_through(self._window, True):
                    self._through = True

    def clear_of(self, x: float, y: float) -> bool:
        """Row-Bot is about to act at (x, y) in screen pixels: hop clear if Buddy is over it."""
        with self._lock:
            if self._window is None or self._dragging or self._expanded or self._hidden:
                return False
            factor = self._factor()
            spot = clear_of(self._pet, (x / factor, y / factor), self._screens())
            if spot is None:
                return False
            self._follower.dropped(None, spot[0], by_hand=False)
            self._move = hop(self._pet, spot, self._clock())
            return True

    # Page-facing --------------------------------------------------------
    def layout(self, expanded: bool) -> dict[str, Any]:
        """The bubble or menu opened (Buddy stays with its window, its side is settled) or closed."""
        with self._lock:
            self._side = self._bubble_side()
            collapsing = self._expanded and not expanded
            self._expanded = bool(expanded)
            if self._mask is not None and not expanded:
                self._mask = replace(self._mask, bubble=None, menu=None)  # closed: its place takes no more clicks
            if self._native is None and self._window is not None:
                frame = self.window_at(*self._pet)
                self._host._on_ui(self._window.resize, round(frame.width), round(frame.height))
                self._place()
            if collapsing and self._move is None:
                self._drop()  # dragged while open: land now
            return {"side": self._side}

    def _bubble_side(self) -> str:
        """Which side of Buddy has room for the bubble; settled while one is open."""
        if self._expanded:
            return self._side
        screen = min(self._screens() or [None], key=lambda area: 0 if area is None else area.distance_squared(
            self._pet[0], self._pet[1]))
        room_right = (screen.right - (self._pet[0] + PET_WIDTH / 2)) if screen else 10**6
        return "right" if room_right >= (PET_WIDTH / 2 + GAP + BUBBLE_WIDTH) * self._ratio else "left"

    def hit(self, mask: HitMask) -> None:
        with self._lock:
            self._mask = mask

    def drag(self, phase: str) -> bool:
        """A drag starts, moves or ends: whether the window follows the cursor here, or the page moves it."""
        with self._lock:
            if phase == "start":
                self._dragging = True
                self._move = None
                self._grip = self._held()
            elif phase == "move":
                self._carry()
            elif self._dragging:
                self._carry()
                self._dragging = False
                if not self._expanded:
                    self._drop()
            return self._grip is not None

    def _held(self) -> tuple[float, float] | None:
        """What to carry the window by; none where every screen has one scale: the page moves it there."""
        native = self._native
        if native is None or self._window is None or not native.mixed_scales():
            return None
        point, frame, scale = native.cursor(), native.frame(self._window), native.scale(self._window)
        return ((point[0] - frame.x) / scale, (point[1] - frame.y) / scale) if point and frame else None

    def _carry(self) -> None:
        """Put the window where the cursor keeps hold of the same spot on Buddy, at this screen's scale. A page
        can't: its coordinates jump where screens of different scales meet."""
        point = self._native.cursor() if self._dragging and self._grip is not None else None
        if point is None:
            return
        scale, factor = self._native.scale(self._window), self._factor()
        self._ratio = scale / factor
        left, top = point[0] - self._grip[0] * scale, point[1] - self._grip[1] * scale
        self._native.place(self._window, Rect(left, top, WINDOW_WIDTH * scale, WINDOW_HEIGHT * scale))
        self.moved(left / factor, top / factor)

    def moved(self, x: float, y: float) -> None:
        """The window moved (a drag, in DIPs): Buddy's box moved with it."""
        with self._lock:
            if self._move is not None or self._window is None:
                return
            frame = self.window_at(*self._pet)
            self._pet = (self._pet[0] + float(x) - frame.x, self._pet[1] + float(y) - frame.y)

    @property
    def out(self) -> bool:
        """Buddy is out on the desktop: the stage then draws no Buddy of its own (one Buddy on screen)."""
        with self._lock:
            return self._window is not None

    def position(self) -> tuple[float, float]:
        """Buddy's box on screen, in DIPs."""
        with self._lock:
            return self._pet

    def state(self) -> dict[str, Any]:
        with self._lock:
            now = self._clock()
            cursor = None
            if self._cursor is not None:
                cursor = {"x": round(self._cursor[0], 1), "y": round(self._cursor[1], 1),
                          "age": round(min(60.0, now - self._cursor_moved), 2)}
            return {"side": self._bubble_side(), "cursor": cursor, "landed": self._landed,
                    "perched": self._follower.perched_on is not None,
                    "following": self._following_enabled and self._follower.following}

    # The loop -----------------------------------------------------------
    def tick(self, now: float) -> None:
        with self._lock:
            window = self._window
            if window is None:
                return
            if self._move is None and not self._dragging and self._scale_ratio() != self._ratio:
                self._place()  # on a screen with another scale now
            if self._move is not None:
                self._pet = self._move.at(now)
                self._place()
                if self._move.done(now):
                    self._landed += 1
                    self._move = None
                    self._host.pet_rest(*self._pet)
            if self._stand_down(now):
                return
            self._track_cursor(now)
            if now - self._config_read >= CONFIG_EVERY:
                self._config_read = now
                try:
                    self._following_enabled = self._host._load_config().get("follow_windows", True) is not False
                except Exception:
                    pass
            if (self._move is None and not self._dragging and not self._acting
                    and now - self._last_decide >= DECIDE_EVERY):
                self._last_decide = now
                self._decide(now)

    def _stand_down(self, now: float) -> bool:
        """Hide while another app has the whole screen, and come back when it ends; whether hidden.

        Not while Row-Bot's stage is up: Windows counts that screen-sized window as a full-screen
        app, and Buddy vanished as Row-Bot started using the computer.
        """
        native = self._native
        if native is None or now - self._last_quiet < DECIDE_EVERY:
            return self._hidden
        self._last_quiet = now
        hide = not self._dragging and not self._acting and native.full_screen()
        if hide != self._hidden:
            self._hidden = hide
            self._host._on_ui(native.show, self._window, not hide)
        return self._hidden

    def _track_cursor(self, now: float) -> None:
        native = self._native
        if native is None:
            return
        point = native.cursor()
        frame = native.frame(self._window)
        if point is None or frame is None:
            return
        scale = native.scale(self._window)
        local = ((point[0] - frame.x) / scale, (point[1] - frame.y) / scale)
        relative = (local[0] - (frame.width / scale - PET_WIDTH) / 2, local[1] - (frame.height / scale - PET_HEIGHT))
        if self._cursor is None or abs(relative[0] - self._cursor[0]) + abs(relative[1] - self._cursor[1]) > 0.5:
            self._cursor_moved = now
        self._cursor = relative
        # Only Buddy's silhouette and its open bubble take clicks (nothing does until the page says where they
        # are); a drag keeps them; none while Row-Bot acts.
        inside = not self._acting and (self._dragging or (self._mask is not None and self._mask.hit(*local)))
        through = not inside
        if through != self._through and native.set_click_through(self._window, through):
            self._through = through

    def _decide(self, now: float) -> None:
        native = self._native
        if native is None:
            return
        busy = self._expanded or self._dragging
        foreground = native.foreground()
        factor = self._factor()
        if foreground is not None:
            foreground = OtherWindow(foreground.id, Rect(foreground.frame.x / factor, foreground.frame.y / factor,
                                                         foreground.frame.width / factor,
                                                         foreground.frame.height / factor))
        windows: dict[int, OtherWindow] = {}
        if self._follower.perched_on is not None:
            windows = {window.id: window for window in self._others()}
        decision = self._follower.decide(now=now, enabled=self._following_enabled, foreground=foreground,
                                         windows=windows, pet=self._pet, screens=self._screens(), busy=busy)
        if decision is None:
            return
        kind, spot = decision
        if kind == "ride":
            self._pet = (float(spot[0]), float(spot[1]))
            self._place()
        elif kind == "fall":
            self._move = fall(self._pet, spot, now)
        else:
            self._move = hop(self._pet, spot, now)
