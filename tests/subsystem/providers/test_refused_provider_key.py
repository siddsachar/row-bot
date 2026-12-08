"""A provider that refuses its saved key says so in Settings › Models, Needs you and the pickers (T10, O3, O4).

The owner's OpenCode Zen and Go keys were refused (401) at every model-list read, and Settings went on
showing both as Connected. Fake HTTP only: the provider's answers are scripted here.
"""
from __future__ import annotations

import httpx
import pytest

import row_bot.models as models
from row_bot import api_keys, secret_store, status_checks
from row_bot.application import client_diagnosis
from row_bot.providers import auth_store, capability_catalog, config, live_settings, model_catalog
from row_bot.providers import model_catalog_cache as cache
from row_bot.providers import status as provider_status_module
from row_bot.providers.opencode import opencode_models_url
from tests.subsystem.providers.test_opencode_first_class_provider import _native_opencode_registry

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

ZEN = "opencode_zen"
# The real one: tests/conftest.py stubs it for every test (a connection would refresh a catalog in the background).
CONNECTION_CHANGED = cache.provider_connection_changed


class MemorySecrets(dict):
    def get_password(self, service, account):
        return self.get((service, account))

    def set_password(self, service, account, value):
        self[service, account] = value

    def delete_password(self, service, account):
        self.pop((service, account), None)


@pytest.fixture
def zen(tmp_path, monkeypatch):
    """OpenCode Zen with a saved key, and its gateway answering as ``answer["status"]`` says."""
    monkeypatch.setattr(secret_store, "_backend_override", MemorySecrets())
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(cache, "CATALOG_CACHE_PATH", tmp_path / "model_catalog_cache.json")
    monkeypatch.setattr(api_keys, "KEYS_PATH", tmp_path / "api_keys.json")
    monkeypatch.setattr(api_keys, "_session_keys", {})
    monkeypatch.setattr(auth_store, "_session_provider_secrets", {})
    for name in auth_store.PROVIDER_API_KEY_ENV.values():
        monkeypatch.delenv(name, raising=False)
    original_cache = dict(models._cloud_model_cache)
    monkeypatch.setattr(models, "_save_cloud_cache", lambda: None)
    monkeypatch.setattr(models, "fetch_context_catalog", lambda: None)
    monkeypatch.setattr(models, "get_current_model", lambda: "")
    monkeypatch.setattr(capability_catalog, "refresh", lambda: None)
    monkeypatch.setattr(models, "_fetch_opencode_registry_payload", _native_opencode_registry)
    monkeypatch.setattr(cache, "_refresh_ollama_rows", lambda: [])
    # Every other provider is not connected: only OpenCode Zen's row is read for real.
    real_status = provider_status_module.provider_status
    monkeypatch.setattr(provider_status_module, "provider_status", lambda provider_id, **how: (
        real_status(provider_id, **how) if provider_id == ZEN else {"configured": False}))

    answer = {"status": 401}

    def gateway(url, **_kwargs):
        if url != opencode_models_url(ZEN):
            raise httpx.ConnectError("no other host in this test")
        if answer["status"] == "offline":
            raise httpx.ConnectError("offline")
        return httpx.Response(answer["status"], json={"data": [{"id": "glm-5.1"}]},
                              request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", gateway)
    auth_store.set_provider_secret(ZEN, "api_key", "synthetic-zen-key-1111")
    yield answer
    models._cloud_model_cache.clear()
    models._cloud_model_cache.update(original_cache)


def _refresh() -> None:
    cache.refresh_model_catalog_cache(force=True, provider_id=ZEN)


def _row() -> dict:
    return next(card for card in live_settings.read_live_provider_cards()["providers"] if card["provider_id"] == ZEN)


def _needs_you() -> list[tuple[str, str, str]]:
    return [(result.name, result.status, result.detail) for result in status_checks.check_sign_ins()]


REFUSED = ("OpenCode Console API key", "warn",
           "OpenCode Console refused the API key saved in Row-Bot. Check it in Settings › Models, or save a new one.")


def test_a_refused_key_shows_on_the_provider_row_and_in_needs_you_until_the_provider_takes_it(zen) -> None:
    _refresh()
    row = _row()
    assert row["configured"] is True and row["key_refused"] is True
    assert _needs_you() == [REFUSED]

    zen["status"] = "offline"  # a failed connection says nothing about the key
    _refresh()
    assert _row()["key_refused"] is True

    zen["status"] = 200  # the provider answers: the key is fine after all
    _refresh()
    assert _row()["key_refused"] is False
    assert _needs_you() == []


def test_a_refused_openai_key_is_called_the_openai_api_key_once(zen, monkeypatch) -> None:
    """Its name already ends in "API": the check reads "OpenAI API key", not "OpenAI API API key"."""
    from row_bot.providers import client_status

    monkeypatch.setattr(client_status, "refused_keys", lambda: {"openai": "refused"})
    monkeypatch.setattr(auth_store, "provider_secret_status",
                        lambda provider_id, name="api_key": {"configured": provider_id == "openai",
                                                              "fingerprint": "refused"})

    assert [problem["title"] for problem in provider_status_module.sign_in_problems()] == ["OpenAI API key"]


def test_a_refused_keys_models_cant_be_chosen_and_needs_you_offers_to_check_the_key(zen) -> None:
    _refresh()
    rows = model_catalog.build_saved_model_catalog_rows(
        cloud_cache=dict(models._cloud_model_cache), ollama_rows=[], provider_config={})
    starred = {row.selection_ref for row in rows if row.provider_id == ZEN}  # A starred model stays listed.
    picker = model_catalog.picker_options(model_catalog.project_saved_catalog_readiness(rows), "chat", favourites=starred)
    zen_options = [option for option in picker if option["provider_id"] == ZEN]
    assert zen_options and all(
        not option["available"] and option["reason"] == REFUSED[2] for option in zen_options)

    [(check_id, result)] = status_checks.run_checks((status_checks.check_sign_ins,))
    assert client_diagnosis.fix_for_check(check_id, client_diagnosis._entry(result, network=False)) == {
        "kind": "check_key", "href": "/settings/models?provider=opencode_zen", "target": ZEN,
        "name": "OpenCode Console"}


def test_needs_you_reads_the_key_again_after_a_model_refresh_and_when_the_key_goes(zen, tmp_path, monkeypatch) -> None:
    """O7: a refused key showed in Needs you only at the next 15-minute checks, and stayed after it was removed."""
    from types import SimpleNamespace

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    jobs: dict[str, object] = {}
    monkeypatch.setattr(client_diagnosis, "_scheduler", SimpleNamespace(
        add_job=lambda func, *, id, replace_existing: jobs.update({id: func})))

    def needs_you() -> dict:
        jobs.pop(client_diagnosis.SIGN_INS_JOB)()
        return {item["id"]: item for item in client_diagnosis.read_system_health()["checks"]}

    _refresh()
    refused = needs_you()["sign-in:opencode-zen"]
    assert (refused["detail"], refused["fix"]["kind"]) == (REFUSED[2], "check_key")

    monkeypatch.setattr(cache, "provider_connection_changed", CONNECTION_CHANGED)
    auth_store.delete_provider_secret(ZEN, "api_key")
    cache.provider_connection_changed(ZEN, connected=False)
    assert "sign-in:opencode-zen" not in needs_you()


@pytest.mark.parametrize("status_code", [401, 403])
def test_a_new_key_saved_after_a_refusal_is_not_the_refused_one(zen, status_code) -> None:
    zen["status"] = status_code
    _refresh()
    assert _row()["key_refused"] is True

    auth_store.set_provider_secret(ZEN, "api_key", "synthetic-zen-key-2222")

    assert _row()["key_refused"] is False
    assert _needs_you() == []


def test_a_provider_that_fails_for_another_reason_is_not_said_to_refuse_its_key(zen) -> None:
    zen["status"] = 500
    _refresh()
    assert _row()["key_refused"] is False
    assert _needs_you() == []
