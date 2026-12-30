"""A project's coordinator starts and lists its chats in one call (5.6 K2): its chat tools are bound up front.

Offered only on demand, conversation_start sat behind tool_search, and a coordinator's first step was to search
for it. These tests build Row-Bot's real tool assembly over its default tools (the plain chat of the B1 budget
test) in a real project. Nothing reaches a provider.
"""
from __future__ import annotations

import pytest

from tests.subsystem.agents.test_default_tool_budget import plain_chat  # noqa: F401 -- shared harness

pytestmark = pytest.mark.subsystem
CHAT_TOOLS = {"conversation_start", "conversation_links"}


@pytest.fixture
def chat(plain_chat):  # noqa: F811 -- the B1 budget test's plain chat
    from row_bot import threads

    threads.create_thread("Essays", thread_id=plain_chat.thread_id, seed_default_skills=False)
    return plain_chat


def _project(chat):
    from row_bot import chat_projects

    project = chat_projects.create_project("Writing")
    chat_projects.move_conversations([chat.thread_id], project["id"])
    return project


def test_a_coordinator_has_its_chat_tools_bound_and_other_chats_find_them_on_demand(chat):
    from row_bot import chat_projects

    bound, on_demand = chat.graph()
    assert CHAT_TOOLS <= set(on_demand) and not CHAT_TOOLS & set(bound)

    project = _project(chat)
    assert CHAT_TOOLS <= set(chat.graph()[1]), "a chat in a project that it doesn't coordinate is unchanged"

    chat_projects.make_coordinator(project["id"], chat.thread_id)
    bound, on_demand = chat.graph()

    assert CHAT_TOOLS <= set(bound) and not CHAT_TOOLS & set(on_demand)
    assert {"conversation_send", "conversation_stop"} <= set(on_demand)  # the rest stays on demand


def test_a_chat_that_stops_coordinating_is_back_to_todays_tool_list(chat):
    from row_bot import chat_projects

    fresh_bound, fresh_on_demand = chat.graph()
    project = _project(chat)
    chat_projects.make_coordinator(project["id"], chat.thread_id)
    chat_projects.move_conversations([chat.thread_id], "")

    bound, on_demand = chat.graph()

    assert set(bound) == set(fresh_bound) and set(on_demand) == set(fresh_on_demand)
