"""Teach mode (WP6): Row-Bot shows the person where to go on Buddy's stage and clicks nothing.

Security-sensitive, so in the pull request lane: showing sends no input of any kind, and the window is
still asked for first, exactly as for using it.
"""

from __future__ import annotations

import math

import pytest

from row_bot.buddy.presence import PresenceBus
from tests.fixtures.fake_desktop import FakeWindow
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


def test_a_mark_goes_on_the_app_brought_forward_and_never_on_another_window(turn, desktop, stage, monkeypatch):
    """Row-Bot's own window lay over the app, and the circle was drawn on Row-Bot's chat (T28)."""

    turn.mode = "full"
    x, y = controls(turn.call("screenshot", app="Microsoft Edge"))["Sign out"]
    desktop.front = 901  # Row-Bot's window
    assert turn.call("show", shape="circle", x=x, y=y).startswith("Showed the person")
    assert desktop.front == 501 and len(marks(stage)) == 1

    place = (-2560, 0, 2560, 1440)
    desktop.overlays = [(901, 4001, place)]
    said = turn.call("show", shape="circle", x=x, y=y)
    assert said.startswith("Error: A Row-Bot window is over that place, in front of Microsoft Edge")
    # Buddy's pill is over everything, and moves out of the way.
    pill = FakeWindow(pid=4001, window_id=906, process="Row-Bot.exe", title="Row-Bot pill", bounds=place)
    desktop.windows.append(pill)
    desktop.overlays = [(906, 4001, place)]
    assert turn.call("show", shape="circle", x=x, y=y).startswith("Showed the person") and len(marks(stage)) == 2

    # On a Mac the order of the windows says it.
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    desktop.windows.remove(pill)
    assert turn.call("show", shape="circle", x=x, y=y).startswith("Showed the person")
    desktop.window(501).full_screen, desktop.window(901).bounds = True, place
    desktop.front = 901
    said = turn.call("show", shape="circle", x=x, y=y)
    assert said.startswith("Error: ") and "Microsoft Edge" in said and len(marks(stage)) == 3


def _person_moves_the_mouse(computer, clock) -> None:
    from tests.fixtures.fake_desktop import FakeBar

    clock.now += 5
    clock.meanwhile = lambda _now: FakeBar.instances[-1].on_input("mouse")
    FakeBar.instances[-1].on_input("mouse")
    assert computer.status_snapshot()["state"] == "paused"


def test_marking_never_waits_for_the_person_who_is_using_the_mouse(turn, desktop, computer, stage, clock):
    """7 of 11 "show me where" steps said "Paused", one for 52 s, though a mark sends no input (T19)."""

    turn.mode = "full"
    x, y = controls(turn.call("screenshot", app="Microsoft Edge"))["Sign out"]
    _person_moves_the_mouse(computer, clock)
    began, sent = clock.now, len(desktop.inputs)

    for app in ({}, {"app": "Microsoft Edge"}):
        said = turn.call("show", shape="circle", x=x, y=y, text="Click here", **app)
        assert said.startswith('Showed the person "Sign out"') and "Paused" not in said
    assert clock.now == began and len(desktop.inputs) == sent and len(marks(stage)) == 2
    # Anything that does send input still waits.
    assert "still using it" in turn.call("click", x=x, y=y)


def test_a_mark_goes_where_the_control_is_now(turn, desktop, computer, stage):
    turn.mode = "full"
    result = turn.call("screenshot", app="Microsoft Edge")
    x, y = controls(result)["Sign out"]
    edge = desktop.front_window()
    button = edge.control("Sign out")

    def wanted() -> tuple[float, float]:
        return edge.screen_point((button.box[0] + button.box[2] / 2, button.box[1] + button.box[3] / 2))

    def rung() -> tuple[float, float]:
        left, top, width, height = marks(stage)[-1]["rect"]
        return left + width / 2, top + height / 2

    # The person moved the window, then scrolled the page, since the picture the model aims by.
    edge.bounds = (edge.bounds[0] + 140, edge.bounds[1] + 60, *edge.bounds[2:])
    turn.call("show", shape="circle", x=x, y=y, text="Here")
    assert math.dist(rung(), wanted()) < 3
    button.box = (button.box[0], button.box[1] + 90, *button.box[2:])
    turn.call("show", shape="circle", x=x, y=y, text="Here")
    assert math.dist(rung(), wanted()) < 3

    # Scrolled away: nothing is marked in its old place, and the window as it is now comes back.
    edge.controls.remove(button)
    before = len(marks(stage))
    said = turn.call("show", shape="circle", x=x, y=y, text="Here")
    assert "nothing was marked" in said and "Controls: " in said and len(marks(stage)) == before
