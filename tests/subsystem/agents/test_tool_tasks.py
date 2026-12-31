"""A step's tool calls run as one task each, and a task carries its call, never the chat.

Each task used to carry the whole state, so a save held one more copy of the chat for every call of its step.
These run Row-Bot's own graph, tool wrapper, approval gate and saver, with a fake model and fake tools; what the
person approves is what runs, so they stay in the pull request lane.
"""
from __future__ import annotations

import gc
import threading
import weakref
from typing import Annotated, Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState, InjectedStore, ToolRuntime, create_react_agent
from langgraph.store.memory import InMemoryStore

from row_bot import threads
from row_bot.agent_budget import RowBotAgentState
from row_bot.tools import approval_gate
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = pytest.mark.subsystem

EARLIER = "words from earlier in this chat " * 2_000  # 64 KB: a copy of the chat shows in a save's size.


class Desk:
    """A chat with tools that need no answer (``look``) and tools that ask first (``send``)."""

    def __init__(self, monkeypatch, *replies: AIMessage, forms: str = "") -> None:
        self.looked: list[int] = []
        self.sent: list[str] = []
        self.on_look = lambda n: None
        desk = self

        @tool
        def look(n: int) -> str:
            """Look."""
            desk.on_look(n)
            desk.looked.append(n)
            return f"seen {n}"

        @tool
        def send(to: str) -> str:
            """Send, after the person's yes."""
            if approval_gate.request_approval({"tool": "send", "label": "Send", "description": f"Send to {to}",
                                               "args": {"to": to}}) is not True:
                return f"Not sent to {to}."
            desk.sent.append(to)
            return f"Sent to {to}."

        self.tools = [look, send]
        self.monkeypatch = monkeypatch
        if forms == "5.5.2":
            import row_bot.agent as agent

            monkeypatch.setattr(agent, "create_react_agent", create_react_agent)
        self.turns = AgentTurns(monkeypatch, ScriptedModel(responses=list(replies), seen=[]), self.tools)
        self.config = {"configurable": {"thread_id": self.turns.thread_id}}
        self.turns.graph.update_state(self.config, {"messages": [
            HumanMessage(EARLIER, id="earlier"), AIMessage("Noted.", id="noted")]}, as_node="agent")

    def restarted(self, *replies: AIMessage) -> None:
        """Row-Bot started again, as it is now: a new graph over the same saved chat."""
        self.monkeypatch.undo()
        fresh = AgentTurns(self.monkeypatch, ScriptedModel(responses=list(replies), seen=[]), self.tools)
        fresh.thread_id, fresh.config = self.turns.thread_id, self.turns.config
        self.turns = fresh

    def cards(self, events: list) -> dict[str, str]:
        """Each waiting card's id, by whom it sends to."""
        [waiting] = [payload for kind, payload in events if kind == "interrupt"]
        return {item["args"]["to"]: item["__interrupt_id"] for item in waiting}

    def answer(self, answers: dict[str, bool]) -> list:
        return list(self.turns.agent.resume_stream_agent([], self.turns.config, True, resume_values=answers))

    def results(self) -> dict[str, str]:
        return {message.tool_call_id: message.content
                for message in threads.get_latest_checkpoint_messages(self.turns.thread_id)
                if isinstance(message, ToolMessage)}

    def saved_sizes(self) -> tuple[int, int]:
        """The largest save, and all that is kept beside the saves, in bytes."""
        conn = threads.checkpointer.conn
        key = (self.turns.thread_id,)
        return (conn.execute("SELECT max(length(checkpoint)) FROM checkpoints WHERE thread_id = ?", key).fetchone()[0],
                conn.execute("SELECT coalesce(sum(length(value)), 0) FROM writes WHERE thread_id = ?", key).fetchone()[0])


def _sends(*names: str) -> AIMessage:
    return asks(*(call("send", f"send-{name}", to=name) for name in names))


def test_a_save_holds_the_chat_once_however_many_calls_its_step_has(monkeypatch):
    desk = Desk(monkeypatch, _sends("ada", "ben", "cy", "dee", "eve"))

    events = desk.turns.send("Send them all")

    assert len(desk.cards(events)) == 5
    save, beside = desk.saved_sizes()
    assert len(EARLIER) < save < 1.5 * len(EARLIER)
    assert beside < 0.5 * len(EARLIER)


def test_one_card_approved_and_one_denied_each_get_their_own_answer(monkeypatch):
    desk = Desk(monkeypatch, asks(call("send", "send-ada", to="ada"), call("look", "look-1", n=1),
                                  call("send", "send-ben", to="ben")), says("Done."))
    cards = desk.cards(desk.turns.send("Send both"))
    assert set(cards) == {"ada", "ben"} and desk.sent == []

    # One answer first: the other card still waits, and nothing it asks about has happened.
    events = desk.answer({cards["ada"]: True})
    assert desk.sent == ["ada"] and set(desk.cards(events)) == {"ben"}

    events = desk.answer({cards["ben"]: False})

    assert ("done", "Done.") in events
    assert desk.sent == ["ada"] and desk.looked == [1]
    assert desk.results() == {"send-ada": "Sent to ada.", "look-1": "seen 1", "send-ben": "Not sent to ben."}


def test_a_chat_saved_by_an_older_version_while_cards_waited_goes_on(monkeypatch):
    desk = Desk(monkeypatch, asks(call("look", "look-1", n=1), call("send", "send-ada", to="ada"),
                                  call("send", "send-ben", to="ben")), forms="5.5.2")
    cards = desk.cards(desk.turns.send("Send both"))
    assert desk.saved_sizes()[0] > 3 * len(EARLIER)  # The old form: a copy of the chat in each task.

    desk.restarted(says("Done."))
    events = desk.answer({cards["ada"]: True, cards["ben"]: False})

    assert ("done", "Done.") in events
    assert desk.sent == ["ada"] and desk.looked == [1]  # What had finished didn't run again.
    assert desk.results() == {"look-1": "seen 1", "send-ada": "Sent to ada.", "send-ben": "Not sent to ben."}
    # The old copies go with the next saves; nothing has to be rewritten.
    save, beside = desk.saved_sizes()
    assert save < 1.5 * len(EARLIER) and beside < 0.5 * len(EARLIER)


def test_after_a_crash_between_two_calls_only_the_unfinished_one_runs(monkeypatch):
    class Crash(BaseException):
        """The process went away: nothing in the app handles it."""

    desk = Desk(monkeypatch, asks(call("look", "look-1", n=1), call("look", "look-2", n=2)))

    first_saved = threading.Event()

    def crash_at_two(n: int) -> None:
        if n == 2:
            assert first_saved.wait(10)  # The other call's result is kept first.
            raise Crash

    save = threads.checkpointer.put_writes

    def saved(config, writes, *place) -> None:
        save(config, writes, *place)
        if any(channel == "messages" and "seen 1" in str(value) for channel, value in writes):
            first_saved.set()

    monkeypatch.setattr(threads.checkpointer, "put_writes", saved)
    desk.on_look = crash_at_two
    config, turn = desk.turns.agent._new_agent_graph_input("Look twice", desk.config, agent=desk.turns.graph)
    with pytest.raises(Crash):
        desk.turns.graph.invoke(turn, config)
    assert desk.looked == [1]

    desk.on_look = lambda n: None
    desk.restarted(says("Both seen."))
    desk.turns.graph.invoke(None, config)

    assert sorted(desk.looked) == [1, 2]
    assert desk.results() == {"look-1": "seen 1", "look-2": "seen 2"}


def test_stop_while_a_card_waits_then_a_new_message_goes_on(monkeypatch):
    desk = Desk(monkeypatch, _sends("ada", "ben"), says("What next?"), says("Hello again."))
    desk.turns.send("Send both")

    desk.turns.agent.repair_orphaned_tool_calls([], desk.turns.config)
    events = desk.turns.send("Never mind")

    assert [payload for kind, payload in events if kind == "done"] == ["What next?"]
    assert desk.sent == [] and set(desk.results()) == {"send-ada", "send-ben"}


@pytest.mark.parametrize("forms", ["5.5.2", ""], ids=["ready-made", "row-bot"])
def test_a_tool_is_given_the_state_and_the_store_it_asks_for(monkeypatch, forms):
    import row_bot.agent as agent
    from langgraph.prebuilt import ToolNode

    from row_bot.tool_tasks import StateReadingToolNode

    given: list[dict[str, Any]] = []

    @tool
    def read_all(n: int, state: Annotated[dict, InjectedState], messages: Annotated[list, InjectedState("messages")],
                 steps: Annotated[int, InjectedState("remaining_steps")], store: Annotated[Any, InjectedStore()],
                 runtime: ToolRuntime) -> str:
        """Read what a tool may ask for."""
        given.append({"keys": set(state), "texts": [message.content for message in messages],
                      "same": state["messages"] == runtime.state["messages"] == messages,
                      "steps": steps > 0, "call": runtime.tool_call_id, "stored": store.get(("notes",), "a").value})
        return "read"

    store = InMemoryStore()
    store.put(("notes",), "a", {"text": "kept"})
    build, node = (create_react_agent, ToolNode) if forms else (agent.create_react_agent, StateReadingToolNode)
    graph = build(
        model=ScriptedModel(responses=[asks(call("read_all", "r1", n=1), call("read_all", "r2", n=2), content="Reading."),
                                       says("Done.")], seen=[]),
        tools=node([read_all]), pre_model_hook=lambda state: {"llm_input_messages": state["messages"]},
        post_model_hook=lambda state: {}, state_schema=RowBotAgentState, version="v2", store=store)

    result = graph.invoke({"messages": [HumanMessage("Read")]})

    assert result["messages"][-1].content == "Done."
    assert sorted(entry.pop("call") for entry in given) == ["r1", "r2"]
    assert given == [{"keys": {"messages", "remaining_steps", "llm_input_messages"}, "texts": ["Read", "Reading."],
                      "same": True, "steps": True, "stored": {"text": "kept"}}] * 2


def test_a_finished_turn_keeps_no_copy_of_the_chat_in_memory(monkeypatch):
    """The checksums of a chat are remembered while its messages are loaded, and never keep them loaded."""
    messages = [HumanMessage("Hello", id="h"), AIMessage("Hi", id="a")]
    digest = threads.context_boundary_digest(messages, 2, "agent")
    counted = []
    monkeypatch.setattr(threads, "_context_boundary_digest", lambda prefix, mode: counted.append(len(prefix)) or "new")
    assert threads.context_boundary_digest(list(messages), 2, "agent") == digest and counted == []
    messages[0].content = "Hello, changed"  # Changed in place: hashed again.
    assert threads.context_boundary_digest(messages, 2, "agent") == "new" and counted == [2]

    alive = [weakref.ref(message) for message in messages]
    del messages
    gc.collect()

    assert [reference() for reference in alive] == [None, None]
