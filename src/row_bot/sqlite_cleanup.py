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


_SPACE = "row_bot_overwritten_space"
_BATCH_PAGES = 512  # 2 MB: a chat's own save waits a few milliseconds for one.
_PAUSE = 0.02


def overwrite_free_pages(conn: sqlite3.Connection) -> None:
    """Write zeros over the file's unused pages, for a store whose saves are too large to overwrite each time.

    A table of zeros takes the unused pages, a small batch at a time with a pause in between, and is dropped: nothing
    else in the file is touched or moved, and one cut short leaves only that table, which the next one drops first.
    The file never grows for it: each batch takes only what is unused while it holds the write lock.
    Raises when it can't finish now: a full disk, a lock, or another connection that keeps writing, or reads so long
    that the log would grow.
    """
    size = conn.execute("PRAGMA page_size").fetchone()[0]
    conn.execute("PRAGMA secure_delete=FAST")  # Also clears a page it uses for the table itself.

    def free() -> int:
        return conn.execute("PRAGMA freelist_count").fetchone()[0]

    def pages() -> int:
        return conn.execute("PRAGMA page_count").fetchone()[0]

    def fill() -> int:
        """Zeros over one batch; how many pages it took. A page the table needs for itself comes out of the batch."""
        conn.execute("BEGIN IMMEDIATE")  # No chat takes a page between counting them and using them.
        with conn:
            before = pages()
            batch = min(free(), _BATCH_PAGES)
            for count in range(batch, max(batch - 5, -1), -1):
                conn.execute("SAVEPOINT batch")
                # The part over whole pages stays in the table's own page, so the last page is full of zeros too.
                conn.execute(f"INSERT INTO {_SPACE}(zeros) VALUES (zeroblob(?))", (count * (size - 4) + size // 4,))
                if pages() <= before:
                    conn.execute("RELEASE batch")
                    return count
                conn.execute("ROLLBACK TO batch")
                conn.execute("RELEASE batch")
        return 0

    def drop() -> None:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (_SPACE,)).fetchone():
            while True:
                with conn:
                    if not conn.execute(f"DELETE FROM {_SPACE} WHERE id IN (SELECT id FROM {_SPACE} LIMIT 16)").rowcount:
                        break
            conn.execute(f"DROP TABLE {_SPACE}")

    drop()
    left = 2 * free() + _BATCH_PAGES  # More comes free while chats go on; it isn't followed forever.
    if left == _BATCH_PAGES:
        return
    conn.execute(f"CREATE TABLE {_SPACE} (id INTEGER PRIMARY KEY, zeros BLOB)")  # On an unused page: there is one.
    try:
        while free():
            left -= max(fill(), 1)
            if left < 0:
                raise sqlite3.OperationalError("the database is being written")
            _busy, logged, copied = conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
            if logged - copied > 32 * _BATCH_PAGES:
                raise sqlite3.OperationalError("the database is being read")
            time.sleep(_PAUSE)
    finally:
        drop()
