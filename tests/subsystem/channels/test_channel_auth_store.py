from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from tests.subsystem.providers.test_api_key_storage import FakeKeyring


pytestmark = pytest.mark.platform


@pytest.fixture
def data_dir(tmp_path):
    path = tmp_path / "data"
    path.mkdir()
    yield path


def _reload_auth_modules(reload_for_data_dir, data_dir):
    secret_store, api_keys, channel_auth = reload_for_data_dir(
        data_dir, "row_bot.secret_store", "row_bot.api_keys", "row_bot.channels.auth_store"
    )
    backend = FakeKeyring()
    secret_store._set_backend_for_tests(backend)
    return secret_store, api_keys, channel_auth, backend


def test_channel_secret_uses_channel_namespace_not_legacy_api_keys(
    data_dir,
    reload_for_data_dir,
):
    secret_store, api_keys, channel_auth, backend = _reload_auth_modules(
        reload_for_data_dir, data_dir,
    )

    channel_auth.set_channel_secret(
        "telegram",
        "TELEGRAM_BOT_TOKEN",
        "tg-secret-1234",
    )

    service = secret_store.SERVICE_NAME
    assert backend.values[
        (service, "channels:telegram:TELEGRAM_BOT_TOKEN")
    ] == "tg-secret-1234"
    assert (service, "api_keys:TELEGRAM_BOT_TOKEN") not in backend.values
    assert api_keys._load_keys() == {}
    assert channel_auth.get_channel_secret(
        "telegram",
        "TELEGRAM_BOT_TOKEN",
    ) == "tg-secret-1234"


def test_channel_secret_falls_back_to_legacy_api_keys(data_dir, monkeypatch, reload_for_data_dir):
    _secret_store, api_keys, channel_auth, _backend = _reload_auth_modules(
        reload_for_data_dir, data_dir,
    )

    api_keys.set_key("SLACK_BOT_TOKEN", "legacy-slack-token")
    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)

    assert channel_auth.get_channel_secret(
        "slack",
        "SLACK_BOT_TOKEN",
    ) == "legacy-slack-token"
    assert channel_auth.channel_secret_status(
        "slack",
        "SLACK_BOT_TOKEN",
    )["source"] == "legacy api_keys"


def test_channel_status_detects_legacy_keyring_without_metadata(
    data_dir,
    monkeypatch,
    reload_for_data_dir,
):
    secret_store, api_keys, channel_auth, _backend = _reload_auth_modules(
        reload_for_data_dir, data_dir,
    )
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    secret_store.set_secret("TELEGRAM_BOT_TOKEN", "orphan-legacy-9999")
    assert api_keys.key_status("TELEGRAM_BOT_TOKEN")["configured"] is False

    status = channel_auth.channel_secret_status(
        "telegram",
        "TELEGRAM_BOT_TOKEN",
    )

    assert status["configured"] is True
    assert status["source"] == "legacy api_keys"
    assert status["fingerprint"] == "****9999"


def test_channel_keyring_takes_precedence_over_environment(data_dir, monkeypatch, reload_for_data_dir):
    _secret_store, _api_keys, channel_auth, _backend = _reload_auth_modules(
        reload_for_data_dir, data_dir,
    )
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "env-discord-token")
    channel_auth.set_channel_secret(
        "discord",
        "DISCORD_BOT_TOKEN",
        "saved-discord-token",
    )
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "changed-env-token")

    assert channel_auth.get_channel_secret(
        "discord",
        "DISCORD_BOT_TOKEN",
    ) == "saved-discord-token"
    assert channel_auth.channel_secret_status(
        "discord",
        "DISCORD_BOT_TOKEN",
    )["source"] == "channel keyring"


def test_channel_secret_status_reports_environment_fallback(data_dir, monkeypatch, reload_for_data_dir):
    _secret_store, _api_keys, channel_auth, _backend = _reload_auth_modules(
        reload_for_data_dir, data_dir,
    )
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "env-telegram-1234")

    status = channel_auth.channel_secret_status("telegram", "TELEGRAM_BOT_TOKEN")

    assert status["configured"] is True
    assert status["source"] == "environment"
    assert status["fingerprint"] == "****1234"


def test_channel_secret_status_reports_env_when_keyring_fails(data_dir, monkeypatch, reload_for_data_dir):
    secret_store, _api_keys, channel_auth, _backend = _reload_auth_modules(
        reload_for_data_dir, data_dir,
    )
    secret_store._set_backend_for_tests(FakeKeyring(fail=True))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "env-telegram-5678")

    status = channel_auth.channel_secret_status("telegram", "TELEGRAM_BOT_TOKEN")

    assert status["configured"] is True
    assert status["source"] == "environment"
    assert status["fingerprint"] == "****5678"


def test_migrate_legacy_channel_secrets_copies_without_deleting_legacy(
    data_dir,
    reload_for_data_dir,
):
    secret_store, _api_keys, channel_auth, backend = _reload_auth_modules(
        reload_for_data_dir, data_dir,
    )
    channel = SimpleNamespace(
        name="telegram",
        config_fields=[
            SimpleNamespace(storage="env", env_key="TELEGRAM_BOT_TOKEN"),
            SimpleNamespace(storage="env", env_key="TELEGRAM_USER_ID"),
        ],
    )
    secret_store.set_secret("TELEGRAM_BOT_TOKEN", "legacy-token-1234")

    stats = channel_auth.migrate_legacy_channel_secrets([channel])

    service = secret_store.SERVICE_NAME
    assert stats == {"migrated": 1, "skipped": 1, "failed": 0}
    assert backend.values[
        (service, "api_keys:TELEGRAM_BOT_TOKEN")
    ] == "legacy-token-1234"
    assert backend.values[
        (service, "channels:telegram:TELEGRAM_BOT_TOKEN")
    ] == "legacy-token-1234"


def test_migrate_legacy_channel_secrets_does_not_overwrite_channel_keyring(
    data_dir,
    reload_for_data_dir,
):
    secret_store, _api_keys, channel_auth, backend = _reload_auth_modules(
        reload_for_data_dir, data_dir,
    )
    channel = SimpleNamespace(
        name="slack",
        config_fields=[
            SimpleNamespace(storage="env", env_key="SLACK_BOT_TOKEN"),
        ],
    )
    secret_store.set_secret("SLACK_BOT_TOKEN", "legacy-slack-token")
    channel_auth.set_channel_secret(
        "slack",
        "SLACK_BOT_TOKEN",
        "channel-slack-token",
    )

    stats = channel_auth.migrate_legacy_channel_secrets([channel])

    service = secret_store.SERVICE_NAME
    assert stats == {"migrated": 0, "skipped": 1, "failed": 0}
    assert backend.values[
        (service, "channels:slack:SLACK_BOT_TOKEN")
    ] == "channel-slack-token"


def test_migrate_legacy_channel_secrets_never_persists_environment(
    data_dir,
    monkeypatch,
    reload_for_data_dir,
):
    secret_store, _api_keys, channel_auth, backend = _reload_auth_modules(
        reload_for_data_dir, data_dir,
    )
    channel = SimpleNamespace(
        name="discord",
        config_fields=[
            SimpleNamespace(storage="env", env_key="DISCORD_BOT_TOKEN"),
        ],
    )
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "env-discord-token")

    stats = channel_auth.migrate_legacy_channel_secrets([channel])

    service = secret_store.SERVICE_NAME
    assert stats == {"migrated": 0, "skipped": 1, "failed": 0}
    assert (
        service,
        "channels:discord:DISCORD_BOT_TOKEN",
    ) not in backend.values


def test_migrate_legacy_channel_secrets_is_quiet_without_legacy_evidence(
    data_dir,
    reload_for_data_dir,
):
    secret_store, _api_keys, channel_auth, _backend = _reload_auth_modules(
        reload_for_data_dir, data_dir,
    )
    channel = SimpleNamespace(
        name="telegram",
        config_fields=[
            SimpleNamespace(storage="env", env_key="TELEGRAM_BOT_TOKEN"),
        ],
    )
    secret_store._set_backend_for_tests(FakeKeyring(fail=True))

    stats = channel_auth.migrate_legacy_channel_secrets([channel])

    assert stats == {"migrated": 0, "skipped": 1, "failed": 0}


def test_a_saved_channel_token_stays_out_of_the_environment_programs_inherit(
    data_dir, monkeypatch, reload_for_data_dir,
):
    _secret_store, _api_keys, channel_auth, _backend = _reload_auth_modules(reload_for_data_dir, data_dir)
    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)

    channel_auth.set_channel_secret("slack", "SLACK_BOT_TOKEN", "xoxb-synthetic")

    assert "SLACK_BOT_TOKEN" not in os.environ
    assert channel_auth.get_channel_secret("slack", "SLACK_BOT_TOKEN") == "xoxb-synthetic"
    channel_auth.delete_channel_secret("slack", "SLACK_BOT_TOKEN")
    assert channel_auth.get_channel_secret("slack", "SLACK_BOT_TOKEN") == ""


def test_channel_secret_delete_does_not_delete_legacy_key(data_dir, reload_for_data_dir):
    _secret_store, api_keys, channel_auth, _backend = _reload_auth_modules(
        reload_for_data_dir, data_dir,
    )
    api_keys.set_key("DISCORD_BOT_TOKEN", "legacy-discord-token")
    channel_auth.set_channel_secret(
        "discord",
        "DISCORD_BOT_TOKEN",
        "new-discord-token",
    )

    channel_auth.delete_channel_secret("discord", "DISCORD_BOT_TOKEN")

    assert os.environ.get("DISCORD_BOT_TOKEN") is None
    assert api_keys.get_key("DISCORD_BOT_TOKEN") == "legacy-discord-token"
    assert channel_auth.get_channel_secret(
        "discord",
        "DISCORD_BOT_TOKEN",
    ) == "legacy-discord-token"


def test_runtime_getter_reads_channel_namespace(data_dir, reload_for_data_dir):
    _secret_store, _api_keys, channel_auth, _backend = _reload_auth_modules(
        reload_for_data_dir, data_dir,
    )
    channel_auth.set_channel_secret("telegram", "TELEGRAM_BOT_TOKEN", "tg-runtime")

    (telegram,) = reload_for_data_dir(data_dir, "row_bot.channels.telegram")
    assert telegram._get_bot_token() == "tg-runtime"


def test_a_removed_channel_secret_is_gone_with_its_older_copy(data_dir, reload_for_data_dir):
    _secret_store, api_keys, channel_auth, backend = _reload_auth_modules(reload_for_data_dir, data_dir)
    api_keys.set_key("DISCORD_BOT_TOKEN", "legacy-discord-token")
    channel_auth.set_channel_secret("discord", "DISCORD_BOT_TOKEN", "new-discord-token")

    channel_auth.remove_channel_secret("discord", "DISCORD_BOT_TOKEN")

    assert backend.values == {}
    assert channel_auth.get_channel_secret("discord", "DISCORD_BOT_TOKEN") == ""
    assert channel_auth.channel_secret_status("discord", "DISCORD_BOT_TOKEN")["configured"] is False


def test_another_channels_secret_never_takes_a_key_a_tool_uses(data_dir, reload_for_data_dir):
    _secret_store, api_keys, channel_auth, _backend = _reload_auth_modules(reload_for_data_dir, data_dir)
    api_keys.set_key("OPENAI_API_KEY", "synthetic-provider-key")
    channel_auth.set_channel_secret("a-plugin-channel", "OPENAI_API_KEY", "synthetic-channel-key")

    channel_auth.remove_channel_secret("a-plugin-channel", "OPENAI_API_KEY")

    assert api_keys.get_key("OPENAI_API_KEY") == "synthetic-provider-key"


def test_a_refused_channel_removal_raises_and_keeps_the_secret(data_dir, monkeypatch, reload_for_data_dir):
    secret_store, _api_keys, channel_auth, backend = _reload_auth_modules(reload_for_data_dir, data_dir)
    channel_auth.set_channel_secret("slack", "SLACK_BOT_TOKEN", "xoxb-synthetic")

    def refuse(_service, _account):
        raise OSError("synthetic keychain is locked")

    monkeypatch.setattr(backend, "delete_password", refuse)
    with pytest.raises(secret_store.SecretStoreError):
        channel_auth.remove_channel_secret("slack", "SLACK_BOT_TOKEN")
    assert channel_auth.get_channel_secret("slack", "SLACK_BOT_TOKEN") == "xoxb-synthetic"
