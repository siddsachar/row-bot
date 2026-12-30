"""Headless attachment ingestion shared by client services and the legacy UI.

Only explicit send processing writes attachment bytes or invokes a supplied
vision service. Importing this module does not initialize presentation state.
"""
from __future__ import annotations

import base64 as _b64
import io
import logging
import pathlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from row_bot.vision import VisionService

logger = logging.getLogger(__name__)

ATTACHMENT_CONTEXT_START = "<row_bot_attachment_context>"
ATTACHMENT_CONTEXT_END = "</row_bot_attachment_context>"

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
DATA_EXTENSIONS = {".csv", ".tsv", ".xlsx", ".xls", ".json", ".jsonl"}
TEXT_EXTENSIONS = {
    ".txt", ".md", ".py", ".js", ".ts", ".html", ".css", ".xml", ".yaml",
    ".yml", ".toml", ".ini", ".cfg", ".log", ".sh", ".bat", ".ps1", ".sql", ".htm",
    ".r", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".rb", ".php",
    ".swift", ".kt", ".lua", ".pl",
}
# Word and EPUB, read as Documents reads them (H1); an old Word file (.doc) is refused in words that help.
DOCUMENT_EXTENSIONS = {".docx", ".epub", ".doc"}
CHARS_PER_TOKEN_APPROX = 3  # used only for file-size char budgets


def file_budget(model_name: str | None = None) -> int:
    """Dynamic char budget for attached files: 35 % of the model's context window.

    For 32K context →  ~28K chars (7K tokens)
    For 128K context → ~114K chars (28K tokens)
    Falls back to 40K chars if context size is unavailable.
    """
    from row_bot.models import get_context_size

    try:
        ctx = get_context_size(model_name)
    except Exception:
        ctx = 32_768
    return int(ctx * 0.35 * CHARS_PER_TOKEN_APPROX)

def wrap_attachment_context(context: str) -> str:
    """Mark attachment context so transcript reload can strip it cleanly."""
    context = str(context or "").strip()
    if not context:
        return ""
    return f"{ATTACHMENT_CONTEXT_START}\n{context}\n{ATTACHMENT_CONTEXT_END}"

def _workspace_path(f: dict) -> str:
    """The file_path workspace_read_file reads an attached file by: its name, as the chat keeps it (S2)."""
    return str(f.get("name") or "").strip()


def _read_on(path: str, what: str) -> str:
    """The end of a cut's last line: how to read the rest (named here too: the head is far above), or to say so."""
    if not path:
        return "Say so; don't say the file doesn't hold something."
    return f'Read {what} with workspace_read_file (file_path "{path}"'


def _workspace_hint(f: dict) -> str:
    """Where the model reads an attached file in full: the chat keeps its one copy (S2), found by its name."""
    name = _workspace_path(f)
    if not name:
        return ""
    return (f'In this chat as {name}. For full file access, call workspace_read_file with file_path "{name}". '
            f'It isn\'t in the workspace: to use it from code, first copy it there with workspace_copy_file from '
            f'"{name}".')

def _with_workspace_hint(header: str, body: str, f: dict) -> str:
    hint = _workspace_hint(f)
    if hint:
        return f"{header}\n{hint}\n{body}".rstrip()
    return f"{header}\n{body}".rstrip()

@dataclass
class _Pieces:
    """A PDF's pages, a text file's lines, a Word file's paragraphs or an EPUB's sections, kept whole, so a cut
    (its own, or the total budget's) always ends on one and says which are missing, and where
    workspace_read_file reads on from. A cut that said "showing first 137,625 of 137,832 chars" of a part
    already cut once had the model believe it read the whole file."""

    name: str
    pdf: bool  # pages or sections, each with its own heading: joined by a blank line when read on
    pieces: list[tuple[int, str]]  # (page, line, paragraph or section number, its text)
    total: int  # pages in the PDF, lines in the file, paragraphs or sections
    hint: str  # the workspace path and how to read it, or ""
    path: str  # the workspace path, or "" when no copy was saved
    shown: int = 0  # the last page or line shown, after render()
    partial: bool = False  # only the start of the first one fitted
    unit: str = ""  # "page", "line", "paragraph" or "section"; "" is the PDF's or text file's own
    label: str = ""  # "Word document" or "EPUB"; "" is "PDF" or "file"

    def __post_init__(self) -> None:
        self.unit = self.unit or ("page" if self.pdf else "line")
        self.label = self.label or ("PDF" if self.pdf else "file")

    def _count(self) -> str:
        return f"{self.total} pages" if self.unit == "page" else f"{self.total:,} {self.unit}s"

    def render(self, limit: int) -> str:
        joiner = "\n" if self.pdf else ""
        whole = joiner.join(text for _, text in self.pieces)
        counted = self.pdf or self.unit == "section"
        head = f"[Attached {self.label}: {self.name}" + (f", {self._count()}]" if counted else "]")
        if len(whole) + len(head) + len(self.hint) + 2 <= limit:
            self.shown, self.partial = self.total, False
            return _join(head, self.hint, whole)
        room = max(200, limit - len(self.hint) - 2 * len(self.name) - 420)
        taken: list[str] = []
        size = 0
        for number, text in self.pieces:
            if size + len(text) + len(joiner) > room:
                break
            taken.append(text)
            size += len(text) + len(joiner)
            self.shown = number
        self.partial = not taken
        if self.partial:
            self.shown = self.pieces[0][0] if self.pieces else 1
            taken = [self.pieces[0][1][:room]] if self.pieces else []
        first = self.shown if self.partial else self.shown + 1
        return _join(self._head(first), self.hint, joiner.join(taken).rstrip("\n") + "\n" + self._end(first))

    def _missing(self, first: int) -> tuple[str, bool]:
        """What isn't shown, from *first* on ("pages 22–32", "the rest of line 1 and lines 2–9"), and if plural."""
        unit = self.unit
        later = first + 1 if self.partial else first
        span = (f"{unit} {later:,}" if later == self.total else f"{unit}s {later:,}–{self.total:,}"
                ) if later <= self.total else ""
        if not self.partial:
            return span, later < self.total
        return (f"the rest of {unit} {first:,}" + (f" and {span}" if span else "")), bool(span)

    def _head(self, first: int) -> str:
        unit = self.unit
        if self.partial:
            shown = f"only the start of {unit} {first:,} is shown here"
        else:
            shown = f"{unit}s 1–{self.shown:,} are shown here" if self.shown > 1 else f"{unit} 1 is shown here"
        missing, plural = self._missing(first)
        return f"[Attached {self.label}: {self.name}, {self._count()}; {shown}, {missing} {'are' if plural else 'is'} not]"

    def _end(self, first: int) -> str:
        missing, plural = self._missing(first)
        missing = f"{missing[0].upper()}{missing[1:]} of {self.name} {'aren' if plural else 'isn'}'t shown."
        if not self.path:
            return f"[{missing} {_read_on('', '')}]"
        return (f"[{missing} {_read_on(self.path, 'them' if plural else 'it')}, offset {self._offset(first)}) "
                "before saying the file doesn't hold something.]")

    def _offset(self, first: int) -> int:
        """The line workspace_read_file starts *first* on: it reads a PDF as its pages' text, "\n\n" between."""
        if not self.pdf:
            return first
        before = "\n\n".join(text for number, text in self.pieces if number < first)
        return len((before + "\n\n").splitlines(keepends=True)) + 1 if before else 1

    def warning(self) -> str:
        if self.shown >= self.total and not self.partial:
            return ""
        if self.unit == "page":
            return f"📎 {self.name}: {self.total} pages, only the first {self.shown} shown"
        return f"📎 {self.name}: {self._count()}, only the first {self.shown:,} shown"

    def cut(self) -> dict | None:
        """What the composer's tile says of this file (H1): the unit, the last one shown and the total; None
        when all of it is shown."""
        if self.shown >= self.total and not self.partial:
            return None
        return {"unit": self.unit, "shown": self.shown, "total": self.total, "partial": self.partial}


def _document_pieces(f: dict, data: bytes, suffix: str) -> _Pieces | str:
    """A Word file's paragraphs or an EPUB's sections, as Documents and workspace_read_file read them, or the
    words that say why it can't be read."""
    from row_bot.document_text import (
        OLD_WORD_REFUSAL, DocumentTextError, docx_paragraphs, epub_sections, section_heading,
    )

    name = str(f.get("name") or "")
    label = "EPUB" if suffix == ".epub" else "Word document"
    if suffix == ".doc":
        return _with_workspace_hint(f"[Attached file: {name} — {OLD_WORD_REFUSAL}]", "", f)
    try:
        if suffix == ".epub":
            pieces = [(number, f"{section_heading(number, section)}\n{section.text}")
                      for number, section in enumerate(epub_sections(data), 1)]
        else:
            pieces = [(number, f"{text}\n") for number, text in enumerate(docx_paragraphs(data), 1)]
    except DocumentTextError as exc:
        return _with_workspace_hint(f"[Attached {label}: {name} — {exc}]", "", f)
    if not pieces:
        return _with_workspace_hint(f"[Attached {label}: {name}]", "(No text found)", f)
    return _Pieces(name, suffix == ".epub", pieces, len(pieces), _workspace_hint(f), _workspace_path(f),
                   unit="section" if suffix == ".epub" else "paragraph", label=label)


def _join(head: str, hint: str, body: str) -> str:
    return f"{head}\n{hint}\n{body}".rstrip() if hint else f"{head}\n{body}".rstrip()


def _table_part(f: dict, data: bytes, limit: int) -> str:
    """A table's summary and the first rows that fit *limit*, so a cut ends on a whole row and says which."""
    from row_bot.data_reader import read_data_file

    name = str(f.get("name") or "")
    head = f"[Attached data file: {name}]"
    room = max(1_000, limit - len(_with_workspace_hint(head, "", f)) - 1)
    path = _workspace_path(f)
    read_on = (f"{_read_on(path, 'them')}, offset {{offset}}) before saying the file doesn't hold something."
               if path else _read_on("", ""))
    return _with_workspace_hint(
        head, read_data_file(io.BytesIO(data), name=name, max_chars=room, read_on=read_on), f)


def _vision_analysis_failed(text: str) -> bool:
    value = str(text or "").strip()
    if not value:
        return True
    lowered = value.lower()
    failure_prefixes = (
        "vision analysis failed",
        "vision is disabled",
        "failed to capture",
        "failed to read image",
        "image file not found",
        "image file is empty",
        "could not access the camera",
        "ollama is not installed",
        "no model is chosen yet",
        "the chat model can't see images",
        "row-bot can't tell if the chat model sees images",
        "the selected vision model is no longer",
    )
    return lowered.startswith(failure_prefixes)

def process_attached_files(
    files: list[dict],
    vision_svc: VisionService | None,
    attached_data_cache: dict[str, bytes],
    model_name: str | None = None,
) -> tuple[str, list[str], list[str]]:
    """Process uploaded files and return (context_text, image_b64_list, warnings).

    *files* is a list of ``{"name": str, "data": bytes}`` dicts.
    """
    context_parts, images_b64, warnings, _pieces = _prepare(files, vision_svc, attached_data_cache, model_name)
    return "\n\n".join(context_parts), images_b64, warnings


def attachment_cuts(files: list[dict], model_name: str | None = None) -> list[dict | None]:
    """For each of *files*, in order, how much of it *model_name* would see if they were sent together: a
    ``_Pieces.cut()``, or None when all of it is shown or it isn't cut by pages, lines, paragraphs or sections
    (a picture, a table's preview). No picture is described: nothing here calls a model."""
    _parts, _images, _warnings, pieces = _prepare(files, None, {}, model_name)
    return [pieces[index].cut() if index in pieces else None for index in range(len(files))]


def _prepare(
    files: list[dict],
    vision_svc: VisionService | None,
    attached_data_cache: dict[str, bytes],
    model_name: str | None,
) -> tuple[list[str], list[str], list[str], dict[int, _Pieces]]:
    budget = file_budget(model_name)
    context_parts: list[str] = []
    pieces: dict[int, _Pieces] = {}  # context_parts' index -> its pages or lines
    tables: dict[int, tuple[dict, bytes]] = {}  # and a table's file
    images_b64: list[str] = []
    warnings: list[str] = []

    for f in files:
        name = f["name"]
        data = f["data"]
        suffix = pathlib.Path(name).suffix.lower()

        if suffix in IMAGE_EXTENSIONS:
            b64 = _b64.b64encode(data).decode("ascii")
            images_b64.append(b64)
            if vision_svc and vision_svc.enabled:
                description = vision_svc.analyze(
                    data, f"Describe this image in detail. The filename is '{name}'.",
                    chat_model=model_name,
                )
                if _vision_analysis_failed(description):
                    context_parts.append(_with_workspace_hint(
                        f"[Attached image: {name} - vision analysis failed]",
                        description,
                        f,
                    ))
                else:
                    context_parts.append(
                        _with_workspace_hint(
                            f"[Attached image: {name} — ALREADY ANALYZED, do NOT call analyze_image]",
                            description,
                            f,
                        )
                    )
            else:
                context_parts.append(_with_workspace_hint(
                    f"[Attached image: {name} — vision is disabled, cannot analyze]",
                    "",
                    f,
                ))

        elif suffix == ".pdf":
            try:
                from pypdf import PdfReader
                reader = PdfReader(io.BytesIO(data))
                pages = []
                size = 0
                for i, page in enumerate(reader.pages, 1):
                    if size > budget:  # the rest isn't needed: what's shown ends before here anyway
                        break
                    text = page.extract_text() or ""
                    if text.strip():
                        pages.append((i, f"--- Page {i} ---\n{text}"))
                        size += len(pages[-1][1]) + 1
                if pages:
                    pieces[len(context_parts)] = _Pieces(name, True, pages, len(reader.pages), _workspace_hint(f),
                                                          _workspace_path(f))
                    context_parts.append(pieces[len(context_parts)].render(budget))
                else:
                    context_parts.append(_with_workspace_hint(
                        f"[Attached PDF: {name}, {len(reader.pages)} pages]", "(No extractable text found)", f))
            except Exception as exc:
                context_parts.append(_with_workspace_hint(
                    f"[Attached PDF: {name} — failed to extract text: {exc}]",
                    "",
                    f,
                ))

        elif suffix in DATA_EXTENSIONS:
            try:
                context_parts.append(_table_part(f, data, budget))
                tables[len(context_parts) - 1] = (f, data)
                attached_data_cache[name] = data
            except Exception as exc:
                context_parts.append(_with_workspace_hint(
                    f"[Attached data file: {name} — failed to parse: {exc}]",
                    "",
                    f,
                ))

        elif suffix in DOCUMENT_EXTENSIONS:
            part = _document_pieces(f, data, suffix)
            if isinstance(part, _Pieces):
                pieces[len(context_parts)] = part
                part = part.render(budget)
            context_parts.append(part)

        elif suffix in TEXT_EXTENSIONS:
            try:
                text = data.decode("utf-8", errors="replace")
                lines = list(enumerate(text.splitlines(keepends=True), 1))
                pieces[len(context_parts)] = _Pieces(name, False, lines, len(lines), _workspace_hint(f),
                                                  _workspace_path(f))
                context_parts.append(pieces[len(context_parts)].render(budget))
            except Exception as exc:
                context_parts.append(_with_workspace_hint(
                    f"[Attached file: {name} — failed to read: {exc}]",
                    "",
                    f,
                ))
        else:
            context_parts.append(_with_workspace_hint(
                f"[Attached file: {name} — unsupported file type '{suffix}']",
                "",
                f,
            ))

    # ── Total-budget cap: proportionally shrink if combined text > budget ──
    total_chars = sum(len(p) for p in context_parts)
    if total_chars > budget and len(context_parts) > 0:
        for idx, part in enumerate(context_parts):
            share = len(part) / total_chars
            cap = max(2_000, int(budget * share))
            if len(part) <= cap:
                continue
            if idx in pieces:
                context_parts[idx] = pieces[idx].render(cap)
                continue
            warnings.append("📎 An attachment was cut to fit the model's context")
            if idx in tables:
                context_parts[idx] = _table_part(*tables[idx], cap)
            else:
                # Each file gave one part, in order.
                path = _workspace_path(files[idx])
                then = f"{_read_on(path, 'it')}) before saying it doesn't hold something." if path else _read_on("", "")
                context_parts[idx] = part[:cap] + f"\n[Cut here to fit: the rest of this attachment isn't shown. {then}]"
    warnings.extend(warning for warning in (item.warning() for item in pieces.values()) if warning)

    return context_parts, images_b64, warnings, pieces
