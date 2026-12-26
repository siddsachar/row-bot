"""Buddy's pill in place of the Tk Stop bar while the stage is up (WP5); the Tk bar whenever it isn't.

The Tk helper always runs: its Esc and its watch of the person's own input stay exactly as they were. Only
its bar hides, and only while Buddy's pill (a page of the desktop app's stage, with its own Stop button)
is reading the presence stream. The pill is asked for through the launcher; when there is no launcher (the
browser or server mode), it doesn't come within ``FALLBACK_SECONDS``, or it goes away mid-run (its window
closed or crashed), the Tk bar shows at once.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from row_bot.buddy import presence
from row_bot.computer_use.control_bar import ControlBar

logger = logging.getLogger(__name__)

# How long the pill has to come up before the Tk bar shows instead.
FALLBACK_SECONDS = 2.0
# After a session ends, the stage closes this long later unless another one has begun;
# later when teach marks are up, so the person can follow them.
CLOSE_AFTER_SECONDS = 3.0
TAUGHT_SECONDS = 30.0


def ask_launcher(show: bool) -> bool:
    """Ask the desktop app's launcher to open or close the stage windows; whether it will."""

    from row_bot.access.launcher_control import request_stage

    return request_stage(show).accepted


def ask_layers(leave: bool) -> bool:
    """Ask the desktop app's window to leave its layers out of copies of the screen, or put them back (``captures``)."""

    from row_bot.access.launcher_control import request_layers

    return request_layers(leave).accepted


def _later(seconds: float, work: Callable[[], None]) -> Callable[[], None]:
    timer = threading.Timer(seconds, work)
    timer.daemon = True
    timer.start()
    return timer.cancel


def _soon(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True, name="row-bot-stage").start()


class StageBar:
    """A ``ControlBar`` for computer use: the pill when the stage shows it, the Tk bar otherwise."""

    def __init__(
        self,
        *,
        on_stop: Callable[[str], None],
        on_input: Callable[[str], None],
        helper: Any | None = None,
        ask_stage: Callable[[bool], bool] = ask_launcher,
        ask_window: Callable[[bool], bool] = ask_layers,
        bus: presence.PresenceBus | None = None,
        later: Callable[[float, Callable[[], None]], Callable[[], None]] = _later,
        soon: Callable[[Callable[[], None]], None] = _soon,
    ) -> None:
        self._helper = helper if helper is not None else ControlBar(on_stop=on_stop, on_input=on_input)
        self._ask = ask_stage
        self._ask_window = ask_window
        self._bus = bus or presence.bus()
        self._later = later
        self._soon = soon
        self._lock = threading.Lock()
        self._asked = False
        self._closed = False
        self._bar: bool | None = None
        self._cancel_fallback: Callable[[], None] = lambda: None
        self._stop_listening = self._bus.listen(self._surfaces)

    @property
    def pid(self) -> int:
        return int(getattr(self._helper, "pid", 0) or 0)

    @property
    def reach(self) -> bool | None:
        """Whether a Stop shows on the desktop in view (a Mac has several), or None when nobody says."""

        return getattr(self._helper, "reach", None)

    def _pill_up(self) -> bool:
        return self._bus.surfaces()["pill"] > 0

    def _set_bar(self, shown: bool) -> None:
        with self._lock:
            if self._closed or self._bar is shown:
                return
            self._bar = shown
        self._helper.bar(shown)

    def _surfaces(self, counts: dict[str, int]) -> None:
        with self._lock:
            started = self._asked
        if started:
            self._set_bar(counts["pill"] == 0)

    def _open_stage(self) -> None:
        try:
            accepted = self._ask(True)
        except Exception:
            logger.debug("Buddy's stage couldn't be asked for", exc_info=True)
            accepted = False
        if not accepted:
            self._set_bar(True)

    def _fallback(self) -> None:
        if not self._pill_up():
            logger.info("Buddy's pill didn't come up; the Stop bar shows instead")
            self._set_bar(True)

    def show(self, words: str, near: tuple[float, float, float, float] | None = None) -> None:
        with self._lock:
            first, self._asked = not self._asked, True
        if first:
            # Before the helper's first words: its bar stays hidden unless the pill doesn't come.
            self._set_bar(False)
            self._cancel_fallback = self._later(FALLBACK_SECONDS, self._fallback)
            self._soon(self._open_stage)
        self._helper.show(words, near)

    def busy(self, flag: bool) -> None:
        self._helper.busy(flag)

    def avoid(self, point: tuple[float, float]) -> None:
        self._helper.avoid(point)

    def leave_copies(self, leave: bool) -> None:
        """Row-Bot's own layers leave copies of the screen for a moment (True), or come back (False). Asked and not
        waited for: Windows says when they are out (``display.wait_out_of_captures``)."""

        self._helper.leave_copies(leave)

        def ask() -> None:
            try:
                self._ask_window(leave)
            except Exception:
                logger.debug("The app window couldn't be asked about its layers", exc_info=True)

        self._soon(ask)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            asked = self._asked
        self._stop_listening()
        self._cancel_fallback()
        self._helper.close()
        if asked:
            seq = self._bus.seq
            self._later(TAUGHT_SECONDS if self._bus.marked() else CLOSE_AFTER_SECONDS, lambda: self._close_stage(seq))

    def _close_stage(self, since: int) -> None:
        if self._bus.marked_since(since):  # "Show again" drew them meanwhile: they stay as long as at first.
            seq = self._bus.seq
            self._later(TAUGHT_SECONDS, lambda: self._close_stage(seq))
            return
        latest = next((event for event in self._bus.scene() if event["kind"] == "state"), None)
        if latest is not None and latest.get("state") == "done":
            try:
                self._ask(False)
            except Exception:
                logger.debug("Buddy's stage couldn't be closed", exc_info=True)
