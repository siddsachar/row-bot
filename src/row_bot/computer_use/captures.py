"""Row-Bot's own layers (Buddy's stage and pill, Buddy, the Stop bar) stay out of its own copy of the screen (Windows).

When Cua has no picture of a window, Row-Bot copies the screen itself (``display.own_picture``), and the layers it draws
over the apps would be copied too: the pill's words, the stage's marks. Windows leaves a window out of every copy of the
screen while its own process says so (``WDA_EXCLUDEFROMCAPTURE``); what lies behind it is copied in its place. So for the
moment of the copy the server asks the two processes that own the layers, the app window's and the Stop bar's, and
each runs ``OutOfCaptures`` here. The server never takes their word for it: it copies only when Windows itself says that
every layer over the app is out (``display.wait_out_of_captures``).

A layer left out for good would be missing from the person's own screenshots and recordings. So each process puts its
layers back by itself after ``OUT_SECONDS``, whatever became of the server or its copy.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from collections.abc import Callable, Iterable

logger = logging.getLogger(__name__)

# The titles of the windows Row-Bot draws over the apps it works in, as Windows gives them (casefolded).
OWN_LAYERS = frozenset({"row-bot stage", "row-bot pill", "row-bot buddy", "row-bot computer use"})
#: Longer than the server waits for the layers and copies (``display.LAYERS_SECONDS`` and ``OWN_PICTURE_SECONDS``).
OUT_SECONDS = 1.5
#: Windows 10 2004: before it a window left out is copied as a black box.
_FIRST_BUILD = 19041
_WDA_NONE, _WDA_EXCLUDEFROMCAPTURE = 0x00, 0x11


def _can_leave() -> bool:
    return sys.platform == "win32" and sys.getwindowsversion().build >= _FIRST_BUILD


def is_out(window_id: int) -> bool:
    """Windows: whether a window (of any process) is out of every copy of the screen now, as Windows says."""

    if not _can_leave():
        return False
    import ctypes
    from ctypes import wintypes

    try:
        user32 = ctypes.WinDLL("user32")
        user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        affinity = wintypes.DWORD()
        return (bool(user32.GetWindowDisplayAffinity(window_id, ctypes.byref(affinity)))
                and affinity.value == _WDA_EXCLUDEFROMCAPTURE)
    except (AttributeError, OSError):
        return False


def _own_layers() -> list[int]:
    """Windows: this process's own layers, shown or not. Asks the windows nothing, so one that hangs can't hold it up."""

    if not _can_leave():
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.InternalGetWindowText.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    visit_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [visit_type, wintypes.LPARAM]
    found: list[int] = []
    mine = os.getpid()

    def visit(window: int, _data: int) -> bool:
        pid, title = wintypes.DWORD(), ctypes.create_unicode_buffer(64)
        user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
        if pid.value == mine:
            user32.InternalGetWindowText(window, title, 64)
            if title.value.casefold() in OWN_LAYERS:
                found.append(int(window))
        return True

    user32.EnumWindows(visit_type(visit), 0)
    return found


def _set_out(window_id: int, out: bool) -> bool:
    """Windows: leave one window of this process out of copies of the screen, or put it back (one that closed is back)."""

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    done = bool(user32.SetWindowDisplayAffinity(window_id, _WDA_EXCLUDEFROMCAPTURE if out else _WDA_NONE))
    return done or (not out and not user32.IsWindow(window_id))


def _later(seconds: float, work: Callable[[], None]) -> Callable[[], None]:
    timer = threading.Timer(seconds, work)
    timer.daemon = True
    timer.start()
    return timer.cancel


class OutOfCaptures:
    """One process's layers: out of copies of the screen for a moment, and back by themselves."""

    def __init__(self, *, layers: Callable[[], Iterable[int]] = _own_layers,
                 set_out: Callable[[int, bool], bool] = _set_out,
                 later: Callable[[float, Callable[[], None]], Callable[[], None]] = _later) -> None:
        self._layers, self._set_out, self._later = layers, set_out, later
        self._lock = threading.Lock()
        self._held: set[int] = set()
        self._turn = 0
        self._cancel: Callable[[], None] = lambda: None

    def _back_later(self) -> None:
        self._cancel()
        self._turn += 1
        turn = self._turn
        self._cancel = self._later(OUT_SECONDS, lambda: self._back(turn))

    def leave(self) -> bool:
        """Leave the layers out for at most ``OUT_SECONDS``; whether Windows took it for every one."""

        with self._lock:
            self._back_later()  # First: they come back whatever happens from here on.
            try:
                every = True
                for window in self._layers():
                    self._held.add(window)
                    every = self._set_out(window, True) and every
                return every
            except (AttributeError, OSError):
                logger.debug("Row-Bot's layers couldn't leave a copy of the screen", exc_info=True)
                return False

    def back(self) -> bool:
        """Put the layers back into copies of the screen; whether all of them are."""

        return self._back(None)

    def _back(self, turn: int | None) -> bool:
        with self._lock:
            if turn is not None and turn != self._turn:
                return False  # A later copy asked for them since: its own time is running.
            for window in list(self._held):
                try:
                    if self._set_out(window, False):
                        self._held.discard(window)
                except (AttributeError, OSError):
                    logger.debug("A layer couldn't come back into copies of the screen", exc_info=True)
            if self._held:
                self._back_later()  # Tried again until every one is back.
                return False
            self._cancel()
            return True
