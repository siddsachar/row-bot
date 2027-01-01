"""Close what a voice session opened, even when the session itself is cut off, and end a connection its page lost."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
import logging

logger = logging.getLogger(__name__)

CLOSE_SECONDS = 5.0
# A session's end closes up to three things one after another, once its workers have stopped.
END_SECONDS = 4 * CLOSE_SECONDS
_CLOSING: set[asyncio.Task] = set()  # The loop alone keeps no task alive.


@dataclass(frozen=True)
class OpenSocket:
    """A voice socket that holds its session."""

    end: Callable[[], None]
    ended: asyncio.Event = field(default_factory=asyncio.Event)  # It has let go of the session.


async def end_lost(earlier: OpenSocket | None) -> None:
    """End the socket a page held its voice session with before the one it opens now, as if it had dropped.

    A page that loses its connection (a phone going from Wi-Fi to mobile data) comes back before the server has
    noticed, or starts a new session. Only the page that holds the session gets a ticket for it, and a new session
    only follows one that is over, so this is never another window's.
    """
    if earlier is not None and not earlier.ended.is_set():
        earlier.end()
        await asyncio.wait_for(earlier.ended.wait(), END_SECONDS)


def close_apart(*closes: Callable[[], Awaitable[None]], after: Iterable[asyncio.Task] = ()) -> asyncio.Task:
    """Run each close, once the cancelled tasks in *after* are done, in a task of its own.

    A cut-off session refuses every wait in its own clean-up: a provider's connection closed there stayed open,
    and Live voice is paid for by the minute.
    """
    ending = list(after)

    async def run() -> None:
        if ending:
            ended, _ = await asyncio.wait(ending, timeout=CLOSE_SECONDS)
            for task in ended:
                # Nothing else reads a worker's own error once its session is cut off.
                if not task.cancelled() and (error := task.exception()):
                    logger.debug("A voice worker failed as its session ended", exc_info=error)
        for close in closes:
            try:
                await asyncio.wait_for(close(), CLOSE_SECONDS)
            except Exception:
                logger.debug("A voice connection's close failed", exc_info=True)

    task = asyncio.create_task(run(), name="row-bot-voice-close")
    _CLOSING.add(task)
    task.add_done_callback(_CLOSING.discard)
    return task
