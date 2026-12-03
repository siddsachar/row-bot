"""A finished turn leaves no tool call without its result (B234).

A denied command kept spinning "Running a command": the denial closed the
stream after the tool's step ran but before LangGraph saved it, so the call
had no result in the conversation. Providers need every call paired with its
result, and the transcript showed the unanswered call as still running. These
tests run the real graph streaming and approval gate with a fake model and
tool; only the provider and the effect are fakes.
"""
from __future__ import annotations

import json
import threading

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent
from langgraph.types import Command
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.client_platform_fakes import fixture_id

pytestmark = pytest.mark.subsystem


def _unanswered(messages) -> list[str]:
    """Tool calls not followed straight away by their results, as a provider checks."""
    missing: list[str] = []
    for index, message in enumerate(messages):
        calls = [call["id"] for call in getattr(message, "tool_calls", None) or []]
        answered = set()
        for later in messages[index + 1:]:
            if getattr(later, "type", "") != "tool":
                break
            answered.add(later.tool_call_id)
        missing.extend(call for call in calls if call not in answered)
    return missing


class ProviderShapedModel(FakeMessagesListChatModel):
    """Answers in order, and refuses a history with an unanswered call."""

    rejected: list = []

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if _unanswered(messages):
            self.rejected.append(_unanswered(messages))
            raise ValueError("invalid history: a tool call has no result")
        return super()._generate(messages, stop, run_manager, **kwargs)


def _call(name: str, call_id: str, **args) -> AIMessage:
    return AIMessage(content="", id=f"ai-{call_id}",
                     tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}])


class RealGraphTurns:
    """The platform's stream and resume factories, over a real LangGraph graph."""

    def __init__(self, model, tools) -> None:
        from row_bot import threads
        self.graph = create_react_agent(model=model, tools=tools, checkpointer=threads.checkpointer)

    def stream(self, text, enabled_tools, config, *, stop_event=None):
        from row_bot.agent import _stream_graph
        submission = config["configurable"]["platform_submission_id"]
        yield from _stream_graph(self.graph, {"messages": [HumanMessage(content=text, id=submission)]},
                                 config, stop_event=stop_event)

    def resume(self, enabled_tools, config, approved, *, interrupt_ids=None, stop_event=None):
        from row_bot.agent import _stream_graph
        yield from _stream_graph(self.graph, Command(resume={iid: approved for iid in interrupt_ids or ()}),
                                 config, stop_event=stop_event)


@pytest.fixture
def ask_mode(monkeypatch):
    from row_bot.tools import approval_gate
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "approve")


def _submit(platform, turns: RealGraphTurns, label: str, text: str) -> object:
    platform.stream_factory = turns.stream
    platform.resume_factory = turns.resume
    accepted = platform.execute(
        owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"), target="conversation-a",
        command=command("conversation.submit", label, {
            "submission_id": fixture_id(label), "text": text, "attachment_refs": [],
            "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}}))
    handle = platform.registry.get(accepted["execution_id"])
    assert handle.producer_done.wait(10)
    return handle


def _trace_items(platform) -> list[dict]:
    return [item for row in platform.transcript("conversation-a")["rows"]
            for group in row.get("traces") or () for item in group["items"]]


def test_a_denied_call_keeps_its_result_and_the_next_turn_pairs_every_call(platform, ask_mode):
    from row_bot import threads
    from row_bot.tools.approval_gate import gate_action

    removed: list[str] = []

    @tool
    def remove_file(path: str) -> str:
        """Remove one file."""
        refusal = gate_action({"tool": "remove_file", "label": "Remove file",
                               "description": f"Remove {path}", "args": {"path": path}})
        if refusal:
            return refusal
        removed.append(path)
        return f"Removed {path}"

    model = ProviderShapedModel(responses=[_call("remove_file", "call-remove", path="notes.txt"),
                                           AIMessage(content="You're welcome.", id="ai-thanks")])
    turns = RealGraphTurns(model, [remove_file])

    first = _submit(platform, turns, "delete-it", "Delete notes.txt")
    assert first.status == "waiting_approval"
    receipt = platform.execute(owner_id="fixture-owner", idempotency_key="deny-it", target=first.approval_id,
                               command=command("approval.resolve", "deny-it", {"decision": "deny"}))
    denied = platform.registry.get(receipt["execution_id"])
    assert denied.producer_done.wait(10)

    assert removed == []  # the gate held: nothing ran
    messages = threads.get_latest_checkpoint_messages("conversation-a")
    assert _unanswered(messages) == []
    result = next(message for message in messages if getattr(message, "type", "") == "tool")
    assert "denied by you" in str(result.content)
    assert messages[-1].content == "You said no, so Row-Bot stopped there."
    assert [item["status"] for item in _trace_items(platform)] == ["cancelled"]

    second = _submit(platform, turns, "thanks", "Thanks anyway")
    assert second.status == "completed"
    assert model.rejected == []
    assert platform.transcript("conversation-a")["rows"][-1]["blocks"][0]["text"] == "You're welcome."


def test_stop_during_a_tool_keeps_the_result_it_produced(platform):
    from row_bot import threads

    entered, release = threading.Event(), threading.Event()

    @tool
    def slow_lookup(query: str) -> str:
        """Look something up slowly."""
        entered.set()
        assert release.wait(10)
        return f"Found {query}"

    model = ProviderShapedModel(responses=[_call("slow_lookup", "call-slow", query="weather")])
    turns = RealGraphTurns(model, [slow_lookup])
    platform.stream_factory = turns.stream
    accepted = platform.execute(
        owner_id="fixture-owner", idempotency_key=fixture_id("slow:key"), target="conversation-a",
        command=command("conversation.submit", "slow", {
            "submission_id": fixture_id("slow"), "text": "Look up the weather", "attachment_refs": [],
            "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}}))
    handle = platform.registry.get(accepted["execution_id"])
    assert entered.wait(10)
    platform.execute(owner_id="fixture-owner", idempotency_key="stop-slow", target="conversation-a",
                     command=command("conversation.stop", "stop-slow"))
    release.set()
    assert handle.producer_done.wait(10)

    assert handle.status == "stopped"
    messages = threads.get_latest_checkpoint_messages("conversation-a")
    assert _unanswered(messages) == []
    assert [item["status"] for item in _trace_items(platform)] == ["succeeded"]
    assert "Found weather" in json.dumps(platform.transcript("conversation-a")["rows"])


def test_stop_while_an_approval_waits_records_that_the_call_never_ran(platform, ask_mode):
    from row_bot import threads
    from row_bot.tools.approval_gate import gate_action

    @tool
    def send_email(to: str) -> str:
        """Send an email."""
        return gate_action({"tool": "send_email", "label": "Send email",
                            "description": f"Send to {to}", "args": {"to": to}}) or "Sent"

    model = ProviderShapedModel(responses=[_call("send_email", "call-send", to="someone@example.invalid")])
    turns = RealGraphTurns(model, [send_email])
    first = _submit(platform, turns, "send-it", "Send the email")
    assert first.status == "waiting_approval"

    platform.execute(owner_id="fixture-owner", idempotency_key="stop-waiting", target="conversation-a",
                     command=command("conversation.stop", "stop-waiting"))

    messages = threads.get_latest_checkpoint_messages("conversation-a")
    assert _unanswered(messages) == []
    assert [item["status"] for item in _trace_items(platform)] == ["cancelled"]


def test_an_approval_nobody_answers_for_a_day_is_withdrawn_with_a_line_in_the_chat(platform, ask_mode):
    """G2: a sandbox's approval waited 12 days. After a day it is withdrawn, its call never runs, and answering it
    later does nothing."""
    from datetime import datetime, timedelta

    from row_bot import threads
    from row_bot.application.client_platform import ClientPlatformError
    from row_bot.tools.approval_gate import gate_action

    sent: list[str] = []

    @tool
    def send_email(to: str) -> str:
        """Send an email."""
        refusal = gate_action({"tool": "send_email", "label": "Send email",
                               "description": f"Send to {to}", "args": {"to": to}})
        if refusal:
            return refusal
        sent.append(to)
        return "Sent"

    model = ProviderShapedModel(responses=[_call("send_email", "call-send", to="someone@example.invalid")])
    turns = RealGraphTurns(model, [send_email])
    first = _submit(platform, turns, "send-later", "Send the email")
    assert first.status == "waiting_approval"

    assert platform.withdraw_stale_approvals(now=datetime.now() + timedelta(hours=23)) == []
    assert platform.get_approval(first.approval_id)["status"] == "pending"

    later = datetime.now() + timedelta(days=1, minutes=1)
    assert platform.withdraw_stale_approvals(now=later) == [first.approval_id]
    assert platform.withdraw_stale_approvals(now=later) == []  # once: no second line

    assert platform.get_approval(first.approval_id)["status"] == "cancelled"
    messages = threads.get_latest_checkpoint_messages("conversation-a")
    assert _unanswered(messages) == []
    result = next(message for message in messages if getattr(message, "type", "") == "tool")
    assert str(result.content).startswith("Cancelled: withdrawn after a day without an answer")
    assert messages[-1].content.startswith("Nobody answered for a day, so Row-Bot withdrew that request")
    assert [item["status"] for item in _trace_items(platform)] == ["cancelled"]

    with pytest.raises(ClientPlatformError):
        platform.execute(owner_id="fixture-owner", idempotency_key="approve-late", target=first.approval_id,
                         command=command("approval.resolve", "approve-late", {"decision": "approve"}))
    assert sent == []


_WRITE, _PUSH = "Write notes.md", "git push origin main"


@pytest.mark.parametrize(("mode", "reviewer", "answers", "cards", "result"), [
    ("approve", {}, {_WRITE: "approve", _PUSH: "deny"}, [_WRITE, _PUSH], "Write: yes; Push: no"),
    # A denial ends the turn: the call's next card is never shown, and the call is recorded as denied.
    ("approve", {}, {_WRITE: "deny", _PUSH: "approve"}, [_WRITE], "denied by you — did not run"),
    ("auto", {_WRITE: "approve", _PUSH: "ask"}, {_PUSH: "deny"}, [_PUSH], "Write: yes; Push: no"),
    ("auto", {_WRITE: "ask", _PUSH: "approve"}, {_WRITE: "deny"}, [_WRITE], "Write: no; Push: yes"),
])
def test_a_call_that_asks_twice_shows_each_card_and_each_answer_stays_with_it(
        platform, monkeypatch, mode, reviewer, answers, cards, result):
    """Through the app: one tool call asks twice; each card is shown in turn, and each answer applies to its own
    card (under Auto, only the card the reviewer asked about is shown)."""
    from row_bot import approval_review, threads
    from row_bot.approval_review import ReviewVerdict
    from row_bot.tools import approval_gate

    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: mode)
    monkeypatch.setattr(approval_review, "review", lambda payload, **_kwargs: ReviewVerdict(
        reviewer[payload["description"]], "You asked for it." if reviewer[payload["description"]] == "approve"
        else "Not sure you asked for this."))

    @tool
    def tidy_and_push(path: str) -> str:
        """Write a file, then push."""
        done = []
        for label, what in (("Write", f"Write {path}"), ("Push", _PUSH)):
            refusal = approval_gate.gate_action({"tool": "tidy_and_push", "label": label, "description": what})
            done.append(f"{label}: {'no' if refusal else 'yes'}")
        return "; ".join(done)

    model = ProviderShapedModel(responses=[_call("tidy_and_push", "call-tidy", path="notes.md"),
                                           AIMessage(content="Done.", id="ai-done")])
    turns = RealGraphTurns(model, [tidy_and_push])
    handle = _submit(platform, turns, f"asks-twice-{mode}-{cards[0]}", "Tidy notes.md and push")
    shown: list[str] = []
    while handle.status == "waiting_approval":
        card = platform.get_approval(handle.approval_id)["reason"]
        shown.append(card)
        key = f"answer-{len(shown)}"
        receipt = platform.execute(owner_id="fixture-owner", idempotency_key=key, target=handle.approval_id,
                                   command=command("approval.resolve", key, {"decision": answers[card]}))
        handle = platform.registry.get(receipt["execution_id"])
        assert handle.producer_done.wait(10)

    assert shown == cards
    messages = threads.get_latest_checkpoint_messages("conversation-a")
    [answer] = [message for message in messages if getattr(message, "type", "") == "tool"]
    assert str(answer.content).endswith(result)
