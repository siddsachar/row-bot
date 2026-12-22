"""Projects' schema (5.6 P1) is added at start-up to any older threads.db, without touching a chat's row.

The oldest threads.db shape (the first four columns, as every release since 5.0.0 started from) gets the
project column, its index and the two project tables; starting again changes nothing.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

pytestmark = pytest.mark.subsystem


def _schema(path: str) -> tuple[set[str], set[str], set[str], list[tuple]]:
    with closing(sqlite3.connect(path)) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(thread_meta)")}
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        indexes = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        rows = conn.execute("SELECT thread_id, name, created_at, updated_at, chat_project_id FROM thread_meta "
                            "ORDER BY thread_id").fetchall()
    return columns, tables, indexes, rows


def test_an_old_threads_db_gains_projects_once_and_keeps_every_chat_as_it_was(tmp_path, monkeypatch,
                                                                              reload_for_data_dir):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    path = data_dir / "threads.db"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE thread_meta (thread_id TEXT PRIMARY KEY, name TEXT, created_at TEXT, "
                     "updated_at TEXT)")
        conn.executemany("INSERT INTO thread_meta VALUES (?, ?, ?, ?)", [
            ("old-1", "Garden plans", "2026-01-02T09:00:00", "2026-01-03T10:00:00"),
            ("old-2", "Taxes", "2026-02-02T09:00:00", "2026-02-03T10:00:00")])
    (threads,) = reload_for_data_dir(data_dir, "row_bot.threads")
    monkeypatch.setattr(threads, "DB_PATH", str(path))

    threads._init_thread_db(raise_on_error=True)
    first = _schema(str(path))
    columns, tables, indexes, rows = first
    assert "chat_project_id" in columns
    assert {"chat_projects", "chat_project_documents"} <= tables
    assert "idx_thread_meta_chat_project" in indexes
    assert rows == [("old-1", "Garden plans", "2026-01-02T09:00:00", "2026-01-03T10:00:00", ""),
                    ("old-2", "Taxes", "2026-02-02T09:00:00", "2026-02-03T10:00:00", "")]

    threads._init_thread_db(raise_on_error=True)
    assert _schema(str(path)) == first
