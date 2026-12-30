"""A headless run's throwaway data folder goes when the run ends, also when a file in it is still open for a moment;
one that can't go is named, as it holds the run's chat. (``test_headless_run_process.py`` runs the real command.)"""

from __future__ import annotations

import logging
import signal
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from row_bot import activity_log
from row_bot.headless import run as headless_run

pytestmark = [pytest.mark.subsystem, pytest.mark.installer, pytest.mark.platform]

NAMED = "wasn't deleted, and it holds its chat"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A run's data folder with its chat in it. The modules a run loads are stand-ins: the test process's own keep
    their database and browser."""
    data = tmp_path / "row-bot-run-test"
    (data / "media").mkdir(parents=True)
    (data / "media" / "picture.png").write_bytes(b"x")
    chats = sqlite3.connect(data / "threads.db", check_same_thread=False)
    chats.execute("CREATE TABLE chat (words TEXT)")
    monkeypatch.setitem(sys.modules, "row_bot.threads", SimpleNamespace(conn=chats))
    for name in ("row_bot.activity_log", "row_bot.background_processes", "row_bot.tools.browser_tool"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    yield data
    chats.close()


def test_a_file_open_for_a_moment_only_delays_the_folder(folder, capsys):
    held = (folder / "scanned.db").open("wb")
    letting_go = threading.Timer(0.4, held.close)
    letting_go.start()

    headless_run._forget(folder, 20)

    letting_go.join()
    assert not folder.exists()
    assert capsys.readouterr().err == ""


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows keeps a file that is open")
def test_a_folder_that_cannot_go_is_named_and_only_the_open_file_stays(folder, capsys, caplog):
    caplog.set_level(logging.INFO, logger=headless_run.logger.name)
    with (folder / "held.db").open("wb"):
        started = time.monotonic()
        headless_run._forget(folder, 0.5)
        took = time.monotonic() - started

    assert took < 10
    assert [path.name for path in folder.iterdir()] == ["held.db"]
    said = capsys.readouterr().err
    assert NAMED in said and str(folder) in said
    assert str(folder) in caplog.text and "held.db" in caplog.text


def test_a_stop_signal_ends_the_wait_and_nothing_else(folder, capsys, monkeypatch):
    tried = threading.Event()
    monkeypatch.setattr(headless_run.shutil, "rmtree", lambda *_args, **_options: tried.set())
    threading.Thread(target=lambda: tried.wait(20) and signal.raise_signal(signal.SIGINT)).start()
    before = signal.getsignal(signal.SIGINT)

    started = time.monotonic()
    headless_run._forget(folder, 60)  # KeyboardInterrupt here would lose the run's answer

    assert time.monotonic() - started < 30
    assert signal.getsignal(signal.SIGINT) is before
    assert NAMED in capsys.readouterr().err


def test_what_the_run_itself_has_open_is_closed_first(folder, capsys, monkeypatch):
    """The browser's profile, and the activity log's row of a command that was just stopped: its own thread is still
    writing it when the run ends."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(folder))
    monkeypatch.setitem(sys.modules, "row_bot.activity_log", activity_log)
    profile = (folder / "cookies").open("wb")
    monkeypatch.setitem(sys.modules, "row_bot.tools.browser_tool", SimpleNamespace(
        get_session_manager=lambda: SimpleNamespace(kill_all=profile.close)))
    writing, write = threading.Event(), activity_log._write_call

    def slowly(connection, call):
        write(connection, call)
        writing.set()
        time.sleep(0.4)

    monkeypatch.setattr(activity_log, "_write_call", slowly)
    activity_log.record(activity_log.ToolCall(call_id="stopped", tool="run_command", failed=True))
    assert writing.wait(20)

    headless_run._forget(folder, 20)

    assert profile.closed and not folder.exists()
    assert capsys.readouterr().err == ""
