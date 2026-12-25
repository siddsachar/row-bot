"""Leave nothing of what was deleted in a SQLite file (5.6).

A deleted row's words stay in the file's unused space unless the connection that deletes them has
``PRAGMA secure_delete=ON``, and in the write-ahead log until it is emptied. A reader can keep either function trying
for as long as the connection's ``busy_timeout``, so call them with no lock of your own held.
Both raise ``sqlite3.Error`` or ``OSError``: the caller says in its log what stays until its next try.
"""
from __future__ import annotations

from collections.abc import Callable
import errno
from pathlib import Path
import shutil
import sqlite3
import time


def empty_log(conn: sqlite3.Connection) -> None:
    """Empty the write-ahead log, which still holds the pages as they were.

    SQLite waits for a reader with the lock that keeps everyone else from writing, and their writes give up in the
    end. So no try waits: the pauses are between them, when anyone can write."""
    patience = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    conn.execute("PRAGMA busy_timeout=0")
    try:
        until = time.monotonic() + patience / 1000
        while conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:  # It says so, and raises nothing.
            if time.monotonic() >= until:
                raise sqlite3.OperationalError("the database is being read")
            time.sleep(0.1)
    finally:
        conn.execute(f"PRAGMA busy_timeout={patience}")


def compact_once(conn: sqlite3.Connection, path: Path, version: int,
                 after: Callable[[sqlite3.Connection], None] | None = None, *, marker: str = "user_version") -> None:
    """Rewrite the database at *path* once, for what was deleted before ``secure_delete`` was on.

    Done once its ``user_version`` is *version*, set last, so one cut short is done again; it is in the file, so a
    restored older copy is compacted too. ``VACUUM`` may renumber the rows of a table without an INTEGER PRIMARY
    KEY, in their order: *after* puts right what goes by those numbers.
    """
    if marker not in ("user_version", "application_id"):
        raise ValueError(marker)
    if conn.execute(f"PRAGMA {marker}").fetchone()[0] >= version:
        return
    # The new copy is written beside the old one before it replaces it.
    if shutil.disk_usage(path.parent).free < 3 * path.stat().st_size:
        raise OSError(errno.ENOSPC, "not enough free space")
    empty_log(conn)  # With a reader there now, the rewrite would only be done again.
    conn.execute("VACUUM")
    if after is not None:
        after(conn)
    empty_log(conn)
    conn.execute(f"PRAGMA {marker}={int(version)}")
