"""PAY5: pay on the website with a one-time card from the person's own Link (stage 1).

Row-Bot checks the limits, asks Link for a card for exactly the page's payment, waits while the person approves it
in their Link app (their only approval), puts the card into the shop's fields from memory and presses Place order
once. ``link-cli`` is a fake program on PATH run through the real subprocess path (``tests/fixtures/link_cli.py``);
the shop is made up and no browser starts. No network, no real money.
"""

from __future__ import annotations

import logging
import subprocess
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest

import row_bot.payments as payments
from row_bot.browser.service import ActionResult, BrowserEngine, BrowserSessionManager
from row_bot.cancellation import CancellationScope, use_cancellation_scope
from row_bot.payments import flow, store
from row_bot.payments.link import INSTALL, REGIONS, TEST_MODE, LinkCli, LinkError
from row_bot.payments.model import Allowance, Money, Payee, Payment
from row_bot.payments.providers import link as link_provider
from row_bot.tools import approval_gate, browser_tool
from tests.fixtures import link_cli
from tests.fixtures.payments import CHECKOUT, FakeShop

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]  # the person's link-cli runs as a real subprocess

NUMBER = link_cli.TEST_CARD["number"]
PLACE_ORDER = {"role": "button", "name": "Place order", "url": "https://shop.example/checkout", "secret": "",
               "card": True, "price": True, "search": False, "submit": "Place order"}


class CardShopEngine(BrowserEngine):
    """The real engine's pane state; the page is a fake shop with card fields."""

    def __init__(self, state) -> None:
        super().__init__()
        self.state = state

    def inspect(self, chat_id, ref):
        return dict(PLACE_ORDER)

    def act(self, chat_id, label, step, *, settle=True, timeout=120.0):
        self.state.shop.press()
        return ActionResult(f"{label}: done")

    def page_text(self, chat_id):
        return self.state.shop.read()

    def current_url(self, chat_id="default"):
        return self.state.shop.url

    def model_picture(self, chat_id):
        return None

    def asks_for_card(self, chat_id):
        return self.state.card_fields

    def fill_card(self, chat_id, card):
        self.state.filled.append(card.get("number") == NUMBER and card.get("cvc") == "314")
        card.clear()
        return self.state.fill_ok

    def set_waiting(self, chat_id, waiting):
        if waiting:
            self.state.waiting.append(waiting)
        super().set_waiting(chat_id, waiting)


@pytest.fixture
def link(tmp_path, monkeypatch, data):
    payments.save_settings(payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="USD",
                                             link=True))
    fake = link_cli.install(tmp_path / "bin", monkeypatch)
    state = SimpleNamespace(shop=FakeShop(text=CHECKOUT.replace("£", "$")), asked=[], card_fields=True,
                            filled=[], fill_ok=True, waiting=[], fake=fake)
    manager = BrowserSessionManager()
    engine = CardShopEngine(state)
    manager._engine = engine
    monkeypatch.setattr(browser_tool, "_session_manager", manager)
    monkeypatch.setattr(browser_tool, "_get_thread_id", lambda: "conversation-a")
    monkeypatch.setattr(link_provider, "POLL_SECONDS", 0.0)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "approve")
    monkeypatch.setattr("row_bot.agent.get_current_runtime_surface", lambda: "normal_chat")
    monkeypatch.setattr("row_bot.approval_review.review", lambda *_a, **_k: pytest.fail("the reviewer was asked"))

    def card(payload):
        state.asked.append(payload)
        return approval_gate.bound_answer(True, payload["binding"])

    monkeypatch.setattr("langgraph.types.interrupt", card)
    yield state
    engine.close()
    # Link's test mode, always (5.5): every request any test made carried --test.
    assert all("--test" in call for call in fake.calls if call[:2] == ["spend-request", "create"])


def _click() -> str:
    tools = {tool.name: tool for tool in browser_tool.BrowserTool().as_langchain_tools()}
    return tools["browser_click"].func(ref="e9")


def _payments() -> list:
    return store.with_status(["quoted", "approved", "credential_requested", "submitting", "paid", "failed", "unsure",
                              "blocked", "cancelled"])


def _commands(fake) -> list[str]:
    return [" ".join(arg for arg in call if not arg.startswith("--"))[:30] for call in fake.calls]


def _nowhere(data, caplog, *texts) -> None:
    """The card number is in no file of the data folder, no log line and none of what the model was told."""
    for path in data.rglob("*"):
        if path.is_file():
            assert NUMBER.encode() not in path.read_bytes(), path
    assert NUMBER not in caplog.text
    for text in texts:
        assert NUMBER not in text


# ── Approved in Link, then the card into the fields and Place order once ─────


def test_the_person_approves_in_link_and_row_bot_fills_the_card_and_presses_place_order_once(link, data, caplog):
    caplog.set_level(logging.DEBUG)

    result = _click()

    assert result.startswith("Paid $35.99 to shop.example with a one-time card from Link (order A-58201).")
    assert link.asked == []  # Link's own approval is the person's only one (D5)
    assert link.waiting[0] == "Waiting for your Link app: approve $35.99 to shop.example there"
    assert link.filled == [True] and link.shop.presses == 1
    [create] = [call for call in link.fake.calls if call[:2] == ["spend-request", "create"]]
    for pair in (["--merchant-name", "shop.example"], ["--merchant-url", "https://shop.example"],
                 ["--amount", "3599"], ["--currency", "usd"], ["--format", "json"]):
        assert pair[1] == create[create.index(pair[0]) + 1]
    assert "--request-approval" in create and "--test" in create
    [paid] = _payments()
    assert (paid.status, paid.way, paid.reference) == ("paid", "link", "A-58201")
    _nowhere(data, caplog, result)


@pytest.mark.parametrize(("statuses", "said"), [
    # The person's own no reads like the payment card's: it leaves room for them to ask for another way.
    (["pending_approval", "denied"],
     "Not paid: The person didn't approve it in Link. Don't look for another way to pay unless they ask."),
    (["pending_approval", "expired"],
     "Not paid: The person didn't approve it in Link in time. Tell the person why; don't look for another way to "
     "pay."),
])
def test_a_payment_not_approved_in_link_fills_nothing_presses_nothing_and_is_cancelled(link, statuses, said):
    link.fake.set(statuses=statuses)

    result = _click()

    assert result == said
    assert link.filled == [] and link.shop.presses == 0
    assert "spend-request cancel" in _commands(link.fake)[-1]
    assert [payment.status for payment in _payments()] == ["cancelled"]


def test_stop_while_waiting_for_link_cancels_the_request_and_presses_nothing(link, monkeypatch):
    link.fake.set(statuses=["pending_approval"])
    scope = CancellationScope()
    monkeypatch.setattr(link_provider.LinkCli, "check", lambda self, request_id: (scope.cancel(), SimpleNamespace(
        id=request_id, status="pending_approval"))[1])

    with use_cancellation_scope(scope):
        result = _click()

    assert result.startswith("Not paid: The person didn't approve it in Link.")
    assert link.shop.presses == 0 and "spend-request cancel" in _commands(link.fake)[-1]


def test_pause_while_waiting_for_link_cancels_the_request_and_presses_nothing(link, monkeypatch):
    link.fake.set(statuses=["pending_approval"])
    check = link_provider.LinkCli.check

    def paused_meanwhile(self, request_id):
        flow.pause()
        return check(self, request_id)

    monkeypatch.setattr(link_provider.LinkCli, "check", paused_meanwhile)
    monkeypatch.setattr(link_provider, "APPROVAL_WAIT_SECONDS", 2.0)  # Without the pause check: "in time", fast.

    result = _click()

    assert result.startswith("Not paid: Payments were paused.")
    assert link.filled == [] and link.shop.presses == 0 and "spend-request cancel" in _commands(link.fake)[-1]


def test_a_limit_lowered_while_link_waited_fetches_no_card_and_cancels_links_request(link, monkeypatch):
    check = link_provider.LinkCli.check

    def lowered_meanwhile(self, request_id):
        payments.save_settings(replace(payments.settings(), monthly_limit=Decimal("10")))
        return check(self, request_id)

    monkeypatch.setattr(link_provider.LinkCli, "check", lowered_meanwhile)

    result = _click()

    assert result.startswith("Not paid: Over your monthly limit") and link.shop.presses == 0
    assert not any("--include" in call for call in link.fake.calls)  # The card was never fetched.
    assert "spend-request cancel" in _commands(link.fake)[-1]


def test_limits_are_checked_before_link_is_asked(link):
    link.shop.text = CHECKOUT.replace("£35.99", "$235.99").replace("£", "$")

    result = _click()

    assert result.startswith("Not paid:") and link.shop.presses == 0
    assert not any(call[:2] == ["spend-request", "create"] for call in link.fake.calls)


@pytest.mark.parametrize("surface", ["channel", "approval"])
def test_in_a_chat_app_link_is_never_asked(link, monkeypatch, surface):
    """Payments are approved only in Row-Bot's own app (D3): a chat app's payment is refused before Link."""
    monkeypatch.setattr("row_bot.agent.get_current_runtime_surface", lambda: surface)

    result = _click()

    assert result.startswith("Not paid: Row-Bot asks for payments only in its own app")
    assert link.fake.calls == [] and link.asked == [] and link.filled == [] and link.shop.presses == 0


def test_a_card_that_doesnt_go_into_the_fields_is_never_submitted_and_the_request_is_cancelled(link):
    link.fill_ok = False

    result = _click()

    assert result.startswith("Not paid: Row-Bot couldn't put Link's card into this page's card fields.")
    assert link.shop.presses == 0 and "spend-request cancel" in _commands(link.fake)[-1]
    assert [payment.status for payment in _payments()] == ["failed"]


def test_an_allowance_never_skips_the_persons_approval_in_link(link):
    store.add_allowance(Allowance(payee_host="shop.example", per_payment=Money.parse("50", "USD"),
                                  per_month=Money.parse("100", "USD"), ends_at=4_102_444_800.0))

    _click()

    assert any(call[:2] == ["spend-request", "create"] for call in link.fake.calls)
    assert [payment.status for payment in _payments()] == ["paid"]


def test_without_link_on_or_card_fields_it_is_the_person_s_own_payment_card(link):
    link.card_fields = False

    _click()

    [card] = link.asked
    assert card["question"] == "Pay $35.99 to shop.example?" and link.fake.calls == []


def test_without_link_cli_nothing_is_paid_and_the_person_is_told(link, monkeypatch):
    monkeypatch.setattr("row_bot.payments.link.shutil.which", lambda _name: None)

    result = _click()

    assert result.startswith(f"Not paid: Link isn't set up on this computer. {REGIONS}")
    assert link.shop.presses == 0 and link.filled == []


def test_a_restart_cancels_links_request_for_a_payment_never_submitted(link):
    payment = Payment(payee=Payee("shop.example"), total=Money.parse("35.99", "USD"), way="link", origin="person")
    store.quote(payment, now=0.0)
    store.advance(payment.id, ["quoted"], "quoted", reference="lsrq_test123")
    store.advance(payment.id, ["quoted"], "approved")
    store.advance(payment.id, ["approved"], "credential_requested")
    provider = link_provider.LinkCheckout(SimpleNamespace(pressed="", changed=""), LinkCli(), lambda _card: False,
                                          lambda _words: False)

    [settled] = flow.reconcile(provider)

    assert settled.status == "failed" and link.fake.calls[-1][:3] == ["spend-request", "cancel", "lsrq_test123"]


# ── The person's own link-cli: setup, and what is never passed to it ─────────


def test_setup_says_where_link_cli_comes_from_where_link_works_and_that_it_is_test_mode(link, monkeypatch):
    signed_in = LinkCli().account()
    assert signed_in.state == "signed_in" and TEST_MODE in signed_in.words
    link.fake.set(authenticated=False)
    signed_out = LinkCli().account()
    assert signed_out.state == "signed_out" and REGIONS in signed_out.words and TEST_MODE in signed_out.words
    sign_in = LinkCli().sign_in()
    assert (sign_in.url, sign_in.phrase) == ("https://link.example/device", "brave-otter-42")
    monkeypatch.setattr("row_bot.payments.link.shutil.which", lambda _name: None)
    missing = LinkCli().account()
    assert missing.state == "missing" and INSTALL in missing.words and REGIONS in missing.words
    assert TEST_MODE == "Link runs in test mode in this preview: no real money moves." and TEST_MODE in missing.words


@pytest.mark.parametrize("shape", ["list", "object"])
def test_link_s_answer_is_read_as_link_cli_1_7_gives_it_and_as_a_bare_object(link, shape):
    """link-cli 1.7.1 answers every command with one object in a JSON list (R25): sign-in, the account and a
    payment's request all read it."""
    link.fake.set(shape=shape)
    payment = Payment(payee=Payee("shop.example"), total=Money.parse("35.99", "USD"), way="link", origin="person")

    assert LinkCli().account().state == "signed_in"
    assert LinkCli().sign_in().url == "https://link.example/device"
    request = LinkCli().request(payment)
    assert (request.id, LinkCli().check(request.id).status) == ("lsrq_test123", "pending_approval")
    assert LinkCli().card(request.id).fields()["number"] == link_cli.TEST_CARD["number"]


@pytest.mark.parametrize("answer", ["[]", '[{"authenticated": true}, {"authenticated": true}]', '[["x"]]', "[true]",
                                    '"signed in"', "true"])
def test_any_other_shape_of_answer_is_not_read(answer):
    cli = LinkCli(which=lambda _name: "link-cli",
                  run=lambda argv, _timeout: subprocess.CompletedProcess(argv, 0, answer, ""))

    with pytest.raises(LinkError, match="couldn't read Link's answer"):
        cli.sign_in()
    assert cli.account().state == "signed_out"


@pytest.mark.parametrize("environment", [{}, {"ROW_BOT_PAYMENTS_LINK_TEST": "0", "ROW_BOT_PAYMENTS_LINK_LIVE": "1",
                                              "LINK_LIVEMODE": "1", "ROW_BOT_PAYMENTS_PREVIEW": "1"}])
def test_every_link_request_is_made_in_link_s_test_mode_whatever_the_environment_says(link, monkeypatch,
                                                                                         environment):
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    payment = Payment(payee=Payee("shop.example"), total=Money.parse("35.99", "USD"), way="link", origin="person")

    LinkCli().request(payment)
    _click()

    creates = [call for call in link.fake.calls if call[:2] == ["spend-request", "create"]]
    assert len(creates) == 2 and all("--test" in call for call in creates)


@pytest.mark.parametrize("unsafe", ['shop" & calc', "a|b", "50%", "x^y", "<script>", "(boom)", "hi!"])
def test_nothing_cmd_exe_would_read_as_a_command_is_ever_passed_to_link_cli(link, unsafe):
    before = len(link.fake.calls)
    payment = Payment(payee=Payee(unsafe), total=Money.parse("35.99", "USD"), way="link", origin="person")

    with pytest.raises(LinkError):
        LinkCli().request(payment)

    assert len(link.fake.calls) == before


@pytest.mark.parametrize(("symbol", "currency"), [("£", "GBP"), ("€", "EUR")])
def test_a_checkout_in_another_currency_is_paid_with_the_persons_own_card_as_without_link(link, symbol, currency):
    """Link pays in US and Canadian dollars only: for a person in the UK or the EU with Link on, a shop that asks
    for a card is still paid the PAY3 way, never refused because Link is on."""
    payments.save_settings(payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency=currency,
                                             link=True))
    link.shop.text = CHECKOUT.replace("£", symbol)

    result = _click()

    [card] = link.asked
    assert card["question"] == f"Pay {symbol}35.99 to shop.example?" and link.fake.calls == []
    assert result.startswith(f"Paid {symbol}35.99 to shop.example") and "Link" not in result
    assert link.filled == [] and link.shop.presses == 1


def test_link_is_never_asked_for_a_card_in_another_currency(link):
    payment = Payment(payee=Payee("shop.example"), total=Money.parse("35.99", "GBP"), way="link", origin="person")

    with pytest.raises(LinkError, match="US or Canadian dollars"):
        LinkCli().request(payment)
    assert link.fake.calls == []


# ── The card lives in memory only ─────────────────────────────────────────────


def test_links_card_is_never_in_a_log_a_crash_report_the_transcript_or_what_learning_may_keep(
        link, data, caplog, monkeypatch):
    """Paid once, then a page that breaks while the card is in hand: the number is in no log line, no crash
    report, nothing the model was told (what the transcript, traces and Learning keep) and no file of the data
    folder, and the chat is one Learning never records."""

    from row_bot import stability, threads
    from row_bot.agent import _current_thread_id_var
    from row_bot.learning import scope

    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(stability, "_CRASH_DIR", data / "crashes")
    chat = threads.create_thread("Buy the tea", seed_default_skills=False)
    token = _current_thread_id_var.set(chat)
    try:
        paid = _click()
        crashed: list[BaseException] = []

        def breaks(card):
            crashed.append(RuntimeError("The page went away while its card fields were being filled"))
            raise crashed[-1]

        monkeypatch.setattr(CardShopEngine, "fill_card", lambda self, chat_id, card: breaks(card))
        link.shop = FakeShop(text=CHECKOUT.replace("£", "$"))  # A second checkout, whose page breaks.
        broken = _click()
        stability._sys_excepthook(RuntimeError, crashed[0], crashed[0].__traceback__)  # As if it went uncaught.
    finally:
        _current_thread_id_var.reset(token)

    assert paid.startswith("Paid $35.99") and broken.startswith("Not paid:") and link.shop.presses == 0
    assert list((data / "crashes").glob("*.json"))  # The crash report was written, without the card.
    assert threads.payment_asked(chat) and scope.is_payment_chat([chat])
    _nowhere(data, caplog, paid, broken)
