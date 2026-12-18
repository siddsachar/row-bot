"""What Windows itself says about a window, asked of a real one that is never shown."""

from __future__ import annotations

import sys
import threading

import pytest

from row_bot.computer_use import display

pytestmark = pytest.mark.platform


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_a_window_answers_only_while_its_app_takes_messages():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    user32.CreateWindowExW.restype = wintypes.HWND
    made, ready, stop_work, quit_app = [], threading.Event(), threading.Event(), threading.Event()

    def app() -> None:
        made.append(user32.CreateWindowExW(0, "STATIC", "Row-Bot test", 0, 0, 0, 10, 10, None, None, None, None))
        ready.set()
        stop_work.wait(10)  # Busy: messages wait.
        message = wintypes.MSG()
        while not quit_app.wait(0.005):
            while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                user32.DispatchMessageW(ctypes.byref(message))
        user32.DestroyWindow(wintypes.HWND(made[0]))

    thread = threading.Thread(target=app, daemon=True)
    thread.start()
    try:
        assert ready.wait(10) and made[0]
        assert not display.answers(made[0], 50)
        stop_work.set()
        assert display.answers(made[0], 5000)
    finally:
        stop_work.set()
        quit_app.set()
        thread.join(10)
    assert display.answers(made[0])  # A window that is gone isn't a busy one: the read says so itself.


def test_where_nobody_can_say_an_app_answers():
    assert display.answers(0)
