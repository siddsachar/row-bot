"""U108: a restore gives back exactly the backup, and sets aside exactly what was there.

SQLite keeps a database's last writes beside it (``-wal``), and Row-Bot leaves such a file behind on a normal quit.
A restore that left it in place played the old profile's last writes into the restored database: newer chats came
back, the set-aside copy had lost them, and some databases were damaged. So these tests go by content, with real
databases left by a process that ended without closing them. Data safety, so they stay in the PR lane.
"""
from __future__ import annotations

import itertools
import os
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

from row_bot import launcher, profile_restore
from row_bot.application import profile_backup as backup

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

OLD = [("before the backup", number) for number in range(300)]
NEWER = [("after the backup", number) for number in range(120)]
# Rows of a table with an index, so that pages of an old write-ahead file in the wrong database show.
_WRITER = """
import os, sqlite3, sys
from pathlib import Path
folder, step = Path(sys.argv[1]), sys.argv[2]
for name in sys.argv[3:]:
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(folder / name)
    conn.execute("PRAGMA journal_mode=WAL")
    if step == "old":
        conn.execute("CREATE TABLE rows (words TEXT, number INTEGER, UNIQUE (words, number))")
        conn.executemany("INSERT INTO rows VALUES ('before the backup', ?)", [(n,) for n in range(300)])
        conn.commit()
        conn.close()
    else:
        conn.executemany("INSERT INTO rows VALUES ('after the backup', ?)", [(n,) for n in range(120)])
        conn.commit()
        globals()["keep " + name] = conn
os._exit(0)  # As a program that ends without closing its databases: the last writes are only in the -wal file.
"""


def _write(folder: Path, step: str, *names: str) -> None:
    subprocess.run([sys.executable, "-I", "-c", _WRITER, str(folder), step, *names], check=True, timeout=60)


def _rows(database: Path) -> list:
    """The rows by the table and by its index, which must agree; the file whole."""
    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        return conn.execute("SELECT words, number FROM rows ORDER BY words DESC, number").fetchall()


@pytest.fixture(scope="module")
def made(tmp_path_factory) -> tuple[Path, Path]:
    """A profile with a restore of its own backup staged, and what was written since still in the -wal files."""
    root = tmp_path_factory.mktemp("restore")
    data = root / "profile"
    data.mkdir()
    _write(data, "old", "threads.db", "tasks.db", "mobile.db", "tracker/tracker.db")
    (data / "tools_config.json").write_text('"of the backup"', encoding="utf-8")
    archive = Path(backup.create_backup(data, root / "Backups", now=datetime(2026, 12, 29, 19, 0))["path"])
    _write(data, "old", "proactive.db")  # Made after the backup, which has none.
    _write(data, "new", "threads.db", "tasks.db", "mobile.db", "tracker/tracker.db", "proactive.db")
    (data / "tools_config.json").write_text('"newer"', encoding="utf-8")
    (data / "media").mkdir()
    for name in ("a.txt", "b.txt", "c.txt"):
        (data / "media" / name).write_text(name, encoding="utf-8")
    backup.stage_restore(archive, data, source_name=archive.name)
    for name in ("threads.db", "tasks.db", "mobile.db", "proactive.db"):
        assert (data / f"{name}-wal").stat().st_size, "the newest rows are only in the -wal file"
    return data, archive


@pytest.fixture
def profile(made, tmp_path) -> Path:
    return Path(shutil.copytree(made[0], tmp_path / "profile"))


def _is_the_backup(data: Path) -> None:
    for name in ("threads.db", "tasks.db", "tracker/tracker.db"):
        assert _rows(data / name) == OLD, name
    assert not list(data.glob("proactive.db*")) and not (data / "media").exists()
    assert (data / "tools_config.json").read_text(encoding="utf-8") == '"of the backup"'


def _is_what_was_there(folder: Path) -> None:
    for name in ("threads.db", "tasks.db", "tracker/tracker.db", "proactive.db"):
        assert _rows(folder / name) == OLD + NEWER, name
    assert sorted(path.name for path in (folder / "media").iterdir()) == ["a.txt", "b.txt", "c.txt"]
    assert (folder / "tools_config.json").read_text(encoding="utf-8") == '"newer"'


def _aside(data: Path) -> list[Path]:
    return sorted(data.glob(f"{profile_restore.ASIDE_PREFIX}*"))


def _is_finished(data: Path) -> None:
    assert profile_restore.pending(data) is None and not (data / profile_restore.PENDING_DIR).exists()
    assert _rows(data / "mobile.db") == OLD + NEWER, "what a backup never holds stays, its last writes with it"


def test_a_restore_is_the_backup_and_sets_aside_the_newest_writes(profile):
    applied = profile_restore.apply_pending(profile)

    assert applied["status"] == "applied"
    _is_the_backup(profile)
    [aside] = _aside(profile)
    assert aside.name == applied["kept_aside"]
    _is_what_was_there(aside)
    _is_finished(profile)


def test_moving_into_a_new_install_leaves_nothing_of_its_first_minutes(made, tmp_path):
    new = tmp_path / "new"
    new.mkdir()
    _write(new, "old", "threads.db", "tasks.db", "proactive.db")
    _write(new, "new", "threads.db", "tasks.db", "proactive.db")
    backup.stage_restore(made[1], new, source_name="backup.zip")

    applied = profile_restore.apply_pending(new)

    assert applied["status"] == "applied"
    _is_the_backup(new)
    assert _rows(new / applied["kept_aside"] / "threads.db") == OLD + NEWER


def test_leftovers_of_a_database_that_is_gone_dont_reach_the_restored_one(profile):
    (profile / "threads.db").unlink()

    assert profile_restore.apply_pending(profile)["status"] == "applied"

    _is_the_backup(profile)
    assert (_aside(profile)[0] / "threads.db-wal").stat().st_size


class _Stopped(BaseException):
    """The process ended, or the power went."""


class _Moves:
    """Every rename and replace, counted. ``fail_at`` and all later ones fail as Windows does for an open file, until
    ``fail_until``; at ``stop_at`` nothing goes on, just before the move or just after it."""

    def __init__(self, monkeypatch, *, fail_at: int = 0, fail_until: int = 0, stop_at: int = 0, after: bool = False):
        self.count, self.fail_at, self.fail_until = 0, fail_at, fail_until
        self.stop_at, self.after = stop_at, after
        for name in ("rename", "replace"):
            monkeypatch.setattr(os, name, self._move(getattr(os, name)))

    def _move(self, real):
        def move(source, target):
            self.count += 1
            if self.count == self.stop_at and not self.after:
                raise _Stopped
            if self.fail_at <= self.count < self.fail_until:
                raise PermissionError("another program has the file open")
            real(source, target)
            if self.count == self.stop_at:
                raise _Stopped
        return move


def _moves_of_a_restore(profile: Path, scratch: Path) -> int:
    data = Path(shutil.copytree(profile, scratch / "counted"))
    with pytest.MonkeyPatch.context() as patch:
        moves = _Moves(patch)
        assert profile_restore.apply_pending(data)["status"] == "applied"
    return moves.count


def test_a_failure_at_any_move_puts_the_profile_back_whole(profile, tmp_path):
    total = _moves_of_a_restore(profile, tmp_path)
    assert total > 15
    for at in range(1, total + 1):
        data = Path(shutil.copytree(profile, tmp_path / f"failed-{at}"))
        with pytest.MonkeyPatch.context() as patch:
            _Moves(patch, fail_at=at, fail_until=at + 1)
            assert profile_restore.apply_pending(data)["status"] == "failed", at
        assert not _aside(data), at
        _is_what_was_there(data)
        _is_finished(data)


@pytest.mark.parametrize("after", [False, True], ids=["before the move", "after the move"])
def test_a_stop_at_any_move_is_finished_at_the_next_start(profile, tmp_path, after):
    for at in range(1, _moves_of_a_restore(profile, tmp_path) + 1):
        data = Path(shutil.copytree(profile, tmp_path / f"stopped-{at}"))
        with pytest.MonkeyPatch.context() as patch:
            _Moves(patch, stop_at=at, after=after)
            with pytest.raises(_Stopped):
                profile_restore.apply_pending(data)

        assert profile_restore.apply_pending(data)["status"] == "applied", at

        _is_the_backup(data)
        [aside] = _aside(data)
        _is_what_was_there(aside)
        _is_finished(data)


def test_a_stop_while_a_failed_restore_goes_back_loses_nothing(profile, tmp_path):
    """The next start tries the restore again, from wherever the way back had come."""
    # Among the last: nearly everything was moved aside and in, and has to go back.
    failed = _moves_of_a_restore(profile, tmp_path) - 1
    for back in itertools.count(1):
        at = failed + back
        data = Path(shutil.copytree(profile, tmp_path / f"back-{at}"))
        with pytest.MonkeyPatch.context() as patch:
            _Moves(patch, fail_at=failed, fail_until=failed + 1, stop_at=at)
            try:
                assert profile_restore.apply_pending(data)["status"] == "failed"
            except _Stopped:
                pass
            else:
                assert back > 10, "every move of the way back was stopped once"
                break

        assert profile_restore.apply_pending(data)["status"] == "applied", at

        _is_the_backup(data)
        [aside] = _aside(data)
        _is_what_was_there(aside)
        _is_finished(data)


@pytest.fixture(scope="module")
def stranger(tmp_path_factory) -> Path:
    """What a program that found half a profile made there: its own database with unsaved-looking last writes, a
    settings file and an empty folder, all by names the profile and the backup have."""
    folder = tmp_path_factory.mktemp("stranger")
    _write(folder, "old", "tasks.db")
    with closing(sqlite3.connect(folder / "tasks.db")) as conn, conn:
        conn.execute("DELETE FROM rows")
    _write(folder, "new", "tasks.db")
    (folder / "tools_config.json").write_text('"a stranger\'s"', encoding="utf-8")
    (folder / "tracker").mkdir()
    return folder


def _written_in_between(data: Path, stranger: Path) -> set[str]:
    """Put there as a program does that finds none of it: never over what still is there."""
    written = set()
    for name in ("tasks.db", "tools_config.json", "tracker"):
        if list(data.glob(f"{name}*")):
            continue
        written.add(name)
        for source in stranger.glob(f"{name}*"):
            shutil.copytree(source, data / source.name) if source.is_dir() else shutil.copyfile(source, data / source.name)
    return written


def _is_set_apart(aside: Path, written: set[str]) -> None:
    folder = aside / profile_restore.IN_BETWEEN
    assert {path.name.split("-")[0] for path in folder.iterdir()} == written
    if "tasks.db" in written:
        assert _rows(folder / "tasks.db") == NEWER, "whole, with its own last writes"


def test_what_a_program_wrote_after_a_stop_never_blocks_the_restore(profile, stranger, tmp_path):
    met = set()
    for at in range(1, _moves_of_a_restore(profile, tmp_path) + 1):
        data = Path(shutil.copytree(profile, tmp_path / f"finish-{at}"))
        with pytest.MonkeyPatch.context() as patch:
            _Moves(patch, stop_at=at, after=True)
            with pytest.raises(_Stopped):
                profile_restore.apply_pending(data)
        phase = profile_restore.pending(data)["phase"]
        written = _written_in_between(data, stranger)
        met |= {(phase, name) for name in written}

        assert profile_restore.apply_pending(data)["status"] == "applied", at

        _is_the_backup(data)
        [aside] = _aside(data)
        _is_what_was_there(aside)
        if written:
            _is_set_apart(aside, written)
        _is_finished(data)
    assert met == {(phase, name) for phase in ("moving_aside", "moving_in")
                   for name in ("tasks.db", "tools_config.json", "tracker")}


def test_what_a_program_wrote_after_a_stop_never_blocks_the_way_back(profile, stranger, tmp_path):
    met = set()
    for at in range(1, _moves_of_a_restore(profile, tmp_path) + 1):
        data = Path(shutil.copytree(profile, tmp_path / f"back-{at}"))
        with pytest.MonkeyPatch.context() as patch:
            _Moves(patch, stop_at=at, after=True)
            with pytest.raises(_Stopped):
                profile_restore.apply_pending(data)
        phase = profile_restore.pending(data)["phase"]
        written = _written_in_between(data, stranger)
        with pytest.MonkeyPatch.context() as patch:
            _Moves(patch, fail_at=1, fail_until=2)  # The first move of the next start: all goes back.
            came = profile_restore.apply_pending(data)["status"]
        if came == "applied":
            continue  # Stopped after the last move: nothing was left to fail.
        met |= {(phase, name) for name in written}

        _is_what_was_there(data)
        if written:
            _is_set_apart(*_aside(data), written)
        else:
            assert not _aside(data)
        _is_finished(data)
    assert met == {(phase, name) for phase in ("moving_aside", "moving_in")
                   for name in ("tasks.db", "tools_config.json", "tracker")}


def test_what_was_written_over_the_restored_files_is_never_deleted_on_the_way_back(profile, tmp_path):
    """After a stop, a program found the restored profile and used it: a new file, one of the backup's changed, one
    added in its folder, newer rows in its database. The next start fails, and all goes back but that."""
    tried = 0
    for at in range(1, _moves_of_a_restore(profile, tmp_path) + 1):
        data = Path(shutil.copytree(profile, tmp_path / f"used-{at}"))
        with pytest.MonkeyPatch.context() as patch:
            _Moves(patch, stop_at=at, after=True)
            with pytest.raises(_Stopped):
                profile_restore.apply_pending(data)
        if profile_restore.pending(data)["phase"] != "moving_in":
            continue
        (data / "new.txt").write_text("new", encoding="utf-8")
        used = {"new.txt"}
        if (data / "tools_config.json").exists():
            (data / "tools_config.json").write_text('"changed"', encoding="utf-8")
            used.add("tools_config.json")
        if (data / "tracker").exists():
            (data / "tracker" / "note.txt").write_text("a note", encoding="utf-8")
            used.add("tracker")
        if (data / "tasks.db").exists():
            _write(data, "new", "tasks.db")
            used |= {"tasks.db", "tasks.db-wal", "tasks.db-shm"}
        with pytest.MonkeyPatch.context() as patch:
            _Moves(patch, fail_at=1, fail_until=2)
            if profile_restore.apply_pending(data)["status"] == "applied":
                continue  # Stopped after the last move: nothing was left to fail.
        tried += 1

        _is_what_was_there(data)
        [aside] = _aside(data)
        kept = aside / profile_restore.IN_BETWEEN
        assert {path.name for path in kept.iterdir()} == used, "and nothing the backup has as it is"
        assert (kept / "new.txt").read_text(encoding="utf-8") == "new"
        if "tools_config.json" in used:
            assert (kept / "tools_config.json").read_text(encoding="utf-8") == '"changed"'
        if "tracker" in used:
            assert (kept / "tracker" / "note.txt").read_text(encoding="utf-8") == "a note"
        if "tasks.db" in used:
            assert _rows(kept / "tasks.db") == OLD + NEWER, "whole, with its last writes"
        _is_finished(data)
    assert tried > 3


def test_a_failure_while_setting_a_strangers_database_aside_leaves_none_of_it_beside_the_persons(
        profile, stranger, tmp_path):
    """The person's database has no last writes of its own beside it, so a stranger's left there would be played in."""
    with closing(sqlite3.connect(profile / "tasks.db")) as conn:
        assert conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
    assert not (profile / "tasks.db-wal").exists()
    seen = set()
    for at in range(1, _moves_of_a_restore(profile, tmp_path) + 1):
        stopped = Path(shutil.copytree(profile, tmp_path / f"stopped-{at}"))
        with pytest.MonkeyPatch.context() as patch:
            _Moves(patch, stop_at=at, after=True)
            with pytest.raises(_Stopped):
                profile_restore.apply_pending(stopped)
        phase = profile_restore.pending(stopped)["phase"]
        if phase in seen or "tasks.db" not in _written_in_between(stopped, stranger):
            continue
        seen.add(phase)
        for fail_at in itertools.count(1):
            data = Path(shutil.copytree(stopped, tmp_path / f"{phase}-{fail_at}"))
            with pytest.MonkeyPatch.context() as patch:
                moves = _Moves(patch, fail_at=fail_at, fail_until=fail_at + 1)
                came = profile_restore.apply_pending(data)["status"]
            [aside] = _aside(data)
            assert _rows((data if came == "failed" else aside) / "tasks.db") == OLD + NEWER, (phase, fail_at)
            found = [path for path in aside.rglob("tasks.db") if path.parent != aside]
            assert [_rows(path) for path in found] == [NEWER], (phase, fail_at)
            _is_finished(data)
            if moves.count < fail_at:
                break
    assert seen == {"moving_aside", "moving_in"}


def test_an_empty_workspace_made_after_a_stop_never_takes_the_place_of_the_persons(made, profile, tmp_path):
    files = profile / "Files"
    files.mkdir()
    (files / "mine.txt").write_text("mine", encoding="utf-8")
    backup.stage_restore(made[1], profile, source_name="backup.zip", outside=(files,))
    for at in range(1, _moves_of_a_restore(profile, tmp_path) + 1):
        data = Path(shutil.copytree(profile, tmp_path / f"files-{at}"))
        with pytest.MonkeyPatch.context() as patch:
            _Moves(patch, stop_at=at, after=True)
            with pytest.raises(_Stopped):
                profile_restore.apply_pending(data)
        (data / "Files").mkdir(exist_ok=True)

        assert profile_restore.apply_pending(data)["status"] == "applied", at

        assert (data / "Files" / "mine.txt").read_text(encoding="utf-8") == "mine", at
        assert not list(data.glob(f"{profile_restore.PARKED_PREFIX}*"))
        _is_the_backup(data)
        _is_finished(data)


def test_row_bot_doesnt_start_on_half_a_profile(profile, monkeypatch):
    """With part of the profile moved and no way on or back, a start would make a new, empty profile in its place."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(profile))
    with pytest.MonkeyPatch.context() as patch:
        _Moves(patch, fail_at=6, fail_until=10_000)
        with pytest.raises(SystemExit) as stopped:
            profile_restore.apply_on_start()
    assert "Nothing was deleted" in str(stopped.value)

    profile_restore.apply_on_start()

    assert profile_restore.result(profile)["status"] == "applied"
    _is_the_backup(profile)
    _is_finished(profile)


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to move an open file")
@pytest.mark.parametrize("held", ["threads.db-wal", "media/b.txt"])
def test_a_file_another_program_holds_fails_the_restore_and_loses_nothing(profile, held):
    with open(profile / held, "rb"):
        assert profile_restore.apply_pending(profile)["status"] == "failed"

    assert not _aside(profile)
    _is_what_was_there(profile)
    _is_finished(profile)


def test_a_journal_is_in_no_backup_and_an_older_backups_isnt_restored(tmp_path):
    """A write in progress while the backup was made: its journal, beside the whole copy, would undo it."""
    data = tmp_path / "profile"
    data.mkdir()
    _write(data, "old", "threads.db", "tracker/tracker.db")
    for name in ("threads.db", "mobile.db", "tracker/tracker.db"):
        (data / f"{name}-journal").write_bytes(b"\0" * 512)  # Zeroed: SQLite reads the database past it.
    (data / "travel-journal").mkdir()
    (data / "travel-journal" / "day one.md").write_text("Sunny.", encoding="utf-8")
    archive = Path(backup.create_backup(data, tmp_path / "Backups")["path"])
    with zipfile.ZipFile(archive, "a") as bundle:
        names = [name for name in bundle.namelist() if "journal" in name]
        for name in ("threads.db-journal", "tracker/tracker.db-journal"):
            bundle.writestr(name, b"pages of the database")
    assert names == ["travel-journal/day one.md"]

    backup.stage_restore(archive, data, source_name=archive.name)

    staged = data / profile_restore.PENDING_DIR / "files"
    assert sorted(path.relative_to(staged).as_posix() for path in staged.rglob("*") if path.is_file()) == [
        "threads.db", "tracker/tracker.db", "travel-journal/day one.md"]


def test_restore_data_leaves_nothing_of_an_unreadable_database_beside_the_restored_one(tmp_path, monkeypatch):
    """``--restore-data`` with the database it is for: unreadable, its last writes still beside it."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    source = tmp_path / "recovery" / "copy"
    source.mkdir(parents=True)
    _write(source, "old", "threads.db")
    shutil.copyfile(source / "threads.db", tmp_path / "threads.db")
    _write(tmp_path, "new", "threads.db")
    whole = (tmp_path / "threads.db").read_bytes()
    (tmp_path / "threads.db").write_bytes(b"\0" * 16 + whole[16:])

    assert launcher._restore_data("copy") == 0

    assert _rows(tmp_path / "threads.db") == OLD
    [kept] = (tmp_path / "recovery").glob("pre-restore-*")
    (kept / "threads.db").write_bytes(whole)
    assert _rows(kept / "threads.db") == OLD + NEWER, "its last writes are with the copy kept"
