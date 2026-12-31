"""One task per tool call, carrying the call and never the chat.

LangGraph's ready-made agent sends each tool call of a step as its own task, so one call can wait for the
person while the others finish. Each task carried the whole state, and tasks are saved: a save held one more
copy of the chat for every call of its step. Here a task carries only its call, and
the tool node reads the state from the graph when the call runs, a form the tool node takes as it is.

A chat saved while a call waited in the old form goes on: the tool node still reads the state such a task carries.
"""
from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig, RunnableLambda
from langgraph.prebuilt import ToolNode
from langgraph.types import Send

_WHOLE_STATE = "tool_call_with_context"
_READ = "__pregel_read"  # Where LangGraph puts a task's reader of the state.


def _call_only(route: Any) -> Any:
    """*route* as the graph takes it, with a task that carries the state made to carry its call alone."""
    if isinstance(route, list):
        return [_call_only(one) for one in route]
    if isinstance(route, Send) and isinstance(route.arg, dict) and route.arg.get("__type") == _WHOLE_STATE:
        # The type is how the tool node knows a call from a message; a call from an old save may lack it.
        return Send(route.node, [{**route.arg["tool_call"], "type": "tool_call"}])
    return route


def _routes_calls_only(path: Any) -> RunnableLambda:
    def route(state: Any, config: RunnableConfig) -> Any:
        return _call_only(path.invoke(state, config))

    async def aroute(state: Any, config: RunnableConfig) -> Any:
        return _call_only(await path.ainvoke(state, config))

    return RunnableLambda(route, afunc=aroute, name=getattr(path, "name", None))


def send_calls_only(graph: Any, **compile_options: Any) -> Any:
    """*graph* from ``create_react_agent``, compiled again with tasks that carry only their call."""
    builder = graph.builder
    for branches in builder.branches.values():
        for name, branch in list(branches.items()):
            branches[name] = branch._replace(path=_routes_calls_only(branch.path))
    return builder.compile(**compile_options)


class StateReadingToolNode(ToolNode):
    """A tool node that gives a tool all of the state it always had: the library's own read, for a task that
    carries only its call, leaves out ``remaining_steps`` (no channel holds it)."""

    def _extract_state(self, input: Any, config: RunnableConfig) -> Any:
        state = super()._extract_state(input, config)
        read = (config.get("configurable") or {}).get(_READ)
        if read is None or not isinstance(state, dict) or "remaining_steps" in state:
            return state
        try:
            return {**state, **read(["remaining_steps"])}
        except KeyError:  # This graph doesn't count its steps.
            return state
