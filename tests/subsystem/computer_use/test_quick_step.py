"""A step is as quick as the app lets it be (5.6 S4).

In the 21 Dec YouTube Studio run a click took 2.3 s of Cua's own time, mostly its arrow gliding at least 600 ms
before the click and dwelling after it, and every input then waited a fixed 0.5 s before the window was read
again (4.6 min of that run). Row-Bot now looks at the window 0.15 s after an input, and only a window that
shows no change yet is looked at once more, when 0.5 s have passed.
"""

from __future__ import annotations

import logging

import pytest

from row_bot.computer_use.service import ComputerUseService
from tests.fixtures.fake_desktop import FakeClock, FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn

pytestmark = [pytest.mark.subsystem]


def _step(caplog: pytest.LogCaptureFixture, number: int) -> str:
    prefix = f"computer step {number}: "
    return next(record.getMessage() for record in caplog.records
                if record.name == "row_bot.computer_use.service" and record.getMessage().startswith(prefix))


def _calls_after(desktop: FakeDesktop, start: int) -> list[str]:
    return [name for name, _arguments in desktop.calls[start:]]


@pytest.fixture
def settings_app(turn: Turn, desktop: FakeDesktop, computer: ComputerUseService) -> FakeWindow:
    """An app with a button that shows a message at once, one its app answers later, and one that does nothing."""

    computer.FIRST_LOOK_SECONDS, computer.SETTLE_SECONDS = 0.15, 0.5  # The other tests' fixture skips both.

    window = FakeWindow(pid=6001_0001, window_id=6101, process="Tidy.exe", title="Tidy", bounds=(100, 100, 800, 600),
                        controls=[FakeControl("Button", "Show tip", (20, 40, 120, 30)),
                                  FakeControl("Button", "Load list", (20, 90, 120, 30)),
                                  FakeControl("Button", "Nothing", (20, 140, 120, 30))])
    shown = FakeControl("Text", "Tip of the day", (200, 40, 300, 30))
    window.controls[0].on_click = lambda _desk, win: win.controls.append(shown)
    desktop.apps[6001_0001] = "Tidy"
    desktop.open_window(window)
    turn.mode = "full"
    turn.call("screenshot", app="Tidy")
    return window


def test_a_click_the_app_answers_at_once_is_read_back_after_a_short_look(turn, desktop, settings_app, caplog):
    caplog.set_level(logging.INFO, logger="row_bot.computer_use.service")
    start = len(desktop.calls)

    result = turn.call("click", x=80, y=55)

    assert "Tip of the day" in result
    assert _calls_after(desktop, start) == ["click", "list_windows", "get_window_state"]  # In front already: no raise
    assert ", settle 150" in _step(caplog, 2)


def test_an_app_that_answers_late_is_looked_at_again_and_the_picture_shows_its_answer(
        turn, desktop, settings_app, clock: FakeClock, caplog):
    caplog.set_level(logging.INFO, logger="row_bot.computer_use.service")
    loaded = FakeControl("ListItem", "Fresh list", (200, 90, 300, 30))
    clicked: list[float] = []
    settings_app.controls[1].on_click = lambda _desk, _win: clicked.append(clock())

    def answers_late(now: float) -> None:
        if clicked and now >= clicked[0] + 0.3 and loaded not in settings_app.controls:
            settings_app.controls.append(loaded)

    clock.meanwhile = answers_late
    start = len(desktop.calls)

    result = turn.call("click", x=80, y=105)

    assert "Fresh list" in result
    assert _calls_after(desktop, start).count("get_window_state") == 2
    assert ", settle 2×500" in _step(caplog, 2)  # Never longer than the fixed wait it replaces.


def test_a_click_that_changes_nothing_waits_no_longer_than_before(turn, desktop, settings_app, caplog):
    caplog.set_level(logging.INFO, logger="row_bot.computer_use.service")

    turn.call("click", x=80, y=155)

    assert ", settle 2×500" in _step(caplog, 2)

