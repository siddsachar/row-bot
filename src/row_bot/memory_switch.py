"""Whether memory is on, and what was said while it was off.

Settings › Memory & documents › Remember and recall is saved as the memory tool's switch
(``tools_config.json``). Switching a tool off only takes its tools away, so every path that recalls or saves
memories by itself asks ``memory_on()`` here: automatic recall, reading chats, Dream Cycle, documents,
Proactive's dates, Learning's lessons, the wiki tool, live pages and connected editors. What the person does
by hand (import, editing, export, forgetting) doesn't ask.

Off means off for good for what is said meanwhile: the same save that turns the switch keeps when memory was
off (``global.memory_off_periods``), and chats from those times are never read for memories later.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import functools
import hashlib
import json
import logging
import sys
from typing import Any

from row_bot import tool_configuration

logger = logging.getLogger(__name__)

TOOL = "memory"
PERIODS = "memory_off_periods"
_MOST_PERIODS = 64  # Older ones join into one, which also covers the time between them.

# What a recalling or saving tool answers while memory is off: facts only, for the model and the person.
MEMORY_OFF = ("Memory is off in Settings › Memory & documents, so Row-Bot isn't recalling or saving anything. "
              "What it remembered before is kept.")


# What they answer in a turn that began while memory was off, once it is on again.
MEMORY_OFF_THIS_TURN = ("Memory was off when this turn began, so nothing is recalled or saved in it. It works from the "
                        "person's next message.")
_WHERE = "[Settings › Memory & documents](/settings/knowledge)"
# Turns the person's own message starts, or their answer on a card resumes.
_PERSON_SURFACES = frozenset({"normal_chat", "remote_client", "channel", "approval"})


def _is_on(document: dict) -> bool:
    return bool(tool_configuration.tools_map(document).get(TOOL, True))  # Nothing saved yet: on, its default.


def memory_on() -> bool:
    """Whether Row-Bot may recall and save memories by itself, as saved now. Settings that can't be read are off."""
    try:
        return _is_on(tool_configuration.read_saved().document)
    except tool_configuration.ToolConfigurationError:
        logger.debug("Memory is treated as off: the tool settings can't be read")
        return False


def comes_on_with(saved: bytes | None) -> bool:
    """Whether memory, off now, is on once *saved* replaces the tool settings (None: a backup without them)."""
    if memory_on():
        return False
    try:
        return _is_on(tool_configuration.parse(saved) if saved is not None else {})
    except (ValueError, RecursionError):
        return False  # Settings that can't be read are off there too.


def off_this_turn() -> str:
    """Why the running turn may not recall or save, or "": memory is off, or was when the turn began. Turning it on
    never reaches back into the turn that did it, whose words were said while it was off."""
    if not memory_on():
        return MEMORY_OFF
    agent = sys.modules.get("row_bot.agent")
    messages = agent.current_turn_messages() if agent is not None else ()
    if not messages:
        return ""
    from row_bot.turn_context import turn_began

    began = next((at for at in map(turn_began, reversed(messages)) if at is not None), None)
    return MEMORY_OFF_THIS_TURN if began is not None and off_periods().covers(began) else ""


def not_from_here() -> str:
    """Why Row-Bot may not even ask to turn memory on here, or "" in the person's own chat, where the card asks them.

    Never in an incognito chat, one other people share, a workflow's run, a helper, background work or ``row-bot
    run``, whatever the approval level. What can't be read counts as one of them.
    """
    refused = f"Not changed: memory stays off. The person can turn it on in {_WHERE}; "
    try:
        from row_bot import approval_rules, tasks, threads
        from row_bot.agent import get_current_runtime_surface
        from row_bot.tools.approval_gate import asks_nobody

        here = approval_rules.conversations_here()
        if any(threads.incognito_state(chat).incognito for chat in here):
            return refused + "it can't be turned on from an incognito chat."
        if approval_rules.shared_here():
            return refused + "it can't be turned on from a chat other people share."
        if asks_nobody() or len(here) != 1 or get_current_runtime_surface() not in _PERSON_SURFACES or any(
                tasks.active_run_for_conversation(chat) for chat in here):
            return refused + "only a chat with them can ask, not a workflow, a helper or background work."
    except Exception:
        logger.warning("Memory stays off: whose chat this is can't be read", exc_info=True)
        return refused + "whose chat this is couldn't be read."
    return ""


def _now() -> datetime:
    # Whole seconds, as a turn keeps when it began: one begun just after memory went off is never "before" it.
    return datetime.now(timezone.utc).replace(microsecond=0)


def _until_now() -> datetime:
    """The end of a time memory was off, to the next whole second: a turn begun earlier in this very second, while
    memory was still off, keeps the second alone, and so counts as said then."""
    return _now() + timedelta(seconds=1)


def _moment(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value or ""))
    except ValueError:
        return None
    return moment.astimezone(timezone.utc)  # A time saved without its zone is this computer's.


Period = tuple[datetime | None, datetime | None]  # None: before anything known, or still off.


def _saved(document: dict) -> list[Period]:
    """The periods as saved. One that can't be read makes everything until now unread, never the reverse."""
    settings = document.get("global")
    rows = settings.get(PERIODS) if isinstance(settings, dict) else None
    if rows is None:
        return []
    periods: list[Period] = []
    for row in rows if isinstance(rows, list) else [None]:
        if not isinstance(row, list) or len(row) != 2 or any(end is not None and _moment(end) is None for end in row):
            return [(None, None)]
        periods.append((_moment(row[0]), _moment(row[1])))
    return periods


def note_switch(document: dict, on: bool) -> None:
    """Keep in *document* (the tool settings about to be saved) that memory goes on or off now.

    Called before the switch itself is changed in it. Memory found off with no start kept (switched off before
    Row-Bot noted it, or in the file by hand) counts as off since the last time it is known to have been on.
    """
    periods, was = _saved(document), _is_on(document)
    still_off = bool(periods) and periods[-1][1] is None
    if on and still_off:
        periods[-1] = (periods[-1][0], _until_now())
    elif on and not was:
        periods.append((periods[-1][1] if periods else None, _until_now()))
    elif not on and not still_off:
        periods.append((_now() if was else periods[-1][1] if periods else None, None))
    else:
        return
    if len(periods) > _MOST_PERIODS:
        joined = len(periods) - _MOST_PERIODS
        periods[:joined + 1] = [(periods[0][0], periods[joined][1])]
    settings = document.setdefault("global", {})
    settings[PERIODS] = [[moment and moment.isoformat() for moment in period] for period in periods]


def revision_but_switch(document: dict) -> str:
    """What the tool settings in *document* say besides whether memory is on and when it was off, as a hash."""
    rest = json.loads(json.dumps(document))
    rest.pop("_client_publication", None)  # Which save it was, not what it says.
    for section, key in (("tools", "memory"), ("global", PERIODS)):
        if isinstance(rest.get(section), dict):
            rest[section].pop(key, None)
    rest = {name: value for name, value in rest.items() if value != {}}  # The first save adds empty sections.
    return hashlib.sha256(json.dumps(rest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def off_before_reset() -> dict:
    """The tool settings to start again from when a file that couldn't be read is set aside: whether memory was
    off, and since when, is lost with it, so nothing said until now is read for memories."""
    return {"tools": {}, "tool_configs": {}, "global": {PERIODS: [[None, _until_now().isoformat()]]}}


def settle() -> None:
    """Memory is on while a period is still open (an older Row-Bot turned it on): it ended by now."""
    with tool_configuration.LOCK:
        saved = tool_configuration.read_saved()
        periods = _saved(saved.document)
        if not periods or periods[-1][1] is not None or not _is_on(saved.document):
            return
        document = tool_configuration.editable_document(saved)
        note_switch(document, True)
        tool_configuration.legacy_publish(tool_configuration.configuration_path(), document,
                                          expected_digest=saved.digest)


@dataclass(frozen=True)
class OffPeriods:
    """When memory was off."""

    periods: tuple[Period, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.periods)

    def covers(self, moment: datetime) -> bool:
        """Whether memory was off at *moment*."""
        at = moment.astimezone(timezone.utc)
        return any((start is None or at >= start) and (end is None or at < end) for start, end in self.periods)

    def may_cover(self, after: datetime | None, before: datetime | None) -> bool:
        """Whether something said at an unknown time, after *after* and before *before*, may be from an off period
        (None: that side isn't known)."""
        after, before = (side and side.astimezone(timezone.utc) for side in (after, before))
        return any(not ((before is not None and start is not None and before <= start)
                        or (after is not None and end is not None and after >= end)) for start, end in self.periods)


def off_periods() -> OffPeriods:
    """When memory was off, up to now. Settings that can't be read: always, so nothing is read."""
    try:
        document = tool_configuration.read_saved().document
    except tool_configuration.ToolConfigurationError:
        return OffPeriods(((None, None),))
    periods = _saved(document)
    if not _is_on(document) and (not periods or periods[-1][1] is not None):
        periods.append((periods[-1][1] if periods else None, None))
    return OffPeriods(tuple(periods))


def asked_each_time(tools: Iterable[Any], *, except_for: frozenset[str] = frozenset()) -> list[Any]:
    """The agent's memory *tools*, each asking first: a turn or a workflow that began while memory was on still
    holds them after it goes off (and on again). Those named in *except_for* are left as they are."""
    tools = list(tools)
    for tool in tools:
        if tool.name not in except_for:
            tool.func = _asking(tool.func)
    return tools


def _asking(func: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(func)
    def asked(*args: Any, **kwargs: Any) -> Any:
        return off_this_turn() or func(*args, **kwargs)
    return asked
