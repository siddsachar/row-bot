"""A payment from its quote to its end, never paid twice.

    quoted ─► approved ─► credential_requested ─► submitting ─► paid | failed | unsure
       │          │                │
       ▼          ▼                ▼
    blocked   cancelled        failed | cancelled

Each status is written before the step it allows (``store.advance``, compare-and-set), so a crash leaves a status
that says how far it got: :func:`reconcile` asks the provider what became of a payment left under way, and
nothing is submitted again. A retry is a new payment.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime

import row_bot.payments as payments
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.payments import policy, store
from row_bot.payments.model import Payment
from row_bot.payments.providers.base import NotPrepared, Outcome, Provider

logger = logging.getLogger(__name__)

AskPerson = Callable[[Payment], bool]
UNSURE = "Row-Bot can't tell whether it went through."
PAUSED = "Payments were paused."


def _month_start(now: float) -> float:
    local = datetime.fromtimestamp(now).astimezone()
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()


def _decide(payment: Payment, now: float) -> policy.Decision:
    since = _month_start(now)
    allowances = store.allowances()
    return policy.decide(
        payment, payments.settings(), allowances,
        spent_this_month=store.spent(payment.total.currency, since, leaving_out=payment.id),
        allowance_spent={item.id: store.spent(item.per_payment.currency, since, allowance_id=item.id,
                                              leaving_out=payment.id) for item in allowances},
        now=now)


def unsettled_note(payment: Payment) -> str:
    """A line for the card when an earlier payment to the same payee may have gone through."""

    earlier = store.unsettled(payment.payee.host, leaving_out=payment.id)
    if not earlier:
        return ""
    return (f"Row-Bot can't tell whether an earlier {earlier[-1].total.words()} payment to {payment.payee.words()} "
            "went through: check before you pay again.")


def ask_person(payment: Payment, *, how: str = "", tool: str = "pay", page: str = "") -> bool:
    """The payment card: only the person answers it, under every approval level, for exactly this payment.
    *how* says what Row-Bot will do once they say yes; *tool* and *page* are the browser action and checkout
    page it pays on, if any (the card then shows the page)."""

    from row_bot.tools.approval_gate import payment_approval

    question = f"Pay {payment.total.words()} to {payment.payee.words()}?"
    warning = unsettled_note(payment)
    lines = [f"{item.name}: {item.price.words()}" for item in payment.items] + [f"Total: {payment.total.words()}"]
    lines += [line for line in (how, warning) if line]
    request = {"tool": tool, "label": "Pay", "question": question, "description": "\n".join(lines),
               "args": {"payment_id": payment.id, "payee": payment.payee.host, "total": payment.total.words()},
               # The card shows these as its own parts: the total first, a warning only when one applies.
               "payment": {"total": payment.total.words(), "how": how, "warning": warning,
                           "items": [{"name": item.name, "price": item.price.words()} for item in payment.items]}}
    if page:
        request["origin_and_path"] = page
    refusal, _line = payment_approval(
        request,
        binding=payment.binding(),
        blocked_message="Payments need your OK, and this chat is on Block.",
        cancelled_message="You said no; Row-Bot didn't pay.")
    return refusal is None


def pay(payment: Payment, provider: Provider, *, ask: AskPerson = ask_person,
        clock: Callable[[], float] = time.time) -> Payment:
    """Pay *payment* if the person (or an allowance of theirs) says so; what became of it.

    A payment already recorded under its id never runs twice: it comes back as it is, or, when there was no
    clear answer, as the provider now says it went.
    """

    from row_bot.tools.approval_gate import APP_ONLY_PAYMENTS, in_chat_app, note_payment_chat

    chat_id = note_payment_chat()  # An allowance's payment too, one refused without asking, and one while paused.
    if not payments.is_enabled():
        # Off or paused: nothing is recorded, and nothing pays.
        reason = "Payments are paused." if payments.is_paused() else "Payments are off."
        return replace(payment, status="blocked", reason=reason)
    if payment.origin == "channel" or in_chat_app():
        # Asked only in Row-Bot's own app (D3), and no allowance pays for a chat app's request.
        return replace(payment, status="blocked", reason=APP_ONLY_PAYMENTS)
    recorded = store.quote(payment, now=clock(), chat_id=chat_id)
    if recorded.status == "unsure":
        # A retry after no clear answer: the provider says what became of it; it is never sent again.
        return _check_with(provider, recorded)
    if recorded.status != "quoted":
        return recorded
    with store.lock:
        decision = _decide(recorded, clock())
        if decision.kind == "allowance" and (store.unsettled(recorded.payee.host, leaving_out=recorded.id)
                                             or getattr(provider, "asks_always", False)):
            # An earlier payment there may have gone through, or the way to pay asks the person itself (Link):
            # the person decides, not the allowance.
            decision = policy.Decision("ask", "")
        if decision.kind == "allowance":
            store.advance(recorded.id, ["quoted"], "approved", reason="Allowance",
                          allowance_id=decision.allowance_id)
            _note(recorded, by="allowance", outcome="approve", reason="Your allowance for this shop.")
    if decision.kind == "refuse":
        store.advance(recorded.id, ["quoted"], "blocked", reason=decision.reason)
        _note(recorded, by="policy", outcome="refuse", reason=decision.reason)
        return store.get(recorded.id)  # type: ignore[return-value]
    if decision.kind == "ask":
        if not ask(recorded):
            # The person's no, or why the provider's own approval didn't come (Link: Pause, too late, an error).
            reason = str(getattr(provider, "refused", "") or "You said no.")
            store.advance(recorded.id, ["quoted"], "cancelled", reason=reason)
            return store.get(recorded.id)  # type: ignore[return-value]
        with store.lock:
            # Limits and the pause switch may have changed while the card waited.
            again = _decide(recorded, clock()) if payments.is_enabled() else policy.Decision("refuse", PAUSED)
            if again.kind == "refuse":
                store.advance(recorded.id, ["quoted"], "blocked", reason=again.reason)
                _cancel_quietly(provider, recorded)  # What the approval set up (Link's request) goes too.
                return store.get(recorded.id)  # type: ignore[return-value]
            store.advance(recorded.id, ["quoted"], "approved", reason="You approved.")
    return _carry_out(recorded.id, provider)


def _note(payment: Payment, *, by: str, outcome: str, reason: str) -> None:
    """Settings › Activity's row for a payment decided without a card: the payee and total only."""

    from row_bot.tools.approval_gate import note_payment_decision

    note_payment_decision({"total": payment.total.words(), "summary": f"{payment.total.words()} to "
                           f"{payment.payee.host}"}, by=by, outcome=outcome, reason=reason)


def _carry_out(payment_id: str, provider: Provider) -> Payment:
    payment = store.get(payment_id)
    if payment is None or not store.advance(payment_id, ["approved"], "credential_requested"):
        return payment  # type: ignore[return-value]
    try:
        provider.prepare(payment)
    except Exception as exc:
        logger.warning("Payment %s couldn't be prepared", payment_id, exc_info=not isinstance(exc, NotPrepared))
        reason = str(exc) if isinstance(exc, NotPrepared) else "The payment couldn't be prepared."
        store.advance(payment_id, ["credential_requested"], "failed", reason=reason)
        _cancel_quietly(provider, payment)
        return store.get(payment_id)  # type: ignore[return-value]
    if not store.advance(payment_id, ["credential_requested"], "submitting"):
        _cancel_quietly(provider, payment)  # Paused while it was being prepared.
        return store.get(payment_id)  # type: ignore[return-value]
    try:
        outcome = provider.submit(payment)
    except Exception:
        logger.warning("Payment %s: no clear answer from %s", payment_id, provider.way, exc_info=True)
        outcome = Outcome("unsure", UNSURE)
    _settle(payment_id, ["submitting"], outcome)
    return store.get(payment_id)  # type: ignore[return-value]


def _settle(payment_id: str, expected: list[str], outcome: Outcome) -> None:
    status = "failed" if outcome.status == "none" else outcome.status
    reason = outcome.detail or {"failed": "It didn't go through.", "unsure": UNSURE}.get(status, "")
    store.advance(payment_id, expected, status, reason=reason, reference=outcome.reference)


def _cancel_quietly(provider: Provider, payment: Payment) -> None:
    try:
        provider.cancel(payment)
    except Exception:
        logger.warning("Payment %s: %s couldn't drop what it prepared", payment.id, provider.way, exc_info=True)


def reconcile(provider: Provider) -> list[Payment]:
    """After a restart: ask the provider what became of each payment left under way or unsure. Nothing is
    submitted again; one never submitted is failed and what was prepared for it dropped."""

    settled = []
    for payment in store.with_status([*store.IN_FLIGHT, "unsure"]):
        if payment.way != provider.way:
            continue
        if payment.status == "credential_requested":
            store.advance(payment.id, ["credential_requested"], "failed", reason="It wasn't sent before Row-Bot "
                          "stopped, so nothing was paid.")
            _cancel_quietly(provider, payment)
            settled.append(store.get(payment.id))
        else:
            settled.append(_check_with(provider, payment))
    return settled  # type: ignore[return-value]


def _check_with(provider: Provider, payment: Payment) -> Payment:
    """Settle a payment that was sent (or may have been) by the provider's own answer; nothing is sent."""

    try:
        outcome = provider.status(payment)
    except Exception:
        logger.warning("Payment %s: %s couldn't say what became of it", payment.id, provider.way, exc_info=True)
        outcome = Outcome("unsure", UNSURE)
    _settle(payment.id, [payment.status], outcome)
    return store.get(payment.id)  # type: ignore[return-value]


def pause(providers: Mapping[str, Provider] | None = None) -> None:
    """The kill switch: nothing pays from now on, and every payment not yet sent stops."""

    payments.set_paused(True)
    if not (get_row_bot_data_dir(create=False) / payments.STORE_FILE).exists():
        return
    for payment in store.with_status(["quoted", "approved", "credential_requested"]):
        if store.advance(payment.id, [payment.status], "cancelled", reason=PAUSED) and payment.status != "quoted":
            provider = (providers or {}).get(payment.way)
            if provider is not None:
                _cancel_quietly(provider, payment)
