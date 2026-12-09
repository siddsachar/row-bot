"""Pay on the website: the shop's own checkout in Row-Bot's browser, with the person's own card or wallet there.

Row-Bot presses the shop's own Place order button once the person (or their allowance) said yes, after reading
the page again: a page whose total or address changed since is a new question. It never types a card number or
a bank's code; when the bank asks the person to confirm, it waits for them.
"""

from __future__ import annotations

from collections.abc import Callable

from row_bot.payments import checkout
from row_bot.payments.guards import payee_host
from row_bot.payments.model import Money, Payment
from row_bot.payments.providers.base import NotPrepared, Outcome

WAY = "website"
BANK_UNFINISHED = "The bank's check wasn't finished."
NO_ANSWER = "The shop's page doesn't say."


class WebCheckout:
    """One checkout page. *read* gives the page's address and text; *press* presses the bound control once and
    gives what Row-Bot saw; *wait* waits a moment while the bank asks the person, False once it stops waiting."""

    way = WAY

    def __init__(self, read: Callable[[], tuple[str, str]], press: Callable[[], str], wait: Callable[[], bool], *,
                 currency: str = "") -> None:
        self._read = read
        self._press = press
        self._wait = wait
        self._currency = currency
        self.pressed = ""
        # What changed on the page after the person's OK (nothing was sent), if anything.
        self.changed = ""

    def quote(self) -> tuple[str, Money | None]:
        """The page's payee host and total (None when it can't be read for sure)."""

        url, text = self._read()
        return payee_host(url), checkout.read_total(text, self._currency)

    def prepare(self, payment: Payment) -> None:
        host, total = self.quote()
        if host != payment.payee.host:
            self.changed = f"The page moved to {host or 'another address'} after the person approved."
        elif total != payment.total:
            self.changed = (f"The total changed to {total.words()} after the person approved." if total else
                            "Row-Bot couldn't read the total again after the person approved.")
        if self.changed:
            raise NotPrepared(self.changed)

    def submit(self, payment: Payment) -> Outcome:
        self.pressed = self._press()
        return self.status(payment, waiting=True)

    def status(self, payment: Payment, *, waiting: bool = False) -> Outcome:
        """What the page says now. Only the shop's own page can say it went through: it is never "none"."""

        seen = checkout.after_paying(self._read()[1])
        while waiting and seen.status == "bank":
            if not self._wait():
                return Outcome("unsure", BANK_UNFINISHED)
            seen = checkout.after_paying(self._read()[1])
        if seen.status == "paid":
            return Outcome("paid", reference=seen.reference)
        if seen.status == "declined":
            return Outcome("failed", "The shop says the payment was declined.")
        return Outcome("unsure", BANK_UNFINISHED if seen.status == "bank" else NO_ANSWER)

    def cancel(self, payment: Payment) -> None:
        """Nothing was set up away from the page."""
