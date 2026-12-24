"""Copies of what the person removed, kept for 30 days so an Undo can bring it back, then deleted (5.6 F2).

One folder of the data folder per kind of removal (``FOLDERS``); each copy is one JSON object whose ``undo_until``
(seconds since the epoch) says when it goes. The person is told "a copy is kept for 30 days, then it's deleted",
so :func:`schedule` sweeps at start-up and while Row-Bot runs, whatever else they do. Only the recorded date
counts, never the file's own, which a sync or a restore changes. Logs name a copy, never what it holds.
"""
from __future__ import annotations

from datetime import datetime
import json
import logging
import math
import os
from pathlib import Path
import tempfile
import time
from typing import Any

from row_bot import file_replace
from row_bot.data_paths import get_row_bot_data_dir

logger = logging.getLogger(__name__)

KEEP_SECONDS = 30 * 24 * 3600
FORGOTTEN = "knowledge_forget"  # What was forgotten by chat or document.
#: Every folder the sweep covers; a profile backup leaves them all out, or it would keep a copy past its date.
FOLDERS = (FORGOTTEN,)
SWEEP_HOURS = 6
_WRITING = "tmp-"
_WRITING_SECONDS = 3600  # A copy still being written after this long was cut short.


def now() -> float:
    return time.time()


def folder(name: str) -> Path:
    return get_row_bot_data_dir() / name


def write(path: Path, value: dict[str, Any]) -> None:
    """Write one copy whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=_WRITING, suffix=".json", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as sink:
            json.dump(value, sink, ensure_ascii=False)
        file_replace.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def read(path: Path) -> dict[str, Any] | None:
    """What a copy holds, or ``None`` when its content isn't a copy. ``OSError`` when it can't be read now."""
    data = path.read_bytes()
    try:
        value = json.loads(data)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _untrusted(held: dict[str, Any] | None, moment: float) -> str:
    """Why a copy's date can't be trusted, or ``""``: a date further ahead than two keeps is no clock that was a
    little out, and it might never come."""
    if held is None:
        return "its content isn't readable"
    until = held.get("undo_until")
    if isinstance(until, bool) or not isinstance(until, (int, float)) or not math.isfinite(until):
        return "it has no usable date"
    return "its date is too far ahead" if until > moment + 2 * KEEP_SECONDS else ""


def is_over(held: dict[str, Any] | None, moment: float | None = None) -> bool:
    """Whether a copy's time is over. One whose date can't be trusted is over too: for what the person asked to
    be rid of, deleting is the safe side."""
    moment = now() if moment is None else moment
    return bool(_untrusted(held, moment)) or moment >= held["undo_until"]


def remove(path: Path) -> bool:
    """Delete one copy: the sweep's way and "Delete the copy now"'s. False, and logged, when it is still there
    (a file held open, say); the next sweep tries again once its time is over."""
    try:
        path.unlink(missing_ok=True)
        return True
    except OSError as error:
        logger.warning("The kept copy %s couldn't be deleted (%s)", path.name, type(error).__name__)
        return False


def _due(path: Path, moment: float) -> bool:
    if path.name.startswith(_WRITING):
        return abs(moment - path.stat().st_mtime) > _WRITING_SECONDS
    held = read(path)
    if reason := _untrusted(held, moment):
        logger.warning("The kept copy %s is deleted before its time: %s", path.name, reason)
    return is_over(held, moment)


def sweep() -> int:
    """Delete every copy whose time is over; how many went. One that can't be read or deleted now is tried
    again at the next sweep, and never stops the others."""
    moment = now()
    removed = 0
    for name in FOLDERS:
        try:
            entries = [entry for entry in folder(name).iterdir() if entry.is_file() and not entry.is_symlink()]
        except FileNotFoundError:
            continue
        except OSError as error:
            logger.warning("The kept copies in %s couldn't be listed (%s)", name, type(error).__name__)
            continue
        for entry in entries:
            try:
                due = _due(entry, moment)
            except FileNotFoundError:
                continue
            except OSError as error:
                logger.warning("The kept copy %s couldn't be read (%s)", entry.name, type(error).__name__)
                continue
            if due and remove(entry):
                removed += 1
    return removed


def schedule(scheduler: Any) -> None:
    """Sweep at start-up, then every few hours while Row-Bot runs. A sweep the computer slept through runs when
    it wakes (no grace time), rather than being skipped."""
    scheduler.add_job(sweep, trigger="interval", hours=SWEEP_HOURS, id="kept_copies_sweep", replace_existing=True,
                      coalesce=True, max_instances=1, misfire_grace_time=None, next_run_time=datetime.now())
