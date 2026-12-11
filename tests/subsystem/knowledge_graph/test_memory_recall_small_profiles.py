"""A new person's first memories are recalled by meaning (R10, 5.5 real-app test, 11 Dec 2026).

On a fresh profile a saved "I only travel by train" was never recalled: a memory's meaning score was measured
against the query's mean similarity to all memories, its own included, so with one memory it scored nothing and
with a few its own score pulled the bar up. And two memories saved in one turn left the search index waiting for
the next repair, hours later, so recall matched words only. These tests run the real index with a small
deterministic embedding model: texts that share words are close, other texts sit at one unrelated level.
"""

from __future__ import annotations

import hashlib
import re

import pytest

pytestmark = pytest.mark.subsystem

_DIMENSION = 64
_FILLER = {"a", "an", "and", "by", "for", "i", "in", "is", "me", "my", "of", "on", "the", "to", "user", "s", "with"}


def _words(text: str) -> list[str]:
    return [word for word in re.findall(r"[a-z]+", text.lower()) if word not in _FILLER]


def _vector(text: str) -> list[float]:
    vector = [0.0] * _DIMENSION
    vector[0] = 1.5  # Every text shares this much: the level an unrelated memory scores at.
    for word in _words(text):
        vector[1 + int(hashlib.sha256(word.encode()).hexdigest(), 16) % (_DIMENSION - 1)] += 1.0
    return vector


class WordEmbedding:
    def __init__(self):
        self.during_embedding = None

    def embed_documents(self, texts):
        if self.during_embedding is not None:
            action, self.during_embedding = self.during_embedding, None
            action()
        return [_vector(text) for text in texts]

    def embed_query(self, text):
        return _vector(text)


@pytest.fixture
def recall_stack(tmp_path, monkeypatch, reload_for_data_dir):
    from row_bot import embedding_config, wiki_vault

    (kg,) = reload_for_data_dir(tmp_path / "data", "row_bot.knowledge_graph")
    (policy,) = reload_for_data_dir(tmp_path / "data", "row_bot.memory_policy")
    embedding = WordEmbedding()
    fingerprint = {"version": 1, "provider": "fake", "model": "words-v1", "dimension": _DIMENSION, "normalize": True}
    monkeypatch.setattr(embedding_config, "get_embedding_config", lambda: {"batch_size": 32})
    monkeypatch.setattr(embedding_config, "active_embedding_metadata", lambda *_a, **_kw: dict(fingerprint))
    monkeypatch.setattr(kg, "_get_embedding_model", lambda **_kw: embedding)
    monkeypatch.setattr(kg, "_skip_reindex", False)
    monkeypatch.setattr(wiki_vault, "is_enabled", lambda: False)
    return kg, policy, embedding


def _recall(policy, latest: str):
    return policy.build_auto_recall(latest, [], runtime_surface="agent", context_window=200_000)


def _save_then_index(kg, memories) -> None:
    """Save several memories and index them once, as a batch does."""
    kg._skip_reindex = True
    try:
        for memory in memories:
            kg.save_entity(*memory)
    finally:
        kg._skip_reindex = False
    kg.rebuild_index()


def _train(kg):
    return kg.save_entity("preference", "Train-only travel", "The user does not fly; they only travel by train.")


_OTHERS = [
    ("person", "Sister in Leeds", "The user's sister Priya lives in Leeds."),
    ("fact", "Peanut allergy", "The user is allergic to peanuts."),
    ("preference", "Dark theme", "The user prefers dark theme in apps."),
]


def test_a_single_saved_preference_is_recalled_when_a_request_touches_it(recall_stack):
    kg, policy, _embedding = recall_stack
    train = _train(kg)

    decision = _recall(policy, "Plan my travel to Edinburgh by train next Friday")

    assert [memory["id"] for memory in decision.selected] == [train["id"]]
    assert decision.trace["semantic_status"] == "used"


def test_a_single_unrelated_memory_is_not_recalled(recall_stack):
    kg, policy, _embedding = recall_stack
    _train(kg)

    for request in ("Write a short poem about the sea", "What is seventeen times twenty three?"):
        decision = _recall(policy, request)
        assert decision.selected == [], request


def test_with_a_few_memories_the_relevant_one_is_recalled(recall_stack):
    kg, policy, _embedding = recall_stack
    train = _train(kg)
    _save_then_index(kg, _OTHERS)

    decision = _recall(policy, "Plan my travel to Edinburgh by train next Friday")

    assert [memory["id"] for memory in decision.selected] == [train["id"]]


def test_a_large_profile_is_measured_against_its_mean_as_before(recall_stack):
    kg, policy, _embedding = recall_stack
    train = _train(kg)
    _save_then_index(kg, [("fact", f"Note {number}", f"Synthetic note number {number} about item{number} and thing{number}.")
                          for number in range(kg.SMALL_PROFILE_MEMORIES)])

    decision = _recall(policy, "Plan my travel to Edinburgh by train next Friday")

    assert [memory["id"] for memory in decision.selected] == [train["id"]]
    assert "semantic_baseline" not in decision.trace
    mean = decision.trace["semantic_mean"]
    raw = decision.selected[0]["semantic_score"]
    expected = policy.SEMANTIC_CALIBRATED_SCALE * (raw - mean) / (1.0 - mean)
    assert decision.selected[0]["policy_debug"]["semantic"] == pytest.approx(min(1.0, expected), abs=1e-3)


def test_two_memories_saved_in_one_turn_leave_the_index_ready_for_the_next_recall(recall_stack, caplog):
    kg, policy, embedding = recall_stack
    kg.save_entity("preference", "Dark theme", "The user prefers dark theme in apps.")
    # The second save lands while the first one's vectors are being built, as parallel saves in one turn do.
    embedding.during_embedding = lambda: kg.save_entity("fact", "Peanut allergy", "The user is allergic to peanuts.")

    train = _train(kg)

    assert "update deferred" not in caplog.text
    decision = _recall(policy, "Plan my travel to Edinburgh by train next Friday")
    assert decision.trace["semantic_status"] == "used"
    assert [memory["id"] for memory in decision.selected] == [train["id"]]
    allergy = _recall(policy, "Is this snack safe? It is full of peanuts and I am allergic")
    assert [memory["subject"] for memory in allergy.selected] == ["Peanut allergy"]


def test_with_nothing_stored_recall_still_stops_before_searching(recall_stack):
    _kg, policy, embedding = recall_stack
    embedding.embed_query = embedding.embed_documents = None  # Any embedding call would fail the test.

    decision = _recall(policy, "Find me the cheapest flight to Edinburgh")

    assert (decision.allowed, decision.reason, decision.candidates_seen) == (False, "no_memories", 0)
