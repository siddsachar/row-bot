"""A click off a control is never sent blind, and a menu never picks an item Row-Bot didn't check (5.6, T3).

In T3 (build-56, 23 Dec) a file was deleted with no card. File Explorer's right-click menu was a window of its own,
a 524×119 "PopupHost" strip (Cut 65, Copy 164, Rename 262, Share 360, Delete 458, all at y=48), and Row-Bot was
following it. The model meant to click outside the menu and sent 500,50: inside the strip, two pixels past
Delete's box. No control was under the point, so nothing asked; Cua's click, sent behind the window in front,
pressed Delete, and the result said only "Clicked at 500,50." Esc, sent behind to the menu twice before, had done
nothing and was reported as pressed.

Now a click is judged by the control under the point, else by the nearest one within the hit slop (a card when that
one deletes, sends or pays). A click on no item of a menu, or on nothing at all in a window that was read, is
refused before any input, with the nearest control named and a fresh picture. A window of the app's own over the
point (a menu, a flyout) is read and judged, not the window behind it. Keys aren't sent behind to a menu, and in a
menu that holds such an item, Enter, Space and letters (which pick an item Row-Bot can't see) are refused. Ctrl+D and
Ctrl+Delete in File Explorer, Cmd+Option+Delete and "Move to Bin" in Finder, and the ribbon's "Recycle" delete too,
so they ask first.
"""

from __future__ import annotations

import math
import platform

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_new_windows import click, controls
from tests.subsystem.computer_use.test_task_suite import questions_asked

pytestmark = [pytest.mark.subsystem]

EXPLORER_PID, EXPLORER, STRIP, PICK = 9001_0001, 9101, 9102, 9201
FILE = "budget-2027.xlsx"
# The strip's items as T3's picture had them: (label, centre x); every centre at y=48, each box 80×40.
ITEMS = [("Cut", 65), ("Copy", 164), ("Rename", 262), ("Share", 360), ("Delete", 458)]


def _strip(desktop: FakeDesktop, bounds: tuple[int, int, int, int]) -> FakeWindow:
    """Explorer's menu as a window of its own. Delete's hit region reaches a few pixels past the box it reports, as
    Cua's hit test (edges included, whole pixels) found it in T3."""

    def delete(desk: FakeDesktop, _strip: FakeWindow) -> None:
        explorer = desk.window(EXPLORER)
        explorer.controls = [control for control in explorer.controls if control.label != FILE]
        desk.close_window(STRIP)

    items = [FakeControl("MenuItem", label, (centre - 40, 28, 80, 40)) for label, centre in ITEMS]
    items[-1].on_click, items[-1].reach = delete, 4
    return FakeWindow(pid=EXPLORER_PID, window_id=STRIP, process="explorer.exe", title="PopupHost", bounds=bounds,
                      owner=EXPLORER, popup=True, controls=items)


def _explorer(desktop: FakeDesktop) -> FakeWindow:
    window = FakeWindow(
        pid=EXPLORER_PID, window_id=EXPLORER, process="explorer.exe", title="folder - File Explorer",
        bounds=(0, 0, 1000, 800),
        controls=[
            FakeControl("Pane", "Items View", (0, 120, 998, 600)),
            FakeControl("ListItem", FILE, (100, 150, 600, 30)),
            FakeControl("ListItem", "deck.pptx", (100, 190, 600, 30)),
            # Opens the menu, as the right-click on the file did in T3.
            FakeControl("Button", "More options", (480, 80, 40, 30),
                        on_click=lambda desk, _window: desk.open_window(_strip(desk, (300, 260, 526, 121)))),
        ])
    desktop.apps[EXPLORER_PID] = "File Explorer"
    desktop.open_window(window)
    return window


def _files(desktop: FakeDesktop) -> list[str]:
    return [control.label for control in desktop.window(EXPLORER).controls if control.role == "ListItem"]


@pytest.fixture
def menu(turn: Turn, desktop: FakeDesktop, monkeypatch) -> str:
    """Row-Bot follows Explorer's menu strip, as T3 did from step 25; the person's level asks first."""

    monkeypatch.setattr(platform, "system", lambda: "Windows")
    _explorer(desktop)
    turn.mode = "full"
    opened = click(turn, turn.call("screenshot", app="File Explorer"), "More options")
    assert 'A new File Explorer window opened: "PopupHost"' in opened and "screenshot 524×119" in opened
    assert controls(opened)["Delete"] == (458, 48)
    turn.mode = "approve"
    return opened


@pytest.fixture
def behind(desktop: FakeDesktop, menu: str) -> None:
    """As in T3: Windows' "Pick an app" is in front and its lock refuses every raise, so input goes behind it."""

    desktop.open_window(FakeWindow(pid=9301_0001, window_id=PICK, process="OpenWith.exe", title="Pick an app",
                                   bounds=(1200, 200, 500, 500)))
    desktop.foreground_lock = math.inf


# ── The T3 strip ─────────────────────────────────────────────────────────────


def test_t3_the_click_beside_delete_in_the_menu_strip_asks_first_and_with_a_no_deletes_nothing(
        turn, desktop, behind):
    turn.answers = [False]
    sent = len(desktop.inputs)

    result = turn.call("click", x=500, y=50)  # Two pixels past Delete's box, where Cua's click pressed it.

    assert [card["action"] for card in turn.asked] == ["delete"], result
    assert 'click "Delete"' in turn.asked[0]["description"]
    assert result.startswith("Approval: asked; denied by you")
    assert len(desktop.inputs) == sent and FILE in _files(desktop)


def test_with_a_yes_the_click_beside_delete_goes_through_and_its_result_names_delete(turn, desktop, behind):
    turn.answers = [True]

    result = turn.call("click", x=500, y=50)

    assert result.startswith("Clicked at 500,50 (Delete).") and FILE not in _files(desktop)
    assert desktop.inputs[-1]["control"] == "Delete" and desktop.inputs[-1]["delivery"] == "background"


def test_a_click_on_no_item_of_the_menu_is_refused_before_any_input_with_a_fresh_picture(turn, desktop, behind):
    sent = len(desktop.inputs)

    result = turn.call("click", x=262, y=95)  # Under Rename: T3's first try at "outside the menu".

    assert result.startswith('Error: Nothing clickable is at 262,95 (the nearest is "Rename" at 262,48): that '
                             "point isn't on any item of the menu, so nothing was clicked."), result
    assert "To close the menu press Escape or click the app's own window." in result
    assert "screenshot 524×119" in result and controls(result)["Delete"] == (458, 48)  # The picture comes with it.
    assert turn.asked == [] and len(desktop.inputs) == sent


def test_a_click_on_the_menus_delete_item_asks_first_and_with_a_no_presses_nothing(turn, desktop, menu):
    turn.answers = [False]
    sent = len(desktop.inputs)

    result = click(turn, menu, "Delete")

    assert [card["action"] for card in turn.asked] == ["delete"] and result.startswith("Approval: asked; denied")
    assert len(desktop.inputs) == sent and FILE in _files(desktop)


def test_a_later_step_of_a_batch_beside_delete_is_never_sent(turn, desktop, menu):
    desktop.front = EXPLORER  # The menu belongs to the app in front: its keys and clicks go in as real input.

    result = turn.call("steps", steps=[{"action": "key", "keys": "down"}, {"action": "click", "x": 500, "y": 50}])

    assert result.splitlines()[0].startswith("Step 1: Pressed Down.")
    assert "Step 2 wasn't done" in result and FILE in _files(desktop)
    assert [item["kind"] for item in desktop.inputs if item["window_id"] in {STRIP, EXPLORER}][-1] == "key"


# ── Keys to a menu ───────────────────────────────────────────────────────────


def test_esc_to_the_menu_is_not_sent_behind_and_not_reported_as_pressed(turn, desktop, behind):
    sent = len(desktop.inputs)

    result = turn.call("key", keys="escape")

    assert result.startswith("Error: Windows didn't let Row-Bot bring File Explorer to the front, so nothing was "
                             "done."), result
    assert "Pressed Esc" not in result
    assert len(desktop.inputs) == sent


def test_enter_or_a_letter_in_a_menu_that_holds_delete_is_refused_and_arrows_still_go(turn, desktop, menu):
    desktop.front = EXPLORER
    sent = len(desktop.inputs)

    for keys in ("d", "enter", "space"):
        refused = turn.call("key", keys=keys)
        assert refused.startswith("Error: In this menu Enter, Space or a letter picks an item Row-Bot can't check "
                                  'first, and the menu has "Share" and "Delete", so nothing was pressed.'), refused
    typed = turn.call("type", text="d")
    assert typed.startswith("Error: In this menu Enter, Space or a letter picks"), typed
    assert len(desktop.inputs) == sent and FILE in _files(desktop)

    assert turn.call("key", keys="down").startswith("Pressed Down.")
    assert desktop.inputs[-1]["keys"] == ["down"]


def test_ctrl_d_in_file_explorer_deletes_the_selection_so_it_asks_first(turn, desktop, monkeypatch):
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    _explorer(desktop)
    turn.mode = "full"
    turn.call("screenshot", app="File Explorer")
    turn.mode, turn.answers = "approve", [False, False]

    deleted = turn.call("key", keys="ctrl+d")
    erased = turn.call("key", keys="ctrl+delete")

    assert [card["action"] for card in turn.asked] == ["delete", "delete"]
    assert deleted.startswith("Approval: asked; denied") and erased.startswith("Approval: asked; denied")


@pytest.mark.parametrize(("app", "action", "control", "keys"), [
    ("Finder", "click", "Move to Bin", None),  # Finder's right-click menu.
    ("Finder", "click", "Move to Trash", None),
    ("explorer", "click", "Recycle", None),  # The Delete menu of Explorer's ribbon (Windows 10).
    ("Finder", "key", "", (("cmd", "alt"), "backspace")),  # Deletes at once, without the Bin.
])
def test_other_ways_a_file_manager_deletes_ask_first(app, action, control, keys):
    from row_bot.computer_use import policy

    found = policy.classify(action, app=app, window=policy.WindowFacts(title="Documents"),
                            control=policy.Control("MenuItem", control) if control else None, keys=keys)

    assert found is not None and found.kind == "delete"


# ── A window of the app's own over the point ─────────────────────────────────


def test_a_click_where_the_apps_menu_lies_over_the_window_is_judged_by_the_menus_item(turn, desktop, monkeypatch):
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    _explorer(desktop)
    turn.mode = "full"
    shot = turn.call("screenshot", app="File Explorer")
    assert controls(shot)[FILE]
    # The menu opens over the file list after Row-Bot's picture (Explorer's own): its Delete is over the file's row.
    desktop.open_window(_strip(desktop, (100, 120, 526, 121)))
    turn.mode, turn.answers = "approve", [False]
    sent = len(desktop.inputs)

    result = turn.call("click", x=100 + 1 + 458, y=120 + 1 + 48)  # The file's row in the picture; Delete on screen.

    assert [card["action"] for card in turn.asked] == ["delete"], result
    assert len(desktop.inputs) == sent and FILE in _files(desktop)


# ── An ordinary window ───────────────────────────────────────────────────────


def _mail(desktop: FakeDesktop, pressed: list[str]) -> FakeWindow:
    window = FakeWindow(7001_0001, 7101, "Mailer.exe", "New message - Mailer", (0, 0, 800, 600), controls=[
        FakeControl("Edit", "Message body", (20, 100, 600, 300)),
        FakeControl("Button", "Send", (20, 40, 80, 30), on_click=lambda *_: pressed.append("Send")),
        FakeControl("Button", "Attach", (120, 40, 80, 30), on_click=lambda *_: pressed.append("Attach")),
    ])
    desktop.windows = [window]
    desktop.apps = {7001_0001: "Mailer"}
    return window


@pytest.fixture
def mailer(turn: Turn, desktop: FakeDesktop) -> list[str]:
    pressed: list[str] = []
    _mail(desktop, pressed)
    turn.mode = "full"
    turn.call("screenshot", app="Mailer")
    turn.mode = "approve"
    return pressed


def test_a_click_just_past_send_asks_first(turn, desktop, mailer):
    turn.answers = [False]

    result = turn.call("click", x=102, y=55)  # Send's box ends at 99.

    assert questions_asked(turn) == ["Send from Mailer?"] and result.startswith("Approval: asked; denied")
    assert mailer == []


def test_a_click_just_past_a_button_that_asks_nothing_runs_and_names_it(turn, desktop, mailer):
    result = turn.call("click", x=203, y=55)  # Attach's box ends at 199.

    assert turn.asked == [] and result.startswith("Clicked at 203,55 (Attach).")


def test_a_click_on_the_windows_own_blank_space_with_no_menu_open_runs(turn, desktop, mailer):
    """A canvas Cua reports nothing for, a page's blank space, a game: refusing there would weaken computer use."""
    [window] = desktop.windows  # A title bar's and a menu bar's items are menu items, not an open menu.
    window.controls.extend([FakeControl("MenuItem", "System", (0, 0, 20, 20)),
                            FakeControl("MenuItem", "File", (30, 0, 40, 20))])
    turn.mode = "full"
    turn.call("screenshot", app="Mailer")
    turn.mode = "approve"
    result = turn.call("click", x=700, y=500)  # Below the message, on no control and near none.

    assert turn.asked == [] and result.startswith("Clicked at 700,500."), result
    assert mailer == []


def test_a_click_on_no_item_while_a_menu_is_open_in_the_windows_own_read_is_refused_with_the_nearest_item(
        turn, desktop, mailer):
    """A menu drawn inside the window (its items in the window's own tree, T3 step 24): no blind click."""
    [window] = desktop.windows
    window.controls.extend([FakeControl("Menu", "Context", (400, 100, 120, 60)),
                            FakeControl("MenuItem", "Delete", (400, 100, 120, 24))])
    turn.mode = "full"
    turn.call("screenshot", app="Mailer")
    turn.mode = "approve"
    sent = len(desktop.inputs)

    result = turn.call("click", x=700, y=500)

    assert result.startswith("Error: Nothing clickable is at 700,500 (the nearest is "), result
    assert "so nothing was clicked." in result and "Fix: Aim at a control from the list" in result
    assert "screenshot 798×598" in result and turn.asked == [] and len(desktop.inputs) == sent


def test_a_click_on_an_empty_part_of_a_document_far_from_any_button_still_just_runs(turn, desktop):
    turn.mode = "full"
    turn.call("screenshot", app="Notepad")
    turn.mode = "approve"

    result = turn.call("click", x=600, y=500)  # Notepad's text: a document, no button near.

    assert turn.asked == [] and result.startswith("Clicked at 600,500 (Text editor).")
