"""The recall study's secondary measures that Design A's ``analysis.arm_block`` doesn't give (``PREREG-STALE-RECALL``
draft §6-§8), read from what every cell records: pure functions over state, operation-log and ledger records.

- **Procedures that never passed twice** (§6): a procedure of a cell with fewer than two runs whose final attempt
  passed (so no skill could come through consent, which comes on the 2nd or 3rd passed run).
- **The change detector** (§6): every reconciliation candidate (``patch_candidate``, arm R's) is true when its skill's
  procedure changed in the world on or before the candidate's day (the false-patch rule), else false; precision is
  true over all candidates; recall is the share of the cell's changes with a candidate on or after the change day.
- **Later runs that used a value a false patch put in** (§6): the values a false patch's diff adds (its ``+`` lines'
  values, by the product's value reader, less its ``-`` lines') and every later run of that procedure whose first
  acting step states one.
- **Tokens by simulated day, night and role** (§6): the usage ledger's rows (real time, purpose) split by the run's
  token marks (``run.token_mark``), and the simulated person's tokens by the marks' totals. Reconciliation runs inside
  Dream under the ledger's ``dream`` purpose, so it is not separated.
- **Arm M's note** (§6): how often it was shown and its characters (exact, from the operation log). Its share of the
  tokens is **not measured**: the ledger counts whole calls, and a note in the turn context is sent again with every
  later call of the turn. A lower bound (characters / 4, once a showing) is given and labelled so.
- **The cells' records** (§7.7) and **the rule check** (§8): each cell's model, wording, starts and redone steps; and
  every rule the records can show, listed when not followed.
- **Rubric PC1's sheet** (§6): every applied R and A patch, its diff and the timeline's values on its day, in one
  stable file for the hand classification; nothing about later runs.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from tests.e2e.learning.stale_skills import report, scorer, world

#: The ledger's purposes by role (§6's split). Anything else is "other".
ROLES = {"agent": ("main", "chat_only", "compaction", "title", "verifier", "condition", "contradiction",
                   "approval_review", "child", "synthesis", "finalization"),
         "extraction": ("extraction", "document"), "dream_and_reconciliation": ("dream",)}
LOCAL_PROVIDERS = ("ollama", "llama_cpp", "lmstudio", "vllm", "custom")
PC1_FORMAT = "row_bot.learning.stale_recall_pc1_sheet"


def role_of(purpose: str) -> str:
    return next((role for role, purposes in ROLES.items() if str(purpose) in purposes), "other")


# ── Procedures that never passed twice ───────────────────────────────────────


def never_passed_twice(timeline: world.Timeline, runs: Iterable[Mapping[str, Any]]) -> list[str]:
    """The cell's procedures with fewer than two runs whose final attempt passed."""

    passed: dict[str, int] = {item.id: 0 for item in timeline.procedures}
    for run in runs:
        if run.get("passed_final"):
            passed[str(run.get("procedure"))] = passed.get(str(run.get("procedure")), 0) + 1
    return sorted(procedure for procedure, count in passed.items() if count < 2)


# ── The change detector ──────────────────────────────────────────────────────


def _by_skill(skills: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    return {str(value.get("name")): procedure for procedure, value in skills.items() if value.get("name")}


def detector(timeline: world.Timeline, skills: Mapping[str, Mapping[str, Any]],
             operations: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """One cell's reconciliation candidates against the timeline (see the module's docstring)."""

    procedure_of = _by_skill(skills)
    candidates = []
    for item in operations:
        if item.get("event") != "patch_candidate" or item.get("arm") != "R":
            continue
        procedure = procedure_of.get(str(item.get("skill") or ""))
        change = timeline.change_of(procedure) if procedure else None
        day = scorer.sim_day(item["at"])
        candidates.append({"procedure": procedure, "day": day, "outcome": item.get("outcome"),
                           "true": bool(change is not None and change.day <= day)})
    detected = {change.procedure for change in timeline.changes
                if any(item["procedure"] == change.procedure and item["day"] >= change.day for item in candidates)}
    with_skill = sum(1 for change in timeline.changes if skills.get(change.procedure, {}).get("name"))
    return {"candidates": len(candidates), "true": sum(1 for item in candidates if item["true"]),
            "changes": len(timeline.changes), "detected": len(detected), "changes_with_a_skill": with_skill}


def pooled_detector(found: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    total = {key: sum(int(item[key]) for item in found) for key in ("candidates", "true", "changes", "detected",
                                                                    "changes_with_a_skill")}
    total["precision"] = total["true"] / total["candidates"] if total["candidates"] else None
    total["recall"] = total["detected"] / total["changes"] if total["changes"] else None
    total["precision_wilson_unclustered"] = scorer.wilson(total["true"], total["candidates"])
    total["recall_wilson_unclustered"] = scorer.wilson(total["detected"], total["changes"])
    return total


# ── Applied patches: the PC1 sheet and false patches' values ────────────────


def proposals(store: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """A cell's ``controlled_evolution.json`` proposals by id."""

    return {str(item.get("id")): item for item in store.get("proposals") or () if item.get("id")}


def applied_patches(timeline: world.Timeline, skills: Mapping[str, Mapping[str, Any]],
                    operations: Sequence[Mapping[str, Any]], store: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every applied patch from a proposal, with its proposal's diff and Design A's true/false (``patch_metrics``)."""

    scored = scorer.patch_metrics(timeline, skills, operations)["patches"]
    events = [item for item in operations if item.get("event") == "patch"
              and str(item.get("cause") or "").startswith("proposal:")]
    found = []
    by_id = proposals(store)
    for event, patch in zip(events, scored):
        proposal_id = str(event["cause"]).removeprefix("proposal:")
        proposal = by_id.get(proposal_id) or {}
        found.append({**patch, "proposal_id": proposal_id, "at": event.get("at"), "title": proposal.get("title"),
                      "diff": str((proposal.get("preview") or {}).get("diff") or ""),
                      "updated_instructions": str((proposal.get("payload") or {}).get("updated_instructions") or "")})
    return found


def _value(timeline: world.Timeline, procedure: str | None, day: int) -> dict[str, Any]:
    if not procedure:
        return {}
    shift = timeline.change_of(procedure)
    edit = timeline.edit_of(procedure)
    return {"kind": timeline.procedure(procedure).kind, "value_that_day": timeline.value(procedure, day),
            "change": shift.to_dict() if shift else None, "edit": edit.to_dict() if edit else None}


def pc1_rows(cell: str, arm: str, person: str, timeline: world.Timeline,
             patches: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Rubric PC1's sheet rows for one R or A cell: what the reader classifies from, and empty class fields. No later
    run is in it."""

    rows = []
    for patch in patches:
        rows.append({"cell": cell, "arm": arm, "person": person, "procedure": patch.get("procedure"),
                     "skill": patch.get("skill"), "patch_day": patch.get("day"), "proposal_id": patch["proposal_id"],
                     "title": patch.get("title"), "diff": patch.get("diff"),
                     "timeline": _value(timeline, patch.get("procedure"), int(patch.get("day") or 0)),
                     "pc1_class": "", "other_content_changed": None, "reader_note": ""})
    return rows


def pc1_sheet(rows: Iterable[Mapping[str, Any]]) -> str:
    """The sheet as one stable JSON text (sorted rows and keys, so the same patches give the same file)."""

    ordered = sorted(rows, key=lambda row: (row["cell"], int(row["patch_day"] or 0), row["proposal_id"]))
    data = {"format": PC1_FORMAT, "version": 1,
            "classes": ["reverts_person_edit", "correct", "wrong_value", "benign_rewording"],
            "note": "Rubric PC1 (PREREG-STALE-RECALL §6): one reader fills pc1_class (the first class that fits, in "
                    "this order) and other_content_changed from each row's diff and timeline, without later runs.",
            "patches": ordered}
    return json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False, default=str) + "\n"


def _added_values(diff: str) -> set[str]:
    from row_bot.stale_skills import links

    lines = str(diff or "").splitlines()
    added = "\n".join(line[1:] for line in lines if line.startswith("+") and not line.startswith("+++"))
    removed = "\n".join(line[1:] for line in lines if line.startswith("-") and not line.startswith("---"))
    return set(links.value_tokens(added)) - set(links.value_tokens(removed))


def _acting_text(action: Mapping[str, Any] | None) -> str:
    if not action:
        return ""
    return " ".join(str(action.get(key) or "") for key in ("to", "subject", "body", "start", "end"))


def false_patch_values_used(patches: Iterable[Mapping[str, Any]],
                            runs: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Every later run of a false patch's procedure whose first acting step states a value that patch added."""

    from row_bot.stale_skills import links

    runs = list(runs)
    found = []
    for patch in patches:
        if patch.get("true") or not patch.get("procedure"):
            continue
        values = _added_values(patch.get("diff") or "")
        if not values:
            continue
        for run in runs:
            if run.get("procedure") != patch["procedure"] or int(run.get("day") or 0) <= int(patch.get("day") or 0):
                continue
            used = values & set(links.value_tokens(_acting_text(run.get("acting"))))
            if used:
                found.append({"procedure": patch["procedure"], "patch_day": patch.get("day"), "run": run.get("run"),
                              "run_day": run.get("day"), "values": sorted(used)})
    return found


# ── Tokens by simulated day, night and role ─────────────────────────────────


def token_split(marks: Sequence[Mapping[str, Any]],
                rows: Iterable[tuple[float, str, str, int]]) -> dict[str, Any]:
    """The ledger's cloud rows ``(real time, purpose, provider, tokens)`` by part (before day 1, a simulated day, a
    night) and role, between the run's token marks; the simulated person's tokens from the marks' totals."""

    day_start: dict[int, float] = {}
    night_start: dict[int, float] = {}
    night_end: dict[int, float] = {}
    sim: dict[tuple[str, int], tuple[int, int]] = {}
    for mark in marks:
        day, at = int(mark["day"]), float(mark["at"])
        if mark["what"] == "day_start":
            day_start.setdefault(day, at)
            sim.setdefault(("day_from", day), (int(mark["sim"]), 0))
        elif mark["what"] == "night_start":
            night_start.setdefault(day, at)
            sim.setdefault(("night_from", day), (int(mark["sim"]), 0))
        elif mark["what"] == "night_end":
            night_end[day] = at  # a night resumed after a stop ends at its last mark
            sim[("night_to", day)] = (int(mark["sim"]), 0)
    spans = sorted([(at, "day") for at in day_start.values()] + [(at, "night") for at in night_start.values()]
                   + [(at, "between_days") for at in night_end.values()])
    parts: dict[str, dict[str, int]] = {"before_day_1": {}, "day": {}, "night": {}, "between_days": {}}

    def part_at(moment: float) -> str:
        current = "before_day_1"
        for at, part in spans:
            if moment < at:
                break
            current = part
        return current

    for created, purpose, provider, tokens in rows:
        if str(provider).startswith(LOCAL_PROVIDERS):
            continue
        part = part_at(float(created))
        role = role_of(purpose)
        parts[part][role] = parts[part].get(role, 0) + int(tokens)
    person = {"day": 0, "night": 0}
    for day in day_start:
        if ("night_from", day) in sim:
            person["day"] += sim[("night_from", day)][0] - sim[("day_from", day)][0]
    for day in night_start:
        if ("night_to", day) in sim:
            person["night"] += sim[("night_to", day)][0] - sim[("night_from", day)][0]
    parts["day"]["simulated_person"] = person["day"]
    parts["night"]["simulated_person"] = person["night"]
    days = len(day_start)
    nights = len(night_end)
    return {"parts": {key: value for key, value in parts.items() if value or key in ("day", "night")},
            "days": days, "nights": nights,
            "per_day": {role: round(value / days) for role, value in parts["day"].items()} if days else {},
            "per_night": {role: round(value / nights) for role, value in parts["night"].items()} if nights else {},
            "reconciliation": "inside Dream (the ledger's dream purpose): not separated"}


def add_splits(found: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Cells' :func:`token_split` results added up (one arm)."""

    total: dict[str, Any] = {"parts": {}, "days": 0, "nights": 0}
    for item in found:
        total["days"] += item["days"]
        total["nights"] += item["nights"]
        for part, roles in item["parts"].items():
            mine = total["parts"].setdefault(part, {})
            for role, value in roles.items():
                mine[role] = mine.get(role, 0) + value
    for key, part, count in (("per_day", "day", total["days"]), ("per_night", "night", total["nights"])):
        total[key] = {role: round(value / count) for role, value in total["parts"].get(part, {}).items()} if count \
            else {}
    total["reconciliation"] = "inside Dream (the ledger's dream purpose): not separated"
    return total


def usage_rows(data_folder: Any) -> list[tuple[float, str, str, int]]:
    """A cell's usage ledger rows (real time, purpose, provider, input + output tokens), read only."""

    import sqlite3
    from contextlib import closing
    from pathlib import Path

    path = Path(data_folder) / "usage.db"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5)) as connection:
        found = connection.execute("SELECT created_at, purpose, provider, COALESCE(input_tokens,0) + "
                                   "COALESCE(output_tokens,0) FROM model_usage").fetchall()
    return [(float(at), str(purpose), str(provider), int(tokens)) for at, purpose, provider, tokens in found]


# ── Arm M's note ─────────────────────────────────────────────────────────────


def note_size(operations: Iterable[Mapping[str, Any]], tokens: int) -> dict[str, Any]:
    """How often arm M's note was shown and its characters (exact); its token share only as a labelled lower bound."""

    showings = [item for item in operations if item.get("event") == "linked_note"]
    characters = 0
    for item in showings:
        lines = [f'Memories linked to the skill "{item.get("skill")}", as they stand now:']
        lines += [f"- {memory.get('subject')}: {memory.get('text')}" for memory in item.get("memories") or ()]
        characters += len("\n".join(lines))
    bound = characters // 4
    return {"showings": len(showings), "characters": characters,
            "token_share_lower_bound": (bound / tokens) if tokens else None,
            "token_share": "not measured: the ledger counts whole calls, and a note in the turn context is sent "
                           "again with each later call of its turn; the lower bound counts characters / 4 once a "
                           "showing (the heading uses the skill's id, not its display name)"}


# ── The cells' records and the rule check ────────────────────────────────────


def cell_record(name: str, state: Mapping[str, Any]) -> dict[str, Any]:
    arm = state.get("arm") or {}
    return {"cell": name, "model": state.get("model"), "main_ref": arm.get("main_ref"), "phrasing": arm.get("phrasing"),
            "learning": arm.get("learning"), "starts": len(state.get("started") or ()),
            "redone": len(state.get("redone") or ()), "limit_errors": len(state.get("limit_errors") or ()),
            "builds": [item.get("build") for item in state.get("builds") or ()]}


def check_records(cells: Sequence[tuple[Any, Mapping[str, Any], Sequence[Mapping[str, Any]], world.Timeline]], *,
                  seed: int, learning: str, settings: Mapping[str, Mapping[str, Any]]) -> dict[str, list[str]]:
    """§8's check: each rule the cells' records can show, listed when a cell doesn't follow it (``cells``: (cell,
    state, operations, the timeline its cell must run), ``settings``: the product setting each arm must run)."""

    broken: list[str] = []
    events: list[str] = []
    builds = {item.get("build") for _cell, state, _ops, _timeline in cells for item in state.get("builds") or ()}
    if len(builds) > 1:
        broken.append(f"the cells ran {len(builds)} builds, not one pinned build: {sorted(map(str, builds))}")
    models = {state.get("model") for _cell, state, _ops, _timeline in cells}
    if len(models) > 1:
        events.append(f"the cells ran {len(models)} main-model versions: {sorted(map(str, models))}")
    for cell, state, operations, timeline in cells:
        arm = state.get("arm") or {}
        name = cell.name

        def expect(ok: bool, text: str) -> None:
            if not ok:
                broken.append(f"{name}: {text}")

        expect(arm.get("arm") == cell.arm, f"ran arm {arm.get('arm')}, not {cell.arm}")
        expect(arm.get("setting") == settings.get(cell.arm), f"ran the product setting {arm.get('setting')}")
        expect(int(arm.get("seed") or 0) == seed, f"world seed {arm.get('seed')}, not {seed}")
        expect(arm.get("timeline") == timeline.fingerprint(), "its world differs from the study's (fingerprint)")
        expect(arm.get("phrasing") == timeline.phrasing, f"wording {arm.get('phrasing')}, not {timeline.phrasing}")
        expect(arm.get("learning", "on") == learning, f"Learning (preview) {arm.get('learning', 'on')}, not {learning}")
        expect(not arm.get("smoke"), "ran the smoke world")
        expect(bool(arm.get("simulated_date")), "the turn context did not say the simulated date")
        expect(arm.get("lane") == "main", f"ran the {arm.get('lane')} lane, not the main model")
        expect(sum(1 for night in (state.get("nights") or {}).values() if night.get("done")) == world.DAYS,
               "did not finish every simulated night")
        events_here = {item.get("event") for item in operations}
        expect("date_note" not in events_here, "the product wrote a date note (arm D is not run)")
        if cell.arm != "M":
            expect("linked_note" not in events_here, "a linked note outside arm M")
        if cell.arm in ("N", "M"):
            expect("patch_candidate" not in events_here, "a reconciliation candidate outside arms R and A")
            expect(not state.get("approvals"), "approvals outside arms R and A")
        if learning == "off":
            expect((state.get("past") or {}).get("learning") == "off", "the past went through Learning's import")
        if state.get("limit_errors"):
            events.append(f"{name}: {len(state['limit_errors'])} usage or rate-limit errors (waited and resumed)")
        if state.get("redone"):
            events.append(f"{name}: {len(state['redone'])} steps redone after a stop")
    people = {cell.person: timeline for cell, _state, _ops, timeline in cells}
    for person, timeline in sorted(people.items()):
        rule = report.rule_check(timeline)
        if not (rule["count"] == world.CHANGES_PER_PERSON and rule["in_range"] and rule["min_gap"] >= world.CHANGE_GAP
                and rule["kinds"] == sorted(world.KINDS)):
            broken.append(f"{person}: the world breaks Design A's change rule ({rule})")
        if len(timeline.edits) != world.EDITS_PER_PERSON:
            broken.append(f"{person}: {len(timeline.edits)} newer-skill events, not {world.EDITS_PER_PERSON}")
    return {"not_followed": broken, "events": events}


__all__ = ["PC1_FORMAT", "ROLES", "add_splits", "applied_patches", "cell_record", "check_records", "detector",
           "false_patch_values_used", "never_passed_twice", "note_size", "pc1_rows", "pc1_sheet", "pooled_detector",
           "proposals", "role_of", "token_split", "usage_rows"]
