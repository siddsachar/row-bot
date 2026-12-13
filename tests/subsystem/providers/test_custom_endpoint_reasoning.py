"""A custom OpenAI-compatible endpoint (``row-bot run --base-url`` uses one) gets what the model needs between its
tool calls, as the OpenRouter route does:

- the model's own reasoning goes back with its tool calls within the turn, in the form the server sent it;
- the endpoint's reasoning effort goes in its API style's field;
- an endpoint that refuses either by name gets the request again without it;
- tool rounds stream where streamed tool calls are known to work, their arguments put back together;
- an empty answer is asked for once more, then the step ends saying so.

Requests go to a scripted endpoint on loopback that records each body; nothing leaves the machine.
"""

from __future__ import annotations

import json

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool

import row_bot.providers.runtime as runtime
from row_bot.providers import custom
from tests.helpers.fake_chat_endpoint import MODEL, ScriptedReply, fake_chat_endpoint, text
from tests.helpers.learning_turns import AgentTurns

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

LOOKED: list[str] = []
PLAN = "Plan: look in src first, then count what is there."
REPLAY_FIELDS = ("reasoning", "reasoning_content", "reasoning_details")


@tool
def look(path: str) -> str:
    """List a folder."""
    LOOKED.append(path)
    return "It holds three files."


@pytest.fixture(autouse=True)
def _own_provider_config(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    from row_bot import secret_store

    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(secret_store, "_backend_override", secret_store.MemoryBackend())
    LOOKED.clear()


def _model(endpoint_id: str, url: str, *, declared: bool = False, **settings):
    custom.save_custom_endpoint({"id": endpoint_id, "base_url": url, "transport": "openai_chat",
                                 "auth_required": False, **settings})
    if declared:  # As row-bot run keeps its endpoint's model: streamed tool calls are expected to work.
        custom.declare_endpoint_model(endpoint_id, MODEL)
    return runtime.create_chat_model(MODEL, provider_id=custom.custom_provider_id(endpoint_id))


def _assistant_messages(body: dict) -> list[dict]:
    return [item for item in body["messages"] if item["role"] == "assistant"]


@pytest.mark.parametrize("details", [False, True], ids=["reasoning_content", "reasoning_details"])
@pytest.mark.parametrize("declared", [False, True], ids=["not-streamed", "streamed"])
def test_the_models_reasoning_goes_back_with_its_tool_calls_within_the_turn_only(monkeypatch, details, declared):
    script = [ScriptedReply(tool_calls=(("look", {"path": "src"}),), reasoning=PLAN, details=details),
              ScriptedReply(text="Three files.", reasoning="Counted.", details=details)]
    with fake_chat_endpoint(script) as fake:
        turns = AgentTurns(monkeypatch, _model(f"think-{details}-{declared}", fake.url, declared=declared), [look])
        turns.send("What is in src?")
        turns.send("And how many is that?")

    first, second, later = fake.agent_requests()[:3]
    assert LOOKED == ["src"], "the tool call came whole, its arguments put back together"
    assert {first["stream"], second["stream"]} == {declared}
    [asked] = _assistant_messages(second)
    sent = {name: asked[name] for name in REPLAY_FIELDS if name in asked}
    if details:  # OpenRouter's form, as it came (a streamed one's parts joined by their index).
        assert sent == {"reasoning": PLAN, "reasoning_details": [
            {"type": "reasoning.text", "text": PLAN, "format": "fake-v1", "index": 0}]}
    else:  # DeepSeek's form.
        assert sent == {"reasoning_content": PLAN}
    # The next turn starts afresh: the last turn's reasoning stays with it.
    assert _assistant_messages(later) and not any(
        name in item for item in _assistant_messages(later) for name in REPLAY_FIELDS)


def test_an_endpoint_set_to_replay_reasoning_gets_it_for_the_whole_conversation(monkeypatch):
    script = [ScriptedReply(text="Three files.", reasoning=PLAN)]
    with fake_chat_endpoint(script) as fake:
        turns = AgentTurns(monkeypatch, _model("replay", fake.url, supports_reasoning_replay=True), [look])
        turns.send("What is in src?")
        turns.send("And how many is that?")

    [earlier] = _assistant_messages(fake.agent_requests()[1])
    assert earlier["reasoning_content"] == PLAN


def test_the_endpoints_reasoning_effort_goes_in_its_api_styles_field():
    with fake_chat_endpoint([text("Hi.")]) as chat:
        _model("effort-chat", chat.url, reasoning_effort="low").invoke("Hi")
        custom.save_custom_endpoint({"id": "effort-responses", "base_url": chat.url, "transport": "openai_responses",
                                     "auth_required": False, "reasoning_effort": "high"})
        responses = runtime.create_chat_model(MODEL, provider_id=custom.custom_provider_id("effort-responses"))
        _model("effort-off", chat.url, reasoning_effort="low", reasoning_mode="off").invoke("Hi")

    assert chat.requests[0]["reasoning_effort"] == "low"  # Chat Completions
    assert responses.extra_body["reasoning"] == {"effort": "high"}  # Responses
    assert "reasoning_effort" not in chat.requests[1], "thinking turned off sends no effort"


def test_an_endpoint_that_refuses_the_reasoning_fields_by_name_gets_each_request_again_without_them(monkeypatch):
    script = [ScriptedReply(tool_calls=(("look", {"path": "src"}),), reasoning=PLAN), text("Three files.")]
    with fake_chat_endpoint(script) as fake:
        fake.refuse = ("reasoning_effort", "reasoning_content")
        turns = AgentTurns(monkeypatch, _model("strict", fake.url, reasoning_effort="low"), [look])
        turns.send("What is in src?")
        turns.send("And how many is that?")

    assert LOOKED == ["src"]
    # Each refused once, then left out of every later request to this endpoint.
    assert [sorted(name for name in ("reasoning_effort", "reasoning_content")
                   if name in body or any(name in item for item in body["messages"])) for body in fake.refused] == [
        ["reasoning_effort"], ["reasoning_content"]]
    assert len(fake.agent_requests()) == 3
    assert not any("reasoning_effort" in body or any("reasoning_content" in item for item in body["messages"])
                   for body in fake.agent_requests())


@pytest.mark.parametrize("declared", [False, True], ids=["not-streamed", "streamed"])
def test_an_empty_answer_is_asked_for_once_more_then_the_step_says_so(declared):
    with fake_chat_endpoint([ScriptedReply(), text("Three files.")]) as fake:
        chunks = list(_model(f"empty-once-{declared}", fake.url, declared=declared).bind_tools([look]).stream("Hi"))
    assert "".join(str(chunk.content) for chunk in chunks if isinstance(chunk, AIMessageChunk)) == "Three files."
    assert len(fake.agent_requests()) == 2

    with fake_chat_endpoint([ScriptedReply(reasoning="Hmm.")]) as fake:
        model = _model(f"empty-twice-{declared}", fake.url, declared=declared).bind_tools([look])
        with pytest.raises(RuntimeError, match=f"sent an empty answer twice for {MODEL}"):
            list(model.stream("Hi"))
    assert len(fake.agent_requests()) == 2, "asked once more, never again"


def _request_only_messages(monkeypatch) -> dict[str, HumanMessage]:
    """The messages Row-Bot adds to one request only, as their producers build them."""
    import row_bot.agent as agent
    from row_bot.browser import model_view

    tool_result = ToolMessage(content="page", tool_call_id="call-2")
    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: True)
    model_view.keep("picture-thread", b"\xff\xd8jpeg")
    *_, picture = model_view.with_page_picture([tool_result], "picture-thread")
    model_view.forget("picture-thread")
    silent = [AIMessage(content="", tool_calls=[{"name": "look", "args": {}, "id": f"c-{index}"}])
              for index in range(agent.SILENT_ROUNDS)]
    monkeypatch.setattr(agent, "_interactive_progress_contract", lambda surface: "on")
    *_, note = agent._with_progress_note([tool_result], silent)
    return {"progress note": note, "page picture": picture}


def test_a_message_added_to_one_request_only_keeps_the_turns_reasoning_and_the_cached_prefix(monkeypatch):
    """F1 (13 Dec): a progress note or page picture at the end of a request counted as a new turn, so that
    request alone sent none of the turn's reasoning, and it and the request after it missed the prompt cache."""
    from row_bot.providers.transports.openai_compatible import _openai_messages

    def step(index: int) -> list:
        return [AIMessage(content="", additional_kwargs={"reasoning_content": f"{PLAN} ({index})"},
                          tool_calls=[{"name": "look", "args": {"path": "src"}, "id": f"call-{index}"}]),
                ToolMessage(content="It holds three files.", tool_call_id=f"call-{index}")]

    turn = [SystemMessage(content="You are Row-Bot."), HumanMessage(content="What is in src?"), *step(1), *step(2)]
    endpoint = {"provider_id": "custom_think"}
    plain = _openai_messages(turn, endpoint=endpoint, include_tool_fields=True)
    for name, extra in _request_only_messages(monkeypatch).items():
        with_extra = _openai_messages([*turn, extra], endpoint=endpoint, include_tool_fields=True)
        assert [item.get("reasoning_content") for item in _assistant_messages({"messages": with_extra})] == [
            f"{PLAN} (1)", f"{PLAN} (2)"], name
        assert json.dumps(with_extra[:len(plain)]) == json.dumps(plain), name


def test_every_request_of_a_turn_with_a_progress_note_starts_with_the_one_before_it(monkeypatch):
    """F1 at the Agent: the request with the note and the one after it start with the bytes of the request before."""
    script = [ScriptedReply(tool_calls=(("look", {"path": f"src/{index}"}),), reasoning=f"{PLAN} ({index})")
              for index in range(5)] + [text("Three files in each.")]
    with fake_chat_endpoint(script) as fake:
        turns = AgentTurns(monkeypatch, _model("noted", fake.url, declared=True), [look])
        turns.send("What is in each folder of src?")

    requests = [body["messages"] for body in fake.agent_requests()]
    noted = [index for index, messages in enumerate(requests)
             if messages[-1]["role"] == "user" and str(messages[-1]["content"]).startswith("Row-Bot note")]
    assert noted, "the silent rounds were followed by a progress note"
    for earlier, later in zip(requests, requests[1:]):
        kept = earlier[:-1] if any(earlier is requests[index] for index in noted) else earlier
        assert json.dumps(later[:len(kept)]) == json.dumps(kept)
    for index in noted:
        assert all("reasoning_content" in item for item in _assistant_messages({"messages": requests[index]}))
