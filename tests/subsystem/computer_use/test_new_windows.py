"""Menus, dialogs and closing windows on Windows (CU-WP1): what K3 and R24 struggled with.

On Windows a menu, its submenu and the Save As dialog are windows of their own. In K3 (15 Dec) the
picture stayed on Paint's canvas after File was clicked, the File name box never made the controls list,
and the Save that worked and the Close that worked both came back as errors: 31 tool calls, 7 "failed".
"""

from __future__ import annotations

import re

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn

pytestmark = [pytest.mark.subsystem]

_CONTROL = re.compile(r'(?:^|; )([a-z ]+) "([^"]+)" (\d+),(\d+)')


def controls(result: str) -> dict[str, tuple[int, int]]:
    line = next(line for line in result.splitlines() if line.startswith("Controls: "))
    return {label: (int(x), int(y)) for _role, label, x, y in _CONTROL.findall(line[len("Controls: "):])}


def click(turn: Turn, result: str, label: str) -> str:
    x, y = controls(result)[label]
    return turn.call("click", x=x, y=y)


def save_as_dialog(desktop: FakeDesktop) -> FakeWindow:
    """Windows' own Save As: a long folder list above the File name box."""

    files = [FakeControl("ListItem", f"Picture {index}.png", (220 + (index % 6) * 110, 90 + (index // 6) * 40, 100, 30))
             for index in range(48)]
    return FakeWindow(
        pid=5001, window_id=5103, process="mspaint.exe", title="Save as", bounds=(200, 150, 900, 600),
        controls=[
            *files,
            FakeControl("Edit", "File name:", (120, 480, 600, 30)),
            FakeControl("Button", "Save", (640, 540, 110, 34),
                        on_click=lambda desk, _window: desk.close_window(5103)),
            FakeControl("Button", "Cancel", (760, 540, 110, 34)),
        ])


def paint(desktop: FakeDesktop) -> FakeWindow:
    def file_menu(desk: FakeDesktop, _window: FakeWindow) -> None:
        def save_as(menu_desk: FakeDesktop, _menu: FakeWindow) -> None:
            menu_desk.close_window(5102)
            menu_desk.open_window(save_as_dialog(menu_desk))

        desk.open_window(FakeWindow(
            pid=5001, window_id=5102, process="mspaint.exe", title="Pop-upHost", bounds=(110, 150, 420, 640),
            controls=[FakeControl("MenuItem", "New", (10, 20, 400, 40)),
                      FakeControl("MenuItem", "Save", (10, 200, 400, 40)),
                      FakeControl("MenuItem", "Save as", (10, 250, 400, 40), on_click=save_as)]))

    return FakeWindow(
        pid=5001, window_id=5101, process="mspaint.exe", title="Untitled - Paint", bounds=(100, 100, 1000, 700),
        controls=[FakeControl("MenuItem", "File", (10, 30, 40, 24), on_click=file_menu),
                  FakeControl("Button", "Save", (100, 30, 40, 24)),
                  FakeControl("Button", "Close", (958, 0, 36, 28),
                              on_click=lambda desk, _window: desk.close_window(5101))])


@pytest.fixture
def painting(turn: Turn, desktop: FakeDesktop) -> str:
    desktop.apps[5001] = "Paint"
    desktop.open_window(paint(desktop))
    turn.mode = "full"
    return turn.call("screenshot", app="Paint")


def test_k3_a_menu_and_the_save_as_dialog_it_opens_are_followed_and_a_save_that_worked_isnt_an_error(
        turn, desktop, painting):
    from langchain_core.messages import AIMessage, ToolMessage

    from row_bot.browser import model_view

    menu = click(turn, painting, "File")
    assert 'A new Paint window opened: "Pop-upHost"' in menu
    assert "Save as" in controls(menu)  # The picture and the controls are the menu's, not the canvas's.

    dialog = click(turn, menu, "Save as")
    assert 'A new Paint window opened: "Save as"' in dialog
    box = controls(dialog)["File name:"]  # Listed first, though 48 files come before it on screen.
    assert f"A Save dialog: click the File name box at {box[0]},{box[1]}, type the full path" in dialog

    turn.call("click", x=box[0], y=box[1])
    turn.call("type", text="D:\\scratch\\k3-save-test.png")
    saved = click(turn, turn.call("screenshot"), "Save")
    assert saved.startswith('Clicked at ') and 'The "Save as" window closed; this is "Untitled" now.' in saved

    closed = click(turn, saved, "Close")
    assert closed.endswith('The "Untitled" window closed; no Paint window is open now.')
    messages = [AIMessage(content="", tool_calls=[{"id": "call-9", "name": "computer", "args": {}}]),
                ToolMessage(content=closed, tool_call_id="call-9")]
    assert model_view.with_page_picture(messages, "chat-1", model="openai/gpt-test") == messages  # No picture left.
    for result in (menu, dialog, saved, closed):
        assert "Error" not in result


def test_a_close_that_windows_reports_as_refused_but_that_closed_the_window_is_what_it_did(
        turn, desktop, painting):
    desktop.refused_after_input = True

    closed = click(turn, painting, "Close")

    assert closed.startswith("Clicked at ") and "no Paint window is open now." in closed


def test_a_refused_click_on_a_window_still_open_says_nothing_was_done(turn, desktop, painting):
    desktop.foreground_refused = True

    refused = click(turn, painting, "File")

    assert refused.startswith("Error: ") and "bring Paint to the front, so nothing was done." in refused
    assert 5102 not in [window.window_id for window in desktop.windows]


def test_a_store_apps_host_never_hands_the_picture_to_another_apps_window(turn, desktop):
    """Calculator and Settings share ApplicationFrameHost: a Settings window that opens isn't Calculator's."""

    turn.mode = "full"
    turn.call("screenshot", app="Calculator")
    desktop.open_window(FakeWindow(pid=3101, window_id=802, process="ApplicationFrameHost.exe", title="Settings",
                                   bounds=(200, 200, 800, 600), controls=[FakeControl("Button", "Bluetooth",
                                                                                     (20, 100, 200, 40))]))

    waited = turn.call("wait", seconds=1)

    assert "new" not in waited and '"Calculator"' in waited and "Bluetooth" not in waited


def test_a_menu_that_says_save_as_isnt_a_save_dialog(turn, desktop, painting):
    menu = click(turn, painting, "File")

    assert "A Save dialog" not in menu and "A Save dialog" not in painting


def test_an_empty_pop_up_host_is_not_followed_and_actions_stay_with_the_app(turn, desktop, painting):
    # The WP1 Paint checks (17 Dec): the colour button left an 84×61 "Pop-upHost" listing no controls, and
    # following it sent the next actions to a blank box.
    paint_window = desktop.window(5101)
    paint_window.controls.append(FakeControl(
        "Button", "Edit colours", (560, 30, 40, 24),
        on_click=lambda desk, _window: desk.open_window(FakeWindow(
            pid=5001, window_id=5104, process="mspaint.exe", title="Pop-upHost", bounds=(660, 160, 84, 61),
            controls=[FakeControl("Pane", "", (0, 0, 84, 61))]))))  # One unnamed pane, as in Paint.

    result = click(turn, turn.call("screenshot"), "Edit colours")

    assert "A new" not in result and "Error" not in result
    assert {"File", "Edit colours"} <= set(controls(result))  # Still Paint's picture and controls.
    assert 'A new Paint window opened: "Pop-upHost"' in click(turn, turn.call("screenshot"), "File")


def test_an_open_dialogs_controls_come_first_however_full_the_window(turn, desktop):
    """Paint's "Save your work?" is drawn inside its window: its buttons fell behind 49 toolbar controls (T18)."""

    canvas = paint(desktop)
    canvas.controls[:0] = [FakeControl("Button", f"Toolbar button number {index}", (10 + index * 20, 10, 18, 20))
                           for index in range(45)] + [FakeControl("Button", "Save", (920, 10, 40, 20))]
    desktop.open_window(canvas)
    turn.mode = "full"
    plain = turn.call("screenshot", app="mspaint")
    assert "more" in plain.splitlines()[-1]
    canvas.controls += [FakeControl("Button", label, (300 + index * 110, 400, 100, 30), dialog=True)
                        for index, label in enumerate(("Save", "Don't save", "Cancel"))]
    listed = turn.call("screenshot")
    line = next(line for line in listed.splitlines() if line.startswith("Controls: "))
    assert [label for _role, label, _x, _y in _CONTROL.findall(line[len("Controls: "):])][:3] == [
        "Save", "Don't save", "Cancel"]
    # The dialog's own Save, not the toolbar's of the same name.
    assert controls(listed)["Save"][1] > 100


def test_apps_go_by_the_name_people_know_and_answer_to_both(turn, desktop):
    desktop.open_window(paint(desktop))
    desktop.open_window(FakeWindow(pid=6001, window_id=6101, process="acmecad.exe", title="Plan 7",
                                   bounds=(50, 50, 800, 600)))
    desktop.file_names[6001] = "Acme CAD Studio"
    listed = turn.call("list_apps")
    assert "- Paint: " in listed and "- Acme CAD Studio: " in listed and "mspaint" not in listed
    turn.answers = [True] * 2
    for name in ("Paint", "mspaint", "mspaint.exe"):
        assert "\nPaint · " in turn.call("screenshot", app=name)
    for name in ("acmecad", "Acme CAD Studio"):
        assert "\nAcme CAD Studio · " in turn.call("screenshot", app=name)
    # Asked once for each app, by the name people know.
    assert [card["question"] for card in turn.asked] == ["Let Row-Bot use Paint in this chat?",
                                                         "Let Row-Bot use Acme CAD Studio in this chat?"]


def test_a_terminal_by_any_name_still_has_its_commands_checked(turn, desktop):
    desktop.open_window(FakeWindow(pid=6002, window_id=6102, process="cmd.exe", title="Administrator",
                                   bounds=(50, 50, 800, 600), controls=[FakeControl("Document", "", (0, 0, 790, 590))]))
    turn.mode = "full"
    assert "\nCommand Prompt · " in turn.call("screenshot", app="Command Prompt")
    assert "doesn't search the person's whole user folder" in turn.call("type", text="dir /s C:\\Users")
