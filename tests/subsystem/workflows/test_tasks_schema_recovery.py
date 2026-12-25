from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest

from tests.helpers.stopped_clock import stop_clock


pytestmark = pytest.mark.platform


REQUIRED_TABLES = {
    "tasks",
    "task_runs",
    "approval_requests",
    "approval_channel_refs",
    "channel_thread_refs",
    "channel_thread_notifications",
}


def _fresh_tasks(tmp_path, reload_for_data_dir):

    return reload_for_data_dir(tmp_path, "row_bot.tasks")[0]


def _tables(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as conn:
        return {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }


def test_empty_data_dir_creates_required_task_tables_on_first_use(tmp_path, reload_for_data_dir):
    tasks = _fresh_tasks(tmp_path, reload_for_data_dir)
    assert not (tmp_path / "tasks.db").exists(), "the import opens nothing"

    assert tasks.list_tasks() == []
    assert tasks.diagnose_task_schema()["ok"] is True
    assert REQUIRED_TABLES <= _tables(tmp_path / "tasks.db")


def test_partial_tasks_db_repairs_missing_task_runs_and_preserves_rows(tmp_path, reload_for_data_dir):
    db_path = tmp_path / "tasks.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE tasks ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL, prompts TEXT NOT NULL, "
            "created_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO tasks (id, name, prompts, created_at) VALUES (?, ?, ?, ?)",
            ("task-1", "Keep Me", '["hello"]', "2026-01-01T00:00:00"),
        )
        conn.commit()

    tasks = _fresh_tasks(tmp_path, reload_for_data_dir)
    rows = tasks.list_tasks()

    assert REQUIRED_TABLES <= _tables(db_path)
    assert any(row["id"] == "task-1" and row["name"] == "Keep Me" for row in rows)


def test_get_recent_runs_repairs_missing_task_runs(tmp_path, reload_for_data_dir):
    db_path = tmp_path / "tasks.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE tasks ("
            "id TEXT PRIMARY KEY, name TEXT NOT NULL, prompts TEXT NOT NULL, "
            "created_at TEXT NOT NULL)"
        )
        conn.commit()

    tasks = _fresh_tasks(tmp_path, reload_for_data_dir)

    assert tasks.get_recent_runs() == []
    assert "task_runs" in _tables(db_path)


def test_corrupt_tasks_db_is_backed_up_and_recreated(tmp_path, reload_for_data_dir):
    db_path = tmp_path / "tasks.db"
    db_path.write_bytes(b"not a sqlite database")
    (tmp_path / "tasks.db-wal").write_text("wal", encoding="utf-8")
    (tmp_path / "tasks.db-shm").write_text("shm", encoding="utf-8")

    tasks = _fresh_tasks(tmp_path, reload_for_data_dir)
    tasks.list_tasks()  # the first use repairs it
    diag = tasks.diagnose_task_schema()
    backups = list((tmp_path / "recovery").glob("tasks-db-corrupt-*"))

    assert diag["ok"] is True
    assert backups
    assert (backups[0] / "tasks.db").exists()
    assert (backups[0] / "tasks.db-wal").exists()
    assert (backups[0] / "tasks.db-shm").exists()


def test_a_tasks_db_set_aside_twice_in_a_second_keeps_both_copies(tmp_path, monkeypatch, reload_for_data_dir):
    tasks = _fresh_tasks(tmp_path, reload_for_data_dir)
    stop_clock(monkeypatch, tasks)
    kept = []
    for damaged in (b"the person's workflows", b"the new one, damaged too"):
        for file in tmp_path.glob("tasks.db*"):
            file.unlink()
        (tmp_path / "tasks.db").write_bytes(damaged)
        kept.append(Path(tasks.ensure_task_schema(repair=True, force=True)["last_repair"]["backup_dir"]) / "tasks.db")

    assert [copy.read_bytes() for copy in kept] == [b"the person's workflows", b"the new one, damaged too"]


def test_workflow_migration_skips_malformed_rows_after_schema_exists(tmp_path, reload_for_data_dir):
    old_db = tmp_path / "workflows.db"
    with sqlite3.connect(old_db) as conn:
        conn.execute(
            "CREATE TABLE workflows ("
            "id TEXT, name TEXT, description TEXT, icon TEXT, prompts TEXT, "
            "schedule TEXT, enabled INTEGER, last_run TEXT, created_at TEXT, "
            "sort_order INTEGER)"
        )
        conn.execute(
            "INSERT INTO workflows VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("good", "Good", "", "*", '["ok"]', None, 1, None, "2026-01-01", 0),
        )
        conn.execute(
            "INSERT INTO workflows VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("bad", "Bad", "", "*", None, None, 1, None, "2026-01-01", 1),
        )
        conn.commit()

    tasks = _fresh_tasks(tmp_path, reload_for_data_dir)
    rows = tasks.list_tasks()

    assert any(row["id"] == "good" for row in rows)
    assert not any(row["id"] == "bad" for row in rows)
    assert (tmp_path / ".workflows_migrated").exists()


def test_launcher_recovery_args_and_backup_family(tmp_path, monkeypatch):
    import row_bot.launcher as launcher

    args = launcher._build_arg_parser().parse_args(["--reset-tasks-db"])
    assert args.reset_tasks_db is True
    args = launcher._build_arg_parser().parse_args(["--reset-db"])
    assert args.reset_db is True
    args = launcher._build_arg_parser().parse_args(["--restore-data"])
    assert args.restore_data == "latest"

    db_path = tmp_path / "tasks.db"
    db_path.write_text("db", encoding="utf-8")
    Path(str(db_path) + "-wal").write_text("wal", encoding="utf-8")
    Path(str(db_path) + "-shm").write_text("shm", encoding="utf-8")
    moved = launcher._backup_family(db_path, tmp_path / "backup")

    assert len(moved) == 3
    assert not db_path.exists()
    assert (tmp_path / "backup" / "tasks.db").exists()
    assert (tmp_path / "backup" / "tasks.db-wal").exists()
    assert (tmp_path / "backup" / "tasks.db-shm").exists()


def test_compacting_the_chats_is_refused_while_row_bot_runs_on_the_folder(tmp_path, monkeypatch, capsys):
    """R13: the compact rewrites threads.db, so it runs only with the app closed, and says what it did."""
    import row_bot.launcher as launcher
    from row_bot import chat_compact

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))

    args = launcher._build_arg_parser().parse_args(["--compact-chats"])
    assert args.compact_chats is True
    assert launcher._hand_off_to_running_instance(args) == 1, "another launcher holds the folder: nothing runs"
    assert capsys.readouterr().out.strip() == "Quit Row-Bot (or stop the server) before compacting chats."

    monkeypatch.setattr(chat_compact, "compact",
                        lambda path: {"before": 20 * 1024 ** 3, "after": 1024 ** 3, "checkpoints": 12_345})
    assert launcher._compact_chats() == 0
    said = capsys.readouterr().out
    assert "20.0 GB -> 1.0 GB (12,345 old saved states removed)" in said and "threads.db.pre-compact" in said

    # A small database says its size in MB or KB, not "0.0 GB -> 0.0 GB" (W9), and space that came back with
    # no saved state removed isn't "0 removed" (M13).
    monkeypatch.setattr(chat_compact, "compact",
                        lambda path: {"before": int(9.7 * 1024 ** 2), "after": 512 * 1024, "checkpoints": 0})
    assert launcher._compact_chats() == 0
    assert "Chat database: 9.7 MB -> 512 KB (unused space given back)." in capsys.readouterr().out


def test_two_reads_that_both_create_the_workflow_store_both_get_it(tmp_path, reload_for_data_dir):
    # The store's file is new (removed, or replaced by a repair) when two reads open
    # it: switching a new file to WAL, SQLite refuses the second connection at once
    # ("database is locked") rather than waiting. The Windows nightly hit it.
    tasks = _fresh_tasks(tmp_path, reload_for_data_dir)
    errors: list[BaseException] = []
    for _ in range(15):
        if errors:
            break
        for suffix in ("", "-wal", "-shm"):
            (tmp_path / f"tasks.db{suffix}").unlink(missing_ok=True)
        start = threading.Barrier(2)

        def read() -> None:
            start.wait()
            try:
                tasks.list_tasks()
            except BaseException as exc:  # noqa: BLE001 - collected for the assertion
                errors.append(exc)

        readers = [threading.Thread(target=read) for _ in range(2)]
        for reader in readers:
            reader.start()
        for reader in readers:
            reader.join()
    assert errors == []
