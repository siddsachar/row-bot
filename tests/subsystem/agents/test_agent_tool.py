from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

from tests.helpers.starred_models import starred_profile


def _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    *_, agent_runs, _context, _runner, _storage, agent_tool = reload_for_data_dir(
        data_dir,
        "row_bot.tasks",
        "row_bot.threads",
        "row_bot.agent_profiles",
        "row_bot.agent_runs",
        "row_bot.agent_context",
        "row_bot.agent_runner",
        "row_bot.developer.storage",
        "row_bot.tools.agent_tool",
    )
    # Nothing is preset since v4 onboarding (B147): delegation needs the chat
    # model the person chose, so these tests choose one (B158).
    import row_bot.models as models

    monkeypatch.setattr(models, "_current_model", "model:ollama:fixture-model")
    return agent_tool, agent_runs


def test_agents_tool_registers_expected_subtools(tmp_path, monkeypatch, reload_for_data_dir):
    agent_tool, _agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    from row_bot.tools import registry

    registered = registry.get_tool("agents")
    assert registered is not None
    names = {tool.name for tool in registered.as_langchain_tools()}

    assert {
        "delegate_work",
        "agent_status",
        "agent_wait",
        "agent_stop",
        "agent_profiles",
        "agent_profile_save",
        "agent_message",
        "agent_promote",
    } <= names
    assert registered.destructive_tool_names == {"agent_profile_save", "agent_promote"}
    assert registered.enabled_by_default is True


def test_delegate_work_uses_runner_and_returns_public_run(tmp_path, monkeypatch, reload_for_data_dir):
    agent_tool, _agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    from row_bot.developer import storage
    from row_bot.tools import approval_gate

    monkeypatch.setattr(approval_gate, "_interrupt", lambda _card: True)
    folder = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(folder)], check=True, capture_output=True)
    folder_id = storage.add_or_update_local_workspace(str(folder)).id
    calls = {}

    def fake_spawn(objective, **kwargs):
        calls["objective"] = objective
        calls["kwargs"] = kwargs
        return {
            "id": "run-1",
            "kind": "subagent",
            "status": "queued",
            "display_name": "Review",
            "thread_id": "child-thread",
            "parent_thread_id": kwargs["parent_thread_id"],
            "profile_id": "builtin:review",
            "profile_slug": "review",
            "profile_display_name": "Review",
            "workspace_id": kwargs.get("developer_workspace_id", ""),
            "workspace_path": "D:/tmp/repo-wt" if kwargs.get("workspace_mode") == "worktree" else "",
            "workspace_mode": kwargs.get("workspace_mode") or "auto",
        }

    monkeypatch.setattr(agent_tool.agent_runner, "spawn_agent_run", fake_spawn)

    payload = json.loads(agent_tool._delegate_work(
        objective="Review the diff.",
        profile="quality_reviewer",
        context="Changed files: app.py",
        parent_thread_id="parent-thread",
        code_folder=folder_id,
        workspace_mode="worktree",
        wait=False,
    ))

    assert payload["ok"] is True
    assert payload["run"]["id"] == "run-1"
    assert payload["run"]["profile"]["slug"] == "review"
    assert calls["objective"] == "Review the diff."
    assert calls["kwargs"]["profile"] == "quality_reviewer"
    assert calls["kwargs"]["context"] == "Changed files: app.py"
    assert calls["kwargs"]["parent_thread_id"] == "parent-thread"
    assert calls["kwargs"]["orchestration_id"]
    assert calls["kwargs"]["orchestration_required"] is True
    from row_bot.models import get_current_model

    assert calls["kwargs"]["model_override"] == get_current_model()
    assert calls["kwargs"]["developer_workspace_id"] == folder_id
    assert calls["kwargs"]["workspace_mode"] == "worktree"
    assert payload["run"]["workspace"]["mode"] == "worktree"
    assert payload["run"]["workspace"]["id"] == folder_id
    assert "agent_wait(orchestration_id=" in payload["next_action"]
    assert "continue useful independent work" in payload["next_action"].lower()


def test_delegate_work_persists_initial_parent_continuation(tmp_path, monkeypatch, reload_for_data_dir):
    agent_tool, _agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)

    monkeypatch.setattr(
        agent_tool,
        "_runtime_context",
        lambda: {
            "thread_id": "parent-thread",
            "generation_id": "parent-generation",
            "root_objective": "Coordinate the child results.",
            "model_override": "provider:model",
            "approval_mode": "block",
            "runtime_surface": "normal_chat",
            "enabled_tool_names": ["agents", "shell"],
        },
    )

    def fake_spawn(objective, **kwargs):
        return {
            "id": "continuation-run",
            "kind": "subagent",
            "status": "queued",
            "parent_thread_id": kwargs["parent_thread_id"],
        }

    monkeypatch.setattr(agent_tool.agent_runner, "spawn_agent_run", fake_spawn)

    payload = json.loads(
        agent_tool._delegate_work(
            objective="Complete one part.",
            wait=False,
            config={
                "configurable": {
                    "thread_id": "parent-thread",
                    "generation_id": "parent-generation",
                    "runtime_channel": "local",
                    "__pregel_send": object(),
                }
            },
        )
    )

    import row_bot.agent_orchestrator as orchestrator

    orchestration = orchestrator.get_orchestration(payload["orchestration"]["id"])
    continuation = orchestration["continuation_state_json"]
    configurable = continuation["config"]["configurable"]
    assert continuation["enabled_tool_names"] == ["agents", "shell"]
    assert configurable["thread_id"] == "parent-thread"
    assert configurable["generation_id"] == "parent-generation"
    assert configurable["runtime_channel"] == "local"
    assert "__pregel_send" not in configurable
    assert "finalization_ready" not in continuation


def test_checkpoint_repair_closes_only_orphaned_tool_calls() -> None:
    from langchain_core.messages import AIMessage, ToolMessage
    from row_bot.agent import repair_orphaned_tool_calls

    messages = [
        AIMessage(
            content="Starting tools",
            tool_calls=[
                {"name": "run_command", "args": {}, "id": "answered"},
                {"name": "run_command", "args": {}, "id": "orphaned"},
            ],
        ),
        ToolMessage(
            content="completed",
            name="run_command",
            tool_call_id="answered",
        ),
    ]

    class FakeGraph:
        def __init__(self):
            self.updates = []

        def get_state(self, _config):
            return SimpleNamespace(values={"messages": messages})

        def update_state(self, _config, values, as_node=None):
            self.updates.append(values)

    graph = FakeGraph()
    repaired = repair_orphaned_tool_calls(
        [],
        {"configurable": {"thread_id": "parent"}},
        agent_graph=graph,
        orphan_message="[Interrupted; not retried]",
        marker_message="[Recovered]",
    )

    assert repaired == 1
    patched_tools = graph.updates[0]["messages"]
    assert [message.tool_call_id for message in patched_tools] == ["orphaned"]
    assert patched_tools[0].content == "[Interrupted; not retried]"
    assert graph.updates[1]["messages"][0].content == "[Recovered]"


def test_optional_background_child_is_still_a_durable_member(
    tmp_path,
    monkeypatch,
    reload_for_data_dir,
):
    agent_tool, _agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    calls = {}

    def fake_spawn(objective, **kwargs):
        calls["kwargs"] = kwargs
        return {
            "id": "optional-run",
            "kind": "subagent",
            "status": "queued",
            "display_name": "Background",
            "thread_id": "optional-thread",
            "parent_thread_id": kwargs["parent_thread_id"],
        }

    monkeypatch.setattr(agent_tool.agent_runner, "spawn_agent_run", fake_spawn)
    payload = json.loads(
        agent_tool._delegate_work(
            objective="Watch this in the background.",
            parent_thread_id="parent-thread",
            required=False,
            wait=False,
        )
    )

    assert payload["ok"] is True
    assert payload["orchestration"]["id"]
    assert payload["orchestration"]["required"] is False
    assert calls["kwargs"]["orchestration_id"] == payload["orchestration"]["id"]
    assert calls["kwargs"]["orchestration_required"] is False


def test_delegate_work_registers_workspace_path_and_forwards_id(tmp_path, monkeypatch, reload_for_data_dir):
    agent_tool, _agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    from row_bot.tools import approval_gate

    monkeypatch.setattr(approval_gate, "_interrupt", lambda _card: True)
    workspace_folder = tmp_path / "independent-child"
    workspace_folder.mkdir()
    calls = {}

    def fake_spawn(objective, **kwargs):
        calls["objective"] = objective
        calls["kwargs"] = kwargs
        return {
            "id": "folder-run",
            "kind": "subagent",
            "status": "completed",
            "workspace_id": kwargs["developer_workspace_id"],
            "workspace_mode": "single_writer",
        }

    monkeypatch.setattr(agent_tool.agent_runner, "spawn_agent_run", fake_spawn)

    payload = json.loads(agent_tool._delegate_work(
        objective="Write into the assigned folder.",
        code_folder=str(workspace_folder),
        wait=True,
    ))

    from row_bot.developer.storage import get_workspace

    workspace_id = calls["kwargs"]["developer_workspace_id"]
    workspace = get_workspace(workspace_id)
    assert payload["ok"] is True
    assert workspace is not None
    assert workspace.path == str(workspace_folder.resolve())
    assert payload["run"]["workspace"]["id"] == workspace_id
    assert calls["kwargs"]["workspace_mode"] == ""


def test_delegate_work_rejects_missing_workspace_path_without_spawning(
    tmp_path,
    monkeypatch,
    reload_for_data_dir,
):
    agent_tool, _agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    missing_folder = tmp_path / "missing-child"
    calls = {"count": 0}

    def fake_spawn(objective, **kwargs):
        calls["count"] += 1
        return {}

    monkeypatch.setattr(agent_tool.agent_runner, "spawn_agent_run", fake_spawn)

    payload = json.loads(agent_tool._delegate_work(
        objective="Do not start.",
        code_folder=str(missing_folder),
        wait=True,
    ))

    assert payload["ok"] is False
    assert payload["message"] == f"Workspace folder does not exist: {missing_folder}"
    assert payload["run"] == {}
    assert calls["count"] == 0
    assert missing_folder.exists() is False


def test_delegate_work_resolves_optional_model_to_canonical_ref(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:anthropic:claude-sonnet-4-5": "Claude Work"})
    agent_tool, _agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    calls = {}

    def fake_spawn(objective, **kwargs):
        calls["objective"] = objective
        calls["kwargs"] = kwargs
        return {
            "id": "run-model",
            "kind": "subagent",
            "status": "queued",
            "display_name": "Research",
            "thread_id": "child-thread",
            "parent_thread_id": kwargs["parent_thread_id"],
            "profile_id": "builtin:research",
            "profile_slug": "research",
            "profile_display_name": "Research",
            "model_override": kwargs["model_override"],
        }

    monkeypatch.setattr(agent_tool.agent_runner, "spawn_agent_run", fake_spawn)

    payload = json.loads(agent_tool._delegate_work(
        objective="Research current docs.",
        profile="research",
        model="Claude Work",
        parent_thread_id="parent-thread",
    ))

    assert payload["ok"] is True
    assert calls["kwargs"]["model_override"] == "model:anthropic:claude-sonnet-4-5"
    assert payload["run"]["model_override"] == "model:anthropic:claude-sonnet-4-5"


def test_delegate_work_rejects_unknown_or_ambiguous_model_without_spawning(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {
        "model:openai:lab-chat": "Shared Model", "model:anthropic:lab-chat": "Shared Model"})
    agent_tool, _agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    calls = {"count": 0}

    def fake_spawn(objective, **kwargs):
        calls["count"] += 1
        return {}

    monkeypatch.setattr(agent_tool.agent_runner, "spawn_agent_run", fake_spawn)

    unknown = json.loads(agent_tool._delegate_work(
        objective="Try unknown.",
        model="not-a-pinned-model",
    ))
    ambiguous = json.loads(agent_tool._delegate_work(
        objective="Try ambiguous.",
        model="Shared Model",
    ))

    assert unknown["ok"] is False
    assert "not pinned for Brain" in unknown["message"]
    assert ambiguous["ok"] is False
    assert "Ambiguous model selection" in ambiguous["message"]
    assert calls["count"] == 0


def test_delegate_work_rejects_unpinned_canonical_model_without_spawning(tmp_path, monkeypatch, reload_for_data_dir):
    starred_profile(tmp_path / "models", monkeypatch, {"model:openai:gpt-4o-mini": "GPT-4o mini"}, stars=[])
    agent_tool, _agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    calls = {"count": 0}

    def fake_spawn(objective, **kwargs):
        calls["count"] += 1
        return {}

    monkeypatch.setattr(agent_tool.agent_runner, "spawn_agent_run", fake_spawn)

    payload = json.loads(agent_tool._delegate_work(
        objective="Try unpinned.",
        model="model:openai:gpt-4o-mini",
    ))

    assert payload["ok"] is False
    assert "not pinned for Brain" in payload["message"]
    assert calls["count"] == 0


def test_delegate_work_starts_helpers_in_the_background_by_default() -> None:
    """Async first: a helper runs in the background and its work is joined before the answer."""
    from row_bot.tools.agent_tool import _DelegateWorkInput

    defaults = _DelegateWorkInput.model_validate({"objective": "Review the diff."})

    assert defaults.wait is False and defaults.required is True and defaults.depends_on == []


def test_agent_wait_schema_accepts_exactly_one_target() -> None:
    from row_bot.tools.agent_tool import _AgentWaitInput

    assert _AgentWaitInput.model_validate({"run_id": "run-1"}).run_id == "run-1"
    assert (
        _AgentWaitInput.model_validate({"orchestration_id": "orch-1"}).orchestration_id
        == "orch-1"
    )
    with pytest.raises(ValueError, match="exactly one"):
        _AgentWaitInput.model_validate({})
    with pytest.raises(ValueError, match="exactly one"):
        _AgentWaitInput.model_validate({
            "run_id": "run-1",
            "orchestration_id": "orch-1",
        })


def test_agent_wait_group_rejects_another_parent_thread(tmp_path, monkeypatch, reload_for_data_dir):
    agent_tool, _agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    import row_bot.agent_orchestrator as orchestrator

    orchestration = orchestrator.create_or_get_orchestration(
        parent_thread_id="owned-parent",
        parent_generation_id="owned-generation",
        root_objective="Owned work",
        model_ref="provider:model",
        approval_mode="block",
        runtime_surface="normal_chat",
        orchestration_version=2,
    )
    monkeypatch.setattr(
        agent_tool,
        "_runtime_context",
        lambda: {"thread_id": "different-parent"},
    )

    payload = json.loads(
        agent_tool._agent_wait(orchestration_id=orchestration["id"])
    )

    assert payload["ok"] is False
    assert "another parent thread" in payload["message"]


def test_agent_wait_group_returns_ordered_terminal_results_and_events(
    tmp_path,
    monkeypatch,
    reload_for_data_dir,
):
    agent_tool, agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    import row_bot.agent_orchestrator as orchestrator

    orchestration = orchestrator.create_or_get_orchestration(
        parent_thread_id="parent-thread",
        parent_generation_id="group-generation",
        root_objective="Join the required group",
        model_ref="provider:model",
        approval_mode="block",
        runtime_surface="normal_chat",
        orchestration_version=2,
    )
    for run_id in ("first-run", "second-run"):
        agent_runs.create_agent_run(
            run_id=run_id,
            status="running",
            parent_thread_id="parent-thread",
            thread_id=f"thread-{run_id}",
            display_name=run_id,
        )
        orchestrator.register_member(orchestration["id"], run_id, required=True)
    agent_runs.finish_agent_run("second-run", "failed", error="Permanent failure")
    agent_runs.finish_agent_run("first-run", "completed", summary="First result")
    monkeypatch.setattr(
        agent_tool,
        "_runtime_context",
        lambda: {"thread_id": "parent-thread"},
    )

    payload = json.loads(
        agent_tool._agent_wait(
            orchestration_id=orchestration["id"],
            timeout_seconds=0,
        )
    )

    assert payload["ok"] is True
    assert [run["id"] for run in payload["runs"]] == ["first-run", "second-run"]
    assert [run["status"] for run in payload["runs"]] == ["completed", "failed"]
    assert payload["barrier_complete"] is True
    assert payload["timed_out"] is False
    assert payload["outstanding_run_ids"] == []
    assert len(payload["child_event_ids"]) == 2


def test_agent_wait_group_timeout_reports_outstanding_without_completion(
    tmp_path,
    monkeypatch,
    reload_for_data_dir,
):
    agent_tool, agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    import row_bot.agent_orchestrator as orchestrator

    orchestration = orchestrator.create_or_get_orchestration(
        parent_thread_id="parent-thread",
        parent_generation_id="timeout-generation",
        root_objective="Wait briefly",
        model_ref="provider:model",
        approval_mode="block",
        runtime_surface="normal_chat",
        orchestration_version=2,
    )
    agent_runs.create_agent_run(
        run_id="slow-run",
        status="running",
        parent_thread_id="parent-thread",
        thread_id="thread-slow-run",
    )
    orchestrator.register_member(orchestration["id"], "slow-run", required=True)
    monkeypatch.setattr(
        agent_tool,
        "_runtime_context",
        lambda: {"thread_id": "parent-thread"},
    )

    payload = json.loads(
        agent_tool._agent_wait(
            orchestration_id=orchestration["id"],
            timeout_seconds=0,
        )
    )

    assert payload["ok"] is True
    assert payload["barrier_complete"] is False
    assert payload["timed_out"] is True
    assert payload["outstanding_run_ids"] == ["slow-run"]
    assert payload["child_event_ids"] == []


def test_delegate_work_wait_timeout_message_is_explicit(tmp_path, monkeypatch, reload_for_data_dir):
    agent_tool, _agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)

    def fake_spawn(objective, **kwargs):
        return {
            "id": "run-timeout",
            "kind": "subagent",
            "status": "running",
            "display_name": "Slow Agent",
        }

    monkeypatch.setattr(agent_tool.agent_runner, "spawn_agent_run", fake_spawn)

    payload = json.loads(agent_tool._delegate_work(
        objective="Do slow work.",
        parent_thread_id="parent-thread",
        wait=True,
        timeout_seconds=0.01,
    ))

    assert payload["message"] == "Child Agent is still running after the wait timeout."


@pytest.mark.parametrize(("profile", "holder", "waits"), [
    ("worker", "this turn", False), ("worker", "this turn, not in the folder yet", False), ("review", "this turn", True), ("worker", "another chat", True), ("worker", "", True)])
def test_a_turn_never_waits_for_a_helper_that_needs_its_own_folder(
        tmp_path, monkeypatch, reload_for_data_dir, profile, holder, waits):
    """A turn that uses the folder is its writer until it ends, and may take it while it waits. Its helper starts then, and the result comes back to the chat."""
    from threading import Event

    from row_bot import threads
    from row_bot.application.conversation_writer import hold_folder, writer_run
    from row_bot.developer import storage

    agent_tool, agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    folder = tmp_path / "garden"
    folder.mkdir()
    workspace = storage.add_or_update_local_workspace(str(folder))
    chat, other = (threads.create_thread(name, developer_workspace_id=workspace.id) for name in ("Garden", "Other"))
    monkeypatch.setattr(agent_tool, "_runtime_context", lambda: {"thread_id": chat, "generation_id": "turn-1"})
    started = []
    monkeypatch.setattr(agent_tool.agent_runner, "spawn_agent_run", lambda objective, **given: started.append(given) or {
        "id": "helper", "status": "completed" if given["wait"] else "queued"})

    def delegate():
        return json.loads(agent_tool._delegate_work(objective="Write a summary.", profile=profile, wait=True))

    if holder:
        with writer_run(other if holder == "another chat" else chat, workspace.id, "turn-1", Event()) as turn:
            assert "not in the folder" in holder or hold_folder(turn)
            answer = delegate()
    else:
        answer = delegate()

    assert answer["ok"] and started[0]["wait"] is waits
    assert bool(started[0]["orchestration_id"]) is not waits  # In a group, its end brings the result to the chat.
    assert answer["message"].startswith("Child Agent completed." if waits else "Child Agent started.")


def test_agent_status_profiles_and_profile_save(tmp_path, monkeypatch, reload_for_data_dir):
    agent_tool, agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)

    run = agent_runs.create_agent_run(
        run_id="status-run",
        kind="subagent",
        status="completed",
        parent_thread_id="parent-thread",
        thread_id="child-thread",
        display_name="Status Run",
        profile_id="quality_reviewer",
        summary="Looks good.",
    )
    agent_runs.append_agent_event(run["id"], "summary.updated", {"summary": "Looks good."})
    agent_runs.append_agent_parent_message(run["id"], "Prefer concise evidence.")

    status_payload = json.loads(agent_tool._agent_status(
        run_id="status-run",
        include_events=True,
    ))
    assert status_payload["ok"] is True
    assert status_payload["run"]["status"] == "completed"
    assert status_payload["run"]["parent_message_count"] == 1
    assert status_payload["run"]["latest_parent_message"] == "Prefer concise evidence."
    assert any(event["type"] == "summary.updated" for event in status_payload["events"])

    list_payload = json.loads(agent_tool._agent_status(parent_thread_id="parent-thread"))
    assert [item["id"] for item in list_payload["runs"]] == ["status-run"]

    profiles_payload = json.loads(agent_tool._agent_profiles(query="review"))
    assert any(profile["slug"] == "review" for profile in profiles_payload["profiles"])
    assert all(profile["slug"] != "quality_reviewer" for profile in profiles_payload["profiles"])
    quality_profile = next(
        profile for profile in profiles_payload["profiles"]
        if profile["slug"] == "review"
    )
    assert quality_profile["capability"] == "read_only"

    saved_payload = json.loads(agent_tool._agent_profile_save(
        slug="release_reviewer",
        display_name="Release Reviewer",
        description="Review releases.",
        when_to_use="Before shipping.",
        instructions="Review release risk.",
        skills=["release_notes"],
    ))
    assert saved_payload["ok"] is True
    assert saved_payload["profile"]["slug"] == "release_reviewer"
    assert saved_payload["profile"]["skills"] == ["release_notes"]


def test_agent_promote_creates_profile_and_disabled_workflow(tmp_path, monkeypatch, reload_for_data_dir):
    agent_tool, agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    import row_bot.tasks as tasks

    run = agent_runs.create_agent_run(
        run_id="promote-run",
        kind="subagent",
        status="completed",
        display_name="Release Check",
        prompt="Review the release checklist.",
        context_summary="Changed files: release.py",
        profile_id="quality_reviewer",
        model_override="",
        tools_override=["filesystem"],
        skills_override=["release_notes"],
        approval_mode="approve",
        summary="Release checklist passed.",
    )

    profile_payload = json.loads(agent_tool._agent_promote(run["id"], target="profile"))
    assert profile_payload["ok"] is True
    assert profile_payload["profile"]["slug"] == "promoted_promote_run"

    workflow_payload = json.loads(agent_tool._agent_promote(run["id"], target="workflow"))
    assert workflow_payload["ok"] is True
    workflow = workflow_payload["workflow"]
    task = tasks.get_task(workflow["id"])

    assert workflow["enabled"] is False
    assert task["enabled"] is False
    assert task["agent_profile_id"] == "builtin:review"
    assert task["tools_override"] is None
    assert task["skills_override"] is None
    assert task["safety_mode"] == "approve"
    assert "Review the release checklist." in task["prompts"][0]
    assert "Release checklist passed." in task["prompts"][0]


def test_agent_message_records_parent_steering_for_nonterminal_run(tmp_path, monkeypatch, reload_for_data_dir):
    agent_tool, agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    queued = agent_runs.create_agent_run(
        run_id="queued-message",
        kind="subagent",
        status="queued",
        display_name="Queued Message",
    )

    payload = json.loads(agent_tool._agent_message(
        queued["id"],
        "Prefer the smaller refactor.",
    ))

    assert payload["ok"] is True
    assert payload["run"]["status_message"] == "Parent message queued"
    events = agent_runs.get_agent_events(queued["id"])
    assert events[-2]["type"] == "parent.message"
    assert events[-2]["payload_json"]["message"] == "Prefer the smaller refactor."

    agent_runs.finish_agent_run(queued["id"], "completed", summary="Done")
    terminal = json.loads(agent_tool._agent_message(queued["id"], "Too late"))
    assert terminal["ok"] is False
    assert "cannot be steered" in terminal["message"]


def test_delegate_work_takes_its_parent_from_the_running_turn_not_from_the_model(tmp_path, monkeypatch, reload_for_data_dir):
    """The parent thread, run and orchestration are runtime facts; the model can't name or forge them (WP D1)."""
    agent_tool, _agent_runs = _fresh_agent_tool_modules(tmp_path, monkeypatch, reload_for_data_dir)
    calls = {}

    def fake_spawn(objective, **kwargs):
        calls.update(kwargs)
        return {"id": "run-1", "status": "completed", "parent_thread_id": kwargs["parent_thread_id"]}

    monkeypatch.setattr(agent_tool.agent_runner, "spawn_agent_run", fake_spawn)
    monkeypatch.setattr(agent_tool, "_runtime_context", lambda: {
        "thread_id": "parent-thread", "agent_run_id": "parent-run", "generation_id": "turn-1",
    })
    delegate = next(tool for tool in agent_tool.AgentsTool().as_langchain_tools() if tool.name == "delegate_work")

    payload = json.loads(delegate.invoke({
        "objective": "Check the numbers.",
        "wait": True,
        "parent_thread_id": "someone-elses-thread",
        "parent_run_id": "forged-run",
        "orchestration_id": "forged-orchestration",
        "parent_message_id": "forged-message",
    }))

    assert payload["ok"] is True
    assert calls["parent_thread_id"] == "parent-thread"
    assert calls["parent_run_id"] == "parent-run"
    assert calls["orchestration_id"] == "" and calls["parent_message_id"] == ""
