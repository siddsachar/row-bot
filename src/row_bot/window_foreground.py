"""The app window's part when computer use brings an app forward (Windows).

Windows lets only the process that has the window in front, or one it allows, set the foreground window. When the
person has just asked in Row-Bot's window, that window's process is the one in front, and Cua Driver's raise of
the app Row-Bot works in is refused. Microsoft's rule for this is ``AllowSetForegroundWindow``: the foreground
process lets another process set the foreground window. The window's control port asks for it here, with the token
the launcher gave this window, for the process id the launcher checked was started by its own server. Nothing is
raised here, and no key is sent.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Callable

logger = logging.getLogger(__name__)

TOKEN_HEADER = "X-Row-Bot-Window-Token"
_MAX_PID = 0xFFFFFFFF


def foreground_process() -> int:
    """Windows: the process id of the window in front; 0 when there is none, and off Windows."""

    if sys.platform != "win32":
        return 0
    import ctypes
    from ctypes import wintypes

    try:
        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        window = user32.GetForegroundWindow()
        if not window:
            return 0
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
        return int(pid.value)
    except (AttributeError, OSError):
        return 0


def allow_set_foreground(pid: int) -> bool:
    """Windows' ``AllowSetForegroundWindow(pid)``; False off Windows."""

    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    try:
        user32 = ctypes.WinDLL("user32")
        user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
        user32.AllowSetForegroundWindow.restype = wintypes.BOOL
        return bool(user32.AllowSetForegroundWindow(pid))
    except (AttributeError, OSError):
        return False


def own_token(presented: object, token: object) -> bool:
    """Whether a request to the window's control port carries the token its launcher gave this window."""

    import hmac

    return bool(token) and hmac.compare_digest(str(presented or "").encode(), str(token).encode())


def grant_foreground(
    pid_text: str,
    presented: str,
    token: str,
    *,
    front: Callable[[], int] = foreground_process,
    allow: Callable[[int], bool] = allow_set_foreground,
) -> bool:
    """The window's ``/main/allow-foreground?pid=…``: with this window's *token*, a plain process id other than
    this process's own, and only while this process has the window in front, Windows is asked once to let that
    process set the foreground window. Whether Windows did."""

    if not own_token(presented, token):
        return False
    text = str(pid_text or "")
    if not (text.isascii() and text.isdigit() and len(text) <= 10):
        return False
    pid = int(text)
    if not 0 < pid <= _MAX_PID or pid == os.getpid():
        return False
    if front() != os.getpid():  # Only the process in front may allow it; asked otherwise, nothing is done.
        return False
    allowed = allow(pid)
    logger.info("Row-Bot's window %s Cua Driver bring an app forward", "let" if allowed else "couldn't let")
    return allowed
