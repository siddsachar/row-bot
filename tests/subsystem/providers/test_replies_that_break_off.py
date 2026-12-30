"""A reply the provider breaks off never looks complete: the turn fails, saying why, and the text shown stays."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from langchain_core.messages import HumanMessage
from langchain_core.tools import tool

from row_bot import agent
from row_bot.application.turn_failure import failure_reason
from row_bot.providers.stop_reason import CUT_CALL_KEY
from row_bot.providers.transports import openai_compatible
from row_bot.providers.transports.openai_compatible import ChatOpenAICompatible

pytestmark = pytest.mark.subsystem

KEY = "tr_made-up-key-without-a-known-shape"
TOOL = {"type": "function", "function": {"name": "write_file", "parameters": {"type": "object", "properties": {}}}}


def _text(words: str) -> dict:
    return {"choices": [{"index": 0, "delta": {"content": words}}]}


def _finish(reason: str) -> dict:
    return {"choices": [{"index": 0, "delta": {}, "finish_reason": reason}]}


def _call(arguments: str) -> dict:
    return {"choices": [{"index": 0, "delta": {"tool_calls": [
        {"index": 0, "id": "call_1", "type": "function", "function": {"name": "write_file", "arguments": arguments}}]}}]}


ROLE = {"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]}
WHOLE = [ROLE, _text("All of it."), _finish("stop"), "data: [DONE]"]


@pytest.fixture
def provider(monkeypatch):
    """A provider on this computer that answers each request with the next of its answers: the lines of a stream (an
    event as its object, or a line as it is), or (status, body)."""
    answers: list = []
    requests: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            answer = answers.pop(0)
            if isinstance(answer, tuple):
                status, body = answer[0], json.dumps(answer[1]).encode()
                kind = "application/json"
            else:
                status, kind = 200, "text/event-stream"
                body = b"".join((line if isinstance(line, str) else "data: " + json.dumps(line)).encode() + b"\n\n"
                                for line in answer)
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    monkeypatch.setattr(openai_compatible, "BUSY_WAITS_S", (0.0,))

    def model(**endpoint) -> ChatOpenAICompatible:
        return ChatOpenAICompatible(
            model_name=endpoint.pop("model_name", "maker/chat-1"), api_key=KEY,
            base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
            endpoint={"provider_id": "somewhere", "display_name": "Somewhere", "execution_location": "remote",
                      **endpoint})

    model.answers, model.requests = answers, requests
    try:
        yield model
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def _run(model, **kwargs) -> tuple[str, BaseException | None, list]:
    shown, chunks = [], []
    try:
        for chunk in model.stream([HumanMessage("hi")], **kwargs):
            chunks.append(chunk)
            shown.append(str(chunk.content))
    except Exception as exc:  # noqa: BLE001 - the failure is what is tested
        return "".join(shown), exc, chunks
    return "".join(shown), None, chunks


def _said(exc: BaseException) -> str:
    return failure_reason(agent._friendly_api_error(str(exc)))


REFUSALS = [
    ({"code": 402, "message": "Insufficient credits"}, 402),
    ({"code": "insufficient_quota", "message": "Out of credits for now"}, 402),
    ({"code": 429, "message": "Slow down"}, 429),
    ({"type": "rate_limit_error", "message": "Slow down"}, 429),
    ({"code": "context_length_exceeded", "message": "This model's maximum context length is 8192 tokens"}, 400),
    ({"code": 401, "message": f"Invalid API key {KEY}"}, 401),
    ({"code": 500, "message": "Something fell over"}, 500),
]


@pytest.mark.parametrize("choices", [{}, {"choices": [{"index": 0, "delta": {"content": ""}, "finish_reason": "error"}]}],
                         ids=["alone", "with-choices"])
@pytest.mark.parametrize(("error", "status"), REFUSALS, ids=[str(error.get("code") or error["type"]) for error, _ in REFUSALS])
def test_an_error_inside_a_stream_ends_the_reply_in_a_refusals_words(provider, monkeypatch, error, status, choices):
    monkeypatch.setattr(openai_compatible, "BUSY_WAITS_S", ())
    provider.answers.extend([(status, {"error": error}),
                             [ROLE, _text("Half a"), {"error": error, **choices}, "data: [DONE]"]])

    _shown, refused, _ = _run(provider())
    shown, broke_off, _ = _run(provider())

    assert shown == "Half a"
    assert refused is not None and broke_off is not None
    assert _said(broke_off) == _said(refused)
    assert KEY not in str(broke_off) and KEY not in str(refused)


@pytest.mark.parametrize("event", [
    {"error": "The host went away"},
    {"error": {"message": "The host went away"}},
    {"choices": [{"index": 0, "delta": {}, "error": {"message": "The host went away"}}]},
    {"object": "error", "message": "The host went away"},
    {"type": "error", "message": "The host went away"},
    'event: error\ndata: {"message": "The host went away"}',
    'error: {"message": "The host went away"}',
], ids=["words", "object", "on-the-choice", "vllm", "typed", "named-event", "llama.cpp"])
def test_every_shape_of_an_error_event_gives_the_providers_reason(provider, event):
    provider.answers.append([_text("Half a"), event])

    shown, failure, _ = _run(provider())

    assert shown == "Half a"
    assert _said(failure) == "Somewhere request failed: The host went away"


def test_an_empty_error_field_is_no_error(provider):
    provider.answers.append([{**_text("All of it."), "error": None}, {**_finish("stop"), "error": {}},
                             {"error": {"code": None, "message": ""}, "choices": []}])

    assert _run(provider())[:2] == ("All of it.", None)


def test_a_busy_provider_is_asked_again_only_while_nothing_was_shown(provider):
    busy = {"error": {"code": 503, "message": "No capacity"}}
    provider.answers.extend([[ROLE, busy], WHOLE])

    assert _run(provider())[:2] == ("All of it.", None)
    assert len(provider.requests) == 2

    provider.answers.extend([[ROLE, _text("Half a"), busy], WHOLE])
    shown, failure, _ = _run(provider())

    assert shown == "Half a" and "No capacity" in str(failure)
    assert len(provider.requests) == 3


@pytest.mark.parametrize("stream", [True, False], ids=["stream", "whole"])
def test_an_error_sent_as_an_ordinary_answer_is_a_refusal(provider, stream):
    provider.answers.extend([(200, {"error": {"code": 402, "message": "Insufficient credits"}})] * 2)
    model = provider()

    with pytest.raises(RuntimeError) as failure:
        list(model.stream([HumanMessage("hi")])) if stream else model.invoke([HumanMessage("hi")])

    assert _said(failure.value).startswith("Out of credits")


@pytest.mark.parametrize(("reason", "said"), [("error", "stopped this reply with an error"),
                                              ("content_filter", "content filter cut it off")])
def test_a_stop_reason_that_means_broken_off_fails_the_reply(provider, reason, said):
    provider.answers.extend([[_text("Half a"), _finish(reason), "data: [DONE]"],
                             (200, {"choices": [{"message": {"content": "Half a"}, "finish_reason": reason}]})])

    shown, failure, _ = _run(provider())
    assert shown == "Half a" and said in _said(failure)
    with pytest.raises(RuntimeError, match=said):
        provider().invoke([HumanMessage("hi")])


@pytest.mark.parametrize(("model", "taken_back"), [("anthropic/claude-fixture", True), ("openai/gpt-fixture", False)])
def test_a_router_that_calls_claudes_refusal_a_content_filter_takes_it_back_too(provider, model, taken_back):
    from row_bot.providers import backup

    provider.answers.append([ROLE, _text("Half a"), _finish("content_filter")])
    failure = _run(provider(model_name=model))[1]

    assert (failure.code == "reply_withdrawn") is taken_back
    assert backup.reason(failure) is None, "a refusal isn't an outage: no other model takes over by itself"


@pytest.mark.parametrize("ending", [[], ["data: [DONE]"], [_finish("stop")]],
                         ids=["nothing", "done-only", "finish-only"])
def test_a_server_that_doesnt_say_how_it_finished_still_finishes(provider, ending):
    provider.answers.append([_text("All of it."), *ending])

    assert _run(provider())[:2] == ("All of it.", None)


HALF = '{"path": "notes.md", "content": "First li'


@pytest.mark.parametrize(("arguments", "ending"), [
    (HALF, []), (HALF, ["data: [DONE]"]), ('{"path": "notes.md"', []),
], ids=["no-reason", "done-only", "open-bracket"])
def test_half_a_tool_call_never_runs(provider, arguments, ending):
    provider.answers.append([_call(arguments), *ending])

    _shown, failure, chunks = _run(provider(), tools=[TOOL])

    assert not any(chunk.tool_calls for chunk in chunks)
    assert "in the middle of a tool call, so nothing ran" in _said(failure)


@pytest.mark.parametrize(("arguments", "ending"), [
    ('{"path": "a \\"b\\" {c", "content": "one\ntwo"}', []),
    ('{"path": "notes.md"', [_finish("tool_calls")]),  # A model that leaves its last bracket out, as before.
    ("", [_finish("tool_calls")]),
])
def test_a_whole_tool_call_still_runs(provider, arguments, ending):
    provider.answers.append([_call(arguments), *ending])

    _shown, failure, chunks = _run(provider(), tools=[TOOL])

    assert failure is None
    assert [call["name"] for chunk in chunks for call in chunk.tool_calls] == ["write_file"]


@pytest.mark.parametrize("stream", [True, False], ids=["stream", "whole"])
def test_a_tool_call_cut_at_the_reply_limit_is_left_out(provider, stream):
    function = {"name": "write_file", "arguments": HALF}
    provider.answers.append([_call(HALF), _finish("length")] if stream else (200, {"choices": [{
        "message": {"content": None, "tool_calls": [{"id": "call_1", "function": function}]},
        "finish_reason": "length"}]}))

    # A custom server whose tool calls weren't checked to stream is asked for the whole answer at once.
    _shown, failure, chunks = _run(provider(provider_id="somewhere" if stream else "custom_openai_fixture"),
                                   tools=[TOOL])

    assert failure is None and len(provider.requests) == 1
    assert not any(chunk.tool_calls for chunk in chunks)
    assert chunks[-1].response_metadata["finish_reason"] == "length"


@pytest.mark.parametrize("stream", [True, False], ids=["stream", "whole"])
def test_a_whole_call_beside_a_cut_one_says_that_one_was_cut(provider, stream):
    """The agent runs neither: the model would think that both had run."""
    calls = [{"index": index, "id": f"call_{index}", "function": {"name": "write_file", "arguments": arguments}}
             for index, arguments in enumerate(['{"path": "notes.md"}', HALF])]
    provider.answers.append(
        [{"choices": [{"index": 0, "delta": {"tool_calls": calls}}]}, _finish("length")] if stream else
        (200, {"choices": [{"message": {"content": None, "tool_calls": calls}, "finish_reason": "length"}]}))

    _shown, failure, chunks = _run(provider(provider_id="somewhere" if stream else "custom_openai_fixture"),
                                   tools=[TOOL])

    assert failure is None and sum(len(chunk.tool_calls) for chunk in chunks) == 1
    assert chunks[-1].response_metadata[CUT_CALL_KEY] is True


def test_atlas_clouds_claude_stream_fails_the_same_way(provider):
    started = {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "Half a"}}
    overloaded = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
    provider.answers.extend([[started, overloaded], [{"event": "error", "data": overloaded}], [started]])
    model = provider(provider_id="atlascloud", display_name="Atlas Cloud", model_name="anthropic/claude-fixture")

    shown, failure, _ = _run(model)
    assert shown == "Half a" and "Atlas Cloud request failed with HTTP 529. Details: Overloaded" == str(failure)
    assert _run(model)[:2] == ("Half a", None), "asked again: nothing was shown before the error"


# ── In a turn ───────────────────────────────────────────────────────────────

ran: list[dict] = []


@tool
def write_file(path: str, content: str = "") -> str:
    """Write a file."""
    ran.append({"path": path, "content": content})
    return "written"


def _turn(model) -> list[tuple]:
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.prebuilt import create_react_agent

    ran.clear()
    graph = create_react_agent(model=lambda state, runtime: agent._AgentModelCall(model, [write_file])(state, runtime),
                               tools=[write_file], checkpointer=InMemorySaver())
    return list(agent._stream_graph(graph, {"messages": [("human", "write it")]},
                                    {"configurable": {"thread_id": "breaks-off", "generation_id": "breaks-off:1"}}))


@pytest.fixture
def plain_requests(monkeypatch):
    """The turn's requests as they are: preparing one needs a whole profile."""
    from types import SimpleNamespace

    monkeypatch.setattr(agent, "_prepare_agent_request", lambda state, config, **kwargs: (
        list(state["messages"]), None, None, SimpleNamespace(raw_estimated_input_tokens=0)))
    monkeypatch.setattr(agent, "_notify_api_error", lambda message: None)


def test_a_turn_that_breaks_off_keeps_its_words_and_fails_once(provider, plain_requests, monkeypatch):
    # Too long, said halfway: the agent's own retry after an overflow would say the first half twice.
    monkeypatch.setattr(agent, "_request_after_overflow", lambda exc, config: [HumanMessage("shorter")])
    provider.answers.extend([
        [_text("Half a"), {"error": {"code": "context_length_exceeded", "message": "maximum context length is 8192"}}],
        WHOLE])

    events = _turn(provider())

    assert "".join(payload for kind, payload in events if kind == "token") == "Half a"
    assert [payload for kind, payload in events if kind == "error"][0].startswith("⚠️ Context too long")
    assert not [payload for kind, payload in events if kind == "done"]
    assert len(provider.requests) == 1


# A small model that ends its reply by its own word, but writes a quote it didn't escape.
BAD = '{"path": "screen.md", "content": "a 5" screen"}'
GOOD = '{"path": "notes.md", "content": "one"}'


def _reply(calls: list[str], reason: str, *, stream: bool, turn: int):
    named = [{"index": index, "id": f"call_{turn}_{index}", "type": "function",
              "function": {"name": "write_file", "arguments": arguments}} for index, arguments in enumerate(calls)]
    if not stream:
        return 200, {"choices": [{"message": {"content": None, "tool_calls": named}, "finish_reason": reason}]}
    return [*({"choices": [{"index": 0, "delta": {"tool_calls": [call]}}]} for call in named), _finish(reason),
            "data: [DONE]"]


@pytest.fixture(params=[True, False], ids=["stream", "whole"])
def tool_turn(request, provider, plain_requests):
    """A turn on Row-Bot's own tool step. A custom server whose tool calls weren't checked to stream answers whole."""
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.prebuilt import ToolNode, create_react_agent

    from row_bot.agent_budget import RowBotAgentState, new_execution_budget

    def run(*replies, reason="tool_calls") -> list[tuple]:
        ran.clear()
        provider.answers.extend(_reply(calls, reason, stream=request.param, turn=number)
                                for number, calls in enumerate(replies))
        provider.answers.append(WHOLE if request.param else (200, {"choices": [
            {"message": {"content": "All of it."}, "finish_reason": "stop"}]}))
        model = provider(provider_id="somewhere" if request.param else "custom_openai_fixture")
        graph = create_react_agent(
            model=agent._AgentModelCall(model, [write_file]), checkpointer=InMemorySaver(), version="v2",
            tools=ToolNode([write_file], wrap_tool_call=agent._wrap_platform_tool_call), state_schema=RowBotAgentState,
            pre_model_hook=lambda state: {"execution_budget": agent.pre_model_budget_hook(state),
                                          "llm_input_messages": list(state["messages"])},
            post_model_hook=agent._post_model_hook)
        return list(agent._stream_graph(
            graph, {"messages": [("human", "write it")], "execution_budget": new_execution_budget("bad-json")},
            {"configurable": {"thread_id": "bad-json", "generation_id": "bad-json:1"}, "recursion_limit": 60}))

    run.told = lambda request: [message["content"] for message in request["messages"] if message["role"] == "tool"]
    return run


@pytest.mark.parametrize("bad", [
    BAD, '{"path": "screen.md", "content": "say "hi" now"}', '{"path": "a.md", "content": "x" y', '["screen.md"]',
], ids=["ends-in-a-text", "closes", "open-bracket", "a-list"])
@pytest.mark.parametrize("reason", ["tool_calls", "stop"])
def test_a_call_written_as_broken_json_goes_back_to_the_model(provider, tool_turn, bad, reason):
    events = tool_turn([bad], [GOOD], reason=reason)

    assert ran == [{"path": "notes.md", "content": "one"}]
    [told] = tool_turn.told(provider.requests[1])
    assert "Invalid tool call for write_file: nothing ran" in told and "Retry the same tool" in told
    assert "row_bot_unreadable" not in json.dumps(provider.requests)
    assert [payload for kind, payload in events if kind == "done"] == ["All of it."]
    assert not [payload for kind, payload in events if kind == "error"]


def test_the_good_calls_beside_a_badly_written_one_run(provider, tool_turn):
    other = GOOD.replace("notes", "other")

    tool_turn([GOOD, other, BAD])

    assert sorted(call["path"] for call in ran) == ["notes.md", "other.md"]
    first, second, told = tool_turn.told(provider.requests[1])
    assert first == second == "written" and "Invalid tool call for write_file" in told


def test_a_model_that_keeps_writing_broken_json_is_stopped_like_any_repeat(provider, tool_turn):
    tool_turn(*([BAD.replace("5", str(size))] for size in range(8)))

    assert ran == [] and len(provider.requests) < 8
    assert "fourth identical action was blocked" in tool_turn.told(provider.requests[4])[3]


# ── The other providers' own streams ────────────────────────────────────────


def _sse(*events: dict) -> httpx.Client:
    body = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)
    return httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)))


@pytest.mark.parametrize("failed", [
    {"type": "error", "code": "server_failed", "message": "The host went away", "sequence_number": 3},
    {"type": "response.failed", "sequence_number": 3, "response": {
        "id": "resp_1", "object": "response", "created_at": 1, "model": "gpt-fixture", "output": [], "status": "failed",
        "error": {"code": "server_failed", "message": "The host went away"}, "parallel_tool_calls": True,
        "tool_choice": "auto", "tools": []}},
], ids=["error", "response.failed"])
@pytest.mark.parametrize("route", ["openai", "codex", "xai"])
def test_a_responses_stream_that_fails_partway_fails_the_reply(route, failed, monkeypatch):
    delta = {"type": "response.output_text.delta", "delta": "Half a", "item_id": "m", "output_index": 0,
             "content_index": 0, "sequence_number": 2, "logprobs": []}
    client = _sse(delta, failed)
    if route == "openai":
        from row_bot.providers.transports.openai_direct import DirectChatOpenAI

        model = DirectChatOpenAI(model="gpt-fixture", api_key="made-up", use_responses_api=True, streaming=True,
                                 http_client=client, max_retries=0)
    elif route == "codex":
        from row_bot.providers.transports.codex_responses import ChatCodexResponses

        monkeypatch.setattr(ChatCodexResponses, "_headers", lambda self, *args, **kwargs: {})
        model = ChatCodexResponses(model_name="gpt-fixture", http_client=client)
    else:
        from row_bot.providers.transports.xai_oauth_responses import ChatXAIOAuthResponses

        monkeypatch.setattr(ChatXAIOAuthResponses, "_headers", lambda self, *args, **kwargs: {})
        model = ChatXAIOAuthResponses(model_name="grok-fixture", http_client=client)

    shown = []
    with pytest.raises(RuntimeError, match="The host went away"):
        for chunk in model.stream([HumanMessage("hi")]):
            shown.append(chunk.text if isinstance(chunk.text, str) else chunk.text())

    assert "".join(shown) == "Half a"


def test_ollama_clouds_error_line_fails_the_reply():
    from row_bot.providers.transports.ollama_cloud import ChatOllamaCloud

    lines = '{"message": {"content": "Half a"}}\n{"error": "The host went away"}\n'
    model = ChatOllamaCloud(model_name="fixture", api_key="made-up", http_client=httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text=lines))))

    shown = []
    with pytest.raises(RuntimeError, match="The host went away"):
        for chunk in model.stream([HumanMessage("hi")]):
            shown.append(chunk.content)

    assert shown == ["Half a"]
