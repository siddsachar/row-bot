"""Strict saved subscription options use canonical files and fake secure storage."""
from dataclasses import asdict
import json
import os
import subprocess
import sys
from uuid import uuid4

import pytest

from row_bot.application import subscription_options as controls
from row_bot.providers import auth_store, codex, config, xai_oauth
from row_bot.runtime import admissions
from tests.subsystem.providers.test_provider_settings_controls import store as store

pytestmark = pytest.mark.subsystem


@pytest.fixture
def cli_sign_in(tmp_path, monkeypatch):
    """A Codex CLI sign-in on this computer, which the options never read."""
    folder = tmp_path / "synthetic-cli"
    folder.mkdir()
    primary = folder / "auth.json"
    primary.write_text(json.dumps({"access_token": "private-synthetic-cli-token"}), encoding="utf-8")
    monkeypatch.setattr(codex, "codex_auth_path", lambda: primary)
    monkeypatch.setattr(codex, "codex_cli_info", lambda *_a: pytest.fail("No CLI lookup"))
    return primary


def command(provider="xai_oauth", operation="client_id_save", value="synthetic-client"):
    payload = {"provider_id": provider, "provider_revision": controls.read_options().revision}
    if value is not None:
        payload["value"] = value
    cmd = {"command_id": str(uuid4()), "type": controls.COMMANDS[operation], "expected_revision": "0", "payload": payload}
    review = controls.review_options(provider, payload["provider_revision"], operation, value, validate=lambda: None)
    return cmd, review


def execute(cmd, review, validate=lambda: None):
    def validate_review(actual):
        if actual != review:
            raise ValueError("review does not match")
    return controls.execute_options(owner_id="synthetic-owner", key=cmd["command_id"], command=cmd,
        validate=validate, validate_review=validate_review)


def test_passive_options_does_not_read_cli_files_or_secrets(cli_sign_in, store, monkeypatch):
    before = config.CONFIG_PATH.read_bytes()
    monkeypatch.setattr(auth_store, "get_provider_secret", lambda *_a: pytest.fail("No secret read"))
    result = asdict(controls.read_options())
    assert result["runtime_state"] == "unknown"
    assert config.CONFIG_PATH.read_bytes() == before and store.writes == []
    assert "private-synthetic" not in json.dumps(result)


@pytest.mark.parametrize("provider", ["codex", "xai_oauth"])
def test_another_apps_sign_in_is_never_referenced(cli_sign_in, store, provider):
    # V3: Row-Bot's chats can't use the Codex CLI's sign-in, so it is not an option.
    before = config.CONFIG_PATH.read_bytes()
    revision = controls.read_options().revision
    with pytest.raises(config.ProviderConfigError, match="invalid_subscription_options"):
        controls.review_options(provider, revision, "reference", None, validate=lambda: None)
    assert config.CONFIG_PATH.read_bytes() == before and store.writes == []


def test_xai_client_override_and_reset_preserve_unknown_fields_and_environment(store, monkeypatch):
    monkeypatch.setenv(xai_oauth.ROW_BOT_XAI_OAUTH_CLIENT_ID_ENV, "environment-synthetic-client")
    config.update_provider_config(lambda cfg: cfg.setdefault("providers", {}).setdefault("xai_oauth", {}).update({"unknown": {"keep": True}}))
    execute(*command())
    snapshot = controls.read_options()
    assert snapshot.xai_client_id_source == "environment" and snapshot.xai_saved_client_id == "synthetic-client"
    execute(*command(operation="client_id_reset", value=None))
    assert controls.read_options().xai_saved_client_id is None
    assert config.load_provider_config()["providers"]["xai_oauth"]["unknown"] == {"keep": True}
    assert store.writes == []


@pytest.mark.parametrize("value", ["", "client-id", "a b", "x" * 513, "a\n", "é", "secret\ud800"])
def test_invalid_client_id_is_rejected_without_saving(store, value):
    before = config.CONFIG_PATH.read_bytes()
    with pytest.raises(config.ProviderConfigError, match="invalid_subscription_options"):
        command(value=value)
    assert config.CONFIG_PATH.read_bytes() == before


def test_stale_review_preserves_other_writer(store):
    cmd, review = command()
    config.update_provider_config(lambda cfg: cfg.update({"another_writer": "retained"}))
    before = config.CONFIG_PATH.read_bytes()
    with pytest.raises(config.ProviderConfigError, match="subscription_options_review_invalid"):
        execute(cmd, review)
    assert config.CONFIG_PATH.read_bytes() == before


def test_completed_replay_reports_current_options_without_rewriting(store):
    cmd, review = command()
    execute(cmd, review)
    xai_oauth.save_xai_oauth_client_id("later-synthetic-client")
    before = config.CONFIG_PATH.read_bytes()
    assert execute(cmd, review)["options"]["xai_saved_client_id"] == "later-synthetic-client"
    assert config.CONFIG_PATH.read_bytes() == before


def test_failure_and_replay_do_not_blindly_write(store, monkeypatch):
    cmd, review = command()
    before = config.CONFIG_PATH.read_bytes()
    original = config.write_provider_metadata
    monkeypatch.setattr(config, "write_provider_metadata", lambda *_a: (_ for _ in ()).throw(OSError("synthetic storage failure")))
    with pytest.raises(config.ProviderConfigError, match="subscription_options_unconfirmed"):
        execute(cmd, review)
    assert config.CONFIG_PATH.read_bytes() == before
    monkeypatch.setattr(config, "write_provider_metadata", original)
    with pytest.raises(config.ProviderConfigError, match="operation_uncertain"):
        execute(cmd, review)
    assert config.CONFIG_PATH.read_bytes() == before


def test_published_receipt_recovery_is_passive_then_completes_original_only(store, monkeypatch):
    cmd, review = command()
    original = admissions.complete_command
    monkeypatch.setattr(admissions, "complete_command", lambda *_a: (_ for _ in ()).throw(OSError("synthetic receipt failure")))
    with pytest.raises(config.ProviderConfigError, match="subscription_options_unconfirmed"):
        execute(cmd, review)
    before = config.CONFIG_PATH.read_bytes()
    row = controls.read_options_receipt(owner_id="synthetic-owner", command_id=cmd["command_id"], validate=lambda: None)
    assert row["published"] and row["status"] == "completed"
    assert controls.read_options_receipt(owner_id="other-owner", command_id=cmd["command_id"], validate=lambda: None) is None
    assert config.CONFIG_PATH.read_bytes() == before
    monkeypatch.setattr(admissions, "complete_command", original)
    assert execute(cmd, review)["status"] == "completed"
    assert config.CONFIG_PATH.read_bytes() == before


def test_canonical_client_id_late_authority_denial_rolls_back(store):
    before = config.CONFIG_PATH.read_bytes()
    calls = 0
    def validate():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ValueError("revoked")
    with pytest.raises(ValueError, match="revoked"):
        xai_oauth.save_xai_oauth_client_id("synthetic-client", expected_revision=controls.read_options().revision, validate=validate)
    assert config.CONFIG_PATH.read_bytes() == before


def test_cold_options_read_creates_nothing(tmp_path):
    cold = tmp_path / "cold-options"
    code = """
from pathlib import Path
import os,sys
from row_bot.application.subscription_options import read_options
assert read_options().runtime_state == 'unknown'
assert 'row_bot.api_keys' not in sys.modules
assert not Path(os.environ['ROW_BOT_DATA_DIR']).exists()
"""
    result = subprocess.run([sys.executable, "-c", code], env={**os.environ, "ROW_BOT_DATA_DIR": str(cold)}, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
