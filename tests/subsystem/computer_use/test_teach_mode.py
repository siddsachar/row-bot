"""Teach mode (WP6): Row-Bot shows the person where to go on Buddy's stage and clicks nothing.

Security-sensitive, so in the pull request lane: showing sends no input of any kind, and the window is
still asked for first, exactly as for using it.
"""

from __future__ import annotations

import math

import pytest

from row_bot.buddy.presence import PresenceBus
from tests.subsystem.computer_use.test_task_suite import controls, questions_asked

pytestmark = [pytest.mark.subsystem]


@pytest.fixture
def stage(computer) -> PresenceBus:
    bus = PresenceBus(motion=lambda: "normal")
    computer._presence = bus
    with bus.showing("stage"):
        yield bus


def marks(bus: PresenceBus) -> list[dict]:
    return [event for event in bus.scene() if event["kind"] == "annotate"]


def test_show_rings_the_control_on_the_screen_and_sends_no_input(turn, desktop, computer, stage):
    turn.answers = [True]
    result = turn.call("screenshot", app="Microsoft Edge")
    # Looking at the window still asks first, as for any use of it.
    assert questions_asked(turn) == ["Let Row-Bot use Microsoft Edge in this chat?"]
    x, y = controls(result)["Sign out"]
    sent = len(desktop.inputs)

    said = turn.call("show", shape="circle", x=x, y=y, text="Click here")

    assert len(desktop.inputs) == sent  # Nothing clicked, typed or pressed.
    assert 'Showed the person "Sign out"' in said and "Nothing was clicked" in said
    [mark] = marks(stage)
    assert mark["shape"] == "circle" and mark["text"] == "Click here"
    screen = computer.latest().to_screen(x, y)
    left, top, width, height = mark["rect"]
    assert left <= screen[0] <= left + width and top <= screen[1] <= top + height
    # The pill says it is showing, not using.
    assert [event for event in stage.scene() if event["kind"] == "state"][-1]["label"] == "Showing you in Microsoft Edge"


def test_an_arrow_runs_between_two_screen_points_and_clear_takes_the_marks_away(turn, desktop, computer, stage):
    turn.mode = "full"
    result = turn.call("screenshot", app="Microsoft Edge")
    (ax, ay), (bx, by) = list(controls(result).values())[:2]
    turn.call("show", shape="arrow", x=ax, y=ay, to_x=bx, to_y=by, text="Then this")
    [arrow] = marks(stage)
    shot = computer.latest()
    for got, want in zip(arrow["points"], (shot.to_screen(ax, ay), shot.to_screen(bx, by))):
        assert math.dist(got, want) < 0.1  # Screen units, kept to a tenth.

    assert turn.call("show", shape="clear") == "Cleared the marks."
    assert marks(stage) == []


def test_marks_stay_after_the_run_for_the_person_to_follow_and_go_when_a_new_run_starts(turn, computer, stage):
    turn.mode = "full"
    result = turn.call("screenshot", app="Microsoft Edge")
    x, y = controls(result)["Sign out"]
    turn.call("show", shape="box", x=x, y=y)
    computer.stop()
    # A stage that opens now still draws the mark under the run's done.
    scene = stage.scene()
    assert [event["kind"] for event in scene] == ["annotate", "state"] and scene[-1]["state"] == "done"
    assert stage.marked()

    turn.call("screenshot", app="Microsoft Edge")
    assert marks(stage) == [] and not stage.marked()


def test_show_refuses_a_point_outside_the_picture_and_an_unknown_mark(turn, stage):
    turn.mode = "full"
    turn.call("screenshot", app="Microsoft Edge")
    assert "outside the screenshot" in turn.call("show", shape="circle", x=99999, y=5)
    assert "isn't a mark" in turn.call("show", shape="star", x=5, y=5)
    assert marks(stage) == []
