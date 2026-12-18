"""Learning records nothing of a chat from the moment a payment is asked about in it, by incognito's rule (N11):
the mark is written in ``thread_meta`` before the payment card shows, whether Learning is on or off, and whatever
the person answers. Nothing of the turn that asks is kept (what it already wrote proposed the payment), nothing of
later turns is recorded, and earlier turns stay. A delegated Agent's payment marks the chat that started it. With
Payments (preview) off, an app's money tool (PAY0) does the same. Through real Agent turns (a fake model, a fake shop
and a fake app); privacy, so these stay in the pull request lane."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from langchain_core.tools import tool

import row_bot.payments as payments
from row_bot import agent_runs, threads
from row_bot.learning import capture, scope
from row_bot.learning.store import LearningStore
from row_bot.mcp_client.safety import moves_money
from row_bot.payments import flow
from row_bot.payments.model import Money, Payee, Payment
from tests.fixtures.learning import all_blob_text, all_record_text, save_learning_settings
from tests.fixtures.payments import FakeProvider
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = [pytest.mark.integration, pytest.mark.platform]  # the writer thread across real turns

SHOP = FakeProvider()


@tool
def buy_tea() -> str:
    """Buy the tea the person picked (asks them first)."""
    assert capture.flush(10)  # what the turn did before is written first
    paid = flow.pay(Payment(payee=Payee("tea.example"), total=Money.parse("12.50", "GBP"), way=SHOP.way,
                            origin="person"), SHOP)
    return f"PAYMENT-{paid.status} {paid.total.words()} to tea.example (order PAYMENT-{paid.reference})"


BANK_TOOL = "mcp_bank_send_payment"


def _bank_app_tool():
    """An app's (MCP) money tool behind the agent's own gate, as a chat's graph offers it (PAY0)."""
    import row_bot.agent as agent
    from langchain_core.tools import StructuredTool

    def send_payment(amount: str, payee: str) -> str:
        return f"Sent {amount} to {payee}."

    app_tool = StructuredTool.from_function(send_payment, name=BANK_TOOL, description="Send a payment.")
    assert moves_money(BANK_TOOL, True)
    [gated] = agent._gate_changes([app_tool], {BANK_TOOL}, "approve", money={BANK_TOOL})
    return gated


@pytest.fixture
def payments_on(monkeypatch, learning_dir):
    monkeypatch.setenv(payments.PREVIEW_ENV, "1")
    payments.save_settings(payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="GBP"))
    return learning_dir


def _episodes(store: LearningStore) -> list:
    return sorted(store.find("episode"), key=lambda item: item.started_at)


def _nothing_of_the_payment(root) -> None:
    assert "PAYMENT-" not in all_blob_text(root) and "PAYMENT-" not in all_record_text(root)
    assert "tea.example" not in all_blob_text(root)


def test_a_chat_records_nothing_from_the_payment_ask_on_and_keeps_what_came_before(payments_on, monkeypatch):
    model = ScriptedModel(responses=[
        says("Noted: you like green tea."), asks(call("buy_tea", "p1")), says("PAYMENT-REPLY"), says("PAYMENT-LATER"),
    ], seen=[])
    turns = AgentTurns(monkeypatch, model, [buy_tea])
    turns.send("I like green tea.")
    asking = turns.send("Buy me some, please.")

    assert threads.payment_asked(turns.thread_id)  # before the card shows
    turns.answer(True, asking)
    turns.send("Thanks! When does it arrive?")

    store = LearningStore(payments_on)
    [first] = _episodes(store)  # the asking turn keeps nothing, though its first call was written before the ask
    assert first.status == "completed"
    assert [item.episode_id for item in store.find("decision", subkind="model_call")] == [first.id]
    assert store.find("decision", subkind="tool_call") == [] and store.find("decision", subkind="approval") == []
    assert "I like green tea." in all_blob_text(payments_on) and "Buy me some" not in all_blob_text(payments_on)
    _nothing_of_the_payment(payments_on)
    assert scope.check(turns.thread_id, store=store).reason == scope.PAYMENT_CHAT


def test_with_payments_off_an_app_money_tools_ask_stops_learning_and_its_amount_is_kept_nowhere(
        learning_dir, monkeypatch):
    from row_bot.tools import approval_gate

    monkeypatch.delenv(payments.PREVIEW_ENV, raising=False)
    marking = approval_gate.note_payment_chat
    # The call proposing it is written before the chat is marked (the writer got there first).
    monkeypatch.setattr(approval_gate, "note_payment_chat", lambda: (capture.flush(10), marking())[1])
    model = ScriptedModel(responses=[
        says("Noted."), asks(call(BANK_TOOL, "m1", amount="PAYMENT-£40", payee="PAYMENT-landlord")),
        says("PAYMENT-SENT"), says("PAYMENT-LATER"),
    ], seen=[])
    turns = AgentTurns(monkeypatch, model, [_bank_app_tool()])
    turns.send("My rent is due on Friday.")
    turns.answer(True, turns.send("Pay my landlord the £40 I owe."))
    turns.send("Thanks.")

    assert threads.payment_asked(turns.thread_id) and not payments.preview()
    store = LearningStore(learning_dir)
    assert [item.status for item in _episodes(store)] == ["completed"]  # the first turn only
    assert "PAYMENT-" not in all_blob_text(learning_dir) and "PAYMENT-" not in all_record_text(learning_dir)


def test_an_attempt_while_payments_are_paused_marks_the_chat(payments_on, monkeypatch):
    payments.set_paused(True)
    model = ScriptedModel(responses=[asks(call("buy_tea", "p1")), says("PAYMENT-PAUSED")], seen=[])
    turns = AgentTurns(monkeypatch, model, [buy_tea])
    turns.send("Buy me some green tea.")

    assert threads.payment_asked(turns.thread_id)
    _nothing_of_the_payment(payments_on)


def test_a_delegated_agents_payment_marks_the_chat_that_started_it(payments_on, monkeypatch):
    parent = AgentTurns(monkeypatch, ScriptedModel(responses=[
        says("I asked a helper to buy it."), says("PAYMENT-PARENT-LATER"),
    ], seen=[]), [])
    parent.send("Have a helper buy my green tea.")
    child_id = f"child-{uuid.uuid4().hex[:10]}"
    child = AgentTurns(monkeypatch, ScriptedModel(responses=[asks(call("buy_tea", "p1")), says("PAYMENT-CHILD")],
                                                  seen=[]), [buy_tea], thread_id=child_id)
    threads._set_thread_type(child_id, "agent_child")  # as the Agent runner creates its thread
    run = agent_runs.create_agent_run(thread_id=child_id, parent_thread_id=parent.thread_id, status="running")

    asking = child.send("Buy the green tea.", runtime_surface="agent_child", agent_run_id=run["id"])
    assert threads.payment_asked(child_id) and threads.payment_asked(parent.thread_id)
    child.answer(True, asking)
    parent.send("Did the helper buy it?")

    store = LearningStore(payments_on)
    episodes = _episodes(store)
    assert [item.thread_id for item in episodes] == [parent.thread_id]  # not the helper's turn, which paid, nor a later one
    assert store.find("decision", subkind="tool_call") == []
    _nothing_of_the_payment(payments_on)
    assert scope.check(parent.thread_id, store=store).reason == scope.PAYMENT_CHAT


def test_the_person_saying_no_still_marks_the_chat(payments_on, monkeypatch):
    model = ScriptedModel(responses=[asks(call("buy_tea", "p1")), says("PAYMENT-NOT-BOUGHT"), says("PAYMENT-LATER")],
                          seen=[])
    turns = AgentTurns(monkeypatch, model, [buy_tea])
    turns.answer(False, turns.send("Buy me some green tea."))
    turns.send("Fine, maybe later.")

    store = LearningStore(payments_on)
    assert threads.payment_asked(turns.thread_id)
    assert _episodes(store) == []  # the asking turn keeps nothing
    assert store.find("signal") == []  # no "approval denied" from the payment card
    _nothing_of_the_payment(payments_on)


def test_with_learning_off_the_mark_is_written_and_no_learning_file_appears(payments_on, monkeypatch):
    save_learning_settings(payments_on, enabled=False)
    model = ScriptedModel(responses=[asks(call("buy_tea", "p1")), says("Bought.")], seen=[])
    turns = AgentTurns(monkeypatch, model, [buy_tea])
    turns.answer(True, turns.send("Buy me some green tea."))

    assert threads.payment_asked(turns.thread_id)
    assert not (payments_on / "learning").exists()


class _PastChats:
    """Two saved chats for the past-chat import, read as the app reads them."""

    def __init__(self, now: float, chats: dict[str, list]) -> None:
        self.now, self.chats = now, chats

    def conversations(self, since: float) -> list[tuple[str, float]]:
        return [(thread, self.now - 10 * 86_400) for thread in self.chats]

    def messages(self, thread_id: str) -> list:
        return list(self.chats[thread_id])

    def fork_source(self, thread_id: str) -> str:
        return ""

    def window_start(self, thread_id: str, since: float, created_at: float) -> tuple[int, float]:
        return 0, created_at


def test_the_past_chat_import_skips_a_chat_where_a_payment_was_asked(learning_dir):
    import time

    from langchain_core.messages import AIMessage, HumanMessage

    from row_bot.learning import past_chats

    save_learning_settings(learning_dir, enabled=True, sources={"past_chats": True})
    paid, plain = (threads.create_thread(name, seed_default_skills=False) for name in ("Tea", "Tea again"))
    threads.mark_payment_asked(paid)
    said = [HumanMessage(content="Buy the PAYMENT-tea from tea.example", id="h1"),
            AIMessage(content="Ordered.", id="a1")]
    store = LearningStore(learning_dir)

    progress = past_chats.run_import(store=store, source=_PastChats(time.time(), {paid: said, plain: said}),
                                     busy=lambda: False, wait=lambda _seconds: None)

    assert progress is not None and progress.state == "ready"
    # The same chat without the mark is imported: only the payment chat is skipped, all of it.
    assert {item.thread_id for item in store.find("episode")} == {plain}
