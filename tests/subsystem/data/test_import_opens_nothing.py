"""Importing Row-Bot's modules creates and opens nothing in the data folder.

A plain ``import row_bot.agent`` (a one-line script, a ``--help``) ran the task database's repair, set up the
chat and memory databases and made folders in whatever data folder the environment named, the person's own
included. They are made on first use now.
"""
from __future__ import annotations

import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

_FIXTURES_552 = Path(__file__).resolve().parents[2] / "fixtures" / "data_folder_552"

# The modules that made or opened something at import (#1822 follow-up).
_MODULES = (
    "row_bot.api_keys",
    "row_bot.models",
    "row_bot.knowledge_graph",
    "row_bot.memory",
    "row_bot.tasks",
    "row_bot.threads",
    "row_bot.tools.tracker_tool",
    "row_bot.tools.x_tool",
)


def _read_only(folder: Path) -> None:
    folder.chmod(stat.S_IREAD | stat.S_IEXEC)


def _tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as conn:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_importing_the_data_modules_leaves_an_empty_read_only_data_folder_untouched(
        tmp_path, reload_for_data_dir):
    data = tmp_path / "data"
    data.mkdir()
    _read_only(data)
    try:
        reload_for_data_dir(data, *_MODULES)
        assert sorted(path.name for path in data.iterdir()) == []
    finally:
        data.chmod(stat.S_IRWXU)


def test_a_data_folder_that_is_not_there_is_not_made_by_an_import(tmp_path, reload_for_data_dir):
    data = tmp_path / "not-yet"

    reload_for_data_dir(data, *_MODULES)

    made = sorted(path.relative_to(data).as_posix() for path in data.rglob("*"))
    assert not data.exists(), f"It holds {made}; running: {sorted(thread.name for thread in threading.enumerate())}"


def test_first_use_sets_each_database_up(tmp_path, reload_for_data_dir):
    data = tmp_path / "data"
    knowledge_graph, tasks, threads = reload_for_data_dir(
        data, "row_bot.knowledge_graph", "row_bot.tasks", "row_bot.threads")
    assert not data.exists()

    tasks.create_task("Morning brief", prompts=["Summarise the news"])
    assert {"tasks", "task_runs"} <= _tables(data / "tasks.db")

    knowledge_graph._get_conn().close()  # noqa: SLF001
    assert {"entities", "relations"} <= _tables(Path(knowledge_graph.DB_PATH))

    threads._save_thread_meta("t-1", "A chat")  # noqa: SLF001
    assert "thread_meta" in _tables(data / "threads.db")
    assert (data / "thread_ui").is_dir() and (data / "media").is_dir()
    threads.checkpointer.setup()
    assert "checkpoints" in _tables(data / "threads.db")


@pytest.mark.slow
def test_importing_the_agent_in_a_fresh_process_touches_an_empty_read_only_data_folder_not_at_all(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    _read_only(data)
    env = {**os.environ, "ROW_BOT_DATA_DIR": str(data), "ROW_BOT_INSTALL_COUNT": "0"}
    try:
        result = subprocess.run([sys.executable, "-I", "-c", "import row_bot.agent, row_bot.server"], env=env,
                                capture_output=True, text=True, timeout=300, check=False)
        assert result.returncode == 0, result.stderr[-2000:]
        assert sorted(path.name for path in data.iterdir()) == []
    finally:
        data.chmod(stat.S_IRWXU)


def test_threads_first_using_a_fresh_folder_together_set_it_up_once(tmp_path, monkeypatch, reload_for_data_dir):
    """Two threads' first use can't both run the repair, the migrations or the index fill."""
    data = tmp_path / "data"
    knowledge_graph, tasks, threads = reload_for_data_dir(
        data, "row_bot.knowledge_graph", "row_bot.tasks", "row_bot.threads")
    runs: dict[str, int] = {"tasks": 0, "memory": 0, "chats": 0}

    def counted(module, name: str, key: str) -> None:
        original = getattr(module, name)

        def wrapper(*args, **kwargs):
            runs[key] += 1
            time.sleep(0.05)  # Widens the window two set-ups would share.
            return original(*args, **kwargs)
        monkeypatch.setattr(module, name, wrapper)

    counted(tasks, "_init_db", "tasks")
    counted(knowledge_graph, "_init_db", "memory")
    counted(threads, "_init_thread_db", "chats")
    start = threading.Barrier(8)

    def first_use(_index: int) -> None:
        start.wait(5)
        tasks._get_conn().close()  # noqa: SLF001
        knowledge_graph._get_conn().close()  # noqa: SLF001
        threads._ensure_thread_db()  # noqa: SLF001
        threads.checkpointer.conn.execute("SELECT 1")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(first_use, range(8)))

    assert runs == {"tasks": 1, "memory": 1, "chats": 1}


def _folder_from_552(data: Path) -> None:
    data.mkdir()
    for name in ("tasks", "threads", "memory"):
        script = (_FIXTURES_552 / f"{name}.sql").read_text(encoding="utf-8")
        with sqlite3.connect(data / f"{name}.db") as conn:
            conn.executescript(script)


def test_a_552_data_folder_is_migrated_on_first_use_and_keeps_what_it_held(tmp_path, reload_for_data_dir):
    """A data folder from 5.5.2 opened by this build: the import leaves it as it was, the first use brings each
    database up to date, and the task, chat and memory it held are all there."""
    data = tmp_path / "data"
    _folder_from_552(data)
    before = {path.name: path.read_bytes() for path in data.iterdir()}

    knowledge_graph, tasks, threads = reload_for_data_dir(
        data, "row_bot.knowledge_graph", "row_bot.tasks", "row_bot.threads")
    assert {path.name: path.read_bytes() for path in data.iterdir()} == before, "the import changed nothing"

    assert [task["name"] for task in tasks.list_tasks()] == ["Morning brief"]
    assert tasks.diagnose_task_schema()["ok"] is True

    assert [thread[0] for thread in threads._list_threads()] == ["chat-552"]  # noqa: SLF001
    with sqlite3.connect(data / "threads.db") as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(thread_meta)")}
    assert {"google_content_at", "google_accounts", "chat_project_id"} <= columns, "5.6's columns were added"

    assert knowledge_graph.get_entity("memory-552")["description"] == "The person drinks green tea"
    assert [hit["id"] for hit in knowledge_graph.fts_search_entities("green tea")] == ["memory-552"]
