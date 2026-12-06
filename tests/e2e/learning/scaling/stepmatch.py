"""The step-matched study (``paper/PREREG-STEPMATCH.md``, version 1): does on-policy relabelling's lead over
plain fine-tuning survive when plain fine-tuning gets DAgger's optimiser steps? Trainings are the unit of the primary
test. Served at 65,536 tokens, every arm on **fresh held-out tasks**: simulated days 451-530 of the same three seeded
people (D2).

    python -m tests.e2e.learning.scaling.stepmatch --plan --out <folder> --scratch <folder> [--decide D1=A ...]
    python -m tests.e2e.learning.scaling.stepmatch --study-out <study>/out --study-data <study>/scratch/study/data \\
        --seeds-out <seeds>/out --eval-profile <folder> --gpu-booking <file> [--lane lane-paper] [--cap-tokens N] \\
        --out <folder> --scratch <folder> train evaluate analyse
    python -m tests.e2e.learning.scaling.stepmatch --report --out <folder> --scratch <folder> ...
    python -m tests.e2e.learning.scaling.stepmatch --dry-run --out <folder> --scratch <folder> [--decide D1=A ...]

**Methods and arms** (§4), each arm one trained model, each served at 65,536 tokens with the study's small-context
prompt kept (the replication's ``--envelope study``), each running every fresh request 3 times:

- ``dagger``: ``dagger-a`` (the study's ``dagger-1000``), ``dagger-b`` and ``dagger-c`` (the seed study's), reused;
  ``dagger-d`` and ``dagger-e`` new, the seed study's DAgger procedure (``seeds_worker.SeedTraining.dagger``) with
  their own seeds;
- ``sft-one``: the 1,000-target subset, **each target its own row** (:func:`one_target_rows`): ``sft-1000``'s own split
  first (196 training rows, 21 validation), then one row per target, 878 training and 122 validation rows; the
  recipe unchanged, ⌈878 / 4⌉ × 3 = 660 steps;
- ``sft-long``: the same 196 rows in their usual format, the recipe's passes set to 14 (``worker.recipe_for(...,
  epochs=14)``): ⌈196 / 4⌉ × 14 = 686 steps;
- ``sft``: ``sft-a``, ``sft-b`` (the study's ``sft-1000`` and ``sft-1000b``) and ``sft-c`` (the seed study's), reused.

**The open decisions** (§12) are one setting each (:data:`DECISIONS`), the draft's recommended answer the default:
D1 ``trainings`` (A: 3 per new control, no new DAgger; B: 5, no new DAgger; C: 5 and 2 new DAgger), D2 ``block``
(``fresh``: days 451-530 for every arm; ``seeds``: the new arms only on days 371-450, against the seed study's runs),
D3 ``sft_long_pass`` (``product``: the product's walk-back; ``last``: only the last pass counts as step-matched), D4
``sft_one_targets`` (``subset``: sft-1000's own 1,000 targets; ``dagger-requests``: the teacher's rows for DAgger's
own requests), D5 ``primary`` (``pooled`` or ``welch``), D6 ``reevaluate_sft`` (yes or no). ``--decide D1=A`` changes
one for ``--plan`` and ``--dry-run`` only: a real stage runs the pinned design.

**Ready check, step check and crashes** (§4.5): every new model, round-1 models included, passes the product's ready
check; an ``sft-one`` or ``sft-long`` model also passes the step check (:func:`step_check`: the pass the product keeps
holds at least 610 steps, 90% of ``dagger-a``'s 678). One that fails either is reported and retrained once with
20261218; a second failure leaves the slot empty (reported; the study goes on). A crash before a model exists starts
that training again once with the same seed (logged, not a retrain); a second crash leaves the slot empty. Before any
training, the recipe's planned steps must be the draft's (:func:`check_planned`: 660 and 686), and sft-one's rows
878 and 122 (D4 ``subset``), else the stage refuses.

**Order** (§4.6, fixed): train ``sft-one-a`` to ``-e``, then ``sft-long-a`` to ``-e``, then ``dagger-d`` and
``dagger-e`` (the only trainings that use the ChatGPT lane, last); evaluate, each arm in full before the next, interleaving the methods by letter (``dagger-a``, ``sft-one-a``,
``sft-long-a``, ``sft-a``, ``dagger-b``, ...).

**Stages** run only when named, each continuing from its own state under ``--out``: ``train`` (a child,
``stepmatch_worker.py train``, in ``<scratch>/train/data``, its engine and server linked from the study's profile and
its versions numbered after the seed study's), ``evaluate`` (a child, ``stepmatch_worker.py local``, in
``<scratch>/local/data``) and ``analyse`` (``stepmatch_analysis.py``, only once every arm has finished, §8). ``--report``
runs ``analyse`` alone: each hypothesis's decision in ``analyse/report.json`` and ``report.md``.

``--plan`` prints the block (its requests, person-days, wording and the template mix it will actually use: the
generator's data log stops at day 400, so the block has no ledger tasks), the cells (every arm, its method, seed and
steps), the trainings, the GPU-hours, the tokens and the days, from the generator alone: it reads no folder, starts
nothing and reaches nothing. ``--dry-run`` makes a made-up finished study and seed study and runs every stage on one
person and two fresh days, one run each, with the scripted model on loopback (ports 8160-8169) and the fake trainer.

**Pinned before the first run** (§8): ``build.json`` (the commit, the code hash, the design with its decisions, this
pre-registration's hash, the two studies it reads); ``fresh.json`` (every block request with its repeated-wording flag
against days 1-450, after checking that generating to day 530 leaves days 1-290, 1-370 and 1-450 as the earlier
generations made them); ``models.json`` (the six reused files as the seed study logged them, checked against that log
before their first run; every new file once it is ready). While the pre-registration is a draft a real stage refuses.

It writes only under ``--out`` and ``--scratch`` and reads the two studies' folders without writing there. One
``--cap-tokens`` (150M ChatGPT-lane tokens, §8) covers both children (exit 75 at the cap, 76 on a usage or rate limit).
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import os
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from tests.e2e.learning.scaling import replicate, seeds
from tests.e2e.learning.scaling.explore import _inside, child_env, read_lines
from tests.e2e.learning.scaling.replicate import Halt, sha256_file
from tests.e2e.learning.scaling.study import (
    EXIT_PROVIDER_LIMIT,
    EXIT_TOKEN_CAP,
    Runner,
    Stopped,
    _run_child,
    code_hash,
    commit,
    read_json,
    write_json,
)
from tests.e2e.learning.seeded.scratch import ScratchError, check_scratch

PREREG = "PREREG-STEPMATCH.md"
#: Version 1, fixed Sun 6 Dec 2026 20:07 GMT and approved by the participant; its hash filed publicly before any
#: run. A real stage refuses while the version is below 1.
PREREG_VERSION = 1
PREREG_SHA256 = "69eadd1af593c2847f49ef5998cf651d05433203ea05289af96b342de4ead3a8"
AMENDMENTS: tuple[str, ...] = ()

STAGES = ("train", "evaluate", "analyse")
CHILDREN = ("train", "local")
METHODS = ("dagger", "sft-one", "sft-long", "sft")
#: The methods whose models must be step-matched (§4.5).
STEP_MATCHED = ("sft-one", "sft-long")
LETTERS = "abcde"
#: The reused arms (§4.4), where each one's model comes from (a study's own arm) and its training seed.
REUSED_FROM = {"dagger-a": ("study", "dagger-1000"), "dagger-b": ("seeds", "dagger-b"), "dagger-c": ("seeds", "dagger-c"),
               "sft-a": ("study", "sft-1000"), "sft-b": ("study", "sft-1000b"), "sft-c": ("seeds", "sft-c")}
REUSED_SEEDS = {"dagger-a": 3407, "dagger-b": 20261122, "dagger-c": 20261123, "sft-a": 3407, "sft-b": 3408,
                "sft-c": 20261121}
#: Their final models' optimiser steps (§4's table; the studies' ``train/state.json``).
REUSED_STEPS = {"dagger-a": 678, "dagger-b": 681, "dagger-c": 678, "sft-a": 147, "sft-b": 147, "sft-c": 147}
#: D1's options: (trainings of each new control, new DAgger trainings).
TRAININGS = {"A": (3, 0), "B": (5, 0), "C": (5, 2)}
#: The open decisions (§12): the setting each one is and its options, the recommended one first.
DECISIONS: dict[str, tuple[str, tuple[Any, ...]]] = {
    "D1": ("trainings", ("C", "A", "B")),
    "D2": ("block", ("fresh", "seeds")),
    "D3": ("sft_long_pass", ("product", "last")),
    "D4": ("sft_one_targets", ("subset", "dagger-requests")),
    "D5": ("primary", ("pooled", "welch")),
    "D6": ("reevaluate_sft", (True, False)),
}
#: The generator's two ledger templates: its data log stops at day 400, so none is made after about day 410 (§3).
LEDGER_TEMPLATES = ("ledger_total", "ledger_json")
TEACHER = seeds.TEACHER
LANE = "lane-paper"
LABEL = "stepmatch"
FORMAT = "row_bot.learning.scaling_stepmatch_report"

# ── What --plan estimates with (each says where it comes from) ───────────────
#: The seed study's evaluation (``local/state.json``): 50,071.6 GPU-seconds (runs 49,988.5, serving 83.1) for its
#: 8,730 runs (6 arms × 485 × 3), 5.74 s a run.
EVAL_GPU_SECONDS_PER_RUN = 50_071.6 / 8_730
#: Its arms' own spread: 1.858 to 2.685 GPU-hours for 1,455 runs each.
EVAL_ARM_HOURS = (1.858, 2.685)
EVAL_ARM_RUNS = 1_455
#: Its local tokens: 536,321,371 over the same 8,730 runs.
LOCAL_TOKENS_PER_RUN = 536_321_371 / 8_730
#: The study's training seconds a step: ``sft-1000`` 2,533.8 s for 147 steps (its usual rows) and ``dagger-1000``
#: 9,401.9 s for 678 (one target a row).
SECONDS_PER_STEP_PLAIN = 2_533.8 / 147
SECONDS_PER_STEP_ONE = 9_401.9 / 678
#: The two studies' ready checks: 163.9 to 240.2 s.
READY_SECONDS = (163.9, 240.2)
#: A new DAgger training with its round-1 model, ready checks and student runs: the seed study's dagger-c and dagger-b.
DAGGER_HOURS = (4.261, 4.334)
#: The starting model's export: 180 s in the study's records.
START_SECONDS = 180.0
#: DAgger's relabelling in the seed study: dagger-b 8,460,313 and dagger-c 8,683,383 ChatGPT-lane tokens.
RELABEL_TOKENS = (8_460_313, 8_683_383)
#: A version's Q8_0 GGUF.
GGUF_BYTES = 9_786_060_672
#: The seed study's wall time for its GPU-hours: 46.6 hours for 23.2 (nights, a shared card and an outage).
WALL_PER_GPU_HOUR = 46.6 / 23.2


# ── The design ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class StepDesign:
    """The study's numbers (§2-§9) and its open decisions (§12); the defaults are the draft's. Pinned with the build."""

    people: tuple[str, ...] = ("idris", "mara", "wren")
    seed: int = 20261105
    #: D2 ``fresh``'s block, and ``seeds``'s (the seed study's own).
    fresh_days: tuple[int, int] = (451, 530)
    seeds_days: tuple[int, int] = (371, 450)
    #: The earlier generations' last days (the study's, the replication's, the seed study's): generating to the
    #: block's last day must leave each one's days as it made them (§3).
    earlier_ends: tuple[int, ...] = (290, 370, 450)
    # The open decisions (§12).
    trainings: str = "C"
    block: str = "fresh"
    sft_long_pass: str = "product"
    sft_one_targets: str = "subset"
    primary: str = "pooled"
    reevaluate_sft: bool = True
    # Seeds (§4), proposed; none used yet.
    sft_one_seeds: tuple[int, ...] = (20261201, 20261202, 20261203, 20261204, 20261205)
    sft_long_seeds: tuple[int, ...] = (20261206, 20261207, 20261208, 20261209, 20261210)
    dagger_seeds: tuple[int, ...] = (20261216, 20261217)
    retrain_seed: int = 20261218
    # Steps (§4.1, §4.2, §4.5).
    sft_long_passes: int = 14
    sft_one_steps: int = 660
    sft_long_steps: int = 686
    #: sft-one's training and validation rows after one row per target (D4 ``subset``).
    sft_one_split: tuple[int, int] = (878, 122)
    dagger_steps: int = 678
    #: §4.5: the kept pass holds at least this many steps (90% of 678, as the draft states it).
    min_steps: int = 610
    runs: int = 3
    task_tokens: int = 150_000
    seconds: float = 900.0
    context: int = 65_536
    envelope: str = "study"
    analysis_seed: int = 20261022
    resamples: int = 10_000
    permutations: int = 10_000
    min_tasks: int = 60
    #: §5: each side of a hypothesis needs this many trainings that passed §4.5.
    min_trainings: int = 3
    alpha: float = 0.05
    dry_run: bool = False

    def __post_init__(self) -> None:
        for number, (name, options) in DECISIONS.items():
            if getattr(self, name) not in options:
                raise ScratchError(f"{number} ({name}) is {getattr(self, name)!r}: one of {', '.join(map(str, options))}")
        per_control, new_dagger = TRAININGS[self.trainings]
        if len(self.sft_one_seeds) < per_control or len(self.sft_long_seeds) < per_control or len(
                self.dagger_seeds) < new_dagger:
            raise ScratchError(f"D1 {self.trainings} needs {per_control} seeds per control and {new_dagger} for DAgger")

    # ── The block ───────────────────────────────────────────────────────

    @property
    def block_days(self) -> tuple[int, int]:
        return tuple(self.fresh_days if self.block == "fresh" else self.seeds_days)  # type: ignore[return-value]

    @property
    def reference_days(self) -> tuple[int, int]:
        """The days before the block: unchanged by generating further; the repeated-wording reference."""

        return (1, self.block_days[0] - 1)

    # ── The arms ────────────────────────────────────────────────────────

    @property
    def per_control(self) -> int:
        return TRAININGS[self.trainings][0]

    @property
    def new_dagger(self) -> int:
        return TRAININGS[self.trainings][1]

    def arms_of(self, method: str) -> list[str]:
        """``method``'s arms, by letter."""

        count = {"dagger": 3 + self.new_dagger, "sft-one": self.per_control, "sft-long": self.per_control,
                 "sft": 3}[method]
        return [f"{method}-{letter}" for letter in LETTERS[:count]]

    def arms(self) -> list[str]:
        """Every arm the analysis has (D6 ``no`` leaves ``sft`` out, unless D2 reuses the seed study's runs)."""

        return [arm for method in METHODS if method != "sft" or self.reevaluate_sft or self.block == "seeds"
                for arm in self.arms_of(method)]

    def new_arms(self) -> list[str]:
        return [arm for arm in self.arms() if arm not in REUSED_FROM]

    def evaluated(self) -> list[str]:
        """The arms this study runs: every arm (D2 ``fresh``) or the new ones (``seeds``)."""

        return self.arms() if self.block == "fresh" else self.new_arms()

    def train_order(self) -> list[str]:
        """§4.6: sft-one, then sft-long, then the new DAgger trainings (the only ones using the ChatGPT lane)."""

        return [arm for method in ("sft-one", "sft-long", "dagger") for arm in self.arms_of(method)
                if arm not in REUSED_FROM]

    def evaluate_order(self) -> list[str]:
        """§4.6: by letter, the methods interleaved (dagger, sft-one, sft-long, sft)."""

        chosen = set(self.evaluated())
        return [f"{method}-{letter}" for letter in LETTERS for method in METHODS if f"{method}-{letter}" in chosen]

    def seed_of(self, arm: str) -> int:
        """A new arm's training seed (a DAgger arm's round-1 model's too); a reused arm's own."""

        if arm in REUSED_SEEDS:
            return REUSED_SEEDS[arm]
        method, letter = method_of(arm), arm.rsplit("-", 1)[1]
        index = LETTERS.index(letter)
        if method == "dagger":
            return self.dagger_seeds[index - 3]
        return (self.sft_one_seeds if method == "sft-one" else self.sft_long_seeds)[index]

    def planned_steps(self, method: str) -> int | None:
        """The steps the draft gives a method's training (None: no figure, D4 ``dagger-requests``)."""

        if method == "sft-one":
            return self.sft_one_steps if self.sft_one_targets == "subset" else None
        if method == "sft-long":
            return self.sft_long_steps
        return None

    # ── Serialisation ───────────────────────────────────────────────────

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StepDesign:
        known = {item.name for item in fields(cls)}
        return cls(**{key: tuple(value) if isinstance(value, list) else value for key, value in data.items()
                      if key in known})

    def scaling(self) -> Any:
        """The study's own ``Design`` for its functions (``worker.owners``, ``analysis.paired``): the days before the
        block as the first block and this block as the held-out one."""

        from tests.e2e.learning.scaling.design import Design

        return Design(people=self.people, seed=self.seed, training_days=self.reference_days,
                      held_out_days=self.block_days, runs=self.runs, task_tokens=self.task_tokens, seconds=self.seconds,
                      analysis_seed=self.analysis_seed, resamples=self.resamples, permutations=self.permutations,
                      min_tasks=self.min_tasks, dry_run=self.dry_run)


DESIGN = StepDesign()
#: The dry run's: one person, two fresh days, one run each, few resamples; its made-up study's subset (9 targets in 3
#: rows, too few conversations for a validation split) gives sft-one 9 rows (9 steps) and sft-long 14.
DRY_DESIGN = StepDesign(people=("mara",), fresh_days=(451, 452), seeds_days=(371, 372), earlier_ends=(450,), runs=1,
                        sft_one_steps=9, sft_long_steps=14, sft_one_split=(9, 0), dagger_steps=3, min_steps=9,
                        resamples=200, permutations=200, min_tasks=1, dry_run=True)


def method_of(arm: str) -> str:
    """An arm's method: ``sft-one-b`` → ``sft-one``."""

    return arm.rsplit("-", 1)[0]


def decide(design: StepDesign, choices: Sequence[str] = ()) -> StepDesign:
    """``design`` with ``choices`` (``D1=A``, ``D6=no``) made: each names a decision of §12 and one of its options."""

    changes: dict[str, Any] = {}
    for choice in choices:
        number, _, value = str(choice).partition("=")
        number = number.strip().upper()
        if number not in DECISIONS:
            raise ScratchError(f"{choice!r}: name a decision of §12 ({', '.join(DECISIONS)}) as D1=A")
        name, options = DECISIONS[number]
        found: Any = value.strip()
        if isinstance(options[0], bool):
            if found.lower() not in ("yes", "no", "true", "false"):
                raise ScratchError(f"{choice!r}: {number} is yes or no")
            found = found.lower() in ("yes", "true")
        elif number == "D1":
            found = found.upper()
        if found not in options:
            raise ScratchError(f"{choice!r}: {number} is one of {', '.join(map(str, options))}")
        changes[name] = found
    return dataclasses.replace(design, **changes) if changes else design


def decisions(design: StepDesign) -> dict[str, Any]:
    """Each open decision as the design makes it, beside its options and the draft's recommendation."""

    return {number: {"setting": name, "chosen": getattr(design, name), "options": list(options),
                     "recommended": options[0], "as_recommended": getattr(design, name) == options[0]}
            for number, (name, options) in DECISIONS.items()}


# ── One target a row (§4.1) ──────────────────────────────────────────────────


def one_target_rows(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A training row as one row per training target (an assistant message at weight 1), in order. The row for target
    k is DAgger's row shape (``dagger.row``) with the teacher's own prefix: the row's other keys (its tools), every
    message before target k as context with the earlier assistant messages at weight 0, and target k at weight 1;
    nothing after it. A target the row keeps as context (weight 0, a subset's trimmed tail) makes no row."""

    messages = list(row.get("messages") or ())
    rest = {key: copy.deepcopy(value) for key, value in row.items() if key != "messages"}
    found: list[dict[str, Any]] = []
    for index, message in enumerate(messages):
        if message.get("role") != "assistant" or not message.get("weight"):
            continue
        context = [{**copy.deepcopy(item), "weight": 0} if item.get("role") == "assistant" else copy.deepcopy(item)
                   for item in messages[:index]]
        found.append({**copy.deepcopy(rest), "messages": [*context, {**copy.deepcopy(message), "weight": 1}]})
    return found


def one_target_examples(examples: Sequence[Any]) -> list[Any]:
    """Dataset examples as one example per target (:func:`one_target_rows`), each keeping its source's conversation,
    time and provider; its id is ``<source>/t<k>``. Its length isn't measured yet (``tokens`` None); its estimate is the
    source's (a prefix is never longer)."""

    return [dataclasses.replace(example, id=f"{example.id}/t{number}", row=row, tokens=None,
                                estimated_tokens=int(example.tokens if example.tokens is not None
                                                     else example.estimated_tokens))
            for example in examples for number, row in enumerate(one_target_rows(example.row), start=1)]


class Presplit(list):
    """Examples already split for training and validation: the trainer compiles them as they are (``worker.
    compile_rows``), so sft-one keeps ``sft-1000``'s own split instead of the product's split of the new rows."""

    def __init__(self, train: Sequence[Any], validation: Sequence[Any]) -> None:
        super().__init__([*train, *validation])
        self.train = list(train)
        self.validation = list(validation)


def one_target_split(compiled: Any) -> Presplit:
    """sft-one's rows from the product's split of its source rows (``compiled``): each side one row per target."""

    return Presplit(one_target_examples(compiled.train), one_target_examples(compiled.validation))


# ── The step check (§4.5) ────────────────────────────────────────────────────


class StepMismatch(ScratchError):
    """A training whose planned steps aren't the draft's: the data or the recipe isn't what §4 describes."""


def check_planned(method: str, steps: int, design: StepDesign) -> None:
    """Refuse a training whose recipe plans other steps than the draft gives the method (660, 686), or, without a
    figure (D4 ``dagger-requests``), fewer than §4.5's floor."""

    wanted = design.planned_steps(method)
    if wanted is not None and int(steps) != wanted:
        raise StepMismatch(f"{method} plans {steps} steps, not the {wanted} of §4: not the draft's rows or recipe")
    if wanted is None and int(steps) < design.min_steps:
        raise StepMismatch(f"{method} plans {steps} steps, fewer than §4.5's {design.min_steps}")


def kept_steps(entry: Mapping[str, Any]) -> int | None:
    """The optimiser steps the pass the product kept holds (the engine's own rule: a pass ends at its number × the
    steps a pass takes, the last at the last step); None for a training with no steps."""

    steps = int(entry.get("steps") or 0)
    if not steps:
        return None
    kept = entry.get("kept_pass") or {}
    number, of = int(kept.get("pass") or 0), int(kept.get("of") or 0)
    if not of or number >= of:
        return steps
    return number * max(1, steps // of)


def step_check(entry: Mapping[str, Any], method: str, design: StepDesign) -> dict[str, Any]:
    """§4.5 for a ready model: an ``sft-one`` or ``sft-long`` model is step-matched only when its kept pass holds at
    least ``design.min_steps`` (D3 ``last``: and is the last pass). Other methods aren't checked (``matched`` None)."""

    kept = entry.get("kept_pass") or {}
    steps = kept_steps(entry)
    found: dict[str, Any] = {"method": method, "planned": entry.get("steps"), "kept_pass": kept.get("pass"),
                             "of": kept.get("of"), "kept_steps": steps, "floor": design.min_steps, "matched": None}
    if method not in STEP_MATCHED:
        return found
    if steps is None or steps < design.min_steps:
        found.update(matched=False, why=f"not step-matched: its kept pass ({kept.get('pass', '—')} of "
                                        f"{kept.get('of', '—')}) holds {steps} steps, fewer than {design.min_steps}")
    elif method == "sft-long" and design.sft_long_pass == "last" and kept.get("pass") != kept.get("of"):
        found.update(matched=False, why=f"not step-matched: D3 counts the last pass only; the product kept pass "
                                        f"{kept.get('pass')} of {kept.get('of')}")
    else:
        found["matched"] = True
    return found


# ── The block ────────────────────────────────────────────────────────────────


def _as_replication(design: StepDesign, last: int) -> Any:
    """The replication's own shape of a design (its ``blocks``, ``fresh_block`` and ``unchanged_days``): the days to
    ``last`` as its study days and this block as its fresh block."""

    return SimpleNamespace(people=design.people, seed=design.seed, study_days=(1, int(last)),
                           fresh_days=design.block_days)


def unchanged_days(design: StepDesign) -> dict[str, Any]:
    """Whether generating to the block's last day leaves every request of each earlier generation's days as it made
    them (the study to day 290, the replication to 370, the seed study to 450; only those before the block)."""

    found = {}
    for end in design.earlier_ends:
        if end < design.block_days[0]:
            found[f"1-{end}"] = replicate.unchanged_days(_as_replication(design, end))
    return {"unchanged": all(item["unchanged"] for item in found.values()), "generations": found}


def fresh_block(design: StepDesign) -> dict[str, dict[str, Any]]:
    """Every block request: its person, day, cluster, template and repeated-wording flag (against every person's
    requests of the days before the block)."""

    return replicate.fresh_block(_as_replication(design, design.reference_days[1]))


def task_mix(design: StepDesign, fresh: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The templates the block uses, overall and per person, its ledger tasks (none after about day 410), and the seed
    study's block (days 371-450) from the same generation beside it."""

    def mix(items: Sequence[Mapping[str, Any]]) -> dict[str, int]:
        return dict(Counter(str(item["template"]) for item in items).most_common())

    overall = mix(list(fresh.values()))
    earlier = replicate.fresh_block(SimpleNamespace(people=design.people, seed=design.seed, study_days=(1, 370),
                                                    fresh_days=(371, min(450, design.block_days[0] - 1)))) \
        if design.block == "fresh" else {}
    return {"by_template": overall,
            "by_person": {person: mix([item for item in fresh.values() if item["person"] == person])
                          for person in design.people},
            "ledger_tasks": sum(count for template, count in overall.items() if template in LEDGER_TEMPLATES),
            "templates": len(overall),
            "seed_study_block": {"days": [371, min(450, design.block_days[0] - 1)], "by_template": mix(
                list(earlier.values()))} if earlier else None,
            "note": "the generator's data log has rows to simulated day 400 only (75 days before day 1 and 400 after), "
                    "so its two ledger templates make no request after about day 410; extending it would change "
                    "requests of days 401-450, so it is not done, and the other templates fill the days (§3)"}


# ── The plan ─────────────────────────────────────────────────────────────────


def _hours(seconds: float) -> float:
    return round(seconds / 3600, 2)


def training_hours(design: StepDesign, arm: str) -> tuple[float, float]:
    """A new arm's training GPU-hours, low and high (§9's basis): steps at the seconds a step its rows took in the
    study, plus a ready check; a new DAgger training as the seed study's took."""

    method = method_of(arm)
    if method == "dagger":
        return DAGGER_HOURS
    steps = design.planned_steps(method) or design.dagger_steps
    if method == "sft-one":
        return (_hours(steps * SECONDS_PER_STEP_ONE + READY_SECONDS[0]),
                _hours(steps * SECONDS_PER_STEP_PLAIN + READY_SECONDS[1]))
    return (_hours(steps * SECONDS_PER_STEP_PLAIN + READY_SECONDS[0]),
            _hours(steps * SECONDS_PER_STEP_PLAIN + READY_SECONDS[1]))


def plan(design: StepDesign = DESIGN) -> dict[str, Any]:
    """What the study would do (see the module's docstring): nothing runs, nothing is reached, no folder is read."""

    fresh = fresh_block(design)
    days = unchanged_days(design)
    requests = len(fresh)
    repeated = sum(1 for item in fresh.values() if item["repeated"])
    runs_per_arm = requests * design.runs
    order = design.evaluate_order()
    new = design.new_arms()
    evaluation = {arm: round(runs_per_arm * EVAL_GPU_SECONDS_PER_RUN / 3600, 2) for arm in order}
    eval_range = [round(len(order) * hours * runs_per_arm / EVAL_ARM_RUNS, 1) for hours in EVAL_ARM_HOURS]
    training = {arm: list(training_hours(design, arm)) for arm in design.train_order()}
    start = _hours(START_SECONDS)
    trained = [round(start + sum(item[side] for item in training.values()), 1) for side in (0, 1)]
    evaluated = round(sum(evaluation.values()), 1)
    new_dagger = [arm for arm in new if method_of(arm) == "dagger"]
    relabel = round(len(new_dagger) * sum(RELABEL_TOKENS) / len(RELABEL_TOKENS))
    gguf_count = len(new) + len(new_dagger) + 1
    total = [round(trained[0] + evaluated, 1), round(trained[1] + evaluated, 1)]
    df = len(design.arms()) - len({method_of(arm) for arm in design.arms()})

    def cell(arm: str) -> dict[str, Any]:
        method = method_of(arm)
        entry: dict[str, Any] = {"arm": arm, "method": method, "training_seed": design.seed_of(arm),
                                 "evaluated": order.index(arm) + 1 if arm in order else None,
                                 "runs": runs_per_arm if arm in order else 0, "context": design.context}
        if arm in REUSED_FROM:
            source, model = REUSED_FROM[arm]
            entry.update({"model": f"reused: the {'study' if source == 'study' else 'seed study'}'s {model}",
                          "steps": REUSED_STEPS[arm],
                          "file_hash": "checked against the seed study's logged SHA-256 before its first run"})
            if arm not in order:
                entry["runs_from"] = "the seed study's own runs on days 371-450 (D2 seeds)"
        else:
            entry.update({
                "model": {"dagger": "new: the seed study's DAgger procedure (two rounds of 500 rows, one target a row)",
                          "sft-one": "new: the 1,000-target subset, each target its own row (sft-1000's split first)"
                          if design.sft_one_targets == "subset" else "new: the teacher's rows for DAgger's own "
                          "requests, each target its own row (D4)",
                          "sft-long": f"new: the 1,000-target subset in its usual rows, {design.sft_long_passes} "
                                      "passes"}[method],
                "steps": design.planned_steps(method) or "about 678",
                "trained": design.train_order().index(arm) + 1,
                "step_check": (f"the kept pass holds at least {design.min_steps} steps"
                               + (" and is the last" if method == "sft-long" and design.sft_long_pass == "last" else "")
                               if method in STEP_MATCHED else None),
                "if_not_ready_or_not_step_matched": f"retrained once with {design.retrain_seed}; a second failure "
                                                    "leaves the slot empty (reported)",
                "if_it_crashes": "started again once with the same seed (logged); a second crash leaves the slot "
                                 "empty"})
        return entry

    return {
        "prereg": {"file": PREREG, "version": PREREG_VERSION, "sha256": PREREG_SHA256 or None,
                   "amendments": list(AMENDMENTS),
                   "state": "draft: a real stage refuses until version 1 is fixed" if PREREG_VERSION < 1 else "fixed"},
        "decisions": decisions(design),
        "design": design.to_dict(),
        "block": {"days": list(design.block_days), "requests": requests,
                  "person_days": len({item["cluster"] for item in fresh.values()}),
                  "by_person": dict(Counter(item["person"] for item in fresh.values())),
                  "repeated_wording": repeated, "new_wording": requests - repeated,
                  "repeated_rule": f"the same prompt text as a request of days {design.reference_days[0]}-"
                                   f"{design.reference_days[1]} (any of the people)"},
        "earlier_days": days,
        "task_mix": task_mix(design, fresh),
        "cells": [cell(arm) for arm in design.arms()],
        "order": {"train": design.train_order(), "evaluate": order},
        "trainings": {"new_models": len(new), "round_1_models": len(new_dagger), "starting_model_export": 1,
                      "by_method": {method: [arm for arm in new if method_of(arm) == method]
                                    for method in ("dagger", "sft-one", "sft-long")},
                      "retrain_seed": design.retrain_seed,
                      "per_method_in_the_analysis": {method: len(design.arms_of(method)) for method in METHODS
                                                     if any(method_of(arm) == method for arm in design.arms())}},
        "runs": {"per_task": design.runs, "per_arm": runs_per_arm, "arms": len(order),
                 "total": runs_per_arm * len(order), "model_call_error": "rerun once at once"},
        "analysis": {"unit": "a training (its rate on the whole block, the tasks counted in every arm)",
                     "primary": design.primary, "df": df,
                     "confirmatory": {"H1": "dagger − sft-one", "H2": "dagger − sft-long"},
                     "correction": "Holm across H1 and H2 at 0.05",
                     "minimums": {"tasks": design.min_tasks, "trainings_each_side": design.min_trainings}},
        "gpu_hours": {"training": {**{arm: hours for arm, hours in training.items()}, "starting model": start,
                                   "total": trained},
                      "evaluation": {**evaluation, "total": evaluated, "range": eval_range},
                      "total": total,
                      "basis": "training: sft-one at 13.9 (one-target rows) to 17.2 s a step (usual rows), sft-long at "
                               "17.2, each with a ready check of 164-240 s; a new DAgger training as the seed study's "
                               "4.261-4.334; the starting model's export about 3 min. Evaluation: the seed study's "
                               "5.74 s a run with serving (its arms 1.86-2.69 GPU-h for 1,455 runs, the range). A "
                               "retraining adds that model's own time; each sft-long walk-back about 0.05"},
        "tokens": {"chatgpt_lane": {"relabelling": relabel, "evaluation": 0, "total": relabel, "cap": 150_000_000,
                                    "basis": "the seed study's DAgger relabelling, 8,460,313 and 8,683,383 tokens a "
                                             "training; the arms are local and the simulated person's approvals are a "
                                             "fixed policy"},
                   "local_evaluation": round(runs_per_arm * len(order) * LOCAL_TOKENS_PER_RUN),
                   "local_basis": "the seed study's 61,434 local tokens a run"},
        "days": {"gpu": [round(total[0] / 24, 1), round(total[1] / 24, 1)],
                 "wall": [round(total[0] * WALL_PER_GPU_HOUR / 24, 1), round(total[1] * WALL_PER_GPU_HOUR / 24, 1)],
                 "note": "wall days at the seed study's 2 hours a GPU-hour (nights, a shared card, an outage); the card "
                         "takes no new work from 00:25 to 08:00 and gives way to the participant and other lanes"},
        "disk_gb": {"training_profile": round(gguf_count * GGUF_BYTES / 1e9),
                    "note": f"{gguf_count} GGUFs at 9.8 GB ({len(new)} models, {len(new_dagger)} round-1 models, the "
                            "starting model's export), besides checkpoints"},
        "budget_per_run": {"tokens": design.task_tokens, "steps": "the task's own step limit × 3 tool calls",
                           "seconds": design.seconds},
    }


# ── The model files ──────────────────────────────────────────────────────────


def reused_files(study_out: Path, seeds_out: Path) -> tuple[dict[str, tuple[str, str, Path]], dict[str, Any]]:
    """The six reused arms (ref, name on Row-Bot's server, GGUF) and their files as the seed study logged them: the
    GGUF its ``models.json`` names, the ref its studies' training records give."""

    logged = read_json(seeds_out / "models.json").get("models") or {}
    study = read_json(study_out / "train" / "state.json").get("arms") or {}
    trained = read_json(seeds_out / "train" / "state.json")
    found: dict[str, tuple[str, str, Path]] = {}
    for arm, (source, key) in REUSED_FROM.items():
        entry = study.get(key) if source == "study" else (trained.get("arms") or {}).get(
            (trained.get("models") or {}).get(key, ""))
        if not entry or entry.get("state") != "ready" or not entry.get("model_ref"):
            raise ScratchError(f"{arm}: {'the study' if source == 'study' else 'the seed study'} has no ready {key}")
        if arm not in logged or not logged[arm].get("sha256"):
            raise ScratchError(f"{arm}: the seed study logged no SHA-256 for it ({seeds_out / 'models.json'})")
        ref = str(entry["model_ref"])
        found[arm] = (ref, ref.rsplit(":", 1)[-1], Path(logged[arm]["path"]))
    return found, {arm: logged[arm] for arm in REUSED_FROM}


def check_models(out: Path, files: Mapping[str, Path], *, before: str, hasher: Callable[[Path], str] = sha256_file,
                 record: bool = False) -> dict[str, Any]:
    """The seed study's own check (``seeds.check_models``): a file whose path, size or SHA-256 differs from its log
    stops the study (§8)."""

    return seeds.check_models(out, files, before=before, hasher=hasher, record=record)


def empty_slots(out: Path) -> dict[str, Any]:
    """The slots §4.5 left empty, and why."""

    return dict(read_json(out / "train" / "state.json").get("empty") or {})


def arm_models(out: Path, design: StepDesign, study_out: Path, seeds_out: Path, train_data: Path,
               arms: Sequence[str] | None = None) -> dict[str, tuple[str, str, Path]]:
    """The models of ``arms`` (default: every arm evaluated, but an empty slot): ref, name, GGUF."""

    chosen = [arm for arm in (arms if arms is not None else design.evaluate_order()) if arm not in empty_slots(out)]
    found = {}
    if any(arm in REUSED_FROM for arm in chosen):
        found.update(reused_files(study_out, seeds_out)[0])
    new = [arm for arm in chosen if arm not in REUSED_FROM]
    if new:
        found.update(seeds.new_files(out, train_data, arms=new))
    return {arm: found[arm] for arm in chosen}


# ── The dry run's made-up seed study ─────────────────────────────────────────

#: The seed study's new models as its training numbered them (after the study's 7).
SEED_VERSIONS = {"sft-c": 8, "dagger-b-r1": 9, "dagger-b": 10, "dagger-c-r1": 11, "dagger-c": 12}


def dry_seeds(folder: Path, study_out: Path, study_data: Path) -> Path:
    """A made-up finished seed study for the dry run (its ``out``): its training records (versions 8-12), its three
    new models' stand-in GGUFs, every reused file logged with its SHA-256 as the seed study logs them, and its DAgger
    rounds. Made once; its numbers mean nothing."""

    from tests.e2e.learning.scaling.explore import DRY_PROVIDER

    out = folder / "out"
    if (out / "design.json").is_file():
        return out.resolve()
    train_data = folder / "scratch" / "train" / "data"
    study = read_json(study_out / "train" / "state.json").get("arms") or {}
    arms = {}
    for key, version in SEED_VERSIONS.items():
        arm = key.removesuffix("-r1")
        arms[key] = {"state": "ready", "version": version, "seed": REUSED_SEEDS[arm], "steps": 2,
                     "model_ref": f"model:{DRY_PROVIDER}:row-bot-personal-v{version}", "recipe": "32gb-v1",
                     "dataset": (study.get("sft-1000") or {}).get("dataset") if key == "sft-c" else f"ds_dry_{key}",
                     "kept_pass": {"pass": 3, "of": 3, "losses": [1.2, 1.1, 1.0], "failed": []},
                     "training_seconds": 1.0, "ready_seconds": 1.0}
    write_json(out / "train" / "state.json", {"start": {"ref": f"model:{DRY_PROVIDER}:row-bot-personal-base"},
                                              "arms": arms, "models": {key: key for key in arms}, "done": True})
    files = {arm: study_data / seeds.GGUFS[arm] for arm in seeds.STUDY_ARM}
    for arm in ("sft-c", "dagger-b", "dagger-c"):
        version = SEED_VERSIONS[arm]
        files[arm] = train_data / "learning_models" / "versions" / f"v{version}" / f"row-bot-personal-v{version}-Q8_0.gguf"
        files[arm].parent.mkdir(parents=True, exist_ok=True)
        files[arm].write_bytes(f"GGUF stand-in for the seed study's {arm}".encode())
    seeds.check_models(out, files, before="train", record=True)
    for arm in ("dagger-b", "dagger-c"):
        write_json(out / "train" / arm / "state.json", {"done": True, "teacher_tokens": 0, "cloud_tokens": 0,
                                                        "gpu_seconds": 2.0, "requests": []})
    write_json(out / "local" / "state.json", {"done": True})
    write_json(out / "build.json", {"commit": "dry-seeds", "code_hash": "dry-seeds"})
    write_json(out / "design.json", {"seeds": seeds.DRY_DESIGN.to_dict(), "train_data": str(train_data)})  # last
    return out.resolve()


# ── The training records the report shows ────────────────────────────────────

_TRAINING_FIELDS = (*seeds._TRAINING_FIELDS, "step_check")  # noqa: SLF001 - the seed study's own fields


def training_records(out: Path, study_out: Path, seeds_out: Path, design: StepDesign) -> dict[str, Any]:
    """Per arm: the models it was trained as (the studies' records for the reused six, this study's for the new ones,
    with §4.5's retraining, restarts, step checks and empty slots), DAgger's relabelling, each sft-long training's
    validation loss after each pass, and the training GPU-hours."""

    study = read_json(study_out / "train" / "state.json").get("arms") or {}
    theirs = read_json(seeds_out / "train" / "state.json")
    ours = read_json(out / "train" / "state.json")
    trained, chosen = ours.get("arms") or {}, ours.get("models") or {}
    study_dagger = read_json(study_out / "dagger" / "state.json")
    study_rounds = {number: [item["request"] for item in study_dagger.get("requests") or ()
                             if item.get("round") == number] for number in (1, 2)}

    def summary(models: Mapping[str, Mapping[str, Any]], rollouts: float = 0.0) -> dict[str, Any]:
        seconds = sum(float(item.get("training_seconds") or 0) + float(item.get("ready_seconds") or 0)
                      for item in models.values()) + rollouts
        return {"models": {key: {field: item.get(field) for field in _TRAINING_FIELDS} for key, item in models.items()},
                "gpu_hours": round(seconds / 3600, 3)}

    found: dict[str, Any] = {}
    for arm in design.arms():
        if arm in REUSED_FROM:
            source, key = REUSED_FROM[arm]
            arms = study if source == "study" else theirs.get("arms") or {}
            if source == "seeds":
                key = (theirs.get("models") or {}).get(key, key)
            models = {key: arms.get(key) or {}}
            entry: dict[str, Any] = {"from": "the study" if source == "study" else "the seed study",
                                     "evaluated_as": key}
            if method_of(arm) == "dagger":
                round_1 = "dagger-r1" if source == "study" else (theirs.get("models") or {}).get(f"{arm}-r1",
                                                                                                  f"{arm}-r1")
                models = {round_1: arms.get(round_1) or {}, **models}
                relabelled = seeds._relabelling(study_dagger if source == "study" else  # noqa: SLF001
                                                read_json(seeds_out / "train" / arm / "state.json"))
                entry.update({**summary(models, relabelled["rollout_gpu_seconds"]), "relabelling": relabelled})
            else:
                entry.update(summary(models))
            found[arm] = entry
            continue
        mine = (arm, f"{arm}-r1")
        keys = [key for key in trained if key.split("@")[0].split("+")[0] in mine]
        models = {key: trained[key] for key in sorted(keys, key=lambda key: (not key.startswith(f"{arm}-r1"), key))}
        entry = {"from": "this study", "evaluated_as": chosen.get(arm),
                 "empty": (ours.get("empty") or {}).get(arm),
                 "retrained": {key: value for key, value in (ours.get("retrained") or {}).items() if key in mine},
                 "restarted": {key: value for key, value in (ours.get("restarted") or {}).items()
                               if key.split("@")[0] in mine}}
        if method_of(arm) == "dagger":
            relabelled = seeds._relabelling(read_json(out / "train" / arm / "state.json"), study_rounds)  # noqa: SLF001
            entry.update({**summary(models, relabelled["rollout_gpu_seconds"]), "relabelling": relabelled})
        else:
            entry.update(summary(models))
        if method_of(arm) == "sft-long":
            entry["passes"] = {key: {"losses": (item.get("kept_pass") or {}).get("losses"),
                                     "kept": (item.get("kept_pass") or {}).get("pass"),
                                     "failed": (item.get("kept_pass") or {}).get("failed")}
                               for key, item in models.items()}
        found[arm] = entry
    return found


# ── The stages ───────────────────────────────────────────────────────────────


class Stepmatch:
    """The study's stages (see the module's docstring)."""

    def __init__(self, args: argparse.Namespace, *, runner: Runner = _run_child,
                 say: Callable[[str], None] = lambda text: print(text, flush=True),
                 build: Callable[[], dict[str, str]] | None = None,
                 hasher: Callable[[Path], str] = sha256_file) -> None:
        self.args = args
        choices = list(getattr(args, "decide", None) or ())
        if choices and not (args.dry_run or getattr(args, "plan", False)):
            raise ScratchError("--decide changes a decision for --plan and --dry-run only: a real stage runs the "
                               "pinned design (a changed decision is a new version of the text)")
        self.design = decide(DRY_DESIGN if args.dry_run else DESIGN, choices)
        self.profile = Path(args.eval_profile) if getattr(args, "eval_profile", "") else None
        self.out = check_scratch(Path(args.out), self.profile)
        self.scratch = check_scratch(Path(args.scratch), self.profile)
        # Anything of Row-Bot this process imports (the generator's tasks, the analysis) binds a scratch folder.
        os.environ["ROW_BOT_DATA_DIR"] = str(check_scratch(self.scratch / "orchestrator", self.profile))
        self.runner = runner
        self.say = say
        self.build = build or (lambda: {"commit": commit(), "code_hash": code_hash()})
        self.hasher = hasher
        self.study_out: Path | None = None
        self.study_data: Path | None = None
        self.seeds_out: Path | None = None

    def data(self, child: str) -> Path:
        return self.scratch / child / "data"

    def folders(self) -> list[Path]:
        return [self.out, *(self.data(child) for child in CHILDREN), self.scratch / "orchestrator"]

    def find_studies(self) -> None:
        """The finished study and seed study it reads (made-up ones for the dry run); none of their folders is ever
        written."""

        if self.study_out is not None:
            return
        if self.args.dry_run:
            self.study_out, self.study_data = seeds.dry_study(self.scratch / "dry-study")
            self.seeds_out = dry_seeds(self.scratch / "dry-seeds", self.study_out, self.study_data)
        else:
            missing = [flag for flag, value in (("--study-out", self.args.study_out),
                                                ("--study-data", self.args.study_data),
                                                ("--seeds-out", self.args.seeds_out),
                                                ("--eval-profile", self.args.eval_profile),
                                                ("--gpu-booking", self.args.gpu_booking)) if not value]
            if missing:
                raise ScratchError(f"a real run names {', '.join(missing)}: the study's out folder and evaluation "
                                   "profile and the seed study's out folder (read only), the ChatGPT lane's eval "
                                   "profile and the GPU booking file")
            self.study_out, self.study_data = Path(self.args.study_out).resolve(), Path(self.args.study_data).resolve()
            self.seeds_out = Path(self.args.seeds_out).resolve()
        seeds_data = Path(read_json(self.seeds_out / "design.json").get("train_data") or self.seeds_out)
        roots = [Path(os.path.commonpath([str(self.study_out), str(self.study_data)])),
                 Path(os.path.commonpath([str(self.seeds_out), str(seeds_data.resolve())]))]
        for folder in self.folders():
            check_scratch(folder, self.profile)
            for root in roots:
                if _inside(folder, root):
                    raise ScratchError(f"{folder} is inside an earlier study's own folders ({root}): they are read, "
                                       "never written")
        if not read_json(self.study_out / "design.json"):
            raise ScratchError(f"{self.study_out} holds no design.json: name the study's out folder")
        if not read_json(self.seeds_out / "train" / "state.json").get("done"):
            raise ScratchError(f"{self.seeds_out} holds no finished seed-study training: name its out folder")

    # ── The pin ─────────────────────────────────────────────────────────

    def pin(self) -> dict[str, Any]:
        """Record the build, the design, the studies it reads, the block and the reused files' logged hashes before
        the first run; refuse another build, design or study afterwards (§8)."""

        self.find_studies()
        study_design = read_json(self.study_out / "design.json")
        seeds_saved = read_json(self.seeds_out / "design.json")
        seeds_design = seeds_saved.get("seeds") or {}
        seeds_build = read_json(self.seeds_out / "build.json")
        study_build = read_json(self.study_out / "build.json")
        if (int(study_design.get("seed", -1)) != self.design.seed or not set(self.design.people) <= set(
                study_design.get("people") or ()) or int(study_design.get("subset_seed", -1)) != 20261106):
            raise ScratchError("the study's design isn't the one this study continues (its seed, people or subset "
                               f"seed): {self.study_out / 'design.json'}")
        if int(seeds_design.get("seed", -1)) != self.design.seed or not set(self.design.people) <= set(
                seeds_design.get("people") or ()):
            raise ScratchError(f"the seed study's design isn't the one this study continues: {self.seeds_out}")
        current = json.loads(json.dumps({
            **self.build(), "design": self.design.to_dict(), "prereg_sha256": PREREG_SHA256,
            "study": {"out": str(self.study_out), "data": str(self.study_data), "commit": study_build.get("commit"),
                      "code_hash": study_build.get("code_hash"), "design": study_design},
            "seeds": {"out": str(self.seeds_out), "commit": seeds_build.get("commit"),
                      "code_hash": seeds_build.get("code_hash"), "design": seeds_design}}))
        path = self.out / "build.json"
        saved = read_json(path)
        if saved:
            changed = [key for key in ("commit", "code_hash", "design", "prereg_sha256", "study", "seeds")
                       if saved.get(key) != current[key]]
            if changed:
                raise ScratchError(f"this study is pinned to build {str(saved.get('commit', ''))[:12]} (code "
                                   f"{str(saved.get('code_hash', ''))[:12]}); this one differs in {', '.join(changed)}: "
                                   "another build runs only under an amendment")
            return saved
        days = unchanged_days(self.design)
        if not days["unchanged"]:
            raise ScratchError(f"generating to day {self.design.block_days[1]} changed requests of earlier days: "
                               f"{days['generations']}")
        fresh = fresh_block(self.design)
        if self.design.block == "seeds":
            theirs = read_json(self.seeds_out / "fresh.json").get("requests") or {}
            if theirs != fresh:
                raise ScratchError("D2 seeds: the block isn't the seed study's own (its fresh.json)")
        write_json(self.out / "fresh.json", {"days": list(self.design.block_days), "earlier_days": days,
                                              "requests": fresh})
        write_json(self.out / "design.json", {
            "stepmatch": self.design.to_dict(), "study_design": study_design, "study_out": str(self.study_out),
            "study_data": str(self.study_data), "seeds_out": str(self.seeds_out),
            "seeds_train_data": str(seeds_saved.get("train_data") or ""), "train_data": str(self.data("train"))})
        # The reused files as the seed study logged them: every later check compares the file with that log.
        _files, logged = reused_files(self.study_out, self.seeds_out)
        models = read_json(self.out / "models.json")
        for arm, entry in logged.items():
            models.setdefault("models", {}).setdefault(arm, {
                "path": entry["path"], "bytes": entry["bytes"], "sha256": entry["sha256"],
                "logged_at": entry.get("logged_at"), "logged_before": "the seed study's own log (its models.json)"})
        write_json(self.out / "models.json", models)
        write_json(path, {**current, "pinned_at": time.strftime("%Y-%m-%d %H:%M:%S")})  # last: it marks the pin
        return current

    # ── The model files ─────────────────────────────────────────────────

    def models(self, arms: Sequence[str]) -> dict[str, tuple[str, str, Path]]:
        return arm_models(self.out, self.design, self.study_out, self.seeds_out, self.data("train"), arms)

    def check_models(self, before: str, arms: Sequence[str], *, record: bool = False) -> dict[str, Any]:
        found = self.models(arms)
        if not found:
            return {}
        self.say(f"checking the model files' SHA-256 ({', '.join(found)}) before {before}")
        return check_models(self.out, {arm: item[2] for arm, item in found.items()}, before=before,
                            hasher=self.hasher, record=record)

    # ── Children ────────────────────────────────────────────────────────

    def spent(self, *, besides: str = "") -> int:
        """ChatGPT-lane tokens the study has spent (each child's own count), but ``besides``'s."""

        found = 0
        if besides != "train":
            found += sum(int(read_json(self.out / "train" / arm / "state.json").get("cloud_tokens") or 0)
                         for arm in self.design.new_arms() if method_of(arm) == "dagger")
        if besides != "local":
            found += int(read_json(self.out / "local" / "state.json").get("cloud_tokens") or 0)
        return found

    def child(self, task: str) -> None:
        data = self.data(task)
        data.mkdir(parents=True, exist_ok=True)
        command = [sys.executable, "-m", "tests.e2e.learning.scaling.stepmatch_worker", task, "--out", str(self.out),
                   "--data", str(data), "--lane", self.args.lane, "--cap-tokens", str(self.args.cap_tokens),
                   "--spent-before", str(self.spent(besides=task))]
        if task == "train" and self.args.eval_profile and not self.args.dry_run:
            command += ["--eval-profile", str(self.args.eval_profile)]
        if self.args.gpu_booking:
            command += ["--gpu-booking", str(self.args.gpu_booking)]
        self.say(f"── {task} (ChatGPT-lane tokens so far {self.spent():,})")
        log = self.out / "logs" / f"{task}.log"
        code = self.runner(command, child_env(data), log)
        if code == EXIT_TOKEN_CAP:
            raise Halt(f"{task}: the token cap ({int(self.args.cap_tokens):,}) was reached; it stopped cleanly. A cap "
                       "stop is reported, and nothing reruns without an amendment (§8)", EXIT_TOKEN_CAP)
        if code == EXIT_PROVIDER_LIMIT:
            raise Halt(f"{task}: the ChatGPT lane answered with a usage or rate limit; it stopped at once. Run the "
                       "stage again later to continue", EXIT_PROVIDER_LIMIT)
        if code != 0:
            raise Stopped(f"{task} stopped (exit {code}): see {log}; run the stage again to continue")

    def done(self, child: str) -> bool:
        return bool(read_json(self.out / child / "state.json").get("done"))

    def served(self) -> list[str]:
        """The arms this study serves: those evaluated, but an empty slot."""

        empty = empty_slots(self.out)
        return [arm for arm in self.design.evaluate_order() if arm not in empty]

    def stage_train(self) -> None:
        reused = [arm for arm in self.design.evaluate_order() if arm in REUSED_FROM]
        self.check_models("train", reused)  # against the seed study's log, before anything runs
        if not self.done("train"):
            self.child("train")
        self.check_models("evaluate", [arm for arm in self.served() if arm not in REUSED_FROM], record=True)

    def stage_evaluate(self) -> None:
        if not self.done("train"):
            raise Stopped("evaluate: the new models are trained first (§4.6)")
        self.check_models("evaluate", self.served())
        if not self.done("local"):
            self.child("local")

    def stage_analyse(self) -> dict[str, Any]:
        from tests.e2e.learning.scaling import stepmatch_analysis

        if not all(self.done(child) for child in CHILDREN):
            raise Stopped("analyse: the results are computed only when every arm has finished (§8)")
        self.check_models("analyse", self.served())
        runs = read_lines(self.out / "local" / "runs.jsonl")
        if self.design.block == "seeds":  # D2: the reused arms' runs are the seed study's own
            runs += [item for item in read_lines(self.seeds_out / "local" / "runs.jsonl") if item["arm"] in REUSED_FROM]
        report = stepmatch_analysis.build_report(
            runs, design=self.design, fresh=read_json(self.out / "fresh.json")["requests"],
            local=read_json(self.out / "local" / "state.json"), empty=empty_slots(self.out),
            training=training_records(self.out, self.study_out, self.seeds_out, self.design))
        report.update({"prereg": {"file": PREREG, "version": PREREG_VERSION, "sha256": PREREG_SHA256 or None,
                                  "amendments": list(AMENDMENTS)},
                       "build": read_json(self.out / "build.json"), "models": read_json(self.out / "models.json"),
                       "teacher": read_json(self.out / "teacher.json")})
        write_json(self.out / "analyse" / "report.json", report)
        (self.out / "analyse" / "report.md").write_text(stepmatch_analysis.markdown(report), encoding="utf-8",
                                                         newline="\n")
        self.say(f"Report: {self.out / 'analyse' / 'report.md'}")
        for name, entry in report["confirmatory"].items():
            self.say(f"{name}: {entry['decision']}")
        return report

    def run(self, stages: Sequence[str]) -> int:
        unknown = [stage for stage in stages if stage not in STAGES]
        if unknown or not stages:
            raise ScratchError(f"name the stages to run, from: {', '.join(STAGES)}")
        if not self.args.dry_run and PREREG_VERSION < 1:
            raise ScratchError(f"{PREREG} is a draft (version {PREREG_VERSION}): a real stage runs only once it is "
                               "fixed as version 1 and its SHA-256 is pinned in stepmatch.py")
        build = self.pin()
        self.say(f"build {str(build.get('commit', ''))[:12]}, code {str(build.get('code_hash', ''))[:12]}")
        try:
            for stage in STAGES:
                if stage in stages:
                    self.say(f"stage {stage}")
                    getattr(self, f"stage_{stage}")()
        except Halt as stopped:
            self.say(f"stopped: {stopped}")
            return stopped.code
        except Stopped as stopped:
            self.say(f"stopped: {stopped}")
            return 3
        return 0


def parse(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Row-Bot Learning's step-matched study (PREREG-STEPMATCH.md)")
    parser.add_argument("stages", nargs="*", help=f"the stages to run: {', '.join(STAGES)}")
    parser.add_argument("--out", required=True, help="where the study's state, runs and report go")
    parser.add_argument("--scratch", required=True, help="where its scratch profiles go")
    parser.add_argument("--study-out", default="", help="the finished study's out folder (read only)")
    parser.add_argument("--study-data", default="", help="the study's evaluation profile: its engine, server and "
                                                         "weights are linked (read only)")
    parser.add_argument("--seeds-out", default="", help="the finished seed study's out folder: its training records "
                                                        "and its log of the six reused files (read only)")
    parser.add_argument("--eval-profile", default=os.environ.get("ROW_BOT_LIVE_EVAL_CODEX_PROFILE", ""),
                        help="the ChatGPT lane's eval profile (its sign-in is read into DAgger's teacher's memory)")
    parser.add_argument("--gpu-booking", default="", help="the shared GPU booking file")
    parser.add_argument("--lane", default=LANE)
    parser.add_argument("--cap-tokens", type=int, default=150_000_000,
                        help="the ChatGPT-lane tokens the whole study may spend (§8: 150M)")
    parser.add_argument("--plan", action="store_true", help="print the plan and run nothing")
    parser.add_argument("--report", action="store_true", help="run the analyse stage alone: each hypothesis's "
                                                              "decision in analyse/report.json and report.md")
    parser.add_argument("--dry-run", action="store_true", help="made-up studies, the scripted model and the fake "
                                                               "trainer (no GPU)")
    parser.add_argument("--decide", action="append", default=[], metavar="D1=A",
                        help="make an open decision of §12 another way (--plan and --dry-run only)")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a log file on Windows is cp1252 otherwise
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    args = parse(argv)
    try:
        study = Stepmatch(args)
        if args.plan:
            print(json.dumps(plan(study.design), indent=1, ensure_ascii=False))
            return 0
        if args.report:
            return study.run(["analyse"])
        return study.run(args.stages or (list(STAGES) if args.dry_run else []))
    except ScratchError as error:
        print(f"scaling stepmatch: {error}", file=sys.stderr)
        return 2


__all__ = ["DECISIONS", "DESIGN", "DRY_DESIGN", "METHODS", "PREREG", "REUSED_FROM", "STAGES", "Presplit", "StepDesign",
           "StepMismatch", "Stepmatch", "arm_models", "check_planned", "decide", "decisions", "dry_seeds",
           "fresh_block", "kept_steps", "main", "method_of", "one_target_examples", "one_target_rows",
           "one_target_split", "parse", "plan", "reused_files", "step_check", "task_mix", "training_records",
           "unchanged_days"]


if __name__ == "__main__":
    sys.exit(main())
