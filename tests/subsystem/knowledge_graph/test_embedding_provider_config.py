import json
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest


@pytest.fixture
def case_dir(tmp_path):
    path = tmp_path / "case"
    path.mkdir()
    return path


def _reload_embedding_config(reload_for_data_dir, data_dir):

    return reload_for_data_dir(data_dir, "row_bot.embedding_config")[0]


def _pyproject():
    return tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))


def _dependency_names(entries):
    return {
        entry.split(";", 1)[0]
        .split("[", 1)[0]
        .split(">=", 1)[0]
        .split("==", 1)[0]
        .split("<", 1)[0]
        .strip()
        .lower()
        for entry in entries
    }


def test_embedding_config_defaults_and_index_metadata(reload_for_data_dir, case_dir):
    data_dir = case_dir
    embedding_config = _reload_embedding_config(reload_for_data_dir, data_dir)

    cfg = embedding_config.get_embedding_config()
    assert cfg["provider"] == "local"
    assert cfg["local_model"] == "mxbai-large-v1"
    assert cfg["auto_unload"] is False

    active = embedding_config.active_embedding_metadata(cfg)
    assert active["provider"] == "local"
    assert active["model"] == "mixedbread-ai/mxbai-embed-large-v1"
    assert active["dimension"] == 1024

    vector_dir = data_dir / "vector_store"
    assert not embedding_config.index_metadata_matches(vector_dir, active)

    embedding_config.write_index_metadata(vector_dir, active)
    assert embedding_config.index_metadata_matches(vector_dir, active)


def test_embedding_config_recovers_from_invalid_values(reload_for_data_dir, case_dir):
    data_dir = case_dir
    embedding_config = _reload_embedding_config(reload_for_data_dir, data_dir)
    embedding_config.CONFIG_PATH.write_text(
        json.dumps(
            {
                "provider": "unknown",
                "local_model": "missing",
                "cloud_model": "missing",
                "dimension": "0",
                "batch_size": "not-a-number",
            }
        ),
        encoding="utf-8",
    )

    cfg = embedding_config.get_embedding_config()

    assert cfg["provider"] == "local"
    assert cfg["local_model"] == "mxbai-large-v1"
    assert cfg["cloud_model"] == "openai:text-embedding-3-small"
    assert cfg["dimension"] is None
    assert cfg["batch_size"] == 32


def test_nomic_dependency_is_explicit():
    optional = _pyproject()["project"]["optional-dependencies"]
    local_embedding_deps = _dependency_names(optional["local-embeddings"])
    requirements = Path("requirements.txt").read_text(encoding="utf-8")

    import row_bot.embedding_config as embedding_config

    assert "sentence-transformers" in local_embedding_deps
    assert "langchain-huggingface" in local_embedding_deps
    assert "einops" in local_embedding_deps
    assert "# This file is generated from pyproject.toml and uv.lock." in requirements
    assert "sentence-transformers==" in requirements
    assert "langchain-huggingface==" in requirements
    assert embedding_config.LOCAL_MODELS["nomic-v1.5"]["required_packages"] == ["einops"]


def test_startup_diagnostics_reports_required_embedding_packages(monkeypatch):
    import row_bot.startup_diagnostics as startup_diagnostics

    def _missing_transformers(name):
        if name == "transformers":
            return None
        return object()

    monkeypatch.setattr(startup_diagnostics.importlib.util, "find_spec", _missing_transformers)

    missing = startup_diagnostics.preflight_required_runtime_packages()

    assert missing == {"embeddings": ["transformers"]}


def test_local_embedding_preflight_reports_missing_base_packages(monkeypatch):
    import row_bot.embedding_providers as embedding_providers

    def _missing_base_package(name):
        if name == "sentence_transformers":
            return None
        return object()

    monkeypatch.setattr(embedding_providers.importlib.util, "find_spec", _missing_base_package)

    try:
        embedding_providers.ensure_embedding_runtime_available(
            {"provider": "local", "local_model": "mxbai-large-v1"}
        )
    except RuntimeError as exc:
        assert "sentence_transformers" in str(exc)
        assert "Active Python:" in str(exc)
    else:
        raise AssertionError("missing sentence_transformers should fail preflight")


def test_dimension_adapter_trims_query_and_document_vectors():
    from langchain_core.embeddings import Embeddings

    from row_bot.embedding_providers import _DimensionAdapter

    class FakeProvider(Embeddings):
        def embed_query(self, text):
            return [1.0, 2.0, 3.0]

        def embed_documents(self, texts):
            return [[1.0, 2.0, 3.0] for _ in texts]

    adapter = _DimensionAdapter(FakeProvider(), 2)

    assert isinstance(adapter, Embeddings)
    assert adapter.embed_query("hello") == [1.0, 2.0]
    assert adapter.embed_documents(["a", "b"]) == [[1.0, 2.0], [1.0, 2.0]]


def test_local_embedding_adapter_serializes_queries_and_document_batches_on_one_worker():
    from langchain_core.embeddings import Embeddings

    from row_bot.embedding_providers import _SerializedLocalEmbeddings

    class FakeProvider(Embeddings):
        def __init__(self):
            self.calls = []
            self.thread_ids = set()
            self.thread_names = set()
            self.lock = threading.Lock()

        def _record(self, kind, value):
            with self.lock:
                self.calls.append((kind, value))
                self.thread_ids.add(threading.get_ident())
                self.thread_names.add(threading.current_thread().name)

        def embed_query(self, text):
            self._record("query", text)
            return [float(len(text))]

        def embed_documents(self, texts):
            self._record("documents", tuple(texts))
            return [[float(len(text))] for text in texts]

    inner = FakeProvider()
    adapter = _SerializedLocalEmbeddings(inner)
    with ThreadPoolExecutor(max_workers=6) as callers:
        futures = [
            callers.submit(adapter.embed_query, f"query-{index}")
            for index in range(6)
        ]
        futures.extend(
            callers.submit(adapter.embed_documents, [f"doc-{index}-a", f"doc-{index}-b"])
            for index in range(4)
        )
        outputs = [future.result(timeout=2.0) for future in futures]

    assert outputs[:6] == [[7.0]] * 6
    assert outputs[6:] == [[[7.0], [7.0]]] * 4
    assert len(inner.thread_ids) == 1
    assert len(inner.thread_names) == 1
    assert next(iter(inner.thread_names)).startswith("row-bot-local-embedding")
    document_calls = [value for kind, value in inner.calls if kind == "documents"]
    assert sorted(document_calls) == sorted([
        (f"doc-{index}-a", f"doc-{index}-b")
        for index in range(4)
    ])


def test_local_embedding_adapter_propagates_inner_exceptions():
    from langchain_core.embeddings import Embeddings

    from row_bot.embedding_providers import _SerializedLocalEmbeddings

    class FailingProvider(Embeddings):
        def embed_query(self, text):
            raise ValueError(f"bad query: {text}")

        def embed_documents(self, texts):
            raise RuntimeError(f"bad documents: {len(texts)}")

    adapter = _SerializedLocalEmbeddings(FailingProvider())

    with pytest.raises(ValueError, match="bad query: query"):
        adapter.embed_query("query")
    with pytest.raises(RuntimeError, match="bad documents: 2"):
        adapter.embed_documents(["a", "b"])


def test_cloud_embedding_provider_is_not_locally_serialized(monkeypatch):
    import langchain_openai
    import row_bot.embedding_providers as embedding_providers

    class FakeCloudProvider:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    monkeypatch.setattr(langchain_openai, "OpenAIEmbeddings", FakeCloudProvider)
    monkeypatch.setattr(embedding_providers, "get_key", lambda _name: "test-key")

    provider = embedding_providers._build_cloud_provider({
        "provider": "cloud",
        "local_model": "mxbai-large-v1",
        "cloud_model": "openai:text-embedding-3-small",
        "dimension": 512,
    })

    assert isinstance(provider, FakeCloudProvider)
    assert not isinstance(provider, embedding_providers._SerializedLocalEmbeddings)


@pytest.fixture
def openai_search(monkeypatch):
    """The OpenAI search model over a stand-in for its service, where a character is a token; and what it was asked."""
    import httpx
    import tiktoken

    import row_bot.embedding_providers as embedding_providers

    asked = []

    def service(_transport, request):
        texts = json.loads(request.content)["input"]
        asked.append((str(request.url), texts))
        status = 400 if any("refused" in text or len(text) > 8_191 for text in texts) else 200
        if sum(map(len, texts)) > 300_000:
            status = 413
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "refused"}}, request=request)
        return httpx.Response(200, request=request, json={
            "object": "list", "model": "m", "usage": {"prompt_tokens": 1, "total_tokens": 1},
            "data": [{"object": "embedding", "index": index, "embedding": [1.0, 0.0] if "a" in text else [0.0, 1.0]}
                     for index, text in enumerate(texts)]})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", service)
    monkeypatch.setattr(embedding_providers, "get_key", lambda _name: "test-key")
    for name in ("encoding_for_model", "get_encoding"):
        monkeypatch.setattr(tiktoken, name, lambda *_args: pytest.fail("asked for a word list from another server"))
    return embedding_providers._build_provider({"provider": "cloud", "cloud_model": "openai:text-embedding-3-small",
                                                "dimension": 256}), asked


def test_openai_search_asks_only_openai_and_once(openai_search):
    provider, asked = openai_search

    assert provider.embed_query("a question") == [1.0, 0.0]
    assert provider.embed_documents(["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]
    address = "https://api.openai.com/v1/embeddings"
    assert asked == [(address, ["a question"]), (address, ["a", "b"])]


def test_a_memory_longer_than_openai_takes_is_still_searchable_beside_the_others(openai_search):
    provider, asked = openai_search
    long = "aaa " * 6_000 + "bbb " * 2_000  # Three quarters of it is about a.

    first, vector, last = provider.embed_documents(["a", long, "b"])

    assert (first, last) == ([1.0, 0.0], [0.0, 1.0])
    parts = asked[-1][1]
    assert "".join(parts) == long and all(part.endswith(" ") for part in parts)  # Nothing lost, no word cut.
    about_a = sum(len(part) for part in parts if "a" in part) / len(long)
    length = (about_a ** 2 + (1 - about_a) ** 2) ** 0.5
    assert vector == pytest.approx([about_a / length, (1 - about_a) / length])
    assert len(asked) == 4  # Refused together; the two short ones; the long one whole, and in parts.


@pytest.mark.parametrize("text", ["漢" * 20_000, "🧭" * 9_000, "b" * 20_000],
                         ids=["chinese", "emoji", "one word"])
def test_a_long_question_without_spaces_is_cut_between_characters(openai_search, text):
    provider, asked = openai_search

    assert provider.embed_query(text) == [0.0, 1.0]
    assert len(asked) == 2 and "".join(asked[-1][1]) == text


def test_texts_that_are_too_much_together_are_asked_in_as_few_requests_as_fit(openai_search):
    provider, asked = openai_search

    assert provider.embed_documents(["a" * 8_000] * 80) == [[1.0, 0.0]] * 80
    assert [len(texts) for _url, texts in asked] == [80, 37, 37, 6]


def test_the_longest_memory_takes_few_requests(openai_search):
    provider, asked = openai_search

    provider.embed_query("word " * 400_000)  # 2 MB, the most a memory may hold.
    assert len(asked) == 8


@pytest.mark.parametrize(("texts", "requests"), [
    (["a", "refused"], 1),
    (["a", "refused", "a" * 20_000], 2),
    (["a", "refused", *["a" * 8_000] * 80], 2),
    (["refused" * 4_000], 2),
], ids=["short", "beside a long text", "in a large request", "a long text itself"])
def test_an_openai_refusal_that_is_not_for_length_is_asked_again_once_at_most(openai_search, texts, requests):
    provider, asked = openai_search

    with pytest.raises(RuntimeError, match="OpenAI couldn't run the search model"):
        provider.embed_documents(texts)
    assert len(asked) == requests


def test_embedding_resource_release_keeps_stable_local_execution_lane(monkeypatch):
    from langchain_core.embeddings import Embeddings
    import row_bot.embedding_providers as embedding_providers

    worker_ids = []

    class FakeProvider(Embeddings):
        def embed_query(self, text):
            worker_ids.append(threading.get_ident())
            return [1.0]

        def embed_documents(self, texts):
            worker_ids.append(threading.get_ident())
            return [[1.0] for _ in texts]

    adapter = embedding_providers._SerializedLocalEmbeddings(FakeProvider())
    executor = embedding_providers._LOCAL_EMBEDDING_EXECUTOR
    assert adapter.embed_query("before") == [1.0]
    embedding_providers._provider = adapter
    embedding_providers._provider_key = ("local",)

    embedding_providers.release_embedding_resources("test stable lane", collect=False)

    assert embedding_providers._provider is None
    assert embedding_providers._provider_key is None
    assert embedding_providers._LOCAL_EMBEDDING_EXECUTOR is executor
    assert adapter.embed_documents(["after"]) == [[1.0]]
    assert len(set(worker_ids)) == 1


@pytest.mark.parametrize("model", ["qwen3-0.6b", "nomic-v1.5", "mxbai-large-v1"])
def test_local_embedding_provider_is_strictly_cache_only(monkeypatch, tmp_path, model):
    import langchain_huggingface
    import row_bot.embedding_providers as embedding_providers

    captured = {}

    class FakeHuggingFaceEmbeddings:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(
        langchain_huggingface,
        "HuggingFaceEmbeddings",
        FakeHuggingFaceEmbeddings,
    )
    monkeypatch.setattr(
        embedding_providers,
        "ensure_embedding_runtime_available",
        lambda _cfg=None: None,
    )
    monkeypatch.setattr(
        embedding_providers,
        "_require_cached_snapshot",
        lambda _model_key: tmp_path,
    )

    provider = embedding_providers._build_local_provider(
        {
            "provider": "local",
            "local_model": model,
            "cloud_model": "openai:text-embedding-3-small",
            "dimension": None,
            "batch_size": 16,
        }
    )

    assert captured["model_kwargs"]["local_files_only"] is True
    assert not captured["model_kwargs"].get("trust_remote_code")  # never runs code a model repository names
    assert captured["model_kwargs"]["device"] == "cpu"
    assert captured["encode_kwargs"]["batch_size"] == 16
    assert captured["model_name"] == str(tmp_path)
    assert isinstance(provider, embedding_providers._SerializedLocalEmbeddings)
    assert isinstance(provider.inner, FakeHuggingFaceEmbeddings)


@pytest.mark.slow
def test_nomic_loads_from_what_download_fetches(monkeypatch, tmp_path):
    """Nomic's config names a second repository for its own code. Download fetches only the model's, so the search
    model has to load without the other one (a tiny model here, with the config's shape)."""
    from transformers import BertTokenizer, NomicBertConfig, NomicBertModel

    import row_bot.embedding_providers as embedding_providers

    words = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", "pear", "tree"]
    (tmp_path / "vocab.txt").write_text("\n".join(words), encoding="utf-8")
    BertTokenizer(str(tmp_path / "vocab.txt")).save_pretrained(tmp_path)
    NomicBertModel(NomicBertConfig(vocab_size=len(words), hidden_size=16, num_hidden_layers=1, num_attention_heads=2,
                                   intermediate_size=16, head_dim=8)).save_pretrained(tmp_path)
    config = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    config["auto_map"] = {"AutoConfig": "nomic-ai/nomic-bert-2048--configuration_hf_nomic_bert.NomicBertConfig",
                          "AutoModel": "nomic-ai/nomic-bert-2048--modeling_hf_nomic_bert.NomicBertModel"}
    (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(embedding_providers, "_require_cached_snapshot", lambda _model_key: tmp_path)

    provider = embedding_providers._build_local_provider(
        {"provider": "local", "local_model": "nomic-v1.5", "dimension": None, "batch_size": 2})

    assert len(provider.embed_query("pear tree")) == 16


def test_concurrent_recall_callers_share_one_normal_load(monkeypatch):
    import row_bot.embedding_providers as embedding_providers

    embedding_providers.release_embedding_resources("test reset", collect=False)
    cfg = {
        "provider": "local",
        "local_model": "mxbai-large-v1",
        "cloud_model": "openai:text-embedding-3-small",
        "dimension": None,
        "batch_size": 16,
    }
    provider = object()
    build_started = threading.Event()
    allow_build = threading.Event()
    build_count = 0
    build_count_lock = threading.Lock()

    monkeypatch.setattr(embedding_providers, "get_embedding_config", lambda: dict(cfg))
    monkeypatch.setattr(
        embedding_providers,
        "ensure_embedding_runtime_available",
        lambda _cfg=None: None,
    )
    monkeypatch.setattr(embedding_providers, "RECALL_EMBEDDING_WAIT_SECONDS", 1.0)

    def _slow_build(_cfg, key, *, generation=None):
        nonlocal build_count
        with build_count_lock:
            build_count += 1
        build_started.set()
        assert allow_build.wait(1.0)
        embedding_providers._provider = provider
        embedding_providers._provider_key = key
        return provider

    monkeypatch.setattr(embedding_providers, "_get_or_build_provider", _slow_build)
    results = []
    errors = []

    def _recall():
        try:
            results.append(embedding_providers.get_embedding_provider_for_recall())
        except Exception as exc:  # pragma: no cover - assertion below reports it
            errors.append(exc)

    first = threading.Thread(target=_recall)
    second = threading.Thread(target=_recall)
    first.start()
    assert build_started.wait(1.0)
    second.start()
    allow_build.set()
    first.join(1.0)
    second.join(1.0)

    assert errors == []
    assert results == [provider, provider]
    assert build_count == 1
    embedding_providers.release_embedding_resources("test cleanup", collect=False)


def test_missing_cached_model_fails_fast_after_first_attempt(monkeypatch):
    import row_bot.embedding_providers as embedding_providers

    embedding_providers.release_embedding_resources("test reset", collect=False)
    cfg = {
        "provider": "local",
        "local_model": "mxbai-large-v1",
        "cloud_model": "openai:text-embedding-3-small",
        "dimension": None,
    }
    attempts = 0
    monkeypatch.setattr(embedding_providers, "get_embedding_config", lambda: dict(cfg))
    monkeypatch.setattr(
        embedding_providers,
        "ensure_embedding_runtime_available",
        lambda _cfg=None: None,
    )

    def _missing(*_args, **_kwargs):
        nonlocal attempts
        attempts += 1
        raise OSError("Model not found in the local cache")

    monkeypatch.setattr(embedding_providers, "_get_or_build_provider", _missing)

    with pytest.raises(embedding_providers.LocalEmbeddingUnavailable) as first:
        embedding_providers.get_embedding_provider_for_recall()
    started = time.perf_counter()
    with pytest.raises(embedding_providers.LocalEmbeddingUnavailable) as second:
        embedding_providers.get_embedding_provider_for_recall()

    assert first.value.code == "local_model_missing"
    assert second.value.code == "local_model_missing"
    assert attempts == 1
    assert time.perf_counter() - started < 0.2
    embedding_providers.release_embedding_resources("test cleanup", collect=False)


def test_an_installed_runtime_that_failed_to_import_loads_on_a_later_use(monkeypatch):
    """A start-up race (RM4) doesn't leave local recall off for the session."""
    import row_bot.embedding_providers as embedding_providers

    embedding_providers.release_embedding_resources("test reset", collect=False)
    cfg = {"provider": "local", "local_model": "mxbai-large-v1", "cloud_model": "openai:text-embedding-3-small",
           "dimension": None}
    monkeypatch.setattr(embedding_providers, "get_embedding_config", lambda: dict(cfg))
    monkeypatch.setattr(embedding_providers, "ensure_embedding_runtime_available", lambda _cfg=None: None)
    attempts = 0
    provider = object()

    def _build(*_args, **_kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ImportError("cannot import name 'tournament' from partially initialized module",
                              name="networkx.algorithms")
        return provider

    monkeypatch.setattr(embedding_providers, "_get_or_build_provider", _build)

    with pytest.raises(embedding_providers.LocalEmbeddingUnavailable) as failed:
        embedding_providers.get_embedding_provider_for_recall()
    assert "didn't load" in failed.value.detail and "missing" not in failed.value.detail
    with pytest.raises(embedding_providers.LocalEmbeddingUnavailable):
        embedding_providers.get_embedding_provider_for_recall()  # Within the retry interval: no new try.
    assert attempts == 1

    monkeypatch.setattr(embedding_providers, "_IMPORT_RETRY_SECONDS", 0.0)
    embedding_providers.start_local_embedding_load(config=dict(cfg))
    assert embedding_providers._load_event.wait(5)
    assert attempts == 2
    embedding_providers.release_embedding_resources("test cleanup", collect=False)


def test_recall_waits_one_shared_grace_then_recovers_when_load_finishes(monkeypatch):
    import row_bot.embedding_providers as embedding_providers

    embedding_providers.release_embedding_resources("test reset", collect=False)
    cfg = {
        "provider": "local",
        "local_model": "mxbai-large-v1",
        "cloud_model": "openai:text-embedding-3-small",
        "dimension": None,
    }
    provider = object()
    build_started = threading.Event()
    allow_build = threading.Event()
    attempts = 0
    monkeypatch.setattr(embedding_providers, "get_embedding_config", lambda: dict(cfg))
    monkeypatch.setattr(
        embedding_providers,
        "ensure_embedding_runtime_available",
        lambda _cfg=None: None,
    )
    monkeypatch.setattr(embedding_providers, "RECALL_EMBEDDING_WAIT_SECONDS", 0.03)

    def _slow_build(_cfg, key, *, generation=None):
        nonlocal attempts
        attempts += 1
        build_started.set()
        assert allow_build.wait(1.0)
        embedding_providers._provider = provider
        embedding_providers._provider_key = key
        return provider

    monkeypatch.setattr(embedding_providers, "_get_or_build_provider", _slow_build)
    started = time.perf_counter()
    with pytest.raises(embedding_providers.LocalEmbeddingUnavailable) as first:
        embedding_providers.get_embedding_provider_for_recall()
    first_elapsed = time.perf_counter() - started
    second_started = time.perf_counter()
    with pytest.raises(embedding_providers.LocalEmbeddingUnavailable) as second:
        embedding_providers.get_embedding_provider_for_recall()
    second_elapsed = time.perf_counter() - second_started

    assert build_started.is_set()
    assert first.value.code == "local_model_timeout"
    assert second.value.code == "local_model_timeout"
    assert first_elapsed > 0.005
    assert second_elapsed < first_elapsed
    assert attempts == 1

    allow_build.set()
    load_thread = embedding_providers._load_thread
    assert load_thread is not None
    load_thread.join(1.0)
    assert embedding_providers.get_embedding_provider_for_recall() is provider
    embedding_providers.release_embedding_resources("test cleanup", collect=False)


def test_download_is_explicit_and_status_probe_is_cache_only(monkeypatch, tmp_path):
    import huggingface_hub
    import row_bot.embedding_providers as embedding_providers

    monkeypatch.setenv("ROW_BOT_DOWNLOADS_DIR", str(tmp_path / "models"))
    calls = []

    def _snapshot_download(**kwargs):
        calls.append(kwargs)
        return str(tmp_path)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", _snapshot_download)
    monkeypatch.setattr(
        embedding_providers,
        "get_embedding_config",
        lambda: {
            "provider": "cloud",
            "local_model": "mxbai-large-v1",
            "cloud_model": "openai:text-embedding-3-small",
            "dimension": None,
        },
    )

    assert embedding_providers._cached_snapshot("mxbai-large-v1") == tmp_path
    embedding_providers.download_local_embedding_model("mxbai-large-v1", repair=True)

    assert calls[0]["local_files_only"] is True
    assert set(calls[0]["ignore_patterns"]) == {"gguf/*", "onnx/*", "openvino/*"}
    assert calls[1]["local_files_only"] is False
    assert calls[1]["force_download"] is True
    assert set(calls[1]["ignore_patterns"]) == {"gguf/*", "onnx/*", "openvino/*"}
    # Both look in, and download into, Row-Bot's models folder (S10), which Storage counts and a move takes.
    own = str(tmp_path / "models" / "cache" / "embeddings")
    assert calls[0]["cache_dir"] == own and calls[1]["cache_dir"] == own


def test_a_model_downloaded_before_5_5_is_still_found_where_it_is(monkeypatch, tmp_path):
    """A model in the shared Hugging Face cache from before S10 is used there, not downloaded again or moved."""
    import huggingface_hub
    from huggingface_hub.errors import LocalEntryNotFoundError
    import row_bot.embedding_providers as embedding_providers

    monkeypatch.setenv("ROW_BOT_DOWNLOADS_DIR", str(tmp_path / "models"))
    shared = tmp_path / "shared-hf-cache" / "snapshot"
    calls = []

    def _snapshot_download(**kwargs):
        calls.append(kwargs)
        if kwargs.get("cache_dir"):
            raise LocalEntryNotFoundError("not in Row-Bot's folder")
        return str(shared)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", _snapshot_download)

    assert embedding_providers._cached_snapshot("mxbai-large-v1") == shared
    assert [call.get("cache_dir") for call in calls] == [str(tmp_path / "models" / "cache" / "embeddings"), None]
    assert all(call["local_files_only"] is True for call in calls)


def test_download_reuses_cached_snapshot_without_network(monkeypatch, tmp_path):
    import huggingface_hub
    import row_bot.embedding_providers as embedding_providers
    from tests.helpers.fake_hugging_face import write_snapshot

    # Every file of it is here (a partly downloaded one is finished instead).
    monkeypatch.setenv("ROW_BOT_DOWNLOADS_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "shared-cache"))
    write_snapshot(tmp_path / "models" / "cache" / "embeddings")
    calls = []
    monkeypatch.setattr(
        embedding_providers,
        "_cached_snapshot",
        lambda _model_key: tmp_path,
    )
    monkeypatch.setattr(
        huggingface_hub,
        "snapshot_download",
        lambda **kwargs: calls.append(kwargs),
    )

    result = embedding_providers.download_local_embedding_model("mxbai-large-v1")

    assert result == tmp_path
    assert calls == []


def test_documents_reads_word_and_epub_files_from_a_staged_copy_with_no_extension(case_dir):
    """H1: every Word file and EPUB failed in Documents ("unstructured package not found"). They are read by
    the same reader a chat uses, from the staged copy, whose own name has no extension."""
    import row_bot.documents as documents
    from row_bot.document_text import OLD_WORD_REFUSAL
    from tests.fixtures.office_files import docx_bytes, epub_bytes

    word = case_dir / "staged-word"
    word.write_bytes(docx_bytes([f"Paragraph {number} of the field guide." for number in range(1, 3_001)],
                                table=[["Species", "Count"], ["Heron", "4"]]))
    pages = list(documents.iter_document_pages(word, original_extension=".docx"))
    assert len(pages) > 1 and [page.metadata["page"] for page in pages] == list(range(len(pages)))
    assert all(len(page.page_content) <= documents.TEXT_PAGE_CHARS for page in pages)
    text = "\n".join(page.page_content for page in pages)
    assert text.startswith("Paragraph 1 of the field guide.\n") and text.endswith("Species | Count\nHeron | 4")

    book = case_dir / "staged-book"
    book.write_bytes(epub_bytes([("The Harbour", "Boats come in."), ("The Lamp", "It turns at night.")],
                                blank_page=True))
    pages = list(documents.iter_document_pages(book, original_extension=".epub"))
    assert [(page.metadata["page"], page.metadata["title"], page.page_content) for page in pages] == [
        (0, "The Harbour", "Boats come in."), (1, "The Lamp", "It turns at night.")]

    old = case_dir / "staged-old"
    old.write_bytes(b"\xd0\xcf\x11\xe0")
    with pytest.raises(ValueError, match=r"^Old Word files \(\.doc\) can't be read") as refused:
        list(documents.iter_document_pages(old, original_extension=".doc"))
    assert str(refused.value) == OLD_WORD_REFUSAL


def test_markdown_loader_uses_builtin_encoding_fallback(case_dir):
    import row_bot.documents as documents

    path = case_dir / "notes.md"
    path.write_bytes("# Cafe notes\n\nSmart quote: \x93hello\x94".encode("latin-1"))

    loader = documents.DocumentLoader.supported_file_types[".md"](str(path))
    pages = loader.load()

    assert pages
    assert "Cafe notes" in pages[0].page_content
