"""A sign-in Row-Bot replaced but couldn't delete stays in the keychain with nothing naming it: what clears it, and what
is never deleted. The keychain is a fake in memory; nothing here reads, lists or changes the real one."""
# ruff: noqa: F811 -- shared isolated fixtures
import json
import shutil
import sys
import threading
from pathlib import Path
from types import ModuleType, SimpleNamespace
from uuid import uuid4

import pytest

from row_bot import secret_store
from row_bot.application import capability_configuration_controls as controls
from row_bot.application import left_sign_ins
from row_bot.mcp_client import auth, config, kept_settings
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


def test_after_start_a_replaced_sign_in_of_an_app_still_set_up_is_deleted(keychain, caplog):
    """Row-Bot stopped after the settings named the new sign-in and before it deleted the old one."""
    replaced, current = entry(), entry()
    write({"Notes": app(current)})
    with caplog.at_level("INFO"):
        left_sign_ins.clear_replaced_in_background().join(10)
    assert keychain.entries() == {current}
    assert "Deleted 1 replaced app sign-in(s)" in caplog.text and replaced not in caplog.text
    assert "synthetic" not in caplog.text and "Notes" not in caplog.text


def test_a_sign_in_the_keychain_refused_to_delete_goes_at_the_next_start(keychain):
    replaced, current = entry(), entry()
    write({"Notes": app(current)})
    keychain.refuses = True
    assert left_sign_ins.clear_replaced() == 0 and keychain.entries() == {replaced, current}
    keychain.refuses = False
    assert left_sign_ins.clear_replaced() == 1 and keychain.entries() == {current}


def test_a_later_start_does_not_ask_the_keychain_about_what_it_already_cleared(keychain, monkeypatch):
    _, current = entry(), entry()
    write({"Notes": app(current)})
    assert left_sign_ins.clear_replaced() == 1
    monkeypatch.setattr(keychain, "get_password", lambda *_: pytest.fail("asked again"))
    assert left_sign_ins.clear_replaced() == 0


@pytest.mark.parametrize("added_again", [True, False])
def test_a_start_leaves_a_sign_in_kept_when_its_app_was_removed(keychain, added_again):
    kept = entry()
    write({"Notes": app(kept)})
    remove(delete=False)
    if added_again:
        write({"Notes": app()})
    assert left_sign_ins.clear_replaced() == 0 and keychain.entries() == {kept}


def test_a_start_leaves_what_is_in_use_pasted_or_not_recorded(keychain, monkeypatch):
    from row_bot.plugins import state
    current, shared, childs, pasted, unrecorded = entry(), entry(), entry(), entry(key=True), entry(recorded=False)
    secret_store.set_secret("OPENAI_API_KEY", "synthetic")  # A provider's.
    write({"Notes": app(current), "Copy": app(shared)})
    monkeypatch.setattr(state, "_environment_state_document",
                        lambda: {"kit": {"mcp": {"notes": {"auth": app(childs)["auth"]}}}})
    assert left_sign_ins.clear_replaced() == 0
    assert keychain.entries() == {current, shared, childs, pasted, unrecorded}
    assert secret_store.get_secret("OPENAI_API_KEY") == "synthetic"


def test_a_start_finishes_deleting_a_plugins_data(keychain, monkeypatch):
    from row_bot.plugins import state
    replaced = entry(target={"kind": "plugin", "plugin_id": "kit", "server_key": "notes"})
    monkeypatch.setattr(state, "_environment_state_document", lambda: {"kit": {"package": {"removed": True, "purged": True}}})
    assert replaced in keychain.entries() and left_sign_ins.clear_replaced() == 1 and not keychain.entries()


@pytest.mark.parametrize("removed", [True, False])
def test_a_start_clears_a_plugins_replaced_sign_in_only_while_the_plugin_is_there(keychain, monkeypatch, removed):
    from row_bot.plugins import state
    kit = {"kind": "plugin", "plugin_id": "kit", "server_key": "notes"}
    replaced, current = entry(target=kit), entry(target=kit)
    monkeypatch.setattr(state, "_environment_state_document", lambda: {
        "kit": {"package": {"removed": removed}, "mcp": {"notes": {"auth": app(current)["auth"]}}}})
    left_sign_ins.clear_replaced()
    assert keychain.entries() == ({replaced, current} if removed else {current})


@pytest.mark.parametrize("doubt", ["a sign-in is in progress", "a change waits to be recovered", "malformed", "damaged",
                                   "missing", "plugins can't be read"])
def test_with_any_doubt_about_the_settings_a_start_deletes_nothing(keychain, monkeypatch, doubt):
    from row_bot.plugins import state
    replaced, current = entry(), entry()
    write({"Notes": app(current)})
    command_id = str(uuid4())
    if doubt == "a sign-in is in progress":
        admissions.claim_command("owner", command_id, {"command_id": command_id, "type": "mcp.auth.start"}, "settings:mcp")
    elif doubt == "a change waits to be recovered":
        admissions.claim_command("owner", command_id, {"command_id": command_id, "type": "mcp.configuration.save"}, "settings:mcp")
        admissions._RUNNING.clear()
        admissions.close_leftovers()  # As at the next start: nothing runs it, and nobody knows how it ended.
    elif doubt == "malformed":
        write({"Notes": app(current), "Broken": {**app(), "auth": "synthetic"}})
    elif doubt == "damaged":
        config.CONFIG_PATH.write_text('{"servers": {', encoding="utf-8")
    elif doubt == "missing":
        config.CONFIG_PATH.unlink()
    else:
        def unreadable():
            raise ValueError("environment_state_unavailable")
        monkeypatch.setattr(state, "_environment_state_document", unreadable)
    assert left_sign_ins.clear_replaced() == 0 and keychain.entries() == {replaced, current}


def _copy_of_settings(kind, ref):
    """Something besides the settings in use that still names a sign-in: what undoes it."""
    data = config.CONFIG_PATH.parent
    if kind == "an unfinished setup":
        plan = str(uuid4())
        admissions.claim_command("owner", plan, {"command_id": plan, "type": "integrations.plan"}, "integrations:plan:a:notes")
        admissions.command_progress("owner", plan, {"command_id": plan, "plan": {"_private": {"sign_in": ref}}})
        return lambda: admissions.complete_command("owner", plan, {"command_id": plan})
    path = data / {"the profile a restore set aside": "before-restore-20261225-090000/mcp_servers.json",
                   "its plugins": "before-restore-20261225-090000/plugin_state.json",
                   "a copy that profile kept": f"before-restore-20261225-090000/.row-bot-edit-recovery/{uuid4()}/previous",
                   "a restore waiting for the next start": ".restore-pending/files/mcp_servers.json",
                   "what a save replaced": f".row-bot-edit-recovery/{uuid4()}/previous",
                   "a copy made by hand": "mcp_servers.json.bak",
                   "a backup an import made": "migration-backups/20261225/mcp_servers.json"}[kind]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"servers": {"Notes": app(ref)}}), encoding="utf-8")
    return path.unlink


@pytest.mark.parametrize("kind", ["the profile a restore set aside", "its plugins", "a copy that profile kept",
    "a restore waiting for the next start", "what a save replaced", "a copy made by hand", "a backup an import made",
    "an unfinished setup"])
def test_a_start_leaves_a_sign_in_that_something_the_person_can_go_back_to_names(keychain, kind):
    named, _replaced, current = entry(), entry(), entry()
    write({"Notes": app(current)})
    gone = _copy_of_settings(kind, named)
    assert left_sign_ins.clear_replaced() == 1 and keychain.entries() == {named, current}
    gone()
    assert left_sign_ins.clear_replaced() == 1 and keychain.entries() == {current}


@pytest.mark.parametrize("problem", ["can't be read", "its folder can't be opened", "is far too big"])
def test_a_start_deletes_nothing_while_a_copy_of_the_settings_is_in_doubt(keychain, monkeypatch, problem):
    replaced, current = entry(), entry()
    write({"Notes": app(current)})
    _copy_of_settings("the profile a restore set aside", uuid4().hex)
    with monkeypatch.context() as doubt:
        if problem == "is far too big":
            doubt.setattr(kept_settings, "_COPY_BYTES", 10)
        else:
            name = "read_bytes" if problem == "can't be read" else "iterdir"
            real = getattr(Path, name)

            def refused(path):
                if "before-restore" in str(path):
                    raise PermissionError("synthetic")
                return real(path)
            doubt.setattr(Path, name, refused)
        assert left_sign_ins.clear_replaced() == 0 and keychain.entries() == {replaced, current}
    assert left_sign_ins.clear_replaced() == 1


def test_after_a_restore_the_sign_in_of_the_profile_it_set_aside_stays(keychain):
    """A backup from before the app's sign-in: the person can still go back to the profile the restore set aside."""
    from row_bot import profile_restore
    data = config.CONFIG_PATH.parent
    _replaced, current = entry(), entry()
    write({"Notes": app(current)})
    staged = data / profile_restore.PENDING_DIR / "files"
    staged.mkdir(parents=True)
    (staged / "mcp_servers.json").write_text(json.dumps({"servers": {"Notes": app()}}), encoding="utf-8")
    admissions.read_completed_commands("mcp.auth.start")
    shutil.copy(data / "tasks.db", staged / "tasks.db")
    (data / profile_restore.PENDING_MARKER).write_text("{}", encoding="utf-8")
    assert profile_restore.apply_pending(data)["status"] == "applied"
    config._config_cache = None
    assert left_sign_ins.clear_replaced() == 1 and keychain.entries() == {current}


def _remove_in_doubt(delete):
    """Remove Notes while a plugin's change is unfinished, which ends after it: what it couldn't clear stays."""
    command_id = str(uuid4())
    admissions.claim_command("owner", command_id, {"command_id": command_id, "type": "plugin.lifecycle.update"},
                             "settings:plugin:lifecycle:kit")
    assert remove(delete=delete).first["status"] == "completed"
    admissions.complete_command("owner", command_id, {"command_id": command_id})


def test_a_start_finishes_a_remove_that_left_sign_ins_while_the_settings_were_in_doubt(keychain):
    replaced, pasted, current = entry(), entry(key=True), entry()
    write({"Notes": app(current)})
    _remove_in_doubt(delete=True)
    assert keychain.entries() == {replaced, pasted}
    assert left_sign_ins.clear_replaced() == 1 and keychain.entries() == {pasted}  # Never a pasted key at a start.


@pytest.mark.parametrize("record", ["kept", "doesn't say", "kept after deleting"])
def test_a_start_leaves_a_removed_apps_sign_ins_unless_its_latest_remove_was_to_delete_them(keychain, record):
    replaced = entry()
    if record == "kept after deleting":  # It stayed then too; the later choice is the one that counts.
        write({"Notes": app()})
        _remove_in_doubt(delete=True)
    current = entry()
    write({"Notes": app(current)})
    _remove_in_doubt(delete=False)
    if record == "doesn't say":
        with admissions.transaction() as conn:
            conn.execute("UPDATE client_commands SET result_json=replace(replace(result_json,'\"delete_credentials\"','\"a\"'),"
                         "'\"credential_refs\"','\"b\"') WHERE type='mcp.configuration.save'")
    assert left_sign_ins.clear_replaced() == 0 and keychain.entries() == {replaced, current}


def test_a_start_leaves_a_sign_in_made_after_the_remove_that_was_to_delete_earlier_ones(keychain):
    """Added and signed in to again since, then taken out of the settings some other way: nobody asked to delete that."""
    write({"Notes": app(entry())})
    remove(delete=True)
    later = entry()
    write({})
    assert left_sign_ins.clear_replaced() == 0 and keychain.entries() == {later}


def test_a_key_a_start_left_still_goes_when_its_app_is_removed(keychain, monkeypatch):
    pasted, current = entry(key=True), entry()
    write({"Notes": app(current)})
    assert left_sign_ins.clear_replaced() == 0 and keychain.entries() == {pasted, current}
    with monkeypatch.context() as quiet:
        quiet.setattr(keychain, "get_password", lambda *_: pytest.fail("a later start read the pasted key again"))
        assert left_sign_ins.clear_replaced() == 0
    remove()
    assert not keychain.entries()


def test_a_start_leaves_the_sign_ins_of_an_app_that_is_no_longer_set_up(keychain):
    gone, _replaced = entry("Gone"), entry()
    write({"Notes": app()})
    assert left_sign_ins.clear_replaced() == 1 and keychain.entries() == {gone}


def test_settings_that_go_missing_part_way_end_it_there(keychain, monkeypatch):
    entry()
    second = entry("Calendar")
    write({"Notes": app(), "Calendar": app()})
    delete = keychain.delete_password

    def vanish(*args):
        config.CONFIG_PATH.unlink(missing_ok=True)
        delete(*args)
    monkeypatch.setattr(keychain, "delete_password", vanish)
    assert left_sign_ins.clear_replaced() == 1 and keychain.entries() == {second}


def test_a_start_never_touches_a_keychain_that_is_not_open(keychain, monkeypatch):
    replaced, current = entry(), entry()
    write({"Notes": app(current)})
    with monkeypatch.context() as locked:
        locked.setattr(secret_store, "opens_without_asking", lambda: False)
        for name in ("get_password", "delete_password", "set_password"):
            locked.setattr(keychain, name, lambda *_: pytest.fail("a locked keychain was asked"))
        assert left_sign_ins.clear_replaced() == 0
    assert keychain.entries() == {replaced, current}
    assert left_sign_ins.clear_replaced() == 1  # Open at the next start.


def test_start_up_does_not_wait_for_a_slow_keychain(keychain, monkeypatch):
    replaced = entry()
    release, asked = threading.Event(), threading.Event()
    read = keychain.get_password

    def slow(*args):
        asked.set()
        release.wait(20)
        return read(*args)
    monkeypatch.setattr(keychain, "get_password", slow)
    thread = left_sign_ins.clear_replaced_in_background()
    try:
        assert asked.wait(10) and thread.is_alive() and thread.daemon  # Returned while it still waits.
    finally:
        release.set()
        thread.join(10)
    assert replaced not in keychain.entries()


def _system_keychain(monkeypatch, platform, *kinds):
    """This computer's keychain, as fakes: the real one is never loaded."""
    monkeypatch.delenv("ROW_BOT_TEST_MODE", raising=False)
    monkeypatch.setattr(secret_store, "_backend_override", None)
    monkeypatch.setattr(secret_store.sys, "platform", platform)
    backends = [type("Keyring", (), {"__module__": "keyring.backends." + kind})() for kind in kinds]
    fake = ModuleType("keyring")
    fake.get_keyring = lambda: SimpleNamespace(backends=backends) if len(backends) > 1 else backends[0]
    monkeypatch.setitem(sys.modules, "keyring", fake)


@pytest.mark.parametrize("answer, status, opens", [(0, 1 | 2 | 4, True), (0, 2 | 4, False), (-25307, 0, False)])
def test_a_locked_mac_keychain_is_known_without_asking_the_person(monkeypatch, answer, status, opens):
    import ctypes

    def get_status(_keychain, found):
        found._obj.value = status
        return answer
    monkeypatch.setattr(ctypes, "CDLL", lambda path: SimpleNamespace(SecKeychainGetStatus=get_status))
    _system_keychain(monkeypatch, "darwin", "macOS")
    assert secret_store.opens_without_asking() is opens


@pytest.mark.parametrize("locked", [True, False, None])
def test_a_locked_linux_keychain_is_known_without_asking_the_person(monkeypatch, locked):
    def collection(_connection):
        if locked is None:
            raise LookupError("no default collection")
        return SimpleNamespace(is_locked=lambda: locked, unlock=lambda: pytest.fail("asked the person"))
    fake = ModuleType("secretstorage")
    fake.dbus_init, fake.Collection = lambda: SimpleNamespace(close=lambda: None), collection
    monkeypatch.setitem(sys.modules, "secretstorage", fake)
    _system_keychain(monkeypatch, "linux", "SecretService", "libsecret")
    assert secret_store.opens_without_asking() is (locked is False)


@pytest.mark.parametrize("kind, server_key, opens", [("fail", False, False), ("fail", True, True), ("kwallet", True, False)])
def test_without_a_keychain_only_a_servers_own_store_is_open(monkeypatch, kind, server_key, opens):
    monkeypatch.setattr(secret_store, "persistent_server_store_configured", lambda: server_key)
    _system_keychain(monkeypatch, "linux", kind)
    assert secret_store.opens_without_asking() is opens
