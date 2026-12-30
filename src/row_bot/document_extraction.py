"""Bounded, checkpointed knowledge extraction for durable document jobs."""

from __future__ import annotations

import io
import json
import pathlib
import re
import shutil
import threading
import hashlib
import os
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Callable, Iterable, Iterator
from types import SimpleNamespace
from typing import Any, BinaryIO

from langchain_core.documents import Document

from row_bot.document_jobs import (
    REDUCTION_GROUP_SIZE,
    DocumentCancelled,
    DocumentJob,
    DocumentJobService,
)
from row_bot import memory_switch
from row_bot.log_redaction import memory_logger

logger = memory_logger(__name__)

# Map windows scale with the model (WP C3, F49): a quarter of its usable input,
# at most 60K characters, so a long document takes far fewer map calls while
# every character is still read. A small or unknown context keeps the 6K window
# every model has always handled, and the overlap stays the same share. A job
# keeps the windows it started with, because its saved map summaries are
# numbered by them.
LEGACY_WINDOW_SIZE = 6_000
LEGACY_WINDOW_OVERLAP = 500
MAX_WINDOW_CHARS = 60_000
_WINDOW_INPUT_SHARE = 0.25
_CHARS_PER_TOKEN = 4
_WINDOW_SIZE = LEGACY_WINDOW_SIZE
_WINDOW_OVERLAP = LEGACY_WINDOW_OVERLAP
_state_lock = threading.Lock()
_active_extraction: dict[str, Any] | None = None
_worker_policy: ContextVar[Any] = ContextVar("document_extraction_worker_policy", default=None)


@contextmanager
def captured_extraction_policy(policy):
    """Use one admitted worker's LLM and source authority through nested helpers."""
    policy.validate()
    token = _worker_policy.set(policy)
    try:
        yield
    finally:
        _worker_policy.reset(token)


def _strict_effects():
    policy = _worker_policy.get()
    if policy is None:
        return {}
    policy.validate()
    return {"validate":policy.validate}


def get_extraction_status() -> dict[str, Any] | None:
    """Compatibility status view backed by the durable job service."""
    try:
        summary = DocumentJobService().active_summary()
        active = summary.get("active")
        if isinstance(active, dict) and active.get("status") == "extracting":
            return {
                "file": active.get("original_name", ""),
                "progress": active.get("extraction_progress_current", 0),
                "total": active.get("extraction_progress_total", 0),
                "entities": 0,
                "phase": active.get("stage", "knowledge_map"),
                "job_id": active.get("id", ""),
            }
    except Exception:
        logger.debug("Durable extraction status unavailable", exc_info=True)
    with _state_lock:
        return dict(_active_extraction) if _active_extraction else None


def get_queue_length() -> int:
    try:
        return int(DocumentJobService().active_summary()["remaining"])
    except Exception:
        return 0


def stop_extraction() -> bool:
    try:
        active = DocumentJobService().active_summary().get("active")
        if isinstance(active, dict) and active.get("status") == "extracting":
            DocumentJobService().cancel_job(str(active["id"]))
            return True
    except Exception:
        logger.debug("Could not cancel durable extraction", exc_info=True)
    return False


def iter_extraction_windows(
    pages: Iterable[Document],
    *,
    window_size: int = _WINDOW_SIZE,
    overlap: int = _WINDOW_OVERLAP,
) -> Iterator[str]:
    """Yield rolling windows while retaining at most one bounded buffer."""
    if window_size <= 0 or overlap < 0 or overlap >= window_size:
        raise ValueError("Invalid extraction window bounds")
    buffer = ""
    for page in pages:
        content = getattr(page, "page_content", "")
        if not isinstance(content, str) or not content:
            continue
        offset = 0
        while offset < len(content):
            room = window_size - len(buffer)
            take = min(room, len(content) - offset)
            buffer += content[offset : offset + take]
            offset += take
            if len(buffer) == window_size:
                yield buffer
                buffer = buffer[-overlap:] if overlap else ""
    if buffer:
        yield buffer


def map_window_for(usable_input_tokens: int | None) -> tuple[int, int]:
    """``(window, overlap)`` in characters for a model that takes this much input."""
    try:
        tokens = int(usable_input_tokens or 0)
    except (TypeError, ValueError):
        tokens = 0
    if tokens <= 0:
        return LEGACY_WINDOW_SIZE, LEGACY_WINDOW_OVERLAP
    size = int(tokens * _CHARS_PER_TOKEN * _WINDOW_INPUT_SHARE)
    size = max(LEGACY_WINDOW_SIZE, min(MAX_WINDOW_CHARS, size))
    return size, size * LEGACY_WINDOW_OVERLAP // LEGACY_WINDOW_SIZE


def _usable_input_tokens() -> int | None:
    """Usable input of the model this extraction calls: the admitted worker's, else the default model's."""
    policy = _worker_policy.get()
    if policy is not None:
        return getattr(policy, "usable_input_tokens", None)
    try:
        from row_bot.models import get_context_policy
        from row_bot.providers.background import background_model_ref

        model_ref = background_model_ref("document")
        return get_context_policy(model_ref, allow_probe=False).usable_input_tokens if model_ref else None
    except Exception:
        logger.debug("Document map window: the model's context is unknown", exc_info=True)
        return None


def _job_map_window(job: DocumentJob, service: Any) -> tuple[int, int]:
    """The windows this job maps with: chosen when it starts, kept for every resume."""
    saved_plan = getattr(service, "map_window_plan", None)
    saved = saved_plan(job.id) if callable(saved_plan) else None
    if saved:
        return saved
    if service.last_map_window(job.id) >= 0:
        # Started before windows scaled: its saved summaries are numbered by 6K
        # windows, so it finishes with them rather than skipping or repeating text.
        plan = (LEGACY_WINDOW_SIZE, LEGACY_WINDOW_OVERLAP)
    else:
        plan = map_window_for(_usable_input_tokens())
    record = getattr(service, "record_map_window_plan", None)
    return record(job.id, *plan) if callable(record) else plan


def _split_into_windows(
    text: str,
    window_size: int = _WINDOW_SIZE,
    overlap: int = _WINDOW_OVERLAP,
) -> list[str]:
    """Legacy test/helper API; durable extraction uses the iterator above."""
    return list(
        iter_extraction_windows(
            [Document(page_content=text)],
            window_size=window_size,
            overlap=overlap,
        )
    )


def _llm_call(prompt: str) -> str:
    policy = _worker_policy.get()
    if policy is None:
        # Nobody reviewed this (no captured policy): a background call on the default model at its
        # lowest effort (WP C1/C3), and only while that model runs on this computer.
        from langchain_core.messages import HumanMessage
        from row_bot.providers.background import background_model_ref, invoke_background
        from row_bot.providers.resolution import where_a_model_runs

        if where_a_model_runs(background_model_ref("document"))[0] != "local":
            raise PermissionError("document_reading_asks")
        return invoke_background("document", [HumanMessage(content=prompt)])
    policy.validate()
    raw = policy.invoke(prompt) or ""
    policy.validate()
    if isinstance(raw, list):
        parts: list[str] = []
        for block in raw:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
            elif isinstance(block, str):
                parts.append(block)
        raw = "\n".join(parts)
    if not isinstance(raw, str):
        raw = str(raw) if raw else ""
    raw = re.sub(r"<think>.*?</think>", "", raw.strip(), flags=re.DOTALL)
    return re.sub(r"</?think>", "", raw).strip()


def map_summary_length(section_chars: int) -> str:
    """How long a map summary of a section this size should be (WP C3).

    3-5 sentences for each ~6,000 characters, so a larger window keeps the
    detail per source character that 6K windows had. At the 60K cap that is
    30-50 sentences (about 1.5K tokens), inside every provider's default reply
    allowance (C1 sets no cap for document calls). The reduce step keeps its
    prompt: one call still takes at most 8 inputs, either map summaries (about
    a tenth of their section each, so under one window in all) or 300-600 word
    articles as before, and writes one 300-600 word article.
    """
    units = max(1, round(max(0, int(section_chars)) / LEGACY_WINDOW_SIZE))
    if units == 1:
        return "3-5 sentences, in one paragraph."
    return (f"{3 * units}-{5 * units} sentences, in short paragraphs: about 3-5 sentences "
            f"for each 6,000 characters of the section.")


def _map_summarize_window(
    text: str,
    title: str,
    section_num: int,
    total_sections: int,
) -> str:
    from row_bot.prompts import DOC_MAP_PROMPT

    prompt = DOC_MAP_PROMPT.format(
        summary_length=map_summary_length(len(text)),
        document_title=title,
        section_number=section_num,
        total_sections=total_sections or "unknown",
        document_text=text,
    )
    return _llm_call(prompt)


def _reduce_summaries(title: str, summaries: list[str]) -> str:
    """Reduce one fixed, small group of summaries."""
    from row_bot.prompts import DOC_REDUCE_PROMPT

    joined = "\n\n".join(
        f"[Section {index}] {summary}"
        for index, summary in enumerate(summaries, 1)
        if summary.strip()
    )
    if not joined:
        return ""
    return _llm_call(
        DOC_REDUCE_PROMPT.format(
            document_title=title,
            section_summaries=joined,
        )
    )


def _extract_from_summary(title: str, summary: str) -> list[dict[str, Any]]:
    try:
        from row_bot.prompts import DOC_EXTRACT_PROMPT
        import row_bot.knowledge_graph as kg

        raw = _llm_call(
            DOC_EXTRACT_PROMPT.format(
                document_title=title,
                document_summary=summary,
            )
        )
        json_text = kg.extract_json_block(raw, "[")
        data = json.loads(json_text) if json_text else []
        if not isinstance(data, list):
            return []
        return [
            entry
            for entry in data
            if isinstance(entry, dict)
            and (
                (
                    entry.get("category")
                    and entry.get("subject")
                    and entry.get("content")
                )
                or (
                    entry.get("relation_type")
                    and entry.get("source_subject")
                    and entry.get("target_subject")
                )
            )
        ]
    except Exception as exc:
        logger.warning("Document entity extraction failed: %s", exc)
        return []


def _cross_window_dedup(all_extracted: list[dict]) -> list[dict]:
    entities_by_subject: dict[str, dict] = {}
    relations: list[dict] = []
    for entry in all_extracted:
        if entry.get("relation_type"):
            relations.append(entry)
            continue
        subject = str(entry.get("subject") or "").strip()
        if not subject:
            continue
        key = subject.casefold()
        if key not in entities_by_subject:
            entities_by_subject[key] = dict(entry)
            continue
        existing = entities_by_subject[key]
        old_content = str(existing.get("content") or "")
        new_content = str(entry.get("content") or "")
        if new_content and new_content.casefold() not in old_content.casefold():
            existing["content"] = f"{old_content}. {new_content}".replace(". . ", ". ")
    return list(entities_by_subject.values()) + relations


def _copy_to_vault_raw(
    file_path: str,
    stored_name: str,
    *,
    original_name: str | None = None,
    document_id: str = "",
    validate: Callable[[], None] | None = None,
    expected_sha256: str | None = None,
) -> pathlib.Path | None:
    """Copy by collision-safe stored name and retain original display metadata."""
    if validate is not None:
        return _strict_copy_to_vault_raw(file_path, stored_name, original_name=original_name,
            document_id=document_id, validate=validate, expected_sha256=expected_sha256)
    try:
        import row_bot.wiki_vault as wiki_vault

        if not wiki_vault.is_enabled():
            return None
        if wiki_vault.folder_is_away():
            wiki_vault.wait_for_folder([document_id] if document_id else [])
            return None
        raw_dir = wiki_vault.get_vault_path() / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        destination = raw_dir / stored_name
        if not destination.exists():
            shutil.copy2(file_path, destination)
        metadata_dir = raw_dir / ".metadata"
        metadata_dir.mkdir(parents=True, exist_ok=True)
        metadata_path = metadata_dir / f"{stored_name}.json"
        metadata_path.write_text(
            json.dumps(
                {
                    "document_id": document_id,
                    "original_name": original_name or stored_name,
                    "stored_name": stored_name,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return destination
    except Exception:
        logger.debug("Document vault raw copy skipped", exc_info=True)
        return None


def copy_waiting_document(document_id: str) -> bool:
    """Copy a document added while the vault's folder wasn't there. False when it has to wait longer; one removed
    since, or whose file is gone or isn't as it was added, waits for nothing."""
    from row_bot import wiki_vault
    from row_bot.document_jobs import DocumentJobService

    service = DocumentJobService()
    if document_id in service.removed_document_ids():
        return True
    try:
        job = service.get_job(document_id)
    except KeyError:
        return True
    source = service.completed_root / job.id / job.stored_name
    if not source.is_file():
        source = pathlib.Path(job.staged_path)
    if not source.is_file():
        return True
    raw = wiki_vault.get_vault_path() / "raw"
    details = _raw_copy_details(job.stored_name, job.original_name, job.id, job.content_sha256)
    try:
        # What a copy cut off when Row-Bot was closed left behind would stop every later one.
        with source.open("rb") as whole:
            _drop_half_made(raw / f".{job.stored_name}.{job.id}.copying", whole)
        _drop_half_made(raw / ".metadata" / f".{job.stored_name}.{job.id}.json", io.BytesIO(details))
        return _strict_copy_to_vault_raw(source, job.stored_name, original_name=job.original_name, document_id=job.id,
                                         validate=lambda: None, expected_sha256=job.content_sha256) is not None
    except OSError:
        return False
    except ValueError:
        logger.warning("A document's copy for the vault couldn't be made: its file changed")
        return True


def _drop_half_made(path: pathlib.Path, whole: BinaryIO) -> None:
    """Remove Row-Bot's own unfinished file: one that holds the start of *whole* and nothing else."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return
    with path.open("rb") as half:
        while chunk := half.read(1024**2):
            if whole.read(len(chunk)) != chunk:
                return
    path.unlink()


def _raw_copy_details(stored_name: str, original_name: str, document_id: str, content_sha256: str) -> bytes:
    return json.dumps({"document_id": document_id, "original_name": original_name or stored_name,
                       "stored_name": stored_name, "content_sha256": content_sha256}).encode()


def _strict_copy_to_vault_raw(file_path, stored_name, *, original_name, document_id, validate, expected_sha256):
    """Retained no-replace raw copy under the existing vault's guarded parents."""
    from row_bot import wiki_vault
    from row_bot.document_jobs import MAX_UPLOAD_BYTES, MIN_STAGING_FREE_BYTES, is_safe_document_name
    from row_bot.file_ownership import guard_directory, directory_identity
    from row_bot.developer.edits import _rename_edit_no_replace
    if (not is_safe_document_name(stored_name) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", document_id)
            or not isinstance(expected_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_sha256)):
        raise ValueError("document_raw_source_unavailable")
    validate()
    if not wiki_vault.is_enabled():
        return None
    if wiki_vault.folder_is_away():
        wiki_vault.wait_for_folder([document_id])
        return None
    root = wiki_vault.get_vault_path().absolute()
    source = pathlib.Path(file_path).absolute()
    def leaf(directory, name, descriptor):
        return name if descriptor is not None else directory / name
    def read_owned(directory, name, descriptor, maximum):
        name = leaf(directory, name, descriptor)
        fd = os.open(name, os.O_RDONLY | getattr(os,"O_BINARY",0) | getattr(os,"O_NOFOLLOW",0) | getattr(os,"O_NONBLOCK",0), dir_fd=descriptor)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > maximum:
                raise ValueError("document_raw_source_unavailable")
            data = bytearray()
            while chunk := os.read(fd, min(65536, maximum + 1 - len(data))):
                validate()
                data.extend(chunk)
                if len(data) > maximum:
                    raise ValueError("document_raw_source_unavailable")
            after = os.fstat(fd)
            named = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            def identity(info):
                return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_nlink)
            if identity(before) != identity(after) or identity(after) != identity(named):
                raise ValueError("document_raw_source_changed")
            return bytes(data)
        finally:
            os.close(fd)
    with guard_directory(root,directory_identity(root,parent=True)) as root_fd:
        validate()
        try:
            os.mkdir(leaf(root,"raw",root_fd),dir_fd=root_fd)
        except FileExistsError:
            pass
        raw = root / "raw"
        with guard_directory(raw,directory_identity(raw,parent=True)) as raw_fd:
            validate()
            try:
                os.mkdir(leaf(raw,".metadata",raw_fd),dir_fd=raw_fd)
            except FileExistsError:
                pass
            meta = raw / ".metadata"
            with guard_directory(meta,directory_identity(meta,parent=True)) as meta_fd:
                def describe():
                    temp_meta = f".{stored_name}.{document_id}.json"
                    validate()
                    fd = os.open(leaf(meta,temp_meta,meta_fd),os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os,"O_BINARY",0),0o600,dir_fd=meta_fd)
                    try:
                        with os.fdopen(fd,"wb",closefd=False) as output:
                            output.write(_raw_copy_details(stored_name, original_name, document_id, expected_sha256))
                            output.flush()
                            os.fsync(fd)
                        info = os.fstat(fd)
                    finally:
                        os.close(fd)
                    current = os.stat(leaf(meta,temp_meta,meta_fd),dir_fd=meta_fd,follow_symlinks=False)
                    if (current.st_dev,current.st_ino,current.st_nlink) != (info.st_dev,info.st_ino,1):
                        raise ValueError("document_raw_copy_changed")
                    validate()
                    _rename_edit_no_replace(leaf(meta,temp_meta,meta_fd),leaf(meta,stored_name + ".json",meta_fd),src_dir_fd=meta_fd,dst_dir_fd=meta_fd)

                destination = leaf(raw,stored_name,raw_fd)
                try:
                    os.stat(destination,dir_fd=raw_fd,follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    try:
                        saved = json.loads(read_owned(meta,stored_name + ".json",meta_fd,65536))
                    except FileNotFoundError:
                        saved = None  # Row-Bot was closed right after the copy was made.
                    if saved is not None and (saved.get("document_id") != document_id
                                              or saved.get("content_sha256") != expected_sha256):
                        raise ValueError("document_raw_copy_conflict")
                    # Hash in bounded chunks below instead of materializing a full source.
                    with guard_directory(raw,directory_identity(raw,parent=True)) as selected:
                        fd = os.open(leaf(raw,stored_name,selected),os.O_RDONLY | getattr(os,"O_BINARY",0) | getattr(os,"O_NOFOLLOW",0),dir_fd=selected)
                        try:
                            before = os.fstat(fd)
                            digest,total = hashlib.sha256(),0
                            while chunk := os.read(fd,1024**2):
                                validate()
                                total += len(chunk)
                                if total > MAX_UPLOAD_BYTES:
                                    raise ValueError("document_raw_copy_conflict")
                                digest.update(chunk)
                            after = os.fstat(fd)
                            named = os.stat(leaf(raw,stored_name,selected),dir_fd=selected,follow_symlinks=False)
                            if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or after.st_nlink != 1
                                    or (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns) !=
                                       (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns)
                                    or (named.st_dev,named.st_ino) != (after.st_dev,after.st_ino)
                                    or digest.hexdigest() != expected_sha256):
                                raise ValueError("document_raw_copy_conflict")
                        finally:
                            os.close(fd)
                    if saved is None:
                        describe()
                    return raw / stored_name
                temporary = f".{stored_name}.{document_id}.copying"
                with guard_directory(source.parent,directory_identity(source.parent,parent=True)) as source_parent:
                    source_fd = os.open(leaf(source.parent,source.name,source_parent),os.O_RDONLY | getattr(os,"O_BINARY",0) | getattr(os,"O_NOFOLLOW",0),dir_fd=source_parent)
                    try:
                        before = os.fstat(source_fd)
                        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > MAX_UPLOAD_BYTES:
                            raise ValueError("document_raw_source_unavailable")
                        validate()
                        fd = os.open(leaf(raw,temporary,raw_fd),os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os,"O_BINARY",0),0o600,dir_fd=raw_fd)
                        try:
                            digest,total = hashlib.sha256(),0
                            while chunk := os.read(source_fd,1024**2):
                                validate()
                                total += len(chunk)
                                if total > MAX_UPLOAD_BYTES or shutil.disk_usage(raw).free - len(chunk) < MIN_STAGING_FREE_BYTES:
                                    raise ValueError("document_raw_copy_budget")
                                offset = 0
                                while offset < len(chunk):
                                    validate()
                                    count = os.write(fd,chunk[offset:])
                                    if count <= 0:
                                        raise OSError("Document copy made no progress")
                                    offset += count
                                digest.update(chunk)
                            os.fsync(fd)
                            info = os.fstat(fd)
                        finally:
                            os.close(fd)
                        after = os.fstat(source_fd)
                        named = os.stat(leaf(source.parent,source.name,source_parent),dir_fd=source_parent,follow_symlinks=False)
                        if (digest.hexdigest() != expected_sha256 or before.st_size != total
                                or (before.st_dev,before.st_ino,before.st_mtime_ns) != (after.st_dev,after.st_ino,after.st_mtime_ns)
                                or (after.st_dev,after.st_ino) != (named.st_dev,named.st_ino) or after.st_nlink != 1):
                            raise ValueError("document_raw_source_changed")
                    finally:
                        os.close(source_fd)
                candidate = os.stat(leaf(raw,temporary,raw_fd),dir_fd=raw_fd,follow_symlinks=False)
                if (candidate.st_dev,candidate.st_ino,candidate.st_nlink) != (info.st_dev,info.st_ino,1):
                    raise ValueError("document_raw_copy_changed")
                validate()
                _rename_edit_no_replace(leaf(raw,temporary,raw_fd),destination,src_dir_fd=raw_fd,dst_dir_fd=raw_fd)
                published = os.stat(destination,dir_fd=raw_fd,follow_symlinks=False)
                if (published.st_dev,published.st_ino,published.st_nlink) != (info.st_dev,info.st_ino,1):
                    raise ValueError("document_raw_copy_changed")
                describe()
                return raw / stored_name


def _fixed_groups(
    values: Iterable[tuple[int, str]],
    group_size: int = REDUCTION_GROUP_SIZE,
) -> Iterator[list[str]]:
    group: list[str] = []
    for _index, value in values:
        if value.strip():
            group.append(value)
        if len(group) >= group_size:
            yield group
            group = []
    if group:
        yield group


def _one_summary(values: Iterable[tuple[int, str]]) -> str:
    for _index, value in values:
        if value.strip():
            return value
    return ""


def _hierarchical_reduce(
    job: DocumentJob,
    service: Any,
    title: str,
) -> str:
    """One article from the section summaries, or "" when there is none or memory goes off meanwhile."""
    map_count = sum(1 for _ in service.iter_map_summaries(job.id))
    if map_count == 0:
        return ""
    if map_count == 1:
        if service.count_reduce_summaries(job.id, 1) == 0:
            service.raise_if_cancelled(job.id)
            if not memory_switch.memory_on():
                return ""
            reduced = _reduce_summaries(
                title,
                [_one_summary(service.iter_map_summaries(job.id))],
            )
            service.raise_if_cancelled(job.id)
            service.store_reduce_summary(job.id, 1, 0, reduced)
        return _one_summary(service.iter_reduce_summaries(job.id, 1))

    source_level = 0
    source_count = map_count
    while source_count > 1:
        target_level = source_level + 1
        completed_groups = service.count_reduce_summaries(job.id, target_level)
        source_values = (
            service.iter_map_summaries(job.id)
            if source_level == 0
            else service.iter_reduce_summaries(job.id, source_level)
        )
        for group_index, group in enumerate(_fixed_groups(source_values)):
            if group_index < completed_groups:
                continue
            service.raise_if_cancelled(job.id)
            if not memory_switch.memory_on():
                return ""
            reduced = _reduce_summaries(title, group)
            service.raise_if_cancelled(job.id)
            service.store_reduce_summary(job.id, target_level, group_index, reduced)
            service.update_progress(
                job.id,
                stage="knowledge_reduce",
                current=group_index + 1,
                total=0,
            )
        source_count = service.count_reduce_summaries(job.id, target_level)
        if source_count == 0:
            return ""
        source_level = target_level
    return _one_summary(service.iter_reduce_summaries(job.id, source_level))


def _find_document_hub_by_source(source_label: str) -> dict | None:
    import row_bot.knowledge_graph as kg

    conn = kg._get_conn()
    try:
        row = conn.execute(
            """
            SELECT id FROM entities
            WHERE entity_type='media' AND source=?
            ORDER BY created_at LIMIT 1
            """,
            (source_label,),
        ).fetchone()
    finally:
        conn.close()
    return kg.get_entity(row[0]) if row else None


def _commit_knowledge(
    job: DocumentJob,
    article: str,
    *,
    window_count: int,
    summary_count: int,
) -> int:
    import row_bot.knowledge_graph as kg

    # Processing was approved with its embedding work: build an index the profile's saves deferred, so the
    # batch's dedup can compare against existing knowledge instead of failing the document (B331).
    kg.build_missing_index()
    with kg.projection_batch(drain_on_exit=False):
        return _commit_knowledge_rows(job, article, window_count=window_count, summary_count=summary_count)


def _commit_knowledge_rows(
    job: DocumentJob,
    article: str,
    *,
    window_count: int,
    summary_count: int,
) -> int:
    import row_bot.knowledge_graph as kg
    import row_bot.memory_evolution as memory_evolution
    from row_bot.memory import update_memory
    strict = _strict_effects()

    title = pathlib.Path(job.original_name).stem
    source_label = str(getattr(job, "source_label", "") or f"document:{job.id}")
    context = {
        "kind": "document",
        "document_id": job.id,
        "display_name": job.original_name,
        "stored_name": job.stored_name,
        "document_title": title,
        "window_count": window_count,
        "summary_count": summary_count,
        "actor": "document_extraction",
    }
    policy = _worker_policy.get()
    read_with = getattr(policy, "read_with", None) if policy is not None else None
    if isinstance(read_with, dict):
        # The document's page says which model read it (C2).
        context["read_with"] = dict(read_with)
    properties = memory_evolution.merge_properties(
        {},
        {
            "status": "active",
            "memory_tier": "resource",
            "source_context": context,
            "evidence_count": summary_count,
        },
        source=source_label,
        entity_type="media",
        actor="document_extraction",
        source_context=context,
    )
    hub = _find_document_hub_by_source(source_label)
    if hub:
        update_memory(
            hub["id"],
            article,
            source=source_label,
            properties=properties,
            origin=source_label,
            **strict,
        )
        hub = kg.get_entity(hub["id"])
    else:
        hub = kg.save_entity(
            "media",
            title,
            article,
            source=source_label,
            properties=properties,
            **strict,
        )
    saved = 1 if hub else 0
    if hub:
        user_id = kg._ensure_user_entity(**strict)
        if user_id:
            kg.add_relation(user_id, hub["id"], "uploaded", source=source_label, **strict)

    extracted = _extract_from_summary(title, article) if memory_switch.memory_on() else []
    entities = [
        entry
        for entry in extracted
        if entry.get("category")
        and not entry.get("relation_type")
        and len(str(entry.get("content") or "").strip()) >= 30
    ][:12]
    relations = [entry for entry in extracted if entry.get("relation_type")]
    if entities or relations:
        from row_bot.memory_extraction import _dedup_and_save

        saved += _dedup_and_save(
            _cross_window_dedup(entities + relations),
            source=source_label,
            source_context=context,
            stop=lambda: not memory_switch.memory_on(),
            **strict,
            **({"invoke":_llm_call} if strict else {}),
        )
        if hub:
            conn = kg._get_conn()
            try:
                rows = conn.execute(
                    "SELECT id FROM entities WHERE source=? AND id!=?",
                    (source_label, hub["id"]),
                ).fetchall()
            finally:
                conn.close()
            for row in rows:
                try:
                    kg.add_relation(
                        row[0],
                        hub["id"],
                        "extracted_from",
                        source=source_label,
                        **strict,
                    )
                except Exception:
                    if strict:
                        raise
                    logger.debug("Document extracted_from relation skipped", exc_info=True)
    return saved


def _left_searchable(job: DocumentJob, service: Any, result: dict[str, Any]) -> dict[str, Any]:
    """Memory is off: the document stays searchable, never "Read in full", and no memories are taken from it."""
    logger.info("Memory is off: no memories are taken from document %s", job.id)
    service.leave_searchable(job.id)
    result["status"] = "completed"
    return result


def extract_document_job(job: DocumentJob, service: Any, *, source_path: str | None = None,
                         original_extension: str | None = None) -> dict[str, Any]:
    """Resume bounded map/reduce extraction for one already-searchable job."""
    from row_bot.documents import (
        iter_document_pages,
        release_document_embedding_resources,
    )

    title = pathlib.Path(job.original_name).stem
    result = {
        "entities_saved": 0,
        "document_title": title,
        "status": "error",
        "error": None,
    }
    try:
        service.raise_if_cancelled(job.id)
        _copy_to_vault_raw(
            job.staged_path,
            job.stored_name,
            original_name=job.original_name,
            document_id=job.id,
            **({**_strict_effects(), "expected_sha256":job.content_sha256} if _worker_policy.get() is not None else {}),
        )
        if not memory_switch.memory_on():
            return _left_searchable(job, service, result)
        service.leave_searchable(job.id, False)  # Left so before a restart, with memory on again since.
        completed_window = service.last_map_window(job.id)
        window_size, overlap = _job_map_window(job, service)
        window_count = 0
        windows = iter_extraction_windows(iter_document_pages(source_path if source_path is not None else job.staged_path,
            **({"original_extension":original_extension} if original_extension is not None else {})),
            window_size=window_size, overlap=overlap)
        for window_index, window in enumerate(windows):
            window_count = window_index + 1
            if window_index <= completed_window:
                continue
            service.raise_if_cancelled(job.id)
            if not memory_switch.memory_on():
                return _left_searchable(job, service, result)
            summary = _map_summarize_window(
                window,
                title,
                window_index + 1,
                0,
            )
            service.raise_if_cancelled(job.id)
            service.store_map_summary(job.id, window_index, summary)
            service.update_progress(
                job.id,
                stage="knowledge_map",
                current=window_index + 1,
                total=0,
            )
        service.update_progress(
            job.id,
            stage="knowledge_map",
            current=window_count,
            total=window_count,
        )
        service.raise_if_cancelled(job.id)
        article = _hierarchical_reduce(job, service, title)
        service.raise_if_cancelled(job.id)
        if not memory_switch.memory_on():
            return _left_searchable(job, service, result)
        if not article or len(article.strip()) < 50:
            logger.warning("Knowledge reduction produced no substantial article for document %s", job.id)
            result["status"] = "completed"
            return result
        summary_count = sum(
            1 for _index, summary in service.iter_map_summaries(job.id) if summary.strip()
        )
        service.update_progress(
            job.id,
            stage="knowledge_commit",
            current=0,
            total=1,
        )
        result["entities_saved"] = _commit_knowledge(
            job,
            article,
            window_count=window_count,
            summary_count=summary_count,
        )
        service.raise_if_cancelled(job.id)
        service.update_progress(
            job.id,
            stage="knowledge_commit",
            current=1,
            total=1,
        )
        if not memory_switch.memory_on():  # Off while its memories were being saved: not all of them are.
            return _left_searchable(job, service, result)
        result["status"] = "completed"
        return result
    except DocumentCancelled:
        result["status"] = "stopped"
        raise
    except Exception as exc:
        result["error"] = str(exc)
        logger.error("Document extraction failed for document %s: %s", job.id, exc)
        raise
    finally:
        release_document_embedding_resources("document extraction complete")


class _CompatibilityCheckpoint:
    def __init__(self, stop_event: threading.Event | None = None) -> None:
        self.stop_event = stop_event
        self.maps: dict[int, str] = {}
        self.reductions: dict[tuple[int, int], str] = {}
        self.window_plan: tuple[int, int] | None = None

    def raise_if_cancelled(self, _job_id: str) -> None:
        if self.stop_event and self.stop_event.is_set():
            raise DocumentCancelled("Compatibility extraction stopped")

    def leave_searchable(self, _job_id: str, left: bool = True) -> None:
        return  # It keeps no record of the document.

    def last_map_window(self, _job_id: str) -> int:
        return max(self.maps, default=-1)

    def map_window_plan(self, _job_id: str) -> tuple[int, int] | None:
        return self.window_plan

    def record_map_window_plan(self, _job_id: str, window_size: int, overlap: int) -> tuple[int, int]:
        if self.window_plan is None:
            self.window_plan = (int(window_size), int(overlap))
        return self.window_plan

    def store_map_summary(self, _job_id: str, index: int, summary: str) -> None:
        self.maps.setdefault(index, summary)

    def iter_map_summaries(self, _job_id: str):
        yield from sorted(self.maps.items())

    def count_reduce_summaries(self, _job_id: str, level: int) -> int:
        return sum(key[0] == level for key in self.reductions)

    def store_reduce_summary(
        self, _job_id: str, level: int, group_index: int, summary: str
    ) -> None:
        self.reductions.setdefault((level, group_index), summary)

    def iter_reduce_summaries(self, _job_id: str, level: int):
        for (stored_level, group_index), summary in sorted(self.reductions.items()):
            if stored_level == level:
                yield group_index, summary

    def update_progress(self, _job_id: str, *, stage: str, current: int, total: int = 0) -> None:
        with _state_lock:
            if _active_extraction is not None:
                _active_extraction.update(
                    {
                        "phase": stage,
                        "progress": current,
                        "total": total,
                    }
                )


def extract_from_document(
    file_path: str,
    display_name: str,
    on_status: Callable[[str], None] | None = None,
    stop_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Compatibility wrapper for direct callers outside the durable queue."""
    del on_status
    job_id = f"compat-{pathlib.Path(file_path).stat().st_mtime_ns:x}"
    job = SimpleNamespace(
        id=job_id,
        original_name=display_name,
        stored_name=f"{pathlib.Path(display_name).stem}-{job_id[-8:]}{pathlib.Path(display_name).suffix}",
        staged_path=str(file_path),
        source_label=f"document:{display_name}",
    )
    checkpoint = _CompatibilityCheckpoint(stop_event)
    with _state_lock:
        global _active_extraction
        _active_extraction = {
            "file": display_name,
            "progress": 0,
            "total": 0,
            "entities": 0,
            "phase": "knowledge_map",
        }
    try:
        result = extract_document_job(job, checkpoint)
        if result.get("entities_saved"):
            import row_bot.knowledge_graph as kg

            projection = kg.repair_projections(
                max_entities=1000, cancelled=stop_event.is_set if stop_event else None,
            )
            if projection["failures"] or projection["pending"]["semantic"] or (
                    projection["wiki_enabled"] and projection["pending"]["wiki"]):
                result.update(status="error", error="Knowledge was saved; projection repair remains incomplete.")
        return result
    except DocumentCancelled:
        return {
            "entities_saved": 0,
            "document_title": pathlib.Path(display_name).stem,
            "status": "stopped",
            "error": None,
        }
    except Exception as exc:
        return {
            "entities_saved": 0,
            "document_title": pathlib.Path(display_name).stem,
            "status": "error",
            "error": str(exc),
        }
    finally:
        with _state_lock:
            _active_extraction = None


def queue_extraction(file_path: str, display_name: str) -> None:
    """Deprecated compatibility path; durable uploads use the supervisor."""
    thread = threading.Thread(
        target=extract_from_document,
        args=(file_path, display_name),
        daemon=True,
        name="row-bot-document-extraction-compat",
    )
    thread.start()
