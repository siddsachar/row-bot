"""Keep going's steps record what they did with goal_update (5.6 K2): its tools are bound while a run is going.

Offered only on demand, qwen spent its first Keep going step searching for goal_update before it did any work.
These tests build Row-Bot's real tool assembly over its default tools (the plain chat of the B1 budget test).
Nothing reaches a provider.
"""
from __future__ import annotations

import pytest

from tests.subsystem.agents.test_default_tool_budget import plain_chat  # noqa: F401 -- shared harness

pytestmark = pytest.mark.subsystem
GOAL_TOOLS = {"goal_update", "goal_status"}


@pytest.fixture
def chat(plain_chat):  # noqa: F811 -- the B1 budget test's plain chat
    from row_bot import threads

    threads.create_thread("Poem", thread_id=plain_chat.thread_id, seed_default_skills=False)
    return plain_chat


def test_a_keep_going_run_has_its_goal_tools_bound_while_it_goes(chat):
    from row_bot import goals

    bound, on_demand = chat.graph()
    assert GOAL_TOOLS <= set(on_demand) and not GOAL_TOOLS & set(bound)

    goals.start_goal(chat.thread_id, "Write a three-line poem to poem.txt")
    bound, on_demand = chat.graph()
    assert GOAL_TOOLS <= set(bound) and not GOAL_TOOLS & set(on_demand)

    goals.pause_goal(chat.thread_id)  # handed back: Keep going resumes it, and the steps record again
    assert GOAL_TOOLS <= set(chat.graph()[0])


def test_a_chat_whose_run_ended_is_back_to_todays_tool_list(chat):
    from row_bot import goals

    fresh_bound, fresh_on_demand = chat.graph()
    goals.start_goal(chat.thread_id, "Write a three-line poem to poem.txt")
    goals.clear_goal(chat.thread_id)

    bound, on_demand = chat.graph()

    assert set(bound) == set(fresh_bound) and set(on_demand) == set(fresh_on_demand)
