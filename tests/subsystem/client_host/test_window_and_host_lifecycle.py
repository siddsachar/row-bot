"""The app window and the macOS host, as the launcher sees them (B382).

- A second start of Row-Bot (or the macOS app opened again) shows the window, or opens a
  new one when the old one has gone; Row-Bot in the browser opens the browser.
- The launcher quits, stopping the server and the window, when its macOS host has gone.
- Quitting Row-Bot from its window quits all of it (the host too); closing the window doesn't.
"""
from __future__ import annotations

import json
import os
import signal
import threading
from types import SimpleNamespace
from urllib.parse import quote

import pytest

import row_bot.launcher as launcher

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


class _Window:
    def __init__(self, pid: int, *, exit_code: int | None = None) -> None:
        self.pid = pid
        self.exit_code = exit_code
        self._exited = threading.Event()
        if exit_code is not None:
            self._exited.set()

    def poll(self) -> int | None:
        return self.exit_code

    def wait(self) -> int | None:
        self._exited.wait(5)
        return self.exit_code

    def end(self, code: int) -> None:
        self.exit_code = code
        self._exited.set()


@pytest.fixture
def events(monkeypatch):
    monkeypatch.setattr(launcher, "_EXIT_REQUESTED", threading.Event())
    monkeypatch.setattr(launcher, "_APP_QUIT_REQUESTED", threading.Event())
    return launcher


def _run_direct_with_a_second_start(tmp_path, monkeypatch, *, windows, native=True, window_answers=False,
                                    ask="open_window", ask_with=()):
    """Run the launcher in direct mode; while it runs, a second start (or the macOS menu-bar app's
    Open in Browser, ASK="open_browser") asks it to show Row-Bot."""
    opened, browsed, asked, terminated, pages = [], [], [], [], []
    controls = []

    class FakeServer:
        def __init__(self, port, host=None):
            self._proc = SimpleNamespace(pid=1111)

        def start(self, port=None, host=None):
            pass

        def stop(self):
            pass

        @staticmethod
        def _terminate_process(proc, *, label, timeout, kill_tree):
            terminated.append(proc.pid)

        is_alive = True

    class FakeControl:
        port = 4567
        open_token = "token"
        quit_token = "quit"

        def __init__(self, _restart, **options):
            controls.append(options)

        def start(self):
            pass

        def stop(self):
            pass

        def child_environment(self):
            return {}

    def second_start(server, owns_server, **_kwargs):
        assert controls[0][ask](*ask_with) is True
        for thread in threading.enumerate():
            if thread.name in {"row-bot-open-again", "row-bot-open-browser", "row-bot-open-link"}:
                thread.join(5)

    def open_window(port, control_port=None, page=""):
        opened.append(control_port)
        pages.append(page)
        return windows.pop(0)

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ROW_BOT_HOST", raising=False)
    monkeypatch.delenv(launcher._NATIVE_HOST_ENV, raising=False)
    for name, value in {
        "_launch_event": lambda *_a, **_k: None,
        "_maybe_start_ollama": lambda **_k: None,
        "_select_app_port": lambda preferred: 8092,
        "_claim_early_splash": lambda: None,
        "_stop_launcher_helper": lambda *_a, **_k: None,
        "_wait_for_server": lambda *_a, **_k: True,
        "_verify_install_when_ready": lambda *_a, **_k: None,
        "_has_display_server": lambda: True,
        "_find_free_port": lambda start, max_tries=50: 18092,
        "_RowBotProcess": FakeServer,
        "LauncherControlServer": FakeControl,
        "_block_until_interrupted": second_start,
        "_open_window": open_window,
        "_open_in_browser": lambda port, page="": browsed.append((port, page) if page else port),
        "_ask_window": lambda port, path, **_k: asked.append((port, path)) or window_answers,
        "_apply_ready_update_on_quit": lambda: None,
    }.items():
        monkeypatch.setattr(launcher, name, value)
    args = SimpleNamespace(port=8092, host=None, no_ollama=True, no_splash=True, server=False, no_open=False,
                           native=native, browser=not native)

    launcher._run_direct(args)

    state = json.loads((tmp_path / "launcher_state.json").read_text(encoding="utf-8"))
    return SimpleNamespace(opened=opened, browsed=browsed, asked=asked, terminated=terminated, pages=pages,
                           state=state)


def test_a_second_start_opens_a_new_window_when_the_old_one_has_gone(tmp_path, monkeypatch, events) -> None:
    gone, new = _Window(2222, exit_code=0), _Window(3333)

    run = _run_direct_with_a_second_start(tmp_path, monkeypatch, windows=[gone, new])

    assert run.opened == [18092, 18092]
    assert run.state["window_pid"] == 3333 and run.state["window_control_port"] == 18092
    assert run.state["control_port"] == 4567  # a later start still finds this launcher
    assert run.browsed == []
    assert run.terminated == [3333]  # quitting closes the window it opened


def test_only_the_first_window_opens_on_the_chat_that_waits_for_the_restart(tmp_path, monkeypatch, events) -> None:
    monkeypatch.setattr(launcher, "_page_after_restart", lambda _host: "conversations/chat-a")

    run = _run_direct_with_a_second_start(tmp_path, monkeypatch,
                                          windows=[_Window(2222, exit_code=0), _Window(3333)])

    assert run.pages == ["conversations/chat-a", ""]  # Opened again later: Home.


def test_a_second_start_shows_the_window_that_is_still_open(tmp_path, monkeypatch, events) -> None:
    run = _run_direct_with_a_second_start(tmp_path, monkeypatch, windows=[_Window(2222)], window_answers=True)

    assert run.asked == [(18092, "/main/show")]
    assert run.opened == [18092] and run.state["window_pid"] == 2222


_LINK = "row-bot://add-app?url=https%3A%2F%2Fmcp.example.com%2Fmcp"
_PAGE = "settings/apps?add=https%3A%2F%2Fmcp.example.com%2Fmcp"


def test_an_install_link_from_a_second_start_opens_in_the_open_window(tmp_path, monkeypatch, events) -> None:
    """EC-M1: the window is asked for Add from link or file, filled in; it checks the page again."""
    run = _run_direct_with_a_second_start(tmp_path, monkeypatch, windows=[_Window(2222)], window_answers=True,
                                          ask="open_link", ask_with=(_LINK,))

    assert run.asked == [(18092, "/main/add-app?page=" + quote(_PAGE))]
    assert run.opened == [18092]


def test_an_install_link_opens_a_new_window_on_its_page_when_the_old_one_has_gone(
    tmp_path, monkeypatch, events
) -> None:
    run = _run_direct_with_a_second_start(tmp_path, monkeypatch, windows=[_Window(2222, exit_code=0), _Window(3333)],
                                          ask="open_link", ask_with=(_LINK,))

    assert run.pages == ["", _PAGE]


def test_an_install_link_opens_its_page_in_the_browser_for_row_bot_in_the_browser(
    tmp_path, monkeypatch, events
) -> None:
    run = _run_direct_with_a_second_start(tmp_path, monkeypatch, windows=[], native=False,
                                          ask="open_link", ask_with=(_LINK,))

    assert run.browsed == [8092, (8092, _PAGE)]


def test_a_refused_install_link_brings_the_open_window_forward_saying_so(tmp_path, monkeypatch, events) -> None:
    run = _run_direct_with_a_second_start(tmp_path, monkeypatch, windows=[_Window(2222)], window_answers=True,
                                          ask="open_link", ask_with=("",))

    assert run.asked == [(18092, "/main/add-app?page=" + quote(launcher.REFUSED_PAGE))]
    assert run.opened == [18092]


def test_a_refused_install_link_opens_add_from_link_saying_so(tmp_path, monkeypatch, events) -> None:
    run = _run_direct_with_a_second_start(tmp_path, monkeypatch, windows=[], native=False,
                                          ask="open_link", ask_with=("row-bot://add-app?url=http%3A%2F%2Fx.example",))

    assert run.browsed == [8092, (8092, launcher.REFUSED_PAGE)]


def test_the_tray_opens_an_install_link_where_row_bot_is_and_refuses_while_quitting(monkeypatch) -> None:
    monkeypatch.setattr(launcher, "_create_tray_backend", lambda _entries: object())
    tray = launcher.RowBotTray(no_ollama=True)
    tray._server = SimpleNamespace(is_alive=True)
    seen: list = []
    alive = [True]
    monkeypatch.setattr(tray, "_is_window_alive", lambda: alive[0])
    monkeypatch.setattr(launcher, "_ask_window", lambda port, path, **_k: seen.append(("asked", path)) or True)
    monkeypatch.setattr(launcher, "_load_window_mode", lambda: "native")
    monkeypatch.setattr(launcher, "_open_in_browser", lambda port, page="": seen.append(("browser", page)))
    monkeypatch.setattr(tray, "_launch_window", lambda page="": seen.append(("window", page)))

    tray._open_page(_PAGE)  # the window is open: it is asked
    alive[0] = False
    tray._open_page(_PAGE)  # no window: one opens on the page
    monkeypatch.setattr(launcher, "_load_window_mode", lambda: "browser")
    tray._open_page(_PAGE)  # Row-Bot in the browser: a tab on the page

    assert seen == [("asked", "/main/add-app?page=" + quote(_PAGE)), ("window", _PAGE), ("browser", _PAGE)]
    tray._quitting = True
    assert tray._open_link_for_second_start(_LINK) is False


def test_a_window_that_does_not_answer_is_replaced(tmp_path, monkeypatch, events) -> None:
    stuck, new = _Window(2222), _Window(3333)

    run = _run_direct_with_a_second_start(tmp_path, monkeypatch, windows=[stuck, new])

    assert run.terminated[0] == 2222 and run.state["window_pid"] == 3333


def test_a_second_start_opens_the_browser_for_row_bot_in_the_browser(tmp_path, monkeypatch, events) -> None:
    run = _run_direct_with_a_second_start(tmp_path, monkeypatch, windows=[], native=False)

    assert run.browsed == [8092, 8092]  # once at the start, once for the second start
    assert run.opened == []


def test_the_menu_bar_apps_open_in_browser_opens_a_signed_in_tab(tmp_path, monkeypatch, events) -> None:
    """R31: the launcher opens it (only it holds the server's secret); the window is left alone."""
    run = _run_direct_with_a_second_start(tmp_path, monkeypatch, windows=[_Window(2222)], ask="open_browser")

    assert run.browsed == [8092]
    assert run.opened == [18092] and run.asked == []


def test_the_tray_answers_open_in_browser_unless_quitting(monkeypatch) -> None:
    monkeypatch.setattr(launcher, "_create_tray_backend", lambda _entries: object())
    tray = launcher.RowBotTray(no_ollama=True)
    opened = threading.Event()
    monkeypatch.setattr(tray, "_on_open_browser", opened.set)

    assert tray._open_browser_from_control() is True
    assert opened.wait(5)
    opened.clear()
    tray._quitting = True
    assert tray._open_browser_from_control() is False
    assert not opened.is_set()


def test_row_bot_quit_quits_the_macos_host_too(monkeypatch, events) -> None:
    """R20: `row-bot --quit` quits all of Row-Bot, as the window's Quit does: the menu-bar item goes."""
    killed = []
    monkeypatch.setattr(launcher.os, "getppid", lambda: 4321)
    monkeypatch.setattr(launcher.os, "kill", lambda pid, sig: killed.append((pid, sig)), raising=False)

    launcher._quit_from_control()
    launcher._end_native_host(4321)

    assert launcher._EXIT_REQUESTED.is_set()
    assert killed == [(4321, signal.SIGTERM)]


def test_the_launcher_quits_when_its_macos_host_has_gone(monkeypatch, events) -> None:
    parents = iter([4321, 4321, 1])
    monkeypatch.setattr(launcher.os, "getppid", lambda: next(parents, 1))

    watcher = launcher._stop_when_host_quits(4321, interval=0.01)
    watcher.join(5)

    assert launcher._EXIT_REQUESTED.is_set()
    assert not launcher._APP_QUIT_REQUESTED.is_set()  # the host is gone: nothing to end


def test_only_the_macos_host_is_watched(monkeypatch) -> None:
    monkeypatch.delenv(launcher._NATIVE_HOST_ENV, raising=False)
    assert launcher._native_host_pid() is None
    assert launcher._stop_when_host_quits(None) is None


@pytest.mark.skipif(os.name != "posix", reason="the macOS host's launcher")
def test_the_macos_host_is_the_launchers_parent(monkeypatch) -> None:
    monkeypatch.setenv(launcher._NATIVE_HOST_ENV, "1")
    assert launcher._native_host_pid() == os.getppid()


def test_quitting_from_the_window_quits_row_bot_and_its_host(monkeypatch, events) -> None:
    killed = []
    monkeypatch.setattr(launcher.os, "getppid", lambda: 4321)
    monkeypatch.setattr(launcher.os, "kill", lambda pid, sig: killed.append((pid, sig)), raising=False)
    window = _Window(2222)

    launcher._quit_app_when_window_quits(window)
    window.end(launcher._WINDOW_QUIT_EXIT_CODE)
    assert launcher._EXIT_REQUESTED.wait(5)
    launcher._end_native_host(4321)

    assert launcher._APP_QUIT_REQUESTED.is_set()
    assert killed == [(4321, signal.SIGTERM)]


def test_closing_the_window_leaves_row_bot_running(monkeypatch, events) -> None:
    killed = []
    monkeypatch.setattr(launcher.os, "kill", lambda pid, sig: killed.append((pid, sig)), raising=False)
    window = _Window(2222)

    watcher = launcher._quit_app_when_window_quits(window)
    window.end(0)
    watcher.join(5)
    launcher._end_native_host(4321)

    assert not launcher._EXIT_REQUESTED.is_set()
    assert killed == []
