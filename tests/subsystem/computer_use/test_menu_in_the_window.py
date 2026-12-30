"""A menu that opens inside the window's own tree is named and listed first (5.6 T10, F8).

Excel's ribbon flyouts are no window of their own: Home › "Sort & Filter" adds its seven items to the workbook
window's UI Automation tree, among ~1000 ribbon controls. The controls list orders by place and stops at its budget,
so the items fell past "N more", and the click's line said only "Clicked at 950,78 (Sort & Filter)." The model never
knew the menu had opened and clicked "Sort & Filter" twenty times, opening and closing it.

Now the items that appeared since the window's picture before (by role and words, wherever they are) and are a
menu's (menu items, options, or anything inside a menu that appeared with them) lead the controls while the menu stays
open, and the action's line names them. Nothing changes for a fresh window, a click that adds nothing, or a window
whose controls mostly changed.
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_aim_by_control import ids

pytestmark = [pytest.mark.subsystem]

EXCEL_PID, BOOK = 9601_0001, 9701
ITEMS = ("Sort A to Z", "Sort Z to A", "Custom Sort...", "Filter", "Clear", "Reapply", 'Sort by "Colour"')


def _line(result: str) -> str:
    return next(line for line in result.splitlines() if line.startswith("Controls: "))


def _ribbon() -> list[FakeControl]:
    """Far more ribbon buttons than the controls list has room for, above where the menu opens, below its tabs."""

    return [FakeControl("Button", f"Ribbon {number}", (10 + (number % 20) * 68, 40 + (number // 20) * 30, 64, 26))
            for number in range(200)]


def _excel(desktop: FakeDesktop, chosen: list[str], *, menu_role: str = "MenuItem", container: bool = False,
           open_now: bool = False) -> FakeWindow:
    """A workbook whose "Sort & Filter" button opens its menu in the window's own tree, and closes it again."""

    def items() -> list[FakeControl]:
        def choose(label: str):
            def chosen_item(_desk: FakeDesktop, window: FakeWindow) -> None:
                chosen.append(label)
                close(window)
            return chosen_item

        rows = [FakeControl(menu_role, label, (900, 372 + 28 * number, 220, 26), on_click=choose(label))
                for number, label in enumerate(ITEMS)]
        return ([FakeControl("Menu", "Sort & Filter", (896, 368, 228, 28 * len(ITEMS) + 8))] if container else []) + rows

    def close(window: FakeWindow) -> None:
        window.controls[:] = [control for control in window.controls if control.label not in {*ITEMS, "Sort & Filter"}
                              or control.role == "SplitButton"]

    def toggle(_desk: FakeDesktop, window: FakeWindow) -> None:
        if any(control.label == ITEMS[0] for control in window.controls):
            close(window)
        else:
            window.controls.extend(items())

    def new_page(_desk: FakeDesktop, window: FakeWindow) -> None:
        # Another view altogether: every control is new, a few of them menu items.
        window.controls[:] = [FakeControl("Button", f"Page {number}", (10 + number * 60, 40, 56, 26))
                              for number in range(10)] + items()

    controls = [*_ribbon(),
                FakeControl("SplitButton", "Sort & Filter", (900, 8, 100, 26), on_click=toggle),
                FakeControl("Button", "Do nothing", (1010, 8, 100, 26)),
                FakeControl("Button", "Other view", (1120, 8, 100, 26), on_click=new_page)]
    window = FakeWindow(pid=EXCEL_PID, window_id=BOOK, process="EXCEL.EXE", title="table.xlsx - Excel",
                        bounds=(0, 0, 1400, 900), controls=controls)
    if open_now:
        window.controls.extend(items())
    desktop.apps[EXCEL_PID] = "Microsoft Excel"
    desktop.open_window(window)
    return window


def _look(turn: Turn) -> str:
    turn.mode = "full"
    return turn.call("screenshot", app="Microsoft Excel")


def _first(line: str, count: int) -> list[str]:
    """The labels of the first *count* controls the line lists."""

    return list(ids(line))[:count]


@pytest.fixture
def chosen() -> list[str]:
    return []


def test_a_click_that_opens_a_menu_in_the_window_names_its_items_and_lists_them_first(turn, desktop, chosen):
    _excel(desktop, chosen)
    shot = _look(turn)
    assert "more" in _line(shot) and ITEMS[0] not in ids(shot)  # The ribbon fills the budget.

    opened = turn.call("click", id=ids(shot)["Sort & Filter"])

    first = opened.splitlines()[0]
    assert first.startswith("Clicked at ") and "(Sort & Filter)." in first
    assert (' A menu opened: "Sort A to Z", "Sort Z to A", "Custom Sort...", "Filter", "Clear", "Reapply", '
            "\"Sort by 'Colour'\" (listed first in the controls).") in first
    line = _line(opened)
    assert _first(line, len(ITEMS)) == [item.replace('"', "'") for item in ITEMS]
    assert line.endswith(" more")

    # The ids are those of the latest controls: one presses its item.
    picked = turn.call("click", id=ids(line)["Custom Sort..."])

    assert chosen == ["Custom Sort..."]
    assert "(Custom Sort...)." in picked and " The menu closed." in picked.splitlines()[0]
    assert ITEMS[0] not in ids(_line(picked))


def test_the_items_stay_first_while_the_menu_stays_open_and_go_once_it_closes(turn, desktop, chosen):
    _excel(desktop, chosen)
    shot = _look(turn)
    turn.call("click", id=ids(shot)["Sort & Filter"])

    again = _look(turn)  # The menu is still open: its items still lead, and aren't announced again.

    assert "A menu opened" not in again
    assert _first(_line(again), len(ITEMS)) == [item.replace('"', "'") for item in ITEMS]

    closed = turn.call("click", id=ids(again)["Sort & Filter"])  # The same button closes it.

    assert " The menu closed." in closed.splitlines()[0] and "A menu opened" not in closed
    listed = list(ids(_line(closed)))  # As before the menu opened (the longer line leaves room for fewer).
    assert ITEMS[0] not in listed and listed == list(ids(_line(shot)))[:len(listed)]

    reopened = turn.call("click", id=ids(closed)["Sort & Filter"])

    assert "A menu opened: \"Sort A to Z\"" in reopened.splitlines()[0]


def test_controls_inside_a_menu_that_opened_count_as_its_items_whatever_their_role(turn, desktop, chosen):
    _excel(desktop, chosen, menu_role="Button", container=True)
    shot = _look(turn)

    opened = turn.call("click", id=ids(shot)["Sort & Filter"])

    assert ' A menu opened: "Sort A to Z", "Sort Z to A", ' in opened.splitlines()[0]
    assert _first(_line(opened), 2) == ["Sort A to Z", "Sort Z to A"]


def test_a_menu_names_at_most_eight_items(turn, desktop, chosen):
    window = _excel(desktop, chosen)
    many = [f"Choice {number}" for number in range(11)]
    window.control("Do nothing").on_click = lambda _desk, book: book.controls.extend(
        FakeControl("MenuItem", label, (900, 372 + 28 * number, 220, 26)) for number, label in enumerate(many))
    shot = _look(turn)

    opened = turn.call("click", id=ids(shot)["Do nothing"])

    assert ' "Choice 7" and 3 more (listed first in the controls).' in opened.splitlines()[0]
    assert '"Choice 8"' not in opened.splitlines()[0]
    assert _first(_line(opened), 11) == many


def test_a_click_that_opens_nothing_changes_nothing(turn, desktop, chosen):
    _excel(desktop, chosen)
    shot = _look(turn)

    result = turn.call("click", id=ids(shot)["Do nothing"])

    assert "menu" not in result.splitlines()[0]
    assert _line(result) == _line(shot)


def test_a_menu_open_in_a_fresh_picture_or_a_whole_new_view_isnt_one_that_opened(turn, desktop, chosen):
    _excel(desktop, chosen, open_now=True)
    shot = _look(turn)

    assert ITEMS[0] not in ids(shot)  # No picture of the window before: nothing opened since.

    closed = turn.call("click", id=ids(shot)["Sort & Filter"])
    assert "menu" not in closed.splitlines()[0]  # It wasn't known as open, so its closing isn't news.

    view = turn.call("click", id=ids(closed)["Other view"])

    assert "A menu opened" not in view
    assert _first(_line(view), 1) == ["Page 0"]
