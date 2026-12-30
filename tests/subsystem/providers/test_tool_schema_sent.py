"""Row-Bot's own tools reach the provider without defaults that only say "not given" (tools audit WP8).

A default of "", 0, false or [] tells the model nothing: sending it is the same as leaving the field out, which
gets it when the tool runs. A field whose default is null keeps it, with its null option: null (leave it) is not
"" or [] (clear it). The provider is bound with the tools as sent; the tools themselves still run, with the same
defaults. An app's or MCP server's tool is sent as its author wrote it.
"""
from __future__ import annotations

import pytest
from langchain_core.tools import StructuredTool

from tests.subsystem.agents.test_default_tool_budget import plain_chat  # noqa: F401 -- shared harness

pytestmark = pytest.mark.subsystem

NOT_GIVEN = ("", 0, 0.0, False, [])


def _says_only_not_given(field: dict) -> bool:
    return "default" in field and any(field["default"] == value and type(field["default"]) is type(value)
                                      for value in NOT_GIVEN)


def test_the_provider_is_bound_with_row_bots_tools_as_sent(plain_chat):  # noqa: F811
    graph = plain_chat.run(lambda graph, _on_demand: graph)
    sent = {tool["function"]["name"]: tool["function"]["parameters"] for tool in graph.model.tools}

    assert set(sent) == set(graph.tools.tools_by_name)
    for name, parameters in sent.items():
        for field, schema in parameters.get("properties", {}).items():
            assert not _says_only_not_given(schema), (name, field, schema)

    task_update = sent["task_update"]["properties"]
    assert task_update["name"] == {"type": "string"}
    # Null leaves a task's messages as they are; [] would clear them: that difference stays on the page.
    assert task_update["prompts"]["default"] is None and {"type": "null"} in task_update["prompts"]["anyOf"]
    # A default that says something stays.
    assert sent["delegate_work"]["properties"]["context_mode"]["default"] == "auto"
    assert sent["delegate_work"]["properties"]["wait"] == {
        "type": "boolean", "description": "Block this turn on it: only when the person asks."}


def test_a_field_left_out_still_gets_its_default_when_the_tool_runs(plain_chat):  # noqa: F811
    tools = plain_chat.graph()[0]

    update = tools["task_update"].args_schema.model_validate({"task_id": "task-1"})
    delegate = tools["delegate_work"].args_schema.model_validate({"objective": "Review the plan"})

    assert update.enabled is None and update.name == "" and update.prompts is None
    assert delegate.wait is False and delegate.depends_on == [] and delegate.context_mode == "auto"


def test_an_apps_tool_is_sent_as_its_author_wrote_it():
    from row_bot.providers.tool_schema import provider_tool

    parameters = {"type": "object", "properties": {
        "query": {"type": "string", "default": ""},
        "limit": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None},
    }}
    tool = StructuredTool.from_function(func=lambda **kwargs: "ok", name="notion_search",
                                        description="Search Notion.", args_schema=parameters)

    assert provider_tool(tool)["function"]["parameters"] == parameters
