"""A custom endpoint whose API format is Anthropic's, from the form to a chat, and a server without a model list.

A small gateway on loopback speaks Messages: it lists its models or not, checks the key in the header it reads it
from, calls the check's tool and streams. Nothing leaves the machine.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from row_bot.application import provider_configuration_controls as controls
from row_bot.providers import auth_store, config, custom, runtime
from row_bot.providers.readiness import evaluate_agent_readiness
from tests.subsystem.providers import test_provider_configuration_controls as configuration
from tests.subsystem.providers import test_provider_settings_controls as fixtures

store = fixtures.store
pytestmark = pytest.mark.subsystem
command, execute = configuration.command, configuration.execute

KEY = "gateway-key"
MODEL = "team-sonnet"
PROVIDER = "custom_openai_gateway"


def _events(*events: dict[str, Any]) -> bytes:
    return b"".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode() for event in events)


def _reply(body: dict[str, Any]) -> list[dict[str, Any]]:
    """The blocks this model answers with: the check's tool when it is offered one, else words."""
    if body.get("tools"):
        return [{"type": "tool_use", "id": "toolu_1", "name": body["tools"][0]["name"], "input": {"value": "ok"}}]
    said = body["messages"][-1]["content"]
    seen = isinstance(said, list) and any(part["type"] == "image" for part in said)
    return [{"type": "text", "text": "red" if seen else "Hello from Messages."}]


@contextmanager
def _gateway(*, lists: bool = True, key_header: str = "x-api-key") -> Iterator[SimpleNamespace]:
    asked: list[tuple[str, dict[str, Any]]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            return

        def _send(self, status: int, body: bytes, kind: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _refused(self) -> bool:
            own = {"x-api-key": KEY, "Authorization": f"Bearer {KEY}"}[key_header]
            other = "Authorization" if key_header == "x-api-key" else "x-api-key"
            if self.headers.get(key_header) == own and self.headers.get(other) is None:
                return False
            self._send(401, b"{}")
            return True

        def do_GET(self) -> None:  # noqa: N802
            asked.append((self.path, {}))
            if self._refused():
                return
            if not lists or self.path != "/v1/models":
                return self._send(404, b"{}")
            self._send(200, json.dumps({"data": [{"type": "model", "id": MODEL, "display_name": "Sonnet"}]}).encode())

        def do_POST(self) -> None:  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            asked.append((self.path, body))
            if self._refused():
                return
            if self.path != "/v1/messages" or not self.headers.get("anthropic-version") or not body.get("max_tokens"):
                return self._send(404, b"{}")
            blocks = _reply(body)
            message = {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"],
                       "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 3, "output_tokens": 2}}
            if not body.get("stream"):
                return self._send(200, json.dumps({**message, "content": blocks, "stop_reason": "end_turn"}).encode())
            events: list[dict[str, Any]] = [{"type": "message_start", "message": {**message, "content": []}}]
            for index, block in enumerate(blocks):
                tool = block["type"] == "tool_use"
                delta = ({"type": "input_json_delta", "partial_json": json.dumps(block["input"])} if tool
                         else {"type": "text_delta", "text": block["text"]})
                events += [{"type": "content_block_start", "index": index,
                            "content_block": {**block, **({"input": {}} if tool else {"text": ""})}},
                           {"type": "content_block_delta", "index": index, "delta": delta},
                           {"type": "content_block_stop", "index": index}]
            events += [{"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                        "usage": {"output_tokens": 2}}, {"type": "message_stop"}]
            self._send(200, _events(*events), "text/event-stream")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_address[1]}", asked=asked)
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(autouse=True)
def own_store(store) -> None:
    """Each test's own configuration and keys."""


def _fields(url: str, **changes: Any) -> dict[str, Any]:
    return {"endpoint_id": "gateway", "display_name": "Company gateway", "base_url": url, "api_format": "anthropic",
            "auth_required": True, **changes}


def _create(url: str, **changes: Any) -> None:
    execute(command("provider.endpoint.create", _fields(url, **changes)))
    auth_store.replace_provider_api_key(PROVIDER, KEY)


def _act(operation: str) -> None:
    execute(command(f"provider.endpoint.{operation}", {"endpoint_id": "gateway"}))


@pytest.mark.parametrize("key_header", ["x-api-key", "Authorization"])
@pytest.mark.parametrize("path", ["", "/v1"], ids=["address", "address with /v1"])
def test_a_gateway_with_anthropics_format_is_checked_and_chats(key_header, path):
    with _gateway(key_header=key_header) as gateway:
        _create(gateway.url + path, anthropic_key_header=key_header, vision_mode="on")
        _act("probe")

        [saved] = controls.read_provider_configuration().items
        assert (saved.probe_state, saved.model_count, saved.transport) == ("agent_ready", 1, "anthropic_messages")
        assert (saved.fields.api_format, saved.fields.anthropic_key_header) == ("anthropic", key_header)
        probe = custom.custom_probe_for_model("gateway", MODEL)
        assert (probe["streaming_ok"], probe["streaming_tool_calling"], probe["vision_ok"]) == (True, True, True)
        assert evaluate_agent_readiness(f"model:{PROVIDER}:{MODEL}", refresh_provider_status=False).ready

        gateway.asked.clear()
        chat = runtime.create_chat_model(MODEL, provider_id=PROVIDER)
        said = "".join(chunk.text for chunk in chat.stream([SystemMessage("Be brief."), HumanMessage("Hi")]))
        assert said == "Hello from Messages."
        captured = runtime.capture_chat_runtime(f"model:{PROVIDER}:{MODEL}")
        with runtime.captured_chat_model(captured, validate=lambda: None) as reader:
            assert reader.invoke([HumanMessage("Hi")]).text == "Hello from Messages."
    assert [path for path, _ in gateway.asked] == ["/v1/messages", "/v1/messages"]
    assert gateway.asked[0][1]["system"]


def test_the_gateways_own_request_fields_are_sent():
    with _gateway() as gateway:
        _create(gateway.url, extra_body_json='{"metadata": {"user_id": "docs-team"}}')
        runtime.create_chat_model(MODEL, provider_id=PROVIDER).invoke("Hi")

    assert gateway.asked[-1][1]["metadata"] == {"user_id": "docs-team"}


def test_a_model_the_sdk_does_not_know_has_room_to_write_a_file():
    with _gateway() as gateway:
        _create(gateway.url, context_window=200_000)
        _act("refresh")
        assert runtime.create_chat_model(MODEL, provider_id=PROVIDER).max_tokens == 16_000
        execute(command("provider.endpoint.save", _fields(gateway.url, context_window=32_768)))
        _act("refresh")
        assert runtime.create_chat_model(MODEL, provider_id=PROVIDER).max_tokens == 8_192


@pytest.mark.parametrize("api_format", ["openai", "anthropic"])
def test_a_server_without_a_model_list_takes_the_names_the_person_types(api_format):
    with _gateway(lists=False) as gateway:
        _create(gateway.url, api_format=api_format, anthropic_key_header="x-api-key",
                **({"auth_required": False} if api_format == "openai" else {}))
        if api_format == "openai":  # This gateway answers only its own key: a 404 is what matters here.
            custom.save_custom_endpoint({**custom.get_custom_endpoint("gateway"), "headers": {"x-api-key": KEY}})
        for operation in ("refresh", "probe"):
            with pytest.raises(config.ProviderConfigError) as refused:
                _act(operation)
            assert refused.value.code == "endpoint_no_model_list"

        [saved] = controls.read_provider_configuration().items
        execute(command("provider.endpoint.save", {**_fields(gateway.url, api_format=api_format),
                                                   "auth_required": saved.fields.auth_required,
                                                   "model_names": [MODEL, " team-haiku ", MODEL]}))
        _act("refresh")
    assert [model["id"] for model in custom.get_custom_endpoint("gateway")["models"]] == [MODEL, "team-haiku"]


def test_typed_names_join_the_servers_own_list_and_can_be_taken_away():
    with _gateway() as gateway:
        _create(gateway.url, model_names=["team-haiku", MODEL])
        _act("refresh")
        assert [model["id"] for model in custom.get_custom_endpoint("gateway")["models"]] == [MODEL, "team-haiku"]
        execute(command("provider.endpoint.save", _fields(gateway.url)))
        _act("refresh")
        assert [model["id"] for model in custom.get_custom_endpoint("gateway")["models"]] == [MODEL]


def test_the_format_stays_as_it_was_added():
    _create("https://gateway.invalid")
    with pytest.raises(config.ProviderConfigError) as refused:
        execute(command("provider.endpoint.save", _fields("https://gateway.invalid", api_format="openai")))
    assert refused.value.code == "provider_endpoint_identity_conflict"


def test_an_endpoint_saved_by_row_bot_run_keeps_its_format_when_it_is_edited():
    for name, transport, shown in (("a", "openai_responses", "openai"), ("b", "anthropic_messages", "anthropic")):
        custom.save_custom_endpoint({"id": name, "base_url": "https://gateway.invalid/v1", "transport": transport})
        [saved] = [item for item in controls.read_provider_configuration().items if item.fields.endpoint_id == name]
        assert saved.fields.api_format == shown
        execute(command("provider.endpoint.save", {
            "endpoint_id": name, "display_name": "Renamed", "base_url": saved.fields.base_url, "api_format": shown,
            "execution_location": saved.fields.execution_location}))
        assert custom.get_custom_endpoint(name)["transport"] == transport


def test_an_endpoint_saved_before_the_choice_keeps_sending_its_key_as_it_did():
    old = {"id": "gateway", "base_url": "", "transport": "anthropic_messages", "api_key_header": "Authorization",
           "auth_required": True}
    with _gateway(key_header="x-api-key") as gateway:
        custom.save_custom_endpoint({**old, "base_url": gateway.url})
        auth_store.replace_provider_api_key(PROVIDER, KEY)
        custom.declare_endpoint_model("gateway", MODEL)

        assert runtime.create_chat_model(MODEL, provider_id=PROVIDER).invoke("Hi").text == "Hello from Messages."
    [saved] = controls.read_provider_configuration().items
    assert saved.fields.anthropic_key_header == "x-api-key"


def test_a_chat_is_prepared_as_anthropic_takes_it():
    from row_bot.agent import _provider_uses_anthropic_messages

    _create("https://gateway.invalid")
    custom.save_custom_endpoint({"id": "office", "base_url": "https://office.invalid/v1"})

    assert _provider_uses_anthropic_messages(PROVIDER, MODEL)
    assert not _provider_uses_anthropic_messages("custom_openai_office", MODEL)
