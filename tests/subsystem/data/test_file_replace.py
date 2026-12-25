"""A save gets through when another program, often a virus scanner, holds the file for a moment on Windows."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from row_bot import file_replace

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _error(winerror: int | None) -> PermissionError:
    error = PermissionError(13, "Access is denied")
    if winerror:
        error.winerror = winerror  # How Windows reports it, on every platform this test runs on.
    return error


@pytest.fixture
def held(monkeypatch):
    """Make the first *times* moves onto *name* fail with *winerror*; the list holds each try."""
    def hold(move: str, name: str, winerror: int | None, times: int) -> list[str]:
        real, tries = getattr(os, move), []

        def refuse(source, target, **kwargs):
            if Path(target).name != name:
                return real(source, target, **kwargs)
            tries.append(str(source))
            if len(tries) <= times:
                raise _error(winerror)
            return real(source, target, **kwargs)

        monkeypatch.setattr(os, move, refuse)
        return tries
    return hold


@pytest.fixture
def waited(monkeypatch) -> list[float]:
    pauses: list[float] = []
    monkeypatch.setattr(time, "sleep", pauses.append)
    return pauses


@pytest.mark.parametrize("winerror", [5, 32])
@pytest.mark.parametrize("move", ["replace", "rename"])
def test_a_file_held_for_a_moment_is_moved_once_it_is_free(tmp_path, held, waited, move, winerror):
    (tmp_path / "new").write_text("new", encoding="utf-8")
    tries = held(move, "kept", winerror, times=2)

    getattr(file_replace, move)(tmp_path / "new", tmp_path / "kept")

    assert (tmp_path / "kept").read_text(encoding="utf-8") == "new" and not (tmp_path / "new").exists()
    assert len(tries) == 3 and sum(waited) < 0.5


def test_a_file_that_stays_held_fails_with_windows_own_error_after_half_a_second(tmp_path, held, waited):
    (tmp_path / "new").write_text("new", encoding="utf-8")
    (tmp_path / "kept").write_text("old", encoding="utf-8")
    held("replace", "kept", 32, times=99)

    with pytest.raises(PermissionError) as failure:
        file_replace.replace(tmp_path / "new", tmp_path / "kept")

    assert failure.value.winerror == 32 and sum(waited) == pytest.approx(0.5)
    assert (tmp_path / "kept").read_text(encoding="utf-8") == "old" and (tmp_path / "new").exists()


@pytest.mark.parametrize("winerror", [None, 183])  # What other systems raise; Windows: the target is there already.
def test_any_other_error_is_raised_at_once(tmp_path, held, waited, winerror):
    (tmp_path / "new").write_text("new", encoding="utf-8")
    tries = held("rename", "kept", winerror, times=99)

    with pytest.raises(PermissionError):
        file_replace.rename(tmp_path / "new", tmp_path / "kept")

    assert len(tries) == 1 and waited == []


def test_a_missing_file_is_reported_at_once(tmp_path, waited):
    with pytest.raises(FileNotFoundError):
        file_replace.replace(tmp_path / "gone", tmp_path / "kept")

    assert waited == []


def test_a_settings_save_gets_through_while_the_file_is_held_for_a_moment(tmp_path, monkeypatch, held, waited):
    from row_bot import agent_settings

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    name = agent_settings.agent_runtime_settings_path().name
    tries = held("replace", name, 5, times=2)

    saved = agent_settings.save_agent_runtime_settings(agent_settings.AgentRuntimeSettings())

    assert len(tries) == 3 and agent_settings.load_agent_runtime_settings() == saved
    assert [path.name for path in agent_settings.agent_runtime_settings_path().parent.iterdir()] == [name]


@pytest.mark.parametrize("winerror", [5, 32])
def test_a_file_or_folder_held_for_a_moment_is_deleted_once_it_is_free(tmp_path, monkeypatch, waited, winerror):
    folder = tmp_path / "folder"
    folder.mkdir()
    for path in (folder / "one", folder / "two", tmp_path / "file"):
        path.write_bytes(b"x")
    real, tries = os.unlink, []

    def refuse(path, *args, **kwargs):
        name = Path(path).name
        tries.append(name)
        if name in ("two", "file") and tries.count(name) == 1:
            raise _error(winerror)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", refuse)
    file_replace.remove_tree(folder)
    file_replace.unlink(tmp_path / "file")

    assert not list(tmp_path.iterdir())
    assert tries.count("two") == tries.count("file") == 2


def _link_folder(link: Path, target: Path) -> None:
    """A folder link: a junction on Windows, which needs no rights, and a symlink elsewhere."""
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("held_first", [False, True])
def test_deleting_a_folder_never_follows_a_link_out_of_it(tmp_path, monkeypatch, waited, held_first):
    outside, folder = tmp_path / "outside", tmp_path / "folder"
    (outside / "deep").mkdir(parents=True)
    (outside / "deep" / "kept").write_text("the person's own", encoding="utf-8")
    (folder / "inner").mkdir(parents=True)
    (folder / "inner" / "gone").write_bytes(b"x")
    _link_folder(folder / "link", outside)
    _link_folder(folder / "inner" / "link", outside / "deep")
    real, tries = os.unlink, []

    def refuse(path, *args, **kwargs):
        if Path(path).name == "gone":
            tries.append(path)
            if held_first and len(tries) == 1:
                raise _error(32)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", refuse)
    file_replace.remove_tree(folder)

    assert len(tries) == 1 + held_first and not folder.exists()
    assert (outside / "deep" / "kept").read_text(encoding="utf-8") == "the person's own"


def test_a_link_given_as_the_folder_is_refused_and_what_it_points_to_stays(tmp_path, waited):
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "kept").write_bytes(b"x")
    _link_folder(tmp_path / "link", tmp_path / "outside")

    with pytest.raises(OSError):
        file_replace.remove_tree(tmp_path / "link")

    assert (tmp_path / "outside" / "kept").read_bytes() == b"x" and not waited
