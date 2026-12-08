"""A fake way to pay: it records every call and can fail, lose its answer or crash at any step. No money moves."""

from __future__ import annotations

from row_bot.payments.model import Payment
from row_bot.payments.providers.base import Outcome


CHECKOUT = """Anker Store
Checkout
Anker Nano 65W charger, black\t£32.99
Subtotal\t£32.99
Delivery\t£3.00
Order total
£35.99
Pay with your saved card
Place order"""
CONFIRMED = "Thank you for your order!\nOrder number: A-58201\nWe've emailed your receipt."
BANK = "3-D Secure\nYour bank asks you to confirm this payment in your banking app."
DECLINED = "Your card was declined. Try another way to pay."


class FakeShop:
    """A shop's checkout page in Row-Bot's browser (made up, on no network): its address and text, and the pages
    pressing its button shows, one per later read (the last one stays)."""

    def __init__(self, url: str = "https://shop.example/checkout", text: str = CHECKOUT) -> None:
        self.url = url
        self.text = text
        self.after: list[str] = [CONFIRMED]
        self.presses = 0
        self._shown = -1

    def read(self) -> tuple[str, str]:
        if self._shown < 0:
            return self.url, self.text
        page = self.after[min(self._shown, len(self.after) - 1)]
        self._shown += 1
        return self.url, page

    def press(self) -> None:
        self.presses += 1
        self._shown = 0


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
