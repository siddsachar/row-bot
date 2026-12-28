"""The approval level a turn works under: the stricter of its chat's and its agent's own, also when the chat's
level changes while it works.

A turn starts on its chat's level, or its agent's own when that is stricter. The person can move the chat's level in
its own control at any time, and the turn's next action uses it; an action already running finishes. A command in a
chat app (/approval) only holds back what runs: a stricter level counts from the next action, a looser one from the
next message. A setting a tool saves or a workflow's own level never moves a running turn.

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
from dataclasses import dataclass, replace
from typing import Any, Callable, Mapping

from row_bot.approval_policy import known_approval_mode, normalize_approval_mode, stricter_approval_mode

logger = logging.getLogger(__name__)

# Numbers the choices and the turns between them. It starts at the clock, so a turn that waited on a card through a
# restart still comes before every later choice.
_numbers = itertools.count(time.time_ns())
_lock = threading.Lock()


@dataclass(frozen=True)
class _Picked:
    """The person's latest choice in the chat's own control (*number*, *level*; 0: never one), and what a chat app
    held the chat to since: each level with the number it was last said."""

    number: int = 0
    level: str = ""
    held: tuple[tuple[int, str], ...] = ()

    def saved(self) -> str:
        return ";".join(f"{number}:{level}" for number, level in ((self.number, self.level), *self.held))

    @classmethod
    def read(cls, saved: str) -> _Picked:
        found = [(int(number), level) for number, _, level in (part.partition(":") for part in saved.split(";"))
                 if number.isdigit()]
        (number, level), *held = found or [(0, "")]
        return cls(number, known_approval_mode(level) or "",
                   tuple((when, mode) for when, mode in held if known_approval_mode(mode)))


# What was picked in each chat, as the chat's row keeps it; read once per chat (and data folder).
_chosen: dict[tuple[str, str], _Picked] = {}
_keeping = threading.Lock()  # One change at a time, so the latest is the one saved.
# What the latest turn a chat app started in each chat began on; its card waits in memory too.
_began: dict[tuple[str, str], tuple[int, str]] = {}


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

    _keep(conversation_id, lambda _before, when: _Picked(when, normalize_approval_mode(level)))


def held_to(conversation_id: str, level: object) -> None:
    """The chat's level was set to *level* outside its own control (/approval in a chat app). What works in the
    chat goes no further than it from its next action, and is never loosened by it. The person's next choice in
    the chat's own control counts instead. Called once the chat's row has it."""

    mode = normalize_approval_mode(level)
    _keep(conversation_id, lambda before, when: replace(
        before, held=(*((number, other) for number, other in before.held if other != mode), (when, mode))))


def _keep(conversation_id: str, change: Callable[[_Picked, int], _Picked]) -> None:
    from row_bot.threads import _save_level_choice

    with _keeping:
        try:
            before = _picked(conversation_id)
        except Exception:  # What was held before is lost; this change still counts.
            logger.warning("The chat's earlier approval level choices could not be read", exc_info=True)
            before = _Picked()
        with _lock:
            picked = _chosen[_key(conversation_id)] = change(before, next(_numbers))
        try:
            _save_level_choice(conversation_id, picked.saved())
        except Exception:  # What runs now has it; only work that waits through a restart would miss it.
            logger.warning("The approval level's change could not be kept for a restart", exc_info=True)


def forget(conversation_id: str) -> None:
    """The conversation was deleted."""

    with _lock:
        _chosen.pop(_key(conversation_id), None)
        _began.pop(_key(conversation_id), None)


def starting(level: object, configurable: Mapping[str, Any] | None,
             profile: Mapping[str, Any] | None = None) -> TurnLevel:
    """What a turn starts (or goes on) on, from its *level*, its config and its agent (*profile*). One that doesn't
    say when choices count only gets stricter, from now on."""

    found = configurable or {}
    since = _since(found)
    return TurnLevel(capped_by_agent(level, profile), number() if since is None else since,
                     since is not None and _the_persons_own(found))


def going_on(level: object, accepted: Mapping[str, Any] | None) -> tuple[str, int | None]:
    """The level a turn that waited on a card goes on at, and since when choices count for it. It is still the turn it
    was: the chat's *level* now can only hold it back, and the choices made since it began count as they would have
    while it ran. *accepted*: the config it was started with."""

    found = accepted or {}
    mode = known_approval_mode(found.get("approval_mode"))
    return stricter_approval_mode(level, mode) if mode else normalize_approval_mode(level), _since(found)


def from_a_chat_app(conversation_id: str, read_level: Callable[[], object], *, resuming: bool) -> dict[str, Any]:
    """The level part of the config of a turn a chat app starts, or of one it goes on with after a card."""

    since = number()  # Before the chat's level is read: no later choice is missed.
    level = normalize_approval_mode(read_level())
    key = _key(conversation_id)
    with _lock:
        if resuming and (began := _began.get(key)):
            since, level = began[0], stricter_approval_mode(level, began[1])
        else:
            _began[key] = (since, level)
    return {"approval_mode": level, "approval_turn": {"since": since}}


def _since(configurable: Mapping[str, Any]) -> int | None:
    found = configurable.get("approval_turn")
    since = found.get("since") if isinstance(found, Mapping) else None
    return since if isinstance(since, int) else None


def _the_persons_own(configurable: Mapping[str, Any]) -> bool:
    """Whether the person's own message started this turn (``workflow_turns.turn_kind``). A chat its helpers woke
    and a helper carry the kind of the turn they work for, but nobody wrote to them; one held to a stricter chat's
    level works for that chat; a turn that doesn't say is not the person's."""

    return (configurable.get("turn_kind") == "" and not configurable.get("orchestration_internal_wake")
            and not configurable.get("agent_run_id") and not configurable.get("level_limit"))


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
            picked = _picked(chat)
            if picked.number > turn.since:
                level = (_as_a_new_turn(chat, picked.level, profile) if follows
                         else stricter_approval_mode(level, picked.level))
            for when, held in picked.held:
                if when > turn.since:
                    level = stricter_approval_mode(level, held)
        return level
    except Exception:
        logger.warning("The chat's approval level could not be read; keeping the turn's own", exc_info=True)
        return stricter_approval_mode(turn.level, "approve")


def _key(conversation_id: str) -> tuple[str, str]:
    from row_bot import threads

    return str(threads.DB_PATH), str(conversation_id)


def _picked(conversation_id: str) -> _Picked:
    key = _key(conversation_id)
    with _lock:
        if key in _chosen:
            return _chosen[key]
    from row_bot.threads import _load_level_choice

    found = _Picked.read(_load_level_choice(conversation_id))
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

    own = agents_own(profile)
    return stricter_approval_mode(level, own) if own else normalize_approval_mode(level)


def agents_own(profile: Mapping[str, Any] | None) -> str:
    """The level the agent works on at most, or "" when it follows its chat's ("inherit")."""

    policy = (profile or {}).get("approval_policy_json")
    return (known_approval_mode(policy.get("mode")) if isinstance(policy, Mapping) else None) or ""
