"""Buddy's pill in place of the Tk Stop bar (WP5): Stop must never fail, whatever happens to the stage.

Esc and the person's own input always come from the Tk helper, shown or hidden; the Tk bar shows whenever
the pill isn't up: no launcher, a pill that never came, or one that closed or crashed mid-run.
"""

from __future__ import annotations

from typing import Callable

import pytest

from row_bot.buddy import presence
from row_bot.buddy.presence import PresenceBus
from row_bot.computer_use.stage_bar import CLOSE_AFTER_SECONDS, FALLBACK_SECONDS, TAUGHT_SECONDS, StageBar

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


class Helper:
    """The Tk helper without a process: what it was told."""

    def __init__(self) -> None:
        self.told: list[tuple] = []
        self.pid = 77

    def show(self, words, near=None):
        self.told.append(("show", words))

    def bar(self, shown):
        self.told.append(("bar", shown))

    def busy(self, flag):
        self.told.append(("busy", flag))

    def leave_copies(self, leave):
        self.told.append(("leave_copies", leave))

    def avoid(self, point):
        self.told.append(("avoid", point))

    def close(self):
        self.told.append(("close",))

    def bars(self) -> list[bool]:
        return [entry[1] for entry in self.told if entry[0] == "bar"]


class Timers:
    def __init__(self) -> None:
        self.pending: list[tuple[float, Callable[[], None]]] = []

    def later(self, seconds: float, work: Callable[[], None]) -> Callable[[], None]:
        entry = (seconds, work)
        self.pending.append(entry)
        return lambda: entry in self.pending and self.pending.remove(entry)

    def run(self, seconds: float) -> None:
        for entry in [entry for entry in self.pending if entry[0] == seconds]:
            self.pending.remove(entry)
            entry[1]()


def make(*, accepts: bool = True, bus: PresenceBus | None = None):
    helper, timers, asked, stops = Helper(), Timers(), [], []
    bus = bus or PresenceBus()
    bar = StageBar(on_stop=stops.append, on_input=lambda _kind: None, helper=helper,
                   ask_stage=lambda show: asked.append(show) or accepts, bus=bus, later=timers.later,
                   soon=lambda work: work())
    return bar, helper, timers, asked, bus


def test_with_the_pill_up_the_tk_bar_stays_hidden_and_its_words_still_go_to_the_helper():
    bar, helper, timers, asked, bus = make()
    with bus.showing("pill"):
        bar.show("Row-Bot is using Notepad", (0, 0, 800, 600))
        timers.run(FALLBACK_SECONDS)
        bar.busy(True)
        bar.avoid((10, 10))
    assert asked == [True]
    assert helper.told[:2] == [("bar", False), ("show", "Row-Bot is using Notepad")]
    assert ("busy", True) in helper.told and ("avoid", (10, 10)) in helper.told
    assert bar.pid == 77


def test_a_pill_that_never_comes_brings_the_tk_bar_after_the_fallback_wait():
    bar, helper, timers, _asked, _bus = make()
    bar.show("Row-Bot is using Notepad")
    assert helper.bars() == [False]
    timers.run(FALLBACK_SECONDS)
    assert helper.bars() == [False, True]


def test_no_launcher_or_window_means_the_tk_bar_at_once():
    bar, helper, _timers, asked, _bus = make(accepts=False)
    bar.show("Row-Bot is using Notepad")
    assert asked == [True] and helper.bars() == [False, True]


def test_a_pill_that_closes_or_crashes_mid_run_brings_the_tk_bar_back_and_hides_it_again_when_it_returns():
    bar, helper, timers, _asked, bus = make()
    showing = bus.showing("pill")
    showing.__enter__()
    bar.show("Row-Bot is using Notepad")
    timers.run(FALLBACK_SECONDS)
    showing.__exit__(None, None, None)  # The pill's page went away.
    assert helper.bars() == [False, True]
    with bus.showing("pill"):
        assert helper.bars() == [False, True, False]
    assert helper.bars() == [False, True, False, True]


@pytest.mark.parametrize("pill", ["up", "crashed", "never came"])
def test_esc_from_the_tk_helper_stops_the_run_however_the_pill_is(pill):
    import json
    import threading

    from row_bot.computer_use.control_bar import ControlBar
    from tests.subsystem.computer_use.test_control_bar import _Process

    stops: list[str] = []
    stopped = threading.Event()
    process = _Process([json.dumps({"event": "stop", "by": "esc"})])
    bus = PresenceBus()
    helper = ControlBar(on_stop=lambda by: stops.append(by) or stopped.set(), on_input=lambda _kind: None,
                        launch=lambda: process)
    bar = StageBar(on_stop=lambda _by: None, on_input=lambda _kind: None, helper=helper,
                   ask_stage=lambda _show: pill != "never came", bus=bus, later=Timers().later,
                   soon=lambda work: work())
    if pill == "never came":
        bar.show("Row-Bot is using Notepad")
    else:
        with bus.showing("pill"):
            bar.show("Row-Bot is using Notepad")
            if pill == "up":
                assert stopped.wait(5)
    assert stopped.wait(5)
    bar.close()
    assert stops == ["esc"]


def test_closing_ends_the_helper_and_closes_the_stage_unless_another_session_began():
    from row_bot.buddy import presence

    bar, helper, timers, asked, bus = make()
    bar.show("Row-Bot is using Notepad")
    bar.close()
    assert helper.told[-1] == ("close",)
    bus.publish(presence.state("done"))
    timers.run(CLOSE_AFTER_SECONDS)
    assert asked == [True, False]

    again, _helper, timers, asked, bus = make()
    again.show("Row-Bot is using Notepad")
    again.close()
    bus.publish(presence.state("done"))
    bus.publish(presence.state("acting", app="Mail"))  # The next run is already on the stage.
    timers.run(CLOSE_AFTER_SECONDS)
    assert asked == [True]
    # A closed bar never shows the Tk bar again, whatever the pill does.
    with bus.showing("pill"):
        pass
    assert _helper.bars() == [False]


def test_show_again_keeps_the_stage_open_as_long_as_the_first_time():
    bar, _helper, timers, asked, bus = make()
    circle = presence.annotate("circle", rect=(10, 10, 40, 40), text="Here")
    bar.show("Showing you in Notepad")
    bus.publish(circle)
    bus.publish(presence.state("done"))
    bar.close()
    bus.publish(presence.clear())
    bus.publish(circle)
    timers.run(TAUGHT_SECONDS)
    assert asked == [True]  # Drawn again meanwhile: not taken away under the person's eyes.
    timers.run(TAUGHT_SECONDS)
    assert asked == [True, False]


def test_whether_a_stop_shows_on_the_desktop_in_view_is_what_the_helper_says():
    bar, helper, _timers, _asked, _bus = make()
    assert bar.reach is None
    helper.reach = True
    assert bar.reach is True


def test_both_processes_that_draw_over_the_apps_leave_a_copy_of_the_screen_and_come_back():
    """The Stop bar still does when the app window can't be asked (the browser or server mode)."""

    helper, asked = Helper(), []

    def ask(leave):
        asked.append(leave)
        raise OSError("no launcher")

    bar = StageBar(on_stop=lambda _by: None, on_input=lambda _kind: None, helper=helper, bus=PresenceBus(),
                   ask_window=ask, soon=lambda work: work())

    bar.leave_copies(True)
    bar.leave_copies(False)

    assert helper.told == [("leave_copies", True), ("leave_copies", False)] and asked == [True, False]
