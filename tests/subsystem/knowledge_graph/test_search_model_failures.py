"""T34: a cloud search model that fails says why, with the way to fix it; "damaged" is only for a file."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from types import SimpleNamespace

import httpx
import pytest

from tests.subsystem.knowledge_graph.test_document_processing_policy import (  # noqa: F401
    admit,
    no_unreviewed_network,
    processing,
)

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

KEY = "sk-synthetic-refused-key"
MASKED = "sk-synth****-key"
ANSWERS = {
    "search_key_refused": (401, {"message": f"Incorrect API key provided: {MASKED}.", "code": "invalid_api_key"}),
    "search_no_credit": (429, {"message": "You exceeded your current quota.", "code": "insufficient_quota"}),
    "search_rate_limited": (429, {"message": "Rate limit reached for requests.", "code": "rate_limit_exceeded"}),
    "search_model_missing": (404, {"message": "The model does not exist.", "code": "model_not_found"}),
    "search_service_failed": (503, {"message": "Overloaded.", "code": None}),
    "search_unreachable": None,
}


@pytest.fixture
def openai_answers(monkeypatch):
    """OpenAI's own client for a document job, over a fake connection that gives the named answer."""
    from row_bot.providers.transports import cancellable_http
    state = {"code": "search_key_refused", "requests": 0}

    def respond(request):
        state["requests"] += 1
        answer = ANSWERS.get(state["code"], (200, None))
        if answer is None:
            raise httpx.ConnectError("no route to api.openai.com")
        status, error = answer
        if error is None:
            texts = json.loads(request.content)["input"]
            return httpx.Response(200, json={
                "object": "list", "model": "m", "usage": {"prompt_tokens": 1, "total_tokens": 1},
                "data": [{"object": "embedding", "index": i, "embedding": [1.0] * 1536} for i in range(len(texts))]})
        return httpx.Response(status, json={"error": error})

    monkeypatch.setattr(cancellable_http, "cancellable_http_client",
                        lambda **kwargs: httpx.Client(transport=httpx.MockTransport(respond), **kwargs))
    return state


def _work(service):
    """The worker's own loop, until it would wait for more work."""
    from row_bot import document_jobs
    supervisor = document_jobs.DocumentSupervisor(service)
    supervisor._wake = SimpleNamespace(wait=lambda timeout: supervisor._stop.set(), clear=lambda: None, set=lambda: None)
    supervisor._run()


@pytest.mark.parametrize("code", sorted(ANSWERS))
def test_a_document_says_why_its_search_model_failed(processing, openai_answers, caplog, code):
    _api, service, _policy, batch, _context, _cfg, state = processing
    state["secret"], openai_answers["code"] = KEY, code
    admit(processing)
    with caplog.at_level(logging.DEBUG):
        _work(service)
    (job,) = service.list_jobs(batch)
    assert (job.status, job.error_code) == ("failed", code)
    for text in (job.error_message, caplog.text):
        assert KEY not in text and MASKED not in text


def test_a_retry_that_is_refused_says_why_too(processing, openai_answers):
    _api, service, _policy, batch, _context, _cfg, state = processing
    state["secret"], openai_answers["code"] = KEY, "search_rate_limited"
    admit(processing)
    _work(service)
    (job,) = service.list_jobs(batch)
    service.retry_failed(job.id)
    openai_answers["code"] = "search_key_refused"
    _work(service)
    assert service.get_job(job.id).error_code == "search_key_refused"
    assert openai_answers["requests"] == 2


@pytest.mark.parametrize("failure,expected", [("first page", "parse_failed"), ("later page", "parse_failed"),
                                              ("index", "embed_failed")])
def test_only_a_file_that_cannot_be_read_is_called_damaged(processing, openai_answers, monkeypatch, failure, expected):
    from langchain_core.documents import Document
    from row_bot import document_index, documents
    _api, service, _policy, batch, *_ = processing
    openai_answers["code"] = "works"

    def pages(path, **kwargs):
        if failure != "first page":
            yield Document(page_content="A readable page of the file.\n" * 4000)
        if failure != "index":
            raise ValueError("synthetic damaged page")

    monkeypatch.setattr(documents, "iter_document_pages", pages)
    if failure == "index":
        def disk_full(*args):
            raise OSError("No space left on device")

        monkeypatch.setattr(document_index, "_save_safe_segment", disk_full)
    admit(processing)
    _work(service)
    (job,) = service.list_jobs(batch)
    assert (job.status, job.error_code) == ("failed", expected)


def test_a_search_model_that_is_not_on_this_computer_is_not_a_damaged_file(processing, monkeypatch):
    from row_bot import embedding_providers as embeddings
    _api, service, _policy, batch, _context, cfg, _state = processing
    cfg.update(provider="local", local_model=next(iter(embeddings.LOCAL_MODELS)))
    monkeypatch.setattr(embeddings, "_cached_snapshot", lambda model: object())
    admit(processing)

    def gone(model):
        raise FileNotFoundError("not found in the cached files")

    monkeypatch.setattr(embeddings, "_require_cached_snapshot", gone)  # Removed after Process was pressed.
    embeddings.release_embedding_resources("test", collect=False)
    _work(service)
    (job,) = service.list_jobs(batch)
    assert job.error_code == "local_model_missing"


def test_processing_without_a_key_for_the_search_model_says_so_up_front(processing):
    _api, _service, policy, _batch, context, _cfg, state = processing
    context.update(model_override="model:ollama:synthetic", reasoning_snapshot={
        "model_ref": "model:ollama:synthetic", "selection": {"kind": "provider_default"}, "capabilities": None})
    state["secret"] = ""
    with pytest.raises(Exception) as refused:
        policy.capture()
    assert getattr(refused.value, "code", "") == "document_processing_search_key_missing"


@pytest.mark.slow
def test_the_first_process_after_a_start_reads_the_search_settings(tmp_path):
    """N30: nothing has loaded the search model's code yet, as just after a start."""
    script = """
import sys
from row_bot.application.document_processing import DocumentProcessingPolicy
assert "row_bot.embedding_providers" not in sys.modules
context = {"model_override": "model:ollama:synthetic", "approval_mode": "approve", "reasoning_snapshot": {
    "model_ref": "model:ollama:synthetic", "selection": {"kind": "provider_default"}, "capabilities": None}}
policy = DocumentProcessingPolicy(read_context=lambda: context, validate=lambda: None, validate_action=lambda action: None,
                                  owner_id="owner", authority_id="session", conversation_id="conversation")
from row_bot.runtime import admissions
admissions.keyed_digest({"initialize": "synthetic"})
print(policy.capture().embedding.provider)
"""
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120,
                          env={**os.environ, "ROW_BOT_DATA_DIR": str(tmp_path), "ROW_BOT_INSTALL_COUNT": "0"})
    assert done.stdout.strip().endswith("local"), done.stderr[-2000:]


@pytest.fixture
def refused_provider(monkeypatch):
    """The search model Row-Bot keeps for recall, with OpenAI refusing its key."""
    import langchain_openai
    import openai
    from row_bot import embedding_config, embedding_providers as embeddings
    request = httpx.Request("POST", "https://api.openai.com/v1/embeddings")
    status, error = ANSWERS["search_key_refused"]

    class Refused:
        def __init__(self, **kwargs):
            pass

        def embed_query(self, text):
            raise openai.AuthenticationError(error["message"], response=httpx.Response(status, request=request), body=error)

        embed_documents = embed_query

    config = {**embedding_config.DEFAULT_CONFIG, "provider": "cloud", "cloud_model": "openai:text-embedding-3-small"}
    monkeypatch.setattr(langchain_openai, "OpenAIEmbeddings", Refused)
    monkeypatch.setattr(embeddings, "get_key", lambda name: KEY)
    monkeypatch.setattr(embeddings, "get_embedding_config", lambda: dict(config))
    monkeypatch.setattr(embeddings, "_provider", None)
    monkeypatch.setattr(embeddings, "_provider_key", None)
    return embeddings


def test_recall_gets_the_reason_and_the_fix_without_the_key(refused_provider):
    with pytest.raises(RuntimeError) as failed:
        refused_provider.get_embedding_provider_for_recall().embed_query("Atlas")
    assert failed.value.code == "search_key_refused"
    assert str(failed.value) == ("OpenAI refused the API key saved in Row-Bot. "
                                 "Check it in Settings › Models, or save a new one.")


def test_the_memory_notice_points_to_the_key_not_to_the_local_files(refused_provider, monkeypatch):
    from row_bot import memory_policy as policy
    shown = []
    monkeypatch.setattr("row_bot.notifications.notify", lambda *args, **kwargs: shown.append(args[1]))
    monkeypatch.setattr(policy, "_fallback_announced", set())
    with pytest.raises(RuntimeError) as failed:
        refused_provider.get_embedding_provider_for_recall().embed_query("Atlas")
    notice = policy._publish_fallback_notice(code=failed.value.code, detail=failed.value.detail, thread_id="", generation_id="")
    assert notice["action"] == "Check it in Settings › Models, or save a new one."
    assert "OpenAI refused the API key" in shown[0] and "Repair" not in shown[0]


@pytest.fixture
def document_search(refused_provider, tmp_path, monkeypatch):
    """The chat's documents tool over two saved documents, with the search model of `refused_provider`."""
    from langchain_core.documents import Document
    from row_bot import document_index, documents
    from row_bot.embedding_config import active_embedding_metadata
    from row_bot.tools.documents_tool import DocumentsTool
    config = refused_provider.get_embedding_config()
    active = active_embedding_metadata(config)
    root = tmp_path / "index"
    for name in ("lease", "travel"):
        work = tmp_path / "work" / name
        manifest = document_index.build_unpublished_document(
            document_id=name, original_name=f"{name}.md", stored_name=f"{name}.md", content_sha256="a" * 64,
            chunks=[Document(page_content=f"The {name} notes.", metadata={"chunk_index": 0})], work_document_dir=work,
            embedding=SimpleNamespace(embed_documents=lambda texts: [[1.0] * active["dimension"]] * len(texts)),
            embedding_metadata=active)
        document_index.publish_document(work, manifest, index_root=root)
    monkeypatch.setattr(document_index, "get_embedding_config", lambda: dict(config))
    facade = document_index.DocumentVectorStoreFacade(index_root=root, legacy_root=tmp_path / "legacy")
    monkeypatch.setattr(documents, "_vector_store", facade)
    tool = DocumentsTool().as_langchain_tool()
    return SimpleNamespace(ask=lambda: tool.invoke({"query": "notice period"}), root=root, active=active,
                           dimension=active["dimension"])


def _works(embeddings, monkeypatch, dimension):
    monkeypatch.setattr(embeddings, "get_embedding_provider",
                        lambda config=None: SimpleNamespace(embed_query=lambda text: [1.0] * dimension))


def test_searching_documents_never_passes_a_refused_key_for_nothing_found(document_search, caplog):
    with caplog.at_level(logging.DEBUG):
        said = document_search.ask()
    assert "OpenAI refused the API key saved in Row-Bot. Check it in Settings › Models, or save a new one." in said
    assert "No results found" not in said
    for text in (said, caplog.text):
        assert KEY not in text and MASKED not in text and "Incorrect API key" not in text


def test_an_unknown_search_failure_never_repeats_what_the_provider_said(document_search, refused_provider, monkeypatch,
                                                                         caplog):
    import langchain_openai

    def unknown(self, texts):
        raise RuntimeError(f"unexpected answer for {MASKED}")

    monkeypatch.setattr(langchain_openai.OpenAIEmbeddings, "embed_documents", unknown)
    with caplog.at_level(logging.DEBUG):
        said = document_search.ask()
    assert "OpenAI couldn't run the search model just now." in said
    assert MASKED not in said + caplog.text
    with pytest.raises(refused_provider.SearchModelError):  # Memory search gets the same reason.
        refused_provider.get_embedding_provider_for_recall().embed_query("Atlas")


def test_a_damaged_document_beside_a_good_one_still_answers(document_search, refused_provider, monkeypatch):
    _works(refused_provider, monkeypatch, document_search.dimension)
    damaged = next((document_search.root / "documents" / "lease").rglob("index.json"))
    damaged.write_text("damaged", encoding="utf-8")
    said = document_search.ask()
    assert "The travel notes." in said and "Error" not in said


def test_documents_that_could_not_be_searched_are_not_nothing_found(document_search, refused_provider, monkeypatch):
    from row_bot import document_index
    _works(refused_provider, monkeypatch, document_search.dimension)
    monkeypatch.setattr(document_index, "active_embedding_metadata",
                        lambda config=None: {**document_search.active, "model": "another"})
    said = document_search.ask()
    assert "indexed with another search model" in said and "under Document index choose Rebuild" in said
    assert "No results found" not in said


def test_searching_memories_never_passes_a_refused_key_for_nothing_found(refused_provider, monkeypatch):
    from row_bot.tools import memory_tool

    def candidates(query, *, diagnostics=None, **kwargs):
        try:
            refused_provider.get_embedding_provider_for_recall().embed_query(query)
        except RuntimeError as exc:
            if diagnostics is not None:
                diagnostics.update(semantic_status="fallback", semantic_fallback_code=exc.code,
                                   semantic_fallback_detail=exc.detail)
        return []

    monkeypatch.setattr(memory_tool.kg, "retrieve_memory_candidates", candidates)
    monkeypatch.setattr(memory_tool.kg, "iter_entities_snapshot", lambda _category=None: iter(()))
    assert memory_tool._search_memory("Atlas") == "No memories found matching that query."  # There are none.
    monkeypatch.setattr(memory_tool.kg, "iter_entities_snapshot", lambda _category=None: iter([{"id": "m1"}]))
    said = memory_tool._search_memory("Atlas")
    assert "OpenAI refused the API key saved in Row-Bot." in said and "Settings › Models" in said
    assert KEY not in said and MASKED not in said
    monkeypatch.setattr(memory_tool.kg, "retrieve_memory_candidates", lambda query, **kwargs: [])
    assert memory_tool._search_memory("Atlas") == "No memories found matching that query."


def test_memories_found_by_their_words_only_say_so(monkeypatch):
    """Found live: without the search model qwen searched, got a match on the words and said search works properly."""
    from row_bot.tools import memory_tool

    found = [{"id": "m1", "category": "person", "subject": "Biscuit", "content": "The user's dog.", "score": 0.9}]
    how = {"semantic_status": "fallback", "semantic_fallback_code": "local_model_missing",
           "semantic_fallback_detail": "The search model isn't downloaded yet."}

    def candidates(_query, *, diagnostics=None, **_kwargs):
        diagnostics.update(how)
        return [dict(row) for row in found]

    monkeypatch.setattr(memory_tool.kg, "retrieve_memory_candidates", candidates)
    monkeypatch.setattr(memory_tool.kg, "touch_recalled", lambda _ids: None)
    said = memory_tool._search_memory("Biscuit")
    rows, _, note = said.partition("\n\n")
    assert [row["subject"] for row in json.loads(rows)] == ["Biscuit"]
    assert note.startswith("Found by their words only, so others may be missing: ")
    assert "The search model isn't downloaded yet." in note
    assert "Settings › Models" in note and "choose Download" in note
    how.clear()
    how["semantic_status"] = "used"  # Searched by meaning: only the memories, as before.
    assert [row["subject"] for row in json.loads(memory_tool._search_memory("Biscuit"))] == ["Biscuit"]
