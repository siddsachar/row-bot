"""A card already put to the person is decided by their answer, whatever the chat's level became meanwhile.

The level can be changed while a card waits, and the turn goes on at the new level. Turning on Hands-off there and
pressing Deny ran the action the person had just refused. Here the turns go through the service, the Agent's graph
(rebuilt at each level, as the app does) and the tools' own approvals; only the model and what the actions reach are
fakes. Approval behaviour: these stay in the pull request lane.
"""
# ruff: noqa: F811 -- the imported fixtures are requested by name.
from __future__ import annotations

import pytest

from tests.fixtures.approval_chat import (  # noqa: F401
    ACTIONS, CHAT, COMMAND, DELETE, POST, chat, platform,
)
from tests.helpers.learning_turns import asks, call, says

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@ACTIONS
@pytest.mark.parametrize("level", ["auto", "full"])
def test_a_no_stands_after_the_level_was_loosened(chat, action, level):
    chat.asks_for(action)
    chat.level(level)
    chat.answer("deny")

    assert not chat.did(action)
    assert chat.waiting() == []


@ACTIONS
@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_a_yes_runs_it_once_at_every_level_that_allows_it(chat, action, level):
    chat.asks_for(action)
    chat.level(level)
    chat.answer("approve")

    assert chat.did(action) and len(chat.done) <= 1
    assert chat.waiting() == []


@ACTIONS
def test_a_yes_never_runs_what_block_refuses(chat, action):
    """Put on Block while the card waited: the yes doesn't get past Block, and the result says why."""
    chat.asks_for(action)
    chat.level("block")
    chat.answer("approve")

    assert not chat.did(action)
    [result] = chat.results()
    assert "Block" in result and "no tool named" not in result
    assert chat.waiting() == []


@pytest.mark.parametrize("source", ["telegram", "buddy"])
def test_a_no_given_somewhere_else_stands_too(chat, source):
    chat.asks_for(DELETE)
    chat.level("full")
    chat.answer_from(source, False)

    assert not chat.did(DELETE)


@pytest.mark.parametrize(("answer", "ran"), [("deny", False), ("approve", True)])
def test_one_card_for_two_actions_answers_both(chat, answer, ran):
    chat.asks_for(COMMAND, call("workspace_delete_file", "c2", file_path="old.txt"))
    chat.level("full")
    chat.answer(answer)

    assert (chat.did(COMMAND), chat.did(DELETE)) == (ran, ran)
    assert chat.waiting() == []


@pytest.mark.parametrize(("first", "second"), [("deny", "approve"), ("approve", "deny")])
def test_two_cards_of_one_step_each_keep_their_own_answer(chat, first, second):
    """What only the person approves is asked by itself, and what waits beside it asks again afterwards: also with
    Hands-off turned on while the first card waited, which would have run the second without asking."""
    chat.asks_for(POST, call("workspace_delete_file", "c2", file_path="old.txt"))
    chat.level("full")
    chat.answer(first)
    assert chat.did(POST) is (first == "approve") and not chat.did(DELETE)

    chat.answer(second)
    assert chat.did(POST) is (first == "approve") and chat.did(DELETE) is (second == "approve")
    assert chat.waiting() == []


@pytest.mark.parametrize("answer", ["deny", "approve"])
def test_a_helpers_card_is_decided_by_its_answer(chat, platform, answer):
    from row_bot import agent_runner, threads
    from row_bot.tasks import get_pending_approvals

    chat.works_as(asks(DELETE), says("Tidied."))
    run = agent_runner.spawn_agent_run("Tidy the notes.", parent_thread_id=CHAT, profile="worker",
                                       enabled_tool_names=["filesystem"], wait=True)
    assert run["status"] == "waiting_approval", run
    chat.level("full")
    threads._set_thread_approval_mode(run["thread_id"], "full")
    [card] = [row["id"] for row in get_pending_approvals() if row["agent_run_id"] == run["id"]]
    platform._resolve_approval(card, {"decision": answer})
    agent_runner.wait_for_agent_run(run["id"], timeout=20)

    assert chat.did(DELETE) is (answer == "approve")


def test_approve_runs_nothing_in_a_helper_whose_chat_was_put_on_block(chat, platform):
    from row_bot import agent_runner
    from row_bot.tasks import get_pending_approvals

    chat.works_as(asks(DELETE), says("Tidied."))
    run = agent_runner.spawn_agent_run("Tidy the notes.", parent_thread_id=CHAT, profile="worker",
                                       enabled_tool_names=["filesystem"], wait=True)
    assert run["status"] == "waiting_approval", run
    chat.level("block")
    [card] = [row["id"] for row in get_pending_approvals() if row["agent_run_id"] == run["id"]]
    platform._resolve_approval(card, {"decision": "approve"})
    agent_runner.wait_for_agent_run(run["id"], timeout=20)

    assert not chat.did(DELETE)
