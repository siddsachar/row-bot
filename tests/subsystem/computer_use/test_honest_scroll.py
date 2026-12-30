"""Honest scrolling (5.6 S19).

In the 21 Dec YouTube Studio run, a scroll over a dialog moved the page behind it (Cua's scroll goes to the
window), and every scroll said "Scrolled down" whether anything moved or not: about 45 steps to reach a button
three scrolls away. A scroll at a point now goes in as real turns of the wheel there, which scroll the innermost
area under the pointer, and a scroll that moved nothing says so. A list that swaps its items in place (a
virtualised list) counts as moved.
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeScrollArea, FakeWindow
from tests.subsystem.computer_use.conftest import Turn

pytestmark = [pytest.mark.subsystem]


def _studio(desktop: FakeDesktop) -> tuple[FakeScrollArea, FakeScrollArea]:
    """A page that scrolls, with a dialog over it whose own list scrolls."""

    page_rows = [FakeControl("Text", f"Video {n}", (20, 60 + 40 * n, 300, 30)) for n in range(8)]
    dialog_rows = [FakeControl("Button", f"Option {n}", (440, 140 + 40 * n, 200, 30), dialog=True)
                   for n in range(6)]
    show_more = FakeControl("Button", "Show more", (440, 140 + 40 * 9, 200, 30), dialog=True)
    page = FakeScrollArea((0, 40, 798, 558), rows=page_rows, page=True)
    dialog = FakeScrollArea((420, 120, 260, 300), rows=[*dialog_rows, show_more], end=6)
    desktop.windows = [FakeWindow(9001_0001, 9101, "msedge.exe", "Channel content - Studio", (0, 0, 800, 600),
                                  controls=[*page_rows, *dialog_rows, show_more], scroll_areas=[page, dialog])]
    desktop.apps = {9001_0001: "Microsoft Edge"}
    return page, dialog


def _ready(turn: Turn, app: str) -> None:
    turn.mode = "full"
    turn.call("screenshot", app=app)


def test_a_scroll_over_a_dialog_scrolls_the_dialog_not_the_page_behind_it(turn, desktop):
    page, dialog = _studio(desktop)
    _ready(turn, "Microsoft Edge")

    said = turn.call("scroll", x=550, y=250, scroll="down 3")

    assert said.startswith("Scrolled down 3.")
    assert (dialog.position, page.position) == (3, 0)
    [wheel] = [entry for entry in desktop.inputs if entry["kind"] == "scroll"]
    assert wheel["delivery"] == "real" and wheel["window_id"] == 9101


def test_a_scroll_that_moves_nothing_says_the_view_didnt_move(turn, desktop):
    _page, dialog = _studio(desktop)
    dialog.position = dialog.end  # Already at its bottom.
    _ready(turn, "Microsoft Edge")

    said = turn.call("scroll", x=550, y=250, scroll="down")

    assert said.startswith("The view didn't move: it may already be at the bottom, or nothing at 550,250 scrolls.")
    assert "Scrolled" not in said


def test_a_scroll_with_no_point_that_moves_nothing_asks_for_a_point(turn, desktop):
    desktop.windows = [FakeWindow(9002_0001, 9102, "Viewer.exe", "Report - Viewer", (0, 0, 800, 600), controls=[
        FakeControl("Text", "Page 1 of 1", (20, 60, 300, 30))])]
    desktop.apps = {9002_0001: "Viewer"}
    _ready(turn, "Viewer")

    said = turn.call("scroll", scroll="down")

    assert said.startswith("The view didn't move")
    assert "Give x and y on the list or page to scroll." in said


def test_a_list_that_swaps_its_items_in_place_counts_as_moved(turn, desktop):
    rows = [FakeControl("Button", f"Item {n}", (20, 60 + 40 * n, 300, 30)) for n in range(6)]
    listing = FakeScrollArea((0, 40, 400, 300), rows=rows, swaps=True)
    desktop.windows = [FakeWindow(9003_0001, 9103, "Explorer.exe", "Downloads", (0, 0, 800, 600), controls=rows,
                                  scroll_areas=[listing])]
    desktop.apps = {9003_0001: "File Explorer"}
    _ready(turn, "File Explorer")

    said = turn.call("scroll", x=100, y=150, scroll="down 2")

    assert said.startswith("Scrolled down 2.")
    assert [row.box for row in rows] == [(20, 60 + 40 * n, 300, 30) for n in range(6)]  # Nothing moved on screen.
    assert rows[0].label == "Item 2"


def test_a_scroll_with_no_point_still_goes_to_the_window(turn, desktop):
    page, _dialog = _studio(desktop)
    _ready(turn, "Microsoft Edge")

    said = turn.call("scroll", scroll="down 2")

    assert said.startswith("Scrolled down 2.")
    assert page.position == 2
    [scroll] = [entry for entry in desktop.inputs if entry["kind"] == "scroll"]
    assert scroll["delivery"] != "real"


def test_a_window_over_the_point_as_the_scroll_begins_gets_no_turn_of_the_wheel(turn, desktop):
    _page, dialog = _studio(desktop)
    _ready(turn, "Microsoft Edge")
    desktop.overlays.append((9999, 9998_0001, (500, 200, 200, 200)))  # A notification over the dialog's list.

    said = turn.call("scroll", x=550, y=250, scroll="down")

    assert said.startswith("Error: Another window is over that point") and "Nothing was done." in said
    assert dialog.position == 0
    assert not [entry for entry in desktop.inputs if entry["kind"] == "scroll"]
