"""Whether a payment may go ahead, and on whose say: the one place limits and allowances are decided.

Pure: everything it needs is passed in. Money is the person's own call; the only payment that doesn't ask them
is one inside an allowance they made by hand, for that payee, under its caps and before its end, requested by
their own message or by a workflow of theirs that names it. Nothing Row-Bot read, suggested or noticed in the
background ever uses one.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from row_bot.payments import Settings
from row_bot.payments.guards import never_pay
from row_bot.payments.model import Allowance, Money, Payment


@dataclass(frozen=True)
class Decision:
    kind: Literal["ask", "allowance", "refuse"]
    reason: str = ""
    allowance_id: str = ""


def decide(payment: Payment, settings: Settings, allowances: Sequence[Allowance], *, spent_this_month: int,
           allowance_spent: Mapping[str, int], now: float) -> Decision:
    """Refuse, use an allowance, or ask the person. *spent_this_month* and *allowance_spent* are minor units this
    calendar month, leaving this payment out."""

    if not settings.enabled:
        return Decision("refuse", "Payments are off. Turn them on in Settings › Payments.")
    if settings.paused:
        return Decision("refuse", "Payments are paused.")
    why_not = never_pay(payment, settings.never_pay)
    if why_not:
        return Decision("refuse", why_not)
    if settings.monthly_limit is None:
        return Decision("refuse", "Set a monthly limit in Settings › Payments first.")
    limit = Money.parse(settings.monthly_limit, settings.currency)
    if payment.total.currency != limit.currency:
        # Without a rate Row-Bot can't keep the monthly limit, so it doesn't pay.
        return Decision("refuse", f"Row-Bot pays in {limit.currency} only for now.")
    left = limit.minor - spent_this_month
    if payment.total.minor > left:
        return Decision("refuse", f"Over your monthly limit of {limit.words()} "
                                  f"({Money(max(left, 0), limit.currency).words()} left).")
    allowance = next((item for item in allowances
                      if _covers(item, payment, allowance_spent.get(item.id, 0), now)), None)
    if allowance is not None:
        return Decision("allowance", allowance_id=allowance.id)
    return Decision("ask")


def _covers(allowance: Allowance, payment: Payment, spent: int, now: float) -> bool:
    if payment.from_content or allowance.paused or now >= allowance.ends_at:
        return False
    if payment.origin == "workflow":
        named = payment.allowance_id == allowance.id
    else:
        named = payment.origin == "person" and payment.allowance_id in ("", allowance.id)
    return (named and payment.payee.host == allowance.payee_host
            and payment.total.currency == allowance.per_payment.currency
            and payment.total.minor <= allowance.per_payment.minor
            and spent + payment.total.minor <= allowance.per_month.minor)
