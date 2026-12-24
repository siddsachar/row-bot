"""An agent ends after Row-Bot's reply, or the person writes while it works: the open chat shows the answer.

Both answers are written by the waiting turn when it wakes, outside the turn the chat follows. Real graph,
checkpoints, projection and turns; the model is scripted.
"""
from __future__ import annotations

import threading
import time

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = pytest.mark.subsystem
CHAT = "conversation-a"
# A late answer is a whole agent turn on a thread of its own. Unloaded it shows within 2 s; in a full xdist run of
# the pull request tier (about 24 workers) the cold first one took over 10 s, so the wait is bounded well above.
WAIT = 30.0


@pytest.fixture
def chat(platform, monkeypatch):  # noqa: F811
    """conversation-a after Row-Bot asked a helper to look for music and replied; the helper is still at work."""
    from row_bot import agent, agent_orchestrator as orchestrator, agent_runs, threads
    from row_bot.application import client_platform

    monkeypatch.setattr(client_platform, "client_platform_service", platform)

    helpers: list[str] = []

    @tool
    def start_helper(config: RunnableConfig, quick: bool = False) -> str:
        """Start one helper; a quick one nobody waits for is done at once."""
        helper = f"helper-{len(helpers) + 1}"
        helpers.append(helper)
        group = orchestrator.create_or_get_orchestration(
            parent_thread_id=CHAT, parent_generation_id=config["configurable"]["generation_id"],
            root_objective="Finish the film.", model_ref="fixture/model", approval_mode="block",
            runtime_surface="normal_chat", orchestration_version=2)
        agent_runs.create_agent_run(run_id=helper, status="running", parent_thread_id=CHAT,
                                    thread_id=f"{helper}-thread", prompt="Find the music", model_override="fixture/model")
        orchestrator.register_member(group["id"], helper, required=not quick)
        if quick:
            agent_runs.finish_agent_run(helper, "completed", summary="Found the music.")
        return "Started."

    model = ScriptedModel(responses=[asks(call("start_helper", "c1")), says("I asked Music to look."),
                                     says("First late answer."), says("Second late answer.")], seen=[])
    AgentTurns(monkeypatch, model, [start_helper], thread_id=CHAT)
    threads._set_thread_model_override(CHAT, "fixture/model")
    platform.stream_factory, platform.resume_factory = agent.stream_agent, agent.resume_stream_agent

    class Chat:
        def send(self, text: str, key: str, files: list[str] = []) -> None:
            revision = str(threads.get_thread_composer_context(CHAT)["client_revision"])
            platform.execute(owner_id="owner", idempotency_key=key, target=CHAT,
                             command=command("conversation.submit", key, {
                                 "text": text, "attachment_refs": files,
                                 "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}}, revision))
            for handle in platform.registry.active(CHAT):
                assert handle.producer_done.wait(WAIT)

        def helper_ends(self) -> None:
            agent_runs.finish_agent_run(helpers[-1], "completed", summary="Found the music.")

        def shown(self) -> list[tuple[str, str]]:
            """What a page that is already open holds: nothing here reads the saved chat again."""
            return [(row["role"], "".join(str(block.get("text") or "") for block in row["blocks"]))
                    for row in platform.projection.snapshot(CHAT)["rows"] if row["role"] != "tool"]

        def shows(self, text: str) -> bool:
            until = time.monotonic() + WAIT
            while time.monotonic() < until:
                if ("assistant", text) in self.shown():
                    return True
                time.sleep(0.02)
            return False

        def last_turn(self) -> str:
            from row_bot.runtime import admissions

            with admissions.transaction() as conn:
                return conn.execute("SELECT state, terminal_status FROM generation_passes WHERE conversation_id = ? "
                                    "ORDER BY rowid DESC LIMIT 1", (CHAT,)).fetchone()["terminal_status"]

    chat = Chat()
    chat.model, chat.platform = model, platform
    chat.send("Finish the film", "first")
    assert chat.shows("I asked Music to look.")
    yield chat
    # Stop what is still at work, as the person's Stop does, so no helper or late turn runs into the next test (a
    # helper some tests never end kept its group waiting out the whole bound).
    orchestrator.stop_thread_work(CHAT)
    for group in orchestrator.list_orchestrations(parent_thread_id=CHAT):
        orchestrator.wait_for_parent(group["id"], timeout=WAIT)


def test_an_open_chat_shows_the_answer_that_comes_when_the_agent_ends(chat):
    chat.helper_ends()
    assert chat.shows("First late answer.")


def test_a_message_sent_while_the_agent_works_is_shown_once_and_answered(chat):
    chat.send("Please use a piano", "second")
    assert chat.shows("First late answer.")
    assert chat.last_turn() == "completed"  # Handed to the waiting turn: nothing was interrupted.
    assert [text for role, text in chat.shown() if role == "user"] == ["Finish the film", "Please use a piano"]

    chat.helper_ends()
    assert chat.shows("Second late answer.")
    assert [text for role, text in chat.shown() if role == "user"] == ["Finish the film", "Please use a piano"]


def test_a_follow_up_to_the_agents_joins_the_chat_when_it_is_read(chat, monkeypatch):
    from row_bot import agent_orchestrator as orchestrator, threads

    read, go_on = threading.Event(), threading.Event()
    generate = ScriptedModel._generate

    def slow(self, *args, **kwargs):
        read.set()
        assert go_on.wait(10)
        return generate(self, *args, **kwargs)

    monkeypatch.setattr(ScriptedModel, "_generate", slow)
    chat.platform.execute(owner_id="owner", idempotency_key="follow", target=CHAT, command=command(
        "conversation.steer", "follow", {"text": "Please use a piano", "steering_id": "follow"},
        str(threads.get_thread_composer_context(CHAT)["client_revision"])))
    assert read.wait(10)
    until = time.monotonic() + 10
    while ("user", "Please use a piano") not in chat.shown() and time.monotonic() < until:
        time.sleep(0.02)
    assert chat.shown()[-1] == ("user", "Please use a piano")  # Read, so it's in the chat before the answer is.
    assert [item.state for item in orchestrator.read_parent_steering(CHAT).items] == ["consumed"]
    go_on.set()
    assert chat.shows("First late answer.")
    assert chat.shown()[-2:] == [("user", "Please use a piano"), ("assistant", "First late answer.")]
    assert [text for role, text in chat.shown() if role == "user"] == ["Finish the film", "Please use a piano"]
    assert "Please use a piano" in str(chat.model.seen[-1][-1].content)


def test_a_message_sent_while_the_late_answer_is_written_follows_that_answer(chat, monkeypatch):
    from row_bot.application.attachments import register_attachment

    monkeypatch.setattr("row_bot.file_context.file_budget", lambda *_: 10000)
    notes = register_attachment(CHAT, "notes.txt", b"Under two minutes")["attachment_ref"]
    writing, go_on = threading.Event(), threading.Event()
    while_answering = []
    generate = ScriptedModel._generate

    def slow(self, *args, **kwargs):
        if not writing.is_set():
            writing.set()
            assert go_on.wait(10)
        else:
            while_answering.extend(chat.shown()[3:])
        return generate(self, *args, **kwargs)

    monkeypatch.setattr(ScriptedModel, "_generate", slow)
    chat.send("Please use a piano", "second")
    assert writing.wait(10)
    chat.send("And keep it short", "third", [notes])
    go_on.set()
    assert chat.shows("Second late answer.")
    assert chat.shown()[3:] == [("user", "Please use a piano"), ("assistant", "First late answer."),
                                ("user", "And keep it short"), ("assistant", "Second late answer.")]
    assert while_answering[-1] == ("user", "And keep it short")  # It never leaves the chat meanwhile.
    asked = chat.model.seen[-1][-1].content  # The newest thing the model reads, its file included.
    assert "And keep it short" in asked and "Under two minutes" in asked
    rows = chat.platform.projection.snapshot(CHAT)["rows"]
    assert [block["name"] for row in rows for block in row["blocks"] if block["type"] == "attachment"] == ["notes.txt"]


def test_a_goal_goes_on_after_a_message_handed_to_the_waiting_turn(chat, monkeypatch):
    from row_bot import goals

    monkeypatch.setattr(goals, "_verify_goal", lambda *_args, **_kwargs: pytest.fail("The message is no step of the goal"))
    goal = goals.start_goal(CHAT, "Finish the film")
    chat.send("Please use a piano", "second")
    assert chat.shows("First late answer.")
    assert goals.get_goal(goal["id"])["status"] == "active"


def test_a_goal_set_as_a_late_answer_ends_does_not_count_that_answer(chat, monkeypatch):
    from row_bot import goals

    monkeypatch.setattr(goals, "_verify_goal", lambda *_args, **_kwargs: pytest.fail("The answer is no step of the goal"))
    counted, set_goals, claim = threading.Event(), [], goals._claim_turn

    def the_person_sets_a_goal_first(*args):
        set_goals.append(goals.start_goal(CHAT, "Finish the film"))
        try:
            return claim(*args)
        finally:
            counted.set()

    monkeypatch.setattr(goals, "_claim_turn", the_person_sets_a_goal_first)
    chat.helper_ends()
    assert chat.shows("First late answer.") and counted.wait(10)
    goal = goals.get_goal(set_goals[0]["id"])
    assert (goal["status"], goal["turns_used"]) == ("active", 0)


def _done_after(monkeypatch, goals, steps: int) -> None:
    """The goal's *steps*-th step says it's done (goal_update) and the verifier agrees, which ends its loop
    (5.6 K2: the verifier judges only a step that says it's done)."""
    monkeypatch.setattr(goals, "_verify_goal", lambda goal, **_kwargs: (
        {"verdict": "complete", "reason": "The film is finished."}))
    turn_ends = goals.after_turn

    def after_turn(*, thread_id, turn_id, **kwargs):
        goal = goals.get_current_goal(thread_id)
        if (goal and goal["status"] == "active" and goal["turns_used"] + 1 >= steps
                and not kwargs.get("pending_approval")):
            goals.update_goal_progress(thread_id=thread_id, status="completed", progress="The film is finished.")
        return turn_ends(thread_id=thread_id, turn_id=turn_id, **kwargs)

    monkeypatch.setattr(goals, "after_turn", after_turn)


@pytest.mark.parametrize("quick", [False, True], ids=["ends-after-the-reply", "ends-during-the-turn"])
def test_a_goal_takes_one_step_at_a_time_when_its_helper_ends(chat, monkeypatch, quick):
    """Two things moved the goal on, its turn and its helper's end: every step was asked twice, at once."""
    from row_bot import goals

    chat.helper_ends()
    assert chat.shows("First late answer.")
    _done_after(monkeypatch, goals, 3)
    chat.model.seen.clear()
    late = [] if quick else [says("Step one.")]
    chat.model.responses, chat.model.i = [
        asks(call("start_helper", "c2", quick=quick)), says("Step one." if quick else "Music is looking."), *late,
        says("Step two."), says("Step three."), says("A step too many.")], 0
    goal = goals.start_goal(CHAT, "Finish the film")
    chat.send("Work on the goal", "second")
    if not quick:
        assert goals.get_goal(goal["id"])["turns_used"] == 0  # The answer with the helper's result is the step.
        chat.helper_ends()

    assert chat.shows("Step three.")
    until = time.monotonic() + 10
    while goals.get_goal(goal["id"])["status"] == "active" and time.monotonic() < until:
        time.sleep(0.02)
    done = goals.get_goal(goal["id"])
    assert (done["status"], done["turns_used"]) == ("completed", 3)  # Done at its third step, not before.
    assert [text for role, text in chat.shown() if role == "assistant" and text.startswith(("Step", "A step"))] == [
        "Step one.", "Step two.", "Step three."]
    assert len(chat.model.seen) == (4 if quick else 5)


def test_the_goals_next_step_waits_for_the_helper_of_a_message_that_came_first(chat, monkeypatch):
    """The step that was due ran beside the helper, whose answer then counted as a step of its own."""
    from row_bot import goals
    from row_bot.application.conversation_followups import Followup, schedule

    chat.helper_ends()
    assert chat.shows("First late answer.")
    _done_after(monkeypatch, goals, 2)
    chat.model.seen.clear()
    chat.model.responses, chat.model.i = [
        asks(call("start_helper", "c2")), says("Music is looking."), says("The music is here."),
        says("The next step."), says("A step too many.")], 0
    goal = goals.start_goal(CHAT, "Finish the film")
    schedule(CHAT, Followup(kind="goal", prompt="Take the step that was due", note="Goal", goal_id=goal["id"]))
    chat.send("Find me some music too", "second")
    chat.helper_ends()

    assert chat.shows("The next step.")
    until = time.monotonic() + 10
    while goals.get_goal(goal["id"])["status"] == "active" and time.monotonic() < until:
        time.sleep(0.02)
    done = goals.get_goal(goal["id"])
    assert (done["status"], done["turns_used"]) == ("completed", 2)
    assert "Take the step that was due" not in str(chat.model.seen)
    assert "Found the music." in str(chat.model.seen[2])  # The helper's result is what it read next.
    assert len(chat.model.seen) == 4
