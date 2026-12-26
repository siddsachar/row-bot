"""Several steps in one call (5.6 S3).

In the 21 Dec YouTube Studio run every one of 593 model turns did one action: ticking two boxes, Tab then Space,
Page Down twice each cost a full round trip. ``action=steps`` does up to eight actions the model can predict from
one picture, in order, each checked as a call of its own: the person's input, Esc, the approval level (a step that
needs an OK stops the batch before its input), a secret field, a terminal's commands. It stops at the first that
fails or that opens or closes a window, and returns what each step did and one picture at the end.
"""

from __future__ import annotations

import concurrent.futures
import re

import pytest

from tests.fixtures.fake_desktop import FakeBar, FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn

pytestmark = [pytest.mark.subsystem]

_CONTROL = re.compile(r'(?:^|; )(?:\[\d+\] )?([a-z ]+) "([^"]+)" (\d+),(\d+)')


def controls(result: str) -> dict[str, tuple[int, int]]:
    line = next(line for line in result.splitlines() if line.startswith("Controls: "))
    return {label: (int(x), int(y)) for _role, label, x, y in _CONTROL.findall(line[len("Controls: "):])}


def at(result: str, label: str, action: str = "click") -> dict[str, object]:
    x, y = controls(result)[label]
    return {"action": action, "x": x, "y": y}


def clicked(desktop: FakeDesktop) -> list[str]:
    return [entry["control"] for entry in desktop.inputs if entry["kind"] == "click"]


@pytest.fixture
def form(turn: Turn, desktop: FakeDesktop) -> str:
    """A settings form: two boxes to tick, a name field, a password field, Save and Send."""

    window = FakeWindow(pid=6201_0001, window_id=6301, process="Forms.exe", title="Forms", bounds=(100, 100, 900, 700),
                        controls=[FakeControl("CheckBox", "Captions", (20, 40, 200, 30)),
                                  FakeControl("CheckBox", "Chapters", (20, 80, 200, 30)),
                                  FakeControl("Edit", "Name", (20, 130, 300, 30)),
                                  FakeControl("Edit", "Password", (20, 180, 300, 30)),
                                  FakeControl("Button", "Send", (20, 240, 100, 30)),
                                  FakeControl("Button", "Help", (140, 240, 100, 30))])
    desktop.apps[6201_0001] = "Forms"
    desktop.open_window(window)
    turn.mode = "full"
    return turn.call("screenshot", app="Forms")


def test_steps_run_in_order_and_one_result_says_what_each_did_with_one_picture(turn, desktop, form):
    inputs = len(desktop.inputs)

    result = turn.call("steps", steps=[at(form, "Captions"), at(form, "Chapters"), at(form, "Name"),
                                       {"action": "type", "text": "Weekly"}, {"action": "key", "keys": "tab"}])

    lines = result.splitlines()
    assert lines[0].startswith("Step 1: Clicked at ") and "(Captions)" in lines[0]
    assert lines[1].startswith("Step 2: Clicked at ") and "(Chapters)" in lines[1]
    assert lines[3].startswith("Step 4: Typed 6 characters.")
    assert lines[4].startswith("Step 5: Pressed Tab.")
    assert clicked(desktop) == ["Captions", "Chapters", "Name"]
    assert [text for _window, text in desktop.typed] == ["Weekly"]
    assert result.count("Controls: ") == 1  # One picture and controls list, at the end.
    # Each step is an input of its own.
    assert [item["kind"] for item in desktop.inputs[inputs:]] == ["click", "click", "click", "type", "key"]


def test_a_step_that_needs_the_persons_ok_stops_the_batch_before_its_input_and_asks_on_its_own(turn, desktop, form):
    turn.mode = "approve"

    result = turn.call("steps", steps=[at(form, "Captions"), at(form, "Send"), at(form, "Chapters")])

    assert turn.asked == []  # A card would run the call again, and the steps before it twice.
    assert result.splitlines()[0].startswith("Step 1: Clicked at ")
    assert result.splitlines()[1] == ('Step 2 wasn\'t done: "Send from Forms?" needs the person\'s OK. Call '
                                      "computer with that step on its own; it asks them. Nothing after it was done.")
    assert clicked(desktop) == ["Captions"]

    turn.answers = [True]
    turn.call("click", **{key: value for key, value in at(form, "Send").items() if key != "action"})
    assert [card["question"] for card in turn.asked] == ["Send from Forms?"]
    assert clicked(desktop) == ["Captions", "Send"]


def test_a_first_step_that_needs_an_ok_asks_as_a_single_call_does_and_the_rest_follow(turn, desktop, form):
    turn.mode, turn.answers = "approve", [True]

    result = turn.call("steps", steps=[at(form, "Send"), at(form, "Help")])

    assert [card["question"] for card in turn.asked] == ["Send from Forms?"]
    assert clicked(desktop) == ["Send", "Help"]  # Nothing ran twice when the card's answer ran the call again.
    assert result.splitlines()[1].startswith("Step 2: Clicked at ")


def test_on_hands_off_a_step_that_would_ask_goes_on_in_the_batch(turn, desktop, form):
    result = turn.call("steps", steps=[at(form, "Captions"), at(form, "Send")])

    assert clicked(desktop) == ["Captions", "Send"]
    assert result.splitlines()[1].startswith("Step 2: Clicked at ")


def test_a_secret_field_at_step_three_refuses_step_three_and_nothing_after_it_runs(turn, desktop, form):
    result = turn.call("steps", steps=[at(form, "Name"), {"action": "type", "text": "Sam"}, at(form, "Password"),
                                       {"action": "type", "text": "hunter2"}, at(form, "Help")])

    assert result.splitlines()[3].startswith("Step 4: ")
    assert "Nothing after it was done." in result.splitlines()[3]
    assert [text for _window, text in desktop.typed] == ["Sam"]
    assert clicked(desktop) == ["Name", "Password"]
    assert "hunter2" not in result


def test_a_terminal_command_in_a_batch_is_checked_as_one_on_its_own(turn, desktop):
    turn.mode, turn.answers = "approve", [True]
    turn.call("screenshot", app="Terminal")

    result = turn.call("steps", steps=[{"action": "type", "text": "git status\n"},
                                       {"action": "type", "text": "npm install left-pad\n"},
                                       {"action": "type", "text": "git log\n"}])

    assert result.splitlines()[0].startswith("Step 1: Typed 11 characters.")
    assert result.splitlines()[1].startswith('Step 2 wasn\'t done: "Run shell command" needs the person\'s OK.')
    assert [text for _window, text in desktop.typed] == ["git status\n"]


def test_esc_during_a_step_stops_the_batch_and_nothing_after_it_runs(turn, desktop, form, stopped_turns):
    desktop.window(6301).control("Captions").on_click = lambda _desk, _win: FakeBar.instances[0].press("esc")

    with pytest.raises(concurrent.futures.CancelledError):
        turn.call("steps", steps=[at(form, "Captions"), at(form, "Chapters")])

    assert clicked(desktop) == ["Captions"]
    assert stopped_turns == ["chat-1"]


def test_the_persons_input_between_steps_stops_the_batch_with_the_window_as_it_is_now(turn, desktop, form):
    desktop.window(6301).control("Captions").on_click = (
        lambda _desk, _win: FakeBar.instances[0].person_moves_the_mouse())

    result = turn.call("steps", steps=[at(form, "Captions"), at(form, "Chapters")])

    assert clicked(desktop) == ["Captions"]
    assert result.splitlines()[1] == ("Step 2 wasn't done: the person used the computer, so the steps from it on "
                                      "weren't done. This is the window now: take your next step from it.")
    assert "Controls: " in result


def test_a_step_that_opens_a_window_ends_the_batch_there(turn, desktop, form):
    help_window = FakeWindow(pid=6201_0001, window_id=6302, process="Forms.exe", title="Forms Help",
                             bounds=(300, 200, 400, 300), controls=[FakeControl("Button", "Close", (10, 10, 80, 30))])
    desktop.window(6301).control("Help").on_click = lambda desk, _win: desk.open_window(help_window)

    result = turn.call("steps", steps=[at(form, "Help"), at(form, "Captions")])

    assert clicked(desktop) == ["Help"]
    assert 'A new Forms window opened: "Forms Help"' in result.splitlines()[0]
    assert "The steps after it weren't done: they were meant for the window before." in result
    assert "Close" in controls(result)


@pytest.mark.parametrize(("steps", "says"), [
    ([], "Put up to 8 actions in steps."),
    ([{"action": "click", "x": 1, "y": 1}] * 9, "Put up to 8 actions in steps."),
    ([{"action": "screenshot"}], '"screenshot" can\'t be a step'),
    ([{"action": "click", "x": 1, "y": 1, "app": "Mail"}], "unknown"),
])
def test_steps_that_cant_run_are_refused_before_any_input(turn, desktop, form, steps, says):
    result = turn.call("steps", steps=steps)

    assert says in result
    assert desktop.inputs == []
