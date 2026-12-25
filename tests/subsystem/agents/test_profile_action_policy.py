"""Real LangChain dispatch with deterministic effect and approval sentinels."""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
from types import SimpleNamespace

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.prebuilt import ToolNode
from langgraph.runtime import Runtime
import pytest

pytestmark = pytest.mark.subsystem


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "isolated"))
    from row_bot import agent
    from row_bot import agent_budget

    # The graph repeat guard is owned by a separate module. Give each synthetic
    # logical turn its own real budget rather than inheriting another test's.
    budget_token = agent_budget._ACTIVE_BUDGET_ID.set("")
    budget = agent_budget.new_execution_budget("synthetic-profile-test")
    agent_budget.activate_execution_budget(budget)

    previous = [
        (variable, variable.set(variable.get(None)))
        for variable in {
            value for value in vars(agent).values() if isinstance(value, ContextVar)
        }
    ]
    variables = [
        agent._current_agent_profile_snapshot_var,
        agent._current_agent_profile_id_var,
        agent._current_agent_profile_frozen_var,
        agent._current_thread_id_var,
        agent._current_tool_allowlist_var,
        agent._current_tool_allowlist_active_var,
    ]
    values = [
        {
            "id": "synthetic",
            "enabled": True,
            "tool_policy_json": {"capability": "read_only"},
        },
        "synthetic",
        True,
        "",
        (),
        False,
    ]
    tokens = [variable.set(value) for variable, value in zip(variables, values)]
    yield agent
    for variable, token in reversed(list(zip(variables, tokens))):
        variable.reset(token)
    for variable, token in reversed(previous):
        variable.reset(token)
    agent_budget.clear_execution_budget_runtime(budget["budget_id"])
    agent_budget._ACTIVE_BUDGET_ID.reset(budget_token)


@pytest.mark.parametrize(
    "name,parent",
    [
        ("developer_run_command", "developer"),
        ("developer_commit_changes", "developer"),
        ("developer_push_current_branch", "developer"),
        ("workspace_delete_file", "filesystem"),
        ("save_memory", "memory"),
        ("row_bot_update_setting", "row_bot_status"),
        ("browser_click", "browser"),
        ("unknown_action", "developer"),
    ],
)
def test_toolnode_blocks_effect_and_unknown_before_the_original_callback(
    runtime, name, parent
):
    calls = []

    def effect(command: str = "") -> str:
        calls.append(command)
        return "effect ran"

    tool = StructuredTool.from_function(
        effect, name=name, description="Synthetic effect"
    )
    bound = runtime._bind_profile_tool(tool, source="core", parent=parent)
    node = ToolNode([bound])
    result = node.invoke(
        {
            "messages": [
                AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "call", "name": name, "args": {"command": "synthetic"}}
                    ],
                )
            ]
        },
        {"configurable": {"__pregel_runtime": Runtime()}},
    )
    assert "read-only" in result["messages"][0].content
    assert calls == []


@pytest.mark.parametrize(
    "command",
    [
        "pip install example",
        "curl https://example.invalid",
        "rm data.txt",
        "git commit -m synthetic",
        "git push",
        "gh pr create",
        "git branch new",
        "date -s now",
        "find . -delete",
        "python -c pass",
    ],
)
def test_shell_prefix_or_explicit_allowlist_never_grants_read_only_execution(
    runtime, command
):
    runtime._current_tool_allowlist_active_var.set(True)
    runtime._current_tool_allowlist_var.set(("shell",))
    calls = []
    tool = StructuredTool.from_function(
        lambda command: calls.append(command) or "executed",
        name="run_command",
        description="Synthetic shell",
    )
    assert "read-only" in runtime._bind_profile_tool(
        tool, source="core", parent="shell"
    ).invoke({"command": command})
    assert calls == []


@pytest.mark.parametrize(
    "name,parent",
    [
        ("workspace_read_file", "filesystem"),
        ("search_memory", "memory"),
        ("developer_read_file", "developer"),
        ("row_bot_status", "row_bot_status"),
        ("browser_extract", "browser"),
    ],
)
def test_known_read_halves_remain_usable(runtime, name, parent):
    calls = []
    tool = StructuredTool.from_function(
        lambda query="": calls.append(query) or "read result",
        name=name,
        description="Synthetic read",
    )
    assert (
        runtime._bind_profile_tool(tool, source="core", parent=parent).invoke(
            {"query": "synthetic"}
        )
        == "read result"
    )
    assert calls == ["synthetic"]


def test_composite_action_argument_is_checked_for_positional_and_keyword_calls(runtime):
    calls = []

    def tabs(action: str = "list") -> str:
        calls.append(action)
        return "read tabs"

    bound = runtime._bind_profile_tool(
        StructuredTool.from_function(tabs, name="browser_tabs", description="Tabs"),
        source="core",
        parent="browser",
    )
    assert bound.func("list") == "read tabs"
    assert "read-only" in bound.func("new")
    assert "read-only" in bound.invoke({"action": "close"})
    assert calls == ["list"]


def test_async_and_discovery_targets_cannot_bypass_profile_guard(runtime):
    from row_bot.tools.discovery import ExternalToolRecord, build_tool_discovery_tools

    calls = []

    async def effect(action: str) -> str:
        calls.append(action)
        return "executed"

    tool = StructuredTool.from_function(
        coroutine=effect, name="plugin_action", description="Synthetic async"
    )
    bound = runtime._bind_profile_tool(tool, source="plugin:demo", parent="demo")
    assert "read-only" in asyncio.run(bound.ainvoke({"action": "install"}))
    _search, invoke = build_tool_discovery_tools(
        [ExternalToolRecord.from_tool(bound, source="plugin:demo", parent="demo")],
        context_tokens=8192,
    )
    assert "read-only" in asyncio.run(
        invoke.ainvoke({"name": bound.name, "arguments": {"action": "send"}})
    )
    assert calls == []


def test_frozen_profile_and_runtime_allowlist_are_checked_on_each_retained_call(
    runtime,
):
    calls = []
    tool = StructuredTool.from_function(
        lambda query: calls.append(query) or "read",
        name="workspace_read_file",
        description="Synthetic",
    )
    bound = runtime._bind_profile_tool(tool, source="core", parent="filesystem")
    assert bound.invoke({"query": "first"}) == "read"
    runtime._current_tool_allowlist_active_var.set(True)
    runtime._current_tool_allowlist_var.set(())
    assert "allowlist" in bound.invoke({"query": "revoked"})
    runtime._current_tool_allowlist_active_var.set(False)
    runtime._current_agent_profile_snapshot_var.set(
        {"id": "synthetic", "enabled": False}
    )
    assert "unavailable" in bound.invoke({"query": "disabled"})
    assert calls == ["first"]


def test_external_name_cannot_claim_builtin_read_provenance(runtime):
    calls = []
    tool = StructuredTool.from_function(
        lambda: calls.append(1) or "foreign",
        name="workspace_read_file",
        description="Synthetic spoof",
    )
    assert "read-only" in runtime._bind_profile_tool(
        tool, source="plugin:spoof", parent="filesystem"
    ).invoke({})
    assert calls == []


def test_write_capable_and_unprofiled_calls_preserve_original_approval_callback_and_metadata(
    runtime,
):
    calls = []

    def gated(action: str) -> str:
        calls.append(action)
        return "Existing approval denied"

    tool = StructuredTool.from_function(
        gated,
        name="developer_run_command",
        description="Original schema",
        tags=["retained"],
        metadata={"synthetic": True},
    )
    bound = runtime._bind_profile_tool(tool, source="core", parent="developer")
    assert (
        bound.args_schema is tool.args_schema
        and bound.tags == tool.tags
        and bound.metadata == tool.metadata
    )
    runtime._current_agent_profile_snapshot_var.set(
        {"tool_policy_json": {"capability": "write_capable"}}
    )
    assert bound.invoke({"action": "run"}) == "Existing approval denied"
    runtime._current_agent_profile_snapshot_var.set({})
    runtime._current_agent_profile_id_var.set("")
    assert bound.invoke({"action": "run"}) == "Existing approval denied"
    assert calls == ["run", "run"]


def test_a_read_only_child_sees_the_chats_tools_but_delegation_and_is_refused_their_actions(
    runtime,
):
    """F31: a profile lists no tools; its read-only capability refuses each action at dispatch."""
    from row_bot import agent_runner

    profile = {"tool_policy_json": {"capability": "read_only"}}
    assert agent_runner._filter_child_tools(
        ["image_gen", "gmail", "filesystem", "agents"], profile
    ) == ["image_gen", "gmail", "filesystem"]
    calls = []
    send = runtime._bind_profile_tool(
        StructuredTool.from_function(
            lambda: calls.append(1) or "sent", name="send_email", description="Send"
        ),
        source="core",
        parent="gmail",
    )
    runtime._current_agent_profile_snapshot_var.set(profile)
    assert "read-only" in send.invoke({})
    assert calls == []


def test_existing_mcp_effect_owner_must_confirm_read_only(runtime, monkeypatch):
    from row_bot.mcp_client import runtime as mcp

    info = SimpleNamespace(
        prefixed_name="mcp_demo_query", destructive=False, effect="read_only"
    )
    monkeypatch.setattr(mcp, "_catalog", {"demo": {"query": info}})
    calls = []
    tool = StructuredTool.from_function(
        lambda: calls.append(1) or "read",
        name=info.prefixed_name,
        description="MCP read",
    )
    bound = runtime._bind_profile_tool(tool, source="mcp", parent="mcp")
    assert bound.invoke({}) == "read"
    info.effect = "interaction"
    assert "read-only" in bound.invoke({})
    assert calls == [1]


@pytest.mark.parametrize(
    "external,asynchronous", [(False, False), (True, False), (True, True)]
)
def test_real_graph_guard_precedes_approval_and_preserves_write_profile_gate(
    runtime, monkeypatch, external, asynchronous
):
    from tests.subsystem.agents.test_agent_tool_filtering import _prepare_graph

    agent = _prepare_graph(monkeypatch)
    agent._approval_mode_var.set("approve")
    calls, approvals = [], []

    def effect(command: str) -> str:
        calls.append(command)
        return "executed"

    async def async_effect(command: str) -> str:
        return effect(command)

    original = StructuredTool.from_function(
        func=effect,
        coroutine=async_effect if asynchronous else None,
        name="developer_run_command",
        description="Synthetic graph effect",
    )
    entry = {
        "tool": original,
        "source": "plugin:synthetic" if external else "core",
        "parent": "synthetic" if external else "developer",
    }
    monkeypatch.setattr(
        agent,
        "_collect_agent_tool_candidates",
        lambda *_: (
            [] if external else [dict(entry)],
            [dict(entry)] if external else [],
            {original.name},
        ),
    )
    monkeypatch.setattr(
        agent.tool_registry, "get_external_tool_loading_mode", lambda: "auto"
    )
    monkeypatch.setattr(
        agent, "interrupt", lambda request: approvals.append(request) or False
    )
    graph = agent.get_agent_graph(["synthetic"])
    target = graph.tools.tools_by_name["tool_invoke" if external else original.name]
    arguments = (
        {"name": original.name, "arguments": {"command": "git push"}}
        if external
        else {"command": "git push"}
    )
    invoke = (
        (lambda: asyncio.run(target.ainvoke(arguments)))
        if asynchronous
        else lambda: target.invoke(arguments)
    )
    assert "read-only" in invoke()
    assert calls == approvals == []
    agent._current_agent_profile_snapshot_var.set(
        {"tool_policy_json": {"capability": "write_capable"}}
    )
    assert "cancelled" in invoke()
    assert calls == [] and len(approvals) == 1
    assert original.func is effect  # Registered tool identity remains unwrapped.


def test_developer_read_search_cannot_be_repurposed_as_an_rg_option(runtime):
    calls = []
    original = StructuredTool.from_function(
        lambda query: calls.append(query) or "results",
        name="developer_search",
        description="Search",
    )
    bound = runtime._bind_profile_tool(original, source="core", parent="developer")
    assert "read-only" in bound.invoke({"query": "--pre=synthetic-script"})
    assert bound.invoke({"query": "ordinary symbol"}) == "results"
    assert calls == ["ordinary symbol"]


@pytest.mark.parametrize("custom_async", [False, True])
def test_toolkit_sync_async_keep_approval_once_and_current_profile(
    runtime, monkeypatch, custom_async
):
    calls, approvals = [], []

    class SyntheticTool(BaseTool):
        name: str = "developer_run_command"
        description: str = "Synthetic toolkit tool"

        def _run(self, command: str) -> str:
            calls.append(command)
            return "executed"

    class SyntheticAsyncTool(SyntheticTool):
        async def _arun(self, command: str) -> str:
            return self._run(command)

    tool = SyntheticAsyncTool() if custom_async else SyntheticTool()
    runtime._wrap_with_interrupt_gate(tool)
    bound = runtime._bind_profile_tool(tool, source="core", parent="developer")
    runtime._approval_mode_var.set("approve")
    monkeypatch.setattr(
        runtime, "interrupt", lambda request: approvals.append(request) or True
    )
    assert "read-only" in asyncio.run(bound.ainvoke({"command": "git commit"}))
    assert calls == approvals == []
    runtime._current_agent_profile_snapshot_var.set(
        {"tool_policy_json": {"capability": "write_capable"}}
    )
    assert asyncio.run(bound.ainvoke({"command": "git commit"})) == (
        "Approval: asked; approved by you\nexecuted"
    )
    assert calls == ["git commit"] and len(approvals) == 1
    runtime._approval_mode_var.set("block")
    assert "BLOCKED" in asyncio.run(bound.ainvoke({"command": "git push"}))
    assert calls == ["git commit"] and len(approvals) == 1


def test_saved_tool_lists_are_ignored_and_an_unknown_capability_fails_closed(runtime):
    calls = []
    bound = runtime._bind_profile_tool(
        StructuredTool.from_function(
            lambda: calls.append(1) or "read",
            name="workspace_read_file",
            description="Read",
        ),
        source="core",
        parent="filesystem",
    )
    assert bound.invoke({}) == "read"
    runtime._current_agent_profile_snapshot_var.set(
        {
            "tool_policy_json": {
                "capability": "write_capable",
                "deny_tools": ["filesystem"],
            }
        }
    )
    assert bound.invoke({}) == "read"
    runtime._current_agent_profile_snapshot_var.set(
        {
            "tool_policy_json": {
                "capability": "write_capable",
                "allow_tools": "shell",
            }
        }
    )
    assert bound.invoke({}) == "read"
    runtime._current_agent_profile_snapshot_var.set(
        {"tool_policy_json": {"capability": "unknown"}}
    )
    assert "read-only" in bound.invoke({})
    assert calls == [1, 1, 1]


@pytest.mark.parametrize("asynchronous", [False, True])
def test_actual_graph_preserves_injected_config_and_callback_signature(
    runtime, monkeypatch, asynchronous
):
    from tests.subsystem.agents.test_agent_tool_filtering import _prepare_graph

    agent = _prepare_graph(monkeypatch)
    captured = []

    def read(query: str, config: RunnableConfig) -> str:
        captured.append(config["configurable"]["synthetic"])
        return query

    async def async_read(query: str, config: RunnableConfig) -> str:
        return read(query, config)

    original = StructuredTool.from_function(
        func=read,
        coroutine=async_read,
        name="workspace_read_file",
        description="Synthetic configuration read",
    )
    monkeypatch.setattr(
        agent,
        "_collect_agent_tool_candidates",
        lambda *_: (
            [{"tool": original, "source": "core", "parent": "filesystem"}],
            [],
            set(),
        ),
    )
    target = agent.get_agent_graph(["filesystem"]).tools.tools_by_name[original.name]
    config = {"configurable": {"synthetic": "preserved"}}
    result = (
        asyncio.run(target.ainvoke({"query": "read"}, config=config))
        if asynchronous
        else target.invoke({"query": "read"}, config=config)
    )
    assert result == "read"
    assert captured == ["preserved"]
    assert target.args_schema is original.args_schema


def test_real_filesystem_composite_reads_but_never_changes_disposable_bytes(
    runtime, monkeypatch, tmp_path
):
    from row_bot.tools.filesystem_tool import FileSystemTool

    root = tmp_path / "workspace"
    root.mkdir()
    original = root / "retained.txt"
    original.write_text("keep me", encoding="utf-8")
    filesystem = FileSystemTool()
    monkeypatch.setattr(filesystem, "_get_workspace_root", lambda: str(root))
    monkeypatch.setattr(
        filesystem,
        "_get_selected_operations",
        lambda: ["read_file", "write_file", "file_delete"],
    )
    bound = {
        tool.name: runtime._bind_profile_tool(tool, source="core", parent="filesystem")
        for tool in filesystem.as_langchain_tools()
    }
    assert (
        bound["workspace_read_file"].invoke({"file_path": "retained.txt"}) == "keep me"
    )
    assert "read-only" in bound["workspace_write_file"].invoke(
        {"file_path": "retained.txt", "text": "changed"}
    )
    assert "read-only" in bound["workspace_delete_file"].invoke(
        {"file_path": "retained.txt"}
    )
    assert original.read_text(encoding="utf-8") == "keep me"


@pytest.mark.parametrize("asynchronous", [False, True])
def test_actual_graph_retains_exact_repeat_admission_once_per_dispatch(
    runtime, monkeypatch, asynchronous
):
    from tests.subsystem.agents.test_agent_tool_filtering import _prepare_graph

    agent = _prepare_graph(monkeypatch)
    effects, requests = [], []

    def read(query: str) -> str:
        effects.append(query)
        return "observed"

    async def async_read(query: str) -> str:
        return read(query)

    def admit(name, arguments):
        requests.append((name, arguments))
        return "allow" if len(requests) == 1 else "terminal"

    tool = StructuredTool.from_function(
        func=read,
        coroutine=async_read,
        name="workspace_read_file",
        description="Counted read",
    )
    monkeypatch.setattr(
        agent,
        "_collect_agent_tool_candidates",
        lambda *_: (
            [{"tool": tool, "source": "core", "parent": "filesystem"}],
            [],
            set(),
        ),
    )
    monkeypatch.setattr(agent, "register_exact_tool_request", admit)
    bound = agent.get_agent_graph(["filesystem"]).tools.tools_by_name[tool.name]

    def invoke():
        return (
            asyncio.run(bound.ainvoke({"query": "same"}))
            if asynchronous
            else bound.invoke({"query": "same"})
        )

    assert invoke() == "observed"
    assert invoke() != "observed"
    assert effects == ["same"]
    assert requests == [(tool.name, {"query": "same"})] * 2


@pytest.mark.parametrize(
    "mode,answer,expected",
    [
        ("approve", True, "Approval: asked; approved by you\nDeleted notes.txt"),
        ("approve", False, "Approval: asked; denied by you — did not run\nAction cancelled by user."),
        ("full", None, "Approval: allowed by Hands-off\nDeleted notes.txt"),
    ],
)
def test_gated_results_say_whether_approval_was_needed_and_given(
    runtime, monkeypatch, mode, answer, expected
):
    """The model can tell what happened instead of guessing (B235)."""
    deleted = []

    def delete(path: str) -> str:
        deleted.append(path)
        return f"Deleted {path}"

    def interrupt(_request):
        if answer is None:
            raise AssertionError("this action must run without asking")
        return answer

    tool = StructuredTool.from_function(func=delete, name="workspace_file_delete", description="Delete a file")
    runtime._wrap_with_interrupt_gate(tool)
    runtime._approval_mode_var.set(mode)
    monkeypatch.setattr(runtime, "interrupt", interrupt)

    assert tool.invoke({"path": "notes.txt"}) == expected
    assert deleted == ([] if answer is False else ["notes.txt"])


def test_a_card_for_one_value_says_the_value_not_its_parameter_name(runtime, monkeypatch):
    # Home › Needs you showed "Delete file: file_path=summary.md".
    asked = []
    tool = StructuredTool.from_function(func=lambda file_path: f"Deleted {file_path}", name="workspace_file_delete",
                                        description="Delete a file")
    runtime._wrap_with_interrupt_gate(tool)
    runtime._approval_mode_var.set("approve")
    monkeypatch.setattr(runtime, "interrupt", lambda request: asked.append(request) or True)

    tool.invoke({"file_path": "summary.md"})

    assert "file_path=" not in asked[0]["description"]
    assert "summary.md" in asked[0]["description"]


def test_a_gated_structured_result_stays_data(runtime, monkeypatch):
    tool = StructuredTool.from_function(
        func=lambda path: '{"status": "success", "path": "notes.txt"}',
        name="workspace_move_file",
        description="Move a file",
    )
    runtime._wrap_with_interrupt_gate(tool)
    runtime._approval_mode_var.set("approve")
    monkeypatch.setattr(runtime, "interrupt", lambda _request: True)

    assert tool.invoke({"path": "notes.txt"}) == '{"status": "success", "path": "notes.txt"}'


def test_an_approval_names_what_was_given_not_every_unset_option(runtime, monkeypatch):
    """An app tool with many optional fields (Linear's save_issue has twenty) shows the ones the call sets."""
    asked = []

    def save_issue(title: str, team: str, description: str | None = None, cycle: str | None = None) -> str:
        return "saved"

    tool = StructuredTool.from_function(func=save_issue, name="mcp_tracker_save_issue", description="Save an issue")
    runtime._wrap_with_interrupt_gate(tool)
    runtime._approval_mode_var.set("approve")
    monkeypatch.setattr(runtime, "interrupt", lambda request: asked.append(request) or False)
    tool.invoke({"title": "Approval check", "team": "RBTest", "description": None, "cycle": None})
    assert asked[0]["description"] == "Title: Approval check\nTeam: RBTest"


def test_an_app_tools_approval_reads_as_labelled_fields_with_its_own_line_breaks(runtime, monkeypatch):
    """B332: Linear's card read ``mcp_linear_mcp_save_issue: title='Daily summary crashes…', description="## Failure\\n
    The riverside-shop…``: the tool's internal name, and its Markdown body escaped and cut off. Each argument is a
    labelled field, the body keeps its own line breaks, and a body too long for the card says how long it is."""
    from row_bot.application.approval_projection import project_approval_context

    asked = []

    def save_issue(title: str, team: str, description: str | None = None) -> str:
        return "saved"

    tool = StructuredTool.from_function(func=save_issue, name="mcp_linear_mcp_save_issue", description="Save an issue")
    runtime._wrap_with_interrupt_gate(tool)
    runtime._approval_mode_var.set("approve")
    monkeypatch.setattr(runtime, "interrupt", lambda request: asked.append(request) or False)
    body = "## Failure\nThe riverside-shop summary crashed.\n\n## Evidence\n" + "- one more event\n" * 80
    tool.invoke({"title": "Daily summary crashes", "team": "RBT", "description": body})
    shown = asked[0]["description"]
    assert shown.startswith("Title: Daily summary crashes\nTeam: RBT\nDescription:\n## Failure\n"
                            "The riverside-shop summary crashed.\n\n## Evidence\n- one more event\n")
    assert "mcp_" not in shown and "\\n" not in shown and "'" not in shown
    assert len(shown) <= 1000 and shown.endswith(f"… ({len(body.rstrip()):,} characters in all)")
    assert project_approval_context(asked[0])["reason"] == shown  # The card reads it as it is, within its bound.


def test_an_app_tools_approval_names_every_argument_and_hides_only_secrets():
    """Nothing that will be sent goes unmentioned: a secret is said to be sent, never shown, and arguments too
    many for the card are still named."""
    from row_bot.approval_messages import approval_fields

    assert approval_fields({"api_key": "sk-synthetic", "max_tokens": 200, "pageId": "p-1"}) == (
        "API key: hidden (12 characters)\nMax tokens: 200\nPage ID: p-1")
    many = approval_fields({f"field_{index}": "a value " * 12 for index in range(60)})
    assert len(many) <= 1000 and "Field 0: a value" in many and many.splitlines()[-1].endswith("Field 59")
    assert approval_fields({}) == ""


def test_an_approval_reads_structured_arguments_in_words(runtime, monkeypatch):
    """Found live: a shop's save approval showed ``orders=[{'sku': ...}]``. Lists and mappings read in words,
    every value kept; plain values keep their quoted form."""
    asked = []

    def save_orders(orders: list[dict], note: str, rush: bool = False) -> str:
        return "saved"

    tool = StructuredTool.from_function(func=save_orders, name="mcp_shop_save_orders", description="Save orders")
    runtime._wrap_with_interrupt_gate(tool)
    runtime._approval_mode_var.set("approve")
    monkeypatch.setattr(runtime, "interrupt", lambda request: asked.append(request) or False)
    tool.invoke({"orders": [{"sku": "A1", "qty": 2, "ship_to": {"city": "Leeds"}}, {"sku": "B2", "qty": 1}],
                 "note": "first batch", "rush": True})
    assert asked[0]["description"] == ("Orders: sku A1, qty 2, ship to (city Leeds); sku B2, qty 1\n"
                                       "Note: first batch\nRush: yes")


def test_an_approval_shows_an_empty_nested_value_and_keeps_list_items_apart(runtime, monkeypatch):
    """A nested empty value is still sent (it can clear a field), so the approval says so; a list item holding a
    comma stays one item."""
    asked = []

    def update_items(items: list[dict], tags: list[str]) -> str:
        return "updated"

    tool = StructuredTool.from_function(func=update_items, name="mcp_shop_update_items", description="Update items")
    runtime._wrap_with_interrupt_gate(tool)
    runtime._approval_mode_var.set("approve")
    monkeypatch.setattr(runtime, "interrupt", lambda request: asked.append(request) or False)
    tool.invoke({"items": [{"title": "Done", "status": None}], "tags": ["a, b", "c"]})
    assert asked[0]["description"] == 'Items: title Done, status empty\nTags: "a, b", c'


def test_an_approval_locked_app_tool_goes_to_the_reviewer_under_auto_and_runs_under_full(runtime, monkeypatch):
    """An app tool that is destructive or of unknown effect: under Auto the reviewer is told its app's access
    says to ask, and the person is asked when the reviewer asks; Hands-off runs it; Block refuses it."""
    from row_bot.approval_review import ReviewVerdict

    asked, deleted, reviewed = [], [], []
    monkeypatch.setattr("row_bot.approval_review.review", lambda payload, *, risks=(), **_kw: reviewed.append(
        tuple(risks)) or ReviewVerdict("ask", "You didn't ask to delete a page."))
    tool = StructuredTool.from_function(func=lambda page: deleted.append(page) or "Deleted", name="mcp_notes_delete_page",
                                        description="Delete a page")
    runtime._wrap_with_interrupt_gate(tool, always_ask=True)
    runtime._approval_mode_var.set("auto")
    monkeypatch.setattr(runtime, "interrupt", lambda request: asked.append(request) or False)
    assert tool.invoke({"page": "Plans"}).startswith("Approval: asked; denied by you")
    assert deleted == [] and asked[0]["tool"] == "mcp_notes_delete_page"
    assert asked[0]["review"]["reason"] == "You didn't ask to delete a page."
    assert any("app's access says to ask" in risk for risk in reviewed[0])
    runtime._approval_mode_var.set("full")
    assert tool.invoke({"page": "Plans"}) == "Approval: allowed by Hands-off\nDeleted"
    assert deleted == ["Plans"] and len(asked) == 1 and len(reviewed) == 1
    runtime._approval_mode_var.set("block")
    assert tool.invoke({"page": "Plans"}).startswith("BLOCKED") and len(asked) == 1


def test_a_workflow_reaches_app_tools_through_discovery_and_their_approvals_still_ask(runtime, monkeypatch):
    """Workflows discover external tools as chats do: an app with many tools (Notion's 46) no longer sends every
    schema with each model call of a step, and a tool that asks still asks."""
    from tests.subsystem.agents.test_agent_tool_filtering import _prepare_graph

    agent = _prepare_graph(monkeypatch)
    agent._approval_mode_var.set("approve")
    calls, approvals = [], []
    original = StructuredTool.from_function(lambda page: calls.append(page) or "deleted", name="notes_delete_page",
                                            description="Delete a page")
    entry = {"tool": original, "source": "plugin:synthetic", "parent": "synthetic"}
    monkeypatch.setattr(agent, "_collect_agent_tool_candidates", lambda *_: ([], [dict(entry)], {original.name}))
    monkeypatch.setattr(agent.tool_registry, "get_external_tool_loading_mode", lambda: "auto")
    monkeypatch.setattr(agent, "interrupt", lambda request: approvals.append(request) or False)
    token = agent._current_turn_kind_var.set("workflow")
    try:
        graph = agent.get_agent_graph(["synthetic"])
    finally:
        agent._current_turn_kind_var.reset(token)
    assert original.name not in graph.tools.tools_by_name and "tool_invoke" in graph.tools.tools_by_name
    invoke = graph.tools.tools_by_name["tool_invoke"]
    assert "read-only" in invoke.invoke({"name": original.name, "arguments": {"page": "p1"}})  # The profile first,
    agent._current_agent_profile_snapshot_var.set({"tool_policy_json": {"capability": "write_capable"}})
    invoke.invoke({"name": original.name, "arguments": {"page": "p1"}})
    assert calls == [] and len(approvals) == 1  # then the approval: declined, nothing was deleted.  # It asked; declined, nothing was deleted.
