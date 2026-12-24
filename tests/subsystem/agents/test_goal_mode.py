from __future__ import annotations

import json

import pytest

from tests.fixtures.goals import goal_modules, judge, step


def _fresh_goal_modules(tmp_path, reload_for_data_dir):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    _tasks, threads, _profiles, agent_runs, _orchestrator, goals, slash_commands, commands, goal_tool = (
        reload_for_data_dir(
            data_dir,
            "row_bot.tasks",
            "row_bot.threads",
            "row_bot.agent_profiles",
            "row_bot.agent_runs",
            "row_bot.agent_orchestrator",
            "row_bot.goals",
            "row_bot.slash_commands",
            "row_bot.channels.commands",
            "row_bot.tools.goal_tool",
        )
    )
    return threads, agent_runs, goals, slash_commands, commands, goal_tool


def test_goal_slash_lifecycle_and_channel_scope(tmp_path, reload_for_data_dir):
    threads, agent_runs, goals, slash_commands, commands, _goal_tool = _fresh_goal_modules(
        tmp_path,
        reload_for_data_dir,
    )
    thread_id = threads.create_thread("Goal slash")

    specs = {spec.id: spec for spec in slash_commands.get_command_specs(include_skills=False)}
    assert specs["goal"].handler_key == "goal"
    assert (specs["goal"].slash, specs["goal"].aliases) == ("/keepgoing", ("/goal",))

    response = commands.dispatch("sms", "/goal ship a small feature", thread_id=thread_id)
    assert response and "Keeping going" in response
    goal = goals.get_current_goal(thread_id)
    assert goal is not None
    assert goal["status"] == "active"
    assert goal["objective"] == "ship a small feature"
    assert goal["turns_used"] == 0
    assert goal["active_run_id"].startswith("goal-")
    run = agent_runs.get_agent_run(goal["active_run_id"])
    assert run["kind"] == "goal"
    assert run["thread_id"] == thread_id
    assert run["goal_id"] == goal["id"]

    assert commands.is_thread_scoped_command("/goal status")
    assert "could not identify" in commands.dispatch("sms", "/goal status").lower()
    channel_status = commands.dispatch("sms", "/goal status", thread_id=thread_id)
    assert channel_status and "ship a small feature" in channel_status

    paused = commands.dispatch("sms", "/goal pause", thread_id=thread_id)
    assert paused and "Paused" in paused
    assert goals.get_current_goal(thread_id)["status"] == "paused"

    resumed = commands.dispatch("sms", "/goal resume", thread_id=thread_id)
    assert resumed and "Keeping going" in resumed
    assert goals.get_current_goal(thread_id)["status"] == "active"

    goals.set_goal_status(
        goals.get_current_goal(thread_id)["id"],
        "waiting_approval",
        reason="Waiting on approval",
        verdict="paused",
    )
    resumed_from_approval = commands.dispatch("sms", "/goal resume", thread_id=thread_id)
    assert resumed_from_approval and "Keeping going" in resumed_from_approval
    assert goals.get_current_goal(thread_id)["status"] == "active"

    completed = commands.dispatch("sms", "/goal done tested", thread_id=thread_id)
    assert completed and "marked done" in completed.lower()
    assert goals.get_current_goal(thread_id, include_terminal=True)["status"] == "completed"
    assert commands.dispatch("sms", "/goal resume", thread_id=thread_id) == "Nothing here is paused."

    cleared = commands.dispatch("sms", "/goal clear", thread_id=thread_id)
    assert cleared and "Stopped" in cleared
    assert goals.get_current_goal(thread_id, include_terminal=True) is None

    started = commands.dispatch("sms", "/keepgoing tidy the notes", thread_id=thread_id)
    assert started and "Keeping going" in started
    assert goals.get_current_goal(thread_id)["objective"] == "tidy the notes"
    assert "tidy the notes" in commands.dispatch("sms", "/keepgoing status", thread_id=thread_id)


def test_goal_tool_registers_and_updates_current_goal(tmp_path, reload_for_data_dir):
    threads, _agent_runs, goals, _slash, _commands, goal_tool = _fresh_goal_modules(
        tmp_path,
        reload_for_data_dir,
    )
    thread_id = threads.create_thread("Goal tool")
    goals.start_goal(thread_id, "finish the tool test")

    from row_bot.tools import registry

    registered = registry.get_tool("goal")
    assert registered is not None
    assert {tool.name for tool in registered.as_langchain_tools()} == {"goal_update", "goal_status"}

    payload = json.loads(goal_tool._goal_update(
        thread_id=thread_id,
        progress="Added tests",
        evidence=["tests/test_goal_mode.py"],
        next_step="Run pytest",
    ))
    assert payload["ok"] is True
    assert payload["goal"]["last_progress"] == "Added tests"
    assert payload["goal"]["evidence"] == ["tests/test_goal_mode.py"]

    status_payload = json.loads(goal_tool._goal_status(thread_id=thread_id))
    assert status_payload["ok"] is True
    assert status_payload["goal"]["objective"] == "finish the tool test"


def test_goal_after_turn_uses_same_model_verifier_and_claims_once(tmp_path, monkeypatch, reload_for_data_dir):
    threads, agent_runs, goals, _slash, _commands, _goal_tool = _fresh_goal_modules(
        tmp_path,
        reload_for_data_dir,
    )
    thread_id = threads.create_thread("Goal verifier")
    started_goal = goals.start_goal(thread_id, "keep going")

    import row_bot.models as models

    called = {}

    class FakeLLM:
        def bind(self, **_kwargs):
            return self

        def invoke(self, messages):
            called["messages"] = messages
            return type("Response", (), {"content": '{"verdict":"continue","reason":"not done yet"}'})()

    def fake_get_llm_for(ref, num_ctx=None, *, reasoning_plan=None):
        called["model_ref"] = ref
        return FakeLLM()

    monkeypatch.setattr(models, "get_current_model", lambda: "model:ollama:base")
    monkeypatch.setattr(models, "get_llm_for", fake_get_llm_for)
    goals.update_goal_progress(thread_id=thread_id, status="completed", progress="Partial progress.")

    decision = goals.after_turn(
        thread_id=thread_id,
        turn_id="turn-1",
        assistant_text="I made partial progress.",
        model_override="model:ollama:target",
    )

    assert decision.should_continue is True
    assert decision.status == "active"
    assert called["model_ref"] == "model:ollama:target"
    assert "not done yet" in goals.get_current_goal(thread_id)["last_reason"]
    events = agent_runs.get_agent_events(started_goal["active_run_id"])
    assert "goal.continuation_requested" in {event["type"] for event in events}

    duplicate = goals.after_turn(
        thread_id=thread_id,
        turn_id="turn-1",
        assistant_text="duplicate",
        verifier=lambda _goal, _context: {"verdict": "continue", "reason": "duplicate"},
    )
    assert duplicate.should_continue is False
    assert goals.get_current_goal(thread_id)["turns_used"] == 1


def test_goal_verifier_uses_the_goal_threads_model_with_a_bounded_structured_verdict(tmp_path, monkeypatch, reload_for_data_dir):
    """WP C1: without a turn model, the verifier asks the goal thread's own model,
    at the lowest effort, for a schema verdict with a bounded reply."""
    threads, _agent_runs, goals, _slash, _commands, _goal_tool = _fresh_goal_modules(
        tmp_path,
        reload_for_data_dir,
    )
    thread_id = threads.create_thread("Goal on a local model")
    threads._set_thread_model_override(thread_id, "model:ollama:qwen3:8b")
    goals.start_goal(thread_id, "finish the report")

    import row_bot.models as models
    from row_bot.providers import background

    requests = []

    class LocalModel:
        num_ctx = 16_384

        def __init__(self, ref, plan):
            self.request = {"ref": ref, "plan": plan, "bound": {}}

        def bind(self, **kwargs):
            self.request["bound"].update(kwargs)
            return self

        def invoke(self, messages):
            requests.append(self.request)
            return type("Response", (), {"content": '{"progress": "done", "reason": "Report sent.", '
                                                    '"failing_step": ""}'})()

    monkeypatch.setattr(models, "get_current_model", lambda: "model:openai:gpt-5")
    monkeypatch.setattr(models, "get_llm_for", lambda ref, num_ctx=None, *, reasoning_plan=None:
                        LocalModel(ref, reasoning_plan))
    monkeypatch.setattr(background, "resolve_reasoning_capabilities_for_ref", lambda _ref: None)
    goals.update_goal_progress(thread_id=thread_id, status="completed", progress="Sent the report.")

    decision = goals.after_turn(thread_id=thread_id, turn_id="turn-1", assistant_text="Sent the report.")

    assert decision.status == "completed"
    [request] = requests
    assert request["ref"] == "model:ollama:qwen3:8b"
    assert request["bound"]["options"] == {"num_ctx": 16_384, "num_predict": 512}
    assert request["bound"]["format"]["properties"]["progress"]["enum"] == [
        "progress", "no_progress", "done", "blocked"]


def test_goal_verifier_failure_falls_back_to_continue(tmp_path, reload_for_data_dir):
    threads, _agent_runs, goals, _slash, _commands, _goal_tool = _fresh_goal_modules(
        tmp_path,
        reload_for_data_dir,
    )
    thread_id = threads.create_thread("Goal fallback")
    goals.start_goal(thread_id, "survive verifier failure")

    def failing_verifier(_goal, _context):
        raise RuntimeError("network down")

    goals.update_goal_progress(thread_id=thread_id, status="completed", progress="Says it's done.")
    decision = goals.after_turn(
        thread_id=thread_id,
        turn_id="turn-1",
        assistant_text="Still working.",
        verifier=failing_verifier,
    )

    current = goals.get_current_goal(thread_id)
    assert decision.should_continue is True
    assert current["verifier_failures"] == 1
    assert "Verifier unavailable" in current["last_reason"]


def test_goal_verifier_receives_child_agent_dependency_evidence(tmp_path, reload_for_data_dir):
    threads, agent_runs, goals, _slash, _commands, _goal_tool = _fresh_goal_modules(
        tmp_path,
        reload_for_data_dir,
    )
    thread_id = threads.create_thread("Goal child evidence")
    goals.start_goal(thread_id, "finish delegated work")
    agent_runs.create_agent_run(
        run_id="child-complete",
        kind="subagent",
        status="completed",
        parent_thread_id=thread_id,
        thread_id="child-thread",
        display_name="Child verifier",
        summary="Child completed the delegated verification.",
    )

    captured = {}

    def verifier(_goal, context):
        captured["dependencies"] = context.get("child_agent_dependencies")
        return {"verdict": "complete", "reason": "child evidence proves completion"}

    goals.update_goal_progress(thread_id=thread_id, status="completed", progress="Delegated it.")
    decision = goals.after_turn(
        thread_id=thread_id,
        turn_id="turn-child-complete",
        assistant_text="I delegated verification.",
        verifier=verifier,
    )

    dependencies = captured["dependencies"]
    assert dependencies[0]["id"] == "child-complete"
    assert dependencies[0]["status"] == "completed"
    assert "delegated verification" in dependencies[0]["summary"]
    assert decision.status == "completed"
    assert goals.get_current_goal(thread_id, include_terminal=True)["status"] == "completed"


def test_goal_verifier_sees_unfinished_or_failed_child_agents(tmp_path, reload_for_data_dir):
    threads, agent_runs, goals, _slash, _commands, _goal_tool = _fresh_goal_modules(
        tmp_path,
        reload_for_data_dir,
    )
    thread_id = threads.create_thread("Goal child pending")
    goals.start_goal(thread_id, "wait for delegated work")
    agent_runs.create_agent_run(
        run_id="child-running",
        kind="subagent",
        status="running",
        parent_thread_id=thread_id,
        thread_id="child-running-thread",
        display_name="Running child",
        status_message="Still working",
    )
    agent_runs.create_agent_run(
        run_id="child-failed",
        kind="subagent",
        status="failed",
        parent_thread_id=thread_id,
        thread_id="child-failed-thread",
        display_name="Failed child",
        error="Could not finish",
    )

    def verifier(_goal, context):
        statuses = {item["id"]: item["status"] for item in context.get("child_agent_dependencies") or []}
        assert statuses["child-running"] == "running"
        assert statuses["child-failed"] == "failed"
        return {"verdict": "continue", "reason": "child agents are not complete"}

    goals.update_goal_progress(thread_id=thread_id, status="completed", progress="Says it's done.")
    decision = goals.after_turn(
        thread_id=thread_id,
        turn_id="turn-child-running",
        assistant_text="Children are still unresolved.",
        verifier=verifier,
    )

    assert decision.should_continue is True
    assert goals.get_current_goal(thread_id)["status"] == "active"


def test_repeated_same_blocker_marks_goal_blocked(tmp_path, reload_for_data_dir):
    threads, _agent_runs, goals, _slash, _commands, _goal_tool = _fresh_goal_modules(
        tmp_path,
        reload_for_data_dir,
    )
    thread_id = threads.create_thread("Goal blocker")
    goals.start_goal(thread_id, "finish without credentials")

    verifier = lambda _goal, _context: {"verdict": "continue", "reason": "needs more work"}
    for index in range(3):
        goals.update_goal_progress(
            thread_id=thread_id,
            status="active",
            progress="Still trying",
            blockers=["waiting for API token"],
        )
        decision = goals.after_turn(
            thread_id=thread_id,
            turn_id=f"turn-{index}",
            assistant_text="Blocked on token.",
            verifier=verifier,
        )

    final_goal = goals.get_current_goal(thread_id, include_terminal=True)
    assert final_goal["status"] == "blocked"
    assert final_goal["blocker_count"] == 3
    assert decision.should_continue is False
    assert decision.status == "blocked"


def test_goal_continuation_is_posted_to_shared_parent_runner(tmp_path, monkeypatch, reload_for_data_dir):
    threads, _agent_runs, goals, _slash, _commands, _goal_tool = _fresh_goal_modules(
        tmp_path,
        reload_for_data_dir,
    )
    import row_bot.agent_orchestrator as orchestrator

    thread_id = threads.create_thread("Goal shared runner")
    goal = goals.start_goal(thread_id, "finish after child evidence")
    captured: list[dict] = []
    monkeypatch.setattr(
        goals,
        "after_turn",
        lambda **_kwargs: goals.GoalContinuationDecision(
            goal=goal,
            should_continue=True,
            continuation_prompt="[Goal continuation] Verify the child evidence.",
            reason="one more check",
            status="active",
        ),
    )
    monkeypatch.setattr(
        orchestrator,
        "get_orchestration",
        lambda _orchestration_id: {
            "root_objective": goal["objective"],
            "model_ref": "fake:model",
            "approval_mode": "block",
            "continuation_state_json": {
                "config": {"configurable": {"thread_id": thread_id}},
                "enabled_tool_names": ["agents", "goal"],
            },
        },
    )
    monkeypatch.setattr(
        orchestrator,
        "start_parent_event_turn",
        lambda **kwargs: captured.append(kwargs) or {"id": "goal-parent-turn"},
    )

    goals.after_orchestration_completion(
        thread_id,
        "previous-orchestration",
        "The first child result is ready.",
    )

    assert len(captured) == 1
    assert captured[0]["runtime_surface"] == "goal"
    assert captured[0]["event_kind"] == "goal_continuation"
    assert captured[0]["parent_thread_id"] == thread_id
    assert captured[0]["enabled_tool_names"] == ["agents", "goal"]
    assert captured[0]["event_payload"]["goal_id"] == goal["id"]


def _leave_limits(goals, goal_id: str, *, max_turns: int = 0, max_minutes: int = 0, turns_used: int = 0) -> None:
    """The row as a build with limits left it."""
    conn = goals._get_conn()
    try:
        conn.execute("UPDATE thread_goals SET max_turns = ?, max_minutes = ?, turns_used = ? WHERE id = ?",
                     (max_turns, max_minutes, turns_used, goal_id))
        conn.commit()
    finally:
        conn.close()


def _stored_limits(goals, goal_id: str) -> tuple[int, int]:
    """The columns themselves, which a 5.5.x build reads after a rollback: 0 means no limit there too."""
    conn = goals._get_conn()
    try:
        return tuple(conn.execute("SELECT max_turns, max_minutes FROM thread_goals WHERE id = ?",
                                  (goal_id,)).fetchone())
    finally:
        conn.close()


def test_unfinished_goals_from_an_earlier_build_lose_their_limits_once(tmp_path, reload_for_data_dir):
    goals = goal_modules(tmp_path, reload_for_data_dir)
    active = goals.start_goal("active", "Tidy the photo library")
    _leave_limits(goals, active["id"], max_turns=30, max_minutes=480, turns_used=4)
    at_limit = goals.start_goal("at-limit", "Write the release notes")
    goals.set_goal_status(at_limit["id"], "paused", reason="Reached its limit of 3 turns. Resume to keep going.")
    _leave_limits(goals, at_limit["id"], max_turns=3, turns_used=3)
    waiting = goals.start_goal("waiting", "Send the invoice")
    goals.set_goal_status(waiting["id"], "waiting_approval", reason="Waiting for approval.")
    _leave_limits(goals, waiting["id"], max_minutes=60)
    stuck = goals.start_goal("stuck", "Deploy")
    goals.block_goal("stuck", reason="Needs the deploy key.")
    _leave_limits(goals, stuck["id"], max_turns=10)
    done = goals.start_goal("done", "Plan the trip")
    goals.complete_goal("done")
    _leave_limits(goals, done["id"], max_turns=5, max_minutes=60, turns_used=5)
    finished = goals.get_goal(done["id"])

    goals.settle_interrupted_goals()

    unfinished = (active, at_limit, waiting, stuck)
    for goal in unfinished:
        assert _stored_limits(goals, goal["id"]) == (0, 0)
        # The note is added to the reason, never over it: why it waits or needs the person stays.
        assert goals.get_goal(goal["id"])["last_reason"].endswith("Now keeps going until done; no turn or time limit.")
    assert goals.get_goal(stuck["id"])["last_reason"].startswith("Needs the deploy key.")
    assert goals.get_goal(waiting["id"])["last_reason"].startswith("Waiting for approval.")
    assert goals.get_goal(at_limit["id"])["status"] == "paused"
    assert goals.get_goal(waiting["id"])["status"] == "waiting_approval"
    assert goals.get_goal(stuck["id"])["status"] == "blocked"
    assert goals.get_goal(done["id"]) == finished
    assert _stored_limits(goals, done["id"]) == (5, 60)

    after = [goals.get_goal(goal["id"]) for goal in unfinished]
    assert goals.drop_goal_limits() == 0
    goals.settle_interrupted_goals()
    assert [goals.get_goal(goal["id"]) for goal in unfinished] == after

    goals.resume_goal("at-limit")
    assert judge(goals, "at-limit", 1, progress="progress", reason="Drafted more.").should_continue


def test_dropping_limits_leaves_an_active_goal_working(tmp_path, reload_for_data_dir):
    goals = goal_modules(tmp_path, reload_for_data_dir)
    goal = goals.start_goal("thread", "Tidy the photo library")
    _leave_limits(goals, goal["id"], max_turns=2, turns_used=2)

    assert goals.drop_goal_limits() == 1

    current = goals.get_goal(goal["id"])
    assert (current["status"], current["revision"]) == ("active", goal["revision"] + 1)
    assert judge(goals, "thread", 1, progress="progress", reason="More sorted.").should_continue


def test_a_goal_runs_past_many_turns_and_days_until_it_is_done(tmp_path, reload_for_data_dir, monkeypatch):
    """5.6 K1: no turn or time limit; only done, a stop or being stuck ends it."""
    from datetime import datetime, timedelta

    goals = goal_modules(tmp_path, reload_for_data_dir)
    start = datetime(2026, 9, 30, 22, 0)
    clock = {"now": start}
    monkeypatch.setattr(goals, "_now", lambda: clock["now"].isoformat())
    goal = goals.start_goal("thread", "Research the archive")

    for turn in range(1, 13):
        clock["now"] = start + timedelta(days=turn)
        assert step(goals, "thread", turn, progress=f"Found more ({turn}).").should_continue
    assert not judge(goals, "thread", 13, progress="done", reason="The archive is covered.").should_continue

    latest = goals.get_goal(goal["id"])
    assert (latest["status"], latest["turns_used"]) == ("completed", 13)


def test_goal_update_drafts_what_done_means_only_while_the_goal_has_none(tmp_path, monkeypatch, reload_for_data_dir):
    threads, _agent_runs, goals, _slash, _commands, goal_tool = _fresh_goal_modules(tmp_path, reload_for_data_dir)
    drafted, worded = threads.create_thread("Drafted"), threads.create_thread("Worded")
    bare = goals.start_goal(drafted, "Fix the docs links")
    own = goals.start_goal(worded, "Fix the docs links", done_means="Done when every link opens.")
    assert "`done_means`" in goals.build_initial_goal_prompt(bare)
    assert "`done_means`" not in goals.build_initial_goal_prompt(own)
    tools = {tool.name: tool for tool in goal_tool.GoalTool().as_langchain_tools()}
    here = {"thread_id": drafted}
    monkeypatch.setattr(goal_tool, "_runtime_context", lambda: here)

    tools["goal_update"].invoke({"done_means": "Done when the link check\n  passes."})
    tools["goal_update"].invoke({"done_means": "Done when I say so."})
    here["thread_id"] = worded
    tools["goal_update"].invoke({"done_means": "Done when most links open.", "progress": "Started."})

    assert goals.get_goal(bare["id"])["done_means"] == "Done when the link check passes."
    assert goals.get_goal(own["id"])["done_means"] == "Done when every link opens."
    assert goals.get_goal(own["id"])["last_progress"] == "Started."
    assert "Done when the link check passes." in goals.build_continuation_prompt(goals.get_goal(bare["id"]))


def test_three_steps_that_record_nothing_new_hand_the_goal_back_in_one_line(tmp_path, reload_for_data_dir,
                                                                           monkeypatch):
    """5.6 K2: no model judges a step; three in a row that record nothing new are stuck."""
    from row_bot import notifications

    sent = []
    monkeypatch.setattr(notifications, "notify", lambda title, message, *_a, **_kw: sent.append((title, message)))
    goals = goal_modules(tmp_path, reload_for_data_dir)
    goal = goals.start_goal("thread", "Find the flaky test")

    assert step(goals, "thread", 1, progress="Read the CI log.").should_continue
    assert step(goals, "thread", 2).should_continue
    assert step(goals, "thread", 3, progress="Read the CI log.").should_continue  # the same words again
    handed_back = step(goals, "thread", 4)

    assert not handed_back.should_continue
    paused = goals.get_goal(goal["id"])
    assert paused["status"] == "paused"
    assert paused["last_reason"] == (
        "Stuck: no progress in the last 3 steps. Tell me what to try, or press Keep going.")
    assert sent == [("Handed back", "Find the flaky test \u00b7 " + paused["last_reason"])]


def test_progress_resets_the_count_and_resume_starts_it_again(tmp_path, reload_for_data_dir):
    goals = goal_modules(tmp_path, reload_for_data_dir)
    goal = goals.start_goal("thread", "Find the flaky test")

    assert step(goals, "thread", 1).should_continue
    assert step(goals, "thread", 2, evidence=["The seed is 41."]).should_continue
    assert step(goals, "thread", 3).should_continue
    assert step(goals, "thread", 4).should_continue
    assert not step(goals, "thread", 5).should_continue

    goals.resume_goal("thread")
    assert step(goals, "thread", 6).should_continue
    assert goals.get_goal(goal["id"])["status"] == "active"


def test_a_step_waiting_on_a_wait_rests_without_counting(tmp_path, reload_for_data_dir):
    """5.6 K2: a step that set a wait rests, with no next step and no model, until the wait wakes the chat."""
    from datetime import datetime, timedelta

    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    _tasks, _runs, goals, waits = reload_for_data_dir(
        data_dir, "row_bot.tasks", "row_bot.agent_runs", "row_bot.goals", "row_bot.waits")
    goal = goals.start_goal("thread", "Ship the release")
    wait = waits.create("thread", "time", "the build finishes", spec={},
                        at=datetime.now() + timedelta(minutes=10))

    for turn in (1, 2, 3, 4):
        decision = step(goals, "thread", turn)
        assert (decision.should_continue, decision.reason) == (False, "resting on a wait")
    resting = goals.get_goal(goal["id"])
    assert (resting["status"], resting["last_reason"], resting["no_progress_count"]) == (
        "active", "Resting until the build finishes.", 0)

    # The wait wakes the chat: its turn is the next step.
    waits.stop(wait["id"], conversation_id="thread")
    assert step(goals, "thread", 5, progress="The build passed.").should_continue


def test_a_done_claim_the_verifier_turns_down_three_times_for_the_same_step_hands_back(tmp_path,
                                                                                      reload_for_data_dir):
    goals = goal_modules(tmp_path, reload_for_data_dir)
    goal = goals.start_goal("thread", "Get the build green")
    failing = {"progress": "progress", "reason": "Tried another fix.", "failing_step": "Run the test suite"}

    assert judge(goals, "thread", 1, **failing).should_continue
    assert judge(goals, "thread", 2, **{**failing, "failing_step": "run the test  suite"}).should_continue
    assert not judge(goals, "thread", 3, **failing).should_continue

    paused = goals.get_goal(goal["id"])
    assert paused["status"] == "paused"
    assert paused["last_reason"] == (
        "Stuck: the same step failed 3 times: Run the test suite. Tell me what to try, or press Keep going.")


def test_saying_done_without_a_check_waits_for_the_verifier_once_at_the_end(tmp_path, reload_for_data_dir):
    goals = goal_modules(tmp_path, reload_for_data_dir)
    goal = goals.start_goal("thread", "Write the summary")

    claimed = goals.update_goal_progress(thread_id="thread", status="completed", progress="Written.")
    assert (claimed["status"], claimed["last_reason"]) == ("active", "Making sure it's done\u2026")
    seen = []
    decision = goals.after_turn(thread_id="thread", turn_id="turn-1",
                                verifier=lambda *_: seen.append(1) or {"progress": "done", "reason": "Written."})
    assert (decision.status, seen) == ("completed", [1])
    assert goals.get_goal(goal["id"])["status"] == "completed"


def test_the_verifier_judgement_done_or_blocked_ends_the_goal(tmp_path, reload_for_data_dir):
    goals = goal_modules(tmp_path, reload_for_data_dir)
    done = goals.start_goal("thread", "Write the summary")
    judge(goals, "thread", 1, progress="done", reason="The summary is written.")
    assert goals.get_goal(done["id"])["status"] == "completed"
    blocked = goals.start_goal("other", "Deploy")
    judge(goals, "other", 1, progress="blocked", reason="Needs the deploy key.")
    assert (goals.get_goal(blocked["id"])["status"], goals.get_goal(blocked["id"])["last_reason"]) == (
        "blocked", "Needs the deploy key.")


@pytest.mark.parametrize("verdict", ["paused", "waiting_user", "needs_user"])
def test_a_goal_waiting_on_the_person_reads_needs_you_not_paused(tmp_path, reload_for_data_dir, verdict):
    """B316: the verifier never quietly pauses a goal; waiting on the person is "blocked" (Needs you)."""
    goals = goal_modules(tmp_path, reload_for_data_dir)
    goal = goals.start_goal("thread", "Draft the launch post")

    judge(goals, "thread", 1, verdict=verdict, reason="Asked the person for the launch date.")

    assert goals.get_goal(goal["id"])["status"] == "blocked"


def test_only_a_goal_waiting_on_the_person_resumes_when_they_write(tmp_path, reload_for_data_dir):
    goals = goal_modules(tmp_path, reload_for_data_dir)
    blocked = goals.start_goal("asks", "Draft the launch post")
    judge(goals, "asks", 1, progress="blocked", reason="Needs the launch date.")
    paused = goals.start_goal("paused", "Write notes")
    goals.pause_goal("paused")

    assert goals.resume_goal_for_answer("asks")["status"] == "active"
    assert goals.resume_goal_for_answer("paused") is None
    assert goals.get_goal(paused["id"])["status"] == "paused"
    assert goals.get_goal(blocked["id"])["status"] == "active"


def test_an_agent_that_stops_to_wait_for_the_person_shows_needs_you(tmp_path, reload_for_data_dir):
    """B316: in demo 5 the agent's own goal_update said "paused" while it waited for the launch date."""
    threads, _agent_runs, goals, _slash, _commands, goal_tool = _fresh_goal_modules(tmp_path, reload_for_data_dir)
    thread_id = threads.create_thread("Launch")
    goal = goals.start_goal(thread_id, "Draft the launch post")

    payload = json.loads(goal_tool._goal_update(thread_id=thread_id, status="paused",
                                                next_step="Ask which launch date to use and wait for the answer."))

    assert payload["ok"] is True
    assert goals.get_goal(goal["id"])["status"] == "blocked"
    assert goals.resume_goal_for_answer(thread_id)["status"] == "active"


def test_goal_tools_act_on_the_running_conversation_only(tmp_path, monkeypatch, reload_for_data_dir):
    """The conversation is not a model argument: a goal_update naming another thread updates this one (WP D1)."""
    threads, _agent_runs, goals, _slash, _commands, goal_tool = _fresh_goal_modules(tmp_path, reload_for_data_dir)
    here, elsewhere = threads.create_thread("Here"), threads.create_thread("Elsewhere")
    mine, theirs = goals.start_goal(here, "Ship the report"), goals.start_goal(elsewhere, "Plan the trip")
    monkeypatch.setattr(goal_tool, "_runtime_context", lambda: {"thread_id": here})
    tools = {tool.name: tool for tool in goal_tool.GoalTool().as_langchain_tools()}

    tools["goal_update"].invoke({"thread_id": elsewhere, "progress": "Drafted section one."})
    status = json.loads(tools["goal_status"].invoke({"thread_id": elsewhere}))

    assert goals.get_goal(mine["id"])["last_progress"] == "Drafted section one."
    assert not goals.get_goal(theirs["id"])["last_progress"]
    assert status["goal"]["id"] == mine["id"]
