"""Settings › Activity's Payments rows (PAY2): every decision about a payment is a "payment" row, whoever made it,
and none teaches a standing rule. Security tests: they stay in the pull request lane."""

from __future__ import annotations

import time

import pytest
from langchain_core.tools import tool

from row_bot import activity_log
from row_bot.payments import flow, store
from row_bot.payments.model import Allowance, Item, Money, Payee, Payment
from row_bot.tools.approval_gate import bound_answer
from tests.fixtures.payments import FakeProvider
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = pytest.mark.subsystem


@tool
def buy(total: str) -> str:
    """Buy the charger from anker.com."""
    price = Money.parse(total, "GBP")
    # One id per order, as Row-Bot's own tools keep it: the tool runs again when the person answers.
    paid = flow.pay(Payment(payee=Payee("anker.com", "Anker"), total=price, way="fake", origin="person",
                            items=(Item("Nano 65W charger", price),), id=f"charger-{price.minor}"), FakeProvider())
    return f"{paid.status}: {paid.reason}"


@tool
def read_notes(name: str) -> str:
    """Read one of the person's notes."""
    return f"The note {name} says hello."


@pytest.fixture
def logged(on):
    yield on
    activity_log.flush()


def _turns(monkeypatch, *replies) -> AgentTurns:
    return AgentTurns(monkeypatch, ScriptedModel(responses=list(replies), seen=[]), [buy, read_notes],
                      approval_mode="approve")


def _rows(**filters) -> list[dict]:
    assert activity_log.flush()
    rows, _next = activity_log.query(limit=200, **filters)
    return rows


def _payment_row() -> dict:
    [row] = _rows(outcome="payments")
    return row


def test_an_allowances_payment_is_a_payment_row_decided_by_the_allowance(logged, monkeypatch):
    store.add_allowance(Allowance(payee_host="anker.com", per_payment=Money.parse("40", "GBP"),
                                  per_month=Money.parse("60", "GBP"), ends_at=time.time() + 86400))
    _turns(monkeypatch, asks(call("buy", "b1", total="35.99")), says("Paid.")).send("Buy the charger")

    row = _payment_row()
    assert (row["call_id"], row["outcome"], row["decided_by"], row["risk"]) == (
        "b1", "allowed_by_rule", "allowance", "payment")
    assert row["summary"] == "£35.99 to anker.com"
    # No standing rule ever learns from a payment: the row has no rule scope, and only the person decides it,
    # so a draft rule's dry run never counts or shows it.
    assert (row["kind"], row["person_only"]) == ("", 1)


def test_a_payment_a_limit_refuses_is_a_blocked_payment_row(logged, monkeypatch):
    _turns(monkeypatch, asks(call("buy", "b1", total="250.00")), says("Over the limit.")).send("Buy the charger")

    row = _payment_row()
    assert (row["outcome"], row["decided_by"], row["risk"]) == ("blocked", "policy", "payment")


def test_a_payment_the_person_approves_on_its_card_is_a_payment_row(logged, monkeypatch):
    turns = _turns(monkeypatch, asks(call("buy", "b1", total="35.99")), asks(call("read_notes", "r1", name="plan")),
                   says("Paid, and your note says hello."))
    events = turns.send("Buy the charger, then read my plan note")
    [[card]] = [payload for kind, payload in events if kind == "interrupt"]
    # The person's Pay on the card: an answer bound to exactly what it showed.
    list(turns.agent.resume_stream_agent([], turns.config, True, interrupt_ids=[card["__interrupt_id"]],
                                         resume_values={card["__interrupt_id"]: bound_answer(True, card["binding"])}))

    row = _payment_row()
    assert (row["call_id"], row["outcome"], row["decided_by"], row["risk"]) == (
        "b1", "approved_by_you", "person", "payment")
    # Only payments: the note it read is in the log, not under Payments.
    assert {item["call_id"] for item in _rows()} == {"b1", "r1"}


def test_an_allowances_payment_never_takes_the_rule_scope_of_an_approval_before_it(logged, monkeypatch, tmp_path):
    from row_bot.tools.approval_gate import resolve_approval_line
    from row_bot.approval_rules import COMMAND_RISK

    # Earlier in this thread the person approved a command, a decision a standing rule could cover (the nightly
    # met this from a test before it in the same worker).
    folder = tmp_path / "project"
    folder.mkdir()
    outcome, _line = resolve_approval_line(
        {"tool": "run_command", "label": "Run shell command", "description": "Run shell command: npm test",
         "args": {"command": "npm test"}, "folder": folder.name, "folder_path": str(folder)},
        approval_mode="approve", risks=(COMMAND_RISK,), approval_callback=lambda card: True)
    assert outcome == "allow"
    store.add_allowance(Allowance(payee_host="anker.com", per_payment=Money.parse("40", "GBP"),
                                  per_month=Money.parse("60", "GBP"), ends_at=time.time() + 86400))
    _turns(monkeypatch, asks(call("buy", "b1", total="35.99")), says("Paid.")).send("Buy the charger")

    row = _payment_row()
    assert (row["decided_by"], row["risk"]) == ("allowance", "payment")
    # A payment row is never a rule's: it takes no rule scope from a decision before it.
    assert (row["kind"], row["person_only"]) == ("", 1)
