"""A fake way to pay: it records every call and can fail, lose its answer or crash at any step. No money moves."""

from __future__ import annotations

from row_bot.payments.model import Payment
from row_bot.payments.providers.base import Outcome


class Crash(BaseException):
    """Row-Bot stopping mid-step (the app closed, the computer slept): nothing after it runs."""


class FakeProvider:
    way = "fake"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        # The step that raises: "prepare" or "submit" (an error), or "crash:prepare"/"crash:submit" (Row-Bot stops).
        self.fail_at = ""
        self.answer = Outcome("paid", reference="order-1")
        self.paid: set[str] = set()

    def prepare(self, payment: Payment) -> None:
        self.calls.append(("prepare", payment.id))
        if self.fail_at == "crash:prepare":
            raise Crash
        if self.fail_at == "prepare":
            raise RuntimeError("the shop's page didn't load")

    def submit(self, payment: Payment) -> Outcome:
        self.calls.append(("submit", payment.id))
        if self.fail_at in {"submit", "crash:submit"}:
            self.paid.add(payment.id)  # The money moved; the answer never came back.
            if self.fail_at == "crash:submit":
                raise Crash
            raise ConnectionError("connection lost")
        if self.answer.status == "paid":
            self.paid.add(payment.id)
        return self.answer

    def status(self, payment: Payment) -> Outcome:
        self.calls.append(("status", payment.id))
        return Outcome("paid", reference="order-1") if payment.id in self.paid else Outcome("none")

    def cancel(self, payment: Payment) -> None:
        self.calls.append(("cancel", payment.id))

    def submits(self, payment_id: str) -> int:
        return self.calls.count(("submit", payment_id))
