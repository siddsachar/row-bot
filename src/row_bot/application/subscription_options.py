"""Saved xAI OAuth client options, each change reviewed.

Another app's sign-in on this computer (the Codex CLI's) is never referenced: Row-Bot's chats
can't use it, so ChatGPT is signed in to in Row-Bot (V3).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
import os
import re

from row_bot.providers.config import (
    ProviderConfigError, load_provider_config, provider_config_revision, provider_config_transaction,
)
from row_bot.runtime import admissions

COMMANDS = {
    "client_id_save": "provider.subscription.client_id.save",
    "client_id_reset": "provider.subscription.client_id.reset",
}


@dataclass(frozen=True)
class SubscriptionOptionsSnapshot:
    schema_version: int
    revision: str
    xai_client_id_source: str
    xai_saved_client_id: str | None
    xai_default_available: bool
    runtime_state: str = "unknown"


def _client_id(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._~:+/=-]{1,512}", value):
        raise ProviderConfigError("invalid_subscription_options")
    return value


def read_options(*, validate: Callable[[], None] = lambda: None) -> SubscriptionOptionsSnapshot:
    validate()
    from row_bot.providers import xai_oauth
    cfg = load_provider_config(strict=True)
    providers = cfg.get("providers", {})
    entry = providers.get("xai_oauth", {})
    saved = xai_oauth._client_id_override_from_entry(entry)
    try:
        saved = _client_id(saved) if saved else None
    except ProviderConfigError:
        saved = None
    environment = bool(os.environ.get(xai_oauth.ROW_BOT_XAI_OAUTH_CLIENT_ID_ENV, "").strip())
    default = bool(xai_oauth.xai_oauth_default_client_id())
    result = SubscriptionOptionsSnapshot(1, provider_config_revision(cfg),
        "environment" if environment else "override" if saved else "default" if default else "missing",
        saved, default)
    validate()
    return result


def _intent(provider_id: str, revision: str, operation: str, value: str | None) -> dict:
    if operation not in COMMANDS or provider_id != "xai_oauth":
        raise ProviderConfigError("invalid_subscription_options")
    if operation == "client_id_save":
        value = _client_id(value)
        from row_bot.providers.xai_oauth import _is_placeholder_xai_oauth_client_id
        if _is_placeholder_xai_oauth_client_id(value):
            raise ProviderConfigError("invalid_subscription_options")
    elif value is not None:
        raise ProviderConfigError("invalid_subscription_options")
    return {"provider_id": provider_id, "provider_revision": revision, "operation": operation, "value": value}


def review_options(provider_id: str, provider_revision: str, operation: str, value: str | None = None, *,
                   validate: Callable[[], None]) -> dict:
    intent = _intent(provider_id, provider_revision, operation, value)
    snapshot = read_options(validate=validate)
    if snapshot.revision != provider_revision:
        raise ProviderConfigError("revision_conflict")
    validate()
    return {**intent, "action_digest": admissions.keyed_digest(intent)}


def execute_options(*, owner_id: str, key: str, command: dict, validate: Callable[[], None],
                    validate_review: Callable[[dict], None]) -> dict:
    payload = command.get("payload")
    operation = next((name for name, kind in COMMANDS.items() if command.get("type") == kind), None)
    if not isinstance(payload, dict) or operation is None:
        raise ProviderConfigError("invalid_command")
    intent = _intent(payload.get("provider_id"), payload.get("provider_revision"), operation, payload.get("value"))
    provider = intent["provider_id"]
    proof = {"owner_id": owner_id, "key": key, "command_id": command["command_id"]}
    with provider_config_transaction():
        validate()
        try:
            replay = admissions.claim_command(owner_id, key, command, f"subscription_options:{provider}")
        except admissions.AdmissionError as exc:
            cfg = load_provider_config(strict=True)
            if str(exc) != "operation_uncertain" or cfg.get("providers", {}).get(provider, {}).get("subscription_options_command") != proof:
                raise ProviderConfigError(str(exc)) from None
            from row_bot.application.provider_settings_commands import invalidate_provider_runtime
            invalidate_provider_runtime()
            replay = {"command_id": command["command_id"], "status": "completed", "options": asdict(read_options(validate=validate))}
            admissions.complete_command(owner_id, key, replay)
        if replay is not None:
            validate()
            return {**replay, "options": asdict(read_options(validate=validate))}
        try:
            reviewed = review_options(provider, intent["provider_revision"], operation, intent["value"], validate=validate)
            validate_review(reviewed)
        except Exception:
            admissions.reject_command(owner_id, key, "subscription_options_review_invalid")
            raise ProviderConfigError("subscription_options_review_invalid") from None
        def authority() -> None:
            current = review_options(provider, intent["provider_revision"], operation, intent["value"], validate=validate)
            validate_review(current)
            if current != reviewed:
                raise ProviderConfigError("subscription_options_review_invalid")
        try:
            from row_bot.providers import xai_oauth
            kwargs = {"expected_revision": intent["provider_revision"], "validate": authority, "command_proof": proof}
            if operation == "client_id_save":
                xai_oauth.save_xai_oauth_client_id(intent["value"], **kwargs)
            else:
                xai_oauth.clear_xai_oauth_client_id_override(**kwargs)
            from row_bot.application.provider_settings_commands import invalidate_provider_runtime
            invalidate_provider_runtime()
            result = {"command_id": command["command_id"], "status": "completed", "options": asdict(read_options(validate=validate))}
            admissions.complete_command(owner_id, key, result)
            validate()
            return result
        except ProviderConfigError:
            raise
        except Exception:
            raise ProviderConfigError("subscription_options_unconfirmed") from None


def read_options_receipt(*, owner_id: str, command_id: str, validate: Callable[[], None]) -> dict | None:
    validate()
    row = admissions.read_command_metadata(owner_id, command_id)
    if row is None or row["type"] not in COMMANDS.values() or row["target"] != "subscription_options:xai_oauth":
        validate()
        return None
    provider = row["target"].removeprefix("subscription_options:")
    cfg = load_provider_config(strict=True)
    published = cfg.get("providers", {}).get(provider, {}).get("subscription_options_command") == {"owner_id": owner_id, "key": row["key"], "command_id": command_id}
    result = {"command_id": command_id, "status": "completed" if row["status"] == "completed" or published else "rejected" if row["status"] == "rejected" else "uncertain",
        "published": published, "options": asdict(read_options(validate=validate))}
    validate()
    return result
