"""5.6 Projects P7: a workflow can belong to a project. Its runs land in the project's chats and get the project's
instructions; the workflow's own model wins over the project's default. Nothing is run past the start of a turn."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.subsystem


@pytest.fixture
def setup(tmp_path, monkeypatch, reload_for_data_dir):
    tasks, threads = reload_for_data_dir(tmp_path / "data", "row_bot.tasks", "row_bot.threads")
    monkeypatch.setattr(tasks, "_canonicalize_workflow_model_override", lambda value: value)
    monkeypatch.setattr(tasks, "_canonicalize_agent_profile_reference", lambda value: value)
    from row_bot import chat_projects, workflow_turns
    from row_bot.application import task_controls

    monkeypatch.setattr(task_controls, "tasks", tasks)
    started: list[str] = []
    # Only where the run's turn happens is under test, not the turn itself.
    monkeypatch.setattr(workflow_turns, "start",
                        lambda task, thread_id, run_id, trigger="Run": started.append(thread_id))
    writing = chat_projects.create_project(
        "Writing", instructions="Answer in British English, under 100 words.",
        defaults={"model_ref": "ollama:qwen3.8:27b"})
    return SimpleNamespace(tasks=tasks, threads=threads, projects=chat_projects, controls=task_controls,
                           writing=writing, started=started)


def _fields(**changes):
    from row_bot.application.task_controls import TaskEditableFields

    return replace(TaskEditableFields(
        name="Morning notes", description="", icon="", prompts=("Summarise yesterday's notes",), enabled=False,
        schedule=None, at=None, notify_only=False, notify_label="", channels=None), **changes)


def _create(setup, **changes):
    return setup.controls.create_saved_task(_fields(**changes), stable_task_id="wf-1", validate=lambda: None).task


def _run(setup, task_id: str) -> str:
    tasks = setup.tasks
    thread_id = tasks._prepare_task_thread(tasks.get_task(task_id))
    tasks.run_task_background(task_id, thread_id, [])
    return thread_id


def test_a_run_lands_in_the_workflows_project_and_gets_its_instructions(setup):
    from row_bot.chat_project_prompt import block_for

    task = _create(setup, chat_project_id=setup.writing["id"])
    assert task.fields.chat_project_id == setup.writing["id"]

    thread_id = _run(setup, task.id)

    assert setup.started == [thread_id]
    assert setup.projects.project_of(thread_id) == setup.writing["id"]
    assert setup.projects.chats_in(setup.writing["id"]) == [thread_id]
    block = block_for(thread_id, context_window=32_768).text
    assert 'project "Writing"' in block and "Answer in British English, under 100 words." in block
    # The next run is a turn in the same conversation, still in the project.
    assert _run(setup, task.id) == thread_id and setup.projects.project_of(thread_id) == setup.writing["id"]


def test_a_workflow_outside_projects_runs_as_before(setup):
    from row_bot.chat_project_prompt import block_for

    thread_id = _run(setup, _create(setup).id)

    assert setup.projects.project_of(thread_id) == ""
    assert block_for(thread_id, context_window=32_768).text == ""
    assert setup.threads._get_thread_model_override(thread_id) == ""


def test_the_workflows_own_model_wins_over_the_projects_default(setup):
    own = setup.tasks.create_task("Own model", prompts=["Go"], model_override="openai:gpt-5.5",
                                  chat_project_id=setup.writing["id"])
    inherits = setup.tasks.create_task("No model", prompts=["Go"], chat_project_id=setup.writing["id"])

    assert setup.threads._get_thread_model_override(_run(setup, own)) == "openai:gpt-5.5"
    assert setup.threads._get_thread_model_override(_run(setup, inherits)) == "ollama:qwen3.8:27b"


def test_choosing_a_project_moves_a_workflows_conversation_and_no_project_moves_it_out(setup):
    task = _create(setup)
    thread_id = _run(setup, task.id)
    task = setup.controls.get_task_editor(task.id)

    moved = setup.controls.update_saved_task(task.id, replace(task.fields, chat_project_id=setup.writing["id"]),
                                             expected_revision=task.revision, validate=lambda: None).task
    assert moved.fields.chat_project_id == setup.writing["id"]
    assert setup.projects.project_of(thread_id) == setup.writing["id"]

    out = setup.controls.update_saved_task(task.id, replace(moved.fields, chat_project_id=""),
                                           expected_revision=moved.revision, validate=lambda: None).task
    assert out.fields.chat_project_id == ""
    assert setup.projects.project_of(thread_id) == ""


def test_moving_a_workflows_chat_in_the_app_moves_the_workflow(setup):
    garden = setup.projects.create_project("Garden")
    task = _create(setup, chat_project_id=setup.writing["id"])
    thread_id = _run(setup, task.id)

    setup.projects.move_conversations([thread_id], garden["id"])

    assert setup.controls.get_task_editor(task.id).fields.chat_project_id == garden["id"]
    assert _run(setup, task.id) == thread_id and setup.projects.project_of(thread_id) == garden["id"]


def test_a_workflow_is_put_only_in_an_open_project_but_keeps_one_archived_since(setup):
    from row_bot.application.task_controls import TaskControlError

    archived = setup.projects.create_project("Old")
    setup.projects.update_project(archived["id"], expected_revision=archived["revision"], archived=True)
    with pytest.raises(TaskControlError) as refused:
        _create(setup, chat_project_id=archived["id"])
    assert refused.value.code == "project_archived"
    with pytest.raises(TaskControlError) as missing:
        _create(setup, chat_project_id="no-such-project")
    assert missing.value.code == "not_found"

    task = _create(setup, chat_project_id=setup.writing["id"])
    current = setup.projects.get_project(setup.writing["id"])
    setup.projects.update_project(current["id"], expected_revision=current["revision"], archived=True)
    renamed = setup.controls.update_saved_task(task.id, replace(task.fields, name="Evening notes"),
                                               expected_revision=task.revision, validate=lambda: None).task
    assert renamed.fields.chat_project_id == setup.writing["id"]
    # Its conversation still starts in the archived project: everything in it is kept.
    assert setup.projects.project_of(_run(setup, task.id)) == setup.writing["id"]


def test_a_deleted_projects_workflow_runs_outside_projects(setup):
    task = _create(setup, chat_project_id=setup.writing["id"])
    setup.projects.hold_deletion(setup.writing["id"])

    assert setup.controls.get_task_editor(task.id).fields.chat_project_id == ""
    thread_id = _run(setup, task.id)
    assert setup.projects.project_of(thread_id) == ""
    from row_bot.chat_project_prompt import block_for

    assert block_for(thread_id, context_window=32_768).text == ""


def test_a_copy_of_a_workflow_is_in_the_same_project(setup):
    task = _create(setup, chat_project_id=setup.writing["id"])

    copy = setup.tasks.duplicate_task(task.id)

    assert setup.controls.get_task_editor(copy).fields.chat_project_id == setup.writing["id"]


def test_a_workflow_made_in_a_project_chat_joins_the_project(setup, monkeypatch):
    import row_bot.agent as agent
    from row_bot.tools import task_tool

    monkeypatch.setattr(task_tool, "tasks_db", setup.tasks)
    create = {tool.name: tool for tool in task_tool.TaskTool().as_langchain_tools()}["task_create"]
    setup.threads.create_thread("Essay plan", thread_id="chat-in-writing", seed_default_skills=False,
                                chat_project_id=setup.writing["id"])
    setup.threads.create_thread("Plain chat", thread_id="chat-plain", seed_default_skills=False)

    monkeypatch.setattr(agent, "get_active_runtime_context", lambda: {"thread_id": "chat-in-writing"})
    reply = create.invoke({"name": "Daily outline", "schedule": "daily:08:00", "prompts": ["Outline today's essay."]})
    monkeypatch.setattr(agent, "get_active_runtime_context", lambda: {"thread_id": "chat-plain"})
    plain = create.invoke({"name": "Daily news", "schedule": "daily:08:00", "prompts": ["Brief me."]})

    assert "  Project: Writing (its runs follow the project's instructions)" in reply.splitlines()
    assert "Project:" not in plain
    made = {task["name"]: task for task in setup.tasks.list_tasks()}
    assert made["Daily outline"]["chat_project_id"] == setup.writing["id"]
    assert made["Daily news"]["chat_project_id"] == ""


def test_the_workflow_list_names_the_project_its_runs_land_in(setup):
    from row_bot.task_views import list_saved_tasks

    garden = setup.projects.create_project("Garden")
    task = _create(setup, chat_project_id=setup.writing["id"])
    assert [(item.id, item.project_name) for item in list_saved_tasks().items] == [(task.id, "Writing")]

    # Once it has a chat, the chat's project is the one named: a move in the app shows at once.
    thread_id = _run(setup, task.id)
    setup.projects.move_conversations([thread_id], garden["id"])
    assert [item.project_name for item in list_saved_tasks().items] == ["Garden"]

    setup.projects.move_conversations([thread_id], "")
    assert [item.project_name for item in list_saved_tasks().items] == [""]
