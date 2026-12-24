"""Small Word (.docx) and EPUB files built in memory, for the readers' tests (H1). No library writes them, so
the readers are tested against the formats, not against another reader's output."""
from __future__ import annotations

import io
import zipfile
from html import escape

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _paragraph(text: str) -> str:
    # A tab and a line break inside a paragraph, as Word writes them, when the text holds "\t" or "\n".
    runs = []
    for index, line in enumerate(text.split("\n")):
        if index:
            runs.append("<w:r><w:br/></w:r>")
        for part_index, part in enumerate(line.split("\t")):
            if part_index:
                runs.append("<w:r><w:tab/></w:r>")
            runs.append(f'<w:r><w:t xml:space="preserve">{escape(part)}</w:t></w:r>')
    return f"<w:p>{''.join(runs)}</w:p>"


def docx_bytes(paragraphs: list[str], *, table: list[list[str]] | None = None, empty_between: bool = False) -> bytes:
    """A Word file: *paragraphs*, then *table* (rows of cells), with an empty paragraph between each if asked."""
    body = []
    for text in paragraphs:
        body.append(_paragraph(text))
        if empty_between:
            body.append("<w:p/>")
    if table:
        rows = "".join("<w:tr>" + "".join(f"<w:tc>{_paragraph(cell)}</w:tc>" for cell in row) + "</w:tr>"
                       for row in table)
        body.append(f"<w:tbl>{rows}</w:tbl>")
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<w:document xmlns:w="{_W}"><w:body>{"".join(body)}<w:sectPr/></w:body></w:document>')
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", (
            '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
            'content-types"><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/'
            'document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.'
            'main+xml"/></Types>'))
        archive.writestr("_rels/.rels", (
            '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/'
            'package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'))
        archive.writestr("word/document.xml", document)
    return output.getvalue()


def epub_bytes(sections: list[tuple[str, str]], *, blank_page: bool = False) -> bytes:
    """An EPUB whose spine holds *sections* (heading, text) in order; with *blank_page*, a page with no text
    first (a cover), and always a page left out of the reading order (linear="no")."""
    pages = [(f"text/part{index}.xhtml", heading, text) for index, (heading, text) in enumerate(sections, 1)]
    if blank_page:
        pages.insert(0, ("text/cover.xhtml", "", ""))
    manifest = "".join(f'<item id="p{index}" href="{name}" media-type="application/xhtml+xml"/>'
                       for index, (name, _heading, _text) in enumerate(pages))
    manifest += '<item id="notes" href="text/notes.xhtml" media-type="application/xhtml+xml"/>'
    spine = "".join(f'<itemref idref="p{index}"/>' for index in range(len(pages)))
    spine += '<itemref idref="notes" linear="no"/>'
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml", (
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:'
            'container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-'
            'package+xml"/></rootfiles></container>'))
        archive.writestr("OEBPS/content.opf", (
            '<?xml version="1.0" encoding="UTF-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            f'<metadata/><manifest>{manifest}</manifest><spine>{spine}</spine></package>'))
        for name, heading, text in pages:
            body = (f"<h1>{escape(heading)}</h1>" if heading else "") + "".join(
                f"<p>{escape(line)}</p>" for line in text.split("\n") if line)
            archive.writestr(f"OEBPS/{name}", (
                '<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head>'
                f'<title>t</title><style>p {{ color: red }}</style></head><body>{body}&#160;</body></html>'))
        archive.writestr("OEBPS/text/notes.xhtml", (
            '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Not in the reading order.</p></body></html>'))
    return output.getvalue()
