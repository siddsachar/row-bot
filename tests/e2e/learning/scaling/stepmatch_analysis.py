"""The step-matched study's analysis (``PREREG-STEPMATCH.md`` §5-§7), computed only when every arm has finished.

**Unit** (§7.1): a training, one trained model. Its observation is ``r(m)``, the mean over the block's tasks counted
in every analysed arm of ``s(i, m) = passed / counted runs`` (passed, failed and out of budget count; an outage after
its one rerun and a run no check could decide don't; SA2 recodes an overflow as out of budget, ``explore.recode``).
Nothing is resampled in the primary test: the tasks are held fixed, and the variance is the spread between trainings
of the same method.

**Primary** (§7.2, D5 ``pooled``): for methods A and B, ``D = mean r(A) − mean r(B)``; the pooled standard deviation
``s_p² = Σ_methods Σ_m (r(m) − method mean)² / (trainings − methods)`` over every method present (18 trainings and 4
methods: 14 degrees of freedom); ``SE = s_p √(1/n_A + 1/n_B)``, ``t = D / SE``, a two-sided p from Student's t with those
degrees of freedom and the 95% interval ``D ± t(0.975, df) SE``. D5 ``welch``: Welch's t on the two methods alone.
**Holm** across {H1, H2} at 0.05 (``evaluation.holm``; a hypothesis not tested enters as 1). A hypothesis **holds**
with a Holm p below 0.05 and an interval that excludes zero, in the direction the interval shows. With fewer than 60
counted tasks or fewer than three trainings on a side it is "not tested" and described only.

**Secondary** (unadjusted, labelled): S1 ``sft-one − sft``, S2 ``sft-long − sft``, S3 ``sft-one − sft-long``, S4
``dagger − sft`` by the primary method, S4 also by T1's own task-level method; H1 and H2 by the task-level method
with the trainings held fixed (§7.3: per task the mean over A's trainings minus the mean over B's, a 95% cluster
bootstrap over person-days and a paired permutation by person-day, the study's ``analysis.paired``); H1, H2 and S1-S4
on the new-wording and on the repeated-wording requests; the sensitivity analyses of §7.4 (Welch's t, or the pooled
test under D5 ``welch``; the exact permutation over trainings; leaving each training out); every training's rate with
its cluster-bootstrap interval; each method's mean, range and standard deviation; the training records (steps, the
kept pass and its step check, sft-long's validation loss after each pass, retrainings, empty slots); overflows,
failure causes, unrecovered tool calls and the ``skill_load`` habit (counts only); tokens, GPU-hours and time; and
every task's outcome in every arm (§10: published, since no person is real).
"""

from __future__ import annotations

import itertools
import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from tests.e2e.learning.scaling import analysis
from tests.e2e.learning.scaling.explore import recode, unrecovered_table
from tests.e2e.learning.scaling.replicate_analysis import arm_summary, behind, habit
from tests.e2e.learning.scaling.stepmatch import DECISIONS, FORMAT, METHODS, StepDesign, method_of

#: The confirmatory family (§5) and the secondaries (§6): (A, B) for D = mean r(A) − mean r(B).
CONFIRMATORY = {"H1": ("dagger", "sft-one"), "H2": ("dagger", "sft-long")}
SECONDARY = {"S1": ("sft-one", "sft"), "S2": ("sft-long", "sft"), "S3": ("sft-one", "sft-long"), "S4": ("dagger", "sft")}
WORDS = {"H1": "DAgger against the one-target control (matches its row format and steps)",
         "H2": "DAgger against the many-pass control (matches its steps only)",
         "S1": "row format with its steps", "S2": "more passes", "S3": "format at matched steps",
         "S4": "the seed study's T1 on this block"}
LABEL = "secondary: unadjusted, descriptive"
#: §5's reading of H1 and H2 together, fixed in advance: (H1 holds with dagger higher, H2 holds with dagger higher).
READINGS = {
    (True, True): "DAgger's lead survives matching its optimiser steps, with and without its row format, in this recipe",
    (True, False): "DAgger beat the one-target control; against plain fine-tuning with more passes no difference was "
                   "shown",
    (False, True): "DAgger beat the many-pass control; against the one-target control no difference was shown, so its "
                   "row format and steps may explain its lead",
    (False, False): "No difference from step-matched plain fine-tuning was shown; whether the controls themselves "
                    "gained is read from the secondary results S1-S2",
}


# ── Student's t ──────────────────────────────────────────────────────────────


def _continued_fraction(a: float, b: float, x: float) -> float:
    """The incomplete beta function's continued fraction (modified Lentz)."""

    tiny, eps = 1e-300, 1e-15
    c, d = 1.0, 1.0 - (a + b) * x / (a + 1.0)
    d = 1.0 / (d if abs(d) > tiny else tiny)
    found = d
    for m in range(1, 1000):
        for numerator in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
                          -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1.0 + numerator * d
            d = 1.0 / (d if abs(d) > tiny else tiny)
            c = 1.0 + numerator / c
            c = c if abs(c) > tiny else tiny
            found *= c * d
        if abs(c * d - 1.0) < eps:
            break
    return found


def incomplete_beta(a: float, b: float, x: float) -> float:
    """The regularised incomplete beta function I_x(a, b)."""

    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _continued_fraction(a, b, x) / a
    return 1.0 - front * _continued_fraction(b, a, 1.0 - x) / b


def t_two_sided(t: float, df: float) -> float:
    """P(|T| ≥ |t|) for Student's t with ``df`` degrees of freedom (any positive ``df``, Welch's too)."""

    if math.isinf(t):
        return 0.0
    return incomplete_beta(df / 2.0, 0.5, df / (df + t * t))


def t_quantile(probability: float, df: float) -> float:
    """The ``probability`` quantile of Student's t (above one half), by bisection on :func:`t_two_sided`."""

    wanted = 2.0 * (1.0 - probability)
    low, high = 0.0, 1.0
    while t_two_sided(high, df) > wanted:
        high *= 2.0
    for _ in range(200):
        middle = (low + high) / 2.0
        if t_two_sided(middle, df) > wanted:
            low = middle
        else:
            high = middle
    return (low + high) / 2.0


# ── The training-level tests (§7.2, §7.4) ───────────────────────────────────


def _mean(values: Iterable[float]) -> float:
    found = list(values)
    return sum(found) / len(found)


def _round(value: float | None) -> float | None:
    return None if value is None or math.isnan(value) else round(float(value), 6)


def _t_result(difference: float, se: float, df: float, alpha: float) -> dict[str, Any]:
    if se == 0.0:
        t = 0.0 if difference == 0 else math.copysign(math.inf, difference)
        return {"se": 0.0, "t": t, "p_value": 1.0 if difference == 0 else 0.0, "low": difference, "high": difference}
    t = difference / se
    margin = t_quantile(1.0 - alpha / 2.0, df) * se
    return {"se": _round(se), "t": _round(t), "p_value": _round(t_two_sided(t, df)),
            "low": _round(difference - margin), "high": _round(difference + margin)}


def pooled(groups: Mapping[str, Mapping[str, float]], first: str, second: str, *,
           alpha: float = 0.05) -> dict[str, Any]:
    """§7.2's test of ``first`` against ``second`` with the spread pooled over every method in ``groups`` (method →
    training → r(m)): D, s_p, df, SE, t, the two-sided p and the 95% interval. None values when a side is empty or
    no degree of freedom is left."""

    present = {method: list(values.values()) for method, values in groups.items() if values}
    a, b = present.get(first) or [], present.get(second) or []
    trainings = sum(len(values) for values in present.values())
    df = trainings - len(present)
    found: dict[str, Any] = {"test": "pooled", "n_first": len(a), "n_second": len(b), "df": df,
                             "methods": {method: len(values) for method, values in present.items()}}
    if not a or not b or df <= 0:
        return {**found, "first": _round(_mean(a)) if a else None, "second": _round(_mean(b)) if b else None,
                "difference": None, "sd_pooled": None, "se": None, "t": None, "p_value": None, "low": None,
                "high": None}
    squares = sum((value - _mean(values)) ** 2 for values in present.values() for value in values)
    spread = math.sqrt(squares / df)
    difference = _mean(a) - _mean(b)
    return {**found, "first": _round(_mean(a)), "second": _round(_mean(b)), "difference": _round(difference),
            "sd_pooled": _round(spread),
            **_t_result(difference, spread * math.sqrt(1.0 / len(a) + 1.0 / len(b)), df, alpha)}


def welch(a: Sequence[float], b: Sequence[float], *, alpha: float = 0.05) -> dict[str, Any]:
    """Welch's t on the two methods' trainings alone (§7.4; D5 ``welch``'s primary), with the Welch-Satterthwaite
    degrees of freedom."""

    found: dict[str, Any] = {"test": "welch", "n_first": len(a), "n_second": len(b),
                             "first": _round(_mean(a)) if a else None, "second": _round(_mean(b)) if b else None}
    if len(a) < 2 or len(b) < 2:
        return {**found, "difference": None, "df": None, "se": None, "t": None, "p_value": None, "low": None,
                "high": None}
    va, vb = statistics.variance(a) / len(a), statistics.variance(b) / len(b)
    difference = _mean(a) - _mean(b)
    if va + vb == 0:
        return {**found, "difference": _round(difference), "df": None, **_t_result(difference, 0.0, 1.0, alpha)}
    df = (va + vb) ** 2 / (va ** 2 / (len(a) - 1) + vb ** 2 / (len(b) - 1))
    return {**found, "difference": _round(difference), "df": _round(df),
            **_t_result(difference, math.sqrt(va + vb), df, alpha)}


def permutation(a: Sequence[float], b: Sequence[float]) -> dict[str, Any]:
    """§7.4's exact permutation over trainings: every split of the two methods' trainings into groups of their sizes,
    two-sided on D (252 splits for five against five, its smallest p 2/252)."""

    pool = [*a, *b]
    if not a or not b:
        return {"test": "permutation", "splits": 0, "difference": None, "p_value": None}
    observed = abs(_mean(a) - _mean(b)) - 1e-12
    hits = splits = 0
    for chosen in itertools.combinations(range(len(pool)), len(a)):
        inside = set(chosen)
        first = [pool[index] for index in chosen]
        second = [value for index, value in enumerate(pool) if index not in inside]
        splits += 1
        hits += abs(_mean(first) - _mean(second)) >= observed
    return {"test": "permutation", "splits": splits, "difference": _round(_mean(a) - _mean(b)),
            "p_value": _round(hits / splits), "smallest_p": _round(2 / splits if splits > 1 else 1.0)}


def leave_one_out(groups: Mapping[str, Mapping[str, float]], first: str, second: str, *,
                  alpha: float = 0.05) -> dict[str, Any]:
    """§7.4: the comparison's D (and its pooled p) with each of the two methods' trainings dropped in turn."""

    found = {}
    for method in (first, second):
        for arm in groups.get(method) or {}:
            fewer = {name: {key: value for key, value in values.items() if key != arm} for name, values in groups.items()}
            test = pooled(fewer, first, second, alpha=alpha)
            found[arm] = {"difference": test["difference"], "p_value": test["p_value"]}
    return found


def primary_test(groups: Mapping[str, Mapping[str, float]], first: str, second: str, design: StepDesign,
                 ) -> dict[str, Any]:
    """D5's primary: the pooled test, or Welch's on the two methods alone."""

    if design.primary == "welch":
        return welch(list((groups.get(first) or {}).values()), list((groups.get(second) or {}).values()),
                     alpha=design.alpha)
    return pooled(groups, first, second, alpha=design.alpha)


def decision(entry: Mapping[str, Any], adjusted: float | None, alpha: float = 0.05) -> str:
    """§5: it holds with a Holm p below 0.05 and an interval that excludes zero, in the direction the interval shows."""

    if not entry["tested"]:
        return "not tested"
    found = entry["analysis"]
    if adjusted is not None and adjusted < alpha and found["low"] is not None and found["low"] > 0:
        return f"holds: {entry['first']} higher"
    if adjusted is not None and adjusted < alpha and found["high"] is not None and found["high"] < 0:
        return f"holds: {entry['second']} higher"
    return "does not hold"


def confirm(entries: Mapping[str, dict[str, Any]], design: StepDesign) -> dict[str, dict[str, Any]]:
    """Holm across H1 and H2 (``evaluation.holm``: one not tested enters as 1 and still counts in the family), then
    each one's decision."""

    from row_bot.learning.evaluation import holm

    adjusted = holm({name: entry["analysis"]["p_value"] if entry["tested"] else None
                     for name, entry in entries.items()}, family=list(CONFIRMATORY))
    for name, entry in entries.items():
        entry["holm_p"] = adjusted[name] if entry["tested"] else None
        entry["decision"] = decision(entry, entry["holm_p"], design.alpha)
    return dict(entries)


def reading(h1: Mapping[str, Any], h2: Mapping[str, Any]) -> str:
    """§5's reading of both together; a control higher in either is "a step-matched control beat DAgger"."""

    controls = [entry["second"] for entry in (h1, h2) if entry["decision"] == f"holds: {entry['second']} higher"]
    if controls:
        return f"a step-matched control beat DAgger ({' and '.join(controls)} higher)"
    return READINGS[(h1["decision"] == "holds: dagger higher", h2["decision"] == "holds: dagger higher")]


# ── The report ───────────────────────────────────────────────────────────────


def counted_in_all(scores: Mapping[str, Mapping[str, float]], tasks: Iterable[str] | None = None) -> set[str]:
    """The tasks every arm counted (within ``tasks`` when given)."""

    found = set.intersection(*(set(values) for values in scores.values())) if scores else set()
    return found if tasks is None else found & set(tasks)


def method_groups(scores: Mapping[str, Mapping[str, float]], tasks: Iterable[str]) -> dict[str, dict[str, float]]:
    """Method → training → r(m), its mean ``s`` on ``tasks`` (none when there are no tasks)."""

    chosen = sorted(tasks)
    found: dict[str, dict[str, float]] = {}
    if not chosen:
        return found
    for arm in scores:
        found.setdefault(method_of(arm), {})[arm] = _mean(scores[arm][task] for task in chosen)
    return found


def compare(name: str, scores: Mapping[str, Mapping[str, float]], tasks: set[str], design: StepDesign,
            runs: Mapping[str, Sequence[Mapping[str, Any]]], cluster_of: Mapping[str, str]) -> dict[str, Any]:
    """One comparison by the primary method on ``tasks``, with §5's minimums and what is behind it."""

    first, second = {**CONFIRMATORY, **SECONDARY}[name]
    groups = method_groups(scores, tasks)
    arms = [arm for arm in scores if method_of(arm) in (first, second)]
    entry: dict[str, Any] = {"question": f"{first} − {second}: {WORDS[name]}", "first": first, "second": second,
                             "trainings": {method: sorted(groups.get(method) or {}) for method in (first, second)},
                             "analysis": primary_test(groups, first, second, design),
                             "behind": behind(tasks, arms, runs, cluster_of)}
    short = [method for method in (first, second) if len(groups.get(method) or {}) < design.min_trainings]
    entry["tested"] = len(tasks) >= design.min_tasks and not short and entry["analysis"]["p_value"] is not None
    if not entry["tested"]:
        reasons = []
        if len(tasks) < design.min_tasks:
            reasons.append(f"{len(tasks)} counted tasks, fewer than {design.min_tasks}")
        reasons += [f"{len(groups.get(method) or {})} {method} trainings, fewer than {design.min_trainings}"
                    for method in short]
        entry["why"] = "; ".join(reasons) or "no test (a side is empty or no degree of freedom is left)"
    return entry


def task_level(first: str, second: str, scores: Mapping[str, Mapping[str, float]], tasks: set[str],
               cluster_of: Mapping[str, str], design: StepDesign) -> dict[str, Any]:
    """§7.3: per task the mean over ``first``'s trainings minus the mean over ``second``'s, with the trainings held
    fixed: the study's cluster bootstrap and paired permutation by person-day (``analysis.paired``)."""

    chosen = sorted(tasks)
    a = [arm for arm in scores if method_of(arm) == first]
    b = [arm for arm in scores if method_of(arm) == second]
    if not a or not b:
        return {"first": first, "second": second, "problems": 0, "difference": None, "low": None, "high": None,
                "p_value": None, "why": "a side has no trainings"}
    return {"first": first, "second": second, **analysis.paired(
        {task: _mean(scores[arm][task] for arm in a) for task in chosen},
        {task: _mean(scores[arm][task] for arm in b) for task in chosen}, cluster_of, design.scaling())}


def spread(groups: Mapping[str, Mapping[str, float]]) -> dict[str, Any]:
    """Each method's trainings' rates, mean, range and sample standard deviation."""

    found = {}
    for method in METHODS:
        values = groups.get(method) or {}
        rates = list(values.values())
        found[method] = {"rates": {arm: _round(value) for arm, value in values.items()}, "n": len(rates),
                         "mean": _round(_mean(rates)) if rates else None,
                         "range": _round(max(rates) - min(rates)) if rates else None,
                         "sd": _round(statistics.stdev(rates)) if len(rates) > 1 else None}
    return found


def build_report(runs: Sequence[Mapping[str, Any]], *, design: StepDesign, fresh: Mapping[str, Mapping[str, Any]],
                 local: Mapping[str, Any], empty: Mapping[str, Any], training: Mapping[str, Any]) -> dict[str, Any]:
    """§5-§7 on every analysed arm's runs; ``fresh``: each block request's cluster and repeated-wording flag
    (``fresh.json``); ``local``: the evaluation child's state; ``empty``: the slots §4.5 left empty; ``training``:
    each arm's training records (``stepmatch.training_records``)."""

    arms = [arm for arm in design.arms() if arm not in empty]
    recoded = [recode(item) for item in runs if item["arm"] in arms and item["task"] in fresh]
    by_arm = {arm: [item for item in recoded if item["arm"] == arm] for arm in arms}
    cluster_of = {task: str(item["cluster"]) for task, item in fresh.items()}
    scores = {arm: analysis.scores(by_arm[arm]) for arm in arms}
    common = counted_in_all(scores)
    new_wording = {task for task, item in fresh.items() if not item["repeated"]}
    groups = method_groups(scores, common)
    present = set(groups)

    confirmatory = confirm({name: compare(name, scores, common, design, by_arm, cluster_of) for name in CONFIRMATORY},
                           design)

    def available(name: str) -> bool:
        return all(method in present for method in {**CONFIRMATORY, **SECONDARY}[name])

    secondary = {name: compare(name, scores, common, design, by_arm, cluster_of) if available(name) else
                 {"question": WORDS[name], "available": False, "why": "a method isn't in the study (D6, D1 or an "
                                                                       "empty slot)"}
                 for name in SECONDARY}
    subsets = {}
    for label, tasks in (("new_wording", common & new_wording), ("repeated_wording", common - new_wording)):
        subsets[label] = {"tasks": len(tasks), **{
            name: compare(name, scores, tasks, design, by_arm, cluster_of)
            for name in (*CONFIRMATORY, *SECONDARY) if available(name)}}
    other = "pooled" if design.primary == "welch" else "welch"
    sensitivity = {}
    for name, (first, second) in CONFIRMATORY.items():
        a, b = list((groups.get(first) or {}).values()), list((groups.get(second) or {}).values())
        sensitivity[name] = {
            other: pooled(groups, first, second, alpha=design.alpha) if other == "pooled"
            else welch(a, b, alpha=design.alpha),
            "permutation": permutation(a, b), "leave_one_out": leave_one_out(groups, first, second, alpha=design.alpha)}
    t1 = task_level("dagger", "sft", scores, common, cluster_of, design) if available("S4") else None

    def costs(arm: str) -> dict[str, Any]:
        gpu = float((local.get("gpu_seconds") or {}).get(arm) or 0.0)
        serving = float((local.get("serving_seconds") or {}).get(arm) or 0.0)
        trained = training.get(arm) or {}
        relabelling = trained.get("relabelling") or {}
        return {"evaluation": {"tokens": dict((local.get("tokens") or {}).get(arm) or {"cloud": 0, "local": 0}),
                               "gpu_hours": round((gpu + serving) / 3600, 3), "serving_hours": round(serving / 3600, 3),
                               "wall_hours": round(float((local.get("wall_seconds") or {}).get(arm) or 0.0) / 3600, 3),
                               "run_hours": round(sum(float(item.get("seconds") or 0) for item in by_arm[arm]) / 3600,
                                                  3)},
                "training": {"from": trained.get("from"), "gpu_hours": trained.get("gpu_hours"),
                             "teacher_tokens": relabelling.get("teacher_tokens"),
                             "cloud_tokens": relabelling.get("cloud_tokens")}}

    served = local.get("serving") or {}
    study = design.scaling()
    return {
        "format": FORMAT, "version": 1,
        "design": design.to_dict(),
        "decisions": {number: getattr(design, name) for number, (name, _options) in DECISIONS.items()},
        "block": {"days": list(design.block_days), "requests": len(fresh),
                  "person_days": len(set(cluster_of.values())), "repeated_wording": len(fresh) - len(new_wording),
                  "new_wording": len(new_wording), "counted_in_every_arm": len(common),
                  "clusters_counted": len({cluster_of[task] for task in common})},
        "budget": {"tokens": design.task_tokens, "steps": "the task's own step limit × 3 tool calls",
                   "seconds": design.seconds, "runs": design.runs},
        "rule": "SA2: a context overflow counts as out of budget (in the denominator, failed); a model-call error is "
                "rerun once at once",
        "empty_slots": dict(empty),
        "trainings": {arm: {"method": method_of(arm), "rate": _round(groups.get(method_of(arm), {}).get(arm)),
                            "on_common_tasks": arm_summary(by_arm[arm], {task: value for task, value in
                                                                         scores[arm].items() if task in common},
                                                           cluster_of, study),
                            "served": {key: (served.get(arm) or {}).get(key) for key in
                                       ("model_ref", "name", "effective_context", "small_profile")}}
                      for arm in arms},
        "methods": spread(groups),
        "confirmatory": confirmatory,
        "reading": reading(confirmatory["H1"], confirmatory["H2"]),
        "secondary": {
            "label": LABEL,
            "comparisons": secondary,
            "task_level": {"label": "trainings held fixed (§7.3; T1's method), tasks resampled by person-day",
                           **{name: task_level(*CONFIRMATORY[name], scores, common, cluster_of, design)
                              for name in CONFIRMATORY}, "S4": t1},
            "subsets": subsets,
            "sensitivity": sensitivity,
            "arms": {arm: arm_summary(by_arm[arm], scores[arm], cluster_of, study) for arm in arms},
            "unrecovered": unrecovered_table(recoded, arms),
            "skill_load_habit": habit(by_arm, arms),
            "training": dict(training),
            "costs": {arm: costs(arm) for arm in arms},
        },
        # §10: published, since no person is real. Per task: its person-day, wording flag and each arm's s(i, m).
        "per_task": {task: {"cluster": cluster_of[task], "repeated": bool(fresh[task]["repeated"]),
                            "counted_in_every_arm": task in common,
                            "s": {arm: _round(scores[arm][task]) for arm in arms if task in scores[arm]}}
                     for task in sorted(fresh)},
    }


# ── report.md ────────────────────────────────────────────────────────────────


def _behind(entry: Mapping[str, Any]) -> str:
    found = entry.get("behind") or {}
    runs = found.get("runs") or {}
    return (f"{found.get('tasks', '—')} tasks, {found.get('clusters', '—')} clusters, "
            f"{sum(runs.values()):,} runs in {len(runs)} arms")


def _test_row(name: str, entry: Mapping[str, Any]) -> tuple[Any, ...]:
    from tests.e2e.learning.scaling.analysis import _interval, _number

    if entry.get("available") is False:
        return (name, entry["question"], "—", "—", "—", "—", "—", "not available")
    found = entry["analysis"]
    trainings = ", ".join(f"{method} {len(arms)}" for method, arms in entry["trainings"].items())
    return (name, entry["question"], f"{_behind(entry)}; trainings {trainings}", _number(found.get("difference")),
            _interval(found), f"t {_number(found.get('t'))}, df {_number(found.get('df'))}", _number(found.get("p_value")),
            "" if entry["tested"] else f"not tested ({entry['why']})")


def markdown(report: Mapping[str, Any]) -> str:
    """The report for people: each hypothesis's decision, every number with what is behind it; secondaries
    labelled."""

    from tests.e2e.learning.scaling.analysis import _interval, _number, _table

    design, build, block = report["design"], report.get("build") or {}, report["block"]
    prereg = report.get("prereg") or {}
    lines = ["# The step-matched study: DAgger against step-matched plain fine-tuning, trainings as the unit", "",
             f"Pre-registration `{prereg.get('file', '—')}` v{prereg.get('version', '—')} (SHA-256 "
             f"`{str(prereg.get('sha256') or '')[:16]}…`); build `{str(build.get('commit', ''))[:12]}`, code "
             f"`{str(build.get('code_hash', ''))[:12]}`, pinned {build.get('pinned_at', '—')}. Decisions: "
             + ", ".join(f"{number} {value}" for number, value in report["decisions"].items()) + ".", "",
             f"Block: days {block['days'][0]}–{block['days'][1]}, {block['requests']} requests in "
             f"{block['person_days']} person-days ({block['repeated_wording']} with a prompt text seen before the "
             f"block, {block['new_wording']} new); {block['counted_in_every_arm']} counted in every arm "
             f"({block['clusters_counted']} person-days). Every arm at {_number(design['context'])} tokens, "
             f"{report['budget']['runs']} run{'' if report['budget']['runs'] == 1 else 's'} per task, budget "
             f"{_number(report['budget']['tokens'])} tokens, {report['budget']['steps']} and "
             f"{_number(report['budget']['seconds'], 0)} s. {report['rule']}.", ""]
    if report.get("empty_slots"):
        lines += ["Empty slots (§4.5): " + "; ".join(f"`{arm}` ({item.get('why')})"
                                                      for arm, item in report["empty_slots"].items()) + ".", ""]
    lines += ["## Confirmatory: H1 and H2 (§5; trainings as the unit, Holm across the two)", ""]
    lines += _table(["", "Comparison", "Behind it", "D", "95% interval", "t, df", "p", "Holm p", "Decision"],
                    [(*_test_row(name, entry)[:7], _number(entry.get("holm_p")),
                      entry["decision"] + (f" ({entry['why']})" if entry.get("why") else ""))
                     for name, entry in report["confirmatory"].items()])
    lines += [f"**Reading (§5):** {report['reading']}.", ""]
    lines += ["## Trainings (each one's rate on the tasks counted in every arm)", ""]
    lines += _table(["Training", "Method", "r(m)", "95% interval (cluster bootstrap)", "Tasks", "Clusters"],
                    [(arm, item["method"], _number(item["rate"]), _interval(item["on_common_tasks"]),
                      item["on_common_tasks"]["tasks"], item["on_common_tasks"]["clusters"])
                     for arm, item in report["trainings"].items()])
    lines += _table(["Method", "Trainings", "Mean", "Range", "Standard deviation (n − 1)"],
                    [(method, item["n"], _number(item["mean"]), _number(item["range"]), _number(item["sd"]))
                     for method, item in report["methods"].items() if item["n"]])
    secondary = report["secondary"]
    lines += ["## Secondary (unadjusted, descriptive)", "", "### S1-S4 by the primary method", ""]
    lines += _table(["", "Comparison", "Behind it", "D", "95% interval", "t, df", "p (unadjusted)", ""],
                    [_test_row(name, entry) for name, entry in secondary["comparisons"].items()])
    found = secondary["task_level"]
    lines += [f"### {found['label']}", ""]
    lines += _table(["", "Comparison", "Tasks", "Clusters", "Difference", "95% interval", "p (unadjusted)"],
                    [(name, f"{item['first']} − {item['second']}", item.get("problems"), item.get("clusters"),
                      _number(item.get("difference")), _interval(item), _number(item.get("p_value")))
                     for name, item in found.items() if isinstance(item, dict)])
    for label, entries in secondary["subsets"].items():
        lines += [f"### {label.replace('_', ' ').capitalize()} requests ({entries['tasks']} tasks; unadjusted)", ""]
        lines += _table(["", "Comparison", "Behind it", "D", "95% interval", "t, df", "p (unadjusted)", ""],
                        [_test_row(name, entry) for name, entry in entries.items() if isinstance(entry, dict)])
    lines += ["### Sensitivity analyses (§7.4, unadjusted)", ""]
    rows = []
    for name, entry in secondary["sensitivity"].items():
        for test, item in entry.items():
            if test == "leave_one_out":
                rows.append((name, "leave one out (D, p)", "; ".join(
                    f"{arm} {_number(value['difference'])} ({_number(value['p_value'])})"
                    for arm, value in item.items()), "", ""))
            elif test == "permutation":
                rows.append((name, f"exact permutation over trainings ({item['splits']} splits)",
                             _number(item.get("difference")), "", _number(item.get("p_value"))))
            else:
                rows.append((name, f"{test} t (df {_number(item.get('df'))})", _number(item.get("difference")),
                             _interval(item), _number(item.get("p_value"))))
    lines += _table(["", "Test", "D", "95% interval", "p"], rows)
    trained = secondary["training"]
    lines += ["### Training (steps, the kept pass and its step check)", ""]
    rows = []
    for arm, item in trained.items():
        for key, model in (item.get("models") or {}).items():
            kept = model.get("kept_pass") or {}
            checked = model.get("step_check") or {}
            rows.append((arm, key, model.get("seed") or "—", _number(model.get("steps")),
                         f"{kept.get('pass', '—')} of {kept.get('of', '—')}",
                         {True: "step-matched", False: f"not ({checked.get('why')})", None: "—"}[checked.get("matched")],
                         _number(model.get("trained_targets")), _number(item.get("gpu_hours"))))
        if item.get("empty"):
            rows.append((arm, "empty slot", "", "", "", item["empty"].get("why"), "", ""))
    lines += _table(["Arm", "Model", "Seed", "Steps", "Pass kept", "Step check (§4.5)", "Targets trained",
                     "Training GPU-hours"], rows)
    losses = [(arm, key, ", ".join(_number(value) for value in (passes.get("losses") or [])), passes.get("kept"))
              for arm, item in trained.items() for key, passes in (item.get("passes") or {}).items()]
    if losses:
        lines += ["### sft-long's validation loss after each pass", ""]
        lines += _table(["Arm", "Model", "Losses, pass 1 on", "Pass kept"], losses)
    arms = list(report["trainings"])
    lines += ["### Overflows and out-of-budget runs", ""]
    lines += _table(["Arm", "Runs", "Runs ending in an overflow", "Runs out of budget", "of them not an overflow",
                     "Reruns after an error"],
                    [(arm, item["runs"], item["overflows"], item["out_of_budget"], item["out_of_budget_not_overflow"],
                      item["reran_after_outage"]) for arm, item in secondary["arms"].items()])
    lines += ["### Failure causes (counted runs that didn't pass)", ""]
    lines += _table(["Arm", "Causes"], [(arm, ", ".join(f"{key or 'unknown'} {value}" for key, value in
                                                         item["causes"].items()) or "—")
                                        for arm, item in secondary["arms"].items()])
    table = secondary["unrecovered"]
    lines += ["### Unrecovered tool calls (tool, problem class; counts only)", ""]
    lines += _table(["Tool", "Problem", *arms],
                    [(row["tool"], row["problem"], *(f"{row['in_bad_call_runs'][arm]} / {row['in_every_run'][arm]}"
                                                     for arm in arms)) for row in table["rows"]]
                    or [("—", "—", *("—" for _ in arms))])
    costs = secondary["costs"]
    lines += ["### Tokens, GPU-hours and time", ""]
    lines += _table(["Arm", "Evaluation local tokens", "Evaluation GPU-hours", "Wall hours", "Training GPU-hours",
                     "Relabelling ChatGPT-lane tokens"],
                    [(arm, _number(costs[arm]["evaluation"]["tokens"].get("local")),
                      _number(costs[arm]["evaluation"]["gpu_hours"]), _number(costs[arm]["evaluation"]["wall_hours"]),
                      _number(costs[arm]["training"]["gpu_hours"]), _number(costs[arm]["training"]["cloud_tokens"]))
                     for arm in arms])
    return "\n".join(lines).rstrip() + "\n"


__all__ = ["CONFIRMATORY", "READINGS", "SECONDARY", "build_report", "compare", "confirm", "counted_in_all", "decision",
           "incomplete_beta", "leave_one_out", "markdown", "method_groups", "permutation", "pooled", "primary_test",
           "reading", "spread", "t_quantile", "t_two_sided", "task_level", "welch"]
