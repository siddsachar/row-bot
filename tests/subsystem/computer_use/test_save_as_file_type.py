"""save_as saves the type its name asks for, and says so only once the file holds it (5.6, T22).

Paint keeps the type it saved last in its Save As window and writes that under whatever name it's given: a JPEG
named k3.png. The recipe sets "Save as type" to the name's type before the name goes in, saves nothing when the
list has no such type, and after saving reads the file's first bytes: "Saved as" only when they match.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn

pytestmark = [pytest.mark.subsystem]

PAINT, DIALOG = 6201, 6202
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 24
TYPES = {"PNG (*.png)": PNG, "JPEG (*.jpg;*.jpeg;*.jpe;*.jfif)": JPEG, "Monochrome Bitmap (*.bmp;*.dib)": b"BM\x00"}


def _value(window: FakeWindow, label: str) -> str:
    return next(control.value for control in window.controls if control.label == label)


def _set(control: FakeControl, value: str, *, takes: bool = True):
    def choose(_desk: FakeDesktop, _window: FakeWindow) -> None:
        if takes:
            control.value = value

    return choose


def _paint(desktop: FakeDesktop, *, last_type: str = "JPEG (*.jpg;*.jpeg;*.jpe;*.jfif)", listed: bool = True,
           type_box: bool = True, takes: bool = True, type_first: bool = False, writes: bytes | None = None,
           types: tuple[str, ...] = tuple(TYPES)) -> None:
    """Paint, whose Save As window remembers the type it saved last (*last_type*) and writes that.

    *listed*: the type list's choices are in the window's controls as they are (a Win32 combobox's list in UI
    Automation); else they show once the list is clicked open. *takes*: choosing one changes the type. *writes*:
    the bytes it writes whatever the type (an app with no type list)."""

    def save(desk: FakeDesktop, dialog: FakeWindow) -> None:
        target = Path(_value(dialog, "File name:"))
        chosen = _value(dialog, "Save as type:") if type_box else ""
        target.write_bytes(writes if writes is not None else TYPES[chosen])
        desk.close_window(DIALOG)
        desk.window(PAINT).title = f"{target.name} - Paint"

    def dialog() -> FakeWindow:
        kind = FakeControl("ComboBox", "Save as type:", (120, 460, 500, 28), value=last_type)
        choices = [FakeControl("ListItem", label, (120, 490 + 24 * n, 500, 22), on_click=_set(kind, label, takes=takes))
                   for n, label in enumerate(types)]
        if not listed:
            kind.on_click = lambda _desk, window: window.controls.extend(
                item for item in choices if item not in window.controls)
        name = FakeControl("Edit", "File name:", (120, 420, 500, 28))
        boxes = [kind, name] if type_first else [name, kind]
        return FakeWindow(6001_0001, DIALOG, "mspaint.exe", "Save as", (150, 150, 800, 620), owner=PAINT, controls=[
            *(FakeControl("ListItem", f"Picture {n}.png", (200, 80 + 30 * n, 300, 24)) for n in range(4)),
            *(boxes if type_box else [name]),
            *(choices if type_box and listed else []),
            FakeControl("Button", "Save", (520, 570, 100, 30)),
            FakeControl("Button", "Cancel", (640, 570, 100, 30)),
        ], on_keys={"return": save})

    desktop.windows = [FakeWindow(6001_0001, PAINT, "mspaint.exe", "Untitled - Paint", (100, 100, 900, 700), controls=[
        FakeControl("Pane", "Canvas", (10, 120, 860, 520))],
        on_keys={"ctrl+shift+s": lambda desk, _w: desk.open_window(dialog())})]
    desktop.apps = {6001_0001: "Paint"}


def _ready(turn: Turn) -> None:
    turn.mode = "full"
    turn.call("screenshot", app="Paint")


def _clicked(desktop: FakeDesktop) -> list[str]:
    return [entry["control"] for entry in desktop.inputs if entry["kind"] == "click"]


def _pressed_enter(desktop: FakeDesktop) -> bool:
    return any(entry["kind"] == "key" and entry.get("keys") == ["return"] for entry in desktop.inputs)


def test_save_as_chooses_the_type_the_name_asks_for_before_saving(turn, desktop, tmp_path):
    _paint(desktop)
    _ready(turn)
    target = tmp_path / "k3.png"

    said = turn.call("save_as", path=str(target))

    assert _clicked(desktop) == ["PNG (*.png)"]
    assert target.read_bytes().startswith(b"\x89PNG")
    assert _says(said, f"Saved as {target}.")


def test_save_as_opens_the_type_list_when_its_choices_are_not_shown(turn, desktop, tmp_path):
    _paint(desktop, listed=False)
    _ready(turn)
    target = tmp_path / "k3.png"

    said = turn.call("save_as", path=str(target))

    assert _clicked(desktop) == ["Save as type:", "PNG (*.png)"]
    assert target.read_bytes().startswith(b"\x89PNG") and _says(said, f"Saved as {target}.")


def test_save_as_leaves_a_type_that_is_right_already(turn, desktop, tmp_path):
    _paint(desktop, last_type="PNG (*.png)")
    _ready(turn)
    target = tmp_path / "k3.png"

    said = turn.call("save_as", path=str(target))

    assert _clicked(desktop) == [] and _says(said, f"Saved as {target}.")


def test_save_as_saves_nothing_when_the_type_list_has_no_type_for_the_name(turn, desktop, tmp_path):
    _paint(desktop)
    _ready(turn)
    target = tmp_path / "k3.webp"

    said = turn.call("save_as", path=str(target))

    assert "Save as type has no choice for .webp files (PNG (*.png); JPEG (*.jpg;*.jpeg;*.jpe;*.jfif);" in said
    assert "so nothing was saved" in said and "Saved as" not in said
    assert not target.exists() and not _pressed_enter(desktop)


def test_save_as_takes_all_files_when_no_type_names_the_suffix(turn, desktop, tmp_path):
    _paint(desktop, last_type="Text documents (*.txt)", types=("Text documents (*.txt)", "All files (*.*)"),
           writes=b"# notes\n")
    _ready(turn)
    target = tmp_path / "notes.md"

    said = turn.call("save_as", path=str(target))

    assert _clicked(desktop) == ["All files (*.*)"] and _says(said, f"Saved as {target}.")


def test_a_file_of_another_type_under_the_name_is_never_called_saved(turn, desktop, tmp_path):
    """The type list doesn't take the choice: the file Paint writes is checked by its own first bytes."""
    _paint(desktop, takes=False)
    _ready(turn)
    target = tmp_path / "k3.png"

    said = turn.call("save_as", path=str(target))

    assert _says(said, "Save as type still says \"JPEG (*.jpg;*.jpeg;*.jpe;*.jfif)\" after choosing "
                         "\"PNG (*.png)\", so nothing was saved. Take a screenshot and choose the type there.")
    assert not target.exists() and not _pressed_enter(desktop)


@pytest.mark.parametrize(("writes", "says"), [
    (JPEG, "Saved, but the file holds a JPEG picture, not PNG: choose PNG in Save as type and save again."),
    (b"<svg/>", "Saved, but the file isn't a PNG file: choose PNG in Save as type and save again."),
    (b"", "the file at {target} is empty: take a screenshot to see what happened."),
], ids=["a JPEG", "unknown bytes", "empty"])
def test_save_as_reads_the_saved_file_before_saying_saved(turn, desktop, tmp_path, writes, says):
    _paint(desktop, type_box=False, writes=writes)
    _ready(turn)
    target = tmp_path / "k3.png"

    said = turn.call("save_as", path=str(target))

    assert _says(said, says.format(target=target)) and "Saved as" not in said


def test_an_empty_text_file_is_saved_and_said_to_be_empty(turn, desktop, tmp_path):
    """A text file may be empty: saved, and said so."""
    _paint(desktop, type_box=False, writes=b"")
    _ready(turn)
    target = tmp_path / "blank.txt"

    said = turn.call("save_as", path=str(target))

    assert _says(said, f"Saved as {target}, an empty file.")


def test_the_file_name_box_is_never_the_save_as_type_list(turn, desktop, tmp_path):
    """Windows' "Save as type:" list listed before the File name box: the path still goes into File name."""
    _paint(desktop, last_type="PNG (*.png)", type_first=True)
    _ready(turn)
    target = tmp_path / "k3.png"

    said = turn.call("save_as", path=str(target))

    assert target.read_bytes().startswith(b"\x89PNG") and _says(said, f"Saved as {target}.")


def _says(said: str, outcome: str) -> bool:
    """The recipe's last line, before the window it leaves is described."""
    return outcome in said
