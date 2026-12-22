"""Row-Bot's turn context is for the model only: no reader of the conversation shows or reuses it.

The Agent keeps one ``<row_bot_turn_context>`` message per turn in the checkpoint, right after the
person's message (``row_bot.turn_context``). It is a HumanMessage, so every reader of history must
skip it: the transcript and its history pages, search, exports, memory extraction, the conversation
search tool, a child Agent's parent context, Chat Only, and the legacy projection.
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from tests.contracts.client_platform.test_headless_lifecycle import platform  # noqa: F401

pytestmark = pytest.mark.subsystem
SENTINEL = "zebracontext"


def _context(turn_id: str = "turn-1"):
    from row_bot import turn_context

    values = turn_context.TurnContextValues(
        now=datetime(2026, 10, 11, 9, 0, tzinfo=timezone.utc),
        fields=(turn_context.ContextField("state", f"Current state:\n- {SENTINEL} model"),),
        memories=({"id": "mem_z", "subject": "Notes", "description": f"{SENTINEL} memory"},),
        recall_block=lambda memories: "Relevant long-term memory:\n" + "\n".join(
            f"- {memory['description']}" for memory in memories),
    )
    return turn_context.build_message(turn_id=turn_id, values=values, baseline=turn_context.Baseline(),
                                      summary_marker="")


def _seed() -> list:
    from row_bot import threads

    messages = [HumanMessage(id="h1", content="Which notes did I keep?"), _context(),
                AIMessage(id="a1", content="They are in notes.txt.")]
    assert threads.append_checkpoint_messages("conversation-a", messages)
    return messages


def test_no_reader_of_the_conversation_shows_the_turn_context(platform):
    from row_bot import agent, agent_context, memory_extraction, threads
    from row_bot.application.conversation_actions import _export_markdown
    from row_bot.application.conversation_search import history_window, search
    from row_bot.message_projection import langchain_messages_to_ui_messages
    from row_bot.tools import conversation_search_tool

    seeded = _seed()
    assert SENTINEL in str(seeded[1].content)  # the model's copy says it

    rows = platform.transcript("conversation-a")["rows"]
    assert [row["role"] for row in rows] == ["user", "assistant"]
    assert SENTINEL not in str(rows)
    assert SENTINEL not in str(history_window(platform, "conversation-a"))

    hits = [item for item in search(platform, SENTINEL)["items"] if item.get("message_id")]
    assert hits == []
    assert [item["message_id"] for item in search(platform, "notes.txt")["items"] if item.get("message_id")] == ["a1"]

    exported = _export_markdown("conversation-a", "Notes", "", validate=lambda: None).decode("utf-8")
    assert "Which notes did I keep?" in exported and SENTINEL not in exported
    assert exported.count("## You") == 1

    extracted = memory_extraction._get_thread_messages("conversation-a")
    assert [item["role"] for item in extracted] == ["user", "assistant"]
    assert SENTINEL not in memory_extraction._format_conversation(extracted)

    assert SENTINEL not in str(conversation_search_tool._get_thread_messages("conversation-a"))

    parent = agent_context.load_parent_context("conversation-a")
    assert parent["message_count"] == 2
    assert SENTINEL not in parent["full"] and "User: Which notes did I keep?" in parent["full"]

    raw = threads.get_latest_checkpoint_messages("conversation-a")
    assert SENTINEL not in str(langchain_messages_to_ui_messages(raw))
    chat_only = agent._collect_chat_only_preparation_inputs("conversation-a", "And the old ones?")
    assert SENTINEL not in str([message.content for message in chat_only.complete_messages])
    assert agent._user_led_groups(tuple(raw)) == [(0, 3)]  # the context belongs to its message's group


def test_no_reader_shows_the_handover_that_wakes_a_chat_for_its_agent(platform, monkeypatch):
    """An agent that ends after the reply wakes its chat: the model's hand-over is no part of the answer."""
    from row_bot import agent, threads, wiki_vault
    from row_bot.application.conversation_actions import _export_markdown
    from row_bot.application.conversation_search import history_window, search
    from row_bot.projection.conversation import public_message
    from row_bot.tools import conversation_search_tool, wiki_tool

    assert threads.append_checkpoint_messages("conversation-a", [
        HumanMessage(id="h1", content="Ask an agent to check the notes."),
        AIMessage(id="a1", content="An agent is checking them.")])
    _config, woken = agent._new_agent_graph_input("", {"configurable": {
        "thread_event_context": f"{SENTINEL} Payload", "thread_event_new_turn": True, "generation_id": "g2",
        "thread_event_messages": [{"role": "assistant", "content": f"{SENTINEL} Payload"},
                                  {"role": "human", "content": "And the old ones too."}]}}, agent=object())
    assert threads.append_checkpoint_messages("conversation-a", [
        *woken["messages"], AIMessage(id="a2", content="The agent found three notes.")])
    assert SENTINEL in str(threads.get_latest_checkpoint_messages("conversation-a"))  # The model reads it.

    rows = platform.transcript("conversation-a")["rows"]
    assert SENTINEL not in str(rows)
    assert "The agent found three notes." in str(rows)
    assert "And the old ones too." in str(rows)  # What the person added meanwhile stays.
    assert SENTINEL not in str(history_window(platform, "conversation-a"))
    assert [item for item in search(platform, SENTINEL)["items"] if item.get("message_id")] == []
    assert SENTINEL not in _export_markdown("conversation-a", "Notes", "", validate=lambda: None).decode("utf-8")
    assert SENTINEL not in str(conversation_search_tool._get_thread_messages("conversation-a"))
    live = [public_message(message) for message in threads.get_latest_checkpoint_messages("conversation-a")]
    assert SENTINEL not in str(live) and "The agent found three notes." in str(live)

    saved: list = []
    monkeypatch.setattr(agent, "get_agent_graph", lambda: SimpleNamespace(get_state=lambda _config: SimpleNamespace(
        values={"messages": threads.get_latest_checkpoint_messages("conversation-a")})))
    monkeypatch.setattr(wiki_vault, "is_enabled", lambda: True)
    monkeypatch.setattr(wiki_vault, "export_conversation", lambda _id, messages, title: saved.extend(messages) or "n.md")
    current = agent._current_thread_id_var.set("conversation-a")
    try:
        assert wiki_tool._export_conversation("Notes") == "Conversation exported to: n.md"
    finally:
        agent._current_thread_id_var.reset(current)
    assert SENTINEL not in str(saved) and "The agent found three notes." in str(saved)


def test_removing_a_provisional_answer_keeps_the_turn_context_with_its_message(platform):
    from row_bot import threads, turn_context

    _seed()
    assert threads.remove_latest_checkpoint_ai_message("conversation-a", "They are in notes.txt.")
    remaining = threads.get_latest_checkpoint_messages("conversation-a")
    assert [message.id for message in remaining] == ["h1", f"{turn_context.MESSAGE_ID_PREFIX}turn-1"]
