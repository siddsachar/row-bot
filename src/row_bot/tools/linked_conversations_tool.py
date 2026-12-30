"""Linked conversations (5.3.1 C): start or propose a conversation, message another, look into one, stop one, list
them; what Row-Bot coordinates several chats with (5.5.2)."""

from __future__ import annotations

import json
from typing import Any, Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from row_bot.tools import registry
from row_bot.tools.base import BaseTool


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _refused_here() -> str:
    """Helpers do quick sub-tasks in their parent's turn; a conversation of its own starts from a chat."""
    from row_bot.agent import get_active_runtime_context

    surface = str((get_active_runtime_context() or {}).get("runtime_surface") or "")
    if surface in {"agent", "agent_child"}:
        return "A helper can't start, message, read or stop conversations: say what's needed in your result instead."
    return ""


class _StartInput(BaseModel):
    title: str = Field(description="A few words.")
    message: str = Field(description="Its first message, with everything the work needs.")
    mode: Literal["fresh", "fork"] = Field(default="fresh", description="fork adds this chat's recent messages.")
    report: bool = Field(default=True, description="false: only for the person, its result doesn't come back here.")
    propose: bool = Field(default=False, description="Only offer it: the person starts it with one tap.")
    own_copy: bool = Field(default=False, description="Code work: its own Git worktree and branch of this chat's "
                           "code folder. Otherwise it shares the folder.")
    approval_mode: Literal["", "block", "approve", "auto"] = Field(
        default="", description="A stricter approval level; empty keeps this chat's.")


class _ReadInput(BaseModel):
    conversation: str = Field(description="Its name or id.")
    messages: int = Field(default=6, ge=1, le=20, description="How many of its last messages.")


class _StopInput(BaseModel):
    conversation: str = Field(description="Its name or id.")
    why: str = Field(default="", description="In a few words.")


class _SendInput(BaseModel):
    conversation: str = Field(description="The conversation to message: its name or id (a workflow's too).")
    message: str = Field(description="The message. It arrives there as a message from this conversation.")
    reply: bool = Field(default=True, description="false: an update that needs no answer.")
    when: Literal["now", "next_run"] = Field(default="now", description="next_run: a workflow reads it on its next run.")


def _start(title: str, message: str, mode: str = "fresh", report: bool = True, propose: bool = False,
           approval_mode: str = "", own_copy: bool = False) -> str:
    from row_bot import linked_conversations as linked

    if refused := _refused_here():
        return refused
    try:
        card = linked.start(title, message, mode=mode, propose=propose, approval_mode=approval_mode, report=report,
                            own_copy=own_copy)
    except linked.NotAllowed as refused:
        return str(refused)
    except linked.LinkError as error:
        return f"Not started: {error}"
    if card["proposed"]:
        next_step = ("The person sees a card to start it or say not now. Mention it in one sentence; don't "
                     "start it yourself.")
    else:
        next_step = ("It's working now. " + ("Its result comes back here as a message: don't wait or check for it. "
                                             if report else "Nothing comes back from it. ")
                     + "Carry on here, or end your turn.")
    from row_bot.chat_links import link

    opens = {"link": link(card["conversation_id"], card["title"])} if card["conversation_id"] else {}
    copy = {}
    if own_copy:  # Where the person finds the work.
        from row_bot.developer.worktrees import get_worktree_for_thread

        made = get_worktree_for_thread(card["conversation_id"]) or {}
        copy = {"own_copy": {"folder": made.get("worktree_path"), "branch": made.get("branch_name")}}
    return _json({"ok": True, "kind": "linked_conversation", "link_id": card["link_id"], "title": card["title"],
                  "conversation_id": card["conversation_id"], "state": card["state"], "proposed": card["proposed"], **opens, **copy,
                  "display_summary": ("Proposed: " if card["proposed"] else "Started: ") + card["title"],
                  "next": next_step})


def _send(conversation: str, message: str, reply: bool = True, when: str = "now") -> str:
    from row_bot import linked_conversations as linked

    if refused := _refused_here():
        return refused
    try:
        return linked.send(conversation, message, reply=reply, when=when)  # type: ignore[arg-type]
    except linked.LinkError as error:
        return f"Not sent: {error}"


def _read(conversation: str, messages: int = 6) -> str:
    from row_bot import linked_conversations as linked

    if refused := _refused_here():
        return refused
    try:
        return linked.read(conversation, messages)
    except linked.LinkError as error:
        return f"Not read: {error}"


def _stop(conversation: str, why: str = "") -> str:
    from row_bot import linked_conversations as linked

    if refused := _refused_here():
        return refused
    try:
        return linked.stop(conversation, why)
    except linked.LinkError as error:
        return f"Not stopped: {error}"


def _links() -> str:
    from row_bot import linked_conversations as linked
    from row_bot.chat_links import link
    from row_bot.coordinated_chats import state_words

    try:
        source = linked.origin()
    except linked.LinkError as error:
        return str(error)
    found = linked.links(source.conversation_id)
    if not found:
        return "This conversation hasn't started, proposed or messaged any conversations."
    words = {"proposed": "proposed, waiting for the person", "dismissed": "not started",
             "expired": "proposal expired", "done": "done"}
    lines = []
    for card in found:
        if not card["conversation_id"]:
            lines.append(f"- {card['title']}: {words[card['state']]}")
            continue
        lines.append(f"- {link(card['conversation_id'], card['title'])}: {state_words(card)}"
                     + (f". Last said there: {card['last']}" if card["last"] else ""))
    return "\n".join(lines)


class LinkedConversationsTool(BaseTool):

    @property
    def name(self) -> str:
        return "linked_conversations"

    @property
    def display_name(self) -> str:
        return "🔗 Linked conversations"

    @property
    def description(self) -> str:
        return ("Run work in separate conversations and coordinate them: start, message, read, stop and list them; "
                "their results come back.")

    @property
    def enabled_by_default(self) -> bool:
        return True

    @property
    def required_api_keys(self) -> dict[str, str]:
        return {}

    def as_langchain_tools(self) -> list:
        return [
            StructuredTool.from_function(
                func=_start, name="conversation_start", args_schema=_StartInput,
                description=("Only when the person asks for a separate conversation, or to coordinate or run work in "
                             "several: start one that runs now, which they can open and stop. Its result comes back "
                             "here. Otherwise do the work here (a helper for a sub-task). For several, "
                             "skill_load('coordinate_chats') first.")),
            StructuredTool.from_function(
                func=_send, name="conversation_send", args_schema=_SendInput,
                description=("Message another conversation (a workflow's too) by name or id. It starts a turn "
                             "there, or is read at its next step, and its reply comes back here; reply=false for "
                             "updates that need no answer. "
                             "Don't answer a reply just to acknowledge it.")),
            StructuredTool.from_function(
                func=_links, name="conversation_links",
                description="List the conversations this one started, proposed or messaged, with their state."),
            StructuredTool.from_function(
                func=_read, name="conversation_read", args_schema=_ReadInput,
                description="Look into another conversation: what it is doing now and its last messages."),
            StructuredTool.from_function(
                func=_stop, name="conversation_stop", args_schema=_StopInput,
                description="Stop what another conversation is doing (one you didn't start: once approved)."),
        ]

    def execute(self, query: str) -> str:
        return _links()


registry.register(LinkedConversationsTool())
