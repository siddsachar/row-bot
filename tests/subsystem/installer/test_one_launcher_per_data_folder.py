"""One Row-Bot launcher per data folder (B214).

Starting Row-Bot again while it ran (a shortcut, the Start menu) started a
second instance on the next port against the same profile, with its own
channels and schedulers: the running app was probed through the launcher ping,
which needs a launch secret the new launcher doesn't have. Now the first
launcher holds a lock in the data folder; a second start asks it to show its
window and exits, and never starts a server while the lock is held.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import threading
import time
from urllib.parse import quote

import pytest

from row_bot import launcher
from row_bot.access.launcher_control import LauncherControlServer, LauncherControlStatus, request_open_link

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    held: dict = {}
    started: list[str] = []
    monkeypatch.setattr(launcher, "_row_bot_data_dir", lambda: tmp_path)
    monkeypatch.setattr(launcher, "_LAUNCH_FILE_LOGGING", True)
    monkeypatch.setattr(launcher, "_held_instance_locks", held)
    # A start that gets as far as the tray sets these; they go back after the test.
    monkeypatch.setattr(launcher, "_ACTIVE_TRAY", None)
    monkeypatch.setattr(launcher, "_EARLY_SPLASH_PROC", None)
    monkeypatch.setattr(launcher, "_INSTANCE_WAIT_SECONDS", 1.0)
    monkeypatch.setattr(launcher, "_has_display_server", lambda: True)
    monkeypatch.setattr(launcher, "_show_splash", lambda port: started.append("splash"))
    monkeypatch.setattr(launcher, "_open_in_browser",
                        lambda port, page="": started.append(f"browser:{port}" + (f"/{page}" if page else "")))
    monkeypatch.setattr(launcher, "_run_direct", lambda args: started.extend(
        ([f"page:{args.install_page}"] if args.install_page else []) + ["server"]))
    monkeypatch.setattr(launcher, "_reset_all_local_dbs", lambda: started.append("reset") or 0)

    class Tray:
        def __init__(self, **kwargs):
            if kwargs.get("first_page"):
                started.append(f"page:{kwargs['first_page']}")

        def run(self):
            started.append("server")

    monkeypatch.setattr(launcher, "RowBotTray", Tray)
    yield tmp_path, started
    for lock in held.values():
        lock.release()


def _hold(folder):
    lock = launcher._InstanceLock(folder / "launcher.lock")
    assert lock.acquire()
    return lock


def _state(folder, *, phase: str, control: LauncherControlServer | None = None) -> None:
    state = {"app": launcher.APP_PING_ID, "pid": os.getpid(), "port": 8080, "phase": phase,
             "session": "first-launch"}
    if control is not None:
        state.update(control_port=control.port, open_token=control.open_token)
    (folder / "launcher_state.json").write_text(json.dumps(state), encoding="utf-8")


def _control(open_window) -> LauncherControlServer:
    control = LauncherControlServer(lambda: None, open_window=open_window)
    control.start()
    return control


def test_a_second_start_shows_the_running_app_and_starts_nothing(data_dir) -> None:
    folder, started = data_dir
    first = _hold(folder)
    opened = threading.Event()
    control = _control(lambda: opened.set() or True)
    _state(folder, phase="running", control=control)
    try:
        with pytest.raises(SystemExit) as done:
            launcher.main([])
    finally:
        control.stop()
        first.release()

    assert done.value.code == 0
    assert opened.is_set()
    assert started == []


def test_a_second_start_while_the_first_is_starting_leaves_the_window_to_it(data_dir, caplog) -> None:
    folder, started = data_dir
    first = _hold(folder)
    _state(folder, phase="starting")
    try:
        with caplog.at_level("INFO", logger="row_bot.launcher"), pytest.raises(SystemExit) as done:
            launcher.main([])
    finally:
        first.release()

    assert done.value.code == 0
    assert started == []
    assert "starting" in caplog.text


def test_a_headless_instance_is_opened_in_the_browser(data_dir) -> None:
    folder, started = data_dir
    first = _hold(folder)
    control = _control(None)
    _state(folder, phase="running", control=control)
    try:
        with pytest.raises(SystemExit) as done:
            launcher.main([])
    finally:
        control.stop()
        first.release()

    assert done.value.code == 0
    assert started == ["browser:8080"]


_LINK = "row-bot://add-app?url=https%3A%2F%2Fmcp.example.com%2Fmcp"
_PAGE = "settings/apps?add=https%3A%2F%2Fmcp.example.com%2Fmcp"


def test_a_second_start_with_an_install_link_hands_the_link_over(data_dir) -> None:
    """EC-M1: the running launcher opens the link; this start starts nothing."""
    folder, started = data_dir
    first = _hold(folder)
    links: list[str] = []
    control = LauncherControlServer(lambda: None, open_window=lambda: True,
                                    open_link=lambda link: links.append(link) or True)
    control.start()
    _state(folder, phase="running", control=control)
    try:
        with pytest.raises(SystemExit) as done:
            launcher.main(["--open-link", _LINK])
    finally:
        control.stop()
        first.release()

    assert done.value.code == 0
    assert links == [_LINK]
    assert started == []


_REFUSED = [
    ["--open-link", "row-bot://add-app?url=https%3A%2F%2Fmcp.example.com%2Fmcp%3Fapi_key%3Dsk-live-1"],
    ["--open-link", "row-bot://add-app?url=http%3A%2F%2Fmcp.example.com"],
    ["--open-link", _LINK + "&command=calc"],
    ["--open-link", _LINK, "--reset-db"],
    ["--open-link", _LINK + "a" * 9000],
]


def _open_refused(argv, monkeypatch, caplog) -> None:
    monkeypatch.setattr(launcher, "_INSTANCE_WAIT_SECONDS", 60.0)  # At once: asking again would run into this.
    began = time.monotonic()
    with caplog.at_level("INFO"), pytest.raises(SystemExit) as done:
        launcher.main(argv)
    assert done.value.code == 0 and time.monotonic() - began < 30
    assert "did not answer" not in caplog.text
    assert "sk-live-1" not in caplog.text and "mcp.example.com" not in caplog.text


@pytest.mark.parametrize("argv", _REFUSED)
def test_a_refused_install_link_is_said_at_once_by_the_running_row_bot(data_dir, monkeypatch, caplog, argv) -> None:
    """U150: it did nothing and said nothing, and the second start asked again for 30 seconds."""
    folder, started = data_dir
    first = _hold(folder)
    asked: list[str] = []
    control = LauncherControlServer(lambda: None, open_link=lambda link: asked.append(link) or True)
    control.start()
    _state(folder, phase="running", control=control)
    try:
        _open_refused(argv, monkeypatch, caplog)
    finally:
        control.stop()
        first.release()

    assert asked == [""]  # The link itself goes nowhere.
    assert launcher._install_link_page("") == launcher.REFUSED_PAGE
    assert started == []


@pytest.mark.parametrize("window", ["open", "closed", "never"])
def test_an_older_running_row_bot_that_only_refuses_a_link_is_made_to_say_so(
    data_dir, monkeypatch, caplog, window
) -> None:
    folder, started = data_dir
    first = _hold(folder)
    asked: list[tuple] = []

    def open_window() -> bool:
        asked.append(("open-window",))
        if window == "closed":
            state = json.loads((folder / "launcher_state.json").read_text(encoding="utf-8"))
            (folder / "launcher_state.json").write_text(
                json.dumps({**state, "window_control_port": 18080}), encoding="utf-8")
        return True

    control = _control(open_window)
    monkeypatch.setattr(launcher, "request_open_link", lambda *_a: LauncherControlStatus.LINK_REFUSED)
    monkeypatch.setattr(launcher, "_ask_window",
                        lambda port, path, **_k: bool(port) and (asked.append((port, path)) or True))
    monkeypatch.setattr(launcher, "_NEW_WINDOW_SECONDS", 0.6)
    monkeypatch.setattr(launcher, "_NEW_WINDOW_PAGE_SECONDS", 0.6)
    _state(folder, phase="running", control=control)
    if window == "open":
        state = json.loads((folder / "launcher_state.json").read_text(encoding="utf-8"))
        (folder / "launcher_state.json").write_text(
            json.dumps({**state, "window_control_port": 18080}), encoding="utf-8")
    try:
        _open_refused(_REFUSED[0], monkeypatch, caplog)
    finally:
        control.stop()
        first.release()

    says = (18080, "/main/add-app?page=" + quote(launcher.REFUSED_PAGE))
    assert asked[:1] == ([says] if window == "open" else [("open-window",)])
    assert set(asked[1:]) == ({says} if window == "closed" else set())
    assert started == ([f"browser:8080/{launcher.REFUSED_PAGE}"] if window == "never" else [])


def test_a_launcher_that_answers_400_has_refused_the_link_and_is_not_silent() -> None:
    class Older(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(400)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args) -> None:
            pass

    older = HTTPServer(("127.0.0.1", 0), Older)
    threading.Thread(target=older.serve_forever, daemon=True).start()
    try:
        assert request_open_link(older.server_port, "t" * 43, "") is LauncherControlStatus.LINK_REFUSED
    finally:
        older.shutdown()
        older.server_close()
    assert request_open_link(older.server_port, "t" * 43, "", timeout=0.5) is LauncherControlStatus.ERROR


def test_an_install_link_waits_for_a_launcher_that_is_still_starting(data_dir) -> None:
    folder, started = data_dir
    first = _hold(folder)
    links: list[str] = []
    control = LauncherControlServer(lambda: None, open_link=lambda link: links.append(link) or True)
    control.start()
    _state(folder, phase="starting")
    timer = threading.Timer(0.3, lambda: _state(folder, phase="running", control=control))
    timer.start()
    try:
        with pytest.raises(SystemExit) as done:
            launcher.main(["--open-link", _LINK])
    finally:
        timer.join()
        control.stop()
        first.release()

    assert done.value.code == 0
    assert links == [_LINK]
    assert started == []


def test_a_first_start_with_an_install_link_opens_on_add_from_link(data_dir) -> None:
    _folder, started = data_dir
    launcher.main(["--open-link", _LINK])
    assert started == ["splash", f"page:{_PAGE}", "server"]


def test_the_macos_menu_bar_apps_window_flags_may_come_with_a_link(data_dir) -> None:
    _folder, started = data_dir
    launcher.main(["--no-tray", "--native", "--open-link", _LINK])
    assert started == ["splash", f"page:{_PAGE}", "server"]


@pytest.mark.parametrize("argv", [
    ["--open-link", _LINK, "--reset-db"],
    ["--open-link", _LINK, "--open-link", _LINK],
    ["--no-tray", "--open-link", _LINK, "--server"],
    ["--open-link"],
    ["--reset-db", "--open-link", _LINK],
    ["--open-link", 'row-bot://add-app?url=x" --reset-db "'],
    ["--open-link", "row-bot://add-app?url=https%3A%2F%2Fmcp.example.com%2Fmcp%3Fapi_key%3Dsk-live-1"],
])
def test_an_install_link_with_anything_beside_or_in_it_is_refused_and_does_nothing_else(
    data_dir, caplog, argv
) -> None:
    """A link that broke out of its quotes can't add options: only Add from link or file, saying it was refused."""
    _folder, started = data_dir
    with caplog.at_level("INFO", logger="row_bot.launcher"):
        launcher.main(argv)
    assert started == ["splash", f"page:{launcher.REFUSED_PAGE}", "server"]
    assert "sk-live-1" not in caplog.text and "mcp.example.com" not in caplog.text


def test_a_second_server_start_is_refused_at_once(data_dir, caplog, monkeypatch) -> None:
    folder, started = data_dir
    first = _hold(folder)
    control = _control(lambda: True)
    _state(folder, phase="running", control=control)
    monkeypatch.setattr(launcher, "_INSTANCE_WAIT_SECONDS", 60.0)
    try:
        with caplog.at_level("ERROR", logger="row_bot.launcher"), pytest.raises(SystemExit) as done:
            launcher.main(["--server", "--no-open"])
    finally:
        control.stop()
        first.release()

    assert done.value.code == 1
    assert started == []
    assert "already running" in caplog.text


def test_resetting_data_is_refused_while_row_bot_runs(data_dir) -> None:
    folder, started = data_dir
    first = _hold(folder)
    try:
        with pytest.raises(SystemExit) as done:
            launcher.main(["--reset-db"])
    finally:
        first.release()

    assert done.value.code == 1
    assert started == []


def test_a_second_start_takes_over_once_the_first_has_quit(data_dir) -> None:
    folder, started = data_dir
    first = _hold(folder)
    control = _control(lambda: False)  # quitting: it refuses to show a window
    _state(folder, phase="running", control=control)
    threading.Timer(0.3, first.release).start()
    try:
        launcher.main([])
    finally:
        control.stop()

    assert started == ["splash", "server"]
    state = json.loads((folder / "launcher_state.json").read_text(encoding="utf-8"))
    assert state["pid"] == os.getpid() and state["session"] == launcher._LAUNCH_SESSION_ID


def test_nothing_starts_when_the_running_launcher_never_answers(data_dir) -> None:
    folder, started = data_dir
    first = _hold(folder)
    try:
        with pytest.raises(SystemExit) as done:
            launcher.main([])
    finally:
        first.release()

    assert done.value.code == 1
    assert started == []


def test_the_first_launcher_says_it_is_starting_then_how_to_reach_it(data_dir) -> None:
    folder, started = data_dir
    launcher.main([])
    starting = json.loads((folder / "launcher_state.json").read_text(encoding="utf-8"))
    assert started == ["splash", "server"]
    assert starting["phase"] == "starting" and starting["pid"] == os.getpid()

    control = _control(lambda: True)
    reach = (control.port, control.open_token)
    try:
        launcher._write_launcher_state(port=8080, mode="native", owns_server=True,
                                       launcher_control=control)
    finally:
        control.stop()
    running = json.loads((folder / "launcher_state.json").read_text(encoding="utf-8"))
    assert running["phase"] == "running"
    assert (running["control_port"], running["open_token"]) == reach


def test_quit_asks_the_running_launcher_to_quit_and_waits_until_it_has(data_dir) -> None:
    """VF8: `row-bot --quit` (and Windows closing Row-Bot.exe) quits as the tray's Quit does."""
    folder, started = data_dir
    first = _hold(folder)
    control = LauncherControlServer(lambda: None, quit_launcher=first.release)
    control.start()
    state = {"app": launcher.APP_PING_ID, "pid": os.getpid(), "port": 8080, "phase": "running",
             "control_port": control.port, "quit_token": control.quit_token}
    (folder / "launcher_state.json").write_text(json.dumps(state), encoding="utf-8")
    try:
        with pytest.raises(SystemExit) as done:
            launcher.main(["--quit"])
    finally:
        control.stop()
        first.release()
    assert done.value.code == 0
    assert started == [], "quitting starts nothing"


def test_quit_with_nothing_running_says_so(data_dir, caplog) -> None:
    folder, started = data_dir
    with caplog.at_level("INFO", logger="row_bot.launcher"), pytest.raises(SystemExit) as done:
        launcher.main(["--quit"])
    assert done.value.code == 0
    assert "isn't running" in caplog.text
    assert started == []


def test_quit_fails_when_the_running_launcher_never_answers(data_dir) -> None:
    folder, started = data_dir
    first = _hold(folder)
    _state(folder, phase="running")
    try:
        with pytest.raises(SystemExit) as done:
            launcher.main(["--quit"])
    finally:
        first.release()
    assert done.value.code == 1
    assert started == []


def test_the_quit_token_stays_in_this_accounts_launcher_state(data_dir, caplog) -> None:
    """VF8: the token is written for this account only, never logged, never given to the app's server."""
    folder, _started = data_dir
    control = LauncherControlServer(lambda: None, quit_launcher=lambda: None)
    control.start()
    try:
        with caplog.at_level("DEBUG"):
            launcher._write_launcher_state(port=8080, mode="native", owns_server=True, launcher_control=control)
        state_file = folder / "launcher_state.json"
        assert json.loads(state_file.read_text(encoding="utf-8"))["quit_token"] == control.quit_token
        if os.name == "posix":
            assert state_file.stat().st_mode & 0o777 == 0o600
        logged = caplog.text + "".join(
            path.read_text(encoding="utf-8", errors="replace") for path in folder.rglob("*.log")
        )
        assert control.quit_token not in logged
        assert control.quit_token not in json.dumps(control.child_environment())
    finally:
        control.stop()
