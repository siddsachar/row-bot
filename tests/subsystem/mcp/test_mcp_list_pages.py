"""A server that pages its lists (tools/list's nextCursor) is read to the end, within bounds and never in silence."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from mcp import types

from row_bot.mcp_client import runtime

pytestmark = [pytest.mark.subsystem, pytest.mark.mcp_transport]


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    for name in ("_servers", "_catalog", "_statuses", "_issued"):
        monkeypatch.setattr(runtime, name, {})
    monkeypatch.setattr(runtime, "_get_effective_server_config", lambda _name: {"enabled": True})
    monkeypatch.setattr(runtime.mcp_config, "clear_agent_cache_if_loaded", lambda: None)


def _tool(name: str, description: str = "Read") -> dict:
    return {"name": name, "description": description, "inputSchema": {"type": "object"}}


def _pages(kind: str, pages: list[list], *, cursor=lambda page: f"page-{page}", endless: bool = False):
    """A session whose *kind* list comes a page a call."""
    asked: list[str | None] = []

    async def listed(params=None):
        asked.append(params.cursor if params is not None else None)
        page = len(asked) - 1
        more = endless or page + 1 < len(pages)
        return SimpleNamespace(**{kind: pages[min(page, len(pages) - 1)]}, nextCursor=cursor(page + 1) if more else None)

    return SimpleNamespace(**{f"list_{kind}": listed}, asked=asked)


def _discover(session) -> runtime.McpServerRuntime:
    server = runtime.McpServerRuntime("voices", {"enabled": True})
    server.session = session
    asyncio.run(server._discover_tools())
    return server


def test_the_sdks_own_client_is_followed_to_a_servers_last_page():
    from mcp.server.lowlevel import Server
    from mcp.shared.memory import create_connected_server_and_client_session

    paging = Server("voices")
    pages = {None: (["agents_list", "agents_get"], "two"), "two": (["voices_search"], "three"),
             "three": (["text_to_speech", "delete_voice"], None)}

    @paging.list_tools()
    async def list_tools(request: types.ListToolsRequest) -> types.ListToolsResult:
        names, following = pages[request.params.cursor if request.params else None]
        return types.ListToolsResult(nextCursor=following, tools=[
            types.Tool(name=name, description=name.replace("_", " "), inputSchema={"type": "object"}) for name in names])

    async def scenario():
        async with create_connected_server_and_client_session(paging) as session:
            server = runtime.McpServerRuntime("voices", {"enabled": True})
            server.session = session
            await server._discover_tools()

    asyncio.run(scenario())

    found = runtime._catalog["voices"]
    assert set(found) == {"agents_list", "agents_get", "voices_search", "text_to_speech", "delete_voice"}
    assert found["delete_voice"].destructive and found["delete_voice"].requires_approval
    status = runtime.get_passive_server_statuses(("voices",))["voices"]
    assert (status["tool_count"], status["tools_more"]) == (5, 0)


@pytest.mark.parametrize("cursor", [lambda _page: "same", lambda page: str(page) * 3000])
def test_a_repeated_or_oversized_cursor_stops_with_an_error_and_keeps_no_half_list(cursor):
    session = _pages("tools", [[_tool("get_one")]], cursor=cursor, endless=True)

    with pytest.raises(runtime.McpListError, match="list of tools doesn't end properly"):
        _discover(session)

    assert "voices" not in runtime._catalog and len(session.asked) <= 2


def test_an_endless_list_stops_at_a_bound_and_says_there_is_more():
    session = _pages("tools", [[_tool("get_one")]], endless=True)

    _discover(session)

    assert len(session.asked) == 50
    assert runtime.get_passive_server_statuses(("voices",))["voices"]["tools_more"] == 50


def test_every_page_shares_one_connect_timeout():
    async def slow(params=None):
        await asyncio.sleep(0.03)
        return SimpleNamespace(tools=[_tool("get_one")], nextCursor=f"{params.cursor if params else ''}x")

    server = runtime.McpServerRuntime("voices", {"enabled": True, "connect_timeout": 0.1})
    server.session = SimpleNamespace(list_tools=slow)
    with pytest.raises(TimeoutError):
        asyncio.run(server._discover_tools())


def test_resources_and_prompts_are_read_to_the_last_page_too():
    server = runtime.McpServerRuntime("voices", {"tool_timeout": 5})
    server.session = _pages("resources", [[SimpleNamespace(uri="file://1", name="One")], [SimpleNamespace(uri="file://2", name="Two")]])
    assert "Two: file://2" in asyncio.run(server.list_resources())
    server.session = _pages("prompts", [[SimpleNamespace(name="one")], [SimpleNamespace(name="two")]])
    assert "- two" in asyncio.run(server.list_prompts())
    server.session = _pages("prompts", [[SimpleNamespace(name="one")]], endless=True)
    assert "more prompts" in asyncio.run(server.list_prompts())


def test_a_big_apps_speech_tool_is_found_by_what_it_does(monkeypatch):
    from row_bot.capability_search import search_capabilities
    from row_bot.tools.discovery import ExternalToolRecord

    agents = [_tool(f"agents_{verb}_{thing}", f"{verb} an agent's {thing}, spoken in its voice with text to say")
              for verb in ("list", "get", "create", "update") for thing in ("calls", "tests", "tools", "branches", "secrets")]
    _discover(_pages("tools", [agents, [_tool("text_to_speech", "Convert text to speech with a given voice")]]))
    monkeypatch.setattr(runtime, "_get_effective_config", lambda: {"enabled": True, "servers": {"voices": {"enabled": True}}})
    monkeypatch.setattr(runtime, "_sync_catalog_from_config", lambda _cfg: None)

    records = [ExternalToolRecord.from_tool(tool, source="mcp", parent="voices")
               for tool in runtime.get_langchain_tools(refresh=False)]

    assert len(records) == 21
    assert search_capabilities([r.search_document() for r in records], "text to speech", limit=1)[0].name == "mcp_voices_text_to_speech"
