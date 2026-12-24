"""Where a memory came from and where it was used (5.6 F1): one passive read per memory."""
from __future__ import annotations

import builtins
from dataclasses import asdict
import json
from types import SimpleNamespace

import pytest

from row_bot import knowledge_views as views
from tests.fixtures.knowledge_graph import fresh_knowledge_graph

pytestmark = pytest.mark.platform


@pytest.fixture
def store(tmp_path, monkeypatch, reload_for_data_dir):
    # The read's time budget is tested elsewhere; a slow runner must not turn these pages unavailable.
    monkeypatch.setattr(views, "time", SimpleNamespace(monotonic=lambda: 0.0))
    kg = fresh_knowledge_graph(tmp_path, monkeypatch, reload_for_data_dir)
    from row_bot import threads

    data = tmp_path / "row-bot-data"
    monkeypatch.setattr(threads, "DB_PATH", str(data / "threads.db"))
    monkeypatch.setattr(threads, "_THREAD_UI_DIR", data / "thread_ui")
    monkeypatch.setattr(threads, "_MEDIA_DIR", data / "media")
    threads._ensure_thread_db()
    return SimpleNamespace(kg=kg, threads=threads, data=data)


def chat(store, name: str, *, incognito: bool = False) -> str:
    return store.threads.create_thread(name, seed_default_skills=False, incognito=incognito)


def memory(store, subject: str, *, source: str, **properties) -> str:
    return store.kg.save_entity("fact", subject, f"{subject} description", source=source,
                                properties=properties)["id"]


def recalls(store, *rows: dict) -> None:
    (store.data / "memory_recall_trace.json").write_text(json.dumps(list(rows)), encoding="utf-8")


def test_a_chat_memory_links_its_chat_and_message(store):
    conversation = chat(store, "Trip planning")
    identifier = memory(store, "Vegetarian", source="extraction", source_thread_id=conversation,
                        source_thread_name="Trip planning", source_message_index=4,
                        source_context={"kind": "thread", "thread_id": conversation})

    found = views.read_memory_provenance(identifier)

    assert found.availability == "available" and found.origin == "chat"
    assert found.conversation == views.MemoryConversation(conversation, "Trip planning", "present")
    assert found.message_index == 4 and found.document is None
    assert found.revision == views.read_saved_entity_detail(identifier).revision
    assert found.learned_at and found.changed_at


def test_a_deleted_chat_keeps_its_old_name_but_no_link(store):
    conversation = chat(store, "Old chat")
    identifier = memory(store, "Likes tea", source="extraction", source_thread_id=conversation,
                        source_thread_name="Old chat")
    store.threads._purge_thread_rows(conversation)

    found = views.read_memory_provenance(identifier)

    assert found.origin == "chat"
    assert found.conversation == views.MemoryConversation("", "Old chat", "deleted")


def test_an_incognito_chat_is_never_named_or_linked(store):
    hidden = chat(store, "Private planning", incognito=True)
    identifier = memory(store, "Gift idea", source="extraction", source_thread_id=hidden,
                        source_thread_name="Private planning")
    recalls(store, {"ts": "2026-12-24T10:00:00", "allowed": True, "thread_id": hidden,
                    "selected_ids": [identifier]})

    found = views.read_memory_provenance(identifier)

    assert found.conversation == views.MemoryConversation("", "", "private")
    assert found.uses[0].conversation == views.MemoryConversation("", "", "private")
    assert "Private planning" not in json.dumps(asdict(found))


def test_a_document_memory_links_the_document_until_it_is_removed(store):
    from row_bot.document_jobs import DocumentJobService

    service = DocumentJobService(store.data)
    job = service.create_staging_job(service.create_batch(), 0, "/private/folder/handbook.pdf")
    context = {"kind": "document", "document_id": job.id, "display_name": "handbook.pdf"}
    identifier = memory(store, "Holiday policy", source=f"document:{job.id}", source_context=context)

    found = views.read_memory_provenance(identifier)
    assert found.origin == "document" and found.conversation is None
    assert found.document == views.MemoryDocument(job.id, "handbook.pdf", "present")
    assert "private" not in json.dumps(asdict(found))

    job = service.get_job(job.id)
    record = {"original_name": job.original_name, "staged_path": job.staged_path,
              "content_sha256": job.content_sha256, "size_bytes": job.size_bytes}
    service.begin_removal(job.id, {"record": record}, {"removal_id": "a" * 32, "document_id": job.id,
                                                       "status": "complete"}, removal_id="a" * 32)
    assert views.read_memory_provenance(identifier).document.state == "removed"


def test_a_document_no_longer_in_the_store_is_removed(store):
    identifier = memory(store, "Old manual fact", source="document:gone-job",
                        source_context={"kind": "document", "document_id": "gone-job",
                                        "display_name": "C:\\private\\manual.pdf"})

    found = views.read_memory_provenance(identifier)

    assert found.document == views.MemoryDocument("gone-job", "manual.pdf", "removed")


@pytest.mark.parametrize(
    ("source", "properties", "origin", "app"),
    [
        ("import:chatgpt", {"source_context": {"kind": "import", "display_name": "ChatGPT"}}, "import", "ChatGPT"),
        ("live", {"source_context": {"actor": "manual"}}, "manual", ""),
        ("live", {"source_context": {"surface": "knowledge_client", "action": "create"}}, "manual", ""),
        ("dream_merge", {}, "dream_cycle", ""),
        ("review", {"source_context": {"kind": "review", "display_name": "Review memory"}}, "review", ""),
        ("wiki", {}, "wiki", ""),
        ("google", {}, "other", ""),
    ],
)
def test_each_source_kind(store, source, properties, origin, app):
    identifier = memory(store, f"From {source}", source=source, **properties)

    found = views.read_memory_provenance(identifier)

    assert (found.origin, found.app_label) == (origin, app)
    assert found.conversation is None and found.document is None and found.message_index is None


def test_a_memory_the_person_saved_in_a_chat_names_that_chat(store):
    conversation = chat(store, "Morning chat")
    identifier = memory(store, "Runs at 7", source="live", source_thread_id=conversation,
                        source_context={"actor": "manual"})

    found = views.read_memory_provenance(identifier)

    assert found.origin == "manual"
    assert found.conversation == views.MemoryConversation(conversation, "Morning chat", "present")


def test_uses_are_the_last_five_recalls_that_used_it_newest_first(store):
    here, gone = chat(store, "Here"), "deleted-chat"
    identifier = memory(store, "Allergic to nuts", source="live")
    other = memory(store, "Another memory", source="live")
    rows = [{"ts": f"2026-12-2{day}T09:00:00", "allowed": True, "thread_id": here, "runtime_surface": "chat",
             "selected_ids": [identifier]} for day in range(7)]
    rows[3]["thread_id"] = gone
    rows += [
        {"ts": "2026-12-28T09:00:00", "allowed": True, "thread_id": here, "selected_ids": [other],
         "top_scores": [{"id": identifier, "score": 0.4}]},
        {"ts": "2026-12-29T09:00:00", "allowed": False, "thread_id": here, "selected_ids": [identifier]},
        {"ts": "2026-12-30T09:00:00", "allowed": True, "selected_ids": [identifier], "runtime_surface": "workflow"},
    ]
    recalls(store, *rows)

    found = views.read_memory_provenance(identifier)

    assert found.uses_availability == "available"
    assert [use.timestamp for use in found.uses] == [
        "2026-12-30T09:00:00", "2026-12-26T09:00:00", "2026-12-25T09:00:00", "2026-12-24T09:00:00",
        "2026-12-23T09:00:00",
    ]
    assert found.uses[0].conversation is None and found.uses[0].surface == "workflow"
    assert found.uses[1].conversation == views.MemoryConversation(here, "Here", "present")
    assert found.uses[4].conversation == views.MemoryConversation("", "", "deleted")


def test_a_missing_or_broken_recall_log_leaves_the_origin_readable(store):
    identifier = memory(store, "Has a cat", source="live")
    assert views.read_memory_provenance(identifier).uses_availability == "missing"

    (store.data / "memory_recall_trace.json").write_text("{not json", encoding="utf-8")
    found = views.read_memory_provenance(identifier)

    assert found.availability == "available" and found.origin == "manual"
    assert found.uses_availability == "corrupt" and found.uses == ()


def test_an_unknown_memory_is_missing_and_a_bad_id_is_refused(store):
    assert views.read_memory_provenance("no-such-memory").availability == "missing"
    with pytest.raises(views.KnowledgeViewError):
        views.read_memory_provenance("../etc/passwd")


def test_a_cold_read_creates_nothing_and_imports_no_owner(tmp_path, monkeypatch):
    target = tmp_path / "not-created"
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(target))
    original = builtins.__import__

    def guarded(name, *args, **kwargs):
        assert name not in {"row_bot.knowledge_graph", "row_bot.threads", "row_bot.document_jobs"}
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded)
    assert views.read_memory_provenance("some-memory").availability == "missing"
    assert not target.exists()
