"""menu (5.6 S5): a command from the app's menu bar by its items, "File > Export > PDF".

Cua's ``invoke_menu`` presses each item of the window Row-Bot works in, and refuses a missing, doubled or greyed
item. The command is judged as a click on it is: Delete, Send and the like ask first. The Mac's Apple menu is
never used, and Paste is refused in a terminal as Ctrl+V is.
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.test_task_suite import questions_asked

pytestmark = [pytest.mark.subsystem]

EDITOR, TERMINAL = 6201, 6202


def _editor(desktop: FakeDesktop) -> FakeWindow:
    def export(desk: FakeDesktop, window: FakeWindow) -> None:
        window.title = "Report.pdf - Editor"

    window = FakeWindow(6200_0001, EDITOR, "editor.exe", "Report - Editor", (100, 100, 900, 600), controls=[
        FakeControl("Edit", "Document", (10, 60, 860, 480), value="Quarterly report")], menu={
        "File > Export > PDF": export,
        "File > Export > Web page": None,  # Greyed out.
        "Edit > Delete": lambda _desk, _window: None,
        "Edit > Paste": lambda _desk, _window: None,
    })
    desktop.windows = [window]
    desktop.apps = {6200_0001: "Editor"}
    return window


def _menus(desktop: FakeDesktop) -> list[list[str]]:
    return [entry["path"] for entry in desktop.inputs if entry["kind"] == "menu"]


def test_menu_chooses_the_command_by_its_items(turn, desktop):
    _editor(desktop)
    turn.mode = "full"
    turn.call("screenshot", app="Editor")

    said = turn.call("menu", path="File > Export > PDF")

    assert said.startswith("Chose File > Export > PDF from Editor's menu.")
    assert _menus(desktop) == [["File", "Export", "PDF"]]
    assert desktop.window(EDITOR).title == "Report.pdf - Editor"


@pytest.mark.parametrize("path", ["File > Export > Web page", "File > Print"], ids=["greyed out", "missing"])
def test_a_greyed_or_missing_item_does_nothing_and_says_so(turn, desktop, path):
    _editor(desktop)
    turn.mode = "full"
    turn.call("screenshot", app="Editor")

    said = turn.call("menu", path=path)

    assert said.startswith(f"Error: Editor's menu has no {path} that can be chosen now")
    assert 'Items there: "Export", "Delete", "Paste"' in said  # What Cua lists: the model's next try.
    assert _menus(desktop) == []


def test_a_delete_command_asks_first_like_its_button(turn, desktop):
    _editor(desktop)
    turn.mode, turn.answers = "approve", [True, False]
    turn.call("screenshot", app="Editor")

    said = turn.call("menu", path="Edit > Delete")

    assert questions_asked(turn)[1:] == ["Delete in Editor?"]
    assert _menus(desktop) == [] and "did not run" in said


@pytest.mark.parametrize("path", ["Apple > Shut Down…", "\uf8ff > Log Out", " > Save", "File >  > PDF", ""])
def test_the_apple_menu_and_a_malformed_path_are_refused_before_any_input(turn, desktop, path):
    _editor(desktop)
    turn.mode = "full"
    turn.call("screenshot", app="Editor")

    said = turn.call("menu", path=path)

    assert said.startswith(("Blocked: Row-Bot doesn't use the Apple menu", "Error: menu needs the menu's items"))
    assert _menus(desktop) == []


def test_paste_from_a_terminals_menu_is_refused_as_ctrl_v_is(turn, desktop):
    window = _editor(desktop)
    window.pid, window.process, window.title = 6300, "WindowsTerminal.exe", "PowerShell"
    window.window_id = TERMINAL
    desktop.apps = {6300_0001: "Terminal"}
    turn.mode = "full"
    turn.call("screenshot", app="Terminal")

    said = turn.call("menu", path="Edit > Paste")

    assert said.startswith("Blocked:")
    assert _menus(desktop) == []
