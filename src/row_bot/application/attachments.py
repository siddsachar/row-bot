"""Opaque attachment references over the existing conversation media owner."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import threading
import tempfile
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from typing import BinaryIO
from uuid import UUID, uuid4

# A file in a chat, at most: a phone video or a screen recording fits (5.3.1 A4). Tools and copies hold a
# file in memory, so this stays well below the computer's memory; showing or saving one reads it in pieces.
MAX_ATTACHMENT_BYTES = 200 * 1024 * 1024
UPLOAD_CHUNK_BYTES = 1024 * 1024
UPLOAD_BATCH_BYTES = 1024 * 1024 * 1024
UPLOAD_TTL_SECONDS = 1800
_LOCK = threading.RLock()
_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
PUBLIC_MIME_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/gif",
        "video/mp4",
        "audio/mpeg",
        "audio/ogg",
        "audio/wav",
        "audio/flac",
        "audio/aac",
        "application/pdf",
        # Only a file Row-Bot wrote itself is text (``text_type``): a sandbox's outbox file (X5).
        "text/markdown",
        "text/plain",
        "application/octet-stream",
    }
)


class AttachmentError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


# What a file a tool made is to the person (finals first): a final they're shown, a draft they're asked to look
# at, or a working file made on the way (a recording, frames, a contact sheet, a voice line). A file the person
# brought has none. With it, a light lineage: the output it is a version of, which version, and what it was made
# from.
ROLES = frozenset({"final", "draft", "working"})
_RECORD_KEYS = frozenset({"attachment_ref", "name", "mime_type", "size_bytes", "revision", "sha256"})
_LINEAGE_KEYS = frozenset({"role", "output_id", "version", "made_from"})
_OUTPUT_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
MAX_MADE_FROM = 8


def _lineage(role: str, output_id: str, version: int, made_from: tuple[str, ...] | list[str]) -> dict:
    """The role and lineage a record keeps; nothing for a file without a role."""
    if not role:
        return {}
    sources = [str(item)[:80] for item in made_from if str(item or "").strip()][:MAX_MADE_FROM]
    if (role not in ROLES or not _OUTPUT_ID.fullmatch(output_id) or type(version) is not int
            or not 1 <= version <= 100_000):
        raise AttachmentError("invalid_command")
    return {"role": role, "output_id": output_id, "version": version, "made_from": sources}


def _valid_lineage(metadata: dict) -> bool:
    keys = set(metadata) - _RECORD_KEYS
    if not keys:
        return True
    if keys != _LINEAGE_KEYS or not isinstance(metadata["output_id"], str) or not isinstance(
            metadata["made_from"], list) or not all(isinstance(item, str) for item in metadata["made_from"]):
        return False
    try:
        return _lineage(metadata["role"], metadata["output_id"], metadata["version"],
                        metadata["made_from"]) == {key: metadata[key] for key in _LINEAGE_KEYS}
    except AttachmentError:
        return False


def _conversation(conversation_id: str) -> None:
    from row_bot import threads
    from row_bot.runtime import admissions
    import sqlite3
    if not _ID.fullmatch(conversation_id):
        raise AttachmentError("not_found")
    threads._ensure_thread_db()
    with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
        if not conn.execute("SELECT 1 FROM thread_meta WHERE thread_id=?", (conversation_id,)).fetchone():
            raise AttachmentError("not_found")
    if threads._thread_write_blocked(conversation_id) or admissions.deletion_state(conversation_id) != "active":
        raise AttachmentError("action_denied")


def conversation_open(conversation_id: str) -> bool:
    """Whether the conversation is there and isn't being deleted: only then is anything written for it."""
    try:
        _conversation(conversation_id)
    except AttachmentError:
        return False
    return True


def _safe_path(root: Path, path: Path) -> Path:
    root = root.absolute()
    if root.is_symlink() or (hasattr(root, "is_junction") and root.is_junction()):
        raise AttachmentError("action_denied")
    try:
        relative = path.absolute().relative_to(root)
    except ValueError:
        raise AttachmentError("action_denied") from None
    current = root
    for part in relative.parts:
        current /= part
        if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
            raise AttachmentError("action_denied")
    if not path.resolve().is_relative_to(root.resolve()):
        raise AttachmentError("action_denied")
    return path


def _managed_root(path: Path) -> Path:
    """Canonicalize trusted ancestry while rejecting a replaced managed root."""
    root = path.absolute()
    _safe_path(root, root)
    canonical = root.parent.resolve() / root.name
    return _safe_path(canonical, canonical)


def _open(root: Path, path: Path) -> BinaryIO:
    _safe_path(root, path)
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
                         | getattr(os, "O_NONBLOCK", 0))
    try:
        _safe_path(root, path)
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(opened, path.stat()):
            raise AttachmentError("action_denied")
        return os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)
        raise


def _write(root: Path, path: Path, data: bytes) -> None:
    """Create immutable media bytes only after checking the opened file identity; a write that fails part way
    (a full disk) leaves nothing behind."""
    _safe_path(root, path)
    writing = False
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        _safe_path(root, path)
        if not os.path.samestat(os.fstat(descriptor), path.stat()):
            raise AttachmentError("action_denied")
        writing = True  # From here the file at *path* is the one just made.
        with os.fdopen(descriptor, "wb") as destination:
            descriptor = -1
            destination.write(data)
            destination.flush()
            os.fsync(destination.fileno())
    except BaseException:
        if writing:
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
        raise
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _numbered(name: str, taken: set[str]) -> str:
    """*name*, or the first of name-2, name-3, … (before its type) that isn't in *taken* (case-folded names)."""
    if name.casefold() not in taken:
        return name
    stem, suffix = os.path.splitext(name)
    if len(suffix.encode("utf-8")) > 40:  # Not a file type: number the whole name.
        stem, suffix = name, ""
    number = 2
    while True:
        tail, head = f"-{number}{suffix}", stem
        while len((head + tail).encode("utf-8")) > 240:
            head = head[:-1]
        if (head + tail).casefold() not in taken:
            return head + tail
        number += 1


_TEXT_TYPES = frozenset({"text/markdown", "text/plain"})


def _is_text(data: bytes) -> bool:
    try:
        decoded = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return "\x00" not in decoded


def register_attachment(conversation_id: str, name: str, data: bytes,
                        mime_type: str = "application/octet-stream", *, role: str = "", output_id: str = "",
                        version: int = 1, made_from: tuple[str, ...] | list[str] = (), text_type: str = "") -> dict:
    """Persist one bounded immutable file and its reference in thread media.

    *text_type* is Row-Bot's own word that a file it wrote is text ("text/markdown" or "text/plain"), so the
    app shows it as text; it holds only for bytes that are UTF-8 text, and never comes from a client.

    Each output in a chat has its own name: a file whose name another output holds is kept as name-2,
    name-3, … (the returned ``name`` says which), so five generated videos are five files a tool can name.

    A file a tool made has a *role* (``ROLES``) and is a *version* of an output (*output_id*, its own id
    when none is given), *made_from* the files it names. A new version of an output keeps its output's
    name: versions are told apart by their number, never by their names.
    """
    from row_bot import threads
    if not data or len(data) > MAX_ATTACHMENT_BYTES:
        raise AttachmentError("payload_too_large")
    if (not name or len(name.encode("utf-8")) > 240 or name in {".", ".."}
            or any(c in name for c in '/\\:\x00\r\n')):
        raise AttachmentError("invalid_command")
    _lineage(role, output_id or "file", version, made_from)  # Checked before anything is written.
    with _LOCK:
        _conversation(conversation_id)
        media_root = threads._MEDIA_DIR
        folder = media_root / conversation_id
        _safe_path(media_root, folder)
        folder.mkdir(parents=True, exist_ok=True)
        _safe_path(media_root, folder)
        # Under the lock, so two tools finishing at once in one chat never take the same name.
        # A deleted file that Undo can still bring back keeps its name too.
        from row_bot.chat_file_delete import held_names
        name = _numbered(name, {str(item["name"]).casefold()
                                for item in (*_named_files(conversation_id), *held_names(conversation_id))
                                if not output_id or item["output_id"] != output_id})
        attachment_id = str(uuid4())
        ref = f"{conversation_id}:{attachment_id}"
        filename = f"attachment_{attachment_id}.bin"
        metadata_name = f"attachment_{attachment_id}.json"
        # Active formats are always downloaded with attachment disposition;
        # content type is sniffed, never a client's authority claim.
        detected = (
            "image/png"
            if data.startswith(b"\x89PNG\r\n\x1a\n")
            else "image/jpeg"
            if data.startswith(b"\xff\xd8\xff")
            else "image/gif"
            if data.startswith((b"GIF87a", b"GIF89a"))
            else "video/mp4"
            if len(data) >= 12 and data[4:8] == b"ftyp"
            else "audio/wav"
            if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WAVE"
            else "audio/ogg"
            if data.startswith(b"OggS")
            else "audio/flac"
            if data.startswith(b"fLaC")
            else "audio/aac"
            if len(data) >= 2 and data[0] == 0xFF and data[1] & 0xF6 == 0xF0
            else "audio/mpeg"
            if data.startswith(b"ID3") or (len(data) >= 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0)
            else "application/pdf"
            if data.startswith(b"%PDF-")
            else text_type
            if text_type in _TEXT_TYPES and _is_text(data)
            else "application/octet-stream"
        )
        metadata = {"attachment_ref": ref, "name": name, "mime_type": detected,
                    "size_bytes": len(data), "revision": "1",
                    "sha256": hashlib.sha256(data).hexdigest(),
                    **_lineage(role, output_id or attachment_id, version, made_from)}
        _safe_path(media_root, folder / filename)
        _write(media_root, folder / filename, data)
        try:
            _conversation(conversation_id)
            _safe_path(media_root, folder / metadata_name)
            _write(media_root, folder / metadata_name, json.dumps(metadata).encode())
        except BaseException:  # Bytes with no record are a file nobody can find.
            with contextlib.suppress(OSError):
                (folder / filename).unlink(missing_ok=True)
            raise
        return {key: value for key, value in metadata.items() if key != "sha256"}


def list_conversation_files(conversation_id: str, *, limit: int = 200) -> list[dict]:
    """The conversation's files (name, type, size and reference), newest first, from their checked records.

    Each has its own name in the chat, the one tools find it by (see ``_named_files``).
    """
    return [{key: value for key, value in item.items() if key != "sha256"}
            for item in _named_files(conversation_id)[:limit]]


def output_versions(conversation_id: str, output_id: str) -> list[dict]:
    """The chat's files that are versions of one output, newest first, each with its ``version`` and ``sha256``."""
    return [item for item in _named_files(conversation_id) if item["output_id"] == output_id]


def file_with_digest(conversation_id: str, sha256: str) -> dict | None:
    """The chat's newest file whose bytes have this SHA-256 (name, type, size and reference), or None."""
    try:
        files = _named_files(conversation_id)
    except AttachmentError:  # No files yet.
        return None
    return next((item for item in files if item["sha256"] == sha256), None)


def _named_files(conversation_id: str) -> list[dict]:
    """All the conversation's files, newest first, each under a name no other output in the chat has (the
    versions of one output share its name).

    ``register_attachment`` gives every new output a free name. Files kept before that may share one (every
    generated video was "generated-video.mp4"): the newest keeps the name, so it still finds what it found
    before, and the older ones are told apart as name-2, name-3, … from newest to oldest. Their records stay
    as they are, and a file that never shared its name keeps it.
    """
    from row_bot import threads

    _conversation(conversation_id)
    root = _managed_root(threads._MEDIA_DIR)
    folder = root / conversation_id
    _safe_path(root, folder)
    if not folder.is_dir():
        return []
    candidates = []
    for path in folder.glob("attachment_*.json"):
        try:
            info = path.stat()
        except OSError:
            continue
        candidates.append((info.st_mtime_ns, path, (info.st_ino, info.st_size, info.st_mtime_ns)))
    candidates.sort(reverse=True)
    files: list[dict] = []
    for metadata in _listed_records(root, folder, [(path, signature) for _, path, signature in candidates]):
        files.append({**{key: metadata[key] for key in ("attachment_ref", "name", "mime_type", "size_bytes")},
                      "role": metadata.get("role", ""), "output_id": metadata.get("output_id", ""),
                      "version": metadata.get("version", 0), "sha256": metadata["sha256"]})
    taken = {str(item["name"]).casefold() for item in files}
    kept: dict[str, str] = {}
    for item in files:
        key = str(item["name"]).casefold()
        if key not in kept:
            kept[key] = item["output_id"]  # The newest with a name keeps it, and so do its output's versions.
            continue
        if item["output_id"] and item["output_id"] == kept[key]:
            continue
        item["name"] = _numbered(str(item["name"]), taken)
        taken.add(item["name"].casefold())
    return files


# What can be made again from a chat's files, kept in a folder beside them and deleted with the chat: the small
# pictures of its images and videos, and its index. In a folder of their own, so keeping one never looks like a
# file added to the chat (the media library reads a chat again when its folder changes).
CACHE_FOLDER = "cache"
_INDEX = "files.json"
# The index is written again once this many records aren't in it, so a file added costs one record's check, never
# an index, and a start opens at most about this many records.
INDEX_SLACK = 50
_Signature = tuple[int, int, int]


@dataclass
class _Listing:
    """A chat's checked records, each with its record file's identity, and how many the kept index lacks."""

    records: dict[str, tuple[_Signature, dict]]
    unsaved: int = 0


_LISTINGS: dict[str, _Listing] = {}
_LISTED_CHATS = 512


def _listed_records(root: Path, folder: Path, found: list[tuple[Path, _Signature]]) -> list[dict]:
    """The checked records of a chat's files, in order; a record is opened only when its file is new or changed.

    Records change only when a file's role does (``set_role``, which makes a new record file). What was checked is
    kept in memory, and in the chat's index for the next start: a chat with thousands of files is listed from one
    file. An index row counts only while its record file is the same one, and passes the record's own checks;
    reading a file always checks its record in full.
    """
    listing = _LISTINGS.get(str(folder))
    if listing is None:
        listing = _Listing(_read_index(root, folder))
        while len(_LISTINGS) >= _LISTED_CHATS:
            _LISTINGS.pop(next(iter(_LISTINGS)), None)
        _LISTINGS[str(folder)] = listing
    records: dict[str, tuple[_Signature, dict]] = {}
    for path, signature in found:
        try:
            attachment_id = str(UUID(path.stem.removeprefix("attachment_")))
            kept = listing.records.get(attachment_id)
            if kept is None or kept[0] != signature:
                kept = (signature, _metadata(root, folder, attachment_id, f"{folder.name}:{attachment_id}"))
                listing.unsaved += 1
        except (AttachmentError, ValueError):
            continue
        records[attachment_id] = kept
    listing.records = records
    if listing.unsaved > INDEX_SLACK and _write_index(root, folder, records):
        listing.unsaved = 0
    return [metadata for _, metadata in records.values()]


def _read_index(root: Path, folder: Path) -> dict[str, tuple[_Signature, dict]]:
    """The records the chat's index holds; none when there's no index, or it can't be read."""
    try:
        with _open(root, folder / CACHE_FOLDER / _INDEX) as source:
            rows = json.load(source)
        return {name: ((int(inode), int(size), int(changed)), metadata) for name, inode, size, changed, metadata in rows
                if _valid_record(metadata, f"{folder.name}:{name}")}
    except (OSError, ValueError, TypeError):
        return {}


def _write_index(root: Path, folder: Path, records: dict[str, tuple[_Signature, dict]]) -> bool:
    rows = [[name, *signature, metadata] for name, (signature, metadata) in records.items()]
    return _keep(root, folder, _INDEX, json.dumps(rows, separators=(",", ":")).encode())


def _keep(root: Path, folder: Path, name: str, data: bytes) -> bool:
    """Keep something that can be made again in the chat's cache folder; whether it is kept."""
    staged = folder / CACHE_FOLDER / f"{uuid4().hex}.part"
    try:
        _safe_path(root, staged.parent)
        staged.parent.mkdir(exist_ok=True)  # Never the chat's own folder: a chat deleted meanwhile stays deleted.
        _write(root, staged, data)
        os.replace(staged, _safe_path(root, staged.parent / name))
        return True
    except (OSError, AttachmentError):
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def _forget(root: Path, folder: Path, attachment_id: str) -> None:
    """Delete what was kept of a deleted file: its smaller pictures, its WebM copy, its size and its row in the
    index."""
    from row_bot.application import media_sizes
    media_sizes.forget(root, folder, attachment_id)
    for pattern in (f"{CACHE_FOLDER}/{attachment_id}.*", f"attachment_{attachment_id}.*.webm"):
        for copy in folder.glob(pattern):
            try:
                _safe_path(root, copy).unlink(missing_ok=True)
            except OSError:
                pass
    records = _read_index(root, folder)
    if records.pop(attachment_id, None) and not _write_index(root, folder, records):
        (folder / CACHE_FOLDER / _INDEX).unlink(missing_ok=True)


def read_native_selection(path: Path) -> tuple[str, bytes]:
    """Read one explicitly selected native file without following replacements.

    The path is supplied only by the trusted native host callback.  Renderer
    payloads never reach this helper.  Identity is checked before and after the
    bounded read so a chooser result cannot be swapped for a link, directory,
    device, or a different file while it is being admitted.
    """
    selected = Path(path).absolute()
    try:
        if selected.is_symlink() or (
            hasattr(selected, "is_junction") and selected.is_junction()
        ):
            raise AttachmentError("action_denied")
        before = selected.stat()
        if not stat.S_ISREG(before.st_mode) or not 1 <= before.st_size <= MAX_ATTACHMENT_BYTES:
            raise AttachmentError("payload_too_large")
        descriptor = os.open(
            selected,
            os.O_RDONLY
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0),
        )
        try:
            opened = os.fstat(descriptor)
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(opened, before):
                raise AttachmentError("action_denied")
            with os.fdopen(descriptor, "rb") as source:
                descriptor = -1
                data = source.read(MAX_ATTACHMENT_BYTES + 1)
            after = selected.stat()
            if (
                len(data) > MAX_ATTACHMENT_BYTES
                or not os.path.samestat(opened, after)
                or len(data) != opened.st_size
            ):
                raise AttachmentError("revision_conflict")
        finally:
            if descriptor >= 0:
                os.close(descriptor)
    except AttachmentError:
        raise
    except (OSError, ValueError):
        raise AttachmentError("resource_unavailable") from None
    return selected.name, data


def _valid_record(metadata: object, reference: str) -> bool:
    """Whether this is a whole record of the file *reference* names."""
    return (isinstance(metadata, dict)
            and _RECORD_KEYS <= set(metadata) and _valid_lineage(metadata)
            and metadata["attachment_ref"] == reference
            and type(metadata["size_bytes"]) is int
            and 1 <= metadata["size_bytes"] <= MAX_ATTACHMENT_BYTES
            and metadata["revision"] == "1"
            and isinstance(metadata["name"], str)
            and bool(metadata["name"]) and len(metadata["name"].encode("utf-8")) <= 240
            and metadata["name"] not in {".", ".."}
            and not any(c in metadata["name"] for c in '/\\:\x00\r\n')
            and isinstance(metadata["mime_type"], str)
            and metadata["mime_type"] in PUBLIC_MIME_TYPES
            and isinstance(metadata["sha256"], str)
            and bool(re.fullmatch(r"[a-f0-9]{64}", metadata["sha256"])))


def _metadata(root: Path, folder: Path, attachment_id: str, reference: str) -> dict:
    try:
        with _open(root, folder / f"attachment_{attachment_id}.json") as source:
            raw = source.read(8193)
        if len(raw) > 8192:
            raise ValueError()
        metadata = json.loads(raw)
        if not _valid_record(metadata, reference):
            raise ValueError()
        return metadata
    except (OSError, ValueError, TypeError):
        raise AttachmentError("not_found") from None


def _reference_parts(reference: str) -> tuple[str, str]:
    try:
        conversation_id, value = reference.rsplit(":", 1)
        return conversation_id, str(UUID(value))
    except (ValueError, AttributeError):
        raise AttachmentError("not_found") from None


def attachment_lineage(reference: str) -> dict:
    """A file's role and lineage (``role``, ``output_id``, ``version``, ``made_from``); empty when it has none."""
    from row_bot import threads
    conversation_id, attachment_id = _reference_parts(reference)
    with _LOCK:
        _conversation(conversation_id)
        metadata = _metadata(threads._MEDIA_DIR, threads._MEDIA_DIR / conversation_id, attachment_id, reference)
    return {key: metadata[key] for key in _LINEAGE_KEYS if key in metadata}


def set_role(reference: str, role: str, *, output_id: str = "", version: int = 0) -> dict:
    """Give a file of this chat a new role (a version the agent presents becomes ``final``); its new lineage.

    Its record is written again in place, its time kept, so the chat's files keep their order and names.
    """
    from row_bot import threads
    conversation_id, attachment_id = _reference_parts(reference)
    with _LOCK:
        _conversation(conversation_id)
        root = threads._MEDIA_DIR
        folder = root / conversation_id
        metadata = _metadata(root, folder, attachment_id, reference)
        lineage = _lineage(role, output_id or metadata.get("output_id") or attachment_id,
                           version or metadata.get("version") or 1, metadata.get("made_from") or ())
        record = {**{key: metadata[key] for key in _RECORD_KEYS}, **lineage}
        if record != metadata:
            _rewrite(root, folder, attachment_id, record)
        return lineage


def _rewrite(root: Path, folder: Path, attachment_id: str, record: dict) -> None:
    """Write a file's record again in place, its time kept."""
    path = folder / f"attachment_{attachment_id}.json"
    _safe_path(root, path)
    before = path.stat()
    staged = folder / f"attachment_{attachment_id}.{uuid4().hex}.part"
    _write(root, staged, json.dumps(record).encode())
    for attempt in range(5):  # On Windows a record open for reading refuses the replace for a moment.
        try:
            os.replace(staged, path)
            break
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))
        except OSError:
            break
    if staged.exists():
        staged.unlink(missing_ok=True)
        raise AttachmentError("resource_unavailable")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))


def keep_names(conversation_id: str) -> None:
    """Write down the names this chat's files are listed under, where a record says another: files saved before
    each had its own name are numbered from the newest, so one deleted would give its name to the next."""
    from row_bot import threads
    with _LOCK:
        listed = _named_files(conversation_id)
        root = _managed_root(threads._MEDIA_DIR)
        folder = root / conversation_id
        for item in listed:
            attachment_id = _reference_parts(item["attachment_ref"])[1]
            record = _metadata(root, folder, attachment_id, item["attachment_ref"])
            if record["name"] != item["name"]:
                _rewrite(root, folder, attachment_id, {**record, "name": item["name"]})


def remove_attachment(reference: str) -> bool:
    """Delete one file of a chat and its record (Row-Bot's clean-up of drafts it made); whether it went.

    The bytes go first, so a file is never left without its record. A file open elsewhere (on Windows,
    one being played) stays, record and all, for the next clean-up.
    """
    from row_bot import threads
    conversation_id, attachment_id = _reference_parts(reference)
    with _LOCK:
        _conversation(conversation_id)
        root = threads._MEDIA_DIR
        folder = root / conversation_id
        _metadata(root, folder, attachment_id, reference)
        for suffix in ("bin", "json"):
            path = folder / f"attachment_{attachment_id}.{suffix}"
            _safe_path(root, path)
            try:
                path.unlink(missing_ok=True)
            except OSError:
                return False
        _forget(root, folder, attachment_id)
        return True


def read_attachment(reference: str) -> tuple[dict, bytes]:
    """Authorize existence and validate the file at open, without exposing paths."""
    from row_bot import threads
    try:
        conversation_id, value = reference.rsplit(":", 1)
        attachment_id = str(UUID(value))
    except (ValueError, AttributeError):
        raise AttachmentError("not_found") from None
    with _LOCK:
        _conversation(conversation_id)
        root = threads._MEDIA_DIR
        folder = root / conversation_id
        metadata = _metadata(root, folder, attachment_id, reference)
        try:
            with _open(root, folder / f"attachment_{attachment_id}.bin") as source:
                data = source.read(MAX_ATTACHMENT_BYTES + 1)
        except (OSError, ValueError):
            raise AttachmentError("not_found") from None
        if (metadata.get("attachment_ref") != reference or len(data) > MAX_ATTACHMENT_BYTES
                or metadata.get("size_bytes") != len(data)
                or metadata.get("sha256") != hashlib.sha256(data).hexdigest()):
            raise AttachmentError("revision_conflict")
        return {k: metadata[k] for k in ("attachment_ref", "name", "mime_type", "size_bytes", "revision")}, data


# A file changed this recently may change again within its file system's time resolution: it's checked afresh.
_SETTLED_SECONDS = 2.0
# Each file's identity when its bytes were last found to be its record's (``_checked``), by its path and digest.
_CHECKED: dict[tuple[str, str], tuple[int, int, int, int]] = {}
_CHECKED_FILES = 4096
_CHECKS = tuple(threading.Lock() for _ in range(64))


def _identity(source: BinaryIO) -> tuple[int, int, int, int]:
    info = os.fstat(source.fileno())
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _checked(root: Path, path: Path, metadata: dict) -> tuple[int, int, int, int]:
    """The stored file's identity, once its bytes are its record's; ``revision_conflict`` when they aren't.

    A file is read whole for this once, not on every seek into it: its verdict holds while the file is the same
    one with the same size and modified time. Two readers of one file wait for one check; no other file waits.
    """
    key = (str(path), metadata["sha256"])
    try:
        with _open(root, path) as source:
            found = _identity(source)
            if _CHECKED.get(key) == found:
                return found
            if found[2] != metadata["size_bytes"]:
                raise AttachmentError("revision_conflict")
            with _CHECKS[hash(key) % len(_CHECKS)]:
                if _CHECKED.get(key) == found:
                    return found
                same = hashlib.file_digest(source, "sha256").hexdigest() == metadata["sha256"]
            if not same or _identity(source) != found:
                raise AttachmentError("revision_conflict")
    except OSError:
        raise AttachmentError("not_found") from None
    if abs(time.time() - found[3] / 1e9) > _SETTLED_SECONDS:
        if len(_CHECKED) >= _CHECKED_FILES:
            _CHECKED.clear()
        _CHECKED[key] = found
    return found


class StoredFile:
    """One of a chat's files, found to be what its record says, read in pieces and never whole.

    Nothing stays open between two pieces, so a file being shown or saved never stops its chat from being deleted
    (on Windows an open file can't be). Each piece comes from the very file that was checked: one changed since, or
    whose chat is being deleted, gives no more.
    """

    def __init__(self, root: Path, path: Path, conversation_id: str, metadata: dict,
                 identity: tuple[int, int, int, int]) -> None:
        self.metadata = {key: metadata[key] for key in ("attachment_ref", "name", "mime_type", "revision")}
        self.size = identity[2]
        self.tag = metadata["sha256"][:32]
        self.sha256 = metadata["sha256"]
        self._root, self._path, self._conversation, self._identity = root, path, conversation_id, identity
        self._allowed = time.monotonic()

    def read(self, offset: int, length: int) -> bytes:
        """The bytes there; fewer only at the file's end."""
        if time.monotonic() - self._allowed > 1:
            _conversation(self._conversation)
            self._allowed = time.monotonic()
        try:
            with _open(self._root, self._path) as source:
                if _identity(source) != self._identity:
                    raise AttachmentError("revision_conflict")
                source.seek(offset)
                return source.read(max(0, min(length, self.size - offset)))
        except OSError:
            raise AttachmentError("not_found") from None

    def local_path(self) -> Path:
        """Its own path, for a reader that opens files itself, once its bytes are checked again. Never shown."""
        _conversation(self._conversation)
        if _checked(self._root, self._path, {"sha256": self.sha256, "size_bytes": self.size}) != self._identity:
            raise AttachmentError("revision_conflict")
        return self._path

    def open(self) -> BinaryIO:
        """The file as a stream, for a decoder that seeks in it."""
        return io.BufferedReader(_Pieces(self), 1024 * 1024)


class _Pieces(io.RawIOBase):
    def __init__(self, file: StoredFile) -> None:
        self._file, self._at = file, 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        base = {os.SEEK_SET: 0, os.SEEK_CUR: self._at, os.SEEK_END: self._file.size}[whence]
        self._at = max(0, base + offset)
        return self._at

    def readinto(self, buffer: memoryview) -> int:
        data = self._file.read(self._at, len(buffer))
        buffer[:len(data)] = data
        self._at += len(data)
        return len(data)


def stored_file(reference: str) -> StoredFile:
    """A chat's file to show or save in pieces, under the checks ``read_attachment`` makes of it."""
    from row_bot import threads
    conversation_id, attachment_id = _reference_parts(reference)
    _conversation(conversation_id)
    root = threads._MEDIA_DIR
    folder = root / conversation_id
    metadata = _metadata(root, folder, attachment_id, reference)
    path = folder / f"attachment_{attachment_id}.bin"
    return StoredFile(root, path, conversation_id, metadata, _checked(root, path, metadata))


def inspect_attachment(reference: str) -> dict:
    """Bounded metadata/size preflight; full consumption still checks the hash."""
    from row_bot import threads
    try:
        conversation_id, value = reference.rsplit(":", 1)
        attachment_id = str(UUID(value))
    except (ValueError, AttributeError):
        raise AttachmentError("not_found") from None
    with _LOCK:
        _conversation(conversation_id)
        root = threads._MEDIA_DIR
        folder = root / conversation_id
        metadata = _metadata(root, folder, attachment_id, reference)
        try:
            with _open(root, folder / f"attachment_{attachment_id}.bin") as source:
                size = os.fstat(source.fileno()).st_size
            if metadata["size_bytes"] != size:
                raise AttachmentError("revision_conflict")
            return {k: metadata[k] for k in ("attachment_ref", "name", "mime_type", "size_bytes", "revision")}
        except OSError:
            raise AttachmentError("not_found") from None


def copy_attachment(reference: str, conversation_id: str) -> dict:
    """Copy one checked file into another conversation, under the same id (a fork's history names it).

    The copy's reference is ``conversation_id:<id>``: the other conversation reads its own copy, never this
    one's files, and deleting either conversation leaves the other's copy.
    """
    from row_bot import threads
    metadata, data = read_attachment(reference)
    attachment_id = reference.rsplit(":", 1)[1]
    copied = f"{conversation_id}:{attachment_id}"
    with _LOCK:
        _conversation(conversation_id)
        media_root = threads._MEDIA_DIR
        folder = media_root / conversation_id
        _safe_path(media_root, folder)
        folder.mkdir(parents=True, exist_ok=True)
        _safe_path(media_root, folder)
        if not (folder / f"attachment_{attachment_id}.json").exists():
            record = {**metadata, **attachment_lineage(reference), "attachment_ref": copied,
                      "sha256": hashlib.sha256(data).hexdigest()}
            _safe_path(media_root, folder / f"attachment_{attachment_id}.bin")
            _write(media_root, folder / f"attachment_{attachment_id}.bin", data)
            _safe_path(media_root, folder / f"attachment_{attachment_id}.json")
            _write(media_root, folder / f"attachment_{attachment_id}.json", json.dumps(record).encode())
    return inspect_attachment(copied)


THUMBNAIL_PIXELS = 160
THUMBNAIL_SOURCE_PIXELS = 64_000_000
# A chat's column is about 800 px wide, so this is sharp on a double-density screen too.
SCREEN_PIXELS = 1600
# A picture of no more than this, and no larger than the screen's, is shown as it is.
SCREEN_BYTES = 300 * 1024
# A decoded picture can take 256 MB, and a chat opened for the first time asks for many copies at once.
_DRAWING = threading.BoundedSemaphore(3)
VIDEO_THUMBNAIL_TYPES = frozenset({"video/mp4", "video/webm", "video/quicktime"})
# A generated video often opens on black, so its poster is the frame half a second in.
POSTER_SECONDS = 0.5


def _video_poster(data: BinaryIO):
    """The frame at POSTER_SECONDS (or the last before it), decoded in-process by PyAV."""
    import av

    try:
        with av.open(data, metadata_errors="ignore") as container:
            if not container.streams.video:
                raise AttachmentError("not_found")
            stream = container.streams.video[0]
            if stream.codec_context.width * stream.codec_context.height > THUMBNAIL_SOURCE_PIXELS:
                raise AttachmentError("payload_too_large")
            poster = None
            for frame in container.decode(stream):
                poster = frame
                if frame.time is None or frame.time >= POSTER_SECONDS:
                    break
            if poster is None:
                raise AttachmentError("not_found")
            return poster.to_image()
    except av.error.FFmpegError:
        raise AttachmentError("not_found") from None


def attachment_thumbnail(reference: str) -> tuple[bytes, str]:
    """A PNG of at most 160 px of an image attachment, or of a video's poster frame, and a tag for its content.

    The picture is decoded and drawn again upright, so no original bytes or
    metadata are served. Anything but a PNG, JPEG or common video attachment,
    or one that does not decode, is not_found; one over 64 megapixels is never
    decoded. A video's frame needs PyAV (the media extra); without it, not_found.

    Made once, then kept in the chat's cache folder under the file's digest, size and modified time, and deleted
    with the file: shown again, the file itself isn't read, and a file changed since is checked (and refused).
    """
    data, tag, _ = _kept_copy(reference, "png", VIDEO_THUMBNAIL_TYPES | {"image/png", "image/jpeg"}, _thumbnail,
                              lambda kept: kept.startswith(b"\x89PNG\r\n\x1a\n") and kept.endswith(b"IEND\xaeB`\x82"))
    return data, tag


def _kept_copy(reference: str, kind: str, types: frozenset[str], make: Callable[[StoredFile], bytes],
               whole: Callable[[bytes], bool]) -> tuple[bytes, str, str]:
    """A copy *make* draws of a file of one of these *types*, its tag, and the file's own type.

    It is made once, then read from the chat's cache folder (as *kind*) while it is *whole*.
    """
    from row_bot import threads
    conversation_id, attachment_id = _reference_parts(reference)
    _conversation(conversation_id)
    root = threads._MEDIA_DIR
    folder = root / conversation_id
    metadata = _metadata(root, folder, attachment_id, reference)
    if metadata["mime_type"] not in types:
        raise AttachmentError("not_found")
    try:
        info = _safe_path(root, folder / f"attachment_{attachment_id}.bin").stat()
    except OSError:
        raise AttachmentError("not_found") from None
    tag = f"{metadata['sha256'][:16]}.{info.st_size:x}-{info.st_mtime_ns:x}"
    name = f"{attachment_id}.{tag}.{kind}"
    try:
        with _open(root, folder / CACHE_FOLDER / name) as kept:
            data = kept.read()
        if whole(data):
            return data, tag, metadata["mime_type"]
    except (OSError, AttachmentError):
        pass
    with _DRAWING:
        data = make(stored_file(reference))
    for stale in folder.glob(f"{CACHE_FOLDER}/{attachment_id}.*.{kind}"):
        try:
            _safe_path(root, stale).unlink(missing_ok=True)
        except OSError:
            pass
    _keep(root, folder, name, data)
    return data, tag, metadata["mime_type"]


def _thumbnail(file: StoredFile) -> bytes:
    from PIL import Image, ImageOps
    try:
        with file.open() as data:
            if file.metadata["mime_type"] in VIDEO_THUMBNAIL_TYPES:
                image = _video_poster(data)
            else:
                with Image.open(data) as source:
                    if source.width * source.height > THUMBNAIL_SOURCE_PIXELS:
                        raise AttachmentError("payload_too_large")
                    # A JPEG decodes at a fraction of its size (no-op for a PNG).
                    source.draft(None, (THUMBNAIL_PIXELS * 2, THUMBNAIL_PIXELS * 2))
                    image = ImageOps.exif_transpose(source)
        image.thumbnail((THUMBNAIL_PIXELS, THUMBNAIL_PIXELS))
        output = io.BytesIO()
        image.convert("RGBA").save(output, format="PNG")
    except AttachmentError:
        raise
    except ImportError:  # No PyAV: the tile keeps its play mark.
        raise AttachmentError("not_found") from None
    except (OSError, ValueError, Image.DecompressionBombError):
        raise AttachmentError("not_found") from None
    return output.getvalue()


def attachment_display(reference: str) -> tuple[bytes | StoredFile, str, str]:
    """A picture attachment as a chat shows it, its type, and a tag for its content.

    It is a copy of at most 1,600 px, upright, as JPEG, or as WebP when it is see-through; kept as the small
    picture is. The file itself comes instead when a copy has nothing to give: a small file, an animation, or
    one that can't be drawn again as it looks. Anything but a PNG, JPEG or GIF is not_found.
    """
    data, tag, mime_type = _kept_copy(reference, "screen", frozenset({"image/png", "image/jpeg", "image/gif"}),
                                      _screen_copy, _whole_screen_copy)
    if not data:
        return stored_file(reference), mime_type, tag
    return data, "image/jpeg" if data.startswith(b"\xff\xd8\xff") else "image/webp", tag


def _whole_screen_copy(data: bytes) -> bool:
    return (not data or data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9")
            or data.startswith(b"RIFF") and int.from_bytes(data[4:8], "little") + 8 == len(data))


def _screen_copy(file: StoredFile) -> bytes:
    """The copy a chat shows of a picture; empty when the file itself is the better one to show."""
    from PIL import Image, ImageOps
    try:
        with file.open() as data, Image.open(data) as source:
            profile = source.info.get("icc_profile")
            if (file.metadata["mime_type"] == "image/gif"
                    or source.format == "PNG" and getattr(source, "is_animated", False)
                    or source.mode not in {"1", "L", "LA", "P", "PA", "RGB", "RGBA"}
                    or profile and source.mode in {"L", "LA"}  # A grey profile doesn't fit a colour copy.
                    or source.width * source.height > THUMBNAIL_SOURCE_PIXELS
                    or max(source.size) <= SCREEN_PIXELS and file.size <= SCREEN_BYTES):
                return b""
            source.draft(None, (SCREEN_PIXELS, SCREEN_PIXELS))
            image = ImageOps.exif_transpose(source)
            clear = image.has_transparency_data
            image = image.convert("RGBA" if clear else "RGB")
        if clear and image.getextrema()[3][0] == 255:  # Many pictures have an alpha channel and no use for it.
            image = image.convert("RGB")
        image.thumbnail((SCREEN_PIXELS, SCREEN_PIXELS))
        output = io.BytesIO()
        if image.mode == "RGB":  # Full colour detail: many are screenshots, with small coloured text.
            image.save(output, format="JPEG", quality=88, subsampling=0, icc_profile=profile)
        else:
            image.save(output, format="WEBP", quality=88, icc_profile=profile or b"")
    except AttachmentError:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return b""
    return output.getvalue() if output.tell() < file.size else b""


WEBM_SOURCE_TYPES = frozenset({"video/mp4", "video/quicktime"})
_WEBM_LOCKS: dict[str, threading.Lock] = {}


def attachment_webm(reference: str) -> StoredFile:
    """A WebM (VP9 and Opus) copy of a video attachment, for a player that can't play H.264 (G1).

    Made once, by PyAV, and kept next to the file under its content's hash, so a changed file gets a
    new copy; deleting the file deletes it. A WebM attachment is itself; anything but an MP4 or
    QuickTime video, or one that doesn't decode, is not_found; one over 64 megapixels a frame is
    never decoded. Without PyAV (the media extra), not_found; without room on the disk for the copy,
    attachment_storage_full, before anything is encoded.
    """
    from row_bot import disk_space, threads
    source = stored_file(reference)
    if source.metadata["mime_type"] == "video/webm":
        return source
    if source.metadata["mime_type"] not in WEBM_SOURCE_TYPES:
        raise AttachmentError("not_found")
    conversation_id, attachment_id = _reference_parts(reference)
    root = threads._MEDIA_DIR
    folder = root / conversation_id
    copy = _safe_path(root, folder / f"attachment_{attachment_id}.{source.tag[:16]}.webm")

    def kept() -> StoredFile:
        with _open(root, copy) as found:
            return StoredFile(root, copy, conversation_id, {**source.metadata, "mime_type": "video/webm",
                                                            "sha256": f"{source.tag[:28]}webm"}, _identity(found))

    with _LOCK:
        lock = _WEBM_LOCKS.setdefault(reference, threading.Lock())
    with lock:  # One encode at a time per file; a second request waits for it, then reads the copy.
        try:
            return kept()
        except OSError:
            pass
        part = None
        try:
            # A copy is about the size of the file, and is there twice while it is put in place.
            disk_space.require(folder, source.size * 2)
            with tempfile.TemporaryFile(dir=folder) as encoded:
                with source.open() as data:
                    _webm(data, encoded)
                for stale in folder.glob(f"attachment_{attachment_id}.*.webm"):
                    try:
                        _safe_path(root, stale).unlink(missing_ok=True)
                    except OSError:
                        pass
                encoded.seek(0)
                with tempfile.NamedTemporaryFile(dir=folder, suffix=".part", delete=False) as part:
                    shutil.copyfileobj(encoded, part, 1024 * 1024)
            os.replace(part.name, copy)
            return kept()
        except ImportError:
            raise AttachmentError("not_found") from None
        except disk_space.NotEnoughSpace:
            raise AttachmentError("attachment_storage_full") from None
        except OSError as error:
            if part is not None:
                Path(part.name).unlink(missing_ok=True)
            raise AttachmentError("attachment_storage_full" if disk_space.disk_full(error)
                                  else "resource_unavailable") from None


def _webm(data: BinaryIO, output: BinaryIO) -> None:
    """VP9 video (and Opus sound, if any) of an MP4 or QuickTime video, encoded in-process by PyAV."""
    import av
    from fractions import Fraction

    try:
        with av.open(data, metadata_errors="ignore") as source:
            if not source.streams.video:
                raise AttachmentError("not_found")
            video = source.streams.video[0]
            width, height = video.codec_context.width, video.codec_context.height
            if not width or not height or width * height > THUMBNAIL_SOURCE_PIXELS:
                raise AttachmentError("not_found" if not width or not height else "payload_too_large")
            sound = source.streams.audio[0] if source.streams.audio else None
            with av.open(output, mode="w", format="webm") as target:
                picture = target.add_stream("libvpx-vp9", rate=video.average_rate or 30)
                picture.width, picture.height, picture.pix_fmt = width - width % 2, height - height % 2, "yuv420p"
                picture.time_base = Fraction(1, 1000)
                # Real-time speed: a copy for playback, made while the person waits.
                picture.options = {"crf": "33", "b:v": "0", "deadline": "realtime", "cpu-used": "8",
                                   "row-mt": "1"}
                voice = None
                if sound is not None:
                    voice = target.add_stream("libopus", rate=48000)
                    voice.layout = "stereo"
                    resample = av.AudioResampler(format="flt", layout="stereo", rate=48000)
                for frame in source.decode(*(stream for stream in (video, sound) if stream is not None)):
                    if isinstance(frame, av.VideoFrame):
                        shown = frame.reformat(width=picture.width, height=picture.height, format="yuv420p")
                        shown.pts = round((frame.time or 0) * 1000)
                        shown.time_base = picture.time_base
                        target.mux(picture.encode(shown))
                    elif voice is not None:
                        frame.pts = None
                        for heard in resample.resample(frame):
                            target.mux(voice.encode(heard))
                target.mux(picture.encode(None))
                if voice is not None:
                    for heard in resample.resample(None):
                        target.mux(voice.encode(heard))
                    target.mux(voice.encode(None))
    except av.error.FFmpegError:
        raise AttachmentError("not_found") from None


@dataclass
class _Upload:
    id: str
    session_id: str
    conversation_id: str
    batch_id: str
    name: str
    size: int
    digest: str
    source: BinaryIO
    expires: float
    chunks: dict[int, str] = field(default_factory=dict)
    received: int = 0


class AttachmentUploads:
    """Ephemeral staging in the media owner's root, never a second durable store.

    TemporaryFile owns unlink-on-close/process-exit cleanup. Restart deliberately
    loses the upload IDs; committed references remain in the existing media owner.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._lock = threading.RLock()
        # Routes count transfers in and out on the event loop, while a worker may
        # hold _lock across a commit that checks the session on that same loop:
        # sharing _lock deadlocked them until the check's 5-second timeout (503).
        self._transfer_lock = threading.Lock()
        self._uploads: dict[str, _Upload] = {}
        self._inflight: dict[str, int] = {}

    def _prune(self) -> None:
        for identifier, upload in tuple(self._uploads.items()):
            if upload.expires <= self.clock():
                upload.source.close()
                del self._uploads[identifier]

    def _get(self, session_id: str, upload_id: str) -> _Upload:
        self._prune()
        upload = self._uploads.get(upload_id)
        if upload is None:
            raise AttachmentError("upload_expired")
        if upload.session_id != session_id:
            raise AttachmentError("not_found")
        _conversation(upload.conversation_id)
        return upload

    def _view(self, upload: _Upload) -> dict:
        return {"upload_id": upload.id, "size_bytes": upload.size,
                "received_bytes": upload.received, "chunk_bytes": UPLOAD_CHUNK_BYTES,
                "expires_in_seconds": max(0, int(upload.expires - self.clock()))}

    def create(self, session_id: str, *, conversation_id: str, batch_id: str,
               name: str, size_bytes: int, sha256: str) -> dict:
        from row_bot import threads
        with self._lock:
            self._prune()
            _conversation(conversation_id)
            if (not 1 <= size_bytes <= MAX_ATTACHMENT_BYTES or not re.fullmatch(r"[a-f0-9]{64}", sha256)
                    or not name or len(name.encode()) > 240 or any(c in name for c in '/\\:\x00\r\n')):
                raise AttachmentError("invalid_command")
            batch_size = sum(u.size for u in self._uploads.values()
                             if u.session_id == session_id and u.batch_id == batch_id)
            if batch_size + size_bytes > UPLOAD_BATCH_BYTES:
                raise AttachmentError("payload_too_large")
            # Bounded reservations stop unfilled uploads exhausting local storage.
            if len(self._uploads) >= 128 or sum(u.size for u in self._uploads.values()) + size_bytes > 1024 ** 3:
                raise AttachmentError("rate_limited")
            folder = threads._MEDIA_DIR / conversation_id
            _safe_path(threads._MEDIA_DIR, folder)
            folder.mkdir(parents=True, exist_ok=True)
            _safe_path(threads._MEDIA_DIR, folder)
            source = tempfile.TemporaryFile(mode="w+b", dir=folder, prefix="upload_")
            upload = _Upload(str(uuid4()), session_id, conversation_id, batch_id, name,
                             size_bytes, sha256, source, self.clock() + UPLOAD_TTL_SECONDS)
            self._uploads[upload.id] = upload
            return self._view(upload)

    def status(self, session_id: str, upload_id: str) -> dict:
        with self._lock:
            return self._view(self._get(session_id, upload_id))

    def expire(self) -> None:
        with self._lock:
            self._prune()

    def enter_chunk(self, session_id: str, upload_id: str) -> None:
        with self._lock:
            self._get(session_id, upload_id)
            self.enter_transfer(session_id)

    def enter_transfer(self, session_id: str) -> None:
        with self._transfer_lock:
            if self._inflight.get(session_id, 0) >= 4 or sum(self._inflight.values()) >= 32:
                raise AttachmentError("rate_limited")
            self._inflight[session_id] = self._inflight.get(session_id, 0) + 1

    def leave_chunk(self, session_id: str) -> None:
        with self._transfer_lock:
            count = self._inflight.get(session_id, 0) - 1
            if count > 0:
                self._inflight[session_id] = count
            else:
                self._inflight.pop(session_id, None)

    def write(self, session_id: str, upload_id: str, offset: int, data: bytes) -> dict:
        with self._lock:
            upload = self._get(session_id, upload_id)
            if (offset < 0 or offset % UPLOAD_CHUNK_BYTES or offset >= upload.size
                    or len(data) != min(UPLOAD_CHUNK_BYTES, upload.size - offset)):
                raise AttachmentError("invalid_command")
            digest = hashlib.sha256(data).hexdigest()
            old = upload.chunks.get(offset)
            if old is not None and old != digest:
                raise AttachmentError("revision_conflict")
            if old is None:
                upload.source.seek(offset)
                upload.source.write(data)
                upload.chunks[offset] = digest
                upload.received += len(data)
            upload.expires = self.clock() + UPLOAD_TTL_SECONDS
            return self._view(upload)

    def complete(self, session_id: str, upload_id: str, commit: Callable[..., dict]) -> dict:
        with self._lock:
            upload = self._get(session_id, upload_id)
            if upload.received != upload.size:
                raise AttachmentError("upload_incomplete")
            upload.source.seek(0)
            data = upload.source.read(MAX_ATTACHMENT_BYTES + 1)
            if len(data) != upload.size or hashlib.sha256(data).hexdigest() != upload.digest:
                raise AttachmentError("revision_conflict")
            result = commit(conversation_id=upload.conversation_id, name=upload.name,
                            data=data, mime_type="application/octet-stream")
            # Retain immutable staging until TTL for safe response-loss retries.
            upload.expires = self.clock() + UPLOAD_TTL_SECONDS
            return result

    def read_staged(self, session_id: str, upload_id: str, *, conversation_id: str,
                    name: str, validate: Callable[[], None]) -> bytes:
        """Read exact scoped staging for a different canonical resource owner.

        The existing TTL owns cleanup; reading never creates an attachment or
        chooses an asset destination. The consumer must check size and digest.
        """
        with self._lock:
            validate()
            upload = self._get(session_id, upload_id)
            if upload.conversation_id != conversation_id or upload.name != name:
                raise AttachmentError("not_found")
            if upload.received != upload.size:
                raise AttachmentError("upload_incomplete")
            upload.source.seek(0)
            data = upload.source.read(MAX_ATTACHMENT_BYTES + 1)
            if len(data) != upload.size or hashlib.sha256(data).hexdigest() != upload.digest:
                raise AttachmentError("revision_conflict")
            validate()
            return data

    def cancel(self, session_id: str, upload_id: str) -> None:
        with self._lock:
            upload = self._get(session_id, upload_id)
            upload.source.close()
            del self._uploads[upload.id]

    def close(self) -> None:
        with self._lock:
            for upload in self._uploads.values():
                upload.source.close()
            self._uploads.clear()
            with self._transfer_lock:
                self._inflight.clear()
