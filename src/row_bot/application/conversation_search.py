"""Bounded discovery over authoritative metadata and public checkpoints.

No second transcript database or provider calls. Continuations pin query, library
metadata and each checkpoint; a changed cut requires a fresh search.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from itertools import islice, takewhile
from typing import Any

from row_bot.application.client_platform import ClientPlatformError


def _cursor(value: list) -> str:
    return base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode()).decode()


def _decode(value: str) -> list:
    try:
        result = json.loads(base64.urlsafe_b64decode(value))
        if not isinstance(result, list):
            raise ValueError()
        return result
    except (ValueError, TypeError, UnicodeError) as exc:
        raise ClientPlatformError("cursor_expired") from exc


def _library_revision(conn: sqlite3.Connection) -> str:
    digest = hashlib.sha256()
    for row in conn.execute("SELECT thread_id,name,client_revision,updated_at,pinned_at,deleted_at FROM thread_meta ORDER BY thread_id"):
        digest.update(json.dumps(tuple(row), separators=(",", ":")).encode())
    return digest.hexdigest()


def _require_readable(service: Any, conversation_id: str) -> None:
    from row_bot.runtime import admissions
    service._metadata(conversation_id)
    if admissions.deletion_state(conversation_id) != "active":
        raise ClientPlatformError("conversation_deleting")


def _readable(service: Any, conversation_id: str) -> bool:
    try:
        _require_readable(service, conversation_id)
        return True
    except ClientPlatformError as exc:
        if exc.code not in {"not_found", "conversation_deleting"}:
            raise
        return False


def search(service: Any, query: str, *, conversation_id: str | None = None,
           cursor: str | None = None, limit: int = 25, project: str = "") -> dict:
    """Search all public history, returning bounded results and scan continuation.

    ``project`` keeps one project's chats (``none``: chats in no project), as the
    Library's list does (5.6 P6).

    Titles are library metadata, already read whole for the revision, so every
    title is matched at once; messages are read newest first, bounded per page.
    A page lists its hits in the Library's order (pinned, then newest), each
    conversation's title before its messages."""
    from row_bot import threads
    from row_bot.runtime.checkpoint_reader import open_checkpoint
    query = query.strip()
    if not query or len(query) > 200:
        raise ClientPlatformError("invalid_command")
    limit = min(50, max(1, limit))
    threads._ensure_thread_db()
    if conversation_id:
        _require_readable(service, conversation_id)
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        revision = _library_revision(conn)
        scope = ""
        if project:
            from row_bot.chat_projects import projects_revision

            # A project deleted or restored changes which chats are in it, though no chat's own row changed.
            scope = project + ":" + projects_revision(conn)
        signature = hashlib.sha256(json.dumps([query.casefold(), conversation_id, revision, scope]).encode()).hexdigest()
        phase, after, offset, checkpoint = "title", "", 0, ""
        if cursor:
            values = _decode(cursor)
            if len(values) != 6 or values[0] != signature:
                raise ClientPlatformError("cursor_expired")
            _, phase, after, offset, checkpoint, _version = values
            if (phase not in {"title", "message"} or not isinstance(after, str) or not isinstance(offset, int)
                    or offset < 0 or not isinstance(checkpoint, str) or _version != 2):
                raise ClientPlatformError("cursor_expired")
        # The pinned revision fixes this order for every page of one search.
        in_project = ("" if not project else
                      "AND chat_project_id NOT IN (SELECT id FROM chat_projects WHERE deleted_at='') "
                      if project == "none" else
                      "AND chat_project_id=? AND chat_project_id IN (SELECT id FROM chat_projects WHERE deleted_at='') ")
        rows = conn.execute(
            "SELECT thread_id,name FROM thread_meta "
            + ("WHERE thread_id=? " if conversation_id else "WHERE COALESCE(thread_type,'')<>'proactive' ")
            + in_project
            + "ORDER BY CASE WHEN COALESCE(pinned_at,'')<>'' THEN 1 ELSE 0 END DESC,"
            "COALESCE(updated_at,'') DESC,thread_id DESC",
            ((conversation_id,) if conversation_id else ()) + ((project,) if project and project != "none" else ()),
        ).fetchall()
    order = [identity for identity, _title in rows]
    if after and after not in order:
        raise ClientPlatformError("cursor_expired")
    position = order.index(after) if after else 0
    items: list[dict] = []
    scanned = 0
    continuation = None
    needle = query.casefold()
    if phase == "title":
        for identity, title in rows[position:]:
            if needle not in str(title).casefold() or not _readable(service, identity):
                continue
            if len(items) >= limit:
                continuation = _cursor([signature, "title", identity, 0, "", 2])
                break
            items.append({"conversation_id": identity, "title": title,
                          "message_id": None, "row_id": None, "excerpt": title[:400],
                          "checkpoint_revision": ""})
        after, position = "", 0  # Every title is matched: messages next, from the first conversation.
    # At most 32 conversations' messages a page; none once the page is full of titles.
    window = [] if continuation else rows[position:position + 33]
    for row_number, (identity, title) in enumerate(window):
        if row_number >= 32:
            continuation = _cursor([signature, "message", identity, 0, "", 2])
            break
        if not _readable(service, identity):
            continue
        start = offset if identity == after else 0
        threads.migrate_checkpoint_message_ids(identity)
        with open_checkpoint(identity) as reader:
            if reader:
                if identity == after and checkpoint and checkpoint != reader.revision:
                    raise ClientPlatformError("cursor_expired")
                for index, record in reader.records(start=start):
                    # Work is bounded even for a zero-hit page. Complete traversal
                    # remains available to callers through its continuation.
                    if scanned >= 500 or len(items) >= limit:
                        continuation = _cursor([signature, "message", identity, index, reader.revision, 2])
                        break
                    scanned += 1
                    if record["role"] == "tool":
                        # A tool's raw result (often JSON) is folded inside its step, never a
                        # message the person wrote or read, so it is not a search hit.
                        continue
                    hit = _find_public_text(reader, record, needle)
                    if hit is not None:
                        public = reader.public_row(record, maximum=1024)
                        items.append({"conversation_id": identity, "title": title,
                                      "message_id": record["message_id"], "row_id": public["id"],
                                      "excerpt": hit, "checkpoint_revision": reader.revision})
        if continuation:
            break
    # Deletion/revocation during the scan must not return a stale result.
    if conversation_id:
        _require_readable(service, conversation_id)
    items = [item for item in items if _readable(service, item["conversation_id"])]
    rank = {identity: index for index, identity in enumerate(order)}
    items.sort(key=lambda item: (rank[item["conversation_id"]], item["message_id"] is not None))
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        if revision != _library_revision(conn):
            raise ClientPlatformError("cursor_expired")
    return {"items": items, "has_more": continuation is not None,
            "next_cursor": continuation, "scanned_messages": scanned, "revision": revision}


def _find_public_text(reader: Any, record: dict, needle: str) -> str | None:
    """Stream escaped public text with bounded memory, including very long rows."""
    # The checkpoint JSON chunks are safely escaped public text only. Decode
    # each string fragment; rolling overlap finds matches across chunk edges.
    overlap = ""
    for fragment in reader.public_text_chunks(record):
        text = overlap + fragment
        at = text.casefold().find(needle)
        if at >= 0:
            return _excerpt(text, at, len(needle))
        overlap = text[-(len(needle) + 80):]
    return None


def _plain(text: str) -> str:
    """An excerpt as a person reads it: the scanned text is JSON-escaped, so its escapes (a newline, an
    escaped angle bracket) become what they stand for, and markdown marks (**, `, #) go."""
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda match: chr(int(match.group(1), 16)), text)
    text = re.sub(r"\\[nrt]", " ", text).replace('\\"', '"').replace("\\\\", "\\")
    # The marker the runtime adds to a stopped reply, which the chat shows as "Stopped" or "Cut off" beside it.
    text = re.sub(r"\s*(?:⏹️?\s*)?\*\[(?:Stopped|Cut off|Browser task stopped|Computer task stopped"
                  r"|Browser automation paused for takeover)\]\*", "", text)
    text = re.sub(r"\*\*|__|`+|^#+ |(?<=\s)#+ ", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _excerpt(text: str, at: int, length: int) -> str:
    """The match with some words either side, cut between words, with an
    ellipsis where text was left out ("…hardened container modules…")."""
    start, end = max(0, at - 80), min(len(text), at + length + 240)
    if start > 0:
        space = re.search(r"\s", text[start:at])
        if space:
            start += space.end()
    if end < len(text):
        spaces = list(re.finditer(r"\s", text[at + length:end]))
        if spaces:
            end = at + length + spaces[-1].start()
    return ("…" if start > 0 else "") + _plain(text[start:end])[:398] + ("…" if end < len(text) else "")


def _position(reader: Any, message_id: str, near: int | None, limit: int) -> int | None:
    """Where a message is in the saved chat: looked for where it was last seen, then among the newest, then in all.

    Its ID decides, so a chat that changed meanwhile never gives another message's place.
    """
    looks = [islice(reader.records(start=near), 2 * limit)] if near is not None else []
    for look in (*looks, reader.records(start=-3 * limit), reader.records()):
        for index, record in look:
            if record["message_id"] == message_id:
                return index
    return None


def history_window(service: Any, conversation_id: str, *, message_id: str | None = None,
                   cursor: str | None = None, limit: int = 100) -> dict:
    """Latest/previous/next windows or an exact stable-ID jump, at most 100 rows.

    A message and a cursor together read what comes just before that message, up to and including it. The
    cursor (the ``previous_cursor`` of the window that began with it) only says where to look first, so it
    still serves after the chat has changed.
    """
    from row_bot.runtime.checkpoint_reader import open_checkpoint
    _require_readable(service, conversation_id)
    snapshot = service.snapshot(conversation_id)
    limit = min(100, max(1, limit))
    revision = snapshot["checkpoint_revision"]
    start = -limit
    before = bool(message_id and cursor)
    near = None
    if before:
        values = _decode(cursor)
        if len(values) == 3 and values[0] == conversation_id and isinstance(values[2], int):
            near = max(0, values[2])
    elif cursor:
        values = _decode(cursor)
        if len(values) != 3 or values[:2] != [conversation_id, revision] or not isinstance(values[2], int):
            raise ClientPlatformError("cursor_expired")
        start = max(0, values[2])
    rows, indices, more, back, records, match = [], [], False, False, [], 0
    with open_checkpoint(conversation_id, revision) as reader:
        if reader:
            if message_id:
                match = _position(reader, message_id, near, limit)
                if match is None:
                    raise ClientPlatformError("not_found")
                start = max(0, match - limit // 2)
            from row_bot.application.client_platform import project_checkpoint_records

            # A reply's steps are told from the results around it, so some are read on either side.
            records = list(takewhile(lambda item: start < 0 or item[0] < start + limit + 256,
                                     reader.records(start=max(0, start - 256) if start >= 0 else start)))
            size = 0
            shown = [item for item in project_checkpoint_records(reader, records)
                     if (start < 0 or item[0] >= start) and (not before or item[0] <= match)]
            # The newest messages, and those before one, are read back from their end: a size limit then
            # leaves out the older ones, which scrolling up reads.
            back = before or start < 0
            for index, public in reversed(shown) if back else shown:
                encoded = len(json.dumps(public, ensure_ascii=False).encode())
                if len(rows) >= limit or (len(rows) > before and size + encoded > 256 * 1024):
                    more = True
                    break
                rows.append(public)
                indices.append(index)
                size += 0 if before and index == match else encoded
    if back:
        rows.reverse()
        indices.reverse()
        more = before and any(index > match for index, _ in records)
    _require_readable(service, conversation_id)
    return {**snapshot, "rows": rows, "has_more": more,
            "previous_cursor": _cursor([conversation_id, revision, max(0, indices[0] - limit)]) if indices and indices[0] else None,
            "next_cursor": _cursor([conversation_id, revision, indices[-1] + 1]) if more else None}
