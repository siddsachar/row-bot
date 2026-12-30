"""The person changes the chat's approval level while Row-Bot works: the next action uses it.

Stricter reaches everything that works in or for the chat, also from /approval in a chat app. Looser reaches only a
turn the person started there, from the chat's own control, never past what a new turn of the chat could do. No turn
goes past its agent's own level. The turns go through the service, the Agent's graph and the tools' own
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


def test_an_agent_on_ask_asks_from_the_first_action_in_a_hands_off_chat(chat):
    careful_agent(chat)
    chat.works_as(asks(DELETE), says("Done."))
    chat.level("full")
    chat.says("Tidy up")

    assert len(chat.waiting()) == 1 and not chat.did(DELETE)


def test_after_a_card_the_agents_own_level_still_counts(chat):
    careful_agent(chat)
    chat.works_as(asks(DELETE), asks(COMMAND | {"id": "c2"}), says("Done."))
    chat.says("Tidy up")
    [_] = chat.waiting()
    chat.level("full")
    chat.answer("approve")

    assert chat.did(DELETE) and len(chat.waiting()) == 1
    assert not chat.did(COMMAND)


@pytest.mark.parametrize("names_its_agent", ["snapshot", "id", "chat"])
def test_a_turn_that_starts_anywhere_keeps_to_its_agents_level(chat, names_its_agent):
    """A chat app's turn names no agent (the chat's own counts), voice and goals carry it with them."""
    from row_bot.agent_profiles import get_agent_profile

    careful_agent(chat)
    chat.works_as(asks(LOOK), asks(DELETE), says("Done."))
    chat.level("full")
    named = {"snapshot": {"agent_profile_snapshot": get_agent_profile(chat.profile)},
             "id": {"agent_profile_id": chat.profile}, "chat": {}}[names_its_agent]

    paused = from_elsewhere(chat, "Tidy up", approval_mode="full", **named)

    assert chat.levels == ["approve", "approve"]
    assert paused and not chat.did(DELETE)


def from_elsewhere(chat, text: str, **configurable) -> list:
    """A turn started without the app's service (a chat app, a goal); what it waits on."""
    from row_bot import agent

    return [payload for kind, payload in agent.stream_agent(text, [], {"configurable": {
        "thread_id": CHAT, "model_override": "fixture/model", "runtime_surface": "normal_chat",
        "runtime_mode": "agent", **configurable}}) if kind == "interrupt"]


def from_telegram(chat, text: str) -> list:
    """The person's message in the chat's own Telegram conversation; what it waits on."""
    from row_bot.channels.telegram import build_channel_runtime_config

    config = build_channel_runtime_config({"configurable": {"thread_id": CHAT}}, "message")["configurable"]
    return from_elsewhere(chat, text, **{**config, "runtime_mode": "agent"})


def said_meanwhile(chat, *levels: str) -> None:
    """While the turn's next look around runs, these are said in the chat app, in this order."""
    def meanwhile():
        chat.meanwhile = lambda: None
        for level in levels:
            approval(level)

    chat.meanwhile = meanwhile


AGAIN = LOOK | {"id": "c-again"}


def approval(level: str) -> str:
    """/approval in the chat app."""
    from row_bot.channels.commands import cmd_approval

    return cmd_approval("telegram", level, thread_id=CHAT)


@ACTIONS
def test_block_from_a_chat_app_stops_the_next_action(chat, action):
    chat.works_as(asks(LOOK), asks(action), says("Done."))
    chat.level("full")
    chat.meanwhile = lambda: approval("block")
    chat.says("Tidy up")

    assert chat.waiting() == [] and not chat.did(action)


@ACTIONS
def test_block_from_a_chat_app_stops_that_chat_apps_own_turn(chat, action):
    chat.works_as(asks(LOOK), asks(action), says("Done."))
    chat.level("full")
    chat.meanwhile = lambda: approval("block")

    assert from_telegram(chat, "Tidy up") == [] and not chat.did(action)
    assert chat.levels == ["full", "full"]


@pytest.mark.parametrize("starts", ["app", "telegram"])
@pytest.mark.parametrize(("start", "said", "runs_on"), [
    ("approve", ["auto"], "approve"),
    ("block", ["auto"], "block"),
    ("full", ["auto"], "auto"),
    ("full", ["block", "auto"], "block"),
    ("full", ["block", "ask", "auto"], "block"),
    ("full", ["auto", "ask", "auto"], "approve"),
])
def test_a_chat_app_never_loosens_what_runs(chat, starts, start, said, runs_on):
    chat.works_as(asks(LOOK), asks(AGAIN), says("Done."))
    chat.level(start)
    said_meanwhile(chat, *said)
    if starts == "app":
        chat.says("Look around")
        chat.waiting()
    else:
        from_telegram(chat, "Look around")

    assert chat.levels == [start, start, runs_on, runs_on]


def test_the_next_message_runs_at_what_the_chat_app_said_last(chat):
    chat.works_as(asks(LOOK), says("Done."), asks(AGAIN), says("Done."))
    chat.level("full")
    said_meanwhile(chat, "block", "auto")
    chat.says("Look around")
    chat.waiting()
    chat.says("Look again")
    chat.waiting()

    assert chat.levels == ["full", "full", "auto", "auto"]


def test_the_persons_own_choice_counts_after_a_chat_apps(chat):
    chat.works_as(asks(LOOK), asks(DELETE), says("Done."))
    chat.level("full")
    chat.meanwhile = lambda: [approval("block"), chat.level("full")]
    chat.says("Tidy up")

    assert chat.waiting() == [] and chat.did(DELETE)


def test_a_card_does_not_let_a_chat_app_loosen_the_turn_it_waits_for(chat):
    chat.works_as(asks(LOOK), asks(DELETE), asks(AGAIN), says("Done."))
    chat.level("full")
    said_meanwhile(chat, "ask")
    chat.says("Tidy up")
    [_] = chat.waiting()
    approval("auto")
    chat.answer("approve")

    assert chat.did(DELETE) and chat.levels == ["full", "full", "approve", "approve"]


def test_a_chat_apps_own_card_does_not_loosen_its_turn(chat):
    from row_bot.channels.approval import resume_agent_sync

    chat.works_as(asks(LOOK), asks(DELETE), asks(AGAIN), says("Done."))
    chat.level("full")
    said_meanwhile(chat, "ask")
    assert from_telegram(chat, "Tidy up")
    approval("auto")
    resume_agent_sync({"configurable": {"thread_id": CHAT, "model_override": "fixture/model"}}, True)

    assert chat.did(DELETE) and chat.levels == ["full", "full", "approve", "approve"]


def test_what_a_chat_app_held_back_stays_so_after_a_restart(chat):
    from row_bot import turn_approval

    chat.works_as(asks(LOOK), asks(DELETE), asks(COMMAND | {"id": "c3"}), says("Done."))
    chat.level("full")
    chat.meanwhile = lambda: approval("ask")
    chat.says("Tidy up")
    [_] = chat.waiting()
    approval("block")
    approval("auto")
    turn_approval._chosen.clear()  # The app was closed and opened again.
    chat.answer("approve")

    assert chat.waiting() == [] and not chat.did(COMMAND)


def test_a_window_that_still_shows_the_old_level_never_puts_it_back(chat, platform):
    """It sends the level it shows along with every change of the chat's settings."""
    from row_bot import threads
    from row_bot.application.client_platform import ClientPlatformError
    from tests.contracts.client_platform.test_headless_lifecycle import command

    chat.works_as(says("Done."))
    chat.level("full")
    shown = str(threads.get_thread_composer_context(CHAT)["client_revision"])
    approval("block")
    with pytest.raises(ClientPlatformError, match="revision_conflict"):
        platform.execute(owner_id="owner", idempotency_key="stale", target=CHAT, command=command(
            "conversation.controls", "stale", {"runtime_mode": "chat_only", "profile_id": "", "approval_mode": "full"},
            shown))

    assert threads._get_thread_approval_mode(CHAT) == "block"


@pytest.mark.parametrize("kind", ["conversation.steer", "conversation.submit"])
def test_a_message_written_at_an_older_version_of_the_chat_is_refused(chat, platform, kind):
    """The window waits for the person's own change (U131); a level changed anywhere else still holds the message."""
    from row_bot import threads
    from row_bot.application.client_platform import ClientPlatformError
    from tests.contracts.client_platform.test_headless_lifecycle import command
    from tests.helpers.client_platform_fakes import fixture_id

    refused = []

    def while_answering():
        chat.while_answering = lambda: None
        shown = str(threads.get_thread_composer_context(CHAT)["client_revision"])
        chat.level("full")
        payload = {"text": "And then tidy up", "attachment_refs": []}
        payload |= ({"steering_id": fixture_id("late")} if kind == "conversation.steer" else
                    {"submission_id": fixture_id("late"),
                     "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"}})
        with pytest.raises(ClientPlatformError) as error:
            platform.execute(owner_id="owner", idempotency_key="late", target=CHAT,
                             command=command(kind, "late", payload, shown))
        refused.append(error.value.code)

    chat.works_as(says("Done."), asks(DELETE), says("Tidied."))
    chat.level("block")
    chat.while_answering = while_answering
    chat.says("Hello")

    assert chat.waiting() == [] and not chat.did(DELETE)
    assert refused == ["revision_conflict"]


def test_the_chat_app_says_the_level_the_chats_agent_works_on(chat):
    careful_agent(chat)
    chat.works_as(says("Done."))

    assert approval("auto").startswith("This chat's agent works on Ask at most. Approvals here: **Ask**")
    assert approval("").startswith("Approvals here: **Ask**")
    assert approval("block").startswith("Approvals here: **Block**")


def test_a_chat_apps_change_is_in_the_activity_log(chat):
    from row_bot import activity_log

    chat.works_as(says("Done."))
    chat.level("full")
    approval("block")
    approval("block")
    assert activity_log.flush()

    rows, _ = activity_log.query(conversation=CHAT)
    changes = [(row["title"], row["summary"], row["level"]) for row in rows if "/approval" in row["title"]]
    assert changes == [("/approval in a chat app changed the approval level", "Hands-off to Block", "block")]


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
    chat.meanwhile = lambda: monkeypatch.setattr(turn_approval, "_picked", broken)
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
