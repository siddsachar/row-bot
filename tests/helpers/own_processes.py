"""A test ends only processes this test run started.

A made-up process number (4242) in a test that reaches real stop code can be any program on the computer the tests
run on. ``guard()`` (from ``tests/conftest.py``) puts a check in front of every way Python has to signal or end another
process by its number: ``os.kill``, ``os.killpg``, psutil's ``terminate``/``kill``/``suspend``/``send_signal``, and the
programs that do it (``taskkill``, ``kill``, ``pkill``, ``killall``). A ``Popen``'s own ``terminate`` and ``kill`` reach
only what it started. The call is refused before it goes out and kept in ``ATTEMPTS``, so the test fails even where the
code under test swallows the refusal. A process that a test starts has no guard of its own.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import PurePath
from typing import Any

import psutil
import pytest

# A process number no system gives out: past Linux's and macOS's highest, and Windows' are multiples of four.
NO_PROCESS = 2_147_483_647

# What this run started (and what that started) has it in its environment, also once its own parent has gone.
_MARK = "ROW_BOT_TEST_RUN"
_RUN = uuid.uuid4().hex
ATTEMPTS: list[str] = []
_started: dict[int, float | None] = {}
_ENDS_PROCESSES = {"taskkill", "kill", "pkill", "killall", "skill"}


class NotThisRunsProcess(PermissionError):
    """Refused: the process isn't one this test run started."""


def _birth(pid: int) -> float | None:
    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return None


def is_own(pid: int) -> bool:
    """Whether *pid* is this process, or one that this test run started, still running or ended."""
    if pid == os.getpid():
        return True
    if pid <= 0 or pid > NO_PROCESS:
        return False
    try:
        process = psutil.Process(pid)
        born = process.create_time()
    except psutil.NoSuchProcess:
        return pid in _started  # Ended: nothing can be hit. A number nobody here was given is made up.
    except psutil.Error:
        return False
    if pid in _started and _started[pid] in (None, born):
        return True
    own = False
    with suppress(psutil.Error):
        own = any(parent.pid == os.getpid() for parent in process.parents())
    if not own:
        with suppress(psutil.Error, OSError):
            own = process.environ().get(_MARK) == _RUN
    if own:
        _started[pid] = born  # Still known when it ends between this check and the call.
    return own


def _refuse(what: str) -> NotThisRunsProcess:
    ATTEMPTS.append(what)
    return NotThisRunsProcess(f"a test ends only processes its own run started ({what})")


def _named(args: Any) -> list[str]:
    """The words of a command line, however it was given."""
    if isinstance(args, bytes):
        args = os.fsdecode(args)
    if isinstance(args, (str, os.PathLike)):
        return [word.strip("\"'") for word in str(args).split()]
    return [os.fsdecode(word) if isinstance(word, (bytes, os.PathLike)) else str(word) for word in args]


def _foreign_target(args: Any) -> str | None:
    """What a command that ends processes would hit beyond this run's own; None when it is no such command."""
    words = _named(args)
    program = PurePath(words[0].replace("\\", "/")).name.lower().removesuffix(".exe") if words else ""
    if program not in _ENDS_PROCESSES:
        return None
    if program == "taskkill":
        numbers = [value for flag, value in zip(words[1:], words[2:]) if re.fullmatch(r"[/-]pid", flag, re.I)]
        by_name = any(re.fullmatch(r"[/-](im|fi)", word, re.I) for word in words)
    else:
        numbers = [word.lstrip("-") for word in words[2 if words[1:2] and words[1].startswith("-") else 1:]]
        by_name = program != "kill"
    own = not by_name and numbers and all(number.isdigit() and is_own(int(number)) for number in numbers)
    return None if own else " ".join(words)


@contextmanager
def only_own_ended() -> Iterator[None]:
    """Fails the test when something in here was refused, also where the code under test swallowed it."""
    before = len(ATTEMPTS)
    yield
    if attempts := sorted(set(ATTEMPTS[before:])):
        pytest.fail("A test tried to end a process that this run didn't start: " + "; ".join(attempts), pytrace=False)


def guard() -> None:
    """Put the check in front of every way to end a process. Once per test process."""
    os.environ[_MARK] = _RUN
    real_kill, real_popen = os.kill, subprocess.Popen.__init__

    def kill(pid: int, sig: int) -> None:
        # Off Windows signal 0 only asks whether the process is there; on Windows it is Ctrl+C.
        if (sig != 0 or sys.platform == "win32") and not is_own(pid):
            raise _refuse(f"os.kill({pid}, {sig})")
        real_kill(pid, sig)

    os.kill = kill

    if hasattr(os, "killpg"):
        real_killpg = os.killpg

        def killpg(pgid: int, sig: int) -> None:
            if sig != 0 and (pgid == os.getpgrp() or not is_own(pgid)):
                raise _refuse(f"os.killpg({pgid}, {sig})")
            real_killpg(pgid, sig)

        os.killpg = killpg

    def popen(self: subprocess.Popen, args: Any, *more: Any, **options: Any) -> None:
        if hit := _foreign_target(args):
            raise _refuse(hit)
        real_popen(self, args, *more, **options)
        _started[self.pid] = _birth(self.pid)

    subprocess.Popen.__init__ = popen  # type: ignore[method-assign]

    for name in ("terminate", "kill", "suspend", "send_signal"):
        _guard_psutil(name)


def _still_runs(process: psutil.Process) -> bool:
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:
        return True


def _remember_children(process: psutil.Process) -> None:
    """What *process* started is this run's too, also once it has ended and with an environment of its own."""
    with suppress(psutil.Error):
        for child in process.children(recursive=True):
            _started[child.pid] = _birth(child.pid)


def _guard_psutil(name: str) -> None:
    real = getattr(psutil.Process, name)

    def ends(self: psutil.Process, *args: Any) -> None:
        if is_own(self.pid):
            _remember_children(self)
            return real(self, *args)
        if _still_runs(self):
            _refuse(f"psutil.Process({self.pid}).{name}()")
            raise psutil.AccessDenied(self.pid, msg="a test ends only processes its own run started")
        if not self.is_running():  # Ended, whoever has its number now: psutil's own answer.
            raise psutil.NoSuchProcess(self.pid)
        return None

    setattr(psutil.Process, name, ends)

