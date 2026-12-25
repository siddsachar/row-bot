"""Transactional, per-document vector shards with legacy-read compatibility."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import os
import pathlib
import pickletools
import re
import threading
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import numpy as np
from langchain_core.documents import Document

from row_bot import file_replace
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.document_jobs import INDEX_SEGMENT_CHUNKS
from row_bot.flat_vector_storage import (
    MAX_VECTOR_BYTES,
    FlatVectors,
    decode_flat_vectors,
    nearest,
    read_at_most,
    write_flat_vectors,
)
from row_bot.embedding_config import (
    active_embedding_metadata,
    get_embedding_config,
    index_metadata_matches,
)

if TYPE_CHECKING:
    from row_bot.document_keywords import Keywords

logger = logging.getLogger(__name__)

DATA_DIR = get_row_bot_data_dir()
DOCUMENT_INDEX_DIR = DATA_DIR / "document_index"
LEGACY_VECTOR_STORE_DIR = DATA_DIR / "vector_store"
CORPUS_MANIFEST_NAME = "manifest.json"
DOCUMENTS_DIR_NAME = "documents"
MANIFEST_VERSION = 1
_manifest_lock = threading.RLock()
_METADATA_LIMIT = 32 * 1024 * 1024
_VECTOR_LIMIT = MAX_VECTOR_BYTES
_VALUE_LIMIT = 1_000_000


def _bounded_file(directory: pathlib.Path, name: str, limit: int) -> bytes:
    path = directory / name
    resolved = path.resolve(strict=True)
    if resolved.parent != directory.resolve():
        raise ValueError("Index file escapes its managed directory")
    with resolved.open("rb") as handle:
        value = read_at_most(handle, limit)
    if len(value) > limit:
        raise ValueError("Index file exceeds the safe read budget; rebuild required")
    return value


def _plain_metadata(value: Any) -> Any:
    """Copy only bounded JSON values, rejecting cycles and expansion bombs."""
    remaining = _VALUE_LIMIT

    def visit(item: Any, depth: int) -> Any:
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > 32:
            raise ValueError("Index metadata exceeds the safe structure budget")
        if item is None or type(item) in (str, bool, int):
            return item
        if type(item) is float and math.isfinite(item):
            return item
        if type(item) in (list, tuple):
            return [visit(child, depth + 1) for child in item]
        if type(item) is dict and all(type(key) is str for key in item):
            return {key: visit(child, depth + 1) for key, child in item.items()}
        raise ValueError("Unsupported document metadata; rebuild required")

    return visit(value, 0)


@dataclass
class _LegacyType:
    name: str


@dataclass
class _LegacyRecord:
    """Inert historical record; never instantiate the class named by a pickle."""

    name: str
    state: dict[str, Any] | None = None


def _legacy_metadata(data: bytes) -> tuple[dict[str, Any], dict[int, str]]:
    """Decode only the historical LangChain docstore data grammar, without unpickling.

    GLOBAL names are checked literals and NEWOBJ/BUILD become inert records.
    No import, callable, reducer, extension, persistent ID or state hook runs.
    Unsupported historical objects stay on disk for an explicit source rebuild.
    """
    stack: list[Any] = []
    memo: dict[int, Any] = {}
    marker = object()
    allowed_types = {
        ("langchain_community.docstore.in_memory", "InMemoryDocstore"),
        ("langchain.docstore.in_memory", "InMemoryDocstore"),
        ("langchain_core.documents.base", "Document"),
        ("langchain.schema.document", "Document"),
    }

    def marked() -> list[Any]:
        position = next(i for i in range(len(stack) - 1, -1, -1) if stack[i] is marker)
        values = stack[position + 1:]
        del stack[position:]
        return values

    for count, (opcode, argument, position) in enumerate(pickletools.genops(data)):
        if count > _VALUE_LIMIT or len(stack) > _VALUE_LIMIT or len(memo) > _VALUE_LIMIT:
            raise ValueError("Legacy metadata exceeds safe decode budget")
        name = opcode.name
        if name in {"PROTO", "FRAME"}:
            continue
        if name == "MARK":
            stack.append(marker)
        elif name in {"NONE", "NEWTRUE", "NEWFALSE"}:
            stack.append({"NONE": None, "NEWTRUE": True, "NEWFALSE": False}[name])
        elif name in {"SHORT_BINUNICODE", "BINUNICODE", "BINUNICODE8", "UNICODE",
                      "BININT", "BININT1", "BININT2", "LONG1", "LONG4", "BINFLOAT"}:
            stack.append(argument)
        elif name in {"EMPTY_DICT", "EMPTY_LIST", "EMPTY_TUPLE", "EMPTY_SET"}:
            stack.append({"EMPTY_DICT": dict, "EMPTY_LIST": list,
                          "EMPTY_TUPLE": tuple, "EMPTY_SET": set}[name]())
        elif name in {"MEMOIZE", "BINPUT", "LONG_BINPUT"}:
            memo[len(memo) if name == "MEMOIZE" else argument] = stack[-1]
        elif name in {"BINGET", "LONG_BINGET"}:
            stack.append(memo[argument])
        elif name in {"STACK_GLOBAL", "GLOBAL"}:
            if name == "STACK_GLOBAL":
                class_name = stack.pop()
                module = stack.pop()
            else:
                module, class_name = argument.split(" ")
            if type(module) is not str or type(class_name) is not str or (module, class_name) not in allowed_types:
                raise ValueError("Unsupported legacy metadata type; rebuild required")
            stack.append(_LegacyType(class_name))
        elif name == "NEWOBJ":
            arguments, kind = stack.pop(), stack.pop()
            if type(kind) is not _LegacyType or arguments != ():
                raise ValueError("Invalid legacy metadata construction")
            stack.append(_LegacyRecord(kind.name))
        elif name == "BUILD":
            state = stack.pop()
            record = stack[-1]
            if type(record) is not _LegacyRecord or record.state is not None or type(state) is not dict:
                raise ValueError("Invalid legacy metadata state")
            record.state = state
        elif name in {"TUPLE", "TUPLE1", "TUPLE2", "TUPLE3"}:
            if name == "TUPLE":
                values = marked()
            else:
                length = int(name[-1])
                values = stack[-length:]
                del stack[-length:]
            stack.append(tuple(values))
        elif name in {"SETITEM", "SETITEMS"}:
            values = marked() if name == "SETITEMS" else [stack.pop(), stack.pop()][::-1]
            if type(stack[-1]) is not dict or len(values) % 2 or any(type(key) not in (str, int) for key in values[::2]):
                raise ValueError("Invalid legacy metadata mapping")
            if any(type(key) is int and not 0 <= key < _VALUE_LIMIT for key in values[::2]):
                raise ValueError("Legacy vector index key exceeds safe decode budget")
            stack[-1].update(zip(values[::2], values[1::2]))
        elif name in {"APPEND", "APPENDS", "ADDITEMS"}:
            values = marked() if name != "APPEND" else [stack.pop()]
            if name == "ADDITEMS" and type(stack[-1]) is set:
                if any(type(value) is not str for value in values):
                    raise ValueError("Invalid legacy document field names")
                stack[-1].update(values)
            elif name != "ADDITEMS" and type(stack[-1]) is list:
                stack[-1].extend(values)
            else:
                raise ValueError("Invalid legacy metadata collection")
        elif name == "STOP":
            if len(stack) != 1 or position != len(data) - 1:
                raise ValueError("Invalid legacy metadata termination")
            break
        else:
            raise ValueError(f"Unsupported legacy metadata opcode {name}; rebuild required")
    value = stack[0]
    if type(value) is not tuple or len(value) != 2:
        raise ValueError("Invalid legacy index metadata")
    docstore, mapping = value
    if type(docstore) is not _LegacyRecord or docstore.name != "InMemoryDocstore":
        raise ValueError("Invalid legacy docstore")
    if type(docstore.state) is not dict or set(docstore.state) != {"_dict"}:
        raise ValueError("Invalid legacy docstore state")
    rows = docstore.state["_dict"]
    if type(rows) is not dict or type(mapping) is not dict:
        raise ValueError("Invalid legacy document mapping")
    documents = {}
    for identifier, record in rows.items():
        if type(record) is not _LegacyRecord or record.name != "Document" or not record.state:
            raise ValueError("Invalid legacy document")
        document = record.state.get("__dict__")
        if type(document) is not dict:
            raise ValueError("Invalid legacy document state")
        documents[identifier] = {
            "id": document.get("id"),
            "page_content": document.get("page_content"),
            "metadata": document.get("metadata", {}),
        }
    return _plain_metadata(documents), mapping


@dataclass(frozen=True)
class _Segment:
    """One segment in memory: its vectors and, for each row, its chunk. A search only reads it."""

    found: FlatVectors
    chunks: list[Document]

    def search(self, query_vector: list[float], k: int) -> list[tuple[Document, float]]:
        query = np.asarray(query_vector, dtype=np.float32)
        return [(self.chunks[row], score) for row, score in nearest(self.found, query, k)]


def _load_safe_segment(
    directory: pathlib.Path,
    *,
    expected_dimension: int | None = None,
    expected_count: int | None = None,
) -> _Segment:
    """Load validated flat numeric vectors and JSON or inert legacy metadata."""
    if (directory / "index.json").exists():
        payload = json.loads(_bounded_file(directory, "index.json", _METADATA_LIMIT))
        if type(payload) is not dict or payload.get("version") != 1:
            raise ValueError("Unsupported index metadata version; rebuild required")
        documents = payload.get("documents")
        identifiers = payload.get("index_to_docstore_id")
        if type(identifiers) is not list:
            raise ValueError("Invalid index document mapping")
        mapping = dict(enumerate(identifiers))
        vector_digest = payload.get("vector_sha256")
        if type(vector_digest) is not str or len(vector_digest) != 64:
            raise ValueError("Missing vector publication digest; rebuild required")
    else:
        documents, mapping = _legacy_metadata(_bounded_file(directory, "index.pkl", _METADATA_LIMIT))
        vector_digest = None

    data = _bounded_file(directory, "index.faiss", _VECTOR_LIMIT)
    if vector_digest is not None and hashlib.sha256(data).hexdigest() != vector_digest:
        raise ValueError("Vector file and metadata generation disagree; rebuild required")
    decoded = decode_flat_vectors(data, expected_dimension=expected_dimension,
                                  expected_count=expected_count)
    total = decoded.count
    if type(documents) is not dict or len(documents) != total or len(mapping) != total:
        raise ValueError("Vector and document counts disagree; rebuild required")
    if any(type(key) is not int or key < 0 or key >= total for key in mapping):
        raise ValueError("Invalid vector to document mapping")
    if any(type(identifier) is not str for identifier in mapping.values()) or set(mapping.values()) != set(documents):
        raise ValueError("Vector and document identities disagree; rebuild required")
    rows = {}
    for identifier, document in documents.items():
        if type(document) is not dict or type(document.get("page_content")) is not str:
            raise ValueError("Invalid indexed document text")
        metadata = _plain_metadata(document.get("metadata", {}))
        if type(metadata) is not dict or document.get("id") is not None and type(document["id"]) is not str:
            raise ValueError("Invalid indexed document metadata")
        rows[identifier] = Document(page_content=document["page_content"], metadata=metadata, id=document.get("id"))
    return _Segment(decoded, [rows[mapping[row]] for row in range(total)])


def _save_safe_segment(chunks: list[Document], vectors: Any, directory: pathlib.Path) -> None:
    """Write the chunks as JSON beside the flat vector file, then read both back."""
    identifiers = [chunk.id or str(uuid4()) for chunk in chunks]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("Two chunks of a document have the same ID")
    rows = {
        identifier: {"id": identifier, "page_content": chunk.page_content, "metadata": _plain_metadata(chunk.metadata)}
        for identifier, chunk in zip(identifiers, chunks, strict=True)
    }
    directory.mkdir(parents=True, exist_ok=False)
    write_flat_vectors(directory / "index.faiss", vectors, "l2")
    vector_data = _bounded_file(directory, "index.faiss", _VECTOR_LIMIT)
    payload = {
        "version": 1,
        "documents": rows,
        "index_to_docstore_id": identifiers,
        "vector_sha256": hashlib.sha256(vector_data).hexdigest(),
    }
    if len(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")) + 1 > _METADATA_LIMIT:
        raise ValueError("Index metadata exceeds safe publication budget")
    _atomic_write_json(directory / "index.json", payload)
    _load_safe_segment(directory, expected_dimension=vectors.shape[1], expected_count=len(chunks))


def _empty_manifest() -> dict[str, Any]:
    return {"version": MANIFEST_VERSION, "documents": []}


def _read_json(path: pathlib.Path, default: Any) -> Any:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value
    except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError):
        return default


def _atomic_write_json(
    path: pathlib.Path,
    value: Any,
    *,
    replace: Callable[[str | os.PathLike[str], str | os.PathLike[str]], None] = file_replace.replace,
    validate: Callable[[], None] | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    if validate is not None:
        validate()
    try:
        replace(temp, path)
    except Exception:
        with contextlib.suppress(FileNotFoundError):
            temp.unlink()
        raise


def read_corpus_manifest(index_root: pathlib.Path = DOCUMENT_INDEX_DIR) -> dict[str, Any]:
    manifest = _read_json(index_root / CORPUS_MANIFEST_NAME, _empty_manifest())
    if not isinstance(manifest, dict) or not isinstance(manifest.get("documents"), list):
        return _empty_manifest()
    return manifest


def initialize_index(index_root: pathlib.Path = DOCUMENT_INDEX_DIR) -> None:
    (index_root / DOCUMENTS_DIR_NAME).mkdir(parents=True, exist_ok=True)
    manifest_path = index_root / CORPUS_MANIFEST_NAME
    if not manifest_path.exists():
        _atomic_write_json(manifest_path, _empty_manifest())


def _document_directory(index_root: pathlib.Path, entry: dict[str, Any]) -> pathlib.Path:
    """Resolve one immutable corpus snapshot, including pre-generation indexes."""
    if not isinstance(entry, dict):
        raise ValueError("Invalid document index entry")
    document_id = str(entry.get("document_id") or "")
    generation = entry.get("generation")
    components = [document_id] if generation is None else [document_id, generation]
    if any(
        not isinstance(part, str)
        or not part
        or part in {".", ".."}
        or any(character in part for character in '/\\:')
        for part in components
    ):
        raise ValueError("Invalid document index identity")
    owner = index_root / DOCUMENTS_DIR_NAME
    directory = owner.joinpath(*components)
    if owner.resolve() not in directory.resolve().parents:
        raise ValueError("Document index directory escapes its owner")
    return directory


def _safe_remove_tree(path: pathlib.Path, owner: pathlib.Path) -> None:
    resolved = path.resolve()
    resolved_owner = owner.resolve()
    if resolved == resolved_owner or resolved_owner not in resolved.parents:
        raise ValueError(f"Refusing cleanup outside {resolved_owner}")
    if resolved.exists():
        file_replace.remove_tree(resolved)


def _segment_parts(
    batches: Iterable[list[Document]],
    *,
    segment_chunks: int,
) -> Iterator[tuple[list[Document], bool]]:
    """Yield pieces plus a flag indicating that a segment is full."""
    count = 0
    for batch in batches:
        offset = 0
        while offset < len(batch):
            room = segment_chunks - count
            part = batch[offset : offset + room]
            offset += len(part)
            count += len(part)
            full = count >= segment_chunks
            yield part, full
            if full:
                count = 0


def build_unpublished_document(
    *,
    document_id: str,
    original_name: str,
    stored_name: str,
    content_sha256: str,
    chunks: Iterable[Document],
    work_document_dir: pathlib.Path,
    embedding: Any,
    check_cancelled: Callable[[], None] | None = None,
    progress: Callable[[int], None] | None = None,
    embedding_metadata: dict[str, Any] | None = None,
    segment_chunks: int = INDEX_SEGMENT_CHUNKS,
) -> dict[str, Any]:
    """Build fixed-size segments under an unpublished work directory."""
    from row_bot.documents import iter_chunk_batches

    if work_document_dir.exists():
        _safe_remove_tree(work_document_dir, work_document_dir.parent)
    work_document_dir.mkdir(parents=True, exist_ok=False)

    segment_number = 0
    total_chunks = 0
    waiting: list[Document] = []
    vectors: list[np.ndarray] = []
    segments: list[dict[str, Any]] = []

    def save_segment() -> None:
        nonlocal segment_number
        if not waiting:
            return
        if check_cancelled:
            check_cancelled()
        name = f"segment-{segment_number:04d}"
        segment_path = work_document_dir / name
        _save_safe_segment(waiting, np.concatenate(vectors), segment_path)
        segments.append({"name": name, "chunk_count": len(waiting)})
        segment_number += 1
        waiting.clear()
        vectors.clear()

    try:
        batches = iter_chunk_batches(chunks)
        for part, segment_full in _segment_parts(batches, segment_chunks=segment_chunks):
            if check_cancelled:
                check_cancelled()
            if not part:
                continue
            embedded = np.asarray(embedding.embed_documents([chunk.page_content for chunk in part]), dtype=np.float32)
            if embedded.ndim != 2 or len(embedded) != len(part):
                raise ValueError("The search model didn't return one vector for each part of the document")
            waiting.extend(part)
            vectors.append(embedded)
            total_chunks += len(part)
            if progress:
                progress(total_chunks)
            if segment_full:
                save_segment()
        save_segment()
        if not total_chunks:
            raise ValueError("No valid text content found in the document.")
        manifest = {
            "version": MANIFEST_VERSION,
            "document_id": document_id,
            "original_name": original_name,
            "stored_name": stored_name,
            "content_sha256": content_sha256,
            "embedding": embedding_metadata or active_embedding_metadata(),
            "created_at": datetime.now(UTC).isoformat(),
            "chunk_count": total_chunks,
            "segment_count": len(segments),
            "segments": segments,
            "complete": True,
        }
        _atomic_write_json(work_document_dir / "manifest.json", manifest)
        return manifest
    except Exception:
        _safe_remove_tree(work_document_dir, work_document_dir.parent)
        raise


def publish_document(
    work_document_dir: pathlib.Path,
    document_manifest: dict[str, Any],
    *,
    index_root: pathlib.Path = DOCUMENT_INDEX_DIR,
    replace: Callable[[str | os.PathLike[str], str | os.PathLike[str]], None] = file_replace.replace,
    validate: Callable[[], None] | None = None,
) -> None:
    """Expose a complete immutable generation with one corpus manifest commit.

    Previously published generations stay in place for readers holding an older
    corpus snapshot and for recovery. Their eventual retirement belongs to the
    document deletion/reset owner, not the publication critical section.
    """
    with _manifest_lock:
        if validate is not None:
            validate()
        initialize_index(index_root)
        document_id = str(document_manifest["document_id"])
        generation = f"generation-{uuid4().hex}"
        generation_dir = _document_directory(
            index_root, {"document_id": document_id, "generation": generation}
        )
        generation_dir.parent.mkdir(parents=True, exist_ok=True)
        if validate is not None:
            validate()
        file_replace.replace(work_document_dir, generation_dir)

        manifest_path = index_root / CORPUS_MANIFEST_NAME
        corpus = read_corpus_manifest(index_root)
        entries = [
            entry
            for entry in corpus["documents"]
            if str(entry.get("document_id")) != document_id
        ]
        entries.append(
            {
                "document_id": document_id,
                "generation": generation,
                "original_name": document_manifest["original_name"],
                "stored_name": document_manifest["stored_name"],
                "content_sha256": document_manifest["content_sha256"],
                "created_at": document_manifest["created_at"],
            }
        )
        entries.sort(key=lambda item: (str(item.get("created_at", "")), str(item["document_id"])))
        _atomic_write_json(
            manifest_path,
            {"version": MANIFEST_VERSION, "documents": entries},
            replace=replace,
            **({"validate": validate} if validate is not None else {}),
        )


def published_chunks(entry: dict[str, Any], *, index_root: pathlib.Path) -> Iterator[Document]:
    """A published document's chunks in order, to index it again when no copy of its file is left.

    Raises unless its manifest says it is complete and every segment it counts is there and whole.
    """
    directory = _document_directory(index_root, entry)
    manifest = _read_json(directory / "manifest.json", None)
    segments = manifest.get("segments") if isinstance(manifest, dict) else None
    if (not isinstance(segments, list) or not segments or any(not isinstance(item, dict) for item in segments)
            or manifest.get("complete") is not True or manifest.get("document_id") != entry.get("document_id")
            or manifest.get("segment_count") != len(segments)
            or any(type(item.get("chunk_count")) is not int for item in segments)
            or manifest.get("chunk_count") != sum(item["chunk_count"] for item in segments)):
        raise ValueError("The document's published index is incomplete")
    for item in segments:
        name = str(item.get("name") or "")
        if not name or name in {".", ".."} or any(character in name for character in '/\\:'):
            raise ValueError("Invalid document segment name")
        yield from _load_safe_segment(directory / name, expected_count=item["chunk_count"]).chunks


def legacy_chunks(names: Collection[str], *, legacy_root: pathlib.Path) -> dict[str, list[Document]]:
    """The chunks the index from before 4.6.0 has of each document in *names*, in order.

    Those versions saved all of a document's chunks in one write and only then listed its name, and removed them
    together, so a listed name that has any chunks here has all of them.
    """
    found: dict[str, list[Document]] = {}
    for chunk in _load_safe_segment(legacy_root).chunks:
        source = (chunk.metadata or {}).get("source")
        if type(source) is str and source in names:
            found.setdefault(source, []).append(chunk)
    return found


def replace_corpus(
    built_root: pathlib.Path,
    *,
    index_root: pathlib.Path,
    backup_root: pathlib.Path,
    keep: Collection[str] = (),
    required: Collection[str] = (),
    refused: Callable[[list[str]], Exception] = lambda ids: ValueError("Documents would leave search"),
) -> int:
    """Publish a complete corpus built aside, with one manifest commit; how many documents it has.

    The new generations move in beside the published ones first, which nothing reads until the manifest names them:
    an interruption before the commit leaves the old corpus in use, and one after it the new. Published documents
    in *keep* that the new corpus lacks stay. One in *required* that would be in neither stops this with *refused*.
    The replaced generations go to *backup_root* with their manifest.
    """
    with _manifest_lock:
        initialize_index(index_root)
        old = [entry for entry in read_corpus_manifest(index_root)["documents"] if isinstance(entry, dict)]
        new = read_corpus_manifest(built_root)["documents"]
        built = {str(entry["document_id"]) for entry in new}
        kept = [entry for entry in old
                if str(entry.get("document_id")) in keep and str(entry.get("document_id")) not in built]
        have = built | {str(entry["document_id"]) for entry in kept}
        if lost := [item for item in required if item not in have]:
            raise refused(lost)
        moved: list[pathlib.Path] = []
        try:
            for entry in new:
                destination = _document_directory(index_root, entry)
                destination.parent.mkdir(parents=True, exist_ok=True)
                file_replace.replace(_document_directory(built_root, entry), destination)
                moved.append(destination)
            entries = sorted([*kept, *new], key=lambda item: (str(item.get("created_at", "")), str(item["document_id"])))
            _atomic_write_json(backup_root / CORPUS_MANIFEST_NAME, {"version": MANIFEST_VERSION, "documents": old})
            _atomic_write_json(index_root / CORPUS_MANIFEST_NAME, {"version": MANIFEST_VERSION, "documents": entries})
        except Exception:
            for path in moved:
                with contextlib.suppress(OSError, ValueError):
                    _safe_remove_tree(path, index_root / DOCUMENTS_DIR_NAME)
            raise
        for entry in old:
            if entry in kept or entry.get("generation") is None:
                continue
            with contextlib.suppress(OSError, ValueError):  # Still open for a search: it stays, and nothing names it.
                source, destination = _document_directory(index_root, entry), _document_directory(backup_root, entry)
                destination.parent.mkdir(parents=True, exist_ok=True)
                file_replace.rename(source, destination)
                source.parent.rmdir()
        return len(entries)


def _embedding_matches(stored: Any, active: dict[str, Any]) -> bool:
    if not isinstance(stored, dict):
        return False
    keys = ("provider", "model", "dimension")
    return all(stored.get(key) == active.get(key) for key in keys)


def _candidate_key(
    score: float,
    document: Document,
    *,
    ordinal: int,
) -> tuple[float, str, str, int, int]:
    metadata = document.metadata or {}
    chunk_index = metadata.get("chunk_index")
    if type(chunk_index) is str and len(chunk_index) <= 20:
        try:
            chunk_index = int(chunk_index)
        except ValueError:
            chunk_index = ordinal
    if type(chunk_index) is not int or not 0 <= chunk_index < _VALUE_LIMIT:
        chunk_index = ordinal
    return (
        float(score),
        str(metadata.get("source") or ""),
        str(metadata.get("document_id") or ""),
        chunk_index,
        ordinal,
    )


def _join_neighbours(documents: list[Document]) -> list[Document]:
    """Chunks that follow each other on one page of a document as one passage, at the best one's place."""
    from row_bot.documents import CHUNK_OVERLAP

    places: dict[tuple[str, Any, int], int] = {}
    for at, document in enumerate(documents):
        metadata = document.metadata or {}
        if metadata.get("document_id") and type(metadata.get("chunk_index")) is int:
            places[(metadata["document_id"], metadata.get("page"), metadata["chunk_index"])] = at
    joined: dict[int, Document] = {}
    used: set[int] = set()
    for (document_id, page, index), at in places.items():
        if (document_id, page, index - 1) in places:
            continue  # Not the first of its run.
        run = [at]
        while (document_id, page, index + len(run)) in places:
            run.append(places[(document_id, page, index + len(run))])
        used.update(run)
        text = documents[at].page_content
        for following in run[1:]:
            more = documents[following].page_content
            repeated = more[:CHUNK_OVERLAP]
            text += more[CHUNK_OVERLAP:] if repeated and text.endswith(repeated) else "\n\n" + more
        joined[min(run)] = Document(page_content=text, metadata=dict(documents[at].metadata))
    return [joined.get(at, document) for at, document in enumerate(documents) if at in joined or at not in used]


class DocumentSearchUnavailable(RuntimeError):
    """Why none of the saved documents could be searched, in plain words."""

    def __init__(self, code: str, detail: str) -> None:
        self.code, self.detail = code, detail
        super().__init__(detail)


class DocumentIndexRetriever:
    def __init__(self, facade: "DocumentVectorStoreFacade", k: int,
                 document_ids: frozenset[str] | None = None) -> None:
        self.facade = facade
        self.k = max(1, int(k))
        self.document_ids = document_ids

    def invoke(self, query: str, *_args: Any, **_kwargs: Any) -> list[Document]:
        return self.facade.search(query, k=self.k, document_ids=self.document_ids)

    def get_relevant_documents(self, query: str) -> list[Document]:
        return self.invoke(query)


class DocumentVectorStoreFacade:
    """Search sharded documents and the compatible legacy index sequentially."""

    def __init__(
        self,
        *,
        index_root: pathlib.Path = DOCUMENT_INDEX_DIR,
        legacy_root: pathlib.Path = LEGACY_VECTOR_STORE_DIR,
        embedding_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.index_root = pathlib.Path(index_root)
        self.legacy_root = pathlib.Path(legacy_root)
        self.embedding_factory = embedding_factory

    def as_retriever(self, *, search_kwargs: dict[str, Any] | None = None, **_kwargs: Any) -> DocumentIndexRetriever:
        kwargs = search_kwargs or {}
        ids = kwargs.get("document_ids")
        return DocumentIndexRetriever(self, int(kwargs.get("k", 4)), None if ids is None else frozenset(ids))

    def search(self, query: str, k: int = 4, *, document_ids: frozenset[str] | None = None) -> list[Document]:
        """The best chunks by meaning and by exact words together, neighbours in a document joined (5.6 H5)."""
        from row_bot.document_keywords import Keywords, fuse

        k = max(1, int(k))
        words = Keywords(query)
        near = self._search(query, max(4 * k, 20), document_ids, words)
        chunks: dict[tuple[Any, ...], Document] = {}

        def ranked(documents: Iterable[Document]) -> list[tuple[Any, ...]]:
            keys = []
            for document in documents:
                metadata = document.metadata or {}
                key = (str(metadata.get("document_id") or ""), str(metadata.get("source") or ""),
                       str(metadata.get("chunk_index")), document.page_content)
                chunks.setdefault(key, document)
                keys.append(key)
            return keys

        order = fuse(ranked(document for _score, _key, document in near), ranked(words.best(max(4 * k, 20))))
        return _join_neighbours([chunks[key] for key in order[:k]])

    def similarity_search(self, query: str, k: int = 4, *,
                          document_ids: frozenset[str] | None = None) -> list[Document]:
        return [document for _score, _key, document in self._search(query, k, document_ids)]

    def similarity_search_with_score(
        self,
        query: str,
        k: int = 4,
        *,
        document_ids: frozenset[str] | None = None,
    ) -> list[tuple[Document, float]]:
        return [(document, score) for score, _key, document in self._search(query, k, document_ids)]

    def _search(
        self,
        query: str,
        k: int,
        document_ids: frozenset[str] | None = None,
        words: Keywords | None = None,
    ) -> list[tuple[float, tuple[float, str, str, int, int], Document]]:
        """The nearest chunks. Raises why when the search model fails, or when no saved document could be searched:
        an empty answer always means that a search found nothing.

        *document_ids* limits the search to those documents (a project's or a chat's, 5.6): the old single index, which
        doesn't know its documents' ids, is then left out. *words* counts the query's words in every chunk read."""
        from row_bot.documents import get_embedding_model_for_recall
        from row_bot.embedding_providers import LocalEmbeddingUnavailable, SearchModelError, query_failure

        k = max(1, int(k))
        corpus = read_corpus_manifest(self.index_root)
        visible_entries: list[dict[str, Any]] = []
        for entry in corpus["documents"]:
            if isinstance(entry, dict) and entry.get("document_id") and (
                    document_ids is None or str(entry["document_id"]) in document_ids):
                visible_entries.append(entry)
        legacy_searched = document_ids is None and self.legacy_root.exists()
        if document_ids is not None and not visible_entries:
            # Chosen documents with no index to read: say so; never search the others instead.
            raise DocumentSearchUnavailable(
                "document_index_unreadable", "Row-Bot couldn't read the index of the documents this chat searches.")
        if not visible_entries and not legacy_searched:
            # An empty library has nothing to search: no embedding model is loaded, or needed (where it isn't
            # downloaded, its error made small models call the tool again and again, L2v).
            return []
        config = get_embedding_config()
        embedding = (
            self.embedding_factory()
            if self.embedding_factory is not None
            else get_embedding_model_for_recall(config)
        )
        active = active_embedding_metadata() if self.embedding_factory is not None else active_embedding_metadata(config)
        name_counts: dict[str, int] = {}
        for entry in visible_entries:
            name = str(entry.get("original_name") or "")
            name_counts[name] = name_counts.get(name, 0) + 1

        candidates: list[tuple[float, tuple[float, str, str, int, int], Document]] = []
        query_vector: list[float] | None = None
        stale = unreadable = False

        def search_store(store: _Segment) -> list[tuple[Document, float]]:
            nonlocal query_vector
            if not store.found.count:
                return []
            if query_vector is None:
                try:
                    # Once per request, after a readable store is admitted.
                    raw = embedding.embed_query(query)
                    if not 0 < len(raw) <= 65536:
                        raise ValueError("Invalid query vector shape")
                    vector = [float(value) for value in raw]
                    if any(not math.isfinite(value) or abs(value) > 3.4028234663852886e38 for value in vector):
                        raise ValueError("Query vector exceeds finite float32 bounds")
                    if len(vector) != store.found.dimension:
                        raise ValueError("Query vector and document index dimension disagree")
                    query_vector = vector
                except Exception as exc:
                    # A failed embedding belongs to this request, not each segment.
                    raise query_failure(exc, config) from None
            return store.search(query_vector, k)

        def retain_candidate(
            candidate: tuple[float, tuple[float, str, str, int, int], Document],
        ) -> None:
            candidates.append(candidate)
            candidates.sort(key=lambda item: item[1])
            del candidates[k:]

        ordinal = 0
        for entry in visible_entries:
            document_id = str(entry["document_id"])
            try:
                document_dir = _document_directory(self.index_root, entry)
            except ValueError:
                logger.warning("Skipping invalid document index identity")
                unreadable = True
                continue
            document_manifest = _read_json(document_dir / "manifest.json", {})
            if not isinstance(document_manifest, dict) or not document_manifest.get("complete"):
                unreadable = True
                continue
            if not _embedding_matches(document_manifest.get("embedding"), active):
                stale = True
                continue
            original_name = str(document_manifest.get("original_name") or entry.get("original_name") or "")
            source = original_name
            if name_counts.get(original_name, 0) > 1:
                ingested = str(document_manifest.get("created_at") or "")[:10]
                disambiguator = (
                    f"{ingested} · {document_id[:8]}"
                    if ingested
                    else document_id[:8]
                )
                source = f"{original_name} ({disambiguator})"
            segments = document_manifest.get("segments")
            if not isinstance(segments, list):
                unreadable = True
                continue
            for segment_number, segment in enumerate(segments):
                if not isinstance(segment, dict):
                    continue
                segment_name = str(segment.get("name") or "")
                if not segment_name or segment_name in {".", ".."} or any(c in segment_name for c in '/\\:'):
                    continue
                try:
                    segment_dir = document_dir / segment_name
                    if segment_dir.resolve().parent != document_dir.resolve():
                        raise ValueError("Segment escapes its managed document generation")
                    store = _load_safe_segment(
                        segment_dir,
                        expected_dimension=active.get("dimension"),
                        expected_count=segment.get("chunk_count"),
                    )
                    hits = search_store(store)
                except (SearchModelError, LocalEmbeddingUnavailable):
                    raise
                except Exception:
                    logger.warning(
                        "Skipping unreadable document segment %s/%s",
                        document_id,
                        segment_name,
                        exc_info=True,
                    )
                    unreadable = True
                    continue
                named = {"source": source, "original_name": original_name, "document_id": document_id,
                         "segment": segment_number}
                if words is not None:
                    for row, chunk in enumerate(store.chunks):
                        chunk.metadata = {"chunk_index": row, **(chunk.metadata or {}), **named}
                    words.add((chunk, str(chunk.page_content or "")) for chunk in store.chunks)
                for chunk_number, (document, raw_score) in enumerate(hits):
                    document.metadata = {"chunk_index": chunk_number, **(document.metadata or {}), **named}
                    key = _candidate_key(float(raw_score), document, ordinal=ordinal)
                    retain_candidate((float(raw_score), key, document))
                    ordinal += 1
                del store

        if legacy_searched and not index_metadata_matches(self.legacy_root, active):
            stale = True
        elif legacy_searched:
            try:
                tombstone_path = self.index_root / "legacy_tombstones.json"
                tombstones_value = _read_json(tombstone_path, [])
                tombstones = {
                    str(item)
                    for item in tombstones_value
                    if isinstance(tombstones_value, list)
                }
                legacy = _load_safe_segment(
                    self.legacy_root,
                    expected_dimension=active.get("dimension"),
                )
                hits = search_store(legacy)
                if words is not None:
                    for chunk in legacy.chunks:
                        chunk.metadata = {"legacy": True, "document_id": "", **(chunk.metadata or {})}
                    words.add((chunk, str(chunk.page_content or "")) for chunk in legacy.chunks
                              if str(chunk.metadata.get("source") or "") not in tombstones)
                for document, raw_score in hits:
                    metadata = dict(document.metadata or {})
                    if str(metadata.get("source") or "") in tombstones:
                        continue
                    metadata.setdefault("legacy", True)
                    metadata.setdefault("document_id", "")
                    document.metadata = metadata
                    key = _candidate_key(float(raw_score), document, ordinal=ordinal)
                    retain_candidate((float(raw_score), key, document))
                    ordinal += 1
                del legacy
            except (SearchModelError, LocalEmbeddingUnavailable):
                raise
            except Exception:
                logger.warning("Compatible legacy document index could not be queried", exc_info=True)
                unreadable = True

        if not candidates and stale:
            raise DocumentSearchUnavailable("document_index_stale", "Your documents were indexed with another search model.")
        if not candidates and unreadable:
            raise DocumentSearchUnavailable("document_index_unreadable", "Row-Bot couldn't read its index of your documents.")
        return candidates

    def clear_cache(self) -> None:
        """The facade intentionally retains no loaded segments."""


def document_passages(
    document_id: str,
    *,
    index_root: pathlib.Path | None = None,
) -> Iterator[tuple[Any, str]] | None:
    """A saved document's text in order as (page, text), without the chunks' overlap; None when it has no complete
    index. A segment that can't be read raises ``DocumentSearchUnavailable`` when it is reached."""
    from row_bot.documents import CHUNK_OVERLAP, CHUNK_SIZE
    index_root = pathlib.Path(index_root) if index_root is not None else DOCUMENT_INDEX_DIR

    entry = next((item for item in read_corpus_manifest(index_root)["documents"]
                  if isinstance(item, dict) and str(item.get("document_id") or "") == str(document_id or "")), None)
    if entry is None:
        return None
    try:
        document_dir = _document_directory(index_root, entry)
    except ValueError:
        return None
    manifest = _read_json(document_dir / "manifest.json", {})
    segments = manifest.get("segments") if isinstance(manifest, dict) and manifest.get("complete") else None
    if not isinstance(segments, list):
        return None

    def passages() -> Iterator[tuple[Any, str]]:
        previous: tuple[Any, int] | None = None  # (page, length) of the chunk before
        for segment in segments:
            segment_name = str(segment.get("name") or "") if isinstance(segment, dict) else ""
            try:
                if not segment_name or segment_name in {".", ".."} or any(c in segment_name for c in '/\\:'):
                    raise ValueError("Invalid segment name")
                segment_dir = document_dir / segment_name
                if segment_dir.resolve().parent != document_dir.resolve():
                    raise ValueError("Segment outside its document")
                chunks = _load_safe_segment(segment_dir, expected_count=segment.get("chunk_count")).chunks
            except Exception:
                logger.warning("Couldn't read a segment of document %s", document_id, exc_info=True)
                raise DocumentSearchUnavailable(
                    "document_index_unreadable", "Row-Bot couldn't read this document's index.") from None
            for _ordinal, chunk in sorted(enumerate(chunks),
                                          key=lambda item: _candidate_key(0.0, item[1], ordinal=item[0])[3:]):
                text = str(chunk.page_content or "")
                page = (chunk.metadata or {}).get("page")
                size = len(text)
                if previous is not None and previous[0] == page and previous[1] >= CHUNK_SIZE:
                    text = text[CHUNK_OVERLAP:]  # The chunker repeats the last characters of a full chunk.
                elif previous is not None:
                    text = "\n\n" + text
                previous = (page, size)
                yield page, text

    return passages()


def document_text(
    document_id: str,
    *,
    limit: int,
    index_root: pathlib.Path | None = None,
) -> str | None:
    """A saved document's text in order, put back together from its indexed chunks (5.6 P4, Always include).

    Returns None when the document has no complete index yet (still being read, removed or unreadable). Reading
    stops once more than *limit* characters are gathered, so a caller can tell the text is longer than it has room
    for without loading a whole book. No search model is needed.
    """
    passages = document_passages(document_id, index_root=index_root)
    if passages is None:
        return None
    parts: list[str] = []
    size = 0
    try:
        for _page, text in passages:
            parts.append(text)
            size += len(text)
            if size > limit:
                break
    except DocumentSearchUnavailable:
        return None
    return "".join(parts)


def remove_document_shard(
    document_id: str,
    *,
    index_root: pathlib.Path = DOCUMENT_INDEX_DIR,
    retirement_id: str | None = None,
    expected_entry: dict | None = None,
    validate: Callable[[], None] | None = None,
) -> bool:
    with _manifest_lock:
        if validate is not None:
            validate()
        live = _document_directory(index_root, {"document_id": document_id})
        retirement_id = retirement_id or uuid4().hex
        if not re.fullmatch(r"[a-f0-9]{32}", retirement_id):
            raise ValueError("Invalid document retirement ID")
        retired = index_root / "retired" / f"{document_id}-{retirement_id}"
        if index_root.resolve() not in retired.resolve().parents:
            raise ValueError("Document retirement path is outside its index owner")
        manifest = read_corpus_manifest(index_root)
        entries = manifest["documents"]
        if any(not isinstance(entry, dict) for entry in entries):
            raise ValueError("Invalid corpus document entry")
        current_entry = next((entry for entry in entries if str(entry.get("document_id")) == document_id), None)
        if expected_entry is not None and current_entry is not None and current_entry != expected_entry:
            raise ValueError("Document generation changed since removal was requested")
        kept = [entry for entry in entries if str(entry.get("document_id")) != document_id]
        removed = len(kept) != len(entries)
        if removed:
            if validate is not None:
                validate()
            _atomic_write_json(
                index_root / CORPUS_MANIFEST_NAME,
                {"version": MANIFEST_VERSION, "documents": kept},
                **({"validate": validate} if validate is not None else {}),
            )
        if live.exists():
            if retired.exists():
                raise ValueError("Both live and retired document generations exist; preserve for review")
            retired.parent.mkdir(parents=True, exist_ok=True)
            if validate is not None:
                validate()
            file_replace.rename(live, retired)
        return removed or retired.exists()


def reset_sharded_index(
    *,
    index_root: pathlib.Path = DOCUMENT_INDEX_DIR,
) -> pathlib.Path | None:
    with _manifest_lock:
        retired: pathlib.Path | None = None
        if index_root.exists():
            retired = index_root.with_name(
                f"{index_root.name}.retired-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}"
            )
            file_replace.replace(index_root, retired)
        initialize_index(index_root)
        return retired


def index_health(
    *,
    index_root: pathlib.Path = DOCUMENT_INDEX_DIR,
    legacy_root: pathlib.Path = LEGACY_VECTOR_STORE_DIR,
) -> dict[str, Any]:
    active = active_embedding_metadata()
    corpus_path = index_root / CORPUS_MANIFEST_NAME
    corpus = read_corpus_manifest(index_root)
    stale = 0
    readable = 0
    partial = 0
    for entry in corpus["documents"]:
        try:
            document_dir = _document_directory(index_root, entry)
        except ValueError:
            partial += 1
            continue
        manifest = _read_json(document_dir / "manifest.json", {})
        if not isinstance(manifest, dict) or not manifest.get("complete"):
            partial += 1
        elif not _embedding_matches(manifest.get("embedding"), active):
            stale += 1
        else:
            readable += 1
    visible_ids = {
        str(entry.get("document_id") or "")
        for entry in corpus["documents"]
        if isinstance(entry, dict)
    }
    documents_root = index_root / DOCUMENTS_DIR_NAME
    orphan_documents = (
        sum(
            child.is_dir() and child.name not in visible_ids
            for child in documents_root.iterdir()
        )
        if documents_root.exists()
        else 0
    )
    legacy_exists = legacy_root.exists()
    legacy_compatible = legacy_exists and index_metadata_matches(legacy_root, active)
    return {
        "exists": corpus_path.exists() or legacy_exists,
        "sharded_documents": len(corpus["documents"]),
        "readable_documents": readable,
        "stale_documents": stale,
        "partial_documents": partial,
        "orphan_documents": int(orphan_documents),
        "legacy_exists": legacy_exists,
        "legacy_compatible": legacy_compatible,
        "stale": bool(stale or (legacy_exists and not legacy_compatible)),
        "active": active,
    }
