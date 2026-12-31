"""Whether search works has one answer, and its cause comes first.

Knowledge's pill, Settings › Models, Home and Monitor read the same state, so one can't say "index failed" while
another says the search model isn't downloaded.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from row_bot.application import search_health, settings_downloads, settings_snapshot
from row_bot.application.settings_snapshot import (
    DEFERRED_INDEX,
    MODEL_GONE,
    MODEL_NOT_YET,
    MODEL_PARTLY_DOWNLOADED,
)
from tests.subsystem.client_protocol.test_settings_snapshot_api import api  # noqa: F401
from tests.subsystem.knowledge_graph.test_knowledge_projection_recovery import add, projection_stack  # noqa: F401

pytestmark = pytest.mark.subsystem

OK = {"state": "current", "detail": ""}
FAILED = {"state": "failed", "detail": "Building it failed: the disk is full. Free some space, then Rebuild."}
STALE = {"state": "stale", "detail": "Built with a different search model."}


def health(**changed):
    """Search with everything working, except what *changed* says."""
    reads = {
        "provider": "local", "place": "", "size": "671 MB", "local_runtime": {"state": "cached", "detail": ""},
        "memory_index": {"state": "not_checked", "detail": "Its records are up to date."}, "document_vectors": OK,
        "memory_on": True, "memories": 312, "documents": 4, "waiting": 0, "key_saved": True, "percent": None,
    }
    return search_health.combine(**{**reads, **changed})


@pytest.mark.parametrize(("changed", "state", "line", "action"), [
    ({}, "ready", "Search ready · on this computer", None),
    ({"provider": "cloud", "place": "OpenAI"}, "ready", "Search ready · OpenAI", None),
    ({"local_runtime": {"state": "missing", "detail": ""}, "memory_index": {"state": "missing", "detail": MODEL_NOT_YET}},
     "needs_model", "Search needs its model (671 MB).", "download"),
    ({"local_runtime": {"state": "partial", "detail": ""},
      "memory_index": {"state": "missing", "detail": MODEL_PARTLY_DOWNLOADED}},
     "needs_model", "Search needs the rest of its model (671 MB in all).", "download"),
    ({"local_runtime": {"state": "partial", "detail": ""}, "percent": 41},
     "downloading", "Downloading the search model… 41%", None),
    ({"local_runtime": {"state": "loading", "detail": ""}}, "loading", "Getting search ready…", None),
    ({"local_runtime": {"state": "failed", "detail": "It ran out of memory."}},
     "model_failed", "The search model didn't load.", "retry"),
    ({"memory_index": {"state": "pending", "detail": DEFERRED_INDEX}, "waiting": 12},
     "catching_up", "12 new memories are waiting to be added to search.", None),
    ({"memory_index": {"state": "pending", "detail": DEFERRED_INDEX}, "waiting": 1},
     "catching_up", "1 new memory is waiting to be added to search.", None),
    ({"memory_index": {"state": "updating", "detail": "New memories are being added to it."}, "waiting": 3},
     "catching_up", "Adding new memories to search…", None),
    ({"memory_index": FAILED}, "index_failed", "Memory search couldn't be built: the disk is full.", "rebuild"),
    ({"memory_index": {"state": "failed", "detail": "Building it failed. Rebuild to try again."}},
     "index_failed", "Memory search couldn't be built.", "rebuild"),
    ({"memory_index": STALE, "document_vectors": STALE}, "needs_rebuild",
     "Search model changed: rebuild 312 memories and 4 documents.", "rebuild"),
    ({"document_vectors": STALE, "documents": 1}, "needs_rebuild",
     "Search model changed: rebuild 1 document.", "rebuild"),
    ({"provider": "cloud", "place": "OpenAI", "key_saved": False}, "needs_key",
     "Cloud search needs an API key from OpenAI.", "add_key"),
    ({"memory_on": False}, "memory_paused",
     "Memory is paused: nothing new is saved or recalled. Your 312 memories are kept.", "turn_on"),
    # Nothing saved yet: nothing to rebuild.
    ({"memory_index": {"state": "missing", "detail": "Nothing to index yet: no memories are saved."}, "memories": 0},
     "ready", "Search ready · on this computer", None),
])
def test_each_state_says_one_line_and_one_action(changed, state, line, action):
    found = health(**changed)
    assert (found["state"], found["line"], (found["action"] or {}).get("kind")) == (state, line, action)
    assert found["percent"] == (41 if state == "downloading" else None)


@pytest.mark.parametrize("index", [FAILED, STALE, {"state": "unavailable", "detail": "Couldn't be read."}])
@pytest.mark.parametrize(("cause", "state"), [
    ({"local_runtime": {"state": "missing", "detail": ""}}, "needs_model"),
    ({"local_runtime": {"state": "partial", "detail": ""}}, "needs_model"),
    ({"local_runtime": {"state": "partial", "detail": ""}, "percent": 3}, "downloading"),
    ({"local_runtime": {"state": "loading", "detail": ""}}, "loading"),
    ({"local_runtime": {"state": "failed", "detail": ""}}, "model_failed"),
    ({"provider": "cloud", "place": "OpenAI", "key_saved": False}, "needs_key"),
])
def test_the_cause_comes_first(index, cause, state):
    """A search model that isn't here is never said as an index that failed or needs a rebuild."""
    assert health(memory_index=index, document_vectors=STALE, **cause)["state"] == state


def test_memory_that_is_off_hides_its_own_index_but_not_the_documents():
    assert health(memory_on=False, memory_index=FAILED)["state"] == "memory_paused"
    found = health(memory_on=False, memory_index=STALE, document_vectors=STALE)
    assert found["line"] == "Search model changed: rebuild 4 documents."


def test_a_model_that_is_back_says_its_memories_are_being_added():
    """Its download just finished: the index still notes it was missing until the retry has run."""
    found = health(memory_index={"state": "missing", "detail": MODEL_GONE}, waiting=2)
    assert (found["state"], found["detail"], found["action"]) == ("catching_up", DEFERRED_INDEX, None)


def test_every_action_opens_a_real_setting():
    from scripts.docs.collect_inventory import collect_settings_controls

    rows = {(row["page_id"], row["anchor"]) for row in collect_settings_controls()}
    for href in {search_health._FILES, search_health._INDEX, "/settings/models#providers-api"}:
        page, anchor = href.removeprefix("/settings/").split("#")
        assert (page, anchor) in rows, href


def test_memories_built_with_another_search_model_need_a_rebuild(projection_stack, monkeypatch):  # noqa: F811
    """The index on disk names its model; after a change nothing in it can be searched until a rebuild."""
    from row_bot import embedding_config

    kg, _embedding, _fingerprint, _config = projection_stack
    monkeypatch.setattr(settings_snapshot, "_local_embedding_status",
                        lambda _config: {"state": "cached", "detail": "Available in the local cache."})
    root = Path(kg.DB_PATH).parent
    add(kg)
    kg.rebuild_index()  # with the fixture's own model, not the one Settings has
    found = search_health.read_search_health(root)
    assert (found["state"], found["line"]) == (
        "needs_rebuild", "Search model changed: rebuild 1 memory.")
    assert settings_snapshot.memory_index_for(root) == search_health.CHANGED_MODEL

    chosen = settings_snapshot._active_embedding_metadata({"provider": "local", "local_model": "mxbai-large-v1"})
    monkeypatch.setattr(embedding_config, "active_embedding_metadata", lambda *_a, **_kw: {**chosen, "dimension": 3})
    (root / "embedding_config.json").write_text(json.dumps({"provider": "local", "dimension": 3}), encoding="utf-8")
    kg.rebuild_index()
    assert search_health.read_search_health(root)["state"] == "ready"


def test_the_search_models_download_says_how_far_it_is():
    assert settings_downloads.search_model_download() is None
    with settings_downloads.running("tts.install"):
        assert settings_downloads.search_model_download() is None  # Another download isn't search's.
    with settings_downloads.running("local_model.download"):
        settings_downloads.received("local_model.download", 335_700_685)
        assert search_health._percent() == 50
        settings_downloads.received("local_model.download", 10**12)
        assert search_health._percent() == 99  # Not done until it has been checked.
    assert search_health._percent() is None


def test_a_phones_home_reads_the_counts_and_the_search_at_once(api, monkeypatch):  # noqa: F811
    from row_bot.application import knowledge_glance

    monkeypatch.setattr(settings_snapshot, "_local_embedding_status",
                        lambda _config: {"state": "missing", "detail": "Not available in the local cache."})
    client, headers = api[0], api[1]
    body = client.get("/api/v1/knowledge/at-a-glance", headers=headers).json()
    listed = client.get("/api/v1/knowledge/entities", headers=headers).json()
    kept = client.get("/api/v1/knowledge/documents", headers=headers).json()
    assert body["memories"] == (listed["total"] or 0) and body["documents"] == (kept["total"] or 0)
    assert body["search"]["state"] == "needs_model"

    # One part that can't be read never takes the others with it.
    def broken() -> dict:
        raise OSError("disk")

    monkeypatch.setattr("row_bot.application.search_health.read_search_health", broken)
    again = knowledge_glance.read_at_a_glance()
    assert again["search"] is None and again["memories"] == body["memories"]


def test_a_phones_home_counts_the_documents_knowledge_counts(monkeypatch):
    """What is only history in the list isn't a document (U129)."""
    from types import SimpleNamespace

    from row_bot import knowledge_views
    from row_bot.application import knowledge_glance

    totals = {None: 5, "removed": 1, "skipped_duplicate": 1}
    monkeypatch.setattr(knowledge_views, "list_saved_documents", lambda *, limit, status:
                        SimpleNamespace(availability="available", total=totals[status]))
    assert knowledge_glance.read_at_a_glance()["documents"] == 3
    totals["removed"] = None
    assert knowledge_glance.read_at_a_glance()["documents"] is None


def test_the_client_reads_it(api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings_snapshot, "_local_embedding_status",
                        lambda _config: {"state": "missing", "detail": "Not available in the local cache."})
    client, headers = api[0], api[1]
    response = client.get("/api/v1/knowledge/search-health", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "needs_model" and "671 MB" in body["line"]
    assert body["action"] == {"kind": "download", "label": "Download", "href": "/settings/models#search-model-files"}
