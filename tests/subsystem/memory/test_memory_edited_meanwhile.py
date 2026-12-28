"""What the person writes into a memory while Row-Bot works on it stays, and nothing is saved twice.

Automatic saving, a document, Dream Cycle and "remember this" all ask a model between reading a memory and writing
it, which can take minutes. Here the person edits (or deletes) the memory while the model answers.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.subsystem

SAVED = "Mara runs the bakery on Mill Lane."
EDITED = f"{SAVED} She is allergic to nuts."
FACT = "Mara opens the shop at six on Saturdays."


@pytest.fixture
def stack(tmp_path, monkeypatch, reload_for_data_dir):
    kg, memory, evolution, extraction, reconcile, tool, dream = reload_for_data_dir(
        tmp_path / "data", "row_bot.knowledge_graph", "row_bot.memory", "row_bot.memory_evolution",
        "row_bot.memory_extraction", "row_bot.memory_reconcile", "row_bot.tools.memory_tool", "row_bot.dream_cycle")
    kg._skip_reindex = True
    monkeypatch.setattr(kg, "semantic_search", lambda *_args, **_kwargs: [])
    return SimpleNamespace(kg=kg, memory=memory, evolution=evolution, extraction=extraction, reconcile=reconcile,
                           tool=tool, dream=dream, monkeypatch=monkeypatch)


def _texts(stack) -> list[str]:
    return sorted(entity["description"] for entity in stack.kg.list_entities())


def _status(stack, entity_id: str) -> str:
    return json.loads(stack.kg.get_entity(entity_id)["properties"] or "{}").get("status") or "active"


def _answers(stack, memory_id: str, action: str, text: str = "", meanwhile=None):
    """A model that decides *action*; the person does *meanwhile* before it answers."""
    def invoke(_prompt: str) -> str:
        if meanwhile is not None:
            meanwhile()
        return json.dumps({"decisions": [{"fact": 1, "action": action, "memory_id": memory_id, "subject": "Mara",
                                          "text": text}]})
    return invoke


def _learn(stack, memory_id: str, action: str, *, fact: str = FACT, text: str = "", meanwhile=None):
    [outcome] = stack.reconcile.reconcile([stack.reconcile.NewMemory("person", "Mara", fact)],
                                          invoke=_answers(stack, memory_id, action, text, meanwhile))
    return outcome


@pytest.mark.parametrize("action", ["update", "supersede"])
def test_a_fact_for_a_memory_edited_meanwhile_is_saved_beside_it(stack, action) -> None:
    mara = stack.kg.save_entity("person", "Mara", SAVED)["id"]

    outcome = _learn(stack, mara, action, text=f"{SAVED} {FACT}",
                     meanwhile=lambda: stack.kg.update_entity(mara, EDITED))

    assert outcome.action == "add" and outcome.entity_id != mara
    assert _texts(stack) == sorted([EDITED, FACT])
    assert _status(stack, mara) == "active"  # The person's own newer words are not put away as history.


def test_a_fact_the_person_wrote_in_themselves_meanwhile_is_not_saved_twice(stack) -> None:
    mara = stack.kg.save_entity("person", "Mara", SAVED)["id"]
    both = f"{EDITED} {FACT}"

    outcome = _learn(stack, mara, "update", text=f"{SAVED} {FACT}",
                     meanwhile=lambda: stack.kg.update_entity(mara, both))

    assert (outcome.action, outcome.entity_id) == ("skip", mara)
    assert _texts(stack) == [both]


def test_a_fact_already_known_never_puts_the_earlier_words_back(stack) -> None:
    mara = stack.kg.save_entity("person", "Mara", SAVED)["id"]

    _learn(stack, mara, "skip", fact="Mara has the Mill Lane bakery business.",
           meanwhile=lambda: stack.kg.update_entity(mara, EDITED))

    assert stack.kg.get_entity(mara)["description"] == EDITED


def test_a_fact_for_a_memory_deleted_meanwhile_is_kept_and_the_memory_stays_deleted(stack) -> None:
    mara = stack.kg.save_entity("person", "Mara", SAVED)["id"]

    outcome = _learn(stack, mara, "update", text=f"{SAVED} {FACT}", meanwhile=lambda: stack.kg.delete_entity(mara))

    assert outcome.action == "add" and stack.kg.get_entity(outcome.entity_id)["description"] == FACT
    assert _texts(stack) == [FACT]


def test_two_new_facts_about_one_memory_both_stay(stack) -> None:
    mara = stack.kg.save_entity("person", "Mara", SAVED)["id"]
    other = "Mara bakes rye bread every Thursday night."

    def invoke(_prompt: str) -> str:
        return json.dumps({"decisions": [
            {"fact": number, "action": "update", "memory_id": mara, "subject": "", "text": f"{SAVED} {fact}"}
            for number, fact in enumerate((FACT, other), 1)]})

    stack.reconcile.reconcile([stack.reconcile.NewMemory("person", "Mara", fact) for fact in (FACT, other)],
                              invoke=invoke)

    everything = " ".join(_texts(stack))
    assert all(everything.count(fact) == 1 for fact in (SAVED, FACT, other))


def test_remember_this_says_what_was_really_done(stack) -> None:
    from row_bot.providers import background

    mara = stack.kg.save_entity("person", "Mara", SAVED)["id"]
    invoke = _answers(stack, mara, "update", f"{SAVED} {FACT}", lambda: stack.kg.update_entity(mara, EDITED))
    stack.monkeypatch.setattr(background, "invoke_background", lambda *_args, **_kwargs: invoke(""))

    assert stack.tool._save_memory("person", "Mara", FACT).startswith("Memory saved successfully.")
    assert _texts(stack) == sorted([EDITED, FACT])


@pytest.mark.parametrize("path", ["chats", "documents"])
def test_new_names_for_the_person_never_replace_what_their_record_says(stack, path) -> None:
    """Saving under "User" adds to that record; giving it a name must not then leave only the new fact."""
    stack.kg.save_entity("person", "User", "The person grows beans and is allergic to penicillin.", aliases="Sid",
                         properties={"source_context": {"actor": "manual"}})
    fact = "Lives in a canal boat near Leeds."
    if path == "chats":
        memory = stack.reconcile.NewMemory("person", "User", fact, aliases="Siddy")
        stack.reconcile.apply([("add", memory, None, "User")])
    else:
        stack.extraction._dedup_and_save(
            [{"category": "person", "subject": "User", "content": fact, "aliases": "Siddy"}],
            source="document:upload_1", invoke=lambda _prompt: "NO")

    record = stack.kg.find_by_subject(None, "User")
    assert "penicillin" in record["description"] and "canal boat" in record["description"]
    assert record["aliases"] == ("Sid, Siddy" if path == "chats" else "Sid")
    # Still the person's: forgetting the document can't take their record with it.
    assert record["source"] == "live" and json.loads(record["properties"])["source_context"]["actor"] == "manual"


def test_what_a_chat_says_about_the_person_is_added_to_a_record_too_long_to_rewrite(stack) -> None:
    """The model is shown the start of a longer record, so its rewrite isn't used and the fact is added to the
    record: with a name beside it, as reading chats is told to give one, that must not leave the fact alone."""
    record = " ".join(f"The person planted bed number {number} with old beans this spring." for number in range(12))
    user = stack.kg.save_entity("person", "User", f"{record} Allergic to penicillin.", aliases="Alex")["id"]
    assert len(record) > stack.reconcile.MEMORY_TEXT_CHARS

    stack.reconcile.reconcile(
        [stack.reconcile.NewMemory("person", "User", "User's name is Alex. Works in London now.", aliases="Alex")],
        invoke=lambda _prompt: json.dumps({"decisions": [
            {"fact": 1, "action": "update", "memory_id": user, "subject": "", "text": "Alex works in London now."}]}))

    now = stack.kg.get_entity(user)["description"]
    assert record in now and "penicillin" in now and "London" in now


@pytest.mark.parametrize(("then", "left"), [
    (EDITED, [EDITED, FACT]), (f"{EDITED} {FACT}", [f"{EDITED} {FACT}"]), (None, [FACT])])
def test_a_document_read_meanwhile_keeps_the_persons_edit(stack, then, left) -> None:
    mara = stack.kg.save_entity("person", "Mara", SAVED, source="document:upload_1")["id"]

    def no_contradiction(_prompt: str) -> str:
        stack.kg.delete_entity(mara) if then is None else stack.kg.update_entity(mara, then)
        return "NO"

    stack.extraction._dedup_and_save([{"category": "person", "subject": "Mara", "content": FACT}],
                                     source="document:upload_1", invoke=no_contradiction)

    assert _texts(stack) == sorted(left)


# ── Dream Cycle, and tidying duplicates ──────────────────────────────────────

def _dreams(stack, answer: str, meanwhile) -> None:
    def call(_prompt, **_kwargs):
        meanwhile()
        return answer
    stack.monkeypatch.setattr(stack.dream, "_llm_call", call)


def test_dream_cycle_leaves_a_memory_edited_while_it_wrote(stack) -> None:
    mara = stack.kg.save_entity("person", "Mara", SAVED)
    _dreams(stack, f"{SAVED} {FACT}", lambda: stack.kg.update_entity(mara["id"], EDITED))

    assert stack.dream._enrich_entity(mara, [f"{SAVED} {FACT}"], other_names=set()) is None
    assert _texts(stack) == [EDITED]


@pytest.mark.parametrize("edited", [0, 1], ids=["the one that stays", "the one that would go"])
def test_dream_cycle_merges_and_deletes_nothing_when_either_was_edited(stack, edited) -> None:
    older, newer = stack.kg.save_entity("person", "Mara", SAVED), stack.kg.save_entity("person", "Mara Ellis", FACT)
    place = stack.kg.save_entity("place", "Mill Lane", "A street.")
    stack.kg.add_relation(newer["id"], place["id"], "works_at")
    _dreams(stack, f"{SAVED} {FACT}", lambda: stack.kg.update_entity((older, newer)[edited]["id"], EDITED))

    assert stack.dream._merge_entities(older, newer) is None

    assert _texts(stack) == sorted(["A street.", EDITED, FACT if edited == 0 else SAVED])
    assert [link["source_id"] for link in stack.kg.get_relations(place["id"])] == [newer["id"]]


def test_dream_cycle_never_puts_away_a_memory_edited_since_it_compared_them(stack) -> None:
    older, newer = stack.kg.save_entity("person", "Mara", SAVED), stack.kg.save_entity("person", "Mara", FACT)
    stack.kg.update_entity(older["id"], EDITED)

    assert stack.dream._supersede(older, newer, 0.9) is None
    assert _status(stack, older["id"]) == "active"


@pytest.mark.parametrize("edited", ["short", "long"])
def test_tidying_duplicates_keeps_one_edited_meanwhile(stack, edited) -> None:
    kg = stack.kg
    rows = {"short": kg.save_entity("person", "Mara", SAVED), "long": kg.save_entity("person", "Mara", f"{SAVED} {FACT}")}

    def search(*_args, **_kwargs):
        kg.update_entity(rows[edited]["id"], EDITED)
        return list(rows.values())

    stack.monkeypatch.setattr(kg, "semantic_search", search)
    assert kg.consolidate_duplicates() == 0
    assert EDITED in _texts(stack) and len(_texts(stack)) == 2
