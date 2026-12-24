"""The text of Word (.docx) and EPUB files, read with the standard library and Beautiful Soup only.

One reader for every route (H1): a file attached to a chat, ``workspace_read_file`` reading it on from an
offset, and Documents indexing it all see the same paragraphs and sections, in the same order. Old binary
Word files (.doc) have no reader here; they are refused with words that say what to do.
"""
from __future__ import annotations

import io
import logging
import posixpath
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from urllib.parse import unquote
from xml.etree import ElementTree

logger = logging.getLogger(__name__)

DOCUMENT_TEXT_EXTENSIONS = frozenset({".docx", ".epub"})
OLD_WORD_REFUSAL = ("Old Word files (.doc) can't be read. Open it in Word, save it as .docx (Word Document), "
                    "and add that file instead.")

# A zip's own sizes are checked before anything is read, so a small file can't unpack into gigabytes.
_MAX_MEMBER_BYTES = 128 * 1024 * 1024
_MAX_TEXT_BYTES = 256 * 1024 * 1024
_MAX_MEMBERS = 20_000

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_OFFICE_DOCUMENT = "/officeDocument"

Source = str | Path | bytes | BinaryIO


class DocumentTextError(ValueError):
    """The file can't be read as the document its name says; the message says why, in the person's words."""


@dataclass(frozen=True)
class Section:
    """One part of an EPUB's reading order: its heading (or "") and its text."""

    title: str
    text: str


def _zip(source: Source, kind: str) -> zipfile.ZipFile:
    stream = io.BytesIO(source) if isinstance(source, bytes) else source
    try:
        archive = zipfile.ZipFile(stream)
    except (zipfile.BadZipFile, OSError) as exc:
        raise DocumentTextError(f"This isn't a readable {kind} file (it may be damaged).") from exc
    members = archive.infolist()
    if len(members) > _MAX_MEMBERS or sum(item.file_size for item in members) > 4 * _MAX_TEXT_BYTES:
        archive.close()
        raise DocumentTextError(f"This {kind} file unpacks to more than Row-Bot reads.")
    return archive


def _member(archive: zipfile.ZipFile, name: str, kind: str) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError as exc:
        raise DocumentTextError(f"This isn't a readable {kind} file: {name} is missing.") from exc
    if info.file_size > _MAX_MEMBER_BYTES:
        raise DocumentTextError(f"This {kind} file's text is larger than Row-Bot reads.")
    with archive.open(info) as handle:
        return handle.read(_MAX_MEMBER_BYTES + 1)[:_MAX_MEMBER_BYTES]


def _xml(data: bytes, kind: str) -> ElementTree.Element:
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise DocumentTextError(f"This isn't a readable {kind} file (it may be damaged).") from exc


def _local(tag: object) -> str:
    return str(tag).rsplit("}", 1)[-1]


# ── Word ──────────────────────────────────────────────────────────────────


def _main_part(archive: zipfile.ZipFile) -> str:
    """The document part `_rels/.rels` names, else Word's usual one."""
    try:
        rels = _xml(_member(archive, "_rels/.rels", "Word"), "Word")
    except DocumentTextError:
        return "word/document.xml"
    for rel in rels:
        if str(rel.get("Type") or "").endswith(_OFFICE_DOCUMENT) and rel.get("Target"):
            return posixpath.normpath(str(rel.get("Target")).lstrip("/"))
    return "word/document.xml"


def docx_paragraphs(source: Source) -> list[str]:
    """A Word document's paragraphs in reading order, a table row as one ("cell | cell"), empty ones left out.

    Each is one line: a line break inside a paragraph becomes a space, so paragraph N is line N of
    ``"\\n".join(...)``, which is how ``workspace_read_file`` reads it on.
    """
    with _zip(source, "Word") as archive:
        data = _member(archive, _main_part(archive), "Word")
    paragraphs: list[str] = []
    # A stack of open tables: each a list of rows, the last row a list of cells, the last cell a list of texts.
    tables: list[list[list[list[str]]]] = []
    runs: list[str] = []
    try:
        for event, element in ElementTree.iterparse(io.BytesIO(data), events=("start", "end")):
            name = element.tag
            if event == "start":
                if name == f"{_W}tbl":
                    tables.append([])
                elif name == f"{_W}tr" and tables:
                    tables[-1].append([])
                elif name == f"{_W}tc" and tables and tables[-1]:
                    tables[-1][-1].append([])
                elif name == f"{_W}p":
                    runs = []
                continue
            if name == f"{_W}t":
                runs.append(element.text or "")
            elif name == f"{_W}tab":
                runs.append("\t")
            elif name in (f"{_W}br", f"{_W}cr"):
                runs.append(" ")
            elif name == f"{_W}p":
                text = " ".join("".join(runs).split())
                runs = []
                if tables and tables[-1] and tables[-1][-1]:
                    tables[-1][-1][-1].append(text)
                elif text:
                    paragraphs.append(text)
                element.clear()
            elif name == f"{_W}tbl" and tables:
                rows = tables.pop()
                lines = [" | ".join(" ".join(part for part in cell if part) for cell in row) for row in rows]
                lines = [line for line in lines if line.replace("|", "").strip()]
                if tables and tables[-1] and tables[-1][-1]:
                    tables[-1][-1][-1].extend(lines)  # A table inside a cell joins that cell's text.
                else:
                    paragraphs.extend(lines)
                element.clear()
    except ElementTree.ParseError as exc:
        raise DocumentTextError("This isn't a readable Word file (it may be damaged).") from exc
    return paragraphs


# ── EPUB ──────────────────────────────────────────────────────────────────


def _rootfile(archive: zipfile.ZipFile) -> str:
    container = _xml(_member(archive, "META-INF/container.xml", "EPUB"), "EPUB")
    for element in container.iter():
        if _local(element.tag) == "rootfile" and element.get("full-path"):
            return posixpath.normpath(str(element.get("full-path")).lstrip("/"))
    raise DocumentTextError("This isn't a readable EPUB file: it names no book inside.")


def _spine(archive: zipfile.ZipFile) -> list[str]:
    """The book's reading order: the zip names of its spine's pages."""
    opf_path = _rootfile(archive)
    package = _xml(_member(archive, opf_path, "EPUB"), "EPUB")
    base = posixpath.dirname(opf_path)
    manifest: dict[str, tuple[str, str]] = {}
    order: list[str] = []
    for element in package.iter():
        local = _local(element.tag)
        if local == "item" and element.get("id") and element.get("href"):
            href = unquote(str(element.get("href")).split("#", 1)[0])
            manifest[str(element.get("id"))] = (posixpath.normpath(posixpath.join(base, href)),
                                                str(element.get("media-type") or ""))
        elif local == "itemref" and element.get("idref") and element.get("linear", "yes") != "no":
            order.append(str(element.get("idref")))
    pages = [manifest[idref][0] for idref in order if idref in manifest
             and ("html" in manifest[idref][1] or manifest[idref][0].lower().endswith((".xhtml", ".html", ".htm")))]
    if not pages:
        raise DocumentTextError("This EPUB has no pages to read.")
    return pages


def _page_text(data: bytes) -> tuple[str, str]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(data, "html.parser")
    for hidden in soup(["script", "style", "head"]):
        hidden.decompose()
    heading = soup.find(["h1", "h2", "h3"])
    title = " ".join(heading.get_text(" ").split()) if heading else ""
    lines = [cleaned for cleaned in (" ".join(line.split()) for line in soup.get_text("\n").splitlines()) if cleaned]
    if title and lines and lines[0] == title:
        lines = lines[1:]  # The section's heading names it; it isn't said twice.
    return title, "\n".join(lines)


def epub_sections(source: Source) -> list[Section]:
    """An EPUB's sections in reading order, each with its first heading; pages with no text are left out."""
    sections: list[Section] = []
    read = 0
    with _zip(source, "EPUB") as archive:
        for name in _spine(archive):
            try:
                data = _member(archive, name, "EPUB")
            except DocumentTextError:
                logger.debug("An EPUB page its spine names is missing: %s", name)
                continue
            read += len(data)
            if read > _MAX_TEXT_BYTES:
                raise DocumentTextError("This EPUB's text is larger than Row-Bot reads.")
            title, text = _page_text(data)
            if text:
                sections.append(Section(title[:200], text))
    return sections


def section_heading(number: int, section: Section) -> str:
    """How a section starts wherever its text is shown: "--- Section 3: The Harbour ---"."""
    return f"--- Section {number}: {section.title} ---" if section.title else f"--- Section {number} ---"


def document_text(source: Source, extension: str) -> str:
    """The whole text ``workspace_read_file`` pages through: a paragraph a line, or headed sections."""
    extension = extension.lower()
    if extension == ".docx":
        return "\n".join(docx_paragraphs(source))
    if extension == ".epub":
        return "\n\n".join(f"{section_heading(number, section)}\n{section.text}"
                           for number, section in enumerate(epub_sections(source), 1))
    if extension == ".doc":
        raise DocumentTextError(OLD_WORD_REFUSAL)
    raise DocumentTextError(f"Unsupported file type: {extension}")


def iter_pages(source: Source, extension: str, *, page_chars: int) -> Iterator[tuple[int, str, str]]:
    """(page, title, text) for Documents: an EPUB's sections, or a Word file's paragraphs in pages of about
    *page_chars*. Pages count from 0, as the other loaders' do."""
    extension = extension.lower()
    if extension == ".epub":
        for number, section in enumerate(epub_sections(source)):
            yield number, section.title, section.text
        return
    if extension == ".doc":
        raise DocumentTextError(OLD_WORD_REFUSAL)
    if extension != ".docx":
        raise DocumentTextError(f"Unsupported file type: {extension}")
    page: list[str] = []
    size = 0
    number = 0
    for paragraph in docx_paragraphs(source):
        if page and size + len(paragraph) + 1 > page_chars:
            yield number, "", "\n".join(page)
            number += 1
            page, size = [], 0
        page.append(paragraph)
        size += len(paragraph) + 1
    if page:
        yield number, "", "\n".join(page)
