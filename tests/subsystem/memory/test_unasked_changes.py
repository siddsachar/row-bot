"""What a chat's update changed or left out though the person said nothing of it (U92): said by Row-Bot itself, put
back only by the person's press, never told to the model, and gone with what it was learned from."""
from __future__ import annotations

import json

from langchain_core.messages import HumanMessage
import pytest

from row_bot import earlier_texts, kept_copies, profile_restore, unasked_changes
from row_bot.agent_budget import counted_tool_call
from tests.fixtures.memory_stack import chat_turn, fresh_memory_stack

pytestmark = pytest.mark.subsystem

HOME = "Lives in Leeds with two cats. Works for Anvil. Is allergic to penicillin."
MOVED = "Lives in London (moved from Leeds) with two cats. Works for Beacon in London."
JOB = "I work for Beacon in London now."


@pytest.fixture
def stack(tmp_path, monkeypatch, reload_for_data_dir):
    monkeypatch.setattr(unasked_changes, "_PUT", {})
    return fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)


def _user(stack, **more) -> str:
    return stack["kg"].save_entity("person", "User", HOME, **more)["id"]


def _update(stack, memory_id: str, text: str, said: str = JOB, chat: str = "chat-a", call: str = "call-a") -> str:
    with chat_turn(HumanMessage(said), stack["memory_tool"]._list_memories(), thread_id=chat):
        result = counted_tool_call(call, stack["memory_tool"]._update_memory)(memory_id, text)
    assert result.startswith("Memory updated successfully"), result
    return result


def _lines(memory_id: str) -> list[tuple[str, str]]:
    return [(change["said"], change["now"]) for change in unasked_changes.read_view(memory_id)["changes"]]


def _ids(memory_id: str) -> list[str]:
    return [change["change_id"] for change in unasked_changes.read_view(memory_id)["changes"]]


def _says(stack, memory_id: str) -> str:
    return stack["kg"].get_entity(memory_id)["description"]


def _file(stack) -> str:
    path = kept_copies.folder(earlier_texts.STATE)
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def test_a_home_that_moved_with_a_new_job_is_said_put_back_and_undone(stack) -> None:
    user = _user(stack)
    result = _update(stack, user, MOVED)

    view = unasked_changes.read_view(user)
    assert (view["conversation_id"], view["call_id"]) == ("chat-a", "call-a")
    assert _lines(user) == [("Lives in Leeds", "Lives in London (moved from Leeds)"), ("Is allergic to penicillin", "")]
    # The model's answer is as it was: the line is Row-Bot's own, for the person.
    assert result.splitlines()[-1] == f"New content: {MOVED}" and "Leeds with" not in result

    before = stack["kg"].get_entity(user)
    home, allergy = _ids(user)
    assert unasked_changes.put(user, allergy) == "put_back"
    assert _says(stack, user) == f"{MOVED} Is allergic to penicillin."
    assert unasked_changes.put(user, home) == "put_back"
    assert _says(stack, user) == "Lives in Leeds with two cats. Works for Beacon in London. Is allergic to penicillin."
    assert _lines(user) == [] and "Leeds" not in _file(stack)

    assert unasked_changes.undo(user, home) == "undone" and unasked_changes.undo(user, allergy) == "undone"
    after = stack["kg"].get_entity(user)
    assert (after["description"], after["properties"]) == (before["description"], before["properties"])
    assert _ids(user) == [home, allergy] and unasked_changes.undo(user, home) == "changed"


@pytest.mark.parametrize("text, said", [
    ("Lives in Leeds with two cats. Works for Beacon in London. Is allergic to penicillin.", JOB),
    # In other words, and what the person spoke of.
    ("Allergic to penicillin. Lives in Leeds and has two cats; works for Beacon in London, no longer for Anvil.", JOB),
    ("Lives in Bristol with two cats. Works for Anvil. Is allergic to penicillin.", "I live in Bristol now."),
    ("Lives in Leeds with two cats. Works for Anvil.", "I'm not allergic to penicillin, forget that."),
])
def test_an_ordinary_update_says_nothing_and_keeps_nothing(stack, text, said) -> None:
    user = _user(stack)
    _update(stack, user, text, said)
    assert _lines(user) == [] and _file(stack) == ""


def test_only_the_last_such_update_is_kept_and_only_while_the_memory_still_says_so(stack) -> None:
    user = _user(stack)
    _update(stack, user, "Lives in London with two cats. Works for Beacon.")
    assert len(_lines(user)) == 2
    # The model put the allergy back by itself.
    _update(stack, user, "Lives in London with two cats. Works for Beacon. Is allergic to penicillin.",
            "And my allergy to penicillin?", call="call-b")
    assert _lines(user) == [("Lives in Leeds", "Lives in London")] and "penicillin" not in _file(stack)

    _update(stack, user, "Lives in London. Works for Beacon. Is allergic to penicillin.", "I play chess.", call="call-c")
    assert _lines(user) == [("two cats", "")] and unasked_changes.read_view(user)["call_id"] == "call-c"
    stack["kg"].update_entity(user, "Lives in London with two cats and a dog.")
    assert _lines(user) == [] and "cats" not in _file(stack)


def _reply(stack, said: str, *calls) -> None:
    """One reply of a chat, with its memory calls one after the other."""
    tool = stack["memory_tool"]
    for number, call in enumerate(calls):  # Each has seen what the one before it wrote.
        with chat_turn(HumanMessage(said, id="ask"), tool._list_memories(), thread_id="chat-a"):
            answer = counted_tool_call(f"call-{number}", call)()
        assert answer.startswith(("Memory saved successfully", "Memory updated")), answer


@pytest.mark.parametrize("joined", [True, False])
def test_what_the_same_reply_added_itself_is_never_a_line(stack, monkeypatch, joined) -> None:
    """The model saved the move with a date of its own, then wrote the memory again without it (U127)."""
    from row_bot import memory_reconcile

    tool, user = stack["memory_tool"], _user(stack)
    dated = "Lives in London (since the autumn of 2026)."
    whole = f"{HOME.replace('Leeds', 'London')} {dated}"
    monkeypatch.setattr(memory_reconcile, "reconcile", lambda memories, **more: memory_reconcile.apply(
        [("update", memories[0], stack["kg"].get_entity(user), whole)] if joined
        else [("add", memories[0], None, "Home")], **more))
    ids: list[str] = []

    def save() -> str:
        answer = tool._save_memory("fact", "Home", dated)
        ids.append(answer.partition("ID: ")[2].splitlines()[0])
        return answer

    kept = "Lives in London with two cats. Works for Anvil." if joined else "Lives in London."
    _reply(stack, "I live in London now.", save, lambda: tool._update_memory(ids[0], kept))
    assert (ids[0] == user) is joined
    # The allergy was there before the reply: that one is said, whichever of its calls left it out.
    assert _lines(ids[0]) == ([("Is allergic to penicillin", "")] if joined else [])


def test_words_somebody_else_wrote_during_the_reply_are_said_when_it_leaves_them_out(stack) -> None:
    tool, user = stack["memory_tool"], _user(stack)
    told = HOME.replace("Anvil", "Beacon")

    _reply(stack, JOB, lambda: tool._update_memory(user, told))
    stack["kg"].update_entity(user, f"{told} Plays the cello.")
    _reply(stack, JOB, lambda: tool._update_memory(user, told))
    assert _lines(user) == [("Plays the cello", "")]


@pytest.mark.parametrize("when", ["as of December 2026", "as of 2026-12-30"])
def test_when_something_was_true_is_never_a_line_of_its_own(stack, when) -> None:
    user = stack["kg"].save_entity("person", "User", f"Lives in Leeds ({when}). Is allergic to penicillin.")["id"]
    _update(stack, user, "Lives in London.", "I live in London now.")
    assert _lines(user) == [("Is allergic to penicillin", "")]


def test_what_was_learned_since_stays_when_it_is_undone(stack, monkeypatch) -> None:
    user = _user(stack)
    _update(stack, user, HOME.replace(" Is allergic to penicillin.", "").replace("Anvil", "Beacon"))
    [allergy] = _ids(user)
    unasked_changes.put(user, allergy)
    stack["kg"].save_entity("person", "User", "Plays chess.")
    assert unasked_changes.undo(user, allergy) == "undone"
    assert _says(stack, user) == "Lives in Leeds with two cats. Works for Beacon. Plays chess."

    unasked_changes.put(user, allergy)
    stack["kg"].update_entity(user, "Edited since.")
    assert unasked_changes.undo(user, allergy) == "changed" and _says(stack, user) == "Edited since."
    assert unasked_changes.put(user, allergy) == "changed" and unasked_changes.put("nothing", allergy) == "gone"


def test_a_memory_held_for_review_shows_no_line(stack) -> None:
    user = _user(stack)
    _update(stack, user, MOVED)
    change = _ids(user)[0]
    entity = stack["kg"].get_entity(user)
    stack["kg"].update_entity(user, None, properties={**json.loads(entity["properties"]), "status": "needs_review"})
    assert _lines(user) == [] and unasked_changes.put(user, change) == "changed"


def test_an_incognito_chat_keeps_nothing(stack, monkeypatch) -> None:
    from row_bot import threads
    from row_bot.tools import approval_gate

    user = _user(stack)
    threads._save_thread_meta("chat-a", "Private")
    threads.set_thread_incognito("chat-a", True)
    monkeypatch.setattr(approval_gate, "person_approval", lambda *_args, **_kwargs: (True, ""))
    _update(stack, user, MOVED)
    assert _says(stack, user) == MOVED and _lines(user) == [] and _file(stack) == ""


def _forget(stack, kind: str, source_id: str) -> None:
    from contextlib import closing

    from row_bot import knowledge_views

    with closing(stack["kg"]._get_conn()) as conn:
        revision = knowledge_views.source_selection(conn, kind, source_id).revision
    stack["kg"].forget_reviewed_source(
        kind, source_id, selection_revision=revision, hold_id="a" * 32, validate=lambda: None)


@pytest.mark.parametrize("gone", ["deleted", "all deleted", "its words deleted elsewhere", "forgot the chat of the update",
                                  "forgot the chat it is from", "forgot a document", "removed a document",
                                  "removed the document it is from"])
def test_the_words_leave_the_file_with_what_they_were_learned_from(stack, gone) -> None:
    """The person's own record stays when a chat or a document it has something of is forgotten; its old words don't."""
    kg = stack["kg"]
    user = _user(stack, source="extraction", properties={"source_thread_id": "chat-b"})
    other = kg.save_entity("fact", "Medicine", "Is allergic to penicillin.", source="document:letter.pdf")["id"]
    elsewhere = kg.save_entity("person", "Ida", "Lives in Hull. Works for Anvil.")["id"]
    _update(stack, elsewhere, "Lives in York. Works for Beacon.", "Ida works for Beacon now.", chat="chat-c")
    _update(stack, user, MOVED)
    home = _ids(user)[0]
    assert unasked_changes.put(user, home) == "put_back" and unasked_changes.undo(user, home) == "undone"
    assert "Leeds" in _file(stack) and "penicillin" in _file(stack)

    {"deleted": lambda: kg.delete_entity(user), "all deleted": kg.delete_all_entities,
     "its words deleted elsewhere": lambda: kg.delete_entity(other),
     "forgot the chat of the update": lambda: _forget(stack, "chat", "chat-a"),
     "forgot the chat it is from": lambda: _forget(stack, "chat", "chat-b"),
     "forgot a document": lambda: _forget(stack, "document", "letter.pdf"),
     "removed a document": lambda: kg.delete_entities_by_source("document:letter.pdf"),
     "removed the document it is from": lambda: kg.delete_entities_by_source("document:nothing-else.pdf")}[gone]()

    kept = _file(stack)
    assert "penicillin" not in kept and ("Leeds" in kept) == (gone == "its words deleted elsewhere")
    # Another memory's line stays, unless everything went.
    assert ("Hull" in kept) == (gone != "all deleted")


@pytest.mark.parametrize("gone", ["forgot the chat of the update", "its words deleted elsewhere"])
def test_undo_never_brings_the_words_back_into_the_file_after_that(stack, gone) -> None:
    """Everything was put back, so the file has nothing more; the ten minutes for Undo still run."""
    kg = stack["kg"]
    user = _user(stack)
    other = kg.save_entity("fact", "Medicine", "Is allergic to penicillin.")["id"]
    _update(stack, user, MOVED)
    home, allergy = _ids(user)
    assert unasked_changes.put(user, home) == unasked_changes.put(user, allergy) == "put_back"

    if gone == "its words deleted elsewhere":
        kg.delete_entity(other)
    else:
        _forget(stack, "chat", "chat-a")

    unasked_changes.undo(user, allergy)
    assert "penicillin" not in _file(stack)


def test_it_goes_after_30_days_and_is_never_in_a_backup(stack, monkeypatch) -> None:
    from row_bot import memory_traces

    user = _user(stack)
    _update(stack, user, MOVED)
    later = kept_copies.now() + kept_copies.KEEP_SECONDS + 60
    monkeypatch.setattr(kept_copies, "now", lambda: later)
    assert _lines(user) == []
    memory_traces.clean_up()
    assert "Leeds" not in _file(stack)
    assert earlier_texts.STATE in profile_restore.LOCAL_ENTRIES


def test_a_damaged_file_never_stops_an_update(stack) -> None:
    user = _user(stack)
    kept_copies.folder(earlier_texts.STATE).write_text('{"updates": {"x": {"at": "soon"}, "y": 3}}', encoding="utf-8")
    _update(stack, user, MOVED)
    assert len(_lines(user)) == 2 and unasked_changes.read_view("x")["changes"] == []
