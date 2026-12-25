"""save_as and open_file on a Mac (5.6 S5), on the shapes Cua 0.64.4 reads from TextEdit on macOS 15 (recorded on
a GitHub runner, 21 Dec).

The Save sheet names a file, not a path: the folder goes into its Go to Folder sheet (Cmd+Shift+G, a text field
after a "GoToWindow" sheet), the name into Save As. The Open panel takes the file's whole path in Go to Folder.
A "replace it?" alert is never answered.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from row_bot.computer_use import recipes
from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow

pytestmark = [pytest.mark.subsystem]

DOC, SAVE, OPEN = 7201, 7202, 7204


def _field(window: FakeWindow, label: str) -> FakeControl:
    return next(control for control in window.controls if control.role == "AXTextField"
                and control.label.startswith(label))


def _go_to_sheet(desk: FakeDesktop, window: FakeWindow) -> None:
    """Cmd+Shift+G: the Go to Folder sheet, listed in the Save or Open window's own tree as Cua reads it."""

    window.controls += [FakeControl("AXSheet", "GoToWindow", (100, 20, 400, 200)),
                        FakeControl("AXButton", "Close", (110, 30, 20, 20)),
                        FakeControl("AXTextField", "PathTextField", (120, 60, 360, 26))]


def _went_to(window: FakeWindow) -> str | None:
    """Return in a Go to Folder sheet: where it went (the sheet closes), or None when none is open."""

    sheet = next((n for n, control in enumerate(window.controls) if control.label == "GoToWindow"), None)
    if sheet is None:
        return None
    place = window.controls[sheet + 2].value
    del window.controls[sheet:sheet + 3]
    return place


def _textedit(desktop: FakeDesktop, *, existing: Path | None = None) -> FakeWindow:
    where: dict[str, str] = {"folder": "/Users/name/Documents"}

    def save_sheet(desk: FakeDesktop, _window: FakeWindow) -> None:
        def enter(desk: FakeDesktop, sheet: FakeWindow) -> None:
            went = _went_to(sheet)
            if went is not None:
                where["folder"] = went
                return
            target = Path(where["folder"]) / _field(sheet, "Save As:").value
            if target.exists():
                sheet.controls += [
                    FakeControl("AXStaticText", f"\u201c{target.name}\u201d already exists. Do you want to replace it?",
                                (20, 200, 400, 20)),
                    FakeControl("AXButton", "Cancel", (200, 240, 80, 26)),
                    FakeControl("AXButton", "Replace", (300, 240, 80, 26))]
                return
            target.write_text("Sheet test", encoding="utf-8")
            desk.close_window(SAVE)
            desk.window(DOC).title = target.name

        desk.open_window(FakeWindow(7200_0001, SAVE, "TextEdit", "Save", (200, 100, 600, 300), owner=DOC, controls=[
            FakeControl("AXSheet", "save", (0, 0, 600, 300)),
            FakeControl("AXTextField", "Save As:", (120, 30, 300, 24), value="Untitled"),
            FakeControl("AXPopUpButton", "Where:", (120, 70, 300, 24), value="Documents"),
            FakeControl("AXButton", "Cancel", (380, 260, 80, 26)),
            FakeControl("AXButton", "Save", (480, 260, 80, 26))],
            on_keys={"cmd+shift+g": _go_to_sheet, "return": enter}))

    def open_panel(desk: FakeDesktop, _window: FakeWindow) -> None:
        def enter(desk: FakeDesktop, panel: FakeWindow) -> None:
            went = _went_to(panel)
            if went is not None:
                where["selected"] = went
                return
            desk.close_window(OPEN)
            desk.window(DOC).title = Path(where["selected"]).name

        desk.open_window(FakeWindow(7200_0001, OPEN, "TextEdit", "Open", (200, 100, 700, 450), owner=DOC, controls=[
            FakeControl("AXTextField", "Documents", (20, 60, 200, 20)),
            FakeControl("AXButton", "Cancel", (480, 410, 80, 26)),
            FakeControl("AXButton", "Open", (580, 410, 80, 26))],
            on_keys={"cmd+shift+g": _go_to_sheet, "return": enter}))

    window = FakeWindow(7200_0001, DOC, "TextEdit", "Untitled", (100, 100, 900, 600), controls=[
        FakeControl("AXTextArea", "", (10, 60, 860, 480), value="Sheet test")],
        menu={"File > Save As...": save_sheet, "File > Open...": open_panel})
    desktop.windows = [window]
    desktop.apps = {7200_0001: "TextEdit"}
    if existing is not None:
        existing.write_text("already here", encoding="utf-8")
    return window


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(recipes, "_mac", lambda: True)


def _ready(turn) -> None:
    turn.mode = "full"
    turn.call("screenshot", app="TextEdit")


def _did(desktop: FakeDesktop) -> list[str]:
    return [" > ".join(entry["path"]) if entry["kind"] == "menu" else
            "+".join(entry["keys"]) if entry["kind"] == "key" else f"set {entry['control']}"
            for entry in desktop.inputs if entry["kind"] in {"menu", "key", "set_value"}]


def test_save_as_on_a_mac_sets_the_folder_in_go_to_folder_and_the_name_in_save_as(turn, desktop, tmp_path, mac):
    _textedit(desktop)
    _ready(turn)
    target = tmp_path / "fresh.rtf"

    said = turn.call("save_as", path=str(target))

    assert target.read_text(encoding="utf-8") == "Sheet test"
    assert _did(desktop) == ["File > Save As...", "cmd+shift+g", "set PathTextField", "return", "set Save As:",
                             "return"]
    assert f"Saved as {target}." in said


def test_save_as_on_a_mac_stops_at_the_replace_alert(turn, desktop, tmp_path, mac):
    target = tmp_path / "existing.rtf"
    _textedit(desktop, existing=target)
    _ready(turn)

    said = turn.call("save_as", path=str(target))

    assert "A prompt asks whether to replace existing.rtf" in said and "never answers it" in said
    assert target.read_text(encoding="utf-8") == "already here"
    assert not [step for step in _did(desktop) if step == "Replace"]


def test_open_file_on_a_mac_goes_to_the_file_in_the_open_panel(turn, desktop, tmp_path, mac):
    target = tmp_path / "notes.txt"
    target.write_text("notes", encoding="utf-8")
    _textedit(desktop)
    _ready(turn)

    said = turn.call("open_file", path=str(target))

    assert _did(desktop) == ["File > Open...", "cmd+shift+g", "set PathTextField", "return", "return"]
    assert 'Opened notes.txt: this is "notes.txt" now.' in said


# ── The recorded shapes themselves (tests/fixtures/computer_use/mac_textedit_sheets.json) ────────────────────────

_RECORDED = json.loads((Path(__file__).parents[2] / "fixtures" / "computer_use" / "mac_textedit_sheets.json")
                       .read_text(encoding="utf-8"))["shapes"]


def _shot(name: str) -> SimpleNamespace:
    shape = _RECORDED[name]
    return SimpleNamespace(window=SimpleNamespace(title=shape["window"]), elements=tuple(
        SimpleNamespace(index=number, value="", **element) for number, element in enumerate(shape["elements"])))


def test_the_recorded_save_sheet_has_the_name_box_and_no_go_to_box():
    assert recipes._name_box(_shot("save_sheet")).label == "Save As:"
    assert recipes._go_to_box(_shot("save_sheet")) is None


@pytest.mark.parametrize("name", ["save_sheet_with_go_to_folder", "save_sheet_after_folder_typed"])
def test_the_recorded_go_to_folder_box_is_found_also_once_its_label_is_a_path(name):
    box = recipes._go_to_box(_shot(name))
    assert box is not None and box.role == "AXTextField" and box.in_dialog


def test_the_recorded_replace_alert_stops_the_recipe_and_the_keep_sheet_does_not():
    assert recipes._asks_to_replace(_shot("replace_alert_in_document_window"))
    assert not recipes._asks_to_replace(_shot("save_sheet"))
    assert not recipes._asks_to_replace(_shot("keep_or_delete_sheet"))
