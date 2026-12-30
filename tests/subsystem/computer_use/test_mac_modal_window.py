"""On a Mac, a window whose app waits for a modal window gets no input, as on Windows (5.6).

Windows says a window takes no input while a dialog of its own waits (IsWindowEnabled), and Row-Bot then refuses
the action with a plain reason instead of reporting "Clicked" for a click that did nothing (T21). macOS says it
through Accessibility: another window of the app is modal (AXModal, an app-modal panel or alert), or a sheet is
open on the window. A sheet is part of its window: its controls read inside the window still take clicks by id,
and keys go to it; only input at a point, which lands behind the sheet, is refused.
"""

from __future__ import annotations

import platform
import sys

import pytest

from row_bot.computer_use import display
from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_aim_by_control import ids
from tests.subsystem.computer_use.test_new_windows import click

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

PID, DOC, PANEL = 7300_0001, 7301, 7302
REFUSAL = ("Error: Preview is waiting for another of its windows (a dialog) to be answered, so it takes no clicks or "
           "keys now and nothing was done in Preview.")


def _document(*controls: FakeControl) -> FakeWindow:
    return FakeWindow(PID, DOC, "Preview", "photo.png", (100, 100, 900, 600), controls=[
        FakeControl("AXButton", "Rotate", (700, 20, 90, 26)),
        FakeControl("AXButton", "Share", (800, 20, 80, 26)),
        *controls])


def _export_panel() -> FakeWindow:
    """An app-modal panel of the app's own: Accessibility says it is modal."""

    return FakeWindow(PID, PANEL, "Preview", "Export", (300, 200, 500, 300), modal=True, controls=[
        FakeControl("AXButton", "Cancel", (300, 260, 80, 26)),
        FakeControl("AXButton", "Save", (400, 260, 80, 26))])


@pytest.fixture
def mac(turn: Turn, desktop: FakeDesktop, monkeypatch: pytest.MonkeyPatch) -> FakeDesktop:
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    desktop.apps = {PID: "Preview"}
    turn.mode = "full"
    return desktop


def _sent(desktop: FakeDesktop) -> list[dict]:
    return [item for item in desktop.inputs if item["kind"] != "move"]


def test_a_window_whose_app_shows_a_modal_window_gets_a_plain_refusal_and_nothing_is_sent(turn, mac):
    mac.windows = [_document()]
    looked = turn.call("screenshot", app="Preview")
    mac.open_window(_export_panel())  # It opened after the picture: the model still sees the document.

    for result in (click(turn, looked, "Rotate"), turn.call("click", id=ids(looked)["Share"]),
                   turn.call("key", keys="return"), turn.call("type", text="photo")):
        assert result.startswith(REFUSAL), result
        assert "Clicked" not in result
    assert _sent(mac) == [] and mac.typed == []


def test_a_sheet_on_the_window_refuses_a_click_at_a_point_but_its_own_controls_by_id_still_go(turn, mac):
    pressed: list[str] = []
    mac.windows = [_document(
        FakeControl("AXStaticText", "Do you want to keep the changes?", (270, 170, 360, 20), dialog=True),
        FakeControl("AXButton", "Keep", (520, 300, 90, 26), dialog=True,
                    on_click=lambda *_: pressed.append("Keep")),
        FakeControl("AXSheet", "alert", (250, 150, 400, 200), dialog=True))]  # Under its controls.
    looked = turn.call("screenshot", app="Preview")

    behind = click(turn, looked, "Rotate")  # A point behind the sheet: the click would land nowhere.
    assert behind.startswith(REFUSAL) and "Clicked" not in behind, behind
    assert _sent(mac) == []

    kept = turn.call("click", id=ids(looked)["Keep"])
    assert kept.startswith("Clicked at ") and "(Keep)" in kept, kept
    assert pressed == ["Keep"] and [item["control"] for item in _sent(mac)] == ["Keep"]
    keyed = turn.call("key", keys="escape")  # Keys go to the sheet, the window's own.
    assert not keyed.startswith("Error"), keyed


def test_a_window_with_no_modal_window_and_no_sheet_takes_clicks(turn, mac):
    pressed: list[str] = []
    mac.windows = [_document()]
    mac.windows[0].control("Rotate").on_click = lambda *_: pressed.append("Rotate")
    modeless = _export_panel()
    modeless.modal = False  # An inspector panel of the app's own: not modal.
    looked = turn.call("screenshot", app="Preview")
    mac.windows.append(modeless)

    said = click(turn, looked, "Rotate")

    assert said.startswith("Clicked at ") and "(Rotate)" in said, said
    assert pressed == ["Rotate"]


def test_accessibility_that_cant_say_leaves_the_window_taking_input(monkeypatch):
    """Off a Mac nothing is asked; on one, an error (Accessibility not allowed, a private call missing) is taken as
    the window taking input, as Windows' check does when Windows doesn't say."""

    assert display.mac_waits_for(PID, DOC) == ""

    def fails(_pid: int, _window_id: int) -> str:
        raise OSError("AXUIElementCopyAttributeValue isn't there")

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(display, "_mac_waits_for", fails)
    assert display.mac_waits_for(PID, DOC) == ""
    assert display.mac_waits_for(0, DOC) == ""
