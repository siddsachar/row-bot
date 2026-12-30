"""Each message of a turn ends where it ends, whichever transport streams it (U110).

The answer's reader holds back what may be the start of a thinking tag ("a <") and remembers open code and thinking.
Both must end with their message: at its last piece, when a cut call is made again, and when the stream is cut or
stopped. These run whole turns against each transport's fake, on loopback.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import StructuredTool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.prebuilt import create_react_agent

from tests.helpers.fake_claude import install_fake_claude, text_reply, tool_reply
from tests.helpers.fake_ollama import fake_streaming_ollama
from tests.helpers.fake_provider_http import Reply, fake_provider_http
from tests.subsystem.providers.test_provider_settings_controls import store as store  # noqa: F401
from tests.subsystem.providers.test_stop_ends_requests import FAMILIES, _MESSAGE, _chat_chunk, _gemini, _sse

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

ARGUMENTS = {"expression": "6*7"}
CALCULATE = StructuredTool.from_function(lambda expression: "42", name="calculate", description="Calculate.")
# A code block the model never closes, then a tool call; the next message thinks in its text and ends in "<".
FIRST = ["I'll run this:\n``", "`\n6*7 ", "<"]
SECOND = ["<think>6 sev", "ens.</think>", "It's 42 a <"]


# One streamed reply in each wire format: these pieces of text, then a call of `calculate` if asked.

def _chat(pieces: list[str], call: bool) -> bytes:
    events = [_chat_chunk({"role": "assistant", "content": piece}) for piece in pieces]
    if call:
        events.append(_chat_chunk({"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {
            "name": "calculate", "arguments": json.dumps(ARGUMENTS)}}]}))
    return _sse(*events, _chat_chunk({}, "tool_calls" if call else "stop"), done=True)


def _anthropic(pieces: list[str], call: bool) -> bytes:
    events: list[dict] = [{"type": "message_start", "message": _MESSAGE},
                          {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}]
    events += [{"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": piece}}
               for piece in pieces]
    events.append({"type": "content_block_stop", "index": 0})
    if call:
        events += [{"type": "content_block_start", "index": 1, "content_block": {
                       "type": "tool_use", "id": "toolu_1", "name": "calculate", "input": {}}},
                   {"type": "content_block_delta", "index": 1, "delta": {
                       "type": "input_json_delta", "partial_json": json.dumps(ARGUMENTS)}},
                   {"type": "content_block_stop", "index": 1}]
    events += [{"type": "message_delta", "delta": {"stop_reason": "tool_use" if call else "end_turn",
                                                   "stop_sequence": None}, "usage": {"output_tokens": 1}},
               {"type": "message_stop"}]
    return _sse(*events, named=True)


def _responses(pieces: list[str], call: bool) -> bytes:
    events: list[dict] = [{"type": "response.output_text.delta", "delta": piece} for piece in pieces]
    output = []
    if call:
        output = [{"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "calculate",
                   "arguments": json.dumps(ARGUMENTS), "status": "completed"}]
        events.append({"type": "response.output_item.done", "output_index": 1, "item": output[0]})
    events.append({"type": "response.completed", "response": {"id": "r1", "status": "completed", "output": output}})
    return _sse(*events, named=True)


def _ollama(pieces: list[str], call: bool) -> bytes:
    messages: list[dict] = [{"role": "assistant", "content": piece} for piece in pieces]
    if call:
        messages.append({"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "calculate", "arguments": ARGUMENTS}}]})
    lines = [{"model": "m", "message": message, "done": False} for message in messages]
    lines.append({"model": "m", "message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop"})
    return b"".join(json.dumps(line).encode() + b"\n" for line in lines)


def _google(pieces: list[str], call: bool) -> bytes:
    events = [_gemini(piece) for piece in pieces]
    if call:
        events.append({"candidates": [{"index": 0, "content": {"role": "model", "parts": [
            {"functionCall": {"name": "calculate", "args": ARGUMENTS}}]}}], "modelVersion": "gemini-2.5-flash"})
    return _sse(*events, _gemini("", finishReason="STOP"))


WIRE = {"openai": _chat, "openrouter": _chat, "openai_compatible": _chat, "local_openai_compatible": _chat,
        "anthropic": _anthropic, "custom_anthropic": _anthropic, "google": _google,
        "codex": _responses, "xai_sign_in": _responses, "ollama_cloud": _ollama}
TRANSPORTS = [*WIRE, "ollama", pytest.param("claude_plan", marks=pytest.mark.slow)]  # It starts real processes.


def test_every_faked_transport_is_covered() -> None:
    assert set(WIRE) == set(FAMILIES)


def _faked(name: str, url: str, monkeypatch) -> Any:
    model = FAMILIES[name].build(url, monkeypatch)
    if name == "local_openai_compatible":  # It streams beside tools once a check has seen it do so.
        model.endpoint["last_probe"] = {"model_id": "m", "streaming_ok": True, "streaming_tool_calling": True}
    return model


def _claude_events(pieces: list[str], call: bool) -> list[dict[str, Any]]:
    text = text_reply("".join(pieces))
    if not call:
        return text
    called = tool_reply("calculate", ARGUMENTS)
    blocks = [event for event in text if event.get("event", {}).get("type", "").startswith("content_block")]
    return [called[0], *blocks, *called[1:]]


@contextmanager
def _model(name: str, replies: list[tuple[list[str], bool]], monkeypatch, tmp_path) -> Iterator[Any]:
    if name == "ollama":
        from row_bot.providers.transports.ollama_local import RowBotChatOllama

        calls = [{"function": {"name": "calculate", "arguments": ARGUMENTS}}]
        with fake_streaming_ollama(tokens=[], replies=[{"tokens": pieces, "tool_calls": calls if call else []}
                                                       for pieces, call in replies]) as server:
            yield RowBotChatOllama(model=server.model, base_url=server.url, num_ctx=8_192)
    elif name == "claude_plan":
        from row_bot.providers.transports.claude_plan_cli import ChatClaudePlan

        install_fake_claude(tmp_path, monkeypatch, replies=[_claude_events(*reply) for reply in replies])
        yield ChatClaudePlan(model_name="claude-sonnet-5")
    else:
        family = FAMILIES[name]
        with fake_provider_http([Reply(body=WIRE[name](*reply), content_type=family.content_type)
                                 for reply in replies]) as server:
            yield _faked(name, server.url, monkeypatch)


def _turn(model: Any, thread_id: str, *, stop: threading.Event | None = None,
          stop_at: Callable[[tuple], bool] = lambda event: False) -> tuple[str, str, list[str]]:
    """One turn through the Agent graph: what was shown as the answer and as thinking, and the errors."""
    from row_bot import agent

    graph = create_react_agent(model=agent._AgentModelCall(model, [CALCULATE]), tools=[CALCULATE],
                               pre_model_hook=lambda state: {"llm_input_messages": state["messages"]},
                               checkpointer=InMemorySaver())
    events = []
    for event in agent._stream_graph(graph, {"messages": [HumanMessage(content="What is 6*7?")]},
                                     {"configurable": {"thread_id": thread_id}}, stop_event=stop):
        events.append(event)
        if stop is not None and stop_at(event):
            stop.set()
    return ("".join(event[1] for event in events if event[0] == "token"),
            "".join(event[1] for event in events if event[0] == "thinking_token"),
            [str(event[1]) for event in events if event[0] == "error"])


@pytest.mark.parametrize("name", TRANSPORTS)
def test_open_code_before_a_tool_call_ends_with_its_message(name: str, store, monkeypatch, tmp_path) -> None:
    with _model(name, [(FIRST, True), (SECOND, False)], monkeypatch, tmp_path) as model:
        shown, thinking, errors = _turn(model, f"ends-{name}")

    assert errors == []
    before, _, after = shown.partition("It's 42")
    assert before.strip() == "".join(FIRST)
    assert after == " a <"
    assert thinking == "6 sevens."


@pytest.mark.parametrize("name", WIRE)
def test_a_stream_cut_after_a_possible_tag_shows_it(name: str, monkeypatch, tmp_path) -> None:
    whole = WIRE[name](["It's 42 a <"], False)
    cut = whole[:whole.index(b"42 a <") + len(b"42 a <")]
    cut += whole[len(cut):].split(b"\n", 1)[0] + b"\n\n"
    family = FAMILIES[name]
    with fake_provider_http([Reply(body=cut, content_type=family.content_type)]) as server:
        shown, _thinking, _errors = _turn(_faked(name, server.url, monkeypatch), f"cut-{name}")

    assert shown == "It's 42 a <"


class _Scripted(BaseChatModel):
    """Streams each call's (text, id) pieces; an exception in the script cuts the call there."""

    calls: list[list[Any]]

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **_kwargs: Any) -> Any:
        return self

    def _generate(self, *_args: Any, **_kwargs: Any) -> Any:
        raise NotImplementedError

    def _stream(self, messages: Any, stop: Any = None, run_manager: Any = None, **_kwargs: Any) -> Iterator[Any]:
        for piece in self.calls.pop(0):
            if isinstance(piece, Exception):
                raise piece
            text, message_id = piece
            yield ChatGenerationChunk(message=AIMessageChunk(content=text, id=message_id))


def test_an_id_that_changes_inside_a_message_does_not_end_it() -> None:
    """The Responses API names the response first, then its message; some servers send their id late."""
    model = _Scripted(calls=[[("<think>6 sev", None), ("ens.</thi", "resp_1"), ("nk>It's ", "msg_1"), ("42.", "x")]])

    assert _turn(model, "ids") == ("It's 42.", "6 sevens.", [])


def test_a_call_cut_and_made_again_starts_afresh() -> None:
    from row_bot import agent

    decoder = agent._ReasoningTextStreamDecoder()
    first, again = {"langgraph_node": "agent"}, {"langgraph_node": "agent"}
    pieces = [("```\na <", "lc_run--1", first), ("<think>6 sevens.</think>42", "lc_run--2", again)]

    assert [agent.decode_ai_stream_parts(AIMessageChunk(content=text, id=name), decoder, call)
            for text, name, call in pieces] == [
        [{"type": "text", "text": "```\na "}],
        [{"type": "text", "text": "<"}, {"type": "reasoning", "text": "6 sevens."}, {"type": "text", "text": "42"}]]


def test_an_error_mid_answer_still_shows_what_was_held() -> None:
    shown, _thinking, errors = _turn(_Scripted(calls=[[("It's a <", None), RuntimeError("connection lost")]]), "error")

    assert shown == "It's a <"
    assert len(errors) == 1


def test_stop_still_shows_what_was_held() -> None:
    model = _Scripted(calls=[[("It's a <", None), ("b", None), ("c", None)]])

    shown, _thinking, _errors = _turn(model, "stop", stop=threading.Event(), stop_at=lambda event: event[0] == "token")

    assert shown == "It's a <"


def test_a_tool_call_inside_thinking_does_not_end_the_thinking() -> None:
    """The saved message is read whole, so what follows the call in the same message is thinking live too."""
    from row_bot import agent

    decoder, call = agent._ReasoningTextStreamDecoder(), {}
    pieces = [AIMessageChunk(content="<think>Let me "),
              AIMessageChunk(content="", tool_call_chunks=[{"name": "calculate", "args": "{}", "id": "1", "index": 0}]),
              AIMessageChunk(content="count.</think>Done", chunk_position="last")]

    assert [part for piece in pieces for part in agent.decode_ai_stream_parts(piece, decoder, call)] == [
        {"type": "reasoning", "text": "Let me "}, {"type": "reasoning", "text": "count."},
        {"type": "text", "text": "Done"}]
