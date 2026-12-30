"""The same refusal again and again in one turn (23 Dec, qwen3.8:27b): a double click answered "a window came over
that point" 150 times in a row, until the run's time ran out.

The third same answer in a row says plainly that repeating won't help and what to do instead; two more and computer
use stops for the turn, with no more input, and the model is told to tell the person. A refusal still never becomes
an action.
"""

from __future__ import annotations

import pytest

from row_bot import agent_budget
from tests.fixtures.fake_desktop import FakeBar, FakeWindow

pytestmark = [pytest.mark.subsystem]

COVERED = "Error: A Teams window is over that point, in front of Notepad, so the mouse would land on it. Nothing was done."


@pytest.fixture
def budget():
    """This turn's model-step budget, as the agent loop activates it."""

    agent_budget.reset_agent_budget_test_state()
    state = agent_budget.activate_execution_budget(agent_budget.ExecutionBudget(50, "turn-1").to_state())
    yield state
    agent_budget.reset_agent_budget_test_state()


def _teams_over_notepad(turn, desktop) -> tuple[int, int]:
    """An always-on-top call window over Notepad's text: where the text is in the latest picture."""

    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    over = FakeWindow(pid=7001_0001, window_id=990, process="Teams.exe", title="Call", bounds=(150, 250, 1400, 400))
    desktop.windows.append(over)
    desktop.apps[7001_0001] = "Teams"
    desktop.overlays.append((over.window_id, over.pid, over.bounds))
    notepad = desktop.window(701)
    return turn.service.latest().from_screen(*notepad.screen_point(notepad.control("Text editor").centre()))


def _says_do_instead(result: str) -> bool:
    return ("won't help" in result and "Take a screenshot" in result and "try another way" in result
            and "tell the person" in result)


def test_the_third_same_refusal_says_plainly_what_to_do_instead(turn, desktop):
    x, y = _teams_over_notepad(turn, desktop)

    # The model nudges the point each time, as qwen did: still the same refusal.
    answers = [turn.call("double_click", x=x + nudge, y=y) for nudge in (0, 1, 2)]

    assert [answer.splitlines()[0] for answer in answers] == [COVERED] * 3
    assert answers[0] == answers[1]  # The first two are as they always were.
    assert not _says_do_instead(answers[1])
    assert answers[2].startswith(answers[0] + "\n")
    assert answers[2].endswith(
        "That's the same answer 3 times in a row, so the same call again won't help. Take a screenshot and go by what "
        "it shows now, or try another way: keys, the app's menu or another control. If something is in the way that "
        "you can't move, stop and tell the person what it is.")
    assert desktop.inputs == []


def test_the_same_refusal_twice_more_stops_computer_use_for_the_turn_and_the_model_tells_the_person(
        turn, desktop, computer, budget):
    x, y = _teams_over_notepad(turn, desktop)

    answers = [turn.call("double_click", x=x, y=y) for _ in range(5)]

    assert _says_do_instead(answers[3])
    assert answers[4].startswith(COVERED)
    assert answers[4].endswith(
        "That's the same answer 5 times in a row, so Row-Bot has stopped using the computer for this request and sent "
        "nothing more. Don't call computer again now: tell the person what blocked you (the answer above) and what "
        "they can do, for example close or move what's in the way, then ask you again.")
    # Stopped as any stop is: the bar is gone and nothing says Row-Bot is using the computer.
    assert FakeBar.instances[-1].closed
    assert computer.status_snapshot()["active"] is False
    # The model gets its next step, to tell the person.
    agent_budget.pre_model_budget_hook({"execution_budget": dict(budget)})

    # The window in the way is gone, but this turn sends nothing more, and calling again ends the turn.
    desktop.overlays.clear()
    again = turn.call("double_click", x=x, y=y)

    assert again == ("Row-Bot has stopped using the computer for this request after the same answer came again and "
                     "again, so nothing was done for this call. Don't call computer again now: tell the person what "
                     "blocked you and what they can do.")
    assert desktop.inputs == []
    assert computer.status_snapshot()["active"] is False
    with pytest.raises(agent_budget.AgentNoProgress):
        agent_budget.pre_model_budget_hook({"execution_budget": dict(budget)})

    # The person's next message is a new turn: Row-Bot uses the computer again.
    turn.generation_id = "turn-2"
    turn.call("screenshot", app="Notepad")
    assert turn.call("double_click", x=x, y=y).startswith("Double-clicked")
    assert [entry["kind"] for entry in desktop.inputs] == ["double_click"]


def test_another_answer_or_one_that_worked_in_between_starts_the_count_again(turn, desktop):
    x, y = _teams_over_notepad(turn, desktop)

    answers = [turn.call("double_click", x=x, y=y), turn.call("double_click", x=x, y=y)]
    # Below the window in the way, a drag goes through.
    assert turn.call("drag", x=x, y=y + 200, to_x=x + 100, to_y=y + 260).startswith("Dragged from")
    answers += [turn.call("double_click", x=x, y=y), turn.call("double_click", x=x, y=y)]
    answers.append(turn.call("click", x=x, y=y))  # Another action: another answer.
    answers += [turn.call("double_click", x=x, y=y), turn.call("double_click", x=x, y=y)]

    assert [answer.splitlines()[0] for answer in answers] == [COVERED] * 7
    assert not any(_says_do_instead(answer) for answer in answers)
    assert _says_do_instead(turn.call("double_click", x=x, y=y))
    assert [entry["kind"] for entry in desktop.inputs] == ["drag"]


def test_a_password_field_refused_again_and_again_is_never_typed_into(turn, desktop, computer):
    turn.mode = "full"
    result = turn.call("screenshot", app="Mail")
    password = next(line for line in result.splitlines() if line.startswith("Controls: "))
    x, y = (int(value) for value in password.split('"Password" ', 1)[1].split(";")[0].split(","))
    turn.call("click", x=x, y=y)

    answers = [turn.call("type", text="hunter2") for _ in range(6)]

    assert all(answer.startswith("Blocked: That's a password field. Row-Bot never types passwords")
               for answer in answers[:5])
    assert _says_do_instead(answers[2]) and "stopped using the computer" in answers[4]
    assert answers[5].startswith("Row-Bot has stopped using the computer for this request")
    assert desktop.typed == []
    assert [entry["kind"] for entry in desktop.inputs] == ["click"]
