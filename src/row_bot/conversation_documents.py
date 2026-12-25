"""The documents a chat is pointed at (5.6 H3): picked in the composer, saved on the chat, shown as chips.

While a chat points at documents, ``documents`` searches only those, and one line of the turn context names them.
The picks are kept in ``chat_documents`` in threads.db; the documents stay in Knowledge, and this module reads
their names and state as a project does (``project_documents``). A document removed from Knowledge drops its chip:
a chat whose picks are all gone searches as it did before.

The person's own pick wins over the chat's project: it can be a document outside the project, or all of them.

Rollback rule, as for projects: nothing here is written to ``resource_bindings_json``. A 5.5.x build refuses kinds
it doesn't know there, and ignores a table it doesn't know.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from datetime import datetime, timezone
from typing import Any

from row_bot.application.live_updates import publishes as _publishes_live

_LOG = logging.getLogger(__name__)

# Every saved document, instead of a list of them.
ALL = "*"
# In a chat started for another one, whose documents couldn't be read: its search is refused, never wider.
UNKNOWN = "?"
LIMIT = 20
# How many the turn context names; the rest are counted.
NAMED = 8


class ConversationDocumentError(ValueError):
    """A stable, client-safe refusal; ``code`` is the client's error code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _connect() -> sqlite3.Connection:
    from row_bot import threads

    threads._ensure_thread_db()  # noqa: SLF001
    return sqlite3.connect(threads.DB_PATH, timeout=30)


def picks(conversation_id: str) -> list[str]:
    """What the person picked, in order: document ids, or ``[ALL]``. It may name documents since removed."""
    if not conversation_id:
        return []
    with closing(_connect()) as conn:
        return [str(row[0]) for row in conn.execute(
            "SELECT document_id FROM chat_documents WHERE thread_id = ? ORDER BY position", (conversation_id,))]


@_publishes_live("chat_documents")
def _save(conversation_id: str, document_ids: list[str]) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM thread_meta WHERE thread_id = ?", (conversation_id,)).fetchone() is None:
            raise ConversationDocumentError("not_found")
        conn.execute("DELETE FROM chat_documents WHERE thread_id = ?", (conversation_id,))
        conn.executemany("INSERT INTO chat_documents (thread_id, document_id, position, added_at) VALUES (?, ?, ?, ?)",
                         [(conversation_id, document_id, position, now)
                          for position, document_id in enumerate(document_ids)])


def point_at(conversation_id: str, document_ids: Iterable[str], *, all_documents: bool = False) -> None:
    """Point the chat at exactly these documents, at every saved one, or (neither) at none in particular."""
    from row_bot import project_documents

    wanted = list(dict.fromkeys(str(value or "") for value in document_ids if value))
    if len(wanted) > LIMIT or (all_documents and wanted) or {ALL, UNKNOWN} & set(wanted):
        raise ConversationDocumentError("invalid_command")
    if all_documents:
        _save(conversation_id, [ALL])
        return
    found = project_documents.resolve(wanted)
    if wanted and not found:
        raise ConversationDocumentError("not_found")
    _save(conversation_id, found)


def listed(conversation_id: str) -> tuple[bool, list[dict[str, str]]]:
    """Whether the chat is pointed at every document, and the ones it is pointed at that Knowledge still holds."""
    from row_bot import project_documents

    chosen = picks(conversation_id)
    if chosen == [ALL]:
        return True, []
    catalog = project_documents._catalog(chosen)  # noqa: SLF001 - one reading of a document's name and state
    return False, [{"id": item, **catalog[item]} for item in chosen if item in catalog]


def view(conversation_id: str) -> dict[str, Any]:
    everything, items = listed(conversation_id)
    return {"schema_version": 1, "conversation_id": conversation_id, "all": everything, "items": items,
            "limit": LIMIT}


def search_scope(conversation_id: str):
    """The chat's own scope for ``documents`` (``project_documents.SearchScope``), or None when it has no pick."""
    from row_bot.project_documents import SearchScope

    if picks(conversation_id) == [UNKNOWN]:
        return SearchScope(frozenset(), of="chat")
    everything, items = listed(conversation_id)
    if everything:
        return SearchScope()
    if not items:
        return None
    ready = frozenset(item["id"] for item in items if item["state"] == "ready")
    unread = tuple((item["name"], item["state"]) for item in items if item["state"] != "ready")
    return SearchScope(ready, of="chat", unread=unread)


def turn_line(conversation_id: str, *, searchable: bool) -> str:
    """The turn context's line about them, or "" ("" also when they can't be read: the search still says)."""
    from row_bot.chat_project_prompt import _document_name

    everything, items = listed(conversation_id)
    if everything:
        return "This chat is about all the person's saved documents" + (
            ": search them with documents before answering from memory." if searchable else ".")
    if not items:
        return ""
    names = ", ".join(f'"{_document_name(item["name"])}"' + ("" if item["state"] == "ready" else " (not read yet)")
                      for item in items[:NAMED])
    more = f", and {len(items) - NAMED} more" if len(items) > NAMED else ""
    return f"This chat is about: {names}{more} (in Knowledge)." + (
        " documents searches only that here." if searchable and len(items) == 1
        else " documents searches only these here." if searchable else "")


def copy_picks(source: str, target: str) -> None:
    """Point *target* at what *source* is pointed at, or at nothing in particular when *source* is."""
    chosen = picks(source)
    if chosen != picks(target):
        _save(target, chosen)


def inherit(source: str, target: str) -> None:
    """``copy_picks`` for work a chat starts in a thread of its own (a helper, a chat it starts, a watch's check).
    When the picks can't be copied, that thread's search is refused instead of reading more than the chat's; when
    even that can't be saved, this raises and the work must not start."""
    try:
        copy_picks(source, target)
    except Exception:
        _LOG.warning("%s starts without the documents of %s: its document search is refused", target, source,
                     exc_info=True)
        _save(target, [UNKNOWN])
