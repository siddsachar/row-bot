"""Computer use is given back while the turn does other work (the owner, 22 Dec: after a few computer steps
Row-Bot went on to render a video, and the Stop bar still said it was using the computer and kept turning
"paused" and back while the person used their own mouse).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from langchain_core.tools import StructuredTool

from row_bot.buddy.presence import PresenceBus
from tests.fixtures.fake_desktop import FakeBar

pytestmark = [pytest.mark.subsystem]


@pytest.fixture
def stage(computer) -> PresenceBus:
    bus = PresenceBus(motion=lambda: "normal")
    computer._presence = bus
    with bus.showing("stage"):
        yield bus


def states(bus: PresenceBus) -> list[str]:
    return [event["state"] for event in bus.after(0) or [] if event["kind"] == "state"]


def other_tool(name: str = "render_video") -> StructuredTool:
    return StructuredTool.from_function(func=lambda query="": f"{name} done", name=name, description=name)


def run_other_tool(during=None, name: str = "render_video") -> str:
    """Another tool in the same turn, as the agent runs it (the computer's turn context is the test's)."""

    from row_bot import agent

    tool = other_tool(name)
    request = SimpleNamespace(tool=tool, tool_call={"name": name, "args": {}, "id": "call-render"},
                              override=lambda **change: SimpleNamespace(**{"tool": tool, "tool_call": {}, **change}))
    return agent._wrap_platform_tool_call(request, lambda _request: during() if during else "done")


def runs_on(clock, seen: int) -> None:
    """The watches started since *seen* run: each waits its few seconds on the fake clock."""

    for watch in clock.watches[seen:]:
        watch()


def run_long_tool(clock, during=None) -> str:
    """Another tool that is still running well after Row-Bot last used the computer (a render)."""

    seen = len(clock.watches)

    def long():
        runs_on(clock, seen)
        return during() if during else "rendered"

    return run_other_tool(long)


def test_another_tool_gives_the_computer_back_and_the_persons_mouse_pauses_nothing(turn, computer, stage, clock):
    turn.mode = "full"
    for _ in range(3):
        turn.call("screenshot", app="Mail")
    bar = FakeBar.instances[-1]
    assert computer.status_snapshot()["active"] is True

    seen = {}

    def rendering():
        seen["status"] = computer.status_snapshot()
        clock.now += 120  # A long render, the person working meanwhile.
        bar.person_moves_the_mouse()
        seen["states"] = states(stage)
        return "rendered"

    assert run_long_tool(clock, rendering) == "rendered"

    assert bar.closed  # The Stop bar is gone, and with it the watch on the person's input.
    assert seen["status"]["active"] is False and seen["status"]["state"] == "ready"
    assert seen["states"][-1] == "done"
    assert "paused" not in seen["states"]  # No "Paused while you use the computer" while nothing uses it.
    assert "Paused while you use the computer" not in bar.shown


def test_a_quick_read_between_two_clicks_leaves_the_stop_bar_be(turn, computer, stage, clock):
    turn.mode = "full"
    turn.call("screenshot", app="Mail")
    seen = len(clock.watches)

    run_other_tool(name="workspace_read_file")  # Back in a moment.
    runs_on(clock, seen)  # Its few seconds pass after it ended.
    turn.call("screenshot", app="Mail")

    assert FakeBar.instances[-1].closed is False and len(FakeBar.instances) == 1
    assert "done" not in states(stage)


def test_the_next_computer_call_takes_it_up_again_with_no_new_card(turn, computer, stage, clock):
    turn.answers = [True]  # Ask: the first use of Mail in this chat asks once.
    turn.call("screenshot", app="Mail")
    asked = len(turn.asked)
    assert asked == 1

    run_long_tool(clock)
    result = turn.call("screenshot", app="Mail")

    assert result.startswith("Took a screenshot.")
    assert len(turn.asked) == asked  # No new card: the chat may still use Mail.
    assert computer.status_snapshot()["active"] is True
    assert not FakeBar.instances[-1].closed  # The Stop bar is back.
    assert states(stage)[-1] in {"acting", "thinking"}


def test_a_computer_call_keeps_the_computer(turn, computer):
    turn.mode = "full"
    turn.call("screenshot", app="Mail")

    run_other_tool(name="computer")

    assert computer.status_snapshot()["active"] is True
    assert not FakeBar.instances[-1].closed


def test_between_steps_the_persons_mouse_still_pauses_row_bot(turn, computer, stage, clock):
    turn.mode = "full"
    turn.call("screenshot", app="Mail")
    clock.now += 5  # The model decides its next step.

    FakeBar.instances[-1].person_moves_the_mouse()

    assert states(stage)[-1] == "paused"
    assert computer.status_snapshot()["state"] == "paused"


def test_long_after_its_last_step_the_persons_mouse_gives_the_computer_back(turn, computer, stage, clock):
    turn.mode = "full"
    turn.call("screenshot", app="Mail")
    clock.now += computer.ASIDE_SECONDS + 1  # The model thinks for a long time, or writes its reply.

    FakeBar.instances[-1].person_moves_the_mouse()

    assert states(stage)[-1] == "done"
    assert computer.status_snapshot()["active"] is False
    assert FakeBar.instances[-1].closed


def test_the_turns_end_closes_a_set_aside_session(turn, computer, clock):
    from row_bot.application.client_computer_controls import release_after_turn

    turn.mode = "full"
    turn.call("screenshot", app="Mail")
    run_long_tool(clock)

    release_after_turn("chat-1", "turn-1", "completed", computer=computer)

    assert computer.status_snapshot()["holds"] is False


def test_another_chat_may_use_the_computer_a_set_aside_chat_isnt_using(turn, computer, clock):
    turn.mode = "full"
    turn.call("screenshot", app="Mail")
    run_long_tool(clock)

    turn.thread_id, turn.generation_id = "chat-2", "turn-9"
    result = turn.call("screenshot", app="Mail")

    assert not result.startswith("Error")
    assert computer.status_snapshot()["thread_id"] == "chat-2"
