"""A deleted memory is deleted, whatever search does.

Taking it out of search can wait: another save overtakes it, the disk is full, or the index was made with another
search model. Its row is gone by then, so everything else goes too, nobody is told that it failed, and what search
still holds of it is never shown. In the pull request lane: it is about what a person deleted.
"""
# ruff: noqa: F811 -- the shared fixtures.
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from row_bot import kept_copies, memory_index_retry
from tests.fixtures.learning import save_learning_settings
from tests.helpers.memory_search import CAUSES, Search
from tests.subsystem.dream_cycle.test_dream_cycle_memory_upkeep import night  # noqa: F401
from tests.subsystem.knowledge_graph.test_forget_by_source import clock  # noqa: F401
from tests.subsystem.knowledge_graph.test_forgotten_text import (  # noqa: F401
    data, dreamt, enriched, files_with_the_word, store)

pytestmark = pytest.mark.subsystem

TEXT = "The zanzibarquux boat is moored at the lake near the old mill, where the person keeps it all summer."


@pytest.fixture
def search(store, monkeypatch):
    kg = store[0]
    found = Search(kg, monkeypatch)
    kg.save_entity("fact", "Dog", "The dog is called Miso.")
    return found


def boat(kg, kind="fact", **how) -> dict:
    """A memory with an article in the vault, and its words in the Dream Cycle's journal."""
    from row_bot import wiki_vault

    entity = kg.save_entity(kind, "Boat", TEXT, **how)
    wiki_vault.rebuild_vault()
    dreamt(enriched(entity))
    assert not kg.waiting_for_search()
    return entity


def nowhere(kg, entity) -> bool:
    """Gone with its words, but for the article the vault puts aside for 30 days after every delete."""
    return kg.get_entity(entity["id"]) is None and not {
        name for name in files_with_the_word() if not (name.startswith("vault/") and "/." in name)}


def in_chat(kg, entity, monkeypatch):
    from row_bot.application import saved_memory_undo
    from row_bot.knowledge_views import read_saved_entity_detail

    monkeypatch.setattr(saved_memory_undo, "_saved_in", lambda *_: SimpleNamespace(
        action="added", memory_id=entity["id"], subject="Boat"))
    revision = read_saved_entity_detail(entity["id"]).revision
    return saved_memory_undo, lambda: saved_memory_undo.forget_saved_memory("chat", "message", revision)


@pytest.mark.parametrize("cause", CAUSES)
def test_a_deleted_memory_leaves_nothing_behind_while_search_waits(store, search, cause):
    kg, *_ = store
    from row_bot.tools import memory_tool

    entity = boat(kg)
    search.stop(cause)

    assert memory_tool._delete_memory(entity["id"]).startswith(f"Memory '{entity['id']}' deleted.")

    assert nowhere(kg, entity) and entity["id"] in kg.waiting_for_search()
    search.go_on()
    kept_copies.sweep()
    assert entity["id"] not in kg.waiting_for_search()


def test_undo_of_a_saved_memory_says_so_and_can_be_redone(store, search, monkeypatch):
    kg, *_ = store
    entity = boat(kg)
    chip, undo = in_chat(kg, entity, monkeypatch)
    search.stop("disk full")

    assert undo()["status"] == "forgotten"
    assert nowhere(kg, entity)
    assert chip.restore_saved_memory("chat", "message")["status"] == "restored"
    assert kg.get_entity(entity["id"])["description"] == TEXT


def test_a_merge_of_the_dream_cycle_is_counted(store, search):
    kg, _evolution, dream, _model = store
    entity = boat(kg)
    survivor = kg.save_entity("fact", "The lake", "A boat is kept at the lake.")
    search.stop("disk full")

    merge = dream.merge_into(survivor, entity, "A boat is kept at the lake.")

    assert merge["duplicate_id"] == entity["id"] and merge["survivor_id"] == survivor["id"]
    assert nowhere(kg, entity)


def test_merging_duplicates_goes_on_to_the_last_and_counts_each_once(store, search, monkeypatch):
    kg, *_ = store
    entity = boat(kg)
    for length in (200, 300):
        kg.save_entity("fact", "Boat", "x" * length)
    monkeypatch.setattr(kg, "semantic_search", lambda *_a, **_k: [
        entity for entity in kg.list_entities(limit=9) if entity["subject"] == "Boat"])
    search.stop("disk full")

    assert kg.consolidate_duplicates() == 2
    assert [row["id"] for row in kg.list_entities(limit=9) if row["subject"] == "Boat"] != [entity["id"]]
    assert nowhere(kg, entity)


def test_what_came_from_an_app_goes_with_the_app(store, search):
    kg, *_ = store
    entity = boat(kg, source="google")
    search.stop("disk full")

    assert kg.delete_entities_by_source("google") == 1
    assert nowhere(kg, entity)


@pytest.mark.parametrize("how", ["taken back", "deleted"])
def test_a_lesson_is_no_longer_used(store, search, how):
    kg, evolution, *_ = store
    from row_bot.learning import changes
    from row_bot.learning.store import LearningStore

    entity = boat(kg, "self_knowledge")
    save_learning_settings(data(), enabled=True)
    lessons = LearningStore()
    lessons.create()
    controlled = changes._evolution()
    proposal = controlled.create_proposal(
        insight_ids=[], proposal_type="lesson", title="Boat", rationale="found", status="draft", dedupe=False,
        payload={"text": TEXT, "kind_of_work": "document_lookups",
                 "learning": {"issue": "x", "state": "ready", "kind_of_work": "document_lookups"}})
    lesson = changes._lesson_record(lessons, proposal, entity["id"], time.time(), status="in_use")
    controlled.update_learning(
        proposal["id"], {"memory_id": entity["id"], "lesson_id": lesson, "state": "in_use"}, status="applied")
    search.stop("disk full")

    if how == "taken back":
        assert changes.undo(proposal["id"])["status"] == "rejected"
        assert kg.get_entity(entity["id"]) is None
    else:
        assert kg.delete_entity(entity["id"])
        assert nowhere(kg, entity)
    assert lessons.get("lesson", lesson).status != "in_use"
    assert changes.view_state(changes.get(proposal["id"])) == "not_used"


@pytest.mark.parametrize("cause", CAUSES)
def test_until_search_caught_up_a_deleted_memory_is_not_found(store, search, cause):
    kg, *_ = store
    from row_bot import memory, wiki_vault
    from row_bot.tools import memory_tool, wiki_tool

    entity = boat(kg)
    other = kg.save_entity("fact", "Harbour", "A boat leaves the harbour at nine.")
    kg.add_relation(other["id"], entity["id"], "near")
    assert {entity["id"], other["id"]} <= {row["id"] for row in kg.semantic_search("sailing", threshold=0.0)}
    search.stop(cause)
    assert kg.delete_entity(entity["id"])
    if cause != "another model":  # The index still holds it, and answers what a chat recalls by itself.
        recalled = kg.semantic_search("sailing", top_k=20, threshold=0.0, for_auto_recall=True)
        ids = {row["id"] for row in recalled}
        assert other["id"] in ids and entity["id"] not in ids and "zanzibarquux" not in repr(recalled)
    assert entity["id"] in kg.waiting_for_search()
    if cause == "disk full":
        search.go_on()

    for words in ("sailing", "zanzibarquux boat", "Boat"):
        found = [*kg.semantic_search(words, top_k=20, threshold=0.0), *kg.graph_enhanced_recall(words, threshold=0.0),
                 *kg.retrieve_memory_candidates(words, threshold=0.0, include_keyword=True),
                 *kg.fts_search_entities(words), *kg.search_entities(words), *memory.search_memories(words),
                 *wiki_vault.search_vault(words)]
        assert entity["id"] not in {row.get("id") or row.get("entity_id") for row in found}
        shown = (repr(found) + memory_tool._search_memory(words) + memory_tool._list_memories()
                 + memory_tool._explore_connections(other["id"]) + wiki_tool._search_wiki(words)
                 + wiki_tool._read_article("Boat") + wiki_tool._read_article("Harbour"))
        assert "zanzibarquux" not in shown.replace(f"'{words}'", "").replace(f'"{words}"', "").lower()
    assert other["id"] in {row["id"] for row in kg.search_entities("harbour")}


def test_a_deleted_memory_leaves_search_without_the_search_model(store, search, monkeypatch):
    """What needs the model goes on waiting for it."""
    kg, *_ = store
    entity = boat(kg)
    search.stop("disk full")
    kg.delete_entity(entity["id"])
    search.go_on()
    monkeypatch.setattr(kg, "_get_embedding_model", lambda **_kw: pytest.fail("the model isn't here"))

    memory_index_retry.Retrier(model_here=lambda: False).step()

    assert not kg.waiting_for_search()
