"""A project's documents (5.6 Projects P4): documents from Knowledge that every chat in the project searches.

The links live in threads.db (``chat_projects``' ``chat_project_documents``); the documents stay in Knowledge,
and this module reads their names and state from ``document_ingestion/jobs.db`` (read only). A document removed
from Knowledge leaves every project at once: it is no longer listed, searched or named, whatever its link says.

In a project chat, ``documents`` searches only the project's documents (when it has some), and the project's
block in the prompt names them; documents set to **Always include** go in full within a share of the window
(10% on a small one, 20% on a large one, Projects plan section 5), and the block says which didn't fit.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from typing import Any

from row_bot import chat_projects
from row_bot.data_paths import get_row_bot_data_dir

logger = logging.getLogger(__name__)

# A document still being read, by its job's status; a record means it was read.
_READING = {"staging", "queued", "indexing", "searchable", "extracting"}
_FAILED = {"failed", "cancelled"}
SMALL_WINDOW_SHARE = 0.10
LARGE_WINDOW_SHARE = 0.20
# Characters per token: the low end of Row-Bot's 3–4, so a small local window is never overfilled (plan §5).
CHARS_PER_TOKEN = 3


@dataclass(frozen=True)
class ProjectDocument:
    id: str
    name: str
    state: str  # "ready", "reading", "waiting" (an upload waiting for the person to start reading it) or "failed"
    always_include: bool
    added_at: str


@dataclass(frozen=True)
class AlwaysIncluded:
    """What goes in full into a project chat's prompt: (name, text) pairs, and the names that didn't fit."""

    texts: tuple[tuple[str, str], ...] = ()
    left_out: tuple[str, ...] = ()
    reading: tuple[str, ...] = field(default=())


def _catalog(document_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Each known document's name and state, by id; ids Knowledge doesn't hold (or no longer holds) are absent."""
    path = get_row_bot_data_dir(create=False) / "document_ingestion" / "jobs.db"
    if not document_ids or not path.is_file():
        return {}
    found: dict[str, dict[str, Any]] = {}
    marks = ",".join("?" for _ in document_ids)
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
            for document_id, name in conn.execute(
                    f"SELECT document_id, original_name FROM document_records WHERE document_id IN ({marks})",
                    document_ids):
                found[str(document_id)] = {"name": str(name), "state": "ready"}
            batches = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'document_batches'")}
            # Only a reviewed upload's batch (``client_``) waits for the person, as Knowledge says too.
            batch_status = ("(SELECT b.status FROM document_batches b WHERE b.id = j.batch_id "
                            "AND substr(b.id, 1, 7) = 'client_')" if batches else "''")
            for job_id, name, status, batch in conn.execute(
                    f"SELECT j.id, j.original_name, j.status, {batch_status} FROM document_jobs j "
                    f"WHERE j.id IN ({marks})", document_ids):
                if str(job_id) in found:
                    continue
                if status == "queued" and batch == "paused":
                    # A reviewed upload waits, paused, until the person starts reading it in Knowledge.
                    found[str(job_id)] = {"name": str(name), "state": "waiting"}
                elif status in _READING:
                    found[str(job_id)] = {"name": str(name), "state": "reading"}
                elif status in _FAILED:
                    found[str(job_id)] = {"name": str(name), "state": "failed"}
                # Completed with no record: removed from Knowledge. A duplicate was resolved when it was added.
    except sqlite3.Error:
        logger.warning("Couldn't read the documents' state for a project", exc_info=True)
        return {}
    return found


def resolve(document_ids: list[str]) -> list[str]:
    """The documents to link for *document_ids*: an upload skipped as a duplicate becomes the document Knowledge
    already holds with the same content; ids Knowledge doesn't know are dropped."""
    path = get_row_bot_data_dir(create=False) / "document_ingestion" / "jobs.db"
    if not document_ids or not path.is_file():
        return []
    resolved: list[str] = []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
            for document_id in document_ids:
                if conn.execute("SELECT 1 FROM document_records WHERE document_id = ?", (document_id,)).fetchone():
                    resolved.append(document_id)
                    continue
                job = conn.execute("SELECT status, content_sha256 FROM document_jobs WHERE id = ?",
                                   (document_id,)).fetchone()
                if job is None:
                    continue
                status, digest = job
                if status == "skipped_duplicate" and digest:
                    original = conn.execute("SELECT document_id FROM document_records WHERE content_sha256 = ? "
                                            "ORDER BY document_id LIMIT 1", (digest,)).fetchone()
                    if original:
                        resolved.append(str(original[0]))
                elif status in _READING or status in _FAILED:
                    resolved.append(document_id)
    except sqlite3.Error:
        logger.warning("Couldn't check the documents to add to a project", exc_info=True)
        raise chat_projects.ChatProjectError("dependency_unavailable") from None
    return list(dict.fromkeys(resolved))


def add(project_id: str, document_ids: list[str]) -> int:
    """Link documents from Knowledge to a project; returns how many were new."""
    ids = chat_projects._document_ids(document_ids)  # noqa: SLF001 - the same bounds as the store's
    chat_projects.require_open_project(project_id)
    resolved = resolve(ids)
    if not resolved:
        raise chat_projects.ChatProjectError("not_found")
    return chat_projects.link_documents(project_id, resolved)


def listed(project_id: str) -> list[ProjectDocument]:
    """A project's documents Knowledge still holds, in the order they were added."""
    links = chat_projects.document_links(project_id)
    catalog = _catalog([link["document_id"] for link in links])
    return [ProjectDocument(link["document_id"], catalog[link["document_id"]]["name"],
                            catalog[link["document_id"]]["state"], link["always_include"], link["added_at"])
            for link in links if link["document_id"] in catalog]


def view(project_id: str) -> dict[str, Any]:
    """The client's view of a project's documents, with a revision that changes with any of them."""
    if chat_projects.get_project(project_id) is None:
        raise chat_projects.ChatProjectError("not_found")
    from row_bot import memory_switch

    items = [{"id": item.id, "name": item.name, "state": item.state, "always_include": item.always_include,
              "added_at": item.added_at} for item in listed(project_id)]
    digest = hashlib.sha256(repr(sorted((item["id"], item["state"], item["always_include"]) for item in items))
                            .encode("utf-8")).hexdigest()
    return {"schema_version": 1, "project_id": project_id, "revision": digest, "items": items,
            "limit": chat_projects.DOCUMENTS_MAX, "memory_off": not memory_switch.memory_on()}


@dataclass(frozen=True)
class SearchScope:
    """What a chat's ``documents`` search may read. ``ids`` None: every saved document (outside a project, or a
    project with no documents set). Otherwise only those ids, never more; empty when none can be searched now.
    ``of`` says whose choice it is: the "project"'s, or this "chat"'s own (``conversation_documents``).
    ``unread`` has the (name, state) of each it can't search now, also beside others it can."""

    ids: frozenset[str] | None = None
    of: str = "project"
    unread: tuple[tuple[str, str], ...] = ()


def search_scope(conversation_id: str) -> SearchScope:
    """The scope of *conversation_id*'s ``documents`` search: its project's documents that were read, when the
    project has documents set. It never widens: a project whose documents were all removed from Knowledge, or
    are all still being read, searches nothing (and the tool says why), never every saved document.

    Documents the person pointed the chat itself at come first (5.6 H3)."""
    from row_bot import conversation_documents

    own = conversation_documents.search_scope(conversation_id)
    if own is not None:
        return own
    project_id = chat_projects.project_of(conversation_id) if conversation_id else ""
    if not project_id or not chat_projects.document_links(project_id):
        return SearchScope()
    documents = listed(project_id)
    if not documents:
        return SearchScope(frozenset())
    ready = frozenset(item.id for item in documents if item.state == "ready")
    unread = tuple((item.name, item.state) for item in documents if item.state != "ready")
    return SearchScope(ready, unread=unread)


def window_share(context_window: int | None) -> int:
    """How many characters the always-included documents may take together on this window."""
    from row_bot.chat_project_prompt import SMALL_WINDOW_TOKENS

    tokens = int(context_window or 0) or 32_768
    share = SMALL_WINDOW_SHARE if tokens <= SMALL_WINDOW_TOKENS else LARGE_WINDOW_SHARE
    return int(tokens * share * CHARS_PER_TOKEN)


def always_included(documents: list[ProjectDocument], *, context_window: int | None) -> AlwaysIncluded:
    """The project's Always include documents that fit this window together, in the order they were added; the
    ones too long for the room left, and the ones still being read, are named instead."""
    from row_bot.document_index import document_text

    room = window_share(context_window)
    texts: list[tuple[str, str]] = []
    left_out: list[str] = []
    reading: list[str] = []
    for document in documents:
        if not document.always_include:
            continue
        if document.state in {"reading", "waiting"}:
            reading.append(document.name)
            continue
        if document.state != "ready":
            continue  # couldn't be read: the list names it, and there is no text to send
        try:
            text = document_text(document.id, limit=room)
        except Exception:
            logger.warning("Couldn't read an always-included document", exc_info=True)
            text = None
        if text is None:
            reading.append(document.name)
        elif len(text) > room:
            left_out.append(document.name)
        else:
            texts.append((document.name, text))
            room -= len(text)
    return AlwaysIncluded(tuple(texts), tuple(left_out), tuple(reading))
