"""Request-local query reuse through real safe stores and counting fakes."""
from __future__ import annotations

import json
import threading

import numpy as np
import pytest
from langchain_core.documents import Document

from row_bot.embedding_providers import LocalEmbeddingUnavailable
from tests.subsystem.knowledge_graph.test_document_index_shards import FakeEmbeddings

pytestmark = pytest.mark.subsystem


class CountingEmbeddings(FakeEmbeddings):
    def __init__(self):
        super().__init__()
        self.queries = []
        self.error = None
        self.vector = None

    def embed_query(self, text):
        self.queries.append(text)
        if self.error is not None:
            raise self.error
        return self.vector if self.vector is not None else super().embed_query(text)


def test_local_embedding_works_again_after_its_thread_could_not_start(monkeypatch):
    from row_bot.embedding_providers import _LocalEmbeddingLane

    def refused(_thread):
        raise RuntimeError("can't start new thread")

    lane = _LocalEmbeddingLane()
    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", refused)
        with pytest.raises(RuntimeError):
            lane.submit(len, "ab")

    assert lane.submit(len, "abc").result(5) == 3


@pytest.fixture
def stores(tmp_path, monkeypatch, reload_for_data_dir):
    from row_bot.embedding_config import write_index_metadata

    (module,) = reload_for_data_dir(tmp_path / "data", "row_bot.document_index")
    active = {"provider": "fake", "model": "v1", "dimension": 3}
    monkeypatch.setattr(module, "active_embedding_metadata", lambda: active)
    embedding = CountingEmbeddings()
    root, legacy = tmp_path / "index", tmp_path / "legacy"
    paths = []

    def build(*, segments=3, include_legacy=True, stale=False):
        if segments:
            work = tmp_path / "work"
            manifest = module.build_unpublished_document(
                document_id="managed", original_name="managed.txt", stored_name="managed.txt",
                content_sha256="a" * 64,
                chunks=[Document(page_content=f"managed-{i}", metadata={"chunk_index": i}) for i in range(segments)],
                work_document_dir=work, embedding=embedding,
                embedding_metadata=dict(active, model="old") if stale else active, segment_chunks=1,
            )
            module.publish_document(work, manifest, index_root=root)
            entry = module.read_corpus_manifest(root)["documents"][0]
            directory = module._document_directory(root, entry)
            paths.extend(directory / segment["name"] for segment in manifest["segments"])
        if include_legacy:
            module._save_safe_segment([Document(page_content="legacy", metadata={"source": "legacy.txt"})],
                                      np.array(embedding.embed_documents(["legacy"]), dtype=np.float32), legacy)
            write_index_metadata(legacy, dict(active, model="old") if stale else active)
            paths.append(legacy)
        facade = module.DocumentVectorStoreFacade(index_root=root, legacy_root=legacy, embedding_factory=lambda: embedding)
        return facade

    return module, embedding, root, legacy, paths, active, build


@pytest.mark.slow
@pytest.mark.parametrize("segments,legacy", [(1, False), (3, False), (0, True), (3, True)])
def test_one_query_embedding_per_request_across_compatible_stores(stores, segments, legacy):
    _module, embedding, _root, _legacy, _paths, _active, build = stores
    facade = build(segments=segments, include_legacy=legacy)
    first = facade.similarity_search_with_score("query", k=10)
    assert len(first) == segments + int(legacy)
    assert embedding.queries == ["query"]
    assert facade.similarity_search_with_score("query", k=10) == first
    assert embedding.queries == ["query", "query"]
    facade.as_retriever(search_kwargs={"k": 1}).invoke("different")
    assert embedding.queries == ["query", "query", "different"]


@pytest.mark.slow
@pytest.mark.parametrize("k", [1, 2, 10])
def test_the_best_of_every_store_is_what_each_store_finds(stores, k):
    module, embedding, _root, _legacy, paths, _active, build = stores
    facade = build()
    expected = []
    for path in paths:
        store = module._load_safe_segment(path, expected_dimension=3)
        expected.extend((document.page_content, float(score))
                        for document, score in store.search(FakeEmbeddings().embed_query("query"), k))
    expected.sort(key=lambda item: (item[1], item[0]))
    actual = [(document.page_content, float(score))
              for document, score in facade.similarity_search_with_score("query", k=k)]
    assert actual == expected[:k]
    assert embedding.queries == ["query"]


@pytest.mark.parametrize("condition", ["missing", "stale", "corrupt", "empty", "incomplete"])
def test_no_query_embedding_without_usable_stores(stores, condition):
    module, embedding, root, legacy, paths, active, build = stores
    if condition == "missing":
        facade = build(segments=0, include_legacy=False)
    elif condition == "empty":
        from row_bot.embedding_config import write_index_metadata

        facade = build(segments=0, include_legacy=False)
        module._save_safe_segment([], np.empty((0, 3), dtype=np.float32), legacy)
        write_index_metadata(legacy, active)
    else:
        facade = build(stale=condition == "stale", include_legacy=condition != "incomplete")
        if condition == "corrupt":
            for path in paths:
                (path / "index.json").write_text("corrupt fixture", encoding="utf-8")
        elif condition == "incomplete":
            entry = module.read_corpus_manifest(root)["documents"][0]
            path = module._document_directory(root, entry) / "manifest.json"
            manifest = json.loads(path.read_text())
            manifest["complete"] = False
            path.write_text(json.dumps(manifest), encoding="utf-8")
    if condition in {"missing", "empty"}:
        assert facade.similarity_search("query") == []
    else:  # Nothing was searched, so "nothing found" would be wrong.
        with pytest.raises(module.DocumentSearchUnavailable) as failed:
            facade.similarity_search("query")
        assert failed.value.code == ("document_index_stale" if condition == "stale" else "document_index_unreadable")
    assert embedding.queries == []


def test_corrupt_segment_and_tombstoned_legacy_preserve_healthy_results(stores):
    _module, embedding, root, _legacy, paths, _active, build = stores
    facade = build()
    (paths[0] / "index.json").write_text("corrupt fixture", encoding="utf-8")
    (root / "legacy_tombstones.json").write_text('["legacy.txt"]', encoding="utf-8")
    results = facade.similarity_search("query", k=10)
    assert [item.page_content for item in results] == ["managed-1", "managed-2"]
    assert [item.metadata["chunk_index"] for item in results] == [1, 2]
    assert embedding.queries == ["query"]


def test_embedding_failure_is_not_retried_per_segment_or_cached_next_request(stores, caplog):
    _module, embedding, _root, _legacy, _paths, _active, build = stores
    facade = build()
    embedding.error = RuntimeError("Fake provider unavailable")
    with pytest.raises(LocalEmbeddingUnavailable) as failed:
        facade.similarity_search("query", k=10)
    assert "Fake provider" not in str(failed.value) + caplog.text
    assert embedding.queries == ["query"]
    embedding.error = None
    assert len(facade.similarity_search("query", k=10)) == 4
    assert embedding.queries == ["query", "query"]


@pytest.mark.parametrize("vector", [[], [1.0, 2.0], [float("nan"), 0.0, 1.0],
                                    [float("inf"), 0.0, 1.0], [1e100, 0.0, 1.0], [[1.0], 0.0, 1.0]])
def test_invalid_query_vector_never_reaches_the_search(stores, monkeypatch, vector):
    module, embedding, _root, _legacy, _paths, _active, build = stores
    facade = build()
    searched = []
    monkeypatch.setattr(module, "nearest", lambda *_a, **_kw: searched.append(True) or [])
    embedding.vector = vector
    with pytest.raises(LocalEmbeddingUnavailable):
        facade.similarity_search("query")
    assert embedding.queries == ["query"] and searched == []


def test_next_request_rechecks_active_fingerprint(stores):
    module, embedding, _root, _legacy, _paths, active, build = stores
    facade = build()
    assert len(facade.similarity_search("query", k=10)) == 4
    active["model"] = "v2"
    with pytest.raises(module.DocumentSearchUnavailable):
        facade.similarity_search("query", k=10)
    assert embedding.queries == ["query"]


def test_stale_managed_fingerprint_leaves_compatible_legacy_queryable(stores):
    module, embedding, root, _legacy, _paths, _active, build = stores
    facade = build()
    entry = module.read_corpus_manifest(root)["documents"][0]
    path = module._document_directory(root, entry) / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["embedding"]["model"] = "stale"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert [item.page_content for item in facade.similarity_search("query", k=10)] == ["legacy"]
    assert embedding.queries == ["query"]


def test_loaded_store_search_failure_preserves_healthy_siblings(stores, monkeypatch):
    module, embedding, _root, _legacy, _paths, _active, build = stores
    facade = build()
    search = module._Segment.search

    def interleave(store, vector, k):
        if store.chunks[0].page_content == "managed-0":
            raise ValueError("Unreadable fixture store")
        return search(store, vector, k)

    monkeypatch.setattr(module._Segment, "search", interleave)
    assert {item.page_content for item in facade.similarity_search("query", k=10)} == {"legacy", "managed-1", "managed-2"}
    assert embedding.queries == ["query"]


@pytest.fixture
def documents_tool(tmp_path, monkeypatch, reload_for_data_dir):
    """The documents tool over a fresh library where the local embedding model isn't downloaded: loading it fails
    as a cache miss does. Every attempt to load or download a model is counted."""
    import row_bot.embedding_providers as embedding_providers
    import row_bot.tools.documents_tool  # noqa: F401 - registers the tool
    from row_bot.tools import registry

    # The search reads its embedding settings from this library's own folder (the default: a local model), never
    # from a folder or a settings reader an earlier test in the worker left behind.
    *_, documents = reload_for_data_dir(
        tmp_path / "data", "row_bot.embedding_config", "row_bot.document_index", "row_bot.documents")
    embedding_providers.release_embedding_resources("test reset", collect=False)
    attempts = []

    def missing(*_args, **_kwargs):
        attempts.append("load")
        raise OSError("Model not found in the local cache")

    monkeypatch.setattr(embedding_providers, "ensure_embedding_runtime_available", lambda _cfg=None: None)
    monkeypatch.setattr(embedding_providers, "_get_or_build_provider", missing)
    monkeypatch.setattr(embedding_providers, "download_local_embedding_model",
                        lambda *_args, **_kwargs: attempts.append("download"))

    def add_document() -> None:
        from row_bot.document_index import build_unpublished_document, publish_document

        work = tmp_path / "work" / "travel"
        manifest = build_unpublished_document(
            document_id="travel", original_name="travel.md", stored_name="travel.md", content_sha256="a" * 64,
            chunks=[Document(page_content="Client dinners: up to 85 EUR per person.", metadata={"chunk_index": 0})],
            work_document_dir=work, embedding=FakeEmbeddings(),
            embedding_metadata={"provider": "fake", "model": "v1", "dimension": 3},
        )
        publish_document(work, manifest, index_root=documents.DOCUMENT_INDEX_DIR)

    tool = registry.get_tool("documents").as_langchain_tool()
    yield tool, add_document, attempts
    embedding_providers.release_embedding_resources("test cleanup", collect=False)


def test_an_empty_library_answers_without_any_embedding_model(documents_tool):
    """L2v: an empty library answered every call with the embedding model's error, and small models called it again
    and again (51 times in one run)."""
    tool, _add_document, attempts = documents_tool

    assert tool.invoke({"query": "travel policy"}) == "No results found for: travel policy"
    assert tool.invoke({"query": "travel policy"}) == "No results found for: travel policy"
    assert attempts == []  # no model loaded, no download asked for


def test_a_library_with_documents_still_says_the_embedding_model_is_missing(documents_tool):
    tool, add_document, attempts = documents_tool
    add_document()

    answer = tool.invoke({"query": "travel policy"})

    assert "The search model isn't downloaded yet." in answer
    assert "under Search model files choose Download" in answer
    assert "No results found" not in answer
    assert attempts == ["load"]


def test_a_library_with_documents_is_searched_as_before(documents_tool, monkeypatch):
    import row_bot.documents as documents

    tool, add_document, _attempts = documents_tool
    add_document()
    monkeypatch.setattr(documents, "get_embedding_provider_for_recall", lambda _config=None: FakeEmbeddings())
    monkeypatch.setattr("row_bot.document_index.active_embedding_metadata",
                        lambda _config=None: {"provider": "fake", "model": "v1", "dimension": 3})

    answer = tool.invoke({"query": "client dinners"})

    assert answer == ("[Result 1: travel.md]\nClient dinners: up to 85 EUR per person.\n"
                      "SOURCE_URL: /?tab=knowledge&view=documents&doc=travel&part=0")
