import json
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from row_bot.providers.custom import custom_endpoint_profile
from row_bot.providers.reasoning import ReasoningCapabilities, ReasoningRequestPlan, ReasoningSelection
from row_bot.providers.tool_protocol import format_validation_retry_result
from row_bot.providers.transports.openai_compatible import ChatOpenAICompatible


class _Response:
    status_code = 200
    text = "{}"

    def __init__(self, payload=None):
        self._payload = payload or {"choices": [{"message": {"content": "hello"}}]}

    def json(self):
        return self._payload


class _Client:
    def __init__(self):
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return _Response()


class _StreamResponse:
    status_code = 200
    text = ""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        yield b'data: {"choices":[{"delta":{"reasoning_content":"thinking"}}]}'
        yield b'data: {"choices":[{"delta":{"content":"answer"}}]}'
        yield b"data: [DONE]"


class _StreamingClient(_Client):
    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _StreamResponse()


class _FailingStreamResponse:
    status_code = 200
    text = ""

    def __init__(self, exc: Exception, *lines: bytes):
        self.exc = exc
        self.lines = lines

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        yield from self.lines
        raise self.exc


class _RetryingStreamingClient(_Client):
    def __init__(self, exc: Exception, *first_lines: bytes, always_fail: bool = False):
        super().__init__()
        self.exc = exc
        self.first_lines = first_lines
        self.always_fail = always_fail

    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        if len(self.calls) == 1 or self.always_fail:
            return _FailingStreamResponse(self.exc, *self.first_lines)
        return _StreamResponse()


class _TextStreamResponse:
    status_code = 200
    text = ""

    def __init__(self, *parts: str):
        self.parts = parts

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        for part in self.parts:
            yield ("data: " + json.dumps({"choices": [{"delta": {"content": part}}]})).encode("utf-8")
        yield b"data: [DONE]"


class _TextStreamingClient(_Client):
    def __init__(self, *parts: str):
        super().__init__()
        self.parts = parts

    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _TextStreamResponse(*self.parts)


class _EmptyStreamResponse:
    status_code = 200
    text = ""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        yield b"data: [DONE]"


class _EmptyStreamingClient(_Client):
    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _EmptyStreamResponse()


class _ToolStreamResponse:
    status_code = 200
    text = ""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        yield b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"lookup"}}]}}]}'
        yield b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{\\"q\\":"}}]}}]}'
        yield b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"x\\"}"}}]}}]}'
        yield b"data: [DONE]"


class _ToolStreamingClient(_Client):
    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _ToolStreamResponse()


class _InterleavedToolStreamResponse:
    status_code = 200
    text = ""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        yield b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_a","type":"function","function":{"name":"first","arguments":"{\\"a\\":"}},{"index":1,"id":"call_b","type":"function","function":{"name":"second","arguments":"{\\"b\\":"}}]}}]}'
        yield b'data: {"choices":[{"delta":{"tool_calls":[{"index":1,"function":{"arguments":"2}"}},{"index":0,"function":{"arguments":"1}"}}]}}]}'
        yield b"data: [DONE]"


class _InterleavedToolStreamingClient(_Client):
    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _InterleavedToolStreamResponse()


class _MalformedToolStreamResponse:
    status_code = 200
    text = ""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        yield b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{\\"category\\":\\"overview\\"}"}}]}}]}'
        yield b"data: [DONE]"


class _MalformedToolStreamingClient(_Client):
    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _MalformedToolStreamResponse()


class _NativeAndReasoningToolStreamResponse:
    status_code = 200
    text = ""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        yield b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"lookup","arguments":"{}"}}]}}]}'
        yield b'data: {"choices":[{"delta":{"reasoning_content":"<tool_call><function=row_bot_status><parameter=category>tools</parameter></function></tool_call>"}}]}'
        yield b"data: [DONE]"


class _NativeAndReasoningToolStreamingClient(_Client):
    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _NativeAndReasoningToolStreamResponse()


class _ReasoningTextToolStreamResponse:
    status_code = 200
    text = ""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        yield b'data: {"choices":[{"delta":{"reasoning_content":"I should retry.\\n<tool_call>\\n<function=row_bot_status>\\n<parameter=category>\\ntools\\n</parameter>\\n</function>\\n</tool_call>"}}]}'
        yield b"data: [DONE]"


class _ReasoningTextToolStreamingClient(_Client):
    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _ReasoningTextToolStreamResponse()


class _UnknownReasoningTextToolStreamResponse:
    status_code = 200
    text = ""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        yield b'data: {"choices":[{"delta":{"reasoning_content":"<tool_call><function=unknown_tool><parameter=value>x</parameter></function></tool_call>"}}]}'
        yield b"data: [DONE]"


class _UnknownReasoningTextToolStreamingClient(_Client):
    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _UnknownReasoningTextToolStreamResponse()


class _ReasoningOnlyStreamResponse:
    status_code = 200
    text = ""

    def __init__(self, reasoning: str):
        self.reasoning = reasoning

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        payload = {
            "choices": [{
                "delta": {
                    "reasoning_content": self.reasoning,
                }
            }]
        }
        yield f"data: {json.dumps(payload)}".encode("utf-8")
        yield b"data: [DONE]"


class _ReasoningOnlyStreamingClient(_Client):
    def __init__(self, reasoning: str):
        super().__init__()
        self.reasoning = reasoning

    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _ReasoningOnlyStreamResponse(self.reasoning)


class _UnreadErrorStreamResponse:
    status_code = 400

    @property
    def text(self):
        raise RuntimeError("Attempted to access streaming response content")

    def json(self):
        raise RuntimeError("response body has not been read")

    def read(self):
        return b'{"error":{"message":"prompt exceeds context window"}}'

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        return iter(())


class _UnreadErrorStreamingClient(_Client):
    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _UnreadErrorStreamResponse()


class _AnthropicTextStreamResponse:
    status_code = 200
    text = ""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        yield b'data: {"type":"message_start","message":{"id":"msg_1","type":"message"}}'
        yield b'data: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}'
        yield b'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"hel"}}'
        yield b'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"lo"}}'
        yield b'data: {"type":"content_block_stop","index":0}'
        yield b'data: {"type":"message_stop"}'


class _AnthropicTextStreamingClient(_Client):
    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _AnthropicTextStreamResponse()


class _AnthropicToolStreamResponse:
    status_code = 200
    text = ""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        yield b'data: {"type":"message_start","message":{"id":"msg_1","type":"message"}}'
        yield b'data: {"type":"content_block_start","index":1,"content_block":{"type":"tool_use","id":"toolu_1","name":"lookup","input":{}}}'
        yield b'data: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"{\\"q\\":"}}'
        yield b'data: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"\\"x\\"}"}}'
        yield b'data: {"type":"content_block_stop","index":1}'
        yield b'data: {"type":"message_delta","delta":{"stop_reason":"tool_use","stop_sequence":null}}'
        yield b'data: {"type":"message_stop"}'


class _AnthropicToolStreamingClient(_Client):
    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _AnthropicToolStreamResponse()


class _AnthropicEmptyStreamResponse:
    status_code = 200
    text = ""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def iter_lines(self):
        yield b'data: {"type":"message_start","message":{"id":"msg_1","type":"message"}}'
        yield b'data: {"type":"message_stop"}'


class _AnthropicEmptyStreamingClient(_Client):
    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        return _AnthropicEmptyStreamResponse()


class _ReasoningResponse(_Response):
    def __init__(self):
        super().__init__({
            "choices": [{
                "message": {
                    "content": "hello",
                    "reasoning_content": "thinking",
                },
            }],
        })


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        (None, 900.0),
        ("720", 720.0),
        ("not-a-timeout", 900.0),
    ],
)
def test_openai_compatible_transport_uses_granular_configurable_read_timeout(
    monkeypatch,
    configured,
    expected,
):
    if configured is None:
        monkeypatch.delenv("ROW_BOT_OPENAI_COMPATIBLE_READ_TIMEOUT", raising=False)
    else:
        monkeypatch.setenv("ROW_BOT_OPENAI_COMPATIBLE_READ_TIMEOUT", configured)
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:8000/v1",
        http_client=client,
    )

    model.invoke([HumanMessage(content="hi")])

    timeout = client.calls[0][1]["timeout"]
    assert model.timeout == expected
    assert timeout.connect == 10.0
    assert timeout.read == expected
    assert timeout.write == 120.0
    assert timeout.pool == 10.0


def test_openai_compatible_transport_moves_system_messages_first():
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:8000/v1",
        endpoint={"system_message_mode": "system_first", "message_content_mode": "string_text"},
        http_client=client,
    )

    model.invoke([HumanMessage(content="hi"), SystemMessage(content="rules")])

    body = client.calls[0][1]["json"]
    assert body["messages"] == [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": "hi"},
    ]


def test_openai_compatible_string_text_keeps_text_only_content_as_string():
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"message_content_mode": "string_text"},
        http_client=client,
    )

    model.invoke([HumanMessage(content=[{"type": "text", "text": "hello"}, {"type": "text", "text": " world"}])])

    body = client.calls[0][1]["json"]
    assert body["messages"][0]["content"] == "hello world"


def test_openai_compatible_string_text_preserves_multimodal_content():
    client = _Client()
    data_url = "data:image/png;base64,abc123"
    model = ChatOpenAICompatible(
        model_name="qwen-vl",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"message_content_mode": "string_text"},
        http_client=client,
    )

    model.invoke([HumanMessage(content=[
        {"type": "text", "text": "describe"},
        {"type": "image_url", "image_url": data_url},
    ])])

    content = client.calls[0][1]["json"]["messages"][0]["content"]
    assert content == [
        {"type": "text", "text": "describe"},
        {"type": "image_url", "image_url": {"url": data_url}},
    ]


@pytest.mark.parametrize("profile", ["lmstudio", "llama_cpp"])
def test_openai_compatible_profile_preserves_image_blocks(profile):
    client = _Client()
    endpoint = custom_endpoint_profile(profile)
    endpoint["provider_id"] = f"custom_openai_{profile}"
    model = ChatOpenAICompatible(
        model_name="qwen-vl",
        base_url="http://127.0.0.1:1234/v1",
        endpoint=endpoint,
        http_client=client,
    )

    model.invoke([HumanMessage(content=[
        {"type": "text", "text": "read this"},
        {"type": "input_image", "image": {"url": "data:image/jpeg;base64,abc123"}},
    ])])

    content = client.calls[0][1]["json"]["messages"][0]["content"]
    assert isinstance(content, list)
    assert content[1] == {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,abc123"}}


def test_openai_compatible_generic_string_text_custom_endpoint_preserves_images():
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="generic-vl",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_generic", "message_content_mode": "string_text"},
        http_client=client,
    )

    model.invoke([HumanMessage(content=[
        {"type": "text", "text": "what is this?"},
        {"type": "input_image", "image_url": "data:image/png;base64,abc123"},
    ])])

    content = client.calls[0][1]["json"]["messages"][0]["content"]
    assert content == [
        {"type": "text", "text": "what is this?"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc123"}},
    ]


def test_openai_compatible_multimodal_logging_does_not_emit_base64(caplog):
    client = _StreamingClient()
    secret_b64 = "abc123SECRETBASE64"
    model = ChatOpenAICompatible(
        model_name="qwen-vl",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_lm-studio", "message_content_mode": "string_text"},
        http_client=client,
    )

    list(model.stream([HumanMessage(content=[
        {"type": "text", "text": "describe"},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{secret_b64}"}},
    ])]))

    assert secret_b64 not in caplog.text


def test_openai_compatible_transport_consolidates_multiple_system_messages():
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:8080/v1",
        endpoint={"system_message_mode": "system_first", "message_content_mode": "string_text"},
        http_client=client,
    )

    model.invoke([
        SystemMessage(content="Root rules"),
        HumanMessage(content="hi"),
        SystemMessage(content="Late context"),
        HumanMessage(content="continue"),
    ])

    body = client.calls[0][1]["json"]
    assert body["messages"] == [
        {"role": "system", "content": "Root rules\n\nLate context"},
        {"role": "user", "content": "hi"},
        {"role": "user", "content": "continue"},
    ]


def test_openai_compatible_transport_keeps_native_tool_history_for_custom_profiles():
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:8000/v1",
        endpoint={
            "system_message_mode": "system_first",
            "message_content_mode": "string_text",
            "tool_history_mode": "native_required",
            "drop_unsupported_params": True,
        },
        http_client=client,
    )

    model.invoke([
        HumanMessage(content="hi"),
        AIMessage(content="", tool_calls=[{"name": "lookup", "args": {"q": "x"}, "id": "call_1"}]),
        ToolMessage(content="result", tool_call_id="call_1"),
    ], tools=[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}])

    body = client.calls[0][1]["json"]
    assert "tools" in body
    assert body["messages"][1]["tool_calls"][0]["function"]["name"] == "lookup"
    assert body["messages"][-1] == {"role": "tool", "content": "result", "tool_call_id": "call_1"}


def test_atlascloud_anthropic_flattens_prior_tool_history_but_keeps_current_tools():
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="anthropic/claude-opus-4.8",
        base_url="https://api.atlascloud.ai/v1",
        endpoint={"provider_id": "atlascloud", "profile": "atlascloud"},
        http_client=client,
    )

    model.invoke(
        [
            HumanMessage(content="hi"),
            AIMessage(content="", tool_calls=[{"name": "lookup", "args": {"q": "x"}, "id": "call_1"}]),
            ToolMessage(content="result", name="lookup", tool_call_id="call_1"),
            HumanMessage(content="continue"),
        ],
        tools=[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}],
    )

    body = client.calls[0][1]["json"]
    assert "tools" in body
    assert body["tools"][0]["function"]["name"] == "lookup"
    assert "tool_calls" not in body["messages"][1]
    assert body["messages"][1] == {"role": "assistant", "content": ""}
    assert body["messages"][2] == {"role": "user", "content": "[Tool result from lookup]: result"}


def test_atlascloud_non_anthropic_preserves_native_tool_history():
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="openai/gpt-5.5",
        base_url="https://api.atlascloud.ai/v1",
        endpoint={"provider_id": "atlascloud", "profile": "atlascloud"},
        http_client=client,
    )

    model.invoke(
        [
            HumanMessage(content="hi"),
            AIMessage(content="", tool_calls=[{"name": "lookup", "args": {"q": "x"}, "id": "call_1"}]),
            ToolMessage(content="result", name="lookup", tool_call_id="call_1"),
        ],
        tools=[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}],
    )

    body = client.calls[0][1]["json"]
    assert body["messages"][1]["tool_calls"][0]["function"]["name"] == "lookup"
    assert body["messages"][2] == {"role": "tool", "content": "result", "tool_call_id": "call_1"}


def test_openai_compatible_transport_applies_runtime_context_param(monkeypatch):
    monkeypatch.setattr(
        "row_bot.models.get_context_policy",
        lambda model_name=None: SimpleNamespace(effective_limit_tokens=190_000),
    )
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:8080/v1",
        endpoint={
            "provider_id": "custom_openai_documented",
            "profile": "generic_openai",
            "supports_runtime_context_override": True,
            "context_param_name": "context_length",
        },
        http_client=client,
    )

    model.invoke([HumanMessage(content="hi")])

    body = client.calls[0][1]["json"]
    assert body["context_length"] == 190_000


def test_llamacpp_transport_never_sends_request_time_n_ctx(monkeypatch):
    monkeypatch.setattr(
        "row_bot.models.get_context_policy",
        lambda model_name=None: SimpleNamespace(effective_limit_tokens=190_000),
    )
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:8080/v1",
        endpoint={
            "provider_id": "custom_openai_llamacpp",
            "profile": "llama_cpp",
            "supports_runtime_context_override": True,
            "context_param_name": "n_ctx",
        },
        http_client=client,
    )

    model.invoke([HumanMessage(content="hi")])

    assert "n_ctx" not in client.calls[0][1]["json"]


def _llamacpp_model(client, **endpoint):
    return ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:8080/v1",
        endpoint={"provider_id": "custom_openai_llamacpp", "profile": "llama_cpp", **endpoint},
        http_client=client,
    )


def test_llamacpp_reply_has_an_output_limit():
    client = _Client()

    _llamacpp_model(client).invoke([HumanMessage(content="hi")])

    assert client.calls[0][1]["json"]["max_tokens"] == 32_768


def test_llamacpp_output_limit_yields_to_the_caller_and_the_endpoint():
    client = _Client()

    _llamacpp_model(client).invoke([HumanMessage(content="hi")], max_tokens=256)
    _llamacpp_model(client, extra_body={"max_tokens": 4096}).invoke([HumanMessage(content="hi")])

    assert [call[1]["json"]["max_tokens"] for call in client.calls] == [256, 4096]


def test_other_openai_compatible_profiles_send_no_output_limit():
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_lmstudio", "profile": "lmstudio"},
        http_client=client,
    )

    model.invoke([HumanMessage(content="hi")])

    assert "max_tokens" not in client.calls[0][1]["json"]


def test_documented_context_param_is_not_sent_when_capacity_is_unknown(monkeypatch):
    monkeypatch.setattr(
        "row_bot.models.get_context_policy",
        lambda model_name=None: SimpleNamespace(effective_limit_tokens=None),
    )
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:8080/v1",
        endpoint={
            "provider_id": "custom_openai_documented",
            "profile": "generic_openai",
            "supports_runtime_context_override": True,
            "context_param_name": "context_length",
        },
        http_client=client,
    )

    model.invoke([HumanMessage(content="hi")])

    assert "context_length" not in client.calls[0][1]["json"]


def test_openai_compatible_transport_preserves_reasoning_content():
    client = _Client()
    client.post = lambda url, **kwargs: _Response({
        "choices": [{
            "message": {
                "content": "hello",
                "reasoning_content": "thinking",
            },
        }],
    })
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_lm-studio"},
        http_client=client,
    )

    result = model.invoke([HumanMessage(content="hi")])

    assert result.content == "hello"
    assert result.additional_kwargs["reasoning_content"] == "thinking"


def test_openai_compatible_transport_replays_reasoning_only_when_endpoint_allows():
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_lm-studio", "supports_reasoning_replay": True},
        http_client=client,
    )

    model.invoke([
        AIMessage(content="", additional_kwargs={"reasoning_content": "native reasoning"}),
        HumanMessage(content="continue"),
    ])

    assistant = client.calls[0][1]["json"]["messages"][0]
    assert assistant["role"] == "assistant"
    assert assistant["content"] == ""
    assert assistant["reasoning_content"] == "native reasoning"


def test_openai_compatible_transport_does_not_replay_reasoning_when_endpoint_disallows():
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_generic", "supports_reasoning_replay": False},
        http_client=client,
    )

    model.invoke([
        AIMessage(content="hello", additional_kwargs={"reasoning_content": "native reasoning"}),
        HumanMessage(content="continue"),
    ])

    assistant = client.calls[0][1]["json"]["messages"][0]
    assert "reasoning_content" not in assistant


def test_openai_compatible_transport_reasoning_off_sets_template_flag():
    client = _Client()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_llamacpp",
            "profile": "llama_cpp",
            "reasoning_mode": "off",
            "extra_body": {"chat_template_kwargs": {"foo": "bar"}, "reasoning": True},
        },
        http_client=client,
    )

    model.invoke([HumanMessage(content="hi")])

    body = client.calls[0][1]["json"]
    assert body["chat_template_kwargs"] == {"foo": "bar", "enable_thinking": False}
    assert "reasoning" not in body


def test_openai_compatible_transport_streams_reasoning_chunks():
    client = _StreamingClient()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_lm-studio"},
        http_client=client,
    )

    chunks = list(model.stream([HumanMessage(content="hi")]))

    assert chunks[0].additional_kwargs["reasoning_content"] == "thinking"
    assert chunks[1].content == "answer"


@pytest.fixture
def no_real_waits(monkeypatch):
    from row_bot.providers.transports import openai_compatible

    waited: list[float] = []
    monkeypatch.setattr(openai_compatible, "_wait_unless_cancelled", lambda seconds, _scope: waited.append(seconds) or True)
    return waited


@pytest.mark.parametrize(
    "transport_error",
    [
        httpx.ReadTimeout("read timed out"),
        httpx.RemoteProtocolError("peer closed the stream"),
        # T3 (Terminal-Bench, 5 Dec): a network blip between the run and its endpoint ended two runs.
        httpx.ConnectError("[Errno 101] Network is unreachable"),
    ],
)
def test_openai_compatible_stream_retries_transport_failure_before_first_event(transport_error, no_real_waits):
    client = _RetryingStreamingClient(transport_error)
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_lm-studio"},
        http_client=client,
    )

    events = list(model._iter_stream_events({"stream": True, "messages": []}))

    assert len(client.calls) == 2
    assert [event["choices"][0]["delta"] for event in events] == [
        {"reasoning_content": "thinking"},
        {"content": "answer"},
    ]
    assert no_real_waits == [2.0], "asked again after a wait, not at once"


def test_a_server_on_this_computer_that_refuses_the_connection_fails_at_once(no_real_waits):
    """It isn't running: a wait doesn't bring it up, and the person hears so at once."""
    client = _RetryingStreamingClient(httpx.ConnectError("connection refused"))
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_lm-studio", "execution_location": "local"},
        http_client=client,
    )

    with pytest.raises(httpx.ConnectError):
        list(model._iter_stream_events({"stream": True, "messages": []}))
    assert len(client.calls) == 1 and no_real_waits == []


def test_openai_compatible_stream_does_not_retry_after_first_event(no_real_waits):
    first_event = b'data: {"choices":[{"delta":{"content":"partial"}}]}'
    client = _RetryingStreamingClient(httpx.ReadTimeout("read timed out"), first_event)
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_lm-studio"},
        http_client=client,
    )
    events = model._iter_stream_events({"stream": True, "messages": []})

    assert next(events)["choices"][0]["delta"] == {"content": "partial"}
    with pytest.raises(httpx.ReadTimeout):
        next(events)
    assert len(client.calls) == 1


def test_openai_compatible_stream_retries_end_after_the_waits(no_real_waits):
    from row_bot.providers.transports.openai_compatible import BUSY_WAITS_S

    client = _RetryingStreamingClient(httpx.ReadTimeout("read timed out"), always_fail=True)
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_lm-studio"},
        http_client=client,
    )

    with pytest.raises(httpx.ReadTimeout):
        list(model._iter_stream_events({"stream": True, "messages": []}))

    assert len(client.calls) == len(BUSY_WAITS_S) + 1
    assert no_real_waits == list(BUSY_WAITS_S)


def test_atlascloud_streams_visible_content_after_tool_result_with_tools_bound():
    client = _TextStreamingClient("final ", "answer")
    model = ChatOpenAICompatible(
        model_name="openai/gpt-5.5",
        base_url="https://api.atlascloud.ai/v1",
        endpoint={"provider_id": "atlascloud", "profile": "atlascloud"},
        http_client=client,
    )

    chunks = list(model.stream(
        [
            HumanMessage(content="what tools?"),
            AIMessage(content="", tool_calls=[{"name": "lookup", "args": {"q": "x"}, "id": "call_1"}]),
            ToolMessage(content="result", name="lookup", tool_call_id="call_1"),
        ],
        tools=[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}],
    ))

    visible = [str(chunk.content or "") for chunk in chunks if chunk.content]
    assert visible == ["final ", "answer"]
    assert client.calls[0][1]["json"]["stream"] is True
    assert len(client.calls) == 1


def test_a_custom_servers_answer_shows_as_it_is_written_with_tools_on():
    client = _TextStreamingClient("final ", "answer")
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True, "streaming_tool_calling": True},
        },
        http_client=client,
    )

    chunks = list(model.stream(
        [
            HumanMessage(content="what tools?"),
            AIMessage(content="", tool_calls=[{"name": "lookup", "args": {"q": "x"}, "id": "call_1"}]),
            ToolMessage(content="result", name="lookup", tool_call_id="call_1"),
        ],
        tools=[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}],
    ))

    visible = [str(chunk.content or "") for chunk in chunks if chunk.content]
    assert visible == ["final ", "answer"]
    assert client.calls[0][1]["json"]["stream"] is True
    assert len(client.calls) == 1


_CALL = "<tool_call><function=lookup><parameter=q>x</parameter></function></tool_call>"


@pytest.mark.parametrize(
    ("pieces", "visible", "calls"),
    [
        (["Let me look.\n", "<tool", "_call><function=lookup>", "<parameter=q>x</parameter></function></tool_call>",
          " It says 5."], ["Let me look.\n"], 1),
        (["It is 3 <", " 5, and ", "a <tool", "box>."], ["It is 3 ", "< 5, and ", "a ", "<toolbox>."], 0),
        (["Write `<tool_call>` ", "around it."], ["Write `", "<tool_call>` around it."], 0),
        (["It ends with <tool"], ["It ends with ", "<tool"], 0),
        (["\n", "\n", _CALL], [], 1),
        (["\n\n", "Hello."], ["\n\nHello."], 0),
    ],
)
def test_text_shows_as_it_comes_and_a_tool_call_written_into_it_never_does(pieces, visible, calls):
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_tools",
                  "last_probe": {"streaming_ok": True, "tool_calling": True, "streaming_tool_calling": True}},
        http_client=_TextStreamingClient(*pieces),
    )

    chunks = list(model.stream(
        [HumanMessage(content="look it up")],
        tools=[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}],
    ))

    assert [str(chunk.content) for chunk in chunks if chunk.content] == visible
    assert [call["name"] for chunk in chunks for call in chunk.tool_call_chunks] == ["lookup"] * calls


def test_atlascloud_anthropic_text_stream_is_parsed():
    client = _AnthropicTextStreamingClient()
    model = ChatOpenAICompatible(
        model_name="anthropic/claude-opus-4.8",
        base_url="https://api.atlascloud.ai/v1",
        endpoint={"provider_id": "atlascloud", "profile": "atlascloud"},
        http_client=client,
    )

    chunks = list(model.stream([HumanMessage(content="hi")]))

    assert [str(chunk.content or "") for chunk in chunks if chunk.content] == ["hel", "lo"]
    assert len(client.calls) == 1


def test_atlascloud_anthropic_tool_stream_is_parsed():
    client = _AnthropicToolStreamingClient()
    model = ChatOpenAICompatible(
        model_name="anthropic/claude-opus-4.8",
        base_url="https://api.atlascloud.ai/v1",
        endpoint={"provider_id": "atlascloud", "profile": "atlascloud"},
        http_client=client,
    )

    chunks = list(model.stream(
        [HumanMessage(content="lookup")],
        tools=[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}],
    ))

    tool_chunks = [chunk.tool_call_chunks[0] for chunk in chunks if chunk.tool_call_chunks]
    assert tool_chunks == [{
        "name": "lookup",
        "args": '{"q":"x"}',
        "id": "toolu_1",
        "index": 1,
        "type": "tool_call_chunk",
    }]
    assert len(client.calls) == 1


def test_atlascloud_anthropic_empty_stream_does_not_retry_non_stream():
    client = _AnthropicEmptyStreamingClient()
    model = ChatOpenAICompatible(
        model_name="anthropic/claude-opus-4.8",
        base_url="https://api.atlascloud.ai/v1",
        endpoint={"provider_id": "atlascloud", "profile": "atlascloud"},
        http_client=client,
    )

    with pytest.raises(RuntimeError, match="Skipped non-stream fallback"):
        list(model.stream([HumanMessage(content="hi")]))

    assert len(client.calls) == 1


def _garbled(text: str):
    """A server's answer that is not a model's: a web page, a proxy's note, or JSON of another shape."""
    return httpx.Response(200, text=text, request=httpx.Request("POST", "http://192.0.2.1/v1/chat/completions"))


@pytest.mark.parametrize("text", ["<html>It works!</html>", "", "[1, 2]"])
@pytest.mark.parametrize("streaming", [True, False])
def test_an_answer_that_is_not_a_models_says_so_and_names_the_server(text, streaming):
    client = _EmptyStreamingClient()
    client.post = lambda url, **kwargs: _garbled(text)
    model = ChatOpenAICompatible(
        model_name="qwen", base_url="http://192.0.2.1/v1", http_client=client,
        endpoint={"provider_id": "custom_openai_den", "display_name": "Den server", "last_probe": {"streaming_ok": True}})

    with pytest.raises(RuntimeError) as said:
        list(model.stream([HumanMessage(content="hi")])) if streaming else model.invoke([HumanMessage(content="hi")])

    assert str(said.value) == ("Den server answered with something Row-Bot can't read, not a model's reply. "
                               "Check its address in Settings › Models, then try again.")


def test_openai_compatible_transport_falls_back_when_probe_marks_streaming_bad():
    client = _Client()
    client.post = lambda url, **kwargs: client.calls.append((url, kwargs)) or _ReasoningResponse()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_lm-studio",
            "last_probe": {"streaming_ok": False},
        },
        http_client=client,
    )

    chunks = list(model.stream([HumanMessage(content="hi")]))

    body = client.calls[0][1]["json"]
    assert body["stream"] is False
    assert chunks[0].additional_kwargs["reasoning_content"] == "thinking"
    assert chunks[1].content == "hello"


def test_openai_compatible_transport_retries_empty_stream_with_non_stream():
    client = _EmptyStreamingClient()
    client.post = lambda url, **kwargs: client.calls.append((url, kwargs)) or _ReasoningResponse()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_lm-studio",
            "last_probe": {"streaming_ok": True},
        },
        http_client=client,
    )

    chunks = list(model.stream([HumanMessage(content="hi")]))

    stream_body = client.calls[0][1]["json"]
    fallback_body = client.calls[1][1]["json"]
    assert stream_body["stream"] is True
    assert fallback_body["stream"] is False
    assert chunks[0].additional_kwargs["reasoning_content"] == "thinking"
    assert chunks[1].content == "hello"


def test_openai_compatible_transport_streams_tool_call_chunks():
    client = _ToolStreamingClient()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True, "streaming_tool_calling": True},
        },
        http_client=client,
    )

    chunks = list(model.stream([HumanMessage(content="weather?")]))

    tool_chunks = [chunk for chunk in chunks if chunk.tool_call_chunks]
    assert tool_chunks[0].tool_call_chunks == [{
        "name": "lookup",
        "args": '{"q":"x"}',
        "id": "call_1",
        "index": 0,
        "type": "tool_call_chunk",
    }]
    assert len(tool_chunks) == 1
    assert "openai_call_0" not in json.dumps(tool_chunks[0].tool_call_chunks)


def test_openai_compatible_transport_assembles_interleaved_tool_call_chunks():
    client = _InterleavedToolStreamingClient()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True, "streaming_tool_calling": True},
        },
        http_client=client,
    )

    chunks = list(model.stream([HumanMessage(content="two tools")]))

    tool_chunks = [chunk.tool_call_chunks[0] for chunk in chunks if chunk.tool_call_chunks]
    assert tool_chunks == [
        {
            "name": "first",
            "args": '{"a":1}',
            "id": "call_a",
            "index": 0,
            "type": "tool_call_chunk",
        },
        {
            "name": "second",
            "args": '{"b":2}',
            "id": "call_b",
            "index": 1,
            "type": "tool_call_chunk",
        },
    ]


def test_openai_compatible_transport_drops_malformed_argument_only_tool_stream(caplog):
    client = _MalformedToolStreamingClient()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True, "streaming_tool_calling": True},
        },
        http_client=client,
    )

    chunks = list(model.stream([HumanMessage(content="bad tool stream")]))

    assert [chunk for chunk in chunks if chunk.tool_call_chunks] == []
    assert "dropped streamed tool call without name" in caplog.text


def test_openai_compatible_transport_tool_requests_fallback_when_streaming_tool_probe_false():
    client = _Client()
    client.post = lambda url, **kwargs: client.calls.append((url, kwargs)) or _Response({
        "choices": [{
            "message": {
                "content": "",
                "tool_calls": [{
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "lookup", "arguments": "{\"q\":\"x\"}"},
                }],
            },
        }],
    })
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True, "streaming_tool_calling": False},
        },
        http_client=client,
    )

    chunks = list(model.stream(
        [HumanMessage(content="lookup")],
        tools=[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}],
    ))

    assert client.calls[0][1]["json"]["stream"] is False
    assert chunks[0].tool_calls[0]["name"] == "lookup"


def test_openai_compatible_transport_does_not_reuse_other_models_streaming_probe():
    client = _Client()
    client.post = lambda url, **kwargs: client.calls.append((url, kwargs)) or _Response({
        "choices": [{"message": {"content": "fallback"}}],
    })
    model = ChatOpenAICompatible(
        model_name="model-b",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "id": "tools",
            "provider_id": "custom_openai_tools",
            "models": [{"model_id": "model-a"}, {"model_id": "model-b"}],
            "last_probe": {
                "model_id": "model-a",
                "streaming_ok": True,
                "tool_calling": True,
                "streaming_tool_calling": True,
            },
        },
        http_client=client,
    )

    chunks = list(model.stream(
        [HumanMessage(content="lookup")],
        tools=[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}],
    ))

    assert client.calls[0][1]["json"]["stream"] is False
    assert chunks[0].content == "fallback"


def test_openai_compatible_transport_tool_requests_fallback_when_streaming_tool_probe_missing():
    client = _Client()
    client.post = lambda url, **kwargs: client.calls.append((url, kwargs)) or _Response({
        "choices": [{
            "message": {
                "content": "",
                "tool_calls": [{
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "lookup", "arguments": "{}"},
                }],
            },
        }],
    })
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True},
        },
        http_client=client,
    )

    list(model.stream(
        [HumanMessage(content="lookup")],
        tools=[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}],
    ))

    assert client.calls[0][1]["json"]["stream"] is False


def test_openai_compatible_transport_plain_chat_streams_without_streaming_tool_probe():
    client = _StreamingClient()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True},
        },
        http_client=client,
    )

    chunks = list(model.stream([HumanMessage(content="hi")]))

    assert client.calls[0][1]["json"]["stream"] is True
    assert chunks[1].content == "answer"


def test_openai_compatible_transport_tool_requests_stream_when_streaming_tool_probe_true():
    client = _ToolStreamingClient()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True, "streaming_tool_calling": True},
        },
        http_client=client,
    )

    list(model.stream(
        [HumanMessage(content="lookup")],
        tools=[{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}],
    ))

    assert client.calls[0][1]["json"]["stream"] is True


def test_openai_compatible_transport_recovers_reasoning_text_tool_call():
    client = _ReasoningTextToolStreamingClient()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True, "streaming_tool_calling": True},
        },
        http_client=client,
    )

    chunks = list(model.stream([HumanMessage(content="what tools?")]))

    assert chunks[0].additional_kwargs["reasoning_content"].startswith("I should retry.")
    tool_chunks = [chunk for chunk in chunks if chunk.tool_call_chunks]
    assert tool_chunks[0].tool_call_chunks == [{
        "name": "row_bot_status",
        "args": '{"category": "tools"}',
        "id": tool_chunks[0].tool_call_chunks[0]["id"],
        "index": 0,
        "type": "tool_call_chunk",
    }]
    assert tool_chunks[0].tool_call_chunks[0]["id"].startswith("text_call_")


def test_openai_compatible_transport_filters_recovered_unknown_tool_when_schemas_supplied():
    client = _UnknownReasoningTextToolStreamingClient()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True, "streaming_tool_calling": True},
        },
        http_client=client,
    )

    chunks = list(model.stream(
        [HumanMessage(content="what tools?")],
        tools=[{"type": "function", "function": {"name": "row_bot_status", "parameters": {"type": "object"}}}],
    ))

    assert [chunk for chunk in chunks if chunk.tool_call_chunks] == []


def test_openai_compatible_transport_does_not_recover_text_tool_call_when_native_stream_exists():
    client = _NativeAndReasoningToolStreamingClient()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True, "streaming_tool_calling": True},
        },
        http_client=client,
    )

    chunks = list(model.stream([HumanMessage(content="what tools?")]))

    tool_chunks = [chunk.tool_call_chunks[0] for chunk in chunks if chunk.tool_call_chunks]
    assert [chunk["name"] for chunk in tool_chunks] == ["lookup"]


def test_openai_compatible_transport_keeps_reasoning_only_after_successful_tool_result_private():
    client = _Client()
    client.post = lambda url, **kwargs: _Response({
        "choices": [{
            "message": {
                "content": "",
                "reasoning_content": "Enabled tools: 29. Disabled tools: 3.",
            },
        }],
    })
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_tools"},
        http_client=client,
    )

    result = model.invoke([
        HumanMessage(content="what tools?"),
        AIMessage(content="", tool_calls=[{"name": "row_bot_status", "args": {"category": "tools"}, "id": "call_1"}]),
        ToolMessage(content="**Tools** (29 enabled, 3 disabled)", name="row_bot_status", tool_call_id="call_1"),
    ])

    assert result.content == ""
    assert result.additional_kwargs["reasoning_content"] == "Enabled tools: 29. Disabled tools: 3."


def test_openai_compatible_transport_stream_keeps_reasoning_only_after_successful_tool_result_private():
    client = _ReasoningOnlyStreamingClient("Enabled tools: 29. Disabled tools: 3.")
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_tools"},
        http_client=client,
    )

    chunks = list(model.stream([
        HumanMessage(content="what tools?"),
        AIMessage(content="", tool_calls=[{"name": "row_bot_status", "args": {"category": "tools"}, "id": "call_1"}]),
        ToolMessage(content="**Tools** (29 enabled, 3 disabled)", name="row_bot_status", tool_call_id="call_1"),
    ]))

    assert chunks[0].additional_kwargs["reasoning_content"] == "Enabled tools: 29. Disabled tools: 3."
    assert not any(chunk.content == "Enabled tools: 29. Disabled tools: 3." for chunk in chunks)


def test_openai_compatible_transport_keeps_reasoning_only_after_validation_repair_private():
    client = _Client()
    client.post = lambda url, **kwargs: _Response({
        "choices": [{
            "message": {
                "content": "",
                "reasoning_content": "I need to provide a valid category argument.",
            },
        }],
    })
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_tools", "display_name": "Local Qwen"},
        http_client=client,
    )
    repair = format_validation_retry_result(
        tool_name="row_bot_status",
        detail="missing or invalid required argument: category",
        fields=["category"],
    )

    result = model.invoke([
        HumanMessage(content="what tools?"),
        AIMessage(content="", tool_calls=[{"name": "row_bot_status", "args": {}, "id": "call_1"}]),
        ToolMessage(content=repair, name="row_bot_status", tool_call_id="call_1"),
    ])

    assert result.content == ""
    assert result.additional_kwargs["reasoning_content"] == "I need to provide a valid category argument."


def test_openai_compatible_transport_still_recovers_text_tool_call_after_validation_repair():
    client = _ReasoningTextToolStreamingClient()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True, "streaming_tool_calling": True},
        },
        http_client=client,
    )
    repair = format_validation_retry_result(
        tool_name="row_bot_status",
        detail="missing or invalid required argument: category",
        fields=["category"],
    )

    chunks = list(model.stream([
        HumanMessage(content="what tools?"),
        AIMessage(content="", tool_calls=[{"name": "row_bot_status", "args": {}, "id": "call_1"}]),
        ToolMessage(content=repair, name="row_bot_status", tool_call_id="call_1"),
    ]))

    tool_chunks = [chunk for chunk in chunks if chunk.tool_call_chunks]
    assert tool_chunks[0].tool_call_chunks[0]["name"] == "row_bot_status"
    assert tool_chunks[0].tool_call_chunks[0]["args"] == '{"category": "tools"}'


def test_openai_compatible_transport_does_not_recover_text_tool_call_when_content_exists():
    client = _Client()
    client.post = lambda url, **kwargs: _Response({
        "choices": [{
            "message": {
                "content": "Here is text.",
                "reasoning_content": (
                    "<tool_call><function=row_bot_status>"
                    "<parameter=category>tools</parameter>"
                    "</function></tool_call>"
                ),
            },
        }],
    })
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_tools"},
        http_client=client,
    )

    result = model.invoke([HumanMessage(content="what tools?")])

    assert result.content == "Here is text."
    assert result.tool_calls == []


def test_openai_compatible_transport_recovers_visible_text_tool_call_without_leaking_markup():
    client = _Client()
    client.post = lambda url, **kwargs: _Response({
        "choices": [{
            "message": {
                "content": (
                    "I will calculate this.\n"
                    "<tool_call><function=calculate><parameter=expression>19 * 23</parameter></function></tool_call>"
                    "\nDone."
                ),
            },
        }],
    })
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={"provider_id": "custom_openai_tools"},
        http_client=client,
    )

    result = model.invoke(
        [HumanMessage(content="are you sure?")],
        tools=[{"type": "function", "function": {"name": "calculate", "parameters": {"type": "object"}}}],
    )

    assert result.content == ""
    assert result.tool_calls == [{
        "name": "calculate",
        "args": {"expression": "19 * 23"},
        "id": result.tool_calls[0]["id"],
        "type": "tool_call",
    }]
    assert result.tool_calls[0]["id"].startswith("text_call_")


def test_openai_compatible_transport_dedupes_streamed_visible_text_tool_calls():
    class _VisibleTextToolStreamResponse:
        status_code = 200
        text = ""

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def iter_lines(self):
            payload = (
                "Checking.\n"
                "<tool_call><function=calculate><parameter=expression>19 * 23</parameter></function></tool_call>"
                "<tool_call><function=calculate><parameter=expression>19 * 23</parameter></function></tool_call>"
            )
            yield ('data: {"choices":[{"delta":{"content":' + json.dumps(payload) + '}}]}').encode("utf-8")
            yield b"data: [DONE]"

    class _VisibleTextToolClient(_Client):
        def stream(self, method, url, **kwargs):
            self.calls.append((url, kwargs))
            return _VisibleTextToolStreamResponse()

    client = _VisibleTextToolClient()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:1234/v1",
        endpoint={
            "provider_id": "custom_openai_tools",
            "last_probe": {"streaming_ok": True, "tool_calling": True, "streaming_tool_calling": True},
        },
        http_client=client,
    )

    chunks = list(model.stream(
        [HumanMessage(content="are you sure?")],
        tools=[{"type": "function", "function": {"name": "calculate", "parameters": {"type": "object"}}}],
    ))

    visible = "".join(str(chunk.content or "") for chunk in chunks)
    tool_chunks = [chunk for chunk in chunks if chunk.tool_call_chunks]
    assert "<tool_call>" not in visible
    assert visible == "Checking.\n"
    assert len(tool_chunks) == 1
    assert tool_chunks[0].tool_call_chunks[0]["name"] == "calculate"
    assert tool_chunks[0].tool_call_chunks[0]["args"] == '{"expression": "19 * 23"}'


def test_openai_compatible_transport_reports_unread_stream_error_body():
    client = _UnreadErrorStreamingClient()
    model = ChatOpenAICompatible(
        model_name="qwen",
        base_url="http://127.0.0.1:8080/v1",
        endpoint={"display_name": "llama.cpp local"},
        http_client=client,
    )

    try:
        list(model.stream([HumanMessage(content="hi")]))
    except RuntimeError as exc:
        message = str(exc)
    else:
        raise AssertionError("Expected streaming HTTP 400 to raise")

    assert "llama.cpp local rejected the chat request (HTTP 400)" in message
    assert "prompt exceeds context window" in message
    assert "streaming response content" not in message


def test_custom_reasoning_precedence_is_extra_then_structured_then_dynamic():
    caps = ReasoningCapabilities(
        supported_efforts=("high",),
        request_style="openai_chat",
    )
    model = ChatOpenAICompatible(
        model_name="exact-model",
        base_url="http://127.0.0.1:8000/v1",
        endpoint={
            "profile": "vllm",
            "supports_reasoning_content": True,
            "extra_body": {
                "reasoning_effort": "low",
                "chat_template_kwargs": {"enable_thinking": False, "custom": True},
            },
            "reasoning_mode": "on",
            "thinking_budget": 2048,
        },
        reasoning_plan=ReasoningRequestPlan(
            "model:custom_openai_exact:exact-model",
            ReasoningSelection(kind="effort", effort="high"),
            caps,
        ),
    )

    body = model._request_body([HumanMessage(content="hello")], stream=False)

    assert body["reasoning_effort"] == "high"
    assert body["chat_template_kwargs"] == {
        "enable_thinking": True,
        "custom": True,
        "thinking_budget": 2048,
    }


def test_custom_provider_default_keeps_static_reasoning_baseline():
    model = ChatOpenAICompatible(
        model_name="exact-model",
        base_url="http://127.0.0.1:8000/v1",
        endpoint={
            "profile": "vllm",
            "supports_reasoning_content": True,
            "extra_body": {"top_k": 10},
            "reasoning_mode": "off",
            "thinking_budget": 1024,
        },
    )

    body = model._request_body([HumanMessage(content="hello")], stream=False)

    assert body["top_k"] == 10
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert "reasoning_effort" not in body


class _LinesStreamingClient(_Client):
    def __init__(self, *lines: bytes):
        super().__init__()
        self.lines = lines

    def stream(self, method, url, **kwargs):
        self.calls.append((url, kwargs))
        lines = self.lines

        class _Lines(_StreamResponse):
            def iter_lines(self):
                yield from lines

        return _Lines()


def test_a_mistral_reasoning_stream_puts_thinking_in_reasoning_and_only_the_answer_in_the_reply():
    # Mistral's reasoning models stream ``content`` as a list of chunks, never a string.
    thinking = {"choices": [{"delta": {"content": [
        {"type": "thinking", "thinking": [{"type": "text", "text": "The user asked"}]},
    ]}}]}
    both = {"choices": [{"delta": {"content": [
        {"type": "thinking", "thinking": [{"type": "text", "text": " for a heading."}], "closed": True},
        {"type": "text", "text": "Found"},
    ]}}]}
    answer = {"choices": [{"delta": {"content": " it: Example Domain."}}]}
    client = _LinesStreamingClient(*(f"data: {json.dumps(chunk)}".encode() for chunk in (thinking, both, answer)),
                                   b"data: [DONE]")
    model = ChatOpenAICompatible(model_name="mistral-large-4", base_url="https://api.mistral.ai/v1",
                                 endpoint={"provider_id": "mistral"}, http_client=client)

    chunks = list(model.stream([HumanMessage(content="heading?")]))

    assert "".join(str(chunk.content) for chunk in chunks) == "Found it: Example Domain."
    assert "".join(chunk.additional_kwargs.get("reasoning_content", "") for chunk in chunks) == (
        "The user asked for a heading."
    )


def test_a_mistral_reasoning_reply_without_streaming_keeps_its_answer_and_thinking():
    class _MistralClient(_Client):
        def post(self, url, **kwargs):
            self.calls.append((url, kwargs))
            return _Response({"choices": [{"message": {"content": [
                {"type": "thinking", "thinking": [{"type": "text", "text": "Check the page."}]},
                {"type": "text", "text": "Example Domain."},
            ]}}]})

    model = ChatOpenAICompatible(model_name="magistral-medium", base_url="https://api.mistral.ai/v1",
                                 endpoint={"provider_id": "mistral"}, http_client=_MistralClient())

    reply = model.invoke([HumanMessage(content="heading?")])

    assert reply.content == "Example Domain."
    assert reply.additional_kwargs["reasoning_content"] == "Check the page."


# OpenRouter's answer for a request over a model's window, its upstream's reply kept in metadata (F2), a secret added.
UPSTREAM_TOO_LONG = {"error": {
    "message": "Provider returned error", "code": 400,
    "metadata": {"raw": json.dumps({"message": "Invalid request", "type": "Bad Request", "code": 400,
                                    "key": "sk-or-v1-" + "a" * 48,
                                    "details": {"type": "context_length", "limit": 1048576, "actual": 1055622}},
                                   separators=(",", ":")),
                 "provider_name": "CoreWeave", "is_byok": False}},
    "user_id": "user_fixture"}


@pytest.mark.parametrize("stream", [False, True], ids=["invoke", "stream"])
def test_a_routers_provider_error_keeps_the_upstream_reason_and_reads_as_too_long(stream):
    """F2: the error kept only "Provider returned error", so a request over the window ended the run unrecovered."""
    from row_bot import agent

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json=UPSTREAM_TOO_LONG)

    model = ChatOpenAICompatible(model_name="deepseek/deepseek-v4.1-flash", base_url="http://127.0.0.1:9/v1",
                                 endpoint={"display_name": "row-bot run"},
                                 http_client=httpx.Client(transport=httpx.MockTransport(answer)))
    with pytest.raises(RuntimeError) as raised:
        list(model.stream([HumanMessage(content="hi")])) if stream else model.invoke([HumanMessage(content="hi")])

    message = str(raised.value)
    assert 'Provider returned error ⟦upstream CoreWeave: {"message":"Invalid request"' in message
    assert '"details":{"type":"context_length","limit":1048576,"actual":1055622}' in message
    assert "sk-or-v1-" not in message and "user_fixture" not in message
    assert agent._is_context_overflow_error(raised.value), "Row-Bot's overflow recovery takes it"
    shown = agent._friendly_api_error(message)
    assert shown.startswith("⚠️ Context too long")
    assert '"limit":1048576,"actual":1055622' in shown, "the provider's own reason stays in the last word"
