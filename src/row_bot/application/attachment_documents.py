"""Keep in Knowledge (H2): a chat's own file, kept as a document from the chat's stored copy.

Reading the review changes nothing and calls no model. One press is one command: it copies the file into a paused
batch and admits that batch in this chat's scope, to be read in full or only made searchable, with exactly the
models the review showed. A step that can't finish leaves the document waiting in Knowledge, never read unasked.
"""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
import logging
import math
from pathlib import Path
from sqlite3 import Connection
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid5

from row_bot import knowledge_views, memory_switch
from row_bot.application import document_processing, document_upload_commands, knowledge_commands as common

if TYPE_CHECKING:
    from row_bot.document_jobs import DocumentJobService

logger = logging.getLogger(__name__)
_STAGE_KEYS = ("schema_version", "action", "conversation_id", "attachment_ref", "files", "file_count",
               "total_bytes", "intent_digest", "processing", "provider_work")
# How much text each stored copy has: its bytes never change. -1 is a file that can't be read.
_TEXT_CHARS: dict[str, int] = {}
_TEXT_FILES = 256
_UNFINISHED = {"staging", "queued", "indexing", "searchable", "extracting"}


def saved_document(sha256: str) -> tuple[str, str] | None:
    """The document with these bytes: ``("in_knowledge", id)`` once it is saved, ``("adding", id)`` while it is
    on its way there, or None. Read only."""
    found: tuple[str, str] | None = None

    def select(conn: Connection, _tables: set[str]) -> str:
        nonlocal found
        row = conn.execute("SELECT document_id FROM document_records WHERE content_sha256=? LIMIT 1", (sha256,)).fetchone()
        if row is not None:
            found = ("in_knowledge", str(row[0]))
        else:
            marks = ",".join("?" for _ in _UNFINISHED)
            row = conn.execute(f"SELECT id FROM document_jobs WHERE content_sha256=? AND status IN ({marks}) LIMIT 1",
                               (sha256, *sorted(_UNFINISHED))).fetchone()
            found = ("adding", str(row[0])) if row is not None else None
        return "SELECT 1 matched"

    from row_bot.data_paths import get_row_bot_data_dir
    page = knowledge_views.read_for_command(lambda: knowledge_views._read(
        get_row_bot_data_dir(create=False) / "document_ingestion" / "jobs.db",
        {"document_records": "document_id content_sha256", "document_jobs": "id content_sha256 status"}, select, (),
        lambda row: common._Row("read"), common._Page, "document-keep", 0, None, 1))
    if page.availability == "missing":  # No document was ever added.
        return None
    if page.availability != "available":
        raise common._error("document_queue_unavailable")
    return found


def _text_chars(source: Any, extension: str) -> int:
    """How much text the document pipeline finds in a stored file, or -1 when it can't be read."""
    reference = source.metadata["attachment_ref"]
    if reference not in _TEXT_CHARS:
        from row_bot.documents import iter_document_pages
        try:
            chars = sum(len(page.page_content)
                        for page in iter_document_pages(source.local_path(), original_extension=extension))
        except Exception:
            logger.info("A chat's file has no readable text to keep", exc_info=True)
            chars = -1
        while len(_TEXT_CHARS) >= _TEXT_FILES:
            _TEXT_CHARS.pop(next(iter(_TEXT_CHARS)))
        _TEXT_CHARS[reference] = chars
    return _TEXT_CHARS[reference]


def rough_reads(chars: int, usable_input_tokens: int | None) -> int:
    """About how many times the model is called to read this much text: once a section, once for each group of
    section summaries, and once for the facts."""
    from row_bot.document_extraction import REDUCTION_GROUP_SIZE, map_window_for
    if chars <= 0:
        return 0
    size, overlap = map_window_for(usable_input_tokens)
    sections = 1 if chars <= size else 1 + math.ceil((chars - size) / (size - overlap))
    calls, waiting = sections + 1, sections
    while True:
        waiting = math.ceil(waiting / REDUCTION_GROUP_SIZE)
        calls += waiting
        if waiting <= 1:
            return calls


def read_keep_review(conversation_id: str, reference: str, *, policy: document_processing.DocumentProcessingPolicy,
                     validate: Callable[[], None]) -> dict:
    """What Keep in Knowledge would do with this file, and with which models. Changes nothing, calls no model."""
    from row_bot.application.attachments import stored_file
    stage = document_upload_commands.read_attachment_stage_review(conversation_id, reference, validate=validate)
    source = stored_file(reference)
    result = {**stage, "state": "ready", "document_id": None, "reads": None, "policy_digest": None,
              "chat": None, "embedding": None, "memory_off": False}
    saved = saved_document(source.sha256)
    if saved is not None:
        return {**result, "state": saved[0], "document_id": saved[1]}
    chars = _text_chars(source, Path(stage["files"][0]["name"]).suffix.lower())
    if chars <= 0:
        return {**result, "state": "no_text" if chars == 0 else "unreadable"}
    captured = policy.capture()
    if document_processing.search_model_missing(captured):
        raise common._error("document_processing_search_model_missing")
    result.update(document_processing.reading_models(captured), policy_digest=captured.digest,
                  memory_off=not memory_switch.memory_on(),
                  reads=rough_reads(chars, document_processing._usable_input_tokens(captured.chat)))
    validate()
    return result


def _process_id(command_id: str) -> str:
    return str(uuid5(UUID(command_id), "document.batch.process"))


def read_keep_command(*, command_id: str, policy: document_processing.DocumentProcessingPolicy,
                      validate: Callable[[], None]) -> dict:
    """What a keep did, read again: the copy it made, and whether that copy was admitted."""
    from row_bot.runtime import admissions
    staged = document_upload_commands.read_document_upload_command(
        owner_id=policy.owner_id, authority_id=policy.owner_id, command_id=command_id, validate=validate)
    if staged["status"] != "completed":
        return {"command_id": staged["command_id"], "status": "partial", "code": "document_upload_uncertain"}
    file = staged["files"][0]
    result = {"command_id": staged["command_id"], "status": "completed", "batch_id": staged["batch_id"],
              "document_id": file["id"], "processing": "paused"}
    if file["status"] == "skipped_duplicate":
        return {**result, "processing": "duplicate"}
    process_id = _process_id(staged["command_id"])
    if admissions.read_command_metadata(policy.owner_id, process_id) is None:
        return result
    admitted = document_processing.read_document_processing_command(command_id=process_id, policy=policy)
    return {**result, "processing": admitted.get("processing", "paused")}


async def execute_keep(command: dict, *, service: DocumentJobService | None, key: str,
                       policy: document_processing.DocumentProcessingPolicy, validate: Callable[[], None],
                       validate_action: Callable[[str], None], validate_review: Callable[[dict, dict], None],
                       disk_free: Callable[[Path], int] | None = None) -> dict:
    """The person's press, once: copy the chat's file, then admit just that copy in this chat's scope."""
    from row_bot.application.document_job_commands import _snapshot
    from row_bot.runtime import admissions
    validate()
    command = deepcopy(command)
    command_id = common._uuid(command.get("command_id"))
    payload = command.get("payload")
    if (command.get("type") != "document.keep" or not isinstance(payload, dict)
            or payload.keys() != {"conversation_id", "attachment_ref", "depth", "review_id"}
            or payload["depth"] not in {"read", "search"} or payload["conversation_id"] != policy.conversation_id):
        raise common._error("invalid_document_processing")

    def receipt() -> dict:
        return read_keep_command(command_id=command_id, policy=policy, validate=validate)

    if admissions.read_command_metadata(policy.owner_id, command_id) is not None:
        try:  # The same press sent again: never a second copy, and never a second read.
            admissions.claim_command(policy.owner_id, key, command, "document-uploads")
        except admissions.AdmissionError as error:
            if str(error) != "operation_uncertain":
                raise common._error(str(error)) from error
        return receipt()
    review = read_keep_review(policy.conversation_id, payload["attachment_ref"], policy=policy, validate=validate)
    if review["state"] != "ready":
        raise common._error("document_queue_changed")
    validate_review(command, review)
    staged = await document_upload_commands.stage_from_attachment(
        command, service=service, owner_id=policy.owner_id, authority_id=policy.owner_id, key=key, validate=validate,
        validate_action=validate_action, disk_free=disk_free,
        validate_review=lambda original, stage: (
            _same_file(review, stage), validate_review(original, review)))
    if staged["status"] != "completed" or staged["files"][0]["status"] != "queued":
        return receipt()
    batch_id, process_id = staged["batch_id"], _process_id(command_id)
    process = {"command_id": process_id, "type": "document.batch.process", "payload": {
        "conversation_id": policy.conversation_id, "batch_id": batch_id, "depth": payload["depth"],
        "revision": common._digest(_snapshot([batch_id])), "review_id": payload["review_id"]}}

    def validate_processing(_original: dict, current: dict) -> None:
        # The press covers the models it showed, and nothing else.
        validate()
        if current["policy_digest"] != review["policy_digest"] or current["batch_id"] != batch_id:
            raise common._error("document_processing_policy_changed")

    try:
        document_processing.execute_document_processing(
            process, service=service, key=process_id, policy=policy, validate_review=validate_processing)
    except Exception:
        # The copy is safe and paused: Knowledge shows it, waiting to be read.
        logger.warning("A kept document waits in Knowledge: its reading didn't start", exc_info=True)
        validate()
    return receipt()


def _same_file(review: dict, stage: dict) -> None:
    if any(review[name] != stage[name] for name in _STAGE_KEYS):
        raise common._error("document_queue_changed")
