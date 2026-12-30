"""Remove deletes what Row-Bot wrote of a document while reading it, from the file itself (5.6)."""
# ruff: noqa: F811 -- the shared library fixture.
import json
import shutil
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace

import pytest

from tests.subsystem.knowledge_graph.test_document_removal import document, stack  # noqa: F401
from tests.subsystem.knowledge_graph.test_forgotten_elsewhere import at_each_pause

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]
SECTION, GROUP, FACT = "zanzibarquux section", "zanzibarquux group", "Derived synthetic document knowledge."


def read_in_full(stack, name="notes.txt"):
    doc = document(stack, name)
    for index in range(3):
        stack["service"].store_map_summary(doc["job"].id, index, f"{SECTION} {index} {doc['job'].id}")
    stack["service"].store_reduce_summary(doc["job"].id, 0, 0, f"{GROUP} {doc['job'].id}")
    return doc["job"].id


def on_disk(stack) -> bytes:
    """The document store as anyone could read it: its file and its write-ahead log."""
    path = stack["service"].db_path
    return b"".join(part.read_bytes() for part in (path, path.with_name(path.name + "-wal")) if part.exists())


def left(stack, *words):
    held = on_disk(stack)
    return [word for word in words or (SECTION, GROUP, FACT) if word.encode() in held]


def as_before_5_6(stack, job, *, status="complete", snapshot=None):
    """A removal an earlier version finished: its text stays, and what it deleted stays in the file's free space."""
    service = stack["service"]
    with sqlite3.connect(service.db_path) as conn:
        conn.execute("DELETE FROM document_records WHERE document_id=?", (job,))
        conn.execute("INSERT INTO document_removals VALUES(?,?,?,?,?,?)", (
            job, job, json.dumps(snapshot or {"entities": [{"id": "e1", "subject": "Kite", "description": FACT}]}),
            json.dumps({"removal_id": job, "document_id": job, "status": status}), "x", "x"))


@pytest.mark.parametrize("everything", [False, True])
def test_remove_deletes_its_notes_from_the_file_itself(stack, everything):
    job = read_in_full(stack)
    kept = None if everything else read_in_full(stack, "kept.txt")
    assert left(stack, SECTION, GROUP) == [SECTION, GROUP]
    result = stack["docs"].clear_documents_details() if everything else stack["docs"].remove_document_details(job)
    assert result["status"] == "complete"
    assert left(stack, f"{SECTION} 0 {job}", f"{GROUP} {job}", FACT) == []
    # The file it was read from is kept, as before.
    assert any(item["kind"] == "document_source" for item in result["retained_copies"])
    if kept:
        assert len(list(stack["service"].iter_map_summaries(kept))) == 3
        assert left(stack, f"{SECTION} 0 {kept}")


def test_a_removal_that_stopped_deletes_them_when_it_is_finished(stack, monkeypatch):
    job = read_in_full(stack)
    rebuild = stack["kg"].rebuild_fts_index

    def fail(**_kwargs):
        raise OSError("synthetic")

    monkeypatch.setattr(stack["kg"], "rebuild_fts_index", fail)
    assert stack["docs"].remove_document_details(job)["status"] == "partial"
    stack["service"].clean_up_removed()
    # What a retry needs is still there, also after a sweep.
    (snapshot,) = [stack["service"].latest_removal(job)["snapshot"]]
    assert snapshot["entities"][0]["description"] == FACT
    monkeypatch.setattr(stack["kg"], "rebuild_fts_index", rebuild)
    assert stack["docs"].remove_document_details(job)["status"] == "complete"
    assert left(stack) == []


def test_the_sweep_deletes_what_earlier_versions_kept_of_removed_documents(stack):
    from row_bot import kept_copies

    service = stack["service"]
    removed, stopped, kept = (read_in_full(stack, f"{name}.txt") for name in ("removed", "stopped", "kept"))
    as_before_5_6(stack, removed)
    as_before_5_6(stack, stopped, status="partial")
    # Deleted long ago, with nothing overwriting it.
    with sqlite3.connect(service.db_path) as conn:
        conn.execute("CREATE TABLE old_text(words TEXT)")
        conn.executemany("INSERT INTO old_text VALUES(?)", [(f"longgone {index} " + "x" * 900,) for index in range(60)])
        conn.commit()
        conn.execute("DELETE FROM old_text")
    assert left(stack, "longgone") == ["longgone"]
    kept_copies.sweep()
    assert left(stack, f"{SECTION} 0 {removed}", f"{GROUP} {removed}", "longgone") == []
    assert service.latest_removal(removed)["snapshot"]["entities"] == [{"id": "e1"}]
    # One that stopped keeps its own until it is finished, and a document in the library everything.
    assert service.latest_removal(stopped)["snapshot"]["entities"][0]["description"] == FACT
    assert len(list(service.iter_map_summaries(stopped))) == len(list(service.iter_map_summaries(kept))) == 3
    assert service.clean_up_removed() == 0


def test_the_sweep_leaves_a_library_document_its_notes_also_after_clear_finished(stack):
    from row_bot import knowledge_views as views, kept_copies

    service = stack["service"]
    waiting, cleared = (read_in_full(stack, f"{name}.txt") for name in ("waiting", "cleared"))
    service.finalize_batch(service.get_job(cleared).batch_id)
    assert service.clear_finished() == 1
    with pytest.raises(KeyError):
        service.get_job(cleared)
    before = [views.read_document_detail(job).sections.items for job in (waiting, cleared)]
    for _ in range(2):
        kept_copies.sweep()
    assert [views.read_document_detail(job).sections.items for job in (waiting, cleared)] == before
    assert [len(sections) for sections in before] == [3, 3]
    assert len(left(stack, f"{SECTION} 2 {waiting}", f"{SECTION} 2 {cleared}")) == 2


def test_the_store_is_compacted_once_and_again_only_when_it_could_not_be(stack, monkeypatch):
    service = stack["service"]
    version = lambda: sqlite3.connect(service.db_path).execute("PRAGMA user_version").fetchone()[0]  # noqa: E731
    real = shutil.disk_usage
    monkeypatch.setattr("row_bot.sqlite_cleanup.shutil.disk_usage", lambda _path: SimpleNamespace(free=0))
    assert not service.compact_once() and version() == 1
    monkeypatch.setattr("row_bot.sqlite_cleanup.shutil.disk_usage", real)
    assert service.compact_once() and version() == 2
    # Opening the store again never lowers it, so it isn't compacted at every start.
    type(service)(service.data_dir)
    assert version() == 2
    monkeypatch.setattr("row_bot.sqlite_cleanup.shutil.disk_usage", lambda _path: pytest.fail("compacted again"))
    assert service.compact_once()
    # 5.5.2 sets it back at every start, and deletes without overwriting: done again after it.
    with sqlite3.connect(service.db_path) as conn:
        conn.execute("PRAGMA user_version=1")
    monkeypatch.setattr("row_bot.sqlite_cleanup.shutil.disk_usage", real)
    assert service.compact_once() and version() == 2


def test_an_upload_during_the_compaction_waits_for_it(stack, monkeypatch):
    """On a large store it can take longer than SQLite waits before it calls the store locked."""
    service = stack["service"]
    connect, compacting = service._connect, threading.Event()

    def impatient():
        conn = connect()
        conn.execute("PRAGMA busy_timeout=20")
        return conn

    def compact(conn, _path, _version):
        conn.execute("BEGIN EXCLUSIVE")
        compacting.set()
        threading.Event().wait(0.3)  # Many times the 20 ms.
        conn.rollback()

    monkeypatch.setattr(service, "_connect", impatient)
    monkeypatch.setattr("row_bot.sqlite_cleanup.compact_once", compact)
    with ThreadPoolExecutor(2) as pool:
        done = pool.submit(service.compact_once)
        assert compacting.wait(10)
        batch = pool.submit(service.create_batch).result(timeout=10)
        assert done.result(timeout=10)
    assert service.get_batch(batch).id == batch


def test_an_upload_starts_at_every_pause_while_a_reader_keeps_the_tidy_trying(stack, monkeypatch):
    service, uploads = stack["service"], []
    read_in_full(stack)

    def upload() -> None:
        uploads.append(service.create_batch())

    at_each_pause(monkeypatch, upload)
    with closing(sqlite3.connect(service.db_path, isolation_level=None)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM document_records").fetchone()
        upload()
        assert not service.empty_write_ahead_log()
    assert 11 <= len(uploads) <= 12  # One before, and one at each pause of the second it tries for.
    assert all(service.get_batch(batch).id == batch for batch in uploads)
    assert service.empty_write_ahead_log()


@pytest.mark.slow
@pytest.mark.parametrize("tidy", ["empty_write_ahead_log", "compact_once"])
def test_a_document_being_read_is_never_refused_by_the_tidy_which_tries_again_later(stack, tidy):
    """The one-time rewrite holds the documents' own lock while it tries, so it gives up long before a write does."""
    service, stop = stack["service"], threading.Event()
    job = document(stack, "notes.txt")["job"].id
    with sqlite3.connect(service.db_path) as conn:
        conn.execute("PRAGMA user_version=1")

    def read_on():
        saved = 0
        while not stop.is_set():
            service.store_map_summary(job, saved, f"{SECTION} {saved}")
            saved += 1
        return saved

    reader = sqlite3.connect(service.db_path)
    try:
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM document_records").fetchone()
        with ThreadPoolExecutor(1) as pool:
            writing = pool.submit(read_on)
            try:
                assert not getattr(service, tidy)()
            finally:
                stop.set()
            assert writing.result(timeout=30) > 0
    finally:
        reader.close()
    assert getattr(service, tidy)()


def test_compacting_keeps_which_of_two_removals_came_last(stack):
    service = stack["service"]
    with sqlite3.connect(service.db_path) as conn:
        for index in range(40):
            conn.execute("INSERT INTO document_removals VALUES(?,?,'{}','{}','same','same')",
                         (f"r{(index * 17) % 40:02}", f"t{index % 2}"))
        conn.execute("DELETE FROM document_removals WHERE rowid % 3 = 0")
    before = [service.latest_removal(target)["removal_id"] for target in ("t0", "t1")]
    assert service.compact_once()
    assert [service.latest_removal(target)["removal_id"] for target in ("t0", "t1")] == before


def test_a_removal_held_up_after_its_memories_went_keeps_none_of_their_words(stack, monkeypatch):
    job = read_in_full(stack)
    remove = type(stack["service"]).remove_document_record

    def fail(*_args, **_kwargs):
        raise OSError("synthetic")

    monkeypatch.setattr(type(stack["service"]), "remove_document_record", fail)
    result = stack["docs"].remove_document_details(job)
    assert result["status"] == "partial" and result["stages"]["derived_knowledge"] == "complete"
    assert left(stack, FACT) == []
    assert all(set(entity) == {"id"} for entity in stack["service"].latest_removal(job)["snapshot"]["entities"])
    monkeypatch.setattr(type(stack["service"]), "remove_document_record", remove)
    result = stack["docs"].remove_document_details(job)
    assert result["status"] == "complete" and result["derived_entities_removed"] == 1
    assert left(stack) == []


def test_a_removal_completes_while_the_store_is_read_and_the_next_sweep_empties_its_log(stack):
    from row_bot import kept_copies

    job = read_in_full(stack)
    reader = sqlite3.connect(stack["service"].db_path)
    try:
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM document_map_summaries").fetchone()
        assert stack["docs"].remove_document_details(job)["status"] == "complete"
        assert not stack["service"].empty_write_ahead_log()
    finally:
        reader.close()
    kept_copies.sweep()
    assert left(stack) == []


@pytest.mark.parametrize("reviewed", [False, True])
def test_clear_finished_keeps_the_sections_of_a_document_in_the_library(stack, reviewed):
    from row_bot import knowledge_views as views
    from row_bot.document_jobs import document_control_snapshot

    service = stack["service"]
    job = read_in_full(stack)
    service.finalize_batch(service.get_job(job).batch_id)
    if reviewed:
        with sqlite3.connect(service.db_path) as conn:
            conn.row_factory = sqlite3.Row
            expected = document_control_snapshot(conn, [service.get_job(job).batch_id])
        assert service.clear_finished(expected_snapshot=expected, validate=lambda: None) == 1
    else:
        assert service.clear_finished() == 1
    with pytest.raises(KeyError):
        service.get_job(job)
    detail = views.read_document_detail(job)
    assert detail.document.record_state == "record_only"
    assert [section.index for section in detail.sections.items] == [0, 1, 2]
    assert detail.sections.items[1].summary == f"{SECTION} 1 {job}"
    # Removed after that, they go too.
    assert stack["docs"].remove_document_details(job)["status"] == "complete"
    assert left(stack) == []
