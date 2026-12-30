"""Removal recovery uses only isolated SQLite/filesystem data and fake projections."""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import pickle
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy
import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def stack(tmp_path, monkeypatch, reload_for_data_dir):
    data = tmp_path / "data"
    (jobs,) = reload_for_data_dir(data, "row_bot.document_jobs")
    (index,) = reload_for_data_dir(data, "row_bot.document_index")
    (docs,) = reload_for_data_dir(data, "row_bot.documents")
    (kg,) = reload_for_data_dir(data, "row_bot.knowledge_graph")
    (wiki,) = reload_for_data_dir(data, "row_bot.wiki_vault")
    kg._skip_reindex = True
    monkeypatch.setattr(kg, "semantic_search", lambda *_args, **_kwargs: [])
    wiki.set_vault_path(str(tmp_path / "vault"))
    wiki.set_enabled(True)
    service = jobs.DocumentJobService(data)
    return {"jobs": jobs, "index": index, "docs": docs, "kg": kg, "wiki": wiki, "service": service}


def document(stack, name="notes.txt", *, active=False):
    service, index, docs, kg, wiki = (stack[key] for key in ("service", "index", "docs", "kg", "wiki"))
    batch = service.create_batch()
    job = service.create_staging_job(batch, 0, name)
    content = f"Synthetic document {name} {job.id}".encode()
    path = Path(job.staged_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    service.complete_staging(job.id, hashlib.sha256(content).hexdigest(), len(content), path)
    service.finish_batch_staging(batch)
    service.transition_job(job.id, "indexing")
    service.mark_searchable(job.id)
    if active:
        service.transition_job(job.id, "extracting")
    else:
        service.mark_completed(job.id)
    index.initialize_index(docs.DOCUMENT_INDEX_DIR)
    manifest = index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)
    manifest["documents"].append({"document_id": job.id, "generation": "generation-original"})
    index._atomic_write_json(docs.DOCUMENT_INDEX_DIR / index.CORPUS_MANIFEST_NAME, manifest)
    live = docs.DOCUMENT_INDEX_DIR / "documents" / job.id / "generation-original"
    live.mkdir(parents=True)
    (live / "synthetic-vector-data").write_bytes(b"retained vector bytes")
    raw = wiki.get_vault_path() / "raw" / job.stored_name
    raw.write_bytes(content)
    entity = kg.save_entity("fact", f"Derived {job.id}", "Derived synthetic document knowledge.", source=f"document:{job.id}")
    article = wiki.export_entity(entity)
    return {"job": service.get_job(job.id), "raw": raw, "content": content, "entity": entity, "article": article, "live": live.parent}


def test_complete_removal_deletes_its_index_and_keeps_the_document_copies(stack):
    doc = document(stack)
    docs, service, kg = (stack[key] for key in ("docs", "service", "kg"))
    result = docs.remove_document_details(doc["job"].id)
    assert result["status"] == "complete" and result["removed"], result["failures"]
    assert result["derived_entities_removed"] == 1
    assert not doc["live"].exists() and not doc["raw"].exists() and not doc["article"].exists()
    assert not service.list_document_records()
    assert kg.get_entity(doc["entity"]["id"]) is None
    copies = result["retained_copies"]
    assert {row["kind"] for row in copies} >= {"document_source", "raw_copy"}
    assert "document_index" not in {row["kind"] for row in copies}, "S3: the removed document's index is deleted"
    assert not (docs.DOCUMENT_INDEX_DIR / "retired" / f"{doc['job'].id}-{result['removal_id']}").exists()
    assert all(Path(row["path"]).exists() for row in copies)
    assert any(Path(row["path"]).read_bytes() == doc["content"] for row in copies if row["kind"] == "document_source")
    assert docs.remove_document_details(doc["job"].id) == result
    assert docs.remove_document_details(doc["job"].id, removal_id=result["removal_id"]) == result


def test_removing_the_document_the_persons_record_began_with_keeps_what_others_added(stack):
    """5.5.2 left the first document's name on it whatever was added later."""
    doc = document(stack)
    docs, kg = stack["docs"], stack["kg"]
    user = kg.save_entity("person", "User", "Named in a document.", source=f"document:{doc['job'].id}")["id"]
    kg.update_entity(user, "Named in a document. Is allergic to penicillin.")

    result = docs.remove_document_details(doc["job"].id)

    assert result["status"] == "complete" and result["derived_entities_removed"] == 1, result["failures"]
    assert result["kept_memory_ids"] == [user]
    assert "penicillin" in kg.get_entity(user)["description"]
    assert kg.get_entity(doc["entity"]["id"]) is None


@pytest.mark.parametrize("everything", [False, True])
def test_removing_a_document_says_which_of_its_memories_stay_and_they_are_nobodys_after(stack, everything):
    """Removing is for good, so what the person or a chat added isn't deleted with the document (U122)."""
    doc = document(stack)
    docs, kg, wiki = (stack[key] for key in ("docs", "kg", "wiki"))
    own = kg.save_entity("fact", "Notice period", "Three months.", source=f"document:{doc['job'].id}")["id"]
    article = wiki.export_entity(kg.update_entity(own, "Three months. We agreed on two by phone."))
    entry = kg.save_entity("media", "notes.txt", "Notes on a contract.", source=f"document:{doc['job'].id}",
                           properties={"source_context": {"kind": "document"}})["id"]
    kg.update_entity(entry, "Notes on our contract.")  # A summary corrected by hand goes with its document.

    result = docs.clear_documents_details() if everything else docs.remove_document_details(doc["job"].id)

    assert result["status"] == "complete", result["failures"]
    assert result["derived_entities_removed"] == 1 and result["kept_memory_ids"] == [own]
    kept = kg.get_entity(own)
    assert kept["description"] == "Three months. We agreed on two by phone." and kept["source"] == "live"
    assert "two by phone" in article.read_text(encoding="utf-8")
    assert kg.get_entity(entry) is None
    # Nothing of the document is left to remove.
    again = docs.clear_documents_details()
    assert again["derived_entities_removed"] == 0 and again["kept_memory_ids"] == []
    assert kg.get_entity(own) is not None


@pytest.mark.parametrize("after_the_delete", [False, True])
def test_a_removal_cut_short_ends_the_same_when_it_is_tried_again(stack, monkeypatch, after_the_delete):
    """Cut short right before or right after its memories were deleted, while what stays was no longer the document's."""
    doc = document(stack)
    docs, kg = stack["docs"], stack["kg"]
    source = f"document:{doc['job'].id}"
    own = kg.save_entity("fact", "Notice period", "Three months.", source=source)["id"]
    kg.update_entity(own, "Three months. We agreed on two by phone.")
    real = kg.delete_entities_by_source

    def cut_short(*args, **kwargs):
        if after_the_delete:
            real(*args, **kwargs)
        raise OSError("the computer went to sleep")

    with monkeypatch.context() as patched:
        patched.setattr(kg, "delete_entities_by_source", cut_short)
        assert docs.remove_document_details(doc["job"].id)["status"] == "partial"
    # The person goes on with it meanwhile: it stays all the same.
    kg.update_entity(own, "Three months. We agreed on two by phone, in May.")

    result = docs.remove_document_details(doc["job"].id)

    assert result["status"] == "complete", result["failures"]
    assert result["derived_entities_removed"] == 1 and result["kept_memory_ids"] == [own]
    assert kg.get_entity(doc["entity"]["id"]) is None
    assert kg.get_entity(own)["source"] == "live"


@pytest.mark.parametrize("everything", [False, True])
@pytest.mark.parametrize("first", [0, 1])
def test_a_memory_two_documents_taught_goes_with_the_last_of_them(stack, everything, first):
    docs, kg = stack["docs"], stack["kg"]
    both = [document(stack, name)["job"].id for name in ("cv.txt", "letter.txt")]
    shared = kg.save_entity("person", "Mira", "Mira is a nurse.", source=f"document:{both[0]}")["id"]
    kg.update_entity(shared, "Mira is a nurse. She plays the violin.", origin=f"document:{both[1]}")
    if everything:
        result = docs.clear_documents_details()
        assert result["derived_entities_removed"] == 3 and result["kept_memory_ids"] == []
    else:
        result = docs.remove_document_details(both[first])
        assert result["kept_memory_ids"] == [shared]
        assert kg.get_entity(shared)["source"] == f"document:{both[1 - first]}"  # Never of one that is gone.
        result = docs.remove_document_details(both[1 - first])
        assert result["derived_entities_removed"] == 2 and result["kept_memory_ids"] == []
    assert kg.get_entity(shared) is None


def test_what_stayed_isnt_taken_by_the_same_document_added_and_removed_again(stack):
    docs, kg = stack["docs"], stack["kg"]
    first = document(stack)["job"].id
    own = kg.save_entity("fact", "Notice period", "Three months.", source=f"document:{first}")["id"]
    kg.update_entity(own, "Three months. We agreed on two by phone.")
    docs.remove_document_details(first)
    again = document(stack)["job"].id
    result = docs.remove_document_details(again)
    assert result["derived_entities_removed"] == 1 and result["kept_memory_ids"] == []
    assert kg.get_entity(own) is not None


def test_removal_deletes_what_chats_keep_of_the_document(stack, tmp_path, reload_for_data_dir):
    """A chat keeps the notes of a full read that was stopped, and the yes to one (document_reading.py)."""
    (threads,) = reload_for_data_dir(tmp_path / "data", "row_bot.threads")
    (reading,) = reload_for_data_dir(tmp_path / "data", "row_bot.document_reading")
    doc, other = document(stack), document(stack, "other.txt")
    chat = threads.create_thread("Ask", seed_default_skills=False)
    for each in (doc, other):
        reading._save(chat, each["job"].id, "key", 0, "Rent is due in March.")

    result = stack["docs"].remove_document_details(doc["job"].id)

    assert result["status"] == "complete", result["failures"]
    with sqlite3.connect(threads.DB_PATH) as conn:
        kept = conn.execute("SELECT document_id FROM chat_document_reads").fetchall()
    conn.close()
    assert kept == [(other["job"].id,)]


def test_a_removed_document_is_no_longer_being_added(stack):
    """S5 (5.5.1 real-user test): after Removal complete, Being added still listed the document as Completed."""
    from row_bot.application.document_job_commands import read_document_queue

    doc, other = document(stack), document(stack, "other.txt")
    queue = lambda: [item.id for item in read_document_queue(validate=lambda: None).items]  # noqa: E731
    assert queue() == [doc["job"].batch_id, other["job"].batch_id]

    assert stack["docs"].remove_document_details(doc["job"].id)["removed"]

    assert queue() == [other["job"].batch_id]
    # Its rows stay for the removal's history, as the saved documents list shows it (removed).
    assert stack["service"].get_job(doc["job"].id).status == "completed"


def test_complete_removal_deletes_the_copy_processing_took(stack):
    """R11: processing leaves a full copy of the source in work/<id>; removing the document deletes it, and only the
    retained source copy stays."""
    doc = document(stack)
    docs, service = stack["docs"], stack["service"]
    job = doc["job"]
    taken = service.work_root / job.id / f"source-{job.content_sha256}{job.extension}"
    taken.parent.mkdir(parents=True, exist_ok=True)
    taken.write_bytes(doc["content"])  # as source_snapshot leaves it after parsing

    result = docs.remove_document_details(job.id)

    assert result["status"] == "complete" and not taken.parent.exists(), result["failures"]
    sources = [Path(row["path"]) for row in result["retained_copies"] if row["kind"] == "document_source"]
    assert [path.read_bytes() for path in sources] == [doc["content"]], "the one recoverable copy stays"


def test_concurrent_duplicate_requests_share_one_operation(stack):
    doc = document(stack)
    start = threading.Barrier(2)
    def remove():
        start.wait(timeout=10)
        return stack["docs"].remove_document_details(doc["job"].id)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(remove), pool.submit(remove)
        left, right = first.result(timeout=10), second.result(timeout=10)
    assert left == right and left["status"] == "complete"
    connection = stack["service"]._connect()
    try:
        assert connection.execute("SELECT COUNT(*) FROM document_removals").fetchone()[0] == 1
    finally:
        connection.close()


def test_shard_rename_failure_after_manifest_commit_retries(stack, monkeypatch):
    doc = document(stack)
    index, docs = stack["index"], stack["docs"]
    original_rename = os.rename
    def fail_once(source, destination, *args, **kwargs):
        if Path(source) == doc["live"]:
            raise OSError("synthetic retirement rename failure")
        return original_rename(source, destination, *args, **kwargs)
    monkeypatch.setattr(index.os, "rename", fail_once)
    failed = docs.remove_document_details(doc["job"].id)
    assert failed["status"] == "partial" and failed["failures"][0]["stage"] == "index"
    assert index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)["documents"] == []
    assert doc["live"].exists() and stack["service"].list_document_records()
    monkeypatch.setattr(index.os, "rename", original_rename)
    result = docs.remove_document_details(doc["job"].id, removal_id=failed["removal_id"])
    assert result["status"] == "complete" and not doc["live"].exists(), result["failures"]
    assert all(Path(item["path"]).exists() for item in result["retained_copies"])


def test_retry_replaces_moved_live_source_reference_with_verified_retired_copy(stack, monkeypatch):
    doc = document(stack)
    original = stack["index"].remove_document_shard
    monkeypatch.setattr(stack["index"], "remove_document_shard", lambda *a, **k: (_ for _ in ()).throw(OSError("synthetic early interruption")))
    failed = stack["docs"].remove_document_details(doc["job"].id)
    assert failed["status"] == "partial"
    live_reference = {"kind":"document_source", "path":doc["job"].staged_path}
    assert live_reference in failed["retained_copies"]
    monkeypatch.setattr(stack["index"], "remove_document_shard", original)
    result = stack["docs"].remove_document_details(doc["job"].id, removal_id=failed["removal_id"])
    assert result["status"] == "complete", result["failures"]
    assert live_reference not in result["retained_copies"]
    assert all(Path(item["path"]).exists() for item in result["retained_copies"])
    assert any(Path(item["path"]).read_bytes() == doc["content"] for item in result["retained_copies"] if item["kind"] == "document_source")
    assert stack["docs"].remove_document_details(doc["job"].id, removal_id=failed["removal_id"]) == result


def test_fresh_process_resumes_post_manifest_retirement_failure(stack, monkeypatch):
    doc = document(stack)
    original_rename = os.rename
    def fail_index(source, destination, *args, **kwargs):
        if Path(source) == doc["live"]:
            raise OSError("synthetic process interruption boundary")
        return original_rename(source, destination, *args, **kwargs)
    monkeypatch.setattr(os, "rename", fail_index)
    failed = stack["docs"].remove_document_details(doc["job"].id)
    assert failed["status"] == "partial"
    script = """
import json, sys
from row_bot import documents, knowledge_graph as kg
kg._skip_reindex = True
kg.semantic_search = lambda *args, **kwargs: []
result = documents.remove_document_details(sys.argv[1], removal_id=sys.argv[2])
print(json.dumps(result))
"""
    environment = dict(os.environ, ROW_BOT_DATA_DIR=str(stack["service"].data_dir))
    completed = subprocess.run(
        [sys.executable, "-c", script, doc["job"].id, failed["removal_id"]],
        env=environment, capture_output=True, text=True, timeout=30, check=True,
    )
    result = json.loads(completed.stdout)
    assert result["status"] == "complete" and result["derived_entities_removed"] == 1, result["failures"]
    assert not doc["live"].exists() and not doc["raw"].exists()


def test_projection_failure_after_entity_commit_retries_cleanup(stack, monkeypatch):
    doc = document(stack)
    kg, docs = stack["kg"], stack["docs"]
    original_rebuild = kg.rebuild_fts_index
    monkeypatch.setattr(kg, "rebuild_fts_index", lambda: (_ for _ in ()).throw(OSError("synthetic FTS failure")))
    failed = docs.remove_document_details(doc["job"].id)
    assert failed["status"] == "partial"
    assert failed["failures"][0]["stage"] == "derived_knowledge"
    assert kg.get_entity(doc["entity"]["id"]) is None
    assert doc["article"].exists()
    monkeypatch.setattr(kg, "rebuild_fts_index", original_rebuild)
    result = docs.remove_document_details(doc["job"].id, removal_id=failed["removal_id"])
    assert result["status"] == "complete" and result["derived_entities_removed"] == 1, result["failures"]
    assert not doc["article"].exists()


def test_source_rename_then_receipt_failure_resumes_from_retained_location(stack, monkeypatch):
    doc = document(stack)
    docs, jobs = stack["docs"], stack["jobs"]
    original_save = jobs.DocumentJobService.save_removal_result
    def fail_save(self, removal_id, result):
        if result["stages"].get("source") == "complete":
            raise OSError("synthetic result commit failure")
        return original_save(self, removal_id, result)
    monkeypatch.setattr(jobs.DocumentJobService, "save_removal_result", fail_save)
    failed = docs.remove_document_details(doc["job"].id)
    assert failed["status"] == "partial"
    assert not Path(doc["job"].staged_path).exists()
    monkeypatch.setattr(jobs.DocumentJobService, "save_removal_result", original_save)
    result = docs.remove_document_details(doc["job"].id, removal_id=failed["removal_id"])
    assert result["status"] == "complete", result["failures"]
    assert any(Path(row["path"]).read_bytes() == doc["content"] for row in result["retained_copies"] if row["kind"] == "document_source")


@pytest.mark.parametrize("copy_kind", ["source", "raw"])
def test_interrupted_no_replace_retirement_retains_and_recovers_bytes(stack, monkeypatch, copy_kind):
    doc = document(stack)
    docs = stack["docs"]
    original_link = os.link
    def fail_link(source, destination, *args, **kwargs):
        destination = Path(destination)
        is_raw = ".row-bot-retired" in destination.parts
        if is_raw == (copy_kind == "raw"):
            raise OSError("synthetic no-replace link interruption")
        return original_link(source, destination, *args, **kwargs)
    monkeypatch.setattr(os, "link", fail_link)
    failed = docs.remove_document_details(doc["job"].id)
    assert failed["status"] == "partial"
    owner = stack["wiki"].get_vault_path() / "raw" if copy_kind == "raw" else stack["service"].root
    assert any(path.read_bytes() == doc["content"] for path in owner.rglob("*.retiring"))
    monkeypatch.setattr(os, "link", original_link)
    result = docs.remove_document_details(doc["job"].id, removal_id=failed["removal_id"])
    assert result["status"] == "complete", result["failures"]


def test_private_retirement_collision_never_overwrites_existing_file(stack, monkeypatch):
    doc = document(stack)
    original_link = os.link
    created = []
    def race_link(source, destination, *args, **kwargs):
        destination = Path(destination)
        if "retired" in destination.parts and destination.name == doc["job"].stored_name:
            destination.write_bytes(b"unowned concurrent file")
            created.append(destination)
        return original_link(source, destination, *args, **kwargs)
    monkeypatch.setattr(os, "link", race_link)
    result = stack["docs"].remove_document_details(doc["job"].id)
    assert result["status"] == "partial"
    assert created[0].read_bytes() == b"unowned concurrent file"
    assert any(path.read_bytes() == doc["content"] for path in created[0].parent.glob("*.retiring"))


def test_active_worker_must_acknowledge_cancellation_before_removal(stack):
    doc = document(stack, active=True)
    docs, service = stack["docs"], stack["service"]
    pending = docs.remove_document_details(doc["job"].id)
    assert pending["status"] == "pending"
    assert pending["failures"][0]["code"] == "cancellation_pending"
    assert doc["live"].exists() and doc["raw"].exists()
    assert service.should_cancel(doc["job"].id)
    service.transition_job(doc["job"].id, "cancelled")
    result = docs.remove_document_details(doc["job"].id, removal_id=pending["removal_id"])
    assert result["status"] == "complete", result["failures"]
    with pytest.raises(stack["jobs"].DocumentCancelled):
        service.transition_job(doc["job"].id, "searchable")


@pytest.mark.parametrize("copy_kind", ["source", "raw"])
def test_edited_copies_are_preserved_and_report_partial(stack, copy_kind):
    doc = document(stack)
    path = Path(doc["job"].staged_path) if copy_kind == "source" else doc["raw"]
    path.write_bytes(b"externally edited synthetic data")
    result = stack["docs"].remove_document_details(doc["job"].id)
    assert result["status"] == "partial"
    assert path.read_bytes() == b"externally edited synthetic data"
    assert stack["service"].list_document_records()


def test_edited_wiki_is_retained_while_authoritative_knowledge_is_removed(stack):
    doc = document(stack)
    doc["article"].write_text("external wiki edit", encoding="utf-8")
    result = stack["docs"].remove_document_details(doc["job"].id)
    assert result["status"] == "complete", result["failures"]
    assert doc["article"].read_text(encoding="utf-8") == "external wiki edit"
    assert any(row["kind"] == "wiki_external_and_recovery_copies" for row in result["retained_copies"])


def test_generation_change_after_pending_removal_preserves_new_generation(stack):
    doc = document(stack, active=True)
    docs, index, service = stack["docs"], stack["index"], stack["service"]
    pending = docs.remove_document_details(doc["job"].id)
    manifest = index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)
    manifest["documents"][0]["generation"] = "generation-new"
    index._atomic_write_json(docs.DOCUMENT_INDEX_DIR / index.CORPUS_MANIFEST_NAME, manifest)
    service.transition_job(doc["job"].id, "cancelled")
    result = docs.remove_document_details(doc["job"].id, removal_id=pending["removal_id"])
    assert result["status"] == "partial"
    assert index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)["documents"][0]["generation"] == "generation-new"
    assert doc["live"].exists()


def test_legacy_removal_tombstones_without_mutating_index(stack):
    docs, kg = stack["docs"], stack["kg"]
    docs.PROCESSED_FILES_PATH.write_text(json.dumps(["legacy.txt"]), encoding="utf-8")
    docs.VECTOR_STORE_DIR.mkdir()
    original = docs.VECTOR_STORE_DIR / "legacy-data"
    original.write_bytes(b"retained legacy bytes")
    entity = kg.save_entity("fact", "Legacy", "Synthetic legacy knowledge content.", source="document:legacy.txt")
    result = docs.remove_document_details("legacy.txt")
    assert result["status"] == "complete" and result["removed"], result["failures"]
    assert original.read_bytes() == b"retained legacy bytes"
    assert kg.get_entity(entity["id"]) is None
    assert docs._strict_names(docs.DOCUMENT_INDEX_DIR / "legacy_tombstones.json") == {"legacy.txt"}
    assert "legacy.txt" not in docs.load_processed_files()


@pytest.fixture
def search(stack, monkeypatch):
    """Which documents a search finds, by name, on a fake search model."""
    from langchain_core.embeddings import Embeddings

    size = stack["index"].active_embedding_metadata()["dimension"]

    class FakeEmbeddings(Embeddings):
        def embed_documents(self, texts):
            return [self.embed_query(text) for text in texts]

        def embed_query(self, text):
            return [1.0] * size

    docs, index = stack["docs"], stack["index"]
    monkeypatch.setattr(docs, "get_embedding_model", lambda config=None: FakeEmbeddings())

    def names():
        store = index.DocumentVectorStoreFacade(index_root=docs.DOCUMENT_INDEX_DIR, legacy_root=docs.VECTOR_STORE_DIR,
                                                embedding_factory=FakeEmbeddings)
        found = store.similarity_search("Synthetic document", k=20)
        return sorted({str(row.metadata["stored_name"]) for row in found})
    return names


def owned(stack):
    """The vault's own copies of documents still in the library's ``raw`` folder."""
    raw = stack["wiki"].get_vault_path() / "raw"
    return sorted(path.name for path in raw.iterdir() if path.is_file())


def test_nothing_removed_comes_back_when_search_is_rebuilt(stack, search):
    """5.6: Remove all kept every document's copy in the vault, and a rebuild put them all back in search."""
    first, second = document(stack, "first.txt"), document(stack, "second.txt")
    mine = stack["wiki"].get_vault_path() / "raw" / "my own notes.txt"
    mine.write_text("Synthetic document the person put there", encoding="utf-8")
    result = stack["docs"].clear_documents_details()
    assert result["status"] == "complete", result["failures"]
    retired = {Path(row["path"]).read_bytes() for row in result["retained_copies"] if row["kind"] == "raw_copy"}
    assert retired == {first["content"], second["content"]}, "each is kept aside, as removing one does"
    assert owned(stack) == ["my own notes.txt"]

    assert stack["docs"].rebuild_vector_store_from_vault() == 1
    assert search() == ["my own notes.txt"]


def test_a_rebuild_leaves_out_what_remove_all_left_in_the_vault_before(stack, search):
    """Someone who used Remove all before 5.6 still has the copies: the removal's records name them."""
    first, second, kept = (document(stack, name) for name in ("first.txt", "second.txt", "kept.txt"))
    docs = stack["docs"]
    for gone in (first, second):
        assert docs.remove_document_details(gone["job"].id)["removed"]
        gone["raw"].write_bytes(gone["content"])  # as the old Remove all left it
    assert docs.rebuild_vector_store_from_vault() == 1
    assert search() == [kept["job"].stored_name]
    assert first["raw"].read_bytes() == first["content"], "left out, never deleted"


def test_removing_a_document_after_a_rebuild_takes_it_out_of_search(stack, search):
    leaving, staying = document(stack, "leaving.txt"), document(stack, "staying.txt")
    docs, index = stack["docs"], stack["index"]
    assert docs.rebuild_vector_store_from_vault() == 2
    listed = {row["document_id"] for row in index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)["documents"]}
    assert listed == {leaving["job"].id, staying["job"].id}, "a rebuild keeps each document's id"
    assert docs.remove_document_details(leaving["job"].id)["status"] == "complete"
    assert search() == [staying["job"].stored_name]


def test_removing_a_document_finds_the_entry_an_older_rebuild_made(stack, search):
    """Rebuilds before 5.6 gave each document a new id in the index, which its removal never looked for."""
    leaving, staying = document(stack, "leaving.txt"), document(stack, "staying.txt")
    docs, service = stack["docs"], stack["service"]
    with pytest.MonkeyPatch.context() as older:
        older.setattr(type(service), "list_document_records", lambda self: [])
        assert docs.rebuild_vector_store_from_vault() == 2
    assert search() == sorted([leaving["job"].stored_name, staying["job"].stored_name])

    result = docs.remove_document_details(leaving["job"].id)

    assert result["status"] == "complete" and search() == [staying["job"].stored_name], result["failures"]
    assert not list((docs.DOCUMENT_INDEX_DIR / "retired").iterdir()), "its text goes from the index folder too"


def test_a_document_removed_while_search_is_rebuilt_stays_out(stack, search, monkeypatch):
    leaving, staying = document(stack, "leaving.txt"), document(stack, "staying.txt")
    docs, index = stack["docs"], stack["index"]
    publish = index.publish_document
    calls = []
    def publish_then_remove(*args, **kwargs):
        value = publish(*args, **kwargs)
        calls.append(value)
        if len(calls) == 2:
            assert docs.remove_document_details(leaving["job"].id)["status"] == "complete"
        return value
    monkeypatch.setattr(index, "publish_document", publish_then_remove)
    assert docs.rebuild_vector_store_from_vault() == 1
    assert search() == [staying["job"].stored_name]


def test_remove_all_leaves_a_vault_copy_the_person_edited_and_still_finishes(stack, search):
    edited, plain = document(stack, "edited.txt"), document(stack, "plain.txt")
    edited["raw"].write_bytes(b"Synthetic document in the person's own words")
    result = stack["docs"].clear_documents_details()
    assert result["status"] == "complete" and not stack["service"].list_document_records(), result["failures"]
    assert edited["raw"].read_bytes() == b"Synthetic document in the person's own words"
    assert {"kind": "externally_edited_raw", "path": str(edited["raw"])} in result["retained_copies"]
    assert not plain["raw"].exists()
    # The document was removed, whichever version is there.
    assert stack["docs"].rebuild_vector_store_from_vault() == 0 and search() == []


def kept(stack, doc):
    """The source Row-Bot keeps of a finished document."""
    return stack["service"].completed_root / doc["job"].id / doc["job"].stored_name


def refusal(stack):
    """A rebuild that must refuse, with the index as it was before."""
    docs, index = stack["docs"], stack["index"]
    listed = index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)
    files = {path for path in docs.DOCUMENT_INDEX_DIR.rglob("*") if path.is_file()}
    beside = set(docs.DOCUMENT_INDEX_DIR.parent.glob("*.rebuild-*"))
    with pytest.raises(docs.DocumentRebuildRefused) as error:
        docs.rebuild_vector_store_from_vault()
    assert index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR) == listed
    assert {path for path in docs.DOCUMENT_INDEX_DIR.rglob("*") if path.is_file()} == files
    assert set(docs.DOCUMENT_INDEX_DIR.parent.glob("*.rebuild-*")) == beside, "nothing half built is left"
    return error.value


@pytest.mark.parametrize("vault", ["one copy missing", "no copies", "damaged", "off", "unplugged"])
def test_a_rebuild_reads_the_source_row_bot_keeps_when_the_vault_has_no_good_copy(stack, search, vault):
    docs, first, second = stack["docs"], document(stack, "first.txt"), document(stack, "second.txt")
    root = stack["wiki"].get_vault_path()
    if vault in {"one copy missing", "no copies"}:
        first["raw"].unlink()
    if vault == "no copies":
        second["raw"].unlink()
    if vault == "damaged":
        first["raw"].write_bytes(b"")
    if vault in {"off", "unplugged"}:
        stack["wiki"].set_enabled(vault == "unplugged")
        os.rename(root, root.with_name("elsewhere"))
    assert docs.rebuild_vector_store_from_vault() == 2
    assert search() == sorted(doc["job"].stored_name for doc in (first, second))
    # Each is still its document's own entry, so removing it finds it.
    listed = {entry["document_id"] for entry in stack["index"].read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)["documents"]}
    assert listed == {first["job"].id, second["job"].id}


@pytest.mark.parametrize("source", ["missing", "changed", "empty"])
def test_a_document_with_no_good_copy_is_named_and_the_index_stays(stack, search, source):
    docs, service = stack["docs"], stack["service"]
    lost, other = document(stack, "lost lease.txt"), document(stack, "other.txt")
    assert docs.rebuild_vector_store_from_vault() == 2
    damage(stack, lost["job"].id, "a segment is gone")
    before = search()
    lost["raw"].unlink()
    if source == "missing":
        kept(stack, lost).unlink()
    else:  # Bytes that aren't the document's are never read, whatever they say.
        kept(stack, lost).write_bytes(lost["content"][:-1] + b"!" if source == "changed" else b"")
    error = refusal(stack)
    assert error.detail == "Row-Bot has no readable copy of “lost lease.txt”, so search was left as it was."
    assert error.fix == ("Remove it in Knowledge › Documents, then rebuild. If you still have the file, add it again.")
    assert search() == before
    if source != "missing":
        return  # Bytes that differ are kept for review, and its removal says so.

    # The way forward the refusal gives: the removal completes, the rebuild runs, and the file can be added again.
    assert docs.remove_document_details(lost["job"].id)["status"] == "complete"
    assert docs.rebuild_vector_store_from_vault() == 1 and search() == [other["job"].stored_name]
    batch = service.create_batch()
    again = service.create_staging_job(batch, 0, "lost lease.txt")
    path = Path(again.staged_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(lost["content"])
    again = service.complete_staging(again.id, hashlib.sha256(lost["content"]).hexdigest(), len(lost["content"]), path)
    assert again.status == "queued"


def published(stack, document_id):
    """Where search keeps a document, and what its manifest there says."""
    docs, index = stack["docs"], stack["index"]
    (entry,) = [item for item in index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)["documents"]
                if item["document_id"] == document_id]
    directory = index._document_directory(docs.DOCUMENT_INDEX_DIR, entry)
    return directory, json.loads((directory / "manifest.json").read_text(encoding="utf-8"))


def damage(stack, document_id, how):
    directory, manifest = published(stack, document_id)
    segment = directory / manifest["segments"][0]["name"]
    if how == "a segment is gone":
        os.rename(segment, directory / "elsewhere")
    elif how == "its vectors differ":
        data = bytearray((segment / "index.faiss").read_bytes())
        data[-1] ^= 1
        (segment / "index.faiss").write_bytes(data)
    else:
        changed = {"it was never finished": {"complete": False}, "it says it had more": {"chunk_count": 9},
                   "a segment isn't listed": {"segment_count": 2}}[how]
        (directory / "manifest.json").write_text(json.dumps({**manifest, **changed}), encoding="utf-8")


def text_of(stack, document_id):
    directory, manifest = published(stack, document_id)
    return [(chunk.page_content, chunk.metadata["chunk_index"], chunk.metadata.get("page"))
            for item in manifest["segments"] for chunk in stack["index"]._load_safe_segment(directory / item["name"]).chunks]


def test_the_text_search_already_has_stands_in_when_no_copy_is_left(stack, search):
    docs = stack["docs"]
    lost, other = document(stack, "lost.txt"), document(stack, "other.txt")
    long = " ".join(f"Synthetic word {number}" for number in range(400))
    lost["raw"].write_text(long, encoding="utf-8")  # Several chunks.
    assert docs.rebuild_vector_store_from_vault() == 2
    text = text_of(stack, lost["job"].id)
    assert len(text) > 3
    lost["raw"].unlink()
    kept(stack, lost).unlink()
    for _ in range(2):  # A document rebuilt this way can be rebuilt again.
        assert docs.rebuild_vector_store_from_vault() == 2
        assert text_of(stack, lost["job"].id) == text and "lost" in " ".join(search())
    assert docs.remove_document_details(lost["job"].id)["status"] == "complete"
    assert docs.rebuild_vector_store_from_vault() == 1 and search() == [other["job"].stored_name]


@pytest.mark.parametrize("how", ["a segment is gone", "its vectors differ", "it was never finished",
                                 "it says it had more", "a segment isn't listed"])
def test_text_in_search_that_isnt_all_there_never_stands_in(stack, search, how):
    lost, _other = document(stack, "lost.txt"), document(stack, "other.txt")
    assert stack["docs"].rebuild_vector_store_from_vault() == 2
    lost["raw"].unlink()
    kept(stack, lost).unlink()
    damage(stack, lost["job"].id, how)
    assert "“lost.txt”" in refusal(stack).detail


def save_index_of_old_versions(stack, texts):
    """The single index before 4.6.0: vectors, and LangChain's docstore as a pickle, one name's chunks together."""
    from langchain_community.docstore.in_memory import InMemoryDocstore
    from langchain_core.documents import Document
    from row_bot.flat_vector_storage import write_flat_vectors

    docs = stack["docs"]
    chunks = [Document(page_content=" ", metadata={})] + [
        Document(page_content=text, metadata={"source": name, "page": page})
        for name, pages in texts.items() for page, text in enumerate(pages)]
    docs.VECTOR_STORE_DIR.mkdir(parents=True, exist_ok=True)
    vectors = docs.get_embedding_model().embed_documents([chunk.page_content for chunk in chunks])
    write_flat_vectors(docs.VECTOR_STORE_DIR / "index.faiss", numpy.asarray(vectors, dtype="float32"), "l2")
    ids = [f"id-{number}" for number in range(len(chunks))]
    (docs.VECTOR_STORE_DIR / "index.pkl").write_bytes(
        pickle.dumps((InMemoryDocstore(dict(zip(ids, chunks))), dict(enumerate(ids)))))


def test_documents_from_before_the_library_are_rebuilt_from_the_old_index_and_stay_listed(stack, search):
    docs, index = stack["docs"], stack["index"]
    current = document(stack, "current.txt")
    names = ["in vault.txt", "old manual.pdf"]
    docs.PROCESSED_FILES_PATH.write_text(json.dumps(names), encoding="utf-8")
    raw = stack["wiki"].get_vault_path() / "raw"
    (raw / "in vault.txt").write_text("Synthetic vault words", encoding="utf-8")
    save_index_of_old_versions(stack, {"old manual.pdf": ["Synthetic page one", "Synthetic page two"],
                                       "in vault.txt": ["Synthetic older words"], "removed.pdf": ["Synthetic gone"]})
    everything = sorted([current["job"].stored_name, *names])
    for _ in range(2):  # The second time, the index a rebuild made of it is all there is.
        assert docs.rebuild_vector_store_from_vault() == 3
        assert search() == everything
        assert docs._strict_names(docs.PROCESSED_FILES_PATH) == set(names), "still in the library"
        assert not docs.VECTOR_STORE_DIR.exists()
    (old,) = [entry for entry in index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)["documents"]
              if entry["original_name"] == "old manual.pdf"]
    assert text_of(stack, old["document_id"]) == [("Synthetic page one", 0, 0), ("Synthetic page two", 1, 1)]

    assert docs.remove_document_details("old manual.pdf")["status"] == "complete"
    assert "old manual.pdf" not in search()
    assert docs.rebuild_vector_store_from_vault() == 2 and "old manual.pdf" not in search()


def test_text_from_the_index_comes_across_whole_to_a_search_model_with_another_vector_size(stack, search, monkeypatch):
    """Most people rebuild right after they change the search model."""
    docs, index = stack["docs"], stack["index"]
    now = index.active_embedding_metadata()
    before = {**now, "model": "an earlier search model", "dimension": 8}
    pages = [f"Synthetic page {number} " + "word " * 250 for number in range(40)]
    lost = document(stack, "lost.txt")
    lost["raw"].write_text(" ".join(f"Synthetic word {number}" for number in range(400)), encoding="utf-8")

    class EarlierModel:
        def embed_documents(self, texts):
            return [[1.0] * 8 for _ in texts]

    with monkeypatch.context() as earlier:
        earlier.setattr(docs, "get_embedding_model", lambda config=None: EarlierModel())
        for module in (docs, index):
            earlier.setattr(module, "active_embedding_metadata", lambda config=None: before)
        assert docs.rebuild_vector_store_from_vault() == 1
        docs.PROCESSED_FILES_PATH.write_text('["old manual.pdf"]', encoding="utf-8")
        save_index_of_old_versions(stack, {"old manual.pdf": pages})
    text = text_of(stack, lost["job"].id)
    lost["raw"].unlink()
    kept(stack, lost).unlink()
    with pytest.raises(index.DocumentSearchUnavailable):
        search()  # Neither is found until the rebuild.

    assert docs.rebuild_vector_store_from_vault() == 2
    assert search() == [lost["job"].stored_name, "old manual.pdf"]
    assert len(text) > 3 and text_of(stack, lost["job"].id) == text
    (old,) = [entry["document_id"] for entry in index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)["documents"]
              if entry["original_name"] == "old manual.pdf"]
    assert text_of(stack, old) == [(page, number, number) for number, page in enumerate(pages)]
    for document_id in (lost["job"].id, old):
        assert published(stack, document_id)[1]["embedding"]["dimension"] == now["dimension"] != 8


@pytest.mark.parametrize("old_index", ["has none of it", "can't be read"])
def test_an_old_document_the_old_index_cant_give_back_stops_the_rebuild(stack, search, old_index):
    docs = stack["docs"]
    document(stack, "current.txt")
    docs.PROCESSED_FILES_PATH.write_text('["old manual.txt"]', encoding="utf-8")
    save_index_of_old_versions(stack, {"another.txt": ["Synthetic words"]})
    if old_index == "can't be read":
        (docs.VECTOR_STORE_DIR / "index.pkl").write_bytes(b"not an index")
    error = refusal(stack)
    assert "“old manual.txt”" in error.detail
    assert error.fix == "Put a copy of it in your wiki vault's raw folder, then rebuild."
    assert docs.VECTOR_STORE_DIR.exists()
    (stack["wiki"].get_vault_path() / "raw" / "old manual.txt").write_text("Synthetic words", encoding="utf-8")
    assert docs.rebuild_vector_store_from_vault() == 2 and "old manual.txt" in search()


OLD = {"manual.pdf": ["Synthetic manual words"], "manual (1).pdf": ["Synthetic other words"],
       "old manual.pdf": ["Synthetic third words"]}


def retained_raw(result):
    """The vault copies set aside that nothing but the person may delete: no hash shows they weren't edited."""
    assert not [row for row in result["retained_copies"] if row["kind"] == "raw_copy"]
    return [Path(row["path"]) for row in result["retained_copies"] if row["kind"] == "unverified_raw_copy"]


def old_library(stack):
    """What a version before 4.6.0 left: names, one index, and a copy of each in the vault."""
    docs, raw = stack["docs"], stack["wiki"].get_vault_path() / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    docs.PROCESSED_FILES_PATH.write_text(json.dumps(list(OLD)), encoding="utf-8")
    save_index_of_old_versions(stack, OLD)
    for name in OLD:
        (raw / name.replace(".pdf", ".txt")).write_text("Synthetic notes of the person's own", encoding="utf-8")
        (raw / name).write_bytes(f"Synthetic bytes of {name}".encode())
    return raw


def test_removing_an_old_document_takes_only_that_one_and_it_stays_out(stack, search):
    docs, kg = stack["docs"], stack["kg"]
    raw = old_library(stack)
    entities = {name: kg.save_entity("fact", name, f"Synthetic knowledge from {name}.", source=f"document:{name}")
                for name in OLD}
    others = sorted(set(OLD) - {"manual.pdf"})
    result = docs.remove_document_details("manual.pdf")
    assert result["status"] == "complete" and result["removed"], result["failures"]
    (aside,) = [path for path in retained_raw(result) if path.name == "manual.pdf"]
    assert aside.read_bytes() == b"Synthetic bytes of manual.pdf"
    assert aside.relative_to(raw).parts[:2] == (".row-bot-retired", result["removal_id"])
    assert [name for name in OLD if (raw / name).exists()] == ["manual (1).pdf", "old manual.pdf"]
    assert (raw / "manual.txt").exists()
    assert [name for name in OLD if kg.get_entity(entities[name]["id"])] == ["manual (1).pdf", "old manual.pdf"]
    assert docs._strict_names(docs.PROCESSED_FILES_PATH) == set(others)

    # Their copies aren't real PDFs, so the rebuild reads the others from the old index.
    assert docs.rebuild_vector_store_from_vault() == 5
    assert [name for name in search() if name.endswith(".pdf")] == others
    # Now each has an entry a rebuild made: that goes too, and again only its own.
    assert docs.remove_document_details("old manual.pdf")["status"] == "complete"
    assert [name for name in search() if name.endswith(".pdf")] == ["manual (1).pdf"]
    assert docs.rebuild_vector_store_from_vault() == 4
    assert [name for name in search() if name.endswith(".pdf")] == ["manual (1).pdf"]


LEASES = ["C:\\letters\\lease.txt", "C:\\scans\\lease.txt"]


def two_leases(stack, raw):
    raw.mkdir(parents=True, exist_ok=True)
    raw.with_name("scan.txt").write_text("Synthetic scan the person put there", encoding="utf-8")
    stack["docs"].PROCESSED_FILES_PATH.write_text(json.dumps(LEASES), encoding="utf-8")
    save_index_of_old_versions(stack, {LEASES[0]: ["Synthetic letter"], LEASES[1]: ["Synthetic scan"]})
    (raw / "lease.txt").write_text("Synthetic letter in the vault", encoding="utf-8")


def rebuilt_texts(stack):
    stack["docs"].rebuild_vector_store_from_vault()
    entries = stack["index"].read_corpus_manifest(stack["docs"].DOCUMENT_INDEX_DIR)["documents"]
    return {entry["original_name"]: [text for text, *_ in text_of(stack, entry["document_id"])] for entry in entries}


@pytest.mark.parametrize("away", [False, True])
def test_a_removed_document_stays_out_while_its_shared_copy_stays(stack, search, away):
    """The other document is then the only one with that name, but the file still isn't known to be its own."""
    docs, raw = stack["docs"], stack["wiki"].get_vault_path() / "raw"
    two_leases(stack, raw)
    time.sleep(0.05)
    if away:  # The vault's drive wasn't there, so nothing could even be looked at.
        raw.rename(raw.with_name("unplugged"))
    result = docs.remove_document_details(LEASES[0])
    if away:
        raw.with_name("unplugged").rename(raw)
    assert result["status"] == "complete", result["failures"]
    assert [row["kind"] for row in result["retained_copies"] if "raw" in row["kind"]] == ([] if away else ["shared_raw_copy"])
    assert (raw / "lease.txt").exists()
    assert rebuilt_texts(stack) == {LEASES[1]: ["Synthetic scan"]}
    assert rebuilt_texts(stack) == {LEASES[1]: ["Synthetic scan"]}
    # Another file under that name is the person's choice, whatever its dates.
    (raw / "lease.txt").unlink()
    raw.with_name("scan.txt").rename(raw / "lease.txt")
    if away:  # Nothing was there to compare it with, so only a file newer than the removal is told apart.
        (raw / "lease.txt").touch()
    assert rebuilt_texts(stack) == {LEASES[1]: ["Synthetic scan the person put there"]}
    # With one document left to have it, removing that one takes the copy aside.
    (aside,) = [path for path in retained_raw(docs.remove_document_details(LEASES[1])) if path.name == "lease.txt"]
    assert aside.read_text(encoding="utf-8") == "Synthetic scan the person put there" and not (raw / "lease.txt").exists()


def test_a_file_moved_into_the_vault_for_a_listed_document_is_read(stack, search):
    """The refusal's own advice. A file moved within a drive keeps its old dates, so only the list can say."""
    docs, raw = stack["docs"], stack["wiki"].get_vault_path() / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    waiting = raw.with_name("lease.txt")
    waiting.write_text("Synthetic lease", encoding="utf-8")
    time.sleep(0.05)
    stack["service"].begin_removal("*", {"documents": ["lease.txt"], "legacy_revision": "x"}, {"status": "complete"},
                                   removal_id="b" * 32)
    docs.PROCESSED_FILES_PATH.write_text(json.dumps(["lease.txt"]), encoding="utf-8")
    with pytest.raises(docs.DocumentRebuildRefused):
        docs.rebuild_vector_store_from_vault()
    waiting.rename(raw / "lease.txt")
    assert rebuilt_texts(stack) == {"lease.txt": ["Synthetic lease"]}


@pytest.mark.parametrize("old_index", [False, True])
@pytest.mark.parametrize("everything", [False, True])
def test_the_persons_own_vault_file_with_a_newer_documents_name_is_never_touched(stack, search, everything, old_index):
    docs, raw = stack["docs"], stack["wiki"].get_vault_path() / "raw"
    item = document(stack, "notes.md")
    docs.PROCESSED_FILES_PATH.write_text(json.dumps(["notes.md"]), encoding="utf-8")  # Every document's name is.
    if old_index:
        save_index_of_old_versions(stack, {"manual.pdf": ["Synthetic manual words"]})
    (raw / "notes.md").write_text("Synthetic notes of the person's own", encoding="utf-8")
    time.sleep(0.05)
    result = docs.clear_documents_details() if everything else docs.remove_document_details(item["job"].id)
    assert result["status"] == "complete", result
    assert (raw / "notes.md").read_text(encoding="utf-8") == "Synthetic notes of the person's own"
    assert not [row for row in result["retained_copies"] if row["kind"] in {"unverified_raw_copy", "shared_raw_copy"}]
    if not (everything and old_index):  # There it could be an old document's of that name, so it stays out.
        assert rebuilt_texts(stack) == {"notes.md": ["Synthetic notes of the person's own"]}


@pytest.mark.parametrize("left_by_5x", [False, True])
def test_removing_a_newer_document_doesnt_leave_its_name_as_an_old_one(stack, search, left_by_5x):
    docs, raw = stack["docs"], stack["wiki"].get_vault_path() / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    save_index_of_old_versions(stack, {"manual.pdf": ["Synthetic manual words"], "twice.txt": ["Synthetic old one"]})
    newer = [document(stack, name)["job"].id for name in ("notes.md", "twice.txt")]
    docs.PROCESSED_FILES_PATH.write_text(json.dumps(["manual.pdf", "notes.md", "twice.txt"]), encoding="utf-8")
    for identifier in newer:
        assert docs.remove_document_details(identifier)["status"] == "complete"
    # An old document that the newer one of the same name hid is still in the library.
    assert docs._strict_names(docs.PROCESSED_FILES_PATH) == {"manual.pdf", "twice.txt"}
    if left_by_5x:
        docs.PROCESSED_FILES_PATH.write_text(json.dumps(["manual.pdf", "notes.md", "twice.txt"]), encoding="utf-8")
    kept = {"manual.pdf": ["Synthetic manual words"], "twice.txt": ["Synthetic old one"]}
    assert rebuilt_texts(stack) == kept
    assert docs._strict_names(docs.PROCESSED_FILES_PATH) == set(kept)


def test_removing_each_old_document_leaves_an_empty_library(stack, search):
    raw = old_library(stack)
    for name in OLD:
        (raw / name.replace(".pdf", ".txt")).unlink()
        assert stack["docs"].remove_document_details(name)["status"] == "complete"
    assert stack["docs"].rebuild_vector_store_from_vault() == 0 and search() == []


def test_two_old_documents_that_could_share_a_vault_copy_never_take_each_others(stack, search):
    docs, raw = stack["docs"], stack["wiki"].get_vault_path() / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    names = ["C:\\letters\\lease.txt", "C:\\scans\\lease.txt"]
    docs.PROCESSED_FILES_PATH.write_text(json.dumps(names), encoding="utf-8")
    save_index_of_old_versions(stack, {names[0]: ["Synthetic letter"], names[1]: ["Synthetic scan"]})
    (raw / "lease.txt").write_text("Synthetic one of the two", encoding="utf-8")
    assert docs.rebuild_vector_store_from_vault() == 2
    assert docs.remove_document_details(names[0])["status"] == "complete"
    assert (raw / "lease.txt").exists(), "it may be the other's"
    (left,) = stack["index"].read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)["documents"]
    assert left["original_name"] == names[1]
    assert text_of(stack, left["document_id"]) == [("Synthetic scan", 0, 0)]


def test_removing_everything_takes_old_documents_copies_too(stack, search):
    raw = old_library(stack)
    result = stack["docs"].clear_documents_details()
    assert result["status"] == "complete", result["failures"]
    assert owned(stack) == ["manual (1).txt", "manual.txt", "old manual.txt"], "the person's own files stay"
    assert {path.name: path.read_bytes() for path in retained_raw(result) if path.name in OLD} == {
        name: f"Synthetic bytes of {name}".encode() for name in OLD}
    assert stack["docs"].rebuild_vector_store_from_vault() == 3 and raw.exists()


def test_removing_everything_leaves_no_shared_copy_behind(stack, search):
    raw = stack["wiki"].get_vault_path() / "raw"
    two_leases(stack, raw)
    result = stack["docs"].clear_documents_details()
    assert result["status"] == "complete" and not (raw / "lease.txt").exists(), result["failures"]
    assert "shared_raw_copy" not in {row["kind"] for row in result["retained_copies"]}
    assert "lease.txt" in {path.name for path in retained_raw(result)}


def test_an_old_copy_a_removal_left_in_the_vault_stays_out_of_a_rebuild(stack, search):
    """Remove all left them in place before 5.6; so does a removal whose vault step hasn't finished."""
    docs, service = stack["docs"], stack["service"]
    raw = stack["wiki"].get_vault_path() / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    (raw / "manual.txt").write_text("Synthetic words", encoding="utf-8")
    (raw / "mine.txt").write_text("Synthetic words of the person's own", encoding="utf-8")
    time.sleep(0.05)
    service.begin_removal("*", {"documents": ["manual.txt"]}, {"status": "complete"}, removal_id="a" * 32)
    assert docs.rebuild_vector_store_from_vault() == 1 and search() == ["mine.txt"]
    # A file put there since is the person's own choice.
    with sqlite3.connect(service.db_path) as connection:
        connection.execute("UPDATE document_removals SET created_at='2020-01-01T00:00:00+00:00'")
    assert docs.rebuild_vector_store_from_vault() == 2


def test_a_removal_that_stopped_part_way_doesnt_hold_up_a_rebuild(stack, search):
    lost, other = document(stack, "lost.txt"), document(stack, "other.txt")
    lost["raw"].unlink()
    kept(stack, lost).write_bytes(b"other bytes")
    assert stack["docs"].remove_document_details(lost["job"].id)["status"] == "partial"
    assert stack["docs"].rebuild_vector_store_from_vault() == 1 and search() == [other["job"].stored_name]


def test_two_documents_whose_stored_names_are_the_same_are_told_apart(stack, search, monkeypatch):
    """A stored name has only three random characters of an app upload's id, so this happens now and then."""
    docs, index, service = stack["docs"], stack["index"], stack["service"]
    monkeypatch.setattr(stack["jobs"], "collision_safe_stored_name", lambda original, job_id: "report-upload_f4a.txt")
    gone = document(stack, "report.txt")
    assert docs.remove_document_details(gone["job"].id)["status"] == "complete"
    first, second = document(stack, "report.txt"), document(stack, "report.txt")
    assert second["raw"] == first["raw"] and first["raw"].read_bytes() == second["content"]
    assert docs.rebuild_vector_store_from_vault() == 2
    entries = index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)["documents"]
    assert {entry["document_id"]: entry["content_sha256"] for entry in entries} == {
        str(row["document_id"]): row["content_sha256"] for row in service.list_document_records()}


def test_a_refusal_names_the_first_few_and_counts_the_rest(stack, search):
    names = [f"{letter} report.txt" for letter in "abcde"]
    for doc in [document(stack, name) for name in names]:
        doc["raw"].unlink()
        kept(stack, doc).unlink()
    error = refusal(stack)
    assert "“a report.txt”, “b report.txt”, “c report.txt” and 2 more" in error.detail
    assert "Remove them" in error.fix
    long = stack["docs"].DocumentRebuildRefused([f"{n} {'x' * 200}.pdf" for n in range(40)])
    assert len(long.detail) < 256 and len(long.fix) < 256, "what a Settings action can say"


def test_a_document_known_only_by_name_needs_its_copy_in_the_vault(stack, search):
    docs = stack["docs"]
    document(stack, "listed.txt")
    docs.PROCESSED_FILES_PATH.write_text('["listed.txt", "from before.txt"]', encoding="utf-8")
    assert "“from before.txt”" in refusal(stack).detail
    (stack["wiki"].get_vault_path() / "raw" / "from before.txt").write_text("Synthetic older words", encoding="utf-8")
    assert docs.rebuild_vector_store_from_vault() == 2 and "from before.txt" in search()


def test_what_only_the_vault_has_is_never_dropped_while_its_folder_is_away(stack, search):
    """After moving to another computer, say: search was rebuilt from the vault, and the library has no records."""
    docs, vault = stack["docs"], stack["wiki"].get_vault_path()
    (vault / "raw" / "moved here.txt").write_text("Synthetic words", encoding="utf-8")
    assert docs.rebuild_vector_store_from_vault() == 1
    os.rename(vault, vault.with_name("unplugged"))
    error = refusal(stack)
    assert "can't find" in error.detail and "emove" not in error.fix
    assert search() == ["moved here.txt"]


class Crash(BaseException):
    """As the app ending there: nothing after it runs its own clean-up."""


@pytest.mark.parametrize("error", [OSError, Crash])
@pytest.mark.parametrize("at", ["reading", "moving in", "the commit"])
def test_an_interrupted_rebuild_leaves_the_index_in_use_and_can_run_again(stack, search, monkeypatch, at, error):
    docs, index = stack["docs"], stack["index"]
    names = sorted(document(stack, name)["job"].stored_name for name in ("first.txt", "second.txt"))
    assert docs.rebuild_vector_store_from_vault() == 2
    listed = index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)
    owner, name = {"reading": (docs, "get_embedding_model"), "moving in": (index.file_replace, "replace"),
                   "the commit": (index, "_atomic_write_json")}[at]
    real, calls = getattr(owner, name), []

    def stops(*args, **kwargs):
        live = str(docs.DOCUMENT_INDEX_DIR) + os.sep
        if at == "reading" or str(args[1] if at == "moving in" else args[0]).startswith(live):
            calls.append(args)
            if at != "moving in" or len(calls) == 2:  # One document is already in when the second stops.
                raise error("stopped here")
        return real(*args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(owner, name, stops)
        with pytest.raises(error):
            docs.rebuild_vector_store_from_vault()
    assert calls and index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR) == listed and search() == names
    assert docs.rebuild_vector_store_from_vault() == 2 and search() == names


def test_a_document_added_while_a_rebuild_runs_stays_in_search(stack, search, monkeypatch):
    docs, index, service = stack["docs"], stack["index"], stack["service"]
    first = document(stack, "first.txt")
    late = []

    def add(document_id, stored_name):
        model = docs.get_embedding_model()
        work = docs.DATA_DIR / "late-work"
        manifest = index.build_unpublished_document(
            document_id=document_id, original_name="late.txt", stored_name=stored_name, content_sha256="0" * 64,
            chunks=[docs.Document(page_content="Synthetic late words", metadata={"stored_name": stored_name})],
            work_document_dir=work, embedding=model, embedding_metadata=index.active_embedding_metadata())
        index.publish_document(work, manifest, index_root=docs.DOCUMENT_INDEX_DIR)

    readable = docs._readable

    def meanwhile(path):
        if not late:
            batch = service.create_batch()
            job = service.create_staging_job(batch, 0, "late.txt")
            source = Path(job.staged_path)
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(b"Synthetic late words")
            service.complete_staging(job.id, hashlib.sha256(b"Synthetic late words").hexdigest(), 20, source)
            service.finish_batch_staging(batch)
            service.transition_job(job.id, "indexing")
            add(job.id, job.stored_name)
            service.mark_searchable(job.id)
            late.append(job.stored_name)
        return readable(path)

    monkeypatch.setattr(docs, "_readable", meanwhile)
    assert docs.rebuild_vector_store_from_vault() == 2
    assert search() == sorted([first["job"].stored_name, *late])


def test_a_rebuild_with_no_documents_and_no_vault_leaves_an_empty_index(stack, search):
    import shutil

    stack["wiki"].set_enabled(False)
    if stack["wiki"].get_vault_path().exists():
        shutil.rmtree(stack["wiki"].get_vault_path())
    assert stack["docs"].rebuild_vector_store_from_vault() == 0 and search() == []



def test_remove_all_carries_on_after_a_vault_file_was_in_use(stack, monkeypatch):
    first, second = document(stack, "first.txt"), document(stack, "second.txt")
    docs, rename = stack["docs"], os.rename
    def in_use(source, target, *args, **kwargs):
        if Path(source) == second["raw"]:
            raise PermissionError("synthetic file in use")
        return rename(source, target, *args, **kwargs)
    monkeypatch.setattr(os, "rename", in_use)
    failed = docs.clear_documents_details()
    assert failed["status"] == "partial"
    assert second["raw"].read_bytes() == second["content"] and not first["raw"].exists()
    monkeypatch.setattr(os, "rename", rename)
    result = docs.clear_documents_details(removal_id=failed["removal_id"])
    assert result["status"] == "complete" and owned(stack) == [], result["failures"]
    kept = {Path(row["path"]).read_bytes() for row in result["retained_copies"] if row["kind"] == "raw_copy"}
    assert kept == {first["content"], second["content"]}


@pytest.mark.parametrize("enabled", [True, False])
def test_remove_all_with_the_vault_away_is_safe_to_run_again(stack, search, tmp_path, enabled):
    document(stack, "first.txt"), document(stack, "second.txt")
    stack["wiki"].set_enabled(enabled)
    vault, away = stack["wiki"].get_vault_path(), tmp_path / "unplugged"
    os.rename(vault, away)
    vault.write_bytes(b"")  # As an unplugged drive: nothing there, and nothing can be made there.
    result = stack["docs"].clear_documents_details()
    # With the vault on, the memories' own pages there wait for it.
    assert result["status"] == ("partial" if enabled else "complete")
    vault.unlink()
    os.rename(away, vault)
    if enabled:
        result = stack["docs"].clear_documents_details(removal_id=result["removal_id"])
        assert result["status"] == "complete" and owned(stack) == [], result["failures"]
    else:
        assert len(owned(stack)) == 2, "nobody is told to try again, so a rebuild must leave them out"
    kept = document(stack, "kept.txt")
    assert stack["docs"].rebuild_vector_store_from_vault() == 1
    assert search() == [kept["job"].stored_name]


def test_bulk_clear_moves_the_vault_copies_and_is_retryable(stack):
    first, second = document(stack, "first.txt"), document(stack, "second.txt")
    result = stack["docs"].clear_documents_details()
    assert result["status"] == "complete", result["failures"]
    assert result["derived_entities_removed"] == 2
    assert not first["raw"].exists() and not second["raw"].exists()
    assert not stack["service"].list_document_records()
    assert stack["docs"].clear_documents_details(removal_id=result["removal_id"]) == result


def test_bulk_legacy_results_name_actual_retired_path(stack):
    docs = stack["docs"]
    docs.PROCESSED_FILES_PATH.write_text('["legacy.txt"]', encoding="utf-8")
    docs.VECTOR_STORE_DIR.mkdir()
    (docs.VECTOR_STORE_DIR / "retained-data").write_bytes(b"legacy")
    result = docs.clear_documents_details()
    assert result["status"] == "complete", result["failures"]
    assert not docs.VECTOR_STORE_DIR.exists()
    assert all(Path(item["path"]).exists() for item in result["retained_copies"])


def test_bulk_partial_failure_retries_remaining_target_and_counts(stack, monkeypatch):
    first, second = document(stack, "first.txt"), document(stack, "second.txt")
    docs, kg = stack["docs"], stack["kg"]
    original_delete = kg.delete_entities_by_source
    def fail_second(source, **kwargs):
        if source == f"document:{second['job'].id}":
            raise OSError("synthetic second target failure")
        return original_delete(source, **kwargs)
    monkeypatch.setattr(kg, "delete_entities_by_source", fail_second)
    failed = docs.clear_documents_details()
    assert failed["status"] == "partial"
    assert not first["raw"].exists() and first["content"] in {
        Path(row["path"]).read_bytes() for row in failed["retained_copies"] if row["kind"] == "raw_copy"}
    monkeypatch.setattr(kg, "delete_entities_by_source", original_delete)
    result = docs.clear_documents_details(removal_id=failed["removal_id"])
    assert result["status"] == "complete" and result["derived_entities_removed"] == 2, result["failures"]


def test_bulk_retry_does_not_cancel_or_remove_new_uploads(stack, monkeypatch):
    original = document(stack, "original.txt")
    docs, kg, service = stack["docs"], stack["kg"], stack["service"]
    original_delete = kg.delete_entities_by_source
    monkeypatch.setattr(kg, "delete_entities_by_source", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("synthetic partial clear")))
    failed = docs.clear_documents_details()
    assert failed["status"] == "partial"
    fresh = document(stack, "fresh.txt", active=True)
    monkeypatch.setattr(kg, "delete_entities_by_source", original_delete)
    result = docs.clear_documents_details(removal_id=failed["removal_id"])
    assert result["status"] == "complete", result["failures"]
    assert not original["live"].exists()
    assert fresh["live"].exists() and fresh["raw"].exists()
    assert not service.should_cancel(fresh["job"].id)
    assert kg.get_entity(fresh["entity"]["id"]) is not None


def test_wrong_removal_target_and_corrupt_markers_fail_closed(stack):
    doc = document(stack)
    result = stack["docs"].remove_document_details(doc["job"].id)
    with pytest.raises(ValueError):
        stack["docs"].remove_document_details("another", removal_id=result["removal_id"])
    path = stack["docs"].PROCESSED_FILES_PATH
    path.write_text("corrupt markers", encoding="utf-8")
    with pytest.raises(ValueError):
        stack["docs"].remove_document_details("unknown")
    assert path.read_text(encoding="utf-8") == "corrupt markers"


def test_failed_cleanup_does_not_remove_reassigned_entity(stack, monkeypatch):
    doc = document(stack)
    kg, docs = stack["kg"], stack["docs"]
    original_rebuild = kg.rebuild_fts_index
    monkeypatch.setattr(kg, "rebuild_fts_index", lambda: (_ for _ in ()).throw(OSError("synthetic failure")))
    failed = docs.remove_document_details(doc["job"].id)
    # A new user entity deliberately reusing an ID is outside the old source scope.
    connection = kg._get_conn()
    try:
        columns = list(doc["entity"])
        entity = dict(doc["entity"], source="live", description="Reassigned user entity survives.")
        connection.execute(f"INSERT INTO entities ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                           [entity[key] for key in columns])
        connection.commit()
    finally:
        connection.close()
    monkeypatch.setattr(kg, "rebuild_fts_index", original_rebuild)
    result = docs.remove_document_details(doc["job"].id, removal_id=failed["removal_id"])
    assert result["status"] == "complete" and result["derived_entities_removed"] == 0, result["failures"]
    assert kg.get_entity(entity["id"])["source"] == "live"


@pytest.mark.parametrize("publication", ["searchable", "completed"])
def test_removal_between_status_and_publication_cannot_resurrect_record(stack, monkeypatch, publication):
    doc = document(stack, active=True)
    service, docs = stack["service"], stack["docs"]
    # Put the synthetic job at the relevant publication entry boundary.
    connection = service._connect()
    try:
        connection.execute("UPDATE document_jobs SET status=? WHERE id=?",
                           ("indexing" if publication == "searchable" else "searchable", doc["job"].id))
        connection.commit()
    finally:
        connection.close()
    publish = service._publish_job_record
    removed = []
    def interleave(job, status, source):
        if status == publication:
            # The state/record transaction is now atomic. Interleave at its
            # admission boundary, where cancellation must still win safely.
            if status == "searchable":
                service.transition_job(job.id, "searchable")
            removed.append(docs.remove_document_details(job.id))
        return publish(job, status, source)
    monkeypatch.setattr(service, "_publish_job_record", interleave)
    with pytest.raises(stack["jobs"].DocumentCancelled):
        getattr(service, f"mark_{publication}")(doc["job"].id)
    assert removed[0]["status"] == "complete"
    assert not service.list_document_records()
    assert not Path(service.get_job(doc["job"].id).staged_path).exists()
    assert stack["jobs"].DocumentJobService(service.data_dir)._write_lock is service._write_lock


def test_compatibility_marker_publication_respects_removal(stack, monkeypatch, tmp_path):
    docs, jobs = stack["docs"], stack["jobs"]
    source = tmp_path / "original.txt"
    source.write_text("Synthetic original user file.", encoding="utf-8")
    monkeypatch.setattr(docs, "index_document_job", lambda *_args: None)
    mark_searchable = jobs.DocumentJobService.mark_searchable
    removed = []
    def interleave(self, job_id):
        job = mark_searchable(self, job_id)
        removed.append(docs.remove_document_details(job_id))
        return job
    monkeypatch.setattr(jobs.DocumentJobService, "mark_searchable", interleave)
    with pytest.raises(RuntimeError, match="marker publication"):
        docs.load_and_vectorize_document(str(source), display_name="original.txt")
    assert removed[0]["status"] == "complete"
    assert "original.txt" not in docs.load_processed_files()
    assert source.read_text(encoding="utf-8") == "Synthetic original user file."


def test_post_commit_reassignment_preserves_new_owned_article(stack, monkeypatch):
    doc = document(stack)
    kg, wiki = stack["kg"], stack["wiki"]
    rebuild = kg.rebuild_fts_index
    replacement = dict(doc["entity"], source="live", description="Replacement user knowledge survives.")
    article = []
    def interleave():
        connection = kg._get_conn()
        try:
            columns = list(replacement)
            connection.execute(f"INSERT INTO entities ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                               [replacement[key] for key in columns])
            connection.commit()
        finally:
            connection.close()
        article.append(wiki.export_entity(replacement))
        rebuild()
    monkeypatch.setattr(kg, "rebuild_fts_index", interleave)
    result = stack["docs"].remove_document_details(doc["job"].id)
    assert result["status"] == "complete" and result["derived_entities_removed"] == 0, result["failures"]
    assert kg.get_entity(replacement["id"])["source"] == "live"
    assert "Replacement user knowledge survives." in article[0].read_text(encoding="utf-8")


def test_concurrent_marker_writer_waits_and_preserves_new_marker(stack, monkeypatch):
    doc = document(stack)
    docs = stack["docs"]
    original_lock, write_names = docs._processed_files_lock, docs._write_names
    removal_writing, writer_checked, release_removal = (threading.Event() for _ in range(3))
    blocked = []
    class ObservedLock:
        def __enter__(self):
            if threading.current_thread().name == "marker-writer":
                acquired = original_lock.acquire(blocking=False)
                blocked.append(not acquired)
                writer_checked.set()
                if not acquired:
                    assert original_lock.acquire(timeout=30)
            else:
                assert original_lock.acquire(timeout=30)
            return self
        def __exit__(self, *_args):
            original_lock.release()
    def pause_write(path, values):
        if path == docs.PROCESSED_FILES_PATH:
            removal_writing.set()
            assert release_removal.wait(10)
        return write_names(path, values)
    monkeypatch.setattr(docs, "_processed_files_lock", ObservedLock())
    monkeypatch.setattr(docs, "_write_names", pause_write)
    failures = []
    def add_marker():
        try:
            docs.save_processed_file("new.txt")
        except Exception as exc:
            failures.append(exc)
    with ThreadPoolExecutor(max_workers=1) as pool:
        removal = pool.submit(docs.remove_document_details, doc["job"].id)
        assert removal_writing.wait(10)
        writer = threading.Thread(target=add_marker, name="marker-writer")
        writer.start()
        try:
            assert writer_checked.wait(10)
            assert blocked == [True]
        finally:
            release_removal.set()
        assert removal.result(timeout=10)["status"] == "complete"
        writer.join(10)
    assert not writer.is_alive() and not failures
    assert docs._strict_names(docs.PROCESSED_FILES_PATH) == {"new.txt"}


@pytest.mark.parametrize("original_exists", [False, True])
def test_bulk_retry_preserves_new_or_changed_legacy_index(stack, monkeypatch, original_exists):
    document(stack)
    docs, kg = stack["docs"], stack["kg"]
    if original_exists:
        docs.VECTOR_STORE_DIR.mkdir()
        (docs.VECTOR_STORE_DIR / "data").write_bytes(b"original index")
    delete = kg.delete_entities_by_source
    monkeypatch.setattr(kg, "delete_entities_by_source", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("partial clear")))
    failed = docs.clear_documents_details()
    assert failed["status"] == "partial"
    docs.VECTOR_STORE_DIR.mkdir(exist_ok=True)
    (docs.VECTOR_STORE_DIR / "data").write_bytes(b"new index")
    monkeypatch.setattr(kg, "delete_entities_by_source", delete)
    result = docs.clear_documents_details(removal_id=failed["removal_id"])
    assert result["status"] == ("partial" if original_exists else "complete")
    assert (docs.VECTOR_STORE_DIR / "data").read_bytes() == b"new index"


def test_late_worker_entity_is_durably_captured_for_projection_retry(stack, monkeypatch):
    doc = document(stack, active=True)
    docs, kg, wiki, service = (stack[key] for key in ("docs", "kg", "wiki", "service"))
    pending = docs.remove_document_details(doc["job"].id)
    assert pending["status"] == "pending"
    late = kg.save_entity("fact", "Late extracted fact", "Worker committed before cancellation acknowledgement.",
                          source=f"document:{doc['job'].id}")
    article = wiki.export_entity(late)
    service.transition_job(doc["job"].id, "cancelled")
    rebuild = kg.rebuild_fts_index
    monkeypatch.setattr(kg, "rebuild_fts_index", lambda: (_ for _ in ()).throw(OSError("postcommit failure")))
    failed = docs.remove_document_details(doc["job"].id, removal_id=pending["removal_id"])
    assert failed["status"] == "partial"
    assert kg.get_entity(late["id"]) is None and article.exists()
    captured = service.get_removal(pending["removal_id"])["snapshot"]
    assert captured["entities_captured"] and {entity["id"] for entity in captured["entities"]} == {doc["entity"]["id"], late["id"]}
    monkeypatch.setattr(kg, "rebuild_fts_index", rebuild)
    result = docs.remove_document_details(doc["job"].id, removal_id=pending["removal_id"])
    assert result["status"] == "complete" and result["derived_entities_removed"] == 2, result["failures"]
    assert not article.exists() and not doc["article"].exists()


def test_derived_write_after_capture_is_preserved_and_reported_partial(stack, monkeypatch):
    doc = document(stack)
    kg, docs = stack["kg"], stack["docs"]
    delete = kg.delete_entities_by_source
    late = []
    def interleave(source, **kwargs):
        late.append(kg.save_entity("fact", "New user fact", "Not part of the captured removal work.", source=source))
        return delete(source, **kwargs)
    monkeypatch.setattr(kg, "delete_entities_by_source", interleave)
    result = docs.remove_document_details(doc["job"].id)
    assert result["status"] == "partial" and result["failures"][0]["stage"] == "derived_knowledge"
    assert kg.get_entity(late[0]["id"]) is not None
    assert kg.get_entity(doc["entity"]["id"]) is not None


def test_recalled_entity_removes_unchanged_generated_article(stack):
    doc = document(stack)
    kg = stack["kg"]
    before = doc["article"].read_bytes()
    kg._touch_recalled([doc["entity"]["id"]])
    assert doc["entity"]["id"] in kg.recall_stamps()
    assert doc["article"].read_bytes() == before
    result = stack["docs"].remove_document_details(doc["job"].id)
    assert result["status"] == "complete" and result["derived_entities_removed"] == 1, result["failures"]
    assert not doc["article"].exists()


@pytest.mark.parametrize("late_publication", [False, True])
def test_bulk_clear_waits_for_unpublished_worker_and_retires_late_generation(stack, late_publication):
    service, docs, index = (stack[key] for key in ("service", "docs", "index"))
    batch = service.create_batch()
    job = service.create_staging_job(batch, 0, "unpublished.txt")
    source = Path(job.staged_path)
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"Synthetic unfinished source")
    service.complete_staging(job.id, hashlib.sha256(source.read_bytes()).hexdigest(), source.stat().st_size, source)
    service.finish_batch_staging(batch)
    service.transition_job(job.id, "indexing")
    pending = docs.clear_documents_details()
    assert pending["status"] == "pending" and source.exists()
    assert service.should_cancel(job.id)
    live = docs.DOCUMENT_INDEX_DIR / "documents" / job.id / "late-generation"
    if late_publication:
        index.initialize_index(docs.DOCUMENT_INDEX_DIR)
        manifest = index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)
        manifest["documents"].append({"document_id": job.id, "generation": "late-generation"})
        index._atomic_write_json(docs.DOCUMENT_INDEX_DIR / index.CORPUS_MANIFEST_NAME, manifest)
        live.mkdir(parents=True)
        (live / "synthetic-vectors").write_bytes(b"Prepared before cancellation check")
    service.transition_job(job.id, "cancelled")
    result = docs.clear_documents_details(removal_id=pending["removal_id"])
    assert result["status"] == "complete" and result["removed"], result["failures"]
    assert not source.exists() and not live.exists()
    assert index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)["documents"] == []
    assert service.latest_removal(job.id)["result"]["status"] == "complete"


def test_bulk_default_resumes_after_reload_then_allows_fresh_clear(stack, monkeypatch):
    original = document(stack, "original.txt")
    docs, kg = stack["docs"], stack["kg"]
    delete = kg.delete_entities_by_source
    monkeypatch.setattr(kg, "delete_entities_by_source", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("partial clear")))
    failed = docs.clear_documents_details()
    assert failed["status"] == "partial"
    fresh = document(stack, "fresh.txt")
    monkeypatch.setattr(kg, "delete_entities_by_source", delete)
    # Discard all module/view state. The canonical existing-store receipt resumes.
    docs = importlib.reload(docs)
    resumed = docs.clear_documents_details()
    assert resumed["removal_id"] == failed["removal_id"]
    assert resumed["status"] == "complete" and resumed["derived_entities_removed"] == 1, resumed["failures"]
    assert not original["live"].exists() and fresh["live"].exists()
    assert docs.clear_documents_details(removal_id=resumed["removal_id"]) == resumed
    assert fresh["live"].exists()
    new_clear = docs.clear_documents_details()
    assert new_clear["removal_id"] != resumed["removal_id"]
    assert new_clear["status"] == "complete" and new_clear["derived_entities_removed"] == 1, new_clear["failures"]
    assert not fresh["live"].exists()
    assert docs.clear_documents_details(removal_id=resumed["removal_id"]) == resumed


def never_searchable(stack, name="broken.pdf", status="failed", *, siblings=0):
    service = stack["service"]
    batch = service.create_batch()
    job = service.create_staging_job(batch, 0, name)
    content = f"Synthetic unreadable {name} {job.id}".encode()
    path = Path(job.staged_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    service.complete_staging(job.id, hashlib.sha256(content).hexdigest(), len(content), path)
    others = [service.create_staging_job(batch, index + 1, f"other-{index}.txt") for index in range(siblings)]
    if not siblings:
        service.finish_batch_staging(batch)
    if status == "failed":
        service.transition_job(job.id, "indexing")
        service.mark_failed(job.id, "parse_failed", "Synthetic parse failure", stage="parse")
    else:
        service.transition_job(job.id, "cancelled")
    return batch, service.get_job(job.id), path, others


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_removing_a_document_that_never_reached_search_takes_it_off_the_list(stack, status):
    docs, service = stack["docs"], stack["service"]
    batch, job, staged, _ = never_searchable(stack, status=status)
    result = docs.remove_document_details(job.id)
    assert result["status"] == "complete" and result["removed"], result["failures"]
    assert result["stages"] == {"worker": "complete", "queue": "complete"}
    with pytest.raises(KeyError):
        service.get_job(job.id)
    assert all(row.id != batch for row in service.list_batches())
    # Like Clear finished, only the queue row goes: the staged bytes remain.
    assert staged.is_file()
    assert docs.remove_document_details(job.id) == result


def test_removing_one_failed_document_keeps_the_rest_of_its_batch(stack):
    docs, service = stack["docs"], stack["service"]
    batch, job, _, others = never_searchable(stack, siblings=1)
    assert docs.remove_document_details(job.id)["removed"]
    assert [row.id for row in service.list_jobs(batch)] == [others[0].id]


def test_only_never_searchable_queue_rows_can_be_forgotten(stack):
    service = stack["service"]
    _, job, _, _ = never_searchable(stack)
    service.retry_failed(job.id)
    with pytest.raises(stack["jobs"].DocumentJobError):
        service.forget_unfinished_job(job.id)
    saved = document(stack)
    with pytest.raises(stack["jobs"].DocumentJobError):
        service.forget_unfinished_job(saved["job"].id)
    assert service.get_job(job.id) and service.get_job(saved["job"].id)


def test_bulk_clear_never_forgets_finished_queue_rows(stack):
    _, job, _, _ = never_searchable(stack)
    result = stack["docs"].clear_documents_details()
    assert result["status"] == "complete", result["failures"]
    assert stack["service"].get_job(job.id).status == "failed"


@pytest.mark.parametrize("end", ["failed", "cancelled"])
def test_a_document_whose_source_start_up_set_aside_in_5_5_can_be_removed(stack, end):
    """5.5's start-up moved the source of a listed document to recovery_orphans once its queue row was cleared, and
    removing it then ended partial. This version's start-up puts it back first."""
    docs, service, index = stack["docs"], stack["service"], stack["index"]
    doc = document(stack, active=True)
    job = doc["job"]
    service.transition_job(job.id, end)
    with service._connect() as conn:
        conn.execute("DELETE FROM document_batches WHERE id=?", (job.batch_id,))  # Clear finished, as reviewed.
        conn.commit()
    conn.close()
    aside = service.root / "recovery_orphans" / f"staging-{job.id}-20261220T101500123456"
    aside.parent.mkdir(parents=True, exist_ok=True)
    os.rename(Path(job.staged_path).parent, aside)
    assert [row["document_id"] for row in service.list_document_records()] == [job.id]

    service = stack["jobs"].DocumentJobService(service.data_dir)  # The updated app starts.
    service.recover_unfinished()
    result = docs.remove_document_details(job.id)
    assert result["status"] == "complete" and result["removed"], result["failures"]
    assert not service.list_document_records()
    assert not index.read_corpus_manifest(docs.DOCUMENT_INDEX_DIR)["documents"] and not doc["live"].exists()
    assert stack["kg"].get_entity(doc["entity"]["id"]) is None and not doc["article"].exists()
    kept = service.root / "retired" / result["removal_id"] / job.stored_name
    assert kept.read_bytes() == doc["content"]
    assert {"kind": "document_source", "path": str(kept)} in result["retained_copies"]
    assert not aside.exists() and not Path(job.staged_path).exists()
