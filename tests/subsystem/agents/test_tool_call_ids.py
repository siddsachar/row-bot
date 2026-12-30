"""Every tool call of a chat has an id of its own: the graph skips a call whose id already has a result."""

# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

import json
import re

import httpx
import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.prebuilt import ToolNode, create_react_agent
from langgraph.types import Command, interrupt

from row_bot import agent
from row_bot.agent_budget import RowBotAgentState, new_execution_budget
from tests.subsystem.agents.test_interactive_progress_contract import _quiet_prompt_dependencies
from tests.subsystem.providers.test_cut_tool_calls import STREAMS, provider  # noqa: F401

pytestmark = pytest.mark.subsystem

KIMI = "functions.save_note:0"


def _call(text: str, call_id: str | None = "call_0") -> dict:
    return {"name": "save_note", "args": {"text": text}, "id": call_id, "type": "tool_call"}


class Scripted(FakeMessagesListChatModel):
    sent: list = []

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.sent.append(list(messages))
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


@pytest.fixture
def chat(monkeypatch):
    """A saved chat on Row-Bot's own graph, whose replies are written by the test."""
    _quiet_prompt_dependencies(agent, monkeypatch)
    ran: list[str] = []
    saver = InMemorySaver()
    config = {"configurable": {"thread_id": "ids", "generation_id": "ids:1"}, "recursion_limit": 60}

    def graph(replies: list, *, ask_first: bool = False):
        @tool
        def save_note(text: str) -> str:
            """Save a note."""
            if ask_first:
                interrupt({"tool": "save_note"})
            ran.append(text)
            return f"saved {text}"

        model = Scripted(responses=replies, sent=[])
        built = create_react_agent(
            model=agent._AgentModelCall(model, [save_note]), checkpointer=saver, version="v2",
            tools=ToolNode([save_note], wrap_tool_call=agent._wrap_platform_tool_call), state_schema=RowBotAgentState,
            pre_model_hook=agent._pre_model_trim, post_model_hook=agent._post_model_hook)
        built.sent = model.sent
        return built

    class Chat:
        def ask(self, *replies, **kwargs) -> list:
            self.graph = graph([*replies, AIMessage("Done.")], **kwargs)
            agent._set_active_runtime_context(thread_id="ids", runtime_surface="normal_chat",
                                              requested_runtime_mode="agent", selected_runtime_mode="agent",
                                              enabled_tool_names=[])
            self.graph.invoke({"messages": [HumanMessage("Save them")],
                               "execution_budget": new_execution_budget("ids")}, config)
            return self.messages

        def approve_after_a_restart(self, *replies) -> list:
            """The program closed while the card waited: another graph goes on from the saved chat."""
            self.graph = graph([*replies, AIMessage("Done.")], ask_first=True)
            self.graph.invoke(Command(resume=True), config)
            return self.messages

        def saved(self, *messages) -> None:
            graph([]).update_state(config, {"messages": list(messages)}, as_node="agent")

        @property
        def messages(self) -> list:
            return self.graph.get_state(config).values["messages"]

        @property
        def ids(self) -> list[str]:
            return [call["id"] for message in self.messages for call in getattr(message, "tool_calls", None) or []]

        @property
        def answered(self) -> list[str]:
            return [message.tool_call_id for message in self.messages if isinstance(message, ToolMessage)]

    made = Chat()
    made.ran = ran
    return made


@pytest.mark.parametrize("call_id", ["call_0", None, "", KIMI, "text_call_0"])
def test_a_call_with_no_id_or_a_used_one_runs(chat, call_id):
    messages = chat.ask(AIMessage("", tool_calls=[_call("one", call_id)]), AIMessage("", tool_calls=[_call("two", call_id)]))

    assert chat.ran == ["one", "two"] and messages[-1].content == "Done."
    assert len(set(chat.ids)) == 2 and all(chat.ids) and chat.answered == chat.ids
    if call_id:
        assert chat.ids[0] == call_id
        prefix = {KIMI: "functions.save_note:", "text_call_0": "text_call_"}.get(call_id, "")
        assert chat.ids[1].startswith(prefix)
    results = [message.content for message in chat.graph.sent[-1] if isinstance(message, ToolMessage)]
    assert results == ["saved one", "saved two"], "each result goes back with its own call"


def test_two_calls_with_one_id_in_a_reply_both_run_with_their_own_result(chat):
    chat.ask(AIMessage("", tool_calls=[_call("one"), _call("two"), _call("three", None)]))

    assert sorted(chat.ran) == ["one", "three", "two"] and len(set(chat.ids)) == 3
    texts = {message.tool_call_id: message.content for message in chat.messages if isinstance(message, ToolMessage)}
    assert [texts[call_id] for call_id in chat.ids] == ["saved one", "saved two", "saved three"]


def test_an_id_from_an_earlier_turn_is_used_even_when_the_request_no_longer_holds_it(chat, monkeypatch):
    chat.ask(AIMessage("", tool_calls=[_call("one")]))
    prepare = agent._prepare_agent_request

    def only_the_end(state, config, **kwargs):
        messages, *rest = prepare(state, config, **kwargs)
        return ([message for message in messages if not isinstance(message, ToolMessage)
                 and not getattr(message, "tool_calls", None)], *rest)

    monkeypatch.setattr(agent, "_prepare_agent_request", only_the_end)
    chat.ask(AIMessage("", tool_calls=[_call("two")]))

    assert chat.ran == ["one", "two"] and len(set(chat.ids)) == 2


def test_a_call_waiting_for_approval_keeps_its_id_and_runs_once(chat):
    chat.ask(AIMessage("", tool_calls=[_call("one")]), AIMessage("", tool_calls=[_call("two")]), ask_first=True)
    assert chat.ran == []

    # The model's next reply repeats the id; its card waits over a restart too.
    chat.approve_after_a_restart(AIMessage("", tool_calls=[_call("two")]))
    waiting = chat.ids
    assert chat.ran == ["one"] and len(set(waiting)) == 2 and chat.answered == waiting[:1]

    messages = chat.approve_after_a_restart()
    assert chat.ran == ["one", "two"] and messages[-1].content == "Done."
    assert chat.ids == waiting == chat.answered


def test_a_chat_saved_with_repeated_ids_goes_on(chat):
    """As 5.5.2 saved it: the second call was skipped, and its turn ended there."""
    chat.saved(HumanMessage("Save one"), AIMessage("", tool_calls=[_call("one")]),
               ToolMessage("saved one", tool_call_id="call_0", name="save_note"), AIMessage("", tool_calls=[_call("two")]))

    messages = chat.ask(AIMessage("", tool_calls=[_call("two")]), AIMessage("", tool_calls=[_call("three")]))

    assert chat.ran == ["two", "three"] and messages[-1].content == "Done."
    assert chat.ids[:2] == ["call_0", "call_0"] and len(set(chat.ids[1:])) == 3
    for request in chat.graph.sent:
        calls = [call["id"] for message in request for call in getattr(message, "tool_calls", None) or []]
        assert len(set(calls)) == len(calls)
        assert calls == [message.tool_call_id for message in request if isinstance(message, ToolMessage)]


def test_a_skipped_calls_stand_in_never_takes_another_calls_place():
    first, second = _call("one", "a"), _call("two", "b")
    kept = ToolMessage("saved two", tool_call_id="b", name="save_note")

    sent = agent._normalize_provider_facing_messages(agent._repair_trimmed_tool_messages(
        [HumanMessage("Hi"), AIMessage("", tool_calls=[first, second]), kept, HumanMessage("Go on")]))

    assert [message.tool_call_id for message in sent if isinstance(message, ToolMessage)] == ["a", "b"]
    assert sent[2].content.startswith("[Result not available") and sent[3].content == "saved two"


def test_a_new_id_reaches_the_replys_own_blocks_and_what_it_keeps_by_id():
    blocks = [{"type": "text", "text": "Now."}, {"type": "tool_use", "id": "a", "name": "save_note", "input": {}},
              {"type": "tool_use", "id": "a", "name": "save_note", "input": {}}]
    reply = AIMessage(blocks, tool_calls=[_call("one", "a"), _call("two", "a")],
                      additional_kwargs={"signatures": {"a": "x"}, "tool_calls": [{"id": "a"}], "reasoning_content": "Hm"})

    kept = agent._with_ids_of_their_own(reply, frozenset({"a"}))

    first, second = [call["id"] for call in kept.tool_calls]
    assert first != second and "a" not in {first, second}
    assert [block.get("id") for block in kept.content] == [None, first, second]
    assert kept.additional_kwargs == {"signatures": {first: "x", second: "x"}, "reasoning_content": "Hm"}


# ── What a provider is sent ─────────────────────────────────────────────────


@pytest.mark.parametrize(("name", "model", "shape"), [
    ("mistral", "mistral-large-latest", r"[A-Za-z0-9]{9}"), ("openrouter", "mistralai/devstral-2", r"[A-Za-z0-9]{9}"),
    ("anthropic", "claude-sonnet-5-6", r"[A-Za-z0-9_-]{1,64}"), ("openai", "gpt-5.5", r".{1,40}"),
])
def test_a_chat_begun_elsewhere_is_sent_with_ids_the_provider_takes(name, model, shape):
    ids = [KIMI, "toolu_01A09q90qw90lq917835lq9", "x" * 64, "call_0", "call_0"]
    chat = [message for index, call_id in enumerate(ids) for message in (
        AIMessage("", tool_calls=[_call(str(index), call_id)]), ToolMessage(str(index), tool_call_id=call_id))]

    def sent():
        return agent._normalize_provider_facing_messages(chat, provider_id=name, model_id=model)

    calls = [call["id"] for message in sent() for call in getattr(message, "tool_calls", None) or []]
    assert all(re.fullmatch(shape, call_id) for call_id in calls) and len(set(calls)) == len(ids)
    assert calls == [message.tool_call_id for message in sent() if isinstance(message, ToolMessage)]


ROUTES = {"claude": ("anthropic", "claude-fixture", r"[A-Za-z0-9_-]{1,64}"),
          "openai-chat": ("openai", "gpt-fixture", r".{1,40}"), "openai-responses": ("openai", "gpt-fixture", r".{1,40}"),
          "chatgpt-plan": ("codex", "gpt-fixture", r".{1,40}"), "grok-plan": ("xai_oauth", "grok-fixture", r".+"),
          "compatible": ("mistral", "mistral-large", r"[A-Za-z0-9]{9}"), "openrouter": ("openrouter", "maker/chat-1", r".+"),
          "gemini": ("google", "gemini-3-flash", r".+"), "ollama-cloud": ("ollama_cloud", "fixture", r".+")}


@pytest.mark.parametrize("route", ROUTES)
def test_a_chat_switched_to_another_provider_goes_on(provider, route):
    """The whole request, from a chat whose calls four other providers wrote, each in its own shape."""
    asked = {
        "toolu_01A09q90qw90lq917835lq9": {"content": [
            {"type": "text", "text": "Saving."},
            {"type": "tool_use", "id": "toolu_01A09q90qw90lq917835lq9", "name": "save_note", "input": {"text": "0"}}]},
        "call_" + "x" * 45: {"content": [
            {"type": "function_call", "id": "fc_1", "call_id": "call_" + "x" * 45, "name": "save_note",
             "arguments": '{"text": "1"}'}], "response_metadata": {"model_provider": "openai"}},
        KIMI: {"content": "", "additional_kwargs": {"reasoning_content": "Hm"}},
        "9d1f0a52-3f5c-4e6e-8f57-0c5a5f0f6a11": {"content": ""},
    }
    chat = [HumanMessage("Save them")]
    for index, call_id in enumerate([*asked, KIMI]):
        chat += [AIMessage(**asked[call_id], tool_calls=[_call(str(index), call_id)]),
                 ToolMessage(f"saved {index}", tool_call_id=call_id, name="save_note")]
    provider_id, model_id, shape = ROUTES[route]
    provider.answers.append(STREAMS[route]("Done."))

    list(provider.model(route).stream(agent._normalize_provider_facing_messages(
        [*chat, HumanMessage("Go on")], provider_id=provider_id, model_id=model_id,
        google_genai=route == "gemini")))

    calls, results = [], []

    def look(value, key=""):
        if isinstance(value, list):
            for item in value:
                look(item, key)
        elif isinstance(value, dict):
            if key == "tool_calls" or value.get("type") in {"tool_use", "function_call"}:
                calls.append(value.get("call_id") or value.get("id"))
            elif "functionCall" in value:
                calls.append(value["functionCall"]["args"]["text"])
            elif "functionResponse" in value:
                results.append(json.dumps(value["functionResponse"]["response"]).split("saved ")[1][0])
            elif value.get("tool_call_id") or value.get("tool_use_id") or value.get("type") == "function_call_output":
                results.append(value.get("tool_call_id") or value.get("tool_use_id") or value.get("call_id"))
            for name, item in value.items():
                look(item, name)

    [request] = provider.requests
    look(json.loads(request))
    if route != "ollama-cloud":  # Its API pairs them by order.
        assert calls == results and all(re.fullmatch(shape, call_id) for call_id in calls)
        assert len(set(calls)) == 5
    assert [request.index(f"saved {index}") for index in range(5)] == sorted(
        request.index(f"saved {index}") for index in range(5))


def test_a_repeated_kimi_id_keeps_its_form():
    chat = [message for index in range(3) for message in (
        AIMessage("", tool_calls=[_call(str(index), KIMI)]), ToolMessage(str(index), tool_call_id=KIMI))]
    sent = agent._normalize_provider_facing_messages(chat, provider_id="moonshot", model_id="kimi-k3")
    assert [message.tool_call_id for message in sent if isinstance(message, ToolMessage)] == [
        f"functions.save_note:{number}" for number in range(3)]


def test_a_provider_gets_its_own_ids_back_unchanged():
    for name, model, call_id in (("moonshot", "kimi-k3", "functions.a_tool_with_quite_a_long_name_indeed:12"),
                                     # A gateway that keeps Gemini's thought signature in the id.
                                     ("custom_openai_gateway", "gemini-3-pro", "call_1__thought__" + "Cv+/=" * 60),
                                     ("mistral", "mistral-large", "D681PevKs"), ("anthropic", "claude", "toolu_01A09q90")):
        [reply] = agent._normalize_provider_facing_messages(
            [AIMessage("", tool_calls=[_call("one", call_id)])], provider_id=name, model_id=model)
        assert reply.tool_calls[0]["id"] == call_id


@pytest.mark.parametrize("route", ["ollama-cloud", "compatible", "compatible-text"])
@pytest.mark.parametrize("stream", [True, False], ids=["stream", "whole"])
def test_a_call_a_server_gives_no_id_gets_one_of_its_own(route, stream):
    """Two replies, each with two calls without an id: four ids."""
    function = {"name": "save_note", "arguments": {"text": "one"}}
    other = {"name": "save_note", "arguments": {"text": "two"}}
    if route == "ollama-cloud":
        from row_bot.providers.transports.ollama_cloud import ChatOllamaCloud

        body = {"message": {"content": "", "tool_calls": [{"function": function}, {"function": other}]}, "done": True}
        model = ChatOllamaCloud(model_name="fixture", api_key="made-up", http_client=httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, text=json.dumps(body) + "\n"))))
        tools = []
    else:
        from row_bot.providers.transports.openai_compatible import ChatOpenAICompatible

        named = [{"index": index, "type": "function", "function": {**each, "arguments": json.dumps(each["arguments"])}}
                 for index, each in enumerate((function, other))]
        text = "".join(f"<tool_call><function=save_note><parameter=text>{each}</parameter></function></tool_call>"
                       for each in ("one", "two"))
        message = {"content": text} if route == "compatible-text" else {"content": None, "tool_calls": named}

        def answer(request):
            if not json.loads(request.content).get("stream"):
                return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": "tool_calls"}]})
            events = [{"choices": [{"index": 0, "delta": message}]},
                      {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}]
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text="".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n")

        model = ChatOpenAICompatible(
            model_name="maker/chat-1", api_key="made-up", base_url="http://127.0.0.1:1/v1",
            endpoint={"provider_id": "somewhere", "display_name": "Somewhere", "execution_location": "remote"},
            http_client=httpx.Client(transport=httpx.MockTransport(answer)))
        tools = [{"type": "function", "function": {"name": "save_note", "parameters": {"type": "object", "properties": {
            "text": {"type": "string"}}}}}]

    def reply():
        if not stream:
            return model.invoke([HumanMessage("hi")], **({"tools": tools} if tools else {}))
        total = None
        for chunk in model.stream([HumanMessage("hi")], **({"tools": tools} if tools else {})):
            total = chunk if total is None else total + chunk
        return total

    calls = [call for _ in range(2) for call in reply().tool_calls]
    assert [call["args"]["text"] for call in calls] == ["one", "two"] * 2
    assert len({call["id"] for call in calls}) == 4
    assert all(call["id"].startswith("text_call_") for call in calls) == (route == "compatible-text")
