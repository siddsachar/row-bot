"""Goals keep working on the client-platform path (B148, decision 16).

Real admission, checkpoint, goal and approval owners; the model and the goal
verifier are scripted, so nothing calls a provider. Each scripted verdict is what
the model reported with ``goal_update`` during that turn; the verifier judges only
a turn that said the goal is done (5.6 K2).
"""
from __future__ import annotations

import sqlite3
import threading

from langchain_core.messages import AIMessage
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, StreamBarrier, fixture_id

pytestmark = pytest.mark.subsystem

CONVERSATION = "conversation-a"


def completed(label: str, *before):
    native_id = fixture_id(label + ":assistant")
    return (*before, CheckpointCommit((AIMessage(content=label, id=native_id),), native_id), ("done", label))


class Recording(ScriptedAgentStream):
    """Keeps the prompt each turn received."""

    def __init__(self, *scripts) -> None:
        super().__init__(*scripts)
        self.prompts: list[str] = []

    def stream(self, text, enabled_tools, config, *, stop_event=None):
        self.prompts.append(text)
        yield from super().stream(text, enabled_tools, config, stop_event=stop_event)


@pytest.fixture
def goal_setup(platform, monkeypatch):  # noqa: F811
    from row_bot import goals, threads
    from row_bot.application import conversation_followups

    with sqlite3.connect(threads.DB_PATH) as connection:
        connection.execute("UPDATE thread_meta SET model_override='fixture/model' WHERE thread_id=?",
                           (CONVERSATION,))
    verdicts: list[dict] = []
    judged: list[dict] = []
    monkeypatch.setattr(goals, "_invoke_goal_verifier",
                        lambda goal, context: judged.pop(0) if judged else
                        {"verdict": "continue", "reason": "More to do."})
    turn_ends, reported = goals.after_turn, set()

    def after_turn(*, thread_id, turn_id, pending_approval=False, **kwargs):
        goal = goals.get_current_goal(thread_id)
        if verdicts and not pending_approval and turn_id not in reported and goal and goal["status"] == "active":
            reported.add(turn_id)
            report(goals, thread_id, verdicts.pop(0), len(reported), judged)
        return turn_ends(thread_id=thread_id, turn_id=turn_id, pending_approval=pending_approval, **kwargs)

    monkeypatch.setattr(goals, "after_turn", after_turn)
    for key in list(conversation_followups._PENDING):
        conversation_followups._PENDING.pop(key, None)
    return platform, verdicts


def report(goals, thread_id: str, verdict: dict, step: int, judged: list[dict]) -> None:
    """What the scripted model said with goal_update in its turn: done (the verifier then judges), blocked,
    a step forward, or nothing new."""
    said = str(verdict.get("progress") or verdict.get("verdict") or "")
    reason = str(verdict.get("reason") or "")
    if said in {"done", "complete"}:
        judged.append(verdict)
        goals.update_goal_progress(thread_id=thread_id, status="completed", progress=reason)
    elif said == "blocked":
        goals.update_goal_progress(thread_id=thread_id, status="blocked", blockers=[reason], progress=reason)
    elif said != "no_progress":
        goals.update_goal_progress(thread_id=thread_id, progress=f"{reason} (step {step})")


def start(platform, fake):  # noqa: F811
    from row_bot import goals
    from row_bot.application import conversation_followups

    platform.stream_factory = fake.stream
    platform.resume_factory = fake.resume
    goal = goals.start_goal(CONVERSATION, "Write three synthetic notes")
    conversation_followups.after_goal_change(platform, CONVERSATION, "start", goal)
    return goal


def wait_idle(platform, fake, calls: int) -> None:  # noqa: F811
    from row_bot.application.client_platform import _COMMAND_LOCK
    for _ in range(200):
        with _COMMAND_LOCK:
            if len(fake.calls) >= calls and not platform.registry.active(CONVERSATION):
                return
        threading.Event().wait(0.05)
    raise AssertionError(f"expected {calls} turns, saw {len(fake.calls)}")


@pytest.mark.slow
def test_a_goal_keeps_going_past_many_turns_until_it_is_done(goal_setup):
    """5.6 K1: no turn or time limit. It works at once, goes on turn after turn and stops when done."""
    from row_bot import goals
    platform, verdicts = goal_setup
    verdicts.extend([{"progress": "progress", "reason": "One more note."}] * 11
                    + [{"progress": "done", "reason": "All notes are written."}])
    fake = Recording(*(completed(f"step {index}") for index in range(14)))
    goal = start(platform, fake)
    wait_idle(platform, fake, 12)
    latest = goals.get_goal(goal["id"])
    assert len(fake.calls) == 12, "nothing runs after it is done"
    assert fake.prompts[0].startswith("[Goal mode started]")
    assert all(prompt.startswith("[Goal continuation]") for prompt in fake.prompts[1:])
    assert not any("Turn budget" in prompt for prompt in fake.prompts)
    assert (latest["status"], latest["turns_used"], latest["last_reason"]) == (
        "completed", 12, "All notes are written.")
    notes = [row for row in platform.snapshot(CONVERSATION)["rows"] if row.get("note") == "continuation"]
    assert [row["blocks"][0]["text"] for row in notes] == [f"Keep going · turn {turn}" for turn in range(2, 13)]
    assert all("Goal mode" not in str(row) for row in notes), "the prompt never shows in the transcript"


def test_a_goal_that_stops_making_progress_pauses_with_the_reason(goal_setup):
    """B244, 5.6 K2: three steps in a row that record nothing new hand the goal back in one line."""
    from row_bot import goals
    platform, verdicts = goal_setup
    verdicts.extend([{"progress": "no_progress", "reason": "Searched the same folder again."}] * 3)
    fake = Recording(*(completed(f"step {index}") for index in range(5)))
    goal = start(platform, fake)
    wait_idle(platform, fake, 3)
    latest = goals.get_goal(goal["id"])
    assert len(fake.calls) == 3, "nothing runs after the goal stalls"
    assert latest["status"] == "paused"
    assert latest["last_reason"] == (
        "Stuck: no progress in the last 3 steps. Tell me what to try, or press Keep going.")


def test_a_usage_limit_waits_for_the_reset_and_then_continues(goal_setup, monkeypatch):
    """B244: a provider limit that says when it resets makes the goal wait, then go on."""
    from row_bot import goals
    from row_bot.application import conversation_followups
    platform, verdicts = goal_setup
    waits: list[tuple[float, object]] = []
    monkeypatch.setattr(conversation_followups, "_schedule", lambda delay, run: waits.append((delay, run)))
    verdicts.append({"verdict": "complete", "reason": "Notes written."})
    limited = ("error", "⚠️ Rate limit reached — please wait a moment and try again. "
                        "The provider says: try again in 1m30s.")
    fake = Recording((limited,), completed("after the reset"))
    goal = start(platform, fake)
    wait_idle(platform, fake, 1)
    waiting = goals.get_goal(goal["id"])
    assert waiting["status"] == "active"
    assert waiting["last_reason"] == "The provider's usage limit was reached. Continuing in about 2 minutes."
    assert [delay for delay, _run in waits] == [90.0]

    waits[0][1]()  # The fake clock reaches the reset time.
    wait_idle(platform, fake, 2)
    assert goals.get_goal(goal["id"])["status"] == "completed"
    assert fake.prompts[1].startswith("[Goal continuation]")


def test_a_usage_limit_without_a_reset_time_pauses_and_says_so(goal_setup, monkeypatch):
    from row_bot import goals
    from row_bot.application import conversation_followups
    platform, _ = goal_setup
    waits: list[float] = []
    monkeypatch.setattr(conversation_followups, "_schedule", lambda delay, run: waits.append(delay))
    limited = ("error", "⚠️ API error: Claude subscription rate/usage limit reached: {\"type\": \"error\"}")
    fake = Recording((limited,), completed("never runs"))
    goal = start(platform, fake)
    wait_idle(platform, fake, 1)
    latest = goals.get_goal(goal["id"])
    assert (latest["status"], latest["last_reason"]) == (
        "paused", "The provider's rate or usage limit stopped it. Press Keep going once the limit resets.")
    assert waits == [] and len(fake.calls) == 1


def test_the_goal_counts_the_tokens_its_turns_used(goal_setup):
    """B244: the card shows the tokens the goal used, turn after turn."""
    from row_bot import goals
    platform, verdicts = goal_setup
    verdicts.extend([{"verdict": "continue", "reason": "One more step."},
                     {"verdict": "complete", "reason": "Both steps are done."}])

    def with_usage(label: str, tokens: int):
        native_id = fixture_id(label + ":assistant")
        message = AIMessage(content=label, id=native_id, usage_metadata={
            "input_tokens": tokens - 100, "output_tokens": 100, "total_tokens": tokens})
        return (CheckpointCommit((message,), native_id), ("done", label))

    fake = Recording(with_usage("step 0", 1200), with_usage("step 1", 800))
    goal = start(platform, fake)
    wait_idle(platform, fake, 2)
    assert goals.get_goal(goal["id"])["tokens_used"] == 2000


def test_goal_ends_when_the_verifier_says_it_is_done(goal_setup):
    from row_bot import goals
    platform, verdicts = goal_setup
    verdicts.extend([{"verdict": "continue", "reason": "Two notes left."},
                     {"verdict": "complete", "reason": "All three notes are written."}])
    fake = Recording(*(completed(f"step {index}") for index in range(5)))
    goal = start(platform, fake)
    wait_idle(platform, fake, 2)
    latest = goals.get_goal(goal["id"])
    assert len(fake.calls) == 2
    assert latest["status"] == "completed"
    assert latest["last_reason"] == "All three notes are written."


def test_an_approval_pauses_the_goal_until_it_is_decided(goal_setup):
    from row_bot import goals
    platform, verdicts = goal_setup
    verdicts.extend([{"verdict": "continue", "reason": "One more step."},
                     {"verdict": "complete", "reason": "Every step is done."}])
    fake = Recording(
        (("interrupt", {"__interrupt_id": "goal-approval", "tool": "fixture_tool",
                         "description": "Synthetic approval", "args": {}}),),
        completed("approved step"),
        completed("third step"),
    )
    goal = start(platform, fake)
    wait_idle(platform, fake, 1)
    assert not platform.registry.active(CONVERSATION)
    waiting = goals.get_goal(goal["id"])
    assert waiting["status"] == "waiting_approval"
    assert len(fake.calls) == 1, "nothing continues while an approval waits"
    from row_bot.tasks import _get_conn
    with _get_conn() as conn:
        approval_id = conn.execute("SELECT id FROM approval_requests WHERE source_thread_id=? AND status='pending'",
                                   (CONVERSATION,)).fetchone()[0]
    platform.execute(owner_id="owner", idempotency_key="goal-approve", target=approval_id,
                     command=command("approval.resolve", "goal-approve", {"decision": "approve"}))
    wait_idle(platform, fake, 3)
    latest = goals.get_goal(goal["id"])
    assert fake.calls[1]["kind"] == "resume" and fake.calls[1]["approved"] is True
    assert latest["turns_used"] == 3
    assert latest["status"] == "completed"


def test_a_denied_approval_stops_the_goal(goal_setup):
    from row_bot import goals
    platform, _ = goal_setup
    fake = Recording(
        (("interrupt", {"__interrupt_id": "goal-deny", "tool": "fixture_tool",
                         "description": "Synthetic approval", "args": {}}),),
        completed("denied step"),
        completed("never runs"),
    )
    goal = start(platform, fake)
    wait_idle(platform, fake, 1)
    from row_bot.tasks import _get_conn
    with _get_conn() as conn:
        approval_id = conn.execute("SELECT id FROM approval_requests WHERE source_thread_id=? AND status='pending'",
                                   (CONVERSATION,)).fetchone()[0]
    platform.execute(owner_id="owner", idempotency_key="goal-deny", target=approval_id,
                     command=command("approval.resolve", "goal-deny", {"decision": "deny"}))
    wait_idle(platform, fake, 2)
    latest = goals.get_goal(goal["id"])
    assert len(fake.calls) == 2
    assert latest["status"] == "blocked"
    assert latest["last_reason"] == "You denied the approval it needed."


def test_stop_ends_the_goal_loop(goal_setup):
    from row_bot import goals
    platform, _ = goal_setup
    barrier = StreamBarrier(release_on_cancel=True)
    fake = Recording((("token", "Working on it"), barrier), completed("never runs"))
    goal = start(platform, fake)
    assert barrier.entered.wait(10)
    platform.execute(owner_id="owner", idempotency_key="goal-stop", target=CONVERSATION,
                     command=command("conversation.stop", "goal-stop", {}))
    wait_idle(platform, fake, 1)
    latest = goals.get_goal(goal["id"])
    assert len(fake.calls) == 1
    assert latest["status"] == "paused"
    assert latest["last_reason"] == "You stopped the reply."


def test_stop_on_a_resting_run_ends_the_waits_it_set_and_nothing_wakes_the_chat(goal_setup):
    """5.6 K2: Stop while the run rests ends it and the wait it set; a reminder set before the run and a watch
    beside it stay."""
    import time
    from datetime import datetime, timedelta

    from row_bot import goals, waits
    platform, _ = goal_setup
    reminder = waits.create(CONVERSATION, "time", "Call the bank", spec={}, at=datetime.now() + timedelta(hours=3),
                            now=time.time() - 60)
    goal = goals.start_goal(CONVERSATION, "Merge PR 590 once CI is green")
    ci = waits.create(CONVERSATION, "time", "CI on PR 590 is green", spec={}, at=datetime.now() + timedelta(hours=1))
    watch = waits.create(CONVERSATION, "watch", "the release page", spec={"mode": "page", "url": "https://example.test/r"},
                         every_minutes=30)

    platform.execute(owner_id="owner", idempotency_key="rest-stop", target=CONVERSATION,
                     command=command("conversation.stop", "rest-stop", {}))

    assert goals.get_goal(goal["id"])["status"] == "paused"
    assert waits.get(ci["id"])["status"] == "stopped"
    assert {wait["id"] for wait in waits.waiting(CONVERSATION)} == {reminder["id"], watch["id"]}


def test_pause_keeps_the_running_turn_and_starts_nothing_after_it(goal_setup):
    from row_bot import goals
    from row_bot.application import conversation_followups
    platform, _ = goal_setup
    barrier = StreamBarrier()
    fake = Recording(completed("current step", barrier), completed("never runs"))
    goal = start(platform, fake)
    assert barrier.entered.wait(10)
    paused = goals.set_goal_status(goal["id"], "paused", reason="Paused by user.", verdict="paused")
    conversation_followups.after_goal_change(platform, CONVERSATION, "pause", paused)
    barrier.release.set()
    wait_idle(platform, fake, 1)
    assert len(fake.calls) == 1
    assert goals.get_goal(goal["id"])["status"] == "paused"


def test_keep_going_carries_on_after_a_normal_launch_and_says_so(goal_setup, monkeypatch):
    """5.6 K3: after any restart, a normal launch included, a run goes on from its last saved step, with one
    line in the chat (tests/subsystem/agents/test_goal_pause_rules.py covers what stays put)."""
    from row_bot import goals, tasks
    from row_bot.application import conversation_followups, startup_state
    platform, verdicts = goal_setup
    monkeypatch.setattr(startup_state, "last_exit_was_app_initiated", lambda: False)
    goal = goals.start_goal(CONVERSATION, "Survive a restart")
    goals.update_goal_progress(goal_id=goal["id"], progress="Two of three notes written.")
    channel_goal = goals.start_goal("channel-thread", "Answer on the channel")
    tasks.record_thread_channel_ref("channel-thread", channel="sms", target="fixture-chat")
    verdicts.append({"verdict": "complete", "reason": "All three notes are written."})
    fake = Recording(completed("third note"))
    platform.stream_factory = fake.stream
    platform.resume_factory = fake.resume

    # A new process: nothing is pending in memory, then start-up runs.
    conversation_followups._PENDING.clear()
    goals.settle_interrupted_goals()
    assert conversation_followups.continue_goals_after_restart(platform) == 1
    wait_idle(platform, fake, 1)

    assert fake.prompts[0].startswith("[Goal continuation]")
    assert "Two of three notes written." in fake.prompts[0]
    notes = [row for row in platform.snapshot(CONVERSATION)["rows"] if row.get("note") == "continuation"]
    assert [row["blocks"][0]["text"] for row in notes] == ["Carried on after Row-Bot restarted"]
    assert goals.get_goal(goal["id"])["status"] == "completed"
    # The channel's own runtime continues channel goals; here they pause.
    channel = goals.get_goal(channel_goal["id"])
    assert (channel["status"], channel["last_reason"]) == ("paused", "Row-Bot restarted. Resume to continue.")


def test_the_agent_graph_input_keeps_the_follow_up_note(goal_setup):
    """The real graph re-adds the admitted input by id; the follow-up note must
    ride on it or the transcript shows the note as the person's bubble."""
    from row_bot import goals
    from row_bot.agent import _new_agent_graph_input
    from row_bot.application import conversation_followups
    platform, verdicts = goal_setup
    verdicts.append({"verdict": "complete", "reason": "The note is written."})
    fake = Recording(completed("step 0"))
    graph_inputs = []

    def provider(text, tools, config, **kwargs):
        graph_inputs.append(_new_agent_graph_input(text, config)[1])
        yield from fake.stream(text, tools, config, **kwargs)

    platform.stream_factory = provider
    platform.resume_factory = fake.resume
    goal = goals.start_goal(CONVERSATION, "Write one synthetic note")
    conversation_followups.after_goal_change(platform, CONVERSATION, "start", goal)
    wait_idle(platform, fake, 1)
    human = graph_inputs[0]["messages"][0]
    assert human.content.startswith("[Goal mode started]")
    assert human.additional_kwargs["platform_note"] == "keep_going"
    assert human.additional_kwargs["platform_public_content"] == "Write one synthetic note"


def test_the_turn_that_finishes_a_goal_counts(goal_setup):
    """The model can mark the goal done with its goal tool during a turn; that
    turn still counts ("Done · turn 1", not "turn 0"), while a later chat
    turn after the goal ended does not."""
    from row_bot import goals
    platform, _ = goal_setup

    class FinishesGoal(Recording):
        def stream(self, text, enabled_tools, config, *, stop_event=None):
            if len(self.prompts) == 0:
                current = goals.get_current_goal(CONVERSATION)
                goals.set_goal_status(current["id"], "completed", reason="All three notes are written.",
                                      verdict="complete")
            yield from super().stream(text, enabled_tools, config, stop_event=stop_event)

    fake = FinishesGoal(completed("step 0"), completed("chat after"))
    goal = start(platform, fake)
    wait_idle(platform, fake, 1)
    latest = goals.get_goal(goal["id"])
    assert latest["status"] == "completed"
    assert latest["turns_used"] == 1, "the turn that finished the goal counts"
    assert latest["last_reason"] == "All three notes are written."
    platform.execute(owner_id="fixture", idempotency_key="chat-after", target=CONVERSATION,
                     command=command("conversation.submit", "chat-after", {
                         "text": "Thanks", "submission_id": "chat-after",
                         "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"}}))
    wait_idle(platform, fake, 2)
    assert goals.get_goal(goal["id"])["turns_used"] == 1, "a chat turn after the goal ended is not counted"


def answer(platform, text: str, label: str) -> None:  # noqa: F811
    platform.execute(owner_id="fixture", idempotency_key=label, target=CONVERSATION,
                     command=command("conversation.submit", label, {
                         "text": text, "submission_id": label,
                         "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"}}))


def test_answering_the_goals_question_resumes_it_and_the_verifier_judges_the_answer(goal_setup):
    """B318: the person's message is the answer; the goal needs no Resume click."""
    from row_bot import goals
    platform, verdicts = goal_setup
    verdicts.extend([{"progress": "blocked", "reason": "Needs the launch date."},
                     {"progress": "done", "reason": "The X post uses 18 October."}])
    fake = Recording(completed("Which launch date?"), completed("Here is the post for 18 October."))
    goal = start(platform, fake)
    wait_idle(platform, fake, 1)
    assert goals.get_goal(goal["id"])["status"] == "blocked"

    answer(platform, "Launch is 18 October.", "goal-answer")
    wait_idle(platform, fake, 2)

    latest = goals.get_goal(goal["id"])
    assert (latest["status"], latest["last_reason"]) == ("completed", "The X post uses 18 October.")


def test_a_paused_goal_stays_paused_when_the_person_chats(goal_setup):
    from row_bot import goals
    platform, verdicts = goal_setup
    verdicts.extend([{"progress": "no_progress", "reason": "Nothing new."}] * 3)
    fake = Recording(completed("step 0"), completed("step 1"), completed("step 2"), completed("chat"))
    goal = start(platform, fake)
    wait_idle(platform, fake, 3)
    assert goals.get_goal(goal["id"])["status"] == "paused"
    answer(platform, "What did you do so far?", "goal-chat")
    wait_idle(platform, fake, 4)
    assert goals.get_goal(goal["id"])["status"] == "paused"


def test_a_goal_waiting_on_the_person_starts_no_hand_off_until_they_answer(goal_setup):
    """B316: no "Continuing in <design>" turn runs while the goal reads Needs you."""
    from row_bot import goals
    from row_bot.application import conversation_followups
    platform, verdicts = goal_setup
    verdicts.extend([{"progress": "blocked", "reason": "Needs the launch date."},
                     {"progress": "progress", "reason": "Has the date."},
                     {"progress": "done", "reason": "Page and post are ready."}])
    hand_off = conversation_followups.Followup("resource", "Build the landing page now.",
                                               "Continuing in Launch page")

    class SetsUpADesign(Recording):
        def stream(self, text, enabled_tools, config, *, stop_event=None):
            if not self.prompts:
                conversation_followups.schedule(CONVERSATION, hand_off)
            yield from super().stream(text, enabled_tools, config, stop_event=stop_event)

    fake = SetsUpADesign(completed("Which launch date?"), completed("Noted."), completed("Page built."))
    goal = start(platform, fake)
    wait_idle(platform, fake, 1)
    threading.Event().wait(0.3)
    assert len(fake.calls) == 1 and goals.get_goal(goal["id"])["status"] == "blocked"
    assert conversation_followups.pending(CONVERSATION) == hand_off

    answer(platform, "Launch is 18 October.", "goal-answer-design")
    wait_idle(platform, fake, 3)

    assert fake.prompts[2] == "Build the landing page now."
    assert goals.get_goal(goal["id"])["status"] == "completed"


def test_a_goal_started_in_an_empty_conversation_names_it(goal_setup):
    """B319: the sidebar, header and Home kept "New conversation" for a goal's conversation."""
    platform, verdicts = goal_setup
    verdicts.append({"verdict": "complete", "reason": "The note is written."})
    fake = Recording(completed("step 0"))
    start(platform, fake)
    wait_idle(platform, fake, 1)

    assert platform.get_conversation(CONVERSATION)["title"].startswith("Write three synthetic notes")


def test_a_reply_the_provider_cut_off_is_tried_again_once_then_pauses_with_the_reason(goal_setup, monkeypatch):
    """B324: the provider ended a long reply part-way; the goal read "The reply didn't finish" and stopped."""
    from row_bot import goals
    from row_bot.agent import PROVIDER_CUT_MESSAGE
    from row_bot.application import conversation_followups
    platform, _ = goal_setup
    monkeypatch.setattr(conversation_followups, "_RETRIED_AFTER_CUT", set())
    waits: list[tuple[float, object]] = []
    monkeypatch.setattr(conversation_followups, "_schedule", lambda delay, run: waits.append((delay, run)))
    cut = ("error", PROVIDER_CUT_MESSAGE)
    fake = Recording((cut,), (cut,), completed("never runs"))
    goal = start(platform, fake)
    wait_idle(platform, fake, 1)
    retrying = goals.get_goal(goal["id"])
    assert (retrying["status"], retrying["last_reason"]) == (
        "active", "The provider ended the reply before it finished. Trying the step again.")

    waits[0][1]()
    wait_idle(platform, fake, 2)

    latest = goals.get_goal(goal["id"])
    assert latest["status"] == "paused"
    assert latest["last_reason"].startswith("The provider ended the reply before it finished, twice")
    assert len(fake.calls) == 2 and len(waits) == 1


def test_a_tool_call_being_written_shows_as_writing_activity(goal_setup):
    """B324: the live line names the tool call that is still being written."""
    platform, _ = goal_setup
    after = platform.projection.events_since(CONVERSATION, "0")["events"]
    fake = Recording(completed("page built", ("tool_writing", {"name": "designer_update_page", "bytes": 12288})))
    platform.stream_factory = fake.stream
    platform.resume_factory = fake.resume
    answer(platform, "Build the page", "writing-progress")
    wait_idle(platform, fake, 1)

    seen = [event["payload"] for event in platform.projection.events_since(CONVERSATION, "0")["events"]
            if event["type"] == "generation.activity" and event not in after]
    writing = [payload for payload in seen if payload["state"] == "writing"]
    assert writing and writing[0]["bytes"] == 12288 and "update" in writing[0]["tool"].lower()


def test_a_goal_waiting_on_the_person_marks_its_conversation_as_needing_them(goal_setup):
    """B315: Home's Needs you listed only "Finish setup" while a goal waited for the launch date."""
    platform, verdicts = goal_setup
    verdicts.append({"progress": "blocked", "reason": "Needs the launch date."})
    fake = Recording(completed("Which launch date?"))
    start(platform, fake)
    wait_idle(platform, fake, 1)

    view = platform.get_conversation(CONVERSATION)
    listed = next(item for item in platform.list_conversations()["items"] if item["id"] == CONVERSATION)
    assert (view["activity_state"], view["activity_phase"]) == ("attention", "goal_needs_you")
    assert (listed["activity_state"], listed["activity_phase"]) == ("attention", "goal_needs_you")
    assert listed["keep_going"]["status"] == "blocked"


def test_the_chat_list_shows_each_keep_going_run_until_it_ends(goal_setup, monkeypatch):
    """5.6 K4: the project board and the phone read a chat's run from the list: going, resting on a wait (a
    watch doesn't rest it), its tokens and when it started; none once it is stopped."""
    from datetime import datetime, timedelta

    from row_bot import goals, waits
    platform, _ = goal_setup
    goal = goals.start_goal(CONVERSATION, "Ship when CI is green")
    goals.record_goal_tokens(str(goal["id"]), 1200, "m1")

    def row():
        return next(item for item in platform.list_conversations()["items"] if item["id"] == CONVERSATION)

    going = row()["keep_going"]
    assert (going["status"], going["resting"], going["tokens_used"]) == ("active", False, 1200)
    assert going["started_at"].endswith(("Z", "+00:00"))
    waits.create(CONVERSATION, "watch", "the photos page", spec={"mode": "page", "url": "https://example.test/p"},
                 every_minutes=5)
    assert row()["keep_going"]["resting"] is False
    waits.create(CONVERSATION, "time", "CI on PR 590 is green", spec={}, at=datetime.now() + timedelta(hours=1))
    assert row()["keep_going"]["resting"] is True
    assert platform.get_conversation(CONVERSATION)["keep_going"]["resting"] is True
    goals.clear_goal(CONVERSATION)
    assert row()["keep_going"] is None
    # The next run shows, though the clock went back since the last one.
    monkeypatch.setattr(goals, "_now", lambda: "2020-01-01T01:10:00")
    goals.start_goal(CONVERSATION, "Write the release notes")
    assert row()["keep_going"]["status"] == "active"


def test_a_goal_with_a_check_runs_it_after_the_turn_and_fixes_what_it_reported(goal_setup, monkeypatch):
    """B3: the turn that says the goal is done ends, the check runs instead of the verifier, a failure gets a
    turn with its output, and exit 0 completes the goal."""
    from row_bot import goal_checks, goals
    platform, _ = goal_setup
    monkeypatch.setattr(goals, "_invoke_goal_verifier",
                        lambda *_: pytest.fail("the check decides; no verifier runs"))
    runs = [goal_checks.CheckRun(1, "FAIL test_links: docs/index.md"), goal_checks.CheckRun(0, "ok")]
    monkeypatch.setattr(goal_checks, "execute_check", lambda *_args, **_kwargs: runs.pop(0))

    class ClaimsDone(Recording):
        def stream(self, text, enabled_tools, config, *, stop_event=None):
            goals.update_goal_progress(thread_id=CONVERSATION, status="completed", progress="Links fixed.")
            yield from super().stream(text, enabled_tools, config, stop_event=stop_event)

    fake = ClaimsDone(completed("step 0"), completed("step 1"), completed("never"))
    platform.stream_factory = fake.stream
    platform.resume_factory = fake.resume
    goal = goals.start_goal(CONVERSATION, "Fix the docs links",
                            check=goal_checks.review_check(CONVERSATION, "npm test"))
    from row_bot.application import conversation_followups
    conversation_followups.after_goal_change(platform, CONVERSATION, "start", goal)
    for _ in range(200):
        if goals.get_goal(goal["id"])["status"] == "completed":
            break
        threading.Event().wait(0.05)
    wait_idle(platform, fake, 2)
    latest = goals.get_goal(goal["id"])
    assert (latest["status"], latest["check_state"], latest["turns_used"]) == ("completed", "passed", 2)
    assert len(fake.calls) == 2, "no turn after the check passed"
    assert fake.prompts[1].startswith("[Goal check failed]")
    assert "FAIL test_links" in fake.prompts[1]
