"""What Row-Bot keeps of a removed document goes 30 days later (5.6), or at once in Settings › Storage, and nothing
else ever goes with it. Scratch data folders and a faked clock only."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import time
import uuid
import zipfile

import pytest

from tests.helpers.kept_copies import first_days_over
from tests.subsystem.data.test_document_copies import _job, _plant, ingestion  # noqa: F401
from tests.subsystem.data.test_document_copies import _removal as _finished

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

DAY = 86400.0
START = time.mktime((2026, 12, 24, 12, 0, 0, 0, 0, -1))


@pytest.fixture
def kept(ingestion, monkeypatch):  # noqa: F811
    """The document queue, a clock the test moves (``clock[0]`` is now), and a sweep of this version done before."""
    from row_bot import file_replace, kept_copies

    service, notes = ingestion
    clock = [START]
    monkeypatch.setattr(kept_copies, "now", lambda: clock[0])
    monkeypatch.setattr(file_replace.time, "sleep", lambda _seconds: None)
    kept_copies.folder(kept_copies.DOCUMENT_REMOVALS).mkdir()
    return service, clock, notes


def _data(service) -> Path:
    return service.root.parent


def _source(service, *, status: str = "complete", name: str = "Lease.pdf", folder: str = "") -> Path:
    """The saved source of a document the person removed, where its removal puts it."""
    stored = f"{Path(name).stem}-0123456789{Path(name).suffix}"
    removal_id = _finished(service, uuid.uuid4().hex, status)
    with service._connect() as conn:
        conn.execute("UPDATE document_removals SET snapshot=? WHERE id=?",
                     (json.dumps({"record": {"original_name": name, "stored_name": stored}}), removal_id))
        conn.commit()
    conn.close()
    source = service.root / "retired" / (folder or removal_id) / stored
    source.parent.mkdir(parents=True)
    source.write_bytes(b"x" * 40)
    return source


def _index(folder: Path) -> Path:
    (folder / "documents").mkdir(parents=True)
    (folder / "documents" / "index.faiss").write_bytes(b"i" * 60)
    return folder


def _live_index(service) -> Path:
    live = _index(_data(service) / "document_index")
    (live / "manifest.json").write_text('{"version": 1, "documents": []}', encoding="utf-8")
    return live


def _record(copy: Path) -> Path:
    from row_bot import kept_copies

    return kept_copies.folder(kept_copies.DOCUMENT_REMOVALS) / f"{copy.name}.json"


def _sweep() -> None:
    from row_bot import kept_copies, removed_copies

    for record in sorted(kept_copies.folder(kept_copies.DOCUMENT_REMOVALS).glob("*")):
        if kept_copies._due(record, kept_copies.now()):
            kept_copies.remove(record)
    removed_copies.sweep()


def test_a_removed_documents_copy_goes_after_30_days(kept):
    from row_bot import removed_copies

    service, clock, _notes = kept
    source = _source(service)
    removed_copies.keep(source.parent.name)

    (copy,) = removed_copies.kept()
    assert (copy.words, copy.size, copy.deleted_on) == ("Lease.pdf", 40, "2027-01-23")
    assert not copy.before_update

    clock[0] = START + 30 * DAY - 60
    _sweep()
    assert source.read_bytes() == b"x" * 40

    clock[0] = START + 30 * DAY
    _sweep()
    assert not source.parent.exists() and not _record(source.parent).exists() and removed_copies.kept() == []


def test_copies_an_earlier_version_kept_start_their_30_days_at_the_update(kept):
    from row_bot import removed_copies, storage_areas

    service, clock, _notes = kept
    _live_index(service)
    source, data = _source(service), _data(service)
    old = [_index(data / name) for name in (
        f"vector_store.retired-{uuid.uuid4().hex}", "vector_store.retired-20260101T101010",
        "vector_store.retired-20260102T101010", "document_index.retired-20260101T101010")]
    os.utime(source, (START - 400 * DAY,) * 2)

    _record(source).parent.rmdir()  # This version hasn't swept yet.
    _sweep()
    plan = storage_areas.free_up_plan(storage_areas.DOCUMENTS)
    assert plan["removed_before_update"] and plan["removed_bytes"] == 40 + 4 * 60 and plan["goes"] == []
    assert {item["deleted_on"] for item in plan["removed"]} == {"2027-01-23"}
    assert sorted(item["words"] for item in plan["removed"]) == ["Earlier search index"] * 4 + [
        "Lease.pdf"]

    clock[0] = START + 29 * DAY
    later = _source(service, name="Later.txt")
    _sweep()
    assert source.exists() and all(folder.is_dir() for folder in old)
    clock[0] = START + 30 * DAY
    first_days_over()
    _sweep()
    assert not source.exists() and not any(folder.exists() for folder in old)
    (copy,) = removed_copies.kept()
    assert later.exists() and not copy.before_update
    assert (data / "document_index" / "documents" / "index.faiss").is_file()


def test_the_index_of_a_removed_document_goes_at_the_next_sweep(kept):
    service, _clock, _notes = kept
    _live_index(service)
    retired = _data(service) / "document_index" / "retired"
    done = _index(retired / f"{uuid.uuid4().hex}-{_source(service).parent.name}")
    running = _index(retired / f"{uuid.uuid4().hex}-{_source(service, status='partial').parent.name}")
    other = _index(retired / "something else")
    _sweep()
    assert not done.exists() and running.is_dir() and other.is_dir()


@pytest.mark.parametrize("status", ["pending", "partial"])
def test_a_removal_that_isnt_finished_keeps_its_copy(kept, status):
    from row_bot import removed_copies

    service, clock, _notes = kept
    source = _source(service, status=status)
    removed_copies.keep(source.parent.name)
    clock[0] = START + 90 * DAY
    _sweep()
    assert source.exists() and removed_copies.kept() == [] and not _record(source.parent).exists()


@pytest.mark.parametrize("staged", ["{retired}/{name}", "{retired}\\{name}"])
def test_a_source_a_document_in_the_library_reads_from_is_never_deleted(kept, staged):
    from row_bot import removed_copies

    service, clock, _notes = kept
    source = _source(service)
    removed_copies.keep(source.parent.name)
    document = _job(service, "completed", record=True)
    with service._connect() as conn:
        conn.execute("UPDATE document_records SET staged_path=? WHERE document_id=?",
                     (staged.format(retired=source.parent, name=source.name), document))
        conn.commit()
    conn.close()
    clock[0] = START + 40 * DAY
    _sweep()
    assert removed_copies.delete_now().left == 1
    assert source.exists() and (service.completed_root / document / "notes.txt").is_file()


def test_nothing_goes_while_the_list_of_documents_cant_be_read(kept):
    from row_bot import removed_copies

    service, clock, _notes = kept
    source = _source(service)
    removed_copies.keep(source.parent.name)
    left = _index(_data(service) / "document_index" / "retired" / f"{uuid.uuid4().hex}-{source.parent.name}")
    database = service.root / "jobs.db"
    os.rename(database, database.with_name("real.db"))
    database.write_bytes(b"not a database, for as long as this lasts")
    clock[0] = START + 40 * DAY
    _sweep()
    assert source.exists() and left.exists() and _record(source.parent).exists()
    database.unlink()
    os.rename(database.with_name("real.db"), database)
    _sweep()
    assert not source.exists() and not left.exists()


def test_the_only_index_there_is_stays(kept):
    """A rebuild cut short between its two moves leaves the one index with the words of old documents there."""
    from row_bot import removed_copies

    service, clock, _notes = kept
    backup = _data(service) / f"document_index.rebuild-backup-{uuid.uuid4().hex}"
    backup.mkdir()
    (backup / "manifest.json").write_text('{"version": 1, "documents": []}', encoding="utf-8")
    _sweep()
    assert removed_copies.kept() == []
    _live_index(service)
    _sweep()
    assert len(removed_copies.kept()) == 1
    os.rename(_data(service) / "document_index", _data(service) / "away")
    clock[0] = START + 40 * DAY
    _sweep()
    assert backup.is_dir()
    os.rename(_data(service) / "away", _data(service) / "document_index")
    _sweep()
    assert not backup.exists()


def test_only_row_bots_own_files_go(kept):
    from row_bot import removed_copies

    service, clock, _notes = kept
    source = _source(service)
    half = source.with_name(f".{source.name}.{'a' * 32}.retiring")
    half.write_bytes(b"x")
    removed_copies.keep(source.parent.name)
    theirs = source.with_name("my own notes.pdf")
    theirs.write_text("mine", encoding="utf-8")
    folder = service.root / "retired" / "mine"
    folder.mkdir()
    (folder / "Lease-0123456789.pdf").write_text("mine", encoding="utf-8")
    clock[0] = START + 30 * DAY
    _sweep()
    _sweep()
    assert not source.exists() and not half.exists() and not _record(source.parent).exists()
    assert theirs.read_text(encoding="utf-8") == "mine" and len(list(folder.iterdir())) == 1
    assert removed_copies.kept() == []


def test_what_a_record_says_never_leads_out_of_its_folder(kept):
    from row_bot import kept_copies, removed_copies

    service, clock, _notes = kept
    source = _source(service)
    outside = _data(service) / "memory.txt"
    outside.write_text("keep", encoding="utf-8")
    removed_copies.keep(source.parent.name)
    record = _record(source.parent)
    held = kept_copies.read(record)
    kept_copies.write(record, {**held, "files": ["../../../memory.txt", str(outside), source.name, 7, None]})
    # Records with names Row-Bot never makes: they go, and nothing they name does.
    for name in ("..", "completed", "document_index", "vector_store", f"vector_store.retired-{'g' * 32}"):
        kept_copies.write(record.with_name(f"{name}.json"), {"files": ["memory.txt"], "undo_until": 1})
    _live_index(service)
    clock[0] = START + 30 * DAY
    _sweep()
    assert not source.exists() and outside.read_text(encoding="utf-8") == "keep"
    assert (_data(service) / "document_index" / "manifest.json").is_file()
    assert not list(record.parent.iterdir())


@pytest.mark.parametrize("where", ["inside", "itself", "parent", "index", "index_inside"])
def test_no_link_is_followed(kept, tmp_path, where):
    from row_bot import removed_copies

    service, clock, _notes = kept
    outside = tmp_path / "outside"
    outside.mkdir()
    source, data = _source(service), _data(service)
    index = _index(data / f"vector_store.retired-{uuid.uuid4().hex}")
    _live_index(service)
    _sweep()
    assert len(removed_copies.kept()) == 2
    if where == "inside":
        source.unlink()
        _plant(source, outside)
    elif where in ("itself", "parent"):
        moved = source.parent if where == "itself" else source.parent.parent
        os.rename(moved, outside / "folder")
        _plant(moved, outside / "folder")
        source = outside / "folder" / source.relative_to(moved)
    elif where == "index":
        os.rename(index, outside / "folder")
        _plant(index, outside / "folder")
        index = outside / "folder"
    else:
        _plant(index / "documents" / "more", outside)
    (outside / "theirs.txt").write_text("keep", encoding="utf-8")
    clock[0] = START + 40 * DAY
    _sweep()
    removed_copies.delete_now()
    assert (outside / "theirs.txt").read_text(encoding="utf-8") == "keep"
    if where in ("itself", "parent"):
        assert source.is_file()
    if where.startswith("index"):
        assert (index / "documents" / "index.faiss").is_file()


def test_a_copy_that_is_held_open_goes_at_the_next_sweep(kept, monkeypatch):
    from row_bot import file_replace, removed_copies

    service, clock, _notes = kept
    source = _source(service)
    removed_copies.keep(source.parent.name)
    clock[0] = START + 30 * DAY
    with monkeypatch.context() as patch:
        def refuse(path, *_args, **_kwargs):
            raise PermissionError(13, "held", str(path))

        patch.setattr(file_replace, "unlink", refuse)
        _sweep()
        assert removed_copies.delete_now() == removed_copies.Deleted(left=1)
    assert source.exists() and _record(source.parent).exists()
    _sweep()
    assert not source.parent.exists() and not _record(source.parent).exists()


@pytest.mark.parametrize("content", [b"", b"[]", b'{"files": ["Lease-0123456789.pdf"]}', b'{"undo_until": "soon"}',
                                     b'{"undo_until": NaN}'])
def test_a_damaged_record_gets_a_new_date_and_never_strands_its_copy(kept, content):
    from row_bot import removed_copies

    service, clock, _notes = kept
    source = _source(service)
    removed_copies.keep(source.parent.name)
    _record(source.parent).write_bytes(content)
    clock[0] = START + 40 * DAY
    _sweep()
    assert source.exists() and removed_copies.kept()[0].deleted_on == "2027-03-04"
    clock[0] = START + 70 * DAY
    _sweep()
    assert not source.exists() and not _record(source.parent).exists()


def test_a_clock_years_behind_never_shortens_the_30_days(kept):
    """A flat battery starts a computer years behind until its clock is set: nothing is dated by it."""
    from row_bot import removed_copies

    service, clock, _notes = kept
    source = _source(service)
    clock[0] = START - 8 * 365 * DAY
    removed_copies.keep(source.parent.name)
    _sweep()
    clock[0] = START
    _sweep()
    assert source.exists() and [copy.deleted_on for copy in removed_copies.kept()] == ["2027-01-23"]

    _record(source.parent).write_text("{}", encoding="utf-8")  # Nor is a damaged record given a new date by it.
    clock[0] = START - 8 * 365 * DAY
    _sweep()
    clock[0] = START
    _sweep()
    assert source.exists() and [copy.deleted_on for copy in removed_copies.kept()] == ["2027-01-23"]


def test_a_copy_dated_by_a_clock_years_ahead_isnt_kept_for_years(kept):
    from row_bot import removed_copies

    service, clock, _notes = kept
    source = _source(service)
    clock[0] = START + 3650 * DAY
    removed_copies.keep(source.parent.name)
    clock[0] = START
    _sweep()
    assert [copy.deleted_on for copy in removed_copies.kept()] == [""]  # Listed, without a day that can't be right.
    clock[0] = START + 29 * DAY
    _sweep()
    assert source.exists()
    clock[0] = START + 30 * DAY
    _sweep()
    assert not source.parent.exists()


@pytest.mark.parametrize("damaged", [True, False])
def test_a_copy_whose_record_cant_be_read_stays_and_is_listed_without_a_day(kept, monkeypatch, damaged):
    from row_bot import kept_copies, removed_copies

    service, clock, _notes = kept
    source = _source(service)
    removed_copies.keep(source.parent.name)
    clock[0] = START + 40 * DAY
    with monkeypatch.context() as held:
        if damaged:
            _record(source.parent).write_bytes(b"\0\0")
        else:
            read = kept_copies.read
            held.setattr(kept_copies, "read", lambda path: _refuse() if path == _record(source.parent)
                         else read(path))
            assert not kept_copies.remove(_record(source.parent)) and source.exists()
        (listed,) = removed_copies.kept()
        assert (listed.words, listed.size, listed.deleted_on) == ("Removed document", 40, "")
    _sweep()
    assert source.exists() == damaged  # A damaged record's 30 days start again.


def test_a_folder_that_cant_be_read_is_listed_and_goes_once_it_can(kept, monkeypatch):
    from row_bot import removed_copies

    service, clock, _notes = kept
    source = _source(service)
    with monkeypatch.context() as held:
        held.setattr(removed_copies, "_own_files", lambda *_args: _refuse())
        _sweep()
        assert [(copy.words, copy.deleted_on) for copy in removed_copies.kept()] == [("Lease.pdf", "2027-01-23")]
        clock[0] = START + 30 * DAY
        _sweep()
        assert source.exists() and len(removed_copies.kept()) == 1
    _sweep()
    assert not source.parent.exists()


def _refuse():
    raise PermissionError("held by another app")


@pytest.mark.parametrize("files", [None, "Lease-0123456789.pdf", 5, {"a": 1}])
def test_a_record_without_a_list_of_files_still_deletes_row_bots_own(kept, files):
    from row_bot import kept_copies, removed_copies

    service, _clock, _notes = kept
    source = _source(service)
    removed_copies.keep(source.parent.name)
    held = kept_copies.read(_record(source.parent))
    kept_copies.write(_record(source.parent), {**held, "files": files})
    assert len(removed_copies.delete_now().gone) == 1 and not source.exists()


def test_delete_the_copy_now_takes_one_or_all_and_says_so(kept):
    from row_bot import storage_areas

    service, _clock, notes = kept
    first, second, third = (_source(service, name=f"{name}.txt") for name in ("One", "Two", "Three"))
    _sweep()
    plan = storage_areas.delete_removed(first.parent.name)
    assert plan["outcome"] == "deleted" and len(plan["removed"]) == 2
    assert not first.parent.exists() and second.exists() and third.exists()
    assert "the copy of a removed document" in notes[-1]["description"]
    assert storage_areas.delete_removed(first.parent.name)["outcome"] == "gone"

    plan = storage_areas.delete_removed(None)
    assert plan["outcome"] == "deleted" and plan["removed"] == [] and not second.exists() and not third.exists()
    assert "2 copies of removed documents" in notes[-1]["description"]


def test_a_remove_all_of_many_documents_is_listed_in_part_and_counted_and_deleted_whole(kept, monkeypatch):
    from row_bot import removed_copies, storage_areas

    service, _clock, _notes = kept
    monkeypatch.setattr(storage_areas, "MOST_LISTED", 3)
    sources = [_source(service, name=f"Note {number}.txt") for number in range(5)]
    _sweep()
    reads = []
    library = removed_copies._library
    monkeypatch.setattr(removed_copies, "_library", lambda removal="": reads.append(removal) or library(removal))
    plan = storage_areas.free_up_plan(storage_areas.DOCUMENTS)
    assert len(plan["removed"]) == 3 and plan["removed_count"] == 5 and plan["removed_bytes"] == 5 * 40
    storage_areas.delete_removed(None)
    assert not any(source.exists() for source in sources)
    assert sorted(filter(None, reads)) == sorted(source.parent.name for source in sources), "each looks up its own removal only"


def _damaged(service, name: str = "jobs.corrupt-20260301T101010.db") -> Path:
    """A list of documents that was damaged and set aside, by its name in earlier versions and in this one."""
    damaged = service.root / name
    damaged.write_bytes(b"d" * 70)
    return damaged


def test_a_damaged_list_set_aside_goes_30_days_after_the_update(kept):
    from row_bot import removed_copies, storage_areas

    service, clock, _notes = kept
    old = [_damaged(service), _damaged(service, "jobs.corrupt-20260301T101010-0a1b2c3d.db")]
    theirs = [_damaged(service, name) for name in (
        "jobs.corrupt.db", "my jobs.corrupt-20260301T101010.db", "jobs.corrupt-20260301T101010.db.bak",
        "jobs.corrupt-20260301T101010-copy.db")]
    before = (service.root / "jobs.db").read_bytes()
    os.utime(old[0], (START - 400 * DAY,) * 2)
    _record(old[0]).parent.rmdir()  # This version hasn't swept yet.
    _sweep()
    plan = storage_areas.free_up_plan(storage_areas.DOCUMENTS)
    assert [(item["words"], item["size_bytes"], item["deleted_on"]) for item in plan["removed"]] == [
        ("Damaged list of documents", 70, "2027-01-23")] * 2
    assert plan["removed_before_update"] and storage_areas.size_of(removed_copies.places(), []) == 140
    own, leave = storage_areas.area("chats").parts()
    assert set(old) <= set(leave) and service.root in own  # Counted once, in Document copies.

    clock[0] = START + 30 * DAY - 60
    _sweep()
    assert all(damaged.is_file() for damaged in old)
    clock[0] = START + 30 * DAY
    _sweep()  # The computer's clock was weeks behind at the first start, and is right now.
    assert all(damaged.is_file() for damaged in old) and {copy.deleted_on for copy in removed_copies.kept()} == {""}
    first_days_over()
    _sweep()
    assert not any(damaged.exists() for damaged in old) and removed_copies.kept() == []
    assert all(file.is_file() for file in theirs)
    assert (service.root / "jobs.db").read_bytes() == before
    assert not list(_record(old[0]).parent.iterdir())


def test_a_list_this_version_finds_damaged_goes_30_days_after_it_was_set_aside(kept):
    from row_bot import removed_copies
    from row_bot.document_jobs import DocumentJobService

    service, clock, _notes = kept
    for file in service.root.glob("jobs.db*"):
        file.unlink()
    (service.root / "jobs.db").write_bytes(b"not a database, with a removed document's notes")
    DocumentJobService(_data(service))
    (damaged,) = service.root.glob("jobs.corrupt-*.db")
    _sweep()
    (copy,) = removed_copies.kept()
    assert (copy.copy_id, copy.before_update) == (damaged.stem, False)
    clock[0] = START + 30 * DAY
    _sweep()
    assert not damaged.exists() and (service.root / "jobs.db").is_file()


def test_the_documents_a_damaged_list_named_keep_their_files(kept):
    """The new list knows none of them. Only what the person removed, or asked to remove, goes."""
    from row_bot import removed_copies
    from row_bot.document_jobs import DocumentJobService

    service, clock, _notes = kept
    listed, waiting = _job(service, "completed", record=True), _job(service, "queued")
    saved = service.completed_root / listed / "notes.txt"
    for folder in (service.staging_root / waiting, service.work_root / waiting, service.work_root / listed):
        folder.mkdir(parents=True)
        (folder / "source.txt").write_bytes(b"the only copy " + folder.parent.name.encode())
    removing = _source(service, status="partial")
    for file in service.root.glob("jobs.db*"):
        file.unlink()
    (service.root / "jobs.db").write_bytes(b"not a database")

    service = DocumentJobService(_data(service))
    service.recover_unfinished()
    assert service.list_document_records() == []
    for day in (0, 30, 60):
        clock[0] = START + day * DAY
        _sweep()
        assert saved.read_bytes() == b"x" * 10
        aside = sorted(path.read_bytes() for path in (service.root / "recovery_orphans").rglob("source.txt"))
        assert aside == [b"the only copy staging", b"the only copy work", b"the only copy work"]
        # A removal the damaged list had not finished: the person did ask for it, and Storage lists it until then.
        assert removing.exists() is (day < 30)
        assert (removing.parent.name in {copy.copy_id for copy in removed_copies.kept()}) is (day < 30)


@pytest.mark.parametrize("status", ["indexing", "extracting"])
def test_a_damaged_list_stays_while_a_document_is_read(kept, status):
    from row_bot import removed_copies

    service, _clock, _notes = kept
    damaged = _damaged(service)
    _sweep()
    job = _job(service, status)
    assert removed_copies.delete_now().left == 1 and damaged.is_file()
    _sweep()
    assert damaged.is_file()
    with service._connect() as conn:
        conn.execute("UPDATE document_jobs SET status='completed' WHERE id=?", (job,))
        conn.commit()
    conn.close()
    _sweep()  # Asked for once: it goes by itself when it can.
    assert not damaged.exists()


@pytest.mark.parametrize("there", ["missing", "unreadable", "the same file"])
def test_a_damaged_list_stays_while_there_is_no_other(kept, there):
    from row_bot import removed_copies

    service, clock, _notes = kept
    damaged, database = _damaged(service), service.root / "jobs.db"
    _sweep()
    if there == "the same file":
        damaged.unlink()
        os.link(database, damaged)
    else:
        os.rename(database, service.root / "away.db")
        if there == "unreadable":
            database.write_bytes(b"not a database, for as long as this lasts")
    clock[0] = START + 40 * DAY
    _sweep()
    removed_copies.delete_now()
    assert damaged.is_file()


@pytest.mark.parametrize("where", ["itself", "parent"])
def test_no_link_to_a_damaged_list_is_followed(kept, tmp_path, where):
    from row_bot import removed_copies

    service, clock, _notes = kept
    outside = tmp_path / "outside"
    outside.mkdir()
    damaged = _damaged(service)
    _sweep()
    moved = damaged if where == "itself" else service.root
    os.rename(moved, outside / "moved")
    _plant(moved, outside / "moved")
    clock[0] = START + 40 * DAY
    _sweep()
    removed_copies.delete_now()
    assert (outside / "moved" if where == "itself" else outside / "moved" / damaged.name).is_file()


def test_the_storage_area_counts_what_is_kept(kept):
    from row_bot import removed_copies, storage_areas

    service, _clock, _notes = kept
    source = _source(service)
    removed_copies.keep(source.parent.name)
    assert storage_areas.size_of(*storage_areas.area(storage_areas.DOCUMENTS).parts()) == 40
    own, leave = storage_areas.area("chats").parts()
    assert source.parent in leave and _data(service) / "document_ingestion" in own


def test_delete_the_copy_now_is_tried_again_by_itself(kept, monkeypatch):
    from row_bot import file_replace, storage_areas

    service, _clock, notes = kept
    source, other = _source(service), _source(service, name="Other.txt")
    _sweep()
    with monkeypatch.context() as patch:
        patch.setattr(file_replace, "unlink", lambda path: (_ for _ in ()).throw(PermissionError(13, "held", str(path))))
        plan = storage_areas.delete_removed(source.parent.name)
    assert plan["outcome"] == "in_use" and source.exists() and notes == []
    assert {item["copy_id"]: item["deleted_on"] for item in plan["removed"]} == {
        source.parent.name: "2026-12-24", other.parent.name: "2027-01-23"}
    _sweep()
    assert not source.exists() and other.exists()


def test_dating_a_removal_never_stops_it(kept, monkeypatch):
    from row_bot import kept_copies, removed_copies

    service, _clock, _notes = kept
    source = _source(service)
    with monkeypatch.context() as patch:
        patch.setattr(kept_copies, "write", lambda *_args: (_ for _ in ()).throw(OSError("full")))
        removed_copies.keep(source.parent.name)
    assert removed_copies.kept() == []
    _sweep()
    assert len(removed_copies.kept()) == 1


def test_a_removal_with_nothing_kept_leaves_no_record(kept):
    from row_bot import kept_copies, removed_copies

    service, _clock, _notes = kept
    removed_copies.keep(_finished(service, uuid.uuid4().hex, "complete"))
    _sweep()
    assert not list(kept_copies.folder(kept_copies.DOCUMENT_REMOVALS).iterdir())


def test_the_real_sweep_deletes_them(kept, monkeypatch):
    from row_bot import kept_copies, knowledge_graph, memory_traces, removed_copies

    service, clock, _notes = kept
    source = _source(service)
    removed_copies.keep(source.parent.name)
    for module, name in ((memory_traces, "clean_up"), (knowledge_graph, "compact_once")):
        monkeypatch.setattr(module, name, lambda *_args, **_kwargs: None)
    for name in ("_sweep_memory_backups", "_sweep_vault"):
        monkeypatch.setattr(kept_copies, name, lambda: None)
    assert kept_copies.sweep() == 0 and source.exists()
    clock[0] = START + 30 * DAY
    assert kept_copies.sweep() == 1 and not source.parent.exists()


def test_a_restore_keeps_what_is_kept_here_and_its_date_and_a_backup_never_holds_either(kept, tmp_path):
    from row_bot import profile_restore, removed_copies
    from row_bot.application import profile_backup

    service, clock, _notes = kept
    data = _data(service)
    (data / "notes.json").write_text('"before"', encoding="utf-8")
    source = _source(service, name="Private lease.pdf")
    removed_copies.keep(source.parent.name)
    before = _record(source.parent).read_bytes()
    archive = Path(profile_backup.create_backup(data, tmp_path / "Backups")["path"])
    with zipfile.ZipFile(archive) as bundle:
        assert not any(b"Private lease" in bundle.read(name) for name in bundle.namelist())

    (data / "notes.json").write_text('"after"', encoding="utf-8")
    profile_backup.stage_restore(archive, data, source_name=archive.name)
    assert profile_restore.apply_pending(data)["status"] == "applied"
    assert (data / "notes.json").read_text(encoding="utf-8") == '"before"'
    assert _record(source.parent).read_bytes() == before and source.exists()
    clock[0] = START + 30 * DAY
    _sweep()
    assert not source.exists() and not _record(source.parent).exists()


def test_a_library_that_is_only_readable_is_only_read(kept):
    """The check opens the queue read only: it makes no database and changes none."""
    from row_bot import removed_copies

    service, _clock, _notes = kept
    source = _source(service)
    with sqlite3.connect(service.root / "jobs.db") as conn:
        before = conn.execute("PRAGMA data_version").fetchone(), conn.total_changes
        removed_copies.keep(source.parent.name)
        assert (conn.execute("PRAGMA data_version").fetchone(), conn.total_changes) == before
