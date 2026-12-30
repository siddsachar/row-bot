"""What a phone's Home says of Knowledge: how much it holds, and whether its search needs the person."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


def read_at_a_glance() -> dict[str, Any]:
    """Both counts and the search's state. A part that can't be read is None: Home leaves it out."""
    from row_bot.application.search_health import read_search_health
    from row_bot.knowledge_views import list_saved_documents, list_saved_entities

    def part(read: Callable[[], Any]) -> Any:
        try:
            return read()
        except Exception:
            logger.debug("A part of Knowledge at a glance is unavailable", exc_info=True)
            return None

    def total(page: Any) -> int | None:
        return 0 if page.availability == "missing" else page.total

    def documents() -> int | None:
        # As Knowledge › Documents counts them: what is only history in its list isn't one (U129).
        listed, *history = [total(list_saved_documents(limit=1, status=status))
                            for status in (None, "removed", "skipped_duplicate")]
        return None if listed is None or None in history else listed - sum(history)

    return {"schema_version": 1,
            "memories": part(lambda: total(list_saved_entities(limit=1))),
            "documents": part(documents),
            "search": part(read_search_health)}
