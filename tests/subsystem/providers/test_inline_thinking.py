"""An answer never shows a model's thinking tags, live or saved, and keeps the ones it writes about (U110).

qwen3.8:27b's thinking came separately from Ollama, then a lone ``</think>`` in the answer's text, which was saved.
"""

from __future__ import annotations

import json

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.tools import StructuredTool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.prebuilt import create_react_agent

from row_bot.providers.inline_thinking import InlineThinking, split_inline_thinking
from row_bot.providers.transports.ollama_local import RowBotChatOllama
from row_bot.providers.transports.openai_compatible import ChatOpenAICompatible
from tests.helpers.fake_ollama import fake_streaming_ollama
from tests.helpers.fake_provider_http import Reply, fake_provider_http

pytestmark = pytest.mark.subsystem

LONE = "One tortoise, in the garden.\n</think>\n\n[Lease.pdf](/doc)"
PAIR = "<think>6 sevens.</think>It's 42."
# Tags in code are the answer's own words.
CODE = [
    "Qwen writes `<think>` first and `</think>` last.",
    "```\n<think>plan</think>\nanswer\n```",
    "1. Like this:\n\n   ~~~xml\n   <think>`plan`</think>\n   ~~~\n\nThat's all.",
    "````md\n```\n<think>\n```\n</think>\n````",
    "Use ``a ` <think> b`` there.",
]
# What only looks like the start of a tag.
WORDS = ["1 < 2", "a <", "<thinking> aloud", "</thin", "<b>bold</b>", "a <\n</t"]


def _read(pieces: list[str]) -> tuple[str, str]:
    reader = InlineThinking()
    parts = [part for piece in pieces for part in reader.feed(piece)] + reader.finish()
    return tuple("".join(words for kind, words in parts if kind == wanted) for wanted in ("text", "reasoning"))


def _cuts(text: str) -> list[list[str]]:
    """*text* in two pieces at every place, in three around every short middle, and a character at a time."""
    two = [[text[:at], text[at:]] for at in range(len(text) + 1)]
    three = [[text[:at], text[at:at + size], text[at + size:]] for size in (1, 2, 5) for at in range(len(text))]
    return [*two, *three, list(text)]


@pytest.mark.parametrize("text, answer, thinking", [
    (LONE, "One tortoise, in the garden.\n\n\n[Lease.pdf](/doc)", ""),
    (PAIR, "It's 42.", "6 sevens."),
    ("<think>a ` b</think>`x` </think>end", "`x` end", "a ` b"),
    ("It's 5` long.\n</think>Done", "It's 5` long.\nDone", ""),
    ("```\ncode\n```\n</think>Done", "```\ncode\n```\nDone", ""),
    *[(text, text, "") for text in [*CODE, *WORDS]],
])
def test_every_split_of_a_streamed_answer_reads_the_same(text: str, answer: str, thinking: str) -> None:
    for pieces in _cuts(text):
        assert _read(pieces) == (answer, thinking), pieces
    assert split_inline_thinking(text) == (answer, [thinking] if thinking else [])


def test_only_what_may_be_a_tag_waits_for_the_next_piece() -> None:
    reader = InlineThinking()

    assert reader.feed("Hello wor") == [("text", "Hello wor")]
    assert reader.feed("ld </thi") == [("text", "ld ")]
    assert reader.feed("s way") == [("text", "</this way")]


def test_thinking_left_open_ends_with_its_message() -> None:
    reader = InlineThinking()

    assert reader.feed("<think>still at it") == [("reasoning", "still at it")]
    assert reader.finish() == []
    assert reader.feed("The answer.") == [("text", "The answer.")]
    # Saved: nothing says where the thinking ends, so nothing is taken out.
    assert split_inline_thinking("Well <think>still at it") == ("Well <think>still at it", [])


def _saved(message: AIMessage, provider_id: str = "ollama") -> AIMessage:
    from row_bot import agent

    return agent._with_inline_thinking_moved(message, provider_id)


def test_a_lone_closing_tag_is_not_saved() -> None:
    saved = _saved(AIMessage(content=LONE, id="ai-1", additional_kwargs={"reasoning_content": "The lease says…"}))

    assert saved.content == "One tortoise, in the garden.\n\n\n[Lease.pdf](/doc)"
    assert saved.additional_kwargs["reasoning_content"] == "The lease says…"
    assert saved.id == "ai-1"


@pytest.mark.parametrize("text", CODE)
def test_code_that_shows_the_tags_is_saved_as_written(text: str) -> None:
    from row_bot.message_projection import langchain_messages_to_ui_messages

    message = AIMessage(content=text, id="ai-1")

    assert _saved(message) is message
    asked = HumanMessage(content="What does <think> mean? </think>", id="h1")
    assert [row["content"] for row in langchain_messages_to_ui_messages([asked, message])] == [asked.content, text]


def test_an_endpoint_that_replays_thinking_loses_only_a_stray_tag(monkeypatch) -> None:
    from row_bot import agent

    monkeypatch.setattr(agent, "_custom_endpoint_supports_reasoning_replay", lambda provider_id: True)
    came_apart = AIMessage(content="Done.</think>", additional_kwargs={"reasoning_content": "plan"})
    # No opening tag and no thinking of its own: what stands before the tag may be the thinking to send back.
    inline = AIMessage(content="plan</think>Done.")

    assert _saved(came_apart, "custom_openai_lab").content == "Done."
    assert _saved(inline, "custom_openai_lab") is inline


def test_a_decoder_shared_by_a_turns_calls_starts_each_message_afresh() -> None:
    from row_bot import agent

    decoder = agent._ReasoningTextStreamDecoder()
    pieces = [AIMessageChunk(content="<think>half"), AIMessageChunk(content="", chunk_position="last"),
              AIMessageChunk(content="2 <"), AIMessageChunk(content="", chunk_position="last")]

    assert [agent.decode_ai_stream_parts(piece, decoder) for piece in pieces] == [
        [{"type": "reasoning", "text": "half"}], [], [{"type": "text", "text": "2 "}], [{"type": "text", "text": "<"}]]


CALCULATE = StructuredTool.from_function(lambda expression: "4", name="calculate", description="Calculate.")


def _turn(model, thread_id: str) -> tuple[str, str, list]:
    """One turn through the Agent graph's own model call: what streamed as the answer, as thinking, and the state."""
    from row_bot import agent

    graph = create_react_agent(model=agent._AgentModelCall(model, [CALCULATE]), tools=[CALCULATE],
                               pre_model_hook=lambda state: {"llm_input_messages": state["messages"]},
                               checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": thread_id}}
    events = list(agent._stream_graph(graph, {"messages": [HumanMessage(content="How many?")]}, config))
    assert [event for event in events if event[0] == "error"] == []
    return ("".join(event[1] for event in events if event[0] == "token"),
            "".join(event[1] for event in events if event[0] == "thinking_token"),
            graph.get_state(config).values["messages"])


@pytest.mark.parametrize("tokens, answer, thinking", [
    (["One tortoise.\n", "</", "think", ">", "\n\nDone"], "One tortoise.\n\n\nDone", ""),
    (["<th", "ink>6 sevens.</thi", "nk>It's ", "42."], "It's 42.", "6 sevens."),
    (["Write `<thi", "nk>`, and 1 ", "<"], "Write `<think>`, and 1 <", ""),
], ids=["lone", "pair", "own words"])
def test_a_streamed_turn_shows_and_saves_the_same_answer(tokens: list[str], answer: str, thinking: str) -> None:
    with fake_streaming_ollama(tokens=tokens) as server:
        ollama = _turn(RowBotChatOllama(model=server.model, base_url=server.url, num_ctx=8_192), "ollama-tags")

    pieces = [{"choices": [{"index": 0, "delta": {"content": token}}]} for token in tokens]
    pieces.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
    body = "".join(f"data: {json.dumps(piece)}\n\n" for piece in pieces) + "data: [DONE]\n\n"
    with fake_provider_http([Reply(body=body.encode(), content_type="text/event-stream")]) as server:
        base_url = f"{server.url}/v1"
        compatible = _turn(ChatOpenAICompatible(model_name="m", base_url=base_url, endpoint={
            "provider_id": "custom_openai_llamacpp-8090", "base_url": base_url, "profile": "llama_cpp",
            "execution_location": "local",
            "last_probe": {"model_id": "m", "streaming_ok": True, "streaming_tool_calling": True}}), "compatible-tags")

    for shown, thought, messages in (ollama, compatible):
        assert (shown, thought) == (answer, thinking)
        assert messages[-1].content == answer
        assert messages[-1].additional_kwargs.get("reasoning_content", "") == thinking
