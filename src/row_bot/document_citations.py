"""Where an answer's words came from: a saved document's address, and the words at it (5.6 H5).

A passage's address is its document's page in Knowledge with the PDF page, or for other files the part of the text,
it was found in. The React client opens it in place; the page shows the cited words.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

PASSAGE_CHARS = 12_000
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def is_paged(name: str) -> bool:
    """Whether the document has pages a person can turn to: only a PDF's are known."""
    return str(name or "").strip().casefold().endswith(".pdf")


def address(document_id: str, *, page: int | None = None, part: int | None = None) -> str:
    """The in-app address of a document, at its *page* (from 1) or *part* (from 0); "" when it has none."""
    if not _ID.fullmatch(str(document_id or "")):
        return ""
    where = f"&page={page}" if page is not None else f"&part={part}" if part is not None else ""
    return f"/?tab=knowledge&view=documents&doc={document_id}{where}"


def cited(metadata: dict[str, Any]) -> tuple[str, str]:
    """A found passage's name and address: ("Lease.pdf, p. 3", "/?tab=knowledge…&page=3")."""
    name = str(metadata.get("source") or "Unknown")
    document_id = str(metadata.get("document_id") or "")
    page, part = metadata.get("page"), metadata.get("chunk_index")
    if is_paged(str(metadata.get("original_name") or name)) and type(page) is int and page >= 0:
        return f"{name}, p. {page + 1}", address(document_id, page=page + 1) or name
    if type(part) is int and part >= 0:
        return name, address(document_id, part=part) or name
    return name, address(document_id) or name


@dataclass(frozen=True)
class Passage:
    """The words at an address. ``text`` is empty when the document was read and has no such place."""

    schema_version: int
    page: int | None
    text: str
    truncated: bool


def read_passage(document_id: str, *, page: int | None = None, part: int | None = None) -> Passage:
    """A PDF page's text, or a part of another file with the parts beside it. Read only.

    Raises ``DocumentSearchUnavailable`` when the document's text can't be read: what it holds isn't known then."""
    from row_bot.document_index import DocumentSearchUnavailable, document_passages

    passages = document_passages(document_id)
    if passages is None:
        raise DocumentSearchUnavailable("document_index_unreadable", "Row-Bot couldn't read this document's index.")
    found: list[str] = []
    size = 0
    for index, (at, text) in enumerate(passages):
        if page is not None:
            if at != page - 1:
                if found:
                    break
                continue
        elif part is None or index > part + 1:
            break
        elif index < part - 1:
            continue
        found.append(text)
        size += len(text)
        if size > PASSAGE_CHARS:
            break
    text = "".join(found).strip()
    return Passage(1, page, text[:PASSAGE_CHARS], len(text) > PASSAGE_CHARS)


__all__ = ["PASSAGE_CHARS", "Passage", "address", "cited", "is_paged", "read_passage"]
