"""How a headless run ends when it is told to stop from outside: SIGTERM, Ctrl+C, or Ctrl+Break on Windows.

The first signal cancels what the run is doing, as its ``--timeout`` does, and gives it :data:`STOP_SECONDS` to end.
Another one ends that wait. The output files are written after it, whatever is still going on; no signal cuts that
short, and it gets :data:`WRITE_SECONDS` at most, so that a disk that hangs can't hold the process for good.

A signal's handler runs in the main thread between any two steps of what it was doing, perhaps with a lock held. So the
handler only notes the signal. The run works on a thread of its own, and the main thread looks at the notes in short
waits: a wait without an end isn't interrupted on Windows, nor by a handler that raises nothing.
"""

from __future__ import annotations

import atexit
import logging
import os
import signal
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, NoReturn

logger = logging.getLogger(__name__)

#: How long a stopped run's request, command or tool gets to end before the files are written without it. Most end at
#: once. Docker kills a container 10 seconds after its SIGTERM by default, so the files must be started well before.
STOP_SECONDS = 5.0
#: How long the output files may take. A very large run's (100 MB) are written in this time at 2 MB a second.
WRITE_SECONDS = 60.0
_LOOK_SECONDS = 0.05
_EXIT_SECONDS = 3.0
_NAMES = {"SIGTERM": "SIGTERM", "SIGINT": "Ctrl+C", "SIGBREAK": "Ctrl+Break"}


class Signals:
    """The stop signals that reached the process, in order. Appending to a list takes no lock."""

    def __init__(self) -> None:
        self.heard: list[int] = []
        self._before: dict[int, Any] = {}

    def _note(self, signum: int, _frame: Any) -> None:
        self.heard.append(signum)

    def name(self) -> str:
        """The first one, as a person knows it."""
        return _NAMES[signal.Signals(self.heard[0]).name]

    @contextmanager
    def listening(self) -> Iterator[None]:
        """Note the stop signals here; the process's own handlers are back afterwards. Off the main thread, nothing
        is noted: only that one can handle signals."""
        if threading.current_thread() is not threading.main_thread():
            yield
            return
        for name in _NAMES:
            number = getattr(signal, name, None)
            # A shell starts a background job with Ctrl+C ignored: that stays.
            if number is not None and (name == "SIGTERM" or signal.getsignal(number) != signal.SIG_IGN):
                self._before[number] = signal.signal(number, self._note)
        try:
            yield
        finally:
            for number, handler in self._before.items():
                signal.signal(number, handler if handler is not None else signal.SIG_DFL)
            self._before.clear()

    def ctrl_c_interrupts_again(self) -> None:
        """From here Ctrl+C (and Ctrl+Break) raises KeyboardInterrupt in the main thread. SIGTERM is still noted."""
        for number in self._before:
            if number != signal.SIGTERM:
                signal.signal(number, signal.default_int_handler)


def run_until_stopped(work: Callable[[], None], signals: Signals, stop: Callable[[], None],
                      cancel: Callable[[], object]) -> bool:
    """Run *work* on its own thread. On a first signal, *stop* is called here and *cancel* on another thread (what it
    ends may take a moment, or hang); whether *work* ended, in time if it was stopped."""
    threads = [_start(work, "row-bot-run")]
    if _ended(threads, until=lambda: bool(signals.heard)):
        return True
    stop()
    threads.append(_start(cancel, "row-bot-run-cancel"))
    deadline = time.monotonic() + STOP_SECONDS
    return _ended(threads, until=lambda: len(signals.heard) > 1 or time.monotonic() >= deadline)


def run_within(seconds: float, work: Callable[[], None], name: str, signals: Signals | None = None) -> bool:
    """Run *work* on its own thread; whether it ended within *seconds*. A signal ends the wait only if *signals* hears it."""
    deadline = time.monotonic() + seconds
    return _ended([_start(work, name)], until=lambda: time.monotonic() >= deadline or (
        signals is not None and bool(signals.heard)))


def leave_now(code: int) -> NoReturn:
    """End the process although a thread of the run is still busy: Python's own exit waits for some of them."""
    for thread in threading.enumerate():  # A command that didn't end when asked is about to be killed.
        if thread.name == "row-bot-process-cancel":
            thread.join(_EXIT_SECONDS)
    run_within(_EXIT_SECONDS, atexit._run_exitfuncs, "row-bot-run-exit")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError, AttributeError):
            pass
    os._exit(code)


def _start(work: Callable[[], object], name: str) -> threading.Thread:
    thread = threading.Thread(target=work, name=name, daemon=True)
    thread.start()
    return thread


def _ended(threads: list[threading.Thread], *, until: Callable[[], bool]) -> bool:
    """Wait for *threads* in short waits; whether they ended before *until* said to stop waiting."""
    while alive := [thread for thread in threads if thread.is_alive()]:
        if until():
            return False
        alive[0].join(_LOOK_SECONDS)
    return True


__all__ = ["STOP_SECONDS", "WRITE_SECONDS", "Signals", "leave_now", "run_until_stopped", "run_within"]
