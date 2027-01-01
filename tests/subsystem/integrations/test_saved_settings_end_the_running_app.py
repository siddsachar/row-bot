"""Settings saved while an app runs: its program ends as Turn off ends it, and the next start uses what was saved."""
# ruff: noqa: F811 -- shared isolated fixtures
from __future__ import annotations

import asyncio
import json
import threading
from uuid import uuid4

import pytest

from row_bot.application import capability_configuration_controls as controls
from row_bot.application import client_integrations as api
from row_bot.integrations import facts
from row_bot.mcp_client import auth, config, runtime
from tests.helpers import install_plans
from tests.subsystem.integrations.test_declared_inputs import _change, _connected, context, declared_server  # noqa: F401
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]


@pytest.fixture
def started(owner, monkeypatch):
    """What each start of an app was given, in order: its command, variables and address."""
    given, connect = [], runtime.McpServerRuntime._connect

    async def recorded(server):
        launch, _options = auth.transport_options(server.name, server.cfg)
        given.append({"name": server.name, "runtime": server, **launch})
        await connect(server)
    monkeypatch.setattr(runtime.McpServerRuntime, "_connect", recorded)
    monkeypatch.setattr(auth, "discover_sign_in", lambda url, **_: {"required": False})
    return given


def _running(**cfg) -> runtime.McpServerRuntime:
    """An app the person added themselves, on and connected."""
    document = json.loads(config.CONFIG_PATH.read_text())
    document["enabled"] = True
    document["servers"]["Synthetic"].update({"enabled": True, **cfg})
    config.CONFIG_PATH.write_text(json.dumps(document))
    config._config_cache = None
    facts.invalidate()
    runtime.discover_enabled_servers()
    server = runtime._servers["Synthetic"]
    assert server._ready.wait(5) and server._connected_admitted
    return server


def _save(operation: str, **fields) -> dict:
    page = controls.read_mcp_configuration()
    command = {"command_id": str(uuid4()), "type": "mcp.configuration.save", "expected_revision": "0", "payload": {
        "configuration_revision": page.revision, "intent": {
            "operation": operation, "fields": fields,
            "server_id": next(item.server_id for item in page.items if item.name == "Synthetic")}}}
    return controls.execute_mcp_configuration_command(owner_id="owner", key=command["command_id"], command=command,
                                                      validate=lambda: None, validate_review=lambda _review: None)


def _turned_on(name: str) -> None:
    facts.invalidate()
    item = next(row["id"] for row in facts.inventory()[0] if row["name"] == name)
    _, plan = api.read_item(owner_id="owner", item_id=item, intent="turn_on")
    done = install_plans.start(context(), plan_id=(plan_id := str(uuid4())), item_id=item, intent="turn_on", digest=plan["digest"])
    if done["pause"] == "access":
        access = next(step for step in done["steps"] if step["type"] == "access")["access"]
        done = install_plans.go_on(context(tools_digest=access["tools_digest"]), plan_id)
    assert done["state"] == "completed", done


@pytest.mark.parametrize(("operation", "cfg", "fields"), [
    pytest.param("edit", {"env": {"NOTES_TOKEN": "old"}}, {"env": {"NOTES_TOKEN": "new"}}, id="a variable"),
    pytest.param("edit", {}, {"command": "another"}, id="its command"),
    pytest.param("edit", {"transport": "streamable_http", "url": "https://notes.example.test/mcp"},
                 {"headers": {"X-Key": "new"}}, id="a header"),
    pytest.param("edit", {"transport": "streamable_http", "url": "https://notes.example.test/mcp"},
                 {"url": "https://notes.example.test/v2/mcp"}, id="its address"),
    pytest.param("rename", {}, {"name": "Renamed"}, id="its name"),
])
def test_saving_ends_the_running_app_and_turn_on_starts_it_with_what_was_saved(started, operation, cfg, fields):
    before = _running(**cfg)

    saved = _save(operation, **fields)

    assert saved["status"] == "completed" and saved["mcp_configuration"]["runtime_cleanup"] == "stopped"
    assert before.cleanup_complete and not runtime._servers
    name = fields.get("name", "Synthetic")
    _turned_on(name)
    now = runtime._servers[name]
    assert now is not before and started[-1]["runtime"] is now
    assert {key: started[-1][key] for key in fields} == fields


def test_a_call_running_while_settings_are_saved_ends_as_at_turn_off(started, owner, monkeypatch):
    server, asked, ended = _running(), threading.Event(), threading.Event()

    async def never_answers(*_args, **_kwargs):
        asked.set()
        try:
            await asyncio.Event().wait()
        finally:
            ended.set()
    server.session.call_tool = never_answers
    call = runtime._schedule(server.call_tool("get_record", {}))
    assert asked.wait(5)

    _save("edit", env={"NOTES_TOKEN": "new"})

    assert server.cleanup_complete and not runtime._servers
    call.cancel()
    assert ended.wait(5)


def test_an_app_that_does_not_stop_in_time_is_saved_and_said_to_be_stopping(started, monkeypatch):
    server = _running()
    monkeypatch.setattr(runtime, "stop_server_owned", lambda name, runtime_id: {"state": "cleanup_incomplete"})
    saved = _save("edit", env={"NOTES_TOKEN": "new"})
    assert saved["status"] == "completed" and saved["mcp_configuration"]["runtime_cleanup"] == "cleanup_incomplete"
    assert config.read_saved_configuration().document["servers"]["Synthetic"]["env"] == {"NOTES_TOKEN": "new"}
    config.require_configuration_write_available()  # Nothing else waits for it.
    assert runtime._servers["Synthetic"] is server


def test_a_key_changed_on_the_apps_page_reaches_the_app_at_once(started, owner, declared_server):
    item = next(row for row in facts.inventory()[0] if row["name"] == "Synthetic")["id"]
    _connected(item)
    before = runtime._servers["Synthetic"]
    for values in ({"notes_token": "synthetic-new-key-98765", "space": "work"}, {"notes_token": "", "space": "home"}):
        _, done = _change(item, values)
        assert done["state"] == "completed", done
        now = runtime._servers["Synthetic"]
        assert now is not before and before.cleanup_complete
        assert started[-1]["env"] == {"NOTES_TOKEN": "synthetic-new-key-98765", "NOTES_SPACE": values["space"]}
        before = now
