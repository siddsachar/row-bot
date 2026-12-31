from __future__ import annotations

import os
import signal
import subprocess
import threading
import time

import psutil
import pytest

from row_bot.cancellation import CancellationScope, use_cancellation_scope
from row_bot.process_cancellation import run_cancellable_subprocess, signal_group


pytestmark = pytest.mark.platform


class _FakeProcess:
    pid = 1234

    def __init__(self) -> None:
        self.started = threading.Event()
        self.terminated = threading.Event()
        self.returncode = None

    def communicate(self, timeout=None):
        self.started.set()
        if not self.terminated.wait(timeout=2):
            raise AssertionError("fake process was not terminated")
        self.returncode = -15
        return "partial stdout", "partial stderr"

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.returncode = -15
        self.terminated.set()

    def wait(self, timeout=None):
        if not self.terminated.wait(timeout=timeout):
            import subprocess

            raise subprocess.TimeoutExpired(["fake"], timeout=timeout)
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9
        self.terminated.set()


class _ExitedDirectProcess:
    pid = 2345
    returncode = 0

    def __init__(self, stdout, stderr) -> None:
        stdout.write(b"direct stdout")
        stderr.write(b"direct stderr")
        self.communicate_calls: list[float | None] = []

    def communicate(self, timeout=None):
        self.communicate_calls.append(timeout)
        return None, None

    def poll(self):
        return self.returncode


class _ExitedAtTimeoutProcess:
    pid = 3456
    returncode = 0

    def __init__(self) -> None:
        self.communicate_calls: list[float | None] = []

    def communicate(self, timeout=None):
        self.communicate_calls.append(timeout)
        if timeout is None:
            raise AssertionError("subprocess cleanup must never communicate without a timeout")
        raise subprocess.TimeoutExpired(["fake"], timeout=timeout)

    def poll(self):
        return self.returncode


def test_run_cancellable_subprocess_terminates_process_when_scope_is_cancelled(monkeypatch) -> None:
    import row_bot.process_cancellation as process_cancellation

    fake = _FakeProcess()
    monkeypatch.setattr(process_cancellation.subprocess, "Popen", lambda *_args, **_kwargs: fake)
    # Off Windows the stop signals the process group by the fake's pid. That pid
    # can be a real process group on this computer, so the signal reaches only
    # the fake, as its group would.
    signalled: list[tuple[int, int]] = []

    def killpg(pgid: int, sig: int) -> None:
        signalled.append((pgid, sig))
        if pgid == fake.pid:
            (fake.kill if sig == getattr(signal, "SIGKILL", None) else fake.terminate)()

    monkeypatch.setattr(process_cancellation.os, "killpg", killpg, raising=False)
    scope = CancellationScope()
    result_holder = []

    def run() -> None:
        with use_cancellation_scope(scope):
            result_holder.append(
                run_cancellable_subprocess(["fake"], cwd=".", timeout=30)
            )

    worker = threading.Thread(target=run)
    worker.start()
    assert fake.started.wait(timeout=5)

    scope.cancel("test")
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert fake.terminated.is_set() is True
    assert signalled == ([] if os.name == "nt" else [(fake.pid, signal.SIGTERM)])
    assert result_holder[0].cancelled is True
    assert result_holder[0].returncode == 130
    assert result_holder[0].stdout == "partial stdout"
    assert result_holder[0].stderr == "partial stderr"


def test_run_cancellable_subprocess_does_not_wait_for_descendant_pipe_eof(
    monkeypatch,
) -> None:
    import row_bot.process_cancellation as process_cancellation

    captured = {}

    def fake_popen(*_args, **kwargs):
        captured.update(kwargs)
        return _ExitedDirectProcess(kwargs["stdout"], kwargs["stderr"])

    monkeypatch.setattr(process_cancellation.subprocess, "Popen", fake_popen)

    result = run_cancellable_subprocess(["fake"], cwd=".", timeout=30)

    assert captured["stdout"] is not subprocess.PIPE
    assert captured["stderr"] is not subprocess.PIPE
    assert result.returncode == 0
    assert result.stdout == "direct stdout"
    assert result.stderr == "direct stderr"


def test_run_cancellable_subprocess_timeout_has_no_unbounded_second_drain(
    monkeypatch,
) -> None:
    import row_bot.process_cancellation as process_cancellation

    fake = _ExitedAtTimeoutProcess()
    monkeypatch.setattr(
        process_cancellation.subprocess,
        "Popen",
        lambda *_args, **_kwargs: fake,
    )

    result = run_cancellable_subprocess(["fake"], cwd=".", timeout=7)

    assert result.timed_out is True
    assert result.returncode == 124
    assert fake.communicate_calls == [7]


posix = pytest.mark.skipif(os.name == "nt", reason="process groups; Windows has jobs")
# Ends at once and leaves a program running in its group, whose number it prints.
LEAVES_ONE = ["/bin/sh", "-c", "trap '' HUP; sleep 60 >/dev/null 2>&1 & echo $!"]


@pytest.fixture
def stranger():
    """Somebody else's program, leading a group of its own."""
    process = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
    yield process
    process.kill()
    process.wait()


@posix
def test_a_group_is_stopped_while_its_program_runs() -> None:
    process = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)

    signal_group(process, signal.SIGKILL)

    assert process.wait(timeout=10) == -signal.SIGKILL


@posix
def test_what_an_ended_program_left_running_in_its_group_is_stopped() -> None:
    process = subprocess.Popen(LEAVES_ONE, stdout=subprocess.PIPE, text=True, start_new_session=True)
    left = psutil.Process(int(process.communicate(timeout=10)[0]))
    assert process.returncode == 0 and left.is_running()

    signal_group(process, signal.SIGKILL)

    assert psutil.wait_procs([left], timeout=10)[1] == []


@posix
def test_a_number_given_to_another_program_since_is_left_alone(stranger) -> None:
    ended = subprocess.Popen(["/bin/sh", "-c", "exit 0"], start_new_session=True)
    ended.wait(timeout=10)
    ended.pid = stranger.pid  # as when the system gives the number out again

    with pytest.raises(ProcessLookupError):
        signal_group(ended, signal.SIGKILL)

    assert stranger.poll() is None


@posix
def test_a_group_that_is_gone_says_so() -> None:
    ended = subprocess.Popen(["/bin/sh", "-c", "exit 0"], start_new_session=True)
    ended.wait(timeout=10)

    with pytest.raises(ProcessLookupError):
        signal_group(ended, signal.SIGKILL)


def _started_in(terminal) -> psutil.Process:
    """The program whose number the terminal's own program printed."""
    deadline, text = time.monotonic() + 10, ""
    while "\n" not in text and time.monotonic() < deadline:
        text += terminal.read()
        time.sleep(0.02)
    return psutil.Process(int(text))


@posix
def test_closing_an_ended_command_terminal_stops_nothing(tmp_path, stranger) -> None:
    """A sign-in command can leave the person's browser running in its group; its number can be another program's."""
    from row_bot.terminal_pty import CommandPty

    terminal = CommandPty(LEAVES_ONE, env=dict(os.environ), cwd=str(tmp_path))
    left = _started_in(terminal)
    try:
        other = CommandPty(["/bin/sh", "-c", "exit 0"], env=dict(os.environ), cwd=str(tmp_path))
        terminal._process.wait(timeout=10)
        other._process.wait(timeout=10)
        other._process.pid = stranger.pid

        terminal.close()
        other.close()

        assert psutil.wait_procs([left], timeout=0.5)[1] == [left]
        assert stranger.poll() is None
    finally:
        left.kill()


@posix
def test_closing_a_command_terminal_stops_its_running_program_and_what_that_started(tmp_path) -> None:
    from row_bot.terminal_pty import CommandPty

    terminal = CommandPty([*LEAVES_ONE[:2], LEAVES_ONE[2] + "; wait"], env=dict(os.environ), cwd=str(tmp_path))
    child = _started_in(terminal)
    assert terminal.is_alive()

    terminal.close()

    assert terminal._process.returncode == -signal.SIGKILL
    assert psutil.wait_procs([child], timeout=10)[1] == []


@posix
def test_closing_an_ended_shell_stops_nothing_either(tmp_path, stranger) -> None:
    from row_bot.terminal_pty import PtySession

    shell, written = tmp_path / "shell", tmp_path / "left"
    shell.write_text(f"#!/bin/sh\n{LEAVES_ONE[2]} > '{written}'\n", encoding="utf-8")
    shell.chmod(0o755)
    session = PtySession(cwd=str(tmp_path), shell=str(shell))
    session._process.wait(timeout=10)
    left = psutil.Process(int(written.read_text(encoding="utf-8")))
    try:
        other = PtySession(cwd=str(tmp_path), shell="/usr/bin/true")
        other._process.wait(timeout=10)
        other._process.pid = stranger.pid

        session.kill()
        other.kill()

        assert psutil.wait_procs([left], timeout=0.5)[1] == [left]
        assert stranger.poll() is None
    finally:
        left.kill()
