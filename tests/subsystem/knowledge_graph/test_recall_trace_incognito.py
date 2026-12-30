"""An incognito chat's recall never reaches the shared recall log (5.6 G2): Activity and a memory's uses would
tie the memories to that chat. The chat's own turn record still lists what its replies used."""
from __future__ import annotations

import json

import pytest

from row_bot import knowledge_views as views
from tests.fixtures.knowledge_graph import fresh_knowledge_graph

pytestmark = pytest.mark.subsystem


@pytest.fixture
def world(tmp_path, monkeypatch, reload_for_data_dir):
    kg = fresh_knowledge_graph(tmp_path, monkeypatch, reload_for_data_dir)
    from row_bot import memory_policy, threads

    data = tmp_path / "row-bot-data"
    monkeypatch.setattr(threads, "DB_PATH", str(data / "threads.db"))
    monkeypatch.setattr(threads, "_THREAD_UI_DIR", data / "thread_ui")
    monkeypatch.setattr(threads, "_MEDIA_DIR", data / "media")
    threads._ensure_thread_db()
    monkeypatch.setattr(memory_policy, "_RECALL_TRACE_FILE", data / "memory_recall_trace.json")
    return kg, memory_policy, threads, data / "memory_recall_trace.json"


def _recall(policy, thread_id: str, memory_id: str) -> None:
    policy.record_recall_trace(policy.MemoryRecallDecision(
        allowed=True, reason="matched", query="what do I eat", selected=[{"id": memory_id}], candidates_seen=1,
        trace={"thread_id": thread_id, "generation_id": "g1", "runtime_surface": "agent"}), block_chars=40)


def test_an_incognito_chats_recall_is_never_logged_and_never_listed_as_a_use(world):
    kg, policy, threads, log = world
    memory = kg.save_entity("preference", "Vegetarian", "Doesn't eat meat.")["id"]
    private = threads.create_thread("Private planning", seed_default_skills=False, incognito=True)
    ordinary = threads.create_thread("Dinner on Friday", seed_default_skills=False)

    _recall(policy, private, memory)

    assert not log.exists() or private not in log.read_text(encoding="utf-8")
    assert views.read_memory_provenance(memory).uses == ()

    _recall(policy, ordinary, memory)

    rows = json.loads(log.read_text(encoding="utf-8"))
    assert [row["thread_id"] for row in rows] == [ordinary]
    assert [use.conversation.id for use in views.read_memory_provenance(memory).uses] == [ordinary]


def test_the_app_log_never_names_what_an_incognito_chat_recalled(world, monkeypatch, caplog):
    from langchain_core.messages import HumanMessage

    from row_bot import agent

    kg, policy, threads, _log = world
    memory = kg.save_entity("preference", "Vegetarian", "Doesn't eat meat.")
    chats = {name: threads.create_thread(name, seed_default_skills=False, incognito=name == "Private")
             for name in ("Private", "Ordinary")}

    def recalled(_query, _recent, *, thread_id, **_settings):
        return policy.MemoryRecallDecision(
            allowed=True, reason="matched", query="q", selected=[dict(memory)], candidates_seen=1,
            trace={"thread_id": thread_id, "top_scores": [{"id": memory["id"], "subject": "Vegetarian"}]})

    monkeypatch.setattr(policy, "build_auto_recall", recalled)
    lines = {}
    for name, chat in chats.items():
        caplog.clear()
        token = agent._current_thread_id_var.set(chat)
        try:
            with caplog.at_level("INFO", logger="row_bot.agent"):
                selected, _block = agent._turn_recall([HumanMessage(content="What do I eat?")], 32_000)
        finally:
            agent._current_thread_id_var.reset(token)
        # Recall itself is the same in both chats.
        assert [found["id"] for found in selected] == [memory["id"]]
        [lines[name]] = [r.getMessage() for r in caplog.records if "auto-recall trace" in r.getMessage()]

    for private in (chats["Private"], memory["id"], "Vegetarian"):
        assert private not in lines["Private"]
    assert chats["Ordinary"] in lines["Ordinary"] and memory["id"] in lines["Ordinary"]


def test_a_chat_store_that_cant_be_read_logs_nothing(world, monkeypatch):
    kg, policy, threads, log = world
    memory = kg.save_entity("preference", "Vegetarian", "Doesn't eat meat.")["id"]

    def unreadable(_thread_id):
        raise OSError("locked")

    monkeypatch.setattr(threads, "incognito_state", unreadable)
    _recall(policy, "some-chat", memory)

    assert not log.exists()
