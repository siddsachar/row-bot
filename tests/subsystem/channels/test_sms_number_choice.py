"""Twilio picks your number (SMS1): once the Account SID and auth token are both saved, Row-Bot asks Twilio for
the account's numbers that can text, once, on Save only, and the phone-number field offers them to pick from.
A pair Twilio refuses is never saved. Twilio is a fake: no request leaves the machine."""

from __future__ import annotations

import asyncio
import base64
import json

import pytest

from row_bot.channels import sms
from row_bot.channels.sms import SMSChannel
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
SID = "AC" + "0123456789abcdef" * 2
TOKEN = "fixture-twilio-auth-token"
NUMBERS = {
    "incoming_phone_numbers": [
        {"phone_number": "+14155550123", "capabilities": {"sms": True, "voice": True}},
        {"phone_number": "+15005550006", "capabilities": {"sms": False, "voice": True}},
        {"phone_number": "+447700900123", "capabilities": {"sms": True}},
        {"phone_number": "not a number", "capabilities": {"sms": True}},
    ]
}


class FakeTwilio:
    """Twilio's REST API on no network: answers the number list as told, and records each call."""

    def __init__(self, status: int, answer: dict | Exception) -> None:
        self.status = status
        self.answer = answer
        self.calls: list[tuple[str, dict]] = []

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

            def get(self, url, headers=None, **_kwargs):
                fake.calls.append((url, dict(headers or {})))
                if isinstance(fake.answer, Exception):
                    raise fake.answer
                return Response()

        return Client()


@pytest.fixture
def twilio(tmp_path, monkeypatch):
    from row_bot import tasks
    from row_bot.runtime import admissions

    monkeypatch.setattr(tasks, "_DB_PATH", tmp_path / "tasks.db")
    monkeypatch.setattr(tasks, "_SCHEMA_READY_PATH", None)
    admissions.instance_identity()
    secrets = SecretOwner()
    secrets.values.clear()
    # The adapter reads the other half of the pair from the same store the controls save to.
    monkeypatch.setattr(
        sms, "get_channel_secret", lambda channel, key: secrets.values.get((channel, key), "")
    )
    owners = {
        "registry_owner": RegistryOwner(SMSChannel()),
        "config_owner": ConfigOwner(),
        "auth_owner": AuthOwner(),
        "secret_owner": secrets,
    }

    def answer(status: int, value: dict | Exception) -> FakeTwilio:
        fake = FakeTwilio(status, value)
        monkeypatch.setattr(cancellable_http, "cancellable_http_client", fake.client)
        return fake

    return (owners["registry_owner"].channel, owners), answer


def _save(environment, key: str, value: str | None) -> dict:
    sent, review = command(environment, "configure", channel_id="sms", field_key=key, value=value)
    return asyncio.run(execute(environment, sent, review))


def _field(environment, key: str) -> dict:
    return next(field for field in snapshot(environment)["fields"] if field["key"] == key)


def test_with_the_sid_and_token_saved_the_phone_number_offers_the_accounts_texting_numbers(twilio):
    environment, answer = twilio
    fake = answer(200, NUMBERS)
    assert _save(environment, "account_sid", SID)["code"] is None
    assert fake.calls == []  # Half a pair: nothing to ask Twilio yet.
    assert "choices" not in _field(environment, "phone_number")
    result = _save(environment, "auth_token", TOKEN)
    assert (result["status"], result["code"]) == ("completed", None)
    ((url, headers),) = fake.calls
    assert url.startswith(f"https://api.twilio.com/2010-04-01/Accounts/{SID}/IncomingPhoneNumbers.json")
    assert headers["Authorization"] == "Basic " + base64.b64encode(f"{SID}:{TOKEN}".encode()).decode()
    assert _field(environment, "auth_token")["checked_as"] == "a Twilio account with 2 numbers that can text"
    # Only numbers that can text, in Twilio's order; a voice-only or malformed one isn't offered.
    assert _field(environment, "phone_number")["choices"] == ["+14155550123", "+447700900123"]
    assert TOKEN not in json.dumps(result) + json.dumps(snapshot(environment))
    assert len(fake.calls) == 1  # Reading the channel again asks Twilio nothing.


def test_a_pair_twilio_refuses_is_never_saved_and_says_why(twilio):
    environment, answer = twilio
    _save(environment, "account_sid", SID)
    answer(401, {"code": 20003, "message": "Authenticate"})
    result = _save(environment, "auth_token", TOKEN)
    assert (result["status"], result["code"]) == ("completed", "channel_secret_rejected")
    assert "Account Info" in result["detail"]
    assert ("sms", "TWILIO_AUTH_TOKEN") not in environment[1]["secret_owner"].values
    assert "choices" not in _field(environment, "phone_number")


def test_a_new_sid_with_an_old_token_saved_is_kept_and_the_new_token_lists_the_numbers(twilio):
    environment, answer = twilio
    environment[1]["secret_owner"].values[("sms", "TWILIO_AUTH_TOKEN")] = "old-fixture-token"
    answer(401, {"code": 20003})
    # Twilio refuses the pair, but the token is what's wrong: the SID is saved, so Connect goes on to the token.
    result = _save(environment, "account_sid", SID)
    assert result["code"] == "channel_secret_unchecked"
    assert environment[1]["secret_owner"].values[("sms", "TWILIO_ACCOUNT_SID")] == SID
    answer(200, NUMBERS)
    assert _save(environment, "auth_token", TOKEN)["code"] is None
    assert _field(environment, "phone_number")["choices"] == ["+14155550123", "+447700900123"]


def test_a_sid_of_the_wrong_shape_is_refused_without_asking_twilio(twilio):
    environment, answer = twilio
    fake = answer(200, NUMBERS)
    _save(environment, "auth_token", TOKEN)
    result = _save(environment, "account_sid", "SK" + SID[2:])
    assert result["code"] == "channel_secret_rejected" and "starts AC" in result["detail"]
    assert fake.calls == [] and ("sms", "TWILIO_ACCOUNT_SID") not in environment[1]["secret_owner"].values


def test_when_twilio_cant_be_reached_the_token_is_saved_unchecked_and_the_number_is_typed(twilio):
    environment, answer = twilio
    _save(environment, "account_sid", SID)
    answer(200, OSError("no route"))
    result = _save(environment, "auth_token", TOKEN)
    assert result["code"] == "channel_secret_unchecked"
    assert environment[1]["secret_owner"].values[("sms", "TWILIO_AUTH_TOKEN")] == TOKEN
    assert "choices" not in _field(environment, "phone_number")


def test_an_account_with_no_texting_number_says_to_buy_one(twilio):
    environment, answer = twilio
    _save(environment, "account_sid", SID)
    answer(200, {"incoming_phone_numbers": []})
    _save(environment, "auth_token", TOKEN)
    assert "buy one" in _field(environment, "auth_token")["checked_as"]
    assert "choices" not in _field(environment, "phone_number")


def test_the_numbers_are_forgotten_with_the_token(twilio):
    environment, answer = twilio
    _save(environment, "account_sid", SID)
    answer(200, NUMBERS)
    _save(environment, "auth_token", TOKEN)
    _save(environment, "auth_token", None)
    assert "choices" not in _field(environment, "phone_number")
    assert environment[1]["config_owner"].values[("sms", "_checked_auth_token")] is None
