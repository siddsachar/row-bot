"""Windows' limits on where it starts a program, said in plain words before anything starts.

Windows refuses a program whose path is over 259 characters (WinError 206) and a working folder
over 258 (WinError 267), with long paths turned on or not. Row-Bot says which folder to move,
and how short its path must be, instead.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from row_bot import windows_start_paths as paths

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(paths, "_WINDOWS", True)


def _deep(base: Path, length: int) -> Path:
    """A path of exactly ``length`` characters under ``base``."""
    path = base / ("p" * (length - len(str(base)) - 1))
    assert len(str(path)) == length
    return path


def test_a_short_name_is_twelve_digits_that_the_same_parts_always_give():
    name = paths.short_name("plugin", "operation")
    assert len(name) == 12 and name.isdigit()
    assert paths.short_name("plugin", "operation") == name
    assert paths.short_name("plugin", "other") != name


def test_paths_within_the_limits_start_and_only_windows_has_limits(windows, tmp_path, monkeypatch):
    assert paths.refusal("it", program=_deep(tmp_path, 259), folder=_deep(tmp_path, 258)) is None
    monkeypatch.setattr(paths, "_WINDOWS", False)
    assert paths.refusal("it", program=_deep(tmp_path, 400), folder=_deep(tmp_path, 400)) is None
    paths.check_start("it", program=_deep(tmp_path, 400))


def test_a_long_program_path_says_its_length_and_how_short_the_data_folder_must_be(windows, tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    monkeypatch.delenv("ROW_BOT_DOWNLOADS_DIR", raising=False)
    program = _deep(data, 262)

    with pytest.raises(paths.StartPathTooLong) as refused:
        paths.check_start("this app", program=program)

    words = str(refused.value)
    assert words.startswith("Row-Bot can't start this app: its program's path is 262 characters, "
                            "longer than Windows allows (259).")
    assert f"Move Row-Bot's data folder to a shorter path of {len(str(data)) - 3} characters or fewer" in words
    assert str(tmp_path) not in words  # Lengths, never the paths.


def test_a_library_has_a_shorter_limit_than_the_program_that_loads_it(windows, tmp_path, monkeypatch):
    """A program at 255 characters fits, but Windows won't load the longer-named library beside it."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    assert paths.refusal("it", program=_deep(tmp_path, 240), library=_deep(tmp_path, 250)) is None
    words = paths.refusal("it", program=_deep(tmp_path, 255), library=_deep(tmp_path, 256))
    assert "its longest file's path is 256 characters, longer than Windows allows (250)." in words
    assert f"of {len(str(tmp_path)) - 6} characters or fewer" in words


def test_the_folder_furthest_over_its_limit_is_the_one_named(windows, tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    words = paths.refusal("it", program=_deep(tmp_path, 260), folder=_deep(tmp_path, 270))
    assert "its folder path is 270 characters, longer than Windows allows (258)." in words
    assert f"of {len(str(tmp_path)) - 12} characters or fewer" in words


def test_a_program_in_the_models_folder_points_to_settings_storage(windows, tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    models = tmp_path / "models"
    monkeypatch.setenv("ROW_BOT_DOWNLOADS_DIR", str(models))

    words = paths.refusal("its runtime", program=_deep(models, 265))

    assert "Choose a models folder with a shorter path" in words and "Settings › Storage" in words
    assert f"of {len(str(models)) - 6} characters or fewer" in words
    assert paths.remedy(_deep(models, 265), 6) == ("models", len(str(models)) - 6)


def test_a_path_in_neither_of_row_bots_folders_says_to_move_it(windows, tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    words = paths.refusal("this MCP server", folder=_deep(tmp_path / "elsewhere", 300))
    assert words.endswith("Move it to a folder with a shorter path, 42 characters shorter at least.")
