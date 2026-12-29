"""Real background processes: Stop ends the whole tree, quitting stops everything, a long
command carries on in the background, and a server's local address is verified (F1, F6)."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from row_bot import background_processes as processes
from row_bot.tools import shell_tool

pytestmark = [pytest.mark.subsystem, pytest.mark.platform, pytest.mark.slow]

FAMILY = """
import subprocess, sys, time
mode = sys.argv[1]
if mode == "grandchild":
    time.sleep(600)
elif mode == "child":
    grandchild = subprocess.Popen([sys.executable, __file__, "grandchild"])
    print("grandchild", grandchild.pid, flush=True)
    time.sleep(600)
else:
    child = subprocess.Popen([sys.executable, __file__, "child"])
    print("child", child.pid, flush=True)
    time.sleep(600)
"""

OPENER = """
import subprocess, sys
kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
opened = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], **kwargs)
print("opened", opened.pid, flush=True)
"""

SERVER = """
import socket, time
server = socket.socket()
server.bind(("127.0.0.1", 0))
server.listen()
print(f"Serving on http://127.0.0.1:{server.getsockname()[1]}/", flush=True)
time.sleep(600)
"""

# A server that writes a lot: it would block on a full pipe, or die writing to a closed one, if nothing read it.
CHATTY = """
import sys, time
beats = sys.argv[1]
for beat in range(60000):
    print("x" * 1000, flush=True)
    with open(beats, "w") as out:
        out.write(str(beat))
    time.sleep(0.01)
"""

# Row-Bot's own process: it starts the server as a background process, then exits, released (as a headless run
# ends) or not (as the app's process ends).
HOST = """
import sys
from row_bot import background_processes as processes
chatty, beats, folder, mode = sys.argv[1:5]
record = processes.start("run", [sys.executable, chatty, beats], command="chatty server", folder=folder)
print(record.pid, flush=True)
if mode == "release":
    processes.release_running()
"""


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    yield
    processes.stop_all(timeout=20)


def _python(tmp_path, name: str, source: str, *args: str) -> str:
    script = tmp_path / f"{name}.py"
    script.write_text(source, encoding="utf-8", newline="\n")
    parts = [sys.executable, str(script), *args]
    if os.name == "nt":
        return "& " + " ".join("'" + part.replace("'", "''") + "'" for part in parts)
    return " ".join("'" + part.replace("'", "'\\''") + "'" for part in parts)


def _start(tmp_path, command: str, conversation: str = "conversation-a") -> processes.BackgroundProcess:
    return processes.start(conversation, shell_tool.shell_argv(command, cwd=tmp_path, report_cwd=False),
                           command=command, folder=str(tmp_path))


def _pid_after(record: processes.BackgroundProcess, label: str, timeout: float = 30) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for line in record.log.text()[0].splitlines():
            if line.startswith(label + " "):
                return int(line.split()[1])
        time.sleep(0.1)
    raise AssertionError(f"no {label} line in {record.log.text()[0]!r}")


def _gone(pid: int, timeout: float = 15) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(0.1)
    return False


def _kill(pid: int) -> None:
    try:
        psutil.Process(pid).kill()
    except psutil.Error:
        pass


def test_stop_ends_the_whole_tree_a_child_and_its_grandchild(tmp_path):
    record = _start(tmp_path, _python(tmp_path, "family", FAMILY, "parent"))
    child = _pid_after(record, "child")
    grandchild = _pid_after(record, "grandchild")
    assert psutil.pid_exists(child) and psutil.pid_exists(grandchild)

    processes.stop(record.process_id)

    assert processes.wait(record, 30)
    assert record.status == "stopped"
    assert _gone(child) and _gone(grandchild)


def test_quitting_stops_every_process(tmp_path):
    records = [_start(tmp_path, _python(tmp_path, "family", FAMILY, "parent"), conversation)
               for conversation in ("conversation-a", "conversation-b")]
    children = [_pid_after(record, "child") for record in records]

    assert processes.stop_all(by="quit", timeout=30) == 2

    assert [record.status for record in records] == ["stopped", "stopped"]
    assert all(_gone(pid) for pid in children)


def test_a_command_past_the_inline_limit_becomes_a_background_process_and_the_turn_returns(tmp_path):
    session = shell_tool.ShellSession(str(tmp_path))
    command = _python(tmp_path, "family", FAMILY, "parent")
    started = time.monotonic()

    result = session.run_command(command, timeout=2, conversation_id="conversation-a")

    assert time.monotonic() - started < 20
    assert result["exit_code"] is None and result["process_id"].startswith("proc-")
    record = processes.get(result["process_id"])
    assert record.kind == "command" and record.running
    child = _pid_after(record, "child")
    processes.stop(record.process_id, by="agent")
    assert processes.wait(record, 30) and _gone(child)


def test_a_finished_command_leaves_what_it_opened_but_a_process_takes_it_along(tmp_path):
    command = _python(tmp_path, "opener", OPENER)
    finished = shell_tool.ShellSession(str(tmp_path)).run_command(command, conversation_id="conversation-a")
    opened = int(finished["output"].split()[1])
    try:
        assert finished["exit_code"] == 0
        time.sleep(1)
        assert not _gone(opened, timeout=0.5)  # An app it opened keeps running, as before.
    finally:
        _kill(opened)

    record = _start(tmp_path, command)
    owned = _pid_after(record, "opened")
    assert processes.wait(record, 30)
    assert _gone(owned)  # start_process takes everything it started with it.


def test_a_server_is_verified_by_the_port_it_listens_on(tmp_path):
    record = _start(tmp_path, _python(tmp_path, "server", SERVER))
    deadline = time.monotonic() + 30
    while not record.urls and time.monotonic() < deadline:
        time.sleep(0.1)
    origin = record.urls[0]
    port = int(origin.rsplit(":", 1)[1])
    with socket.create_connection(("127.0.0.1", port), timeout=5):
        pass

    deadline = time.monotonic() + 30
    while not processes.owns_local_origin(origin) and time.monotonic() < deadline:
        record._ports_checked = 0.0
        time.sleep(0.2)

    assert processes.owns_local_origin(origin)
    assert any(server["verified"] and server["port"] == port for server in processes.local_servers())
    processes.stop(record.process_id)
    assert processes.wait(record, 30)
    assert not processes.owns_local_origin(origin)


@pytest.mark.skipif(os.name == "nt", reason="Stop ends a process group only outside Windows")
def test_stop_finishes_when_macos_refuses_to_signal_a_group_that_already_ended(tmp_path, monkeypatch):
    """The nightly macOS suite (18 Nov): a stopped server stayed running and kept its address for good, because
    macOS answers killpg on a group of ended, unreaped processes with EPERM, not ESRCH."""
    from row_bot.developer import runtime

    record = _start(tmp_path, _python(tmp_path, "server", SERVER))
    deadline = time.monotonic() + 30
    while not record.urls and time.monotonic() < deadline:
        time.sleep(0.1)
    real_killpg = os.killpg

    def killpg_as_on_macos(pgid, sig):
        real_killpg(pgid, sig)
        deadline = time.monotonic() + 10
        while runtime._group_has_live_members(pgid) and time.monotonic() < deadline:
            time.sleep(0.02)
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "killpg", killpg_as_on_macos)
    processes.stop(record.process_id)

    assert processes.wait(record, 30)
    assert record.outcome == "stopped"
    assert not processes.owns_local_origin(record.urls[0])


def _server_after_row_bot_exits(tmp_path, mode: str) -> tuple[int, Path]:
    scripts = {name: tmp_path / f"{name}.py" for name in ("chatty", "host")}
    scripts["chatty"].write_text(CHATTY, encoding="utf-8", newline="\n")
    scripts["host"].write_text(HOST, encoding="utf-8", newline="\n")
    beats = tmp_path / "beats.txt"
    host = subprocess.run([sys.executable, str(scripts["host"]), str(scripts["chatty"]), str(beats),
                           str(tmp_path), mode], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "ROW_BOT_DATA_DIR": str(tmp_path / "host-data")})
    assert host.returncode == 0, host.stderr
    return int(host.stdout.split()[0]), beats


def _beat(beats: Path) -> int:
    # The writer truncates the file before each beat, so an empty read is no beat yet, not beat 0.
    try:
        return int(beats.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return -1


def _beat_after(beats: Path, floor: int, timeout: float = 30) -> int:
    """The first beat past ``floor`` (or the last one read, at the deadline)."""
    deadline = time.monotonic() + timeout
    beat = _beat(beats)
    while beat <= floor and time.monotonic() < deadline:
        time.sleep(0.05)
        beat = max(beat, _beat(beats))
    return beat


def test_a_server_a_headless_run_started_keeps_running_and_writing_after_the_run_exits(tmp_path):
    """The end of a ``row-bot run`` releases what is running (``headless.run``): the server outlives the run's
    process, and its output, with nobody reading it any more, never blocks or ends it."""
    server, beats = _server_after_row_bot_exits(tmp_path, "release")
    try:
        # 200 lines of 1 KB: far more output than a pipe holds.
        before = _beat_after(beats, 200)
        assert before > 200, "the server never got past a pipe's worth of output"
        assert psutil.pid_exists(server) and not _gone(server, timeout=0.1)
        assert _beat_after(beats, before) > before, "still writing, so nothing blocks it"
    finally:
        _kill(server)


@pytest.mark.skipif(sys.platform == "darwin", reason="On macOS the app's quit (stop_all) ends them; no containment")
def test_without_a_release_a_server_ends_with_row_bots_process(tmp_path):
    """The app never releases: its process ending (even without Quit's stop_all) still ends what it started."""
    server, _beats = _server_after_row_bot_exits(tmp_path, "keep")
    try:
        assert _gone(server)
    finally:
        _kill(server)


# The process owner on a computer that can't contain a process: it refuses before the command runs.
REFUSES = """
import json, sys
sys.stdin.buffer.readline()
print(json.dumps({"version": 1, "sequence": 1, "event": "failed", "code": "process_containment_unavailable"}),
      flush=True)
raise SystemExit(126)
"""


def test_without_containment_a_real_process_runs_and_stop_still_ends_the_whole_tree(tmp_path, monkeypatch):
    from row_bot.developer import runtime

    real_launch = runtime.launch_tracked_process

    def launch(*args, contained=True, **kwargs):
        refuse = {"bootstrap_argv": [sys.executable, "-I", "-c", REFUSES]} if contained else {"contained": False}
        return real_launch(*args, **refuse, **kwargs)

    monkeypatch.setattr(runtime, "launch_tracked_process", launch)
    script = tmp_path / "family.py"
    script.write_text(FAMILY, encoding="utf-8")

    record = processes.start("conversation-a", [sys.executable, "-u", str(script), "parent"], command="family",
                             folder=str(tmp_path))
    try:
        assert record.running and not record.isolated
        deadline = time.monotonic() + 20
        while len(record.log.text()[0].split()) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        child = psutil.Process(int(record.log.text()[0].split()[1]))
        family = [psutil.Process(record.pid), child, *child.children(recursive=True)]
    finally:
        processes.stop(record.process_id)
    assert processes.wait(record, 15) and record.status == "stopped"
    _gone, alive = psutil.wait_procs(family, timeout=10)
    assert alive == []
