"""What every way to pay promises the payment flow (PAY6, payments plan §5).

The fake provider, Pay on the website (PAY3) and Link's one-time card (PAY5) each get ready, pay, say what became
of a payment and drop what they set up the same way: getting ready pays nothing, paying is one press whose answer
the provider repeats later, dropping is safe at any time and more than once, and a page that changed after the
person's OK is never got ready. The shop is made up, ``link-cli`` is the fake program (a real subprocess), and no
money moves.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

import row_bot.payments as payments
from row_bot.payments import store
from row_bot.payments.link import LinkCli
from row_bot.payments.model import Money, Payee, Payment
from row_bot.payments.providers.base import NotPrepared
from row_bot.payments.providers.link import LinkCheckout
from row_bot.payments.providers.web_checkout import WebCheckout
from tests.fixtures import link_cli
from tests.fixtures.payments import CHECKOUT, FakeProvider, FakeShop

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]  # Link's case runs the fake link-cli as a subprocess

WAYS = ["fake", "website", "link"]


@pytest.fixture(params=WAYS)
def way(request, tmp_path, monkeypatch, data):
    """One way to pay, a payment of $35.99 to shop.example recorded and approved as the flow would have it."""

    payments.save_settings(payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="USD", link=True))
    shop = FakeShop(text=CHECKOUT.replace("£", "$"))
    fake_link = None
    if request.param == "fake":
        provider = FakeProvider()
    else:
        provider = WebCheckout(shop.read, lambda: shop.press() or "", lambda: False, currency="USD")
        if request.param == "link":
            fake_link = link_cli.install(tmp_path / "bin", monkeypatch)
            provider = LinkCheckout(provider, LinkCli(), lambda card: card.clear() or True, lambda _words: True)
    payment = store.quote(Payment(payee=Payee("shop.example"), total=Money.parse("35.99", "USD"),
                                  way=provider.way, origin="person"))
    if fake_link is not None:
        assert provider.ask(payment)  # Approved in the person's Link app.

    def pressed() -> int:
        return provider.submits(payment.id) if request.param == "fake" else shop.presses

    return SimpleNamespace(name=request.param, provider=provider, payment=payment, shop=shop, pressed=pressed,
                           link=fake_link)


def test_getting_ready_pays_nothing(way):
    way.provider.prepare(way.payment)

    assert way.pressed() == 0
    assert way.provider.status(way.payment).status != "paid"


def test_paying_is_one_press_and_the_provider_says_the_same_afterwards(way):
    way.provider.prepare(way.payment)

    paid = way.provider.submit(way.payment)

    assert paid.status == "paid" and paid.reference and way.pressed() == 1
    assert way.provider.status(way.payment) == paid


def test_dropping_what_was_set_up_is_safe_at_any_time_and_twice(way):
    way.provider.cancel(way.payment)  # Before getting ready.
    way.provider.prepare(way.payment)
    way.provider.cancel(way.payment)
    way.provider.cancel(way.payment)

    assert way.pressed() == 0
    assert way.provider.status(way.payment).status != "paid"
    if way.link is not None:
        assert any(call[:2] == ["spend-request", "cancel"] for call in way.link.calls)


@pytest.mark.parametrize("change", ["total", "address"])
def test_a_page_that_changed_after_the_persons_ok_is_never_got_ready(way, change):
    if way.name == "fake":
        pytest.skip("the fake provider has no page")
    if change == "total":
        way.shop.text = way.shop.text.replace("$35.99", "$45.99")
    else:
        way.shop.url = "https://shop-example.net/checkout"

    with pytest.raises(NotPrepared):
        way.provider.prepare(way.payment)

    assert way.pressed() == 0
    if way.link is not None:
        assert not any("--include" in call for call in way.link.calls)  # Link's card was never fetched.
