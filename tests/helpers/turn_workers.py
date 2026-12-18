"""The threads a test's turns and sign-ins start, which must end while the test's databases are still bound."""

from __future__ import annotations

import sys
import threading
import time

# How their names start. A turn's worker (the execution registry's thread for a conversation's turn), and what its
# end starts: a goal's check, and for linked conversations the end of a message's turn and the next delivery. A check
# or a delivery can start another turn. A sub-agent's run, and its going on after an approval. And an app's sign-in,
# which records its end after the test stops it.
TURN_WORKERS = ("row-bot-conversation", "row-bot-goal-check", "linked-ended", "linked-delivery", "agent-run-",
                "agent-resume-", "mcp-sign-in")
_real_monotonic, _real_sleep = time.monotonic, time.sleep  # tests patch time's own


def running_turn_workers() -> set[threading.Thread]:
    return {thread for thread in threading.enumerate() if thread.name.startswith(TURN_WORKERS)}


def join_turn_workers(before: set[threading.Thread], timeout: float) -> list[threading.Thread]:
    """Join the turn threads started since ``before``; returns any still running at the timeout.

    A turn's worker keeps going after its handle reports done (queue dispatch, follow-ups that
    read the goals), so waiting on the handle alone isn't enough.
    """
    deadline = _real_monotonic() + timeout
    while left := [thread for thread in running_turn_workers() if thread not in before]:
        if (remaining := deadline - _real_monotonic()) <= 0:
            break
        try:
            left[0].join(remaining)  # It may have started another before it ended: look again.
        except RuntimeError:  # Listed, but still being started.
            _real_sleep(0.001)
    return left


def settle_activity_log(timeout: float = 5) -> bool:
    """Write what the test's turns noted in the activity log while its databases are still bound.

    The writer reads the conversation's workflow and incognito state as it writes each row.
    """
    module = sys.modules.get("row_bot.activity_log")
    if module is None or not (module._queue or module._writer):  # Nothing noted, or all of it written.
        return True
    return module.flush(timeout)
