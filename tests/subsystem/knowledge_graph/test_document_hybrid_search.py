"""Document search by meaning and exact words together, and where a found passage came from (5.6 H5)."""

# ruff: noqa: F401, F811 -- imported pytest fixtures are requested by name.

from __future__ import annotations

import pytest

from tests.subsystem.client_protocol.test_project_documents import knowledge
from tests.subsystem.client_protocol.test_protocol_application import service

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _search(query: str) -> str:
    from row_bot.tools.documents_tool import DocumentsTool

    return DocumentsTool().execute(query)


def test_an_exact_number_is_found_whatever_the_vectors_say(service, knowledge) -> None:
    # Forty lines the keyword embedding can't tell apart; one holds the number.
    lines = [f"Ledger line {n}: paid in full." for n in range(40)]
    lines[27] = "Ledger line 27: reference INV-2041, still open."
    knowledge.read("doc-ledger", "Ledger.txt", lines)

    first = _search("what about INV-2041?").split("[Result 2")[0]

    assert "INV-2041" in first and "SOURCE_URL: /?tab=knowledge&view=documents&doc=doc-ledger&part=2" in first
    assert _search("what about INV-2041?") == _search("what about INV-2041?")


def test_a_pdf_result_names_its_page_and_neighbours_on_it_are_joined(service, knowledge) -> None:
    knowledge.read("doc-guide", "Guide.pdf", ["Herons nest in reeds.", "Zanzibar terns arrive in May.", "Owls hunt."],
                   pages=True)

    found = _search("zanzibar terns")

    assert "[Result 1: Guide.pdf, p. 2]\nZanzibar terns arrive in May." in found
    assert "SOURCE_URL: /?tab=knowledge&view=documents&doc=doc-guide&page=2" in found


def test_neighbours_join_once_and_only_within_a_page() -> None:
    from langchain_core.documents import Document

    from row_bot.document_index import _join_neighbours
    from row_bot.documents import CHUNK_OVERLAP

    def chunk(index: int, text: str, page: int = 0, document: str = "a") -> Document:
        return Document(page_content=text, metadata={"document_id": document, "chunk_index": index, "page": page})

    shared = "s" * CHUNK_OVERLAP
    joined = _join_neighbours([chunk(5, shared + "second"), chunk(9, "other", document="b"), chunk(4, "first" + shared),
                               chunk(6, "next page", page=1)])

    assert [item.page_content for item in joined] == ["first" + shared + "second", "other", "next page"]
    assert joined[0].metadata["chunk_index"] == 4


@pytest.mark.parametrize(("query", "expected"), [
    ("What does the lease say about INV-2041?", ("lease", "inv-2041", "inv", "2041")),
    ("the of and", ()),
    ("租赁合同", ("租赁", "赁合", "合同")),
])
def test_a_querys_words(query, expected) -> None:
    from row_bot.document_keywords import terms

    assert terms(query) == expected


def test_a_word_in_one_long_text_does_not_beat_a_short_exact_one() -> None:
    from row_bot.document_keywords import Keywords, fuse

    words = Keywords("heron")
    words.add([("long", "heron " + "word " * 400), ("short", "Heron nests"), ("none", "herons")])

    assert words.best(5) == ["short", "long"]
    assert fuse(["a", "b"], ["b", "c"]) == ["b", "a", "c"]


def test_the_words_at_an_address(service, knowledge) -> None:
    from row_bot.document_citations import address, read_passage

    knowledge.read("doc-guide", "Guide.pdf", ["Page one.", "Page two.", "Page three."], pages=True)
    knowledge.read("doc-notes", "Notes.txt", ["One.", "Two.", "Three.", "Four."])

    assert read_passage("doc-guide", page=2).text == "Page two."
    assert read_passage("doc-notes", part=1).text == "One.\n\nTwo.\n\nThree."
    assert read_passage("doc-guide", page=9).text == "" and read_passage("doc-notes", part=9).text == ""
    # An id that can't be in an address has none: the document's name is cited instead.
    assert address("legacy:notes.txt") == ""


def test_a_document_that_cant_be_read_is_never_said_to_lack_the_place(service, knowledge) -> None:
    from row_bot.document_citations import read_passage
    from row_bot.document_index import DocumentSearchUnavailable

    knowledge.read("doc-guide", "Guide.pdf", ["Page one.", "Page two."], pages=True)
    for file in (knowledge.index_root / "documents" / "doc-guide").rglob("segment-0000/*"):
        file.write_bytes(b"damaged")

    for unread in ("doc-guide", "not-indexed"):
        with pytest.raises(DocumentSearchUnavailable):
            read_passage(unread, page=9)


def test_a_chat_app_gets_a_citations_words_and_no_address() -> None:
    from row_bot.application.client_self import channel_words
    from row_bot.document_citations import address

    link = address("0f8c4b1e-doc", page=42)
    assert channel_words(f"Rent is due monthly ([Lease.pdf, p. 42]({link})).") == (
        "Rent is due monthly (Lease.pdf, p. 42).")
