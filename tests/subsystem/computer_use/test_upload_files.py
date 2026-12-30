"""upload_files (5.6 S5): files onto a web page through its upload button and the Open window it opens.

The files leave this computer, so it asks first by the chat's approval level, naming them, before any input.
Each file must be there, outside Row-Bot's private data, and all in one folder; several are chosen by typing
the folder, then their quoted names.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from row_bot.computer_use import recipes
from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.test_task_suite import questions_asked

pytestmark = [pytest.mark.subsystem]

PAGE, PICKER = 7301, 7302


def _page(desktop: FakeDesktop) -> dict[str, list[str]]:
    """A browser page whose Upload button opens Windows' Open window; what the page got."""

    got: dict[str, list[str]] = {"files": []}

    def pick(desk: FakeDesktop, _window: FakeWindow) -> None:
        here: dict[str, str] = {"folder": ""}

        def enter(desk: FakeDesktop, dialog: FakeWindow) -> None:
            box = next(control for control in dialog.controls if control.label == "File name:")
            typed = box.value
            if Path(typed).is_dir():
                here["folder"], box.value = typed, ""
                return
            names = [part for part in typed.split('"') if part.strip()] if '"' in typed else [typed]
            got["files"] = [str(Path(here["folder"]) / name) if here["folder"] else name for name in names]
            desk.close_window(PICKER)

        desk.open_window(FakeWindow(7300_0001, PICKER, "msedge.exe", "Open", (150, 150, 800, 520), owner=PAGE,
                                    controls=[FakeControl("ListItem", "Videos", (200, 80, 300, 24)),
                                              FakeControl("Edit", "File name:", (120, 420, 500, 28)),
                                              FakeControl("Button", "Open", (640, 470, 90, 30))],
                                    on_keys={"return": enter}))

    desktop.windows = [FakeWindow(7300_0001, PAGE, "msedge.exe", "Upload videos - Studio - Microsoft Edge",
                                  (0, 0, 1200, 800), controls=[
                                      FakeControl("Button", "Select files", (500, 400, 160, 40), on_click=pick)])]
    desktop.apps = {7300_0001: "Microsoft Edge"}
    return got


def _files(folder: Path, *names: str) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_bytes(b"video")
    return [folder / name for name in names]


def _button(said: str) -> int:
    return int(said.split('"Select files"')[0].rsplit("[", 1)[1].split("]")[0])


def test_upload_files_asks_naming_the_files_then_chooses_them(turn, desktop, tmp_path):
    got = _page(desktop)
    clip, = _files(tmp_path / "Videos", "clip.mp4")
    turn.mode, turn.answers = "approve", [True, True]
    seen = turn.call("screenshot", app="Microsoft Edge")

    said = turn.call("upload_files", id=_button(seen), path=str(clip))

    assert questions_asked(turn)[1] == "Send from Microsoft Edge?"
    assert turn.asked[1]["description"].startswith("Row-Bot will upload a file (clip.mp4) in Microsoft Edge")
    assert got["files"] == [str(clip)]
    assert "Chose 1 file for the page: clip.mp4. Check the page lists them" in said


def test_several_files_are_chosen_by_their_folder_then_their_quoted_names(turn, desktop, tmp_path):
    got = _page(desktop)
    files = _files(tmp_path / "Videos", "one.mp4", "two.mp4")
    turn.mode = "full"
    seen = turn.call("screenshot", app="Microsoft Edge")

    said = turn.call("upload_files", id=_button(seen), path="\n".join(map(str, files)))

    assert got["files"] == [str(file) for file in files]
    assert "Chose 2 files for the page: one.mp4, two.mp4." in said


def test_the_card_names_every_file_however_many_there_are(turn, desktop, tmp_path):
    _page(desktop)
    clips = _files(tmp_path / "Videos", *(f"a clip with quite a long name, number {number}.mp4" for number in range(12)))
    turn.mode, turn.answers = "approve", [True, False]
    seen = turn.call("screenshot", app="Microsoft Edge")

    turn.call("upload_files", id=_button(seen), path="\n".join(map(str, clips)))

    card = turn.asked[1]
    assert all(clip.name in card["description"] and clip.name in card["args"]["action"] for clip in clips)


def test_a_declined_card_clicks_nothing(turn, desktop, tmp_path):
    got = _page(desktop)
    clip, = _files(tmp_path / "Videos", "clip.mp4")
    turn.mode, turn.answers = "approve", [True, False]
    seen = turn.call("screenshot", app="Microsoft Edge")

    said = turn.call("upload_files", id=_button(seen), path=str(clip))

    assert "did not run" in said and got["files"] == []
    assert not [entry for entry in desktop.inputs if entry["kind"] in {"click", "key"}]


def test_files_that_cant_go_are_refused_before_any_card(turn, desktop, tmp_path, monkeypatch):
    _page(desktop)
    one, = _files(tmp_path / "a", "one.mp4")
    two, = _files(tmp_path / "b", "two.mp4")
    from row_bot import data_paths

    data = tmp_path / "data"
    monkeypatch.setattr(data_paths, "private_data_dirs", lambda: [data])
    secret, = _files(data, "threads.db")
    turn.mode, turn.answers = "approve", [True]
    seen = turn.call("screenshot", app="Microsoft Edge")
    button = _button(seen)

    said = [turn.call("upload_files", id=button, path=f"{one}\n{two}"),
            turn.call("upload_files", id=button, path=str(tmp_path / "missing.mp4")),
            turn.call("upload_files", path=str(one)),
            turn.call("upload_files", id=button, path=str(secret))]

    assert said[0].startswith("Error: upload_files takes files from one folder at a time.")
    assert said[1].startswith("Error: There's no file at")
    assert said[2].startswith("Error: upload_files needs the id of the page's upload button.")
    assert said[3].startswith("Blocked: That's in Row-Bot's private data folder")
    assert len(turn.asked) == 1 and not [entry for entry in desktop.inputs if entry["kind"] in {"click", "key"}]


def test_on_a_mac_one_file_at_a_time(turn, desktop, tmp_path, monkeypatch):
    _page(desktop)
    monkeypatch.setattr(recipes, "_mac", lambda: True)
    files = _files(tmp_path / "Videos", "one.mp4", "two.mp4")
    turn.mode = "full"
    seen = turn.call("screenshot", app="Microsoft Edge")

    said = turn.call("upload_files", id=_button(seen), path="\n".join(map(str, files)))

    assert said.startswith("Error: On a Mac, upload_files takes one file at a time.")
