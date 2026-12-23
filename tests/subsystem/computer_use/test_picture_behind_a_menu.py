"""A picture Cua can't take while something lies over the app's window (5.6, 23 Dec).

Paint, qwen3.8:27b, Cua 0.64.4: after a click opened one of Paint's menus, every read of Paint's window came back
without a picture for six steps, and the model, told only "make sure it's not minimized", was blind until a key it
happened to press closed the menu. When Windows' own capture fails, Cua crops the screen instead, and refuses the
crop while another window lies over the app's. Row-Bot now pictures the app's own window in front, reads once more
when nothing of the app's is there, and otherwise says what's wrong: Escape only for a menu or popup, never for a
dialog, which may hold what the person typed. Cua's reason goes to the log as a kind, never its words.
"""

from __future__ import annotations

import logging

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_new_windows import click, controls

pytestmark = [pytest.mark.subsystem]

PAINT, MENU = 5101, 5105


def _menu(*, listed: bool = True) -> FakeWindow:
    """Paint's flyout menu: a popup over Paint's window, never the window in front."""

    return FakeWindow(pid=5001, window_id=MENU, process="mspaint.exe", title="Pop-upHost" if listed else "",
                      bounds=(100, 100, 600, 500), popup=True, listed=listed,
                      controls=[FakeControl("MenuItem", "PNG picture", (10, 10, 300, 40)),
                                FakeControl("MenuItem", "JPEG picture", (10, 60, 300, 40))])


@pytest.fixture
def painting(turn: Turn, desktop: FakeDesktop) -> str:
    """Paint, whose window Windows' own capture can't picture, in front and chosen."""

    paint = FakeWindow(
        pid=5001, window_id=PAINT, process="mspaint.exe", title="Untitled - Paint", bounds=(100, 100, 1000, 700),
        wgc_fails=True,
        controls=[FakeControl("MenuItem", "File", (10, 30, 40, 24))],
        on_keys={"escape": lambda desk, _window: MENU in [item.window_id for item in desk.windows]
                 and desk.close_window(MENU)})
    desktop.apps[5001] = "Paint"
    desktop.open_window(paint)
    turn.mode = "full"
    result = turn.call("screenshot", app="Paint")
    assert result.startswith("Took a screenshot.")
    return result


def _steps(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records
            if record.name == "row_bot.computer_use.service" and record.getMessage().startswith("computer step")]


def test_paints_menu_in_front_is_pictured_instead_and_the_next_click_goes_to_it(turn, desktop, painting, caplog):
    caplog.set_level(logging.INFO, logger="row_bot.computer_use.service")
    desktop.open_window(_menu())  # Paint opened its menu.

    result = turn.call("screenshot")

    assert result.startswith("Took a screenshot.\nPaint · \"Pop-upHost\"")
    assert "Paint has a menu or popup open in front of its window" in result
    assert {"PNG picture", "JPEG picture"} <= set(controls(result))
    step = _steps(caplog)[-1]
    assert "no picture (covered)" in step and "pictured the window in front" in step
    assert "Untitled - Paint" not in step and "Pop-upHost" not in step

    click(turn, result, "PNG picture")

    assert desktop.inputs[-1]["window_id"] == MENU and desktop.inputs[-1]["control"] == "PNG picture"


def test_a_menu_cua_cant_list_gets_escape_and_after_it_paint_is_pictured_again(turn, desktop, painting):
    """The live shape: the click happened, the menu is open over Paint, and nothing of it can be pictured."""

    desktop.window(PAINT).control("File").on_click = lambda desk, _paint: desk.open_window(_menu(listed=False))

    clicked = click(turn, painting, "File")

    assert clicked.startswith("Error: Clicked at ") and "(File). But then: " in clicked
    assert "a menu or popup of it is open in front of its window" in clicked
    assert "Press Escape once" in clicked and "not minimized" not in clicked

    pressed = turn.call("key", keys="escape")

    assert MENU not in [window.window_id for window in desktop.windows]
    assert not pressed.startswith("Error") and "File" in controls(pressed)


def test_a_window_over_paint_for_a_moment_costs_one_more_read_not_a_step(turn, desktop, painting, caplog):
    """Another app's notice lies over Paint as the picture is taken, and is gone a moment later."""

    caplog.set_level(logging.INFO, logger="row_bot.computer_use.service")
    desktop.overlays.append((7001, 6001, (100, 100, 1000, 700)))
    read = desktop._get_window_state

    def read_then_clear(args):
        answer = read(args)
        desktop.overlays.clear()
        return answer

    desktop._get_window_state = read_then_clear

    result = turn.call("screenshot")

    assert result.startswith("Took a screenshot.\nPaint · \"Untitled - Paint\"") and "File" in controls(result)
    assert "in front of its window" not in result
    assert "no picture (covered)" in _steps(caplog)[-1]


def test_another_apps_window_over_paint_is_never_answered_with_escape(turn, desktop, painting):
    desktop.bring_forward(701)  # The person brought Notepad up over Paint.

    result = turn.call("screenshot")

    assert result.startswith("Error: Row-Bot couldn't take a picture of Paint. Another window may be in front of it.")
    assert "Escape" not in result and 'Take a screenshot with app="Paint"' in result

    assert turn.call("screenshot", app="Paint").startswith("Took a screenshot.\nPaint · \"Untitled - Paint\"")


def test_paints_own_dialog_in_front_is_pictured_and_escape_is_never_suggested(turn, desktop, painting):
    """A dialog may hold what the person typed (a Save As name): it's pictured, never closed with Escape."""

    desktop.open_window(FakeWindow(pid=5001, window_id=5103, process="mspaint.exe", title="Save as",
                                   bounds=(100, 100, 800, 600), owner=PAINT,
                                   controls=[FakeControl("Edit", "File name:", (120, 480, 500, 30))]))

    result = turn.call("screenshot")

    assert result.startswith("Took a screenshot.\nPaint · \"Save as\"") and "File name:" in controls(result)
    assert "Paint has a window open in front of its window" in result and "Escape" not in result
