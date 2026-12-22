"""The one prefix every refused action's result starts with.

The model reads it as "this didn't run, and trying again won't change that"; the activity log counts a result that
starts with it as blocked, and the turn's stop rule stops nudging after it. A refusal is written as
``f"{BLOCKED_PREFIX}…"`` and recognised with ``is_blocked``.
"""

from __future__ import annotations

BLOCKED_PREFIX = "BLOCKED: "


def is_blocked(result: object) -> bool:
    """Whether a tool result is a refusal: a string that starts with ``BLOCKED_PREFIX``."""

    return isinstance(result, str) and result.lstrip().startswith(BLOCKED_PREFIX)
