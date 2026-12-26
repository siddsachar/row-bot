"""When Windows keeps Row-Bot's window behind the one the person uses, Row-Bot never forces it forward (5.6).

Live on Cua Driver 0.64.4 (Excel, Photos, Media Player): with the person at the PC, Windows' foreground lock
refused Cua's bring_to_front, and every click and key ended "Windows didn't let Row-Bot bring … to the front,
so nothing was done." The lock protects what the person is typing: forced through, their next keys could land in
Row-Bot's app. So, in order: the input goes in Cua's background delivery, which never takes the person's keyboard
or pointer, where the action can; else, while the person is using the computer, Row-Bot waits up to 3 s for a
pause and asks once more; else nothing is done and the person is asked to click the app once.
"""

from __future__ import annotations

import math
import platform

import pytest

from tests.fixtures.fake_desktop import FakeClock, FakeDesktop
from tests.subsystem.computer_use.conftest import Turn

pytestmark = [pytest.mark.subsystem]

NOTEPAD, CALCULATOR = 701, 801
POINT = {"x": 20, "y": 100}  # Notepad's text, where no other window is.
REFUSED = ("Error: Windows didn't let Row-Bot bring Notepad to the front, so nothing was done. \"Calculator\" is in "
           "front.\n"
           "Fix: Row-Bot needs Notepad in front: ask the person to click its window once, or to leave the keyboard "
           "for a moment, then try again. If the screen is locked, unlock it.")
# Row-Bot's own window in front isn't one it lists, so the refusal names none.
REFUSED_BEHIND_ROW_BOT = REFUSED.replace(' "Calculator" is in front.', '')


@pytest.fixture
def notepad_behind(turn: Turn, desktop: FakeDesktop, monkeypatch) -> None:
    """Row-Bot works in Notepad; the person has since used Calculator, and Windows' lock refuses Cua's raise."""

    monkeypatch.setattr(platform, "system", lambda: "Windows")
    turn.mode = "full"
    assert turn.call("screenshot", app="Notepad").startswith("Took a screenshot.")
    desktop.front = CALCULATOR
    desktop.foreground_lock = math.inf


def typing_until(desktop: FakeDesktop, clock: FakeClock, stops: float) -> None:
    """The person types until *stops* seconds from now, then leaves the keyboard."""

    until = clock.now + stops
    desktop.idle = lambda: 0.0 if clock.now < until else clock.now - until


def raises(desktop: FakeDesktop) -> list[int]:
    return [int(args["window_id"]) for name, args in desktop.calls if name == "bring_to_front"]


# ── 1. Behind the window in front, where Cua can deliver it ──────────────────


def test_a_click_goes_to_the_window_behind_and_the_persons_window_stays_in_front(turn, desktop, notepad_behind):
    result = turn.call("click", **POINT)

    assert not result.startswith("Error"), result
    assert [(item["kind"], item["window_id"], item["delivery"]) for item in desktop.inputs] == [
        ("click", NOTEPAD, "background")]
    assert desktop.front == CALCULATOR
    assert set(raises(desktop)) == {NOTEPAD}  # Only ever the session's own window.


def test_typing_goes_into_the_window_behind(turn, desktop, notepad_behind):
    result = turn.call("type", text="hello")

    assert not result.startswith("Error"), result
    assert [window_id for window_id, _text in desktop.typed] == [NOTEPAD]
    assert desktop.front == CALCULATOR


def test_a_click_where_another_window_covers_the_point_never_goes_behind(turn, desktop, notepad_behind):
    desktop.window(CALCULATOR).bounds = (150, 150, 600, 600)  # Over Notepad's text.

    assert turn.call("click", **POINT) == REFUSED
    assert desktop.inputs == []


# ── 2. A pause in the person's input, then the raise once more ───────────────


def test_while_the_person_types_row_bot_waits_for_a_pause_then_the_raise_and_the_input_go(
        turn, desktop, clock, notepad_behind):
    desktop.background_refused = True  # This window drops input sent behind it.
    desktop.foreground_lock = 1.0  # Windows lifts its lock a second after the person's last key.
    typing_until(desktop, clock, 0.5)
    started = clock.now

    result = turn.call("click", **POINT)

    assert not result.startswith("Error"), result
    assert [(item["window_id"], item["delivery"]) for item in desktop.inputs] == [(NOTEPAD, "foreground")]
    assert desktop.front == NOTEPAD
    assert clock.now - started <= 3.0
    assert set(raises(desktop)) == {NOTEPAD}


def test_a_drag_never_goes_behind_and_waits_for_the_pause_too(turn, desktop, clock, notepad_behind):
    desktop.foreground_lock = 1.0
    typing_until(desktop, clock, 0.5)

    result = turn.call("drag", x=20, y=100, to_x=200, to_y=200)

    assert not result.startswith("Error"), result
    assert desktop.front == NOTEPAD
    assert all(item.get("delivery") != "background" for item in desktop.inputs)


def test_when_the_person_keeps_typing_row_bot_stops_after_three_seconds_and_sends_nothing(
        turn, desktop, clock, notepad_behind):
    desktop.background_refused = True
    desktop.foreground_lock = 1.0
    typing_until(desktop, clock, 60)
    started = clock.now

    assert turn.call("click", **POINT) == REFUSED
    assert desktop.inputs == []
    assert 3.0 <= clock.now - started < 4.0
    assert desktop.front == CALCULATOR


# ── 3. Otherwise a plain refusal ─────────────────────────────────────────────


def test_with_no_one_at_the_keyboard_and_no_way_behind_it_says_so_at_once(turn, desktop, clock, notepad_behind):
    desktop.background_refused = True
    asked = len(raises(desktop))
    started = clock.now

    assert turn.call("click", **POINT) == REFUSED
    assert desktop.inputs == [] and clock.now == started
    assert len(raises(desktop)) == asked + 1  # Not asked again.


def test_never_waits_or_asks_again_while_row_bot_waits_for_the_persons_own_step(
        turn, computer, desktop, clock, notepad_behind):
    desktop.foreground_lock = 1.0
    typing_until(desktop, clock, 0.5)
    computer.waiting_for_person("chat-1", "Sign in to your account")  # They type their password meanwhile.
    asked = len(raises(desktop))

    assert turn.call("drag", x=20, y=100, to_x=200, to_y=200) == REFUSED
    assert desktop.inputs == [] and len(raises(desktop)) == asked + 1
    assert desktop.front == CALCULATOR


def test_nothing_goes_behind_while_a_card_waits_for_the_persons_ok(turn, desktop, monkeypatch):
    from row_bot.tools.computer_use_tool import computer as computer_tool

    monkeypatch.setattr(platform, "system", lambda: "Windows")
    turn.mode, turn.answers = "approve", [True]
    turn.call("screenshot", app="Mail")
    desktop.front, desktop.foreground_lock = CALCULATOR, math.inf
    mail = next(window for window in desktop.windows if window.window_id == 601)
    desktop.windows.remove(mail)
    desktop.windows.insert(0, mail)  # Right under Calculator, which is elsewhere on the screen: no window over it.
    meanwhile: list[str] = []

    def another_step(_card: dict) -> None:
        if not meanwhile:  # While the card about Send is up, another step of the turn tries to click.
            meanwhile.append(computer_tool("click", x=50, y=50))

    turn.while_asked, turn.answers = another_step, [False]
    turn.call("click", x=660, y=582)  # Send: asked about first; the person says no.

    assert [card.get("question") for card in turn.asked][-1].startswith("Send")
    assert meanwhile and meanwhile[0].startswith("Error: Row-Bot is waiting for the person's OK"), meanwhile
    assert desktop.inputs == []
    assert desktop.front == CALCULATOR


def test_on_a_mac_nothing_goes_behind_and_nothing_waits(turn, desktop, clock, notepad_behind, monkeypatch):
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    typing_until(desktop, clock, 0.5)
    started = clock.now

    result = turn.call("click", **POINT)

    assert result.startswith("Error: Row-Bot couldn't bring Notepad to the front, so nothing was done.")
    assert desktop.inputs == [] and clock.now == started


# ── 4. Row-Bot's own window in front: it lets Cua Driver bring the app forward ──
#
# The person just pressed Send in Row-Bot, so Row-Bot's window is the process in front, and Windows' lock refuses
# Cua's raise. Microsoft's rule: the process in front may let another one set the foreground window
# (AllowSetForegroundWindow). Row-Bot's launcher has its window do that for Cua Driver's process, then Cua raises.

ROW_BOT, ROW_BOT_PID = 901, 4001_0001


@pytest.fixture
def launcher(desktop: FakeDesktop, monkeypatch):
    """Row-Bot's launcher, on its real authenticated control channel; its window asks Windows (the fake desktop)
    from Row-Bot's own process. The pids it was asked for."""

    from row_bot.access import launcher_control

    asked: list[int] = []

    def allow(pid: int) -> bool:
        asked.append(pid)
        return desktop.allow_set_foreground(ROW_BOT_PID, pid)

    server = launcher_control.LauncherControlServer(lambda: None, allow_foreground=allow)
    port = server.start()
    monkeypatch.setattr(launcher_control, "_launch_secret", server.secret)
    monkeypatch.setenv(launcher_control.LAUNCHER_CONTROL_PORT_ENV, str(port))
    yield asked
    server.stop()


@pytest.fixture
def asked_in_row_bot(turn: Turn, desktop: FakeDesktop, monkeypatch) -> None:
    """Row-Bot works in Notepad; the person has just typed their request in Row-Bot's own window."""

    monkeypatch.setattr(platform, "system", lambda: "Windows")
    turn.mode = "full"
    assert turn.call("screenshot", app="Notepad").startswith("Took a screenshot.")
    desktop.front, desktop.foreground_lock = ROW_BOT, math.inf
    desktop.background_refused = True  # Only the raise gets the click there.


def test_with_row_bots_window_in_front_the_launcher_lets_the_driver_raise_the_app(
        turn, desktop, launcher, asked_in_row_bot):
    result = turn.call("click", **POINT)

    assert not result.startswith("Error"), result
    assert launcher == [desktop.driver_pid]
    names = [name for name, _args in desktop.calls]
    allowed = names.index("allow_set_foreground")
    assert desktop.calls[allowed][1] == {"caller": ROW_BOT_PID, "pid": desktop.driver_pid}
    assert names[allowed + 1] == "bring_to_front"  # Allowed first, then raised.
    assert desktop.front == NOTEPAD
    assert [(item["window_id"], item["delivery"]) for item in desktop.inputs] == [(NOTEPAD, "foreground")]


def test_with_another_app_in_front_the_launcher_is_never_asked(turn, desktop, launcher, notepad_behind):
    result = turn.call("click", **POINT)

    assert not result.startswith("Error"), result
    assert launcher == []
    assert [(item["window_id"], item["delivery"]) for item in desktop.inputs] == [(NOTEPAD, "background")]
    assert desktop.front == CALCULATOR


def test_without_a_launcher_nothing_is_sent_and_nothing_changes(turn, desktop, asked_in_row_bot, monkeypatch):
    import urllib.request

    from row_bot.access import launcher_control

    monkeypatch.setattr(launcher_control, "_launch_secret", "")  # Browser or server mode: no launcher.
    sent: list[object] = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda request, *args, **kwargs: sent.append(request))

    assert turn.call("click", **POINT) == REFUSED_BEHIND_ROW_BOT
    assert sent == [] and desktop.inputs == []
    assert "allow_set_foreground" not in [name for name, _args in desktop.calls]
    assert desktop.front == ROW_BOT


def test_while_row_bot_waits_for_the_persons_own_step_the_launcher_is_never_asked(
        turn, computer, desktop, launcher, asked_in_row_bot):
    computer.waiting_for_person("chat-1", "Sign in to your account")

    assert turn.call("drag", x=20, y=100, to_x=200, to_y=200) == REFUSED_BEHIND_ROW_BOT
    assert launcher == [] and desktop.inputs == []
    assert desktop.front == ROW_BOT
