"""One answer to a payment's card pays, or doesn't, once: the Agent's real graph pauses at it and goes on from it,
running the tool again from its start. The shop and the page are fakes (``FakeShop``), as in test_pay_on_website.
"""

from __future__ import annotations

import pytest
from langgraph.types import interrupt

from row_bot.tools import browser_tool
from row_bot.payments import store
from tests.fixtures.payments import CHECKOUT
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says
from tests.subsystem.payments.test_pay_on_website import _payments, browser  # noqa: F401

pytestmark = pytest.mark.subsystem


@pytest.fixture
def buying(browser, monkeypatch):  # noqa: F811
    monkeypatch.setattr("langgraph.types.interrupt", interrupt)  # The graph's own, not the browser fixture's answer.
    tools = [tool for tool in browser_tool.BrowserTool().as_langchain_tools() if tool.name == "browser_click"]
    return AgentTurns(monkeypatch, ScriptedModel(responses=[asks(call("browser_click", "c1", ref="e9")),
                                                            says("Done.")], seen=[]), tools)


def _cards(events: list) -> list[dict]:
    return [card for kind, payload in events if kind == "interrupt" for card in payload]


def _answer(turns: AgentTurns, approved: bool, card: dict) -> list:
    return list(turns.agent.resume_stream_agent([], turns.config, approved, interrupt_ids=[card["__interrupt_id"]]))


@pytest.mark.parametrize(("approved", "presses", "status"), [(True, 1, "paid"), (False, 0, "cancelled")])
def test_one_answer_to_the_payment_card_pays_once_or_not_at_all(buying, browser, approved, presses, status):  # noqa: F811
    [card] = _cards(buying.send("Buy it"))
    assert card["question"] == "Pay £35.99 to shop.example?"

    assert _cards(_answer(buying, approved, card)) == []
    assert browser.shop.presses == presses and [payment.status for payment in _payments()] == [status]


def test_a_payment_left_waiting_by_an_earlier_turn_asks_again_and_counts_when_it_is_paid(buying, browser):  # noqa: F811
    _cards(buying.send("Buy it"))  # Never answered: the person writes again instead.
    with store._db() as db:
        db.execute("UPDATE payments SET created_at = 1000")
    buying.model.responses, buying.model.i = [asks(call("browser_click", "c2", ref="e9")), says("Done.")], 0

    [again] = _cards(buying.send("Buy it now"))
    assert again["question"] == "Pay £35.99 to shop.example?" and browser.shop.presses == 0

    assert _cards(_answer(buying, True, again)) == [] and browser.shop.presses == 1
    assert store.spent("GBP", since=2000) == 3599, "in the month it was paid, not the month it first waited"


def test_a_total_that_changed_while_the_card_was_up_is_asked_again_and_the_old_yes_never_pays_it(
        buying, browser):  # noqa: F811
    [card] = _cards(buying.send("Buy it"))
    browser.shop.text = CHECKOUT.replace("£35.99", "£39.99")

    [again] = _cards(_answer(buying, True, card))
    assert again["question"] == "Pay £39.99 to shop.example?" and browser.shop.presses == 0
    assert again["changed"] is True and "changed" not in card

    assert _cards(_answer(buying, True, again)) == [] and browser.shop.presses == 1
    assert [payment.total.words() for payment in _payments() if payment.status == "paid"] == ["£39.99"]
