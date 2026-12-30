"""Finish the person's list (5.6 S20).

The 21 Dec Studio review (I7): asked for a list of things on the desktop, the model ended its turn after the first
items with a reply that asked nothing and named no blocker. A computer-use turn on the person's list now goes on
once when its final reply leaves items its replies never named, on a request-only note naming them. A question to
the person, a declined approval or a stop ends the turn as before, and a second final reply always ends it.
"""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from tests.subsystem.agents.test_interactive_progress_contract import _fresh_agent, _quiet_prompt_dependencies

LIST = "Please do these in Paint:\n1. Open Paint\n2. Draw a circle\n3. Save it as circle.png\n4. Close Paint"


def _run(agent, request: str, replies: list, results: list[str] | dict[str, str] | None = None,
         tool: str = "computer") -> tuple[list, list]:
    """A real agent graph (Row-Bot's hooks) on scripted replies, with a fake tool named *tool*."""
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.tools import StructuredTool
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.prebuilt import create_react_agent

    from row_bot.agent_budget import RowBotAgentState

    sent: list[list] = []
    # A dict answers by action: a parallel batch's calls run on threads in no fixed order.
    by_action = results if isinstance(results, dict) else None
    answers = [] if by_action is not None else list(results or [])

    class Recording(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            sent.append(list(messages))
            return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    def act(action: str, app: str = "", text: str = "") -> str:
        if by_action is not None:
            return by_action.get(action, f"Done: {action}.")
        return answers.pop(0) if answers else f"Done: {action}."

    fake = StructuredTool.from_function(func=act, name=tool, description="Use an app.")
    graph = create_react_agent(model=Recording(responses=replies), tools=[fake], state_schema=RowBotAgentState,
                               pre_model_hook=agent._pre_model_trim, post_model_hook=agent._post_model_hook,
                               checkpointer=InMemorySaver(), version="v2")
    agent._set_active_runtime_context(thread_id="open-items", runtime_surface="normal_chat",
                                      requested_runtime_mode="agent", selected_runtime_mode="agent",
                                      enabled_tool_names=[])
    config = {"configurable": {"thread_id": "open-items"}, "recursion_limit": 60}
    graph.invoke({"messages": [HumanMessage(content=request, id="h1")],
                  "execution_budget": agent.new_execution_budget("open-items")}, config)
    return graph.get_state(config).values["messages"], sent


def _call(index: int, tool: str = "computer", **args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"id": f"c{index}", "name": tool, "args": args, "type": "tool_call"}])


def _agent(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _fresh_agent(tmp_path, reload_for_data_dir)
    _quiet_prompt_dependencies(agent, monkeypatch)
    return agent


def test_a_final_reply_that_leaves_the_persons_list_open_goes_on_once(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    stored, sent = _run(agent, LIST, [
        _call(0, action="open_app", app="Paint"), AIMessage(content="Paint is open."),
        _call(1, action="type", text="circle"),
        AIMessage(content="Drew the circle, saved it as circle.png and closed Paint.")])

    assert len(sent) == 4, "one more model call than the turn would have had"
    note = sent[2][-1]
    assert note.content == ("Row-Bot note, not from the person: these items of the person's list are still open: "
                            "Draw a circle; Save it as circle.png; Close Paint. Carry on with them now, or say in "
                            "a line what stops you.")
    assert note.additional_kwargs == {"ephemeral": True, "row_bot_note": "open_items"}, "Learning can tell it apart"
    assert sent[2][-2].content == "Paint is open."  # Shown to the person, and the request never ends on it.
    assert stored[-1].content == "Drew the circle, saved it as circle.png and closed Paint."
    assert not any((message.additional_kwargs or {}).get("ephemeral") for message in stored), "never stored"


def test_a_second_final_reply_ends_the_turn(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    stored, sent = _run(agent, LIST, [
        _call(0, action="open_app", app="Paint"), AIMessage(content="Paint is open."),
        AIMessage(content="The circle tool is greyed out in this Paint."), AIMessage(content="unused")])

    assert len(sent) == 3 and stored[-1].content == "The circle tool is greyed out in this Paint."


def test_a_question_to_the_person_ends_the_turn(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    for reply in ("Paint is open. Which colour should the circle be?",
                  "Paint is open. Let me know where to save the file."):
        stored, sent = _run(agent, LIST, [_call(0, action="open_app", app="Paint"), AIMessage(content=reply),
                                          AIMessage(content="unused")])
        assert len(sent) == 2 and stored[-1].content == reply, reply


def _refusal(agent, kind: str) -> str:
    from row_bot.tools import approval_gate

    return {
        "declined": approval_gate.APPROVAL_DENIED,
        # Under Auto the reviewer doesn't refuse: it asks the person, and their no carries its reason.
        "declined after the reviewer asked": approval_gate.after_review(approval_gate.APPROVAL_DENIED,
                                                                        "It sends mail."),
        "changed since": approval_gate.APPROVAL_CHANGED,
        "script changed after the review": approval_gate.APPROVAL_REVIEWED_SCRIPT_CHANGED,
        "a workflow's own rule": agent.PERSON_RULE_REFUSAL,
        "Block mode": "BLOCKED: computer use is blocked in this chat.",
        "Esc or Stop": "Cancelled: you stopped computer use.",
    }[kind]


@pytest.mark.parametrize("kind", ["declined", "declined after the reviewer asked", "changed since",
                                  "script changed after the review", "a workflow's own rule", "Block mode",
                                  "Esc or Stop"])
def test_a_refused_or_stopped_action_ends_the_turn(tmp_path, monkeypatch, reload_for_data_dir, kind):
    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    result = _refusal(agent, kind)
    stored, sent = _run(agent, LIST, [_call(0, action="open_app", app="Paint"), AIMessage(content="Stopped."),
                                      AIMessage(content="unused")], results=[f"{result}\nMore detail."])
    assert len(sent) == 2 and stored[-1].content == "Stopped."


def test_a_headless_run_with_nobody_to_approve_gets_no_nudge(tmp_path, monkeypatch, reload_for_data_dir):
    """``row-bot run`` answers every approval no: a nudge would only make the model retry what was refused."""
    from row_bot.tools import approval_gate

    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    with approval_gate.nobody_to_ask():
        stored, sent = _run(agent, LIST, [_call(0, action="open_app", app="Paint"),
                                          AIMessage(content="Paint needs an approval nobody can give here."),
                                          AIMessage(content="unused")], results=[approval_gate.NO_PERSON_REFUSAL])
    assert len(sent) == 2 and stored[-1].content == "Paint needs an approval nobody can give here."


def test_a_refusal_anywhere_in_a_parallel_batch_ends_the_turn(tmp_path, monkeypatch, reload_for_data_dir):
    from row_bot.tools import approval_gate

    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    batch = AIMessage(content="", tool_calls=[
        {"id": "c0", "name": "computer", "args": {"action": "open_app", "app": "Paint"}, "type": "tool_call"},
        {"id": "c1", "name": "computer", "args": {"action": "screenshot"}, "type": "tool_call"}])
    stored, sent = _run(agent, LIST, [batch, AIMessage(content="Paint wasn't opened."), AIMessage(content="unused")],
                        results={"open_app": approval_gate.APPROVAL_DENIED, "screenshot": "Done: screenshot."})
    assert [message.content for message in stored if message.type == "tool"][-1] == "Done: screenshot."
    assert len(sent) == 2 and stored[-1].content == "Paint wasn't opened."


def test_a_list_whose_items_were_all_named_ends_the_turn(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    done = "Paint is open, the circle is drawn and saved as circle.png, and Paint is closed again."
    stored, sent = _run(agent, LIST, [_call(0, action="open_app", app="Paint"), AIMessage(content=done),
                                      AIMessage(content="unused")])
    assert len(sent) == 2 and stored[-1].content == done


def test_no_list_or_no_computer_use_ends_the_turn_as_before(tmp_path, monkeypatch, reload_for_data_dir):
    agent = _agent(tmp_path, monkeypatch, reload_for_data_dir)
    stored, sent = _run(agent, "Open Paint and draw a circle.", [
        _call(0, action="open_app", app="Paint"), AIMessage(content="Paint is open."), AIMessage(content="unused")])
    assert len(sent) == 2 and stored[-1].content == "Paint is open."

    stored, sent = _run(agent, LIST, [_call(0, tool="read_file", action="read"), AIMessage(content="Read it."),
                                      AIMessage(content="unused")], tool="read_file")
    assert len(sent) == 2 and stored[-1].content == "Read it."
