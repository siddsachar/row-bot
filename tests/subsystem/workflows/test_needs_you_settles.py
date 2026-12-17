"""A workflow whose run failed leaves Needs you once the person has dealt with it: dismissed there, or carried
on in its chat. Its run history still says it failed, and a newer run that fails brings it back."""
# ruff: noqa: F811 -- shared isolated fixtures.
from __future__ import annotations

from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage

from row_bot.application import client_monitor
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream
from tests.subsystem.client_protocol.test_protocol_application import _client, _command, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem


def _failed_run(tasks, task_id: str, thread_id: str, started_at: str) -> str:
    run_id = f"run-{task_id}-{started_at[:10]}"
    conn = tasks._get_conn()
    try:
        conn.execute("INSERT INTO task_runs (id, task_id, thread_id, started_at, finished_at, status, notice) "
                     "VALUES (?, ?, ?, ?, ?, 'failed', 'The run didn''t finish.')",
                     (run_id, task_id, thread_id, started_at, started_at))
        conn.commit()
    finally:
        conn.close()
    return run_id


def _needs_you(monkeypatch) -> list[str]:
    monkeypatch.setattr(client_monitor, "_health_problems", lambda: [])
    return [p["id"] for p in client_monitor.read_attention(include_update=False)["problems"]
            if p["id"].startswith("workflow:")]


def _statuses(tasks, task_id: str) -> list[str]:
    conn = tasks._get_conn()
    try:
        return [row[0] for row in conn.execute(
            "SELECT status FROM task_runs WHERE task_id=? ORDER BY started_at", (task_id,))]
    finally:
        conn.close()


def test_a_dismissed_failure_leaves_needs_you_until_a_newer_run_fails(service, monkeypatch):
    from row_bot import tasks

    task_id = tasks.create_task("Release kit", prompts=["Draft the release notes."], schedule="daily:13:00")
    _failed_run(tasks, task_id, "thread-1", "2026-12-15T13:00:00")
    assert _needs_you(monkeypatch) == [f"workflow:{task_id}"]
    with _client(service) as client:
        _, headers = bootstrap(client)
        dismissed = client.delete(f"/api/v1/monitor/workflow-failures/{task_id}", headers=headers)
        assert dismissed.status_code == 200, dismissed.text
        assert dismissed.json() == {"dismissed": True}
        assert _needs_you(monkeypatch) == []
        # Nothing more to dismiss; the history still says how the run ended.
        assert client.delete(f"/api/v1/monitor/workflow-failures/{task_id}", headers=headers).json() == {
            "dismissed": False}
    assert _statuses(tasks, task_id) == ["failed"]
    _failed_run(tasks, task_id, "thread-1", "2026-12-16T13:00:00")
    assert _needs_you(monkeypatch) == [f"workflow:{task_id}"]


def test_carrying_a_failed_run_on_in_its_chat_settles_it(service, monkeypatch):
    from row_bot import tasks

    fake = ScriptedAgentStream((("token", "Done now."), CheckpointCommit((AIMessage(id="carried-on", content="Done now."),),
                                                                          "carried-on"), ("done", None)))
    service.stream_factory = fake.stream
    task_id = tasks.create_task("X to Reddit drafts", prompts=["Turn posts into drafts."], schedule="daily:13:00")
    other = tasks.create_task("Tutorials", prompts=["Share the tutorials."], schedule="daily:13:30")
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _command(client, headers, "conversation.create", {"title": "X to Reddit drafts"}).json()[
            "conversation_id"]
        _failed_run(tasks, task_id, conversation, "2026-12-15T13:00:00")
        _failed_run(tasks, other, "thread-other", "2026-12-15T13:30:00")
        assert sorted(_needs_you(monkeypatch)) == sorted([f"workflow:{task_id}", f"workflow:{other}"])
        submitted = _command(client, headers, "conversation.submit", {
            "submission_id": str(uuid4()), "text": "Carry on from where it stopped",
            "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"}}, target=conversation)
        assert submitted.status_code == 202, submitted.text
        assert service.registry.get(submitted.json()["execution_id"]).producer_done.wait(5)
    # Only the workflow whose chat went on leaves the list.
    assert _needs_you(monkeypatch) == [f"workflow:{other}"]
    assert _statuses(tasks, task_id) == ["failed"]


def test_a_task_database_from_before_this_keeps_its_failed_run_listed_and_can_dismiss_it(
        tmp_path, monkeypatch, reload_for_data_dir):
    """An older profile's runs gain the settled time unset: what needed the person still does, until dealt with."""
    import sqlite3

    data = tmp_path / "data"
    data.mkdir()
    with sqlite3.connect(data / "tasks.db") as conn:
        conn.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, name TEXT NOT NULL, prompts TEXT NOT NULL, "
                     "created_at TEXT NOT NULL, enabled INTEGER DEFAULT 1)")
        conn.execute("CREATE TABLE task_runs (id TEXT PRIMARY KEY, task_id TEXT NOT NULL, thread_id TEXT NOT NULL, "
                     "started_at TEXT NOT NULL, finished_at TEXT, status TEXT DEFAULT 'running')")
        conn.execute("INSERT INTO tasks (id, name, prompts, created_at) "
                     "VALUES ('oldtask', 'Release kit', '[\"hello\"]', '2026-01-01T00:00:00')")
        conn.execute("INSERT INTO task_runs VALUES ('oldrun', 'oldtask', 'thread-1', '2026-12-15T13:00:00', "
                     "'2026-12-15T13:02:36', 'failed')")
    (tasks,) = reload_for_data_dir(data, "row_bot.tasks")

    assert _needs_you(monkeypatch) == ["workflow:oldtask"]
    assert tasks.settle_failed_run(task_id="oldtask") is True
    assert _needs_you(monkeypatch) == []
    assert _statuses(tasks, "oldtask") == ["failed"]
