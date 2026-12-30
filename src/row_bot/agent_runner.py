"""Background runner for chat-spawned child Agents."""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Callable, Mapping, Sequence

from row_bot.approval_policy import DEFAULT_APPROVAL_MODE, normalize_approval_mode
from row_bot.runtime.executions import generation_registry

logger = logging.getLogger(__name__)


_ACTIVE_LOCK = threading.RLock()
_ACTIVE_AGENT_RUNS: dict[str, dict[str, Any]] = {}
_DISPATCH_CONDITION = threading.Condition(threading.RLock())
_DISPATCH_QUEUE: list[tuple[str, str]] = []
_DISPATCH_ACTIVE: dict[str, str] = {}
_DISPATCH_WRITER_KEYS: dict[str, str] = {}

# A child's answer reaches the parent model bounded (WP C3, F42): about 1.5K
# tokens, its start and its end. The whole answer stays with the run (its
# ``summary`` and ``result_json``), and agent_status(run_id=..., full_result=true)
# returns it.
CHILD_RESULT_CHARS = 6_000
_CHILD_RESULT_TAIL_SHARE = 4


def full_result_hint(run_id: str) -> str:
    """How the parent reads a shortened child answer in full."""
    return f"agent_status(run_id='{run_id}', full_result=true) returns the whole answer."


def bounded_child_result(text: str, run_id: str = "", *, limit: int = CHILD_RESULT_CHARS) -> str:
    """``text`` within ``limit`` characters: its start and end; with ``run_id``, how to read the rest."""
    text = str(text or "")
    if len(text) <= limit:
        return text
    tail_chars = limit // _CHILD_RESULT_TAIL_SHARE
    head = text[: limit - tail_chars]
    tail = text[-tail_chars:]
    omitted = len(text) - len(head) - len(tail)
    where = f" {full_result_hint(run_id)}" if run_id else ""
    return f"{head.rstrip()}\n\n[... {omitted:,} characters not shown.{where}]\n\n{tail.lstrip()}"


def full_child_result(run: Mapping[str, Any] | None) -> str:
    """A finished child's whole final answer, as its run stored it."""
    run = run or {}
    result = run.get("result_json")
    response = result.get("response") if isinstance(result, Mapping) else ""
    return str(response or run.get("summary") or run.get("error") or "")


def parent_view_of_result(
    run: Mapping[str, Any] | None,
    *,
    limit: int = CHILD_RESULT_CHARS,
    point_to_full: bool = True,
) -> dict[str, Any]:
    """A run's ``summary``, ``error`` and ``status_message`` as the parent model reads them.

    A failed run often stores one text in all three: the parent reads it once
    (F42), and each field is bounded. ``shortened`` says whether any was cut;
    with ``point_to_full`` a cut text itself says how to read the rest.
    """
    run = run or {}
    pointer = str(run.get("id") or "") if point_to_full else ""
    summary = str(run.get("summary") or "").strip()
    error = str(run.get("error") or "").strip()
    status_message = str(run.get("status_message") or "").strip()
    if error and summary == error:
        summary = ""
    if status_message and status_message in {summary, error}:
        status_message = ""
    fields = {"summary": summary, "error": error, "status_message": status_message}
    view: dict[str, Any] = {key: bounded_child_result(value, pointer, limit=limit) for key, value in fields.items()}
    view["shortened"] = any(len(value) > limit for value in fields.values())
    return view


def notify_agent_runtime_settings_changed() -> None:
    """Wake queued children so a safe local capacity increase applies live."""

    with _DISPATCH_CONDITION:
        _DISPATCH_CONDITION.notify_all()


def _dispatch_counts(parent_key: str) -> tuple[int, int]:
    global_active = len(_DISPATCH_ACTIVE)
    parent_active = sum(1 for value in _DISPATCH_ACTIVE.values() if value == parent_key)
    return parent_active, global_active


def _acquire_child_capacity(
    run_id: str,
    parent_key: str,
    stop_event: threading.Event,
    *,
    write_lock_key: str = "",
    thread_id: str = "",
    workspace_id: str = "",
) -> bool:
    from row_bot.agent_settings import load_agent_runtime_settings
    from row_bot.agent_runs import (
        acquire_agent_write_lock,
        get_agent_write_lock,
        release_agent_write_lock,
        update_agent_status,
    )
    from row_bot.cancellation import current_cancellation_scope

    ticket = (str(run_id), str(parent_key or "top-level"))
    with _DISPATCH_CONDITION:
        if ticket[0] in _DISPATCH_WRITER_KEYS or ticket[0] in _DISPATCH_ACTIVE:
            raise AgentRunnerError("Agent already has a dispatch reservation")
        _DISPATCH_WRITER_KEYS[ticket[0]] = write_lock_key
        _DISPATCH_QUEUE.append(ticket)
        queued_status_published = ""
        admitted = False
        writer_attempted = False
        unregister = None
        try:
            scope = current_cancellation_scope()
            if scope is not None and scope.stop_event is stop_event:
                unregister = scope.register(notify_agent_runtime_settings_changed)
            while not stop_event.is_set():
                settings = load_agent_runtime_settings()
                parent_active, global_active = _dispatch_counts(ticket[1])
                # First eligible FIFO: a blocked writer or saturated parent
                # must not reserve capacity needed by independent work.
                eligible_ticket = next(
                    (
                        queued
                        for queued in _DISPATCH_QUEUE
                        if _dispatch_counts(queued[1])[0]
                        < settings.max_concurrent_children
                        and (
                            not _DISPATCH_WRITER_KEYS.get(queued[0])
                            or not get_agent_write_lock(_DISPATCH_WRITER_KEYS[queued[0]])
                        )
                    ),
                    None,
                )
                if (
                    eligible_ticket == ticket
                    and parent_active < settings.max_concurrent_children
                    and global_active < settings.max_active_children_global
                ):
                    if write_lock_key:
                        # The database owner can commit before event publication
                        # raises. Cleanup therefore covers an attempted acquire.
                        writer_attempted = True
                        if not acquire_agent_write_lock(
                            write_lock_key,
                            run_id,
                            thread_id=thread_id,
                            workspace_id=workspace_id,
                            metadata_json={"runtime_surface": "agent_child"},
                        ):
                            writer_attempted = False
                            _DISPATCH_CONDITION.wait(timeout=0.1)
                            continue
                    if stop_event.is_set():
                        return False
                    _DISPATCH_QUEUE.remove(ticket)
                    _DISPATCH_ACTIVE[ticket[0]] = ticket[1]
                    admitted = True
                    _DISPATCH_CONDITION.notify_all()
                    return True
                waiting_for = (
                    "Queued for writer lock"
                    if parent_active < settings.max_concurrent_children
                    and global_active < settings.max_active_children_global
                    and write_lock_key
                    and get_agent_write_lock(write_lock_key)
                    else "Queued for Agent capacity"
                )
                if waiting_for != queued_status_published:
                    update_agent_status(run_id, "queued", waiting_for)
                    queued_status_published = waiting_for
                # Plain threading.Event callers still need a bounded fallback;
                # registry-owned cancellation wakes this condition immediately.
                _DISPATCH_CONDITION.wait(timeout=0.1)
            return False
        finally:
            if unregister is not None:
                unregister()
            if not admitted:
                try:
                    if writer_attempted:
                        # Delete by owner, never by resource: an unsuccessful
                        # attempt must not release a competing writer's lock.
                        release_agent_write_lock(run_id=run_id)
                finally:
                    if ticket in _DISPATCH_QUEUE:
                        _DISPATCH_QUEUE.remove(ticket)
                    _DISPATCH_WRITER_KEYS.pop(ticket[0], None)
                    _DISPATCH_CONDITION.notify_all()


def _release_child_capacity(run_id: str) -> None:
    with _DISPATCH_CONDITION:
        _DISPATCH_ACTIVE.pop(str(run_id), None)
        _DISPATCH_WRITER_KEYS.pop(str(run_id), None)
        _DISPATCH_QUEUE[:] = [ticket for ticket in _DISPATCH_QUEUE if ticket[0] != str(run_id)]
        _DISPATCH_CONDITION.notify_all()


def child_dispatch_state() -> dict[str, Any]:
    """Return safe read-only capacity state for tests and the Agents drawer."""

    from row_bot.agent_settings import load_agent_runtime_settings

    settings = load_agent_runtime_settings()
    with _DISPATCH_CONDITION:
        return {
            "queued": len(_DISPATCH_QUEUE),
            "active": len(_DISPATCH_ACTIVE),
            "max_active": settings.max_active_children_global,
            "max_per_parent": settings.max_concurrent_children,
        }


def _arm_child_timeout(run_id: str, stop_event: threading.Event) -> threading.Timer | None:
    from row_bot.agent_runs import get_agent_run

    run = get_agent_run(run_id) or {}
    snapshot = dict(run.get("settings_snapshot_json") or {})
    timeout_seconds = max(0.0, float(snapshot.get("child_timeout_seconds") or 0))
    if timeout_seconds <= 0:
        return None
    remaining = max(0.0, timeout_seconds - float(run.get("active_seconds") or 0))

    def expire() -> None:
        with _ACTIVE_LOCK:
            entry = _ACTIVE_AGENT_RUNS.get(run_id)
            if entry is not None:
                entry["timed_out"] = True
        stop_event.set()
        for handle in generation_registry.active():
            if handle.domain == "agent" and handle.domain_id == run_id:
                generation_registry.cancel(handle, reason="deadline")

    if remaining <= 0:
        expire()
        return None
    timer = threading.Timer(remaining, expire)
    timer.daemon = True
    timer.start()
    return timer


def _child_timed_out(run_id: str) -> bool:
    with _ACTIVE_LOCK:
        return bool((_ACTIVE_AGENT_RUNS.get(run_id) or {}).get("timed_out"))

_RUNTIME_ERROR_TEXT_PREFIXES = (
    "API error:",
    "API quota exceeded",
    "Authentication failed",
    "Billing limit reached",
    "Context too long",
    "I got stuck in a tool loop",
    "Rate limit reached",
    "Request timed out",
    "The AI provider",
)
_RUNTIME_ERROR_TEXT_FRAGMENTS = (
    " does not support tool calling",
)

class AgentRunnerError(ValueError):
    """Raised when a child Agent cannot be created or started."""


class HelperReasoningError(AgentRunnerError):
    """The helper's model does not offer the reasoning level asked for (B386)."""


def _short_title(text: str, *, limit: int = 64) -> str:
    title = " ".join(str(text or "").strip().split())
    if not title:
        return "Agent"
    if len(title) <= limit:
        return title
    return title[: limit - 1].rstrip() + "..."


def _strip_leading_symbols(text: str) -> str:
    cleaned = str(text or "").strip()
    while cleaned and not cleaned[0].isalnum():
        cleaned = cleaned[1:].lstrip()
    return cleaned


def _is_runtime_error_text(text: str) -> bool:
    cleaned = _strip_leading_symbols(text)
    if not cleaned:
        return False
    if cleaned.startswith(_RUNTIME_ERROR_TEXT_PREFIXES):
        return True
    return any(fragment in cleaned for fragment in _RUNTIME_ERROR_TEXT_FRAGMENTS)


def _enabled_tool_names(enabled_tool_names: Sequence[str] | None) -> list[str]:
    if enabled_tool_names is not None:
        return [str(name) for name in enabled_tool_names if str(name or "").strip()]
    from row_bot.tools import registry as tool_registry

    return [tool.name for tool in tool_registry.get_enabled_tools()]


def _filter_child_tools(
    enabled_tool_names: Sequence[str],
    profile_snapshot: Mapping[str, Any],
) -> list[str]:
    """Every tool the chat has, as a chat turn gets them (F31): a profile lists no tools. A read-only
    profile's helper is refused every action at dispatch (``profile_policy``); only delegation is
    left out unless the profile allows it."""
    tool_policy = profile_snapshot.get("tool_policy_json") or {}
    if not isinstance(tool_policy, dict):
        tool_policy = {}
    requested = [str(name) for name in enabled_tool_names if str(name or "").strip()]
    if tool_policy.get("allow_delegation"):
        return requested
    return [name for name in requested if name != "agents"]


def _profile_child_skills(
    _parent_skills_override: Sequence[str] | None,
    profile_snapshot: Mapping[str, Any],
) -> list[str]:
    skill_policy = profile_snapshot.get("skill_policy_json") or {}
    if not isinstance(skill_policy, dict):
        skill_policy = {}
    base = [
        str(name)
        for name in skill_policy.get("skills_override") or []
        if str(name or "").strip()
    ]
    deny = {
        str(name)
        for name in skill_policy.get("deny_skills") or []
        if str(name or "").strip()
    }
    return [name for name in base if name not in deny]


def _profile_requires_write_lock(profile_snapshot: Mapping[str, Any]) -> bool:
    tool_policy = profile_snapshot.get("tool_policy_json") or {}
    workspace_policy = profile_snapshot.get("workspace_policy_json") or {}
    if not isinstance(tool_policy, dict):
        tool_policy = {}
    if not isinstance(workspace_policy, dict):
        workspace_policy = {}
    capability = str(tool_policy.get("capability") or "read_only")
    return capability in {"write_capable", "orchestrator"} or bool(
        workspace_policy.get("write_lock_required")
    )


def _profile_workspace_mode(profile_snapshot: Mapping[str, Any]) -> str:
    workspace_policy = profile_snapshot.get("workspace_policy_json") or {}
    if not isinstance(workspace_policy, dict):
        return "auto"
    return str(workspace_policy.get("workspace_mode_default") or "auto")


def _normalize_workspace_mode(value: str, *, default: str = "auto") -> str:
    raw = str(value or "").strip().lower().replace("-", "_")
    if not raw:
        raw = default
    if raw not in {"auto", "read_only", "single_writer", "worktree"}:
        raise AgentRunnerError(f"Unknown child Agent workspace mode: {value}")
    return raw


def _writer_lock_key(
    *,
    developer_workspace_id: str = "",
    parent_thread_id: str = "",
    child_thread_id: str = "",
) -> str:
    if developer_workspace_id:
        return f"developer:{developer_workspace_id}"
    if parent_thread_id:
        return f"thread:{parent_thread_id}"
    return f"thread:{child_thread_id or 'default'}"


def _developer_workspace_supports_auto_worktree(workspace_id: str) -> bool:
    """Return whether an automatic child worktree can use this workspace."""

    if not str(workspace_id or "").strip():
        return False
    try:
        from row_bot.developer.storage import get_workspace
        from row_bot.developer.worktrees import no_copy_reason

        workspace = get_workspace(workspace_id)
        return bool(workspace and not no_copy_reason(workspace.path))
    except Exception:
        return False


OWN_COPY_BLOCKED = ("This chat is on Block, so nothing gets its own copy of the code folder: that makes a new folder and "
                    "a new Git branch.")


def _run_workspace_mode(profile_snapshot: Mapping[str, Any], workspace_mode: str, *, use_worktree: bool,
                        orchestrated: bool, level: str, in_repository: Callable[[], bool]) -> str:
    """How a helper works in its code folder: its own mode, else its profile's."""
    mode = _normalize_workspace_mode(
        workspace_mode, default=_normalize_workspace_mode(_profile_workspace_mode(profile_snapshot)))
    if use_worktree or mode == "worktree":
        return "worktree"
    # Parallel automatic writers must not share a Git checkout. Ordinary folders retain the profile's single-writer
    # lock instead, and on Block, where nothing is written, no copy is made.
    if orchestrated and level != "block" and _profile_requires_write_lock(profile_snapshot) and in_repository():
        return "worktree"
    return mode


def gets_own_copy(*, profile: str, workspace_mode: str, orchestrated: bool, level: str, folder: str) -> bool:
    """Whether a helper started so would get its own Git copy of *folder* (:func:`spawn_agent_run`)."""
    from row_bot.agent_profiles import resolve_profile_for_run
    from row_bot.developer.worktrees import no_copy_reason

    try:
        resolved = resolve_profile_for_run(str(profile or "worker").strip(), parent_approval_mode=level)
        return bool(folder) and _run_workspace_mode(
            resolved["profile_snapshot"], workspace_mode, use_worktree=False, orchestrated=orchestrated,
            level=normalize_approval_mode(resolved["effective_approval_mode"], level),
            in_repository=lambda: not no_copy_reason(folder)) == "worktree"
    except (ValueError, OSError, AgentRunnerError):
        return False  # It can't start: that says why.


def _parent_thread_defaults(parent_thread_id: str) -> dict[str, Any]:
    if not parent_thread_id:
        return {
            "approval_mode": DEFAULT_APPROVAL_MODE,
            "model_override": "",
            "developer_workspace_id": "",
            "project_workspace_id": "",
            "designer_project_id": "",
            "skills_override": None,
        }
    from row_bot.threads import (
        _get_thread_approval_mode,
        _get_thread_developer_workspace,
        _get_thread_model_override,
        _get_thread_project_id,
        _get_thread_project_workspace,
        get_thread_skills_override,
    )

    return {
        "approval_mode": _get_thread_approval_mode(parent_thread_id),
        "model_override": _get_thread_model_override(parent_thread_id),
        "developer_workspace_id": _get_thread_developer_workspace(parent_thread_id),
        "project_workspace_id": _get_thread_project_workspace(parent_thread_id),
        "designer_project_id": _get_thread_project_id(parent_thread_id),
        "skills_override": get_thread_skills_override(parent_thread_id),
    }


def _invoke_agent(
    prompt: str,
    enabled_tool_names: list[str],
    config: dict[str, Any],
    *,
    stop_event: threading.Event,
) -> str | dict:
    from row_bot.agent import invoke_agent

    return invoke_agent(prompt, enabled_tool_names, config, stop_event=stop_event)


def _resume_invoke_agent(
    enabled_tool_names: list[str],
    config: dict[str, Any],
    approved: bool,
    *,
    interrupt_ids: list[str] | None = None,
    resume_values: dict[str, Any] | None = None,
    stop_event: threading.Event,
) -> str | dict:
    from row_bot.agent import resume_invoke_agent

    return resume_invoke_agent(
        enabled_tool_names,
        config,
        approved,
        interrupt_ids=interrupt_ids,
        stop_event=stop_event,
        **({"resume_values": resume_values} if resume_values else {}),
    )


def _is_task_stopped(exc: BaseException) -> bool:
    return exc.__class__.__name__ == "TaskStoppedError"


def _model_reasoning_ref(label: str) -> tuple[str, str, str]:
    """(canonical reasoning ref, selection ref, model id) for a model choice; blanks if it doesn't resolve."""
    if not label:
        return "", "", ""
    try:
        from row_bot.providers.reasoning import canonical_reasoning_model_ref
        from row_bot.providers.resolution import resolve_provider_config

        resolved = resolve_provider_config(label, allow_legacy_local=True)
        return (
            canonical_reasoning_model_ref(resolved.provider_id, resolved.runtime_model),
            resolved.selection_ref,
            resolved.model_id,
        )
    except Exception:
        logger.debug("Model %s did not resolve for a helper's reasoning", label, exc_info=True)
        return "", "", label


def _helper_reasoning(
    parent_thread_id: str, parent_model: str, child_model: str, requested: str,
) -> tuple[str, dict[str, str], Any]:
    """The helper's reasoning ref, what it runs on and its reasoning, refused before anything starts (B386)."""
    from row_bot.models import get_current_model
    from row_bot.providers.reasoning import helper_reasoning

    current = str(get_current_model() or "")
    parent_ref, _, _ = _model_reasoning_ref(parent_model or current)
    child_ref, selection_ref, model_id = _model_reasoning_ref(child_model or current)
    try:
        chosen = helper_reasoning(parent_thread_id, parent_ref, child_ref, requested)
    except ValueError as exc:
        raise HelperReasoningError(str(exc)) from exc
    runs_on = {"model_ref": selection_ref, "model": model_id, "reasoning": chosen.selection.label,
               "not_offered": chosen.not_offered}
    return child_ref, runs_on, chosen


def helper_thinking(run_id: str, recorded: Any = None) -> dict[str, str]:
    """The model and reasoning a helper started with (B386), or {} for an older run.

    ``recorded`` is the event's payload when the caller already read it."""
    payload = recorded
    if payload is None:
        from row_bot.agent_runs import get_agent_events

        payload = next((event.get("payload_json") for event in get_agent_events(run_id, limit=20)
                        if event.get("type") == "reasoning.chosen"), None)
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            payload = None
    if not isinstance(payload, Mapping):
        return {}
    return {key: str(payload.get(key) or "")[:120]
            for key in ("model_ref", "model", "reasoning", "not_offered")}


def thinking_line(thinking: Mapping[str, str]) -> str:
    """"claude-opus-4-8 · High", or "… · Provider default: High isn't offered"."""
    if not thinking:
        return ""
    line = " · ".join(value for value in (thinking.get("model"), thinking.get("reasoning")) if value)
    if thinking.get("not_offered"):
        line += f": {thinking['not_offered']} isn't offered"
    return line


def _delegating_app_scope(parent_thread_id: str, stored: Mapping[str, Any] | None = None) -> dict | None:
    """What an agent a chat starts leaves out: the delegating turn's own exclusions, the ones an earlier
    run of the same work started with (``stored``: a retry or resume keeps the message's focus), and
    always the apps the chat has switched off (for an agent started with /agent, or resumed later, too)."""
    from row_bot.integrations.scope import turn_scope
    from row_bot.threads import get_thread_apps_off
    # The running turn's scope lives with the agent; with no agent loaded there is no turn to inherit from.
    reader = getattr(sys.modules.get("row_bot.agent"), "current_app_scope", None)
    current = (reader() if callable(reader) else None) or {}
    stored = stored or {}
    inherited = {key: sorted({str(name) for name in [*(current.get(key) or []), *(stored.get(key) or [])]})
                 for key in ("exclude_servers", "exclude_tools")} if current or stored else None
    try:
        found = turn_scope(parent_thread_id, "", None, inherited)
    except Exception as exc:
        if inherited or get_thread_apps_off(parent_thread_id):  # Never widen what the chat left out.
            raise AgentRunnerError("This chat's apps could not be read.") from exc
        found = None
    if not found:
        return None
    return {"exclude_servers": found["exclude_servers"], "exclude_tools": found["exclude_tools"], "focus": [], "skills": []}


def _build_child_config(
    *,
    run_id: str,
    child_thread_id: str,
    approval_mode: str,
    model_override: str = "",
    developer_workspace_id: str = "",
    designer_project_id: str = "",
    parent_thread_id: str = "",
    parent_run_id: str = "",
    profile_snapshot: Mapping[str, Any],
    app_scope: Mapping[str, Any] | None = None,
    person_rules: Mapping[str, Any] | None = None,
    turn_kind: str = "",
    level_limit: str = "",
) -> dict[str, Any]:
    configurable = {
        "thread_id": child_thread_id,
        "runtime_surface": "agent_child",
        "runtime_mode": "agent",
        "approval_mode": approval_mode,
        # A choice of a level counts for the agent from when it counted for the turn that starts it.
        "approval_turn": {"since": _delegating_since()},
        "agent_profile_id": str(profile_snapshot.get("id") or ""),
        "agent_profile_snapshot": dict(profile_snapshot),
        "parent_thread_id": parent_thread_id,
        "parent_run_id": parent_run_id,
        "agent_run_id": run_id,
    }
    if model_override:
        configurable["model_override"] = model_override
    if developer_workspace_id:
        configurable["developer_workspace_id"] = developer_workspace_id
    if designer_project_id:
        configurable["designer_project_id"] = designer_project_id
    if app_scope:  # The apps the delegating turn left out stay out for its agent too.
        configurable["app_scope"] = dict(app_scope)
    if person_rules:  # A workflow's "Always ask me" goes with every agent it starts (N9).
        configurable["person_rules"] = dict(person_rules)
    if turn_kind:  # What a workflow's run starts is the run's too: nobody is there.
        configurable["turn_kind"] = turn_kind
    if level_limit:  # So is the level another conversation's message holds that turn to.
        configurable["level_limit"] = level_limit
    return {"configurable": configurable}


def _delegating_since() -> int:
    from row_bot import turn_approval

    reader = getattr(sys.modules.get("row_bot.agent"), "get_active_runtime_context", None)
    turn = (reader().get("approval_turn") if callable(reader) else None) or {}
    return turn["since"] if isinstance(turn.get("since"), int) else turn_approval.number()


def _delegating_person_rules(given: Mapping[str, Any] | None) -> dict | None:
    """The "Always ask me" rules an agent starts with: those given, else the running turn's."""
    if given is not None:
        return dict(given) if given else None
    reader = getattr(sys.modules.get("row_bot.agent"), "current_person_rules", None)
    return reader() if callable(reader) else None


def _delegating_turn_kind(given: str | None) -> str:
    """What started the turn an agent works for: the one given (a retry's own turn), else the running turn's."""
    if given is not None:
        return str(given)
    reader = getattr(sys.modules.get("row_bot.agent"), "current_turn_kind", None)
    return str(reader() or "") if callable(reader) else ""


def _delegating_level_limit(given: str | None) -> str:
    """The limit of the turn an agent works for: the one given (a retry's own turn), else the running turn's; both,
    when both have one, is the stricter."""
    from row_bot.approval_policy import stricter_approval_mode

    reader = getattr(sys.modules.get("row_bot.agent"), "current_level_limit", None)
    limits = [limit for limit in (str(given or ""), str(reader() or "") if callable(reader) else "") if limit]
    return stricter_approval_mode(limits[0], limits[-1]) if limits else ""


def spawn_agent_run(
    objective: str,
    *,
    parent_thread_id: str = "",
    parent_run_id: str = "",
    parent_message_id: str = "",
    profile: str = "",
    agent_profile_id: str = "",
    display_name: str = "",
    context: str = "",
    context_mode: str = "",
    enabled_tool_names: Sequence[str] | None = None,
    model_override: str = "",
    approval_mode: str = "",
    developer_workspace_id: str = "",
    workspace_mode: str = "",
    use_worktree: bool = False,
    orchestration_id: str = "",
    orchestration_required: bool = True,
    orchestration_dependencies: Sequence[str] | None = None,
    orchestration_attempt: int = 1,
    retry_of_run_id: str = "",
    app_scope: Mapping[str, Any] | None = None,
    reasoning: str = "",
    wait: bool = False,
    timeout: float | None = None,
    person_rules: Mapping[str, Any] | None = None,
    turn_kind: str | None = None,
    level_limit: str | None = None,
) -> dict[str, Any]:
    """Create and start a single child Agent run. ``app_scope``: what an earlier run of this work left out
    of the apps (a retry or resume), kept as well as anything the chat leaves out now. ``person_rules`` and
    ``turn_kind``: the rules and the kind of the turn it works for, when that isn't the one running now."""
    objective = str(objective or "").strip()
    if not objective:
        raise AgentRunnerError("Child Agent objective cannot be empty.")

    def _parent_deletion_started() -> bool:
        if not parent_thread_id:
            return False
        from row_bot.thread_cleanup import is_thread_deleting
        from row_bot.threads import _thread_exists

        return is_thread_deleting(parent_thread_id) or not _thread_exists(
            parent_thread_id
        )

    if _parent_deletion_started():
        raise AgentRunnerError(
            "The parent conversation was deleted before the child Agent could start."
        )

    parent_defaults = _parent_thread_defaults(parent_thread_id)
    parent_approval = normalize_approval_mode(
        approval_mode or parent_defaults["approval_mode"],
        DEFAULT_APPROVAL_MODE,
    )
    profile_ref = str(agent_profile_id or profile or "worker").strip()
    from row_bot.agent_profiles import resolve_profile_for_run

    resolved_profile = resolve_profile_for_run(
        profile_ref,
        parent_approval_mode=parent_approval,
    )
    profile_snapshot = resolved_profile["profile_snapshot"]
    effective_approval = normalize_approval_mode(
        resolved_profile["effective_approval_mode"],
        parent_approval,
    )
    model = str(model_override or parent_defaults["model_override"] or "")
    parent_developer_workspace_id = str(
        developer_workspace_id or parent_defaults["developer_workspace_id"] or ""
    )
    requires_write_lock = _profile_requires_write_lock(profile_snapshot)
    effective_workspace_mode = _run_workspace_mode(
        profile_snapshot, workspace_mode, use_worktree=use_worktree, orchestrated=bool(orchestration_id),
        level=effective_approval,
        in_repository=lambda: _developer_workspace_supports_auto_worktree(parent_developer_workspace_id))
    if effective_workspace_mode == "worktree" and parent_approval == "block":
        raise AgentRunnerError(OWN_COPY_BLOCKED)

    from row_bot.agent_context import build_child_agent_prompt
    from row_bot.agent_runs import (
        append_agent_event,
        create_agent_run,
        create_agent_run_edge,
        get_agent_run,
    )
    from row_bot.agent_settings import load_agent_runtime_settings
    from row_bot.threads import create_thread, incognito_state, set_thread_skills_override
    from row_bot.chat_projects import project_of

    run_id = uuid.uuid4().hex[:12]
    parent_run = get_agent_run(parent_run_id) if parent_run_id else None
    if parent_run_id and not parent_run:
        raise AgentRunnerError("The parent Agent Run does not exist.")
    depth = int((parent_run or {}).get("depth") or 0) + 1
    root_run_id = (
        str((parent_run or {}).get("root_run_id") or (parent_run or {}).get("id") or "")
        or run_id
    )
    runtime_settings = load_agent_runtime_settings()
    if depth > runtime_settings.max_spawn_depth:
        raise AgentRunnerError(
            f"Nested Agent depth {depth} exceeds the configured maximum of "
            f"{runtime_settings.max_spawn_depth}."
        )
    # Read before anything is created, so a refusal leaves nothing behind.
    app_scope = _delegating_app_scope(parent_thread_id, app_scope) if parent_thread_id else None
    # A helper thinks as the conversation does unless it was given a level (B386).
    child_model_ref, runs_on, thinking = _helper_reasoning(
        parent_thread_id, str(parent_defaults["model_override"] or ""), model, reasoning,
    )
    effective_developer_workspace_id = parent_developer_workspace_id
    workspace_path = ""
    worktree_allocation: dict[str, Any] | None = None
    if effective_workspace_mode == "worktree":
        if not parent_developer_workspace_id:
            raise AgentRunnerError(
                "Worktree requires a git-backed Developer workspace. Choose a repo before starting this child Agent."
            )
        try:
            from row_bot.developer.worktrees import allocate_agent_worktree

            worktree_allocation = allocate_agent_worktree(
                run_id,
                parent_developer_workspace_id,
                objective=objective,
                parent_thread_id=parent_thread_id,
            )
        except Exception as exc:
            raise AgentRunnerError(str(exc)) from exc
        if str(worktree_allocation.get("status") or "") != "active":
            raise AgentRunnerError(
                str(worktree_allocation.get("error") or "Failed to create Worktree.")
            )
        effective_developer_workspace_id = str(
            worktree_allocation.get("worktree_workspace_id") or ""
        )
        workspace_path = str(worktree_allocation.get("worktree_path") or "")
        if not effective_developer_workspace_id or not workspace_path:
            raise AgentRunnerError("Worktree did not return a usable workspace.")

    packet = build_child_agent_prompt(
        objective=objective,
        profile_snapshot=profile_snapshot,
        context=context,
        context_mode=context_mode,
        parent_thread_id=parent_thread_id,
        parent_run_id=parent_run_id,
        model_override=model,
    )
    child_display = display_name or f"{profile_snapshot.get('display_name', 'Agent')}: {_short_title(objective, limit=42)}"
    child_thread_id = create_thread(
        child_display,
        thread_type="agent_child",
        project_id=str(parent_defaults.get("designer_project_id") or ""),
        developer_workspace_id=effective_developer_workspace_id,
        project_workspace_id=str(
            (worktree_allocation or {}).get("project_workspace_id")
            or parent_defaults.get("project_workspace_id")
            or parent_developer_workspace_id
        ),
        approval_mode=effective_approval,
        model_override=model,
        agent_profile_id=str(profile_snapshot.get("id") or ""),
        agent_profile_slug=str(profile_snapshot.get("slug") or ""),
        seed_default_skills=False,
        # A helper started from an incognito chat is incognito too (N11).
        incognito=bool(parent_thread_id) and incognito_state(parent_thread_id).incognito,
        # A helper works in its chat's project (5.6), as a goal's agents do.
        chat_project_id=project_of(parent_thread_id) if parent_thread_id else "",
    )
    if child_model_ref and not thinking.selection.is_default:
        from row_bot.threads import set_thread_reasoning_selection

        set_thread_reasoning_selection(child_thread_id, child_model_ref, thinking.selection.to_json())
    child_skills = _profile_child_skills(parent_defaults["skills_override"], profile_snapshot)
    set_thread_skills_override(child_thread_id, child_skills)
    if parent_thread_id:
        from row_bot import conversation_documents
        from row_bot.conversation_resources import inherit_bindings, list_bindings
        try:
            # It searches only the documents its chat is about (5.6 H3).
            conversation_documents.inherit(parent_thread_id, child_thread_id)
            parent_resources = list_bindings(parent_thread_id)
            child_resources = list_bindings(child_thread_id)
            inherit_bindings(parent_thread_id, child_thread_id,
                             expected_parent_revision=parent_resources.revision,
                             expected_child_revision=child_resources.revision,
                             preserve_child_workspace=True)
        except Exception as exc:
            # No run owns this new metadata yet; do not leave a ghost child
            # when its parent's resource snapshot can no longer be inherited.
            from row_bot.thread_cleanup import _purge_owned_state, _clear_in_memory_state
            _purge_owned_state(child_thread_id)
            _clear_in_memory_state(child_thread_id)
            if worktree_allocation:
                from row_bot.developer.worktrees import get_worktree_for_workspace, cleanup_thread_developer_state
                allocation = get_worktree_for_workspace(effective_developer_workspace_id)
                if (allocation and allocation.get("owner_kind") == "agent_run"
                        and allocation.get("owner_id") == run_id):
                    cleanup_thread_developer_state(child_thread_id,
                        workspace_id=effective_developer_workspace_id,
                        project_workspace_id=str(allocation.get("project_workspace_id") or ""),
                        owned_agent_run_id=run_id)
            raise AgentRunnerError("Child resources could not be inherited safely.") from exc

    child_tools = _filter_child_tools(
        _enabled_tool_names(enabled_tool_names),
        profile_snapshot,
    )
    write_lock_key = (
        _writer_lock_key(
            developer_workspace_id=effective_developer_workspace_id,
            parent_thread_id=parent_thread_id,
            child_thread_id=child_thread_id,
        )
        if requires_write_lock
        else ""
    )
    config = _build_child_config(
        run_id=run_id,
        child_thread_id=child_thread_id,
        approval_mode=effective_approval,
        model_override=model,
        developer_workspace_id=effective_developer_workspace_id,
        designer_project_id=str(parent_defaults.get("designer_project_id") or ""),
        parent_thread_id=parent_thread_id,
        parent_run_id=parent_run_id,
        profile_snapshot=profile_snapshot,
        app_scope=app_scope,
        person_rules=_delegating_person_rules(person_rules),
        turn_kind=_delegating_turn_kind(turn_kind),
        level_limit=_delegating_level_limit(level_limit),
    )
    run = create_agent_run(
        run_id=run_id,
        kind="subagent",
        status="queued",
        parent_run_id=parent_run_id,
        root_run_id=root_run_id,
        parent_thread_id=parent_thread_id,
        parent_message_id=parent_message_id,
        thread_id=child_thread_id,
        depth=depth,
        profile_id=str(profile_snapshot.get("id") or ""),
        profile_snapshot_json=profile_snapshot,
        display_name=child_display,
        prompt=objective,
        context_mode=packet["mode"],
        context_summary=packet["summary"],
        model_override=model,
        tools_override=child_tools,
        skills_override=child_skills,
        approval_mode=effective_approval,
        workspace_id=effective_developer_workspace_id,
        workspace_path=workspace_path,
        workspace_mode=effective_workspace_mode,
        write_lock_key=write_lock_key,
        app_scope_json=app_scope,
    )
    if _parent_deletion_started():
        from row_bot.agent_runs import cleanup_thread_agent_runs
        from row_bot.thread_cleanup import delete_thread

        delete_thread(child_thread_id)
        cleanup_thread_agent_runs(parent_thread_id)
        raise AgentRunnerError(
            "The parent conversation was deleted before the child Agent could start."
        )
    if parent_run_id:
        create_agent_run_edge(parent_run_id, run_id, "spawned_by_tool")
    if worktree_allocation:
        append_agent_event(
            run_id,
            "workspace.worktree_allocated",
            {
                "parent_workspace_id": parent_developer_workspace_id,
                "workspace_id": effective_developer_workspace_id,
                "workspace_path": workspace_path,
                "branch_name": worktree_allocation.get("branch_name", ""),
                "seeded_from_current_changes": bool(
                    (worktree_allocation.get("metadata_json") or {}).get("seeded_from_current_changes")
                ),
            },
            visibility="user_visible",
        )
    append_agent_event(
        run_id,
        "reasoning.chosen",
        runs_on,
        visibility="user_visible",
    )
    append_agent_event(
        run_id,
        "context.packed",
        {
            "mode": packet["mode"],
            "fallback": packet.get("fallback", ""),
            "message_count": packet.get("message_count", "0"),
            "estimated_tokens": packet.get("estimated_tokens", "0"),
        },
        visibility="internal",
    )
    if orchestration_id:
        from row_bot.agent_orchestrator import register_member

        register_member(
            orchestration_id,
            run_id,
            required=orchestration_required,
            dependency_run_ids=orchestration_dependencies,
            attempt=orchestration_attempt,
            retry_of_run_id=retry_of_run_id,
        )

    stop_event = threading.Event()
    thread = generation_registry.thread(
        target=_run_agent_thread,
        args=(
            run_id,
            packet["prompt"],
            child_tools,
            config,
            stop_event,
            requires_write_lock,
            write_lock_key,
            objective,
        ),
        conversation_id=str(config["configurable"]["thread_id"]),
        stop_event=stop_event,
        domain="agent",
        domain_id=run_id,
        resource_context=True,
        on_entry_failure=lambda exc: _agent_entry_failed(run_id, exc),
        name=f"agent-run-{run_id}",
    )
    with _ACTIVE_LOCK:
        _ACTIVE_AGENT_RUNS[run_id] = {
            "thread": thread,
            "stop_event": stop_event,
            "started_at": datetime.now().isoformat(),
        }
    thread.start()
    if wait:
        # The turn that waits owns this helper, which is in no group: a Stop ends both, also after the wait's timeout.
        from row_bot.cancellation import current_cancellation_scope

        scope = current_cancellation_scope()
        keep_going = scope.register(lambda: stop_agent_run(run_id), "waited-for helper") if scope else None
        thread.join(timeout=timeout)
        if keep_going is not None and not thread.is_alive():
            keep_going()
        return wait_for_agent_run(run_id, timeout=0)
    return run


def _interrupt_message(display_name: str, interrupts: list[dict[str, Any]]) -> str:
    try:
        from row_bot.approval_messages import compact_message, normalize_interrupts

        payload = normalize_interrupts(interrupts, source_label=display_name or "Child Agent")
        message = compact_message(payload)
        if message:
            return message
    except Exception:
        logger.debug("Could not build compact child approval message", exc_info=True)
    details: list[str] = []
    for intr in interrupts:
        tool = str(intr.get("tool") or "tool")
        desc = str(intr.get("description") or "").strip()
        details.append(desc or f"Tool '{tool}' needs approval")
    suffix = "; ".join(details) if details else "Approval is required to continue."
    return f"{display_name or 'Child Agent'} needs approval: {suffix}"


def _pause_agent_for_approval(
    run_id: str,
    result: dict[str, Any],
    config: dict[str, Any],
    enabled_tool_names: list[str],
) -> None:
    from row_bot.agent_runs import get_agent_run, save_agent_resume_state
    from row_bot.channels.thread_notifications import notify_agent_run_approval
    from row_bot.tasks import create_approval_request
    from row_bot.approval_messages import compact_message, normalize_interrupts

    run = get_agent_run(run_id) or {}
    interrupts = result.get("interrupts") or []
    if not isinstance(interrupts, list):
        interrupts = []
    configurable = config.get("configurable") or {}
    source_label = str(run.get("display_name") or "Child Agent")
    parent_thread_id = str(run.get("parent_thread_id") or "")
    from row_bot.questions import question_item
    from row_bot.tasks import PERSON_APPROVAL_TIMEOUT_MINUTES, _person_only_interrupt

    held = _person_only_interrupt(interrupts)
    # A card only the person answers is asked by itself, as in a chat (B412, B415): the helper's notice
    # names that one action, and what waits beside it asks again once it is answered.
    asked = [held] if held and question_item(interrupts) is None else interrupts
    approval_payload = normalize_interrupts(
        asked,
        source_label=source_label,
        agent_run_id=run_id,
        parent_thread_id=parent_thread_id,
    )
    message = compact_message(approval_payload) or _interrupt_message(source_label, interrupts)
    resume_state = {
        "config": config,
        "enabled_tool_names": enabled_tool_names,
        "interrupts": interrupts,
        "approval_payload": approval_payload,
        "external_discovery_active": any(
            bool(item.get("external_discovery_active"))
            for item in interrupts
            if isinstance(item, dict)
        ),
    }
    if held:
        # The workflow's own "Always ask me" card (N9): only the person answers it, bound to its details.
        resume_state["person_binding"] = str(held["binding"])
        approval_payload = {**approval_payload, "person_only": True, "binding": str(held["binding"]),
                            "card": held.get("card") or {}}
    resume_token, approval_id = create_approval_request(
        run_id=run_id,
        task_id="",
        step_id="agent_interrupt",
        message=message,
        agent_run_id=run_id,
        resume_kind="agent_run",
        source_label=source_label,
        source_thread_id=str(configurable.get("thread_id") or run.get("thread_id") or ""),
        parent_thread_id=parent_thread_id,
        approval_payload_json=approval_payload,
        timeout_minutes=PERSON_APPROVAL_TIMEOUT_MINUTES if held else 0,
    )
    resume_state["resume_token"] = resume_token
    resume_state["approval_id"] = approval_id
    save_agent_resume_state(
        run_id,
        resume_state,
        status="waiting_approval",
        status_message="Waiting for approval",
    )
    notify_agent_run_approval(approval_id)
    # An open page of the agent's own thread shows its paused turn (B186).
    _conversation_changed(str(configurable.get("thread_id") or run.get("thread_id") or ""))


def _conversation_changed(thread_id: str) -> None:
    if not thread_id:
        return
    try:
        from row_bot.application.client_platform import client_platform_service

        client_platform_service.conversation_changed(thread_id)
    except Exception:
        logger.debug("Could not tell open pages about %s", thread_id, exc_info=True)


def observe_child_step(run_id: str, thread_id: str, update: Any) -> None:
    """A running helper finished a step (F16).

    Its open conversation re-reads the checkpoint, so each tool call and message
    shows as it happens instead of only at the end, and a new tool call becomes
    the one line its parent's Agents list shows ("Searching the web · ...").
    """
    from row_bot.agent_runs import append_agent_event, record_agent_run_activity
    from row_bot.application.conversation_traces import canonical_tool_name, safe_tool_input

    calls = [
        call
        for node in (update.values() if isinstance(update, Mapping) else ())
        if isinstance(node, Mapping)
        for message in node.get("messages") or ()
        for call in getattr(message, "tool_calls", None) or ()
    ]
    if calls:
        latest = calls[-1]
        tool = canonical_tool_name(latest.get("name"))
        if record_agent_run_activity(run_id, tool, safe_tool_input(latest.get("args"))):
            append_agent_event(run_id, "step.started", {"tool": tool}, visibility="internal")
    _conversation_changed(thread_id)


def _agent_entry_failed(run_id: str, exc: BaseException) -> None:
    """Finish domain state when cancellation/resource gates reject entry."""
    from row_bot.agent_runs import finish_agent_run
    from row_bot.cancellation import current_cancellation_scope
    scope = current_cancellation_scope()
    stopped = isinstance(exc, InterruptedError) or bool(scope and scope.is_cancelled())
    try:
        finish_agent_run(run_id, "stopped" if stopped else "failed",
                         status_message="Stop requested before dispatch" if stopped else "Execution resources are unavailable")
    finally:
        try:
            _release_child_capacity(run_id)
        finally:
            with _ACTIVE_LOCK:
                _ACTIVE_AGENT_RUNS.pop(run_id, None)


def _with_task_note(config: dict[str, Any], kind: str, text: str) -> dict[str, Any]:
    """The same config, marking this input as the agent's task or guidance.

    The model reads the full handoff prompt; the child thread shows the short
    text as a note instead of the prompt as the person's bubble (B167).
    """
    configurable = dict(config.get("configurable") or {})
    configurable["platform_task_note"] = {"kind": kind, "text": text}
    return {**config, "configurable": configurable}


def _run_agent_thread(
    run_id: str,
    prompt: str,
    enabled_tool_names: list[str],
    config: dict[str, Any],
    stop_event: threading.Event,
    requires_write_lock: bool = False,
    write_lock_key: str = "",
    task_text: str = "",
) -> None:
    from row_bot.agent_runs import (
        append_agent_event,
        finish_agent_run,
        pending_parent_message_records,
        acknowledge_parent_messages,
        get_agent_run,
        release_agent_write_lock,
        start_agent_run,
    )

    lock_acquired = False
    capacity_acquired = False
    timeout_timer: threading.Timer | None = None
    try:
        try:
            from row_bot.agent_orchestrator import wait_for_dependencies

            if not wait_for_dependencies(run_id, stop_event):
                finish_agent_run(
                    run_id,
                    "stopped",
                    status_message="Stop requested while waiting for dependencies",
                )
                return
        except ImportError:
            pass
        configurable = config.get("configurable") or {}
        parent_key = str(
            configurable.get("parent_run_id")
            or configurable.get("parent_thread_id")
            or "top-level"
        )
        capacity_acquired = _acquire_child_capacity(
            run_id, parent_key, stop_event,
            write_lock_key=write_lock_key if requires_write_lock else "",
            thread_id=str(configurable.get("thread_id") or ""),
            workspace_id=str(configurable.get("developer_workspace_id") or ""),
        )
        if not capacity_acquired:
            finish_agent_run(run_id, "stopped", status_message="Stop requested while queued")
            return
        lock_acquired = bool(capacity_acquired and requires_write_lock)
        start_agent_run(run_id)
        timeout_timer = _arm_child_timeout(run_id, stop_event)
        append_agent_event(
            run_id,
            "turn.started",
            {"thread_id": (config.get("configurable") or {}).get("thread_id", "")},
        )
        parent_records = pending_parent_message_records(run_id)
        parent_messages = [item["content"] for item in parent_records]
        shown_task = task_text
        if parent_messages:
            joined = "\n".join(f"- {message}" for message in parent_messages)
            prompt = f"{prompt}\n\n[Parent follow-up before start]\n{joined}"
            shown_task = "\n\n".join(part for part in (task_text, "\n".join(parent_messages)) if part)
            append_agent_event(
                run_id,
                "parent.messages.applied",
                {"count": len(parent_messages)},
                visibility="internal",
            )
        result = _invoke_agent(
            prompt,
            enabled_tool_names,
            _with_task_note(config, "agent_task", shown_task) if shown_task else config,
            stop_event=stop_event,
        )
        if not stop_event.is_set():
            acknowledge_parent_messages(run_id, [item["id"] for item in parent_records])
        if not stop_event.is_set() and not (
            isinstance(result, dict)
            and result.get("type") in {"interrupt", "error", "terminal"}
        ):
            follow_up_records = pending_parent_message_records(run_id)
            follow_ups = [item["content"] for item in follow_up_records]
            if follow_ups:
                follow_up_prompt = (
                    "[Parent guidance received at the next safe boundary]\n"
                    + "\n".join(f"- {message}" for message in follow_ups)
                    + "\n\nUpdate or verify your result in light of this guidance."
                )
                append_agent_event(
                    run_id,
                    "parent.messages.applied",
                    {"count": len(follow_ups), "boundary": "post_turn"},
                    visibility="internal",
                )
                result = _invoke_agent(
                    follow_up_prompt,
                    enabled_tool_names,
                    _with_task_note(config, "agent_guidance", "\n".join(follow_ups)),
                    stop_event=stop_event,
                )
                if not stop_event.is_set():
                    acknowledge_parent_messages(run_id, [item["id"] for item in follow_up_records])
        if _child_timed_out(run_id):
            finish_agent_run(
                run_id,
                "timed_out",
                status_message="Child Agent active-time limit reached",
                terminal_reason="timeout",
            )
            return
        if stop_event.is_set() or (get_agent_run(run_id) or {}).get("stop_requested"):
            finish_agent_run(run_id, "stopped", status_message="Stop requested")
            return
        if isinstance(result, dict) and result.get("type") == "interrupt":
            _pause_agent_for_approval(run_id, result, config, enabled_tool_names)
            return
        if isinstance(result, dict) and result.get("type") == "error":
            message = str(result.get("error") or result.get("message") or "Agent resume failed.")
            finish_agent_run(run_id, "failed", error=message, status_message=message)
            return
        if isinstance(result, dict) and result.get("type") == "terminal":
            message = str(result.get("message") or "Agent stopped incomplete.")
            terminal_reason = str(result.get("terminal_reason") or "")
            finish_agent_run(
                run_id,
                "blocked",
                summary=message,
                result_json={"response": message, "complete": False},
                error=message,
                status_message=message,
                terminal_reason=terminal_reason,
            )
            return
        text = str(result or "")
        if _is_runtime_error_text(text):
            finish_agent_run(
                run_id,
                "failed",
                summary=text,
                result_json={"response": text},
                error=text,
                status_message=text,
            )
            return
        append_agent_event(run_id, "turn.completed", {"length": len(text)})
        finish_agent_run(
            run_id,
            "completed",
            summary=text,
            result_json={"response": text},
        )
    except BaseException as exc:
        if _child_timed_out(run_id):
            finish_agent_run(
                run_id,
                "timed_out",
                error=str(exc),
                status_message="Child Agent active-time limit reached",
                terminal_reason="timeout",
            )
        elif _is_task_stopped(exc) or stop_event.is_set():
            finish_agent_run(run_id, "stopped", status_message="Stop requested")
        else:
            finish_agent_run(
                run_id,
                "failed",
                error=str(exc),
                status_message=str(exc),
            )
    finally:
        if timeout_timer is not None:
            timeout_timer.cancel()
        try:
            if lock_acquired:
                release_agent_write_lock(run_id=run_id)
        finally:
            try:
                if capacity_acquired:
                    _release_child_capacity(run_id)
            finally:
                with _ACTIVE_LOCK:
                    _ACTIVE_AGENT_RUNS.pop(run_id, None)
                # An open page of the agent's thread shows how it ended (B186).
                _conversation_changed(str((config.get("configurable") or {}).get("thread_id") or ""))


def _resume_interrupt_ids(resume_state: Mapping[str, Any]) -> list[str]:
    """The ids of the interrupts a paused helper waits on, once each, in order."""
    interrupt_ids: list[str] = []
    for intr in resume_state.get("interrupts", []):
        if not isinstance(intr, dict):
            continue
        raw_id = intr.get("__interrupt_id") or intr.get("id")
        if raw_id and str(raw_id) not in interrupt_ids:
            interrupt_ids.append(str(raw_id))
    return interrupt_ids


def resume_agent_run(
    run_id: str,
    *,
    resume_token: str = "",
    approved: bool = True,
    resume_values: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Resume or stop an interrupted child Agent after approval response.

    ``resume_values``: the helper asked a question (N4) and this is the answer (or a skip) for that question's
    own interrupt. The helper always goes on: skipping a question never stops it, and an action asked beside
    the question asks again for itself. A card only the person answers (an incognito memory write, N11) is
    answered for itself the same way when other actions wait beside it.
    """
    from row_bot.agent_runs import append_agent_event, finish_agent_run, get_agent_run, level_to_resume_on
    from row_bot.tools.approval_gate import asked_alone, bound_answer

    run = get_agent_run(run_id)
    if not run:
        return None
    # The answered card leaves an open page of the agent's thread (B186).
    _conversation_changed(str(run.get("thread_id") or ""))
    try:
        from row_bot.agent_orchestrator import (
            get_member_for_run,
            get_orchestration,
            record_thread_event,
        )

        member = get_member_for_run(run_id)
        orchestration = (
            get_orchestration(str(member.get("orchestration_id") or ""))
            if member
            else None
        )
        if orchestration and int(orchestration.get("orchestration_version") or 0) >= 2:
            approval_id = str(
                (run.get("resume_state_json") or {}).get("approval_id") or "approval"
            )
            record_thread_event(
                str(orchestration["id"]),
                kind="child_approval_resolved",
                content=(
                    f"Child {run_id}'s question was answered." if resume_values else
                    f"Approval for child {run_id} was "
                    f"{'approved' if approved else 'denied'}."
                ),
                run_id=run_id,
                source_event_id=(
                    f"run:{run_id}:approval:{approval_id}:"
                    f"{'approved' if approved else 'denied'}"
                ),
                payload={
                    "run_id": run_id,
                    "approved": bool(approved),
                    "approval_id": approval_id,
                },
            )
    except Exception:
        logger.debug("Could not publish child approval resolution", exc_info=True)
    resume_state = run.get("resume_state_json") or {}
    interrupt_ids = _resume_interrupt_ids(resume_state)
    binding = str(resume_state.get("person_binding") or "")
    if binding and not resume_values:
        # A card only the person answers was asked by itself, as in a chat (B412, B415): this answer is that
        # card's alone, so a Don't save never stops the helper, and what waited beside it (another incognito
        # memory write, say) asks again for itself, on its own card.
        alone_id =str((asked_alone(resume_state.get("interrupts")) or {}).get("__interrupt_id") or "")
        if len(interrupt_ids) > 1 and alone_id in interrupt_ids:
            resume_values = {alone_id: bound_answer(True, binding) if approved else False}
    if not approved and not resume_values:
        append_agent_event(
            run_id,
            "approval.resolved",
            {"approved": False, "resume_token": resume_token},
        )
        run = finish_agent_run(
            run_id,
            "stopped",
            status_message="Approval denied by user",
        )
        return run
    config = resume_state.get("config")
    enabled_tool_names = resume_state.get("enabled_tool_names")
    if not isinstance(config, dict) or not isinstance(enabled_tool_names, list):
        return finish_agent_run(
            run_id,
            "failed",
            error="Missing Agent resume state",
            status_message="Missing Agent resume state",
        )
    config = dict(config)
    configurable = dict(config.get("configurable") or {})
    configurable["external_discovery_active"] = bool(
        resume_state.get("external_discovery_active")
    )
    configurable["approval_mode"] = level_to_resume_on(
        str(run.get("parent_thread_id") or ""), configurable.get("approval_mode"))
    config["configurable"] = configurable
    append_agent_event(
        run_id,
        "approval.resolved",
        {"approved": bool(approved), "resume_token": resume_token},
    )
    stop_event = threading.Event()
    answer: Any = True
    if binding:
        # The person's approval of exactly what their card showed (N9).
        answer = bound_answer(True, binding)
    thread = generation_registry.thread(
        target=_resume_agent_thread,
        args=(run_id, enabled_tool_names, config, interrupt_ids, stop_event, resume_values, answer),
        conversation_id=str(config["configurable"]["thread_id"]),
        stop_event=stop_event,
        domain="agent",
        domain_id=run_id,
        resource_context=True,
        on_entry_failure=lambda exc: _agent_entry_failed(run_id, exc),
        name=f"agent-resume-{run_id}",
    )
    with _ACTIVE_LOCK:
        _ACTIVE_AGENT_RUNS[run_id] = {
            "thread": thread,
            "stop_event": stop_event,
            "started_at": datetime.now().isoformat(),
        }
    thread.start()
    return get_agent_run(run_id)


def _resume_agent_thread(
    run_id: str,
    enabled_tool_names: list[str],
    config: dict[str, Any],
    interrupt_ids: list[str],
    stop_event: threading.Event,
    resume_values: dict[str, Any] | None = None,
    answer: Any = True,
) -> None:
    from row_bot.agent_runs import (
        append_agent_event,
        finish_agent_run,
        get_agent_run,
        release_agent_write_lock,
        start_agent_run,
    )

    lock_acquired = False
    capacity_acquired = False
    timeout_timer: threading.Timer | None = None
    try:
        run = get_agent_run(run_id) or {}
        parent_key = str(run.get("parent_run_id") or run.get("parent_thread_id") or "top-level")
        write_lock_key = str(run.get("write_lock_key") or "")
        capacity_acquired = _acquire_child_capacity(
            run_id, parent_key, stop_event, write_lock_key=write_lock_key,
            thread_id=str(run.get("thread_id") or ""), workspace_id=str(run.get("workspace_id") or ""),
        )
        if not capacity_acquired:
            finish_agent_run(run_id, "stopped", status_message="Stop requested while queued")
            return
        lock_acquired = bool(capacity_acquired and write_lock_key)
        start_agent_run(run_id)
        timeout_timer = _arm_child_timeout(run_id, stop_event)
        result = _resume_invoke_agent(
            enabled_tool_names,
            config,
            answer,
            interrupt_ids=interrupt_ids or None,
            stop_event=stop_event,
            **({"resume_values": resume_values} if resume_values else {}),
        )
        if not stop_event.is_set() and not (
            isinstance(result, dict)
            and result.get("type") in {"interrupt", "error", "terminal"}
        ):
            try:
                from row_bot.agent_runs import (
                    acknowledge_parent_messages,
                    pending_parent_message_records,
                )

                follow_up_records = pending_parent_message_records(run_id)
                follow_ups = [item["content"] for item in follow_up_records]
                if follow_ups:
                    result = _invoke_agent(
                        "[Parent guidance received after approval]\n"
                        + "\n".join(f"- {message}" for message in follow_ups)
                        + "\n\nUpdate or verify your result in light of this guidance.",
                        enabled_tool_names,
                        _with_task_note(config, "agent_guidance", "\n".join(follow_ups)),
                        stop_event=stop_event,
                    )
                    if not stop_event.is_set():
                        acknowledge_parent_messages(run_id, [item["id"] for item in follow_up_records])
            except Exception:
                logger.debug("Could not apply Agent guidance after approval", exc_info=True)
        if _child_timed_out(run_id):
            finish_agent_run(
                run_id,
                "timed_out",
                status_message="Child Agent active-time limit reached",
                terminal_reason="timeout",
            )
            return
        if stop_event.is_set() or (get_agent_run(run_id) or {}).get("stop_requested"):
            finish_agent_run(run_id, "stopped", status_message="Stop requested")
            return
        if isinstance(result, dict) and result.get("type") == "interrupt":
            _pause_agent_for_approval(run_id, result, config, enabled_tool_names)
            return
        if isinstance(result, dict) and result.get("type") == "error":
            message = str(result.get("error") or result.get("message") or "Agent resume failed.")
            finish_agent_run(run_id, "failed", error=message, status_message=message)
            return
        if isinstance(result, dict) and result.get("type") == "terminal":
            message = str(result.get("message") or "Agent stopped incomplete.")
            terminal_reason = str(result.get("terminal_reason") or "")
            finish_agent_run(
                run_id,
                "blocked",
                summary=message,
                result_json={"response": message, "resumed": True, "complete": False},
                error=message,
                status_message=message,
                terminal_reason=terminal_reason,
            )
            return
        text = str(result or "")
        if _is_runtime_error_text(text):
            finish_agent_run(
                run_id,
                "failed",
                summary=text,
                result_json={"response": text, "resumed": True},
                error=text,
                status_message=text,
            )
            return
        append_agent_event(run_id, "turn.completed", {"length": len(text), "resumed": True})
        finish_agent_run(
            run_id,
            "completed",
            summary=text,
            result_json={"response": text, "resumed": True},
        )
    except BaseException as exc:
        if _child_timed_out(run_id):
            finish_agent_run(
                run_id,
                "timed_out",
                error=str(exc),
                status_message="Child Agent active-time limit reached",
                terminal_reason="timeout",
            )
        elif _is_task_stopped(exc) or stop_event.is_set():
            finish_agent_run(run_id, "stopped", status_message="Stop requested")
        else:
            finish_agent_run(
                run_id,
                "failed",
                error=str(exc),
                status_message=str(exc),
            )
    finally:
        if timeout_timer is not None:
            timeout_timer.cancel()
        try:
            if lock_acquired:
                release_agent_write_lock(run_id=run_id)
        finally:
            try:
                if capacity_acquired:
                    _release_child_capacity(run_id)
            finally:
                with _ACTIVE_LOCK:
                    _ACTIVE_AGENT_RUNS.pop(run_id, None)
                # An open page of the agent's thread shows how it ended (B186).
                _conversation_changed(str((config.get("configurable") or {}).get("thread_id") or ""))


def wait_for_agent_run(run_id: str, timeout: float | None = None) -> dict[str, Any] | None:
    """Wait for a live child Agent thread, then return its durable row."""
    deadline = time.monotonic() + timeout if timeout is not None else None
    while True:
        with _ACTIVE_LOCK:
            entry = _ACTIVE_AGENT_RUNS.get(run_id)
        if not entry:
            from row_bot.agent_runs import get_agent_run

            return get_agent_run(run_id)
        remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
        thread = entry["thread"]
        thread.join(timeout=remaining)
        if not thread.is_alive():
            continue
        if deadline is not None and time.monotonic() >= deadline:
            from row_bot.agent_runs import get_agent_run

            return get_agent_run(run_id)


def _agent_run_terminal_statuses() -> set[str]:
    try:
        from row_bot.agent_runs import TERMINAL_STATUSES

        return set(TERMINAL_STATUSES)
    except Exception:
        return {
            "completed",
            "completed_delivery_failed",
            "failed",
            "stopped",
            "blocked",
            "timed_out",
            "cancelled",
        }


def agent_run_is_terminal(run: Mapping[str, Any] | None) -> bool:
    if not run:
        return True
    return str(run.get("status") or "") in _agent_run_terminal_statuses()


def wait_for_agent_run_terminal(
    run_id: str,
    timeout: float | None = None,
    *,
    poll_interval: float = 0.25,
) -> dict[str, Any] | None:
    """Wait until an Agent Run reaches a durable terminal status."""
    return wait_for_agent_run_terminal_or_status(
        run_id,
        timeout=timeout,
        poll_interval=poll_interval,
    )


def wait_for_agent_run_terminal_or_status(
    run_id: str,
    timeout: float | None = None,
    *,
    statuses: set[str] | frozenset[str] | None = None,
    poll_interval: float = 0.25,
) -> dict[str, Any] | None:
    """Wait until an Agent Run is terminal or reaches one of *statuses*."""
    from row_bot.agent_runs import get_agent_run

    awaited_statuses = {str(status) for status in (statuses or set())}
    deadline = time.monotonic() + timeout if timeout is not None else None
    sleep_step = max(0.01, float(poll_interval or 0.25))
    while True:
        row = get_agent_run(run_id)
        row_status = str((row or {}).get("status") or "")
        if agent_run_is_terminal(row) or row_status in awaited_statuses:
            return row
        if deadline is not None and time.monotonic() >= deadline:
            return row

        remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
        wait_for = sleep_step if remaining is None else min(sleep_step, remaining)
        with _ACTIVE_LOCK:
            entry = _ACTIVE_AGENT_RUNS.get(run_id)
        if entry:
            entry["thread"].join(timeout=wait_for)
        else:
            time.sleep(wait_for)


def stop_agent_run(run_id: str) -> dict[str, Any] | None:
    """Request stop for a live child Agent and update durable state."""
    with _ACTIVE_LOCK:
        entry = _ACTIVE_AGENT_RUNS.get(run_id)
        if entry:
            entry["stop_event"].set()
    from row_bot.agent_runs import stop_agent_run as _stop_agent_run

    run = _stop_agent_run(run_id)
    try:
        from row_bot.tasks import cancel_agent_run_approvals

        cancel_agent_run_approvals(run_id)
    except Exception:
        logger.exception("Failed to withdraw approvals for stopped child Agent %s", run_id)
    return run


def list_active_agent_run_ids() -> list[str]:
    with _ACTIVE_LOCK:
        return sorted(_ACTIVE_AGENT_RUNS)
