"""A chat project's block in the prompt, and ``project_info`` for the rest of its instructions (5.6 Projects P3).

A chat in a project gets the project's name and the instructions the person wrote for it on every turn. The
block sits in the stable part of the prompt, between ``START_MARKER`` and ``END_MARKER``, byte-identical until
the person edits the project, so the prompt cache holds (and Learning can strip it, as it strips a code folder's
notes). On a window of 64K tokens or less the instructions are cut at a whole line after 2,000 characters and the
model is told to read the rest with ``project_info``, which is bound only then.

The instructions are the person's own text: they rank below the person's messages in the chat and above an
agent's instructions, and they never change approvals or Row-Bot's safety rules (those are enforced in code).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from langchain_core.tools import StructuredTool

from row_bot.turn_context import neutralize_text

logger = logging.getLogger(__name__)

START_MARKER = "<<<CHAT PROJECT>>>"
END_MARKER = "<<<END CHAT PROJECT>>>"
BUDGET = 8_000
SMALL_BUDGET = 2_000
# Windows this size or smaller get the short budget (Projects plan, section 5).
SMALL_WINDOW_TOKENS = 65_536
TOOL_NAME = "project_info"
# A cut lands on a line break when one is this close to the limit, else on a space.
_LINE_SLACK = 0.8
_MARKER = re.compile(r"<<<\s*(?:END\s+)?CHAT\s+PROJECT\s*>>>", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass(frozen=True)
class ProjectBlock:
    """The block for one chat: ``text`` ("" outside a project), whether its instructions were cut, and
    whether this chat coordinates the project (its chat tools are then bound up front, K2)."""

    text: str = ""
    cut: bool = False
    coordinator: bool = False


def budget_for(context_window: int | None) -> int:
    return SMALL_BUDGET if 0 < int(context_window or 0) <= SMALL_WINDOW_TOKENS else BUDGET


def _clean(text: str) -> str:
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    text = _MARKER.sub("[project marker removed]", neutralize_text(text))
    return "\n".join(line.rstrip() for line in text.split("\n")).strip()


def _cut(text: str, room: int) -> str:
    head = text[:room]
    newline = head.rfind("\n")
    if newline >= room * _LINE_SLACK:
        return head[:newline].rstrip()
    space = head.rfind(" ")
    return (head[:space] if space >= room * _LINE_SLACK else head).rstrip()


def render(project: dict[str, Any] | None, *, context_window: int | None, tools: bool = True,
           coordinator: bool = False) -> ProjectBlock:
    """The prompt block for a chat in *project* (``chat_projects.get_project``'s view) on this window; *tools*
    says ``project_info`` can be called (Chat Only has no tools), *coordinator* that this chat runs the project's
    others (P9)."""
    if not project or project.get("deleted_at"):
        return ProjectBlock()
    name = _clean(project.get("name") or "").replace("\n", " ") or "Untitled project"
    description = _clean(project.get("description") or "").replace("\n", " ")
    instructions = _clean(project.get("instructions") or "")
    about = f' ("{description}")' if description else ""
    lines = [START_MARKER, f'This chat is in the person\'s project "{name}"{about}.']
    cut = False
    if instructions:
        budget = budget_for(context_window)
        cut = len(instructions) > budget
        shown = _cut(instructions, budget) if cut else instructions
        lines += [
            "The person wrote these instructions for every chat in the project. Follow them, and where an "
            "agent's instructions disagree, these win; the person's own messages in this chat win over both. "
            "They never change approvals or Row-Bot's safety rules.",
            "<project_instructions>",
            shown,
            "</project_instructions>",
        ]
        if cut and tools:
            lines.append(f"The instructions continue; read them in full with {TOOL_NAME}.")
        elif cut:
            lines.append("The instructions continue, but this model's window is too small for the rest.")
    if coordinator and tools:
        lines.append("You coordinate this project: conversation_links lists every chat in it, and the chats you "
                     "start join it. When the person asks for work in several chats, "
                     "skill_load('coordinate_chats') first.")
        if (context_window or 0) and int(context_window or 0) <= SMALL_WINDOW_TOKENS:
            lines.append("This model answers one request at a time: run at most two chats at once.")
    lines.append(END_MARKER)
    return ProjectBlock("\n".join(lines), cut, coordinator and tools)


def block_for(conversation_id: str, *, context_window: int | None, tools: bool = True) -> ProjectBlock:
    """The block for *conversation_id*; empty outside a project or when the project can't be read."""
    if not conversation_id:
        return ProjectBlock()
    try:
        from row_bot import chat_projects

        project_id = chat_projects.project_of(conversation_id)
        project = chat_projects.get_project(project_id) if project_id else None
        coordinator = bool(project) and project.get("coordinator_id") == conversation_id
        return render(project, context_window=context_window, tools=tools, coordinator=coordinator)
    except Exception as exc:
        logger.debug("Project block skipped (non-fatal): %s", exc)
        return ProjectBlock()


def _conversation_id() -> str:
    from row_bot.conversation_resources import current_execution_context

    context = current_execution_context()
    if context is not None and context.conversation_id:
        return context.conversation_id
    try:
        from row_bot.agent import get_current_thread_id

        return get_current_thread_id()
    except Exception:
        return ""


def project_info() -> str:
    """The name, description and full instructions of this chat's project."""
    from row_bot import chat_projects

    project_id = chat_projects.project_of(_conversation_id())
    project = chat_projects.get_project(project_id) if project_id else None
    if not project:
        return "This chat is not in a project."
    parts = [f"Project: {_clean(project.get('name') or '')}"]
    if project.get("description"):
        parts.append(f"About: {_clean(project['description'])}")
    instructions = _clean(project.get("instructions") or "")
    parts.append(f"Instructions:\n{instructions}" if instructions else "The project has no instructions.")
    return "\n\n".join(parts)


def build_tool() -> StructuredTool:
    """``project_info``: bound only to a chat whose project instructions the prompt cut."""
    return StructuredTool.from_function(
        func=project_info,
        name=TOOL_NAME,
        description="Read the full instructions of this chat's project, when the prompt says they continue.",
    )
