"""A memory held for the person's review reaches no model until they decide: a memory tool, the wiki, a connected
editor or a night's clean-up hears at most that one is held, never its name or what it says. The person can still
have it changed or deleted by saying its name."""
from __future__ import annotations

import json

import pytest

from tests.fixtures.memory_stack import chat_turn, fresh_memory_stack

pytestmark = pytest.mark.subsystem

# No time, id or hash can contain the code: a time stamp once held "4711" (CI, 31 Dec).
NAME, CODE = "Bicycle lock", "zulu4711"
TEXT = f"The code of the lock on the red bicycle is {CODE}, and the spare key is with Anna."
HELD = "held for the person's review"


@pytest.fixture
def stack(tmp_path, monkeypatch, reload_for_data_dir):
    return fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)


@pytest.fixture
def lock(stack):
    """One memory held for review, linked to one that isn't."""
    kg = stack["kg"]
    lock = kg.save_entity("fact", NAME, TEXT, aliases="cycle lock")["id"]
    shed = kg.save_entity("place", "Shed", "The shed behind the house keeps the red bicycle dry.")["id"]
    kg.add_relation(lock, shed, "kept_in")
    _hold(stack, lock)
    return lock


def _hold(stack, memory_id: str, reason: str = "") -> None:
    evolution = stack["memory_evolution"]
    evolution.set_status(memory_id, "needs_review", reason=reason or evolution.HELD_BY_PERSON, actor="manual")


def _status(stack, memory_id: str) -> str:
    return stack["memory_evolution"].get_properties(stack["kg"].get_entity(memory_id)).get("status")


def _says_nothing_of_it(answer: str) -> None:
    for word in (NAME, CODE, "Anna", "cycle lock"):
        assert word.lower() not in answer.lower()


@pytest.mark.parametrize("ask", [
    lambda tool: tool._search_memory("red bicycle"),
    lambda tool: tool._search_memory("bicycle", "fact"),
    lambda tool: tool._search_memory(CODE),
    lambda tool: tool._list_memories(),
    lambda tool: tool._list_memories("fact"),
    lambda tool: tool._explore_connections("Shed", 2),
], ids=["search", "search in a category", "search for its words", "list", "list a category", "links"])
def test_a_memory_tool_says_only_that_one_is_held(stack, lock, ask) -> None:
    answer = ask(stack["memory_tool"])

    assert HELD in answer
    _says_nothing_of_it(answer)


def test_a_search_it_has_nothing_to_do_with_says_nothing_of_it(stack, lock) -> None:
    assert HELD not in stack["memory_tool"]._search_memory("zebra")


def test_once_the_person_decides_it_is_found_again(stack, lock) -> None:
    stack["memory_evolution"].set_status(lock, "active", actor="manual")

    answer = stack["memory_tool"]._search_memory("red bicycle")

    assert CODE in answer and HELD not in answer


def test_a_link_by_its_name_or_id_waits_too(stack, lock) -> None:
    tool = stack["memory_tool"]
    for name in ("cycle lock", lock):
        for answer in (tool._explore_connections(name), tool._link_memories(name, "Shed", "near")):
            assert HELD in answer and CODE not in answer and NAME not in answer


def test_recall_names_it_in_no_link(stack, lock, monkeypatch) -> None:
    from row_bot import memory_policy

    kg = stack["kg"]
    monkeypatch.setattr(kg, "semantic_search", lambda *_args, **_kwargs: [
        {**kg.get_entity(lock), "score": 0.95}, {**kg.find_by_subject(None, "Shed"), "score": 0.9}])

    decision = memory_policy.build_auto_recall("Where do I keep the red bicycle and its lock?", [])

    assert [memory["subject"] for memory in decision.selected] == ["Shed"], decision.trace
    _says_nothing_of_it(memory_policy.format_recall_block(decision.selected))
    # Activity still tells the person why it wasn't recalled.
    assert "status_needs_review" in {turned_down["reason"] for turned_down in decision.trace["rejected"]}


def test_the_person_can_have_it_deleted_by_its_name(stack, lock) -> None:
    tool = stack["memory_tool"]
    # The card and its record name the memory itself, not a name that may later be another's.
    assert tool._delete_memory.row_bot_settles({"memory_id": "bicycle lock"}) == {"memory_id": lock}

    answer = tool._delete_memory("bicycle lock")

    assert "deleted" in answer and CODE not in answer
    assert stack["kg"].get_entity(lock) is None


def test_a_name_two_held_memories_share_deletes_neither(stack, lock) -> None:
    other = stack["kg"].save_entity("fact", NAME, "The lock on the blue bicycle has no code.")["id"]
    _hold(stack, other)

    for answer in (stack["memory_tool"]._delete_memory(NAME), stack["memory_tool"]._update_memory(NAME, "New.")):
        assert answer.startswith("Nothing changed: more than one")
    # Said before a card, which couldn't name which of them goes.
    assert stack["memory_tool"]._delete_memory.row_bot_refuses_first({"memory_id": NAME}).startswith("Nothing changed")
    assert stack["kg"].get_entity(lock)["description"] == TEXT and stack["kg"].get_entity(other)


@pytest.mark.parametrize("reason", ["", "Two sources say different things"], ids=["the person's", "Row-Bot's own"])
def test_changing_it_by_its_name_loses_nothing_and_shows_nothing(stack, lock, reason) -> None:
    _hold(stack, lock, reason)

    with chat_turn("nothing of it yet"):
        answer = stack["memory_tool"]._update_memory(NAME, "The new code is 2525.")

    assert answer.startswith("Memory updated successfully.")
    _says_nothing_of_it(answer)
    said = stack["kg"].get_entity(lock)["description"]
    assert TEXT in said and "The new code is 2525." in said
    assert _status(stack, lock) == "needs_review"


@pytest.mark.parametrize("said", [f"The code of the lock on the red bicycle is {CODE}", f"{TEXT} It is a Kryptonite."],
                         ids=["again", "and more"])
def test_saying_it_again_is_not_the_review(stack, lock, said) -> None:
    with chat_turn("nothing of it yet"):
        answer = stack["memory_tool"]._save_memory("fact", NAME, said)

    assert "held for review" in answer and "Anna" not in answer
    assert _status(stack, lock) == "needs_review" and len(stack["memory"].list_memories()) == 2


def test_a_new_fact_is_compared_with_it_without_a_model(stack, lock) -> None:
    from row_bot import memory_reconcile

    def model(_prompt: str) -> str:
        raise AssertionError("asked")

    new = memory_reconcile.NewMemory("fact", NAME, "The bicycle was sold in spring.")
    assert memory_reconcile.reconcile([new], invoke=model)[0].action == "add"
    assert _status(stack, lock) == "needs_review" and stack["kg"].get_entity(lock)["description"] == TEXT


def test_a_documents_fact_is_kept_beside_it_without_a_model(stack) -> None:
    source = "document:manual.pdf"
    manual = stack["kg"].save_entity("concept", "Pump", "The pump needs oil weekly.", source=source)["id"]
    _hold(stack, manual)

    def model(_prompt: str) -> str:
        raise AssertionError("asked")

    stack["memory_extraction"]._dedup_and_save(
        [{"category": "concept", "subject": "Pump", "content": "The pump is green."}], source=source, invoke=model)

    said = stack["kg"].get_entity(manual)["description"]
    assert "oil weekly" in said and "green" in said and _status(stack, manual) == "needs_review"


def test_the_nights_clean_up_leaves_it_to_the_person(stack, lock) -> None:
    from row_bot import dream_cycle
    from row_bot.application import memory_review

    kg = stack["kg"]
    shed = kg.find_by_subject(None, "Shed")
    _says_nothing_of_it(dream_cycle._enrich_prompt(shed, ["The shed was painted."]))
    assert dream_cycle._active(shed) and not dream_cycle._active(kg.get_entity(lock))
    kept = memory_review._first_pass(kg.get_entity(lock), {})
    assert kept["action"] == "keep" and "review" in kept["reason"]


def test_a_wiki_article_of_it_waits_and_no_other_names_it(stack, lock, tmp_path) -> None:
    from row_bot.tools import wiki_tool

    vault = stack["wiki_vault"]
    vault.set_vault_path(str(tmp_path / "vault"))
    vault.set_enabled(True)
    kg = stack["kg"]
    kg.update_entity(kg.find_by_subject(None, "Shed")["id"], "The shed behind the house keeps the red bicycle dry. " * 4)
    kg.update_entity(lock, TEXT * 3)
    vault.rebuild_vault()
    assert CODE in (vault.read_article(NAME) or "")

    for answer in (wiki_tool._read_article(NAME), wiki_tool._read_article(lock), wiki_tool._search_wiki("spare key")):
        assert HELD in answer and CODE not in answer and "Anna" not in answer
    shed = wiki_tool._read_article("Shed")
    assert "behind the house" in shed
    _says_nothing_of_it(shed)
    for answer in (wiki_tool._read_article("index"), wiki_tool._search_wiki("bicycle")):
        _says_nothing_of_it(answer)


def test_a_connected_editor_and_a_page_leave_it_out(stack, lock) -> None:
    from row_bot.application import surface_sources
    from row_bot.editors import service

    _says_nothing_of_it(service.search_memory({"query": "red bicycle"}).text)
    assert HELD in service.search_memory({"query": CODE}).text
    _says_nothing_of_it(json.dumps(surface_sources._memory({"query": "bicycle"})))


def test_no_reminder_is_made_of_it(stack, lock) -> None:
    from row_bot.proactive.sources import MemorySource

    stack["kg"].update_entity(lock, "The bicycle's insurance renews on 2027-03-01.")
    assert MemorySource().dated() == []


def test_the_reviewer_hands_its_delete_to_the_person_unread(stack, lock) -> None:
    from row_bot import approval_review

    action = approval_review.action_from_payload({
        "tool": "delete_memory", "label": "Delete memory", "description": f"Delete memory: {NAME}: {TEXT}",
        "args": {"memory_id": lock}})

    assert action.unseen and action.summary == ""


def test_turning_down_an_example_says_nothing_of_it(stack, lock, caplog) -> None:
    caplog.set_level("DEBUG")
    with chat_turn():
        answer = stack["memory_tool"]._update_memory(NAME, "The spare key is with Ombrelind.")

    assert "nothing was changed" in answer and stack["kg"].get_entity(lock)["description"] == TEXT
    _says_nothing_of_it(answer + caplog.text)


@pytest.mark.parametrize("subject, action", [("User", "supersede"), ("User", "update"), ("User", "add"),
                                             ("Bicycle", "supersede"), ("Bicycle", "update")])
def test_a_new_fact_never_rewrites_it_whatever_the_model_says(stack, lock, caplog, subject, action) -> None:
    caplog.set_level("DEBUG")
    import row_bot.memory_reconcile as reconcile

    kg = stack["kg"]
    held = lock
    if subject == "User":
        held = kg.save_entity("person", "User", TEXT)["id"]
        _hold(stack, held)
    asked = []

    def model(prompt: str) -> str:
        asked.append(prompt)
        return json.dumps({"decisions": [{"fact": 1, "action": action, "memory_id": held, "subject": "", "text": "Gone."}]})

    reconcile.reconcile([reconcile.NewMemory("person", subject, "The code of the lock is 9, by Ben.")], invoke=model)

    said = kg.get_entity(held)
    assert TEXT in said["description"] and "Gone" not in said["description"] and _status(stack, held) == "needs_review"
    _says_nothing_of_it(" ".join(asked) + caplog.text)
