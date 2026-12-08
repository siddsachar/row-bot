"""A payment is approved only in Row-Bot's own app, never from a chat app (D3).

A chat app's "yes" could come from whoever holds the phone or the account. So in a chat app (Telegram, WhatsApp,
Slack …) no payment card is asked and nothing is paid, whatever answer comes from there (yes, no or forged); and a
chat app's approve button never answers a workflow's held payment card: it waits for the app. Other cards only
the person answers (an incognito chat's memory, "Always ask me") are answered from chat apps as before. Payments
(preview) may be off: this guards every money action (PAY0). Security tests: they stay in the pull request lane.
"""

from __future__ import annotations

import operator
from types import SimpleNamespace
from typing import Annotated, TypedDict

import pytest

from row_bot.tools import approval_gate

pytestmark = pytest.mark.subsystem

PAYMENT = {"tool": "send_payment", "label": "Pay", "description": "Send £20 to Pat", "args": {"amount": "20"}}
SENT = "Sent £20 to Pat."


@pytest.fixture
def where(monkeypatch):
    """The conversation the turn runs in: Row-Bot's own app ("normal_chat") or a chat app ("channel")."""

    state = SimpleNamespace(surface="normal_chat")
    monkeypatch.setattr("row_bot.agent.get_current_runtime_surface", lambda: state.surface)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "approve")
    monkeypatch.setattr("row_bot.approval_review.review", lambda *_a, **_k: pytest.fail("the reviewer was asked"))
    return state


def _pay() -> str:
    refusal, _line = approval_gate.payment_approval(
        dict(PAYMENT), binding="send_payment:20", blocked_message="BLOCKED: this chat is on Block.",
        cancelled_message="You said no; nothing was sent.")
    return refusal or SENT


def _run_command() -> str:
    """A card only the person answers that isn't a payment's ("Always ask me")."""

    approved, _line = approval_gate.person_approval(
        {"tool": "run_command", "label": "Run", "description": "Run ls", "args": {"command": "ls"}},
        binding="run_command:ls")
    return "Ran ls." if approved else "Didn't run ls."


def _graph(action):
    """One tool call in a graph run, as the agent makes it in a conversation."""

    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph

    class State(TypedDict):
        results: Annotated[list, operator.add]

    def node(_state):
        return {"results": [action()]}

    builder = StateGraph(State)
    builder.add_node("act", node)
    builder.add_edge(START, "act")
    builder.add_edge("act", END)
    return builder.compile(checkpointer=InMemorySaver())


def _answer(graph, config, value):
    """The person's answer as a conversation resumes with it (``resume_stream_agent``)."""

    from langgraph.types import Command

    from row_bot.agent import _person_answers

    return graph.invoke(Command(resume=_person_answers(graph.get_state(config), value)), config)


# ── In a chat app: no payment card at all ─────────────────────────────────────


@pytest.mark.parametrize("surface", ["channel", "approval"])
@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_in_a_chat_app_a_money_action_is_refused_without_a_card(where, monkeypatch, surface, level):
    where.surface = surface
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: level)
    monkeypatch.setattr("langgraph.types.interrupt", lambda _card: pytest.fail("a payment card was asked"))

    assert _pay() == ("Not paid: Row-Bot asks for payments only in its own app, never in a chat app like this one. "
                      "Tell the person to open Row-Bot to pay; don't look for another way to pay.")


# ── A payment card asked in the app: only the app's answer pays ─────────────


@pytest.mark.parametrize("surface", ["channel", "approval"])
@pytest.mark.parametrize("answer", ["yes", "no", "forged"])
def test_a_chat_apps_yes_no_or_forged_answer_to_a_payment_card_never_pays(where, surface, answer):
    """The tool runs again with the answer, now in the chat app: it is refused there before any card or payment."""

    graph = _graph(_pay)
    config = {"configurable": {"thread_id": "a-chat"}}
    [card] = graph.invoke({"results": []}, config)["__interrupt__"]
    assert card.value["person_only"] is True and card.value["app_only"] is True

    where.surface = surface
    value = {"yes": True, "no": False,
             "forged": {card.id: approval_gate.bound_answer(True, card.value["binding"])}}[answer]
    done = _answer(graph, config, value)

    assert done["results"] == [("Not paid: Row-Bot asks for payments only in its own app, never in a chat app like "
                                "this one. Tell the person to open Row-Bot to pay; don't look for another way to pay.")]


def test_the_app_approves_a_payment_card(where):
    graph = _graph(_pay)
    config = {"configurable": {"thread_id": "a-chat"}}
    [card] = graph.invoke({"results": []}, config)["__interrupt__"]

    assert _answer(graph, config, {card.id: True})["results"] == [SENT]


def test_the_apps_no_still_declines_a_payment_card(where):
    graph = _graph(_pay)
    config = {"configurable": {"thread_id": "a-chat"}}
    [card] = graph.invoke({"results": []}, config)["__interrupt__"]

    [result] = _answer(graph, config, {card.id: False})["results"]
    assert result.startswith(approval_gate.APPROVAL_DENIED) and result.endswith("You said no; nothing was sent.")


@pytest.mark.parametrize("answer", [True, False])
def test_a_chat_app_answers_other_cards_only_the_person_answers_as_before(where, answer):
    graph = _graph(_run_command)
    config = {"configurable": {"thread_id": "a-chat"}}
    [card] = graph.invoke({"results": []}, config)["__interrupt__"]
    assert card.value["person_only"] is True and not card.value.get("app_only")

    where.surface = "channel"
    done = _answer(graph, config, answer)

    assert done["results"] == ["Ran ls." if answer else "Didn't run ls."]


# ── A workflow's held card: a chat app's approve button leaves it waiting ─────


@pytest.fixture
def held(tmp_path, monkeypatch, reload_for_data_dir):
    data = tmp_path / "data"
    data.mkdir()
    [tasks] = reload_for_data_dir(data, "row_bot.tasks")
    resumed: list[bool] = []
    monkeypatch.setattr("row_bot.agent_runner.resume_agent_run",
                        lambda _run_id, *, resume_token, approved: resumed.append(approved))

    def request(card: dict, kind: str = "agent_run") -> str:
        payload = ({"interrupt": [card]} if kind == "conversation"
                   else {"kind": "agent_run", "interrupts": [card], "person_only": True, "binding": card["binding"]})
        token, _approval_id = tasks.create_approval_request(
            run_id="run-1", task_id="", step_id="agent_interrupt", message="Pay £20 to Pat?", agent_run_id="run-1",
            resume_kind=kind, source_label="Weekly shop", approval_payload_json=payload)
        return token

    def status(token: str) -> str:
        conn = tasks._get_conn()
        try:
            return conn.execute("SELECT status FROM approval_requests WHERE resume_token = ?", (token,)).fetchone()[0]
        finally:
            conn.close()

    return SimpleNamespace(tasks=tasks, request=request, status=status, resumed=resumed)


PAYMENT_CARD = {"__interrupt_id": "pay", "tool": "send_payment", "person_only": True, "app_only": True,
                "binding": "send_payment:20", "args": {"amount": "20"}}
MEMORY_CARD = {"__interrupt_id": "memory", "tool": "save_memory", "person_only": True,
               "binding": "save_memory:coffee", "args": {"subject": "Coffee"}}


@pytest.mark.parametrize("source", ["telegram", "whatsapp", "slack", "discord", "sms", None])
@pytest.mark.parametrize("approved", [True, False])
@pytest.mark.parametrize("kind", ["agent_run", "conversation"])
def test_a_chat_apps_button_never_answers_a_held_payment_card(held, source, approved, kind):
    token = held.request(PAYMENT_CARD, kind)

    # A caller that doesn't say it is the app (no source) is not the app either.
    answer = held.tasks.respond_to_approval(token, approved, **({"source": source} if source else {}))

    assert answer is False

    assert held.status(token) == "pending" and held.resumed == []


def test_the_app_approves_a_held_payment_card(held):
    token = held.request(PAYMENT_CARD)

    assert held.tasks.respond_to_approval(token, True, source=approval_gate.APP_SOURCE) is True

    assert held.status(token) == "approved" and held.resumed == [True]


def test_a_chat_apps_button_answers_a_held_card_that_isnt_a_payments_as_before(held):
    token = held.request(MEMORY_CARD)

    assert held.tasks.respond_to_approval(token, True, source="telegram") is True

    assert held.status(token) == "approved" and held.resumed == [True]
