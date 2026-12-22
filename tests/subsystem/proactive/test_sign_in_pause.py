"""Connection health that doesn't nag (H1): a sign-in that stopped working pauses the watchers that read it
until the person signs in again, and becomes one Needs you moment per account. Google and Microsoft are
fakes: no request leaves the machine."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from row_bot import account_tokens, microsoft_account
from row_bot.proactive import sources
from row_bot.proactive.changes import SignInWatcher
from row_bot.proactive.follow_ups import MailWatcher
from row_bot.proactive.meetings import CalendarWatcher
from tests.subsystem.proactive.conftest import at

MONDAY_NOON = at("2026-11-16 12:00")


@pytest.fixture
def google(monkeypatch):
    """A saved Google sign-in, with Google's own check answering as told and counted."""
    saved = {"text": '{"token": "sign-in-1"}'}
    answers = {"verdict": "valid", "calls": 0}
    monkeypatch.setattr(sources, "_tool_ready", lambda _name: True)
    monkeypatch.setattr(
        account_tokens,
        "_text",
        lambda name: saved["text"] if name == "google" else None,
    )
    monkeypatch.setattr(account_tokens, "_CHECKS", {})

    def check_google(slot="google"):
        answers["calls"] += 1
        account_tokens.record_check("google", answers["verdict"])
        return answers["verdict"], ""

    monkeypatch.setattr(account_tokens, "check_google", check_google)
    return saved, answers


def test_a_google_sign_in_google_refuses_pauses_mail_and_calendar_until_signed_in_again(
    google,
):
    saved, answers = google
    mail, calendar = (
        MailWatcher([sources.GmailSource()]),
        CalendarWatcher([sources.GoogleCalendarSource()]),
    )
    assert mail.available() and calendar.available()

    answers["verdict"] = "expired"  # Google refused to renew it.
    assert not mail.available() and not calendar.available()
    calls = answers["calls"]
    for _ in range(4):  # Paused passes ask Google nothing more.
        assert not mail.available() and not calendar.available()
    assert answers["calls"] == calls

    saved["text"], answers["verdict"] = (
        '{"token": "sign-in-2"}',
        "valid",
    )  # The person signs in again.
    assert mail.available() and calendar.available()


def test_a_google_check_that_cant_reach_google_doesnt_pause_anything(google):
    _saved, answers = google
    answers["verdict"] = "error"
    assert (
        sources.GmailSource().available() and sources.GoogleCalendarSource().available()
    )


@pytest.mark.parametrize(
    "failure",
    [
        microsoft_account.SignInError("revoked"),
        microsoft_account.GraphError(
            401, "InvalidAuthenticationToken", "Sign in again"
        ),
    ],
)
def test_a_microsoft_sign_in_graph_refuses_is_remembered_so_outlook_pauses(
    monkeypatch, failure
):
    monkeypatch.setattr(
        account_tokens,
        "_text",
        lambda name: "ms-sign-in" if name == "microsoft" else None,
    )
    monkeypatch.setattr(account_tokens, "_CHECKS", {})

    def graph(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr(microsoft_account, "graph", graph)
    with pytest.raises(type(failure)):
        sources._graph("/me/messages", {})
    assert account_tokens.lapsed("microsoft")


def test_microsoft_not_answering_is_not_a_lapsed_sign_in(monkeypatch):
    monkeypatch.setattr(
        account_tokens,
        "_text",
        lambda name: "ms-sign-in" if name == "microsoft" else None,
    )
    monkeypatch.setattr(account_tokens, "_CHECKS", {})

    def graph(*_args, **_kwargs):
        raise microsoft_account.GraphError(
            503, "ServiceUnavailable", "Microsoft is busy"
        )

    monkeypatch.setattr(microsoft_account, "graph", graph)
    with pytest.raises(microsoft_account.GraphError):
        sources._graph("/me/messages", {})
    assert not account_tokens.lapsed("microsoft")


def _monitor(statuses: dict[str, str]):
    """Monitor's kept checks as the sign-in watcher reads them, each with the fix Monitor gives it."""
    from row_bot.application.client_diagnosis import fix_for_check

    def checks():
        found = []
        for check_id, (name, status) in statuses.items():
            entry = {"name": name, "status": status, "detail": "Token expired"}
            found.append({"id": check_id, **entry, "fix": fix_for_check(check_id, entry)})
        return found

    return SimpleNamespace(checks=checks)


def test_an_expired_account_sign_in_is_its_needs_you_item_and_not_a_moment(
    monkeypatch, proactive
):
    import json

    import row_bot.integrations.facts  # noqa: F401  (Needs you reads the apps it has loaded)
    from row_bot.application import client_monitor
    from row_bot.integrations import builtin

    # Google's access ran out and there is nothing to renew it.
    expired = json.dumps(
        {
            "token": "fixture-access",
            "client_id": "fixture-client",
            "scopes": list(account_tokens.GOOGLE_SCOPES),
            "expiry": "2026-11-01T00:00:00+00:00",
        }
    )
    client = json.dumps(
        {
            "installed": {
                "client_id": "123456789012-fixture.apps.googleusercontent.com",
                "client_secret": "fixture-not-a-secret",
            }
        }
    )
    saved = {"google": expired, "google_client": client}
    monkeypatch.setattr(account_tokens, "_text", saved.get)
    monkeypatch.setattr(account_tokens, "_CHECKS", {})
    monkeypatch.setattr(builtin, "_tool_on", lambda tool: tool in {"gmail", "calendar"})

    builtin.rows()  # The apps' snapshot, as the running app keeps it.
    problems = client_monitor.read_attention(include_update=False)["problems"]
    assert [problem["title"] for problem in problems].count("Sign in to Google") == 1

    statuses = {
        "gmail-oauth": ("Gmail OAuth", "ok"),
        "calendar-oauth": ("Calendar OAuth", "ok"),
    }
    watcher = SignInWatcher(_monitor(statuses))
    found, cursor = watcher.scan({}, MONDAY_NOON)
    statuses.update(
        {
            "gmail-oauth": ("Gmail OAuth", "error"),
            "calendar-oauth": ("Calendar OAuth", "error"),
        }
    )
    found, cursor = watcher.scan(cursor, MONDAY_NOON + 900)
    assert found == []  # Needs you already says it, once.
