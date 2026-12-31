"""Bounded document parsing and compatibility access to document retrieval."""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import itertools
import json
import logging
import os
import pathlib
import shutil
import threading
import uuid
from collections import Counter
from copy import deepcopy
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime
from typing import Any

from langchain_core.documents import Document

from row_bot import file_replace, memory_origins, removed_copies
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.document_jobs import (
    DocumentCancelled,
    EMBEDDING_BATCH_SIZE,
    TERMINAL_JOB_STATUSES,
    UNFINISHED_TERMINAL_JOB_STATUSES,
    DocumentJob,
    DocumentJobService,
)
from row_bot.embedding_config import (
    active_embedding_metadata,
    describe_active_embedding,
    get_embedding_config,
    read_index_metadata,
)
from row_bot.embedding_providers import (
    ensure_embedding_runtime_available,
    get_embedding_provider,
    get_embedding_provider_for_recall,
    release_embedding_resources,
)

logger = logging.getLogger(__name__)

DATA_DIR = get_row_bot_data_dir()
DATA_DIR.mkdir(parents=True, exist_ok=True)
PROCESSED_FILES_PATH = DATA_DIR / "processed_files.json"
VECTOR_STORE_DIR = DATA_DIR / "vector_store"  # read-only legacy compatibility
DOCUMENT_INDEX_DIR = DATA_DIR / "document_index"

CHUNK_SIZE = 1_500
CHUNK_OVERLAP = 150
TEXT_PAGE_CHARS = 64 * 1_024
TEXT_ENCODING_SAMPLE_BYTES = 64 * 1_024

_processed_files_lock = threading.RLock()
_embedding_lock = threading.Lock()
_vector_store = None


def load_processed_files() -> set[str]:
    """Return legacy names plus display names from durable document records."""
    processed: set[str] = set()
    if PROCESSED_FILES_PATH.exists():
        try:
            value = json.loads(PROCESSED_FILES_PATH.read_text(encoding="utf-8"))
            if isinstance(value, list):
                processed.update(str(item) for item in value)
        except (json.JSONDecodeError, OSError, TypeError):
            logger.warning("Ignoring unreadable legacy processed-files metadata")
    try:
        service = DocumentJobService(DATA_DIR)
        processed.update(
            str(record["original_name"]) for record in service.list_document_records()
        )
    except Exception:
        logger.debug("Durable document records unavailable", exc_info=True)
    return processed


def save_processed_file(file_path: str) -> None:
    """Atomically add a legacy processed-file marker."""
    with _processed_files_lock:
        processed = load_processed_files()
        processed.add(str(file_path))
        temp = PROCESSED_FILES_PATH.with_name(f".{PROCESSED_FILES_PATH.name}.tmp")
        temp.write_text(
            json.dumps(sorted(processed), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        file_replace.replace(temp, PROCESSED_FILES_PATH)


def is_file_processed(file_path: str) -> bool:
    return str(file_path) in load_processed_files()


def clear_processed_files() -> None:
    with contextlib.suppress(FileNotFoundError):
        PROCESSED_FILES_PATH.unlink()


def _text_encoding(path: pathlib.Path) -> str:
    with path.open("rb") as handle:
        sample = handle.read(TEXT_ENCODING_SAMPLE_BYTES)
    if sample.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError:
        return "cp1252"
    return "utf-8"


class _BoundedTextLoader:
    """Small compatibility loader whose lazy path never reads the whole file."""

    def __init__(self, path: str) -> None:
        self.path = pathlib.Path(path)

    def lazy_load(self) -> Iterator[Document]:
        encoding = _text_encoding(self.path)
        with self.path.open(
            "r",
            encoding=encoding,
            errors="replace",
            newline=None,
        ) as handle:
            page = 0
            while True:
                content = handle.read(TEXT_PAGE_CHARS)
                if not content:
                    return
                yield Document(
                    page_content=content,
                    metadata={"source": str(self.path), "page": page},
                )
                page += 1

    def load(self) -> list[Document]:
        """Retain the upstream loader API for legacy direct callers."""
        return list(self.lazy_load())


class _PackagedTextLoader:
    """Word (.docx) and EPUB, read by ``document_text``: the same paragraphs and sections a chat sees (H1).

    The Unstructured loaders these used needed a package Row-Bot doesn't ship, so every Word file and EPUB
    failed. An old Word file (.doc) fails with words that say to save it as .docx.
    """

    def __init__(self, path: str, *, extension: str) -> None:
        self.path = pathlib.Path(path)
        self.extension = extension  # A staged copy's own name has none.

    @classmethod
    def of(cls, extension: str) -> Callable[[str], _PackagedTextLoader]:
        return lambda path: cls(path, extension=extension)

    def lazy_load(self) -> Iterator[Document]:
        from row_bot.document_text import iter_pages

        with self.path.open("rb") as handle:
            for page, title, text in iter_pages(handle, self.extension, page_chars=TEXT_PAGE_CHARS):
                metadata = {"source": str(self.path), "page": page}
                if title:
                    metadata["title"] = title
                yield Document(page_content=text, metadata=metadata)

    def load(self) -> list[Document]:
        return list(self.lazy_load())


def _upstream_loader(module_name: str, class_name: str):
    def build(path: str):
        try:
            module = importlib.import_module(module_name)
            loader_class = getattr(module, class_name)
        except Exception as exc:
            raise RuntimeError(
                f"{class_name} is unavailable; install its optional parser dependencies."
            ) from exc
        return loader_class(path)

    return build


class DocumentLoader:
    supported_file_types = {
        ".pdf": _upstream_loader(
            "langchain_community.document_loaders.pdf",
            "PyPDFLoader",
        ),
        ".docx": _PackagedTextLoader.of(".docx"),
        ".doc": _PackagedTextLoader.of(".doc"),
        ".txt": _BoundedTextLoader,
        ".md": _BoundedTextLoader,
        ".html": _upstream_loader(
            "langchain_community.document_loaders.html_bs",
            "BSHTMLLoader",
        ),
        ".htm": _upstream_loader(
            "langchain_community.document_loaders.html_bs",
            "BSHTMLLoader",
        ),
        ".epub": _PackagedTextLoader.of(".epub"),
    }


def iter_document_pages(path: str | pathlib.Path, *, original_extension: str | None = None) -> Iterator[Document]:
    """Yield non-empty pages, preferring an upstream loader's lazy API."""
    source = pathlib.Path(path)
    extension = original_extension if original_extension is not None else source.suffix.lower()
    loader_class = DocumentLoader.supported_file_types.get(extension)
    if loader_class is None:
        raise ValueError(f"Unsupported file type: {extension}")
    loader = loader_class(str(source))
    lazy_load = getattr(loader, "lazy_load", None)
    pages = lazy_load() if callable(lazy_load) else iter(loader.load())
    for page in pages:
        content = getattr(page, "page_content", None)
        if not isinstance(content, str) or not content.strip():
            continue
        clean = content.encode("utf-8", errors="surrogatepass").decode(
            "utf-8", errors="replace"
        )
        yield Document(
            page_content=clean,
            metadata=dict(getattr(page, "metadata", {}) or {}),
        )


def _iter_page_chunks(
    text: str,
    *,
    chunk_size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
) -> Iterator[str]:
    if chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("Invalid document chunk bounds")
    start = 0
    length = len(text)
    while start < length:
        end = min(length, start + chunk_size)
        chunk = text[start:end]
        if chunk.strip():
            yield chunk
        if end >= length:
            break
        start = end - overlap


def iter_document_chunks(
    path: str | pathlib.Path,
    metadata: dict[str, Any] | None = None,
    *,
    check_cancelled=None,
    original_extension: str | None = None,
) -> Iterator[Document]:
    """Split and yield one bounded chunk at a time without page/chunk lists."""
    base_metadata = dict(metadata or {})
    chunk_index = 0
    for page_index, page in enumerate(iter_document_pages(path,
            **({"original_extension":original_extension} if original_extension is not None else {}))):
        if check_cancelled:
            check_cancelled()
        page_metadata = dict(page.metadata or {})
        page_metadata.update(base_metadata)
        page_metadata.setdefault("page", page_index)
        for content in _iter_page_chunks(page.page_content):
            if check_cancelled:
                check_cancelled()
            chunk_metadata = dict(page_metadata)
            chunk_metadata["chunk_index"] = chunk_index
            yield Document(page_content=content, metadata=chunk_metadata)
            chunk_index += 1


def iter_chunk_batches(
    chunks: Iterable[Document],
    batch_size: int = EMBEDDING_BATCH_SIZE,
) -> Iterator[list[Document]]:
    """Yield fixed embedding batches; the reviewed maximum is always 32."""
    bounded_size = min(max(1, int(batch_size)), EMBEDDING_BATCH_SIZE)
    batch: list[Document] = []
    for chunk in chunks:
        batch.append(chunk)
        if len(batch) >= bounded_size:
            yield batch
            batch = []
    if batch:
        yield batch


def get_embedding_model(config: dict[str, Any] | None = None) -> Any:
    """Bind explicit indexing to its captured embedding configuration."""
    with _embedding_lock:
        if config is None:
            ensure_embedding_runtime_available()
            return get_embedding_provider()
        captured = deepcopy(config)
        ensure_embedding_runtime_available(captured)
        return get_embedding_provider(captured)


def get_embedding_model_for_recall(config: dict[str, Any] | None = None) -> Any:
    return get_embedding_provider_for_recall(deepcopy(config)) if config is not None else get_embedding_provider_for_recall()


def get_vector_store():
    """Return the shard/legacy compatibility facade used by document search."""
    global _vector_store
    if _vector_store is None:
        from row_bot.document_index import DocumentVectorStoreFacade

        _vector_store = DocumentVectorStoreFacade(
            index_root=DOCUMENT_INDEX_DIR,
            legacy_root=VECTOR_STORE_DIR,
        )
    return _vector_store


def _read_chunks(chunks: Iterable[Document], job: DocumentJob, service: DocumentJobService) -> Iterator[Document]:
    """The file's chunks, with the job at "parse" only while the file is being read (T34): a failure at any other
    moment isn't the file's."""
    reading = True
    try:
        for chunk in chunks:
            if reading:
                service.update_progress(job.id, stage="embed", current=0, total=0)
                reading = False
            yield chunk
    except DocumentCancelled:
        raise
    except Exception:
        service.update_progress(job.id, stage="parse", current=0, total=0)
        raise


def index_document_job(job: DocumentJob, service: DocumentJobService, *,
                       embedding_config: dict | None = None, embedding=None,
                       validate: Callable[[], None] | None = None,
                       source_path: str | None = None, original_extension: str | None = None) -> None:
    """Build and transactionally publish one durable job's document shards."""
    from row_bot.document_index import build_unpublished_document, publish_document

    def check():
        service.raise_if_cancelled(job.id)
        if validate is not None:
            validate()
    check()
    service.update_progress(job.id, stage="parse", current=0, total=0)
    metadata = {
        "source": job.original_name,
        "original_name": job.original_name,
        "stored_name": job.stored_name,
        "document_id": job.id,
        "content_sha256": job.content_sha256,
    }
    chunks = iter_document_chunks(
        source_path if source_path is not None else job.staged_path,
        metadata,
        check_cancelled=check,
        **({"original_extension":original_extension} if original_extension is not None else {}),
    )
    work_document_dir = service.work_root / job.id / "index" / "document"
    embedding_config = deepcopy(embedding_config) if embedding_config is not None else get_embedding_config()
    if embedding is None and embedding_config.get("provider") == "cloud":
        raise PermissionError("document_reading_asks")  # Nobody was asked whether its text may go there.
    manifest = build_unpublished_document(
        document_id=job.id,
        original_name=job.original_name,
        stored_name=job.stored_name,
        content_sha256=job.content_sha256,
        chunks=_read_chunks(chunks, job, service),
        work_document_dir=work_document_dir,
        embedding=embedding if embedding is not None else get_embedding_model(embedding_config),
        check_cancelled=check,
        progress=lambda current: service.update_progress(
            job.id,
            stage="embed",
            current=current,
            total=0,
        ),
        embedding_metadata=active_embedding_metadata(embedding_config),
    )
    check()
    service.update_progress(
        job.id,
        stage="index_commit",
        current=int(manifest["chunk_count"]),
        total=int(manifest["chunk_count"]),
    )
    publish_document(
        work_document_dir,
        manifest,
        index_root=DOCUMENT_INDEX_DIR,
        **({"validate": check} if validate is not None else {}),
    )


def _copy_existing_file_into_job(
    service: DocumentJobService,
    job: DocumentJob,
    source: pathlib.Path,
) -> DocumentJob:
    final = pathlib.Path(job.staged_path)
    final.parent.mkdir(parents=True, exist_ok=True)
    temp = final.with_name(f".{final.name}.copying")
    digest = hashlib.sha256()
    size = 0
    try:
        with source.open("rb") as reader, temp.open("xb") as writer:
            while True:
                data = reader.read(1024 * 1024)
                if not data:
                    break
                writer.write(data)
                digest.update(data)
                size += len(data)
            writer.flush()
            os.fsync(writer.fileno())
        file_replace.replace(temp, final)
    except Exception:
        with contextlib.suppress(FileNotFoundError):
            temp.unlink()
        raise
    return service.complete_staging(job.id, digest.hexdigest(), size, final)


def load_and_vectorize_document(
    file_path: str,
    skip_if_processed: bool = True,
    display_name: str | None = None,
) -> None:
    """Bounded synchronous compatibility entry point for older callers."""
    record_name = display_name or file_path
    if skip_if_processed and is_file_processed(record_name):
        logger.info("Skipping already processed file: %s", record_name)
        return
    service = DocumentJobService(DATA_DIR)
    batch_id = service.create_batch()
    job = service.create_staging_job(batch_id, 0, record_name)
    try:
        job = _copy_existing_file_into_job(service, job, pathlib.Path(file_path))
        service.finish_batch_staging(batch_id)
        if job.status == "skipped_duplicate":
            return
        service.transition_job(job.id, "indexing", stage="parse")
        index_document_job(service.get_job(job.id), service)
        with service._write_lock:
            service.mark_searchable(job.id)
            if service.latest_removal(job.id) is not None:
                raise RuntimeError("Document removal was requested before marker publication")
            save_processed_file(record_name)
    except Exception as exc:
        current = service.get_job(job.id)
        if current.status not in {"failed", "cancelled", "skipped_duplicate"}:
            service.mark_failed(job.id, "compatibility_index_failed", str(exc), stage=current.stage)
        raise


def load_document_text(file_path: str) -> tuple[str, str]:
    """Legacy compatibility helper; the durable extraction path does not use it."""
    parts = (page.page_content for page in iter_document_pages(file_path))
    full_text = "\n\n".join(parts)
    if not full_text:
        raise ValueError(f"No text content found in: {file_path}")
    return full_text, pathlib.Path(file_path).stem


def document_vector_status() -> dict[str, Any]:
    from row_bot.document_index import index_health

    health = index_health(
        index_root=DOCUMENT_INDEX_DIR,
        legacy_root=VECTOR_STORE_DIR,
    )
    health.update(
        {
            "stored": read_index_metadata(VECTOR_STORE_DIR),
            "active_label": describe_active_embedding(),
        }
    )
    return health


def release_document_embedding_resources(
    reason: str = "document work complete",
) -> None:
    global _vector_store
    if _vector_store is not None:
        with contextlib.suppress(Exception):
            _vector_store.clear_cache()
    if reason != "embedding settings changed" and not get_embedding_config().get(
        "auto_unload", False
    ):
        return
    _vector_store = None
    release_embedding_resources(reason)


def _recoverable_retire(path: pathlib.Path, label: str) -> pathlib.Path | None:
    if not path.exists():
        return None
    retired = path.with_name(
        f"{path.name}.{label}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}"
    )
    file_replace.replace(path, retired)
    return retired


_removal_lock = threading.RLock()


def _removal_result(removal_id: str, document_id: str) -> dict:
    return {"removal_id": removal_id, "document_id": document_id,
            "status": "pending", "removed": False, "derived_entities_removed": 0, "kept_memory_ids": [],
            "stages": {}, "retained_copies": [], "failures": []}


def _still_saved(memory_ids: Iterable[str]) -> list[str]:
    from row_bot import knowledge_graph as kg

    ids = list(dict.fromkeys(map(str, memory_ids)))
    saved = kg.still_saved(ids)
    return [key for key in ids if key in saved]


def _retained(result: dict, kind: str, path: pathlib.Path) -> None:
    item = {"kind": kind, "path": str(path)}
    if item not in result["retained_copies"]:
        result["retained_copies"].append(item)


def _delete_retired_index(result: dict) -> None:
    """S3: a removed document's index goes once the removal is complete. It is derived data, rebuilt if the
    document is added again; the document's own copies stay retained. A failure is logged, and the index stays
    listed as retained."""
    from row_bot.document_index import _safe_remove_tree

    retired_root = DOCUMENT_INDEX_DIR / "retired"
    # Its own entry, and the one an earlier rebuild made for it under another id.
    for retired in list(retired_root.glob(f"*-{result['removal_id']}")):
        try:
            _safe_remove_tree(retired, retired_root)
        except (OSError, ValueError) as exc:
            logger.warning("A removed document's index couldn't be deleted (%s)", type(exc).__name__)
            continue
        result["retained_copies"] = [item for item in result["retained_copies"]
                                     if item != {"kind": "document_index", "path": str(retired)}]


def _rebuilt_entries(record: dict | None, service: DocumentJobService) -> list[dict]:
    """The entries index rebuilds before 5.6 made for a document under an id of their own: a removal by the
    document's id left them in search."""
    from row_bot.document_index import _document_directory, read_corpus_manifest

    if not record:
        return []
    known = {str(row["document_id"]) for row in service.list_document_records()} | {str(record["document_id"])}
    found = []
    for entry in read_corpus_manifest(DOCUMENT_INDEX_DIR)["documents"]:
        if str(entry["document_id"]) in known:
            continue
        try:
            manifest = json.loads(
                (_document_directory(DOCUMENT_INDEX_DIR, entry) / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(manifest, dict) and manifest.get("stored_name") == record["stored_name"]:
            found.append(entry)
    return found


def _in_old_index(name: str) -> bool:
    """Whether the index from before 4.6.0 has a document of this *name* that wasn't removed."""
    from row_bot.document_index import legacy_chunks

    try:
        return (VECTOR_STORE_DIR.exists() and name not in _strict_names(DOCUMENT_INDEX_DIR / "legacy_tombstones.json")
                and name in legacy_chunks({name}, legacy_root=VECTOR_STORE_DIR))
    except Exception:
        logger.warning("The document index from before 4.6.0 couldn't be read", exc_info=True)
        return True  # It may have one, so its name stays.


def _entries_by_name(name: str, service: DocumentJobService) -> list[dict]:
    """The entry a rebuild made of a document known only by *name*, never another's."""
    from row_bot.document_index import read_corpus_manifest

    known = {str(row["document_id"]) for row in service.list_document_records()} | {job.id for job in service.list_jobs()}
    return [entry for entry in read_corpus_manifest(DOCUMENT_INDEX_DIR)["documents"]
            if entry.get("original_name") == name and str(entry["document_id"]) not in known]


def _delete_work_copy(service: Any, document_id: str) -> None:
    """R11: a removed document's processing folder goes once the removal is complete. It held a full copy of the
    source taken for parsing, which nothing reads again: the retained copy is the recoverable one."""
    try:
        service._remove_owned_tree(service.work_root / document_id, service.work_root)
    except (OSError, ValueError, RuntimeError) as exc:
        logger.warning("A removed document's processing copy couldn't be deleted (%s)", type(exc).__name__)


def _contained_file(root: pathlib.Path, path: pathlib.Path) -> pathlib.Path:
    root, path = root.absolute(), path.absolute()
    if root == path or root not in path.parents:
        raise ValueError("Document copy is outside its owner")
    current = root
    if current.is_symlink() or current.is_junction():
        raise ValueError("Linked document copy owner")
    for part in path.relative_to(root).parts:
        if part in {".", ".."}:
            raise ValueError("Invalid document copy path")
        current = current / part
        if current.is_symlink() or current.is_junction():
            raise ValueError("Linked document copy is preserved for review")
    return path


def _strict_names(path: pathlib.Path) -> set[str]:
    if not path.exists():
        return set()
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError("Invalid document source markers; preserve for recovery")
    return set(value)


def _write_names(path: pathlib.Path, names: set[str], *, validate: Callable[[], None] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with temporary.open("x", encoding="utf-8") as handle:
        json.dump(sorted(names), handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    if validate is not None:
        validate()
    file_replace.replace(temporary, path)


def _legacy_index_revision(path: pathlib.Path) -> dict | None:
    """Capture the read-only legacy directory without interpreting its contents."""
    if not path.exists():
        return None
    if not path.is_dir() or path.is_symlink() or path.is_junction():
        raise ValueError("Legacy index owner is not a plain directory")
    identity = path.stat()
    files = {}
    for item in path.rglob("*"):
        _contained_file(path, item)
        if len(files) >= 10_000:
            raise ValueError("Legacy index contains too many entries for safe removal")
        relative = item.relative_to(path).as_posix()
        if item.is_file():
            files[relative] = _hash_file(item)
        elif item.is_dir():
            files[relative + "/"] = "directory"
        else:
            raise ValueError("Legacy index contains an unsupported file type")
    return {"device": identity.st_dev, "inode": identity.st_ino, "files": files}


def _captured(entity: dict) -> dict:
    """What a removal remembers of a memory it is about to delete."""
    from row_bot import wiki_vault

    return {**{key: entity.get(key, "") for key in ("id", "entity_type", "subject", "description")},
            "own_entry": memory_origins.is_document_entry(entity),
            "wiki_revision": wiki_vault._source_revision(entity)}


def _removal_snapshot(document_id: str, service: DocumentJobService, *, bulk: bool) -> dict:
    from dataclasses import asdict
    from row_bot import knowledge_graph as kg
    from row_bot.document_index import read_corpus_manifest

    records = {str(record["document_id"]): record for record in service.list_document_records()}
    registered = document_id in records
    record = records.get(document_id)
    entries = read_corpus_manifest(DOCUMENT_INDEX_DIR)["documents"]
    if any(not isinstance(entry, dict) for entry in entries):
        raise ValueError("Invalid corpus document entry")
    indexed = any(str(entry.get("document_id")) == document_id for entry in entries)
    active = False
    if record is None:
        try:
            job = service.get_job(document_id)
            active = job.status not in TERMINAL_JOB_STATUSES
            if indexed or active:
                record = dict(asdict(job), document_id=job.id)
        except KeyError:
            pass
    index_entry = next((entry for entry in entries if str(entry.get("document_id")) == document_id), None)
    legacy = record is None and not indexed
    source = f"document:{document_id}"
    entities, owned = [], False
    for entity in kg.iter_entities_snapshot():
        owned = owned or entity.get("source") == source
        if memory_origins.holds(entity, source):
            entities.append(_captured(entity))
    names = _strict_names(PROCESSED_FILES_PATH)
    # A vault file with the name of a document that has a record is the person's own: that document's has another.
    by_name = legacy and document_id in names and document_id not in service.recorded_names()
    return {"record": record, "legacy": legacy, "source": source, "entities": entities,
            "index_entry": index_entry, "retire_raw": True, "keep_edited_raw": bulk,
            "by_name": by_name, "vault_name": _vault_name(document_id, names) if by_name else None,
            "known": bool(registered or indexed or active or document_id in names or owned)}


def _vault_name(name: str, names: Iterable[str]) -> str | None:
    """The vault's copy of a document known only by *name*, unless another of *names* could have the same one."""
    copy = pathlib.PureWindowsPath(name).name
    alike = [item for item in names if pathlib.PureWindowsPath(item).name.casefold() == copy.casefold()]
    return copy if copy and alike == [name] else None


def _leave_shared_copy(name: str, result: dict) -> None:
    """The copy of a removed document stays where it is when it may be another's; its hash keeps it out of search."""
    from row_bot import wiki_vault

    raw_root = wiki_vault.get_vault_path() / "raw"
    copy = pathlib.PureWindowsPath(name).name
    if copy and (raw_root / copy).is_file():
        path = _contained_file(raw_root, raw_root / copy)
        result["retained_copies"] = [item for item in result["retained_copies"] if item["kind"] != "shared_raw_copy"]
        result["retained_copies"].append({"kind": "shared_raw_copy", "path": str(path), "sha256": _hash_file(path)})


def _retire_raw_copy(service: DocumentJobService, snapshot: dict, result: dict, *,
                     validate: Callable[[], None] | None = None) -> None:
    from row_bot import wiki_vault

    # Nothing recorded the hash of a copy from before 4.6.0, so one the person edited can't be told apart. It goes
    # aside as one that nothing but the person may ever delete.
    kind = "raw_copy" if snapshot.get("record") else "unverified_raw_copy"
    record = snapshot.get("record") or {"stored_name": snapshot.get("vault_name")}
    if not record["stored_name"]:
        if snapshot.get("by_name"):
            _leave_shared_copy(str(result["document_id"]), result)
        return
    stored_name = str(record["stored_name"])
    if pathlib.Path(stored_name).name != stored_name or "/" in stored_name or "\\" in stored_name:
        raise ValueError("Invalid document raw-copy name")
    raw_root = wiki_vault.get_vault_path() / "raw"
    raw = _contained_file(raw_root, raw_root / stored_name)
    if not snapshot["retire_raw"]:  # A Remove all that began before 5.6 left it in place.
        if raw.exists():
            _retained(result, kind, raw)
        return
    # Keep raw retirement on its own filesystem (vaults may live on another drive).
    retained = raw_root / ".row-bot-retired" / result["removal_id"] / stored_name
    _contained_file(raw_root, retained)
    expected = str(record.get("content_sha256") or "")
    pending = [path for path in retained.parent.iterdir()
               if path.name.startswith(f".{stored_name}.") and path.name.endswith(".retiring")] if retained.parent.exists() else []
    if not raw.exists() and not retained.exists() and len(pending) == 1:
        _contained_file(raw_root, pending[0])
        if expected and _hash_file(pending[0]) != expected:
            _retained(result, kind, pending[0])
            raise ValueError("Interrupted raw copy differs from its saved hash; preserve for review")
        if validate is not None:
            validate()
        os.link(pending[0], retained)
    if retained.is_file():
        _retained(result, kind, retained)
        if raw.exists() or (expected and _hash_file(retained) != expected):
            raise ValueError("Raw copy has concurrent or changed versions; preserve for review")
        return
    if not raw.exists():
        return
    if expected and _hash_file(raw) != expected:
        _retained(result, "externally_edited_raw", raw)
        if snapshot.get("keep_edited_raw"):
            return  # The person's own version now: it stays, and must not hold up removing the others.
        raise ValueError("Raw copy was externally edited; it is preserved")
    retained.parent.mkdir(parents=True, exist_ok=True)
    _contained_file(raw_root, raw)
    _contained_file(raw_root, retained)
    intermediate = retained.with_name(f".{stored_name}.{uuid.uuid4().hex}.retiring")
    if validate is not None:
        validate()
    file_replace.rename(raw, intermediate)
    _retained(result, kind, intermediate)
    if validate is not None:
        validate()
    os.link(intermediate, retained)
    _retained(result, kind, retained)
    if expected and _hash_file(retained) != expected:
        raise ValueError("Raw copy changed during retirement; its copy is preserved")


def remove_document_details(document_id: str, *, removal_id: str | None = None,
                            validate: Callable[[], None] | None = None,
                            validate_snapshot: Callable[[str, dict], None] | None = None) -> dict:
    """Remove one document through a durable, retryable owner operation.

    Returned retained-copy paths are private local evidence. API adapters must
    project safe labels, not expose these paths to another client. This function
    relies on the calling surface's existing deletion authorization.
    A document that never reached search (it failed, was cancelled or was a
    duplicate) has nothing else to remove: its finished queue row leaves the list.
    """
    return _remove_document_details(document_id, removal_id=removal_id, bulk=False,
                                     validate=validate, validate_snapshot=validate_snapshot,
                                     forget_unfinished=True)


def _remove_document_details(document_id: str, *, removal_id: str | None, bulk: bool,
                             validate: Callable[[], None] | None = None,
                             validate_snapshot: Callable[[str, dict], None] | None = None,
                             forget_unfinished: bool = False) -> dict:
    global _vector_store
    from row_bot import document_reading, knowledge_graph as kg
    from row_bot.document_index import remove_document_shard

    if not isinstance(document_id, str) or not document_id or len(document_id) > 4096:
        raise ValueError("Invalid document removal target")
    authority_error = None
    def checked():
        nonlocal authority_error
        if validate is not None:
            try:
                validate()
            except Exception as exc:
                authority_error = exc
                raise
    checks = {"validate": checked} if validate is not None else {}
    with _removal_lock:
        checked()
        service = DocumentJobService(DATA_DIR)
        intent = service.get_removal(removal_id) if removal_id else service.latest_removal(document_id)
        if intent and intent["target"] != document_id:
            raise ValueError("Removal operation belongs to a different document")
        if intent and intent["result"]["status"] == "complete" and removal_id is None:
            current = _removal_snapshot(document_id, service, bulk=bulk)
            if current["known"]:
                intent = None
        if intent is None:
            operation_id = removal_id or uuid.uuid4().hex
            snapshot = _removal_snapshot(document_id, service, bulk=bulk)
            if validate_snapshot is not None:
                validate_snapshot(document_id, snapshot)
            checked()
            intent = service.begin_removal(document_id, snapshot,
                                           _removal_result(operation_id, document_id), removal_id=operation_id)
        snapshot, result = intent["snapshot"], intent["result"]
        if result["status"] == "complete":
            return result
        result["failures"] = []
        stage = "worker"
        try:
            checked()
            try:
                job = service.get_job(document_id)
            except KeyError:
                job = None
            if job is not None and job.status not in TERMINAL_JOB_STATUSES:
                job = service.cancel_job(document_id, **checks)
                if job.status in {"indexing", "extracting"}:
                    result["status"] = "pending"
                    result["stages"]["worker"] = "pending"
                    result["failures"] = [{"stage": "worker", "code": "cancellation_pending",
                                           "message": "Waiting for active document work to acknowledge cancellation."}]
                    service.save_removal_result(result["removal_id"], result)
                    return result
            result["stages"]["worker"] = "complete"
            if not snapshot.get("entities_captured"):
                # Extraction can finish a write before acknowledging cancellation.
                # Freeze that complete work set durably before SQL/projection cleanup.
                stage = "derived_snapshot"
                if snapshot.get("index_entry") is None:
                    # A worker may publish its first generation after its last
                    # cancellation check. Its acknowledgement closes that gap.
                    current = _removal_snapshot(document_id, service, bulk=bulk)
                    if current.get("index_entry") is not None:
                        snapshot["index_entry"] = current["index_entry"]
                        snapshot["legacy"] = False
                        snapshot["known"] = True
                        if snapshot.get("record") is None:
                            snapshot["record"] = current.get("record")
                entities = {str(entity["id"]): entity for entity in snapshot["entities"]}
                for entity in kg.iter_entities_snapshot():
                    if memory_origins.holds(entity, snapshot["source"]):
                        entities[str(entity["id"])] = _captured(entity)
                snapshot["entities"] = list(entities.values())
                snapshot["entities_captured"] = True
                snapshot["known"] = bool(snapshot["known"] or entities)
                service.save_removal_snapshot(result["removal_id"], snapshot)
            if snapshot.get("record"):
                for current in service.list_document_records():
                    if str(current["document_id"]) == document_id and any(
                        current[key] != snapshot["record"][key] for key in ("stored_name", "content_sha256")
                    ):
                        raise ValueError("Document source identity changed since removal was requested")
            if not snapshot["known"]:
                if forget_unfinished and job is not None and job.status in UNFINISHED_TERMINAL_JOB_STATUSES:
                    stage = "queue"
                    checked()
                    if service.forget_unfinished_job(document_id, **checks):
                        result["stages"]["queue"] = "complete"
                        result["removed"] = True
                service.delete_document_notes(document_id, **checks)
                document_reading.forget_document(document_id)
                result["status"] = "complete"
                service.save_removal_result(result["removal_id"], result)
                removed_copies.keep(result["removal_id"])  # What was uploaded of one that couldn't be read.
                return result

            for stage in ("index", "source", "raw_copy", "derived_knowledge", "markers", "record"):
                # The vault's step runs again: its drive may have been away the first time.
                if result["stages"].get(stage) == "complete" and stage != "raw_copy":
                    continue
                checked()
                if stage == "index":
                    if snapshot["legacy"]:
                        tombstones = DOCUMENT_INDEX_DIR / "legacy_tombstones.json"
                        values = _strict_names(tombstones)
                        values.add(document_id)
                        _write_names(tombstones, values, **checks)
                        if VECTOR_STORE_DIR.exists():
                            _retained(result, "legacy_index", VECTOR_STORE_DIR)
                        # A rebuild gave it an entry of its own.
                        for entry in () if bulk else _entries_by_name(document_id, service):
                            remove_document_shard(str(entry["document_id"]), index_root=DOCUMENT_INDEX_DIR,
                                                  retirement_id=result["removal_id"], expected_entry=entry, **checks)
                    else:
                        for entry in () if bulk else _rebuilt_entries(snapshot.get("record"), service):
                            remove_document_shard(str(entry["document_id"]), index_root=DOCUMENT_INDEX_DIR,
                                                  retirement_id=result["removal_id"], expected_entry=entry, **checks)
                        remove_document_shard(document_id, index_root=DOCUMENT_INDEX_DIR,
                                              retirement_id=result["removal_id"],
                                              expected_entry=snapshot.get("index_entry"), **checks)
                        retired = DOCUMENT_INDEX_DIR / "retired" / f"{document_id}-{result['removal_id']}"
                        if retired.exists():
                            _retained(result, "document_index", retired)
                    _vector_store = None
                elif stage == "source" and snapshot.get("record"):
                    retired = service.retire_document_source(document_id, record=snapshot["record"],
                                                              retirement_id=result["removal_id"], **checks)
                    if retired:
                        # A failed earlier stage may have recorded the live
                        # source as a recovery reference. Canonical retirement
                        # has now verified its bytes at the new location.
                        previous_source = pathlib.Path(str(snapshot["record"]["staged_path"]))
                        if previous_source != retired and not previous_source.exists():
                            result["retained_copies"] = [item for item in result["retained_copies"]
                                if item != {"kind": "document_source", "path": str(previous_source)}]
                        _retained(result, "document_source", retired)
                elif stage == "raw_copy":
                    _retire_raw_copy(service, snapshot, result, **checks)
                elif stage == "derived_knowledge":
                    kg.delete_entities_by_source(snapshot["source"], retry_entities=snapshot["entities"], **checks)
                    # Something else is in these too, or may be, so they stay.
                    result["kept_memory_ids"] = _still_saved(entity["id"] for entity in snapshot["entities"])
                    # The document's own entry stands for the document: it is no memory taken from it.
                    result["derived_entities_removed"] = len(
                        {str(entity["id"]) for entity in snapshot["entities"] if not entity.get("own_entry")}
                        - set(result["kept_memory_ids"]))
                    # User-edited/unowned markdown remains intentionally recoverable.
                    from row_bot import wiki_vault
                    wiki = wiki_vault.get_vault_path() / "wiki"
                    if wiki.exists():
                        _retained(result, "wiki_external_and_recovery_copies", wiki)
                elif stage == "markers":
                    with _processed_files_lock:
                        checked()
                        names = _strict_names(PROCESSED_FILES_PATH)
                        names.discard(document_id)
                        record = snapshot.get("record")
                        # Remove all takes each listed name by itself.
                        if record and not (VECTOR_STORE_DIR.exists() if bulk
                                           else _in_old_index(str(record["original_name"]))):
                            others = service.list_document_records()
                            if not any(str(row["document_id"]) != document_id and row["original_name"] == record["original_name"]
                                       for row in others):
                                names.discard(str(record["original_name"]))
                        _write_names(PROCESSED_FILES_PATH, names, **checks)
                        # Marker writers merge durable records. Retire this row
                        # before releasing their lock so they cannot restore it.
                        service.remove_document_record(document_id, **checks)
                elif stage == "record":
                    service.remove_document_record(document_id, **checks)
                result["stages"][stage] = "complete"
                service.save_removal_result(result["removal_id"], result)
            service.delete_document_notes(document_id, **checks)
            document_reading.forget_document(document_id)
            result["removed"] = True
            result["status"] = "complete"
            _delete_retired_index(result)
            _delete_work_copy(service, document_id)
            service.save_removal_result(result["removal_id"], result)
            removed_copies.keep(result["removal_id"])
        except Exception as exc:
            result["status"] = "partial"
            result["failures"] = [{"stage": stage, "code": f"{stage}_failed", "message": str(exc)}]
            record = snapshot.get("record")
            if record:
                operation_copies = service.root / "retired" / result["removal_id"]
                if operation_copies.is_dir():
                    _retained(result, "interrupted_source_copies", operation_copies)
                for path in (service._saved_source(record["staged_path"]),
                             service.root / "retired" / result["removal_id"] / str(record["stored_name"])):
                    try:
                        service._validate_source_path(path)
                        if path.is_file():
                            _retained(result, "document_source", path)
                    except (OSError, ValueError, RuntimeError):
                        pass
            try:
                service.save_removal_result(result["removal_id"], result)
            except Exception:
                logger.warning("Document removal result could not be saved; original intent remains", exc_info=True)
            if authority_error is not None:
                raise authority_error
        return result


def clear_documents_details(*, removal_id: str | None = None,
                            validate: Callable[[], None] | None = None,
                            validate_snapshot: Callable[[str, dict], None] | None = None) -> dict:
    """Remove every document captured now, each as removing it alone does. A vault copy the person edited stays."""
    global _vector_store
    from row_bot import knowledge_graph as kg
    from row_bot.document_index import read_corpus_manifest

    authority_error = None
    def checked():
        nonlocal authority_error
        if validate is not None:
            try:
                validate()
            except Exception as exc:
                authority_error = exc
                raise
    checks = {"validate": checked} if validate is not None else {}
    with _removal_lock:
        checked()
        service = DocumentJobService(DATA_DIR)
        intent = service.get_removal(removal_id) if removal_id else service.latest_removal("*")
        if intent and removal_id is None and intent["result"]["status"] == "complete":
            intent = None
        if intent and intent["target"] != "*":
            raise ValueError("Removal operation is not a bulk document clear")
        if intent is None:
            identifiers = {str(row["document_id"]) for row in service.list_document_records()}
            identifiers.update(job.id for job in service.list_jobs() if job.status not in TERMINAL_JOB_STATUSES)
            identifiers.update(_strict_names(PROCESSED_FILES_PATH))
            for entry in read_corpus_manifest(DOCUMENT_INDEX_DIR)["documents"]:
                if not isinstance(entry, dict):
                    raise ValueError("Invalid corpus document entry")
                identifiers.add(str(entry["document_id"]))
            identifiers.update(str(entity["source"])[len("document:"):]
                               for entity in kg.iter_entities_snapshot()
                               if str(entity.get("source", "")).startswith("document:"))
            operation_id = removal_id or uuid.uuid4().hex
            snapshot = {"documents": sorted(identifiers),
                        "legacy_revision": _legacy_index_revision(VECTOR_STORE_DIR),
                        "batches": [batch.id for batch in service.list_batches(include_finished=False)]}
            if validate_snapshot is not None:
                validate_snapshot("*", snapshot)
            checked()
            intent = service.begin_removal("*", snapshot,
                                           _removal_result(operation_id, "*"), removal_id=operation_id)
        result = intent["result"]
        if result["status"] == "complete":
            return result
        stage = "bulk_removal"
        try:
            for batch_id in intent["snapshot"].get("batches", []):
                try:
                    checked()
                    service.cancel_batch(batch_id, **checks)
                except KeyError:
                    pass
            result["failures"] = []
            result["derived_entities_removed"], result["kept_memory_ids"] = 0, []
            pending = False
            for identifier in intent["snapshot"]["documents"]:
                child_id = uuid.uuid5(uuid.UUID(result["removal_id"]), identifier).hex
                checked()
                child = _remove_document_details(identifier, removal_id=child_id, bulk=True,
                                                   validate=checked if validate is not None else None,
                                                   validate_snapshot=validate_snapshot)
                result["stages"][identifier] = child["status"]
                result["derived_entities_removed"] += child["derived_entities_removed"]
                result["kept_memory_ids"] = _still_saved((*result["kept_memory_ids"], *child.get("kept_memory_ids", ())))
                for retained in child["retained_copies"]:
                    if retained not in result["retained_copies"]:
                        result["retained_copies"].append(retained)
                result["failures"].extend(child["failures"])
                pending = pending or child["status"] == "pending"
                service.save_removal_result(result["removal_id"], result)
            # The last document that could use a shared copy took it aside.
            result["retained_copies"] = [item for item in result["retained_copies"]
                                         if item["kind"] != "shared_raw_copy" or pathlib.Path(item["path"]).exists()]
            if result["failures"]:
                result["status"] = "pending" if pending else "partial"
            else:
                try:
                    checked()
                    retained = VECTOR_STORE_DIR.with_name(f"{VECTOR_STORE_DIR.name}.retired-{result['removal_id']}")
                    expected_legacy = intent["snapshot"].get("legacy_revision")
                    if expected_legacy is None:
                        if VECTOR_STORE_DIR.exists():
                            _retained(result, "legacy_index_created_after_request", VECTOR_STORE_DIR)
                    elif VECTOR_STORE_DIR.exists():
                        if _legacy_index_revision(VECTOR_STORE_DIR) != expected_legacy:
                            raise ValueError("Legacy index changed since this clear was requested")
                        if retained.exists():
                            raise ValueError("Both live and retired legacy indexes exist; preserve for review")
                        checked()
                        file_replace.rename(VECTOR_STORE_DIR, retained)
                        if _legacy_index_revision(retained) != expected_legacy:
                            if not VECTOR_STORE_DIR.exists():
                                file_replace.rename(retained, VECTOR_STORE_DIR)
                            raise ValueError("Legacy index changed during retirement; preserve for review")
                    elif not retained.exists() or _legacy_index_revision(retained) != expected_legacy:
                        raise ValueError("Captured legacy index is missing or changed; preserve for review")
                    if expected_legacy is not None and retained.exists():
                        result["retained_copies"] = [item for item in result["retained_copies"]
                                                     if item != {"kind": "legacy_index", "path": str(VECTOR_STORE_DIR)}]
                        _retained(result, "legacy_index", retained)
                    result["status"] = "complete"
                    result["removed"] = bool(intent["snapshot"]["documents"] or expected_legacy is not None)
                    _vector_store = None
                except Exception as exc:
                    if authority_error is not None:
                        raise authority_error
                    if retained.exists() and not VECTOR_STORE_DIR.exists():
                        result["retained_copies"] = [item for item in result["retained_copies"]
                                                     if item != {"kind": "legacy_index", "path": str(VECTOR_STORE_DIR)}]
                        _retained(result, "legacy_index", retained)
                    result["status"] = "partial"
                    result["failures"] = [{"stage": "legacy_index", "code": "legacy_index_failed", "message": str(exc)}]
            service.save_removal_result(result["removal_id"], result)
            if result["status"] == "complete":
                removed_copies.keep(result["removal_id"])
        except Exception as exc:
            result["status"] = "partial"
            result["failures"].append({"stage": stage, "code": "bulk_removal_failed", "message": str(exc)})
            try:
                service.save_removal_result(result["removal_id"], result)
            except Exception:
                logger.warning("Bulk removal result could not be saved; its intent remains", exc_info=True)
            if authority_error is not None:
                raise authority_error

        return result


def remove_document(document_id: str) -> bool:
    """Compatibility removal entry point for existing callers."""
    result = remove_document_details(document_id)
    if result["status"] != "complete":
        raise RuntimeError(f"Document removal is {result['status']}; retry removal {result['removal_id']}")
    return bool(result["removed"])


def _hash_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            data = handle.read(1024 * 1024)
            if not data:
                break
            digest.update(data)
    return digest.hexdigest()


class DocumentRebuildRefused(ValueError):
    """Why a rebuild stopped with search left as it was, in plain words, and what the person can do."""

    def __init__(self, missing: Iterable[str] = (), *, vault_found: bool = True, by_name: bool = False):
        names = sorted({_short_name(name) for name in missing}, key=str.casefold)
        if not vault_found:
            self.detail = "Row-Bot can't find your wiki vault's folder, so search was left as it was."
            self.fix = "Connect its drive, or choose the folder again in Settings › Memory & documents."
        elif not names:
            self.detail = "The wiki vault has no copies Row-Bot can read, so search was left as it was."
            self.fix = "Put readable copies back in the vault's raw folder, then rebuild."
        else:
            shown = names[:_NAMES_SHOWN]
            more = len(names) - len(shown)
            said = ", ".join(f"“{name}”" for name in shown) + (f" and {more} more" if more else "")
            self.detail = f"Row-Bot has no readable copy of {said}, so search was left as it was."
            # Adding a document that is still in the library again is skipped as a duplicate, so removing comes first.
            # One from before 4.6.0 is known only by its name (*by_name*), and a copy with that name is enough.
            self.fix = (f"Put a copy of {'it' if len(names) == 1 else 'each'} in your wiki vault's raw folder, "
                        "then rebuild." if by_name else
                        "Remove it in Knowledge › Documents, then rebuild. If you still have the file, add it again."
                        if len(names) == 1 else
                        "Remove them in Knowledge › Documents, then rebuild. If you still have the files, add them again.")
        super().__init__(f"{self.detail} {self.fix}")


_NAMES_SHOWN = 3


def _short_name(name: str) -> str:
    plain = " ".join(str(name).split())
    return plain if len(plain) <= 40 else f"{plain[:25].rstrip()}…{plain[-12:].lstrip()}"


class _UnreadableCopy(ValueError):
    """One copy of a document has no text Row-Bot can read; another copy may."""


def _copy_chunks(path: pathlib.Path, metadata: dict[str, Any]) -> Iterator[Document]:
    """A copy's chunks, with a failure to read it told apart from one of the search model."""
    try:
        yield from iter_document_chunks(path, metadata)
    except Exception as exc:
        raise _UnreadableCopy(path.name) from exc


def _readable(path: pathlib.Path) -> bool:
    try:
        return next(_copy_chunks(path, {}), None) is not None
    except _UnreadableCopy:
        return False


def _indexed_chunks(chunks: Iterable[Document], metadata: dict[str, Any]) -> Iterator[Document]:
    """The chunks an index already has of a document, as new ones to embed again."""
    try:
        for number, chunk in enumerate(chunks):
            yield Document(page_content=chunk.page_content,
                           metadata={"chunk_index": number, **(chunk.metadata or {}), **metadata})
    except Exception as exc:
        raise _UnreadableCopy(str(metadata.get("stored_name"))) from exc


def _left_by_a_removal(path: pathlib.Path, left_behind: dict[str, tuple[float, str | None, bool]],
                       by_copy: dict[str, str]) -> bool:
    """Whether this is the copy a removal left in the vault's ``raw`` (``removed_names``), and not one the person has
    put there since. *by_copy*: the listed documents known only by name, by the copy each would have."""
    asked, content_hash, shared = left_behind.get(path.name.casefold(), (0.0, None, False))
    if path.name in by_copy and not shared:
        return False  # The one listed document with this name; a file moved here keeps its old dates.
    if content_hash and _hash_file(path) != content_hash:
        return False
    info = path.stat()
    return max(getattr(info, "st_birthtime", info.st_ctime), info.st_mtime) < asked


def _raw_details(path: pathlib.Path) -> pathlib.Path:
    """What Row-Bot saved about a file in the vault's ``raw``."""
    return path.parent / ".metadata" / f"{path.name}.json"


def _marked_removed(path: pathlib.Path) -> bool:
    """Whether the backup this file came from says a removal held it back (``vault_copies_for_a_backup``)."""
    try:
        saved = json.loads(_raw_details(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(saved, dict) or saved.get("removed") is not True:
        return False
    return not saved.get("removed_sha256") or saved["removed_sha256"] == _hash_file(path)


def vault_copies_for_a_backup(raw_dirs: Iterable[pathlib.Path]) -> tuple[set[pathlib.Path], dict[pathlib.Path, bytes]]:
    """What a backup does with files in the vault's ``raw`` whose document the person removed.

    The list of removals (``document_ingestion``) isn't in a backup, so on another computer nothing else could keep
    them out of search. First what isn't written: a copy that still is the document's, and what Row-Bot saved about a
    removed document. Then files that are, each with the details to write for it: one the person edited, or one that
    may be another's, is theirs to keep, and a rebuild leaves it out by those details (``_marked_removed``)."""
    service = DocumentJobService(DATA_DIR)
    removed, removed_ids = service.removed_hashes(), service.removed_document_ids()
    listed: dict[str, set[str]] = {}
    for row in service.list_document_records():
        if str(row["document_id"]) not in removed_ids:
            listed.setdefault(str(row["stored_name"]), set()).add(str(row["content_sha256"]))
    _unfinished, left_behind = service.removed_names()
    try:
        names = _strict_names(PROCESSED_FILES_PATH)
    except ValueError:
        names = set()  # Damaged: a copy that may be a removed document's is then marked, never left out.
    by_copy = {copy: name for name in names if (copy := _vault_name(name, names))}
    left_out: set[pathlib.Path] = set()
    marked: dict[pathlib.Path, bytes] = {}
    for raw_dir in raw_dirs:
        for path in raw_dir.iterdir() if raw_dir.is_dir() else ():
            if path.is_symlink() or not path.is_file():
                continue
            details: dict[str, Any] = {"stored_name": path.name, "removed": True}
            try:
                if path.name in removed:
                    content_hash = _hash_file(path)
                    if content_hash in listed.get(path.name, ()):
                        continue  # Another document's, which has the same stored name.
                    if content_hash in removed[path.name]:
                        left_out.add(path)
                        continue
                elif path.name not in listed and (_marked_removed(path)
                                                  or _left_by_a_removal(path, left_behind, by_copy)):
                    details["removed_sha256"] = _hash_file(path)
                else:
                    continue
            except OSError:  # In use, say. The backup may still get it, so it is marked, whatever it holds.
                logger.warning("A removed document's copy in the vault couldn't be compared for the backup")
            marked[path] = json.dumps(details, ensure_ascii=False).encode("utf-8")
        for name in removed.keys() - listed.keys():
            if raw_dir / name not in marked:
                left_out.add(_raw_details(raw_dir / name))
    return left_out, marked


def rebuild_vector_store_from_vault() -> int:
    """Rebuild the index of every document in the library, and of the person's own files in the vault's ``raw``.

    Each document is read from its copy in the vault, or from the source Row-Bot keeps of it (only while its size and
    hash match the record). With neither, the text search already has of it is indexed again, if that is all of it,
    or else the text an earlier index has: rebuilds until 5.6 could leave a document's last text in the one they
    replaced (``earlier_indexes``). A document from before 4.6.0 that left the library that way comes back to it.
    Every document in the library is in the new index, or this raises
    ``DocumentRebuildRefused``. The new index is built aside and published in one step, so a refusal, a failure or a
    crash leaves the old one in use.

    Each keeps its document's id, so removing the document finds it. The copy of a document the person removed is
    left out: Remove all kept those in ``raw`` before 5.6, and a copy they edited stays there. So is one that came
    with a backup and is marked as such (``vault_copies_for_a_backup``). A document added
    while this runs stays in search. Returns how many documents the index has: 0 when there are none at all."""
    from row_bot import earlier_indexes
    from row_bot.document_index import (
        build_unpublished_document,
        initialize_index,
        legacy_chunks,
        publish_document,
        published_chunks,
        read_corpus_manifest,
        remove_document_shard,
        replace_corpus,
    )

    try:
        import row_bot.wiki_vault as wiki_vault

        raw_dir, vault_on = wiki_vault.get_vault_path() / "raw", wiki_vault.is_enabled()
    except Exception:
        raw_dir, vault_on = DATA_DIR / "vault" / "raw", False

    service = DocumentJobService(DATA_DIR)
    removed, removed_ids = service.removed_stored_names(), service.removed_document_ids()
    everything = service.list_document_records()
    records = [row for row in everything if str(row["document_id"]) not in removed_ids]
    recorded = Counter(str(row["stored_name"]) for row in everything)
    unfinished, left_behind = service.removed_names()
    # Documents from before 4.6.0 are known only by name.
    names = _strict_names(PROCESSED_FILES_PATH) - {str(row["original_name"]) for row in everything} - unfinished
    by_copy = {copy: name for name in names if (copy := _vault_name(name, names))}

    own_files = [path for path in sorted(raw_dir.iterdir() if raw_dir.is_dir() else (),
                                         key=lambda item: item.name.casefold())
                 if path.is_file() and path.suffix.lower() in DocumentLoader.supported_file_types
                 and path.name not in recorded and path.name not in removed
                 and not _left_by_a_removal(path, left_behind, by_copy) and not _marked_removed(path)]
    # In search without a record: read from the vault by a rebuild on another computer, say.
    known = {str(row["document_id"]) for row in records} | {job.id for job in service.list_jobs()}
    entries = read_corpus_manifest(DOCUMENT_INDEX_DIR)["documents"]
    unlisted = [entry for entry in entries
                if entry.get("document_id") not in known and entry.get("stored_name") not in recorded.keys() | removed
                and entry.get("original_name") not in names]
    vault_found = raw_dir.parent.is_dir()

    # Which copy of each document can be read, before the search model does any work.
    missing: list[str] = []
    copies: dict[str, list[pathlib.Path]] = {}
    indexed: dict[str, dict[str, Any]] = {}  # The entries whose text in search stands in for a copy.
    earlier = earlier_indexes.last_texts(DATA_DIR)
    earlier_roots: dict[str, pathlib.Path] = {}  # Where the entry is, when it's in an earlier index.

    def text_in_search(entry: dict[str, Any] | None, root: pathlib.Path = DOCUMENT_INDEX_DIR) -> bool:
        try:
            return entry is not None and any([True for _ in published_chunks(entry, index_root=root)])
        except Exception:
            logger.warning("A document's text in search isn't complete", exc_info=True)
            return False

    for row in records:
        vault_copy = raw_dir / str(row["stored_name"])
        # An edited copy counts as the document's, unless another document has had the same stored name: then only
        # its bytes tell whose it is.
        shared = recorded[vault_copy.name] > 1 or vault_copy.name in removed
        found = [vault_copy] if (vault_copy.is_file()
                                 and (not shared or _hash_file(vault_copy) == row["content_sha256"])
                                 and _readable(vault_copy)) else []
        kept = service.kept_source(row)
        if kept is not None and (found or _readable(kept)):
            found.append(kept)
        copies[str(row["document_id"])] = found
        if not found:
            entry = next((item for item in entries if item.get("document_id") == row["document_id"]), None)
            before = next((item for item in earlier if item.entry is not None and
                           (item.entry.get("document_id") == row["document_id"]
                            or (recorded[row["stored_name"]] == 1 and item.entry.get("stored_name") == row["stored_name"]))
                           and text_in_search(item.entry, item.root)), None)
            if text_in_search(entry):
                indexed[str(row["document_id"])] = entry
            elif before is not None:
                indexed[str(row["document_id"])] = before.entry
                earlier_roots[str(row["document_id"])] = before.root
            else:
                missing.append(str(row["original_name"]))
    # One known only by name is in the vault, or else in the index a rebuild made of it, or in the one from before.
    claimed = {pathlib.PureWindowsPath(name).name.casefold() for name in names}  # Two names may share one copy.
    own_files = [path for path in own_files if path.name.casefold() not in claimed
                 or (path.name in by_copy and _readable(path))]
    without_copy = names - {by_copy[path.name] for path in own_files if path.name in by_copy}
    for name in sorted(without_copy):
        entry = next((item for item in entries if item.get("document_id") not in known
                      and item.get("original_name") == name), None)
        if text_in_search(entry):
            indexed[name] = entry
    old_text: dict[str, list[Document]] = {}
    taken_out = _strict_names(DOCUMENT_INDEX_DIR / "legacy_tombstones.json")
    if without_copy - indexed.keys():
        try:
            if VECTOR_STORE_DIR.exists():
                old_text = legacy_chunks(without_copy - indexed.keys() - taken_out, legacy_root=VECTOR_STORE_DIR)
            # Removing a newer document left its name listed before 5.6: with no text of an old one, nothing is there.
            without_copy -= service.recorded_names() - indexed.keys() - old_text.keys()
        except Exception:
            logger.warning("The document index from before 4.6.0 couldn't be read", exc_info=True)
    missing_names = sorted(without_copy - indexed.keys() - old_text.keys())
    # One a rebuild until 5.6 took from the library, although nobody removed it, unless a newer one has its name.
    not_back = names | unfinished | {str(row["original_name"]) for row in everything}
    back = {item.name: item.root for item in reversed(earlier) if item.entry is None and item.name not in not_back}
    for root in set(back.values()):
        old_text |= legacy_chunks({name for name in back if back[name] == root}, legacy_root=root)
    returned = back.keys()
    without_copy |= returned
    if (missing or missing_names or unlisted) and not vault_found and (vault_on or unlisted):
        raise DocumentRebuildRefused([*missing, *missing_names], vault_found=False)
    if missing or missing_names:
        raise DocumentRebuildRefused(missing or missing_names, by_name=not missing)

    rebuild_id = uuid.uuid4().hex
    temp_root = DOCUMENT_INDEX_DIR.with_name(f"{DOCUMENT_INDEX_DIR.name}.rebuild-{rebuild_id}")
    temp_work = DATA_DIR / "document_ingestion" / "work" / f"rebuild-{rebuild_id}"
    published: dict[str, str] = {}  # Each document's stored name by its id.
    named: dict[str, str] = {}  # The name of each published document that has only that.

    def index(document_id: str, stored_name: str, original_name: str, content_hash: str,
              source: pathlib.Path | Iterable[Document]) -> bool:
        work_document_dir = temp_work / document_id
        if work_document_dir.exists():
            shutil.rmtree(work_document_dir)
        try:
            read = _copy_chunks if isinstance(source, pathlib.Path) else _indexed_chunks
            chunks = read(source, {
                "source": original_name,
                "original_name": original_name,
                "stored_name": stored_name,
                "document_id": document_id,
                "content_sha256": content_hash,
            })
            first = next(chunks, None)
            if first is None:
                raise _UnreadableCopy(stored_name)
            manifest = build_unpublished_document(
                document_id=document_id,
                original_name=original_name,
                stored_name=stored_name,
                content_sha256=content_hash,
                chunks=itertools.chain([first], chunks),
                work_document_dir=work_document_dir,
                embedding=get_embedding_model(),
                embedding_metadata=active_embedding_metadata(),
            )
        except _UnreadableCopy:
            logger.warning("A document's copy has no text that can be read: %s", stored_name)
            return False
        publish_document(work_document_dir, manifest, index_root=temp_root)
        published[document_id] = stored_name
        return True

    try:
        initialize_index(temp_root)
        for row in records:
            document_id, stored_name = str(row["document_id"]), str(row["stored_name"])
            if entry := indexed.get(document_id):
                done = index(document_id, stored_name, str(row["original_name"]), str(entry["content_sha256"]),
                             published_chunks(entry, index_root=earlier_roots.get(document_id, DOCUMENT_INDEX_DIR)))
            else:
                done = any(index(document_id, stored_name, str(row["original_name"]), _hash_file(path), path)
                           for path in copies[document_id])
            if not done and document_id not in service.removed_document_ids():
                missing.append(str(row["original_name"]))
        for name in sorted(without_copy):
            stored_name = pathlib.PureWindowsPath(name).name
            if entry := indexed.get(name):
                document_id, content_hash = str(entry["document_id"]), str(entry["content_sha256"])
                chunks: Iterable[Document] = published_chunks(entry, index_root=DOCUMENT_INDEX_DIR)
            else:
                chunks = old_text.pop(name)
                content_hash = hashlib.sha256("\n".join(chunk.page_content for chunk in chunks).encode(
                    "utf-8", "replace")).hexdigest()
                document_id = uuid.uuid5(uuid.NAMESPACE_URL, f"row-bot:{name}:{content_hash}").hex
            if index(document_id, stored_name, name, content_hash, chunks):
                named[document_id] = name
            elif name not in returned:  # Without it this library is as it was, and the earlier index still stays.
                missing_names.append(name)
        for path in own_files:
            content_hash = _hash_file(path)
            try:
                metadata = json.loads(_raw_details(path).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                metadata = None
            called = metadata.get("original_name") if isinstance(metadata, dict) else None
            document_id = uuid.uuid5(uuid.NAMESPACE_URL, f"row-bot:{path.name}:{content_hash}").hex
            by_name = by_copy.get(path.name)
            if not index(document_id, path.name, by_name or str(called or path.name), content_hash, path):
                if by_name:
                    missing_names.append(by_name)
            elif by_name:
                named[document_id] = by_name
        if missing_names and not missing:
            raise DocumentRebuildRefused(missing_names, by_name=True)
        # An old index with nothing listed is a lost list, unless the person removed what was in it.
        if missing or (not published and (own_files or (VECTOR_STORE_DIR.exists() and not taken_out))):
            raise DocumentRebuildRefused(missing)

        with _removal_lock:
            # What the person removed while this ran must not come back with it, and what they added must stay.
            removed, removed_ids = service.removed_stored_names(), service.removed_document_ids()
            listed = {str(row["document_id"]) for row in records}
            still_named = (_strict_names(PROCESSED_FILES_PATH) | (returned - removed_ids)) - service.removed_names()[0]
            for document_id in [item for item, name in published.items()
                                if item in removed_ids or (item in named and named[item] not in still_named)
                                or (item not in listed and name in removed)]:
                remove_document_shard(document_id, index_root=temp_root)
                del published[document_id]
            current = [row for row in service.list_document_records() if str(row["document_id"]) not in removed_ids]
            adding = {job.id for job in service.list_jobs()
                      if job.status in {"indexing", "searchable", "extracting"} and job.id not in removed_ids}
            added = {str(row["document_id"]): str(row["original_name"]) for row in current
                     if str(row["document_id"]) not in published}
            total = replace_corpus(
                temp_root,
                index_root=DOCUMENT_INDEX_DIR,
                backup_root=DOCUMENT_INDEX_DIR.with_name(f"{DOCUMENT_INDEX_DIR.name}.rebuild-backup-{rebuild_id}"),
                keep=adding | added.keys(),
                required=added.keys(),
                refused=lambda ids: DocumentRebuildRefused(added[item] for item in ids),
            )
            # A document known only by name stays in the library by it.
            with _processed_files_lock:
                if stay := {name for item, name in named.items() if item in published}:
                    _write_names(PROCESSED_FILES_PATH, stay)
                else:
                    clear_processed_files()
        if aside := _recoverable_retire(VECTOR_STORE_DIR, "legacy-backup"):
            try:
                _write_names(aside / earlier_indexes.LISTED, names)
            except OSError:
                logger.warning("The names an earlier search index was kept with couldn't be saved", exc_info=True)
        if from_text := len(indexed.keys() | without_copy):
            logger.info("Rebuilt %d documents from the text search had of them", from_text)
        global _vector_store
        _vector_store = None
        return total
    finally:
        if temp_root.exists():
            shutil.rmtree(temp_root)
        if temp_work.exists():
            shutil.rmtree(temp_work)
        release_document_embedding_resources("document vector rebuild")
