from __future__ import annotations



def _fresh_channel_goal_modules(tmp_path, reload_for_data_dir):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    _tasks, threads, agent_runs, goals, runtime = reload_for_data_dir(
        data_dir, "row_bot.tasks", "row_bot.threads", "row_bot.agent_runs", "row_bot.goals", "row_bot.channels.runtime"
    )
    return threads, agent_runs, goals, runtime


def test_channel_goal_start_runs_initial_turn_and_continuation(tmp_path, monkeypatch, reload_for_data_dir):
    threads, _agent_runs, goals, runtime = _fresh_channel_goal_modules(tmp_path, reload_for_data_dir)
    thread_id = threads.create_thread("Channel goal")

    start = runtime.prepare_channel_goal_start("/goal finish channel parity", thread_id)
    assert start is not None
    assert start.objective == "finish channel parity"
    assert start.prompt.startswith("[Goal mode started]")
    ack = runtime.format_goal_started_ack(start)
    assert "Keeping going: finish channel parity" in ack
    assert "I'm working on it now" in ack
    assert "ask for approval" in ack
    assert runtime.prepare_channel_goal_start("/goal status", thread_id) is None
    assert runtime.prepare_channel_goal_start("/goal", thread_id) is None
    assert runtime.prepare_channel_goal_start("/keepgoing status", thread_id) is None
    assert runtime.prepare_channel_goal_start("/keepgoing", thread_id) is None
    other = threads.create_thread("Keep going")
    kept = runtime.prepare_channel_goal_start("/keepgoing tidy the notes", other)
    assert kept is not None and kept.objective == "tidy the notes"
    assert kept.prompt.startswith("[Goal mode started]")
    assert goals.get_current_goal(other)["status"] == "active"

    # The second turn says it's done with goal_update; the verifier then agrees (5.6 K2).
    monkeypatch.setattr(goals, "_verify_goal",
                        lambda *_args, **_kw: {"verdict": "complete", "reason": "channel evidence is enough"})

    prompts: list[str] = []
    sent: list[str] = []

    def _run_turn(prompt: str, _config: dict):
        prompts.append(prompt)
        if len(prompts) == 2:
            goals.update_goal_progress(thread_id=thread_id, status="completed", progress="Parity is done.")
        return f"answer {len(prompts)}", None, [], []

    result = runtime.run_channel_goal_sync(
        channel_name="sms",
        thread_id=thread_id,
        config={"configurable": {"thread_id": thread_id}},
        first_prompt=start.prompt,
        run_turn=_run_turn,
        send_text=sent.append,
    )

    assert result.turns == 2
    assert result.status == "completed"
    assert sent == ["answer 1", "answer 2"]
    assert prompts[0].startswith("[Goal mode started]")
    assert prompts[1].startswith("[Goal continuation]")
    assert goals.get_current_goal(thread_id, include_terminal=True)["status"] == "completed"


def test_channel_goal_loop_stops_on_approval_interrupt(tmp_path, reload_for_data_dir):
    threads, _agent_runs, goals, runtime = _fresh_channel_goal_modules(tmp_path, reload_for_data_dir)
    thread_id = threads.create_thread("Channel approval goal")
    start = runtime.prepare_channel_goal_start("/goal request approval safely", thread_id)
    assert start is not None

    sent: list[str] = []
    interrupt = {"tool": "shell", "description": "Needs approval"}

    result = runtime.run_channel_goal_sync(
        channel_name="whatsapp",
        thread_id=thread_id,
        config={"configurable": {"thread_id": thread_id}},
        first_prompt=start.prompt,
        run_turn=lambda _prompt, _config: ("approval needed", interrupt, [], []),
        send_text=sent.append,
    )

    assert result.turns == 1
    assert result.status == "waiting_approval"
    assert result.interrupt_data == interrupt
    assert sent == ["approval needed"]
    assert goals.get_current_goal(thread_id)["status"] == "waiting_approval"


def test_channel_goal_delivers_real_progress_then_waits_for_unified_parent(
    tmp_path,
    monkeypatch,
    reload_for_data_dir,
):
    threads, _agent_runs, goals, runtime = _fresh_channel_goal_modules(tmp_path, reload_for_data_dir)
    (orchestrator,) = reload_for_data_dir(tmp_path / "data", "row_bot.agent_orchestrator")
    thread_id = threads.create_thread("Channel child progress")
    generation_id = "channel-generation"
    config = {
        "configurable": {
            "thread_id": thread_id,
            "generation_id": generation_id,
        }
    }
    orchestration = orchestrator.create_or_get_orchestration(
        parent_thread_id=thread_id,
        parent_generation_id=generation_id,
        root_objective="Research the answer",
        model_ref="fake:model",
        approval_mode="block",
        runtime_surface="channel",
        orchestration_version=2,
    )
    orchestrator.arm_parent_wait(
        orchestration["id"],
        continuation_state={"config": config, "enabled_tool_names": ["agents"]},
    )
    monkeypatch.setattr(
        goals,
        "_verify_goal",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("progress must not be evaluated as a finished Goal turn")
        ),
    )
    sent: list[str] = []

    result = runtime.run_channel_goal_sync(
        channel_name="sms",
        thread_id=thread_id,
        config=config,
        first_prompt="initial goal prompt",
        run_turn=lambda _prompt, _config: (
            "I delegated the research and will continue when it returns.",
            None,
        ),
        send_text=sent.append,
    )

    assert result.status == "waiting_children"
    assert sent == ["I delegated the research and will continue when it returns."]


def test_channel_goal_approval_grant_resumes_and_continues(tmp_path, monkeypatch, reload_for_data_dir):
    threads, _agent_runs, goals, runtime = _fresh_channel_goal_modules(tmp_path, reload_for_data_dir)
    thread_id = threads.create_thread("Channel approval resume")
    start = runtime.prepare_channel_goal_start("/goal continue after approval", thread_id)
    assert start is not None
    goals.set_goal_status(
        start.goal["id"],
        "waiting_approval",
        reason="Waiting on user approval",
        verdict="paused",
    )

    assert runtime.resolve_goal_approval_for_config(
        {"configurable": {"thread_id": thread_id}},
        True,
    ) is True
    assert goals.get_current_goal(thread_id)["status"] == "active"

    monkeypatch.setattr(goals, "_verify_goal",
                        lambda *_args, **_kw: {"verdict": "complete", "reason": "finished after approval"})
    sent: list[str] = []
    prompts: list[str] = []

    def _run_turn(prompt: str, _config: dict):
        prompts.append(prompt)
        goals.update_goal_progress(thread_id=thread_id, status="completed", progress="Finished after approval.")
        return f"continued {len(prompts)}", None, [], []

    result = runtime.continue_channel_goal_after_turn_sync(
        channel_name="sms",
        thread_id=thread_id,
        config={"configurable": {"thread_id": thread_id}},
        assistant_text="approval was granted",
        interrupt_data=None,
        run_turn=_run_turn,
        send_text=sent.append,
    )

    assert result.status == "completed"
    assert sent == ["continued 1"]
    assert prompts and prompts[0].startswith("[Goal continuation]")
    assert goals.get_current_goal(thread_id, include_terminal=True)["status"] == "completed"


def test_channel_goal_approval_denial_blocks_goal(tmp_path, reload_for_data_dir):
    threads, _agent_runs, goals, runtime = _fresh_channel_goal_modules(tmp_path, reload_for_data_dir)
    thread_id = threads.create_thread("Channel approval denial")
    start = runtime.prepare_channel_goal_start("/goal stop after denial", thread_id)
    assert start is not None
    goals.set_goal_status(
        start.goal["id"],
        "waiting_approval",
        reason="Waiting on user approval",
        verdict="paused",
    )

    assert runtime.resolve_goal_approval_for_config(
        {"configurable": {"thread_id": thread_id}},
        False,
    ) is True
    blocked = goals.get_current_goal(thread_id, include_terminal=True)
    assert blocked["status"] == "blocked"
    assert "denied" in blocked["last_reason"].lower()
