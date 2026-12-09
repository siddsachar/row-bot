"""The payment card (PAY0) as the app reads it: its total as its own part, how Row-Bot pays, and a warning only when
an earlier payment to the same payee may have gone through. Read by the approval's id, as a phone reads it."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

from uuid import uuid4

import pytest

from row_bot.payments import flow
from row_bot.payments.model import Money, Payee, Payment
from row_bot.tools.approval_gate import bound_answer
from tests.subsystem.client_protocol.test_protocol_application import (  # noqa: F401
    ScriptedAgentStream,
    _client,
    _command,
    service,
)
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem

HOW = 'Row-Bot will click "Place order" on leafandkettle.example. You pay there with your own card or wallet.'


def _asked(shop, monkeypatch) -> dict:
    """The card a payment of £35.99 asks with (the person says no, so nothing is paid)."""
    cards: list[dict] = []
    monkeypatch.setattr("langgraph.types.interrupt", lambda card: cards.append(card) or False)
    payment = Payment(payee=Payee("leafandkettle.example"), total=Money.parse("35.99", "GBP"), way=shop.way,
                      origin="person")
    flow.pay(payment, shop, ask=lambda asked: flow.ask_person(asked, how=HOW))
    [card] = cards
    return card


def _view(service, card: dict, *, listed: list | None = None) -> dict:
    fake = ScriptedAgentStream((("interrupt", [{"__interrupt_id": "payment-interrupt", **card}]),))
    service.stream_factory, service.resume_factory = fake.stream, fake.resume
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _command(client, headers, "conversation.create", {"title": "Tea"}).json()["conversation_id"]
        submitted = _command(client, headers, "conversation.submit", {
            "submission_id": str(uuid4()), "text": "Place my tea order",
            "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"}}, target=conversation)
        handle = service.registry.get(submitted.json()["execution_id"])
        assert handle.producer_done.wait(5)
        view = client.get(f"/api/v1/approvals/{handle.approval_id}", headers=headers)
        if listed is not None:
            page = client.get("/api/v1/monitor/approvals", headers=headers)
            assert page.status_code == 200, page.text
            listed += page.json()["items"]
    assert view.status_code == 200, view.text
    return view.json()


def test_a_first_payment_card_shows_its_total_and_how_row_bot_pays_with_no_warning(on, shop, monkeypatch, service):
    view = _view(service, _asked(shop, monkeypatch))

    assert view["question"] == "Pay £35.99 to leafandkettle.example?"
    assert view["payment"] == {"total": "£35.99", "how": HOW, "warning": "", "items": []}


def test_the_card_warns_only_when_an_earlier_payment_to_the_payee_may_have_gone_through(
        on, shop, monkeypatch, service):
    shop.fail_at = "submit"
    monkeypatch.setattr("langgraph.types.interrupt", lambda card: bound_answer(True, card["binding"]))
    earlier = flow.pay(Payment(payee=Payee("leafandkettle.example"), total=Money.parse("12.50", "GBP"),
                               way=shop.way, origin="person"), shop)
    assert earlier.status == "unsure"
    shop.fail_at = ""

    payment = _view(service, _asked(shop, monkeypatch))["payment"]

    assert payment["total"] == "£35.99"
    assert payment["warning"] == ("Row-Bot can't tell whether an earlier £12.50 payment to leafandkettle.example "
                                  "went through: check before you pay again.")


def test_a_card_that_isnt_the_persons_own_shows_no_payment_part(service):
    view = _view(service, {"tool": "pay", "question": "Pay £35.99?", "description": "Total: £35.99",
                           "payment": {"total": "£35.99", "how": HOW}})

    assert view.get("payment") is None


def test_a_waiting_payment_is_listed_by_its_cards_question(on, shop, monkeypatch, service):
    listed: list = []
    _view(service, _asked(shop, monkeypatch), listed=listed)

    # Where every approval waits (the attention bar, a phone's Needs you): the card's own question, not its lines.
    [item] = listed
    assert item["what"] == "Pay £35.99 to leafandkettle.example?"


def test_a_card_that_isnt_the_persons_own_is_listed_by_its_lines(service):
    listed: list = []
    _view(service, {"tool": "pay", "question": "Pay £35.99?", "description": "Total: £35.99",
                    "payment": {"total": "£35.99", "how": HOW}}, listed=listed)

    [item] = listed
    assert item["what"] == "Total: £35.99"
