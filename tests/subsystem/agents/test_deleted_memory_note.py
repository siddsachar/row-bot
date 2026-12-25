"""What a chat is told once a memory it was shown is deleted: one line, once, after everything a provider caches.

The memories, the chats and the two ways to delete one are the real ones; only what recall finds is given.
"""
from __future__ import annotations

from langchain_core.messages import AIMessage
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph.message import add_messages
import pytest

from row_bot import turn_context
from tests.subsystem.agents.test_turn_context import Env, _sent

pytestmark = pytest.mark.subsystem

NOTE = turn_context.DELETED_NOTE
BACK = turn_context.DELETED_CLEARED


class Chat:
    """A chat in which every answer is the same, on the real knowledge graph."""

    def __init__(self, env: Env, kg, tools, threads, thread_id: str, surface: str) -> None:
        self.env, self.kg, self.tools, self.threads = env, kg, tools, threads
        self.thread_id, self.surface, self.state, self.turns = thread_id, surface, None, 0

    def remember(self, subject: str, content: str) -> dict:
        saved = self.kg.save_entity("fact", subject, content)
        self.env.memories = [{**saved, "score": 0.9}]
        return saved

    def turn(self, text: str = "And now?") -> list:
        """One turn of the chat: what its first model call sends."""
        self.turns += 1
        name = f"turn-{self.turns}"
        self.state = self.env.new_turn(self.state, text, name)
        self.env.agent._set_active_runtime_context(
            thread_id=self.thread_id, runtime_surface=self.surface, requested_runtime_mode="agent",
            selected_runtime_mode="agent", generation_id=name, approval_mode="approve", enabled_tool_names=("memory",),
            device_zone=None)
        update = self.env.agent._pre_model_trim(self.state, None)
        self.state["messages"] = [*add_messages(self.state["messages"], update["messages"]), AIMessage(content="As you say.")]
        self.env.memories = []
        return list(update["llm_input_messages"])

    def restart(self) -> None:
        """Only what the chat saved is still known."""
        saved = JsonPlusSerializer()
        self.state["messages"] = saved.loads_typed(saved.dumps_typed(self.state["messages"]))
        self.env.agent._TURN_CONTEXT_VALUES.clear()

    def delete(self, memory: dict, where: str) -> None:
        if where == "in Settings":
            from row_bot import knowledge_views

            seen = {memory["id"]: knowledge_views.read_saved_entity_detail(memory["id"]).revision}
            assert self.kg.delete_reviewed_entities(seen, validate=lambda: None)["deleted"] == [memory["id"]]
        else:
            other = self.threads.create_thread("Another", seed_default_skills=False)
            self.env.agent._set_active_runtime_context(thread_id=other, runtime_surface="normal_chat")
            assert "deleted" in self.tools._delete_memory(memory["id"])
        assert self.kg.get_entity(memory["id"]) is None


@pytest.fixture
def chat(tmp_path, monkeypatch, reload_for_data_dir):
    kg, threads, tools, agent, _activation = reload_for_data_dir(
        tmp_path / "data", "row_bot.knowledge_graph", "row_bot.threads", "row_bot.tools.memory_tool", "row_bot.agent",
        "row_bot.skills_activation")
    really = kg.still_saved
    monkeypatch.setattr(kg, "_skip_reindex", True)
    env = Env(agent, monkeypatch)
    monkeypatch.setattr(kg, "still_saved", really)

    def make(kind: str = "a chat") -> Chat:
        thread = threads.create_thread(kind, seed_default_skills=False, incognito=kind == "an incognito chat",
                                       thread_type="agent_child" if kind == "a helper" else "")
        return Chat(env, kg, tools, threads, thread, "agent_child" if kind == "a helper" else "normal_chat")

    return make


def said(messages: list, words: str = NOTE) -> int:
    return str([message.content for message in messages]).count(words)


@pytest.mark.parametrize("kind", ["a chat", "an incognito chat", "a helper"])
@pytest.mark.parametrize("where", ["in Settings", "in another chat"])
def test_the_note_comes_once_after_all_that_is_cached_and_never_names_the_memory(chat, where, kind):
    chat = chat(kind)
    boat = chat.remember("Zanzibarquux", "The zanzibarquux boat is kept in Rye.")
    other = chat.kg.save_entity("fact", "Car", "The car is blue.")
    before = chat.turn("Which boat is mine?")
    assert "zanzibarquux" in str(before).lower() and not said(before)

    chat.restart()
    chat.delete(boat, where)
    first = chat.turn()
    assert said(first) == 1 and NOTE in str(first[-1].content)  # With the turn's own message, the last one.
    assert first[0] == before[0]  # The system prompt is as it was.
    assert "zanzibarquux" not in str(first).lower() and "Rye" not in str(first)

    chat.restart()
    second = chat.turn()
    assert _sent(second)[:len(first)] == _sent(first)  # Sent again as it was, so it is cached from now on.
    assert said(second) == 1

    chat.delete(other, where)  # One this chat never showed.
    assert said(chat.turn()) == 1


def test_another_memory_deleted_later_is_told_too_and_an_undo_says_so(chat, monkeypatch):
    chat = chat()
    boat = chat.remember("Boat", "The boat is red.")
    chat.turn()
    car = chat.remember("Car", "The car is blue.")
    chat.turn()
    chat.delete(boat, "in Settings")
    chat.turn()
    chat.delete(car, "in Settings")
    assert said(chat.turn()) == 2 and said(chat.turn()) == 2

    monkeypatch.setattr(chat.kg, "still_saved", set)  # Both brought back.
    undone = chat.turn()
    assert said(undone, BACK) == 1 and said(chat.turn(), BACK) == 1


@pytest.mark.parametrize("deleted", ["before", "after"])
def test_after_a_compaction_the_note_is_there_once_and_still_names_nothing(chat, monkeypatch, deleted):
    chat = chat()
    boat = chat.remember("Zanzibarquux", "The zanzibarquux boat is kept in Rye.")
    chat.turn("Which boat is mine?")
    if deleted == "before":
        chat.delete(boat, "in Settings")
        chat.turn()
    summary = {"schema_version": 1, "mode": "agent", "boundary_message_count": len(chat.state["messages"]),
               "boundary_digest": "d" * 64, "summary": "## Current Goal\n- a boat"}
    monkeypatch.setattr("row_bot.threads.load_validated_summary_state",
                        lambda thread_id, mode, messages=None: dict(summary) if mode == "agent" else None)
    if deleted == "after":
        chat.delete(boat, "in Settings")
    sent = chat.turn()
    assert "<HISTORICAL_CONTEXT" in str(sent)
    assert said(sent) == 1 and "zanzibarquux" not in str(sent).lower()
    following = chat.turn()
    assert _sent(following)[:len(sent)] == _sent(sent) and said(following) == 1


def test_a_chat_with_no_deleted_memory_is_sent_byte_for_byte_what_it_was(chat, monkeypatch):
    """*render* is all a turn's text was made of before the note."""
    chat, plain = chat(), []
    build = turn_context.build_message

    def built(**options):
        message = build(**options)
        text, kept = turn_context.render(options["values"], options["baseline"])
        saved = message.additional_kwargs[turn_context.METADATA_KEY]
        plain.append(message.content == text and {**saved, **kept} == saved and "left_out" not in saved)
        return message

    monkeypatch.setattr(turn_context, "build_message", built)
    chat.remember("Boat", "The boat is red.")
    chat.turn("Which boat is mine?")
    chat.delete(chat.kg.save_entity("fact", "Car", "The car is blue."), "in Settings")
    chat.turn()
    chat.turn()
    assert plain == [True] * 3 and turn_context.DELETED_FIELD not in str(chat.state["messages"])
