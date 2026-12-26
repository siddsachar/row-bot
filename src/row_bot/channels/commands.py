"""
Row-Bot – Shared Channel Commands
==================================
Provides a common set of slash-command handlers that every channel adapter
can delegate to.  Each handler takes a callback for sending the response
back to the user on that platform.

Supported commands
------------------
``/new``    — start a new conversation thread
``/status`` — show current model and channel status
``/model``  — show or switch the active LLM model
``/reasoning`` — show or switch reasoning for the active model
``/help``   — list available commands
``/tools``  — list enabled tools
``/goal``   — start or control Goal Mode
``/incognito`` — keep this chat out of memory, or let memory read it again
``/project`` — show this chat's project, move it into one, or out
``/stop``   — stop the current generation (if supported)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

log = logging.getLogger("row_bot.channels.commands")


@dataclass
class ChannelCommand:
    """Describes one slash command available across all channels."""
    name: str                # "/new"
    description: str         # "Start a new conversation"
    handler_key: str         # "cmd_new"  → used to look up the handler


# ── Canonical command list ───────────────────────────────────────────

COMMANDS: list[ChannelCommand] = [
    ChannelCommand("/new",    "Start a new conversation thread", "cmd_new"),
    ChannelCommand("/status", "Show agent status",               "cmd_status"),
    ChannelCommand("/model",  "Show or switch the active model", "cmd_model"),
    ChannelCommand("/reasoning", "Show or set reasoning for this model", "cmd_reasoning"),
    ChannelCommand("/approval", "Show or switch approval mode",  "cmd_approval"),
    ChannelCommand("/help",   "List available commands",         "cmd_help"),
    ChannelCommand("/tools",  "List enabled tools",              "cmd_tools"),
    ChannelCommand("/profiles", "List agents",                   "cmd_profiles"),
    ChannelCommand("/profile", "Show or set Agent Profile",      "cmd_profile"),
    ChannelCommand("/agents", "Show agent runs for this chat",   "cmd_agents"),
    ChannelCommand("/agent", "Start a child Agent",              "cmd_agent"),
    ChannelCommand("/keepgoing", "Keep going until it's done",   "cmd_goal"),
    ChannelCommand("/goal", "Same as /keepgoing",                "cmd_goal"),
    ChannelCommand("/incognito", "Keep this chat out of memory (on or off)", "cmd_incognito"),
    ChannelCommand("/project", "Show or change this chat's project", "cmd_project"),
    ChannelCommand("/skill",  "Use a skill in this conversation", "cmd_skill"),
    ChannelCommand("/skills", "Show this conversation's skills", "cmd_skill"),
    ChannelCommand("/skill-reset", "Reset skills in this conversation", "cmd_skill"),
    ChannelCommand("/noskill", "Disable a skill in this conversation", "cmd_skill"),
    ChannelCommand("/stop",   "Stop the current generation",     "cmd_stop"),
]

SKILL_COMMAND_TOKENS = {
    "/skill",
    "/skills",
    "/skill-reset",
    "/skillreset",
    "/skill_reset",
    "/noskill",
}

RESET_COMMAND_TOKENS = {"/skill-reset", "/skillreset", "/skill_reset"}
APPROVAL_COMMAND_TOKENS = {"/approval", "/approvals"}
PROFILE_COMMAND_TOKENS = {"/profile", "/agent-profile"}
PROFILES_COMMAND_TOKENS = {"/profiles", "/agent-profiles"}
AGENTS_COMMAND_TOKENS = {"/agents"}
AGENT_COMMAND_TOKENS = {"/agent", "/subagent"}
GOAL_COMMAND_TOKENS = {"/keepgoing", "/goal"}
REASONING_COMMAND_TOKENS = {"/reasoning"}
INCOGNITO_COMMAND_TOKENS = {"/incognito"}
PROJECT_COMMAND_TOKENS = {"/project"}


def command_token(text: str) -> str:
    """Return the lower-cased leading command token from text."""
    value = str(text or "").strip()
    if not value:
        return ""
    return value.split(maxsplit=1)[0].lower()


def is_thread_scoped_command(text: str) -> bool:
    """Return True when a channel command needs the conversation thread id."""
    return command_token(text) in (
        SKILL_COMMAND_TOKENS
        | APPROVAL_COMMAND_TOKENS
        | PROFILE_COMMAND_TOKENS
        | PROFILES_COMMAND_TOKENS
        | AGENTS_COMMAND_TOKENS
        | AGENT_COMMAND_TOKENS
        | GOAL_COMMAND_TOKENS
        | REASONING_COMMAND_TOKENS
        | INCOGNITO_COMMAND_TOKENS
        | PROJECT_COMMAND_TOKENS
    )


def normalize_skill_command_text(text: str) -> str:
    """Normalize channel reset aliases to the Smart Skills command form."""
    value = str(text or "").strip()
    token = command_token(value)
    if token in RESET_COMMAND_TOKENS:
        return "/skill reset"
    return value


# ── Command handlers ────────────────────────────────────────────────

NEW_CONVERSATION_STARTED = (
    "🆕 Started a new conversation. The earlier one stays in Row-Bot."
)


def cmd_new(
    channel_name: str,
    new_conversation: Callable[[], str | None] | None = None,
) -> str:
    """Handle ``/new``: move this chat to a fresh conversation.

    *new_conversation* is the adapter's own rotation for the chat the command
    came from; it may return its own reply. Without one there is nothing to
    move, and the reply says so rather than claiming a conversation that no
    message would ever reach.
    """
    if new_conversation is None:
        return f"{channel_name} can't start a new conversation from here."
    try:
        reply = new_conversation()
    except Exception as exc:
        log.warning("/new failed: %s", exc)
        return f"❌ Could not start a new conversation: {exc}"
    return str(reply or "").strip() or NEW_CONVERSATION_STARTED


def cmd_status(channel_name: str) -> str:
    """Handle ``/status`` — return agent status summary."""
    lines = [f"🤖 **Row-Bot Status** ({channel_name})"]

    # Active model
    try:
        from row_bot.models import get_active_model_name
        model = get_active_model_name()
        lines.append(f"• Model: `{model}`")
    except Exception:
        lines.append("• Model: unknown")

    # Running channels
    try:
        from row_bot.channels.registry import running_channels
        running = [ch.display_name for ch in running_channels()]
        lines.append(f"• Channels: {', '.join(running) if running else 'none'}")
    except Exception:
        pass

    # Enabled tools count
    try:
        from row_bot.tools.registry import get_enabled_tools
        count = len(get_enabled_tools())
        lines.append(f"• Tools: {count} enabled")
    except Exception:
        pass

    return "\n".join(lines)


def cmd_model(channel_name: str, arg: str = "") -> str:
    """Handle ``/model [name]`` with provider-aware, read-only semantics."""
    try:
        from row_bot.models import get_current_model
        current = get_current_model()
    except Exception:
        current = "unknown"

    try:
        from row_bot.providers.selection import (
            ModelSelectionError,
            canonicalize_model_selection,
            list_model_choice_options,
        )
    except Exception as exc:
        return f"Could not inspect provider models: {exc}"

    if not arg.strip():
        lines = [f"Current model: `{current}`"]
        choices = list_model_choice_options("channels", include_values=[current], include_inactive=True)
        if choices:
            lines.append("")
            lines.append("Your models:")
            for choice in choices[:12]:
                value = str(choice.get("value") or "")
                label = str(choice.get("label") or value)
                lines.append(f"- `{value}` ({label})")
        lines.append("")
        lines.append(
            f"{channel_name} uses the model configured in Row-Bot unless this adapter "
            "implements per-conversation model storage."
        )
        return "\n".join(lines)

    raw = arg.strip()
    if raw.lower() == "default":
        return (
            f"{channel_name} cannot reset a per-conversation model here because "
            "the shared command path has no storage hook. Configure the channel "
            "model in Row-Bot."
        )
    try:
        canonical = canonicalize_model_selection(raw, "channels")
    except ModelSelectionError as exc:
        return f"Could not resolve `{raw}`: {exc}"
    return (
        f"Recognized `{canonical.ref}`, but {channel_name} cannot persist "
        "per-conversation model overrides through the shared command path. "
        "Configure the model in Row-Bot."
    )


_APPROVAL_WORDS = {
    "block": "nothing that makes changes runs",
    "approve": "Row-Bot asks you before anything that makes changes",
    "auto": "a reviewer approves what clearly matches what you asked; anything else asks you",
    "full": "nothing asks; every action runs and is recorded",
}


def _approval_words(mode: str, thread_id: str) -> str:
    """What *mode* does in this chat; a code folder's edits don't ask, except on Block."""
    from row_bot.approval_policy import EXCEPT_CODE_FOLDER_EDITS
    from row_bot.developer.tool_context import infer_workspace_id_from_thread

    words = _APPROVAL_WORDS[mode]
    if mode in {"approve", "auto"} and infer_workspace_id_from_thread(thread_id):
        words += EXCEPT_CODE_FOLDER_EDITS
    return words


def cmd_approval(channel_name: str, arg: str = "", *, thread_id: str | None = None) -> str:
    """Handle ``/approval [block|ask|auto]`` for channel conversations.

    Hands-off is never turned on from a channel: the person turns it on in the Row-Bot app, where a
    dialog says what it skips, and only for their own chats.
    """
    if not thread_id:
        return f"{channel_name} could not identify the current conversation thread."
    try:
        from row_bot.approval_policy import approval_label, known_approval_mode
        from row_bot.threads import _get_thread_approval_mode, set_approval_mode_elsewhere
        from row_bot.agent import clear_agent_cache
    except Exception as exc:
        return f"Could not inspect approval mode: {exc}"

    raw = str(arg or "").strip().lower()
    aliases = {"allow": "auto", "reviewed": "auto"}
    if not raw:
        mode = _get_thread_approval_mode(thread_id)
        return f"Approvals here: **{approval_label(mode)}**: {_approval_words(mode, thread_id)}."
    mode = known_approval_mode(aliases.get(raw, raw))
    if mode == "full":
        return ("Hands-off can only be turned on in the Row-Bot app, for your own chats. "
                "Here you can use `/approval block`, `/approval ask`, or `/approval auto`.")
    if mode not in {"block", "approve", "auto"}:
        return "Usage: `/approval block`, `/approval ask`, or `/approval auto`."
    before = _get_thread_approval_mode(thread_id)
    revision = set_approval_mode_elsewhere(thread_id, mode)
    from row_bot import activity_log, turn_approval
    from row_bot.full_autonomy import remember_level

    turn_approval.held_to(thread_id, mode)  # What works in the chat goes no further than this from its next action.
    remember_level(mode)
    clear_agent_cache()
    if revision:  # A window with the chat open shows the new level.
        from row_bot.application.client_platform import client_platform_service

        client_platform_service.projection.publish(thread_id, "resource.changed", {"revision": revision})
    now = _get_thread_approval_mode(thread_id)
    if now != before:
        activity_log.level_changed(thread_id, before, now, by="/approval in a chat app changed the approval level")
    words = f"Approvals here: **{approval_label(now)}**: {_approval_words(now, thread_id)}."
    return words if now == mode else f"This chat's agent works on {approval_label(now)} at most. {words}"


INCOGNITO_ON = ("Incognito is on: nothing in this chat is saved to memory unless you say so. "
                "Memories already saved from it stay; you can review them in Row-Bot under Knowledge.")
INCOGNITO_OFF = ("Incognito is off: memory reads this chat again from here on. "
                 "What was said while it was on is never read.")


def cmd_incognito(channel_name: str, arg: str = "", *, thread_id: str | None = None) -> str:
    """Handle ``/incognito [on|off]``: the same as the chat's Incognito switch in the app (N11)."""
    if not thread_id:
        return f"{channel_name} could not identify the current conversation thread."
    raw = str(arg or "").strip().lower()
    try:
        from row_bot.threads import incognito_state, set_thread_incognito

        if not raw:
            if incognito_state(thread_id).incognito:
                return "Incognito is on here: nothing in this chat is saved to memory unless you say so."
            return "Incognito is off here. Use `/incognito on` to keep this chat out of memory."
        if raw not in {"on", "off"}:
            return "Usage: `/incognito on` or `/incognito off`."
        state = set_thread_incognito(thread_id, raw == "on")
    except Exception as exc:
        log.warning("/incognito failed: %s", exc)
        return f"Could not change incognito: {exc}"
    return INCOGNITO_ON if state.incognito else INCOGNITO_OFF


_PROJECT_OUT_WORDS = {"none", "off", "out", "clear", "remove"}
_PROJECT_NAMES_SHOWN = 10
_SHARED_MOVE_IN = "Move a shared chat into a project in the Row-Bot app."


def _shared_chat(thread_id: str) -> bool:
    """Other people share this channel chat (a group or a channel thread), or it can't be told: every channel
    message records its chat's ref, so a chat without one is treated as shared."""
    try:
        from row_bot.tasks import get_thread_channel_ref

        ref = get_thread_channel_ref(thread_id)
    except Exception:
        return True
    return ref is None or bool(ref.get("shared"))


def _project_names(projects: list[dict]) -> str:
    names = [f"**{project['name']}**" for project in projects[:_PROJECT_NAMES_SHOWN]]
    more = len(projects) - len(names)
    return ", ".join(names) + (f" and {more} more" if more > 0 else "")


def _find_project(projects: list[dict], wanted: str) -> list[dict]:
    """The projects *wanted* names: one called exactly that, else those starting with it, else containing it."""
    key = wanted.casefold()
    for test in (lambda name: name == key, lambda name: name.startswith(key), lambda name: key in name):
        found = [project for project in projects if test(str(project["name"]).casefold())]
        if found:
            return found
    return []


def cmd_project(channel_name: str, arg: str = "", *, thread_id: str | None = None) -> str:
    """Handle ``/project [name|none]`` for one channel conversation (5.6 P7).

    ``/project`` says which project the chat is in; ``/project Writing`` moves it into one (its instructions
    apply from the next message); ``/project none`` moves it out. ``/new`` keeps the project. Projects are made
    in the Row-Bot app. A shared chat (a group or a channel thread) may only show its project or leave it:
    moving one in would put the project's instructions and files into answers everyone there sees, so that is
    done in the app, and it never lists, confirms or guesses the person's projects.
    """
    if not thread_id:
        return f"{channel_name} could not identify the current conversation thread."
    try:
        from row_bot import chat_projects

        current = chat_projects.project_of(thread_id)
        here = chat_projects.get_project(current) if current else None
        wanted = " ".join(str(arg or "").split()).strip("\"'“”")
        open_projects = chat_projects.list_projects()
        others = [project for project in open_projects if project["id"] != current]
        shared = _shared_chat(thread_id)

        if not wanted:
            if here:
                lines = [f"This chat is in the **{here['name']}** project. `/project none` takes it out."]
                if not shared and others:
                    lines.append(f"Or move it with `/project <name>`: {_project_names(others)}.")
                return "\n".join(lines)
            if shared:
                return f"This chat isn't in a project. {_SHARED_MOVE_IN}"
            if not open_projects:
                return "This chat isn't in a project. Make one in the Row-Bot app, then use `/project <name>` here."
            return f"This chat isn't in a project. Move it into one with `/project <name>`: {_project_names(others)}."

        if wanted.casefold() in _PROJECT_OUT_WORDS:
            if not here:
                return "This chat isn't in a project."
            chat_projects.move_conversations([thread_id], "")
            return f"This chat is out of **{here['name']}** now. Its instructions no longer apply here."

        if shared:
            return _SHARED_MOVE_IN
        found = _find_project(open_projects, wanted)
        if not found:
            archived = _find_project([project for project in chat_projects.list_projects(include_archived=True)
                                      if project["archived"]], wanted)
            if len(archived) == 1:
                return (f"**{archived[0]['name']}** is archived. Unarchive it in the Row-Bot app "
                        "to move chats into it.")
            names = f" Your projects: {_project_names(open_projects)}." if open_projects else ""
            return f'No project is called "{wanted}".{names}'
        if len(found) > 1:
            return f'More than one project matches "{wanted}": {_project_names(found)}. Use its full name.'
        project = found[0]
        if project["id"] == current:
            return f"This chat is already in **{project['name']}**."
        chat_projects.move_conversations([thread_id], project["id"])
        return f"This chat is in **{project['name']}** now: its instructions apply from your next message."
    except Exception:
        log.warning("/project failed", exc_info=True)
        return "Couldn't change this chat's project; try again in the Row-Bot app."


def cmd_reasoning(channel_name: str, arg: str = "", *, thread_id: str | None = None) -> str:
    """Handle exact per-thread, per-model reasoning controls."""
    if not thread_id:
        return f"{channel_name} could not identify the current conversation thread."
    try:
        from row_bot.agent import clear_agent_cache
        from row_bot.models import clear_llm_cache, get_current_model
        from row_bot.providers.reasoning import apply_reasoning_command
        from row_bot.providers.resolution import resolve_provider_config
        from row_bot.threads import _get_thread_model_override

        selected = _get_thread_model_override(thread_id) or get_current_model()
        resolved = resolve_provider_config(selected, allow_legacy_local=True)
        response = apply_reasoning_command(thread_id, resolved.selection_ref, arg)
        clear_agent_cache()
        clear_llm_cache()
        return response
    except Exception as exc:
        log.warning("/reasoning failed: %s", exc)
        return f"Could not update reasoning: {exc}"


def cmd_profiles(channel_name: str, arg: str = "") -> str:
    """Handle ``/profiles [query]`` for channel conversations."""
    try:
        from row_bot.agent_commands import format_agent_profiles

        return format_agent_profiles(arg)
    except Exception as exc:
        log.warning("/profiles failed: %s", exc)
        return f"Could not list Agent Profiles: {exc}"


def cmd_profile(channel_name: str, arg: str = "", *, thread_id: str | None = None) -> str:
    """Handle ``/profile [slug|clear]`` for one channel conversation."""
    try:
        from row_bot.agent_commands import handle_thread_profile_command

        return handle_thread_profile_command(thread_id, arg)
    except Exception as exc:
        log.warning("/profile failed: %s", exc)
        return f"Could not update Agent Profile: {exc}"


def cmd_agents(channel_name: str, arg: str = "", *, thread_id: str | None = None) -> str:
    """Handle ``/agents`` for one channel conversation."""
    if not thread_id:
        return f"{channel_name} could not identify the current conversation thread."
    try:
        from row_bot.agent_commands import format_agents_status

        include_all = str(arg or "").strip().lower() in {"all", "global"}
        return format_agents_status(parent_thread_id=thread_id, include_all=include_all)
    except Exception as exc:
        log.warning("/agents failed: %s", exc)
        return f"Could not inspect Agent Runs: {exc}"


def cmd_agent(
    channel_name: str,
    text: str,
    *,
    thread_id: str | None = None,
    enabled_tool_names: list[str] | None = None,
) -> str:
    """Handle ``/agent [profile] <task>`` for one channel conversation."""
    if not thread_id:
        return f"{channel_name} could not identify the current conversation thread."
    try:
        from row_bot.agent_commands import (
            format_agent_spawn_started,
            format_agent_spawn_usage,
            parse_agent_spawn_text,
            spawn_agent_from_request,
        )

        from row_bot.channels.runtime import inbound

        request = parse_agent_spawn_text(inbound(text))
        if request is None:
            return format_agent_spawn_usage()
        run = spawn_agent_from_request(
            thread_id,
            request,
            enabled_tool_names=enabled_tool_names,
        )
        return format_agent_spawn_started(run, request)
    except Exception as exc:
        log.warning("/agent failed: %s", exc)
        return f"Could not start Agent: {exc}"


def cmd_goal(channel_name: str, arg: str = "", *, thread_id: str | None = None) -> str:
    """Handle ``/goal`` for one channel conversation."""
    if not thread_id:
        return f"{channel_name} could not identify the current conversation thread."
    try:
        from row_bot.goals import handle_goal_command

        return handle_goal_command(thread_id, arg)
    except Exception as exc:
        log.warning("/goal failed: %s", exc)
        return f"Could not update Goal Mode: {exc}"


def cmd_help(channel_name: str) -> str:
    """Handle ``/help`` by listing channel-safe commands."""
    lines = ["**Available Commands:**"]
    for cmd in COMMANDS:
        lines.append(f"- `{cmd.name}` - {cmd.description}")
    lines.append("")
    lines.append("Skill discovery:")
    lines.append("- `/skills` lists available skills")
    lines.append("- `/skills <query>` filters skills")
    lines.append("- `/skill <query>` activates one matching skill")
    lines.append("- `/noskill [query]` disables an active or matching skill")
    lines.append("- `/skillreset` also works where hyphenated bot commands are not supported")
    return "\n".join(lines)



def cmd_tools(channel_name: str) -> str:
    """Handle ``/tools`` — list enabled tools."""
    try:
        from row_bot.tools.registry import get_enabled_tools
        tools = get_enabled_tools()
        if not tools:
            return "No tools enabled."
        lines = [f"**Enabled Tools ({len(tools)}):**"]
        for t in tools:
            lines.append(f"• {t.display_name}")
        return "\n".join(lines)
    except Exception as exc:
        return f"Error listing tools: {exc}"


def cmd_stop(channel_name: str) -> str:
    """Handle ``/stop`` — attempt to stop the current generation."""
    try:
        from row_bot.agent import cancel_current_generation
        cancel_current_generation()
        return "⏹️ Generation stopped."
    except (ImportError, AttributeError):
        return "⏹️ Stop not available in this context."
    except Exception as exc:
        return f"Error stopping generation: {exc}"


# ── Dispatch helper ──────────────────────────────────────────────────

def cmd_skill(
    channel_name: str,
    text: str,
    *,
    thread_id: str | None = None,
) -> str:
    """Handle Smart Skills commands for channel conversations."""
    return cmd_skill_result(channel_name, text, thread_id=thread_id).text


def cmd_skill_result(
    channel_name: str,
    text: str,
    *,
    thread_id: str | None = None,
):
    """Handle Smart Skills commands and return a structured result."""
    if not thread_id:
        from row_bot.skills_activation import SkillCommandResult
        return SkillCommandResult(
            "error",
            f"{channel_name} could not identify the current conversation thread, "
            "so Smart Skills were not changed.",
        )
    try:
        from row_bot.skills_activation import SkillCommandResult, apply_channel_skill_command
        result = apply_channel_skill_command(
            thread_id,
            normalize_skill_command_text(text),
        )
        return result or SkillCommandResult("error", "Smart Skills command not recognized.")
    except Exception as exc:
        log.warning("/skill failed: %s", exc)
        from row_bot.skills_activation import SkillCommandResult
        return SkillCommandResult("error", f"Could not update Smart Skills: {exc}")


NEW_COMMAND_TOKENS = {"/new", "/newthread"}

_HANDLER_MAP = {
    "/status": lambda ch, _arg: cmd_status(ch),
    "/model":  cmd_model,
    "/help":   lambda ch, _arg: cmd_help(ch),
    "/tools":  lambda ch, _arg: cmd_tools(ch),
    "/stop":   lambda ch, _arg: cmd_stop(ch),
}


def dispatch(
    channel_name: str,
    text: str,
    *,
    thread_id: str | None = None,
    enabled_tool_names: list[str] | None = None,
    new_conversation: Callable[[], str | None] | None = None,
) -> str | None:
    """Try to dispatch *text* as a slash command.

    Returns the response string if *text* matches a known command,
    or ``None`` if it is not a command (so the caller should treat it
    as a regular message). *new_conversation* is how ``/new`` moves the
    chat the command came from to a fresh conversation.
    """
    text = text.strip()
    if not text.startswith("/"):
        return None

    parts = text.split(maxsplit=1)
    cmd = parts[0].lower()
    arg = parts[1] if len(parts) > 1 else ""

    if cmd in NEW_COMMAND_TOKENS:
        return cmd_new(channel_name, new_conversation)

    if cmd in SKILL_COMMAND_TOKENS:
        return cmd_skill(channel_name, text, thread_id=thread_id)

    if cmd in APPROVAL_COMMAND_TOKENS:
        return cmd_approval(channel_name, arg, thread_id=thread_id)

    if cmd in PROFILES_COMMAND_TOKENS:
        return cmd_profiles(channel_name, arg)

    if cmd in PROFILE_COMMAND_TOKENS:
        return cmd_profile(channel_name, arg, thread_id=thread_id)

    if cmd in AGENTS_COMMAND_TOKENS:
        return cmd_agents(channel_name, arg, thread_id=thread_id)

    if cmd in AGENT_COMMAND_TOKENS:
        return cmd_agent(
            channel_name,
            text,
            thread_id=thread_id,
            enabled_tool_names=enabled_tool_names,
        )

    if cmd in GOAL_COMMAND_TOKENS:
        return cmd_goal(channel_name, arg, thread_id=thread_id)

    if cmd in REASONING_COMMAND_TOKENS:
        return cmd_reasoning(channel_name, arg, thread_id=thread_id)

    if cmd in INCOGNITO_COMMAND_TOKENS:
        return cmd_incognito(channel_name, arg, thread_id=thread_id)

    if cmd in PROJECT_COMMAND_TOKENS:
        return cmd_project(channel_name, arg, thread_id=thread_id)

    handler = _HANDLER_MAP.get(cmd)
    if handler is None:
        return None  # not a known command — treat as regular message

    try:
        return handler(channel_name, arg)
    except Exception as exc:
        log.warning("Command %s failed: %s", cmd, exc)
        return f"❌ Command error: {exc}"
