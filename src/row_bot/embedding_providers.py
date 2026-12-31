"""Embedding provider factory and resource management."""

from __future__ import annotations

import gc
import importlib.util
import logging
import math
import pathlib
import sys
import threading
import time
from collections import deque
from copy import deepcopy
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from concurrent.futures import Future, wait
from typing import Any

from row_bot import search_model_files, search_model_format, torch_threads
from row_bot.api_keys import get_key
from row_bot.embedding_config import (
    CLOUD_MODELS, DEFAULT_CONFIG, LOCAL_MODELS, active_embedding_metadata, get_embedding_config,
)
from langchain_core.embeddings import Embeddings
from row_bot.stability import log_performance_snapshot

logger = logging.getLogger(__name__)

_provider_lock = threading.Lock()
_provider = None
_provider_key: tuple[Any, ...] | None = None
_captured_provider: ContextVar[tuple | None] = ContextVar("document_captured_embedding_provider", default=None)


class _LocalEmbeddingLane:
    """One stable caller thread for local inference; a daemon, so it never holds up exit.

    A look-up (*first*) goes before the texts of documents that wait, and into the portion being worked on: that takes
    half a minute on a slow computer, so the model calls ``let_lookups_in`` between its layers (U128)."""

    def __init__(self) -> None:
        self._lookups: deque = deque()
        self._calls: deque = deque()
        self._came = threading.Condition()
        self._thread: threading.Thread | None = None
        self._letting_in = False

    def submit(self, function: Callable[..., Any], *args: Any, first: bool = False) -> Future:
        future: Future = Future()
        with self._came:
            if self._thread is None:
                # Kept only once it runs: after one the system couldn't start, every call would wait forever.
                thread = threading.Thread(target=self._run, name="row-bot-local-embedding", daemon=True)
                thread.start()
                self._thread = thread
            (self._lookups if first else self._calls).append((future, function, args))
            self._came.notify()
        return future

    def _next(self) -> tuple[Future, Callable[..., Any], tuple]:
        with self._came:
            while not (self._lookups or self._calls):
                self._came.wait()
            return (self._lookups or self._calls).popleft()

    def _run(self) -> None:
        while True:
            self._do(*self._next())

    @staticmethod
    def _do(future: Future, function: Callable[..., Any], args: tuple) -> None:
        if future.set_running_or_notify_cancel():
            try:
                future.set_result(function(*args))
            except BaseException as exc:
                future.set_exception(exc)

    def let_lookups_in(self) -> None:
        """Run the look-ups that wait, in the middle of the call this thread works on."""
        if not self._lookups or self._letting_in or threading.current_thread() is not self._thread:
            return
        self._letting_in = True
        try:
            while self._lookups:
                self._do(*self._lookups.popleft())
        finally:
            self._letting_in = False


_LOCAL_EMBEDDING_EXECUTOR = _LocalEmbeddingLane()

PARTLY_DOWNLOADED = "Partly downloaded: Download finishes it, keeping the files already here."

RECALL_EMBEDDING_WAIT_SECONDS = 30.0

# How long an answer waits for the local model to read the message for its memories, once the model is loaded.
ANSWER_LOOKUP_SECONDS = 5.0
_lookup_seconds: ContextVar[float | None] = ContextVar("local_lookup_seconds", default=None)


@contextmanager
def lookups_within(seconds: float) -> Iterator[None]:
    """In here, a look-up the local model hasn't done in time fails with ``local_model_busy``."""
    token = _lookup_seconds.set(seconds)
    try:
        yield
    finally:
        _lookup_seconds.reset(token)


_load_state_lock = threading.Lock()
_load_generation = 0
_load_key: tuple[Any, ...] | None = None
_load_status = "idle"
_load_started_at = 0.0
_load_deadline = 0.0
_load_error_code = ""
_load_error_detail = ""
_load_event = threading.Event()
_load_thread: threading.Thread | None = None

# A load whose installed packages failed to import (a start-up race on a slow disk, RM4) is tried again on
# a use at least this long after it started.
_IMPORT_FAILED = "local_runtime_import_failed"
_IMPORT_RETRY_SECONDS = 30.0

_BASE_LOCAL_PACKAGES = ("sentence_transformers", "langchain_huggingface")
_LOCAL_MODEL_DOWNLOAD_IGNORE_PATTERNS = (
    "gguf/*",
    "onnx/*",
    "openvino/*",
)


class LocalEmbeddingUnavailable(RuntimeError):
    """A display-safe reason why local semantic recall is unavailable."""

    def __init__(self, code: str, detail: str):
        self.code = str(code or "local_model_failed")
        self.detail = str(detail or "The local embedding model could not be loaded.")
        super().__init__(self.detail)


# Why a cloud search model can't be used, and how the person fixes it. API keys are saved in Settings › Models
# wherever the search model is.
_SEARCH_MODEL_WORDS = {
    "search_key_missing": (
        "{name} needs an API key for the search model, and none is saved in Row-Bot.",
        "Save one in Settings › Models, or choose another there under Search model."),
    "search_key_refused": (
        "{name} refused the API key saved in Row-Bot.",
        "Check it in Settings › Models, or save a new one."),
    "search_no_credit": (
        "Your {name} account has no credit left for the search model.",
        "Add credit with {name}, then try again."),
    "search_rate_limited": (
        "{name} says this API key has reached its limit for now.",
        "Wait a few minutes, then try again. If it keeps happening, check your plan with {name}."),
    "search_unreachable": (
        "Row-Bot couldn't reach {name} for the search model.",
        "Check your internet connection, then try again."),
    "search_model_missing": (
        "{name} doesn't offer this search model to your API key.",
        f"Choose another in {search_model_files.SEARCH_MODEL_PLACE} › Search model, then try again."),
    "search_service_failed": (
        "{name} couldn't run the search model just now.",
        "Wait a few minutes, then try again."),
}


class SearchModelError(RuntimeError):
    """Why a cloud search model failed, in plain words: never the key or the provider's own text."""

    def __init__(self, code: str, provider: str):
        name = _provider_name(provider)
        self.code = code
        self.detail, self.fix = (words.format(name=name) for words in _SEARCH_MODEL_WORDS[code])
        super().__init__(f"{self.detail} {self.fix}")


def _provider_name(provider: str) -> str:
    from row_bot.providers.catalog import get_provider_definition

    definition = get_provider_definition(provider)
    return definition.display_name.removesuffix(" API") if definition is not None else provider


def search_model_fix(code: str) -> str:
    """How the person fixes a cloud search model's failure; empty for any other code."""
    provider = CLOUD_MODELS[str(get_embedding_config()["cloud_model"])]["provider"]
    return _SEARCH_MODEL_WORDS[code][1].format(name=_provider_name(provider)) if code in _SEARCH_MODEL_WORDS else ""


def search_model_failure(exc: BaseException | None) -> SearchModelError | LocalEmbeddingUnavailable | None:
    """The search model's own failure behind an error, if that is the cause."""
    while exc is not None:
        if isinstance(exc, (SearchModelError, LocalEmbeddingUnavailable)):
            return exc
        exc = exc.__cause__
    return None


def query_failure(exc: Exception, config: dict[str, Any]) -> SearchModelError | LocalEmbeddingUnavailable:
    """Why the search model couldn't read a question: its own reason, else a plain one without the error's text."""
    if failure := search_model_failure(exc):
        return failure
    logger.warning("The search model couldn't read a question: %s", type(exc).__name__)
    if config.get("provider") == "cloud":
        return SearchModelError("search_service_failed", str(CLOUD_MODELS[str(config["cloud_model"])]["provider"]))
    return LocalEmbeddingUnavailable("local_model_failed", "The search model didn't work for this search.")


def _search_model_error(exc: Exception, provider: str) -> SearchModelError | None:
    """What a cloud search model's failure means for the person; None when the service isn't the cause."""
    import httpx

    status, unreachable, texts, link = 0, False, [], exc
    while link is not None and len(texts) < 8:
        texts.append(f"{link} {getattr(link, 'code', '')}".lower())
        for value in (getattr(link, "status_code", None), getattr(link, "code", None)):
            status = status or (value if type(value) is int else 0)
        unreachable = unreachable or isinstance(link, (httpx.TransportError, ConnectionError, TimeoutError))
        link = link.__cause__ or link.__context__
    text = "\n".join(texts)
    if "document_provider_" in text:
        return None  # Row-Bot's own limits on a document call.
    if not status:
        code = "search_unreachable" if unreachable else ""
    elif status == 404 or "model_not_found" in text:
        code = "search_model_missing"
    elif status in {401, 403} or "api_key_invalid" in text or "api key not valid" in text:
        code = "search_key_refused"
    elif status == 402 or "insufficient_quota" in text:
        code = "search_no_credit"
    elif status == 429:
        code = "search_rate_limited"
    else:
        code = "search_service_failed"
    if not code:
        return None
    # The provider's own words can repeat part of the key: the log keeps only what kind of failure it was.
    logger.warning("The search model at %s failed: %s, HTTP %s (%s)", provider, type(exc).__name__, status or "-", code)
    return SearchModelError(code, provider)


@dataclass(frozen=True, repr=False)
class CapturedEmbeddingRuntime:
    config: dict[str, Any]
    provider: str
    credential: str = field(repr=False)
    base_url: str


@contextmanager
def use_captured_embeddings(config: dict, provider, validate: Callable[[], None]) -> Iterator[None]:
    """Route this worker's nested semantic reads/repair through its exact provider."""
    validate()
    token = _captured_provider.set((deepcopy(config), provider, validate))
    try:
        yield
    finally:
        _captured_provider.reset(token)


def _scoped_provider(config):
    scope = _captured_provider.get()
    if scope is None:
        return None
    captured, provider, validate = scope
    validate()
    current = config if config is not None else get_embedding_config()
    if deepcopy(current) != captured:
        raise ValueError("document_processing_policy_changed")
    return provider


def capture_embedding_runtime(config: dict[str, Any]) -> CapturedEmbeddingRuntime:
    """Capture only metadata/auth; construction stays at an admitted worker boundary."""
    cfg = deepcopy(config)
    if cfg.get("provider") == "local":
        if cfg.get("local_model") not in LOCAL_MODELS:
            raise ValueError("document_embedding_unavailable")
        return CapturedEmbeddingRuntime(cfg, "local", "", "")
    if cfg.get("provider") != "cloud" or cfg.get("cloud_model") not in CLOUD_MODELS:
        raise ValueError("document_embedding_unavailable")
    from row_bot.providers.auth_store import get_provider_secret
    from row_bot.providers.catalog import get_provider_definition
    definition = CLOUD_MODELS[cfg["cloud_model"]]
    provider = definition["provider"]
    credential = get_provider_secret(provider) or ""
    if not credential:
        raise SearchModelError("search_key_missing", provider)
    if len(credential) > 16384:
        raise ValueError("document_embedding_unavailable")
    base_url = get_provider_definition(provider).base_url
    if provider == "google":
        base_url = base_url.removesuffix("/v1beta")
    return CapturedEmbeddingRuntime(cfg, provider, credential, base_url)


class _CapturedEmbeddings(Embeddings):
    def __init__(self, inner, validate, cloud=""):
        self.inner, self.validate, self.cloud = inner, validate, cloud
    def _call(self, method, value):
        try:
            return self._invoke(method,value)
        except Exception as exc:
            if getattr(self.validate,"error",None) is not None:
                raise self.validate.error
            error = _search_model_error(exc, self.cloud) if self.cloud else None
            if error is not None:
                raise error from None
            raise
    def _invoke(self, method, value):
        self.validate()
        if isinstance(self.inner, _DimensionAdapter):
            result = _CapturedEmbeddings(self.inner.inner, self.validate)._call(method, value)
            result = ([self.inner._trim(vector) for vector in result] if method == "embed_documents"
                      else self.inner._trim(result))
        elif isinstance(self.inner, _SerializedLocalEmbeddings):
            def run():
                self.validate()
                return getattr(self.inner.inner, method)(value)
            result = _LOCAL_EMBEDDING_EXECUTOR.submit(run).result()
        else:
            result = getattr(self.inner, method)(value)
        self.validate()
        return result
    def embed_documents(self, texts):
        return self._call("embed_documents", texts)
    def embed_query(self, text):
        return self._call("embed_query", text)


@contextmanager
def captured_embedding_provider(capture: CapturedEmbeddingRuntime, *, validate: Callable[[], None]) -> Iterator[Any]:
    """Uncached cloud account, or existing cache-only local model, with current authority."""
    if type(capture) is not CapturedEmbeddingRuntime:
        raise ValueError("document_embedding_unavailable")
    capture = deepcopy(capture)
    from row_bot.providers.runtime import _CapturedValidation
    validate = _CapturedValidation(validate)
    validate()
    if capture.provider == "local":
        # Existing owner permits only already-cached snapshots; no download path.
        provider = get_embedding_provider(capture.config)
        validate()
        yield _CapturedEmbeddings(provider, validate)
        return
    from row_bot.providers.own_address import own_headers
    from row_bot.providers.runtime import captured_http_clients, captured_google_client
    dimension = int(active_embedding_metadata(capture.config)["dimension"])
    definition = CLOUD_MODELS[capture.config["cloud_model"]]
    with captured_http_clients(capture.base_url, validate) as (sync, asynchronous):
        if capture.provider == "openai":
            import openai
            from langchain_openai import OpenAIEmbeddings
            root = openai.OpenAI(api_key=capture.credential, base_url=capture.base_url,
                organization="", project="", max_retries=0, http_client=sync)
            async_root = openai.AsyncOpenAI(api_key=capture.credential, base_url=capture.base_url,
                organization="", project="", max_retries=0, http_client=asynchronous)
            own_headers(root)
            own_headers(async_root)
            provider = OpenAIEmbeddings(model=definition["model"], dimensions=dimension,
                api_key=capture.credential, base_url=capture.base_url, openai_organization="", openai_proxy="",
                openai_api_type="",
                check_embedding_ctx_length=False,
                max_retries=0, client=root.embeddings, async_client=async_root.embeddings,
                http_client=sync, http_async_client=asynchronous)
        elif capture.provider == "google":
            from langchain_google_genai import GoogleGenerativeAIEmbeddings
            from pydantic import model_validator
            client = captured_google_client(capture.credential, capture.base_url, sync, asynchronous)
            class CapturedGoogleEmbeddings(GoogleGenerativeAIEmbeddings):
                @model_validator(mode="after")
                def _initialize_client(self):
                    self.client = client
                    return self
            provider = CapturedGoogleEmbeddings(model=definition["model"], google_api_key=capture.credential,
                vertexai=False, base_url=capture.base_url, output_dimensionality=dimension)
        else:
            raise ValueError("document_embedding_unavailable")
        validate()
        yield _CapturedEmbeddings(provider, validate, capture.provider)


class _CloudEmbeddings(Embeddings):
    """A cloud search model whose failures say why in plain words."""

    def __init__(self, inner: Any, provider: str):
        self.inner, self.provider = inner, provider

    def _call(self, method: str, value: Any) -> Any:
        try:
            return getattr(self.inner, method)(value)
        except Exception as exc:
            error = _search_model_error(exc, self.provider)
            if error is None:
                # Not a failure Row-Bot knows; its own words could hold part of the key.
                logger.warning("The search model at %s failed: %s", self.provider, type(exc).__name__)
                error = SearchModelError("search_service_failed", self.provider)
        raise error

    def embed_query(self, text: str) -> list[float]:
        return self._call("embed_query", text)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._call("embed_documents", texts)


# OpenAI's limits, in tokens, for one text and for one request. A token covers at least one byte, so no more bytes than
# this always fit, without the word list a token count needs (a download from another server).
_OPENAI_TEXT_LIMIT, _OPENAI_REQUEST_LIMIT = 8_191, 300_000
_OPENAI_TOO_LONG = {400, 413}  # How a text or a request over a limit is refused; other refusals share them.


def _sized(text: str) -> bytes:
    return text.encode("utf-8", "replace")


def _parts_that_fit(text: str) -> list[str]:
    """*text* cut between characters, at a space where there is one, into parts that always fit OpenAI's limit."""
    parts = []
    while text:
        end = len(_sized(text[:_OPENAI_TEXT_LIMIT])[:_OPENAI_TEXT_LIMIT].decode("utf-8", "ignore"))
        if end < len(text):
            space = max(text.rfind(mark, 0, end) for mark in " \n\t") + 1
            end = space if space > end // 2 else end
        parts.append(text[:end])
        text = text[end:]
    return parts


class _OpenAIFittingEmbeddings(Embeddings):
    """An OpenAI search model that takes texts of any length. When a request that may be too long is refused, its texts
    are asked again, each at most twice: those sure to fit together, any other whole, and then in parts. Once a request
    that is sure to fit is refused as well, length wasn't the reason: nothing more is asked."""

    def __init__(self, inner: Any):
        self.inner = inner

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        import openai

        try:
            return self.inner.embed_documents(texts)
        except openai.APIStatusError as exc:
            sizes = [len(_sized(text)) for text in texts]
            if (exc.status_code not in _OPENAI_TOO_LONG
                    or sum(sizes) <= _OPENAI_REQUEST_LIMIT and max(sizes, default=0) <= _OPENAI_TEXT_LIMIT):
                raise
            refused = exc
        try:
            short = [index for index, size in enumerate(sizes) if size <= _OPENAI_TEXT_LIMIT]
            found = dict(zip(short, self._together([texts[index] for index in short]), strict=True))
            for index, text in enumerate(texts):
                if index not in found:
                    found[index] = (self._whole(text) if len(texts) > 1 else None) or self._in_parts(text)
        except openai.APIStatusError as exc:
            raise (refused if exc.status_code in _OPENAI_TOO_LONG else exc) from None
        return [found[index] for index in range(len(texts))]

    def _whole(self, text: str) -> list[float] | None:
        """The vector of a text that may be too long; None when it is refused."""
        import openai

        try:
            return self.inner.embed_documents([text])[0]
        except openai.APIStatusError as exc:
            if exc.status_code not in _OPENAI_TOO_LONG:
                raise
            return None

    def _together(self, texts: list[str]) -> list[list[float]]:
        """The vectors of texts that each fit, in as few requests as always fit."""
        vectors: list[list[float]] = []
        waiting: list[str] = []
        size = 0
        for text in texts:
            if waiting and size + len(_sized(text)) > _OPENAI_REQUEST_LIMIT:
                vectors += self.inner.embed_documents(waiting)
                waiting, size = [], 0
            waiting.append(text)
            size += len(_sized(text))
        return vectors + (self.inner.embed_documents(waiting) if waiting else [])

    def _in_parts(self, text: str) -> list[float]:
        """One vector for a text too long to ask whole: its parts' average by their length, as long as any other."""
        parts = _parts_that_fit(text)
        weights = [len(_sized(part)) for part in parts]
        total = [sum(weight * value for weight, value in zip(weights, values, strict=True))
                 for values in zip(*self._together(parts), strict=True)]
        length = math.sqrt(sum(value * value for value in total)) or 1.0
        return [value / length for value in total]


class _DimensionAdapter(Embeddings):
    """Trim embedding vectors when a provider supports Matryoshka-like dimensions."""

    def __init__(self, inner: Any, dimension: int | None):
        self.inner = inner
        self.dimension = int(dimension) if dimension else None

    def embed_query(self, text: str) -> list[float]:
        return self._trim(self.inner.embed_query(text))

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._trim(vec) for vec in self.inner.embed_documents(texts)]

    def _trim(self, vector: list[float]) -> list[float]:
        if not self.dimension:
            return vector
        return list(vector)[: self.dimension]


class _SerializedLocalEmbeddings(Embeddings):
    """Run local model inference on one stable process-lifetime caller thread."""

    def __init__(self, inner: Any):
        self.inner = inner

    def embed_query(self, text: str) -> list[float]:
        future = _LOCAL_EMBEDDING_EXECUTOR.submit(self.inner.embed_query, text, first=True)
        if not wait([future], _lookup_seconds.get()).done:
            future.cancel()
            raise LocalEmbeddingUnavailable("local_model_busy", "The search model on this computer was too busy.")
        return future.result()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        # One or two are a memory being saved, which an answer may wait for; more are read in the background.
        return _LOCAL_EMBEDDING_EXECUTOR.submit(self.inner.embed_documents, texts, first=len(texts) <= 2).result()


def _let_lookups_in(model: Any) -> None:
    """Have the model let waiting look-ups in before each of its layers: the vectors of the portion it works on stay
    exactly the same, which smaller portions would change."""
    import torch

    layers = max((part for part in model.modules() if isinstance(part, torch.nn.ModuleList)), key=len, default=())
    for layer in layers:
        layer.register_forward_pre_hook(lambda *_: _LOCAL_EMBEDDING_EXECUTOR.let_lookups_in())


def _texts_at_once(cfg: dict[str, Any]) -> int:
    """How many texts the local model reads together. Eight are as quick as 32 and take far less memory, and a look-up
    waits for shorter layers. A number the person set stays."""
    size = int(cfg.get("batch_size") or DEFAULT_CONFIG["batch_size"])
    return 8 if size == DEFAULT_CONFIG["batch_size"] else size


def _embedding_key(cfg: dict[str, Any]) -> tuple[Any, ...]:
    meta = active_embedding_metadata(cfg)
    return (
        cfg.get("provider"),
        cfg.get("local_model"),
        cfg.get("cloud_model"),
        meta.get("dimension"),
    )


_LOAD_FAILED = ("local_model_failed", "The search model's files are here, but it didn't load.")


def _classify_local_load_error(exc: Exception) -> tuple[str, str]:
    detail = str(exc or "").strip()
    lowered = detail.lower()
    exception_name = type(exc).__name__.lower()
    missing_markers = (
        "local_files_only",
        "local cache",
        "cached files",
        "couldn't find the requested files",
        "cannot find the requested files",
        "not found in the cached files",
        "not found locally",
        "cached snapshot",
        "outgoing traffic has been disabled",
    )
    if "localentrynotfound" in exception_name or any(marker in lowered for marker in missing_markers):
        return (
            "local_model_missing",
            "The search model isn't downloaded yet.",
        )
    if isinstance(exc, ImportError):  # Its packages are installed (checked first): they failed to load (RM4).
        return (
            _IMPORT_FAILED,
            "The search model's software didn't load. Row-Bot tries again shortly; restart it if this stays.",
        )
    return _LOAD_FAILED


def _files_here(key: tuple[Any, ...]) -> bool:
    """All of the local search model's files are on this computer, read from its folders."""
    return key[0] == "local" and search_model_files.local_model_complete(str(key[1]))


def _load_error(key: tuple[Any, ...], error: Exception) -> tuple[str, str]:
    """Why the load stopped. Files that are all here aren't missing: they couldn't be loaded, and Repair helps."""
    code, detail = _classify_local_load_error(error)
    return _LOAD_FAILED if code == "local_model_missing" and _files_here(key) else (code, detail)


def _begin_local_load(key: tuple[Any, ...], *, force: bool = False) -> tuple[int, bool]:
    global _load_generation, _load_key, _load_status
    global _load_started_at, _load_deadline, _load_error_code, _load_error_detail
    global _load_event
    # Its files came since, not by Download here: a restored folder, or another Row-Bot's download.
    appeared = _load_status == "missing" and _load_key == key and _files_here(key)
    with _load_state_lock:
        if not force and _provider is not None and _provider_key == key:
            _load_key = key
            _load_status = "ready"
            _load_error_code = ""
            _load_error_detail = ""
            _load_event.set()
            return _load_generation, False
        retry_import = (_load_status == "failed" and _load_error_code == _IMPORT_FAILED
                        and time.monotonic() - _load_started_at >= _IMPORT_RETRY_SECONDS)
        if not force and _load_key == key and _load_status in {"loading", "missing", "failed"} and not retry_import:
            if not (appeared and _load_status == "missing"):
                return _load_generation, False
        if not force and _load_key == key and _load_status == "ready":
            return _load_generation, False
        _load_generation += 1
        _load_key = key
        _load_status = "loading"
        _load_started_at = time.monotonic()
        _load_deadline = _load_started_at + RECALL_EMBEDDING_WAIT_SECONDS
        _load_error_code = ""
        _load_error_detail = ""
        _load_event = threading.Event()
        return _load_generation, True


def _finish_local_load(
    key: tuple[Any, ...],
    generation: int,
    *,
    error: Exception | None = None,
) -> None:
    global _load_status, _load_error_code, _load_error_detail
    code, detail = ("", "") if error is None else _load_error(key, error)
    with _load_state_lock:
        if _load_key != key or _load_generation != generation:
            return
        _load_error_code, _load_error_detail = code, detail
        _load_status = "ready" if error is None else "missing" if code == "local_model_missing" else "failed"
        _load_event.set()


def _get_or_build_provider(
    cfg: dict[str, Any],
    key: tuple[Any, ...],
    *,
    generation: int | None = None,
) -> Any:
    global _provider, _provider_key
    if _provider is not None and _provider_key == key:
        return _provider
    with _provider_lock:
        if _provider is not None and _provider_key == key:
            return _provider
        built = _build_provider(cfg)
        if generation is not None:
            with _load_state_lock:
                if _load_key != key or _load_generation != generation:
                    raise LocalEmbeddingUnavailable(
                        "local_model_failed",
                        "The local embedding configuration changed while the model was loading.",
                    )
        _provider = built
        _provider_key = key
        return _provider


def get_embedding_provider(config: dict[str, Any] | None = None) -> Any:
    """Return the provider for captured configuration during explicit work."""
    scoped = _scoped_provider(config)
    if scoped is not None:
        return scoped
    cfg = deepcopy(config) if config is not None else get_embedding_config()
    ensure_embedding_runtime_available(cfg)
    key = _embedding_key(cfg)
    if _provider is not None and _provider_key == key:
        return _provider
    if cfg.get("provider") == "cloud":
        return _get_or_build_provider(cfg, key)

    generation, _ = _begin_local_load(key)
    try:
        provider = _get_or_build_provider(cfg, key, generation=generation)
    except Exception as exc:
        _finish_local_load(key, generation, error=exc)
        raise LocalEmbeddingUnavailable(*_load_error(key, exc)) from exc
    _finish_local_load(key, generation)
    return provider


def _local_load_worker(cfg: dict[str, Any], key: tuple[Any, ...], generation: int) -> None:
    try:
        ensure_embedding_runtime_available(cfg)
        _get_or_build_provider(cfg, key, generation=generation)
    except Exception as exc:
        logger.warning("Local embedding model load failed: %s", exc)
        _finish_local_load(key, generation, error=exc)
        return
    _finish_local_load(key, generation)


def start_local_embedding_load(*, force: bool = False, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Start one background, cache-only load for the selected local model."""
    global _load_thread
    cfg = deepcopy(config) if config is not None else get_embedding_config()
    if cfg.get("provider") != "local":
        return get_local_embedding_status(config=cfg)
    key = _embedding_key(cfg)
    generation, should_start = _begin_local_load(key, force=force)
    if should_start:
        thread = threading.Thread(
            target=_local_load_worker,
            args=(dict(cfg), key, generation),
            name="row-bot-local-embedding-load",
            daemon=True,
        )
        with _load_state_lock:
            if _load_key == key and _load_generation == generation:
                _load_thread = thread
        thread.start()
    return get_local_embedding_status(probe_cache=False, config=cfg)


def get_embedding_provider_for_recall(config: dict[str, Any] | None = None) -> Any:
    """Return the provider after the shared first-load grace, or fail quickly."""
    scoped = _scoped_provider(config)
    if scoped is not None:
        return scoped
    cfg = deepcopy(config) if config is not None else get_embedding_config()
    if cfg.get("provider") != "local":
        return get_embedding_provider(cfg)
    key = _embedding_key(cfg)
    if _provider is not None and _provider_key == key:
        return _provider

    start_local_embedding_load(config=cfg)
    with _load_state_lock:
        status = _load_status if _load_key == key else "idle"
        event = _load_event
        deadline = _load_deadline
        error_code = _load_error_code
        error_detail = _load_error_detail

    if status in {"missing", "failed"}:
        raise LocalEmbeddingUnavailable(error_code, error_detail)
    remaining = max(0.0, deadline - time.monotonic())
    if status == "loading" and remaining > 0:
        event.wait(remaining)

    if _provider is not None and _provider_key == key:
        return _provider
    with _load_state_lock:
        status = _load_status if _load_key == key else "idle"
        error_code = _load_error_code
        error_detail = _load_error_detail
    if status in {"missing", "failed"}:
        raise LocalEmbeddingUnavailable(error_code, error_detail)
    raise LocalEmbeddingUnavailable(
        "local_model_timeout",
        f"The local embedding model did not become ready within {int(RECALL_EMBEDDING_WAIT_SECONDS)} seconds.",
    )


def embeddings_cache_dir() -> pathlib.Path:
    """Where local embedding models are downloaded: in the models-and-runtimes location, so Settings › Storage
    counts them and a move takes them along (S10)."""
    from row_bot.data_paths import downloads_dir

    return downloads_dir() / "cache" / "embeddings"


def _require_cached_snapshot(model_key: str) -> pathlib.Path:
    """Resolve a model to a local path without allowing network access: Row-Bot's own copy, else one downloaded
    before 5.5 into the shared Hugging Face cache, which other apps may use too, so it is left where it is."""
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    request = {
        "repo_id": str(LOCAL_MODELS[model_key]["model"]),
        "local_files_only": True,
        "ignore_patterns": list(_LOCAL_MODEL_DOWNLOAD_IGNORE_PATTERNS),
    }
    try:
        return pathlib.Path(snapshot_download(cache_dir=str(embeddings_cache_dir()), **request))
    except LocalEntryNotFoundError:
        return pathlib.Path(snapshot_download(**request))


def _cached_snapshot(model_key: str) -> pathlib.Path | None:
    try:
        return _require_cached_snapshot(model_key)
    except Exception:
        return None


def get_local_embedding_status(*, probe_cache: bool = True, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return display-safe state for the selected local embedding model."""
    cfg = deepcopy(config) if config is not None else get_embedding_config()
    model_key = str(cfg.get("local_model") or "mxbai-large-v1")
    model_def = LOCAL_MODELS[model_key]
    key = _embedding_key(cfg)
    if cfg.get("provider") != "local":
        return {
            "state": "inactive",
            "model_key": model_key,
            "label": str(model_def["label"]),
            "detail": "Cloud embeddings are selected.",
        }
    if _provider is not None and _provider_key == key:
        state = "ready"
        detail = "Loaded locally."
    else:
        with _load_state_lock:
            state = _load_status if _load_key == key else "idle"
            detail = _load_error_detail if _load_key == key else ""
        if (state == "idle" and probe_cache) or state in {"missing", "failed"}:
            # A download that stopped leaves some of the files: Download finishes it rather than starting again.
            files = search_model_files.local_model_files(model_key)
            # A remembered "missing" is over once they're all here.
            if state == "idle" or files == "partial" or (state == "missing" and files == "complete"):
                state, detail = {
                    "complete": ("cached", "Available in the local cache."),
                    "partial": ("partial", PARTLY_DOWNLOADED),
                    "missing": ("missing", "Not available in the local cache."),
                }[files]
    return {
        "state": state,
        "model_key": model_key,
        "label": str(model_def["label"]),
        "detail": detail,
    }


def retry_local_embedding_load() -> dict[str, Any]:
    """Start a fresh cache-only load attempt for the selected local model."""
    release_embedding_resources("local embedding retry", collect=False)
    return start_local_embedding_load(force=True)


def download_local_embedding_model(model_key: str, *, repair: bool = False,
                                   progress: Callable[[int], None] | None = None) -> pathlib.Path:
    """Explicitly download or repair a selected model into Row-Bot's models folder; *progress* is told the bytes."""
    if model_key not in LOCAL_MODELS:
        raise ValueError(f"Unknown local embedding model: {model_key}")
    if not repair and search_model_files.local_model_complete(model_key):
        cached = _cached_snapshot(model_key)
        if cached is not None:
            return cached
    from row_bot.hugging_face import download

    path = pathlib.Path(
        download(
            progress=progress,
            repo_id=str(LOCAL_MODELS[model_key]["model"]),
            cache_dir=str(embeddings_cache_dir()),
            local_files_only=False,
            force_download=bool(repair),
            ignore_patterns=list(_LOCAL_MODEL_DOWNLOAD_IGNORE_PATTERNS),
        )
    )
    cfg = get_embedding_config()
    if cfg.get("provider") == "local" and cfg.get("local_model") == model_key:
        retry_local_embedding_load()
        from row_bot import memory_index_retry

        memory_index_retry.wake(now=True)  # memories saved while it was missing are added to search now
    return path


def release_embedding_resources(reason: str = "manual", *, collect: bool = True) -> None:
    """Clear cached embedding provider resources and ask native backends to release memory."""
    global _provider, _provider_key, _load_generation, _load_key, _load_status
    global _load_started_at, _load_deadline, _load_error_code, _load_error_detail
    global _load_event, _load_thread
    if _provider is None and not collect:
        with _load_state_lock:
            if _load_status == "idle":
                return
    logger.info("perf: releasing embedding resources (%s)", reason)
    log_performance_snapshot("embedding-release-before")
    _provider = None
    _provider_key = None
    with _load_state_lock:
        _load_generation += 1
        _load_event.set()
        _load_key = None
        _load_status = "idle"
        _load_started_at = 0.0
        _load_deadline = 0.0
        _load_error_code = ""
        _load_error_detail = ""
        _load_event = threading.Event()
        _load_thread = None
    if collect:
        gc.collect()
        try:
            import torch

            if hasattr(torch, "cuda") and torch.cuda.is_available():
                torch.cuda.empty_cache()
            if hasattr(torch, "mps") and hasattr(torch.mps, "empty_cache"):
                torch.mps.empty_cache()
        except Exception:
            logger.debug("Torch cache release unavailable", exc_info=True)
        gc.collect()
    log_performance_snapshot("embedding-release-after")


def _build_provider(cfg: dict[str, Any]) -> Any:
    if cfg.get("provider") == "cloud":
        provider = str(CLOUD_MODELS[str(cfg["cloud_model"])]["provider"])
        model = _build_cloud_provider(cfg)
        return _CloudEmbeddings(_OpenAIFittingEmbeddings(model) if provider == "openai" else model, provider)
    return _build_local_provider(cfg)


def ensure_embedding_runtime_available(cfg: dict[str, Any] | None = None) -> None:
    """Raise a clear error if the configured embedding runtime cannot start."""
    if _scoped_provider(cfg) is not None:
        return  # The captured worker already constructed and validated this runtime.
    cfg = cfg or get_embedding_config()
    if cfg.get("provider") == "cloud":
        model_key = str(cfg.get("cloud_model") or "openai:text-embedding-3-small")
        model_def = CLOUD_MODELS[model_key]
        if not get_key(str(model_def["api_key"])):
            raise SearchModelError("search_key_missing", str(model_def["provider"]))
        return

    model_key = str(cfg.get("local_model") or "qwen3-0.6b")
    model_def = LOCAL_MODELS[model_key]
    required = [*_BASE_LOCAL_PACKAGES, *model_def.get("required_packages", [])]
    missing = [pkg for pkg in required if importlib.util.find_spec(str(pkg)) is None]
    if missing:
        package_list = ", ".join(missing)
        raise RuntimeError(
            f"{model_def['label']} cannot start because Python package(s) are missing: {package_list}. "
            f"Active Python: {sys.executable}. "
            "This packaged runtime is incomplete; reinstall Row-Bot from a build that passes runtime dependency verification."
        )


def _build_local_provider(cfg: dict[str, Any]) -> Any:
    model_key = str(cfg.get("local_model") or "qwen3-0.6b")
    model_def = LOCAL_MODELS[model_key]
    model_path = _require_cached_snapshot(model_key)
    dimension = int(active_embedding_metadata(cfg)["dimension"])
    ensure_embedding_runtime_available(cfg)
    model_kwargs = {"device": "cpu", "local_files_only": True}
    if model_def.get("trust_remote_code"):
        model_kwargs["trust_remote_code"] = True

    import io as _io
    import os as _os
    import sys as _sys

    _os.environ["TQDM_DISABLE"] = "1"
    old_stderr = _sys.stderr
    _sys.stderr = _io.StringIO()
    try:
        torch_threads.start()
        from langchain_huggingface import HuggingFaceEmbeddings

        logger.info("Loading local embedding model %s", model_def["model"])
        provider = HuggingFaceEmbeddings(
            model_name=str(model_path),
            model_kwargs=model_kwargs,
            encode_kwargs={"batch_size": _texts_at_once(cfg)},
        )
    finally:
        _sys.stderr = old_stderr
        _os.environ.pop("TQDM_DISABLE", None)
    if (model := getattr(provider, "_client", None)) is not None:
        try:
            search_model_format.compute_quickly(model, str(model_def["model"]))
        except Exception:
            logger.warning("Search model %s computes as it is saved", model_def["model"], exc_info=True)
        _let_lookups_in(model)
    logger.info("Local embedding model loaded: %s", model_def["model"])
    provider = _SerializedLocalEmbeddings(provider)
    if dimension == int(model_def["dimension"]):
        return provider
    return _DimensionAdapter(provider, dimension)


def _build_cloud_provider(cfg: dict[str, Any]) -> Any:
    from row_bot.providers.own_address import own_openai_model, provider_address

    model_key = str(cfg.get("cloud_model") or "openai:text-embedding-3-small")
    model_def = CLOUD_MODELS[model_key]
    dimension = int(active_embedding_metadata(cfg)["dimension"])
    api_key = get_key(str(model_def["api_key"]))
    if not api_key:
        raise SearchModelError("search_key_missing", str(model_def["provider"]))
    provider_name = str(model_def["provider"])
    model = str(model_def["model"])
    logger.info("Using cloud embedding provider %s model=%s dimension=%d", provider_name, model, dimension)
    if provider_name == "openai":
        from langchain_openai import OpenAIEmbeddings

        return own_openai_model(OpenAIEmbeddings(
            model=model, dimensions=dimension, api_key=api_key, base_url=provider_address("openai"), openai_api_type="",
            check_embedding_ctx_length=False))
    if provider_name == "google":
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        from row_bot.providers.transports.google_gemini import with_the_gemini_api

        provider = GoogleGenerativeAIEmbeddings(
            model=model, google_api_key=api_key, base_url=provider_address("google"), vertexai=False)
        provider.client = with_the_gemini_api(provider.client, provider.google_api_key)
        default_dim = int(model_def["dimension"])
        if dimension == default_dim:
            return provider
        return _DimensionAdapter(provider, dimension)
    raise RuntimeError(f"Unsupported embedding provider: {provider_name}")
