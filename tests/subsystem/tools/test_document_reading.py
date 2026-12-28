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
    where = {"where": "local", "model": "gpt-4o", "connection": ""}
    monkeypatch.setattr(document_reading, "_reader", lambda: document_reading._Reader(
        f"model:openai:{where['model']}", where["where"], where["connection"], 1000))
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


def _kept() -> list[tuple[str, str]]:
    """What chats keep of documents being read: (chat, document) a row."""
    from row_bot import threads

    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        return conn.execute("SELECT thread_id, document_id FROM chat_document_reads").fetchall()


def test_deep_read_reads_every_section_and_returns_its_notes_with_pages(chat) -> None:
    thread, reader, _ = chat

    answer = _call(thread, query=QUESTION, mode="deep_read", document="lease")

    total = len(reader.prompts)
    assert total >= 5 and f"all {total} sections of Lease.pdf" in answer
    assert [month for month in ("March", "April", "June") if month in answer] == ["March", "April", "June"]
    assert all(f"[page {page}]" in "".join(reader.prompts) for page in range(1, 6))
    assert "SOURCE_URL of page N: /?tab=knowledge&view=documents&doc=doc-lease&page=N" in answer
    assert _kept() == []  # Finished: nothing of it is kept.


def _stop_at(reader: Reader, scope, call: int, error: Exception | None) -> None:
    """The person presses Stop during that call. A real one makes the request raise."""
    def before() -> None:
        if len(reader.prompts) == call - 1:
            scope.cancel()
            if error is not None:
                raise error

    reader.before = before


@pytest.mark.parametrize("ends", ["its own error", "another error", "a cut-off reply"])
def test_a_stopped_read_keeps_its_notes_and_the_same_question_carries_on(chat, caplog, ends) -> None:
    from row_bot import cancellation
    from row_bot.providers.transports.cancellable_http import RequestStopped

    thread, reader, _ = chat
    scope = cancellation.CancellationScope()
    _stop_at(reader, scope, 3, {"its own error": RequestStopped("execution_cancelled"),
                                "another error": RuntimeError("connection closed")}.get(ends))
    with cancellation.use_cancellation_scope(scope):
        stopped = _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert stopped.startswith("Stopped after 2 of ") and len(_kept()) == 2
    assert not [record for record in caplog.records if record.levelname == "ERROR" or record.exc_info]

    reader.before, reader.prompts[:] = (lambda: None), reader.prompts[:2]
    answer = _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")

    total = int(stopped.split(" of ")[1].split()[0])
    assert len(reader.prompts) == total and "March" in answer and "June" in answer


def test_a_stop_while_the_notes_are_put_together_keeps_them(chat, monkeypatch) -> None:
    from row_bot import cancellation, document_reading
    from row_bot.providers.transports.cancellable_http import RequestStopped

    thread, reader, _ = chat
    monkeypatch.setattr(document_reading, "NOTES_CHARS", 30)  # So they are too long to return as they are.
    total = len(document_reading._sections(document_reading.Choice("doc-lease", "Lease.pdf"), 600, 0))
    scope = cancellation.CancellationScope()
    _stop_at(reader, scope, total + 1, RequestStopped("execution_cancelled"))
    with cancellation.use_cancellation_scope(scope):
        stopped = _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")

    assert stopped.startswith(f"Stopped after {total} of {total} sections") and len(_kept()) == total

    # The same question reads no section again.
    from row_bot.providers import background
    asked: list[str] = []
    monkeypatch.setattr(background, "invoke_background",
                        lambda _purpose, messages, **_: asked.append(messages[0].content) or "March, April, June")
    answer = _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert asked and all("SECTION " not in prompt for prompt in asked)
    assert "March, April, June" in answer and _kept() == []


def test_an_ordinary_failure_keeps_the_notes_too(chat) -> None:
    thread, reader, _ = chat

    def fail() -> None:
        if len(reader.prompts) == 2:
            raise RuntimeError("the provider is down")

    reader.before = fail
    assert _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf").startswith("Error in ")
    assert len(_kept()) == 2


def test_a_full_read_in_an_incognito_chat_saves_no_memory_and_its_notes_go_with_the_chat(chat, monkeypatch) -> None:
    from row_bot import cancellation, knowledge_graph, threads
    from row_bot.providers.transports.cancellable_http import RequestStopped

    _, reader, _ = chat
    saved: list[object] = []
    for name in ("save_entity", "update_entity", "add_relation"):
        monkeypatch.setattr(knowledge_graph, name, lambda *args, **_: saved.append(args))
    private = threads.create_thread("Private", seed_default_skills=False, incognito=True)
    assert "March" in _call(private, query=QUESTION, mode="deep_read", document="Lease.pdf")
    reader.prompts.clear()
    scope = cancellation.CancellationScope()
    _stop_at(reader, scope, 3, RequestStopped("execution_cancelled"))
    with cancellation.use_cancellation_scope(scope):
        _call(private, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert saved == [] and _kept() == [(private, "doc-lease")] * 2

    threads._delete_thread(private)

    assert _kept() == [] and saved == []


def test_a_document_removed_while_it_is_read_leaves_nothing_behind(chat, knowledge) -> None:
    from row_bot import document_reading

    thread, reader, where = chat

    def removed() -> None:
        if len(reader.prompts) == 2:
            assert len(_kept()) == 2
            knowledge.remove("doc-lease")
            document_reading.forget_document("doc-lease")  # As a removal does, in that order.

    reader.before = removed
    answer = _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")

    assert "was removed from Knowledge while it was being read" in answer
    assert len(reader.prompts) == 3 and _kept() == []  # It stops there, and writes nothing after the removal.


def test_the_sweep_takes_what_is_kept_of_documents_that_are_gone(chat, knowledge) -> None:
    from row_bot import document_reading, kept_copies

    thread, _, _ = chat
    for document in ("doc-lease", "doc-garden"):
        document_reading._save(thread, document, "key", 0, "Deadline: March 1.")
    knowledge.remove("doc-lease")  # By a version that doesn't know of these notes.
    manifest = knowledge.index_root / "manifest.json"
    assert manifest.is_file()
    listed = manifest.read_bytes()
    manifest.write_bytes(b"{")
    kept_copies._sweep_documents()
    assert len(_kept()) == 2  # A list that can't be read says nothing about what is gone.

    manifest.write_bytes(listed)
    kept_copies._sweep_documents()

    assert _kept() == [(thread, "doc-garden")]


def test_the_sweep_takes_what_a_chat_deleted_in_5_5_kept_of_a_document(chat, knowledge) -> None:
    from row_bot import conversation_documents, document_reading, kept_copies, threads

    thread, _, _ = chat
    gone = threads.create_thread("Private", seed_default_skills=False)
    for name in (thread, gone):
        document_reading._save(name, "doc-lease", "key", 0, "Deadline: March 1.")
        conversation_documents.point_at(name, ["doc-lease"])
    with sqlite3.connect(threads.DB_PATH) as conn:  # 5.5 deletes a chat without knowing of these.
        conn.execute("DELETE FROM thread_meta WHERE thread_id = ?", (gone,))
    conn.close()

    kept_copies._sweep_documents()

    assert _kept() == [(thread, "doc-lease")]
    assert conversation_documents.picks(gone) == [] and conversation_documents.picks(thread) == ["doc-lease"]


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

    where["where"], reader.prompts[:] = "cloud", []
    refused = _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert "said no" in refused and reader.prompts == []  # Nothing was sent.
    says["yes"] = True
    _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert f"about {len(reader.prompts)} reads" in asked[-1]["description"]
    assert "gpt-4o in the cloud" in asked[-1]["description"] and len(asked) == 2
    _call(thread, query=QUESTION + " again", mode="deep_read", document="Lease.pdf")
    assert len(asked) == 2  # Once a chat.
    where["model"] = "gpt-5"
    _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert len(asked) == 3 and "gpt-5" in asked[-1]["description"]  # The yes was for the other model.

    from row_bot import threads
    other = threads.create_thread("Another", seed_default_skills=False)
    _call(other, query=QUESTION, mode="deep_read", document="Lease.pdf")
    assert len(asked) == 4


@pytest.mark.parametrize("where_it_runs, says", [
    ("remote", "to Rack server, which isn't on this computer"),
    ("unknown", "Row-Bot doesn't know where it runs"),
])
def test_a_model_elsewhere_asks_without_being_called_the_cloud(chat, monkeypatch, where_it_runs, says) -> None:
    from row_bot.tools import approval_gate

    thread, _, where = chat
    asked: list[str] = []
    monkeypatch.setattr(approval_gate, "approval_check", lambda payload, **options: asked.append(
        " ".join([payload["description"], *options["risks"]])) or (None, ""))
    where.update(where=where_it_runs, connection="Rack server" if where_it_runs == "remote" else "")

    _call(thread, query=QUESTION, mode="deep_read", document="Lease.pdf")

    [words] = asked
    assert says in words and "cloud" not in words and "money" not in words


@pytest.mark.parametrize("kind, address, runs", [
    ("local", "http://127.0.0.1:8000/v1", "local"),
    ("local", "http://192.168.1.20:8000/v1", "remote"),  # Marked private: another computer all the same.
    ("remote", "https://models.example/v1", "remote"),
    ("ollama", "127.0.0.1", "local"),
    ("ollama", "192.168.1.30", "remote"),
    ("ollama cloud", "127.0.0.1", "cloud"),
    ("openai", "", "cloud"),
])
def test_where_the_reading_model_runs(monkeypatch, tmp_path, kind, address, runs) -> None:
    """The real reader, with the same answer as a document's review gives (test_document_processing_api.py)."""
    from row_bot import document_reading
    from row_bot.providers import background, config, custom

    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setenv("OLLAMA_HOST", address if kind.startswith("ollama") else "127.0.0.1")
    model = {"ollama": "model:ollama:qwen3.8:27b", "ollama cloud": "model:ollama:qwen3.8:397b-cloud",
             "openai": "model:openai:gpt-4o"}.get(kind)
    if model is None:
        custom.save_custom_endpoint({"id": "rack", "name": "Rack server", "base_url": address,
                                     "execution_location": kind, "auth_required": False,
                                     "manual_models": ["qwen3.8"]})
        model = f"model:{custom.custom_provider_id('rack')}:qwen3.8"
    monkeypatch.setattr(background, "background_model_ref", lambda _purpose: model)

    reader = document_reading._reader()

    assert reader.where == runs
    assert kind != "remote" or reader.connection == "Rack server"


@pytest.mark.parametrize("yes", [True, False])
def test_the_question_reaches_the_person_and_the_read_runs_once_after_a_yes(chat, yes) -> None:
    """The real gate at Ask, in a graph that stops for the card and goes on with the answer."""
    import row_bot.agent as agent
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode
    from langgraph.types import Command
    from row_bot.tools.documents_tool import DocumentsTool

    thread, reader, where = chat
    where["where"] = "cloud"
    builder = StateGraph(MessagesState)
    builder.add_node("tools", ToolNode([DocumentsTool().as_langchain_tool()],
                                       wrap_tool_call=agent._wrap_platform_tool_call))
    builder.add_edge(START, "tools")
    builder.add_edge("tools", END)
    graph = builder.compile(checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": thread}}
    call = {"id": "call-1", "name": "documents", "type": "tool_call",
            "args": {"query": QUESTION, "mode": "deep_read", "document": "Lease.pdf"}}
    tokens = agent._current_thread_id_var.set(thread), agent._approval_mode_var.set("approve")
    try:
        paused = graph.invoke({"messages": [AIMessage(content="", tool_calls=[call])]}, config)
        [card] = paused["__interrupt__"]
        assert "Read all of Lease.pdf with gpt-4o in the cloud" in card.value["description"]
        assert reader.prompts == [] and _kept() == []
        result = graph.invoke(Command(resume=yes), config)["messages"][-1].content
    finally:
        agent._approval_mode_var.reset(tokens[1])
        agent._current_thread_id_var.reset(tokens[0])

    if yes:
        assert f"all {len(reader.prompts)} sections of Lease.pdf" in result
        assert len(set(reader.prompts)) == len(reader.prompts)  # Each section once.
        assert _kept() == [(thread, "doc-lease")]  # Only the yes, for the next question.
    else:
        assert "said no" in result and reader.prompts == [] and _kept() == []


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


def test_an_outline_needs_no_query_and_a_search_still_does(chat, knowledge) -> None:
    from pydantic import ValidationError

    thread, _reader, _where = chat

    # A model leaves the query out of an outline: there is nothing to ask.
    assert "Lease.pdf" in _call(thread, mode="outline", document="Lease.pdf")
    assert _call(thread, query=None, mode="outline", document="Lease.pdf") == _call(
        thread, query="", mode="outline", document="Lease.pdf")
    for arguments in ({"document": "Lease.pdf"}, {"mode": "deep_read", "document": "Lease.pdf"}):
        with pytest.raises(ValidationError, match="query"):
            _call(thread, **arguments)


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

    # An incognito chat still uses what Row-Bot remembers.
    from row_bot import memory_switch, threads
    private = threads.create_thread("Private", seed_default_skills=False, incognito=True)
    assert "Mill Street" in _call(private, query="", mode="outline", document="lease")

    # The summary is a memory; the sections are the document's own.
    monkeypatch.setattr(memory_switch, "memory_on", lambda: False)
    without = _call(thread, query="", mode="outline", document="lease")
    assert "Mill Street" not in without and "Memory is off" in without
    assert "1. Who signs it." in without and "2. Rent and when it is due." in without


def test_search_reads_as_before(chat) -> None:
    thread, _, _ = chat
    assert "invoice is due" in _call(thread, query="invoice")
    assert json.dumps(_call(thread, query="invoice", document=None))  # null means unset
