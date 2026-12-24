"""Recalled N memories this turn (G2): a reply says how many saved memories its turn recalled, and lists them on request,
each as it is saved now; an incognito chat lists them too."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem


@pytest.fixture
def kg(service, tmp_path, reload_for_data_dir):
    [graph] = reload_for_data_dir(tmp_path / "data", "row_bot.knowledge_graph")
    graph._skip_reindex = True
    return graph


def _context(turn: str, *memories: dict):
    from row_bot import turn_context

    values = turn_context.TurnContextValues(
        now=datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc), memories=memories,
        recall_block=lambda shown: "Relevant memories:\n" + "\n".join(f"- {m['subject']}" for m in shown))
    return turn_context.build_message(turn_id=turn, values=values, baseline=turn_context.Baseline(),
                                      summary_marker="")


def _chat(*turns: tuple[str, tuple[dict, ...]], incognito: bool = False) -> str:
    """A chat with one turn per (reply id, recalled memories): the person's message, its turn context, the reply."""
    from langchain_core.messages import AIMessage, HumanMessage
    from row_bot import threads

    conversation = threads.create_thread("Dinner on Friday", seed_default_skills=False)
    messages = []
    for index, (reply, memories) in enumerate(turns):
        messages += [HumanMessage(id=f"ask-{index}", content="What should I cook for Sam?"),
                     *([_context(f"turn-{index}", *memories)] if memories else []),
                     AIMessage(id=reply, content="A mushroom and chestnut pie suits you both.")]
    assert threads.append_checkpoint_messages(conversation, messages)
    if incognito:
        threads.set_thread_incognito(conversation, True)
    return conversation


def _memory(entity: dict) -> dict:
    return {"id": entity["id"], "subject": entity["subject"], "content": entity["description"]}


def _rows(conversation: str) -> dict[str, dict]:
    from row_bot.runtime.checkpoint_reader import open_checkpoint

    with open_checkpoint(conversation) as reader:
        return {record["message_id"]: reader.public_row(record) for _index, record in reader.records()}


def _used(service, conversation: str, message_id: str):
    with _client(service) as client:
        _, headers = bootstrap(client)
        return client.get(f"/api/v1/conversations/{conversation}/used-memories", headers=headers,
                          params={"message_id": message_id})


def test_a_reply_lists_the_memories_its_turn_recalled_as_saved_now(service, kg):
    veg = kg.save_entity("preference", "Vegetarian", "Doesn't eat meat or fish.")
    sam = kg.save_entity("person", "Sam Rivera", "Alex's neighbour.")
    gone = kg.save_entity("fact", "Allergic to nuts", "Said once.")
    conversation = _chat(("reply-a", (_memory(veg), _memory(sam), _memory(gone))), ("reply-b", ()))
    kg.delete_entity(gone["id"])
    kg.update_entity(sam["id"], "Alex's neighbour, vegetarian too.", subject="Sam")

    rows = _rows(conversation)
    response = _used(service, conversation, "reply-a")

    assert rows["reply-a"]["used_memories"] == 3
    assert "used_memories" not in rows["reply-b"] and "used_memories" not in rows["ask-0"]
    assert response.status_code == 200, response.text
    assert response.json() == {"schema_version": 1, "message_id": "reply-a", "items": [
        {"memory_id": veg["id"], "subject": "Vegetarian", "entity_type": "preference", "status": "active",
         "saved": True},
        {"memory_id": sam["id"], "subject": "Sam", "entity_type": "person", "status": "active", "saved": True},
        {"memory_id": gone["id"], "subject": "", "entity_type": "", "status": "", "saved": False}]}
    assert _used(service, conversation, "reply-b").json()["items"] == []


def test_an_incognito_chat_shows_what_its_replies_used_from_its_own_record(service, kg):
    # Seeing what was used matters most there; the list comes from the chat's own turn record, not a shared log.
    veg = kg.save_entity("preference", "Vegetarian", "Doesn't eat meat or fish.")
    conversation = _chat(("reply-a", (_memory(veg),)), incognito=True)

    rows = _rows(conversation)
    response = _used(service, conversation, "reply-a")

    assert rows["reply-a"]["used_memories"] == 1
    assert response.status_code == 200, response.text
    assert [item["subject"] for item in response.json()["items"]] == ["Vegetarian"]


def test_only_a_reply_of_this_conversation_is_read(service, kg):
    veg = kg.save_entity("preference", "Vegetarian", "Doesn't eat meat or fish.")
    conversation = _chat(("reply-a", (_memory(veg),)))
    other = _chat(("reply-b", ()))

    for response in (_used(service, other, "reply-a"), _used(service, conversation, "ask-0"),
                     _used(service, "not-a-conversation", "reply-a")):
        assert response.status_code == 404, response.text


def test_a_memory_without_an_id_is_not_listed(service, kg):
    """A recalled memory keyed by a digest of its words has nothing to open."""
    veg = kg.save_entity("preference", "Vegetarian", "Doesn't eat meat or fish.")
    conversation = _chat(("reply-a", (_memory(veg), {"subject": "Loose note", "content": "No id."})))

    assert _rows(conversation)["reply-a"]["used_memories"] == 1
    assert [item["memory_id"] for item in _used(service, conversation, "reply-a").json()["items"]] == [veg["id"]]


def _mark(service, conversation: str, memory_id: str, *, undo: bool = False, message_id: str = "reply-a"):
    with _client(service) as client:
        _, headers = bootstrap(client)
        return client.post(f"/api/v1/conversations/{conversation}/used-memories/hold"
                           + ("/undo" if undo else ""), headers=headers,
                           json={"message_id": message_id, "memory_id": memory_id})


def _status(kg, memory_id: str) -> tuple[str, str]:
    import json

    props = json.loads(kg.get_entity(memory_id)["properties"] or "{}")
    return props.get("status", "active"), props.get("review_reason", "")


def test_hold_for_review_sends_the_memory_to_review_and_undo_puts_it_back_as_it_was(service, kg):
    import json

    veg = kg.save_entity("preference", "Vegetarian", "Doesn't eat meat or fish.", properties={"confidence": 0.9})
    before = json.loads(kg.get_entity(veg["id"])["properties"])
    conversation = _chat(("reply-a", (_memory(veg),)))

    marked = _mark(service, conversation, veg["id"])

    assert marked.status_code == 200, marked.text
    assert marked.json() == {"status": "held", "subject": "Vegetarian",
                             "message": "'Vegetarian' won't be recalled until you review it."}
    # It waits in Review with the reason. Recall skips it until then (test_memory_evolution.py).
    assert _status(kg, veg["id"]) == ("needs_review", "Marked in a chat")
    assert _used(service, conversation, "reply-a").json()["items"][0]["status"] == "needs_review"
    assert _mark(service, conversation, veg["id"]).json()["status"] == "already"

    undone = _mark(service, conversation, veg["id"], undo=True)

    assert undone.json() == {"status": "restored", "subject": "Vegetarian",
                             "message": "'Vegetarian' is back as it was."}
    assert json.loads(kg.get_entity(veg["id"])["properties"]) == before
    # Undo once: a second one has nothing held to put back.
    assert _mark(service, conversation, veg["id"], undo=True).json()["status"] == "unavailable"


def test_undo_leaves_a_memory_the_person_changed_since(service, kg):
    from row_bot import memory_evolution

    veg = kg.save_entity("preference", "Vegetarian", "Doesn't eat meat or fish.")
    conversation = _chat(("reply-a", (_memory(veg),)))
    assert _mark(service, conversation, veg["id"]).json()["status"] == "held"

    memory_evolution.set_status(veg["id"], "archived", reason="Archived from Knowledge UI", actor="manual")

    assert _mark(service, conversation, veg["id"], undo=True).json()["status"] == "unavailable"
    assert _status(kg, veg["id"])[0] == "archived"


def test_hold_for_review_holds_only_a_memory_that_reply_used(service, kg):
    veg = kg.save_entity("preference", "Vegetarian", "Doesn't eat meat or fish.")
    other = kg.save_entity("person", "Sam Rivera", "Alex's neighbour.")
    conversation = _chat(("reply-a", (_memory(veg),)), ("reply-b", ()))
    elsewhere = _chat(("reply-a", ()))

    for response in (_mark(service, conversation, other["id"]),
                     _mark(service, conversation, veg["id"], message_id="reply-b"),
                     _mark(service, conversation, veg["id"], message_id="ask-0"),
                     _mark(service, elsewhere, veg["id"]),
                     _mark(service, conversation, other["id"], undo=True)):
        assert response.status_code == 404, response.text
    assert _status(kg, veg["id"]) == ("active", "")
    assert _status(kg, other["id"]) == ("active", "")


def test_a_memory_deleted_since_says_so(service, kg):
    veg = kg.save_entity("preference", "Vegetarian", "Doesn't eat meat or fish.")
    conversation = _chat(("reply-a", (_memory(veg),)))
    kg.delete_entity(veg["id"])

    assert _mark(service, conversation, veg["id"]).json()["status"] == "gone"


def test_used_is_said_only_when_no_earlier_turn_recalled_any(service, kg):
    """A turn's record lists only what it newly recalled; what an earlier turn recalled may still be in view."""
    from row_bot.runtime.checkpoint_reader import open_checkpoint

    veg, sam = (kg.save_entity("fact", name, f"{name}.") for name in ("Vegetarian", "Sam Rivera"))
    chat = _chat(("plain", ()), ("reply-a", (_memory(veg),)), ("reply-b", (_memory(sam),)))
    loose = _chat(("reply-c", (_memory(veg), {"subject": "Loose note", "content": "No id."})))

    rows = _rows(chat)
    assert rows["reply-a"]["used_memories_all"] is True
    assert rows["reply-b"]["used_memories"] == 1 and "used_memories_all" not in rows["reply-b"]
    # A recalled memory that can't be listed makes the list incomplete too.
    assert "used_memories_all" not in _rows(loose)["reply-c"]
    # Read from its latest messages only, what came before isn't known.
    with open_checkpoint(chat) as reader:
        tail = {record["message_id"]: reader.public_row(record) for _index, record in reader.records(start=-3)}
    assert tail["reply-b"]["used_memories"] == 1 and "used_memories_all" not in tail["reply-b"]
