"""An app's files are all read again before its program starts: as thorough as ever, a few at a time, apart from every
other app, and it ends when the person says so. No program runs here: what would start one records that it was asked."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
from pathlib import Path
import shutil
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from row_bot.integrations import facts
from row_bot.mcp_client import package_check, packages, runtime
from row_bot.mcp_client.auth import binding
from row_bot.plugins.devtools import compute_plugin_checksum

pytestmark = [pytest.mark.subsystem, pytest.mark.platform, pytest.mark.mcp_transport]

CHANGED = "mcp_package_integrity_changed"


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(package_check, "_readers", package_check._Readers())
    return tmp_path


def package(data: Path, number: int = 1, **options) -> tuple[dict, Path]:
    """A reviewed bundle, its digest taken by the code that has always taken it."""
    root = data / "mcp_packages" / f"{number:012x}"
    for name, content in {"main.py": b"run()", "Beta/a.txt": b"a", "alpha/B.txt": b"b", "alpha/c/empty.txt": b"",
                          "Zeta.txt": b"z", "alpha.txt": b"first", "node_modules/@scope/x/index.js": b"x" * 900}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(content)
    cfg = {"enabled": True, "transport": "stdio", "command": "python", "args": ["{bundle}/main.py"], "environment_mode": "minimal",
           "bundle": {"upload": "u", "sha256": "sha256:" + "0" * 64}, "source": {}, **options}
    cfg["managed_launch"] = {"id": root.name, "kind": "mcpb", "binding": binding("", cfg), "entry": sys.executable,
                             "args": cfg["args"], "digest": compute_plugin_checksum(root)}
    return cfg, root


def link(target: Path, where: Path) -> None:
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target), str(where))
    else:
        where.symlink_to(target, target_is_directory=True)


# --- As thorough as before ----------------------------------------------------

def test_an_app_added_before_still_starts_whatever_its_files_are(data):
    cfg, root = package(data)
    (root / "large.bin").write_bytes(os.urandom(package_check._SMALL + 5))
    (root / "exact.bin").write_bytes(b"e" * package_check._SMALL)
    cfg["managed_launch"]["digest"] = compute_plugin_checksum(root)
    seen = []
    packages.check_launch(cfg, progress=lambda done, total: seen.append((done, total)))
    assert seen == [(number, 9) for number in range(1, 10)]


def test_a_python_app_added_before_still_starts_with_the_links_its_environment_has(data):
    root = data / "mcp_packages" / ("a" * 12)
    entry = packages._pypi_entry("notes")
    (root / "elsewhere").mkdir(parents=True)
    (root / "elsewhere/python").write_bytes(b"python")
    for name in (entry, "site/Lib/notes.py", "site/Lib/Sub/x.py"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(name.encode())
    link(root / "elsewhere", root / "site/lib64")
    if sys.platform != "win32":
        (root / "site/bin/python").symlink_to(root / "elsewhere/python")
    before = hashlib.sha256()
    for path in sorted((root / "site").rglob("*")):
        if path.is_file():
            before.update(path.relative_to(root / "site").as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    cfg = {"transport": "stdio", "command": "uvx", "args": ["notes==1.0.0"], "environment_mode": "minimal"}
    cfg["managed_launch"] = {"id": root.name, "kind": "pypi", "binding": binding("", cfg), "entry": entry, "args": [],
                             "digest": "sha256:" + before.hexdigest()}
    packages.check_launch(cfg)
    (root / "site/Lib/notes.py").write_bytes(b"site/Lib/nodes.py")
    with pytest.raises(ValueError, match=CHANGED):
        packages.check_launch(cfg)


def same_size_and_date(root):
    path = root / "main.py"
    before = path.stat()
    path.write_bytes(b"RUN()")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))


def linked(root):
    (root / "elsewhere").mkdir()
    link(root / "elsewhere", root / "alpha/link")


@pytest.mark.parametrize("change, refusal", [
    (same_size_and_date, CHANGED),
    (lambda root: (root / "alpha/new.txt").write_bytes(b""), CHANGED),
    (lambda root: (root / "alpha/c/empty.txt").unlink(), CHANGED),
    (lambda root: (root / "Zeta.txt").rename(root / "zeta.txt"), CHANGED),
    (linked, "package_link_not_allowed"),
])
def test_a_changed_folder_never_starts(data, change, refusal):
    cfg, root = package(data)
    change(root)
    with pytest.raises(ValueError, match=refusal):
        packages.check_launch(cfg)


@pytest.mark.skipif(sys.platform != "linux", reason="Only here can two names differ by case alone")
def test_two_names_that_differ_by_case_alone_are_refused(data):
    cfg, root = package(data)
    (root / "MAIN.py").write_bytes(b"run()")
    with pytest.raises(ValueError, match="package_path_collision"):
        packages.check_launch(cfg)


# --- What happens while it reads ----------------------------------------------

def at_the_last_file(cfg, change):
    packages.check_launch(cfg, progress=lambda done, total: change() if done == total else None)


@pytest.mark.parametrize("change", [
    lambda root: (root / "Beta/a.txt").write_bytes(b"other"),  # Its own turn is long past.
    lambda root: (root / "Beta/a.txt").unlink(),
    lambda root: (root / "Beta/planted.js").write_bytes(b"x"),
], ids=["written", "gone", "added"])
def test_a_file_changed_after_its_turn_refuses_the_start(data, change):
    cfg, root = package(data)
    with pytest.raises(ValueError, match=CHANGED):
        at_the_last_file(cfg, lambda: change(root))


def opening(monkeypatch, name, before):
    """Every file the check opens, with BEFORE run just before it opens the one called NAME."""
    opened = []

    def hooked(path, mode):
        opened.append(Path(path).name)
        if Path(path).name == name:
            before(Path(path))
        return open(path, mode)
    monkeypatch.setattr(package_check, "open", hooked, raising=False)
    return opened


def test_a_file_that_vanishes_before_its_turn_refuses_the_start(data, monkeypatch):
    cfg, _root = package(data)
    opening(monkeypatch, "Zeta.txt", lambda path: path.unlink())
    with pytest.raises(ValueError, match=CHANGED):
        packages.check_launch(cfg)


@pytest.mark.parametrize("size", [900, package_check._SMALL + 5], ids=["small", "large"])
def test_a_file_that_grows_while_it_is_read_refuses_the_start(data, monkeypatch, size):
    cfg, root = package(data)
    (root / "grows.bin").write_bytes(b"g" * size)
    cfg["managed_launch"]["digest"] = compute_plugin_checksum(root)
    fstat = os.fstat

    def grown(number):
        found = fstat(number)
        if found.st_size == size:
            with open(root / "grows.bin", "ab") as more:
                more.write(b"!")
        return found
    monkeypatch.setattr(package_check.os, "fstat", grown)
    with pytest.raises(ValueError, match=CHANGED):
        packages.check_launch(cfg)


@pytest.mark.parametrize("error", [PermissionError("locked"), OSError(5, "I/O error"), TimeoutError("slow disk"), MemoryError(),
                                   SystemExit()], ids=lambda error: type(error).__name__)
def test_a_file_that_cannot_be_read_refuses_the_start(data, monkeypatch, error):
    cfg, _root = package(data)

    def fail(_path):
        raise error
    opening(monkeypatch, "Zeta.txt", fail)
    with pytest.raises(ValueError, match="mcp_package_unreadable"):
        packages.check_launch(cfg)


def test_readers_that_die_refuse_the_start(data, monkeypatch):
    cfg, _root = package(data)
    monkeypatch.setattr(package_check._Readers, "_work", lambda self: None)
    with pytest.raises(ValueError, match="mcp_package_unreadable"):
        packages.check_launch(cfg)

    def refuse(_thread):
        raise RuntimeError("can't start new thread")
    monkeypatch.setattr(package_check, "_readers", package_check._Readers())
    monkeypatch.setattr(package_check.threading.Thread, "start", refuse)
    with pytest.raises(ValueError, match="mcp_package_unreadable"):
        packages.check_launch(cfg)


def test_each_file_is_read_once_and_only_a_few_at_a_time_for_every_app_together(data, monkeypatch):
    apps = [package(data, number)[0] for number in (1, 2, 3)]
    read, lock, now, most, opened = package_check._read, threading.Lock(), [0], [0], []

    def counted(path):
        with lock:
            opened.append(path)
            now[0] += 1
            most[0] = max(most[0], now[0])
        try:
            time.sleep(0.005)
            return read(path)
        finally:
            with lock:
                now[0] -= 1
    monkeypatch.setattr(package_check, "_read", counted)
    checks = [package_check.apart(lambda cfg=cfg: packages.check_launch(cfg)) for cfg in apps]
    for check in checks:
        check.result(30)
    assert len(opened) == len(set(opened)) == 21 and 2 <= most[0] <= package_check.READERS


# --- Starting an app ----------------------------------------------------------

class Starts:
    """What stands in for the MCP SDK: which programs were asked for, and a server that answers (or never does)."""

    def __init__(self) -> None:
        self.events, self.silent = [], set()

    @contextlib.asynccontextmanager
    async def stdio_client(self, params, errlog=None):
        self.events.append(("start", Path(params.args[-1]).parent.name))
        yield params, params

    def session(self, read, _write):
        name = Path(read.args[-1]).parent.name

        class Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return None

            async def initialize(_self):
                if name in self.silent:
                    await asyncio.Event().wait()
                return SimpleNamespace(serverInfo=SimpleNamespace(title="Notes", name="notes"))

            async def list_tools(self, *_, **__):
                return SimpleNamespace(tools=[], nextCursor=None)

            async def call_tool(self, *_):
                return SimpleNamespace(content=[SimpleNamespace(type="text", text="4")], isError=False)
        return Session()

    @property
    def started(self):
        return [name for kind, name in self.events if kind == "start"]


@pytest.fixture
def starts(data, monkeypatch):
    fake = Starts()
    monkeypatch.setattr(runtime, "stdio_client", fake.stdio_client)
    monkeypatch.setattr(runtime, "ClientSession", fake.session)
    monkeypatch.setattr(runtime, "sdk_available", lambda: True)
    monkeypatch.setattr(runtime.mcp_config, "clear_agent_cache_if_loaded", lambda: None)
    yield fake
    runtime.shutdown()
    with runtime._runtime_lock:
        for name in [name for name in runtime._statuses if name.startswith("app-")]:
            del runtime._statuses[name]


class Slow:
    """A disk that reads nothing in the folders of ROOTS until it may."""

    def __init__(self, monkeypatch, *roots: Path, gives_up=lambda: False) -> None:
        self.reading, self.go = threading.Event(), threading.Event()
        read = package_check._read

        def slowly(path):
            if any(path.is_relative_to(root) for root in roots):
                self.reading.set()
                while not self.go.wait(0.01) and not gives_up():
                    pass
            return read(path)
        monkeypatch.setattr(package_check, "_read", slowly)


def start(name: str, cfg: dict, validate=lambda: None):
    return runtime.launch_server_owned(name, cfg, before_start=lambda _id: None, validate=validate)


def shown(name: str) -> dict:
    return runtime.get_passive_server_statuses((name,))[name]


def words(name: str) -> list[str]:
    setup = {"auth_mode": "none", "credential_configured": False, "requirements": [], "package_required": False,
             "catalog_accepted": True}
    return [found["message"] for found in facts.mcp_blockers(setup, shown(name), enabled=True)]


def test_only_the_right_to_start_is_looked_at_between_the_check_and_the_start(data, monkeypatch, starts):
    cfg, root = package(data)
    read = package_check._read
    monkeypatch.setattr(package_check, "_read", lambda path: (starts.events.append(("read", path.name)), read(path))[1])
    for owner, name in ((packages, "launch_command"), (packages, "launch_environment"), (runtime, "check_start"),
                        (runtime, "_own_folder"), (runtime, "_StderrTail")):
        real = getattr(owner, name)
        monkeypatch.setattr(owner, name, lambda *a, real=real, name=name, **k: (starts.events.append(("prepare", name)), real(*a, **k))[1])
    opened = start("app-one", cfg, validate=lambda: starts.events.append(("right", "")))
    assert opened._ready.wait(20) and opened._connected_admitted
    kinds = [kind for kind, _ in starts.events]
    last, begun = len(kinds) - 1 - kinds[::-1].index("read"), kinds.index("start")
    assert kinds.count("read") == 7 and "prepare" in kinds[:last]
    assert set(kinds[last + 1:begun]) == {"right"}


def test_a_check_held_up_on_the_way_back_is_done_again(data, monkeypatch, starts):
    cfg, _root = package(data)
    check, checks = packages.check_launch, []

    def then_the_loop_is_busy(*args, **kwargs):
        check(*args, **kwargs)
        checks.append(len(starts.started))
        if len(checks) == 1:
            runtime._loop.call_soon_threadsafe(time.sleep, 0.8)
    monkeypatch.setattr(packages, "check_launch", then_the_loop_is_busy)
    assert start("app-one", cfg)._ready.wait(20)
    assert checks == [0, 0] and starts.started == ["000000000001"]


def test_a_check_longer_than_the_connection_limit_still_connects(data, monkeypatch, starts):
    cfg, root = package(data, connect_timeout=0.4)
    disk = Slow(monkeypatch, root)
    opened = start("app-one", cfg)
    assert disk.reading.wait(20)
    assert not opened._ready.wait(0.8) and not starts.started
    assert words("app-one") == ["Checking its files before it starts"]
    disk.go.set()
    assert opened._ready.wait(20) and opened._connected_admitted


def test_a_program_that_never_answers_still_fails_at_the_limit_and_says_so(data, starts):
    cfg, root = package(data, connect_timeout=0.4)
    starts.silent.add(root.name)
    opened = start("app-one", cfg)
    assert opened._ready.wait(20) and starts.started
    assert shown("app-one")["status"] == "failed" and words("app-one") == ["It didn't answer in time. Try again."]


def test_another_app_connects_and_answers_while_one_is_checked(data, monkeypatch, starts):
    slow, root = package(data, 1)
    quick, _ = package(data, 2)
    disk = Slow(monkeypatch, root)
    # Readers to spare beside the slow app's, which are held until its disk answers.
    monkeypatch.setattr(package_check, "READERS", 16)
    first = start("app-slow", slow)
    assert disk.reading.wait(20)
    second = start("app-quick", quick)
    assert second._ready.wait(20) and second._connected_admitted and starts.started == ["000000000002"]
    assert "4" in runtime._schedule(second.call_tool("count", {})).result(20)
    disk.go.set()
    assert first._ready.wait(20) and first._connected_admitted


def test_row_bots_own_start_never_waits_for_the_checks(data, monkeypatch, starts):
    apps = {f"app-{number}": package(data, number) for number in range(1, 6)}
    disk = Slow(monkeypatch, *(root for _, root in apps.values()))
    monkeypatch.setattr(runtime, "_get_effective_config",
                        lambda: {"enabled": True, "servers": {name: cfg for name, (cfg, _) in apps.items()}})
    began = time.monotonic()
    runtime.discover_enabled_servers()
    assert time.monotonic() - began < 2 and disk.reading.wait(20) and not starts.started
    opened = [runtime._servers[name] for name in apps]
    disk.go.set()
    assert all(one._ready.wait(20) and one._connected_admitted for one in opened)
    assert sorted(starts.started) == [f"{number:012x}" for number in range(1, 6)]


def test_stopping_during_the_check_starts_nothing_and_leaves_a_folder_that_can_be_deleted(data, monkeypatch, starts):
    cfg, root = package(data)
    opened = None
    disk = Slow(monkeypatch, root, gives_up=lambda: opened is not None and opened._stop_requested.is_set())
    opened = start("app-one", cfg)
    assert disk.reading.wait(20)
    began = time.monotonic()
    assert runtime.stop_start_owned("app-one", opened.runtime_id)
    assert time.monotonic() - began < 3 and not starts.started
    packages.forget(root.name, [])
    assert not root.exists()
    assert words("app-one") == ["You stopped it before it started."]
    # Reading Row-Bot's apps again, as every chat does, doesn't start it behind the person's back.
    monkeypatch.setattr(runtime, "_get_effective_config", lambda: {"enabled": True, "servers": {"app-one": cfg}})
    runtime.discover_enabled_servers()
    assert "app-one" not in runtime._servers


def test_an_app_that_connected_meanwhile_is_not_stopped_with_its_start(data, starts):
    cfg, _root = package(data)
    opened = start("app-one", cfg)
    assert opened._ready.wait(20)
    assert runtime.stop_start_owned("app-one", opened.runtime_id) is False and shown("app-one")["status"] == "connected"


def test_quitting_ends_every_check_even_when_the_disk_never_answers(data, monkeypatch, starts):
    apps = [package(data, number) for number in range(1, 6)]
    disk = Slow(monkeypatch, *(root for _, root in apps))
    for number, (cfg, _root) in enumerate(apps):
        start(f"app-{number}", cfg)
    assert disk.reading.wait(20)
    began = time.monotonic()
    runtime.shutdown()
    took = time.monotonic() - began
    disk.go.set()
    assert took < 4 and not starts.started and not runtime._servers


def test_a_check_that_takes_too_long_stops_and_says_so(data, monkeypatch, starts):
    cfg, root = package(data)
    disk = Slow(monkeypatch, root)
    monkeypatch.setattr(package_check, "LIMIT", 0.3)
    opened = start("app-one", cfg)
    assert opened._ready.wait(20) and not starts.started
    disk.go.set()
    (said,) = words("app-one")
    assert "took more than 10 minutes" in said and "try again" in said


@pytest.mark.parametrize("change", [lambda root: (root / "main.py").write_bytes(b"other"), lambda root: shutil.rmtree(root)],
                         ids=["changed", "deleted"])
def test_an_app_whose_files_changed_or_are_gone_is_refused_in_words(data, starts, change):
    cfg, root = package(data)
    change(root)
    opened = start("app-one", cfg)
    assert opened._ready.wait(20) and not starts.started
    assert words("app-one") == [facts.START_PROBLEMS["files_changed"]]


def test_the_right_to_start_lost_during_the_check_starts_nothing(data, monkeypatch, starts):
    cfg, root = package(data)
    disk, withdrawn = Slow(monkeypatch, root), []

    def validate():
        if withdrawn:
            raise RuntimeError("mcp_runtime_disabled")
    opened = start("app-one", cfg, validate=validate)
    assert disk.reading.wait(20)
    withdrawn.append(True)
    disk.go.set()
    assert opened._ready.wait(20) and not starts.started and not opened._connected_admitted
