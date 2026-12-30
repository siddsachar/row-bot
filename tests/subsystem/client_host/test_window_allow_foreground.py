"""Row-Bot's window lets Cua Driver bring an app forward, the way Windows allows (computer use, 5.6).

Windows lets the process in front allow another process to set the foreground window
(``AllowSetForegroundWindow``). Row-Bot's window does that only when its launcher asks with the window's own token,
only for a process the launcher's own server started, and only while the window is the one in front. Windows
itself is faked: nothing here changes the foreground.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import threading

import pytest

from row_bot import launcher
from row_bot.window_foreground import TOKEN_HEADER, grant_foreground

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

TOKEN = "w" * 43


class _Windows:
    """Windows as the window's process sees it: who is in front, and what it was asked to allow."""

    def __init__(self, front: int) -> None:
        self.front = front
        self.allowed: list[int] = []

    def allow(self, pid: int) -> bool:
        self.allowed.append(pid)
        return True


def test_the_window_in_front_allows_the_process_once_with_its_token() -> None:
    windows = _Windows(front=os.getpid())

    assert grant_foreground("5100", TOKEN, TOKEN, front=lambda: windows.front, allow=windows.allow) is True
    assert windows.allowed == [5100]


@pytest.mark.parametrize("presented", ["", "x" * 43, TOKEN[:-1]])
def test_without_the_windows_token_nothing_is_allowed(presented: str) -> None:
    windows = _Windows(front=os.getpid())

    assert grant_foreground("5100", presented, TOKEN, front=lambda: windows.front, allow=windows.allow) is False
    # A window started without a token (an older launcher) allows nothing either.
    assert grant_foreground("5100", presented, "", front=lambda: windows.front, allow=windows.allow) is False
    assert windows.allowed == []


@pytest.mark.parametrize("pid", ["", "abc", "-1", "0", "+5100", "5100 ", "1e3", "٥١٠٠", "4294967296",
                                 "12345678901", "its own"])
def test_only_a_plain_process_id_other_than_its_own_is_allowed(pid: str) -> None:
    windows = _Windows(front=os.getpid())
    pid = str(os.getpid()) if pid == "its own" else pid

    assert grant_foreground(pid, TOKEN, TOKEN, front=lambda: windows.front, allow=windows.allow) is False
    assert windows.allowed == []


def test_a_window_that_is_not_in_front_allows_nothing() -> None:
    windows = _Windows(front=os.getpid() + 1)

    assert grant_foreground("5100", TOKEN, TOKEN, front=lambda: windows.front, allow=windows.allow) is False
    assert windows.allowed == []


class _Window(BaseHTTPRequestHandler):
    """The app window's control port: what the launcher asked, with which token."""

    asked: list[tuple[str, str]] = []

    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.asked.append((self.path, str(self.headers.get(TOKEN_HEADER) or "")))
        body = b'{"ok":true}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def window():
    _Window.asked = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Window)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


class _Server:
    """The server process the launcher started."""

    def __init__(self, pid: int, running: bool = True) -> None:
        self.pid = pid
        self._running = running

    def poll(self):
        return None if self._running else 0


def test_the_launcher_asks_its_window_only_for_a_process_its_server_started(window) -> None:
    port = window.server_address[1]
    # This test's own process stands for Cua Driver, started by its parent, the server.
    driver, server = os.getpid(), os.getppid()

    assert launcher._let_window_allow_foreground(driver, _Server(server), port) is True
    assert _Window.asked == [(f"/main/allow-foreground?pid={driver}", launcher._WINDOW_TOKEN)]

    # A process the server didn't start (here: the server's own parent), or no running server: never asked.
    assert launcher._let_window_allow_foreground(server, _Server(driver), port) is False
    assert launcher._let_window_allow_foreground(driver, _Server(server, running=False), port) is False
    assert launcher._let_window_allow_foreground(driver, None, port) is False
    assert len(_Window.asked) == 1
