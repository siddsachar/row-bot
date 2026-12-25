"""Deleted words leave an SQLite file, not only its tables (5.6 F2).

A deleted or changed row stays readable in three places: the page it was on (``secure_delete`` overwrites it), the
write-ahead log until it is emptied (:func:`empty_log`), and the unused space of a file written before that was on
(:func:`compact_once`). Nothing here knows whose words they are, or logs any.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import errno
from pathlib import Path
import shutil
import sqlite3

#: ``PRAGMA application_id`` of a file :func:`compact_once` has rewritten ("RBc1"). ``user_version`` is often taken.
COMPACTED = 0x52426331
_BUSY_MS = 5000


@contextmanager
def opened(path: Path | str) -> Iterator[sqlite3.Connection]:
    """A connection to a file that is there (it is never made) whose changes overwrite what they replace. Committed
    when the block ends, rolled back when it raises."""
    connection = sqlite3.connect(Path(path).absolute().as_uri() + "?mode=rw", uri=True, timeout=_BUSY_MS / 1000)
    try:
        connection.execute("PRAGMA secure_delete=ON")
        with connection:
            yield connection
    finally:
        connection.close()


def empty_log(connection: sqlite3.Connection) -> None:
    """Empty the write-ahead log: it holds the pages as they were for as long as anything has the file open.
    ``sqlite3.OperationalError`` while something is reading; nothing to do for a file without such a log."""
    if connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
        raise sqlite3.OperationalError("the database is being read")


def compact_once(path: Path | str, *, clean: Callable[[sqlite3.Connection], object] | None = None) -> bool:
    """Rewrite the file without its unused space, once: later changes overwrite what they replace. ``clean`` is
    what to delete first. Whether it was done now. The mark is set last, so a file that was busy, or a disk that
    was short, raises (``OSError`` or ``sqlite3.Error``) and is tried again."""
    path = Path(path)
    if not path.is_file():
        return False
    with opened(path) as connection:
        if connection.execute("PRAGMA application_id").fetchone()[0] == COMPACTED:
            return False
        if clean is not None:
            clean(connection)
            connection.commit()
        # The new copy is written beside the old one before it replaces it.
        if shutil.disk_usage(path.parent).free < 3 * path.stat().st_size:
            raise OSError(errno.ENOSPC, "not enough free space")
        connection.execute("VACUUM")
        empty_log(connection)
        connection.execute(f"PRAGMA application_id={COMPACTED}")
    return True
