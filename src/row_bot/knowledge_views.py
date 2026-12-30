"""Passive, bounded projections of the canonical knowledge and document stores.

These reads never import initializing owners or reconcile their data. Each page
is one SQLite snapshot; pages from different stores are not a joint snapshot.
Search uses SQLite's literal substring matching (ASCII case insensitive).
"""

from __future__ import annotations

import base64
from collections import Counter
from dataclasses import asdict, dataclass, field
import hashlib
import json
import stat
import re
import sqlite3
import time
from collections.abc import Collection
from pathlib import PurePosixPath
from typing import Any, Literal

from row_bot.data_paths import get_memory_db_path, get_row_bot_data_dir, get_threads_db_path
from row_bot.log_redaction import memory_logger
from row_bot.project_memory import GENERAL_KEY, KEY as PROJECT_KEY, Scopes

logger = memory_logger(__name__)


class KnowledgeViewError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class EntitySummary:
    id: str
    entity_type: str
    subject: str
    description: str
    updated_at: str
    truncated: bool
    saved_state: Literal["saved"] = "saved"
    semantic_state: Literal["unknown"] = "unknown"


@dataclass(frozen=True)
class DocumentSummary:
    id: str
    name: str
    status: str
    stage: str
    record_state: Literal["saved", "job_only", "record_only", "partial", "removed"]
    index_current: int | None
    index_total: int | None
    extraction_current: int | None
    extraction_total: int | None
    updated_at: str
    truncated: bool
    searchability: Literal["unknown"] = "unknown"
    # Why the saved job stopped (failed, cancelled): a code, never its message,
    # which can hold local paths. The client turns it into words.
    error_code: str | None = None
    # A reviewed upload waiting, paused, for the person to start reading it.
    waiting: bool = False
    # The upload it came in (a job's batch), so its row can read it again.
    batch_id: str | None = None


@dataclass(frozen=True)
class EntitySummaryPage:
    schema_version: int
    revision: str
    items: tuple[EntitySummary, ...]
    total: int | None
    next_cursor: str | None
    availability: Literal["available", "missing", "unavailable"]


@dataclass(frozen=True)
class RelationPreview:
    relation_type: str
    direction: Literal["incoming", "outgoing"]
    peer_id: str
    peer_subject: str


@dataclass(frozen=True)
class EntityDetail:
    schema_version: int
    availability: Literal["available", "missing", "unavailable"]
    id: str
    revision: str
    entity_type: str
    subject: str
    description: str
    status: Literal["active", "needs_review", "superseded", "archived"]
    tier: Literal["core", "semantic", "episodic", "resource"]
    source: str
    source_bucket: Literal["manual", "extraction", "document", "wiki", "import", "other"]
    confidence: float | None
    aliases: tuple[str, ...]
    alias_count: int
    tags: tuple[str, ...]
    tag_count: int
    created_at: str
    updated_at: str
    last_user_modified_at: str
    last_evolved_at: str
    last_recalled_at: str
    recall_count: int | None
    review_reason: str
    superseded_by: str
    supersedes: tuple[str, ...]
    source_context: tuple[str, ...]
    evidence: tuple[str, ...]
    evidence_count: int
    relations: tuple[RelationPreview, ...]
    relation_count: int
    can_archive: bool
    can_restore: bool
    can_resolve: bool
    source_label: str  # The app an imported memory came from ("ChatGPT"); empty for any other source.
    # The projects whose chats or documents taught it: none for general memory, None while they can't be read.
    project_ids: tuple[str, ...] | None = ()


@dataclass(frozen=True)
class RecallCandidate:
    subject: str
    score: float | None


@dataclass(frozen=True)
class RecallDecision:
    timestamp: str
    outcome: Literal["used", "skipped"]
    reason: str
    candidate_count: int
    selected_count: int
    context_characters: int
    candidates: tuple[RecallCandidate, ...]
    rejection_reasons: tuple[str, ...]


@dataclass(frozen=True)
class RecallDecisionPage:
    schema_version: int
    availability: Literal["available", "missing", "unavailable", "corrupt"]
    items: tuple[RecallDecision, ...]


@dataclass(frozen=True)
class MemoryChange:
    timestamp: str
    action: str
    actor: str
    old_status: str
    new_status: str
    subjects: tuple[str, ...]
    additional_subjects: int
    reason: str


@dataclass(frozen=True)
class MemoryChangePage:
    schema_version: int
    availability: Literal["available", "missing", "unavailable", "corrupt"]
    items: tuple[MemoryChange, ...]


@dataclass(frozen=True)
class DocumentSummaryPage:
    schema_version: int
    revision: str
    items: tuple[DocumentSummary, ...]
    total: int | None
    next_cursor: str | None
    availability: Literal["available", "missing", "unavailable"]


@dataclass(frozen=True)
class DocumentSection:
    """One stored section summary of a document: what Row-Bot read in that part (C2)."""

    index: int
    summary: str
    truncated: bool


@dataclass(frozen=True)
class DocumentSectionPage:
    schema_version: int
    revision: str
    items: tuple[DocumentSection, ...]
    total: int | None
    next_cursor: str | None
    availability: Literal["available", "missing", "unavailable"]


@dataclass(frozen=True)
class DocumentReader:
    """The model that read a document, as its reviewed processing captured it (C2)."""

    model_ref: str
    provider_id: str
    execution_location: str
    # The name of the connection it ran through, when that is the person's own (``remote``).
    connection: str = ""


@dataclass(frozen=True)
class DocumentDetail:
    """A document's page (C2): its row, the file, who read it, its summary, sections and facts found.

    ``document`` is ``None`` when the library has no such document. Sections and facts are paged.
    """

    schema_version: int
    availability: Literal["available", "missing", "unavailable"]
    document: DocumentSummary | None
    extension: str
    size_bytes: int | None
    created_at: str
    completed_at: str
    read_with: DocumentReader | None
    summary_id: str
    summary: str
    summary_truncated: bool
    sections: DocumentSectionPage
    facts: EntitySummaryPage


@dataclass(frozen=True)
class MemoryConversation:
    """A chat a memory came from or was used in, as it stands now.

    ``present``: it can be opened. ``deleted``: it is gone (its old name, if the memory kept one).
    ``private``: an incognito chat, never named or linked. ``unknown``: the chats couldn't be read.
    """

    id: str
    name: str
    state: Literal["present", "deleted", "private", "unknown"]


@dataclass(frozen=True)
class MemoryDocument:
    """A document a memory was read from: ``present`` (its page opens), ``removed`` or ``unknown``."""

    id: str
    name: str
    state: Literal["present", "removed", "unknown"]


@dataclass(frozen=True)
class MemoryUse:
    """One recall that put this memory in front of the model."""

    timestamp: str
    surface: str
    conversation: MemoryConversation | None


@dataclass(frozen=True)
class MemoryProvenance:
    """Where one memory came from and where it was last used (F1). Read only."""

    schema_version: int
    availability: Literal["available", "missing", "unavailable"]
    entity_id: str
    revision: str  # The detail's revision, so a panel can tell it is about the same memory.
    origin: Literal[
        "chat", "document", "import", "manual", "dream_cycle", "review", "wiki", "other"
    ]
    conversation: MemoryConversation | None
    message_index: int | None
    document: MemoryDocument | None
    app_label: str  # The app an import came from ("ChatGPT"); empty otherwise.
    project_ids: tuple[str, ...] | None  # None while they can't be read.
    learned_at: str
    changed_at: str
    recall_count: int | None
    last_recalled_at: str
    uses_availability: Literal["available", "missing", "unavailable", "corrupt"]
    uses: tuple[MemoryUse, ...]


@dataclass(frozen=True)
class KnowledgeGraphNode:
    id: str
    revision: str
    subject: str
    description: str
    entity_type: str
    source: Literal["manual", "extraction", "document", "wiki", "import", "other"]
    updated_at: str
    relation_count: int
    orphan: bool
    is_user: bool
    status: Literal["active", "needs_review", "superseded", "archived"]
    tier: Literal["core", "semantic", "episodic", "resource"]
    source_label: str  # The app an imported memory came from ("ChatGPT"); empty for any other source.
    # The projects whose chats or documents taught it: none for general memory, None while they can't be read.
    project_ids: tuple[str, ...] | None = ()


@dataclass(frozen=True)
class KnowledgeStatusCounts:
    active: int
    needs_review: int
    superseded: int
    archived: int


@dataclass(frozen=True)
class KnowledgeGraphEdge:
    id: str
    source_id: str
    target_id: str
    relation_type: str
    updated_at: str


@dataclass(frozen=True)
class KnowledgeGraphSnapshot:
    schema_version: int
    availability: Literal["available", "missing", "unavailable", "corrupt"]
    revision: str
    nodes: tuple[KnowledgeGraphNode, ...]
    edges: tuple[KnowledgeGraphEdge, ...]
    total_entities: int
    total_relations: int
    shown_entities: int
    shown_relations: int
    truncated: bool
    center_id: str | None
    entity_types: tuple[str, ...]
    sources: tuple[str, ...]
    status_counts: KnowledgeStatusCounts
    # The scope asked for: '' everything, GENERAL, or one project. The nodes, edges, totals, types and sources are its
    # own; the rest counts every saved memory.
    project: str = ""
    saved_entities: int = 0
    project_counts: dict[str, int] = field(default_factory=dict)
    # Memories in no scope, because which projects they belong to can't be read now.
    left_out: int = 0


_STATUSES = {
    "staging",
    "queued",
    "indexing",
    "searchable",
    "extracting",
    "completed",
    "failed",
    "cancelled",
    "skipped_duplicate",
}
_STAGES = {
    "upload",
    "parse",
    "embed",
    "index_commit",
    "knowledge_map",
    "knowledge_reduce",
    "knowledge_commit",
    "finalize",
}


_SQLITE_VALUE_LIMIT = 16 * 1024 * 1024
# Bounds on runaway work. A list of 100,000 memories takes 19M steps; their map's first read, from a cold disk, 2 s.
_SQLITE_STEP_LIMIT = 30_000_000
_QUERY_SECONDS = 5.0
# The graph opens on up to 2,000 best-connected memories; "Show all" asks for up
# to this many, with at most _GRAPH_EDGE_LIMIT links between them (B251).
_GRAPH_NODE_LIMIT = 5000
_GRAPH_EDGE_LIMIT = 15000
_LEGACY_MARKER_BYTES = 1024 * 1024
_LEGACY_MARKER_ITEMS = 4096
_AUDIT_FILE_BYTES = 512 * 1024
_ENTITY_STATUSES = {"active", "needs_review", "superseded", "archived"}
_ENTITY_SOURCES = {"manual", "extraction", "document", "wiki", "import", "other"}
_ENTITY_TIERS = {"core", "semantic", "episodic", "resource"}


def _parameters(kind, query, selected, cursor, limit):
    selections = selected if isinstance(selected, (tuple, list)) else (selected,)
    if (
        not isinstance(query, str)
        or len(query) > 256
        or type(limit) is not int
        or not 1 <= limit <= 100
        or any(
            item is not None and (not isinstance(item, str) or not 1 <= len(item) <= 64)
            for item in selections
        )
    ):
        raise KnowledgeViewError("invalid_knowledge_query")
    term = query.strip()
    key = hashlib.sha256(json.dumps([kind, term, selected, limit]).encode()).hexdigest()
    offset, expected = 0, None
    if cursor is not None:
        try:
            if not isinstance(cursor, str) or not re.fullmatch(
                r"[A-Za-z0-9_=-]{1,1024}", cursor
            ):
                raise ValueError
            value = json.loads(base64.b64decode(cursor, altchars=b"-_", validate=True))
            if (
                not isinstance(value, dict)
                or set(value) != {"v", "key", "revision", "offset"}
                or type(value["v"]) is not int
                or value["v"] != 1
                or value["key"] != key
                or type(value["offset"]) is not int
                or not 0 < value["offset"] <= 10**12
                or not isinstance(value["revision"], str)
                or not re.fullmatch(r"[a-f0-9]{64}", value["revision"])
            ):
                raise ValueError
            offset, expected = value["offset"], value["revision"]
        except (ValueError, TypeError, UnicodeError):
            raise KnowledgeViewError("cursor_expired") from None
    return term, key, offset, expected


def _identity(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9:_-]{1,128}", value):
        raise ValueError("Invalid saved identity")
    return value


def _number(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def _text(value):
    if not isinstance(value, str):
        raise ValueError("Invalid saved text")
    return value


def _entity(row):
    return EntitySummary(
        _identity(row["id"]),
        _text(row["entity_type"]),
        _text(row["subject"]),
        _text(row["description"]),
        _text(row["updated_at"]),
        bool(row["truncated"]),
    )


def _waiting_projection(conn, ordinary_tables, sql):
    """A queued document whose reviewed upload is paused waits for the person to start reading it (5.6 P4).
    Stores without the batches table, or without a job's batch, read as before.
    A job's batch is listed too, so Knowledge › Documents can retry it from its row (C1)."""
    jobs = {row[1] for row in conn.execute('PRAGMA table_xinfo("document_jobs")')}
    if "batch_id" in jobs:
        sql = sql.replace("NULL batch_id", "j.batch_id batch_id", 1)
    if "document_batches" not in ordinary_tables:
        return sql
    batch_columns = list(conn.execute('PRAGMA table_xinfo("document_batches")'))
    batches = {row[1] for row in batch_columns}
    if (any(row[6] != 0 for row in batch_columns) or "batch_id" not in jobs
            or not {"id", "status"}.issubset(batches)):
        return sql
    waiting = ("(j.status='queued' AND EXISTS(SELECT 1 FROM document_batches b WHERE b.id=j.batch_id "
               "AND b.status='paused' AND substr(b.id,1,7)='client_')) waiting")
    return sql.replace("0 waiting", waiting, 1)


def _document(row):
    status = row["status"] if row["status"] in _STATUSES else "unknown"
    stage = row["stage"] if row["stage"] in _STAGES else "unknown"
    state = (
        "saved"
        if row["has_job"] and row["has_record"]
        else ("job_only" if row["has_job"] else "record_only")
    )
    if row["has_job"] and status == "completed" and not row["consistent"]:
        state = "partial"
    if row["has_job"] and not row["has_record"] and row["removed"]:
        state = "removed"
    name = (
        _text(row["name"]).replace("\\", "/").rsplit("/", 1)[-1] or "Untitled document"
    )
    code = row["error_code"] if status in {"failed", "cancelled"} else None
    if code is not None and (
        not isinstance(code, str) or not re.fullmatch(r"[a-z0-9_]{1,64}", code)
    ):
        code = None if code == "" else "document_failed"
    return DocumentSummary(
        _identity(row["id"]),
        name,
        status,
        stage,
        state,
        *(
            _number(row[key])
            for key in (
                "index_current",
                "index_total",
                "extraction_current",
                "extraction_total",
            )
        ),
        _text(row["updated_at"]),
        bool(row["truncated"]),
        error_code=code,
        waiting=bool(row["waiting"]),
        # The upload it came in, so its row can read it again (C1).
        batch_id=_identity(row["batch_id"]) if row["batch_id"] else None,
    )


def _legacy_document_markers(root):
    """Read the legacy name catalog without importing its initializing owner."""

    path = root / "processed_files.json"
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return "missing", ()
    except OSError:
        return "unavailable", ()
    if (
        not stat.S_ISREG(metadata.st_mode)
        or stat.S_ISLNK(metadata.st_mode)
        or getattr(metadata, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        or metadata.st_size > _LEGACY_MARKER_BYTES
    ):
        return "unavailable", ()
    try:
        with path.open("rb") as handle:
            encoded = handle.read(_LEGACY_MARKER_BYTES + 1)
        if len(encoded) > _LEGACY_MARKER_BYTES:
            return "unavailable", ()
        value = json.loads(encoded.decode("utf-8"))
        if (
            not isinstance(value, list)
            or len(value) > _LEGACY_MARKER_ITEMS
            or any(not isinstance(item, str) for item in value)
        ):
            return "unavailable", ()
        markers = tuple(
            {
                "id": "legacy:" + hashlib.sha256(name.encode("utf-8")).hexdigest(),
                "name": name,
                "order": order,
            }
            for order, name in enumerate(sorted(set(value)))
        )
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return "unavailable", ()
    return "available", markers


def _legacy_document_page(markers, term, status, key, offset, expected, limit):
    digest = hashlib.sha256()
    items, total = [], 0
    for marker in markers:
        raw_name = marker["name"]
        item = DocumentSummary(
            marker["id"],
            raw_name[-256:].replace("\\", "/").rsplit("/", 1)[-1]
            or "Untitled document",
            "unknown",
            "unknown",
            "record_only",
            None,
            None,
            None,
            None,
            "",
            len(raw_name) > 256,
        )
        matched = (status is None or status == "unknown") and (
            not term or term.casefold() in raw_name.casefold()
        )
        digest.update(
            json.dumps(
                [asdict(item), matched], sort_keys=True, ensure_ascii=True
            ).encode()
        )
        digest.update(b"\n")
        if matched:
            if offset <= total < offset + limit:
                items.append(item)
            total += 1
    revision = digest.hexdigest()
    if expected is not None and (expected != revision or offset >= total):
        raise KnowledgeViewError("cursor_expired")
    next_cursor = None
    if offset + len(items) < total:
        next_cursor = base64.urlsafe_b64encode(
            json.dumps(
                {
                    "v": 1,
                    "key": key,
                    "revision": revision,
                    "offset": offset + len(items),
                },
                separators=(",", ":"),
            ).encode()
        ).decode()
    return DocumentSummaryPage(
        1, revision, tuple(items), total, next_cursor, "available"
    )


def _document_page_unavailable(expected):
    if expected is not None:
        raise KnowledgeViewError("cursor_expired")
    availability = "unavailable"
    return DocumentSummaryPage(
        1,
        hashlib.sha256(availability.encode()).hexdigest(),
        (),
        None,
        None,
        availability,
    )


def read_for_command(read):
    """A read that a command depends on is tried again when the store was busy.

    Nothing has been changed yet, so it is safe, and a moment's trouble (a slow disk, a scanner) doesn't refuse
    what the person asked for. A store that stays unreadable still comes back as unavailable.
    """
    for pause in (0.1, 0.4):
        page = read()
        if page.availability != "unavailable":
            return page
        time.sleep(pause)
    return read()


def _read(path, required, sql, params, build, page, key, offset, expected, limit):
    availability = "available"
    digest = hashlib.sha256()
    items, total = [], 0
    try:
        root = get_row_bot_data_dir(create=False).absolute()
        # The configured root is authoritative; child links cannot redirect a
        # canonical store or its SQLite coordination files into another owner.
        for target in (
            path,
            path.with_name(path.name + "-wal"),
            path.with_name(path.name + "-shm"),
        ):
            candidate = root
            for component in target.absolute().relative_to(root).parts:
                candidate = candidate / component
                try:
                    metadata = candidate.lstat()
                except FileNotFoundError:
                    break
                if stat.S_ISLNK(metadata.st_mode) or getattr(
                    metadata, "st_file_attributes", 0
                ) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                    raise ValueError("Linked saved store")
        if not path.is_file():
            availability = "missing"
        else:
            # mode=ro prevents database creation; SQLite may still create WAL
            # coordination sidecars. query_only rejects SQL data/schema effects.
            conn = sqlite3.connect(
                path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1
            )
            try:
                deadline = time.monotonic() + _QUERY_SECONDS
                steps = 0

                def interrupted():
                    nonlocal steps
                    steps += 1000
                    return steps >= _SQLITE_STEP_LIMIT or time.monotonic() >= deadline

                conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _SQLITE_VALUE_LIMIT)
                conn.set_progress_handler(interrupted, 1000)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA query_only=ON")
                conn.execute("BEGIN")
                ordinary_tables = {
                    row[1]
                    for row in conn.execute("PRAGMA table_list")
                    if row[0] == "main" and row[2] == "table"
                }
                for table, columns in required.items():
                    if table not in ordinary_tables:
                        raise ValueError("Unsupported saved schema")
                    if any(
                        row[6] != 0
                        for row in conn.execute(f'PRAGMA table_xinfo("{table}")')
                    ):
                        raise ValueError("Computed saved schema")
                    found = {
                        row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')
                    }
                    if not set(columns.split()).issubset(found):
                        raise ValueError("Unsupported saved schema")
                rows = conn.execute(
                    sql(conn, ordinary_tables) if callable(sql) else sql, params
                )
                while batch := rows.fetchmany(128):
                    if time.monotonic() >= deadline:
                        raise ValueError("Saved query budget exceeded")
                    for row in batch:
                        item = build(row)
                        digest.update(
                            json.dumps(
                                [asdict(item), bool(row["matched"])],
                                sort_keys=True,
                                ensure_ascii=True,
                            ).encode()
                        )
                        digest.update(b"\n")
                        if row["matched"]:
                            if offset <= total < offset + limit:
                                items.append(item)
                            total += 1
                if time.monotonic() >= deadline:
                    raise ValueError("Saved query budget exceeded")
            finally:
                conn.close()
    except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError) as error:
        availability = "unavailable"
        # Only what kind of trouble: the message could name a person's file.
        logger.warning("Saved store %s couldn't be read: %s", path.name,
                       getattr(error, "sqlite_errorname", None) or type(error).__name__)
    if availability != "available":
        if expected is not None:
            raise KnowledgeViewError("cursor_expired")
        return page(
            1,
            hashlib.sha256(availability.encode()).hexdigest(),
            (),
            None,
            None,
            availability,
        )
    revision = digest.hexdigest()
    if expected is not None and (expected != revision or offset >= total):
        raise KnowledgeViewError("cursor_expired")
    next_cursor = None
    if offset + len(items) < total:
        next_cursor = base64.urlsafe_b64encode(
            json.dumps(
                {
                    "v": 1,
                    "key": key,
                    "revision": revision,
                    "offset": offset + len(items),
                },
                separators=(",", ":"),
            ).encode()
        ).decode()
    return page(1, revision, tuple(items), total, next_cursor, availability)


# Knowledge's scope outside any project.
GENERAL = "general"
_PROJECT_COUNTS = 1000


@dataclass(frozen=True)
class _MemoryScopes:
    """Where every saved memory belongs, and its status, read in the caller's transaction, before a limit cuts."""

    total: int
    chosen: int
    counts: dict[str, int]
    left_out: int
    # Normalized as the saved list filters it.
    statuses: dict[str, int]


def _memory_scopes(conn: sqlite3.Connection, project: str) -> _MemoryScopes:
    """Read them in one pass, and give *conn* the SQL function ``in_scope(id)``: whether a memory is in *project*."""
    scopes, chosen, counts, left_out = Scopes(), set(), Counter(), 0
    statuses = Counter(dict.fromkeys(_ENTITY_STATUSES, 0))
    for row in conn.execute(
        """
        SELECT id, substr(source,1,4096) source, substr(subject,1,256) subject,
          CASE WHEN json_valid(properties) THEN json_extract(properties,?) END learned_in,
          CASE WHEN json_valid(properties) THEN json_extract(properties,?) END made_general,
          CASE WHEN json_valid(properties) THEN lower(json_extract(properties,'$.status')) END status FROM entities
        """,
        (f"$.{PROJECT_KEY}", f"$.{GENERAL_KEY}"),
    ):
        projects = memory_project_ids(
            {"source": row["source"], "subject": row["subject"],
             "properties": {PROJECT_KEY: row["learned_in"], GENERAL_KEY: row["made_general"]}}, scopes)
        statuses[row["status"] if row["status"] in _ENTITY_STATUSES else "active"] += 1
        if projects is None:
            left_out += 1
            continue
        counts.update(projects)
        if project in projects or (project == GENERAL and not projects):
            chosen.add(row["id"])
    conn.create_function("in_scope", 1, chosen.__contains__)
    return _MemoryScopes(
        statuses.total(), len(chosen), dict(counts.most_common(_PROJECT_COUNTS)), left_out, dict(statuses))


def list_saved_entities(
    *,
    query: str = "",
    entity_type: str | None = None,
    status: str | None = None,
    source: str | None = None,
    tier: str | None = None,
    cursor: str | None = None,
    limit: int = 50,
    project: str = "",
) -> EntitySummaryPage:
    """Search the entire saved subject/description/alias/tag library, literally. With a *project*, only what belongs
    to it; with ``GENERAL``, only general memory. The total and the cursor count what is left. The memory named so
    comes first, then names that start with it or have it, so a page never holds only mentions of it."""
    if (
        status is not None
        and status not in _ENTITY_STATUSES
        or source is not None
        and source not in _ENTITY_SOURCES
        or tier is not None
        and tier not in _ENTITY_TIERS
    ):
        raise KnowledgeViewError("invalid_knowledge_query")
    term, key, offset, expected = _parameters(
        "entities", query, (entity_type, status, source, tier, project or None), cursor, limit
    )
    sql = """
        WITH normalized AS (
          SELECT *,
            CASE WHEN json_valid(properties) THEN
              CASE lower(COALESCE(json_extract(properties,'$.status'),'active'))
                WHEN 'needs_review' THEN 'needs_review' WHEN 'superseded' THEN 'superseded'
                WHEN 'archived' THEN 'archived' ELSE 'active' END
              ELSE 'active' END normalized_status,
            CASE WHEN json_valid(properties) AND lower(COALESCE(json_extract(properties,'$.memory_tier'),''))
              IN ('core','semantic','episodic','resource')
              THEN lower(json_extract(properties,'$.memory_tier'))
              WHEN source LIKE 'document:%' OR entity_type='media' THEN 'resource'
              ELSE 'semantic' END normalized_tier,
            CASE
              WHEN source LIKE 'document:%' OR (json_valid(properties) AND lower(COALESCE(json_extract(properties,'$.source_context.kind'),''))='document') THEN 'document'
              WHEN source LIKE 'import:%' THEN 'import'
              WHEN source LIKE 'wiki%' OR source LIKE 'dream%' OR (json_valid(properties) AND lower(COALESCE(json_extract(properties,'$.source_context.actor'),''))='wiki') THEN 'wiki'
              WHEN source IN ('extraction','background_extraction') OR (json_valid(properties) AND lower(COALESCE(json_extract(properties,'$.source_context.actor'),''))='extraction') THEN 'extraction'
              WHEN source IN ('','live','manual','chat') OR (json_valid(properties) AND lower(COALESCE(json_extract(properties,'$.source_context.actor'),''))='manual') THEN 'manual'
              ELSE 'other' END normalized_source
          FROM entities
        )
        SELECT substr(id,1,129) id, substr(entity_type,1,64) entity_type,
            substr(subject,1,256) subject, substr(description,1,1000) description,
            substr(updated_at,1,64) updated_at,
            (length(subject)>256 OR length(description)>1000 OR length(entity_type)>64) truncated,
            ((? IS NULL OR entity_type=?) AND (? IS NULL OR normalized_status=?)
              AND (? IS NULL OR normalized_source=?) AND (? IS NULL OR normalized_tier=?)
              AND (?='' OR instr(lower(subject),lower(?))>0
              OR instr(lower(description),lower(?))>0 OR instr(lower(aliases),lower(?))>0
              OR instr(lower(tags),lower(?))>0)
              AND (?='' OR in_scope(id))) matched
        FROM normalized ORDER BY CASE instr(lower(subject),lower(?)) WHEN 1 THEN length(subject)>length(?)
          WHEN 0 THEN 3 ELSE 2 END, id
    """

    def scoped(conn: sqlite3.Connection, _tables: set[str]) -> str:
        if project:
            _memory_scopes(conn, project)
        else:
            conn.create_function("in_scope", 1, lambda _id: True)
        return sql

    return _read(
        get_memory_db_path(create_parent=False),
        {
            "entities": "id entity_type subject description aliases tags properties source updated_at"
        },
        scoped,
        (
            entity_type,
            entity_type,
            status,
            status,
            source,
            source,
            tier,
            tier,
            term,
            term,
            term,
            term,
            term,
            project,
            term,
            term,
        ),
        _entity,
        EntitySummaryPage,
        key,
        offset,
        expected,
        limit,
    )


@dataclass(frozen=True)
class _RawValue:
    value: str


@dataclass(frozen=True)
class _RawPage:
    schema_version: int
    revision: str
    items: tuple[_RawValue, ...]
    total: int | None
    next_cursor: str | None
    availability: str


def _bounded_text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return value.replace("\0", "")[:limit]


def _string_items(
    value: Any, *, limit: int = 12, item_limit: int = 128
) -> tuple[tuple[str, ...], int]:
    values = (
        value.split(",")
        if isinstance(value, str)
        else value
        if isinstance(value, list)
        else []
    )
    items: list[str] = []
    for raw in values[:256]:
        item = _bounded_text(raw, item_limit).strip()
        if item and item not in items:
            items.append(item)
    return tuple(items[:limit]), len(items)


def _safe_properties(raw: Any) -> dict[str, Any]:
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
        return value if isinstance(value, dict) else {}
    except (json.JSONDecodeError, TypeError, RecursionError):
        return {}


def _source_bucket(source: str, props: dict[str, Any]) -> str:
    context = (
        props.get("source_context")
        if isinstance(props.get("source_context"), dict)
        else {}
    )
    actor = str(context.get("actor") or "").lower()
    kind = str(context.get("kind") or "").lower()
    lowered = source.lower()
    if lowered.startswith("document:") or kind == "document":
        return "document"
    if lowered.startswith("import:"):
        # Saved by an import; one that only added to a memory leaves that memory's own source.
        return "import"
    if actor == "wiki" or lowered.startswith(("wiki", "dream")):
        return "wiki"
    if actor == "extraction" or lowered in {"extraction", "background_extraction"}:
        return "extraction"
    if actor == "manual" or lowered in {"", "live", "manual", "chat"}:
        return "manual"
    return "other"


def memory_project_ids(entity: dict[str, Any], scopes: Scopes) -> tuple[str, ...] | None:
    """The projects a memory belongs to, for a client, every one of them; None while that can't be told."""
    projects = scopes.of(entity)
    if projects is None:
        return None
    return tuple(sorted(value for value in projects if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)))


def _source_label(source: str, bucket: str) -> str:
    """The app an imported memory came from, as the import names it: "ChatGPT" for ``import:chatgpt``."""
    if bucket != "import":
        return ""
    from row_bot.memory_import.sink import source_words

    return _bounded_text(source_words(source.removeprefix("import:")), 128)


def _status_and_tier(
    props: dict[str, Any], source: str, entity_type: str
) -> tuple[str, str]:
    """A memory's review status and recall tier, as the saved list filters them."""
    status = str(props.get("status") or "active").lower()
    if status not in _ENTITY_STATUSES:
        status = "active"
    tier = str(props.get("memory_tier") or "").lower()
    if tier not in _ENTITY_TIERS:
        tier = (
            "resource"
            if source.startswith("document:") or entity_type == "media"
            else "semantic"
        )
    return status, tier


def _empty_detail(availability: str) -> EntityDetail:
    return EntityDetail(
        1,
        availability,
        "",
        "",
        "",
        "",
        "",
        "active",
        "semantic",
        "",
        "manual",
        None,
        (),
        0,
        (),
        0,
        "",
        "",
        "",
        "",
        "",
        None,
        "",
        "",
        (),
        (),
        (),
        0,
        (),
        0,
        False,
        False,
        False,
        "",
    )


def read_saved_entity_detail(entity_id: str) -> EntityDetail:
    """Return one bounded saved entity and relation preview without initializing owners."""
    try:
        entity_id = _identity(entity_id)
    except ValueError:
        raise KnowledgeViewError("invalid_knowledge_query") from None
    columns = {
        "id": 128,
        "entity_type": 64,
        "subject": 256,
        "description": 32768,
        "aliases": 4096,
        "tags": 4096,
        "properties": 65536,
        "source": 4096,
        "created_at": 128,
        "updated_at": 128,
    }

    limits = {**columns, "recalled_at": 128}

    def build(row):
        value = {key: row[key] for key in limits}
        if any(
            not isinstance(value[key], str) or len(value[key]) > limits[key]
            for key in limits
        ):
            raise ValueError("Invalid saved detail")
        return _RawValue(json.dumps(value, ensure_ascii=True, separators=(",", ":")))

    selected = ",".join(
        f'substr("{key}",1,{limit + 1}) "{key}"' for key, limit in columns.items()
    )

    def select(_conn, tables):
        # Recall stamps are kept apart from the saved memory (B257).
        recalled = (
            "COALESCE((SELECT substr(recalled_at,1,129) FROM knowledge_recall_stamps"
            " WHERE entity_id=entities.id),'')"
            if "knowledge_recall_stamps" in tables
            else "''"
        )
        return f"SELECT {selected},{recalled} recalled_at,1 matched FROM entities WHERE id=?"

    page = _read(
        get_memory_db_path(create_parent=False),
        {"entities": " ".join(columns)},
        select,
        (entity_id,),
        build,
        _RawPage,
        "entity-detail:" + entity_id,
        0,
        None,
        1,
    )
    if page.availability != "available":
        return _empty_detail(page.availability)
    if not page.items:
        return _empty_detail("missing")
    entity = json.loads(page.items[0].value)
    # A recall is not an edit: the stamp stays out of the detail's revision.
    recalled_at = entity.pop("recalled_at")
    props = _safe_properties(entity["properties"])
    status, tier = _status_and_tier(props, entity["source"], entity["entity_type"])
    confidence = props.get("confidence")
    try:
        confidence = (
            max(0.0, min(1.0, float(confidence))) if confidence is not None else None
        )
    except (TypeError, ValueError):
        confidence = None
    aliases, alias_count = _string_items(entity["aliases"])
    tags, tag_count = _string_items(entity["tags"])
    supersedes, _ = _string_items(props.get("supersedes", []), limit=4)
    evidence_values = props.get("evidence")
    if not isinstance(evidence_values, list):
        evidence_values = [evidence_values] if evidence_values else []
    evidence: list[str] = []
    for item in evidence_values[:32]:
        if isinstance(item, dict):
            item = (
                item.get("quote")
                or item.get("text")
                or item.get("content")
                or item.get("summary")
            )
        text = _bounded_text(item, 256).strip()
        if text and text not in evidence:
            evidence.append(text)
    context = (
        props.get("source_context")
        if isinstance(props.get("source_context"), dict)
        else {}
    )
    context_lines = []
    for key in (
        "actor",
        "kind",
        "thread_name",
        "thread_id",
        "display_name",
        "document_title",
        "window_count",
        "chunk",
        "page",
    ):
        value = context.get(key)
        if value not in (None, "", []):
            context_lines.append(
                f"{key.replace('_', ' ')}: {_bounded_text(str(value), 256)}"
            )
    relation_items: tuple[RelationPreview, ...] = ()
    relation_count = 0
    relation_sql = """
      SELECT substr(r.id,1,129) relation_id, substr(r.relation_type,1,65) relation_type,
        CASE WHEN r.source_id=? THEN 'outgoing' ELSE 'incoming' END direction,
        substr(CASE WHEN r.source_id=? THEN r.target_id ELSE r.source_id END,1,129) peer_id,
        substr(e.subject,1,257) peer_subject, 1 matched
      FROM relations r JOIN entities e ON e.id=CASE WHEN r.source_id=? THEN r.target_id ELSE r.source_id END
      WHERE r.source_id=? OR r.target_id=? ORDER BY r.updated_at DESC,r.id
    """

    def relation(row):
        if row["direction"] not in {"incoming", "outgoing"}:
            raise ValueError
        return _RawValue(
            json.dumps(
                {
                    key: row[key]
                    for key in ("relation_type", "direction", "peer_id", "peer_subject")
                }
            )
        )

    relations = _read(
        get_memory_db_path(create_parent=False),
        {
            "entities": "id subject",
            "relations": "id source_id target_id relation_type updated_at",
        },
        relation_sql,
        (entity_id, entity_id, entity_id, entity_id, entity_id),
        relation,
        _RawPage,
        "entity-relations:" + entity_id,
        0,
        None,
        5,
    )
    if relations.availability == "available":
        relation_count = relations.total or 0
        relation_items = tuple(
            RelationPreview(**json.loads(item.value)) for item in relations.items
        )
    recall_count = props.get("recall_count")
    recall_count = (
        recall_count
        if type(recall_count) is int and 0 <= recall_count <= 2**53 - 1
        else None
    )
    evidence_count = props.get("evidence_count")
    evidence_count = (
        evidence_count
        if type(evidence_count) is int and 0 <= evidence_count <= 2**53 - 1
        else len(evidence_values)
    )
    revision = hashlib.sha256(
        json.dumps(
            entity, sort_keys=True, ensure_ascii=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
    bucket = _source_bucket(entity["source"], props)
    return EntityDetail(
        1,
        "available",
        entity["id"],
        revision,
        entity["entity_type"],
        entity["subject"],
        entity["description"],
        status,
        tier,
        _bounded_text(entity["source"], 4096),
        bucket,
        confidence,
        aliases,
        alias_count,
        tags,
        tag_count,
        entity["created_at"],
        entity["updated_at"],
        _bounded_text(props.get("last_user_modified_at"), 128),
        _bounded_text(props.get("last_evolved_at"), 128),
        _bounded_text(recalled_at, 128),
        recall_count,
        _bounded_text(props.get("review_reason"), 1024),
        _bounded_text(props.get("superseded_by"), 128),
        supersedes,
        tuple(context_lines[:10]),
        tuple(evidence[:3]),
        max(evidence_count, len(evidence)),
        relation_items,
        relation_count,
        status != "archived",
        status == "archived",
        status == "needs_review",
        _source_label(entity["source"], bucket),
        memory_project_ids(entity, Scopes()),
    )


def _audit_rows(filename: str) -> tuple[str, list[dict[str, Any]]]:
    root = get_row_bot_data_dir(create=False).absolute()
    path = root / filename
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return "missing", []
    except OSError:
        return "unavailable", []
    if (
        not stat.S_ISREG(metadata.st_mode)
        or stat.S_ISLNK(metadata.st_mode)
        or getattr(metadata, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        or metadata.st_size > _AUDIT_FILE_BYTES
    ):
        return "unavailable", []
    try:
        if path.resolve().parent != root.resolve():
            return "unavailable", []
        raw = path.read_bytes()
        if len(raw) > _AUDIT_FILE_BYTES:
            return "unavailable", []
        value = json.loads(raw.decode("utf-8") or "[]")
        if not isinstance(value, list) or len(value) > 1000:
            return "corrupt", []
        return "available", [item for item in value if isinstance(item, dict)]
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError, ValueError):
        return "corrupt", []


def _small_number(value: Any) -> int:
    return value if type(value) is int and 0 <= value <= 2**31 - 1 else 0


def read_recent_recall_decisions() -> RecallDecisionPage:
    availability, rows = _audit_rows("memory_recall_trace.json")
    if availability != "available":
        return RecallDecisionPage(1, availability, ())
    identifiers: list[str] = []
    for row in rows[-10:]:
        values = (
            row.get("selected_ids") if isinstance(row.get("selected_ids"), list) else []
        )
        scores = (
            row.get("top_scores") if isinstance(row.get("top_scores"), list) else []
        )
        values = [
            *values,
            *(item.get("id") for item in scores if isinstance(item, dict)),
        ]
        for value in values[:16]:
            if (
                isinstance(value, str)
                and re.fullmatch(r"[A-Za-z0-9:_-]{1,128}", value)
                and value not in identifiers
            ):
                identifiers.append(value)
    subjects: dict[str, str] = {}
    for identifier in identifiers[:60]:
        detail = read_saved_entity_detail(identifier)
        if detail.availability == "available":
            subjects[identifier] = detail.subject
    items: list[RecallDecision] = []
    for row in reversed(rows[-10:]):
        selected = row.get("selected") if isinstance(row.get("selected"), list) else []
        selected_ids = (
            row.get("selected_ids") if isinstance(row.get("selected_ids"), list) else []
        )
        top_scores = (
            row.get("top_scores") if isinstance(row.get("top_scores"), list) else []
        )
        candidates: list[RecallCandidate] = []
        raw_candidates = selected or top_scores
        for candidate in raw_candidates[:3]:
            if not isinstance(candidate, dict):
                continue
            identifier = _bounded_text(candidate.get("id"), 128).strip()
            subject = _bounded_text(
                candidate.get("subject") or subjects.get(identifier), 256
            ).strip()
            if not subject:
                subject = "Saved memory"
            score = candidate.get("score", candidate.get("final"))
            try:
                score = max(0.0, min(1.0, float(score))) if score is not None else None
            except (TypeError, ValueError):
                score = None
            candidates.append(RecallCandidate(subject, score))
        if not candidates:
            candidates = [
                RecallCandidate(subjects.get(str(identifier), "Saved memory"), None)
                for identifier in selected_ids[:3]
            ]
        rejected = (
            row.get("rejections")
            if isinstance(row.get("rejections"), list)
            else row.get("rejected")
        )
        if not isinstance(rejected, list):
            rejected = []
        reasons = []
        for value in rejected[:3]:
            if isinstance(value, dict):
                value = value.get("reason") or value.get("code")
            text = _bounded_text(value, 256).strip()
            if text:
                reasons.append(text)
        selected_count = (
            _small_number(row.get("selected_count"))
            or len(selected)
            or len(selected_ids)
        )
        items.append(
            RecallDecision(
                _bounded_text(row.get("timestamp") or row.get("ts"), 128),
                "used" if bool(row.get("allowed")) and selected_count else "skipped",
                _bounded_text(row.get("reason"), 512),
                _small_number(row.get("candidates_seen") or row.get("candidate_count")),
                selected_count,
                _small_number(row.get("context_chars") or row.get("block_chars")),
                tuple(candidates),
                tuple(reasons),
            )
        )
    return RecallDecisionPage(1, "available", tuple(items))


def read_memory_change_log() -> MemoryChangePage:
    availability, rows = _audit_rows("memory_evolution_journal.json")
    if availability != "available":
        return MemoryChangePage(1, availability, ())
    identifiers: list[str] = []
    for row in rows[-20:]:
        values = (
            row.get("entity_ids") if isinstance(row.get("entity_ids"), list) else []
        )
        if row.get("entity_id"):
            values = [row["entity_id"], *values]
        for value in values[:16]:
            if (
                isinstance(value, str)
                and re.fullmatch(r"[A-Za-z0-9:_-]{1,128}", value)
                and value not in identifiers
            ):
                identifiers.append(value)
    subjects: dict[str, str] = {}
    for identifier in identifiers[:60]:
        detail = read_saved_entity_detail(identifier)
        if detail.availability == "available":
            subjects[identifier] = detail.subject
    items: list[MemoryChange] = []
    for row in reversed(rows[-20:]):
        values = (
            row.get("entity_ids") if isinstance(row.get("entity_ids"), list) else []
        )
        if row.get("entity_id"):
            values = [row["entity_id"], *values]
        values = list(
            dict.fromkeys(value for value in values if isinstance(value, str))
        )[:100]
        labels = tuple(
            _bounded_text(subjects.get(value) or "Saved memory", 256)
            for value in values[:3]
        )
        items.append(
            MemoryChange(
                _bounded_text(row.get("timestamp"), 128),
                _bounded_text(row.get("action"), 128),
                _bounded_text(row.get("actor"), 128),
                _bounded_text(row.get("old_status"), 64),
                _bounded_text(row.get("new_status"), 64),
                labels,
                max(0, len(values) - len(labels)),
                _bounded_text(row.get("reason"), 512),
            )
        )
    return MemoryChangePage(1, "available", tuple(items))


_PROVENANCE_USES = 5
_CONVERSATION_ID = re.compile(r"[A-Za-z0-9:_.-]{1,128}")


def memory_origin(source: str, context: dict[str, Any]) -> str:
    """Where a memory came from, by who saved it: its source first, then its context's kind and actor."""
    lowered = source.lower()
    kind = str(context.get("kind") or "").lower()
    actor = str(context.get("actor") or "").lower()
    if lowered.startswith("document:") or kind == "document":
        return "document"
    if lowered.startswith("import:") or kind == "import":
        return "import"
    if lowered.startswith("dream"):
        return "dream_cycle"
    if lowered == "review" or kind == "review":
        return "review"
    if lowered.startswith("wiki") or actor == "wiki":
        return "wiki"
    if lowered in {"extraction", "background_extraction"} or actor == "extraction":
        return "chat"
    if lowered in {"", "live", "manual", "chat"} or actor == "manual":
        return "manual"
    return "other"


def _conversation_id(value: Any) -> str:
    return value if isinstance(value, str) and _CONVERSATION_ID.fullmatch(value) else ""


def _read_conversations(identifiers: list[str]) -> dict[str, tuple[str, bool]] | None:
    """Each saved chat's name and whether it is incognito, by id; ``None`` when the chats can't be read."""
    if not identifiers:
        return {}

    def select(conn, _tables):
        columns = {row[1] for row in conn.execute('PRAGMA table_info("thread_meta")')}
        private = "incognito<>0" if "incognito" in columns else "0"
        marks = ",".join("?" * len(identifiers))
        return (
            "SELECT substr(thread_id,1,129) thread_id, substr(COALESCE(name,''),1,257) name,"
            f" {private} private, 1 matched FROM thread_meta WHERE thread_id IN ({marks})"
        )

    page = _read(
        get_threads_db_path(create_parent=False),
        {"thread_meta": "thread_id name"},
        select,
        tuple(identifiers),
        lambda row: _RawValue(
            json.dumps([row["thread_id"], _bounded_text(row["name"], 256), bool(row["private"])])
        ),
        _RawPage,
        "memory-conversations",
        0,
        None,
        len(identifiers),
    )
    if page.availability == "missing":
        return {}
    if page.availability != "available":
        return None
    found: dict[str, tuple[str, bool]] = {}
    for item in page.items:
        identifier, name, private = json.loads(item.value)
        found[identifier] = (name, private)
    return found


def _conversation(
    identifier: str, saved: dict[str, tuple[str, bool]] | None, remembered_name: str = ""
) -> MemoryConversation:
    if saved is None:
        return MemoryConversation(identifier, _bounded_text(remembered_name, 256), "unknown")
    if identifier not in saved:
        return MemoryConversation("", _bounded_text(remembered_name, 256), "deleted")
    name, private = saved[identifier]
    if private:
        # An incognito chat is never named or linked from memory.
        return MemoryConversation("", "", "private")
    return MemoryConversation(identifier, name or _bounded_text(remembered_name, 256), "present")


def _read_document(document_id: str, remembered_name: str) -> MemoryDocument:
    """The document a memory was read from, from the document store as it stands now."""
    name = _bounded_text(remembered_name, 256).replace("\\", "/").rsplit("/", 1)[-1]
    if not document_id:
        return MemoryDocument("", name, "unknown")

    def select(conn, tables):
        removed = "0"
        if "document_removals" in tables:
            columns = {row[1] for row in conn.execute('PRAGMA table_info("document_removals")')}
            if {"target", "snapshot", "result"}.issubset(columns):
                # The library's own rule: a completed removal of this very file, not of an earlier copy.
                removed = """EXISTS(SELECT 1 FROM document_removals d
                    WHERE d.target=j.id AND json_extract(d.result,'$.document_id')=j.id
                    AND json_extract(d.result,'$.status')='complete'
                    AND json_extract(d.snapshot,'$.record.content_sha256')=j.content_sha256
                    AND json_extract(d.snapshot,'$.record.size_bytes')=j.size_bytes
                    AND json_extract(d.snapshot,'$.record.staged_path')=j.staged_path
                    AND json_extract(d.snapshot,'$.record.original_name')=j.original_name)"""
        return (
            "SELECT substr(j.original_name,-256) name,"
            f" {removed} removed, 1 matched FROM document_jobs j WHERE j.id=?"
        )

    page = _read(
        get_row_bot_data_dir(create=False) / "document_ingestion" / "jobs.db",
        {"document_jobs": "id original_name content_sha256 size_bytes staged_path"},
        select,
        (document_id,),
        lambda row: _RawValue(json.dumps([_text(row["name"]), bool(row["removed"])])),
        _RawPage,
        "memory-document:" + document_id,
        0,
        None,
        1,
    )
    if page.availability == "missing":
        return MemoryDocument(document_id, name, "removed")
    if page.availability != "available":
        return MemoryDocument(document_id, name, "unknown")
    if not page.items:
        return MemoryDocument(document_id, name, "removed")
    saved_name, removed = json.loads(page.items[0].value)
    saved_name = saved_name.replace("\\", "/").rsplit("/", 1)[-1] or name
    return MemoryDocument(document_id, saved_name, "removed" if removed else "present")


FORGET_LIMIT = 5000  # Memories one forget-by-source may take; more is refused, never cut.
_FORGET_SOURCE_ID = re.compile(r"[A-Za-z0-9:_.-]{1,128}")


def _prop(path: str) -> str:
    # json_extract on text that isn't JSON is an error in SQLite: read it only from valid JSON.
    return f"(CASE WHEN json_valid(properties) THEN json_extract(properties,'{path}') END)"


@dataclass(frozen=True)
class SourceSelection:
    """What forgetting one chat or one document takes, as one store holds it now (5.6 F2).

    ``entities`` and ``links`` are full rows. A chat's memories are those learned in it and nowhere else
    (``memory_origins``); its ``links`` are links learned only in it between memories that stay. A document's are the
    facts read from it, never its own memory in the graph (the hub that stands for it while it is in the library),
    with the links read from it that don't touch the hub. ``kept``: the memories it is in that also hold what was
    learned elsewhere, or may, which stay. ``returning``: those in use again, because only a forgotten one replaced
    them. ``put_back``: the ids of memories whose Put it back goes with it; ``put_back_elsewhere`` are those of them
    this chat isn't known to be in (nothing tells whose words those are).
    ``unrecorded``: for a chat, memories Row-Bot saved before 5.6, which record no chat at all.
    """

    kind: Literal["chat", "document"]
    source_id: str
    entities: tuple[dict[str, Any], ...]
    links: tuple[dict[str, Any], ...]
    kept: tuple[dict[str, Any], ...]
    returning: tuple[dict[str, Any], ...]
    put_back: frozenset[str]
    put_back_elsewhere: tuple[dict[str, Any], ...]
    unrecorded: int
    revision: str


def source_selection(conn: sqlite3.Connection, kind: str, source_id: str) -> SourceSelection:
    """The selection on *conn*, read inside the caller's transaction: the passive review and the write both use
    this, so what is forgotten is exactly what was counted."""
    if kind not in {"chat", "document"} or not isinstance(source_id, str) or not _FORGET_SOURCE_ID.fullmatch(
            source_id):
        raise KnowledgeViewError("invalid_knowledge_query")
    from row_bot import memory_evolution, unasked_changes
    from row_bot.knowledge_graph import SHARED_RECORD
    from row_bot.memory_origins import KEY

    conn.row_factory = sqlite3.Row
    origin = f"{kind}:{source_id}"
    listed = (f"(CASE WHEN json_valid(properties) THEN CASE WHEN json_type(properties,'$.{KEY}')='array'"
              f" THEN json_extract(properties,'$.{KEY}') END END)")
    # Learned here alone: its list says so, or, saved before there were lists, its label does and nothing changed it.
    alone = (f"({_prop(f'$.{KEY}[0]')}=? AND json_array_length({listed})=1"
             f" OR {listed} IS NULL AND created_at=updated_at)")
    among = f"EXISTS (SELECT 1 FROM json_each(COALESCE({listed},'[]')) WHERE value=?)"

    def rows(where: str, *values: Any, limit: int = -1) -> list[dict[str, Any]]:
        return [dict(row) for row in conn.execute(f"SELECT * FROM entities WHERE {where} ORDER BY id LIMIT ?",
                                                  (*values, limit))]

    if kind == "chat":
        entities = rows(f"{_prop('$.source_thread_id')}=? AND {alone} AND NOT {SHARED_RECORD}",
                        source_id, origin, limit=FORGET_LIMIT + 1)
        in_it = rows(f"{_prop('$.source_thread_id')}=? OR {_prop('$.source_context.thread_id')}=? OR {among}",
                     source_id, source_id, origin)
        unrecorded = conn.execute(
            f"SELECT COUNT(*) FROM entities WHERE source IN ('live','manual','chat') AND"
            f" {_prop('$.source_thread_id')} IS NULL AND {_prop('$.source_context.actor')}='manual'"
            f" AND {_prop('$.source_context.surface')} IS NULL").fetchone()[0]
        links = conn.execute(
            f"SELECT * FROM relations WHERE {_prop('$.source_thread_ids[0]')}=?"
            f" AND (CASE WHEN json_valid(properties) THEN json_array_length(properties,'$.source_thread_ids') END)=1"
            f" ORDER BY id LIMIT ?", (source_id, FORGET_LIMIT * 4 + 1)).fetchall()
    else:
        hub = "(entity_type='media' AND " + _prop("$.source_context.kind") + "='document')"
        learned = f"(source='document:'||? OR {_prop('$.source_context.document_id')}=?)"
        entities = rows(f"source='document:'||? AND {alone} AND NOT {hub} AND NOT {SHARED_RECORD}",
                        source_id, origin, limit=FORGET_LIMIT + 1)
        in_it = rows(f"({learned} OR {among}) AND NOT {hub}", source_id, source_id, origin)
        hubs = {row[0] for row in conn.execute(f"SELECT id FROM entities WHERE {learned} AND {hub}",
                                               (source_id, source_id))}
        links = [row for row in conn.execute(
            "SELECT * FROM relations WHERE source='document:'||? ORDER BY id LIMIT ?",
            (source_id, FORGET_LIMIT * 4 + 1)) if row["source_id"] not in hubs and row["target_id"] not in hubs]
        unrecorded = 0
    if len(entities) > FORGET_LIMIT or len(links) > FORGET_LIMIT * 4:
        raise KnowledgeViewError("knowledge_forget_too_many")
    forgotten = {row["id"] for row in entities}
    try:
        put_back = unasked_changes.on_offer(lambda key: next(iter(rows("id=?", key)), None), source_id)
    except (OSError, ValueError, KeyError, TypeError) as error:  # The forget itself doesn't need them.
        logger.warning("What updates changed couldn't be read for a forget (%s)", type(error).__name__)
        put_back = {}
    kept = {row["id"]: row for row in in_it if row["id"] not in forgotten}
    beside = []
    for key, here in put_back.items():
        if key not in forgotten and key not in kept:
            [row] = rows("id=?", key)
            if here:  # Changed by this chat before memories said so themselves.
                kept[key] = row
            else:
                beside.append(row)
    returning = tuple(row for row, successor in memory_evolution.left_replaced(conn, forgotten) if not successor)
    # A link to a forgotten memory goes with it (and comes back with it): only the others are listed here.
    link_rows = tuple(dict(row) for row in links
                      if row["source_id"] not in forgotten and row["target_id"] not in forgotten)
    digest = hashlib.sha256(json.dumps([kind, source_id], ensure_ascii=True).encode())
    for row in (*entities, *link_rows, sorted(kept), sorted(row["id"] for row in returning), sorted(frozenset(put_back) - forgotten)):
        digest.update(json.dumps(row, sort_keys=True, ensure_ascii=True, separators=(",", ":"),
                                 default=str).encode())
        digest.update(b"\n")
    return SourceSelection(kind, source_id, tuple(entities), link_rows, tuple(kept.values()), returning,
                           frozenset(put_back) - forgotten, tuple(beside), int(unrecorded), digest.hexdigest())


def read_source_selection(kind: str, source_id: str) -> tuple[str, SourceSelection | None]:
    """The selection from a passive read-only snapshot: (availability, selection)."""
    found: list[SourceSelection] = []
    refused: list[KnowledgeViewError] = []

    def select(conn, _tables):
        try:
            found.append(source_selection(conn, kind, source_id))
        except KnowledgeViewError as error:
            refused.append(error)  # The read itself is fine: say why, not "unavailable".
        return "SELECT 1 matched"

    page = _read(get_memory_db_path(create_parent=False), {"entities": "id properties source",
                 "relations": "id source_id target_id properties source"}, select, (),
                 lambda _row: _RawValue(""), _RawPage, "forget-source", 0, None, 1)
    if refused:
        raise refused[0]
    if page.availability != "available":
        return page.availability, None
    return "available", found[0]


def _empty_provenance(availability: str, entity_id: str = "") -> MemoryProvenance:
    return MemoryProvenance(
        1, availability, entity_id, "", "other", None, None, None, "", (), "", "", None, "",
        "missing", (),
    )


def read_memory_provenance(entity_id: str) -> MemoryProvenance:
    """Where one memory came from (a chat and message, a document, an import, the person, the Dream Cycle or
    Review memory) and its last five recalls, from the same recall log Knowledge › Activity reads.

    Passive like every read here: it opens the stores read only and initializes nothing. A chat is linked only
    while it exists and isn't incognito; a document only while it is in the library.
    """
    detail = read_saved_entity_detail(entity_id)
    if detail.availability != "available":
        return _empty_provenance(detail.availability)
    page = _read(
        get_memory_db_path(create_parent=False),
        {"entities": "id properties source"},
        "SELECT substr(properties,1,65537) properties, substr(source,1,4097) source, 1 matched"
        " FROM entities WHERE id=?",
        (detail.id,),
        lambda row: _RawValue(json.dumps([_text(row["properties"]), _text(row["source"])])),
        _RawPage,
        "memory-provenance:" + detail.id,
        0,
        None,
        1,
    )
    if page.availability != "available" or not page.items:
        return _empty_provenance(page.availability if page.availability != "available" else "missing")
    raw_properties, source = json.loads(page.items[0].value)
    props = _safe_properties(raw_properties)
    context = props.get("source_context") if isinstance(props.get("source_context"), dict) else {}
    origin = memory_origin(source, context)

    learned_in = _conversation_id(props.get("source_thread_id")) or (
        _conversation_id(context.get("thread_id")) if origin == "chat" else ""
    )
    remembered_name = props.get("source_thread_name") or context.get("thread_name") or ""
    uses_availability, rows = _audit_rows("memory_recall_trace.json")
    recalls: list[dict[str, Any]] = []
    for row in reversed(rows):
        selected = row.get("selected_ids") if isinstance(row.get("selected_ids"), list) else []
        if row.get("allowed") and detail.id in selected[:64]:
            recalls.append(row)
            if len(recalls) == _PROVENANCE_USES:
                break
    wanted = list(
        dict.fromkeys(
            value
            for value in [learned_in, *(_conversation_id(row.get("thread_id")) for row in recalls)]
            if value
        )
    )
    saved = _read_conversations(wanted)

    document = None
    if origin == "document":
        document_id = context.get("document_id")
        suffix = source[len("document:"):] if source.lower().startswith("document:") else ""
        if not isinstance(document_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", document_id):
            document_id = suffix if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", suffix) else ""
        document = _read_document(
            document_id,
            context.get("display_name") or context.get("document_title") or (suffix if not document_id else ""),
        )
    message_index = props.get("source_message_index")
    message_index = message_index if type(message_index) is int and 0 <= message_index <= 2**31 - 1 else None
    uses = tuple(
        MemoryUse(
            _bounded_text(row.get("ts") or row.get("timestamp"), 128),
            _bounded_text(row.get("runtime_surface"), 64),
            _conversation(identifier, saved) if (identifier := _conversation_id(row.get("thread_id"))) else None,
        )
        for row in recalls
    )
    return MemoryProvenance(
        1,
        "available",
        detail.id,
        detail.revision,
        origin,
        _conversation(learned_in, saved, remembered_name) if learned_in else None,
        message_index if learned_in else None,
        document,
        detail.source_label,
        detail.project_ids,
        detail.created_at,
        detail.updated_at,
        detail.recall_count,
        detail.last_recalled_at,
        uses_availability,
        uses if uses_availability == "available" else (),
    )


def list_saved_documents(
    *,
    query: str = "",
    status: str | None = None,
    cursor: str | None = None,
    limit: int = 50,
    document_id: str | None = None,
    project: str = "",
    linked: Collection[str] = (),
) -> DocumentSummaryPage:
    """Read saved jobs, records, and legacy markers without probing live indexes.

    Newest first. ``removed`` filters like a status: a removed document keeps its job's old one.
    With a *project*, only its documents, whose ids are *linked*; with ``GENERAL``, only those not *linked* to any.
    The total and the cursor count what is left.
    ``document_id`` reads just that document, with the same states as its row (C2).
    """
    if document_id is not None and (
        not isinstance(document_id, str) or not re.fullmatch(r"[A-Za-z0-9:_-]{1,128}", document_id)
    ):
        raise KnowledgeViewError("invalid_knowledge_query")
    kind = "documents" if document_id is None else "documents:" + document_id
    term, key, offset, expected = _parameters(kind, query, (status, project or None), cursor, limit)
    if status is not None and status not in _STATUSES | {"unknown", "removed"}:
        raise KnowledgeViewError("invalid_knowledge_query")
    root = get_row_bot_data_dir(create=False)
    marker_availability, markers = _legacy_document_markers(root)
    if document_id is not None:
        markers = tuple(marker for marker in markers if marker["id"] == document_id)
    if marker_availability == "unavailable":
        return _document_page_unavailable(expected)
    database = root / "document_ingestion" / "jobs.db"
    if not database.is_file() and marker_availability == "available":
        # Known only by name, so none is in a project.
        return _legacy_document_page(
            markers if project in ("", GENERAL) else [], term, status, key, offset, expected, limit
        )
    marker_json = json.dumps(markers, ensure_ascii=True, separators=(",", ":"))
    sql = """
        WITH legacy AS (
            SELECT json_extract(value,'$.id') id, json_extract(value,'$.name') name,
                json_extract(value,'$.order') catalog_order
            FROM json_each(?)
        ), saved AS (
            SELECT j.id, j.original_name name, j.status, j.stage,
                j.index_progress_current index_current, j.index_progress_total index_total,
                j.extraction_progress_current extraction_current,
                j.extraction_progress_total extraction_total, j.updated_at, j.error_code,
                1 has_job, (r.document_id IS NOT NULL) has_record, 0 removed, 0 waiting,
                (r.document_id IS NOT NULL AND j.completed_at!='' AND r.completed_at!=''
                 AND j.completed_at=r.completed_at AND j.staged_path=r.staged_path
                 AND j.content_sha256=r.content_sha256 AND j.size_bytes=r.size_bytes) consistent,
                0 legacy_order, j.id catalog_order, NULL batch_id
            FROM document_jobs j LEFT JOIN document_records r ON r.document_id=j.id
            UNION ALL
            SELECT r.document_id, r.original_name, 'unknown', 'unknown',
                NULL,NULL,NULL,NULL,r.completed_at,NULL,0,1,0,0,0,0,r.document_id,NULL
            FROM document_records r LEFT JOIN document_jobs j ON j.id=r.document_id
            WHERE j.id IS NULL
        ), catalog AS (
            SELECT * FROM saved
            UNION ALL
            SELECT legacy.id, legacy.name, 'unknown', 'unknown',
                NULL,NULL,NULL,NULL,'',NULL,0,0,0,0,0,1,legacy.catalog_order,NULL
            FROM legacy
            WHERE NOT EXISTS (
                SELECT 1 FROM document_records r WHERE r.original_name=legacy.name
            )
        )
        SELECT substr(id,1,129) id, substr(name,-256) name, substr(status,1,64) status,
            substr(stage,1,64) stage, index_current,index_total,extraction_current,extraction_total,
            substr(updated_at,1,64) updated_at,substr(error_code,1,129) error_code,
            has_job,has_record,consistent,removed,waiting,substr(batch_id,1,129) batch_id,
            length(name)>256 truncated,
            ((? IS NULL OR (CASE WHEN has_job AND NOT has_record AND removed THEN 'removed'
              WHEN status IN
              ('staging','queued','indexing','searchable','extracting','completed','failed','cancelled','skipped_duplicate')
              THEN status ELSE 'unknown' END)=?)
              AND (?='' OR instr(lower(name),lower(?))>0)
              AND (? IS NULL OR catalog.id=?)
              AND (?='' OR (catalog.id IN (SELECT value FROM json_each(?)))=?)) matched
        FROM catalog ORDER BY legacy_order, updated_at DESC, catalog_order
    """
    required = {
        "document_jobs": "id original_name status stage index_progress_current index_progress_total extraction_progress_current extraction_progress_total updated_at completed_at staged_path content_sha256 size_bytes error_code",
        "document_records": "document_id original_name completed_at staged_path content_sha256 size_bytes",
    }

    def removal_projection(conn, ordinary_tables):
        projected = _waiting_projection(conn, ordinary_tables, sql)
        # Only made searchable (H2): "searchable" once done, never "completed", which means read in full.
        # A store this version hasn't opened for writing yet has no such column.
        if any(row[1] == "read_depth" for row in conn.execute('PRAGMA table_info("document_records")')):
            projected = projected.replace(
                "SELECT j.id, j.original_name name, j.status,",
                "SELECT j.id, j.original_name name, CASE WHEN j.status='completed' AND r.read_depth='search' AND j.completed_at=r.completed_at "
                "THEN 'searchable' ELSE j.status END status,",
                1,
            )
        # Legacy stores without the K07 table remain readable. When present,
        # consult its canonical snapshot within this same read transaction.
        if "document_removals" not in ordinary_tables:
            return projected
        columns = list(conn.execute('PRAGMA table_xinfo("document_removals")'))
        if any(row[6] != 0 for row in columns) or not {
            "target",
            "snapshot",
            "result",
        }.issubset({row[1] for row in columns}):
            raise ValueError("Unsupported saved removal schema")
        removed = """EXISTS(SELECT 1 FROM document_removals d
            WHERE d.target=j.id AND json_extract(d.result,'$.document_id')=j.id
            AND json_extract(d.result,'$.status')='complete'
            AND json_extract(d.snapshot,'$.record.content_sha256')=j.content_sha256
            AND json_extract(d.snapshot,'$.record.size_bytes')=j.size_bytes
            AND json_extract(d.snapshot,'$.record.staged_path')=j.staged_path
            AND json_extract(d.snapshot,'$.record.original_name')=j.original_name) removed"""
        return projected.replace("0 removed", removed, 1)

    return _read(
        database,
        required,
        removal_projection,
        (marker_json, status, status, term, term, document_id, document_id, project,
         json.dumps(sorted(linked)), int(project != GENERAL)),
        _document,
        DocumentSummaryPage,
        key,
        offset,
        expected,
        limit,
    )


def _empty_graph_snapshot(
    availability: Literal["missing", "unavailable", "corrupt"],
) -> KnowledgeGraphSnapshot:
    return KnowledgeGraphSnapshot(
        1,
        availability,
        hashlib.sha256(availability.encode()).hexdigest(),
        (),
        (),
        0,
        0,
        0,
        0,
        False,
        None,
        (),
        (),
        KnowledgeStatusCounts(0, 0, 0, 0),
    )


def read_knowledge_graph(*, limit: int = 250, project: str = "") -> KnowledgeGraphSnapshot:
    """Return one bounded, passive graph snapshot without initializing owners.

    With a *project* (or ``GENERAL``), only its memories and the links between them. They are chosen before the limit
    cuts, so no memories here means the project has none, and the total says how many a cut left out.

    The projection excludes raw properties, embeddings, database paths, and
    unbounded provenance. Nodes and their in-scope edges are read in one SQLite
    snapshot so counts, revisions, and topology agree.
    """
    if (type(limit) is not int or not 1 <= limit <= _GRAPH_NODE_LIMIT
            or not isinstance(project, str) or not re.fullmatch(r"[A-Za-z0-9_-]{0,64}", project)):
        raise KnowledgeViewError("invalid_knowledge_query")
    path = get_memory_db_path(create_parent=False)
    root = get_row_bot_data_dir(create=False).absolute()
    try:
        for target in (
            path,
            path.with_name(path.name + "-wal"),
            path.with_name(path.name + "-shm"),
        ):
            candidate = root
            for component in target.absolute().relative_to(root).parts:
                candidate = candidate / component
                try:
                    metadata = candidate.lstat()
                except FileNotFoundError:
                    break
                if stat.S_ISLNK(metadata.st_mode) or getattr(
                    metadata, "st_file_attributes", 0
                ) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                    raise ValueError("Linked saved store")
        if not path.is_file():
            return _empty_graph_snapshot("missing")
        conn = sqlite3.connect(
            path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1
        )
        try:
            deadline = time.monotonic() + _QUERY_SECONDS
            steps = 0

            def interrupted() -> bool:
                nonlocal steps
                steps += 1000
                return steps >= _SQLITE_STEP_LIMIT or time.monotonic() >= deadline

            conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _SQLITE_VALUE_LIMIT)
            conn.set_progress_handler(interrupted, 1000)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            tables = {
                row[1]
                for row in conn.execute("PRAGMA table_list")
                if row[0] == "main" and row[2] == "table"
            }
            required = {
                "entities": {
                    "id",
                    "entity_type",
                    "subject",
                    "description",
                    "aliases",
                    "properties",
                    "source",
                    "updated_at",
                },
                "relations": {
                    "id",
                    "source_id",
                    "target_id",
                    "relation_type",
                    "updated_at",
                },
            }
            for table, columns in required.items():
                if table not in tables:
                    return _empty_graph_snapshot("missing")
                if any(
                    row[6] != 0
                    for row in conn.execute(f'PRAGMA table_xinfo("{table}")')
                ):
                    raise ValueError("Computed saved schema")
                found = {
                    row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')
                }
                if not columns.issubset(found):
                    raise ValueError("Unsupported saved schema")

            memory_scopes = _memory_scopes(conn, project)
            total_entities = memory_scopes.chosen if project else memory_scopes.total
            total_relations = int(conn.execute(
                "SELECT COUNT(*) FROM relations"
                + (" WHERE in_scope(source_id) AND in_scope(target_id)" if project else "")
            ).fetchone()[0])
            rows = conn.execute(
                """
                WITH linked AS (
                  -- Counted through the relations' own indexes: grouping every link took most of this read's work.
                  SELECT id, (SELECT COUNT(*) FROM relations WHERE source_id=entities.id)
                    + (SELECT COUNT(*) FROM relations WHERE target_id=entities.id) relation_count
                  FROM entities WHERE ?='' OR in_scope(id)
                ), chosen AS (
                  SELECT e.rowid,l.relation_count FROM linked l JOIN entities e ON e.id=l.id
                  ORDER BY (lower(trim(e.subject))='user') DESC,l.relation_count DESC,e.updated_at DESC,e.id LIMIT ?
                )
                SELECT substr(e.id,1,129) id,substr(e.entity_type,1,65) entity_type,
                  substr(e.subject,1,257) subject,substr(e.description,1,1025) description,
                  substr(e.aliases,1,4097) aliases,substr(e.properties,1,65537) properties,
                  substr(e.source,1,4097) source,substr(e.updated_at,1,129) updated_at,
                  c.relation_count
                FROM chosen c JOIN entities e ON e.rowid=c.rowid
                ORDER BY (lower(trim(e.subject))='user') DESC,c.relation_count DESC,e.updated_at DESC,e.id
                """,
                (project, limit + 1),
            ).fetchall()
            truncated = len(rows) > limit
            rows = rows[:limit]
            nodes: list[KnowledgeGraphNode] = []
            scopes = Scopes()
            node_ids: list[str] = []
            entity_types: set[str] = set()
            sources: set[str] = set()
            digest = hashlib.sha256()
            for row in rows:
                raw = dict(row)
                if any(
                    not isinstance(raw[key], str)
                    for key in (
                        "id",
                        "entity_type",
                        "subject",
                        "description",
                        "aliases",
                        "properties",
                        "source",
                        "updated_at",
                    )
                ):
                    raise ValueError("Invalid graph value")
                identifier = _identity(raw["id"])
                entity_type = _bounded_text(raw["entity_type"], 64) or "concept"
                subject = _bounded_text(raw["subject"], 256) or "Untitled memory"
                description = _bounded_text(raw["description"], 1024)
                updated_at = _bounded_text(raw["updated_at"], 128)
                props = _safe_properties(raw["properties"])
                source = _source_bucket(raw["source"], props)
                status, tier = _status_and_tier(props, raw["source"], raw["entity_type"])
                aliases, _alias_count = _string_items(
                    raw["aliases"], limit=64, item_limit=256
                )
                normalized = {" ".join(subject.casefold().split())}
                normalized.update(" ".join(item.casefold().split()) for item in aliases)
                relation_count = max(0, int(raw["relation_count"]))
                revision = hashlib.sha256(
                    json.dumps(raw, sort_keys=True, ensure_ascii=True).encode()
                ).hexdigest()
                node = KnowledgeGraphNode(
                    identifier,
                    revision,
                    subject,
                    description,
                    entity_type,
                    source,
                    updated_at,
                    relation_count,
                    relation_count == 0,
                    "user" in normalized,
                    status,
                    tier,
                    _source_label(raw["source"], source),
                    memory_project_ids(raw, scopes),
                )
                nodes.append(node)
                node_ids.append(identifier)
                entity_types.add(entity_type)
                sources.add(source)
                digest.update(
                    json.dumps(asdict(node), sort_keys=True, ensure_ascii=True).encode()
                )
                digest.update(b"\n")

            edges: list[KnowledgeGraphEdge] = []
            if node_ids:
                placeholders = ",".join("?" for _ in node_ids)
                # "+target_id" keeps SQLite from probing its index once per
                # (source, target) pair, which squares with thousands of memories.
                edge_rows = conn.execute(
                    f"""SELECT substr(id,1,129) id,substr(source_id,1,129) source_id,
                      substr(target_id,1,129) target_id,substr(relation_type,1,65) relation_type,
                      substr(updated_at,1,129) updated_at FROM relations
                      WHERE source_id IN ({placeholders}) AND +target_id IN ({placeholders})
                      ORDER BY updated_at DESC,id LIMIT ?""",
                    (*node_ids, *node_ids, _GRAPH_EDGE_LIMIT + 1),
                ).fetchall()
                if len(edge_rows) > _GRAPH_EDGE_LIMIT:
                    truncated = True
                    edge_rows = edge_rows[:_GRAPH_EDGE_LIMIT]
                for row in edge_rows:
                    edge = KnowledgeGraphEdge(
                        _identity(row["id"]),
                        _identity(row["source_id"]),
                        _identity(row["target_id"]),
                        _bounded_text(row["relation_type"], 64) or "related_to",
                        _bounded_text(row["updated_at"], 128),
                    )
                    edges.append(edge)
                    digest.update(
                        json.dumps(
                            asdict(edge), sort_keys=True, ensure_ascii=True
                        ).encode()
                    )
                    digest.update(b"\n")
            if time.monotonic() >= deadline:
                raise ValueError("Saved query budget exceeded")
            center_id = next((item.id for item in nodes if item.is_user), None)
            if center_id is None and nodes:
                center_id = nodes[0].id
            return KnowledgeGraphSnapshot(
                1,
                "available",
                digest.hexdigest(),
                tuple(nodes),
                tuple(edges),
                total_entities,
                total_relations,
                len(nodes),
                len(edges),
                truncated or total_entities > len(nodes),
                center_id,
                tuple(sorted(entity_types)),
                tuple(sorted(sources)),
                KnowledgeStatusCounts(**memory_scopes.statuses),
                project,
                memory_scopes.total,
                memory_scopes.counts,
                memory_scopes.left_out,
            )
        finally:
            conn.close()
    except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError):
        return _empty_graph_snapshot("unavailable")


_DETAIL_SUMMARY_CHARS = 20000
_DETAIL_SECTION_CHARS = 2000
_READER_LOCATIONS = {"local", "remote", "cloud", "unknown"}


def _empty_section_page(availability: str) -> DocumentSectionPage:
    return DocumentSectionPage(1, hashlib.sha256(availability.encode()).hexdigest(), (), None, None, availability)


def _reader(context) -> DocumentReader | None:
    value = context.get("read_with") if isinstance(context, dict) else None
    if not isinstance(value, dict):
        return None
    model_ref, provider, location = (value.get(key) for key in ("model_ref", "provider_id", "execution_location"))
    if not (isinstance(model_ref, str) and 1 <= len(model_ref) <= 512 and isinstance(provider, str)
            and 1 <= len(provider) <= 128 and location in _READER_LOCATIONS):
        return None
    connection = value.get("connection")
    return DocumentReader(model_ref, provider, location, connection[:128] if isinstance(connection, str) else "")


_NOT_REMOVED = """ AND NOT EXISTS (SELECT 1 FROM document_removals d
    WHERE d.target={owner} OR (d.target='*' AND json_valid(d.snapshot) AND EXISTS (
        SELECT 1 FROM json_each(d.snapshot,'$.documents') WHERE value={owner})))"""


def _section(row) -> DocumentSection:
    return DocumentSection(_number(row["window_index"]) or 0, _text(row["summary"]), bool(row["truncated"]))


def _sections_sql(_conn, ordinary_tables, table="document_map_summaries", owner="job_id") -> str:
    """A document's section summaries; none once the person asked to remove it, however far the removal got."""
    return (
        f"SELECT window_index, substr(summary,1,{_DETAIL_SECTION_CHARS}) summary,"
        f" length(summary)>{_DETAIL_SECTION_CHARS} truncated, 1 matched"
        f" FROM {table} s WHERE s.{owner}=?"
        + (_NOT_REMOVED.format(owner=f"s.{owner}") if "document_removals" in ordinary_tables else "")
        + " ORDER BY window_index"
    )


def read_document_detail(
    document_id: str,
    *,
    sections_cursor: str | None = None,
    facts_cursor: str | None = None,
    limit: int = 50,
) -> DocumentDetail:
    """One document's page (C2), read passively like every view here: nothing is initialized or written.

    Its row as the library shows it, the file, the model that read it (when its processing recorded one),
    the summary Row-Bot wrote (its hub memory), the stored section summaries and the facts found in it,
    both paged. A document read before sections were stored, or added only, shows what it has; one that was
    removed never shows its sections. Clear finished takes the job, so its file and sections are then its record's.
    """
    page = list_saved_documents(document_id=document_id, limit=1)
    empty_facts = EntitySummaryPage(1, hashlib.sha256(b"missing").hexdigest(), (), None, None, "missing")
    if page.availability == "unavailable":
        return DocumentDetail(1, "unavailable", None, "", None, "", "", None, "", "", False,
                              _empty_section_page("unavailable"), empty_facts)
    document = page.items[0] if page.items else None
    if document is None:
        return DocumentDetail(1, page.availability, None, "", None, "", "", None, "", "", False,
                              _empty_section_page("missing"), empty_facts)
    jobs = get_row_bot_data_dir(create=False) / "document_ingestion" / "jobs.db"
    extension, size, created, completed = "", None, "", ""
    sections = _empty_section_page("missing")
    if document.record_state in {"saved", "job_only", "partial", "removed"}:
        file_page = _read(
            jobs,
            {"document_jobs": "id extension size_bytes created_at completed_at"},
            "SELECT substr(extension,1,16) extension, size_bytes, substr(created_at,1,64) created_at,"
            " substr(completed_at,1,64) completed_at, 1 matched FROM document_jobs WHERE id=?",
            (document.id,),
            lambda row: _RawValue(json.dumps([_text(row["extension"]), _number(row["size_bytes"]),
                                              _text(row["created_at"]), _text(row["completed_at"])])),
            _RawPage, "document-file:" + document.id, 0, None, 1,
        )
        if file_page.items:
            extension, size, created, completed = json.loads(file_page.items[0].value)
        term, key, offset, expected = _parameters(
            "document-sections:" + document.id, "", None, sections_cursor, limit
        )
        del term
        sections = _read(
            jobs,
            {"document_map_summaries": "job_id window_index summary"},
            _sections_sql,
            (document.id,),
            _section,
            DocumentSectionPage, key, offset, expected, limit,
        )
    elif document.record_state == "record_only" and not document.id.startswith("legacy:"):
        file_page = _read(
            jobs,
            {"document_records": "document_id original_name size_bytes completed_at"},
            "SELECT substr(original_name,-256) name, size_bytes, substr(completed_at,1,64) completed_at, 1 matched"
            " FROM document_records WHERE document_id=?",
            (document.id,),
            lambda row: _RawValue(json.dumps([PurePosixPath(_text(row["name"]).replace("\\", "/")).suffix.lower()[:16],
                                              _number(row["size_bytes"]), _text(row["completed_at"])])),
            _RawPage, "document-file:" + document.id, 0, None, 1,
        )
        if file_page.items:
            extension, size, completed = json.loads(file_page.items[0].value)
        _, key, offset, expected = _parameters("document-sections:" + document.id, "", None, sections_cursor, limit)
        sections = _read(
            jobs,
            {},
            lambda _conn, tables: _sections_sql(_conn, tables, "document_sections", "document_id")
            if "document_sections" in tables
            else "SELECT 0 window_index, '' summary, 0 truncated, 0 matched WHERE ?=''",
            (document.id,), _section, DocumentSectionPage, key, offset, expected, limit,
        )
    # The hub memory carries the summary; every memory Row-Bot took from the document shares its source.
    # Only versions before 4.6.0 named it by the file, which another document may share: never for any other row.
    source = document.id
    if document.id.startswith("legacy:"):
        _, markers = _legacy_document_markers(get_row_bot_data_dir(create=False))
        source = next((marker["name"] for marker in markers if marker["id"] == document.id), document.id)
    source = "document:" + source
    memory = get_memory_db_path(create_parent=False)
    hub_page = _read(
        memory,
        {"entities": "id entity_type description properties source created_at"},
        f"SELECT substr(id,1,129) id, substr(description,1,{_DETAIL_SUMMARY_CHARS}) description,"
        f" length(description)>{_DETAIL_SUMMARY_CHARS} truncated,"
        " CASE WHEN json_valid(properties) THEN substr(json_extract(properties,'$.source_context'),1,65536)"
        " END context, 1 matched"
        f" FROM entities WHERE entity_type='media' AND source=? ORDER BY created_at, id LIMIT 1",
        (source,),
        lambda row: _RawValue(json.dumps([_identity(row["id"]), _text(row["description"]),
                                          bool(row["truncated"]), row["context"]])),
        _RawPage, "document-hub:" + document.id, 0, None, 1,
    )
    hub_id, summary, summary_truncated, reader = "", "", False, None
    if hub_page.items:
        hub_id, summary, summary_truncated, context = json.loads(hub_page.items[0].value)
        try:
            reader = _reader(json.loads(context)) if isinstance(context, str) else None
        except ValueError:
            reader = None
    term, key, offset, expected = _parameters("document-facts:" + document.id, "", None, facts_cursor, limit)
    del term
    facts = _read(
        memory,
        {"entities": "id entity_type subject description source updated_at"},
        "SELECT substr(id,1,129) id, substr(entity_type,1,64) entity_type, substr(subject,1,256) subject,"
        " substr(description,1,1000) description, substr(updated_at,1,64) updated_at,"
        " (length(subject)>256 OR length(description)>1000 OR length(entity_type)>64) truncated, 1 matched"
        " FROM entities WHERE source=? AND id!=? ORDER BY updated_at DESC, id",
        (source, hub_id),
        _entity, EntitySummaryPage, key, offset, expected, limit,
    )
    return DocumentDetail(1, "available", document, extension, size, created, completed, reader, hub_id,
                          summary, summary_truncated, sections, facts)
