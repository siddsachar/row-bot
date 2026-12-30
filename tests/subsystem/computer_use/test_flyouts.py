"""An app's own flyout stays open while Row-Bot works in it (5.6 S16).

Paint's colour picker closed the moment Row-Bot brought Paint's window to the front, or Cua's input made it the
one in front first, so the model opened it again and again (most of 797 s and 470 s in #1473's runs). Row-Bot
now leaves a window in front alone when it is in front already or a window of its own is, and a click inside
that window, or a key while it is open, goes in as real input, which makes no window the one in front.
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn

pytestmark = [pytest.mark.subsystem]

PAINT, PICKER = 7101, 7102


def _picker(desktop: FakeDesktop) -> FakeWindow:
    """Paint's colour picker: a popup of Paint's window that Cua doesn't list, closed by anything else coming
    to the front. Picking a colour closes it and shows the colour in Paint."""

    picker = FakeWindow(pid=7001_0001, window_id=PICKER, process="mspaint.exe", title="", bounds=(160, 180, 300, 120),
                        owner=PAINT, light_dismiss=True, listed=False,
                        controls=[FakeControl("Button", "Red", (20, 20, 60, 40)),
                                  FakeControl("Button", "Blue", (100, 20, 60, 40))])

    def pick(desk: FakeDesktop, _window: FakeWindow) -> None:
        desk.window(PAINT).controls.append(FakeControl("Text", "Colour 1: red", (600, 40, 140, 30)))
        desk.close_window(PICKER)

    picker.controls[0].on_click = pick
    return picker


@pytest.fixture
def paint(turn: Turn, desktop: FakeDesktop) -> FakeWindow:
    window = FakeWindow(pid=7001_0001, window_id=PAINT, process="mspaint.exe", title="Untitled - Paint",
                        bounds=(100, 100, 900, 700),
                        controls=[FakeControl("Button", "Colours", (20, 40, 100, 30)),
                                  FakeControl("Pane", "Canvas", (20, 400, 800, 250))])
    window.controls[0].on_click = lambda desk, _paint: desk.open_window(_picker(desk))
    desktop.apps[7001_0001] = "Paint"
    desktop.open_window(window)
    turn.mode = "full"
    turn.call("screenshot", app="Paint")
    return window


def _at(paint: FakeWindow, picker: FakeWindow, label: str) -> tuple[int, int]:
    """Where a control of the picker is in Paint's picture, as the model finds it there."""

    local = paint.local_point(picker.screen_point(picker.control(label).centre()))
    return round(local[0]), round(local[1])


def _open(turn: Turn, desktop: FakeDesktop, paint: FakeWindow) -> FakeWindow:
    x, y = paint.control("Colours").centre()
    turn.call("click", x=x, y=y)
    assert desktop.front == PICKER
    return desktop.window(PICKER)


def test_the_picker_stays_open_through_a_picture_and_the_click_inside_it_picks_the_colour(turn, desktop, paint):
    picker = _open(turn, desktop, paint)
    raised = len([name for name, _arguments in desktop.calls if name == "bring_to_front"])

    turn.call("screenshot")
    assert desktop.front == PICKER  # Still open: Paint wasn't brought to the front for the picture.

    x, y = _at(paint, picker, "Red")
    result = turn.call("click", x=x, y=y)

    assert desktop.inputs[-1] == {"kind": "click", "screen": picker.screen_point(picker.control("Red").centre()),
                                  "window_id": PICKER, "control": "Red", "delivery": "real"}
    assert "Colour 1: red" in result
    assert len([name for name, _arguments in desktop.calls if name == "bring_to_front"]) == raised


def test_a_key_while_the_picker_is_open_goes_to_it_and_leaves_it_open(turn, desktop, paint):
    _open(turn, desktop, paint)

    turn.call("key", keys="right")

    assert desktop.inputs[-1] == {"kind": "key", "keys": ["right"], "window_id": PICKER, "delivery": "real"}
    assert desktop.front == PICKER


def test_a_click_outside_the_picker_goes_to_paint_as_before_and_the_picker_closes(turn, desktop, paint):
    _open(turn, desktop, paint)
    x, y = paint.control("Canvas").centre()

    turn.call("click", x=x, y=y)

    assert desktop.inputs[-1]["window_id"] == PAINT and desktop.inputs[-1]["delivery"] == "foreground"
    assert PICKER not in [window.window_id for window in desktop.windows]


def test_another_apps_window_in_front_is_still_raised_over_and_a_refusal_still_stops_the_input(turn, desktop, paint):
    desktop.front = 701  # Notepad: not Paint's, and not a window of Paint's.
    desktop.foreground_refused = True
    before = len(desktop.inputs)
    x, y = paint.control("Canvas").centre()

    result = turn.call("click", x=x, y=y)

    assert result.startswith("Error: ") and "bring Paint to the front, so nothing was done." in result
    assert len(desktop.inputs) == before
