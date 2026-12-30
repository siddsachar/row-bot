"""Keep the computer awake while Row-Bot keeps going (5.6 K3).

While any chat's Keep going is going (working, resting on a wait, or waiting for an approval) and the computer
is plugged in, the system is kept from sleeping. The screen is never kept on. Its waits and the approvals a
phone can answer need Row-Bot awake, so it holds while a run rests too, and lets go once no run is going, on
battery, or when the person turns it off (Settings › Preferences › Keep going, on by default).

Windows: ``SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)`` from this module's own thread (the
state belongs to the thread that set it). macOS: ``caffeinate -i -w <Row-Bot's pid>``, which also ends if
Row-Bot does. Elsewhere it does nothing. One thread, started once at start-up, looks again every minute.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
from typing import Protocol

from row_bot.data_paths import get_row_bot_data_dir

logger = logging.getLogger(__name__)

#: The person's switch in ``user_config.json``, on unless turned off.
SAVED_SWITCH = "keep_awake"
CHECK_SECONDS = 60.0
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001

_started = threading.Event()


def switch_on() -> bool:
    """The person's switch (read on every call): on unless they turned it off."""
    try:
        saved = json.loads((get_row_bot_data_dir(create=False) / "user_config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return not isinstance(saved, dict) or saved.get(SAVED_SWITCH) is not False


class Hold(Protocol):
    def set(self, awake: bool) -> None: ...


def wanted(*, run_going: bool, switch: bool, plugged_in: bool) -> bool:
    """Whether to keep the computer awake now: a run is going, the switch is on, and it isn't on battery."""
    return run_going and switch and plugged_in


def check_once(hold: Hold) -> bool:
    """Look once and hold or let go; returns what it chose."""
    from row_bot import goals

    try:
        awake = wanted(run_going=goals.any_run_going(), switch=switch_on(), plugged_in=_plugged_in())
    except Exception:
        logger.debug("Could not tell whether to keep the computer awake", exc_info=True)
        awake = False
    hold.set(awake)
    return awake


class _WindowsHold:
    def __init__(self) -> None:
        self.held = False

    def set(self, awake: bool) -> None:
        if awake == self.held:
            return
        import ctypes

        flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if awake else 0)
        if ctypes.windll.kernel32.SetThreadExecutionState(flags):
            self.held = awake
            logger.info("Keep going: %s the computer awake", "keeping" if awake else "no longer keeping")


class _MacHold:
    def __init__(self) -> None:
        self.process: subprocess.Popen[bytes] | None = None

    def set(self, awake: bool) -> None:
        if awake and self.process is None:
            self.process = subprocess.Popen(  # noqa: S603 - a fixed system tool, tied to this process
                ["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            logger.info("Keep going: keeping the computer awake")
        elif not awake and self.process is not None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
            self.process = None
            logger.info("Keep going: no longer keeping the computer awake")


def _plugged_in() -> bool:
    """On mains power (a desktop with no battery counts). Unknown counts as plugged in."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class _PowerStatus(ctypes.Structure):
            _fields_ = [("ACLineStatus", wintypes.BYTE), ("BatteryFlag", wintypes.BYTE),
                        ("BatteryLifePercent", wintypes.BYTE), ("SystemStatusFlag", wintypes.BYTE),
                        ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]

        status = _PowerStatus()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return True
        return status.ACLineStatus != 0
    if sys.platform == "darwin":
        try:
            shown = subprocess.run(["/usr/bin/pmset", "-g", "batt"], capture_output=True, text=True,  # noqa: S603
                                   timeout=5, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            return True
        return "Battery Power" not in shown.splitlines()[0] if shown else True
    return False


def _hold_here() -> Hold | None:
    if sys.platform == "win32":
        return _WindowsHold()
    if sys.platform == "darwin":
        return _MacHold()
    return None


def _watch(hold: Hold) -> None:
    # A daemon thread: what it holds ends with Row-Bot (the thread's state on Windows, caffeinate's -w on macOS).
    while True:
        check_once(hold)
        time.sleep(CHECK_SECONDS)


def start() -> None:
    """Start looking, once per process (start-up calls it). Nothing on a computer it can't keep awake."""
    hold = _hold_here()
    if hold is None or _started.is_set():
        return
    _started.set()
    threading.Thread(target=_watch, args=(hold,), name="row-bot-keep-awake", daemon=True).start()
