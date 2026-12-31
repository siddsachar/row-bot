"""After a crash, a later Row-Bot stops the local app programs it provably started, and nothing else.

A fake process table stands in for psutil in the deterministic tests; the one test that starts a real
program is marked slow."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import textwrap
import types

import pytest

from row_bot import owned_processes
from row_bot.mcp_client import runtime
from tests.subsystem.access.test_tunnel_lifecycle import OWN_CREATED, FakeProcesses

pytestmark = [pytest.mark.subsystem, pytest.mark.platform, pytest.mark.mcp_transport]

SERVER, CHILD, GRANDCHILD = 8101, 8102, 8103


class FamilyProcesses(FakeProcesses):
    """The fake process table, with each program's children."""

    def __init__(self) -> None:
        super().__init__()
        self.parents: dict[int, int] = {}

    def module(self) -> types.ModuleType:
        module = super().module()
        processes, base = self, module.Process

        class Process(base):
            def children(self, recursive: bool = False):
                found = [pid for pid, parent in processes.parents.items() if parent == self.pid and pid in processes.table]
                if recursive:
                    found += [grandchild.pid for pid in list(found) for grandchild in Process(pid).children(True)]
                return [Process(pid) for pid in found]
        module.Process = Process
        return module


@pytest.fixture
def table(monkeypatch) -> FamilyProcesses:
    fake = FamilyProcesses()
    monkeypatch.setitem(sys.modules, "psutil", fake.module())
    return fake


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    path = tmp_path / "runtime" / runtime.APP_PROCESSES
    monkeypatch.setattr(owned_processes, "ledger_path", lambda file: tmp_path / "runtime" / file)
    return path


def _entry(pid, created, *, name="node.exe", owner_pid=9999, owner_created=400.0):
    return {"pid": pid, "created": created, "name": name, "owner_pid": owner_pid, "owner_created": owner_created,
            "server": "Notes"}


def _write(path, *entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"agents": list(entries)}), encoding="utf-8")


def _records(path):
    return json.loads(path.read_text(encoding="utf-8"))["agents"]


def test_a_program_a_crashed_row_bot_started_is_stopped_with_its_tree(table, ledger):
    table.add(SERVER, 5000.0, name="node.exe")
    table.add(CHILD, 5001.0, name="node.exe")
    table.add(GRANDCHILD, 5002.0, name="python.exe")
    table.parents.update({CHILD: SERVER, GRANDCHILD: CHILD})
    _write(ledger, _entry(SERVER, 5000.0))
    assert runtime.cleanup_app_processes() == 1
    assert set(table.terminated) == {SERVER, CHILD, GRANDCHILD}
    assert not ledger.exists()


def test_only_provably_owned_programs_are_ever_stopped(table, ledger):
    table.add(9998, 400.0, name="python.exe")  # Another Row-Bot, still running.
    table.add(SERVER, 5000.0)  # Started by that running Row-Bot.
    table.add(8201, 900.0)  # The recorded pid now belongs to a newer program.
    table.add(8202, 700.0, name="explorer.exe")  # Same pid and time, but not the program recorded.
    table.add(8203, 5100.0)  # This Row-Bot's own, running.
    table.add(8300, 100.0, name="node.exe")  # Never recorded at all.
    running = _entry(SERVER, 5000.0, owner_pid=9998, owner_created=400.0)
    mine = _entry(8203, 5100.0, owner_pid=os.getpid(), owner_created=OWN_CREATED)
    unsure = _entry(8202, 700.0)
    _write(ledger, running, _entry(8201, 600.0), unsure, mine, _entry(8204, 800.0))
    assert runtime.cleanup_app_processes() == 0
    assert table.terminated == []
    assert set(table.table) >= {SERVER, 8201, 8202, 8203, 8300}
    assert _records(ledger) == [running, unsure, mine]  # Records of programs that are gone are dropped.
    del table.table[8202]
    assert runtime.cleanup_app_processes() == 0
    assert _records(ledger) == [running, mine]


def _crashed(path):
    """The Row-Bot that recorded these has ended."""
    _write(path, *({**entry, "owner_pid": 9999, "owner_created": 400.0} for entry in _records(path)))


def test_a_script_that_became_another_program_is_stopped_after_a_crash(table, ledger):
    """npx is a script: its process becomes node, with the same number and birth time and another name."""
    table.add(SERVER, 5000.0, name="env")
    assert owned_processes.record(ledger, SERVER, server="Notes")
    table.table[SERVER]["name"] = "node"
    assert owned_processes.note(ledger, SERVER)
    _crashed(ledger)
    assert runtime.cleanup_app_processes() == 1
    assert table.terminated == [SERVER] and not ledger.exists()


def test_a_crash_before_it_was_noted_again_leaves_it_running_and_recorded(table, ledger):
    table.add(SERVER, 5000.0, name="env")
    owned_processes.record(ledger, SERVER, server="Notes")
    table.table[SERVER]["name"] = "node"
    _crashed(ledger)
    left = _records(ledger)
    assert runtime.cleanup_app_processes() == 0
    assert table.terminated == [] and _records(ledger) == left
    del table.table[SERVER]
    assert runtime.cleanup_app_processes() == 0 and not ledger.exists()


def test_a_number_that_is_another_programs_by_now_is_never_noted_or_stopped(table, ledger):
    table.add(SERVER, 5000.0, name="env")
    owned_processes.record(ledger, SERVER, server="Notes")
    before = _records(ledger)
    for born in (5000.5, 9000.0):  # At nearly the same moment, or much later.
        table.add(SERVER, born, name="node")
        assert not owned_processes.note(ledger, SERVER)
        assert _records(ledger) == before
    _crashed(ledger)
    assert runtime.cleanup_app_processes() == 0
    assert table.terminated == [] and SERVER in table.table and not ledger.exists()


def test_a_server_whose_starter_has_ended_is_stopped_too(table, ledger):
    """npx starts node, which starts the server. With the ones between gone, nothing leads to it but the record."""
    for number, pid in enumerate((SERVER, CHILD, GRANDCHILD)):
        table.add(pid, 5000.0 + number, name="node")
    table.parents.update({CHILD: SERVER, GRANDCHILD: CHILD})
    owned_processes.record(ledger, SERVER, server="Notes")
    assert owned_processes.note(ledger, SERVER)
    del table.table[CHILD]
    assert owned_processes.note(ledger, SERVER)  # Noted before, so still known.
    del table.table[SERVER]
    _crashed(ledger)
    assert runtime.cleanup_app_processes() == 1
    assert table.terminated == [GRANDCHILD] and not ledger.exists()


def test_a_childs_number_that_is_another_programs_by_now_is_left_alone(table, ledger):
    table.add(SERVER, 5000.0, name="node")
    table.add(CHILD, 5001.0, name="node")
    table.parents[CHILD] = SERVER
    owned_processes.record(ledger, SERVER, server="Notes")
    owned_processes.note(ledger, SERVER)
    del table.table[SERVER]
    table.add(CHILD, 9000.0, name="node")
    _crashed(ledger)
    assert runtime.cleanup_app_processes() == 0
    assert table.terminated == [] and CHILD in table.table and not ledger.exists()


def test_a_program_that_could_not_be_stopped_keeps_its_record(table, ledger, monkeypatch):
    table.add(SERVER, 5000.0, name="node.exe")
    _write(ledger, _entry(SERVER, 5000.0))

    def refused(_self):
        raise PermissionError("access denied")
    with monkeypatch.context() as patch:
        patch.setattr(sys.modules["psutil"].Process, "terminate", refused)
        assert runtime.cleanup_app_processes() == 0
    assert _records(ledger) == [_entry(SERVER, 5000.0)]
    assert runtime.cleanup_app_processes() == 1 and not ledger.exists()


def test_another_row_bots_servers_are_never_touched(table, ledger, tmp_path):
    """One on a second data folder, or in a sandbox, keeps its own record, also when that Row-Bot has ended; one that
    shares this folder and still runs keeps its servers, whatever they started."""
    for pid, born in ((SERVER, 5000.0), (CHILD, 5001.0), (GRANDCHILD, 5002.0)):
        table.add(pid, born, name="node.exe")
    table.add(9998, 400.0, name="python.exe")
    others = {tmp_path / "second" / "runtime" / ledger.name: _entry(SERVER, 5000.0),
              tmp_path / "sandboxes" / "one" / "data" / "runtime" / ledger.name: _entry(CHILD, 5001.0)}
    for path, entry in others.items():
        _write(path, entry)
    running = _entry(8500, 100.0, owner_pid=9998) | {"family": [{"pid": GRANDCHILD, "created": 5002.0, "name": "node.exe"}]}
    _write(ledger, running)
    assert runtime.cleanup_app_processes() == 0
    assert table.terminated == [] and _records(ledger) == [running]
    assert all(_records(path) == [entry] for path, entry in others.items())


def test_a_record_without_a_name_is_never_acted_on_or_written(table, ledger):
    """Nothing tells a nameless record's program from another one that started at the same moment: start-up
    cleanup stops nothing (not its tree either) and drops the record; a program whose name cannot be read is
    never recorded."""
    table.add(SERVER, 5000.0, name="explorer.exe")
    table.add(CHILD, 5001.0, name="python.exe")
    table.parents[CHILD] = SERVER
    _write(ledger, _entry(SERVER, 5000.0, name=""), _entry(CHILD, 0, name="python.exe"))
    assert runtime.cleanup_app_processes() == 0
    assert table.terminated == [] and not ledger.exists()
    table.add(8400, 5200.0, name="")
    assert owned_processes.record(ledger, 8400, server="Notes") is False
    assert not ledger.exists()


def test_each_connection_records_its_program_and_forgets_it_once_ended(table, ledger, monkeypatch):
    """The runtime notes the program the SDK starts for a connection (and only one it starts for a
    connection), and forgets it when the connection has ended it."""
    from mcp.client import stdio as sdk_stdio

    assert getattr(sdk_stdio._create_platform_compatible_process, "row_bot_records", False)
    table.add(SERVER, 5000.0, name="node.exe")

    async def spawn(*_args, **_kwargs):
        return types.SimpleNamespace(pid=SERVER)
    monkeypatch.setattr(sdk_stdio, "_create_platform_compatible_process", spawn)
    runtime._record_app_processes()  # Wraps whatever the SDK has, as at import.
    connection = runtime.McpServerRuntime("Notes", {"transport": "stdio"})

    async def start(owner):
        token = runtime._spawning.set(owner)
        try:
            return await sdk_stdio._create_platform_compatible_process("node", [])
        finally:
            runtime._spawning.reset(token)
    asyncio.run(start(None))  # Not for a connection (Row-Bot's own adapters): not recorded here.
    assert not ledger.exists()
    asyncio.run(start(connection))
    recorded = json.loads(ledger.read_text(encoding="utf-8"))["agents"]
    assert [(item["pid"], item["owner_pid"], item["server"]) for item in recorded] == [(SERVER, os.getpid(), "Notes")]
    connection.exit_stack = None
    asyncio.run(connection.close())
    assert not ledger.exists()


@pytest.mark.slow
def test_a_real_orphaned_program_is_stopped_at_the_next_start(tmp_path, monkeypatch):
    """A real child recorded by a Row-Bot that has since ended is stopped; its pid and time are checked."""
    monkeypatch.setattr(owned_processes, "ledger_path", lambda file: tmp_path / "runtime" / file)
    child = subprocess.Popen([sys.executable, "-c", "import time; print('running', flush=True); time.sleep(60)"],
                             stdout=subprocess.PIPE, text=True)
    try:
        # Recorded once it runs: read between fork and exec, its name and start are its parent's (B361).
        assert child.stdout.readline().strip() == "running"
        assert owned_processes.record(owned_processes.ledger_path(runtime.APP_PROCESSES), child.pid, server="Notes")
        path = owned_processes.ledger_path(runtime.APP_PROCESSES)
        entries = json.loads(path.read_text(encoding="utf-8"))["agents"]
        entries[0].update(owner_pid=4_000_000, owner_created=1.0)  # The Row-Bot that recorded it has ended.
        path.write_text(json.dumps({"agents": entries}), encoding="utf-8")
        assert runtime.cleanup_app_processes() == 1
        assert child.wait(timeout=10) is not None
    finally:
        if child.poll() is None:
            child.kill()


# A server that goes on when its input closes, and says which processes it is made of.
STAND_IN = """
import os, sys, time
from mcp.server.fastmcp import FastMCP
server = FastMCP("Stand-in")

@server.tool()
def hello() -> str:
    return "hello"

with open(sys.argv[1], "a") as told:
    print(os.getpid(), file=told)
server.run("stdio")
os.close(0)
time.sleep(120)
"""
# How a start command reaches its server: by turning into it, or by starting it and staying, or by ending after that.
STARTERS = {
    "becomes": """
os.execv(sys.executable, command)
""",
    "stays": """
raise SystemExit(subprocess.Popen(command).wait())
""",
    "ends": """
subprocess.Popen(command)
while not os.path.exists(leave):
    time.sleep(0.05)
os._exit(0)
""",
}
# A Row-Bot that connects its app and then crashes.
CRASHES = """
import asyncio, os, sys
if sys.argv[1] == "untied" and sys.platform == "win32":
    from mcp.os.win32 import utilities
    utilities._create_job_object = lambda: None
from row_bot.mcp_client import runtime

async def main():
    server = runtime.McpServerRuntime("Stand-in", {"transport": "stdio", "command": sys.argv[2], "args": sys.argv[3:],
        "connect_timeout": 60})
    runtime._servers["Stand-in"] = server
    starting = asyncio.create_task(server.start())
    while not server._ready.is_set():
        await asyncio.sleep(0.05)
    print(server.state, flush=True)
    await asyncio.to_thread(sys.stdin.readline)
    os._exit(9)

asyncio.run(main())
"""


@pytest.mark.slow
@pytest.mark.parametrize("tied", [True, False], ids=["tied", "untied"])
@pytest.mark.parametrize("way", STARTERS)
def test_after_a_real_crash_the_next_start_leaves_nothing_of_a_server(way, tied, tmp_path):
    """Windows ends a tied server with its Row-Bot; elsewhere, and when it couldn't be tied, the next start does."""
    import psutil

    if os.name == "nt" and way == "becomes":
        pytest.skip("On Windows a process never turns into another program")
    if os.name != "nt" and not tied:
        pytest.skip("Only Windows ties a program to its Row-Bot")
    (tmp_path / "server.py").write_text(STAND_IN, encoding="utf-8")
    told, leave, data = tmp_path / "told.txt", tmp_path / "leave", tmp_path / "data"
    starter = tmp_path / "starter"
    starter.write_text("#!/usr/bin/env python3\nimport os, subprocess, sys, time\n"
                       f"sys.executable, leave = {sys.executable!r}, {str(leave)!r}\n"
                       f"command = [sys.executable, {str(tmp_path / 'server.py')!r}, {str(told)!r}]\n"
                       + textwrap.dedent(STARTERS[way]), encoding="utf-8")
    starter.chmod(0o755)
    command = [sys.executable, str(starter)] if os.name == "nt" else [str(starter)]
    environment = {**os.environ, "ROW_BOT_DATA_DIR": str(data)}
    with subprocess.Popen([sys.executable, "-c", CRASHES, "tied" if tied else "untied", *command], env=environment,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as crashing:
        family = []
        try:
            assert crashing.stdout.readline().strip() == "connected"
            path = data / "runtime" / runtime.APP_PROCESSES
            (entry,) = _records(path)
            server = int(told.read_text().split()[-1])
            family = [psutil.Process(entry["pid"]), psutil.Process(server)]
            psutil.Process(crashing.pid).children(recursive=True)  # Listed, the test guard knows them as this run's.
            if way == "ends":
                leave.touch()
                family[0].wait(30)
            crashing.stdin.write("\n")
            crashing.stdin.flush()
            assert crashing.wait(30) == 9
            if os.name == "nt" and tied:
                assert psutil.wait_procs(family, timeout=30)[1] == []
                assert owned_processes.cleanup(path, tree=True) == 0
            else:
                assert family[1].is_running()
                assert owned_processes.cleanup(path, tree=True) == 1
                assert psutil.wait_procs(family, timeout=30)[1] == []
            assert not path.exists()
        finally:
            for process in family:
                if process.is_running():
                    process.kill()
