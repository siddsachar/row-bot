"""A workflow that runs every so many hours or minutes counts from its last run, or from when it was made (U31).

It counted from each start of Row-Bot, so on a computer that is off at night "every 24 hours" never ran, and the list
said it wasn't scheduled. Every clock here is fixed or a day away: nothing sleeps and no job fires.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from tests.fixtures.tasks import fresh_tasks_module

pytestmark = pytest.mark.subsystem

MADE = datetime(2026, 3, 2, 20, 0).astimezone()  # A Monday evening.


@pytest.fixture
def tasks(tmp_path, reload_for_data_dir):
    module = fresh_tasks_module(tmp_path, reload_for_data_dir)
    yield module
    if module._scheduler is not None:
        module._scheduler.shutdown(wait=False)


def _saved(moment: datetime) -> str:
    """A time as a workflow stores it: the computer's local time, without an offset."""
    return moment.astimezone().replace(tzinfo=None).isoformat()


def _next(tasks, task: dict, now: datetime) -> datetime:
    """When the scheduler runs it next if Row-Bot starts at *now*; the list must say the same."""
    fire = tasks._build_trigger(task, now=now).get_next_fire_time(None, now)
    assert datetime.fromisoformat(tasks.estimate_next_run(task, now)) == fire.replace(microsecond=0)
    return fire


@pytest.mark.parametrize("schedule", ["interval:24", "interval_minutes:1440", "interval:12", "interval:6",
                                      "interval:4", "interval_minutes:300"])
def test_it_runs_on_a_computer_that_is_on_only_in_the_evenings(tasks, schedule):
    task = {"id": "w", "schedule": schedule, "enabled": True, "created_at": _saved(MADE), "last_run": None}
    evenings = set()
    for day in range(14):
        opened = MADE.replace(hour=18) + timedelta(days=day)
        now, closed = max(opened, MADE), opened.replace(hour=23)
        while (fire := _next(tasks, task, now)) <= closed:
            task["last_run"], now = _saved(fire), fire + timedelta(seconds=1)
            evenings.add(day)

    assert len(evenings) >= 13  # All but perhaps the first evening.


def test_opening_row_bot_again_doesnt_start_the_wait_again(tasks):
    task = {"id": "w", "schedule": "interval:4", "enabled": True, "created_at": _saved(MADE), "last_run": None}

    for hours in (0.5, 1, 2, 3.9):
        assert _next(tasks, task, MADE + timedelta(hours=hours)) == MADE + timedelta(hours=4)
    task["last_run"] = _saved(MADE + timedelta(hours=5))
    assert _next(tasks, task, MADE + timedelta(hours=6)) == MADE + timedelta(hours=9)


def test_after_a_long_pause_it_waits_for_one_next_time(tasks):
    task = {"id": "w", "schedule": "interval:4", "enabled": True, "created_at": _saved(MADE), "last_run": _saved(MADE)}
    now = MADE + timedelta(days=30, hours=1)

    assert _next(tasks, task, now) == MADE + timedelta(days=30, hours=4)


@pytest.mark.parametrize("known", [{"last_run": _saved(MADE + timedelta(days=400))}, {"created_at": ""}])
def test_a_clock_that_was_wrong_or_a_time_that_isnt_known_counts_from_now(tasks, known):
    task = {"id": "w", "schedule": "interval:24", "enabled": True, "created_at": _saved(MADE), "last_run": None, **known}

    assert _next(tasks, task, MADE + timedelta(hours=1)) == MADE + timedelta(hours=25)


@pytest.mark.parametrize("missed_runs,runs", [("skip", 0), ("run_once", 1)])
def test_a_first_run_missed_while_closed_follows_the_rule_of_any_missed_run(tasks, missed_runs, runs):
    task_id = tasks.create_task("Watch", prompts=["Look"], schedule="interval:24", missed_runs=missed_runs)
    made = datetime.fromisoformat(tasks.get_task(task_id)["created_at"]).astimezone()
    fired: list[tuple[str, str]] = []

    tasks.run_missed_runs(made + timedelta(hours=1), made + timedelta(days=5, hours=2),
                          fire=lambda *call: fired.append(call))

    # Five times fell while it was closed: at most the latest runs, once.
    assert fired == [(task_id, (made + timedelta(days=5)).isoformat(timespec="seconds"))] * runs


def test_a_run_moves_the_next_one_in_the_scheduler_too(tasks, monkeypatch):
    """A late run at start-up, or one the person starts, isn't followed by the one that was due anyway."""
    monkeypatch.setattr(tasks, "start_approval_monitor", lambda: None)
    task_id = tasks.create_task("Watch", prompts=["Look"], schedule="interval:24")
    tasks.start_task_scheduler()
    job = lambda: tasks._scheduler.get_job(tasks._job_id(task_id)).next_run_time  # noqa: E731
    made = datetime.fromisoformat(tasks.get_task(task_id)["created_at"]).astimezone()
    assert abs(job() - (made + timedelta(hours=24))) < timedelta(seconds=1)

    ran = datetime.now().astimezone() - timedelta(hours=3)
    tasks.update_task(task_id, last_run=_saved(ran))

    assert job() == ran + timedelta(hours=24)


def test_how_long_a_run_takes_doesnt_push_the_next_ones_back(tasks, monkeypatch):
    task_id = tasks.create_task("Watch", prompts=["Look"], schedule="interval:4")
    run_id = tasks._record_run_start(task_id, "chat", 1)
    started = tasks.read_task_run(run_id)["started_at"]
    tasks.update_task(task_id, last_run=started)
    later = datetime.now() + timedelta(hours=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return later.astimezone(tz) if tz else later

    monkeypatch.setattr(tasks, "datetime", Clock)
    tasks.after_run_finished(tasks.get_task(task_id), run_id, "chat", "completed", "", "", "")

    assert tasks.get_task(task_id)["last_run"] == started


def test_the_workflows_list_says_when_one_that_never_ran_runs_next(tasks):
    from row_bot import task_views

    task_id = tasks.create_task("Watch", prompts=["Look"], schedule="interval_minutes:1440")
    made = datetime.fromisoformat(tasks.get_task(task_id)["created_at"]).astimezone()

    [listed] = [item for item in task_views.list_saved_tasks(limit=50).items if item.id == task_id]

    assert datetime.fromisoformat(listed.next_run) == (made + timedelta(hours=24)).replace(microsecond=0)
