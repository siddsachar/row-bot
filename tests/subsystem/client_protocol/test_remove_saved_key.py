"""Settings › Remove a saved key: gone from the keychain, from memory and from the next request, or it says it isn't."""
# ruff: noqa: F811 -- the shared Settings API fixture.
from __future__ import annotations

import json

import pytest

from row_bot import api_keys, secret_store
from row_bot.application import settings_commands, settings_snapshot
from tests.subsystem.client_protocol.test_settings_snapshot_api import BASE, _execute, _review, api  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

KEY = "synthetic-saved-key-4417"
# The shared fixture fakes the key store; these tests use the real one over a fake keychain.
REAL = (api_keys.set_key, api_keys.remove_key, settings_snapshot._credential_status)
FIELDS = [(page, field, name) for (page, field), name in settings_commands._SECRET_FIELDS.items()
          if name != "CUA_SYSTEM_BINARY_PATH"]


class Keychain(secret_store.MemoryBackend):
    refuses = False

    def delete_password(self, service, account):
        if self.refuses:
            raise OSError("synthetic keychain is locked")
        super().delete_password(service, account)


@pytest.fixture
def keychain(api, tmp_path, monkeypatch):
    backend = Keychain()
    monkeypatch.setattr(secret_store, "_backend_override", backend)
    monkeypatch.setattr(api_keys, "KEYS_PATH", tmp_path / "saved-keys" / "api_keys.json")
    monkeypatch.setattr(api_keys, "DATA_DIR", tmp_path / "saved-keys")
    monkeypatch.setattr(api_keys, "_session_keys", {})
    monkeypatch.setattr(api_keys, "_loaded_keys", {})
    monkeypatch.setattr(api_keys, "set_key", REAL[0])
    monkeypatch.setattr(api_keys, "remove_key", REAL[1])
    monkeypatch.setattr(settings_snapshot, "_credential_status", REAL[2])
    for _page, _field, name in FIELDS:
        monkeypatch.delenv(name, raising=False)
    return backend


def _set(api, page, field, value):
    client, headers, *_ = api
    before = client.get(BASE, headers=headers).json()
    request = {"settings_revision": before["revision"], "page": page, "field": field, "value": value}
    response = _execute(client, headers, request, _review(client, headers, request))
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(("page", "field", "name"), FIELDS, ids=[item[1] for item in FIELDS])
def test_a_removed_key_is_gone_from_the_keychain_and_from_memory(api, keychain, page, field, name):
    assert _set(api, page, field, KEY)["status"] == "completed"
    assert api_keys.get_key(name) == KEY and KEY in keychain._values.values()

    removed = _set(api, page, field, None)

    assert removed["status"] == "completed" and removed["snapshot"]
    assert keychain._values == {}
    assert api_keys.get_key(name) == "" and name not in api_keys._loaded_keys
    assert api_keys.key_status(name)["configured"] is False
    assert name not in api_keys.KEYS_PATH.read_text(encoding="utf-8")


def test_a_keychain_that_refuses_says_so_and_the_key_stays_saved(api, keychain):
    _set(api, "tools", "youcom_search.credential", KEY)
    keychain.refuses = True

    refused = _set(api, "tools", "youcom_search.credential", None)

    assert refused["status"] == "rejected" and refused["snapshot"] is None
    assert refused["action_result"]["message"] == "The key couldn’t be removed. It’s still saved and in use."
    assert api_keys.get_key("YDC_API_KEY") == KEY and api_keys.key_status("YDC_API_KEY")["configured"]
    client, headers, *_ = api
    assert KEY not in json.dumps(refused) + client.get(BASE, headers=headers).text
    keychain.refuses = False
    assert _set(api, "tools", "youcom_search.credential", None)["status"] == "completed"
    assert keychain._values == {} and api_keys.get_key("YDC_API_KEY") == ""


def test_the_next_search_after_a_removal_carries_no_key(api, keychain, monkeypatch):
    from row_bot.tools import youcom_search_tool

    sent = []
    monkeypatch.setattr(youcom_search_tool, "search", lambda query, *, api_key="": sent.append(api_key) or [])
    _set(api, "tools", "youcom_search.credential", KEY)
    youcom_search_tool.YouComSearchTool().execute("synthetic")
    _set(api, "tools", "youcom_search.credential", None)
    youcom_search_tool.YouComSearchTool().execute("synthetic")
    assert sent == [KEY, ""]


def test_a_removed_github_token_is_not_kept_for_the_next_minutes(api, keychain, monkeypatch):
    from row_bot import github_account, github_sign_in

    monkeypatch.setattr(github_sign_in, "saved_token", lambda: "")
    monkeypatch.setattr(github_account, "_github_cli_token", lambda *a, **k: "")
    monkeypatch.delenv("GH_TOKEN", raising=False)
    github_account.clear_github_caches()
    _set(api, "accounts", "github.credential", KEY)
    assert github_account.resolve_github_token(include_cli=False).value == KEY
    _set(api, "accounts", "github.credential", None)
    assert github_account.resolve_github_token(include_cli=False).value == ""
    github_account.clear_github_caches()


def test_a_key_in_the_old_plain_text_file_is_removed_from_it(keychain):
    api_keys.KEYS_PATH.parent.mkdir(parents=True, exist_ok=True)
    api_keys.KEYS_PATH.write_text(json.dumps({"TAVILY_API_KEY": KEY, "YDC_API_KEY": "synthetic-other"}), encoding="utf-8")
    api_keys.remove_key("TAVILY_API_KEY")
    assert KEY not in api_keys.KEYS_PATH.read_text(encoding="utf-8")
    assert api_keys.get_key("TAVILY_API_KEY") == "" and api_keys.get_key("YDC_API_KEY") == "synthetic-other"


def test_a_moved_folders_key_is_not_found_again_under_its_old_place(keychain):
    api_keys.set_key("TAVILY_API_KEY", KEY)
    metadata = json.loads(api_keys.KEYS_PATH.read_text(encoding="utf-8"))
    metadata["service"] = "RowBot:an-older-place"
    api_keys.KEYS_PATH.write_text(json.dumps(metadata), encoding="utf-8")
    keychain._values[("RowBot:an-older-place", "api_keys:TAVILY_API_KEY")] = KEY
    api_keys.remove_key("TAVILY_API_KEY")
    assert api_keys.get_key("TAVILY_API_KEY") == ""
