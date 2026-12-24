"""Execution-local attachment context using the existing file/media owners.

The legacy renderer retains its cache outside this scope. A headless execution
never falls back to that renderer's attachments, including when it has no files.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from row_bot.file_context import IMAGE_EXTENSIONS, process_attached_files, wrap_attachment_context


@dataclass
class AttachmentExecutionCaches:
    conversation_id: str
    data: dict[str, bytes] = field(default_factory=dict)
    images: dict[str, bytes] = field(default_factory=dict)
    pending_image: str | None = None
    pending_image_name: str = ""  # The file name it is saved under ("" is generated-image).
    # A made picture shows like a final; a screenshot or a contact sheet is a working file.
    pending_image_role: str = "final"
    pending_video: dict | None = None
    # Chat files this call presents (``present``): shown in its reply as finals.
    presented: list[dict] = field(default_factory=list)
    # The AI pictures and videos this turn made (chat refs), shared by its calls: once ``present`` shows the
    # finished one, the tries it didn't present are working files (G14).
    made: list[str] = field(default_factory=list)


_current: ContextVar[AttachmentExecutionCaches | None] = ContextVar("attachment_execution_caches", default=None)


def current_caches() -> AttachmentExecutionCaches | None:
    return _current.get()


def tool_cache(kind: Literal["data", "images"], legacy: dict[str, bytes]) -> dict[str, bytes]:
    """Return the explicit execution cache, or the compatibility caller's cache."""
    current = _current.get()
    if current is None:
        return legacy
    return current.data if kind == "data" else current.images


@contextmanager
def tool_attachment_scope() -> Iterator[AttachmentExecutionCaches | None]:
    """Keep each parallel tool's media result associated with its own call."""
    parent = _current.get()
    if parent is None:
        yield None
        return
    child = AttachmentExecutionCaches(parent.conversation_id, data=parent.data, images=parent.images,
                                      made=parent.made)
    token = _current.set(child)
    try:
        yield child
    finally:
        _current.reset(token)
        # Data and image dictionaries belong to the outer execution. A tool
        # finishing cannot clear attachments still needed by its siblings.
        child.pending_image = None
        child.pending_image_name, child.pending_image_role = "", "final"
        child.pending_video = None
        child.presented = []


def _context(files: list[dict], caches: AttachmentExecutionCaches, model_ref: str | None) -> str:
    """The words the model reads of these files; their bytes join the turn's caches for its tools."""
    from row_bot.vision_runtime import get_vision_service

    vision = get_vision_service() if any(Path(item["name"]).suffix.lower() in IMAGE_EXTENSIONS
                                         for item in files) else None
    context, _, _warnings = process_attached_files(files, vision, caches.data, model_name=model_ref)
    caches.images.update({item["name"]: item["data"] for item in files
                          if Path(item["name"]).suffix.lower() in IMAGE_EXTENSIONS})
    return wrap_attachment_context(context)


def with_files(text: str, references: list[str], model_ref: str | None) -> str:
    """The *text* of a message the running turn reads at a step, with what the model reads of its files."""
    from row_bot.application.attachments import read_attachment

    files = []
    for reference in references:
        metadata, data = read_attachment(reference)
        files.append({"name": metadata["name"], "data": data})
    context = _context(files, _current.get(), model_ref) if files else ""
    return text + ("\n\n" + context if context else "")


@contextmanager
def prepared_attachments(conversation_id: str, files: list[dict], *,
                         model_ref: str | None = None) -> Iterator[str]:
    """Prepare after admission, retaining scoped caches through provider teardown."""
    caches = AttachmentExecutionCaches(conversation_id)
    token = _current.set(caches)
    try:
        yield _context(files, caches, model_ref) if files else ""
    finally:
        _current.reset(token)
        caches.data.clear()
        caches.images.clear()
        caches.pending_image = None
        caches.pending_image_name, caches.pending_image_role = "", "final"
        caches.pending_video = None
        caches.presented = []


_FITS: dict[tuple[tuple[str, ...], str], list[dict]] = {}
_FITS_KEPT = 64
_FIT_FILES = 32


def attachment_fit(conversation_id: str, references: list[str], model_ref: str | None) -> dict:
    """How much of each draft file the chat's model would see if they were sent together (H1): the composer's
    tile says "Row-Bot sees pages 1–15 of 310". Read only; nothing calls a model, and a picture isn't described.

    Only files of *conversation_id* are read. An attachment's bytes never change, so a result is kept by its
    references and model.
    """
    from row_bot.application.attachments import AttachmentError, read_attachment
    from row_bot.file_context import attachment_cuts

    references = list(dict.fromkeys(str(reference) for reference in references))[:_FIT_FILES]
    if any(reference.rsplit(":", 1)[0] != conversation_id for reference in references):
        raise AttachmentError("not_found")
    key = (tuple(references), str(model_ref or ""))
    if key not in _FITS:
        files = []
        for reference in references:
            metadata, data = read_attachment(reference)
            files.append({"name": metadata["name"], "data": data})
        cuts = attachment_cuts(files, model_ref or None) if files else []
        _FITS[key] = [{"attachment_ref": reference, **cut} for reference, cut in zip(references, cuts) if cut]
        while len(_FITS) > _FITS_KEPT:
            _FITS.pop(next(iter(_FITS)))
    return {"conversation_id": conversation_id, "model_ref": str(model_ref or ""), "cuts": list(_FITS[key])}
