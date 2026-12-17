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
    saved = {"text": "sign-in-1"}
    answers = {"verdict": "valid", "calls": 0}
    monkeypatch.setattr(sources, "_tool_ready", lambda _name: True)
    monkeypatch.setattr(
        account_tokens,
        "_text",
        lambda name: saved["text"] if name == "google" else None,
    )
    monkeypatch.setattr(account_tokens, "_CHECKS", {})

    def check_google():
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
        "sign-in-2",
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


def _checks(status: dict[str, str]):
    google = {"kind": "reconnect_account", "target": "google", "name": "Google"}
    return lambda: [
        {
            "id": "gmail-oauth",
            "name": "Gmail OAuth",
            "status": status["gmail"],
            "detail": "Token expired",
            "fix": google,
        },
        {
            "id": "calendar-oauth",
            "name": "Calendar OAuth",
            "status": status["calendar"],
            "detail": "Token expired",
            "fix": google,
        },
    ]


def test_an_expired_google_sign_in_is_one_needs_you_moment_not_one_per_app(proactive):
    status = {"gmail": "ok", "calendar": "ok"}
    watcher = SignInWatcher(SimpleNamespace(checks=_checks(status)))
    found, cursor = watcher.scan({}, MONDAY_NOON)
    assert found == []

    status.update(gmail="warn", calendar="warn")  # Monitor: "Token expired".
    found, cursor = watcher.scan(cursor, MONDAY_NOON + 900)
    assert [candidate.title for candidate in found] == [
        "Google needs you to sign in again"
    ]
    assert (
        watcher.recheck({"evidence": [found[0].evidence[0].view()]}, MONDAY_NOON + 900)
        is True
    )

    status["calendar"] = "error"  # Still broken, now refused: not news.
    found, cursor = watcher.scan(cursor, MONDAY_NOON + 1800)
    assert found == []

    status.update(gmail="ok", calendar="ok")  # Signed in again: the moment is stale.
    assert (
        watcher.recheck(
            {"evidence": [{"id": "gmail-oauth"}, {"id": "calendar-oauth"}]},
            MONDAY_NOON + 2700,
        )
        is False
    )
