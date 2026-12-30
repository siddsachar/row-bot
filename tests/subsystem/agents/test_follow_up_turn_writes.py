"""A chat's turn that goes on after its helpers puts their work together in the chat's code folder."""
from __future__ import annotations

import threading
import time

import pytest

pytestmark = pytest.mark.subsystem


@pytest.fixture
def chat(tmp_path, monkeypatch, reload_for_data_dir):
    """``ends(helper)``: a turn in a code folder ended while its helper worked; the helper ends and wakes it, and it
    writes a file. Real records, folder and follow-up; only the model's turn is a stand-in. What the write answered."""
    data = tmp_path / "data"
    data.mkdir()
    _tasks, threads, _profiles, agent_runs, _context, _runner, storage, orchestrator = reload_for_data_dir(
        data, "row_bot.tasks", "row_bot.threads", "row_bot.agent_profiles", "row_bot.agent_runs",
        "row_bot.agent_context", "row_bot.agent_runner", "row_bot.developer.storage", "row_bot.agent_orchestrator")
    from row_bot import agent
    from row_bot.application.conversation_writer import writer_run
    from row_bot.developer.tool_context import reset_context, set_context
    from row_bot.tools import developer_tool

    folder = tmp_path / "garden"
    folder.mkdir()
    workspace = storage.add_or_update_local_workspace(str(folder))
    parent = threads.create_thread("Garden", developer_workspace_id=workspace.id, approval_mode="approve")
    answers = []

    def turn(_context, _tools, config, **_more):
        given = config["configurable"]
        monkeypatch.setattr(agent, "get_active_runtime_context", lambda: given)
        token = set_context(workspace_id=workspace.id, thread_id=parent)
        try:
            answers.append(developer_tool._write_file("both.txt", "roses and leeks\n", "Put together"))
        except ValueError as exc:
            answers.append(str(exc))
        finally:
            reset_context(token)
        return "Done."

    monkeypatch.setattr(agent, "invoke_agent", turn)

    with writer_run(parent, workspace.id, "first-turn", threading.Event()) as first:
        group = orchestrator.create_or_get_orchestration(
            parent_thread_id=parent, parent_generation_id="turn-1", root_objective="Write both.", model_ref="fixture/model",
            approval_mode="approve", runtime_surface="normal_chat", orchestration_version=2,
            continuation_state={"config": {"configurable": {
                "thread_id": parent, "developer_workspace_id": workspace.id, "agent_run_id": first,
                "platform_command_id": "sent"}}, "enabled_tool_names": ["developer"]})
        agent_runs.create_agent_run(run_id="helper", status="running", parent_thread_id=parent, thread_id="helper-thread",
                                    prompt="Roses", model_override="fixture/model")
        orchestrator.register_member(group["id"], "helper", required=True)
    orchestrator.complete_parent_pass(group["id"], "I'll put them together.", foreground=True)

    def ends(holder: str) -> str:
        key = f"developer:{workspace.id}"
        if holder:
            if holder != "helper":
                agent_runs.create_agent_run(run_id=holder, status="running", thread_id="other-chat", prompt="Other work")
            assert agent_runs.acquire_agent_write_lock(key, holder, thread_id=f"{holder}-thread")
        agent_runs.finish_agent_run("helper", "completed", summary="Roses.")
        if holder == "helper":  # A helper lets the folder go just after it reports its end.
            time.sleep(0.3)
            agent_runs.release_agent_write_lock(run_id="helper")
        assert orchestrator.wait_for_parent(group["id"], 20)["status"] == "completed"
        lock = agent_runs.get_agent_write_lock(key)
        assert (lock or {}).get("run_id") == (holder if holder == "chat-other" else None)
        [answer] = answers
        return answer

    yield ends, folder / "both.txt"
    orchestrator.set_test_executors()


@pytest.mark.parametrize("holder", ["", "helper"])
def test_the_follow_up_turn_writes_in_the_chats_folder(chat, holder):
    ends, written = chat
    answer = ends(holder)
    assert written.is_file(), answer


def test_it_goes_on_without_writing_while_another_chat_works_there(chat):
    ends, written = chat
    assert "checkout_writer_unavailable" in ends("chat-other")
    assert not written.exists()
