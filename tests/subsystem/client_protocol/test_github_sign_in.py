"""Sign in with GitHub (GH1): Row-Bot's own GitHub OAuth app and GitHub's device flow. The person enters a code on
GitHub's page; the token GitHub issues is kept in the keychain, never in a result or a log, and is the GitHub
token Row-Bot uses until it is removed. GitHub is a fake: nothing reaches github.com."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
import pytest

from row_bot import account_tokens, api_keys, github_account, github_sign_in, secret_store
from row_bot.application import client_account_oauth as owner
from row_bot.application.client_account_oauth import Device
from row_bot.application.client_accounts import read_github_access
from row_bot.application.client_platform import ClientPlatformError
from tests.subsystem.plugins.conftest import MemoryKeyring

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]
CLIENT_ID = "Ov23liFakeRowBotApp1"
TOKEN = "gho_fake_signed_in_token_0001"
DEVICE_CODE = "device-code-github-1"
PHONE = Device(on_this_computer=False)


@dataclass
class FakeGitHub:
    """GitHub's device flow and /user. ``pending``: how many polls wait before the person allows it."""

    pending: int = 1
    device_error: str = ""
    start_error: str = ""
    slow_down: int = 0
    seen: list[tuple[str, str, dict]] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        self.seen.append((request.method, str(request.url), form))
        if str(request.url) == github_sign_in.DEVICE_URL:
            if self.start_error:
                return httpx.Response(200, json={"error": self.start_error})
            return httpx.Response(200, json={
                "device_code": DEVICE_CODE, "user_code": "WDJB-MJHT", "verification_uri": "https://github.com/login/device",
                "expires_in": 900, "interval": 5})
        if str(request.url) == github_sign_in.TOKEN_URL:
            if self.slow_down:
                self.slow_down -= 1
                return httpx.Response(200, json={"error": "slow_down", "interval": 10})
            if self.device_error:
                return httpx.Response(200, json={"error": self.device_error})
            if self.pending:
                self.pending -= 1
                return httpx.Response(200, json={"error": "authorization_pending"})
            return httpx.Response(200, json={"access_token": TOKEN, "token_type": "bearer", "scope": "repo,read:org"})
        if str(request.url) == github_sign_in.USER_URL:
            if request.headers.get("authorization") != f"Bearer {TOKEN}":
                return httpx.Response(401, json={"message": "Bad credentials"})
            return httpx.Response(200, json={"login": "octocat", "name": "The Octocat"})
        return httpx.Response(404)

    def asked(self, url: str) -> list[dict]:
        return [form for _method, seen_url, form in self.seen if seen_url == url]


@pytest.fixture
def github(tmp_path, monkeypatch):
    """An isolated profile and keychain, no GitHub token from the environment, and GitHub faked."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "profile"))
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    secret_store._set_backend_for_tests(MemoryKeyring())
    monkeypatch.setattr(owner, "_pause", lambda job, seconds: None)
    monkeypatch.setattr(github_sign_in, "ROW_BOT_CLIENT_ID", CLIENT_ID)
    monkeypatch.setattr(github_account, "_github_cli_token", lambda timeout=6: "")
    fake = FakeGitHub()
    monkeypatch.setattr(github_sign_in, "_http", lambda: httpx.Client(transport=httpx.MockTransport(fake.handle)))
    github_account.clear_github_caches()
    try:
        yield fake
    finally:
        with owner._LOCK:
            owner._JOBS.clear()
            owner._ACTIVE.clear()
        github_account.clear_github_caches()
        secret_store._set_backend_for_tests(None)


def _queued(into):
    class Queued:
        def __init__(self, *, target, args, **_kwargs):
            into.append((target, args))

        def start(self):
            return None
    return Queued


def _send(action, device=Device(), **extra):
    snapshot = owner.read_account_auth(account="github", device=device)
    return owner.execute_account_auth(owner_id="local", command_id=str(uuid4()), account="github",
                                      expected_revision=snapshot["revision"], action=action, device=device, **extra)


def _start(monkeypatch, device=Device()):
    queued = []
    monkeypatch.setattr(owner, "Thread", _queued(queued))
    waiting = _send("start", device=device)
    target, args = queued[0]
    target(*args)
    return waiting, owner.read_account_auth_receipt(owner_id="local", command_id=waiting["command_id"])


@pytest.mark.parametrize("device", [Device(), PHONE], ids=["this computer", "another device"])
def test_signing_in_shows_githubs_code_and_keeps_the_token_in_the_keychain(github, monkeypatch, caplog, device):
    caplog.set_level(logging.DEBUG)
    snapshot = owner.read_account_auth(account="github", device=device)
    assert (snapshot["configured"], snapshot["app"], snapshot["sign_in"]) == (True, "row_bot", "device")
    assert snapshot["state"] == "not_authenticated" and snapshot["address"] is None
    waiting, done = _start(monkeypatch, device)
    assert waiting["phase"] == "running" and "GitHub's page" in waiting["message"]
    assert waiting["device_code"] == {"user_code": "WDJB-MJHT", "verification_uri": "https://github.com/login/device",
                                      "verification_uri_complete": ""}
    (asked,) = github.asked(github_sign_in.DEVICE_URL)
    assert asked == {"client_id": CLIENT_ID, "scope": "repo read:org"}  # A public client: no secret.
    assert [form["grant_type"] for form in github.asked(github_sign_in.TOKEN_URL)] == [github_sign_in.DEVICE_GRANT] * 2
    assert done["phase"] == "completed" and done["message"] == "Signed in to GitHub as octocat."
    assert done["snapshot"]["state"] == "connected" and done["snapshot"]["address"] == "octocat"
    saved = account_tokens.read("github")
    assert (saved["token"], saved["login"], saved["client_id"]) == (TOKEN, "octocat", CLIENT_ID)
    shared = github_account.shared_github_status()  # Connected at once: GitHub has just said who it is.
    assert (shared.state, shared.source, shared.user) == ("connected", "github_sign_in", "octocat")
    shown = json.dumps([waiting, done, owner.read_account_auth(account="github")]) + caplog.text
    assert TOKEN not in shown and DEVICE_CODE not in shown


def test_the_signed_in_token_is_the_one_row_bot_uses_and_removing_it_gives_back_the_saved_one(github, monkeypatch):
    api_keys.set_key("GITHUB_TOKEN", "ghp_pasted_token_0002")
    assert github_account.resolve_github_token(include_cli=False).source == "keyring"
    _start(monkeypatch)
    used = github_account.resolve_github_token(include_cli=False)
    assert (used.value, used.source) == (TOKEN, "github_sign_in")
    assert github_account.github_api_headers(include_cli=False)["Authorization"] == f"Bearer {TOKEN}"
    access = read_github_access(owner_id="local")
    assert access["credential_source"] == "github_sign_in" and TOKEN not in json.dumps(access)

    removed = _send("disconnect", confirmed=True)
    assert removed["phase"] == "completed" and account_tokens.read("github") is None
    assert owner.read_account_auth(account="github")["state"] == "not_authenticated"
    assert github_account.resolve_github_token(include_cli=False).source == "keyring"


def test_a_token_from_the_environment_still_comes_first(github, monkeypatch):
    _start(monkeypatch)
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_from_environment_03")
    github_account.clear_github_caches()
    assert github_account.resolve_github_token(include_cli=False).source == "environment"


@pytest.mark.parametrize(("error", "says"), [
    ("access_denied", "GitHub didn't allow the sign-in."),
    ("expired_token", "The code ran out before it was used."),
])
def test_a_declined_or_expired_code_says_so_and_keeps_the_sign_in_there_was(github, monkeypatch, error, says):
    account_tokens.write("github", {"token": "gho_kept", "client_id": CLIENT_ID, "login": "octocat"})
    github.device_error = error
    _waiting, failed = _start(monkeypatch)
    assert failed["phase"] == "failed" and failed["message"].startswith(says)
    assert account_tokens.read("github")["token"] == "gho_kept"


def test_github_asking_to_slow_down_is_honoured(github, monkeypatch):
    waits = []
    monkeypatch.setattr(owner, "_pause", lambda job, seconds: waits.append(seconds))
    github.slow_down, github.pending = 1, 0
    _waiting, done = _start(monkeypatch)
    assert done["phase"] == "completed"
    assert waits[-1] == 10  # GitHub's interval of 5 seconds, plus 5 after it asked to slow down.


def test_stopping_a_code_sign_in_saves_nothing(github, monkeypatch):
    queued = []
    monkeypatch.setattr(owner, "Thread", _queued(queued))
    waiting = _send("start")
    assert owner.cancel_account_auth(owner_id="local", command_id=waiting["command_id"])["phase"] == "cancelled"
    github.pending = 0
    queued[0][0](*queued[0][1])
    assert account_tokens.read("github") is None and github.asked(github_sign_in.TOKEN_URL) == []


def test_until_row_bots_github_app_is_registered_there_is_no_sign_in_with_github(github, monkeypatch):
    monkeypatch.setattr(github_sign_in, "ROW_BOT_CLIENT_ID", "")
    snapshot = owner.read_account_auth(account="github")
    assert (snapshot["configured"], snapshot["app"], snapshot["state"]) == (False, None, "not_authenticated")
    with pytest.raises(ClientPlatformError):
        _send("start")
    assert github.seen == []


def test_a_sign_in_made_with_another_app_is_not_used(github, monkeypatch):
    account_tokens.write("github", {"token": "gho_other_app", "client_id": "Ov23liAnotherApp0000", "login": "octocat"})
    assert owner.read_account_auth(account="github")["state"] == "invalid"
    assert github_account.resolve_github_token(include_cli=False).source == ""


def test_github_out_of_reach_is_no_code_said_as_such_and_starts_nothing(github, monkeypatch):
    """Offline, Sign in with GitHub answers "no code", never an internal error, and leaves no sign-in half started."""
    def unreachable(request):
        raise httpx.ConnectError("refused", request=request)

    monkeypatch.setattr(github_sign_in, "_http", lambda: httpx.Client(transport=httpx.MockTransport(unreachable)))
    with pytest.raises(ClientPlatformError) as raised:
        _send("start")
    assert raised.value.code == "account_device_code_unavailable"
    assert not owner._JOBS and not owner._ACTIVE


def test_github_refusing_row_bots_app_says_what_else_works(github, monkeypatch):
    github.start_error = "device_flow_disabled"
    with pytest.raises(ClientPlatformError) as raised:
        _send("start")
    assert raised.value.code == "account_device_code_unavailable"
    github.start_error, github.device_error = "", "incorrect_client_credentials"
    _waiting, failed = _start(monkeypatch)
    assert "token or the GitHub CLI" in failed["message"]


@pytest.mark.parametrize(("checked", "phase"), [
    (github_account.GitHubAccountStatus(connected=True, source="github_sign_in", state="connected"), "completed"),
    (github_account.GitHubAccountStatus(connected=False, source="github_sign_in", state="invalid_token"), "failed"),
])
def test_check_asks_github_about_the_signed_in_token(github, monkeypatch, checked, phase):
    _start(monkeypatch)
    monkeypatch.setattr(github_account, "check_github_access", lambda timeout=10: checked)
    assert _send("check")["phase"] == phase
    assert owner.read_account_auth(account="github")["state"] == ("connected" if phase == "completed" else "invalid")
