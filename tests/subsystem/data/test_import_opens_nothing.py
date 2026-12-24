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
from pathlib import Path

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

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

    assert not data.exists()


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
