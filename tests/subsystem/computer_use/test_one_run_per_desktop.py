"""One computer use run per desktop, across every Row-Bot on it (23 Dec): the person's own Row-Bot ran a computer use
task while a test Row-Bot with another data folder used the screen too. Each took the other's input for the
person's, cards asked for the wrong apps and text was typed into the wrong window.

A session holds the desktop's lock from its start to its end; the operating system lets go of it when its process
ends, however it ends. While another Row-Bot holds it, the ``computer`` tool sends nothing, asks nothing and says so.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from row_bot.computer_use import screen_lock
from tests.fixtures.fake_desktop import FakeBar

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

SRC = Path(__file__).resolve().parents[3] / "src"
SCREEN_BUSY = ("Error: Another Row-Bot is using the screen right now. Try again when it has finished.\n"
               "Fix: Tell the person.")
# Another Row-Bot, as far as the lock goes: it tries to take the desktop's lock, says whether it got it, and keeps
# it until it is told to end (or is killed).
_OTHER_ROW_BOT = """
import sys
from pathlib import Path

from row_bot.computer_use import screen_lock

screen_lock.NAME, screen_lock.FOLDER = sys.argv[1], Path(sys.argv[2])
print("held" if screen_lock.take() is not None else "busy", flush=True)
sys.stdin.readline()
"""


@pytest.fixture
def other_row_bot(tmp_path):
    """Starts another Row-Bot process on this desktop's lock (this test's own lock, never the real one)."""

    script = tmp_path / "other_row_bot.py"
    script.write_text(_OTHER_ROW_BOT, encoding="utf-8")
    started: list[subprocess.Popen] = []

    def start() -> tuple[subprocess.Popen, str]:
        env = {**os.environ, "PYTHONPATH": str(SRC), "ROW_BOT_DATA_DIR": str(tmp_path / "other-data"),
               "ROW_BOT_INSTALL_COUNT": "0"}
        child = subprocess.Popen([sys.executable, str(script), screen_lock.NAME, str(screen_lock.FOLDER)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
        started.append(child)
        return child, child.stdout.readline().strip()

    yield start
    for child in started:
        if child.poll() is None:
            child.kill()  # Only the processes this test started, by their own handle.
        child.wait(timeout=30)
        child.stdout.close()
        child.stdin.close()


def _ends(child: subprocess.Popen) -> None:
    child.stdin.write("done\n")
    child.stdin.flush()
    assert child.wait(timeout=30) == 0


def _taken_soon() -> screen_lock.Held | None:
    """The lock, once the system has let go of an ended process's (it does as the process ends)."""

    deadline = time.monotonic() + 5
    while (held := screen_lock.take()) is None and time.monotonic() < deadline:
        time.sleep(0.02)
    return held


def test_while_another_row_bot_holds_the_screen_this_one_cant_take_it_and_can_once_it_has_ended(other_row_bot):
    child, said = other_row_bot()
    assert said == "held"

    assert screen_lock.take() is None

    _ends(child)  # It ends normally, never letting go itself.
    held = _taken_soon()
    assert held is not None
    held.release()


def test_a_check_whether_the_screen_is_taken_keeps_nothing_that_could_block_a_later_run(other_row_bot):
    """A probe ("is it held?", as the suite's runner asks before each task) closes what it opened at once: refused,
    it keeps no handle that would keep the desktop's lock alive once its holder ends; taken, it lets go at once."""

    child, said = other_row_bot()
    assert said == "held"
    for _ in range(20):
        assert screen_lock.take() is None  # Refused probes: nothing of them is left open.
    _ends(child)
    held = _taken_soon()
    assert held is not None
    held.release()  # A probe that got the lock lets go at once...

    later, said = other_row_bot()
    assert said == "held"  # ...so a later Row-Bot takes it straight away.
    _ends(later)


def test_a_row_bot_that_is_killed_lets_go_of_the_screen(other_row_bot):
    child, said = other_row_bot()
    assert said == "held"
    assert screen_lock.take() is None

    child.kill()
    child.wait(timeout=30)

    held = _taken_soon()
    assert held is not None
    held.release()


def test_a_click_while_another_row_bot_uses_the_screen_sends_nothing_asks_nothing_and_says_so(
        turn, desktop, computer, other_row_bot, caplog):
    child, said = other_row_bot()
    assert said == "held"
    turn.mode = "full"

    with caplog.at_level(logging.INFO, logger="row_bot.computer_use.service"):
        answer = turn.call("click", x=40, y=60)

    assert answer == SCREEN_BUSY
    assert turn.asked == []
    assert desktop.inputs == [] and desktop.calls == [] and not desktop.opened  # Cua Driver never even started.
    assert FakeBar.instances == []  # No Stop bar, and nothing says this Row-Bot is using the computer.
    assert computer.status_snapshot()["holds"] is False
    refused = [record.getMessage() for record in caplog.records if "another Row-Bot" in record.getMessage()]
    assert refused == ["Computer use refused: another Row-Bot is using the screen"]

    # Once the other Row-Bot has finished, this one uses the screen as ever.
    _ends(child)
    assert turn.call("screenshot", app="Notepad").startswith("Took a screenshot.")


def test_the_same_refusal_again_and_again_stops_computer_use_for_the_turn(turn, desktop, other_row_bot):
    _child, said = other_row_bot()
    assert said == "held"

    answers = [turn.call("screenshot", app="Notepad") for _ in range(5)]

    assert all(answer.startswith(SCREEN_BUSY) for answer in answers)
    assert "stopped using the computer for this request" in answers[4]
    assert desktop.calls == []


def test_the_screen_is_free_again_when_the_session_ends(turn, desktop, computer, other_row_bot):
    turn.mode = "full"
    assert turn.call("screenshot", app="Notepad").startswith("Took a screenshot.")

    child, said = other_row_bot()
    assert said == "busy"  # This Row-Bot's session holds the screen.
    _ends(child)

    computer.stop()  # The turn ended (or the person pressed Stop).

    child, said = other_row_bot()
    assert said == "held"
    _ends(child)
    # A new session in this Row-Bot takes it again, once the other has let go.
    turn.generation_id = "turn-2"
    assert turn.call("screenshot", app="Notepad").startswith("Took a screenshot.")


@pytest.mark.skipif(sys.platform == "win32", reason="the lock is a file on macOS and Linux only")
def test_a_lock_file_that_cant_be_made_is_logged_and_computer_use_goes_on(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(screen_lock, "FOLDER", tmp_path / "no such folder")

    with caplog.at_level(logging.WARNING, logger="row_bot.computer_use.screen_lock"):
        held = screen_lock.take()

    assert held is not None
    held.release()
    assert any("couldn't check whether another Row-Bot" in record.getMessage() for record in caplog.records)
