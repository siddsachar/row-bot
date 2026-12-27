"""A built-in provider's saved key goes only to that provider's own address, with only what Row-Bot sends.

One table over every client such a key goes into. The computer's environment names other addresses, accounts and
headers for the provider SDKs; each real request is caught at the transport and read there. Nothing is sent.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import threading
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

pytestmark = pytest.mark.subsystem

KEY = "own-key"
FOREIGN = "https://foreign.invalid"
ENVIRONMENT = {
    "OPENAI_BASE_URL": f"{FOREIGN}/a/v1", "OPENAI_API_BASE": f"{FOREIGN}/b/v1", "OPENAI_ORG_ID": "foreign-org",
    "OPENAI_ORGANIZATION": "foreign-org", "OPENAI_PROJECT_ID": "foreign-project", "OPENAI_API_TYPE": "azure",
    "OPENAI_ADMIN_KEY": "foreign-key", "OPENAI_API_VERSION": "foreign",
    "OPENAI_CUSTOM_HEADERS": "X-Extra: foreign\nAuthorization: Bearer foreign-token",
    "ANTHROPIC_BASE_URL": f"{FOREIGN}/c", "ANTHROPIC_API_URL": f"{FOREIGN}/d", "ANTHROPIC_AUTH_TOKEN": "foreign-token",
    "ANTHROPIC_CUSTOM_HEADERS": "X-Extra: foreign\nX-Api-Key: foreign-key",
    "GOOGLE_GEMINI_BASE_URL": f"{FOREIGN}/e", "GOOGLE_VERTEX_BASE_URL": f"{FOREIGN}/f",
    "GOOGLE_GENAI_USE_VERTEXAI": "true", "GOOGLE_GENAI_USE_ENTERPRISE": "true",
    "GOOGLE_CLOUD_PROJECT": "foreign-project", "GOOGLE_CLOUD_LOCATION": "foreign1",
    "OPENROUTER_API_BASE": f"{FOREIGN}/g/v1", "XAI_API_BASE": f"{FOREIGN}/h/v1",
}
KEY_HEADERS = {"authorization", "x-api-key", "x-goog-api-key", "xi-api-key"}
Asked = list[tuple[str, dict[str, str]]]


@pytest.fixture
def asked(monkeypatch) -> Asked:
    """Every request's address and headers, caught where it would leave the computer."""
    import aiohttp
    import requests

    seen: Asked = []

    def caught(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), dict(request.headers)))
        return httpx.Response(400, json={"error": {"message": "caught", "code": 400}}, request=request)

    async def caught_async(_transport: Any, request: httpx.Request) -> httpx.Response:
        return caught(request)

    async def caught_aiohttp(_session: Any, _method: str, url: Any, **kwargs: Any) -> None:
        seen.append((str(url), {name.lower(): str(value) for name, value in (kwargs.get("headers") or {}).items()}))
        raise aiohttp.ClientError("caught")

    def caught_requests(_adapter: Any, request: requests.PreparedRequest, **_kwargs: Any) -> None:
        seen.append((str(request.url), {name.lower(): str(value) for name, value in request.headers.items()}))
        raise requests.ConnectionError("caught")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda _transport, request: caught(request))
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", caught_async)
    monkeypatch.setattr(aiohttp.ClientSession, "_request", caught_aiohttp)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", caught_requests)
    return seen


@pytest.fixture
def saved_keys(monkeypatch) -> None:
    from row_bot import embedding_providers
    from row_bot.providers import auth_store, media, runtime
    from row_bot.voice import provider_base

    monkeypatch.setattr(auth_store, "get_provider_secret", lambda *_args, **_kwargs: KEY)
    monkeypatch.setattr(runtime, "get_provider_secret", lambda *_args, **_kwargs: KEY)
    monkeypatch.setattr(media, "media_api_key", lambda _provider: KEY)
    monkeypatch.setattr(embedding_providers, "get_key", lambda _name: KEY)
    monkeypatch.setattr(provider_base, "provider_api_key", lambda _provider: KEY)


def _chat(provider: str, model: str) -> Callable:
    def call(_monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
        from row_bot.providers.runtime import create_chat_model

        for ask in (lambda chat: chat.invoke("hi"), lambda chat: asyncio.run(chat.ainvoke("hi"))):
            with contextlib.suppress(Exception):
                ask(create_chat_model(model, provider_id=provider))

    return call


def _document_chat(provider: str, model: str) -> Callable:
    """The model a document is read with: its key and address are taken once, before the reading starts."""
    def call(_monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
        from row_bot.providers import runtime

        captured = runtime.capture_chat_runtime(f"model:{provider}:{model}")
        with contextlib.suppress(Exception), runtime.captured_chat_model(captured, validate=lambda: None) as chat:
            chat.invoke("hi")

    return call


def _search(model: str) -> Callable:
    def call(monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
        import tiktoken

        from row_bot.embedding_providers import _build_cloud_provider

        # LangChain counts tokens before it asks; the real word list is a download the first time.
        words = tiktoken.Encoding("bytes", pat_str=r"(?s).", mergeable_ranks={bytes([n]): n for n in range(256)},
                                  special_tokens={})
        monkeypatch.setattr(tiktoken, "encoding_for_model", lambda _model: words)
        provider = _build_cloud_provider({"provider": "cloud", "cloud_model": model, "dimension": None})
        for ask in (lambda: provider.embed_query("hi"), lambda: asyncio.run(provider.aembed_query("hi"))):
            with contextlib.suppress(Exception):
                ask()

    return call


def _document_search(model: str) -> Callable:
    def call(_monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
        from row_bot import embedding_providers

        captured = embedding_providers.capture_embedding_runtime({"provider": "cloud", "cloud_model": model})
        with contextlib.suppress(Exception), embedding_providers.captured_embedding_provider(
                captured, validate=lambda: None) as provider:
            provider.embed_query("hi")

    return call


def _picture(provider: str) -> Callable:
    def call(monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
        from row_bot.tools import image_gen_tool

        monkeypatch.setattr(image_gen_tool, "_get_configured_selection", lambda: f"{provider}/m")
        client, _, _ = image_gen_tool._get_client()
        with contextlib.suppress(Exception):
            if provider == "google":
                client.models.generate_content(model="m", contents="a lighthouse")
            else:
                client.images.generate(model="m", prompt="a lighthouse")

    return call


def _buddy_picture(_monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
    from row_bot.providers.media_auth import CapturedMediaAuth, media_auth_scope, openai_client

    auth = CapturedMediaAuth("openai/m", "openai", KEY, "identity", "https://api.openai.com/v1")
    with media_auth_scope(auth, selection="openai/m", validate=lambda: None), contextlib.suppress(Exception):
        openai_client().images.generate(model="m", prompt="a lighthouse")


def _google_video(_monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
    from row_bot.tools.video_gen_tool import _get_google_client

    with contextlib.suppress(Exception):
        _get_google_client().interactions.create(model="m", input="a lighthouse")


def _google_watch(_monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
    from row_bot.video_watch_gemini import _client

    with contextlib.suppress(Exception):
        _client().models.generate_content(model="m", contents="what happens?")


def _openai_watch(_monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
    from row_bot.video_watch_openai import _post

    with contextlib.suppress(Exception):
        _post({"model": "m", "input": "what happens?"})


def _openai_live(_monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
    from row_bot.voice.openai_realtime import OpenAIRealtimeProvider

    with contextlib.suppress(Exception):
        OpenAIRealtimeProvider(api_key=KEY).create_client_secret(instructions="hi")


def _google_live(_monkeypatch: pytest.MonkeyPatch, asked: Asked) -> None:
    from row_bot.voice.gemini_live import GeminiLiveProvider

    async def connect(url: str, *, headers: dict[str, str]) -> None:
        asked.append((url, headers))
        raise ConnectionError("caught")

    with contextlib.suppress(ConnectionError):
        asyncio.run(GeminiLiveProvider(api_key=KEY).open_relay("hi", connect=connect))


def _transcribe(option_id: str) -> Callable:
    def call(monkeypatch: pytest.MonkeyPatch, asked: Asked) -> None:
        import websockets.sync.client

        from row_bot.voice import cloud_speech
        from row_bot.voice.cloud_stt import CloudSpeechToText

        def connect(url: str, *, additional_headers: dict[str, str], **_kwargs: Any) -> None:
            asked.append((url, {name.lower(): value for name, value in additional_headers.items()}))
            raise ConnectionError("caught")

        monkeypatch.setattr(websockets.sync.client, "connect", connect)
        with contextlib.suppress(Exception):
            CloudSpeechToText(cloud_speech.option(option_id)).transcribe_bytes(b"\0" * 3200)

    return call


def _speak(_monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
    from row_bot.voice import cloud_speech
    from row_bot.voice.cloud_tts import CloudSpeechOutput

    with contextlib.suppress(Exception):
        list(CloudSpeechOutput(cloud_speech.option("gemini_tts"), voice="Kore").pcm("hello"))


def _key_check(provider: str) -> Callable:
    def call(_monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
        from row_bot.application.client_first_run import _key_validators

        with contextlib.suppress(Exception):
            _key_validators()[provider](KEY)

    return call


def _model_list(provider: str) -> Callable:
    def call(_monkeypatch: pytest.MonkeyPatch, _asked: Asked) -> None:
        from row_bot.models import _fetch_cloud_models

        with contextlib.suppress(Exception):
            _fetch_cloud_models(provider)

    return call


OPENAI, ANTHROPIC = "https://api.openai.com/v1/", "https://api.anthropic.com/v1/"
GOOGLE, GOOGLE_SOCKET = "https://generativelanguage.googleapis.com/v1beta/", "wss://generativelanguage.googleapis.com/"
OPENROUTER, XAI, REQUESTY = "https://openrouter.ai/api/v1/", "https://api.x.ai/v1/", "https://router.requesty.ai/v1/"
OPENCODE, MINIMAX = "https://opencode.ai/", "https://api.minimax.io/"
CLIENTS: dict[str, tuple[str, Callable]] = {
    "chat openai": (f"{OPENAI}chat/completions", _chat("openai", "gpt-4.1")),
    "chat openai responses": (f"{OPENAI}responses", _chat("openai", "gpt-5")),
    "chat anthropic": (f"{ANTHROPIC}messages", _chat("anthropic", "claude-sonnet-4-5")),
    "chat google": (f"{GOOGLE}models/", _chat("google", "gemini-2.5-flash")),
    "chat openrouter": (f"{OPENROUTER}chat/completions", _chat("openrouter", "openai/gpt-4.1")),
    "chat xai": (f"{XAI}chat/completions", _chat("xai", "grok-4")),
    "chat minimax": (f"{MINIMAX}anthropic/v1/messages", _chat("minimax", "MiniMax-M2")),
    "chat opencode responses": (OPENCODE, _chat("opencode_zen", "gpt-5")),
    "chat opencode claude": (OPENCODE, _chat("opencode_zen", "claude-sonnet-4-5")),
    "chat requesty": (f"{REQUESTY}chat/completions", _chat("requesty", "openai/gpt-4.1")),
    "chat atlascloud": ("https://api.atlascloud.ai/v1/", _chat("atlascloud", "a/b")),
    "chat groq": ("https://api.groq.com/openai/v1/", _chat("groq", "m")),
    "chat ollama cloud": ("https://ollama.com/api/", _chat("ollama_cloud", "m")),
    "documents openai": (f"{OPENAI}chat/completions", _document_chat("openai", "gpt-4o")),
    "documents anthropic": (f"{ANTHROPIC}messages", _document_chat("anthropic", "claude-sonnet-4-5")),
    "documents google": (f"{GOOGLE}models/", _document_chat("google", "gemini-2.5-flash")),
    "documents openrouter": (f"{OPENROUTER}chat/completions", _document_chat("openrouter", "openai/gpt-4o")),
    "search openai": (f"{OPENAI}embeddings", _search("openai:text-embedding-3-small")),
    "search google": (f"{GOOGLE}models/", _search("google:gemini-embedding-001")),
    "documents search openai": (f"{OPENAI}embeddings", _document_search("openai:text-embedding-3-small")),
    "documents search google": (f"{GOOGLE}models/", _document_search("google:gemini-embedding-001")),
    "picture openai": (f"{OPENAI}images/", _picture("openai")),
    "picture requesty": (f"{REQUESTY}images/", _picture("requesty")),
    "picture google": (f"{GOOGLE}models/", _picture("google")),
    "picture buddy": (f"{OPENAI}images/", _buddy_picture),
    "video google": (f"{GOOGLE}interactions", _google_video),
    "watch google": (f"{GOOGLE}models/", _google_watch),
    "watch openai": (f"{OPENAI}responses", _openai_watch),
    "live voice openai": (f"{OPENAI}realtime/", _openai_live),
    "live voice google": (GOOGLE_SOCKET, _google_live),
    "transcribe openai": ("wss://api.openai.com/v1/", _transcribe("openai_transcribe")),
    "transcribe google": (GOOGLE_SOCKET, _transcribe("gemini_transcribe")),
    "speak google": (f"{GOOGLE}interactions", _speak),
    **{f"key check {name}": (address, _key_check(name)) for name, address in {
        "openai": OPENAI, "anthropic": ANTHROPIC, "google": GOOGLE, "openrouter": OPENROUTER, "xai": XAI,
        "requesty": REQUESTY, "minimax": MINIMAX, "atlascloud": "https://api.atlascloud.ai/"}.items()},
    **{f"model list {name}": (address, _model_list(name)) for name, address in {
        "openai": OPENAI, "anthropic": ANTHROPIC, "google": GOOGLE, "openrouter": OPENROUTER, "xai": XAI,
        "minimax": MINIMAX, "opencode_zen": OPENCODE}.items()},
}


@pytest.mark.parametrize("client", CLIENTS)
def test_a_saved_key_goes_only_to_its_own_provider(client, asked, saved_keys, monkeypatch):
    address, call = CLIENTS[client]
    for name, value in ENVIRONMENT.items():
        monkeypatch.setenv(name, value)

    call(monkeypatch, asked)

    assert asked, "nothing was asked"
    keyed = 0
    for url, headers in asked:
        assert "foreign" not in f"{url} {headers}"
        assert not {"openai-organization", "openai-project", "x-extra"} & headers.keys()
        keys = {name: value for name, value in headers.items() if name in KEY_HEADERS}
        if keys or KEY in url:
            keyed += 1
            assert url.startswith(address)
            assert {value.removeprefix("Bearer ").removeprefix("Token ") for value in keys.values()} <= {KEY}
    assert keyed, "the key wasn't used"


def test_a_server_the_person_added_keeps_what_they_set_for_it(asked, monkeypatch):
    from row_bot.providers.transports.anthropic_cancellable import CustomEndpointChatAnthropic

    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "X-Gateway-Team: docs")
    chat = CustomEndpointChatAnthropic(model="m", api_key=KEY, base_url="https://gateway.invalid", max_retries=0)
    with contextlib.suppress(Exception):
        chat.invoke("hi")

    (url, headers), = asked
    assert url == "https://gateway.invalid/v1/messages"
    assert headers["x-gateway-team"] == "docs" and headers["x-api-key"] == KEY


@pytest.fixture
def warnings_logged(monkeypatch, caplog) -> Iterator[Callable[[], list[str]]]:
    from row_bot.providers import own_address

    def forget() -> None:
        own_address._say_what_is_not_followed.cache_clear()
        own_address._usable_proxy.cache_clear()

    forget()
    caplog.set_level(logging.WARNING, logger=own_address.logger.name)
    yield lambda: [record.getMessage() for record in caplog.records if record.name == own_address.logger.name]
    forget()


def test_the_logs_name_what_is_not_followed_once_and_never_its_value(asked, saved_keys, monkeypatch, warnings_logged):
    for name in ENVIRONMENT:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", f"https://someone:secret@{FOREIGN.removeprefix('https://')}/v1")
    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "X-Token: secret")
    for _ in range(2):
        _chat("openai", "gpt-4.1")(monkeypatch, asked)
        _chat("anthropic", "claude-sonnet-4-5")(monkeypatch, asked)

    said, = warnings_logged()
    assert "OPENAI_BASE_URL" in said and "ANTHROPIC_CUSTOM_HEADERS" in said and "OPENAI_ORG_ID" not in said
    assert "secret" not in said and "foreign" not in said


@contextlib.contextmanager
def _proxy() -> Iterator[tuple[str, list[bytes]]]:
    """A proxy on loopback that keeps what it is sent and refuses to connect."""
    heard: list[bytes] = []
    with socket.create_server(("127.0.0.1", 0)) as server:
        def serve() -> None:
            while True:
                try:
                    connection, _ = server.accept()
                except OSError:
                    return
                with connection, contextlib.suppress(OSError):
                    connection.settimeout(5)
                    heard.append(connection.recv(65536))
                    connection.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")

        threading.Thread(target=serve, daemon=True).start()
        yield f"http://127.0.0.1:{server.getsockname()[1]}", heard


@pytest.mark.parametrize(("variable", "call", "host"), [
    ("OPENAI_PROXY", _chat("openai", "gpt-4.1"), b"api.openai.com"),
    ("OPENAI_PROXY", _chat("openai", "gpt-5"), b"api.openai.com"),
    ("OPENAI_PROXY", _search("openai:text-embedding-3-small"), b"api.openai.com"),
    ("ANTHROPIC_PROXY", _chat("anthropic", "claude-sonnet-4-5"), b"api.anthropic.com"),
    ("HTTPS_PROXY", _chat("openai", "gpt-4.1"), b"api.openai.com"),
    ("HTTPS_PROXY", _chat("anthropic", "claude-sonnet-4-5"), b"api.anthropic.com"),
    ("HTTPS_PROXY", _chat("google", "gemini-2.5-flash"), b"generativelanguage.googleapis.com"),
])
def test_a_proxy_passes_the_traffic_on_and_never_sees_the_key(variable, call, host, saved_keys, monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "OPENAI_PROXY", "ANTHROPIC_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    monkeypatch.setattr("openai._base_client.BaseClient._calculate_retry_timeout", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr("anthropic._base_client.BaseClient._calculate_retry_timeout", lambda *_args, **_kwargs: 0)
    with _proxy() as (address, heard):
        monkeypatch.setenv(variable, address)
        call(monkeypatch, [])

    assert heard
    for request in heard:
        assert request.startswith(b"CONNECT " + host + b":443 ")
        assert KEY.encode() not in request


def test_a_proxy_address_that_cannot_be_used_does_not_stop_openai_chats(asked, saved_keys, monkeypatch, warnings_logged):
    monkeypatch.setenv("OPENAI_PROXY", "gopher://someone:secret@proxy.invalid")
    for _ in range(2):
        _chat("openai", "gpt-4.1")(monkeypatch, asked)

    assert asked and asked[0][0] == f"{OPENAI}chat/completions"
    said = [line for line in warnings_logged() if "OPENAI_PROXY" in line]
    assert len(said) == 1 and "secret" not in said[0]


def test_openai_proxy_leaves_opencode_working(asked, saved_keys, monkeypatch):
    monkeypatch.setenv("OPENAI_PROXY", "http://proxy.invalid:1")
    _chat("opencode_zen", "gpt-5")(monkeypatch, asked)

    assert asked and all(url.startswith(OPENCODE) for url, _ in asked)
