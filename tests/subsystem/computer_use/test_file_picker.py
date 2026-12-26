"""Windows' own file picker is the app's dialog, not another app (5.6, T23).

Media Player's "Open file(s)" shows the system's file picker, "File Picker UI Host", in a process of its own
(PickerHost.exe). Row-Bot didn't picture it after the click, refused a click over it as "another window ... ask
the person to move it", and the model then asked for it by name and got a new-app card. The picker belongs to the
app's window (or took the front from it with Row-Bot's own click): it is pictured, used and closed as the app's own
dialog, with no card of its own.
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_new_windows import click, controls

pytestmark = [pytest.mark.subsystem]

PLAYER, PICKER, NOTEPAD = 6101, 6202, 701


def picker(owner: int) -> FakeWindow:
    return FakeWindow(
        pid=6201_0001, window_id=PICKER, process="PickerHost.exe", title="Open", bounds=(200, 150, 800, 500), owner=owner,
        controls=[FakeControl("Edit", "File name:", (100, 400, 400, 30)),
                  FakeControl("Button", "Open", (520, 440, 100, 34),
                              on_click=lambda desk, _window: desk.close_window(PICKER))])


def player(owner: int | None) -> FakeWindow:
    def open_files(desk: FakeDesktop, _window: FakeWindow) -> None:
        desk.open_window(picker(PLAYER if owner is None else owner))

    return FakeWindow(pid=6001_0001, window_id=PLAYER, process="Microsoft.Media.Player.exe", title="Media Player",
                      bounds=(100, 100, 1000, 700),
                      controls=[FakeControl("Button", "Open file(s)", (20, 60, 160, 40), on_click=open_files),
                                FakeControl("Button", "Play", (20, 600, 100, 40))])


def in_player(turn: Turn, desktop: FakeDesktop, owner: int | None) -> str:
    desktop.apps.update({6001_0001: "Media Player", 6201_0001: "File Picker UI Host"})
    desktop.open_window(player(owner))
    turn.mode, turn.answers = "approve", [True]
    shot = turn.call("screenshot", app="Media Player")
    assert [card["args"]["app"] for card in turn.asked] == ["Media Player"]
    return shot


@pytest.mark.parametrize("owner", [None, 0], ids=["owned-by-the-app", "took-the-front"])
def test_the_apps_file_picker_is_pictured_used_and_closed_as_its_own_dialog_with_no_card(turn, desktop, owner):
    shot = in_player(turn, desktop, owner)

    opened = click(turn, shot, "Open file(s)")

    assert 'A new Media Player window opened: "Open". The picture is of it' in opened, opened
    assert "File name:" in controls(opened)
    typed_in = click(turn, opened, "File name:")
    assert not typed_in.startswith("Error"), typed_in
    assert desktop.inputs[-1]["window_id"] == PICKER and desktop.inputs[-1]["control"] == "File name:"
    closed = click(turn, opened, "Open")
    assert 'The "Open" window closed; this is "Media Player" now.' in closed, closed
    assert "Play" in controls(closed)
    assert len(turn.asked) == 1  # Only Media Player's own card.


def test_a_click_on_the_app_while_its_picker_waits_goes_nowhere_and_the_picture_moves_to_the_picker(turn, desktop):
    shot = in_player(turn, desktop, None)
    desktop.open_window(picker(PLAYER))  # It opens after the picture (the app was slow to show it).
    sent = len(desktop.inputs)

    said = click(turn, shot, "Play")

    assert said.startswith('Nothing was done for this call: Media Player\'s "Open" window is open and waits'), said
    assert "File name:" in controls(said) and len(desktop.inputs) == sent
    assert turn.call("screenshot", app="Open").startswith("Took a screenshot.")  # The app's: no card of its own.
    assert len(turn.asked) == 1


def test_a_look_at_the_app_while_its_picker_waits_is_a_picture_of_the_picker(turn, desktop):
    shot = in_player(turn, desktop, None)
    click(turn, shot, "Open file(s)")

    looked = turn.call("screenshot", app="Media Player")  # The model looks at the app again.

    assert 'Media Player\'s "Open" window is open and waits for an answer, so this picture is of it' in looked
    assert "File name:" in controls(looked) and "Play" not in controls(looked)
    assert len(turn.asked) == 1


def test_a_picker_that_belongs_to_another_app_is_that_apps_and_asks_first(turn, desktop):
    shot = in_player(turn, desktop, NOTEPAD)  # The picker that opens is Notepad's, not the player's.
    opened = click(turn, shot, "Open file(s)")
    assert 'window opened: "Open"' not in opened
    turn.answers = [False]

    said = turn.call("screenshot", app="Open")

    assert [card["args"]["app"] for card in turn.asked][-1] == "File Picker UI Host"
    assert "The person said no: Row-Bot won't use File Picker UI Host." in said
