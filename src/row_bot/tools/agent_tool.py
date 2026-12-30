"""Agents tool for delegating and inspecting child Agent runs."""

from __future__ import annotations

import copy
import json
import uuid
from typing import Any, Literal

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field, model_validator

from row_bot import agent_runner, workflow_levels
from row_bot.approval_policy import normalize_approval_mode, stricter_approval_mode
from row_bot.agent_profiles import (
    duplicate_agent_profile,
    list_agent_profiles,
    save_agent_profile,
)
from row_bot.agent_runs import (
    AGENT_RUN_STATUSES,
    TERMINAL_STATUSES,
    append_agent_parent_message,
    get_agent_events,
    get_agent_parent_messages,
    get_agent_run,
    list_agent_runs,
)
from row_bot.refusals import BLOCKED_PREFIX
from row_bot.tool_outputs import compact_json, drop_empty
from row_bot.tools import registry
from row_bot.tools.base import BaseTool


def _json_response(payload: dict[str, Any]) -> str:
    # Compact. Top-level keys stay (the runtime reads agent_wait results back); empty fields inside
    # runs and profiles are left out where they are built.
    return compact_json(payload, sort_keys=True, drop_empty_fields=False)


def _runtime_context() -> dict[str, Any]:
    try:
        from row_bot.agent import get_active_runtime_context

        return get_active_runtime_context()
    except Exception:
        return {}


_PARENT_CONFIGURABLE_KEYS = {
    "agent_profile_id",
    "agent_profile_snapshot",
    "approval_mode",
    "channel_streaming",
    "designer_project_id",
    "developer_workspace_id",
    "external_discovery_active",
    "generation_id",
    "level_limit",
    "model_override",
    "person_rules",
    "plugin_id",
    "project_workspace_id",
    "root_objective",
    "runtime_channel",
    "runtime_mode",
    "runtime_surface",
    "thread_id",
    "tool_allowlist",
    "turn_kind",
    "voice_mode",
    "voice_transport",
}


def _initial_parent_continuation(
    *,
    config: RunnableConfig | None,
    runtime: dict[str, Any],
    parent_thread_id: str,
    generation_id: str,
    root_objective: str,
    model_ref: str,
    enabled_tool_names: list[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Snapshot only durable parent config, excluding ToolNode internals."""

    raw_configurable = (config or {}).get("configurable") or {}
    configurable = {
        key: copy.deepcopy(value)
        for key, value in raw_configurable.items()
        if key in _PARENT_CONFIGURABLE_KEYS
    }
    configurable.update({
        "thread_id": parent_thread_id,
        "generation_id": generation_id,
        "root_objective": root_objective,
        "model_override": model_ref,
        "approval_mode": str(runtime.get("approval_mode") or ""),
        "runtime_surface": str(runtime.get("runtime_surface") or "chat"),
    })
    continuation = {
        "config": {"configurable": configurable},
        "enabled_tool_names": [
            str(name) for name in enabled_tool_names if str(name or "").strip()
        ],
    }
    delivery = {
        "runtime_surface": str(configurable.get("runtime_surface") or ""),
        "runtime_channel": str(configurable.get("runtime_channel") or ""),
        "plugin_id": str(configurable.get("plugin_id") or ""),
        "channel_streaming": bool(configurable.get("channel_streaming")),
        "voice_mode": bool(configurable.get("voice_mode")),
        "voice_transport": str(configurable.get("voice_transport") or ""),
    }
    return continuation, delivery


def _fence_child_text(text: str) -> str:
    """Text a child Agent wrote (its answer, an error it reported), fenced and scanned.

    A child may repeat what a page or file it read said, so its text reaches the
    parent like any outside content (S0 decision 2, WP C3). Only the child's text
    is fenced: Row-Bot's own fields and hints in the same result stay outside it.
    """
    text = str(text or "")
    if not text:
        return ""
    from row_bot import external_content

    return external_content.wrap("child_agent", text)


def _public_events(events: list[dict[str, Any]], run: dict[str, Any] | None) -> list[dict[str, Any]]:
    """A run's events for the parent: a child's text in them once, bounded and fenced.

    A run's final event repeats its summary and error, which the run itself
    already shows; those copies are left out.
    """
    shown = {str((run or {}).get(key) or "").strip() for key in ("summary", "error")} - {""}
    public = []
    for event in events or []:
        event = dict(event)
        payload = event.get("payload_json")
        if isinstance(payload, dict):
            payload = dict(payload)
            for key in ("summary", "error"):
                value = str(payload.get(key) or "").strip()
                if not value or value in shown:
                    payload.pop(key, None)
                else:
                    payload[key] = _fence_child_text(agent_runner.bounded_child_result(value))
            if str(payload.get("status_message") or "").strip() in shown:
                payload.pop("status_message", None)
            event["payload_json"] = payload
        public.append(event)
    return public


def _public_run(run: dict[str, Any] | None) -> dict[str, Any]:
    if not run:
        return {}
    parent_messages: list[str] = []
    run_id = str(run.get("id") or "")
    if run_id:
        try:
            parent_messages = get_agent_parent_messages(run_id, limit=20)
        except Exception:
            parent_messages = []
    workspace: dict[str, Any] = {
        "id": run.get("workspace_id", ""),
        "path": run.get("workspace_path", ""),
        "mode": run.get("workspace_mode", ""),
    }
    if workspace["mode"] == "worktree" and run_id:
        try:
            from row_bot.developer.worktrees import get_worktree_for_run

            worktree = get_worktree_for_run(run_id)
            if worktree:
                metadata = worktree.get("metadata_json") or {}
                workspace.update({
                    "branch": worktree.get("branch_name", ""),
                    "project_workspace_id": worktree.get("project_workspace_id", ""),
                    "working_workspace_id": worktree.get("worktree_workspace_id", ""),
                    "seeded_from_current_changes": bool(metadata.get("seeded_from_current_changes")),
                })
        except Exception:
            pass
    # The child's answer, bounded, each text once (F42) and fenced; the pointer to the
    # whole answer is Row-Bot's own note, outside the fence.
    result = agent_runner.parent_view_of_result(run, point_to_full=False)
    public = {
        "id": run.get("id", ""),
        "kind": run.get("kind", ""),
        "status": run.get("status", ""),
        "status_message": result["status_message"],
        "display_name": run.get("display_name", ""),
        "thread_id": run.get("thread_id", ""),
        "parent_thread_id": run.get("parent_thread_id", ""),
        "parent_run_id": run.get("parent_run_id", ""),
        "profile": {
            "id": run.get("profile_id", ""),
            "slug": run.get("profile_slug", ""),
            "display_name": run.get("profile_display_name", ""),
        },
        "created_at": run.get("created_at", ""),
        "started_at": run.get("started_at", ""),
        "finished_at": run.get("finished_at", ""),
        "last_event_at": run.get("last_event_at", ""),
        "turns_used": run.get("turns_used", 0),
        "max_turns": run.get("max_turns", 0),
        "model_iterations_used": run.get("model_iterations_used", 0),
        "model_iterations_max": run.get("model_iterations_max", 0),
        "terminal_reason": run.get("terminal_reason", ""),
        "depth": run.get("depth", 0),
        "summary": _fence_child_text(result["summary"]),
        "error": _fence_child_text(result["error"]),
        "model_override": run.get("model_override", ""),
        "workspace": workspace,
        "stop_requested": bool(run.get("stop_requested", False)),
        "parent_message_count": len(parent_messages),
        "latest_parent_message": parent_messages[-1] if parent_messages else "",
    }
    if result["shortened"]:
        public["result_note"] = f"The child's text above is shortened. {agent_runner.full_result_hint(run_id)}"
    # Counters and flags still at their starting value say nothing; leave them out.
    for key in _DEFAULT_RUN_FIELDS:
        if not public.get(key):
            public.pop(key, None)
    return drop_empty(public)


_DEFAULT_RUN_FIELDS = (
    "stop_requested", "parent_message_count", "turns_used", "max_turns",
    "model_iterations_used", "model_iterations_max", "depth",
)


def _public_profile(profile: dict[str, Any]) -> dict[str, Any]:
    tool_policy = profile.get("tool_policy_json") or {}
    skill_policy = profile.get("skill_policy_json") or {}
    context_policy = profile.get("context_policy_json") or {}
    workspace_policy = profile.get("workspace_policy_json") or {}
    approval_policy = profile.get("approval_policy_json") or {}
    if not isinstance(tool_policy, dict):
        tool_policy = {}
    if not isinstance(skill_policy, dict):
        skill_policy = {}
    if not isinstance(context_policy, dict):
        context_policy = {}
    if not isinstance(workspace_policy, dict):
        workspace_policy = {}
    if not isinstance(approval_policy, dict):
        approval_policy = {}
    return {
        "id": profile.get("id", ""),
        "slug": profile.get("slug", ""),
        "display_name": profile.get("display_name", ""),
        "description": profile.get("description", ""),
        "when_to_use": profile.get("when_to_use", ""),
        "scope": profile.get("scope", ""),
        "source": profile.get("source", ""),
        "enabled": bool(profile.get("enabled", True)),
        "capability": tool_policy.get("capability", "read_only"),
        "skills": skill_policy.get("skills_override") or [],
        "context_mode": context_policy.get("default_context_mode", "auto"),
        "workspace_mode": workspace_policy.get("workspace_mode_default", "auto"),
        "approval_mode": approval_policy.get("mode", "inherit"),
        "usage_count": profile.get("usage_count", 0),
    }


def _public_workflow(task: dict[str, Any] | None) -> dict[str, Any]:
    if not task:
        return {}
    return {
        "id": task.get("id", ""),
        "name": task.get("name", ""),
        "description": task.get("description", ""),
        "enabled": bool(task.get("enabled", False)),
        "agent_profile_id": task.get("agent_profile_id", ""),
        "model_override": task.get("model_override", ""),
        "messages": list(task.get("prompts") or []),
    }


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item or "").strip()]
    if isinstance(value, tuple):
        return [str(item) for item in value if str(item or "").strip()]
    return []


def _promoted_slug(run_id: str) -> str:
    clean = "".join(
        char if char.isalnum() else "_"
        for char in str(run_id or "agent").lower()
    ).strip("_")
    return f"promoted_{clean or 'agent'}"


ContextMode = Literal["auto", "focused", "recent", "full", "empty", "resume"]
RunStatus = Literal[tuple(sorted(AGENT_RUN_STATUSES))]  # type: ignore[valid-type]


# Thread, run, message and orchestration ids are not in this schema: delegate_work takes them
# from the running turn (the parent thread, the parent run, this turn's orchestration).
class _DelegateWorkInput(BaseModel):
    # Empty fields inherit: this chat's model, reasoning level and code folder, the profile's workspace mode.
    objective: str
    profile: str = Field(default="", description="e.g. research, review, develop, verify, worker.")
    context: str = Field(
        default="",
        description="Only what it needs. A reviewer gets the whole material or its path, and the criteria.",
    )
    context_mode: ContextMode = Field(default="auto", description="How much of this chat it sees.")
    display_name: str = ""
    model: str = Field(default="", description="A pinned Brain model's ref.")
    reasoning: str = Field(default="", description="/reasoning words: low, high, off…")
    code_folder: str = Field(default="", description="A folder's path (one per parallel writer) or a code folder id.")
    workspace_mode: Literal["", "auto", "read_only", "single_writer", "worktree"] = ""
    wait: bool = Field(default=False, description="Block this turn on it: only when the person asks.")
    timeout_seconds: float = 60.0
    required: bool = Field(default=True, description="false only for background work the person asked for.")
    depends_on: list[str] = Field(default=[], description="Run ids to finish first (order only).")


class _AgentStatusInput(BaseModel):
    run_id: str = Field(default="", description="Empty lists this chat's helpers.")
    orchestration_id: str = Field(default="")
    statuses: list[RunStatus] = Field(default=[])
    include_events: bool = Field(default=False)
    limit: int = Field(default=10)
    full_result: bool = Field(default=False, description="With run_id: its whole final answer.")


class _AgentWaitInput(BaseModel):
    run_id: str = Field(default="", description="One run.")
    orchestration_id: str = Field(default="", description="Its required helpers, all together.")
    timeout_seconds: float = Field(default=60.0)
    include_events: bool = Field(default=True)

    @model_validator(mode="after")
    def _exactly_one_target(self):
        if bool(str(self.run_id or "").strip()) == bool(
            str(self.orchestration_id or "").strip()
        ):
            raise ValueError("Supply exactly one of run_id or orchestration_id.")
        return self


class _AgentStopInput(BaseModel):
    run_id: str = Field(default="", description="Agent Run id to stop.")
    orchestration_id: str = Field(default="", description="Orchestration id to stop as a group.")


class _AgentProfilesInput(BaseModel):
    query: str = Field(default="", description="Optional profile slug/name/capability text to filter.")
    enabled_only: bool = Field(default=True, description="Only include enabled profiles.")
    include_builtins: bool = Field(default=True, description="Include built-in Agent Profiles.")


class _AgentProfileSaveInput(BaseModel):
    slug: str = Field(description="Stable lowercase slug for the Agent Profile.")
    display_name: str = Field(description="Human-readable Agent Profile name.")
    description: str = Field(default="", description="Short description of what the profile does.")
    when_to_use: str = Field(default="", description="When parent agents should choose this profile.")
    instructions: str = Field(description="Focused instructions for agents using this profile.")
    capability: Literal["read_only", "write_capable", "orchestrator"] = "read_only"
    skills: list[str] = Field(default=[], description="Manual skills pinned/injected when this profile is used.")
    context_mode: ContextMode = Field(default="focused", description="Default context mode.")
    workspace_mode: Literal["auto", "read_only", "single_writer", "worktree"] = "read_only"
    # Never Hands-off: only the person turns that on, in the app.
    approval_mode: Literal["inherit", "block", "approve", "auto"] = "inherit"


class _AgentMessageInput(BaseModel):
    run_id: str = Field(default="", description="Agent Run id. Omit to message the group.")
    orchestration_id: str = Field(default="", description="Orchestration id to message as a group.")
    message: str = Field(description="Message to send to the Agent.")


class _AgentRetryInput(BaseModel):
    run_id: str = Field(description="Terminal Agent Run id to retry once.")


class _AgentPromoteInput(BaseModel):
    run_id: str = Field(description="Completed Agent Run id to promote.")
    target: Literal["profile", "workflow"] = Field(default="profile", description="What to promote it into.")


def _start_refusal(folder: Any, objective: str, profile: str, workspace_mode: str, *, wait: bool,
                   parent_thread_id: str, level: str) -> str:
    """Ask before a helper starts in a folder that isn't the person's, or in its own Git copy: why it may not, or ""."""
    from pathlib import Path

    from row_bot.developer import folder_access, storage, worktrees

    parent = agent_runner._parent_thread_defaults(parent_thread_id)
    workspace_id = folder.workspace_id if folder else str(parent["developer_workspace_id"] or "")
    workspace = storage.get_workspace(workspace_id) if workspace_id else None
    path = folder.path if folder else Path(workspace.path) if workspace else None
    copy_of = None
    if path is not None and agent_runner.gets_own_copy(
            profile=profile, workspace_mode=workspace_mode, orchestrated=not wait,
            level=normalize_approval_mode(level or parent["approval_mode"]), folder=str(path)):
        source = storage.get_workspace(worktrees.project_of_workspace(workspace_id)) if workspace_id else None
        copy_of = Path(source.path) if source else path
    return folder_access.refusal(tool="delegate_work", starting="a helper", task=objective,
                                 new_folder=None if folder is None or folder.known else folder.path, copy_of=copy_of)


def _delegate_work(
    objective: str,
    profile: str = "",
    context: str = "",
    context_mode: str = "auto",
    display_name: str = "",
    model: str = "",
    reasoning: str = "",
    parent_thread_id: str = "",
    code_folder: str = "",
    workspace_mode: str = "",
    parent_run_id: str = "",
    parent_message_id: str = "",
    wait: bool = False,
    timeout_seconds: float = 60.0,
    required: bool = True,
    orchestration_id: str = "",
    depends_on: list[str] | None = None,
    config: RunnableConfig = None,
) -> str:
    runtime = _runtime_context()
    parent_thread_id = parent_thread_id or str(runtime.get("thread_id") or "")
    # A nested Agent cannot forge or omit its durable parent identity. Direct
    # top-level chat calls have no active run id and retain the explicit value.
    parent_run_id = str(runtime.get("agent_run_id") or parent_run_id or "")
    enabled_tool_names = list(runtime.get("enabled_tool_names") or ())
    # One field for the helper's folder: a path (it has a separator or starts with ~) or a code folder's id.
    from row_bot.developer import folder_access

    try:
        folder = folder_access.find(code_folder, parent_thread_id) if str(code_folder or "").strip() else None
    except Exception as exc:
        return _json_response({"ok": False, "message": str(exc), "run": {}})
    parent_model_ref = str(runtime.get("model_override") or "").strip()
    if not parent_model_ref:
        try:
            from row_bot.models import get_current_model

            parent_model_ref = str(get_current_model() or "").strip()
        except Exception:
            parent_model_ref = ""
    model_override = ""
    if str(model or "").strip():
        try:
            from row_bot.providers.selection import resolve_catalog_model_selection

            resolved_model = resolve_catalog_model_selection(
                model,
                surface="chat",
                require_agent_ready=True,
                require_pinned=True,
            )
            model_override = resolved_model.ref
        except Exception as exc:
            return _json_response({
                "ok": False,
                "message": str(exc),
                "model": str(model or "").strip(),
            })
    if not model_override and not parent_model_ref:
        # Nothing is preset (decision 9): a child agent needs a chosen model.
        from row_bot.models import NO_MODEL_CHOSEN

        return _json_response({"ok": False, "message": NO_MODEL_CHOSEN, "run": {}})
    level = str(runtime.get("approval_mode") or "")
    if wait and _needs_this_turns_folder(folder, profile, workspace_mode, parent_thread_id, level):
        wait = False  # It works beside the turn, or right after it, and its result comes back to the chat.
    # The one card, before anything is made: outside a "try", as the pause for the person's answer is an exception.
    if refused := _start_refusal(folder, objective, profile, workspace_mode, wait=wait, parent_thread_id=parent_thread_id,
                                 level=level):
        return _json_response({"ok": False, "message": refused, "run": {}})
    developer_workspace_id = folder_access.register(folder) if folder else ""
    orchestration: dict[str, Any] = {}
    if not wait:
        try:
            from row_bot.agent_orchestrator import (
                create_or_get_orchestration,
                get_active_orchestration,
                get_orchestration,
                has_duplicate_objective,
            )

            if orchestration_id:
                orchestration = get_orchestration(orchestration_id) or {}
                if not orchestration:
                    raise ValueError("The requested orchestration does not exist.")
                if str(orchestration.get("parent_thread_id") or "") != parent_thread_id:
                    raise ValueError("The orchestration belongs to another parent thread.")
            else:
                generation_id = str(runtime.get("generation_id") or "").strip()
                root_objective = str(runtime.get("root_objective") or objective).strip()
                if not generation_id:
                    active = get_active_orchestration(parent_thread_id)
                    if (
                        active
                        and active.get("status") in {"planning", "running"}
                        and str(active.get("root_objective") or "") == root_objective
                    ):
                        orchestration = active
                    else:
                        generation_id = f"implicit-{uuid.uuid4().hex[:12]}"
                if not orchestration:
                    continuation_state, delivery_context = _initial_parent_continuation(
                        config=config,
                        runtime=runtime,
                        parent_thread_id=parent_thread_id,
                        generation_id=generation_id,
                        root_objective=root_objective,
                        model_ref=parent_model_ref,
                        enabled_tool_names=enabled_tool_names,
                    )
                    orchestration = create_or_get_orchestration(
                        parent_thread_id=parent_thread_id,
                        parent_generation_id=generation_id,
                        parent_run_id=parent_run_id,
                        root_objective=root_objective,
                        model_ref=parent_model_ref,
                        approval_mode=str(runtime.get("approval_mode") or ""),
                        runtime_surface=str(runtime.get("runtime_surface") or "chat"),
                        continuation_state=continuation_state,
                        delivery_context=delivery_context,
                        orchestration_version=2,
                    )
            orchestration_id = str(orchestration["id"])
            if has_duplicate_objective(orchestration_id, objective):
                raise ValueError("This orchestration already has a child with the same objective.")
        except Exception as exc:
            return _json_response({
                "ok": False,
                "message": str(exc),
                "run": {},
            })
    try:
        effective_child_model = model_override
        if not wait and not effective_child_model:
            effective_child_model = str(orchestration.get("model_ref") or parent_model_ref)
        run = agent_runner.spawn_agent_run(
            objective,
            parent_thread_id=parent_thread_id,
            parent_run_id=parent_run_id,
            parent_message_id=parent_message_id,
            profile=profile,
            display_name=display_name,
            context=context,
            context_mode=context_mode,
            enabled_tool_names=enabled_tool_names,
            model_override=effective_child_model,
            reasoning=str(reasoning or "").strip(),
            approval_mode=str(runtime.get("approval_mode") or ""),
            developer_workspace_id=developer_workspace_id,
            workspace_mode=workspace_mode,
            orchestration_id=orchestration_id if not wait else "",
            orchestration_required=required,
            orchestration_dependencies=list(depends_on or []),
            wait=wait,
            timeout=timeout_seconds if wait else None,
        )
    except Exception as exc:
        return _json_response({
            "ok": False,
            "message": str(exc),
            "run": {},
        })
    if wait:
        status = str((run or {}).get("status") or "")
        if status in TERMINAL_STATUSES:
            message = "Child Agent completed."
        else:
            message = "Child Agent is still running after the wait timeout."
    else:
        message = "Child Agent started."
    thinking = agent_runner.thinking_line(agent_runner.helper_thinking(str((run or {}).get("id") or "")))
    if thinking:
        message += f" It runs on {thinking}."
    return _json_response({
        "ok": True,
        "run": _public_run(run),
        "orchestration": {
            "id": orchestration.get("id", ""),
            "status": orchestration.get("status", ""),
            "required": bool(required and not wait),
        },
        "message": message,
        "next_action": (
            "Continue useful independent work and give a natural concise update while "
            f"the required child runs. Before finalizing, call agent_wait(orchestration_id='{orchestration.get('id', '')}')."
            if not wait and required
            else ""
        ),
    })


def _public_orchestration(orchestration: dict[str, Any]) -> dict[str, Any]:
    """An orchestration overview with each member's run as the parent reads it (bounded results)."""
    if not orchestration:
        return {}
    members = []
    for member in orchestration.get("members") or []:
        member = dict(member)
        if isinstance(member.get("run"), dict):
            member["run"] = _public_run(member["run"])
        members.append(member)
    return {**orchestration, "members": members}


def _agent_status(
    run_id: str = "",
    orchestration_id: str = "",
    parent_thread_id: str = "",
    statuses: list[str] | None = None,
    include_events: bool = False,
    limit: int = 10,
    full_result: bool = False,
) -> str:
    runtime = _runtime_context()
    parent_thread_id = parent_thread_id or str(runtime.get("thread_id") or "")
    if orchestration_id:
        from row_bot.agent_orchestrator import orchestration_overview

        orchestration = _public_orchestration(orchestration_overview(orchestration_id))
        return _json_response({"ok": bool(orchestration), "orchestration": orchestration})
    if run_id:
        run = get_agent_run(run_id)
        payload: dict[str, Any] = {"ok": bool(run), "run": _public_run(run)}
        if full_result and run:
            payload["full_result"] = _fence_child_text(agent_runner.full_child_result(run))
        if include_events and run:
            payload["events"] = _public_events(get_agent_events(run_id, limit=limit), run)
        return _json_response(payload)
    runs = list_agent_runs(
        parent_thread_id=parent_thread_id or None,
        statuses=statuses or None,
        limit=limit,
    )
    return _json_response({
        "ok": True,
        "parent_thread_id": parent_thread_id,
        "runs": [_public_run(run) for run in runs],
    })


def _held_by_this_turn(lock_key: str, parent_thread_id: str) -> bool:
    """Whether this conversation's own turn is the folder's single writer, which it stays until it ends."""
    from row_bot.agent_runs import get_agent_write_lock

    holder = get_agent_write_lock(lock_key) if lock_key else None
    return bool(holder and str(holder.get("thread_id") or "") == parent_thread_id
                and str(holder.get("run_id") or "").startswith("chat-"))


def _needs_this_turns_folder(folder: Any, profile: str, workspace_mode: str, parent_thread_id: str, level: str) -> bool:
    """Whether a helper would write in the folder this turn works with: a turn that waited for it could wait in vain,
    as another tool of the same turn may take the folder first."""
    from row_bot.agent_profiles import resolve_profile_for_run
    from row_bot.application.conversation_writer import works_with_folder

    parent = agent_runner._parent_thread_defaults(parent_thread_id)
    workspace_id = folder.workspace_id if folder else str(parent["developer_workspace_id"] or "")
    if workspace_mode == "worktree" or not workspace_id or not works_with_folder(
            parent_thread_id, workspace_id):
        return False
    try:
        resolved = resolve_profile_for_run(str(profile or "worker").strip(),
                                           parent_approval_mode=normalize_approval_mode(level or parent["approval_mode"]))
    except ValueError:
        return False  # It can't start: that says why.
    return agent_runner._profile_requires_write_lock(resolved["profile_snapshot"])


def _children_blocked_by_this_turn(
    parent_thread_id: str, run_ids: set[str] | None = None
) -> list[dict[str, Any]]:
    """Queued children waiting for the folder writer this conversation's own
    turn holds. A write-capable chat turn keeps its single-writer lease until
    the turn ends, so waiting on such a child inside the turn cannot finish."""
    if not parent_thread_id:
        return []
    blocked: list[dict[str, Any]] = []
    for run in list_agent_runs(
        parent_thread_id=parent_thread_id, statuses=["queued"], limit=50
    ):
        if run_ids is not None and str(run.get("id") or "") not in run_ids:
            continue
        if _held_by_this_turn(str(run.get("write_lock_key") or ""), parent_thread_id):
            blocked.append(run)
    return blocked


def _blocked_wait_response(blocked: list[dict[str, Any]]) -> str:
    return _json_response({
        "ok": True,
        "blocked_by_this_turn": [_public_run(run) for run in blocked],
        "message": (
            "These child Agents need this folder's single writer, which this "
            "turn holds until it ends, so waiting here cannot finish. Either "
            "end this turn (they start right after it) or make the change in "
            "this turn yourself and stop them with agent_stop."
        ),
    })


def _agent_wait(
    run_id: str = "",
    orchestration_id: str = "",
    timeout_seconds: float = 60.0,
    include_events: bool = True,
) -> str:
    run_id = str(run_id or "").strip()
    orchestration_id = str(orchestration_id or "").strip()
    if bool(run_id) == bool(orchestration_id):
        return _json_response({
            "ok": False,
            "message": "Supply exactly one of run_id or orchestration_id.",
        })
    if orchestration_id:
        from row_bot.agent_orchestrator import (
            get_orchestration,
            wait_for_required_group,
        )

        orchestration = get_orchestration(orchestration_id)
        if not orchestration:
            return _json_response({
                "ok": False,
                "message": "Orchestration not found.",
            })
        parent_thread_id = str((_runtime_context()).get("thread_id") or "")
        if (
            not parent_thread_id
            or str(orchestration.get("parent_thread_id") or "") != parent_thread_id
        ):
            return _json_response({
                "ok": False,
                "message": "The orchestration belongs to another parent thread.",
            })
        blocked = _children_blocked_by_this_turn(parent_thread_id)
        if blocked:
            return _blocked_wait_response(blocked)
        try:
            group = wait_for_required_group(
                orchestration_id,
                timeout=timeout_seconds,
            )
        except Exception as exc:
            return _json_response({"ok": False, "message": str(exc)})
        return _json_response({
            "ok": True,
            **group,
            "runs": [_public_run(run) for run in group.get("runs") or []],
            "message": (
                "Required Agent cohort joined."
                if group.get("barrier_complete")
                else "Required Agent cohort is still running after the wait timeout."
            ),
        })
    blocked = _children_blocked_by_this_turn(
        str((_runtime_context()).get("thread_id") or ""), {run_id}
    )
    if blocked:
        return _blocked_wait_response(blocked)
    run = agent_runner.wait_for_agent_run(run_id, timeout=timeout_seconds)
    payload: dict[str, Any] = {"ok": bool(run), "run": _public_run(run)}
    if include_events and run:
        payload["events"] = _public_events(get_agent_events(run_id, limit=20), run)
    return _json_response(payload)


def _agent_stop(run_id: str = "", orchestration_id: str = "") -> str:
    if orchestration_id:
        try:
            from row_bot.agent_orchestrator import stop_orchestration

            orchestration = stop_orchestration(orchestration_id, run_id=run_id)
            return _json_response({"ok": True, "orchestration": _public_orchestration(orchestration)})
        except Exception as exc:
            return _json_response({"ok": False, "message": str(exc)})
    if not run_id:
        return _json_response({"ok": False, "message": "A run or orchestration id is required."})
    run = agent_runner.stop_agent_run(run_id)
    return _json_response({"ok": bool(run), "run": _public_run(run)})


def _agent_profiles(
    query: str = "",
    enabled_only: bool = True,
    include_builtins: bool = True,
) -> str:
    query_l = str(query or "").strip().lower()
    profiles = list_agent_profiles(
        enabled_only=enabled_only,
        include_builtins=include_builtins,
    )
    summaries = [_public_profile(profile) for profile in profiles]
    if query_l:
        summaries = [
            profile
            for profile in summaries
            if query_l in json.dumps(profile, sort_keys=True).lower()
        ]
    return _json_response({"ok": True, "profiles": summaries})


def _agent_profile_save(
    slug: str,
    display_name: str,
    instructions: str,
    description: str = "",
    when_to_use: str = "",
    capability: str = "read_only",
    skills: list[str] | None = None,
    context_mode: str = "focused",
    workspace_mode: str = "read_only",
    approval_mode: str = "inherit",
) -> str:
    profile = save_agent_profile(
        slug=slug,
        display_name=display_name,
        description=description,
        when_to_use=when_to_use,
        instructions=instructions,
        tool_policy_json={"capability": capability},
        skill_policy_json={
            "skills_override": _as_list(skills),
        },
        context_policy_json={"default_context_mode": context_mode},
        workspace_policy_json={"workspace_mode_default": workspace_mode},
        approval_policy_json={"mode": approval_mode},
    )
    return _json_response({"ok": True, "profile": _public_profile(profile)})


def _saves_a_looser_workflows_agent(given: dict[str, Any]) -> tuple[str, str, str] | None:
    """The person's own card when a workflow looser than this chat works as the agent being changed."""
    said = workflow_levels.agent_card(str(given.get("slug") or given.get("display_name") or ""), given)
    return (*said, "A workflow looser than this chat works as this agent, so only you can say yes.") if said else None


_agent_profile_save.row_bot_asks_person = _saves_a_looser_workflows_agent


def _too_strict_to_message(run_id: str, orchestration_id: str) -> bool:
    """Whether an agent this message is for runs at a looser level than this turn may pass words on to."""
    from row_bot.agent_orchestrator import list_members
    from row_bot.turn_limits import too_strict_for

    wanted = [run_id] if not orchestration_id else [
        str(member["run_id"]) for member in list_members(orchestration_id, include_runs=False)
        if not run_id or member["run_id"] == run_id]
    runs = [run for run in map(get_agent_run, wanted) if run and run.get("status") not in TERMINAL_STATUSES]
    return any(too_strict_for(str(run.get("approval_mode") or ""), str(run.get("parent_thread_id") or ""))
               for run in runs)


def _agent_message(run_id: str = "", message: str = "", orchestration_id: str = "") -> str:
    if (run_id or orchestration_id) and _too_strict_to_message(run_id, orchestration_id):
        return (f"{BLOCKED_PREFIX}that agent runs at a looser level than this turn, so this turn doesn't message it. "
                "Don't try for it in another way. Say in your reply what it should know, or start an agent of your own "
                "with delegate_work: it runs at this turn's level.")
    if orchestration_id:
        try:
            from row_bot.agent_orchestrator import message_orchestration

            count = message_orchestration(orchestration_id, message, run_id=run_id)
            return _json_response({
                "ok": count > 0,
                "orchestration_id": orchestration_id,
                "queued_for": count,
                "message": "Guidance queued." if count else "No active matching children.",
            })
        except Exception as exc:
            return _json_response({"ok": False, "message": str(exc)})
    if not run_id:
        return _json_response({"ok": False, "message": "A run or orchestration id is required."})
    run = get_agent_run(run_id)
    if not run:
        return _json_response({"ok": False, "message": "Agent Run not found."})
    status = str(run.get("status") or "")
    if status in TERMINAL_STATUSES:
        return _json_response({
            "ok": False,
            "run": _public_run(run),
            "message": "Completed or stopped Agent Runs cannot be steered.",
        })
    updated = append_agent_parent_message(run_id, message)
    effect = (
        "Message recorded and will be included before the child starts."
        if status == "queued"
        else "Message recorded for parent tracking; active turns cannot be interrupted mid-call."
    )
    return _json_response({
        "ok": bool(updated),
        "run": _public_run(updated),
        "message": effect,
    })


def _agent_retry(run_id: str) -> str:
    from row_bot.agent_orchestrator import member_to_retry, retry_member
    from row_bot.developer import folder_access, worktrees

    # The same folder and copy as before, asked about as when a helper starts: that yes was for the first one.
    try:
        member_to_retry(run_id, force=True)
        run = get_agent_run(run_id) or {}
        own_copy = str(run.get("workspace_mode") or "") == "worktree"
        workspace_id = str(run.get("workspace_id") or "")
        if own_copy:
            workspace_id = worktrees.project_of_workspace(workspace_id)
        folder = (folder_access.find(workspace_id, str(_runtime_context().get("thread_id") or ""))
                  if workspace_id else None)
    except Exception as exc:
        return _json_response({"ok": False, "message": str(exc), "run": {}})
    if folder and (refused := folder_access.refusal(
            tool="delegate_work", starting="a helper", task=str(run.get("prompt") or ""),
            new_folder=None if folder.known else folder.path, copy_of=folder.path if own_copy else None)):
        return _json_response({"ok": False, "message": refused, "run": {}})
    try:
        if folder:
            folder_access.register(folder)
        run = retry_member(run_id, force=True)
        return _json_response({
            "ok": bool(run),
            "run": _public_run(run),
            "message": "Replacement Agent started.",
        })
    except Exception as exc:
        return _json_response({"ok": False, "message": str(exc), "run": {}})


def _agent_promote(run_id: str, target: str = "profile") -> str:
    target = str(target or "profile").strip().lower()
    run = get_agent_run(run_id)
    if not run:
        return _json_response({"ok": False, "message": "Agent Run not found."})
    if not str(run.get("status") or "").startswith("completed"):
        return _json_response({
            "ok": False,
            "message": "Only completed Agent Runs can be promoted.",
        })
    if target == "profile":
        base_profile = (run.get("profile_snapshot_json") or {}).get("id") or "worker"
        duplicate = duplicate_agent_profile(
            base_profile,
            {
                "slug": _promoted_slug(run_id),
                "display_name": f"Promoted {run.get('display_name') or run_id}",
                "created_from_run_id": run_id,
            },
        )
        return _json_response({"ok": True, "profile": _public_profile(duplicate)})
    if target == "workflow":
        from row_bot import tasks as tasks_db

        objective = str(run.get("prompt") or run.get("display_name") or "").strip()
        summary = str(run.get("summary") or run.get("status_message") or "").strip()
        context_summary = str(run.get("context_summary") or "").strip()
        profile_ref = str(run.get("profile_id") or "").strip()
        prompt_lines = [
            "Run this promoted Agent workflow.",
            "",
            f"Original objective: {objective or run_id}",
        ]
        if context_summary:
            prompt_lines.extend(["", f"Original context summary: {context_summary}"])
        if summary:
            prompt_lines.extend(["", f"Successful output summary: {summary}"])
        prompt_lines.extend([
            "",
            "Produce a fresh result for the same kind of request. Preserve the source run's safety and profile constraints.",
        ])
        # At most the run's own level, this chat's and Auto: Hands-off is the person's choice.
        level = stricter_approval_mode(run.get("approval_mode") or "block",
                                       stricter_approval_mode(workflow_levels.chat_level() or "auto", "auto"))
        new_id = uuid.uuid4().hex[:12]
        # Made switched off: nothing runs until it is switched on or started, which is asked about by itself.
        with workflow_levels.approved({new_id: level}):
            task_id = tasks_db.create_task(
                task_id=new_id,
                name=f"Promoted {run.get('display_name') or run_id}",
                description=(
                    "Promoted from completed Agent Run "
                    f"{run_id}. Review before enabling or scheduling."
                ),
                icon="hub",
                prompts=["\n".join(prompt_lines)],
                model_override=str(run.get("model_override") or "") or None,
                safety_mode=level,
                agent_profile_id=profile_ref or None,
                enabled=False,
                apply_default_skills=False,
            )
        task = tasks_db.get_task(task_id)
        workflow = _public_workflow(task)
        # The message quotes the child's summary: shown fenced, as data for review.
        workflow["messages"] = [_fence_child_text(message) for message in workflow.get("messages") or []]
        return _json_response({
            "ok": True,
            "workflow": workflow,
            "message": "Workflow promoted as a disabled manual workflow. Review before enabling.",
        })
    return _json_response({
        "ok": False,
        "message": "Promotion target must be 'profile' or 'workflow'.",
    })


class AgentsTool(BaseTool):
    @property
    def name(self) -> str:
        return "agents"

    @property
    def display_name(self) -> str:
        return "Agents"

    @property
    def description(self) -> str:
        return "Delegate focused work to child Agents and inspect their durable runs."

    @property
    def enabled_by_default(self) -> bool:
        return True

    @property
    def destructive_tool_names(self) -> set[str]:
        return {"agent_profile_save", "agent_promote"}

    def as_langchain_tools(self) -> list:
        return [
            StructuredTool.from_function(
                func=_delegate_work,
                name="delegate_work",
                description=(
                    "Start a helper Agent (not a chat) for background work; use it on your own for research or "
                    "several separate items, one each. Keep working, then agent_wait(orchestration_id) before "
                    "you answer. More: agents_guide."
                ),
                args_schema=_DelegateWorkInput,
            ),
            StructuredTool.from_function(
                func=_agent_status,
                name="agent_status",
                description="Look at one helper run, an orchestration, or this chat's helpers.",
                args_schema=_AgentStatusInput,
            ),
            StructuredTool.from_function(
                func=_agent_wait,
                name="agent_wait",
                description="Wait for one helper, or join an orchestration's required helpers before you answer.",
                args_schema=_AgentWaitInput,
            ),
            StructuredTool.from_function(
                func=_agent_stop,
                name="agent_stop",
                description="Request stop for a child Agent Run.",
                args_schema=_AgentStopInput,
            ),
            StructuredTool.from_function(
                func=_agent_profiles,
                name="agent_profiles",
                description="List available Agent Profiles and when to use them.",
                args_schema=_AgentProfilesInput,
            ),
            StructuredTool.from_function(
                func=_agent_profile_save,
                name="agent_profile_save",
                description="Create or update a user Agent Profile after explicit user request. This is approval-gated.",
                args_schema=_AgentProfileSaveInput,
            ),
            StructuredTool.from_function(
                func=_agent_message,
                name="agent_message",
                description="Record a parent follow-up or steering message for a non-terminal child Agent.",
                args_schema=_AgentMessageInput,
            ),
            StructuredTool.from_function(
                func=_agent_retry,
                name="agent_retry",
                description="Retry a terminal orchestration child as a new auditable Agent Run.",
                args_schema=_AgentRetryInput,
            ),
            StructuredTool.from_function(
                func=_agent_promote,
                name="agent_promote",
                description="Promote a completed Agent Run into a reusable profile or disabled manual workflow. This is approval-gated.",
                args_schema=_AgentPromoteInput,
            ),
        ]

    def execute(self, query: str) -> str:
        return "Use delegate_work, agent_status, agent_wait, agent_stop, agent_message, agent_retry, agent_profiles, agent_profile_save, or agent_promote."


registry.register(AgentsTool())
