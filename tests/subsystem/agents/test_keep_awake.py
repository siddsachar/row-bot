"""Keep going keeps the computer awake while a run is going and it is plugged in (5.6 K3).

The decision runs over the real goal store and the person's saved switch; the hold that would talk to the
operating system is a recording fake, and the power source is chosen by the test.
"""
from __future__ import annotations

import json
import sys

import pytest

from tests.fixtures.goals import goal_modules

pytestmark = pytest.mark.subsystem


class Recorded:
    def __init__(self) -> None:
        self.held: list[bool] = []

    def set(self, awake: bool) -> None:
        self.held.append(awake)


@pytest.fixture
def awake(tmp_path, reload_for_data_dir, monkeypatch):
    goals = goal_modules(tmp_path, reload_for_data_dir)
    from row_bot import keep_awake

    power = {"plugged_in": True}
    monkeypatch.setattr(keep_awake, "_plugged_in", lambda: power["plugged_in"])
    return goals, keep_awake, power, tmp_path / "data" / "user_config.json"


def test_it_holds_while_a_run_is_going_and_lets_go_once_none_is(awake):
    goals, keep_awake, _power, _saved = awake
    hold = Recorded()

    assert keep_awake.check_once(hold) is False  # no run: the computer sleeps as usual
    goal = goals.start_goal("thread-a", "Ship it once CI is green")
    assert keep_awake.check_once(hold) is True
    goals.set_goal_status(goal["id"], "waiting_approval", reason="Waiting for approval.", verdict="paused")
    assert keep_awake.check_once(hold) is True  # a phone can answer the approval: Row-Bot stays reachable
    goals.pause_goal("thread-a")  # handed back: nothing runs until the person presses Keep going
    assert keep_awake.check_once(hold) is False
    goals.resume_goal("thread-a")
    assert keep_awake.check_once(hold) is True
    goals.complete_goal("thread-a")
    assert keep_awake.check_once(hold) is False

    assert hold.held == [False, True, True, False, True, False]


def test_on_battery_or_with_the_switch_off_the_computer_sleeps_as_usual(awake):
    goals, keep_awake, power, saved = awake
    goals.start_goal("thread-a", "Tidy the photo library")
    hold = Recorded()

    power["plugged_in"] = False
    assert keep_awake.check_once(hold) is False
    power["plugged_in"] = True
    assert keep_awake.check_once(hold) is True

    saved.write_text(json.dumps({"keep_awake": False}), encoding="utf-8")
    assert keep_awake.check_once(hold) is False
    saved.write_text(json.dumps({"keep_awake": True}), encoding="utf-8")
    assert keep_awake.check_once(hold) is True


@pytest.mark.platform
@pytest.mark.skipif(sys.platform not in {"win32", "darwin"}, reason="Windows and macOS only")
def test_the_real_hold_keeps_the_system_awake_and_lets_it_sleep_again():
    from row_bot import keep_awake

    hold = keep_awake._hold_here()
    assert isinstance(keep_awake._plugged_in(), bool)
    hold.set(True)
    try:
        if sys.platform == "win32":
            assert hold.held is True
        else:
            assert hold.process is not None and hold.process.poll() is None  # caffeinate is running
    finally:
        hold.set(False)
    assert (hold.held is False) if sys.platform == "win32" else hold.process is None
