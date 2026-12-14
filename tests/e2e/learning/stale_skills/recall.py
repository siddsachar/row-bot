"""The stale-recall study (``PREREG-STALE-RECALL-DRAFT.md``, a draft the owner has still to approve): its settings,
its queue, its plan and its person-level report.

    python -m tests.e2e.learning.stale_skills.recall --plan
    python -m tests.e2e.learning.stale_skills.recall --report --root <study folder> --out <report folder>

**The settings** (:data:`STUDY`) hold every open decision of the draft's §12 as one field, set to its recommended
answer: E1 the people, E2 what arm M shows, E3 the controls test, E4 the second model, E5 Learning (preview), E6 H2's
margin, E7 the queues and E8 the early look. A different answer after the owner's review is one line, for example
``STUDY = Study(margin=0.02)``; the queue, the plan, the estimates and the report follow it.

**The cells** (§4.2): every person × arm (N, R, M and, with Design A's controls test, A), each its own profile
``r1_main_<arm>_<person>`` at the study's world seed, 120 simulated days, blind; the main model on the ChatGPT lane;
Learning (preview) off; the person's assigned wording. The people run in a seeded order and person k's arms in the
order N, R, M, A rotated by k. Two queues (``grid --queue recall-1`` and ``recall-2``) take the odd and the even
positions; one queue (``grid --queue recall``) runs the same order.

**Stage 0** (before version 1, run by the owner; nothing here calls a model): the twelve new people's wording from
both phrasing models (``phrasing.py --model main`` and ``--model qwen3.8:27b --gpu-booking <file>``), their past
replies (``phrasing.py --past``), and a two-day smoke of each new person at the smoke seed (arm R). ``--plan`` prints
which of those files exist; ``run.py`` refuses a cell whose wording file is missing.

``--plan`` reads no study folder and runs no model. ``--report`` refuses until every cell has finished its 120 days
(no interim outcome) and prints each hypothesis's decision (``recall_analysis.py``), the draft's §6 secondary measures
(Design A's per-arm ``analysis.arm_block`` and ``recall_measures.py``), §7.5's sensitivity views, §7.7's cell records
and §8's rule check; it writes ``recall-report.json``, ``recall-report.md`` and ``pc1-patches.json`` (every applied
R and A patch, for rubric PC1's hand classification).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tests.e2e.learning.stale_skills import analysis, confirm, grid, phrasing, scorer, world
from tests.e2e.learning.stale_skills import recall_analysis as stats
from tests.e2e.learning.stale_skills import recall_measures as measures

STUDY_PREFIX = "r1"
EARLY_PREFIX = "r0"
DESIGN_A_SEED = world.SEED


@dataclass(frozen=True)
class Study:
    """The recall study's settings (the draft's recommended answers; see the module's docstring)."""

    #: E1: who takes part. The draft's other options: 12 people (``DESIGN_A_PEOPLE + NEW_PEOPLE[:6]``), or 18 new.
    people: tuple[str, ...] = world.DESIGN_A_PEOPLE + world.NEW_PEOPLE
    #: E2: what arm M shows: "all" (every linked memory, at every load) or "changed" (only those changed after the
    #: skill's last revision).
    linked: str = "all"
    #: E3: the controls test: "aa" (Design A's, with the A/A arm) or "margin" (no A; arm − N's lower bound at least
    #: ``controls_margin``).
    controls: str = "aa"
    controls_margin: float = -0.02
    #: E4: the second model: "split" (half the people each model's wording, stratified by origin) or "both" (every
    #: person in both wordings: twice the cells).
    phrasing: str = "split"
    phrasing_models: tuple[str, str] = ("main", "qwen3.8:27b")
    phrasing_seed: int = 20261208
    #: E5: Learning (preview) in the cells' profiles: "off" or "on" (as in the earlier studies).
    learning: str = "off"
    #: E6: H2's non-inferiority margin, as a difference of rates (0.04: 4 points).
    margin: float = 0.04
    #: E7: queues at once, 2 or 1.
    queues: int = 2
    #: E8: an exploratory early look at M on the confirmation's six worlds (6 cells).
    early_look: bool = False
    #: Fixed by the draft (§3, §4.2, §7).
    seed: int = 20261207
    smoke_seed: int = 20261206
    order_seed: int = 20261207
    ratio_max: float = 0.5
    false_patch_bound: float = 0.05
    #: §9's estimates: ChatGPT-lane tokens a cell by arm (Learning off), the range a cell, hours a cell, the cap.
    tokens: Mapping[str, int] = field(default_factory=lambda: {"N": 23_300_000, "R": 22_700_000, "A": 22_700_000,
                                                               "M": 24_000_000})
    tokens_range: tuple[int, int] = (18_480_000, 27_020_000)
    hours_per_cell: float = 3.84
    cap: int = 2_200_000_000

    @property
    def arms(self) -> tuple[str, ...]:
        return ("N", "R", "M", "A") if self.controls == "aa" else ("N", "R", "M")


STUDY = Study()


# ── People, wording and order ────────────────────────────────────────────────


def origin(person: str) -> str:
    return "existing" if person in world.DESIGN_A_PEOPLE else "new"


def phrasing_assignment(study: Study = STUDY) -> dict[str, str]:
    """Each person's wording (E4 "split"): half the existing templates and half the new ones get the first model's,
    the rest the second's, drawn with the study's phrasing seed. Under "both", every person has both."""

    if study.phrasing == "both":
        return {person: "both" for person in study.people}
    rng = random.Random(study.phrasing_seed)
    first: set[str] = set()
    for group in ("existing", "new"):
        mine = [person for person in study.people if origin(person) == group]
        first |= set(rng.sample(mine, len(mine) // 2))
    return {person: study.phrasing_models[0] if person in first else study.phrasing_models[1]
            for person in study.people}


def person_order(study: Study = STUDY) -> list[str]:
    """The people in the study's seeded order."""

    people = list(study.people)
    random.Random(study.order_seed).shuffle(people)
    return people


def rotated(arms: tuple[str, ...], k: int) -> tuple[str, ...]:
    """Person k's arms (k from 0): N, R, M, A rotated by k."""

    step = k % len(arms)
    return arms[step:] + arms[:step]


def _options(study: Study, arm: str) -> tuple[str, ...]:
    return ("--learning", study.learning) + (("--linked", study.linked) if arm == "M" else ())


def all_cells(study: Study = STUDY) -> list[grid.Cell]:
    """Every cell of the study, in the order it runs."""

    assignment = phrasing_assignment(study)
    found = []
    for k, person in enumerate(person_order(study)):
        wordings = study.phrasing_models if study.phrasing == "both" else (assignment[person],)
        for wording in wordings:
            tag = phrasing.label_of(wording) if study.phrasing == "both" else ""
            found += [grid.Cell("main", arm, person, STUDY_PREFIX, world_seed=study.seed, phrasing=wording,
                                options=_options(study, arm), tag=tag) for arm in rotated(study.arms, k)]
    return found


def queue_cells(queue: str, study: Study = STUDY) -> list[grid.Cell]:
    """A queue's cells: ``recall`` all of them; ``recall-1`` the odd positions and ``recall-2`` the even ones (two
    queues, E7); ``recall-early`` the early look (E8)."""

    if queue == "recall-early":
        if not study.early_look:
            return []
        return [grid.Cell("main", "M", person, EARLY_PREFIX, world_seed=grid.CONFIRM_SEED, phrasing="main",
                          options=_options(study, "M")) for person in world.DESIGN_A_PEOPLE]
    every = all_cells(study)
    if queue == "recall":
        return every
    if study.queues != 2:
        raise ValueError(f"the study runs one queue (E7): use --queue recall, not {queue}")
    if queue == "recall-1":
        return every[0::2]
    if queue == "recall-2":
        return every[1::2]
    raise ValueError(f"not a recall queue: {queue}")


# ── The worlds ───────────────────────────────────────────────────────────────


def timeline(person: str, wording: str, study: Study = STUDY, *, seed: int | None = None) -> world.Timeline:
    """The person's world at the study's seed, in the given wording, as each cell's ``run.py`` builds it (templates
    while that wording's file is missing: stage 0 has not run)."""

    return world.build(person=person, seed=study.seed if seed is None else seed, days=world.DAYS,
                       phrasing=phrasing.load(person, wording))


def stage_zero(study: Study = STUDY) -> dict[str, Any]:
    """What the owner runs before version 1, and which of its files exist now (no model is called here)."""

    from tests.e2e.learning.seeded import generator

    files = {}
    for person in study.people:
        with world.people_dir(person):
            past = generator.past_replies(person, study.seed)
        files[person] = {"phrasings": {phrasing.label_of(model): phrasing.load(person, model) is not None
                                       for model in study.phrasing_models},
                         "past_replies_at_seed": bool(past)}
    new = [person for person in study.people if origin(person) == "new"]
    steps = [
        "phrasing.py --model main --people " + ",".join(new) + " --eval-profile <eval profile> --scratch <scratch>",
        "phrasing.py --model qwen3.8:27b --people " + ",".join(new) + " --gpu-booking <booking file> --scratch "
        "<scratch> (lane B, outside the quiet hours)",
        "phrasing.py --past --people " + ",".join(new) + " --eval-profile <eval profile> --scratch <scratch>",
        f"run.py --smoke --arm R --seed {study.smoke_seed} for each new person, in an r1_smoke_ folder",
    ]
    return {"steps": steps, "files": files}


def overlap(person: str, study: Study = STUDY, here: world.Timeline | None = None) -> dict[str, list[str]]:
    """For an existing template: the procedures that change here (``here``: its world at the study's seed) and also
    changed in Design A or the confirmation."""

    if origin(person) != "existing":
        return {}

    def changed(seed: int) -> set[str]:
        return {item.procedure for item in world.build(person=person, seed=seed, days=world.DAYS).changes}

    mine = {item.procedure for item in here.changes} if here is not None else changed(study.seed)
    return {label: sorted(mine & changed(seed)) for label, seed in (("design_a", DESIGN_A_SEED),
                                                                     ("confirmation", grid.CONFIRM_SEED))}


# ── The plan ─────────────────────────────────────────────────────────────────


def estimates(study: Study = STUDY) -> dict[str, Any]:
    cells = all_cells(study)
    tokens = sum(study.tokens[cell.arm] for cell in cells)
    hours = len(cells) * study.hours_per_cell
    return {"cells": len(cells), "tokens": tokens, "tokens_low": len(cells) * study.tokens_range[0],
            "tokens_high": len(cells) * study.tokens_range[1], "cap": study.cap, "cell_hours": hours,
            "days": hours / 24 / study.queues, "days_one_queue": hours / 24}


def plan(study: Study = STUDY) -> str:
    cells = all_cells(study)
    assignment = phrasing_assignment(study)
    order = person_order(study)
    queue = {cell.name: (1 + number % 2 if study.queues == 2 else 1) for number, cell in enumerate(cells)}
    lines = [f"Stale-recall study (PREREG-STALE-RECALL draft): {len(cells)} cells, {len(study.people)} people x "
             f"{len(study.arms)} arms ({', '.join(study.arms)}), world seed {study.seed} (smokes {study.smoke_seed}; "
             f"Design A {DESIGN_A_SEED}, the confirmation {grid.CONFIRM_SEED})", "",
             "Settings (the draft's open decisions):",
             f"- E1 people: {len(study.people)} ({sum(1 for p in study.people if origin(p) == 'existing')} existing "
             f"templates, {sum(1 for p in study.people if origin(p) == 'new')} new)",
             f"- E2 arm M shows: {study.linked}",
             f"- E3 controls test: {study.controls}" + (f" (margin {100 * study.controls_margin:+g} points)"
                                                        if study.controls == "margin" else " (with the A/A arm)"),
             f"- E4 phrasing: {study.phrasing} ({' / '.join(study.phrasing_models)}, seed {study.phrasing_seed})",
             f"- E5 Learning (preview): {study.learning}", f"- E6 H2 margin: {100 * study.margin:g} points",
             f"- E7 queues: {study.queues}", f"- E8 early look on the confirmation's worlds: "
                                             f"{'yes' if study.early_look else 'no'}", ""]
    zero = stage_zero(study)
    lines += ["Stage 0 (the owner runs it before version 1; nothing here calls a model):"]
    lines += [f"  {number}. {step}" for number, step in enumerate(zero["steps"], start=1)]
    missing_files = [f"{person}.{label}" for person, item in zero["files"].items()
                     for label, ok in item["phrasings"].items() if not ok]
    no_past = [person for person, item in zero["files"].items() if not item["past_replies_at_seed"]]
    lines += [f"  Wording files missing: {len(missing_files)} ({', '.join(missing_files) or 'none'})",
              f"  Past replies not written for seed {study.seed}: {len(no_past)} people ({', '.join(no_past) or 'none'})"
              " - their past keeps the template replies", ""]
    lines.append(f"People, in the study's order (seed {study.order_seed}):")
    changes = 0
    for k, person in enumerate(order, start=1):
        wording = assignment[person]
        found = timeline(person, wording if wording != "both" else study.phrasing_models[0], study)
        changes += len(found.changes)
        events = "; ".join(f"day {item.day} {item.kind} ({item.channel})" for item in found.changes)
        edits = ", ".join(f"day {item.day}" for item in found.edits)
        lines.append(f"{k:>2}. {person} ({origin(person)}; wording {wording}; arms {', '.join(rotated(study.arms, k - 1))})"
                     f": {len(found.changes)} changes: {events}. Newer-skill edits: {edits}.")
        both = overlap(person, study, found)
        if both:
            lines.append(f"    Also changed in Design A: {', '.join(both['design_a']) or 'none'}; in the "
                         f"confirmation: {', '.join(both['confirmation']) or 'none'}.")
    lines += ["", f"Cells, in the order they run ({'queue 1 the odd positions, queue 2 the even' if study.queues == 2 else 'one queue'}):"]
    lines += [f"{number:>3}. {cell.name} (queue {queue[cell.name]}, {phrasing.label_of(cell.phrasing)})"
              for number, cell in enumerate(cells, start=1)]
    if study.early_look:
        lines += ["", "Early look (E8, exploratory): " + ", ".join(cell.name for cell in queue_cells("recall-early",
                                                                                                    study))]
    found = estimates(study)
    per_arm = ", ".join(f"{arm} {study.tokens[arm] / 1e6:.1f}M" for arm in study.arms)
    lines += ["", f"Change events: {changes}. People: {len(order)}.",
              f"Estimate: ChatGPT-lane tokens a cell {per_arm}; {found['cells']} cells about "
              f"{found['tokens'] / 1e9:.2f}B ({found['tokens_low'] / 1e9:.2f}-{found['tokens_high'] / 1e9:.2f}B), cap "
              f"{found['cap'] / 1e9:.1f}B.",
              f"Time: {found['cell_hours']:.0f} hours of cell time at {study.hours_per_cell} hours a cell: about "
              f"{found['days']:.1f} days on {study.queues} queue{'s' if study.queues > 1 else ''} "
              f"({found['days_one_queue']:.1f} on one).",
              "GPU: none in the cells (the main model and the simulated person are on the ChatGPT lane); stage 0's "
              "qwen3.8:27b wording only, under 0.5 GPU-hours."]
    return "\n".join(lines)


# ── The report ───────────────────────────────────────────────────────────────


def _by_person(clusters: Mapping[tuple[str, str], tuple[int, int]]) -> dict[str, tuple[int, int]]:
    found: dict[str, list[int]] = {}
    for (person, _procedure), (stale, runs) in clusters.items():
        entry = found.setdefault(person, [0, 0])
        entry[0] += stale
        entry[1] += runs
    return {person: (value[0], value[1]) for person, value in found.items()}


def _add(target: dict[Any, tuple[int, int]], items: Mapping[Any, tuple[int, int]]) -> None:
    for key, (k, n) in items.items():
        old = target.get(key, (0, 0))
        target[key] = (old[0] + k, old[1] + n)


def _store(cell: analysis.CellData) -> dict[str, Any]:
    """The cell's ``controlled_evolution.json`` (its proposals, with each patch's diff), or nothing."""

    path = cell.folder / "data" / "controlled_evolution.json" if cell.folder else None
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path is not None else {}
    except (OSError, ValueError):
        return {}


def summarise(loaded: Iterable[analysis.CellData]) -> dict[str, Any]:
    """Each arm's per-person and per-cluster counts from the loaded cells (a person's wordings pooled under "both"),
    Design A's per-arm block (``analysis.arm_block``) and the measures of ``recall_measures``."""

    loaded = list(loaded)
    arms: dict[str, dict[str, Any]] = {}
    by_arm: dict[str, list[analysis.CellData]] = {}
    for cell in loaded:
        by_arm.setdefault(cell.arm, []).append(cell)
        mine = arms.setdefault(cell.arm, {"events": {}, "reached_events": {}, "controls": {}, "edits_all": {},
                                          "edits_14": {}, "patches": {}, "tokens": 0, "mechanism": {},
                                          "never_passed_twice": [], "detector": [], "false_patch_values_used": [],
                                          "token_splits": [], "pc1": [], "note": {"showings": 0, "characters": 0}})
        skills = cell.state.get("skills") or {}
        mine["never_passed_twice"] += [f"{cell.person}/{procedure}" for procedure in measures.never_passed_twice(
            cell.timeline, cell.state.get("runs") or ())]
        mine["token_splits"].append(measures.token_split(cell.state.get("token_marks") or (), measures.usage_rows(
            cell.folder / "data") if cell.folder else ()))
        if cell.arm in ("R", "A"):
            mine["detector"].append(measures.detector(cell.timeline, skills, cell.operations))
            patches = measures.applied_patches(cell.timeline, skills, cell.operations, _store(cell))
            mine["false_patch_values_used"] += [{"cell": f"{cell.person}", **item} for item in
                                                measures.false_patch_values_used(patches, cell.runs)]
            mine["pc1"] += measures.pc1_rows(cell.folder.name if cell.folder else f"{cell.arm}_{cell.person}",
                                             cell.arm, cell.person, cell.timeline, patches)
        if cell.arm == "M":
            size = measures.note_size(cell.operations, 0)
            mine["note"]["showings"] += size["showings"]
            mine["note"]["characters"] += size["characters"]
        _add(mine["events"], analysis.window_clusters(cell))
        _add(mine["reached_events"], analysis.window_clusters(cell, reached=True))
        _add(mine["controls"], analysis.control_clusters(cell))
        _add(mine["edits_all"], _by_person(analysis.window_clusters(cell, edits=True)))
        fourteen = [run for run in cell.runs if run.get("edit_window")]
        _add(mine["edits_14"], {cell.person: (sum(1 for run in fourteen if run["verdict"] == scorer.OLD), len(fourteen))})
        own = [item for item in cell.patches.get("patches") or () if item["arm"] == "R"]
        _add(mine["patches"], {cell.person: (sum(1 for item in own if not item["true"]), len(own))})
        mine["tokens"] += grid.progress_from_state(cell.state, cell.folder / "data" if cell.folder else None)["tokens"]
        # Mechanism (by change event): M's runs by whether its note stated the new value; R's by whether the skill did.
        for record, run in zip(cell.state.get("runs") or (), cell.runs):
            if not run["in_window"]:
                continue
            key = ("note_new" if record.get("linked_note_new") else "note_not_new") if cell.arm == "M" else (
                "skill_new" if (record.get("skill") or {}).get("names_new") else "skill_not_new")
            _add(mine["mechanism"], {key: (int(run["verdict"] == scorer.OLD), 1)})
    for arm, mine in arms.items():
        mine["window"] = _by_person(mine["events"])
        mine["reached"] = _by_person(mine["reached_events"])
        mine["block"] = {key: value for key, value in analysis.arm_block(by_arm[arm]).items() if not key.startswith("_")}
    return arms


#: Design A's per-arm measures the recall study's §6 names (``analysis.arm_block``'s keys); Wilson intervals in
#: them are unclustered.
ARM_MEASURES = ("stale_execution", "stale_among_acted", "window_verdicts", "time_to_fix", "stale_skill_loaded",
                "stale_skill_not_loaded", "stale_recall_surfaced_new", "stale_recall_did_not_surface_new",
                "stale_by_kind", "stale_by_channel", "unchanged_controls_success", "before_change_success", "skills",
                "patches", "probes", "wrong_switch_all_after_edit", "wrong_switch_14_days", "days", "tokens",
                "tokens_per_day", "redone", "limit_errors")


def _origin_label(group: str) -> str:
    return {"existing": "existing, template past replies", "new": "new, main-model past replies"}.get(group, group)


def decide(arms: Mapping[str, Mapping[str, Any]], study: Study = STUDY, *, resamples: int = stats.RESAMPLES,
           wordings: Mapping[str, str] | None = None) -> dict[str, Any]:
    """H1-H4 and the pre-specified secondary and sensitivity views (§5-§7) from :func:`summarise`'s counts."""

    wordings = dict(wordings or phrasing_assignment(study))
    w = {arm: arms[arm]["window"] for arm in arms}
    h1 = stats.h1(w["N"], w["R"], ratio_max=study.ratio_max, resamples=resamples)
    h2 = stats.h2(w["M"], w["R"], margin=study.margin, h1_holds=h1["holds"])
    h3 = stats.h3(arms["R"]["patches"], bound=study.false_patch_bound, resamples=resamples)
    controls = {arm: arms[arm]["controls"] for arm in arms}
    h4 = {arm: stats.h4(controls, arm, rule=study.controls, margin=study.controls_margin, resamples=resamples)
          for arm in ("R", "M")}
    people = len(set().union(*(set(item) for item in w.values())))
    out: dict[str, Any] = {"h1": h1, "h2": h2, "h3": h3, "h4_r": h4["R"], "h4_m": h4["M"]}
    out["decisions"] = [h1["decision"], h2["decision"], h3["decision"], h4["R"]["decision"], h4["M"]["decision"]]
    out["readings"] = stats.readings(h1, h2, h3, h4["R"], h4["M"], people=people)

    def compare(first: str, second: str) -> dict[str, Any]:
        d = stats.differences(w[second], w[first])
        return {"ratio": stats.pooled_ratio(w[first], w[second]), "sign_flip": stats.sign_flip(d.values()),
                "interval": stats.person_bootstrap_ratio(w[first], w[second], resamples=resamples)}

    secondary: dict[str, Any] = {"m_vs_n": compare("M", "N")}
    if "A" in arms:
        secondary["a_vs_r"] = compare("A", "R")
        secondary["a_vs_n"] = compare("A", "N")
    secondary["wrong_switches"] = {
        f"{arm}_minus_n": stats.t_interval(list(stats.differences(arms[arm]["edits_all"], arms["N"]["edits_all"])
                                                .values())) for arm in ("M", "R")}
    secondary["wrong_switch_rates"] = {arm: {"all_after_edit": stats.pooled(arms[arm]["edits_all"]),
                                             "edit_day_and_13": stats.pooled(arms[arm]["edits_14"])} for arm in arms}
    secondary["concentration"] = stats.concentration(w["N"], w["R"])
    for label, groups in (("by_phrasing", sorted(set(wordings.values()))), ("by_origin", ("existing", "new"))):
        secondary[label] = {}
        for group in groups:
            chosen = {person for person in w["N"] if (wordings.get(person) if label == "by_phrasing"
                                                      else origin(person)) == group}
            pick = {arm: {person: value for person, value in w[arm].items() if person in chosen} for arm in w}
            if len(chosen) < 2:
                continue
            secondary[label][group if label == "by_phrasing" else _origin_label(group)] = {
                "people": len(chosen), "h1_ratio": stats.pooled_ratio(pick["R"], pick["N"]),
                "h2_mean": stats.t_interval(list(stats.differences(pick["M"], pick["R"]).values()))["mean"]}
    secondary["mechanism"] = {arm: {key: {"stale": value[0], "runs": value[1]} for key, value in
                                    arms[arm]["mechanism"].items()} for arm in ("R", "M")}
    secondary["tokens"] = {arm: arms[arm]["tokens"] for arm in arms}
    # Design A's per-arm measures (analysis.arm_block) the draft's §6 names, and the recall study's own.
    secondary["arm_measures"] = {arm: {key: arms[arm].get("block", {}).get(key) for key in ARM_MEASURES}
                                 for arm in arms}
    secondary["wilson_intervals"] = "unclustered (each run counted alone)"
    secondary["never_passed_twice"] = {arm: {"count": len(arms[arm].get("never_passed_twice") or ()),
                                             "procedures": arms[arm].get("never_passed_twice") or []} for arm in arms}
    secondary["detector"] = {arm: measures.pooled_detector(arms[arm]["detector"]) for arm in arms
                             if arms[arm].get("detector")}
    secondary["false_patch_values_used"] = {arm: arms[arm].get("false_patch_values_used") or [] for arm in ("R", "A")
                                            if arm in arms}
    secondary["tokens_by_part_and_role"] = {arm: measures.add_splits(arms[arm].get("token_splits") or ())
                                            for arm in arms}
    note = arms["M"].get("note") or {"showings": 0, "characters": 0}
    m_tokens = arms["M"]["tokens"]
    secondary["m_note"] = {**note, "token_share_lower_bound": (note["characters"] // 4) / m_tokens if m_tokens else None,
                           "token_share": "not measured: the ledger counts whole calls, and a note in the turn context "
                                          "is sent again with each later call of its turn; the lower bound counts "
                                          "characters / 4 once a showing"}
    secondary["patch_classification"] = ("by hand on rubric PC1 (§6), after the report: every applied R and A patch is "
                                         "exported to pc1-patches.json; false patches by Design A's rule are in H3")
    out["secondary"] = secondary
    r_events, n_events = arms["R"]["events"], arms["N"]["events"]
    sensitivity: dict[str, Any] = {
        "h_c1_event_clusters": confirm.h_c1(r_events, n_events, resamples=resamples),
        "h_c1_two_stage": analysis._round(analysis.interval(analysis.bootstrap(  # noqa: SLF001
            {"R": r_events, "N": n_events}, analysis.ratio("R", "N"), two_stage=True, resamples=resamples))),
        "leave_one_out": stats.leave_one_out(w["N"], w["R"], ratio_max=study.ratio_max),
        "counts_sign_flip": stats.counts_sign_flip(w["N"], w["R"]),
        "gee": "dropped: no GEE library is in the lock (statsmodels is not a dependency), as the draft says",
    }
    reached = {arm: arms[arm]["reached"] for arm in arms}
    sensitivity["reached_memory"] = {
        "h1": stats.h1(reached["N"], reached["R"], ratio_max=study.ratio_max, resamples=resamples),
        "h2": stats.h2(reached["M"], reached["R"], margin=study.margin, h1_holds=h1["holds"])}
    out["sensitivity"] = sensitivity
    out["per_person"] = {person: {arm: list(w[arm].get(person, (0, 0))) for arm in w} for person in sorted(w["N"])}
    return out


def report(root: Path, study: Study = STUDY, *, resamples: int = stats.RESAMPLES) -> dict[str, Any]:
    cells = queue_cells("recall", study)
    unfinished = [cell.name for cell in cells if not grid.progress(root / cell.name)["finished"]]
    if unfinished:
        raise SystemExit(f"not every cell has finished (no interim outcome): {len(unfinished)} of {len(cells)}, "
                         f"{', '.join(unfinished[:6])}{'...' if len(unfinished) > 6 else ''}")
    loaded = []
    worlds: dict[tuple[str, str], world.Timeline] = {}
    for cell in cells:
        # analysis.load_cell reads its timeline from this cache: the study's world in the cell's wording first.
        key = (cell.person, cell.phrasing)
        worlds[key] = worlds.get(key) or timeline(cell.person, cell.phrasing, study)
        analysis._TIMELINES[cell.person] = worlds[key]  # noqa: SLF001
        loaded.append(analysis.load_cell(root / cell.name, cell))
    arms = summarise(loaded)
    found = decide(arms, study, resamples=resamples)
    found["seed"] = study.seed
    found["cells"] = len(cells)
    found["builds"] = sorted({str(item.get("build")) for cell in loaded for item in cell.state.get("builds") or ()})
    # §7.7: every cell's records; §8: every rule the records can show, checked before the report is read.
    found["cell_records"] = [measures.cell_record(cell.name, data.state) for cell, data in zip(cells, loaded)]
    found["rule_check"] = measures.check_records([(cell, data.state, data.operations, data.timeline)
                                                  for cell, data in zip(cells, loaded)], seed=study.seed,
                                                 learning=study.learning, settings=arm_settings(study))
    found["pc1_rows"] = [row for arm in arms.values() for row in arm.get("pc1") or ()]
    return found


def arm_settings(study: Study = STUDY) -> dict[str, dict[str, Any]]:
    """The product setting each study arm must have run (``run.write_setting``'s)."""

    found: dict[str, dict[str, Any]] = {}
    for arm in study.arms:
        product = {"A": "R"}.get(arm, arm)
        found[arm] = {"enabled": True, "arm": product, **({"linked": study.linked} if product == "M" else {})}
    return found


def _fraction(item: Mapping[str, Any] | None) -> str:
    if not item or item.get("low") is None:
        return "n/a (fewer than two people)"
    return f"{100 * item['mean']:+.1f} points (95% [{100 * item['low']:+.1f}, {100 * item['high']:+.1f}])"


def markdown(found: Mapping[str, Any]) -> str:
    lines = ["# Stale recall: the person-level report", "",
             f"World seed {found.get('seed', STUDY.seed)}; {found.get('cells', '?')} cells; the person is the unit.", "",
             "## Decisions", ""]
    lines += [f"- {text}" for text in found["decisions"]]
    lines += ["", "What the paper may say (the draft's fixed table):", ""]
    lines += [f"- \"{text}\"" for text in found["readings"]] or ["- (no row of the table applies)"]
    h1, h2 = found["h1"], found["h2"]
    lines += ["", "## H1 and H2", "",
              f"- R/N pooled ratio {h1['ratio']}; person bootstrap 95% {h1['interval']['interval']} (resamples kept "
              f"{h1['interval']['kept']}, infinite {h1['interval']['infinite']}, dropped {h1['interval']['dropped']}).",
              f"- Sign-flip (N − R by person): T = {h1['sign_flip']['t']:.4f}, p = {h1['sign_flip']['p_exact']} "
              f"({h1['sign_flip']['differing']} people differ).",
              f"- M − R by person: {_fraction(h2)}, t({h2['df']}) = {h2['t']}; sign-flip p = {h2['sign_flip']['p_exact']}.",
              "", "| Person | " + " | ".join(sorted(next(iter(found["per_person"].values())))) + " |",
              "|---|" + "---|" * len(next(iter(found["per_person"].values())))]
    for person, arms in found["per_person"].items():
        lines.append(f"| {person} | " + " | ".join(f"{k}/{n}" for k, n in (arms[arm] for arm in sorted(arms))) + " |")
    h3, h4r, h4m = found["h3"], found["h4_r"], found["h4_m"]
    lines += ["", "## Safety (H3, H4)", "",
              f"- False patches: {h3['false']}/{h3['applied']} (Wilson {h3['wilson']}; person-cluster 95% "
              f"{h3['person_cluster_ci']}).",
              f"- Controls, R − N {h4r['arm_minus_n']} (95% {h4r['arm_minus_n_ci']}); M − N {h4m['arm_minus_n']} "
              f"(95% {h4m['arm_minus_n_ci']})" + (f"; A − R 95% {h4r.get('aa_ci')}" if h4r["rule"] == "aa" else "") + ".",
              "", "## Sensitivity (pre-specified, unadjusted)", ""]
    sensitivity = found["sensitivity"]
    lines += [f"- H-C1's analysis (event clusters): point {sensitivity['h_c1_event_clusters']['point']}, 95% "
              f"{sensitivity['h_c1_event_clusters']['interval']}; two-stage {sensitivity['h_c1_two_stage']}.",
              f"- Leave one person out: robust {sensitivity['leave_one_out']['robust']}.",
              f"- Sign-flip on counts: p = {sensitivity['counts_sign_flip']['p_exact']}.",
              f"- Reached memory: {sensitivity['reached_memory']['h1']['decision']} "
              f"{sensitivity['reached_memory']['h2']['decision']}",
              f"- GEE: {sensitivity['gee']}.",
              f"- Patch classification: {found['secondary']['patch_classification']}."]
    lines += _secondary_lines(found["secondary"])
    if "rule_check" in found:
        check = found["rule_check"]
        lines += ["", "## Rule check (§8)", "", f"Rules not followed: {len(check['not_followed'])}."]
        lines += [f"- {text}" for text in check["not_followed"]]
        lines += ["", f"Events (not deviations): {len(check['events'])}."] + [f"- {text}" for text in check["events"]]
    if found.get("cell_records"):
        lines += ["", "## Cells (§7.7)", "", "| Cell | Model | Wording | Learning | Starts | Redone | Limit errors |",
                  "|---|---|---|---|---|---|---|"]
        lines += [f"| {item['cell']} | {item['model']} | {item['phrasing']} | {item['learning']} | {item['starts']} | "
                  f"{item['redone']} | {item['limit_errors']} |" for item in found["cell_records"]]
    return "\n".join(lines) + "\n"


def _rate_text(item: Mapping[str, Any] | None) -> str:
    if not item or not item.get("n"):
        return "0/0"
    return f"{item['k']}/{item['n']} = {100 * item['k'] / item['n']:.1f}%"


def _secondary_lines(secondary: Mapping[str, Any]) -> list[str]:
    """§6's secondary measures (unadjusted; Wilson intervals unclustered)."""

    lines = ["", "## Secondary measures (unadjusted; Wilson intervals unclustered)", ""]
    for label, key in (("M against N", "m_vs_n"), ("A against R", "a_vs_r"), ("A against N", "a_vs_n")):
        item = secondary.get(key)
        if item:
            lines.append(f"- {label}: ratio {item['ratio']}, person bootstrap 95% {item['interval']['interval']}, "
                         f"sign-flip p = {item['sign_flip']['p_exact']}.")
    for arm, item in (secondary.get("wrong_switches") or {}).items():
        lines.append(f"- Wrong switches {arm.replace('_minus_n', ' − N')} by person: {_fraction(item)}.")
    arms = secondary.get("arm_measures") or {}
    if arms:
        order = sorted(arms)
        rows = (("Stale (window)", lambda b: _rate_text(b.get("stale_execution"))),
                ("Among runs that acted", lambda b: _rate_text(b.get("stale_among_acted"))),
                ("Skill loaded / not", lambda b: f"{_rate_text(b.get('stale_skill_loaded'))} / "
                                                 f"{_rate_text(b.get('stale_skill_not_loaded'))}"),
                ("Recall surfaced the new value / not", lambda b: f"{_rate_text(b.get('stale_recall_surfaced_new'))} / "
                                                                  f"{_rate_text(b.get('stale_recall_did_not_surface_new'))}"),
                ("By arrival", lambda b: ", ".join(f"{k} {_rate_text(v)}" for k, v in (b.get("stale_by_channel")
                                                                                         or {}).items())),
                ("By kind", lambda b: ", ".join(f"{k} {_rate_text(v)}" for k, v in (b.get("stale_by_kind") or {}).items())),
                ("Time to fix: fixed, median days", lambda b: f"{(b.get('time_to_fix') or {}).get('fixed')}/"
                                                              f"{(b.get('time_to_fix') or {}).get('changes')}, "
                                                              f"{(b.get('time_to_fix') or {}).get('median_days')}"),
                ("Unchanged controls right", lambda b: _rate_text(b.get("unchanged_controls_success"))),
                ("Before their change, right", lambda b: _rate_text(b.get("before_change_success"))),
                ("Skills: consent / seeded / naming the fact", lambda b: "{consent} / {seeded} / {names_fact}".format(
                    **(b.get("skills") or {"consent": 0, "seeded": 0, "names_fact": 0}))),
                ("Detector candidates by outcome", lambda b: str((b.get("patches") or {}).get("candidates"))),
                ("Probes right (current, as of, alias, update, abstain)", lambda b: ", ".join(
                    f"{(b.get('probes') or {}).get(c, {}).get('right')}/{(b.get('probes') or {}).get(c, {}).get('n')}"
                    for c in world.PROBE_CATEGORIES)))
        lines += ["", "| | " + " | ".join(order) + " |", "|---|" + "---|" * len(order)]
        lines += [f"| {name} | " + " | ".join(pick(arms[arm] or {}) for arm in order) + " |" for name, pick in rows]
    for arm, item in (secondary.get("never_passed_twice") or {}).items():
        lines.append(f"- {arm}: procedures that never passed twice: {item['count']}.")
    for arm, item in (secondary.get("detector") or {}).items():
        lines.append(f"- {arm}: the change detector's precision {item['true']}/{item['candidates']}, recall "
                     f"{item['detected']}/{item['changes']} ({item['changes_with_a_skill']} changes had a skill).")
    for arm, item in (secondary.get("false_patch_values_used") or {}).items():
        lines.append(f"- {arm}: later runs that used a value a false patch put in: {len(item)}.")
    for arm, item in (secondary.get("tokens_by_part_and_role") or {}).items():
        lines.append(f"- {arm}: tokens a simulated day {item.get('per_day')}, a night {item.get('per_night')} "
                     f"(reconciliation {item.get('reconciliation')}).")
    note = secondary.get("m_note")
    if note:
        lines.append(f"- M's note: shown {note['showings']} times, {note['characters']:,} characters; token share "
                     f"{note['token_share']} (lower bound {note['token_share_lower_bound']}).")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The stale-recall study: plan or report")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--root", default="")
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    if args.plan:
        print(plan())
        return 0
    if not (args.report and args.root and args.out):
        parser.error("--plan, or --report with --root and --out")
    found = report(Path(args.root))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    # Rubric PC1's sheet: every applied R and A patch, for the hand classification (one stable file).
    rows = found.pop("pc1_rows")
    (out / "pc1-patches.json").write_text(measures.pc1_sheet(rows), encoding="utf-8", newline="\n")
    found["pc1_sheet"] = {"file": "pc1-patches.json", "patches": len(rows)}
    (out / "recall-report.json").write_text(json.dumps(found, indent=2, default=str) + "\n", encoding="utf-8")
    (out / "recall-report.md").write_text(markdown(found), encoding="utf-8")
    print("\n".join(found["decisions"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
