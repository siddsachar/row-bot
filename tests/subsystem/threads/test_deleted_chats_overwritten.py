"""The words of a deleted chat leave threads.db's file and its log, also where earlier saves left copies of them."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import empty_checkpoint

from tests.subsystem.threads.test_thread_cleanup import _fresh_stack

WORD = b"zyxquorble"


@pytest.fixture
def stack(tmp_path, reload_for_data_dir, monkeypatch):
    made = _fresh_stack(tmp_path, reload_for_data_dir)
    # Only the chat database's own part of the idle pass.
    monkeypatch.setattr(made["cleanup"], "sweep_orphaned_thread_artifacts", dict)
    monkeypatch.setattr("row_bot.storage_cleanup.clean_up", dict)
    monkeypatch.setattr("row_bot.downloads_location.remove_leftovers", lambda: 0)
    return made["threads"], made["cleanup"]


def _save(threads, chat: str, messages: list, step: int) -> None:
    checkpoint = empty_checkpoint()
    checkpoint["channel_values"] = {"messages": list(messages)}
    checkpoint["channel_versions"] = {"messages": f"{step:032}.0"}
    saved = threads.checkpointer.put({"configurable": {"thread_id": chat, "checkpoint_ns": ""}}, checkpoint,
                                     {"step": step, "source": "loop"}, {})
    threads.checkpointer.put_writes(saved, [("messages", messages[-1:])], "task")


def _chat(threads, name: str, word: str, steps: int = 12) -> str:
    chat = threads.create_thread(f"{word} chat", seed_default_skills=False)
    messages: list = []
    for step in range(steps):
        messages.append((AIMessage if step % 2 else HumanMessage)(f"{word} {step} " + f"{name} said this. " * 150))
        _save(threads, chat, messages, step)
        with closing(threads.open_to_write()) as conn, conn:
            conn.execute("UPDATE thread_meta SET summary=? WHERE thread_id=?", (f"{word} so far " * (steps - step), chat))
    return chat


def _left(threads) -> int:
    path = Path(threads.DB_PATH)
    return sum(file.read_bytes().count(WORD) for file in (path, path.with_name(path.name + "-wal")) if file.exists())


def _messages(threads, chat: str) -> list[str]:
    return [message.content for message in threads.get_latest_checkpoint_messages(chat)]


def test_a_deleted_chats_words_are_overwritten_once_undo_has_ended(stack) -> None:
    threads, cleanup = stack
    kept = _chat(threads, "kept", "wanted")
    before = _messages(threads, kept)
    gone = _chat(threads, "gone", WORD.decode())
    _chat(threads, "later", "another")  # Its saves use some of the space again.
    assert _left(threads)

    cleanup.hold_thread_deletion(gone)
    assert cleanup.finish_held_deletions(now=datetime.now(timezone.utc) + timedelta(minutes=1)) == 1

    assert _left(threads) == 0
    assert _messages(threads, kept) == before and len(before) == 12
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_the_idle_pass_overwrites_what_another_delete_left(stack) -> None:
    threads, cleanup = stack
    kept = _chat(threads, "kept", "wanted")
    cleanup.delete_thread(_chat(threads, "gone", WORD.decode()))  # Without Undo, as a helper's chat goes.
    assert _left(threads)

    cleanup.run_idle_maintenance()

    assert _left(threads) == 0 and len(_messages(threads, kept)) == 12


def test_words_of_chats_deleted_by_an_older_version_go_in_the_first_idle_pass_only(stack, monkeypatch) -> None:
    threads, cleanup = stack
    chat = _chat(threads, "gone", WORD.decode())
    with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:  # As 5.5 deleted it.
        for table in ("checkpoints", "writes", "thread_events", "thread_meta"):
            conn.execute(f"DELETE FROM {table} WHERE thread_id=?", (chat,))
    kept = _chat(threads, "kept", "wanted")
    assert _left(threads)

    cleanup.run_idle_maintenance()
    assert _left(threads) == 0 and len(_messages(threads, kept)) == 12

    from row_bot import sqlite_cleanup
    monkeypatch.setattr(sqlite_cleanup, "overwrite_free_pages", lambda _conn: pytest.fail("nothing was deleted since"))
    cleanup.run_idle_maintenance()


def test_a_large_database_is_left_for_the_idle_pass_and_never_rewritten_for_this(stack, monkeypatch) -> None:
    threads, cleanup = stack
    _chat(threads, "kept", "wanted")
    chat = _chat(threads, "gone", WORD.decode())
    monkeypatch.setattr(cleanup, "OVERWRITE_AT_ONCE_BYTES", 0)
    monkeypatch.setattr(cleanup, "REWRITE_BYTES", 0)
    monkeypatch.setattr(cleanup, "SQLITE_COMPACT_MIN_FREE_RATIO", 1.0)

    cleanup.delete_thread(chat)
    assert cleanup.overwrite_deleted_chats() is False and _left(threads)

    result = cleanup.run_idle_maintenance()
    assert result["compaction"][0]["compacted"] is False
    assert _left(threads) == 0
    assert cleanup.overwrite_deleted_chats() is True


def test_a_chat_deleted_while_the_space_is_overwritten_asks_for_another_pass(stack, monkeypatch) -> None:
    threads, cleanup = stack
    from row_bot import sqlite_cleanup

    gone, late = _chat(threads, "gone", WORD.decode()), _chat(threads, "late", WORD.decode())
    cleanup.run_idle_maintenance()
    cleanup.delete_thread(gone)
    overwrite = sqlite_cleanup.overwrite_free_pages

    def meanwhile(conn) -> None:
        overwrite(conn)
        _save(threads, late, [HumanMessage(f"{WORD.decode()} last " * 2000)], 99)
        cleanup.delete_thread(late)

    monkeypatch.setattr(sqlite_cleanup, "overwrite_free_pages", meanwhile)
    cleanup.overwrite_deleted_chats()
    monkeypatch.setattr(sqlite_cleanup, "overwrite_free_pages", overwrite)
    assert _left(threads)

    assert cleanup.overwrite_deleted_chats() is True and _left(threads) == 0


def test_stopped_in_the_middle_it_loses_nothing_and_the_next_pass_finishes(stack, monkeypatch) -> None:
    threads, cleanup = stack
    from row_bot import sqlite_cleanup

    kept = _chat(threads, "kept", "wanted")
    cleanup.delete_thread(_chat(threads, "gone", WORD.decode()))
    with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:  # The table of zeros, as a stop leaves it.
        conn.execute(f"CREATE TABLE {sqlite_cleanup._SPACE} (id INTEGER PRIMARY KEY, zeros BLOB)")
        conn.execute(f"INSERT INTO {sqlite_cleanup._SPACE}(zeros) VALUES (zeroblob(100000))")
    assert len(_messages(threads, kept)) == 12

    cleanup.run_idle_maintenance()

    assert _left(threads) == 0 and len(_messages(threads, kept)) == 12
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (sqlite_cleanup._SPACE,)).fetchone()


def _pages(path) -> tuple[int, int]:
    with closing(sqlite3.connect(path)) as conn:
        return tuple(conn.execute(f"PRAGMA {name}").fetchone()[0] for name in ("page_count", "freelist_count"))


@pytest.mark.parametrize("rows", [2, 3, 4, 7, 40, 600])
def test_overwriting_never_makes_the_file_bigger_also_when_a_chat_saves_meanwhile(tmp_path, monkeypatch, rows) -> None:
    from row_bot import sqlite_cleanup

    path = tmp_path / "chats.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA secure_delete=FAST")  # As every connection that changes chats.
        conn.execute("CREATE TABLE kept (words TEXT)")
        conn.execute("CREATE TABLE gone (words TEXT)")
        with conn:
            conn.executemany("INSERT INTO gone VALUES (?)", [(WORD.decode() * 350,)] * rows)
        with conn:
            conn.execute("DELETE FROM gone")
        size, unused = _pages(path)
        assert unused
        saves = []

        def meanwhile(_seconds) -> None:
            """Between two batches a chat takes some of the space that was free."""
            with closing(sqlite3.connect(path)) as chat, chat:
                if chat.execute("PRAGMA freelist_count").fetchone()[0] > 3:
                    chat.execute("INSERT INTO kept VALUES (?)", ("wanted " * 1000,))
                    saves.append(1)

        monkeypatch.setattr(sqlite_cleanup.time, "sleep", meanwhile)
        watched = []
        conn.set_trace_callback(lambda _sql: watched.append(1))
        sqlite_cleanup.overwrite_free_pages(conn)
        conn.set_trace_callback(None)
        assert watched and _pages(path)[0] == size
        assert conn.execute("SELECT COUNT(*) FROM kept").fetchone()[0] == len(saves) and (saves or rows < 600)
        sqlite_cleanup.empty_log(conn)
    assert WORD not in path.read_bytes()


@pytest.mark.parametrize("trouble", ["full disk", "locked"])
def test_a_full_disk_or_a_lock_ends_it_quietly_and_a_later_pass_does_it(stack, monkeypatch, trouble) -> None:
    threads, cleanup = stack
    kept = _chat(threads, "kept", "wanted")
    cleanup.delete_thread(_chat(threads, "gone", WORD.decode()))
    connect = sqlite3.connect
    writer = connect(threads.DB_PATH, isolation_level=None)
    if trouble == "locked":
        writer.execute("BEGIN IMMEDIATE")
    else:
        from row_bot import sqlite_cleanup

        class Full(sqlite3.Connection):
            def execute(self, sql, *args):
                if sql.startswith(f"INSERT INTO {sqlite_cleanup._SPACE}"):
                    raise sqlite3.OperationalError("database or disk is full")
                return super().execute(sql, *args)

        monkeypatch.setattr(cleanup.sqlite3, "connect", lambda *args, **kw: connect(*args, **{"factory": Full, **kw}))

    assert cleanup.overwrite_deleted_chats(idle=True) is False and _left(threads)

    if trouble == "locked":
        writer.execute("ROLLBACK")
    writer.close()
    monkeypatch.setattr(cleanup.sqlite3, "connect", connect)
    cleanup.run_idle_maintenance()
    assert _left(threads) == 0 and len(_messages(threads, kept)) == 12


@pytest.mark.parametrize("busy", ["answering", "workflow", "approval", "workflow waits"])
def test_the_database_is_not_rewritten_while_something_works_or_waits(stack, monkeypatch, busy) -> None:
    from row_bot import tasks
    from row_bot.runtime import executions

    threads, cleanup = stack
    _chat(threads, "kept", "wanted")
    cleanup.delete_thread(_chat(threads, "gone", WORD.decode()))
    with monkeypatch.context() as now:
        if busy == "answering":
            now.setattr(executions, "generation_registry", SimpleNamespace(
                active=lambda *_: (SimpleNamespace(conversation_id="kept"),)))
        elif busy == "workflow":
            now.setattr(tasks, "get_running_tasks", lambda: {"task": {"name": "Digest"}})
        elif busy == "approval":
            now.setattr(tasks, "get_pending_approvals", lambda **_: [{"id": "card"}])
        else:
            now.setattr(tasks, "count_waiting_runs", lambda: 1)
        assert cleanup.run_idle_maintenance()["compaction"][0]["reason"] == "in_use"
        with closing(sqlite3.connect(threads.DB_PATH)) as conn:
            assert not threads.overwritten_to_date(conn), "it isn't taken as done"

    assert cleanup.run_idle_maintenance()["compaction"][0]["compacted"] is True
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        assert threads.overwritten_to_date(conn)
    assert _left(threads) == 0


def test_a_process_that_ends_while_it_rewrites_leaves_every_chat(stack, tmp_path) -> None:
    threads, cleanup = stack
    kept = _chat(threads, "kept", "wanted")
    before = _messages(threads, kept)
    cleanup.delete_thread(_chat(threads, "gone", WORD.decode()))
    script = tmp_path / "ends.py"
    script.write_text(
        "import os, sqlite3, sys\n"
        "conn = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
        "steps = []\n"
        "def end():\n"
        "    steps.append(1)\n"
        "    if len(steps) == 3:\n"
        "        os._exit(7)\n"
        "conn.set_progress_handler(end, 20)\n"
        "conn.execute('VACUUM')\n", encoding="utf-8")
    assert subprocess.run([sys.executable, "-I", str(script), str(threads.DB_PATH)], timeout=60,
                          env=dict(os.environ)).returncode == 7

    assert _messages(threads, kept) == before
    cleanup.run_idle_maintenance()
    assert _left(threads) == 0 and _messages(threads, kept) == before
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_while_another_reads_it_waits_and_no_save_waits_for_it(stack) -> None:
    threads, cleanup = stack
    kept = _chat(threads, "kept", "wanted")
    cleanup.delete_thread(_chat(threads, "gone", WORD.decode()))
    with closing(sqlite3.connect(threads.DB_PATH, isolation_level=None)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM thread_meta").fetchone()

        assert cleanup.overwrite_deleted_chats(idle=True) is False
        _save(threads, kept, [HumanMessage("wanted still saves")], 50)
        reader.execute("ROLLBACK")

    cleanup.run_idle_maintenance()
    assert _left(threads) == 0 and _messages(threads, kept) == ["wanted still saves"]


def test_a_rewrite_that_could_not_run_is_done_by_the_next_idle_pass(stack, monkeypatch) -> None:
    threads, cleanup = stack
    _chat(threads, "kept", "wanted")
    cleanup.delete_thread(_chat(threads, "gone", WORD.decode()))
    usage = cleanup.shutil.disk_usage
    monkeypatch.setattr(cleanup.shutil, "disk_usage", lambda _path: SimpleNamespace(free=0))
    assert cleanup.run_idle_maintenance()["compaction"][0]["reason"] == "insufficient_temporary_space"

    monkeypatch.setattr(cleanup.shutil, "disk_usage", usage)
    assert cleanup.run_idle_maintenance()["compaction"][0]["compacted"] is True
    assert cleanup.run_idle_maintenance()["compaction"][0]["compacted"] is False
    assert _left(threads) == 0
