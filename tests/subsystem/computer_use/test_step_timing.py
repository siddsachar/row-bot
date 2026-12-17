"""Each computer use step's time, phase by phase, in the local log (CU-WP0).

K3 (15 Dec) took 268 s; only the model's share could be read from the log. These lines show the rest:
which Cua Driver call, wait or approval a step's time went to, without a window's title or what was typed.
"""

from __future__ import annotations

import logging

import pytest

pytestmark = [pytest.mark.subsystem]


def _lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records
            if record.name == "row_bot.computer_use.service" and record.getMessage().startswith("computer ")]


def test_each_step_logs_its_phases_and_the_session_its_totals_without_titles_or_typed_text(turn, computer, caplog):
    caplog.set_level(logging.INFO, logger="row_bot.computer_use.service")
    turn.mode = "full"

    turn.call("screenshot", app="Notepad")
    turn.call("click", x=20, y=100)
    turn.call("type", text="my private words")
    turn.call("wait", seconds=2)
    turn.call("click", x=5000, y=10)  # Off the picture: nothing done.
    computer.stop()

    screenshot, click, typed, waited, missed, session = _lines(caplog)
    assert screenshot.startswith("computer step 1: screenshot ok in ")
    assert "get_window_state" in screenshot and screenshot.endswith(" controls")
    assert click.startswith("computer step 2: click ok in ")
    assert "bring_to_front" in click and ", click " in click
    assert typed.startswith("computer step 3: type ok in ") and "type_text" in typed
    assert "wait 2000" in waited  # Times come from the session's clock.
    assert missed.startswith("computer step 5: click input in ")
    assert session.startswith("computer session ended: 5 steps, 1 not done, 2.0 s in steps (wait 2.0 s")
    for line in _lines(caplog):
        for private in ("Notepad", "notes.txt", "my private words"):
            assert private not in line


def test_a_step_waiting_on_an_approval_card_logs_it_as_asked(turn, caplog):
    caplog.set_level(logging.INFO, logger="row_bot.computer_use.service")
    turn.answers = [True]

    turn.call("screenshot", app="Notepad")

    first, again = _lines(caplog)
    assert first.startswith("computer step 1: screenshot asked in ") and "approval" in first
    assert again.startswith("computer step 2: screenshot ok in ")
