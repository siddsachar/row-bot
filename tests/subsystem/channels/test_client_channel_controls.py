"""Client channel controls remain passive, redacted and one-shot."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest

from row_bot.application import channel_controls as controls
from row_bot.channels.base import ChannelCapabilities, ConfigField
from row_bot.runtime import admissions
from tests.fixtures.channels import FakeChannel


pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


class ConfigOwner:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], object] = {}
        self.writes: list[tuple[str, str, object]] = []

    def get(self, channel: str, key: str, default=None):
        return self.values.get((channel, key), default)

    def set(self, channel: str, key: str, value) -> None:
        self.writes.append((channel, key, value))
        self.values[(channel, key)] = value


class SecretOwner:
    def __init__(self) -> None:
        self.values = {("slack", "SLACK_TOKEN"): "synthetic-private-token"}
        self.writes: list[tuple[str, str, str | None]] = []

    def channel_secret_status(self, channel: str, env_key: str) -> dict:
        value = self.values.get((channel, env_key), "")
        return {
            "configured": bool(value),
            "source": "channel keyring" if value else "",
            "fingerprint": "fp:synthetic" if value else "",
        }

    def set_channel_secret(self, channel: str, env_key: str, value: str) -> None:
        self.writes.append((channel, env_key, value))
        self.values[(channel, env_key)] = value

    def remove_channel_secret(self, channel: str, env_key: str) -> None:
        self.writes.append((channel, env_key, None))
        self.values.pop((channel, env_key), None)


class AuthOwner:
    def __init__(self) -> None:
        self.users = {"slack": ["private-user-123456"]}
        self.names = {"slack": {"private-user-123456": "Synthetic person"}}
        self.pair_calls = 0
        self.revoke_calls: list[tuple[str, str]] = []

    def get_approved_users(self, channel: str) -> list[str]:
        return list(self.users.get(channel, []))

    def get_user_names(self, channel: str) -> dict[str, str]:
        return dict(self.names.get(channel, {}))

    def generate_pairing_code(self, channel: str) -> str:
        self.pair_calls += 1
        return "PAIR1234"

    def revoke_user(self, channel: str, user_id: str) -> bool:
        self.revoke_calls.append((channel, user_id))
        if user_id not in self.users.get(channel, []):
            return False
        self.users[channel].remove(user_id)
        return True


class SlackChannel(FakeChannel):
    def __init__(self) -> None:
        super().__init__(
            name="slack",
            display_name="Synthetic Slack",
            capabilities=ChannelCapabilities(streaming=True, buttons=True),
        )
        self.start_calls = 0
        self.stop_calls = 0
        self.fail_after_start = False

    @property
    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(
                key="bot_token",
                label="Bot token",
                field_type="password",
                storage="env",
                env_key="SLACK_TOKEN",
            )
        ]

    async def start(self) -> bool:
        self.start_calls += 1
        self._running = True
        if self.fail_after_start:
            raise ConnectionError("synthetic response loss")
        return True

    async def stop(self) -> None:
        self.stop_calls += 1
        self._running = False


@dataclass(frozen=True)
class Source:
    kind: str = "core"
    plugin_id: str = ""
    label: str = ""


class RegistryOwner:
    def __init__(self, channel: SlackChannel, *, source: Source = Source()) -> None:
        self.channel = channel
        self.source = source
        self.cache_clears = 0
        self.deliver_calls = 0

    def get(self, name: str):
        return self.channel if name == self.channel.name else None

    def all_channels(self):
        return [self.channel]

    def get_source(self, _name: str) -> Source:
        return self.source

    def clear_agent_cache_if_loaded(self) -> None:
        self.cache_clears += 1

    def deliver(self, *_args, **_kwargs):
        self.deliver_calls += 1
        raise AssertionError("channel controls must never deliver messages")


class EmptyRegistryOwner:
    def get(self, _name: str):
        return None

    def all_channels(self):
        return []

    def get_source(self, _name: str) -> Source:
        return Source()


@pytest.fixture
def environment(tmp_path, monkeypatch):
    from row_bot import tasks

    monkeypatch.setattr(tasks, "_DB_PATH", tmp_path / "tasks.db")
    monkeypatch.setattr(tasks, "_SCHEMA_READY_PATH", None)
    admissions.instance_identity()
    channel = SlackChannel()
    owners = {
        "registry_owner": RegistryOwner(channel),
        "config_owner": ConfigOwner(),
        "auth_owner": AuthOwner(),
        "secret_owner": SecretOwner(),
    }
    return channel, owners


def snapshot(environment):
    channel, owners = environment
    return controls.read_channel_status(channel.name, validate=lambda: None, **owners)


def test_cold_import_does_not_create_channel_configuration(tmp_path) -> None:
    data_dir = tmp_path / "absent"
    script = """
import os, sys
from pathlib import Path
os.environ['ROW_BOT_DATA_DIR'] = sys.argv[1]
import row_bot.application.channel_controls
assert not Path(sys.argv[1]).exists()
assert 'row_bot.channels.config' not in sys.modules
assert 'row_bot.channels.auth' not in sys.modules
"""
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(Path(__file__).parents[3] / "src")
    result = subprocess.run(
        [sys.executable, "-c", script, str(data_dir)],
        capture_output=True,
        text=True,
        timeout=60,
        env=environment,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def command(environment, operation: str, **updates):
    state = snapshot(environment)
    payload = {
        "channel_id": "slack",
        "revision": state["revision"],
        "operation": operation,
        "field_key": None,
        "value": None,
        "identity_id": None,
        **updates,
    }
    review = controls.review_channel_command(
        payload["channel_id"],
        payload["revision"],
        payload["operation"],
        field_key=payload["field_key"],
        value=payload["value"],
        identity_id=payload["identity_id"],
        validate=lambda: None,
        **environment[1],
    )
    return {
        "command_id": str(uuid4()),
        "type": "channel.control",
        "payload": payload,
    }, review


async def execute(environment, value, review):
    return await controls.execute_channel_command(
        owner_id="synthetic-owner",
        key=value["command_id"],
        command=value,
        validate=lambda: None,
        validate_review=lambda actual: (
            actual == review or pytest.fail("review changed")
        ),
        **environment[1],
    )


def test_passive_status_is_bounded_redacted_and_never_delivers(environment) -> None:
    channel, owners = environment

    page = controls.read_channels(validate=lambda: None, **owners)

    assert page["total"] == 1 and page["truncated"] is False
    item = page["items"][0]
    assert item["running"] is False
    assert item["activity"] in {"none", "unknown"}
    assert item["activity_history"] == []
    assert item["availability"]["monitor"] in {"available", "unavailable"}
    assert item["fields"][0] == {
        "key": "bot_token",
        "label": "Bot token",
        "field_type": "password",
        "storage": "env",
        "help_text": "",
        "configured": True,
        "source": "channel keyring",
        "fingerprint": "fp:synthetic",
        "checked_as": None,
        "checked_link": None,
        "externally_managed": False,
        "writable": True,
    }
    wire = json.dumps(page)
    assert "synthetic-private-token" not in wire
    assert "private-user-123456" not in wire
    assert item["paired_identities"][0]["hint"] == "…3456"
    assert "Synthetic person" in wire
    assert channel.start_calls == 0 and channel.stop_calls == 0
    assert owners["registry_owner"].deliver_calls == 0
    assert owners["config_owner"].writes == []
    assert owners["secret_owner"].writes == []


def test_a_channel_reads_the_same_in_settings_before_and_after_it_loads():
    """The list read before the channels load lacked "Reply to voice notes with a voice note"."""
    from row_bot.channels.discord_channel import DiscordChannel
    from row_bot.channels.passive_catalog import passive_core_channels
    from row_bot.channels.slack import SlackChannel
    from row_bot.channels.sms import SMSChannel
    from row_bot.channels.telegram import TelegramChannel
    from row_bot.channels.whatsapp import WhatsAppChannel

    before = {channel.name: channel.config_fields for channel in passive_core_channels()}
    after = {channel.name: channel.config_fields for channel in (
        DiscordChannel(), SlackChannel(), SMSChannel(), TelegramChannel(), WhatsAppChannel())}
    assert before == after


def test_empty_default_registry_projects_five_passive_core_channels(
    monkeypatch,
) -> None:
    registry = EmptyRegistryOwner()

    class PassiveSecrets:
        def channel_secret_status(self, channel: str, env_key: str) -> dict:
            configured = channel == "telegram" and env_key in {
                "TELEGRAM_BOT_TOKEN",
                "TELEGRAM_USER_ID",
            }
            return {
                "configured": configured,
                "source": "channel keyring" if configured else "",
                "fingerprint": "masked" if configured else "",
            }

    monkeypatch.setattr(controls, "_registry", lambda _owner: registry)
    monkeypatch.setattr(controls, "_passive_secret_owner", PassiveSecrets)

    page = controls.read_channels(validate=lambda: None)

    assert page["total"] == 5
    assert {item["channel_id"] for item in page["items"]} == {
        "telegram",
        "slack",
        "sms",
        "discord",
        "whatsapp",
    }
    telegram = next(item for item in page["items"] if item["channel_id"] == "telegram")
    assert telegram["configured"] is True
    assert telegram["running"] is False
    assert telegram["activity"] == "unknown"
    assert telegram["availability"] == {
        "configuration": "limited",
        "lifecycle": "configuration_required",
        "pairing": "unsupported",
        "monitor": "unavailable",
    }
    assert all(field["writable"] is False for field in telegram["fields"])
    assert "TELEGRAM_BOT_TOKEN" not in json.dumps(page)

    injected = controls.read_channels(
        registry_owner=registry,
        secret_owner=PassiveSecrets(),
        validate=lambda: None,
    )
    assert injected["total"] == 0


def test_review_is_passive_and_one_field_configuration_is_write_only(
    environment,
) -> None:
    channel, owners = environment
    value, review = command(
        environment,
        "configure",
        field_key="bot_token",
        value="replacement-private-token",
    )
    assert owners["secret_owner"].writes == []
    assert "replacement-private-token" not in json.dumps(review)

    result = asyncio.run(execute(environment, value, review))

    assert result["status"] == "completed"
    assert result["operation"] == "configure"
    assert "replacement-private-token" not in json.dumps(result)
    assert owners["secret_owner"].writes == [
        ("slack", "SLACK_TOKEN", "replacement-private-token")
    ]
    # A channel with nothing to check leaves its other settings alone.
    assert owners["config_owner"].writes == []
    assert channel.messages == []


def test_removing_a_running_channels_secret_stops_the_channel_too(environment) -> None:
    channel, owners = environment
    start, review = command(environment, "start")
    asyncio.run(execute(environment, start, review))
    value, review = command(environment, "configure", field_key="bot_token", value=None)

    result = asyncio.run(execute(environment, value, review))

    assert (result["status"], result["code"]) == ("completed", None)
    assert owners["secret_owner"].values == {}
    # Its connection held the removed token, and it doesn't start again by itself.
    assert channel.is_running() is False and channel.stop_calls == 1
    assert owners["config_owner"].writes[-1] == ("slack", "auto_start", False)


def test_a_refused_removal_says_so_and_the_channel_runs_on(environment, monkeypatch) -> None:
    from row_bot.secret_store import SecretStoreError

    channel, owners = environment
    start, review = command(environment, "start")
    asyncio.run(execute(environment, start, review))

    def refuse(_channel, _key):
        raise SecretStoreError("secure_storage_delete_failed")

    monkeypatch.setattr(owners["secret_owner"], "remove_channel_secret", refuse)
    value, review = command(environment, "configure", field_key="bot_token", value=None)
    result = asyncio.run(execute(environment, value, review))

    assert (result["status"], result["code"]) == ("completed", "channel_secret_not_removed")
    assert result["channel"]["fields"][0]["configured"] is True
    assert channel.is_running() is True and channel.stop_calls == 0


def test_start_transport_loss_is_uncertain_and_original_never_replays(
    environment,
) -> None:
    channel, owners = environment
    channel.fail_after_start = True
    value, review = command(environment, "start")

    first = asyncio.run(execute(environment, value, review))
    second = asyncio.run(execute(environment, value, review))

    assert first["status"] == second["status"] == "partial"
    assert first["code"] == "channel_operation_unconfirmed"
    assert channel.start_calls == 1
    assert channel.is_running() is True
    assert owners["registry_owner"].deliver_calls == 0


def test_successful_start_and_stop_delegate_once_and_update_autostart(
    environment, monkeypatch,
) -> None:
    # Monitor's kept channel checks follow each start and stop (Phase 18).
    rechecks: list[str] = []
    monkeypatch.setattr(importlib.import_module("row_bot.application.client_diagnosis"),
                        "recheck_channels", lambda: rechecks.append("channels"))
    channel, owners = environment
    start, start_review = command(environment, "start")
    started = asyncio.run(execute(environment, start, start_review))
    assert started["status"] == "completed" and started["channel"]["running"] is True
    assert channel.start_calls == 1
    assert owners["config_owner"].writes == [("slack", "auto_start", True)]
    assert rechecks == ["channels"]

    stop, stop_review = command(environment, "stop")
    stopped = asyncio.run(execute(environment, stop, stop_review))
    assert stopped["status"] == "completed" and stopped["channel"]["running"] is False
    assert channel.stop_calls == 1
    assert owners["config_owner"].writes[-1] == ("slack", "auto_start", False)
    assert owners["registry_owner"].deliver_calls == 0
    assert rechecks == ["channels", "channels"]


def test_pair_and_revoke_use_canonical_auth_without_exposing_raw_identity(
    environment,
) -> None:
    _channel, owners = environment
    pairing, pairing_review = command(environment, "pair")
    paired = asyncio.run(execute(environment, pairing, pairing_review))
    assert paired["pairing_code"] == "PAIR1234"
    assert owners["auth_owner"].pair_calls == 1

    identity_id = snapshot(environment)["paired_identities"][0]["identity_id"]
    revoke, revoke_review = command(environment, "revoke", identity_id=identity_id)
    revoked = asyncio.run(execute(environment, revoke, revoke_review))
    assert revoked["status"] == "completed"
    assert owners["auth_owner"].revoke_calls == [("slack", "private-user-123456")]
    assert revoked["channel"]["paired_identities"] == []


def test_telegram_pairs_like_the_other_chat_apps(environment) -> None:
    """EC-T1: Telegram's user-ID step is optional; the person pairs their account with a code instead."""
    _slack, owners = environment
    telegram = FakeChannel(name="telegram", display_name="Telegram", capabilities=ChannelCapabilities())
    owners["registry_owner"] = RegistryOwner(telegram)

    assert snapshot((telegram, owners))["availability"]["pairing"] == "available"


def test_plugin_pairing_is_explicitly_unavailable(environment) -> None:
    channel, owners = environment
    owners["registry_owner"] = RegistryOwner(
        channel, source=Source(kind="plugin", plugin_id="synthetic-plugin")
    )
    state = snapshot((channel, owners))
    assert state["availability"]["pairing"] == "unavailable"
    with pytest.raises(controls.ChannelControlError, match="action_unavailable"):
        command((channel, owners), "pair")


def test_receipts_are_scoped_and_passive(environment) -> None:
    value, review = command(environment, "configure", field_key="bot_token", value=None)
    result = asyncio.run(execute(environment, value, review))
    assert (
        controls.read_channel_receipt(
            "slack",
            owner_id="synthetic-owner",
            command_id=value["command_id"],
            validate=lambda: None,
        )
        == result
    )
    with pytest.raises(
        controls.ChannelControlError, match="channel_operation_unavailable"
    ):
        controls.read_channel_receipt(
            "discord",
            owner_id="synthetic-owner",
            command_id=value["command_id"],
            validate=lambda: None,
        )


def test_configuration_rejects_delivery_fields_and_preserves_delivery_semantics(
    environment,
) -> None:
    value, review = command(environment, "start")
    value["payload"]["delivery_target"] = ""
    with pytest.raises(controls.ChannelControlError, match="invalid_command"):
        asyncio.run(execute(environment, value, review))
    assert environment[1]["registry_owner"].deliver_calls == 0


def test_pages_and_owner_enumeration_fail_closed_when_oversized(environment) -> None:
    channel, owners = environment
    owners["registry_owner"].all_channels = lambda: [channel] * 129
    with pytest.raises(
        controls.ChannelControlError, match="channel_status_unavailable"
    ):
        controls.read_channels(validate=lambda: None, **owners)
    owners["registry_owner"].all_channels = lambda: [channel]
    with pytest.raises(controls.ChannelControlError, match="invalid_limit"):
        controls.read_channels(limit=51, validate=lambda: None, **owners)


def test_a_test_message_goes_only_on_its_own_explicit_action(environment) -> None:
    """Connect sheet (Phase 15): "Send a test message to me" sends one message
    to the person's own account, only on that action, never while stopped."""
    channel, owners = environment
    assert snapshot(environment)["can_test"] is False
    with pytest.raises(controls.ChannelControlError, match="channel_not_running"):
        command(environment, "test")
    start, start_review = command(environment, "start")
    asyncio.run(execute(environment, start, start_review))
    assert snapshot(environment)["can_test"] is True and channel.messages == []
    test, review = command(environment, "test")
    assert channel.messages == []  # reviewing sends nothing
    sent = asyncio.run(execute(environment, test, review))
    assert sent["status"] == "completed" and sent["operation"] == "test"
    assert [message.target for message in channel.messages] == ["fake-user"]
    assert "Row-Bot" in channel.messages[0].text
    # The same command is never sent twice.
    asyncio.run(execute(environment, test, review))
    assert len(channel.messages) == 1
    assert owners["registry_owner"].deliver_calls == 0


class LinkedChannel(SlackChannel):
    """A channel linked by scanning a code (WhatsApp) with a public address."""

    def __init__(self) -> None:
        super().__init__()
        self.link = {"state": "scan", "code": "synthetic-link-code"}
        self.resets = 0

    def link_status(self):
        return dict(self.link)

    async def reset_link(self) -> None:
        self.resets += 1
        self.link = {"state": "starting", "code": None}

    def public_address(self):
        return "https://public.example.invalid/sms"


def test_a_linked_channel_shows_its_code_only_to_the_owner_and_resets_on_request(
    environment,
) -> None:
    """B139: WhatsApp's live QR and Reset session existed only in NiceGUI, so
    React showed "Stopped" with Start enabled while the bridge waited."""
    _channel, owners = environment
    linked = LinkedChannel()
    owners["registry_owner"].channel = linked
    status = snapshot((linked, owners))
    assert status["link_state"] == "scan"
    assert status["public_address"] == "https://public.example.invalid/sms"
    # The code itself is never in the page every device reads.
    assert "synthetic-link-code" not in json.dumps(status)
    link = controls.read_channel_link("slack", validate=lambda: None, **owners)
    assert link == {"state": "scan", "code": "synthetic-link-code"}
    reset, review = command((linked, owners), "reset")
    assert linked.resets == 0
    done = asyncio.run(execute((linked, owners), reset, review))
    assert done["status"] == "completed" and linked.resets == 1
    assert controls.read_channel_link("slack", validate=lambda: None, **owners)["state"] == "starting"
    # A channel that isn't linked by a code has nothing to reset.
    owners["registry_owner"].channel = SlackChannel()
    with pytest.raises(controls.ChannelControlError, match="action_unavailable"):
        command(environment, "reset")


class SwitchChannel(SlackChannel):
    @property
    def config_fields(self) -> list[ConfigField]:
        return [
            *super().config_fields,
            ConfigField(key="voice_replies", label="Reply to voice notes with a voice note",
                        field_type="toggle", storage="config", default=True, help_text="Uses Kokoro."),
        ]


def test_a_switch_shows_its_value_and_takes_only_on_or_off(environment) -> None:
    from row_bot.api.v1 import schemas as dto

    _channel, owners = environment
    channel = SwitchChannel()
    owners["registry_owner"] = RegistryOwner(channel)
    switched = (channel, owners)

    def fields() -> dict:
        state = snapshot(switched)
        dto.ChannelStatus.model_validate(state)  # the outgoing wire record
        return {field["key"]: field for field in state["fields"]}

    assert fields()["voice_replies"]["value"] is True  # its default until changed
    assert fields()["voice_replies"]["configured"] is False  # a default is not a saved setting
    assert "value" not in fields()["bot_token"]  # other fields never show theirs
    for wrong in ("off", 0, None):
        with pytest.raises(controls.ChannelControlError, match="invalid_command"):
            command(switched, "configure", field_key="voice_replies", value=wrong)
    payload = {**command(switched, "start")[0]["payload"], "operation": "configure",
               "field_key": "voice_replies", "value": False}
    assert dto.ChannelActionRequest.model_validate(payload).value is False  # stays a boolean on the wire

    value, review = command(switched, "configure", field_key="voice_replies", value=False)
    result = asyncio.run(execute(switched, value, review))

    assert result["status"] == "completed"
    assert owners["config_owner"].writes == [("slack", "voice_replies", False)]
    assert fields()["voice_replies"]["value"] is False
    assert fields()["voice_replies"]["configured"] is True
    assert fields()["voice_replies"]["source"] == "channel config"
    assert channel.messages == []
