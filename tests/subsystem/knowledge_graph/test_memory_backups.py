"""The copies of memory.db kept before a review or the first Dream Cycle go after 30 days (5.6 F2).

They are the person's safety net, so nothing but a recorded date may delete one, and never early.
"""
# ruff: noqa: F811 -- the Dream Cycle's fixtures.
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path

import pytest

from row_bot import kept_copies, memory_backups
from tests.subsystem.dream_cycle.test_dream_cycle_memory_upkeep import _memory, night  # noqa: F401
from tests.subsystem.knowledge_graph.test_forget_by_source import clock  # noqa: F401

pytestmark = pytest.mark.subsystem

DAY = 24 * 3600


@pytest.fixture
def data(tmp_path, monkeypatch, clock) -> Path:
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(folder))
    return folder


def review_copy(data: Path, moment: float, number: str = "") -> Path:
    """A review's copy as 5.6 makes it, its date beside it."""
    copy = old_review_copy(data, moment, number)
    kept_copies.write(copy.with_name(copy.name + ".date"), {"undo_until": moment + 30 * DAY})
    return copy


def old_review_copy(data: Path, moment: float, number: str = "") -> Path:
    """A review's copy as 5.5.2 left it: its date is in its name alone."""
    copy = data / (memory_backups.REVIEW_PREFIX + memory_backups.stamp(moment) + number)
    copy.write_bytes(b"a database")
    return copy


def run_for(clock, days: float) -> None:
    """Row-Bot is used for so many days, sweeping once a day."""
    for _day in range(int(days)):
        clock[0] += DAY
        kept_copies.sweep()


def test_a_reviews_copy_goes_by_its_date_the_newest_too(data, clock):
    copies = [review_copy(data, clock[0]), review_copy(data, clock[0], "-2")]
    for copy in copies:
        for suffix in ("-wal", "-shm"):
            copy.with_name(copy.name + suffix).write_bytes(b"beside it")
        os.utime(copy, (0, 0))  # A restore may give a file any date: it says nothing.
    young = review_copy(data, clock[0] + DAY)
    os.utime(young, (0, 0))

    clock[0] += 30 * DAY - 2
    assert memory_backups.sweep() == 0
    clock[0] += 3
    assert memory_backups.sweep() == 2

    assert sorted(data.iterdir()) == [young, young.with_name(young.name + ".date")]


def test_a_copy_without_a_date_counts_from_when_it_was_first_seen(data, clock):
    copy = data / memory_backups.WHOLE_GRAPH
    copy.write_bytes(b"a database")
    os.utime(copy, (0, 0))

    kept_copies.sweep()
    run_for(clock, 29)
    assert copy.exists()
    run_for(clock, 1)
    assert not list(data.glob("memory.db.pre-*"))


@pytest.mark.parametrize("age", [0, 29, 31, 400])
def test_no_copy_from_before_goes_until_this_version_has_run_30_days(data, clock, age):
    """It can be the only place where a text that version lost still is, and it never deleted the newest."""
    copies = [old_review_copy(data, clock[0] - age * DAY), old_review_copy(data, clock[0] - age * DAY, "-2")]

    kept_copies.sweep()
    kept_copies.sweep()  # Started twice on the first day.
    run_for(clock, 29)
    assert all(copy.exists() for copy in copies)
    run_for(clock, 1)
    assert not list(data.glob("memory.db.pre-*"))


@pytest.mark.parametrize("wrong", ["2001-01-01", "2026-12-05", "2040-01-01"])
def test_a_first_start_with_a_wrong_clock_shortens_nothing(data, clock, wrong):
    copy = old_review_copy(data, clock[0] - 100 * DAY)
    today, clock[0] = clock[0], datetime.fromisoformat(wrong).timestamp()
    kept_copies.sweep()
    clock[0] = today
    kept_copies.sweep()
    run_for(clock, 29)
    assert copy.exists()


def test_a_clock_that_jumps_ahead_for_a_while_deletes_nothing_from_before(data, clock):
    copy = old_review_copy(data, clock[0] - 100 * DAY)
    kept_copies.sweep()
    clock[0] += 5 * 365 * DAY
    kept_copies.sweep()
    clock[0] -= 5 * 365 * DAY
    kept_copies.sweep()
    assert copy.exists()


def test_going_back_to_an_earlier_version_and_forward_again_shortens_nothing(data, clock):
    first = old_review_copy(data, clock[0] - 100 * DAY)
    kept_copies.sweep()
    run_for(clock, 3)
    clock[0] += 20 * DAY  # In 5.5.2, which makes a copy of its own.
    second = old_review_copy(data, clock[0] - 10 * DAY)

    kept_copies.sweep()
    run_for(clock, 26)
    assert first.exists()
    run_for(clock, 3)
    assert not first.exists() and second.exists()
    run_for(clock, 1)
    assert not second.exists()


def test_someone_who_opens_row_bot_every_five_weeks_gets_rid_of_them_too(data, clock):
    copy = old_review_copy(data, clock[0] - 100 * DAY)
    kept_copies.sweep()
    for _start in range(6):
        clock[0] += 35 * DAY
        kept_copies.sweep()
    assert not copy.exists()


def test_a_note_that_cant_be_read_starts_the_days_again(data, clock):
    copy = old_review_copy(data, clock[0] - 100 * DAY)
    kept_copies.sweep()
    run_for(clock, 20)
    (data / kept_copies.FIRST_DAYS).write_text("{", encoding="utf-8")
    run_for(clock, 11)
    assert copy.exists()


@pytest.mark.parametrize("kind", ["memory_import", "memory_review"])
def test_a_receipt_from_before_stays_the_first_30_days_and_a_new_one_goes_by_its_date(data, clock, monkeypatch, kind):
    """What an import or a review changed says what a memory said before it."""
    import importlib

    service = importlib.import_module(f"row_bot.application.{kind}")
    monkeypatch.setattr(service, "_now", lambda: clock[0])

    def receipt(name: str, applied: float) -> Path:
        path = data / kind / (name * 32) / "receipt.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"status": "applied", "applied_ts": applied}), encoding="utf-8")
        return path

    before = receipt("a", clock[0] - 100 * DAY)
    kept_copies.sweep()
    run_for(clock, 1)
    new = receipt("b", clock[0] - 40 * DAY)
    run_for(clock, 1)
    assert before.exists() and not new.exists()
    run_for(clock, 28)
    assert not before.exists()


def test_a_clock_that_starts_years_behind_dates_no_copy(data, clock):
    copy = data / memory_backups.WHOLE_GRAPH
    copy.write_bytes(b"a database")
    today, clock[0] = clock[0], datetime(2001, 1, 1).timestamp()

    assert memory_backups.sweep() == 0
    clock[0] = today
    assert memory_backups.sweep() == 0 and copy.exists()  # First seen now, not in 2001.


def test_a_date_far_ahead_waits_like_every_other_copy(data, clock):
    copy = review_copy(data, clock[0] + 400 * DAY)
    assert memory_backups.sweep() == 0
    clock[0] += 29 * DAY
    assert memory_backups.sweep() == 0 and copy.exists()
    clock[0] += 2 * DAY
    assert memory_backups.sweep() == 1
    assert memory_backups.sweep() == 0 and list(data.iterdir()) == []


def test_only_these_names_and_only_files_of_their_own(data, clock, tmp_path):
    old = memory_backups.stamp(clock[0] - 400 * DAY)
    kept = [data / name for name in (
        "memory.db", "memory.db-wal", "memory.db.pre-review", f"memory.db.pre-review-{old}.zip",
        f"my-memory.db.pre-review-{old}", "memory.db.pre-review-99999999-999999", "memory.db.pre-dream-whole-graph-mine",
        "memory.db.pre-something")]
    inside = data / "my folder" / f"memory.db.pre-review-{old}"
    inside.parent.mkdir()
    for path in (*kept, inside):
        path.write_bytes(b"theirs")
    folder = data / f"memory.db.pre-review-{old}-2"
    folder.mkdir()

    assert memory_backups.sweep() == 0
    assert all(path.exists() for path in (*kept, inside, folder))


def test_never_a_link_nor_what_it_points_to(data, clock, tmp_path):
    theirs = tmp_path / "theirs"
    theirs.mkdir()
    (theirs / "notes.db").write_bytes(b"theirs")
    link = data / f"memory.db.pre-review-{memory_backups.stamp(clock[0] - 400 * DAY)}"
    try:
        os.symlink(theirs / "notes.db", link)
    except OSError:  # Windows without the right to make one: a link to a folder needs none.
        import _winapi

        _winapi.CreateJunction(str(theirs), str(link))

    assert memory_backups.sweep() == 0
    assert os.path.lexists(link) and (theirs / "notes.db").read_bytes() == b"theirs"


@pytest.mark.parametrize("busy", ["", "-wal"])
def test_a_copy_in_use_is_tried_again_and_never_stops_the_others(data, clock, monkeypatch, caplog, busy):
    first, second = review_copy(data, clock[0]), review_copy(data, clock[0], "-2")
    first.with_name(first.name + "-wal").write_bytes(b"beside it")
    clock[0] += 31 * DAY
    unlink = Path.unlink
    with monkeypatch.context() as held:
        def refuse(path, **options):
            if path.name == first.name + busy:
                raise PermissionError(13, "in use", str(path))
            unlink(path, **options)

        held.setattr(Path, "unlink", refuse)
        assert memory_backups.sweep() == 1
        assert first.exists() and not second.exists()
        assert "PermissionError" in caplog.text

    assert memory_backups.sweep() == 1 and list(data.iterdir()) == []


def test_no_copy_goes_while_the_review_it_was_taken_for_can_be_undone(data, clock, monkeypatch):
    """The name has a local time, and a computer may have travelled since: the receipt says when Undo ends."""
    copy = review_copy(data, clock[0] - 9 * 3600)
    receipt = data / "memory_review" / ("c" * 32) / "receipt.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text(json.dumps({"status": "applied", "applied_ts": clock[0], "backup": copy.name}), encoding="utf-8")
    clock[0] += 30 * DAY
    assert memory_backups.sweep() == 0 and copy.exists()

    read = kept_copies.read
    clock[0] += 1
    with monkeypatch.context() as unreadable:
        def refuse(path):
            if path == receipt:
                raise PermissionError("in use")
            return read(path)

        unreadable.setattr(kept_copies, "read", refuse)
        assert memory_backups.sweep() == 0 and copy.exists()
    assert memory_backups.sweep() == 1


def test_the_dream_cycle_dates_its_copy_and_makes_no_other_once_it_is_gone(night, clock):
    _threads, kg, _evolution, dream, _model = night
    for number in range(2):
        _memory(kg, "fact", f"Boat {number}", f"Boat number {number} is red.", number + 1)
    dream.run_dream_cycle()
    copy = Path(kg.DB_PATH).with_name(dream.BACKUP_NAME)
    assert copy.is_file()

    clock[0] += 30 * DAY
    kept_copies.sweep()
    assert not copy.exists()

    dream.run_dream_cycle()
    kept_copies.sweep()
    assert not list(copy.parent.glob(copy.name + "*"))


def test_a_profile_backup_leaves_them_out(data):
    from row_bot.profile_restore import kept_in_place

    assert kept_in_place(kept_copies.FIRST_DAYS)  # Another computer's days say nothing here.
    assert kept_in_place(memory_backups.WHOLE_GRAPH) and kept_in_place("memory.db.pre-review-20260101-120000")
    assert not kept_in_place("memory.db")
