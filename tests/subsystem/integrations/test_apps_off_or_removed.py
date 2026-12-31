"""An app that couldn't connect stops needing the person once it is turned off, renamed or removed; on again, it
needs them only when it fails again. Fakes only: every app's connection is synthetic."""
# ruff: noqa: F811 -- shared isolated fixtures
import copy
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from row_bot.application import capability_configuration_controls as configuration
from row_bot.application import client_integrations as api
from row_bot.application import client_monitor
from row_bot.application import live_updates as live_module
from row_bot.integrations import facts, plans
from row_bot.mcp_client import config, runtime
from tests.helpers import install_plans
from tests.helpers.turn_workers import wait_until
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]

ACCEPTED = {"catalog": {}}  # Reviewed: these apps have no tools of their own.


@pytest.fixture
def home(owner, monkeypatch):
    """Row-Bot just opened with three apps on: Mail works, Notes and Files can't connect."""
    down = {"Notes", "Files"}
    owner.tools.clear()
    works = runtime.McpServerRuntime._connect

    async def connect(server):
        if server.name in down:
            owner.calls.append("refused " + server.name)
            raise ConnectionError("synthetic connection refused")
        await works(server)
    monkeypatch.setattr(runtime.McpServerRuntime, "_connect", connect)
    monkeypatch.setattr(live_module, "live_updates", live_module.LiveUpdates())
    for reader in ("_channel_problems", "_tunnel_problems", "_plugin_problems", "_workflow_problems",
                   "_sandbox_problems", "_document_problems", "_health_problems"):
        monkeypatch.setattr(client_monitor, reader, lambda: [])
    config.save_config({"enabled": True, "servers": {
        name: {"enabled": True, "command": "synthetic", "tools": copy.deepcopy(ACCEPTED)} for name in ("Mail", "Notes", "Files")}})
    facts.invalidate()

    def settled() -> bool:
        return all(status.status in {"connected", "failed", "error"} for status in runtime._statuses.values())

    def refresh() -> None:
        runtime.discover_enabled_servers()
        assert wait_until(settled)
    found = SimpleNamespace(down=down, refresh=refresh, calls=owner.calls)
    refresh()
    yield found
    facts.invalidate()


def needs_you() -> list[str]:
    """What Home lists, by app."""
    return sorted(problem["title"] for problem in client_monitor.read_attention(include_update=False)["problems"])


def counted() -> str:
    """How many apps couldn't connect, as Home says it when it has no app to name."""
    return " ".join(problem["detail"] for problem in client_monitor._mcp_problems())


def in_chat() -> str:
    """The apps Row-Bot tells the model to look into."""
    from row_bot.self_knowledge import get_dynamic_state
    return "".join(line for line in get_dynamic_state().splitlines() if "MCP attention" in line)


def told(change) -> bool:
    """Whether open pages hear of it at once: Home reads what needs the person again on this topic."""
    before = live_module.live_updates.frame()["topics"]["monitor"]
    change()
    return live_module.live_updates.frame()["topics"]["monitor"] != before


def person(name: str, intent: str) -> dict:
    """The person turns an app on or off, or removes it, from its page."""
    ctx = plans.Context(owner_id="owner", mcp_owner_id="owner", validate=lambda: None)
    item = next(row["id"] for row in facts.inventory()[0] if row["name"] == name)
    _, plan = api.read_item(owner_id="owner", item_id=item, intent=intent)
    return install_plans.start(ctx, plan_id=str(uuid4()), item_id=item, intent=intent, digest=plan["digest"])


def test_an_app_that_failed_needs_nobody_once_it_is_off_and_again_only_when_it_fails_again(home):
    assert needs_you() == ["Files needs attention", "Notes needs attention"]
    assert counted() == "2 of 3 apps that are on couldn't connect."
    tries = len(home.calls)

    assert told(lambda: person("Notes", "turn_off"))
    assert needs_you() == ["Files needs attention"]  # The one still on is still said.
    assert counted() == "1 of 2 apps that are on couldn't connect."
    assert "Files" in in_chat() and "Notes" not in in_chat()
    assert runtime.get_status_summary()["servers"]["Notes"]["status"] == "disabled"

    # Switched on again in the settings: nothing tried it yet, so nothing failed.
    def switch_on():
        document = config.load_config()
        document["servers"]["Notes"]["enabled"] = True
        config.save_config(document)
    assert told(switch_on)
    assert needs_you() == ["Files needs attention"] and "Notes" not in in_chat()
    assert counted() == "1 of 3 apps that are on couldn't connect."
    assert len(home.calls) == tries  # None of these questions started a connection.

    home.refresh()  # Used again: it is tried, and fails again.
    assert needs_you() == ["Files needs attention", "Notes needs attention"]
    assert counted() == "2 of 3 apps that are on couldn't connect."


def test_an_app_turned_on_from_its_page_counts_by_how_that_try_ends(home):
    person("Notes", "turn_off")
    assert person("Notes", "turn_on")["state"] == "failed"
    assert needs_you() == ["Files needs attention", "Notes needs attention"]
    person("Notes", "turn_off")
    home.down.discard("Notes")
    assert person("Notes", "turn_on")["state"] == "completed"
    assert needs_you() == ["Files needs attention"]


def test_a_removed_or_renamed_app_is_not_counted(home):
    assert told(lambda: person("Notes", "remove"))
    assert needs_you() == ["Files needs attention"]
    assert counted() == "1 of 2 apps that are on couldn't connect."
    assert "Notes" not in in_chat() and "Notes" not in runtime.get_status_summary()["servers"]

    page = configuration.read_mcp_configuration()
    files = next(item for item in page.items if item.name == "Files")
    intent = {"operation": "rename", "server_id": files.server_id, "fields": {"name": "Papers"}}
    key = str(uuid4())
    assert told(lambda: configuration.execute_mcp_configuration_command(
        owner_id="owner", key=key, validate=lambda: None, validate_review=lambda _: None,
        command={"command_id": key, "type": "mcp.configuration.save", "expected_revision": "0",
                 "payload": {"configuration_revision": page.revision, "intent": intent}}))
    assert needs_you() == [] and counted() == "" and in_chat() == ""  # Renamed, it is saved off, to be looked at.

    # Added again under the name it failed with: not tried yet.
    document = config.load_config()
    document["servers"]["Files"] = {"enabled": True, "command": "synthetic", "tools": copy.deepcopy(ACCEPTED)}
    config.save_config(document)
    assert needs_you() == [] and counted() == ""


def test_an_app_from_a_plugin_goes_the_same_way(home, tmp_path, monkeypatch):
    from row_bot.plugins import registry, state
    monkeypatch.setattr(state, "_STATE_PATH", tmp_path / "plugin_state.json")
    monkeypatch.setattr(state, "_SECRETS_PATH", tmp_path / "plugin_secrets.json")
    # The person reviewed its app and turned it on; the plugin itself is off.
    (tmp_path / "plugin_state.json").write_text(json.dumps(
        {"kit": {"mcp": {"board": {"enabled": True, "tools": ACCEPTED}}}}), encoding="utf-8")
    monkeypatch.setattr(state, "_state", {})
    monkeypatch.setattr(state, "_loaded", False)
    kit = SimpleNamespace(id="kit", name="Kit", path="", provides=SimpleNamespace(
        mcp_servers=[{"id": "board", "url": "https://board.example.test/mcp"}]))
    monkeypatch.setattr(registry, "get_loaded_manifests", lambda: [kit])
    home.down.add("plugin_kit_board")
    assert told(lambda: state.set_plugin_enabled("kit", True))
    assert counted() == "2 of 4 apps that are on couldn't connect."  # Its own app wasn't tried yet.
    home.refresh()
    assert counted() == "3 of 4 apps that are on couldn't connect."

    assert told(lambda: state.set_plugin_enabled("kit", False))
    assert counted() == "2 of 3 apps that are on couldn't connect."
    state.set_plugin_enabled("kit", True)
    assert counted() == "2 of 4 apps that are on couldn't connect."
    home.refresh()
    assert counted() == "3 of 4 apps that are on couldn't connect."
    assert told(lambda: state.remove_plugin_state("kit"))
    assert counted() == "2 of 3 apps that are on couldn't connect."
    assert json.loads((tmp_path / "plugin_state.json").read_text(encoding="utf-8")) == {}
