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

    def fake_semantic_search(text, top_k, threshold, stats=None):
        stats["mean"] = 0.5
        return [{**other, "score": 0.98} for other in entities if other["description"] != text]

    monkeypatch.setattr(kg, "_entity_text", lambda entity: entity["description"])
    monkeypatch.setattr(kg, "semantic_search", fake_semantic_search)

    pairs = dream_cycle._find_pair_candidates(entities)

    # Every memory is close to every other; only those that will always stay together become a pair.
    assert {(older["id"], newer["id"]) for older, newer, _score in pairs} == {
        ("acme", "acme2"), ("pears", "pears2"), ("vans", "vans2")}
