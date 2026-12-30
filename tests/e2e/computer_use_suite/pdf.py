"""A tiny PDF writer for the suite's fixtures: pages of Helvetica text, and an optional form of text fields."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    name: str
    rect: tuple[int, int, int, int]  # x1, y1, x2, y2 on the first page, in points from the bottom left


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def write_pdf(pages: list[list[tuple[int, str]]], fields: tuple[Field, ...] = ()) -> bytes:
    """*pages*: each a list of (font size, line). A4 portrait, lines top down."""

    objects: list[bytes] = []

    def add(body: str | bytes) -> int:
        objects.append(body.encode("latin-1") if isinstance(body, str) else body)
        return len(objects)

    catalog = add("")  # filled in below
    pages_ref = add("")
    font = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    page_refs: list[int] = []
    widget_refs: list[int] = []
    for number, lines in enumerate(pages):
        y = 780
        parts = []
        for size, line in lines:
            parts.append(f"BT /F1 {size} Tf 56 {y} Td ({_escape(line)}) Tj ET")
            y -= int(size * 1.6)
        stream = "\n".join(parts).encode("latin-1")
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        page = add("")
        page_refs.append(page)
        annots = ""
        if number == 0 and fields:
            for item in fields:
                widget_refs.append(add(
                    f"<< /Type /Annot /Subtype /Widget /FT /Tx /T ({_escape(item.name)}) /TU ({_escape(item.name)}) "
                    f"/Rect [{' '.join(map(str, item.rect))}] /F 4 /P {page} 0 R /DA (/Helv 12 Tf 0 g) /V () "
                    f"/MK << /BC [0 0 0] >> >>"))
            annots = f" /Annots [{' '.join(f'{ref} 0 R' for ref in widget_refs)}]"
        objects[page - 1] = (
            f"<< /Type /Page /Parent {pages_ref} 0 R /MediaBox [0 0 595 842] /Contents {content} 0 R "
            f"/Resources << /Font << /F1 {font} 0 R /Helv {font} 0 R >> >>{annots} >>").encode("latin-1")
    kids = " ".join(f"{ref} 0 R" for ref in page_refs)
    objects[pages_ref - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_refs)} >>".encode("latin-1")
    form = ""
    if widget_refs:
        refs = " ".join(f"{ref} 0 R" for ref in widget_refs)
        form = (f" /AcroForm << /Fields [{refs}] /DA (/Helv 12 Tf 0 g) /DR << /Font << /Helv {font} 0 R >> >> "
                f"/NeedAppearances true >>")
    objects[catalog - 1] = f"<< /Type /Catalog /Pages {pages_ref} 0 R{form} >>".encode("latin-1")

    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, catalog, xref)
    return bytes(out)
