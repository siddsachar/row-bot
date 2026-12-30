"""Forgetting a chat or a document takes only what it alone taught (U122): a memory that was there before, or that
something else is in too, stays and is named; and nothing stays hidden behind a memory that was forgotten.

Destructive, so these run in the pull request lane, over the real functions of each way a memory changes. Only the
model's decision is given.
"""
from __future__ import annotations

from contextlib import closing
import json

from langchain_core.messages import HumanMessage
import pytest

from row_bot import knowledge_views, memory_reconcile, unasked_changes
from tests.fixtures.memory_stack import chat_turn, fresh_memory_stack

pytestmark = pytest.mark.subsystem

SISTER = "Mira is my sister. She is allergic to nuts and lives in Oslo."
FULLER = "Mira is my sister and a nurse. She is allergic to nuts and lives in Oslo."


@pytest.fixture
def stack(tmp_path, monkeypatch, reload_for_data_dir):
    monkeypatch.setattr(unasked_changes, "_PUT", {})
    return fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)


def by_hand(stack, text: str = SISTER, **properties) -> str:
    """A memory as Knowledge › New memory saves it."""
    return stack["kg"].save_entity("person", "Mira", text, source="live", properties={
        "source_context": {"surface": "knowledge_client", "action": "create", "actor": "manual"}, **properties})["id"]


def heard(stack, chat: str, text: str, decision: dict | None = None, subject: str = "Mira") -> None:
    """The reading of a chat in the background learns this."""
    def invoke(_prompt: str) -> str:
        assert decision is not None, "no decision was expected"
        return json.dumps({"decisions": [{"fact": 1, **decision}]})

    stack["memory_extraction"]._reconcile_entities(
        [{"category": "person", "subject": subject, "content": text}], "extraction",
        {"kind": "thread", "thread_id": chat, "thread_name": f"Chat {chat}"} if chat else None, invoke=invoke)


def save_tool(stack, chat: str, memory_id: str, monkeypatch) -> None:
    monkeypatch.setattr(memory_reconcile, "_decide", lambda batch, **_how: {
        1: {"fact": 1, "action": "update", "memory_id": memory_id, "text": FULLER}})
    with chat_turn(HumanMessage("Remember that Mira is a nurse."), thread_id=chat):
        answer = stack["memory_tool"]._save_memory("person", "Mira", "Mira is a nurse.")
    assert answer.startswith("Memory updated"), answer


def update_tool(stack, chat: str, memory_id: str, _monkeypatch) -> None:
    with chat_turn(HumanMessage("Mira is a nurse now."), stack["memory_tool"]._list_memories(), thread_id=chat):
        answer = stack["memory_tool"]._update_memory(memory_id, FULLER)
    assert answer.startswith("Memory updated"), answer


def background(stack, chat: str, memory_id: str, _monkeypatch) -> None:
    heard(stack, chat, "Mira is a nurse.", {"action": "update", "memory_id": memory_id, "text": FULLER})


WAYS = pytest.mark.parametrize("way", [save_tool, update_tool, background])


def selection(stack, kind: str, source_id: str):
    with closing(stack["kg"]._get_conn()) as conn:
        return knowledge_views.source_selection(conn, kind, source_id)


def names(rows) -> list[str]:
    return [row["subject"] for row in rows]


def forget(stack, kind: str, source_id: str, hold: str = "a") -> None:
    stack["kg"].forget_reviewed_source(kind, source_id, selection_revision=selection(stack, kind, source_id).revision,
                                       hold_id=hold * 32, validate=lambda: None)


def props(stack, memory_id: str) -> dict:
    return json.loads(stack["kg"].get_entity(memory_id)["properties"])


@WAYS
def test_a_memory_written_by_hand_stays_when_a_chat_that_added_to_it_is_forgotten(stack, monkeypatch, way) -> None:
    mira = by_hand(stack)
    way(stack, "chat-a", mira, monkeypatch)

    found = selection(stack, "chat", "chat-a")
    assert found.entities == () and names(found.kept) == ["Mira"]
    assert "source_thread_id" not in props(stack, mira)
    forget(stack, "chat", "chat-a")
    assert stack["kg"].get_entity(mira)["description"] == FULLER


@WAYS
def test_a_memory_stays_with_the_chat_it_was_first_learned_in(stack, monkeypatch, way) -> None:
    heard(stack, "chat-first", SISTER)
    mira = stack["kg"].find_by_subject(None, "Mira")["id"]
    assert names(selection(stack, "chat", "chat-first").entities) == ["Mira"]
    way(stack, "chat-later", mira, monkeypatch)

    for chat in ("chat-first", "chat-later"):
        found = selection(stack, "chat", chat)
        assert found.entities == () and names(found.kept) == ["Mira"], chat
    assert props(stack, mira)["source_thread_id"] == "chat-first"
    forget(stack, "chat", "chat-later")
    assert stack["kg"].get_entity(mira) is not None


@WAYS
def test_a_chat_that_changes_its_own_memory_still_takes_it_along(stack, monkeypatch, way) -> None:
    heard(stack, "chat-a", SISTER)
    mira = stack["kg"].find_by_subject(None, "Mira")["id"]
    way(stack, "chat-a", mira, monkeypatch)

    assert names(selection(stack, "chat", "chat-a").entities) == ["Mira"]
    forget(stack, "chat", "chat-a")
    assert stack["kg"].get_entity(mira) is None
    stack["kg"].bring_back_forgotten("a" * 32, validate=lambda: None)
    assert stack["kg"].get_entity(mira)["description"] == FULLER


def test_an_incognito_chat_is_never_named_on_what_it_changed(stack, monkeypatch) -> None:
    heard(stack, "chat-a", SISTER)
    mira = stack["kg"].find_by_subject(None, "Mira")["id"]
    monkeypatch.setattr(stack["memory_tool"], "_saved_in_chat", lambda: "")  # As for a chat in incognito.
    monkeypatch.setattr(stack["memory_tool"], "_note_unasked", lambda *_args, **_kwargs: None)
    update_tool(stack, "chat-private", mira, monkeypatch)

    assert "chat-private" not in stack["kg"].get_entity(mira)["properties"]
    assert names(selection(stack, "chat", "chat-a").kept) == ["Mira"]


def test_the_persons_own_edit_stays_when_the_chat_is_forgotten(stack) -> None:
    heard(stack, "chat-a", "Mira is a nurse.")
    mira = stack["kg"].find_by_subject(None, "Mira")
    stack["kg"].update_entity(mira["id"], FULLER)
    assert names(selection(stack, "chat", "chat-a").kept) == ["Mira"]


@pytest.mark.parametrize("chat_label", ["source_thread_id", "source_context"])
def test_wrong_labels_from_before_never_delete_a_memory(stack, chat_label) -> None:
    """5.5.2 and the first 5.6 builds put the last chat's label on a memory and kept no list."""
    label = {"source_thread_id": "chat-a"} if chat_label == "source_thread_id" else {}
    context = {"kind": "thread", "thread_id": "chat-a", "actor": "extraction"}
    kg = stack["kg"]
    changed = by_hand(stack, FULLER)
    untouched = kg.save_entity("fact", "Rent", "Rent is due on the first.", source="extraction")["id"]
    with closing(kg._get_conn()) as conn:
        conn.execute("UPDATE entities SET properties=?, updated_at='2026-11-02T10:00:00' WHERE id=?",
                     (json.dumps({**label, "source_context": context}), changed))
        conn.execute("UPDATE entities SET properties=?, updated_at=created_at WHERE id=?",
                     (json.dumps({"source_thread_id": "chat-a", "source_context": context}), untouched))
        conn.commit()

    found = selection(stack, "chat", "chat-a")
    assert names(found.entities) == ["Rent"] and names(found.kept) == ["Mira"]
    forget(stack, "chat", "chat-a")
    assert kg.get_entity(changed) is not None and kg.get_entity(untouched) is None


def test_a_memory_from_before_is_still_its_chats_after_a_change_that_leaves_its_words(stack) -> None:
    from row_bot import memory_evolution

    kg = stack["kg"]
    ids = [kg.save_entity("fact", subject, f"{subject} is due.", source="extraction")["id"]
           for subject in ("Rent", "Old rent", "Tax")]
    with closing(kg._get_conn()) as conn:
        conn.execute("UPDATE entities SET properties=?, updated_at=created_at", (json.dumps({"source_thread_id": "chat-a"}),))
        conn.commit()
    memory_evolution.mark_superseded(ids[1], ids[0], reason="A newer statement replaces it")
    kg.update_entity(ids[2], None, properties={**props(stack, ids[2]), "status": "archived"})

    assert {row["id"] for row in selection(stack, "chat", "chat-a").entities} == set(ids)


def test_a_change_made_before_memories_kept_their_sources_is_named_by_its_line(stack) -> None:
    kg = stack["kg"]
    mira = by_hand(stack)
    with chat_turn(HumanMessage("Mira is a nurse now."), stack["memory_tool"]._list_memories(), thread_id="chat-a"):
        from row_bot.agent_budget import counted_tool_call

        counted_tool_call("call-a", stack["memory_tool"]._update_memory)(mira, "Mira is my sister and a nurse. Lives in Oslo.")
    with closing(kg._get_conn()) as conn:  # As 5.6's first builds left it.
        conn.execute("UPDATE entities SET properties=? WHERE id=?",
                     (json.dumps({k: v for k, v in props(stack, mira).items() if k != "learned_from"}), mira))
        conn.commit()

    found = selection(stack, "chat", "chat-a")
    assert names(found.kept) == ["Mira"] and found.put_back == {mira}
    other = selection(stack, "chat", "chat-b")
    assert other.kept == () and other.put_back == frozenset()


def test_a_chat_named_in_a_chat_that_never_changed_the_memory_forgets_nothing(stack, monkeypatch) -> None:
    update_tool(stack, "chat-a", by_hand(stack), monkeypatch)
    found = selection(stack, "chat", "chat")
    assert found.entities == () and found.kept == ()


# ── Duplicates folded together (the Dream Cycle, Review memory) ──


def test_folding_duplicates_keeps_every_source_of_both(stack) -> None:
    from row_bot import dream_cycle

    kg = stack["kg"]
    heard(stack, "chat-a", "Mira is a nurse in Oslo.")
    survivor = kg.find_by_subject(None, "Mira")
    hand = kg.save_entity("person", "Mira Berg", SISTER, source="live")
    dream_cycle.merge_into(survivor, hand, f"{SISTER} Mira is a nurse in Oslo.")

    assert kg.get_entity(hand["id"]) is None
    found = selection(stack, "chat", "chat-a")
    assert found.entities == () and names(found.kept) == ["Mira"]


def test_two_memories_of_one_chat_folded_together_still_go_with_it(stack) -> None:
    from row_bot import dream_cycle

    kg = stack["kg"]
    heard(stack, "chat-a", "Mira is a nurse in Oslo.")
    heard(stack, "chat-a", "Mira Berg plays the violin.", subject="Mira Berg")
    dream_cycle.merge_into(kg.find_by_subject(None, "Mira"), kg.find_by_subject(None, "Mira Berg"),
                           "Mira is a nurse in Oslo. Mira Berg plays the violin.")
    assert names(selection(stack, "chat", "chat-a").entities) == ["Mira"]


def test_a_google_memory_with_one_written_by_hand_in_it_stays_when_google_goes(stack) -> None:
    from row_bot import dream_cycle, google_content

    kg = stack["kg"]
    from_mail = kg.save_entity("person", "Mira", "Mira is a nurse in Oslo.", source="google")
    alone = kg.save_entity("event", "Flight", "Lands at nine.", source="google")
    hand = kg.save_entity("person", "Mira Berg", SISTER, source="live")
    assert dream_cycle.merge_into(from_mail, hand, f"{SISTER} Mira is a nurse in Oslo.") is not None
    google_content._forget_memories()

    assert kg.get_entity(alone["id"]) is None
    assert SISTER in kg.get_entity(from_mail["id"])["description"]


# ── Documents ──


def _document_reads(stack, name: str, text: str, subject: str = "Mira") -> None:
    stack["memory_extraction"]._dedup_and_save(
        [{"category": "person", "subject": subject, "content": text}], source=f"document:{name}",
        source_context={"kind": "document", "document_id": name, "display_name": name})


def test_a_document_never_takes_over_a_memory_written_by_hand(stack) -> None:
    kg = stack["kg"]
    mira = by_hand(stack)
    _document_reads(stack, "cv.pdf", "Mira is a nurse in Oslo and speaks Norwegian.")
    kg.delete_entities_by_source("document:cv.pdf")
    kept = kg.get_entity(mira)
    assert kept["description"] == SISTER and kept["source"] == "live"


def test_a_memory_two_documents_taught_is_named_for_both(stack) -> None:
    kg = stack["kg"]
    _document_reads(stack, "cv.pdf", "Mira is a nurse in Oslo.")
    _document_reads(stack, "letter.pdf", "Mira is a nurse in Oslo, and she plays the violin.")
    assert [row["subject"] for row in kg.list_entities()] == ["Mira"]
    for name in ("cv.pdf", "letter.pdf"):
        found = selection(stack, "document", name)
        assert found.entities == () and names(found.kept) == ["Mira"], name


def test_removing_a_document_leaves_a_memory_a_chat_added_to(stack, monkeypatch) -> None:
    kg = stack["kg"]
    _document_reads(stack, "cv.pdf", SISTER)
    _document_reads(stack, "cv.pdf", "Leeds is a city in Yorkshire.", subject="Leeds")
    update_tool(stack, "chat-a", kg.find_by_subject(None, "Mira")["id"], monkeypatch)
    assert kg.delete_entities_by_source("document:cv.pdf") == 1
    [kept] = kg.list_entities()
    # The document is gone for good, so the memory is no longer its own.
    assert kept["description"] == FULLER and kept["source"] == "live"


def test_removing_a_document_leaves_a_memory_the_person_corrected_but_never_its_own_entry(stack) -> None:
    kg = stack["kg"]
    for changed_before in (False, True):  # Before memories listed their sources, too.
        fact = kg.save_entity("person", "Mira", SISTER, source="document:cv.pdf", properties={})["id"]
        entry = kg.save_entity("media", "cv.pdf", "A CV.", source="document:cv.pdf",
                               properties={"source_context": {"kind": "document", "document_id": "cv.pdf"}})["id"]
        if changed_before:
            for memory_id in (fact, entry):
                kg.update_entity(memory_id, None, tags="read", properties={
                    key: value for key, value in props(stack, memory_id).items() if key != "learned_from"}, origin="")
        for memory_id in (fact, entry):
            kg.update_entity(memory_id, FULLER)
        assert kg.delete_entities_by_source("document:cv.pdf") == 1
        assert kg.get_entity(entry) is None and kg.get_entity(fact)["description"] == FULLER
        kg.delete_entity(fact)


def test_removing_a_document_leaves_a_memory_from_before_that_was_changed_since(stack) -> None:
    """5.5.2's Dream Cycle folded memories written by hand into a document's, and nothing on them says so."""
    kg = stack["kg"]
    folded = kg.save_entity("person", "Mira", SISTER, source="document:cv.pdf")["id"]
    clean = kg.save_entity("place", "Leeds", "A city.", source="document:cv.pdf")["id"]
    kg.update_entity(folded, None, tags="read")
    with closing(kg._get_conn()) as conn:
        conn.execute("UPDATE entities SET properties='{}'")  # No list, as 5.5.2 leaves them.
        conn.commit()
    assert names(selection(stack, "document", "cv.pdf").entities) == ["Leeds"]
    kg.delete_entities_by_source("document:cv.pdf")
    assert kg.get_entity(clean) is None
    kept = kg.get_entity(folded)
    assert kept["description"] == SISTER and kept["source"] == "live"


# ── A name a chat gave ──


def test_a_memory_a_chat_renamed_keeps_the_name_the_person_knows_it_by(stack) -> None:
    from row_bot import memory_origins

    kg = stack["kg"]
    mira = by_hand(stack)

    def rename(chat: str, name: str) -> str:
        with chat_turn(HumanMessage("Her name is Mira Berg."), stack["memory_tool"]._list_memories(), thread_id=chat):
            answer = stack["memory_tool"]._update_memory(mira, FULLER, subject=name)
        assert answer.startswith("Memory updated"), answer
        return memory_origins.called_before(kg.get_entity(mira))

    assert rename("chat-a", "Mira Berg") == "Mira"
    assert rename("chat-b", "Mira Berg-Lund") == "Mira"
    [kept] = selection(stack, "chat", "chat-a").kept
    assert kept["subject"] == "Mira Berg-Lund" and memory_origins.called_before(kept) == "Mira"
    # A name the person gives is one they know.
    kg.update_entity(mira, FULLER, subject="Mira B.")
    assert memory_origins.called_before(kg.get_entity(mira)) == ""
    # Called again what it was: nothing to say.
    assert rename("chat-a", "Mira Berg") == "Mira B." and rename("chat-a", "Mira B.") == ""


# ── A memory a newer one replaced ──


def _replaced(stack, chat: str = "chat-a") -> tuple[str, str]:
    kg = stack["kg"]
    old = by_hand(stack, "Mira lives in Oslo.")
    heard(stack, chat, "Mira lives in Bergen.", {"action": "supersede", "memory_id": old, "subject": "Mira's home"})
    new = kg.find_by_subject(None, "Mira's home")["id"]
    assert props(stack, old)["status"] == "superseded" and props(stack, old)["superseded_by"] == new
    return old, new


def test_forgetting_the_chat_puts_the_memory_it_replaced_back_in_use_and_undo_replaces_it_again(stack) -> None:
    kg = stack["kg"]
    old, new = _replaced(stack)
    found = selection(stack, "chat", "chat-a")
    assert names(found.entities) == ["Mira's home"] and names(found.returning) == ["Mira"]

    forget(stack, "chat", "chat-a")
    assert kg.get_entity(new) is None
    now = props(stack, old)
    assert now["status"] == "active" and "superseded_by" not in now and "evolution_reason" not in now

    kg.bring_back_forgotten("a" * 32, validate=lambda: None)
    again = props(stack, old)
    assert again["status"] == "superseded" and again["superseded_by"] == new


def test_undo_leaves_a_memory_edited_since_it_came_back(stack) -> None:
    kg = stack["kg"]
    old, new = _replaced(stack)
    forget(stack, "chat", "chat-a")
    kg.update_entity(old, "Mira lives in Oslo, near the park.")
    kg.bring_back_forgotten("a" * 32, validate=lambda: None)
    assert kg.get_entity(new) is not None
    assert props(stack, old)["status"] == "active"


def test_a_memory_replaced_twice_points_to_the_one_that_stays(stack) -> None:
    from row_bot import memory_evolution

    kg = stack["kg"]
    old, middle = _replaced(stack)
    newest = kg.save_entity("person", "Mira's flat", "Mira lives in Bodø.", source="live")["id"]
    memory_evolution.mark_superseded(middle, newest, reason="A newer statement replaces it")
    found = selection(stack, "chat", "chat-a")
    assert names(found.entities) == ["Mira's home"] and found.returning == ()
    forget(stack, "chat", "chat-a")
    assert props(stack, old)["status"] == "superseded" and props(stack, old)["superseded_by"] == newest
    kg.bring_back_forgotten("a" * 32, validate=lambda: None)
    assert props(stack, old)["superseded_by"] == middle


def test_removing_a_document_puts_the_memory_its_fact_replaced_back_in_use(stack) -> None:
    from row_bot import memory_evolution

    kg = stack["kg"]
    old = by_hand(stack, "Mira lives in Oslo.")
    read = kg.save_entity("person", "Mira in the letter", "Mira lives in Bergen.", source="document:letter.pdf")["id"]
    memory_evolution.mark_superseded(old, read, reason="A newer statement replaces it")

    assert names(selection(stack, "document", "letter.pdf").returning) == ["Mira"]
    kg.delete_entities_by_source("document:letter.pdf")
    assert props(stack, old)["status"] == "active" and "superseded_by" not in props(stack, old)


def test_the_earlier_words_of_a_memory_come_back_with_their_sources(stack, monkeypatch) -> None:
    """Undo of a text the person changed in Review memory: the memory is the chat's alone again."""
    heard(stack, "chat-a", SISTER)
    kg = stack["kg"]
    mira = kg.find_by_subject(None, "Mira")
    kg.update_entity(mira["id"], FULLER)
    assert selection(stack, "chat", "chat-a").entities == ()
    kg.update_entity(mira["id"], SISTER, properties=json.loads(mira["properties"]), origin="")
    assert names(selection(stack, "chat", "chat-a").entities) == ["Mira"]
