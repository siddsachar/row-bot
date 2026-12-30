"""Aim by control (5.6 S2): the controls list gives ids; click, double_click, right_click and type take one; find
names controls the picture leaves out; zoom looks closer. An id names the control the model saw, or nothing is done.

Cua 0.64 acts on a control itself by its token (UI Automation: no pointer, no focus change, wherever the control
is), sets a field's text through its value, and refuses an action planned on a read older than a change it has seen.
"""

from __future__ import annotations

import base64
import io
import re

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_task_suite import questions_asked

pytestmark = [pytest.mark.subsystem]

_ID = re.compile(r'\[(\d+)\] ([a-z ]+) "([^"]+)"')


def ids(result: str) -> dict[str, int]:
    """The ids a result lists: {label: id}, from its controls line or a find."""

    return {label: int(index) for index, _role, label in _ID.findall(result)}


def _form(desktop: FakeDesktop, pressed: list[str]) -> FakeWindow:
    window = FakeWindow(9001_0001, 9101, "Forms.exe", "Order - Forms", (0, 0, 800, 600), controls=[
        FakeControl("Edit", "Name", (20, 60, 300, 30)),
        FakeControl("Edit", "Comment", (20, 100, 300, 30), keys_only=True),
        FakeControl("Edit", "Field 2", (20, 140, 300, 30), password=True, colour=(255, 0, 0)),
        FakeControl("Button", "Save", (20, 200, 100, 30), on_click=lambda *_: pressed.append("Save")),
        FakeControl("Button", "Pay £60", (140, 200, 100, 30), on_click=lambda *_: pressed.append("Pay")),
        # Far down a long page: Cua reads it, the picture doesn't show it.
        FakeControl("Button", "Show more", (20, 1900, 120, 30), on_click=lambda *_: pressed.append("Show more")),
    ])
    desktop.windows = [window]
    desktop.apps = {9001_0001: "Forms"}
    return window


@pytest.fixture
def pressed() -> list[str]:
    return []


@pytest.fixture
def form(desktop: FakeDesktop, pressed: list[str]) -> FakeWindow:
    return _form(desktop, pressed)


def _look(turn: Turn) -> str:
    turn.mode = "full"
    return turn.call("screenshot", app="Forms")


def _sent(desktop: FakeDesktop, name: str) -> list[dict]:
    return [args for called, args in desktop.calls if called == name]


def test_the_controls_list_gives_ids_and_a_click_by_id_lands_in_the_controls_middle(turn, desktop, form, pressed):
    shot = _look(turn)
    listed = ids(shot)
    assert {"Name", "Save", "Pay £60"} <= set(listed) and "Show more" not in listed
    assert f'[{listed["Field 2"]}] password field "Field 2"' in shot

    result = turn.call("click", id=listed["Save"])

    assert result.startswith("Clicked at ") and "(Save)" in result and pressed == ["Save"]
    click = desktop.inputs[-1]
    assert click["kind"] == "click" and click["control"] == "Save"
    assert click["screen"] == form.screen_point(form.controls[3].centre())


def test_find_names_a_control_off_the_picture_and_its_id_presses_it_where_it_is(turn, desktop, form, pressed):
    shot = _look(turn)
    assert "Show more" not in shot
    refused = turn.call("click", id=5)  # Its id, guessed: the model never saw it.
    assert "There's no control [5] in the latest picture or find" in refused and pressed == []

    found = turn.call("find", text="show more")
    assert re.search(r'Found 1 for "show more": \[5\] button "Show more" \(outside the picture\)', found)
    raised = len(_sent(desktop, "bring_to_front"))

    result = turn.call("click", id=5)

    assert result.startswith('Clicked "Show more" ([5], outside the picture).') and pressed == ["Show more"]
    assert desktop.inputs[-1] == {"kind": "click", "token": True, "window_id": form.window_id,
                                  "control": "Show more", "delivery": None}
    assert desktop.pointer is None and len(_sent(desktop, "bring_to_front")) == raised  # No pointer, no raise.


def test_type_by_id_sets_a_fields_text_and_a_field_without_a_value_is_clicked_and_typed_into(turn, desktop, form):
    listed = ids(_look(turn))

    set_result = turn.call("type", id=listed["Name"], text="Ada Example")
    typed_result = turn.call("type", id=listed["Comment"], text="Leave at the door")

    assert set_result.startswith('Set "Name" to 11 characters.') and form.controls[0].value == "Ada Example"
    assert typed_result.startswith("Clicked at ") and "Typed 17 characters." in typed_result
    assert form.controls[1].value == "Leave at the door"
    assert len(_sent(desktop, "set_value")) == 2 and desktop.typed == [(form.window_id, "Leave at the door")]


def test_a_newline_typed_by_id_is_typed_not_set_so_its_enter_still_happens(turn, desktop, form):
    listed = ids(_look(turn))

    turn.call("type", id=listed["Name"], text="Ada\n")

    assert _sent(desktop, "set_value") == [] and desktop.typed == [(form.window_id, "Ada\n")]


def test_a_password_field_cua_marks_is_never_typed_into_by_id_or_after_a_click(turn, desktop, form):
    listed = ids(_look(turn))

    by_id = turn.call("type", id=listed["Field 2"], text="hunter2")
    turn.call("click", id=listed["Field 2"])
    after_click = turn.call("type", text="hunter2")

    for refused in (by_id, after_click):
        assert refused.startswith("Blocked: That's a password field.")
    assert _sent(desktop, "set_value") == [] and desktop.typed == []
    assert form.controls[2].value == ""


def test_a_pay_button_pressed_by_id_asks_first_and_a_no_presses_nothing(turn, desktop, form, pressed):
    listed = ids(_look(turn))
    turn.mode, turn.answers = "approve", [False]
    clicks = len(_sent(desktop, "click"))

    refused = turn.call("click", id=listed["Pay £60"])

    assert questions_asked(turn) and "Pay £60" in turn.asked[0]["description"]
    assert refused.startswith("Approval: asked; denied by you") and pressed == []
    assert len(_sent(desktop, "click")) == clicks


def test_an_id_the_window_has_changed_under_is_refused_and_nothing_is_pressed(turn, desktop, form, pressed):
    _look(turn)
    turn.call("find", text="Show more")
    desktop.windows[0].controls[5].label = "Load all"
    desktop.seen_changed(form.window_id)  # Cua's own read saw it.

    refused = turn.call("click", id=5)

    assert refused.startswith("Error") and "The window changed since the picture that id came from" in refused
    assert pressed == []


def test_find_then_clicks_by_id_land_on_the_controls_in_one_step(turn, desktop, form, pressed):
    # T28 (23 Dec): after a find, Cua 0.64 on Windows had no picture of the window to map a point by, and refused
    # every click at one until the model took another screenshot.
    _look(turn)
    found = ids(turn.call("find", text="Save|Show more"))

    done = turn.call("steps", steps=[{"action": "click", "id": found["Save"]},
                                     {"action": "click", "id": found["Show more"]}])

    assert "Step 1: Clicked at " in done and "Step 2: Clicked \"Show more\"" in done and "Error" not in done
    assert pressed == ["Save", "Show more"]
    assert [step["control"] for step in desktop.inputs] == ["Save", "Show more"]


def test_a_click_cua_has_no_picture_to_aim_by_clicks_nothing_and_says_so_plainly(turn, desktop, form, pressed):
    listed = ids(_look(turn))
    desktop.no_frame.add(form.window_id)  # Another read of the window without a picture, as Cua keeps it.

    refused = turn.call("click", id=listed["Save"])

    assert refused.startswith("Error") and "picture of Forms is out of date, so nothing was done" in refused
    assert "Take a screenshot" in refused and "get_window_state" not in refused and "screenshot frame" not in refused
    assert pressed == [] and desktop.inputs == []


def test_steps_by_id_type_then_save_and_a_later_steps_id_that_moved_is_refused(turn, desktop, form, pressed):
    listed = ids(_look(turn))

    done = turn.call("steps", steps=[{"action": "type", "id": listed["Name"], "text": "Ada"},
                                     {"action": "click", "id": listed["Save"]}])

    assert "Step 1: Set \"Name\"" in done and "Step 2: Clicked at " in done and pressed == ["Save"]

    listed = ids(turn.call("screenshot"))
    form.controls[0].on_click = lambda desktop, window: window.controls.insert(
        0, FakeControl("Text", "Saved a moment ago", (20, 20, 300, 20)))
    moved = turn.call("steps", steps=[{"action": "click", "id": listed["Name"]},
                                      {"action": "click", "id": listed["Save"]}])

    assert "Step 2: " in moved and "isn't the control it was in the picture before these steps" in moved
    assert pressed == ["Save"]


def test_zoom_shows_part_of_the_window_closer_with_secret_fields_still_covered(turn, desktop, form):
    from langchain_core.messages import AIMessage, ToolMessage
    from PIL import Image

    from row_bot.browser import model_view

    _look(turn)

    said = turn.call("zoom", x=20, y=140, to_x=120, to_y=170)

    assert said.startswith("A closer look at 20,140 to 120,170 of the latest picture.")
    messages = [AIMessage(content="", tool_calls=[{"id": "call-1", "name": "computer", "args": {}}]),
                ToolMessage(content=said, tool_call_id="call-1")]
    _caption, picture = model_view.with_page_picture(messages, "chat-1", model="openai/gpt-test")[-1].content
    data = base64.b64decode(picture["image_url"]["url"].split(",", 1)[1])
    with Image.open(io.BytesIO(data)) as image:
        assert image.size == (200, 60)  # Twice its size on the screen.
        red, green, blue = image.convert("RGB").getpixel((100, 30))
    assert abs(red - 96) < 24 and abs(green - 104) < 24 and abs(blue - 116) < 24  # Covered, not the field's red.


def test_setting_a_settings_field_by_id_asks_first_as_typing_there_does(turn, desktop):
    desktop.windows = [FakeWindow(9002_0001, 9102, "SystemSettings.exe", "Settings", (0, 0, 800, 600), controls=[
        FakeControl("Edit", "Device name", (20, 60, 300, 30), value="DESK-1")])]
    desktop.apps = {9002_0001: "Settings"}
    turn.mode = "full"
    listed = ids(turn.call("screenshot", app="Settings"))
    turn.mode, turn.answers = "approve", [False]

    refused = turn.call("type", id=listed["Device name"], text="DESK-2")

    assert questions_asked(turn) == ["Change a setting in Settings?"]
    assert refused.startswith("Approval: asked; denied by you")
    assert _sent(desktop, "set_value") == [] and desktop.windows[0].controls[0].value == "DESK-1"


def test_a_message_typed_by_id_into_a_chat_asks_first_as_a_send(turn, desktop):
    desktop.windows = [FakeWindow(9003_0001, 9103, "slack.exe", "general - Slack", (0, 0, 800, 600), controls=[
        FakeControl("Edit", "Message #general", (20, 500, 600, 40))])]
    desktop.apps = {9003_0001: "Slack"}
    turn.mode = "full"
    listed = ids(turn.call("screenshot", app="Slack"))
    turn.mode, turn.answers = "approve", [False]

    refused = turn.call("type", id=listed["Message #general"], text="Lunch at 1?\n")

    assert questions_asked(turn) == ["Send from Slack?"]
    assert refused.startswith("Approval: asked; denied by you")
    assert _sent(desktop, "set_value") == [] and desktop.typed == []


def test_a_yes_to_a_chat_message_by_id_sends_it_once_with_one_card(turn, desktop):
    desktop.windows = [FakeWindow(9003_0001, 9103, "slack.exe", "general - Slack", (0, 0, 800, 600), controls=[
        FakeControl("Edit", "Message #general", (20, 500, 600, 40))])]
    desktop.apps = {9003_0001: "Slack"}
    turn.mode = "full"
    listed = ids(turn.call("screenshot", app="Slack"))
    turn.mode, turn.answers = "approve", [True]

    done = turn.call("type", id=listed["Message #general"], text="Lunch at 1?\n")

    assert questions_asked(turn) == ["Send from Slack?"]
    assert done.startswith("Clicked at ") and "Typed 12 characters." in done
    assert desktop.typed == [(9103, "Lunch at 1?\n")]
