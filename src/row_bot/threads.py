from langgraph.checkpoint.sqlite import SqliteSaver
import copy
import logging
import sqlite3
import uuid
import weakref
import pathlib
import json
import re
import time
import gc
import hashlib
import threading
from contextlib import closing, contextmanager, nullcontext
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from row_bot import file_replace
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.approval_policy import DEFAULT_APPROVAL_MODE, normalize_approval_mode
from row_bot.application.live_updates import publishes as _publishes_live

logger = logging.getLogger(__name__)

# Importing the module creates and opens nothing: the folders and the database are made on first use
# (``_ensure_thread_db``, the checkpointer's first read or write, and the writers below).
DATA_DIR = get_row_bot_data_dir(create=False)

_THREAD_UI_DIR = DATA_DIR / "thread_ui"

_MEDIA_DIR = DATA_DIR / "media"

DB_PATH = str(DATA_DIR / "threads.db")

_THREAD_META_COLUMNS = {
    "model_override": "TEXT DEFAULT ''",
    "skills_override": "TEXT DEFAULT ''",
    "summary": "TEXT DEFAULT ''",
    "summary_msg_count": "INTEGER DEFAULT 0",
    "summary_state_json": "TEXT NOT NULL DEFAULT ''",
    "context_usage_json": "TEXT NOT NULL DEFAULT ''",
    "project_id": "TEXT DEFAULT ''",
    "thread_type": "TEXT DEFAULT ''",
    "developer_workspace_id": "TEXT DEFAULT ''",
    "project_workspace_id": "TEXT DEFAULT ''",
    "approval_mode": "TEXT DEFAULT ''",
    # The person's latest pick in the chat's own level control, "<number>:<level>" (turn_approval).
    "level_choice": "TEXT NOT NULL DEFAULT ''",
    "name_source": "TEXT DEFAULT ''",
    "agent_profile_id": "TEXT DEFAULT ''",
    "agent_profile_slug": "TEXT DEFAULT ''",
    "pinned_at": "TEXT DEFAULT ''",
    "reasoning_selections_json": "TEXT NOT NULL DEFAULT ''",
    "resource_bindings_json": "TEXT NOT NULL DEFAULT ''",
    "resource_revision": "INTEGER NOT NULL DEFAULT 0",
    "client_revision": "INTEGER NOT NULL DEFAULT 0",
    "client_runtime_mode": "TEXT NOT NULL DEFAULT 'agent'",
    # Apps switched off in this chat (item ids); every other ready app stays on, as before.
    "apps_off_json": "TEXT NOT NULL DEFAULT ''",
    # How far background memory extraction has read this chat (memory_extraction.py).
    "memory_extraction_json": "TEXT NOT NULL DEFAULT ''",
    # Where old tool output stops being sent in full (history_hygiene.py); moves only in jumps.
    "history_hygiene_json": "TEXT NOT NULL DEFAULT ''",
    # Chat Only's own compaction summary; summary_state_json is Agent mode's (and older rows').
    "chat_only_summary_state_json": "TEXT NOT NULL DEFAULT ''",
    # The compaction that last failed, per mode, so it is not retried before the turn or input changes.
    "compaction_failure_json": "TEXT NOT NULL DEFAULT ''",
    # The next summary, per mode, written while the chat was idle near its compaction point (B6).
    "prepared_summary_json": "TEXT NOT NULL DEFAULT ''",
    # Deleted with Undo on offer (thread_cleanup.hold_thread_deletion): hidden now, removed when Undo ends.
    "deleted_at": "TEXT NOT NULL DEFAULT ''",
    # Incognito (N11): nothing said here is read for memory, and the agent saves only what the person approves.
    "incognito": "INTEGER NOT NULL DEFAULT 0",
    # Where incognito was last turned off (IncognitoBoundary); what came before it is never read for memory.
    "incognito_boundary_json": "TEXT NOT NULL DEFAULT ''",
    # When a payment was first asked about here (Payments, PAY3): from then on Learning records nothing of it.
    "payment_asked_at": "TEXT NOT NULL DEFAULT ''",
    # When a Google tool first returned here (A1, google_content): from then on Learning records nothing of it.
    "google_content_at": "TEXT NOT NULL DEFAULT ''",
    # Whose Google data came here (EC-G4): the accounts' subjects, comma-separated; "?" for one that never said.
    "google_accounts": "TEXT NOT NULL DEFAULT ''",
    # The media tools this chat has called (agent.sticky_media_tools), so a turn needn't read its history; '' = not yet read.
    "media_tools_json": "TEXT NOT NULL DEFAULT ''",
    # The products read in this chat (product_reader, J3) by id, so its product cards outlive a restart.
    "products_json": "TEXT NOT NULL DEFAULT ''",
    # A fork (Edit and resend, Fork from here): the conversation it was copied from, and the message it was cut at.
    "forked_from_id": "TEXT NOT NULL DEFAULT ''",
    "forked_at_message_id": "TEXT NOT NULL DEFAULT ''",
    # The project the chat is in (chat_projects.py), or ''. Never in resource_bindings_json: 5.5.x refuses kinds
    # it doesn't know there, and the launcher may roll back to it by itself.
    "chat_project_id": "TEXT NOT NULL DEFAULT ''",
}

THREAD_NAME_SOURCE_AUTO = "auto"
THREAD_NAME_SOURCE_MANUAL = "manual"
_THREAD_NAME_SOURCES = {THREAD_NAME_SOURCE_AUTO, THREAD_NAME_SOURCE_MANUAL}
_THREAD_NAME_MAX_LENGTH = 120

_CHECKPOINT_LOCKS: dict[str, threading.RLock] = {}
_CHECKPOINT_LOCKS_GUARD = threading.Lock()
_CHECKPOINT_LOCK_DEPTH = threading.local()


@contextmanager
def checkpoint_mutation(thread_id: str) -> Iterator[None]:
    """Serialize checkpoint admission, native writes and snapshot installation."""
    with _CHECKPOINT_LOCKS_GUARD:
        lock = _CHECKPOINT_LOCKS.setdefault(str(thread_id), threading.RLock())
    with lock:
        depths = getattr(_CHECKPOINT_LOCK_DEPTH, "depths", {})
        _CHECKPOINT_LOCK_DEPTH.depths = depths
        key = (str(DB_PATH), str(thread_id))
        if depths.get(key, 0):
            depths[key] += 1
            try:
                yield
            finally:
                depths[key] -= 1
            return
        lock_dir = pathlib.Path(DB_PATH).parent / ".checkpoint-locks"
        lock_dir.mkdir(parents=True, exist_ok=True)
        path = lock_dir / (hashlib.sha256(str(thread_id).encode()).hexdigest() + ".lock")
        with path.open("a+b") as handle:
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            import os
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            depths[key] = 1
            try:
                yield
            finally:
                depths.pop(key, None)
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _thread_write_blocked(thread_id: str | None) -> bool:
    """Return whether an in-process deletion owns this thread id."""

    try:
        from row_bot.thread_cleanup import is_thread_deleting

        return is_thread_deleting(thread_id)
    except Exception:
        return False


def _use_wal(conn: sqlite3.Connection) -> None:
    """Switch threads.db to WAL before any request reads a checkpoint (B175).

    The checkpointer switches lazily on its first read, and SQLite refuses that
    switch at once (no busy wait) while another connection writes, so the first
    queue read after a start could fail. Switched here, it is a no-op later.
    """
    for attempt in range(20):
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError:
            if attempt == 19:
                raise
            time.sleep(0.05)


# The databases whose schema this process has set up (I29): every chat read ran the set-up, with its
# migration UPDATE, so reading needed the write lock and failed while maintenance held it.
_initialised_dbs: set[str] = set()


def open_to_write(timeout: float = 5.0) -> sqlite3.Connection:
    """A connection to threads.db for whatever writes to the chats' rows: what it deletes, replaces or moves is
    overwritten. Any change can move a row and leave its words behind, so every writer uses this one, except for the
    saved states (see ``_ManagedSqliteConnection``)."""
    conn = sqlite3.connect(DB_PATH, timeout=timeout)
    conn.execute("PRAGMA secure_delete=ON")
    return conn


def _init_thread_db(*, raise_on_error: bool = False):
    """Create and migrate the thread metadata table."""
    try:
        for folder in (pathlib.Path(DB_PATH).parent, _THREAD_UI_DIR, _MEDIA_DIR):
            folder.mkdir(parents=True, exist_ok=True)
        # Waits for a writer as every other open here does: with the default 5 s, a start beside a long write
        # failed 47 times ("database is locked", R13).
        with closing(open_to_write(timeout=30)) as conn, conn:
            _use_wal(conn)
            # The columns are read and added under the write lock: two connections setting up a new database
            # at once each found a column missing, and the second ALTER failed ("duplicate column name").
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS thread_meta "
                "(thread_id TEXT PRIMARY KEY, name TEXT, created_at TEXT, updated_at TEXT)"
            )
            cols = {row[1] for row in conn.execute("PRAGMA table_info(thread_meta)").fetchall()}
            for column, definition in _THREAD_META_COLUMNS.items():
                if column not in cols:
                    conn.execute(f"ALTER TABLE thread_meta ADD COLUMN {column} {definition}")
                    cols.add(column)
            if "project_workspace_id" in cols and "developer_workspace_id" in cols:
                conn.execute(
                    "UPDATE thread_meta SET project_workspace_id = developer_workspace_id "
                    "WHERE COALESCE(project_workspace_id, '') = '' "
                    "AND COALESCE(developer_workspace_id, '') != '' "
                    "AND COALESCE(thread_type, '') = 'code'"
                )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS thread_events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "thread_id TEXT NOT NULL, "
                "event_type TEXT NOT NULL, "
                "event_key TEXT NOT NULL UNIQUE, "
                "payload_json TEXT NOT NULL DEFAULT '{}', "
                "after_message_id TEXT NOT NULL DEFAULT '', "
                "after_message_count INTEGER NOT NULL DEFAULT 0, "
                "source_revision TEXT NOT NULL DEFAULT '', "
                "created_at TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_thread_events_thread_order "
                "ON thread_events(thread_id, id)"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_thread_meta_chat_project ON thread_meta(chat_project_id)")
            # Projects (5.6). 5.5.x never reads these, so a rollback shows every chat as before.
            conn.execute(
                "CREATE TABLE IF NOT EXISTS chat_projects ("
                "id TEXT PRIMARY KEY, "
                "name TEXT NOT NULL, "
                "icon TEXT NOT NULL DEFAULT '', "
                "colour TEXT NOT NULL DEFAULT '', "
                "description TEXT NOT NULL DEFAULT '', "
                "instructions TEXT NOT NULL DEFAULT '', "
                "defaults_json TEXT NOT NULL DEFAULT '{}', "
                "created_at TEXT NOT NULL, "
                "updated_at TEXT NOT NULL, "
                "archived_at TEXT NOT NULL DEFAULT '', "
                "deleted_at TEXT NOT NULL DEFAULT '', "
                "revision INTEGER NOT NULL DEFAULT 1)"
            )
            # The project's coordinator chat (P9): it counts only while it is still in the project.
            project_cols = {row[1] for row in conn.execute("PRAGMA table_info(chat_projects)").fetchall()}
            if "coordinator_id" not in project_cols:
                conn.execute("ALTER TABLE chat_projects ADD COLUMN coordinator_id TEXT NOT NULL DEFAULT ''")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS chat_project_documents ("
                "project_id TEXT NOT NULL, "
                "document_id TEXT NOT NULL, "
                "always_include INTEGER NOT NULL DEFAULT 0, "
                "added_at TEXT NOT NULL, "
                "PRIMARY KEY (project_id, document_id))"
            )
            # Notes of a document being read in full for a question, and the person's yes to it (document_reading.py).
            conn.execute(
                "CREATE TABLE IF NOT EXISTS chat_document_reads ("
                "thread_id TEXT NOT NULL, "
                "document_id TEXT NOT NULL, "
                "read_key TEXT NOT NULL, "
                "section INTEGER NOT NULL, "
                "notes TEXT NOT NULL DEFAULT '', "
                "PRIMARY KEY (thread_id, document_id, read_key, section))"
            )
            # The documents a chat is pointed at (conversation_documents.py); '*' is every one.
            conn.execute(
                "CREATE TABLE IF NOT EXISTS chat_documents ("
                "thread_id TEXT NOT NULL, "
                "document_id TEXT NOT NULL, "
                "position INTEGER NOT NULL DEFAULT 0, "
                "added_at TEXT NOT NULL, "
                "PRIMARY KEY (thread_id, document_id))"
            )
            conn.commit()
        _initialised_dbs.add(str(DB_PATH))
        logger.debug("Thread database initialised at %s", DB_PATH)
    except Exception:
        logger.error("Failed to initialise thread database at %s", DB_PATH, exc_info=True)
        if raise_on_error:
            raise


_thread_db_lock = threading.RLock()


def _ensure_thread_db(*, raise_on_error: bool = True) -> None:
    """Set up the schema once per database a process opens; again only if the file is gone.

    One thread sets it up; the others wait for it rather than running the same migration beside it.
    """
    if str(DB_PATH) in _initialised_dbs and pathlib.Path(DB_PATH).exists():
        return
    with _thread_db_lock:
        if str(DB_PATH) in _initialised_dbs and pathlib.Path(DB_PATH).exists():
            return
        _init_thread_db(raise_on_error=raise_on_error)

def _list_threads(*, include_details: bool = False):
    _ensure_thread_db()
    conn = sqlite3.connect(DB_PATH)
    if include_details:
        rows = conn.execute(
            "SELECT thread_id, name, created_at, updated_at, COALESCE(model_override, ''), "
            "COALESCE(project_id, ''), COALESCE(thread_type, ''), "
            "COALESCE(developer_workspace_id, ''), COALESCE(approval_mode, ''), "
            "COALESCE(name_source, ''), COALESCE(agent_profile_id, ''), "
            "COALESCE(agent_profile_slug, ''), COALESCE(project_workspace_id, ''), "
            "COALESCE(pinned_at, '') "
            "FROM thread_meta ORDER BY updated_at DESC"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT thread_id, name, created_at, updated_at, COALESCE(model_override, ''), "
            "COALESCE(project_id, '') "
            "FROM thread_meta ORDER BY updated_at DESC"
        ).fetchall()
    conn.close()
    return rows


_PRUNE_BATCH = 50
# Every checkpoint holds the chat's whole history, and a workflow chat saves one per step: the owner's
# 883-message chat wrote 34 MB a step and threads.db reached 18.9 GB while the tidy-up waited (I32). Chats
# resume and read from the newest, so each save drops all but these few.
CHECKPOINTS_KEPT = 3


def cleanup_old_checkpoints(
    *,
    keep_per_thread: int = CHECKPOINTS_KEPT,
    min_age_minutes: int = 30,
) -> dict[str, int]:
    """Prune redundant LangGraph checkpoints while preserving latest state."""
    if keep_per_thread < 1:
        keep_per_thread = 1
    _ensure_thread_db()
    cutoff = (datetime.now() - timedelta(minutes=min_age_minutes)).isoformat()
    skipped_threads = _checkpoint_cleanup_skip_threads(cutoff)
    stats = {"threads": 0, "checkpoints": 0, "writes": 0}
    with sqlite3.connect(DB_PATH) as cleanup_conn:
        cleanup_conn.execute("PRAGMA secure_delete=FAST")  # As the checkpointer's own.
        tables = {
            row[0]
            for row in cleanup_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "checkpoints" not in tables:
            return stats
        rows = cleanup_conn.execute(
            "SELECT rowid, thread_id, checkpoint_ns, checkpoint_id "
            "FROM checkpoints ORDER BY thread_id, checkpoint_ns, rowid DESC"
        ).fetchall()
        seen: dict[tuple[str, str], int] = {}
        delete_rows: list[int] = []
        delete_keys: list[tuple[str, str, str]] = []
        touched_threads: set[str] = set()
        for rowid, thread_id, checkpoint_ns, checkpoint_id in rows:
            if not thread_id or thread_id in skipped_threads:
                continue
            key = (str(thread_id), str(checkpoint_ns or ""))
            seen[key] = seen.get(key, 0) + 1
            if seen[key] <= keep_per_thread:
                continue
            delete_rows.append(int(rowid))
            delete_keys.append((str(thread_id), str(checkpoint_ns or ""), str(checkpoint_id)))
            touched_threads.add(str(thread_id))
        # In small batches, each its own transaction, so a chat's own write waits a moment at most (I29).
        for start in range(0, len(delete_rows), _PRUNE_BATCH):
            cleanup_conn.executemany(
                "DELETE FROM checkpoints WHERE rowid = ?",
                [(rowid,) for rowid in delete_rows[start:start + _PRUNE_BATCH]],
            )
            if "writes" in tables:
                before = cleanup_conn.total_changes
                cleanup_conn.executemany(
                    "DELETE FROM writes WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?",
                    delete_keys[start:start + _PRUNE_BATCH],
                )
                stats["writes"] += max(0, cleanup_conn.total_changes - before)
            cleanup_conn.commit()
        stats["checkpoints"] = len(delete_rows)
        stats["threads"] = len(touched_threads)
        try:
            cleanup_conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except sqlite3.OperationalError:
            pass
    if stats["checkpoints"] or stats["writes"]:
        logger.info(
            "Checkpoint cleanup pruned %d checkpoint(s), %d write(s) across %d thread(s)",
            stats["checkpoints"],
            stats["writes"],
            stats["threads"],
        )
    return stats


def _checkpoint_cleanup_skip_threads(cutoff_iso: str) -> set[str]:
    skipped: set[str] = set()
    try:
        with open_to_write() as cleanup_conn:
            for tid, updated in cleanup_conn.execute(
                "SELECT thread_id, COALESCE(updated_at, '') FROM thread_meta"
            ).fetchall():
                if updated and str(updated) >= cutoff_iso:
                    skipped.add(str(tid))
    except Exception:
        logger.debug("Checkpoint cleanup could not read recent thread metadata", exc_info=True)
    from row_bot.runtime import executions

    skipped.update(str(handle.conversation_id) for handle in executions.generation_registry.active())
    try:
        from row_bot.tasks import get_running_tasks
        skipped.update(str(tid) for tid in get_running_tasks().keys())
    except Exception:
        pass
    try:
        from row_bot.memory_extraction import _active_lock, _active_threads
        with _active_lock:
            skipped.update(str(tid) for tid in _active_threads)
    except Exception:
        pass
    return skipped

def _set_thread_project_id(thread_id: str, project_id: str) -> None:
    """Link a thread to a designer project."""
    _set_legacy_resource(thread_id, "project_id", project_id, "artifact")


def _set_legacy_resource(thread_id: str, column: str, resource_id: str, kind: str) -> None:
    from row_bot.application.client_platform import _COMMAND_LOCK
    _ensure_thread_db()
    with _COMMAND_LOCK:
        if _thread_write_blocked(thread_id):
            return
        with closing(open_to_write()) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM thread_meta WHERE thread_id=?", (thread_id,)).fetchone()
            if not row or str(row[column] or "") == str(resource_id or ""):
                return
            encoded = str(row["resource_bindings_json"] or "")
            if encoded:
                bindings = json.loads(encoded)
                if kind == "workspace" and column == "project_workspace_id" and row["developer_workspace_id"]:
                    pass  # Root repository metadata is not the allocated working resource.
                else:
                    bindings = [binding for binding in bindings if not (binding["kind"] == kind and (
                        binding.get("role") == "primary" or binding["resource_id"] == str(row[column] or "")))]
                    if resource_id:
                        bindings.append({"binding_id": str(uuid.uuid4()), "kind": kind, "resource_id": resource_id,
                                         "role": "primary", "revision": "1"})
                    encoded = json.dumps(bindings, separators=(",", ":"))
            connection.execute(f"UPDATE thread_meta SET {column}=?,resource_bindings_json=?,resource_revision=resource_revision+1,client_revision=client_revision+1 WHERE thread_id=?",
                               (resource_id, encoded, thread_id))


def _get_thread_project_id(thread_id: str) -> str:
    """Return the project_id for a thread (empty string if none)."""
    _ensure_thread_db()
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute(
        "SELECT COALESCE(project_id, '') FROM thread_meta WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()
    conn.close()
    return row[0] if row else ""


@_publishes_live("conversations")
def _set_thread_type(thread_id: str, thread_type: str) -> None:
    """Set a high-level thread type such as ``code``."""
    _ensure_thread_db()
    conn = open_to_write()
    conn.execute(
        "UPDATE thread_meta SET thread_type = ? WHERE thread_id = ?",
        (thread_type, thread_id),
    )
    conn.commit()
    conn.close()


def approval_levels_in_use() -> list[str]:
    """Each approval level some conversation is saved with."""
    _ensure_thread_db()
    conn = sqlite3.connect(DB_PATH)
    try:
        rows = conn.execute("SELECT DISTINCT approval_mode FROM thread_meta WHERE COALESCE(approval_mode, '') != ''")
        return [str(row[0]) for row in rows.fetchall()]
    finally:
        conn.close()


def _get_thread_approval_mode_raw(thread_id: str) -> str:
    """Return the stored thread approval mode without applying defaults."""
    _ensure_thread_db()
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute(
        "SELECT COALESCE(approval_mode, '') FROM thread_meta WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()
    conn.close()
    return str(row[0] or "") if row else ""


def _get_thread_approval_mode(thread_id: str) -> str:
    """Return the approval level a thread runs at: Hands-off is Auto where others share it, and its agent's own
    level counts when that is stricter."""
    from row_bot.turn_approval import capped_by_agent

    return capped_by_agent(_saved_approval_mode(thread_id), _thread_agent(thread_id))


def _saved_approval_mode(thread_id: str) -> str:
    """The thread's own approval level, whatever agent it has."""
    from row_bot.full_autonomy import cap_for_conversation

    raw = _get_thread_approval_mode_raw(thread_id)
    return cap_for_conversation(thread_id, normalize_approval_mode(raw, DEFAULT_APPROVAL_MODE))


def _thread_agent(thread_id: str) -> dict | None:
    """The thread's agent (its saved profile), or None when it has none."""
    chosen = _get_thread_agent_profile(thread_id)
    if not (chosen["id"] or chosen["slug"]):
        return None
    from row_bot.agent_profiles import get_agent_profile

    return get_agent_profile(chosen["id"] or chosen["slug"], enabled_only=False)


def _load_level_choice(thread_id: str) -> str:
    _ensure_thread_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        row = conn.execute("SELECT level_choice FROM thread_meta WHERE thread_id = ?", (thread_id,)).fetchone()
    return str(row[0] or "") if row else ""


def _save_level_choice(thread_id: str, choice: str) -> None:
    _ensure_thread_db()
    with closing(open_to_write()) as conn, conn:
        conn.execute("UPDATE thread_meta SET level_choice = ? WHERE thread_id = ?", (choice, thread_id))


def _set_thread_approval_mode(thread_id: str, mode: str) -> None:
    """Persist the shared approval level for a thread (a shared conversation keeps Auto at most)."""
    from row_bot.full_autonomy import cap_for_conversation

    _ensure_thread_db()
    normalized = cap_for_conversation(thread_id, normalize_approval_mode(mode, DEFAULT_APPROVAL_MODE))
    conn = open_to_write()
    conn.execute(
        "UPDATE thread_meta SET approval_mode = ? WHERE thread_id = ?",
        (normalized, thread_id),
    )
    conn.commit()
    conn.close()


def _get_thread_agent_profile(thread_id: str) -> dict[str, str]:
    """Return the explicit Agent Profile pointer for a thread, if any."""
    _ensure_thread_db()
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute(
        "SELECT COALESCE(agent_profile_id, ''), COALESCE(agent_profile_slug, '') "
        "FROM thread_meta WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()
    conn.close()
    if not row:
        return {"id": "", "slug": ""}
    return {"id": str(row[0] or ""), "slug": str(row[1] or "")}


def _set_thread_agent_profile(thread_id: str, profile_id_or_slug: str) -> dict[str, str]:
    """Persist an explicit Agent Profile pointer for a thread."""
    _ensure_thread_db()
    from row_bot.agent_profiles import require_agent_profile

    profile = require_agent_profile(profile_id_or_slug, enabled_only=True)
    conn = open_to_write()
    conn.execute(
        "UPDATE thread_meta SET agent_profile_id = ?, agent_profile_slug = ? "
        "WHERE thread_id = ?",
        (profile["id"], profile["slug"], thread_id),
    )
    conn.commit()
    conn.close()
    return {"id": profile["id"], "slug": profile["slug"]}


def _clear_thread_agent_profile(thread_id: str) -> None:
    """Clear the explicit Agent Profile pointer for a thread."""
    _ensure_thread_db()
    conn = open_to_write()
    conn.execute(
        "UPDATE thread_meta SET agent_profile_id = '', agent_profile_slug = '' "
        "WHERE thread_id = ?",
        (thread_id,),
    )
    conn.commit()
    conn.close()


def _get_thread_developer_workspace(thread_id: str) -> str:
    """Return the linked Developer workspace id, or an empty string."""
    _ensure_thread_db()
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute(
        "SELECT COALESCE(developer_workspace_id, '') FROM thread_meta WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()
    conn.close()
    return row[0] if row else ""


def _get_thread_project_workspace(thread_id: str) -> str:
    """Return the Developer project/root workspace id for a thread."""
    _ensure_thread_db()
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute(
        "SELECT COALESCE(project_workspace_id, ''), COALESCE(developer_workspace_id, '') "
        "FROM thread_meta WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()
    conn.close()
    if not row:
        return ""
    return str(row[0] or row[1] or "")


def _thread_exists(thread_id: str) -> bool:
    """Return True if a thread_meta row exists for *thread_id*."""
    _ensure_thread_db()
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute(
        "SELECT 1 FROM thread_meta WHERE thread_id = ?", (thread_id,)
    ).fetchone()
    conn.close()
    return row is not None


def _normalize_thread_name(name: str, *, fallback: str | None = None) -> str:
    normalized = " ".join(str(name or "").strip().split())
    if not normalized:
        if fallback is None:
            raise ValueError("Thread name cannot be empty.")
        normalized = fallback
    return normalized[:_THREAD_NAME_MAX_LENGTH].rstrip() or (fallback or "Untitled")


def _normalize_thread_name_source(source: str | None) -> str:
    value = str(source or "").strip().lower()
    return value if value in _THREAD_NAME_SOURCES else THREAD_NAME_SOURCE_AUTO


@_publishes_live("conversations")
def create_thread(
    name: str,
    *,
    thread_id: str | None = None,
    thread_type: str = "",
    developer_workspace_id: str = "",
    project_workspace_id: str = "",
    project_id: str = "",
    approval_mode: str = "",
    model_override: str = "",
    agent_profile_id: str = "",
    agent_profile_slug: str = "",
    name_source: str = THREAD_NAME_SOURCE_AUTO,
    seed_default_skills: bool = True,
    incognito: bool = False,
    chat_project_id: str = "",
) -> str:
    """Create or replace the metadata row for a conversation thread.

    Replacing a row never turns incognito off: only ``set_thread_incognito`` does, recording where.
    ``chat_project_id`` places a new chat in a project; replacing a row keeps the project it has.
    """
    _ensure_thread_db()
    tid = str(thread_id or uuid.uuid4().hex[:12])
    from row_bot.thread_cleanup import allow_thread_recreation

    allow_thread_recreation(tid)
    safe_name = _normalize_thread_name(name, fallback="Untitled")
    safe_source = _normalize_thread_name_source(name_source)
    safe_approval = (
        normalize_approval_mode(approval_mode, DEFAULT_APPROVAL_MODE)
        if str(approval_mode or "").strip()
        else ""
    )
    now = datetime.now().isoformat()
    with closing(open_to_write()) as conn, conn:
        existed = conn.execute(
            "SELECT 1 FROM thread_meta WHERE thread_id = ?",
            (tid,),
        ).fetchone() is not None
        if not safe_approval and not existed:
            # A new conversation starts at the level the person chose last (Auto until then).
            from row_bot.full_autonomy import new_level

            safe_approval = new_level()
        conn.execute(
            "INSERT INTO thread_meta ("
            "thread_id, name, created_at, updated_at, model_override, project_id, "
            "thread_type, developer_workspace_id, project_workspace_id, approval_mode, name_source, "
            "agent_profile_id, agent_profile_slug, incognito"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(thread_id) DO UPDATE SET "
            "name = excluded.name, updated_at = excluded.updated_at, "
            "model_override = excluded.model_override, project_id = excluded.project_id, "
            "thread_type = excluded.thread_type, "
            "developer_workspace_id = excluded.developer_workspace_id, "
            "project_workspace_id = excluded.project_workspace_id, "
            "approval_mode = excluded.approval_mode, name_source = excluded.name_source, "
            "agent_profile_id = excluded.agent_profile_id, "
            "agent_profile_slug = excluded.agent_profile_slug, "
            "incognito = MAX(thread_meta.incognito, excluded.incognito)",
            (
                tid,
                safe_name,
                now,
                now,
                str(model_override or ""),
                str(project_id or ""),
                str(thread_type or ""),
                str(developer_workspace_id or ""),
                str(project_workspace_id or developer_workspace_id or ""),
                safe_approval,
                safe_source,
                str(agent_profile_id or ""),
                str(agent_profile_slug or ""),
                1 if incognito else 0,
            ),
        )
        if not existed and chat_project_id:
            conn.execute("UPDATE thread_meta SET chat_project_id = ? WHERE thread_id = ?", (str(chat_project_id), tid))
        if not existed:
            # A new conversation starts on the Thinking choice the person last made for each model.
            from row_bot.providers.reasoning import remembered_reasoning_choices

            remembered = remembered_reasoning_choices()
            if remembered:
                conn.execute(
                    "UPDATE thread_meta SET reasoning_selections_json = ? WHERE thread_id = ?",
                    (json.dumps(remembered, sort_keys=True, separators=(",", ":")), tid),
                )
        conn.commit()
    if (
        seed_default_skills
        and not existed
        and not str(project_id or "").strip()
        and not str(developer_workspace_id or "").strip()
        and not str(project_workspace_id or "").strip()
        and not str(thread_type or "").strip()
    ):
        _seed_thread_default_skills_safe(tid, surface="chat")
    return tid


@_publishes_live("conversations")
def touch_thread(thread_id: str) -> None:
    """Bump a thread's recency without changing its title."""
    if not thread_id:
        return
    _ensure_thread_db()
    now = datetime.now().isoformat()
    with open_to_write() as conn:
        conn.execute(
            "UPDATE thread_meta SET updated_at = ? WHERE thread_id = ?",
            (now, thread_id),
        )
        conn.commit()


@_publishes_live("conversations")
def set_thread_pinned(thread_id: str, pinned: bool) -> str:
    """Set a thread's pin state without changing its recency timestamp."""

    _ensure_thread_db()
    tid = str(thread_id or "").strip()
    if not tid:
        raise ValueError("Thread id cannot be empty.")
    pinned_at = datetime.now().isoformat() if pinned else ""
    with open_to_write() as conn:
        cursor = conn.execute(
            "UPDATE thread_meta SET pinned_at = ? WHERE thread_id = ?",
            (pinned_at, tid),
        )
        if cursor.rowcount == 0:
            raise ValueError(f"Thread not found: {tid}")
        conn.commit()
    return pinned_at


def pin_thread(thread_id: str) -> str:
    """Pin a thread and return the stored pin timestamp."""

    return set_thread_pinned(thread_id, True)


def unpin_thread(thread_id: str) -> None:
    """Clear a thread's pin state."""

    set_thread_pinned(thread_id, False)


# ── Incognito (N11) ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class IncognitoBoundary:
    """Where incognito was last turned off in a conversation.

    Everything up to and including ``message_id`` (the last message of the
    conversation's checkpoint then) was said while it was incognito, and is
    never read for memory. ``message_count`` is how many checkpoint messages
    there were then: where the boundary falls when that message is gone (a
    rewound or edited history), so what can't be placed stays unread.
    """

    message_id: str
    message_count: int
    checkpoint_id: str
    turned_off_at: str

    def readable_from(self, messages: Sequence[object]) -> int:
        """The index of the first of a checkpoint's *messages* said after incognito was turned off."""
        if self.message_id:
            for index in range(len(messages) - 1, -1, -1):
                if str(getattr(messages[index], "id", "") or "") == self.message_id:
                    return index + 1
        return min(max(0, self.message_count), len(messages))

    def as_dict(self) -> dict:
        return {"message_id": self.message_id, "message_count": self.message_count,
                "checkpoint_id": self.checkpoint_id, "turned_off_at": self.turned_off_at}


@dataclass(frozen=True)
class IncognitoState:
    """Whether a conversation is incognito now, and where incognito was last turned off (None: never)."""

    incognito: bool
    boundary: IncognitoBoundary | None

    def readable_from(self, messages: Sequence[object]) -> int:
        """The index of the first of a checkpoint's *messages* that may be read for memory (len when none may)."""
        if self.incognito:
            return len(messages)
        return self.boundary.readable_from(messages) if self.boundary else 0


def _parse_incognito_boundary(raw: str) -> IncognitoBoundary | None:
    try:
        value = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        value = None
    if not isinstance(value, dict):
        # A boundary that can't be read hides the whole conversation's past rather than none of it.
        return IncognitoBoundary("", 1 << 30, "", "") if raw else None
    try:
        count = int(value.get("message_count") or 0)
    except (TypeError, ValueError):
        count = 1 << 30
    return IncognitoBoundary(str(value.get("message_id") or ""), count,
                             str(value.get("checkpoint_id") or ""), str(value.get("turned_off_at") or ""))


def incognito_state(thread_id: str) -> IncognitoState:
    """Whether *thread_id* is incognito, and where incognito was last turned off.

    The one place every reader of conversations for memory (extraction, Dream
    Cycle, past-conversation search, Learning) asks: an incognito conversation
    is never read, and one that was is read only after its boundary.
    """
    tid = str(thread_id or "").strip()
    if not tid:
        return IncognitoState(False, None)
    _ensure_thread_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        row = conn.execute(
            "SELECT incognito, incognito_boundary_json FROM thread_meta WHERE thread_id = ?", (tid,)
        ).fetchone()
    if row is None:
        return IncognitoState(False, None)
    return IncognitoState(bool(row[0]), _parse_incognito_boundary(str(row[1] or "")))


def incognito_thread_ids() -> set[str]:
    """Every conversation that is incognito now (for readers that go through them all)."""
    _ensure_thread_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        return {str(row[0]) for row in conn.execute("SELECT thread_id FROM thread_meta WHERE incognito <> 0")}


def thread_ids_being_deleted() -> set[str]:
    """Conversations the person deleted while Undo is still on offer."""
    _ensure_thread_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        return {str(row[0]) for row in conn.execute(
            "SELECT thread_id FROM thread_meta WHERE COALESCE(deleted_at, '') <> ''")}


def set_thread_incognito(thread_id: str, incognito: bool) -> IncognitoState:
    """Turn incognito on or off for a conversation.

    On: from now nothing in it is read for memory; memories already saved
    from it stay, and unsent text saved before waits for one window (``waiting_draft``). Off: the boundary is
    recorded at the conversation's last message, and background extraction starts from there, so the incognito
    part is never read.
    """
    tid = str(thread_id or "").strip()
    if not tid:
        raise ValueError("Thread id cannot be empty.")
    _ensure_thread_db()
    if not incognito and incognito_state(tid).incognito:
        hold_draft_for_window(tid)  # Whatever still waits stays between Row-Bot and one window.
    # Off reads the end under the checkpoint lock, so no message lands between it and the flag going off.
    with checkpoint_mutation(tid) if not incognito else nullcontext():
        boundary = ""
        if not incognito:
            messages = get_latest_checkpoint_messages(tid)
            boundary = json.dumps(IncognitoBoundary(
                message_id=str(getattr(messages[-1], "id", "") or "") if messages else "",
                message_count=len(messages),
                checkpoint_id=get_latest_checkpoint_revision(tid),
                turned_off_at=datetime.now().isoformat(),
            ).as_dict(), sort_keys=True, separators=(",", ":"))
        with closing(open_to_write()) as conn, conn:
            row = conn.execute("SELECT incognito FROM thread_meta WHERE thread_id = ?", (tid,)).fetchone()
            if row is None:
                raise ValueError(f"Thread not found: {tid}")
            if bool(row[0]) == bool(incognito):
                changed = False
            elif incognito:
                conn.execute("UPDATE thread_meta SET incognito = 1, client_revision = client_revision + 1 "
                             "WHERE thread_id = ?", (tid,))
                changed = True
            else:
                conn.execute("UPDATE thread_meta SET incognito = 0, incognito_boundary_json = ?, "
                             "client_revision = client_revision + 1 WHERE thread_id = ?", (boundary, tid))
                changed = True
        if changed and not incognito:
            from row_bot.memory_extraction import read_to_end

            read_to_end(tid)
    if incognito:
        # A save under way either finished before this or sees the flag. Nobody reads the draft now; should this
        # fail, the next start begins its days.
        try:
            hold_draft_for_window(tid)
        except OSError:
            logger.warning("The saved draft of %s could not be marked", tid[:8], exc_info=True)
    if changed:
        logger.info("Incognito turned %s for thread %s", "on" if incognito else "off", tid[:8])
    return incognito_state(tid)


def mark_payment_asked(thread_id: str) -> None:
    """Note that a payment was asked about in *thread_id*, and in the conversations that started it when it is a
    delegated Agent's thread. Learning never records such a chat from then on (as with incognito, N11); the mark
    is written whether Learning is on or off, and it stays."""
    _mark_from_now(thread_id, "payment_asked_at", "A payment was asked about")


def mark_google_content(thread_id: str, account: str = "") -> None:
    """Note that a Google tool returned in *thread_id* (and in the conversations that started it, for a delegated
    Agent's thread): Learning never records such a chat from then on (A1). Written whether Learning is on or off;
    it stays. *account* (EC-G4) is the subject of the Google account whose data it was, noted too, so a memory
    saved here goes when that account is removed."""
    _mark_from_now(thread_id, "google_content_at", "Google content came", account=account)


def google_content_accounts(thread_id: str) -> frozenset[str]:
    """The subjects of the Google accounts whose data came into *thread_id* (``mark_google_content``); empty for a
    chat marked before several accounts, which can't say."""
    tid = str(thread_id or "").strip()
    if not tid:
        return frozenset()
    _ensure_thread_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        row = conn.execute("SELECT google_accounts FROM thread_meta WHERE thread_id = ?", (tid,)).fetchone()
    return frozenset(filter(None, str(row[0] if row else "").split(",")))


def google_content(thread_id: str) -> bool:
    """Whether a Google tool ever returned in *thread_id* (``mark_google_content``)."""
    tid = str(thread_id or "").strip()
    if not tid:
        return False
    _ensure_thread_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        row = conn.execute("SELECT google_content_at FROM thread_meta WHERE thread_id = ?", (tid,)).fetchone()
    return bool(row and row[0])


def _mark_from_now(thread_id: str, column: str, what: str, *, account: str = "") -> None:
    """Stamp *column* (once) on *thread_id* and up the chain of conversations that started it; with *account*, add it
    to each one's Google accounts too."""
    tid = str(thread_id or "").strip()
    if not tid:
        return
    from row_bot.agent_runs import get_agent_run_for_thread

    _ensure_thread_db()
    now = datetime.now().isoformat()
    seen: set[str] = set()
    while tid and tid not in seen and len(seen) < 8:
        seen.add(tid)
        with closing(open_to_write()) as conn, conn:
            row = conn.execute("SELECT thread_type FROM thread_meta WHERE thread_id = ?", (tid,)).fetchone()
            conn.execute(f"UPDATE thread_meta SET {column} = ? WHERE thread_id = ? AND {column} = ''", (now, tid))
            if account and row is not None:
                held = conn.execute("SELECT google_accounts FROM thread_meta WHERE thread_id = ?", (tid,)).fetchone()
                accounts = set(filter(None, str(held[0] or "").split(","))) | {account}
                conn.execute("UPDATE thread_meta SET google_accounts = ? WHERE thread_id = ?",
                             (",".join(sorted(accounts)), tid))
        if row is None:
            # Learning denies a conversation it can't find anyway; say so in case that ever changes.
            logger.warning("%s in a conversation with no saved row", what)
            break
        if str(row[0] or "") != "agent_child":
            break
        tid = str((get_agent_run_for_thread(tid) or {}).get("parent_thread_id") or "")


def payment_asked(thread_id: str) -> bool:
    """Whether a payment was ever asked about in *thread_id* (``mark_payment_asked``)."""
    return _payment_asked_at(thread_id) != ""


def _payment_asked_at(thread_id: str) -> str:
    tid = str(thread_id or "").strip()
    if not tid:
        return ""
    _ensure_thread_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        row = conn.execute("SELECT payment_asked_at FROM thread_meta WHERE thread_id = ?", (tid,)).fetchone()
    return str(row[0] or "") if row else ""


def _local(moment: datetime) -> datetime:
    return moment.astimezone().replace(tzinfo=None) if moment.tzinfo else moment


def readable_before_payment(thread_id: str, messages: Sequence[object]) -> int:
    """How many of a checkpoint's *messages* memory may read: all of them unless a payment was asked about,
    else those before the turn it was first asked in (that turn and every later one give nothing).

    A turn starts at the person's message; its context, just after it, says when it began. A payment asked
    before any turn that says so hides the whole chat.
    """
    asked_at = _payment_asked_at(thread_id)
    if not asked_at:
        return len(messages)
    from row_bot.turn_context import is_person_message, is_turn_context_message, turn_began

    try:
        asked = _local(datetime.fromisoformat(asked_at))
    except ValueError:
        return 0
    until, person = 0, None
    for index, message in enumerate(messages):
        if is_person_message(message):
            person = index
        elif is_turn_context_message(message):
            began = turn_began(message)
            if began is None:
                continue
            if _local(began) > asked:
                break
            if person is not None:
                until = person
    return until


def list_developer_workspace_threads(workspace_id: str) -> list[tuple]:
    """Return all thread metadata rows linked to a Developer workspace."""
    _ensure_thread_db()
    with open_to_write() as conn:
        rows = conn.execute(
            "SELECT thread_id, name, created_at, updated_at, COALESCE(model_override, ''), "
            "COALESCE(project_id, ''), COALESCE(thread_type, ''), "
            "COALESCE(developer_workspace_id, ''), COALESCE(approval_mode, ''), "
            "COALESCE(name_source, ''), COALESCE(project_workspace_id, ''), "
            "COALESCE(pinned_at, '') "
            "FROM thread_meta WHERE COALESCE(thread_type, '') = 'code' "
            "AND (COALESCE(project_workspace_id, '') = ? OR "
            "(COALESCE(project_workspace_id, '') = '' AND COALESCE(developer_workspace_id, '') = ?)) "
            "ORDER BY updated_at DESC",
            (workspace_id, workspace_id),
        ).fetchall()
    return rows


def _seed_thread_default_skills_safe(thread_id: str, *, surface: str = "chat") -> None:
    try:
        from row_bot.skills_activation import seed_thread_default_skills

        seed_thread_default_skills(thread_id, surface=surface)
    except Exception:
        logger.debug(
            "Failed to seed default skills for thread %s",
            thread_id,
            exc_info=True,
        )


@_publishes_live("conversations")
def _save_thread_meta(
    thread_id: str,
    name: str,
    *,
    seed_default_skills: bool = False,
    allow_recreate: bool = False,
):
    if _thread_write_blocked(thread_id):
        if not allow_recreate:
            return
        from row_bot.thread_cleanup import allow_thread_recreation

        allow_thread_recreation(thread_id)
    _ensure_thread_db()
    now = datetime.now().isoformat()
    conn = open_to_write()
    existed = conn.execute(
        "SELECT 1 FROM thread_meta WHERE thread_id = ?",
        (thread_id,),
    ).fetchone() is not None
    conn.execute(
        "INSERT INTO thread_meta (thread_id, name, created_at, updated_at, name_source) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(thread_id) DO UPDATE SET name = ?, updated_at = ?",
        (thread_id, name, now, now, THREAD_NAME_SOURCE_AUTO, name, now),
    )
    conn.commit()
    conn.close()
    if seed_default_skills and not existed:
        _seed_thread_default_skills_safe(thread_id, surface="chat")


def _thread_ui_media_path(thread_id: str) -> pathlib.Path:
    return _THREAD_UI_DIR / f"{thread_id}.media.json"


def _thread_ui_draft_path(thread_id: str) -> pathlib.Path:
    safe_id = str(thread_id or "").strip()
    return _THREAD_UI_DIR / f"{safe_id}.draft.json"


def save_thread_draft(thread_id: str, text: str, *, source: str = "", attachments: list[dict] | None = None) -> None:
    """Persist a composer draft for a thread until it is sent or replaced.

    Never an incognito conversation's: its unsent text stays in the window it was written in.
    """

    if not thread_id or _thread_write_blocked(thread_id):
        return
    try:
        payload = {
            "thread_id": str(thread_id),
            "text": str(text or ""),
            "source": str(source or ""),
            "updated_at": datetime.now().isoformat(),
        }
        if attachments is not None:
            payload["attachments"] = attachments
        with checkpoint_mutation(thread_id):
            if incognito_state(thread_id).incognito or waiting_draft(thread_id) is not None:
                return
            _write_draft_file(thread_id, payload)
    except Exception:
        logger.warning("Failed to save thread draft for %s", thread_id, exc_info=True)


def load_thread_draft(thread_id: str) -> dict | None:
    """Load a persisted composer draft for a thread, if present.

    Never an incognito conversation's, nor one written while it was: that waits for one window (``waiting_draft``).
    """

    if not thread_id or incognito_state(thread_id).incognito:
        return None
    payload = _read_draft_file(thread_id)
    return None if payload is None or _HELD_SINCE in payload else payload


# In a draft file: since when it waits for one window of the person's to take it. Row-Bot 5.5 ignores it.
_HELD_SINCE = "held_for_window_since"
HELD_DRAFT_DAYS = 30


def waiting_draft(thread_id: str, *, now: datetime | None = None) -> dict | None:
    """An incognito conversation's unsent text that Row-Bot still has, for the first window that opens it.

    Row-Bot 5.3 to 5.5 saved it, or it was saved before the conversation turned incognito. No reader but
    ``conversation_drafts.hand_over`` gives it out. Not taken in ``HELD_DRAFT_DAYS`` days, it is deleted.
    """
    payload = _read_draft_file(thread_id)
    if payload is None or not (_HELD_SINCE in payload or incognito_state(thread_id).incognito):
        return None
    try:
        since = datetime.fromisoformat(str(payload[_HELD_SINCE]))
    except (KeyError, ValueError):
        since = None
    over = since is not None and (now or datetime.now()) - since > timedelta(days=HELD_DRAFT_DAYS)
    if over or not (str(payload.get("text") or "").strip() or payload.get("attachments")):
        delete_thread_draft(thread_id)
        return None
    return payload


def hold_draft_for_window(thread_id: str, *, now: datetime | None = None) -> bool:
    """Start the days an incognito conversation's saved draft waits; whether one waits (still)."""
    with checkpoint_mutation(thread_id):
        payload = waiting_draft(thread_id, now=now)
        if payload is None:
            return False
        try:
            datetime.fromisoformat(str(payload.get(_HELD_SINCE)))
        except ValueError:
            _write_draft_file(thread_id, {**payload, _HELD_SINCE: (now or datetime.now()).isoformat()})
        return True


def held_draft_ids() -> list[str]:
    """Every conversation with a draft file that only one window may have."""
    if not _THREAD_UI_DIR.exists():
        return []
    ids = [path.name.removesuffix(".draft.json") for path in _THREAD_UI_DIR.glob("*.draft.json")]
    incognito = incognito_thread_ids()
    return [thread_id for thread_id in ids
            if thread_id in incognito or _HELD_SINCE in (_read_draft_file(thread_id) or {})]


def _write_draft_file(thread_id: str, payload: dict) -> None:
    path = _thread_ui_draft_path(thread_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        file_replace.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_draft_file(thread_id: str) -> dict | None:
    if not thread_id:
        return None
    try:
        path = _thread_ui_draft_path(thread_id)
        if not path.exists():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None
    except Exception:
        logger.warning("Failed to load thread draft for %s", thread_id, exc_info=True)
        return None


def delete_thread_draft(thread_id: str) -> None:
    """Remove a persisted composer draft."""

    if not thread_id:
        return
    try:
        _thread_ui_draft_path(thread_id).unlink(missing_ok=True)
    except Exception:
        logger.debug("Failed to delete thread draft for %s", thread_id, exc_info=True)


def _thread_media_dir(thread_id: str) -> pathlib.Path:
    """Return (and lazily create) the per-thread media directory."""
    if _thread_write_blocked(thread_id):
        raise RuntimeError("Conversation is being deleted.")
    d = _MEDIA_DIR / thread_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_media_file(thread_id: str, filename: str, data: bytes) -> pathlib.Path:
    """Write raw media bytes to the per-thread media directory.

    Returns the absolute path to the saved file.
    """
    if _thread_write_blocked(thread_id):
        raise RuntimeError("Conversation is being deleted.")
    d = _thread_media_dir(thread_id)
    dest = d / filename
    dest.write_bytes(data)
    return dest


def _next_media_filename(thread_id: str, prefix: str, ext: str) -> str:
    """Generate the next sequential filename like gen_001.png, cap_002.png."""
    d = _MEDIA_DIR / thread_id
    if not d.exists():
        return f"{prefix}_001.{ext}"
    existing = [f.name for f in d.iterdir() if f.name.startswith(prefix + "_")]
    if not existing:
        return f"{prefix}_001.{ext}"
    nums = []
    for name in existing:
        parts = name.split("_", 1)
        if len(parts) == 2:
            num_part = parts[1].split(".")[0]
            try:
                nums.append(int(num_part))
            except ValueError:
                pass
    next_num = max(nums, default=0) + 1
    return f"{prefix}_{next_num:03d}.{ext}"


def _get_thread_cleanup_context(thread_id: str) -> dict[str, object]:
    """Read deletion ownership in one snapshot before metadata is removed."""

    _ensure_thread_db()
    with open_to_write() as cleanup_conn:
        row = cleanup_conn.execute(
            "SELECT COALESCE(project_id, ''), COALESCE(thread_type, ''), "
            "COALESCE(developer_workspace_id, ''), COALESCE(project_workspace_id, '') "
            "FROM thread_meta WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
    if not row:
        return {
            "exists": False,
            "project_id": "",
            "thread_type": "",
            "developer_workspace_id": "",
            "project_workspace_id": "",
        }
    return {
        "exists": True,
        "project_id": str(row[0] or ""),
        "thread_type": str(row[1] or ""),
        "developer_workspace_id": str(row[2] or ""),
        "project_workspace_id": str(row[3] or ""),
    }


def _list_project_thread_ids(project_id: str) -> list[str]:
    _ensure_thread_db()
    with open_to_write() as cleanup_conn:
        rows = cleanup_conn.execute(
            "SELECT thread_id FROM thread_meta WHERE project_id = ?",
            (str(project_id or ""),),
        ).fetchall()
    return [str(row[0]) for row in rows if str(row[0] or "")]


@_publishes_live("conversations")
def _purge_thread_rows(thread_id: str) -> int:
    """Idempotently remove core metadata, events, checkpoints, and writes."""

    _ensure_thread_db()
    with open_to_write(timeout=30) as cleanup_conn:
        tables = {
            str(row[0])
            for row in cleanup_conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        before = cleanup_conn.total_changes
        if "thread_events" in tables:
            cleanup_conn.execute("DELETE FROM thread_events WHERE thread_id = ?", (thread_id,))
        if "checkpoints" in tables:
            cleanup_conn.execute("DELETE FROM checkpoints WHERE thread_id = ?", (thread_id,))
        if "writes" in tables:
            cleanup_conn.execute("DELETE FROM writes WHERE thread_id = ?", (thread_id,))
        if "chat_document_reads" in tables:
            cleanup_conn.execute("DELETE FROM chat_document_reads WHERE thread_id = ?", (thread_id,))
        if "chat_documents" in tables:
            cleanup_conn.execute("DELETE FROM chat_documents WHERE thread_id = ?", (thread_id,))
        cleanup_conn.execute("DELETE FROM thread_meta WHERE thread_id = ?", (thread_id,))
        changed = max(0, cleanup_conn.total_changes - before)
        if changed:  # What earlier saves left of it in the unused space is still to be overwritten.
            deletes = cleanup_conn.execute("PRAGMA user_version").fetchone()[0]
            cleanup_conn.execute(f"PRAGMA user_version={deletes + 1}")
        cleanup_conn.commit()
    return changed


def overwritten_to_date(conn: sqlite3.Connection) -> bool:
    """Whether the idle pass overwrote threads.db's unused space since the last chat was deleted.

    ``user_version`` counts the deletes, and ``application_id`` is that count plus one as the last overwrite began, so a
    delete meanwhile asks for another. Both are in the file, so a restored older copy is done again too."""
    deletes, done = (conn.execute(f"PRAGMA {name}").fetchone()[0] for name in ("user_version", "application_id"))
    return done == deletes + 1


def _delete_thread(thread_id: str):
    """Compatibility wrapper for the shared product deletion service."""

    from row_bot.thread_cleanup import delete_thread

    return delete_thread(thread_id)


def delete_threads(thread_ids: list[str]) -> tuple[int, list[tuple[str, str]]]:
    """Compatibility wrapper returning the historical tuple surface."""

    from row_bot.thread_cleanup import delete_threads as cleanup_threads

    result = cleanup_threads(thread_ids)
    return result.deleted, list(result.failures)


def purge_external_state(thread_id: str) -> None:
    """Compatibility cancellation wrapper; deletion itself is centralized."""

    from row_bot.thread_cleanup import _request_thread_cancellation

    _request_thread_cancellation(thread_id)


def get_workflow_thread_ids() -> set[str]:
    """Return the set of thread_ids that belong to a workflow/task.

    Union of ``task_runs.thread_id`` and ``tasks.persistent_thread_id``.
    Used by the sidebar filter to classify threads as workflow runs so
    they can be filtered / badged distinctly from regular chats.
    """
    ids: set[str] = set()
    try:
        from row_bot.tasks import _get_conn  # lazy import to avoid cycles
        conn = _get_conn()
        try:
            for (tid,) in conn.execute(
                "SELECT DISTINCT thread_id FROM task_runs "
                "WHERE thread_id IS NOT NULL AND thread_id != ''"
            ):
                ids.add(tid)
            for (tid,) in conn.execute(
                "SELECT persistent_thread_id FROM tasks "
                "WHERE persistent_thread_id IS NOT NULL AND persistent_thread_id != ''"
            ):
                ids.add(tid)
        finally:
            conn.close()
    except Exception:
        logger.debug("Failed to read workflow thread ids", exc_info=True)
    return ids


def classify_thread(
    project_id: str,
    thread_id: str,
    workflow_tids: set[str] | None = None,
    thread_type: str = "",
    developer_workspace_id: str = "",
) -> str:
    """Return ``"designer"``, ``"code"``, ``"workflow"``, or ``"chat"``.

    Designer takes precedence over workflow (a thread shouldn't carry
    both, but if it does, the project view is the richer home).
    """
    if project_id:
        return "designer"
    if thread_type == "code" or developer_workspace_id:
        return "code"
    if workflow_tids is None:
        workflow_tids = get_workflow_thread_ids()
    if thread_id in workflow_tids:
        return "workflow"
    return "chat"


def sweep_orphan_project_ids() -> int:
    """Startup helper: fully purge thread_meta rows whose referenced
    designer project JSON is missing.

    Previous versions only cleared the ``project_id`` column so rows
    would fall into the generic "chat" bucket, but that leaves zombie
    conversations that the user can no longer meaningfully open.
    We now delete the row and its LangGraph data via
    :func:`_delete_thread` so the sidebar stays clean.

    Returns the number of threads deleted.
    """
    try:
        from row_bot.designer.storage import PROJECTS_DIR
    except Exception:
        return 0
    removed = 0
    try:
        _ensure_thread_db()
        conn = sqlite3.connect(DB_PATH)
        rows = conn.execute(
            "SELECT thread_id, COALESCE(project_id, '') FROM thread_meta "
            "WHERE COALESCE(project_id, '') != ''"
        ).fetchall()
        conn.close()
        orphans = [tid for tid, pid in rows
                   if not (PROJECTS_DIR / f"{pid}.json").exists()]
        from row_bot.thread_cleanup import delete_thread

        for tid in orphans:
            try:
                delete_thread(tid)
                removed += 1
            except Exception:
                logger.exception("Failed to purge orphan thread %s", tid)
        if removed:
            logger.info("Orphan project sweep removed %d thread(s)", removed)
    except Exception:
        logger.exception("sweep_orphan_project_ids failed")
    return removed


def _get_thread_model_override(thread_id: str) -> str:
    """Return the model override for a thread (empty string if none)."""
    _ensure_thread_db()
    conn = open_to_write()
    row = conn.execute(
        "SELECT COALESCE(model_override, '') FROM thread_meta WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()
    conn.close()
    return row[0] if row else ""


@_publishes_live("conversations")
def _set_thread_name(thread_id: str, name: str) -> None:
    """Rename a thread without moving it up the list: only something the chat shows does that."""
    _ensure_thread_db()
    with closing(open_to_write()) as conn, conn:
        conn.execute("UPDATE thread_meta SET name = ? WHERE thread_id = ?",
                     (_normalize_thread_name(name, fallback="Untitled"), thread_id))


def tighten_thread_approval_mode(thread_id: str, mode: str) -> str:
    """Save a stricter approval level for a conversation (Row-Bot's own change, never a looser one): its controls
    move on a revision, as when the person changes them. Returns the new revision."""
    from row_bot.approval_policy import normalize_approval_mode, stricter_approval_mode

    _ensure_thread_db()
    with closing(open_to_write()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT approval_mode, client_revision FROM thread_meta WHERE thread_id=?",
                           (thread_id,)).fetchone()
        if row is None:
            raise ValueError("No such conversation.")
        if stricter_approval_mode(mode, row[0]) != normalize_approval_mode(mode):
            raise ValueError("Only a stricter approval level can be saved here.")
        conn.execute("UPDATE thread_meta SET approval_mode=?, client_revision=client_revision+1 WHERE thread_id=?",
                     (normalize_approval_mode(mode), thread_id))
        return str(int(row[1] or 0) + 1)


def set_approval_mode_elsewhere(thread_id: str, mode: str) -> str:
    """Save a conversation's approval level as someone set it outside the app (/approval in a chat app). Its controls
    move on a revision, so an open window never saves the level it still shows over this one. Returns the new
    revision, or "" when there is no such conversation."""
    _set_thread_approval_mode(thread_id, mode)
    with closing(open_to_write()) as conn, conn:
        conn.execute("UPDATE thread_meta SET client_revision=client_revision+1 WHERE thread_id=?", (thread_id,))
        row = conn.execute("SELECT client_revision FROM thread_meta WHERE thread_id=?", (thread_id,)).fetchone()
        return str(row[0]) if row else ""


def set_thread_reasoning_choice(thread_id: str, model_ref: str, selection: dict) -> str:
    """Save this conversation's thinking for *model_ref* (``{"kind": "provider_default"}`` clears it), as the
    chat's controls do: they move on a revision. Returns the new revision."""
    from row_bot.application.reasoning_controls import merged_selection
    from row_bot.providers.reasoning import ReasoningSelection

    _ensure_thread_db()
    with closing(open_to_write()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT COALESCE(reasoning_selections_json, ''), client_revision FROM thread_meta "
                           "WHERE thread_id=?", (thread_id,)).fetchone()
        if row is None:
            raise ValueError("No such conversation.")
        merged = merged_selection(row[0], model_ref, ReasoningSelection.from_json(selection))
        conn.execute("UPDATE thread_meta SET reasoning_selections_json=?, client_revision=client_revision+1 "
                     "WHERE thread_id=?", (merged, thread_id))
        return str(int(row[1] or 0) + 1)


def _set_thread_model_override(thread_id: str, model_name: str) -> str:
    """Set or clear the model override for a thread: its controls move on a revision, which this returns."""
    _ensure_thread_db()
    with closing(open_to_write()) as conn, conn:
        conn.execute(
            "UPDATE thread_meta SET model_override = ?, client_revision = client_revision + 1 WHERE thread_id = ?",
            (model_name, thread_id),
        )
        row = conn.execute("SELECT client_revision FROM thread_meta WHERE thread_id = ?", (thread_id,)).fetchone()
    return str(int(row[0] or 0)) if row else "0"


def get_thread_reasoning_selections(thread_id: str) -> dict[str, dict]:
    """Return the per-canonical-model reasoning selections for a thread."""
    _ensure_thread_db()
    with closing(open_to_write()) as conn, conn:
        row = conn.execute(
            "SELECT COALESCE(reasoning_selections_json, '') FROM thread_meta WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
    if not row or not row[0]:
        return {}
    try:
        payload = json.loads(row[0])
    except (json.JSONDecodeError, TypeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {
        str(key): dict(value)
        for key, value in payload.items()
        if isinstance(key, str) and key.startswith("model:") and isinstance(value, dict)
    }


def get_thread_reasoning_selection(thread_id: str, canonical_model_ref: str) -> dict | None:
    """Return one saved reasoning selection, or None for Provider default."""
    value = get_thread_reasoning_selections(thread_id).get(str(canonical_model_ref or ""))
    return dict(value) if isinstance(value, dict) else None


def set_thread_reasoning_selection(
    thread_id: str,
    canonical_model_ref: str,
    selection: dict | None,
) -> None:
    """Merge or clear one exact-model reasoning selection for a thread."""
    from row_bot.providers.selection import parse_model_ref

    model_key = str(canonical_model_ref or "").strip()
    if parse_model_ref(model_key) is None:
        raise ValueError("Reasoning selections require a canonical provider-qualified model reference.")
    _ensure_thread_db()
    with open_to_write() as conn:
        row = conn.execute(
            "SELECT COALESCE(reasoning_selections_json, '') FROM thread_meta WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
        payload: dict[str, dict] = {}
        if row and row[0]:
            try:
                loaded = json.loads(row[0])
                if isinstance(loaded, dict):
                    payload = {
                        str(key): dict(value)
                        for key, value in loaded.items()
                        if isinstance(value, dict)
                    }
            except (json.JSONDecodeError, TypeError):
                payload = {}
        if selection is None:
            payload.pop(model_key, None)
        else:
            from row_bot.providers.reasoning import ReasoningSelection

            validated = ReasoningSelection.from_json(selection)
            if validated.is_default:
                payload.pop(model_key, None)
            else:
                payload[model_key] = validated.to_json()
        conn.execute(
            "UPDATE thread_meta SET reasoning_selections_json = ? WHERE thread_id = ?",
            (json.dumps(payload, sort_keys=True, separators=(",", ":")), thread_id),
        )
        conn.commit()


def get_thread_skills_override(thread_id: str) -> list[str] | None:
    """Return per-thread skills override as a list of skill names, or None (use global)."""
    _ensure_thread_db()
    conn = sqlite3.connect(DB_PATH)
    row = conn.execute(
        "SELECT COALESCE(skills_override, '') FROM thread_meta WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()
    conn.close()
    if not row or not row[0]:
        return None
    import json
    try:
        return json.loads(row[0])
    except (json.JSONDecodeError, TypeError):
        return None


def get_thread_composer_context(thread_id: str) -> dict:
    """Return the bounded thread fields needed by the conversation composer."""

    _ensure_thread_db()
    with open_to_write() as conn:
        row = conn.execute(
            "SELECT COALESCE(skills_override, ''), COALESCE(agent_profile_id, ''), "
            "COALESCE(agent_profile_slug, ''), client_revision "
            "FROM thread_meta WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
    if row is None:
        raise ValueError("conversation_missing")
    override = None
    if row[0]:
        try:
            value = json.loads(row[0])
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise ValueError
            override = list(dict.fromkeys(item.strip() for item in value if item.strip()))
        except (json.JSONDecodeError, TypeError, ValueError):
            override = None
    return {
        "skills_override": override,
        "agent_profile_id": str(row[1] or ""),
        "agent_profile_slug": str(row[2] or ""),
        "client_revision": int(row[3] or 0),
    }


def get_thread_apps_off(thread_id: str) -> list[str]:
    """The apps (item ids) switched off in one chat; unknown or unreadable means none."""
    _ensure_thread_db()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        row = conn.execute("SELECT apps_off_json FROM thread_meta WHERE thread_id = ?", (thread_id,)).fetchone()
    try:
        value = json.loads(row[0]) if row and row[0] else []
    except (json.JSONDecodeError, TypeError):
        return []
    return [item for item in value if isinstance(item, str)][:256] if isinstance(value, list) else []


def set_thread_app(thread_id: str, item_id: str, on: bool) -> int:
    """Switch one app on or off for one chat; returns the chat's new client revision."""
    _ensure_thread_db()
    with closing(open_to_write(timeout=30)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT apps_off_json, client_revision FROM thread_meta WHERE thread_id = ?",
                           (thread_id,)).fetchone()
        if row is None:
            raise ValueError("conversation_missing")
        try:
            off = [item for item in json.loads(row[0] or "[]") if isinstance(item, str)]
        except (json.JSONDecodeError, TypeError):
            off = []
        off = [item for item in off if item != item_id] + ([] if on else [item_id])
        conn.execute("UPDATE thread_meta SET apps_off_json = ?, client_revision = client_revision + 1 "
                     "WHERE thread_id = ?", (json.dumps(off[-256:]), thread_id))
        return int(row[1] or 0) + 1


def set_thread_skills_override(thread_id: str, skill_names: list[str] | None) -> None:
    """Set or clear the per-thread skills override. Pass None to revert to global."""
    _ensure_thread_db()
    import json
    value = json.dumps(skill_names) if skill_names is not None else ""
    with open_to_write(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE thread_meta SET skills_override = ?, "
            "client_revision = client_revision + 1 WHERE thread_id = ?",
            (value, thread_id),
        )
        conn.commit()


@_publishes_live("conversations")
def bump_thread_client_revision(thread_id: str) -> int:
    """Advance and return the client revision for an external thread-state write."""

    _ensure_thread_db()
    with open_to_write(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        result = conn.execute(
            "UPDATE thread_meta SET client_revision = client_revision + 1 WHERE thread_id = ?",
            (thread_id,),
        )
        if result.rowcount != 1:
            raise ValueError("conversation_missing")
        row = conn.execute(
            "SELECT client_revision FROM thread_meta WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
        conn.commit()
    return int(row[0])


SUMMARY_STATE_SCHEMA_VERSION = 1
CONTEXT_USAGE_SCHEMA_VERSION = 2
_CONTEXT_USAGE_SAVE_LOCK = threading.Lock()
CONTEXT_COMPACTED_COPY = (
    "Context compacted — Older conversation was summarized so this chat can continue. "
    "Recent messages were preserved."
)
CONTEXT_COMPACTION_FAILED_COPY = (
    "Context compaction failed. Retry, choose a larger-context model, or adjust the context setting."
)


def _message_content_for_digest(message) -> object:
    # A reply folded while it is checked is the same reply before, during and after: a summary of it stays good.
    from row_bot.turn_context import reply_content

    content = reply_content(message)
    if isinstance(content, (str, int, float, bool)) or content is None:
        return content
    if isinstance(content, (list, dict)):
        return content
    return str(content)


# Digests of message prefixes already hashed, by the message objects themselves (F30). One model call
# validates its summary several times over the same loaded messages, and a turn's later calls reuse them:
# each prefix is hashed once while it is loaded, not on every check. The memo only points at the messages:
# every turn loads the chat anew, so keeping them kept one more whole chat in memory per turn.
_DIGEST_MEMO: "OrderedDict[tuple, tuple[str, tuple, tuple]]" = OrderedDict()
_DIGEST_MEMO_MAX = 64
_DIGEST_MEMO_LOCK = threading.Lock()


def _content_size(message) -> int:
    content = getattr(message, "content", "")
    return len(content) if isinstance(content, (str, list)) else -1


def context_boundary_digest(messages: list, boundary_message_count: int, mode: str) -> str:
    """Hash the canonical mode-specific raw prefix represented by a summary."""
    count = max(0, min(int(boundary_message_count or 0), len(messages)))
    prefix = tuple(messages[:count])
    if not prefix:
        return _context_boundary_digest(prefix, mode)
    key = (mode, count, id(prefix[0]), id(prefix[-1]))
    sizes = tuple(map(_content_size, prefix))
    with _DIGEST_MEMO_LOCK:
        known = _DIGEST_MEMO.get(key)
        if known is not None and known[2] == sizes and all(
                seen() is message for seen, message in zip(known[1], prefix)):
            _DIGEST_MEMO.move_to_end(key)
            return known[0]
    digest = _context_boundary_digest(prefix, mode)
    try:
        seen = tuple(map(weakref.ref, prefix))
    except TypeError:  # Not a message object: hashed every time.
        return digest
    with _DIGEST_MEMO_LOCK:
        for gone in [key for key, entry in _DIGEST_MEMO.items() if entry[1][0]() is None]:
            del _DIGEST_MEMO[gone]
        _DIGEST_MEMO[key] = (digest, seen, sizes)
        while len(_DIGEST_MEMO) > _DIGEST_MEMO_MAX:
            _DIGEST_MEMO.popitem(last=False)
    return digest


def _context_boundary_digest(prefix: tuple, mode: str) -> str:
    canonical: list[dict] = []
    for message in prefix:
        role = str(getattr(message, "type", "") or "")
        if mode == "chat_only" and role == "system":
            continue
        item: dict[str, object] = {"role": role}
        if mode == "chat_only" and role == "tool":
            item["tool_name"] = str(getattr(message, "name", "") or "tool")
            item["tool_call_id"] = str(getattr(message, "tool_call_id", "") or "")
        else:
            item["content"] = _message_content_for_digest(message)
            if role == "ai":
                item["tool_calls"] = list(getattr(message, "tool_calls", None) or [])
            elif role == "tool":
                item["tool_name"] = str(getattr(message, "name", "") or "")
                item["tool_call_id"] = str(getattr(message, "tool_call_id", "") or "")
        canonical.append(item)
    encoded = json.dumps(
        canonical,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _latest_checkpoint_revision_conn(conn: sqlite3.Connection, thread_id: str) -> str:
    try:
        row = conn.execute(
            "SELECT checkpoint_id FROM checkpoints "
            "WHERE thread_id = ? AND COALESCE(checkpoint_ns, '') = '' "
            "ORDER BY rowid DESC LIMIT 1",
            (thread_id,),
        ).fetchone()
        return str(row[0] or "") if row else ""
    except sqlite3.OperationalError:
        return ""


def _checkpoint_messages_conn(conn: sqlite3.Connection, thread_id: str, revision: str) -> list | None:
    """The messages of one parent-thread checkpoint, or None when it can't be read."""
    try:
        row = conn.execute(
            "SELECT type, checkpoint FROM checkpoints "
            "WHERE thread_id = ? AND COALESCE(checkpoint_ns, '') = '' AND checkpoint_id = ?",
            (thread_id, revision),
        ).fetchone()
        checkpoint = checkpointer.serde.loads_typed((row[0], row[1])) if row else None
    except Exception:
        logger.debug("Checkpoint of thread %s could not be read", str(thread_id)[:8], exc_info=True)
        return None
    messages = checkpoint.get("channel_values", {}).get("messages") if isinstance(checkpoint, dict) else None
    return list(messages) if isinstance(messages, list) else None


def _only_grew_toward(before: list, after: list, toward: list) -> bool:
    """Whether *after* holds *before* plus only the messages *toward* has next (by their content)."""

    def same_start(left: list, right: list, count: int) -> bool:
        # Not memoized: these one-off checkpoint copies are hashed once.
        return _context_boundary_digest(tuple(left[:count]), "agent") == _context_boundary_digest(
            tuple(right[:count]), "agent")

    return (
        len(before) <= len(after) <= len(toward)
        and same_start(before, after, len(before))
        and same_start(after, toward, len(after))
    )


def save_summary_state_cas(
    thread_id: str,
    state: dict,
    *,
    expected_revision: str,
    messages: list | None = None,
) -> bool:
    """Persist validated rolling-summary state if the checkpoint is unchanged.

    *messages* is the conversation the summary was prepared from, as the compacting turn holds it.
    The turn writes its own checkpoints in the background (LangGraph's default durability), so one
    can land while it compacts: a newer checkpoint holding the expected one plus only messages that
    *messages* has next is the same conversation, and the state is saved against it. Any other
    change (another turn's message, an edit, a removal) still refuses.
    """
    if _thread_write_blocked(thread_id):
        return False
    _ensure_thread_db()
    payload = dict(state or {})
    if int(payload.get("schema_version") or 0) != SUMMARY_STATE_SCHEMA_VERSION:
        return False
    summary = str(payload.get("summary") or "").strip()
    mode = str(payload.get("mode") or "")
    boundary_count = int(payload.get("boundary_message_count") or 0)
    boundary_digest = str(payload.get("boundary_digest") or "")
    if not summary or mode not in {"agent", "chat_only"} or boundary_count <= 0 or len(boundary_digest) != 64:
        return False
    expected = str(expected_revision or "")
    column = _SUMMARY_STATE_COLUMNS[mode]
    with open_to_write(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        current_revision = _latest_checkpoint_revision_conn(conn, thread_id)
        if current_revision != expected:
            before = _checkpoint_messages_conn(conn, thread_id, expected) if messages is not None else None
            after = _checkpoint_messages_conn(conn, thread_id, current_revision) if before is not None else None
            if after is None or not _only_grew_toward(before, after, list(messages)):
                conn.rollback()
                return False
            payload["source_revision"] = current_revision
        existing_state = _summary_state_slot(conn, thread_id, mode) or {}
        if str(existing_state.get("source_revision") or "") in {expected, current_revision}:
            conn.rollback()
            return False
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        conn.execute(
            f"UPDATE thread_meta SET {column} = ?, summary = ?, summary_msg_count = ? "
            "WHERE thread_id = ?",
            (encoded, summary, boundary_count, thread_id),
        )
        conn.commit()
    return True


# Each mode keeps its own summary (F28): switching between Agent and Chat Only no longer discards
# the other's. Rows from before kept one summary, for either mode, in summary_state_json.
_SUMMARY_STATE_COLUMNS = {"agent": "summary_state_json", "chat_only": "chat_only_summary_state_json"}


def _summary_state_slot(conn: sqlite3.Connection, thread_id: str, mode: str) -> dict | None:
    """The raw summary state saved for *mode* (unvalidated), or None."""
    row = conn.execute(
        "SELECT COALESCE(summary_state_json, ''), COALESCE(chat_only_summary_state_json, '') "
        "FROM thread_meta WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()
    if not row:
        return None
    agent_slot, chat_slot = row
    candidates = [agent_slot] if mode == "agent" else [chat_slot or agent_slot]
    for raw in candidates:
        if not raw:
            continue
        try:
            state = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return None
        if isinstance(state, dict) and str(state.get("mode") or "") == mode:
            return state
    return None


def load_validated_summary_state(
    thread_id: str,
    mode: str,
    *,
    messages: list | None = None,
) -> dict | None:
    """Load summary state only when its schema, mode, range, and digest validate."""
    if not thread_id or mode not in {"agent", "chat_only"}:
        return None
    _ensure_thread_db()
    with closing(open_to_write()) as conn, conn:
        state = _summary_state_slot(conn, thread_id, mode)
    if not isinstance(state, dict):
        return None
    source_messages = list(messages) if messages is not None else get_latest_checkpoint_messages(thread_id)
    return _valid_summary_state(state, mode, source_messages)


def _valid_summary_state(state: dict | None, mode: str, messages: list) -> dict | None:
    """*state* when its schema, mode and summary are sound and it summarizes *messages*' own prefix."""
    if not isinstance(state, dict):
        return None
    if int(state.get("schema_version") or 0) != SUMMARY_STATE_SCHEMA_VERSION:
        return None
    if str(state.get("mode") or "") != mode or not str(state.get("summary") or "").strip():
        return None
    count = int(state.get("boundary_message_count") or 0)
    if count <= 0 or count > len(messages):
        return None
    expected = context_boundary_digest(messages, count, mode)
    if expected != str(state.get("boundary_digest") or ""):
        return None
    return state


def summary_text_digest(state: dict | None) -> str:
    """The digest of a summary's text, or "" without one: what a prepared summary builds on (B6)."""
    summary = str((state or {}).get("summary") or "").strip()
    return hashlib.sha256(summary.encode("utf-8")).hexdigest() if summary else ""


def _prepared_slots(conn: sqlite3.Connection, thread_id: str) -> dict | None:
    row = conn.execute(
        "SELECT COALESCE(prepared_summary_json, '') FROM thread_meta WHERE thread_id = ?", (thread_id,),
    ).fetchone()
    if not row:
        return None
    try:
        slots = json.loads(row[0]) if row[0] else {}
    except (TypeError, json.JSONDecodeError):
        slots = {}
    return slots if isinstance(slots, dict) else {}


def load_prepared_summary(thread_id: str, mode: str) -> dict | None:
    """The summary prepared ahead for *mode* (unvalidated: the caller checks it still fits), or None."""
    if not thread_id or mode not in _SUMMARY_STATE_COLUMNS:
        return None
    _ensure_thread_db()
    with closing(open_to_write()) as conn, conn:
        slot = (_prepared_slots(conn, thread_id) or {}).get(mode)
    return slot if isinstance(slot, dict) else None


def save_prepared_summary_cas(thread_id: str, state: dict, *, messages: list) -> bool:
    """Keep a summary prepared ahead, only while the summary in force is still the one it builds on.

    *state* names that summary by ``base_summary_digest`` ("" when none was in force); *messages* is
    the conversation it was prepared from, against which the summary in force is validated.
    """
    mode = str((state or {}).get("mode") or "")
    if not thread_id or mode not in _SUMMARY_STATE_COLUMNS or _thread_write_blocked(thread_id):
        return False
    if _valid_summary_state(state, mode, list(messages)) is None:
        return False
    _ensure_thread_db()
    with open_to_write(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        slots = _prepared_slots(conn, thread_id)
        in_force = _valid_summary_state(_summary_state_slot(conn, thread_id, mode), mode, list(messages))
        if slots is None or summary_text_digest(in_force) != str(state.get("base_summary_digest") or ""):
            conn.rollback()
            return False
        slots[mode] = dict(state)
        conn.execute(
            "UPDATE thread_meta SET prepared_summary_json = ? WHERE thread_id = ?",
            (json.dumps(slots, sort_keys=True, ensure_ascii=False), thread_id),
        )
        conn.commit()
    return True


def clear_prepared_summary(thread_id: str, mode: str) -> None:
    """Drop the summary prepared ahead for *mode* (used, or no longer valid)."""
    if not thread_id or mode not in _SUMMARY_STATE_COLUMNS or _thread_write_blocked(thread_id):
        return
    _ensure_thread_db()
    with open_to_write(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        slots = _prepared_slots(conn, thread_id)
        if not slots or mode not in slots:
            conn.rollback()
            return
        slots.pop(mode, None)
        conn.execute(
            "UPDATE thread_meta SET prepared_summary_json = ? WHERE thread_id = ?",
            (json.dumps(slots, sort_keys=True, ensure_ascii=False) if slots else "", thread_id),
        )
        conn.commit()


def load_history_hygiene(thread_id: str) -> dict | None:
    """The thread's persisted tool-output clearing marks (see history_hygiene), or None."""
    if not thread_id:
        return None
    _ensure_thread_db()
    with closing(open_to_write()) as conn, conn:
        row = conn.execute(
            "SELECT COALESCE(history_hygiene_json, '') FROM thread_meta WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
    if not row or not row[0]:
        return None
    try:
        state = json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return None
    return state if isinstance(state, dict) else None


def save_history_hygiene(thread_id: str, state: dict) -> bool:
    """Persist the thread's tool-output clearing marks; False when there is no thread row."""
    if not thread_id or _thread_write_blocked(thread_id):
        return False
    _ensure_thread_db()
    encoded = json.dumps(dict(state or {}), sort_keys=True, ensure_ascii=False)
    with closing(open_to_write(timeout=30)) as conn, conn:
        updated = conn.execute(
            "UPDATE thread_meta SET history_hygiene_json = ? WHERE thread_id = ?",
            (encoded, thread_id),
        ).rowcount
    return bool(updated)


def load_media_tools(thread_id: str) -> frozenset[str] | None:
    """The media tools this thread has called, or None when that was never recorded (or no thread row)."""
    if not thread_id:
        return None
    _ensure_thread_db()
    with closing(open_to_write()) as conn, conn:
        row = conn.execute("SELECT media_tools_json FROM thread_meta WHERE thread_id = ?", (thread_id,)).fetchone()
    if not row or not row[0]:
        return None
    try:
        names = json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return None
    return frozenset(str(name) for name in names) if isinstance(names, list) else None


def save_media_tools(thread_id: str, names: Iterable[str]) -> bool:
    """Record the media tools this thread has called; False when there is no thread row."""
    if not thread_id or _thread_write_blocked(thread_id):
        return False
    _ensure_thread_db()
    with closing(open_to_write(timeout=30)) as conn, conn:
        updated = conn.execute("UPDATE thread_meta SET media_tools_json = ? WHERE thread_id = ?",
                               (json.dumps(sorted(set(names))), thread_id)).rowcount
    return bool(updated)


def load_products(thread_id: str) -> dict[str, dict]:
    """The products read in this thread, by id (product_reader); {} when none or no thread row."""
    if not thread_id:
        return {}
    _ensure_thread_db()
    with closing(open_to_write()) as conn, conn:
        row = conn.execute("SELECT products_json FROM thread_meta WHERE thread_id = ?", (thread_id,)).fetchone()
    try:
        products = json.loads(row[0]) if row and row[0] else {}
    except (TypeError, json.JSONDecodeError):
        return {}
    return products if isinstance(products, dict) else {}


def save_products(thread_id: str, products: dict[str, dict]) -> bool:
    """Keep the products read in this thread; False when there is no thread row or it may not be written."""
    if not thread_id or _thread_write_blocked(thread_id):
        return False
    _ensure_thread_db()
    with closing(open_to_write(timeout=30)) as conn, conn:
        updated = conn.execute("UPDATE thread_meta SET products_json = ? WHERE thread_id = ?",
                               (json.dumps(products, ensure_ascii=False), thread_id)).rowcount
    return bool(updated)


def load_compaction_failure(thread_id: str, mode: str) -> dict | None:
    """The marker of the compaction that last failed in this thread and mode, or None."""
    if not thread_id or mode not in _SUMMARY_STATE_COLUMNS:
        return None
    _ensure_thread_db()
    with closing(open_to_write()) as conn, conn:
        row = conn.execute(
            "SELECT COALESCE(compaction_failure_json, '') FROM thread_meta WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
    if not row or not row[0]:
        return None
    try:
        markers = json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return None
    marker = markers.get(mode) if isinstance(markers, dict) else None
    return marker if isinstance(marker, dict) else None


def save_compaction_failure(thread_id: str, mode: str, marker: dict | None) -> bool:
    """Record (or with None, clear) a mode's failed compaction; False when there is no thread row."""
    if not thread_id or mode not in _SUMMARY_STATE_COLUMNS or _thread_write_blocked(thread_id):
        return False
    _ensure_thread_db()
    with closing(open_to_write(timeout=30)) as conn, conn:
        row = conn.execute(
            "SELECT COALESCE(compaction_failure_json, '') FROM thread_meta WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
        if not row:
            return False
        try:
            markers = json.loads(row[0]) if row[0] else {}
        except (TypeError, json.JSONDecodeError):
            markers = {}
        if not isinstance(markers, dict):
            markers = {}
        if marker:
            markers[mode] = dict(marker)
        else:
            markers.pop(mode, None)
        conn.execute(
            "UPDATE thread_meta SET compaction_failure_json = ? WHERE thread_id = ?",
            (json.dumps(markers, sort_keys=True, ensure_ascii=False) if markers else "", thread_id),
        )
    return True


def save_context_usage(thread_id: str, usage: dict) -> None:
    """Persist a settled display snapshot; it is never request authority."""
    if not thread_id or _thread_write_blocked(thread_id):
        return
    _ensure_thread_db()
    payload = dict(usage or {})
    payload.setdefault("schema_version", CONTEXT_USAGE_SCHEMA_VERSION)
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    with open_to_write() as conn:
        conn.execute(
            "UPDATE thread_meta SET context_usage_json = ? WHERE thread_id = ?",
            (encoded, thread_id),
        )
        conn.commit()


def save_context_usage_cas(thread_id: str, usage: dict) -> bool:
    """Persist a settled snapshot only if it represents the current messages."""
    if not thread_id:
        return False
    payload = dict(usage or {})
    if (
        int(payload.get("schema_version") or 0) != CONTEXT_USAGE_SCHEMA_VERSION
        or str(payload.get("snapshot_kind") or "") != "settled"
    ):
        return False
    mode = str(payload.get("mode") or "")
    expected_digest = str(payload.get("checkpoint_message_digest") or "")
    if mode not in {"agent", "chat_only"} or len(expected_digest) != 64:
        return False
    with _CONTEXT_USAGE_SAVE_LOCK:
        current_messages = get_latest_checkpoint_messages(thread_id)
        current_digest = context_boundary_digest(current_messages, len(current_messages), mode)
        if current_digest != expected_digest:
            return False
        save_context_usage(thread_id, payload)
    return True


def load_context_usage(
    thread_id: str,
    *,
    expected: dict | None = None,
    allow_stale: bool = False,
) -> dict | None:
    """Load an identity-compatible snapshot and classify semantic freshness."""
    if not thread_id:
        return None
    _ensure_thread_db()
    with open_to_write() as conn:
        row = conn.execute(
            "SELECT COALESCE(context_usage_json, '') FROM thread_meta WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
    if not row or not row[0]:
        return None
    try:
        usage = json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(usage, dict):
        return None
    schema_version = int(usage.get("schema_version") or 0)
    if schema_version not in {1, CONTEXT_USAGE_SCHEMA_VERSION}:
        return None
    for key, value in dict(expected or {}).items():
        if value is not None and usage.get(key) != value:
            return None
    if schema_version == CONTEXT_USAGE_SCHEMA_VERSION:
        if str(usage.get("snapshot_kind") or "") != "settled":
            return None
        mode = str(usage.get("mode") or "")
        saved_digest = str(usage.get("checkpoint_message_digest") or "")
        if mode not in {"agent", "chat_only"} or len(saved_digest) != 64:
            return None
        current_messages = get_latest_checkpoint_messages(thread_id)
        current_digest = context_boundary_digest(current_messages, len(current_messages), mode)
        freshness = "current" if current_digest == saved_digest else "stale"
    else:
        saved_revision = str(usage.get("checkpoint_revision") or "")
        current_revision = get_latest_checkpoint_revision(thread_id)
        freshness = "current" if saved_revision and saved_revision == current_revision else "stale"
    if freshness == "stale" and not allow_stale:
        return None
    if allow_stale:
        usage = {**usage, "snapshot_freshness": freshness}
    return usage


def clear_context_usage(thread_id: str) -> None:
    if not thread_id:
        return
    _ensure_thread_db()
    with open_to_write() as conn:
        conn.execute(
            "UPDATE thread_meta SET context_usage_json = '' WHERE thread_id = ?",
            (thread_id,),
        )
        conn.commit()


def append_thread_event(
    thread_id: str,
    event_type: str,
    event_key: str,
    *,
    after_message_id: str = "",
    after_message_count: int = 0,
    source_revision: str = "",
    boundary_digest_prefix: str = "",
    display_copy: str = "",
) -> dict:
    """Append one bounded presentation-only context event idempotently."""
    if _thread_write_blocked(thread_id):
        return {}
    if event_type not in {"context_compacted", "context_compaction_failed"}:
        raise ValueError("unsupported thread event type")
    display_copy = str(display_copy or "").strip() or (
        CONTEXT_COMPACTED_COPY
        if event_type == "context_compacted"
        else CONTEXT_COMPACTION_FAILED_COPY
    )
    payload = {
        "schema_version": 1,
        "display_copy": display_copy,
        "severity": "info" if event_type == "context_compacted" else "warning",
        "icon": "compress" if event_type == "context_compacted" else "warning",
        "boundary_digest_prefix": str(boundary_digest_prefix or "")[:16],
        "channel_delivery": {"state": "pending", "channel": "", "platform_refs": []},
    }
    created_at = datetime.now().isoformat()
    _ensure_thread_db()
    with open_to_write() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO thread_events "
            "(thread_id, event_type, event_key, payload_json, after_message_id, "
            "after_message_count, source_revision, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                thread_id,
                event_type,
                str(event_key)[:240],
                json.dumps(payload, sort_keys=True, ensure_ascii=False),
                str(after_message_id or "")[:240],
                max(0, int(after_message_count or 0)),
                str(source_revision or "")[:240],
                created_at,
            ),
        )
        row = conn.execute(
            "SELECT id, thread_id, event_type, event_key, payload_json, after_message_id, "
            "after_message_count, source_revision, created_at FROM thread_events WHERE event_key = ?",
            (str(event_key)[:240],),
        ).fetchone()
        conn.commit()
    return _thread_event_row(row) if row else {}


def _thread_event_row(row) -> dict:
    payload: dict = {}
    try:
        parsed = json.loads(row[4] or "{}")
        payload = parsed if isinstance(parsed, dict) else {}
    except (TypeError, json.JSONDecodeError):
        pass
    return {
        "id": int(row[0]),
        "thread_id": str(row[1]),
        "event_type": str(row[2]),
        "event_key": str(row[3]),
        "payload": payload,
        "after_message_id": str(row[5] or ""),
        "after_message_count": int(row[6] or 0),
        "source_revision": str(row[7] or ""),
        "created_at": str(row[8] or ""),
    }


def claim_thread_event_delivery(event_id: int, channel: str) -> dict | None:
    """Atomically claim a context notice so reconnects cannot resend it."""
    _ensure_thread_db()
    with open_to_write(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT payload_json FROM thread_events WHERE id = ?",
            (int(event_id),),
        ).fetchone()
        if not row:
            conn.rollback()
            return None
        try:
            payload = json.loads(row[0] or "{}")
        except (TypeError, json.JSONDecodeError):
            payload = {}
        delivery = dict(payload.get("channel_delivery") or {})
        if str(delivery.get("state") or "pending") != "pending":
            conn.rollback()
            return None
        delivery.update({"state": "claimed", "channel": str(channel or "channel"), "platform_refs": []})
        payload["channel_delivery"] = delivery
        conn.execute(
            "UPDATE thread_events SET payload_json = ? WHERE id = ?",
            (json.dumps(payload, sort_keys=True, ensure_ascii=False), int(event_id)),
        )
        conn.commit()
    return payload


def complete_thread_event_delivery(
    event_id: int,
    *,
    platform_refs: list[str] | None = None,
    error: str = "",
) -> None:
    _ensure_thread_db()
    with open_to_write(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT payload_json FROM thread_events WHERE id = ?",
            (int(event_id),),
        ).fetchone()
        if not row:
            conn.rollback()
            return
        try:
            payload = json.loads(row[0] or "{}")
        except (TypeError, json.JSONDecodeError):
            payload = {}
        delivery = dict(payload.get("channel_delivery") or {})
        delivery["state"] = "failed" if error else "delivered"
        delivery["platform_refs"] = [str(ref)[:240] for ref in list(platform_refs or [])[:8]]
        if error:
            delivery["error"] = str(error)[:240]
        payload["channel_delivery"] = delivery
        conn.execute(
            "UPDATE thread_events SET payload_json = ? WHERE id = ?",
            (json.dumps(payload, sort_keys=True, ensure_ascii=False), int(event_id)),
        )
        conn.commit()


def copy_validated_summary_state(source_thread_id: str, target_thread_id: str) -> bool:
    """Copy each mode's valid summary for an identical checkpoint and clear usage cache."""
    source_messages = get_latest_checkpoint_messages(source_thread_id)
    states = {
        mode: load_validated_summary_state(source_thread_id, mode, messages=source_messages)
        for mode in ("agent", "chat_only")
    }
    shown = states["agent"] or states["chat_only"]
    _ensure_thread_db()
    with open_to_write() as conn:
        conn.execute(
            "UPDATE thread_meta SET summary_state_json = ?, chat_only_summary_state_json = ?, summary = ?, "
            "summary_msg_count = ?, context_usage_json = '' WHERE thread_id = ?",
            (
                json.dumps(states["agent"], sort_keys=True, ensure_ascii=False) if states["agent"] else "",
                json.dumps(states["chat_only"], sort_keys=True, ensure_ascii=False) if states["chat_only"] else "",
                str((shown or {}).get("summary") or ""),
                int((shown or {}).get("boundary_message_count") or 0),
                target_thread_id,
            ),
        )
        conn.commit()
    if not shown:
        return False
    return all(
        load_validated_summary_state(target_thread_id, mode)
        for mode, state in states.items()
        if state
    )


class _ManagedSqliteConnection:
    """The checkpointer's connection, opened on its first use rather than at import.

    Every save drops an older copy of the whole chat, and overwriting that copy too would write twice as much (68 MB
    a step for a 34 MB chat). ``FAST`` overwrites only within the pages a save writes anyway; the rest is overwritten
    once a chat is deleted (``thread_cleanup.overwrite_deleted_chats``).

    The thread database is set up first (WAL included, B175), so importing ``row_bot.threads`` creates and
    opens nothing in the data folder.
    """

    def __init__(self, path: str) -> None:
        self._path = path
        self._conn: sqlite3.Connection | None = None
        self._closed = False
        self._opening = threading.Lock()

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            with self._opening:
                if self._closed:
                    raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
                if self._conn is None:
                    if self._path == DB_PATH:
                        _ensure_thread_db(raise_on_error=False)
                    pathlib.Path(self._path).parent.mkdir(parents=True, exist_ok=True)
                    opened = sqlite3.connect(self._path, check_same_thread=False)
                    opened.execute("PRAGMA secure_delete=FAST")
                    self._conn = opened
        return self._conn

    def __getattr__(self, name: str):
        return getattr(self._connection(), name)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._conn is not None:
            self._conn.close()
        gc.collect()


def _checkpoint_config_thread_id(config: dict | None) -> str:
    configurable = (config or {}).get("configurable", {})
    return str(configurable.get("thread_id") or "")


def _drop_usage_attribution(checkpoint: object) -> None:
    """Take ChatGPT's per-item usage out of replies saved before ``token_usage_to_keep``, so a long chat
    shrinks the next time it is used. Nothing reads it."""
    values = checkpoint.get("channel_values") if isinstance(checkpoint, dict) else None
    messages = values.get("messages") if isinstance(values, dict) else None
    for message in messages if isinstance(messages, list) else ():
        usage = (getattr(message, "response_metadata", None) or {}).get("token_usage")
        if isinstance(usage, dict):
            usage.pop("attribution", None)


class _DeletionAwareSqliteSaver(SqliteSaver):
    """Block checkpoint writes while the deletion service owns a thread id."""

    def put(self, config, checkpoint, metadata, new_versions):
        thread_id = _checkpoint_config_thread_id(config)
        with checkpoint_mutation(thread_id):
            if _thread_write_blocked(thread_id):
                return config
            _drop_usage_attribution(checkpoint)
            written = super().put(config, checkpoint, metadata, new_versions)
            self._drop_superseded(written)
            return written

    def _drop_superseded(self, config) -> None:
        """Delete this chat's oldest checkpoints (and their writes) beyond the newest few (I32).

        Two at most per save: one save adds one, so the count holds, and a backlog from before
        (hundreds of 34 MB rows) shrinks a step at a time instead of holding the write lock (I29)."""
        configurable = config.get("configurable", {})
        key = (str(configurable.get("thread_id") or ""), str(configurable.get("checkpoint_ns") or ""))
        with self.cursor() as cur:
            superseded = [(*key, row[0]) for row in cur.execute(
                "SELECT checkpoint_id FROM checkpoints WHERE thread_id = ? AND checkpoint_ns = ? "
                "AND checkpoint_id < (SELECT checkpoint_id FROM checkpoints WHERE thread_id = ? "
                "AND checkpoint_ns = ? ORDER BY checkpoint_id DESC LIMIT 1 OFFSET ?) "
                "ORDER BY checkpoint_id LIMIT 2",
                (*key, *key, CHECKPOINTS_KEPT - 1),
            ).fetchall()]
            for table in ("checkpoints", "writes"):
                cur.executemany(
                    f"DELETE FROM {table} WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?",
                    superseded,
                )

    def put_writes(self, config, writes, task_id, task_path="") -> None:
        if _thread_write_blocked(_checkpoint_config_thread_id(config)):
            return
        super().put_writes(config, writes, task_id, task_path)
        self._drop_late_writes(config)

    def _drop_late_writes(self, config) -> None:
        """Delete the writes just saved when their checkpoint is already gone as superseded.

        LangGraph saves a step's writes on other threads, so on a busy computer they can come after
        ``_drop_superseded``. Writes that come before their own checkpoint are for a newer one, and stay."""
        configurable = config.get("configurable", {})
        key = (str(configurable.get("thread_id") or ""), str(configurable.get("checkpoint_ns") or ""))
        own = (*key, str(configurable.get("checkpoint_id") or ""))
        with self.cursor(transaction=False) as cur:
            late = cur.execute(
                "SELECT ? < (SELECT checkpoint_id FROM checkpoints WHERE thread_id = ? AND checkpoint_ns = ? "
                "ORDER BY checkpoint_id DESC LIMIT 1 OFFSET ?) AND NOT EXISTS (SELECT 1 FROM checkpoints "
                "WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?)",
                (own[2], *key, CHECKPOINTS_KEPT - 1, *own),
            ).fetchone()[0]
        if late:
            with self.cursor() as cur:
                cur.execute("DELETE FROM writes WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?", own)

    async def aput(self, config, checkpoint, metadata, new_versions):
        if _thread_write_blocked(_checkpoint_config_thread_id(config)):
            return config
        return await super().aput(config, checkpoint, metadata, new_versions)

    async def aput_writes(self, config, writes, task_id, task_path="") -> None:
        if _thread_write_blocked(_checkpoint_config_thread_id(config)):
            return
        await super().aput_writes(config, writes, task_id, task_path)


conn = _ManagedSqliteConnection(DB_PATH)
checkpointer = _DeletionAwareSqliteSaver(conn)


def _version_to_int(value) -> int:
    try:
        if isinstance(value, int):
            return value
        text = str(value or "")
        return int(text.split(".", 1)[0]) if text else 0
    except (TypeError, ValueError):
        return 0


def _normalize_checkpoint_version(value):
    if isinstance(value, int):
        return f"{value:032}.0000000000000000"
    if isinstance(value, str) and value.isdigit():
        return f"{int(value):032}.0000000000000000"
    return value


def _normalize_checkpoint_versions(checkpoint: dict | None) -> tuple[dict | None, bool]:
    if not isinstance(checkpoint, dict):
        return checkpoint, False
    changed = False
    normalized = dict(checkpoint)
    versions = dict(normalized.get("channel_versions") or {})
    normalized_versions = {}
    for key, value in versions.items():
        next_value = _normalize_checkpoint_version(value)
        changed = changed or next_value != value
        normalized_versions[key] = next_value
    normalized["channel_versions"] = normalized_versions

    versions_seen = {}
    for node, seen in dict(normalized.get("versions_seen") or {}).items():
        if not isinstance(seen, dict):
            versions_seen[node] = seen
            continue
        next_seen = {}
        for key, value in seen.items():
            next_value = _normalize_checkpoint_version(value)
            changed = changed or next_value != value
            next_seen[key] = next_value
        versions_seen[node] = next_seen
    normalized["versions_seen"] = versions_seen
    return normalized, changed


def repair_thread_checkpoint_versions(thread_id: str) -> bool:
    """Append a normalized checkpoint if the latest one has legacy int versions."""
    if not thread_id:
        return False
    try:
        from langgraph.checkpoint.base import empty_checkpoint

        config = {"configurable": {"thread_id": str(thread_id), "checkpoint_ns": ""}}
        checkpoint_tuple = checkpointer.get_tuple(config)
        checkpoint = getattr(checkpoint_tuple, "checkpoint", None) if checkpoint_tuple else None
        normalized, changed = _normalize_checkpoint_versions(checkpoint)
        if not changed or not isinstance(normalized, dict):
            return False
        next_checkpoint = empty_checkpoint()
        next_checkpoint["channel_values"] = dict(normalized.get("channel_values", {}))
        next_checkpoint["channel_versions"] = dict(normalized.get("channel_versions", {}))
        next_checkpoint["versions_seen"] = dict(normalized.get("versions_seen", {}))
        next_checkpoint["pending_sends"] = list(normalized.get("pending_sends", []))
        put_config = getattr(checkpoint_tuple, "config", None) or config
        put_config.setdefault("configurable", {})
        put_config["configurable"].setdefault("thread_id", str(thread_id))
        put_config["configurable"].setdefault("checkpoint_ns", "")
        metadata = dict(getattr(checkpoint_tuple, "metadata", None) or {})
        metadata["source"] = metadata.get("source") or "checkpoint_repair"
        metadata["writes"] = metadata.get("writes") or {}
        checkpointer.put(put_config, next_checkpoint, metadata, {})
        logger.info("Repaired checkpoint channel version types for thread %s", str(thread_id)[:8])
        return True
    except Exception:
        logger.warning("Failed to repair checkpoint channel versions for thread %s", thread_id, exc_info=True)
        return False


def get_latest_checkpoint_messages(thread_id: str) -> list:
    """Return raw LangGraph messages for a thread without building the agent graph."""
    if not thread_id:
        return []
    started = time.perf_counter()
    config = {"configurable": {"thread_id": str(thread_id), "checkpoint_ns": ""}}
    try:
        checkpoint_tuple = checkpointer.get_tuple(config)
        checkpoint = getattr(checkpoint_tuple, "checkpoint", None) if checkpoint_tuple else None
        channel_values = checkpoint.get("channel_values", {}) if isinstance(checkpoint, dict) else {}
        messages = channel_values.get("messages", [])
        if isinstance(messages, list):
            logger.debug(
                "perf: checkpoint messages read in %.3fs thread=%s count=%d",
                time.perf_counter() - started,
                str(thread_id)[:8],
                len(messages),
            )
            return list(messages)
    except Exception:
        logger.debug("Failed to read checkpoint messages for thread %s", thread_id, exc_info=True)
    logger.debug(
        "perf: checkpoint messages read in %.3fs thread=%s count=0",
        time.perf_counter() - started,
        str(thread_id)[:8],
    )
    return []


def waiting_interrupts(thread_id: str) -> list[dict]:
    """The questions the thread's paused turn waits on, each with its ``__interrupt_id``, read from its latest
    checkpoint without building the agent graph."""
    from langgraph._internal._constants import INTERRUPT

    if not thread_id:
        return []
    saved = checkpointer.get_tuple({"configurable": {"thread_id": str(thread_id), "checkpoint_ns": ""}})
    waiting = []
    for _task, channel, value in (saved.pending_writes or ()) if saved else ():
        for asked in (value if isinstance(value, (list, tuple)) else [value]) if channel == INTERRUPT else ():
            said = getattr(asked, "value", None)
            waiting.append({**(said if isinstance(said, dict) else {"description": str(said)}),
                            "__interrupt_id": str(getattr(asked, "id", "") or "")})
    return waiting


def paused_at_a_question(thread_id: str) -> bool:
    """Whether the thread's latest checkpoint is a turn paused at a question (an approval, or Row-Bot's own).

    The answer resumes that very checkpoint: a message written on top of it would leave the question, and
    the results of the calls beside it, on an older checkpoint the resume never reads (R15).
    """
    from langgraph._internal._constants import INTERRUPT

    if not thread_id:
        return False
    saved = checkpointer.get_tuple({"configurable": {"thread_id": str(thread_id), "checkpoint_ns": ""}})
    return bool(saved) and any(write[1] == INTERRUPT for write in saved.pending_writes or ())


def get_latest_checkpoint_revision(thread_id: str) -> str:
    """Return a stable identity for the latest parent-thread checkpoint."""

    if not thread_id:
        return ""
    if hasattr(checkpointer, "cursor"):
        with checkpointer.cursor(transaction=False) as cursor:
            row = cursor.execute("SELECT checkpoint_id FROM checkpoints WHERE thread_id=? AND checkpoint_ns='' ORDER BY checkpoint_id DESC LIMIT 1", (str(thread_id),)).fetchone()
            return str(row[0]) if row else ""
    config = {"configurable": {"thread_id": str(thread_id), "checkpoint_ns": ""}}
    try:
        checkpoint_tuple = checkpointer.get_tuple(config)
        if not checkpoint_tuple:
            return ""
        tuple_config = getattr(checkpoint_tuple, "config", None) or {}
        configurable = (
            tuple_config.get("configurable", {})
            if isinstance(tuple_config, dict)
            else {}
        )
        checkpoint_id = str(configurable.get("checkpoint_id") or "").strip()
        if checkpoint_id:
            return checkpoint_id
        checkpoint = getattr(checkpoint_tuple, "checkpoint", None)
        if isinstance(checkpoint, dict):
            fallback_id = str(checkpoint.get("id") or "").strip()
            if fallback_id:
                return fallback_id
            message_version = (checkpoint.get("channel_versions") or {}).get(
                "messages"
            )
            if message_version is not None:
                return str(message_version)
    except Exception:
        logger.debug(
            "Failed to read checkpoint revision for thread %s",
            thread_id,
            exc_info=True,
        )
    return ""


def migrate_checkpoint_message_ids(thread_id: str) -> str:
    """Compare-write missing native IDs once, retaining every existing field/order."""
    from langgraph.checkpoint.base import empty_checkpoint
    with checkpoint_mutation(thread_id):
        with closing(open_to_write()) as connection, connection:
            connection.execute("CREATE TABLE IF NOT EXISTS checkpoint_identity_migrations (thread_id TEXT PRIMARY KEY,checkpoint_revision TEXT NOT NULL,version INTEGER NOT NULL)")
            if connection.execute("SELECT 1 FROM checkpoint_identity_migrations WHERE thread_id=? AND version=1", (thread_id,)).fetchone():
                return get_latest_checkpoint_revision(thread_id)
        config = {"configurable": {"thread_id": str(thread_id), "checkpoint_ns": ""}}
        from row_bot.runtime.checkpoint_reader import open_checkpoint
        normalize_format = False
        try:
            with open_checkpoint(thread_id) as reader:
                if reader is None:
                    return ""
                for _index, _record in reader.records():
                    pass
                revision = reader.revision
            with closing(open_to_write()) as connection, connection:
                connection.execute("INSERT INTO checkpoint_identity_migrations VALUES(?,?,1)", (thread_id, revision))
            return revision
        except ValueError as exc:
            if str(exc) not in {"checkpoint_identity_migration_required", "checkpoint_format_unsupported"}:
                raise
            normalize_format = str(exc) == "checkpoint_format_unsupported"
        saved = checkpointer.get_tuple(config)
        if not saved:
            return ""
        messages = saved.checkpoint.get("channel_values", {}).get("messages", [])
        missing = [message for message in messages if getattr(message, "type", "") in {"human", "ai", "tool"} and not getattr(message, "id", None)]
        revision = str(saved.config["configurable"]["checkpoint_id"])
        if missing or normalize_format:
            if _thread_write_blocked(thread_id):
                raise ValueError("conversation_deleting")
            replacement = []
            for message in messages:
                if getattr(message, "type", "") in {"human", "ai", "tool"} and not getattr(message, "id", None):
                    message = message.model_copy(update={"id": str(uuid.uuid4())})
                replacement.append(message)
            updated = {**saved.checkpoint, **{key: value for key, value in empty_checkpoint().items() if key in {"id", "ts"}}}
            updated["channel_values"] = {**saved.checkpoint.get("channel_values", {}), "messages": replacement}
            versions = dict(updated.get("channel_versions", {}))
            versions["messages"] = checkpointer.get_next_version(versions.get("messages"), None)
            updated["channel_versions"] = versions
            written = checkpointer.put(saved.config, updated,
                {**(saved.metadata or {}), "row_bot_message_identity_version": 1, "source": "update"},
                {"messages": versions["messages"]})
            revision = str(written["configurable"].get("checkpoint_id") or "")
            if revision != str(updated["id"]):
                raise ValueError("identity_migration_conflict")
        with closing(open_to_write()) as connection, connection:
            connection.execute("CREATE TABLE IF NOT EXISTS checkpoint_identity_migrations (thread_id TEXT PRIMARY KEY,checkpoint_revision TEXT NOT NULL,version INTEGER NOT NULL)")
            connection.execute("INSERT INTO checkpoint_identity_migrations VALUES(?,?,1) ON CONFLICT(thread_id) DO UPDATE SET checkpoint_revision=excluded.checkpoint_revision,version=1",
                               (thread_id, revision))
        return revision


def append_checkpoint_messages(thread_id: str, messages: list, *, retry_text: str = "") -> bool:
    """Append simple chat messages to checkpoint storage without constructing a graph.

    With ``retry_text``, a retry runs in place: the last turn is replaced in the same write when the person's
    last message is that text and it ran no tool (``_retried_turn``); otherwise the messages are appended."""
    with checkpoint_mutation(thread_id):
        return _append_checkpoint_messages_locked(thread_id, messages, retry_text=retry_text)


def answer_open_tool_calls(thread_id: str, reason: str | Callable[[dict], str], then: list | None = None) -> bool:
    """Give the last step's unanswered tool calls their results, then append ``then``.

    A turn that ends early (denied, stopped, failed) can leave a call without
    its result: providers refuse such a history and the transcript shows the
    call as still running (B234). A result the tool produced before the turn
    ended (its step's saved write, never checkpointed because the stream was
    closed) is kept as it is; a call that produced none gets ``reason``, or what it says of that call.
    """
    from langchain_core.messages import ToolMessage

    with checkpoint_mutation(thread_id):
        saved = checkpointer.get_tuple({"configurable": {"thread_id": str(thread_id), "checkpoint_ns": ""}})
        messages = list(saved.checkpoint.get("channel_values", {}).get("messages", []) or []) if saved else []
        step = next((index for index in range(len(messages) - 1, -1, -1)
                     if getattr(messages[index], "tool_calls", None)), None)
        results = []
        # Only a call whose step is still the conversation's end can be paired.
        if step is not None and all(getattr(message, "type", "") == "tool" for message in messages[step + 1:]):
            answered = {message.tool_call_id for message in messages[step + 1:]}
            produced = {item.tool_call_id: item
                        for _task, channel, value in (saved.pending_writes or ()) if channel == "messages"
                        for item in (value if isinstance(value, list) else [value])
                        if isinstance(item, ToolMessage)}
            for call in messages[step].tool_calls:
                if call.get("id") and call["id"] not in answered:
                    results.append(produced.get(call["id"]) or ToolMessage(
                        content=reason(call) if callable(reason) else reason,
                        name=str(call.get("name") or "tool"), tool_call_id=call["id"],
                        id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"row-bot:unanswered:{thread_id}:{call['id']}"))))
        additions = [*results, *(then or [])]
        return _append_checkpoint_messages_locked(thread_id, additions) if additions else True


def replace_admitted_human_content(thread_id: str, message_id: str, content: str, *, expected_revision: str) -> str:
    """Finish attachment preparation on the exact admitted input before dispatch."""
    from langgraph.checkpoint.base import empty_checkpoint
    with checkpoint_mutation(thread_id):
        if _thread_write_blocked(thread_id):
            raise ValueError("conversation_deleting")
        saved = checkpointer.get_tuple({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
        if not saved or str(saved.config["configurable"]["checkpoint_id"]) != expected_revision:
            raise ValueError("checkpoint_revision_conflict")
        messages = list(saved.checkpoint.get("channel_values", {}).get("messages", []))
        matches = [index for index, message in enumerate(messages) if getattr(message, "id", None) == message_id]
        if len(matches) != 1 or getattr(messages[matches[0]], "type", "") != "human":
            raise ValueError("checkpoint_message_identity_conflict")
        messages[matches[0]] = messages[matches[0]].model_copy(update={"content": content})
        updated = {**saved.checkpoint, **{key: value for key, value in empty_checkpoint().items() if key in {"id", "ts"}}}
        updated["channel_values"] = {**saved.checkpoint.get("channel_values", {}), "messages": messages}
        versions = dict(updated.get("channel_versions", {}))
        versions["messages"] = checkpointer.get_next_version(versions.get("messages"), None)
        updated["channel_versions"] = versions
        written = checkpointer.put(saved.config, updated, {**(saved.metadata or {}), "source": "update"}, {"messages": versions["messages"]})
        return str(written["configurable"]["checkpoint_id"])


def put_back_first_answer(thread_id: str) -> tuple[str, str]:
    """A check of a finished job ended without a reply (Stop, an error, Row-Bot closed): the answer it began from is
    the answer again (``final_check``). Returns its message id and its words, ("", "") when there is none to put back:
    also when the person has written since, as that turn's answer isn't this one's. So put it back before a new turn.

    What the last step's tools had already returned stays readable for ``answer_open_tool_calls``."""
    from langgraph.checkpoint.base import empty_checkpoint

    from row_bot import final_check
    with checkpoint_mutation(thread_id):
        if not thread_id or _thread_write_blocked(thread_id):
            return "", ""
        saved = checkpointer.get_tuple({"configurable": {"thread_id": str(thread_id), "checkpoint_ns": ""}})
        messages = list(saved.checkpoint.get("channel_values", {}).get("messages", []) or []) if saved else []
        index = final_check.first_answer_alone(messages)
        if index is None:
            return "", ""
        words = str(messages[index].additional_kwargs[final_check.FINAL_CHECK_KEY])
        messages[index] = final_check.put_back(messages[index])
        updated = {**saved.checkpoint, **{key: value for key, value in empty_checkpoint().items() if key in {"id", "ts"}}}
        updated["channel_values"] = {**saved.checkpoint.get("channel_values", {}), "messages": messages}
        versions = dict(updated.get("channel_versions", {}))
        versions["messages"] = checkpointer.get_next_version(versions.get("messages"), None)
        updated["channel_versions"] = versions
        written = checkpointer.put(saved.config, updated, {**(saved.metadata or {}), "source": "update"},
                                   {"messages": versions["messages"]})
        writes: dict[str, list] = {}
        for task, channel, value in saved.pending_writes or ():
            writes.setdefault(task, []).append((channel, value))
        for task, values in writes.items():
            checkpointer.put_writes(written, values, task)
        return str(messages[index].id or ""), words


def admitted_human_metadata(thread_id: str, message_id: str) -> dict:
    """What the person sent (public text, attachments) with an admitted input.

    The agent graph re-adds the admitted input by id with the prepared text
    (attachment context included); keeping this metadata on it keeps the
    transcript showing what the person wrote plus file chips (B111), and a
    server-started follow-up showing its note instead of its prompt.
    """
    if not thread_id or not message_id:
        return {}
    saved = checkpointer.get_tuple({"configurable": {"thread_id": str(thread_id), "checkpoint_ns": ""}})
    if not saved:
        return {}
    for message in saved.checkpoint.get("channel_values", {}).get("messages", []) or []:
        if getattr(message, "id", None) == message_id and getattr(message, "type", "") == "human":
            extra = getattr(message, "additional_kwargs", None) or {}
            # Which reply button or Video panel button sent it (F3, C1): Learning reads the turn from this copy, and
            # without it a tap would read as the person correcting the reply before it. A product card's Buy press
            # (J7) is read from it by the browser tool while the turn runs.
            kept = {key: copy.deepcopy(extra[key])
                    for key in ("platform_public_content", "platform_attachments", "platform_note", "voice_still",
                                "tapped_choice", "video_panel", "buy_press")
                    if key in extra}
            # A message from another conversation keeps where it came from (5.3.1 C), one typed in an editor
            # which editor (E4); a run's line, the
            # messages other conversations left for that run; and what was kept out of the person's message, which
            # the chat shows as a chip and a line under it (V17, R9).
            ui = extra.get("row_bot_ui")
            if isinstance(ui, dict):
                kept_ui = {key: copy.deepcopy(ui[key]) for key in ("linked_from", "held", "kept_out", "from_editor")
                           if isinstance(ui.get(key), (dict, list))}
                if kept_ui:
                    kept["row_bot_ui"] = kept_ui
            return kept
    return {}


def _append_checkpoint_messages_locked(thread_id: str, messages: list, *, retry_text: str = "") -> bool:
    if not thread_id or not messages or _thread_write_blocked(thread_id):
        return False
    try:
        from langgraph.checkpoint.base import empty_checkpoint

        config = {"configurable": {"thread_id": str(thread_id), "checkpoint_ns": ""}}
        checkpoint_tuple = checkpointer.get_tuple(config)
        parent_config = getattr(checkpoint_tuple, "config", None) if checkpoint_tuple else None
        checkpoint = getattr(checkpoint_tuple, "checkpoint", None) if checkpoint_tuple else None
        checkpoint, _changed = _normalize_checkpoint_versions(checkpoint)
        channel_values = dict(checkpoint.get("channel_values", {})) if isinstance(checkpoint, dict) else {}
        existing = channel_values.get("messages", [])
        if not isinstance(existing, list):
            existing = []
        retried = _retried_turn(existing, retry_text) if retry_text else None
        replaced: list = []
        if retried is not None:
            replaced = existing[retried:]
            existing = existing[:retried]
        elif retry_text:
            # A retry sent as a new message (a step of the turn already ran) is still a retry: Learning hears it
            # on the reply it was pressed on, and the words sent again are never judged as new ones (FL9).
            replaced = _after_last_person_message(existing)
            messages = [message.model_copy(update={"additional_kwargs": {
                **(getattr(message, "additional_kwargs", None) or {}), RETRIED_KEY: True}})
                if getattr(message, "type", "") == "human" else message for message in messages]
        by_id = {str(message.id): message for message in existing if getattr(message, "id", None)}
        accepted = []
        for message in messages:
            if getattr(message, "type", "") in {"human", "ai", "tool"} and not getattr(message, "id", None):
                message = message.model_copy(update={"id": str(uuid.uuid4())})
            identity = str(getattr(message, "id", "") or "")
            if identity and identity in by_id:
                if message != by_id[identity]:
                    raise ValueError("checkpoint_message_identity_conflict")
                continue
            accepted.append(message)
        if not accepted:
            return True
        messages = accepted
        channel_values["messages"] = [*existing, *messages]

        next_checkpoint = empty_checkpoint()
        next_checkpoint["channel_values"] = channel_values
        channel_versions = dict(checkpoint.get("channel_versions", {})) if isinstance(checkpoint, dict) else {}
        current_version = channel_versions.get("messages")
        next_version = checkpointer.get_next_version(current_version, None)
        channel_versions["messages"] = next_version
        next_checkpoint["channel_versions"] = channel_versions
        next_checkpoint["versions_seen"] = dict(checkpoint.get("versions_seen", {})) if isinstance(checkpoint, dict) else {}

        put_config = parent_config or config
        put_config.setdefault("configurable", {})
        put_config["configurable"].setdefault("thread_id", str(thread_id))
        put_config["configurable"].setdefault("checkpoint_ns", "")
        checkpointer.put(
            put_config,
            next_checkpoint,
            {"source": "retry" if retried is not None else "chat_only", "step": _version_to_int(next_version),
             "writes": {"messages": len(messages)}},
            {"messages": next_version},
        )
        logger.debug("Appended %d checkpoint message(s) for thread %s", len(messages), str(thread_id)[:8])
        if replaced:
            # Learning (preview): Retry is an implicit signal on the reply it replaced (off: one check).
            from row_bot import learning

            learning.note_retry(str(thread_id), replaced)
        return True
    except Exception:
        logger.warning("Failed to append checkpoint messages for thread %s", thread_id, exc_info=True)
        return False


def remove_latest_checkpoint_ai_message(thread_id: str, expected_text: str) -> bool:
    """Remove the provisional assistant/tool suffix of the latest user turn.

    Durable orchestration uses this before appending its acknowledgement. The
    exact-content check on the latest AI answer prevents an older or concurrent
    turn from being removed. Removing the whole suffix also keeps tool-call
    drafts and raw Agent tool output out of the final parent transcript.
    """

    if not thread_id or not str(expected_text or "").strip():
        return False
    try:
        from langgraph.checkpoint.base import empty_checkpoint

        config = {"configurable": {"thread_id": str(thread_id), "checkpoint_ns": ""}}
        checkpoint_tuple = checkpointer.get_tuple(config)
        parent_config = getattr(checkpoint_tuple, "config", None) if checkpoint_tuple else None
        checkpoint = getattr(checkpoint_tuple, "checkpoint", None) if checkpoint_tuple else None
        checkpoint, _changed = _normalize_checkpoint_versions(checkpoint)
        channel_values = dict(checkpoint.get("channel_values", {})) if isinstance(checkpoint, dict) else {}
        existing = channel_values.get("messages", [])
        if not isinstance(existing, list):
            return False
        remove_index = -1
        for index in range(len(existing) - 1, -1, -1):
            message = existing[index]
            if str(getattr(message, "type", "") or "") != "ai":
                continue
            content = getattr(message, "content", "")
            if isinstance(content, list):
                content = "\n".join(
                    str(item.get("text") or item.get("content") or "")
                    if isinstance(item, dict)
                    else str(item)
                    for item in content
                )
            actual_text = str(content or "").strip()
            expected = str(expected_text or "").strip()
            if not actual_text:
                continue
            if actual_text != expected and not expected.endswith(actual_text):
                return False
            remove_index = index
            break
        if remove_index < 0:
            return False
        from row_bot.turn_context import is_person_message, is_turn_context_message

        latest_human_index = -1
        for index in range(remove_index - 1, -1, -1):
            if is_person_message(existing[index]):
                latest_human_index = index
                break
        if latest_human_index < 0:
            return False
        # The turn's context (row_bot.turn_context) is what the model was told for this turn: it
        # stays with the person's message.
        kept = [
            *existing[: latest_human_index + 1],
            *(message for message in existing[latest_human_index + 1:] if is_turn_context_message(message)),
        ]
        removed_count = len(existing) - len(kept)
        channel_values["messages"] = kept

        next_checkpoint = empty_checkpoint()
        next_checkpoint["channel_values"] = channel_values
        channel_versions = dict(checkpoint.get("channel_versions", {})) if isinstance(checkpoint, dict) else {}
        current_version = channel_versions.get("messages")
        next_version = checkpointer.get_next_version(current_version, None)
        channel_versions["messages"] = next_version
        next_checkpoint["channel_versions"] = channel_versions
        next_checkpoint["versions_seen"] = dict(checkpoint.get("versions_seen", {})) if isinstance(checkpoint, dict) else {}
        next_checkpoint["pending_sends"] = list(checkpoint.get("pending_sends", [])) if isinstance(checkpoint, dict) else []

        put_config = parent_config or config
        put_config.setdefault("configurable", {})
        put_config["configurable"].setdefault("thread_id", str(thread_id))
        put_config["configurable"].setdefault("checkpoint_ns", "")
        checkpointer.put(
            put_config,
            next_checkpoint,
            {
                "source": "orchestration_suspend",
                "step": _version_to_int(next_version),
                "writes": {"messages": -removed_count},
            },
            {"messages": next_version},
        )
        return True
    except Exception:
        logger.warning(
            "Failed to remove provisional orchestration answer for thread %s",
            thread_id,
            exc_info=True,
        )
        return False


def _message_text(message) -> str:
    """What the person wrote: an admitted message keeps it beside the prepared text (attachment context)."""
    public = (getattr(message, "additional_kwargs", None) or {}).get("platform_public_content")
    content = public if isinstance(public, str) else getattr(message, "content", "")
    if isinstance(content, list):
        content = "\n".join(
            str(item.get("text") or "") if isinstance(item, dict) else str(item)
            for item in content
            if not isinstance(item, dict) or item.get("type", "text") == "text"
        )
    return str(content or "").strip()


#: A person's message sent again by Retry as a new message (a step of the turn had already run): their words
#: were judged when they first sent them (FL9).
RETRIED_KEY = "retried"


def _after_last_person_message(existing: list) -> list:
    from row_bot.turn_context import is_person_message

    human = next((index for index in range(len(existing) - 1, -1, -1) if is_person_message(existing[index])), None)
    return existing[human + 1:] if human is not None else []


def _retried_turn(existing: list, text: str) -> int | None:
    """Where the turn a retry replaces starts: the person's last message, when it is ``text`` and nothing after
    it called a tool. A step that already ran stays on record (the person can check what changed, the model
    knows it ran), so that retry is sent as a new message instead."""
    from row_bot.turn_context import is_person_message

    # The turn's context (row_bot.turn_context) follows the person's message and goes with the turn.
    human = next((index for index in range(len(existing) - 1, -1, -1)
                  if is_person_message(existing[index])), None)
    if human is None or not text.strip() or _message_text(existing[human]) != text.strip():
        return None
    if any(getattr(message, "type", "") == "tool" or getattr(message, "tool_calls", None)
           for message in existing[human + 1:]):
        return None
    return human


# ── Forks (B5): Edit and resend, Fork from here ─────────────────────────────


class ForkError(ValueError):
    """Why a conversation can't be forked at a message, as a client error code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ForkedConversation:
    conversation_id: str
    # How many of the source's checkpoint messages the fork holds.
    message_count: int
    # Edit and resend: the edited message's files, copied into the fork for the message that replaces it.
    draft_attachments: tuple[dict, ...] = ()


# A person's own message may carry only this note; any other was sent by Row-Bot or another conversation.
_PERSON_NOTES = frozenset({"page", "surface", "keep_going"})
_ATTACHMENT_ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_SAVED_OUTPUT = re.compile(r"out_[0-9a-f]{16}")


def fork_conversation(source_id: str, *, at_message_id: str, include_message: bool,
                      thread_id: str | None = None) -> ForkedConversation:
    """Copy a conversation up to one of its messages into a new conversation. The source is never written.

    ``include_message`` False (Edit and resend): *at_message_id* is a message the person sent, and the fork
    holds everything before it; its turn context goes with it. True (Fork from here): it is a reply, and the
    fork holds its whole turn, tool results included, up to the person's next message. A cut never falls
    between a tool call and its result.

    The fork keeps the source's model, profile, skills, apps, approval level (as the source runs it) and
    incognito, shares its code folder and design, and keeps each summary still valid for what it holds, the
    history-hygiene marks anchored in it and the files its messages name (copied under its own id). Memory
    extraction starts at its end, so copied messages are never extracted twice, and what was said incognito
    stays unread. Goals, waits, links and helpers stay with the source.
    """
    source = str(source_id or "").strip()
    message_id = str(at_message_id or "").strip()
    if not source or not message_id:
        raise ForkError("invalid_command")
    _ensure_thread_db()
    with checkpoint_mutation(source):
        if _thread_write_blocked(source):
            raise ForkError("not_found")
        with closing(sqlite3.connect(DB_PATH)) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM thread_meta WHERE thread_id = ?", (source,)).fetchone()
        if row is None or str(row["deleted_at"] or ""):
            raise ForkError("not_found")
        messages = get_latest_checkpoint_messages(source)
        cut = _fork_cut(messages, message_id, include_message)
        new_id = str(thread_id or uuid.uuid4())
        if new_id == source or _thread_exists(new_id):
            raise ForkError("invalid_command")
        try:
            forked = _write_fork(source, new_id, dict(row), messages, cut, message_id,
                                 edited=None if include_message else messages[cut])
        except Exception:
            from row_bot.thread_cleanup import _clear_in_memory_state, _purge_owned_state

            _purge_owned_state(new_id)
            _clear_in_memory_state(new_id)
            raise
        _learning_chat_forked(source, new_id)
    logger.info("Forked conversation %s into %s at message %d of %d", source[:8], new_id[:8], cut, len(messages))
    return forked


def _learning_chat_forked(source: str, fork: str) -> None:
    """A fork of a chat left out of Learning is left out too: every request in it carries the copied messages.
    Only when Learning has a store (otherwise one path check); never raises into the fork."""
    try:
        from row_bot import learning
        if not learning.store_exists():
            return
        from row_bot.learning.store import LearningStore

        store = LearningStore()
        if store.is_chat_opted_out(source):
            store.set_chat_opt_out(fork, True)
    except Exception:
        logger.debug("Learning could not carry a chat's opt-out to its fork", exc_info=True)


def _fork_cut(messages: list, message_id: str, include_message: bool) -> int:
    """How many of *messages* a fork at *message_id* keeps."""
    from row_bot.turn_context import is_person_message

    index = next((position for position, message in enumerate(messages)
                  if str(getattr(message, "id", "") or "") == message_id), None)
    if index is None:
        raise ForkError("not_found")
    message = messages[index]
    if include_message:
        if getattr(message, "type", "") != "ai":
            raise ForkError("invalid_command")
        # The turn ends just before the person's next message (a turn context follows that message).
        cut = next((later for later in range(index + 1, len(messages)) if is_person_message(messages[later])),
                   len(messages))
    else:
        note = (getattr(message, "additional_kwargs", None) or {}).get("platform_note")
        from row_bot.goals import words_in_first_prompt  # A chat from before 5.6 noted Keep going's as Row-Bot's.

        persons = not note or note in _PERSON_NOTES or bool(words_in_first_prompt(message.content))
        if not is_person_message(message) or not persons:
            raise ForkError("invalid_command")
        cut = index
    called = {str(call.get("id")) for message in messages[:cut]
              for call in (getattr(message, "tool_calls", None) or []) if call.get("id")}
    answered = {str(getattr(message, "tool_call_id", "") or "") for message in messages[:cut]
                if getattr(message, "type", "") == "tool"}
    if called - answered:
        # A step still waiting on its result (an approval being asked): that turn hasn't finished.
        raise ForkError("invalid_command")
    return cut


def _write_fork(source: str, new_id: str, meta: dict, messages: list, cut: int, message_id: str, *,
                edited) -> ForkedConversation:
    from row_bot import history_hygiene
    from row_bot.application.attachments import AttachmentError, copy_attachment, inspect_attachment
    from row_bot.conversation_resources import ResourceError, inherit_bindings, list_bindings
    from row_bot.memory_extraction import read_to_end
    from row_bot.tool_outputs import copy_saved_outputs

    create_thread(
        f"{meta.get('name') or 'Untitled'} (fork)", thread_id=new_id,
        thread_type=str(meta.get("thread_type") or ""),
        # As the source runs it: a shared conversation's Auto never becomes Hands-off here.
        approval_mode=_saved_approval_mode(source),
        model_override=str(meta.get("model_override") or ""),
        agent_profile_id=str(meta.get("agent_profile_id") or ""),
        agent_profile_slug=str(meta.get("agent_profile_slug") or ""),
        seed_default_skills=False, incognito=bool(meta.get("incognito")),
        chat_project_id=str(meta.get("chat_project_id") or ""),
    )
    from row_bot.conversation_documents import copy_picks

    copy_picks(source, new_id)
    references: set[str] = set()
    kept = [_with_references(message, source, new_id, references) for message in messages[:cut]]
    draft: list = []
    if edited is not None:
        extra = getattr(edited, "additional_kwargs", None) or {}
        if extra.get("platform_attachments"):
            draft = _with_references_in(extra["platform_attachments"], source, new_id, references)
    for attachment_id in sorted(references):
        try:
            copy_attachment(f"{source}:{attachment_id}", new_id)
        except AttachmentError:
            # Gone from the source too: the fork shows it as the source does.
            logger.debug("Attachment %s of %s was not copied into its fork", attachment_id, source[:8])
    copy_saved_outputs(source, new_id, {handle for message in kept
                                        for handle in _SAVED_OUTPUT.findall(_searchable(message))})
    save_products(new_id, load_products(source))  # The copied replies' product cards.
    if kept and not append_checkpoint_messages(new_id, kept):
        raise RuntimeError("The fork's history could not be saved.")

    summaries: dict[str, dict | None] = {}
    for mode in ("agent", "chat_only"):
        state = load_validated_summary_state(source, mode, messages=messages)
        count = int((state or {}).get("boundary_message_count") or 0)
        valid = (state is not None and count <= len(kept)
                 and context_boundary_digest(kept, count, mode) == str(state.get("boundary_digest") or ""))
        summaries[mode] = {**state, "source_revision": get_latest_checkpoint_revision(new_id)} if valid else None
    # A summary prepared ahead goes with the fork by the same rule, while it still builds on the fork's summary.
    prepared = {
        mode: slot for mode in ("agent", "chat_only")
        if (slot := load_prepared_summary(source, mode)) is not None
        and _valid_summary_state(slot, mode, kept) is not None
        and str(slot.get("base_summary_digest") or "") == summary_text_digest(summaries[mode])
    }
    shown = summaries["agent"] or summaries["chat_only"]
    with closing(open_to_write(timeout=30)) as conn, conn:
        conn.execute(
            "UPDATE thread_meta SET reasoning_selections_json = ?, skills_override = ?, apps_off_json = ?, "
            "client_runtime_mode = ?, incognito_boundary_json = ?, payment_asked_at = ?, google_content_at = ?, "
            "google_accounts = ?, "
            "summary_state_json = ?, "
            "chat_only_summary_state_json = ?, summary = ?, summary_msg_count = ?, context_usage_json = '', "
            "prepared_summary_json = ?, forked_from_id = ?, forked_at_message_id = ? WHERE thread_id = ?",
            (
                str(meta.get("reasoning_selections_json") or ""), str(meta.get("skills_override") or ""),
                str(meta.get("apps_off_json") or ""), str(meta.get("client_runtime_mode") or "agent"),
                # What was said incognito stays unread in the fork: the boundary's message id is kept.
                str(meta.get("incognito_boundary_json") or ""),
                # A fork keeps the payment mark, so Learning records none of the fork either.
                str(meta.get("payment_asked_at") or ""),
                str(meta.get("google_content_at") or ""),  # and the Google mark (A1)
                str(meta.get("google_accounts") or ""),  # with whose data it was (EC-G4)
                *(json.dumps(summaries[mode], sort_keys=True, ensure_ascii=False) if summaries[mode] else ""
                  for mode in ("agent", "chat_only")),
                str((shown or {}).get("summary") or ""), int((shown or {}).get("boundary_message_count") or 0),
                json.dumps(prepared, sort_keys=True, ensure_ascii=False) if prepared else "",
                source, message_id, new_id,
            ),
        )
    marks = history_hygiene.load_marks(source, messages)
    if marks != history_hygiene.Marks():
        # A mark past the cut has no anchor in the fork, so it starts again from nothing.
        history_hygiene.save_marks(new_id, kept, marks)
    parent = list_bindings(source)
    if parent.bindings:
        try:
            # The same code folder and design: no new worktree (the person can bind another).
            inherit_bindings(source, new_id, expected_parent_revision=parent.revision,
                             expected_child_revision=list_bindings(new_id).revision)
        except ResourceError as exc:
            if exc.code != "resource_unavailable":
                raise
            logger.info("Fork %s starts without the source's resources: one is no longer available", new_id[:8])
    read_to_end(new_id)
    attachments: list[dict] = []
    for item in draft:
        try:
            attachments.append(inspect_attachment(str(item.get("attachment_ref") or "")))
        except AttachmentError:
            continue
    return ForkedConversation(new_id, len(kept), tuple(attachments))


def _searchable(message) -> str:
    """A message's content and tool calls as text, to find what it names."""
    return json.dumps([getattr(message, "content", ""), getattr(message, "tool_calls", None) or []],
                      ensure_ascii=False, default=str)


def _with_references_in(value, source: str, new_id: str, found: set[str]):
    """*value* with each of the source's file references (``source:<id>``) naming the fork's copy instead."""
    if isinstance(value, str):
        if source not in value:
            return value
        pattern = re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(source)}:({_ATTACHMENT_ID})")
        found.update(pattern.findall(value))
        return pattern.sub(lambda match: f"{new_id}:{match.group(1)}", value)
    if isinstance(value, list):
        return [_with_references_in(item, source, new_id, found) for item in value]
    if isinstance(value, dict):
        return {key: _with_references_in(item, source, new_id, found) for key, item in value.items()}
    return value


def _with_references(message, source: str, new_id: str, found: set[str]):
    """A copy of *message* for the fork: the same id, its file references re-prefixed."""
    update = {}
    for field in ("content", "additional_kwargs", "artifact"):
        if hasattr(message, field):
            before = getattr(message, field)
            after = _with_references_in(before, source, new_id, found)
            if after != before:
                update[field] = after
    return message.model_copy(update=update) if update else message


def pick_or_create_thread() -> dict:
    """Interactive menu to resume an existing thread or start a new one."""
    threads = _list_threads()
    print("\n=== Row-Bot — Thread Manager ===")
    print("  [0] Start a new conversation")
    for idx, (tid, name, created, updated, *_pick_rest) in enumerate(threads, start=1):
        print(f"  [{idx}] {name}  (last used: {updated[:16]})")
    print()

    while True:
        choice = input("Select a thread number: ").strip()
        if choice == "0":
            thread_id = uuid.uuid4().hex[:12]
            name = input("Give this conversation a name: ").strip() or f"Thread-{thread_id[:6]}"
            _save_thread_meta(thread_id, name, seed_default_skills=True)
            print(f"\nStarted new thread: {name}\n")
            return {"configurable": {"thread_id": thread_id}}
        elif choice.isdigit() and 1 <= int(choice) <= len(threads):
            tid, name, _, _, *_pick_rest2 = threads[int(choice) - 1]
            _save_thread_meta(tid, name)  # bump updated_at
            print(f"\nResuming thread: {name}\n")
            return {"configurable": {"thread_id": tid}}
        else:
            print("Invalid choice, try again.")
