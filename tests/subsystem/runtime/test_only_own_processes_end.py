"""The guard in ``tests/conftest.py`` against ending a process that this test run didn't start."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import textwrap
from contextlib import suppress

import psutil
import pytest

from tests.helpers import own_processes

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

STARTS_ANOTHER_AND_ENDS = """
    import os, subprocess, sys
    environment = {name: value for name, value in os.environ.items() if name != "ROW_BOT_TEST_RUN"}
    apart = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    other = subprocess.Popen([sys.executable, "-c", sys.argv[2], sys.argv[1]], env=environment, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **apart)
    print(other.pid)
"""
WAITS = """
import os, sys, time
until = time.monotonic() + 60
while time.monotonic() < until and not os.path.exists(sys.argv[1]):
    time.sleep(0.05)
"""


@pytest.fixture
def somebody_elses(tmp_path):
    """A harmless program that is no child of this run: what started it has ended. It leaves when told, or by itself."""
    leave = tmp_path / "leave"
    started = subprocess.run([sys.executable, "-c", textwrap.dedent(STARTS_ANOTHER_AND_ENDS), str(leave), WAITS],
                             capture_output=True, text=True, timeout=60, check=True)
    other = psutil.Process(int(started.stdout))
    # A virtual environment's python.exe runs the real one as its child.
    family = [other, *other.children(recursive=True)]
    yield other
    leave.touch()
    psutil.wait_procs(family, timeout=30)


@pytest.fixture
def refused():
    """The attempts this test makes on purpose; taken back so that they don't fail it."""
    before = len(own_processes.ATTEMPTS)
    yield lambda: own_processes.ATTEMPTS[before:]
    del own_processes.ATTEMPTS[before:]


def by_command(process: psutil.Process) -> None:
    command = ["taskkill", "/F", "/T", "/PID", str(process.pid)] if os.name == "nt" else ["kill", "-9", str(process.pid)]
    subprocess.run(command, capture_output=True, check=False)


WAYS = {"os.kill": lambda process: os.kill(process.pid, signal.SIGTERM), "terminate": lambda process: process.terminate(),
        "kill": lambda process: process.kill(), "a command": by_command}
if hasattr(os, "killpg"):
    WAYS["os.killpg"] = lambda process: os.killpg(process.pid, signal.SIGTERM)


def test_a_process_this_run_did_not_start_is_never_ended(somebody_elses, refused):
    for number, (way, end) in enumerate(WAYS.items(), start=1):
        with pytest.raises((PermissionError, psutil.AccessDenied)):
            end(somebody_elses)
        assert len(refused()) == number, way
    assert somebody_elses.is_running() and somebody_elses.status() != psutil.STATUS_ZOMBIE


# Harmless also where the guard doesn't work: no system gives these numbers out, and no program has this name.
@pytest.mark.parametrize("number", [own_processes.NO_PROCESS, own_processes.NO_PROCESS - 1])
def test_a_number_this_run_was_never_given_is_refused(number, refused):
    with pytest.raises(own_processes.NotThisRunsProcess):
        os.kill(number, signal.SIGTERM)
    with pytest.raises(own_processes.NotThisRunsProcess):
        subprocess.run(["taskkill", "/PID", str(number)], check=False)
    with pytest.raises(own_processes.NotThisRunsProcess):
        subprocess.run(["taskkill", "/IM", "row-bot-no-such-program.exe"], check=False)
    assert len(refused()) == 3


def test_a_refusal_the_code_swallows_still_fails_its_test(refused):
    with pytest.raises(pytest.fail.Exception, match="that this run didn't start: os.kill"):
        with own_processes.only_own_ended():
            try:
                os.kill(own_processes.NO_PROCESS, signal.SIGTERM)
            except OSError:
                pass


def test_what_a_test_started_can_be_ended_also_once_its_parent_has_gone(tmp_path, refused):
    leave = tmp_path / "leave"
    child = subprocess.Popen([sys.executable, "-c", WAITS, str(leave)])
    psutil.Process(child.pid).kill()
    child.wait(30)
    if os.name != "nt":
        with pytest.raises(ProcessLookupError):  # Gone: the system's own answer, not a refusal.
            os.kill(child.pid, signal.SIGTERM)

    keeps_the_mark = textwrap.dedent(STARTS_ANOTHER_AND_ENDS).replace('if name != "ROW_BOT_TEST_RUN"', "")
    started = subprocess.run([sys.executable, "-c", keeps_the_mark, str(leave), WAITS], capture_output=True, text=True,
                             timeout=60, check=True)
    left = psutil.Process(int(started.stdout))
    for process in [left, *left.children(recursive=True)]:
        with suppress(psutil.NoSuchProcess):  # On Windows python.exe of a venv ends with the real one.
            process.kill()
    psutil.wait_procs([left], timeout=30)
    assert not left.is_running() and refused() == []


def test_a_whole_family_can_be_ended_parent_first_with_an_environment_of_its_own(tmp_path, refused):
    starts_one_and_stays = """
import os, subprocess, sys
child = subprocess.Popen([sys.executable, "-c", sys.argv[2], sys.argv[1]], stdout=subprocess.DEVNULL)
print(child.pid, flush=True)
child.wait()
"""
    bare = {name: value for name, value in os.environ.items() if name != "ROW_BOT_TEST_RUN"}
    parent = subprocess.Popen([sys.executable, "-c", starts_one_and_stays, str(tmp_path / "leave"), WAITS], env=bare,
                              stdout=subprocess.PIPE, text=True)
    child = psutil.Process(int(parent.stdout.readline()))
    family = [psutil.Process(parent.pid), child, *child.children(recursive=True)]
    for process in family:
        with suppress(psutil.NoSuchProcess):
            process.kill()
    parent.wait(30)
    parent.stdout.close()
    assert psutil.wait_procs(family, timeout=30)[1] == [] and refused() == []


STARTS_ONE_AND_ENDS_WHEN_TOLD = """
import os, subprocess, sys
child = subprocess.Popen([sys.executable, "-c", sys.argv[2], sys.argv[1]], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print(child.pid, flush=True)
sys.stdin.readline()
os._exit(0)
"""


def by_its_own_end(parent: subprocess.Popen) -> None:
    psutil.Process(parent.pid).children(recursive=True)  # What it started is listed first, as stopping a program does.
    parent.stdin.write("\n")
    parent.stdin.flush()


def by_a_command(parent: subprocess.Popen) -> None:
    command = ["taskkill", "/F", "/PID", str(parent.pid)] if os.name == "nt" else ["kill", "-9", str(parent.pid)]
    subprocess.run(command, capture_output=True, check=True)


@pytest.mark.parametrize("end", [
    subprocess.Popen.terminate, subprocess.Popen.kill, lambda parent: parent.send_signal(signal.SIGTERM),
    lambda parent: os.kill(parent.pid, signal.SIGTERM), by_a_command, by_its_own_end,
], ids=["terminate", "kill", "send_signal", "os.kill", "a command", "by itself"])
def test_what_an_ended_program_left_running_can_be_ended(end, tmp_path, refused):
    """The left one has no parent any more, and an environment of its own: nothing on it says whose it is."""
    leave = tmp_path / "leave"
    bare = {name: value for name, value in os.environ.items() if name != "ROW_BOT_TEST_RUN"}
    with subprocess.Popen([sys.executable, "-c", STARTS_ONE_AND_ENDS_WHEN_TOLD, str(leave), WAITS], env=bare, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as parent:
        left = psutil.Process(int(parent.stdout.readline()))
        try:
            end(parent)
            parent.wait(30)
            assert left.is_running() and refused() == []
            left.kill()
            assert psutil.wait_procs([left], timeout=30)[1] == [] and refused() == []
        finally:
            leave.touch()


@pytest.mark.parametrize("born", [1.0, None], ids=["another time", "never read"])
def test_one_that_got_the_number_of_an_ended_child_is_not_this_runs(born, somebody_elses, refused, monkeypatch):
    monkeypatch.setitem(own_processes._started, somebody_elses.pid, born)
    with pytest.raises(psutil.AccessDenied):
        somebody_elses.kill()
    assert somebody_elses.is_running() and len(refused()) == 1


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no ended process in its parent's name")
def test_one_that_ended_and_waits_for_its_parent_is_nobody_to_protect(tmp_path, refused, monkeypatch):
    ended = subprocess.Popen([sys.executable, "-c", ""])
    process = psutil.Process(ended.pid)
    while process.status() != psutil.STATUS_ZOMBIE:
        pass
    monkeypatch.setattr(own_processes, "is_own", lambda _pid: False)
    process.kill()
    ended.wait(30)
    assert refused() == []
