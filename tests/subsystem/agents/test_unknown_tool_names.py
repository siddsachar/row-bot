"""Tools audit WP1: a call of a tool that isn't there runs nothing and names the nearest real one.

qwen3.8:27b made up a tool name in 1.9% of its calls in the 5.4 no-harm runs (``workspace_file_find`` for
``workspace_find``, ``shell`` for ``run_command``), and those runs ran out of steps 28% of the time against 1%.
Run through the production ToolNode wrapper: the reply names the nearest tool this conversation offers, bound
or on demand, with its arguments; nothing runs, and a suggested tool still asks when it's called.
"""
from __future__ import annotations

import contextvars

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool
from langchain_core.utils.function_calling import convert_to_openai_tool

import row_bot.agent as agent
from row_bot.tools.tool_names import nearest

pytestmark = pytest.mark.subsystem


def _tool(name: str, ran: list[str]) -> StructuredTool:
    def run(path: str, pattern: str = "") -> str:
        """Finds files."""
        ran.append(name)
        return "found"

    return StructuredTool.from_function(func=run, name=name)


def _call(name: str, *, on_demand: dict | None = None,
          bound_names: tuple[str, ...] = ("workspace_find", "run_command")) -> tuple[str, list[str]]:
    from langgraph.graph import END, START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode

    ran: list[str] = []
    bound = [_tool(bound_name, ran) for bound_name in bound_names]
    graph = StateGraph(MessagesState)
    graph.add_node("tools", ToolNode(bound, wrap_tool_call=agent._wrap_platform_tool_call))
    graph.add_edge(START, "tools")
    graph.add_edge("tools", END)
    call = {"id": "call-0", "name": name, "args": {"path": "."}, "type": "tool_call"}

    def invoke() -> dict:
        agent._current_thread_id_var.set("unknown-tool-names")
        agent._current_canonical_tools_var.set(tuple(convert_to_openai_tool(tool) for tool in bound))
        offered = {key: ("filesystem", _tool(key, ran)) for key in (on_demand or {})}
        agent._current_on_demand_tools_var.set(offered)
        # As the agent's tool list is built: an old name reaches the tool under its new name.
        agent._current_renamed_tools_var.set(agent._renamed_tool_targets(bound, offered))
        return graph.compile().invoke({"messages": [AIMessage(content="", tool_calls=[call], id="ai-0")]})

    stored = contextvars.copy_context().run(invoke)["messages"][-1]
    return str(stored.content), ran


def test_a_made_up_name_runs_nothing_and_names_the_nearest_tool_with_its_arguments():
    reply, ran = _call("workspace_file_find")

    assert ran == []
    assert reply == ("There is no tool named workspace_file_find, and nothing ran. "
                     "Did you mean workspace_find(path, pattern?)?")


def test_a_tool_offered_on_demand_is_suggested_too():
    reply, ran = _call("workspace_file_copy", on_demand={"workspace_copy_file": True})

    assert ran == []
    assert "Did you mean workspace_copy_file(path, pattern?)?" in reply


def test_the_old_delete_name_still_runs_the_delete_tool():
    reply, ran = _call("workspace_file_delete", bound_names=("workspace_find", "workspace_delete_file"))

    assert (reply, ran) == ("found", ["workspace_delete_file"])


def test_a_name_like_nothing_offered_points_to_tool_search():
    reply, ran = _call("make_coffee")

    assert ran == []
    assert reply == ("There is no tool named make_coffee, and nothing ran. "
                     "Use one of your tools, or tool_search to find one.")


@pytest.mark.parametrize(("asked", "meant"), [
    ("workspace_file_read", "workspace_read_file"),
    ("workspace_file_list", "workspace_find"),
    ("workspace_file_delete", "workspace_delete_file"),
    ("shell", "run_command"),
    ("run_shell_command", "run_command"),
    ("task_creat", "task_create"),
    ("send_email", None),
    ("list_issues", None),
])
def test_the_nearest_name_is_the_one_the_model_meant(asked, meant):
    offered = ["workspace_read_file", "workspace_write_file", "workspace_find", "workspace_delete_file",
               "run_command", "task_create", "send_file", "list_memories", "search_memory"]

    assert nearest(asked, offered) == meant
