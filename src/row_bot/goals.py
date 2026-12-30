"""Durable thread-scoped Goal Mode state and continuation decisions."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

from row_bot.agent_runs import (
    append_agent_event,
    create_agent_run,
    ensure_agent_run_schema,
    finish_agent_run,
    get_agent_run,
    update_agent_status,
)

logger = logging.getLogger(__name__)

GOAL_ACTIVE_STATUSES = {"active", "waiting_approval"}
GOAL_VISIBLE_STATUSES = {
    "active",
    "paused",
    "waiting_approval",
    "blocked",
    "completed",
}
GOAL_TERMINAL_STATUSES = {"completed", "cleared", "blocked"}
GOAL_CONTROL_TOKENS = {"pause", "resume", "clear", "done", "status", "show"}
GOAL_VERDICTS = {"continue", "complete", "blocked", "needs_user", "paused"}
GOAL_PROGRESS = {"progress", "no_progress", "done", "blocked"}
# Keep going hands back after this many steps in a row that recorded no progress, or when the same
# step failed this many times in a row (B244; 5.6 K2: 3, and judged without a model call).
GOAL_NO_PROGRESS_PAUSE = 3
GOAL_SAME_FAILURE_PAUSE = 3
# A goal pauses when the verifier (run once, when Row-Bot says it's done without a check) failed this many
# times in a row, rather than finishing unchecked; a verifier that works resets the count (D4).
GOAL_VERIFIER_FAILURE_PAUSE = 2
# Each child Agent result the verifier reads is shortened to this many characters.
_CHILD_RESULT_CHARS_FOR_VERIFIER = 1_500
_GOAL_STATUS_ORDER = ("active", "waiting_approval", "paused", "blocked", "completed", "cleared")
# "/goal Ship the docs check: npm run build": the person's check, after the objective (B3).
CHECK_MARKER = re.compile(r"(?:^|\s)check:\s*", re.IGNORECASE)


class GoalError(ValueError):
    """Raised when a Goal Mode request is invalid."""


@dataclass(frozen=True)
class GoalContinuationDecision:
    """Result of post-turn goal evaluation."""

    goal: dict[str, Any] | None
    should_continue: bool
    continuation_prompt: str = ""
    reason: str = ""
    status: str = ""


GoalVerifier = Callable[[dict[str, Any], dict[str, Any]], Mapping[str, Any]]


def _now() -> str:
    from datetime import datetime

    return datetime.now().isoformat()


def turn_words(goal: Mapping[str, Any]) -> str:
    """"7 of 30" with a limit, "7" without."""
    used = int(goal.get("turns_used") or 0)
    limit = int(goal.get("max_turns") or 0)
    return f"{used} of {limit}" if limit else str(used)


def _get_conn() -> sqlite3.Connection:
    from row_bot.tasks import _get_conn as _tasks_conn

    return _tasks_conn()


def _json_text(value: Any, *, list_ok: bool = False) -> str:
    if value is None or value == "":
        value = [] if list_ok else {}
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise GoalError("Goal JSON fields must contain valid JSON.") from exc
        value = parsed
    if list_ok:
        if not isinstance(value, list):
            value = [value]
    elif not isinstance(value, dict):
        raise GoalError("Goal JSON object field must be an object.")
    return json.dumps(value, sort_keys=True)


def _parse_json(value: Any, *, list_ok: bool = False) -> Any:
    if value is None or value == "":
        return [] if list_ok else {}
    if isinstance(value, (dict, list)):
        return json.loads(json.dumps(value))
    try:
        parsed = json.loads(str(value))
    except Exception:
        return [] if list_ok else {}
    if list_ok:
        return parsed if isinstance(parsed, list) else []
    return parsed if isinstance(parsed, dict) else {}


def _normalize_status(status: str, *, default: str = "active") -> str:
    value = str(status or default).strip().lower()
    aliases = {
        "running": "active",
        "in_progress": "active",
        "continue": "active",
        "needs_user": "blocked",
        "done": "completed",
        "complete": "completed",
        "cancelled": "cleared",
        "canceled": "cleared",
    }
    value = aliases.get(value, value)
    if value not in {"active", "paused", "waiting_approval", "blocked", "completed", "cleared"}:
        raise GoalError(f"Invalid goal status: {status}")
    return value


def _normalize_verdict(verdict: str, *, default: str = "continue") -> str:
    value = str(verdict or default).strip().lower()
    aliases = {
        "active": "continue",
        "running": "continue",
        "in_progress": "continue",
        "completed": "complete",
        "done": "complete",
        "waiting_user": "needs_user",
        "waiting_approval": "paused",
    }
    value = aliases.get(value, value)
    return value if value in GOAL_VERDICTS else default


def _judgement(result: Mapping[str, Any]) -> tuple[str, str, str, str]:
    """``(verdict, progress, reason, failing_step)`` from one verifier answer.

    The verifier judges each turn as progress, no progress, done or blocked
    (B244); an answer with only a verdict counts as progress.
    """
    verdict = _normalize_verdict(str(result.get("verdict") or "continue"))
    if verdict == "paused":
        # A verifier that would pause is waiting on the person: that is "Needs you", never a quiet pause (B316).
        verdict = "needs_user"
    progress = str(result.get("progress") or "").strip().lower().replace(" ", "_")
    progress = {"no": "no_progress", "none": "no_progress", "stalled": "no_progress",
                "complete": "done", "completed": "done"}.get(progress, progress)
    if progress == "done":
        verdict = "complete"
    elif progress == "blocked":
        verdict = "blocked"
    elif progress not in GOAL_PROGRESS:
        progress = {"complete": "done", "blocked": "blocked", "needs_user": "blocked"}.get(verdict, "progress")
    reason = " ".join(str(result.get("reason") or "").split())
    failing_step = " ".join(str(result.get("failing_step") or "").split())[:200]
    return verdict, progress, reason, failing_step


_LIMIT_MARKERS = ("rate limit", "rate_limit", "usage limit", "rate/usage limit", "quota",
                  "too many requests", "429")
_LIMIT_WAIT = re.compile(
    r"(?:try again|retry|resets?)\s+(?:in|after)\s+"
    r"((?:\d+(?:\.\d+)?\s*(?:milliseconds?|ms|seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)"
    r"(?![a-z])\s*)+)",
    re.IGNORECASE,
)
_LIMIT_PART = re.compile(
    r"(\d+(?:\.\d+)?)\s*(milliseconds?|ms|seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)(?![a-z])",
    re.IGNORECASE,
)


def provider_limit_wait(error_text: str) -> float | None:
    """Seconds until a provider's rate or usage limit resets, from its error.

    ``None`` when the error is not a limit, ``0.0`` when it is one but the
    provider did not say when it resets (B244).
    """
    text = str(error_text or "")
    lowered = text.lower()
    if not any(marker in lowered for marker in _LIMIT_MARKERS):
        return None
    match = _LIMIT_WAIT.search(text)
    if not match:
        return 0.0
    seconds = 0.0
    for amount, unit in _LIMIT_PART.findall(match.group(1)):
        unit = unit.lower()
        scale = (0.001 if unit.startswith("ms") or unit.startswith("milli")
                 else 3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1)
        seconds += float(amount) * scale
    return seconds


def _stall_reason(goal: Mapping[str, Any], reason: str) -> str:
    """Why the goal should stop for the person, if it stalled (B244)."""
    stalled = int(goal.get("no_progress_count") or 0)
    if stalled >= GOAL_NO_PROGRESS_PAUSE:
        return stuck_line(f"no progress in the last {stalled} steps" + (f" ({reason})." if reason else "."))
    failures = int(goal.get("failing_step_count") or 0)
    if failures >= GOAL_SAME_FAILURE_PAUSE:
        return stuck_line(f"the same step failed {failures} times: {goal.get('failing_step')}.")
    return ""


def _coerce_list(value: Any) -> list[Any]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass
        return [stripped]
    return [value]


def _merge_entries(existing: list[Any], new_items: list[Any], *, limit: int = 25) -> list[Any]:
    merged = list(existing or [])
    seen = {json.dumps(item, sort_keys=True, default=str) for item in merged}
    for item in new_items:
        key = json.dumps(item, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged[-limit:]


def _goal_from_row(row: sqlite3.Row | Mapping[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    for field in ("evidence_json", "subgoals_json", "blockers_json", "attachment_refs_json"):
        data[field] = _parse_json(data.get(field), list_ok=True)
    for field in ("check_approval", "check_result_json"):
        data[field] = _parse_json(data.get(field))
    for field in ("done_means", "check_command", "check_workspace_id", "check_state"):
        data[field] = str(data.get(field) or "")
    for field in (
        "turns_used",
        "max_turns",
        "token_budget",
        "tokens_used",
        "blocker_count",
        "verifier_failures",
        "no_progress_count",
        "failing_step_count",
        "max_minutes",
        "token_window_start",
        "done_claimed",
    ):
        try:
            data[field] = int(data.get(field) or 0)
        except (TypeError, ValueError):
            data[field] = 0
    return data


def _ensure_goal_schema() -> None:
    ensure_agent_run_schema()
    conn = _get_conn()
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS goal_turn_claims (goal_id TEXT NOT NULL, turn_id TEXT NOT NULL, PRIMARY KEY(goal_id,turn_id))")
        conn.commit()
    finally:
        conn.close()


def get_goal(goal_id: str) -> dict[str, Any] | None:
    _ensure_goal_schema()
    conn = _get_conn()
    try:
        row = conn.execute("SELECT * FROM thread_goals WHERE id = ?", (str(goal_id),)).fetchone()
        return _goal_from_row(row)
    finally:
        conn.close()


def get_current_goal(thread_id: str, *, include_terminal: bool = False) -> dict[str, Any] | None:
    _ensure_goal_schema()
    status_set = GOAL_VISIBLE_STATUSES if include_terminal else (GOAL_VISIBLE_STATUSES - GOAL_TERMINAL_STATUSES)
    statuses = tuple(status for status in _GOAL_STATUS_ORDER if status in status_set)
    return _get_current_goal_for_statuses(thread_id, statuses)


def _get_current_goal_for_statuses(thread_id: str, statuses: tuple[str, ...]) -> dict[str, Any] | None:
    """The thread's newest goal, when it has one of these statuses. An older one never stands in for it: after
    Stop, the run that finished before it would read as this one's result."""
    conn = _get_conn()
    try:
        goal = _newest_goal(conn, thread_id)
    finally:
        conn.close()
    return goal if goal and goal["status"] in statuses else None


def _newest_goal(conn: sqlite3.Connection, thread_id: str) -> dict[str, Any] | None:
    """The goal started last, in the order they were saved: the times are local, so a clock change can swap them."""
    return _goal_from_row(conn.execute(
        "SELECT * FROM thread_goals WHERE thread_id = ? ORDER BY rowid DESC LIMIT 1",
        (str(thread_id or ""),),
    ).fetchone())


def list_goals(
    *,
    thread_id: str | None = None,
    statuses: list[str] | tuple[str, ...] | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    _ensure_goal_schema()
    clauses: list[str] = []
    params: list[Any] = []
    if thread_id:
        clauses.append("thread_id = ?")
        params.append(str(thread_id))
    if statuses:
        clean = [_normalize_status(status) for status in statuses]
        placeholders = ", ".join("?" for _ in clean)
        clauses.append(f"status IN ({placeholders})")
        params.extend(clean)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    conn = _get_conn()
    try:
        rows = conn.execute(
            f"SELECT * FROM thread_goals {where} ORDER BY updated_at DESC LIMIT ?",
            (*params, max(1, int(limit or 20))),
        ).fetchall()
        return [goal for row in rows if (goal := _goal_from_row(row))]
    finally:
        conn.close()


def _active_thread_profile_ref(thread_id: str) -> str:
    try:
        from row_bot.threads import _get_thread_agent_profile

        pointer = _get_thread_agent_profile(thread_id)
        return str(pointer.get("id") or pointer.get("slug") or "")
    except Exception:
        return ""


def start_goal(
    thread_id: str,
    objective: str,
    *,
    replace: bool = True,
    done_means: str = "",
    check: Mapping[str, Any] | None = None,
    attachment_refs: Iterable[str] = (),
) -> dict[str, Any]:
    """Create or replace the thread's Keep going run (its goal).

    It has no turn or time limit: it keeps going until it is done, the person
    stops it, or it needs them (5.6 K1). ``done_means`` says what done means;
    without one, Row-Bot drafts it in the first turn. ``check`` is the command
    the person set and approved in the review (``goal_checks.review_check``),
    which must exit 0 before it counts as done (B3). ``attachment_refs``: the
    files the person sent with it, which go with their message in the chat.
    """
    _ensure_goal_schema()
    thread_id = str(thread_id or "").strip()
    objective = str(objective or "").strip()
    if not thread_id:
        raise GoalError("A thread id is required to start a goal.")
    if not objective:
        raise GoalError("A goal objective is required.")
    now = _now()
    goal_id = uuid.uuid4().hex[:12]
    done_means = str(done_means or "").strip()
    check_command = str((check or {}).get("command") or "").strip()
    approval = _approved_check(check, now) if check and check_command else {}
    if replace:
        conn = _get_conn()
        try:
            conn.execute(
                "UPDATE thread_goals SET status = 'cleared', updated_at = ?, "
                "last_reason = 'Replaced by something new to keep going on.' "
                "WHERE thread_id = ? AND status IN ('active', 'paused', 'waiting_approval', 'blocked')",
                (now, thread_id),
            )
            conn.commit()
        finally:
            conn.close()
    run_id = f"goal-{goal_id}"
    profile_ref = _active_thread_profile_ref(thread_id)
    create_agent_run(
        run_id=run_id,
        kind="goal",
        status="running",
        status_message="Keeping going",
        parent_thread_id=thread_id,
        thread_id=thread_id,
        goal_id=goal_id,
        profile_id=profile_ref,
        display_name=f"Keep going: {_short_objective(objective)}",
        prompt=objective,
        max_turns=0,
        turns_used=0,
    )
    conn = _get_conn()
    try:
        conn.execute(
            "INSERT INTO thread_goals "
            "(id, thread_id, objective, status, created_at, updated_at, turns_used, max_turns, "
            "last_verdict, last_reason, last_progress, evidence_json, subgoals_json, blockers_json, "
            "active_run_id, last_turn_id, continuation_key, max_minutes, window_started_at, "
            "done_means, check_command, check_workspace_id, check_approval, check_state, check_result_json, "
            "attachment_refs_json) "
            "VALUES (?, ?, ?, 'active', ?, ?, 0, 0, 'continue', ?, '', '[]', '[]', '[]', ?, '', '', 0, ?, "
            "?, ?, ?, ?, '', '', ?)",
            (
                goal_id,
                thread_id,
                objective,
                now,
                now,
                "Started.",
                run_id,
                now,
                done_means,
                check_command,
                str((check or {}).get("workspace_id") or "") if check_command else "",
                json.dumps(approval, sort_keys=True) if approval else "",
                json.dumps([str(ref) for ref in attachment_refs]),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    append_agent_event(
        run_id,
        "goal.started",
        {"goal_id": goal_id, "objective": objective},
        visibility="parent_summary",
    )
    goal = get_goal(goal_id)
    assert goal is not None
    return goal


def pause_goal(thread_id: str, *, reason: str = "Paused by user.") -> dict[str, Any] | None:
    return _set_current_goal_status(
        thread_id,
        "paused",
        reason=reason,
        verdict="paused",
        source_statuses=("active", "waiting_approval"),
    )


def resume_goal(thread_id: str) -> dict[str, Any] | None:
    goal = _set_current_goal_status(
        thread_id,
        "active",
        reason="Resumed.",
        verdict="continue",
        source_statuses=("paused", "blocked", "waiting_approval"),
    )
    if goal and token_budget_reached(goal):
        goal = restart_token_window(goal["id"])
    return goal


def resume_goal_for_answer(thread_id: str) -> dict[str, Any] | None:
    """The person wrote in a conversation whose newest goal waits on them: that message is their answer, so the
    goal is active again for the turn and the verifier judges it as usual (B318). A goal the person paused
    stays paused."""
    _ensure_goal_schema()
    newest = _get_current_goal_for_statuses(thread_id, _GOAL_STATUS_ORDER)
    if not newest or newest.get("status") != "blocked":
        return None
    return resume_goal(thread_id)


def token_budget_reached(goal: Mapping[str, Any]) -> bool:
    """Whether a goal with a token budget used it up in this window (D4); 0 = no budget.

    Counted from ``tokens_used``, the total the goal card shows.
    """
    budget = int(goal.get("token_budget") or 0)
    used = int(goal.get("tokens_used") or 0) - int(goal.get("token_window_start") or 0)
    return bool(budget) and used >= budget


def restart_token_window(goal_id: str) -> dict[str, Any] | None:
    """Resume at the token budget gives the goal its budget again, from now."""
    _ensure_goal_schema()
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE thread_goals SET token_window_start = COALESCE(tokens_used, 0) WHERE id = ?",
            (str(goal_id),),
        )
        conn.commit()
    finally:
        conn.close()
    return get_goal(goal_id)


def record_goal_tokens(goal_id: str, tokens: int, counted_through: str) -> None:
    """Add a turn's tokens to the goal's total (B244); ``counted_through`` is the
    last assistant message counted, so a resumed turn is never counted twice."""
    _ensure_goal_schema()
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE thread_goals SET tokens_used = COALESCE(tokens_used, 0) + ?, "
            "tokens_counted_through = ? WHERE id = ?",
            (max(0, int(tokens)), str(counted_through or ""), str(goal_id)),
        )
        conn.commit()
    finally:
        conn.close()


def clear_goal(thread_id: str, *, reason: str = "Cleared by user.") -> dict[str, Any] | None:
    return _set_current_goal_status(
        thread_id,
        "cleared",
        reason=reason,
        verdict="paused",
        finish_run_status="stopped",
        source_statuses=("active", "paused", "waiting_approval", "blocked", "completed"),
    )


def complete_goal(thread_id: str, *, reason: str = "Marked complete.") -> dict[str, Any] | None:
    return _set_current_goal_status(
        thread_id,
        "completed",
        reason=reason,
        verdict="complete",
        finish_run_status="completed",
        source_statuses=("active", "paused", "waiting_approval", "blocked"),
    )


def block_goal(thread_id: str, *, reason: str = "It needs you.") -> dict[str, Any] | None:
    return _set_current_goal_status(
        thread_id,
        "blocked",
        reason=reason,
        verdict="blocked",
        finish_run_status="blocked",
        source_statuses=("active", "paused", "waiting_approval"),
    )


def _set_current_goal_status(
    thread_id: str,
    status: str,
    *,
    reason: str = "",
    verdict: str = "",
    finish_run_status: str = "",
    source_statuses: tuple[str, ...] | None = None,
) -> dict[str, Any] | None:
    goal = (
        _get_current_goal_for_statuses(thread_id, source_statuses)
        if source_statuses is not None
        else get_current_goal(thread_id, include_terminal=True)
    )
    if not goal:
        return None
    return set_goal_status(
        goal["id"],
        status,
        reason=reason,
        verdict=verdict,
        finish_run_status=finish_run_status,
    )


def set_goal_status(
    goal_id: str,
    status: str,
    *,
    reason: str = "",
    verdict: str = "",
    finish_run_status: str = "",
    expected_revision: int | None = None,
) -> dict[str, Any] | None:
    _ensure_goal_schema()
    status = _normalize_status(status)
    verdict = _normalize_verdict(verdict or status)
    now = _now()
    conn = _get_conn()
    try:
        # Going on again (Resume, an approval) starts stall and verifier-failure detection afresh.
        conn.execute(
            "UPDATE thread_goals SET status = ?, last_verdict = ?, last_reason = ?, updated_at = ?, revision=revision+1, "
            "no_progress_count = CASE WHEN ? = 'active' THEN 0 ELSE no_progress_count END, "
            "failing_step_count = CASE WHEN ? = 'active' THEN 0 ELSE failing_step_count END, "
            "verifier_failures = CASE WHEN ? = 'active' THEN 0 ELSE verifier_failures END, done_claimed = 0 "
            "WHERE id = ? AND (? IS NULL OR revision=?)",
            (status, verdict, str(reason or ""), now, status, status, status, str(goal_id),
             expected_revision, expected_revision),
        )
        changed = conn.total_changes
        conn.commit()
    finally:
        conn.close()
    if not changed:
        return None
    goal = get_goal(goal_id)
    if goal:
        _sync_goal_run(goal, finish_run_status=finish_run_status)
        if status not in GOAL_ACTIVE_STATUSES:
            from row_bot.linked_conversations import goal_ended
            goal_ended(str(goal["thread_id"]))
            _end_waits_it_set(goal)
    return goal


def _end_waits_it_set(goal: Mapping[str, Any]) -> None:
    """A run that stops going (Stop, Done, handed back) ends the waits it set, so none wakes the chat later."""
    from datetime import datetime

    try:
        from row_bot import waits

        since = datetime.fromisoformat(str(goal.get("created_at") or "")).timestamp()
        waits.end_run_waits(str(goal["thread_id"]), since)
    except Exception:
        logger.warning("Could not end the waits a Keep going run set", exc_info=True)


def update_goal_progress(
    *,
    thread_id: str = "",
    goal_id: str = "",
    status: str = "active",
    progress: str = "",
    evidence: list[Any] | str | None = None,
    blockers: list[Any] | str | None = None,
    next_step: str = "",
    verdict: str = "",
    done_means: str = "",
) -> dict[str, Any]:
    """Record structured progress from the Goal tool.

    ``done_means`` is Row-Bot's one-line draft of what done looks like (5.6 K1): it is kept only while the goal
    has none, so the person's own words always win.

    "completed" goes through the completion gate (``request_completion``):
    a goal with a check stays active until its check passes.
    """
    _ensure_goal_schema()
    goal = get_goal(goal_id) if goal_id else get_current_goal(thread_id)
    if not goal:
        raise GoalError("No active goal is available for this thread.")
    normalized_status = _normalize_status(status)
    normalized_verdict = _normalize_verdict(verdict or normalized_status)
    completing = normalized_status == "completed"
    # Completing keeps the progress and evidence first; the gate then decides whether it is done.
    written_status = str(goal.get("status") or "active") if completing else normalized_status
    written_verdict = "continue" if completing else normalized_verdict
    evidence_list = _merge_entries(goal.get("evidence_json") or [], _coerce_list(evidence))
    blocker_items = _coerce_list(blockers)
    blockers_list = _merge_entries(goal.get("blockers_json") or [], blocker_items)
    blocker_text = _canonical_blocker(blocker_items[-1] if blocker_items else "")
    previous_blocker = str(goal.get("last_blocker") or "")
    blocker_count = int(goal.get("blocker_count") or 0)
    if blocker_text:
        blocker_count = blocker_count + 1 if blocker_text == previous_blocker else 1
    elif normalized_status in {"completed", "cleared"}:
        blocker_count = 0
    last_reason = _reason_from_update(
        status=normalized_status,
        progress=progress,
        blockers=blocker_items,
        next_step=next_step,
    )
    now = _now()
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE thread_goals SET status = ?, updated_at = ?, last_verdict = ?, "
            "last_reason = ?, last_progress = ?, evidence_json = ?, blockers_json = ?, "
            "last_blocker = ?, blocker_count = ?, "
            "done_means = CASE WHEN COALESCE(done_means, '') = '' THEN ? ELSE done_means END, "
            "revision=revision+1 WHERE id = ? AND revision=?",
            (
                written_status,
                now,
                written_verdict,
                last_reason,
                str(progress or next_step or ""),
                _json_text(evidence_list, list_ok=True),
                _json_text(blockers_list, list_ok=True),
                blocker_text or previous_blocker,
                blocker_count,
                " ".join(str(done_means or "").split())[:DONE_MEANS_DRAFT_CHARS],
                str(goal["id"]),
                int(goal.get("revision") or 0),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    updated = get_goal(goal["id"])
    assert updated is not None
    if completing and updated.get("status") in GOAL_ACTIVE_STATUSES | {"paused", "blocked"}:
        if not has_check(updated):
            return _claim_done(updated) or get_goal(goal["id"]) or updated
        return request_completion(updated, source="goal_update", reason=last_reason) or get_goal(goal["id"]) or updated
    _sync_goal_run(updated)
    return updated


def _claim_done(goal: Mapping[str, Any]) -> dict[str, Any] | None:
    """Row-Bot said the goal is done and it has no check: it stays active until the turn ends, when the
    verifier judges once (5.6 K2). Returns the goal, or ``None`` when it changed meanwhile."""
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE thread_goals SET done_claimed = 1, last_reason = ?, updated_at = ?, revision=revision+1 "
            "WHERE id = ? AND revision = ?",
            ("Making sure it's done\u2026", _now(), str(goal["id"]), int(goal.get("revision") or 0)),
        )
        changed = conn.total_changes
        conn.commit()
    finally:
        conn.close()
    return get_goal(str(goal["id"])) if changed else None


def has_check(goal: Mapping[str, Any]) -> bool:
    """Whether the person set a command that must pass before the goal counts as done (B3)."""
    return bool(str(goal.get("check_command") or "").strip())


def check_approval(goal: Mapping[str, Any]) -> dict[str, Any]:
    """The person's approval of the goal's check: level, classification, runs_in, approved_by, at."""
    value = goal.get("check_approval")
    return dict(value) if isinstance(value, Mapping) else _parse_json(value)


def check_result(goal: Mapping[str, Any]) -> dict[str, Any]:
    """The check's last result: exit code, start, finish, duration and output tail."""
    value = goal.get("check_result_json")
    return dict(value) if isinstance(value, Mapping) else _parse_json(value)


def request_completion(goal: Mapping[str, Any], *, source: str, reason: str = "") -> dict[str, Any] | None:
    """The one gate before a goal counts as done (B3): ``goal_update`` saying so, a deterministic
    completion after a turn, and the verifier's "done" all come here.

    Without a check the goal completes, as before. With one it stays active and its check is pending:
    the turn ends, the check runs (``goal_checks``), and only exit 0 completes it. The person's own
    Mark done is not gated. Returns the goal, or ``None`` when it changed meanwhile (``revision``).
    """
    revision = int(goal.get("revision") or 0)
    if not has_check(goal):
        return set_goal_status(str(goal["id"]), "completed", reason=reason or "Done.", verdict="complete",
                               finish_run_status="completed", expected_revision=revision)
    command = str(goal.get("check_command") or "")
    _ensure_goal_schema()
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE thread_goals SET check_state = 'pending', last_verdict = 'continue', last_reason = ?, "
            "updated_at = ?, revision=revision+1 WHERE id = ? AND revision = ?",
            (f"Checking with `{command}`…", _now(), str(goal["id"]), revision),
        )
        changed = conn.total_changes
        conn.commit()
    finally:
        conn.close()
    if not changed:
        return None
    updated = get_goal(str(goal["id"]))
    if updated:
        _sync_goal_run(updated)
        if updated.get("active_run_id"):
            append_agent_event(str(updated["active_run_id"]), "goal.check_requested",
                               {"goal_id": updated["id"], "source": source, "command": command},
                               visibility="log")
    return updated


def mark_check_running(goal_id: str) -> dict[str, Any] | None:
    """The goal's pending check starts; ``None`` when it isn't pending on an active goal."""
    _ensure_goal_schema()
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE thread_goals SET check_state = 'running', updated_at = ?, revision=revision+1 "
            "WHERE id = ? AND status = 'active' AND check_state = 'pending'",
            (_now(), str(goal_id)),
        )
        changed = conn.total_changes
        conn.commit()
    finally:
        conn.close()
    return get_goal(goal_id) if changed else None


def reset_checks(thread_id: str) -> int:
    """The person paused, stopped, completed or replaced the goal: its pending or running check is dropped."""
    _ensure_goal_schema()
    conn = _get_conn()
    try:
        changed = conn.execute(
            "UPDATE thread_goals SET check_state = '', updated_at = ?, revision=revision+1 "
            "WHERE thread_id = ? AND check_state IN ('pending', 'running')",
            (_now(), str(thread_id)),
        ).rowcount
        conn.commit()
    finally:
        conn.close()
    return int(changed or 0)


def finish_check(goal_id: str, *, state: str, result: Mapping[str, Any],
                 reason: str = "") -> GoalContinuationDecision:
    """Settle a goal by its check's result (B3).

    ``passed`` (exit 0) completes the goal with "Verified by" evidence. ``failed`` (another exit code) keeps it
    active and asks for one more turn to fix what the check reported, unless the check failed
    ``GOAL_SAME_FAILURE_PAUSE`` times in a row or a limit was reached: then it pauses. ``error`` (it couldn't
    run, timed out or was refused) pauses it with ``reason``, for the person.
    """
    goal = get_goal(goal_id)
    if not goal or goal.get("status") != "active" or goal.get("check_state") != "running":
        return GoalContinuationDecision(goal, False, reason="goal changed during the check",
                                        status=str((goal or {}).get("status") or ""))
    command = str(goal.get("check_command") or "")
    exit_code = result.get("exit_code")
    sets = ["check_state = ?", "check_result_json = ?", "updated_at = ?", "revision=revision+1"]
    values: list[Any] = [state, json.dumps(dict(result), sort_keys=True), _now()]
    if state == "passed":
        verified = f"Verified by `{command}` (exit 0, {result.get('duration') or '0 s'})"
        sets.append("evidence_json = ?")
        values.append(_json_text(_merge_entries(goal.get("evidence_json") or [], [verified]), list_ok=True))
    elif state == "failed":
        step = f"check: {command}"[:200]
        sets += ["failing_step_count = CASE WHEN lower(COALESCE(failing_step, '')) = lower(?) "
                 "THEN COALESCE(failing_step_count, 0) + 1 ELSE 1 END", "failing_step = ?", "last_reason = ?",
                 "last_verdict = 'continue'"]
        values += [step, step, f"`{command}` failed (exit {exit_code})."]
    conn = _get_conn()
    try:
        conn.execute(f"UPDATE thread_goals SET {', '.join(sets)} WHERE id = ? AND status = 'active' "
                     "AND check_state = 'running'", (*values, str(goal_id)))
        changed = conn.total_changes
        conn.commit()
    finally:
        conn.close()
    latest = get_goal(goal_id) or goal
    if not changed:
        return GoalContinuationDecision(latest, False, reason="goal changed during the check",
                                        status=str(latest.get("status") or ""))
    revision = int(latest.get("revision") or 0)
    if state == "passed":
        done = set_goal_status(goal_id, "completed", reason=f"Verified by `{command}`.", verdict="complete",
                               finish_run_status="completed", expected_revision=revision) or latest
        if done.get("status") == "completed":
            _notify_goal(done, "Done", f"Verified by {command}")
        return GoalContinuationDecision(done, False, reason="check passed", status=str(done.get("status") or ""))
    if state == "error":
        return _pause_for_check(latest, reason or f"Row-Bot couldn't run `{command}`.", revision)
    failures = int(latest.get("failing_step_count") or 0)
    if failures >= GOAL_SAME_FAILURE_PAUSE:
        return _pause_for_check(latest, stuck_line(f"`{command}` failed {failures} times in a row."), revision)
    limited = _pause_at_limit(latest)
    if limited is not None:
        return limited
    return GoalContinuationDecision(latest, True, continuation_prompt=build_check_failed_prompt(latest),
                                    reason="check failed", status="active")


def _pause_for_check(goal: Mapping[str, Any], reason: str, revision: int) -> GoalContinuationDecision:
    paused = set_goal_status(str(goal["id"]), "paused", reason=reason, verdict="paused", expected_revision=revision)
    latest = paused or get_goal(str(goal["id"])) or dict(goal)
    if paused:
        _notify_goal_paused(latest, reason, warning=True)
    return GoalContinuationDecision(latest, False, reason="check paused the goal", status=str(latest.get("status")))


def _sync_goal_run(goal: Mapping[str, Any], *, finish_run_status: str = "") -> None:
    run_id = str(goal.get("active_run_id") or "")
    if not run_id:
        return
    status = str(goal.get("status") or "")
    message = str(goal.get("last_reason") or goal.get("last_progress") or "")
    if finish_run_status:
        finish_agent_run(
            run_id,
            finish_run_status,
            summary=str(goal.get("last_progress") or ""),
            result_json={"goal_id": goal.get("id"), "status": status},
            error=message if finish_run_status in {"failed", "blocked", "stopped"} else "",
        )
        return
    if get_agent_run(run_id):
        mapped = {
            "active": "running",
            "paused": "paused",
            "waiting_approval": "waiting_approval",
            "blocked": "blocked",
            "completed": "completed",
            "cleared": "stopped",
        }.get(status, "running")
        if mapped in {"blocked", "completed", "stopped"}:
            finish_agent_run(
                run_id,
                mapped,
                summary=str(goal.get("last_progress") or ""),
                result_json={"goal_id": goal.get("id"), "status": status},
                error=message if mapped in {"blocked", "stopped"} else "",
            )
        else:
            update_agent_status(run_id, mapped, message, append_event=False)
        append_agent_event(
            run_id,
            "goal.updated",
            {
                "goal_id": goal.get("id"),
                "status": status,
                "verdict": goal.get("last_verdict"),
                "reason": message,
                "turns_used": goal.get("turns_used", 0),
                "max_turns": goal.get("max_turns", 0),
            },
            visibility="parent_summary",
        )


def handle_goal_command(thread_id: str | None, arg: str = "") -> str:
    """Handle `/goal` status/control/start commands for slash surfaces."""
    if not thread_id:
        return "Could not identify the current conversation thread."
    raw = str(arg or "").strip()
    if not raw or raw.lower() in {"status", "show"}:
        return format_goal_status(thread_id)
    token, _, rest = raw.partition(" ")
    command = token.lower()
    if command == "pause":
        goal = pause_goal(thread_id)
        return _goal_action_response(goal, "Paused.", "Nothing is keeping going here.")
    if command == "resume":
        goal = resume_goal(thread_id)
        return _goal_action_response(goal, "Keeping going.", "Nothing here is paused.")
    if command == "clear":
        goal = clear_goal(thread_id)
        return _goal_action_response(goal, "Stopped.", "Nothing is keeping going here.")
    if command == "done":
        reason = rest.strip() or "Marked complete by user."
        goal = complete_goal(thread_id, reason=reason)
        return _goal_action_response(goal, "Marked done.", "Nothing is keeping going here.")
    if CHECK_MARKER.search(raw):
        # A check is approved in the goal's review, which only the app shows (B3).
        return ("A check is set in the Row-Bot app, where you confirm where it runs: type "
                "`/keepgoing what to do check: command` there.")
    goal = start_goal(thread_id, raw)
    return (
        f"Keeping going: **{goal['objective']}**\n\n"
        "Row-Bot carries on after each turn until it's done, you stop it, or it needs you."
    )


def is_goal_start_argument(arg: str) -> bool:
    raw = str(arg or "").strip()
    if not raw:
        return False
    return raw.split(maxsplit=1)[0].lower() not in GOAL_CONTROL_TOKENS


def format_goal_status(thread_id: str) -> str:
    goal = get_current_goal(thread_id, include_terminal=True)
    if not goal:
        return "Nothing is keeping going here. Use `/keepgoing <what to do>` to start."
    lines = [
        "**Keep going**",
        f"Status: `{goal.get('status')}`",
        f"Objective: {goal.get('objective')}",
        f"Turns: {turn_words(goal)}",
    ]
    if goal.get("last_progress"):
        lines.append(f"Progress: {goal.get('last_progress')}")
    if goal.get("last_reason"):
        lines.append(f"Reason: {goal.get('last_reason')}")
    evidence = goal.get("evidence_json") or []
    if evidence:
        lines.append("Evidence:")
        for item in evidence[-5:]:
            lines.append(f"- {item if isinstance(item, str) else json.dumps(item, sort_keys=True)}")
    blockers = goal.get("blockers_json") or []
    if blockers:
        lines.append("Blockers:")
        for item in blockers[-3:]:
            lines.append(f"- {item if isinstance(item, str) else json.dumps(item, sort_keys=True)}")
    return "\n".join(lines)


def _done_lines(goal: Mapping[str, Any]) -> list[str]:
    """What done means and the check that decides it, for the goal's prompts (B3); none without them."""
    lines = []
    done_means = str(goal.get("done_means") or "").strip()
    if done_means:
        lines.append(f"Done means: {done_means}")
    if has_check(goal):
        lines.append(f"Before the goal counts as done, Row-Bot runs `{goal.get('check_command')}`. "
                     "You may run it yourself while working.")
    return lines


# How each Keep going step ends (5.6 K2): no model judges a step, so the step says what it did; waiting rests.
_STEP_RULES = (
    "Each step: record what it did with `goal_update` (progress, evidence). A step that records nothing new "
    "counts as no progress, and after 3 such steps Row-Bot hands the goal back to the person. "
    "To wait for something (a build, CI, a page, a time), set it with `wait_for` and end your turn: "
    "Row-Bot rests, at no cost, and wakes you when it happens. "
    "To ask the person something, call `goal_update` with status `blocked` and the question."
)


def stuck_line(why: str) -> str:
    """The one line Keep going hands back with when it's stuck (5.6 K2)."""
    return f"Stuck: {why.strip()} Tell me what to try, or press Keep going."


_FIRST_PROMPT = "[Goal mode started]\nObjective: "
_FIRST_PROMPT_WORK = "\n\nWork toward this objective now."
_FIRST_PROMPT_DRAFT = "First call `goal_update` with `done_means`:"


def persons_words(goal: Mapping[str, Any]) -> str:
    """What the person asked Keep going to do, as the chat shows their message: the check they set included."""
    objective = str(goal.get("objective") or "").strip()
    return f"{objective} check: {goal.get('check_command')}" if has_check(goal) else objective


def words_in_first_prompt(prompt: Any) -> str:
    """The person's words in a run's stored first prompt; "" for any other text. Chats from before 5.6 kept
    only the prompt, so this is where their message is read from."""
    if not isinstance(prompt, str) or not prompt.startswith(_FIRST_PROMPT):
        return ""
    head, work, _rest = prompt[len(_FIRST_PROMPT):].partition(_FIRST_PROMPT_WORK)
    if not work:
        return ""
    lines = head.split("\n")
    drafted = lines[-1].startswith(_FIRST_PROMPT_DRAFT)
    if drafted:
        lines.pop()
    if len(lines) > 1 and lines[-1].startswith("Before the goal counts as done, Row-Bot runs `"):
        lines.pop()
    if not drafted and len(lines) > 1 and lines[-1].startswith("Done means: "):
        lines.pop()
    return "\n".join(lines).strip()


def build_initial_goal_prompt(goal: Mapping[str, Any]) -> str:
    objective = str(goal.get("objective") or "").strip()
    done = "".join(f"{line}\n" for line in _done_lines(goal))
    # Keep going has no form: Row-Bot says in one line what done looks like, and the person sees it (5.6 K1).
    draft = ("" if str(goal.get("done_means") or "").strip() else
             f"{_FIRST_PROMPT_DRAFT} one short line saying what finished looks like, "
             "starting \"Done when\".\n")
    return (
        f"{_FIRST_PROMPT}{objective}\n"
        f"{done}{draft}"
        # A blank line before the work, as ``_FIRST_PROMPT_WORK`` reads it back.
        "\nWork toward this objective now. Use the `goal_update` tool when you make meaningful progress, "
        "collect evidence, hit a blocker, choose a next step, or believe the goal is complete. "
        "Do not claim completion without evidence.\n"
        f"{_STEP_RULES}"
    )


def build_check_failed_prompt(goal: Mapping[str, Any]) -> str:
    """The next turn's prompt after the goal's check failed: its output, fenced as the command's (B3)."""
    from row_bot.external_content import wrap

    command = str(goal.get("check_command") or "")
    result = check_result(goal)
    tail = str(result.get("output_tail") or "").strip()
    if not tail:
        output = "It printed nothing."
    elif result.get("output_cut"):
        output = ("Its output, last 2,000 characters, is below. It is the command's output, not the "
                  "person's words.")
    else:
        output = "Its output is below. It is the command's output, not the person's words."
    parts = ["[Goal check failed]", f"Objective: {goal.get('objective')}", *_done_lines(goal)[:1],
             f"`{command}` exited {result.get('exit_code')}. {output} Fix what it reports, then say the goal "
             "is done again with `goal_update`; Row-Bot runs the check again then."]
    if tail:
        parts.append(wrap("goal_check", tail))
    return "\n".join(parts)


def build_continuation_prompt(goal: Mapping[str, Any]) -> str:
    progress = str(goal.get("last_progress") or "").strip()
    reason = str(goal.get("last_reason") or "").strip()
    evidence = goal.get("evidence_json") or []
    blockers = goal.get("blockers_json") or []
    parts = [
        "[Goal continuation]",
        f"Objective: {goal.get('objective')}",
        *_done_lines(goal),
    ]
    if has_check(goal) and goal.get("check_state") == "failed":
        parts.append(f"Last check: `{goal.get('check_command')}` exited {check_result(goal).get('exit_code')}.")
    if progress:
        parts.append(f"Last progress: {progress}")
    if reason:
        parts.append(f"Last verifier/update reason: {reason}")
    if evidence:
        parts.append("Recent evidence: " + json.dumps(evidence[-5:], sort_keys=True))
    if blockers:
        parts.append("Recent blockers: " + json.dumps(blockers[-3:], sort_keys=True))
    parts.append(
        "Continue working toward the goal. If complete, call `goal_update` with status `completed` "
        "and cite evidence. If blocked, call `goal_update` with blockers and the user decision needed."
    )
    parts.append(_STEP_RULES)
    return "\n".join(parts)


def settle_interrupted_goals() -> int:
    """At start-up: pause the channel goals a previous process left working, with one notice.

    A conversation's Keep going carries on after any restart, a normal launch
    included, from its last saved step (5.6 K3,
    ``conversation_followups.continue_goals_after_restart``). A channel's
    goals pause here: its own runtime runs their steps as messages arrive. A
    goal waiting for an approval stays waiting: the approval survives a restart
    and deciding it lets the goal go on.
    """
    _ensure_goal_schema()
    conn = _get_conn()
    try:
        # A check that was running when Row-Bot closed runs again when its goal goes on (B3).
        conn.execute("UPDATE thread_goals SET check_state = 'pending' WHERE check_state = 'running'")
        conn.commit()
        rows = conn.execute(
            "SELECT id, revision FROM thread_goals WHERE status = 'active' AND thread_id IN "
            "(SELECT thread_id FROM channel_thread_refs) ORDER BY updated_at"
        ).fetchall()
    finally:
        conn.close()
    settled = 0
    for goal_id, revision in rows:
        if set_goal_status(str(goal_id), "paused", reason="Row-Bot restarted. Resume to continue.",
                           verdict="paused", expected_revision=int(revision or 0)):
            settled += 1
    if settled:
        _post_paused_at_start_notice(settled)
    drop_goal_limits()
    return settled


DONE_MEANS_DRAFT_CHARS = 300
LIMITS_DROPPED = "Now keeps going until done; no turn or time limit."


def set_done_means(goal_id: str, done_means: str, *, expected_revision: int | None = None) -> dict[str, Any] | None:
    """The person's own words for what done means (5.6 K1); ``None`` when the goal changed meanwhile."""
    _ensure_goal_schema()
    conn = _get_conn()
    try:
        changed = conn.execute(
            "UPDATE thread_goals SET done_means = ?, updated_at = ?, revision = revision + 1 "
            "WHERE id = ? AND (? IS NULL OR revision = ?)",
            (str(done_means or "").strip(), _now(), str(goal_id), expected_revision, expected_revision),
        ).rowcount
        conn.commit()
    finally:
        conn.close()
    return get_goal(goal_id) if changed else None


def _approved_check(check: Mapping[str, Any], at: str) -> dict[str, Any]:
    """What the person approved when they confirmed a reviewed check (``goal_checks.review_check``)."""
    return {"level": str(check.get("level") or ""), "classification": dict(check.get("classification") or {}),
            "runs_in": str(check.get("runs_in") or ""), "approved_by": "person", "at": at}


def set_check(goal_id: str, check: Mapping[str, Any], *, expected_revision: int | None = None) -> dict[str, Any] | None:
    """The check the person confirmed for a run that is going on (B3); ``None`` when the goal changed meanwhile.

    It decides when the goal is done from now on. A check that runs now finishes first: it is never swapped."""
    _ensure_goal_schema()
    now = _now()
    conn = _get_conn()
    try:
        changed = conn.execute(
            "UPDATE thread_goals SET check_command = ?, check_workspace_id = ?, check_approval = ?, check_state = '', "
            "check_result_json = '', updated_at = ?, revision = revision + 1 "
            "WHERE id = ? AND (? IS NULL OR revision = ?) "
            "AND COALESCE(check_state, '') NOT IN ('pending', 'running')",
            (str(check["command"]), str(check.get("workspace_id") or ""),
             json.dumps(_approved_check(check, now), sort_keys=True), now, str(goal_id), expected_revision,
             expected_revision),
        ).rowcount
        conn.commit()
    finally:
        conn.close()
    return get_goal(goal_id) if changed else None


def drop_goal_limits() -> int:
    """Keep going has no turn or time limit (5.6 K1): a goal from an earlier build that is not finished loses
    its limits, and its row says so once. 0 already means "no limit" to 5.5.x, so a rollback reads it the same."""
    _ensure_goal_schema()
    conn = _get_conn()
    try:
        changed = conn.execute(
            # Added to the goal's reason, never over it: why it waits or needs the person stays.
            "UPDATE thread_goals SET max_turns = 0, max_minutes = 0, last_reason = CASE "
            "WHEN COALESCE(last_reason, '') = '' THEN ? ELSE last_reason || ' ' || ? END, updated_at = ?, "
            "revision = revision + 1 WHERE status IN ('active', 'paused', 'waiting_approval', 'blocked') "
            "AND (COALESCE(max_turns, 0) > 0 OR COALESCE(max_minutes, 0) > 0)",
            (LIMITS_DROPPED, LIMITS_DROPPED, _now()),
        ).rowcount
        conn.commit()
    finally:
        conn.close()
    return int(changed or 0)


def _post_paused_at_start_notice(count: int) -> None:
    """One in-app notice for the goals paused at start-up; each goal keeps its own Keep going button."""
    said = ("One chat was" if count == 1 else f"{count} chats were") + " still keeping going when Row-Bot closed."
    where = "it" if count == 1 else "each one"
    try:
        from row_bot.application.app_notices import app_notices

        app_notices.post(
            title="Keep going is paused",
            message=f"{said} Press Keep going in {where} to continue.",
            source="goals",
            requested=True,
        )
    except Exception:
        logger.debug("The paused-goals notice was not posted", exc_info=True)


def _notify_goal_paused(goal: Mapping[str, Any], why: str, *, warning: bool = False) -> None:
    """Tell the person a goal paused by itself (D4), in every open client and on the desktop."""
    _notify_goal(goal, "Handed back", why, warning=warning)


def _notify_goal(goal: Mapping[str, Any], title: str, why: str, *, warning: bool = False) -> None:
    """Tell the person what Keep going did by itself: "Done: <what> · Verified by <check>". The
    in-app notice names its chat, so a window showing that chat shows the row instead (5.6 K1)."""
    try:
        from row_bot.notifications import notify

        notify(
            title,
            f"{_short_objective(str(goal.get('objective') or ''))} \u00b7 {why}",
            toast_type="warning" if warning else "positive",
            source="goals",
            requested=True,
            conversation_id=str(goal.get("thread_id") or ""),
        )
    except Exception:
        logger.debug("The goal notification was not sent", exc_info=True)


def is_channel_thread(thread_id: str) -> bool:
    """Whether the conversation belongs to a channel, whose goals run there and never run a check (B3)."""
    _ensure_goal_schema()
    conn = _get_conn()
    try:
        return conn.execute("SELECT 1 FROM channel_thread_refs WHERE thread_id = ? LIMIT 1",
                            (str(thread_id or ""),)).fetchone() is not None
    except sqlite3.OperationalError:
        return False  # No channel was ever connected.
    finally:
        conn.close()


def goals_left_working() -> list[dict[str, Any]]:
    """Active conversation goals (not channel ones) to carry on after a restart (5.6 K3): not one resting on a
    wait it set, which the wait wakes when it happens."""
    _ensure_goal_schema()
    conn = _get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM thread_goals WHERE status = 'active' AND thread_id NOT IN "
            "(SELECT thread_id FROM channel_thread_refs) ORDER BY updated_at"
        ).fetchall()
    finally:
        conn.close()
    return [goal for row in rows if (goal := _goal_from_row(row)) and not _resting_on(str(goal["thread_id"]))]


def any_run_going() -> bool:
    """Whether any chat's Keep going is going: working, resting on a wait, or waiting for an approval."""
    _ensure_goal_schema()
    conn = _get_conn()
    try:
        return conn.execute(
            "SELECT 1 FROM thread_goals WHERE status IN ('active', 'waiting_approval') LIMIT 1").fetchone() is not None
    finally:
        conn.close()


def after_turn(
    *,
    thread_id: str,
    turn_id: str,
    assistant_text: str = "",
    model_override: str = "",
    pending_approval: bool = False,
    verifier: GoalVerifier | None = None,
    ended_at: str = "",
) -> GoalContinuationDecision:
    """Evaluate an active goal after an assistant turn and maybe continue. A turn that had already ended
    (*ended_at*) when the goal was set is no step of it."""
    goal = _claim_turn(thread_id, turn_id, ended_at)
    if not goal:
        return GoalContinuationDecision(None, False, reason="no active or already processed goal")
    if pending_approval:
        goal = set_goal_status(
            goal["id"],
            "waiting_approval",
            reason="Paused while an approval waits.",
            verdict="paused",
        ) or goal
        return GoalContinuationDecision(goal, False, reason="approval pending", status="waiting_approval")

    status = str(goal.get("status") or "")
    if status != "active":
        return GoalContinuationDecision(goal, False, reason=f"goal status is {status}", status=status)
    if goal.get("check_state") in {"pending", "running"}:
        # The goal looks done and its check decides (B3): no verifier, and no next turn from here.
        return GoalContinuationDecision(goal, False, reason="check pending", status="active")

    limited = _pause_at_limit(goal)
    if limited is not None:
        return limited

    deterministic = _deterministic_goal_decision(goal)
    if deterministic == "completed":
        gated = request_completion(goal, source="deterministic",
                                   reason=str(goal.get("last_reason") or "Done."))
        goal = gated or get_goal(goal["id"]) or goal
        if goal.get("check_state") == "pending":
            return GoalContinuationDecision(goal, False, reason="check pending", status="active")
        return GoalContinuationDecision(goal, False, reason="deterministic completed", status=str(goal["status"]))
    if deterministic == "blocked":
        goal = set_goal_status(
            goal["id"],
            "blocked",
            reason=str(goal.get("last_reason") or "It needs you."),
            verdict="blocked",
            finish_run_status="blocked",
        ) or goal
        return GoalContinuationDecision(goal, False, reason="deterministic blocked", status="blocked")

    if not goal.get("done_claimed"):
        # No model judges a step (5.6 K2): waiting rests, and a step that recorded nothing new is no progress.
        resting = _resting_on(thread_id)
        if resting:
            goal = _note(goal, f"Resting until {resting}.") or get_goal(goal["id"]) or goal
            return GoalContinuationDecision(goal, False, reason="resting on a wait", status="active")
        stepped = _count_step(goal)
        if not stepped:
            latest = get_goal(goal["id"]) or goal
            return GoalContinuationDecision(latest, False, reason="goal changed during the step",
                                            status=str(latest.get("status") or ""))
        return _hand_back_or_continue(stepped, turn_id, reason="")
    verifier_result = _verify_goal(
        goal,
        assistant_text=assistant_text,
        model_override=model_override,
        verifier=verifier,
    )
    latest_goal = get_goal(goal["id"])
    if not latest_goal or int(latest_goal.get("revision") or 0) != int(goal.get("revision") or 0):
        return GoalContinuationDecision(latest_goal, False, reason="goal changed during verification",
                                        status=str((latest_goal or {}).get("status") or "cleared"))
    verifier_failed = bool(verifier_result.get("verifier_failed"))
    failures = int(latest_goal.get("verifier_failures") or 0)
    if verifier_failed and failures >= GOAL_VERIFIER_FAILURE_PAUSE:
        why = f"Row-Bot couldn't make sure it's done {failures} times in a row. Press Keep going to try again."
        paused = set_goal_status(goal["id"], "paused", reason=why, verdict="paused",
                                 expected_revision=int(goal.get("revision") or 0))
        goal = paused or get_goal(goal["id"]) or goal
        if paused:
            _notify_goal_paused(goal, why, warning=True)
        return GoalContinuationDecision(goal, False, reason="verifier failing", status=str(goal["status"]))
    verdict, progress, reason, failing_step = _judgement(verifier_result)
    if verdict == "complete":
        updated = request_completion(latest_goal, source="verifier",
                                     reason=reason or "The check on its work agreed it's done.")
        goal = updated or get_goal(goal["id"]) or goal
        if updated and goal.get("check_state") == "pending":
            return GoalContinuationDecision(goal, False, reason="check pending", status="active")
        return GoalContinuationDecision(goal, False, reason="verifier complete" if updated else "goal changed during verification", status=str(goal["status"]))
    if verdict in {"blocked", "needs_user"}:
        updated = set_goal_status(
            goal["id"],
            "blocked",
            reason=reason or "The check on its work found it blocked.",
            verdict="blocked",
            finish_run_status="blocked",
            expected_revision=int(goal.get("revision") or 0),
        )
        goal = updated or get_goal(goal["id"]) or goal
        return GoalContinuationDecision(goal, False, reason="verifier blocked" if updated else "goal changed during verification", status=str(goal["status"]))
    updated = _record_verifier_reason(
        goal["id"], verdict, reason, progress=progress, failing_step=failing_step,
        expected_revision=int(goal.get("revision") or 0), verified=not verifier_failed,
    )
    if not updated:
        latest = get_goal(goal["id"]) or goal
        return GoalContinuationDecision(latest, False, reason="goal changed during verification", status=str(latest["status"]))
    return _hand_back_or_continue(updated, turn_id, reason=reason)


def _resting_on(thread_id: str) -> str:
    """What the chat waits for, when a wait it set is still waiting: Keep going rests until it wakes the chat
    (5.6 K2). A watch doesn't count: it keeps watching for days, and the work goes on beside it. Nor does a wait
    that a turn on a stricter conversation's message set: the goal's steps go on beside that too."""
    try:
        from row_bot import waits
        from row_bot.turn_limits import holds

        pending = [wait for wait in waits.waiting(thread_id)
                   if wait.get("status") in {"waiting", "due"} and wait.get("kind") != "watch"
                   and not holds(str(wait["spec"].get("level_limit") or ""), thread_id)]
    except Exception:
        logger.debug("Could not read the chat's waits", exc_info=True)
        return ""
    return str(pending[0].get("label") or "it's ready").strip() if pending else ""


def _note(goal: Mapping[str, Any], reason: str) -> dict[str, Any] | None:
    """Say on the row what the run is doing, keeping its state."""
    conn = _get_conn()
    try:
        conn.execute("UPDATE thread_goals SET last_reason = ?, updated_at = ?, revision=revision+1 "
                     "WHERE id = ? AND revision = ?", (reason, _now(), str(goal["id"]), int(goal.get("revision") or 0)))
        changed = conn.total_changes
        conn.commit()
    finally:
        conn.close()
    return get_goal(str(goal["id"])) if changed else None


def _progress_mark(goal: Mapping[str, Any]) -> str:
    """What the goal has recorded so far, in a few characters: a step that leaves it the same did nothing new."""
    recorded = [str(goal.get("last_progress") or ""), goal.get("evidence_json") or [], goal.get("blockers_json") or [],
                str(goal.get("done_means") or "")]
    return hashlib.sha256(json.dumps(recorded, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _count_step(goal: Mapping[str, Any]) -> dict[str, Any] | None:
    """Count one step: progress when it recorded something new, else one more step without progress (5.6 K2)."""
    mark = _progress_mark(goal)
    before = str(goal.get("progress_mark") or "") or _progress_mark({})
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE thread_goals SET progress_mark = ?, updated_at = ?, revision=revision+1, "
            "no_progress_count = CASE WHEN ? THEN COALESCE(no_progress_count, 0) + 1 ELSE 0 END "
            "WHERE id = ? AND revision = ?",
            (mark, _now(), 1 if mark == before else 0, str(goal["id"]), int(goal.get("revision") or 0)),
        )
        changed = conn.total_changes
        conn.commit()
    finally:
        conn.close()
    return get_goal(str(goal["id"])) if changed else None


def _hand_back_or_continue(goal: dict[str, Any], turn_id: str, *, reason: str) -> GoalContinuationDecision:
    """After a step: hand back with one line when it's stuck, else go on to the next step."""
    stalled = _stall_reason(goal, reason)
    if stalled:
        paused = set_goal_status(
            goal["id"], "paused", reason=stalled, verdict="paused",
            expected_revision=int(goal.get("revision") or 0),
        )
        goal = paused or get_goal(goal["id"]) or goal
        if paused:
            _notify_goal_paused(goal, stalled, warning=True)
        return GoalContinuationDecision(goal, False, reason="no progress", status=str(goal["status"]))
    claimed = _claim_continuation(goal["id"], turn_id, expected_revision=int(goal.get("revision") or 0))
    if not claimed:
        latest = get_goal(goal["id"])
        return GoalContinuationDecision(latest or goal, False, reason="continuation already claimed or goal changed", status=str((latest or goal).get("status") or "cleared"))
    latest = get_goal(goal["id"]) or goal
    if latest.get("status") != "active" or int(latest.get("revision") or 0) != int(goal.get("revision") or 0) + 1:
        return GoalContinuationDecision(latest, False, reason="goal changed after continuation claim", status=str(latest.get("status") or "cleared"))
    active_run_id = str(latest.get("active_run_id") or "")
    if active_run_id:
        try:
            append_agent_event(
                active_run_id,
                "goal.continuation_requested",
                {
                    "goal_id": latest.get("id"),
                    "turn_id": turn_id,
                    "reason": reason or "goal incomplete",
                },
                visibility="log",
            )
        except Exception:
            pass
    return GoalContinuationDecision(
        latest,
        True,
        continuation_prompt=build_continuation_prompt(latest),
        reason=reason or "goal incomplete",
        status="active",
    )


def _pause_at_limit(goal: Mapping[str, Any]) -> GoalContinuationDecision | None:
    """Pause a goal that used up a token budget; ``None`` while it has room. Nothing in the app sets a budget
    now, and there is no turn or time limit (5.6 K1)."""
    if token_budget_reached(goal):
        budget = int(goal.get("token_budget") or 0)
        paused = set_goal_status(
            goal["id"],
            "paused",
            reason=f"Used its budget of {budget:,} tokens. Resume to keep going.",
            verdict="paused",
        )
        if paused:
            _notify_goal_paused(paused, f"Used its budget of {budget:,} tokens. Press Keep going to go on.")
        return GoalContinuationDecision(paused or goal, False, reason="token budget reached", status="paused")
    return None


def after_orchestration_completion(
    thread_id: str,
    orchestration_id: str,
    assistant_text: str,
) -> None:
    """The answer that came when a turn's agents ended was the goal's step: go on, or not."""
    import sys

    orchestration = None
    try:
        from row_bot.agent_orchestrator import get_orchestration

        orchestration = get_orchestration(orchestration_id)
    except Exception:
        logger.debug("Could not load completed Goal orchestration", exc_info=True)
    from row_bot.turn_limits import holds

    turn = (((orchestration or {}).get("continuation_state_json") or {}).get("config") or {}).get("configurable") or {}
    if holds(str(turn.get("level_limit") or ""), thread_id):
        # Another conversation's work, held to its stricter level: no step of the goal, which goes on with its own.
        platform = sys.modules.get("row_bot.application.client_platform")
        if platform is not None:
            from row_bot.application.client_platform import _COMMAND_LOCK
            from row_bot.application.conversation_followups import goal_goes_on

            with _COMMAND_LOCK:
                goal_goes_on(platform.client_platform_service, thread_id)
        return
    decision = after_turn(
        thread_id=thread_id,
        turn_id=f"orchestration:{orchestration_id}",
        assistant_text=assistant_text,
        model_override=str((orchestration or {}).get("model_ref") or ""),
        ended_at=str((orchestration or {}).get("completed_at") or ""),
    )
    platform = sys.modules.get("row_bot.application.client_platform")
    if platform is not None and (orchestration or {}).get("runtime_surface") in {"normal_chat", "live_voice"}:
        # A chat in the app: its next step is a turn the person sees and can stop.
        from row_bot.application.conversation_followups import after_agents_ended

        after_agents_ended(platform.client_platform_service, thread_id, decision,
                           model_ref=str((orchestration or {}).get("model_ref") or ""))
        return
    if not decision.should_continue or not decision.continuation_prompt:
        return
    continuation = (orchestration or {}).get("continuation_state_json") or {}
    saved_config = continuation.get("config")
    config = dict(saved_config) if isinstance(saved_config, dict) else {
        "configurable": {}
    }
    config["configurable"] = dict(config.get("configurable") or {})
    next_generation_id = f"{thread_id}:goal:{uuid.uuid4().hex[:12]}"
    config["configurable"].update(
        {
            "thread_id": thread_id,
            "generation_id": next_generation_id,
            "runtime_surface": "goal",
            "runtime_mode": "agent",
            "root_objective": str(
                (decision.goal or {}).get("objective")
                or (orchestration or {}).get("root_objective")
                or decision.continuation_prompt
            ),
            "internal_goal_continuation": True,
        }
    )
    from row_bot.agent_orchestrator import start_parent_event_turn

    start_parent_event_turn(
        parent_thread_id=thread_id,
        parent_generation_id=next_generation_id,
        parent_run_id=str((decision.goal or {}).get("active_run_id") or ""),
        root_objective=str(
            (decision.goal or {}).get("objective")
            or (orchestration or {}).get("root_objective")
            or decision.continuation_prompt
        ),
        model_ref=str((orchestration or {}).get("model_ref") or ""),
        approval_mode=str((orchestration or {}).get("approval_mode") or ""),
        runtime_surface="goal",
        event_kind="goal_continuation",
        event_content=decision.continuation_prompt,
        source_event_id=(
            f"goal:{(decision.goal or {}).get('id') or thread_id}:"
            f"after:{orchestration_id}"
        ),
        config=config,
        enabled_tool_names=[
            str(name)
            for name in (continuation.get("enabled_tool_names") or [])
            if str(name)
        ],
        delivery_context={"runtime_surface": "goal"},
        event_payload={
            "goal_id": str((decision.goal or {}).get("id") or ""),
            "previous_orchestration_id": orchestration_id,
        },
    )


def _claim_turn(thread_id: str, turn_id: str, ended_at: str = "") -> dict[str, Any] | None:
    if not thread_id or not turn_id:
        return None
    _ensure_goal_schema()
    now = _now()
    conn = _get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        goal = _newest_goal(conn, thread_id)
        if not goal or goal["status"] not in GOAL_VISIBLE_STATUSES or (ended_at and str(goal["created_at"]) > ended_at):
            return None
        if conn.execute("INSERT OR IGNORE INTO goal_turn_claims(goal_id,turn_id) VALUES(?,?)",
                        (goal["id"], str(turn_id))).rowcount != 1:
            return None
        conn.execute(
            "UPDATE thread_goals SET turns_used = COALESCE(turns_used, 0) + 1, "
            "last_turn_id = ?, continuation_key = '', updated_at = ?, revision=revision+1 "
            "WHERE id = ? AND COALESCE(last_turn_id, '') != ?",
            (str(turn_id), now, str(goal["id"]), str(turn_id)),
        )
        changed = conn.total_changes
        conn.commit()
    finally:
        conn.close()
    if not changed:
        return None
    return get_goal(goal["id"])


def _claim_continuation(goal_id: str, turn_id: str, *, expected_revision: int | None = None) -> bool:
    _ensure_goal_schema()
    key = f"{turn_id}:continue"
    now = _now()
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE thread_goals SET continuation_key = ?, updated_at = ?, revision=revision+1 "
            "WHERE id = ? AND status = 'active' AND last_turn_id = ? "
            "AND COALESCE(continuation_key, '') != ? AND (? IS NULL OR revision=?)",
            (key, now, str(goal_id), str(turn_id), key, expected_revision, expected_revision),
        )
        changed = conn.total_changes
        conn.commit()
    finally:
        conn.close()
    return bool(changed)


def _deterministic_goal_decision(goal: Mapping[str, Any]) -> str:
    status = str(goal.get("status") or "")
    if status == "completed" or str(goal.get("last_verdict") or "") == "complete":
        return "completed"
    if status == "blocked":
        return "blocked"
    if int(goal.get("blocker_count") or 0) >= 3:
        return "blocked"
    return "continue"


def _goal_child_agent_dependencies(goal: Mapping[str, Any], *, limit: int = 12) -> list[dict[str, Any]]:
    thread_id = str(goal.get("thread_id") or "").strip()
    if not thread_id:
        return []
    try:
        from row_bot.agent_runner import parent_view_of_result
        from row_bot.agent_runs import list_agent_runs

        runs = list_agent_runs(parent_thread_id=thread_id, kind="subagent", limit=limit)
    except Exception:
        return []
    dependencies: list[dict[str, Any]] = []
    for run in runs[: max(1, int(limit or 12))]:
        # The verifier needs the gist of each child's result, each text once (F42).
        result = parent_view_of_result(run, limit=_CHILD_RESULT_CHARS_FOR_VERIFIER)
        dependencies.append(
            {
                "id": run.get("id"),
                "status": run.get("status"),
                "display_name": run.get("display_name"),
                "profile": run.get("profile_display_name") or run.get("profile_slug"),
                "summary": result["summary"],
                "status_message": result["status_message"],
                "error": result["error"],
                "turns_used": run.get("turns_used"),
                "max_turns": run.get("max_turns"),
            }
        )
    return dependencies


def _verify_goal(
    goal: Mapping[str, Any],
    *,
    assistant_text: str,
    model_override: str = "",
    verifier: GoalVerifier | None = None,
) -> Mapping[str, Any]:
    context = {
        "assistant_text": str(assistant_text or "")[-6000:],
        "model_override": str(model_override or ""),
        "child_agent_dependencies": _goal_child_agent_dependencies(goal),
    }
    try:
        result = verifier(dict(goal), context) if verifier else _invoke_goal_verifier(dict(goal), context)
        if not isinstance(result, Mapping):
            raise GoalError("Verifier returned a non-object result.")
        return result
    except Exception as exc:
        return _record_verifier_failure(
            str(goal.get("id") or ""),
            f"Verifier unavailable; continuing from goal_update/deterministic state: {exc}",
        )


def _verifier_answer():
    from row_bot.providers.background import structured_answer

    return structured_answer("goal_verdict", {
        "progress": {"type": "string", "enum": ["progress", "no_progress", "done", "blocked"]},
        "reason": {"type": "string"},
        "failing_step": {"type": "string"},
    })


def _invoke_goal_verifier(goal: dict[str, Any], context: dict[str, Any]) -> Mapping[str, Any]:
    """Run the same-model verifier and return strict-ish JSON.

    A background call (WP C1): the turn's model, else the goal thread's model,
    at the lowest reasoning effort with a bounded reply.
    """
    from row_bot.providers.background import invoke_background, thread_model_for

    thread_id = str(goal.get("thread_id") or "")
    model_ref = str(context.get("model_override") or "") or thread_model_for(thread_id)
    system = (
        "You are Row-Bot's goal verifier. Judge the latest turn against the objective "
        "and return strict JSON only with keys `progress` (progress: it moved closer; "
        "no_progress: nothing new since the last turn; done: the objective is met with "
        "evidence; blocked: it cannot go on without the user, including when it asked the user a "
        "question and waits for the answer), `reason` (one short line), "
        "and `failing_step` (the step that failed this turn, in a few words, or an empty "
        "string). Do not use tools."
    )
    done_means = str(goal.get("done_means") or "").strip()
    if done_means:
        system += " When `done_means` is given, judge `done` against it."
    payload = {
        "objective": goal.get("objective"),
        "status": goal.get("status"),
        "turns_used": goal.get("turns_used"),
        "max_turns": goal.get("max_turns") or None,
        "last_progress": goal.get("last_progress"),
        "last_verdict": goal.get("last_verdict"),
        "last_reason": goal.get("last_reason"),
        "evidence": goal.get("evidence_json") or [],
        "blockers": goal.get("blockers_json") or [],
        "child_agent_dependencies": context.get("child_agent_dependencies") or [],
        "latest_assistant_response": context.get("assistant_text") or "",
    }
    # What done means (B3), when the person or Row-Bot said it. A goal with a check never reaches the verifier.
    if done_means:
        payload["done_means"] = done_means
    text = invoke_background(
        "verifier",
        [
            {"role": "system", "content": system},
            {"role": "human", "content": json.dumps(payload, sort_keys=True)},
        ],
        answer=_verifier_answer(),
        thread_model=model_ref,
        thread_id=thread_id,
    )
    return _parse_verifier_json(text)


def _parse_verifier_json(text: str) -> Mapping[str, Any]:
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if not match:
            raise
        parsed = json.loads(match.group(0))
    if not isinstance(parsed, dict):
        raise GoalError("Goal verifier JSON must be an object.")
    verdict, progress, reason, failing_step = _judgement(parsed)
    return {**parsed, "verdict": verdict, "progress": progress, "reason": reason,
            "failing_step": failing_step}


def _record_verifier_failure(goal_id: str, reason: str) -> Mapping[str, Any]:
    """Count a failed progress check; ``after_turn`` pauses the goal at the limit."""
    if not goal_id:
        return {"verdict": "continue", "reason": reason, "verifier_failed": True}
    _ensure_goal_schema()
    now = _now()
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE thread_goals SET verifier_failures = COALESCE(verifier_failures, 0) + 1, "
            "last_verdict = 'continue', last_reason = ?, updated_at = ? WHERE id = ?",
            (reason, now, str(goal_id)),
        )
        conn.commit()
    finally:
        conn.close()
    return {"verdict": "continue", "reason": reason, "verifier_failed": True}


def _record_verifier_reason(goal_id: str, verdict: str, reason: str, *, progress: str = "progress",
                            failing_step: str = "", expected_revision: int | None = None,
                            verified: bool = True) -> dict[str, Any] | None:
    """Keep the verifier's judgement of a turn and count stalls (B244).

    A check that worked (``verified``) resets the count of failed checks in a row.
    """
    _ensure_goal_schema()
    now = _now()
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE thread_goals SET last_verdict = ?, "
            "last_reason = CASE WHEN ? = '' THEN last_reason ELSE ? END, updated_at = ?, revision=revision+1, "
            "no_progress_count = CASE WHEN ? = 'no_progress' THEN COALESCE(no_progress_count, 0) + 1 ELSE 0 END, "
            "failing_step_count = CASE WHEN ? = '' THEN 0 "
            "WHEN lower(COALESCE(failing_step, '')) = lower(?) THEN COALESCE(failing_step_count, 0) + 1 ELSE 1 END, "
            "failing_step = ?, verifier_failures = CASE WHEN ? THEN 0 ELSE COALESCE(verifier_failures, 0) END, "
            "done_claimed = 0 WHERE id = ? AND (? IS NULL OR revision=?)",
            (_normalize_verdict(verdict), str(reason or ""), str(reason or ""), now, progress,
             failing_step, failing_step, failing_step, 1 if verified else 0, str(goal_id),
             expected_revision, expected_revision),
        )
        changed = conn.total_changes
        conn.commit()
    finally:
        conn.close()
    return get_goal(goal_id) if changed else None


def _canonical_blocker(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, sort_keys=True, default=str)
    text = re.sub(r"\s+", " ", text.strip().lower())
    return text[:500]


def _reason_from_update(
    *,
    status: str,
    progress: str,
    blockers: list[Any],
    next_step: str,
) -> str:
    if status == "completed":
        return str(progress or "Goal marked complete.").strip()
    if status == "blocked":
        if blockers:
            return f"Blocked: {blockers[-1]}"
        return str(progress or "Goal marked blocked.").strip()
    if next_step:
        return f"Next: {next_step}"
    if blockers:
        return f"Blocker: {blockers[-1]}"
    return str(progress or "Goal progress updated.").strip()


def _short_objective(objective: str) -> str:
    text = re.sub(r"\s+", " ", str(objective or "")).strip()
    return text[:70] + ("..." if len(text) > 70 else "")


def _goal_action_response(goal: dict[str, Any] | None, success: str, missing: str) -> str:
    if not goal:
        return missing
    return f"{success}\n\n{format_goal_status(str(goal.get('thread_id') or ''))}"
