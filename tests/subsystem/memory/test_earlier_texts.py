"""What a copy from before says more of a memory (U50): offered once somebody looks, added back only by the person's
pick, never in place of anything, and never what was deleted or taken out on purpose."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from row_bot import earlier_texts, kept_copies, memory_backups

pytestmark = pytest.mark.subsystem

KNOWN = "Grows beans on Mill Lane. Is allergic to penicillin. Plays the cello on Tuesdays."
NOW = "Works in London now."


@pytest.fixture
def stack(tmp_path, monkeypatch, reload_for_data_dir):
    kg, evolution = reload_for_data_dir(tmp_path / "data", "row_bot.knowledge_graph", "row_bot.memory_evolution")
    kg._skip_reindex = True
    monkeypatch.setattr(kg, "semantic_search", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(earlier_texts, "_ADDED", {})
    return SimpleNamespace(kg=kg, evolution=evolution, data=tmp_path / "data")


def _copy(stack, name: str = memory_backups.WHOLE_GRAPH) -> Path:
    """A whole copy of memory as it is now, as 5.5.2 left them."""
    path = stack.data / name
    with closing(sqlite3.connect(stack.kg.DB_PATH)) as live, closing(sqlite3.connect(path)) as copy:
        live.backup(copy)
    return path


def _lost(stack, entity_id: str, text: str = NOW) -> None:
    """5.5.2 put one new fact in the place of the text, and noted nothing."""
    with closing(sqlite3.connect(stack.kg.DB_PATH)) as conn:
        conn.execute("UPDATE entities SET description=?, updated_at='2026-12-20T10:00:00' WHERE id=?", (text, entity_id))
        conn.commit()


def _user(stack, text: str = KNOWN) -> str:
    return stack.kg.save_entity("person", "User", text)["id"]


def _texts(entity_id: str) -> list[str]:
    found = earlier_texts.find(entity_id)
    return [item.text for item in found.sentences] if found else []


def _ids(entity_id: str, *words: str) -> list[str]:
    return [item.sentence_id for item in earlier_texts.find(entity_id).sentences
            if any(word in item.text for word in words)]


def _files(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir() if path.is_file() and ".pre-" in path.name}


@pytest.mark.parametrize("name", [memory_backups.WHOLE_GRAPH, "memory.db.pre-review-20261101-120000"])
def test_the_picked_sentences_go_after_what_the_memory_says_now(stack, name) -> None:
    user = _user(stack)
    written = stack.kg.get_entity(user)["updated_at"]
    _copy(stack, name)
    _lost(stack, user)
    before = _files(stack.data)

    found = earlier_texts.find(user)
    assert found.written_at == written and _texts(user) == [
        "Grows beans on Mill Lane.", "Is allergic to penicillin.", "Plays the cello on Tuesdays."]
    assert stack.kg.get_entity(user)["description"] == NOW  # Looking changes nothing.

    assert earlier_texts.add(user, _ids(user, "cello", "penicillin")) == "added"
    saved = stack.kg.get_entity(user)
    assert saved["description"] == f"{NOW} Is allergic to penicillin. Plays the cello on Tuesdays."
    assert "last_user_modified_at" in stack.evolution.get_properties(saved)
    assert _texts(user) == ["Grows beans on Mill Lane."]
    assert _files(stack.data) == before  # Copies are only read, with no file made beside them.


def test_undo_takes_them_out_again_and_keeps_what_was_learned_since(stack) -> None:
    user = _user(stack)
    _copy(stack)
    _lost(stack, user)
    offered = _texts(user)
    before = stack.kg.get_entity(user)

    earlier_texts.add(user, _ids(user, "penicillin"))
    assert earlier_texts.undo(user) == "undone"
    after = stack.kg.get_entity(user)
    assert (after["description"], after["properties"]) == (before["description"], before["properties"])
    assert _texts(user) == offered and earlier_texts.undo(user) == "changed"

    earlier_texts.add(user, _ids(user, "penicillin"))
    stack.kg.save_entity("person", "User", "Has two cats.")
    assert earlier_texts.undo(user) == "undone"
    assert stack.kg.get_entity(user)["description"] == f"{NOW} Has two cats."


def test_undo_is_refused_once_the_memory_was_edited_or_the_time_is_over(stack, monkeypatch) -> None:
    user = _user(stack)
    _copy(stack)
    _lost(stack, user)
    earlier_texts.add(user, _ids(user, "penicillin"))
    stack.kg.update_entity(user, "Edited since.")
    assert earlier_texts.undo(user) == "changed"
    assert stack.kg.get_entity(user)["description"] == "Edited since."

    earlier_texts.add(user, _ids(user, "beans"))
    now = earlier_texts.time.monotonic() + earlier_texts.UNDO_SECONDS
    monkeypatch.setattr(earlier_texts.time, "monotonic", lambda: now)
    assert earlier_texts.undo(user) == "changed"


def test_what_somebody_took_out_since_is_never_offered(stack) -> None:
    user = _user(stack)
    _copy(stack)
    _lost(stack, user, "Grows beans on Mill Lane. Works in London now.")
    assert len(_texts(user)) == 2

    earlier_texts.add(user, _ids(user, "penicillin", "cello"))
    text = stack.kg.get_entity(user)["description"]
    # They take one out that never went before, and one they had just added back.
    stack.kg.update_entity(user, text.replace("Grows beans on Mill Lane. ", "").replace("Is allergic to penicillin.", ""))
    assert _texts(user) == []

    _copy(stack, "memory.db.pre-review-20270101-120000")  # A later copy brings nothing back either.
    assert _texts(user) == []
    assert b"penicillin" not in (stack.data / earlier_texts.STATE).read_bytes()


def test_what_a_deleted_memory_said_is_never_offered(stack) -> None:
    user = _user(stack)
    pills = stack.kg.save_entity("fact", "Medicine", "Allergic to penicillin, as the doctor said.")["id"]
    _copy(stack)
    stack.kg.delete_entity(pills)
    _lost(stack, user)
    assert _texts(user) == ["Grows beans on Mill Lane.", "Plays the cello on Tuesdays."]


def test_what_a_forgotten_memory_said_is_never_offered_while_undo_can_bring_it_back(stack) -> None:
    user = _user(stack)
    _copy(stack)
    _lost(stack, user)
    kept_copies.write(kept_copies.folder(kept_copies.FORGOTTEN) / "a.json", {
        "status": "held", "hold_id": "a", "undo_until": kept_copies.now() + 1000,
        "entities": [{"id": "gone", "subject": "Cello", "description": "Plays the cello on Tuesdays with Ida."}]})
    assert _texts(user) == ["Grows beans on Mill Lane.", "Is allergic to penicillin."]


def _by_hand(stack, memory: dict) -> None:
    stack.kg.delete_entity(memory["id"])


def _in_knowledge(stack, memory: dict) -> None:
    from row_bot.knowledge_views import read_saved_entity_detail

    revision = read_saved_entity_detail(memory["id"]).revision
    result = stack.kg.delete_reviewed_entities({memory["id"]: revision}, validate=lambda: None)
    assert [item for item in result["deleted"]] == [memory["id"]]


def _with_its_document(stack, _memory: dict) -> None:
    assert stack.kg.delete_entities_by_source("document:cello.pdf") == 1


def _with_forget(stack, _memory: dict) -> None:
    from row_bot import knowledge_views

    with closing(stack.kg._get_conn()) as conn:
        revision = knowledge_views.source_selection(conn, "document", "cello.pdf").revision
    stack.kg.forget_reviewed_source(
        "document", "cello.pdf", selection_revision=revision, hold_id="a" * 32, validate=lambda: None)


@pytest.mark.parametrize("delete", [_by_hand, _in_knowledge, _with_its_document, _with_forget])
def test_a_memory_deleted_while_the_list_is_open_isnt_brought_back(stack, delete) -> None:
    """The other memory is newer than the copy, so only its delete can say that its words went."""
    user = _user(stack)
    _copy(stack)
    _lost(stack, user)
    listed = _ids(user, "cello", "beans")
    assert len(listed) == 2
    cello = stack.kg.save_entity("skill", "Cello", "Plays the cello on Tuesdays.", source="document:cello.pdf")
    delete(stack, cello)
    assert stack.kg.get_entity(cello["id"]) is None

    assert earlier_texts.add(user, listed) == "changed"
    assert stack.kg.get_entity(user)["description"] == NOW
    assert _texts(user) == ["Grows beans on Mill Lane.", "Is allergic to penicillin."]
    for path in stack.data.glob("knowledge_forget/*.json"):
        path.unlink()  # Its Undo is over: the words stay unoffered.
    assert _texts(user) == ["Grows beans on Mill Lane.", "Is allergic to penicillin."]
    assert b"cello" not in (stack.data / earlier_texts.STATE).read_bytes()


def test_the_memory_itself_deleted_while_the_list_is_open_stays_deleted(stack) -> None:
    user = _user(stack)
    _copy(stack)
    _lost(stack, user)
    listed = _ids(user, "cello")
    stack.kg.delete_entity(user)
    assert earlier_texts.add(user, listed) == "gone"
    assert stack.kg.get_entity(user) is None and stack.kg.list_entities() == []


def test_the_memory_deleted_after_adding_isnt_brought_back_by_undo(stack) -> None:
    user = _user(stack)
    _copy(stack)
    _lost(stack, user)
    earlier_texts.add(user, _ids(user, "cello"))
    stack.kg.delete_entity(user)
    assert earlier_texts.undo(user) == "gone" and stack.kg.get_entity(user) is None


def test_what_was_taken_out_of_another_memory_isnt_offered(stack) -> None:
    user = _user(stack)
    _copy(stack)
    _lost(stack, user)
    cello = stack.kg.save_entity("skill", "Music", "Plays the cello on Tuesdays. Sings bass.")["id"]
    stack.kg.update_entity(cello, "Sings bass.")
    assert _texts(user) == ["Grows beans on Mill Lane.", "Is allergic to penicillin."]


def test_what_another_memory_says_now_isnt_offered(stack) -> None:
    user = _user(stack)
    _copy(stack)
    _lost(stack, user)
    stack.kg.save_entity("skill", "Cello", "Plays the cello on Tuesdays in an orchestra.")
    assert _texts(user) == ["Grows beans on Mill Lane.", "Is allergic to penicillin."]


@pytest.mark.parametrize("now", [
    KNOWN, "On Mill Lane they grow beans. Allergic to penicillin. Cello, played every Tuesday."])
def test_a_memory_that_still_says_it_in_other_words_has_no_line(stack, now) -> None:
    user = _user(stack)
    _copy(stack)
    _lost(stack, user, now)
    assert earlier_texts.find(user) is None


def test_another_memory_than_the_persons_own_works_the_same(stack) -> None:
    alice = stack.kg.save_entity("person", "Alice", "A neighbour who grows beans. Her phone is +44 20 7946 0958.")["id"]
    _copy(stack)
    _lost(stack, alice, "Her birthday is March 20.")
    assert _texts(alice) == ["A neighbour who grows beans.", "Her phone is +44 20 7946 0958."]


def test_a_memory_in_another_script_works_the_same(stack) -> None:
    user = _user(stack, "Выращивает фасоль на даче. Играет на виолончели.")
    _copy(stack)
    _lost(stack, user, "Играет на виолончели.")
    assert _texts(user) == ["Выращивает фасоль на даче."]


def test_no_line_without_a_copy_for_a_new_memory_or_one_that_isnt_in_use(stack) -> None:
    user = _user(stack)
    assert earlier_texts.find(user) is None
    _copy(stack)
    _lost(stack, user)
    new = stack.kg.save_entity("fact", "Boat", "The boat is red.")["id"]
    assert earlier_texts.find(new) is None and earlier_texts.find("nothing") is None
    stack.evolution.set_status(user, "archived", actor="manual")
    assert earlier_texts.find(user) is None


def test_a_damaged_copy_doesnt_hide_the_others(stack) -> None:
    user = _user(stack)
    _copy(stack)
    (stack.data / "memory.db.pre-review-20261101-120000").write_bytes(b"not a database, but long enough to look at")
    _lost(stack, user)
    assert len(_texts(user)) == 3


def test_dont_show_again_is_for_one_memory_and_can_be_taken_back(stack) -> None:
    user = _user(stack)
    alice = stack.kg.save_entity("person", "Alice", "A neighbour who grows beans.")["id"]
    _copy(stack)
    _lost(stack, user)
    _lost(stack, alice, "Her birthday is March 20.")
    earlier_texts.hide(user)
    assert earlier_texts.find(user) is None and earlier_texts.find(alice) is not None
    earlier_texts.hide(user, hidden=False)
    assert earlier_texts.find(user) is not None


def test_nothing_is_noted_of_a_memory_once_it_is_deleted(stack) -> None:
    user = _user(stack)
    _copy(stack)
    stack.kg.update_entity(user, "Plays the cello on Tuesdays.")
    earlier_texts.hide(user)
    assert user.encode() in (stack.data / earlier_texts.STATE).read_bytes()
    stack.kg.delete_entity(user)
    assert user.encode() not in (stack.data / earlier_texts.STATE).read_bytes()


@pytest.mark.parametrize("ids", [[], ["f" * 32]])
def test_only_sentences_on_offer_can_be_added(stack, ids) -> None:
    user = _user(stack)
    _copy(stack)
    _lost(stack, user)
    assert earlier_texts.add(user, ids) == "changed"
    assert stack.kg.get_entity(user)["description"] == NOW


def test_a_note_that_cant_be_written_never_fails_a_save(stack, monkeypatch) -> None:
    user = _user(stack)
    _copy(stack)

    def refuse(*_args):
        raise PermissionError("in use")

    monkeypatch.setattr(kept_copies, "write", refuse)
    assert stack.kg.update_entity(user, "Plays the cello on Tuesdays.")["description"] == "Plays the cello on Tuesdays."
