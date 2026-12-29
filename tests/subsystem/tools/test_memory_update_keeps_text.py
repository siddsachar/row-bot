"""Correcting a memory in a chat never drops what the chat wasn't shown.

``update_memory`` replaces a memory's whole text, while recall shows the model a part of it, with emails and phone
numbers left out. So a chat may only rewrite text it was shown whole and that is still what the memory says.
"""
# ruff: noqa: F811 -- the shared fixture.
from __future__ import annotations

import json
import sqlite3

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from tests.fixtures.memory_stack import chat_turn, fresh_memory_stack
from tests.subsystem.knowledge_graph.test_project_document_memories import world  # noqa: F401

pytestmark = pytest.mark.subsystem

PHONE, EMAIL = "+44 20 7946 0958", "alice@example.com"
SHORT = f"Alice is a neighbour. Her phone is {PHONE}. Her birthday is on March 15."
LONG = (f"Alice is a neighbour who grows beans. Her phone is {PHONE} and her email is {EMAIL}. "
        + " ".join(f"She planted bed number {number} with a different kind of old bean this spring."
                   for number in range(12))
        + " Alice is allergic to penicillin. Her birthday is on March 15.")
PLAIN = "Alice grows beans. Her birthday is on March 15."
NOT_CHANGED = "Memory not changed yet: "


@pytest.fixture
def stack(tmp_path, monkeypatch, reload_for_data_dir):
    return fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)


def _alice(stack, text: str, **properties) -> str:
    return stack["kg"].save_entity("person", "Alice", text, properties=properties)["id"]


def _says(stack, memory_id: str) -> str:
    return stack["kg"].get_entity(memory_id)["description"]


def _recalled(stack, memory_id: str, query: str = "When is Alice's birthday?") -> HumanMessage:
    """The turn context a recall of this memory puts into a chat, as the agent writes it."""
    from datetime import datetime

    from row_bot import memory_policy, turn_context

    block = memory_policy.format_recall_block([stack["memory"].get_memory(memory_id)], query=query)
    return HumanMessage(content=f"{turn_context.OPEN_TAG}\n{block}\n{turn_context.CLOSE_TAG}", additional_kwargs={
        turn_context.METADATA_KEY: {"turn_id": "turn-1", "at": datetime.now().isoformat()}})


def _shown(stack, memory_id: str) -> str:
    """The text a model has of a memory from its recall."""
    from row_bot import memory_policy

    return memory_policy.recalled_text(_says(stack, memory_id), "When is Alice's birthday?")


@pytest.mark.parametrize("text", [LONG, SHORT], ids=["a long memory", "a phone number left out"])
def test_a_correction_made_from_a_recalled_part_loses_nothing_and_then_works(stack, text) -> None:
    alice = _alice(stack, text)
    turn = [HumanMessage("Alice's birthday is March 20."), _recalled(stack, alice)]
    rewritten = _shown(stack, alice).replace("March 15", "March 20")
    assert PHONE not in rewritten

    with chat_turn(*turn):
        refused = stack["memory_tool"]._update_memory(alice, rewritten)
    assert _says(stack, alice) == text
    assert refused.startswith(NOT_CHANGED) and refused.endswith(f"Content: {text}")
    assert stack["memory_evolution"].get_journal() == []

    with chat_turn(*turn, refused):
        done = stack["memory_tool"]._update_memory(alice, text.replace("March 15", "March 20"))
    assert done.startswith("Memory updated successfully")
    assert _says(stack, alice) == text.replace("March 15", "March 20")


def test_a_stand_in_for_a_phone_number_is_never_saved_even_once_the_text_was_shown(stack) -> None:
    alice = _alice(stack, SHORT)
    found = stack["memory_tool"]._search_memory("Alice")

    with chat_turn(found):
        refused = stack["memory_tool"]._update_memory(alice, "Alice is a neighbour. Her phone is [phone].")
        beside = stack["memory_tool"]._save_memory("person", "Alice Smith", "Her email is [email].")

    assert refused.startswith(NOT_CHANGED) and _says(stack, alice) == SHORT
    assert beside.startswith("Error: nothing was saved.") and len(stack["memory"].list_memories()) == 1
    # What the person wrote themselves is theirs to save.
    with chat_turn(HumanMessage("Write [phone] instead of her number."), found):
        assert stack["memory_tool"]._update_memory(alice, "Her phone is [phone].").startswith("Memory updated")


@pytest.mark.parametrize("how", ["recall", "search", "list", "save"])
def test_text_the_chat_was_shown_whole_is_corrected_at_once(stack, how) -> None:
    tool = stack["memory_tool"]
    if how == "save":
        with chat_turn("nothing yet"):
            shown = tool._save_memory("person", "Alice", PLAIN)
        alice = stack["memory"].find_by_subject("person", "Alice")["id"]
    else:
        alice = _alice(stack, PLAIN)
        shown = {"recall": lambda: _recalled(stack, alice), "search": lambda: tool._search_memory("Alice"),
                 "list": lambda: tool._list_memories("person")}[how]()

    with chat_turn(HumanMessage("Alice's birthday is March 20."), shown):
        assert tool._update_memory(alice, PLAIN.replace("15", "20")).startswith("Memory updated successfully")
    assert _says(stack, alice) == PLAIN.replace("15", "20")


def test_two_chats_at_once_never_undo_each_others_correction(stack) -> None:
    tool, alice = stack["memory_tool"], _alice(stack, PLAIN)
    first = second = tool._search_memory("Alice")

    with chat_turn(first, thread_id="chat-1"):
        assert tool._update_memory(alice, f"{PLAIN} She sails.").startswith("Memory updated successfully")
    with chat_turn(second, thread_id="chat-2"):
        refused = tool._update_memory(alice, PLAIN.replace("15", "20"))

    assert refused.startswith(NOT_CHANGED) and refused.endswith(f"Content: {PLAIN} She sails.")
    assert _says(stack, alice) == f"{PLAIN} She sails."


def test_what_one_chat_was_shown_never_counts_for_another(stack) -> None:
    tool, alice = stack["memory_tool"], _alice(stack, PLAIN)
    with chat_turn(tool._search_memory("Alice"), thread_id="chat-1"):
        pass
    with chat_turn(HumanMessage("Alice's birthday is March 20."), thread_id="chat-2"):
        assert tool._update_memory(alice, "Her birthday is on March 20.").startswith(NOT_CHANGED)
    assert _says(stack, alice) == PLAIN


def test_what_the_person_changed_in_knowledge_meanwhile_stays(stack) -> None:
    tool, alice = stack["memory_tool"], _alice(stack, PLAIN)
    found = tool._search_memory("Alice")
    edited = f"{PLAIN} She is allergic to penicillin."
    stack["kg"].update_entity(alice, edited)

    with chat_turn(found):
        assert tool._update_memory(alice, PLAIN.replace("15", "20")).startswith(NOT_CHANGED)
    assert _says(stack, alice) == edited


def test_an_edit_at_the_very_moment_of_the_write_stays(stack, monkeypatch) -> None:
    """Between the check and the write: the write itself compares."""
    tool, alice = stack["memory_tool"], _alice(stack, PLAIN)
    edited, write = f"{PLAIN} She is allergic to penicillin.", stack["memory"].update_memory

    def edited_first(memory_id, *args, **kwargs):
        monkeypatch.setattr(tool.memory_db, "update_memory", write)
        stack["kg"].update_entity(memory_id, edited)
        return write(memory_id, *args, **kwargs)

    monkeypatch.setattr(tool.memory_db, "update_memory", edited_first)
    with chat_turn(tool._search_memory("Alice")):
        refused = tool._update_memory(alice, PLAIN.replace("15", "20"))

    assert refused.startswith(NOT_CHANGED) and refused.endswith(f"Content: {edited}")
    assert _says(stack, alice) == edited


class _Scripted(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def _turn(stack, database, *messages, calls) -> list[str]:
    """One turn of a real chat whose model makes *calls*, kept in *database*: what each call answered."""
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.prebuilt import ToolNode, create_react_agent
    from row_bot import agent

    said = [AIMessage("", tool_calls=[{"name": name, "args": args, "id": f"{name}-{len(messages)}-{index}"}])
            for index, (name, args) in enumerate(calls)]
    tools = stack["memory_tool"].MemoryTool().as_langchain_tools()
    connection = sqlite3.connect(database, check_same_thread=False)
    try:
        graph = create_react_agent(
            _Scripted(responses=[*said, AIMessage("Done.")]),
            ToolNode(tools, wrap_tool_call=agent._wrap_platform_tool_call), checkpointer=SqliteSaver(connection))
        config = {"configurable": {"thread_id": "chat"}}
        before = len(graph.get_state(config).values.get("messages", []))
        final = graph.invoke({"messages": list(messages)}, config)["messages"]
    finally:
        connection.close()
    return [message.content for message in final[before:] if isinstance(message, ToolMessage)]


@pytest.mark.parametrize("read_by", ["recall", "search"])
def test_after_a_restart_the_chat_itself_says_what_it_was_shown(
        read_by, tmp_path, monkeypatch, reload_for_data_dir) -> None:
    """Nothing about it lives in the process: a recall still counts; a search is asked for again, losing nothing."""
    stack, database = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir), tmp_path / "chat.db"
    alice = _alice(stack, PLAIN)
    question = [HumanMessage("Who is Alice?"), *([_recalled(stack, alice)] if read_by == "recall" else [])]
    _turn(stack, database, *question, calls=[("search_memory", {"query": "Alice"})] if read_by == "search" else [])

    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    corrected = PLAIN.replace("15", "20")
    update = ("update_memory", {"memory_id": alice, "content": corrected})
    answers = _turn(stack, database, HumanMessage("Her birthday is March 20."), calls=[update, update])

    if read_by == "search":
        assert answers[0].startswith(NOT_CHANGED) and answers[0].endswith(f"Content: {PLAIN}")
    assert answers[-1].startswith("Memory updated successfully")
    assert _says(stack, alice) == corrected


def test_after_a_restart_an_edit_made_meanwhile_stays(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    stack, database = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir), tmp_path / "chat.db"
    alice = _alice(stack, PLAIN)
    _turn(stack, database, HumanMessage("Who is Alice?"), _recalled(stack, alice), calls=[])

    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    edited = f"{PLAIN} She is allergic to penicillin."
    stack["kg"].update_entity(alice, edited)
    [answer] = _turn(stack, database, HumanMessage("Her birthday is March 20."),
                     calls=[("update_memory", {"memory_id": alice, "content": PLAIN.replace("15", "20")})])

    assert answer.startswith(NOT_CHANGED) and answer.endswith(f"Content: {edited}")
    assert _says(stack, alice) == edited


# ── Who may read and change it ───────────────────────────────────────────────

def test_a_refusal_never_shows_or_changes_another_projects_memory(world) -> None:
    import row_bot.tool_outputs as tool_outputs

    kg, tool = world["kg"], world["tool"]
    mara = kg.save_entity("person", "Mara", "Mara prunes the pear trees.", source="extraction",
                          properties={"chat_project_id": world["Orchard"]})
    chat = {"name": "Fleet"}
    world["monkeypatch"].setattr(tool_outputs, "current_thread_id", lambda: world["chats"][chat["name"]])

    # Even a chat that has its id and its text from before.
    with chat_turn(f"ID: {mara['id']}\nSubject: Mara\nContent: Mara prunes the pear trees."):
        elsewhere = tool._update_memory(mara["id"], "Mara left.")
    assert "not found" in elsewhere and "pear" not in elsewhere and "Mara" not in elsewhere
    assert kg.get_entity(mara["id"])["description"] == "Mara prunes the pear trees."

    # Nor a chat whose project can't be read just now.
    project_of = tool.project_memory.chat_project
    world["monkeypatch"].setattr(tool.project_memory, "chat_project", lambda _chat: None)
    assert "pear" not in tool._update_memory(mara["id"], "Mara left.")
    world["monkeypatch"].setattr(tool.project_memory, "chat_project", project_of)

    for chat["name"] in ("Orchard", "none"):  # Where a search shows it.
        assert "pear" in tool._search_memory("Mara")
        assert tool._update_memory(mara["id"], "Mara left.").endswith("Content: Mara prunes the pear trees.")


# ── Who changed it, and what the person decided ──────────────────────────────

def test_a_chats_change_is_journalled_as_the_chats_and_never_as_edited_by_the_person(stack) -> None:
    alice = _alice(stack, PLAIN, source_context={"actor": "extraction"}, last_user_modified_at="2026-01-01T00:00:00")

    with chat_turn(stack["memory_tool"]._search_memory("Alice")):
        stack["memory_tool"]._update_memory(alice, PLAIN.replace("15", "20"))

    [entry] = stack["memory_evolution"].get_journal()
    assert (entry["action"], entry["actor"], entry["reason"]) == ("changed_in_chat", "chat", "memory_tool_update")
    properties = json.loads(stack["kg"].get_entity(alice)["properties"])
    assert properties["source_context"] == {"actor": "extraction"}  # Where it came from hasn't changed.
    assert properties["last_user_modified_at"] == "2026-01-01T00:00:00"


@pytest.mark.parametrize(("properties", "status"), [
    ({"status": "archived"}, "archived"),
    ({"status": "needs_review", "review_reason": "Marked in a chat"}, "needs_review"),
    ({"status": "needs_review", "review_reason": "The new fact says otherwise"}, "active"),
])
def test_a_correction_keeps_what_the_person_decided_and_settles_row_bots_own_doubt(stack, properties, status) -> None:
    alice = _alice(stack, PLAIN)
    shown = stack["memory_tool"]._search_memory("Alice")  # Read whole before it was put away or held.
    stack["kg"].update_entity(alice, None, properties=properties)

    with chat_turn(shown):
        answer = stack["memory_tool"]._update_memory(alice, PLAIN.replace("15", "20"))

    saved = json.loads(stack["kg"].get_entity(alice)["properties"])
    assert saved["status"] == status and ("review_reason" in saved) is (status == "needs_review")
    assert ("until the person" in answer) is (status != "active")  # It says that nothing recalls it yet.


def test_a_refusal_is_a_quiet_line_for_the_person_and_not_a_failure(stack) -> None:
    from row_bot.application.conversation_traces import specialize_tool_result

    alice = _alice(stack, PLAIN)
    refused = stack["memory_tool"]._update_memory(alice, "Alice.")
    chip = specialize_tool_result({"name": "update_memory", "content": refused})
    assert chip is not None and chip.kind == "request_corrected"
