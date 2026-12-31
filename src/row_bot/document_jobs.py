"""Durable, FIFO coordination for the bounded document-ingestion pipeline."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import stat
from typing import Any
import pathlib
import re
import shutil
import sqlite3
import sys
import threading
import time
import traceback
import unicodedata
import uuid
import weakref
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Callable, Iterator

from row_bot import file_replace, sqlite_cleanup
from row_bot.data_paths import get_row_bot_data_dir, under_present_name

logger = logging.getLogger(__name__)

UPLOAD_CHUNK_BYTES = 1024 * 1024
MAX_UPLOAD_BYTES = 256 * 1024 * 1024
MIN_STAGING_FREE_BYTES = 2 * 1024 * 1024 * 1024
EMBEDDING_BATCH_SIZE = 32
INDEX_SEGMENT_CHUNKS = 2_000
REDUCTION_GROUP_SIZE = 8
LEASE_SECONDS = 90

JOB_STATUSES = {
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
JOB_STAGES = {
    "upload",
    "parse",
    "embed",
    "index_commit",
    "knowledge_map",
    "knowledge_reduce",
    "knowledge_commit",
    "finalize",
}
BATCH_STATUSES = {
    "staging",
    "queued",
    "running",
    "paused",
    "completed",
    "completed_with_errors",
    "cancelled",
}
TERMINAL_JOB_STATUSES = {"completed", "failed", "cancelled", "skipped_duplicate"}
_TERMINAL = ",".join(f"'{status}'" for status in sorted(TERMINAL_JOB_STATUSES))
MAX_REVIEWED_DOCUMENTS = 50  # What one go-ahead covers.
# Finished without ever completing: these never reach search on their own.
UNFINISHED_TERMINAL_JOB_STATUSES = {"failed", "cancelled", "skipped_duplicate"}
ACTIVE_JOB_STATUSES = {"indexing", "extracting"}

_JOB_TRANSITIONS = {
    "staging": {"queued", "failed", "cancelled", "skipped_duplicate"},
    "queued": {"indexing", "failed", "cancelled"},
    "indexing": {"queued", "searchable", "failed", "cancelled"},
    "searchable": {"extracting", "completed", "failed", "cancelled"},
    "extracting": {"searchable", "completed", "failed", "cancelled"},
    "completed": set(),
    "failed": {"queued"},
    "cancelled": set(),
    "skipped_duplicate": set(),
}

_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_UNSAFE_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DATABASE_LOCKS = weakref.WeakValueDictionary()
_DATABASE_LOCKS_GUARD = threading.Lock()


def _database_write_lock(path: pathlib.Path):
    """Share the existing writer boundary across service instances for one DB."""
    key = os.path.normcase(str(path.resolve()))
    with _DATABASE_LOCKS_GUARD:
        lock = _DATABASE_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _DATABASE_LOCKS[key] = lock
        return lock


def _rename_source_no_replace(source: pathlib.Path, destination: pathlib.Path) -> None:
    """Retain a source name atomically without overwriting a recovery entry."""
    if sys.platform == "win32":
        file_replace.rename(source, destination)  # Windows rename rejects existing destinations.
        return
    import ctypes

    library = ctypes.CDLL(None, use_errno=True)
    try:
        if sys.platform == "darwin":
            rename = library.renamex_np
            rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
            arguments = (os.fsencode(source.absolute()), os.fsencode(destination.absolute()), 4)  # RENAME_EXCL
        elif sys.platform.startswith("linux"):
            rename = library.renameat2
            rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            arguments = (-100, os.fsencode(source.absolute()), -100, os.fsencode(destination.absolute()), 1)  # RENAME_NOREPLACE
        else:
            raise AttributeError("Unsupported exclusive rename platform")
    except AttributeError as exc:
        raise DocumentJobError("Exclusive source retention is unavailable; preserve for review") from exc
    rename.restype = ctypes.c_int
    if rename(*arguments) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(source))


_PASSING_ERRORS = frozenset({
    sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CANTOPEN,
    sqlite3.SQLITE_FULL, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_PERM, sqlite3.SQLITE_NOMEM,
    sqlite3.SQLITE_INTERRUPT,
})


class DocumentJobError(RuntimeError):
    """Base class for durable ingestion errors."""


class InvalidJobTransition(DocumentJobError):
    """Raised when a caller requests an illegal state transition."""


class DocumentCancelled(DocumentJobError):
    """Raised at a pipeline cancellation checkpoint."""


@dataclass(frozen=True)
class DocumentBatch:
    id: str
    created_at: str
    updated_at: str
    status: str
    pause_requested: bool
    cancel_requested: bool


@dataclass(frozen=True)
class DocumentJob:
    id: str
    batch_id: str
    sequence: int
    original_name: str
    stored_name: str
    staged_path: str
    content_sha256: str
    size_bytes: int
    extension: str
    status: str
    stage: str
    index_progress_current: int
    index_progress_total: int
    extraction_progress_current: int
    extraction_progress_total: int
    attempt: int
    cancel_requested: bool
    error_code: str
    error_message: str
    created_at: str
    updated_at: str
    started_at: str
    searchable_at: str
    completed_at: str


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def sanitize_original_name(original_name: str) -> str:
    """Return a cross-platform, basename-only upload name."""
    normalized = unicodedata.normalize("NFC", str(original_name or ""))
    normalized = normalized.replace("\\", "/").split("/")[-1].strip()
    normalized = _UNSAFE_FILENAME.sub("_", normalized)
    normalized = re.sub(r"_+", "_", normalized).strip(" ._")
    if not normalized:
        normalized = "document"
    path = pathlib.Path(normalized)
    stem = path.stem[:120].rstrip(" .") or "document"
    suffix = path.suffix[:20].lower()
    if stem.upper() in _WINDOWS_RESERVED_NAMES:
        stem = f"_{stem}"
    return f"{stem}{suffix}"


def _open_protected_source(path, *, dir_fd=None) -> int:
    """Open a no-follow source; Windows also denies concurrent write/delete."""
    if os.name != "nt":
        return os.open(path,os.O_RDONLY | os.O_NOFOLLOW | getattr(os,"O_NONBLOCK",0),dir_fd=dir_fd)
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32",use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,wintypes.LPVOID,
                       wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    handle = create(str(path),0x80000000,0x1,None,3,0x00200000,None)
    if handle == wintypes.HANDLE(-1).value:
        raise DocumentJobError("Document source is unavailable")
    try:
        return msvcrt.open_osfhandle(handle,os.O_RDONLY | os.O_BINARY)
    except Exception:
        close = kernel.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        close.restype = wintypes.BOOL
        close(handle)
        raise


def is_safe_document_name(value: object) -> bool:
    """A bounded display basename; stored names still use the sanitizer."""
    return (isinstance(value,str) and 0 < len(value) <= 256 and value not in {".",".."}
            and not _UNSAFE_FILENAME.search(value)
            and not any(0xD800 <= ord(character) <= 0xDFFF for character in value))


def collision_safe_stored_name(original_name: str, job_id: str) -> str:
    safe = pathlib.Path(sanitize_original_name(original_name))
    suffix = safe.suffix.lower()
    stem = safe.stem[:96] or "document"
    return f"{stem}-{job_id[:10]}{suffix}"


def _row_job(row: sqlite3.Row) -> DocumentJob:
    values = dict(row)
    values["cancel_requested"] = bool(values["cancel_requested"])
    return DocumentJob(**values)


def _row_batch(row: sqlite3.Row) -> DocumentBatch:
    values = dict(row)
    values["pause_requested"] = bool(values["pause_requested"])
    values["cancel_requested"] = bool(values["cancel_requested"])
    return DocumentBatch(**values)


def document_control_snapshot(conn: sqlite3.Connection, batch_ids: list[str]) -> dict:
    """Bounded private review over one existing SQLite snapshot; no initialization."""
    previous = conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2 * 1024 * 1024)
    try:
        return _document_control_snapshot(conn, batch_ids)
    finally:
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, previous)


def _document_control_snapshot(conn: sqlite3.Connection, batch_ids: list[str]) -> dict:
    if (not isinstance(batch_ids, list) or not 1 <= len(batch_ids) <= 50
            or len(set(batch_ids)) != len(batch_ids)
            or any(not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value) for value in batch_ids)):
        raise DocumentJobError("Invalid document control scope")
    placeholders = ",".join("?" for _ in batch_ids)
    statements = {
        "batches": f"SELECT * FROM document_batches WHERE id IN ({placeholders}) ORDER BY id",
        "jobs": f"SELECT * FROM document_jobs WHERE batch_id IN ({placeholders}) ORDER BY id",
        "records": f"SELECT * FROM document_records WHERE document_id IN (SELECT id FROM document_jobs WHERE batch_id IN ({placeholders})) ORDER BY document_id",
        "removals": f"SELECT id,target FROM document_removals WHERE target IN (SELECT id FROM document_jobs WHERE batch_id IN ({placeholders})) ORDER BY id",
    }
    result, used, count = {}, 0, 0
    for kind, sql in statements.items():
        result[kind] = []
        for row in conn.execute(sql, batch_ids):
            item = dict(row)
            count += 1
            used += len(json.dumps(item, ensure_ascii=True))
            if used > 2 * 1024 * 1024 or count > 4000:
                raise DocumentJobError("Document control review exceeds its work budget")
            result[kind].append(item)
    if len(result["batches"]) != len(batch_ids):
        raise DocumentJobError("Document batch is unavailable")
    return result


_COMPACTED = 2  # jobs.db's user_version once it was compacted. In the file, so a restored older copy is too.


def _delete_notes(conn: sqlite3.Connection, document_id: str) -> int:
    return sum(conn.execute(f"DELETE FROM {table} WHERE {column}=?", (document_id,)).rowcount
               for table, column in (("document_map_summaries", "job_id"), ("document_reduce_summaries", "job_id"),
                                     ("document_sections", "document_id")))


def _memories_deleted(result: Any) -> bool:
    if not isinstance(result, dict):
        return False
    stages = result.get("stages")
    return result.get("status") == "complete" or (
        isinstance(stages, dict) and stages.get("derived_knowledge") == "complete")


def _without_words(snapshot: Any) -> Any:
    """A removal's snapshot with which memories it deleted, never what they said."""
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("entities"), list):
        return snapshot
    return {**snapshot, "entities": [{"id": entity["id"]} for entity in snapshot["entities"]
                                     if isinstance(entity, dict) and "id" in entity]}


def unagreed_documents(conn: sqlite3.Connection, batch_id: str, sent_to: dict[str, str]) -> int:
    """How many unfinished documents of a batch the person hasn't said yes to sending to these models. The yes was
    for the document, so it holds for the same file added again; not once the document was removed."""
    return sum(conn.execute(
        """SELECT COUNT(*) FROM document_jobs j WHERE j.batch_id=?
           AND j.status NOT IN ('completed','failed','cancelled','skipped_duplicate') AND NOT EXISTS (
               SELECT 1 FROM document_reading_agreements a JOIN document_jobs k ON k.id=a.document_id
               WHERE a.kind=? AND a.reader=? AND k.content_sha256=j.content_sha256
               AND NOT EXISTS (SELECT 1 FROM document_removals r WHERE r.target=k.id))""",
        (batch_id, kind, reader)).fetchone()[0] for kind, reader in sent_to.items())


def _keep_sections(conn: sqlite3.Connection, batch_id: str) -> None:
    """Clearing a finished upload deletes its jobs: a document still in the library keeps its section summaries."""
    conn.execute(
        """INSERT OR REPLACE INTO document_sections(document_id, window_index, summary)
           SELECT s.job_id, s.window_index, s.summary FROM document_map_summaries s
           JOIN document_jobs j ON j.id=s.job_id JOIN document_records r ON r.document_id=j.id
           WHERE j.batch_id=?""", (batch_id,))


# Documents kept from a chat are processed by that chat, or from Knowledge, which shows them all.
_ANY_CHAT_SCOPE = "settings_documents"


def may_process_batch(source_conversation_id: str, conversation_id: object) -> bool:
    """Whether this scope may process a batch: one kept from a chat never belongs to another chat (H2)."""
    return not source_conversation_id or conversation_id in {source_conversation_id, _ANY_CHAT_SCOPE}


class DocumentJobService:
    """Own queue persistence, validated transitions, recovery, and controls."""

    def __init__(
        self,
        data_dir: str | pathlib.Path | None = None,
        *,
        now: Callable[[], str] = utc_now,
        monotonic: Callable[[], float] = time.time,
        read_only: bool | None = None,
    ) -> None:
        if read_only is None:
            from row_bot.docs_capture import is_docs_real_data_capture

            read_only = is_docs_real_data_capture()
        self.read_only = bool(read_only)
        self.data_dir = pathlib.Path(data_dir or get_row_bot_data_dir())
        self.root = self.data_dir / "document_ingestion"
        self.staging_root = self.root / "staging"
        self.work_root = self.root / "work"
        self.completed_root = self.root / "completed"
        self.db_path = self.root / "jobs.db"
        self._now = now
        self._monotonic = monotonic
        self._write_lock = _database_write_lock(self.db_path)
        self.processing_policy_resolver: Callable[[dict], Any] | None = None
        if not self.read_only:
            self.root.mkdir(parents=True, exist_ok=True)
            self.staging_root.mkdir(parents=True, exist_ok=True)
            self.work_root.mkdir(parents=True, exist_ok=True)
            self.completed_root.mkdir(parents=True, exist_ok=True)
            self._initialize_or_recover_schema()

    def _connect(self) -> sqlite3.Connection:
        target = (
            f"{self.db_path.resolve().as_uri()}?mode=ro"
            if self.read_only
            else str(self.db_path)
        )
        conn = sqlite3.connect(target, timeout=10, uri=self.read_only)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON" if self.read_only else "PRAGMA foreign_keys=ON")
        if not self.read_only:
            # What was read of a removed document is overwritten, not left in the file's free space.
            conn.execute("PRAGMA secure_delete=ON")
        # Compacting a large store (``compact_once``) can hold up a write for longer than usual: it waits, and never
        # stops an upload or a document being read.
        conn.execute("PRAGMA busy_timeout=60000")
        return conn

    @contextlib.contextmanager
    def source_snapshot(self, job: DocumentJob, *, validate: Callable[[], None]):
        """Bounded reviewed bytes in existing work storage, pinned through parsing.

        No candidate is replaced or deleted. Windows denies leaf write/delete;
        POSIX parsing uses the held descriptor, never a subsequently swapped name.
        """
        from row_bot.file_ownership import guard_directory, directory_identity
        self._owned_source_locations(job)
        if (not re.fullmatch(r"[a-f0-9]{64}",job.content_sha256) or job.extension not in {".pdf",".doc",".docx",".txt",".md",".html",".htm",".epub"}
                or type(job.size_bytes) is not int or not 0 < job.size_bytes <= MAX_UPLOAD_BYTES):
            raise DocumentJobError("Invalid document parser snapshot identity")
        source = self._saved_source(job.staged_path)
        root = self.work_root.absolute()
        def leaf(directory, name, descriptor):
            return name if descriptor is not None else directory / name
        validate()
        with guard_directory(root,directory_identity(root,parent=True)) as root_fd:
            validate()
            try:
                os.mkdir(leaf(root,job.id,root_fd),dir_fd=root_fd)
            except FileExistsError:
                pass
            work = root / job.id
            with guard_directory(work,directory_identity(work,parent=True)) as work_fd:
                name = f"source-{job.content_sha256}{job.extension}"
                candidate = leaf(work,name,work_fd)
                try:
                    os.stat(candidate,dir_fd=work_fd,follow_symlinks=False)
                except FileNotFoundError:
                    with guard_directory(source.parent,directory_identity(source.parent,parent=True)) as source_parent:
                        source_leaf = leaf(source.parent,source.name,source_parent)
                        source_fd = os.open(source_leaf,os.O_RDONLY | getattr(os,"O_BINARY",0) | getattr(os,"O_NOFOLLOW",0) | getattr(os,"O_NONBLOCK",0),dir_fd=source_parent)
                        try:
                            before = os.fstat(source_fd)
                            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size != job.size_bytes or not 0 < before.st_size <= MAX_UPLOAD_BYTES:
                                raise DocumentJobError("Document source changed before parsing")
                            validate()
                            fd = os.open(candidate,os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os,"O_BINARY",0),0o600,dir_fd=work_fd)
                            try:
                                digest,total = hashlib.sha256(),0
                                while chunk := os.read(source_fd,UPLOAD_CHUNK_BYTES):
                                    validate()
                                    total += len(chunk)
                                    if total > job.size_bytes or shutil.disk_usage(work).free - len(chunk) < MIN_STAGING_FREE_BYTES:
                                        raise DocumentJobError("Document snapshot exceeds staging budget")
                                    offset = 0
                                    while offset < len(chunk):
                                        validate()
                                        written = os.write(fd,chunk[offset:])
                                        if written <= 0:
                                            raise OSError("Document snapshot made no progress")
                                        offset += written
                                    digest.update(chunk)
                                os.fsync(fd)
                            finally:
                                os.close(fd)
                            after = os.fstat(source_fd)
                            named = os.stat(source_leaf,dir_fd=source_parent,follow_symlinks=False)
                            if (total != job.size_bytes or digest.hexdigest() != job.content_sha256 or after.st_nlink != 1
                                    or (before.st_dev,before.st_ino,before.st_mtime_ns) != (after.st_dev,after.st_ino,after.st_mtime_ns)
                                    or (after.st_dev,after.st_ino) != (named.st_dev,named.st_ino)):
                                raise DocumentJobError("Document source changed while capturing parser bytes")
                        finally:
                            os.close(source_fd)
                validate()
                fd = _open_protected_source(candidate,dir_fd=work_fd)
                try:
                    initial = os.fstat(fd)
                    if not stat.S_ISREG(initial.st_mode) or initial.st_nlink != 1 or initial.st_size != job.size_bytes:
                        raise DocumentJobError("Document snapshot changed")
                    digest,total = hashlib.sha256(),0
                    while chunk := os.read(fd,UPLOAD_CHUNK_BYTES):
                        validate()
                        total += len(chunk)
                        if total > job.size_bytes:
                            raise DocumentJobError("Document snapshot exceeds reviewed size")
                        digest.update(chunk)
                    if total != job.size_bytes or digest.hexdigest() != job.content_sha256:
                        raise DocumentJobError("Document snapshot differs from reviewed bytes")
                    os.lseek(fd,0,os.SEEK_SET)
                    # macOS's /dev/fd/N shares this descriptor's read offset, so a second reader would
                    # start at the end: there, as on Windows, readers open the private snapshot by name.
                    named_copy = os.name == "nt" or sys.platform == "darwin"
                    def check():
                        current = os.fstat(fd)
                        if (initial.st_dev,initial.st_ino,initial.st_size,initial.st_mtime_ns,1) != (
                                current.st_dev,current.st_ino,current.st_size,current.st_mtime_ns,current.st_nlink):
                            raise DocumentJobError("Document snapshot changed during processing")
                        if sys.platform == "darwin":
                            named = os.stat(name,dir_fd=work_fd,follow_symlinks=False)
                            if (named.st_dev,named.st_ino) != (initial.st_dev,initial.st_ino):
                                raise DocumentJobError("Document snapshot changed during processing")
                    check()
                    validate()
                    path = str(work / name) if named_copy else (
                        f"/proc/self/fd/{fd}" if pathlib.Path("/proc/self/fd").is_dir() else f"/dev/fd/{fd}")
                    yield path, job.extension, check
                    validate()
                    check()
                finally:
                    os.close(fd)

    def _initialize_or_recover_schema(self) -> None:
        try:
            self._initialize_schema()
        except sqlite3.DatabaseError as exc:
            # A store that is busy, or a disk that is full or unreadable for a moment, is not a damaged one:
            # moving it aside would lose the person's queue.
            if (getattr(exc, "sqlite_errorcode", 0) & 0xFF) in _PASSING_ERRORS:
                raise
            corrupt = self.db_path.with_name(
                f"jobs.corrupt-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}.db"
            )
            logger.error("Recovering corrupt document-ingestion DB to %s: %s", corrupt, exc)
            # First what SQLite keeps beside it: a stop after the move would leave its last writes for the new one.
            for suffix in ("-wal", "-shm"):
                sidecar = pathlib.Path(f"{self.db_path}{suffix}")
                with contextlib.suppress(FileNotFoundError):
                    sidecar.unlink()
            if self.db_path.exists():
                os.replace(self.db_path, corrupt)
            self._initialize_schema()

    def _initialize_schema(self) -> None:
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS document_batches (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    pause_requested INTEGER NOT NULL DEFAULT 0,
                    cancel_requested INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS document_jobs (
                    id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    original_name TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    staged_path TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    extension TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    index_progress_current INTEGER NOT NULL DEFAULT 0,
                    index_progress_total INTEGER NOT NULL DEFAULT 0,
                    extraction_progress_current INTEGER NOT NULL DEFAULT 0,
                    extraction_progress_total INTEGER NOT NULL DEFAULT 0,
                    attempt INTEGER NOT NULL DEFAULT 0,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    error_code TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    started_at TEXT NOT NULL DEFAULT '',
                    searchable_at TEXT NOT NULL DEFAULT '',
                    completed_at TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY(batch_id) REFERENCES document_batches(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS document_batch_admissions (
                    batch_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    command_id TEXT NOT NULL,
                    policy_digest TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT 'staged',
                    FOREIGN KEY(batch_id) REFERENCES document_batches(id) ON DELETE CASCADE
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_document_jobs_batch_sequence
                    ON document_jobs(batch_id, sequence);
                CREATE INDEX IF NOT EXISTS idx_document_jobs_status_fifo
                    ON document_jobs(status, sequence, created_at);

                CREATE TABLE IF NOT EXISTS document_records (
                    document_id TEXT PRIMARY KEY,
                    original_name TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    staged_path TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    searchable_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_document_records_hash
                    ON document_records(content_sha256);

                CREATE TABLE IF NOT EXISTS document_worker_leases (
                    name TEXT PRIMARY KEY,
                    owner TEXT NOT NULL,
                    heartbeat_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS document_removals (
                    id TEXT PRIMARY KEY,
                    target TEXT NOT NULL,
                    snapshot TEXT NOT NULL,
                    result TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_document_removals_target
                    ON document_removals(target, created_at);

                CREATE TABLE IF NOT EXISTS document_map_summaries (
                    job_id TEXT NOT NULL,
                    window_index INTEGER NOT NULL,
                    summary TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(job_id, window_index),
                    FOREIGN KEY(job_id) REFERENCES document_jobs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS document_reduce_summaries (
                    job_id TEXT NOT NULL,
                    level INTEGER NOT NULL,
                    group_index INTEGER NOT NULL,
                    summary TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(job_id, level, group_index),
                    FOREIGN KEY(job_id) REFERENCES document_jobs(id) ON DELETE CASCADE
                );

                -- The person's yes to sending a document to a model that isn't on this computer: "read" by it or
                -- made searchable ("search") with it. ``reader`` is a digest of the model and its address.
                CREATE TABLE IF NOT EXISTS document_reading_agreements (
                    document_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    reader TEXT NOT NULL,
                    agreed_at TEXT NOT NULL,
                    PRIMARY KEY(document_id, kind, reader),
                    FOREIGN KEY(document_id) REFERENCES document_jobs(id) ON DELETE CASCADE
                );

                -- The map windows a job started with (WP C3): its map summaries
                -- are numbered by them, so every resume reuses them.
                CREATE TABLE IF NOT EXISTS document_map_plans (
                    job_id TEXT PRIMARY KEY,
                    window_size INTEGER NOT NULL,
                    overlap INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(job_id) REFERENCES document_jobs(id) ON DELETE CASCADE
                );

                -- What Row-Bot wrote of each section, for a document in the library whose finished
                -- upload was cleared: the job, and its map summaries, went with the upload.
                CREATE TABLE IF NOT EXISTS document_sections (
                    document_id TEXT NOT NULL,
                    window_index INTEGER NOT NULL,
                    summary TEXT NOT NULL,
                    PRIMARY KEY(document_id, window_index),
                    FOREIGN KEY(document_id) REFERENCES document_records(document_id) ON DELETE CASCADE
                );
                """
            )
            # 2 once its free space was compacted (compact_once): never lowered.
            if conn.execute("PRAGMA user_version").fetchone()[0] < 1:
                conn.execute("PRAGMA user_version=1")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(document_batch_admissions)")}
            for column in ("processing_command_id", "processing_owner_id", "conversation_id", "source_digest", "authority_digest", "processing_lock_identity"):
                if column not in columns:
                    conn.execute(f"ALTER TABLE document_batch_admissions ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            # Keep in Knowledge (H2): the chat a batch was kept from, and "search" when its documents are only
            # made searchable. '' is any batch from before, or read in full.
            for table, column in (("document_batch_admissions", "source_conversation_id"),
                                  ("document_batch_admissions", "read_depth"), ("document_records", "read_depth"),
                                  ("document_batch_admissions", "stop_reason")):  # Why Row-Bot paused the batch.
                if column not in {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
            if integrity != "ok":
                raise sqlite3.DatabaseError(f"document ingestion integrity check failed: {integrity}")

    def create_batch(self, *, batch_id: str | None = None, client_admission: dict | None = None,
                     validate: Callable[[], None] | None = None) -> str:
        batch_id = batch_id or uuid.uuid4().hex
        strict = client_admission is not None
        if strict:
            source = client_admission.get("source_conversation_id", "")
            if (not re.fullmatch(r"client_[a-f0-9]{32}",batch_id)
                    or client_admission.keys() - {"source_conversation_id"} != {"owner_id","command_id"}
                    or not isinstance(source, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{0,128}", source)
                    or not isinstance(client_admission["owner_id"],str) or not 1 <= len(client_admission["owner_id"]) <= 256
                    or str(uuid.UUID(client_admission["command_id"])) != client_admission["command_id"] or validate is None):
                raise DocumentJobError("Invalid client batch admission")
        elif not re.fullmatch(r"[a-f0-9]{32}",batch_id):
            raise DocumentJobError("Invalid document batch identity")
        now = self._now()
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if validate is not None:
                validate()
            conn.execute(
                """
                INSERT INTO document_batches
                    (id, created_at, updated_at, status, pause_requested, cancel_requested)
                VALUES (?, ?, ?, 'staging', ?, 0)
                """,
                (batch_id, now, now, int(strict)),
            )
            if strict:
                conn.execute("INSERT INTO document_batch_admissions(batch_id,owner_id,command_id,source_conversation_id) VALUES (?,?,?,?)",
                    (batch_id,client_admission["owner_id"],client_admission["command_id"],source))
            if validate is not None:
                validate()
        return batch_id

    def _processing_sources(self, conn, batch_id):
        rows = conn.execute("SELECT id,sequence,original_name,stored_name,content_sha256,size_bytes,extension FROM document_jobs WHERE batch_id=? ORDER BY sequence,id",(batch_id,)).fetchmany(51)
        if not 1 <= len(rows) <= 50:
            raise DocumentJobError("Document processing source scope unavailable")
        return hashlib.sha256(json.dumps([dict(row) for row in rows],sort_keys=True,separators=(",",":")).encode()).hexdigest()

    def processing_admission(self, batch_id: str) -> dict:
        with contextlib.closing(self._connect()) as conn:
            return self._processing_admission_in_connection(conn,batch_id)

    @contextlib.contextmanager
    def _processing_scope_lock(self, batch_id: str):
        if not re.fullmatch(r"client_[a-f0-9]{32}", batch_id):
            raise DocumentJobError("Invalid document processing batch identity")
        from row_bot.file_ownership import DirectoryOwnershipError, directory_identity, guard_directory
        parent = self.root.absolute()
        name = f"processing-{batch_id}.lock"
        descriptor = None
        admitted = False
        try:
            with guard_directory(parent, directory_identity(parent, parent=True)) as directory:
                if os.name == "nt":
                    import ctypes
                    from ctypes import wintypes
                    import msvcrt
                    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
                    create = kernel.CreateFileW
                    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
                    create.restype = wintypes.HANDLE
                    # OPEN_REPARSE_POINT, no sharing: neither leaf replacement
                    # nor an overlapping opener can change our lock object.
                    handle = create(str(parent / name), 0xC0000000, 0, None, 4, 0x00200080, None)
                    if handle == wintypes.HANDLE(-1).value:
                        raise OSError("processing lock unavailable")
                    try:
                        descriptor = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
                    except BaseException:
                        close = kernel.CloseHandle
                        close.argtypes = [wintypes.HANDLE]
                        close.restype = wintypes.BOOL
                        close(handle)
                        raise
                else:
                    descriptor = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                        0o600, dir_fd=directory)
                leaf = name if directory is not None else parent / name
                opened = os.fstat(descriptor)
                named = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
                def identity(info) -> tuple:
                    return (info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", info.st_ctime_ns))
                if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                        or getattr(named, "st_file_attributes", 0) & 0x400
                        or not stat.S_ISREG(named.st_mode) or identity(opened) != identity(named)):
                    raise OSError("processing lock ownership unavailable")
                # Byte-range locks may extend beyond EOF. Never write a
                # sentinel through an existing file merely to lock its region.
                if os.name == "nt":
                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                current = os.fstat(descriptor)
                named = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
                if current.st_nlink != 1 or identity(current) != identity(opened) or identity(named) != identity(opened):
                    raise OSError("processing lock identity changed")
                # A POSIX name can be unlinked while its old inode is locked.
                # Pin the object in the existing admission, so reopening a new
                # inode never becomes false evidence that the old scope ended.
                parent_info = os.fstat(directory) if directory is not None else parent.stat()
                token = f"{parent_info.st_dev}:{parent_info.st_ino}:0:" + ":".join(map(str, identity(opened)))
                if directory is None:
                    connection = self._connect()
                else:
                    # Keep the identity transaction under the same held data
                    # directory, including SQLite's ordinary WAL/SHM sidecars.
                    # Never fall back to the mutable configured pathname.
                    bridge = None
                    candidates = [pathlib.Path(f"/proc/self/fd/{directory}"), pathlib.Path(f"/dev/fd/{directory}")]
                    if sys.platform == "darwin":
                        # macOS can't open a path through /dev/fd/N: F_GETPATH names the held
                        # directory instead, and the identity checks refuse it if it moved.
                        import fcntl
                        try:
                            held = fcntl.fcntl(directory, fcntl.F_GETPATH, bytes(1024))
                            candidates.append(pathlib.Path(os.fsdecode(held.split(b"\0", 1)[0])))
                        except OSError:
                            pass
                    for candidate in candidates:
                        try:
                            info = candidate.stat()
                            if stat.S_ISDIR(info.st_mode) and (info.st_dev, info.st_ino) == (parent_info.st_dev, parent_info.st_ino):
                                bridge = candidate
                                break
                        except OSError:
                            continue
                    if bridge is None:
                        raise DocumentJobError("Document processing descriptor SQLite path unavailable")
                    for suffix in ("", "-wal", "-shm"):
                        try:
                            info = os.stat("jobs.db" + suffix, dir_fd=directory, follow_symlinks=False)
                        except FileNotFoundError:
                            if suffix:
                                continue
                            raise
                        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                            raise DocumentJobError("Document processing database ownership unavailable")
                    database_info = os.stat("jobs.db", dir_fd=directory, follow_symlinks=False)
                    try:
                        connection = sqlite3.connect((bridge / "jobs.db").as_uri() + "?mode=rw", uri=True, timeout=10)
                    except sqlite3.Error as error:
                        raise DocumentJobError("Document processing descriptor SQLite path unavailable") from error
                    try:
                        opened_dir, opened_db = bridge.stat(), (bridge / "jobs.db").stat()
                    except OSError:
                        opened_dir = opened_db = None
                    if (opened_dir is None or (opened_dir.st_dev, opened_dir.st_ino) != (parent_info.st_dev, parent_info.st_ino)
                            or (opened_db.st_dev, opened_db.st_ino) != (database_info.st_dev, database_info.st_ino)):
                        connection.close()
                        raise DocumentJobError("Document processing database ownership changed")
                with contextlib.closing(connection) as conn, conn:
                    if directory is not None:
                        current_database = os.stat("jobs.db", dir_fd=directory, follow_symlinks=False)
                        if (current_database.st_dev, current_database.st_ino) != (database_info.st_dev, database_info.st_ino):
                            raise DocumentJobError("Document processing database ownership changed")
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute("SELECT processing_lock_identity FROM document_batch_admissions WHERE batch_id=?", (batch_id,)).fetchone()
                    if row is None or row[0] not in ("", token):
                        raise DocumentJobError("Document processing work lock identity changed")
                    if not row[0]:
                        conn.execute("UPDATE document_batch_admissions SET processing_lock_identity=? WHERE batch_id=?", (token, batch_id))
                admitted = True
                yield
        except (OSError, DirectoryOwnershipError) as error:
            if admitted:
                raise  # Preserve provider/body failures after lock admission.
            raise DocumentJobError("Document processing is active or its work lock is unavailable") from error
        finally:
            if descriptor is not None:
                os.close(descriptor)  # Releases only this acquired OS lock.

    @contextlib.contextmanager
    def processing_scope(self, batch_id: str):
        if not batch_id.startswith("client_"):
            yield None
            return
        with self._processing_scope_lock(batch_id):
            proof = self.processing_admission(batch_id)
            def validate_work():
                current = self.processing_admission(batch_id)
                if "earlier" not in proof and "finishing" not in current and current != proof:
                    raise DocumentJobError("Document processing admission changed")
                batch = self.get_batch(batch_id)
                # Pause prevents the next claim; an already admitted stage finishes
                # its durable checkpoint. Only Cancel interrupts that stage.
                if batch.cancel_requested:
                    raise DocumentCancelled("Document batch stopped")
            if "finishing" in proof:
                from row_bot.application.document_processing import finishing_scope
                with finishing_scope(validate_work) as finishing:
                    yield finishing
                return
            if "earlier" in proof:
                from row_bot.application.document_processing import EarlierDocumentsPolicy
                policy = EarlierDocumentsPolicy()
                proof["policy_digest"] = policy.capture().digest
            else:
                policy = self.processing_policy_resolver(proof)
            depth = {"depth": proof["depth"]} if "depth" in proof else {}
            with policy.worker_scope(proof["policy_digest"],validate_work=validate_work,**depth) as captured:
                yield captured

    def _finishes_here(self, conn, batch_id) -> bool:
        """Whether a started batch was read in full and its last step, search over what it learned, stays on this
        computer: nothing is left to ask, whatever happened to the go-ahead it was read with."""
        from row_bot.embedding_config import get_embedding_config
        return conn.execute(
            f"""SELECT 1 FROM document_batch_admissions a WHERE a.batch_id=? AND a.state IN ('authorized','earlier')
                AND NOT EXISTS (SELECT 1 FROM document_jobs j WHERE j.batch_id=a.batch_id
                                AND j.status NOT IN ({_TERMINAL}))""", (batch_id,)).fetchone() is not None and (
            get_embedding_config()["provider"] == "local")

    def _processing_admission_in_connection(self, conn, batch_id):
        if self._finishes_here(conn, batch_id):
            return {"batch_id": batch_id, "finishing": True}
        row = conn.execute("SELECT * FROM document_batch_admissions WHERE batch_id=?",(batch_id,)).fetchone()
        if row is not None and row["state"] == "earlier":
            from row_bot.application.document_processing import EarlierDocumentsPolicy
            EarlierDocumentsPolicy().capture()
            return {"batch_id": batch_id, "earlier": "here"}
        if row is None or row["state"] != "authorized" or self.processing_policy_resolver is None:
            raise DocumentJobError("Document processing requires current reviewed policy")
        proof = {key: row[key] for key in ("batch_id", "owner_id", "processing_owner_id",
            "conversation_id", "processing_command_id", "source_digest", "policy_digest", "authority_digest")}
        if row["read_depth"]:
            proof["depth"] = row["read_depth"]
        if (not re.fullmatch(r"[a-f0-9]{64}",proof["policy_digest"])
                or not proof["processing_owner_id"] or not proof["conversation_id"]
                or self._processing_sources(conn,batch_id) != proof["source_digest"]):
            raise DocumentJobError("Document processing source scope changed")
        policy = self.processing_policy_resolver(proof)
        policy.validate_admission(proof)
        return proof

    def authorize_processing(self, batch_id: str, *, expected_snapshot: dict, proof: dict,
                             validate: Callable[[], None],
                             agreed: Callable[[], dict[str, str]] = dict) -> None:
        with self._processing_scope_lock(batch_id), self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            validate()
            if document_control_snapshot(conn,[batch_id]) != expected_snapshot:
                raise DocumentJobError("Document queue changed before processing admission")
            batch = conn.execute("SELECT * FROM document_batches WHERE id=?",(batch_id,)).fetchone()
            row = conn.execute("SELECT * FROM document_batch_admissions WHERE batch_id=?",(batch_id,)).fetchone()
            if (not batch_id.startswith("client_") or not row or row["owner_id"] != proof.get("owner_id")
                    or not batch or batch["status"] not in {"paused","queued"} or batch["cancel_requested"]
                    or expected_snapshot["removals"] or any(job["status"] in {"staging","indexing","extracting"} for job in expected_snapshot["jobs"])):
                raise DocumentJobError("Document processing admission unavailable")
            if not may_process_batch(row["source_conversation_id"], proof.get("conversation_id")):
                raise DocumentJobError("Document processing belongs to another conversation")
            if proof.get("source_digest") != self._processing_sources(conn,batch_id):
                raise DocumentJobError("Document processing source scope changed")
            if any(not re.fullmatch(r"[a-f0-9]{64}",str(proof.get(key,""))) for key in ("policy_digest","source_digest","authority_digest")):
                raise DocumentJobError("Document processing proof unavailable")
            if (proof.get("depth", "search") != "search"
                    or proof.keys() - {"depth"} != {"batch_id", "owner_id", "processing_owner_id", "conversation_id",
                    "processing_command_id", "source_digest", "policy_digest", "authority_digest"}
                    or proof["batch_id"] != batch_id
                    or not isinstance(proof["processing_owner_id"], str) or not 1 <= len(proof["processing_owner_id"]) <= 256
                    or not isinstance(proof["conversation_id"], str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", proof["conversation_id"])):
                raise DocumentJobError("Document processing proof unavailable")
            uuid.UUID(proof["processing_command_id"])
            validate()
            conn.execute("UPDATE document_batch_admissions SET state='authorized',processing_command_id=?,processing_owner_id=?,conversation_id=?,policy_digest=?,source_digest=?,authority_digest=?,read_depth=?,stop_reason='' WHERE batch_id=?",
                (proof["processing_command_id"],proof["processing_owner_id"],proof["conversation_id"],proof["policy_digest"],proof["source_digest"],proof["authority_digest"],proof.get("depth",""),batch_id))
            conn.executemany(
                "INSERT OR IGNORE INTO document_reading_agreements(document_id,kind,reader,agreed_at) "
                "SELECT id,?,?,? FROM document_jobs WHERE batch_id=?",
                [(kind,reader,self._now(),batch_id) for kind,reader in agreed().items()])
            conn.execute("UPDATE document_batches SET status='queued',pause_requested=0,updated_at=? WHERE id=?",(self._now(),batch_id))
            validate()
            conn.commit()
        _wake_supervisor()

    def create_staging_job(
        self,
        batch_id: str,
        sequence: int,
        original_name: str,
        *, job_id: str | None = None, validate: Callable[[], None] | None = None,
    ) -> DocumentJob:
        strict = job_id is not None
        job_id = job_id or uuid.uuid4().hex
        if strict and (not re.fullmatch(r"upload_[a-f0-9]{32}",job_id) or not batch_id.startswith("client_") or validate is None):
            raise DocumentJobError("Invalid reviewed upload identity")
        safe_name = sanitize_original_name(original_name)
        stored_name = collision_safe_stored_name(safe_name, job_id)
        staged_path = self.staging_root / job_id / stored_name
        now = self._now()
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if validate is not None:
                validate()
            batch = conn.execute(
                "SELECT status FROM document_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if batch is None or batch["status"] != "staging":
                raise DocumentJobError("Uploads can only be added while a batch is staging")
            if batch_id.startswith("client_") and (not strict or not conn.execute(
                    "SELECT 1 FROM document_batch_admissions WHERE batch_id=? AND state='staged'",(batch_id,)).fetchone()):
                raise DocumentJobError("Reviewed batch admission is unavailable")
            conn.execute(
                """
                INSERT INTO document_jobs (
                    id, batch_id, sequence, original_name, stored_name, staged_path,
                    content_sha256, size_bytes, extension, status, stage,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, '', 0, ?, 'staging', 'upload', ?, ?)
                """,
                (
                    job_id,
                    batch_id,
                    int(sequence),
                    str(original_name or safe_name),
                    stored_name,
                    str(staged_path),
                    pathlib.Path(safe_name).suffix.lower(),
                    now,
                    now,
                ),
            )
            if validate is not None:
                validate()
        return self.get_job(job_id)

    def complete_staging(
        self,
        job_id: str,
        content_sha256: str,
        size_bytes: int,
        staged_path: str | pathlib.Path,
        *, validate: Callable[[], None] | None = None, retain_duplicate: bool = False,
        expected_identity: tuple[int,int] | None = None,
    ) -> DocumentJob:
        now = self._now()
        duplicate = False
        with self._write_lock, contextlib.ExitStack() as held, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if validate is not None:
                validate()
            row = conn.execute(
                "SELECT * FROM document_jobs WHERE id=?", (job_id,)
            ).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["status"] != "staging":
                raise InvalidJobTransition(f"{row['status']} -> queued")
            if str(row["batch_id"]).startswith("client_"):
                if expected_identity is None or validate is None or not retain_duplicate:
                    raise DocumentJobError("Reviewed upload proof is required")
                if row["cancel_requested"] or conn.execute("SELECT cancel_requested FROM document_batches WHERE id=?",
                        (row["batch_id"],)).fetchone()[0]:
                    raise DocumentCancelled("Document upload was cancelled")
                self._hold_reviewed_upload(held,row,pathlib.Path(staged_path),size_bytes,content_sha256,expected_identity,validate)
            duplicate = conn.execute(
                "SELECT 1 FROM document_records WHERE content_sha256=? LIMIT 1",
                (content_sha256,),
            ).fetchone() is not None
            status = "skipped_duplicate" if duplicate else "queued"
            completed_at = now if duplicate else ""
            conn.execute(
                """
                UPDATE document_jobs
                SET content_sha256=?, size_bytes=?, staged_path=?, status=?,
                    updated_at=?, completed_at=?, error_code='', error_message=''
                WHERE id=?
                """,
                (
                    content_sha256,
                    int(size_bytes),
                    str(staged_path),
                    status,
                    now,
                    completed_at,
                    job_id,
                ),
            )
            if validate is not None:
                validate()
            conn.commit()
        if duplicate and not retain_duplicate:
            with contextlib.suppress(FileNotFoundError):
                pathlib.Path(staged_path).unlink()
        return self.get_job(job_id)

    def _hold_reviewed_upload(self, held, row, source, size, expected_hash, expected_identity, validate):
        from row_bot.file_ownership import directory_identity, guard_directory
        import stat
        source = source.absolute()
        if source != (self.staging_root / row["id"] / row["stored_name"]).absolute() or not 0 < size <= MAX_UPLOAD_BYTES:
            raise DocumentJobError("Upload source is outside its owner or budget")
        self._validate_source_path(source)
        descriptor = held.enter_context(guard_directory(source.parent,directory_identity(source.parent,parent=True)))
        leaf = source.name if descriptor is not None else source
        fd = _open_protected_source(leaf,dir_fd=descriptor)
        held.callback(os.close,fd)
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size != size
                or (before.st_dev,before.st_ino) != tuple(expected_identity)):
            raise DocumentJobError("Upload source identity changed")
        digest,remaining = hashlib.sha256(),size
        while remaining:
            validate()
            part = os.read(fd,min(UPLOAD_CHUNK_BYTES,remaining))
            if not part:
                raise DocumentJobError("Upload source ended early")
            digest.update(part)
            remaining -= len(part)
        after = os.fstat(fd)
        named = os.stat(leaf,dir_fd=descriptor,follow_symlinks=False)
        if (digest.hexdigest() != expected_hash or after.st_size != size or after.st_mtime_ns != before.st_mtime_ns
                or after.st_nlink != 1 or (named.st_dev,named.st_ino) != tuple(expected_identity)):
            raise DocumentJobError("Upload source bytes changed")

    def fail_staging(self, job_id: str, code: str, message: str) -> DocumentJob:
        return self.transition_job(
            job_id,
            "failed",
            stage="upload",
            error_code=code,
            error_message=message,
        )

    def finish_batch_staging(self, batch_id: str, *, paused: bool = False,
                             validate: Callable[[], None] | None = None) -> DocumentBatch:
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if validate is not None:
                validate()
            batch = conn.execute(
                "SELECT * FROM document_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if batch is None:
                raise KeyError(batch_id)
            if batch["status"] != "staging":
                conn.commit()
                return _row_batch(batch)
            rows = conn.execute(
                "SELECT status FROM document_jobs WHERE batch_id=?", (batch_id,)
            ).fetchall()
            statuses = {row["status"] for row in rows}
            if "staging" in statuses:
                raise DocumentJobError("Cannot queue a batch with unfinished uploads")
            status = self._terminal_batch_status(statuses) if not (statuses - TERMINAL_JOB_STATUSES) else "queued"
            if batch_id.startswith("client_"):
                if not paused or validate is None:
                    raise DocumentJobError("Reviewed uploads must remain paused until processing approval")
                status = "paused"
            now = self._now()
            conn.execute(
                "UPDATE document_batches SET status=?, pause_requested=?, updated_at=? WHERE id=?",
                (status, int(paused or batch["pause_requested"]), now, batch_id),
            )
            if validate is not None:
                validate()
            conn.commit()
        _wake_supervisor()
        return self.get_batch(batch_id)

    def get_job(self, job_id: str) -> DocumentJob:
        with contextlib.closing(self._connect()) as conn, conn:
            row = conn.execute("SELECT * FROM document_jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise KeyError(job_id)
        return _row_job(row)

    def get_batch(self, batch_id: str) -> DocumentBatch:
        with contextlib.closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT * FROM document_batches WHERE id=?", (batch_id,)
            ).fetchone()
        if row is None:
            raise KeyError(batch_id)
        return _row_batch(row)

    def list_jobs(self, batch_id: str | None = None) -> list[DocumentJob]:
        query = "SELECT * FROM document_jobs"
        params: tuple[object, ...] = ()
        if batch_id is not None:
            query += " WHERE batch_id=?"
            params = (batch_id,)
        query += " ORDER BY created_at, batch_id, sequence"
        with contextlib.closing(self._connect()) as conn, conn:
            rows = conn.execute(query, params).fetchall()
        return [_row_job(row) for row in rows]

    def list_batches(self, *, include_finished: bool = True) -> list[DocumentBatch]:
        query = "SELECT * FROM document_batches"
        if not include_finished:
            query += " WHERE status NOT IN ('completed','completed_with_errors','cancelled')"
        query += " ORDER BY created_at, id"
        with contextlib.closing(self._connect()) as conn, conn:
            rows = conn.execute(query).fetchall()
        return [_row_batch(row) for row in rows]

    def list_document_records(self) -> list[dict[str, object]]:
        with contextlib.closing(self._connect()) as conn, conn:
            rows = conn.execute(
                "SELECT * FROM document_records ORDER BY searchable_at, document_id"
            ).fetchall()
        return [dict(row) for row in rows]

    def remove_document_record(self, document_id: str, *, validate: Callable[[], None] | None = None) -> bool:
        """Remove one durable searchable-record row by document ID."""
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if validate is not None:
                validate()
            cur = conn.execute(
                "DELETE FROM document_records WHERE document_id=?",
                (document_id,),
            )
        return bool(cur.rowcount)

    def forget_unfinished_job(self, job_id: str, *, validate: Callable[[], None] | None = None) -> bool:
        """Retire one finished queue row of a document that never reached search.

        Only a failed, cancelled or skipped job without a searchable record goes.
        Like a reviewed Clear finished, this retires queue rows only: staged and
        work bytes stay, and start-up recovery moves the then-orphaned folders
        to ``recovery_orphans``. A batch left without documents goes with it.
        """
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if validate is not None:
                validate()
            row = conn.execute("SELECT id, batch_id, status FROM document_jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                return False
            if row["status"] not in UNFINISHED_TERMINAL_JOB_STATUSES:
                raise DocumentJobError("Only a finished document that never reached search can leave the list")
            if conn.execute("SELECT 1 FROM document_records WHERE document_id=?", (job_id,)).fetchone():
                raise DocumentJobError("A searchable document needs its full removal")
            conn.execute("DELETE FROM document_jobs WHERE id=?", (job_id,))
            remaining = conn.execute(
                "SELECT COUNT(*) FROM document_jobs WHERE batch_id=?", (row["batch_id"],),
            ).fetchone()[0]
            if not remaining:
                # A batch still staging may be about to receive its next upload.
                conn.execute("DELETE FROM document_batches WHERE id=? AND status!='staging'", (row["batch_id"],))
            if validate is not None:
                validate()
            conn.commit()
        return True

    def get_removal(self, removal_id: str) -> dict | None:
        """Read one durable removal intent/result from the existing jobs owner."""
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM document_removals WHERE id=?", (removal_id,)).fetchone()
        if row is None:
            return None
        return {"removal_id": row["id"], "target": row["target"],
                "snapshot": json.loads(row["snapshot"]), "result": json.loads(row["result"])}

    def latest_removal(self, target: str) -> dict | None:
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT id FROM document_removals WHERE target=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (target,),
            ).fetchone()
        return self.get_removal(str(row["id"])) if row else None

    def removed_document_ids(self) -> set[str]:
        """Every document the person asked to remove, however far the removal got."""
        with contextlib.closing(self._connect()) as conn:
            removals = conn.execute("SELECT target, snapshot FROM document_removals").fetchall()
        return {str(target) for row in removals
                for target in (json.loads(row["snapshot"]).get("documents") or []
                               if row["target"] == "*" else [row["target"]])}

    def recorded_names(self) -> set[str]:
        """The names of every document that has a record, or had one when the person removed it."""
        with contextlib.closing(self._connect()) as conn:
            snapshots = conn.execute("SELECT snapshot FROM document_removals WHERE target!='*'").fetchall()
        records = [json.loads(row["snapshot"]).get("record") for row in snapshots]
        return {str(row["original_name"]) for row in [*self.list_document_records(), *records] if row}

    def removed_names(self) -> tuple[set[str], dict[str, tuple[float, str | None, bool]]]:
        """For documents known only by name: the targets whose removal hasn't finished, and the vault copies that
        removals left where they were, by file name in lower case. Each has when that was, its hash if one was saved,
        and whether the copy may be another document's."""
        with contextlib.closing(self._connect()) as conn:
            removals = conn.execute("SELECT target, snapshot, result, created_at FROM document_removals "
                                    "ORDER BY created_at, rowid").fetchall()
        recorded = self.recorded_names()
        unfinished: set[str] = set()
        left: dict[str, tuple[float, str | None, bool]] = {}
        for row in removals:
            snapshot, result = json.loads(row["snapshot"]), json.loads(row["result"])
            everything = row["target"] == "*"
            targets = snapshot.get("documents") or [] if everything else [row["target"]]
            complete = result.get("status") == "complete"
            if complete:
                unfinished.difference_update(targets)
            else:
                unfinished.update(targets)
            copies = {item.get("kind"): item.get("sha256") for item in result.get("retained_copies") or []}
            # Without the index from before 4.6.0 there were no old documents: a file with a newer document's name is
            # the person's own.
            old = snapshot.get("legacy_revision") is not None if everything else "legacy_index" in copies
            for target in targets:
                name = pathlib.PureWindowsPath(target).name.casefold()
                if complete and not everything and "unverified_raw_copy" in copies:
                    left.pop(name, None)  # It was moved aside.
                elif old or target not in recorded:
                    left[name] = (datetime.fromisoformat(row["created_at"]).timestamp(), copies.get("shared_raw_copy"),
                                  bool(snapshot.get("by_name") and not snapshot.get("vault_name")))
        return unfinished, left

    def removed_stored_names(self) -> set[str]:
        """Row-Bot's own names (``collision_safe_stored_name``) for every document the person asked to remove,
        however far the removal got. A document added again has a new name."""
        return set(self.removed_hashes())

    def removed_hashes(self) -> dict[str, set[str]]:
        """What each of ``removed_stored_names`` held, by its saved hash."""
        with contextlib.closing(self._connect()) as conn:
            removals = conn.execute("SELECT target, snapshot FROM document_removals").fetchall()
            stored = {str(row["id"]): row for row in
                      conn.execute("SELECT id, stored_name, content_sha256 FROM document_jobs")}
        hashes: dict[str, set[str]] = {}
        for row in removals:
            snapshot = json.loads(row["snapshot"])
            targets = snapshot.get("documents") or [] if row["target"] == "*" else [row["target"]]
            for held in (*(stored.get(str(target)) for target in targets), snapshot.get("record")):
                if held and held["stored_name"]:
                    hashes.setdefault(str(held["stored_name"]), set()).add(str(held["content_sha256"]))
        return hashes

    def begin_removal(self, target: str, snapshot: dict, result: dict, *, removal_id: str) -> dict:
        """Persist recovery information before any removal effects."""
        if not re.fullmatch(r"[a-f0-9]{32}", removal_id):
            raise ValueError("Invalid document removal ID")
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT OR IGNORE INTO document_removals VALUES (?,?,?,?,?,?)",
                (removal_id, target, json.dumps(snapshot), json.dumps(result), self._now(), self._now()),
            )
        existing = self.get_removal(removal_id)
        if existing is None or existing["target"] != target:
            raise ValueError("Document removal ID belongs to another target")
        return existing

    def delete_document_notes(self, document_id: str, *, validate: Callable[[], None] | None = None) -> None:
        """Delete what Row-Bot wrote of a removed document while reading it: its section and group summaries."""
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if validate is not None:
                validate()
            _delete_notes(conn, document_id)

    def empty_write_ahead_log(self) -> bool:
        """The write-ahead log still has the pages as they were. False while something reads the store: the next
        sweep empties it."""
        return self._clean_file(sqlite_cleanup.empty_log)

    def compact_once(self) -> bool:
        """Rewrite the store once: versions before 5.6 left deleted text in its unused space. They also set its
        version back, so it is done again after one of them ran. An upload that starts meanwhile waits for it,
        however long it takes on a large store."""
        with self._write_lock:
            return self._clean_file(lambda conn: sqlite_cleanup.compact_once(conn, self.db_path, _COMPACTED))

    def _clean_file(self, clean: Callable[[sqlite3.Connection], None]) -> bool:
        try:
            with contextlib.closing(self._connect()) as conn:
                # While something reads the store, this tries for a second and leaves the file for the next sweep.
                conn.execute("PRAGMA busy_timeout=1000")
                clean(conn)
            return True
        except (OSError, sqlite3.Error) as error:
            logger.warning("The document store keeps some deleted text until the next sweep (%s)",
                           type(error).__name__)
            return False

    def clean_up_removed(self) -> int:
        """Delete what versions before 5.6 kept of the documents they removed; how many documents had something.
        A removal that stopped keeps what finishing it still needs."""
        cleaned = 0
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for row in conn.execute("SELECT id, target, snapshot, result FROM document_removals "
                                    "WHERE target!='*'").fetchall():
                try:
                    snapshot, result = json.loads(row["snapshot"]), json.loads(row["result"])
                except ValueError:
                    continue
                bare = _without_words(snapshot) if _memories_deleted(result) else snapshot
                if bare != snapshot:
                    conn.execute("UPDATE document_removals SET snapshot=? WHERE id=?", (json.dumps(bare), row["id"]))
                deleted = 0
                if isinstance(result, dict) and result.get("status") == "complete" and not conn.execute(
                        "SELECT 1 FROM document_records WHERE document_id=?", (row["target"],)).fetchone():
                    deleted = _delete_notes(conn, row["target"])
                cleaned += bool(deleted or bare != snapshot)
        self.empty_write_ahead_log()
        return cleaned

    def save_removal_result(self, removal_id: str, result: dict) -> None:
        """Save how far a removal got. Its snapshot has the words of the memories it deletes, for a retry: they go
        as soon as those memories have."""
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT snapshot FROM document_removals WHERE id=?", (removal_id,)).fetchone()
            if row is None:
                raise KeyError(removal_id)
            snapshot = row["snapshot"]
            if _memories_deleted(result):
                snapshot = json.dumps(_without_words(json.loads(snapshot)))
            conn.execute("UPDATE document_removals SET result=?, snapshot=?, updated_at=? WHERE id=?",
                         (json.dumps(result), snapshot, self._now(), removal_id))
        if result.get("status") in ("complete", "partial"):
            self.empty_write_ahead_log()

    def save_removal_snapshot(self, removal_id: str, snapshot: dict) -> None:
        """Persist the acknowledged worker's final cleanup set before effects."""
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                "UPDATE document_removals SET snapshot=?, updated_at=? WHERE id=?",
                (json.dumps(snapshot), self._now(), removal_id),
            )
            if not cursor.rowcount:
                raise KeyError(removal_id)

    def clear_document_records(self) -> int:
        """Clear searchable-record metadata after indexes are retired."""
        with contextlib.closing(self._connect()) as conn, conn:
            count = int(conn.execute("SELECT COUNT(*) FROM document_records").fetchone()[0])
            conn.execute("DELETE FROM document_records")
        return count

    def cancel_all_batches(self) -> int:
        """Persist cancellation for all unfinished batches."""
        with contextlib.closing(self._connect()) as conn, conn:
            rows = conn.execute(
                """
                SELECT id FROM document_batches
                WHERE status NOT IN ('completed','completed_with_errors','cancelled')
                """
            ).fetchall()
        for row in rows:
            self.cancel_batch(str(row["id"]))
        return len(rows)

    def retire_document_source(
        self, document_id: str, *, record: dict | None = None,
        retirement_id: str | None = None,
        validate: Callable[[], None] | None = None,
    ) -> pathlib.Path | None:
        """Move one retained source to a recoverable retired directory."""
        if validate is None:
            return self._retire_document_source(document_id, record=record, retirement_id=retirement_id)
        with self._write_lock:
            validate()
            return self._retire_document_source(document_id, record=record, retirement_id=retirement_id, validate=validate)

    def _retire_document_source(
        self, document_id: str, *, record: dict | None = None,
        retirement_id: str | None = None, validate: Callable[[], None] | None = None,
    ) -> pathlib.Path | None:
        if record is None:
            with contextlib.closing(self._connect()) as conn:
                row = conn.execute(
                    "SELECT * FROM document_records WHERE document_id=?", (document_id,),
                ).fetchone()
            record = dict(row) if row else None
        if record is None:
            return None
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", document_id):
            raise DocumentJobError("Invalid document source ID")
        stored_name = str(record["stored_name"])
        if pathlib.Path(stored_name).name != stored_name or "/" in stored_name or "\\" in stored_name:
            raise DocumentJobError("Invalid retained document filename")
        source = self._saved_source(record["staged_path"])
        candidates = {self.completed_root / document_id / stored_name,
                      self.staging_root / document_id / stored_name}
        if source not in {path.absolute() for path in candidates}:
            raise DocumentJobError("Document source does not match its owned staging/completed location")
        for path in candidates:
            self._validate_source_path(path)
        if retirement_id is not None and not re.fullmatch(r"[a-f0-9]{32}", retirement_id):
            raise DocumentJobError("Invalid document retirement ID")
        retired = self.root / "retired" / (retirement_id or document_id) / stored_name
        self._validate_source_path(retired)
        present = [path for path in candidates if path.is_file()]
        expected_hash = str(record.get("content_sha256") or "")
        pending = [path for path in retired.parent.iterdir()
                   if path.name.startswith(f".{stored_name}.") and path.name.endswith(".retiring")] if retired.parent.exists() else []
        if not present and not retired.exists() and len(pending) == 1:
            self._validate_source_path(pending[0])
            if expected_hash and self._source_hash(pending[0]) != expected_hash:
                raise DocumentJobError("Interrupted source differs from its saved hash; preserve for review")
            if validate is not None:
                validate()
            os.link(pending[0], retired)
        if retired.is_file():
            if present:
                raise DocumentJobError("Both retained and live sources exist; preserve for review")
            if expected_hash and self._source_hash(retired) != expected_hash:
                raise DocumentJobError("Retained source differs from its saved hash; preserve for review")
            return retired
        if not present and not pending:
            # Nothing is left to keep. Stopping here would leave a document nobody could remove or add again.
            logger.warning("A removed document's source was already gone")
            return None
        if len(present) != 1:
            raise DocumentJobError("Retained source is missing or ambiguous; preserve for review")
        source = present[0]
        if expected_hash and self._source_hash(source) != expected_hash:
            raise DocumentJobError("Retained source was externally edited; preserve for review")
        retired.parent.mkdir(parents=True, exist_ok=True)
        self._validate_source_path(source)
        self._validate_source_path(retired)
        intermediate = retired.with_name(f".{stored_name}.{uuid.uuid4().hex}.retiring")
        if validate is not None:
            validate()
        file_replace.rename(source, intermediate)
        if validate is not None:
            validate()
        os.link(intermediate, retired)
        if expected_hash and self._source_hash(retired) != expected_hash:
            raise DocumentJobError("Retained source changed during retirement; its copy is preserved")
        return retired

    def _saved_source(self, staged_path: object) -> pathlib.Path:
        """A saved source's path by the data folder's name now: it may have been saved by a link's."""
        return under_present_name(str(staged_path), self.root).absolute()

    def kept_source(self, record: dict[str, object]) -> pathlib.Path | None:
        """The source Row-Bot keeps of a document in the library, only while its size and hash match the record."""
        for home in (self.completed_root, self.staging_root):
            path = home / str(record["document_id"]) / str(record["stored_name"])
            try:
                self._validate_source_path(path)
                if (path.is_file() and path.stat().st_size == record["size_bytes"]
                        and self._source_hash(path) == record["content_sha256"]):
                    return path
            except (OSError, DocumentJobError):
                logger.warning("A document's kept source couldn't be read", exc_info=True)
        return None

    def _validate_source_path(self, path: pathlib.Path) -> None:
        root = self.root.absolute()
        path = path.absolute()
        if path == root or root not in path.parents:
            raise DocumentJobError("Document source is outside the ingestion owner")
        current = root
        for part in path.relative_to(root).parts:
            current = current / part
            if current.is_symlink() or current.is_junction():
                raise DocumentJobError("Linked document source is preserved for review")
        if root.is_symlink() or root.is_junction():
            raise DocumentJobError("Linked document ingestion owner")

    @staticmethod
    def _source_hash(path: pathlib.Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for data in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(data)
        return digest.hexdigest()

    def retire_all_document_sources(self) -> int:
        """Recoverably retire every retained source before a clear-all."""
        records = self.list_document_records()
        retired = 0
        for record in records:
            if self.retire_document_source(str(record["document_id"])) is not None:
                retired += 1
        return retired

    def health(self) -> dict[str, object]:
        """Return read-only database and interrupted-work health details."""
        db_ok = False
        error = ""
        known_ids: set[str] = set()
        missing_sources = 0
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                db_ok = conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                rows = conn.execute(
                    "SELECT id, status, staged_path FROM document_jobs"
                ).fetchall()
            known_ids = {str(row["id"]) for row in rows}
            missing_sources = sum(
                not pathlib.Path(str(row["staged_path"])).is_file()
                for row in rows
                if row["status"] in {
                    "staging",
                    "queued",
                    "indexing",
                    "searchable",
                    "extracting",
                }
            )
        except Exception as exc:
            error = str(exc)
        staging_orphans = sum(
            child.is_dir() and child.name not in known_ids
            for child in self.staging_root.iterdir()
        )
        work_orphans = sum(
            child.is_dir()
            and child.name not in known_ids
            and not child.name.startswith("rebuild-")
            for child in self.work_root.iterdir()
        )
        return {
            "db_ok": db_ok,
            "error": error,
            "missing_sources": int(missing_sources),
            "staging_orphans": int(staging_orphans),
            "work_orphans": int(work_orphans),
        }

    def transition_job(
        self,
        job_id: str,
        new_status: str,
        *,
        stage: str | None = None,
        error_code: str = "",
        error_message: str = "",
    ) -> DocumentJob:
        if new_status not in JOB_STATUSES:
            raise InvalidJobTransition(f"Unknown status: {new_status}")
        if stage is not None and stage not in JOB_STAGES:
            raise DocumentJobError(f"Unknown document stage: {stage}")
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM document_jobs WHERE id=?", (job_id,)
            ).fetchone()
            if row is None:
                raise KeyError(job_id)
            current = row["status"]
            if new_status not in TERMINAL_JOB_STATUSES and conn.execute(
                "SELECT 1 FROM document_removals WHERE target=? LIMIT 1", (job_id,),
            ).fetchone():
                raise DocumentCancelled("Document removal is pending")
            if new_status != current and new_status not in _JOB_TRANSITIONS[current]:
                raise InvalidJobTransition(f"{current} -> {new_status}")
            now = self._now()
            started_at = row["started_at"]
            searchable_at = row["searchable_at"]
            completed_at = row["completed_at"]
            if new_status in ACTIVE_JOB_STATUSES and not started_at:
                started_at = now
            if new_status == "searchable" and not searchable_at:
                searchable_at = now
            if new_status in TERMINAL_JOB_STATUSES:
                completed_at = now
            conn.execute(
                """
                UPDATE document_jobs
                SET status=?, stage=COALESCE(?, stage), updated_at=?,
                    started_at=?, searchable_at=?, completed_at=?,
                    error_code=?, error_message=?
                WHERE id=?
                """,
                (
                    new_status,
                    stage,
                    now,
                    started_at,
                    searchable_at,
                    completed_at,
                    error_code,
                    error_message,
                    job_id,
                ),
            )
            conn.commit()
        return self.get_job(job_id)

    def update_progress(
        self,
        job_id: str,
        *,
        stage: str,
        current: int,
        total: int = 0,
    ) -> None:
        if stage not in JOB_STAGES:
            raise DocumentJobError(f"Unknown document stage: {stage}")
        prefix = "index" if stage in {"parse", "embed", "index_commit"} else "extraction"
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                f"""
                UPDATE document_jobs
                SET stage=?, {prefix}_progress_current=?, {prefix}_progress_total=?,
                    updated_at=?
                WHERE id=?
                """,
                (stage, max(0, int(current)), max(0, int(total)), self._now(), job_id),
            )

    def mark_searchable(self, job_id: str, *, validate: Callable[[], None] | None = None) -> DocumentJob:
        with self._write_lock:
            if self.latest_removal(job_id) is not None:
                raise DocumentCancelled("Document removal is pending")
            job = self.get_job(job_id)
            if job.batch_id.startswith("client_") and validate is None:
                def validate():
                    self.processing_admission(job.batch_id)
            return self._publish_job_record(job, "searchable", pathlib.Path(job.staged_path),
                **({"validate":validate} if validate is not None else {}))

    def leave_searchable(self, job_id: str, left: bool = True) -> None:
        """Memory went off before the document was read in full: it ends as one only made searchable (H2).
        *left* False: it is being read after all."""
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("UPDATE document_records SET read_depth=? WHERE document_id=?", ("search" if left else "", job_id))

    def _publish_job_record(self, job: DocumentJob, status: str, source: pathlib.Path, *,
                            validate: Callable[[], None] | None = None) -> DocumentJob:
        """Commit searchable/completed state and its matching record together."""
        with contextlib.ExitStack() as held, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if validate is not None:
                validate()
            row = conn.execute("SELECT * FROM document_jobs WHERE id=?", (job.id,)).fetchone()
            if row is None:
                raise KeyError(job.id)
            if conn.execute("SELECT 1 FROM document_removals WHERE target=? LIMIT 1", (job.id,)).fetchone():
                raise DocumentCancelled("Document removal is pending")
            batch = conn.execute("SELECT cancel_requested FROM document_batches WHERE id=?", (job.batch_id,)).fetchone()
            if row["status"] != "completed" and (row["cancel_requested"] or (batch and batch[0])):
                raise DocumentCancelled("Document was cancelled")
            if any(row[key] != getattr(job, key) for key in ("stored_name", "content_sha256", "size_bytes", "staged_path", "stage")):
                raise DocumentJobError("Document identity changed during publication")
            allowed = {"indexing", "searchable", "extracting"} if status == "searchable" else {"searchable", "extracting", "completed"}
            if status == "completed" and row["stage"] == "finalize":
                allowed.add("failed")
            if row["status"] not in allowed:
                raise InvalidJobTransition(f"{row['status']} -> {status}")
            if status == "completed":
                self._validate_source_path(source)
                if (source != self.completed_root / job.id / job.stored_name or not source.is_file()
                        or source.stat().st_size != job.size_bytes or self._source_hash(source) != job.content_sha256):
                    raise DocumentJobError("Completed source changed before record publication")
            if status == "searchable" and job.batch_id.startswith("client_"):
                current = source.stat()
                self._hold_reviewed_upload(held,row,source,job.size_bytes,job.content_sha256,
                    (current.st_dev,current.st_ino),validate or (lambda:None))
            now = self._now()
            searchable_at = row["searchable_at"] or now
            completed_at = ""
            if status == "completed":
                completed_at = (row["completed_at"] if row["status"] == "completed" else "") or now
            conn.execute(
                """INSERT INTO document_records (
                    document_id, original_name, stored_name, staged_path,
                    content_sha256, size_bytes, searchable_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(document_id) DO UPDATE SET
                    original_name=excluded.original_name, stored_name=excluded.stored_name,
                    staged_path=excluded.staged_path, content_sha256=excluded.content_sha256,
                    size_bytes=excluded.size_bytes, searchable_at=excluded.searchable_at,
                    completed_at=excluded.completed_at""",
                (job.id, row["original_name"], job.stored_name, str(source), job.content_sha256,
                 job.size_bytes, searchable_at, completed_at),
            )
            # Its list says "Searchable", never "Read in full", for as long as it is kept (H2).
            conn.execute("""UPDATE document_records SET read_depth=CASE WHEN ?='completed' AND read_depth='search' THEN 'search'
                    ELSE COALESCE((SELECT read_depth FROM document_batch_admissions WHERE batch_id=?),'') END
                    WHERE document_id=?""", (status, job.batch_id, job.id))
            conn.execute(
                """UPDATE document_jobs SET status=?, stage=?, staged_path=?, searchable_at=?,
                    completed_at=?, updated_at=?, error_code='', error_message='' WHERE id=?""",
                (status, "index_commit" if status == "searchable" else "finalize", str(source),
                 searchable_at, completed_at, now, job.id),
            )
            published = conn.execute("SELECT * FROM document_jobs WHERE id=?", (job.id,)).fetchone()
            if validate is not None:
                validate()
            conn.commit()
        return _row_job(published)

    def _owned_source_locations(self, job: DocumentJob) -> tuple[pathlib.Path, pathlib.Path]:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", job.id):
            raise DocumentJobError("Invalid document ID")
        if pathlib.Path(job.stored_name).name != job.stored_name or "/" in job.stored_name or "\\" in job.stored_name:
            raise DocumentJobError("Invalid document source name")
        staged = self.staging_root / job.id / job.stored_name
        completed = self.completed_root / job.id / job.stored_name
        if self._saved_source(job.staged_path) not in {staged.absolute(), completed.absolute()}:
            raise DocumentJobError("Document source is outside its owned locations")
        for path in (staged, completed):
            self._validate_source_path(path)
        if not re.fullmatch(r"[a-f0-9]{64}", job.content_sha256):
            raise DocumentJobError("Document source hash is unavailable")
        return staged, completed

    def _validate_source_bytes(self, job: DocumentJob, source: pathlib.Path) -> None:
        self._validate_source_path(source)
        if not source.is_file() or source.stat().st_size != job.size_bytes or self._source_hash(source) != job.content_sha256:
            raise DocumentJobError("Document source changed; preserve for review")

    def _completed_source(self, job: DocumentJob, *, validate: Callable[[], None] | None = None) -> pathlib.Path:
        validate = validate or (lambda: None)
        validate()
        staged, completed = self._owned_source_locations(job)
        recovery = self.root / "recovery_orphans" / f"finalize-{job.id}"
        self._validate_source_path(recovery)
        retained = []
        if recovery.exists():
            for entry in recovery.iterdir():
                if len(retained) >= 100:
                    raise DocumentJobError("Too many retained source entries; preserve for review")
                self._validate_source_bytes(job, entry)
                if not completed.is_file() or not os.path.samefile(entry, completed):
                    raise DocumentJobError("Retained finalization source identity differs; preserve for review")
                retained.append(entry)
        for path in (staged, completed):
            if path.exists() and (not path.is_file() or path.stat().st_size != job.size_bytes
                                  or self._source_hash(path) != job.content_sha256):
                raise DocumentJobError("Document source changed; preserve both locations for review")
        if staged.exists() and completed.exists() and not os.path.samefile(staged, completed):
            raise DocumentJobError("Both document source locations exist; preserve for review")
        if not completed.exists():
            if not staged.is_file():
                raise DocumentJobError("Document source is missing from both owned locations")
            validate()
            completed.parent.mkdir(parents=True, exist_ok=True)
            self._validate_source_path(staged)
            self._validate_source_path(completed)
            validate()
            os.link(staged, completed)  # No overwrite; an interrupted link is recognizable by identity.
        if staged.exists():
            if not os.path.samefile(staged, completed) or self._source_hash(completed) != job.content_sha256:
                raise DocumentJobError("Document source changed during finalization; preserve for review")
            if retained:
                raise DocumentJobError("Staging source reappeared after retention; preserve for review")
            validate()
            recovery.mkdir(parents=True, exist_ok=True)
            saved = recovery / f"{uuid.uuid4().hex}.source"
            self._validate_source_path(staged)
            self._validate_source_path(saved)
            validate()
            _rename_source_no_replace(staged, saved)
            # The leaf name may have been replaced after validation. Keep the
            # moved bytes even then; never unlink an uncertain source version.
            self._validate_source_bytes(job, saved)
            if not os.path.samefile(saved, completed):
                raise DocumentJobError("Staging source changed during retention; preserve for review")
            validate()
            with contextlib.suppress(OSError):
                staged.parent.rmdir()
        return completed

    def drop_finished_work(self, job_id: str) -> bool:
        """R11: a finished document's processing folder goes once its success is recorded.

        ``work/<job>`` holds the copy parsing took of the saved source and the index built before it was
        published. ``completed`` is final (no job leaves it), search reads the published index, and a rebuild
        reads the vault's copies, so nothing reads the folder again. It goes only for a completed job whose
        searchable record is saved and whose removal isn't under way; a failed, paused or unfinished job keeps
        it for its retry. Called once the parser's snapshot is closed (Windows holds it open while parsing).

        Two more guards, since it deletes. The document's saved copy must be there, whole, with the size and hash
        the job recorded; otherwise the folder stays. (The vault may have none: only a document read in full gets
        one, and it can wait for the vault's folder.) And only a real folder directly in ``work``, holding no link
        or junction, is deleted: nothing is followed, and nothing outside ``work`` can be reached.
        """
        with self._write_lock:
            try:
                job = self.get_job(job_id)
            except KeyError:
                return False
            if job.status != "completed" or self.latest_removal(job_id) is not None:
                return False
            with contextlib.closing(self._connect()) as conn, conn:
                if conn.execute("SELECT 1 FROM document_records WHERE document_id=?", (job_id,)).fetchone() is None:
                    return False
            folder = self.work_root / job_id
            if pathlib.Path(job_id).name != job_id or job_id in {".", ".."}:
                return False
            if not folder.exists() and not folder.is_symlink() and not os.path.isjunction(folder):
                return True  # Already gone.
            if not self._plain_folder(folder):
                logger.warning("A finished document's processing folder holds a link, so it stays")
                return False
            if not self._saved_source_whole(job):
                logger.warning("A finished document's processing copy stays: its saved copy isn't whole")
                return False
            try:
                shutil.rmtree(folder)
            except OSError:
                logger.warning("A finished document's processing copy couldn't be deleted yet", exc_info=True)
                return False
        return True

    def _plain_folder(self, folder: pathlib.Path) -> bool:
        """A real folder directly in ``work`` (not a link or junction), holding no link or junction anywhere."""
        def linked(path: pathlib.Path) -> bool:
            return path.is_symlink() or os.path.isjunction(path)

        if linked(folder) or not folder.is_dir() or folder.parent != self.work_root or linked(self.work_root):
            return False
        for parent, names, files in os.walk(folder):
            if any(linked(pathlib.Path(parent) / name) for name in (*names, *files)):
                return False
        return True

    def _saved_source_whole(self, job: DocumentJob) -> bool:
        path = self.completed_root / job.id / job.stored_name
        try:
            return (not path.is_symlink() and path.is_file() and path.stat().st_size == job.size_bytes
                    and self._source_hash(path) == job.content_sha256)
        except OSError:
            return False

    def mark_completed(self, job_id: str, *, validate: Callable[[], None] | None = None) -> DocumentJob:
        initial = self.get_job(job_id)
        if initial.batch_id.startswith("client_") and validate is None:
            def validate():
                self.processing_admission(initial.batch_id)
        authority_error = None
        def authority():
            nonlocal authority_error
            if validate is not None:
                try:
                    validate()
                except Exception as error:
                    authority_error = error
                    raise
        with self._write_lock:
            authority()
            if self.latest_removal(job_id) is not None:
                raise DocumentCancelled("Document removal is pending")
            job = self.get_job(job_id)
            if job.status != "completed":
                self.raise_if_cancelled(job_id)
            if job.status not in {"searchable", "extracting", "completed"} and not (job.status == "failed" and job.stage == "finalize"):
                raise InvalidJobTransition(f"{job.status} -> completed")
            # Existing stage is the durable intent. Completed means all three
            # source placement, job state and record agree, never just intent.
            if job.stage != "finalize":
                with contextlib.closing(self._connect()) as conn, conn:
                    authority()
                    conn.execute("UPDATE document_jobs SET stage='finalize', updated_at=? WHERE id=?", (self._now(), job_id))
                    authority()
                job = self.get_job(job_id)
            try:
                completed = self._completed_source(job, validate=authority) if validate is not None else self._completed_source(job)
                if job.status != "completed":
                    self.raise_if_cancelled(job_id)
                if not (job.status == "completed" and not job.error_code and self._record_is_current(job, completed)):
                    job = (self._publish_job_record(job, "completed", completed, validate=authority)
                           if validate is not None else self._publish_job_record(job, "completed", completed))
                self._drop_second_names(job.id, completed)
                return job
            except DocumentCancelled:
                raise
            except Exception as exc:
                if authority_error is not None:
                    raise authority_error
                authority()
                self._record_finalization_failure(job_id, exc)
                raise

    def _drop_second_names(self, job_id: str, kept: pathlib.Path) -> None:
        """The name finishing gave the saved source, for a finish that is interrupted, goes once it is finished."""
        from row_bot import document_copies

        try:
            document_copies.drop_second_names(job_id, kept)
        except OSError as error:
            logger.warning("A finished document's second name stays until the next sweep (%s)", type(error).__name__)

    def _record_is_current(self, job: DocumentJob, source: pathlib.Path) -> bool:
        if self._saved_source(job.staged_path) != source.absolute() or not job.searchable_at or not job.completed_at:
            return False
        with contextlib.closing(self._connect()) as conn:
            record = conn.execute("SELECT * FROM document_records WHERE document_id=?", (job.id,)).fetchone()
        return record is not None and all(record[key] == getattr(job, key) for key in (
            "original_name", "stored_name", "staged_path", "content_sha256", "size_bytes", "searchable_at", "completed_at"))

    def _record_finalization_failure(self, job_id: str, error: Exception) -> None:
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                conn.execute(
                    """UPDATE document_jobs SET status='failed', stage='finalize',
                        error_code='finalization_incomplete', error_message=?, updated_at=?
                        WHERE id=? AND status != 'cancelled' AND NOT EXISTS (
                            SELECT 1 FROM document_removals WHERE target=document_jobs.id)""",
                    (str(error)[:2000], self._now(), job_id),
                )
        except Exception:
            logger.warning("Finalization failure could not be recorded; saved intent remains", exc_info=True)

    def _is_finished(self, job: DocumentJob) -> bool:
        """Its record is current and its file is in place, so nothing is left to do for it.

        One that failed only with ``finalization_incomplete`` counts too: up to 5.5.1 every start marked the
        documents added in the app that way, because it finished them again without the approval of their run.
        """
        completed = self.completed_root / job.id / job.stored_name
        if (job.error_code != {"completed": "", "failed": "finalization_incomplete"}.get(job.status)
                or not self._record_is_current(job, completed)):
            return False
        try:
            self._owned_source_locations(job)
            if job.status == "failed":
                self._validate_source_bytes(job, completed)
            return completed.is_file() and completed.stat().st_size == job.size_bytes
        except (OSError, DocumentJobError):
            return False

    def _restore_completed(self, job_id: str) -> None:
        """A finished document marked as failed is completed again, as it was, and so is its upload."""
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """UPDATE document_jobs SET status='completed', error_code='', error_message='', updated_at=completed_at
                    WHERE id=? AND status='failed' AND stage='finalize' AND error_code='finalization_incomplete'
                    AND NOT EXISTS (SELECT 1 FROM document_removals WHERE target=document_jobs.id)""", (job_id,))
            batch = conn.execute(
                """SELECT id FROM document_batches WHERE status='completed_with_errors'
                    AND id=(SELECT batch_id FROM document_jobs WHERE id=?)""", (job_id,)).fetchone()
            if batch is not None:
                self._finalize_batch_in_connection(conn, batch["id"])

    def _recover_finalizations(self) -> dict[str, int]:
        counts = {"finalization_recovered": 0, "finalization_incomplete": 0}
        after = ""
        while True:
            with contextlib.closing(self._connect()) as conn:
                rows = conn.execute(
                    """SELECT * FROM document_jobs WHERE id>? AND (
                        status='completed' OR (stage='finalize' AND status IN ('searchable','extracting','failed'))
                        OR (status IN ('searchable','extracting') AND NOT EXISTS (
                            SELECT 1 FROM document_records WHERE document_id=document_jobs.id)))
                        AND NOT EXISTS (SELECT 1 FROM document_removals WHERE target=document_jobs.id)
                        ORDER BY id LIMIT 100""", (after,),
                ).fetchall()
            if not rows:
                return counts
            for row in rows:
                after = str(row["id"])
                with self._write_lock:
                    job = self.get_job(after)
                    if self.latest_removal(after) is not None:
                        continue
                    is_finalizing = job.status == "completed" or job.stage == "finalize"
                    try:
                        if self._is_finished(job):
                            if job.status == "failed":
                                self._restore_completed(job.id)
                                counts["finalization_recovered"] += 1
                        elif is_finalizing:
                            was_current = self._record_is_current(job, self.completed_root / job.id / job.stored_name)
                            self.mark_completed(job.id)
                            self.drop_finished_work(job.id)
                            counts["finalization_recovered"] += not was_current
                        else:
                            self._owned_source_locations(job)
                            if pathlib.Path(job.staged_path).is_file():
                                self._validate_source_bytes(job, self._saved_source(job.staged_path))
                                self.mark_searchable(job.id)
                                counts["finalization_recovered"] += 1
                    except DocumentCancelled:
                        continue
                    except Exception as exc:
                        if is_finalizing:
                            self._record_finalization_failure(job.id, exc)
                        else:
                            logger.warning("Searchable record recovery remains pending", exc_info=True)
                        counts["finalization_incomplete"] += 1

    def mark_failed(
        self,
        job_id: str,
        code: str,
        message: str,
        *,
        stage: str | None = None,
    ) -> DocumentJob:
        return self.transition_job(
            job_id,
            "failed",
            stage=stage,
            error_code=code,
            error_message=message[:2000],
        )

    def _strict_control(self, action: str, target: str | None, expected: dict,
                        validate: Callable[[], None] | None):
        """Reviewed client effects share the canonical jobs writer and snapshots."""
        validate = validate or (lambda: None)
        expected = json.loads(json.dumps(expected))
        batch_ids = [row["id"] for row in expected["batches"]]
        finalized = False
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            validate()
            current = document_control_snapshot(conn, batch_ids)
            if current != expected:
                raise DocumentJobError("Document control scope changed")
            batches = {row["id"]: row for row in current["batches"]}
            jobs = {row["id"]: row for row in current["jobs"]}
            now = self._now()
            if action == "clear":
                for batch_id, batch in batches.items():
                    selected = [row for row in jobs.values() if row["batch_id"] == batch_id]
                    if (batch["status"] not in {"completed", "completed_with_errors", "cancelled"}
                            or any(row["status"] not in TERMINAL_JOB_STATUSES or
                                   (row["stage"] == "finalize" and row["status"] == "failed") for row in selected)):
                        raise DocumentJobError("Document batch is not safely finished")
                    for row in selected:
                        if row["status"] == "completed":
                            job = _row_job(row)
                            _, completed = self._owned_source_locations(job)
                            record = next((item for item in current["records"] if item["document_id"] == job.id), None)
                            removed = any(item["target"] == job.id for item in current["removals"])
                            if not removed and (not record or any(record[key] != getattr(job, key) for key in (
                                    "staged_path", "content_sha256", "size_bytes", "searchable_at", "completed_at"))
                                    or self._saved_source(job.staged_path) != completed.absolute()):
                                raise DocumentJobError("Document finalization remains incomplete")
                            if not removed:
                                self._validate_source_bytes(job, completed)
                    validate()
                    _keep_sections(conn, batch_id)
                    conn.execute("DELETE FROM document_batches WHERE id=?", (batch_id,))
                result = len(batch_ids)
                # Strict clearing retires queue rows only. Source, staging and
                # work bytes stay recoverable; no broad recovery or tree delete.
            elif action in {"pause", "resume", "cancel_batch"}:
                if target not in batches or len(batches) != 1:
                    raise DocumentJobError("Document batch is outside the review")
                if batches[target]["status"] in {"completed", "completed_with_errors", "cancelled"}:
                    raise InvalidJobTransition("Document batch is already finished")
                if action == "cancel_batch":
                    conn.execute("UPDATE document_batches SET cancel_requested=1,pause_requested=0,status='cancelled',updated_at=? WHERE id=?", (now,target))
                    validate()
                    conn.execute("""UPDATE document_jobs SET cancel_requested=1,
                        status=CASE WHEN status IN ('staging','queued','searchable') THEN 'cancelled' ELSE status END,
                        completed_at=CASE WHEN status IN ('staging','queued','searchable') THEN ? ELSE completed_at END,
                        updated_at=? WHERE batch_id=? AND status NOT IN ('completed','failed','cancelled','skipped_duplicate')""", (now,now,target))
                else:
                    if action == "resume" and current["removals"]:
                        raise DocumentCancelled("Document removal is pending")
                    conn.execute("UPDATE document_batches SET pause_requested=?,status=?,updated_at=? WHERE id=?",
                                 (int(action == "pause"), "paused" if action == "pause" else "queued",now,target))
                    if action == "resume":
                        self._stop_unless_approved(conn, target)
                    else:  # The person's own pause: whatever stopped it earlier isn't why.
                        conn.execute("UPDATE document_batch_admissions SET stop_reason='' WHERE batch_id=?", (target,))
                result = _row_batch(conn.execute("SELECT * FROM document_batches WHERE id=?", (target,)).fetchone())
            else:
                if target not in jobs or len(batches) != 1:
                    raise DocumentJobError("Document job is outside the review")
                job = _row_job(jobs[target])
                if action == "cancel_job":
                    if job.status in TERMINAL_JOB_STATUSES:
                        raise InvalidJobTransition("Document job is already finished")
                    immediate = job.status in {"staging", "queued", "searchable"}
                    conn.execute("UPDATE document_jobs SET cancel_requested=1,status=?,updated_at=?,completed_at=? WHERE id=?",
                                 ("cancelled" if immediate else job.status,now,now if immediate else "",target))
                elif action == "retry":
                    if job.status != "failed":
                        raise InvalidJobTransition("Only failed document jobs can be retried")
                    if current["removals"]:
                        raise DocumentCancelled("Document removal is pending")
                    self._owned_source_locations(job)
                    if not 0 < job.size_bytes <= MAX_UPLOAD_BYTES:
                        raise DocumentJobError("Document source exceeds the ingestion budget")
                    if job.stage != "finalize":
                        self._validate_source_bytes(job, self._saved_source(job.staged_path))
                        searchable = any(row["document_id"] == job.id for row in current["records"])
                        if not searchable:
                            self._retain_retry_work(job.id, validate=validate)
                        validate()
                        conn.execute("""UPDATE document_jobs SET status=?,stage=?,cancel_requested=0,
                            index_progress_current=0,index_progress_total=0,error_code='',error_message='',completed_at='',updated_at=? WHERE id=?""",
                            ("searchable" if searchable else "queued", "knowledge_map" if searchable else "parse",now,target))
                    else:
                        conn.execute("UPDATE document_jobs SET cancel_requested=0 WHERE id=?", (target,))
                        finalized = True
                    validate()
                    conn.execute("UPDATE document_batches SET status='queued',cancel_requested=0,pause_requested=0,updated_at=? WHERE id=?", (now,job.batch_id))
                    if not finalized:
                        self._stop_unless_approved(conn, job.batch_id)
                else:
                    raise DocumentJobError("Invalid document control")
                result = _row_job(conn.execute("SELECT * FROM document_jobs WHERE id=?", (target,)).fetchone())
            validate()
            conn.commit()
            if finalized:
                result = self.mark_completed(target, validate=validate)
                self.drop_finished_work(target)
                with contextlib.closing(self._connect()) as final_conn, final_conn:
                    final_conn.execute("BEGIN IMMEDIATE")
                    validate()
                    self._finalize_batch_in_connection(final_conn, result.batch_id)
                    validate()
                    final_conn.commit()
        validate()
        if action != "clear":
            _wake_supervisor()
        return result

    def _retain_retry_work(self, job_id: str, *, validate: Callable[[], None]) -> None:
        from row_bot.file_ownership import directory_identity, guard_directory
        from row_bot.developer.edits import _rename_edit_no_replace
        import stat

        parent = self.work_root.absolute()
        self._validate_source_path(parent / job_id)
        with guard_directory(parent, directory_identity(parent, parent=True)) as descriptor:
            leaf = job_id if descriptor is not None else parent / job_id
            try:
                before = os.stat(leaf, dir_fd=descriptor, follow_symlinks=False)
            except FileNotFoundError:
                return
            if not stat.S_ISDIR(before.st_mode) or getattr(before, "st_file_attributes", 0) & 0x400:
                raise DocumentJobError("Document retry work is not an owned directory")
            # Retain in the same guarded owner, avoiding another parent or any
            # recursive delete. A replaced leaf is retained then rejected.
            name = f".retry-{job_id}-{uuid.uuid4().hex}"
            destination = name if descriptor is not None else parent / name
            validate()
            _rename_edit_no_replace(leaf, destination, src_dir_fd=descriptor, dst_dir_fd=descriptor)
            after = os.stat(destination, dir_fd=descriptor, follow_symlinks=False)
            if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
                raise DocumentJobError("Document retry work changed; retained for review")

    def stop_batch(self, batch_id: str, reason: str) -> None:
        """Row-Bot itself pauses a batch added in the app, until the person starts it again; its page says why."""
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._stop_batch_in_connection(conn, batch_id, reason)
            conn.commit()

    def _stop_batch_in_connection(self, conn: sqlite3.Connection, batch_id: str, reason: str) -> None:
        stopped = conn.execute("UPDATE document_batches SET status='paused',pause_requested=1,updated_at=? WHERE id=? "
                               "AND status IN ('queued','running')", (self._now(), batch_id)).rowcount
        if stopped:
            conn.execute("UPDATE document_batch_admissions SET stop_reason=? WHERE batch_id=?", (reason, batch_id))
            logger.info("Reading documents stopped (%s); it goes on once the person starts it again", reason)

    def put_back_unapproved(self, job_id: str) -> bool:
        """A document whose go-ahead ended while it was read didn't fail: it waits again, with the rest of its batch and
        why, and keeps what was read of it. False when the go-ahead still holds."""
        job = self.get_job(job_id)
        if (job.status not in ACTIVE_JOB_STATUSES or job.stage == "finalize"  # Read already: nothing is sent any more.
                or not job.batch_id.startswith("client_")):
            return False
        try:
            self.processing_admission(job.batch_id)
            return False
        except Exception as error:
            reason = stop_reason(error)
        status, stage = ("queued", "parse") if job.status == "indexing" else ("searchable", "knowledge_map")
        try:
            self.transition_job(job_id, status, stage=stage)
        except InvalidJobTransition:
            return False  # Cancelled meanwhile.
        self.stop_batch(job.batch_id, reason)
        return True

    def _stop_unless_approved(self, conn: sqlite3.Connection, batch_id: str) -> None:
        """Resumed or tried again, a batch without a go-ahead that still holds waits for one at once, and says so."""
        if batch_id.startswith("client_"):
            try:
                self._processing_admission_in_connection(conn, batch_id)
            except Exception as error:
                never = conn.execute("SELECT 1 FROM document_batch_admissions WHERE batch_id=? AND state='staged'",
                                     (batch_id,)).fetchone()
                self._stop_batch_in_connection(conn, batch_id, "asks" if never else stop_reason(error))

    def adopt_earlier_batches(self) -> int:
        """Documents a Row-Bot from before reviewed uploads queued get the same rules as every other: a batch's own
        go-ahead, asked for before a model that isn't on this computer gets any of their text. Returns how many wait."""
        waiting = 0
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for batch in conn.execute("SELECT * FROM document_batches WHERE id NOT LIKE 'client~_%' ESCAPE '~'").fetchall():
                jobs = [row["id"] for row in conn.execute(
                    "SELECT id FROM document_jobs WHERE batch_id=? ORDER BY sequence,id", (batch["id"],))]
                # One go-ahead covers at most this many documents.
                for start in range(0, len(jobs), MAX_REVIEWED_DOCUMENTS):
                    part = f"client_{uuid.uuid4().hex}"
                    conn.execute("INSERT INTO document_batches(id,created_at,updated_at,status,pause_requested,cancel_requested) "
                                 "VALUES (?,?,?,?,?,?)", (part, *(batch[key] for key in (
                                     "created_at", "updated_at", "status", "pause_requested", "cancel_requested"))))
                    conn.execute("INSERT INTO document_batch_admissions(batch_id,owner_id,command_id,state) VALUES (?,?,?,?)",
                                 (part, "earlier", str(uuid.uuid4()), "earlier"))
                    conn.executemany("UPDATE document_jobs SET batch_id=? WHERE id=?",
                                     [(part, job_id) for job_id in jobs[start:start + MAX_REVIEWED_DOCUMENTS]])
                    if batch["status"] in {"queued", "running"} and not batch["cancel_requested"]:
                        self._stop_unless_approved(conn, part)
                        waiting += conn.execute("SELECT status FROM document_batches WHERE id=?", (part,)).fetchone()[0] == "paused"
                if jobs:
                    conn.execute("DELETE FROM document_batches WHERE id=?", (batch["id"],))
            conn.commit()
        return waiting

    def begin_alone(self) -> int:
        """What an ended process left, once this one holds the queue's process lock: nobody else works on it.

        Its lease ends now rather than when it runs out. An approval belongs to the run it was given in, so what
        was being read stops here, at once and with its reason, for the person to start again.
        """
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM document_worker_leases")
            waiting = [] if self.processing_policy_resolver is not None else conn.execute(
                "SELECT id FROM document_batches WHERE id LIKE 'client~_%' ESCAPE '~' "
                "AND status IN ('queued','running') AND cancel_requested=0 "
                "AND id NOT IN (SELECT batch_id FROM document_batch_admissions WHERE state='earlier')").fetchall()
            waiting = [row for row in waiting if not self._finishes_here(conn, row["id"])]
            for row in waiting:
                self._stop_batch_in_connection(conn, row["id"], "restarted")
            conn.commit()
        return len(waiting)

    def pause_batch(self, batch_id: str, paused: bool = True, *, expected_snapshot: dict | None = None,
                    validate: Callable[[], None] | None = None) -> DocumentBatch:
        if expected_snapshot is not None:
            return self._strict_control("pause" if paused else "resume", batch_id, expected_snapshot, validate)
        with contextlib.closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT status FROM document_batches WHERE id=?", (batch_id,)
            ).fetchone()
            if row is None:
                raise KeyError(batch_id)
            if row["status"] in {"completed", "completed_with_errors", "cancelled"}:
                return self.get_batch(batch_id)
            status = "paused" if paused else "queued"
            conn.execute(
                """
                UPDATE document_batches
                SET pause_requested=?, status=?, updated_at=?
                WHERE id=?
                """,
                (int(paused), status, self._now(), batch_id),
            )
        if not paused:
            _wake_supervisor()
        return self.get_batch(batch_id)

    def cancel_job(self, job_id: str, *, validate: Callable[[], None] | None = None,
                   expected_snapshot: dict | None = None) -> DocumentJob:
        if expected_snapshot is not None:
            return self._strict_control("cancel_job", job_id, expected_snapshot, validate)
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if validate is not None:
                validate()
            row = conn.execute(
                "SELECT status FROM document_jobs WHERE id=?", (job_id,)
            ).fetchone()
            if row is None:
                raise KeyError(job_id)
            status = row["status"]
            now = self._now()
            immediate = status in {"staging", "queued", "searchable"}
            conn.execute(
                """
                UPDATE document_jobs
                SET cancel_requested=1, status=?, updated_at=?, completed_at=?
                WHERE id=?
                """,
                ("cancelled" if immediate else status, now, now if immediate else "", job_id),
            )
            conn.commit()
        _wake_supervisor()
        return self.get_job(job_id)

    def cancel_batch(self, batch_id: str, *, validate: Callable[[], None] | None = None,
                     expected_snapshot: dict | None = None) -> DocumentBatch:
        if expected_snapshot is not None:
            return self._strict_control("cancel_batch", batch_id, expected_snapshot, validate)
        now = self._now()
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if validate is not None:
                validate()
            conn.execute(
                """
                UPDATE document_batches
                SET cancel_requested=1, pause_requested=0, status='cancelled', updated_at=?
                WHERE id=?
                """,
                (now, batch_id),
            )
            conn.execute(
                """
                UPDATE document_jobs
                SET cancel_requested=1,
                    status=CASE
                        WHEN status IN ('staging','queued','searchable') THEN 'cancelled'
                        ELSE status
                    END,
                    completed_at=CASE
                        WHEN status IN ('staging','queued','searchable') THEN ?
                        ELSE completed_at
                    END,
                    updated_at=?
                WHERE batch_id=? AND status NOT IN ('completed','failed','cancelled','skipped_duplicate')
                """,
                (now, now, batch_id),
            )
            conn.commit()
        _wake_supervisor()
        return self.get_batch(batch_id)

    def should_cancel(self, job_id: str) -> bool:
        with contextlib.closing(self._connect()) as conn, conn:
            row = conn.execute(
                """
                SELECT j.cancel_requested AS job_cancel, b.cancel_requested AS batch_cancel
                FROM document_jobs j
                JOIN document_batches b ON b.id=j.batch_id
                WHERE j.id=?
                """,
                (job_id,),
            ).fetchone()
        return row is None or bool(row["job_cancel"] or row["batch_cancel"])

    def raise_if_cancelled(self, job_id: str) -> None:
        if self.should_cancel(job_id):
            raise DocumentCancelled(f"Document {job_id} was cancelled")

    def retry_failed(self, job_id: str, *, expected_snapshot: dict | None = None,
                     validate: Callable[[], None] | None = None) -> DocumentJob:
        if expected_snapshot is not None:
            return self._strict_control("retry", job_id, expected_snapshot, validate)
        if self.latest_removal(job_id) is not None:
            raise DocumentJobError("This document has a removal intent; upload it again instead.")
        job = self.get_job(job_id)
        if job.status != "failed":
            raise InvalidJobTransition(f"{job.status} -> queued")
        if job.stage == "finalize":
            with self._write_lock:
                with contextlib.closing(self._connect()) as conn, conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if conn.execute("SELECT 1 FROM document_removals WHERE target=? LIMIT 1", (job_id,)).fetchone():
                        raise DocumentCancelled("Document removal is pending")
                    current = conn.execute("SELECT status,stage FROM document_jobs WHERE id=?", (job_id,)).fetchone()
                    if current is None or current["status"] != "failed" or current["stage"] != "finalize":
                        raise InvalidJobTransition("Finalization retry is no longer current")
                    conn.execute("UPDATE document_jobs SET cancel_requested=0 WHERE id=?", (job_id,))
                    conn.execute("UPDATE document_batches SET status='queued',cancel_requested=0,pause_requested=0,updated_at=? WHERE id=?",
                                 (self._now(), job.batch_id))
                finalized = self.mark_completed(job_id)
                self.drop_finished_work(job_id)
                self.finalize_batch(job.batch_id)
                return finalized
        if not pathlib.Path(job.staged_path).is_file():
            raise DocumentJobError("The staged source is missing; upload the document again.")
        with contextlib.closing(self._connect()) as conn, conn:
            searchable_record = conn.execute(
                "SELECT 1 FROM document_records WHERE document_id=?",
                (job_id,),
            ).fetchone()
        retry_status = "searchable" if searchable_record else "queued"
        retry_stage = "knowledge_map" if searchable_record else "parse"
        if not searchable_record:
            work_dir = self.work_root / job.id
            self._remove_owned_tree(work_dir, self.work_root)
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                f"""
                UPDATE document_jobs
                SET status='{retry_status}', stage='{retry_stage}', cancel_requested=0,
                    index_progress_current=0, index_progress_total=0,
                    error_code='', error_message='', completed_at='', updated_at=?
                WHERE id=?
                """,
                (self._now(), job_id),
            )
            conn.execute(
                """
                UPDATE document_batches
                SET status='queued', cancel_requested=0, pause_requested=0, updated_at=?
                WHERE id=?
                """,
                (self._now(), job.batch_id),
            )
        _wake_supervisor()
        return self.get_job(job_id)

    def clear_finished(self, *, expected_snapshot: dict | None = None,
                       validate: Callable[[], None] | None = None) -> int:
        if expected_snapshot is not None:
            return self._strict_control("clear", None, expected_snapshot, validate)
        self._recover_finalizations()
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                """
                SELECT id FROM document_batches
                WHERE status IN ('completed','completed_with_errors','cancelled')
                  AND NOT EXISTS (
                      SELECT 1 FROM document_jobs
                      WHERE batch_id=document_batches.id
                        AND status IN ('staging','queued','indexing','searchable','extracting')
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM document_jobs WHERE batch_id=document_batches.id
                        AND stage='finalize' AND status='failed'
                  )
                """
            ).fetchall()
            batch_ids = [row["id"] for row in rows]
            # A removal receipt owns its own recovery. Do not erase a legacy
            # completed source which that operation has not yet retired.
            batch_ids = [batch_id for batch_id in batch_ids if not any(
                self._saved_source(row["staged_path"]) !=
                (self.completed_root / str(row["id"]) / str(row["stored_name"])).absolute()
                for row in conn.execute("SELECT id,stored_name,staged_path FROM document_jobs WHERE batch_id=? AND status='completed'", (batch_id,))
            )]
            job_rows = []
            for batch_id in batch_ids:
                job_rows.extend(
                    conn.execute(
                        "SELECT id, status FROM document_jobs WHERE batch_id=?",
                        (batch_id,),
                    ).fetchall()
                )
                _keep_sections(conn, batch_id)
                conn.execute("DELETE FROM document_batches WHERE id=?", (batch_id,))
            listed = {row[0] for row in conn.execute("SELECT document_id FROM document_records")}
            conn.commit()
        for row in job_rows:
            self._remove_owned_tree(self.work_root / row["id"], self.work_root)
            if row["id"] not in listed:  # A document in the library that never finished has its source there.
                self._remove_owned_tree(self.staging_root / row["id"], self.staging_root)
        return len(batch_ids)

    def claim_next(self, owner: str, *, lease_seconds: int = LEASE_SECONDS) -> DocumentJob | None:
        now_epoch = self._monotonic()
        skipped_duplicate_paths: list[pathlib.Path] = []
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            lease = conn.execute(
                "SELECT owner, expires_at FROM document_worker_leases WHERE name='coordinator'"
            ).fetchone()
            if lease and lease["owner"] != owner and float(lease["expires_at"]) > now_epoch:
                conn.rollback()
                return None
            conn.execute(
                """
                INSERT INTO document_worker_leases(name, owner, heartbeat_at, expires_at)
                VALUES ('coordinator', ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    owner=excluded.owner,
                    heartbeat_at=excluded.heartbeat_at,
                    expires_at=excluded.expires_at
                """,
                (owner, now_epoch, now_epoch + lease_seconds),
            )
            active = conn.execute(
                """
                SELECT 1 FROM document_jobs
                WHERE status IN ('indexing','extracting')
                LIMIT 1
                """
            ).fetchone()
            if active is not None:
                conn.commit()
                return None
            # Stopped, though only its last step was left and that needs no yes: it goes on by itself.
            for row in conn.execute("SELECT b.id FROM document_batches b JOIN document_batch_admissions a ON a.batch_id=b.id "
                                    "WHERE b.status='paused' AND b.cancel_requested=0 "
                                    "AND a.stop_reason IN ('asks','changed','restarted')").fetchall():
                if self._finishes_here(conn, row["id"]):
                    conn.execute("UPDATE document_batches SET status='queued',pause_requested=0,updated_at=? WHERE id=?",
                                 (self._now(), row["id"]))
            batches = conn.execute(
                """
                SELECT * FROM document_batches
                WHERE status IN ('queued','running')
                  AND pause_requested=0 AND cancel_requested=0
                ORDER BY created_at, id
                """
            ).fetchall()
            for batch in batches:
                if str(batch["id"]).startswith("client_"):
                    try:
                        self._processing_admission_in_connection(conn,batch["id"])
                    except Exception as error:
                        self._stop_batch_in_connection(conn, batch["id"], stop_reason(error))
                        continue
                while True:
                    queued = conn.execute(
                        """
                        SELECT * FROM document_jobs
                        WHERE batch_id=? AND status='queued' AND cancel_requested=0
                        ORDER BY sequence, created_at
                        LIMIT 1
                        """,
                        (batch["id"],),
                    ).fetchone()
                    if queued is None:
                        break
                    duplicate = conn.execute(
                        """
                        SELECT 1 FROM document_records
                        WHERE content_sha256=? LIMIT 1
                        """,
                        (queued["content_sha256"],),
                    ).fetchone()
                    if duplicate is None:
                        break
                    now = self._now()
                    conn.execute(
                        """
                        UPDATE document_jobs
                        SET status='skipped_duplicate', stage='finalize',
                            completed_at=?, updated_at=?
                        WHERE id=?
                        """,
                        (now, now, queued["id"]),
                    )
                    if not str(batch["id"]).startswith("client_"):
                        skipped_duplicate_paths.append(pathlib.Path(str(queued["staged_path"])))
                candidate = queued
                new_status = "indexing"
                stage = "parse"
                if candidate is None:
                    candidate = conn.execute(
                        """
                        SELECT * FROM document_jobs
                        WHERE batch_id=? AND status='searchable' AND cancel_requested=0
                        ORDER BY sequence, created_at
                        LIMIT 1
                        """,
                        (batch["id"],),
                    ).fetchone()
                    new_status = "extracting"
                    stage = "knowledge_map"
                if candidate is None:
                    if not str(batch["id"]).startswith("client_"):
                        self._finalize_batch_in_connection(conn, batch["id"])
                    continue
                now = self._now()
                conn.execute(
                    """
                    UPDATE document_jobs
                    SET status=?, stage=?, attempt=attempt+1,
                        started_at=CASE WHEN started_at='' THEN ? ELSE started_at END,
                        updated_at=?
                    WHERE id=?
                    """,
                    (new_status, stage, now, now, candidate["id"]),
                )
                conn.execute(
                    "UPDATE document_batches SET status='running', updated_at=? WHERE id=?",
                    (now, batch["id"]),
                )
                claimed = conn.execute(
                    "SELECT * FROM document_jobs WHERE id=?", (candidate["id"],)
                ).fetchone()
                if str(batch["id"]).startswith("client_"):
                    try:
                        self._processing_admission_in_connection(conn,batch["id"])
                    except Exception:
                        conn.rollback()
                        self.pause_batch(batch["id"])
                        return None
                conn.commit()
                for path in skipped_duplicate_paths:
                    with contextlib.suppress(FileNotFoundError):
                        path.unlink()
                return _row_job(claimed)
            conn.commit()
        for path in skipped_duplicate_paths:
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
        return None

    def heartbeat(self, owner: str, *, lease_seconds: int = LEASE_SECONDS) -> bool:
        now = self._monotonic()
        with contextlib.closing(self._connect()) as conn, conn:
            cur = conn.execute(
                """
                UPDATE document_worker_leases
                SET heartbeat_at=?, expires_at=?
                WHERE name='coordinator' AND owner=?
                """,
                (now, now + lease_seconds, owner),
            )
        return bool(cur.rowcount)

    def release_lease(self, owner: str) -> None:
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                "DELETE FROM document_worker_leases WHERE name='coordinator' AND owner=?",
                (owner,),
            )

    def recover_unfinished(self) -> dict[str, int]:
        finalizations = self._recover_finalizations()
        recovered_indexing = 0
        recovered_extracting = 0
        missing = 0
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            acknowledged = conn.execute(
                """UPDATE document_jobs SET status='cancelled', error_code='cancelled',
                    completed_at=?, updated_at=? WHERE status IN ('queued','indexing','searchable','extracting')
                    AND (cancel_requested=1 OR EXISTS (
                        SELECT 1 FROM document_batches WHERE id=document_jobs.batch_id AND cancel_requested=1)
                        OR EXISTS (SELECT 1 FROM document_removals WHERE target=document_jobs.id))""",
                (self._now(), self._now()),
            ).rowcount
            conn.execute(
                "DELETE FROM document_worker_leases WHERE expires_at<=?",
                (self._monotonic(),),
            )
            rows = conn.execute(
                """
                SELECT * FROM document_jobs
                WHERE status IN ('queued','indexing','searchable','extracting')
                  AND stage != 'finalize'
                  AND NOT EXISTS (SELECT 1 FROM document_removals WHERE target=document_jobs.id)
                """
            ).fetchall()
            for row in rows:
                source_exists = pathlib.Path(row["staged_path"]).is_file()
                if not source_exists:
                    conn.execute(
                        """
                        UPDATE document_jobs
                        SET status='failed', error_code='missing_staged_source',
                            error_message=?, completed_at=?, updated_at=?
                        WHERE id=?
                        """,
                        (
                            "The staged source is missing. Remove this entry and upload the document again.",
                            self._now(),
                            self._now(),
                            row["id"],
                        ),
                    )
                    missing += 1
                    continue
                if row["status"] == "indexing":
                    conn.execute(
                        "UPDATE document_jobs SET status='queued', stage='parse', updated_at=? WHERE id=?",
                        (self._now(), row["id"]),
                    )
                    recovered_indexing += 1
                elif row["status"] == "extracting":
                    conn.execute(
                        """
                        UPDATE document_jobs
                        SET status='searchable', stage='knowledge_map', updated_at=?
                        WHERE id=?
                        """,
                        (self._now(), row["id"]),
                    )
                    recovered_extracting += 1
            conn.commit()
        for row in rows:
            if row["status"] == "indexing":
                self._remove_owned_tree(self.work_root / row["id"] / "index", self.work_root)
        removed_temps = 0
        for temp in self.staging_root.glob("*/*.uploading"):
            with contextlib.suppress(FileNotFoundError):
                temp.unlink()
                removed_temps += 1
        known_ids = {job.id for job in self.list_jobs()}
        # In the library, but its queue row was cleared before it finished: its only source is in staging.
        listed_ids = {str(record["document_id"]) for record in self.list_document_records()}
        recovered_orphans = 0
        orphan_root = self.root / "recovery_orphans"
        for owner, label in (
            (self.staging_root, "staging"),
            (self.work_root, "work"),
        ):
            for child in owner.iterdir():
                if (
                    not child.is_dir()
                    or child.name in known_ids
                    or (label == "staging" and child.name in listed_ids)
                    or child.name.startswith("rebuild-")
                ):
                    continue
                destination = orphan_root / (
                    f"{label}-{child.name}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%f')}"
                )
                destination.parent.mkdir(parents=True, exist_ok=True)
                os.replace(child, destination)
                recovered_orphans += 1
        self._put_back_listed_sources()
        return {
            **finalizations,
            "cancellations_acknowledged": acknowledged,
            "indexing_restarted": recovered_indexing,
            "extraction_resumed": recovered_extracting,
            "missing_sources_failed": missing,
            "upload_temps_removed": removed_temps,
            "orphan_directories_retired": recovered_orphans,
        }

    def _put_back_listed_sources(self) -> int:
        """Put back the sources start-up set aside (until 5.6) although their documents are in the library.

        Only a plain file in a folder Row-Bot named for that document, with the size and hash its record has, goes
        back to where the record says. Anything else stays where it is; nothing is overwritten or deleted.
        """
        put_back = 0
        for record in self.list_document_records():
            document_id, stored_name = str(record["document_id"]), str(record["stored_name"])
            homes = [root / document_id / stored_name for root in (self.staging_root, self.completed_root)]
            home = self._saved_source(record["staged_path"])
            if any(path.exists() for path in homes) or home not in {path.absolute() for path in homes}:
                continue
            for folder in (*self.root.glob(f"recovery_orphans/staging-{document_id}-*"),
                           *self.root.glob(f"held/*/interrupted/staging-{document_id}-*")):
                source = folder / stored_name
                try:
                    self._validate_source_path(source)
                    if (not source.is_file() or source.stat().st_size != record["size_bytes"]
                            or self._source_hash(source) != record["content_sha256"]):
                        continue
                    self._validate_source_path(home)
                    home.parent.mkdir(parents=True, exist_ok=True)
                    _rename_source_no_replace(source, home)
                except (OSError, DocumentJobError):
                    logger.warning("A document's source set aside earlier couldn't be put back yet", exc_info=True)
                    continue
                with contextlib.suppress(OSError):
                    folder.rmdir()
                put_back += 1
                break
        return put_back

    def active_summary(self) -> dict[str, object]:
        with contextlib.closing(self._connect()) as conn, conn:
            active = conn.execute(
                """
                SELECT j.*, b.pause_requested AS batch_paused
                FROM document_jobs j
                JOIN document_batches b ON b.id=j.batch_id
                WHERE j.status IN ('indexing','extracting')
                ORDER BY j.started_at, j.sequence
                LIMIT 1
                """
            ).fetchone()
            remaining = conn.execute(
                """
                SELECT COUNT(*) FROM document_jobs
                WHERE status IN ('staging','queued','indexing','searchable','extracting')
                """
            ).fetchone()[0]
            paused = conn.execute(
                "SELECT COUNT(*) FROM document_batches WHERE pause_requested=1"
            ).fetchone()[0]
        return {
            "active": dict(active) if active else None,
            "remaining": int(remaining),
            "paused": bool(paused),
        }

    def store_map_summary(self, job_id: str, window_index: int, summary: str) -> None:
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO document_map_summaries
                    (job_id, window_index, summary, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (job_id, int(window_index), summary, self._now()),
            )

    def iter_map_summaries(self, job_id: str) -> Iterator[tuple[int, str]]:
        with contextlib.closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                """
                SELECT window_index, summary FROM document_map_summaries
                WHERE job_id=? ORDER BY window_index
                """,
                (job_id,),
            )
            while True:
                rows = cursor.fetchmany(32)
                if not rows:
                    break
                for row in rows:
                    yield int(row["window_index"]), str(row["summary"])

    def last_map_window(self, job_id: str) -> int:
        with contextlib.closing(self._connect()) as conn, conn:
            value = conn.execute(
                "SELECT MAX(window_index) FROM document_map_summaries WHERE job_id=?",
                (job_id,),
            ).fetchone()[0]
        return int(value) if value is not None else -1

    def map_window_plan(self, job_id: str) -> tuple[int, int] | None:
        """The ``(window, overlap)`` a job's map stage started with, if it has started."""
        with contextlib.closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT window_size, overlap FROM document_map_plans WHERE job_id=?",
                (job_id,),
            ).fetchone()
        return (int(row["window_size"]), int(row["overlap"])) if row else None

    def record_map_window_plan(self, job_id: str, window_size: int, overlap: int) -> tuple[int, int]:
        """Keep a job's map windows; the first plan saved wins and is returned."""
        if window_size <= 0 or overlap < 0 or overlap >= window_size:
            raise DocumentJobError("Invalid extraction window bounds")
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO document_map_plans (job_id, window_size, overlap, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (job_id, int(window_size), int(overlap), self._now()),
            )
            row = conn.execute(
                "SELECT window_size, overlap FROM document_map_plans WHERE job_id=?",
                (job_id,),
            ).fetchone()
        return int(row["window_size"]), int(row["overlap"])

    def store_reduce_summary(
        self,
        job_id: str,
        level: int,
        group_index: int,
        summary: str,
    ) -> None:
        with contextlib.closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO document_reduce_summaries
                    (job_id, level, group_index, summary, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (job_id, int(level), int(group_index), summary, self._now()),
            )

    def iter_reduce_summaries(self, job_id: str, level: int) -> Iterator[tuple[int, str]]:
        with contextlib.closing(self._connect()) as conn, conn:
            cursor = conn.execute(
                """
                SELECT group_index, summary FROM document_reduce_summaries
                WHERE job_id=? AND level=? ORDER BY group_index
                """,
                (job_id, int(level)),
            )
            while True:
                rows = cursor.fetchmany(32)
                if not rows:
                    break
                for row in rows:
                    yield int(row["group_index"]), str(row["summary"])

    def count_reduce_summaries(self, job_id: str, level: int) -> int:
        with contextlib.closing(self._connect()) as conn, conn:
            return int(
                conn.execute(
                    """
                    SELECT COUNT(*) FROM document_reduce_summaries
                    WHERE job_id=? AND level=?
                    """,
                    (job_id, int(level)),
                ).fetchone()[0]
            )

    def finalizable_batches(self) -> list[str]:
        with contextlib.closing(self._connect()) as conn, conn:
            rows = conn.execute(
                """
                SELECT b.id
                FROM document_batches b
                WHERE b.status IN ('queued','running')
                  AND NOT EXISTS (
                      SELECT 1 FROM document_jobs j
                      WHERE j.batch_id=b.id
                        AND j.status IN ('staging','queued','indexing','searchable','extracting')
                  )
                ORDER BY b.created_at, b.id
                """
            ).fetchall()
        result = []
        for row in rows:
            identifier = str(row["id"])
            if identifier.startswith("client_"):
                try:
                    self.processing_admission(identifier)
                except Exception:
                    continue
            result.append(identifier)
        return result

    def finalize_batch(self, batch_id: str, *, validate: Callable[[], None] | None = None) -> DocumentBatch:
        with self._write_lock, contextlib.closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if validate is not None:
                validate()
            if batch_id.startswith("client_"):
                self._processing_admission_in_connection(conn,batch_id)
            self._finalize_batch_in_connection(conn, batch_id)
            if validate is not None:
                validate()
            conn.commit()
        return self.get_batch(batch_id)

    def _finalize_batch_in_connection(self, conn: sqlite3.Connection, batch_id: str) -> None:
        statuses = {
            row["status"]
            for row in conn.execute(
                "SELECT status FROM document_jobs WHERE batch_id=?", (batch_id,)
            ).fetchall()
        }
        if statuses - TERMINAL_JOB_STATUSES:
            return
        status = self._terminal_batch_status(statuses)
        conn.execute(
            "UPDATE document_batches SET status=?, updated_at=? WHERE id=?",
            (status, self._now(), batch_id),
        )

    @staticmethod
    def _terminal_batch_status(statuses: set[str]) -> str:
        if statuses and statuses <= {"cancelled"}:
            return "cancelled"
        if "failed" in statuses or "cancelled" in statuses:
            return "completed_with_errors"
        return "completed"

    @staticmethod
    def _remove_owned_tree(path: pathlib.Path, owner: pathlib.Path) -> None:
        path = path.resolve()
        owner = owner.resolve()
        if path == owner or owner not in path.parents:
            raise DocumentJobError(f"Refusing cleanup outside {owner}")
        if path.exists():
            file_replace.remove_tree(path)


def stop_reason(error: Exception, *, finishing: bool = False) -> str:
    """Why an approved batch can't go on: what it was approved with changed, the approval itself ended or, while
    *finishing* it, search over what was read couldn't be brought up to date."""
    if getattr(error, "code", "") == "document_processing_policy_changed":
        return "changed"
    if getattr(error, "code", "") == "document_reading_asks":
        return "asks"
    refused = getattr(error, "code", "") or (
        isinstance(error, DocumentJobError) and not isinstance(error, _KnowledgeNotSaved))
    return "approval" if refused or not finishing else "saving"


class _SupervisorProcessLock:
    def __init__(self, path: pathlib.Path) -> None:
        self.path = path
        self.handle = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        try:
            # Its size, not its byte: Windows refuses to read a byte another process has locked.
            if os.fstat(self.handle.fileno()).st_size == 0:
                self.handle.write(b"0")
                self.handle.flush()
            if os.name == "nt":
                import msvcrt

                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.handle.close()
            self.handle = None
            return False

    def release(self) -> None:
        if self.handle is None:
            return
        with contextlib.suppress(OSError):
            if os.name == "nt":
                import msvcrt

                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        self.handle.close()
        self.handle = None


class DocumentSupervisor:
    """Single-flight background coordinator for sequential heavy operations."""

    def __init__(self, service: DocumentJobService) -> None:
        self.service = service
        self.owner = f"{os.getpid()}-{uuid.uuid4().hex}"
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._process_lock = _SupervisorProcessLock(service.root / "supervisor.lock")
        self.waits = False  # Another Row-Bot process, usually one that is closing, still works on the queue.

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> bool:
        if self.running:
            return False
        if not self._process_lock.acquire():
            if not self.waits:
                logger.info("Another Row-Bot process still works on the document queue; this one waits for it")
            self.waits = True
            return False
        self.waits = False
        try:
            stopped = self.service.begin_alone()
            recovery = self.service.recover_unfinished()
            asked = self.service.adopt_earlier_batches()
        except BaseException:
            self._process_lock.release()  # Kept, no later start could ever take it.
            raise
        if any(recovery.values()):
            logger.info("Recovered unfinished document ingestion: %s", recovery)
        if stopped or asked:
            _notify_reading_stopped(asked=not stopped)
        self._thread = threading.Thread(
            target=self._run,
            daemon=True,
            name="row-bot-document-ingestion",
        )
        self._thread.start()
        return True

    def wake(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _run(self) -> None:
        failed = False
        try:
            while not self._stop.is_set():
                job = self.service.claim_next(self.owner)
                if job is None:
                    self._finalize_ready_batches()
                    self._wake.wait(30)
                    self._wake.clear()
                    continue
                try:
                    self._process_job(job)
                except DocumentCancelled:
                    current = self.service.get_job(job.id)
                    if current.status in ACTIVE_JOB_STATUSES:
                        self.service.transition_job(
                            job.id,
                            "cancelled",
                            stage=current.stage,
                            error_code="cancelled",
                            error_message="Cancelled by the user.",
                        )
                except Exception as exc:
                    if self.service.put_back_unapproved(job.id):
                        # Only its kind and place: the message can name a server or quote the document.
                        at = traceback.extract_tb(exc.__traceback__)[-1]
                        logger.info("Reading document %s was put back at %s (%s:%s)", job.id, type(exc).__name__,
                                    pathlib.Path(at.filename).name, at.lineno)
                        continue
                    from row_bot.embedding_providers import search_model_failure

                    logger.exception("Document ingestion failed for %s", job.original_name)
                    current = self.service.get_job(job.id)
                    search_model = search_model_failure(exc)
                    if current.status in ACTIVE_JOB_STATUSES:
                        self.service.mark_failed(
                            job.id,
                            search_model.code if search_model is not None else f"{current.stage}_failed",
                            str(exc),
                            stage=current.stage,
                        )
                    # A failure pauses the rest of the batch for the person to decide; with nothing left to run,
                    # the batch finishes "with errors" instead (paused, it could never be cleared).
                    if job.batch_id.startswith("client_") and any(
                            other.status not in TERMINAL_JOB_STATUSES
                            for other in self.service.list_jobs(job.batch_id)):
                        self.service.pause_batch(job.batch_id)
                finally:
                    self.service.heartbeat(self.owner)
                    self._finalize_ready_batches()
        except (sqlite3.Error, OSError):
            failed = True
            logger.warning("The document queue couldn't be read; Row-Bot opens it again shortly", exc_info=True)
        finally:
            try:
                self.service.release_lease(self.owner)
            except (sqlite3.Error, OSError):
                logger.debug("The document worker's lease runs out by itself", exc_info=True)
            finally:
                self._process_lock.release()
            if failed and _supervisor is self and not self._stop.is_set():
                _open_queue_later(self.service)

    def _process_job(self, job: DocumentJob) -> None:
        from row_bot.documents import index_document_job
        from row_bot.document_extraction import extract_document_job, captured_extraction_policy
        with self.service.processing_scope(job.batch_id) as policy:
            if policy is None:
                if job.status == "indexing":
                    index_document_job(job,self.service)
                    self.service.raise_if_cancelled(job.id)
                    self.service.mark_searchable(job.id)
                elif job.status == "extracting":
                    extract_document_job(job,self.service)
                    self.service.raise_if_cancelled(job.id)
                    self.service.mark_completed(job.id)
                    self.service.drop_finished_work(job.id)
                return
            with self.service.source_snapshot(job,validate=policy.validate) as (path,extension,source_check):
                policy.add_source_guard(source_check)
                policy.validate()
                if job.status == "indexing":
                    index_document_job(job,self.service,embedding_config=policy.embedding_config,
                        embedding=policy.embedding,validate=policy.validate,source_path=path,original_extension=extension)
                    self.service.raise_if_cancelled(job.id)
                    self.service.mark_searchable(job.id,validate=policy.validate)
                elif job.status == "extracting":
                    if policy.depth != "search":  # Only made searchable (H2): no model reads it.
                        with captured_extraction_policy(policy):
                            extract_document_job(job,self.service,source_path=path,original_extension=extension)
                    self.service.raise_if_cancelled(job.id)
                    self.service.mark_completed(job.id,validate=policy.validate)
            # After the snapshot is closed: Windows can't delete a file it still holds.
            self.service.drop_finished_work(job.id)

    def _finalize_ready_batches(self) -> None:
        for batch_id in self.service.finalizable_batches():
            def cancelled(batch_id=batch_id):
                if self._stop.is_set():
                    return True
                current = self.service.get_batch(batch_id)
                return current.pause_requested or current.cancel_requested

            try:
                with self.service.processing_scope(batch_id) as policy:
                    strict = {"validate":policy.validate} if policy is not None else {}
                    if _finalize_shared_knowledge_indexes(cancelled=cancelled, **strict) is False:
                        continue  # More bounded work remains for the next existing tick.
                    if cancelled():
                        continue
                    batch = self.service.finalize_batch(batch_id, **strict)
            except Exception as error:
                logger.warning(
                    "Document batch final consistency refresh failed for %s",
                    batch_id,
                    exc_info=True,
                )
                if not cancelled():
                    # Resume is explicit approval to retry failed projection
                    # work; completed source/extraction jobs are not repeated.
                    if batch_id.startswith("client_"):
                        self.service.stop_batch(batch_id, stop_reason(error, finishing=True))
                    else:
                        self.service.pause_batch(batch_id)
                continue
            _notify_batch_complete(self.service, batch)


class _KnowledgeNotSaved(DocumentJobError):
    """What was read is saved, but search over it couldn't be brought up to date."""


def _finalize_shared_knowledge_indexes(*, cancelled: Callable[[], bool] | None = None, validate: Callable[[], None] | None = None) -> bool | None:
    import row_bot.knowledge_graph as kg

    outcome = kg.repair_projections(max_entities=1000, cancelled=cancelled, **({"validate":validate} if validate is not None else {}))
    if cancelled is not None and cancelled():
        raise DocumentCancelled("Document projection finalization cancelled")
    # An article that can't be written now is the vault's own matter: it stays waiting there, Settings says so, and the
    # document is finished without it.
    vault_waits = "wiki_projection_incomplete" in outcome["failures"]
    if set(outcome["failures"]) - {"wiki_projection_incomplete"}:
        raise _KnowledgeNotSaved("Saved document knowledge needs projection repair; resume the batch to retry")
    if outcome["pending"]["semantic"] or (outcome["wiki_enabled"] and outcome["pending"]["wiki"] and not vault_waits):
        return False
    # Obsolete generation cleanup has its own truthful pending status. It does
    # not invalidate the complete current document knowledge projections.
    return None


def _notify_reading_stopped(*, asked: bool = False) -> None:
    try:
        from row_bot import memory_switch
        from row_bot.notifications import notify

        button = "Start reading" if memory_switch.memory_on() else "Make searchable"  # As the page's own is named.
        why = "Reading your documents stopped when Row-Bot closed"
        if asked:
            from row_bot.application.document_processing import who_gets_documents

            name = who_gets_documents()
            why = "Your documents wait for you" + (f": going on sends them to {name}" if name else "")
        notify("Documents", f"{why}. Press {button} in Knowledge › Documents to continue.",
               toast_type="warning", source="documents", requested=True)
    except Exception:
        logger.debug("The notice that reading stopped was skipped", exc_info=True)


def _notify_batch_complete(service: DocumentJobService, batch: DocumentBatch) -> None:
    try:
        from row_bot.notifications import notify

        jobs = service.list_jobs(batch.id)
        completed = sum(job.status == "completed" for job in jobs)
        failed = sum(job.status in {"failed", "cancelled"} for job in jobs)
        duplicates = sum(job.status == "skipped_duplicate" for job in jobs)
        notify(
            "Document Ingestion",
            f"{completed} complete, {failed} failed or cancelled, {duplicates} duplicate skipped",
            toast_type="warning" if failed else "positive",
            source="documents",
            requested=True,
        )
    except Exception:
        logger.debug("Document batch completion notification skipped", exc_info=True)


_supervisor_lock = threading.Lock()
_supervisor: DocumentSupervisor | None = None


def ensure_document_supervisor(
    service: DocumentJobService | None = None,
) -> DocumentSupervisor:
    """Return the one process-local supervisor, starting it when necessary."""
    global _supervisor
    with _supervisor_lock:
        if _supervisor is None:
            _supervisor = DocumentSupervisor(service or DocumentJobService())
            _supervisor.start()
        elif not _supervisor.running:
            _supervisor.start()
        supervisor = _supervisor
    if getattr(supervisor, "waits", False):
        _open_queue_later(service)
    return supervisor


def queue_waits_for_another_process() -> bool:
    return bool(getattr(_supervisor, "waits", False))


_QUEUE_RETRY_SECONDS = 30.0
_PROCESS_RETRY_SECONDS = 2.0  # A process that closes is gone in seconds.
_queue_opener: threading.Thread | None = None


def open_document_queue() -> bool:
    """Start-up's supervisor. False: the saved queue can't be read now (locked, a full disk); a thread keeps trying."""
    try:
        ensure_document_supervisor()
    except (sqlite3.Error, OSError):
        logger.warning("The document queue couldn't be opened; Row-Bot keeps trying", exc_info=True)
        _open_queue_later()
        return False
    return True


def _open_queue_later(service: DocumentJobService | None = None) -> None:
    global _queue_opener

    def keep_trying() -> None:
        while True:
            time.sleep(_PROCESS_RETRY_SECONDS if queue_waits_for_another_process() else _QUEUE_RETRY_SECONDS)
            try:
                if getattr(ensure_document_supervisor(service), "waits", False):
                    continue
            except (sqlite3.Error, OSError) as error:
                logger.debug("The document queue still can't be opened: %s", type(error).__name__)
            else:
                logger.info("The document queue is open again")
                return

    with _supervisor_lock:
        if _queue_opener is None or not _queue_opener.is_alive():
            _queue_opener = threading.Thread(target=keep_trying, daemon=True, name="row-bot-document-queue-opener")
            _queue_opener.start()


def _wake_supervisor() -> None:
    supervisor = _supervisor
    if supervisor is not None:
        supervisor.wake()


def get_document_job_service() -> DocumentJobService:
    """Create a lightweight service facade over the active data directory."""
    return DocumentJobService()
