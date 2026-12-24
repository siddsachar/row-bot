"""Set up the chat and memory databases before a Row-Bot process reads them.

Importing ``row_bot.threads`` or ``row_bot.knowledge_graph`` creates and opens nothing; each sets itself up
on first use. Some readers open ``threads.DB_PATH`` directly, though, so a process that serves the person
(the app's start-up, a headless ``row-bot run``) sets both up first, here.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def open_data_stores() -> None:
    """Set up the chat and memory databases of the active data folder; a failure is logged, not raised."""
    from row_bot import knowledge_graph, threads

    threads._ensure_thread_db(raise_on_error=False)  # noqa: SLF001
    try:
        knowledge_graph._ensure_db()  # noqa: SLF001
    except Exception:
        logger.exception("Memory database set-up failed")
