"""While a dialog keeps an app's window from taking input, Row-Bot's actions go to the dialog (5.6, T21).

Photos' "Add a folder" opens Windows' folder picker in Photos' own process, a moment after the click's picture.
Photos' window took no input while it waited, yet Row-Bot kept picturing and judging that window and sending its
clicks there: about 30 clicks on "Add a folder" came back "Clicked" and did nothing. Now the dialog is what is
pictured, judged and sent to; and when Row-Bot can't find the dialog, it says so and sends nothing.
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_desktop import INSET, FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_new_windows import click, controls

pytestmark = [pytest.mark.subsystem]

PHOTOS_PID, PHOTOS, PICKER = 9001_0001, 9101, 9102


def photos() -> FakeWindow:
    return FakeWindow(pid=PHOTOS_PID, window_id=PHOTOS, process="Photos.exe", title="Photos",
                      bounds=(100, 100, 1280, 700),
                      controls=[FakeControl("Button", "Add a folder", (1100, 60, 150, 30)),
                                FakeControl("Hyperlink", "Gallery", (20, 100, 140, 30))])


def picker(*, listed: bool = True) -> FakeWindow:
    """Windows' folder picker, shown by Photos' own process and owned by its window."""

    return FakeWindow(pid=PHOTOS_PID, window_id=PICKER, process="Photos.exe", title="Select folder",
                      bounds=(150, 150, 760, 480), owner=PHOTOS, listed=listed,
                      controls=[FakeControl("ListItem", "folder", (180, 120, 200, 24)),
                                FakeControl("Button", "Select folder", (500, 420, 120, 30),
                                            on_click=lambda desk, _window: desk.close_window(PICKER)),
                                FakeControl("Button", "Cancel", (630, 420, 100, 30))])


@pytest.fixture
def in_photos(turn: Turn, desktop: FakeDesktop) -> str:
    desktop.apps[PHOTOS_PID] = "Photos"
    desktop.open_window(photos())
    turn.mode = "full"
    return turn.call("screenshot", app="Photos")


def sent(desktop: FakeDesktop) -> list[dict]:
    return [item for item in desktop.inputs if item["kind"] != "move"]


def test_a_click_on_the_window_its_dialog_keeps_from_input_moves_to_the_dialog_and_sends_nothing(
        turn, desktop, in_photos):
    desktop.open_window(picker())  # It opened after the click's picture: the model still sees Photos.

    said = click(turn, in_photos, "Add a folder")

    assert said.startswith('Nothing was done for this call: Photos\'s "Select folder" window is open and waits for '
                           "an answer. The picture is of it, and your next actions go to it."), said
    assert "Clicked" not in said and sent(desktop) == []
    assert '"Select folder" · screenshot' in said and "Add a folder" not in controls(said)

    # Aimed, judged, sent and named in the dialog: its own button, and back to Photos once it closes.
    chosen = click(turn, said, "Select folder")
    assert chosen.startswith("Clicked at ") and "(Select folder)" in chosen, chosen
    assert [(item["window_id"], item["control"]) for item in sent(desktop)] == [(PICKER, "Select folder")]
    assert 'The "Select folder" window closed; this is "Photos" now.' in chosen
    assert "Add a folder" in controls(chosen)


@pytest.mark.parametrize("named", [False, True], ids=["screenshot", "screenshot of the app by name"])
def test_a_look_at_the_window_while_its_dialog_waits_is_a_picture_of_the_dialog(turn, desktop, in_photos, named):
    desktop.open_window(picker())

    looked = turn.call("screenshot", **({"app": "Photos"} if named else {}))

    assert looked.startswith('Took a screenshot.\nPhotos · "Select folder"'), looked
    if not named:  # By name, the app's window in front is the dialog itself.
        assert 'Photos\'s "Select folder" window is open and waits for an answer, so this picture is of it' in looked
    assert set(controls(looked)) == {"folder", "Select folder", "Cancel"}
    click(turn, looked, "folder")
    assert [item["window_id"] for item in sent(desktop)] == [PICKER]


def test_a_dialog_row_bot_cant_find_gets_a_plain_refusal_and_nothing_is_sent(turn, desktop, in_photos):
    desktop.open_window(picker(listed=False))  # Cua's window list leaves it out.

    for result in (click(turn, in_photos, "Add a folder"), turn.call("key", keys="enter"),
                   turn.call("type", text="folder")):
        assert result.startswith("Error: Photos is waiting for another of its windows (a dialog) to be answered, "
                                 "so it takes no clicks or keys now and nothing was done in Photos."), result
        assert "Clicked" not in result
    assert sent(desktop) == [] and desktop.typed == []


def test_a_click_that_lands_in_the_dialog_over_the_window_still_goes(turn, desktop, in_photos):
    """Unlisted, the dialog still lies over Photos' window: a point on it is the dialog's, judged by its controls."""

    dialog = picker(listed=False)
    desktop.open_window(dialog)
    screen = dialog.screen_point(dialog.control("Select folder").centre())
    x, y = screen[0] - 100 - INSET, screen[1] - 100 - INSET  # Where it is in Photos' picture.

    said = turn.call("click", x=x, y=y)

    assert said.startswith("Clicked at ") and "(Select folder)" in said, said
    assert [(item["window_id"], item["control"]) for item in sent(desktop)] == [(PICKER, "Select folder")]


def test_a_window_of_the_apps_own_that_doesnt_block_it_leaves_the_actions_where_they_are(turn, desktop, in_photos):
    """A modeless window of the app's (a Find box): the app's window still takes input, and keeps the actions."""

    desktop.open_window(FakeWindow(pid=PHOTOS_PID, window_id=9103, process="Photos.exe", title="Info",
                                   bounds=(900, 150, 300, 300), light_dismiss=False,
                                   controls=[FakeControl("Text", "Taken 23 Dec", (10, 40, 200, 24))]))

    said = click(turn, in_photos, "Gallery")

    assert said.startswith("Clicked at ") and "(Gallery)" in said, said
