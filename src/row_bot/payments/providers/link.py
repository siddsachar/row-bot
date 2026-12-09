"""Pay on the website with a one-time card from Link (stage 1): the person approves in their Link app.

Row-Bot checks the limits first (``flow.pay``), then asks Link for a card for exactly this payment: the shop,
its total and its items come from the checkout page by code, never from the model. The person approves it in
their Link app; that is their approval (D5). Once approved, the card goes from Link's answer straight into the
shop's card fields and is wiped; then the shop's own Place order is pressed once, as with any website payment.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

import row_bot.payments as payments
from row_bot.payments import store
from row_bot.payments.link import APPROVED, ENDED, LinkCli, LinkError
from row_bot.payments.model import Payment
from row_bot.payments.providers.base import NotPrepared, Outcome
from row_bot.payments.providers.web_checkout import WebCheckout

logger = logging.getLogger(__name__)

WAY = "link"
# Link holds an approval open for 30 minutes.
APPROVAL_WAIT_SECONDS = 30 * 60
POLL_SECONDS = 3.0
NOT_APPROVED = "The person didn't approve it in Link."
NOT_IN_TIME = "The person didn't approve it in Link in time."
PAUSED = "Payments were paused."


class LinkCheckout:
    """A checkout page that asks for a card, paid with a one-time card from the person's Link.

    *shop* is the page (PAY3); *fill* puts a card's fields into the page and says whether they all went in;
    *wait* shows the person what Row-Bot waits for and waits a moment, False once it should stop (Stop).
    """

    way = WAY
    # Link asks the person in their Link app every time: no allowance skips it (stage 1).
    asks_always = True

    def __init__(self, shop: WebCheckout, cli: LinkCli, fill: Callable[[dict[str, str]], bool],
                 wait: Callable[[str], bool], *, clock: Callable[[], float] = time.monotonic) -> None:
        self.shop = shop
        self._cli = cli
        self._fill = fill
        self._wait = wait
        self._clock = clock
        self.request_id = ""
        # Why the person's approval in Link didn't come, when it didn't.
        self.refused = ""

    @property
    def pressed(self) -> str:
        return self.shop.pressed

    @property
    def changed(self) -> str:
        return self.shop.changed

    def ask(self, payment: Payment) -> bool:
        """The person's approval, in their Link app: a spend request for exactly this payment, then waiting."""

        try:
            request = self._cli.request(payment)
        except LinkError as exc:
            self.refused = str(exc)
            return False
        self.request_id = request.id
        # Kept with the payment until the shop's order number replaces it: a restart can still cancel it.
        store.advance(payment.id, ["quoted"], "quoted", reference=request.id)
        deadline = self._clock() + APPROVAL_WAIT_SECONDS
        words = f"approve {payment.total.words()} to {payment.payee.host} there"
        status = request.status
        while status not in ENDED and status != APPROVED:
            if not payments.is_enabled():
                self.refused = PAUSED
                break
            if self._clock() >= deadline:
                self.refused = NOT_IN_TIME
                break
            if not self._wait(words):
                self.refused = NOT_APPROVED
                break
            try:
                status = self._cli.check(request.id).status
            except LinkError:
                continue  # Asked again on the next turn of the wait.
        if status == APPROVED:
            return True
        if not self.refused:
            self.refused = NOT_IN_TIME if status == "expired" else NOT_APPROVED
        self._cancel_quietly()
        return False

    def prepare(self, payment: Payment) -> None:
        self.shop.prepare(payment)  # The page's total and address, again.
        try:
            card = self._cli.card(self.request_id)
        except LinkError as exc:
            raise NotPrepared(str(exc)) from exc
        try:
            filled = self._fill(card.fields())
        finally:
            card.wipe()
        if not filled:
            raise NotPrepared("Row-Bot couldn't put Link's card into this page's card fields.")

    def submit(self, payment: Payment) -> Outcome:
        return self.shop.submit(payment)

    def status(self, payment: Payment) -> Outcome:
        return self.shop.status(payment)

    def cancel(self, payment: Payment) -> None:
        self.request_id = self.request_id or payment.reference
        self._cancel_quietly()

    def _cancel_quietly(self) -> None:
        if not self.request_id.startswith("lsrq_"):
            return
        try:
            self._cli.cancel(self.request_id)
        except LinkError:
            # An approved card that isn't used expires at Link on its own.
            logger.info("Link's request couldn't be cancelled; it expires on its own")
