"""A chat that coordinates others (5.5.2): their results and failures come back by themselves, and a busy chat reads
what another one sends at its next step.

Real graph, checkpoints, projection and turns; each chat's model is scripted, so nothing calls a provider.
"""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import subprocess
import threading
import time
from types import SimpleNamespace
from typing import Any

from langchain_core.tools import tool
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says
from tests.subsystem.agents.test_linked_conversations import settle

pytestmark = pytest.mark.subsystem
HERE, OTHER = "conversation-a", "conversation-b"
# How long a step may take before the test gives up. Several chats run their turns at once, and the whole suite on
# many workers slows them a lot: a step that passes returns as soon as it is done, so the limit costs nothing.
WAIT = 60.0


def _until(done: Any, failure: str) -> None:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        if done():
            return
        time.sleep(0.025)
    raise AssertionError(failure)


class ChatModels(ScriptedModel):
    """Each chat's own replies in order, by its id or name; an exception is raised, a function makes the reply.
    Requests are kept by chat."""

    replies: dict[str, list[Any]] = {}
    asked: dict[str, list[list[Any]]] = {}

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        from langchain_core.outputs import ChatGeneration, ChatResult

        from row_bot import linked_conversations
        from row_bot.runtime.executions import current_execution

        chat = current_execution().conversation_id
        name = chat if chat in self.replies else linked_conversations._name(chat)
        self.asked.setdefault(name, []).append(list(messages))
        reply = self.replies[name].pop(0)
        if isinstance(reply, Exception):
            raise reply
        return ChatResult(generations=[ChatGeneration(message=reply() if callable(reply) else reply)])


@pytest.fixture
def chats(platform, monkeypatch):  # noqa: F811
    """conversation-a and conversation-b with the real conversation tools, and a ``work`` tool that waits."""
    from row_bot import agent, linked_conversations as linked, threads
    from row_bot.application import client_platform, conversation_followups
    from row_bot.tools.goal_tool import GoalTool
    from row_bot.tools.linked_conversations_tool import LinkedConversationsTool

    monkeypatch.setattr(client_platform, "client_platform_service", platform)
    conversation_followups._PENDING.clear()
    linked._STARTS.clear()
    linked._HELD.clear()
    linked._KEPT.clear()
    linked._FOR_GOAL.clear()
    working, go_on = threading.Event(), threading.Event()

    @tool
    def work() -> str:
        """Work for a while."""
        working.set()
        assert go_on.wait(WAIT)
        return "Worked."

    model = ChatModels(responses=[], seen=[], replies={}, asked={})
    AgentTurns(monkeypatch, model, [work, *LinkedConversationsTool().as_langchain_tools(),
                                     *GoalTool().as_langchain_tools()], thread_id=HERE)
    for chat in (HERE, OTHER):
        threads._set_thread_model_override(chat, "fixture/model")
    platform.stream_factory, platform.resume_factory = agent.stream_agent, agent.resume_stream_agent

    class Chats:
        def person(self, chat: str, text: str) -> None:
            key = f"{chat}-{time.monotonic_ns()}"
            platform.execute(owner_id="owner", idempotency_key=key, target=chat,
                             command=command("conversation.submit", key, {
                                 "text": text, "model_selection": {"provider_id": "fixture",
                                                                   "model_ref": "fixture/model"}},
                                 str(threads.get_thread_composer_context(chat)["client_revision"])))

        def read(self, chat: str, step: int) -> str:
            """What the chat's model was sent at its *step*-th request."""
            return "\n".join(str(message.content) for message in model.asked[chat][step])

        def came(self, chat: str, count: int = 1) -> list[str]:
            """The messages from other chats that *chat* shows, once there are *count*."""
            found: list[str] = []
            deadline = time.monotonic() + WAIT
            while time.monotonic() < deadline:
                found = [row["blocks"][0]["text"] for row in platform.snapshot(chat)["rows"]
                         if row.get("note") == "linked"]
                if len(found) >= count:
                    break
                time.sleep(0.025)
            return found

        def queued(self, chat: str, count: int) -> None:
            def waiting() -> bool:
                with closing(linked._conn()) as conn:
                    return conn.execute("SELECT COUNT(*) FROM conversation_links WHERE target_id = ? AND "
                                        "status = 'queued'", (chat,)).fetchone()[0] == count

            _until(waiting, f"{count} messages never waited for {chat}")

        def idle(self, chat: str, steps: int) -> None:
            """Until *chat*'s model was asked *steps* times and its turn is over, whatever others still owe it."""
            _until(lambda: len(model.asked.get(chat, [])) == steps and not platform.registry.active(chat),
                   f"{chat} never came to rest after {steps} steps")

        def as_tool_of(self, chat: str) -> None:
            """What follows runs as a tool in a turn of *chat* would."""
            monkeypatch.setattr(linked, "origin", lambda: linked.Origin(chat, "turn", chat))

    found = Chats()
    found.model, found.platform, found.working, found.go_on, found.linked = model, platform, working, go_on, linked
    yield found
    go_on.set()


def start(title: str, call_id: str = "c1", **args: Any) -> dict[str, Any]:
    return call("conversation_start", call_id, title=title, message=f"Write {title}.", **args)


def git(folder: str | Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


def test_a_started_chats_result_comes_back_by_itself(chats):
    chats.model.replies = {HERE: [asks(start("Part 1")), says("Started."), says("Part 1 is in.")],
                           "Part 1": [says("Part 1 is in part1.md.")]}
    chats.person(HERE, "Coordinate this")

    assert chats.came(HERE) == ["Part 1 is in part1.md."]
    settle(chats.platform, HERE)
    assert "can't approve anything for the person" in chats.read(HERE, 2)
    assert chats.came(chats.linked.links(HERE)[0]["conversation_id"]) == ["Write Part 1."], \
        "the result asks for no answer"


def test_a_chat_started_only_for_the_person_brings_nothing_back(chats):
    chats.model.replies = {HERE: [asks(start("Diary", report=False)), says("Started.")], "Diary": [says("Hello.")]}
    chats.person(HERE, "Start me a diary chat")
    settle(chats.platform, HERE)
    settle(chats.platform, chats.linked.links(HERE)[0]["conversation_id"], HERE)
    assert len(chats.model.asked[HERE]) == 2


def test_a_chat_that_fails_says_so_once(chats):
    chats.model.replies = {HERE: [asks(start("Part 1")), says("Started."), says("Part 1 failed.")],
                           "Part 1": [ValueError("The model isn't loaded")]}
    chats.person(HERE, "Coordinate this")

    [line] = chats.came(HERE)
    settle(chats.platform, HERE)
    assert line.startswith("It didn't finish, so there is no answer: ")
    assert len(chats.model.asked[HERE]) == 3


def test_a_chat_the_person_stops_says_so(chats):
    chats.model.replies = {HERE: [asks(start("Part 1")), says("Started."), says("Part 1 was stopped.")],
                           "Part 1": [asks(call("work", "w1")), says("Never said.")]}
    chats.person(HERE, "Coordinate this")
    assert chats.working.wait(WAIT)
    [card] = chats.linked.links(HERE)
    assert not card["stopping"]
    chats.platform.stop_conversation(card["conversation_id"])
    assert [(card["state"], card["stopping"]) for card in chats.linked.links(HERE)] == [("working", True)], \
        "its step hasn't let go yet"
    chats.go_on.set()

    assert chats.came(HERE) == ["It was stopped before it answered: the person stopped it."]


def test_a_chat_the_person_deletes_while_it_works_says_so(chats):
    from row_bot.thread_cleanup import delete_thread

    chats.model.replies = {HERE: [asks(start("Part 1")), says("Started."), says("Part 1 was stopped.")],
                           "Part 1": [asks(call("work", "w1")), says("Never said.")]}
    chats.person(HERE, "Coordinate this")
    assert chats.working.wait(WAIT)
    part = chats.linked.links(HERE)[0]["conversation_id"]
    threading.Timer(0.5, chats.go_on.set).start()
    delete_thread(part)

    assert chats.came(HERE) == ["It was stopped before it answered: the person deleted that chat."]
    assert not chats.linked.awaits_answer(HERE)


def test_a_busy_chat_reads_a_message_at_its_next_step_and_its_reply_goes_back(chats):
    from row_bot import threads
    from row_bot.approval_review import person_messages

    shown: list[list[str]] = []  # What the chat shows while the step that read the message still works.

    def in_blue() -> Any:
        shown.append(chats.came(OTHER))
        return says("Done, in blue.")

    chats.model.replies = {OTHER: [asks(call("work", "w1")), in_blue],
                           HERE: [asks(call("conversation_send", "s1", conversation=OTHER, message="Use blue.")),
                                  says("Told it."), says("It used blue.")]}
    chats.person(OTHER, "Draw the chart")
    assert chats.working.wait(WAIT)
    chats.person(HERE, "Tell the other chat to use blue")
    chats.queued(OTHER, 1)
    chats.go_on.set()

    assert chats.came(HERE) == ["Done, in blue."]
    assert chats.came(OTHER) == ["Use blue."] and shown == [["Use blue."]]
    assert "Use blue." in chats.read(OTHER, 1) and "not from the person" in chats.read(OTHER, 1)
    assert len(chats.model.asked[OTHER]) == 2, "read in the turn under way, not in one of its own"
    assert person_messages(threads.get_latest_checkpoint_messages(OTHER)) == ("Draw the chart",)


@pytest.mark.parametrize("goal", [False, True])
def test_a_coordinator_waits_for_its_chats_and_is_not_told_to_carry_on(chats, monkeypatch, goal):
    from row_bot import goals
    from row_bot.application import conversation_followups

    monkeypatch.setattr(conversation_followups, "_still_working", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(goals, "_verify_goal", lambda *_args, **_kwargs: {"verdict": "complete", "reason": "Done."})
    # With a goal, the step that reads the answer says it's done (5.6 K2).
    done = [asks(call("goal_update", "g1", status="completed", progress="Part 1 is in."))] if goal else []
    chats.model.replies = {
        HERE: [asks(start("Part 1")), says("Part 1 is being written. Then I'll check the file."),
               *done, says("Part 1 is in.")],
        "Part 1": [asks(call("work", "w1")), says("Part 1 is in part1.md.")]}
    if goal:
        goals.start_goal(HERE, "Get the guide written")
    chats.person(HERE, "Coordinate this")
    assert chats.working.wait(WAIT)
    chats.idle(HERE, 2)
    time.sleep(0.5)
    assert len(chats.model.asked[HERE]) == 2, "nothing to do until the chat answers"

    assert not goal or goals.get_current_goal(HERE)["status"] == "active"

    chats.go_on.set()
    assert chats.came(HERE) == ["Part 1 is in part1.md."]
    settle(chats.platform, HERE)
    assert not goal or goals.get_current_goal(HERE, include_terminal=True)["status"] == "completed"


@pytest.mark.parametrize("during", [True, False])
def test_a_result_is_read_once_though_the_persons_message_and_a_due_goal_step_wait_too(chats, monkeypatch, during):
    from row_bot import goals
    from row_bot.application.conversation_followups import Followup, schedule

    monkeypatch.setattr(goals, "_verify_goal", lambda *_args, **_kwargs: {"verdict": "complete", "reason": "Done."})
    written = threading.Event()

    def part() -> Any:
        assert written.wait(20)
        return says("Part 1 is in part1.md.")

    chats.model.replies = {HERE: [asks(start("Part 1")), says("Started."), asks(call("work", "w1")),
                                  says("The title is set."),
                                  asks(call("goal_update", "g1", status="completed", progress="Part 1 is in.")),
                                  says("Part 1 is in.")], "Part 1": [part]}
    goal = goals.start_goal(HERE, "Get the guide written")
    chats.person(HERE, "Coordinate this")
    chats.idle(HERE, 2)
    chats.person(HERE, "Change the title")
    assert chats.working.wait(WAIT)
    schedule(HERE, Followup(kind="goal", prompt="Take the step that was due", note="Goal", goal_id=goal["id"]))
    if during:
        written.set()
        chats.queued(HERE, 1)
    chats.go_on.set()
    if not during:
        chats.idle(HERE, 4)
        assert goals.get_goal(goal["id"])["status"] == "active", "it waits for the chat"
        written.set()

    assert chats.came(HERE) == ["Part 1 is in part1.md."]
    settle(chats.platform, HERE)
    assert goals.get_goal(goal["id"])["status"] == "completed"
    assert "Part 1 is in part1.md." in chats.read(HERE, 3 if during else 4)
    assert "Take the step that was due" not in str(chats.model.asked[HERE])
    # One more step either way: the one that says it's done with goal_update (5.6 K2).
    assert len(chats.model.asked[HERE]) == 6


def test_results_that_arrive_while_the_coordinator_works_are_read_together(chats):
    parts = ["Part 1", "Part 2", "Part 3"]

    def written(part: str) -> Any:
        # Only once the coordinator works: it reads one that is in by its step before, so three would never wait.
        def reply() -> Any:
            assert chats.working.wait(WAIT)
            return says(f"{part} is written.")
        return reply

    chats.model.replies = {
        HERE: [asks(*(start(part, f"c{n}") for n, part in enumerate(parts))), asks(call("work", "w1")),
               says("All three are in.")],
        **{part: [written(part)] for part in parts}}
    chats.person(HERE, "Coordinate this")
    assert chats.working.wait(WAIT)
    chats.queued(HERE, 3)
    chats.go_on.set()
    settle(chats.platform, HERE)

    assert sorted(chats.came(HERE, 3)) == [f"{part} is written." for part in parts]
    assert all(f"{part} is written." in chats.read(HERE, 2) for part in parts)
    assert len(chats.model.asked[HERE]) == 3, "one turn read them all"


def test_the_result_is_what_the_chat_ends_with_not_the_step_it_announces(chats, monkeypatch):
    from row_bot.application import conversation_followups

    monkeypatch.setattr(conversation_followups, "_still_working", lambda *_args, **_kwargs: True)
    chats.model.replies = {HERE: [asks(start("Part 1")), says("Started."), says("Part 1 is in.")],
                           "Part 1": [says("I have the outline. Next I'll write the file."), says("It's in part1.md.")]}
    chats.person(HERE, "Coordinate this")
    assert chats.came(HERE) == ["It's in part1.md."]


def test_a_chat_whose_agents_still_work_answers_when_they_end(chats, monkeypatch):
    from row_bot import agent_orchestrator as orchestrator, agent_runs
    from row_bot.runtime.executions import current_execution

    def asks_an_agent(self, messages, **kwargs):  # The turn starts an agent before it replies.
        turn = current_execution()
        if turn is not None and turn.conversation_id == OTHER:
            group = orchestrator.create_or_get_orchestration(
                parent_thread_id=OTHER, parent_generation_id=turn.generation_id, root_objective="Find music.",
                model_ref="fixture/model", approval_mode="block", runtime_surface="normal_chat",
                orchestration_version=2)
            agent_runs.create_agent_run(run_id="helper", status="running", parent_thread_id=OTHER,
                                        thread_id="helper-thread", prompt="Find it", model_override="fixture/model")
            orchestrator.register_member(group["id"], "helper", required=True)
        return generate(self, messages, **kwargs) if turn is not None else late(messages)

    def late(_messages):
        from langchain_core.outputs import ChatGeneration, ChatResult
        return ChatResult(generations=[ChatGeneration(message=says("The music is piano."))])

    generate = ChatModels._generate
    monkeypatch.setattr(ChatModels, "_generate", asks_an_agent)
    chats.model.replies = {HERE: [asks(call("conversation_send", "s1", conversation=OTHER, message="Find music.")),
                                  says("Asked."), says("Piano it is.")],
                           OTHER: [says("I asked an agent to look.")]}
    chats.person(HERE, "Ask the other chat for music")
    for _ in range(400):
        if chats.model.asked.get(OTHER) and not chats.platform.registry.active(OTHER):
            break
        time.sleep(0.025)
    agent_runs.finish_agent_run("helper", "completed", summary="Piano.")

    assert chats.came(HERE) == ["The music is piano."]


def cut_off(chats) -> None:
    """Row-Bot closed while conversation-b worked on a message from conversation-a, which had one answer unread."""
    chats.linked._insert(source_id=HERE, target_id=OTHER, kind="message", status="running", message="Write Part 1.",
                         hops=1, reply_expected=1, generation_id="the-turn-that-was-lost")
    chats.linked._insert(source_id=OTHER, target_id=HERE, kind="reply", status="queued", message="Part 2 is in.")


CUT_OFF = "It didn't finish, so there is no answer: Row-Bot closed while it worked."


def test_after_a_restart_row_bot_caused_the_coordinator_goes_on_with_what_was_due(chats, monkeypatch):
    from row_bot.application import startup_state

    monkeypatch.setattr(startup_state, "last_exit_was_app_initiated", lambda: True)
    chats.model.replies = {HERE: [says("Part 1 has to run again."), says("Noted.")]}
    cut_off(chats)
    chats.linked.recover(chats.platform)

    assert sorted(chats.came(HERE, 2)) == [CUT_OFF, "Part 2 is in."]
    settle(chats.platform, HERE, OTHER)
    chats.linked.recover(chats.platform)
    settle(chats.platform, HERE, OTHER)
    assert len(chats.came(HERE)) == 2, "once"


@pytest.mark.parametrize("first", ["recovery", "goal"])
def test_after_a_restart_a_goal_that_cannot_go_on_still_answers_who_asked(chats, monkeypatch, first):
    """The message waited for the goal, which paused before its first new step: nobody answered."""
    from row_bot import goals
    from row_bot.application import conversation_followups, startup_state

    monkeypatch.setattr(startup_state, "last_exit_was_app_initiated", lambda: True)
    chats.model.replies = {OTHER: [says("An older answer, to the person.")], HERE: [says("Part 1 waits for you.")]}
    chats.person(OTHER, "Something else")
    settle(chats.platform, OTHER)
    from langchain_core.messages import HumanMessage

    from row_bot import threads

    threads.append_checkpoint_messages(OTHER, [HumanMessage("Write Part 1.", id="m1")])
    chats.linked._insert(source_id=HERE, target_id=OTHER, kind="message", status="running", message="Write Part 1.",
                         hops=1, reply_expected=1, generation_id="the-turn-that-was-lost")
    goal = goals.start_goal(OTHER, "Write part 1")
    # No model is left for the goal's step.
    monkeypatch.setattr(conversation_followups, "start", lambda service, chat, followup, start=(
        conversation_followups.start), **kwargs: None if followup.kind == "goal" else start(
        service, chat, followup, **kwargs))
    steps = [lambda: chats.linked.recover(chats.platform),
             lambda: conversation_followups.continue_goals_after_restart(chats.platform)]
    for step in steps if first == "recovery" else reversed(steps):
        step()

    assert goals.get_goal(goal["id"])["status"] == "paused"
    assert chats.came(HERE) == ["Keep going isn't finished (paused): It couldn't start. Choose a model, "
                                "then press Keep going." if first == "recovery" else CUT_OFF]
    settle(chats.platform, HERE, OTHER)
    assert len(chats.came(HERE)) == 1, "once"


@pytest.mark.parametrize("how", ["writes", "continues"])
def test_after_a_normal_start_what_was_due_waits_for_the_person(chats, how):
    from row_bot import threads

    chats.model.replies = {HERE: [says("Part 1 has to run again."), says("Nothing more.")]}
    cut_off(chats)
    chats.linked.recover(chats.platform)
    time.sleep(0.5)
    assert chats.model.asked == {} and chats.linked.unread(HERE) == {"results": 2, "messages": 0}

    if how == "writes":
        chats.person(HERE, "Where are we?")
    else:
        chats.platform.execute(owner_id="owner", idempotency_key="go-on", target=HERE, command=command(
            "conversation.link.continue", "go-on", {},
            str(threads.get_thread_composer_context(HERE)["client_revision"])))
    assert sorted(chats.came(HERE, 2)) == [CUT_OFF, "Part 2 is in."]
    settle(chats.platform, HERE, OTHER)
    assert len(chats.model.asked[HERE]) == 1, "one turn read them all"
    assert chats.linked.unread(HERE) == {"results": 0, "messages": 0}


def test_closing_row_bot_is_not_the_persons_stop(chats):
    """Closing cancels every turn at work. The coordinator was told its chat was stopped, and a goal at work was
    paused as if the person had stopped it, so it never went on after an update."""
    from row_bot import goals

    chats.model.replies = {HERE: [asks(start("Part 1")), says("Started.")],
                           "Part 1": [asks(call("work", "w1")), says("Never said.")]}
    chats.person(HERE, "Coordinate this")
    assert chats.working.wait(WAIT)
    part = chats.linked.links(HERE)[0]["conversation_id"]
    goal = goals.start_goal(OTHER, "Finish the film")
    chats.model.replies[OTHER] = [asks(call("work", "w2")), says("Never said.")]
    chats.working.clear()
    chats.person(OTHER, "Work on the goal")
    assert chats.working.wait(WAIT)
    at_work = [*chats.platform.registry.active(part), *chats.platform.registry.active(OTHER)]
    assert len(at_work) == 2

    chats.platform.registry.shutdown()
    chats.go_on.set()
    for handle in at_work:
        assert handle.producer_done.wait(10)
    time.sleep(0.5)
    assert goals.get_goal(goal["id"])["status"] == "active", "the next start pauses it, or goes on with it"

    chats.linked.recover(chats.platform)
    assert chats.linked.unread(HERE) == {"results": 1, "messages": 0}
    [(_, due)] = chats.linked.waiting_for(SimpleNamespace(domain="conversation", conversation_id=HERE))
    assert CUT_OFF in due.content


@pytest.mark.parametrize("ends", ["done", "paused", "paused as the turn ends", "paused while it replies"])
def test_a_chat_that_works_on_a_goal_answers_once_when_the_goal_ends(chats, monkeypatch, ends):
    from row_bot import goals
    from row_bot.application import conversation_followups

    # The verifier judges only the step that says the goal is done (5.6 K2).
    monkeypatch.setattr(goals, "_verify_goal", lambda *_args, **_kwargs: {"verdict": "complete", "reason": "So."})
    if ends != "done":  # The next step can't start yet (a provider limit): the person pauses the goal meanwhile.
        monkeypatch.setattr(conversation_followups, "start", lambda service, chat, followup, start=(
            conversation_followups.start), **kwargs: start(service, chat, followup, **kwargs)
            if followup.kind != "goal" else None)
        monkeypatch.setattr(conversation_followups, "schedule", lambda *_args: None)
    chats.model.replies = {HERE: [asks(start("Part 1")), says("Started."), says("Part 1 is in.")],
                           "Part 1": [asks(call("work", "w1")), says("The outline is there."),
                                      asks(call("goal_update", "g1", status="completed", progress="All written.")),
                                      says("All written.")]}
    chats.person(HERE, "Coordinate this")
    assert chats.working.wait(WAIT)
    part = chats.linked.links(HERE)[0]["conversation_id"]
    goal = goals.start_goal(part, "Write part 1")
    if ends == "paused as the turn ends":
        began = chats.linked._goal_began

        def paused_meanwhile(chat: str) -> float | None:
            """The person pauses the goal just after the turn's end saw it at work."""
            at = began(chat)
            if chat != part:  # The other chat's turn can end first.
                return at
            monkeypatch.setattr(chats.linked, "_goal_began", began)
            goals.set_goal_status(goal["id"], "paused", reason="You paused it.")
            return at

        monkeypatch.setattr(chats.linked, "_goal_began", paused_meanwhile)
    if ends == "paused while it replies":
        goals.set_goal_status(goal["id"], "paused", reason="You paused it.")
    chats.go_on.set()

    if ends == "paused":
        for _ in range(400):
            if not chats.platform.registry.active(part) and chats.linked._FOR_GOAL:
                break
            time.sleep(0.025)
        assert chats.linked.links(HERE)[0]["state"] == "working"
        goals.set_goal_status(goal["id"], "paused", reason="You paused it.")
    [said] = chats.came(HERE)
    settle(chats.platform, HERE, part)
    assert said == ("All written." if ends == "done" else
                    "The outline is there.\n\nKeep going isn't finished (paused): You paused it.")
    assert len(chats.came(HERE)) == 1, "once"


def test_a_chat_another_one_started_starts_none_until_the_person_writes_there(chats):
    chats.model.replies = {
        HERE: [asks(start("Part 1")), says("Started."), says("Part 1 is in.")],
        "Part 1": [asks(start("Part 1b")), says("I need another chat."), asks(start("Part 1b", "c2")), says("Started it.")],
        "Part 1b": [says("Part 1b is in.")]}
    chats.person(HERE, "Coordinate this")
    chats.came(HERE)
    part = chats.linked.links(HERE)[0]["conversation_id"]
    settle(chats.platform, HERE, part)
    assert chats.linked.links(part) == []

    chats.person(part, "Yes, start it")
    settle(chats.platform, part)
    assert [link["title"] for link in chats.linked.links(part)] == ["Part 1b"]


# --- Looking into another chat, stopping one, and the list ---------------------------------------------


def test_a_working_chat_is_read_with_the_step_it_is_on_and_its_last_messages(chats):
    chats.model.replies = {OTHER: [asks(call("work", "w1"), content="On it."), says("Drawn.")]}
    chats.person(OTHER, "Draw the chart")
    assert chats.working.wait(WAIT)
    chats.as_tool_of(HERE)

    for _ in range(400):  # Its turn saves in the background: the step can start before its line is there.
        seen = chats.linked.read(OTHER)
        if "On it." in seen:
            break
        time.sleep(0.025)
    chats.go_on.set()
    settle(chats.platform, OTHER)

    assert "working since" in seen and "using work" in seen
    assert seen.endswith("Person: Draw the chart\n\nRow-Bot: On it.")
    assert chats.linked.read(OTHER, 1).endswith("\n\nRow-Bot: Drawn.") and ": done since" in chats.linked.read(OTHER, 1)


def test_a_chat_that_waits_for_its_code_folder_says_so(chats):
    from row_bot.agent_runs import acquire_agent_write_lock, create_agent_run, release_agent_write_lock
    from row_bot.application.conversation_writer import hold_folder, waiting_for_folder, writer_run

    linked = chats.linked
    chats.as_tool_of(HERE)
    chats.model.replies = {"Menu": [asks(call("work", "w1")), says("Done.")]}
    menu = linked.start("Menu", "Write the menu.")["conversation_id"]
    assert chats.working.wait(WAIT)

    def row():
        return chats.platform.get_conversation(menu)

    create_agent_run(run_id="holder", status="running", thread_id="other-chat", prompt="Other work")
    assert acquire_agent_write_lock("developer:site", "holder")
    stop = threading.Event()

    def turn():
        with writer_run(menu, "site", "menu-turn", stop) as run_id:
            hold_folder(run_id)

    held = threading.Thread(target=turn)
    held.start()
    try:
        _until(lambda: menu in waiting_for_folder(), "it never waited for the folder")
        [shown] = linked.links(HERE)
        assert shown["state"] == "working" and shown["folder_wait"] and row()["folder_wait"]
        assert "waiting for its code folder" in linked.read(menu)
    finally:
        release_agent_write_lock(run_id="holder")
        held.join(WAIT)
    assert not held.is_alive() and not row()["folder_wait"]
    assert not linked.links(HERE)[0]["folder_wait"]
    chats.go_on.set()
    settle(chats.platform, menu)


def test_nothing_of_an_incognito_chat_is_read_and_it_takes_no_message(chats):
    from row_bot import threads

    chats.model.replies = {OTHER: [says("It's the blue folder.")]}
    chats.person(OTHER, "Where is the secret plan?")
    settle(chats.platform, OTHER)
    threads.set_thread_incognito(OTHER, True)
    chats.as_tool_of(HERE)

    seen = chats.linked.read(OTHER)
    assert "incognito" in seen and "working" not in seen and "blue" not in seen
    with pytest.raises(chats.linked.LinkError, match="incognito"):
        chats.linked.send(OTHER, "What's the plan?")


def test_a_chat_stops_one_it_started_at_once_and_hears_nothing_more_of_it(chats, monkeypatch):
    from row_bot.tools import approval_gate

    monkeypatch.setattr(approval_gate, "gate_action", lambda *_a, **_k: pytest.fail("Its own chat needs no approval"))
    chats.model.replies = {HERE: [asks(start("Part 1")), says("Started.")],
                           "Part 1": [asks(call("work", "w1")), says("Never said.")]}
    chats.person(HERE, "Coordinate this")
    assert chats.working.wait(WAIT)
    chats.as_tool_of(HERE)
    part = chats.linked.links(HERE)[0]["conversation_id"]
    for _ in range(400):
        if not chats.platform.registry.active(HERE):
            break
        time.sleep(0.025)

    assert chats.linked.stop("Part 1", "The plan changed").startswith("Stopped “Part 1”.")
    chats.go_on.set()
    settle(chats.platform, HERE, part)

    assert chats.linked.links(HERE)[0]["state"] == "stopped"
    assert len(chats.model.asked[HERE]) == 2, "it stopped the chat itself: no line about it comes back"
    assert chats.linked.stop("Part 1") == "“Part 1” isn't working on anything."


def test_a_chat_stopped_while_it_waits_for_the_person_reads_stopped(chats):
    chats.model.replies = {HERE: [asks(start("Part 1")), says("Started.")],
                           OTHER: [asks(call("work", "w1")), says("Drawn.")],
                           "Part 1": [asks(call("conversation_stop", "s1", conversation=OTHER))]}
    chats.person(OTHER, "Draw the chart")
    assert chats.working.wait(WAIT)
    chats.person(HERE, "Coordinate this")

    def part_1() -> str:
        return next((link["state"] for link in chats.linked.links(HERE)), "")

    for _ in range(400):  # It asks the person before it stops a chat it didn't start.
        if part_1() == "waiting" and not chats.platform.registry.active(HERE):
            break
        time.sleep(0.025)
    assert part_1() == "waiting"
    chats.as_tool_of(HERE)
    chats.linked.stop("Part 1")
    assert part_1() == "stopped"
    chats.go_on.set()
    settle(chats.platform, OTHER)
    assert len(chats.model.asked[OTHER]) == 2, "nothing was approved, so it worked on"


@pytest.mark.parametrize("refusal", [None, "Action cancelled by user."])
def test_stopping_a_chat_it_did_not_start_needs_an_approval(chats, monkeypatch, refusal):
    from row_bot.tools import approval_gate

    asked: list[dict[str, Any]] = []
    monkeypatch.setattr(approval_gate, "gate_action", lambda payload, **_: asked.append(payload) or refusal)
    chats.model.replies = {OTHER: [asks(call("work", "w1")), says("Drawn.")]}
    chats.person(OTHER, "Draw the chart")
    assert chats.working.wait(WAIT)
    chats.as_tool_of(HERE)

    said = chats.linked.stop(OTHER, "It's the wrong chart")
    chats.go_on.set()
    settle(chats.platform, OTHER)

    assert asked[0]["question"] == "Stop “Draw the chart”?" and asked[0]["description"] == "It's the wrong chart"
    stopped = chats.model.asked[OTHER][1:] == []
    assert stopped is (refusal is None) and (said == refusal or said.startswith("Stopped"))


def test_the_list_says_what_each_chat_does_what_it_waits_on_and_what_it_said_last(chats):
    from row_bot.tasks import create_approval_request

    chats.model.replies = {OTHER: [says("The total is 42.")]}
    chats.as_tool_of(HERE)
    chats.linked.send(OTHER, "Add these up.", reply=False)
    settle(chats.platform, OTHER)
    asks_for = chats.linked.start("Order", "Order the part.", propose=True)
    assert [(link["title"], link["state"], link.get("last")) for link in chats.linked.links(HERE)] == [
        ("Order", "proposed", None), (OTHER, "done", "The total is 42.")]
    assert asks_for["proposed"]

    create_approval_request("run", "", "conversation", "It runs npm install.", resume_kind="conversation",
                            source_thread_id=OTHER, approval_payload_json={"interrupt": [
                                {"tool": "run_command", "question": "Run “npm install”?", "description": "Runs it."}]})
    [other] = [link for link in chats.linked.links(HERE) if link["title"] == OTHER]
    assert (other["state"], other["waits_on"]) == ("waiting", "Run “npm install”?")


def test_a_chat_and_the_ones_it_started_may_message_each_other_longer_before_the_person_is_asked(chats, monkeypatch):
    from row_bot.tools import approval_gate

    asked: list[str] = []
    monkeypatch.setattr(approval_gate, "person_approval",
                        lambda payload, **_: asked.append(payload["description"]) or (True, ""))
    chats.model.replies = {OTHER: [says("Noted.")] * 4}
    linked = chats.linked
    linked._insert(source_id=HERE, target_id=OTHER, kind="started", status="working", title="Other")
    came = linked._insert(source_id=OTHER, target_id=HERE, kind="reply", status="done", message="Part 1.",
                          hops=linked.MAX_OWN_HOPS - 1, generation_id="turn")
    chats.as_tool_of(HERE)

    linked.send(OTHER, "One more.", reply=False)
    assert asked == []
    linked._update(came["id"], hops=linked.MAX_OWN_HOPS)
    linked.send(OTHER, "And another.", reply=False)
    linked.send(OTHER, "And the last.", reply=False)
    assert len(asked) == 1 and "40 times" in asked[0], "their yes holds for the rest of the turn"
    settle(chats.platform, OTHER)


def test_a_started_chat_works_in_the_same_code_folder_or_in_its_own_copy(chats, tmp_path, tmp_path_factory, monkeypatch):
    from row_bot.conversation_resources import bind, list_bindings
    from row_bot.developer import storage
    from row_bot.developer.storage import add_or_update_local_workspace, get_workspace
    from row_bot.thread_cleanup import delete_thread
    from row_bot.tools import approval_gate
    from row_bot.tools.linked_conversations_tool import _start

    level, cards, answer = "block", [], [False]
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: level)
    monkeypatch.setattr(approval_gate, "_interrupt", lambda card: cards.append(card) or answer[0])
    monkeypatch.setattr(storage, "DEVELOPER_DIR", tmp_path / "developer")
    monkeypatch.setattr(storage, "WORKSPACES_PATH", tmp_path / "developer" / "workspaces.json")
    folder = tmp_path_factory.mktemp("s") / "site"  # Short: Git limits a worktree's path on Windows.
    folder.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "a@example.com"], ["config", "user.name", "A"],
                 ["commit", "-q", "--allow-empty", "-m", "Start"]):
        git(folder, *args)
    (folder / "index.html").write_text("Hello", encoding="utf-8")
    workspace = add_or_update_local_workspace(str(folder))
    bind(HERE, "workspace", workspace.id, role="primary", expected_revision=list_bindings(HERE).revision)
    chats.model.replies = {"Menu": [says("Done.")], "Footer": [says("Done.")]}
    chats.as_tool_of(HERE)

    # A copy makes a folder and a branch: refused on Block, and one card on Ask before anything starts.
    refused = _start("Header", "Write the header.", report=False, own_copy=True)
    assert refused.startswith("BLOCKED: ") and "is on Block" in refused and not cards
    level = "approve"
    chats.linked._STARTS["turn"] = chats.linked.MAX_STARTS_PER_TURN
    assert "A turn starts at most" in _start("Header", "Write the header.", report=False, own_copy=True) and not cards
    chats.linked._STARTS.clear()
    assert "nothing was started" in _start("Header", "Write the header.", report=False, own_copy=True)
    [card] = cards
    assert card["question"] == "Start “Header” in its own copy of site?"
    assert str(folder.parent / ".row-bot-worktrees") in card["description"]
    assert not (folder.parent / ".row-bot-worktrees").exists() and not chats.linked.links(HERE)
    answer[0] = True

    with monkeypatch.context() as without_git:
        without_git.setenv("PATH", str(tmp_path))
        refused = _start("Header", "Write the header.", report=False, own_copy=True)
    assert "Git isn't installed on this computer." in refused

    cards.clear()
    same = chats.linked.start("Menu", "Write the menu.", report=False)["conversation_id"]
    assert not cards, "a chat in the same folder makes nothing there"
    started = json.loads(_start("Footer", "Write the footer.", report=False, own_copy=True))
    own = started["conversation_id"]
    settle(chats.platform, same, own)
    assert len(cards) == 1

    [shared], [copied] = list_bindings(same).bindings, list_bindings(own).bindings
    assert shared.resource_id == workspace.id
    copy = get_workspace(copied.resource_id)
    assert copy.path != workspace.path and (Path(copy.path) / "index.html").is_file()
    branch = git(copy.path, "branch", "--show-current")
    assert branch and started["own_copy"] == {"folder": copy.path, "branch": branch}

    # Deleting the chat never takes work with it: its folder stays while something in it isn't committed.
    deleted = delete_thread(own)
    assert deleted.retained_worktree_path == copy.path and (Path(copy.path) / "index.html").is_file()
    assert deleted.warnings == ("A Developer worktree with changes was kept.",)
