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
    ".yml", ".toml", ".ini", ".cfg", ".log", ".sh", ".bat", ".ps1", ".sql",
    ".r", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".rb", ".php",
    ".swift", ".kt", ".lua", ".pl",
}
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

def materialize_chat_attachments(files: list[dict]) -> list[dict]:
    """Persist chat attachments and copy them into the workspace.

    Each file dict is updated with ``workspace_path`` when copying succeeds.
    """
    if not files:
        return []

    from row_bot.channels.media import copy_to_workspace, save_inbound_file

    manifest: list[dict] = []
    for f in files:
        name = str(f.get("name") or "attachment")
        data = f.get("data", b"")
        if not isinstance(data, (bytes, bytearray)):
            manifest.append({"name": name, "workspace_path": None, "error": "missing bytes"})
            continue
        try:
            saved = save_inbound_file(bytes(data), name)
            ws_rel = copy_to_workspace(saved, workspace_filename=name)
            if ws_rel:
                f["workspace_path"] = ws_rel
            f["saved_path"] = str(saved)
            manifest.append({
                "name": name,
                "saved_path": str(saved),
                "workspace_path": ws_rel,
                "size": len(data),
                "suffix": pathlib.Path(name).suffix.lower(),
            })
        except Exception as exc:
            logger.warning("Failed to materialize chat attachment %s: %s", name, exc)
            manifest.append({"name": name, "workspace_path": None, "error": str(exc)})
    return manifest

def _workspace_path(f: dict) -> str:
    return str(f.get("workspace_path") or "").replace("\\", "/").strip()


def _read_on(path: str, what: str) -> str:
    """The end of a cut's last line: how to read the rest (named here too: the head is far above), or to say so."""
    if not path:
        return "Say so; don't say the file doesn't hold something."
    return f'Read {what} with workspace_read_file (file_path "{path}"'


def _workspace_hint(f: dict) -> str:
    ws_path = _workspace_path(f)
    if not ws_path:
        return ""
    return (
        f"Workspace path: {ws_path}\n"
        "For full file access, call workspace_read_file with this exact "
        "workspace-relative path."
    )

def _with_workspace_hint(header: str, body: str, f: dict) -> str:
    hint = _workspace_hint(f)
    if hint:
        return f"{header}\n{hint}\n{body}".rstrip()
    return f"{header}\n{body}".rstrip()

@dataclass
class _Pieces:
    """A PDF's pages or a text file's lines, kept whole, so a cut (its own, or the total budget's) always ends
    on one and says which are missing, and where workspace_read_file reads on from. A cut that said "showing
    first 137,625 of 137,832 chars" of a part already cut once had the model believe it read the whole file."""

    name: str
    pdf: bool
    pieces: list[tuple[int, str]]  # (page or line number, its text)
    total: int  # pages in the PDF, or lines in the file
    hint: str  # the workspace path and how to read it, or ""
    path: str  # the workspace path, or "" when no copy was saved
    shown: int = 0  # the last page or line shown, after render()
    partial: bool = False  # only the start of the first one fitted

    def render(self, limit: int) -> str:
        joiner = "\n" if self.pdf else ""
        whole = joiner.join(text for _, text in self.pieces)
        head = f"[Attached PDF: {self.name}, {self.total} pages]" if self.pdf else f"[Attached file: {self.name}]"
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
        unit = "page" if self.pdf else "line"
        later = first + 1 if self.partial else first
        span = (f"{unit} {later:,}" if later == self.total else f"{unit}s {later:,}–{self.total:,}"
                ) if later <= self.total else ""
        if not self.partial:
            return span, later < self.total
        return (f"the rest of {unit} {first:,}" + (f" and {span}" if span else "")), bool(span)

    def _head(self, first: int) -> str:
        unit = "page" if self.pdf else "line"
        if self.partial:
            shown = f"only the start of {unit} {first:,} is shown here"
        else:
            shown = f"{unit}s 1–{self.shown:,} are shown here" if self.shown > 1 else f"{unit} 1 is shown here"
        missing, plural = self._missing(first)
        kind = f"PDF: {self.name}, {self.total} pages" if self.pdf else f"file: {self.name}, {self.total:,} lines"
        return f"[Attached {kind}; {shown}, {missing} {'are' if plural else 'is'} not]"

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
        if self.pdf:
            return f"📎 {self.name}: {self.total} pages, only the first {self.shown} shown"
        return f"📎 {self.name}: {self.total:,} lines, only the first {self.shown:,} shown"


def _join(head: str, hint: str, body: str) -> str:
    return f"{head}\n{hint}\n{body}".rstrip() if hint else f"{head}\n{body}".rstrip()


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
    budget = file_budget(model_name)
    context_parts: list[str] = []
    pieces: dict[int, _Pieces] = {}  # context_parts' index -> its pages or lines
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
                from row_bot.data_reader import read_data_file
                buf = io.BytesIO(data)
                summary = read_data_file(buf, name=name, max_chars=budget)
                context_parts.append(_with_workspace_hint(
                    f"[Attached data file: {name}]",
                    summary,
                    f,
                ))
                attached_data_cache[name] = data
            except Exception as exc:
                context_parts.append(_with_workspace_hint(
                    f"[Attached data file: {name} — failed to parse: {exc}]",
                    "",
                    f,
                ))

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
            else:
                warnings.append("📎 An attachment was cut to fit the model's context")
                # Each file gave one part, in order.
                path = _workspace_path(files[idx])
                then = f"{_read_on(path, 'it')}) before saying it doesn't hold something." if path else _read_on("", "")
                context_parts[idx] = part[:cap] + f"\n[Cut here to fit: the rest of this attachment isn't shown. {then}]"
    warnings.extend(warning for warning in (item.warning() for item in pieces.values()) if warning)

    return "\n\n".join(context_parts), images_b64, warnings
