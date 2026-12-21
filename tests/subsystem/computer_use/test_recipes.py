"""Recipes for chores every app shares (5.6 S5): save_as, open_file and close.

Each recipe is computer use's own actions in a row, each checked as a call of its own, and a recipe that stops
says how far it got. It never answers a "replace the file?" or "save changes?" prompt, and it never saves into
or opens Row-Bot's private data folder.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn

pytestmark = [pytest.mark.subsystem]

NOTEPAD, DIALOG, PROMPT = 6101, 6102, 6103


def _value(window: FakeWindow, label: str) -> str:
    return next(control.value for control in window.controls if control.label == label)


def _file_dialog(title: str, on_enter, secret: bool = False) -> FakeWindow:
    """Windows' own Save As or Open window: a folder list above the File name box."""

    return FakeWindow(6001, DIALOG, "notepad.exe", title, (150, 150, 800, 520), owner=NOTEPAD, controls=[
        *(FakeControl("ListItem", f"Draft {n}.txt", (200, 80 + 30 * n, 300, 24)) for n in range(6)),
        FakeControl("Edit", "File name:", (120, 420, 500, 28), password=secret),
        FakeControl("Button", "Save" if "Save" in title else "Open", (520, 470, 100, 30)),
        FakeControl("Button", "Cancel", (640, 470, 100, 30)),
    ], on_keys={"return": on_enter})


def _notepad(desktop: FakeDesktop, *, unsaved: bool = False, replace: bool = False,
             secret: bool = False) -> FakeWindow:
    def save(desk: FakeDesktop, dialog: FakeWindow) -> None:
        target = Path(_value(dialog, "File name:"))
        if replace and target.exists():
            desk.open_window(FakeWindow(6001, PROMPT, "notepad.exe", "Confirm Save As", (300, 300, 420, 160),
                                        owner=DIALOG, controls=[
                                            FakeControl("Text", f"{target.name} already exists.\nDo you want to "
                                                        "replace it?", (20, 20, 380, 40)),
                                            FakeControl("Button", "Yes", (200, 110, 90, 30)),
                                            FakeControl("Button", "No", (300, 110, 90, 30))]))
            return
        target.write_text("hello", encoding="utf-8")
        desk.close_window(DIALOG)
        desk.window(NOTEPAD).title = f"{target.stem} - Notepad"

    def open_file(desk: FakeDesktop, dialog: FakeWindow) -> None:
        target = Path(_value(dialog, "File name:"))
        desk.close_window(DIALOG)
        desk.window(NOTEPAD).title = f"{target.stem} - Notepad"

    def close(desk: FakeDesktop, _window: FakeWindow) -> None:
        if unsaved:
            desk.open_window(FakeWindow(6001, PROMPT, "notepad.exe", "Notepad", (300, 300, 420, 160),
                                        owner=NOTEPAD, controls=[
                                            FakeControl("Text", "Do you want to save changes to Untitled?",
                                                        (20, 20, 380, 40)),
                                            FakeControl("Button", "Save", (100, 110, 90, 30)),
                                            FakeControl("Button", "Don't save", (200, 110, 90, 30))]))
        else:
            desk.close_window(NOTEPAD)

    window = FakeWindow(6001, NOTEPAD, "notepad.exe", "Untitled - Notepad", (100, 100, 900, 600), controls=[
        FakeControl("Edit", "Text editor", (10, 60, 860, 480), value="hello")], on_keys={
        "ctrl+shift+s": lambda desk, _w: desk.open_window(_file_dialog("Save as", save, secret)),
        "ctrl+o": lambda desk, _w: desk.open_window(_file_dialog("Open", open_file)),
        "alt+f4": close})
    desktop.windows = [window]
    desktop.apps = {6001: "Notepad"}
    return window


def _ready(turn: Turn) -> None:
    turn.mode = "full"
    turn.call("screenshot", app="Notepad")


def test_save_as_opens_the_dialog_types_the_full_path_and_checks_the_file_is_there(turn, desktop, tmp_path):
    _notepad(desktop)
    _ready(turn)
    target = tmp_path / "notes.txt"

    said = turn.call("save_as", path=str(target))

    lines = said.splitlines()
    assert lines[0].startswith('Step 1: Pressed Ctrl+Shift+S. A new Notepad window opened: "Save as"')
    assert lines[1].startswith("Step 2: ") and lines[2].startswith("Step 3: Pressed Enter.")
    assert f"Saved as {target}." in said
    assert target.read_text(encoding="utf-8") == "hello"
    assert desktop.window(NOTEPAD).title == "notes - Notepad"


def test_save_as_never_answers_a_replace_prompt_and_says_how_far_it_got(turn, desktop, tmp_path):
    _notepad(desktop, replace=True)
    target = tmp_path / "notes.txt"
    target.write_text("keep me", encoding="utf-8")
    _ready(turn)

    said = turn.call("save_as", path=str(target))

    assert said.splitlines()[2].startswith("Step 3: Pressed Enter.")
    assert "A prompt asks whether to replace notes.txt, which is there already. The recipe never answers it" in said
    assert target.read_text(encoding="utf-8") == "keep me"
    assert not [entry for entry in desktop.inputs if entry["kind"] == "click"]


def test_a_path_in_row_bots_private_data_is_refused_before_any_input(turn, desktop, monkeypatch, tmp_path):
    from row_bot import data_paths

    private = tmp_path / "private"
    monkeypatch.setattr(data_paths, "private_data_dirs", lambda: [private])
    _notepad(desktop)
    _ready(turn)
    sent = len(desktop.inputs)

    said = turn.call("save_as", path=str(private / "memory.db"))

    assert said.startswith("Blocked: That's in Row-Bot's private data folder")
    assert "Row-Bot's private data folder" in said and len(desktop.inputs) == sent


def test_a_later_step_the_gates_refuse_ends_the_recipe_there(turn, desktop, tmp_path):
    """The File name box marked as a secret field: step 2's typing is refused as any typing there would be."""
    _notepad(desktop, secret=True)
    _ready(turn)

    said = turn.call("save_as", path=str(tmp_path / "notes.txt"))

    lines = said.splitlines()
    assert lines[0].startswith('Step 1: Pressed Ctrl+Shift+S. A new Notepad window opened: "Save as"')
    assert lines[1].startswith("Step 2: ") and "password field" in lines[1] and "Nothing after it was done." in said
    assert not (tmp_path / "notes.txt").exists()
    assert not [entry for entry in desktop.inputs if entry["kind"] == "key" and entry["keys"] in (["return"],)]


def test_open_file_opens_the_file_through_the_open_window(turn, desktop, tmp_path):
    _notepad(desktop)
    target = tmp_path / "plan.txt"
    target.write_text("plan", encoding="utf-8")
    _ready(turn)

    said = turn.call("open_file", path=str(target))

    assert said.splitlines()[0].startswith('Step 1: Pressed Ctrl+O. A new Notepad window opened: "Open"')
    assert 'Opened plan.txt: this is "plan - Notepad" now.' in said


def test_open_file_needs_a_file_that_is_there(turn, desktop, tmp_path):
    _notepad(desktop)
    _ready(turn)

    said = turn.call("open_file", path=str(tmp_path / "missing.txt"))

    assert "There's no file at" in said and not [entry for entry in desktop.inputs if entry["kind"] == "key"]


def test_close_closes_the_window(turn, desktop):
    _notepad(desktop)
    _ready(turn)

    said = turn.call("close")

    assert said.splitlines()[0].startswith("Step 1: Pressed Alt+F4.")
    assert said.endswith('Closed "Untitled - Notepad".')
    assert all(window.window_id != NOTEPAD for window in desktop.windows)


def test_close_leaves_a_save_changes_prompt_to_the_model(turn, desktop):
    _notepad(desktop, unsaved=True)
    _ready(turn)

    said = turn.call("close")

    assert '"Untitled - Notepad" didn\'t close: it may ask what to do with unsaved changes ("Notepad").' in said
    assert "never answers that" in said
    assert any(window.window_id == NOTEPAD for window in desktop.windows)
    assert not [entry for entry in desktop.inputs if entry["kind"] == "click"]


def test_save_as_on_a_mac_says_to_use_the_sheet_step_by_step(turn, desktop, monkeypatch, tmp_path):
    _notepad(desktop)
    _ready(turn)
    monkeypatch.setattr("platform.system", lambda: "Darwin")

    said = turn.call("save_as", path=str(tmp_path / "notes.txt"))

    assert "save_as works with Windows' Save As and Open windows so far" in said


@pytest.mark.parametrize("front", [(7101, 7001, "Inbox - Mailer"), (8101, 8001, "Row-Bot")],
                         ids=["the person's other app", "Row-Bot itself"])
def test_close_never_sends_alt_f4_while_another_window_is_in_front(turn, desktop, front):
    """Alt+F4 goes to whatever window is in front: checked just before the key, after Notepad was raised."""
    _notepad(desktop)
    desktop.windows.append(FakeWindow(front[1], front[0], "other.exe", front[2], (0, 0, 800, 600)))
    _ready(turn)
    real = desktop.foreground
    desktop.foreground = lambda: (front[0], front[1], 0)  # It took the front as the key was about to go.
    try:
        said = turn.call("close")
    finally:
        desktop.foreground = real

    assert said.startswith("Error: Alt+F4 closes the window in front, and that isn't Notepad or a window of its own,")
    assert not [entry for entry in desktop.inputs if entry["kind"] == "key"]
    assert {window.window_id for window in desktop.windows} >= {NOTEPAD, front[0]}
