"""Telegram set up without guesswork (T1): saving the bot token asks Telegram's ``getMe`` once, on Save only, and
the field names the bot; a token Telegram refuses, or one not shaped like a bot token, is never saved; the user ID
must be a number. Telegram is a fake: no request leaves the machine. Who may talk to the bot is unchanged."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

from row_bot.channels.telegram import TelegramChannel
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
BOT_TOKEN = "123456789:AAFixture-not-a-real-telegram-token_x"


class FakeTelegram:
    """Telegram's Bot API on no network: answers ``getMe`` as told, and records each call."""

    def __init__(self, answer: dict | Exception, status: int = 200) -> None:
        self.answer = answer
        self.status = status
        self.calls: list[str] = []

    def client(self, **_kwargs):
        fake = self

        class Response:
            status_code = fake.status

            def json(self):
                return fake.answer

        class Client:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def get(self, url, **_kwargs):
                fake.calls.append(url)
                if isinstance(fake.answer, Exception):
                    raise fake.answer
                return Response()

        return Client()


@pytest.fixture
def telegram(tmp_path, monkeypatch):
    from row_bot import tasks
    from row_bot.runtime import admissions

    monkeypatch.setattr(tasks, "_DB_PATH", tmp_path / "tasks.db")
    monkeypatch.setattr(tasks, "_SCHEMA_READY_PATH", None)
    admissions.instance_identity()
    secrets = SecretOwner()
    secrets.values.clear()
    owners = {
        "registry_owner": RegistryOwner(TelegramChannel()),
        "config_owner": ConfigOwner(),
        "auth_owner": AuthOwner(),
        "secret_owner": secrets,
    }

    def answer(value: dict | Exception, status: int = 200) -> FakeTelegram:
        fake = FakeTelegram(value, status)
        monkeypatch.setattr(cancellable_http, "cancellable_http_client", fake.client)
        return fake

    return (owners["registry_owner"].channel, owners), answer


def _save(environment, key: str, value: str) -> dict:
    sent, review = command(environment, "configure", channel_id="telegram", field_key=key, value=value)
    return asyncio.run(execute(environment, sent, review))


def _field(environment, key: str) -> dict:
    return next(field for field in snapshot(environment)["fields"] if field["key"] == key)


def test_a_bot_token_telegram_accepts_is_saved_and_names_the_bot(telegram, caplog):
    environment, answer = telegram
    fake = answer({"ok": True, "result": {"id": 123456789, "is_bot": True, "username": "row_bot"}})
    assert fake.calls == []  # Reading the channel asks Telegram nothing.
    caplog.set_level(logging.DEBUG)
    result = _save(environment, "bot_token", BOT_TOKEN)
    assert (result["status"], result["code"]) == ("completed", None)
    assert environment[1]["secret_owner"].values[("telegram", "TELEGRAM_BOT_TOKEN")] == BOT_TOKEN
    assert fake.calls == [f"https://api.telegram.org/bot{BOT_TOKEN}/getMe"]
    assert _field(environment, "bot_token")["checked_as"] == "@row_bot"
    # The token is in getMe's path: it never reaches a receipt, the page or the log.
    assert BOT_TOKEN not in json.dumps(result) + json.dumps(snapshot(environment)) + caplog.text
    snapshot(environment)
    assert len(fake.calls) == 1


@pytest.mark.parametrize("status", [401, 404])
def test_a_bot_token_telegram_refuses_is_never_saved_and_says_what_to_do(telegram, status):
    environment, answer = telegram
    answer({"ok": False, "error_code": status, "description": "Unauthorized"}, status)
    result = _save(environment, "bot_token", BOT_TOKEN)
    assert (result["status"], result["code"]) == ("completed", "channel_secret_rejected")
    assert "didn't accept this bot token" in result["detail"] and "/mybots" in result["detail"]
    assert environment[1]["secret_owner"].writes == []
    assert _field(environment, "bot_token")["configured"] is False


@pytest.mark.parametrize(
    ("key", "value", "says"),
    [
        ("bot_token", "row_bot", "a number, a colon"),
        ("bot_token", "123456789", "a number, a colon"),
        ("user_id", "@siddharth", "is a number"),
        ("user_id", "12 34", "is a number"),
    ],
)
def test_a_value_of_the_wrong_shape_is_refused_without_asking_telegram(telegram, key, value, says):
    environment, answer = telegram
    fake = answer({"ok": True, "result": {"username": "row_bot"}})
    result = _save(environment, key, value)
    assert result["code"] == "channel_secret_rejected" and says in result["detail"]
    assert fake.calls == [] and environment[1]["secret_owner"].writes == []


def test_a_user_id_that_is_a_number_is_saved_without_asking_telegram(telegram):
    environment, answer = telegram
    fake = answer({"ok": True, "result": {"username": "row_bot"}})
    result = _save(environment, "user_id", "123456789")
    assert (result["status"], result["code"]) == ("completed", None)
    assert environment[1]["secret_owner"].values[("telegram", "TELEGRAM_USER_ID")] == "123456789"
    assert fake.calls == []


@pytest.mark.parametrize(
    ("answer_with", "status"),
    [(OSError("no route"), 200), ({"ok": False, "error_code": 429, "description": "Too Many Requests"}, 429)],
)
def test_when_telegram_cant_check_it_the_token_is_saved_unchecked(telegram, answer_with, status):
    environment, answer = telegram
    answer(answer_with, status)
    result = _save(environment, "bot_token", BOT_TOKEN)
    assert (result["status"], result["code"]) == ("completed", "channel_secret_unchecked")
    assert environment[1]["secret_owner"].values[("telegram", "TELEGRAM_BOT_TOKEN")] == BOT_TOKEN
    assert _field(environment, "bot_token")["checked_as"] is None


def test_who_may_talk_to_the_bot_is_still_only_the_saved_user_id(monkeypatch):
    from types import SimpleNamespace

    from row_bot.channels import telegram

    saved = {"TELEGRAM_BOT_TOKEN": BOT_TOKEN, "TELEGRAM_USER_ID": "123456789"}
    monkeypatch.setattr(telegram, "get_channel_secret", lambda _channel, key: saved.get(key, ""))

    def sender(user_id: int):
        return SimpleNamespace(effective_user=SimpleNamespace(id=user_id))

    assert telegram.is_configured()
    assert telegram._is_authorised(sender(123456789))
    assert not telegram._is_authorised(sender(987654321))
    saved.pop("TELEGRAM_USER_ID")
    assert not telegram.is_configured()  # A token alone still isn't enough (pairing is 5.6).
    assert not telegram._is_authorised(sender(123456789))
