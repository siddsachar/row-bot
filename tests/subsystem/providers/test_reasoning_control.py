from __future__ import annotations

import asyncio
import sqlite3
from typing import Iterator

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent

from row_bot.providers.models import ModelInfo, TransportMode
from row_bot.providers.reasoning import (
    ReasoningCapabilities,
    ReasoningRequestPlan,
    ReasoningSelection,
    reasoning_choices,
    validate_reasoning_selection,
)
from row_bot.providers.transports.reasoning_fallback import (
    ReasoningFallbackChatModel,
    should_retry_reasoning_error,
)


def test_reasoning_metadata_round_trips_through_model_snapshot() -> None:
    caps = ReasoningCapabilities(
        supported_efforts=("low", "high"),
        mandatory=True,
        source="test_catalog",
        request_style="openrouter",
    )
    info = ModelInfo(
        provider_id="openrouter",
        model_id="vendor/exact-model",
        display_name="Exact model",
        context_window=8192,
        transport=TransportMode.OPENAI_CHAT,
        reasoning=caps.to_json(),
    )

    assert info.capability_snapshot()["reasoning"] == caps.to_json()


def test_reasoning_choices_are_exact_and_mandatory_models_omit_off() -> None:
    caps = ReasoningCapabilities(
        supported_efforts=("xhigh", "high", "low"),
        mandatory=True,
        can_disable=True,
        request_style="openai",
    )

    assert [choice.label for choice in reasoning_choices(caps)] == [
        "Provider default",
        "Low",
        "High",
        "Extra high",
    ]
    xhigh = reasoning_choices(caps)[-1]
    assert xhigh.to_json() == {"kind": "effort", "effort": "xhigh"}
    with pytest.raises(ValueError, match="cannot be disabled"):
        validate_reasoning_selection(ReasoningSelection(kind="off"), caps)


def test_reasoning_request_plan_fingerprint_isolates_selections() -> None:
    model = "model:openai:gpt-5"
    default = ReasoningRequestPlan(model)
    low = ReasoningRequestPlan(model, ReasoningSelection(kind="effort", effort="low"))
    high = ReasoningRequestPlan(model, ReasoningSelection(kind="effort", effort="high"))

    assert default.fingerprint == "reasoning:provider-default"
    assert len({default.fingerprint, low.fingerprint, high.fingerprint}) == 3


def test_llm_cache_isolated_by_reasoning_fingerprint(monkeypatch) -> None:
    import row_bot.models as models
    import row_bot.providers.runtime as runtime

    caps = ReasoningCapabilities(supported_efforts=("low", "high"), request_style="openai")
    low = ReasoningRequestPlan(
        "model:openai:gpt-5",
        ReasoningSelection(kind="effort", effort="low"),
        caps,
    )
    high = ReasoningRequestPlan(
        "model:openai:gpt-5",
        ReasoningSelection(kind="effort", effort="high"),
        caps,
    )
    created = []
    monkeypatch.setattr(models, "get_cloud_provider", lambda _model: "openai")
    monkeypatch.setattr(models, "get_cloud_model_context", lambda _model: 128_000)
    monkeypatch.setattr(models, "_runtime_model_name", lambda _model: "gpt-5")
    monkeypatch.setattr(
        runtime,
        "create_chat_model",
        lambda model, provider, reasoning_plan=None: created.append(reasoning_plan.fingerprint) or object(),
    )
    monkeypatch.setattr(models, "_override_llm_cache", {})  # the stand-in clients stay with this test

    low_first = models._get_cloud_llm("model:openai:gpt-5", reasoning_plan=low)
    low_second = models._get_cloud_llm("model:openai:gpt-5", reasoning_plan=low)
    high_model = models._get_cloud_llm("model:openai:gpt-5", reasoning_plan=high)

    assert low_first is low_second
    assert high_model is not low_first
    assert created == [low.fingerprint, high.fingerprint]


def test_thread_reasoning_persistence_is_per_thread_and_exact_model(tmp_path, monkeypatch) -> None:
    import row_bot.threads as threads

    db_path = tmp_path / "threads.db"
    monkeypatch.setattr(threads, "DB_PATH", str(db_path))
    threads._init_thread_db(raise_on_error=True)
    threads._save_thread_meta("thread-a", "A")
    threads._save_thread_meta("thread-b", "B")

    threads.set_thread_reasoning_selection(
        "thread-a", "model:openai:gpt-5", {"kind": "effort", "effort": "low"}
    )
    threads.set_thread_reasoning_selection(
        "thread-a", "model:anthropic:claude-sonnet-4-6", {"kind": "effort", "effort": "high"}
    )

    assert threads.get_thread_reasoning_selection("thread-a", "model:openai:gpt-5") == {
        "kind": "effort",
        "effort": "low",
    }
    assert threads.get_thread_reasoning_selection(
        "thread-a", "model:anthropic:claude-sonnet-4-6"
    ) == {"kind": "effort", "effort": "high"}
    assert threads.get_thread_reasoning_selection("thread-b", "model:openai:gpt-5") is None


def test_legacy_thread_database_migrates_to_empty_reasoning_map(tmp_path, monkeypatch) -> None:
    import row_bot.threads as threads

    db_path = tmp_path / "legacy.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE thread_meta (thread_id TEXT PRIMARY KEY, name TEXT, created_at TEXT, updated_at TEXT)"
        )
        conn.execute("INSERT INTO thread_meta VALUES ('legacy', 'Legacy', '', '')")
        conn.commit()
    monkeypatch.setattr(threads, "DB_PATH", str(db_path))

    threads._init_thread_db(raise_on_error=True)

    assert threads.get_thread_reasoning_selections("legacy") == {}


def test_reasoning_command_is_strict_and_persists_for_active_exact_model(tmp_path, monkeypatch) -> None:
    import row_bot.threads as threads
    from row_bot.providers.reasoning import apply_reasoning_command

    db_path = tmp_path / "commands.db"
    monkeypatch.setattr(threads, "DB_PATH", str(db_path))
    threads._init_thread_db(raise_on_error=True)
    threads._save_thread_meta("chat", "Chat")
    model = "model:openai:gpt-5"

    assert "Valid choices" in apply_reasoning_command("chat", model, "")
    assert apply_reasoning_command("chat", model, "high") == f"Reasoning for {model}: High."
    assert threads.get_thread_reasoning_selection("chat", model) == {
        "kind": "effort",
        "effort": "high",
    }
    assert "not supported" in apply_reasoning_command("chat", model, "xhigh")
    assert threads.get_thread_reasoning_selection("chat", model)["effort"] == "high"
    # "/reasoning status" reads the setting like a bare "/reasoning", as the docs say.
    assert apply_reasoning_command("chat", model, "status") == (
        f"Reasoning for {model}: High. Valid choices: default, minimal, low, medium, high."
    )
    assert apply_reasoning_command("chat", model, "default") == (
        f"Reasoning for {model}: Provider default."
    )
    assert threads.get_thread_reasoning_selection("chat", model) is None


@pytest.mark.parametrize(
    ("provider", "selection", "expected"),
    [
        ("openrouter", ReasoningSelection(kind="effort", effort="high"), {"reasoning": {"effort": "high"}}),
        ("openrouter", ReasoningSelection(kind="off"), {"reasoning": {"enabled": False}}),
        ("openrouter", ReasoningSelection(kind="budget", budget=4096), {"reasoning": {"max_tokens": 4096}}),
        ("openai", ReasoningSelection(kind="effort", effort="low"), {"reasoning_effort": "low"}),
        ("xai", ReasoningSelection(kind="effort", effort="high"), {"reasoning_effort": "high"}),
        ("google", ReasoningSelection(kind="effort", effort="high"), {"thinking_level": "high"}),
        ("google", ReasoningSelection(kind="budget", budget=2048), {"thinking_budget": 2048}),
        ("google", ReasoningSelection(kind="off"), {"thinking_budget": 0}),
        ("ollama", ReasoningSelection(kind="effort", effort="medium"), {"reasoning": "medium"}),
    ],
)
def test_transport_constructor_mapping_is_provider_native(provider, selection, expected) -> None:
    from row_bot.providers.runtime import _reasoning_constructor_kwargs

    caps = ReasoningCapabilities(
        supported_efforts=(selection.effort,) if selection.effort else (),
        can_disable=selection.kind == "off",
        supports_budget=selection.kind == "budget",
        budget_max=8192,
        request_style=provider,
    )
    plan = ReasoningRequestPlan(f"model:{provider}:exact", selection, caps)

    assert _reasoning_constructor_kwargs(plan, provider=provider) == expected


def test_anthropic_effort_enables_only_exact_adaptive_thinking() -> None:
    from row_bot.providers.runtime import _reasoning_constructor_kwargs

    caps = ReasoningCapabilities(
        supported_efforts=("high",),
        thinking_mode="adaptive",
        request_style="anthropic",
    )
    plan = ReasoningRequestPlan(
        "model:anthropic:claude-sonnet-4-6",
        ReasoningSelection(kind="effort", effort="high"),
        caps,
    )

    assert _reasoning_constructor_kwargs(plan, provider="anthropic") == {
        "effort": "high",
        "thinking": {"type": "adaptive"},
    }


class _ReasoningRequestError(RuntimeError):
    status_code = 400


class _StreamingChatModel(BaseChatModel):
    chunks: tuple[str, ...] = ("Hello", " world")
    error: Exception | None = None

    @property
    def _llm_type(self) -> str:
        return "test_streaming_chat_model"

    def _generate(self, *args, **kwargs) -> ChatResult:
        raise NotImplementedError

    def _stream(self, *args, **kwargs) -> Iterator[ChatGenerationChunk]:
        if self.error:
            raise self.error
        for text in self.chunks:
            yield ChatGenerationChunk(message=AIMessageChunk(content=text))

    def bind_tools(self, tools, **kwargs):
        return self.bind(tools=tools, **kwargs)


class _FakeRunnable:
    def __init__(self, events=None, error=None):
        self.events = list(events or [])
        self.error = error
        self.calls = 0

    def stream(self, messages, **kwargs):
        self.calls += 1
        for event in self.events:
            yield event
        if self.error:
            raise self.error

    async def astream(self, messages, **kwargs):
        for event in self.stream(messages, **kwargs):
            yield event

    def invoke(self, messages, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return AIMessage(content="fallback")

    async def ainvoke(self, messages, **kwargs):
        return self.invoke(messages, **kwargs)

    def bind_tools(self, tools, **kwargs):
        return self


def _fallback_model(primary, provider_default) -> ReasoningFallbackChatModel:
    caps = ReasoningCapabilities(supported_efforts=("low",), request_style="openai")
    return ReasoningFallbackChatModel(
        primary=primary,
        provider_default=provider_default,
        plan=ReasoningRequestPlan(
            "model:openai:gpt-5",
            ReasoningSelection(kind="effort", effort="low"),
            caps,
        ),
        provider_id="openai",
    )


@tool
def _harmless_tool(value: str) -> str:
    """Return a harmless value for tool-binding tests."""
    return value


def _reasoning_graph(model: ReasoningFallbackChatModel):
    return create_react_agent(
        model=model,
        tools=[_harmless_tool],
        name="row_bot_agent",
        version="v2",
    )


def _visible_message_chunks(events) -> list[str]:
    chunks: list[str] = []
    for mode, data in events:
        if mode != "messages":
            continue
        message, metadata = data
        if metadata.get("langgraph_node") != "agent":
            continue
        text = str(message.content or "")
        if text:
            chunks.append(text)
    return chunks


@pytest.mark.parametrize("fallback", [False, True])
def test_reasoning_wrapper_publishes_each_graph_chunk_once(fallback, monkeypatch) -> None:
    import row_bot.providers.transports.reasoning_fallback as fallback_module

    error = _ReasoningRequestError("HTTP 400: reasoning effort is unsupported") if fallback else None
    model = _fallback_model(_StreamingChatModel(error=error), _StreamingChatModel())
    monkeypatch.setattr(fallback_module, "_active_thread_id", lambda: "")
    monkeypatch.setattr(fallback_module, "suppress_reasoning_override", lambda *_args: None)
    monkeypatch.setattr(fallback_module, "queue_reasoning_notice", lambda *_args: None)

    events = list(
        _reasoning_graph(model).stream(
            {"messages": [HumanMessage(content="test")]},
            stream_mode=["messages", "updates"],
        )
    )

    assert _visible_message_chunks(events) == ["Hello", " world"]


def test_reasoning_wrapper_publishes_each_async_graph_chunk_once() -> None:
    model = _fallback_model(_StreamingChatModel(), _StreamingChatModel())

    async def collect_events():
        events = []
        async for event in _reasoning_graph(model).astream(
            {"messages": [HumanMessage(content="test")]},
            stream_mode=["messages", "updates"],
        ):
            events.append(event)
        return events

    assert _visible_message_chunks(asyncio.run(collect_events())) == ["Hello", " world"]


def test_fallback_retries_once_before_any_output(monkeypatch, caplog) -> None:
    import row_bot.providers.transports.reasoning_fallback as fallback_module

    primary = _FakeRunnable(error=_ReasoningRequestError("HTTP 400: reasoning effort is unsupported"))
    provider_default = _FakeRunnable(events=[AIMessageChunk(content="fallback")])
    resets = []
    monkeypatch.setattr(fallback_module, "_active_thread_id", lambda: "thread-a")
    monkeypatch.setattr("row_bot.threads.set_thread_reasoning_selection", lambda *args: resets.append(args))

    chunks = list(_fallback_model(primary, provider_default)._stream([HumanMessage(content="private prompt")]))

    assert "".join(str(chunk.message.content) for chunk in chunks) == "fallback"
    assert primary.calls == provider_default.calls == 1
    assert resets == [("thread-a", "model:openai:gpt-5", None)]
    assert "private prompt" not in caplog.text
    assert "Bearer" not in caplog.text


def test_fallback_never_retries_after_any_stream_output() -> None:
    primary = _FakeRunnable(
        events=[AIMessageChunk(content="partial")],
        error=_ReasoningRequestError("HTTP 400: reasoning effort is unsupported"),
    )
    provider_default = _FakeRunnable(events=[AIMessageChunk(content="duplicate")])

    with pytest.raises(_ReasoningRequestError):
        list(_fallback_model(primary, provider_default)._stream([HumanMessage(content="prompt")]))

    assert provider_default.calls == 0


def test_fallback_treats_empty_metadata_chunk_as_output() -> None:
    primary = _FakeRunnable(
        events=[AIMessageChunk(content="", response_metadata={"usage": {"input_tokens": 1}})],
        error=_ReasoningRequestError("HTTP 422: thinking budget is unsupported"),
    )
    provider_default = _FakeRunnable(events=[AIMessageChunk(content="duplicate")])

    with pytest.raises(_ReasoningRequestError):
        list(_fallback_model(primary, provider_default)._stream([HumanMessage(content="prompt")]))

    assert provider_default.calls == 0


def test_fallback_failure_does_not_recurse(monkeypatch) -> None:
    import row_bot.providers.transports.reasoning_fallback as fallback_module

    primary = _FakeRunnable(error=_ReasoningRequestError("HTTP 400: reasoning effort is unsupported"))
    provider_default = _FakeRunnable(error=RuntimeError("HTTP 503: unavailable"))
    resets = []
    monkeypatch.setattr(fallback_module, "_active_thread_id", lambda: "thread-a")
    monkeypatch.setattr("row_bot.threads.set_thread_reasoning_selection", lambda *args: resets.append(args))

    with pytest.raises(RuntimeError, match="503"):
        list(_fallback_model(primary, provider_default)._stream([HumanMessage(content="prompt")]))

    assert primary.calls == provider_default.calls == 1
    assert resets == []


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("HTTP 400: invalid tools"),
        RuntimeError("HTTP 401: reasoning unauthorized"),
        RuntimeError("HTTP 429: reasoning rate limit"),
        RuntimeError("HTTP 500: reasoning backend failure"),
        TimeoutError("reasoning timed out"),
    ],
)
def test_fallback_classifier_rejects_broad_or_non_validation_errors(error) -> None:
    assert should_retry_reasoning_error(error) is False


@pytest.mark.parametrize("provider", ["anthropic", "claude_subscription"])
@pytest.mark.parametrize(("model", "efforts"), [
    # Claude Opus and Sonnet 5.6 came out after models.dev's copy: their five levels don't wait for it.
    ("claude-opus-5-6", ("low", "medium", "high", "xhigh", "max")),
    ("claude-sonnet-5-6", ("low", "medium", "high", "xhigh", "max")),
    # Claude 4.7 and later take xhigh (Anthropic's effort docs); Opus and Sonnet 4.6 don't.
    ("claude-opus-5-5", ("low", "medium", "high", "xhigh", "max")),
    ("claude-opus-4-7", ("low", "medium", "high", "xhigh", "max")),
    ("claude-opus-4-6", ("low", "medium", "high", "max")),
    ("claude-sonnet-4-6", ("low", "medium", "high", "max")),
])
def test_each_claude_offers_the_effort_levels_anthropic_documents(provider, model, efforts) -> None:
    from row_bot.providers.reasoning import resolve_reasoning_capabilities

    caps = resolve_reasoning_capabilities(provider, model)
    assert caps is not None
    assert caps.supported_efforts == efforts
    assert caps.thinking_mode == "adaptive" and caps.request_style == "anthropic"
    assert not caps.can_disable  # thinking: disabled is a 400 on these models


def test_a_claude_plan_model_run_at_1m_has_the_same_levels() -> None:
    from row_bot.providers.claude_subscription import _model_info

    info = _model_info("claude-opus-5-6[1m]")
    assert info.context_window == 1_000_000
    assert info.reasoning["supported_efforts"] == ["low", "medium", "high", "xhigh", "max"]
