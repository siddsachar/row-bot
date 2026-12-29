"""The copies of memory.db kept before many memories change at once, deleted after 30 days (5.6 F2).

There are two: one before each Review memory is applied, and one before the first Dream Cycle that compares every
memory. Each is a whole database, so it holds the text of memories forgotten since. ``kept_copies.sweep`` deletes
them by their recorded date, by the rule of every kept copy; the file's own date says nothing. That date is in a
note beside the copy. One an earlier version made has no note: whatever date its name has, it counts from the day
this version first saw it, and stays for ``kept_copies.first_days``, since it can be the only place where a text
that version lost still is. Only these names, directly in the data folder, and never a link.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
import stat

from row_bot import kept_copies
from row_bot.log_redaction import memory_logger

logger = memory_logger(__name__)

REVIEW_PREFIX = "memory.db.pre-review-"
WHOLE_GRAPH = "memory.db.pre-dream-whole-graph"
_REVIEW = re.compile(re.escape(REVIEW_PREFIX) + r"(\d{8}-\d{6})(?:-\d+)?")
_NOTE = ".date"  # Beside a copy without a date in its name: when it goes.
_SIDECARS = ("-wal", "-shm")
#: A clock that shows a time before this version was made is wrong, so no copy is dated by it.
MADE = datetime(2026, 12, 1).timestamp()


def stamp(moment: float) -> str:
    """The date in a review's copy's name."""
    return datetime.fromtimestamp(moment).strftime("%Y%m%d-%H%M%S")


def write_date(copy: Path, *, from_before: bool = False) -> None:
    """Say beside *copy* that it goes 30 days from now; *from_before*: an earlier version made it."""
    kept_copies.write(_note(copy), {"undo_until": kept_copies.now() + kept_copies.KEEP_SECONDS,
                                    **({"from_before": True} if from_before else {})})


def copies() -> list[Path]:
    """The copies there are now, the newest review's first."""
    folder = kept_copies.folder("")
    found = [path for path in folder.glob("memory.db.pre-*") if _is_ours(path.name) and _is_file(path)]
    return sorted(found, key=lambda path: path.name, reverse=True)


def sweep() -> int:
    """Delete the copies whose time is over; how many went. ``OSError`` when the folder can't be listed."""
    removed = 0
    moment = kept_copies.now()
    entries = list(kept_copies.folder("").iterdir())
    for path in entries:
        if not _is_ours(path.name) or not _is_file(path):
            continue
        try:
            until = _goes_at(path, moment)
            if until is None or not kept_copies.is_due(path, until, moment) or _undo_needs(path, moment):
                continue
        except OSError as error:
            logger.warning("The memory copy %s couldn't be checked (%s)", path.name, error)
            continue
        removed += _remove(path)
    for path in entries:  # Notes of a copy that is gone, by the person's hand too.
        copy = path.with_name(re.sub(r"\.(?:date|wait)$", "", path.name))
        if copy != path and _is_ours(copy.name) and _is_file(path) and not copy.exists():
            kept_copies.remove(path)
    return removed


def _note(copy: Path) -> Path:
    return copy.with_name(copy.name + _NOTE)


def _is_ours(name: str) -> bool:
    return name == WHOLE_GRAPH or _REVIEW.fullmatch(name) is not None


def _is_file(path: Path) -> bool:
    """A regular file itself, not a link to one."""
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _goes_at(path: Path, moment: float) -> float | None:
    """When a copy goes, or ``None`` when that isn't known yet."""
    named = _REVIEW.fullmatch(path.name)
    if named:
        try:
            datetime.strptime(named[1], "%Y%m%d-%H%M%S")
        except ValueError:
            return None  # Not a date, so not a name Row-Bot gives.
    try:
        noted = kept_copies.read(_note(path)) or {}
    except FileNotFoundError:
        noted = {}
    until = kept_copies.goes_at(noted)
    if until is None and moment >= MADE:
        write_date(path, from_before=True)
    return None if noted.get("from_before") and kept_copies.first_days() else until


def _undo_needs(path: Path, moment: float) -> bool:
    """Whether the review this copy was taken for can still be undone. Its receipt is what its Undo reads, and says
    when it was applied: a moment after the copy was taken, and not in the local time of a computer that travelled."""
    for receipt in kept_copies.folder("memory_review").glob("*/receipt.json"):
        try:
            held = kept_copies.read(receipt)
        except FileNotFoundError:
            continue
        if held is None or held.get("backup") != path.name or held.get("status") != "applied":
            continue
        applied = held.get("applied_ts")
        if isinstance(applied, (int, float)) and moment - applied <= kept_copies.KEEP_SECONDS:
            return True
    return False


def _remove(path: Path) -> bool:
    """The copy after what SQLite keeps beside it, so a copy that can't go yet is found again at the next sweep."""
    beside = [path.with_name(path.name + suffix) for suffix in _SIDECARS]
    if not all(kept_copies.remove(sidecar) for sidecar in beside if _is_file(sidecar)) or not kept_copies.remove(path):
        return False
    kept_copies.remove(_note(path))
    return True
