"""A code folder's tools (tools audit WP7): the Git and sandbox steps are on demand, and two pairs became one.

developer_preview_patch is developer_apply_patch's dry run, and developer_git_status is developer_workspace_info;
the old names still run. Built through Row-Bot's real tool assembly (the B1 plain chat) with a code folder bound;
the folder itself is a fake, so nothing touches a repository.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from row_bot.refusals import BLOCKED_PREFIX
from tests.subsystem.agents.test_default_tool_budget import plain_chat  # noqa: F401 -- shared harness

pytestmark = pytest.mark.subsystem

ON_DEMAND = {
    "developer_create_branch", "developer_switch_branch", "developer_fast_forward_merge",
    "developer_push_current_branch", "developer_create_pull_request", "developer_prepare_sandbox",
    "developer_import_sandbox_changes", "developer_import_media", "developer_list_agent_changes",
    "developer_revert_agent_changes",
}
BOUND = {
    "developer_workspace_info", "developer_read_file", "developer_list_files", "developer_search",
    "developer_apply_patch", "developer_write_file", "developer_get_diff", "developer_commit_changes",
    "developer_run_command", "developer_run_detected_test", "developer_update_todos",
}


@pytest.fixture
def folder(plain_chat, monkeypatch):  # noqa: F811
    """A chat with a code folder; patches are checked by a fake that says what it was given."""
    from row_bot.developer import agent_context
    from row_bot.tools import developer_tool

    monkeypatch.setattr(plain_chat.agent, "_has_code_folder", lambda: True)
    workspace = SimpleNamespace(id="ws-1", name="tide-app", execution_mode="local")
    monkeypatch.setattr(developer_tool, "_active_workspace", lambda write=False: (workspace, None))
    monkeypatch.setattr(developer_tool.developer_edits, "preview_patch", lambda workspace_id, patch: f"preview of {patch}")
    monkeypatch.setattr(agent_context, "build_developer_agent_context",
                        lambda workspace_id, thread_id="": f"[Developer Studio context] {workspace_id} Git dirty: no")
    return plain_chat


def test_a_code_folders_git_and_sandbox_steps_are_on_demand(folder):
    bound, on_demand = folder.graph()

    assert BOUND <= set(bound) and ON_DEMAND <= set(on_demand) and not ON_DEMAND & set(bound)
    assert not {"developer_preview_patch", "developer_git_status"} & (set(bound) | set(on_demand))


@pytest.mark.parametrize("asked", ["push my branch", "open a pull request", "switch to another branch",
                                   "undo the changes you made", "copy the generated image into the code folder"])
def test_a_step_the_person_asks_for_is_found(folder, asked):
    import json

    def search(graph, _on_demand):
        return json.loads(graph.tools.tools_by_name["tool_search"].invoke({"query": asked, "limit": 3}))["results"]

    assert {result["name"] for result in folder.run(search)} & ON_DEMAND


def _call(chat, name: str, args: dict) -> str:
    from langgraph.graph import END, START, MessagesState, StateGraph

    call = {"id": "call-0", "name": name, "args": args, "type": "tool_call"}

    def run(graph, _on_demand):
        flow = StateGraph(MessagesState)
        flow.add_node("tools", graph.tools)
        flow.add_edge(START, "tools")
        flow.add_edge("tools", END)
        return flow.compile().invoke({"messages": [AIMessage(content="", tool_calls=[call], id="ai-0")]})

    return str(chat.run(run)["messages"][-1].content)


def test_the_old_names_still_run_as_the_tools_they_became(folder):
    assert _call(folder, "developer_preview_patch", {"patch": "diff --git a/x b/x"}) == "preview of diff --git a/x b/x"
    assert "Git dirty: no" in _call(folder, "developer_git_status", {})


@pytest.mark.parametrize("where", ["a read-only Agent Profile", "Proactive Row-Bot's preparation"])
def test_a_dry_run_is_a_read_where_only_reads_may_run_and_applying_is_not(folder, where):
    """Security: developer_preview_patch was a reviewed read; apply_patch's dry run still is, and applying a patch
    still never runs where only reads may."""
    def patch_both_ways(graph, _on_demand):
        import row_bot.agent as agent

        if where == "a read-only Agent Profile":
            agent._current_agent_profile_snapshot_var.set(
                {"id": "reader", "enabled": True, "tool_policy_json": {"capability": "read_only"}})
        else:
            agent._current_runtime_surface_var.set("proactive")
        apply = graph.tools.tools_by_name["developer_apply_patch"]
        return (apply.invoke({"patch": "diff", "dry_run": True}), apply.invoke({"patch": "diff"}),
                apply.invoke({"patch": "diff", "dry_run": "false"}))

    previewed, applied, said_false = folder.run(patch_both_ways)

    assert previewed == "preview of diff"
    assert str(applied).startswith(BLOCKED_PREFIX) and str(said_false).startswith(BLOCKED_PREFIX)
