"""The step-matched study (PREREG-STEPMATCH.md, version 1): one row per target (sft-1000's own split first), the
pass-count override, the step check (passing and refusing) and §4.5's slot rules; the new arms trained in §4.6's order
with the seed study's training, the arms evaluated in their fixed order with an empty slot skipped; the
training-level pooled t, Welch, the permutation over trainings and Holm on known inputs; the plan's cells under each
decision; the draft's refusal of a real run; and the dry run end to end."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.e2e.learning.scaling import (
    replicate,
    replicate_worker,
    runner,
    seeds,
    seeds_worker,
    stepmatch,
    stepmatch_analysis,
    stepmatch_worker,
    study,
)
from tests.e2e.learning.scaling import worker as study_worker
from tests.e2e.learning.scaling.design import Design
from tests.e2e.learning.seeded import scratch

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

PROVIDER = "custom_openai_row-bot-personal-row-bot"
BUILD = {"commit": "a" * 40, "code_hash": "1" * 64}


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    (folder / ".row-bot").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: folder))
    monkeypatch.setenv(scratch.PROTECT_ENV, str(tmp_path / "backups"))
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "row-bot-data"))  # restored after the test
    return folder


#: A made-up block without generating it (the generator's own counts are the slow test's): two ledger tasks among
#: them, so the plan's ledger count is seen counting.
QUICK = {"mara-d451-0": ("mara", 451, "fact_lookup", False), "mara-d451-1": ("mara", 451, "arithmetic", True),
         "wren-d452-0": ("wren", 452, "issue_label", False), "idris-d460-0": ("idris", 460, "ledger_total", False),
         "idris-d461-0": ("idris", 461, "ledger_json", True)}


@pytest.fixture
def quick_block(monkeypatch):
    fresh = {task: {"person": person, "day": day, "cluster": f"{person}/d{day}", "template": template,
                    "repeated": repeated} for task, (person, day, template, repeated) in QUICK.items()}
    monkeypatch.setattr(replicate, "unchanged_days", lambda design: {"unchanged": True, "by_person": {}})
    monkeypatch.setattr(replicate, "fresh_block", lambda design: dict(fresh))
    return fresh


def _dry(tmp_path: Path, *extra: str) -> SimpleNamespace:
    return stepmatch.parse(["--dry-run", "--out", str(tmp_path / "out"), "--scratch", str(tmp_path / "scratch"),
                            *extra])


# ── One target a row (§4.1) ──────────────────────────────────────────────────

ROW = {"tools": [{"type": "function", "function": {"name": "calculator"}}], "messages": [
    {"role": "system", "content": "You are Row-Bot."},
    {"role": "user", "content": "Add 1 and 1, then 2 and 2."},
    {"role": "assistant", "content": "", "weight": 1, "tool_calls": [{"id": "c1", "type": "function"}]},
    {"role": "tool", "content": "2", "tool_call_id": "c1"},
    {"role": "assistant", "content": "", "weight": 1, "tool_calls": [{"id": "c2", "type": "function"}]},
    {"role": "tool", "content": "4", "tool_call_id": "c2"},
    {"role": "assistant", "content": "2 and 4.", "weight": 1},
    {"role": "user", "content": "Thanks."},
    {"role": "assistant", "content": "You're welcome.", "weight": 0}]}  # a subset's trimmed tail: context only


def test_one_target_rows_give_each_target_its_own_row_with_the_earlier_steps_as_context():
    source = json.loads(json.dumps(ROW))

    rows = stepmatch.one_target_rows(ROW)

    assert len(rows) == 3  # the weight-0 tail makes no row
    for number, (row, end) in enumerate(zip(rows, (2, 4, 6)), start=1):
        assert row["tools"] == ROW["tools"]
        assert len(row["messages"]) == end + 1  # every message before target k, then target k, nothing after
        assert [item["role"] for item in row["messages"]] == [item["role"] for item in ROW["messages"][:end + 1]]
        assert [item.get("weight") for item in row["messages"] if item["role"] == "assistant"] == [0] * (number - 1) + [1]
        assert {key: value for key, value in row["messages"][-1].items() if key != "weight"} == {
            key: value for key, value in ROW["messages"][end].items() if key != "weight"}
        assert [item for item in row["messages"] if item["role"] != "assistant"] == [
            item for item in ROW["messages"][:end] if item["role"] != "assistant"]  # the rest as it was
    assert ROW == source  # the source row is never changed


def _example(index: int, targets: int, day: int):
    from row_bot.learning.training import dataset

    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": f"request {index}"}]
    for number in range(targets):
        messages += [{"role": "assistant", "content": f"step {number}", "weight": 1}]
    return dataset.Example(id=f"ep_{index:02d}", conversation_id=f"thread-{index}", thread_id=f"thread-{index}",
                           started_at=float(1_700_000_000 + day), provider="codex", historical=False,
                           row={"messages": messages}, estimated_tokens=900, tokens=800 + index)


def test_sft_one_keeps_the_source_rows_own_split_where_splitting_the_new_rows_would_change_it(home):
    """The product's split takes the newest conversations to a tenth of the *rows*: on sft-1000's 217 rows that is 21
    rows (122 targets), on their 1,000 one-target rows another set. §4.1 keeps sft-1000's own."""

    recipe = study_worker.recipe_for(Design())
    # Ten conversations, one row each, 29 targets; the newest two hold one target each.
    examples = [_example(index, targets, day) for index, (targets, day) in
                enumerate([(2, 1), (5, 2), (1, 3), (6, 4), (2, 5), (1, 6), (7, 7), (3, 8), (1, 9), (1, 10)])]
    source = study_worker.Trainer.compiled(None, examples, recipe)  # type: ignore[arg-type]
    assert [item.id for item in source.validation] == ["ep_09"]  # the newest row: a tenth of ten

    rows = stepmatch.one_target_split(source)

    assert [item.id for item in rows.validation] == ["ep_09/t1"]
    assert {item.id.split("/")[0] for item in rows.train} == {item.id for item in source.train}
    assert (len(rows.train), len(rows.validation)) == (28, 1)
    assert all(item.tokens is None and item.estimated_tokens == 809 for item in rows.validation)
    trainer = stepmatch_worker.StepTrainer.__new__(stepmatch_worker.StepTrainer)
    compiled = trainer.compiled(rows, recipe)
    assert [item.id for item in compiled.validation] == ["ep_09/t1"]
    assert recipe.steps_for(compiled.examples) == 21  # ⌈28 / 4⌉ × 3
    # Splitting the 29 new rows instead would hold back a tenth of them, two: ep_08's row as well, not sft-1000's split.
    resplit = study_worker.Trainer.compiled(None, list(rows), recipe)  # type: ignore[arg-type]
    assert sorted(item.id for item in resplit.validation) == ["ep_08/t1", "ep_09/t1"]


# ── The pass-count override and the step check (§4.2, §4.5) ──────────────────


def test_the_pass_count_override_changes_the_recipes_passes_and_nothing_else(home):
    certified = study_worker.recipe_for(Design())

    long = study_worker.recipe_for(Design(), seed=20261206, epochs=14)

    assert long.epochs == 14 and certified.epochs == 3
    assert dataclasses.replace(long, epochs=3, settings={**long.settings, "seed": 3407}) == certified
    assert long.spec()["settings"]["passes"] == 14 and long.name == certified.name
    assert long.steps_for(196) == 686 and certified.steps_for(878) == 660 and certified.steps_for(196) == 147
    for passes in (0, 101):
        with pytest.raises(scratch.ScratchError, match="1-100"):
            study_worker.recipe_for(Design(), epochs=passes)


def _entry(steps: int, kept: int, of: int) -> dict:
    return {"state": "ready", "steps": steps, "kept_pass": {"pass": kept, "of": of, "losses": [], "failed": []}}


@pytest.mark.parametrize(("method", "entry", "matched", "steps"), [
    ("sft-one", _entry(660, 3, 3), True, 660),
    ("sft-one", _entry(660, 2, 3), False, 440),   # walked back to pass 2: 440 steps
    ("sft-long", _entry(686, 14, 14), True, 686),
    ("sft-long", _entry(686, 13, 14), True, 637),
    ("sft-long", _entry(686, 12, 14), False, 588),  # below 610
    ("dagger", _entry(678, 2, 3), None, 452),      # not a step-matched method: not checked
])
def test_the_step_check_passes_a_kept_pass_of_at_least_610_steps_and_refuses_one_below(method, entry, matched, steps):
    found = stepmatch.step_check(entry, method, stepmatch.DESIGN)

    assert (found["matched"], found["kept_steps"], found["floor"]) == (matched, steps, 610)
    assert ("why" in found) is (matched is False)


def test_d3_last_counts_only_the_last_pass_of_sft_long():
    last = stepmatch.decide(stepmatch.DESIGN, ["D3=last"])

    assert stepmatch.step_check(_entry(686, 13, 14), "sft-long", last)["matched"] is False
    assert stepmatch.step_check(_entry(686, 14, 14), "sft-long", last)["matched"] is True
    assert stepmatch.step_check(_entry(660, 3, 3), "sft-one", last)["matched"] is True


def test_a_training_whose_planned_steps_arent_the_drafts_is_refused():
    stepmatch.check_planned("sft-one", 660, stepmatch.DESIGN)
    stepmatch.check_planned("sft-long", 686, stepmatch.DESIGN)

    for method, steps in (("sft-one", 663), ("sft-long", 637)):
        with pytest.raises(stepmatch.StepMismatch, match="not the"):
            stepmatch.check_planned(method, steps, stepmatch.DESIGN)
    other = stepmatch.decide(stepmatch.DESIGN, ["D4=dagger-requests"])  # no figure: §4.5's floor only
    stepmatch.check_planned("sft-one", 700, other)
    with pytest.raises(stepmatch.StepMismatch, match="fewer than"):
        stepmatch.check_planned("sft-one", 600, other)


# ── The decisions and the plan ───────────────────────────────────────────────


def test_each_open_decision_is_one_setting_and_a_real_stage_refuses_another(tmp_path, home):
    chosen = stepmatch.decide(stepmatch.DESIGN, ["D1=a", "D2=seeds", "D3=last", "D4=dagger-requests", "D5=welch",
                                                 "d6=no"])

    assert (chosen.trainings, chosen.block, chosen.sft_long_pass, chosen.sft_one_targets, chosen.primary,
            chosen.reevaluate_sft) == ("A", "seeds", "last", "dagger-requests", "welch", False)
    assert all(item["as_recommended"] for item in stepmatch.decisions(stepmatch.DESIGN).values())
    for wrong in ("D7=A", "D1=D", "D6=maybe", "D1"):
        with pytest.raises(scratch.ScratchError):
            stepmatch.decide(stepmatch.DESIGN, [wrong])
    with pytest.raises(scratch.ScratchError, match="--plan and --dry-run only"):
        stepmatch.Stepmatch(stepmatch.parse(["--out", str(tmp_path / "out"), "--scratch", str(tmp_path / "s"),
                                             "--decide", "D1=A", "train"]))


def _plan(monkeypatch, *choices: str) -> dict:
    def refuse(*_args, **_kwargs):
        raise AssertionError("--plan started a process")

    monkeypatch.setattr(study.subprocess, "Popen", refuse)
    return stepmatch.plan(stepmatch.decide(stepmatch.DESIGN, choices))


def test_the_plans_cells_are_the_drafts_eighteen_arms_in_section_4s_order(tmp_path, home, quick_block, monkeypatch,
                                                                          capsys):
    assert stepmatch.main(["--out", str(tmp_path / "out"), "--scratch", str(tmp_path / "scratch"), "--plan"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert not (tmp_path / "out").exists() and not (tmp_path / "scratch").exists()

    cells = {item["arm"]: item for item in plan["cells"]}
    assert list(cells) == ["dagger-a", "dagger-b", "dagger-c", "dagger-d", "dagger-e", *(
        f"sft-one-{letter}" for letter in "abcde"), *(f"sft-long-{letter}" for letter in "abcde"),
        "sft-a", "sft-b", "sft-c"]
    assert {arm: item["training_seed"] for arm, item in cells.items()} == {
        "dagger-a": 3407, "dagger-b": 20261122, "dagger-c": 20261123, "dagger-d": 20261216, "dagger-e": 20261217,
        **{f"sft-one-{letter}": 20261201 + index for index, letter in enumerate("abcde")},
        **{f"sft-long-{letter}": 20261206 + index for index, letter in enumerate("abcde")},
        "sft-a": 3407, "sft-b": 3408, "sft-c": 20261121}
    assert {item["steps"] for arm, item in cells.items() if arm.startswith("sft-one")} == {660}
    assert {item["steps"] for arm, item in cells.items() if arm.startswith("sft-long")} == {686}
    assert plan["order"]["train"] == [*(f"sft-one-{x}" for x in "abcde"), *(f"sft-long-{x}" for x in "abcde"),
                                      "dagger-d", "dagger-e"]
    assert plan["order"]["evaluate"] == [
        "dagger-a", "sft-one-a", "sft-long-a", "sft-a", "dagger-b", "sft-one-b", "sft-long-b", "sft-b", "dagger-c",
        "sft-one-c", "sft-long-c", "sft-c", "dagger-d", "sft-one-d", "sft-long-d", "dagger-e", "sft-one-e",
        "sft-long-e"]
    assert (plan["trainings"]["new_models"], plan["trainings"]["round_1_models"], plan["analysis"]["df"]) == (12, 2, 14)
    assert plan["runs"] == {"per_task": 3, "per_arm": 15, "arms": 18, "total": 270, "model_call_error":
                            "rerun once at once"}
    assert plan["tokens"]["chatgpt_lane"]["total"] == 8_460_313 + 8_683_383
    assert plan["block"]["days"] == [451, 530] and plan["block"]["repeated_wording"] == 2
    assert plan["task_mix"]["ledger_tasks"] == 2 and plan["task_mix"]["templates"] == 5
    assert plan["prereg"]["version"] == 1 and plan["prereg"]["state"] == "fixed"
    assert plan["prereg"]["sha256"] == "69eadd1af593c2847f49ef5998cf651d05433203ea05289af96b342de4ead3a8"


@pytest.mark.parametrize(("choices", "arms", "evaluated", "df", "new", "tokens"), [
    ((), 18, 18, 14, 12, 17_143_696),
    (("D1=A",), 12, 12, 8, 6, 0),
    (("D1=B",), 16, 16, 12, 10, 0),
    (("D6=no",), 15, 15, 12, 12, 17_143_696),
    (("D2=seeds",), 18, 12, 14, 12, 17_143_696),  # the new arms run; the six reused arms' runs are the seed study's
])
def test_each_decision_changes_the_plans_cells_runs_and_costs(home, quick_block, monkeypatch, choices, arms, evaluated,
                                                              df, new, tokens):
    plan = _plan(monkeypatch, *choices)

    assert len(plan["cells"]) == arms and plan["runs"]["arms"] == evaluated and plan["analysis"]["df"] == df
    assert plan["trainings"]["new_models"] == new and plan["tokens"]["chatgpt_lane"]["total"] == tokens
    assert len(plan["gpu_hours"]["evaluation"]) - 2 == evaluated
    if "D2=seeds" in choices:
        assert plan["block"]["days"] == [371, 450]
        assert all(item.get("runs_from") for item in plan["cells"] if item["arm"] in stepmatch.REUSED_FROM)


@pytest.mark.slow  # the generator makes 530, 450, 370 and 290 days for each of the three people (about 15 s)
def test_the_plan_counts_the_real_block_with_days_1_to_450_unchanged_and_no_ledger_tasks(home, monkeypatch):
    plan = _plan(monkeypatch)

    block = plan["block"]
    assert (block["days"], block["requests"], block["person_days"]) == ([451, 530], 474, 240)
    assert block["by_person"] == {"idris": 153, "mara": 161, "wren": 160}
    assert (block["repeated_wording"], block["new_wording"]) == (150, 324)
    assert plan["earlier_days"]["unchanged"] is True and set(plan["earlier_days"]["generations"]) == {
        "1-290", "1-370", "1-450"}
    assert plan["task_mix"]["ledger_tasks"] == 0 and plan["task_mix"]["seed_study_block"]["by_template"][
        "ledger_total"] == 30
    assert 75 < plan["gpu_hours"]["total"][0] < plan["gpu_hours"]["total"][1] < 90


# ── Training: §4.6's order, the seed study's code, §4.5's rules ──────────────


class _Trainer(stepmatch_worker.StepTrainer):
    """The trainer as the training loop sees it: each model's rows and recipe recorded; ready, with its last pass kept,
    unless told (``outcomes``: name → state; ``kept``: name → the pass the product keeps)."""

    def __init__(self, outcomes=None, kept=None) -> None:  # never the real trainer's
        self.calls: list[dict] = []
        self.entries: dict[str, dict] = {}
        self.outcomes = dict(outcomes or {})
        self.kept = dict(kept or {})
        self.version = 13
        self.gpu = scratch.GpuGate(None, "lane-paper", training=lambda: False, quiet=lambda: None, card=lambda: None,
                                   after_quiet=lambda: False, say=lambda _text: None)

    def start_model(self) -> dict:
        return {"ref": f"model:{PROVIDER}:row-bot-personal-base"}

    def next_version(self) -> int:
        return self.version

    def train(self, name, examples, recipe, *, version=None):
        if name in self.entries:
            return self.entries[name]
        outcome = self.outcomes.get(name, "ready")
        compiled = self.compiled(examples, recipe)
        self.calls.append({"name": name, "rows": [item.id for item in examples], "recipe": recipe, "version": version,
                           "validation": [item.id for item in compiled.validation]})
        steps = recipe.steps_for(compiled.examples)
        entry = {"state": outcome, "version": version, "steps": steps, "seed": recipe.settings["seed"],
                 "kept_pass": {"pass": self.kept.get(name, recipe.epochs), "of": recipe.epochs, "losses": [1.0]},
                 "model_ref": f"model:{PROVIDER}:row-bot-personal-v{version}" if outcome == "ready" else None,
                 "why": None if outcome == "ready" else f"{name} {outcome}"}
        self.version += 1
        self.entries[name] = entry
        return entry


class _Rollouts:
    """The seed study's runner and relabeller as DAgger's rounds see them: one relabelled row per request run."""

    def __init__(self) -> None:
        self.runs: list[tuple[str, str, str]] = []

    def runner(self, **options):
        rollouts = self

        class Runner:
            arms: dict = {}
            after = None

            def boot(self, people) -> None:
                return None

            def run_task(self, task, arm):
                rollouts.runs.append((task.id, arm, self.arms[arm].model_ref))
                self.after(arm, task, "thread")
                return runner.Run(SimpleNamespace(status="passed", seconds=2.0), "thread")

            def finish(self) -> None:
                return None

        return Runner()

    def relabeller(self, runner_, teacher_ref, design, measure, state, budget):
        class Relabeller:
            wanted, rows, counts = 0, [], {}

            def __call__(self, arm, task, thread) -> None:
                if self.wanted:
                    self.rows.append({"id": f"dagger-{task.id}-{arm}", "decision": task.id, "request": task.id,
                                      "started_at": 1.0, "tokens": 900, "measured": True,
                                      "row": {"messages": [{"role": "user", "content": task.id},
                                                           {"role": "assistant", "content": "ok", "weight": 1}]}})

        return Relabeller()


class _TrainKit:
    def prepare(self, study_data) -> None:
        return None

    def boot(self, data) -> None:
        return None

    def teacher(self, out) -> str:
        return "model:codex:gpt-6.1-sol"

    def measure(self, data):
        return None

    def gpu(self, label=""):
        return scratch.GpuGate(None, "lane-paper", training=lambda: False, quiet=lambda: None, card=lambda: None,
                               after_quiet=lambda: False, say=lambda _text: None)

    def unload_model(self, name) -> None:
        return None

    def finish(self) -> None:
        return None


def _out(tmp_path: Path, design: stepmatch.StepDesign = stepmatch.DRY_DESIGN) -> tuple[Path, Path, Path]:
    """A pinned study's out folder over the dry run's made-up study and seed study."""

    study_out, study_data = seeds.dry_study(tmp_path / "study")
    seeds_out = stepmatch.dry_seeds(tmp_path / "seeds", study_out, study_data)
    out = tmp_path / "out"
    study.write_json(out / "design.json", {
        "stepmatch": design.to_dict(), "study_design": study.read_json(study_out / "design.json"),
        "study_out": str(study_out), "study_data": str(study_data), "seeds_out": str(seeds_out),
        "train_data": str(tmp_path / "train" / "data")})
    return out, study_out, seeds_out


@pytest.fixture
def training(tmp_path, home, monkeypatch):
    """The train child over the made-up studies, with a fake trainer, runner and relabeller."""

    out, study_out, seeds_out = _out(tmp_path)
    trainer, rollouts = _Trainer(), _Rollouts()
    made: list[int] = []

    def make_trainer(*_args, first_version, **_options):
        made.append(first_version)
        return trainer

    monkeypatch.setattr(stepmatch_worker, "StepTrainer", make_trainer)
    monkeypatch.setattr(seeds_worker, "SeedsRunner", rollouts.runner)
    monkeypatch.setattr(study_worker, "Relabeller", rollouts.relabeller)
    monkeypatch.setattr(study_worker, "prepare_profile", lambda data, args: None)

    def child(design: stepmatch.StepDesign = stepmatch.DRY_DESIGN, kit: _TrainKit | None = None):
        saved = study.read_json(out / "design.json")
        study.write_json(out / "design.json", {**saved, "stepmatch": design.to_dict()})
        args = SimpleNamespace(out=str(out), data=str(tmp_path / "train" / "data"), cap_tokens=150_000_000,
                               spent_before=0)
        return stepmatch_worker.StepTraining(args, kit or _TrainKit())

    return SimpleNamespace(child=child, trainer=trainer, rollouts=rollouts, out=out, study_out=study_out,
                           seeds_out=seeds_out, made=made)


def test_the_new_models_are_trained_in_order_with_their_seeds_rows_and_passes(training):
    study_recipe = study_worker.recipe_for(Design())
    subset = [row["id"] for row in study_worker.subset_rows(training.study_out, 9)]

    assert training.child().run() == 0

    calls = training.trainer.calls
    assert [call["name"] for call in calls] == [*(f"sft-one-{x}" for x in "abcde"), *(
        f"sft-long-{x}" for x in "abcde"), "dagger-d-r1", "dagger-d", "dagger-e-r1", "dagger-e"]
    assert [call["recipe"].settings["seed"] for call in calls] == [
        *range(20261201, 20261206), *range(20261206, 20261211), 20261216, 20261216, 20261217, 20261217]
    assert training.made == [13] and calls[0]["version"] == 13  # after the seed study's 8-12
    for call in calls:  # the study's recipe but the seed, and sft-long's passes
        passes = 14 if call["name"].startswith("sft-long") else 3
        assert dataclasses.replace(call["recipe"], epochs=3, settings={**call["recipe"].settings, "seed": 3407}) == (
            study_recipe) and call["recipe"].epochs == passes
    one = calls[0]
    assert one["rows"] == [f"{row}/t{k}" for row in subset for k in (1, 2, 3)]  # each of the 9 targets its own row
    assert calls[5]["rows"] == subset  # sft-long: sft-1000's own rows
    state = study.read_json(training.out / "train" / "state.json")
    assert state["datasets"]["sft-one"]["source"] == study.read_json(training.study_out / "train" / "state.json")[
        "arms"]["sft-1000"]["dataset"]  # sft-1000's own dataset, then one row per target
    assert (state["datasets"]["sft-one"]["train"], state["datasets"]["sft-one"]["validation"]) == (9, 0)
    assert {training.trainer.entries[f"sft-one-{x}"]["steps"] for x in "abcde"} == {9}
    assert {training.trainer.entries[f"sft-long-{x}"]["steps"] for x in "abcde"} == {14}
    assert all(state["models"][arm] == arm for arm in stepmatch.DRY_DESIGN.new_arms())
    assert state["done"] is True and not state.get("empty")
    assert training.trainer.entries["sft-long-a"]["step_check"]["matched"] is True


def test_a_resumed_training_trains_nothing_again(training):
    assert training.child().run() == 0
    calls, runs = list(training.trainer.calls), list(training.rollouts.runs)

    assert training.child().run() == 0

    assert training.trainer.calls == calls and training.rollouts.runs == runs


def test_a_model_walked_back_below_the_floor_is_retrained_once_and_a_second_failure_leaves_the_slot_empty(training):
    training.trainer.kept = {"sft-long-b": 8, "sft-long-b@20261218": 8, "sft-long-c": 8}  # 8 of 14: 8 steps, below 9

    assert training.child().run() == 0  # the study goes on

    names = [call["name"] for call in training.trainer.calls]
    assert names[-10:-4] == ["sft-long-b", "sft-long-b@20261218", "sft-long-c", "sft-long-c@20261218", "sft-long-d",
                             "sft-long-e"]
    assert training.trainer.calls[-9]["recipe"].settings["seed"] == 20261218
    assert training.trainer.calls[-9]["rows"] == training.trainer.calls[-10]["rows"]  # only the seed changes
    state = study.read_json(training.out / "train" / "state.json")
    assert list(state["empty"]) == ["sft-long-b"] and "retrained once" in state["empty"]["sft-long-b"]["why"]
    assert state["models"]["sft-long-c"] == "sft-long-c@20261218"
    assert {key: value["as"] for key, value in state["retrained"].items()} == {
        "sft-long-b": "sft-long-b@20261218", "sft-long-c": "sft-long-c@20261218"}
    assert "fewer than 9" in state["retrained"]["sft-long-c"]["why"]
    records = stepmatch.training_records(training.out, training.study_out, training.seeds_out, stepmatch.DRY_DESIGN)
    assert records["sft-long-b"]["empty"]["model"] == "sft-long-b" and records["sft-long-c"]["evaluated_as"] == (
        "sft-long-c@20261218")


def test_a_second_crash_or_a_round_1_failure_leaves_that_slot_empty_and_the_others_train(training):
    training.trainer.outcomes = {"sft-one-a": "failed", "sft-one-a+restart": "failed",
                                 "dagger-d-r1": "couldnt_start", "dagger-d-r1@20261218": "couldnt_start"}

    assert training.child().run() == 0

    names = [call["name"] for call in training.trainer.calls]
    assert names[:3] == ["sft-one-a", "sft-one-a+restart", "sft-one-b"]  # restarted once with the same seed
    assert names[-4:] == ["dagger-d-r1", "dagger-d-r1@20261218", "dagger-e-r1", "dagger-e"]
    assert training.trainer.calls[1]["recipe"] == training.trainer.calls[0]["recipe"]
    state = study.read_json(training.out / "train" / "state.json")
    assert sorted(state["empty"]) == ["dagger-d", "sft-one-a"]
    assert "crashed again" in state["empty"]["sft-one-a"]["why"] and state["empty"]["dagger-d"]["model"] == (
        "dagger-d-r1")
    assert list(state["restarted"]) == ["sft-one-a"] and "sft-one-a" not in state.get("retrained", {})


def test_the_training_refuses_rows_or_steps_that_arent_the_drafts(training):
    with pytest.raises(scratch.ScratchError, match="not the 8 and 1 of §4.1"):
        training.child(dataclasses.replace(stepmatch.DRY_DESIGN, sft_one_split=(8, 1))).run()
    with pytest.raises(stepmatch.StepMismatch, match="sft-long plans 14 steps, not the 15"):
        training.child(dataclasses.replace(stepmatch.DRY_DESIGN, sft_long_steps=15)).run()
    assert not [call for call in training.trainer.calls if call["name"].startswith("sft-long")]


class _MeasuringKit(_TrainKit):
    """The engine's measure as the product gives it: (tokens, target tokens) a row; ``long``: rows over the length."""

    def __init__(self, long: set[str] = frozenset()) -> None:
        self.long = set(long)

    def measure(self, data):
        def count(rows, max_seq):
            return [(max_seq + 1 if row["messages"][1]["content"] in self.long else 100 * len(row["messages"]), 40)
                    for row in rows]

        return count


def test_sft_one_measures_every_new_row_with_the_engine_and_refuses_one_over_the_length(training):
    assert training.child(kit=_MeasuringKit()).run() == 0

    one = study.read_json(training.out / "train" / "state.json")["datasets"]["sft-one"]
    assert one["measured"] is True and (one["train"], one["validation"]) == (9, 0)
    first = next(call for call in training.trainer.calls if call["name"] == "sft-one-a")
    assert len(first["rows"]) == 9

    prompt = study_worker.subset_rows(training.study_out, 9)[0]["row"]["messages"][1]["content"]
    study.write_json(training.out / "train" / "state.json", {})
    with pytest.raises(scratch.ScratchError, match="over 16,384 tokens"):
        training.child(kit=_MeasuringKit({prompt})).run()


def test_the_controls_refuse_rows_that_arent_the_ones_sft_1000_trained_on(training):
    state = study.read_json(training.study_out / "train" / "state.json")
    state["arms"]["sft-1000"]["dataset"] = "ds_another"
    study.write_json(training.study_out / "train" / "state.json", state)

    with pytest.raises(scratch.ScratchError, match="not the same subset"):
        training.child().run()
    assert not [call for call in training.trainer.calls if call["name"].startswith("sft")]


def test_d4_trains_sft_one_on_the_teachers_rows_for_daggers_own_requests(training):
    ran = {item["request"] for item in study.read_json(training.study_out / "dagger" / "state.json")["requests"]}
    pool = [row for row in study_worker.read_lines(training.study_out / "pool" / "mara" / "rows.jsonl")
            if row["request"] in ran]
    design = dataclasses.replace(stepmatch.decide(stepmatch.DRY_DESIGN, ["D4=dagger-requests"]), min_steps=6)

    assert training.child(design).run() == 0

    one = next(call for call in training.trainer.calls if call["name"] == "sft-one-a")
    assert one["rows"] == [f"{row['id']}/t{k}" for row in pool for k in (1, 2, 3)] and len(pool) == 2
    assert training.trainer.entries["sft-one-a"]["steps"] == 6  # ⌈6 / 4⌉ × 3: §4.5's floor is the only figure


# ── Evaluation: the arms in §4.6's order, an empty slot skipped ──────────────


class _Runner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.gpu_seconds: dict[str, float] = {}
        self.arms: dict[str, runner.Spec] = {}
        self.on_run = None
        self.unload = lambda _arm: None

    def run_task(self, task, arm):
        from row_bot.learning.evaluation import CaseResult

        self.calls.append((task.id, arm))
        case = CaseResult(task.id, "pack", "", "passed", "tests", 1_000, 1_000, 3, 4.0, "", "")
        if self.on_run is not None:
            self.on_run(arm, case)
        return runner.Run(case, "thread")

    def finish(self) -> None:
        return None


class _EvalKit:
    def __init__(self) -> None:
        self.served: list[tuple[str, int]] = []
        self.windows: dict[str, int] = {}

    def prepare(self, study_data) -> None:
        return None

    def boot(self, data) -> None:
        return None

    def gpu(self):
        return None

    def serve_arm(self, arm, model, context, gpu):
        ref, name, gguf = model
        self.served.append((arm, context))
        self.windows[ref] = context
        return {"model_ref": ref, "name": name, "gguf": str(gguf), "context": context}

    def unload(self, name) -> None:
        return None

    def finish(self) -> None:
        return None


def test_the_arms_are_evaluated_in_order_at_65536_tokens_with_an_empty_slot_skipped(tmp_path, home, monkeypatch):
    from row_bot import agent

    monkeypatch.setattr(agent, "SMALL_PROFILE_TOKENS", agent.SMALL_PROFILE_TOKENS)  # restored after the test
    monkeypatch.setattr(replicate_worker, "_PRODUCT_SMALL_PROFILE", None)
    out = tmp_path / "out"
    design = stepmatch.DRY_DESIGN
    study.write_json(out / "design.json", {"stepmatch": design.to_dict(), "study_design": {},
                                           "study_out": str(tmp_path / "s"), "study_data": str(tmp_path / "d"),
                                           "seeds_out": str(tmp_path / "e"), "train_data": str(tmp_path / "t")})
    study.write_json(out / "train" / "state.json", {"done": True, "empty": {"sft-long-c": {"why": "two crashes"}}})
    models = {}
    for arm in design.evaluate_order():
        path = tmp_path / "models" / f"{arm}.gguf"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"stand-in {arm}".encode())
        models[arm] = (f"model:{PROVIDER}:{arm}", arm, path)
    seeds.check_models(out, {arm: item[2] for arm, item in models.items()}, before="evaluate", record=True)
    kit, fake = _EvalKit(), _Runner()
    request = SimpleNamespace(id="mara-d451-0", person="mara", day=451, task=SimpleNamespace(id="mara-d451-0"))

    def start(self, arms, gpu):
        self.runner = fake
        return {request.id: request}, [request.id]

    monkeypatch.setattr(stepmatch_worker, "arm_models", lambda *_args: {arm: item for arm, item in models.items()
                                                                        if arm != "sft-long-c"})
    monkeypatch.setattr(study_worker, "prepare_profile", lambda data, args: None)
    monkeypatch.setattr(seeds_worker.SeedsRuns, "start", start)
    monkeypatch.setattr(replicate_worker, "sees", lambda ref: (kit.windows[ref], True))
    args = SimpleNamespace(out=str(out), data=str(tmp_path / "local" / "data"), cap_tokens=150_000_000, spent_before=0)

    assert stepmatch_worker.StepRuns(args, kit).local() == 0

    order = [arm for arm in design.evaluate_order() if arm != "sft-long-c"]
    assert kit.served == [(arm, 65_536) for arm in order] and [arm for _task, arm in fake.calls] == order
    assert order[:4] == ["dagger-a", "sft-one-a", "sft-long-a", "sft-a"] and len(order) == 17
    state = study.read_json(out / "local" / "state.json")
    assert state["empty"] == {"sft-long-c": {"why": "two crashes"}} and state["done"] is True
    assert fake.label == "stepmatch"


# ── The analysis: the pooled test, Welch, the permutation, Holm ──────────────


def test_the_pooled_t_on_a_known_toy_input():
    groups = {"dagger": {"d1": .60, "d2": .62, "d3": .64}, "sft-one": {"o1": .50, "o2": .52, "o3": .54},
              "sft-long": {"l1": .55, "l2": .55, "l3": .58}, "sft": {"s1": .40, "s2": .45, "s3": .50}}

    found = stepmatch_analysis.pooled(groups, "dagger", "sft-one")

    # Squared deviations 0.0008 + 0.0008 + 0.0006 + 0.005 over 12 - 4 = 8: s_p = 0.03, SE = 0.03 √(2/3).
    assert (found["difference"], found["sd_pooled"], found["df"]) == (pytest.approx(0.1), pytest.approx(0.03), 8)
    assert found["se"] == pytest.approx(0.024495, abs=1e-6) and found["t"] == pytest.approx(4.082483, abs=1e-6)
    assert found["p_value"] == pytest.approx(0.003522, abs=1e-6)  # SciPy: 0.0035220208590345738
    assert (found["low"], found["high"]) == (pytest.approx(0.1 - 0.056485, abs=1e-6),
                                             pytest.approx(0.1 + 0.056485, abs=1e-6))
    other = stepmatch_analysis.pooled(groups, "dagger", "sft-long")
    assert other["p_value"] == pytest.approx(0.039969, abs=1e-6) and other["df"] == 8
    assert stepmatch_analysis.t_two_sided(2.0, 10) == pytest.approx(0.0733880347707404, abs=1e-12)
    assert stepmatch_analysis.t_quantile(0.975, 14) == pytest.approx(2.1447866879178, abs=1e-10)


def test_welch_and_the_permutation_give_the_seed_studys_published_training_level_figures():
    """The paper's sensitivity analysis (§5.1) on the seed study's six training rates: Welch's t = 2.49 on 3.9
    degrees of freedom, p = 0.069; the exact permutation over the six trainings p = 2/20."""

    dagger, sft = [0.776632, 0.802062, 0.730584], [0.707904, 0.668041, 0.728522]

    found = stepmatch_analysis.welch(dagger, sft)
    exact = stepmatch_analysis.permutation(dagger, sft)

    assert (round(found["t"], 2), round(found["df"], 1), round(found["p_value"], 3)) == (2.49, 3.9, 0.069)
    assert (exact["splits"], exact["p_value"]) == (20, 0.1)
    five = stepmatch_analysis.permutation([0.9, 0.8, 0.85, 0.95, 0.88], [0.5, 0.6, 0.55, 0.45, 0.52])
    assert five["splits"] == 252 and five["p_value"] == five["smallest_p"] == pytest.approx(2 / 252, abs=1e-6)


def _tested(p: float | None, low: float = 0.01, high: float = 0.2) -> dict:
    return {"first": "dagger", "second": "sft-one", "tested": p is not None,
            "analysis": {"p_value": p, "low": low, "high": high}}


@pytest.mark.parametrize(("p1", "p2", "holm", "decisions"), [
    (0.01, 0.04, (0.02, 0.04), ("holds: dagger higher", "holds: dagger higher")),
    (0.03, 0.04, (0.06, 0.06), ("does not hold", "does not hold")),  # each below 0.05 alone, neither under Holm
    (0.03, None, (0.06, None), ("does not hold", "not tested")),     # a hypothesis not tested enters Holm as 1
])
def test_holm_runs_across_h1_and_h2(p1, p2, holm, decisions):
    found = stepmatch_analysis.confirm({"H1": _tested(p1), "H2": _tested(p2)}, stepmatch.DESIGN)

    assert (found["H1"]["holm_p"], found["H2"]["holm_p"]) == holm
    assert (found["H1"]["decision"], found["H2"]["decision"]) == decisions


def _made_up_runs(passes: dict[str, int], tasks: list[str]) -> list[dict]:
    """One run of each task per arm, the first ``passes[arm]`` passed."""

    return [{"arm": arm, "task": task, "repeat": 0, "cluster": task.rsplit("-", 1)[0].replace("-d", "/d"),
             "status": "passed" if index < count else "failed", "cause": "" if index < count else "wrong_answer",
             "detail": "", "tokens": 1_000, "local_tokens": 1_000, "steps": 3, "seconds": 4.0,
             "reran_after_outage": False, "unrecovered": []}
            for arm, count in passes.items() for index, task in enumerate(tasks)]


def test_the_report_tests_trainings_as_the_unit_with_tasks_held_fixed():
    tasks = [f"{person}-d{day}-0" for person, day in (("mara", 451), ("mara", 452), ("wren", 451), ("idris", 460))]
    fresh = {task: {"person": task.split("-")[0], "day": int(task.split("-")[1][1:]),
                    "cluster": task.rsplit("-", 1)[0].replace("-d", "/d"), "template": "arithmetic",
                    "repeated": task.startswith("idris")} for task in tasks}
    passes = {"dagger-a": 4, "dagger-b": 4, "dagger-c": 3, "dagger-d": 4, "dagger-e": 3,
              **dict(zip((f"sft-one-{x}" for x in "abcde"), (2, 3, 2, 2, 3))),
              **dict(zip((f"sft-long-{x}" for x in "abcde"), (3, 3, 3, 2, 3))), "sft-a": 2, "sft-b": 2, "sft-c": 1}
    design = dataclasses.replace(stepmatch.DESIGN, min_tasks=4, resamples=200, permutations=200)

    report = stepmatch_analysis.build_report(_made_up_runs(passes, tasks), design=design, fresh=fresh, local={},
                                             empty={}, training={})

    rates = {arm: item["rate"] for arm, item in report["trainings"].items()}
    assert rates == {arm: count / 4 for arm, count in passes.items()}
    h1, h2 = report["confirmatory"]["H1"], report["confirmatory"]["H2"]
    groups = {method: {arm: rate for arm, rate in rates.items() if stepmatch.method_of(arm) == method}
              for method in stepmatch.METHODS}
    assert h1["analysis"] == stepmatch_analysis.pooled(groups, "dagger", "sft-one")
    assert (h1["analysis"]["difference"], h1["analysis"]["df"]) == (pytest.approx(0.9 - 0.6), 14)
    assert h1["decision"] == "holds: dagger higher" and h1["holm_p"] == pytest.approx(2 * h1["analysis"]["p_value"],
                                                                                     abs=1e-6)
    assert h2["analysis"]["difference"] == pytest.approx(0.9 - 0.7) and h2["decision"].startswith("holds")
    assert report["reading"] == stepmatch_analysis.READINGS[(True, True)]
    secondary = report["secondary"]
    assert secondary["comparisons"]["S4"]["analysis"]["difference"] == pytest.approx(0.9 - 5 / 12)
    assert secondary["task_level"]["H1"]["difference"] == pytest.approx(0.3)  # the same D, tasks resampled instead
    assert secondary["sensitivity"]["H1"]["permutation"]["splits"] == 252
    assert set(secondary["sensitivity"]["H1"]["leave_one_out"]) == {*(f"dagger-{x}" for x in "abcde"),
                                                                     *(f"sft-one-{x}" for x in "abcde")}
    assert secondary["subsets"]["repeated_wording"]["tasks"] == 1 and secondary["subsets"]["new_wording"]["tasks"] == 3
    assert not secondary["subsets"]["new_wording"]["H1"]["tested"]  # 3 tasks, fewer than 4
    assert report["methods"]["sft"]["n"] == 3 and report["methods"]["dagger"]["sd"] is not None
    assert report["per_task"][tasks[0]]["s"] == {arm: 1.0 if count else 0.0 for arm, count in passes.items()}
    assert "H1" in stepmatch_analysis.markdown(report)

    fewer = stepmatch_analysis.build_report(_made_up_runs(passes, tasks), design=design, fresh=fresh, local={},
                                            empty={"dagger-d": {}, "dagger-e": {}, "dagger-c": {}}, training={})
    assert fewer["confirmatory"]["H1"]["decision"] == "not tested"  # two dagger trainings, fewer than three
    assert "2 dagger trainings" in fewer["confirmatory"]["H1"]["why"]
    without = stepmatch_analysis.build_report(_made_up_runs(passes, tasks), design=stepmatch.decide(design, ["D6=no"]),
                                              fresh=fresh, local={}, empty={}, training={})
    assert without["confirmatory"]["H1"]["analysis"]["df"] == 12  # 15 trainings, 3 methods
    assert without["secondary"]["comparisons"]["S1"]["available"] is False


# ── The pin, the draft and the folders ───────────────────────────────────────


def test_a_real_run_is_refused_while_the_pre_registration_is_a_draft(tmp_path, home, monkeypatch):
    monkeypatch.setattr(stepmatch, "PREREG_VERSION", 0)
    profile = tmp_path / "eval-profile"
    profile.mkdir()
    started: list[list[str]] = []
    args = stepmatch.parse(["--study-out", str(tmp_path / "study" / "out"), "--study-data", str(tmp_path / "study"),
                            "--seeds-out", str(tmp_path / "seeds" / "out"), "--eval-profile", str(profile),
                            "--gpu-booking", str(tmp_path / "booking.txt"), "--out", str(tmp_path / "sm" / "out"),
                            "--scratch", str(tmp_path / "sm" / "scratch")])

    with pytest.raises(scratch.ScratchError, match="draft"):
        stepmatch.Stepmatch(args, runner=lambda command, env, log: started.append(command) or 0).run(["train"])
    assert started == [] and not (tmp_path / "sm" / "out").exists()


def test_the_pin_logs_the_reused_files_as_the_seed_study_logged_them_and_refuses_a_changed_one(tmp_path, home,
                                                                                                quick_block):
    found = stepmatch.Stepmatch(_dry(tmp_path), build=lambda: dict(BUILD), say=lambda _text: None)

    found.pin()

    theirs = study.read_json(found.seeds_out / "models.json")["models"]
    ours = study.read_json(tmp_path / "out" / "models.json")["models"]
    assert sorted(ours) == sorted(stepmatch.REUSED_FROM)
    assert {arm: item["sha256"] for arm, item in ours.items()} == {arm: theirs[arm]["sha256"] for arm in ours}
    found.check_models("train", list(stepmatch.REUSED_FROM))
    Path(theirs["dagger-b"]["path"]).write_bytes(b"another file")
    with pytest.raises(replicate.ModelChanged, match="dagger-b"):
        found.check_models("train", list(stepmatch.REUSED_FROM))
    with pytest.raises(scratch.ScratchError, match="code_hash"):
        stepmatch.Stepmatch(_dry(tmp_path), build=lambda: {**BUILD, "code_hash": "2" * 64}).pin()


def test_it_never_writes_in_the_earlier_studies_folders(tmp_path, home):
    study_out, study_data = seeds.dry_study(tmp_path / "study")
    seeds_out = stepmatch.dry_seeds(tmp_path / "seeds", study_out, study_data)

    def args(out: Path):
        return stepmatch.parse(["--study-out", str(study_out), "--study-data", str(study_data), "--seeds-out",
                                str(seeds_out), "--eval-profile", str(tmp_path / "eval"), "--gpu-booking",
                                str(tmp_path / "b.txt"), "--out", str(out), "--scratch", str(tmp_path / "sm")])

    for inside in (tmp_path / "study" / "out" / "sm", tmp_path / "seeds" / "out" / "sm"):
        with pytest.raises(scratch.ScratchError, match="earlier study's own folders"):
            stepmatch.Stepmatch(args(inside)).find_studies()


# ── The dry run ──────────────────────────────────────────────────────────────


@pytest.mark.slow  # two child processes, 14 fake trainings and 18 arms of scripted Agent turns (a few minutes)
def test_the_dry_run_trains_evaluates_and_analyses_every_arm_and_a_second_run_reruns_nothing(tmp_path, home,
                                                                                             monkeypatch):
    def make() -> stepmatch.Stepmatch:
        return stepmatch.Stepmatch(_dry(tmp_path), build=lambda: dict(BUILD), say=lambda _text: None)

    assert make().run(list(stepmatch.STAGES)) == 0

    out = tmp_path / "out"
    runs = study_worker.read_lines(out / "local" / "runs.jsonl")
    tasks = len(study.read_json(out / "fresh.json")["requests"])
    assert sorted({item["arm"] for item in runs}) == sorted(stepmatch.DRY_DESIGN.arms()) and len(runs) == 18 * tasks
    trained = study.read_json(out / "train" / "state.json")
    assert {key: entry["seed"] for key, entry in trained["arms"].items() if key.startswith("sft-long")} == {
        f"sft-long-{x}": 20261206 + index for index, x in enumerate("abcde")}
    assert {entry["kept_pass"]["of"] for key, entry in trained["arms"].items() if key.startswith("sft-long")} == {14}
    assert all(trained["arms"][f"sft-one-{x}"]["step_check"]["matched"] for x in "abcde")
    report = study.read_json(out / "analyse" / "report.json")
    assert set(report["confirmatory"]) == {"H1", "H2"} and all(
        "decision" in entry for entry in report["confirmatory"].values())
    assert report["confirmatory"]["H1"]["analysis"]["df"] == 14
    assert sorted(study.read_json(out / "models.json")["models"]) == sorted(stepmatch.DRY_DESIGN.arms())

    assert make().run(list(stepmatch.STAGES)) == 0
    assert study_worker.read_lines(out / "local" / "runs.jsonl") == runs
    assert study.read_json(out / "train" / "state.json")["arms"] == trained["arms"]
    (out / "analyse" / "report.json").unlink()
    monkeypatch.setattr(stepmatch, "commit", lambda: BUILD["commit"])  # the pinned build, as a real --report runs it
    monkeypatch.setattr(stepmatch, "code_hash", lambda: BUILD["code_hash"])
    assert stepmatch.main(["--report", "--dry-run", "--out", str(out), "--scratch", str(tmp_path / "scratch")]) == 0
    assert study.read_json(out / "analyse" / "report.json")["confirmatory"] == report["confirmatory"]
