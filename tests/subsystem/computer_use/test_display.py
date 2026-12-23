"""What Windows itself says about a window, asked of a real one that is never shown."""

from __future__ import annotations

import sys
import threading

import pytest

from row_bot.computer_use import display

pytestmark = pytest.mark.platform


def test_a_mac_whose_private_window_call_is_missing_goes_on_to_activating_the_app_and_says_so_once(monkeypatch, caplog):
    """_AXUIElementCreateWithRemoteToken is private: a macOS without it, or a failing call, is never a crash."""

    def missing(_pid: int, _window_id: int):
        raise AttributeError("dlsym(RTLD_DEFAULT, _AXUIElementCreateWithRemoteToken): symbol not found")

    monkeypatch.setattr(display.sys, "platform", "darwin")
    monkeypatch.setattr(display, "_mac_window", missing)
    monkeypatch.setattr(display, "_raise_failed_said", False)
    with caplog.at_level("INFO", logger=display.logger.name):
        assert display.raise_window(3001, 701) is False
        assert display.raise_window(3001, 701) is False
    said = [record for record in caplog.records if "activating its app instead" in record.getMessage()]
    assert len(said) == 1 and said[0].levelname == "INFO" and "symbol not found" in said[0].getMessage()


def test_row_bots_own_picture_that_takes_too_long_is_none(monkeypatch, caplog):
    """A copy of the screen that doesn't finish in time (a desktop too busy to answer) gives no picture."""

    from contextlib import nullcontext

    release = threading.Event()
    monkeypatch.setattr(display.sys, "platform", "win32")
    monkeypatch.setattr(display, "_physical", nullcontext)
    monkeypatch.setattr(display, "_shown", lambda _window_id: True)
    monkeypatch.setattr(display, "picture_of_its_own", lambda *_args: release.wait(10) and None)
    monkeypatch.setattr(display, "OWN_PICTURE_SECONDS", 0.01)
    try:
        with caplog.at_level("INFO", logger=display.logger.name):
            assert display.own_picture(5105, 5001) is None
    finally:
        release.set()
    assert any("took too long" in record.getMessage() for record in caplog.records)


def test_only_row_bots_own_processes_are_row_bots(monkeypatch):
    """This process is Row-Bot's; the process that started it only when Row-Bot's launcher did (it says so)."""

    import os

    monkeypatch.delenv("ROW_BOT_NATIVE", raising=False)
    assert display.row_bot_process(os.getpid())
    assert not display.row_bot_process(os.getppid())

    monkeypatch.setenv("ROW_BOT_NATIVE", "1")
    assert display.row_bot_process(os.getppid())


def test_row_bots_own_picture_is_never_taken_off_windows(monkeypatch):
    monkeypatch.setattr(display.sys, "platform", "darwin")
    monkeypatch.setattr(display, "picture_of_its_own", lambda *_args: pytest.fail("no picture off Windows"))

    assert display.own_picture(5105, 5001) is None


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


def test_how_long_the_desktop_has_had_no_input_is_said_on_windows_only(monkeypatch):
    if sys.platform == "win32":
        idle = display.idle_seconds()
        assert idle is not None and 0 <= idle < 49.8 * 24 * 3600  # GetLastInputInfo's tick count wraps after 49.7 days.
    monkeypatch.setattr(display.sys, "platform", "darwin")
    assert display.idle_seconds() is None
