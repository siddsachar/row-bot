"""A skill edit never writes over later changes to its skill (L-c). Learning's skill edit is a whole new text for
the skill, written against what the skill said when it was drafted. When the skill changed since, by the person,
an agent or a sandbox, Use (the person's or automatic mode's) refuses it and it waits for Test again; when the
skill changed after the edit went in, Undo refuses and keeps the later words. Unchanged skills use and undo exactly
as before."""

from __future__ import annotations

import json

import pytest
from langchain_core.messages import AIMessage

from row_bot import evolution
from row_bot.learning import changes, diagnosis
from row_bot.learning.packs import visible_tasks
from row_bot.learning.spending import TokenMeter
from row_bot.learning.store import LearningStore
from tests.fixtures.learning import CapturedWork, save_learning_settings
from tests.fixtures.learning_eval import ScriptedClient, guidance_of, oracle

pytestmark = pytest.mark.subsystem

ROTA = "1. Open the rota file.\n2. Say who is on shift."
DRAFTED = "1. Open the newest approved rota file.\n2. Say who is on shift and which file you read."
PERSON = "1. Open the rota file.\n2. Say who is on shift.\n3. Mention anyone on call."
PLAN = changes.TestPlan(own=0, other=0, visible_own=6, visible_other=0, hidden_own=0, harder_own=0,
                        repeats=1, runtime=False)


@pytest.fixture
def library(learning_on, reload_for_data_dir):
    """The data folder's own skill library, holding one skill of the person's."""

    (skills,) = reload_for_data_dir(learning_on, "row_bot.skills")
    skills.create_skill(name="rota_lookup", display_name="Rota lookup", icon="calendar",
                        description="Find who is on shift.", instructions=ROTA)
    return skills


@pytest.fixture
def store(learning_on, clock):
    return LearningStore(learning_on, clock=clock)


@pytest.fixture
def work(writer, chats, clock):
    return CapturedWork(writer, chats, clock)


def _says(library) -> str:
    return library.get_skill("rota_lookup").instructions


def _edited_by_the_person(library, text: str = PERSON) -> None:
    library.update_skill(name="rota_lookup", instructions=text)


def _draft(work, store, clock) -> str:
    """The night's diagnosis drafts an edit of the rota skill from two corrected lookups."""

    for index in range(2):
        work.turn(f"chat-{index}", f"According to the rota, who is on shift {index}?", "Sam.", tool=False,
                  person_message=True)
        work.turn(f"chat-{index}", "No, that's the old rota.", "Alex.", tool=False, person_message=True)
    clock.advance(3600.0)
    answer = {"finding": "The rota skill reads an old file.", "change": "patch_skill", "title": "Read the newest rota",
              "skill_name": "rota_lookup", "instructions": DRAFTED}
    diagnosis.run(store, client=ScriptedClient(lambda *_: AIMessage(content=json.dumps(answer))),
                  night="2027-01-16", context="")
    [proposal] = diagnosis.drafts(store)
    return str(proposal["id"])


def _tested(store, change: str) -> changes.Result:
    """Its test, on six document lookups it hadn’t seen (enough to tell): right with the change, wrong without it."""

    tasks = [task for task in visible_tasks() if task.verifier.kind != "code_tests"]

    def when(messages, _task):
        return "reference" if "Guidance from earlier work" in guidance_of(messages) else "decoy"

    client = ScriptedClient(oracle(tasks, when=when), tokens=(2_000, 100))
    return changes.Tester(store=store, client=client, plan=PLAN, meter=lambda: TokenMeter(50_000_000),
                          main_ref=lambda: "", container=lambda: False).test(change)


def _ready(work, store, clock) -> str:
    change = _draft(work, store, clock)
    assert _tested(store, change).verdict == "better"
    assert changes.view_state(changes.get(change)) == "ready"
    return change


def test_a_skill_edit_nobody_overtook_goes_in_and_undoes_exactly(library, work, store, clock):
    change = _ready(work, store, clock)

    assert changes.view_state(changes.use(change)) == "in_use"
    assert _says(library) == DRAFTED

    undone = changes.undo(change)

    assert _says(library) == ROTA
    assert changes.view_state(undone) == "not_used" and changes.block(undone)["state"] == "undone"


def test_use_after_the_skill_changed_is_refused_keeps_the_later_words_and_waits_for_test_again(
        library, work, store, clock):
    change = _ready(work, store, clock)
    _edited_by_the_person(library)

    with pytest.raises(changes.ChangeError) as refused:
        changes.use(change)

    assert refused.value.code == "skill_changed"
    assert _says(library) == PERSON
    assert changes.view_state(changes.get(change)) == "edited"
    assert change not in [item["id"] for item in changes.due()]  # the night doesn't test it again by itself

    # Test again tries the change on what the skill says now; a better test makes it Ready, and Use goes ahead.
    changes.test_again(change)
    assert changes.view_state(changes.get(change)) == "waiting_to_test"
    assert _tested(store, change).verdict == "better"
    assert changes.view_state(changes.use(change)) == "in_use" and _says(library) == DRAFTED
    changes.undo(change)
    assert _says(library) == PERSON  # the backup taken when it went in: the person's words


def test_a_skill_edited_again_after_test_again_is_refused_again(library, work, store, clock):
    change = _ready(work, store, clock)
    _edited_by_the_person(library)
    with pytest.raises(changes.ChangeError):
        changes.use(change)
    changes.test_again(change)
    assert _tested(store, change).verdict == "better"

    _edited_by_the_person(library, PERSON + "\n4. Say when the rota was last updated.")

    with pytest.raises(changes.ChangeError) as refused:
        changes.use(change)
    assert refused.value.code == "skill_changed" and "4. Say when" in _says(library)


def test_automatic_mode_never_uses_a_skill_edit_whose_skill_changed_and_leaves_it_for_a_new_test(
        library, work, store, clock, learning_on):
    save_learning_settings(learning_on, apply_mode="automatic")
    change = _draft(work, store, clock)
    _edited_by_the_person(library)  # after it was drafted, before tonight's test

    assert _tested(store, change).verdict == "better"  # better, so automatic mode tries to use it

    assert _says(library) == PERSON
    proposal = changes.get(change)
    assert changes.view_state(proposal) == "edited" and changes.block(proposal).get("used_by") is None


def test_automatic_mode_still_uses_a_skill_edit_whose_skill_nobody_changed(library, work, store, clock, learning_on):
    save_learning_settings(learning_on, apply_mode="automatic")
    change = _draft(work, store, clock)

    assert _tested(store, change).verdict == "better"

    assert _says(library) == DRAFTED
    assert changes.block(changes.get(change))["used_by"] == "automatic"


def test_undo_after_the_skill_changed_keeps_the_change_in_use_and_the_later_words(library, work, store, clock):
    change = _ready(work, store, clock)
    changes.use(change)
    _edited_by_the_person(library, DRAFTED + "\n3. Mention anyone on call.")

    with pytest.raises(changes.ChangeError) as refused:
        changes.undo(change)

    assert refused.value.code == "skill_changed_since_use"
    assert _says(library) == DRAFTED + "\n3. Mention anyone on call."
    assert changes.view_state(changes.get(change)) == "in_use"

    # The person puts the skill back to what Learning wrote: Undo works again.
    _edited_by_the_person(library, DRAFTED)
    changes.undo(change)
    assert _says(library) == ROTA


def _legacy(proposal_status: str = "ready") -> str:
    """A skill edit drafted before Learning recorded what the skill said, tested better."""

    learning = {"issue": "document_lookups:corrected", "attempt_id": None, "kind_of_work": "document_lookups",
                "state": "tested", "never_automatic": False, "why": {"chats": 2, "corrections": 2},
                "test": {"verdict": "better", "rows": [], "note": "", "small": True, "tested_at": 1.0}}
    return str(evolution.create_proposal(
        insight_ids=[], proposal_type="patch_skill", title="Read the newest rota", rationale="found",
        payload={"target_skill": "rota_lookup", "updated_instructions": DRAFTED, "learning": learning},
        status=proposal_status, dedupe=False)["id"])


def test_a_ready_skill_edit_drafted_before_learning_kept_the_skill_needs_test_again(library, store):
    change = _legacy()

    with pytest.raises(changes.ChangeError) as refused:
        changes.use(change)

    assert refused.value.code == "skill_changed" and _says(library) == ROTA
    assert changes.view_state(changes.get(change)) == "edited"
    changes.test_again(change)
    assert changes.view_state(changes.get(change)) == "waiting_to_test"


def test_a_skill_edit_used_before_learning_kept_what_it_wrote_undoes_only_while_the_skill_says_that(library, store):
    # Put into use the way Learning did before this fix: applied with its backup, nothing else kept.
    change = _legacy()
    applied = evolution.apply_proposal(change, require_approval=False, approved_by_user=True)
    assert applied["ok"] and _says(library) == DRAFTED
    evolution.update_learning(change, {"used_by": "person", "rollback_ref": applied["action_run"]["rollback_ref"]},
                              status="applied")
    _edited_by_the_person(library)

    with pytest.raises(changes.ChangeError) as refused:
        changes.undo(change)

    assert refused.value.code == "skill_changed_since_use" and _says(library) == PERSON
    # Back to what Learning wrote, Undo puts the backup back.
    _edited_by_the_person(library, DRAFTED)
    changes.undo(change)
    assert _says(library) == ROTA
