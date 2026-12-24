"""After a Stop the model isn't asked again, and an answer that comes after it isn't the turn's.

Real Agent turns (``agent.stream_agent`` on the graph ``AgentTurns`` builds) without a cancellation scope, as
``row-bot run`` drives them: a scope's HTTP clients refuse a stopped request themselves, so here the Agent must.
"""

from __future__ import annotations

import threading
import time

import pytest
from langchain_core.tools import tool

import row_bot.agent as agent_module
from row_bot import threads
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = pytest.mark.subsystem


@tool
def look_up() -> str:
    """Look something up."""
    return "found"


class _StoppedDuring(ScriptedModel):
    """The person presses Stop during the call numbered *during*, which then answers (or fails) all the same."""

    stop: object = None
    during: int = 0
    failure: object = None

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if len(self.seen) + 1 == self.during:
            self.stop.set()
            if self.failure is not None:
                self.seen.append(list(messages))
                raise self.failure
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


def _until(happened) -> None:
    deadline = time.monotonic() + 5
    while not happened() and time.monotonic() < deadline:
        threading.Event().wait(0.01)


def _words(events) -> list[str]:
    return [payload for kind, payload in events if kind == "done" and payload]


def test_a_stop_just_before_a_model_call_ends_the_turn_without_it(monkeypatch):
    stop = threading.Event()
    model = ScriptedModel(responses=[asks(call("look_up", "c1")), says("after the stop")], seen=[])
    turns = AgentTurns(monkeypatch, model, [look_up])
    hand_over = agent_module._AgentModelCall.__call__

    def stopped_as_it_starts(self, state, runtime=None):
        if model.seen:
            stop.set()  # Every event of the steps before it was read, none of them stopped.
        return hand_over(self, state, runtime)

    monkeypatch.setattr(agent_module._AgentModelCall, "__call__", stopped_as_it_starts)

    events = turns.send("Look it up.", stop_event=stop)

    assert len(model.seen) == 1, "nothing was asked after the Stop"
    assert [kind for kind, _ in events if kind == "error"] == [] and _words(events) == []


def test_a_step_resumed_after_a_card_checks_the_stop_before_its_model_call_too(monkeypatch):
    """A workflow step or a sub-agent, which goes on through ``resume_invoke_agent``."""
    from row_bot.tools import approval_gate

    @tool
    def delete_file(path: str) -> str:
        """Delete one of the person's files (asks first)."""
        return approval_gate.gate_action({"tool": "delete_file", "label": "Delete a file",
                                          "description": f"Delete {path}"}) or f"Deleted {path}."

    stop = threading.Event()
    model = ScriptedModel(responses=[asks(call("delete_file", "d1", path="old.txt")), says("after the stop")], seen=[])
    turns = AgentTurns(monkeypatch, model, [delete_file])
    [asked] = [payload for kind, payload in turns.send("Delete old.txt.") if kind == "interrupt"]
    hand_over = agent_module._AgentModelCall.__call__

    def stopped_as_it_starts(self, state, runtime=None):
        stop.set()
        return hand_over(self, state, runtime)

    monkeypatch.setattr(agent_module._AgentModelCall, "__call__", stopped_as_it_starts)

    with pytest.raises(agent_module.TaskStoppedError):
        turns.agent.resume_invoke_agent([], turns.config, True, interrupt_ids=[item["__interrupt_id"] for item in asked],
                                        stop_event=stop)

    assert len(model.seen) == 1


def test_a_tool_call_that_couldnt_be_parsed_isnt_asked_for_again_after_a_stop(monkeypatch):
    stop = threading.Event()
    model = _StoppedDuring(responses=[says("after the stop")], seen=[], stop=stop, during=1,
                           failure=RuntimeError("error parsing tool call: raw='{\"name\": ', err=unexpected end"))
    events = AgentTurns(monkeypatch, model, [look_up]).send("Look it up.", stop_event=stop)

    assert len(model.seen) == 1
    assert [kind for kind, _ in events if kind == "error"] == [] and _words(events) == []


def test_an_answer_that_comes_after_the_stop_isnt_the_turns(monkeypatch):
    """The answer's step had written it when the turn read its state: the turn sent it, and the chat dropped it."""
    stop = threading.Event()
    model = _StoppedDuring(responses=[asks(call("look_up", "c1")), says("after the stop")], seen=[],
                           stop=stop, during=2)
    turns = AgentTurns(monkeypatch, model, [look_up])
    config = {"configurable": {"thread_id": turns.thread_id, "checkpoint_ns": ""}}
    read = turns.graph.get_state

    def once_written(*args, **kwargs):
        if stop.is_set():
            _until(lambda: "after the stop" in str(threads.checkpointer.get_tuple(config).pending_writes))
        return read(*args, **kwargs)

    monkeypatch.setattr(turns.graph, "get_state", once_written)

    events = turns.send("Look it up.", stop_event=stop)

    assert "after the stop" in str(threads.checkpointer.get_tuple(config).pending_writes), "it had been written"
    assert _words(events) == []
    assert "after the stop" not in [message.content for message in threads.get_latest_checkpoint_messages(turns.thread_id)]


def test_a_stopped_turn_still_ends_with_what_it_said_before_the_stop(monkeypatch):
    stop = threading.Event()

    @tool
    def press_stop() -> str:
        """The person presses Stop while this runs, once the step that asked for it is saved (in the background)."""
        _until(lambda: "Let me look." in [message.content for message in
                                          threads.get_latest_checkpoint_messages(turns.thread_id)])
        stop.set()
        return "done"

    model = ScriptedModel(responses=[asks(call("press_stop", "c1"), content="Let me look."), says("after the stop")],
                          seen=[])
    turns = AgentTurns(monkeypatch, model, [press_stop])

    events = turns.send("Look it up.", stop_event=stop)

    assert len(model.seen) == 1
    assert _words(events) == ["Let me look."]
