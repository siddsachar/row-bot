"""A real PDF reads as text wherever Row-Bot takes one in: a chat attachment, a channel's file, and Documents."""

from __future__ import annotations

import pytest

from tests.fixtures.pdfs import text_pdf

pytestmark = pytest.mark.subsystem


@pytest.mark.slow
def test_a_pdf_reads_as_its_text_in_chats_channels_and_documents(tmp_path):
    from row_bot.channels.media import extract_document_text
    from row_bot.documents import load_document_text
    from row_bot.file_context import process_attached_files

    rent = text_pdf("Rent rises to 1250 in March")
    context, images, _warnings = process_attached_files([{"name": "rent.pdf", "data": rent}], None, {})
    assert "Rent rises to 1250 in March" in context and images == []

    assert "Budget review on Friday" in extract_document_text(text_pdf("Budget review on Friday"), "budget.pdf")

    path = tmp_path / "lease.pdf"
    path.write_bytes(text_pdf("The lease ends in June"))
    text, title = load_document_text(str(path))
    assert "The lease ends in June" in text and title == "lease"
