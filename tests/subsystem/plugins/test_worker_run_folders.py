"""The folder of a package's run goes with its program; what a crash left goes at a later start, and nothing else."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from row_bot.data_folder_lock import DataFolderLock
from row_bot.plugins import worker, worker_runs

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

RUN, OTHER_RUN, OLDER_RUN = "0123456789ab", "ba9876543210", "01234567-89ab-cdef-0123-456789abcdef"


@pytest.fixture
def data(tmp_path, monkeypatch):
    folder = Path(os.path.realpath(tmp_path)) / "data"
    folder.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(folder))
    monkeypatch.setattr(worker_runs, "_held", {})
    yield folder
    for lock in worker_runs._held.values():
        lock.release()


def left(data: Path, *names: str) -> Path:
    folder = data.joinpath(worker_runs.FOLDER, *names)
    folder.mkdir(parents=True)
    (folder / "cache.txt").write_text("made up", encoding="utf-8")
    return folder


def next_start() -> int:
    going = worker_runs.set_aside()
    worker_runs.delete(going)
    return len(going)


def link(path: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(path))
    else:
        path.symlink_to(target, target_is_directory=True)


def test_a_start_removes_what_earlier_runs_left_and_nothing_else(data):
    left(data, RUN)
    left(data, ".gone-0123456789ab")  # One whose deletion was cut short.
    left(data, "some-package", OLDER_RUN)  # As 5.5 laid them out.
    kept = [left(data, "notes"), left(data, "another-package", "mine")]

    assert next_start() == 3

    assert sorted(path.name for path in (data / worker_runs.FOLDER).iterdir()) == ["another-package", "notes"]
    assert all((folder / "cache.txt").is_file() for folder in kept)
    assert next_start() == 0


def test_a_start_leaves_the_folders_of_another_running_row_bot(data):
    folder = left(data, RUN)
    other = DataFolderLock(data / f"{worker_runs.FOLDER}.lock")
    assert other.acquire(exclusive=False)
    try:
        assert next_start() == 0 and folder.is_dir()
    finally:
        other.release()  # As when it ends or crashes.
    assert next_start() == 1 and not folder.exists()


def test_a_row_bot_never_takes_its_own_runs_for_leftovers(data):
    folder = worker._run_directory()
    assert next_start() == 0 and folder.is_dir()
    worker_runs.remove(folder)
    assert not folder.exists()


def test_a_run_waits_while_another_start_clears(data):
    other = DataFolderLock(data / f"{worker_runs.FOLDER}.lock")
    assert other.acquire(exclusive=True)
    try:
        with pytest.raises(OSError):
            worker_runs.hold(wait=0)
    finally:
        other.release()
    worker_runs.hold(wait=0)


@pytest.mark.parametrize("uses", ["as its home", "to work in"])
def test_a_folder_a_program_still_uses_stays_until_it_ends(data, uses):
    """As one that outlived its Row-Bot, or a run of an older Row-Bot, which holds no lock."""
    folder, other = left(data, RUN), left(data, OTHER_RUN)
    home = {"HOME": str(folder), "USERPROFILE": str(folder)} if uses == "as its home" else {}
    program = subprocess.Popen([sys.executable, "-I", "-c", "print('ready', flush=True); input()"], text=True,
                               env={**os.environ, **home}, cwd=None if home else folder,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert program.stdout.readline().strip() == "ready"
        assert next_start() == 1
        assert (folder / "cache.txt").is_file() and not other.exists()
    finally:
        program.communicate("\n", timeout=30)
    assert next_start() == 1 and not folder.exists()


def test_a_link_never_leads_a_clean_up_out_of_the_folder(data, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "mine.txt").write_text("made up", encoding="utf-8")
    link(left(data, RUN) / "inside", outside)
    link(data / worker_runs.FOLDER / OTHER_RUN, outside)

    worker_runs.remove(data / worker_runs.FOLDER / OTHER_RUN)
    worker_runs.remove(outside)
    assert next_start() == 1

    assert (outside / "mine.txt").is_file()
    assert not (data / worker_runs.FOLDER / RUN).exists()


def test_nothing_goes_when_the_folder_of_runs_is_itself_a_link(data, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / RUN).mkdir(parents=True)
    link(data / worker_runs.FOLDER, elsewhere)

    worker_runs.remove(data / worker_runs.FOLDER / RUN)
    assert next_start() == 0 and (elsewhere / RUN).is_dir()
