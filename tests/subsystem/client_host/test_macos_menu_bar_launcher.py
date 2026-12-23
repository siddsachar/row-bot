"""The launcher draws the macOS menu-bar item for a 5.6 host (S13).

Background updates replace the launcher but never the signed app, so the menu drawn by the app never got its fixes.
From 5.6 the app names a claim file (ROW_BOT_HOST_MENU_CLAIM) and the launcher draws the item: whoever creates the
file first draws it, the other never does. An older app names none, and the launcher draws nothing. AppKit is
faked here; the app's side is tests/subsystem/installer/test_macos_host_menu_bar.py (macOS only).
"""
from __future__ import annotations

import os
import signal
import sys
import threading
from types import SimpleNamespace

import pytest

import row_bot.launcher as launcher

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

SEPARATOR = "---"
HOST_MENU = ["Open Row-Bot", "Open in Browser", "Restart to Update", SEPARATOR, "Show Buddy", "Hide Buddy", SEPARATOR,
             "Quit"]


# -- A fake AppKit, enough for the menu-bar item --------------------------------------------------------------------


class _NSObject:
    @classmethod
    def alloc(cls):
        return cls()

    def init(self):
        return self

    def performSelectorOnMainThread_withObject_waitUntilDone_(self, selector, value, _wait):
        assert selector == b"stopMenuBarLoop:"
        self.stop_loop(value)


class _ObjC:
    @staticmethod
    def namedSelector(_name, signature=None):
        return lambda function: function


class _Item:
    def __init__(self, title="", separator=False):
        self.title, self.separator, self.hidden, self.key, self.tag_value = title, separator, False, "", None

    @classmethod
    def alloc(cls):
        return cls()

    @classmethod
    def separatorItem(cls):
        return cls(SEPARATOR, separator=True)

    def initWithTitle_action_keyEquivalent_(self, title, action, key):
        self.title, self.action, self.key = title, action, key
        return self

    def setTarget_(self, target):
        self.target = target

    def setTag_(self, tag):
        self.tag_value = tag

    def tag(self):
        return self.tag_value

    def setHidden_(self, hidden):
        self.hidden = hidden

    def setTitle_(self, title):
        self.title = title


class _Menu:
    @classmethod
    def alloc(cls):
        return cls()

    def initWithTitle_(self, title):
        self.title, self.items, self.delegate = title, [], None
        return self

    def addItem_(self, item):
        self.items.append(item)

    def setDelegate_(self, delegate):
        self.delegate = delegate


class _Button:
    title = tooltip = None

    def setTitle_(self, value):
        self.title = value

    def setToolTip_(self, value):
        self.tooltip = value


class _StatusItem:
    def __init__(self):
        self.button_obj, self.menu = _Button(), None

    def button(self):
        return self.button_obj

    def setMenu_(self, menu):
        self.menu = menu


class _StatusBar:
    def __init__(self, fail=False):
        self.fail, self.items, self.removed = fail, [], []

    def statusItemWithLength_(self, _length):
        if self.fail:
            raise RuntimeError("no menu bar")
        self.items.append(_StatusItem())
        return self.items[-1]

    def removeStatusItem_(self, item):
        self.removed.append(item)


class _App:
    def __init__(self, during_run=None):
        self.policy, self.during_run, self.stopped, self.ran = None, during_run, threading.Event(), False

    def setActivationPolicy_(self, policy):
        self.policy = policy

    def run(self):
        self.ran = True
        if self.during_run is not None:
            self.during_run()
        assert self.stopped.wait(10), "the menu-bar loop was never stopped"

    def stop_(self, _sender):
        self.stopped.set()

    def postEvent_atStart_(self, _event, _at_start):
        pass


class _Timer:
    invalidated = False

    def invalidate(self):
        self.invalidated = True


def _modules(status_bar: _StatusBar, app: _App):
    appkit = SimpleNamespace(
        NSApplication=SimpleNamespace(sharedApplication=lambda: app),
        NSStatusBar=SimpleNamespace(systemStatusBar=lambda: status_bar),
        NSMenu=_Menu, NSMenuItem=_Item, NSVariableStatusItemLength=-1.0, NSApplicationActivationPolicyAccessory=1,
        NSEvent=SimpleNamespace(
            otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_=(
                lambda *_args: object())),
    )
    timers = []
    foundation = SimpleNamespace(
        NSObject=_NSObject,
        NSTimer=SimpleNamespace(timerWithTimeInterval_target_selector_userInfo_repeats_=(
            lambda *_args: timers.append(_Timer()) or timers[-1])),
        NSRunLoop=SimpleNamespace(currentRunLoop=lambda: SimpleNamespace(addTimer_forMode_=lambda *_args: None)),
        NSRunLoopCommonModes="common",
    )
    return appkit, foundation, _ObjC


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """A fake menu bar and app, the launcher's quit events, and the claim file a 5.6 host would name."""
    monkeypatch.setattr(launcher, "_EXIT_REQUESTED", threading.Event())
    monkeypatch.setattr(launcher, "_APP_QUIT_REQUESTED", threading.Event())
    monkeypatch.setattr(launcher, "_MENU_BAR_TARGET_CLASS", None)
    monkeypatch.setattr(launcher, "_launch_event", lambda *_args, **_kwargs: None)
    status_bar, app = _StatusBar(), _App()
    return SimpleNamespace(status_bar=status_bar, app=app, claim=tmp_path / "launcher-menu-1.claim",
                           modules=lambda: _modules(status_bar, app))


def _draw(mac) -> launcher._HostMenuBar:
    menu_bar = launcher._HostMenuBar.draw(mac.claim, modules=mac.modules())
    assert menu_bar is not None
    return menu_bar


def _titles(menu_bar) -> list[str]:
    return [item.title for item in menu_bar._menu.items]


def _click(menu_bar, title: str) -> None:
    item = next(item for item in menu_bar._menu.items if item.title.startswith(title))
    item.target.activate_item(item)


def _actions(**overrides) -> tuple[launcher._MenuBarActions, dict[str, threading.Event], list]:
    done = {name: threading.Event() for name in ("open", "browser", "show", "hide", "update")}
    calls = []

    def buddy(show):
        calls.append(("buddy", show))
        done["show" if show else "hide"].set()

    values = dict(
        open_window=lambda: calls.append("open") or done["open"].set(),
        open_browser=lambda: calls.append("browser") or done["browser"].set(),
        buddy=buddy,
        restart_to_update=lambda: calls.append("update") or done["update"].set() or "restarting",
        update_ready=lambda: None,
    )
    values.update(overrides)
    return launcher._MenuBarActions(**values), done, calls


# -- Who draws it ----------------------------------------------------------------------------------------------------


def test_the_hosts_claim_file_is_read_once_and_no_child_inherits_it(tmp_path, monkeypatch) -> None:
    claim = tmp_path / "launcher-menu-1.claim"
    monkeypatch.setenv(launcher._NATIVE_HOST_ENV, "1")
    monkeypatch.setenv(launcher._HOST_MENU_CLAIM_ENV, str(claim))

    assert launcher._take_host_menu_claim("darwin") == claim
    assert launcher._HOST_MENU_CLAIM_ENV not in launcher.os.environ
    assert launcher._take_host_menu_claim("darwin") is None


@pytest.mark.parametrize("platform, under_host, value", [
    ("darwin", False, "/tmp/menu-bar.claim"),   # not started by the Mac app
    ("win32", True, "/tmp/menu-bar.claim"),
    ("linux", True, "/tmp/menu-bar.claim"),
    ("darwin", True, "menu-bar.claim"),         # not a full path
])
def test_only_the_mac_apps_own_launcher_takes_a_claim(monkeypatch, platform, under_host, value) -> None:
    if under_host:
        monkeypatch.setenv(launcher._NATIVE_HOST_ENV, "1")
    else:
        monkeypatch.delenv(launcher._NATIVE_HOST_ENV, raising=False)
    monkeypatch.setenv(launcher._HOST_MENU_CLAIM_ENV, value)

    assert launcher._take_host_menu_claim(platform) is None
    assert launcher._HOST_MENU_CLAIM_ENV not in launcher.os.environ


def test_an_older_app_names_no_claim_so_the_launcher_draws_nothing(monkeypatch) -> None:
    """A 5.5 app draws its own item and starts the launcher with --no-tray --native and nothing else."""
    monkeypatch.setattr(launcher._HostMenuBar, "draw", lambda *_args, **_kwargs: pytest.fail("drew an item"))
    args = launcher._build_arg_parser().parse_args(["--no-tray", "--native"])

    assert launcher._menu_bar_for_the_host(None, args, direct=True) is None


@pytest.mark.parametrize("words", [["--server"], ["--no-tray", "--reset-db"], ["--no-tray", "--compact-chats"],
                                   ["--no-tray", "--restore-data"]], ids=" ".join)
def test_a_server_or_a_maintenance_run_draws_no_item(monkeypatch, tmp_path, words) -> None:
    monkeypatch.setattr(launcher._HostMenuBar, "draw", lambda *_args, **_kwargs: pytest.fail("drew an item"))
    args = launcher._build_arg_parser().parse_args(words)

    assert launcher._menu_bar_for_the_host(tmp_path / "claim", args, direct=True) is None


def test_the_launcher_draws_the_hosts_menu_when_it_claims_first(mac) -> None:
    menu_bar = _draw(mac)

    assert mac.claim.exists()  # the host sees it and draws none
    [item] = mac.status_bar.items
    assert (item.button_obj.title, item.button_obj.tooltip) == ("RB", "Row-Bot")
    assert item.menu is menu_bar._menu and _titles(menu_bar) == HOST_MENU
    assert [entry.key for entry in menu_bar._menu.items if entry.title == "Quit"] == ["q"]
    assert next(entry for entry in menu_bar._menu.items if entry.title == "Restart to Update").hidden
    assert mac.app.policy == 1  # an accessory: no Dock icon of its own


def test_the_launcher_draws_none_when_the_host_drew_its_own(mac) -> None:
    """The host gave up waiting and drew its item: a late launcher never draws a second one."""
    mac.claim.write_text("host\n", encoding="ascii")

    assert launcher._HostMenuBar.draw(mac.claim, modules=mac.modules()) is None
    assert mac.status_bar.items == []
    assert mac.claim.read_text(encoding="ascii") == "host\n"


def test_only_one_side_ever_wins_the_claim(tmp_path) -> None:
    claim = tmp_path / "launcher-menu-1.claim"

    assert launcher._claim_menu_bar(claim) is True
    assert launcher._claim_menu_bar(claim) is False


def test_a_launcher_run_as_row_bot_points_none_of_its_programs_at_row_bots_python(monkeypatch) -> None:
    """The Mac app runs a launcher that draws the item as Row-Bot (--run-python), which names Row-Bot's Python in
    PYTHONHOME and PYTHONEXECUTABLE. A person's shell command, and the Python it runs, must never inherit them."""
    monkeypatch.setenv(launcher._NATIVE_HOST_ENV, "1")
    monkeypatch.setenv("PYTHONHOME", sys.base_prefix)
    monkeypatch.setenv("PYTHONEXECUTABLE", sys.executable)

    launcher._forget_host_python("darwin")

    assert "PYTHONHOME" not in os.environ and "PYTHONEXECUTABLE" not in os.environ


@pytest.mark.parametrize(("platform", "under_host", "home"), [
    ("darwin", "1", "elsewhere"),  # one the person set: not Row-Bot's own, so not the app's to take away
    ("darwin", "", "own"),          # not started by the Mac app
    ("win32", "1", "own"),
])
def test_only_the_mac_apps_own_python_home_is_taken_away(monkeypatch, tmp_path, platform, under_host, home) -> None:
    monkeypatch.setenv(launcher._NATIVE_HOST_ENV, under_host)
    value = sys.base_prefix if home == "own" else str(tmp_path)
    monkeypatch.setenv("PYTHONHOME", value)

    launcher._forget_host_python(platform)

    assert os.environ["PYTHONHOME"] == value


def test_an_editors_row_bot_mcp_never_claims_the_item_and_prints_nothing_first(tmp_path, monkeypatch, capfd) -> None:
    """`row-bot mcp` is an editor's stdio bridge (E4): stdout is the MCP protocol. Under a 5.6 Mac app it must not
    claim or draw the menu-bar item, and nothing may reach stdout before the bridge runs."""
    import functools

    import row_bot.container_user as container_user
    import row_bot.editors.bridge as bridge

    claim = tmp_path / "launcher-menu-1.claim"
    monkeypatch.setenv(launcher._NATIVE_HOST_ENV, "1")
    monkeypatch.setenv(launcher._HOST_MENU_CLAIM_ENV, str(claim))
    monkeypatch.setattr(launcher, "_take_host_menu_claim",
                        functools.partial(launcher._take_host_menu_claim, "darwin"))
    monkeypatch.setattr(container_user, "run_as_container_user", lambda: None)
    monkeypatch.setattr(launcher, "_claim_menu_bar", lambda *_args: pytest.fail("claimed the menu-bar item"))
    monkeypatch.setattr(launcher._HostMenuBar, "draw", lambda *_args, **_kwargs: pytest.fail("drew an item"))
    bridged = []

    def editor_bridge(argv):
        out, _err = capfd.readouterr()
        bridged.append((argv, out, os.environ.get(launcher._HOST_MENU_CLAIM_ENV)))
        return 0

    monkeypatch.setattr(bridge, "main", editor_bridge)

    with pytest.raises(SystemExit) as ended:
        launcher.main(["mcp", "--editor", "cursor"])

    assert ended.value.code == 0
    assert bridged == [(["--editor", "cursor"], "", None)]  # nothing on stdout first; no claim handed on
    assert not claim.exists()


def test_without_appkit_the_launcher_claims_nothing(mac, monkeypatch) -> None:
    """The host waits, finds no claim and draws its own."""
    monkeypatch.setitem(sys.modules, "AppKit", None)

    assert launcher._HostMenuBar.draw(mac.claim) is None
    assert not mac.claim.exists()


def test_an_item_that_cannot_be_drawn_is_given_back_to_the_host(mac) -> None:
    mac.status_bar.fail = True

    assert launcher._HostMenuBar.draw(mac.claim, modules=mac.modules()) is None
    assert not mac.claim.exists()  # the host sees it go and draws its own


# -- What it does ----------------------------------------------------------------------------------------------------


def test_its_items_do_what_the_hosts_did_once_row_bot_runs(mac) -> None:
    menu_bar = _draw(mac)
    actions, done, calls = _actions()
    menu_bar.set_actions(actions)

    for title, name in (("Open Row-Bot", "open"), ("Open in Browser", "browser"), ("Show Buddy", "show"),
                        ("Hide Buddy", "hide")):
        _click(menu_bar, title)
        assert done[name].wait(5), title

    assert calls == ["open", "browser", ("buddy", True), ("buddy", False)]
    assert not launcher._EXIT_REQUESTED.is_set()


def test_while_row_bot_starts_its_items_wait_for_it(mac) -> None:
    menu_bar = _draw(mac)

    _click(menu_bar, "Open Row-Bot")
    _click(menu_bar, "Show Buddy")

    assert not menu_bar.ready
    assert mac.status_bar.removed == [] and not launcher._EXIT_REQUESTED.is_set()


def test_quit_quits_row_bot_and_the_app_as_row_bot_quit_does(mac) -> None:
    """R20: the item goes at once; the launcher stops everything, then ends the Mac app (_end_native_host)."""
    menu_bar = _draw(mac)
    [item] = mac.status_bar.items

    _click(menu_bar, "Quit")

    assert launcher._APP_QUIT_REQUESTED.is_set() and launcher._EXIT_REQUESTED.is_set()
    assert mac.status_bar.removed == [item]
    assert mac.app.stopped.is_set()


def test_restart_to_update_shows_while_an_update_waits_and_says_when_it_waits_for_work(mac) -> None:
    menu_bar = _draw(mac)
    ready = {"version": None}
    actions, done, _calls = _actions(update_ready=lambda: ready["version"],
                                     restart_to_update=lambda: done["update"].set() or "deferred")
    menu_bar.set_actions(actions)
    update = next(item for item in menu_bar._menu.items if item.title == "Restart to Update")

    menu_bar._menu.delegate.menu_needs_update(menu_bar._menu)
    assert update.hidden

    ready["version"] = "5.6.1"
    menu_bar._menu.delegate.menu_needs_update(menu_bar._menu)
    assert (update.hidden, update.title) == (False, "Restart to Update (5.6.1)")

    _click(menu_bar, "Restart to Update")
    assert done["update"].wait(5)
    for thread in threading.enumerate():
        if thread.name == "row-bot-menu-update":
            thread.join(5)
    menu_bar._menu.delegate.menu_needs_update(menu_bar._menu)
    assert update.title == "Restarting When Idle (5.6.1)"


@pytest.mark.parametrize("answer, alive, switched, relaunched", [
    ("restarting", True, False, False),
    ("deferred", True, False, False),
    ("unavailable", True, False, False),  # the app answered: its guard decides, nothing is forced
    ("unreachable", True, True, True),    # nothing listens: the switch happens here, Row-Bot starts again
    ("restarting", False, True, True),    # the server is gone
])
def test_restart_to_update_asks_the_app_and_switches_only_without_one(monkeypatch, answer, alive, switched,
                                                                      relaunched) -> None:
    events = []
    monkeypatch.setattr(launcher, "_request_update_apply", lambda port, server: answer)
    monkeypatch.setattr(launcher, "_switch_to_ready_update", lambda: events.append("switch") or True)
    monkeypatch.setattr(launcher, "quit_for_relaunch", lambda: events.append("relaunch"))

    launcher._restart_to_update_from_menu_bar(8092, SimpleNamespace(is_alive=alive))

    assert ("switch" in events, "relaunch" in events) == (switched, relaunched)


# -- The main thread runs AppKit; Row-Bot starts and runs beside it --------------------------------------------------


@pytest.fixture
def beside(mac, monkeypatch):
    """The launcher's parent is the Mac app 4321; what it sends the app is recorded."""
    ended = []
    monkeypatch.setattr(launcher, "_native_host_pid", lambda: 4321)
    monkeypatch.setattr(launcher.os, "getppid", lambda: 4321)
    monkeypatch.setattr(launcher.os, "kill", lambda pid, number: ended.append((pid, number)), raising=False)
    before = {number: signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)}
    yield SimpleNamespace(ended=ended, before=before)
    for number, handler in before.items():
        signal.signal(number, handler)


def test_row_bot_starts_on_a_worker_and_its_exit_code_is_the_launchers(mac, beside) -> None:
    menu_bar = _draw(mac)
    started = []

    def start():
        started.append(threading.current_thread() is threading.main_thread())
        raise SystemExit(75)  # Restart to Update: the Mac app starts the new version

    with pytest.raises(SystemExit) as stopped:
        launcher._run_beside_menu_bar(menu_bar, start)

    assert stopped.value.code == 75 and started == [False]
    assert mac.status_bar.removed  # the item went with it
    assert {number: signal.getsignal(number) for number in beside.before} == beside.before


def test_a_failed_start_fails_the_launcher(mac, beside) -> None:
    menu_bar = _draw(mac)

    def start():
        raise RuntimeError("the server did not start")

    with pytest.raises(RuntimeError, match="did not start"):
        launcher._run_beside_menu_bar(menu_bar, start)


def test_a_stop_while_row_bot_runs_stops_it_in_order(mac, beside) -> None:
    menu_bar = _draw(mac)
    actions, _done, _calls = _actions()
    cleaned_up = []

    def start():
        menu_bar.set_actions(actions)
        assert launcher._EXIT_REQUESTED.wait(10)  # as _block_until_interrupted: it stops the server, then returns
        cleaned_up.append(True)

    mac.app.during_run = lambda: _wait_until(lambda: menu_bar.ready) or signal.getsignal(signal.SIGTERM)(
        signal.SIGTERM, None)

    launcher._run_beside_menu_bar(menu_bar, start)

    assert cleaned_up == [True] and beside.ended == []


def test_a_failed_menu_bar_loop_gives_the_item_back_and_row_bot_runs_on(mac, beside) -> None:
    menu_bar = _draw(mac)
    actions, _done, _calls = _actions()
    seen = []

    def fail_once_ready():
        _wait_until(lambda: menu_bar.ready)
        raise RuntimeError("AppKit's loop broke")

    def start():
        menu_bar.set_actions(actions)
        # Running on: the host gets the item back, and nothing asked Row-Bot to stop.
        _wait_until(lambda: not mac.claim.exists())
        seen.append(launcher._EXIT_REQUESTED.is_set())

    mac.app.during_run = fail_once_ready
    launcher._run_beside_menu_bar(menu_bar, start)

    assert seen == [False] and beside.ended == []


def test_a_stop_while_row_bot_starts_ends_it_at_once(mac, beside) -> None:
    """As without the item: a stop then ends Python (the server stops at exit), and the host sent it."""
    menu_bar = _draw(mac)
    release = threading.Event()
    mac.app.during_run = lambda: signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
    try:
        with pytest.raises(SystemExit) as stopped:
            launcher._run_beside_menu_bar(menu_bar, lambda: release.wait(10))
    finally:
        release.set()

    assert stopped.value.code == 0
    assert beside.ended == []  # the app sent the stop: nothing to end


def test_quit_while_row_bot_starts_quits_it_and_the_app(mac, beside) -> None:
    menu_bar = _draw(mac)
    release = threading.Event()
    mac.app.during_run = lambda: _click(menu_bar, "Quit")
    try:
        with pytest.raises(SystemExit) as stopped:
            launcher._run_beside_menu_bar(menu_bar, lambda: release.wait(10))
    finally:
        release.set()

    assert stopped.value.code == 0
    assert beside.ended == [(4321, signal.SIGTERM)]  # the app quits too, and starts nothing again


def _wait_until(condition) -> None:
    deadline = threading.Event()
    for _ in range(200):
        if condition():
            return
        deadline.wait(0.025)
    raise AssertionError("never happened")


# -- The start: with and without the host's claim --------------------------------------------------------------------


@pytest.fixture
def start(tmp_path, monkeypatch):
    held: dict = {}
    runs = []
    monkeypatch.setattr(launcher, "_row_bot_data_dir", lambda: tmp_path)
    monkeypatch.setattr(launcher, "_LAUNCH_FILE_LOGGING", True)
    monkeypatch.setattr(launcher, "_held_instance_locks", held)
    monkeypatch.setattr(launcher, "_ACTIVE_TRAY", None)
    monkeypatch.setattr(launcher, "_EARLY_SPLASH_PROC", None)
    monkeypatch.setattr(launcher, "_has_display_server", lambda: False)
    monkeypatch.setattr(launcher, "_compact_chats_at_start", lambda: None)
    monkeypatch.setattr(launcher, "_run_direct", lambda args, **kwargs: runs.append(
        (threading.current_thread() is threading.main_thread(), kwargs.get("menu_bar"))))
    yield runs
    for lock in held.values():
        lock.release()


def test_without_the_hosts_claim_the_start_is_as_before(start, monkeypatch) -> None:
    monkeypatch.setattr(launcher, "_take_host_menu_claim", lambda: None)
    monkeypatch.setattr(launcher._HostMenuBar, "draw", lambda *_args, **_kwargs: pytest.fail("drew an item"))

    launcher.main(["--no-tray", "--native"])

    assert start == [(True, None)]  # on the main thread, with no item


def test_with_the_hosts_claim_row_bot_runs_beside_the_item(start, monkeypatch, tmp_path) -> None:
    ran = []
    stopped = threading.Event()

    class MenuBar:
        ready = False

        def run(self):
            ran.append(threading.current_thread() is threading.main_thread())
            assert stopped.wait(10)

        def stop(self):
            stopped.set()

    menu_bar = MenuBar()
    monkeypatch.setattr(launcher, "_take_host_menu_claim", lambda: tmp_path / "launcher-menu-1.claim")
    monkeypatch.setattr(launcher._HostMenuBar, "draw", lambda claim, modules=None: menu_bar)
    before = signal.getsignal(signal.SIGTERM)

    launcher.main(["--no-tray", "--native"])

    assert ran == [True] and start == [(False, menu_bar)]
    assert signal.getsignal(signal.SIGTERM) == before


# -- Direct mode gives the item its actions --------------------------------------------------------------------------


class _Window:
    pid = 2222

    def poll(self):
        return None

    def wait(self):
        return 0


def test_direct_mode_gives_the_item_its_actions_once_row_bot_runs(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(launcher, "_EXIT_REQUESTED", threading.Event())
    asked, browsed, given = [], [], []

    class FakeServer:
        is_alive = True

        def __init__(self, *_args, **_kwargs):
            self._proc = SimpleNamespace(pid=1111)

        def start(self, *_args, **_kwargs):
            pass

        def stop(self):
            pass

        @staticmethod
        def _terminate_process(proc, **_kwargs):
            pass

    class FakeControl:
        port, open_token, quit_token = 4567, "token", "quit"

        def __init__(self, *_args, **_kwargs):
            pass

        def start(self):
            pass

        def stop(self):
            pass

        def child_environment(self):
            return {}

    class MenuBar:
        def set_actions(self, actions):
            given.append(actions)

    def running(*_args, **_kwargs):
        [actions] = given
        actions.buddy(False)
        actions.buddy(True)
        assert actions.open_browser() is True
        for thread in threading.enumerate():
            if thread.name == "row-bot-open-browser":
                thread.join(5)

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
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
        "_block_until_interrupted": running,
        "_open_window": lambda port, control_port=None, page="": _Window(),
        "_open_in_browser": lambda port, page="": browsed.append(port),
        "_ask_window": lambda port, path, **_k: asked.append((port, path)) or True,
        "_apply_ready_update_on_quit": lambda: None,
    }.items():
        monkeypatch.setattr(launcher, name, value)
    args = SimpleNamespace(port=8092, host=None, no_ollama=True, no_splash=True, server=False, no_open=False,
                           native=True, browser=False)

    launcher._run_direct(args, menu_bar=MenuBar())

    assert asked == [(18092, "/buddy/hide"), (18092, "/buddy/show")]
    assert browsed == [8092]
