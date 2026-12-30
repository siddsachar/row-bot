"""The picture a browser or computer action keeps goes with the model's next request, through a real Agent turn.

LangGraph hands the pre-model hook its config only when it is typed RunnableConfig. Typed ``dict``, the hook got
None, built every request with no thread, and the picture kept for the chat was never sent: a model that sees
images worked from the text alone (found by the 5.6 W2 check, 22 Dec).
"""

from __future__ import annotations

import contextvars
import copy

import pytest
from langchain_core.messages import HumanMessage
from langchain_core.tools import tool

from tests.helpers.agent_requests import AgentConversation, text_of_tokens, tool_contents, wire
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = [pytest.mark.subsystem]


@tool
def look(target: str) -> str:
    """Act on the page, then keep its picture for the model, as the browser and computer tools do."""
    from row_bot.agent import get_current_thread_id
    from row_bot.browser import model_view

    model_view.keep(get_current_thread_id(), b"\xff\xd8\xff\xe0" + target.encode(), caption=f"{target} after it")
    return "Clicked."


def _captions(request: list) -> list[str]:
    return [part["text"] for message in request if isinstance(message, HumanMessage)
            and isinstance(message.content, list) for part in message.content
            if isinstance(part, dict) and part.get("type") == "text"]


def _images(request: list) -> int:
    return sum(1 for message in request if isinstance(message, HumanMessage) and isinstance(message.content, list)
               for part in message.content if isinstance(part, dict) and part.get("type") == "image_url")


@pytest.fixture
def sees(monkeypatch):
    from row_bot.browser import model_view

    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: True)


def test_the_picture_an_action_kept_is_in_the_next_request(monkeypatch, sees):
    model = ScriptedModel(responses=[asks(call("look", "c1", target="page")), says("It shows the form.")])
    model.seen = []

    AgentTurns(monkeypatch, model, [look]).send("What does the page show?")

    assert len(model.seen) == 2
    assert _captions(model.seen[0]) == []
    assert _captions(model.seen[1]) == ["page after it"]


def test_five_actions_send_only_the_latest_picture_each_time(monkeypatch, sees):
    steps = [asks(call("look", f"c{step}", target=f"step {step}")) for step in range(1, 6)]
    model = ScriptedModel(responses=[*steps, says("Done.")])
    model.seen = []

    AgentTurns(monkeypatch, model, [look]).send("Fill in the form.")

    assert len(model.seen) == 6
    assert [_images(request) for request in model.seen] == [0, 1, 1, 1, 1, 1]
    assert [_captions(request) for request in model.seen[1:]] == [[f"step {step} after it"] for step in range(1, 6)]


def test_another_chats_picture_never_goes_with_this_one(monkeypatch, sees):
    from row_bot.browser import model_view

    model_view.keep("another-chat", b"\xff\xd8\xff\xe0other", caption="Another chat's page")
    model = ScriptedModel(responses=[asks(call("look", "c1", target="page")), says("Done.")])
    model.seen = []

    AgentTurns(monkeypatch, model, [look]).send("What does the page show?")

    assert _captions(model.seen[1]) == ["page after it"]


@pytest.mark.parametrize("window", [200_000, 32_000])
def test_a_long_turn_is_trimmed_as_before_now_the_hook_has_its_config(monkeypatch, window):
    """The hook built requests with no config until now; with the turn's config, a long turn on a long-context
    model and on a 32K one comes out the same (a typed turn, no picture kept)."""

    import row_bot.agent as agent

    conversation = AgentConversation(agent, monkeypatch, context_window=window, compact_at=window * 3 // 4,
                                     usable=window * 3 // 4)
    for turn in range(6):
        conversation.say(f"Read part {turn}.")
        for part in range(3):
            conversation.tool("workspace_read_file", text_of_tokens(f"part {turn}.{part}", window // 20))
        conversation.answer(f"Part {turn} read.")
    conversation.say("Sum it up.")
    generation = f"{conversation.thread_id}-turn-{conversation.turns}"
    config = {"configurable": {"thread_id": conversation.thread_id, "generation_id": generation,
                               "runtime_surface": "normal_chat"}}

    def request(with_config: bool) -> list:
        state = copy.deepcopy(conversation.state)

        def prepare() -> dict:
            agent._set_active_runtime_context(
                thread_id=conversation.thread_id, runtime_surface="normal_chat", requested_runtime_mode="agent",
                selected_runtime_mode="agent", generation_id=generation, model_override=conversation.policy.model_ref,
                enabled_tool_names=("filesystem",),
            )
            return agent._pre_model_trim(state, config if with_config else None)

        return list(contextvars.copy_context().run(prepare)["llm_input_messages"])

    before, now = request(False), request(True)

    assert wire(now) == wire(before)
    # The turn was trimmed (older results shortened or left out), so the comparison covers the trimming.
    assert tool_contents(before) != tool_contents(conversation.state["messages"])
