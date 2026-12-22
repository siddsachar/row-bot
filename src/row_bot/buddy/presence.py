"""Buddy's presence on the screen: what Row-Bot is doing and about to do, for the stage to draw.

Computer use publishes small events here *before* it acts (the spark flies to the point while the
action waits its short lead), and its state as it changes. The stage windows of the desktop app read
them over ``/api/v1/presence/live``, which only this computer's own app may open. The events hold only
what computer use already has: a point and a window's box in screen coordinates, the words it is about
to type into an ordinary field, and short labels. Nothing here is stored or logged, and an event never
leaves this computer.

Coordinates are the screen's: physical pixels on Windows (the server is per-monitor aware), points on
macOS, as ``computer_use.screen`` gives them.
"""

from __future__ import annotations

import asyncio
import math
import threading
from collections import deque
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Sequence

KINDS = ("state", "point", "type", "carry", "caption", "card", "annotate", "clear", "lapse", "replay")
STATES = ("listening", "thinking", "acting", "paused", "waiting", "done")
SHAPES = ("circle", "arrow", "box", "label")
SURFACES = ("stage", "pill")
# How long an action waits after its event, so the spark arrives first (Settings › Buddy › Motion).
MOTION_LEAD = {"quiet": 0.32, "normal": 0.22, "expressive": 0.15}
LIMIT = 64
# Teach marks kept for a stage that opens late.
MARKS = 8
# A stage's stream ends after this long and the page opens it again (no connection lives for ever).
STREAM_SECONDS = 300.0
_TEXT_LIMITS = {"label": 80, "app": 80, "why": 80, "text": 200, "title": 80, "body": 280}
_COORDINATE_LIMIT = 1_000_000.0


def _text(value: object, field: str) -> str:
    words = " ".join(str(value or "").split())
    limit = _TEXT_LIMITS[field]
    return words if len(words) <= limit else words[: limit - 1].rstrip() + "…"


def _number(value: object) -> float:
    number = float(value)  # type: ignore[arg-type]
    if not math.isfinite(number) or abs(number) > _COORDINATE_LIMIT:
        raise ValueError("a presence coordinate must be a finite screen position")
    return round(number, 1)


def _rect(value: Sequence[float] | None) -> list[float] | None:
    if value is None:
        return None
    x, y, width, height = (_number(item) for item in value)
    if width < 0 or height < 0:
        raise ValueError("a presence box has no negative size")
    return [x, y, width, height]


def _points(values: Sequence[Sequence[float]]) -> list[list[float]]:
    points = [[_number(x), _number(y)] for x, y in values][:16]
    if not points:
        raise ValueError("an annotation needs a box or points")
    return points


#: The most boxes of the window's content a state event carries (the stage keeps its notes off them).
MOST_BUSY = 160


def state(kind: str, *, conversation_id: str = "", label: str = "", app: str = "",
          rect: Sequence[float] | None = None, mark: Sequence[float] | None = None,
          busy: Sequence[Sequence[float]] | None = None) -> dict[str, Any]:
    """Row-Bot's state: the pill's words, the app and window it works in, the point it waits on.

    *busy*: where the window shows something (boxes only, never what they say), so Buddy's notes find
    empty space first.
    """

    if kind not in STATES:
        raise ValueError(f"unknown presence state {kind!r}")
    event: dict[str, Any] = {"kind": "state", "state": kind, "conversation_id": conversation_id[:256],
                             "label": _text(label, "label"), "app": _text(app, "app"), "rect": _rect(rect)}
    if mark is not None:
        event["x"], event["y"] = _number(mark[0]), _number(mark[1])
    if busy:
        event["busy"] = [box for box in (_rect(item) for item in list(busy)[:MOST_BUSY]) if box]
    return event


def point(x: float, y: float, *, why: str = "", rect: Sequence[float] | None = None,
          done: bool = False) -> dict[str, Any]:
    """Row-Bot is about to click, scroll or drag here (*why*: "Clicking "D14""); with *done*, it has."""

    event = {"kind": "point", "x": _number(x), "y": _number(y), "why": _text(why, "why"), "rect": _rect(rect)}
    if done:
        event["done"] = True
    return event


def typing(text: str, *, rect: Sequence[float] | None = None, at: Sequence[float] | None = None) -> dict[str, Any]:
    """Row-Bot is about to type *text* (never a secret field's: computer use refuses those first)."""

    event: dict[str, Any] = {"kind": "type", "text": _text(text, "text"), "rect": _rect(rect)}
    if at is not None:
        event["x"], event["y"] = _number(at[0]), _number(at[1])
    return event


def carry(start: Sequence[float], end: Sequence[float], *, label: str = "") -> dict[str, Any]:
    """Something moves from one place to another (a drag, or text taken to another app)."""

    return {"kind": "carry", "points": _points([start, end]), "label": _text(label, "label")}


def caption(text: str, *, near: Sequence[float] | None = None) -> dict[str, Any]:
    return {"kind": "caption", "text": _text(text, "text"), "rect": _rect(near)}


def card(title: str, body: str = "", *, near: Sequence[float] | None = None) -> dict[str, Any]:
    """A short result beside the window it is about."""

    return {"kind": "card", "title": _text(title, "title"), "body": _text(body, "body"), "rect": _rect(near)}


def annotate(shape: str, *, rect: Sequence[float] | None = None, points: Sequence[Sequence[float]] | None = None,
             text: str = "") -> dict[str, Any]:
    """Teach mode's marks: a circle, box or label on a box, or an arrow along points."""

    if shape not in SHAPES:
        raise ValueError(f"unknown annotation {shape!r}")
    if shape == "arrow":
        return {"kind": "annotate", "shape": shape, "points": _points(points or ()), "text": _text(text, "text")}
    if rect is None:
        raise ValueError("this annotation needs a box")
    return {"kind": "annotate", "shape": shape, "rect": _rect(rect), "text": _text(text, "text")}


def clear() -> dict[str, Any]:
    return {"kind": "clear"}


def lapse(text: str = "") -> dict[str, Any]:
    """Teach mode's marks go: the window they were drawn on moved, closed or was covered. "Show again" stays, with
    *text* when showing them again didn't work."""

    return {"kind": "lapse", "text": _text(text, "text")}


def replay() -> dict[str, Any]:
    """The marks just drawn again walk from the first step."""

    return {"kind": "replay"}


class _Watch:
    """One stream's wake-up: set from any thread, awaited on the stream's loop."""

    def __init__(self, bus: "PresenceBus", loop: asyncio.AbstractEventLoop) -> None:
        self._bus = bus
        self._loop = loop
        self._event = asyncio.Event()

    def notify(self) -> None:
        try:
            self._loop.call_soon_threadsafe(self._event.set)
        except RuntimeError:
            pass  # The stream's loop has closed.

    async def changed(self, timeout: float) -> bool:
        try:
            await asyncio.wait_for(self._event.wait(), timeout)
        except asyncio.TimeoutError:
            return False
        self._event.clear()
        return True

    def close(self) -> None:
        self._bus._unwatch(self)


class PresenceBus:
    """The latest presence events in order, the stage surfaces showing them, and their lead time."""

    def __init__(self, *, motion: Callable[[], str] | None = None, limit: int = LIMIT) -> None:
        self._lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=limit)
        self._seq = 0
        self._watches: set[_Watch] = set()
        self._surfaces = dict.fromkeys(SURFACES, 0)
        self._listeners: list[Callable[[dict[str, int]], None]] = []
        # Teach mode's marks stay until cleared or the next run starts, so the person can follow them.
        self._marks: list[dict[str, Any]] = []
        self._lapsed: dict[str, Any] | None = None
        self._done = True
        self._motion = motion or _buddy_motion

    def publish(self, event: dict[str, Any]) -> dict[str, Any]:
        if event.get("kind") not in KINDS:
            raise ValueError("unknown presence event")
        with self._lock:
            self._seq += 1
            stored = {"schema_version": 1, "seq": self._seq, **event}
            self._events.append(stored)
            kind = event["kind"]
            if kind == "clear" or (kind == "state" and self._done and event.get("state") != "done"):
                self._marks.clear()
                self._lapsed = None
            if kind == "state":
                self._done = event.get("state") == "done"
            elif kind == "annotate":
                self._marks = [*([] if self._lapsed else self._marks), stored][-MARKS:]
                self._lapsed = None
            elif kind == "lapse" and self._marks:
                self._lapsed = stored
            watches = list(self._watches)
        for watch in watches:
            watch.notify()
        return stored

    def scene(self) -> list[dict[str, Any]]:
        """What a stage that opens now draws: teach marks still up, then everything since the latest state."""

        with self._lock:
            events = list(self._events)
            marks = [*self._marks, *([self._lapsed] if self._lapsed else [])]
        start = max((index for index, event in enumerate(events) if event["kind"] == "state"), default=0)
        cleared = max((index for index, event in enumerate(events) if event["kind"] == "clear"), default=-1)
        # What a clear took away is never drawn again.
        latest = events[start:] if cleared <= start else [events[start], *events[cleared:]]
        first = latest[0]["seq"] if latest else math.inf
        return [mark for mark in marks if mark["seq"] < first] + latest

    def marked(self) -> bool:
        """Teach marks are up (the stage stays open longer after the run, for the person to follow them)."""

        with self._lock:
            return bool(self._marks)

    def marked_since(self, seq: int) -> bool:
        """Teach marks were drawn after *seq* ("Show again"), and are up."""

        with self._lock:
            return bool(self._marks) and self._marks[-1]["seq"] > seq

    def after(self, seq: int) -> list[dict[str, Any]] | None:
        """The events after *seq*, or None when some of them are gone (the reader starts from the scene)."""

        with self._lock:
            events = list(self._events)
            latest = self._seq
        if seq >= latest:
            return []
        newer = [event for event in events if event["seq"] > seq]
        return newer if newer and newer[0]["seq"] == seq + 1 else None

    @property
    def seq(self) -> int:
        with self._lock:
            return self._seq

    def watch(self, loop: asyncio.AbstractEventLoop) -> _Watch:
        watch = _Watch(self, loop)
        with self._lock:
            self._watches.add(watch)
        return watch

    def _unwatch(self, watch: _Watch) -> None:
        with self._lock:
            self._watches.discard(watch)

    # ── The surfaces showing the events ──────────────────────────────────────

    @contextmanager
    def showing(self, surface: str) -> Iterator[None]:
        """A stage or pill page reads the events for as long as this lasts."""

        if surface not in SURFACES:
            raise ValueError("unknown presence surface")
        self._change(surface, 1)
        try:
            yield
        finally:
            self._change(surface, -1)

    def _change(self, surface: str, step: int) -> None:
        with self._lock:
            self._surfaces[surface] = max(0, self._surfaces[surface] + step)
            counts = dict(self._surfaces)
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(counts)
            except Exception:  # A listener's trouble never breaks a stream.
                pass

    def surfaces(self) -> dict[str, int]:
        with self._lock:
            return dict(self._surfaces)

    def listen(self, listener: Callable[[dict[str, int]], None]) -> Callable[[], None]:
        """Hear the surfaces come and go; returns the call that stops listening."""

        with self._lock:
            self._listeners.append(listener)

        def stop() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return stop

    def lead(self) -> float:
        """Seconds an action waits after its event: none when no stage draws it."""

        if not self.surfaces()["stage"]:
            return 0.0
        try:
            motion = self._motion()
        except Exception:
            motion = "normal"
        return MOTION_LEAD.get(motion, MOTION_LEAD["normal"])


def _buddy_motion() -> str:
    from row_bot.buddy.config import get_buddy_config

    return str(get_buddy_config().get("animation_intensity") or "normal")


_BUS: PresenceBus | None = None
_BUS_LOCK = threading.Lock()


def bus() -> PresenceBus:
    """This server's one presence bus (one computer, one stage)."""

    global _BUS
    with _BUS_LOCK:
        if _BUS is None:
            _BUS = PresenceBus()
        return _BUS
