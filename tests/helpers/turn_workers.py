"""The threads a test's turns, sign-ins and deletes start, which must end while its databases are still bound."""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable

import pytest

# How their names start. A turn's worker (the execution registry's thread for a conversation's turn), and what its
# end starts: a goal's check, and for linked conversations the end of a message's turn and the next delivery. A check
# or a delivery can start another turn, and so can the follow-up a turn's end leaves on a timer. A sub-agent's run, and
# its going on after an approval. And an app's sign-in, which records its end after the test stops it.
TURN_WORKERS = ("row-bot-conversation", "row-bot-goal-check", "linked-ended", "linked-delivery", "agent-run-",
                "agent-resume-", "mcp-sign-in", "row-bot-follow-up")
_real_monotonic, _real_sleep = time.monotonic, time.sleep  # tests patch time's own
CEILING = 120.0  # Seconds after which something hangs. No machine is this slow, so it never decides a sound test.


def running_turn_workers() -> set[threading.Thread]:
    return {thread for thread in threading.enumerate() if thread.name.startswith(TURN_WORKERS)}


def join_turn_workers(before: set[threading.Thread], timeout: float) -> list[threading.Thread]:
    """Join the turn threads started since ``before``; returns any still running at the timeout.

    A turn's worker keeps going after its handle reports done (queue dispatch, follow-ups that
    read the goals), so waiting on the handle alone isn't enough. A follow-up whose time hasn't come is
    dropped: a goal's next try may be hours away.
    """
    def running() -> list[threading.Thread]:
        left = [thread for thread in running_turn_workers() if thread not in before]
        for thread in left:
            if isinstance(thread, threading.Timer):
                thread.cancel()  # Changes nothing for one that already runs.
        return left

    return _join_all(running, timeout)


def _join_all(running: Callable[[], list[threading.Thread]], timeout: float) -> list[threading.Thread]:
    """Join what ``running`` lists until it lists nothing; returns what it still lists at the timeout."""
    deadline = _real_monotonic() + timeout
    while left := running():
        if (remaining := deadline - _real_monotonic()) <= 0:
            break
        try:
            left[0].join(remaining)  # It may have started another before it ended: look again.
        except RuntimeError:  # Listed, but still being started.
            _real_sleep(0.001)
    return left


def join_or_fail(thread: threading.Thread) -> None:
    """Wait for ``thread`` to end, however long this machine takes; one that hangs fails the test by its name."""
    deadline = _real_monotonic() + CEILING
    while (remaining := deadline - _real_monotonic()) > 0:
        try:
            thread.join(remaining)
            break
        except RuntimeError:  # Listed, but still being started.
            _real_sleep(0.001)
    if thread.is_alive():
        pytest.fail(f"The thread {thread.name!r} still runs after {CEILING:.0f} s", pytrace=False)


# The Undo of a deleted chat, project or file ends half a minute later on a timer, whatever folder is bound by then.
UNDO_TIMERS = ("row-bot-held-deletes", "row-bot-held-files")


def end_background_work(timeout: float) -> list[threading.Thread]:
    """End what the test's deletes and reads started for later; returns any chat's refresh still running at the timeout.

    It asks for the data folder when it runs, so it made the next test's, or removed that test's deleted chats.
    """
    # Not by the app's settle_background: it reads time.monotonic, and the test's may stand still or have run out.
    refreshes = getattr(sys.modules.get("row_bot.application.client_platform"), "_BACKGROUND", ())
    left = _join_all(lambda: [thread for thread in threading.enumerate() if thread in refreshes], timeout)
    for thread in threading.enumerate():
        if isinstance(thread, threading.Timer) and thread.name in UNDO_TIMERS:
            thread.cancel()
            join_or_fail(thread)
        elif thread.name == "builtin-ways-refresh":
            join_or_fail(thread)
    return left


def wait_until(condition: Callable[[], object]) -> bool:
    """Whether ``condition`` came true, however long this machine takes: only at the ceiling is it no."""
    deadline = _real_monotonic() + CEILING
    while not condition():
        if _real_monotonic() >= deadline:
            return False
        _real_sleep(0.02)
    return True


def parent_at_rest(orchestrator, orchestration_id: str) -> dict:
    """The orchestration once its parent's passes in the background are over. Whatever wakes the parent starts its thread
    before it returns, and a pass that leads to another starts that one before it ends."""
    name = f"orchestration-parent-{orchestration_id}"
    while passes := [thread for thread in threading.enumerate() if thread.name == name]:
        join_or_fail(passes[0])
    return orchestrator.get_orchestration(orchestration_id)


def settle_activity_log(timeout: float = 5) -> bool:
    """Write what the test's turns noted in the activity log while its databases are still bound.

    The writer reads the conversation's workflow and incognito state as it writes each row.
    """
    module = sys.modules.get("row_bot.activity_log")
    if module is None or not (module._queue or module._writer):  # Nothing noted, or all of it written.
        return True
    return module.flush(timeout)
