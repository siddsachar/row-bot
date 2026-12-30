"""A saved sentence can say two things, and a model asked what changed names all of it: "Works for Anvil and is allergic
to penicillin" went with the job (U90). Code decides what may go, wherever Row-Bot shortens, joins or replaces a memory.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from row_bot import memory_statements as statements

pytestmark = pytest.mark.subsystem

BOTH = "Works for Anvil and is allergic to penicillin."
NEW = "Now works for Beacon."


@pytest.mark.parametrize("old, new, may_go", [
    ("Works for Anvil as a sound engineer.", "Now works for Beacon as a sound engineer.", True),
    ("Birthday is 14 May.", "Birthday is 15 May, not 14 May.", True),
    ("Lives at 5 Mill Lane.", "Moved to 12 Oak Street.", True),
    ("Records the app in dark theme.", "Records the app in light theme.", True),
    ("Arbeitet bei Anvil.", "Arbeitet jetzt bei Beacon.", True),
    (BOTH, NEW, False),
    ("Works for Anvil, sings in a choir.", "No longer works for Anvil.", False),
    ("Works for Anvil as a sound engineer.", NEW, False),
    ("Is a vegetarian nurse.", "Is no longer vegetarian.", False),
    ("Likes tea.", "Doesn't like tea any more.", True),
    ("Lives in Leeds with a partner and two cats.", "Lives in London.", False),
    ("Birthday is 14 May. Can't eat nuts.", "Birthday is 15 May.", False),
    ("Arbeitet bei Anvil und ist allergisch gegen Penicillin.", "Arbeitet jetzt bei Beacon.", False),
    ("Trabaja en Anvil y es alérgica a la penicilina.", "Trabaja en Beacon.", False),
    ("在安维尔工作，对青霉素过敏。", "现在在灯塔工作。", False),
    ("Has worked for years at the small Anvil workshop behind the old station teaching young people how to weld iron "
     "gates safely", NEW, False),
])
def test_a_text_goes_only_when_it_says_one_thing_or_the_rest_is_said_again(old, new, may_go) -> None:
    assert statements.replaces(old, new) is may_go


@pytest.mark.parametrize("old, new, kept", [
    ("Prefers dark mode for recordings.", "Prefers a dark theme when recording videos.", True),
    ("Plays the cello on Tuesdays.", "On Tuesdays they are playing the cello, in Leeds.", True),
    ("PlaysTheCelloOnTuesdays", "Plays the cello on Tuesdays.", True),
    ("Likes tea and jam.", "Likes tea.", False),
    ("Does not eat meat.", "Eats meat.", False),
    ("Works for Anvil as a sound engineer.", "Works as a sound engineer.", False),
    ("Has 2 cats.", "Has 3 cats.", False),
    ("Is allergic to penicillin.", "", False),
])
def test_a_rewrite_says_everything_the_old_text_said(old, new, kept) -> None:
    assert statements.keeps_all(old, new) is kept


@pytest.mark.parametrize("text, fact, says", [
    (f"{BOTH} {NEW}", "Mara works at Cedar.", f"{BOTH} Mara works at Cedar."),  # not a third job
    (f"{BOTH} {NEW}", "Works for Beacon.", f"{BOTH} {NEW}"),
    ("Birthday is 14 May. Likes tea.", "Birthday is 15 May, not 14 May.", "Likes tea. Birthday is 15 May, not 14 May."),
    ("Likes black tea.", "Likes strong black tea.", "Likes strong black tea."),
    ("Is 34. Lives in Leeds.", "Is 35.", "Lives in Leeds. Is 35."),
    # Not certainly about the same: both stay.
    ("Works on Fridays. Is 34.", NEW, f"Works on Fridays. Is 34. {NEW}"),
    ("Mom works for Anvil. Is 34.", NEW, f"Mom works for Anvil. Is 34. {NEW}"),
    ("Likes tea. Is 34.", "Likes coffee.", "Likes tea. Is 34. Likes coffee."),
    ("Likes strong black tea.", "Likes black tea now, green tea never.",
     "Likes strong black tea. Likes black tea now, green tea never."),
])
def test_a_change_takes_the_place_of_the_last_answer_and_nothing_is_said_twice(text, fact, says) -> None:
    assert statements.added(text, fact, "Mara", changes=True) == says


HOME = "Lives in Leeds with a partner and two cats. Works for Anvil as a sound engineer. Is allergic to penicillin."
JOB = "I'm Alex and I work for Beacon in London now, no longer for Anvil."
REST = " with a partner and two cats. Works for Beacon as a sound engineer. Is allergic to penicillin."


@pytest.mark.parametrize("new, asked, changes, back", [
    (f"Lives in London{REST}", JOB, [("Lives in Leeds", "Lives in London")], f"Lives in Leeds{REST}"),
    # The old name is still there, but not as the answer; what explains the change goes with it.
    (f"Alex. Lives in London (moved there from Leeds, Dec 2026){REST}", JOB,
     [("Lives in Leeds", "Lives in London (moved there from Leeds, Dec 2026)")], f"Alex. Lives in Leeds{REST}"),
    (f"Lives in London, previously Leeds,{REST}", JOB,
     [("Lives in Leeds", "Lives in London, previously Leeds")], f"Lives in Leeds,{REST}"),
    (f"Alex — lives in London{REST}", JOB, [("Lives in Leeds", "lives in London")], f"Alex — lives in Leeds{REST}"),
    ("Lives in Leeds with a partner and two cats. Works for Beacon in London as a sound engineer.", JOB,
     [("Is allergic to penicillin", "")],
     "Lives in Leeds with a partner and two cats. Works for Beacon in London as a sound engineer. Is allergic to "
     "penicillin."),
    ("Lives in Leeds. Works for Beacon as a sound engineer. Is allergic to penicillin.", JOB,
     [("a partner and two cats", "")],
     "Lives in Leeds. Works for Beacon as a sound engineer. Is allergic to penicillin. A partner and two cats."),
    # Nothing to say: all of it is there in other words, or the person spoke of it.
    ("Name: Alex. Allergic to penicillin. Lives in Leeds with two cats and a partner; works for Beacon in London as a "
     "sound engineer.", JOB, [], ""),
    (HOME.replace("Leeds", "Bristol"), "I live in Bristol now.", [], ""),
    (f"{HOME} His brother lives in London.", "My brother lives in London.", [], ""),
])
def test_what_a_rewrite_changed_unasked_is_named_and_can_be_put_back(new, asked, changes, back) -> None:
    found = statements.unasked(f"Named Alex. {HOME}", new, asked, "User Alex")
    assert [(change.said, change.now) for change in found] == changes
    assert [statements.put_back(new, change) for change in found] == ([back] if back else [])


def test_nothing_is_put_back_where_the_memory_says_something_else_by_now() -> None:
    change = statements.Change("Lives in Leeds", "Lives in York")
    assert statements.put_back("Lives in Yorkshire.", change) is None
    assert statements.put_back("Lives in York. Ida: Lives in York.", change) is None


def test_a_fact_that_changes_nothing_only_adds() -> None:
    assert statements.added("Speaks French.", "Speaks Spanish.") == "Speaks French. Speaks Spanish."


@pytest.fixture
def stack(tmp_path, monkeypatch, reload_for_data_dir):
    kg, evolution, reconcile, dream = reload_for_data_dir(
        tmp_path / "data", "row_bot.knowledge_graph", "row_bot.memory_evolution", "row_bot.memory_reconcile",
        "row_bot.dream_cycle")
    kg._skip_reindex = True
    monkeypatch.setattr(kg, "semantic_search", lambda *_args, **_kwargs: [])
    return SimpleNamespace(kg=kg, evolution=evolution, reconcile=reconcile, dream=dream, monkeypatch=monkeypatch)


def _learn(stack, subject: str, fact: str, action: str, text: str = ""):
    def invoke(_prompt: str) -> str:
        saved = stack.kg.find_by_subject(None, subject)["id"]
        return json.dumps({"decisions": [
            {"fact": 1, "action": action, "memory_id": saved, "subject": "", "text": text}]})
    [outcome] = stack.reconcile.reconcile([stack.reconcile.NewMemory("person", subject, fact)], invoke=invoke)
    return outcome


@pytest.mark.parametrize("action, text", [("supersede", ""), ("update", NEW)])
def test_a_new_fact_never_takes_an_unrelated_one_with_it(stack, action, text) -> None:
    mara = stack.kg.save_entity("person", "Mara", BOTH)

    outcome = _learn(stack, "Mara", NEW, action, text)

    saved = stack.kg.get_entity(mara["id"])
    assert (outcome.action, outcome.entity_id) == ("update", mara["id"])
    assert saved["description"] == f"{BOTH} {NEW}"
    assert stack.evolution.get_properties(saved).get("status", "active") == "active"


@pytest.mark.parametrize("who", ["Mara", "User"])
def test_one_job_after_another_leaves_one_and_a_repeat_changes_nothing(stack, who) -> None:
    saved = stack.kg.save_entity("person", who, BOTH)["id"]
    for fact in (NEW, "Works for Cedar.", "Works for Cedar.", "Now works for Cedar."):
        outcome = _learn(stack, who, fact, "supersede")
    said = stack.kg.get_entity(saved)

    assert (outcome.action, outcome.entity_id) == ("skip", saved)
    assert said["description"] == f"{BOTH} Works for Cedar."
    assert stack.evolution.get_properties(said).get("status", "active") == "active"


def test_the_persons_record_takes_a_repeat_the_model_calls_new_only_once(stack) -> None:
    user = stack.kg.save_entity("person", "User", f"{BOTH} {NEW}")["id"]

    assert _learn(stack, "User", "Works for Beacon.", "add").action == "skip"
    assert stack.kg.get_entity(user)["description"] == f"{BOTH} {NEW}"


def test_a_correction_that_keeps_the_rest_is_taken_as_written(stack) -> None:
    mara = stack.kg.save_entity("person", "Mara", BOTH)
    corrected = "Works for Beacon and is allergic to penicillin."

    _learn(stack, "Mara", NEW, "update", corrected)

    assert stack.kg.get_entity(mara["id"])["description"] == corrected


def test_the_persons_record_loses_not_even_a_short_statement(stack) -> None:
    said = "Lives in Leeds with two cats. Is allergic to penicillin. Works for Anvil."
    user = stack.kg.save_entity("person", "User", said)

    _learn(stack, "User", NEW, "update", "Lives in Leeds with two cats. Works for Beacon.")

    assert stack.kg.get_entity(user["id"])["description"] == f"{said} {NEW}"


def test_a_fact_that_says_more_than_the_saved_one_is_not_skipped(stack) -> None:
    mara = stack.kg.save_entity("person", "Mara", "Works for Beacon.")

    outcome = _learn(stack, "Mara", "Is employed at Beacon and is allergic to penicillin.", "skip")

    assert "penicillin" in stack.kg.get_entity(outcome.entity_id)["description"]
    assert stack.kg.get_entity(mara["id"]) is not None


def test_dream_cycle_joins_and_replaces_only_when_nothing_is_lost(stack) -> None:
    older, newer = (stack.kg.get_entity(stack.kg.save_entity("person", name, text)["id"])
                    for name, text in (("Mara", BOTH), ("Mara Ellis", NEW)))

    assert stack.dream._supersede(older, newer, 0.9) is None
    stack.monkeypatch.setattr(stack.dream, "_llm_call", lambda *_args, **_kwargs: NEW)
    assert stack.dream._merge_entities(older, newer) is None
    assert stack.kg.get_entity(older["id"])["description"] == BOTH and stack.kg.get_entity(newer["id"]) is not None

    stack.monkeypatch.setattr(stack.dream, "_llm_call", lambda *_args, **_kwargs: f"{BOTH[:-1]}. {NEW}")
    assert stack.dream._merge_entities(older, newer) is not None


@pytest.mark.parametrize("written", [
    "Works for Anvil, and in the evenings sings in a choir by the river in Leeds.",  # the allergy is gone
    f"{BOTH} Has a dog named Orbrie."])  # the prompt's own example
def test_dream_cycle_never_fills_out_a_memory_at_the_cost_of_what_it_said(stack, written) -> None:
    mara = stack.kg.get_entity(stack.kg.save_entity("person", "Mara", BOTH)["id"])
    stack.monkeypatch.setattr(stack.dream, "_llm_call", lambda *_args, **_kwargs: written)

    heard = ["Mara works for Anvil and in the evenings sings in a choir by the river in Leeds. She has a dog."]
    assert stack.dream._enrich_entity(mara, heard) is None
    assert stack.kg.get_entity(mara["id"])["description"] == BOTH
