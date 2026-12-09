"""Settings › Payments over the client API (PAY4): the switch, the monthly limit, Pause, allowances, Link's
sign-in and the latest payments, each only from the person's own app.

The fake ``link-cli`` runs as a real subprocess (``tests/fixtures/link_cli.py``); no network, no money.
"""

from __future__ import annotations

import os
import shutil
from decimal import Decimal

import pytest

import row_bot.payments as payments
from row_bot.payments import store
from row_bot.payments.model import Allowance, Money, Payee, Payment
from tests.fixtures import link_cli
from tests.subsystem.client_protocol.test_protocol_security import bootstrap, client_app

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]  # Link's state comes from link-cli, a subprocess

@pytest.fixture
def api(data, monkeypatch):
    """The person's app, signed in, with no link-cli on this computer unless a test installs one."""

    monkeypatch.setattr(shutil, "which", lambda _name, *args, **kwargs: None)
    client, _service, _active = client_app()
    with client:
        _data, headers = bootstrap(client)

        class Api:
            def get(self) -> dict:
                response = client.get("/api/v1/payments", headers=headers)
                assert response.status_code == 200, response.text
                return response.json()

            def send(self, method: str, path: str, body: dict | None = None):
                return client.request(method, f"/api/v1/payments{path}", json=body, headers=headers)

        yield Api()


def _on(api) -> dict:
    response = api.send("PUT", "/settings", {"enabled": True, "monthly_limit": "200", "currency": "GBP"})
    assert response.status_code == 200, response.text
    return response.json()


def test_without_the_preview_there_are_no_payments_and_nothing_changes(api, data, monkeypatch):
    monkeypatch.delenv(payments.PREVIEW_ENV)

    view = api.get()
    refused = api.send("PUT", "/settings", {"enabled": True, "monthly_limit": "200", "currency": "GBP"})

    assert view["available"] is False and view["link"] is None
    assert refused.json()["code"] == "action_unavailable"
    assert not (data / payments.SETTINGS_FILE).exists() and not (data / payments.STORE_FILE).exists()


def test_reading_settings_creates_no_payments_file(api, data):
    view = api.get()

    assert view["available"] is True and view["enabled"] is False and view["recent"] == []
    assert not (data / payments.STORE_FILE).exists()


def test_payments_go_on_only_with_a_monthly_limit(api):
    refused = api.send("PUT", "/settings", {"enabled": True})

    view = _on(api)

    assert refused.json()["code"] == "invalid_command" and payments.settings().enabled is True
    assert (view["enabled"], view["monthly_limit"], view["currency"], view["spent_this_month"]) == (
        True, "200", "GBP", "£0.00")


def test_never_pay_keeps_only_real_hosts(api):
    _on(api)

    saved = api.send("PUT", "/settings", {"never_pay": ["https://Casino.example/play", "casino.example"]})
    refused = api.send("PUT", "/settings", {"never_pay": ["not a host"]})

    assert saved.json()["never_pay"] == ["casino.example"]
    assert refused.json()["code"] == "invalid_command" and payments.settings().never_pay == ("casino.example",)


def test_pause_stops_a_payment_waiting_for_the_person_and_cancels_links_open_request(api, tmp_path, monkeypatch):
    _on(api)
    fake = link_cli.install(tmp_path / "bin", monkeypatch)
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: str(tmp_path / "bin" / (
        "link-cli.cmd" if os.name == "nt" else "link-cli")))
    waiting = store.quote(Payment(payee=Payee("shop.example"), total=Money.parse("35.99", "GBP"), way="website",
                                  origin="person"))
    approved = store.quote(Payment(payee=Payee("shop.example"), total=Money.parse("12.00", "GBP"), way="link",
                                   origin="person"))
    store.advance(approved.id, ["quoted"], "approved", reason="You approved.", reference="lsrq_open1")

    paused = api.send("POST", "/pause", {"paused": True}).json()

    assert paused["paused"] is True and payments.is_enabled() is False
    assert [(payment["status"], payment["reason"]) for payment in paused["recent"]] == [
        ("cancelled", "Payments were paused."), ("cancelled", "Payments were paused.")]
    assert {store.get(waiting.id).status, store.get(approved.id).status} == {"cancelled"}
    assert ["spend-request", "cancel", "lsrq_open1"] in [call[:3] for call in fake.calls]
    assert all(payment["reference"] == "" for payment in paused["recent"])  # Link's request id is never shown.

    resumed = api.send("POST", "/pause", {"paused": False}).json()
    assert resumed["paused"] is False and payments.is_enabled() is True


def test_an_allowance_the_person_makes_pauses_and_goes(api):
    _on(api)

    made = api.send("POST", "/allowances", {"payee_host": "Tesco.com", "per_payment": "90", "per_month": "360",
                                            "days": 90}).json()
    [allowance] = made["allowances"]
    assert (allowance["payee_host"], allowance["per_payment"], allowance["per_month"],
            allowance["used_this_month"], allowance["paused"], allowance["ended"]) == (
        "tesco.com", "£90.00", "£360.00", "£0.00", False, False)
    [saved] = store.allowances()
    assert saved.per_payment == Money.parse("90", "GBP") and saved.ends_at > 0

    paused = api.send("POST", f"/allowances/{allowance['allowance_id']}/pause", {"paused": True}).json()
    assert paused["allowances"][0]["paused"] is True and store.allowances()[0].paused is True

    gone = api.send("DELETE", f"/allowances/{allowance['allowance_id']}").json()
    assert gone["allowances"] == [] and store.allowances() == []
    assert api.send("DELETE", f"/allowances/{allowance['allowance_id']}").json()["code"] == "not_found"


@pytest.mark.parametrize("change", [
    {"per_payment": "100", "per_month": "50"},   # a month below one payment
    {"per_payment": "0", "per_month": "50"},
    {"days": 367},
    {"payee_host": "tesco"},
])
def test_an_allowance_that_makes_no_sense_is_refused(api, change):
    _on(api)
    body = {"payee_host": "tesco.com", "per_payment": "90", "per_month": "360", "days": 90, **change}

    response = api.send("POST", "/allowances", body)

    assert response.status_code in {400, 422} and api.get()["allowances"] == []


def test_an_allowances_use_this_month_counts_what_it_paid(api):
    _on(api)
    allowance = store.add_allowance(Allowance(payee_host="tesco.com", per_payment=Money.parse("90", "GBP"),
                                              per_month=Money.parse("360", "GBP"), ends_at=4_102_444_800.0))
    paid = store.quote(Payment(payee=Payee("tesco.com"), total=Money.parse("71.85", "GBP"), way="website",
                               origin="workflow", allowance_id=allowance.id))
    store.advance(paid.id, ["quoted"], "paid", reason="Allowance", reference="A-1")

    view = api.get()

    assert view["allowances"][0]["used_this_month"] == "£71.85" and view["spent_this_month"] == "£71.85"
    assert view["recent"][0]["reference"] == "A-1" and view["recent"][0]["total"] == "£71.85"


def test_link_shows_where_to_get_it_and_that_it_is_test_mode(api, tmp_path, monkeypatch):
    missing = api.get()["link"]
    assert missing["state"] == "missing" and missing["install"] == "npm install -g @stripe/link-cli"
    assert "test mode" in missing["test_mode"] and "no real money moves" in missing["test_mode"]

    link_cli.install(tmp_path / "bin", monkeypatch, authenticated=False)
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: str(tmp_path / "bin" / (
        "link-cli.cmd" if os.name == "nt" else "link-cli")))
    assert api.get()["link"]["state"] == "signed_out"

    started = api.send("POST", "/link/sign-in").json()
    assert started == {"url": "https://link.example/device", "phrase": "brave-otter-42", "problem": ""}


def test_link_sign_in_without_link_cli_says_how_to_get_it(api):
    started = api.send("POST", "/link/sign-in").json()

    assert started["url"] == "" and started["problem"].startswith("Link isn't set up on this computer.")


def test_turning_link_on_and_the_limit_down_are_saved(api):
    _on(api)

    view = api.send("PUT", "/settings", {"link": True, "monthly_limit": "50.5"}).json()

    assert view["link_on"] is True and view["monthly_limit"] == "50.5"
    assert payments.settings().monthly_limit == Decimal("50.5")


@pytest.mark.parametrize("preview", [True, False])
def test_the_app_lists_payments_only_in_a_build_with_the_preview(data, monkeypatch, preview):
    if not preview:
        monkeypatch.delenv(payments.PREVIEW_ENV)
    client, _service, _active = client_app()
    with client:
        handshake, _headers = bootstrap(client)

    assert ("payments" in handshake["application_capabilities"]) is preview


def test_the_history_says_link_s_reasons_to_the_person(api):
    from row_bot.payments.providers.link import NOT_IN_TIME

    _on(api)
    payment = store.quote(Payment(payee=Payee("shop.example"), total=Money.parse("12.00", "GBP"), way="link",
                                  origin="person"))
    store.advance(payment.id, ["quoted"], "cancelled", reason=NOT_IN_TIME)

    assert api.get()["recent"][0]["reason"] == "You didn't approve it in Link in time."


def test_this_month_says_how_much_of_it_isnt_confirmed(api):
    _on(api)
    for total, status in (("71.85", "paid"), ("24.50", "unsure")):
        payment = store.quote(Payment(payee=Payee("shop.example"), total=Money.parse(total, "GBP"), way="website",
                                      origin="person"))
        store.advance(payment.id, ["quoted"], status)

    view = api.get()

    # It may have gone through, so it counts against the limit, and the page says so.
    assert (view["spent_this_month"], view["unconfirmed_this_month"]) == ("£96.35", "£24.50")
