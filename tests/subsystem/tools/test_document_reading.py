"""``documents`` modes outline and deep_read (5.6 H4): the whole of one document, for one question.

Real stores in an isolated data folder with a small keyword embedding and a fake reading model. Nothing reaches the
network or a model.
"""

# ruff: noqa: F401, F811 -- imported pytest fixtures are requested by name.

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest

from tests.subsystem.client_protocol.test_project_documents import knowledge
from tests.subsystem.client_protocol.test_protocol_application import service

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

QUESTION = "List every deadline"


class Reader:
    """The chat's model: notes a section's deadlines, and counts its calls."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.before = lambda: None

    def __call__(self, purpose, messages, **_kwargs) -> str:
        self.before()
        prompt = messages[0].content
        self.prompts.append(prompt)
        assert purpose == "document" and QUESTION in prompt
        section = prompt.split("SECTION ", 1)[1]
        return "\n".join(line for line in section.splitlines() if "deadline" in line.lower()) or "NONE"


@pytest.fixture
def chat(service, knowledge, monkeypatch):
    """A chat with a five-page contract read into Knowledge, and a model that takes one page at a time."""
    from row_bot import document_extraction, document_reading, threads
    from row_bot.providers import background

    pages = [f"Clause {n}. " + ("Deadline: " + month + " 1.\n" if month else "\n") + "Plain words. " * 40
             for n, month in enumerate(("March", "", "April", "", "June"))]
    knowledge.read("doc-lease", "Lease.pdf", pages, pages=True)
    reader = Reader()
    monkeypatch.setattr(background, "invoke_background", reader)
    monkeypatch.setattr(document_extraction, "map_window_for", lambda _tokens: (600, 0))
    where = {"local": True}
    monkeypatch.setattr(document_reading, "_reader", lambda: ("model:openai:gpt-4o", where["local"], 1000))
    made = threads.create_thread("Ask", seed_default_skills=False)
    return made, reader, where


def _call(thread: str, **arguments) -> str:
    from row_bot.agent import _current_thread_id_var
    from row_bot.tools.documents_tool import DocumentsTool

    token = _current_thread_id_var.set(thread)
    try:
        return DocumentsTool().as_langchain_tool().invoke(arguments)
    finally:
        _current_thread_id_var.reset(token)


def test_deep_read_reads_every_section_and_returns_its_notes_with_pages(chat) -> None:
    thread, reader, _ = chat

    answer = _call(thread, query=QUESTION, mode="deep_read", document="lease")

    total = len(reader.prompts)
    assert total >= 5 and f"all {total} sections of Lease.pdf" in answer
    assert [month for month in ("March", "April", "June") if month in answer] == ["March", "April", "June"]
    assert all(f"[page {page}]" in "".join(reader.prompts) for page in range(1, 6))
    assert "SOURCE_URL: Lease.pdf" in answer
    # Finished: nothing of it is kept.
    from row_bot import threads
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM chat_document_reads").fetchone()[0] == 0


def test_a_stopped_read_keeps_its_notes_and_the_same_question_carries_on(chat) -> None:
    from row_bot import cancellation

    thread, reader, _ = chat
    scope = cancellation.CancellationScope()
    reader.before = lambda: scope.cancel() if len(reader.prompts) == 1 else None
    with cancellation.use_cancellation_scope(scope):
        stopped = _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert stopped.startswith("Stopped after 2 of ") and len(reader.prompts) == 2

    reader.before = lambda: None
    answer = _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")

    total = int(stopped.split(" of ")[1].split()[0])
    assert len(reader.prompts) == total and "March" in answer and "June" in answer


def test_a_cloud_model_asks_once_a_chat_with_the_number_of_reads_and_a_local_one_never(chat, monkeypatch) -> None:
    from row_bot.tools import approval_gate

    thread, reader, where = chat
    asked: list[dict] = []
    says = {"yes": False}

    def check(payload, **options):
        asked.append(payload)
        return (None, "") if says["yes"] else (options["cancelled_message"], "")

    monkeypatch.setattr(approval_gate, "approval_check", check)
    _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert asked == []

    where["local"], reader.prompts[:] = False, []
    refused = _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert "said no" in refused and reader.prompts == []  # Nothing was sent.
    says["yes"] = True
    _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert f"about {len(reader.prompts)} reads" in asked[-1]["description"]
    assert "gpt-4o in the cloud" in asked[-1]["description"] and len(asked) == 2
    _call(thread, query=QUESTION + " again", mode="deep_read", document="Lease.pdf")
    assert len(asked) == 2  # Once a chat.

    from row_bot import threads
    other = threads.create_thread("Another", seed_default_skills=False)
    _call(other, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert len(asked) == 3


def test_a_document_longer_than_the_cap_is_cut_and_says_so(chat, monkeypatch) -> None:
    from row_bot import document_reading

    thread, reader, _ = chat
    monkeypatch.setattr(document_reading, "MAX_SECTIONS", 2)

    answer = _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")

    assert len(reader.prompts) == 2 and "the first 2 sections of Lease.pdf (it is longer)" in answer


def test_it_stays_within_the_documents_the_chat_is_about_and_asks_which_when_unsure(chat) -> None:
    from row_bot import conversation_documents

    thread, reader, _ = chat
    unsure = _call(thread, query=QUESTION, mode="deep_read")
    assert "Say which document" in unsure and '"Lease.pdf"' in unsure and '"Acme contract.pdf"' in unsure
    assert reader.prompts == []

    conversation_documents.point_at(thread, ["doc-garden"])
    outside = _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert "No single document matches" in outside and reader.prompts == []
    # The only one it is about needs no name.
    assert "Garden notes.txt" in _call(thread, query=QUESTION, mode="deep_read")


def test_outline_gives_the_summary_and_sections_without_a_model(chat, knowledge, monkeypatch) -> None:
    import dataclasses

    from row_bot import knowledge_views

    thread, reader, _ = chat
    bare = _call(thread, query="", mode="outline", document="Lease.pdf")
    assert "only searchable" in bare

    # Its hub memory's words; reading that memory is test_document_detail's.
    detail = knowledge_views.read_document_detail
    monkeypatch.setattr(knowledge_views, "read_document_detail", lambda *args, **options: dataclasses.replace(
        detail(*args, **options), summary="A lease for a shop on Mill Street."))
    with closing(sqlite3.connect(knowledge.db)) as conn, conn:
        columns = {row[1]: row for row in conn.execute("PRAGMA table_info(document_map_summaries)")}
        for index, summary in enumerate(("Who signs it.", "Rent and when it is due.")):
            values = {"job_id": "doc-lease", "window_index": index, "summary": summary}
            for column, row in columns.items():
                if column not in values and row[3] and row[4] is None:
                    values[column] = 0 if "INT" in str(row[2]).upper() else ""
            conn.execute(f"INSERT INTO document_map_summaries ({','.join(values)}) "
                         f"VALUES ({','.join('?' for _ in values)})", tuple(values.values()))

    outline = _call(thread, query="", mode="outline", document="lease")

    assert "Mill Street" in outline and "1. Who signs it." in outline and "2. Rent and when it is due." in outline
    assert reader.prompts == []


def test_search_reads_as_before(chat) -> None:
    thread, _, _ = chat
    assert "invoice is due" in _call(thread, query="invoice")
    assert json.dumps(_call(thread, query="invoice", document=None))  # null means unset
