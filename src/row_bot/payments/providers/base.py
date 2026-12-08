"""What a way to pay does for the payment flow. Providers move the money; Row-Bot never does."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from row_bot.payments.model import Payment


@dataclass(frozen=True)
class Outcome:
    """How a payment ended at the provider: "none" when the provider has no record of it (nothing was paid)."""

    status: Literal["paid", "failed", "unsure", "none"]
    detail: str = ""
    reference: str = ""


class NotPrepared(Exception):
    """``prepare`` found the payment isn't what the person approved (the page's total or address changed): its
    words say what changed, and nothing is sent."""


class Provider(Protocol):
    """One way to pay. Every call is keyed by ``payment.id``, so a repeat never pays twice."""

    way: str

    def prepare(self, payment: Payment) -> None:
        """Get ready to pay exactly this payment (a one-time card, the shop's checkout); pays nothing."""

    def submit(self, payment: Payment) -> Outcome:
        """Pay it: called at most once per payment."""

    def status(self, payment: Payment) -> Outcome:
        """What became of it, after a crash or an unclear answer."""

    def cancel(self, payment: Payment) -> None:
        """Drop what ``prepare`` set up for a payment that won't go ahead."""
