"""Approve the rest of a conversation's actions of one kind (F21, 5.3.1 B2).

A person answering an approval card can approve that action and every later
one of the same kind: for the rest of the turn, or for the rest of the
conversation ("Allow in this chat"). A command counts by what it does, in the
chat's folder (``tools/command_effects``). Any tool qualifies, except actions that
reach other people, cost money, delete, publish code, read Row-Bot's private
data, carry a high risk, or that only the person may approve: those always
ask each time. Grants live in memory, belong to one conversation, and end
with the turn or the conversation (or a restart).
"""

from __future__ import annotations

import re
import threading
from collections.abc import Mapping
from typing import Any, Literal

Scope = Literal["turn", "chat"]

# Commands are of the kinds their card's "command_covers" names, by their tool and in that folder; these classes
# always ask, and so does a command whose card names none.
_COMMAND_TOOLS = frozenset({"developer_run_command", "run_command", "start_process", "wait_for"})
_ALWAYS_ASK_COMMANDS = frozenset({"delete", "git_push", "git_pr"})
# Words in a tool's name or a card's label for actions that always ask.
_ALWAYS_ASK = re.compile(
    r"send|post|repl(?:y|ies)|forward|invite|share|publish|delete|remove|erase|unlink|uninstall|"
    r"pay|purchase|buy|checkout|push|pull_request|git_pr|private|password|permission",
    re.IGNORECASE,
)

_LOCK = threading.Lock()
_GRANTS: dict[Scope, dict[str, set[str]]] = {"turn": {}, "chat": {}}


def _kinds(item: Any) -> set[str] | None:
    if not isinstance(item, Mapping):
        return None
    if item.get("person_only") or item.get("x_post") or str(item.get("risk_class") or "") in {"high", "critical"}:
        return None
    tool = str(item.get("tool") or "")
    if not tool:
        return None
    if item.get("action") == "use_app":
        # Approving an app already covers it for the chat; allowing every app would be more than the card says.
        return None
    args = item.get("args") if isinstance(item.get("args"), Mapping) else {}
    if tool in _COMMAND_TOOLS and (args.get("command") or tool != "wait_for"):  # Others wait for a time or a page.
        from row_bot.developer.runtime import classify_command_action

        action = classify_command_action(str(args.get("command") or ""))
        if action in _ALWAYS_ASK_COMMANDS or _ALWAYS_ASK.search(str(item.get("label") or "")):
            return None
        if item.get("grant_kind"):  # A card may name a narrower kind, as below.
            return {f"{tool}:{item['grant_kind']}"}
        covers = item.get("command_covers")
        kinds, folder = (covers.get("kinds"), covers.get("folder")) if isinstance(covers, Mapping) else (None, None)
        if not folder or not isinstance(kinds, list) or not all(isinstance(kind, str) and kind for kind in kinds):
            return None
        return {f"{tool}:{kind}:{folder}" for kind in kinds} or None
    if _ALWAYS_ASK.search(tool) or _ALWAYS_ASK.search(str(item.get("label") or "")):
        return None
    # A card may name a narrower kind than its tool: a file tool's new files and its changes to files there
    # now (#1822), so allowing one never allows the other.
    return {str(item.get("grant_kind") or tool)}


def approval_kinds(interrupt: Any) -> frozenset[str] | None:
    """The kinds one approval covers, or None when any of its actions must always ask."""
    items = interrupt if isinstance(interrupt, list) else [interrupt]
    kinds: set[str] = set()
    for item in items:
        own = _kinds(item)
        if own is None:
            return None
        kinds |= own
    return frozenset(kinds) or None


def covers_in_words(interrupt: Any) -> str:
    """What "Allow in this chat" covers, for the card of a command that has it; "" for any other."""
    from row_bot.tools import command_effects

    items = interrupt if isinstance(interrupt, list) else [interrupt]
    covers = [(str(item["tool"]), item["command_covers"]) for item in items
              if isinstance(item, Mapping) and isinstance(item.get("command_covers"), Mapping)]
    if not covers or len(covers) != len(items) or len({tool for tool, _covers in covers}) > 1 or (
            approval_kinds(interrupt) is None):
        return ""
    return command_effects.covers_in_words({kind for _tool, each in covers for kind in each["kinds"]}, covers[0][0])


def grant(conversation_id: str, kinds: frozenset[str], scope: Scope = "turn") -> None:
    with _LOCK:
        _GRANTS[scope].setdefault(conversation_id, set()).update(kinds)


def granted(conversation_id: str, interrupt: Any) -> bool:
    """True when every action of this approval was approved for the rest of the turn or the chat."""
    kinds = approval_kinds(interrupt)
    if not kinds:
        return False
    with _LOCK:
        allowed = _GRANTS["turn"].get(conversation_id, set()) | _GRANTS["chat"].get(conversation_id, set())
    return kinds <= allowed


def end_turn(conversation_id: str) -> None:
    with _LOCK:
        _GRANTS["turn"].pop(conversation_id, None)


def end_chat(conversation_id: str) -> None:
    """The conversation was deleted: what it allowed goes with it."""
    with _LOCK:
        _GRANTS["turn"].pop(conversation_id, None)
        _GRANTS["chat"].pop(conversation_id, None)
