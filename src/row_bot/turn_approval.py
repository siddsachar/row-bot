"""The approval level a turn works under when the person changes the chat's level while it works.

A turn starts on its chat's level. The person can move that level in the chat's own control at any time, and the
turn's next action uses it; an action already running finishes. Only that control counts here: a setting a tool
saves, a command in a chat app or a workflow's own level never moves a running turn.

- A turn the person started follows them both ways, as far as a new turn of the chat could go (never Hands-off
  where others share the chat, never past its agent's own level).
- Everything else that works in or for the chat (a workflow, a goal's next step, a helper agent) only gets
  stricter: moved back, it returns to the level it started on.
- A turn started on Block was given no tools that change things, so a looser level starts with the next message.
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Mapping

from row_bot.approval_policy import known_approval_mode, normalize_approval_mode, stricter_approval_mode

logger = logging.getLogger(__name__)

# Numbers the choices and the turns between them. It starts at the clock, so a turn that waited on a card through a
# restart still comes before every later choice.
_numbers = itertools.count(time.time_ns())
_lock = threading.Lock()
# Each chat's latest choice, as the chat's row keeps it (None: never one); read once per chat (and data folder).
_chosen: dict[tuple[str, str], tuple[int, str] | None] = {}


@dataclass(frozen=True)
class TurnLevel:
    """What a running turn started on: its *level*, *since* when choices count, and whether it *follows* the
    person's own both ways."""

    level: str
    since: int
    follows: bool = False


def number() -> int:
    """The next number: a turn that takes it before reading its chat's level misses no later choice."""

    with _lock:
        return next(_numbers)


def person_chose(conversation_id: str, level: object) -> None:
    """The person picked *level* in the chat's own control. Called once the chat's row has it, so a turn that read
    the row before comes before this choice."""

    from row_bot.threads import _save_level_choice

    choice = (number(), normalize_approval_mode(level))
    with _lock:
        _chosen[_key(conversation_id)] = choice
    try:
        _save_level_choice(conversation_id, f"{choice[0]}:{choice[1]}")
    except Exception:  # What runs now has it; only work that waits through a restart would miss it.
        logger.warning("The approval level's change could not be kept for a restart", exc_info=True)


def forget(conversation_id: str) -> None:
    """The conversation was deleted."""

    with _lock:
        _chosen.pop(_key(conversation_id), None)


def starting(level: object, configurable: Mapping[str, Any] | None) -> TurnLevel:
    """What a turn starts on, from its *level* and its config. One that doesn't say when choices count only gets
    stricter, from now on."""

    found = configurable or {}
    since = _since(found)
    return TurnLevel(normalize_approval_mode(level), number() if since is None else since,
                     since is not None and _the_persons_own(found))


def _since(configurable: Mapping[str, Any]) -> int | None:
    found = configurable.get("approval_turn")
    since = found.get("since") if isinstance(found, Mapping) else None
    return since if isinstance(since, int) else None


def _the_persons_own(configurable: Mapping[str, Any]) -> bool:
    """Whether the person's own message started this turn (``workflow_turns.turn_kind``). A chat its helpers woke
    and a helper carry the kind of the turn they work for, but nobody wrote to them; a turn that doesn't say is
    not the person's."""

    return (configurable.get("turn_kind") == "" and not configurable.get("orchestration_internal_wake")
            and not configurable.get("agent_run_id"))


def carried_on(config: Mapping[str, Any] | None) -> dict[str, Any]:
    """The ``approval_turn`` of what goes on from *config* by itself (a chat woken by its helpers, a goal's next
    step): it only gets stricter, by every choice since that turn began."""

    return {"since": _since((config or {}).get("configurable") or {}) or 0}


def level_now(turn: TurnLevel, conversation_id: str, profile: Mapping[str, Any] | None) -> str:
    """The level the next action of a turn of *conversation_id* runs under; *profile*: its agent.

    When it can't be worked out, the turn stays on its own level, never looser than Ask.
    """

    if not conversation_id:
        return turn.level
    try:
        level = turn.level
        chats = _chats(conversation_id)
        follows = turn.follows and turn.level != "block" and len(chats) == 1  # More than one: a helper's.
        for chat in chats:
            choice = _choice(chat)
            if choice is None or choice[0] <= turn.since:
                continue
            if follows:
                level = _as_a_new_turn(chat, choice[1], profile)
            else:
                level = stricter_approval_mode(level, choice[1])
        return level
    except Exception:
        logger.warning("The chat's approval level could not be read; keeping the turn's own", exc_info=True)
        return stricter_approval_mode(turn.level, "approve")


def _key(conversation_id: str) -> tuple[str, str]:
    from row_bot import threads

    return str(threads.DB_PATH), str(conversation_id)


def _choice(conversation_id: str) -> tuple[int, str] | None:
    key = _key(conversation_id)
    with _lock:
        if key in _chosen:
            return _chosen[key]
    from row_bot.threads import _load_level_choice

    when, _, level = _load_level_choice(conversation_id).partition(":")
    saved = known_approval_mode(level)
    found = (int(when), saved) if when.isdigit() and saved else None
    with _lock:
        return _chosen.setdefault(key, found)


def _chats(conversation_id: str) -> list[str]:
    """The conversation, then the ones behind it when it is a helper agent's."""

    from row_bot.agent_runs import get_agent_run_for_thread

    found: list[str] = []
    current = conversation_id
    while current and current not in found:
        found.append(current)
        current = str((get_agent_run_for_thread(current) or {}).get("parent_thread_id") or "")
    return found


def _as_a_new_turn(conversation_id: str, level: str, profile: Mapping[str, Any] | None) -> str:
    from row_bot.full_autonomy import cap_for_conversation

    return capped_by_agent(cap_for_conversation(conversation_id, level), profile)


def capped_by_agent(level: object, profile: Mapping[str, Any] | None) -> str:
    """*level*, never looser than the agent's own (its saved profile)."""

    policy = (profile or {}).get("approval_policy_json")
    own = known_approval_mode(policy.get("mode")) if isinstance(policy, Mapping) else None
    return stricter_approval_mode(level, own) if own else normalize_approval_mode(level)
