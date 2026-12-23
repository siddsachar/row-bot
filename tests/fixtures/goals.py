"""Goal-turn harness: the goals module on a test data folder, Keep going's steps, and a scripted verifier.

    goals = goal_modules(tmp_path, reload_for_data_dir)
    goal = goals.start_goal("thread", "Draft the launch post")
    step(goals, "thread", 1, progress="Outlined the post.")
    judge(goals, "thread", 2, progress="blocked", reason="Needs the launch date.")

A ``step`` records what it did (or nothing) and ends; no model judges it (5.6 K2). ``judge`` is Row-Bot saying
the goal is done: the verifier then judges once, returning the given verdict fields, so no model is called.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest


def goal_modules(tmp_path: Path, reload_for_data_dir) -> Any:
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    _tasks, _runs, goals = reload_for_data_dir(data_dir, "row_bot.tasks", "row_bot.agent_runs", "row_bot.goals")
    return goals


def _no_verifier(*_args: Any) -> Any:
    pytest.fail("no model judges a Keep going step")


def step(goals: Any, thread: str, turn: int, *, progress: str = "", evidence: list[str] | None = None) -> Any:
    if progress or evidence:
        goals.update_goal_progress(thread_id=thread, progress=progress, evidence=evidence or [])
    return goals.after_turn(thread_id=thread, turn_id=f"turn-{turn}", verifier=_no_verifier)


def judge(goals: Any, thread: str, turn: int, *, assistant_text: str = "", **verdict: Any) -> Any:
    goals.update_goal_progress(thread_id=thread, status="completed", progress=f"Says it's done ({turn}).")
    return goals.after_turn(
        thread_id=thread,
        turn_id=f"turn-{turn}",
        assistant_text=assistant_text,
        verifier=lambda _goal, _context: verdict,
    )
