"""Word and EPUB files made to harm their reader (H1): refused in plain words, or read quickly within limits.

Every file is built in memory and small; the limits are lowered where a case is about reaching them.
"""

from __future__ import annotations

import io
import time
import tracemalloc
import zipfile

import pytest

from row_bot import cancellation, document_text
from row_bot.document_text import DocumentTextError

pytestmark = pytest.mark.subsystem

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
DAMAGED = r"isn't a readable (Word|EPUB) file \(it may be damaged\)"
TOO_LARGE = "text is larger than Row-Bot reads"
LAUGHS = ('<!DOCTYPE x [<!ENTITY a "ha">' + "".join(
    f'<!ENTITY {chr(98 + n)} "{f"&{chr(97 + n)};" * 10}">' for n in range(9)) + "]>")


def _zipped(parts: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in parts.items():
            # A fixed date: the same file each time it is made.
            archive.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), text, zipfile.ZIP_DEFLATED)
    return out.getvalue()


def _word(body: str, before: str = "") -> bytes:
    return _zipped({"word/document.xml": f"{before}<w:document {W}><w:body>{body}</w:body></w:document>"})


def _paragraph(text: str) -> str:
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def _book(*pages: str, spine: str = "") -> bytes:
    items = "".join(f'<item id="p{n}" href="p{n}.xhtml" media-type="application/xhtml+xml"/>' for n in range(len(pages)))
    refs = spine or "".join(f'<itemref idref="p{n}"/>' for n in range(len(pages)))
    return _zipped({"META-INF/container.xml": '<c><rootfile full-path="b.opf"/></c>', "b.opf": f"<p>{items}{refs}</p>",
                    **{f"p{n}.xhtml": page for n, page in enumerate(pages)}})


def _header_size(data: bytes, name: str, size: int) -> bytes:
    """The same zip with *name*'s unpacked size written as *size* in both of its headers."""
    out = bytearray(data)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        real = archive.getinfo(name).file_size
    for signature, offset in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):
        at = 0
        while (at := out.find(signature, at)) >= 0:
            if int.from_bytes(out[at + offset:at + offset + 4], "little") == real:
                out[at + offset:at + offset + 4] = size.to_bytes(4, "little")
            at += 4
    return bytes(out)


def _read(data: bytes, extension: str) -> str:
    return document_text.document_text(data, extension)


def test_nested_entities_never_grow() -> None:
    tracemalloc.start()
    try:
        with pytest.raises(DocumentTextError, match=DAMAGED):
            _read(_word(_paragraph("&j;"), LAUGHS), ".docx")
        assert "haha" not in _read(_book(LAUGHS + "<html><p>&j; end</p></html>"), ".epub")
        assert tracemalloc.get_traced_memory()[1] < 8_000_000
    finally:
        tracemalloc.stop()


def test_an_external_entity_is_never_read(tmp_path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("the hidden words", encoding="utf-8")
    entity = f'<!DOCTYPE x [<!ENTITY s SYSTEM "{secret.as_uri()}">]>'

    with pytest.raises(DocumentTextError, match=DAMAGED):
        _read(_word(_paragraph("&s;"), entity), ".docx")
    assert "hidden words" not in _read(_book(f"{entity}<html><p>&s; end</p></html>"), ".epub")
    # In the parts that name others too.
    package = _zipped({"META-INF/container.xml": f'{entity}<c><rootfile full-path="b.opf"/>&s;</c>'})
    with pytest.raises(DocumentTextError):
        _read(package, ".epub")


@pytest.mark.parametrize(("data", "name", "extension"), [
    (_word(_paragraph("hello " * 5000)), "word/document.xml", ".docx"),
    (_book("<p>first</p>", "<p>" + "hello " * 5000 + "</p>"), "p1.xhtml", ".epub"),
], ids=["word", "epub"])
def test_a_size_that_lies_is_damage_never_part_of_the_text(data, name, extension) -> None:
    assert "hello" in _read(data, extension)
    with pytest.raises(DocumentTextError, match=DAMAGED):
        _read(_header_size(data, name, 200), extension)


def test_what_is_unpacked_is_limited_and_says_so(monkeypatch) -> None:
    monkeypatch.setattr(document_text, "_MAX_WORD_BYTES", 4_000)
    monkeypatch.setattr(document_text, "_MAX_PAGE_BYTES", 4_000)
    monkeypatch.setattr(document_text, "_MAX_BOOK_BYTES", 6_000)
    page = "<p>" + "word " * 700 + "</p>"

    with pytest.raises(DocumentTextError, match=TOO_LARGE):
        _read(_word(_paragraph("word " * 1000)), ".docx")
    with pytest.raises(DocumentTextError, match=TOO_LARGE):
        _read(_book("<p>" + "word " * 1000 + "</p>"), ".epub")
    assert "word" in _read(_book(page), ".epub")
    with pytest.raises(DocumentTextError, match=TOO_LARGE):
        _read(_book(page, page), ".epub")  # Each fits; the book doesn't.


def test_markup_without_words_is_limited_and_kept_out_of_memory(monkeypatch) -> None:
    paragraphs, pages = _word("<w:p/>" * 50_000), _book("<p></p>" * 25_000)
    tracemalloc.start()
    try:
        assert _read(paragraphs, ".docx") == "" and _read(pages, ".epub") == ""
        assert tracemalloc.get_traced_memory()[1] < 8_000_000
    finally:
        tracemalloc.stop()

    monkeypatch.setattr(document_text, "_MAX_TAGS", 40_000)
    with pytest.raises(DocumentTextError, match=TOO_LARGE):
        _read(paragraphs, ".docx")
    with pytest.raises(DocumentTextError, match=TOO_LARGE):
        _read(pages, ".epub")


def test_too_many_parts_are_refused_and_a_page_named_again_is_read_once(monkeypatch) -> None:
    repeated = _book("<p>Once.</p>", spine='<itemref idref="p0"/>' * 500)
    assert _read(repeated, ".epub").count("Once.") == 1

    monkeypatch.setattr(document_text, "_MAX_MEMBERS", 5)
    with pytest.raises(DocumentTextError, match="unpacks to more than Row-Bot reads"):
        _read(_zipped({"word/document.xml": "<a/>", **{f"part{n}": "" for n in range(6)}}), ".docx")


def test_damaged_and_locked_files_say_so() -> None:
    corrupt = bytearray(_word(_paragraph("hello " * 500)))
    corrupt[60:90] = b"\xff" * 30
    locked = bytearray(_word(_paragraph("hello")))
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        locked[locked.find(signature) + offset] |= 1
    unknown = bytearray(_word(_paragraph("hello")))
    for signature, offset in ((b"PK\x03\x04", 8), (b"PK\x01\x02", 10)):
        unknown[unknown.find(signature) + offset] = 97

    for data in (bytes(corrupt), bytes(unknown), _word(_paragraph("hello"))[:-40], b"not a zip"):
        with pytest.raises(DocumentTextError, match=DAMAGED):
            _read(data, ".docx")
    # A zip's own password, and Word's: a document with one is kept in Office's old container.
    for data in (bytes(locked), b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600):
        with pytest.raises(DocumentTextError, match="protected with a password"):
            _read(data, ".docx")


def test_thousands_of_tables_inside_tables_are_read() -> None:
    deep = "<w:tbl><w:tr><w:tc>" * 5000 + _paragraph("inside") + "</w:tc></w:tr></w:tbl>" * 5000

    assert _read(_word(deep + _paragraph("after")), ".docx") == "inside\nafter"
    assert "x" in _read(_book("<div>" * 5000 + "x"), ".epub")


def test_stop_ends_a_read_part_way(monkeypatch) -> None:
    monkeypatch.setattr(document_text, "_STOP_EVERY", 100)
    scope = cancellation.CancellationScope()
    seen: list[str] = []
    with cancellation.use_cancellation_scope(scope), pytest.raises(InterruptedError):
        for section in document_text.iter_epub_sections(_book("<p>One.</p>", "<p>Two.</p>" * 1000)):
            seen.append(section.text)
            scope.cancel()
    assert seen == ["One."]

    started = time.monotonic()
    with cancellation.use_cancellation_scope(scope), pytest.raises(InterruptedError):
        document_text._page_text(b"<p></p>" * 200)
    assert time.monotonic() - started < 5


def test_a_page_reads_as_lines_of_words_in_the_encoding_it_names() -> None:
    page = ('<?xml version="1.0" encoding="ISO-8859-1"?><html><head><title>x</title><style>p{}</style></head><body>'
            "<h1>The <i>Harbour</i></h1><p><span>T</span>he caf\xe9<br/>opens <b>late</b>.</p>"
            "<table><tr><td>One</td><td>Two</td></tr></table></body></html>").encode("latin-1")

    assert document_text._page_text(page) == ("The Harbour", "The caf\xe9\nopens late.\nOne\nTwo")
    # An encoding that isn't for text is not used.
    assert document_text._page_text(b'<?xml encoding="punycode"?><p>plain-words</p>')[1] == "plain-words"
