"""The Dream Cycle never merges memories from two projects, or a project's with general memory (5.6 P5)."""

from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.subsystem


def test_only_memories_in_the_same_scope_are_paired(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    (kg,) = reload_for_data_dir(tmp_path / "row-bot-data", "row_bot.knowledge_graph")
    kg._skip_reindex = True
    (dream_cycle,) = reload_for_data_dir(tmp_path / "row-bot-data", "row_bot.dream_cycle")

    def memory(eid, description, project="", created="2026-01-01"):
        return {"id": eid, "entity_type": "person", "subject": "Raj", "description": description,
                "aliases": "", "created_at": created,
                "properties": json.dumps({"chat_project_id": project} if project else {})}

    entities = [
        memory("acme", "Raj signs off Acme's invoices.", "client-work", "2026-01-01"),
        memory("novel", "Raj signs off the novel's art.", "writing", "2026-01-02"),
        memory("general", "Raj signs off things.", "", "2026-01-03"),
        memory("acme2", "Raj signs off every Acme invoice.", "client-work", "2026-01-04"),
    ]

    def fake_semantic_search(text, top_k, threshold, stats=None):
        stats["mean"] = 0.5
        return [{**other, "score": 0.98} for other in entities if other["description"] != text]

    monkeypatch.setattr(kg, "_entity_text", lambda entity: entity["description"])
    monkeypatch.setattr(kg, "semantic_search", fake_semantic_search)

    pairs = dream_cycle._find_pair_candidates(entities)

    # Every memory is close to every other; only the two from the same project become a pair.
    assert [(older["id"], newer["id"]) for older, newer, _score in pairs] == [("acme", "acme2")]
