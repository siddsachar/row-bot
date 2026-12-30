"""One computer use run per desktop, across every Row-Bot on it (23 Dec: the person's own Row-Bot and a test copy
with another data folder both drove the screen at once; each took the other's input for the person's, asked for the
wrong apps and typed into the wrong window).

Not per data folder: a lock the operating system holds for the process and lets go of when it ends, however it ends.

- Windows: a named kernel object in the login session's own namespace (``Local\\``: one per session, so one per
  desktop; another account's session has its own screen). Having created it is holding it: while any process has it
  open, ``CreateMutexW`` says it already exists. Not a mutex's ownership: that belongs to the thread that waited for
  it, is given up when that thread ends (a tool's worker thread ends with its call while the run goes on) and can't
  be released from another thread (the Stop bar's, the turn's end). A handle closes from any thread.
- macOS and Linux: an exclusive ``flock`` on a file of the user's own, never deleted (deleting a lock file lets two
  processes hold two files). In ``$XDG_RUNTIME_DIR`` on Linux when set, else in ``/tmp`` named by the user id: not
  the temp folder, which a sandboxed Row-Bot is given its own of.

Neither is handed to a child process. Plain standard library only.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

NAME = "RowBot-ComputerUse"
# The lock file's folder on macOS and Linux; None: the user's own place (see ``_lock_file``).
FOLDER: Path | None = None

_ERROR_ACCESS_DENIED = 5
_ERROR_ALREADY_EXISTS = 183


class Held:
    """The desktop's lock while this process holds it."""

    def __init__(self, close: Callable[[], object]) -> None:
        self._close: Callable[[], object] | None = close

    def release(self) -> None:
        close, self._close = self._close, None
        if close is not None:
            close()


def take() -> Held | None:
    """The desktop's lock for this process, or None while another process (another Row-Bot) holds it.

    Never waits. When the lock itself can't be made (a lock file another account made in ``/tmp``), that is
    logged and computer use goes on as it did before there was a lock.
    """

    try:
        return _take_windows(NAME) if sys.platform == "win32" else _take_posix(NAME)
    except OSError as exc:
        logger.warning("Computer use couldn't check whether another Row-Bot is using the screen (%s)",
                       type(exc).__name__)
        return Held(lambda: None)


def _take_windows(name: str) -> Held | None:
    import ctypes

    kernel32 = _kernel32()
    handle = kernel32.CreateMutexW(None, False, "Local\\" + name)
    error = ctypes.get_last_error()
    if not handle:
        if error == _ERROR_ACCESS_DENIED:
            return None  # Another account's Row-Bot on this desktop made it.
        raise ctypes.WinError(error)
    if error == _ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return Held(lambda: kernel32.CloseHandle(handle))


_KERNEL32 = None


def _kernel32():
    global _KERNEL32
    if _KERNEL32 is None:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        _KERNEL32 = kernel32
    return _KERNEL32


def _lock_file(name: str) -> Path:
    if FOLDER is not None:
        return Path(FOLDER) / f"{name}.lock"
    runtime = os.environ.get("XDG_RUNTIME_DIR", "") if sys.platform.startswith("linux") else ""
    if runtime and os.path.isdir(runtime):
        return Path(runtime) / f"{name}.lock"
    return Path("/tmp") / f"{name}-{os.getuid()}.lock"


def _take_posix(name: str) -> Held | None:
    import fcntl

    descriptor = os.open(_lock_file(name), os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if os.fstat(descriptor).st_uid != os.getuid():
            raise PermissionError("the lock file is another account's")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        return None
    except OSError:
        os.close(descriptor)
        raise
    return Held(lambda: os.close(descriptor))
