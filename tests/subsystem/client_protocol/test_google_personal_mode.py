"""Google set up with a Personal mode client (G1): the Client ID and secret Google's Quick setup shows are pasted,
the sign-in on this computer is Row-Bot's own loopback with PKCE, a grant Google let the person narrow keeps what
was allowed, and when Google says a sign-in ends (a client still in Testing) Row-Bot keeps that and says so.
Google's token endpoint and the browser are fakes on loopback."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

from row_bot import account_tokens, google_mcp
from row_bot.application import client_account_oauth as owner
from row_bot.application.client_platform import ClientPlatformError
from tests.subsystem.client_protocol.test_account_oauth_api import (
    _CLIENT, _GOOGLE_CALLBACK, _ORIGIN, ImmediateThread, _command, _google_ready, _no_files, _phone, _provider,
    _query, _start, _web_client_ready, keychain,  # noqa: F401 -- the keychain fixture
)
from tests.subsystem.client_protocol.test_protocol_security import bootstrap, client_app

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

GMAIL, CALENDAR, DRIVE, TASKS = (" ".join(google_mcp.PRODUCTS[key].scopes)
                                 for key in ("gmail", "calendar", "google_drive", "google_tasks"))
PASTED = {"client_id": "123456789012-abcdefghijklmnop0123456789.apps.googleusercontent.com",
          "client_secret": "GOCSPX-fixture_Secret-0123"}
WEEK = 604799  # What Google says of a refresh token from a client in Testing.


@pytest.fixture(autouse=True)
def _no_waiting_sign_ins():
    yield
    with owner._LOCK:
        owner._JOBS.clear()
        owner._ACTIVE.clear()


def _grant(scope: str, **extra):
    import httpx

    return lambda request: httpx.Response(200, json={
        "access_token": "fixture-access", "refresh_token": "fixture-refresh", "expires_in": 3599,
        "scope": scope, "token_type": "Bearer", **extra})


def _browser(pages: list[str], *, forged_first: bool = False):
    """This computer's browser: Google's page sends it back to Row-Bot's loopback with the page's own state (after a
    forged one, when asked). Its address could as well be pasted from a phone's browser: it is one plain GET."""
    import httpx

    def open_(url: str) -> None:
        pages.append(url)
        page = _query(url)

        def back() -> None:
            if forged_first:
                pages.append(httpx.get(page["redirect_uri"], params={"state": "w" * 43, "code": "forged"},
                                       timeout=10).text)
            httpx.get(page["redirect_uri"], params={"state": page["state"], "code": "fixture-code",
                                                    "scope": page["scope"]}, timeout=10)
        threading.Thread(target=back, daemon=True).start()
    return open_


def _sign_in_here(monkeypatch, respond, *, forged_first=False, products=()):
    pages: list[str] = []
    seen = _provider(monkeypatch, respond)
    monkeypatch.setattr(owner, "Thread", ImmediateThread)
    monkeypatch.setattr(owner, "_open_browser", _browser(pages, forged_first=forged_first))
    snapshot = owner.read_account_auth(account="google")
    started = owner.execute_account_auth(**_command(snapshot, "start"), products=products)
    finished = owner.read_account_auth_receipt(owner_id="local", command_id=started["command_id"])
    return finished, pages, seen


def test_a_pasted_quick_setup_client_is_kept_as_the_desktop_app_client_it_is(tmp_path, monkeypatch, keychain):
    profile = tmp_path / "profile"
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(profile))
    before = owner.read_account_auth(account="google")
    saved = owner.execute_account_auth(**_command(before, "import_credentials", credentials_json=json.dumps(PASTED)))
    client = account_tokens.read("google_client")["installed"]
    assert saved["phase"] == "completed" and saved["snapshot"]["configured"] is True
    assert (client["client_id"], client["client_secret"]) == (PASTED["client_id"], PASTED["client_secret"])
    assert (client["auth_uri"], client["token_uri"]) == (owner.GOOGLE_AUTH_URI, owner.GOOGLE_TOKEN_URI)
    assert saved["snapshot"]["sign_in"] == "this_computer"
    assert PASTED["client_secret"] not in json.dumps(saved) and _no_files(profile)


@pytest.mark.parametrize("origins", [(), (_ORIGIN,)])
def test_a_client_pasted_on_another_device_is_the_desktop_app_client_it_is(tmp_path, monkeypatch, keychain, origins):
    """Quick setup's Desktop app client, pasted on a phone with or without a public address, signs in from there
    by pasting back the address the browser ends on (EC-G3): one guide everywhere."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "profile"))
    phone = owner.Device(on_this_computer=False, public_origins=origins)
    before = owner.read_account_auth(account="google", device=phone)
    owner.execute_account_auth(**_command(before, "import_credentials", credentials_json=json.dumps(PASTED)),
                               device=phone)
    assert account_tokens.read("google_client")["installed"]["client_id"] == PASTED["client_id"]
    assert owner.read_account_auth(account="google", device=phone)["sign_in"] == "paste"


@pytest.mark.parametrize(("given", "device", "code"), [
    ({**PASTED, "client_id": "fixture-client"}, owner.Device(), "account_credentials_invalid"),
    ({**PASTED, "client_id": PASTED["client_id"] + ".evil.test"}, owner.Device(), "account_credentials_invalid"),
    ({**PASTED, "client_secret": "has spaces in it"}, owner.Device(), "account_credentials_invalid"),
    ({**PASTED, "client_secret": ""}, owner.Device(), "account_credentials_invalid"),
    ({**PASTED, "redirect_uris": ["https://evil.test"]}, owner.Device(), "account_credentials_invalid"),
])
def test_a_pasted_client_google_could_not_have_issued_is_refused_and_nothing_changes(
        tmp_path, monkeypatch, keychain, given, device, code):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "profile"))
    account_tokens.write("google_client", _CLIENT)
    before = owner.read_account_auth(account="google", device=device)
    with pytest.raises(ClientPlatformError, match=code):
        owner.execute_account_auth(**_command(before, "import_credentials", credentials_json=json.dumps(given)),
                                   device=device)
    assert account_tokens.read("google_client") == _CLIENT


def test_signing_in_here_uses_pkce_and_a_loopback_address_that_takes_only_its_own_state(
        tmp_path, monkeypatch, keychain):
    profile = _google_ready(tmp_path, monkeypatch)
    finished, pages, seen = _sign_in_here(monkeypatch, _grant(f"{GMAIL} {CALENDAR}"), forged_first=True)
    page, refused = _query(pages[0]), pages[1]
    assert pages[0].startswith("https://accounts.google.com/o/oauth2/auth?")
    assert page["redirect_uri"].startswith("http://127.0.0.1:") and page["code_challenge_method"] == "S256"
    assert (page["client_id"], page["access_type"], page["prompt"]) == ("fixture-client", "offline", "consent")
    assert "isn't Row-Bot's current sign-in" in refused  # A forged state neither finishes nor spends the real one.
    [exchange] = seen
    form = _query("?" + exchange.content.decode())
    assert (form["code"], form["redirect_uri"], form["client_secret"]) == (
        "fixture-code", page["redirect_uri"], "fixture-secret")
    assert finished["phase"] == "completed" and finished["snapshot"]["state"] == "connected"
    saved = account_tokens.read("google")
    assert (saved["refresh_token"], saved["client_id"]) == ("fixture-refresh", "fixture-client")
    assert finished["snapshot"]["sign_in_ends_at"] is None  # Google said nothing about when it ends.
    assert _no_files(profile) and "fixture-refresh" not in json.dumps(finished)


def test_a_grant_google_let_the_person_narrow_keeps_what_was_allowed_and_turns_on_only_that(
        tmp_path, monkeypatch, keychain):
    _google_ready(tmp_path, monkeypatch)
    from row_bot.tools import registry
    registry.set_enabled("gmail", False)
    registry.set_enabled("calendar", False)
    finished, _, _ = _sign_in_here(monkeypatch, _grant(GMAIL))
    assert finished["phase"] == "completed"
    assert account_tokens.google_granted() == {"gmail"}
    assert (registry.is_enabled("gmail"), registry.is_enabled("calendar")) == (True, False)
    local, _, _ = client_app()
    with local:
        _, headers = bootstrap(local)
        accounts = local.get("/api/v1/settings/snapshot", headers=headers).json()["accounts"]
    assert accounts["gmail"]["authentication_state"] == "connected"
    assert accounts["calendar"]["authentication_state"] == "not_authenticated"  # Its "Turn on".
    assert accounts["gmail"]["server_off"] is False
    monkeypatch.setattr(google_mcp, "_OFF", {"gmail"})  # Google said Gmail's server is off in the project.
    with local:
        _, headers = bootstrap(local)
        accounts = local.get("/api/v1/settings/snapshot", headers=headers).json()["accounts"]
    assert (accounts["gmail"]["server_off"], accounts["calendar"]["server_off"]) == (True, False)


def test_one_sign_in_asks_for_the_products_chosen_and_adding_one_keeps_the_rest_as_they_were(
        tmp_path, monkeypatch, keychain):
    """G2: Drive and Tasks join through the same sign-in. Signing in again for one more asks for all of them (a
    desktop client has no incremental consent), turns on only the new one, and leaves the others as set."""
    _google_ready(tmp_path, monkeypatch)
    from row_bot.tools import registry
    for product in google_mcp.PRODUCTS:
        registry.set_enabled(product, False)
    finished, pages, _ = _sign_in_here(monkeypatch, _grant(f"{GMAIL} {DRIVE}"), products=["google_drive", "gmail"])
    assert _query(pages[0])["scope"] == f"openid email {GMAIL} {DRIVE}"
    assert finished["snapshot"]["products"] == ["gmail", "google_drive"]
    assert {product for product in google_mcp.PRODUCTS if registry.is_enabled(product)} == {"gmail", "google_drive"}

    registry.set_enabled("gmail", False)  # The person turned Gmail off.
    again, pages, _ = _sign_in_here(monkeypatch, _grant(f"{GMAIL} {DRIVE} {TASKS}"),
                                    products=["gmail", "google_drive", "google_tasks"])
    assert _query(pages[0])["scope"] == f"openid email {GMAIL} {DRIVE} {TASKS}"
    assert again["snapshot"]["products"] == ["gmail", "google_drive", "google_tasks"]
    assert {product for product in google_mcp.PRODUCTS if registry.is_enabled(product)} == {
        "google_drive", "google_tasks"}


def test_products_are_only_for_googles_sign_in(tmp_path, monkeypatch, keychain):
    _google_ready(tmp_path, monkeypatch)
    snapshot = owner.read_account_auth(account="google")
    with pytest.raises(ClientPlatformError, match="invalid_account_command"):
        owner.execute_account_auth(**_command(snapshot, "check"), products=["gmail"])


def test_a_grant_with_neither_gmail_nor_calendar_saves_nothing(tmp_path, monkeypatch, keychain):
    _google_ready(tmp_path, monkeypatch, token={"token": "original"})
    finished, _, _ = _sign_in_here(monkeypatch, _grant("openid"))
    assert finished["phase"] == "failed"
    assert account_tokens.read("google") == {"token": "original"}


def test_a_phone_keeps_a_narrowed_grant_through_the_public_address(tmp_path, monkeypatch, keychain):
    _web_client_ready(tmp_path, monkeypatch, token={"token": "original"})
    _provider(monkeypatch, _grant(CALENDAR))
    phone, browser, _ = _phone()
    with phone, browser:
        _, headers = bootstrap(phone)
        receipt = _start(phone, headers, phone.get("/api/v1/accounts/google/auth", headers=headers).json()).json()
        state = _query(receipt["authorization_url"])["state"]
        browser.get("/api/v1/accounts/google/auth/callback", params={"state": state, "code": "fixture-code"})
        finished = phone.get(f"/api/v1/accounts/google/auth/commands/{receipt['command_id']}", headers=headers).json()
    assert finished["phase"] == "completed"
    assert account_tokens.google_granted() == {"calendar"}


def test_when_google_says_a_testing_sign_in_ends_row_bot_keeps_it_through_a_refresh(tmp_path, monkeypatch, keychain):
    _google_ready(tmp_path, monkeypatch)
    finished, _, _ = _sign_in_here(monkeypatch, _grant(f"{GMAIL} {CALENDAR}", refresh_token_expires_in=WEEK))
    ends = datetime.fromisoformat(finished["snapshot"]["sign_in_ends_at"].replace("Z", "+00:00"))
    assert timedelta(days=6, hours=23) < ends - datetime.now(timezone.utc) <= timedelta(days=7)
    # The access token runs out and is refreshed: the refresh token still ends when Google said.
    from google.oauth2.credentials import Credentials

    saved = account_tokens.read("google")
    account_tokens.write("google", {**saved, "expiry": "2020-01-01T00:00:00Z"})

    def refresh(self, request):
        self.token, self.expiry = "fixture-refreshed", datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
    monkeypatch.setattr(Credentials, "refresh", refresh)
    account_tokens.google_credentials()
    assert account_tokens.read("google")["token"] == "fixture-refreshed"
    assert owner.read_account_auth(account="google")["sign_in_ends_at"] == finished["snapshot"]["sign_in_ends_at"]


def test_a_testing_sign_in_past_the_end_google_gave_needs_signing_in_again(tmp_path, monkeypatch, keychain):
    """Its refresh token is still saved, but Google has ended it: Row-Bot says so without asking Google."""
    _google_ready(tmp_path, monkeypatch)
    _sign_in_here(monkeypatch, _grant(f"{GMAIL} {CALENDAR}", refresh_token_expires_in=WEEK))
    assert account_tokens.state("google") == "connected"
    saved = account_tokens.read("google")
    account_tokens.write("google", {**saved, account_tokens.GOOGLE_ENDS: "2020-01-01T00:00:00Z"})
    assert account_tokens.state("google") == "expired"
    assert owner.read_account_auth(account="google")["state"] == "expired"
