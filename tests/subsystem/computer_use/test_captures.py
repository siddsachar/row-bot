"""Row-Bot's own layers leave copies of the screen for a moment and always come back (Windows)."""

from __future__ import annotations

import sys

import pytest

from row_bot.computer_use import captures
from row_bot.computer_use.captures import OUT_SECONDS, OutOfCaptures

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


class Windows:
    """The process's layers and its timers, without a desktop."""

    def __init__(self) -> None:
        self.layers, self.out = [11, 12], set()
        self.refuses: set[tuple[int, bool]] = set()
        self.timers: list[tuple[float, object]] = []
        self.lease = OutOfCaptures(layers=self._listed, set_out=self._set, later=self._later)
        self.broken = False

    def _listed(self) -> list[int]:
        assert self.timers, "the way back is there before any layer leaves"
        if self.broken:
            raise OSError("the desktop is gone")
        return self.layers

    def _set(self, window: int, out: bool) -> bool:
        if (window, out) in self.refuses:
            return False
        (self.out.add if out else self.out.discard)(window)
        return True

    def _later(self, seconds, work):
        entry = (seconds, work)
        self.timers.append(entry)
        return lambda: entry in self.timers and self.timers.remove(entry)

    def time_passes(self) -> None:
        for entry in list(self.timers):
            if entry in self.timers:
                self.timers.remove(entry)
                entry[1]()


def test_the_layers_leave_and_come_back_when_asked():
    desk = Windows()

    assert desk.lease.leave() and desk.out == {11, 12}
    assert desk.lease.back() and desk.out == set() and desk.timers == []


def test_the_layers_come_back_by_themselves_when_nobody_asks():
    """The server went away, or its request to put them back never came."""

    desk = Windows()
    desk.lease.leave()
    assert [seconds for seconds, _work in desk.timers] == [OUT_SECONDS]

    desk.time_passes()

    assert desk.out == set() and desk.timers == []


def test_a_layer_that_doesnt_come_back_at_once_is_tried_until_it_does():
    desk = Windows()
    desk.refuses.add((12, False))
    desk.lease.leave()

    assert desk.lease.back() is False and desk.out == {12} and len(desk.timers) == 1
    desk.time_passes()
    assert desk.out == {12} and len(desk.timers) == 1
    desk.refuses.clear()
    desk.time_passes()

    assert desk.out == set() and desk.timers == []


def test_a_layer_that_doesnt_leave_is_said_and_the_others_still_come_back():
    desk = Windows()
    desk.refuses.add((12, True))

    assert desk.lease.leave() is False and desk.out == {11}
    desk.time_passes()

    assert desk.out == set()


def test_an_older_time_that_ends_late_doesnt_bring_back_the_layers_of_a_newer_copy():
    desk = Windows()
    desk.lease.leave()
    [(_seconds, first)] = desk.timers
    desk.lease.leave()

    first()  # It had fired already when the newer copy began.

    assert desk.out == {11, 12} and len(desk.timers) == 1
    desk.time_passes()
    assert desk.out == set()


def test_a_desktop_that_doesnt_answer_is_not_a_yes():
    desk = Windows()
    desk.broken = True

    assert desk.lease.leave() is False
    desk.time_passes()
    assert desk.timers == []


def test_off_windows_no_window_counts_as_out(monkeypatch):
    monkeypatch.setattr(captures.sys, "platform", "darwin")

    assert captures.is_out(11) is False and OutOfCaptures().leave() is True  # No layers, so nothing to do.


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own answer")
def test_windows_itself_says_that_only_this_process_s_layers_are_out():
    """Two real windows that never show: one titled as Row-Bot's pill, one not."""

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                       *[ctypes.c_int] * 4, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE,
                                       wintypes.LPVOID]
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    pill, other = (user32.CreateWindowExW(0, "STATIC", title, 0x80000000, 0, 0, 40, 40, None, None, None, None)
                   for title in ("Row-Bot pill", "Notes"))
    try:
        assert pill and other and not captures.is_out(pill)
        lease = OutOfCaptures()

        assert lease.leave() and captures.is_out(pill) and not captures.is_out(other)
        assert lease.back() and not captures.is_out(pill)
    finally:
        user32.DestroyWindow(pill)
        user32.DestroyWindow(other)
