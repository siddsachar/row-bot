"""The OpenAI-compatible providers that are rows in one table (5.3.3 PR 3)."""
from __future__ import annotations

from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

import httpx
from langchain_core.messages import HumanMessage
import pytest

import row_bot.models as models
import row_bot.providers.auth_store as auth_store
import row_bot.providers.runtime as runtime
from row_bot.providers.auth_store import PROVIDER_API_KEY_ENV
from row_bot.providers.catalog import get_provider_definition, provider_billing
from row_bot.providers.models import AuthMethod
from row_bot.providers.presets import PRESETS, model_infos_from_catalog
from row_bot.providers.readiness import evaluate_agent_readiness


class _Response:
    def __init__(self, payload, status_code: int = 200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("refused", request=httpx.Request("GET", "https://x.test"),
                                        response=httpx.Response(self.status_code))

    def json(self):
        return self.payload


@pytest.fixture
def cloud_cache():
    saved = dict(models._cloud_model_cache)
    models._cloud_model_cache.clear()
    yield models._cloud_model_cache
    models._cloud_model_cache.clear()
    models._cloud_model_cache.update(saved)


def _serve(monkeypatch, provider_id: str, payload, status_code: int = 200) -> dict:
    """Give ``provider_id`` a key and answer its model list with ``payload``."""
    seen: dict = {}

    def fake_get(url, **kwargs):
        seen["url"], seen["headers"] = url, dict(kwargs.get("headers") or {})
        return _Response(payload, status_code)

    monkeypatch.setattr(auth_store, "get_provider_secret",
                        lambda provider, *args: f"{provider}-key" if provider == provider_id else "")
    monkeypatch.setattr(httpx, "get", fake_get)
    return seen


def _snapshot(provider_id: str, model_id: str) -> dict:
    return models._cloud_model_cache[f"model:{provider_id}:{model_id}"]["capabilities_snapshot"]


def test_every_preset_is_a_keyed_provider_with_its_own_key_and_billing():
    for preset in PRESETS.values():
        definition = get_provider_definition(preset.id)
        assert definition is not None and definition.display_name == preset.name
        assert definition.auth_methods == (AuthMethod.API_KEY,)
        assert definition.base_url == preset.base_url
        assert PROVIDER_API_KEY_ENV[preset.id] == preset.key_env
        assert provider_billing(preset.id) in {"pay_per_use", "credits"}
    assert len({preset.key_env for preset in PRESETS.values()}) == len(PRESETS)


def test_a_keyed_preset_is_listed_among_configured_providers(monkeypatch):
    monkeypatch.setattr(runtime, "is_provider_available", lambda provider_id: provider_id == "groq")

    assert "groq" in runtime.list_configured_provider_ids()
    assert "deepseek" not in runtime.list_configured_provider_ids()


def test_a_bare_model_list_lists_chat_models_with_tools_and_the_preset_context(monkeypatch, cloud_cache):
    seen = _serve(monkeypatch, "deepseek", {"object": "list", "data": [
        {"id": "deepseek-chat", "object": "model", "owned_by": "deepseek"},
        {"id": "deepseek-reasoner", "object": "model", "owned_by": "deepseek"},
    ]})

    assert models.fetch_cloud_models("deepseek") == 2
    assert seen["url"] == "https://api.deepseek.com/models"
    assert seen["headers"]["Authorization"] == "Bearer deepseek-key"
    assert _snapshot("deepseek", "deepseek-chat")["tool_calling"] is True
    # An alias models.dev doesn't name: unknown, never a guessed 128K that could cap it (I33).
    assert models.get_cloud_model_context("model:deepseek:deepseek-chat") == 0


def test_a_list_that_names_capabilities_is_believed_including_what_it_leaves_out(monkeypatch, cloud_cache):
    _serve(monkeypatch, "mistral", {"data": [
        {"id": "mistral-large-latest", "max_context_length": 131_072,
         "capabilities": {"completion_chat": True, "function_calling": True, "vision": True}},
        {"id": "open-mistral-nemo", "max_context_length": 131_072,
         "capabilities": {"completion_chat": True, "function_calling": False}},
        {"id": "mistral-embed", "capabilities": {"completion_chat": False}},
    ]})

    assert models.fetch_cloud_models("mistral") == 2
    large = _snapshot("mistral", "mistral-large-latest")
    assert large["tool_calling"] is True and "image" in large["input_modalities"]
    assert _snapshot("mistral", "open-mistral-nemo")["tool_calling"] is False
    assert models.get_cloud_model_context("model:mistral:mistral-large-latest") == 131_072


@pytest.mark.parametrize(("provider_id", "payload", "tools", "no_tools", "context"), [
    # Together answers with a bare list and types its models; only "chat" ones chat.
    ("together", [
        {"id": "meta-llama/Llama-3.3-70B-Instruct-Turbo", "type": "chat", "context_length": 131_072},
        {"id": "meta-llama/Llama-3-8b-hf", "type": "language", "context_length": 8_192},
        {"id": "BAAI/bge-large-en-v1.5", "type": "embedding"},
    ], "meta-llama/Llama-3.3-70B-Instruct-Turbo", None, 131_072),
    # Vercel's tags say which models call tools; its "language" type is chat.
    ("vercel", {"data": [
        {"id": "openai/gpt-5", "type": "language", "context_window": 400_000, "tags": ["tool-use", "vision"]},
        {"id": "perplexity/sonar", "type": "language", "context_window": 127_000, "tags": []},
        {"id": "openai/text-embedding-3-small", "type": "embedding"},
    ]}, "openai/gpt-5", "perplexity/sonar", 400_000),
    # Hugging Face's router lists each model's providers and what each supports.
    ("huggingface", {"data": [
        {"id": "openai/gpt-oss-120b", "providers": [
            {"provider": "cerebras", "context_length": 131_072, "supports_tools": True},
            {"provider": "novita", "context_length": 65_536},
        ]},
        {"id": "google/gemma-2-2b-it", "providers": [{"provider": "nebius", "context_length": 8_192}]},
    ]}, "openai/gpt-oss-120b", "google/gemma-2-2b-it", 131_072),
    # Groq's list carries speech models beside the chat ones.
    ("groq", {"data": [
        {"id": "llama-3.3-70b-versatile", "context_window": 131_072},
        {"id": "whisper-large-v3", "context_window": 448},
    ]}, "llama-3.3-70b-versatile", None, 131_072),
])
def test_each_list_shape_gives_the_chat_models_and_their_tools(
    monkeypatch, cloud_cache, provider_id, payload, tools, no_tools, context,
):
    _serve(monkeypatch, provider_id, payload)

    assert models.fetch_cloud_models(provider_id) == (2 if no_tools else 1)
    assert _snapshot(provider_id, tools)["tool_calling"] is True
    assert models.get_cloud_model_context(f"model:{provider_id}:{tools}") == context
    if no_tools:
        assert _snapshot(provider_id, no_tools)["tool_calling"] is False
    listed = {key for key in cloud_cache if key.startswith(f"model:{provider_id}:")}
    assert not any("embed" in key or "whisper" in key or "Llama-3-8b-hf" in key for key in listed)


def test_orcarouter_lists_the_models_it_serves_through_the_openai_api(monkeypatch, cloud_cache):
    seen = _serve(monkeypatch, "orcarouter", {"data": [
        {"id": "openai/gpt-5", "object": "model", "owned_by": "openai", "supported_endpoint_types": ["openai"]},
        {"id": "anthropic/claude-sonnet-4.6", "object": "model", "owned_by": "anthropic",
         "supported_endpoint_types": ["anthropic", "openai"]},
        {"id": "anthropic/claude-only", "object": "model", "owned_by": "anthropic",
         "supported_endpoint_types": ["anthropic"]},
        {"id": "openai/text-embedding-3-small", "object": "model", "owned_by": "openai",
         "supported_endpoint_types": ["openai"]},
    ]})

    assert models.fetch_cloud_models("orcarouter") == 2
    assert seen["url"] == "https://api.orcarouter.ai/v1/models"
    assert seen["headers"] == {"Authorization": "Bearer orcarouter-key"}
    listed = {key for key in cloud_cache if key.startswith("model:orcarouter:")}
    assert listed == {"model:orcarouter:openai/gpt-5", "model:orcarouter:anthropic/claude-sonnet-4.6"}
    assert get_provider_definition("orcarouter").risk_label == "third_party_router"


def test_martllm_reads_its_tools_vision_and_context_fields(monkeypatch, cloud_cache):
    # The row shape MartLLM's /v1/models answers: every row is "type": "chat", with its own flags.
    seen = _serve(monkeypatch, "martllm", {"object": "list", "data": [
        {"id": "google/gemini-3-flash", "object": "model", "type": "chat", "context_length": 1_000_000,
         "supports_tools": True, "supports_vision": True, "input_modalities": ["text", "image"]},
        {"id": "nousresearch/hermes-text", "object": "model", "type": "chat", "context_length": 131_072,
         "supports_tools": False, "supports_vision": False, "input_modalities": ["text"]},
        {"id": "meta-llama/llama-guard-4-12b", "object": "model", "type": "chat", "context_length": 163_840,
         "supports_tools": False, "supports_vision": False},
    ]})

    assert models.fetch_cloud_models("martllm") == 2
    assert seen["url"] == "https://api.martllm.com/v1/models"
    assert seen["headers"] == {"Authorization": "Bearer martllm-key"}
    seeing = _snapshot("martllm", "google/gemini-3-flash")
    assert seeing["tool_calling"] is True and "image" in seeing["input_modalities"]
    assert models.get_cloud_model_context("model:martllm:google/gemini-3-flash") == 1_000_000
    text_only = _snapshot("martllm", "nousresearch/hermes-text")
    assert text_only["tool_calling"] is False and "image" not in text_only["input_modalities"]
    assert "model:martllm:meta-llama/llama-guard-4-12b" not in cloud_cache
    assert get_provider_definition("martllm").risk_label == "third_party_router"


def test_trustedrouter_reads_modalities_and_parameters_and_gets_only_the_bearer_header(monkeypatch, cloud_cache):
    # The row shape TrustedRouter's /v1/models answers: no type; what a model takes and answers in is under
    # "architecture", and what a request may carry under "supported_parameters".
    def row(model_id, inputs, outputs, parameters, context):
        return {"id": model_id, "name": model_id.rsplit("/", 1)[-1], "context_length": context,
                "architecture": {"input_modalities": inputs, "output_modalities": outputs},
                "supported_parameters": parameters}

    seen = _serve(monkeypatch, "trustedrouter", {"data": [
        row("openai/gpt-5-mini", ["text", "image"], ["text"], ["tools", "max_tokens"], 400_000),
        row("trustedrouter/socrates-1.0", ["text"], ["text"], ["max_tokens"], 1_048_576),
        row("baai/bge-m3-multi", ["text"], ["embeddings"], [], 8_192),
        row("fireworks/rune", ["text"], ["decision"], [], 8_192),
        row("example/film", ["text"], ["video"], [], None),
    ]})

    assert models.fetch_cloud_models("trustedrouter") == 2
    assert seen["url"] == "https://api.trustedrouter.com/v1/models"
    assert seen["headers"] == {"Authorization": "Bearer trustedrouter-key"}
    listed = {key for key in cloud_cache if key.startswith("model:trustedrouter:")}
    assert listed == {"model:trustedrouter:openai/gpt-5-mini", "model:trustedrouter:trustedrouter/socrates-1.0"}
    seeing = _snapshot("trustedrouter", "openai/gpt-5-mini")
    assert seeing["tool_calling"] is True and "image" in seeing["input_modalities"]
    assert models.get_cloud_model_context("model:trustedrouter:openai/gpt-5-mini") == 400_000
    text_only = _snapshot("trustedrouter", "trustedrouter/socrates-1.0")
    assert text_only["tool_calling"] is False and "image" not in text_only["input_modalities"]
    assert get_provider_definition("trustedrouter").risk_label == "third_party_router"


def test_aiapi_network_lists_text_models_and_reads_their_features(monkeypatch, cloud_cache):
    # The row shape AI API's /v1/models answers: every row has a type, and a text model names what it can do.
    def row(model_id, kind, context=None, **more):
        return {"id": model_id, "object": "model", "created": 0, "owned_by": "Lab", "name": f"{model_id} name",
                "lab": "Lab", "type": kind, **({"context_length": context} if context else {}), **more}

    seen = _serve(monkeypatch, "aiapi_network", {"object": "list", "data": [
        row("maker-chat-1", "text", 200_000, features=["tools", "reasoning", "vision"]),
        row("maker-writer-1", "text", 32_000, features=[]),
        row("maker-chat-2", "text", 64_000),
        row("maker-draw-1", "image"),
        row("maker-film-1", "video"),
        row("maker-voice-1", "audio"),
        row("maker-vectors-1", "embeddings"),
    ]})

    assert models.fetch_cloud_models("aiapi_network") == 3
    assert seen["url"] == "https://api.aiapi.network/v1/models"
    assert seen["headers"] == {"Authorization": "Bearer aiapi_network-key"}
    listed = {key for key in cloud_cache if key.startswith("model:aiapi_network:")}
    assert listed == {f"model:aiapi_network:{name}" for name in ("maker-chat-1", "maker-writer-1", "maker-chat-2")}
    seeing = _snapshot("aiapi_network", "maker-chat-1")
    assert seeing["tool_calling"] is True and "image" in seeing["input_modalities"]
    assert models.get_cloud_model_context("model:aiapi_network:maker-chat-1") == 200_000
    text_only = _snapshot("aiapi_network", "maker-writer-1")
    assert text_only["tool_calling"] is False and "image" not in text_only["input_modalities"]
    assert get_provider_definition("aiapi_network").risk_label == "third_party_router"


@pytest.mark.parametrize("provider_id", sorted(set(PRESETS) - {"aiapi_network"}))
def test_no_other_list_is_read_by_aiapi_networks_features(provider_id):
    row = {"id": "maker/chat-1", "context_length": 131_072}

    plain = model_infos_from_catalog(PRESETS[provider_id], {"data": [row]})

    for features in (["vision"], [], None, "tools"):
        assert model_infos_from_catalog(PRESETS[provider_id], {"data": [{**row, "features": features}]}) == plain


def test_an_aiapi_network_chat_goes_to_its_own_address_with_its_own_key(monkeypatch):
    for name, value in {"OPENAI_API_KEY": "other-key", "OPENAI_BASE_URL": "https://other.test/v1",
                        "OPENAI_ORG_ID": "other-org", "OPENAI_PROJECT_ID": "other-project",
                        "OPENAI_CUSTOM_HEADERS": "Authorization: Bearer other-key"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(runtime, "get_provider_secret", lambda provider_id, *args: "aiapi_network-key")
    sent: list[httpx.Request] = []

    def send(client, request, **kwargs):
        sent.append(request)
        return httpx.Response(200, request=request, json={
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
        })

    monkeypatch.setattr(httpx.Client, "send", send)
    runtime.create_chat_model("model:aiapi_network:glm-5.3-flash").invoke([HumanMessage(content="hi")])

    assert str(sent[-1].url) == "https://api.aiapi.network/v1/chat/completions"
    headers = {name.lower(): value for name, value in sent[-1].headers.items()}
    assert headers["authorization"] == "Bearer aiapi_network-key"
    assert not [name for name, value in headers.items() if "other" in value]


# Fields only TrustedRouter's list is read by, as another list might carry them: saying the opposite of the row's
# own fields, missing, or in a shape nobody expects.
@pytest.mark.parametrize("extra", [
    {"architecture": {"input_modalities": ["text", "image"], "output_modalities": ["image"]},
     "supported_parameters": ["temperature"]},
    {"architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
     "supported_parameters": []},
    {"architecture": None, "supported_parameters": None},
    {"architecture": "transformer", "supported_parameters": {"tools": True}},
], ids=["no-tools-no-text", "sees-images", "null", "odd"])
@pytest.mark.parametrize("provider_id", sorted(set(PRESETS) - {"trustedrouter"}))
def test_no_other_list_is_read_by_trustedrouters_fields(monkeypatch, provider_id, extra):
    from row_bot.providers import capability_catalog

    catalogue = {name: {"known/reader-1": {"context": 64_000, "output": ["text"], "tool_call": True},
                        "maker/chat-1": {"context": 32_000, "output": ["text"], "tool_call": False}}
                 for name in set(capability_catalog.PROVIDERS.values())}
    monkeypatch.setattr(capability_catalog, "_catalogue", lambda: catalogue)
    # A row that says nothing more, one the catalogue knows, and each list's own way to describe a model.
    rows = [
        {"id": "maker/chat-1", "context_length": 131_072},
        {"id": "known/reader-1"},
        {"id": "maker/chat-2", "capabilities": {"completion_chat": True, "function_calling": True}},
        {"id": "maker/chat-3", "tags": ["tool-use"]},
        {"id": "maker/chat-4", "providers": [{"supports_tools": True, "context_length": 8_192}]},
        {"id": "maker/chat-5", "supports_tools": True, "supports_vision": True},
        {"id": "maker/chat-6", "supported_endpoint_types": ["openai"]},
    ]
    preset = PRESETS[provider_id]

    plain = model_infos_from_catalog(preset, {"data": rows})

    assert plain and model_infos_from_catalog(preset, {"data": [{**row, **extra} for row in rows]}) == plain


@pytest.mark.parametrize("silent", [
    {},
    {"architecture": None, "supported_parameters": None},
    {"architecture": {"input_modalities": None, "output_modalities": []}, "supported_parameters": []},
    {"architecture": ["text"], "supported_parameters": "tools"},
    {"architecture": {"output_modalities": [None]}, "supported_parameters": [{"name": "tools"}]},
])
def test_a_trustedrouter_row_that_doesnt_say_is_a_chat_model_like_any_other_presets(silent):
    [listed] = model_infos_from_catalog(PRESETS["trustedrouter"], {"data": [{"id": "maker/chat-1", **silent}]})
    [plain] = model_infos_from_catalog(PRESETS["orcarouter"], {"data": [{"id": "maker/chat-1"}]})

    assert listed == replace(plain, provider_id="trustedrouter")


def test_a_program_started_for_the_agent_gets_no_presets_key():
    from row_bot.api_keys import child_environment

    keys = {preset.key_env: "made-up-key" for preset in PRESETS.values()}

    assert not set(keys) & set(child_environment({**keys, "LANG": "C"}))


def test_a_hosted_row_bot_reads_a_presets_key_from_its_environment(monkeypatch):
    for preset in PRESETS.values():
        monkeypatch.setenv(preset.key_env, f"{preset.id}-hosted-key")

    for preset in PRESETS.values():
        assert auth_store.get_provider_secret(preset.id) == f"{preset.id}-hosted-key"
        assert runtime.is_provider_available(preset.id)


@pytest.fixture
def router_server(monkeypatch):
    """TrustedRouter's and MartLLM's API as a server on this computer that refuses, or breaks off, every chat."""
    answer: dict = {}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            if answer.get("status"):
                body = json.dumps({"error": {"message": answer["message"], "code": answer["status"]}}).encode()
                self.send_response(answer["status"])
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            event = b'data: {"choices": [{"index": 0, "delta": {"content": "Half a"}}]}\n\n'
            self.wfile.write(b"%x\r\n%s\r\n" % (len(event), event))
            self.close_connection = True  # No last chunk: the line breaks in the middle of the reply.

        def log_message(self, *args):
            return

    from row_bot.providers.transports import openai_compatible

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    for provider_id in ("trustedrouter", "martllm"):
        monkeypatch.setitem(PRESETS, provider_id, replace(
            PRESETS[provider_id], base_url=f"http://127.0.0.1:{server.server_address[1]}/v1"))
    monkeypatch.setattr(openai_compatible, "BUSY_WAITS_S", ())
    monkeypatch.setattr(runtime, "get_provider_secret", lambda provider_id, *args: "sk-made-up-0123456789abcdef")
    try:
        yield answer
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


@pytest.mark.parametrize(("answer", "said"), [
    ({"status": 401, "message": "Invalid API key sk-made-up-0123456789abcdef"}, "API key"),
    ({"status": 402, "message": "Insufficient credits"}, "Out of credits"),
    ({"status": 429, "message": "Rate limit exceeded"}, "Rate limit reached"),
    ({"status": 404, "message": "No such model: maker/gone"}, "No such model: maker/gone"),
    ({}, "closed the streaming connection before the reply finished"),
], ids=["key", "credit", "rate", "model", "broken"])
def test_a_router_that_refuses_or_breaks_off_is_said_plainly_and_never_with_the_key(router_server, answer, said):
    from row_bot.agent import _friendly_api_error
    from row_bot.application.turn_failure import failure_reason

    router_server.update(answer)
    reasons = {}
    for provider_id in ("trustedrouter", "martllm"):
        with pytest.raises(Exception) as failure:
            for _chunk in runtime.create_chat_model(f"model:{provider_id}:maker/chat-1").stream([HumanMessage("hi")]):
                pass
        reasons[provider_id] = failure_reason(_friendly_api_error(str(failure.value), f"model:{provider_id}:maker/chat-1"))

    assert said in reasons["trustedrouter"] and "0123456789abcdef" not in reasons["trustedrouter"]
    assert reasons["trustedrouter"] == reasons["martllm"].replace("MartLLM", "TrustedRouter")


def test_a_trustedrouter_chat_request_says_nothing_about_the_app(monkeypatch):
    monkeypatch.setattr(runtime, "get_provider_secret", lambda provider_id, *args: "trustedrouter-key")
    sent: list[httpx.Request] = []

    def send(client, request, **kwargs):
        sent.append(request)
        return httpx.Response(200, request=request, json={
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
        })

    monkeypatch.setattr(httpx.Client, "send", send)
    runtime.create_chat_model("model:trustedrouter:openai/gpt-5-mini").invoke([HumanMessage(content="hi")])

    assert str(sent[-1].url) == "https://api.trustedrouter.com/v1/chat/completions"
    headers = {name.lower(): value for name, value in sent[-1].headers.items()}
    assert headers["authorization"] == "Bearer trustedrouter-key"
    assert not {"x-title", "http-referer", "referer", "origin"} & headers.keys()
    assert "row" not in headers.get("user-agent", "").lower()


def test_a_failed_list_keeps_the_saved_models(monkeypatch, cloud_cache):
    cloud_cache["model:groq:llama-3.3-70b-versatile"] = {"provider": "groq", "label": "Llama", "ctx": 131_072}
    _serve(monkeypatch, "groq", {"error": "busy"}, status_code=503)

    assert models.fetch_cloud_models("groq") == 0
    assert "model:groq:llama-3.3-70b-versatile" in cloud_cache


def test_a_listed_model_with_tools_is_agent_ready_and_one_without_is_not(monkeypatch, cloud_cache):
    _serve(monkeypatch, "vercel", {"data": [
        {"id": "openai/gpt-5", "type": "language", "context_window": 400_000, "tags": ["tool-use"]},
        {"id": "perplexity/sonar", "type": "language", "context_window": 127_000, "tags": []},
    ]})
    models.fetch_cloud_models("vercel")

    ready = evaluate_agent_readiness("model:vercel:openai/gpt-5", status={"configured": True})
    not_ready = evaluate_agent_readiness("model:vercel:perplexity/sonar", status={"configured": True})

    assert ready.ready, ready.errors
    assert not not_ready.ready
    assert not_ready.tool_calling is False


def test_a_preset_model_runs_on_the_compatible_transport_with_its_key(monkeypatch):
    monkeypatch.setattr(runtime, "get_provider_secret", lambda provider_id, *args: "groq-key")

    model = runtime.create_chat_model("model:groq:llama-3.3-70b-versatile")

    assert type(model).__name__ == "ChatOpenAICompatible"
    assert model.model_name == "llama-3.3-70b-versatile"
    assert model.base_url == "https://api.groq.com/openai/v1"
    assert model.endpoint["provider_id"] == "groq"


def test_a_preset_model_without_a_key_says_where_to_add_one(monkeypatch):
    monkeypatch.setattr(runtime, "get_provider_secret", lambda provider_id, *args: "")

    with pytest.raises(ValueError, match="Groq API key not configured"):
        runtime.create_chat_model("model:groq:llama-3.3-70b-versatile")


def test_a_captured_preset_runtime_calls_the_preset_with_its_key(monkeypatch, cloud_cache):
    _serve(monkeypatch, "cerebras", {"data": [{"id": "gpt-oss-120b", "context_length": 131_072}]})
    models.fetch_cloud_models("cerebras")
    monkeypatch.setattr(runtime, "get_provider_secret", lambda provider_id, *args: "cerebras-key")

    sent: list[httpx.Request] = []

    def send(client, request, **kwargs):
        sent.append(request)
        return httpx.Response(200, request=request, json={
            "id": "c1", "object": "chat.completion", "model": "gpt-oss-120b",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "ready"}}],
        })

    monkeypatch.setattr(httpx.Client, "send", send)

    captured = runtime.capture_chat_runtime("model:cerebras:gpt-oss-120b")
    with runtime.captured_chat_model(captured, validate=lambda: None) as model:
        reply = model.invoke([HumanMessage(content="Say ready.")])

    assert reply.content == "ready"
    assert str(sent[-1].url) == "https://api.cerebras.ai/v1/chat/completions"
    assert sent[-1].headers["Authorization"] == "Bearer cerebras-key"



def _sent_messages(monkeypatch, model_ref: str) -> list[dict]:
    import json
    from langchain_core.messages import SystemMessage

    monkeypatch.setattr(runtime, "get_provider_secret", lambda provider_id, *args: "key")
    sent: list[httpx.Request] = []

    def send(client, request, **kwargs):
        sent.append(request)
        return httpx.Response(200, request=request, json={
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
        })

    monkeypatch.setattr(httpx.Client, "send", send)
    runtime.create_chat_model(model_ref).invoke([
        SystemMessage(content="Rules"), SystemMessage(content="Tools"), HumanMessage(content="hi"),
    ])
    return json.loads(sent[-1].content)["messages"]


def test_cerebras_gets_one_system_message_first_because_its_templates_refuse_a_second(monkeypatch):
    assert _sent_messages(monkeypatch, "model:cerebras:qwen-3.8-27b") == [
        {"role": "system", "content": "Rules\n\nTools"}, {"role": "user", "content": "hi"},
    ]


def test_other_presets_keep_row_bots_system_messages_as_they_are(monkeypatch):
    roles = [message["role"] for message in _sent_messages(monkeypatch, "model:groq:openai/gpt-oss-120b")]
    assert roles == ["system", "system", "user"]

@pytest.mark.parametrize(("status_code", "state"), [(200, "valid"), (401, "invalid"), (503, "unreachable")])
def test_first_run_checks_a_preset_key_against_its_model_list(monkeypatch, status_code, state):
    from row_bot.application.client_first_run import check_provider_key

    seen = _serve(monkeypatch, "moonshot", {"data": []}, status_code=status_code)

    result = check_provider_key("moonshot", "sk-synthetic-moonshot-key")

    assert seen["url"] == "https://api.moonshot.ai/v1/models"
    assert seen["headers"]["Authorization"] == "Bearer sk-synthetic-moonshot-key"
    assert result["state"] == state


@pytest.mark.parametrize(("status_code", "state"), [(200, "valid"), (401, "invalid"), (503, "unreachable")])
def test_first_run_checks_a_trustedrouter_key_where_a_wrong_one_is_refused(monkeypatch, status_code, state):
    from row_bot.application.client_first_run import check_provider_key

    # Its model list is public, so it answers a wrong key too.
    seen = _serve(monkeypatch, "trustedrouter", {"data": {}}, status_code=status_code)

    result = check_provider_key("trustedrouter", "sk-synthetic-trustedrouter-key")

    assert seen["url"] == "https://api.trustedrouter.com/v1/key"
    assert seen["headers"]["Authorization"] == "Bearer sk-synthetic-trustedrouter-key"
    assert result["state"] == state


def test_mistral_lists_each_model_once_not_once_per_alias(monkeypatch, cloud_cache):
    _serve(monkeypatch, "mistral", {"data": [
        {"id": "codestral-2508", "name": "codestral-2508", "capabilities": {"completion_chat": True}},
        {"id": "codestral-latest", "name": "codestral-2508", "capabilities": {"completion_chat": True}},
        {"id": "mistral-code-latest", "name": "codestral-2508", "capabilities": {"completion_chat": True}},
        {"id": "voxtral-small-2507", "name": "Voxtral Small Transcribe", "capabilities": {"completion_chat": True}},
    ]})

    models.fetch_cloud_models("mistral")

    assert sorted(cloud_cache) == ["model:mistral:codestral-2508"]


def test_qwens_image_makers_and_single_purpose_models_stay_out_of_the_chat_list(monkeypatch, cloud_cache):
    ids = ["qwen3.8-max", "qwen-image-2.0", "wan2.7-image", "z-image-turbo", "qwen-mt-flash",
           "qwen3-livetranslate-flash", "tongyi-tingwu-slp", "qwen-vl-ocr-2025-11-20"]
    _serve(monkeypatch, "dashscope", {"data": [{"id": model_id} for model_id in ids]})
    monkeypatch.setattr(models, "_dashscope_media_model_infos", lambda *args: [])

    models.fetch_cloud_models("dashscope")

    assert sorted(cloud_cache) == ["model:dashscope:qwen3.8-max"]


def test_fireworks_models_read_by_their_name_not_their_path(monkeypatch, cloud_cache):
    _serve(monkeypatch, "fireworks", {"data": [{"id": "accounts/fireworks/models/kimi-k3"},
                                               {"id": "accounts/fireworks/routers/kimi-k3-fast"}]})

    models.fetch_cloud_models("fireworks")

    assert cloud_cache["model:fireworks:accounts/fireworks/models/kimi-k3"]["label"] == "kimi-k3"
    assert cloud_cache["model:fireworks:accounts/fireworks/routers/kimi-k3-fast"]["label"] == "kimi-k3-fast (router)"


def test_nvidia_lists_only_the_chat_models_its_catalogue_still_has(monkeypatch, cloud_cache):
    """I12: NVIDIA's list types nothing and keeps retired models; models.dev's catalogue of it decides."""
    from row_bot.providers import capability_catalog

    catalogue = {"nvidia": {
        "nvidia/nemotron-3.5-lightning-30b-a3b": {"context": 262144, "output": ["text"], "tool_call": True},
        "google/gemma-4-31b-it": {"context": 256000, "output": ["text"], "tool_call": True, "vision": True},
        "nvidia/nemotron-3.5-content-safety": {"context": 128000, "output": ["text"], "tool_call": False},
        "nvidia/cosmos-transfer2_5-2b": {"context": 0, "output": ["video"], "tool_call": False},
    }}
    monkeypatch.setattr(capability_catalog, "_catalogue", lambda: catalogue)
    _serve(monkeypatch, "nvidia", {"data": [{"id": model_id, "object": "model"} for model_id in (
        "nvidia/nemotron-3.5-lightning-30b-a3b", "google/gemma-4-31b-it", "nvidia/nemotron-3.5-content-safety",
        "nvidia/cosmos-transfer2_5-2b", "adept/fuyu-8b", "google/deplot", "meta/llama2-70b",
    )]})

    models.fetch_cloud_models("nvidia")

    assert sorted(cloud_cache) == ["model:nvidia:google/gemma-4-31b-it",
                                   "model:nvidia:nvidia/nemotron-3.5-lightning-30b-a3b"]
