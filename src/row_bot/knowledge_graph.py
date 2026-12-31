"""Personal Knowledge Graph — entity-relation graph with SQLite + NetworkX.

Replaces the flat ``memories`` table with a connected graph of **entities**
(people, places, facts, preferences, events, projects, …) and **relations**
(edges like ``father_of``, ``lives_in``, ``works_on``).

Architecture
~~~~~~~~~~~~
* **SQLite** is the durable store (WAL mode, same ``~/.row-bot/memory.db``).
* **NetworkX** ``MultiDiGraph`` is a process-local mirror refreshed against
  SQLite's source revision when graph traversal is requested.
* **Vector** generations, flat numeric files, serve semantic recall only after safe
  decoding, embedding fingerprint and complete source coverage checks. SQLite
  records pending projection work and atomically selects each generation.

Migration
~~~~~~~~~
On first import the module checks for a legacy ``memories`` table and
migrates every row into an ``entities`` row, preserving IDs, timestamps,
and all content.  The old table is renamed to ``memories_v35_backup`` so
data is never lost.

Public API is consumed by ``memory.py`` (thin backward-compatible wrapper),
``tools/memory_tool.py``, ``memory_extraction.py``, and ``agent.py``.
"""

from __future__ import annotations

import bisect
import errno
import hashlib
import itertools
import json
import os
import pathlib
import re
import shutil
import sqlite3
import time
import uuid
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import threading

import networkx as nx
import numpy as np

from row_bot import kept_copies, memory_origins, memory_traces, sqlite_cleanup
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.log_redaction import memory_logger

logger = memory_logger(__name__)

# Lock protecting the in-memory NetworkX graph.  Multiple threads
# (live saves, extraction timer, dream daemon) mutate the graph
# concurrently.  RLock is used because nested calls exist (e.g.
# _dedup_and_save → save_memory → save_entity → add_relation).
_graph_lock = threading.RLock()

# Legacy compatibility override for callers/tests that explicitly own repair.
# Shipped extraction callers use context-local projection_batch instead.
_skip_reindex = False

# PDF extraction and web scraping can introduce lone UTF-16 surrogates
# (U+D800–U+DFFF) into text.  These are valid in Python str but
# invalid in strict UTF-8, so strict encoders (orjson, file writers) fail on them.
_SURROGATE_RE = re.compile('[\ud800-\udfff]')


def _sanitize_text(s: str) -> str:
    """Strip lone UTF-16 surrogates that are invalid in strict UTF-8."""
    return _SURROGATE_RE.sub('', s) if s else s


def extract_json_block(text: str, bracket: str = "[") -> str | None:
    """Extract the first balanced JSON array or object from *text*.

    Uses bracket-counting instead of greedy regex so nested structures
    (e.g. ``[[1,2],[3,4]]``) are matched correctly and stray brackets
    in surrounding prose are ignored.

    Parameters
    ----------
    text : str
        Raw LLM response that may contain a JSON block.
    bracket : str
        ``'['`` to find an array, ``'{'`` to find an object.

    Returns the matched substring (valid for ``json.loads``) or ``None``.
    """
    open_br = bracket
    close_br = "]" if bracket == "[" else "}"
    start = text.find(open_br)
    if start == -1:
        return None

    depth = 0
    in_string = False
    escape_next = False

    for i in range(start, len(text)):
        ch = text[i]

        if escape_next:
            escape_next = False
            continue

        if ch == "\\":
            if in_string:
                escape_next = True
            continue

        if ch == '"':
            in_string = not in_string
            continue

        if in_string:
            continue

        if ch == open_br:
            depth += 1
        elif ch == close_br:
            depth -= 1
            if depth == 0:
                return text[start : i + 1]

    return None  # unbalanced brackets

# ── Data directory ───────────────────────────────────────────────────────────
# The database is made, migrated and indexed on first use (``_get_conn``), not at import.
_DATA_DIR = get_row_bot_data_dir(create=False)

DB_PATH = str(_DATA_DIR / "memory.db")
_VECTOR_DIR = _DATA_DIR / "memory_vectors"

# Entity types — superset of the old memory categories.  Open string: the
# LLM can use any of these, but we guide it toward the canonical set.
VALID_ENTITY_TYPES = {
    "person", "preference", "fact", "event", "place", "project",
    "organisation", "concept", "skill", "media", "self_knowledge",
}

# Keep backward compat alias
VALID_CATEGORIES = VALID_ENTITY_TYPES

# Controlled vocabulary of allowed relation types.
# Any relation created with a type NOT in this set will be logged as a
# warning (but still accepted to avoid breaking existing data).
# Dream inference uses this to reject vague types.
VALID_RELATION_TYPES = {
    # Family / social
    "knows", "friend_of", "colleague_of", "boss_of", "mentor_of",
    "mother_of", "father_of", "sibling_of", "married_to", "child_of",
    "partner_of", "parent_of", "family_member_of", "cousin_of",
    # Location
    "lives_in", "works_at", "located_in", "born_in", "visits",
    "based_in", "headquarters_in",
    # Work / organisational
    "works_on", "manages", "member_of", "part_of", "employed_by",
    "founded", "leads", "reports_to", "manager_of",
    # Preference / interest
    "prefers", "enjoys", "dislikes", "interested_in", "has_hobby",
    # Temporal
    "deadline_for", "scheduled_for", "started_on", "completed_on",
    # Knowledge / skill
    "studies", "proficient_in", "certified_in", "learning",
    "has_skill", "teaches",
    # Media
    "reading", "watching", "recommends", "authored", "listening_to",
    # Work with others / plans
    "works_with", "supports", "evaluates", "prepares_for", "plans", "promotes",
    "competes_with", "includes",
    # General / ownership
    "uses", "created_by", "owns", "has_pet", "pet_of",
    "treats", "attends", "participates_in",
    # Auto-link system types
    "related_to", "associated_with", "has_event",
    # Document extraction types
    "extracted_from", "uploaded",
    "builds_on", "cites", "extends", "contradicts",
}

# Relation labels that say nothing about how two entries relate. Writers
# refuse them (after normalisation); the entity editor explains why.
VAGUE_RELATION_TYPES = frozenset({
    "related_to", "associated_with", "connected_to", "linked_to",
    "has_relation", "involves", "correlates_with",
})

# Aliases map common LLM-produced variants to their canonical form.
# Checked *before* the VALID_RELATION_TYPES warning so normalised types
# never produce a warning.
_RELATION_ALIASES: dict[str, str] = {
    # is_X_of → X_of
    "is_father_of": "father_of",
    "is_mother_of": "mother_of",
    "is_sibling_of": "sibling_of",
    "is_child_of": "child_of",
    "is_parent_of": "parent_of",
    "is_friend_of": "friend_of",
    "is_colleague_of": "colleague_of",
    "is_boss_of": "boss_of",
    "is_mentor_of": "mentor_of",
    "is_member_of": "member_of",
    "is_part_of": "part_of",
    "is_pet_of": "pet_of",
    # Synonym mapping
    "works_for": "employed_by",
    "employed_at": "employed_by",
    "resides_in": "lives_in",
    "living_in": "lives_in",
    "likes": "enjoys",
    "hates": "dislikes",
    "wrote": "authored",
    "reads": "reading",
    "watches": "watching",
    "listens_to": "listening_to",
    "skilled_in": "proficient_in",
    "expert_in": "proficient_in",
    "located_at": "located_in",
    "situated_in": "located_in",
    "managed_by": "reports_to",
    "supervised_by": "reports_to",
    "supervises": "manages",
    "head_of": "leads",
    "leading": "leads",
    "belongs_to": "part_of",
    "affiliated_with": "member_of",
    "lover_of": "partner_of",
    "spouse_of": "married_to",
    "husband_of": "married_to",
    "wife_of": "married_to",
    "visited": "visits",
    "visiting": "visits",
    "made_by": "created_by",
    "participates": "participates_in",
    "attending": "attends",
    "attended": "attends",
    "studying": "studies",
    "studied": "studies",
    "teaching": "teaches",
    "taught": "teaches",
    "owns_pet": "has_pet",
    "interested": "interested_in",
    "hobby": "has_hobby",
    "has_interest": "interested_in",
    # Tense and form variants of the same verb
    "preparing_for": "prepares_for",
    "planning": "plans",
    "planned": "plans",
    "has_visited": "visits",
    "travels_to": "visits",
    "travelled_to": "visits",
    "traveled_to": "visits",
    "supporting": "supports",
    "evaluating": "evaluates",
    "promoting": "promotes",
    "collaborates_with": "works_with",
    "working_with": "works_with",
    "worked_with": "works_with",
    "worked_on": "works_on",
    "working_on": "works_on",
    "uses_tool": "uses",
    "using": "uses",
    "used": "uses",
    # Document extraction types
    "extracted_from": "extracted_from",
    "uploaded": "uploaded",
    "implements": "uses",
    "references": "cites",
}


# Passive or inverse labels: the canonical label reads the other way, so the two ends swap.
# "Atlas written_by Alice" is saved as "Alice authored Atlas".
_INVERSE_RELATION_ALIASES: dict[str, str] = {
    "written_by": "authored",
    "published_by": "authored",
    "authored_by": "authored",
    "founded_by": "founded",
    "created": "created_by",
    "used_by": "uses",
    "owned_by": "owns",
    "employs": "employed_by",
    "has_employee": "employed_by",
    "attended_by": "attends",
    "studied_by": "studies",
    "taught_by": "teaches",
    "led_by": "leads",
}


def canonical_relation(relation_type: str) -> tuple[str, bool]:
    """The canonical label for *relation_type*, and whether its source and target swap to read that way."""
    rt = relation_type.lower().strip().replace(" ", "_").replace("-", "_")
    if rt in _INVERSE_RELATION_ALIASES:
        return _INVERSE_RELATION_ALIASES[rt], True
    return normalize_relation_type(rt), False


def normalize_relation_type(relation_type: str) -> str:
    """Map *relation_type* to its canonical form (for a label that reads the other way, see
    ``canonical_relation``: the ends swap).

    1. Exact match in ``_RELATION_ALIASES`` → return mapped value.
    2. Strip ``is_`` or ``has_`` prefix and check ``VALID_RELATION_TYPES``.
    3. Otherwise return the original (unchanged).
    """
    rt = relation_type.lower().strip().replace(" ", "_").replace("-", "_")
    if rt in _INVERSE_RELATION_ALIASES:
        return _INVERSE_RELATION_ALIASES[rt]
    # 1. Explicit alias
    if rt in _RELATION_ALIASES:
        return _RELATION_ALIASES[rt]
    # Already valid — no change needed
    if rt in VALID_RELATION_TYPES:
        return rt
    # 2. Strip is_ / has_ prefix
    for prefix in ("is_", "has_"):
        if rt.startswith(prefix):
            stripped = rt[len(prefix):]
            if stripped in VALID_RELATION_TYPES:
                return stripped
    return rt





# ═════════════════════════════════════════════════════════════════════════════
# Wiki vault hooks (fire-and-forget — never block graph operations)
# ═════════════════════════════════════════════════════════════════════════════

def _wiki_export_entity(entity: dict) -> None:
    """Best-effort immediate projection; unacknowledged work remains durable."""
    if _skip_reindex or _projection_batch.get() is not None:
        return
    try:
        from row_bot import wiki_vault
        if not wiki_vault.is_enabled():
            return
        conn = _get_conn()
        try:
            item = conn.execute("SELECT revision FROM knowledge_projection_work WHERE entity_id=?",
                                (entity["id"],)).fetchone()
        finally:
            conn.close()
        current = get_entity(entity["id"])
        if current is None:
            return
        result = wiki_vault.export_entity_projection(current)
        if not result.complete:
            return
        if item is not None:
            _ack_wiki_work(entity["id"], item[0])
    except Exception:
        logger.debug("Wiki projection remains pending", exc_info=True)


def _wiki_delete_entity(entity: dict) -> None:
    """Synchronous ownership-aware retirement, with the vault off too: what Row-Bot wrote there is still its to take
    back. Callers can retry failures."""
    from row_bot import wiki_vault
    conn = _get_conn()
    try:
        item = conn.execute("SELECT revision FROM knowledge_projection_work WHERE entity_id=?",
                            (entity["id"],)).fetchone()
    finally:
        conn.close()
    wiki_vault.delete_entity_md(entity, only_if_entity_absent=True)
    if item is not None:
        _ack_wiki_work(entity["id"], item[0])


def _wiki_drop_from_indexes() -> None:
    from row_bot import wiki_vault

    wiki_vault.drop_from_indexes()


def retire_deleted_articles() -> None:
    """Take back the articles of memories deleted while the vault was off or its files couldn't be moved."""
    conn = _get_conn()
    try:
        work = [dict(row) for row in conn.execute("""SELECT * FROM knowledge_projection_work WHERE wiki_pending=1
            AND deleted_type IS NOT NULL AND entity_id NOT IN (SELECT id FROM entities)""")]
    finally:
        conn.close()
    gone = [{"id": item["entity_id"], "entity_type": item["deleted_type"]} for item in work]
    for entity in gone:
        _wiki_delete_entity(entity)
    _wiki_drop_from_indexes()


# ═════════════════════════════════════════════════════════════════════════════
# SQLite schema & connection
# ═════════════════════════════════════════════════════════════════════════════

_ready_lock = threading.RLock()
_ready_for: str | None = None
_readying = threading.local()


def _ensure_db() -> None:
    """Create, migrate and index the memory database once per path, on first use.

    Importing the module opens nothing, so a plain import (a script, a test, a ``--help``) never creates or
    migrates a data folder's database. The set-up's own connections come back through ``_get_conn`` and
    skip this while it runs.
    """
    global _ready_for
    if _ready_for == DB_PATH or getattr(_readying, "busy", False):
        return
    with _ready_lock:
        if _ready_for == DB_PATH:
            return
        _readying.busy = True
        try:
            pathlib.Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
            _init_db()
            if _migrate_from_memories():
                rebuild_fts_index()
            else:
                _ensure_fts_populated()
            _scrub_surrogates()
            _ready_for = DB_PATH
        finally:
            _readying.busy = False


def _get_conn() -> sqlite3.Connection:
    """Return a connection with WAL mode and row-factory enabled."""
    _ensure_db()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA secure_delete=ON")  # A deleted memory's words are overwritten, not left in the file.
    return conn


_FTS_TABLE = "entities_fts"


def _ensure_fts(conn: sqlite3.Connection | None = None) -> bool:
    """Ensure the optional FTS5 lexical index exists."""
    own_conn = conn is None
    conn = conn or _get_conn()
    try:
        conn.execute(f"""
            CREATE VIRTUAL TABLE IF NOT EXISTS {_FTS_TABLE} USING fts5(
                entity_id UNINDEXED,
                subject,
                aliases,
                tags,
                description,
                tokenize = 'unicode61 remove_diacritics 2'
            )
        """)
        if own_conn:
            conn.commit()
        return True
    except sqlite3.OperationalError as exc:
        logger.debug("Memory FTS unavailable: %s", exc)
        return False
    finally:
        if own_conn:
            conn.close()


def _delete_fts_rows(conn: sqlite3.Connection, entity_id: str) -> None:
    rows = conn.execute(
        f"SELECT rowid FROM {_FTS_TABLE} WHERE entity_id = ?",
        (entity_id,),
    ).fetchall()
    for row in rows:
        conn.execute(f"DELETE FROM {_FTS_TABLE} WHERE rowid = ?", (row[0],))


def _upsert_fts_entity(entity: dict) -> None:
    """Compatibility hook: canonical entity triggers publish lexical rows."""


def _delete_fts_entity(entity_id: str) -> None:
    """Compatibility hook: deletion and lexical retirement share a transaction."""


def _clear_fts_index() -> None:
    conn = _get_conn()
    try:
        if not _ensure_fts(conn):
            return
        conn.execute(f"DELETE FROM {_FTS_TABLE}")
        conn.commit()
    except Exception as exc:
        logger.debug("Memory FTS clear skipped: %s", exc)
    finally:
        conn.close()


def _write_fts_rows(conn: sqlite3.Connection) -> None:
    """The search index written anew from the saved memories; each entry has its memory's rowid."""
    conn.execute(f"DELETE FROM {_FTS_TABLE}")
    conn.execute(f"""INSERT INTO {_FTS_TABLE}(rowid,entity_id,subject,aliases,tags,description)
        SELECT rowid,id,subject,aliases,tags,description FROM entities""")


def _fts_rows_match(conn: sqlite3.Connection) -> bool:
    """Whether every search entry has its memory's rowid and words."""
    return not conn.execute("""SELECT EXISTS(
        SELECT 1 FROM entities e LEFT JOIN entities_fts f ON f.rowid=e.rowid
        WHERE f.entity_id IS NOT e.id OR f.subject IS NOT e.subject
            OR f.aliases IS NOT e.aliases OR f.tags IS NOT e.tags
            OR f.description IS NOT e.description
    ) OR (SELECT COUNT(*) FROM entities)!=(SELECT COUNT(*) FROM entities_fts)""").fetchone()[0]


def rebuild_fts_index(*, validate: Callable[[], None] | None = None) -> int:
    """Reconcile lexical rows in one source transaction, or report failure."""
    conn = _get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if validate is not None:
            validate()
        if not _ensure_fts(conn):
            raise KnowledgeProjectionIncomplete("Memory lexical indexing is unavailable")
        _write_fts_rows(conn)
        count = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
        conn.execute("UPDATE knowledge_projection_state SET lexical_error=NULL WHERE singleton=1")
        if validate is not None:
            validate()
        conn.commit()
        return count
    finally:
        conn.close()


def _lexical_projection_current() -> bool:
    """Validate source/lexical correspondence without rewriting current rows."""
    conn = _get_conn()
    try:
        conn.execute("BEGIN")
        if _projection_state(conn)["lexical_error"] is not None:
            return False
        return _fts_rows_match(conn)
    except sqlite3.DatabaseError:
        return False
    finally:
        conn.close()


def _ensure_fts_populated() -> None:
    conn = _get_conn()
    try:
        if not _ensure_fts(conn):
            return
        entity_count = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
        fts_count = conn.execute(f"SELECT COUNT(*) FROM {_FTS_TABLE}").fetchone()[0]
    except Exception as exc:
        logger.debug("Memory FTS population check skipped: %s", exc)
        return
    finally:
        conn.close()

    if entity_count and not fts_count:
        rebuild_fts_index()


def _fts_match_query(query: str) -> str:
    terms = []
    try:
        terms = _keyword_terms(query)
    except NameError:
        terms = [
            term.strip("'-_").lower()
            for term in re.findall(r"[A-Za-z0-9_][A-Za-z0-9_'-]*", query or "")
            if len(term.strip("'-_")) >= 3
        ]
    unique_terms = list(dict.fromkeys(terms))[:8]
    return " OR ".join(f'"{term}"' for term in unique_terms)


def _entities_by_id(entity_ids: list[str]) -> dict[str, dict]:
    """These entities in one read, by id; one that is gone is missing."""
    found: dict[str, dict] = {}
    conn = _get_conn()
    try:
        for start in range(0, len(entity_ids), 500):
            chunk = entity_ids[start:start + 500]
            marks = ",".join("?" * len(chunk))
            found.update((row["id"], dict(row))
                         for row in conn.execute(f"SELECT * FROM entities WHERE id IN ({marks})", chunk))
    finally:
        conn.close()
    return found


def _first_accepted(rows: Iterable[Any], limit: int, entity_id: Callable[[Any], str],
                    accept: Callable[[Any, dict], bool]) -> list[tuple[Any, dict]]:
    """The first *limit* of *rows* (best first) that *accept* takes with their entity, each with that entity.
    Entities are read in blocks that grow, so a few left out cost one read, and thousands not one read each."""
    rows, found, size = iter(rows), [], max(32, limit * 4)
    while len(found) < limit and (block := list(itertools.islice(rows, size))):
        entities = _entities_by_id([entity_id(row) for row in block])
        for row in block:
            entity = entities.get(entity_id(row))
            if entity is not None and accept(row, entity):
                found.append((row, entity))
                if len(found) == limit:
                    break
        size = min(size * 4, 5000)
    return found


def fts_search_entities(query: str, limit: int = 20, *, accept: Callable[[dict], bool] | None = None) -> list[dict]:
    """Return no-touch lexical candidates from the optional FTS5 index: the best *limit* (that *accept* takes,
    when given)."""
    match_query = _fts_match_query(query)
    if not match_query:
        return []

    conn = _get_conn()
    try:
        if not _ensure_fts(conn):
            return []
        rows = conn.execute(
            f"""
            SELECT entity_id, bm25({_FTS_TABLE}, 0.0, 8.0, 5.0, 3.0, 1.0) AS bm25_score
            FROM {_FTS_TABLE}
            WHERE {_FTS_TABLE} MATCH ?
            ORDER BY bm25_score
            LIMIT ?
            """,
            (match_query, limit if accept is None else -1),
        )
        if accept is None:
            found = [(row, get_entity(row["entity_id"])) for row in rows.fetchall()]
        else:
            found = _first_accepted(rows, limit, lambda row: row["entity_id"], lambda _row, entity: accept(entity))
    except sqlite3.OperationalError as exc:
        logger.debug("Memory FTS search skipped: %s", exc)
        return []
    finally:
        conn.close()

    hits: list[dict] = []
    total = max(1, len(found))
    for rank, (row, entity) in enumerate(found):
        if not entity:
            continue
        bm25_norm = 1.0 - (rank / total)
        entity["bm25_raw"] = float(row["bm25_score"] or 0.0)
        entity["bm25_score"] = round(max(0.0, min(1.0, bm25_norm)), 4)
        hits.append(entity)
    return hits


# Canonical SQLite records pending projection work and the one selected vector
# generation. Projection files are immutable, rebuildable derived data.
_projection_lock = threading.RLock()
_PROJECTION_METADATA_BYTES = 32 * 1024 * 1024
_PROJECTION_ENTITY_BYTES = 2 * 1024 * 1024
_PROJECTION_BATCH_BYTES = 8 * 1024 * 1024
# Text version 3 embeds the meaning only (F54). Version 2 also embedded the
# properties JSON; its vectors keep serving search until they are refreshed.
_SEMANTIC_TEXT_VERSION = 3
_READABLE_TEXT_VERSIONS = frozenset({2, _SEMANTIC_TEXT_VERSION})
# A small change is published as a delta over a complete base generation, so
# a save writes its own vectors rather than every segment again. Once the delta
# and the base rows it replaced pass this bound, the next publish is complete.
_DELTA_MIN_ROWS = 256
_DELTA_MAX_ROWS = 2000
_generation_read_state = threading.local()


def _lock_generation_handle(handle, *, exclusive: bool, blocking: bool):
    """Return an unlock callback, or None for a contended nonblocking lease."""
    if os.name != "nt":
        import errno
        import fcntl

        flags = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(handle.fileno(), flags | (0 if blocking else fcntl.LOCK_NB))
        except OSError as exc:
            if not blocking and exc.errno in {errno.EAGAIN, errno.EACCES}:
                return None
            raise
        return lambda: fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    import ctypes
    import msvcrt
    from ctypes import wintypes

    class Overlapped(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                    ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD),
                    ("hEvent", wintypes.HANDLE)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(Overlapped)]
    kernel.LockFileEx.restype = wintypes.BOOL
    kernel.UnlockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.DWORD, ctypes.POINTER(Overlapped)]
    kernel.UnlockFileEx.restype = wintypes.BOOL
    native = msvcrt.get_osfhandle(handle.fileno())
    overlap = Overlapped()
    flags = (2 if exclusive else 0) | (0 if blocking else 1)
    if not kernel.LockFileEx(native, flags, 0, 1, 0, ctypes.byref(overlap)):
        error = ctypes.get_last_error()
        if not blocking and error == 33:  # ERROR_LOCK_VIOLATION
            return None
        raise ctypes.WinError(error)

    def unlock():
        if not kernel.UnlockFileEx(native, 0, 1, 0, ctypes.byref(overlap)):
            raise ctypes.WinError(ctypes.get_last_error())

    return unlock


@contextmanager
def _generation_access(*, exclusive: bool = False, blocking: bool = True):
    """Protect immutable readers/builders across processes; never delete the lock."""
    depth = getattr(_generation_read_state, "depth", 0)
    if depth:
        # A writer cannot retire a generation still used by its own call stack.
        yield not exclusive
        return
    _VECTOR_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = _VECTOR_DIR / ".generation-readers.lock"
    if lock_path.is_symlink():
        raise KnowledgeProjectionIncomplete("Knowledge generation lock requires recovery")
    with lock_path.open("a+b") as handle:
        if os.fstat(handle.fileno()).st_nlink != 1:
            raise KnowledgeProjectionIncomplete("Knowledge generation lock ownership is ambiguous")
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        unlock = _lock_generation_handle(handle, exclusive=exclusive, blocking=blocking)
        if unlock is None:
            yield False
            return
        _generation_read_state.depth = 0 if exclusive else 1
        try:
            yield True
        finally:
            _generation_read_state.depth = depth
            unlock()


@dataclass
class ProjectionBatch:
    """Outcome of one explicitly bounded, context-local projection drain."""

    result: dict[str, object] | None = None
    empty_at_start: bool = False


_projection_batch: ContextVar[ProjectionBatch | None] = ContextVar("knowledge_projection_batch", default=None)


def _has_knowledge() -> bool:
    conn = _get_conn()
    try:
        return conn.execute("SELECT 1 FROM entities LIMIT 1").fetchone() is not None
    finally:
        conn.close()


@contextmanager
def projection_batch(*, max_entities: int = 256, cancelled: Callable[[], bool] | None = None,
                     drain_on_exit: bool = True) -> Iterator[ProjectionBatch]:
    """Coalesce upsert/wiki attempts; source commits and removals remain immediate."""
    if type(max_entities) is not int or not 1 <= max_entities <= 1000:
        raise ValueError("max_entities must be between 1 and 1000")
    if type(drain_on_exit) is not bool:
        raise ValueError("drain_on_exit must be a boolean")
    existing = _projection_batch.get()
    if existing is not None:
        yield existing
        return
    # A fresh profile has no vector index and no knowledge: the batch's dedup then has nothing to compare
    # against, rather than an index to refuse without (B323).
    batch = ProjectionBatch(empty_at_start=not _projection_state()["generation"] and not _has_knowledge())
    token = _projection_batch.set(batch)
    try:
        yield batch
    except BaseException:
        # Source work was admitted transactionally and remains available to retry.
        raise
    else:
        _projection_batch.reset(token)
        token = None
        if drain_on_exit:
            batch.result = repair_projections(max_entities=max_entities, cancelled=cancelled)
    finally:
        if token is not None:
            _projection_batch.reset(token)
        _tell_retry()  # What it queued and didn't add to search itself is added soon.


def _tell_retry() -> None:
    """Search work may wait: ``memory_index_retry`` looks, and adds it to search by itself."""
    from row_bot import memory_index_retry

    memory_index_retry.wake()


class KnowledgeProjectionIncomplete(RuntimeError):
    """Canonical knowledge is saved but a required projection is incomplete."""


class KnowledgeProjectionRaced(KnowledgeProjectionIncomplete):
    """Another save changed knowledge while a projection was built; building again settles it."""


def _initialize_projections(conn: sqlite3.Connection, *, lexical: bool) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_projection_state (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        revision INTEGER NOT NULL DEFAULT 0,
        generation TEXT,
        vector_revision INTEGER NOT NULL DEFAULT -1,
        vector_error TEXT,
        lexical_error TEXT
    )""")
    fresh = conn.execute("INSERT OR IGNORE INTO knowledge_projection_state(singleton) VALUES(1)").rowcount == 1
    conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_vector_generations (
        generation TEXT PRIMARY KEY,
        previous_generation TEXT,
        manifest_hash TEXT,
        retiring INTEGER NOT NULL DEFAULT 0,
        validated_segments INTEGER NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0,
        base_generation TEXT
    )""")
    # A delta generation reads its base's segments; the base is kept while a
    # kept generation uses it. Registries from before deltas gain the column.
    if "base_generation" not in {row[1] for row in conn.execute("PRAGMA table_info(knowledge_vector_generations)")}:
        conn.execute("ALTER TABLE knowledge_vector_generations ADD COLUMN base_generation TEXT")
    conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_projection_work (
        entity_id TEXT PRIMARY KEY,
        revision INTEGER NOT NULL,
        semantic_pending INTEGER NOT NULL DEFAULT 1,
        wiki_pending INTEGER NOT NULL DEFAULT 1,
        deleted_type TEXT,
        deleted_source TEXT
    )""")
    # Initial installed-data admission is inert: no embedding/model/wiki work.
    conn.execute("""INSERT OR IGNORE INTO knowledge_projection_work(entity_id,revision)
        SELECT id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1)
        FROM entities WHERE (SELECT generation FROM knowledge_projection_state WHERE singleton=1) IS NULL""")
    for operation, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
        deleted_type = "OLD.entity_type" if operation == "DELETE" else "NULL"
        deleted_source = "OLD.source" if operation == "DELETE" else "NULL"
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS knowledge_entity_{operation.lower()}
            AFTER {operation} ON entities BEGIN
            UPDATE knowledge_projection_state SET revision=revision+1 WHERE singleton=1;
            INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending,deleted_type,deleted_source)
            VALUES({row}.id,(SELECT revision FROM knowledge_projection_state WHERE singleton=1),1,1,{deleted_type},{deleted_source})
            ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,
                semantic_pending=1,wiki_pending=1,deleted_type=excluded.deleted_type,deleted_source=excluded.deleted_source;
            END""")
        endpoints = (("OLD", "NEW") if operation == "UPDATE" else (row,))
        work = ""
        for endpoint in endpoints:
            for field in ("source_id", "target_id"):
                work += f"""INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending)
                    VALUES({endpoint}.{field},(SELECT revision FROM knowledge_projection_state WHERE singleton=1),0,1)
                    ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,wiki_pending=1;\n"""
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS knowledge_relation_{operation.lower()}
            AFTER {operation} ON relations BEGIN
            UPDATE knowledge_projection_state SET revision=revision+1 WHERE singleton=1;
            {work} END""")
    # Wiki articles are named after their subject: a rename refreshes the
    # articles that link to it.
    conn.execute("""CREATE TRIGGER IF NOT EXISTS knowledge_entity_rename
        AFTER UPDATE OF subject ON entities WHEN OLD.subject IS NOT NEW.subject BEGIN
        UPDATE knowledge_projection_state SET revision=revision+1 WHERE singleton=1;
        INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending)
            SELECT CASE WHEN source_id=NEW.id THEN target_id ELSE source_id END,
                (SELECT revision FROM knowledge_projection_state WHERE singleton=1),0,1
            FROM relations WHERE source_id=NEW.id OR target_id=NEW.id
            ON CONFLICT(entity_id) DO UPDATE SET revision=excluded.revision,wiki_pending=1;
        END""")
    if lexical:
        if fresh:
            conn.execute("DELETE FROM entities_fts")
            conn.execute("""INSERT INTO entities_fts(rowid,entity_id,subject,aliases,tags,description)
                SELECT rowid,id,subject,aliases,tags,description FROM entities""")
        fields = "rowid,entity_id,subject,aliases,tags,description"
        values = "NEW.rowid,NEW.id,NEW.subject,NEW.aliases,NEW.tags,NEW.description"
        for operation in ("INSERT", "UPDATE", "DELETE"):
            deletion = "" if operation == "INSERT" else "DELETE FROM entities_fts WHERE rowid=OLD.rowid;"
            insertion = "" if operation == "DELETE" else f"INSERT INTO entities_fts({fields}) VALUES({values});"
            conn.execute(f"""CREATE TRIGGER IF NOT EXISTS knowledge_fts_{operation.lower()}
                AFTER {operation} ON entities BEGIN
                {deletion}
                {insertion} END""")
    conn.execute("UPDATE knowledge_projection_state SET lexical_error=? WHERE singleton=1",
                 (None if lexical else "fts_unavailable",))


def _projection_state(conn: sqlite3.Connection | None = None) -> dict:
    owned = conn is None
    conn = conn or _get_conn()
    try:
        row = conn.execute("SELECT * FROM knowledge_projection_state WHERE singleton=1").fetchone()
        if row is None:
            raise KnowledgeProjectionIncomplete("Knowledge projection state is unavailable")
        return dict(row)
    finally:
        if owned:
            conn.close()


def _semantic_hash(entity: dict) -> str:
    return hashlib.sha256(_entity_text(entity).encode("utf-8")).hexdigest()


def _legacy_semantic_hash(entity: dict) -> str:
    return hashlib.sha256(_legacy_entity_text(entity).encode("utf-8")).hexdigest()


def _vector_text_state(stored: str | None, entity: dict) -> str | None:
    """How a saved vector's source hash relates to the entity as saved now.

    ``"current"``: embedded from today's text. ``"legacy"``: embedded from the
    text version 2 form (with properties) of this exact row, so it still
    describes the entity and serves search until it is refreshed. ``None``:
    the entity changed since, or there is no vector.
    """
    if stored is None:
        return None
    if stored == _semantic_hash(entity):
        return "current"
    if stored == _legacy_semantic_hash(entity):
        return "legacy"
    return None


def _vector_covers(stored: str | None, entity: dict) -> bool:
    return _vector_text_state(stored, entity) is not None


def _projection_file(directory: pathlib.Path, name: str, limit: int) -> bytes:
    from row_bot.flat_vector_storage import read_at_most

    resolved = (directory / name).resolve(strict=True)
    if resolved.parent != directory.resolve(strict=True):
        raise ValueError("Knowledge projection file escapes generation")
    with resolved.open("rb") as handle:
        value = read_at_most(handle, limit)
    if len(value) > limit:
        raise ValueError("Knowledge projection exceeds publication budget")
    return value


def _generation_directory(generation: object) -> pathlib.Path:
    """The selected-name directory of a registered generation, inside the index owner."""
    if not isinstance(generation, str) or not re.fullmatch(r"[a-f0-9]{32}", generation):
        raise ValueError("No validated knowledge vector generation")
    root = _VECTOR_DIR / "generations"
    directory = root / generation
    if directory.resolve(strict=True).parent != root.resolve(strict=True):
        raise ValueError("Knowledge generation escapes index owner")
    return directory


def _read_generation_segment(directory: pathlib.Path, segment: dict, dimension: int):
    from row_bot.flat_vector_storage import MAX_VECTOR_BYTES, decode_flat_vectors

    if segment.get("owner") is not None:
        # A delta generation's base segments stay in the base's own directory.
        directory = _generation_directory(segment["owner"])
    data = _projection_file(directory, segment["name"], MAX_VECTOR_BYTES)
    if hashlib.sha256(data).hexdigest() != segment["sha256"]:
        raise ValueError("Knowledge vector and metadata publication disagree")
    return decode_flat_vectors(data, expected_dimension=dimension,
                               expected_count=segment["count"], expected_metric="inner_product")


def _write_generation_segment(directory: pathlib.Path, number: int, start: int, vectors: np.ndarray) -> dict:
    """Write one new segment, read it back and return its manifest entry."""
    from row_bot.flat_vector_storage import MAX_VECTOR_BYTES, write_flat_vectors

    name = f"segment-{number:06d}.faiss"
    write_flat_vectors(directory / name, vectors, "inner_product")
    data = _projection_file(directory, name, MAX_VECTOR_BYTES)
    segment = {"name": name, "start": start, "count": len(vectors), "sha256": hashlib.sha256(data).hexdigest()}
    _read_generation_segment(directory, segment, vectors.shape[1])
    return segment


def _validated_generation_manifest(generation: str, directory: pathlib.Path, data: bytes, *,
                                   fingerprint: dict | None, validate_vectors: bool) -> dict:
    """Check one manifest and (optionally) its own segments; a delta's base is not read here."""
    from row_bot.flat_vector_storage import MAX_VECTOR_COUNT

    metadata = json.loads(data)
    if (type(metadata) is not dict or metadata.get("version") not in (1, 2)
            or metadata.get("text_version") not in _READABLE_TEXT_VERSIONS
            or metadata.get("generation") != generation):
        raise ValueError("Knowledge generation metadata is incompatible")
    stored = metadata.get("embedding")
    if type(stored) is not dict or (fingerprint is not None and stored != fingerprint):
        raise ValueError("Knowledge generation embedding fingerprint changed")
    base = metadata.get("base") if metadata["version"] == 2 else None
    base_count = base_segments = 0
    if base is not None:
        if (type(base) is not dict or not isinstance(base.get("generation"), str)
                or not re.fullmatch(r"[a-f0-9]{32}", base["generation"]) or base["generation"] == generation
                or type(base.get("manifest_sha256")) is not str
                or not re.fullmatch(r"[a-f0-9]{64}", base["manifest_sha256"])
                or type(base.get("count")) is not int or not 0 <= base["count"] <= MAX_VECTOR_COUNT
                or type(base.get("segments")) is not int or not 0 <= base["segments"] <= base["count"]):
            raise ValueError("Knowledge generation base is invalid")
        base_count, base_segments = base["count"], base["segments"]
        dead = metadata.get("dead")
        if (type(dead) is not list or any(type(value) is not int or not 0 <= value < base_count for value in dead)
                or dead != sorted(set(dead))):
            raise ValueError("Knowledge generation replaced rows are invalid")
    identifiers, hashes, segments = metadata.get("ids"), metadata.get("source_hashes"), metadata.get("segments")
    if (type(identifiers) is not list or type(hashes) is not list or type(segments) is not list
            or len(identifiers) != len(hashes)
            or any(type(value) is not str or not value for value in identifiers)
            or len(set(identifiers)) != len(identifiers) or identifiers != sorted(identifiers)
            or any(type(value) is not str or not re.fullmatch(r"[a-f0-9]{64}", value) for value in hashes)):
        raise ValueError("Knowledge generation coverage is invalid")
    offset = base_count
    for number, segment in enumerate(segments, start=base_segments):
        # "owner" is only ever added in memory, for a delta's base segments.
        if (type(segment) is not dict or "owner" in segment or segment.get("name") != f"segment-{number:06d}.faiss"
                or type(segment.get("count")) is not int or not 0 < segment["count"] <= 2000
                or type(segment.get("start")) is not int or segment["start"] != offset
                or type(segment.get("sha256")) is not str or not re.fullmatch(r"[a-f0-9]{64}", segment["sha256"])):
            raise ValueError("Knowledge vector segment coverage is invalid")
        if validate_vectors:
            _read_generation_segment(directory, segment, stored.get("dimension"))
        offset += segment["count"]
    if offset - base_count != len(identifiers):
        raise ValueError("Knowledge segment and identity counts disagree")
    return metadata


def _load_vector_generation(state: dict, *, fingerprint: dict | None = None, validate_vectors: bool = True,
                            retiring: bool = False, with_base: bool = True):
    """Validate one generation and return ``(metadata, directory)``.

    A delta generation (manifest version 2 with a ``base``) comes back
    expanded: the base's rows, with ``None`` where it replaced or removed
    them, then its own rows; the base's segments carry their ``owner``.
    ``with_base=False`` returns its own rows and segments only: retirement
    never reads a base, which may already be gone.
    """
    generation = state.get("generation")
    if not isinstance(generation, str) or not re.fullmatch(r"[a-f0-9]{32}", generation):
        raise ValueError("No validated knowledge vector generation")
    root = _VECTOR_DIR / "generations"
    directory = root / (f".retiring-{generation}" if retiring else generation)
    if directory.resolve(strict=True).parent != root.resolve(strict=True):
        raise ValueError("Knowledge generation escapes index owner")
    metadata = _validated_generation_manifest(
        generation, directory, _projection_file(directory, "manifest.json", _PROJECTION_METADATA_BYTES),
        fingerprint=fingerprint, validate_vectors=validate_vectors)
    base = metadata.get("base") if metadata["version"] == 2 else None
    if base is None or not with_base:
        return metadata, directory
    # A base is always complete itself, so a delta reads at most one other generation.
    base_directory = _generation_directory(base["generation"])
    data = _projection_file(base_directory, "manifest.json", _PROJECTION_METADATA_BYTES)
    if hashlib.sha256(data).hexdigest() != base["manifest_sha256"]:
        raise ValueError("Knowledge generation base changed")
    base_metadata = _validated_generation_manifest(base["generation"], base_directory, data,
                                                   fingerprint=metadata["embedding"], validate_vectors=validate_vectors)
    if (base_metadata["version"] == 2 and base_metadata.get("base") is not None
            or len(base_metadata["ids"]) != base["count"] or len(base_metadata["segments"]) != base["segments"]):
        raise ValueError("Knowledge generation base is not complete")
    replaced = set(metadata["dead"])
    ids = [None if position in replaced else value for position, value in enumerate(base_metadata["ids"])]
    hashes = [None if position in replaced else value for position, value in enumerate(base_metadata["source_hashes"])]
    if not set(metadata["ids"]).isdisjoint(value for value in ids if value is not None):
        raise ValueError("Knowledge generation coverage is invalid")
    expanded = dict(metadata)
    expanded["ids"] = ids + metadata["ids"]
    expanded["source_hashes"] = hashes + metadata["source_hashes"]
    expanded["segments"] = [dict(segment, owner=base["generation"]) for segment in base_metadata["segments"]] + metadata["segments"]
    return expanded, directory


def _retirement_protected(conn: sqlite3.Connection) -> tuple[str, str, str, str]:
    """The selected and previous generations, and the base each one reads (if a delta)."""
    selected = _projection_state(conn)["generation"] or ""
    row = conn.execute("SELECT previous_generation,base_generation FROM knowledge_vector_generations WHERE generation=?",
                       (selected,)).fetchone()
    previous = (row[0] if row else None) or ""
    selected_base = (row[1] if row else None) or ""
    row = conn.execute("SELECT base_generation FROM knowledge_vector_generations WHERE generation=?",
                       (previous,)).fetchone()
    previous_base = (row[0] if row else None) or ""
    return selected, previous, selected_base, previous_base


def _retirement_candidates(conn: sqlite3.Connection, limit: int | None = None):
    protected = _retirement_protected(conn)
    suffix = " LIMIT ?" if limit is not None else ""
    params = (*protected, limit) if limit is not None else protected
    return conn.execute("""SELECT * FROM knowledge_vector_generations
        WHERE generation NOT IN (?,?,?,?) ORDER BY attempts,rowid""" + suffix, params)


def _retirement_pending() -> int:
    conn = _get_conn()
    try:
        return conn.execute("""SELECT COUNT(*) FROM knowledge_vector_generations
            WHERE generation NOT IN (?,?,?,?)""", _retirement_protected(conn)).fetchone()[0]
    finally:
        conn.close()


def _retire_vector_generations(*, max_generations: int = 8, cancelled=None) -> dict[str, object]:
    """Bounded retirement of registered obsolete projections, with reader leases.

    Unknown, legacy, modified and malformed bytes stay in place. Retirement
    first captures the whole obsolete directory with an exclusive rename; its
    durable registry record and unchanged manifest support interrupted retries.
    """
    from row_bot.document_jobs import _rename_source_no_replace
    from row_bot.flat_vector_storage import MAX_VECTOR_BYTES

    if type(max_generations) is not int or not 1 <= max_generations <= 32:
        raise ValueError("Generation retirement limit must be between 1 and 32")
    retired, failures, byte_count, file_count = 0, [], 0, 0
    with _generation_access(exclusive=True, blocking=False) as acquired:
        if not acquired:
            return {"retired": 0, "pending": _retirement_pending(), "deferred": "readers_active", "failures": []}
        conn = _get_conn()
        try:
            work = [dict(row) for row in _retirement_candidates(conn, max_generations)]
        finally:
            conn.close()
        for item in work:
            if byte_count >= MAX_VECTOR_BYTES or file_count >= 16:
                break
            generation = item["generation"]
            conn = _get_conn()
            try:
                _cancel_projection(cancelled)
                conn.execute("UPDATE knowledge_vector_generations SET attempts=attempts+1 WHERE generation=?", (generation,))
                _cancel_projection(cancelled)
                conn.commit()
            finally:
                conn.close()
            if not isinstance(generation, str) or not re.fullmatch(r"[a-f0-9]{32}", generation):
                failures.append("unverified_generation")
                continue
            try:
                # Recheck canonical selection before marking retirement. No SQL
                # lock is held while waiting for the process-wide reader lease.
                conn = _get_conn()
                try:
                    _cancel_projection(cancelled)
                    conn.execute("BEGIN IMMEDIATE")
                    if generation in _retirement_protected(conn):
                        continue
                    _cancel_projection(cancelled)
                    conn.execute("UPDATE knowledge_vector_generations SET retiring=MAX(retiring,1) WHERE generation=?", (generation,))
                    _cancel_projection(cancelled)
                    conn.commit()
                finally:
                    conn.close()
                root = (_VECTOR_DIR / "generations").resolve(strict=True)
                original = root / generation
                captured = root / f".retiring-{generation}"
                if (original.is_symlink() or original.is_junction()
                        or captured.is_symlink() or captured.is_junction()):
                    raise ValueError("Generation ownership is ambiguous")
                if original.exists():
                    if captured.exists():
                        raise ValueError("Generation retirement names conflict")
                    if original.resolve(strict=True).parent != root:
                        raise ValueError("Generation retirement escapes its owner")
                directory = original if original.exists() else captured
                if not directory.exists():
                    if item["retiring"] == 3:
                        conn = _get_conn()
                        try:
                            _cancel_projection(cancelled)
                            conn.execute("DELETE FROM knowledge_vector_generations WHERE generation=?", (generation,))
                            _cancel_projection(cancelled)
                            conn.commit()
                        finally:
                            conn.close()
                        retired += 1
                        continue
                    raise ValueError("Registered generation is missing")
                if directory.resolve(strict=True).parent != root:
                    raise ValueError("Generation retirement escapes its owner")
                manifest_path = directory / "manifest.json"
                if item["retiring"] == 3 and not manifest_path.exists():
                    _cancel_projection(cancelled)
                    directory.rmdir()
                    conn = _get_conn()
                    try:
                        _cancel_projection(cancelled)
                        conn.execute("DELETE FROM knowledge_vector_generations WHERE generation=?", (generation,))
                        _cancel_projection(cancelled)
                        conn.commit()
                    finally:
                        conn.close()
                    retired += 1
                    continue
                data = _projection_file(directory, "manifest.json", _PROJECTION_METADATA_BYTES)
                if hashlib.sha256(data).hexdigest() != item["manifest_hash"]:
                    raise ValueError("Modified generation retained")
                # Only its own segments: a delta's base belongs to the base generation.
                metadata, _ = _load_vector_generation({"generation": generation}, validate_vectors=False,
                                                       retiring=directory == captured, with_base=False)
                expected = {"manifest.json", *(segment["name"] for segment in metadata["segments"])}
                actual = {path.name for path in directory.iterdir()}
                if actual - expected:
                    raise ValueError("Unrecognized generation files retained")
                if (item["retiring"] < 2 or directory == original) and actual != expected:
                    raise ValueError("Incomplete generation retained")
                if item["retiring"] < 2:
                    validated = item["validated_segments"]
                    if type(validated) is not int or not 0 <= validated <= len(metadata["segments"]):
                        raise ValueError("Generation validation progress is invalid")
                    for segment in metadata["segments"][validated:]:
                        path = directory / segment["name"]
                        if path.is_symlink() or path.stat().st_nlink != 1:
                            raise ValueError("Generation file ownership is ambiguous")
                        size = path.stat().st_size
                        if file_count >= 16 or byte_count + size > MAX_VECTOR_BYTES:
                            break
                        _read_generation_segment(directory, segment, metadata["embedding"].get("dimension"))
                        byte_count += size
                        file_count += 1
                        validated += 1
                        conn = _get_conn()
                        try:
                            _cancel_projection(cancelled)
                            conn.execute("UPDATE knowledge_vector_generations SET validated_segments=? WHERE generation=?",
                                         (validated, generation))
                            _cancel_projection(cancelled)
                            conn.commit()
                        finally:
                            conn.close()
                    if validated != len(metadata["segments"]):
                        break
                    conn = _get_conn()
                    try:
                        _cancel_projection(cancelled)
                        conn.execute("UPDATE knowledge_vector_generations SET retiring=2 WHERE generation=?", (generation,))
                        _cancel_projection(cancelled)
                        conn.commit()
                    finally:
                        conn.close()
                if directory == original:
                    _cancel_projection(cancelled)
                    _rename_source_no_replace(original, captured)
                    directory = captured
                    manifest_path = captured / "manifest.json"
                    if (captured.is_symlink() or captured.is_junction() or captured.resolve(strict=True).parent != root
                            or {path.name for path in captured.iterdir()} != expected
                            or hashlib.sha256(_projection_file(captured, "manifest.json", _PROJECTION_METADATA_BYTES)).hexdigest()
                            != item["manifest_hash"]):
                        raise ValueError("Generation changed during retirement capture")
                remaining = False
                for segment in metadata["segments"]:
                    path = captured / segment["name"]
                    if not path.exists():
                        continue
                    if path.is_symlink() or path.stat().st_nlink != 1:
                        raise ValueError("Generation file ownership is ambiguous")
                    size = path.stat().st_size
                    if file_count >= 16 or byte_count + size > MAX_VECTOR_BYTES:
                        remaining = True
                        break
                    before = path.stat()
                    _read_generation_segment(captured, segment, metadata["embedding"].get("dimension"))
                    after = path.stat()
                    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
                            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                        raise ValueError("Generation changed during retirement")
                    _cancel_projection(cancelled)
                    path.unlink()
                    byte_count += size
                    file_count += 1
                if remaining:
                    break
                if manifest_path.is_symlink() or manifest_path.stat().st_nlink != 1:
                    raise ValueError("Generation manifest ownership is ambiguous")
                if hashlib.sha256(_projection_file(captured, "manifest.json", _PROJECTION_METADATA_BYTES)).hexdigest() != item["manifest_hash"]:
                    raise ValueError("Generation manifest changed during retirement")
                conn = _get_conn()
                try:
                    _cancel_projection(cancelled)
                    conn.execute("UPDATE knowledge_vector_generations SET retiring=3 WHERE generation=?", (generation,))
                    _cancel_projection(cancelled)
                    conn.commit()
                finally:
                    conn.close()
                _cancel_projection(cancelled)
                manifest_path.unlink()
                _cancel_projection(cancelled)
                captured.rmdir()  # Never recursively remove unknown content.
                conn = _get_conn()
                try:
                    _cancel_projection(cancelled)
                    conn.execute("DELETE FROM knowledge_vector_generations WHERE generation=?", (generation,))
                    _cancel_projection(cancelled)
                    conn.commit()
                finally:
                    conn.close()
                retired += 1
            except (OSError, ValueError, TypeError, KeyError):
                failures.append("generation_retirement_incomplete")
    return {"retired": retired, "pending": _retirement_pending(), "deferred": None, "failures": failures}


def _cancel_projection(cancelled) -> None:
    if cancelled is not None and cancelled():
        raise KnowledgeProjectionIncomplete("Knowledge projection cancelled")


# Saves and removals whose search update waits (the work stays queued and is retried by itself), as against a
# rebuild or repair that failed. Settings tells them apart.
DEFERRED_PROJECTION_CODES = frozenset({"upsert_incomplete", "removal_incomplete"})


def deferred_search_work() -> bool:
    """Whether memories wait for search that ``memory_index_retry`` adds by itself: every change is queued, whoever
    made it. An index made with another search model, or memories from before there was one that a cloud model would
    be sent, wait for the person's Rebuild, as Settings says."""
    if not os.path.isfile(DB_PATH):
        return False
    conn = _get_conn()
    try:
        state = _projection_state(conn)
        first = conn.execute("SELECT MIN(revision) FROM knowledge_projection_work WHERE semantic_pending=1").fetchone()[0]
    finally:
        conn.close()
    # A repair that publishes clears the code (with any queued work), so it is waiting until then.
    deferred = str(state["vector_error"] or "").split(":", 1)[0] in DEFERRED_PROJECTION_CODES
    waits = deferred or first is not None
    from row_bot.embedding_config import active_embedding_metadata, get_embedding_config

    cloud = get_embedding_config().get("provider") == "cloud"
    if not state["generation"]:
        return waits and (deferred or first > 0 or not cloud)
    try:
        made_with = _load_vector_generation(state, validate_vectors=False)[0]["embedding"]
    except (OSError, ValueError, TypeError, KeyError):
        return waits or not cloud  # Its files are gone (a restored backup has none) or damaged: made again.
    return waits and made_with == active_embedding_metadata()


def waiting_for_search() -> set[str]:
    """The ids of memories whose last change isn't in search yet: they are found by their words."""
    conn = _get_conn()
    try:
        return {str(row[0]) for row in conn.execute(
            "SELECT entity_id FROM knowledge_projection_work WHERE semantic_pending=1")}
    finally:
        conn.close()


_CATCH_UP_PORTION = 16  # A save waits for a portion at most, and search has each one as soon as it is done.


def add_waiting_to_search(*, cancelled: Callable[[], bool] | None = None) -> None:
    """Add what waits to search, a small portion at a time. Raises, with why kept for Settings, when it can't, and
    ``KnowledgeProjectionRaced`` when memories kept changing under it: nothing failed, the rest still waits."""
    from row_bot import memory_index_retry
    from row_bot.embedding_config import active_embedding_metadata

    portion: int | None = _CATCH_UP_PORTION
    if (state := _projection_state())["generation"]:
        try:
            _load_vector_generation(state, fingerprint=active_embedding_metadata(), validate_vectors=False)
        except (OSError, ValueError, TypeError, KeyError):
            portion = None  # Nothing to add to: the whole index is made again.
    with memory_index_retry.at_work():
        tries, revision = 0, _projection_state()["revision"]
        while deferred_search_work():
            before = len(waiting_for_search())
            try:
                _publish_vector_projection(cancelled=cancelled, max_embeddings=portion, incremental=True)
            except KnowledgeProjectionRaced:
                pass  # The person changed a memory meanwhile.
            except Exception as exc:
                if not (cancelled is not None and cancelled()):
                    _persist_projection_failure("upsert_incomplete", exc)
                raise
            if len(waiting_for_search()) < before:
                tries, revision = 0, _projection_state()["revision"]
                continue
            tries += 1
            if tries == _UPSERT_ATTEMPTS:
                if _projection_state()["revision"] != revision:
                    raise KnowledgeProjectionRaced("Memories kept changing while they were added to search")
                raise KnowledgeProjectionIncomplete("Memories still wait for search")


def projection_failure_cause(exc: BaseException | None) -> str:
    """Why the search update didn't happen, as a short code Settings can say in words; "" when not known."""
    import errno

    from row_bot.embedding_providers import search_model_failure

    if (failure := search_model_failure(exc)) is not None:
        return str(failure.code)
    while exc is not None:
        if isinstance(exc, OSError):
            if exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) in {39, 112}:
                return "disk_full"
            if exc.errno in {errno.EACCES, errno.EPERM} or getattr(exc, "winerror", None) in {5, 1314}:
                return "no_permission"
        if isinstance(exc, TimeoutError):
            return "timed_out"
        exc = exc.__cause__ or exc.__context__
    return ""


def _persist_projection_failure(code: str, exc: BaseException | None = None) -> None:
    cause = projection_failure_cause(exc) if exc is not None else ""
    conn = _get_conn()
    try:
        if code == "repair_incomplete":
            # A background repair (Dream Cycle, after extraction, the retry) that couldn't finish queued saves
            # leaves them waiting: only a rebuild the person runs, or a repair of a built index, fails.
            row = conn.execute("SELECT vector_error FROM knowledge_projection_state WHERE singleton=1").fetchone()
            before = str(row[0] or "").split(":", 1)[0] if row is not None else ""
            if before in DEFERRED_PROJECTION_CODES:
                code = before
            elif not before and conn.execute(
                    "SELECT 1 FROM knowledge_projection_work WHERE semantic_pending=1 LIMIT 1").fetchone():
                code = "upsert_incomplete"
        conn.execute("UPDATE knowledge_projection_state SET vector_error=? WHERE singleton=1",
                     (f"{code}:{cause}" if cause else code,))
        conn.commit()
    finally:
        conn.close()
    if code in DEFERRED_PROJECTION_CODES:
        _tell_retry()


def _projection_source_batches(conn: sqlite3.Connection, batch_size: int) -> Iterator[list[sqlite3.Row]]:
    if type(batch_size) is not int or not 1 <= batch_size <= 256:
        raise ValueError("Projection batch size must be between 1 and 256")
    # Check sizes in SQLite before materializing saved text in Python. Large
    # canonical records remain intact and explicitly require projection repair.
    fields = "id entity_type subject description aliases tags properties source created_at updated_at".split()
    size = "+".join(f"COALESCE(length(CAST({field} AS BLOB)),0)" for field in fields)
    cursor = conn.execute(f"SELECT rowid,({size}) AS byte_size FROM entities ORDER BY id")
    rows, byte_count = [], 0
    for item in cursor:
        if item["byte_size"] > _PROJECTION_ENTITY_BYTES:
            raise KnowledgeProjectionIncomplete("Saved knowledge exceeds the projection text budget")
        if rows and (len(rows) == batch_size or byte_count + item["byte_size"] > _PROJECTION_BATCH_BYTES):
            yield rows
            rows, byte_count = [], 0
        rows.append(conn.execute("SELECT * FROM entities WHERE rowid=?", (item["rowid"],)).fetchone())
        byte_count += item["byte_size"]
    if rows:
        yield rows


def _publish_vector_projection(*, cancelled=None, allow_embedding: bool = True,
                               max_embeddings: int | None = None,
                               entity_ids: set[str] | None = None,
                               incremental: bool = False) -> None:
    from row_bot import memory_index_retry

    with _generation_access():
        if _reuse_current_vector_projection(cancelled=cancelled) is None:
            with memory_index_retry.at_work():
                # A single save or removal is published as a delta over the selected
                # generation's base; a batch drain, a rebuild or a large delta is complete.
                if not (incremental and _append_vector_projection(
                        cancelled=cancelled, allow_embedding=allow_embedding,
                        max_embeddings=max_embeddings, entity_ids=entity_ids)):
                    _build_vector_projection(cancelled=cancelled, allow_embedding=allow_embedding,
                                             max_embeddings=max_embeddings, entity_ids=entity_ids)
    _retire_vector_generations(**({"cancelled":cancelled} if cancelled is not None else {}))


def _reuse_current_vector_projection(*, cancelled=None) -> dict | None:
    """Acknowledge a verified semantic no-op under current source admission.

    Returns the readiness it acknowledged, or None when work remains.
    """
    from row_bot.embedding_config import active_embedding_metadata

    _cancel_projection(cancelled)
    captured = _projection_state()
    status, loaded = _read_vector_readiness()
    if not status["ready"] or loaded is None:
        return None
    metadata, _directory = loaded
    conn = _get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _cancel_projection(cancelled)
        current = _projection_state(conn)
        if (current["revision"] != captured["revision"] or current["generation"] != captured["generation"]
                or metadata["embedding"] != active_embedding_metadata()):
            return None
        # Full-row/wiki changes keep their own pending work; only validated
        # complete semantic coverage can be acknowledged.
        conn.execute("UPDATE knowledge_projection_work SET semantic_pending=0 WHERE revision<=?",
                     (captured["revision"],))
        conn.execute("DELETE FROM knowledge_projection_work WHERE semantic_pending=0 AND wiki_pending=0")
        conn.execute("UPDATE knowledge_projection_state SET vector_revision=?,vector_error=NULL WHERE singleton=1",
                     (captured["revision"],))
        _cancel_projection(cancelled)
        conn.commit()
        return status
    finally:
        conn.close()


def _normalized_document_vectors(raw, count: int, dimension: int):
    vectors = np.asarray(raw, dtype=np.float32)
    if vectors.shape != (count, dimension) or not np.isfinite(vectors).all():
        raise ValueError("Knowledge embedding batch shape or values are invalid")
    norms = np.linalg.norm(vectors.astype(np.float64), axis=1, keepdims=True)
    norms[norms == 0] = 1
    return (vectors / norms).astype(np.float32)


def _write_generation_manifest(directory: pathlib.Path, metadata: dict, *, has_segments: bool) -> bytes:
    encoded = json.dumps(metadata, ensure_ascii=False, sort_keys=True).encode("utf-8")
    if len(encoded) > _PROJECTION_METADATA_BYTES:
        raise ValueError("Knowledge metadata exceeds publication budget")
    if not has_segments:
        directory.mkdir(parents=True, exist_ok=False)
    with (directory / "manifest.json").open("xb") as handle:
        handle.write(encoded)
        handle.flush()
        os.fsync(handle.fileno())
    return encoded


def _select_vector_generation(generation: str, encoded: bytes, captured: dict, fingerprint: dict,
                              live_ids: set[str], *, base: str | None, cancelled=None) -> None:
    """Select a written generation if the source cut it was built from is still current."""
    from row_bot.embedding_config import active_embedding_metadata

    conn = _get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _cancel_projection(cancelled)
        current = _projection_state(conn)
        if (current["revision"] != captured["revision"]
                or current["generation"] != captured["generation"]
                or active_embedding_metadata() != fingerprint):
            raise KnowledgeProjectionRaced("Knowledge changed during projection; retry required")
        conn.execute("""UPDATE knowledge_projection_state SET generation=?,vector_revision=?,vector_error=NULL
            WHERE singleton=1""", (generation, captured["revision"]))
        conn.execute("""INSERT INTO knowledge_vector_generations(generation,previous_generation,manifest_hash,base_generation)
            VALUES(?,?,?,?)""", (generation, captured["generation"], hashlib.sha256(encoded).hexdigest(), base))
        conn.execute("""UPDATE knowledge_projection_work SET semantic_pending=0
            WHERE revision<=? AND NOT EXISTS(SELECT 1 FROM entities WHERE id=entity_id)""",
                     (captured["revision"],))
        # Acknowledge the pending rows this generation covers (it covers each
        # live row as of the captured revision), without one write per row.
        pending = [row[0] for row in conn.execute("""SELECT entity_id FROM knowledge_projection_work
            WHERE semantic_pending=1 AND revision<=?""", (captured["revision"],))]
        conn.executemany("""UPDATE knowledge_projection_work SET semantic_pending=0
            WHERE entity_id=? AND revision<=?""",
                         ((identifier, captured["revision"]) for identifier in pending if identifier in live_ids))
        # What it leaves out (a first build in portions) waits too, so the queue says all that isn't in search.
        conn.executemany("""INSERT INTO knowledge_projection_work(entity_id,revision,semantic_pending,wiki_pending)
            VALUES(?,?,1,0) ON CONFLICT(entity_id) DO UPDATE SET semantic_pending=1""",
                         [(row[0], captured["revision"]) for row in conn.execute("SELECT id FROM entities")
                          if row[0] not in live_ids])
        conn.execute("DELETE FROM knowledge_projection_work WHERE semantic_pending=0 AND wiki_pending=0")
        _cancel_projection(cancelled)
        conn.commit()
    finally:
        conn.close()


def _build_vector_projection(*, cancelled=None, allow_embedding: bool = True,
                               max_embeddings: int | None = None,
                               entity_ids: set[str] | None = None,
                               refresh_legacy: bool = False) -> int:
    """Build one immutable source cut and select it with SQLite write admission.

    ``refresh_legacy`` also spends the embedding budget on rows whose
    vectors are still text version 2. Returns how many rows were embedded.
    """
    from row_bot.embedding_config import active_embedding_metadata, get_embedding_config
    from row_bot.flat_vector_storage import MAX_VECTOR_BYTES, MAX_VECTOR_DIMENSION

    with _projection_lock:
        _cancel_projection(cancelled)
        config = deepcopy(get_embedding_config())
        fingerprint = active_embedding_metadata(config)
        dimension = fingerprint["dimension"]
        if type(dimension) is not int or not 1 <= dimension <= MAX_VECTOR_DIMENSION:
            raise ValueError("Invalid knowledge embedding dimension")
        batch_size = config["batch_size"]
        previous_state = _projection_state()
        previous = None
        previous_rows = {}
        if previous_state["generation"]:
            try:
                old_metadata, previous = _load_vector_generation(previous_state, fingerprint=fingerprint, validate_vectors=False)
                previous_rows = {identifier: (index, old_metadata["source_hashes"][index])
                                 for index, identifier in enumerate(old_metadata["ids"]) if identifier is not None}
            except (OSError, ValueError, TypeError, KeyError):
                if not allow_embedding:
                    raise KnowledgeProjectionIncomplete("Existing knowledge vectors require recovery before removal")
                if entity_ids is not None:
                    # Made with another search model, or unreadable: an index of this one memory would replace it.
                    raise KnowledgeProjectionIncomplete("The memory index has to be made again first")
                previous = None
        elif not allow_embedding:
            # No selected semantic projection ever exposed these entities.
            return 0

        generation = uuid.uuid4().hex
        # Created exclusively with its first file: a build that fails earlier
        # (no local search model) leaves no unregistered folder behind.
        directory = _VECTOR_DIR / "generations" / generation
        segment_rows = min(2000, (MAX_VECTOR_BYTES - 64) // (dimension * 4))
        segments = []
        rows_waiting: list[np.ndarray] = []
        waiting = 0
        previous_segment = None
        previous_segment_number = -1
        invalid_segments = set()
        old_starts = [item["start"] for item in old_metadata["segments"]] if previous is not None else []

        def prior_vector(position):
            nonlocal previous_segment, previous_segment_number
            import bisect
            number = bisect.bisect_right(old_starts, position) - 1
            if number in invalid_segments:
                return None
            if number != previous_segment_number:
                previous_segment = None
                try:
                    previous_segment = _read_generation_segment(previous, old_metadata["segments"][number], dimension)
                except (OSError, ValueError, TypeError, KeyError):
                    if not allow_embedding:
                        raise KnowledgeProjectionIncomplete("Existing knowledge vectors require recovery before removal") from None
                    invalid_segments.add(number)
                    return None
                previous_segment_number = number
            return previous_segment.vectors[position - old_starts[number]]

        def flush_segment():
            nonlocal waiting
            if not waiting:
                return
            if not segments:
                directory.mkdir(parents=True, exist_ok=False)
            segments.append(_write_generation_segment(
                directory, len(segments), sum(item["count"] for item in segments), np.concatenate(rows_waiting)))
            rows_waiting.clear()
            waiting = 0

        conn = _get_conn()
        ids, source_hashes = [], []
        coverage_bytes = 0
        embedding = None
        embedded_count = 0
        try:
            conn.execute("BEGIN")
            captured = _projection_state(conn)
            if captured["generation"] != previous_state["generation"]:
                raise KnowledgeProjectionRaced("Knowledge projection changed before rebuild")
            for rows in _projection_source_batches(conn, batch_size):
                _cancel_projection(cancelled)
                batch = []
                pending_texts = []
                for row in rows:
                    entity = dict(row)
                    prior = previous_rows.get(entity["id"])
                    state = _vector_text_state(prior[1], entity) if prior is not None else None
                    wanted = (allow_embedding and (entity_ids is None or entity["id"] in entity_ids)
                              and (max_embeddings is None or embedded_count < max_embeddings))
                    # A text version 2 vector still serves search: it is kept, with
                    # its own hash, unless this build was asked to refresh it.
                    keep = state == "current" or (state == "legacy" and not (refresh_legacy and wanted))
                    retained = prior_vector(prior[0]) if keep else None
                    if retained is not None:
                        batch.append((entity["id"], prior[1], retained, None))
                    elif wanted:
                        batch.append((entity["id"], _semantic_hash(entity), None, len(pending_texts)))
                        pending_texts.append(_entity_text(entity))
                        embedded_count += 1
                vectors = None
                if pending_texts:
                    embedding = embedding or _get_embedding_model(config=config)
                    raw = embedding.embed_documents(pending_texts)
                    _cancel_projection(cancelled)
                    vectors = _normalized_document_vectors(raw, len(pending_texts), dimension)
                if batch:
                    added = np.empty((len(batch), dimension), dtype=np.float32)
                    for offset, (identifier, digest, old, pending) in enumerate(batch):
                        added[offset] = old if pending is None else vectors[pending]
                        ids.append(identifier)
                        source_hashes.append(digest)
                    coverage_bytes += sum(len(json.dumps(item[0], ensure_ascii=False).encode("utf-8")) + 70 for item in batch)
                    if coverage_bytes > _PROJECTION_METADATA_BYTES:
                        raise ValueError("Knowledge coverage metadata exceeds publication budget")
                    offset = 0
                    while offset < len(added):
                        count = min(segment_rows - waiting, len(added) - offset)
                        rows_waiting.append(added[offset:offset + count])
                        waiting += count
                        offset += count
                        if waiting == segment_rows:
                            flush_segment()
        finally:
            conn.close()

        _cancel_projection(cancelled)
        flush_segment()
        metadata = {
            "version": 2, "text_version": _SEMANTIC_TEXT_VERSION,
            "generation": generation, "source_revision": captured["revision"],
            "embedding": fingerprint, "base": None, "ids": ids, "source_hashes": source_hashes,
            "segments": segments,
        }
        encoded = _write_generation_manifest(directory, metadata, has_segments=bool(segments))
        _load_vector_generation({"generation": generation}, fingerprint=fingerprint)
        _cancel_projection(cancelled)
        _select_vector_generation(generation, encoded, captured, fingerprint, set(ids), base=None, cancelled=cancelled)
        return embedded_count


def _delta_limit(base_count: int) -> int:
    """How many delta and replaced rows a generation carries before the next publish is complete."""
    return min(_DELTA_MAX_ROWS, max(_DELTA_MIN_ROWS, base_count // 8))


def _append_vector_projection(*, cancelled=None, allow_embedding: bool = True,
                              max_embeddings: int | None = None,
                              entity_ids: set[str] | None = None) -> bool:
    """Publish a small change as a delta generation over the selected one's base (F54).

    The base is the selected generation when that is complete, or the base it
    already reads. Its segments are read in place and never written again:
    the delta holds the rows added since the base, rewritten each time (it is
    bounded), and lists the base rows it replaced or removed. Coverage is
    exactly what a complete build would publish, and selection is the same
    SQLite admission. Returns False, having selected nothing, when a complete
    build is needed instead: no valid selected generation, another embedding
    model, a delta past its bound, or unreadable delta vectors.
    """
    from row_bot.embedding_config import active_embedding_metadata, get_embedding_config
    from row_bot.flat_vector_storage import MAX_VECTOR_BYTES, MAX_VECTOR_DIMENSION

    with _projection_lock:
        _cancel_projection(cancelled)
        config = deepcopy(get_embedding_config())
        fingerprint = active_embedding_metadata(config)
        dimension = fingerprint["dimension"]
        if type(dimension) is not int or not 1 <= dimension <= MAX_VECTOR_DIMENSION:
            raise ValueError("Invalid knowledge embedding dimension")
        batch_size = config["batch_size"]
        previous_state = _projection_state()
        if not previous_state["generation"]:
            return False
        try:
            old_metadata, old_directory = _load_vector_generation(previous_state, fingerprint=fingerprint,
                                                                  validate_vectors=False)
            if old_metadata["version"] == 2 and old_metadata.get("base") is not None:
                base = dict(old_metadata["base"])
            else:
                data = _projection_file(old_directory, "manifest.json", _PROJECTION_METADATA_BYTES)
                base = {"generation": previous_state["generation"], "manifest_sha256": hashlib.sha256(data).hexdigest(),
                        "count": len(old_metadata["ids"]), "segments": len(old_metadata["segments"])}
        except (OSError, ValueError, TypeError, KeyError):
            return False
        base_count = base["count"]
        limit = _delta_limit(base_count)
        dead = set(old_metadata.get("dead") or ())
        live = {identifier: (position, digest) for position, (identifier, digest)
                in enumerate(zip(old_metadata["ids"], old_metadata["source_hashes"])) if identifier is not None}
        kept = []
        added_ids, added_hashes, added_vectors = [], [], []
        embedding = None
        embedded_count = 0
        conn = _get_conn()
        try:
            conn.execute("BEGIN")
            captured = _projection_state(conn)
            if captured["generation"] != previous_state["generation"]:
                raise KnowledgeProjectionRaced("Knowledge projection changed before rebuild")
            for rows in _projection_source_batches(conn, batch_size):
                _cancel_projection(cancelled)
                pending, pending_texts = [], []
                for row in rows:
                    entity = dict(row)
                    prior = live.pop(entity["id"], None)
                    if prior is not None and _vector_covers(prior[1], entity):
                        if prior[0] >= base_count:
                            kept.append((entity["id"], prior[1], prior[0]))
                        continue
                    if prior is not None and prior[0] < base_count:
                        dead.add(prior[0])
                    # As in a complete build, a changed row without new vectors is
                    # left out (and stays pending) rather than kept stale.
                    if (allow_embedding and (entity_ids is None or entity["id"] in entity_ids)
                            and (max_embeddings is None or embedded_count < max_embeddings)):
                        pending.append((entity["id"], _semantic_hash(entity)))
                        pending_texts.append(_entity_text(entity))
                        embedded_count += 1
                if len(kept) + len(added_ids) + len(pending) + len(dead) > limit:
                    return False
                if pending_texts:
                    embedding = embedding or _get_embedding_model(config=config)
                    raw = embedding.embed_documents(pending_texts)
                    _cancel_projection(cancelled)
                    vectors = _normalized_document_vectors(raw, len(pending_texts), dimension)
                    for (identifier, digest), vector in zip(pending, vectors, strict=True):
                        added_ids.append(identifier)
                        added_hashes.append(digest)
                        added_vectors.append(vector)
        finally:
            conn.close()
        # Base rows whose entity is gone; gone delta rows are simply not kept.
        dead.update(position for position, _digest in live.values() if position < base_count)
        if len(kept) + len(added_ids) + len(dead) > limit:
            return False

        old_segments = old_metadata["segments"]
        old_starts = [segment["start"] for segment in old_segments]
        loaded = {}
        entries = []
        try:
            for identifier, digest, position in kept:
                number = bisect.bisect_right(old_starts, position) - 1
                if number not in loaded:
                    loaded[number] = _read_generation_segment(old_directory, old_segments[number], dimension)
                entries.append((identifier, digest, loaded[number].vectors[position - old_starts[number]]))
        except (OSError, ValueError, TypeError, KeyError):
            return False
        del loaded
        entries.extend(zip(added_ids, added_hashes, added_vectors))
        entries.sort(key=lambda item: item[0])

        _cancel_projection(cancelled)
        generation = uuid.uuid4().hex
        directory = _VECTOR_DIR / "generations" / generation
        segment_rows = min(2000, (MAX_VECTOR_BYTES - 64) // (dimension * 4))
        segments = []
        for offset in range(0, len(entries), segment_rows):
            chunk = entries[offset:offset + segment_rows]
            if not segments:
                directory.mkdir(parents=True, exist_ok=False)
            segments.append(_write_generation_segment(
                directory, base["segments"] + len(segments), base_count + offset, np.stack([item[2] for item in chunk])))
        ids = [item[0] for item in entries]
        metadata = {
            "version": 2, "text_version": _SEMANTIC_TEXT_VERSION,
            "generation": generation, "source_revision": captured["revision"],
            "embedding": fingerprint, "base": base, "dead": sorted(dead),
            "ids": ids, "source_hashes": [item[1] for item in entries], "segments": segments,
        }
        encoded = _write_generation_manifest(directory, metadata, has_segments=bool(segments))
        # Its own segments were each read back above; the base's were validated
        # when the selected generation was checked, and are immutable.
        expanded, _ = _load_vector_generation({"generation": generation}, fingerprint=fingerprint,
                                              validate_vectors=False)
        _cancel_projection(cancelled)
        live_ids = {identifier for identifier in expanded["ids"] if identifier is not None}
        _select_vector_generation(generation, encoded, captured, fingerprint, live_ids,
                                  base=base["generation"], cancelled=cancelled)
        return True


def build_missing_index(*, cancelled: Callable[[], bool] | None = None) -> None:
    """Build the vector index when knowledge exists but none was built yet (its saves deferred it).

    For callers whose provider work was disclosed and approved, such as document processing: a projection
    batch's dedup refuses a missing index rather than repair it from inside (B331).
    """
    if _skip_reindex or _projection_state()["generation"] or not _has_knowledge():
        return
    try:
        rebuild_index(cancelled=cancelled)
    except Exception as exc:
        # No search model yet: the work stays queued for repair, and the batch goes on as it did before.
        logger.info("Memory search index not built before a batch: %s", exc)


def rebuild_index(*, cancelled: Callable[[], bool] | None = None) -> None:
    try:
        _publish_vector_projection(cancelled=cancelled)
    except KnowledgeProjectionRaced:
        _tell_retry()
        raise  # Nothing is broken: the change that came first is indexed by its own save, or stays queued.
    except Exception as exc:
        _persist_projection_failure("rebuild_incomplete", exc)
        raise


_UPSERT_ATTEMPTS = 3


def _upsert_index(entity_id: str) -> None:
    # Durable work is admitted by SQLite, even if this synchronous attempt fails.
    if _projection_batch.get() is not None:
        return
    try:
        for attempt in range(_UPSERT_ATTEMPTS):
            try:
                _publish_vector_projection(entity_ids={entity_id}, max_embeddings=1, incremental=True)
                return
            except KnowledgeProjectionRaced:
                # Two memories saved in one turn: the other save published first. Build again now
                # rather than leave recall matching words only until the next repair, hours later (R10).
                if attempt + 1 == _UPSERT_ATTEMPTS:
                    raise
    except Exception as exc:
        # The row is saved and its work stays queued for repair_projections once a
        # search model is available; recall matches it by its words until then.
        _persist_projection_failure("upsert_incomplete", exc)
        logger.info("Memory search index update deferred: %s", exc)


def _remove_from_index(entity_id: str, *, cancelled: Callable[[], bool] | None = None) -> bool:
    """Take what was deleted out of search. A memory is deleted once its row is gone, whatever search does: when this
    can't be done now it stays queued (``memory_index_retry``, the sweep, or the person's Rebuild after another search
    model was chosen), the other clean-ups go on and nobody is told that the delete failed. Results without a row are
    never shown meanwhile. False when it waits; it only raises for a Stop, or an approval that ended."""
    options = {"cancelled": cancelled} if cancelled is not None else {}
    try:
        for attempt in range(_UPSERT_ATTEMPTS):
            try:
                _publish_vector_projection(allow_embedding=False, incremental=True, **options)
                return True
            except KnowledgeProjectionRaced:
                if attempt + 1 == _UPSERT_ATTEMPTS:
                    raise
    except Exception as exc:
        logger.info("Taking a deleted memory out of search waits (%s)", type(exc).__name__)
        try:
            _persist_projection_failure("removal_incomplete", exc)
        except Exception:  # The disk is full, say: the deletion itself queued the work.
            _tell_retry()
        _cancel_projection(cancelled)
    return False


def retire_deleted_vectors() -> None:
    """Take memories out of search whose removal still waits. It needs no search model, unlike what the retry adds."""
    conn = _get_conn()
    try:
        waits = conn.execute("""SELECT 1 FROM knowledge_projection_work WHERE semantic_pending=1
            AND entity_id NOT IN (SELECT id FROM entities) LIMIT 1""").fetchone()
    finally:
        conn.close()
    if waits:
        _remove_from_index("")


def _vector_readiness():
    with _generation_access():
        return _read_vector_readiness()


def _read_vector_readiness():
    """Report whether the selected generation covers current knowledge.

    Coverage compares semantic hashes, so only semantic edits leave it
    pending. Knowledge that changes while it is checked (a relation, a field
    outside the embedded text, a real edit) gets one more check, which a real
    semantic edit fails honestly. A ready result counts the vectors still on
    text version 2 (``refresh_pending``): they cover their rows until refreshed.
    """
    for _attempt in range(2):
        status, loaded, revision = _check_vector_coverage()
        if revision is None or _projection_state()["revision"] == revision:
            return status, loaded
    return {"state": "pending", "ready": False, "detail": "Row-Bot is still adding your latest memories to memory search."}, None


def _check_vector_coverage():
    """One snapshot check; a complete result also returns the revision it saw."""
    from row_bot.embedding_config import active_embedding_metadata

    conn = _get_conn()
    try:
        conn.execute("BEGIN")
        state = _projection_state(conn)
        if not state["generation"]:
            return {"state": "missing", "ready": False, "detail": "Memory search needs its index built."}, None, None
        try:
            metadata, vectors = _load_vector_generation(state)
        except (OSError, ValueError, TypeError, KeyError):
            return {"state": "failed", "ready": False, "detail": "Row-Bot couldn't read its memory search index."}, None, None
        if metadata["embedding"] != active_embedding_metadata():
            return {"state": "stale", "ready": False, "detail": "The memory search index was built with a different search model."}, None, None
        coverage = {identifier: digest for identifier, digest in zip(metadata["ids"], metadata["source_hashes"])
                    if identifier is not None}
        count = legacy = 0
        try:
            for batch in _projection_source_batches(conn, 256):
                for row in batch:
                    entity = dict(row)
                    count += 1
                    text_state = _vector_text_state(coverage.get(entity["id"]), entity)
                    if text_state is None:
                        return {"state": "pending", "ready": False, "detail": "Row-Bot is still adding your latest memories to memory search."}, None, None
                    legacy += text_state == "legacy"
        except (KnowledgeProjectionIncomplete, ValueError, TypeError, RecursionError):
            return {"state": "failed", "ready": False, "detail": "Some saved memories are too large to add to memory search."}, None, None
        if count != len(coverage):
            return {"state": "pending", "ready": False, "detail": "Row-Bot is still adding your latest memories to memory search."}, None, None
        return ({"state": "ready", "ready": True, "detail": "Memory search covers everything you've saved.",
                 "refresh_pending": legacy},
                (metadata, vectors), state["revision"])
    finally:
        conn.close()


def memory_vector_status() -> dict[str, object]:
    return dict(_vector_readiness()[0], retirement_pending=_retirement_pending())


def _ack_wiki_work(entity_id: str, revision: int, *, validate=None) -> None:
    conn = _get_conn()
    try:
        if validate is not None:
            conn.execute("BEGIN IMMEDIATE")
            validate()
        conn.execute("UPDATE knowledge_projection_work SET wiki_pending=0 WHERE entity_id=? AND revision=?",
                     (entity_id, revision))
        conn.execute("DELETE FROM knowledge_projection_work WHERE semantic_pending=0 AND wiki_pending=0")
        if validate is not None:
            validate()
        conn.commit()
    finally:
        conn.close()


def _waiting_wiki_work(limit: int = -1) -> list[dict[str, Any]]:
    conn = _get_conn()
    try:
        return [dict(row) for row in conn.execute("""SELECT * FROM knowledge_projection_work
            WHERE wiki_pending=1 ORDER BY revision,entity_id LIMIT ?""", (limit,))]
    finally:
        conn.close()


def write_waiting_vault_work(*, batch: int = 50) -> int:
    """Write what waited for the vault's folder, once it is back or chosen again: articles, the articles of memories
    deleted meanwhile, and document copies. Run every minute; when nothing waits it only looks for one small file.
    Returns how many articles were done. Each is forgotten only once it is written: whatever fails, or was cut off
    when Row-Bot was closed, is written the next time."""
    from row_bot import document_extraction, wiki_vault

    documents = wiki_vault.what_waits()
    if documents is None or not wiki_vault.is_enabled() or wiki_vault.folder_is_away():
        return 0
    done = 0
    try:
        work = _waiting_wiki_work()
        for start in range(0, len(work), batch):  # Small steps: saving a memory waits for each.
            done += _write_wiki_work(work[start:start + batch])[0]
        wiki_vault.settle_deletions()
        wiki_vault.settle_copies()
        for document in sorted(documents):
            if document_extraction.copy_waiting_document(document):
                wiki_vault.stop_waiting(document)
        wiki_vault.stop_waiting()
    except Exception as error:
        logger.warning("What waited for the vault's folder isn't all written yet (%s)", type(error).__name__)
    return done


def _repair_wiki_work(*, max_entities: int, cancelled=None, validate=None) -> tuple[int, bool]:
    from row_bot import wiki_vault

    if not wiki_vault.is_enabled():
        return 0, True
    if wiki_vault.folder_is_away():
        if _waiting_wiki_work(1):
            wiki_vault.wait_for_folder()
        return 0, True
    return _write_wiki_work(_waiting_wiki_work(max_entities), cancelled=cancelled, validate=validate)


def _write_wiki_work(work: list[dict[str, Any]], *, cancelled=None, validate=None) -> tuple[int, bool]:
    from row_bot import wiki_vault

    live, deleted = [], []

    def captured_entities():
        # Stream rows rather than retaining a max_entities-sized collection of
        # full descriptions. The wiki owner checks each exact row under its
        # one writer transaction; work is acknowledged after it releases that.
        for item in work:
            _cancel_projection(cancelled)
            entity = get_entity(item["entity_id"])
            if entity is None:
                deleted.append(item)
            else:
                live.append(item)
                yield entity

    strict = {"validate":validate} if validate is not None else {}
    outcomes = wiki_vault.export_entities_projection(captured_entities(), cancelled=cancelled, **strict)
    completed = 0
    for item, outcome in zip(live, outcomes, strict=True):
        if not outcome.complete:
            continue
        _ack_wiki_work(item["entity_id"], item["revision"], **strict)
        completed += 1
    for item in deleted:
        _cancel_projection(cancelled)
        wiki_vault.delete_entity_md({"id": item["entity_id"], "entity_type": item["deleted_type"] or "fact",
                                     "source": item["deleted_source"] or ""}, only_if_entity_absent=True, **strict)
        _ack_wiki_work(item["entity_id"], item["revision"], **strict)
        completed += 1
    if deleted:
        wiki_vault.drop_from_indexes(**strict)
    return completed, all(outcome.complete for outcome in outcomes)


def repair_projections(*, max_entities: int = 256, cancelled: Callable[[], bool] | None = None,
                       validate: Callable[[], None] | None = None) -> dict[str, object]:
    """Explicit bounded embedding/wiki repair; remaining source work stays durable."""
    if type(max_entities) is not int or not 1 <= max_entities <= 1000:
        raise ValueError("max_entities must be between 1 and 1000")
    if validate is not None:
        original_cancelled = cancelled
        def cancelled():
            validate()
            return bool(original_cancelled and original_cancelled())
    _cancel_projection(cancelled)
    _ensure_graph()
    # FTS has its own source transaction and no provider dependency.
    if not _lexical_projection_current():
        rebuild_fts_index(**({"validate":validate} if validate is not None else {}))
    failures = []
    try:
        _publish_vector_projection(cancelled=cancelled, max_embeddings=max_entities)
    except Exception as exc:
        if validate is not None:
            raise
        if isinstance(exc, KnowledgeProjectionRaced) or (cancelled is not None and cancelled()):
            _tell_retry()  # Overtaken or stopped, not broken: what is left stays queued.
            failures.append("semantic_projection_overtaken")
        else:
            _persist_projection_failure("repair_incomplete", exc)
            failures.append("semantic_projection_incomplete")
    completed = 0
    try:
        completed, wiki_complete = _repair_wiki_work(max_entities=max_entities, cancelled=cancelled,
            **({"validate":validate} if validate is not None else {}))
        if not wiki_complete:
            failures.append("wiki_projection_incomplete")
    except Exception:
        if validate is not None:
            _cancel_projection(cancelled)  # An approval that ended, or a Stop, still ends the work.
        failures.append("wiki_projection_incomplete")
    conn = _get_conn()
    try:
        pending = dict(conn.execute("""SELECT COALESCE(SUM(semantic_pending),0) AS semantic,
            COALESCE(SUM(wiki_pending),0) AS wiki FROM knowledge_projection_work""").fetchone())
    finally:
        conn.close()
    from row_bot import wiki_vault
    # Articles that wait for the vault's folder hold nothing up: they are written once it is back.
    wiki_enabled = wiki_vault.is_enabled() and not wiki_vault.folder_is_away()
    retirement_pending = _retirement_pending()
    return {"complete": not failures and not pending["semantic"] and (not wiki_enabled or not pending["wiki"])
            and not retirement_pending,
            "pending": pending, "wiki_enabled": wiki_enabled, "wiki_completed": completed,
            "retirement_pending": retirement_pending, "failures": failures}


def refresh_semantic_vectors(*, max_entities: int = 256,
                             cancelled: Callable[[], bool] | None = None) -> dict[str, object]:
    """Re-embed up to ``max_entities`` memories whose vectors are still text version 2.

    Those vectors also embedded the properties JSON (F54). They keep serving
    search, and a memory moves to the new text by itself when its meaning
    next changes; this refreshes the rest a bounded batch at a time. It is
    for idle and maintenance windows only, never a chat turn. It leaves other
    pending work to ``repair_projections`` and loads no embedding model when
    nothing is left to refresh. Returns ``{"refreshed", "remaining"}``;
    ``remaining`` is None while other projection work is pending.
    """
    if type(max_entities) is not int or not 1 <= max_entities <= 1000:
        raise ValueError("max_entities must be between 1 and 1000")
    _cancel_projection(cancelled)
    refreshed = 0
    with _generation_access():
        status = _reuse_current_vector_projection(cancelled=cancelled)
        if status is None:
            return {"refreshed": 0, "remaining": None}
        remaining = int(status.get("refresh_pending") or 0)
        if remaining:
            refreshed = _build_vector_projection(cancelled=cancelled, max_embeddings=max_entities,
                                                 refresh_legacy=True)
    if refreshed:
        logger.info("Refreshed %d memory search vectors to the current embedding text.", refreshed)
        _retire_vector_generations(**({"cancelled": cancelled} if cancelled is not None else {}))
    return {"refreshed": refreshed, "remaining": max(0, remaining - refreshed)}


# Below this many memories, the query's mean similarity to them is no measure of an unrelated memory: with one
# memory it is that memory's own score. Auto-recall then measures each memory against the others and these
# everyday ones, embedded once by the same model (R10). A profile this size or larger is measured as before.
SMALL_PROFILE_MEMORIES = 32
_REFERENCE_MEMORIES = (
    "preference | Favourite colour | The user's favourite colour is green.",
    "fact | Birthday | The user's birthday is in March.",
    "person | Neighbour | The user's neighbour is called Sam.",
    "preference | Coffee | The user drinks coffee with oat milk.",
    "fact | Car | The user drives a small blue hatchback.",
    "project | Kitchen repaint | The user is repainting the kitchen.",
    "preference | Music | The user listens to jazz while working.",
    "fact | Work hours | The user starts work at nine.",
    "person | Brother | The user's brother is a teacher.",
    "preference | Reading | The user reads mystery novels.",
    "fact | Phone | The user's phone is two years old.",
    "project | Photo album | The user is sorting old family photos.",
    "preference | Weekends | The user likes quiet weekends at home.",
    "fact | Languages | The user speaks English and some French.",
    "event | Dentist | The user has a dentist appointment next month.",
    "preference | Plants | The user keeps herbs on the windowsill.",
)
_reference_vectors: dict[str, np.ndarray] = {}
_reference_lock = threading.Lock()


def _reference_memory_vectors(embedding, fingerprint: dict, dimension: int) -> np.ndarray:
    key = json.dumps(fingerprint, sort_keys=True)
    with _reference_lock:
        vectors = _reference_vectors.get(key)
        if vectors is None:
            vectors = _normalized_document_vectors(embedding.embed_documents(list(_REFERENCE_MEMORIES)),
                                                   len(_REFERENCE_MEMORIES), dimension)
            _reference_vectors[key] = vectors
        return vectors


def semantic_search(query: str, top_k: int = 5, threshold: float = 0.5, *, for_auto_recall: bool = False,
                    stats: dict | None = None, accept: Callable[[dict], bool] | None = None,
                    calibrated_min: float = 0.0) -> list[dict]:
    """The memories closest in meaning to *query*. With ``stats``, also sets ``stats["mean"]``: the query's
    mean similarity to every memory, the level an unrelated memory scores at with this embedding model; and
    ``stats["partial"]`` when some memories wait to be added (``waiting_for_search``) and couldn't be searched.

    With ``accept``, the closest of the memories it takes: one it leaves out never uses up a place. The caller's own
    ``calibrated_min`` (how far above that mean a memory must be) then ends the search there.

    For auto-recall on a profile of fewer than ``SMALL_PROFILE_MEMORIES`` memories it also sets
    ``stats["baseline"]``, ``{"sum", "count"}`` of the query's similarities to every memory and to a fixed set
    of everyday reference memories: a memory's own score taken out, the rest is the unrelated level it is
    measured against."""
    with _generation_access():
        return _search_vector_generation(query, top_k, threshold, for_auto_recall=for_auto_recall, stats=stats,
                                         accept=accept, calibrated_min=calibrated_min)


def _closest_accepted(metadata: dict, scored: list[tuple[int, np.ndarray]], limit: int, threshold: float,
                      accept: Callable[[dict], bool]) -> list[dict]:
    """The *limit* best-scoring memories that *accept* takes; *scored* is each segment's start and scores."""
    ids, hashes = metadata["ids"], metadata["source_hashes"]
    offsets = np.concatenate([np.arange(start, start + len(scores)) for start, scores in scored])
    scores = np.concatenate([scores for _start, scores in scored])
    near = np.flatnonzero(scores >= threshold)
    near = near[np.lexsort((offsets[near], -scores[near]))]
    rows = ((int(offsets[row]), float(scores[row])) for row in near if ids[offsets[row]] is not None)
    found = _first_accepted(rows, limit, lambda row: ids[row[0]],
                            lambda row, entity: accept(entity) and _vector_covers(hashes[row[0]], entity))
    return [{**entity, "score": round(score, 4)} for (_offset, score), entity in found]


def _search_vector_generation(query: str, top_k: int, threshold: float, *, for_auto_recall: bool,
                              stats: dict | None = None, accept: Callable[[dict], bool] | None = None,
                              calibrated_min: float = 0.0) -> list[dict]:
    from row_bot.flat_vector_storage import best_rows, inner_products

    status, loaded = _vector_readiness()
    if not status["ready"]:
        batch = _projection_batch.get()
        if batch is not None and status["state"] == "missing" and batch.empty_at_start:
            return []
        if batch is None and not for_auto_recall:
            with suppress(KnowledgeProjectionRaced):
                rebuild_index()
            status, loaded = _vector_readiness()
        if loaded is None:
            if status["state"] != "pending":
                raise MemorySemanticUnavailable(f"memory_index_{status['state']}", str(status["detail"]))
            # Some memories wait to be added: the others are searched, and a changed one's old vector is left out
            # below. Nothing is repaired here; whoever asked says what waits (``waiting_for_search``).
            from row_bot.embedding_config import active_embedding_metadata
            try:
                loaded = _load_vector_generation(_projection_state(), fingerprint=active_embedding_metadata())
            except (OSError, ValueError, TypeError, KeyError):
                raise MemorySemanticUnavailable("memory_index_failed", "Row-Bot couldn't read its memory search index.") from None
            if stats is not None:
                stats["partial"] = True
    metadata, directory = loaded
    # While the first memories wait, recall goes on to the search model all the same: a missing one is what it says.
    if all(identifier is None for identifier in metadata["ids"]) and (status["ready"] or not for_auto_recall):
        return []
    dimension = metadata["embedding"]["dimension"]
    from row_bot.embedding_config import active_embedding_metadata, get_embedding_config
    config = deepcopy(get_embedding_config())
    if active_embedding_metadata(config) != metadata["embedding"]:
        raise MemorySemanticUnavailable("memory_index_stale", "The search model changed while Row-Bot was searching. Try again.")
    embedding = _get_embedding_model(for_auto_recall=for_auto_recall, config=config)
    from row_bot.embedding_providers import ANSWER_LOOKUP_SECONDS, lookups_within
    # An answer goes on by the words alone, and says so, rather than wait long for a busy model.
    with lookups_within(ANSWER_LOOKUP_SECONDS) if for_auto_recall else nullcontext():
        raw = embedding.embed_query(query)
    if active_embedding_metadata() != metadata["embedding"]:
        raise MemorySemanticUnavailable("memory_index_stale", "The search model changed while Row-Bot was searching. Try again.")
    query_vector = np.asarray(raw, dtype=np.float32)
    if query_vector.shape != (dimension,) or not np.isfinite(query_vector).all():
        raise MemorySemanticUnavailable("memory_query_invalid", "Row-Bot couldn't search memories by meaning for that message.")
    norm = np.linalg.norm(query_vector.astype(np.float64)) or 1
    query_vector = (query_vector / norm).astype(np.float32)
    limit = max(1, int(top_k))
    # Base rows a delta generation replaced or removed stay in the base's
    # segments; each segment is searched deep enough to skip them.
    replaced = metadata.get("dead") or []
    candidates = []
    scored: list[tuple[int, np.ndarray]] = []
    similarity_sum, similarity_count = 0.0, 0
    live_count = sum(identifier is not None for identifier in metadata["ids"])
    small = stats is not None and for_auto_recall and live_count < SMALL_PROFILE_MEMORIES
    baseline_sum, baseline_count = 0.0, 0
    for segment in metadata["segments"]:
        vectors = _read_generation_segment(directory, segment, dimension)
        similarities = inner_products(vectors.vectors, query_vector)
        if stats is not None and vectors.count:
            similarity_sum += float(np.sum(similarities, dtype=np.float64))
            similarity_count += int(vectors.count)
            if small:
                live = [metadata["ids"][segment["start"] + position] is not None for position in range(vectors.count)]
                baseline_sum += float(np.sum(similarities[live], dtype=np.float64))
                baseline_count += sum(live)
        if accept is not None:
            scored.append((segment["start"], similarities))
            continue
        skipped = (bisect.bisect_left(replaced, segment["start"] + segment["count"])
                   - bisect.bisect_left(replaced, segment["start"]))
        for position in best_rows(similarities, limit + skipped):
            score = similarities[position]
            if score < threshold:
                continue
            offset = segment["start"] + int(position)
            if metadata["ids"][offset] is None:
                continue
            candidates.append((float(score), offset))
        candidates.sort(key=lambda item: (-item[0], item[1]))
        del candidates[limit:]
        del similarities, vectors
    if stats is not None and similarity_count:
        stats["mean"] = similarity_sum / similarity_count
    if small:
        try:
            reference = _reference_memory_vectors(embedding, metadata["embedding"], dimension)
            baseline_sum += float(np.sum(reference @ query_vector, dtype=np.float64))
            baseline_count += len(reference)
        except Exception:
            # Measured against the other memories alone; a single memory then has nothing to stand above.
            logger.debug("Reference memories for recall calibration were not embedded", exc_info=True)
        stats["baseline"] = {"sum": baseline_sum, "count": baseline_count}
    if accept is not None:
        mean = similarity_sum / similarity_count if similarity_count else 1.0
        if calibrated_min and mean < 1.0:
            threshold = max(threshold, mean + calibrated_min * (1.0 - mean) - 0.0001)  # Scores are rounded below.
        return _closest_accepted(metadata, scored, limit, threshold, accept) if scored else []
    results = []
    for score, position in candidates:
        entity = get_entity(metadata["ids"][position])
        if entity is not None and _vector_covers(metadata["source_hashes"][position], entity):
            entity["score"] = round(score, 4)
            results.append(entity)
    return results


def _init_db() -> None:
    """Create entities + relations tables (idempotent)."""
    conn = _get_conn()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS entities (
            id            TEXT PRIMARY KEY,
            entity_type   TEXT NOT NULL,
            subject       TEXT NOT NULL,
            description   TEXT NOT NULL DEFAULT '',
            aliases       TEXT NOT NULL DEFAULT '',
            tags          TEXT NOT NULL DEFAULT '',
            properties    TEXT NOT NULL DEFAULT '{}',
            source        TEXT NOT NULL DEFAULT 'live',
            created_at    TEXT NOT NULL,
            updated_at    TEXT NOT NULL
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_entities_type ON entities(entity_type)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_entities_subject ON entities(subject)"
    )

    conn.execute("""
        CREATE TABLE IF NOT EXISTS relations (
            id              TEXT PRIMARY KEY,
            source_id       TEXT NOT NULL,
            target_id       TEXT NOT NULL,
            relation_type   TEXT NOT NULL,
            confidence      REAL NOT NULL DEFAULT 1.0,
            properties      TEXT NOT NULL DEFAULT '{}',
            source          TEXT NOT NULL DEFAULT 'live',
            created_at      TEXT NOT NULL,
            updated_at      TEXT NOT NULL,
            FOREIGN KEY (source_id) REFERENCES entities(id) ON DELETE CASCADE,
            FOREIGN KEY (target_id) REFERENCES entities(id) ON DELETE CASCADE
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_relations_source ON relations(source_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_relations_target ON relations(target_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_relations_type ON relations(relation_type)"
    )
    # Prevent exact duplicate edges
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_relations_unique
        ON relations(source_id, target_id, relation_type)
    """)
    # Recall stamps live apart from the saved memory: a recall is not a
    # knowledge change, so it bumps no revision and queues no projection work.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS knowledge_recall_stamps (
            entity_id   TEXT PRIMARY KEY REFERENCES entities(id) ON DELETE CASCADE,
            recalled_at TEXT NOT NULL
        )
    """)
    _initialize_projections(conn, lexical=_ensure_fts(conn))
    _migrate_recall_stamps(conn)

    conn.commit()
    conn.close()


def _migrate_recall_stamps(conn: sqlite3.Connection) -> None:
    """Move ``recalled_at`` out of saved properties into the recall stamps table.

    Earlier versions kept the stamp in ``properties``. Moving it is a one-time
    saved change per memory (its projections refresh once); later recalls
    never touch the memory row again.
    """
    rows = conn.execute("SELECT id,properties FROM entities WHERE instr(properties,'\"recalled_at\"')").fetchall()
    moved = 0
    for row in rows:
        try:
            props = json.loads(row["properties"] or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(props, dict) or "recalled_at" not in props:
            continue
        stamp = props.pop("recalled_at")
        if isinstance(stamp, str) and stamp:
            conn.execute("""INSERT INTO knowledge_recall_stamps(entity_id,recalled_at) VALUES(?,?)
                ON CONFLICT(entity_id) DO UPDATE SET recalled_at=MAX(recalled_at,excluded.recalled_at)""",
                         (row["id"], stamp))
        conn.execute("UPDATE entities SET properties=? WHERE id=?", (json.dumps(props), row["id"]))
        moved += 1
    if moved:
        logger.info("Moved %d memory recall stamps out of saved properties.", moved)


# ═════════════════════════════════════════════════════════════════════════════
# Migration from legacy memories table
# ═════════════════════════════════════════════════════════════════════════════

def _migrate_from_memories() -> int:
    """Migrate rows from the legacy ``memories`` table into ``entities``.

    Preserves original IDs, timestamps, content, and all metadata.  The
    old table is renamed to ``memories_v35_backup`` so data is never lost.

    Returns the number of rows migrated.
    """
    conn = _get_conn()

    # Check if legacy table exists
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    if "memories" not in tables:
        conn.close()
        return 0

    # Check if already migrated (backup table exists)
    if "memories_v35_backup" in tables:
        conn.close()
        return 0

    logger.info("Migrating legacy memories table to knowledge graph entities…")

    rows = conn.execute("SELECT * FROM memories").fetchall()
    migrated = 0

    for row in rows:
        row = dict(row)
        # Map old columns to new schema
        entity_id = row["id"]
        entity_type = row.get("category", "fact").lower().strip()
        subject = row.get("subject", "").strip()
        description = row.get("content", "").strip()
        tags = row.get("tags", "").strip()
        source = row.get("source", "live").strip()
        created_at = row.get("created_at", datetime.now().isoformat())
        updated_at = row.get("updated_at", created_at)

        # Check for collisions (shouldn't happen, but be safe)
        existing = conn.execute(
            "SELECT id FROM entities WHERE id = ?", (entity_id,)
        ).fetchone()
        if existing:
            continue

        conn.execute(
            "INSERT INTO entities "
            "(id, entity_type, subject, description, aliases, tags, properties, source, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (entity_id, entity_type, subject, description, "", tags, "{}", source, created_at, updated_at),
        )
        migrated += 1

    # Rename old table as backup
    conn.execute("ALTER TABLE memories RENAME TO memories_v35_backup")
    conn.commit()
    conn.close()

    logger.info("Migrated %d memories → entities. Backup at 'memories_v35_backup'.", migrated)
    return migrated



def _scrub_surrogates() -> None:
    """One-time startup cleanup: strip surrogate chars from existing entities.

    PDF text extraction can inject lone UTF-16 surrogates into entity text.
    These are valid Python str but invalid in strict UTF-8, so strict encoders
    fail when graph data is serialised.  This scan fixes
    existing rows so the data layer is clean going forward.
    """
    conn = _get_conn()
    rows = conn.execute(
        "SELECT id, subject, description, aliases, tags FROM entities"
    ).fetchall()
    updates = []
    for row in rows:
        r = dict(row)
        cleaned = {}
        dirty = False
        for col in ("subject", "description", "aliases", "tags"):
            val = r[col] or ""
            scrubbed = _sanitize_text(val)
            if scrubbed != val:
                dirty = True
            cleaned[col] = scrubbed
        if dirty:
            updates.append((
                cleaned["subject"], cleaned["description"],
                cleaned["aliases"], cleaned["tags"], r["id"],
            ))
    if updates:
        conn.executemany(
            "UPDATE entities SET subject=?, description=?, aliases=?, tags=? "
            "WHERE id=?",
            updates,
        )
        conn.commit()
        logger.info(
            "Scrubbed surrogate characters from %d entities.", len(updates)
        )
    conn.close()


# ═════════════════════════════════════════════════════════════════════════════
# NetworkX in-memory graph
# ═════════════════════════════════════════════════════════════════════════════

_graph: nx.MultiDiGraph = nx.MultiDiGraph()
_graph_ready = False
_graph_revision = -1


def _load_graph() -> None:
    """Publish one complete SQLite snapshot into this process's graph mirror."""
    global _graph, _graph_ready, _graph_revision
    with _graph_lock:
        conn = _get_conn()
        try:
            conn.execute("BEGIN")
            revision = _projection_state(conn)["revision"]
            graph = nx.MultiDiGraph()
            for row in conn.execute("SELECT * FROM entities"):
                entity = dict(row)
                graph.add_node(entity["id"], **entity)
            for row in conn.execute("SELECT * FROM relations"):
                relation = dict(row)
                if relation["source_id"] in graph and relation["target_id"] in graph:
                    graph.add_edge(relation["source_id"], relation["target_id"], key=relation["id"], **relation)
            _graph, _graph_revision, _graph_ready = graph, revision, True
        finally:
            conn.close()


def _ensure_graph() -> nx.MultiDiGraph:
    """Use the canonical revision to invalidate this process's graph mirror."""
    with _graph_lock:
        if not _graph_ready or _graph_revision != _projection_state()["revision"]:
            _load_graph()
        return _graph


# ═════════════════════════════════════════════════════════════════════════════
# Vector index (shared with documents.py embedding model)
# ═════════════════════════════════════════════════════════════════════════════

class MemorySemanticUnavailable(RuntimeError):
    """A display-safe reason why semantic memory recall is unavailable."""

    def __init__(self, code: str, detail: str):
        self.code = str(code or "semantic_unavailable")
        self.detail = str(detail or "Semantic memory recall is unavailable.")
        super().__init__(self.detail)


def _get_embedding_model(*, for_auto_recall: bool = False, config: dict | None = None):
    """Return the shared embedding model using the appropriate load path."""
    if for_auto_recall:
        from row_bot.documents import get_embedding_model_for_recall

        return get_embedding_model_for_recall(config=config) if config is not None else get_embedding_model_for_recall()
    from row_bot.documents import get_embedding_model

    return get_embedding_model(config=config) if config is not None else get_embedding_model()


def _entity_text(entity: dict) -> str:
    """Build the string that gets embedded (and hashed) for an entity.

    Only what it means: its type, name and description, and the aliases and
    tags it is found by (the fields a person edits). Properties hold
    provenance, status, review flags, edit stamps and evidence; they change
    without the meaning changing, so they stay out (F54). A property-only edit
    then keeps the vector, and the text stays inside the model's window.
    """
    parts = [
        entity.get("entity_type", ""),
        entity.get("subject", ""),
        entity.get("description", ""),
        entity.get("aliases", ""),
        entity.get("tags", ""),
    ]
    return " | ".join(p for p in parts if p)


def _legacy_entity_text(entity: dict) -> str:
    """The text version 2 form: today's text plus the properties JSON.

    Only used to recognise vectors saved before F54, which keep serving
    search until ``refresh_semantic_vectors`` (or a real edit) replaces them.
    With no properties it is the same text.
    """
    props = entity.get("properties", "{}")
    if isinstance(props, str):
        try:
            props = json.loads(props)
        except (json.JSONDecodeError, TypeError):
            props = {}
    text = _entity_text(entity)
    if not props:
        return text
    return " | ".join(p for p in (text, json.dumps(props, ensure_ascii=False, sort_keys=True, separators=(",", ":"))) if p)








# ═════════════════════════════════════════════════════════════════════════════
# Entity CRUD
# ═════════════════════════════════════════════════════════════════════════════

def _normalize_subject(s: str) -> str:
    """Lower-case, strip, collapse whitespace — for subject comparison."""
    return " ".join(s.lower().split())


def is_the_person(entity: dict) -> bool:
    """The person's own record, by its subject or an alias: "User", whatever else it is called."""
    return any(_normalize_subject(name) == "user"
               for name in (entity.get("subject") or "", *(entity.get("aliases") or "").split(",")))


# The person's own record holds what many chats and documents said. One that anything has touched since it was made
# is no single source's, so it never goes with one (versions before 5.6 kept naming the first).
SHARED_RECORD = ("(updated_at<>created_at AND (lower(trim(subject))='user'"
                  " OR ','||replace(lower(aliases),' ','')||',' LIKE '%,user,%'))")
#: The facts that go with a document (``document:<id>``, given twice), forgotten or removed: only it taught them.
DOCUMENT_ALONE = (f"(source=? AND {memory_origins.ALONE} AND NOT {memory_origins.DOCUMENT_ENTRY}"
                  f" AND NOT {SHARED_RECORD})")


def joined_text(said: str, more: str) -> str:
    """Two texts as one, each kept word for word."""
    said, more = said.strip(), more.strip()
    if not said or not more:
        return said or more
    return f"{said}{' ' if said.endswith(('.', '!', '?')) else '. '}{more}"


def _joined_source(held: str, new: str) -> str:
    """The source of the person's record once a fact from *new* is in it: a document's or Google's only while all
    of it is, so removing the document or disconnecting Google never takes what came from elsewhere."""
    from row_bot.google_content import is_google_source, merged_source

    def goes_with_its_source(source: str) -> bool:
        return source.startswith("document:") or is_google_source(source)

    if held == new or not goes_with_its_source(held):
        return held
    if is_google_source(held) and is_google_source(new):
        return merged_source(held, new)
    return "live" if goes_with_its_source(new) else new


def merged_memory_source(kept: dict, folded: dict) -> str | None:
    """The source of a memory another is folded into, None when it stays as it is. One known only from Google stops
    being so once anything else is in it: disconnecting Google never takes that."""
    from row_bot.google_content import is_google_source

    held = str(kept.get("source") or "")
    source = _joined_source(held, str(folded.get("source") or "")) if is_google_source(held) else held
    return None if source == held else source


def save_entity(
    entity_type: str,
    subject: str,
    description: str = "",
    *,
    aliases: str = "",
    tags: str = "",
    properties: dict | None = None,
    source: str = "live",
    entity_id: str | None = None,
    expected_user: dict | None = None,
    validate: Callable[[], None] | None = None,
) -> dict:
    """Create a new entity in the knowledge graph.

    Parameters
    ----------
    entity_type : str
        Category / type (e.g. person, fact, preference).
    subject : str
        Short identifier — a name, topic, or title.
    description : str
        Free-text detail about the entity.
    aliases : str
        Comma-separated alternative names for entity resolution
        (e.g. "Mom, Mother, Mama").
    tags : str
        Comma-separated tags for search.
    properties : dict, optional
        Structured metadata as JSON-serialisable dict
        (e.g. {"birthday": "1965-03-15", "phone": "+1-555-0199"}).
    source : str
        Origin: 'live' or 'extraction'.

    Returns
    -------
    dict  with all entity columns.
    """
    entity_type = entity_type.lower().strip()
    if entity_type not in VALID_ENTITY_TYPES:
        raise ValueError(
            f"Invalid entity type '{entity_type}'. "
            f"Must be one of: {', '.join(sorted(VALID_ENTITY_TYPES))}"
        )

    strict_create = entity_id is not None or validate is not None
    canonical_user = _normalize_subject(subject) == "user"

    entity_id = entity_id or uuid.uuid4().hex[:12]
    now = datetime.now().isoformat()
    props_json = json.dumps(memory_origins.first(source.strip(), properties))

    conn = _get_conn()
    _subject = _sanitize_text(subject.strip())
    _description = _sanitize_text(description.strip())
    _aliases = _sanitize_text(aliases.strip())
    _tags = _sanitize_text(tags.strip())

    row = None
    try:
        if strict_create or canonical_user:
            conn.execute("BEGIN IMMEDIATE")
        if validate is not None:
            validate()
        if canonical_user:
            # Resolve both legacy and reviewed User creates under the same
            # SQLite writer admission. Never insert from an earlier read.
            def matches_user(subject_value, aliases_value):
                if strict_create and (len(subject_value or "") > 8192 or len(aliases_value or "") > 8192):
                    raise ValueError("Entity identity exceeds review budget")
                return int(any(_normalize_subject(value) == "user" for value in
                               [subject_value or "", *(aliases_value or "").split(",")]))
            conn.create_function("client_matches_user", 2, matches_user)
            if strict_create:
                deadline = time.monotonic() + 2.0
                conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1024 * 1024)
                conn.set_progress_handler(lambda: time.monotonic() >= deadline, 1000)
            current = conn.execute(
                "SELECT * FROM entities WHERE client_matches_user(subject,aliases) "
                "ORDER BY (entity_type='person') DESC,updated_at DESC,id LIMIT 1"
            ).fetchone()
            if strict_create:
                conn.set_progress_handler(None, 0)
                if (dict(current) if current else None) != expected_user:
                    raise ValueError("Canonical User changed after review")
                if current is not None:
                    if validate is not None:
                        validate()
                    return dict(current)
            elif current is not None:
                old_desc = current["description"] or ""
                new_desc = description.strip()
                merged = old_desc
                if new_desc and new_desc.lower() not in old_desc.lower():
                    merged = joined_text(old_desc, new_desc)
                entity_id = current["id"]
                told = memory_origins.after(dict(current), None, text_changed=merged != old_desc,
                                            origin=memory_origins.of_new(source.strip(), properties))
                conn.execute("UPDATE entities SET description=?,entity_type='person',source=?,updated_at=?,"
                             "properties=? WHERE id=?",
                             (_sanitize_text(merged.strip()), _joined_source(current["source"] or "", source.strip()),
                              now, current["properties"] if told is None else json.dumps(told), entity_id))
                row = conn.execute("SELECT * FROM entities WHERE id=?", (entity_id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO entities "
                "(id, entity_type, subject, description, aliases, tags, properties, source, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (entity_id, entity_type, _subject, _description,
                 _aliases, _tags, props_json, source.strip(), now, now),
            )
        if validate is not None:
            validate()
        conn.commit()
    finally:
        conn.close()

    entity = {
        "id": entity_id,
        "entity_type": entity_type,
        "subject": _subject,
        "description": _description,
        "aliases": _aliases,
        "tags": _tags,
        "properties": props_json,
        "source": source.strip(),
        "created_at": now,
        "updated_at": now,
    }

    if row is not None:
        entity = dict(row)
    _upsert_fts_entity(entity)

    # Update NetworkX

    # Update the vector index (skipped during batch extraction)
    if not _skip_reindex:
        _upsert_index(entity_id)

    # Wiki vault export (non-blocking, fire-and-forget)
    _wiki_export_entity(entity)

    return entity


def get_entity(entity_id: str) -> dict | None:
    """Fetch a single entity by ID."""
    conn = _get_conn()
    row = conn.execute("SELECT * FROM entities WHERE id = ?", (entity_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_entity(
    entity_id: str,
    description: str | None,
    *,
    subject: str | None = None,
    entity_type: str | None = None,
    aliases: str | None = None,
    tags: str | None = None,
    properties: dict | None = None,
    source: str | None = None,
    expected_updated_at: str | None = None,
    expected_entity: dict | None = None,
    validate: Callable[[], None] | None = None,
    origin: str | Iterable[str] | None = None,
) -> dict | None:
    """Update an existing entity's fields.

    Only ``description`` is required (None keeps the text as it is at the write).  Pass other kwargs to update
    those fields as well. Returns None if missing or an optional revision/snapshot
    changed. The full snapshot also protects properties updated without a timestamp.
    ``origin`` is whose words the change brings (``memory_origins``): a new text that doesn't say counts as nobody's
    the memory could be forgotten with.
    The person's own record keeps "User" among its names whatever it is renamed to, so there is never a second one.
    """
    now = datetime.now().isoformat()
    fields = ["updated_at = ?"]
    params: list = [now]
    if description is not None:
        fields.append("description = ?")
        params.append(_sanitize_text(description.strip()))
    if subject is not None or aliases is not None:
        renamed = get_entity(entity_id)
        if renamed is not None and is_the_person(renamed):
            names = {"subject": renamed["subject"] if subject is None else subject,
                     "aliases": (renamed["aliases"] or "") if aliases is None else aliases}
            if not is_the_person(names):
                aliases = ", ".join(name for name in (names["aliases"].strip().strip(","), "User") if name)

    if subject is not None:
        fields.append("subject = ?")
        params.append(_sanitize_text(subject.strip()))
    if entity_type is not None:
        et = entity_type.lower().strip()
        if et in VALID_ENTITY_TYPES:
            fields.append("entity_type = ?")
            params.append(et)
    if aliases is not None:
        fields.append("aliases = ?")
        params.append(_sanitize_text(aliases.strip()))
    if tags is not None:
        fields.append("tags = ?")
        params.append(_sanitize_text(tags.strip()))
    if source is not None:
        fields.append("source = ?")
        params.append(source.strip())

    revision_clause = " AND updated_at = ?" if expected_updated_at is not None else ""
    conn = _get_conn()
    try:
        # Read and written as one: what the memory was learned from is worked out from the row it changes.
        conn.execute("BEGIN IMMEDIATE")
        if validate is not None:
            validate()
        if expected_entity is not None:
            current = conn.execute("SELECT * FROM entities WHERE id = ?", (entity_id,)).fetchone()
            if current is None or dict(current) != expected_entity:
                return None
        before = conn.execute("SELECT * FROM entities WHERE id = ?", (entity_id,)).fetchone()
        if before is None:
            return None
        said = before["description"] or ""
        told = memory_origins.after(
            dict(before), properties, origin=origin,
            text_changed=description is not None and _sanitize_text(description.strip()) != said)
        if subject is not None:
            called = memory_origins.renamed(dict(before), _sanitize_text(subject.strip()),
                                            properties if told is None else told, origin)
            told = told if called is None else called
        if told is not None or properties is not None:
            fields.append("properties = ?")
            params.append(json.dumps(properties if told is None else told))
        params.append(entity_id)
        if expected_updated_at is not None:
            params.append(expected_updated_at)
        cur = conn.execute(
            f"UPDATE entities SET {', '.join(fields)} WHERE id = ?{revision_clause}",
            params,
        )
        row = None
        if cur.rowcount:
            row = conn.execute("SELECT * FROM entities WHERE id = ?", (entity_id,)).fetchone()
        if validate is not None:
            validate()
        conn.commit()
        if cur.rowcount == 0:
            return None
    finally:
        conn.close()

    if row:
        entity = dict(row)
        if description is not None:
            from row_bot import earlier_texts, unasked_changes

            earlier_texts.changed(entity_id, said, entity["description"] or "")
            unasked_changes.changed(entity)
        _upsert_fts_entity(entity)
        if not _skip_reindex:
            _upsert_index(entity_id)
        # Wiki vault export (non-blocking)
        _wiki_export_entity(entity)
        return entity
    return None


def update_entity_properties_pair(first: tuple[dict, dict], second: tuple[dict, dict], *,
                                  validate: Callable[[], None] | None = None) -> tuple[dict | None, dict | None]:
    """Publish two reviewed property changes atomically in the canonical store."""
    pairs = (first, second)
    if first[0]["id"] == second[0]["id"]:
        raise ValueError("Paired entity updates require distinct identities")
    conn = _get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if validate is not None:
            validate()
        for expected, _props in pairs:
            current = conn.execute("SELECT * FROM entities WHERE id=?", (expected["id"],)).fetchone()
            if current is None or dict(current) != expected:
                return None, None
        now = datetime.now().isoformat()
        for expected, props in pairs:
            if validate is not None:
                validate()
            conn.execute("UPDATE entities SET properties=?,updated_at=? WHERE id=?",
                         (json.dumps(memory_origins.same_text(expected, props)), now, expected["id"]))
        rows = tuple(dict(conn.execute("SELECT * FROM entities WHERE id=?", (expected["id"],)).fetchone())
                     for expected, _props in pairs)
        if validate is not None:
            validate()
        conn.commit()
    finally:
        conn.close()
    if not _skip_reindex and _projection_batch.get() is None:
        # Both rows committed together: publish their bounded work together,
        # rather than attempting incomplete one-row coverage twice.
        _publish_vector_projection(entity_ids={entity["id"] for entity in rows}, max_embeddings=2, incremental=True)
    for entity in rows:
        _upsert_fts_entity(entity)
        _wiki_export_entity(entity)
    return rows


def _memories_deleted(entities: Iterable[Any] = (), *, everything: bool = False) -> None:
    """What every delete tells others, with the rows as they were. Never raises into the deletion."""
    from row_bot import earlier_texts, unasked_changes

    rows = [entity for entity in entities if entity]
    earlier_texts.deleted(rows)
    unasked_changes.deleted(rows, everything=everything)
    _learning_memories_deleted(rows, everything=everything)


def _learning_memories_deleted(entities: Iterable[Any] = (), *, everything: bool = False) -> None:
    """Mark Learning's lessons whose ``self_knowledge`` memory was deleted (E5).

    Only when Learning has a store: otherwise one path check at most, and nothing
    else from Learning is imported. Never raises into the deletion.
    """

    try:
        ids = [
            str(entity["id"])
            for entity in entities
            if entity and str(entity["entity_type"] or "") == "self_knowledge"
        ]
        if not (everything or ids):
            return
        from row_bot import learning

        if not learning.store_exists():
            return
        from row_bot.learning.store import LearningStore

        store = LearningStore()
        if everything:
            store.mark_all_lesson_memories_deleted()
        else:
            store.mark_lesson_memories_deleted(ids)
    except Exception:
        logger.warning("Learning could not mark the lessons of deleted memories", exc_info=True)


def saved_ids() -> set[str]:
    conn = _get_conn()
    try:
        return {str(row[0]) for row in conn.execute("SELECT id FROM entities")}
    finally:
        conn.close()


def still_saved(ids: Iterable[str]) -> set[str]:
    """Which of these memories are saved now."""
    wanted = list(dict.fromkeys(ids))
    found: set[str] = set()
    conn = _get_conn()
    try:
        for start in range(0, len(wanted), 500):
            some = wanted[start:start + 500]
            found.update(str(row[0]) for row in conn.execute(
                f"SELECT id FROM entities WHERE id IN ({','.join('?' * len(some))})", some))
    finally:
        conn.close()
    return found


_OLD_TABLE = "memories_v35_backup"  # The memories as they were before the knowledge graph; same ids, never read.


def drop_deleted_text(there: set[str]) -> None:
    """Take out what memory.db keeps of memories that are gone (not in *there*): their rows in the old table, and
    their words in the search index, which marks an entry deleted and drops it only when it is tidied."""
    conn = _get_conn()
    try:
        if _has_table(conn, _OLD_TABLE):
            conn.execute("BEGIN IMMEDIATE")
            old = [str(row[0]) for row in conn.execute(
                f"SELECT id FROM {_OLD_TABLE} WHERE id NOT IN (SELECT id FROM entities)")]
            conn.executemany(f"DELETE FROM {_OLD_TABLE} WHERE id=?", [(item,) for item in old if item not in there])
            conn.commit()
        if _has_table(conn, _FTS_TABLE):
            conn.execute(f"INSERT INTO {_FTS_TABLE}({_FTS_TABLE}) VALUES('optimize')")
            conn.commit()
        _empty_write_ahead_log(conn)
    finally:
        conn.close()


#: memory.db's ``user_version`` once it has been compacted. In the file, so a restored older copy is compacted too.
_COMPACTED = 1


def compact_once() -> bool:
    """Rewrite memory.db once: versions before 5.6 left the words of deleted memories in its unused space, and only
    later deletes are overwritten. False, and logged, when the database was busy or the disk short; it is done
    only once it succeeded, so the next sweep tries again.

    ``VACUUM`` may give the memories other rowids, and the search index goes by them: it is checked in the same step.
    """
    try:
        conn = _get_conn()
        try:
            if conn.execute("PRAGMA user_version").fetchone()[0] >= _COMPACTED:
                return True
            # The new copy is written beside the old one before it replaces it.
            if shutil.disk_usage(os.path.dirname(DB_PATH)).free < 3 * os.path.getsize(DB_PATH):
                raise OSError(errno.ENOSPC, "not enough free space")
            _empty_write_ahead_log(conn)  # With a reader there now, the rewrite would only be done again.
            conn.execute("VACUUM")
            conn.execute("BEGIN IMMEDIATE")
            if _has_table(conn, _FTS_TABLE) and not _fts_rows_match(conn):
                _write_fts_rows(conn)
            conn.commit()
            _empty_write_ahead_log(conn)
            conn.execute(f"PRAGMA user_version={_COMPACTED}")
            return True
        finally:
            conn.close()
    except Exception as error:
        logger.warning("memory.db keeps the words of memories deleted long ago until the next sweep (%s)", error)
        return False


#: How long to try for, in seconds.
_LOG_WAIT = 1.0


def _empty_write_ahead_log(conn: sqlite3.Connection) -> None:
    """A memory export reads in one piece, so a delete tries for a second only, and the next sweep tries again."""
    conn.execute(f"PRAGMA busy_timeout={int(_LOG_WAIT * 1000)}")
    sqlite_cleanup.empty_log(conn)


def _empty_old_table(conn: sqlite3.Connection) -> None:
    if _has_table(conn, _OLD_TABLE):
        conn.execute(f"DELETE FROM {_OLD_TABLE}")


def delete_entity(entity_id: str, *, expected_updated_at: str | None = None) -> bool:
    """Delete an entity and its relations.  Returns True if deleted: with *expected_updated_at*, only when
    nothing changed it since."""
    # Capture entity data before deletion for wiki cleanup
    entity_data = get_entity(entity_id)

    conn = _get_conn()
    # FK CASCADE handles relations
    if expected_updated_at is None:
        cur = conn.execute("DELETE FROM entities WHERE id = ?", (entity_id,))
    else:
        cur = conn.execute("DELETE FROM entities WHERE id = ? AND updated_at = ?", (entity_id, expected_updated_at))
    conn.commit()
    conn.close()

    deleted = cur.rowcount > 0
    if deleted:
        _delete_fts_entity(entity_id)
        if not _skip_reindex:
            _remove_from_index(entity_id)
        # Wiki vault cleanup. The memory is deleted already, so a vault failure is logged, not raised: its
        # work row stays and the vault catches up.
        if entity_data:
            _memories_deleted([entity_data])
            try:
                _wiki_delete_entity(entity_data)
                _wiki_drop_from_indexes()
            except Exception as exc:
                logger.warning("The wiki article of a deleted memory was not retired yet (%s)", type(exc).__name__)
        memory_traces.clean_up()
    return deleted


_ENTITY_COLUMNS = ("id", "entity_type", "subject", "description", "aliases", "tags", "properties", "source",
                   "created_at", "updated_at")
_RELATION_COLUMNS = ("id", "source_id", "target_id", "relation_type", "confidence", "properties", "source",
                     "created_at", "updated_at")


def restore_entities(entities: Iterable[dict], relations: Iterable[dict] = (), *,
                     remove_relations: Iterable[str] = (), recall: dict[str, str] | None = None,
                     keep_existing: bool = False, validate: Callable[[], None] | None = None) -> list[dict]:
    """Put memories back exactly as they were saved (an Undo): every column of each row, by id.

    A row that still exists is overwritten (left alone, with its recall stamp, when ``keep_existing``), a
    deleted one inserted again; then the relations in
    ``remove_relations`` (by id) go, and ``relations`` come back by id when both ends exist and no equal
    edge was saved since. ``recall`` puts back recall stamps. One transaction; returns the rows as saved.
    """
    rows = [{column: entity[column] for column in _ENTITY_COLUMNS} for entity in entities]
    conn = _get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if validate is not None:
            validate()
        if keep_existing:
            existing = _stored_ids(conn, "entities", [row["id"] for row in rows])
            rows = [row for row in rows if row["id"] not in existing]
            recall = {key: value for key, value in (recall or {}).items() if key not in existing}
        for row in rows:
            values = tuple(row[column] for column in _ENTITY_COLUMNS)
            if conn.execute("SELECT 1 FROM entities WHERE id=?", (row["id"],)).fetchone():
                conn.execute(f"UPDATE entities SET {', '.join(f'{c}=?' for c in _ENTITY_COLUMNS[1:])} WHERE id=?",
                             (*values[1:], row["id"]))
            else:
                conn.execute(f"INSERT INTO entities ({', '.join(_ENTITY_COLUMNS)}) "
                             f"VALUES ({', '.join('?' * len(_ENTITY_COLUMNS))})", values)
        for relation_id in remove_relations:
            conn.execute("DELETE FROM relations WHERE id=?", (relation_id,))
        for relation in relations:
            ends = conn.execute("SELECT COUNT(*) FROM entities WHERE id IN (?,?)",
                                (relation["source_id"], relation["target_id"])).fetchone()[0]
            if ends < (1 if relation["source_id"] == relation["target_id"] else 2):
                continue
            conn.execute(f"INSERT OR IGNORE INTO relations ({', '.join(_RELATION_COLUMNS)}) "
                         f"VALUES ({', '.join('?' * len(_RELATION_COLUMNS))})",
                         tuple(relation[column] for column in _RELATION_COLUMNS))
        for entity_id, recalled_at in (recall or {}).items():
            conn.execute("""INSERT INTO knowledge_recall_stamps(entity_id,recalled_at) SELECT id,? FROM entities
                WHERE id=? ON CONFLICT(entity_id) DO UPDATE SET recalled_at=excluded.recalled_at""",
                         (recalled_at, entity_id))
        if validate is not None:
            validate()
        conn.commit()
    finally:
        conn.close()
    for row in rows:
        _upsert_fts_entity(row)
        if not _skip_reindex:
            _upsert_index(row["id"])
        _wiki_export_entity(row)
    return rows


def _reviewed_catalog_revision(conn: sqlite3.Connection) -> str:
    """Match the unfiltered passive catalog revision inside write admission."""
    digest = hashlib.sha256()
    for row in conn.execute(
        "SELECT id,entity_type,subject,description,updated_at FROM entities ORDER BY id"
    ):
        item = {
            "id": str(row["id"]),
            "entity_type": str(row["entity_type"])[:64],
            "subject": str(row["subject"])[:256],
            "description": str(row["description"])[:1000],
            "updated_at": str(row["updated_at"])[:64],
            "truncated": any(
                len(str(row[name])) > bound
                for name, bound in (("entity_type", 64), ("subject", 256), ("description", 1000))
            ),
            "saved_state": "saved",
            "semantic_state": "unknown",
        }
        digest.update(json.dumps([item, True], sort_keys=True, ensure_ascii=True).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def delete_reviewed_entities(
    expected_revisions: dict[str, str] | None = None,
    *,
    catalog_revision: str | None = None,
    delete_all: bool = False,
    validate: Callable[[], None],
) -> dict[str, Any]:
    """Delete exact reviewed rows atomically, then report derived cleanup truthfully."""
    expected_revisions = dict(expected_revisions or {})
    if delete_all == bool(expected_revisions) or len(expected_revisions) > 100:
        raise ValueError("invalid_knowledge_maintenance")
    conn = _get_conn()
    captured: list[dict[str, Any]] = []
    stale: list[str] = []
    missing: list[str] = []
    try:
        conn.execute("BEGIN IMMEDIATE")
        validate()
        if delete_all:
            if not isinstance(catalog_revision, str) or _reviewed_catalog_revision(conn) != catalog_revision:
                raise ValueError("knowledge_changed")
            captured = [dict(row) for row in conn.execute("SELECT * FROM entities ORDER BY id")]
            conn.execute("DELETE FROM relations")
            conn.execute("DELETE FROM entities")
            _empty_old_table(conn)
        else:
            for identifier, revision in expected_revisions.items():
                row = conn.execute("SELECT * FROM entities WHERE id=?", (identifier,)).fetchone()
                if row is None:
                    missing.append(identifier)
                    continue
                entity = dict(row)
                current = hashlib.sha256(
                    json.dumps(entity, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
                ).hexdigest()
                if current != revision:
                    stale.append(identifier)
                    continue
                captured.append(entity)
            conn.executemany("DELETE FROM entities WHERE id=?", [(row["id"],) for row in captured])
        validate()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    global _graph_ready
    with _graph_lock:
        _graph_ready = False
    _memories_deleted(captured, everything=delete_all)
    cleanup = {"lexical_index": "completed", "vector_index": "completed", "wiki": "completed"}
    if delete_all:
        try:
            rebuild_fts_index()
        except Exception:
            cleanup["lexical_index"] = "failed"
        try:
            if not _skip_reindex:
                rebuild_index()
            else:
                cleanup["vector_index"] = "skipped"
        except Exception:
            cleanup["vector_index"] = "failed"
        try:
            from row_bot import wiki_vault

            wiki_vault.clear_wiki_folder(captured)
        except Exception:
            cleanup["wiki"] = "failed"
    else:
        cleanup = _cleanup_deleted(captured)
    memory_traces.clean_up()
    return {
        "deleted": [str(row["id"]) for row in captured],
        "stale": stale,
        "missing": missing,
        "cleanup": cleanup,
    }


def _cleanup_deleted(captured: list[dict[str, Any]]) -> dict[str, str]:
    """Take deleted memories out of the word index, search and the Markdown copy; say what didn't go."""
    cleanup = {"lexical_index": "completed", "vector_index": "completed", "wiki": "completed"}
    for entity in captured:
        try:
            _delete_fts_entity(str(entity["id"]))
        except Exception:
            cleanup["lexical_index"] = "failed"
        # What can't go now is done later by itself, so it is no failure to tell the person about.
        if _skip_reindex or not _remove_from_index(str(entity["id"])):
            cleanup["vector_index"] = "skipped"
        try:
            _wiki_delete_entity(entity)
        except Exception:
            cleanup["wiki"] = "failed"
    try:
        _wiki_drop_from_indexes()
    except Exception:
        cleanup["wiki"] = "failed"
    return cleanup


_FORGET_ID = re.compile(r"[0-9a-f]{32}")


def _forget_folder() -> pathlib.Path:
    return kept_copies.folder(kept_copies.FORGOTTEN)


def _source_key(kind: str, source_id: str) -> str:
    """A kept copy's name starts with its source's key, so one chat's copies are found without opening others'."""
    return hashlib.sha256(f"{kind}:{source_id}".encode()).hexdigest()[:16]


def _held_path(hold_id: str) -> pathlib.Path | None:
    """The kept copy of one forget, or ``None`` when there is none (it ran out, was deleted or never was)."""
    folder = _forget_folder()
    if not folder.is_dir():
        return None
    # The first builds with a forget named a copy by its id alone.
    for entry in (*folder.glob(f"*-{hold_id}.json"), folder / f"{hold_id}.json"):
        if entry.is_symlink():
            raise ValueError("knowledge_operation_unavailable")
        if entry.is_file():
            return entry
    return None


def _release_replaced(conn: sqlite3.Connection, gone: Collection[str]) -> list[dict[str, Any]]:
    """The memories that only the *gone* ones replaced are in use again, or point to what replaced those: nothing
    stays hidden behind a memory that isn't there. In the caller's transaction; what each was, for an Undo."""
    from row_bot import memory_evolution

    released = []
    for row, successor in memory_evolution.left_replaced(conn, gone):
        properties = memory_evolution.get_properties(row)
        kept = memory_origins.same_text(row, memory_evolution.released_properties(row, successor))
        was = {key: properties.get(key) for key in ("status", "superseded_by", "evolution_reason")}
        now = datetime.now().isoformat()
        conn.execute("UPDATE entities SET properties=?,updated_at=? WHERE id=?",
                     (json.dumps(kept), now, row["id"]))
        released.append({"id": row["id"], "was": was, "updated_at": now})
    return released


def _released(released: list[dict[str, Any]], *, source: str) -> None:
    """After the commit: search, the vault and the history learn that these are in use again. What was to go is gone
    already, so none of it fails that."""
    from row_bot import memory_evolution

    for item in released:
        entity = get_entity(item["id"])
        if entity is None:
            continue
        try:
            _upsert_fts_entity(entity)
            if not _skip_reindex:
                _upsert_index(entity["id"])
            _wiki_export_entity(entity)
            memory_evolution.append_journal(
                "set_status", entity_id=entity["id"], actor="system", source=source, old_status="superseded",
                reason="The memory that replaced it was removed",
                new_status=memory_evolution.get_properties(entity).get("status"))
        except Exception as error:
            logger.warning("A memory in use again couldn't be listed for search (%s)", type(error).__name__)


def forget_reviewed_source(kind: str, source_id: str, *, selection_revision: str, hold_id: str,
                           validate: Callable[[], None]) -> dict[str, Any]:
    """Forget what Row-Bot learned from one chat or one document, exactly as reviewed (5.6 F2).

    The selection is read again inside the write transaction and must match the reviewed one, or nothing
    changes (``knowledge_changed``). Before the delete commits, a kept copy of every forgotten row, its links and
    recall stamps is written to the data folder, so :func:`bring_back_forgotten` can put them back exactly.
    """
    from row_bot import knowledge_views, unasked_changes

    if not _FORGET_ID.fullmatch(hold_id):
        raise ValueError("invalid_knowledge_maintenance")
    path = _forget_folder() / f"{_source_key(kind, source_id)}-{hold_id}.json"
    conn = _get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        validate()
        selection = knowledge_views.source_selection(conn, kind, source_id)
        if selection.revision != selection_revision:
            raise ValueError("knowledge_changed")
        ids = [row["id"] for row in selection.entities]
        marks = ",".join("?" * len(ids))
        attached = [dict(row) for row in conn.execute(
            f"SELECT * FROM relations WHERE source_id IN ({marks}) OR target_id IN ({marks})", (*ids, *ids))
        ] if ids else []
        recall = {str(row[0]): str(row[1]) for row in conn.execute(
            f"SELECT entity_id, recalled_at FROM knowledge_recall_stamps WHERE entity_id IN ({marks})", ids)
        } if ids and _has_table(conn, "knowledge_recall_stamps") else {}
        released = _release_replaced(conn, ids)
        now = kept_copies.now()
        kept_copies.write(path, {
            "schema_version": 1, "hold_id": hold_id, "kind": kind, "source_id": source_id, "released": released,
            "forgotten_at": now, "undo_until": now + kept_copies.KEEP_SECONDS, "status": "held",
            "entity_count": len(selection.entities), "link_count": len(selection.links),
            "entities": list(selection.entities), "relations": [*attached, *selection.links], "recall": recall,
        })
        conn.executemany("DELETE FROM relations WHERE id=?", [(row["id"],) for row in selection.links])
        conn.executemany("DELETE FROM entities WHERE id=?", [(identifier,) for identifier in ids])
        validate()
        conn.commit()
    except BaseException:
        conn.rollback()
        path.unlink(missing_ok=True)
        raise
    finally:
        conn.close()
    global _graph_ready
    with _graph_lock:
        _graph_ready = False
    captured = list(selection.entities)
    _memories_deleted(captured)
    unasked_changes.source_gone(source_id)
    cleanup = _cleanup_deleted(captured)
    _released(released, source=f"{kind}:{source_id}")
    try:
        from row_bot import memory_evolution

        memory_evolution.append_journal(
            "forgotten_by_source", entity_ids=ids[:200], actor="manual", source=f"{kind}:{source_id}",
            reason=f"Forgot what Row-Bot learned from this {kind}", details={"hold_id": hold_id})
    except Exception:
        logger.debug("The forget couldn't be journaled", exc_info=True)
    return {"deleted": ids, "links_deleted": len(selection.links), "stale": [], "missing": [], "cleanup": cleanup,
            "undo_until": datetime.fromtimestamp(now + kept_copies.KEEP_SECONDS).isoformat(timespec="seconds")}


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _stored_ids(conn: sqlite3.Connection, table: str, ids: list[str]) -> set[str]:
    return {identifier for identifier in ids
            if conn.execute(f"SELECT 1 FROM {table} WHERE id=?", (identifier,)).fetchone()}


def _is_back(conn: sqlite3.Connection, held: dict[str, Any]) -> bool:
    """Whether everything a copy holds is in the store: brought back, though the copy couldn't be made a note."""
    for table in ("entities", "relations"):
        if ids := [str(row["id"]) for row in held.get(table) or []]:
            return len(_stored_ids(conn, table, ids)) == len(set(ids))
    return False


def bring_back_forgotten(hold_id: str, *, validate: Callable[[], None] | None = None) -> dict[str, Any]:
    """Undo a forget-by-source: put back exactly the rows, links and recall stamps it kept. Twice is once."""
    if not isinstance(hold_id, str) or not _FORGET_ID.fullmatch(hold_id):
        raise ValueError("knowledge_operation_unavailable")
    path = _held_path(hold_id)
    if path is None:
        raise ValueError("knowledge_undo_expired")
    try:
        held = kept_copies.read(path)
    except FileNotFoundError:
        raise ValueError("knowledge_undo_expired") from None
    except OSError:
        raise ValueError("knowledge_operation_unavailable") from None
    if held is None or held.get("hold_id") != hold_id:
        raise ValueError("knowledge_undo_expired")  # Nothing in it can come back: the copy is as good as gone.
    if held.get("status") == "restored":
        return {"status": "restored", "restored_count": int(held.get("entity_count") or 0)}
    if kept_copies.is_over(held):
        raise ValueError("knowledge_undo_expired")
    entities = held.get("entities") or []
    # A forgotten memory that is in the store came back before: what it says now stays.
    restore_entities(entities, held.get("relations") or [], recall=held.get("recall") or {}, keep_existing=True,
                     validate=validate)
    _replace_again(held.get("released") or [])
    # Brought back, the memories are in the store again: the copy keeps only a note, so a second Undo is once.
    try:
        kept_copies.write(path, {
            "schema_version": 1, "hold_id": hold_id, "kind": held.get("kind"), "source_id": held.get("source_id"),
            "status": "restored", "entity_count": len(entities), "undo_until": held["undo_until"]})
    except OSError as error:  # They are back all the same; the copy goes with its 30 days.
        logger.warning("The kept copy %s couldn't be made a note (%s)", path.name, type(error).__name__)
    try:
        from row_bot import memory_evolution

        memory_evolution.append_journal(
            "forget_undone", entity_ids=[row["id"] for row in entities][:200], actor="manual",
            source=f"{held.get('kind')}:{held.get('source_id')}", reason="The forget was undone",
            details={"hold_id": hold_id})
    except Exception:
        logger.debug("The undo couldn't be journaled", exc_info=True)
    return {"status": "restored", "restored_count": len(entities)}


def _replace_again(released: list[dict[str, Any]]) -> None:
    """An Undo: the memories the forget put in use again are replaced as before, unless something changed them since."""
    from row_bot import memory_evolution

    for item in released:
        entity = get_entity(str(item.get("id") or ""))
        was = item.get("was")
        if entity is None or entity["updated_at"] != item.get("updated_at") or not isinstance(was, dict):
            continue
        properties = memory_evolution.get_properties(entity)
        for key, value in was.items():
            if value is None:
                properties.pop(key, None)
            else:
                properties[key] = value
        update_entity(entity["id"], None, properties=properties, expected_updated_at=entity["updated_at"])


def forgotten_copies(kind: str, source_id: str) -> list[dict[str, Any]]:
    """The kept copies of one chat's or document's forgets that can still be brought back, newest first. Only
    their counts and times: what they hold is read by Undo alone."""
    folder = _forget_folder()
    if not folder.is_dir():
        return []
    found = []
    conn = _get_conn()
    first_builds = (entry for entry in folder.glob("*.json") if _FORGET_ID.fullmatch(entry.stem))
    try:
        for entry in (*folder.glob(f"{_source_key(kind, source_id)}-*.json"), *first_builds):
            try:
                if entry.is_symlink() or not _FORGET_ID.fullmatch(entry.stem.rpartition("-")[2]):
                    continue
                held = kept_copies.read(entry)
            except OSError:
                continue
            # Only left out, never rewritten here: a forget writes its copy just before its rows go.
            if (held is None or held.get("status") != "held" or held.get("kind") != kind
                    or held.get("source_id") != source_id or kept_copies.is_over(held) or _is_back(conn, held)):
                continue
            found.append({"hold_id": str(held["hold_id"]),
                          "entity_count": int(held.get("entity_count", len(held.get("entities") or []))),
                          "link_count": int(held.get("link_count") or 0),
                          "forgotten_at": float(held.get("forgotten_at") or 0),
                          "undo_until": float(held["undo_until"]),
                          "dated": not kept_copies.is_far_ahead(held)})
    finally:
        conn.close()
    return sorted(found, key=lambda item: item["forgotten_at"], reverse=True)


def forgotten_copy_entities(hold_id: str) -> list[dict[str, Any]] | None:
    """The memories one kept copy holds, or ``None`` when it is gone. Reads only."""
    if not isinstance(hold_id, str) or not _FORGET_ID.fullmatch(hold_id):
        raise ValueError("knowledge_operation_unavailable")
    path = _held_path(hold_id)
    if path is None:
        return None
    return [row for row in (kept_copies.read(path) or {}).get("entities") or []
            if isinstance(row, dict) and row.get("id")]


def _delete_vault_copies_now(entities: list[dict[str, Any]]) -> dict[str, list[str]]:
    """The wiki vault's copies of forgotten memories go today too. Names what stays for the person to delete, and the
    vault folders that aren't connected. Raises when a copy that should go is still there."""
    if not entities:
        return {"stays": [], "away": []}
    from row_bot import wiki_vault

    left = wiki_vault.delete_copies_now([str(row["id"]) for row in entities])
    if left.failed:
        raise OSError("A vault copy is in use")
    return {"stays": list(dict.fromkeys(left.stay + left.edited)), "away": left.away}


def delete_forgotten_copy(hold_id: str) -> dict[str, Any]:
    """Delete a forget's kept copy now, before its 30 days, and what the wiki vault kept of the same memories: what
    was forgotten can't be brought back after this. Twice is once.

    The vault goes first: while anything there is still in use, the copy here stays and is offered again."""
    if not isinstance(hold_id, str) or not _FORGET_ID.fullmatch(hold_id):
        raise ValueError("knowledge_operation_unavailable")
    path = _held_path(hold_id)
    if path is None:
        return {"status": "deleted", "stays": [], "away": []}
    try:
        held = kept_copies.read(path) or {}
        vault = _delete_vault_copies_now(forgotten_copy_entities(hold_id) or [])
    except Exception as error:
        logger.warning("The copy of a forget couldn't be deleted yet (%s)", type(error).__name__)
        raise ValueError("knowledge_copy_not_deleted") from None
    # Then Row-Bot's own records: when they can't be written now, the copy stays and the person can try again.
    if not memory_traces.clean_up(releasing=hold_id) or not kept_copies.remove(path):
        raise ValueError("knowledge_copy_not_deleted")
    try:
        from row_bot import memory_evolution

        memory_evolution.append_journal(
            "forget_copy_deleted", entity_ids=[], actor="manual",
            source=f"{held.get('kind')}:{held.get('source_id')}", reason="The copy kept for Undo was deleted",
            details={"hold_id": hold_id})
    except Exception:
        logger.debug("The copy's deletion couldn't be journaled", exc_info=True)
    return {"status": "deleted", **vault}


def delete_entities_by_source(source: str, *, retry_entities: list[dict] | None = None,
                              validate: Callable[[], None] | None = None) -> int:
    """Delete all entities (and their relations via FK CASCADE) matching *source*.

    Of a document's memories only those go that forgetting it takes (``DOCUMENT_ALONE``), and its own entry; the
    others stay, and are the document's no longer. Re-syncs the NetworkX graph and rebuilds the vector index once at
    the end.
    Returns the number of entities deleted. A durable removal owner may supply
    previously captured entities to retry projection/wiki cleanup after commit.
    """
    from row_bot import unasked_changes

    conn = _get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if validate is not None:
            validate()
        kept: list[sqlite3.Row] = []
        if source.startswith("document:"):
            goes = f"({DOCUMENT_ALONE} OR source=? AND {memory_origins.DOCUMENT_ENTRY})"
            rows = conn.execute(f"SELECT * FROM entities WHERE {goes}", (source,) * 3).fetchall()
            kept = conn.execute(f"SELECT * FROM entities WHERE (source=? OR {memory_origins.AMONG})"
                                f" AND NOT COALESCE({goes},0)", (source,) * 5).fetchall()
        else:  # Google's: all of it goes, as disconnecting says.
            rows = conn.execute("SELECT * FROM entities WHERE source = ?", (source,)).fetchall()
        if not rows and not kept and retry_entities is None:
            unasked_changes.source_gone(source, source.partition(":")[2])
            return 0

        from row_bot import wiki_vault
        if retry_entities is not None:
            captured = {str(entity["id"]): entity for entity in retry_entities}
            for row in rows:
                expected = captured.get(str(row["id"]))
                if expected is None or expected.get("wiki_revision") != wiki_vault._source_revision(dict(row)):
                    raise ValueError("Derived knowledge changed after removal capture; preserve for review")

        current_ids = [row["id"] for row in rows]
        for row in kept:
            label, properties = memory_origins.without(dict(row), source)
            conn.execute("UPDATE entities SET source=?,properties=? WHERE id=?",
                         (label, json.dumps(properties), row["id"]))
        cleanup_entities = {}
        for entity in retry_entities or []:
            current = conn.execute("SELECT source FROM entities WHERE id=?", (str(entity["id"]),)).fetchone()
            if current is None or current[0] == source:
                cleanup_entities[str(entity["id"])] = entity
        cleanup_entities.update({str(row["id"]): dict(dict(row), wiki_revision=wiki_vault._source_revision(dict(row)))
                                 for row in rows})
        conn.executemany("DELETE FROM entities WHERE id=?", [(key,) for key in current_ids])
        released = _release_replaced(conn, current_ids)
        # Also delete relations that reference this source (orphaned by other docs)
        conn.execute("DELETE FROM relations WHERE source = ?", (source,))
        if validate is not None:
            validate()
        conn.commit()
    finally:
        conn.close()
    _memories_deleted(rows)
    unasked_changes.source_gone(source, source.partition(":")[2])
    _released(released, source=source)
    for entity in filter(None, (get_entity(row["id"]) for row in kept)):
        _wiki_export_entity(entity)

    # They are deleted: search catches up by itself, and nothing below waits for it.
    if validate is None:
        _remove_from_index("")
    else:
        def cancelled():
            validate()
            return False
        _remove_from_index("", cancelled=cancelled)
    durable = retry_entities is not None or validate is not None  # Its owner tries again.
    try:
        try:
            rebuild_fts_index(**({"validate": validate} if validate is not None else {}))
        except Exception as exc:  # Their words left that index with their rows.
            if durable:
                raise
            logger.warning("The word index wasn't written anew after a delete (%s)", type(exc).__name__)
        # Wiki vault cleanup
        for entity in cleanup_entities.values():
            if validate is not None:
                validate()
            if not durable:
                _wiki_delete_entity(entity)
            else:
                wiki_vault.delete_entity_md(entity, only_if_entity_absent=True,
                                           **({"validate": validate} if validate is not None else {}))
        if cleanup_entities:
            wiki_vault.drop_from_indexes(**({"validate": validate} if validate is not None else {}))
    except Exception as exc:
        if durable:
            raise
        logger.warning("The wiki articles of deleted memories were not all retired yet (%s)", type(exc).__name__)
    finally:
        memory_traces.clean_up()

    return len(current_ids)


def sources_with_prefix(prefix: str) -> list[str]:
    """Every distinct source, of an entity or a relation, that starts with *prefix* (taken literally)."""
    conn = _get_conn()
    try:
        pattern = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = conn.execute(
            "SELECT source FROM entities WHERE source LIKE ? ESCAPE '\\' "
            "UNION SELECT source FROM relations WHERE source LIKE ? ESCAPE '\\'",
            (pattern, pattern),
        ).fetchall()
    finally:
        conn.close()
    return sorted(str(row[0]) for row in rows)


def delete_entities_by_source_prefix(prefix: str) -> int:
    """Delete all entities whose source starts with *prefix* (e.g. ``'document:'``).

    Returns total entities deleted.
    """
    conn = _get_conn()
    sources = conn.execute(
        "SELECT DISTINCT source FROM entities WHERE source LIKE ?",
        (prefix + "%",),
    ).fetchall()
    conn.close()

    total = 0
    with memory_traces.together():
        for (src,) in sources:
            total += delete_entities_by_source(src)
    return total


def entities_with_property(key: str, values: list[str]) -> list[dict]:
    """The entities whose ``properties[key]`` is one of *values* (a memory's project, for one)."""
    if not values:
        return []
    conn = _get_conn()
    try:
        rows = conn.execute(
            f"SELECT * FROM entities WHERE json_valid(properties) "
            f"AND json_extract(properties, ?) IN ({', '.join('?' * len(values))})",
            (f"$.{key}", *values),
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def held_for_review(entity_type: str | None = None,
                    accept: Callable[[dict], bool] | None = None) -> list[dict]:
    """The memories that wait for the person's review (of one type, and that *accept* takes, when given)."""
    from row_bot.memory_evolution import on_hold

    kind = (entity_type or "").lower().strip()
    return [entity for entity in entities_with_property("status", ["needs_review"])
            if on_hold(entity) and kind in ("", entity["entity_type"]) and (accept is None or accept(entity))]


def list_entities(
    entity_type: str | None = None,
    limit: int = 50,
    accept: Callable[[dict], bool] | None = None,
) -> list[dict]:
    """List entities, optionally filtered by type: the newest *limit* (that *accept* takes, when given)."""
    conn = _get_conn()
    if entity_type:
        entity_type = entity_type.lower().strip()
        rows = conn.execute(
            "SELECT * FROM entities WHERE entity_type = ? ORDER BY updated_at DESC LIMIT ?",
            (entity_type, limit if accept is None else -1),
        )
    else:
        rows = conn.execute(
            "SELECT * FROM entities ORDER BY updated_at DESC LIMIT ?",
            (limit if accept is None else -1,),
        )
    entities = list(itertools.islice(filter(accept, map(dict, rows)), limit))
    conn.close()
    return entities


def iter_entities_snapshot(
    entity_type: str | None = None, *, batch_size: int = 256,
) -> Iterator[dict]:
    """Yield a complete, consistent SQLite snapshot in bounded read batches."""
    if not 1 <= batch_size <= 1000:
        raise ValueError("batch_size must be between 1 and 1000")
    conn = _get_conn()
    try:
        conn.execute("BEGIN")
        if entity_type:
            cursor = conn.execute(
                "SELECT * FROM entities WHERE entity_type = ? ORDER BY id",
                (entity_type.lower().strip(),),
            )
        else:
            cursor = conn.execute("SELECT * FROM entities ORDER BY id")
        while rows := cursor.fetchmany(batch_size):
            for row in rows:
                yield dict(row)
    finally:
        conn.close()


def list_entity_summaries(
    entity_type: str | None = None,
    *,
    limit: int = 50,
    offset: int = 0,
    description_chars: int = 500,
) -> list[dict]:
    """Return lightweight entity rows for list UIs.

    The summary keeps audit/status properties but avoids returning full
    descriptions by default, so Settings can render browse rows without
    building a large component tree or moving large text payloads.
    """

    conn = _get_conn()
    desc_len = max(0, int(description_chars or 0))
    if entity_type:
        entity_type = entity_type.lower().strip()
        rows = conn.execute(
            """
            SELECT id, entity_type, subject,
                   substr(description, 1, ?) AS description,
                   aliases, tags, source, created_at, updated_at, properties
            FROM entities
            WHERE entity_type = ?
            ORDER BY updated_at DESC
            LIMIT ? OFFSET ?
            """,
            (desc_len, entity_type, limit, offset),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT id, entity_type, subject,
                   substr(description, 1, ?) AS description,
                   aliases, tags, source, created_at, updated_at, properties
            FROM entities
            ORDER BY updated_at DESC
            LIMIT ? OFFSET ?
            """,
            (desc_len, limit, offset),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def list_entity_subjects(entity_ids: list[str] | tuple[str, ...] | set[str]) -> dict[str, str]:
    """Return subjects for the requested entity ids using one bounded lookup."""

    ids = [str(entity_id).strip() for entity_id in entity_ids if str(entity_id).strip()]
    ids = list(dict.fromkeys(ids))[:100]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    conn = _get_conn()
    rows = conn.execute(
        f"SELECT id, subject FROM entities WHERE id IN ({placeholders})",
        ids,
    ).fetchall()
    conn.close()
    return {str(row["id"]): str(row["subject"] or "") for row in rows}


def count_entities() -> int:
    """Return total number of stored entities."""
    conn = _get_conn()
    count = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    conn.close()
    return count


def search_entities(
    query: str,
    entity_type: str | None = None,
    limit: int = 20,
    accept: Callable[[dict], bool] | None = None,
) -> list[dict]:
    """Keyword search across subject, description, aliases, and tags: the newest *limit* (that *accept* takes, when
    given)."""
    conn = _get_conn()
    sql = (
        "SELECT * FROM entities WHERE "
        "(subject LIKE ? OR description LIKE ? OR aliases LIKE ? OR tags LIKE ?)"
    )
    params: list = [f"%{query}%"] * 4

    if entity_type:
        entity_type = entity_type.lower().strip()
        sql += " AND entity_type = ?"
        params.append(entity_type)

    sql += " ORDER BY updated_at DESC LIMIT ?"
    params.append(limit if accept is None else -1)

    entities = list(itertools.islice(filter(accept, map(dict, conn.execute(sql, params))), limit))
    conn.close()
    return entities


def find_by_subject(
    entity_type: str | None,
    subject: str,
    accept: Callable[[dict], bool] | None = None,
) -> dict | None:
    """Find an entity by normalised subject (and optionally type).

    Deterministic SQL lookup — no embedding similarity.  Also checks
    the ``aliases`` field for alternative name matches.

    Returns the most recently updated match (that *accept* takes, when
    given), or None.
    """
    conn = _get_conn()
    if entity_type is not None:
        et = entity_type.lower().strip()
        rows = conn.execute(
            "SELECT * FROM entities WHERE entity_type = ? ORDER BY updated_at DESC",
            (et,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM entities ORDER BY updated_at DESC",
        ).fetchall()
    conn.close()

    norm = _normalize_subject(subject)

    matches = []
    for row in rows:
        row = dict(row)
        # Match on subject
        if _normalize_subject(row["subject"]) == norm:
            matches.append(row)
            continue
        # Match on aliases
        aliases = row.get("aliases", "")
        if aliases:
            for alias in aliases.split(","):
                if _normalize_subject(alias.strip()) == norm:
                    matches.append(row)
                    break

    if accept is not None:
        matches = [row for row in matches if accept(row)]
    if not matches:
        return None
    # For the canonical "User" entity, prefer person type
    if norm == "user":
        for m in matches:
            if m.get("entity_type") == "person":
                return m
    return matches[0]


# ── Auto-link helpers ────────────────────────────────────────────────────────

def _ensure_user_entity(*, validate: Callable[[], None] | None = None) -> str:
    """Return the ID of the canonical 'User' entity, creating it if needed."""
    if validate is not None:
        validate()
    existing = find_by_subject(None, "User")
    if existing:
        return existing["id"]
    entity = save_entity("person", "User", "The user of this system",
                         **({"validate":validate} if validate is not None else {}))
    return entity["id"]








def find_duplicate(
    entity_type: str,
    subject: str,
    description: str,
    threshold: float = 0.92,
) -> dict | None:
    """Find a near-duplicate entity by semantic similarity + subject match."""
    search_text = f"{entity_type} {subject} {description}"
    try:
        results = semantic_search(search_text, top_k=5, threshold=threshold)
    except Exception:
        return None
    norm_subj = _normalize_subject(subject)
    for e in results:
        if _normalize_subject(e.get("subject", "")) == norm_subj:
            return e
    return None


# ═════════════════════════════════════════════════════════════════════════════
# Relation CRUD
# ═════════════════════════════════════════════════════════════════════════════

def add_relation(
    source_id: str,
    target_id: str,
    relation_type: str,
    *,
    confidence: float = 1.0,
    properties: dict | None = None,
    source: str = "live",
    relation_id: str | None = None,
    expected_entities: tuple[dict, dict] | None = None,
    validate: Callable[[], None] | None = None,
) -> dict | None:
    """Create a directed relation (edge) between two entities.

    Parameters
    ----------
    source_id, target_id : str
        Entity IDs.  Both must exist.
    relation_type : str
        Open label — e.g. ``'father_of'``, ``'lives_in'``, ``'works_on'``.
    confidence : float
        0.0–1.0 confidence score (1.0 = certain).
    properties : dict, optional
        Extra structured metadata on the relation.
    source : str
        ``'live'`` or ``'extraction'``.

    Returns
    -------
    dict  with all relation columns, or ``None`` if either entity is missing.
    """
    # Block self-loops (entity pointing to itself)
    if source_id == target_id:
        logger.debug("Rejected self-loop relation: %s → %s", source_id, target_id)
        return None

    # Block vague/meaningless relation types
    _norm_check = normalize_relation_type(relation_type)
    if _norm_check in VAGUE_RELATION_TYPES:
        logger.debug(
            "Rejected vague relation type '%s': %s → %s",
            relation_type, source_id, target_id,
        )
        return None

    relation_type, swap = canonical_relation(relation_type)
    if swap:
        source_id, target_id = target_id, source_id
        if expected_entities is not None:
            expected_entities = (expected_entities[1], expected_entities[0])

    strict = expected_entities is not None or validate is not None
    conn = _get_conn()
    rel_id = relation_id or uuid.uuid4().hex[:12]
    now = datetime.now().isoformat()
    props_json = json.dumps(properties or {})
    confidence = max(0.0, min(1.0, confidence))

    # Warn on unknown relation types (but still accept to avoid breakage)
    if relation_type not in VALID_RELATION_TYPES:
        logger.warning(
            "Unknown relation type (%s → %s) — not in VALID_RELATION_TYPES",
            source_id, target_id,
        )

    try:
        if strict:
            conn.execute("BEGIN IMMEDIATE")
        if validate is not None:
            validate()
        endpoints = [conn.execute("SELECT * FROM entities WHERE id=?", (identifier,)).fetchone()
                     for identifier in (source_id, target_id)]
        if any(row is None for row in endpoints):
            return None
        if expected_entities is not None and tuple(dict(row) for row in endpoints) != expected_entities:
            return None
        if strict:
            existing = conn.execute("SELECT * FROM relations WHERE source_id=? AND target_id=? AND relation_type=?",
                                    (source_id, target_id, relation_type)).fetchone()
            if existing is not None:
                if validate is not None:
                    validate()
                return dict(existing)
        conn.execute(
            "INSERT INTO relations "
            "(id, source_id, target_id, relation_type, confidence, properties, source, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rel_id, source_id, target_id, relation_type, confidence,
             props_json, source, now, now),
        )
        if validate is not None:
            validate()
        conn.commit()
    except sqlite3.IntegrityError:
        if strict:
            raise
        # Legacy duplicate-edge contract is unchanged.
        return None
    finally:
        conn.close()

    rel = {
        "id": rel_id,
        "source_id": source_id,
        "target_id": target_id,
        "relation_type": relation_type,
        "confidence": confidence,
        "properties": props_json,
        "source": source,
        "created_at": now,
        "updated_at": now,
    }

    # Update NetworkX (use relation ID as edge key for deterministic removal)

    # Re-export both endpoints so .md Connections sections stay current
    for eid in (source_id, target_id):
        ent = get_entity(eid)
        if ent:
            _wiki_export_entity(ent)

    return rel


def get_relations(
    entity_id: str,
    direction: str = "both",
) -> list[dict]:
    """Get all relations involving an entity.

    Parameters
    ----------
    entity_id : str
        The entity to query.
    direction : str
        ``'outgoing'`` (entity is source), ``'incoming'`` (entity is target),
        or ``'both'`` (default).

    Returns
    -------
    list[dict]  — each dict has all relation columns plus ``peer_id`` and
    ``peer_subject`` for convenience.
    """
    conn = _get_conn()
    results = []

    if direction in ("outgoing", "both"):
        rows = conn.execute(
            "SELECT r.*, e.subject AS peer_subject FROM relations r "
            "JOIN entities e ON e.id = r.target_id "
            "WHERE r.source_id = ? ORDER BY r.updated_at DESC",
            (entity_id,),
        ).fetchall()
        for row in rows:
            d = dict(row)
            d["peer_id"] = d["target_id"]
            d["direction"] = "outgoing"
            results.append(d)

    if direction in ("incoming", "both"):
        rows = conn.execute(
            "SELECT r.*, e.subject AS peer_subject FROM relations r "
            "JOIN entities e ON e.id = r.source_id "
            "WHERE r.target_id = ? ORDER BY r.updated_at DESC",
            (entity_id,),
        ).fetchall()
        for row in rows:
            d = dict(row)
            d["peer_id"] = d["source_id"]
            d["direction"] = "incoming"
            results.append(d)

    conn.close()
    return results


def delete_relation(relation_id: str, *, expected_relation: dict | None = None,
                    expected_entities: tuple[dict, dict] | None = None,
                    validate: Callable[[], None] | None = None) -> bool:
    """Delete an exact relation, optionally guarded by edge/endpoint snapshots."""
    conn = _get_conn()
    try:
        if expected_relation is not None or expected_entities is not None or validate is not None:
            conn.execute("BEGIN IMMEDIATE")
        if validate is not None:
            validate()
        current = conn.execute("SELECT * FROM relations WHERE id=?", (relation_id,)).fetchone()
        if current is None:
            return False
        row = dict(current)
        if expected_relation is not None and row != expected_relation:
            return False
        if expected_entities is not None:
            endpoints = [conn.execute("SELECT * FROM entities WHERE id=?", (row[key],)).fetchone()
                         for key in ("source_id", "target_id")]
            if any(value is None for value in endpoints) or tuple(dict(value) for value in endpoints) != expected_entities:
                return False
        conn.execute("DELETE FROM relations WHERE id=?", (relation_id,))
        if validate is not None:
            validate()
        conn.commit()
    finally:
        conn.close()

    # Re-export both endpoints so .md Connections sections stay current
    for eid in (row["source_id"], row["target_id"]):
        ent = get_entity(eid)
        if ent:
            _wiki_export_entity(ent)

    return True


def is_relation(relation_id: str) -> bool:
    """Whether *relation_id* is a link between two memories."""
    conn = _get_conn()
    try:
        return conn.execute("SELECT 1 FROM relations WHERE id=?", (relation_id,)).fetchone() is not None
    finally:
        conn.close()


def count_relations() -> int:
    """Return total number of stored relations."""
    conn = _get_conn()
    count = conn.execute("SELECT COUNT(*) FROM relations").fetchone()[0]
    conn.close()
    return count


def list_relations(limit: int = 100) -> list[dict]:
    """List all relations with entity subjects for readability."""
    conn = _get_conn()
    rows = conn.execute(
        "SELECT r.*, "
        "  s.subject AS source_subject, "
        "  t.subject AS target_subject "
        "FROM relations r "
        "JOIN entities s ON s.id = r.source_id "
        "JOIN entities t ON t.id = r.target_id "
        "ORDER BY r.updated_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ═════════════════════════════════════════════════════════════════════════════
# Graph query helpers
# ═════════════════════════════════════════════════════════════════════════════

def get_neighbors(
    entity_id: str,
    hops: int = 1,
    direction: str = "both",
) -> list[dict]:
    """Return entities within *hops* of *entity_id* in the graph.

    Parameters
    ----------
    entity_id : str
    hops : int
        Number of edges to traverse (1 = immediate neighbors).
    direction : str
        ``'outgoing'``, ``'incoming'``, or ``'both'``.

    Returns list of entity dicts with an extra ``hop`` key.
    """
    g = _ensure_graph()
    if entity_id not in g:
        return []

    visited: dict[str, int] = {entity_id: 0}
    frontier = [entity_id]

    for depth in range(1, hops + 1):
        next_frontier = []
        for nid in frontier:
            neighbors = set()
            if direction in ("outgoing", "both"):
                neighbors.update(g.successors(nid))
            if direction in ("incoming", "both"):
                neighbors.update(g.predecessors(nid))
            for nbr in neighbors:
                if nbr not in visited:
                    visited[nbr] = depth
                    next_frontier.append(nbr)
        frontier = next_frontier

    results = []
    for nid, hop in visited.items():
        if nid == entity_id:
            continue
        node_data = g.nodes.get(nid, {})
        if node_data:
            entity = dict(node_data)
            entity["hop"] = hop
            results.append(entity)

    # Sort by hop distance, then by update time
    results.sort(key=lambda e: (e["hop"], e.get("updated_at", "")))
    return results


def get_shortest_path(
    source_id: str,
    target_id: str,
) -> list[dict] | None:
    """Return the shortest path between two entities as a list of entity dicts.

    Returns None if no path exists.  Uses the undirected view of the graph.
    """
    g = _ensure_graph()
    if source_id not in g or target_id not in g:
        return None

    try:
        path = nx.shortest_path(g.to_undirected(), source_id, target_id)
    except nx.NetworkXNoPath:
        return None

    return [dict(g.nodes[nid]) for nid in path if g.nodes.get(nid)]


def get_subgraph(entity_id: str, hops: int = 2) -> dict:
    """Extract a subgraph around an entity for visualisation.

    Returns
    -------
    dict with keys:
        ``nodes`` — list of entity dicts
        ``edges`` — list of relation dicts with source_subject/target_subject
    """
    g = _ensure_graph()
    if entity_id not in g:
        return {"nodes": [], "edges": []}

    neighbors = get_neighbors(entity_id, hops=hops)
    node_ids = {entity_id} | {n["id"] for n in neighbors}

    nodes = []
    center = g.nodes.get(entity_id)
    if center:
        nodes.append(dict(center))
    nodes.extend(neighbors)

    edges = []
    for u, v, data in g.edges(data=True):
        if u in node_ids and v in node_ids:
            edge = dict(data)
            edge["source_id"] = u
            edge["target_id"] = v
            edge["source_subject"] = g.nodes[u].get("subject", u)
            edge["target_subject"] = g.nodes[v].get("subject", v)
            edges.append(edge)

    return {"nodes": nodes, "edges": edges}


# ═════════════════════════════════════════════════════════════════════════════
# Mermaid export
# ═════════════════════════════════════════════════════════════════════════════

def _mermaid_safe(text: str) -> str:
    """Escape text for Mermaid labels."""
    return text.replace('"', "'").replace("\n", " ")[:50]


def to_mermaid(
    entity_id: str | None = None,
    hops: int = 2,
    max_nodes: int = 30,
    leave_out: Collection[str] = (),
) -> str:
    """Generate a Mermaid graph diagram.

    If *entity_id* is given, shows the local subgraph, without the entities
    in *leave_out*.  Otherwise shows the full graph (capped at *max_nodes*
    most-connected entities).

    Returns a Mermaid string like::

        graph LR
            a123["Mom (person)"] -->|mother_of| b456["User (person)"]
    """
    g = _ensure_graph()
    lines = ["graph LR"]

    if entity_id and entity_id in g:
        sub = get_subgraph(entity_id, hops=hops)
        nodes = [n for n in sub["nodes"] if n["id"] not in leave_out][:max_nodes]
        node_ids = {n["id"] for n in nodes}
        for n in nodes:
            label = _mermaid_safe(f"{n.get('subject', '?')} ({n.get('entity_type', '?')})")
            lines.append(f'    {n["id"]}["{label}"]')
        for e in sub["edges"]:
            if e.get("source_id") in node_ids and e.get("target_id") in node_ids:
                rel = _mermaid_safe(e.get("relation_type", "related"))
                lines.append(f'    {e["source_id"]} -->|{rel}| {e["target_id"]}')
    else:
        # Full graph, pick top N by degree
        degree_sorted = sorted(g.nodes, key=lambda n: g.degree(n), reverse=True)[:max_nodes]
        node_ids = set(degree_sorted)
        for nid in degree_sorted:
            data = g.nodes.get(nid, {})
            label = _mermaid_safe(f"{data.get('subject', '?')} ({data.get('entity_type', '?')})")
            lines.append(f'    {nid}["{label}"]')
        for u, v, data in g.edges(data=True):
            if u in node_ids and v in node_ids:
                rel = _mermaid_safe(data.get("relation_type", "related"))
                lines.append(f"    {u} -->|{rel}| {v}")

    return "\n".join(lines)


# ═════════════════════════════════════════════════════════════════════════════
# Memory decay & recall reinforcement
# ═════════════════════════════════════════════════════════════════════════════

def _decay_multiplier(entity: dict, recalled_at: str) -> float:
    """Return a decay factor (0.7–1.0) based on recency of access/update.

    Mimics human memory: recently accessed or updated memories stay vivid,
    while unused ones gradually fade.  Recalling a memory refreshes it
    (the *testing effect*); ``recalled_at`` is its recall stamp.

    * Within 7 days  → 1.0 (no decay)
    * 7–90 days      → linear from 1.0 → 0.7
    * 90+ days       → 0.7 (floor — never fully forgotten)
    """
    updated_at = entity.get("updated_at", "")

    # Use the most recent of recalled_at and updated_at
    fresh_ts = max(recalled_at, updated_at) if recalled_at else updated_at
    if not fresh_ts:
        return 0.7

    try:
        fresh_dt = datetime.fromisoformat(fresh_ts)
        days_old = (datetime.now() - fresh_dt).total_seconds() / 86400
    except (ValueError, TypeError):
        return 0.85

    if days_old <= 7:
        return 1.0
    if days_old >= 90:
        return 0.7
    # Linear decay: 1.0 at day 7 → 0.7 at day 90
    return 1.0 - 0.3 * (days_old - 7) / 83


def _touch_recalled(entity_ids: list[str]) -> None:
    """Stamp ``recalled_at`` for entities just recalled.

    This 'refreshes' memories in the decay system — mimicking how human
    memory strengthens through recall (the *testing effect*). The stamp is
    kept apart from the memory, so a recall is not a knowledge change.
    """
    if not entity_ids:
        return
    now = datetime.now().isoformat()
    conn = _get_conn()
    try:
        conn.executemany("""INSERT INTO knowledge_recall_stamps(entity_id,recalled_at)
            SELECT id,? FROM entities WHERE id=?
            ON CONFLICT(entity_id) DO UPDATE SET recalled_at=excluded.recalled_at""",
                         ((now, entity_id) for entity_id in entity_ids))
        conn.commit()
    finally:
        conn.close()


def touch_recalled(entity_ids: list[str]) -> None:
    """Public wrapper for reinforcing memories that were actually used."""
    _touch_recalled(entity_ids)


def recall_stamps(entity_ids: Iterable[str] | None = None) -> dict[str, str]:
    """Return when memories were last recalled, by ID (every stamp when ``entity_ids`` is None)."""
    conn = _get_conn()
    try:
        if entity_ids is None:
            rows = conn.execute("SELECT entity_id,recalled_at FROM knowledge_recall_stamps").fetchall()
        else:
            rows = conn.execute("""SELECT entity_id,recalled_at FROM knowledge_recall_stamps
                WHERE entity_id IN (SELECT value FROM json_each(?))""", (json.dumps(list(entity_ids)),)).fetchall()
    finally:
        conn.close()
    return {row[0]: row[1] for row in rows}


# ═════════════════════════════════════════════════════════════════════════════
# Graph-enhanced recall (used by agent.py auto-recall)
# ═════════════════════════════════════════════════════════════════════════════

_KEYWORD_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "about", "be", "by", "can",
    "do", "does", "for", "from", "have", "how", "i", "in", "is", "it",
    "me", "my", "of", "on", "or", "please", "tell", "that", "the", "this",
    "to", "was", "what", "when", "where", "who", "why", "with", "you",
}


def _keyword_terms(text: str) -> list[str]:
    import re

    return [
        term
        for term in re.findall(r"[a-z0-9][a-z0-9_-]*", _normalize_subject(text))
        if term not in _KEYWORD_STOPWORDS and len(term) > 1
    ]


def _split_csv_terms(value: str) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def _phrase_norm(value: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", (value or "").lower())
    return " ".join(tokens)


def _field_keyword_score(entity: dict, query: str) -> tuple[float, str]:
    """Return a field-aware lexical score and the strongest matched field."""
    query_norm = _normalize_subject(query)
    query_phrase = _phrase_norm(query)
    terms = _keyword_terms(query)
    if not query_norm and not query_phrase:
        return 0.0, ""

    subject = entity.get("subject", "") or ""
    subject_norm = _normalize_subject(subject)
    aliases = _split_csv_terms(entity.get("aliases", "") or "")
    tags = _split_csv_terms(entity.get("tags", "") or "")
    description_norm = _normalize_subject(entity.get("description", "") or "")

    names = [subject, *aliases]
    name_norms = [_normalize_subject(name) for name in names if name]
    name_phrases = [_phrase_norm(name) for name in names if name]

    if any(name and (name == query_norm or _phrase_norm(name) == query_phrase) for name in name_norms):
        return 0.98, "subject_or_alias_exact"
    in_query_lengths = [
        len(name.split())
        for name in name_phrases
        if name and f" {name} " in f" {query_phrase} "
    ]
    if in_query_lengths:
        return min(0.97, 0.90 + (0.02 * max(in_query_lengths))), "subject_or_alias_in_query"
    if subject_norm and query_norm in subject_norm:
        return 0.86, "subject_contains_query"

    tag_norms = [_phrase_norm(tag) for tag in tags]
    if any(tag and (tag == query_phrase or f" {tag} " in f" {query_phrase} ") for tag in tag_norms):
        return 0.78, "tag_exact"

    if terms:
        subject_terms = set(_keyword_terms(subject))
        alias_terms = set().union(*(set(_keyword_terms(alias)) for alias in aliases)) if aliases else set()
        tag_terms = set().union(*(set(_keyword_terms(tag)) for tag in tags)) if tags else set()
        desc_terms = set(_keyword_terms(entity.get("description", "") or ""))
        query_terms = set(terms)

        name_terms = subject_terms | alias_terms
        if name_terms and name_terms <= query_terms:
            return 0.82, "subject_or_alias_terms"
        if tag_terms and query_terms & tag_terms:
            return 0.68, "tag_terms"
        if name_terms:
            overlap = len(query_terms & name_terms) / max(1, len(name_terms))
            if overlap >= 0.5:
                return 0.50 + (0.15 * overlap), "subject_or_alias_partial"
        if desc_terms:
            overlap = len(query_terms & desc_terms) / max(1, len(query_terms))
            if overlap >= 0.75:
                return 0.36, "description_terms"
            if overlap >= 0.5:
                return 0.24, "description_partial"

    if query_norm and query_norm in description_norm:
        return 0.30, "description_phrase"
    return 0.0, ""


def _keyword_candidate_hits(query: str, limit: int, stamps: dict[str, str],
                            accept: Callable[[dict], bool] | None = None) -> list[dict]:
    """Return keyword candidates scored by matched field strength."""
    conn = _get_conn()
    rows = conn.execute("SELECT * FROM entities ORDER BY updated_at DESC").fetchall()
    conn.close()

    hits: list[dict] = []
    for row in rows:
        entity = dict(row)
        lexical_score, matched_field = _field_keyword_score(entity, query)
        if lexical_score <= 0:
            continue
        decay = _decay_multiplier(entity, stamps.get(entity["id"], ""))
        entity["score"] = round(lexical_score * decay, 4)
        entity["semantic_score"] = 0.0
        entity["lexical_score"] = round(lexical_score, 4)
        entity["decay_multiplier"] = round(decay, 4)
        entity["via"] = "keyword"
        entity["relations"] = []
        entity["retrieval_debug"] = {
            "matched_field": matched_field,
            "keyword_score": round(lexical_score, 4),
        }
        hits.append(entity)

    hits.sort(key=lambda m: m["score"], reverse=True)
    return list(itertools.islice(filter(accept, hits), limit))


def _merge_recall_candidate(result_by_id: dict[str, dict], candidate: dict) -> None:
    existing = result_by_id.get(candidate["id"])
    debug = candidate.setdefault("retrieval_debug", {})
    sources = debug.setdefault("sources", [])
    via = candidate.get("via")
    if via and via not in sources:
        sources.append(via)
    if existing is None:
        result_by_id[candidate["id"]] = candidate
        return

    existing_debug = existing.setdefault("retrieval_debug", {})
    existing_sources = existing_debug.setdefault("sources", [])
    for source in sources:
        if source not in existing_sources:
            existing_sources.append(source)

    # Each signal keeps its best value across the paths that found the memory (taken before a better
    # candidate replaces the fields below: a keyword hit must not erase the meaning score).
    best_scores = {
        key: max(float(existing.get(key, 0) or 0), float(candidate.get(key, 0) or 0))
        for key in ("semantic_score", "lexical_score", "bm25_score", "field_score", "decay_multiplier")
    }
    if candidate.get("score", 0) > existing.get("score", 0):
        preserved_sources = list(existing_sources)
        preserved_relations = existing.get("relations", [])
        preserved_debug = dict(existing_debug)
        existing.clear()
        existing.update(candidate)
        existing_debug = existing.setdefault("retrieval_debug", {})
        existing_debug.update(preserved_debug)
        existing_debug.update(debug)
        existing_debug["sources"] = list(dict.fromkeys(preserved_sources + sources))
        if preserved_relations and not existing.get("relations"):
            existing["relations"] = preserved_relations

    existing.update(best_scores)

    if len(existing_debug.get("sources", [])) > 1:
        existing["via"] = "hybrid"


def _expand_graph_recall_candidates(
    result_by_id: dict[str, dict],
    seeds: list[dict],
    *,
    hops: int,
    stamps: dict[str, str],
    accept: Callable[[dict], bool] | None = None,
) -> None:
    if not seeds or hops <= 0:
        return

    g = _ensure_graph()
    for seed in seeds:
        for nbr in get_neighbors(seed["id"], hops=hops):
            if nbr["id"] == seed["id"] or (accept is not None and not accept(nbr)):
                continue

            connecting_rels = []
            relation_confidences: list[float] = []
            if g.has_edge(seed["id"], nbr["id"]):
                for _ekey, edata in g[seed["id"]][nbr["id"]].items():
                    conf = float(edata.get("confidence", 1.0) or 1.0)
                    relation_confidences.append(conf)
                    connecting_rels.append({
                        "from": seed.get("subject", ""),
                        "to": nbr.get("subject", ""),
                        "type": edata.get("relation_type", "related"),
                        "confidence": conf,
                    })
            if g.has_edge(nbr["id"], seed["id"]):
                for _ekey, edata in g[nbr["id"]][seed["id"]].items():
                    conf = float(edata.get("confidence", 1.0) or 1.0)
                    relation_confidences.append(conf)
                    connecting_rels.append({
                        "from": nbr.get("subject", ""),
                        "to": seed.get("subject", ""),
                        "type": edata.get("relation_type", "related"),
                        "confidence": conf,
                    })

            relation_confidence = max(relation_confidences) if relation_confidences else 0.8
            nbr["semantic_score"] = 0.0
            nbr["lexical_score"] = 0.0
            nbr["decay_multiplier"] = round(_decay_multiplier(nbr, stamps.get(nbr["id"], "")), 4)
            nbr["score"] = round(seed.get("score", 0) * 0.5 * relation_confidence, 4)
            nbr["via"] = "graph"
            nbr["relations"] = connecting_rels
            nbr["retrieval_debug"] = {
                "seed_id": seed["id"],
                "seed_score": seed.get("score", 0),
                "relation_confidence": round(relation_confidence, 4),
                "sources": ["graph"],
            }
            _merge_recall_candidate(result_by_id, nbr)


def _with_room_for(wanted: Callable[[dict], bool], limit: int,
                   accept: Callable[[dict], bool] | None) -> Callable[[dict], bool]:
    """An ``accept`` for one step, best first: any *limit* memories, as without *wanted*, then only wanted ones. Given
    twice the places, the step keeps the best *limit* of both, and the others can still lead to a wanted one by a link."""
    taken = 0

    def take(entity: dict) -> bool:
        nonlocal taken
        if accept is not None and not accept(entity):
            return False
        taken += 1
        return taken <= limit or wanted(entity)

    return take


def _is_strong_lexical_seed(candidate: dict) -> bool:
    debug = candidate.get("retrieval_debug", {}) or {}
    matched_field = debug.get("matched_field", "")
    lexical_score = float(candidate.get("lexical_score", 0) or 0)
    if matched_field.startswith("subject_or_alias"):
        return lexical_score >= 0.65
    if matched_field.startswith("tag_"):
        return lexical_score >= 0.75
    return False


def retrieve_memory_candidates(
    query: str,
    *,
    top_k: int = 8,
    threshold: float = 0.30,
    hops: int = 1,
    max_results: int = 20,
    include_keyword: bool = True,
    diagnostics: dict[str, object] | None = None,
    accept: Callable[[dict], bool] | None = None,
    wanted: Callable[[dict], bool] | None = None,
) -> list[dict]:
    """Retrieve recall candidates without mutating ``recalled_at``.

    This is the safe path for auto-recall policy: candidates can be inspected,
    validated, and rejected without reinforcing memories the model never sees.

    A memory *accept* leaves out is left out of every step before that step keeps its best, so it never takes a
    place, and no link names it. The mean similarity is still taken over every memory.

    With *wanted* (one category, say) only those are returned, and closer memories of other kinds take no place from
    them in any step. Unlike one *accept* leaves out, another memory may still lead to a wanted one by a link.
    """
    room = 1 if wanted is None else 2

    def step_accept(limit: int) -> Callable[[dict], bool] | None:
        return accept if wanted is None else _with_room_for(wanted, limit, accept)

    query = (query or "").strip()
    if not query:
        return []

    if diagnostics is not None:
        diagnostics.update(
            {
                "semantic_status": "not_attempted",
                "semantic_fallback_code": "",
                "semantic_fallback_detail": "",
                "semantic_wait_ms": 0,
            }
        )
    result_by_id: dict[str, dict] = {}
    seeds: list[dict] = []
    similarity: dict = {}
    semantic_started = time.perf_counter()
    try:
        seeds = semantic_search(
            query,
            top_k=top_k * room,
            threshold=threshold,
            for_auto_recall=True,
            stats=similarity,
            accept=step_accept(top_k),
        )
        if diagnostics is not None:
            diagnostics["semantic_status"] = "used" if seeds else "no_matches"
            if "mean" in similarity:
                diagnostics["semantic_mean"] = round(similarity["mean"], 4)
            if "baseline" in similarity:
                diagnostics["semantic_baseline"] = similarity["baseline"]
    except Exception as exc:
        seeds = []
        if diagnostics is not None:
            diagnostics["semantic_status"] = "fallback"
            diagnostics["semantic_fallback_code"] = str(
                getattr(exc, "code", "semantic_unavailable")
            )
            diagnostics["semantic_fallback_detail"] = str(
                getattr(exc, "detail", "Searching memories by meaning isn't available right now.")
            )
    finally:
        if diagnostics is not None:
            diagnostics["semantic_wait_ms"] = round(
                (time.perf_counter() - semantic_started) * 1000
            )

    waiting = waiting_for_search() if similarity.get("partial") else set()
    if waiting and diagnostics is not None:
        diagnostics["semantic_waiting"] = sum((accept is None or accept(entity)) and (wanted is None or wanted(entity))
                                              for entity in _entities_by_id(list(waiting)).values())

    stamps = recall_stamps()
    decay_floor = threshold * 0.7
    for seed in seeds:
        semantic_score = float(seed.get("score", 0) or 0)
        decay = _decay_multiplier(seed, stamps.get(seed["id"], ""))
        seed["semantic_score"] = round(semantic_score, 4)
        seed["lexical_score"] = 0.0
        seed["decay_multiplier"] = round(decay, 4)
        seed["score"] = round(semantic_score * decay, 4)
        seed["via"] = "semantic"
        seed["relations"] = []
        seed["retrieval_debug"] = {
            "semantic_score": round(semantic_score, 4),
            "decay_multiplier": round(decay, 4),
        }
        if seed["score"] >= decay_floor:
            _merge_recall_candidate(result_by_id, seed)

    if include_keyword:
        by_words = max(10, max_results)
        try:
            for entity in fts_search_entities(query, limit=by_words * room, accept=step_accept(by_words)):
                field_score, matched_field = _field_keyword_score(entity, query)
                bm25_score = float(entity.get("bm25_score", 0) or 0)
                lexical_score = max(field_score, bm25_score * 0.65)
                decay = _decay_multiplier(entity, stamps.get(entity["id"], ""))
                entity["semantic_score"] = 0.0
                entity["field_score"] = round(field_score, 4)
                entity["lexical_score"] = round(lexical_score, 4)
                entity["decay_multiplier"] = round(decay, 4)
                entity["score"] = round((lexical_score * 0.9 + bm25_score * 0.1) * decay, 4)
                entity["via"] = "fts"
                entity["relations"] = []
                entity["retrieval_debug"] = {
                    "matched_field": matched_field,
                    "field_score": round(field_score, 4),
                    "bm25_score": round(bm25_score, 4),
                    "sources": ["fts"],
                }
                _merge_recall_candidate(result_by_id, entity)
        except Exception:
            pass

        try:
            for entity in _keyword_candidate_hits(query, by_words * room, stamps, step_accept(by_words)):
                _merge_recall_candidate(result_by_id, entity)
        except Exception:
            pass

    expansion_seeds = [
        candidate
        for candidate in result_by_id.values()
        if candidate.get("via") in {"semantic", "hybrid"} or _is_strong_lexical_seed(candidate)
    ]
    expansion_seeds.sort(key=lambda s: s.get("score", 0), reverse=True)
    linked_from = max(8, top_k)
    expansion_seeds = list(itertools.islice(filter(step_accept(linked_from), expansion_seeds), linked_from * room))
    _expand_graph_recall_candidates(result_by_id, expansion_seeds, hops=hops, stamps=stamps, accept=accept)

    result = sorted(filter(wanted, result_by_id.values()), key=lambda m: m.get("score", 0), reverse=True)
    if waiting:
        for candidate in result:
            if candidate["id"] in waiting:  # Not in search by meaning yet: its words are all there is to go by.
                candidate.setdefault("retrieval_debug", {})["waiting"] = True
    return result[:max_results]

def graph_enhanced_recall(
    query: str,
    top_k: int = 5,
    threshold: float = 0.35,
    hops: int = 1,
    max_results: int = 20,
) -> list[dict]:
    """Semantic search + memory decay + graph expansion + keyword fallback.

    1. Semantic search for top-k seed entities.
    2. Apply memory decay multiplier (recent/recalled → higher score).
    3. Expand 1-hop neighbors from the graph (scored relative to seed).
    4. Wiki vault full-text fallback when that returns few results.
    5. Cap total results to *max_results* to control token usage.
    6. Reinforce recalled memories (touch ``recalled_at``).

    Each returned entity has extra keys:
        ``score`` — semantic similarity × decay (seeds), or derived (graph/wiki)
        ``via`` — ``'semantic'``, ``'graph'``, or ``'wiki'``
        ``relations`` — list of relations connecting this entity to its seed
    """
    result = retrieve_memory_candidates(
        query,
        top_k=top_k,
        threshold=threshold,
        hops=hops,
        max_results=max_results,
        include_keyword=True,
    )

    # Reinforce recalled memories (touch recalled_at timestamp)
    try:
        _touch_recalled([m["id"] for m in result])
    except Exception:
        pass  # non-critical — don't break recall if touch fails

    return result


# ═════════════════════════════════════════════════════════════════════════════
# Bulk operations
# ═════════════════════════════════════════════════════════════════════════════

def delete_all_entities() -> int:
    """Delete every entity and relation.  Returns entity count deleted."""
    conn = _get_conn()
    deleted = [dict(row) for row in conn.execute("SELECT id, entity_type FROM entities")]
    conn.execute("DELETE FROM relations")
    cur = conn.execute("DELETE FROM entities")
    _empty_old_table(conn)
    conn.commit()
    conn.close()
    count = cur.rowcount

    global _graph, _graph_ready
    with _graph_lock:
        _graph = nx.MultiDiGraph()
        _graph_ready = True
    _memories_deleted(everything=True)

    if count:
        rebuild_index()
        rebuild_fts_index()

    # Clean wiki vault files
    try:
        import row_bot.wiki_vault as wiki_vault
        wiki_vault.clear_wiki_folder(deleted)
    except Exception as exc:
        logger.debug("Wiki cleanup skipped: %s", exc)
    memory_traces.clean_up()

    return count


@memory_traces.together()
def consolidate_duplicates(threshold: float = 0.90) -> int:
    """Scan all entities and merge near-duplicates by subject.

    For each pair sharing the same normalised subject and a semantic
    similarity score >= *threshold*, the shorter/older entry is merged
    into the longer/newer one and then deleted.

    Returns the number of entities removed.
    """
    from row_bot.project_memory import Scopes

    all_entities = list_entities(limit=100_000)
    if len(all_entities) < 2:
        return 0
    scopes = Scopes()

    # Group by normalised subject
    groups: dict[str, list[dict]] = defaultdict(list)
    for e in all_entities:
        key = _normalize_subject(e["subject"])
        groups[key].append(e)

    removed = 0
    for _subj, entities in groups.items():
        if len(entities) < 2:
            continue

        deleted_ids: set[str] = set()
        for i, e1 in enumerate(entities):
            if e1["id"] in deleted_ids:
                continue
            for e2 in entities[i + 1:]:
                if e2["id"] in deleted_ids or not scopes.may_merge(e1, e2):
                    continue
                if is_the_person(e1) or is_the_person(e2):
                    continue  # The text of the one that goes isn't kept: never the person's own record.
                place = scopes.place(e1)

                text1 = f"{e1['entity_type']} {e1['subject']} {e1['description']}"
                try:
                    hits = semantic_search(text1, top_k=5, threshold=threshold,
                                           accept=lambda hit, place=place: scopes.place(hit) == place)
                except Exception:
                    continue

                hit_ids = {h["id"] for h in hits}
                if e2["id"] not in hit_ids:
                    continue

                # Near-duplicates — keep the richer one
                keep, drop = (
                    (e1, e2)
                    if len(e1.get("description", "")) >= len(e2.get("description", ""))
                    else (e2, e1)
                )

                # Merge tags
                merged_tags = ", ".join(
                    dict.fromkeys(
                        t.strip()
                        for t in (keep.get("tags", "") + "," + drop.get("tags", "")).split(",")
                        if t.strip()
                    )
                )

                # Merge aliases
                merged_aliases = ", ".join(
                    dict.fromkeys(
                        a.strip()
                        for a in (keep.get("aliases", "") + "," + drop.get("aliases", "")).split(",")
                        if a.strip()
                    )
                )

                # Merge properties
                keep_props = json.loads(keep.get("properties", "{}")) if isinstance(keep.get("properties"), str) else keep.get("properties", {})
                drop_props = json.loads(drop.get("properties", "{}")) if isinstance(drop.get("properties"), str) else drop.get("properties", {})
                # keep's values win, and where drop was learned isn't where keep was.
                merged_props = {**memory_origins.without_labels(drop_props), **keep_props}

                kept = update_entity(
                    keep["id"],
                    keep["description"],
                    tags=merged_tags,
                    aliases=merged_aliases,
                    properties=merged_props,
                    expected_updated_at=keep["updated_at"],
                    origin=memory_origins.of(drop),
                    source=merged_memory_source(keep, drop),
                )
                still = get_entity(drop["id"])
                if kept is not None:
                    keep.update(kept)
                if kept is None or still is None or still["updated_at"] != drop["updated_at"]:
                    continue  # One of them was edited or deleted since the list was read: neither goes.

                # Re-point drop's relations to keep
                conn = _get_conn()
                for rel in conn.execute(
                    "SELECT * FROM relations WHERE source_id = ?", (drop["id"],)
                ).fetchall():
                    rel = dict(rel)
                    try:
                        conn.execute(
                            "UPDATE relations SET source_id = ?, updated_at = ? WHERE id = ?",
                            (keep["id"], datetime.now().isoformat(), rel["id"]),
                        )
                    except sqlite3.IntegrityError:
                        conn.execute("DELETE FROM relations WHERE id = ?", (rel["id"],))
                for rel in conn.execute(
                    "SELECT * FROM relations WHERE target_id = ?", (drop["id"],)
                ).fetchall():
                    rel = dict(rel)
                    try:
                        conn.execute(
                            "UPDATE relations SET target_id = ?, updated_at = ? WHERE id = ?",
                            (keep["id"], datetime.now().isoformat(), rel["id"]),
                        )
                    except sqlite3.IntegrityError:
                        conn.execute("DELETE FROM relations WHERE id = ?", (rel["id"],))
                conn.commit()
                conn.close()

                if not delete_entity(drop["id"], expected_updated_at=drop["updated_at"]):
                    continue
                deleted_ids.add(drop["id"])
                removed += 1
                logger.info(
                    "Consolidated duplicate: kept %s, removed %s",
                    keep["id"], drop["id"],
                )

    # Reload graph after bulk consolidation
    if removed:
        _load_graph()

    return removed





# ═════════════════════════════════════════════════════════════════════════════
# Load graph on import (but lazily — only when first accessed)
# ═════════════════════════════════════════════════════════════════════════════

# We defer _load_graph() to first access via _ensure_graph() — this avoids
# blocking import time when the embedding model or the index aren't needed yet.
