"""Teach mode (WP6): Row-Bot shows the person where to go on Buddy's stage and clicks nothing.

Security-sensitive, so in the pull request lane: showing sends no input of any kind, and the window is
still asked for first, exactly as for using it.
"""

from __future__ import annotations

import math
import threading
from typing import Callable, Iterator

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


def test_a_mark_goes_on_the_app_brought_forward_and_never_on_another_window(turn, desktop, stage):
    """Row-Bot's own window lay over the app, and the circle was drawn on Row-Bot's chat (T28)."""

    turn.mode = "full"
    x, y = controls(turn.call("screenshot", app="Microsoft Edge"))["Sign out"]
    desktop.front = 901  # Row-Bot's window
    assert turn.call("show", shape="circle", x=x, y=y).startswith("Showed the person")
    assert desktop.front == 501 and len(marks(stage)) == 1

    desktop.overlays = [(901, 4001_0001, (-2560, 0, 2560, 1440))]  # One that stays on top.
    said = turn.call("show", shape="circle", x=x, y=y)
    assert said.startswith("Error: A Row-Bot window is over that place, in front of Microsoft Edge")
    assert len(marks(stage)) == 1


@pytest.fixture
def watched(computer, clock, stage) -> Iterator[Callable[[Callable[[], bool]], None]]:
    """The marks' watch as it really runs, in a thread of its own; call it with what must come true."""

    computer.MARKS_LOOK_SECONDS = 0.01
    threads: list[threading.Thread] = []

    def spawn(work: Callable[[], None]) -> None:
        threads.append(threading.Thread(target=work, daemon=True))
        threads[-1].start()

    computer._spawn = spawn

    def until(done: Callable[[], bool]) -> None:
        tries = threading.Event()
        assert any(done() or tries.wait(0.01) for _ in range(500))

    yield until
    computer.stop()
    clock.now += 1000
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive()  # Nothing watches a window for ever.


def lapses(bus: PresenceBus) -> list[dict]:
    return [event for event in bus.after(0) or [] if event["kind"] == "lapse"]


@pytest.mark.parametrize("change", ["moved", "resized", "covered", "closed", "minimized"])
def test_the_marks_go_as_soon_as_their_window_changes(turn, desktop, stage, watched, change):
    turn.mode = "full"
    found = controls(turn.call("screenshot", app="Microsoft Edge"))
    for name in ("Sign out", "What am I covered for?"):
        turn.call("show", shape="circle", x=found[name][0], y=found[name][1], text="Here")
    edge = desktop.window(501)
    assert lapses(stage) == []

    left, top, width, height = edge.bounds
    if change == "moved":
        edge.bounds = (left + 40, top, width, height)
    elif change == "resized":
        edge.bounds = (left, top, width - 200, height)
    elif change == "covered":
        desktop.front = 701
        desktop.window(701).bounds = (left, top, width, height)
    elif change == "closed":
        desktop.close_window(501)
    else:
        edge.minimized = True

    watched(lambda: len(lapses(stage)) == 1)
    # "Show again" stays for the person: a stage that opens now has the marks, and that they went.
    assert [event["kind"] for event in stage.scene() if event["kind"] != "state"] == ["annotate", "annotate", "lapse"]


def test_show_again_brings_the_window_forward_and_draws_the_marks_where_their_controls_are_now(
        turn, desktop, computer, stage, watched):
    turn.mode = "full"
    x, y = controls(turn.call("screenshot", app="Microsoft Edge"))["Sign out"]
    turn.call("show", shape="circle", x=x, y=y, text="Here")
    assert computer.show_again("chat-1") is False  # Only once the run is over.
    computer.stop()
    [before] = marks(stage)
    edge, sent = desktop.window(501), len(desktop.inputs)
    edge.bounds = (edge.bounds[0] + 100, edge.bounds[1] + 50, *edge.bounds[2:])
    desktop.front = 701
    watched(lambda: len(lapses(stage)) == 1)

    assert computer.show_again("another chat") is False
    assert computer.show_again("chat-1") is True
    assert desktop.front == 501 and len(desktop.inputs) == sent  # Brought forward, nothing clicked or typed.
    [again] = marks(stage)
    assert [round(new - old) for new, old in zip(again["rect"], before["rect"])] == [100, 50, 0, 0]
    assert stage.scene()[-1]["kind"] == "replay" and desktop.closed

    # They go again when the window moves again.
    edge.bounds = (edge.bounds[0] - 30, *edge.bounds[1:])
    watched(lambda: len(lapses(stage)) == 2)


@pytest.mark.parametrize("why, words", [
    ("closed", "The Microsoft Edge window is closed."),
    ("covered", "A Notepad window is over that place, in front of Microsoft Edge."),
    ("changed", "Microsoft Edge has changed, so the marks don't fit it any more."),
])
def test_show_again_draws_nothing_when_the_place_is_gone_and_says_why(turn, desktop, computer, stage, why, words):
    turn.mode = "full"
    x, y = controls(turn.call("screenshot", app="Microsoft Edge"))["Sign out"]
    turn.call("show", shape="circle", x=x, y=y, text="Here")
    computer.stop()
    edge = desktop.window(501)
    if why == "closed":
        desktop.close_window(501)
    elif why == "covered":
        desktop.overlays = [(701, 3001_0001, edge.bounds)]
    else:
        edge.controls.remove(edge.control("Sign out"))

    assert computer.show_again("chat-1") is False
    assert lapses(stage)[-1]["text"] == words and stage.scene()[-1]["kind"] == "lapse"
    # A new run leaves nothing to show again.
    turn.call("screenshot", app="Notepad")
    computer.stop()
    assert computer.show_again("chat-1") is False and marks(stage) == []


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
