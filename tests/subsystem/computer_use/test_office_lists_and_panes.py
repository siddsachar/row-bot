"""A dropdown's open list Cua can't see, and a floating pane that isn't a menu (5.6, 23 Dec real-app runs).

Excel's Sort dialog: its "Sort by" dropdown opens a list that is a top-level window of Excel's own ("REListBox20W",
a topmost tool window with no owner) which Cua neither lists nor reads. Every click on an item was refused ("A window
of Microsoft Excel's own … couldn't read what's there"), the controls never showed which item was chosen, and typing
an item's name into the dropdown came back as "the field shows something else". The model clicked, typed and pressed
Down some forty times blind.

Now the list's items are read with Windows' own list box messages (or taken from the dialog's own read, which has
them in Excel) and shown as controls; a click on one is judged by that item and goes in as a real click; a list
nothing can read is refused with a way to choose by keys; the controls line says what a dropdown shows; and a type
into a dropdown says what it shows now. Only a window of the app's own process counts: another app's list over the
dialog stays refused.

Word's floating "Apply Styles" pane is a popup (no title bar) with fields, buttons and a checkbox: it was judged as
a menu, so a click on its close button (which Cua doesn't list) was refused with "press Escape", which doesn't close
it. A popup counts as a menu only when its read looks like one; Explorer's menu strip still does (test_off_a_control).
"""

from __future__ import annotations

import platform
import re

import pytest

from row_bot.computer_use.client import CuaElement
from row_bot.computer_use.screen import Shot, Window
from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_new_windows import click, controls

pytestmark = [pytest.mark.subsystem]

EXCEL_PID, BOOK, SORT, LIST = 9401_0001, 9501, 9502, 9503
ITEMS = ("Item", "Region", "Units")
# The Sort dialog's "Sort by" dropdown, where the dialog drew it, and the list's frame on screen, just under it.
DROPDOWN = (120, 135, 140, 24)
SORT_AT = (100, 100, 880, 402)
LIST_AT = (100 + 1 + 120, 100 + 1 + 135 + 24 + 1, 140, 52)
# An item's middle in the dialog's picture (1:1 with the screen, less the dialog's corner and Cua's inset).
ITEM_X = LIST_AT[0] + 1 + 68 - SORT_AT[0] - 1


def item_y(number: int) -> int:
    return LIST_AT[1] + 1 + 16 * number + 8 - SORT_AT[1] - 1


def _dropdown(desktop: FakeDesktop) -> FakeControl:
    return desktop.window(SORT).control("Sort by")


def _list(desktop: FakeDesktop, *, list_box: bool, pid: int = EXCEL_PID, window_id: int = LIST) -> FakeWindow:
    """The dropdown's open list: a topmost tool window of Excel's own that Cua neither lists nor reads."""

    def choose(label: str):
        def chosen(desk: FakeDesktop, _list: FakeWindow) -> None:
            _dropdown(desk).value = label
            desk.close_window(window_id)
        return chosen

    rows = [FakeControl("ListItem", label, (0, 16 * number, 136, 16), on_click=choose(label))
            for number, label in enumerate(ITEMS)]
    return FakeWindow(pid=pid, window_id=window_id, process="EXCEL.EXE", title="", bounds=LIST_AT, popup=True,
                      listed=False, unreadable=True, window_class="REListBox20W", tool_window=True, list_box=list_box,
                      controls=rows)


def _excel(desktop: FakeDesktop, *, list_box: bool = True, items_in_dialog: bool = False) -> None:
    """Excel's workbook, whose Sort… button opens the Sort dialog; its dropdown opens the list."""

    def open_list(desk: FakeDesktop, _dialog: FakeWindow) -> None:
        desk.open_window(_list(desk, list_box=list_box))
        if items_in_dialog:  # As Cua read Excel's dialog with the list open: its items, where the list shows them.
            sort = desk.window(SORT)
            sort.controls.extend(FakeControl("ListItem", label, (LIST_AT[0] - SORT_AT[0] - 1, item_y(number) - 8,
                                                                 136, 16))
                                 for number, label in enumerate(ITEMS))

    def key(step: int):
        def press(desk: FakeDesktop, _window: FakeWindow) -> None:
            dropdown = _dropdown(desk)
            dropdown.value = ITEMS[max(0, min(len(ITEMS) - 1, ITEMS.index(dropdown.value) + step))]
        return press

    def close_list(desk: FakeDesktop, _window: FakeWindow) -> None:
        if any(window.window_id == LIST for window in desk.windows):
            desk.close_window(LIST)

    def open_sort(desk: FakeDesktop, _book: FakeWindow) -> None:
        desk.open_window(FakeWindow(
            pid=EXCEL_PID, window_id=SORT, process="EXCEL.EXE", title="Sort", bounds=SORT_AT, owner=BOOK,
            controls=[FakeControl("ComboBox", "Sort by", DROPDOWN, value="Item", on_click=open_list),
                      FakeControl("Button", "Add Level", (20, 60, 100, 28)),
                      FakeControl("CheckBox", "My data has headers", (600, 60, 200, 28)),
                      FakeControl("Button", "OK", (640, 360, 90, 28)),
                      FakeControl("Button", "Cancel", (760, 360, 90, 28))],
            on_keys={"down": key(1), "up": key(-1), "return": close_list, "escape": close_list}))

    desktop.apps[EXCEL_PID] = "Microsoft Excel"
    desktop.open_window(FakeWindow(pid=EXCEL_PID, window_id=BOOK, process="EXCEL.EXE", title="table.xlsx - Excel",
                                   bounds=(0, 0, 1400, 900),
                                   controls=[FakeControl("Button", "Sort...", (600, 80, 80, 30), on_click=open_sort)]))


@pytest.fixture
def sort_dialog(turn: Turn, desktop: FakeDesktop, monkeypatch) -> str:
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    _excel(desktop)
    turn.mode = "full"
    opened = click(turn, turn.call("screenshot", app="Microsoft Excel"), "Sort...")
    assert 'A new Microsoft Excel window opened: "Sort"' in opened
    return opened


def _line(result: str) -> str:
    return next(line for line in result.splitlines() if line.startswith("Controls: "))


# ── What a dropdown shows ────────────────────────────────────────────────────


def test_the_controls_say_what_a_dropdown_shows_after_its_place_and_never_a_password_or_a_fields_words():
    window = Window(pid=1, window_id=2, app="Form", title="Form", bounds=(0, 0, 800, 600))
    shot = Shot(window, (800, 600), b"", (800, 600), (
        CuaElement(1, "ComboBox", "Sort by", "Units", (100, 100, 140, 24)),
        CuaElement(2, "ComboBox", "Account", "hunter2", (100, 200, 140, 24), password=True),
        CuaElement(3, "ComboBox", "Card number", "4242 4242 4242 4242", (100, 300, 140, 24)),
        CuaElement(4, "Edit", "Message", "Dear Sam", (100, 400, 300, 24)),
        CuaElement(5, "ComboBox", "Order", 'A "to" Z' + " and more" * 10, (400, 100, 140, 24)),
    ))

    listed = shot.controls(4096)

    assert '[1] dropdown "Sort by" 170,112 = "Units"' in listed
    assert "hunter2" not in listed and "4242" not in listed and "Dear Sam" not in listed
    assert '[5] dropdown "Order" 470,112 = "A \'to\' Z and more and more and more and";' in listed + ";"
    # The suite's and the tests' own reading of a controls line still finds every control and its place.
    parsed = re.findall(r'(?:^|; )(?:\[\d+\] )?([a-z ]+) "([^"]+)" (\d+),(\d+)', listed)
    assert [(label, int(x), int(y)) for _role, label, x, y in parsed][:2] == [("Sort by", 170, 112),
                                                                             ("Order", 470, 112)]


def test_the_sort_dialogs_dropdown_shows_its_value(turn, desktop, sort_dialog):
    assert '[0] dropdown "Sort by" 190,147 = "Item"' in _line(sort_dialog)
    assert controls(sort_dialog)["Sort by"] == (190, 147)


# ── A list Row-Bot reads itself ──────────────────────────────────────────────


def test_a_click_on_a_dropdown_lists_its_open_lists_items_and_a_click_on_one_chooses_it(turn, desktop, sort_dialog):
    opened = click(turn, sort_dialog, "Sort by")

    assert opened.startswith("Clicked at 190,147 (Sort by).") and "can't read" not in opened
    assert [controls(opened)[label] for label in ITEMS] == [(ITEM_X, item_y(number)) for number in range(3)]
    assert _line(opened).startswith('Controls: [90000] item "Item"')  # The open list first.

    chosen = click(turn, opened, "Units")

    assert chosen.startswith(f"Clicked at {ITEM_X},{item_y(2)} (Units)."), chosen
    assert desktop.inputs[-1] == {"kind": "click", "screen": desktop.inputs[-1]["screen"], "window_id": LIST,
                                  "control": "Units", "delivery": "real"}
    assert _dropdown(desktop).value == "Units" and '"Sort by" 190,147 = "Units"' in _line(chosen)


def test_an_item_of_the_list_is_clicked_by_its_id_too(turn, desktop, sort_dialog):
    click(turn, sort_dialog, "Sort by")

    chosen = turn.call("click", id=90001)

    assert chosen.startswith(f"Clicked at {ITEM_X},{item_y(1)} (Region)."), chosen
    assert desktop.inputs[-1]["delivery"] == "real" and _dropdown(desktop).value == "Region"


def test_an_item_the_dialogs_own_read_has_is_judged_by_it_and_clicked_for_real(turn, desktop, monkeypatch):
    """Excel's case: the dialog's read lists the open list's items, but the point lies in the list's window."""
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    _excel(desktop, list_box=False, items_in_dialog=True)
    turn.mode = "full"
    sort = click(turn, turn.call("screenshot", app="Microsoft Excel"), "Sort...")
    opened = click(turn, sort, "Sort by")
    assert "can't read" not in opened and "Units" in controls(opened)

    chosen = turn.call("click", x=ITEM_X, y=item_y(2))

    assert chosen.startswith(f"Clicked at {ITEM_X},{item_y(2)} (Units)."), chosen
    assert desktop.inputs[-1]["window_id"] == LIST and desktop.inputs[-1]["delivery"] == "real"
    assert _dropdown(desktop).value == "Units"


# ── A list nothing can read ──────────────────────────────────────────────────


@pytest.fixture
def unread_list(turn: Turn, desktop: FakeDesktop, monkeypatch) -> str:
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    _excel(desktop, list_box=False)
    turn.mode = "full"
    sort = click(turn, turn.call("screenshot", app="Microsoft Excel"), "Sort...")
    return click(turn, sort, "Sort by")


def test_a_click_that_opens_a_list_nothing_can_read_says_how_to_choose(turn, desktop, unread_list):
    assert unread_list.startswith("Clicked at 190,147 (Sort by). Its list opened, but Row-Bot can't read the items: "
                                  "choose by Down/Up or the first letters, then Enter."), unread_list


def test_a_click_on_an_item_of_a_list_nothing_can_read_is_refused_with_the_keys_to_use(turn, desktop, unread_list):
    sent = len(desktop.inputs)

    refused = turn.call("click", x=ITEM_X, y=item_y(1))

    assert refused.startswith("Error: A dropdown's list is open there, and Row-Bot can't read its items, so nothing "
                              "was clicked."), refused
    assert ("Fix: Choose by keys: press Down or Up until the dropdown shows the item (its value is in the controls), "
            "or type the item's first letters, then press Enter.") in refused
    assert len(desktop.inputs) == sent and _dropdown(desktop).value == "Item"


def test_down_and_enter_go_to_the_dropdown_while_its_list_is_open_and_the_value_shows(turn, desktop, unread_list):
    down = turn.call("key", keys="down")
    assert down.startswith("Pressed Down."), down
    assert '"Sort by" 190,147 = "Region"' in _line(down)

    entered = turn.call("key", keys="enter")

    assert entered.startswith("Pressed Enter."), entered
    assert LIST not in [window.window_id for window in desktop.windows] and _dropdown(desktop).value == "Region"


def test_typing_into_a_dropdown_no_one_types_in_says_what_it_shows_now(turn, desktop, sort_dialog):
    click(turn, sort_dialog, "Sort by")

    def choose(_text: str) -> str:  # The dropdown takes the letters as a choice of item; nothing is typed in it.
        _dropdown(desktop).value = "Region"
        return ""

    desktop.garble = choose
    typed = turn.call("type", text="Units")

    assert typed.startswith('Typed 5 characters. The "Sort by" dropdown now shows "Region".'), typed
    assert "something else" not in typed


# ── Only the app's own process ───────────────────────────────────────────────


def test_another_apps_list_over_the_dialog_is_still_refused(turn, desktop, sort_dialog):
    desktop.apps[7700_0001] = "Other"
    desktop.open_window(_list(desktop, list_box=True, pid=7700_0001, window_id=7701))
    sent = len(desktop.inputs)

    refused = turn.call("click", x=ITEM_X, y=item_y(1))

    assert refused.startswith("Error: ") and "is over that point, in front of Microsoft Excel" in refused, refused
    assert len(desktop.inputs) == sent and _dropdown(desktop).value == "Item"


# ── Word's floating Apply Styles pane ────────────────────────────────────────

WORD_PID, DOCUMENT, PANE = 9600_0001, 9601, 9602


def _word(desktop: FakeDesktop) -> None:
    def close(desk: FakeDesktop, _pane: FakeWindow) -> None:
        desk.close_window(PANE)

    def open_pane(desk: FakeDesktop, _document: FakeWindow) -> None:
        desk.open_window(FakeWindow(
            pid=WORD_PID, window_id=PANE, process="WINWORD.EXE", title="Apply Styles", bounds=(900, 100, 343, 246),
            popup=True, owner=DOCUMENT, window_class="MsoCommandBar",
            controls=[FakeControl("Edit", "Style Name:", (40, 95, 250, 24)),
                      FakeControl("MenuItem", "Task Pane Options", (220, 20, 60, 20)),
                      FakeControl("Button", "Reapply", (20, 145, 80, 28)),
                      FakeControl("Button", "Modify...", (122, 145, 80, 28)),
                      FakeControl("Button", "Styles", (210, 145, 80, 28)),
                      FakeControl("CheckBox", "AutoComplete style names", (20, 195, 210, 24)),
                      # Its close button, which Cua doesn't list.
                      FakeControl("Text", "", (315, 5, 20, 18), on_click=close)]))

    desktop.apps[WORD_PID] = "Microsoft Word"
    desktop.open_window(FakeWindow(pid=WORD_PID, window_id=DOCUMENT, process="WINWORD.EXE", title="title.docx - Word",
                                   bounds=(0, 0, 1280, 700),
                                   controls=[FakeControl("Document", "Page 1 content", (100, 100, 1000, 560))],
                                   on_keys={"ctrl+shift+s": open_pane}))


@pytest.fixture
def pane(turn: Turn, desktop: FakeDesktop, monkeypatch) -> str:
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    _word(desktop)
    turn.mode = "full"
    turn.call("screenshot", app="Microsoft Word")
    opened = turn.call("key", keys="ctrl+shift+s")
    assert 'A new Microsoft Word window opened: "Apply Styles"' in opened, opened
    return opened


def test_a_click_on_the_panes_own_close_button_cua_doesnt_list_goes_in_and_closes_it(turn, desktop, pane):
    closed = turn.call("click", x=325, y=14)

    assert closed.startswith("Clicked at 325,14."), closed
    assert 'The "Apply Styles" window closed; this is "title.docx - Word" now.' in closed
    assert desktop.inputs[-1]["window_id"] == PANE and desktop.inputs[-1]["delivery"] == "real"


def test_a_click_just_past_a_button_of_the_pane_is_judged_by_that_button(turn, desktop, pane):
    pressed = turn.call("click", x=105, y=159)  # Reapply's box ends at 99.

    assert pressed.startswith("Clicked at 105,159 (Reapply)."), pressed


def test_another_apps_pane_over_the_document_is_still_refused(turn, desktop, monkeypatch):
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    _word(desktop)
    turn.mode = "full"
    turn.call("screenshot", app="Microsoft Word")
    desktop.apps[7800_0001] = "Other"
    desktop.open_window(FakeWindow(pid=7800_0001, window_id=7801, process="Other.exe", title="Styles", popup=True,
                                   bounds=(400, 300, 343, 246),
                                   controls=[FakeControl("Edit", "Style Name:", (40, 95, 250, 24))]))
    sent = len(desktop.inputs)

    refused = turn.call("click", x=420, y=310)

    assert refused.startswith("Error: ") and "is over that point, in front of Microsoft Word" in refused, refused
    assert len(desktop.inputs) == sent
