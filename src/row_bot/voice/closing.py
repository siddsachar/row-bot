"""Close what a voice session opened, even when the session itself is cut off."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
import logging

logger = logging.getLogger(__name__)

CLOSE_SECONDS = 5.0
_CLOSING: set[asyncio.Task] = set()  # The loop alone keeps no task alive.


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
