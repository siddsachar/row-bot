"""The Dream Cycle never merges memories from two projects, or a project's with general memory (5.6 P5)."""

from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.subsystem


def test_only_memories_in_the_same_scope_are_paired(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    (kg,) = reload_for_data_dir(tmp_path / "row-bot-data", "row_bot.knowledge_graph")
    kg._skip_reindex = True
    (dream_cycle,) = reload_for_data_dir(tmp_path / "row-bot-data", "row_bot.dream_cycle")

    _threads, chat_projects = reload_for_data_dir(
        tmp_path / "row-bot-data", "row_bot.threads", "row_bot.chat_projects")
    orchard = chat_projects.create_project("Orchard")["id"]
    chat_projects.link_documents(orchard, ["in_orchard", "also_in_orchard"])

    def memory(eid, description, project="", created="2026-01-01", source="extraction"):
        return {"id": eid, "entity_type": "person", "subject": "Raj", "description": description,
                "aliases": "", "created_at": created, "source": source,
                "properties": json.dumps({"chat_project_id": project} if project else {})}

    entities = [
        memory("acme", "Raj signs off Acme's invoices.", "client-work", "2026-01-01"),
        memory("novel", "Raj signs off the novel's art.", "writing", "2026-01-02"),
        memory("general", "Raj signs off things.", "", "2026-01-03"),
        memory("acme2", "Raj signs off every Acme invoice.", "client-work", "2026-01-04"),
        # A document's memories go where the document goes, so in a project only its own are paired.
        memory("pears", "Raj buys the pears.", "", "2026-01-05", "document:in_orchard"),
        memory("pears2", "Raj buys every pear.", "", "2026-01-06", "document:in_orchard"),
        memory("apples", "Raj buys the apples.", "", "2026-01-07", "document:also_in_orchard"),
        memory("orchard chat", "Raj's fee is 400.", orchard, "2026-01-08"),
        memory("vans", "Raj buys the vans.", "", "2026-01-09", "document:in_no_project"),
        memory("vans2", "Raj buys every van.", "", "2026-01-10", "document:also_in_no_project"),
    ]

    def fake_semantic_search(text, top_k, threshold, stats=None, accept=None, calibrated_min=0.0):
        stats["mean"] = 0.5
        return [{**other, "score": 0.98} for other in filter(accept, entities) if other["description"] != text]

    monkeypatch.setattr(kg, "_entity_text", lambda entity: entity["description"])
    monkeypatch.setattr(kg, "semantic_search", fake_semantic_search)

    pairs = dream_cycle._find_pair_candidates(entities)

    # Every memory is close to every other; only those that will always stay together become a pair.
    assert {(older["id"], newer["id"]) for older, newer, _score in pairs} == {
        ("acme", "acme2"), ("pears", "pears2"), ("vans", "vans2")}


@pytest.fixture
def dream(tmp_path, monkeypatch, reload_for_data_dir):
    """Four memories, and a chat in Orchard, in Fleet and in no project that each say something about all four."""
    data = tmp_path / "row-bot-data"
    threads, projects, kg = reload_for_data_dir(
        data, "row_bot.threads", "row_bot.chat_projects", "row_bot.knowledge_graph")
    kg._skip_reindex = True
    (dream_cycle,) = reload_for_data_dir(data, "row_bot.dream_cycle")
    import row_bot.memory_extraction as extraction

    ids = {name: projects.create_project(name)["id"] for name in ("Orchard", "Fleet")}
    projects.link_documents(ids["Orchard"], ["in_orchard"])
    memories = {
        name: kg.save_entity("person", name, f"{name}.", source=source,
                             properties={"chat_project_id": ids[project]} if project else {})
        for name, source, project in (
            ("Mara", "document:in_orchard", ""), ("Omar", "extraction", "Orchard"),
            ("Fiona", "extraction", "Fleet"), ("Gita", "extraction", ""), ("Dora", "document:in_no_project", ""))}
    chats = {threads.create_thread(f"{name} chat", chat_project_id=ids.get(name, "")): name
             for name in ("Orchard", "Fleet", "none")}
    monkeypatch.setattr(extraction, "_get_thread_messages", lambda tid: [tid] if tid in chats else [])
    monkeypatch.setattr(extraction, "_format_conversation", lambda messages: (
        f"In {chats[messages[0]]}, " + " and ".join(memories) + " met."))
    return {"cycle": dream_cycle, "kg": kg, "projects": projects, "memories": memories, "ids": ids,
            "monkeypatch": monkeypatch}


def _read(dream):
    entities = list(dream["memories"].values())
    names = {entity["id"]: name for name, entity in dream["memories"].items()}
    found = dream["cycle"]._read_conversations(entities, set(names))
    return ({names[entity_id]: [text.split(",")[0] for text in texts] for entity_id, texts in found.mentions.items()},
            {frozenset(names[entity_id] for entity_id in pair): sorted(text.split(",")[0] for text in seen[1])
             for pair, seen in found.pairs.items()})


def test_a_chat_fills_in_and_links_only_memories_that_stay_where_the_chat_is(dream) -> None:
    mentions, pairs = _read(dream)

    # Mara's document can leave Orchard, so nothing a chat says is written into that memory.
    assert mentions == {"Omar": ["In Orchard"], "Fiona": ["In Fleet"], "Gita": ["In none"], "Dora": ["In none"]}
    everyone = ["In none"]
    assert pairs == {
        # What a project's chat says links only a memory its own chats taught.
        frozenset({"Omar", "Mara"}): ["In Orchard", "In none"],
        frozenset({"Omar", "Gita"}): ["In Orchard", "In none"],
        frozenset({"Omar", "Dora"}): ["In Orchard", "In none"],
        frozenset({"Fiona", "Gita"}): ["In Fleet", "In none"],
        frozenset({"Fiona", "Dora"}): ["In Fleet", "In none"],
        frozenset({"Mara", "Gita"}): everyone, frozenset({"Mara", "Dora"}): everyone,
        frozenset({"Gita", "Dora"}): everyone,
    }  # Never Fiona with Mara or Omar: they are two projects'.


@pytest.mark.parametrize("unreadable", ["document_projects", "projects_of_chats"])
def test_a_project_that_cant_be_read_is_never_no_project(dream, unreadable) -> None:
    def locked():
        raise OSError("database is locked")

    dream["monkeypatch"].setattr(dream["projects"], unreadable, locked)

    mentions, pairs = _read(dream)

    if unreadable == "projects_of_chats":
        assert (mentions, pairs) == ({}, {})
    else:  # Only the documents' memories can't be placed.
        assert set(mentions) == {"Omar", "Fiona", "Gita"}
        assert set(pairs) == {frozenset({"Omar", "Gita"}), frozenset({"Fiona", "Gita"})}


def test_a_general_memory_is_filled_in_without_the_names_only_a_project_knows(dream) -> None:
    kg, memories = dream["kg"], dream["memories"]
    kg.add_relation(memories["Gita"]["id"], memories["Omar"]["id"], "works_with")
    kg.add_relation(memories["Gita"]["id"], memories["Dora"]["id"], "knows")

    general = dream["cycle"]._enrich_prompt(memories["Gita"], ["Gita called."])
    own = dream["cycle"]._enrich_prompt(memories["Omar"], ["Omar called."])

    assert "Dora" in general and "Omar" not in general
    assert "Gita" in own
