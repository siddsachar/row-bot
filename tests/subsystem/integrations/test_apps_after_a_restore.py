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
from row_bot.mcp_client import auth, config, marketplace, runtime
from row_bot.mcp_client.recipe_values import with_recipe_values
from tests.helpers import install_plans
from tests.subsystem.integrations.test_runtimes import bundled, context  # noqa: F401
from tests.subsystem.mcp.test_bundles import MANIFEST, archive
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401
from tests.subsystem.plugins.conftest import MemoryKeyring

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]
FIRST, AGAIN = "synthetic-key-before", "synthetic-key-typed-again"


def _a_bundle() -> dict:
    manifest = json.loads(json.dumps(MANIFEST))
    manifest["server"]["mcp_config"]["env"]["NOTES_SPACE"] = "${user_config.workspace}-prod"
    del manifest["server"]["mcp_config"]["env"]["NODE_PATH"]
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


def test_what_an_apps_recipe_sets_is_there_again_after_an_older_backup():
    """Such as "look things up only", which no longer reached the app."""
    for recipe, field, name, value in (("github-hosted", "headers", "X-MCP-Readonly", "{read_only}"), ("neo4j-mcp", "env", "NEO4J_MCP_READ_ONLY", "true")):
        cfg = marketplace.entry_to_server_config(next(entry for entry in marketplace.CURATED_STARTER_CATALOG if entry.id == recipe))
        blank = {**cfg, **{kind: dict.fromkeys(cfg[kind], "") for kind in ("headers", "env")}}
        filled = with_recipe_values(blank)
        assert filled == cfg and filled[field][name] == value
        assert with_recipe_values(cfg) is cfg  # Nothing is missing: nothing is looked up.
    typed = {"headers": {"X-Team": ""}, "env": {}, "source": {}}
    assert with_recipe_values(typed) == typed  # A value the person typed themselves is theirs to type again.


@pytest.mark.parametrize("older", [False, True], ids=["", "older backup"])
@pytest.mark.parametrize(("app", "given", "receives"), [
    pytest.param(_a_bundle, {"api_key": FIRST, "workspace": "acme"},
                 {"env": {"NOTES_TOKEN": AGAIN, "NOTES_SPACE": "acme-prod", "LOG_LEVEL": "info"}}, id="a bundle"),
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
