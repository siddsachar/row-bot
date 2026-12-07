"""A helper can be stopped in one call (J6): while one this chat started is still going, agent_stop is bound.

Offered only on demand, agent_stop sat behind tool_search while a helper ran for minutes. These tests build
Row-Bot's real tool assembly over its default tools (the plain chat of the B1 budget test) with a real
helper run on record. Nothing reaches a provider.
"""
from __future__ import annotations

import pytest

from tests.subsystem.agents.test_default_tool_budget import plain_chat  # noqa: F401 -- shared harness

pytestmark = pytest.mark.subsystem


@pytest.fixture
def chat(plain_chat, reload_for_data_dir):  # noqa: F811 -- the B1 budget test's plain chat
    from row_bot import threads

    reload_for_data_dir(None, "row_bot.tasks", "row_bot.agent_runs")
    threads.create_thread("Helpers", thread_id=plain_chat.thread_id, seed_default_skills=False)
    return plain_chat


def _helper(chat, status: str, parent: str = "") -> None:
    from row_bot import agent_runs

    agent_runs.create_agent_run(parent_thread_id=parent or chat.thread_id, status=status,
                                display_name="Train times", prompt="Find the trains to Leeds on Friday.")


def test_agent_stop_is_on_demand_until_a_helper_of_this_chat_runs(chat):
    bound, on_demand = chat.graph()
    assert "agent_stop" in on_demand and "agent_stop" not in bound

    _helper(chat, "running", parent="another-chat")
    assert "agent_stop" in chat.graph()[1]  # another chat's helper changes nothing here

    _helper(chat, "queued")
    bound, on_demand = chat.graph()

    assert "agent_stop" in bound and "agent_stop" not in on_demand
    assert {"agent_message", "task_delete"} <= set(on_demand)  # the rest stays on demand


@pytest.mark.parametrize("status", ["waiting_approval", "paused"])
def test_a_waiting_helper_can_still_be_stopped(chat, status):
    _helper(chat, status)

    assert "agent_stop" in chat.graph()[0]


@pytest.mark.parametrize("status", ["stopping", "completed", "stopped", "failed"])
def test_once_the_helper_is_done_or_stopping_the_tool_list_is_back_to_todays(chat, status):
    fresh_bound, fresh_on_demand = chat.graph()
    _helper(chat, status)

    bound, on_demand = chat.graph()

    assert set(bound) == set(fresh_bound) and set(on_demand) == set(fresh_on_demand)
