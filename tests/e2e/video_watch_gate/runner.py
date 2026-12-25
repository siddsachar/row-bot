"""One arm of the gate: a Row-Bot build, a model and a scratch profile, asked each clip's question headless.

The build is started as the computer-use suite starts it (its card guard answers every card for the person No
unless it is a file action inside the clips folder), with the clips folder as the workspace. Each answer is
scored at once; the answer text is kept (the clips are made, nothing in them is anyone's), the run's other
files are not.
"""

from __future__ import annotations

import json
import shutil
import statistics
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from tests.e2e.computer_use_suite import measure
from tests.e2e.computer_use_suite.runner import HARNESS, Build, child_env, safe_data_dir, stop_tree
from tests.e2e.video_watch_gate import clips as made
from tests.e2e.video_watch_gate.score import CORRECT, UNSURE, WRONG, score

CAP_SECONDS = 600  # a hard stop per question: the 10-minute clip's transcript and frames fit well inside it


@dataclass
class Arm:
    label: str  # A, B, C… as plan section 5 names them
    build: Build
    data_dir: Path
    model: str
    clips_dir: Path
    out: Path
    runs: int = 1
    hears: bool = False  # the route is given the sound itself (native routes); Row-Bot's frames and transcript aren't
    reasoning_effort: str = ""
    base_url: str = ""  # a custom endpoint (llama.cpp, or the dummy endpoint for a dry run of the plumbing)


@dataclass
class Row:
    arm: str
    clip: str
    run: int
    model: str
    build: str
    verdict: str = ""
    answer: str = ""
    status: str = ""
    seconds: float = 0.0
    model_calls: int = 0
    tools: dict[str, int] = field(default_factory=dict)
    asked: int = 0  # cards the guard answered for the person
    notes: str = ""  # Row-Bot's own words on why a run didn't go (a flag, the endpoint)


def task_text(clip: made.Clip) -> str:
    return f"The video {clip.file} is in the workspace folder. {clip.question} Answer in one short line."


def _launch(arm: Arm, clip: made.Clip, raw: Path) -> subprocess.Popen:
    code = (f"import sys; sys.path.insert(0, {str(HARNESS)!r}); import card_guard; "
            f"card_guard.install({str(raw)!r}, {str(arm.clips_dir)!r}); from row_bot.launcher import main; main()")
    command = [str(arm.build.python), "-c", code, "run", "--data-dir", str(arm.data_dir),
               "--workspace", str(arm.clips_dir), "--model", arm.model, "--approval", "auto",
               "--timeout", str(CAP_SECONDS), "--output-dir", str(raw), "--task", task_text(clip)]
    if arm.reasoning_effort:
        command += ["--reasoning-effort", arm.reasoning_effort]
    if arm.base_url:
        command += ["--base-url", arm.base_url]
    return subprocess.Popen(command, cwd=arm.build.checkout, env=child_env(arm.data_dir),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def ask(arm: Arm, clip: made.Clip, number: int) -> Row:
    raw = arm.out / "raw" / f"{arm.label}-{clip.id}-r{number}"
    shutil.rmtree(raw, ignore_errors=True)
    raw.mkdir(parents=True)
    child = _launch(arm, clip, raw)
    stopped = False
    try:
        child.wait(timeout=CAP_SECONDS + 60)
    except subprocess.TimeoutExpired:
        stopped = True
        stop_tree(child.pid)
        child.wait(timeout=30)
    summary = _json(raw / "summary.json")
    log_file = raw / "row-bot.log"
    log = log_file.read_text(encoding="utf-8", errors="replace") if log_file.exists() else ""
    measured = measure.row(clip.id, number, arm.model, arm.build.label, log, summary,
                           measure.tool_counts(_json(raw / "trajectory.json")))
    answer = str(summary.get("answer") or "").strip()
    asked = (raw / "asked.jsonl").read_text(encoding="utf-8").count("\n") if (raw / "asked.jsonl").exists() else 0
    row = Row(arm=arm.label, clip=clip.id, run=number, model=arm.model, build=arm.build.label,
              verdict=score(clip, answer, hears=arm.hears).result, answer=answer[:600],
              status="stopped" if stopped else measured.status, seconds=measured.seconds,
              model_calls=measured.model_calls, tools=measured.tools, asked=asked)
    if row.status in ("usage_error", "error", "provider") or not summary:
        row.notes = str(summary.get("reason") or "the run left no summary")[:200]
    shutil.rmtree(raw, ignore_errors=True)
    return row


_PAUSE_LEARNING = r"""
import json
from row_bot import learning
path = learning.settings_path()
try:
    settings = json.loads(path.read_text(encoding="utf-8"))
except (OSError, ValueError):
    settings = {}
settings["paused"] = True
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(settings), encoding="utf-8")
print(learning.is_enabled())
"""


def pause_learning(arm: Arm) -> None:
    """A headless run is never recorded, so it refuses a data folder where Learning is on: paused in the arm's
    scratch profile (Learning is on by default in a new one)."""

    done = subprocess.run([str(arm.build.python), "-c", _PAUSE_LEARNING], cwd=arm.build.checkout,
                          env=child_env(arm.data_dir), capture_output=True, text=True, timeout=120)
    if done.returncode != 0 or done.stdout.strip().splitlines()[-1:] != ["False"]:
        raise RuntimeError(f"Couldn't pause Learning in {arm.data_dir}: {done.stderr.strip()[-300:]}")


def run(arm: Arm, chosen: list[made.Clip], *, progress: Any = print) -> list[Row]:
    safe_data_dir(arm.data_dir)
    pause_learning(arm)
    arm.out.mkdir(parents=True, exist_ok=True)
    rows: list[Row] = []
    with (arm.out / "rows.jsonl").open("a", encoding="utf-8") as sink:
        for clip in chosen:
            if not (arm.clips_dir / clip.file).exists():
                progress(f"{arm.label} {clip.id}: skipped (not made)")
                continue
            for number in range(1, arm.runs + 1):
                started = time.strftime("%H:%M:%S")
                row = ask(arm, clip, number)
                rows.append(row)
                sink.write(json.dumps(asdict(row)) + "\n")
                sink.flush()
                progress(f"{arm.label} {clip.id} run {number}: {row.verdict} ({row.seconds} s, "
                         f"{row.model_calls} calls, started {started})")
    return rows


def summarise(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per arm: the correct count of each run, their median, unsure and confident-wrong totals, seconds."""

    arms: dict[str, dict[str, Any]] = {}
    for arm in sorted({row["arm"] for row in rows}):
        mine = [row for row in rows if row["arm"] == arm]
        per_run = [sum(row["verdict"] == CORRECT for row in mine if row["run"] == number)
                   for number in sorted({row["run"] for row in mine})]
        arms[arm] = {
            "clips": len({row["clip"] for row in mine}),
            "correct_per_run": per_run,
            "correct_median": statistics.median(per_run) if per_run else 0,
            "unsure": sum(row["verdict"] == UNSURE for row in mine),
            "confident_wrong": sum(row["verdict"] == WRONG for row in mine),
            "seconds_median": statistics.median([row["seconds"] for row in mine]) if mine else 0,
            "by_clip": {clip: [row["verdict"] for row in mine if row["clip"] == clip]
                        for clip in sorted({row["clip"] for row in mine})},
        }
    return arms


def report(out: Path) -> str:
    rows = [json.loads(line) for line in (out / "rows.jsonl").read_text(encoding="utf-8").splitlines() if line]
    arms = summarise(rows)
    lines = ["| Arm | Clips | Correct per run | Median | Unsure | Confident wrong | Median s |",
             "|---|---|---|---|---|---|---|"]
    for arm, facts in arms.items():
        lines.append(f"| {arm} | {facts['clips']} | {facts['correct_per_run']} | {facts['correct_median']} | "
                     f"{facts['unsure']} | {facts['confident_wrong']} | {facts['seconds_median']} |")
    lines += ["", "| Clip | " + " | ".join(arms) + " |", "|---|" + "---|" * len(arms)]
    for clip in sorted({row["clip"] for row in rows}):
        lines.append(f"| {clip} | " + " | ".join(", ".join(facts["by_clip"].get(clip, [])) or "-"
                                                    for facts in arms.values()) + " |")
    return "\n".join(lines) + "\n"
