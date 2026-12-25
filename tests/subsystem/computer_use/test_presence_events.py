"""Buddy's stage hears computer use before it acts (WP1): where it will click, what it will type, its state.

Security-sensitive ordering stays in the pull request lane: an intent is never published after its input,
Esc during the spark's lead means no input at all, and a secret is never shown as ghost text.
"""

from __future__ import annotations

import math

import pytest

from row_bot.buddy.presence import MOTION_LEAD, PresenceBus
from tests.fixtures.fake_desktop import FakeBar
from tests.subsystem.computer_use.test_task_suite import click, controls

pytestmark = [pytest.mark.subsystem]


@pytest.fixture
def stage(computer, clock) -> PresenceBus:
    """The bus computer use publishes to, with a stage page showing it (Motion: Normal).

    Each event is kept with the (fake) time it was published at.
    """

    motion = {"value": "normal"}
    bus = PresenceBus(motion=lambda: motion["value"])
    bus.motion = motion  # type: ignore[attr-defined]
    bus.times = {}  # type: ignore[attr-defined]
    publish = bus.publish

    def timed(event):
        stored = publish(event)
        bus.times[stored["seq"]] = clock.now  # type: ignore[attr-defined]
        return stored

    bus.publish = timed  # type: ignore[method-assign]
    computer._presence = bus
    with bus.showing("stage"):
        yield bus


def events(bus: PresenceBus, kind: str) -> list[dict]:
    return [event for event in bus.after(0) or [] if event["kind"] == kind]


def sent_at(desktop, clock, name: str) -> list[tuple[float, int]]:
    """When each *name* call reached the driver: (time, the bus's latest event then)."""

    times: list[tuple[float, int]] = []
    sent = desktop.call_raw

    def watch(tool, arguments=None, *, timeout=None):
        if tool == name:
            times.append(clock.now)
        return sent(tool, arguments, timeout=timeout)

    desktop.call_raw = watch
    return times


def test_a_click_is_shown_at_its_screen_point_before_the_input_and_waits_the_motion_lead(turn, desktop, stage,
                                                                                            clock):
    turn.mode = "full"
    result = turn.call("screenshot", app="Microsoft Edge")
    clicked = sent_at(desktop, clock, "click")

    click(turn, result, "Sign out")

    aimed, settled = events(stage, "point")
    landed = desktop.inputs[-1]["screen"]
    assert math.dist((aimed["x"], aimed["y"]), landed) <= 1.5
    # The control's own box comes with it, so the spark's ring fits the button; the words say what comes next.
    assert aimed["rect"] is not None and aimed["why"] == 'Clicking "Sign out"' and "done" not in aimed
    # Published first; the click went one Motion lead later.
    assert clicked == [stage.times[aimed["seq"]] + MOTION_LEAD["normal"]]
    # Then the spark settles on the same place: done, in the past tense.
    assert (settled["x"], settled["y"], settled["rect"]) == (aimed["x"], aimed["y"], aimed["rect"])
    assert settled["done"] is True and settled["why"] == 'Clicked "Sign out"'
    assert settled["seq"] > aimed["seq"] and stage.times[settled["seq"]] >= clicked[0]


def test_between_steps_the_stage_says_row_bot_is_thinking_and_acting_again_before_the_next_input(
        turn, desktop, stage):
    turn.mode = "full"
    result = turn.call("screenshot", app="Microsoft Edge")
    # The model has the picture: deciding, said once.
    assert [event["state"] for event in events(stage, "state")][-1] == "thinking"
    states_before = len(events(stage, "state"))
    click(turn, result, "Sign out")
    after = events(stage, "state")[states_before:]
    # Acting before the spark flies, thinking again once the click is done.
    assert [event["state"] for event in after] == ["acting", "thinking"]
    acting = after[0]
    aimed = events(stage, "point")[0]
    assert acting["seq"] < aimed["seq"] < after[1]["seq"]
    assert acting["label"] == after[1]["label"] == "Row-Bot is using Microsoft Edge"


def test_calm_motion_gives_the_spark_longer_and_no_stage_means_no_wait(turn, desktop, computer, stage, clock):
    turn.mode = "full"
    result = turn.call("screenshot", app="Microsoft Edge")
    clicked = sent_at(desktop, clock, "click")
    stage.motion["value"] = "quiet"  # type: ignore[attr-defined]
    click(turn, result, "Sign out")
    aimed = events(stage, "point")[0]
    assert clicked[0] - stage.times[aimed["seq"]] == pytest.approx(MOTION_LEAD["quiet"])
    assert MOTION_LEAD["quiet"] > MOTION_LEAD["normal"] > MOTION_LEAD["expressive"]

    quiet = PresenceBus()  # Nothing shows the events: the action doesn't wait for a spark nobody sees.
    computer._presence = quiet
    before = clock.now
    click(turn, turn.call("screenshot", app="Microsoft Edge"), "Sign out")
    assert clicked[1] == before and len(events(quiet, "point")) == 2


def test_esc_while_the_spark_flies_means_no_click_at_all(turn, desktop, computer, stage, clock, stopped_turns):
    turn.mode = "full"
    result = turn.call("screenshot", app="Microsoft Edge")
    clicks = len(desktop.inputs)
    [bar] = FakeBar.instances

    def press_esc(_now: float) -> None:
        clock.meanwhile = None
        bar.press("esc")
        clock.cancelled = True

    clock.meanwhile = press_esc
    x, y = controls(result)["Sign out"]
    with pytest.raises(BaseException):
        computer.act("click", x=x, y=y)

    assert len(desktop.inputs) == clicks
    assert stopped_turns == ["chat-1"]
    ended = events(stage, "state")[-1]
    assert not events(stage, "point")[1:]
    assert (ended["state"], ended["label"]) == ("done", "Stopped")  # The pill doesn't say "Done" to a Stop.


def test_typing_shows_its_words_at_the_field_before_typing_but_never_a_secret(turn, desktop, stage):
    turn.mode = "full"
    result = turn.call("screenshot", app="Mail")
    click(turn, result, "Email address")
    turn.call("type", text="me@example.com")
    [ghost] = events(stage, "type")
    assert ghost["text"] == "me@example.com"
    field = events(stage, "point")[-1]
    assert ghost["rect"] == field["rect"] and (ghost["x"], ghost["y"]) == (field["x"], field["y"])

    click(turn, result, "Message")
    turn.call("type", text="token: sk-abcdefghijklmnop1234")
    assert events(stage, "type")[-1]["text"] == "[redacted-secret]"

    click(turn, result, "Password")
    before = events(stage, "type")
    turn.call("type", text="hunter2")
    assert events(stage, "type") == before
    assert all("hunter2" not in str(event) for event in stage.after(0) or [])


def test_the_stage_follows_the_session_state_acting_paused_waiting_and_done(turn, desktop, computer, stage,
                                                                           clock):
    turn.mode = "full"
    result = turn.call("screenshot", app="Mail")
    # Working in Mail, and now the model has its picture: thinking.
    acting, thinking = events(stage, "state")[-2:]
    assert (acting["state"], acting["app"], acting["conversation_id"]) == ("acting", "Mail", "chat-1")
    assert acting["rect"] == [100.0, 100.0, 900.0, 700.0]
    assert (thinking["state"], thinking["app"]) == ("thinking", "Mail")

    turn.mode, turn.answers = "approve", [False]
    seen = []
    turn.while_asked = lambda _card: seen.append(events(stage, "state")[-1])
    click(turn, result, "Send")
    waiting = seen[0]
    assert (waiting["state"], waiting["label"]) == ("waiting", "Row-Bot is waiting for your OK in the chat")
    send = desktop.window(601).screen_point(desktop.window(601).control("Send").centre())
    # The ring on the stage marks the button the approval is about.
    assert math.dist((waiting["x"], waiting["y"]), send) <= 1.5
    assert events(stage, "state")[-1]["state"] == "thinking"  # The person said no: the model decides again.

    turn.mode = "full"
    turn.call("screenshot", app="Mail")
    clock.now += 5
    FakeBar.instances[0].person_moves_the_mouse()
    paused = events(stage, "state")[-1]
    assert (paused["state"], paused["label"]) == ("paused", "Paused while you use the computer")

    computer.stop()
    done = events(stage, "state")[-1]
    assert (done["state"], done["conversation_id"], done["label"]) == ("done", "chat-1", "")


def test_buddys_stage_and_pill_are_never_apps_row_bot_can_use(turn, desktop):
    from tests.fixtures.fake_desktop import FakeWindow

    desktop.windows += [
        FakeWindow(pid=4003_0001, window_id=906, process="python.exe", title="Row-Bot stage", bounds=(0, 0, 2560, 1440)),
        FakeWindow(pid=4003_0001, window_id=907, process="python.exe", title="Row-Bot pill", bounds=(1040, 12, 480, 64)),
        FakeWindow(pid=4003_0001, window_id=908, process="python.exe", title="Row-Bot Buddy", bounds=(900, 900, 1040, 320)),
    ]
    listed = turn.call("list_apps")
    assert not any(title in listed for title in ("Row-Bot stage", "Row-Bot pill", "Row-Bot Buddy"))
    assert "Notepad" in listed


def test_no_input_goes_while_an_approval_waits_so_nothing_row_bot_sends_can_press_approve_on_the_pill(
        turn, desktop, computer, stage):
    """Buddy's pill shows Approve and Deny while computer use waits for the person's OK. Computer use is one
    session at a time, and while it waits it sends no input at all, so no click of Row-Bot's own (a parallel
    step's, aimed anywhere, the pill's place included) can answer its approval."""

    from row_bot.computer_use.service import ComputerError

    turn.mode = "full"
    result = turn.call("screenshot", app="Mail")
    turn.mode, turn.answers = "approve", [True]
    tried: list[tuple[str, int]] = []

    def parallel_click(_card) -> None:
        before = len(desktop.inputs)
        x, y = controls(result)["Message"]
        with pytest.raises(ComputerError) as refused:
            computer.act("click", x=x, y=y)
        tried.append((refused.value.code, len(desktop.inputs) - before))

    turn.while_asked = parallel_click
    click(turn, result, "Send")
    assert tried and set(tried) == {("waiting", 0)}
    # The person said yes: the approved click itself goes, and the model decides its next step.
    send = desktop.window(601).screen_point(desktop.window(601).control("Send").centre())
    assert math.dist(desktop.inputs[-1]["screen"], send) <= 1.5
    assert events(stage, "state")[-1]["state"] == "thinking"


def test_an_approved_click_waits_until_the_pill_that_showed_the_request_is_small_again(turn, desktop, clock):
    turn.mode = "full"
    result = turn.call("screenshot", app="Mail")
    turn.mode, turn.answers = "approve", [True]
    answered: list[float] = []
    turn.while_asked = lambda _card: answered.append(clock())
    looks: list[int] = []

    def pill() -> bool:  # Grown at the first looks after the answer; nothing may have gone meanwhile.
        looks.append(len(desktop.inputs))
        return len(looks) < 5

    desktop.pill = pill
    before = len(desktop.inputs)
    click(turn, result, "Send")

    assert answered and len(looks) == 5 and set(looks) == {before}
    send = desktop.window(601).screen_point(desktop.window(601).control("Send").centre())
    assert math.dist(desktop.inputs[-1]["screen"], send) <= 1.5


def test_nothing_is_sent_when_the_pill_stays_grown_and_esc_is_heard_while_row_bot_waits_for_it(turn, desktop, computer):
    from tests.fixtures.fake_desktop import FakeBar

    turn.mode = "full"
    result = turn.call("screenshot", app="Mail")
    before = len(desktop.inputs)
    desktop.pill = lambda: True

    refused = click(turn, result, "Send")

    assert "so nothing was done" in refused and len(desktop.inputs) == before
    assert not FakeBar.instances[-1].busy_flags or FakeBar.instances[-1].busy_flags[-1] is False
    desktop.pill = lambda: False
    click(turn, turn.call("screenshot", app="Mail"), "Send")
    assert len(desktop.inputs) > before


def test_the_stage_learns_where_the_window_shows_words_but_never_the_words(turn, desktop, stage):
    turn.mode = "full"
    turn.call("screenshot", app="Microsoft Edge")

    shown = events(stage, "state")[-1]
    shot = turn.service._session.shot  # the picture the model was just given
    labelled = {tuple(float(v) for v in element.bounds) for element in shot.elements
                if element.label or element.value}
    # Boxes of the window's labelled controls, so Buddy's notes find empty space first.
    assert shown["busy"] and {tuple(box) for box in shown["busy"]} <= labelled
    # Nothing a control says reaches the stage.
    words = {text for element in shot.elements for text in (element.label, element.value) if text}
    assert not any(word in str(shown) for word in words if len(word) > 3)


def test_the_pill_names_the_app_as_people_know_it_not_its_exe(turn, desktop, stage):
    # Cua's list of apps on Windows names Notepad by its file; the file's name still finds it.
    desktop.apps[3001_0001] = "Notepad.exe"
    turn.mode = "full"
    result = turn.call("screenshot", app="Notepad.exe")
    assert "Notepad ·" in result and "Notepad.exe" not in result
    turn.call("click", x=300, y=300)
    shown = [event for event in events(stage, "state") if event["state"] in {"acting", "thinking"}]
    assert shown and {event["label"] for event in shown} == {"Row-Bot is using Notepad"}
    assert {event["app"] for event in shown} == {"Notepad"}
