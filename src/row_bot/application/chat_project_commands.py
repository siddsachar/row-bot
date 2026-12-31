"""Projects' commands that reach past the store: deleting one with its chats, and Undo (5.6 P1).

The store (``row_bot.chat_projects``) keeps the project and its chats' links. Deleting the chats too goes through
the same path as deleting a chat with Undo: its work stops, its admission closes, and it is held until Undo ends.
When the work of one can't be stopped, nothing of the project is deleted, and that chat is counted as blocked.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from row_bot import chat_projects

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NewChatDefaults:
    """What a new chat in a project starts with (5.6 P3); empty fields keep Row-Bot's usual start."""

    model_ref: str = ""
    approval_mode: str = ""
    profile: dict[str, Any] | None = None
    workspace_id: str = ""


def new_chat_defaults(project_id: str) -> NewChatDefaults:
    """The project's defaults for a new chat in it. A default that no longer works (an agent switched off or
    deleted) is left out rather than refusing the chat. Hands-off starts as Auto: the person turns it on in
    each conversation, as for every new chat."""
    from row_bot.agent_profiles import AgentProfileError, require_agent_profile
    from row_bot.approval_policy import normalize_approval_mode

    project = chat_projects.get_project(project_id) if project_id else None
    defaults = (project or {}).get("defaults") or {}
    profile = None
    if defaults.get("agent_profile_id"):
        try:
            profile = require_agent_profile(defaults["agent_profile_id"], enabled_only=True)
        except AgentProfileError:
            logger.info("Project %s: its default agent is unavailable; the chat starts without it", project_id)
    approval = normalize_approval_mode(defaults["approval_mode"]) if defaults.get("approval_mode") else ""
    return NewChatDefaults(
        model_ref=str(defaults.get("model_ref") or ""),
        approval_mode="auto" if approval == "full" else approval,
        profile=profile,
        workspace_id=str(defaults.get("workspace_id") or ""),
    )


def defaults_of_conversation(conversation_id: str) -> dict[str, str]:
    """A chat's own model, agent, approval level and code folder, as a project's defaults ("Use this chat's
    settings for new chats"). What the chat leaves to Row-Bot stays empty."""
    from row_bot import conversation_resources as resources, threads
    from row_bot.providers.selection import parse_model_ref

    if not threads._thread_exists(conversation_id):
        raise chat_projects.ChatProjectError("not_found")
    model_ref = threads._get_thread_model_override(conversation_id)
    folders = [item for item in resources.list_bindings(conversation_id).bindings if item.kind == "workspace"]
    defaults = {
        "provider_id": str((parse_model_ref(model_ref) or ("",))[0] or "") if model_ref else "",
        "model_ref": model_ref,
        "agent_profile_id": threads._get_thread_agent_profile(conversation_id)["id"],
        # Hands-off is turned on in each chat; new chats start at Auto (as new_chat_defaults applies it).
        "approval_mode": threads._get_thread_approval_mode_raw(conversation_id).replace("full", "auto"),
        "workspace_id": folders[0].resource_id if folders else "",
    }
    return {key: value for key, value in defaults.items() if value}


def chosen_defaults(project_id: str, defaults: dict[str, Any]) -> dict[str, Any]:
    """Starting settings chosen in the project's card, checked as a chat's own choice is: an agent that is on,
    a code folder that is there and a model reference. A setting left as it was is never checked again, so a
    default that has since gone (shown as such) doesn't stop the others changing. The model's provider is read
    from the model, never taken from the caller."""
    from row_bot.agent_profiles import AgentProfileError, require_agent_profile
    from row_bot.providers.selection import parse_model_ref

    if not isinstance(defaults, dict):
        raise chat_projects.ChatProjectError("invalid_command")
    project = chat_projects.get_project(project_id)
    if project is None:
        raise chat_projects.ChatProjectError("not_found")
    before = project.get("defaults") or {}
    chosen = {key: str(value or "").strip() for key, value in defaults.items() if key != "provider_id"}
    changed = {key for key, value in chosen.items() if value and value != str(before.get(key) or "")}
    if "model_ref" in changed and parse_model_ref(chosen["model_ref"]) is None:
        raise chat_projects.ChatProjectError("invalid_command")
    if "agent_profile_id" in changed:
        try:
            require_agent_profile(chosen["agent_profile_id"], enabled_only=True)
        except AgentProfileError as exc:
            raise chat_projects.ChatProjectError("profile_unavailable") from exc
    if "workspace_id" in changed:
        from row_bot.developer.storage import get_workspace

        if get_workspace(chosen["workspace_id"]) is None:
            raise chat_projects.ChatProjectError("resource_unavailable")
    model = parse_model_ref(chosen.get("model_ref", ""))
    chosen["provider_id"] = model[0] if model else ""
    return chosen


def bind_default_folder(conversation_id: str, workspace_id: str) -> None:
    """Bind the project's default code folder to a new chat, as choosing one does; a folder that is gone is
    left out."""
    from row_bot import conversation_resources as resources

    if not workspace_id:
        return
    try:
        resources.bind(conversation_id, "workspace", workspace_id, role="primary",
                       expected_revision=resources.list_bindings(conversation_id).revision)
    except resources.ResourceError:
        logger.info("%s starts without its project's code folder", conversation_id)


def delete_project(service: Any, project_id: str, *, delete_chats: bool) -> dict[str, Any]:
    """Delete a project with Undo on offer; its chats move out of it, or are deleted with it."""
    from row_bot.application.client_platform import _COMMAND_LOCK
    from row_bot.application.conversation_deletion import at_work, stopped_first
    from row_bot.runtime import admissions
    from row_bot.thread_cleanup import hold_thread_deletion

    if not delete_chats:
        chat_projects.hold_deletion(project_id)
        return {"project_id": project_id, "deleted_chats": 0, "blocked_chats": 0}
    with stopped_first(service, *chat_projects.chats_of(project_id)), _COMMAND_LOCK:
        # Looked at again: one may have been moved here meanwhile.
        blocked = [chat for chat in chat_projects.chats_of(project_id) if at_work(chat)]
        if blocked:
            return {"project_id": project_id, "deleted_chats": 0, "blocked_chats": len(blocked)}
        chats = chat_projects.hold_deletion(project_id)
        for conversation_id in chats:
            admissions.close_admission(conversation_id, keep_waiting=True)
        if chats:
            hold_thread_deletion(*chats)
    return {"project_id": project_id, "deleted_chats": len(chats), "blocked_chats": 0}


def restore_project(project_id: str) -> dict[str, Any]:
    """Undo a project's deletion, and bring back the chats deleted with it."""
    from row_bot.thread_cleanup import restore_held_thread

    restored = sum(1 for conversation_id in chat_projects.restore_held(project_id)
                   if restore_held_thread(conversation_id))
    return {"project_id": project_id, "restored_chats": restored}
