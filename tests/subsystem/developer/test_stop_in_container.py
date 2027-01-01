"""Stop ends a command that runs in the code folder's container: that command and what it started, nothing else.

The runtime runs against a fake Docker whose commands go on until something in the container ends them. What ends
them there is a small script; on Linux it runs here against real processes.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from row_bot.cancellation import CancellationScope, use_cancellation_scope

pytestmark = pytest.mark.subsystem

GOES_ON = 20  # Seconds a command of the fake runs by itself: far beyond what a Stop may take.


class Container:
    """A running container as Docker's CLI shows it. ``docker exec`` lasts as long as its command does."""

    def __init__(self) -> None:
        self.folder = None
        self.running: dict[str, threading.Event] = {}
        self.started = threading.Semaphore(0)
        self.calls: list[list[str]] = []
        self.slow_start = 0.0

    def __call__(self, argv, **_kwargs):
        args = list(argv[1:])
        self.calls.append(args)
        done = SimpleNamespace(returncode=0, stdout="", stderr="")
        if args[0] == "inspect":
            return SimpleNamespace(returncode=0 if self.folder else 1, stderr="",
                                   stdout="none\n" if "{{.HostConfig.NetworkMode}}" in args else "true\n")
        if args[0] == "run":
            self.folder = args[args.index("-v") + 1].split(":/workspace", 1)[0]
        if args[0] != "exec":
            return done
        for mark, ended in list(self.running.items()):
            if any(mark in str(arg) for arg in args):  # Something in the container that names this command: what ends it.
                ended.set()
                done.stdout = "7\n"
                return done
        if args[-1] not in {"build", "serve", "true"}:
            return done  # It names a command that isn't there (yet).
        marks = [value.split("=", 1)[1] for flag, value in zip(args, args[1:], strict=False)
                 if flag == "-e" and value.startswith("ROW_BOT_RUN=")]
        self.started.release()
        time.sleep(self.slow_start)
        if args[-1] == "true":
            return done
        mark = marks[0] if marks else f"unmarked-{len(self.calls)}"
        self.running[mark] = threading.Event()
        with open(os.path.join(self.folder, f"{args[-1]}.txt"), "w", encoding="utf-8") as file:
            file.write("half done\n")
        ended = self.running[mark].wait(GOES_ON)
        del self.running[mark]
        return SimpleNamespace(returncode=143 if ended else 0, stdout="building\n", stderr="")


@pytest.fixture
def folder(tmp_path, monkeypatch, reload_for_data_dir):
    _executables, _storage, runtime = reload_for_data_dir(
        tmp_path / "data", "row_bot.developer.executables", "row_bot.developer.storage",
        "row_bot.developer.sandbox_runtime")
    project = tmp_path / "project"
    project.mkdir()
    (project / "app.py").write_text("print('hi')\n", encoding="utf-8")
    docker = Container()
    monkeypatch.setattr(runtime.subprocess, "run", docker)
    monkeypatch.setattr(runtime, "detect_container_runtime",
                        lambda: runtime.SandboxProbe(True, binary="docker", version="Docker test"))
    workspace = runtime.DeveloperWorkspace(id="ws-stop", name="Stop", path=str(project), execution_mode="docker",
                                           sandbox_network="off", sandbox_image="local/dev:latest")
    runtime.ensure_docker_sandbox(workspace)

    def start(command: str) -> SimpleNamespace:
        run = SimpleNamespace(scope=CancellationScope(), outcome=None)

        def work() -> None:
            with use_cancellation_scope(run.scope):
                run.outcome = runtime.run_docker_sandbox_command(workspace, command, thread_id="chat")

        run.thread = threading.Thread(target=work, daemon=True)
        run.thread.start()
        assert docker.started.acquire(timeout=10)
        return run

    yield SimpleNamespace(runtime=runtime, docker=docker, workspace=workspace, project=project, start=start)
    for ended in list(docker.running.values()):
        ended.set()


def _until(ready) -> None:
    deadline = time.monotonic() + 10
    while not ready() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ready()


def test_stop_ends_the_command_in_the_container_and_keeps_what_it_changed(folder):
    other = folder.start("serve")
    run = folder.start("build")
    _until(lambda: len(folder.docker.running) == 2)

    began = time.monotonic()
    run.scope.cancel()
    assert time.monotonic() - began < 1  # Stop itself doesn't wait for Docker.
    run.thread.join(8)
    assert not run.thread.is_alive()

    assert run.outcome.returncode == 130
    assert "stopped by user" in run.outcome.stderr
    assert "build.txt" in run.outcome.changed_files
    (waiting,) = folder.runtime.list_pending_changes(workspace_id=folder.workspace.id, thread_id="chat")
    assert waiting.id == run.outcome.pending_change_id and waiting.command == "build"
    assert not (folder.project / "build.txt").exists()
    # The container and the other command in it go on.
    assert other.thread.is_alive() and len(folder.docker.running) == 1
    assert not [call for call in folder.docker.calls if call[0] in {"rm", "stop", "kill", "restart"}]


def test_a_stop_before_the_command_has_begun_in_the_container_still_ends_it(folder):
    folder.docker.slow_start = 1
    run = folder.start("build")
    run.scope.cancel()
    run.thread.join(8)
    assert not run.thread.is_alive() and run.outcome.returncode == 130


def test_a_stop_before_the_command_was_sent_runs_nothing(folder):
    scope = CancellationScope()
    scope.cancel()
    with use_cancellation_scope(scope):
        outcome = folder.runtime.run_docker_sandbox_command(folder.workspace, "build", thread_id="chat")
    assert outcome.returncode == 130 and not outcome.pending_change_id
    assert not [call for call in folder.docker.calls if call[0] == "exec"]


def test_a_command_that_ends_by_itself_says_how_it_ended(folder):
    run = folder.start("true")
    run.thread.join(8)
    assert run.outcome.returncode == 0 and run.outcome.stderr == ""


@pytest.mark.slow
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Reads Linux's /proc, as it does in the container")
def test_the_script_ends_a_commands_whole_tree_and_no_other(tmp_path):
    from row_bot.developer.sandbox_runtime import RUN_MARK, _stop_args

    # A child in its own session that ignores the polite signal, and one started without the command's environment.
    # None of them ends by itself while the test looks, so whatever is gone was ended by the script.
    tree = "setsid sh -c 'trap \"\" TERM; sleep 62; :' & env -i sleep 61 & echo ready; wait"
    runs = [subprocess.Popen(["/bin/sh", "-c", tree], env={**os.environ, RUN_MARK: mark}, stdout=subprocess.PIPE, text=True)
            for mark in ("mine", "other")]
    import psutil

    try:
        families = []
        for run in runs:
            assert run.stdout.readline() == "ready\n"
            process = psutil.Process(run.pid)
            _until(lambda process=process: len(process.children(recursive=True)) >= 3)
            families.append([process, *process.children(recursive=True)])
        script = _stop_args("docker", "box", "mine")[3:]
        ended = subprocess.run(script, capture_output=True, text=True, timeout=20, check=False)
        assert int(ended.stdout) >= 4
        _until(lambda: runs[0].poll() is not None)
        _gone, alive = psutil.wait_procs(families[0], timeout=5)
        assert not [item for item in alive if item.status() != psutil.STATUS_ZOMBIE]
        # A process that was forced may take a moment to go. Row-Bot repeats the script until nothing is left.
        _until(lambda: subprocess.run(script, capture_output=True, text=True, timeout=20, check=False).stdout.strip() == "0")
        assert all(item.is_running() for item in families[1])
    finally:
        for run in runs:
            for item in [*psutil.Process(run.pid).children(recursive=True)] if run.poll() is None else []:
                item.kill()
            run.kill()
            run.wait()
