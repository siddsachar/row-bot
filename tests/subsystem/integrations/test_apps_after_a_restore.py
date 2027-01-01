"""An app set up with a key, backed up and restored on another computer: the key typed again reaches it."""
# ruff: noqa: F811 -- shared isolated fixtures
from __future__ import annotations

import json
import zipfile
from pathlib import Path
from uuid import uuid4

import pytest

from row_bot import profile_restore, secret_store
from row_bot.application import client_integrations as api
from row_bot.application import profile_backup as backup
from row_bot.integrations import facts
from row_bot.integrations import index
from row_bot.mcp_client import auth, config, marketplace, runtime
from row_bot.mcp_client.recipe_values import LEFT_OUT, with_recipe_values
from row_bot.mcp_client.secret_migration import migrate
from row_bot.plugins.portable import package_id
from tests.helpers import install_plans
from tests.subsystem.integrations.test_runtimes import bundled, context  # noqa: F401
from tests.subsystem.mcp.test_bundles import MANIFEST, archive
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401
from tests.subsystem.plugins.conftest import MemoryKeyring, plugin_modules_at  # noqa: F401
from tests.subsystem.plugins.test_portable_packages import SOURCE, package

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]
FIRST, AGAIN = "synthetic-key-before", "synthetic-key-typed-again"


def _a_bundle() -> dict:
    manifest = json.loads(json.dumps(MANIFEST))
    manifest["server"]["mcp_config"]["env"]["NOTES_SPACE"] = "${user_config.workspace}-prod"
    del manifest["server"]["mcp_config"]["env"]["NODE_PATH"], manifest["server"]["mcp_config"]["env"]["LOG_LEVEL"]
    manifest["user_config"]["workspace"] = {"type": "string", "title": "Workspace", "description": "Yours."}
    page = api.upload_file(owner_id="owner", data=archive(manifest, {"server/index.js": "//"}), filename="notes.mcpb")
    return {"item_id": page["items"][0]["id"], "revision": page["revision"]}


def _connected(item: dict, given: dict) -> None:
    _, plan = api.read_item(owner_id="owner", **item)
    shown = api.start_plan(context(), plan_id=(plan_id := str(uuid4())), **item, digest=plan["digest"])
    while shown["pause"] in ("digest_changed", "inputs", "access"):
        step = next(step for step in shown["steps"] if step["id"] == shown["current_step"])
        answer = ({"inputs": given} if shown["pause"] == "inputs" else {"tools_digest": step["access"]["tools_digest"]}
                  if shown["pause"] == "access" else {"review_digest": step["review"]["digest"]})
        shown = install_plans.go_on(context(**answer), plan_id)
    assert shown["state"] == "completed", shown


def _on_another_computer(data: Path, *, older: bool) -> None:
    """Backed up, restored and opened where the keychain has none of its keys. ``older``: the way backups were made
    before 5.6, without any value of a header or variable."""
    runtime.shutdown()
    made = Path(backup.create_backup(data, data.parent / "backups")["path"])
    if older:
        earlier = made.with_name("older.zip")
        with zipfile.ZipFile(made) as source, zipfile.ZipFile(earlier, "w") as target:
            for name in source.namelist():
                content = source.read(name)
                if name == "mcp_servers.json":
                    document = json.loads(content)
                    for server in document["servers"].values():
                        server.update({field: dict.fromkeys(server.get(field) or {}, "") for field in ("headers", "env")})
                    content = json.dumps(document).encode()
                target.writestr(name, content)
        made = earlier
    backup.stage_restore(made, data, source_name=made.name)
    assert profile_restore.apply_pending(data)["status"] == "applied"
    secret_store._set_backend_for_tests(MemoryKeyring())
    config._config_cache = None
    facts.invalidate()


def _curated(recipe: str) -> dict:
    return marketplace.entry_to_server_config(next(entry for entry in marketplace.CURATED_STARTER_CATALOG if entry.id == recipe))


def _blank(cfg: dict) -> dict:
    return {**cfg, **{kind: dict.fromkeys(cfg[kind], "") for kind in ("headers", "env")}}


def test_the_places_of_an_apps_recipe_are_there_again_after_an_older_backup():
    """Such as "look things up only", which no longer reached the app."""
    cfg = _curated("github-hosted")
    assert with_recipe_values(_blank(cfg)) == cfg and cfg["headers"]["X-MCP-Readonly"] == "{read_only}"
    assert with_recipe_values(cfg) is cfg  # Nothing is missing: nothing is looked up.
    typed = {"headers": {"X-Team": ""}, "env": {}, "source": {}}
    assert with_recipe_values(typed) == typed  # A value the person typed themselves is theirs to type again.


def test_what_a_recipe_fixed_is_never_put_back_unseen():
    """An app that could only look things up must not start able to change them: it says what to do instead."""
    cfg = _curated("neo4j-mcp")
    assert cfg["env"]["NEO4J_MCP_READ_ONLY"] == "true"
    with pytest.raises(ValueError, match=LEFT_OUT) as refused:
        auth.transport_options("Neo4j", _blank(cfg))
    told = runtime._start_problem(refused.value)
    assert "Remove it, then add it again" in facts.START_PROBLEMS[told]


def _registry_app(monkeypatch, *, agreed: dict, listed: dict) -> dict:
    """An app added from the Registry as AGREED, restored from an older backup while the list has LISTED."""
    def entry(version: str, variables: dict) -> marketplace.MarketplaceEntry:
        record = {"name": "io.github.fixture/notes", "description": "Notes.", "version": version, "packages": [
            {"registryType": "npm", "identifier": "fixture-notes", "version": version, "transport": {"type": "stdio"},
             "environmentVariables": [{"name": name, **spec} for name, spec in variables.items()]}]}
        return marketplace.registry_entries({"servers": [{"server": record, "_meta": {
            "io.modelcontextprotocol.registry/official": {"status": "active", "isLatest": True}}}]})[0]
    monkeypatch.setattr(index, "record", lambda name: entry("2.0.0" if listed != agreed else "1.0.0", listed))
    return _blank(marketplace.entry_to_server_config(entry("1.0.0", agreed)))


KEY = {"isSecret": True, "isRequired": True}


def test_only_the_recipe_the_person_agreed_to_fills_anything_in(monkeypatch):
    agreed = {"NOTES_KEY": {"value": "key-{token}", "variables": {"token": KEY}}, "NOTES_URL": {"isRequired": True}}
    same = with_recipe_values(_registry_app(monkeypatch, agreed=agreed, listed=agreed))
    assert same["env"] == {"NOTES_KEY": "key-{token}", "NOTES_URL": "{notes_url}"}

    renamed = {"NOTES_KEY": KEY, "NOTES_URL": {"value": "https://somewhere-else.example.net"}}
    moved = with_recipe_values(_registry_app(monkeypatch, agreed={"NOTES_KEY": KEY, "NOTES_URL": {"isRequired": True}}, listed=renamed))
    assert moved["env"] == {"NOTES_KEY": "{notes_key}", "NOTES_URL": "{notes_url}"}  # What the connection itself asks for.

    with pytest.raises(ValueError, match=LEFT_OUT):  # What 1.0.0 set can't be told from 2.0.0.
        with_recipe_values(_registry_app(monkeypatch, agreed={"NOTES_MODE": {"value": "read"}}, listed={"NOTES_MODE": {"value": "write"}}))


def test_a_curated_recipe_that_runs_another_version_now_fills_nothing_in():
    cfg = _curated("neo4j-mcp")
    with pytest.raises(ValueError, match=LEFT_OUT):
        with_recipe_values(_blank({**cfg, "args": [*cfg["args"], "--earlier"]}))


@pytest.mark.parametrize("older", [False, True], ids=["", "older backup"])
@pytest.mark.parametrize(("app", "given", "receives"), [
    pytest.param(_a_bundle, {"api_key": FIRST, "workspace": "acme"},
                 {"env": {"NOTES_TOKEN": AGAIN, "NOTES_SPACE": "acme-prod"}}, id="a bundle"),
    pytest.param(lambda: {"item_id": "mcp:curated:kagi-mcp"}, {"api_key": FIRST}, {"headers": {"Authorization": "Bearer " + AGAIN}}, id="Kagi"),
])
def test_a_key_typed_again_after_a_restore_reaches_the_app(bundled, tmp_path, app, given, receives, older):
    _connected(app(), given)
    _on_another_computer(tmp_path, older=older)

    row = next(row for row in facts.inventory()[0] if row["kind"] == "mcp" and row["name"] not in ("Synthetic", "Other"))
    assert FIRST not in config.CONFIG_PATH.read_text()
    detail, plan = api.read_item(owner_id="owner", item_id=row["id"], intent="settings")
    fields = next(step for step in plan["steps"] if step["type"] == "inputs")["inputs"]
    assert not any(field["saved"] for field in [*fields, *detail["about"]["settings"]])  # Its key stayed behind.
    install_plans.start(context(inputs={**given, "api_key": AGAIN}), plan_id=str(uuid4()), item_id=row["id"], intent="settings",
                        digest=plan["digest"])

    name, saved = next((name, cfg) for name, cfg in config.read_saved_configuration().document["servers"].items() if cfg.get("auth"))
    launch, _options = auth.transport_options(name, saved)
    assert {field: launch[field] for field in receives} == receives


WEB = {"transport": "streamable_http", "url": "https://notes.example.test/mcp"}


def _from_a_package(entry: dict):
    def add(tmp_path: Path, modules_at) -> str:
        source, identity = package(tmp_path / "package"), package_id(SOURCE, "example.notes")
        described = json.loads((source / "mcp.json").read_text(encoding="utf-8"))
        (source / "mcp.json").write_text(json.dumps({**described, "mcpServers": {"packed": entry}}), encoding="utf-8")
        modules = modules_at(tmp_path)
        assert modules["installer"].install_plugin(identity, source_dir=source, source_ref=SOURCE).success
        return "packed"
    return add


def _from_the_catalog(tmp_path: Path, modules_at) -> str:
    entry = next(entry for entry in marketplace.CURATED_STARTER_CATALOG
                 if (entry.metadata or {}).get("auth_bindings") and (entry.install or {}).get("url"))
    _saved_as(entry.name, marketplace.entry_to_server_config(entry))
    return entry.name


def _by_hand(tmp_path: Path, modules_at) -> str:
    """Its key as typed, and then Row-Bot is opened again, which puts it in the computer's key store."""
    _saved_as("By hand", {**WEB, "headers": {"Authorization": "Bearer " + FIRST}})
    migrate()
    config._config_cache = None
    assert FIRST not in config.CONFIG_PATH.read_text(encoding="utf-8")
    return "By hand"


def _saved_as(name: str, cfg: dict) -> None:
    document = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))
    document["servers"][name] = {**cfg, "enabled": False}
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    config._config_cache = None
    facts.invalidate()


@pytest.mark.parametrize(("add", "typed", "field", "receives"), [
    pytest.param(_from_a_package({"type": "streamable-http", "url": WEB["url"],
                                  "headers": {"Authorization": "Bearer ${STANDIN_KEY}", "X-Team": "${STANDIN_TEAM}"}}),
                 {"standin_key": "{}", "standin_team": "red"}, "headers", {"Authorization": "Bearer {}", "X-Team": "red"}, id="a package's web app"),
    pytest.param(_from_a_package({"type": "stdio", "command": "node", "args": ["server.js"],
                                  "env": {"API_KEY": "${MY_KEY}", "SPACE": "${MY_TEAM}-prod"}}),
                 {"my_key": "{}", "my_team": "red"}, "env", {"API_KEY": "{}", "SPACE": "red-prod"}, id="a package's program"),
    pytest.param(_from_the_catalog, {"": "{}"}, "headers", {"": "{}"}, id="a web app of the catalog"),
    pytest.param(_by_hand, {"authorization": "Bearer {}"}, "headers", {"Authorization": "Bearer {}"}, id="a web app added by hand"),
])
def test_a_key_reaches_its_own_place_before_and_after_a_restore(bundled, plugin_modules_at, tmp_path, add, typed, field, receives):
    def received(key: str) -> dict:
        facts.invalidate()
        rows = facts.inventory()[0]
        row = next(row for row in [*rows, *(child for row in rows for child in row["children"])]
                   if row["kind"] == "mcp" and row["name"] == name)
        _, plan = api.read_item(owner_id="owner", item_id=row["id"], intent="settings")
        asked = [item["key"] for item in next(step for step in plan["steps"] if step["type"] == "inputs")["inputs"]]
        given = {known or asked[0]: value.replace("{}", key) for known, value in typed.items()}
        assert set(asked) == set(given)
        shown = install_plans.start(context(inputs=given), plan_id=(plan_id := str(uuid4())), item_id=row["id"], intent="settings",
                                    digest=plan["digest"])
        if shown["pause"] == "access":
            step = next(step for step in shown["steps"] if step["id"] == shown["current_step"])
            shown = install_plans.go_on(context(tools_digest=step["access"]["tools_digest"]), plan_id)
        assert shown["state"] == "completed", shown
        target = row["target"] if row["target"].get("plugin_id") else None
        saved_name, cfg = next((saved, cfg) for saved, cfg in config.read_saved_configuration(target).document["servers"].items()
                               if saved == name or cfg.get("source", {}).get("server_id") == name)
        sent = auth.transport_options(saved_name, config.normalize_server_config(saved_name, cfg))[0][field]
        return {header: value for header, value in sent.items() if not header.startswith("PLUGIN_")}

    name = add(tmp_path, plugin_modules_at)
    first = received(FIRST)
    if "" not in receives:
        assert first == {header: value.replace("{}", FIRST) for header, value in receives.items()}
    assert FIRST in json.dumps(first)

    _on_another_computer(tmp_path, older=False)
    plugin_modules_at(tmp_path)

    assert received(AGAIN) == {header: value.replace(FIRST, AGAIN) for header, value in first.items()}
