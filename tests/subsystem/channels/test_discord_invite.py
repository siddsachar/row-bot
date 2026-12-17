"""Discord set up with an invite Row-Bot builds (S2): the bot token's first part is the application's ID, so saving
the token makes the invite link with every permission the bot uses, without any network call; and a start
Discord refuses (the Message Content intent off, a token it doesn't accept) says what fixes it. Discord is a
fake: no request leaves the machine."""

from __future__ import annotations

import asyncio
import base64
import json
from urllib.parse import parse_qs, urlsplit

import discord
import pytest

from row_bot.channels import discord_channel
from row_bot.channels.discord_channel import DiscordChannel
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
APP_ID = "123456789012345678"
# Shaped like a bot token (ID . timestamp . signature); not a real one.
BOT_TOKEN = f"{base64.urlsafe_b64encode(APP_ID.encode()).decode().rstrip('=')}.GfIxtu.fixture-signature-part"


@pytest.fixture
def environment(tmp_path, monkeypatch):
    from row_bot import tasks
    from row_bot.runtime import admissions

    monkeypatch.setattr(tasks, "_DB_PATH", tmp_path / "tasks.db")
    monkeypatch.setattr(tasks, "_SCHEMA_READY_PATH", None)
    admissions.instance_identity()
    secrets = SecretOwner()
    secrets.values.clear()
    channel = DiscordChannel()
    owners = {
        "registry_owner": RegistryOwner(channel),
        "config_owner": ConfigOwner(),
        "auth_owner": AuthOwner(),
        "secret_owner": secrets,
    }
    return channel, owners


def _run(environment, operation: str, **updates) -> dict:
    sent, review = command(environment, operation, channel_id="discord", **updates)
    return asyncio.run(execute(environment, sent, review))


def _field(environment, key: str) -> dict:
    return next(field for field in snapshot(environment)["fields"] if field["key"] == key)


def test_saving_the_bot_token_builds_the_invite_with_every_permission_the_bot_uses(environment):
    result = _run(environment, "configure", field_key="bot_token", value=BOT_TOKEN)
    assert (result["status"], result["code"]) == ("completed", None)

    invite = urlsplit(_field(environment, "bot_token")["checked_link"])
    query = parse_qs(invite.query)
    assert (invite.scheme, invite.netloc, invite.path) == ("https", "discord.com", "/oauth2/authorize")
    assert query["client_id"] == [APP_ID]
    assert set(query["scope"][0].split()) == {"bot", "applications.commands"}
    granted = discord.Permissions(int(query["permissions"][0]))
    wanted = discord.Permissions(
        send_messages=True,
        attach_files=True,
        read_message_history=True,
        add_reactions=True,
        create_public_threads=True,
        send_messages_in_threads=True,
    )
    assert granted == wanted  # what replies, files, reactions and threads need, and nothing more
    assert BOT_TOKEN not in json.dumps(result) + json.dumps(snapshot(environment))


def test_the_invite_is_forgotten_with_the_token(environment):
    _run(environment, "configure", field_key="bot_token", value=BOT_TOKEN)
    _run(environment, "configure", field_key="bot_token", value=None)
    field = _field(environment, "bot_token")
    assert (field["configured"], field["checked_link"]) == (False, None)


@pytest.mark.parametrize("value", ["xoxb-a-slack-token", "1234567890", "not.a.token-at-all!"])
def test_something_that_isnt_a_bot_token_is_refused_and_not_saved(environment, value):
    result = _run(environment, "configure", field_key="bot_token", value=value)
    assert result["code"] == "channel_secret_rejected" and "Reset Token" in result["detail"]
    assert environment[1]["secret_owner"].writes == []
    assert _field(environment, "bot_token")["checked_link"] is None


@pytest.fixture
def refusing_discord(environment, monkeypatch):
    """Discord's gateway on no network: refuses the bot's start with the error it is given."""
    for name, value in (
        ("_running", False),
        ("_client", None),
        ("_bot_loop", None),
        ("_bot_thread", None),
        ("_start_refusal", ""),
    ):
        monkeypatch.setattr(discord_channel, name, value)
    monkeypatch.setattr(discord_channel, "_get_bot_token", lambda: BOT_TOKEN)

    def refuse(error: Exception) -> None:
        class Client:
            def __init__(self, *, intents):
                self.intents = intents

            def event(self, handler):
                return handler

            async def start(self, _token):
                raise error

            def is_closed(self):
                return True

        monkeypatch.setattr(discord, "Client", Client)

    return environment, refuse


@pytest.mark.parametrize(
    ("error", "says"),
    [
        (discord.errors.PrivilegedIntentsRequired(None), "turn on Message Content Intent"),
        (discord.errors.LoginFailure("Improper token has been passed."), "choose Reset Token"),
    ],
)
def test_a_start_discord_refuses_says_what_fixes_it(refusing_discord, error, says):
    environment, refuse = refusing_discord
    refuse(error)
    result = _run(environment, "start")
    assert (result["status"], result["code"]) == ("completed", "channel_start_failed")
    assert says in result["detail"]
    assert discord_channel.is_running() is False
