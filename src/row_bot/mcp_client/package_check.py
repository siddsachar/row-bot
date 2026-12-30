"""The check of an installed package's files before its program starts.

Every file is read in full and hashed, in one fixed order, on every start: nothing is taken from a file's size or date,
and nothing is remembered from an earlier start. Reading is slow because an antivirus scans each file as it is opened
(about 7 ms a file on Windows, one after another), so files are read a few at a time. When all are read, the folder is
looked at once more: anything added, gone or written since its turn refuses the start. A file that can't be read, or
a reader that dies, refuses it too: no file is ever skipped.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Callable
import concurrent.futures
import hashlib
import os
from pathlib import Path
import queue
import stat
import threading
import time

READERS = 8  # For every app being checked together, so several at once never ask more of the disk.
_AHEAD = 32  # Files read before their turn to be hashed, for each app.
_SMALL = 8 * 1024 * 1024  # A larger file is hashed as it is read, never held whole.
_HELD = 32 * 1024 * 1024
_CHUNK = 1024 * 1024
LIMIT = 600.0  # Seconds one check may take: far beyond a slow disk, never for ever.
CHANGED = "mcp_package_integrity_changed"
UNREADABLE = "mcp_package_unreadable"
TOO_LONG = "mcp_package_check_too_long"


class Stopped(Exception):
    """The person stopped the start, turned the app off, removed it, or quit."""


Entry = tuple[Path, str, int]  # Where it is, its name inside the package, its size when looked at.
Stamp = tuple[int, int]


def _stamp(info: os.stat_result) -> Stamp:
    return info.st_size, info.st_mtime_ns


def _read(path: Path) -> tuple[bytes | None, Stamp]:
    """A file's bytes as they are now, or None for one to hash as it is read."""
    with open(path, "rb") as file:
        before = os.fstat(file.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError(CHANGED)
        if before.st_size > _SMALL:
            return None, _stamp(before)
        data = file.read(_SMALL + 1)
        if len(data) != before.st_size or _stamp(os.fstat(file.fileno())) != _stamp(before):
            raise ValueError(CHANGED)  # It grew, shrank or was written while it was read.
        return data, _stamp(before)


class _Readers:
    """A few threads that read files. They never hold up quitting: they are daemons, and hold no lock while reading."""

    def __init__(self) -> None:
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()

    def submit(self, path: Path) -> concurrent.futures.Future:
        with self._lock:
            self._threads = [thread for thread in self._threads if thread.is_alive()]
            while len(self._threads) < READERS:
                thread = threading.Thread(target=self._work, name="package-read", daemon=True)
                try:
                    thread.start()
                except RuntimeError:  # No more threads to be had: those there are will do.
                    if self._threads:
                        break
                    raise ValueError(UNREADABLE) from None
                self._threads.append(thread)
        found: concurrent.futures.Future = concurrent.futures.Future()
        self._jobs.put((found, path))
        return found

    def alive(self) -> bool:
        with self._lock:
            return any(thread.is_alive() for thread in self._threads)

    def _work(self) -> None:
        while True:
            found, path = self._jobs.get()
            if not found.set_running_or_notify_cancel():
                continue
            try:
                found.set_result(_read(path))
            except BaseException as error:  # Whatever went wrong is the check's to refuse, never this thread's to drop.
                found.set_exception(error)
            del found


_readers = _Readers()


def _result(found: concurrent.futures.Future, check: Callable[[], None]) -> tuple[bytes | None, Stamp]:
    while not concurrent.futures.wait([found], timeout=0.2).done:
        check()
        if not _readers.alive():
            raise ValueError(UNREADABLE)
    try:
        return found.result()
    except (ValueError, FileNotFoundError):
        raise
    except BaseException as error:  # A read that didn't work, whatever the reason, is never a file to skip.
        raise ValueError(UNREADABLE) from error


def _hash_large(path: Path, digest, check: Callable[[], None]) -> Stamp:
    with open(path, "rb") as file:
        before, size = _stamp(os.fstat(file.fileno())), 0
        while chunk := file.read(_CHUNK):
            check()
            size += len(chunk)
            digest.update(chunk)
        if size != before[0] or _stamp(os.fstat(file.fileno())) != before:
            raise ValueError(CHANGED)
    return before


def checksum(look: Callable[[], list[Entry]], *, check: Callable[[], None] = lambda: None,
             progress: Callable[[int, int], None] = lambda done, total: None) -> str:
    """The digest of the files LOOK finds, each read in full: ``devtools.compute_plugin_checksum``'s value.

    LOOK is asked again at the end. ``check`` raises to stop: it is asked between files, and while one is slow.
    """
    waiting: deque = deque()
    try:
        files = look()
        digest, stamps, left, held = hashlib.sha256(), [], deque(files), 0
        while left or waiting:
            while left and len(waiting) < _AHEAD and held < _HELD:
                entry = left.popleft()
                held += min(entry[2], _SMALL)
                waiting.append((entry, _readers.submit(entry[0])))
            check()
            (path, name, size), found = waiting[0]
            data, stamp = _result(found, check)
            digest.update(name.encode("utf-8") + b"\0")
            if data is None:
                if _hash_large(path, digest, check) != stamp:
                    raise ValueError(CHANGED)
            else:
                digest.update(data)
            digest.update(b"\0")
            stamps.append(stamp)
            held -= min(size, _SMALL)
            waiting.popleft()
            progress(len(stamps), len(files))
        check()
        if [entry[1] for entry in look()] != [entry[1] for entry in files]:
            raise ValueError(CHANGED)
        for number, (entry, stamp) in enumerate(zip(files, stamps, strict=True)):
            if number % 256 == 0:
                check()
            if _stamp(os.stat(entry[0])) != stamp:
                raise ValueError(CHANGED)
        return "sha256:" + digest.hexdigest()
    except FileNotFoundError:
        raise ValueError(CHANGED) from None
    except (OSError, MemoryError) as error:
        raise ValueError(UNREADABLE) from error
    finally:
        # The folder may be deleted next, so the few reads under way are waited for, briefly.
        running = [found for _, found in waiting if not found.cancel()]
        concurrent.futures.wait(running, timeout=1)


def now_and_then(check: Callable[[], None]) -> Callable[[], None]:
    """CHECK, asked ten times a second at most: it may read more than the file it would be asked for."""
    asked = [float("-inf")]

    def ask() -> None:
        if time.monotonic() - asked[0] >= 0.1:
            check()
            asked[0] = time.monotonic()
    return ask


def apart(work: Callable[[], None]) -> concurrent.futures.Future:
    """Run WORK on a thread of its own that quitting never waits for."""
    found: concurrent.futures.Future = concurrent.futures.Future()
    found.set_running_or_notify_cancel()

    def run() -> None:
        try:
            found.set_result(work())
        except BaseException as error:
            found.set_exception(error)
    threading.Thread(target=run, name="package-check", daemon=True).start()
    return found
