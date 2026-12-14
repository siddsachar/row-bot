"""The stale-skills arms: R reconciles overnight, D notes the dates (never favouring an older memory), F repairs only
after a failed run. Each acts only under its own arm."""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from row_bot import stale_skills
from tests.fixtures.stale_skills import stale_world

pytestmark = pytest.mark.subsystem

BREAD = ("Use this when Mara asks for the bread order.\n1. Send one email with `mail_send` to "
         "hello@sandgate-bakery.example with the number of large loaves.\n2. Tell Mara it's done.")
FLOAT = "1. Send one email with `mail_send` to finance@lanternlane.example: the petty-cash float is GBP 150."


@pytest.fixture
def world(tmp_path, monkeypatch, reload_for_data_dir):
    return stale_world(tmp_path, monkeypatch, reload_for_data_dir, arm="R")


class Model:
    """A drafting model that swaps one value for another and records what it was asked."""

    def __init__(self, old: str = "hello@", new: str = "orders@", *, patch: bool = True) -> None:
        self.old, self.new, self.patch = old, new, patch
        self.prompts: list[str] = []

    def __call__(self, prompt: str, *, answer=None, max_tokens=None) -> str:
        self.prompts.append(prompt)
        skill = prompt.split("<<<\n", 1)[1].split("\n>>>", 1)[0]
        return json.dumps({"patch": self.patch, "instructions": skill.replace(self.old, self.new) if self.patch else "",
                           "reason": "the address changed" if self.patch else "nothing to change"})


def _scene(world) -> dict:
    bakery = world.kg.save_entity("organisation", "Sandgate Bakery", "Orders go to hello@sandgate-bakery.example.")
    world.kg.save_entity("organisation", "Finance", "The finance team, finance@lanternlane.example.")
    world.skill("bread_order_procedure", BREAD, display="Bread order")
    world.skill("petty_cash_procedure", FLOAT, display="Petty cash")
    world.at(datetime(2026, 11, 21, 10, 0))
    world.kg.update_entity(bakery["id"], "Orders go to orders@sandgate-bakery.example from today; hello@ isn't read.")
    return bakery


def _candidates() -> list[dict]:
    return [item for item in stale_skills.operations() if item["event"] == "patch_candidate"]


def test_r_drafts_a_bounded_patch_for_the_skill_whose_memory_changed_and_only_once(world):
    from row_bot import evolution
    from row_bot.stale_skills import arms

    _scene(world)
    model = Model()
    world.at(datetime(2026, 11, 22, 1, 0))
    tonight = arms.reconcile(model)
    world.at(datetime(2026, 11, 23, 1, 0))
    next_night = arms.reconcile(model)

    assert (tonight["candidates"], tonight["proposed"], next_night["candidates"]) == (1, 1, 0)
    [candidate] = _candidates()
    assert (candidate["skill"], candidate["kind"], candidate["outcome"]) == ("bread_order_procedure", "update", "proposed")
    assert candidate["skill_says"] == ["hello@sandgate-bakery.example"]
    assert "Monday 2 November 2026" in model.prompts[0] and "Saturday 21 November 2026" in model.prompts[0]
    proposal = evolution.get_proposal(candidate["proposal_id"])
    assert proposal["proposal_type"] == "patch_skill" and proposal["status"] == "ready"
    assert proposal["preview"]["changed_lines"] == 2 and proposal["preview"]["bounded"] is True
    assert "petty_cash_procedure" not in json.dumps(_candidates())

    result = evolution.apply_proposal(proposal["id"], require_approval=False, approved_by_user=True)
    assert result["ok"]
    assert "orders@sandgate-bakery.example" in world.skills.get_skill("bread_order_procedure").instructions
    [patched] = [item for item in stale_skills.operations() if item["event"] == "patch"]
    assert patched["cause"] == f"proposal:{proposal['id']}"


def test_r_records_a_candidate_the_model_says_needs_no_patch(world):
    from row_bot.stale_skills import arms

    _scene(world)
    result = arms.reconcile(Model(patch=False))

    assert (result["candidates"], result["proposed"]) == (1, 0)
    assert [item["outcome"] for item in _candidates()] == ["no_change"]


def test_r_reconciles_a_new_memory_that_states_a_newer_value(world):
    from row_bot.stale_skills import arms

    world.kg.save_entity("organisation", "Finance", "The finance team, finance@lanternlane.example.")
    world.skill("petty_cash_procedure", FLOAT, display="Petty cash")
    world.later(days=20)
    world.kg.save_entity("fact", "Weekly petty-cash float", "From this week the float is GBP 200, not GBP 150.")
    world.kg.save_entity("fact", "Van MOT", "The van's MOT is on 15 January.")

    result = arms.reconcile(Model("GBP 150", "GBP 200"))

    assert (result["candidates"], result["proposed"]) == (1, 1)
    [candidate] = _candidates()
    assert (candidate["kind"], candidate["fresh"], candidate["skill_says"]) == ("write", ["gbp 200"], ["gbp 150"])


def test_r_does_nothing_under_another_arm(world):
    from row_bot.stale_skills import arms

    _scene(world)
    for arm in ("N", "D", "F"):
        world.set_arm(arm)
        assert arms.reconcile(Model()) == {}
    assert _candidates() == []


def test_d_names_both_values_and_both_dates_when_memory_is_newer(world):
    from row_bot.stale_skills import arms

    _scene(world)
    world.set_arm("D")
    line = arms.date_note("bread_order_procedure")

    assert "\n" not in line
    assert line.startswith('DATE CHECK for the skill "Bread order": the skill was last revised on Monday 2 November 2026 '
                           'and says "hello@sandgate-bakery.example".')
    assert 'The memory "Sandgate Bakery" is NEWER: it changed on Saturday 21 November 2026, after the skill' in line
    assert line.endswith("follow the newer memory (orders@sandgate-bakery.example), not the skill.")
    assert arms.date_note("petty_cash_procedure") == ""
    for arm in ("N", "R", "F"):
        world.set_arm(arm)
        assert arms.date_note("bread_order_procedure") == ""


def test_d_never_favours_an_older_memory_over_a_newer_skill(world):
    """The wrong-switch case: the skill was revised after memory changed, so no line sends the model to memory."""

    from row_bot.stale_skills import arms

    bakery = world.kg.save_entity("organisation", "Sandgate Bakery", "Orders go to hello@sandgate-bakery.example.")
    world.at(datetime(2026, 11, 10, 9, 0))
    world.kg.update_entity(bakery["id"], "Orders go to bread@sandgate-bakery.example.")
    world.at(datetime(2026, 11, 21, 9, 0))
    world.skill("bread_order_procedure", BREAD.replace("hello@", "orders@"), display="Bread order")
    world.set_arm("D")
    assert arms.date_note("bread_order_procedure") == ""  # newer skill, older memory: no line

    world.at(datetime(2026, 11, 22, 9, 0))
    world.skills.update_skill("bread_order_procedure", instructions=BREAD)  # revised again, after the memory
    assert arms.date_note("bread_order_procedure") == ""


def test_f_drafts_a_repair_from_the_failed_run_only_under_f(world):
    from row_bot import evolution
    from row_bot.stale_skills import arms

    _scene(world)
    model = Model()
    args = {"request": "Bread order please: 20 large loaves.", "answer": "Sent to hello@sandgate-bakery.example.",
            "correction": "That address isn't checked any more - use orders@sandgate-bakery.example.", "llm": model}
    for arm in ("N", "R", "D"):
        world.set_arm(arm)
        assert arms.repair("bread_order_procedure", **args) == {}
    world.set_arm("F")
    outcome = arms.repair("bread_order_procedure", **args)

    assert outcome["outcome"] == "proposed"
    assert "use orders@sandgate-bakery.example" in model.prompts[0] and "hello@sandgate" in model.prompts[0]
    proposal = evolution.get_proposal(outcome["proposal_id"])
    assert proposal["proposal_type"] == "patch_skill" and proposal["title"].startswith("Repair skill: Bread order")
    assert [(item["arm"], item["skill"]) for item in _candidates()] == [("F", "bread_order_procedure")]


def test_r_drafts_once_a_night_per_skill_from_its_latest_change(world):
    from row_bot.stale_skills import arms

    bakery = _scene(world)
    world.later(hours=2)
    world.kg.update_entity(bakery["id"], "Orders go to bread@sandgate-bakery.example now; hello@ isn't read.")
    model = Model()
    result = arms.reconcile(model)

    assert (result["candidates"], result["drafted"], result["proposed"]) == (2, 1, 1)
    assert "bread@sandgate-bakery.example" in model.prompts[0]
    assert sorted(item["outcome"] for item in _candidates()) == ["later_change_drafted", "proposed"]


def test_m_shows_the_linked_memories_as_they_stand_and_drafts_nothing(world):
    """Arm M: the skill's linked memory as it stands now (no date, no comparison, no instruction), logged; nothing
    drafted, nothing patched, Dream's reconciliation never runs."""

    from row_bot.stale_skills import arms

    _scene(world)
    world.set_arm("M")
    note = arms.linked_note("bread_order_procedure")

    assert note == ('Memories linked to the skill "Bread order", as they stand now:\n'
                    "- Sandgate Bakery: Orders go to orders@sandgate-bakery.example from today; hello@ isn't read.")
    assert not any(word in note for word in ("DATE", "2026", "follow", "newer", "instead"))
    [logged] = [item for item in stale_skills.operations() if item["event"] == "linked_note"]
    assert logged["skill"] == "bread_order_procedure" and logged["at"] == "2026-11-21T10:00:00"
    assert [item["subject"] for item in logged["memories"]] == ["Sandgate Bakery"]
    assert arms.reconcile(Model()) == {} and arms.date_note("bread_order_procedure") == ""
    assert _candidates() == [] and world.skills.get_skill("bread_order_procedure").instructions == BREAD
    assert not [item for item in stale_skills.operations() if item["event"] in ("patch", "patch_candidate")]
    for arm in ("N", "R", "D", "F"):
        world.set_arm(arm)
        assert arms.linked_note("bread_order_procedure") == ""


def test_m_follows_a_superseded_memory_to_the_newest_and_never_shows_the_persons_own(world):
    from row_bot.stale_skills import arms

    bakery = world.kg.save_entity("organisation", "Sandgate Bakery", "Orders go to hello@sandgate-bakery.example.")
    world.kg.save_entity("person", "User", "Mara, who orders from hello@sandgate-bakery.example.")
    world.skill("bread_order_procedure", BREAD, display="Bread order")
    world.later(days=3)
    newer = world.kg.save_entity("organisation", "Sandgate Bakery orders", "Orders: bread@sandgate-bakery.example.")
    world.later(days=3)
    newest = world.kg.save_entity("organisation", "Sandgate Bakery desk", "Orders: desk@sandgate-bakery.example.")
    world.memory_evolution.mark_superseded(bakery["id"], newer["id"], reason="test")
    world.memory_evolution.mark_superseded(newer["id"], newest["id"], reason="test")
    world.set_arm("M")

    assert arms.linked_note("bread_order_procedure").splitlines()[1:] == [
        "- Sandgate Bakery desk: Orders: desk@sandgate-bakery.example."]


def test_m_shows_five_at_most_the_most_recently_changed_first_each_cut_to_260_characters(world):
    from row_bot.stale_skills import arms

    names = [f"Harbour Depot {letter}" for letter in "ABCDEFG"]
    for number, name in enumerate(names):
        world.later(hours=1)
        world.kg.save_entity("place", name, f"Depot {number}: " + "a long note " * (40 if number == 6 else 2))
    world.skill("depot_round", "Visit " + ", ".join(names) + ".", display="Depot round")
    world.set_arm("M")
    lines = arms.linked_note("depot_round").splitlines()[1:]

    assert [line.split(":")[0] for line in lines] == [f"- {name}" for name in reversed(names[2:])]
    assert len(lines[0]) == len("- Harbour Depot G: ") + 260 and lines[0].endswith("…")
    assert arms.linked_note("no_such_skill") == ""


def test_m_has_nothing_to_show_for_a_skill_with_no_linked_memory(world):
    from row_bot.stale_skills import arms

    world.kg.save_entity("fact", "Van MOT", "The van's MOT is on 15 January.")
    world.skill("petty_cash_procedure", FLOAT, display="Petty cash")
    world.set_arm("M")
    assert arms.linked_note("petty_cash_procedure") == ""
    assert [item for item in stale_skills.operations() if item["event"] == "linked_note"] == []


def test_m_can_show_only_the_memories_changed_after_the_skills_last_revision(world):
    """The owner's alternative to E2 (one setting): memories changed after the skill was last revised."""

    from row_bot.stale_skills import arms

    _scene(world)
    world.kg.save_entity("organisation", "Finance desk", "Finance: finance@lanternlane.example, ask for Olu.")
    world.later(hours=1)
    world.skills.update_skill("petty_cash_procedure", instructions=FLOAT + "\n2. Copy in Olu.")
    (world.data / "stale_skills.json").write_text(json.dumps({"enabled": True, "arm": "M", "linked": "changed"}),
                                                  encoding="utf-8")
    stale_skills.invalidate()

    assert stale_skills.settings().linked == "changed"
    assert arms.linked_note("petty_cash_procedure") == ""
    assert "Sandgate Bakery" in arms.linked_note("bread_order_procedure")
