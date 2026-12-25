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
    copy = data / (memory_backups.REVIEW_PREFIX + memory_backups.stamp(moment) + number)
    copy.write_bytes(b"a database")
    return copy


def test_a_reviews_copy_goes_by_the_date_in_its_name_the_newest_too(data, clock):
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

    assert sorted(data.iterdir()) == [young]


def test_a_copy_without_a_date_counts_from_when_it_was_first_seen(data, clock):
    copy = data / memory_backups.WHOLE_GRAPH
    copy.write_bytes(b"a database")
    os.utime(copy, (0, 0))

    assert memory_backups.sweep() == 0
    clock[0] += 30 * DAY - 1
    assert memory_backups.sweep() == 0 and copy.exists()
    clock[0] += 1
    assert memory_backups.sweep() == 1
    assert list(data.iterdir()) == []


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

    assert kept_in_place(memory_backups.WHOLE_GRAPH) and kept_in_place("memory.db.pre-review-20260101-120000")
    assert not kept_in_place("memory.db")
