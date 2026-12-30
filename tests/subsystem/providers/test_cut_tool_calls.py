"""A tool call that the reply limit or a broken stream cut off never runs, whichever provider wrote it."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.tools import tool

from row_bot import agent
from row_bot.agent_budget import RowBotAgentState, new_execution_budget
from row_bot.application.turn_failure import failure_reason

pytestmark = pytest.mark.subsystem

HALF = '{"path": "notes.md", "content": "First li'
WHOLE = '{"path": "notes.md", "content": "First line"}'
NOTE = agent.EMPTY_REPLY_CUT_NOTE.replace(" after that tool result", "")
LIMIT = 64


def _events(*events: dict) -> bytes:
    return "".join((f"event: {event['type']}\n" if "type" in event else "") + f"data: {json.dumps(event)}\n\n"
                   for event in events).encode()


# Each route's stream of a reply: its words, then its tool calls (their arguments as written), then why it stopped:
# "limit", "calls" (it finished, on exactly the limit) or "stop".


def _claude(words="", calls=(), stop="stop"):
    events = [{"type": "message_start", "message": {
        "id": "m", "type": "message", "role": "assistant", "model": "claude", "content": [], "stop_reason": None,
        "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}}]
    if words:
        events += [{"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                   {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": words}},
                   {"type": "content_block_stop", "index": 0}]
    for index, arguments in enumerate(calls, start=1):
        events += [{"type": "content_block_start", "index": index, "content_block": {
                       "type": "tool_use", "id": f"toolu_{index}", "name": "write_file", "input": {}}},
                   {"type": "content_block_delta", "index": index,
                    "delta": {"type": "input_json_delta", "partial_json": arguments}},
                   {"type": "content_block_stop", "index": index}]
    reason = {"limit": "max_tokens", "calls": "tool_use", "stop": "end_turn"}.get(stop, stop)
    return _events(*events, {"type": "message_delta", "delta": {"stop_reason": reason, "stop_sequence": None},
                             "usage": {"output_tokens": LIMIT}}, {"type": "message_stop"})


def _chat(words="", calls=(), stop="stop"):
    def chunk(delta, reason=None):
        return {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m",
                "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}

    reason = {"limit": "length", "calls": "tool_calls"}.get(stop, stop)
    return _events(chunk({"role": "assistant", "content": words}), *(chunk({"tool_calls": [
        {"index": index, "id": f"call_{index}", "type": "function",
         "function": {"name": "write_file", "arguments": arguments}}]}) for index, arguments in enumerate(calls)),
        chunk({}, reason or None)) + b"data: [DONE]\n\n"


def _responses(words="", calls=(), stop="stop"):
    events, output = [], []
    for index, arguments in enumerate(calls):
        item = {"type": "function_call", "id": f"fc_{index}", "call_id": f"call_{index}", "name": "write_file"}
        done = {**item, "arguments": arguments, "status": "incomplete" if stop == "limit" and arguments == HALF else "completed"}
        output.append(done)
        events += [{"type": "response.output_item.added", "output_index": index, "item": {**item, "arguments": ""}},
                   {"type": "response.function_call_arguments.delta", "output_index": index, "item_id": item["id"],
                    "delta": arguments},
                   {"type": "response.output_item.done", "output_index": index, "item": done}]
    if words:
        events.append({"type": "response.output_text.delta", "delta": words, "item_id": "m", "output_index": 0,
                       "content_index": 0, "logprobs": []})
    limit = stop == "limit"
    response = {"id": "resp_1", "object": "response", "created_at": 1, "model": "m", "output": output, "error": None,
                "status": "incomplete" if limit else "completed", "parallel_tool_calls": True, "tool_choice": "auto",
                "incomplete_details": {"reason": "max_output_tokens"} if limit else None, "tools": []}
    events.append({"type": "response.incomplete" if limit else "response.completed", "response": response})
    return _events(*({**event, "sequence_number": number} for number, event in enumerate(events)))


def _parsed(arguments: str) -> dict:
    """The arguments of a server that reads the model's call itself, and sends what it could read."""
    return json.loads(arguments if arguments == WHOLE else arguments + '"}')


def _gemini(words="", calls=(), stop="stop"):
    parts = [{"text": words}] if words else []
    parts += [{"functionCall": {"name": "write_file", "args": _parsed(arguments)}} for arguments in calls]
    reason = {"limit": "MAX_TOKENS", "calls": "STOP", "stop": "STOP"}.get(stop, stop)
    return _events({"candidates": [{"content": {"role": "model", "parts": parts}}]},
                   {"candidates": [{"content": {"role": "model", "parts": []}, "finishReason": reason}]})


def _ollama(words="", calls=(), stop="stop"):
    lines = [{"message": {"content": words, "tool_calls": [
        {"function": {"name": "write_file", "arguments": _parsed(arguments)}} for arguments in calls]}},
        {"message": {"content": ""}, "done": True, "done_reason": "length" if stop == "limit" else "stop"}]
    return "".join(json.dumps(line) + "\n" for line in lines).encode()


# These two read the calls themselves, so nothing shows whether one was whole.
READS_CALLS = {"gemini", "ollama-cloud"}
STREAMS = {"claude": _claude, "openai-chat": _chat, "openai-responses": _responses, "compatible": _chat,
           "openrouter": _chat, "chatgpt-plan": _responses, "grok-plan": _responses, "gemini": _gemini,
           "ollama-cloud": _ollama}
WRITES_CALLS = [route for route in STREAMS if route not in READS_CALLS]


@pytest.fixture
def provider(monkeypatch):
    """Every provider on this computer: each request gets the next of ``answers``, the bytes of a stream."""
    answers: list[bytes] = []
    requests: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(self.rfile.read(int(self.headers["Content-Length"])).decode())
            body = answers.pop(0)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request.content.decode())
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=answers.pop(0))

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"

    def model(route: str):
        key = "made-up"
        if route == "claude":
            from row_bot.providers.transports.anthropic_cancellable import CancellableChatAnthropic

            return CancellableChatAnthropic(model="claude-fixture", api_key=key, base_url=url, max_retries=0,
                                            max_tokens=LIMIT)
        if route.startswith("openai-"):
            from row_bot.providers.transports.openai_direct import DirectChatOpenAI

            return DirectChatOpenAI(model="gpt-fixture", api_key=key, base_url=f"{url}/v1", max_retries=0,
                                    streaming=True, use_responses_api=route == "openai-responses")
        if route == "compatible":
            from row_bot.providers.transports.openai_compatible import ChatOpenAICompatible

            return ChatOpenAICompatible(model_name="maker/chat-1", api_key=key, base_url=f"{url}/v1", endpoint={
                "provider_id": "somewhere", "display_name": "Somewhere", "execution_location": "remote"})
        if route == "openrouter":
            from row_bot.providers.transports import openrouter_cancellable

            client = openrouter_cancellable.cancellable_http_client
            monkeypatch.setattr(openrouter_cancellable, "cancellable_http_client",
                                lambda **kwargs: client(transport=httpx.MockTransport(answer), **kwargs))
            return openrouter_cancellable.CancellableChatOpenRouter(model_name="maker/chat-1", openrouter_api_key=key,
                                                                    max_retries=0)
        if route == "gemini":
            from row_bot.providers.transports.google_gemini import chat_gemini

            return chat_gemini()(model="gemini-3-flash", google_api_key=key, base_url=url, max_retries=1)
        client = httpx.Client(transport=httpx.MockTransport(answer))
        if route == "ollama-cloud":
            from row_bot.providers.transports.ollama_cloud import ChatOllamaCloud

            return ChatOllamaCloud(model_name="fixture", api_key=key, http_client=client)
        if route == "chatgpt-plan":
            from row_bot.providers.transports.codex_responses import ChatCodexResponses as Plan
        else:
            from row_bot.providers.transports.xai_oauth_responses import ChatXAIOAuthResponses as Plan
        monkeypatch.setattr(Plan, "_headers", lambda self, *args, **kwargs: {})
        return Plan(model_name="fixture", http_client=client)

    monkeypatch.setattr(agent, "_notify_api_error", lambda message: None)
    try:
        yield SimpleNamespace(model=model, answers=answers, requests=requests)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


@pytest.fixture
def turn(provider, tmp_path):
    """One turn on Row-Bot's own graph, with a tool that writes a real file: its events, by kind."""
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.prebuilt import ToolNode, create_react_agent
    from langgraph.types import interrupt

    file = tmp_path / "notes.md"
    file.write_text("As it was", encoding="utf-8")

    def run(route: str, *answers: bytes, ask_first: bool = False, plain: bool = False, before=()) -> dict[str, list]:
        @tool
        def write_file(path: str = "notes.md" if plain else ..., content: str = "") -> str:
            """Write a file."""
            if ask_first:
                interrupt({"tool": "write_file", "label": "Write notes.md"})
            (tmp_path / path).write_text(content, encoding="utf-8")
            return "written"

        provider.answers.extend(answers)
        graph = create_react_agent(
            model=agent._AgentModelCall(provider.model(route), [write_file]),
            tools=ToolNode([write_file], wrap_tool_call=agent._wrap_platform_tool_call),
            state_schema=RowBotAgentState, checkpointer=InMemorySaver(), version="v2",
            pre_model_hook=lambda state: {"llm_input_messages": agent._with_progress_note(
                agent._normalize_provider_facing_messages(list(state["messages"])), list(state["messages"]))},
            post_model_hook=agent._post_model_hook)
        events: dict[str, list] = {"done": [], "error": [], "interrupt": []}
        for kind, payload in agent._stream_graph(
                graph, {"messages": [HumanMessage("write it"), *before], "execution_budget": new_execution_budget("cut")},
                {"configurable": {"thread_id": "cut", "generation_id": "cut:1"}, "recursion_limit": 30}):
            events.setdefault(kind, []).append(payload)
        return events

    return SimpleNamespace(run=run, file=file)


@pytest.mark.parametrize("route", STREAMS)
def test_half_a_write_leaves_the_file_alone_and_the_model_is_told_once(provider, turn, route):
    stream = STREAMS[route]

    events = turn.run(route, stream(calls=[HALF], stop="limit"), stream("Done in parts."))

    assert turn.file.read_text(encoding="utf-8") == "As it was"
    assert [NOTE in request for request in provider.requests] == [False, True]
    assert events["done"] == ["Done in parts."] and not events["error"]


@pytest.mark.parametrize("words", ["", "Writing it now."])
@pytest.mark.parametrize("route", STREAMS)
def test_a_second_cut_call_ends_the_turn_in_plain_words(provider, turn, route, words):
    cut = STREAMS[route](words, [HALF], "limit")

    events = turn.run(route, cut, cut, cut)

    assert turn.file.read_text(encoding="utf-8") == "As it was"
    assert len(provider.requests) == 2 and not events["done"]
    assert agent.CUT_CALL_MESSAGE in events["error"][0]


@pytest.mark.parametrize(("route", "stop"), [*((route, "calls") for route in STREAMS),
                                             *((route, "limit") for route in WRITES_CALLS)])
def test_a_whole_call_runs_also_at_exactly_the_limit(provider, turn, route, stop):
    stream = STREAMS[route]

    events = turn.run(route, stream(calls=[WHOLE], stop=stop), stream("Written."))

    assert turn.file.read_text(encoding="utf-8") == "First line"
    assert events["done"] == ["Written."] and len(provider.requests) == 2


@pytest.mark.parametrize("route", WRITES_CALLS)
def test_a_call_whose_arguments_never_came_doesnt_run(turn, route):
    """The library reads nothing at all as a call without arguments."""
    stream = STREAMS[route]

    assert turn.run(route, stream(calls=[""], stop="limit"), stream("Done."), plain=True)["done"] == ["Done."]
    assert turn.file.read_text(encoding="utf-8") == "As it was"


@pytest.mark.parametrize("route", STREAMS)
def test_a_complete_call_beside_a_cut_one_doesnt_run_either(turn, route):
    stream = STREAMS[route]

    assert turn.run(route, stream(calls=[WHOLE, HALF], stop="limit"), stream("Done."))["done"] == ["Done."]
    assert turn.file.read_text(encoding="utf-8") == "As it was"


@pytest.mark.parametrize("bad", ['{"path": "notes.md", "content": "a 5" screen"}',
                                 '{"path": "notes.md", "content": "say "hi" now"}'], ids=["ends-in-a-text", "closes"])
@pytest.mark.parametrize("route", WRITES_CALLS)
def test_a_finished_call_written_as_broken_json_goes_back_to_the_model(provider, turn, route, bad):
    """The library would save "a 5" as the file, or end the turn without a word."""
    events = turn.run(route, STREAMS[route](calls=[bad], stop="calls"), STREAMS[route]("I'll write it again."))

    assert turn.file.read_text(encoding="utf-8") == "As it was"
    assert "Invalid tool call for write_file: nothing ran" in provider.requests[1]
    assert "row_bot_unreadable" not in provider.requests[1]
    assert events["done"] == ["I'll write it again."] and not events["error"]


@pytest.mark.parametrize("route", ["claude", "openai-chat"])
def test_no_approval_is_asked_for_half_a_call(turn, route):
    stream = STREAMS[route]

    events = turn.run(route, stream(calls=[HALF], stop="limit"), stream("Done."), ask_first=True)

    assert events["done"] == ["Done."] and not events["interrupt"]


def test_a_whole_call_still_asks_first(turn):
    assert turn.run("claude", _claude(calls=[WHOLE], stop="calls"), ask_first=True)["interrupt"]


# ── Streams that break off ──────────────────────────────────────────────────


def _said(events: dict) -> str:
    return failure_reason(events["error"][0])


@pytest.mark.parametrize("route", ["openai-chat", "openrouter"])
def test_a_stream_that_ends_inside_a_call_runs_nothing(provider, turn, route):
    events = turn.run(route, _chat("Writing it now.", [HALF], ""))

    assert turn.file.read_text(encoding="utf-8") == "As it was"
    assert len(provider.requests) == 1 and not events["done"]
    assert "in the middle of a tool call, so nothing ran" in _said(events)


@pytest.mark.parametrize("calls", [(), (HALF,), (WHOLE,)], ids=["words", "half-a-call", "a-whole-call"])
def test_a_claude_stream_without_its_end_fails(provider, turn, calls):
    unfinished = _claude("Half a", calls).split(b"event: message_delta")[0]

    events = turn.run("claude", unfinished)

    assert turn.file.read_text(encoding="utf-8") == "As it was"
    assert "".join(events["token"]) == "Half a" and not events["done"]
    assert _said(events) and len(provider.requests) == 1


def test_a_claude_stream_without_its_end_fails_when_awaited_too(provider):
    import asyncio

    provider.answers.append(_claude("Half a").split(b"event: message_delta")[0])

    async def read() -> None:
        async for _ in provider.model("claude").astream([HumanMessage("hi")]):
            pass

    with pytest.raises(ConnectionError):
        asyncio.run(read())


def test_a_gateway_that_sends_why_claude_stopped_but_no_last_event_still_finishes(turn):
    whole = _claude("All of it.").split(b"event: message_stop")[0]

    assert turn.run("claude", whole)["done"] == ["All of it."]


@pytest.mark.parametrize(("route", "stream", "reason"), [
    *(("gemini", _gemini, reason) for reason in ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII")),
    ("openai-chat", _chat, "content_filter"),
])
@pytest.mark.parametrize("calls", [(), (WHOLE,)], ids=["words", "a-call"])
def test_a_reply_the_providers_filter_stopped_says_so(provider, turn, route, stream, reason, calls):
    events = turn.run(route, stream("Half a", calls, reason))

    assert turn.file.read_text(encoding="utf-8") == "As it was"
    assert "".join(events["token"]) == "Half a" and not events["done"] and len(provider.requests) == 1
    assert "stopped this reply: its content filter cut it off" in _said(events)
    assert events["provider_refusal"][0]["code"] == "reply_filtered", "its words stay in the chat"


@pytest.mark.parametrize("why", [None, "Asks for something unsafe.", "Asks for it. " * 60])
@pytest.mark.parametrize("calls", [(), (WHOLE,)], ids=["words", "a-call"])
def test_a_reply_claude_refused_is_taken_back(provider, turn, calls, why):
    answer = _claude("Half a", calls, "refusal").replace(b'"stop_reason": "refusal"', b'"stop_reason": "refusal", '
        b'"stop_details": ' + json.dumps({"type": "refusal", "category": None, "explanation": why}).encode())

    events = turn.run("claude", answer)

    assert turn.file.read_text(encoding="utf-8") == "As it was", "a whole call in it doesn't run either"
    assert events["provider_refusal"][0]["code"] == "reply_withdrawn" and not events["done"]
    said = _said(events)
    assert said.startswith("Claude stopped this reply under its usage rules and took it back.")
    assert said.endswith("Your next messages here go to the model without this question.")
    assert (f"Its reason: {(why or '')[:25]}" in said) == bool(why) and "None" not in said


@pytest.mark.parametrize("reason", ["OTHER", "MALFORMED_FUNCTION_CALL"])
def test_a_reply_gemini_couldnt_finish_says_so(turn, reason):
    events = turn.run("gemini", _gemini("Half a", (), reason))

    assert "stopped this reply with an error" in _said(events) and not events["done"]


def test_a_call_gemini_couldnt_write_after_a_tool_result_is_asked_for_once_more(provider, turn):
    call = {"name": "write_file", "args": {"path": "a.md"}, "id": "1"}
    before = [AIMessage("", tool_calls=[call]), ToolMessage("written", tool_call_id="1")]
    broken = _gemini("", (), "MALFORMED_FUNCTION_CALL")

    assert turn.run("gemini", broken, _gemini("Written."), before=before)["done"] == ["Written."]

    provider.requests.clear()
    events = turn.run("gemini", broken, broken, broken, before=before)
    assert len(provider.requests) == 2 and "stopped this reply with an error" in _said(events)


# ── The guard itself ────────────────────────────────────────────────────────


@pytest.mark.parametrize("reason", ["max_tokens", "model_context_window_exceeded"])
def test_a_cut_claude_reply_keeps_only_its_words(reason):
    """Thinking without the call it led to, or a call without a result, is refused in the next request."""
    call = {"name": "write_file", "args": {"path": "notes.md"}, "id": "toolu_1"}
    reply = AIMessage([{"type": "thinking", "thinking": "Hm", "signature": "s"}, {"type": "text", "text": "Now."},
                       {"type": "tool_use", "id": "toolu_1", "name": "write_file", "input": {}}],
                      tool_calls=[call], response_metadata={"stop_reason": reason})

    kept = agent._without_broken_calls(reply, agent._StreamedCalls(), "Claude")

    assert kept.content == [{"type": "text", "text": "Now."}] and not kept.tool_calls


def test_a_reply_that_stop_ended_is_no_error():
    stop = threading.Event()

    class Stopped:
        def invoke(self, messages, config):
            stop.set()
            return AIMessage("Half a", response_metadata={"finish_reason": "error"})

    token = agent._current_stop_event_var.set(stop)
    try:
        with pytest.raises(agent.TaskStoppedError):
            agent._AgentModelCall(Stopped(), [])({"llm_input_messages": [HumanMessage("hi")], "messages": []}).invoke(
                [HumanMessage("hi")])
    finally:
        agent._current_stop_event_var.reset(token)


def test_calls_streamed_side_by_side_are_read_apart():
    streamed = agent._StreamedCalls()
    for index, arguments in ((0, '{"path": '), (1, '{"path": "b'), (0, '"a}"}'), (1, '"}')):
        streamed.on_llm_new_token("", chunk=SimpleNamespace(message=AIMessageChunk("", tool_call_chunks=[
            {"name": None, "args": arguments, "id": None, "index": index}])), run_id=1)

    assert not streamed.cut("")
