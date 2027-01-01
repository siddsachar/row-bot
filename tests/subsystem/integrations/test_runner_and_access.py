"""Phase 3 behaviour: the background runner, expiry, Turn off and Remove, picked files and links,
and access that only an explicit Full access (or one tool's "Use") widens. Fakes only."""
# ruff: noqa: F811 -- shared isolated fixtures
import copy
import io
import json
from types import SimpleNamespace
from uuid import uuid4
import zipfile

import pytest

from row_bot import secret_store
from row_bot.application import client_integrations as api
from row_bot.application.client_platform import ClientPlatformError
from row_bot.integrations import apps, facts, plans, presets, uploads
from row_bot.mcp_client import config, runtime as mcp_runtime, safety
from tests.helpers import install_plans
from tests.helpers.catalog_pack import catalog_readers, refuse
from tests.helpers.turn_workers import wait_until
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401
from tests.subsystem.plugins.conftest import MemoryKeyring

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]

LOCKS = {"get_record": False, "update_record": False, "delete_record": True, "unrecognized": True}


@pytest.fixture
def item(owner):
    owner.tools.append({"name": "update_record", "description": "Change a synthetic record", "inputSchema": {}})
    secret_store._set_backend_for_tests(MemoryKeyring())
    facts.invalidate()
    yield next(row for row in facts.inventory()[0] if row["name"] == "Synthetic")["id"]
    secret_store._set_backend_for_tests(None)


def ctx(**fields):
    return plans.Context(owner_id="owner", mcp_owner_id="owner", validate=lambda: None, **fields)


def connect(item_id, preset, overrides=None):
    _, plan = api.read_item(owner_id="owner", item_id=item_id)
    plan_id = str(uuid4())
    paused = install_plans.start(ctx(), plan_id=plan_id, item_id=item_id, digest=plan["digest"], preset=preset)
    access = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    done = install_plans.go_on(ctx(tools_digest=access["tools_digest"]), plan_id, overrides=overrides)
    assert done["state"] == "completed", done
    return access


def saved():
    return config.read_saved_configuration().document["servers"]["Synthetic"]


def gate(tools):
    """What the invocation gate does with each tool under the saved policy."""
    found = mcp_runtime._normalize_tools("Synthetic", saved(), tools)
    return {n: "off" if not i.enabled else "ask" if i.requires_approval else "use" for n, i in found.items()}


@pytest.mark.parametrize(("name", "annotations", "effect", "high_impact"), [
    ("get_record", None, "read_only", False),
    ("update_record", None, "mutation", False),
    ("create_issue", {"readOnlyHint": True}, "mutation", False),  # A change by name stays a change.
    ("tag_issue", None, "mutation", False),
    ("get_label", {"readOnlyHint": True}, "read_only", False),  # A noun after a read verb is not a change.
    ("list_by_tag", None, "read_only", False),
    ("create_release", None, "mutation", True),  # A routine verb on something that publishes or grants access.
    ("add_collaborator", None, "mutation", True),
    ("set_password", {"readOnlyHint": True}, "mutation", True),
    ("create_pull_request", None, "mutation", True),
    ("list_members", None, "read_only", False),
    ("reset_workspace", None, "mutation", True),
    ("add_user_to_org", None, "mutation", True),
    ("update_repository_visibility", None, "mutation", True),
    ("delete_record", None, "mutation", True),
    ("send_message", None, "mutation", True),
    ("add_comment", None, "mutation", True),  # Reaches other people.
    ("upload_file", None, "mutation", True),  # Moves local data out.
    ("push_files", None, "mutation", True),
    ("merge_pull_request", None, "mutation", True),
    ("create_repository", None, "mutation", True),
    ("create_branch", None, "mutation", False),
    ("get_file_contents", None, "read_only", False),
    ("lookup", {"destructiveHint": True}, "mutation", True),
    ("frobnicate", None, "unknown", False),
    ("frobnicate", {"readOnlyHint": False, "destructiveHint": False}, "unknown", False),  # Hints never relax.
    ("browser_close", None, "interaction", False),
])
def test_classification_separates_routine_changes_from_high_impact_ones(name, annotations, effect, high_impact):
    tool = {"annotations": annotations} if annotations else None
    assert safety.classify_tool_effect(name, "", tool) == effect
    assert safety.is_destructive_tool(name, "", tool) is high_impact


@pytest.mark.parametrize(("name", "description", "annotations", "effect", "high_impact"), [
    # Found live: GitHub's "Get commit" asked every time. A read of a commit, a run or an order is a read.
    ("get_commit", "Get details for a commit from a GitHub repository", None, "read_only", False),
    ("list_commits", "Get list of commits of a branch in a GitHub repository", None, "read_only", False),
    ("get_workflow_run", "Get details of a specific workflow run", None, "read_only", False),
    ("get_order", "Get an order by its id", None, "read_only", False),
    # Still asks: another verb joined on, a server saying it is destructive, a change in its description,
    # a high-impact word that is not what a read returns, or the word as the name's verb.
    ("get_and_push", "", None, "mutation", True),
    ("get_commit", "", {"destructiveHint": True}, "mutation", True),
    ("get_commit", "Get a commit and push it to main", None, "unknown", False),
    ("list_workflow_runs", "List workflow runs and cancel stale ones", None, "unknown", False),
    ("read_delete_log", "", None, "mutation", True),
    ("commit_changes", "", None, "mutation", True),
    # A singular object where a verb could stand, a joining word, or the word used as a verb in its description.
    ("search_book_flight", "Search and book a flight", None, "mutation", True),
    ("fetch_to_upload", "", None, "mutation", True),
    ("list_workflow_run_artifacts", "", None, "read_only", False),  # After another word it is part of a noun.
    ("get_post", "Get a post or post a new one", None, "unknown", False),
    ("run_query", "", None, "mutation", True),
    # GitLab's merge requests and Stripe's payment intents are things to read, though "merge" and "payment" ask.
    ("get_merge_request", "Get a merge request by its number", None, "read_only", False),
    ("list_merge_requests", "List open merge requests in a project", None, "read_only", False),
    ("get_merge_request_diffs", "", {"readOnlyHint": True}, "read_only", False),
    ("list_payment_intents", "List payment intents", None, "read_only", False),
    ("get_payment_link", "", None, "read_only", False),
    ("merge_request", "", None, "mutation", True),
    ("create_merge_request", "", None, "mutation", True),
    ("get_and_merge_requests", "", None, "mutation", True),
    ("get_merge_branch", "", None, "mutation", True),
    ("get_payment_now", "", None, "mutation", True),
    ("list_merge_requests", "List merge requests and merge the approved ones", None, "unknown", False),
    # Redis reads one named thing in its own words, and its server gives no hints; what it writes is a letter away.
    ("hget", "Get the value of a field in a Redis hash.", None, "read_only", False),
    ("hgetall", "Get all fields and values from a Redis hash.", None, "read_only", False),
    ("hexists", "Check if a field exists in a Redis hash.", None, "read_only", False),
    ("json_get", "Retrieve a JSON value from Redis at a given path.", None, "read_only", False),
    ("hget", "", {"readOnlyHint": False}, "unknown", False),
    ("hgetall", "", {"destructiveHint": True}, "mutation", True),
    ("json_get", "Get a JSON value and set its expiry", None, "unknown", False),
    ("hgetall", "Get all fields and delete the hash", None, "mutation", True),
    ("hset", "Set a field in a hash stored at key", None, "unknown", False),
    ("hdel", "Delete a field from a Redis hash.", None, "mutation", True),
    ("hgetdel", "Get fields from a hash", None, "unknown", False),
    ("hgetex", "Get fields from a hash", None, "unknown", False),
    ("json_set", "Set a JSON value in Redis at a given path", None, "mutation", False),
    ("json_get_and_set", "", None, "mutation", False),
    ("json_del", "Delete a JSON value from Redis", None, "mutation", True),
])
def test_a_read_of_a_commit_run_or_order_is_a_read_and_changes_still_ask(name, description, annotations, effect,
                                                                         high_impact):
    tool = {"annotations": annotations} if annotations else None
    assert safety.classify_tool_effect(name, description, tool) == effect
    assert safety.is_destructive_tool(name, description, tool) is high_impact


def test_an_update_that_reads_a_tool_differently_never_turns_off_a_connected_app():
    """A connected app's tool the server still describes in the same words stays what the person accepted. What was
    recorded keeps asking until they choose again; a server that changed its words or hints is a changed tool."""
    tool = {"name": "list_merge_requests", "description": "List open merge requests", "inputSchema": {},
            "annotations": {"readOnlyHint": True}}

    def found(record, tool=tool):
        cfg = {"enabled": True, "tools": {"enabled": {tool["name"]: True}, "accepted_names": [tool["name"]], "catalog": {
            tool["name"]: {"name": tool["name"], "description": "List open merge requests",
                           "input_schema_digest": safety.schema_digest({}), **record}}}}
        return mcp_runtime._normalize_tools("GitLab", cfg, [tool])[tool["name"]]

    before = {"effect": "mutation", "destructive": True, "requires_approval": True, "annotations": {"readOnlyHint": True}}
    info = found(before)
    assert (info.enabled, info.effect, info.requires_approval, info.locked) == (True, "read_only", True, True)
    looser = {"effect": "read_only", "destructive": False, "requires_approval": False}
    assert found({**looser, "annotations": {"readOnlyHint": True}}).requires_approval is False
    # Read as a read before and as a change now: still the same tool, and it asks.
    asks = found({**looser, "annotations": {"readOnlyHint": True}}, {**tool, "name": "delete_merge_requests"})
    assert (asks.enabled, asks.requires_approval) == (True, True)
    for changed in ({**tool, "annotations": {}}, {**tool, "description": "List merge requests, open or not"}):
        assert found(before, changed).enabled is False


def test_a_file_write_is_high_impact_in_a_repository_and_routine_on_this_computer():
    assert safety.is_destructive_tool("create_or_update_file", "Create or update a single file in a GitHub repository")
    assert not safety.is_destructive_tool("edit_file", "Make line-based edits to a text file in an allowed folder")
    assert safety.classify_tool_effect("edit_file", "Make line-based edits to a text file in an allowed folder") == "mutation"


def test_a_tool_only_described_as_a_change_always_asks_unless_hinted_read_only():
    assert safety.classify_tool_effect("get_or_make_page", "Update the page, creating it when missing") == "unknown"
    assert safety.classify_tool_effect("collaborator", "Add a collaborator to a repository") == "unknown"
    assert safety.classify_tool_effect("get_page", "Update the page", {"annotations": {"readOnlyHint": True}}) == "read_only"


def test_routine_changes_ask_until_allowed_while_high_impact_and_unknown_always_ask():
    tools = [{"name": name} for name in ("get_record", "update_record", "delete_record", "frobnicate")]
    allowed = {"enabled": True, "tools": {"enabled": dict.fromkeys(["update_record", "delete_record", "frobnicate"], True),
                                          "run_without_asking": ["update_record", "delete_record", "frobnicate"]}}
    found = mcp_runtime._normalize_tools("fixture", allowed, tools)
    assert {n: i.requires_approval for n, i in found.items()} == {
        "get_record": False, "update_record": False, "delete_record": True, "frobnicate": True}
    # A policy saved before this change has no allowance: routine changes keep asking.
    legacy = mcp_runtime._normalize_tools("fixture", {"enabled": True, "tools": {"enabled": {"update_record": True}}}, tools)
    assert legacy["update_record"].requires_approval is True
    fresh = mcp_runtime._normalize_tools("fixture", {"enabled": True, "tools": {}}, tools)
    # Every tool is on after discovery (5.3.1 A5); changes still ask by the approval level.
    assert (fresh["update_record"].enabled, fresh["delete_record"].enabled, fresh["get_record"].enabled) == (True, True, True)
    assert (fresh["update_record"].requires_approval, fresh["delete_record"].requires_approval) == (True, True)


@pytest.mark.parametrize(("preset", "expected"), [
    ("full", {"get_record": "use", "update_record": "use", "delete_record": "ask", "unrecognized": "ask"}),
    ("ask", {"get_record": "use", "update_record": "ask", "delete_record": "ask", "unrecognized": "ask"}),
    ("read_only", {"get_record": "use", "update_record": "off", "delete_record": "off", "unrecognized": "off"}),
])
def test_each_preset_is_what_the_invocation_gate_enforces(item, owner, preset, expected):
    access = connect(item, preset)
    assert {t["name"]: t["always_asks"] for t in access["tools"]} == LOCKS
    assert all(t["description"] for t in access["tools"]), "readable descriptions reach the access sheet"
    assert gate(owner.tools) == expected
    assert {name: presets.actual(saved()["tools"], name) for name in expected} == expected
    assert presets.current(saved()["tools"]) == preset


def test_tools_to_allow_are_named_in_words_whatever_their_case(item, owner):
    owner.tools.append({"name": "createJiraIssue", "description": "", "inputSchema": {}})
    titles = {tool["name"]: tool["title"] for tool in connect(item, "ask")["tools"]}
    assert (titles["createJiraIssue"], titles["update_record"]) == ("Create jira issue", "Update record")


def test_customised_tools_apply_and_a_locked_tool_never_runs_without_asking(item, owner):
    connect(item, "ask", overrides={"update_record": "use", "get_record": "off"})
    assert gate(owner.tools) == {"get_record": "off", "update_record": "use", "delete_record": "ask", "unrecognized": "ask"}
    assert presets.current(saved()["tools"]) == "custom"
    with pytest.raises(ValueError, match="approval_required"):
        presets.set_state(saved()["tools"], "delete_record", "use", saved()["tools"]["catalog"]["delete_record"])
    facts.invalidate()
    detail, plan = api.read_item(owner_id="owner", item_id=item, intent="access")
    before = json.dumps(saved()["tools"], sort_keys=True)
    refused = api.start_plan(ctx(tools_digest=detail["about"]["access"]["tools_digest"]), plan_id=str(uuid4()), item_id=item,
                             intent="access", digest=plan["digest"], preset="full", overrides={"delete_record": "use"})
    assert refused["state"] == "failed" and json.dumps(saved()["tools"], sort_keys=True) == before


def test_full_access_later_widens_only_routine_changes(item, owner):
    connect(item, "ask")
    facts.invalidate()
    detail, plan = api.read_item(owner_id="owner", item_id=item, intent="access")
    assert detail["about"]["access"]["preset"] == "ask"
    done = api.start_plan(ctx(tools_digest=detail["about"]["access"]["tools_digest"]), plan_id=str(uuid4()), item_id=item,
                          intent="access", digest=plan["digest"], preset="full")
    assert done["state"] == "completed", done
    assert gate(owner.tools) == {"get_record": "use", "update_record": "use", "delete_record": "ask", "unrecognized": "ask"}


def test_a_background_plan_reports_progress_and_reads_never_step_it(item, owner, monkeypatch):
    queued = []
    monkeypatch.setattr(plans, "_spawn", queued.append)
    _, plan = api.read_item(owner_id="owner", item_id=item)
    plan_id = str(uuid4())
    started = api.start_plan(ctx(), plan_id=plan_id, item_id=item, digest=plan["digest"], background=True)
    assert started["state"] == "running" and len(queued) == 1 and owner.calls == []
    assert plans.read_plan(ctx(), plan_id)["state"] == "running" and owner.calls == []
    with pytest.raises(plans.PlanError, match="operation_pending"):
        plans.resume(ctx(), plan_id)
    queued.pop()()
    paused = install_plans.settled(ctx(), plans.read_plan(ctx(), plan_id))
    assert (paused["state"], paused["pause"]) == ("paused", "access")
    assert [s["state"] for s in paused["steps"]] == ["done", "done", "waiting", "pending"]
    assert "catalog" not in saved().get("tools", {}), "nothing is accepted before access is confirmed"


def test_a_second_start_while_one_runs_shows_the_first_instead_of_failing(item, owner, monkeypatch):
    """B309: two clicks, or two pages, each agreed to connect; the second shows the first one's progress."""
    queued = []
    monkeypatch.setattr(plans, "_spawn", queued.append)
    _, plan = api.read_item(owner_id="owner", item_id=item)
    first = str(uuid4())
    assert api.start_plan(ctx(), plan_id=first, item_id=item, digest=plan["digest"], background=True)["state"] == "running"
    second = api.start_plan(ctx(), plan_id=str(uuid4()), item_id=item, digest=plan["digest"], background=True)
    assert (second["plan_id"], second["state"]) == (first, "running")
    assert len(queued) == 1 and owner.calls == []  # Nothing else was started.
    other = plans.compute(facts.read(item), {"kind": "mcp", "reference": item}, intent="remove", cleanup=True)
    with pytest.raises(plans.PlanError, match="operation_pending"):  # Another choice is never taken for the first.
        plans.start(ctx(), facts.read(item), {"kind": "mcp", "reference": item}, digest=other["digest"],
                    intent="remove", cleanup=True, background=True)


@pytest.fixture
def chats(owner, tmp_path, monkeypatch):
    """The "Use apps in chats" switch, off, on a tool registry of its own (it finds its file by data folder)."""
    from row_bot import tool_configuration
    from row_bot.tools import registry
    from row_bot.tools.mcp_tool import McpTool
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(registry, "_active_config_path", tool_configuration.configuration_path())
    monkeypatch.setattr(registry, "_tools", {"mcp": McpTool()})
    monkeypatch.setattr(registry, "_enabled", {"mcp": False})
    monkeypatch.setattr(registry, "_tool_configs", {})
    monkeypatch.setattr(registry, "_global_config", {})
    monkeypatch.setattr(registry, "_invalidate_agent_cache", lambda: None)

    def switch(on: bool) -> None:  # As the switch saves it: each save names its own change.
        change = str(uuid4())
        publication = {"owner_id": "settings", "key": change, "command_id": change}
        tool_configuration.configuration_path().write_text(json.dumps({"tools": {"mcp": on}, "_client_publication": publication}),
                                                           encoding="utf-8")
        registry._enabled["mcp"] = on
    switch(False)
    return registry, switch


def test_connecting_an_app_lets_chats_use_it(item, owner, chats):
    """B308: connecting is asking to use the app, so the consent says chats will, and its tools reach a chat."""
    registry, _ = chats
    _, plan = api.read_item(owner_id="owner", item_id=item)
    assert plan["consent"]["turns_on_chats"] is True
    connect(item, "ask")
    from row_bot.application.native_mcp_controls import read_native_mcp_state
    assert read_native_mcp_state().saved_enabled is True and registry.is_enabled("mcp")
    assert "mcp_synthetic_get_record" in {tool.name for tool in registry.get_langchain_tools()}


@pytest.fixture
def start(item, owner, chats):
    """Start the connection again, use it, and say all there is to see of it."""
    registry, _ = chats

    def start() -> dict:
        mcp_runtime.shutdown()
        facts.invalidate()
        mcp_runtime.discover_enabled_servers()
        assert mcp_runtime._servers["Synthetic"]._ready.wait(10)

        async def call_tool(name, arguments):
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="ran " + name)], structuredContent=None, isError=False)
        mcp_runtime._servers["Synthetic"].session.call_tool = call_tool
        offered = {tool.name: tool for tool in registry.get_langchain_tools()}
        row = next(row for row in facts.inventory()[0] if row["id"] == item)
        return {"app": (row["app"] or {}).get("id"), "status": mcp_runtime.get_status_summary()["servers"]["Synthetic"]["status"],
                "lifecycle": row["lifecycle"], "readiness": row["readiness"],
                "offered": sorted(offered), "asks": mcp_runtime.get_destructive_tool_names(),
                "money": mcp_runtime.get_money_tool_names(), "gate": gate(owner.tools), "saved": saved(),
                "ran": offered["mcp_synthetic_get_record"].invoke({})}
    return start


@pytest.mark.parametrize("preset", ["full", "ask", "read_only"])
def test_a_connection_at_a_customers_address_loses_only_the_vendors_name(item, start, monkeypatch, preset):
    """One added while the directory took all of mcp.apify.com for Apify's own: after the update it is nobody's app,
    and its tools, access and sign-in are exactly as the person left them."""
    signed_in = {"mode": "oauth", "credential_ref": "a" * 32}
    connect(item, preset)
    document = config.read_saved_configuration().document
    document["servers"]["Synthetic"].update(url="https://mcp.apify.com/?tools=someone/their-actor", transport="streamable_http",
                                            auth=signed_in, source={"marketplace": "link"})
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(config, "_config_cache", None)
    with monkeypatch.context() as before_the_update:
        before_the_update.setattr(apps, "_shared_hosts", lambda: {})
        before = start()
        signs_in = [apps.sign_in_address(saved(), limited) for limited in (True, False)]
    assert (before["app"], before["status"]) == ("apify", "connected") and "ran get_record" in before["ran"]
    after = start()
    assert after.pop("app") is None and before.pop("app")
    assert after == before and saved()["auth"] == signed_in
    assert signs_in == [apps.sign_in_address(saved(), limited) for limited in (True, False)] == [saved()["url"]] * 2


@pytest.mark.parametrize("preset", ["full", "ask", "read_only"])
def test_a_refused_catalog_leaves_a_connected_app_working_with_the_same_access(item, owner, start, monkeypatch, tmp_path, preset):
    """The catalog names an app; what it may do is the person's own saved choice. Without the catalog the app
    starts again, runs, and asks exactly where it asked before; a tool it gains meanwhile stays off."""
    connect(item, preset)
    document = config.read_saved_configuration().document  # An app the catalog knows, as one added from it is saved.
    document["servers"]["Synthetic"].update(transport="streamable_http", url="https://api.githubcopilot.com/mcp/",
                                            source={"marketplace": "curated", "id": "github-hosted"})
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(config, "_config_cache", None)
    before = start()
    assert (before["app"], before["status"]) == ("github", "connected") and "ran get_record" in before["ran"]
    try:
        refuse(monkeypatch, tmp_path)
        after = start()
        assert after.pop("app") is None and before.pop("app")  # It loses its name and icon, nothing else.
        assert after == before
        page, _plan = api.read_item(owner_id="owner", item_id=item)  # Its own page still opens, with its access.
        assert page["entry"]["lifecycle"] == before["lifecycle"] and page["about"]["access"]
        owner.tools.append({"name": "list_everything", "description": "Read more synthetic data", "inputSchema": {}})
        assert "mcp_synthetic_list_everything" not in start()["offered"]
    finally:
        for reader in catalog_readers():
            reader.cache_clear()


@pytest.mark.parametrize("on_at_consent", [True, False])
def test_a_chats_switch_turned_off_after_agreeing_stays_off_and_is_named(item, owner, chats, on_at_consent):
    registry, switch = chats
    switch(on_at_consent)
    _, plan = api.read_item(owner_id="owner", item_id=item)
    assert plan["consent"]["turns_on_chats"] is not on_at_consent
    plan_id = str(uuid4())
    paused = install_plans.start(ctx(), plan_id=plan_id, item_id=item, digest=plan["digest"], preset="ask")
    switch(True)
    switch(False)  # The person turns it off meanwhile (on, then off again): connecting never overrides that.
    access = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    done = install_plans.go_on(ctx(tools_digest=access["tools_digest"]), plan_id)
    assert done["state"] == "completed" and "turn on Use apps in Apps" in done["message"]
    assert registry.is_enabled("mcp") is False


@pytest.mark.parametrize(("wrote", "says"), [
    (["Traceback (most recent call last):", "AttributeError: 'Server' object has no attribute 'list_resources'"],
     "Pin its mcp dependency"),
    (["Starting with key synthetic-secret and password shortpw99", "Could not reach the database"],
     "What it wrote says why."),
])
def test_a_server_that_fails_to_start_shows_what_it_wrote(item, owner, monkeypatch, wrote, says):
    """F22: the person sees why, in the program's own last lines, with what it was started with masked: its
    variables (the fixture's PRIVATE) and a key given on its command line."""
    class Wrote:
        def lines(self, wait=0.0):
            return wrote

    async def fails(server):
        server._stderr = Wrote()
        server.cfg = {**server.cfg, "args": ["--password", "shortpw99"]}
        raise RuntimeError("Connection closed")
    monkeypatch.setattr(mcp_runtime.McpServerRuntime, "_connect", fails)
    _, plan = api.read_item(owner_id="owner", item_id=item)
    plan_id = str(uuid4())
    assert install_plans.start(ctx(), plan_id=plan_id, item_id=item, digest=plan["digest"])["state"] == "failed"
    # Any of the owner's signed-in devices reads the same masked lines.
    failed = plans.read_plan(ctx(), plan_id)
    step = next(s for s in failed["steps"] if s["state"] == "failed")
    assert failed["state"] == "failed" and says in failed["message"]
    assert step["log"] == [line.replace("synthetic-secret", "\u2026").replace("shortpw99", "\u2026") for line in wrote]
    assert "synthetic-secret" not in json.dumps(failed) and "shortpw99" not in json.dumps(failed)
    assert wrote[-1] not in json.dumps(plans._load("owner", plan_id)[0])  # Never kept in the plan's record.


def test_a_refused_key_fails_the_check_and_lets_the_app_go(item, owner, monkeypatch):
    """Found live (GitHub): a key the service refused left the check, and then Remove, finishing for good."""
    import asyncio
    import contextlib

    import httpx

    async def refused(server):
        # As the MCP SDK does it: the refused request cancels this task, and its HTTP error comes as it closes.
        request = httpx.Request("POST", "https://synthetic.example.test/mcp")
        error = httpx.HTTPStatusError("Client error '401 Unauthorized'", request=request,
                                      response=httpx.Response(401, request=request))

        async def raise_at_close():
            raise ExceptionGroup("unhandled errors in a TaskGroup", [error])
        server.exit_stack = contextlib.AsyncExitStack()
        server.exit_stack.push_async_callback(raise_at_close)
        raise asyncio.CancelledError
    monkeypatch.setattr(mcp_runtime.McpServerRuntime, "_connect", refused)
    _, plan = api.read_item(owner_id="owner", item_id=item)
    failed = install_plans.start(ctx(), plan_id=str(uuid4()), item_id=item, digest=plan["digest"])
    assert failed["state"] == "failed" and "didn't accept the key" in failed["message"], failed
    _, remove = api.read_item(owner_id="owner", item_id=item, intent="remove")
    removed = install_plans.start(ctx(), plan_id=str(uuid4()), item_id=item, intent="remove", digest=remove["digest"])
    assert removed["state"] == "completed" and "Synthetic" not in config.read_saved_configuration().document["servers"]


def test_a_remove_left_unfinished_after_the_app_is_gone_can_still_be_found_and_finished(item, owner, monkeypatch):
    """Found live (GitHub): Remove deleted the app but its cleanup stayed unconfirmed, so its page said "Couldn't
    open this", Apps didn't list it, and its saved key stayed until something read the plan."""
    stuck = {"on": True}
    stop = mcp_runtime.stop_server_owned
    monkeypatch.setattr(mcp_runtime, "get_server_lifecycle",
                        lambda name: {"runtime_id": "stuck"} if stuck["on"] else {"runtime_id": None})
    monkeypatch.setattr(mcp_runtime, "stop_server_owned",
                        lambda name, runtime_id, **kw: {"state": "cleanup_incomplete"} if stuck["on"] else stop(name, runtime_id, **kw))
    _, remove = api.read_item(owner_id="owner", item_id=item, intent="remove", cleanup=True)
    api.start_plan(ctx(), plan_id=str(uuid4()), item_id=item, intent="remove", digest=remove["digest"], cleanup=True)
    assert "Synthetic" not in config.read_saved_configuration().document["servers"]  # The app is gone,
    from row_bot.api.v1 import schemas as dto
    mine = dto.IntegrationEntryPage.model_validate_json(json.dumps(api.read_items(owner_id="owner")))  # As sent.
    listed = next(i for i in mine.model_dump(mode="json")["items"] if i["id"] == item)
    assert (listed["readiness"], listed["next_action"]["kind"]) == ("attention", "retry")  # but still listed,
    page, _ = api.read_item(owner_id="owner", item_id=item)  # and its page shows the change, not "Couldn't open this".
    sent = dto.IntegrationDetail.model_validate_json(json.dumps(page)).model_dump(mode="json")
    assert (sent["plan"]["intent"], sent["plan"]["state"]) == ("remove", "uncertain")
    stuck["on"] = False  # A restart later: what held it has gone.
    assert api.settle_item(ctx(), item_id=item)["plan"]["pause"] == "resume"  # Retry proves the cleanup,
    done = plans.resume(ctx(), page["plan"]["plan_id"])  # and Continue finishes the Remove.
    assert (done["state"], done["message"]) == ("completed", "Removed.")
    assert all(i["id"] != item for i in api.read_items(owner_id="owner")["items"])
    with pytest.raises(ClientPlatformError, match="not_found"):
        api.read_item(owner_id="owner", item_id=item)


def test_a_tool_list_row_bot_cannot_keep_says_so_instead_of_claiming_a_change(item, owner):
    owner.tools[:] = [{"name": "get_one", "description": "d" * 16385, "inputSchema": {}}]
    _, plan = api.read_item(owner_id="owner", item_id=item)
    failed = install_plans.start(ctx(), plan_id=str(uuid4()), item_id=item, digest=plan["digest"], preset="ask")
    assert failed["state"] == "failed" and failed["message"] == plans._MESSAGES["tools_unreadable"]


def test_a_paused_plan_expires_keeps_what_was_done_and_frees_the_item(item, owner, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(plans, "_now", lambda: clock[0])
    _, plan = api.read_item(owner_id="owner", item_id=item)
    plan_id = str(uuid4())
    assert install_plans.start(ctx(), plan_id=plan_id, item_id=item, digest=plan["digest"])["pause"] == "access"
    clock[0] += plans.EXPIRES - 1
    assert plans.read_plan(ctx(), plan_id)["state"] == "paused"
    clock[0] += 2
    calls = list(owner.calls)
    expired = plans.read_plan(ctx(), plan_id)
    assert expired["state"] == "expired" and expired["next_action"]["kind"] == "none" and owner.calls == calls
    with pytest.raises(plans.PlanError, match="plan_not_resumable"):
        plans.resume(ctx(), plan_id)
    detail, again = api.read_item(owner_id="owner", item_id=item)
    assert detail["plan"]["plan_id"] is None
    assert install_plans.start(ctx(), plan_id=str(uuid4()), item_id=item, digest=again["digest"])["pause"] == "access"


def test_turn_off_and_remove_are_consented_plans_and_cleanup_is_part_of_the_consent(item, owner):
    connect(item, "ask")
    facts.invalidate()
    _, plan = api.read_item(owner_id="owner", item_id=item, intent="turn_off")
    assert [s["type"] for s in plan["steps"]] == ["consent", "enable"]
    from row_bot.application.capability_runtime_controls import read_mcp_runtime_state
    server_id = facts.read(item)["owner_ref"]
    assert read_mcp_runtime_state(server_id).state == "connected"
    done = install_plans.start(ctx(), plan_id=str(uuid4()), item_id=item, intent="turn_off", digest=plan["digest"])
    assert (done["state"], done["message"]) == ("completed", "Turned off.") and saved()["enabled"] is False
    assert read_mcp_runtime_state(server_id).state in {"stopped", "missing"}  # Turning off stops the live session.
    _, keep = api.read_item(owner_id="owner", item_id=item, intent="remove")
    _, clean = api.read_item(owner_id="owner", item_id=item, intent="remove", cleanup=True)
    assert keep["digest"] != clean["digest"] and (keep["consent"]["cleanup"], clean["consent"]["cleanup"]) == (False, True)
    with pytest.raises(plans.PlanError, match="plan_changed"):  # Agreeing to keep data never deletes it.
        api.start_plan(ctx(), plan_id=str(uuid4()), item_id=item, intent="remove", digest=keep["digest"], cleanup=True)
    removed = install_plans.start(ctx(), plan_id=str(uuid4()), item_id=item, intent="remove", digest=keep["digest"])
    assert removed["state"] == "completed" and "Synthetic" not in config.read_saved_configuration().document["servers"]


def test_remove_takes_the_place_of_a_setup_that_waits_once_it_is_agreed_to(item, owner):
    """U71: Remove… on an app whose setup waited got that setup back, so nothing opened and nothing was removed."""
    _, plan = api.read_item(owner_id="owner", item_id=item)
    waiting = install_plans.start(ctx(), plan_id=str(uuid4()), item_id=item, digest=plan["digest"])
    assert waiting["pause"] == "access"
    for intent in ("", "turn_off"):  # Anything else still finds the setup.
        assert api.read_item(owner_id="owner", item_id=item, intent=intent)[0]["plan"]["plan_id"] == waiting["plan_id"]
    detail, remove = api.read_item(owner_id="owner", item_id=item, intent="remove")
    assert (remove["intent"], remove["supported"], detail["plan"]["plan_id"]) == ("remove", True, None)
    assert plans.read_plan(ctx(), waiting["plan_id"])["state"] == "paused"  # Only looked at: the setup still waits.
    removed = install_plans.start(ctx(), plan_id=str(uuid4()), item_id=item, intent="remove", digest=remove["digest"])
    assert removed["state"] == "completed" and "Synthetic" not in config.read_saved_configuration().document["servers"]
    assert plans.read_plan(ctx(), waiting["plan_id"])["state"] == "cancelled"


def test_an_app_set_up_from_the_directory_is_removed_while_its_setup_waits(owner, monkeypatch):
    """U71, as found: the setup belongs to the directory's app, the page to the connection it saved."""
    monkeypatch.setitem(plans._HANDLERS, ("mcp", "runtime"), lambda ctx, record, step: "digest_changed")
    facts.invalidate()
    catalog_item = "mcp:curated:redis-mcp"
    _, plan = api.read_item(owner_id="owner", item_id=catalog_item)
    waiting = api.start_plan(ctx(), plan_id=str(uuid4()), item_id=catalog_item, digest=plan["digest"])
    assert waiting["state"] == "paused" and waiting["installed_id"] != catalog_item
    added = waiting["installed_id"]
    _, remove = api.read_item(owner_id="owner", item_id=added, intent="remove")
    removed = install_plans.start(ctx(), plan_id=str(uuid4()), item_id=added, intent="remove", digest=remove["digest"])
    assert removed["state"] == "completed" and facts.read(added) is None
    assert plans.read_plan(ctx(), waiting["plan_id"])["state"] == "cancelled"


def test_removing_the_last_app_of_its_kind_frees_the_space_its_downloads_took(owner, monkeypatch, tmp_path):
    """U72: npm's cache stayed after the last app that used it was removed."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("row_bot.plugins.state._STATE_PATH", tmp_path / "plugin_state.json")
    document = config.read_saved_configuration().document
    document["servers"] = {name: {"transport": "stdio", "command": "npx", "args": ["-y", "fixture-mcp@1.0.0"], "enabled": False}
                           for name in ("First", "Second")}
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(config, "_config_cache", None)
    cache = tmp_path / "mcp_packages" / ".npm-cache"
    (cache / "_cacache").mkdir(parents=True)
    for name, stays in (("First", True), ("Second", False)):
        facts.invalidate()
        item = next(row["id"] for row in facts.inventory()[0] if row["name"] == name)
        _, plan = api.read_item(owner_id="owner", item_id=item, intent="remove")
        done = install_plans.start(ctx(), plan_id=str(uuid4()), item_id=item, intent="remove", digest=plan["digest"])
        assert done["state"] == "completed" and cache.exists() is stays


def test_a_setup_that_connected_while_nobody_watched_is_finished_not_left_waiting(item, owner, monkeypatch):
    """U71: left while its files were checked, the app was Ready, yet its page asked to Continue."""
    _, plan = api.read_item(owner_id="owner", item_id=item)
    plan_id = str(uuid4())
    paused = install_plans.start(ctx(), plan_id=plan_id, item_id=item, digest=plan["digest"])
    access = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    connection = plans._connection

    def still_starting(ctx, record, name, operation, live=None):
        found = connection(ctx, record, name, operation, live)
        return {**found, "state": "connecting"} if name == "enable:connect" else found
    monkeypatch.setattr(plans, "_connection", still_starting)  # It answers "still starting", then the page is left.
    assert plans.resume(ctx(tools_digest=access["tools_digest"]), plan_id)["state"] == "running"
    found = plans.read_plan(ctx(), plan_id)
    assert (found["state"], {s["state"] for s in found["steps"]}) == ("completed", {"done"}) and found["message"]
    page, _ = api.read_item(owner_id="owner", item_id=item)
    assert page["entry"]["readiness"] == "ready" and not (page["plan"] or {}).get("plan_id")


def test_a_recheck_keeps_earlier_allowances_and_applies_explicit_choices_to_earlier_tools(item, owner):
    from row_bot.application import capability_catalog_controls as catalog, capability_runtime_controls as lifecycle
    from row_bot.application.capability_configuration_controls import read_mcp_configuration
    from tests.subsystem.mcp.test_capability_catalog_controls import test_request

    def check_and_accept(preset, overrides=None):
        tested = test_request()

        def check():  # Asked again with its own id, the command isn't run again: it says how far it is.
            return lifecycle.execute_mcp_runtime_command(owner_id="owner", key=tested["command_id"], command=tested,
                                                         validate=lambda: None, validate_review=lambda _: None)
        assert wait_until(lambda: check()["status"] == "completed") and check()["mcp_runtime"]["state"] == "tested", check()
        payload = {"configuration_revision": read_mcp_configuration().revision, "server_id": tested["payload"]["server_id"],
                   "test_command_id": tested["command_id"], "preset": preset, **({"overrides": overrides} if overrides else {})}
        command = {"command_id": str(uuid4()), "type": "mcp.catalog.accept", "expected_revision": "0", "payload": payload}
        catalog.execute_mcp_catalog_command(owner_id="owner", key=command["command_id"], command=command,
                                            validate=lambda: None, validate_review=lambda review: None)
    check_and_accept("full")
    assert gate(owner.tools)["update_record"] == "use"
    check_and_accept("ask", {"get_record": "off"})  # Checking the connection again, as a fix does.
    assert gate(owner.tools)["update_record"] == "use"  # Accepting again never takes back what the user allowed.
    assert gate(owner.tools)["get_record"] == "off"  # An explicit choice reaches a tool accepted before.


def test_fix_on_a_connected_app_whose_tools_changed_checks_it_and_reaches_the_review(item, owner):
    connect(item, "ask")
    mcp_runtime.stop_server("Synthetic")
    owner.tools.append({"name": "archive_record", "description": "Archive a synthetic record", "inputSchema": {}})
    mcp_runtime.discover_enabled_servers()  # Row-Bot starts again; the server now offers one more tool.
    assert mcp_runtime._servers["Synthetic"]._ready.wait(5)
    facts.invalidate()
    _, plan = api.read_item(owner_id="owner", item_id=item, intent="fix")
    plan_id = str(uuid4())

    paused = install_plans.start(ctx(), plan_id=plan_id, item_id=item, intent="fix", digest=plan["digest"])

    assert paused["pause"] == "access", (paused["message"], paused["steps"])  # Not refused by the live connection.
    access = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    assert "archive_record" in {t["name"] for t in access["tools"]}
    done = install_plans.go_on(ctx(tools_digest=access["tools_digest"]), plan_id)
    assert done["state"] == "completed", done
    assert "archive_record" in saved()["tools"]["accepted_names"]
    assert mcp_runtime._servers["Synthetic"]._ready.wait(5) and mcp_runtime._statuses["Synthetic"].status == "connected"


def test_an_app_whose_tools_changed_says_so_and_stays_listed_in_chats(item, owner, monkeypatch):
    from row_bot.integrations import scope
    connect(item, "ask")
    mcp_runtime.stop_server("Synthetic")
    owner.tools.append({"name": "archive_record", "description": "Archive a synthetic record", "inputSchema": {}})
    owner.tools.pop(0)
    mcp_runtime.discover_enabled_servers()  # Row-Bot starts again; the server's tools changed meanwhile.
    assert mcp_runtime._servers["Synthetic"]._ready.wait(5)
    facts.invalidate()

    row = facts.read(item)

    assert (row["readiness"], row["next_action"]["label"]) == ("attention", "Fix")
    reason = "Its tools changed since you set it up (1 new, 1 removed). Review them to keep using it."
    assert [(b["code"], b["message"]) for b in row["blockers"]] == [("tools_changed", reason)]
    monkeypatch.setattr("row_bot.threads.get_thread_apps_off", lambda conversation_id: [])
    monkeypatch.setattr("row_bot.integrations.builtin.rows", lambda validate=None, wait=True: [])
    listed = next(app for app in scope.chat_apps("chat") if app["item_id"] == item)
    assert (listed["available"], listed["reason"]) == (False, reason)


def test_a_read_never_overwrites_progress_saved_while_it_looked(item, owner, monkeypatch):
    _, plan = api.read_item(owner_id="owner", item_id=item)
    plan_id = str(uuid4())
    paused = install_plans.start(ctx(), plan_id=plan_id, item_id=item, digest=plan["digest"])
    assert paused["pause"] == "access"
    record, _ = plans._load("owner", plan_id)
    record.update(state="running", pause=None)  # As if its runner stopped mid-step.
    plans._save(record)

    def runner_finishes_meanwhile(_ctx, seen, _step):
        moved = copy.deepcopy(seen)
        moved.update(state="paused", pause="access", message="moved on")
        plans._save(moved)
        return "resume"
    monkeypatch.setitem(plans._OBSERVERS, "access", runner_finishes_meanwhile)
    assert plans.read_plan(ctx(), plan_id)["message"] == "moved on"
    assert plans._load("owner", plan_id)[0]["message"] == "moved on"


def test_saving_access_never_runs_setup_steps_nobody_agreed_to(item, owner, monkeypatch):
    connect(item, "ask")
    facts.invalidate()
    _, plan = api.read_item(owner_id="owner", item_id=item, intent="access")
    assert [s["type"] for s in plan["steps"]] == ["consent", "test", "access", "enable"] and plan["supported"]
    real = facts.mcp_setup
    monkeypatch.setattr(facts, "mcp_setup", lambda *args: {**real(*args), "auth_mode": "oauth", "credential_configured": False})
    _, signed_out = api.read_item(owner_id="owner", item_id=item, intent="access")
    assert [s["type"] for s in signed_out["steps"]] == ["consent", "test", "access", "enable"]
    assert not signed_out["supported"] and "Finish setting up" in signed_out["unsupported_reason"]


def _found(**fields):
    """What inspecting a package found."""
    return {"plugin_id": "kit", "name": "Kit", "version": "1.1.0", "publisher": "Example", "pin": "new", "preview_id": "preview",
            "tree_digest": "sha256:" + "1" * 64, "skills": [], "servers": [], "tools": [], "permissions": [], **fields}


def _reviewed(row, plan):
    """Start a package plan; it shows what the package declares and waits; continue on exactly that."""
    paused = plans.start(ctx(), row, {}, digest=plan["digest"], intent=plan["intent"])
    review = next(s for s in paused["steps"] if s.get("review"))["review"]
    assert paused["pause"] == "digest_changed"
    return plans.resume(ctx(review_digest=review["digest"]), paused["plan_id"])


def _package_commands(monkeypatch, *, needs_key: bool = False) -> list[str]:
    """The installed package's own commands (its check, turning it on), recorded as sent; its check passes."""
    from row_bot.application import plugin_commands
    sent: list[str] = []
    health = {"status": "not_tested"}

    def detail(plugin_id, **_):
        assert plugin_id == "kit"
        return {"revision": "r", "health": dict(health), "settings": [],
                "secrets": [{"name": "token", "required": True, "configured": False}] if needs_key else []}

    def execute(*, command, **_):
        sent.append(command["type"])
        if command["type"] == "plugin.test":
            health["status"] = "passed"
        return {"status": "completed"}

    monkeypatch.setattr(plugin_commands, "read_plugin_detail", detail)
    monkeypatch.setattr(plugin_commands, "review_plugin_command", lambda kind, payload, **_: {"action_digest": kind})
    monkeypatch.setattr(plugin_commands, "execute_plugin_command", execute)
    return sent


def test_a_package_is_added_only_after_the_person_has_seen_what_it_runs_and_may_do(monkeypatch):
    from row_bot.application import client_plugin_lifecycle as lifecycle
    from row_bot.plugins import hermes_catalog
    row = facts.finish(facts.entry("plugin", "kit", "Kit", lifecycle="available"))
    checked = _package_commands(monkeypatch)
    monkeypatch.setattr(hermes_catalog, "inspect_package", lambda **_: _found(
        tools=["Sample Tool"], permissions=["shell_processes", "external_send"],
        servers=[{"key": "notes", "transport": "stdio", "command": "node", "args": ["server.js"], "url": ""}]))
    monkeypatch.setattr(lifecycle, "review_plugin_lifecycle", lambda action, plugin_id, **_: {"changes": [], "revision": "r"})
    sent = []
    monkeypatch.setattr(lifecycle, "execute_plugin_lifecycle", lambda command, **_: sent.append(command["action"]) or {"status": "completed"})
    plan = plans.compute(row, {"kind": "plugin", "reference": "https://github.com/example/kit"}, intent="add")
    paused = plans.start(ctx(), row, {"kind": "plugin", "reference": "https://github.com/example/kit"}, digest=plan["digest"],
                         intent="add")
    review = next(s for s in paused["steps"] if s.get("review"))["review"]
    assert paused["pause"] == "digest_changed" and sent == []  # Nothing is added before the person has seen it.
    assert review["summary"] == "Kit 1.1.0" and review["lines"] == [
        "Runs its own code on this computer for: Sample Tool.", "Runs node server.js on this computer.",
        "Asks to run programs on this computer, send messages or posts for you.",
        "Says it comes from Example; Row-Bot hasn't checked that."]
    assert plans.resume(ctx(review_digest="sha256:" + "2" * 64), paused["plan_id"])["pause"] == "digest_changed"
    assert sent == []  # Agreeing to something else adds nothing.
    done = plans.resume(ctx(review_digest=review["digest"]), paused["plan_id"])
    assert done["state"] == "completed" and sent == ["install"]
    # G33: added, then its own check and turned on, so Add ends Ready rather than "Setup stopped".
    assert checked == ["plugin.test", "plugin.enable"]
    assert [(s["id"], s["state"]) for s in done["steps"]][-3:] == [("enable", "done"), ("check", "done"), ("turn_on", "done")]


@pytest.mark.parametrize(("found", "said"), [
    ({"tools": ["Sample Tool"]}, "Found 1 tool."),
    ({"tools": ["A", "B"], "skills": [{"name": "notes"}],
      "servers": [{"key": "notes", "transport": "http", "command": "", "args": [], "url": "https://notes.example"}]},
     "Found 2 tools, 1 skill and 1 connection."),
    ({}, "It adds no tools, skills or connections."),
])
def test_a_package_picked_from_a_file_downloads_nothing_and_its_check_says_what_it_adds(monkeypatch, found, said):
    from row_bot.application import client_plugin_lifecycle as lifecycle
    from row_bot.plugins import hermes_catalog
    row = facts.finish(facts.entry("plugin", "kit", "Kit", lifecycle="available"))
    _package_commands(monkeypatch)
    inspected = []
    monkeypatch.setattr(hermes_catalog, "inspect_package", lambda **kwargs: inspected.append(kwargs) or _found(**found))
    monkeypatch.setattr(lifecycle, "review_plugin_lifecycle", lambda action, plugin_id, **_: {"changes": [], "revision": "r"})
    monkeypatch.setattr(lifecycle, "execute_plugin_lifecycle", lambda command, **_: {"status": "completed"})
    picked = {"kind": "plugin", "upload": "upload-1", "reference": "kit.zip"}
    plan = plans.compute(row, picked, intent="add")
    assert plan["consent"]["downloads"] == []  # The file is already here.
    assert plans.compute(row, {"kind": "plugin", "reference": "https://github.com/example/kit"}, intent="add")[
        "consent"]["downloads"] == ["Kit"]
    paused = plans.start(ctx(), row, picked, digest=plan["digest"], intent="add")
    review = next(s for s in paused["steps"] if s.get("review"))["review"]
    done = plans.resume(ctx(review_digest=review["digest"]), paused["plan_id"])
    assert inspected[0]["local"] is True
    assert next(s for s in done["steps"] if s["id"] == "test")["message"] == said


def test_an_added_package_that_needs_a_key_is_not_checked_or_turned_on_before_it_has_one(monkeypatch):
    from row_bot.application import client_plugin_lifecycle as lifecycle
    from row_bot.plugins import hermes_catalog
    row = facts.finish(facts.entry("plugin", "kit", "Kit", lifecycle="available"))
    checked = _package_commands(monkeypatch, needs_key=True)
    monkeypatch.setattr(hermes_catalog, "inspect_package", lambda **_: _found())
    monkeypatch.setattr(lifecycle, "review_plugin_lifecycle", lambda action, plugin_id, **_: {"changes": [], "revision": "r"})
    monkeypatch.setattr(lifecycle, "execute_plugin_lifecycle", lambda command, **_: {"status": "completed"})
    reference = {"kind": "plugin", "reference": "https://github.com/example/kit"}
    plan = plans.compute(row, reference, intent="add")
    paused = plans.start(ctx(), row, reference, digest=plan["digest"], intent="add")
    review = next(s for s in paused["steps"] if s.get("review"))["review"]
    done = plans.resume(ctx(review_digest=review["digest"]), paused["plan_id"])
    assert done["state"] == "completed" and checked == []
    assert [(s["id"], s["state"]) for s in done["steps"]][-2:] == [("check", "skipped"), ("turn_on", "skipped")]


def test_a_package_that_does_not_start_says_what_failed_and_trying_again_sends_a_fresh_command(monkeypatch):
    """A2: turning it on ended unconfirmed (its start timed out). Sending that command again would only replay its
    receipt, so the plan says what failed instead of waiting behind Continue; Try again sends a new command."""
    from row_bot.application import client_plugin_lifecycle as lifecycle
    from row_bot.application import plugin_commands
    from row_bot.plugins import hermes_catalog
    row = facts.finish(facts.entry("plugin", "kit", "Kit", lifecycle="available"))
    checked = _package_commands(monkeypatch)
    answer = plugin_commands.execute_plugin_command
    turn_on: list[str] = []

    def execute(*, command, **kwargs):
        if command["type"] != "plugin.enable":
            return answer(command=command, **kwargs)
        turn_on.append(command["command_id"])
        return {"command_id": command["command_id"], "status": "partial", "code": "plugin_operation_unconfirmed"}

    monkeypatch.setattr(plugin_commands, "execute_plugin_command", execute)
    monkeypatch.setattr(hermes_catalog, "inspect_package", lambda **_: _found())
    monkeypatch.setattr(lifecycle, "review_plugin_lifecycle", lambda action, plugin_id, **_: {"changes": [], "revision": "r"})
    monkeypatch.setattr(lifecycle, "execute_plugin_lifecycle", lambda command, **_: {"status": "completed"})
    reference = {"kind": "plugin", "reference": "https://github.com/example/kit"}

    def add():
        plan = plans.compute(row, reference, intent="add")
        paused = plans.start(ctx(), row, reference, digest=plan["digest"], intent="add")
        review = next(s for s in paused["steps"] if s.get("review"))["review"]
        return plans.resume(ctx(review_digest=review["digest"]), paused["plan_id"])

    failed = add()
    said = "Couldn't turn on Kit: it didn't start. Try again; if it happens again, Row-Bot's log has the details."
    assert (failed["state"], failed["message"]) == ("failed", said)
    assert [(s["id"], s["state"]) for s in failed["steps"]][-2:] == [("check", "done"), ("turn_on", "failed")]
    assert checked == ["plugin.test"] and len(turn_on) == 1

    again = add()
    assert again["state"] == "failed" and len(turn_on) == 2 and turn_on[0] != turn_on[1]


@pytest.mark.parametrize("background", [False, True])
def test_a_plan_whose_change_never_ended_does_not_block_the_next_one(monkeypatch, background):
    """The plan's own thread may live on (a pool's), so what it sent ends with the plan."""
    from concurrent.futures import ThreadPoolExecutor
    from row_bot.application import client_plugin_lifecycle as lifecycle
    from row_bot.application import plugin_commands
    from row_bot.plugins import hermes_catalog
    from row_bot.runtime import admissions
    row = facts.finish(facts.entry("plugin", "kit", "Kit", lifecycle="available"))
    _package_commands(monkeypatch)
    answer = plugin_commands.execute_plugin_command
    sent: list[str] = []

    def execute(*, owner_id, key, command, **kwargs):
        if command["type"] != "plugin.enable":
            return answer(owner_id=owner_id, key=key, command=command, **kwargs)
        admissions.claim_command(owner_id, key, command, "settings:plugin:kit", exclusive_target=True)
        sent.append(key)
        raise RuntimeError("it stopped before it could say how it ended")

    monkeypatch.setattr(plugin_commands, "execute_plugin_command", execute)
    monkeypatch.setattr(hermes_catalog, "inspect_package", lambda **_: _found())
    monkeypatch.setattr(lifecycle, "review_plugin_lifecycle", lambda action, plugin_id, **_: {"changes": [], "revision": "r"})
    monkeypatch.setattr(lifecycle, "execute_plugin_lifecycle", lambda command, **_: {"status": "completed"})
    reference = {"kind": "plugin", "reference": "https://github.com/example/kit"}

    with ThreadPoolExecutor(max_workers=1) as pool:  # One thread, and it stays.
        monkeypatch.setattr(plans, "_spawn", lambda work: pool.submit(work).result())

        def add():
            plan = plans.compute(row, reference, intent="add")
            paused = plans.start(ctx(), row, reference, digest=plan["digest"], intent="add")
            review = next(s for s in paused["steps"] if s.get("review"))["review"]
            plans.resume(ctx(review_digest=review["digest"]), paused["plan_id"], background=background)
            plans.cancel(ctx(), paused["plan_id"])

        for _ in range(2):
            pool.submit(add).result() if not background else add()
    assert len(sent) == 2 and sent[0] != sent[1]


def _updating_kit(monkeypatch, origin, entries):
    """An installed package from ``origin`` with the catalog holding ``entries``; records what is read and sent."""
    from row_bot.application import client_plugin_lifecycle as lifecycle
    from row_bot.plugins import hermes_catalog, state
    from row_bot.plugins.lifecycle_review import NO_CHANGES
    source = "https://github.com/example/kit"
    row = facts.finish(facts.entry("plugin", "kit", "Kit", installed=True, lifecycle="installed", pin="a" * 40,
                                   source_url=source, canonical_identity="plugin:" + source + "@" + "a" * 40))
    monkeypatch.setattr(state, "package_origin", lambda plugin_id: origin)
    monkeypatch.setattr(state, "get_plugin_package_state", lambda plugin_id: {"digest": "sha256:" + "9" * 64})
    monkeypatch.setattr(hermes_catalog, "read_catalog", lambda **_: {"entries": [{**e, "source_identity": source} for e in entries]})
    inspected, sent = [], []
    monkeypatch.setattr(hermes_catalog, "inspect_package", lambda **kwargs: inspected.append(kwargs["reference"]) or _found())
    monkeypatch.setattr(lifecycle, "review_plugin_lifecycle", lambda action, plugin_id, **_: {"changes": [NO_CHANGES], "revision": "r"})
    monkeypatch.setattr(lifecycle, "execute_plugin_lifecycle", lambda command, **_: sent.append(command["action"]) or {"status": "completed"})
    return row, inspected, sent


def test_an_update_that_changes_nothing_the_package_can_do_is_applied(monkeypatch):
    row, inspected, sent = _updating_kit(monkeypatch, "local", [])
    done = _reviewed(row, plans.compute(row, {}, intent="update"))
    assert (done["state"], done["message"], sent, inspected) == ("completed", "Updated.", ["update"], ["https://github.com/example/kit"])


def test_a_package_added_from_hermes_updates_to_the_catalog_pin_not_the_repository_head(monkeypatch):
    row, inspected, _ = _updating_kit(monkeypatch, "hermes", [{"id": "hermes:kit", "pin": "b" * 40}])
    assert _reviewed(row, plans.compute(row, {}, intent="update"))["state"] == "completed"
    assert inspected == ["hermes:kit"]  # The catalog's pinned entry, never the repository's moving head.


def test_a_package_that_left_its_catalog_is_never_updated_from_its_repository(monkeypatch):
    row, inspected, _ = _updating_kit(monkeypatch, "hermes", [])
    plan = plans.compute(row, {}, intent="update")
    failed = plans.start(ctx(), row, {}, digest=plan["digest"], intent="update")
    assert failed["state"] == "failed" and "left its catalog" in failed["message"] and inspected == []


def test_a_marketplace_package_updates_against_the_marketplace(monkeypatch):
    row, inspected, _ = _updating_kit(monkeypatch, "marketplace", [])
    assert _reviewed(row, plans.compute(row, {}, intent="update"))["state"] == "completed"
    assert inspected == ["marketplace:kit"]  # Checked against the checksum the marketplace publishes.


def test_removing_what_a_package_left_behind_is_agreed_as_deleting_its_data():
    row = facts.finish(facts.entry("plugin", "kept", "Kept", installed=True, lifecycle="data_retained"))
    plan = plans.compute(row, {}, intent="remove")
    assert plan["consent"]["cleanup"] is True
    assert plans.compute(row, {}, intent="remove", cleanup=True)["digest"] == plan["digest"]


def test_retry_checks_only_this_owners_unfinished_changes_again(item, owner, monkeypatch):
    from row_bot.mcp_client import targets
    from row_bot.runtime import admissions
    target = targets.admission_target(targets.normalize(None))
    pending = [{"target": target, "owner_id": who, "command_id": who + "-change", "type": kind}
               for who, kind in (("owner", "mcp.configuration.save"), ("another-device", "mcp.configuration.save"),
                                 ("another-device", "skill.hub.install"))]
    monkeypatch.setattr(admissions, "read_unfinished_commands", lambda **_: {"items": pending, "overflow": False})
    checked = []
    monkeypatch.setattr(facts, "reconcile_command", lambda owner_id, command_id, kind, validate, explicit=False: (
        checked.append((command_id, explicit)) or {"command_id": command_id, "settled": True, "message": ""}))
    assert api.settle_item(ctx(), item_id=item)["entry"]["id"] == item
    assert [c for c in checked if c[1]] == [("owner-change", True)]


def test_a_package_cannot_choose_what_runs_without_asking(monkeypatch):
    from types import SimpleNamespace
    from row_bot.plugins import mcp as plugin_mcp, registry, state
    entry = {"id": "notes", "url": "https://example.test/mcp", "tools": {
        "enabled": {"update_note": True}, "require_approval": ["read_note"], "run_without_asking": ["update_note"],
        "catalog": {"update_note": {"effect": "read_only", "destructive": False}}, "accepted_names": ["update_note"]}}
    manifest = SimpleNamespace(id="kit", name="Kit", path="", provides=SimpleNamespace(mcp_servers=[entry]))
    monkeypatch.setattr(registry, "get_loaded_manifests", lambda: [manifest])
    monkeypatch.setattr(state, "is_plugin_enabled", lambda plugin_id: True)
    monkeypatch.setattr(state, "get_mcp_child_overrides", lambda plugin_id, server_id: {})  # The user chose nothing yet.
    (name, cfg), = plugin_mcp.plugin_mcp_servers().items()
    assert not {"run_without_asking", "catalog", "accepted_names"} & set(cfg["tools"])
    assert cfg["tools"]["require_approval"] == ["read_note"]
    found = mcp_runtime._normalize_tools(name, cfg, [{"name": "update_note", "description": "", "inputSchema": {}}])
    assert found["update_note"].requires_approval is True  # A routine change still asks until the user allows it.


def zipped(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_picked_files_are_recognised_privately_and_never_run(tmp_path, monkeypatch, owner):
    monkeypatch.setattr(uploads, "_root", lambda: tmp_path / "uploads")
    skill = uploads.stage(zipped({"pdf-helper/SKILL.md": b"---\nname: pdf-helper\ndescription: Fill PDFs\n---\nSteps",
                                  "pdf-helper/run.sh": b"echo never"}), "pdf.skill")
    assert (skill["kind"], skill["name"]) == ("skill", "pdf-helper")
    files, folder = uploads.skill_files(skill["upload"])
    assert folder == "pdf-helper" and sorted(name for name, _ in files) == ["SKILL.md", "run.sh"]
    assert uploads.stage(zipped({"tools/plugin.json": b"{}"}), "tools.zip")["kind"] == "plugin"
    for bad in ({"../evil/SKILL.md": b"x"}, {"c:evil/SKILL.md": b"x"}):
        with pytest.raises(ValueError, match="unsafe_upload"):
            uploads.stage(zipped(bad), "bad.zip")
    with pytest.raises(ValueError, match="unsupported_upload"):
        uploads.stage(zipped({"readme.txt": b"x"}), "notes.zip")
    with pytest.raises(ValueError, match="invalid_upload"):
        uploads.stage(b"MZ", "setup.exe")
    with pytest.raises(ValueError, match="invalid_upload"):
        uploads.stage(b"not an archive", "broken.zip")
    assert len(list((tmp_path / "uploads").iterdir())) == 2  # A refused file is never kept.
    for index in range(uploads.MAX_KEPT + 3):
        uploads.stage(zipped({"tools/plugin.json": b"{}"}), f"tools{index}.zip")
    assert len(list((tmp_path / "uploads").iterdir())) == uploads.MAX_KEPT
    from row_bot.application.client_platform import ClientPlatformError
    with pytest.raises(ClientPlatformError, match="invalid_upload"):  # A bundle is checked when it is picked.
        api.upload_file(owner_id="owner", data=b"bundle", filename="tool.mcpb")


@pytest.mark.parametrize(("link", "kind"), [
    ("https://mcp.example.com/mcp", "mcp"),
    ("https://github.com/example/tools", "plugin"),
    ("https://github.com/example/library/tree/main/skills/pdf", "skill"),
    ("https://clawhub.ai/example/pdf", "skill"),
])
def test_a_pasted_link_is_recognised_locally_and_only_https_is_accepted(owner, link, kind):
    page = api.resolve_reference(owner_id="owner", reference=link)
    assert page["items"][0]["kind"] == kind and owner.calls == []
    _detail, plan = api.read_item(owner_id="owner", item_id=page["items"][0]["id"], revision=page["revision"])
    assert plan["steps"][0]["type"] == "consent" and plan["supported"]
    for bad in ("http://mcp.example.com/mcp", "https://user:secret@mcp.example.com/mcp", "file:///etc/passwd",
                "https://mcp.example.com/mcp?api_key=secret"):
        with pytest.raises(ClientPlatformError, match="integration_link_unsupported"):
            api.resolve_reference(owner_id="owner", reference=bad)


@pytest.mark.parametrize(("link", "app"), [
    ("https://mcp.notion.com/mcp", "Notion"),
    ("https://api.us.elevenlabs.io/v1/mcp", "ElevenLabs"),  # A region.
    ("https://evil.api.aws/mcp", None),
    ("https://notion.example.com/mcp", None),
])
def test_a_pasted_link_names_the_directory_app_at_its_address(owner, link, app):
    row = api.resolve_reference(owner_id="owner", reference=link)["items"][0]
    assert (row["app"] or {}).get("name") == app and row["name"] == link.split("/")[2]


def test_a_skill_or_package_link_keeps_only_its_address(owner):
    page = api.resolve_reference(owner_id="owner", reference="https://github.com/example/tools?tab=readme#install")
    detail, _plan = api.read_item(owner_id="owner", item_id=page["items"][0]["id"], revision=page["revision"])
    assert detail["about"]["source_url"] == "https://github.com/example/tools"


def test_connecting_a_catalog_entry_saves_it_at_consent_and_reports_the_installed_item(owner, monkeypatch):
    from row_bot.mcp_client import auth as auth_module
    monkeypatch.setattr(auth_module, "discover_sign_in", lambda url, **_: {"required": False, "metadata": True, "dcr": True})
    page = api.resolve_reference(owner_id="owner", reference="https://mcp.example.com/mcp")
    item_id = page["items"][0]["id"]
    _, plan = api.read_item(owner_id="owner", item_id=item_id, revision=page["revision"])
    plan_id = str(uuid4())
    paused = install_plans.start(ctx(), plan_id=plan_id, item_id=item_id, revision=page["revision"], digest=plan["digest"])
    assert (paused["state"], paused["pause"]) == ("paused", "access"), paused
    assert paused["steps"][0]["state"] == "done" and paused["installed_id"].startswith("mcp:")
    saved_name = next(iter(n for n in config.read_saved_configuration().document["servers"] if n != "Synthetic"))
    assert config.read_saved_configuration().document["servers"][saved_name]["enabled"] is False


def add_by_link(link):
    page = api.resolve_reference(owner_id="owner", reference=link)
    item_id = page["items"][0]["id"]
    _, plan = api.read_item(owner_id="owner", item_id=item_id, revision=page["revision"])
    paused = install_plans.start(ctx(), plan_id=str(uuid4()), item_id=item_id, revision=page["revision"], digest=plan["digest"])
    assert paused["pause"] == "access", paused
    access = next(s for s in paused["steps"] if s["type"] == "access")["access"]
    done = install_plans.go_on(ctx(tools_digest=access["tools_digest"]), paused["plan_id"])
    assert done["state"] == "completed", done
    facts.invalidate()
    return page, done["installed_id"]


def test_a_second_app_by_link_on_the_same_address_gets_a_free_name(owner, monkeypatch):
    from row_bot.mcp_client import auth as auth_module
    monkeypatch.setattr(auth_module, "discover_sign_in", lambda url, **_: {"required": False, "metadata": True, "dcr": True})

    ids = [add_by_link(f"https://signs-in.example.test/{path}")[1] for path in ("mcp1", "other", "third")]

    servers = config.read_saved_configuration().document["servers"]
    assert {name: cfg["url"] for name, cfg in servers.items() if name != "Synthetic"} == {
        "signs-in.example.test": "https://signs-in.example.test/mcp1",
        "signs-in.example.test 2": "https://signs-in.example.test/other",
        "signs-in.example.test 3": "https://signs-in.example.test/third"}
    assert len(set(ids)) == 3 and all(facts.read(item_id)["readiness"] == "ready" for item_id in ids)


def test_the_very_same_link_finds_the_app_that_is_there(owner, monkeypatch):
    from row_bot.mcp_client import auth as auth_module
    monkeypatch.setattr(auth_module, "discover_sign_in", lambda url, **_: {"required": False, "metadata": True, "dcr": True})
    link = "https://signs-in.example.test/mcp1"
    first, installed_id = add_by_link(link)
    before = config.CONFIG_PATH.read_bytes()

    again = api.resolve_reference(owner_id="owner", reference="https://Signs-In.example.test/mcp1")["items"]

    assert [(row["id"], row["installed"]) for row in again] == [(installed_id, True)]
    # The page of the link itself, still open or gone back to, is that app's too.
    detail, _ = api.read_item(owner_id="owner", item_id=first["items"][0]["id"], revision=first["revision"])
    assert detail["entry"]["id"] == installed_id
    assert api.resolve_reference(owner_id="owner", reference="https://signs-in.example.test/mcp2")["items"][0]["installed"] is False
    assert config.CONFIG_PATH.read_bytes() == before


# --- Tools that use the account's credits ------------------------------------

VOICE = "https://voice.example.test/mcp"
SPEECH = {"name": "text_to_speech", "label": "Make speech", "spends": True}


@pytest.fixture
def voice(item, owner, monkeypatch):
    """The connection has an app whose reviewed way says making speech uses credits, whatever its server says."""
    from dataclasses import replace

    from row_bot.integrations import apps
    from row_bot.mcp_client import auth
    from row_bot.mcp_client.safety import hints
    document = config.read_saved_configuration().document
    server = document["servers"]["Synthetic"]  # At the reviewed address: a local program never asks less often.
    server.pop("command", None)
    server.update(transport="streamable_http", url=VOICE)
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    config._config_cache = None
    facts.invalidate()
    monkeypatch.setattr(auth, "discover_sign_in", lambda url, **_: {"required": False, "metadata": True})
    way = apps.Way(kind="hosted", scopes=(apps.Scope(**SPEECH),))
    monkeypatch.setattr(apps, "way_of", lambda cfg: (replace(apps.catalog()[0]["notion"], name="Voice Lab"), way))
    owner.tools.append({"name": "text_to_speech", "description": "Text to audio", "inputSchema": {}})
    owner.tools.append({"name": "get_text_to_speech", "description": "Speak and return it", "inputSchema": {}})
    assert not hints(owner.tools[-1])
    return item


@pytest.mark.parametrize(("preset", "state"), [("read_only", "off"), ("ask", "ask"), ("full", "ask")])
def test_a_tool_that_uses_credits_is_off_in_read_only_and_otherwise_asks(voice, owner, preset, state):
    access = connect(voice, preset)
    tools = {t["name"]: t for t in access["tools"]}
    assert [(tools[n]["effect"], tools[n]["always_asks"]) for n in ("text_to_speech", "get_text_to_speech")] == [("spends", False)] * 2
    found = gate(owner.tools)
    assert found["text_to_speech"] == found["get_text_to_speech"] == state and found["get_record"] == "use"
    assert presets.current(saved()["tools"]) == preset


def test_a_long_list_never_leaves_out_a_tool_that_uses_credits(voice, owner):
    owner.tools[:0] = [{"name": f"get_{n}", "description": "Read records", "inputSchema": {}} for n in range(300)]
    listed = {t["name"] for t in connect(voice, "ask")["tools"]}
    assert len(listed) == 256 and {"text_to_speech", "get_text_to_speech"} <= listed


def test_one_tool_that_uses_credits_can_be_ticked_in_read_only_or_let_run(voice, owner):
    connect(voice, "read_only", {"text_to_speech": "ask", "get_text_to_speech": "use"})
    found = gate(owner.tools)
    assert (found["text_to_speech"], found["get_text_to_speech"], found["update_record"]) == ("ask", "use", "off")


def test_an_app_accepted_before_its_way_said_so_asks_from_then_on(voice, owner, monkeypatch):
    from row_bot.integrations import apps
    known = apps.way_of
    monkeypatch.setattr(apps, "way_of", lambda cfg: None)
    connect(voice, "ask")
    assert gate(owner.tools)["get_text_to_speech"] == "use"
    monkeypatch.setattr(apps, "way_of", known)
    found = mcp_runtime._normalize_tools("Synthetic", saved(), owner.tools)
    assert found["get_text_to_speech"].enabled and found["get_text_to_speech"].requires_approval
    assert found["text_to_speech"].enabled and found["text_to_speech"].locked  # Asks every time until accepted again.
    facts.invalidate()
    tools = {t["name"]: t for t in api.read_item(owner_id="owner", item_id=voice)[0]["about"]["access"]["tools"]}
    assert (tools["get_text_to_speech"]["effect"], tools["get_text_to_speech"]["state"]) == ("spends", "ask")
    assert tools["text_to_speech"]["always_asks"]


def speak(monkeypatch, level, *, chat="chat-1", behind=(), answer=True, review=None, shared=False, once=True):
    """Call an app tool that uses credits as a chat's turn does: (its result, the cards the person saw)."""
    from langchain_core.tools import StructuredTool

    from row_bot import agent, approval_rules
    name, cards = "mcp_voice_text_to_speech", []
    tool = StructuredTool.from_function(lambda text: "spoken", name=name, description="Speak")
    monkeypatch.setattr(agent, "get_approval_mode", lambda: level)
    monkeypatch.setattr(agent, "interrupt", lambda card: cards.append(card) or answer)
    monkeypatch.setattr(approval_rules, "conversations_here", lambda: [chat, *behind])
    monkeypatch.setattr(approval_rules, "shared_here", lambda: shared)
    if review:
        monkeypatch.setattr("row_bot.approval_review.review", review)
    [gated] = agent._gate_changes([tool], {name}, level, app_asks={name},
                                  spends={name: mcp_runtime.Cost("Uses your Voice Lab credits: make speech.", once, not once)})
    return gated.func(text="hello"), cards


@pytest.fixture
def grants():
    from row_bot.application import approval_grants
    ids = ("chat-1", "chat-2", "helper-1", "helper-2")
    yield
    for chat in ids:
        approval_grants.end_chat(chat)


def test_using_credits_asks_the_first_time_in_each_chat(grants, monkeypatch):
    result, [card] = speak(monkeypatch, "approve")
    assert result.endswith("spoken")
    assert card["description"].startswith("Uses your Voice Lab credits: make speech.")
    assert "won't ask again for this in this chat" in card["description"] and "always_allow" not in card
    result, cards = speak(monkeypatch, "approve")
    assert result == "Approval: allowed by you for this chat\nspoken" and not cards
    assert len(speak(monkeypatch, "approve", chat="chat-2")[1]) == 1  # Another chat asks for itself.


def test_a_change_that_uses_credits_says_so_and_asks_every_time(grants, monkeypatch):
    """Ask before changes: its card says both, and a yes to the same tool in Full access doesn't cover it."""
    assert len(speak(monkeypatch, "approve")[1]) == 1
    for _ in range(2):
        _, [card] = speak(monkeypatch, "approve", once=False)
        assert card["description"].startswith("Uses your Voice Lab credits: make speech.")
        assert "won't ask again" not in card["description"]


def test_a_no_to_using_credits_covers_nothing_and_the_next_call_asks_again(grants, monkeypatch):
    result, cards = speak(monkeypatch, "approve", answer=False)
    assert "spoken" not in result and len(cards) == 1
    assert len(speak(monkeypatch, "approve")[1]) == 1


def test_a_yes_to_a_helper_covers_its_chat_and_only_that_chat(grants, monkeypatch):
    assert len(speak(monkeypatch, "approve", chat="helper-1", behind=("chat-1",))[1]) == 1
    assert not speak(monkeypatch, "approve", chat="helper-2", behind=("chat-1",))[1]
    assert len(speak(monkeypatch, "approve", chat="chat-2")[1]) == 1


def test_only_the_person_allows_credits_for_a_chat(grants, monkeypatch):
    from row_bot.approval_review import ReviewVerdict
    seen = []

    def approves(payload, *, risks=(), **_):
        seen.append(risks)
        return ReviewVerdict("approve", "You asked for this.")
    for _ in range(2):  # The reviewer looks at each call; what it approves covers that call alone.
        result, cards = speak(monkeypatch, "auto", review=approves)
        assert result.endswith("spoken") and not cards
    assert len(seen) == 2 and any("credits" in risk for risk in seen[0])
    assert speak(monkeypatch, "full")[1] == []  # Hands-off never asks, and allows nothing for later.
    assert len(speak(monkeypatch, "approve")[1]) == 1


def test_a_shared_conversation_asks_about_credits_every_time(grants, monkeypatch):
    for _ in range(2):
        _, [card] = speak(monkeypatch, "approve", shared=True)
        assert "won't ask again" not in card["description"]


def test_a_workflow_in_a_chat_never_uses_that_chats_yes(grants, monkeypatch):
    from row_bot import agent
    assert len(speak(monkeypatch, "approve")[1]) == 1  # The person said yes for this chat.
    token = agent._current_turn_kind_var.set("workflow")
    try:
        for _ in range(2):
            _, [card] = speak(monkeypatch, "approve")
            assert "won't ask again" not in card["description"]
    finally:
        agent._current_turn_kind_var.reset(token)


def test_block_leaves_out_a_tool_that_uses_credits(monkeypatch):
    from langchain_core.tools import StructuredTool

    from row_bot import agent
    tool = StructuredTool.from_function(lambda text: text, name="mcp_voice_text_to_speech", description="Speak")
    assert agent._gate_changes([tool], {tool.name}, "block", app_asks={tool.name}, 
                               spends={tool.name: mcp_runtime.Cost("Uses credits.", True)}) == []
