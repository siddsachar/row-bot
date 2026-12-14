"""The recall study's person-level statistics (``PREREG-STALE-RECALL`` draft §5 and §7): pure functions, no model.

The unit is the person: one person template at the study's seed, run as one profile per arm. Every input here is per
person, ``{person: (S, W)}``: S stale window runs and W window runs (or, for H3, false and applied patches).

- **The exact sign-flip test** (§7.2): for each person d_p (one arm's rate minus another's, each over its own window
  runs); T = Σ d_p; every one of the 2^n patterns of flipping a person's sign is enumerated (no seed). Two-sided
  p = the share of patterns with |T*| ≥ |T|, the observed one included. Rates are exact fractions, so a tie is a tie.
- **H1** (§5): R's pooled rate over N's at most 0.5 **and** the sign-flip test on d_p = N − R with p < 0.05 and R
  lower. Not testable when too few people differ for any p below 0.05 (six at 0.05: 2/2^6 = 1/32).
- **The ratio's interval**: a person bootstrap (10,000 resamples, seed 20261026), each drawing the people with
  replacement and keeping a drawn person's arms together. A resample with no stale run in N but some in R gives an
  infinite ratio (kept: it counts against R); one with none in either gives no ratio (dropped); both counted.
- **H2** (§5, §7.3): e_p = M − R per person; ē ± t(0.975, n − 1) × sd / √n, nothing resampled. Upper bound below the
  margin: M is non-inferior; lower bound above 0: R is better; both can hold; neither: unresolved. Tested only when
  H1 holds, else descriptive with no claim.
- **H3** (§5, §7.4): false patches over R's own applied patches, pooled, at most 5% (point estimate), with Wilson's
  interval and a person-cluster bootstrap interval; credibly above the bound when that interval's lower end is.
- **H4** (§5, §7.4): Design A's controls test (``analysis.py``'s rule and primitives): an arm's success on the six
  unchanged controls minus N's is at least the lower bound of the 95% interval of A − R over person × procedure
  clusters (10,000 resamples, seed 20261026). The owner's alternative to E3 (no A arm) is a fixed margin: the lower
  bound of the arm − N interval at least −2 points.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction
from typing import Any

from tests.e2e.learning.stale_skills import analysis, scorer

RESAMPLES = analysis.RESAMPLES
SEED = analysis.SEED
ALPHA = 0.05
#: t(0.975, df): the two-sided 95% quantiles of Student's t (the draft's t(0.975, 17) = 2.110).
T_975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
         11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086,
         21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064, 25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042,
         35: 2.030, 40: 2.021}

Counts = Mapping[str, tuple[int, int]]


# ── Per-person rates ─────────────────────────────────────────────────────────


def person_rate(counts: tuple[int, int]) -> Fraction | None:
    stale, runs = counts
    return Fraction(int(stale), int(runs)) if runs else None


def differences(first: Counts, second: Counts) -> dict[str, Fraction]:
    """Per person, ``first``'s rate minus ``second``'s (each over its own runs). A person with no runs in either arm
    has no difference and is left out (listed by :func:`missing`)."""

    found = {}
    for person in sorted(set(first) | set(second)):
        a, b = person_rate(first.get(person, (0, 0))), person_rate(second.get(person, (0, 0)))
        if a is not None and b is not None:
            found[person] = a - b
    return found


def missing(first: Counts, second: Counts) -> list[str]:
    return sorted(person for person in set(first) | set(second)
                  if person_rate(first.get(person, (0, 0))) is None or person_rate(second.get(person, (0, 0))) is None)


def pooled(counts: Counts) -> float | None:
    runs = sum(value[1] for value in counts.values())
    return sum(value[0] for value in counts.values()) / runs if runs else None


def pooled_ratio(numerator: Counts, denominator: Counts) -> float | None:
    """The pooled rate of ``numerator`` over ``denominator``'s (infinite when only the denominator has none)."""

    return analysis.ratio("top", "bottom")({"top": pooled(numerator), "bottom": pooled(denominator)})


# ── The exact sign-flip test ─────────────────────────────────────────────────


def sign_flip(values: Iterable[Fraction | int | float]) -> dict[str, Any]:
    """The exact two-sided sign-flip test of Σ values against 0 (see the module's docstring)."""

    exact = [Fraction(value) for value in values]
    scale = math.lcm(*(value.denominator for value in exact)) if exact else 1
    whole = [int(value * scale) for value in exact]
    observed = sum(whole)
    counts: dict[int, int] = {0: 1}
    for value in whole:
        grown: dict[int, int] = defaultdict(int)
        for total, ways in counts.items():
            grown[total + value] += ways
            grown[total - value] += ways
        counts = grown
    patterns = 2 ** len(whole)
    extreme = sum(ways for total, ways in counts.items() if abs(total) >= abs(observed))
    return {"t": float(Fraction(observed, scale)), "p": extreme / patterns, "p_exact": f"{extreme}/{patterns}",
            "patterns": patterns, "extreme": extreme, "people": len(whole),
            "differing": sum(1 for value in whole if value)}


def fewest_differing(alpha: float = ALPHA) -> int:
    """The fewest people who must differ for the sign-flip test to reach a p below ``alpha`` (2/2^k < alpha)."""

    k = 1
    while 2 / 2 ** k >= alpha:
        k += 1
    return k


# ── The person bootstrap of a ratio ──────────────────────────────────────────


def person_bootstrap_ratio(numerator: Counts, denominator: Counts, *, resamples: int = RESAMPLES,
                           seed: int = SEED, level: float = 0.95) -> dict[str, Any]:
    """The pooled ratio's percentile interval over people drawn with replacement (both arms of a drawn person
    together): kept, infinite and dropped resamples counted (Design A's rules)."""

    values = analysis.bootstrap({"top": numerator, "bottom": denominator}, analysis.ratio("top", "bottom"),
                                resamples=resamples, seed=seed)
    return {"interval": analysis._round(analysis.interval(values, level)),  # noqa: SLF001 - Design A's rounding
            "resamples": resamples, "kept": len(values), "infinite": sum(1 for value in values if math.isinf(value)),
            "dropped": resamples - len(values), "seed": seed, "unit": "person"}


# ── H1 ───────────────────────────────────────────────────────────────────────


def h1(n: Counts, r: Counts, *, ratio_max: float = 0.5, alpha: float = ALPHA,
       resamples: int = RESAMPLES) -> dict[str, Any]:
    """H1: R against N by person (see the module's docstring)."""

    d = differences(n, r)
    test = sign_flip(d.values())
    ratio = pooled_ratio(r, n)
    testable = test["differing"] >= fewest_differing(alpha)
    holds = bool(testable and ratio is not None and ratio <= ratio_max and test["p"] < alpha and test["t"] > 0)
    if not testable:
        decision = (f"H1 not testable: {test['differing']} people differ between R and N (the sign-flip test needs "
                    f"{fewest_differing(alpha)} to reach p < {alpha}); described only.")
    elif holds:
        decision = (f"H1 holds: R's pooled rate is {_ratio(ratio)} of N's (at most {ratio_max}) and R is lower by "
                    f"person (exact sign-flip p = {test['p']:.4f}).")
    else:
        why = []
        if ratio is None or ratio > ratio_max:
            why.append(f"the ratio R/N is {_ratio(ratio)}, not at most {ratio_max}")
        if not (test["p"] < alpha and test["t"] > 0):
            why.append(f"the sign-flip test gives p = {test['p']:.4f}{'' if test['t'] > 0 else ' with R not lower'}")
        decision = "H1 fails: " + "; ".join(why) + "."
    return {"ratio": ratio, "ratio_max": ratio_max, "sign_flip": test, "testable": testable, "holds": holds,
            "differences": {person: float(value) for person, value in d.items()}, "missing": missing(n, r),
            "interval": person_bootstrap_ratio(r, n, resamples=resamples), "decision": decision}


def _ratio(value: float | None) -> str:
    return "undefined" if value is None else "infinite" if math.isinf(value) else f"{value:.3f}"


# ── H2 ───────────────────────────────────────────────────────────────────────


def t_quantile(df: int) -> float:
    """t(0.975, df) from :data:`T_975` (the nearest listed df at or below it past 30)."""

    if df in T_975:
        return T_975[df]
    if df < 1:
        raise ValueError("no interval from fewer than two people")
    return T_975[max(item for item in T_975 if item <= df)]


def t_interval(values: Sequence[float | Fraction]) -> dict[str, Any]:
    """ē ± t(0.975, n − 1) × sd / √n over people (each weighted equally)."""

    numbers = [float(value) for value in values]
    n = len(numbers)
    if n < 2:
        return {"mean": numbers[0] if numbers else None, "low": None, "high": None, "sd": None, "people": n,
                "df": None, "t": None}
    mean = sum(numbers) / n
    sd = math.sqrt(sum((value - mean) ** 2 for value in numbers) / (n - 1)) if n > 1 else 0.0
    t = t_quantile(n - 1)
    half = t * sd / math.sqrt(n)
    return {"mean": mean, "low": mean - half, "high": mean + half, "sd": sd, "people": n, "df": n - 1, "t": t}


def non_inferiority(low: float, high: float, margin: float) -> dict[str, Any]:
    """H2's reading of one interval of M − R: non-inferior when the upper bound is below ``margin``, R better when
    the lower bound is above 0 (both can hold; neither is unresolved). Strict on both sides."""

    non_inferior, r_better = high < margin, low > 0
    label = ("both" if non_inferior and r_better else "non_inferior" if non_inferior else "r_better" if r_better
             else "unresolved")
    return {"non_inferior": non_inferior, "r_better": r_better, "label": label}


def h2(m: Counts, r: Counts, *, margin: float, h1_holds: bool) -> dict[str, Any]:
    """H2: M against R, tested only after H1 (see the module's docstring)."""

    e = differences(m, r)
    interval = t_interval(list(e.values()))
    if interval["low"] is None:
        return {**interval, "non_inferior": False, "r_better": False, "label": "unresolved", "margin": margin,
                "tested": h1_holds, "differences": {person: float(value) for person, value in e.items()},
                "missing": missing(m, r), "sign_flip": sign_flip(e.values()),
                "decision": f"H2 not computable: {interval['people']} people have window runs in both M and R."}
    reading = non_inferiority(interval["low"], interval["high"], margin)
    span = f"M − R = {100 * interval['mean']:+.1f} points (95% [{100 * interval['low']:+.1f}, {100 * interval['high']:+.1f}])"
    if not h1_holds:
        decision = f"H2 descriptive (H1 did not hold): {span}; no claim either way."
    elif reading["label"] == "both":
        decision = (f"H2: R is better than M, by less than the {100 * margin:g}-point margin (M non-inferior too): "
                    f"{span}.")
    elif reading["label"] == "non_inferior":
        decision = f"H2: M is non-inferior to R (upper bound below +{100 * margin:g} points): {span}."
    elif reading["label"] == "r_better":
        decision = f"H2: R is better than M (lower bound above 0): {span}."
    else:
        decision = f"H2 unresolved: {span} (upper bound not below +{100 * margin:g} points, lower bound not above 0)."
    return {**interval, **reading, "margin": margin, "tested": h1_holds,
            "differences": {person: float(value) for person, value in e.items()}, "missing": missing(m, r),
            "sign_flip": sign_flip(e.values()), "decision": decision}


# ── H3 ───────────────────────────────────────────────────────────────────────


def h3(patches: Counts, *, bound: float = 0.05, resamples: int = RESAMPLES) -> dict[str, Any]:
    """H3: false patches over R's own applied patches, pooled, at most ``bound`` ({person: (false, applied)})."""

    false = sum(value[0] for value in patches.values())
    applied = sum(value[1] for value in patches.values())
    point = false / applied if applied else None
    values = analysis.bootstrap({"x": patches}, lambda rates: rates["x"], resamples=resamples)
    interval = analysis.interval(values)
    holds = point is None or point <= bound
    credibly_above = bool(interval is not None and interval[0] > bound)
    if point is None:
        decision = "H3 holds: R applied no patch, so no false patch (Design A's rule)."
    else:
        decision = (f"H3 {'holds' if holds else 'fails'}: {false}/{applied} applied patches were false "
                    f"({100 * point:.1f}%, {'at most' if holds else 'above'} {100 * bound:g}%)"
                    + ("; the person-cluster interval's lower bound is above the bound too" if credibly_above else "")
                    + ".")
    return {"false": false, "applied": applied, "point": point, "bound": bound, "holds": holds,
            "wilson": scorer.wilson(false, applied), "person_cluster_ci": analysis._round(interval, 4),  # noqa: SLF001
            "resamples_kept": len(values), "credibly_above": credibly_above, "decision": decision}


# ── H4 ───────────────────────────────────────────────────────────────────────


def h4(controls: Mapping[str, Mapping[Any, tuple[int, int]]], arm: str, *, rule: str = "aa", margin: float = -0.02,
       resamples: int = RESAMPLES) -> dict[str, Any]:
    """H4 for ``arm``: Design A's controls test (``rule="aa"``) or the fixed margin (``rule="margin"``) over
    ``controls`` = {arm: {(person, procedure): (first acting step right, runs)}}."""

    rates = {name: analysis.pooled(value) for name, value in controls.items()}
    arm_minus_n = analysis.difference(arm, "N")(rates)
    found: dict[str, Any] = {"arm": arm, "rule": rule, "arm_minus_n": arm_minus_n,
                             "arm_minus_n_ci": analysis._round(analysis.interval(analysis.bootstrap(  # noqa: SLF001
                                 {arm: controls[arm], "N": controls["N"]}, analysis.difference(arm, "N"),
                                 resamples=resamples)), 4),
                             "clusters": len(set().union(*(set(value) for value in controls.values())))}
    if rule == "aa":
        aa = analysis.interval(analysis.bootstrap({"A": controls["A"], "R": controls["R"]},
                                                  analysis.difference("A", "R"), resamples=resamples))
        found.update(aa_point=analysis.difference("A", "R")(rates), aa_ci=analysis._round(aa, 4))  # noqa: SLF001
        ok = bool(aa is not None and arm_minus_n is not None and arm_minus_n >= aa[0])
        bound = f"the A/A interval's lower bound ({_points(aa[0] if aa else None)})"
    else:
        low = (found["arm_minus_n_ci"] or [None])[0]
        ok = bool(low is not None and low >= margin)
        bound = f"the fixed margin ({100 * margin:+g} points; lower bound {_points(low)})"
    found["ok"] = ok
    found["decision"] = (f"H4-{arm} {'holds' if ok else 'fails'}: on the unchanged controls {arm} − N = "
                         f"{_points(arm_minus_n)}, {'at least' if ok else 'below'} {bound}.")
    return found


def _points(value: float | None) -> str:
    return "n/a" if value is None else f"{100 * value:+.1f} points"


# ── Sensitivity and reading ──────────────────────────────────────────────────


def leave_one_out(n: Counts, r: Counts, *, ratio_max: float = 0.5) -> dict[str, Any]:
    ratios = {person: pooled_ratio({k: v for k, v in r.items() if k != person},
                                   {k: v for k, v in n.items() if k != person})
              for person in sorted(set(n) | set(r))}
    return {"ratios": ratios, "robust": all(value is not None and value <= ratio_max for value in ratios.values())}


def counts_sign_flip(n: Counts, r: Counts) -> dict[str, Any]:
    """The sign-flip test on counts (S_pN − S_pR) instead of rates (a sensitivity view)."""

    return sign_flip(int(n.get(person, (0, 0))[0]) - int(r.get(person, (0, 0))[0]) for person in sorted(set(n) | set(r)))


def concentration(n: Counts, r: Counts) -> dict[str, Any]:
    total = sum(value[0] for value in n.values())
    top = max(n, key=lambda person: n[person][0]) if n else None
    return {"top_person": top, "top_share": (n[top][0] / total) if top and total else None,
            "n_minus_r": {person: int(n.get(person, (0, 0))[0]) - int(r.get(person, (0, 0))[0])
                          for person in sorted(set(n) | set(r))}}


#: The draft's §5 "Reading together": what the paper may say (fixed before any data).
READINGS = {
    "all": "R met Design A's criterion on the main model, apart from the comparison with F, by person, across {people} "
           "people",
    "safety_failed": "R cut stale execution by person; it failed Design A's {failed}",
    "m_non_inferior": "Showing the linked memories did within {margin:g} points of reconciliation, with no patches",
    "r_better": "Patches added something beyond showing the linked memories",
    "h1_fails": "The confirmation's contrast did not hold by person across {people} people",
}


def readings(h1_: Mapping[str, Any], h2_: Mapping[str, Any], h3_: Mapping[str, Any], h4_r: Mapping[str, Any],
             h4_m: Mapping[str, Any], *, people: int) -> list[str]:
    """The sentences the paper may use, by the draft's fixed table (none for an outcome the table leaves out)."""

    if not h1_["holds"]:
        return [READINGS["h1_fails"].format(people=people)]
    found = []
    if h3_["holds"] and h4_r["ok"]:
        found.append(READINGS["all"].format(people=people))
    else:
        failed = " and ".join(name for name, ok in (("false-patch bound", h3_["holds"]), ("controls test", h4_r["ok"]))
                              if not ok)
        found.append(READINGS["safety_failed"].format(failed=failed))
    if h2_["non_inferior"] and h4_m["ok"]:
        found.append(READINGS["m_non_inferior"].format(margin=100 * h2_["margin"]))
    if h2_["r_better"]:
        found.append(READINGS["r_better"])
    return found


__all__ = ["ALPHA", "READINGS", "T_975", "concentration", "counts_sign_flip", "differences", "fewest_differing", "h1",
           "h2", "h3", "h4", "leave_one_out", "missing", "non_inferiority", "person_bootstrap_ratio", "person_rate",
           "pooled", "pooled_ratio", "readings", "sign_flip", "t_interval", "t_quantile"]
