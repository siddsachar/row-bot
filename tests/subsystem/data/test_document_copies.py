"""R11: document processing copies are set aside for 30 days, can be put back until then, and only Row-Bot's own
copies that no document still needs are ever taken. Scratch data folders only."""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

DAY = 86400.0
NOW = time.mktime((2026, 12, 24, 12, 0, 0, 0, 0, -1))


@pytest.fixture
def ingestion(tmp_path, monkeypatch):
    from row_bot.document_jobs import DocumentJobService

    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    notes: list[dict] = []
    monkeypatch.setattr("row_bot.activity_log.record", lambda call: notes.append(dict(call.decisions[0])))
    service = DocumentJobService(data)
    return service, notes


def _job(service, status: str, *, record: bool = False, name: str = "notes.txt") -> str:
    job_id = uuid.uuid4().hex
    now = "2026-12-01T00:00:00+00:00"
    batch = service.create_batch()
    with service._connect() as conn:
        conn.execute("INSERT INTO document_jobs (id,batch_id,sequence,original_name,stored_name,staged_path,"
                     "content_sha256,size_bytes,extension,status,stage,created_at,updated_at) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (job_id, batch, 1, name, "notes.txt", "staged", "0" * 64, 10, ".txt", status,
                      "parse", now, now))
        if record:
            conn.execute("INSERT INTO document_records (document_id,original_name,stored_name,staged_path,"
                         "content_sha256,size_bytes,searchable_at) VALUES (?,?,?,?,?,?,?)",
                         (job_id, name, "notes.txt", "staged", "0" * 64, 10, now))
            saved = service.completed_root / job_id / "notes.txt"  # As every finished document has.
            saved.parent.mkdir(parents=True)
            saved.write_bytes(b"x" * 10)
        conn.commit()
    conn.close()
    return job_id


def _removal(service, target: str, status: str, *, name: str = "") -> str:
    removal_id = uuid.uuid4().hex
    snapshot = json.dumps({"record": {"original_name": name}} if name else {})
    with service._connect() as conn:
        conn.execute("INSERT INTO document_removals (id,target,snapshot,result,created_at,updated_at) "
                     "VALUES (?,?,?,?,?,?)", (removal_id, target, snapshot, json.dumps({"status": status}), "t", "t"))
        conn.commit()
    conn.close()
    return removal_id


def _folder(path: Path, size: int = 100) -> Path:
    path.mkdir(parents=True)
    (path / f"source-{'a' * 64}.txt").write_bytes(b"x" * size)
    return path


def test_each_kind_is_found_and_only_what_no_document_still_needs(ingestion):
    from row_bot import document_copies

    service, _notes = ingestion
    base = service.root
    finished = _folder(base / "work" / _job(service, "completed", record=True), 100)
    removed_earlier = _folder(base / "work" / uuid.uuid4().hex, 20)
    interrupted = _folder(base / "recovery_orphans" / f"work-{uuid.uuid4().hex}-20261201T101010123456", 5)
    gone_finish = _folder(base / "recovery_orphans" / f"finalize-{uuid.uuid4().hex}", 3)
    # Still needed: a document processing, one failed and waiting for its retry, one being removed, an unfinished
    # finish, a removal that didn't finish; and names Row-Bot doesn't make.
    kept = [
        _folder(base / "work" / _job(service, "extracting")),
        _folder(base / "work" / _job(service, "failed")),
        _folder(base / "work" / _job(service, "searchable", record=True)),
        _folder(base / "recovery_orphans" / f"finalize-{_job(service, 'failed')}"),
        _folder(base / "retired" / _removal(service, uuid.uuid4().hex, "partial")),
        _folder(base / "retired" / _removal(service, uuid.uuid4().hex, "complete")),  # removed_copies' own.
        _folder(base / "work" / "rebuild-abc"),
        _folder(base / "work" / "My notes"),
        _folder(base / "recovery_orphans" / "something else"),
    ]
    being_removed = _job(service, "completed", record=True)
    _removal(service, being_removed, "running")
    kept.append(_folder(base / "work" / being_removed))

    found = {copy.path: (copy.kind, copy.size) for copy in document_copies.found()}

    assert found == {finished: ("finished", 100), removed_earlier: ("removed", 20),
                     interrupted: ("interrupted", 5), gone_finish: ("interrupted", 3)}
    assert not set(found) & set(kept)


def test_nothing_is_found_before_anything_was_processed(tmp_path, monkeypatch):
    from row_bot import document_copies

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    _folder(tmp_path / "document_ingestion" / "work" / uuid.uuid4().hex)
    assert document_copies.found() == []


def test_set_aside_keeps_them_30_days_then_the_daily_pass_deletes_them(ingestion):
    from row_bot import document_copies, storage_cleanup

    service, notes = ingestion
    finished = _folder(service.root / "work" / _job(service, "completed", record=True), 100)
    recovery = _folder(service.root / "retired" / _removal(service, uuid.uuid4().hex, "complete"), 50)

    moved = storage_cleanup.set_aside_document_copies(now=NOW)

    assert [copy.kind for copy in moved] == ["finished"], "a removed document's copy has its own date"
    assert not finished.exists() and recovery.is_dir()
    (item,) = document_copies.held(now=NOW)
    assert (item.kind, item.size, item.deleted_on) == ("finished", 100, "2027-01-23")
    assert notes[-1]["label"] == "Set aside document processing copies"
    assert "deleted on 23 Jan 2027" in notes[-1]["description"]

    storage_cleanup.clean_up(now=NOW + 29 * DAY)
    assert document_copies.held(now=NOW + 29 * DAY) == [item]
    result = storage_cleanup.clean_up(now=NOW + 30 * DAY)
    assert document_copies.held() == [] and result["document_copies_deleted"] == 1
    assert not (service.root / "held").exists() or not any((service.root / "held").iterdir())
    assert notes[-1]["label"] == "Deleted document processing copies"
    assert recovery.is_dir()


def _held_recovery(service, name: str = "", size: int = 50) -> Path:
    """A removed document's copy as a build before 5.6 set it aside; where it is put back to."""
    home = service.root / "retired" / _removal(service, uuid.uuid4().hex, "complete", name=name)
    _folder(service.root / "held" / "20261224" / "recovery" / home.name, size)
    return home


def test_each_can_be_put_back(ingestion):
    from row_bot import document_copies

    service, _notes = ingestion
    finished = _folder(service.root / "work" / _job(service, "completed", record=True), 100)
    recovery = _held_recovery(service)

    moved = document_copies.set_aside(now=NOW)
    assert [copy.kind for copy in moved] == ["finished"]
    held = {item.kind: item for item in document_copies.held(now=NOW)}

    assert document_copies.put_back(held["recovery"].hold_id) == "restored"
    assert (recovery / f"source-{'a' * 64}.txt").read_bytes() == b"x" * 50
    assert document_copies.put_back(held["recovery"].hold_id) == "gone"
    # Something has the name there now: it stays held, and nothing is overwritten.
    finished.mkdir()
    assert document_copies.put_back(held["finished"].hold_id) == "taken"
    assert held["finished"].path.is_dir() and not any(finished.iterdir())
    assert document_copies.put_back("../../escape") == "gone"


def test_delete_now_deletes_only_what_is_held(ingestion):
    from row_bot import storage_cleanup

    service, notes = ingestion
    _folder(service.root / "work" / _job(service, "completed", record=True), 100)
    left = _folder(service.root / "work" / _job(service, "completed", record=True), 7)
    storage_cleanup.set_aside_document_copies(now=NOW)
    later = _folder(left.parent / _job(service, "completed", record=True))

    gone = storage_cleanup.delete_held_document_copies()

    assert len(gone) == 2 and later.is_dir()
    assert "set aside earlier" in notes[-1]["description"]


def test_a_folder_holding_a_link_is_never_moved_or_deleted(ingestion, tmp_path):
    from row_bot import document_copies

    service, _notes = ingestion
    outside = tmp_path / "theirs"
    outside.mkdir()
    (outside / "precious.txt").write_text("keep", encoding="utf-8")
    folder = _folder(service.root / "work" / _job(service, "completed", record=True))
    link = folder / "index"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(outside), str(link))
    linked_entry = service.root / "work" / _job(service, "completed", record=True)
    linked_entry.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(outside, linked_entry, target_is_directory=True)
    except OSError:
        import _winapi

        _winapi.CreateJunction(str(outside), str(linked_entry))

    assert document_copies.found() == []
    assert document_copies.set_aside(now=NOW) == []
    assert folder.is_dir() and (outside / "precious.txt").read_text(encoding="utf-8") == "keep"


def _plant(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


@pytest.mark.parametrize("where", ["inside", "itself", "kind", "day"])
def test_the_30_day_delete_and_delete_now_never_follow_a_link(ingestion, tmp_path, where):
    """A junction (Windows) or symlink planted anywhere in the hold, pointing at a folder outside: neither the daily
    pass's 30-day delete nor Delete now nor Put back touches it."""
    from row_bot import document_copies, storage_cleanup

    service, _notes = ingestion
    name = uuid.uuid4().hex
    outside = tmp_path / "outside"
    (outside / name).mkdir(parents=True)
    (outside / name / "theirs.txt").write_text("keep", encoding="utf-8")
    (outside / "theirs.txt").write_text("keep", encoding="utf-8")
    day = service.root / "held" / "20261124"
    if where == "inside":
        real = day / "finished" / name
        real.mkdir(parents=True)
        _plant(real / "index", outside)
    elif where == "itself":
        _plant(day / "finished" / name, outside / name)
    elif where == "kind":
        _plant(day / "finished", outside)
    else:
        _plant(day, outside)

    assert document_copies.held(now=NOW) == []
    storage_cleanup.clean_up(now=NOW + 60 * DAY)
    assert document_copies.delete_held() == []
    assert document_copies.put_back(f"20261124-finished-{name}") == "gone"
    assert (outside / name / "theirs.txt").read_text(encoding="utf-8") == "keep"
    assert (outside / "theirs.txt").read_text(encoding="utf-8") == "keep"


def test_a_copy_is_never_set_aside_into_a_hold_that_is_a_link(ingestion, tmp_path):
    from row_bot import document_copies

    service, _notes = ingestion
    finished = _folder(service.root / "work" / _job(service, "completed", record=True), 10)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    _plant(service.root / "held", outside)
    assert document_copies.set_aside(now=NOW) == []
    assert finished.is_dir() and not any(outside.rglob("*"))


def test_each_held_copy_names_its_document_while_the_queue_knows_it(ingestion):
    """Storage lists "Launch checklist.md · processing copy · 6 MB", not only the kind: the person can tell which
    document each one was. With the name gone, the kind's words."""
    from row_bot import storage_areas

    service, _notes = ingestion
    base = service.root
    _folder(base / "work" / _job(service, "completed", record=True, name="Launch checklist.md"), 60)
    interrupted = _job(service, "completed", record=True, name="Q3 plan.docx")
    _folder(base / "recovery_orphans" / f"finalize-{interrupted}", 20)
    _held_recovery(service, "Old budget.pdf", 40)
    _folder(base / "work" / uuid.uuid4().hex, 30)  # Removed before 5.5.1: no name left anywhere.
    _folder(base / "work" / _job(service, "completed", record=True, name="two\nlines\x07" + "x" * 300 + ".md"), 10)

    storage_areas.free_up(storage_areas.DOCUMENTS)
    words = sorted(item["words"] for item in storage_areas.free_up_plan(storage_areas.DOCUMENTS)["held"])

    assert words[:4] == ["Copy from a document removed earlier", "Launch checklist.md · processing copy",
                         "Old budget.pdf · recovery copy", "Q3 plan.docx · processing copy"]
    (long,) = words[4:]
    assert long.startswith("two lines xxx") and "\n" not in long and "\x07" not in long
    assert long.endswith("… · processing copy") and len(long) <= 200


def _listed_but_unfinished(service, end: str) -> tuple[str, Path, bytes]:
    """A document search has, whose reading then failed or was cancelled: its only source is in staging."""
    import hashlib

    batch = service.create_batch()
    job = service.create_staging_job(batch, 0, "lease.txt")
    source, content = Path(job.staged_path), f"The words of the lease {job.id}".encode()
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(content)
    service.complete_staging(job.id, hashlib.sha256(content).hexdigest(), len(content), source)
    service.finish_batch_staging(batch)
    for status in ("indexing", "searchable", "extracting"):
        service.mark_searchable(job.id) if status == "searchable" else service.transition_job(job.id, status)
    service.transition_job(job.id, end)
    with service._connect() as conn:
        conn.execute("UPDATE document_batches SET status='completed_with_errors' WHERE id=?", (batch,))
        conn.commit()
    conn.close()
    return job.id, source, content


def _clear_finished(service, reviewed: bool) -> None:
    from row_bot.document_jobs import document_control_snapshot

    if not reviewed:
        service.clear_finished()
        return
    with service._connect() as conn:
        batches = [row[0] for row in conn.execute("SELECT id FROM document_batches")]
        snapshot = document_control_snapshot(conn, batches)
    conn.close()
    service.clear_finished(expected_snapshot=snapshot, validate=lambda: None)


@pytest.mark.parametrize("reviewed", [True, False])
@pytest.mark.parametrize("end", ["failed", "cancelled"])
def test_a_document_in_the_library_never_loses_its_only_source(ingestion, end, reviewed):
    """Clear finished took its queue row, start-up set its source aside as nobody's, and Free up deleted it."""
    from row_bot import document_copies

    service, _notes = ingestion
    document, source, content = _listed_but_unfinished(service, end)
    _clear_finished(service, reviewed)
    service.recover_unfinished()
    assert [row["document_id"] for row in service.list_document_records()] == [document]
    assert source.read_bytes() == content
    assert document_copies.found() == [] and document_copies.set_aside() == []


@pytest.mark.parametrize("where", ["recovery_orphans", "held/20261220/interrupted"])
def test_a_source_set_aside_before_goes_back_and_until_then_is_never_deleted(ingestion, where):
    from row_bot import document_copies

    service, _notes = ingestion
    document, source, content = _listed_but_unfinished(service, "failed")
    _clear_finished(service, True)
    aside = service.root / where / f"staging-{document}-20261220T101500123456"
    aside.parent.mkdir(parents=True, exist_ok=True)
    os.rename(source.parent, aside)
    assert document_copies.found() == []
    assert document_copies.delete_held() == [] and document_copies.delete_held(older_than_days=30) == []
    assert (aside / source.name).read_bytes() == content

    service.recover_unfinished()
    assert source.read_bytes() == content and not aside.exists()


def test_only_the_documents_own_bytes_go_back_and_other_files_stay_where_they_are(ingestion):
    from row_bot import document_copies

    service, _notes = ingestion
    document, source, content = _listed_but_unfinished(service, "failed")
    _clear_finished(service, True)
    aside = service.root / "recovery_orphans" / f"staging-{document}-20261220T101500123456"
    aside.parent.mkdir(parents=True, exist_ok=True)
    os.rename(source.parent, aside)
    changed = content[:-1] + b"!"  # Same size, other bytes.
    (aside / source.name).write_bytes(changed)
    service.recover_unfinished()
    assert not source.exists() and (aside / source.name).read_bytes() == changed
    assert document_copies.found() == [], "it may be all that is left of the document"

    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(content)  # Its own source is back, so the other is a leftover again.
    service.recover_unfinished()
    assert source.read_bytes() == content
    assert [copy.kind for copy in document_copies.found()] == [document_copies.INTERRUPTED]


def test_a_finished_documents_processing_copy_stays_while_its_saved_source_is_missing(ingestion):
    from row_bot import document_copies

    service, _notes = ingestion
    document = _job(service, "completed", record=True)
    _folder(service.root / "work" / document)
    saved = service.completed_root / document / "notes.txt"
    os.rename(saved, saved.with_name("elsewhere"))
    assert document_copies.found() == []
    os.rename(saved.with_name("elsewhere"), saved)
    assert [copy.kind for copy in document_copies.found()] == [document_copies.FINISHED]


def test_nothing_held_is_deleted_while_the_library_cannot_be_read(ingestion):
    from row_bot import document_copies

    service, _notes = ingestion
    _folder(service.root / "work" / uuid.uuid4().hex)
    assert len(document_copies.set_aside(now=NOW)) == 1
    database = service.root / "jobs.db"
    os.rename(database, database.with_name("real.db"))
    database.write_bytes(b"not a database, for as long as this lasts")
    assert document_copies.delete_held(now=NOW + 40 * DAY) == []
    database.unlink()
    os.rename(database.with_name("real.db"), database)
    assert len(document_copies.delete_held(now=NOW + 40 * DAY)) == 1
