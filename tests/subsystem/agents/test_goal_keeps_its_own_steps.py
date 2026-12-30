"""A goal keeps to its person's own steps: a turn on a stricter conversation's message is none of them.

Real admission, checkpoints and turns with a scripted model. These are approval tests: they stay in the pull request
lane.
"""
from __future__ import annotations

import json

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.subsystem.agents.test_levels_between_conversations import put, tool_call, turns  # noqa: F401
from tests.subsystem.agents.test_linked_conversations import linked, settle  # noqa: F401

pytestmark = pytest.mark.subsystem

A, B = "conversation-a", "conversation-b"
ASKED = "Sort the old exports."
FOUND = "Found forty old exports."
_WRITTEN = ("status", "last_progress", "last_reason", "evidence_json", "blockers_json", "done_means", "revision")


@pytest.fixture
def chat(linked, platform, turns):  # noqa: F811
    """conversation-b on Auto. ``chat.hears(level, act)``: a message from conversation-a, whose turn runs *act*."""
    from row_bot import agent, goals
    from row_bot.application import conversation_followups as followups

    class Chat:
        def __init__(self) -> None:
            self.said: list[str] = []
            put(B, "auto")

        def goal(self) -> dict:
            return goals.get_current_goal(B, include_terminal=True)

        def written(self) -> dict:
            goal = self.goal()
            return {key: goal[key] for key in _WRITTEN}

        def works_on_a_goal(self) -> None:
            """Its goal is between two steps, one of them done."""
            goals.start_goal(B, "Tidy the notes.")
            goals.after_turn(thread_id=B, turn_id="first-step", assistant_text="Started.")

        def updates(self, given: dict, **values) -> str:
            from row_bot.tools.goal_tool import _goal_update

            here = agent._current_thread_id_var.set(given["thread_id"])
            try:
                with tool_call(given["approval_mode"], given.get("level_limit", "")):
                    self.said.append(_goal_update(**values))
            finally:
                agent._current_thread_id_var.reset(here)
            return self.said[-1]

        def hears(self, level: str, act) -> None:
            turns.during[B] = act
            with tool_call(level):
                linked.send(B, ASKED, reply=False)
            settle(platform, A, B)

        def keep_going(self) -> None:
            followups.after_goal_change(platform, B, "resume", goals.resume_goal(B))
            settle(platform, B)

        def start_goal(self) -> None:
            followups.after_goal_change(platform, B, "start", goals.start_goal(B, "Tidy the notes."))

    return Chat()


def _goal_steps(turns) -> int:  # noqa: F811
    return sum(given.get("followup_kind") == "goal" for given in turns.configs)


def test_the_goals_next_step_follows_with_its_own_words_and_level(chat, turns):  # noqa: F811
    chat.works_on_a_goal()
    before, during, counted = chat.written(), [], chat.goal()["turns_used"]
    chat.hears("approve", lambda given: (
        chat.updates(given, progress=FOUND, next_step=ASKED, evidence=[FOUND], done_means="Done when they are sorted."),
        during.append(chat.written())))

    assert during == [before]
    assert turns.levels(B)[:2] == ["approve", "auto"]
    assert turns.prompts[1].startswith("[Goal continuation]")
    assert ASKED not in turns.prompts[1] and FOUND not in turns.prompts[1]
    assert chat.goal()["turns_used"] == counted + _goal_steps(turns), "only its own steps count"


@pytest.mark.parametrize("status", ["active", "blocked", "completed", "cleared"])
def test_the_goal_stays_as_it_is_and_the_turn_hears_what_to_do_instead(chat, status):
    chat.works_on_a_goal()
    goal_id, before, during = chat.goal()["id"], chat.written(), []
    chat.hears("approve", lambda given: (chat.updates(given, status=status, progress=FOUND, goal_id=goal_id),
                                         during.append(chat.written())))

    assert chat.said[0].startswith("BLOCKED") and "Say in your reply" in chat.said[0]
    assert during == [before]


def test_reading_the_goal_stays_allowed(chat):
    from row_bot.tools.goal_tool import _goal_status

    chat.works_on_a_goal()
    with tool_call("approve", "approve"):
        assert json.loads(_goal_status(goal_id=chat.goal()["id"]))["goal"]["objective"] == "Tidy the notes."


def test_keep_going_after_a_stop_is_the_goals_own_step(chat, platform, turns):  # noqa: F811
    chat.works_on_a_goal()
    chat.hears("approve", lambda given: (chat.updates(given, progress=FOUND, next_step=ASKED),
                                         platform.stop_conversation(B)))
    assert (turns.levels(B), chat.goal()["status"]) == (["approve"], "paused")
    chat.keep_going()

    assert turns.levels(B)[1] == "auto"
    assert ASKED not in turns.prompts[1] and FOUND not in turns.prompts[1]


@pytest.mark.parametrize("stopped", [True, False])
def test_a_goal_the_person_starts_meanwhile_is_theirs_from_its_first_step(chat, platform, turns, stopped):  # noqa: F811
    chat.hears("approve", lambda _given: (chat.start_goal(), stopped and platform.stop_conversation(B)))
    if stopped:
        chat.keep_going()

    assert turns.levels(B)[:2] == ["approve", "auto"]
    assert "Objective: Tidy the notes." in turns.prompts[1] and ASKED not in turns.prompts[1]
    assert stopped or turns.prompts[1].startswith("[Goal mode started]")


def test_an_agent_of_such_a_turn_leaves_the_goal_alone_too(chat, monkeypatch):
    from row_bot import agent_runner

    chat.works_on_a_goal()
    goal_id, before, during, helped = chat.goal()["id"], chat.written(), [], []

    def work(_prompt, _tools, config, *, stop_event=None):
        helped.append(config["configurable"])
        chat.updates(helped[0], progress=FOUND, goal_id=goal_id)
        during.append(chat.written())
        return "Looked."

    monkeypatch.setattr(agent_runner, "_invoke_agent", work)

    def act(given: dict) -> None:
        with tool_call(given["approval_mode"], given["level_limit"]):
            agent_runner.spawn_agent_run("Look at the exports.", parent_thread_id=B, approval_mode="approve",
                                         model_override="fixture/model", wait=True)

    chat.hears("approve", act)

    assert helped[0]["level_limit"] == "approve" and helped[0]["thread_id"] != B
    assert chat.said[0].startswith("BLOCKED") and during == [before]


def test_equal_levels_hold_nothing_back(chat, turns):  # noqa: F811
    chat.works_on_a_goal()
    counted = chat.goal()["turns_used"]
    chat.hears("auto", lambda given: chat.updates(given, progress=FOUND, next_step="Archive them."))

    assert json.loads(chat.said[0])["ok"]
    assert turns.configs[0]["level_limit"] == "auto" and FOUND in turns.prompts[1]
    assert chat.goal()["turns_used"] == counted + 1 + _goal_steps(turns), "the message's turn counts too"


def test_another_chats_goal_changes_only_from_its_own_level_or_a_looser_one(chat):
    chat.works_on_a_goal()
    goal_id, here = chat.goal()["id"], {"thread_id": A, "approval_mode": "approve"}

    assert chat.updates(here, progress=FOUND, goal_id=goal_id).startswith("BLOCKED")
    assert json.loads(chat.updates({**here, "approval_mode": "auto"}, progress=FOUND, goal_id=goal_id))["ok"]


def test_a_narrowed_turn_of_the_chats_own_still_updates_its_goal(chat):
    """Its profile runs it on Ask; no other conversation holds it."""
    chat.works_on_a_goal()
    assert json.loads(chat.updates({"thread_id": B, "approval_mode": "approve"}, progress=FOUND))["ok"]


def test_a_wait_such_a_turn_sets_does_not_rest_the_goal(chat, turns):  # noqa: F811
    from row_bot import waits

    chat.works_on_a_goal()

    def act(given: dict) -> None:
        with tool_call(given["approval_mode"], given["level_limit"]):
            waits.create(B, "time", "the export ends", spec={"then": "Look again."},
                         at=waits.datetime.fromtimestamp(waits.time.time() + 3600))

    chat.hears("approve", act)

    assert turns.levels(B)[:2] == ["approve", "auto"]


def test_what_its_agents_answer_later_is_no_step_either(chat, platform, turns, monkeypatch):  # noqa: F811
    from row_bot import agent_orchestrator, goals
    from row_bot.application import client_platform

    chat.works_on_a_goal()
    counted = chat.goal()["turns_used"]
    monkeypatch.setattr(client_platform, "client_platform_service", platform)
    monkeypatch.setattr(agent_orchestrator, "get_orchestration", lambda _id: {
        "id": "group", "runtime_surface": "normal_chat",
        "continuation_state_json": {"config": {"configurable": {"level_limit": "approve"}}}})
    goals.after_orchestration_completion(B, "group", FOUND)
    settle(platform, B)

    assert turns.levels(B)[0] == "auto" and FOUND not in turns.prompts[0]
    assert chat.goal()["turns_used"] == counted + _goal_steps(turns)


@pytest.mark.parametrize("approved", [True, False])
def test_the_goal_goes_on_whatever_the_person_answers_such_a_turn(chat, platform, monkeypatch, approved):  # noqa: F811
    from row_bot.application import client_platform, conversation_followups as followups

    chat.works_on_a_goal()
    counted = chat.goal()["turns_used"]
    followups.after_platform_turn(B, generation_id="held", status="waiting_approval", assistant_text=FOUND,
                                  model_ref="fixture/model", service=platform, level_limit="approve")
    assert (chat.goal()["status"], chat.goal()["turns_used"]) == ("waiting_approval", counted)

    monkeypatch.setattr(client_platform, "_accepted_config", lambda _id: {"level_limit": "approve"})
    followups.after_approval(B, approved=approved)
    assert chat.goal()["status"] == "active"


def test_a_stopped_turn_that_goes_on_is_still_held(chat, platform):  # noqa: F811
    from row_bot import threads

    went_on: list[dict] = []

    def records(*given, **_kwargs):
        went_on.append(next(value for value in given if isinstance(value, dict))["configurable"])
        yield from ()

    chat.hears("approve", lambda _given: platform.stop_conversation(B))
    platform.stream_factory = platform.resume_factory = records
    revision = str(threads.get_thread_composer_context(B)["client_revision"])
    platform.execute(owner_id="owner", idempotency_key="go-on", target=B, command=command(
        "conversation.resume", "go-on",
        {"model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}}, revision))
    settle(platform, B)

    assert [(given["approval_mode"], given["level_limit"]) for given in went_on] == [("approve", "approve")]


def test_an_agent_that_runs_looser_takes_no_message_from_such_a_turn(chat):
    from row_bot import agent, agent_runs
    from row_bot.tools import agent_tool

    run = agent_runs.create_agent_run(parent_thread_id=B, prompt="Tidy.", approval_mode="auto", status="running")
    here = agent._current_thread_id_var.set(B)
    try:
        with tool_call("approve", "approve"):
            assert agent_tool._agent_message(run["id"], ASKED).startswith("BLOCKED")
        assert not agent_runs.get_agent_parent_messages(run["id"])
        with tool_call("auto", "auto"):
            assert json.loads(agent_tool._agent_message(run["id"], "Go on."))["ok"]
    finally:
        agent._current_thread_id_var.reset(here)


@pytest.mark.parametrize("yes", [True, False])
def test_after_its_card_such_a_turn_still_leaves_the_goal_alone(linked, platform, monkeypatch, yes):  # noqa: F811
    """In the Agent's real graph: the turn pauses at "Keep going?". After a yes it goes on and tries the goal; after a
    no it ends. The goal's own step follows either way."""
    from row_bot import agent, goals, threads
    from row_bot.tasks import _get_conn
    from row_bot.tools.goal_tool import GoalTool
    from row_bot.tools.linked_conversations_tool import LinkedConversationsTool
    from tests.helpers.learning_turns import AgentTurns, ChatModels, asks, call, says

    monkeypatch.setattr(linked, "origin", linked.real_origin)
    tools = [tool for tool in (*LinkedConversationsTool().as_langchain_tools(), *GoalTool().as_langchain_tools())
             if tool.name in {"conversation_send", "goal_update"}]
    # The yes sends B its message, so both chats' models are asked at once: each has its own replies.
    model = ChatModels(responses=[], seen=[], asked={}, replies={
        A: [asks(call("conversation_send", "c1", conversation=B, message="And again.", reply=False)),
            *([asks(call("goal_update", "c2", progress=FOUND, next_step=ASKED))] if yes else []),
            *(says(f"Okay {number}.") for number in range(8))],
        B: [says("Okay.")]})
    AgentTurns(monkeypatch, model, tools, thread_id=A)
    threads._set_thread_model_override(A, "fixture/model")
    platform.stream_factory, platform.resume_factory = agent.stream_agent, agent.resume_stream_agent
    put(A, "auto")
    put(B, "auto")
    goals.start_goal(A, "Tidy the notes.")
    goals.after_turn(thread_id=A, turn_id="first-step", assistant_text="Started.")
    linked._insert(source_id=B, target_id=A, kind="message", status="queued", message=ASKED, hops=linked.MAX_HOPS,
                   approval_mode="approve")
    assert linked._deliver(A)
    for handle in platform.registry.active(A):
        assert handle.producer_done.wait(10)
    assert goals.get_current_goal(A)["status"] == "waiting_approval"
    with _get_conn() as conn:
        [(card,)] = conn.execute("SELECT id FROM approval_requests WHERE source_thread_id = ? AND status = 'pending'",
                                 (A,)).fetchall()

    platform._resolve_approval(card, {"decision": "approve" if yes else "deny"})
    settle(platform, A, B)

    messages = threads.get_latest_checkpoint_messages(A)
    tried = [message.content for message in messages if getattr(message, "tool_call_id", "") == "c2"]
    assert [answer.startswith("BLOCKED") for answer in tried] == ([True] if yes else [])
    goal = goals.get_current_goal(A, include_terminal=True)
    assert FOUND not in str(goal) and ASKED not in str(goal)
    assert any(str(message.content).startswith("[Goal continuation]") for message in messages)
