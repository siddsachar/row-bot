"""The threads a test's turns start, which must end while the test's databases are still bound."""

from __future__ import annotations

import threading
import time

# In the order they start each other: a turn's worker (the execution registry's thread for a
# conversation's turn), then the linked-conversations delivery its end starts.
TURN_WORKERS = ("row-bot-conversation", "linked-delivery")
_real_monotonic = time.monotonic  # tests patch time.monotonic itself


def running_turn_workers() -> set[threading.Thread]:
    return {thread for thread in threading.enumerate() if thread.name in TURN_WORKERS}


def join_turn_workers(before: set[threading.Thread], timeout: float) -> list[threading.Thread]:
    """Join the turn threads started since ``before``; returns any still running at the timeout.

    A turn's worker keeps going after its handle reports done (queue dispatch, follow-ups that
    read the goals), so waiting on the handle alone isn't enough.
    """
    deadline = _real_monotonic() + timeout
    for name in TURN_WORKERS:
        for thread in threading.enumerate():
            if thread.name == name and thread not in before:
                thread.join(max(0.0, deadline - _real_monotonic()))
    return [thread for thread in running_turn_workers() if thread not in before]
