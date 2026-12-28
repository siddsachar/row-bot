"""What a turn may leave for a later step that runs at a looser level than the turn itself.

A turn that works on a stricter conversation's message is held to that conversation's level (``level_limit``), and so
is what it starts. Words it leaves for work that already runs at a looser level (the chat's goal, one of its agents)
would be acted on there: such a write is refused, and the turn says it in its reply instead. Levels that are equal
hold nothing back.
"""

from __future__ import annotations

import sys


def stricter(limit: str, level: str) -> bool:
    """Whether *limit* is set and lets less run than *level*."""
    from row_bot.approval_policy import approval_rank

    return bool(limit) and approval_rank(limit) < approval_rank(level)


def holds(limit: str, conversation_id: str) -> bool:
    """Whether *limit* is stricter than the conversation's own level now."""
    from row_bot.goal_checks import conversation_level

    return stricter(limit, conversation_level(conversation_id))


def too_strict_for(level: str, owner_id: str) -> bool:
    """Whether the running tool call may not leave words for work at *level* that belongs to the conversation
    *owner_id*. In the turn's own conversation only another conversation's message holds it back; for another
    conversation's work, the call's own level does too."""
    agent = sys.modules.get("row_bot.agent")  # A tool call runs in it; the person's own press has no level.
    if agent is None:
        return False
    if stricter(agent.current_level_limit(), level):
        return True
    return not _own(owner_id) and stricter(agent.current_action_level(), level)


def _own(conversation_id: str) -> bool:
    """Whether the running turn is the conversation's, or one of its agents' (or theirs)."""
    from row_bot import agent, agent_runs

    here, seen = str(agent.get_current_thread_id() or ""), set()
    while here and here not in seen:
        if here == conversation_id:
            return True
        seen.add(here)
        run = agent_runs.get_agent_run_for_thread(here) or {}
        here = str(run.get("parent_thread_id") or "")
    return False
