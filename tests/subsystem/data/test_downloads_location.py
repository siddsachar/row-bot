"""The models-and-runtimes location (SB1, S8) and the one free-space check (S6).

Row-Bot keeps what it downloads in one place, the data folder until the person moves it. A move checks the room
first, copies, points the records that name a file there at the copy, switches and deletes the old copies; it can be
cancelled until it switches, and then nothing changed. Every big write asks the free-space check first and says
plainly what is missing.
"""

from __future__ import annotations

import errno
import json
from pathlib import Path

import pytest

from row_bot import data_paths, disk_space, downloads_location

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def data(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(folder))
    monkeypatch.delenv(data_paths.DOWNLOADS_DIR_ENV, raising=False)
    monkeypatch.setattr(downloads_location, "_MOVE", downloads_location.Move())
    yield folder
    downloads_location.wait(10)


def _write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _downloads(root: Path) -> None:
    """A data folder with a runtime, Learning's runtime, a local model, ffmpeg and a voice model."""
    _write(root / "runtimes" / "node" / "bin" / "node", "node" * 100)
    _write(root / "runtimes" / "node" / "manifest.json",
           json.dumps({"root": str((root / "runtimes" / "node").absolute()), "version": "22"}))
    _write(root / "runtimes" / "learning" / "engine.txt", "learning stays")
    _write(root / "local_models" / "qwen.gguf", "model" * 200)
    _write(root / "ffmpeg" / "ffmpeg.exe", "ff")
    _write(root / "cache" / "sensevoice" / "model.onnx", "sv")
    _write(root / "voice_settings.json",
           json.dumps({"sensevoice_model_path": str((root / "cache" / "sensevoice" / "model.onnx").absolute())}))
    _write(root / "memory.db", "never moves")


def _move(chosen: Path | None) -> downloads_location.Plan:
    plan = downloads_location.start(chosen)
    downloads_location.wait(30)
    return plan


# ── The free-space check ────────────────────────────────────────────────────


def test_a_big_write_is_refused_before_it_starts_with_what_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(disk_space, "free_bytes", lambda _path: 3_100_000_000)

    assert disk_space.shortfall(tmp_path, 1_000_000_000) is None, "room for it and the margin"
    with pytest.raises(disk_space.NotEnoughSpace) as refused:
        disk_space.require(tmp_path / "not-made-yet" / "model.gguf", 8_300_000_000)

    error = refused.value
    assert error.errno == errno.ENOSPC and disk_space.disk_full(error)
    assert str(error).startswith("Needs 9.4 GB, 3.1 GB free on "), "the size with the margin, then what is free"
    assert disk_space.size_words(0) == "0 MB" and disk_space.size_words(38_000_000) == "38 MB"
    assert disk_space.size_words(1_375_500_000_000) == "1.4 TB"


# ── Where the models and runtimes are ───────────────────────────────────────


def test_the_location_is_the_data_folder_until_the_person_chooses_another(data, tmp_path, monkeypatch):
    assert data_paths.downloads_dir() == data
    chosen = tmp_path / "big-drive"
    _write(data / data_paths.DOWNLOADS_LOCATION_FILE, json.dumps({"path": str(chosen)}))
    assert data_paths.downloads_dir() == chosen

    host = tmp_path / "host-downloads"
    monkeypatch.setenv(data_paths.DOWNLOADS_DIR_ENV, str(host))
    assert data_paths.downloads_dir() == host, "a sandbox uses its host's"
    assert downloads_location.plan(tmp_path / "other").problem == "sandbox", "and can't move them"


# ── Moving them ─────────────────────────────────────────────────────────────


def test_moving_copies_everything_points_records_at_the_copy_and_deletes_the_old_copies(data, tmp_path):
    _downloads(data)
    size = downloads_location.size_bytes(data)
    target = tmp_path / "Models"

    plan = _move(target)

    assert plan.ok and plan.target == target and plan.size_bytes == size
    assert downloads_location.status()["state"] == "done"
    assert data_paths.downloads_dir() == target
    assert (target / "runtimes" / "node" / "bin" / "node").read_text(encoding="utf-8") == "node" * 100
    assert (target / "local_models" / "qwen.gguf").is_file() and (target / "ffmpeg" / "ffmpeg.exe").is_file()
    assert json.loads((target / "runtimes" / "node" / "manifest.json").read_text(encoding="utf-8"))["root"] \
        == str((target / "runtimes" / "node").absolute())
    assert json.loads((data / "voice_settings.json").read_text(encoding="utf-8"))["sensevoice_model_path"] \
        == str((target / "cache" / "sensevoice" / "model.onnx").absolute())
    for gone in ("runtimes/node", "local_models", "ffmpeg", "cache/sensevoice"):
        assert not (data / gone).exists(), gone
    assert (data / "runtimes" / "learning" / "engine.txt").is_file(), "Learning's runtime keeps its place"
    assert (data / "memory.db").is_file() and not (target / "memory.db").exists(), "only downloads move"

    back = _move(None)

    assert back.ok and data_paths.downloads_dir() == data
    assert not (data / data_paths.DOWNLOADS_LOCATION_FILE).exists()
    assert (data / "local_models" / "qwen.gguf").is_file()
    assert not target.exists(), "the folder Row-Bot made is removed once it is empty"


def test_a_folder_that_holds_other_files_gets_a_row_bot_folder_inside_it(data, tmp_path):
    _downloads(data)
    chosen = tmp_path / "D-drive"
    _write(chosen / "holiday.jpg", "mine")

    _move(chosen)

    assert data_paths.downloads_dir() == chosen / downloads_location.OWN_FOLDER
    assert (chosen / "holiday.jpg").read_text(encoding="utf-8") == "mine"
    assert (chosen / downloads_location.OWN_FOLDER / "local_models" / "qwen.gguf").is_file()


def test_a_move_is_refused_without_room_or_into_row_bots_own_folders(data, tmp_path, monkeypatch):
    _downloads(data)

    assert downloads_location.plan(data / "local_models" / "x").problem == "inside"
    assert downloads_location.plan(data / "sub").problem == "inside"
    assert downloads_location.plan(None).problem == "same_place"
    monkeypatch.setattr(disk_space, "free_bytes", lambda _path: 10)
    refused = downloads_location.start(tmp_path / "small-drive")

    assert refused.problem == "not_enough_space" and not downloads_location.running()
    assert data_paths.downloads_dir() == data and (data / "local_models" / "qwen.gguf").is_file()


def test_cancelling_a_move_leaves_everything_as_it_was(data, tmp_path, monkeypatch):
    _downloads(data)
    target = tmp_path / "Models"
    copy_file = downloads_location._copy_file

    def cancel_on_first_copy(source, destination):
        downloads_location.cancel()
        copy_file(source, destination)

    monkeypatch.setattr(downloads_location, "_copy_file", cancel_on_first_copy)
    _move(target)

    assert downloads_location.status()["state"] == "cancelled"
    assert data_paths.downloads_dir() == data
    assert (data / "runtimes" / "node" / "bin" / "node").is_file() and (data / "local_models" / "qwen.gguf").is_file()
    assert not any(path.is_file() for path in target.rglob("*")), "the copies made so far are deleted"


def test_old_copies_in_use_go_at_the_idle_pass_but_never_the_current_ones(data, tmp_path):
    old = _write(tmp_path / "old" / "local_models" / "qwen.gguf").parent
    current = _write(data / "local_models" / "keep.gguf").parent
    _write(data / "downloads_leftovers.json", json.dumps([str(old), str(current)]))

    assert downloads_location.remove_leftovers() == 1

    assert not old.exists() and (current / "keep.gguf").is_file()
    assert not (data / "downloads_leftovers.json").exists()
