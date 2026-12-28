"""What Row-Bot knows about the person ("User") is one record that many chats and documents add to.

Nothing Row-Bot does by itself replaces its text, starts a second one under the person's name, or deletes it with
one of the chats, documents or saves that added to it.
"""
from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import pytest

from tests.fixtures.memory_stack import chat_turn

pytestmark = pytest.mark.subsystem

KNOWN = "The person grows beans on Mill Lane and is allergic to penicillin. They play the cello on Tuesdays."
FACT = "Works in London now."


@pytest.fixture
def stack(tmp_path, monkeypatch, reload_for_data_dir):
    kg, memory, evolution, extraction, reconcile, tool = reload_for_data_dir(
        tmp_path / "data", "row_bot.knowledge_graph", "row_bot.memory", "row_bot.memory_evolution",
        "row_bot.memory_extraction", "row_bot.memory_reconcile", "row_bot.tools.memory_tool")
    kg._skip_reindex = True
    monkeypatch.setattr(kg, "semantic_search", lambda *_args, **_kwargs: [])
    return SimpleNamespace(kg=kg, memory=memory, evolution=evolution, extraction=extraction, reconcile=reconcile,
                           tool=tool, monkeypatch=monkeypatch)


def _user(stack, text: str = KNOWN, aliases: str = "Alex", **fields) -> str:
    user = stack.kg.save_entity("person", "User", text, aliases=aliases, **fields)["id"]
    return user


def _learn(stack, subject: str, fact: str, action: str = "add", text: str = "", **fields):
    def invoke(prompt: str) -> str:
        user = stack.kg.find_by_subject(None, "User")
        return json.dumps({"decisions": [{"fact": 1, "action": action, "memory_id": user["id"] if user else "",
                                          "subject": "", "text": text}]})
    [outcome] = stack.reconcile.reconcile([stack.reconcile.NewMemory("person", subject, fact, **fields)], invoke=invoke)
    return outcome


def _people(stack) -> list[dict]:
    return [entity for entity in stack.kg.list_entities() if entity["entity_type"] == "person"]


@pytest.mark.parametrize("subject", ["User", "me", "Myself", "the user", "Alex", "ALEX"])
def test_a_fact_under_any_name_of_the_person_goes_into_their_one_record(stack, subject) -> None:
    user = _user(stack)

    outcome = _learn(stack, subject, FACT)

    [record] = _people(stack)
    assert record["id"] == user == outcome.entity_id
    assert KNOWN in record["description"] and FACT in record["description"]
    assert "Alex" in record["aliases"]


def test_a_friend_with_the_persons_name_keeps_their_own_memory(stack) -> None:
    user = _user(stack)
    friend = stack.kg.save_entity("person", "Alex", "A friend from the choir.")["id"]

    _learn(stack, "Alex", "Sings bass.")

    assert stack.kg.get_entity(user)["description"] == KNOWN
    assert stack.kg.get_entity(friend) is not None


@pytest.mark.parametrize("action", ["update", "supersede"])
def test_a_models_rewrite_that_leaves_out_what_the_record_said_adds_the_fact_instead(stack, action) -> None:
    user = _user(stack)

    _learn(stack, "User", FACT, action, FACT)

    record = stack.kg.get_entity(user)
    assert KNOWN in record["description"] and FACT in record["description"]
    assert json.loads(record["properties"]).get("status", "active") == "active"
    assert len(_people(stack)) == 1


def test_a_models_correction_of_a_few_words_is_taken(stack) -> None:
    user = _user(stack)

    _learn(stack, "User", "The person moved from Mill Lane to Bridge Street.", "update",
           KNOWN.replace("Mill Lane", "Bridge Street"))

    assert stack.kg.get_entity(user)["description"] == KNOWN.replace("Mill Lane", "Bridge Street")


def test_a_chat_that_learns_the_persons_name_keeps_the_record_and_its_other_names(stack) -> None:
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    user = _user(stack)
    shown = ToolMessage(json.dumps([{"id": user, "content": KNOWN}]), tool_call_id="s", name="search_memory")
    call = AIMessage("", tool_calls=[{"id": "s", "name": "search_memory", "args": {"query": "me"}}])
    with chat_turn(HumanMessage("Call me Sandy"), call, shown):
        said = stack.tool._update_memory(user, f"{KNOWN} Goes by Sandy.", subject="Sandy", aliases="Sands")

    record = stack.kg.get_entity(user)
    assert "updated successfully" in said
    assert record["subject"] == "User"
    assert [name.strip() for name in record["aliases"].split(",")] == ["Alex", "Sandy", "Sands"]


def test_a_record_the_person_renames_stays_the_one_record(stack) -> None:
    user = _user(stack, aliases="")
    stack.kg.update_entity(user, KNOWN, subject="Alex Reed", aliases="Lex")

    _learn(stack, "User", FACT)
    _learn(stack, "me", "Has a cat.")

    [record] = _people(stack)
    assert record["id"] == user and record["subject"] == "Alex Reed"
    assert all(said in record["description"] for said in (KNOWN, FACT, "Has a cat."))


def test_a_save_added_to_the_record_says_so(stack) -> None:
    _user(stack)

    def unavailable(*_args, **_kwargs):
        raise stack.reconcile.ReconcileUnavailable("no model")

    stack.monkeypatch.setattr(stack.reconcile, "plan", unavailable)
    with chat_turn():
        said = stack.tool._save_memory("person", "User", FACT)

    from row_bot.application.saved_memory_undo import read_saved_memory

    assert read_saved_memory(said).action != "added"  # Else the chat's Undo would delete the whole record.


@pytest.mark.parametrize("kind", ["chat", "document"])
def test_forgetting_the_chat_or_document_the_record_began_with_keeps_what_others_added(stack, kind) -> None:
    from row_bot.knowledge_views import source_selection

    where = ({"source": "live", "properties": {"source_thread_id": "a" * 12}} if kind == "chat"
             else {"source": "document:abc123"})
    user = _user(stack, **where)
    # As 5.5.2 wrote it: text added later, the first source still named.
    with sqlite3.connect(stack.kg.DB_PATH) as conn:
        conn.execute("UPDATE entities SET description=?, updated_at='2026-12-20T10:00:00' WHERE id=?",
                     (f"{KNOWN} {FACT}", user))
        conn.row_factory = sqlite3.Row
        chosen = source_selection(conn, kind, "a" * 12 if kind == "chat" else "abc123")

    assert user not in {row["id"] for row in chosen.entities}
    assert chosen.kept_elsewhere == 1  # The dialog says so before anything is forgotten.
    if kind == "document":
        assert stack.kg.delete_entities_by_source("document:abc123") == 0
        assert FACT in stack.kg.get_entity(user)["description"]


def test_a_record_only_one_document_wrote_still_goes_with_it(stack) -> None:
    user = _user(stack, source="document:abc123")

    assert stack.kg.delete_entities_by_source("document:abc123") == 1
    assert stack.kg.get_entity(user) is None


@pytest.mark.parametrize("began", ["google", "google:one", "document:abc123"])
def test_the_record_is_a_sources_only_while_all_of_it_is(stack, began) -> None:
    from row_bot import google_content

    source = google_content.MEMORY_SOURCE if began == "google" else began
    user = _user(stack, source=source)
    stack.kg.save_entity("person", "User", "Likes tea.", source=source)
    assert stack.kg.get_entity(user)["source"] == source

    stack.kg.save_entity("person", "User", FACT, source="live")
    stack.kg.save_entity("person", "User", "Likes jam.", source=source)

    assert stack.kg.get_entity(user)["source"] == "live"


def test_tidying_duplicates_never_drops_the_persons_words(stack) -> None:
    user = _user(stack)
    with sqlite3.connect(stack.kg.DB_PATH) as conn:  # Two of them, as an old profile can have.
        conn.execute("INSERT INTO entities SELECT 'second', entity_type, subject, 'Has a cat.', aliases, tags, "
                     "properties, source, created_at, updated_at FROM entities WHERE id=?", (user,))
    stack.monkeypatch.setattr(stack.kg, "semantic_search", lambda *_a, **_k: stack.kg.list_entities())

    assert stack.kg.consolidate_duplicates() == 0
    assert stack.kg.get_entity("second")["description"] == "Has a cat."


def test_a_status_change_never_puts_back_an_earlier_text(stack) -> None:
    user = _user(stack)
    read = stack.kg.get_entity
    before = read(user)
    stack.kg.update_entity(user, f"{KNOWN} {FACT}")
    stack.monkeypatch.setattr(stack.kg, "get_entity", lambda _id: before)

    stack.evolution._update_entity_properties(user, {"status": "active"})

    assert FACT in read(user)["description"]


@pytest.mark.parametrize("now, after, before, left", [
    ("A. B", "A. B", "A", "A"),
    ("A. B. C", "A. B", "A", "A. C"),
    ("A. B. C", "A. B", "", "C"),
    ("Mine now", "A. B", "A", None),
    ("A", "A. B", "A", "A"),
])
def test_an_undo_takes_back_its_own_words_only(stack, now, after, before, left) -> None:
    assert stack.evolution.text_undone(now, after, before) == left
