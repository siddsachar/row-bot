"""Chats whose tool calls share an id, as 5.5.2 left them, come back: read without a write, and go on."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool

from tests.subsystem.client_protocol.test_conversation_fork_api import _fork
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem


def _asked(name: str, *ids: str) -> AIMessage:
    return AIMessage(id=name, content=f"Looking up {name}.", tool_calls=[
        {"name": "look_up", "args": {"query": f"{name}-{place}"}, "id": call_id, "type": "tool_call"}
        for place, call_id in enumerate(ids)])


def _told(name: str, call_id: str = "call_0") -> ToolMessage:
    return ToolMessage(id=name, content=f"Found {name}", tool_call_id=call_id, name="look_up")


# Each ends as 5.5.2 did: the last call was skipped, and the person's next message failed.
CHATS = {
    "one-call-each": [_asked("one", "call_0"), _told("t1"), _asked("two", "call_0")],
    "twice-in-a-reply": [_asked("one", "call_0", "call_0"), _told("t1"), _told("t2"), _asked("two", "call_0", "call_0")],
    "first-result-gone": [_asked("one", "call_0"), _asked("two", "call_0"), _told("t2"), _asked("three", "call_0")],
    "no-result-left": [_asked("one", "call_0"), _asked("two", "call_0")],
}


def _steps(page: dict) -> list[dict]:
    return [item for row in page["rows"] for group in row.get("traces") or [] for item in group["items"]]


@pytest.mark.parametrize("name", CHATS)
def test_a_chat_with_repeated_call_ids_comes_back(service, monkeypatch, name):
    from langgraph.prebuilt import ToolNode, create_react_agent

    from row_bot import agent, threads
    from row_bot.agent_budget import RowBotAgentState, new_execution_budget
    from row_bot.application.conversation_actions import _export_markdown
    from row_bot.application.conversation_search import history_window
    from tests.subsystem.agents.test_interactive_progress_contract import _quiet_prompt_dependencies
    from tests.subsystem.agents.test_tool_call_ids import Scripted

    messages = [HumanMessage(id="u1", content="Look up periwinkle"), *CHATS[name], HumanMessage(id="u2", content="Hello?")]
    chat = threads.create_thread("Repeated ids", seed_default_skills=False)
    assert threads.append_checkpoint_messages(chat, messages)
    revision = threads.get_latest_checkpoint_revision(chat)
    replies = [message for message in messages if isinstance(message, AIMessage)]
    results = [message for message in messages if isinstance(message, ToolMessage)]
    calls = sum(len(reply.tool_calls) for reply in replies)

    def opened(conversation: str) -> dict:
        page = client.get(f"/api/v1/conversations/{conversation}/transcript", headers=headers)
        assert page.status_code == 200, page.text
        return page.json()

    with _client(service) as client:
        _, headers = bootstrap(client)
        page = opened(chat)
        assert [row["message_id"] for row in page["rows"]] == [message.id for message in messages]
        states = [item["status"] for item in _steps(page)]
        assert len(states) == calls and states.count("succeeded") == len(results)
        assert states.count("cancelled") == calls - len(results)
        assert len({item["call_id"] for item in _steps(page)}) == calls

        # Found by its words, opened there, exported and branched.
        [hit] = client.get("/api/v1/search", headers=headers, params={"query": "periwinkle"}).json()["items"]
        assert (hit["conversation_id"], hit["message_id"]) == (chat, "u1")
        assert len(history_window(service, chat, message_id="u1")["rows"]) == len(messages)
        exported = _export_markdown(chat, "Repeated ids", revision, validate=lambda: None).decode()
        assert all(reply.content in exported for reply in replies)
        chats = [chat]
        if results:  # Without any result a step still counts as waiting, and such a turn can't be branched.
            forked = _fork(client, headers, chat, replies[-1].id, "fork")
            assert forked.status_code == 200, forked.text
            chats.append(forked.json()["forked_conversation_id"])
            assert len(_steps(opened(chats[1]))) == calls

        # None of that wrote to the chat.
        assert threads.get_latest_checkpoint_revision(chat) == revision
        assert threads.get_latest_checkpoint_messages(chat) == messages

        # The next message works, in the chat and in its branch, while the server still counts from 0.
        ran: list[str] = []

        @tool
        def look_up(query: str) -> str:
            """Look something up."""
            ran.append(query)
            return f"Found {query}"

        _quiet_prompt_dependencies(agent, monkeypatch)
        for conversation in chats:
            ran.clear()
            model = Scripted(responses=[_asked("four", "call_0"), _asked("five", "call_0"), AIMessage("Here it is.")],
                             sent=[])
            graph = create_react_agent(
                model=agent._AgentModelCall(model, [look_up]), checkpointer=threads.checkpointer, version="v2",
                tools=ToolNode([look_up], wrap_tool_call=agent._wrap_platform_tool_call), state_schema=RowBotAgentState,
                pre_model_hook=agent._pre_model_trim, post_model_hook=agent._post_model_hook)
            agent._set_active_runtime_context(thread_id=conversation, runtime_surface="normal_chat",
                                              requested_runtime_mode="agent", selected_runtime_mode="agent",
                                              enabled_tool_names=[])
            graph.invoke({"messages": [HumanMessage("Go on", id="u3")], "execution_budget": new_execution_budget("ids")},
                         {"configurable": {"thread_id": conversation, "generation_id": f"{conversation}:1"},
                          "recursion_limit": 60})

            assert ran == ["four-0", "five-0"]
            sent = [str(message.content) for message in model.sent[0]]
            assert all(result.content in sent for result in results), "the model still sees every result there was"
            steps = _steps(opened(conversation))
            assert [item["status"] for item in steps] == [*states, "succeeded", "succeeded"]
            assert len({item["call_id"] for item in steps}) == calls + 2
