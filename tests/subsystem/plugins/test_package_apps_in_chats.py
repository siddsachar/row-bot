"""An app that comes with a package is there for the agent once, as the package's (5.6)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from row_bot import agent
from row_bot.mcp_client import runtime
from row_bot.plugins import registry, state
from row_bot.tools import registry as tool_registry
from row_bot.tools.discovery import ExternalToolRecord, filter_external_collisions

pytestmark = pytest.mark.platform
KIT, KIT_SOURCE = "plugin_kit_desk", {"kind": "plugin", "plugin_id": "kit", "plugin_name": "Kit", "server_id": "desk"}


@pytest.fixture
def apps(monkeypatch):
    """Runs the tool collection with these apps connected: the kit package's "desk" and what a test adds."""
    def connect(**others):
        servers = {KIT: {"enabled": True, "source": KIT_SOURCE, "tools": {"resources_enabled": True}},
                   **{name: {"enabled": True, "tools": {}} for name in others}}
        found = [{"name": "find_book", "description": "Find a book.", "inputSchema": {}},
                 {"name": "send_book", "description": "Send a book.", "inputSchema": {}}]
        catalog = {KIT: runtime._normalize_tools(KIT, servers[KIT], found),
                   **{name: runtime._normalize_tools(name, servers[name], [{"name": tool, "description": "", "inputSchema": {}}])
                      for name, tool in others.items()}}
        for tools in catalog.values():
            for info in tools.values():
                info.enabled = True
        monkeypatch.setattr(runtime, "_get_effective_config", lambda: {"enabled": True, "servers": servers})
        monkeypatch.setattr(runtime, "_sync_catalog_from_config", lambda *_: None)
        monkeypatch.setattr(runtime, "_catalog", catalog)
        monkeypatch.setattr(runtime, "_servers", dict.fromkeys(servers))
        monkeypatch.setattr(runtime, "_issued", {})
    manifest = SimpleNamespace(id="kit", name="Kit", tags=[], description="", provides=SimpleNamespace(mcp_servers=[{"id": "desk"}]))
    monkeypatch.setattr(registry, "_plugin_tools", {})
    monkeypatch.setattr(registry, "_loaded_manifests", {"kit": manifest})
    monkeypatch.setattr(state, "is_plugin_enabled", lambda plugin_id: plugin_id == "kit")
    monkeypatch.setattr(tool_registry, "get_tool", lambda name: SimpleNamespace(destructive_tool_names=set()))
    connect()
    return connect


def _offered(entries) -> dict[str, str]:
    """What the agent may find, by name, and where it says the tool comes from."""
    records, _ = filter_external_collisions(
        [ExternalToolRecord.from_tool(entry["tool"], source=entry["source"], parent=entry["parent"]) for entry in entries],
        eager_core_names=set())
    return {record.name: record.source for record in records}


NAMES = {f"mcp_{KIT}_{tool}" for tool in ("find_book", "send_book", "list_resources", "read_resource")}


@pytest.mark.parametrize("enabled", [["mcp"], []])
@pytest.mark.parametrize("allowed", [None, "one"])
def test_a_packages_app_is_there_once_and_says_whose_it_is(apps, enabled, allowed):
    names = NAMES if allowed is None else {f"mcp_{KIT}_find_book"}
    _core, external, asks = agent._collect_agent_tool_candidates(enabled, None if allowed is None else names)
    assert _offered(external) == dict.fromkeys(names, f"plugin:kit:mcp:{KIT}")
    assert f"mcp_{KIT}_send_book" in asks or allowed


def test_switched_off_in_a_chat_all_of_it_goes(apps):
    apps(atlas="look_up")
    _core, external, _asks = agent._collect_agent_tool_candidates(["mcp"], None)
    _core, kept = agent._apply_app_scope([], external, {"off_servers": [KIT]})
    assert set(_offered(kept)) == {"mcp_atlas_look_up"}


def test_a_name_another_app_shares_is_still_offered_by_neither(apps):
    apps(plugin_kit="desk_find_book")  # Its tool's chat name is the package's, letter for letter.
    _core, external, _asks = agent._collect_agent_tool_candidates(["mcp"], None)
    assert set(_offered(external)) == NAMES - {f"mcp_{KIT}_find_book"}
