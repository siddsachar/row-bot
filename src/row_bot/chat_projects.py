"""Projects (5.6): a named place for related chats, with instructions and the defaults a new chat starts with.

A project lives in threads.db beside the chats it holds: a row in ``chat_projects`` and, on each chat, its
``thread_meta.chat_project_id``. The name is ``chat_project`` in code because "project" already means a chat's
design (``project_id``), its code folder (``project_workspace_id``) and a kind of memory.

Rollback rule: nothing here is written to ``resource_bindings_json``. A 5.5.x build, which the launcher may go back
to by itself, refuses a kind it doesn't know there, and its whole chat list fails. New tables and columns it simply
doesn't read, so after a rollback it shows every chat as before and the projects come back with 5.6.

Deleting a project holds it for Undo, as deleting a chat does (``thread_cleanup.UNDO_DELETE_SECONDS``). While held
it is shown nowhere and its chats show no project; when Undo ends the row goes and its chats' links are cleared.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections.abc import Iterable
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import Any

from row_bot.application.live_updates import publishes as _publishes_live
from row_bot.log_redaction import what_failed

logger = logging.getLogger(__name__)

NAME_MAX = 80
DESCRIPTION_MAX = 200
INSTRUCTIONS_MAX = 8000
ICON_MAX = 32
COLOURS = ("", "slate", "red", "orange", "amber", "green", "teal", "blue", "indigo", "violet", "pink")
# What a new chat in the project starts with (P3 applies them); each is optional.
DEFAULT_KEYS = ("provider_id", "model_ref", "agent_profile_id", "approval_mode", "workspace_id")
MOVE_MAX = 1000


class ChatProjectError(ValueError):
    """A project command that can't be done; ``code`` is the API's error code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _now() -> str:
    """As a chat's own times are kept (local, so ``last_used_at`` compares them with its chats')."""
    return datetime.now().isoformat()


def _deleted_now() -> str:
    """As a held chat's ``deleted_at`` is kept (UTC), so Undo ends for both at once."""
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    from row_bot import threads

    threads._ensure_thread_db()  # noqa: SLF001
    conn = threads.open_to_write(timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _text(value: object, limit: int, *, multiline: bool = False) -> str:
    raw = str(value or "")
    text = raw.strip() if multiline else " ".join(raw.split())
    if len(text) > limit:
        raise ChatProjectError("invalid_command")
    return text


def _defaults(raw: object) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or set(raw) - set(DEFAULT_KEYS):
        raise ChatProjectError("invalid_command")
    out: dict[str, str] = {}
    for key, value in raw.items():
        text = _text(value, 256)
        if key == "approval_mode" and text:
            from row_bot.approval_policy import APPROVAL_MODES

            if text not in APPROVAL_MODES:
                raise ChatProjectError("invalid_command")
            # Hands-off is never a starting setting: the person turns it on in each chat. A default stored
            # before this check still starts as Auto (new_chat_defaults).
            if text == "full":
                raise ChatProjectError("project_default_hands_off")
        if text:
            out[key] = text
    return out


def _default_names(defaults: dict[str, str]) -> dict[str, str]:
    """The names the person knows a project's default agent and code folder by ("" for one gone or unset)."""
    names = {"agent": "", "folder": ""}
    if defaults.get("agent_profile_id"):
        try:
            from row_bot.agent_profiles import get_agent_profile

            profile = get_agent_profile(defaults["agent_profile_id"])
            names["agent"] = str((profile or {}).get("display_name") or "")[:120]
        except Exception:
            pass
    if defaults.get("workspace_id"):
        try:
            from row_bot.developer.storage import get_workspace

            workspace = get_workspace(defaults["workspace_id"])
            names["folder"] = str(getattr(workspace, "name", "") or "")[:120]
        except Exception:
            pass
    return names


def _view(row: sqlite3.Row) -> dict[str, Any]:
    defaults = json.loads(row["defaults_json"] or "{}")
    return {
        "id": row["id"], "name": row["name"], "icon": row["icon"], "colour": row["colour"],
        "description": row["description"], "instructions": row["instructions"],
        "defaults": defaults, "default_names": _default_names(defaults), "revision": str(row["revision"]),
        "created_at": row["created_at"], "updated_at": row["updated_at"],
        "archived": bool(row["archived_at"]), "chat_count": int(row["chats"]),
        "last_used_at": max(str(row["last_used"] or ""), str(row["updated_at"] or "")),
        "coordinator_id": row["coordinator"] or None,
    }


# The coordinator only while it is a chat in the project: one moved out or deleted coordinates nothing.
_COORDINATOR = (
    "CASE WHEN EXISTS (SELECT 1 FROM thread_meta c WHERE c.thread_id = p.coordinator_id AND c.chat_project_id = p.id "
    "AND COALESCE(c.deleted_at, '') = '') THEN p.coordinator_id ELSE '' END"
)
_LISTED = (
    f"SELECT p.*, {_COORDINATOR} AS coordinator, COUNT(t.thread_id) AS chats, "
    "COALESCE(MAX(t.updated_at), '') AS last_used "
    "FROM chat_projects p LEFT JOIN thread_meta t ON t.chat_project_id = p.id "
    "AND COALESCE(t.deleted_at, '') = '' AND COALESCE(t.thread_type, '') <> 'proactive' "
    "WHERE p.deleted_at = '' {where} GROUP BY p.id"
)


def list_projects(*, include_archived: bool = False) -> list[dict[str, Any]]:
    """Every project not deleted, most recently used first (a chat in it touched, or the project edited)."""
    with closing(_connect()) as conn:
        rows = conn.execute(_LISTED.format(where="" if include_archived else "AND p.archived_at = ''")).fetchall()
    projects = [_view(row) for row in rows]
    return sorted(projects, key=lambda project: (project["last_used_at"], project["id"]), reverse=True)


def get_project(project_id: str) -> dict[str, Any] | None:
    """A project not deleted (archived ones too), or None."""
    with closing(_connect()) as conn:
        row = conn.execute(_LISTED.format(where="AND p.id = ?"), (str(project_id or ""),)).fetchone()
    return _view(row) if row else None


def require_open_project(project_id: str) -> None:
    """Refuse a project a chat can't be put in: gone (``not_found``) or archived (``project_archived``)."""
    with closing(_connect()) as conn:
        row = conn.execute("SELECT archived_at FROM chat_projects WHERE id = ? AND deleted_at = ''",
                           (str(project_id or ""),)).fetchone()
    _refuse_closed(row)


def _refuse_closed(row: sqlite3.Row | tuple | None) -> None:
    if row is None:
        raise ChatProjectError("not_found")
    if row[0]:
        raise ChatProjectError("project_archived")


def live_project_ids() -> set[str]:
    """Projects a chat can show: every one not deleted (archived ones still mark their chats)."""
    with closing(_connect()) as conn:
        return {row[0] for row in conn.execute("SELECT id FROM chat_projects WHERE deleted_at = ''")}


def projects_revision(conn: sqlite3.Connection) -> str:
    """Changes whenever a project is made, edited, deleted, restored or removed (for a list's paging)."""
    count, total = conn.execute("SELECT COUNT(*), COALESCE(SUM(revision), 0) FROM chat_projects").fetchone()
    return f"{count}.{total}"


def project_of(conversation_id: str) -> str:
    """The project a chat is in, or ``""`` (also while its project is deleted with Undo on offer)."""
    with closing(_connect()) as conn:
        row = conn.execute(
            "SELECT t.chat_project_id FROM thread_meta t JOIN chat_projects p ON p.id = t.chat_project_id "
            "WHERE t.thread_id = ? AND p.deleted_at = ''", (str(conversation_id or ""),)).fetchone()
    return str(row[0]) if row else ""


def open_project_of(conversation_id: str) -> str:
    """The project a workflow made from this chat joins (5.6 P7): the chat's, or ``""`` when that is archived."""
    project_id = project_of(conversation_id)
    if project_id:
        try:
            require_open_project(project_id)
        except ChatProjectError:
            return ""
    return project_id


def coordinated_by(conversation_id: str) -> str:
    """The project *conversation_id* coordinates (P9), or ``""``."""
    project_id = project_of(conversation_id)
    if not project_id:
        return ""
    project = get_project(project_id)
    return project_id if project and project["coordinator_id"] == conversation_id else ""


@_publishes_live("projects")
def make_coordinator(project_id: str, conversation_id: str) -> str:
    """Make a chat in the project its coordinator, unless it has one: the coordinator's id either way."""
    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(f"SELECT {_COORDINATOR} FROM chat_projects p WHERE p.id = ? AND p.deleted_at = ''",
                           (str(project_id or ""),)).fetchone()
        if row is None:
            raise ChatProjectError("not_found")
        if row[0]:
            return str(row[0])
        if conn.execute("SELECT 1 FROM thread_meta WHERE thread_id = ? AND chat_project_id = ? "
                        "AND COALESCE(deleted_at, '') = ''", (conversation_id, project_id)).fetchone() is None:
            raise ChatProjectError("invalid_command")  # Only a chat in the project coordinates it.
        conn.execute("UPDATE chat_projects SET coordinator_id = ?, updated_at = ?, revision = revision + 1 "
                     "WHERE id = ?", (conversation_id, _now(), project_id))
    return conversation_id


def chats_in(project_id: str, *, limit: int = 50) -> list[str]:
    """The chats in a project, most recently used first."""
    with closing(_connect()) as conn:
        return [row[0] for row in conn.execute(
            "SELECT thread_id FROM thread_meta WHERE chat_project_id = ? AND COALESCE(deleted_at, '') = '' "
            "AND COALESCE(thread_type, '') <> 'proactive' ORDER BY updated_at DESC LIMIT ?",
            (str(project_id or ""), int(limit)))]


def projects_of_chats() -> dict[str, str]:
    """The project each chat is in, by chat id, projects held for Undo included; chats in none are left out."""
    with closing(_connect()) as conn:
        return {str(row[0]): str(row[1]) for row in conn.execute(
            "SELECT thread_id, chat_project_id FROM thread_meta WHERE COALESCE(chat_project_id, '') <> ''")}


def memberships() -> dict[str, str]:
    """Every chat in a project, by chat id, with its project's id."""
    with closing(_connect()) as conn:
        return {row[0]: row[1] for row in conn.execute(
            "SELECT t.thread_id, t.chat_project_id FROM thread_meta t "
            "JOIN chat_projects p ON p.id = t.chat_project_id WHERE p.deleted_at = ''")}


@_publishes_live("projects")
def create_project(name: str, *, icon: str = "", colour: str = "", description: str = "",
                   instructions: str = "", defaults: dict | None = None,
                   project_id: str | None = None) -> dict[str, Any]:
    """Make a project. ``project_id``: the id its page chose, so asked again after a lost answer it is still one."""
    clean = _text(name, NAME_MAX)
    if not clean or colour not in COLOURS:
        raise ChatProjectError("invalid_command")
    now = _now()
    project_id = str(uuid.UUID(str(project_id)) if project_id else uuid.uuid4())
    with closing(_connect()) as conn, conn:
        conn.execute(
            "INSERT OR IGNORE INTO chat_projects (id, name, icon, colour, description, instructions, defaults_json, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (project_id, clean, _text(icon, ICON_MAX), colour, _text(description, DESCRIPTION_MAX),
             _text(instructions, INSTRUCTIONS_MAX, multiline=True),
             json.dumps(_defaults(defaults), sort_keys=True), now, now))
    return get_project(project_id) or {}


_TEXT_FIELDS = {"name": NAME_MAX, "icon": ICON_MAX, "description": DESCRIPTION_MAX,
                "instructions": INSTRUCTIONS_MAX}


@_publishes_live("projects")
def update_project(project_id: str, *, expected_revision: str, **fields: Any) -> dict[str, Any]:
    """Change what was given (name, icon, colour, description, instructions, defaults, archived).

    ``expected_revision`` is the revision the person saw; another window's edit since then is refused, never lost.
    """
    if not fields or set(fields) - {*_TEXT_FIELDS, "colour", "defaults", "archived"}:
        raise ChatProjectError("invalid_command")
    columns: dict[str, object] = {}
    for key, value in fields.items():
        if key in _TEXT_FIELDS:
            columns[key] = _text(value, _TEXT_FIELDS[key], multiline=key == "instructions")
        elif key == "colour":
            if value not in COLOURS:
                raise ChatProjectError("invalid_command")
            columns[key] = value
        elif key == "defaults":
            columns["defaults_json"] = json.dumps(_defaults(value), sort_keys=True)
        else:
            columns["archived_at"] = _now() if value else ""
    if columns.get("name") == "":
        raise ChatProjectError("invalid_command")
    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT revision, archived_at FROM chat_projects WHERE id = ? AND deleted_at = ''",
                           (str(project_id or ""),)).fetchone()
        if row is None:
            raise ChatProjectError("not_found")
        if str(row["revision"]) != str(expected_revision):
            raise ChatProjectError("project_revision_conflict")
        if "archived_at" in columns and bool(columns["archived_at"]) == bool(row["archived_at"]):
            columns.pop("archived_at")  # Archived again: it keeps the time it was first archived.
        sets = "".join(f"{column} = ?, " for column in columns)
        conn.execute(f"UPDATE chat_projects SET {sets}updated_at = ?, revision = revision + 1 WHERE id = ?",
                     (*columns.values(), _now(), project_id))
    return get_project(project_id) or {}


@_publishes_live("projects", "conversations")
def move_conversations(conversation_ids: Iterable[str], project_id: str) -> dict[str, str]:
    """Move chats into a project (``project_id``), or out of any (``""``), in one write; returns the project each
    chat was in (``""`` for none), the ones there already included: a chat that is gone isn't in it.

    Each moved chat's revision goes up, so an open list reads it again and its paging starts afresh.
    """
    ids = list(dict.fromkeys(str(item) for item in conversation_ids if str(item or "").strip()))
    if not ids or len(ids) > MOVE_MAX:
        raise ChatProjectError("invalid_command")
    target = str(project_id or "")
    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if target:
            _refuse_closed(conn.execute("SELECT archived_at FROM chat_projects WHERE id = ? AND deleted_at = ''",
                                        (target,)).fetchone())
        was: dict[str, str] = {}
        for start in range(0, len(ids), 500):
            batch = ids[start:start + 500]
            marks = ",".join("?" for _ in batch)
            where = (f"WHERE thread_id IN ({marks}) AND COALESCE(deleted_at, '') = '' "
                     f"AND COALESCE(thread_type, '') <> 'proactive'")
            was.update((str(row[0]), str(row[1] or "")) for row in conn.execute(
                f"SELECT thread_id, chat_project_id FROM thread_meta {where}", batch))
            conn.execute(f"UPDATE thread_meta SET chat_project_id = ?, client_revision = client_revision + 1 {where} "
                         f"AND chat_project_id <> ?", (target, *batch, target))
        if target and any(before != target for before in was.values()):
            conn.execute("UPDATE chat_projects SET updated_at = ? WHERE id = ?", (_now(), target))
    return was


def join_project_of(conversation_id: str, source_id: str) -> str:
    """Put a new chat in the project *source_id* is in (a channel's ``/new``, 5.6 P7); returns that project, or
    ``""`` when there is none or it is archived (the chat starts outside it)."""
    project_id = project_of(source_id) if source_id else ""
    if not project_id:
        return ""
    try:
        move_conversations([conversation_id], project_id)
    except ChatProjectError:
        logger.info("%s starts outside the archived project %s", conversation_id, project_id)
        return ""
    return project_id


def follow_project_of(thread_id: str, conversation_id: str) -> None:
    """Put a chat's hidden thread (a watch's check) in the project the chat is in now, or in none, in one write.
    Raises when that can't be read or saved: the thread's work must not start then, as it could read more than
    the chat does. No list shows such a thread, so nothing is published."""
    with closing(_connect()) as conn, conn:
        conn.execute(
            "UPDATE thread_meta SET chat_project_id = COALESCE((SELECT c.chat_project_id FROM thread_meta c "
            "JOIN chat_projects p ON p.id = c.chat_project_id AND p.deleted_at = '' WHERE c.thread_id = ?), '') "
            "WHERE thread_id = ?", (str(conversation_id or ""), str(thread_id or "")))


def _chats_of(conn: sqlite3.Connection, project_id: str) -> list[str]:
    return [row[0] for row in conn.execute(
        "SELECT thread_id FROM thread_meta WHERE chat_project_id = ? AND COALESCE(deleted_at, '') = '' "
        "AND COALESCE(thread_type, '') <> 'proactive'", (project_id,))]


def chats_of(project_id: str) -> list[str]:
    """The ids of the chats that deleting a project with its chats deletes."""
    with closing(_connect()) as conn:
        return _chats_of(conn, str(project_id or ""))


@_publishes_live("projects", "conversations")
def hold_deletion(project_id: str) -> list[str]:
    """Delete a project with Undo on offer; returns its chats' ids, for a caller that deletes them too."""
    from row_bot.thread_cleanup import start_purge_timer

    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        held = conn.execute("UPDATE chat_projects SET deleted_at = ?, revision = revision + 1 "
                            "WHERE id = ? AND deleted_at = ''", (_deleted_now(), str(project_id or ""))).rowcount
        if not held:
            raise ChatProjectError("not_found")
        chats = _chats_of(conn, project_id)
    start_purge_timer()
    return chats


@_publishes_live("projects", "conversations")
def restore_held(project_id: str) -> list[str]:
    """Undo a project's deletion; returns the chats deleted with it, for the caller to bring back too.

    Raises ``restore_expired`` once Undo has ended.
    """
    from row_bot.thread_cleanup import UNDO_DELETE_SECONDS

    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=UNDO_DELETE_SECONDS)).isoformat()
    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT deleted_at FROM chat_projects WHERE id = ? AND deleted_at <> '' "
                           "AND deleted_at > ?", (str(project_id or ""), cutoff)).fetchone()
        if row is None:
            raise ChatProjectError("restore_expired")
        conn.execute("UPDATE chat_projects SET deleted_at = '', revision = revision + 1 WHERE id = ?",
                     (project_id,))
        # Deleted with it: held from the moment the project was (chats deleted alone before then stay deleted).
        return [chat[0] for chat in conn.execute(
            "SELECT thread_id FROM thread_meta WHERE chat_project_id = ? AND COALESCE(deleted_at, '') >= ?",
            (project_id, row["deleted_at"]))]


def has_held() -> bool:
    """Whether a project waits for its Undo to end."""
    with closing(_connect()) as conn:
        return conn.execute("SELECT 1 FROM chat_projects WHERE deleted_at <> '' LIMIT 1").fetchone() is not None


@_publishes_live("projects")
def finish_held_deletions(*, now: datetime | None = None) -> int:
    """Remove the projects whose Undo has ended, and clear their chats' links to them; returns how many."""
    from row_bot.thread_cleanup import UNDO_DELETE_SECONDS

    cutoff = ((now or datetime.now(timezone.utc)) - timedelta(seconds=UNDO_DELETE_SECONDS)).isoformat()
    ended = "SELECT id FROM chat_projects WHERE deleted_at <> '' AND deleted_at <= ?"
    with closing(_connect()) as conn:
        gone = [row[0] for row in conn.execute(ended, (cutoff,))]
    if not gone:
        return 0
    # What its chats taught Row-Bot stays, as general memory (P5); its documents' memories leave with their links.
    # First, so that a project whose memories can't be changed now is still there to finish next time: once it is
    # gone, nothing would say its memories are general.
    from row_bot import project_memory

    try:
        project_memory.release(gone)
    except Exception as error:
        logger.warning("Could not make a deleted project's memories general; trying again later (%s)", what_failed(error))
        return 0
    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        still = {row[0] for row in conn.execute(ended, (cutoff,))}
        gone = [project_id for project_id in gone if project_id in still]
        for project_id in gone:
            # Its chats already show no project while it is held, so their revision needn't move.
            conn.execute("UPDATE thread_meta SET chat_project_id = '' WHERE chat_project_id = ?", (project_id,))
            conn.execute("DELETE FROM chat_project_documents WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM chat_projects WHERE id = ?", (project_id,))
    return len(gone)


# A project's documents (P4): links to documents in Knowledge, kept in ``chat_project_documents``. The documents
# themselves stay where they are; ``project_documents`` reads their names and state and drops removed ones.
DOCUMENTS_MAX = 100
DOCUMENT_ID_MAX = 128


def document_links(project_id: str) -> list[dict[str, Any]]:
    """The documents linked to a project, in the order they were added."""
    with closing(_connect()) as conn:
        return [{"document_id": row["document_id"], "always_include": bool(row["always_include"]),
                 "added_at": row["added_at"]} for row in conn.execute(
            "SELECT document_id, always_include, added_at FROM chat_project_documents WHERE project_id = ? "
            "ORDER BY rowid", (str(project_id or ""),))]


def document_projects() -> dict[str, frozenset[str]]:
    """The projects each linked document is in, archived ones and ones held for Undo included.

    Read only, so a view may ask: it makes no database, and a profile without projects has no links.
    """
    from row_bot.data_paths import get_threads_db_path

    path = get_threads_db_path(create_parent=False)
    if not path.is_file():
        return {}
    found: dict[str, set[str]] = {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' "
                        "AND name = 'chat_project_documents'").fetchone() is None:
            return {}
        for document_id, project_id in conn.execute("SELECT document_id, project_id FROM chat_project_documents"):
            found.setdefault(str(document_id), set()).add(str(project_id))
    return {document_id: frozenset(projects) for document_id, projects in found.items()}


def saved_name(project_id: str) -> str:
    """A project's name, an archived one's and one's held for Undo too; "" when it isn't saved. Read only, as
    ``document_projects`` is."""
    from row_bot.data_paths import get_threads_db_path

    path = get_threads_db_path(create_parent=False)
    if not path.is_file():
        return ""
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
            row = conn.execute("SELECT name FROM chat_projects WHERE id = ?", (project_id,)).fetchone()
    except sqlite3.Error:
        return ""
    return str(row[0]) if row else ""


def projects_using(document_ids: Iterable[str]) -> dict[str, list[dict[str, str]]]:
    """The open projects each of *document_ids* is in, by name, for Knowledge's documents list; documents in no open project are left out."""
    ids = list(dict.fromkeys(str(value or "") for value in document_ids if value))[:DOCUMENTS_MAX]
    if not ids:
        return {}
    found: dict[str, list[dict[str, str]]] = {}
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT d.document_id, p.id, p.name FROM chat_project_documents d JOIN chat_projects p "
            f"ON p.id = d.project_id WHERE d.document_id IN ({','.join('?' for _ in ids)}) "
            "AND p.deleted_at = '' AND p.archived_at = '' ORDER BY p.name COLLATE NOCASE, p.id", ids).fetchall()
    for row in rows:
        found.setdefault(row["document_id"], []).append({"id": row["id"], "name": row["name"]})
    return found


def _document_ids(values: Iterable[str]) -> list[str]:
    ids = list(dict.fromkeys(str(value or "").strip() for value in values))
    if not ids or len(ids) > DOCUMENTS_MAX or any(not item or len(item) > DOCUMENT_ID_MAX for item in ids):
        raise ChatProjectError("invalid_command")
    return ids


@_publishes_live("projects")
def link_documents(project_id: str, document_ids: Iterable[str]) -> int:
    """Link documents to an open project (ids already checked against Knowledge); returns how many were new.

    A project holds at most ``DOCUMENTS_MAX``. The project's revision doesn't move: its instructions editor
    mustn't see a document change as another window's edit.
    """
    ids = _document_ids(document_ids)
    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        _refuse_closed(conn.execute("SELECT archived_at FROM chat_projects WHERE id = ? AND deleted_at = ''",
                                    (str(project_id or ""),)).fetchone())
        held = {row[0] for row in conn.execute(
            "SELECT document_id FROM chat_project_documents WHERE project_id = ?", (project_id,))}
        new = [item for item in ids if item not in held]
        if len(held) + len(new) > DOCUMENTS_MAX:
            raise ChatProjectError("project_documents_full")
        now = _now()
        conn.executemany("INSERT INTO chat_project_documents (project_id, document_id, always_include, added_at) "
                         "VALUES (?, ?, 0, ?)", [(project_id, item, now) for item in new])
        if new:
            conn.execute("UPDATE chat_projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return len(new)


@_publishes_live("projects")
def unlink_document(project_id: str, document_id: str) -> bool:
    """Take a document out of a project (it stays in Knowledge); False when it wasn't in it."""
    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM chat_projects WHERE id = ? AND deleted_at = ''",
                        (str(project_id or ""),)).fetchone() is None:
            raise ChatProjectError("not_found")
        return bool(conn.execute("DELETE FROM chat_project_documents WHERE project_id = ? AND document_id = ?",
                                 (project_id, str(document_id or ""))).rowcount)


@_publishes_live("projects")
def set_always_include(project_id: str, document_id: str, always: bool) -> None:
    """Send a project document in full with every turn of its chats (``always``), or only search it."""
    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        _refuse_closed(conn.execute("SELECT archived_at FROM chat_projects WHERE id = ? AND deleted_at = ''",
                                    (str(project_id or ""),)).fetchone())
        if not conn.execute("UPDATE chat_project_documents SET always_include = ? WHERE project_id = ? "
                            "AND document_id = ?", (int(bool(always)), project_id, str(document_id or ""))).rowcount:
            raise ChatProjectError("not_found")
