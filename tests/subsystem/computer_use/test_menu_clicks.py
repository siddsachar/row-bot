"""A click in a menu Row-Bot followed goes through (5.6 S17).

In #1473's run 3 a click on an item of Paint's open File menu was refused twice: "Windows didn't let Row-Bot
bring mspaint.exe to the front". Windows never makes a popup menu the window in front, and it needn't: its app
already is. Row-Bot now sends a click inside a menu of the app in front, and a key for it, as real input with no
foreground request; a menu of an app in the background brings that app's window forward first.
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_new_windows import click, controls

pytestmark = [pytest.mark.subsystem]

PAINT, MENU = 5201, 5202


def _paint() -> FakeWindow:
    def file_menu(desk: FakeDesktop, _window: FakeWindow) -> None:
        def save_as(menu_desk: FakeDesktop, _menu: FakeWindow) -> None:
            menu_desk.close_window(MENU)
            menu_desk.window(PAINT).controls.append(FakeControl("Text", "Saving as…", (400, 300, 200, 30)))

        desk.open_window(FakeWindow(
            pid=5301_0001, window_id=MENU, process="mspaint.exe", title="Pop-upHost", bounds=(110, 150, 420, 400),
            owner=PAINT, popup=True,
            controls=[FakeControl("MenuItem", "New", (10, 20, 400, 40)),
                      FakeControl("MenuItem", "Save as", (10, 250, 400, 40), on_click=save_as)]))

    return FakeWindow(pid=5301_0001, window_id=PAINT, process="mspaint.exe", title="Untitled - Paint",
                      bounds=(100, 100, 1000, 700),
                      controls=[FakeControl("MenuItem", "File", (10, 30, 40, 24), on_click=file_menu)])


@pytest.fixture
def menu(turn: Turn, desktop: FakeDesktop) -> str:
    """Paint with its File menu open, and Row-Bot following the menu."""

    desktop.apps[5301_0001] = "Paint"
    desktop.open_window(_paint())
    turn.mode = "full"
    opened = click(turn, turn.call("screenshot", app="Paint"), "File")
    assert 'A new Paint window opened: "Pop-upHost"' in opened and desktop.front == PAINT
    return opened


def _asked_for(desktop: FakeDesktop, start: int, window_id: int) -> list[str]:
    """Cua calls since *start* that ask Windows to make *window_id* the window in front."""

    return [name for name, arguments in desktop.calls[start:] if arguments.get("window_id") == window_id
            and (name == "bring_to_front" or arguments.get("delivery_mode") == "foreground")]


def test_a_click_in_a_followed_menu_of_the_app_in_front_goes_through_without_asking_for_the_foreground(
        turn, desktop, menu):
    start = len(desktop.calls)

    saved = click(turn, menu, "Save as")

    assert not saved.startswith("Error: ")
    assert desktop.inputs[-1]["window_id"] == MENU and desktop.inputs[-1]["control"] == "Save as"
    assert desktop.inputs[-1]["delivery"] == "real"
    assert _asked_for(desktop, start, MENU) == []
    assert MENU not in [window.window_id for window in desktop.windows]


def test_a_key_for_a_followed_menu_goes_to_the_app_in_front(turn, desktop, menu):
    turn.call("key", keys="down")

    assert desktop.inputs[-1] == {"kind": "key", "keys": ["down"], "window_id": PAINT, "delivery": "real"}


def test_a_click_in_a_menu_of_an_app_in_the_background_brings_its_window_forward_first(turn, desktop, menu):
    desktop.front = 701  # The person went to Notepad; Paint's menu is still listed.
    start = len(desktop.calls)

    click(turn, menu, "Save as")

    assert ("bring_to_front", PAINT) in [(name, arguments.get("window_id"))
                                         for name, arguments in desktop.calls[start:]]
    assert _asked_for(desktop, start, MENU) == []
    assert desktop.inputs[-1]["window_id"] == MENU and desktop.inputs[-1]["delivery"] == "real"


def test_a_refusal_with_another_app_in_front_is_still_an_error_and_nothing_is_sent(turn, desktop, menu):
    desktop.front = 701
    desktop.foreground_refused = True
    before = len(desktop.inputs)
    x, y = controls(menu)["Save as"]

    refused = turn.call("click", x=x, y=y)

    assert refused.startswith("Error: ") and "to the front, so nothing was done." in refused
    assert len(desktop.inputs) == before
