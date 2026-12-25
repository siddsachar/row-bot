"""A sign-in Row-Bot replaced but couldn't delete stays in the keychain with nothing naming it: what clears it, and what
is never deleted. The keychain is a fake in memory; nothing here reads, lists or changes the real one."""
# ruff: noqa: F811 -- shared isolated fixtures
import json
from uuid import uuid4

import pytest

from row_bot import secret_store
from row_bot.application import capability_configuration_controls as controls
from row_bot.application import left_sign_ins
from row_bot.mcp_client import auth, config
from row_bot.runtime import admissions
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401
from tests.subsystem.plugins.conftest import MemoryKeyring

pytestmark = pytest.mark.platform
URL = "https://mcp.fake.example/mcp"


class Keychain(MemoryKeyring):
    """In memory; ``refuses`` makes every delete fail, as a keychain that says no."""
    refuses = False

    def delete_password(self, service, account):
        if self.refuses:
            raise OSError("synthetic refusal")
        super().delete_password(service, account)

    def entries(self):
        """The sign-ins it holds, by reference (each is an index and its parts)."""
        return {account.split(":")[1] for _, account in self.values if account.startswith("mcp_connections:")}


@pytest.fixture
def keychain(owner, monkeypatch):
    from row_bot.plugins import state
    monkeypatch.setattr(state, "_environment_state_document", lambda: {})
    fake = Keychain()
    secret_store._set_backend_for_tests(fake)
    write({"Notes": app()})
    yield fake
    secret_store._set_backend_for_tests(None)


def app(ref=None, url=URL, **fields):
    cfg = {"enabled": False, "transport": "streamable_http", "url": url, "source": {"marketplace": "custom"}, **fields}
    if ref:
        cfg["auth"] = {"mode": "oauth", "credential_ref": ref, "binding": auth.binding("Notes", cfg), "label": "Notes",
                       "operation_id": str(uuid4())}
    return cfg


def write(servers):
    config.CONFIG_PATH.write_text(json.dumps({"enabled": False, "servers": servers}), encoding="utf-8")
    config._config_cache = None


def entry(name="Notes", *, target=None, key=False, cfg=None, recorded=True):
    """A sign-in (or, with ``key``, a pasted key) an earlier sign-in to ``name`` saved and recorded: its reference."""
    ref, command_id = uuid4().hex, str(uuid4())
    held = {"values": {"api_key": "synthetic"}} if key else {"tokens": {"access_token": "synthetic", "token_type": "Bearer"}}
    auth.write_credentials(ref, {"binding": auth.binding(name, cfg or app()), **held})
    if recorded:
        server_id = controls._server_id(name)
        admissions.claim_command("owner", command_id, {"command_id": command_id, "type": "mcp.auth.start"}, "settings:mcp")
        admissions.complete_command("owner", command_id, {"command_id": command_id, "server_id": server_id,
            "state": "signed_in", "_mcp_auth": {"target": target, "server_id": server_id, "credential_ref": ref}})
    return ref


def remove(name="Notes", *, delete=True, command_id=None):
    """Remove an app, with or without "Also delete saved keys and data"."""
    command_id = command_id or str(uuid4())
    page = controls.read_mcp_configuration()
    intent = {"operation": "delete", "server_id": controls._server_id(name), "delete_credentials": delete}
    command = {"type": "mcp.configuration.save", "command_id": command_id, "expected_revision": "0",
               "payload": {"configuration_revision": page.revision, "intent": intent}}

    def execute():
        return controls.execute_mcp_configuration_command(owner_id="owner", key=command_id, command=command,
                                                          validate=lambda: None, validate_review=lambda _: None)
    execute.first = execute()
    return execute


def test_removing_an_app_with_its_saved_keys_deletes_every_sign_in_recorded_for_it(keychain):
    """The old sign-in stayed in the keychain when Row-Bot stopped before deleting it, even after Remove was asked to
    delete everything saved for the app."""
    replaced, older, current = entry(), entry(cfg=app(url=URL + "/readonly")), entry()
    other = entry("Calendar")
    write({"Notes": app(current), "Calendar": app()})
    assert keychain.entries() == {replaced, older, current, other}
    assert remove().first["status"] == "completed"
    assert keychain.entries() == {other}  # Another app's is not this Remove's to delete.


def test_removing_an_app_and_keeping_its_keys_deletes_none(keychain):
    replaced, current = entry(), entry()
    write({"Notes": app(current)})
    assert remove(delete=False).first["status"] == "completed"
    assert keychain.entries() == {replaced, current}


def test_a_sign_in_any_connection_still_names_is_never_deleted(keychain, monkeypatch):
    from row_bot.plugins import state
    shared, childs, current = entry(), entry(), entry()
    write({"Notes": app(current), "Copy": app(shared)})
    monkeypatch.setattr(state, "_environment_state_document",
                        lambda: {"kit": {"mcp": {"notes": {"auth": app(childs)["auth"]}}}})
    remove()
    assert keychain.entries() == {shared, childs}


@pytest.mark.parametrize("signed_in", [True, False])
def test_a_replaced_key_pasted_for_the_app_goes_with_it(keychain, signed_in):
    """The toggle says "Also delete saved keys and data"; whether the app has a sign-in now doesn't matter."""
    entry(key=True)
    write({"Notes": app(entry() if signed_in else None)})
    assert remove().first["status"] == "completed" and not keychain.entries()


def test_a_key_pasted_for_another_app_or_address_and_what_no_sign_in_recorded_stay(keychain):
    elsewhere = entry(key=True, cfg=app(url="https://other.fake.example/mcp"))
    others, unrecorded, current = entry("Calendar", key=True), entry(recorded=False), entry()
    secret_store.set_secret("OPENAI_API_KEY", "synthetic")  # A provider's.
    secret_store.set_secret("telegram", "synthetic", namespace="channels")
    write({"Notes": app(current), "Calendar": app()})
    remove()
    assert keychain.entries() == {elsewhere, others, unrecorded}
    assert secret_store.get_secret("OPENAI_API_KEY") and secret_store.get_secret("telegram", namespace="channels")


@pytest.mark.parametrize("same_app", [True, False])
def test_a_sign_in_kept_at_an_earlier_remove_goes_only_with_the_same_app(keychain, same_app):
    """Removed and kept, added again, then removed with its keys. Another app under that name never takes it along."""
    kept = entry()
    write({"Notes": app(kept)})
    remove(delete=False)
    again = app() if same_app else app(url="https://other.fake.example/mcp")
    current = entry(cfg=again)
    write({"Notes": {**again, "auth": {**app(current)["auth"], "binding": auth.binding("Notes", again)}}})
    remove()
    assert keychain.entries() == (set() if same_app else {kept})


@pytest.mark.parametrize("doubt", ["another change is unfinished", "an app's settings are malformed", "plugins can't be read"])
def test_with_any_doubt_about_the_settings_nothing_left_behind_is_deleted(keychain, monkeypatch, doubt):
    from row_bot.plugins import state
    replaced = entry()
    servers = {"Calendar": app()}  # Notes itself is removed by now.
    if doubt.startswith("an app"):
        servers["Broken"] = {**app(), "auth": {"mode": "oauth", "credential_ref": "not a reference"}}
    write(servers)
    if doubt.startswith("another"):
        command_id = str(uuid4())
        admissions.claim_command("owner", command_id, {"command_id": command_id, "type": "plugin.lifecycle.update"},
                                 "settings:plugin:lifecycle:kit")
    if doubt.startswith("plugins"):
        def unreadable():
            raise ValueError("environment_state_unavailable")
        monkeypatch.setattr(state, "_environment_state_document", unreadable)
    left_sign_ins.delete_for_removed_app(command_id=str(uuid4()), server_id=controls._server_id("Notes"))
    assert keychain.entries() == {replaced}


def test_a_keychain_that_refuses_leaves_the_remove_unfinished_and_retry_deletes_it(keychain, caplog):
    replaced = entry()
    write({"Notes": app()})  # Nothing else saved: only the one left behind.
    keychain.refuses = True
    execute = remove()
    assert execute.first["mcp_configuration"]["code"] == "mcp_cleanup_incomplete" and keychain.entries() == {replaced}
    keychain.refuses = False
    assert execute()["status"] == "completed" and not keychain.entries()
    assert replaced not in caplog.text and "synthetic" not in caplog.text


def test_an_entry_that_cannot_be_read_stays_and_never_blocks_the_remove(keychain):
    broken, current = entry(), entry()
    for service, account in [k for k in keychain.values if k[1].startswith(f"mcp_connections:{broken}:")]:
        del keychain.values[service, account]
    write({"Notes": app(current)})
    assert remove().first["status"] == "completed" and keychain.entries() == {broken}


def test_removing_a_plugin_with_its_data_deletes_the_sign_ins_recorded_for_its_apps(keychain, monkeypatch):
    from row_bot.plugins import state
    kit, other = ({"kind": "plugin", "plugin_id": name, "server_key": "notes"} for name in ("kit", "other"))
    replaced, current, others, own = entry(target=kit), entry(target=kit), entry(target=other), entry()
    monkeypatch.setattr(state, "_environment_state_document",
                        lambda: {"kit": {"mcp": {"notes": {"auth": app(current)["auth"]}}}})
    left_sign_ins.delete_for_removed_app(command_id=str(uuid4()), plugin_id="kit")
    assert keychain.entries() == {current, others, own}  # The current one goes with the plugin's own data.
    assert replaced not in keychain.entries()
