"""Data an earlier restore damaged (U108): looked for once, and said until it is put right or dismissed.

Before 5.6 a restore could leave the old profile's last writes beside a restored database, and SQLite played them
into it. That mixed newer data in, and could damage the database without anything saying so. So the databases of a
profile that a backup was restored into are read once, by themselves, in a quiet moment, with SQLite's own check.
Nothing is changed and nothing is repaired by itself. What was found is kept in ``FILE``; a later restore is looked
at anew.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path

from row_bot import file_replace, profile_restore

logger = logging.getLogger(__name__)

FILE = profile_restore.CHECK_FILE
# What each database holds, as the person calls it.
_HOLDS = {
    "threads.db": "chats", "tasks.db": "workflows", "memory.db": "memories", "learning.db": "Learning data",
    "proactive.db": "suggestions", "activity.db": "Activity log", "usage.db": "usage history",
    "payments.db": "payment history", "tracker/tracker.db": "tracker data",
}
_OTHER = "other data"
_MANY = {"chats", "workflows", "memories", "suggestions"}  # Said with "were"; the others with "was".
_STAMP = re.compile(re.escape(profile_restore.ASIDE_PREFIX) + r"(\d{8}-\d{6})(?:-\d+)?")
_LOCK = threading.Lock()


def _data() -> Path:
    from row_bot.data_paths import get_row_bot_data_dir

    return get_row_bot_data_dir(create=False)


def _stamp(name: object) -> str:
    match = _STAMP.fullmatch(str(name or ""))
    return match[1] if match else ""


def _last_restore(data: Path) -> dict | None:
    """The newest restore this folder shows, by what it said or else by the profile it set aside."""
    aside = max((_stamp(path.name) for path in data.glob(f"{profile_restore.ASIDE_PREFIX}*")), default="")
    result = profile_restore.result(data) or {}
    said = _stamp(result.get("kept_aside")) if result.get("status") == "applied" else ""
    if said and said >= aside:
        return {"restore": said, "restored_at": str(result.get("applied_at") or "")[:40],
                "source_name": str(result.get("source_name") or "")[:200],
                "in_the_backup": bool(result.get("databases_whole"))}
    if not aside:
        return None
    try:
        restored_at = datetime.strptime(aside, "%Y%m%d-%H%M%S").isoformat()
    except ValueError:
        return None
    return {"restore": aside, "restored_at": restored_at, "source_name": "", "in_the_backup": False}


def _read(data: Path) -> dict:
    try:
        value = json.loads((data / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _known(data: Path) -> dict:
    """What is known of the last restore; its databases are all ``unread`` while it is new."""
    known, last = _read(data), _last_restore(data)
    if last is None or str(known.get("restore") or "") >= last["restore"]:
        return known
    names = [name for name in _HOLDS if (data / name).is_file()]
    names += sorted(path.name for path in data.glob("*.db")
                    if path.is_file() and path.name not in _HOLDS and not profile_restore.kept_in_place(path.name))
    return {**last, "unread": names, "damaged": [], "dismissed": False}


def _save(data: Path, known: dict) -> None:
    partial = data / f"{FILE}.tmp"
    partial.write_text(json.dumps(known, indent=2), encoding="utf-8")
    file_replace.replace(partial, data / FILE)


def _names(known: dict, key: str) -> list[str]:
    value = known.get(key)
    return [str(name) for name in value] if isinstance(value, list) else []


def _is_damaged(database: Path) -> bool | None:
    """SQLite's own check, reading only; None when the file can't be read now (locked, or no permission).

    The whole ``integrity_check``: a restore leaves indexes that don't fit their tables, and ``quick_check`` of the
    SQLite in the packages (3.45) doesn't see that. It takes a few seconds for a gigabyte."""
    try:
        with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=1)) as conn:
            return conn.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok"
    except sqlite3.OperationalError:
        logger.info("%s couldn't be checked now; it is tried again later", database.name, exc_info=True)
        return None
    except sqlite3.DatabaseError:  # "database disk image is malformed", or not a database any more.
        return True


def check() -> dict | None:
    """Read the databases not read since the last restore, and those found damaged; what `found` says then."""
    data = _data()
    with _LOCK:
        known = _known(data)
        damaged = _names(known, "damaged")
        unread = _names(known, "unread")
        look = unread + ([] if known.get("dismissed") else damaged)
        if look:
            states = {name: _is_damaged(data / name) for name in look if (data / name).is_file()}
            now = [name for name in dict.fromkeys([*damaged, *unread])
                   if states.get(name) or (name in damaged and (name not in look or states.get(name, False) is None))]
            more = bool(set(now) - set(damaged))
            if more:
                logger.warning("Damaged since a backup was restored: %s", ", ".join(now))
            left = [name for name in unread if name in states and states[name] is None]
            known = {**known, "damaged": now, "unread": left,
                     "dismissed": bool(known.get("dismissed")) and not more}
        if known != _read(data):
            _save(data, known)
    return _shown(known)


def found() -> dict | None:
    """What a restore damaged and the person hasn't dismissed, or None; reads no database."""
    return _shown(_read(_data()))


def _shown(known: dict) -> dict | None:
    damaged = _names(known, "damaged")
    if not damaged or known.get("dismissed"):
        return None
    return {"holds": list(dict.fromkeys(_HOLDS.get(name, _OTHER) for name in damaged)),
            "source_name": str(known.get("source_name") or "")[:200],
            "restored_at": str(known.get("restored_at") or "")[:40],
            "in_the_backup": bool(known.get("in_the_backup"))}


def words(shown: dict) -> str:
    """What Monitor says of it, in a line."""
    holds = list(shown["holds"])
    what = holds[0] if len(holds) == 1 else f"{', '.join(holds[:-1])} and {holds[-1]}"
    are, were = ("are", "were") if len(holds) > 1 or what in _MANY else ("is", "was")
    how = (f"{are} damaged, and {were} in the backup you restored." if shown["in_the_backup"]
           else f"{were} damaged when an earlier Row-Bot restored a backup.")
    return f"Your {what} {how} Settings › Storage says what to do."


def remember() -> None:
    """Keep what the last restore said of itself, before the person puts that away."""
    data = _data()
    with _LOCK:
        known = _known(data)
        if known != _read(data):
            _save(data, known)


def dismiss() -> bool:
    """The person read it: it stays away until another restore leaves something damaged."""
    data = _data()
    with _LOCK:
        known = _read(data)
        if _shown(known) is None:
            return False
        _save(data, {**known, "dismissed": True})
    return True
