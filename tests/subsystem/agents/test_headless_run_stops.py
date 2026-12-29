"""A headless run told to stop from outside (SIGTERM, Ctrl+C, Ctrl+Break) ends at once and leaves whole files.

The signals are real ones: sent to this process where the system has that, raised in it on Windows. The run under
test handles them in the main thread, where pytest runs these tests. Nothing here waits for the endpoint or the tool
it holds back: they are only let go after the run has returned.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator

import pytest
from langchain_core.tools import tool

from row_bot.cancellation import current_cancellation_scope
from row_bot.headless import run as run_module
from row_bot.headless import stopping
from row_bot.headless.cli import APPROVALS, EXIT_BUDGET, EXIT_DONE, EXIT_ERROR, RunOptions
from tests.helpers.atif_schema import problems
from tests.helpers.fake_chat_endpoint import MODEL, fake_chat_endpoint, text
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

SIGNALS = {name: getattr(signal, name) for name in ("SIGTERM", "SIGINT", "SIGBREAK") if hasattr(signal, name)}
SAID = {"SIGTERM": "SIGTERM", "SIGINT": "Ctrl+C", "SIGBREAK": "Ctrl+Break"}
FILES = ["answer.md", "summary.json", "trajectory.json"]


@pytest.fixture
def let_go(monkeypatch) -> Iterator[threading.Event]:
    """What the endpoint or the tool of a test waits for: set when the test is over. The run it held then ends before
    another test starts: while it goes on, this process counts as one with nobody to ask."""
    event = threading.Event()
    yield event
    event.set()
    for thread in threading.enumerate():
        if thread.name.startswith("row-bot-run"):
            thread.join(30)
            assert not thread.is_alive(), thread.name


def _send(name: str = "SIGTERM") -> None:
    number = SIGNALS[name]
    if signal.getsignal(number) in (signal.SIG_DFL, signal.default_int_handler):
        raise AssertionError(f"{name} isn't caught: sending it would end the test process")
    if sys.platform == "win32":
        signal.raise_signal(number)
    else:
        os.kill(os.getpid(), number)


def _run(monkeypatch, tmp_path, model, tools=(), **options):
    turns = AgentTurns(monkeypatch, model, list(tools), approval_mode=APPROVALS["ask"])
    monkeypatch.setattr(run_module, "_setup", lambda _options, _data_dir: turns.model_ref)
    monkeypatch.setattr(run_module, "_new_conversation", lambda _model_ref, _options: turns.thread_id)
    before = {number: signal.getsignal(number) for number in SIGNALS.values()}
    result = run_module.run(RunOptions(task="Build it", workspace=tmp_path, model="test-model", approval="ask",
                                       output_dir=tmp_path / "out", **options),
                            data_dir=tmp_path / "data", throwaway=False)
    assert {number: signal.getsignal(number) for number in before} == before, "the process's own handlers are back"
    return result


def _whole_files(tmp_path) -> dict:
    """The run's three files, whole, with nothing half-written beside them; the summary."""
    out = tmp_path / "out"
    assert sorted(path.name for path in out.iterdir()) == sorted([*FILES, "row-bot.log"])
    trajectory = json.loads((out / "trajectory.json").read_text(encoding="utf-8"))
    assert problems(trajectory) == []
    assert [step["message"] for step in trajectory["steps"] if step["source"] == "user"][0] == "Build it"
    return json.loads((out / "summary.json").read_text(encoding="utf-8"))


def _never_ending(let_go: threading.Event, started: Callable[[], None]):
    @tool
    def build() -> str:
        """Run a build that ends for nobody."""
        started()
        let_go.wait(120)
        return "built"

    return build


@pytest.mark.parametrize("name", list(SIGNALS))
def test_a_signal_ends_a_request_the_model_has_not_answered(monkeypatch, tmp_path, let_go, name):
    """The run waited for the answer first, however late: a benchmark's runner killed it before it wrote anything."""
    from row_bot.providers.transports.openai_compatible import ChatOpenAICompatible

    def never(_body):
        _send(name)
        let_go.wait(120)
        return text("too late")

    with fake_chat_endpoint([text("unused")]) as fake:
        fake.reply_to = never
        model = ChatOpenAICompatible(model_name=MODEL, base_url=fake.url, endpoint={
            "provider_id": "custom_openai_run", "transport": "openai_chat"})
        result = _run(monkeypatch, tmp_path, model)
        assert not let_go.is_set() and len(fake.requests) == 1

    reason = f"the run was stopped from outside ({SAID[name]}) before it finished"
    assert (result.status, result.exit_code, result.reason) == ("budget", EXIT_BUDGET, reason)
    assert not result.left_busy, "the request itself ended"
    summary = _whole_files(tmp_path)
    assert (summary["status"], summary["exit_code"], summary["reason"]) == ("budget", EXIT_BUDGET, reason)
    assert f"stopped by {SAID[name]}" in (tmp_path / "out" / "row-bot.log").read_text(encoding="utf-8")


def test_a_tool_that_never_ends_holds_a_stopped_run_for_a_moment_only(monkeypatch, tmp_path, let_go):
    monkeypatch.setattr(stopping, "STOP_SECONDS", 0.3)
    model = ScriptedModel(responses=[asks(call("build", "b1")), says("unused")], seen=[])

    result = _run(monkeypatch, tmp_path, model, [_never_ending(let_go, _send)])

    assert not let_go.is_set()
    assert (result.status, result.left_busy) == ("budget", True)
    assert _whole_files(tmp_path)["status"] == "budget"


def test_a_second_signal_ends_the_wait_for_what_doesnt_stop(monkeypatch, tmp_path, let_go):
    monkeypatch.setattr(stopping, "STOP_SECONDS", 600)
    model = ScriptedModel(responses=[asks(call("build", "b1")), says("unused")], seen=[])

    def twice() -> None:
        _send()
        assert current_cancellation_scope().stop_event.wait(20), "the first one cancels the run"
        _send("SIGINT")

    result = _run(monkeypatch, tmp_path, model, [_never_ending(let_go, twice)])

    assert not let_go.is_set()
    assert result.reason == "the run was stopped from outside (SIGTERM) before it finished"
    assert _whole_files(tmp_path)["reason"] == result.reason


def test_a_signal_while_the_run_waits_for_something_stops_it(monkeypatch, tmp_path):
    from row_bot import waits

    awaited = [{"id": "w1", "label": "the build", "kind": "job"}]
    monkeypatch.setattr(run_module, "_awaited", lambda _thread_id: awaited)
    monkeypatch.setattr(waits, "next_turn", lambda _thread_id: _send())
    monkeypatch.setattr(run_module, "WAIT_POLL_SECONDS", 120)

    result = _run(monkeypatch, tmp_path, ScriptedModel(responses=[says("I'll wait for the build.")], seen=[]))

    assert result.reason == "the run was stopped from outside (SIGTERM) before it finished"
    assert _whole_files(tmp_path)["answer"] == "I'll wait for the build."


@pytest.mark.parametrize("name", list(SIGNALS))
def test_no_signal_cuts_the_files_short_nor_changes_a_finished_run(monkeypatch, tmp_path, name):
    write = run_module._write

    def interrupted(path, words) -> None:
        for _ in range(3):
            _send(name)
        write(path, words)
        _send(name)

    monkeypatch.setattr(run_module, "_write", interrupted)
    result = _run(monkeypatch, tmp_path, ScriptedModel(responses=[says("Built.")], seen=[]))

    assert (result.status, result.exit_code, result.answer) == ("done", EXIT_DONE, "Built.")
    assert _whole_files(tmp_path)["status"] == "done"


def test_a_disk_that_hangs_doesnt_hold_the_run_for_good(monkeypatch, tmp_path, let_go, capsys):
    write = run_module._write

    def hangs(path, words) -> None:
        if path.name == "answer.md":
            let_go.wait(120)
        write(path, words)

    monkeypatch.setattr(run_module, "_write", hangs)
    monkeypatch.setattr(stopping, "WRITE_SECONDS", 1)
    result = _run(monkeypatch, tmp_path, ScriptedModel(responses=[says("Built.")], seen=[]))

    assert not let_go.is_set()
    assert (result.status, result.exit_code, result.left_busy) == ("error", EXIT_ERROR, True)
    assert "row-bot run: the output files weren't written in 1 seconds" in capsys.readouterr().err


def test_a_file_that_cant_be_written_whole_leaves_the_old_one(monkeypatch, tmp_path):
    def full(_source, _target) -> None:
        raise OSError(28, "No space left on device")

    path = tmp_path / "summary.json"
    run_module._write(path, "old\n")
    monkeypatch.setattr(run_module.file_replace, "replace", full)

    with pytest.raises(OSError, match="No space"):
        run_module._write(path, "new\n")

    assert [(item.name, item.read_bytes()) for item in tmp_path.iterdir()] == [("summary.json", b"old\n")]


@pytest.mark.slow
def test_the_process_ends_with_its_code_although_a_thread_of_the_run_is_stuck(tmp_path):
    """Python's own exit waits for such a thread, which is how LangGraph runs a tool."""
    script = tmp_path / "stuck.py"
    script.write_text(
        "import atexit, sys, threading\n"
        "from row_bot.headless.stopping import leave_now\n"
        "threading.Thread(target=threading.Event().wait).start()\n"
        "atexit.register(lambda: print('cleaned up'))\n"
        "print('the answer')\n"
        "leave_now(4)\n", encoding="utf-8")

    done = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=120, check=False)

    assert (done.returncode, done.stdout.split("\n")[:2]) == (EXIT_BUDGET, ["the answer", "cleaned up"])
