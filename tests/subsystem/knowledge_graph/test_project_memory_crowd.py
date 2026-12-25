"""A project's memory is found however many closer ones other projects have (5.6 P5): what a chat leaves out never
takes one of the places a search, a list or a comparison has. Searches the real index, with made-up vectors.
"""
from __future__ import annotations

import json
import sqlite3

import numpy as np
import pytest

pytestmark = pytest.mark.subsystem

CROWD = 40  # More closer memories in the other project than any search keeps.
QUESTION = "Why do the trees stay dry although the watering ran?"  # No word of it is in any memory.


class Embedding:
    """How close each text is to every question, set by its first word: Closer 0.90, Own 0.80, Weak 0.35, else 0.30."""

    def _vector(self, text: str) -> list[float]:
        near = 0.90 if "Closer" in text else 0.80 if "Own" in text else 0.35 if "Weak" in text else 0.30
        return [near, float(np.sqrt(1 - near * near))]

    def embed_documents(self, texts):
        return [self._vector(text) for text in texts]

    def embed_query(self, _text):
        return [1.0, 0.0]


@pytest.fixture
def crowd(tmp_path, monkeypatch, reload_for_data_dir):
    from row_bot import embedding_config, embedding_providers  # noqa: F401 -- see projection_stack.

    data = tmp_path / "data"
    threads, chat_projects, kg = reload_for_data_dir(
        data, "row_bot.threads", "row_bot.chat_projects", "row_bot.knowledge_graph")
    reload_for_data_dir(data, "row_bot.memory")
    policy, reconcile, extraction, tool, dream = reload_for_data_dir(
        data, "row_bot.memory_policy", "row_bot.memory_reconcile", "row_bot.memory_extraction",
        "row_bot.tools.memory_tool", "row_bot.dream_cycle")
    metadata = {"version": 1, "provider": "fake", "model": "crowd", "dimension": 2, "normalize": True}
    monkeypatch.setattr(embedding_config, "get_embedding_config", lambda: {"batch_size": 64})
    monkeypatch.setattr(embedding_config, "active_embedding_metadata", lambda *_a, **_kw: dict(metadata))
    monkeypatch.setattr(kg, "_get_embedding_model", lambda **_kw: Embedding())
    monkeypatch.setattr(kg, "_skip_reindex", True)
    kg._get_conn().close()
    ids = {name: chat_projects.create_project(name)["id"] for name in ("Orchard", "Fleet")}
    chat_projects.link_documents(ids["Orchard"], ["in_orchard"])
    chat_projects.link_documents(ids["Fleet"], ["in_fleet"])
    chat = threads.create_thread("Orchard chat", chat_project_id=ids["Orchard"])
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: chat)
    return {"kg": kg, "policy": policy, "reconcile": reconcile, "extraction": extraction, "tool": tool,
            "dream": dream, "chat": chat, "chat_projects": chat_projects, "monkeypatch": monkeypatch, **ids}


def _add(world, project: str, by: str, memories: list[tuple[str, str, str]], kind: str = "fact") -> list[str]:
    """Memories a project's chats or its document taught, each newer than the ones before: ``(id, subject, text)``."""
    kg = world["kg"]
    source = f"document:in_{project.lower()}" if by == "document" else "extraction"
    properties = json.dumps({"chat_project_id": world[project]} if by == "chat" else {})
    conn = kg._get_conn()
    try:
        [(start,)] = conn.execute("SELECT COUNT(*) FROM entities")
        conn.executemany(
            "INSERT INTO entities(id,entity_type,subject,description,properties,source,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            [(eid, kind, subject, text, properties, source, *[f"2026-12-01T00:00:00.{start + number:06}"] * 2)
             for number, (eid, subject, text) in enumerate(memories)])
        conn.commit()
    finally:
        conn.close()
    return [eid for eid, _subject, _text in memories]


def _fill(world, by: str = "chat", crowd: int = CROWD, own_by: str = "") -> str:
    """Orchard's one memory, *crowd* closer ones of Fleet's, and a hundred about other things; returns its id."""
    [own] = _add(world, "Orchard", own_by or by, [("own", "Irrigation pump", "Own: the pump needs a new valve.")])
    _add(world, "Fleet", by, [(f"closer{n}", f"Truck {n}", f"Closer: truck {n} was checked.") for n in range(crowd)])
    _add(world, "Fleet", "chat", [(f"far{n}", f"Invoice {n}", f"Invoice {n} was paid.") for n in range(100)])
    world["kg"].rebuild_index()
    return own


@pytest.mark.parametrize("by", ["chat", "document"])
@pytest.mark.parametrize("crowd_size", [9, 10, CROWD])
def test_a_projects_chat_finds_its_own_memory_behind_closer_ones_of_another_project(crowd, by, crowd_size):
    _fill(crowd, by, crowd_size, own_by="chat")

    decision = crowd["policy"].build_auto_recall(
        QUESTION, [], thread_id=crowd["chat"], runtime_surface="agent", context_window=200_000)

    assert [memory["subject"] for memory in decision.selected] == ["Irrigation pump"]
    found = json.loads(crowd["tool"]._search_memory(QUESTION))
    assert [memory["subject"] for memory in found] == ["Irrigation pump"]


def test_a_projects_chat_finds_its_documents_memory_behind_another_documents(crowd):
    _fill(crowd, "document")

    found = json.loads(crowd["tool"]._search_memory(QUESTION))
    assert [memory["subject"] for memory in found] == ["Irrigation pump"]


def _search_unavailable(world) -> None:
    kg = world["kg"]

    def unavailable(*_args, **_kwargs):
        raise kg.MemorySemanticUnavailable("local_model_missing", "The search model isn't downloaded yet.")

    world["monkeypatch"].setattr(kg, "semantic_search", unavailable)


def test_without_the_search_by_meaning_words_find_a_projects_own_memory_and_say_so(crowd):
    """Behind better matches of another project's; what those match alone is never hinted at."""
    [own] = _add(crowd, "Orchard", "chat", [("own", "Shed", "The pump and the valve are in the shed by the gate.")])
    _add(crowd, "Fleet", "chat", [(f"truck{n}", f"Pump valve {n}", "Pump valve gasket.") for n in range(CROWD)])
    _search_unavailable(crowd)
    search = crowd["tool"]._search_memory

    rows, _, note = search("pump valve").partition("\n\n")
    assert [memory["subject"] for memory in json.loads(rows)] == ["Shed"]
    assert note.startswith("Found by their words only") and "The search model isn't downloaded yet." in note

    # Only Fleet's memories have the word. The shed's may mean it, so that is what the answer says.
    missed = search("gasket")
    assert missed.startswith("Error: Row-Bot couldn't search the saved memories by meaning")
    assert "Pump valve" not in missed
    # With nothing of its own left, nothing it may recall was missed.
    crowd["kg"].delete_entity(own)
    assert search("gasket") == "No memories found matching that query."


def test_without_the_search_by_meaning_or_a_documents_projects_both_are_said(crowd):
    _add(crowd, "Orchard", "chat", [("own", "Shed", "The pump is in the shed.")])
    _add(crowd, "Orchard", "document", [("read", "Pump manual", "The pump takes a 20 mm valve.")])
    _search_unavailable(crowd)

    def locked():
        raise sqlite3.OperationalError("database is locked")

    crowd["monkeypatch"].setattr("row_bot.chat_projects.document_projects", locked)

    rows, _, notes = crowd["tool"]._search_memory("pump").partition("\n\n")

    assert [memory["subject"] for memory in json.loads(rows)] == ["Shed"]
    assert "Found by their words only" in notes and "some memories were left out" in notes


def test_links_to_another_projects_memories_take_no_place(crowd):
    kg = crowd["kg"]
    orchard, fleet = ({"chat_project_id": crowd[name]} for name in ("Orchard", "Fleet"))
    own = kg.save_entity("fact", "Irrigation pump", "Own: the pump needs a new valve.", properties=orchard)
    kg.save_entity("fact", "Shed", "Weak: keeps a watchful eye.", properties=orchard)
    for number in range(CROWD):
        truck = kg.save_entity("fact", f"Truck {number}", "Checked.", properties=fleet)
        assert kg.add_relation(own["id"], truck["id"], "uses")
    kg.rebuild_index()

    found = json.loads(crowd["tool"]._search_memory(QUESTION))

    assert {memory["subject"] for memory in found} == {"Irrigation pump", "Shed"}


def test_a_projects_chat_lists_its_own_memories_behind_newer_ones_of_another_project(crowd):
    from row_bot.application import surface_sources

    _add(crowd, "Orchard", "chat", [("own", "Irrigation pump", "The pump needs a new valve.")])
    _add(crowd, "Fleet", "chat", [(f"truck{n}", f"Truck {n}", "The pump was checked.") for n in range(600)])

    assert [memory["subject"] for memory in json.loads(crowd["tool"]._list_memories())] == ["Irrigation pump"]
    assert [memory["subject"] for memory in surface_sources._memory({"query": "pump"}, crowd["chat"])] == [
        "Irrigation pump"]


def test_a_new_fact_is_compared_with_its_own_projects_memory(crowd):
    """By meaning, and by name: Fleet's newer memory of the same name doesn't stand in for Orchard's."""
    own = _fill(crowd)
    [named] = _add(crowd, "Orchard", "chat", [("named", "Raj", "Raj buys the pears.")])
    _add(crowd, "Fleet", "chat", [("other raj", "Raj", "Raj buys the vans.")])
    crowd["kg"].rebuild_index()

    candidates = crowd["reconcile"].candidates_for(crowd["reconcile"].NewMemory(
        "fact", "Raj", "Raj ordered a valve.", source="extraction", properties={"chat_project_id": crowd["Orchard"]}))

    assert [entity["id"] for entity in candidates] == [named, own]


def test_reading_a_projects_document_again_adds_to_its_own_memory(crowd):
    """The document's own memory of it is found behind closer ones, of another project's document and of a chat."""
    own = _fill(crowd, "document")
    _add(crowd, "Fleet", "chat", [("chat", "Closer still", "Closer: what a chat said.")])
    kg = crowd["kg"]
    kg.rebuild_index()
    before = kg.count_entities()

    crowd["extraction"]._dedup_and_save(
        [{"category": "fact", "subject": "Pump repair", "content": "Own: the valve is a 20 mm one."}],
        source="document:in_orchard",
        source_context={"kind": "document", "document_id": "in_orchard", "actor": "document_extraction"},
        invoke=lambda _prompt: "NO")

    assert kg.count_entities() == before
    assert "20 mm" in kg.get_entity(own)["description"]


@pytest.mark.parametrize("by", ["chat", "document"])
def test_the_dream_cycle_pairs_a_projects_memories_behind_closer_ones_of_another(crowd, by):
    _fill(crowd, by)
    _add(crowd, "Orchard", by, [("own2", "Pump valve", "Own: a new valve for the pump.")])
    crowd["kg"].rebuild_index()

    pairs = crowd["dream"]._find_pair_candidates(crowd["kg"].list_entities(limit=1000))

    assert ("own", "own2") in {(older["id"], newer["id"]) for older, newer, _similarity in pairs}
    assert all(("own" in older["id"]) == ("own" in newer["id"]) for older, newer, _similarity in pairs)


def test_merging_duplicates_finds_a_projects_own_behind_another_projects(crowd):
    _add(crowd, "Fleet", "chat", [(f"closer{n}", f"Truck {n}", "Closer: checked.") for n in range(CROWD)])
    _add(crowd, "Orchard", "chat", [("own", "Pump", "Own: the pump."), ("own2", "Pump", "Own: the pump, again.")])
    crowd["kg"].rebuild_index()

    assert crowd["kg"].consolidate_duplicates(threshold=0.7) == 1
    assert crowd["kg"].get_entity("own") is None and crowd["kg"].get_entity("own2")


def test_tidying_up_an_import_looks_at_what_it_could_become_one_with(crowd):
    from row_bot.application import memory_review

    kg = crowd["kg"]
    _fill(crowd)
    kg.save_entity("fact", "Pump", "Own: general memory about the pump.", source="extraction")
    imported = kg.save_entity("fact", "Valve", "Own: imported.", source="import", properties={"import_batch": "b1"})
    kg.rebuild_index()

    scope = memory_review._scope(kg.list_entities(limit=1000), "b1")

    assert {entity["subject"] for entity in scope} == {imported["subject"], "Pump"}


def test_a_search_that_leaves_nothing_out_finds_exactly_what_a_plain_one_does(crowd):
    """Ties, a replaced memory and a removed one included; and the query's mean stays the one over every memory."""
    kg = crowd["kg"]
    _fill(crowd)
    crowd["monkeypatch"].setattr(kg, "_skip_reindex", False)
    kg.update_entity("closer3", "No longer near.")
    kg.delete_entity("closer5")

    for top_k, threshold in ((1, 0.5), (7, 0.5), (45, 0.5), (500, 0.0)):
        plain, accepted = {}, {}
        found = kg.semantic_search(QUESTION, top_k, threshold, stats=plain)
        assert kg.semantic_search(QUESTION, top_k, threshold, stats=accepted, accept=lambda _entity: True) == found
        assert accepted == plain
        assert found
    assert kg.fts_search_entities("truck checked", 7, accept=lambda _entity: True) == kg.fts_search_entities(
        "truck checked", 7)
