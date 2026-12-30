"""One timing row per task run (S1c), from WP0's step lines in the run's log and the run's summary.

Kinds, counts and milliseconds only: the row never holds a title, typed text, a path or an answer.
"""

from __future__ import annotations

import re
import statistics
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3}) ")
_STEP = re.compile(r"computer step (?P<n>\d+): (?P<action>\S+) (?P<outcome>\S+) in (?P<ms>\d+) ms(?:; (?P<rest>.*))?$")
_PHASE = re.compile(r"^(?P<name>[a-z_]+) (?:(?P<times>\d+)×)?(?P<ms>\d+)$")
# Phases that wait for the person, not for Row-Bot or the model: left out of a task's seconds (program section 5).
PERSON_PHASES = frozenset({"person"})


@dataclass
class Step:
    number: int
    action: str
    outcome: str
    ms: int
    phases: dict[str, int] = field(default_factory=dict)
    controls: int | None = None


@dataclass
class Row:
    task: str
    run: int
    model: str
    build: str
    verdict: str = ""
    reason: str = ""
    status: str = ""  # the run's own: done, refused, budget, error, provider, stopped (the runner's hard stop)
    model_calls: int = 0  # the main model's calls (not the reviewer's)
    reviewer_calls: int = 0
    steps: int = 0
    steps_not_ok: int = 0
    actions_per_call: float = 0.0  # computer steps per main model call
    seconds: float = 0.0  # first model call to the run's end, less the person's time
    model_ms: int = 0  # seconds less the computer steps (model calls and everything else Row-Bot did)
    tool_ms: int = 0  # the computer steps, less the person's time inside them
    person_ms: int = 0
    click_ms_median: int | None = None  # Cua's own click (the "click" phase), median per click
    settle_ms: int = 0
    tree_ms: int = 0  # get_window_state
    window_list_ms: int = 0  # list_windows
    input_tokens_per_call: int = 0
    tools: dict[str, int] = field(default_factory=dict)  # tool name → calls (names only)
    in_budget: bool | None = None
    notes: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_steps(log: str) -> list[Step]:
    steps = []
    for line in log.splitlines():
        match = _STEP.search(line)
        if match is None:
            continue
        step = Step(int(match["n"]), match["action"], match["outcome"], int(match["ms"]))
        for part in (match["rest"] or "").split(", "):
            part = part.strip()
            if part.endswith(" controls") and ";" not in part:
                continue
            if "; " in part:  # "picture 40; 87 controls"
                part, _, count = part.partition("; ")
                if count.endswith(" controls"):
                    step.controls = int(count.split()[0])
            phase = _PHASE.match(part)
            if phase:
                step.phases[phase["name"]] = step.phases.get(phase["name"], 0) + int(phase["ms"])
        steps.append(step)
    return steps


def _clicks(log: str) -> list[float]:
    """Each click's own Cua time: a step's click phase divided by its count."""

    values = []
    for line in log.splitlines():
        match = _STEP.search(line)
        if match is None:
            continue
        for part in (match["rest"] or "").split(", "):
            phase = _PHASE.match(part.split("; ")[0].strip())
            if phase and phase["name"] == "click":
                times = int(phase["times"] or 1)
                values.extend([int(phase["ms"]) / times] * times)
    return values


def _stamp(line: str) -> datetime | None:
    match = _STAMP.match(line)
    return datetime.strptime(f"{match[1]}.{match[2]}", "%Y-%m-%d %H:%M:%S.%f") if match else None


def active_seconds(log: str) -> float:
    """From the run's first model call (its "runtime decision" line) to its last log line."""

    lines = log.splitlines()
    start = next((_stamp(line) for line in lines if "runtime decision" in line and _stamp(line)), None)
    if start is None:
        start = next((_stamp(line) for line in lines if _stamp(line)), None)
    end = next((_stamp(line) for line in reversed(lines) if _stamp(line)), None)
    if start is None or end is None:
        return 0.0
    return max(0.0, (end - start).total_seconds())


def row(task: str, run: int, model: str, build: str, log: str, summary: dict[str, Any],
        tools: dict[str, int] | None = None) -> Row:
    steps = parse_steps(log)
    person = sum(ms for step in steps for name, ms in step.phases.items() if name in PERSON_PHASES)
    tool = sum(step.ms for step in steps) - person
    usage = summary.get("usage") if isinstance(summary.get("usage"), dict) else {}
    purposes = {str(item.get("purpose")): item for item in usage.get("by_purpose") or [] if isinstance(item, dict)}
    main = purposes.get("main", {})
    calls = int(main.get("calls") or usage.get("calls") or 0)
    seconds = max(0.0, active_seconds(log) - person / 1000)
    clicks = _clicks(log)
    phase_total = lambda name: sum(step.phases.get(name, 0) for step in steps)  # noqa: E731
    return Row(
        task=task, run=run, model=model, build=build, status=str(summary.get("status") or ""),
        model_calls=calls, reviewer_calls=int(purposes.get("approval_review", {}).get("calls") or 0),
        steps=len(steps), steps_not_ok=sum(step.outcome != "ok" for step in steps),
        actions_per_call=round(len(steps) / calls, 2) if calls else 0.0,
        seconds=round(seconds, 1), tool_ms=tool, person_ms=person,
        model_ms=max(0, round(seconds * 1000) - tool),
        click_ms_median=round(statistics.median(clicks)) if clicks else None,
        settle_ms=phase_total("settle"), tree_ms=phase_total("get_window_state"),
        window_list_ms=phase_total("list_windows"),
        input_tokens_per_call=round(int(main.get("input_tokens") or usage.get("input_tokens") or 0) / calls)
        if calls else 0,
        tools=dict(tools or {}),
    )


def step_lines(log: str) -> list[str]:
    """The run's WP0 lines alone (kinds and milliseconds), kept after the rest of the run's files are removed."""

    return [line for line in log.splitlines() if "computer step " in line or "computer session ended" in line]


def tool_counts(trajectory: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for step in trajectory.get("steps") or []:
        for call in step.get("tool_calls") or []:
            name = str(call.get("function_name") or "")
            if name:
                counts[name] = counts.get(name, 0) + 1
    return counts
