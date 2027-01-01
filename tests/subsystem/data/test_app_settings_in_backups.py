"""What a backup holds of the apps' settings right after a change, and what a restore brings back of it."""
# ruff: noqa: F811 -- shared isolated fixtures
from __future__ import annotations

import json
import zipfile
from pathlib import Path
from uuid import uuid4

import pytest

from row_bot import profile_restore
from row_bot.application import capability_configuration_controls as controls
from row_bot.application import profile_backup as backup
from row_bot.mcp_client import config, packages
from row_bot.mcp_client.recipe_values import with_recipe_values
from row_bot.plugins.mcp import read_plugin_mcp_child
from row_bot.plugins.portable import package_id
from tests.helpers import install_plans
from tests.subsystem.integrations.test_declared_inputs import SECRET, api, context, declared_server, facts  # noqa: F401
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401
from tests.subsystem.mcp.test_capability_configuration_controls import command, execute, intent
from tests.subsystem.mcp.test_integration_packages import NPM, data, self_contained, tools  # noqa: F401
from tests.subsystem.plugins.conftest import plugin_modules, plugin_modules_at  # noqa: F401
from tests.subsystem.plugins.test_mcp_child_setup import child  # noqa: F401
from tests.subsystem.plugins.test_portable_packages import SOURCE, package

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

TYPED = "k7Qx9vR2mP4tL8wZ3nB6"
WORKING = ".row-bot-edit-recovery"
HTTP = {"transport": "streamable_http", "command": ""}


def _members(archive: Path) -> dict[str, bytes]:
    """Every file of the archive, databases included."""
    with zipfile.ZipFile(archive) as bundle:
        return {name: bundle.read(name) for name in bundle.namelist()}


def _backed_up(data: Path, destination: Path) -> dict[str, bytes]:
    return _members(Path(backup.create_backup(data, destination)["path"]))


def _holding(members: dict[str, bytes], text: str = TYPED) -> list[str]:
    return sorted(name for name, content in members.items() if text.encode() in content or text.encode("utf-16-le") in content)


def typed(**fields) -> dict:
    return intent("Synthetic app", **fields)


def _pasted(**server) -> dict:
    return {"operation": "import", "import_json": json.dumps({"mcpServers": {"Synthetic app": server}})}


@pytest.mark.parametrize("setup", [
    pytest.param(typed(env={"STANDIN_KEY": TYPED}), id="a variable"),
    pytest.param(typed(env={"LOG_PLACE": TYPED}), id="a variable with a plain name"),
    pytest.param(typed(**HTTP, url="https://notes.example.test/mcp", headers={"Authorization": f"Bearer {TYPED}"}), id="a header"),
    pytest.param(typed(**HTTP, url=f"https://notes.example.test/s/{TYPED}/mcp"), id="a link's path"),
    pytest.param(typed(**HTTP, url=f"https://notes.example.test/mcp?api_key={TYPED}&team=7"), id="a link's query"),
    pytest.param(typed(**HTTP, url=f"https://notes.example.test/mcp?q={TYPED}"), id="a link's query with a plain name"),
    pytest.param(typed(**HTTP, url="https://notes.example.test/mcp?pwd=Sesame-open"), id="a link's short password"),
    pytest.param(typed(**HTTP, url=f"https://me:{TYPED}@notes.example.test/mcp"), id="a link's password"),
    pytest.param(typed(**HTTP, url=f"https://notes.example.test/mcp#{TYPED}"), id="a link's end"),
    pytest.param(typed(args=["--api-key", TYPED]), id="after a flag"),
    pytest.param(typed(args=[f"--token={TYPED}"]), id="in a flag"),
    pytest.param(typed(args=["-e", f"NOTES_TOKEN={TYPED}"]), id="in a container's variable"),
    pytest.param(typed(args=["mcp-remote", "https://notes.example.test/mcp", "--header", f"Authorization: Bearer {TYPED}"]),
                 id="in a header flag"),
    pytest.param(typed(args=[f"postgresql://me:{TYPED}@db.example.test/notes"]), id="in a database's address"),
    pytest.param(typed(args=["--header", f"Authorization: Basic a.{TYPED}+b"]), id="in a header flag with a basic sign-in"),
    pytest.param(typed(args=[f"eyJhbGciOi.{TYPED}.c2ln"]), id="in a signed token"),
    pytest.param(typed(args=[f"sk-test-{TYPED}"]), id="a known kind of key"),
    pytest.param(typed(args=[TYPED]), id="alone in the start command"),
    pytest.param(typed(command=f"synthetic --api-key {TYPED}"), id="in the command"),
    pytest.param(_pasted(command="synthetic", args=["--api-key", TYPED], env={"NOTES_KEY": TYPED}), id="a pasted setup"),
    pytest.param(_pasted(url="https://notes.example.test/mcp", headers={"X-Key": TYPED}, apiKey=TYPED,
                         requestInit={"headers": {"Authorization": TYPED}}, extra=[{"token": TYPED}]),
                 id="a pasted setup with fields of its own"),
])
def test_a_backup_made_right_after_an_app_is_set_up_holds_none_of_what_was_typed(owner, tmp_path, setup):
    """No restart in between. Edited once more, so that the file a save replaced had it too."""
    assert execute(command(setup))["status"] == "completed"
    typed_here = TYPED if TYPED in json.dumps(setup) else "Sesame-open"
    assert typed_here in config.CONFIG_PATH.read_text(encoding="utf-8")
    assert execute(command(intent("Another app")))["status"] == "completed"

    members = _backed_up(tmp_path, tmp_path / "backups")

    assert _holding(members, typed_here) == []
    assert not [name for name in members if WORKING in name]
    assert {"Synthetic app", "Another app"} <= set(json.loads(members["mcp_servers.json"])["servers"])
    assert {"kind": "mcp", "name": "Synthetic app"} in json.loads(members[backup.MANIFEST])["sign_in_again"]


def test_a_backup_keeps_an_apps_settings_that_are_no_key(owner, tmp_path):
    settings = {
        "Hosted": intent("Hosted", **HTTP, url="https://mcp.notes.example.test/v1/2026-work-space-of-team7/mcp?read_only=true&team=notes"),
        "Local": intent("Local", args=["-y", "@modelcontextprotocol/server-filesystem@2026.12.1", "/data/notes", "--port=8080",
                                       "team42-notes-mcp-server", "--from=notes-server-for-teams2",
                                       "--region", "eu-central-1", "--credentials", "/data/google.json", "https://notes.example.test/api"], cwd="/data")}
    for setup in settings.values():
        assert execute(command(setup))["status"] == "completed"

    members = _backed_up(tmp_path, tmp_path / "backups")

    servers = json.loads(members["mcp_servers.json"])["servers"]
    for name, setup in settings.items():
        assert {key: servers[name][key] for key in setup["fields"]} == setup["fields"]
    again = [item["name"] for item in json.loads(members[backup.MANIFEST])["sign_in_again"]]
    assert not set(settings) & set(again)


def test_a_backup_made_right_after_an_app_from_a_catalog_is_set_up_holds_none_of_what_was_typed(
        declared_server, owner, tmp_path):
    item = next(row for row in facts.inventory()[0] if row["name"] == "Synthetic")
    _detail, plan = api.read_item(owner_id="owner", item_id=item["id"])
    plan_id = str(uuid4())
    assert api.start_plan(context(), plan_id=plan_id, item_id=item["id"], digest=plan["digest"])["pause"] == "inputs"
    halfway = _backed_up(tmp_path, tmp_path / "backups")
    install_plans.go_on(context(inputs={"notes_token": SECRET, "space": "work"}), plan_id)

    assert _holding(halfway, SECRET) == [] == _holding(_backed_up(tmp_path, tmp_path / "backups"), SECRET)


def test_a_backup_made_right_after_a_plugins_app_is_set_up_holds_none_of_what_was_typed(child, plugin_modules, tmp_path):
    data = plugin_modules["state"].DATA_DIR
    for fields in ({"headers": {"X-Notes": TYPED}}, {"headers": {"X-Notes": TYPED, "X-Team": "7"}}):
        page = controls.read_mcp_configuration(target=child)
        value = command({"operation": "edit", "server_id": page.items[0].server_id, "fields": fields})
        value["payload"]["configuration_revision"] = page.revision
        result = controls.execute_mcp_configuration_command(owner_id="owner", key=value["command_id"], command=value,
            target=child, validate=lambda: None, validate_review=lambda _: None)
        assert result["status"] == "completed"
    assert TYPED in (data / "plugin_state.json").read_text(encoding="utf-8")

    members = _backed_up(data, tmp_path / "backups")

    assert _holding(members) == []
    assert "notes" in json.loads(members["plugin_state.json"])[child["plugin_id"]]["mcp"]


def test_a_package_prepared_with_a_key_is_to_be_prepared_again_after_a_restore(owner, tools, tmp_path, monkeypatch):
    """Preparing a package keeps the start command's arguments a second time, beside what was prepared."""
    self_contained(monkeypatch)
    servers = {}
    for name, extra in (("With a key", ["--api-key", TYPED]), ("Without", ["--port", "8123"])):
        cfg = {**NPM, "args": [*NPM["args"], *extra], "tools": {"catalog": {"search": "1" * 64}}}
        shown = packages.inspect("owner", cfg, packages.resolve(cfg))
        servers[name] = {**cfg, "managed_launch": packages.reviewed_launch("owner", shown["preview_id"], cfg, shown["digest"])}
    assert servers["With a key"]["managed_launch"]["args"][-1] == TYPED
    config.CONFIG_PATH.write_text(json.dumps({"version": config.CURRENT_VERSION, "servers": servers}), encoding="utf-8")

    archive, elsewhere = Path(backup.create_backup(tmp_path, tmp_path / "backups")["path"]), tmp_path / "another"
    elsewhere.mkdir()

    assert _holding(_members(archive)) == []
    backup.stage_restore(archive, elsewhere, source_name=archive.name)
    assert profile_restore.apply_pending(elsewhere)["status"] == "applied"
    restored = json.loads((elsewhere / "mcp_servers.json").read_text(encoding="utf-8"))["servers"]
    waits = {}
    for name, server in restored.items():
        setup = facts.mcp_setup({"requirements": []}, config.normalize_server_config(name, server))
        waits[name] = [item["code"] for item in facts.mcp_blockers(setup, {"state": "disabled"}, enabled=False)]
    assert "package_preparation" in waits["With a key"] and "package_preparation" not in waits["Without"]
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(elsewhere))
    packages.check_launch(restored["Without"])
    assert restored["Without"] == servers["Without"]


@pytest.mark.parametrize("older", [False, True], ids=["", "older backup"])
def test_a_packages_app_gets_what_the_package_sets_after_a_restore(plugin_modules, tmp_path, reload_for_data_dir, older):
    """Text beside a name included: the package is still at hand, and says it itself."""
    state, data = plugin_modules["state"], plugin_modules["state"].DATA_DIR
    reload_for_data_dir(data, "row_bot.tasks", "row_bot.mcp_client.config")
    source, identity = package(tmp_path / "package"), package_id(SOURCE, "example.notes")
    env = {"NOTES_TOKEN": "${NOTES_TOKEN}", "NOTES_SPACE": "${NOTES_WORKSPACE}-prod", **({} if older else {"LOG_LEVEL": "info"})}
    described = json.loads((source / "mcp.json").read_text(encoding="utf-8"))
    described["mcpServers"] = {"notes": {"type": "stdio", "command": "node", "args": ["server.js"], "env": env}}
    (source / "mcp.json").write_text(json.dumps(described), encoding="utf-8")
    assert plugin_modules["installer"].install_plugin(identity, source_dir=source, source_ref=SOURCE).success
    child = {"kind": "plugin", "plugin_id": identity, "server_key": "notes"}
    before = read_plugin_mcp_child(identity, "notes")
    page = controls.read_mcp_configuration(target=child)
    value = command({"operation": "edit", "server_id": page.items[0].server_id,
                     "fields": {"env": {**before["env"], "MINE": TYPED}}})
    value["payload"]["configuration_revision"] = page.revision
    assert controls.execute_mcp_configuration_command(owner_id="owner", key=value["command_id"], command=value, target=child,
        validate=lambda: None, validate_review=lambda _: None)["status"] == "completed"

    members = _backed_up(data, tmp_path / "backups")

    assert _holding(members) == []
    saved = json.loads(members["plugin_state.json"])
    if older:
        saved[identity]["mcp"]["notes"]["env"] = {**dict.fromkeys(before["env"], ""), "MINE": ""}
    (data / "plugin_state.json").write_text(json.dumps(saved), encoding="utf-8")
    state.reload()
    assert with_recipe_values(read_plugin_mcp_child(identity, "notes"))["env"] == {**before["env"], "MINE": ""}


def test_an_app_in_a_shape_of_its_own_never_stops_the_backup(owner, tmp_path):
    odd = {"List": {"command": "npx", "env": [f"API_KEY={TYPED}"]}, "Text": {"url": "https://notes.example.test", "headers": f"A: {TYPED}"},
           "Nested": {"command": "npx", "inputs": [{"key": [TYPED]}], "tools": {"apiKey": [[TYPED]]}}, "Only a text": TYPED, "Number": 7, "Odd time": {"command": "npx", "connect_timeout": "soon", "env": {"A": TYPED}},
           "Strange source": {"command": "npx", "source": TYPED, "env": {"A": {"b": TYPED}}}}
    config.CONFIG_PATH.write_text(json.dumps({"servers": {**odd, "Good": {"command": "npx", "args": ["--port", "80"]}}}), encoding="utf-8")

    members = _backed_up(tmp_path, tmp_path / "backups")

    servers = json.loads(members["mcp_servers.json"])["servers"]
    assert _holding(members) == [] and servers["Good"] == {"command": "npx", "args": ["--port", "80"]} and set(odd) < set(servers)
    assert servers["Odd time"] == {"command": "npx", "connect_timeout": "soon", "env": {"A": ""}}
    assert set(odd) <= {item["name"] for item in json.loads(members[backup.MANIFEST])["sign_in_again"]}


def test_a_backup_keeps_what_an_apps_own_recipe_sets(owner, tmp_path):
    """Public text, and it can matter: this one is why the app only looks things up."""
    from row_bot.mcp_client import marketplace
    cfg = marketplace.entry_to_server_config(next(entry for entry in marketplace.CURATED_STARTER_CATALOG if entry.id == "neo4j-mcp"))
    changed = {**cfg, "env": {**cfg["env"], "NEO4J_MCP_READ_ONLY": TYPED, "MINE": "true"}}
    config.CONFIG_PATH.write_text(json.dumps({"servers": {"Neo4j": cfg, "Changed": changed}}), encoding="utf-8")

    servers = json.loads(_backed_up(tmp_path, tmp_path / "backups")["mcp_servers.json"])["servers"]

    assert servers["Neo4j"]["env"] == cfg["env"]
    assert servers["Changed"]["env"] == {**cfg["env"], "NEO4J_MCP_READ_ONLY": "", "MINE": ""}


@pytest.mark.parametrize("content", [
    pytest.param(json.dumps([TYPED]), id="a list"),
    pytest.param(json.dumps({"servers": [{"env": {"KEY": TYPED}}]}), id="a list of apps"),
    pytest.param('{"servers": {"Cut": {"env": {"KEY": "' + TYPED, id="cut short"),
    pytest.param('{"servers": {"Deep": {"args": ' + "[" * 100_000 + f'"{TYPED}"' + "]" * 100_000 + "}}}", id="nested too deep"),
])
def test_settings_nobody_can_read_are_named_and_left_out(owner, tmp_path, content):
    config.CONFIG_PATH.write_text(content, encoding="utf-8")
    members = _backed_up(tmp_path, tmp_path / "backups")
    assert _holding(members) == [] and "mcp_servers.json" not in members
    assert json.loads(members[backup.MANIFEST])["skipped"] == ["mcp_servers.json"]


def _kept_by_a_save(folder: Path) -> Path:
    kept = folder / WORKING / str(uuid4())
    kept.mkdir(parents=True)
    for name in ("previous", "candidate"):
        (kept / name).write_text(TYPED, encoding="utf-8")
    return kept


def test_a_backup_leaves_what_a_save_replaced_on_this_computer(tmp_path):
    data = tmp_path / "profile"
    for folder in (data, data / "skills", data / "designer" / "brand"):
        _kept_by_a_save(folder)
    (data / "skills" / "mine.md").write_text("Mine", encoding="utf-8")

    outcome = backup.create_backup(data, tmp_path / "backups")

    members = _members(Path(outcome["path"]))
    assert set(members) == {"skills/mine.md", backup.MANIFEST}
    assert (outcome["files"], outcome["bytes"]) == (1, 4)  # The size shown is of what it holds.


def test_an_older_backup_with_what_a_save_replaced_is_restored_without_it(tmp_path):
    data, archive = tmp_path / "profile", tmp_path / "older.zip"
    data.mkdir()
    mine = _kept_by_a_save(data)
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(backup.MANIFEST, json.dumps({"format": backup.FORMAT, "format_version": 1, "app_version": "5.5.2",
                                                     "created_at": "2026-12-01T09:00:00+00:00"}))
        bundle.writestr("tools_config.json", "{}")
        for folder in ("", "skills/"):
            bundle.writestr(f"{folder}{WORKING}/{uuid4()}/previous", TYPED * 100)
    assert backup.inspect_backup(archive)["bytes"] == 2

    backup.stage_restore(archive, data, source_name=archive.name)
    assert [path.name for path in (data / profile_restore.PENDING_DIR).rglob("*") if path.is_file()] == ["tools_config.json"]
    assert profile_restore.apply_pending(data)["status"] == "applied"

    aside = next(data.glob(profile_restore.ASIDE_PREFIX + "*"))
    assert list(data.rglob("previous")) == [aside / mine.relative_to(data) / "previous"]  # With what it belongs to.
