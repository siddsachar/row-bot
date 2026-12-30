"""A document's page (5.6 C2): the read-only ``read_document_detail`` behind Knowledge › Documents › a document."""

from __future__ import annotations

import json
import sqlite3

import pytest

from row_bot import knowledge_views as views
from tests.fixtures.knowledge_graph import fresh_knowledge_graph

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

READER = {"model_ref": "model:ollama:qwen3.8:27b", "provider_id": "ollama", "execution_location": "local"}


@pytest.fixture
def library(tmp_path, monkeypatch, reload_for_data_dir):
    """A completed document with its sections, summary and facts; one only made searchable; one unrelated memory."""
    from row_bot.document_jobs import DocumentJobService

    kg = fresh_knowledge_graph(tmp_path, monkeypatch, reload_for_data_dir)
    service = DocumentJobService(tmp_path / "row-bot-data")
    batch = service.create_batch()
    read, searchable = (service.create_staging_job(batch, i, f"/private/folder/{name}")
                        for i, name in enumerate(("field-guide.txt", "manual.txt")))
    with sqlite3.connect(service.db_path) as conn:
        conn.execute("UPDATE document_jobs SET status='completed',stage='finalize',completed_at='2026-12-20T09:00:00+00:00'"
                     " WHERE id=?", (read.id,))
        conn.execute("UPDATE document_jobs SET status='searchable',stage='extract' WHERE id=?", (searchable.id,))
    for index, text in enumerate(("Birds of the coast.", "Birds of the hills.", "Where to watch them.")):
        service.store_map_summary(read.id, index, text)
    source = "document:" + read.id
    context = {"kind": "document", "document_id": read.id, "read_with": READER}
    rows = [
        ("hub", "media", "field-guide", "A guide to the birds of the coast and the hills.", "", "",
         json.dumps({"source_context": context}), source, "2026-12-20T09:00:00", "2026-12-20T09:00:00"),
        ("fact-heron", "fact", "Grey heron", "Grey herons nest on the coast in spring.", "", "",
         "{}", source, "2026-12-20T09:01:00", "2026-12-20T09:01:00"),
        ("fact-kite", "fact", "Red kite", "Red kites hunt over the hills.", "", "",
         "{}", source, "2026-12-20T09:02:00", "2026-12-20T09:02:00"),
        ("elsewhere", "fact", "Lunch", "The person likes soup.", "", "", "{}", "chat", "x", "x"),
    ]
    with sqlite3.connect(kg.DB_PATH) as conn:
        conn.executemany("INSERT INTO entities VALUES(?,?,?,?,?,?,?,?,?,?)", rows)
    return service, read, searchable


def test_a_read_document_shows_its_file_reader_summary_sections_and_facts(library):
    _service, read, _ = library
    detail = views.read_document_detail(read.id)
    assert detail.availability == "available"
    assert detail.document.id == read.id and detail.document.name.endswith("field-guide.txt")
    assert detail.document.status == "completed"
    assert detail.extension == ".txt" and detail.size_bytes is not None
    assert detail.completed_at == "2026-12-20T09:00:00+00:00"
    assert detail.read_with == views.DocumentReader(**READER)
    assert (detail.summary_id, detail.summary) == ("hub", "A guide to the birds of the coast and the hills.")
    assert [(section.index, section.summary) for section in detail.sections.items] == [
        (0, "Birds of the coast."), (1, "Birds of the hills."), (2, "Where to watch them.")]
    # Its facts, newest first: never its hub, never another source's memory.
    assert [fact.id for fact in detail.facts.items] == ["fact-kite", "fact-heron"]
    assert detail.facts.total == 2


def test_a_document_only_made_searchable_shows_what_it_has(library):
    _service, _, searchable = library
    detail = views.read_document_detail(searchable.id)
    assert detail.document.status == "searchable"
    assert (detail.summary, detail.read_with) == ("", None)
    assert detail.sections.total == 0 and detail.sections.items == ()
    assert detail.facts.total == 0


def test_a_removed_document_reads_as_removed(library):
    service, read, _ = library
    job = service.get_job(read.id)
    record = {"original_name": job.original_name, "staged_path": job.staged_path,
              "content_sha256": job.content_sha256, "size_bytes": job.size_bytes}
    service.begin_removal(job.id, {"record": record}, {"removal_id": "a" * 32, "document_id": job.id,
                                                       "status": "complete"}, removal_id="a" * 32)
    assert views.read_document_detail(read.id).document.record_state == "removed"


@pytest.mark.parametrize("target", ["one", "*"])
def test_sections_are_never_shown_once_removal_was_asked_however_far_it_got(library, target):
    service, read, _ = library
    snapshot = {"documents": [read.id]} if target == "*" else {}
    service.begin_removal("*" if target == "*" else read.id, snapshot, {"status": "partial"}, removal_id="b" * 32)
    sections = views.read_document_detail(read.id).sections
    assert (sections.items, sections.total) == ((), 0)


def finish(service, job):
    """As a finished document really is: its record in the library, its upload done."""
    with sqlite3.connect(service.db_path) as conn:
        conn.execute("INSERT INTO document_records (document_id,original_name,stored_name,staged_path,content_sha256,"
                     "size_bytes,searchable_at,completed_at) VALUES(?,?,?,?,?,?,?,?)",
                     (job.id, job.original_name, job.stored_name, job.staged_path, "a" * 64, 2048,
                      "2026-12-20T08:00:00+00:00", "2026-12-20T09:00:00+00:00"))


def test_after_clear_finished_the_page_keeps_the_file_its_summary_and_its_facts(library):
    service, read, _ = library
    finish(service, read)
    with sqlite3.connect(service.db_path) as conn:
        conn.execute("DROP TABLE document_sections")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("DELETE FROM document_batches WHERE id=?", (read.batch_id,))
    detail = views.read_document_detail(read.id)
    assert detail.document.record_state == "record_only"
    assert (detail.extension, detail.size_bytes, detail.completed_at) == (".txt", 2048, "2026-12-20T09:00:00+00:00")
    assert detail.summary_id == "hub" and detail.facts.total == 2
    # Cleared by a version before 5.6: its sections went with the upload, and the page says so.
    assert detail.sections.items == ()


def test_a_document_never_shows_the_facts_of_another_with_its_name(library, tmp_path):
    """Before 4.6.0 a document's memories were named by its file: they are only that old document's."""
    import hashlib

    from row_bot import knowledge_graph as kg

    service, _, _ = library
    name = "same.txt"
    batch = service.create_batch()
    waiting, recorded = (service.create_staging_job(batch, i, name) for i in range(2))
    with sqlite3.connect(kg.DB_PATH) as conn:
        conn.executemany("INSERT INTO entities VALUES(?,?,?,?,?,?,?,?,?,?)", [
            ("old-hub", "media", name, "What the old one says.", "", "", "{}", "document:" + name, "x", "x"),
            ("old-fact", "fact", "Old", "From the old one.", "", "", "{}", "document:" + name, "x", "x"),
            ("own-fact", "fact", "Own", "From the recorded one.", "", "", "{}", "document:" + recorded.id, "x", "x"),
        ])
    (tmp_path / "row-bot-data" / "processed_files.json").write_text(json.dumps([name]), encoding="utf-8")
    old = "legacy:" + hashlib.sha256(name.encode()).hexdigest()
    detail = views.read_document_detail(old)
    assert (detail.summary_id, [fact.id for fact in detail.facts.items]) == ("old-hub", ["old-fact"])
    # Only uploaded, with no record yet.
    detail = views.read_document_detail(waiting.id)
    assert detail.document.record_state == "job_only"
    assert (detail.summary_id, detail.facts.items) == ("", ())
    # Recorded, its upload cleared.
    finish(service, recorded)
    with sqlite3.connect(service.db_path) as conn:
        conn.execute("DELETE FROM document_jobs WHERE id=?", (recorded.id,))
    detail = views.read_document_detail(recorded.id)
    assert detail.document.record_state == "record_only"
    assert (detail.summary_id, [fact.id for fact in detail.facts.items]) == ("", ["own-fact"])


def test_an_unknown_document_is_not_found_and_a_malformed_id_is_refused(library):
    detail = views.read_document_detail("not-in-the-library")
    assert detail.availability == "available" and detail.document is None
    assert detail.sections.items == () and detail.facts.items == ()
    with pytest.raises(views.KnowledgeViewError) as refused:
        views.read_document_detail("../jobs.db")
    assert refused.value.code == "invalid_knowledge_query"


def test_sections_are_paged_and_each_is_bounded(library):
    service, read, _ = library
    with sqlite3.connect(service.db_path) as conn:
        conn.execute("DELETE FROM document_map_summaries WHERE job_id=?", (read.id,))
    for index in range(120):
        service.store_map_summary(read.id, index, ("long " * 1000) if index == 7 else f"Section {index}.")
    first = views.read_document_detail(read.id)
    assert len(first.sections.items) == 50 and first.sections.total == 120
    assert first.sections.items[7].truncated and len(first.sections.items[7].summary) == 2000
    second = views.read_document_detail(read.id, sections_cursor=first.sections.next_cursor)
    third = views.read_document_detail(read.id, sections_cursor=second.sections.next_cursor)
    indexes = [section.index for page in (first, second, third) for section in page.sections.items]
    assert indexes == list(range(120)) and third.sections.next_cursor is None
    # One document's cursor never pages another's.
    _service, _, searchable = library
    with pytest.raises(views.KnowledgeViewError) as refused:
        views.read_document_detail(searchable.id, sections_cursor=first.sections.next_cursor)
    assert refused.value.code == "cursor_expired"


def test_the_page_is_read_without_writing_anything(library):
    service, read, _ = library
    before = service.db_path.read_bytes()
    views.read_document_detail(read.id)
    assert service.db_path.read_bytes() == before
