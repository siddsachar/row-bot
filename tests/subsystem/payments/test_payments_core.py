"""PAY1: the payments core. Money is the person's own call, limits hold, and nothing is ever paid twice."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal

import pytest

import row_bot.payments as payments
from row_bot.payments import flow, store
from row_bot.payments.guards import payee_host
from row_bot.payments.model import Allowance, Item, Money, MoneyError, Payee, Payment
from row_bot.payments.providers.base import Outcome
from tests.fixtures.payments import Crash, FakeProvider

pytestmark = pytest.mark.subsystem

NOW = datetime(2026, 12, 8, 12, 0).timestamp()
DAY = 86_400.0


def _clock() -> float:
    return NOW


def _payment(total: str = "35.99", host: str = "anker.com", origin: str = "person", **details) -> Payment:
    price = Money.parse(total, details.pop("currency", "GBP"))
    return Payment(payee=Payee(host, "Anker"), total=price, way="fake", origin=origin,
                   items=(Item("Nano 65W charger", price),), **details)


class Person:
    """The person at the payment card: what they were asked, and their answer."""

    def __init__(self, answer: bool = True, meanwhile=None) -> None:
        self.asked: list[Payment] = []
        self.answer = answer
        self.meanwhile = meanwhile

    def __call__(self, payment: Payment) -> bool:
        self.asked.append(payment)
        if self.meanwhile:
            self.meanwhile()
        return self.answer


def _pay(payment: Payment, shop, person=None) -> Payment:
    return flow.pay(payment, shop, ask=person or Person(), clock=_clock)


# ── Off and inert ────────────────────────────────────────────────────────────


def test_payments_off_record_nothing_and_never_reach_a_provider(data, shop, monkeypatch):
    person = Person()
    result = _pay(_payment(), shop, person)

    assert result.status == "blocked" and result.reason == "Payments are off."
    assert person.asked == [] and shop.calls == []
    assert not (data / payments.STORE_FILE).exists() and not (data / payments.SETTINGS_FILE).exists()

    payments.save_settings(payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="GBP"))
    monkeypatch.delenv(payments.PREVIEW_ENV)
    assert payments.is_enabled() is False  # Only a preview build pays at all.
    assert _pay(_payment(), shop, person).status == "blocked" and shop.calls == []


def test_settings_that_cant_be_read_keep_payments_off(data):
    data.mkdir(parents=True)
    (data / payments.SETTINGS_FILE).write_text("{not json", encoding="utf-8")
    assert payments.is_enabled() is False


# ── The person's own call ────────────────────────────────────────────────────


def test_the_person_approves_a_payment_and_it_is_paid_once(on, shop):
    person = Person(answer=True)
    payment = _payment()

    result = _pay(payment, shop, person)

    assert [asked.id for asked in person.asked] == [payment.id]
    assert result.status == "paid" and result.reference == "order-1"
    assert shop.calls == [("prepare", payment.id), ("submit", payment.id)]
    assert [status for status, _ in store.events(payment.id)] == [
        "quoted", "approved", "credential_requested", "submitting", "paid"]
    # Asked again with the same payment, nothing runs twice.
    assert _pay(payment, shop, person).status == "paid" and shop.submits(payment.id) == 1


def test_a_payment_the_person_declines_never_reaches_the_provider(on, shop):
    result = _pay(_payment(), shop, Person(answer=False))
    assert result.status == "cancelled" and shop.calls == []


def test_a_payment_the_provider_s_own_approval_didnt_come_for_keeps_the_provider_s_reason(on, shop):
    """Link asks the person itself: when its approval doesn't come (Pause, too late, an error), the record says
    why, not "You said no.", so the person's history never blames them for it."""
    shop.refused = "The person didn't approve it in Link in time."

    result = _pay(_payment(), shop, Person(answer=False))

    assert (result.status, result.reason) == ("cancelled", "The person didn't approve it in Link in time.")
    assert _pay(_payment(), FakeProvider(), Person(answer=False)).reason == "You said no."


def test_what_the_person_approves_is_bound_to_payee_total_way_and_items():
    payment = _payment()
    assert payment.binding() == replace(payment).binding()
    for changed in (replace(payment, payee=Payee("anker-deals.example", "Anker")),
                    replace(payment, total=Money.parse("36.00", "GBP")), replace(payment, way="link"),
                    replace(payment, items=(Item("Nano 65W charger x2", payment.total),))):
        assert changed.binding() != payment.binding()


@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_every_approval_level_asks_the_person_on_the_payment_card(on, shop, monkeypatch, level):
    from row_bot.tools import approval_gate

    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: level)
    monkeypatch.setattr("row_bot.approval_review.review", lambda *_a, **_k: pytest.fail("the reviewer was asked"))
    cards: list[dict] = []
    monkeypatch.setattr("langgraph.types.interrupt", lambda card: cards.append(card) or approval_gate.bound_answer(
        True, card["binding"]))

    result = flow.pay(_payment(), shop, clock=_clock)

    [card] = cards
    assert card["person_only"] is True and card["question"] == "Pay £35.99 to anker.com?"
    assert "Only you can approve payments." in card["description"]
    assert result.status == "paid"


def test_block_pays_nothing(on, shop, monkeypatch):
    from row_bot.tools import approval_gate

    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "block")
    monkeypatch.setattr("langgraph.types.interrupt", lambda _card: pytest.fail("Block asked"))

    assert flow.pay(_payment(), shop, clock=_clock).status == "cancelled" and shop.calls == []


# ── Limits ───────────────────────────────────────────────────────────────────


def test_a_payment_over_what_is_left_of_the_monthly_limit_is_refused_without_asking(on, shop):
    assert _pay(_payment("180.00"), shop).status == "paid"
    person = Person()

    result = _pay(_payment("35.99"), shop, person)

    assert result.status == "blocked" and result.reason == "Over your monthly limit of £200.00 (£20.00 left)."
    assert person.asked == [] and shop.submits(result.id) == 0


def test_a_payment_that_may_have_gone_through_counts_against_the_limit(on, shop):
    shop.fail_at = "submit"
    assert _pay(_payment("180.00"), shop).status == "unsure"
    shop.fail_at = ""
    assert _pay(_payment("35.99"), shop).status == "blocked"


@pytest.mark.parametrize(("settings", "payment", "reason"), [
    (payments.Settings(enabled=True), _payment(), "Set a monthly limit in Settings › Payments first."),
    (payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="GBP"), _payment(currency="EUR"),
     "Row-Bot pays in GBP only for now."),
    (payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="GBP"), _payment(category="gambling"),
     "Row-Bot never pays for gambling, trading or crypto."),
    (payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="GBP", never_pay=("anker.com",)),
     _payment(host="eu.anker.com"), "eu.anker.com is on your never-pay list."),
])
def test_what_row_bot_never_pays_is_refused_without_asking(data, shop, settings, payment, reason):
    payments.save_settings(settings)
    person = Person()

    result = _pay(payment, shop, person)

    assert (result.status, result.reason) == ("blocked", reason) and person.asked == [] and shop.calls == []


def test_limits_and_the_pause_switch_are_checked_again_after_the_card_waited(on, shop):
    lowered = Person(meanwhile=lambda: payments.save_settings(
        replace(payments.settings(), monthly_limit=Decimal("10"))))
    blocked = _pay(_payment(), shop, lowered)
    # Nothing is sent, and what the approval set up at the provider (Link's request) is dropped.
    assert blocked.status == "blocked" and shop.calls == [("cancel", blocked.id)]

    payments.save_settings(replace(payments.settings(), monthly_limit=Decimal("200")))
    paused = Person(meanwhile=flow.pause)
    result = _pay(_payment(), shop, paused)
    assert (result.status, result.reason) == ("cancelled", flow.PAUSED)
    assert shop.calls == [("cancel", blocked.id), ("cancel", result.id)]  # Sent nothing; dropped what was set up.


# ── Allowances ───────────────────────────────────────────────────────────────


def _allowance(**details) -> Allowance:
    return store.add_allowance(Allowance(**{"payee_host": "anker.com", "per_payment": Money.parse("40", "GBP"),
                                            "per_month": Money.parse("60", "GBP"), "ends_at": NOW + 30 * DAY,
                                            **details}))


def test_an_allowance_the_person_made_pays_their_own_request_without_asking(on, shop):
    allowance = _allowance()
    person = Person(answer=False)

    result = _pay(_payment(), shop, person)

    assert result.status == "paid" and person.asked == []
    assert store.events(result.id)[1] == ("approved", "Allowance")
    assert store.get(result.id).allowance_id == allowance.id


@pytest.mark.parametrize("change", [
    {"origin": "content"}, {"origin": "suggestion"}, {"origin": "background"}, {"origin": "group_chat"},
    {"from_content": True},  # The person asked, but the amount came from a page or email.
    {"origin": "workflow"},  # A workflow that doesn't name the allowance.
    {"host": "anker.com.evil.example"}, {"host": "store.anker.com"},
    {"total": "40.01"},  # Over its cap per payment.
])
def test_an_allowance_never_covers_what_the_person_didnt_set_it_up_for(on, shop, change):
    _allowance()
    person = Person(answer=False)

    result = _pay(_payment(**change), shop, person)

    assert result.status == "cancelled" and len(person.asked) == 1 and shop.calls == []


@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_hands_off_never_pays_on_its_own_and_widens_no_allowance(on, shop, monkeypatch, level):
    """D1: only the person's own allowance pays without the card, the same on every level; whatever it doesn't
    cover goes to the person on the card, on Hands-off too, and the reviewer is never asked."""
    from row_bot.tools import approval_gate

    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: level)
    monkeypatch.setattr("row_bot.approval_review.review", lambda *_a, **_k: pytest.fail("the reviewer was asked"))
    cards: list[dict] = []
    monkeypatch.setattr("langgraph.types.interrupt", lambda card: cards.append(card) or approval_gate.bound_answer(
        False, card["binding"]))
    _allowance()

    covered = flow.pay(_payment("30.00"), shop, clock=_clock)
    uncovered = [flow.pay(_payment(**change), shop, clock=_clock)
                 for change in ({"origin": "background"}, {"origin": "content"}, {"total": "40.01"},
                                {"host": "store.anker.com"})]

    assert covered.status == "paid"
    assert [payment.status for payment in uncovered] == ["cancelled"] * 4
    assert len(cards) == 4 and all(card["person_only"] for card in cards)
    assert len(shop.paid) == 1


@pytest.mark.parametrize("allowance", [{"paused": True}, {"ends_at": NOW}])
def test_a_paused_or_ended_allowance_asks(on, shop, allowance):
    _allowance(**allowance)
    person = Person(answer=False)
    assert _pay(_payment(), shop, person).status == "cancelled" and len(person.asked) == 1


def test_an_allowance_keeps_to_its_monthly_cap_and_a_workflow_uses_only_the_one_it_names(on, shop):
    allowance = _allowance()
    assert _pay(_payment("30.00"), shop).status == "paid"
    person = Person(answer=False)
    assert _pay(_payment("30.01"), shop, person).status == "cancelled" and len(person.asked) == 1

    named = _pay(_payment("30.00", origin="workflow", allowance_id=allowance.id), shop, Person(answer=False))
    assert named.status == "paid"


# ── Never paid twice: failures and crashes ───────────────────────────────────


def test_a_payment_that_couldnt_be_prepared_fails_and_is_never_sent(on, shop):
    shop.fail_at = "prepare"
    result = _pay(_payment(), shop)
    assert result.status == "failed" and shop.submits(result.id) == 0 and ("cancel", result.id) in shop.calls


def test_a_lost_answer_is_unsure_until_the_provider_says_and_is_never_sent_again(on, shop):
    shop.fail_at = "submit"
    payment = _payment()
    assert _pay(payment, shop).status == "unsure"

    [settled] = flow.reconcile(shop)

    assert settled.status == "paid" and settled.reference == "order-1" and shop.submits(payment.id) == 1


@pytest.mark.parametrize("error", [TimeoutError("timed out"), ConnectionError("connection lost")])
def test_a_retry_after_no_clear_answer_asks_the_provider_first_and_never_sends_again(on, shop, monkeypatch, error):
    payment = _payment()
    sent = shop.submit

    def times_out(submitted):
        sent(submitted)  # The money moved; the answer never came back.
        raise error

    monkeypatch.setattr(shop, "submit", times_out)
    assert _pay(payment, shop).status == "unsure"
    monkeypatch.setattr(shop, "submit", sent)

    retried = _pay(payment, shop)

    assert retried.status == "paid" and shop.submits(payment.id) == 1
    assert shop.calls[-1] == ("status", payment.id)


@pytest.mark.parametrize("step", ["prepare", "submit", "crash:prepare", "crash:submit"])
def test_a_failure_at_any_step_then_restart_and_retry_never_charges_twice(on, shop, step):
    shop.fail_at = step
    payment = _payment()
    try:
        _pay(payment, shop)
    except Crash:
        pass
    shop.fail_at = ""

    flow.reconcile(shop)  # What start-up does.
    final = _pay(payment, shop)  # The same payment asked for again.

    assert shop.submits(payment.id) <= 1
    assert final.status == ("paid" if step.endswith("submit") else "failed")
    assert len(shop.paid) == (1 if step.endswith("submit") else 0)


def test_a_crash_while_sending_is_settled_by_asking_the_provider_never_by_sending_again(on, shop):
    shop.fail_at = "crash:submit"
    payment = _payment()
    with pytest.raises(Crash):
        _pay(payment, shop)
    assert store.get(payment.id).status == "submitting"

    assert _pay(payment, shop).status == "submitting"  # The run resumed: nothing resent.
    [settled] = flow.reconcile(shop)
    assert settled.status == "paid" and shop.submits(payment.id) == 1


def test_a_crash_before_sending_fails_the_payment_and_drops_what_was_prepared(on, shop):
    shop.fail_at = "crash:prepare"
    payment = _payment()
    with pytest.raises(Crash):
        _pay(payment, shop)

    [settled] = flow.reconcile(shop)

    assert settled.status == "failed" and shop.submits(payment.id) == 0 and ("cancel", payment.id) in shop.calls


def test_a_payment_the_provider_turns_down_fails(on, shop):
    shop.answer = Outcome("failed", "Your card was declined.")
    result = _pay(_payment(), shop)
    assert (result.status, result.reason) == ("failed", "Your card was declined.")
    assert _pay(_payment("10"), shop).status == "failed"  # A failed one doesn't count against the limit.


# ── The kill switch ──────────────────────────────────────────────────────────


def test_pause_stops_every_payment_not_yet_sent_and_nothing_pays_until_resumed(on, shop):
    waiting = store.quote(_payment(), now=NOW)

    flow.pause({"fake": shop})

    assert store.get(waiting.id).status == "cancelled"
    person = Person()
    result = _pay(_payment(), shop, person)
    assert (result.status, result.reason) == ("blocked", "Payments are paused.") and person.asked == []
    payments.set_paused(False)
    assert _pay(_payment(), shop).status == "paid"


# ── Money and payees ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(("amount", "currency", "minor", "words"), [
    ("35.99", "GBP", 3599, "£35.99"), ("1000", "jpy", 1000, "¥1,000"), ("1234.5", "CHF", 123450, "1,234.50 CHF"),
    ("0.125", "KWD", 125, "0.125 KWD"),
])
def test_money_is_exact_minor_units(amount, currency, minor, words):
    money = Money.parse(amount, currency)
    assert money.minor == minor and money.words() == words


@pytest.mark.parametrize(("amount", "currency"), [("1.5", "JPY"), ("-1", "GBP"), ("35.999", "GBP"), ("NaN", "GBP"),
                                                  ("ten", "GBP"), ("10", "POUNDS")])
def test_what_isnt_money_is_refused(amount, currency):
    with pytest.raises(MoneyError):
        Money.parse(amount, currency)


@pytest.mark.parametrize(("url", "host"), [
    ("https://www.Anker.com/checkout?step=2", "anker.com"),
    ("https://shop.anker.com.", "shop.anker.com"),
    ("http://anker.com/checkout", ""),  # Never pays over plain http...
    ("http://127.0.0.1:8221/shop", "127.0.0.1"),  # ...except a test shop on this computer.
    ("javascript:alert(1)", ""),
    ("https://аnker.com/", "xn--nker-43d.com"),  # A Cyrillic "а" is another host.
])
def test_a_payee_is_the_host_it_is_paid_at(url, host):
    assert payee_host(url) == host


def test_a_payment_is_kept_with_the_chat_it_was_asked_in(on, shop, monkeypatch):
    import sqlite3

    from row_bot.payments import STORE_FILE

    monkeypatch.setattr("row_bot.tools.approval_gate.note_payment_chat", lambda: "bought")
    paid = _pay(_payment(), shop)

    assert [payment.id for payment in store.in_chat("bought")] == [paid.id]
    assert store.in_chat("everyday") == [] and store.in_chat("") == []
    # A store from before chats were kept gains the column, its payments in no chat.
    with sqlite3.connect(on / STORE_FILE) as db:
        db.execute("ALTER TABLE payments DROP COLUMN chat_id")
    store._UPGRADED.clear()
    assert store.in_chat("bought") == [] and store.get(paid.id).status == "paid"
