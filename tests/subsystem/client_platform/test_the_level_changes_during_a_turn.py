"""The person changes the chat's approval level while Row-Bot works: the next action uses it.

Stricter reaches everything that works in or for the chat. Looser reaches only a turn the person started there, never
past what a new turn of the chat could do. The turns go through the service, the Agent's graph and the tools' own
approvals (``approval_chat``). Approval behaviour: these stay in the pull request lane.
"""
# ruff: noqa: F811 -- the imported fixtures are requested by name.
from __future__ import annotations

import pytest

from tests.fixtures.approval_chat import (  # noqa: F401
    ACTIONS, CHAT, COMMAND, DELETE, LOOK, POST, chat, platform,
)
from tests.helpers.learning_turns import asks, says

pytestmark = pytest.mark.subsystem


def works(chat, *, start: str, change: str, then: tuple, text: str = "Tidy up") -> None:
    """A turn started on *start*; while its first tool runs the person picks *change*; then it does *then*."""
    chat.works_as(asks(LOOK), asks(*then), says("Done."))
    chat.level(start)
    chat.meanwhile = lambda: chat.level(change)
    chat.says(text)


@ACTIONS
@pytest.mark.parametrize("start", ["full", "auto", "approve"])
def test_block_refuses_the_next_action_of_a_turn_at_work(chat, action, start):
    works(chat, start=start, change="block", then=(action,))

    assert chat.waiting() == []
    assert not chat.did(action)
    assert "Block" in chat.results()[-1]


@ACTIONS
def test_ask_asks_before_the_next_action_of_a_hands_off_turn(chat, action):
    works(chat, start="full", change="approve", then=(action,))
    assert len(chat.waiting()) == 1 and not chat.did(action)

    chat.answer("approve")
    assert chat.did(action)


@ACTIONS
def test_hands_off_runs_the_next_action_of_the_persons_own_turn(chat, action):
    works(chat, start="approve", change="full", then=(action,))

    assert chat.waiting() == []
    assert chat.did(action)


def test_what_only_the_person_approves_still_asks_after_hands_off_was_turned_on(chat):
    works(chat, start="approve", change="full", then=(POST,))

    assert len(chat.waiting()) == 1 and not chat.did(POST)


def test_an_action_already_running_keeps_the_level_it_started_with(chat):
    works(chat, start="full", change="approve", then=(LOOK | {"id": "c1"},))
    chat.waiting()

    assert chat.levels[:2] == ["full", "full"]
    assert chat.levels[2] == "approve"


def test_a_turn_started_on_block_gets_its_tools_with_the_next_message(chat):
    works(chat, start="block", change="full", then=(DELETE,))
    assert chat.waiting() == [] and not chat.did(DELETE)

    chat.meanwhile = lambda: None
    chat.works_as(asks(DELETE | {"id": "c2"}), says("Done."))
    chat.level("full")
    chat.says("Again")
    assert chat.waiting() == [] and chat.did(DELETE)


def careful_agent(chat) -> None:
    """The chat's agent has a level of its own: Ask."""
    from row_bot.agent_profiles import save_agent_profile

    chat.profile = save_agent_profile(display_name="Careful", description="Asks first.", instructions="Ask first.",
                                      approval_policy_json={"mode": "approve"})["id"]


def test_a_looser_level_never_passes_the_agents_own(chat):
    careful_agent(chat)
    works(chat, start="approve", change="full", then=(DELETE,))

    assert len(chat.waiting()) == 1 and not chat.did(DELETE)


@pytest.mark.parametrize(("start", "change", "agent", "waits", "ran"), [
    ("approve", "full", False, 0, True),
    ("full", "approve", False, 1, False),
    ("full", "block", False, 0, False),
    ("approve", "full", True, 1, False),
])
def test_a_queued_message_runs_at_the_chats_level_when_it_starts(chat, start, change, agent, waits, ran):
    if agent:
        careful_agent(chat)

    def while_answering():
        chat.while_answering = lambda: None
        chat.queues("And then tidy up")
        chat.level(change)

    chat.works_as(says("Looked."), asks(DELETE), says("Done."))
    chat.level(start)
    chat.while_answering = while_answering
    chat.says("Look around")
    chat.settles()

    assert len(chat.waiting()) == waits
    assert chat.did(DELETE) is ran


@pytest.mark.parametrize(("change", "ran", "asked"), [("full", False, 1), ("block", False, 0)])
def test_work_row_bot_started_itself_only_gets_stricter(chat, platform, change, ran, asked):
    from row_bot.application import conversation_followups as followups

    chat.works_as(asks(LOOK), asks(DELETE), says("Done."))
    chat.meanwhile = lambda: chat.level(change)
    followups.start(platform, CHAT, followups.Followup(kind="wait", prompt="It is time.", note="Waited"))

    assert len(chat.waiting()) == asked
    assert chat.did(DELETE) is ran


@pytest.mark.parametrize(("start", "change", "ran", "status"), [
    ("full", "block", False, "completed"),
    ("full", "approve", False, "waiting_approval"),
    ("approve", "full", False, "waiting_approval"),
    ("full", "full", True, "completed"),
])
def test_a_helper_at_work_only_gets_stricter(chat, start, change, ran, status):
    from row_bot import agent_runner

    chat.works_as(asks(LOOK), asks(DELETE), says("Tidied."))
    chat.level(start)
    chat.meanwhile = lambda: chat.level(change)
    run = agent_runner.spawn_agent_run("Tidy the notes.", parent_thread_id=CHAT, profile="worker",
                                       approval_mode=start, enabled_tool_names=["filesystem"], wait=True)

    assert run["status"] == status, run
    assert chat.did(DELETE) is ran


def starts(chat, platform, kind: str) -> None:
    """A turn in the chat: the person's own (""), or what Row-Bot starts there by itself."""
    from row_bot.application import conversation_followups as followups

    if not kind:
        chat.says("Tidy up")
    else:
        followups.start(platform, CHAT, followups.Followup(kind=kind, prompt="Go on.", note="By itself"))


OTHERS_WORK = pytest.mark.parametrize(("kind", "start", "change", "asked"), [
    ("", "approve", "full", True), ("", "full", "approve", True), ("", "full", "block", False),
    ("workflow", "approve", "full", True), ("workflow", "full", "approve", True), ("workflow", "full", "block", False),
])


@OTHERS_WORK
def test_a_helper_of_the_persons_own_turn_or_a_workflows_only_gets_stricter(chat, platform, kind, start, change, asked):
    from row_bot import agent_runner

    runs = []

    def in_the_turn():
        chat.meanwhile = lambda: chat.level(change)
        runs.append(agent_runner.spawn_agent_run("Tidy the notes.", parent_thread_id=CHAT, profile="worker",
                                                 approval_mode=start, enabled_tool_names=["filesystem"], wait=True))

    chat.works_as(asks(LOOK), asks(LOOK | {"id": "h0"}), asks(DELETE), says("Tidied."), says("Done."))
    chat.level(start)
    chat.meanwhile = in_the_turn
    starts(chat, platform, kind)
    chat.waiting()

    assert runs[0]["status"] == ("waiting_approval" if asked else "completed"), runs
    assert not chat.did(DELETE)


@OTHERS_WORK
def test_a_chat_its_helpers_woke_only_gets_stricter(chat, platform, kind, start, change, asked):
    """The person's own turn (or a workflow's) ended with helpers at work; Row-Bot goes on when they are done."""
    import contextvars
    import copy

    from row_bot import agent, agent_orchestrator

    begun = []
    chat.works_as(says("Two helpers are on it."), asks(LOOK), asks(DELETE), says("Done."))
    platform.stream_factory = lambda text, tools, config, **more: (
        begun.append(copy.deepcopy(config)) or agent.stream_agent(text, tools, config, **more))
    chat.level(start)
    starts(chat, platform, kind)
    chat.waiting()
    [config] = begun
    assert config["configurable"]["turn_kind"] == kind

    chat.meanwhile = lambda: chat.level(change)
    woken = contextvars.copy_context().run(agent_orchestrator._default_parent_executor, {
        "id": "work-1", "parent_thread_id": CHAT, "parent_generation_id": config["configurable"]["generation_id"],
        "root_objective": "Tidy up", "model_ref": "fixture/model", "approval_mode": start,
    }, "Both helpers are done.", [], config)

    assert (isinstance(woken, dict) and woken.get("type") == "interrupt") is asked, woken
    assert not chat.did(DELETE)


def test_the_person_writing_in_a_workflows_chat_is_the_person(chat, platform):
    from row_bot import tasks, workflow_turns

    task = tasks.create_task("Notes", prompts=["Tidy the notes."], schedule="daily:08:00", enabled=False)
    tasks.update_task(task, persistent_thread_id=CHAT)
    assert workflow_turns.turn_kind(CHAT, "goal") == "workflow"
    works(chat, start="approve", change="full", then=(DELETE,))

    assert chat.waiting() == [] and chat.did(DELETE)


@pytest.mark.parametrize("said", [{}, {"turn_kind": None}, {"turn_kind": 0}, {"turn_kind": "goal"}, {"turn_kind": "workflow"},
                                  {"turn_kind": "", "orchestration_internal_wake": True},
                                  {"turn_kind": "", "agent_run_id": "run-1"}],
                         ids=["missing", "none", "unreadable", "goal", "workflow", "woken", "helper"])
def test_a_turn_that_does_not_say_the_person_started_it_only_gets_stricter(chat, said):
    from row_bot import turn_approval

    def level(start: str, change: str, **more) -> str:
        turn = turn_approval.starting(start, {"approval_turn": {"since": turn_approval.number()}, **more})
        turn_approval.person_chose(CHAT, change)
        return turn_approval.level_now(turn, CHAT, None)

    assert level("approve", "full", **said) == "approve"
    assert level("full", "approve", **said) == "approve"
    assert level("approve", "full", turn_kind="") == "full"


def test_a_card_asked_before_row_bot_said_who_started_its_turn_goes_on_at_its_own_level(chat):
    import json

    from row_bot.tasks import _get_conn

    chat.works_as(asks(DELETE), asks(COMMAND | {"id": "c2"}), says("Done."))
    chat.says("Tidy up")
    [card] = chat.waiting()
    with _get_conn() as conn:
        kept = json.loads(conn.execute("SELECT approval_payload_json FROM approval_requests WHERE id=?",
                                       (card,)).fetchone()[0])
        kept.pop("turn_kind")
        conn.execute("UPDATE approval_requests SET approval_payload_json=? WHERE id=?", (json.dumps(kept), card))
    chat.level("full")
    chat.answer("approve")

    assert chat.did(DELETE) and len(chat.waiting()) == 1  # The command asks: the turn is still on Ask.


def test_only_the_level_can_change_while_a_turn_works(chat):
    from row_bot.application.client_platform import ClientPlatformError

    refused = []

    def meanwhile():
        with pytest.raises(ClientPlatformError) as error:
            chat.level("full", runtime_mode="chat_only")
        refused.append(error.value.code)

    chat.works_as(asks(LOOK), asks(DELETE), says("Done."))
    chat.meanwhile = meanwhile
    chat.says("Tidy up")

    assert len(chat.waiting()) == 1 and refused == ["generation_active"]
    assert not chat.did(DELETE)


def test_a_level_that_cannot_be_read_is_never_looser_than_ask(chat, monkeypatch):
    from row_bot import turn_approval

    def broken(_conversation_id):
        raise OSError("disk")

    chat.works_as(asks(LOOK), asks(DELETE), says("Done."))
    chat.level("full")
    chat.meanwhile = lambda: monkeypatch.setattr(turn_approval, "_choice", broken)
    chat.says("Tidy up")

    assert len(chat.waiting()) == 1 and not chat.did(DELETE)


def test_the_change_and_each_actions_level_are_in_the_activity_log(chat):
    from row_bot import activity_log

    works(chat, start="full", change="approve", then=(COMMAND,))
    chat.answer("approve")
    assert activity_log.flush()

    rows, _ = activity_log.query(conversation=CHAT)
    changes = [(row["title"], row["summary"], row["level"]) for row in reversed(rows) if row["tool"] == "approval_level"]
    assert changes[-1] == ("You changed the approval level", "Hands-off to Ask", "approve")
    assert all(row["at"] for row in rows)
    assert {row["tool"]: row["level"] for row in rows}.items() >= {"look_around": "full", "run_command": "approve"}.items()


def test_a_choice_made_while_work_waited_survives_a_restart(chat, platform):
    """What waits on a card goes on after a restart: the choice made meanwhile is kept with the chat."""
    from row_bot import agent_runner, turn_approval
    from row_bot.tasks import get_pending_approvals

    chat.works_as(asks(DELETE), says("Tidied."))
    run = agent_runner.spawn_agent_run("Tidy the notes.", parent_thread_id=CHAT, profile="worker",
                                       enabled_tool_names=["filesystem"], wait=True)
    assert run["status"] == "waiting_approval", run
    chat.level("block")
    turn_approval._chosen.clear()  # The app was closed and opened again.
    [card] = [row["id"] for row in get_pending_approvals() if row["agent_run_id"] == run["id"]]
    platform._resolve_approval(card, {"decision": "approve"})
    agent_runner.wait_for_agent_run(run["id"], timeout=20)

    assert not chat.did(DELETE)
