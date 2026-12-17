"""Slack set up from Row-Bot's manifest (S1): saving the bot token asks Slack's ``auth.test`` once, on Save only,
and the field says what it reaches; a token Slack refuses, or one of the wrong kind, is never saved. Slack is a
fake: no request leaves the machine."""

from __future__ import annotations

import asyncio
import json

import pytest

from row_bot.channels.slack import SlackChannel
from row_bot.providers.transports import cancellable_http
from tests.subsystem.channels.test_client_channel_controls import (
    AuthOwner,
    ConfigOwner,
    RegistryOwner,
    SecretOwner,
    command,
    execute,
    snapshot,
)

pytestmark = pytest.mark.subsystem
BOT_TOKEN = "xoxb-fixture-bot-token"


class FakeSlack:
    """Slack's Web API on no network: answers ``auth.test`` as told, and records each call."""

    def __init__(self, answer: dict | Exception) -> None:
        self.answer = answer
        self.calls: list[tuple[str, dict]] = []

    def client(self, **_kwargs):
        fake = self

        class Response:
            def json(self):
                return fake.answer

        class Client:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def post(self, url, headers=None, **_kwargs):
                fake.calls.append((url, dict(headers or {})))
                if isinstance(fake.answer, Exception):
                    raise fake.answer
                return Response()

        return Client()


@pytest.fixture
def slack(tmp_path, monkeypatch):
    from row_bot import tasks
    from row_bot.runtime import admissions

    monkeypatch.setattr(tasks, "_DB_PATH", tmp_path / "tasks.db")
    monkeypatch.setattr(tasks, "_SCHEMA_READY_PATH", None)
    admissions.instance_identity()
    secrets = SecretOwner()
    secrets.values.clear()
    owners = {
        "registry_owner": RegistryOwner(SlackChannel()),
        "config_owner": ConfigOwner(),
        "auth_owner": AuthOwner(),
        "secret_owner": secrets,
    }

    def answer(value: dict | Exception) -> FakeSlack:
        fake = FakeSlack(value)
        monkeypatch.setattr(cancellable_http, "cancellable_http_client", fake.client)
        return fake

    return (owners["registry_owner"].channel, owners), answer


def _save(environment, key: str, value: str) -> dict:
    sent, review = command(environment, "configure", field_key=key, value=value)
    return asyncio.run(execute(environment, sent, review))


def _field(environment, key: str) -> dict:
    return next(
        field for field in snapshot(environment)["fields"] if field["key"] == key
    )


def test_a_bot_token_slack_accepts_is_saved_and_says_what_it_reaches(slack):
    environment, answer = slack
    fake = answer(
        {
            "ok": True,
            "user": "row_bot",
            "team": "Acme",
            "team_id": "T1",
            "user_id": "U1",
        }
    )
    assert fake.calls == []  # Reading the channel asks Slack nothing.
    result = _save(environment, "bot_token", BOT_TOKEN)
    assert (result["status"], result["code"]) == ("completed", None)
    assert (
        environment[1]["secret_owner"].values[("slack", "SLACK_BOT_TOKEN")] == BOT_TOKEN
    )
    ((url, headers),) = fake.calls
    assert (
        url == "https://slack.com/api/auth.test"
        and headers["Authorization"] == f"Bearer {BOT_TOKEN}"
    )
    field = _field(environment, "bot_token")
    assert field["checked_as"] == "@row_bot in Acme"
    assert BOT_TOKEN not in json.dumps(result) + json.dumps(snapshot(environment))
    # Read again later: still no call.
    snapshot(environment)
    assert len(fake.calls) == 1


def test_a_bot_token_slack_refuses_is_never_saved_and_says_why(slack):
    environment, answer = slack
    answer({"ok": False, "error": "invalid_auth"})
    result = _save(environment, "bot_token", BOT_TOKEN)
    assert (result["status"], result["code"]) == (
        "completed",
        "channel_secret_rejected",
    )
    assert (
        "invalid_auth" in result["detail"] and "OAuth & Permissions" in result["detail"]
    )
    assert environment[1]["secret_owner"].writes == []
    assert _field(environment, "bot_token")["configured"] is False


@pytest.mark.parametrize(
    ("key", "value", "says"),
    [
        ("bot_token", "xapp-1-fixture-app-token", "starts xoxb-"),
        ("app_token", BOT_TOKEN, "starts xapp-"),
    ],
)
def test_a_token_of_the_wrong_kind_is_refused_without_asking_slack(
    slack, key, value, says
):
    environment, answer = slack
    fake = answer({"ok": True, "user": "row_bot", "team": "Acme"})
    result = _save(environment, key, value)
    assert result["code"] == "channel_secret_rejected" and says in result["detail"]
    assert fake.calls == [] and environment[1]["secret_owner"].writes == []


def test_when_slack_cant_be_reached_the_token_is_saved_unchecked(slack):
    environment, answer = slack
    answer(OSError("no route"))
    result = _save(environment, "bot_token", BOT_TOKEN)
    assert (result["status"], result["code"]) == (
        "completed",
        "channel_secret_unchecked",
    )
    assert (
        environment[1]["secret_owner"].values[("slack", "SLACK_BOT_TOKEN")] == BOT_TOKEN
    )
    assert _field(environment, "bot_token")["checked_as"] is None


def test_what_a_token_reached_is_forgotten_with_it(slack):
    environment, answer = slack
    answer({"ok": True, "user": "row_bot", "team": "Acme"})
    _save(environment, "bot_token", BOT_TOKEN)
    sent, review = command(environment, "configure", field_key="bot_token", value=None)
    asyncio.run(execute(environment, sent, review))
    field = _field(environment, "bot_token")
    assert (field["configured"], field["checked_as"]) == (False, None)
    assert (
        environment[1]["config_owner"].values[("slack", "_checked_bot_token")] is None
    )
