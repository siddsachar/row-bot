"""A model that keeps searching for a tool it has found is told how to run it, and doesn't go round for 26 searches.

A qwen3.8:27b chat (30 Dec 2026) searched for edit_video and media_find 26 times in ever-changing words. The result told
it to call edit_video(...) by its name, which wasn't in its tool list; other words got round the repeat check, the
answer to the same words left the schema out, and the row of its own searches is what it went on copying. The queries
below are that chat's, in its order.
"""
from __future__ import annotations

import json

from langchain_core.tools import tool
import pytest

from row_bot.tools.discovery import ExternalToolRecord, build_tool_discovery_tools
from tests.contracts.client_platform.test_headless_lifecycle import platform  # noqa: F401
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = pytest.mark.subsystem

ITS_SEARCHES = [
    {"query": "edit_video check video"}, {"query": "edit_video check action", "limit": 1},
    {"query": "invoke edit_video", "limit": 1}, {"query": "edit_video", "limit": 1},
    {"query": "edit_video check", "limit": 1}, {"query": "run edit_video check on hop short.mp4", "limit": 1},
]
RUN_IT = 'tool_invoke(name="edit_video", arguments={...})'


@pytest.fixture
def turns(platform, monkeypatch):  # noqa: F811
    """A chat with tool_search and tool_invoke over the video tools, and the calls that reached edit_video."""
    checked: list[list[str]] = []

    @tool
    def edit_video(action: str, inputs: list[str]) -> str:
        """Edit videos into one MP4 in this chat: trim, join, speed; check looks for faults."""
        checked.append(inputs)
        return "The picture jumps at 0:01.2."

    @tool
    def video(prompt: str) -> str:
        """Make a video from pictures and words."""
        return "made"

    @tool
    def media_find(query: str) -> str:
        """Find media from any chat by words, a tag or kind."""
        return "found"

    @tool
    def calculate(expression: str) -> str:
        """Work out an expression."""
        return "42"

    def record(item, parent):
        return ExternalToolRecord.from_tool(item, source="core", parent=parent)

    def start(*replies) -> AgentTurns:
        bridge = build_tool_discovery_tools(
            [record(edit_video, "video_editing"), record(video, "video"), record(media_find, "media")],
            context_tokens=32_768, invokable=[record(calculate, "calculator")], moved={"sums": record(calculate, "calculator")})
        started = AgentTurns(monkeypatch, ScriptedModel(responses=list(replies), seen=[]), [*bridge, calculate],
                             thread_id="conversation-a")
        started.checked = checked
        return started

    return start


def _searches(*asked: dict) -> list:
    return [asks(call("tool_search", f"search-{number}", **args)) for number, args in enumerate(asked)]


def _results(turns: AgentTurns) -> list[dict]:
    from row_bot import threads

    saved = threads.get_latest_checkpoint_messages(turns.thread_id)
    return [json.loads(message.content) for message in saved if message.type == "tool" and message.name == "tool_search"]


def test_the_same_tools_found_in_other_words_are_one_step_and_the_fifth_ends_the_turn(turns):
    chat = turns(*_searches(*ITS_SEARCHES), says("never reached"))

    chat.send("Run edit_video's check on hop short.mp4")

    first, *again = _results(chat)
    assert first["results"][0]["name"] == "edit_video" and RUN_IT in first["next"]
    assert len(first["results"]) > 1 and all("input_schema" in found for found in first["results"])
    assert [reply.get("error_code") for reply in again] == [None, None, "repeated_action_blocked", "no_progress"]
    for reply in again[:2]:  # The way to run it and its schema, once more: the first may be shortened by now.
        assert "don't search again" in reply["next"] and RUN_IT in reply["next"]
        assert reply["results"][0]["input_schema"] == first["results"][0]["input_schema"]
    assert len(chat.model.seen) == 5, "the turn ended before a sixth search"


def _asked(request: list) -> list[str]:
    return [found["args"]["query"] for message in request for found in getattr(message, "tool_calls", None) or []]


def test_a_row_of_repeated_searches_is_sent_as_its_first_and_its_latest(turns):
    """The model copies a row of its own searches whatever the last answers, so it isn't shown one."""
    chat = turns(*_searches(*ITS_SEARCHES), says("never reached"))

    chat.send("Run edit_video's check on hop short.mp4")

    queries = [search["query"] for search in ITS_SEARCHES]
    assert [_asked(request) for request in chat.model.seen] == [
        [], queries[:1], queries[:2], [queries[0], queries[2]], [queries[0], queries[3]]]
    for request in chat.model.seen:  # Every call sent has its answer, and no answer comes without its call.
        assert [c["id"] for m in request for c in getattr(m, "tool_calls", None) or []] == [
            m.tool_call_id for m in request if m.type == "tool"]
    assert len(_results(chat)) == 5, "the chat itself keeps them all"


def test_searches_with_other_work_between_them_are_all_sent(turns):
    between = [asks(call("calculate", f"sum-{number}", expression=str(number))) for number in range(3)]
    searches = _searches(*ITS_SEARCHES[:4])
    chat = turns(searches[0], between[0], searches[1], between[1], searches[2], between[2], searches[3], says("Done."))

    chat.send("Check it")

    assert len([message for message in chat.model.seen[-1] if message.type == "tool"]) == 7


def test_the_way_the_result_names_runs_the_tool(turns):
    chat = turns(*_searches(*ITS_SEARCHES[:2]), asks(call(
        "tool_invoke", "run", name="edit_video", arguments={"action": "check", "inputs": ["hop short.mp4"]})),
        says("It jumps at 0:01.2."))

    chat.send("Run edit_video's check on hop short.mp4")

    assert chat.checked == [["hop short.mp4"]]


def test_searches_that_find_another_tool_or_nothing_are_no_repeat(turns):
    asked = [{"query": "edit_video", "limit": 1}, {"query": "media_find", "limit": 1}, {"query": "video", "limit": 1},
             {"query": "zzz"}, {"query": "qqq"}, {"query": "xxx"}, {"query": "www"}, {"query": "vvv"}]
    chat = turns(*_searches(*asked), says("There is no tool for that."))

    chat.send("Do it")

    replies = _results(chat)
    assert len(replies) == len(asked) and all(reply["ok"] for reply in replies)
    assert not any("don't search again" in reply.get("next", "") for reply in replies)


def test_a_tool_the_model_has_is_called_by_its_name(turns):
    chat = turns(*_searches({"query": "sums"}), says("Done."))

    chat.send("Add these up")

    assert "calculate(...) by its name" in _results(chat)[0]["next"]


def test_each_turn_starts_afresh(turns):
    chat = turns(*_searches(ITS_SEARCHES[0]), says("Done."), *_searches(ITS_SEARCHES[1]), says("Done."))

    chat.send("Check it")
    chat.send("Check it once more")

    assert not any("don't search again" in reply["next"] for reply in _results(chat))
