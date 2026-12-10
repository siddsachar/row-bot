"""B291: a reminder for an exact date and time is stored for that minute, in one call."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tests.fixtures.tasks import fresh_tasks_module

pytestmark = pytest.mark.subsystem


@pytest.fixture
def tool(tmp_path, monkeypatch, reload_for_data_dir):
    tasks = fresh_tasks_module(tmp_path, reload_for_data_dir)
    from row_bot.tools import task_tool

    monkeypatch.setattr(task_tool, "tasks_db", tasks)
    return tasks, task_tool


def _created_id(reply: str) -> str:
    return reply.split("ID: ")[1].split()[0]


def test_a_reminder_at_a_stated_time_fires_at_that_minute(tool):
    tasks, task_tool = tool
    when = (datetime.now() + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)

    reply = task_tool._task_create(name="Chase Ashgrove", run_at=when.strftime("%Y-%m-%dT%H:%M"))

    task = tasks.get_task(_created_id(reply))
    assert (task["at"], task["notify_only"], task.get("schedule")) == (when.isoformat(timespec="minutes"), True, None)
    assert tasks._build_trigger(task).run_date.replace(tzinfo=None) == when


def test_a_time_with_a_zone_is_stored_as_the_same_moment_in_local_time(tool):
    tasks, task_tool = tool
    moment = (datetime.now(timezone.utc) + timedelta(days=2)).replace(second=0, microsecond=0)

    reply = task_tool._task_create(name="Call", run_at=moment.isoformat())

    assert tasks.get_task(_created_id(reply))["at"] == moment.astimezone().replace(tzinfo=None).isoformat(
        timespec="minutes")


@pytest.mark.parametrize("value", ["2020-01-01T09:00", "tomorrow at nine"])
def test_a_past_or_unreadable_time_is_refused(tool, value):
    tasks, task_tool = tool

    reply = task_tool._task_create(name="Too late", run_at=value)

    assert reply.startswith("Error creating task: run_at")
    assert tasks.list_tasks() == []


def test_moving_a_reminder_changes_its_time_without_deleting_it(tool):
    tasks, task_tool = tool
    first = (datetime.now() + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    task_id = _created_id(task_tool._task_create(name="Chase", run_at=first.strftime("%Y-%m-%dT%H:%M")))
    later = first + timedelta(hours=2)

    reply = task_tool._task_update(task_id, run_at=later.strftime("%Y-%m-%dT%H:%M"))

    assert f"Fires at: {later.isoformat(timespec='minutes')}" in reply
    assert [task["id"] for task in tasks.list_tasks()] == [task_id]


def test_a_workflow_with_no_schedule_says_it_has_not_run(tool):
    """F12: a reply said a new workflow was running when it had only been saved to run by hand."""
    tasks, task_tool = tool

    reply = task_tool._task_create(name="Paper boat video", prompts=["Make a 10-second video of a paper boat."])

    task = tasks.get_task(_created_id(reply))
    assert (task.get("schedule"), task.get("at")) == (None, None)
    assert "hasn't run yet" in reply
    scheduled = task_tool._task_create(name="Daily", prompts=["Say hi."], schedule="daily:09:00")
    assert "Task created successfully." in scheduled and "hasn't run" not in scheduled


@pytest.mark.parametrize("target", ["", "default"])
def test_a_channel_that_isnt_here_is_named_with_the_ones_that_are(tool, monkeypatch, target):
    """F5′ (PawBench 227/233): "console" with no target was refused for its missing target, and the retry
    guessed again; the reply names the channels set up here and the empty choice, and nothing is made."""
    from row_bot.channels import registry
    from tests.fixtures.channels import FakeChannel

    tasks, task_tool = tool
    monkeypatch.setattr(registry, "_channels", {"telegram": FakeChannel(name="telegram")})

    reply = task_tool._task_create(name="Morning brief", prompts=["Brief me."], schedule="daily:08:00",
                                   delivery_channel="console", delivery_target=target)

    assert reply == ("Error creating task: There is no 'console' channel. Channels set up here: telegram. "
                     "Leave delivery_channel empty to show results in Row-Bot only.")
    assert tasks.list_tasks() == []
