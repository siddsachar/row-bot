"""The text of Word (.docx) and EPUB files, read with the standard library only.

One reader for every route (H1): a file attached to a chat, ``workspace_read_file`` reading it on from an
offset, and Documents indexing it all see the same paragraphs and sections, in the same order. Old binary
Word files (.doc) have no reader here; they are refused with words that say what to do.

The files are anybody's. They are streamed, never built into a tree, within limits on their size and their
markup, so a small file can't fill the memory or keep Row-Bot busy for minutes; Stop is heard while one is read.
A file that is damaged, locked or over a limit is refused, never handed back in part as if it were whole.
"""
from __future__ import annotations

import codecs
import io
import logging
import lzma
import posixpath
import re
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import BinaryIO
from urllib.parse import unquote
from xml.etree import ElementTree

logger = logging.getLogger(__name__)

DOCUMENT_TEXT_EXTENSIONS = frozenset({".docx", ".epub"})
OLD_WORD_REFUSAL = ("Old Word files (.doc) can't be read. Open it in Word, save it as .docx (Word Document), "
                    "and add that file instead.")

# A real chapter is well under 1 MB, and the longest books kept as a single page (a whole Bible, Shakespeare's
# complete works) are 5 to 10 MB of markup. A Word file has about 10 KB of XML a page.
_MAX_PAGE_BYTES = 16 * 1024 * 1024
_MAX_BOOK_BYTES = 64 * 1024 * 1024
_MAX_WORD_BYTES = 64 * 1024 * 1024
_MAX_LIST_BYTES = 8 * 1024 * 1024  # The parts that only name others: relationships, an EPUB's package.
# Reading time follows the number of tags, not the size: about a second for each 500,000.
_MAX_TAGS = 4_000_000
_MAX_LIST_TAGS = 200_000
_MAX_UNPACKED_BYTES = 1024 * 1024 * 1024  # Everything in the file, its pictures too.
_MAX_MEMBERS = 20_000
_MAX_TABLES_DEEP = 40  # Tables inside tables beyond this read as the text of the one around them.
_READ = 64 * 1024
_STOP_EVERY = 20_000  # Tags between two looks at Stop inside one page.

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


class _MissingPart(DocumentTextError):
    """The file names a part it doesn't hold."""


def _damaged(kind: str) -> DocumentTextError:
    return DocumentTextError(f"This isn't a readable {kind} file (it may be damaged).")


def _too_large(kind: str) -> DocumentTextError:
    return DocumentTextError(f"This {kind} file's text is larger than Row-Bot reads.")


def _locked(kind: str) -> DocumentTextError:
    return DocumentTextError(f"This {kind} file is protected with a password. Remove the password, then add it again.")


def _check_stop() -> None:
    """Stop, in a chat, ends the read; Documents checks its own between pages."""
    from row_bot.cancellation import current_cancellation_scope

    scope = current_cancellation_scope()
    if scope is not None and scope.is_cancelled():
        raise InterruptedError("execution_cancelled")


def _is_locked_office_file(source: Source) -> bool:
    """Word keeps a document with a password in its old container, not a zip."""
    signature = b"\xd0\xcf\x11\xe0"
    try:
        if isinstance(source, bytes):
            return source.startswith(signature)
        if isinstance(source, (str, Path)):
            with open(source, "rb") as handle:
                return handle.read(4) == signature
        source.seek(0)
        return source.read(4) == signature
    except OSError:
        return False


def _zip(source: Source, kind: str) -> zipfile.ZipFile:
    stream = io.BytesIO(source) if isinstance(source, bytes) else source
    try:
        archive = zipfile.ZipFile(stream)
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError) as exc:
        raise (_locked(kind) if kind == "Word" and _is_locked_office_file(source) else _damaged(kind)) from exc
    members = archive.infolist()
    if len(members) > _MAX_MEMBERS or sum(item.file_size for item in members) > _MAX_UNPACKED_BYTES:
        archive.close()
        raise DocumentTextError(f"This {kind} file unpacks to more than Row-Bot reads.")
    return archive


def _pieces(archive: zipfile.ZipFile, name: str, kind: str, *, limit: int, tags: int) -> Iterator[bytes]:
    """One part's bytes, a piece at a time, refused once they pass *limit* or hold more than *tags* tags.

    What is read is counted, not what the zip says: a size that lies ends in the zip's own check, as damage.
    """
    try:
        info = archive.getinfo(name)
    except KeyError as exc:
        raise _MissingPart(f"This isn't a readable {kind} file: {name} is missing.") from exc
    if info.flag_bits & 0x1:
        raise _locked(kind)
    if info.file_size > limit:
        raise _too_large(kind)
    size = found = 0
    try:
        with archive.open(info) as handle:
            while True:
                _check_stop()
                piece = handle.read(_READ)
                if not piece:
                    return
                size += len(piece)
                found += piece.count(b"<")
                if size > limit or found > tags:
                    raise _too_large(kind)
                yield piece
    except (InterruptedError, DocumentTextError):
        raise
    except (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, OSError, RuntimeError, ValueError) as exc:
        # RuntimeError includes a compression this Python doesn't have (NotImplementedError).
        raise _damaged(kind) from exc


def _xml(archive: zipfile.ZipFile, name: str, kind: str) -> ElementTree.Element:
    """A small part that names others, as a tree."""
    data = b"".join(_pieces(archive, name, kind, limit=_MAX_LIST_BYTES, tags=_MAX_LIST_TAGS))
    try:
        return ElementTree.fromstring(data)
    except (ElementTree.ParseError, LookupError, ValueError) as exc:
        raise _damaged(kind) from exc


def _local(tag: object) -> str:
    return str(tag).rsplit("}", 1)[-1]


# ── Word ──────────────────────────────────────────────────────────────────


def _main_part(archive: zipfile.ZipFile) -> str:
    """The document part `_rels/.rels` names, else Word's usual one."""
    try:
        rels = _xml(archive, "_rels/.rels", "Word")
    except _MissingPart:
        return "word/document.xml"
    for rel in rels:
        if str(rel.get("Type") or "").endswith(_OFFICE_DOCUMENT) and rel.get("Target"):
            return posixpath.normpath(str(rel.get("Target")).lstrip("/"))
    return "word/document.xml"


class _WordText:
    """What the XML parser tells of a Word document: only its paragraphs are kept, never its tree."""

    def __init__(self) -> None:
        self.ready: list[str] = []
        self._open: list[list[str]] = []  # Paragraphs being read: one holds another in a text box.
        # Open tables: each a list of rows, the last row a list of cells, the last cell a list of texts.
        self._tables: list[list[list[list[str]]]] = []
        self._deeper = 0
        self._text = False

    def doctype(self, _name: str, _public: str | None, _system: str | None) -> None:
        raise _damaged("Word")  # Word writes none; one could only define entities that grow or point elsewhere.

    def start(self, tag: str, _attributes: dict[str, str]) -> None:
        if tag == f"{_W}t":
            self._text = True
        elif tag == f"{_W}p":
            self._open.append([])
        elif tag == f"{_W}tbl":
            if len(self._tables) < _MAX_TABLES_DEEP:
                self._tables.append([])
            else:
                self._deeper += 1
        elif tag == f"{_W}tr" and self._tables and not self._deeper:
            self._tables[-1].append([])
        elif tag == f"{_W}tc" and self._tables and self._tables[-1] and not self._deeper:
            self._tables[-1][-1].append([])
        elif tag == f"{_W}tab" and self._open:
            self._open[-1].append("\t")
        elif tag in (f"{_W}br", f"{_W}cr") and self._open:
            self._open[-1].append(" ")

    def data(self, text: str) -> None:
        if self._text and self._open:
            self._open[-1].append(text)

    def end(self, tag: str) -> None:
        if tag == f"{_W}t":
            self._text = False
        elif tag == f"{_W}p" and self._open:
            text = " ".join("".join(self._open.pop()).split())
            if text:
                self._keep([text])
        elif tag == f"{_W}tbl" and self._deeper:
            self._deeper -= 1
        elif tag == f"{_W}tbl" and self._tables:
            lines = [" | ".join(" ".join(cell) for cell in row) for row in self._tables.pop()]
            self._keep([line for line in lines if line.replace("|", "").strip()])

    def _keep(self, lines: list[str]) -> None:
        if self._tables and self._tables[-1] and self._tables[-1][-1]:
            self._tables[-1][-1][-1].extend(lines)  # A table inside a cell joins that cell's text.
        else:
            self.ready.extend(lines)

    def close(self) -> None:
        return None


def iter_docx_paragraphs(source: Source) -> Iterator[str]:
    """``docx_paragraphs``, as they are read. Only a read that ends without an error had the whole document."""
    words = _WordText()
    parser = ElementTree.XMLParser(target=words)
    with _zip(source, "Word") as archive:
        try:
            for piece in _pieces(archive, _main_part(archive), "Word", limit=_MAX_WORD_BYTES, tags=_MAX_TAGS):
                parser.feed(piece)
                yield from words.ready
                words.ready.clear()
            parser.close()
        except (ElementTree.ParseError, LookupError) as exc:
            raise _damaged("Word") from exc
    yield from words.ready


def docx_paragraphs(source: Source) -> list[str]:
    """A Word document's paragraphs in reading order, a table row as one ("cell | cell"), empty ones left out.

    Each is one line: a line break inside a paragraph becomes a space, so paragraph N is line N of
    ``"\\n".join(...)``, which is how ``workspace_read_file`` reads it on.
    """
    return list(iter_docx_paragraphs(source))


# ── EPUB ──────────────────────────────────────────────────────────────────


def _rootfile(archive: zipfile.ZipFile) -> str:
    container = _xml(archive, "META-INF/container.xml", "EPUB")
    for element in container.iter():
        if _local(element.tag) == "rootfile" and element.get("full-path"):
            return posixpath.normpath(str(element.get("full-path")).lstrip("/"))
    raise DocumentTextError("This isn't a readable EPUB file: it names no book inside.")


def _spine(archive: zipfile.ZipFile) -> list[str]:
    """The book's reading order: the zip names of its spine's pages."""
    opf_path = _rootfile(archive)
    package = _xml(archive, opf_path, "EPUB")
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
    return list(dict.fromkeys(pages))  # A page is read once, however often it is named.


# Tags inside a line of text; any other tag ends the line.
_INLINE = frozenset("""a abbr b bdi bdo big cite code del dfn em font i ins kbd label mark q s samp small span strike
strong sub sup time tt u var wbr""".split())
_HEADINGS = frozenset({"h1", "h2", "h3"})
_HIDDEN = frozenset({"head", "script", "style"})
_ENCODING = re.compile(rb"(?:encoding|charset)\s*=\s*[\"']?\s*([A-Za-z0-9_-]{2,24})", re.IGNORECASE)
# What books are written in. Python's other codecs aren't for text from strangers (some take minutes, or unpack).
_TEXT_CODECS = re.compile(r"utf-?8|(us-)?ascii|latin-?1|iso-?8859-\d{1,2}|(windows-|cp)(125\d|932|936|949|950)|"
                          r"shift[_-]jis|euc-(jp|kr)|gb2312|gbk|gb18030|big5|koi8-[ru]", re.IGNORECASE)


class _PageText(HTMLParser):
    """The text of an EPUB page and its first heading: only the words are kept, never a tree."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._hidden = ""
        self._heading = ""
        self._title: tuple[int, int] | None = None  # Where the first heading's words are in the parts.
        self._began = 0
        self._tags = 0

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        self._tags += 1
        if not self._tags % _STOP_EVERY:
            _check_stop()
        if tag == "body":
            self._hidden = ""  # A head left open ends where the body starts.
        elif tag in _HIDDEN and not self._hidden:
            self._hidden = tag
        if tag not in _INLINE:
            self._parts.append("\n")
        if tag in _HEADINGS and self._title is None and not self._heading and not self._hidden:
            self._heading, self._began = tag, len(self._parts)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _INLINE:
            self._parts.append("\n")  # <br/>, or an empty <script/> or <p/>: nothing is inside it.

    def handle_endtag(self, tag: str) -> None:
        if tag == self._hidden:
            self._hidden = ""
        if self._heading and tag == self._heading:
            if any(part.strip() for part in self._parts[self._began:]):
                self._title = (self._began, len(self._parts))
            self._heading = ""
        if tag not in _INLINE:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self._parts.append(data)

    def result(self) -> tuple[str, str]:
        title, parts = "", self._parts
        if self._title:
            began, ended = self._title
            title = " ".join("".join(parts[began:ended]).split())
            if not any(part.strip() for part in parts[:began]):
                parts = parts[ended:]  # The section's heading names it; it isn't said twice.
        lines = (" ".join(line.split()) for line in "".join(parts).splitlines())
        return title, "\n".join(line for line in lines if line)


def _decoded(data: bytes) -> str:
    """A page's characters: by its byte order mark, else as it says, else UTF-8."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", "replace")
    said = _ENCODING.search(data[:1024])
    name = said.group(1).decode("ascii") if said else ""
    try:
        return data.decode(name if _TEXT_CODECS.fullmatch(name) else "utf-8-sig", "replace")
    except LookupError:
        return data.decode("utf-8-sig", "replace")


def _page_text(data: bytes) -> tuple[str, str]:
    page = _PageText()
    try:
        page.feed(_decoded(data))
        page.close()
    except AssertionError as exc:  # How html.parser refuses a declaration it can't read.
        raise _damaged("EPUB") from exc
    return page.result()


def iter_epub_sections(source: Source) -> Iterator[Section]:
    """``epub_sections``, as they are read. Only a read that ends without an error had the whole book."""
    size = tags = 0
    with _zip(source, "EPUB") as archive:
        for name in _spine(archive):
            try:
                data = b"".join(_pieces(archive, name, "EPUB", limit=min(_MAX_PAGE_BYTES, _MAX_BOOK_BYTES - size),
                                        tags=_MAX_TAGS - tags))
            except _MissingPart:
                logger.debug("An EPUB page its spine names is missing: %s", name)
                continue
            size += len(data)
            tags += data.count(b"<")
            title, text = _page_text(data)
            if text:
                yield Section(title[:200], text)


def epub_sections(source: Source) -> list[Section]:
    """An EPUB's sections in reading order, each with its first heading; pages with no text are left out."""
    return list(iter_epub_sections(source))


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
        for number, section in enumerate(iter_epub_sections(source)):
            yield number, section.title, section.text
        return
    if extension == ".doc":
        raise DocumentTextError(OLD_WORD_REFUSAL)
    if extension != ".docx":
        raise DocumentTextError(f"Unsupported file type: {extension}")
    page: list[str] = []
    size = 0
    number = 0
    for paragraph in iter_docx_paragraphs(source):
        if page and size + len(paragraph) + 1 > page_chars:
            yield number, "", "\n".join(page)
            number += 1
            page, size = [], 0
        page.append(paragraph)
        size += len(paragraph) + 1
    if page:
        yield number, "", "\n".join(page)
