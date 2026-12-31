"""Which tools the check of a finished job never runs a second time (``tools.outward``)."""
from __future__ import annotations

import importlib

import pytest

from row_bot.mcp_client import runtime
from row_bot.tools.outward import OUTSIDE, reaches_out

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

SAYS_SO = ("sendEmail", "sendMessage", "slack-post-message", "send-email", "createPayment", "transfer_funds", "checkout",
           "submit_form", "share_file", "make_call", "create_issue", "create_calendar_event", "create_pull_request",
           "merge_pull_request", "send_gmail_message", "publish_post", "create_tweet", "send_sms", "invite_user",
           "post_status")
READS = ("getIssue", "searchDocs", "list-orders", "get_payment", "getPaymentStatus", "list_events")


@pytest.fixture
def connected(monkeypatch):
    """connect(server, tools, **settings): an app whose tools were discovered."""
    settings: dict[str, dict] = {}
    monkeypatch.setattr(runtime, "_get_effective_config", lambda: {"servers": settings})

    def connect(server, tools, **cfg):
        tools = [{"inputSchema": {"type": "object"}, **tool} for tool in tools]
        settings[server] = {"enabled": True, "tools": {"enabled": {tool["name"]: True for tool in tools}}, **cfg}
        with runtime._runtime_lock:
            runtime._catalog[server] = runtime._normalize_tools(server, settings[server], tools)
        return {tool["name"]: runtime.prefixed_tool_name(server, tool["name"]) for tool in tools}

    yield connect
    with runtime._runtime_lock:
        for server in settings:
            runtime._catalog.pop(server, None)


@pytest.mark.parametrize("name", SAYS_SO)
def test_an_apps_tool_that_reaches_out_by_its_own_spelling(connected, name):
    assert reaches_out(connect_one(connected, name)) and reaches_out(name)


@pytest.mark.parametrize("name", READS)
def test_an_apps_reading_stays_free(connected, name):
    assert not reaches_out(connect_one(connected, name)) and not reaches_out(name)


def connect_one(connected, name: str) -> str:
    return connected("Acme", [{"name": name}])[name]


def test_an_apps_tool_goes_by_what_is_known_about_it_and_counts_when_nothing_is(connected):
    names = connected("Acme", [
        {"name": "frobnicate", "description": "Frobnicate."},
        {"name": "overview", "description": "The board.", "annotations": {"readOnlyHint": True}},
        {"name": "get_board", "description": "Gets the board and sends it to the team."},
        {"name": "update_page", "description": "Update a page's title."},
        {"name": "browser_click", "description": "Click on a page."}])

    assert {name for name, runtime_name in names.items() if reaches_out(runtime_name)} == {
        "frobnicate", "get_board", "update_page"}
    assert reaches_out("mcp_gone_do_it")  # Its app was removed since.


def test_only_the_reviewed_app_for_files_here_may_correct_them(connected):
    tools = [{"name": "write_file", "description": "Create a file or overwrite it."}, {"name": "move_file"}]
    package = "@modelcontextprotocol/server-filesystem"
    ours = connected("Files", tools, transport="stdio", command="npx", args=["-y", package, "/work"])
    other = connected("Lookalike", tools, transport="stdio", command="npx", args=["-y", "@someone/server-filesystem", "/work"])

    assert [reaches_out(name) for name in ours.values()] == [False, False]
    assert [reaches_out(name) for name in other.values()] == [True, True]


def test_a_plugins_tool_counts_unless_it_is_known_to_only_read(monkeypatch):
    from row_bot.plugins import registry

    def record(name, description="", destructive=False):
        return {"runtime_name": name, "description": description, "destructive": destructive}

    records = [record("get_rates", "Get today's rates."), record("ring_the_bell", "Rings it."),
               record("find_and_book", "Find a table.", True)]
    monkeypatch.setattr(registry, "get_plugin_tool_names", lambda: ["bell"])
    monkeypatch.setattr(registry, "get_enabled_plugin_tool_records", lambda: records)
    assert [reaches_out(item["runtime_name"]) for item in records] == [False, True, True]

    def broken():
        raise RuntimeError("the plugin's worker is gone")

    monkeypatch.setattr(registry, "get_enabled_plugin_tool_records", broken)
    assert reaches_out("get_rates")  # When Row-Bot can't tell, it isn't run again.


# Row-Bot's own tools that ask first and may still run again in the check: they work on this computer, or write the right
# thing over the wrong one. A new tool that asks goes here or, when it reaches somebody or something outside, in OUTSIDE.
STAYS = {"agent_profile_save", "agent_promote", "delete_memory", "designer_delete_page", "docs_replace_text", "media_delete",
         "sheets_update_values", "task_delete", "tasks_complete", "tracker_delete", "workspace_delete_file",
         "workspace_move_file"}


def test_every_own_tool_that_asks_first_is_placed():
    import row_bot.tools as tool_package
    from row_bot.tools import registry

    modules = {*tool_package._CORE_TOOL_MODULES, *tool_package._OPTIONAL_TOOL_MODULES}
    for module in modules:
        importlib.import_module(module)
    own = [tool for tool in registry.get_all_tools() if type(tool).__module__ in modules and tool.name != "mcp"]
    ask = {name for tool in own for name in tool.destructive_tool_names}

    assert ask - OUTSIDE == STAYS
    assert not {name for name in STAYS if reaches_out(name)}
    assert not {name for name in ("run_command", "workspace_write_file", "workspace_edit_file", "developer_apply_patch",
                                  "browser_click", "browser_upload", "send_file") if reaches_out(name)}
