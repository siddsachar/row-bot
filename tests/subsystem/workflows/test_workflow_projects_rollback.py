"""5.6 Projects P7 rollback: a 5.5.x build (which the launcher may go back to by itself) still lists, opens, edits,
makes and runs workflows in a tasks.db that today's code saved project workflows into.

P7 adds one column, ``tasks.chat_project_id TEXT DEFAULT ''``. 5.5.x reads task rows with ``SELECT *`` and builds its
wire views (``extra="forbid"``) from named fields only, so the extra key must never reach one; its inserts name their
columns, so the new column needs its default. What 5.5.x does is copied below from the v5.5.2 tag, not imported from
today's code."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime
from typing import Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field

pytestmark = pytest.mark.subsystem


# v5.5.2 src/row_bot/tasks.py: list_tasks(), and the columns _row_to_dict() JSON-decodes.
_LIST_5_5 = ("SELECT t.*, "
             "(SELECT r.status FROM task_runs r WHERE r.task_id = t.id "
             " ORDER BY r.started_at DESC LIMIT 1) AS last_status "
             "FROM tasks t ORDER BY t.sort_order, t.created_at")
_JSON_5_5 = {"prompts": None, "allowed_commands": "[]", "allowed_recipients": "[]", "always_ask": "[]"}
_JSON_OR_NONE_5_5 = ("skills_override", "trigger", "tools_override", "channels")

# v5.5.2 src/row_bot/tasks.py: iter_task_summary_snapshot(), the workflow list's read (run digests left out).
_SUMMARY_5_5 = (
    "SELECT t.id, substr(t.name, 1, 256) AS name, substr(t.description, 1, 2048) AS description, "
    "substr(t.icon, 1, 32) AS icon, t.enabled, t.notify_only, "
    "substr(t.agent_profile_id, 1, 128) AS agent_profile_id, substr(t.safety_mode, 1, 32) AS safety_mode, "
    "CASE WHEN json_valid(t.steps) AND json_type(t.steps)='array' "
    "AND json_array_length(t.steps)>0 THEN json_array_length(t.steps) "
    "WHEN json_valid(t.prompts) AND json_type(t.prompts)='array' "
    "THEN json_array_length(t.prompts) ELSE 0 END AS step_count, "
    "substr(t.schedule, 1, 256) AS schedule, substr(t.at, 1, 80) AS at, "
    "substr(t.last_run, 1, 80) AS last_run, t.persistent_thread_id, "
    "substr(COALESCE(t.timezone, ''), 1, 64) AS timezone, "
    "substr(COALESCE(t.disabled_reason, ''), 1, 32) AS disabled_reason, "
    "(SELECT substr(r.status, 1, 80) FROM task_runs r WHERE r.task_id=t.id "
    "ORDER BY r.started_at DESC, r.id DESC LIMIT 1) AS last_status "
    "FROM tasks t ORDER BY t.sort_order, t.created_at, t.id")


# v5.5.2 src/row_bot/api/v1/schemas.py: WireModel refuses any key it does not name.
class _Wire55(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _TaskSummary55(_Wire55):
    id: str
    name: str = Field(max_length=256)
    description: str = Field(max_length=2048)
    icon: str = Field(max_length=32)
    enabled: bool
    notify_only: bool
    step_count: int = Field(ge=0)
    schedule: str | None = Field(max_length=256)
    at: str | None = Field(max_length=80)
    last_run: str | None = Field(max_length=80)
    last_status: str | None = Field(max_length=80)
    conversation_id: str | None
    agent_profile_id: str = Field(max_length=128)
    approval_mode: str = Field(max_length=64)
    disabled_reason: Literal["", "failures"] = ""


class _TaskEditableFields55(_Wire55):
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(max_length=4096)
    icon: str = Field(max_length=32)
    prompts: list[str] = Field(max_length=100)
    enabled: bool
    schedule: str | None = Field(max_length=256)
    at: str | None = Field(max_length=80)
    notify_only: bool
    notify_label: str = Field(max_length=4096)
    channels: list[str] | None = Field(max_length=32)
    timezone: str | None = Field(default=None, max_length=64)


def _row_to_dict_5_5(row: sqlite3.Row) -> dict:
    task = dict(row)
    for column, empty in _JSON_5_5.items():
        task[column] = json.loads(task[column] if empty is None else task.get(column) or empty)
    for column in _JSON_OR_NONE_5_5:
        task[column] = json.loads(task[column]) if task.get(column) else None
    for column in ("notify_only", "delete_after_run", "enabled"):
        task[column] = bool(task.get(column))
    return task


def _summary_5_5(row: dict) -> _TaskSummary55:
    """v5.5.2 task_views.list_saved_tasks(): the item is built from these named fields."""
    return _TaskSummary55(
        id=row["id"], name=row["name"] or "Untitled task", description=row["description"] or "",
        icon=row["icon"] or "", enabled=bool(row["enabled"]), notify_only=bool(row["notify_only"]),
        step_count=row["step_count"], schedule=row["schedule"] or None, at=row["at"] or None,
        last_run=row["last_run"] or None, last_status=row["last_status"] or None,
        conversation_id=row["persistent_thread_id"], agent_profile_id=row["agent_profile_id"] or "default",
        approval_mode=row["safety_mode"] or "approve",
        disabled_reason="failures" if row.get("disabled_reason") == "failures" else "")


def _editable_5_5(task: dict) -> _TaskEditableFields55:
    """v5.5.2 application/task_controls._snapshot(): the editor's fields, by name."""
    return _TaskEditableFields55(
        name=task["name"], description=task.get("description") or "", icon=task.get("icon") or "",
        prompts=list(task.get("prompts") or ()), enabled=bool(task.get("enabled")), schedule=task.get("schedule"),
        at=task.get("at"), notify_only=bool(task.get("notify_only")), notify_label=task.get("notify_label") or "",
        channels=None if task.get("channels") is None else list(task["channels"]),
        timezone=task.get("timezone") or None)


def _revision_5_5(row: sqlite3.Row) -> str:
    """v5.5.2 tasks._task_row_revision(): the editor's revision is the whole stored row."""
    return hashlib.sha256(
        json.dumps(dict(row), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def _create_5_5(conn: sqlite3.Connection, name: str) -> str:
    """v5.5.2 tasks.create_task(): its insert names its columns."""
    task_id = uuid.uuid4().hex[:12]
    conn.execute(
        "INSERT INTO tasks "
        "(id, name, description, icon, prompts, schedule, at, notify_only, "
        "notify_label, delivery_channel, delivery_target, model_override, "
        "persistent_thread_id, delete_after_run, created_at, enabled, skills_override, "
        "steps, safety_mode, concurrency_group, trigger, tools_override, channels, "
        "advanced_mode, agent_profile_id, profile_migration_status, "
        "profile_migration_note, profile_migration_snapshot_json, timezone, "
        "workspace_id, workspace_name, missed_runs, always_ask) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
        "?, ?, ?, ?, ?)",
        (task_id, name, "", "⚡", json.dumps(["Brief me."]), None, None, 0, "", None, None, None, None, 0,
         datetime.now().isoformat(), 0, None, "[]", None, None, None, None, None, 0, "", "", "", "{}", "",
         "", "", "skip", "[]"))
    return task_id


def _run_5_5(conn: sqlite3.Connection, task: dict) -> str:
    """v5.5.2 tasks._record_run_start() then _finish_run(): the run record, by named columns."""
    run_id = uuid.uuid4().hex[:12]
    conn.execute(
        "INSERT INTO task_runs (id, task_id, thread_id, started_at, "
        "status, steps_total, steps_done, task_name, task_icon, late_for) "
        "VALUES (?, ?, ?, ?, 'running', ?, 0, ?, ?, ?)",
        (run_id, task["id"], "thread-5-5", datetime.now().isoformat(), 1, task["name"], task["icon"], ""))
    conn.execute("UPDATE task_runs SET status = ?, status_message = ?, finished_at = ? WHERE id = ?",
                 ("completed", "", datetime.now().isoformat(), run_id))
    conn.execute("UPDATE task_runs SET steps_done = steps_total WHERE id = ?", (run_id,))
    return run_id


@pytest.fixture
def tasks_db(tmp_path, monkeypatch, reload_for_data_dir):
    tasks, _threads = reload_for_data_dir(tmp_path / "data", "row_bot.tasks", "row_bot.threads")
    monkeypatch.setattr(tasks, "_canonicalize_workflow_model_override", lambda value: value)
    monkeypatch.setattr(tasks, "_canonicalize_agent_profile_reference", lambda value: value)
    from row_bot import chat_projects
    from row_bot.application import task_controls

    monkeypatch.setattr(task_controls, "tasks", tasks)
    return tasks, chat_projects, task_controls


def test_a_5_5_build_still_lists_edits_and_runs_workflows_saved_in_a_project(tasks_db):
    tasks, chat_projects, controls = tasks_db
    writing = chat_projects.create_project("Writing")["id"]
    reminder = tasks.create_task("Stretch", prompts=[], notify_only=True, notify_label="Time to stretch.",
                                 enabled=False, chat_project_id=writing)
    scheduled = tasks.create_task("Morning notes", prompts=["Summarise yesterday's notes"],
                                  schedule="daily:08:00", chat_project_id=writing)
    plain = tasks.create_task("Daily news", prompts=["Brief me."], enabled=False)

    with closing(sqlite3.connect(tasks._DB_PATH)) as conn, conn:
        conn.row_factory = sqlite3.Row
        # Listing: every workflow, with its fields, decodes as 5.5.x decodes it.
        listed = {task["id"]: task for task in map(_row_to_dict_5_5, conn.execute(_LIST_5_5))}
        assert set(listed) == {reminder, scheduled, plain}
        assert (listed[reminder]["name"], listed[reminder]["notify_only"], listed[reminder]["enabled"],
                listed[reminder]["notify_label"]) == ("Stretch", True, False, "Time to stretch.")
        assert (listed[scheduled]["prompts"], listed[scheduled]["schedule"]) == \
            (["Summarise yesterday's notes"], "daily:08:00")
        # The workflow list and the editor build their wire views by name: no key a 5.5.x view would refuse.
        summaries = {row["id"]: _summary_5_5(dict(row)) for row in conn.execute(_SUMMARY_5_5)}
        assert [summaries[key].name for key in (reminder, scheduled, plain)] == \
            ["Stretch", "Morning notes", "Daily news"]
        assert summaries[scheduled].step_count == 1 and summaries[reminder].notify_only
        for task in listed.values():
            assert _editable_5_5(task).name == task["name"]

        # Editing: 5.5.x checks the whole row's revision, then saves the name by itself.
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (scheduled,)).fetchone()
        revision = _revision_5_5(row)
        assert _revision_5_5(conn.execute("SELECT * FROM tasks WHERE id = ?", (scheduled,)).fetchone()) == revision
        conn.execute("UPDATE tasks SET name = ? WHERE id = ?", ("Evening notes", scheduled))
        # Making a workflow, and running one: inserts that name their columns.
        made = _create_5_5(conn, "Made in 5.5")
        run = _run_5_5(conn, listed[reminder])

    # Back on today's code: the project workflows still name their project, and nothing 5.5.x did is lost.
    by_id = {task["id"]: task for task in tasks.list_tasks()}
    assert {key: by_id[key]["chat_project_id"] for key in (reminder, scheduled, plain, made)} == \
        {reminder: writing, scheduled: writing, plain: "", made: ""}
    assert by_id[scheduled]["name"] == "Evening notes"
    assert controls.get_task_editor(scheduled).fields.chat_project_id == writing
    assert [(item["id"], item["status"]) for item in tasks.get_run_history(reminder)] == [(run, "completed")]
