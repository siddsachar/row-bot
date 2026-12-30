"""The Stop bar's helper: the person's input told from Row-Bot's, Esc, and its line protocol."""

from __future__ import annotations

import io
import json
import sys
import threading
import time

import pytest

from row_bot.computer_use import control_bar
from row_bot.computer_use.control_bar import (
    ESC_VK,
    LLKHF_INJECTED,
    LLMHF_INJECTED,
    WM_KEYDOWN,
    WM_MOUSEMOVE,
    ControlBar,
    HidPoll,
    InputWatch,
)

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

WM_LBUTTONDOWN, WM_MOUSEWHEEL, WM_KEYUP = 0x0201, 0x020A, 0x0101


@pytest.fixture
def watch():
    events: list[dict] = []
    now = [0.0]
    made = InputWatch(events.append, clock=lambda: now[0])
    return made, events, now


def test_row_bots_own_input_never_counts_as_the_persons(watch):
    made, events, _now = watch
    for x in range(0, 400, 10):
        made.mouse(WM_MOUSEMOVE, x, x, injected=bool(LLMHF_INJECTED))
    made.mouse(WM_LBUTTONDOWN, 400, 400, injected=True)
    made.key(WM_KEYDOWN, 0x41, injected=bool(LLKHF_INJECTED))
    made.key(WM_KEYDOWN, ESC_VK, injected=True)  # Row-Bot pressing Esc in an app is not a Stop.

    assert events == []


def _mac_poll(readings: list[tuple[float, bool]], *, busy_at: set[int] = frozenset()):
    """macOS' poll every 50 ms over HID idle times (seconds since the last event) and Esc's state."""

    events: list[dict] = []
    now = [0.0]
    watch = InputWatch(events.append, clock=lambda: now[0])
    poll = HidPoll(watch)
    for index, (since, escape) in enumerate(readings):
        now[0] = index * 0.05
        watch.busy = index in busy_at
        poll.step(now[0], since, escape)
    return events


def test_on_a_mac_steady_use_keeps_counting_as_the_persons_not_just_its_first_movement():
    # Three seconds of the person moving the mouse: the last HID event is always a few milliseconds old.
    events = _mac_poll([(0.008, False)] * 60)

    assert len(events) == 12  # Reported every quarter second for as long as they go on.
    assert {event["kind"] for event in events} == {"mouse"}


def test_on_a_mac_an_idle_computer_reports_nothing_and_row_bots_own_input_doesnt_count():
    idle = [(5.0 + index * 0.05, False) for index in range(40)]
    assert _mac_poll(idle) == []

    # Row-Bot's own click: HID activity while its action is under way and just after.
    own = [(5.0, False)] * 4 + [(0.01, False)] * 4 + [(0.06 + index * 0.05, False) for index in range(20)]
    assert _mac_poll(own, busy_at={4, 5, 6, 7}) == []


def test_on_a_mac_esc_stops_once_and_isnt_also_input():
    events = _mac_poll([(5.0, False), (0.0, True), (0.05, True), (0.1, False), (0.15, False)])

    assert events == [{"event": "stop", "by": "esc"}]


class _Graphics:
    """CoreGraphics' input state as macOS' watch reads it: Esc held in the session's state (0) or the HID system's (1)."""

    def __init__(self, esc_in: set[int], polls: int, stop: threading.Event) -> None:
        left = [polls]

        def idle(_source: int, _kind: int) -> float:
            left[0] -= 1
            if left[0] <= 0:
                stop.set()
            return 30.0

        def key(source: int, code: int) -> bool:
            return code == 53 and source in esc_in

        # Plain functions: the watch sets their ctypes argument types.
        self.CGEventSourceSecondsSinceLastEventType, self.CGEventSourceKeyState = idle, key


@pytest.mark.parametrize(("esc_in", "busy", "stops"), [
    ({1}, False, True),  # the Mac's own keyboard
    ({0}, False, True),  # a remote desktop's Esc (DeskIn, Screen Sharing): the session's state only (RC11)
    ({0}, True, False),  # Row-Bot's own Esc, sent while it acts (the model's escape key)
])
def test_on_a_mac_esc_stops_from_the_keyboard_and_a_remote_desktop_but_never_row_bots_own(esc_in, busy, stops):
    events: list[dict] = []
    watch, stop = InputWatch(events.append), threading.Event()
    watch.busy = busy
    control_bar._watch_macos(watch, stop, graphics=_Graphics(esc_in, 20, stop), interval=0.001)

    assert ({"event": "stop", "by": "esc"} in events) is stops


def test_the_persons_mouse_and_keys_count_but_a_nudged_desk_doesnt(watch):
    made, events, now = watch
    made.mouse(WM_MOUSEMOVE, 100, 100, injected=False)
    made.mouse(WM_MOUSEMOVE, 103, 102, injected=False)
    assert events == []  # A few pixels: the desk was nudged.

    made.mouse(WM_MOUSEMOVE, 120, 110, injected=False)
    assert events == [{"event": "input", "kind": "mouse"}]
    made.mouse(WM_LBUTTONDOWN, 120, 110, injected=False)
    assert len(events) == 1  # Reported at most four times a second.

    now[0] += 1
    made.key(WM_KEYUP, 0x41, injected=False)
    made.key(WM_KEYDOWN, 0x41, injected=False)
    now[0] += 1
    made.mouse(WM_MOUSEWHEEL, 0, 0, injected=False)
    assert events[1:] == [{"event": "input", "kind": "key"}, {"event": "input", "kind": "mouse"}]


def test_the_persons_esc_stops_at_once(watch):
    made, events, _now = watch
    made.key(WM_KEYDOWN, ESC_VK, injected=False)
    made.key(WM_KEYDOWN, ESC_VK, injected=False)
    assert events == [{"event": "stop", "by": "esc"}] * 2  # Never throttled.


class _Process:
    def __init__(self, lines: list[str]) -> None:
        self.stdin = io.StringIO()
        self.stdout = io.StringIO("".join(line + "\n" for line in lines))
        self.pid = 4242
        self.waited = False

    def wait(self, timeout=None):
        self.waited = True
        return 0

    def kill(self):
        raise AssertionError("it quits when asked")


def test_the_bar_starts_once_hears_stop_and_input_and_quits_when_told():
    stops, inputs, launched = [], [], []
    process = _Process([json.dumps({"event": "ready", "pid": 4242}), "not json",
                        json.dumps({"event": "input", "kind": "key"}), json.dumps({"event": "stop", "by": "esc"})])
    sent: list[str] = []
    process.stdin.write = lambda text: sent.append(text) or len(text)

    def launch():
        launched.append(True)
        return process

    bar = ControlBar(on_stop=stops.append, on_input=inputs.append, launch=launch)
    bar.show("Row-Bot is using Microsoft Edge", (-2560, 40, 2400, 1300))
    bar.busy(True)
    bar.avoid((-1200.4, 900.6))
    deadline = time.monotonic() + 5
    while not stops and time.monotonic() < deadline:
        time.sleep(0.01)
    bar.close()

    assert launched == [True] and bar.pid == 4242
    assert [json.loads(text) for text in sent[:3]] == [
        {"words": "Row-Bot is using Microsoft Edge", "near": [-2560, 40, 2400, 1300]}, {"busy": True},
        {"avoid": [-1200, 901]}]
    assert json.loads(sent[-1]) == {"quit": True} and process.waited
    assert (stops, inputs) == (["esc"], ["key"])


def test_on_a_mac_row_bots_own_input_goes_out_only_once_the_bar_has_heard_it_is_row_bots():
    """The Stop bar's helper marks Row-Bot's own input as the line comes in and says so; the server waits for that, so
    an Esc the model sends is never read as the person's Stop."""

    heard = threading.Event()
    ack: list[str] = []

    class Helper:
        """The helper's side of the pipe: what it says back once it has taken the line."""

        pid, waited = 4243, False

        def __init__(self) -> None:
            watch = InputWatch(lambda _e: None)
            self.stdin = self
            self.watch = watch

        def write(self, text: str) -> int:
            def said(event: dict) -> None:
                assert self.watch.busy is json.loads(text)["busy"]  # Marked before it says so.
                ack.append(json.dumps(event))
                heard.set()

            command = json.loads(text)
            threading.Timer(0.05, control_bar.take_busy, (command, self.watch, said)).start()
            return len(text)

        def flush(self) -> None:
            pass

        def close(self) -> None:
            pass

        def wait(self, timeout=None) -> int:
            return 0

        @property
        def stdout(self):
            heard.wait(5)
            yield from ack

    helper = Helper()
    bar = ControlBar(on_stop=lambda _by: None, on_input=lambda _kind: None, launch=lambda: helper, acked=True)
    bar.busy(True)

    assert helper.watch.busy is True and ack == [json.dumps({"event": "busy", "busy": True})]
    bar.close()


def test_the_bar_leaves_copies_of_the_screen_as_the_line_comes_in_and_never_starts_for_it():
    class Layers:
        def __init__(self) -> None:
            self.told: list[str] = []

        def leave(self) -> None:
            self.told.append("leave")

        def back(self) -> None:
            self.told.append("back")

    layers, process = Layers(), _Process([])
    bar = ControlBar(on_stop=lambda _by: None, on_input=lambda _kind: None, launch=lambda: process)
    bar.leave_copies(True)
    assert bar.pid == 0  # No helper, no bar to leave.

    bar.show("Row-Bot is using Notepad")
    sent: list[str] = []
    process.stdin.write = sent.append
    bar.leave_copies(True)
    bar.leave_copies(False)
    handled = [control_bar.take_copies(json.loads(line), layers) for line in sent]
    bar.close()

    assert handled[:2] == [True, True] and layers.told == ["leave", "back"]
    assert control_bar.take_copies({"words": "Row-Bot is using Notepad"}, layers) is False


def test_a_bar_that_cant_start_never_stops_computer_use():
    def launch():
        raise OSError("no display")

    bar = ControlBar(on_stop=lambda _by: None, on_input=lambda _kind: None, launch=launch)
    bar.show("Row-Bot is using Notepad")
    bar.close()
    assert bar.pid == 0


@pytest.mark.slow
@pytest.mark.skipif(sys.platform != "win32", reason="the real bar's window is checked on Windows")
def test_the_real_bar_shows_on_top_without_taking_focus_and_moves_off_a_click():
    import ctypes
    from ctypes import wintypes

    process = control_bar._launch_helper()
    try:
        process.stdin.write(json.dumps({"words": "Row-Bot is using Notepad", "near": None}) + "\n")
        process.stdin.flush()
        ready = json.loads(process.stdout.readline())
        assert ready["event"] == "ready"
        x0, y0, x1, y1 = ready["rect"]
        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def each(hwnd, _lparam):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == ready["pid"] and user32.IsWindowVisible(hwnd):
                found.append(hwnd)
            return True

        user32.EnumWindows(each, 0)
        [hwnd] = found
        style = user32.GetWindowLongW(hwnd, -20)
        assert style & 0x08000000 and style & 0x8  # Never activated; always on top.
        assert user32.GetForegroundWindow() != hwnd

        process.stdin.write(json.dumps({"avoid": [(x0 + x1) // 2, (y0 + y1) // 2]}) + "\n")
        process.stdin.flush()
        time.sleep(0.3)
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        assert rect.top < y0  # It moved to the top of the screen, off the point Row-Bot clicks.
    finally:
        process.stdin.write(json.dumps({"quit": True}) + "\n")
        process.stdin.flush()
        assert process.wait(timeout=10) == 0


def test_going_to_buddys_pill_and_pressing_its_stop_isnt_taking_over_but_input_elsewhere_still_is():
    events: list[dict] = []
    now = [0.0]
    pill = (1000, 0, 1480, 64)  # Buddy's pill, at the top of the screen.
    made = InputWatch(events.append, clock=lambda: now[0],
                      on_pill=lambda x, y: pill[0] <= x < pill[2] and pill[1] <= y < pill[3])

    # The person moves onto the pill and clicks Stop (or Deny, Approve): no pause.
    for x in range(1000, 1400, 10):
        made.mouse(WM_MOUSEMOVE, x, 30, injected=False)
    made.mouse(WM_LBUTTONDOWN, 1440, 32, injected=False)
    assert events == []

    # Back in the app: moving there and clicking is the person's, as before.
    now[0] = 1.0
    for x in range(900, 700, -10):
        made.mouse(WM_MOUSEMOVE, x, 300, injected=False)
    assert events == [{"event": "input", "kind": "mouse"}]
    now[0] = 2.0
    made.mouse(WM_LBUTTONDOWN, 700, 300, injected=False)
    assert events[-1] == {"event": "input", "kind": "mouse"} and len(events) == 2


def test_on_a_mac_going_to_the_pills_stop_isnt_taking_over_but_typing_there_is(watch):
    made, events, now = watch
    poll = HidPoll(made)
    for step in range(20):  # The pointer moves on the pill for a second; the last key was long ago.
        now[0] = step * 0.05
        poll.step(now[0], 0.008, False, keys_since=60.0 + now[0], on_pill=True)
    assert events == []
    now[0] = 1.05
    poll.step(now[0], 0.004, False, keys_since=0.004, on_pill=True)
    assert [event["event"] for event in events] == ["input"]
    now[0] = 1.6
    poll.step(now[0], 0.004, True, keys_since=0.004, on_pill=True)
    assert events[-1] == {"event": "stop", "by": "esc"}


@pytest.mark.parametrize("height, grown", [(64, False), (66, False), (100, True), (300, True)])
def test_a_mac_says_whether_this_row_bots_pill_is_grown(monkeypatch, height, grown):
    import types

    from row_bot.computer_use import display

    rows = [{"kCGWindowOwnerPID": 900, "kCGWindowLayer": 3, "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 480, "Height": 300}},
            {"kCGWindowOwnerPID": 700, "kCGWindowLayer": 3,
             "kCGWindowBounds": {"X": 480, "Y": 12, "Width": 480, "Height": height}}]
    quartz = types.SimpleNamespace(kCGWindowListOptionOnScreenOnly=1, CGWindowListCopyWindowInfo=lambda *_a: rows)
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    monkeypatch.setattr(display.sys, "platform", "darwin")
    monkeypatch.setattr(display, "row_bot_process", lambda pid: pid == 700)
    assert display.pill_grown() is grown  # Another program's window of that size is never the pill.


def test_the_pill_is_told_from_its_small_shape_at_every_display_scale():
    from row_bot.computer_use import display

    for scale in (1, 1.25, 1.5, 1.75, 2, 2.25, 3):
        width, small, grown = round(480 * scale), round(64 * scale), round(82 * scale)
        assert not display._taller(width, small, 480, 64) and display._taller(width, grown, 480, 64)


def test_the_macs_pill_is_this_row_bots_own_window_not_any_of_its_size():
    def window(pid: int, left: int, *, layer: int = 3, width: int = 480, height: int = 64) -> dict:
        return {"kCGWindowOwnerPID": pid, "kCGWindowLayer": layer,
                "kCGWindowBounds": {"X": left, "Y": 10, "Width": width, "Height": height}}

    others = [window(900, 5), window(0, 6), window(700, 7, layer=0), window(700, 8, width=300),
              window(700, 9, height=40)]
    assert control_bar.mac_pill_rect([*others, window(700, 100)], (480, 64), lambda pid: pid == 700) == (
        100, 10, 580, 74)
    assert control_bar.mac_pill_rect(others, (480, 64), lambda pid: pid == 700) is None
    # Grown to show a whole request, it is still the pill: going to its buttons isn't taking over.
    assert control_bar.mac_pill_rect([*others, window(700, 100, height=250)], (480, 64), lambda pid: pid == 700) == (
        100, 10, 580, 260)


def test_the_bar_shows_on_a_mac_desktop_where_the_pill_doesnt_though_its_page_is_up():
    """A full-screen app's desktop had no Stop: the pill counted as up because its page was connected (T26)."""

    reach = control_bar.StopReach()
    # The pill is on its way: the bar doesn't flash up before it.
    assert [reach.bar(now, wanted=False, pill=False) for now in (0.0, 1.0)] == [False, False]
    assert reach.bar(1.2, wanted=False, pill=True) is False
    # The person goes to another desktop, and the pill doesn't follow.
    assert reach.bar(5.0, wanted=False, pill=False) is False
    assert reach.bar(5.7, wanted=False, pill=False) is True
    assert reach.bar(6.0, wanted=False, pill=True) is False  # Back with the pill: one Stop, not two.
    assert reach.bar(7.0, wanted=True, pill=True) is True  # Its page went away: Row-Bot asked for the bar.

    never = control_bar.StopReach()
    assert [never.bar(now, wanted=False, pill=False) for now in (0.0, 2.1)] == [False, True]


@pytest.mark.parametrize("shows", [True, False])
def test_the_server_hears_whether_a_stop_shows(shows):
    heard = threading.Event()
    process = _Process([json.dumps({"event": "reach", "stop": shows}), json.dumps({"event": "input", "kind": "key"})])
    bar = ControlBar(on_stop=lambda _by: None, on_input=lambda _kind: heard.set(), launch=lambda: process)
    assert bar.reach is None  # Not known until it has looked: Row-Bot doesn't act on a Mac before it has.
    bar.show("Row-Bot is using Notepad")
    assert heard.wait(5) and bar.reach is shows
    bar.close()


def test_the_window_process_is_the_one_row_bots_launcher_started(monkeypatch):
    """launcher 10 → server 20 (→ this helper) and window 30; another Row-Bot's window 31 has its own launcher."""

    psutil = pytest.importorskip("psutil")
    parents = {20: 10, 30: 10, 31: 11, 10: 1}

    class Process:
        def __init__(self, pid: int) -> None:
            if pid not in parents:
                raise psutil.NoSuchProcess(pid)
            self.pid = pid

        def ppid(self) -> int:
            return parents[self.pid]

    monkeypatch.setattr(psutil, "Process", Process)
    monkeypatch.setattr(control_bar.os, "getppid", lambda: 20)
    ours = control_bar.same_row_bot()
    assert [ours(pid) for pid in (30, 31, 999, 0)] == [True, False, False, False]
    parents[20] = 1  # The launcher is gone: nothing is known to be Row-Bot's.
    parents[40] = 1
    assert not control_bar.same_row_bot()(40)
