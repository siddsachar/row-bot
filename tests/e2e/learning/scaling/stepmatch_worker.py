"""The step-matched study's child processes (``stepmatch.py``), one at a time, each in its own scratch profile
``<scratch>/<child>/data`` (Row-Bot binds its data folder when it is imported, so ``stepmatch.py`` starts this module
with ``ROW_BOT_DATA_DIR`` set to that profile):

- ``train``: the seed study's training child (``seeds_worker.SeedTraining``: the engine and server linked from the
  study's profile, the starting model served as the study served it, DAgger's two rounds with the study's own
  requests first) for this study's new arms in §4.6's order (:class:`StepTraining`), its versions numbered after the
  seed study's. ``sft-one`` trains on one row per target (``stepmatch.one_target_split``: ``sft-1000``'s own split
  first, so the trainer compiles the rows as they are, :class:`StepTrainer`), ``sft-long`` on the usual rows with the
  recipe's passes set to 14 (``worker.recipe_for(..., epochs=14)``). Before a training its planned steps are checked
  against the draft's (``stepmatch.check_planned``); after it, a ready sft model must be step-matched
  (``stepmatch.step_check``). §4.5's rules: one that isn't ready or step-matched is retrained once with 20261218, a
  crash is started again once with the same seed, and a second failure of a slot leaves it empty (recorded in
  ``train/state.json``'s ``empty``; the study goes on).
- ``local``: the seed study's evaluation child (``seeds_worker.SeedsRuns``) for this study's arms in §4.6's order, an
  empty slot skipped, each served alone at 65,536 tokens after its file's hash is checked.

Its kits are the seed study's, booking the card as this study; the dry run's are on ports 8160-8169, and its fake
trainer measures a validation loss for every pass (sft-long trains 14).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from tests.e2e.learning.scaling import replicate_worker, seeds_worker, worker
from tests.e2e.learning.scaling.design import Design
from tests.e2e.learning.scaling.runner import ProviderLimit
from tests.e2e.learning.scaling.stepmatch import (
    LABEL,
    LANE,
    Presplit,
    StepDesign,
    arm_models,
    check_planned,
    empty_slots,
    method_of,
    one_target_split,
    step_check,
)
from tests.e2e.learning.seeded.scratch import GpuGate, ScratchError, check_scratch

logger = logging.getLogger("row_bot.scaling")

EXIT_TOKEN_CAP = worker.EXIT_TOKEN_CAP
EXIT_PROVIDER_LIMIT = worker.EXIT_PROVIDER_LIMIT
EXIT_REFUSED = 2
#: The dry run's loopback ports.
PORTS = range(8160, 8170)


class SlotEmpty(Exception):
    """§4.5: a slot's second failure (not ready, not step-matched, or a second crash): it is left empty."""

    def __init__(self, key: str, why: str) -> None:
        super().__init__(f"{key}: {why}")
        self.key = key
        self.why = why


class Crashed(Exception):
    """A training run that crashed again after its one restart."""


# ── Training ─────────────────────────────────────────────────────────────────


class StepTrainer(seeds_worker.SeedTrainer):
    """The seed study's trainer; examples already split (:class:`stepmatch.Presplit`) are compiled as they are."""

    def compiled(self, examples: Sequence[Any], recipe: Any) -> Any:
        if isinstance(examples, Presplit):
            return worker.compile_rows(examples.train, examples.validation, recipe)
        return super().compiled(examples, recipe)


class StepTraining(seeds_worker.SeedTraining):
    """The new arms in §4.6's order (see the module's docstring). Its state is ``<out>/train/state.json`` (every model
    trained, which one each arm is, the retrained, restarted and empty slots, the datasets) and, per DAgger arm,
    ``<out>/train/<arm>/``."""

    label = LABEL

    def __init__(self, args: argparse.Namespace, kit: Any) -> None:  # the seed study's fields, this study's design
        self.args = args
        self.kit = kit
        self.data, self.out = Path(args.data), Path(args.out)
        saved = json.loads((self.out / "design.json").read_text(encoding="utf-8"))
        self.design = StepDesign.from_dict(saved["stepmatch"])
        self.study = Design.from_dict(saved["study_design"])
        self.study_out, self.study_data = Path(saved["study_out"]), Path(saved["study_data"])
        self.seeds_out = Path(saved["seeds_out"])
        self.folder = self.out / "train"
        self.state = worker.JsonState(self.folder / "state.json")
        self.trainer: Any = None
        self.runner: Any = None
        self.teacher_ref = ""
        self._one_target: Presplit | None = None

    def new_dagger(self) -> list[str]:
        return [arm for arm in self.design.new_arms() if method_of(arm) == "dagger"]

    def first_version(self) -> int:
        """After every version of the study's and the seed study's, so no served name is theirs."""

        theirs = worker.JsonState(self.seeds_out / "train" / "state.json").data.get("arms") or {}
        return max([int(entry.get("version") or 0) for entry in (*self.study_arms().values(), *theirs.values())]
                   or [0]) + 1

    def recipe(self, arm: str, seed: int) -> Any:
        """The study's recipe with ``seed``; sft-long's with its passes too (§4.2)."""

        epochs = self.design.sft_long_passes if method_of(arm) == "sft-long" else None
        return worker.recipe_for(self.study, seed=seed, epochs=epochs)

    # ── Running ─────────────────────────────────────────────────────────

    def run(self) -> int:
        worker.prepare_profile(self.data, SimpleNamespace(runtimes_from=""))
        self.kit.prepare(self.study_data)
        self.kit.boot(self.data)
        gpu = self.kit.gpu(LABEL)
        self.trainer = StepTrainer(self.data, self.study, self.kit, self.state, gpu, first_version=self.first_version())
        train = {"dagger": self.dagger, "sft-one": self.sft_one, "sft-long": self.sft_long}
        try:
            self.trainer.start_model()
            for arm in self.design.train_order():  # §4.6's order
                if arm in empty_slots(self.out):
                    continue
                try:
                    train[method_of(arm)](arm)
                except SlotEmpty as empty:
                    self.state.data.setdefault("empty", {})[arm] = {"model": empty.key, "why": empty.why,
                                                                    "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                    self.state.save()
                    logger.warning("%s: %s; §4.5 leaves the slot empty and the study goes on", arm, empty)
        finally:
            if self.runner is not None:
                self.runner.finish()
                self.runner.after = None
            gpu.release()
            self.kit.finish()
        self.state.data["done"] = True
        self.state.save()
        return 0

    def model(self, arm: str, key: str, examples: Sequence[Any]) -> dict[str, Any]:
        """``key`` (the arm, or its round-1 student) trained with the arm's seed (:meth:`trained`). §4.5: one that
        isn't ready, or an sft model that isn't step-matched, is reported and retrained once with the retraining seed;
        a second failure, or a second crash, leaves the slot empty (:class:`SlotEmpty`)."""

        retrain = self.design.retrain_seed
        attempts = {key: self.design.seed_of(arm), f"{key}@{retrain}": retrain}
        chosen = self.state.data.setdefault("models", {})
        why = ""
        for attempt, (name, seed) in enumerate(attempts.items()):
            try:
                run, entry = self.trained(name, seed, examples, recipe=self.recipe(arm, seed))
            except Crashed as crash:
                raise SlotEmpty(key, str(crash)) from crash
            why = self.problem(arm, key, entry)
            if not why:
                chosen[key] = run
                self.state.save()
                return entry
            if attempt == 0 and key not in (self.state.data.get("retrained") or {}):
                self.state.data.setdefault("retrained", {})[key] = {
                    "why": why, "seed": retrain, "as": f"{key}@{retrain}", "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                self.state.save()
                logger.warning("%s: %s; §4.5 retrains it once with seed %s", key, why, retrain)
        raise SlotEmpty(key, f"retrained once with seed {retrain}, it still failed ({why})")

    def problem(self, arm: str, key: str, entry: dict[str, Any]) -> str:
        """Why a trained model doesn't count (empty: it does): not ready, or, for an sft-one or sft-long arm's model,
        not step-matched (its check is kept in its entry)."""

        if entry.get("state") != "ready":
            return str(entry.get("why") or entry.get("failure") or "it couldn't start")
        if key != arm or method_of(arm) not in ("sft-one", "sft-long"):
            return ""
        checked = step_check(entry, method_of(arm), self.design)
        entry["step_check"] = checked  # the trainer's own entry in the state
        self.state.save()
        return "" if checked["matched"] else str(checked["why"])

    def trained(self, name: str, seed: int, examples: Sequence[Any], *, recipe: Any = None,
                ) -> tuple[str, dict[str, Any]]:
        """``name`` trained with ``seed``: the run's name and its entry. §4.5: a run that crashed before it made a model
        is started again once with the same seed (``<name>+restart``; not a retrain, logged); a second crash raises
        :class:`Crashed`."""

        recipe = recipe if recipe is not None else worker.recipe_for(self.study, seed=seed)
        restart = f"{name}+restart"
        entry: dict[str, Any] = {}
        for run in (name, restart):
            entry = self.trainer.train(run, examples, recipe, version=self.trainer.next_version())
            if entry.get("state") != "failed":
                return run, entry
            if run == name and name not in (self.state.data.get("restarted") or {}):
                self.state.data.setdefault("restarted", {})[name] = {
                    "why": entry.get("why"), "seed": seed, "as": restart, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                self.state.save()
                logger.warning("%s's training run crashed (%s); §4.5 starts it again once with seed %s", name,
                               entry.get("why"), seed)
        raise Crashed(f"its training run crashed again after §4.5's one restart with seed {seed} ({entry.get('why')})")

    # ── The two controls ────────────────────────────────────────────────

    def source_rows(self) -> list[dict[str, Any]]:
        """sft-one's source rows (D4): the 1,000-target subset's (``subset``) or the teacher pool's rows of the
        requests the study's DAgger ran (``dagger-requests``)."""

        if self.design.sft_one_targets == "subset":
            return self.sft_rows()
        ran = {item["request"] for item in worker.JsonState(self.study_out / "dagger" / "state.json").data.get(
            "requests") or ()}
        return [row for path in sorted((self.study_out / "pool").glob("*/rows.jsonl"))
                for row in worker.read_lines(path) if row["request"] in ran]

    def sft_compiled(self, arm: str, examples: Sequence[Any], recipe: Any, *, sft_1000: bool) -> Any:
        """The rows as the product compiles them; ``sft_1000``: they are sft-1000's own, so the dataset must be the one
        ``sft-1000`` trained on (the same id, as ``sft-c``'s)."""

        compiled = self.trainer.compiled(examples, recipe)
        if sft_1000:
            wanted = (self.study_arms().get("sft-1000") or {}).get("dataset")
            if compiled.id != wanted:
                raise ScratchError(f"{arm}'s source dataset is {compiled.id}, not the study's sft-1000 {wanted}: not "
                                   "the same subset")
        return compiled

    def one_target(self) -> Presplit:
        """sft-one's rows, built once: the product's split of the source rows, then one row per target on each side;
        with the engine's measure each row is measured (within the training length, training some tokens). D4 ``subset``:
        refused unless 878 and 122 rows. The source and the new dataset's ids are logged."""

        if self._one_target is not None:
            return self._one_target
        recipe = worker.recipe_for(self.study)
        source = self.sft_compiled("sft-one", worker.examples_of(self.source_rows()), recipe,
                                   sft_1000=self.design.sft_one_targets == "subset")
        rows = one_target_split(source)
        measure = self.kit.measure(self.data)
        if measure is not None:  # the engine's own count: (tokens, target tokens) a row
            measured = measure([item.row for item in rows], recipe.max_seq_length)
            over = [item.id for item, (length, target_tokens) in zip(rows, measured)
                    if length > recipe.max_seq_length or target_tokens <= 0]
            if over:
                raise ScratchError(f"sft-one: {len(over)} one-target rows are over {recipe.max_seq_length:,} tokens or "
                                   f"train no token ({', '.join(over[:5])})")
            lengths = iter(measured)
            rows = Presplit(*[[dataclasses.replace(item, tokens=int(next(lengths)[0])) for item in side]
                              for side in (rows.train, rows.validation)])
        counts = (len(rows.train), len(rows.validation))
        if self.design.sft_one_targets == "subset" and counts != tuple(self.design.sft_one_split):
            raise ScratchError(f"sft-one: one row per target gives {counts[0]} training and {counts[1]} validation "
                               f"rows, not the {self.design.sft_one_split[0]} and {self.design.sft_one_split[1]} of "
                               "§4.1")
        compiled = worker.compile_rows(rows.train, rows.validation, recipe)
        self.state.data.setdefault("datasets", {})["sft-one"] = {
            "source": source.id, "dataset": compiled.id, "train": counts[0], "validation": counts[1],
            "source_rows": [len(source.train), len(source.validation)], "measured": measure is not None}
        self.state.save()
        self._one_target = rows
        return rows

    def sft_one(self, arm: str) -> dict[str, Any]:
        """§4.1: one row per target, the recipe unchanged but the arm's seed; its planned steps checked first."""

        rows = self.one_target()
        check_planned("sft-one", self.recipe(arm, self.design.seed_of(arm)).steps_for(len(rows.train)), self.design)
        return self.model(arm, arm, rows)

    def sft_long(self, arm: str) -> dict[str, Any]:
        """§4.2: sft-1000's own rows with the recipe's passes set to 14 and the arm's seed; its planned steps checked
        first."""

        examples = worker.examples_of(self.sft_rows())
        recipe = self.recipe(arm, self.design.seed_of(arm))
        compiled = self.sft_compiled(arm, examples, recipe, sft_1000=True)
        check_planned("sft-long", recipe.steps_for(compiled.examples), self.design)
        self.state.data.setdefault("datasets", {})["sft-long"] = compiled.id
        self.state.save()
        return self.model(arm, arm, examples)


# ── Evaluation ───────────────────────────────────────────────────────────────


class StepRuns(seeds_worker.SeedsRuns):
    """This study's arms in §4.6's order, an empty slot skipped: every block request ``runs`` times per arm, as the
    seed study runs an arm (``SeedsRuns``). Its state and runs are under ``<out>/local``."""

    def __init__(self, args: argparse.Namespace, kit: Any, hasher: Callable[[Path], str] = replicate_worker.sha256_file,
                 ) -> None:
        self.args = args
        self.kit = kit
        self.task = "local"
        self.hasher = hasher
        self.data, self.out = Path(args.data), Path(args.out)
        saved = json.loads((self.out / "design.json").read_text(encoding="utf-8"))
        self.design = StepDesign.from_dict(saved["stepmatch"])
        self.study_out, self.study_data = Path(saved["study_out"]), Path(saved["study_data"])
        self.seeds_out = Path(saved["seeds_out"])
        self.train_data = Path(saved["train_data"])
        self.folder = self.out / "local"
        self.state = worker.JsonState(self.folder / "state.json")
        self.runner: Any = None
        self.names: dict[str, str] = {}

    def start(self, arms: Mapping[str, Any], gpu: GpuGate) -> tuple[dict[str, Any], list[str]]:
        found = super().start(arms, gpu)
        self.runner.label = LABEL
        return found

    def local(self) -> int:
        if not worker.JsonState(self.out / "train" / "state.json").data.get("done"):
            raise ScratchError("the arms are evaluated after the new models are trained (§4.6): training hasn't "
                               "finished")
        models = arm_models(self.out, self.design, self.study_out, self.seeds_out, self.train_data)
        worker.prepare_profile(self.data, SimpleNamespace(runtimes_from=""))
        self.kit.prepare(self.study_data)
        self.kit.boot(self.data)
        gpu = self.kit.gpu()
        requests, ids = self.start({}, gpu)
        skipped = {arm: why for arm, why in empty_slots(self.out).items() if arm in self.design.evaluate_order()}
        self.state.data["empty"] = skipped
        try:
            for arm in self.design.evaluate_order():
                if arm in skipped or not self.remaining(arm, ids):
                    continue
                self.arm(arm, models[arm], gpu)
                self.held_out(arm, requests, ids)
        finally:
            self.runner.finish()
            self.gpu()
            self.kit.finish()
        self.state.data["done"] = True
        self.state.save()
        return 0


# ── Kits ─────────────────────────────────────────────────────────────────────


class TrainKit(seeds_worker.TrainKit):
    """The seed study's training kit, booking the card as this study."""

    def gpu(self, label: str = LABEL) -> GpuGate:
        return super().gpu(label)


class EvalKit(seeds_worker.EvalKit):
    """The seed study's local kit, booking the card as this study."""

    def gpu(self) -> GpuGate:
        return seeds_worker._gate(self.args, LABEL)  # noqa: SLF001 - the seed study's own gate


class DryModel(seeds_worker.DryModel):
    ports = PORTS


class DryTrainKit(seeds_worker.DryTrainKit):
    """The seed study's dry training kit on this study's ports; its fake trainer measures a validation loss for every
    pass (sft-long trains 14)."""

    def boot(self, data: Path) -> None:
        if self.model is not None:
            return
        from row_bot.providers import custom
        from tests.e2e.learning.scaling import dry_run

        self.model = DryModel().__enter__()
        for endpoint in custom.list_custom_endpoints():  # a resumed child: its endpoints on this process's port
            if str(endpoint.get("id") or "").startswith(dry_run.PREFIX):
                self._endpoint(str(endpoint["id"])[len(dry_run.PREFIX):])

    def engine(self, data: Path) -> Any:
        from tests.fixtures.learning import FakeEngine

        return FakeEngine(pace="free", delay=0, validation_losses=[round(1.2 - 0.01 * number, 3)
                                                                    for number in range(100)])


class DryEvalKit(seeds_worker.DryEvalKit):
    """The seed study's dry local kit on this study's ports."""

    def boot(self, data: Path) -> None:
        if self.model is None:
            self.model = DryModel().__enter__()


def kit_for(args: argparse.Namespace, design: StepDesign) -> Any:
    if args.task == "train":
        return DryTrainKit(args) if design.dry_run else TrainKit(args)
    return DryEvalKit(args) if design.dry_run else EvalKit(args)


def parse(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="One child of the step-matched study (started by stepmatch.py)")
    parser.add_argument("task", choices=("train", "local"))
    parser.add_argument("--out", required=True)
    parser.add_argument("--data", required=True)
    parser.add_argument("--eval-profile", default="")
    parser.add_argument("--gpu-booking", default="")
    parser.add_argument("--lane", default=LANE)
    parser.add_argument("--cap-tokens", type=int, required=True)
    parser.add_argument("--spent-before", type=int, default=0)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    args = parse(argv)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    profile = Path(args.eval_profile) if args.eval_profile else None
    check_scratch(Path(args.data), profile)
    check_scratch(Path(args.out), profile)
    design = StepDesign.from_dict(json.loads((Path(args.out) / "design.json").read_text(encoding="utf-8"))["stepmatch"])
    if args.task == "local" and args.eval_profile:
        logger.error("stepmatch local refused: the evaluation never touches the eval profile")
        return EXIT_REFUSED
    kit = kit_for(args, design)
    try:
        return StepTraining(args, kit).run() if args.task == "train" else StepRuns(args, kit).local()
    except SystemExit as stop:
        if stop.code in (EXIT_TOKEN_CAP, EXIT_PROVIDER_LIMIT):
            return int(stop.code)
        raise
    except ProviderLimit:
        logger.warning("the ChatGPT lane answered with a usage or rate limit: stopping at once")
        return EXIT_PROVIDER_LIMIT
    except ScratchError as error:
        logger.error("stepmatch %s refused: %s", args.task, error)
        return EXIT_REFUSED


__all__ = ["Crashed", "DryEvalKit", "DryModel", "DryTrainKit", "EvalKit", "SlotEmpty", "StepRuns", "StepTrainer",
           "StepTraining", "TrainKit", "kit_for", "main"]


if __name__ == "__main__":
    sys.exit(main())
