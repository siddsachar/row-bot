"""run_command waits 2 minutes for a command by default, and up to 10 when the model asks, so a build or a test run
ends in one call instead of carrying on in the background and being checked again and again (T4)."""
from __future__ import annotations

import pytest

from row_bot.tools import shell_tool

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def waits(tmp_path, monkeypatch) -> list[float]:
    """The run_command tool on a session that records how long each command was given, then carries it on."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    given: list[float] = []

    def run_command(self, command, timeout=120, **_kwargs):
        given.append(timeout)
        return {"command": command, "output": "compiling", "exit_code": None, "cwd": str(tmp_path),
                "duration": float(timeout), "process_id": "proc-build"}

    monkeypatch.setattr(shell_tool.ShellSession, "run_command", run_command)
    monkeypatch.setattr(shell_tool, "append_shell_history", lambda *args, **kwargs: None)
    return given


def _run(**args) -> str:
    tool = next(tool for tool in shell_tool.ShellTool().as_langchain_tools() if tool.name == "run_command")
    return tool.invoke({"command": "ls", **args})


def test_a_command_waits_two_minutes_unless_the_model_asks_for_up_to_ten(waits):
    assert "still running after 2 minutes" in _run()
    assert "still running after 10 minutes" in _run(wait_minutes=10)
    _run(wait_minutes=60)
    _run(wait_minutes=0)
    assert waits == [120, 600, 600, 60], "the model's number, kept within 1 and 10 minutes"


def test_in_a_run_with_a_timeout_a_wait_ends_a_minute_before_the_run(waits, monkeypatch):
    """T4 follow-up (7 Dec): ten-minute waits outlasted Terminal-Bench's time budget (timeouts 2 to 4)."""
    clock = [1_000.0]
    monkeypatch.setattr(shell_tool.time, "monotonic", lambda: clock[0])

    with shell_tool.waits_end_by(300):  # five minutes left
        text = _run(wait_minutes=10)
        assert "still running after 4 minutes; this run has under a minute left, so it carries on in the background" in text
        _run()  # two minutes fit
        clock[0] += 290  # ten seconds left: the shortest wait still runs the command
        _run(wait_minutes=10)
    _run(wait_minutes=10)  # after the run, as before

    assert waits == [240, 120, 10, 600]
