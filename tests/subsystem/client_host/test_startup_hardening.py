import importlib
import asyncio
import json
import logging
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import textwrap
import builtins
from types import ModuleType, SimpleNamespace

from PIL import Image
import pytest
import row_bot.launcher as launcher
import row_bot.startup_diagnostics as startup_diagnostics
from row_bot import older_running


pytestmark = pytest.mark.platform


def test_preflight_reports_broken_torchcodec(monkeypatch, caplog):
    def fake_find_spec(package):
        return object() if package == "torchcodec" else None

    def fake_import_module(package):
        if package == "torchcodec":
            raise OSError("libtorchcodec_core4.dll could not load")
        raise AssertionError(package)

    patched = []

    monkeypatch.setattr(startup_diagnostics.importlib.util, "find_spec", fake_find_spec)
    monkeypatch.setattr(startup_diagnostics.importlib, "import_module", fake_import_module)
    monkeypatch.setattr(startup_diagnostics, "_disable_transformers_torchcodec", lambda log: patched.append(log))

    with caplog.at_level(logging.WARNING):
        issues = startup_diagnostics.preflight_optional_native_packages()

    assert len(issues) == 1
    assert issues[0].package == "torchcodec"
    assert "libtorchcodec_core4.dll" in issues[0].error
    assert "pip uninstall -y torchcodec" in issues[0].recovery_hint
    assert patched
    assert "Optional package 'torchcodec' is installed but cannot be imported" in caplog.text


def test_launcher_hints_for_torchcodec_dll_failure():
    hints = launcher._startup_failure_hints(
        "OSError: Could not load this library: E:\\Row-Bot\\Row-Bot\\python\\Lib\\site-packages\\torchcodec\\libtorchcodec_core4.dll",
        python_executable="E:\\Row-Bot\\Row-Bot\\python\\python.exe",
    )

    assert any("broken optional TorchCodec" in hint for hint in hints)
    assert any('"E:\\Row-Bot\\Row-Bot\\python\\python.exe" -m pip uninstall -y torchcodec' in hint for hint in hints)


def test_launcher_hints_for_linux_opencv_native_failure():
    hints = launcher._startup_failure_hints(
        "ImportError: libGL.so.1: cannot open shared object file while importing cv2"
    )

    assert any("OpenCV/Linux native dependency" in hint for hint in hints)
    assert any("libgl1" in hint for hint in hints)


def test_launcher_hints_for_numpy_x86_v2_failure():
    hints = launcher._startup_failure_hints(
        "RuntimeError: NumPy was built with baseline optimizations: "
        "(X86_V2) but your machine doesn't support: (X86_V2)."
    )

    assert any("NumPy/native wheel startup failure" in hint for hint in hints)
    assert any("x86-64-v2" in hint for hint in hints)


def test_launcher_logs_app_tail_on_startup_failure(tmp_path, caplog):
    log_path = tmp_path / "row_bot_app.log"
    log_path.write_text("line one\nTraceback\nImportError: libGL.so.1 missing\n", encoding="utf-8")
    server = launcher._RowBotProcess(port=8123)
    server._log_file = log_path
    server._proc = None

    with caplog.at_level(logging.ERROR):
        launcher._log_startup_failure_context(server, 8123, "app process exited before readiness")

    assert "failed to become ready on port 8123" in caplog.text
    assert "ImportError: libGL.so.1 missing" in caplog.text
    assert "OpenCV/Linux native dependency" in caplog.text


def test_startup_timeout_env(monkeypatch):
    monkeypatch.setenv("ROW_BOT_STARTUP_TIMEOUT", "180")
    assert launcher._startup_timeout() == 180

    monkeypatch.setenv("ROW_BOT_STARTUP_TIMEOUT", "not-a-number")
    assert launcher._startup_timeout() == 120


@pytest.mark.slow
def test_preflight_handles_real_broken_optional_package_subprocess(tmp_path):
    package_dir = tmp_path / "torchcodec"
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text(
        'raise OSError("Could not load this library: libtorchcodec_core4.dll")\n',
        encoding="utf-8",
    )

    code = textwrap.dedent(
        """
        import logging
        import row_bot.startup_diagnostics as startup_diagnostics

        logging.basicConfig(level=logging.WARNING, format="%(message)s")
        issues = startup_diagnostics.preflight_optional_native_packages()
        print(len(issues))
        print(issues[0].package)
        print(issues[0].recovery_hint)
        """
    )
    env = dict(os.environ)
    root = Path(__file__).resolve().parents[3]
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(tmp_path), str(root / "src"), str(root), env.get("PYTHONPATH", "")) if part
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        text=True,
        capture_output=True,
        env=env,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "1" in result.stdout
    assert "torchcodec" in result.stdout
    assert "pip uninstall -y torchcodec" in result.stdout
    assert "Optional package 'torchcodec' is installed but cannot be imported" in result.stderr


def test_auto_start_channels_are_scheduled_in_background(monkeypatch):
    app_module = importlib.import_module("row_bot.app")
    from row_bot.application import live_updates
    from row_bot.channels import registry as channel_registry

    invalidations: list[str] = []
    monkeypatch.setattr(channel_registry, "clear_agent_cache_if_loaded", lambda: invalidations.append("clear"))
    live = live_updates.LiveUpdates()
    monkeypatch.setattr(live_updates, "live_updates", live)

    class FakeChannel:
        name = "fake"
        display_name = "Fake"

        def __init__(self) -> None:
            self.started = False

        async def start(self) -> bool:
            await asyncio.sleep(0)
            self.started = True
            return True

    async def run_check() -> None:
        channel = FakeChannel()
        task = app_module._schedule_auto_start_channels([channel])
        assert task is not None
        assert channel.started is False
        await task
        assert channel.started is True
        assert invalidations == ["clear"]
        # Monitor hears at once that a channel set to start with Row-Bot is running (B408).
        assert live.frame()["topics"]["monitor"] >= 1

    asyncio.run(run_check())


def test_chats_hear_what_became_of_their_messages_though_the_agent_repair_failed(monkeypatch):
    app_module = importlib.import_module("row_bot.app")
    from row_bot import agent_orchestrator, linked_conversations

    def fails(**_kwargs):
        raise OSError("The database is locked")

    recovered: list[object] = []
    monkeypatch.setattr(agent_orchestrator, "repair_interrupted_orchestrations_batch", fails)
    monkeypatch.setattr(linked_conversations, "recover", recovered.append)

    asyncio.run(app_module._repair_orchestration_recovery_batch())

    assert len(recovered) == 1


def test_sms_webhook_registration_is_scheduled_in_background(monkeypatch):
    import row_bot.channels.sms as sms

    calls: list[str] = []
    monkeypatch.setattr(sms, "_auto_register_twilio_webhook", lambda url: calls.append(url))

    async def run_check() -> None:
        task = sms._schedule_twilio_webhook_registration("https://example.test")
        assert task is not None
        assert calls == []
        await task
        assert calls == ["https://example.test"]

    asyncio.run(run_check())


@pytest.mark.slow
def test_app_import_survives_broken_cv2_module(tmp_path):
    fake_cv2 = tmp_path / "cv2.py"
    fake_cv2.write_text('raise OSError("libGL.so.1: cannot open shared object file")\n', encoding="utf-8")
    code = "import row_bot.app; print('app-import-ok')"
    env = dict(os.environ)
    root = Path(__file__).resolve().parents[3]
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(tmp_path), str(root / "src"), str(root), env.get("PYTHONPATH", "")) if part
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        text=True,
        capture_output=True,
        env=env,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "app-import-ok" in result.stdout


def test_vision_degrades_when_cv2_native_import_fails(monkeypatch):
    import row_bot.vision as vision

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "cv2":
            raise OSError("libGL.so.1: cannot open shared object file")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(vision, "_cv2_mod", None)
    monkeypatch.setattr(vision, "_cv2_error", None)
    monkeypatch.setattr(builtins, "__import__", fake_import)

    svc = vision.VisionService()

    assert svc.enabled in (True, False)
    assert vision.list_cameras() == []
    assert vision.capture_frame() is None
    status = vision.native_backend_status()
    assert status["opencv_available"] is False
    assert "libGL.so.1" in str(status["opencv_error"])


def test_splash_helper_immediate_failure_returns_quickly(tmp_path, monkeypatch, caplog):
    class FakePopen:
        pid = 101

        def __init__(self, cmd, **kwargs):  # noqa: ARG002
            kwargs["stdout"].write("ImportError: DLL load failed while importing _tkinter\n")

        def poll(self):
            return 1

    monkeypatch.setattr(launcher, "_row_bot_data_dir", lambda: tmp_path)
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.delenv("ROW_BOT_SPLASH_CONSOLE_FALLBACK", raising=False)
    monkeypatch.setattr(launcher.subprocess, "Popen", FakePopen)

    with caplog.at_level(logging.WARNING):
        assert launcher._show_splash(port=8123, timeout=1.0) is None

    assert "splash_tk helper exited before ready" in caplog.text
    assert "DLL load failed" in caplog.text



def test_native_window_process_finds_row_bot_without_an_installed_package(monkeypatch):
    """The window script imports Row-Bot's Buddy modules; the macOS app's bundled
    interpreter has no path file for them, so the launcher hands the package's
    folder to the window process itself."""
    started = {}

    class FakeWindow:
        stdin = SimpleNamespace(write=lambda _text: None, close=lambda: None)
        pid = 4321

        def poll(self):
            return None

        def wait(self):
            return 0

    def fake_popen(args, **kwargs):
        started["args"] = args
        started["env"] = kwargs.get("env")
        Path(kwargs["env"]["ROW_BOT_WINDOW_READY_FILE"]).write_text("ready", encoding="utf-8")
        return FakeWindow()

    monkeypatch.setattr(launcher, "_has_display_server", lambda: True)
    monkeypatch.setattr(launcher.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(launcher.time, "sleep", lambda _seconds: None)
    monkeypatch.setenv("PYTHONPATH", "elsewhere")

    assert launcher._open_window(8123) is not None
    paths = started["env"]["PYTHONPATH"].split(os.pathsep)
    assert (Path(paths[0]) / "row_bot" / "launcher.py").is_file()
    assert paths[1:] == ["elsewhere"]

def test_a_saved_window_mode_is_read_even_with_a_bom(tmp_path, monkeypatch):
    """Notepad can save app_config.json with a BOM; it then asked the window question again (T2)."""
    monkeypatch.setattr(launcher, "_row_bot_data_dir", lambda: tmp_path)
    (tmp_path / "app_config.json").write_text('{"window_mode": "native"}', encoding="utf-8-sig")

    assert launcher._load_window_mode() == "native"


@pytest.mark.parametrize(("saved", "mode"), [
    (None, "native"), ({"window_mode": "ask"}, "native"), ({"window_mode": "native"}, "native"),
    ({"window_mode": "browser"}, "browser"),
])
def test_row_bot_opens_its_window_unless_the_browser_was_chosen(tmp_path, monkeypatch, saved, mode):
    """No question at start: "ask", the default before 5.4, opens the app window like no choice at all."""
    monkeypatch.setattr(launcher, "_row_bot_data_dir", lambda: tmp_path)
    if saved is not None:
        (tmp_path / "app_config.json").write_text(json.dumps(saved), encoding="utf-8")

    assert launcher._load_window_mode() == mode


class _Window:
    """A stand-in window process: it loads its page after ``loads_after`` looks, or dies after ``dies_after``."""

    def __init__(self, ready_file, *, loads_after=None, dies_after=None, code=1, pid=5150):
        self.ready_file, self.loads_after, self.dies_after = Path(ready_file), loads_after, dies_after
        self.code, self.pid, self.looks, self.returncode, self.ended = code, pid, 0, None, threading.Event()
        self.stdin = SimpleNamespace(write=lambda _text: None, close=lambda: None)

    def poll(self):
        self.looks += 1
        if self.loads_after is not None and self.looks >= self.loads_after:
            self.ready_file.write_text("ready\n", encoding="utf-8")
        if self.dies_after is not None and self.looks >= self.dies_after:
            self.returncode = self.code
        return self.returncode

    def terminate(self):
        self.returncode = 1
        self.ended.set()

    def wait(self, timeout=None):
        self.ended.wait(timeout)
        return self.returncode


@pytest.fixture
def window_start(tmp_path, monkeypatch):
    """Starts ``_open_window`` with a stand-in window; returns what it returned and the pages the browser opened."""
    monkeypatch.setattr(launcher, "_row_bot_data_dir", lambda: tmp_path)
    monkeypatch.setattr(launcher, "_has_display_server", lambda: True)
    monkeypatch.setattr(launcher, "_end_with_this_launcher", lambda _proc: False)
    monkeypatch.setattr(launcher, "_launch_event", lambda *_args, **_fields: None)
    monkeypatch.setattr(launcher, "_BROWSER_AFTER_WINDOW_FAILED", threading.Event())
    monkeypatch.setattr(launcher, "_ENDED_HERE", set())
    monkeypatch.setattr(launcher.time, "sleep", lambda _seconds: None)
    browser, made, watchers = [], [], []
    monkeypatch.setattr(launcher.webbrowser, "open", browser.append)
    watch = launcher._open_browser_if_window_fails
    monkeypatch.setattr(launcher, "_open_browser_if_window_fails",
                        lambda window, port: watchers.append(watch(window, port)) or watchers[-1])

    def start(**behaviour):

        def popen(_args, **kwargs):
            made.append(_Window(kwargs["env"]["ROW_BOT_WINDOW_READY_FILE"], **behaviour))
            return made[0]

        monkeypatch.setattr(launcher.subprocess, "Popen", popen)
        return launcher._open_window(8123, 18123), made[0], browser

    start.watchers = watchers
    yield start
    # Close the stand-in windows and wait for their watchers here: a watcher woken later would open
    # the browser into the next test's list.
    for window in made:
        if window.returncode is None:
            window.returncode = 0
        window.ended.set()
    for watcher in watchers:
        watcher.join(2)


def test_a_window_that_loads_its_page_is_the_app_and_no_browser_opens(window_start):
    opened, window, browser = window_start(loads_after=3)

    assert opened is window and browser == []
    assert not window.ready_file.exists()


def test_a_window_that_dies_while_starting_opens_the_browser_even_after_half_a_second(window_start):
    # It used to be looked at once, 0.5 s in; a window takes about 1.7 s to start (F20).
    opened, window, browser = window_start(dies_after=20)

    assert opened is None and window.looks >= 20
    assert browser == ["http://127.0.0.1:8123/app-v2/"]


def test_a_window_that_never_loads_is_ended_and_the_browser_opens(window_start, monkeypatch):
    monkeypatch.setattr(launcher, "_WINDOW_READY_TIMEOUT", 0.3)

    opened, window, browser = window_start()

    assert opened is None and window.ended.is_set()
    assert browser == ["http://127.0.0.1:8123/app-v2/"]


@pytest.mark.parametrize(("code", "ended_here", "browser_after"), [
    (3221225477, False, 1),  # crashed: the browser opens
    (0, False, 0),  # closed: Row-Bot stays in the tray
    (launcher._WINDOW_QUIT_EXIT_CODE, False, 0),  # quit from the window
    (-signal.SIGTERM, False, 0),  # asked to end, as the Mac's Quit does before the launcher hears of it
    (-11, False, 1),  # crashed, on a Mac or Linux (SIGSEGV)
    (-9, False, 1),  # killed, as when memory runs out
    (1, True, 0),  # ended by this launcher (quit, reopen, update)
])
def test_a_window_that_ends_after_it_opened_opens_the_browser_only_when_it_failed(
        window_start, code, ended_here, browser_after):
    opened, window, browser = window_start(loads_after=1)
    [watcher] = window_start.watchers
    if ended_here:
        launcher._RowBotProcess._terminate_process(window, label="Row-Bot window", timeout=1)
    else:
        window.returncode = code
        window.ended.set()
    watcher.join(2)

    assert opened is window and not watcher.is_alive()
    assert browser == ["http://127.0.0.1:8123/app-v2/"] * browser_after


def test_main_requests_early_splash_before_tray_start(monkeypatch):
    calls = []

    class FakeSplashProc:
        def poll(self):
            return None

    class FakeTray:
        def __init__(self, **kwargs):
            calls.append(("tray_init", kwargs))

        def run(self):
            calls.append(("tray_run", launcher._claim_early_splash() is not None))

    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(launcher, "_show_splash", lambda port: calls.append(("splash", port)) or FakeSplashProc())
    monkeypatch.setattr(launcher, "_has_display_server", lambda: True)
    monkeypatch.setattr(launcher, "RowBotTray", FakeTray)
    monkeypatch.setattr(launcher, "_ACTIVE_TRAY", None)
    monkeypatch.setattr(launcher, "_EARLY_SPLASH_PROC", None)
    monkeypatch.delenv("ROW_BOT_HOST", raising=False)

    launcher.main(["--no-ollama"])

    assert calls[0][0] == "splash"
    assert calls[1][0] == "tray_init"
    assert calls[1][1]["host"] == "127.0.0.1"
    assert ("tray_run", True) in calls


def test_main_passes_cli_host_over_environment_to_tray(monkeypatch):
    captured = {}

    class FakeTray:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def run(self):
            captured["ran"] = True

    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(launcher, "RowBotTray", FakeTray)
    monkeypatch.setattr(launcher, "_ACTIVE_TRAY", None)
    monkeypatch.setenv("ROW_BOT_HOST", "0.0.0.0")

    launcher.main(
        [
            "--no-splash",
            "--no-ollama",
            "--host",
            "192.168.1.20",
        ]
    )

    assert captured["host"] == "192.168.1.20"
    assert captured["ran"] is True


def test_tray_builds_server_with_resolved_environment_host(monkeypatch):
    captured = {}

    class FakeServer:
        def __init__(self, port, host=None):
            captured["port"] = port
            captured["host"] = host

    monkeypatch.setenv("ROW_BOT_HOST", "0.0.0.0")
    monkeypatch.setattr(launcher, "_RowBotProcess", FakeServer)
    monkeypatch.setattr(launcher, "_create_tray_backend", lambda _entries: object())

    tray = launcher.RowBotTray(no_ollama=True)

    assert tray._host == "0.0.0.0"
    assert captured == {"port": 8080, "host": "0.0.0.0"}


def _install_fake_appkit(monkeypatch, events, setup_ready: threading.Event | None = None):
    class FakeNSObject:
        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            return self

    class FakeObjC(ModuleType):
        def namedSelector(self, _selector):
            return lambda func: func

    class FakeApp:
        def __init__(self):
            self.activation_policy = None
            self.run_called = False
            self.stopped = False

        def setActivationPolicy_(self, policy):
            self.activation_policy = policy
            events.append("activation_policy")

        def run(self):
            events.append("app_run")
            self.run_called = True
            if setup_ready is not None:
                assert setup_ready.wait(1.0)

        def stop_(self, _sender):
            self.stopped = True

        def postEvent_atStart_(self, _event, _at_start):
            events.append("post_stop_event")

    class FakeButton:
        def __init__(self):
            self.images = []
            self.tooltips = []
            self.hidden = None
            self.title = ""
            self.image_positions = []

        def setImage_(self, image):
            self.images.append(image)

        def setImagePosition_(self, value):
            self.image_positions.append(value)

        def setTitle_(self, value):
            self.title = value

        def setToolTip_(self, value):
            self.tooltips.append(value)

        def setHidden_(self, value):
            self.hidden = value

    class FakeStatusItem:
        def __init__(self):
            self.button_obj = FakeButton()
            self.menu = None
            self.visible_values = []
            self.length_values = []

        def button(self):
            return self.button_obj

        def setMenu_(self, menu):
            self.menu = menu

        def setVisible_(self, visible):
            self.visible_values.append(visible)
            events.append(("visible", visible))

        def setLength_(self, length):
            self.length_values.append(length)
            events.append(("length", length))

    class FakeStatusBar:
        def __init__(self):
            self.status_item = FakeStatusItem()
            self.removed = []

        def statusItemWithLength_(self, length):
            events.append(("status_item", length))
            return self.status_item

        def thickness(self):
            return 22

        def removeStatusItem_(self, item):
            self.removed.append(item)

    class FakeMenu:
        def __init__(self):
            self.title = ""
            self.items = []

        @classmethod
        def alloc(cls):
            return cls()

        def initWithTitle_(self, title):
            self.title = title
            return self

        def setAutoenablesItems_(self, value):
            self.autoenables = value

        def addItem_(self, item):
            self.items.append(item)

    class FakeMenuItem:
        def __init__(self):
            self.title = ""
            self.target = None
            self.tag_value = None
            self.enabled = True
            self.separator = False

        @classmethod
        def alloc(cls):
            return cls()

        @classmethod
        def separatorItem(cls):
            item = cls()
            item.separator = True
            return item

        def initWithTitle_action_keyEquivalent_(self, title, action, key):
            self.title = title
            self.action = action
            self.key = key
            return self

        def setTarget_(self, target):
            self.target = target

        def setTag_(self, tag):
            self.tag_value = tag

        def tag(self):
            return self.tag_value

        def setEnabled_(self, enabled):
            self.enabled = enabled

    class FakeNSImage:
        @classmethod
        def alloc(cls):
            return cls()

        def initWithData_(self, data):
            self.data = data
            return self

    fake_app = FakeApp()
    fake_status_bar = FakeStatusBar()

    fake_appkit = ModuleType("AppKit")
    fake_appkit.NSApplication = SimpleNamespace(sharedApplication=lambda: fake_app)
    fake_appkit.NSStatusBar = SimpleNamespace(systemStatusBar=lambda: fake_status_bar)
    fake_appkit.NSVariableStatusItemLength = -1
    fake_appkit.NSApplicationActivationPolicyAccessory = 1
    fake_appkit.NSImageLeft = 2
    fake_appkit.NSMenu = FakeMenu
    fake_appkit.NSMenuItem = FakeMenuItem
    fake_appkit.NSImage = FakeNSImage
    fake_appkit.NSEvent = SimpleNamespace()
    fake_appkit.NSApplicationDefined = 15
    fake_appkit.NSPoint = lambda x, y: (x, y)

    fake_foundation = ModuleType("Foundation")
    fake_foundation.NSObject = FakeNSObject
    fake_foundation.NSData = lambda payload: payload

    fake_apphelper = ModuleType("PyObjCTools.AppHelper")
    fake_apphelper.callAfter = lambda func, *args, **kwargs: func(*args, **kwargs)
    fake_pyobjc_tools = ModuleType("PyObjCTools")
    fake_pyobjc_tools.AppHelper = fake_apphelper

    monkeypatch.setitem(sys.modules, "AppKit", fake_appkit)
    monkeypatch.setitem(sys.modules, "Foundation", fake_foundation)
    monkeypatch.setitem(sys.modules, "objc", FakeObjC("objc"))
    monkeypatch.setitem(sys.modules, "PyObjCTools", fake_pyobjc_tools)
    monkeypatch.setitem(sys.modules, "PyObjCTools.AppHelper", fake_apphelper)
    monkeypatch.setattr(launcher, "_MAC_STATUS_ITEM_DELEGATE_CLASS", None, raising=False)
    monkeypatch.setattr(launcher, "_get_icon", lambda state: Image.new("RGBA", (64, 64), (0, 255, 0, 255)))
    return SimpleNamespace(app=fake_app, status_bar=fake_status_bar)


def test_macos_native_status_item_is_visible_before_launcher_startup(monkeypatch):
    events = []
    setup_ready = threading.Event()
    fake = _install_fake_appkit(monkeypatch, events, setup_ready)

    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.delenv("ROW_BOT_MAC_TRAY_BACKEND", raising=False)
    monkeypatch.setattr(launcher, "_launch_event", lambda event, **fields: events.append((event, fields)))

    tray = launcher.RowBotTray(no_ollama=True)
    monkeypatch.setattr(tray, "_run_startup_sequence", lambda: events.append("startup") or setup_ready.set())

    tray.run()

    assert isinstance(tray._icon, launcher._MacStatusItemBackend)
    assert fake.app.run_called
    assert fake.status_bar.status_item.visible_values == [False, True]
    assert fake.status_bar.status_item.length_values
    assert all(value >= launcher._MAC_STATUS_ITEM_MIN_LENGTH for value in fake.status_bar.status_item.length_values)
    assert fake.status_bar.status_item.button_obj.title == "RB"
    assert fake.status_bar.status_item.button_obj.images
    assert ("tray_status_item_visible", {"backend": "appkit", "visible": True}) in events
    assert events.index(("visible", True)) < events.index("startup")


def test_native_macos_status_item_wires_menu_callbacks(monkeypatch):
    events = []
    fake = _install_fake_appkit(monkeypatch, events)
    calls = []
    menu_entries = (
        launcher._TrayMenuEntry("Open Row-Bot", lambda *_args: calls.append("open"), default=True),
        launcher._tray_separator(),
        launcher._TrayMenuEntry("Quit", lambda *_args: calls.append("quit")),
    )
    monkeypatch.setattr(launcher, "_launch_event", lambda *args, **kwargs: None)

    backend = launcher._MacStatusItemBackend(menu_entries)

    menu_items = fake.status_bar.status_item.menu.items
    assert [item.title for item in menu_items if not item.separator] == ["Open Row-Bot", "Quit"]
    backend._activate_menu_item(menu_items[0])
    backend._activate_menu_item(menu_items[2])
    assert calls == ["open", "quit"]


def test_macos_appkit_import_failure_falls_back_to_pystray(monkeypatch):
    events = []

    class FakeMenu:
        SEPARATOR = object()

        def __init__(self, *items):
            self.items = items

    class FakeMenuItem:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    class FakeIcon:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.visible = False

        def run(self, setup=None):
            if setup is not None:
                setup(self)

        def stop(self):
            pass

    fake_pystray = SimpleNamespace(Menu=FakeMenu, MenuItem=FakeMenuItem, Icon=FakeIcon)
    monkeypatch.setitem(sys.modules, "pystray", fake_pystray)
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.delenv("ROW_BOT_MAC_TRAY_BACKEND", raising=False)
    monkeypatch.setattr(launcher, "_launch_event", lambda event, **fields: events.append((event, fields)))
    monkeypatch.setattr(launcher, "_get_icon", lambda state: object())

    real_import = builtins.__import__

    def _raise_for_appkit(name, *args, **kwargs):
        if name == "AppKit":
            raise ImportError("no AppKit")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _raise_for_appkit)

    backend = launcher._create_tray_backend((launcher._TrayMenuEntry("Quit", lambda *_args: None),))

    assert isinstance(backend, launcher._PystrayTrayBackend)
    assert any(event == "tray_backend_import_failed" for event, _fields in events)
    assert any(event == "tray_backend_fallback" for event, _fields in events)


def test_macos_pystray_fallback_sets_visible_before_launcher_startup(monkeypatch):
    events = []

    class FakeMenu:
        SEPARATOR = object()

        def __init__(self, *items):
            self.items = items

    class FakeMenuItem:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    class FakeIcon:
        def __init__(self, **kwargs):
            events.append("icon_init")
            self.kwargs = kwargs
            self._visible = False

        @property
        def visible(self):
            return self._visible

        @visible.setter
        def visible(self, value):
            self._visible = value
            events.append(("visible", value))

        def run(self, setup=None):
            events.append("icon_run")
            assert setup is not None
            setup(self)

        def stop(self):
            events.append("icon_stop")

    fake_pystray = SimpleNamespace(Menu=FakeMenu, MenuItem=FakeMenuItem, Icon=FakeIcon)
    monkeypatch.setitem(sys.modules, "pystray", fake_pystray)
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.setenv("ROW_BOT_MAC_TRAY_BACKEND", "pystray")
    monkeypatch.setattr(launcher, "_get_icon", lambda state: object())
    monkeypatch.setattr(launcher, "_launch_event", lambda *args, **kwargs: None)

    tray = launcher.RowBotTray(no_ollama=True)
    monkeypatch.setattr(tray, "_run_startup_sequence", lambda: events.append("startup"))

    tray.run()

    assert events[:2] == ["icon_init", "icon_run"]
    assert ("visible", True) in events
    assert events.index("icon_run") < events.index("startup")
    assert events.index(("visible", True)) < events.index("startup")


def test_launcher_state_records_native_window_control(tmp_path, monkeypatch):
    events = []
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(launcher, "_launch_event", lambda event, **fields: events.append((event, fields)))

    launcher._write_launcher_state(
        port=8091,
        mode="native",
        owns_server=True,
        window_control_port=18091,
        window_pid=12345,
    )

    state_path = tmp_path / "launcher_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))

    assert state["app"] == launcher.APP_PING_ID
    assert state["port"] == 8091
    assert state["mode"] == "native"
    assert state["owns_server"] is True
    assert state["window_control_port"] == 18091
    assert state["window_pid"] == 12345
    assert any(event == "launcher_state_written" for event, _fields in events)

    launcher._clear_launcher_state()

    assert not state_path.exists()


def test_launcher_state_clear_preserves_other_session(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(launcher, "_launch_event", lambda *args, **kwargs: None)
    state_path = tmp_path / "launcher_state.json"
    state_path.write_text(json.dumps({"app": launcher.APP_PING_ID, "session": "other"}), encoding="utf-8")

    launcher._clear_launcher_state()

    assert state_path.exists()


def test_direct_native_mode_writes_window_state(tmp_path, monkeypatch):
    events = []
    started = []
    opened = []
    terminated = []

    class FakeServer:
        def __init__(self, port, host=None):
            self.port = port
            self.host = host
            self._proc = SimpleNamespace(pid=1111)

        def start(self, port=None, host=None):
            started.append((port, host))

        def stop(self):
            pass

        @staticmethod
        def _terminate_process(proc, *, label, timeout, kill_tree):
            terminated.append((proc.pid, label, timeout, kill_tree))

        @property
        def is_alive(self):
            return True

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ROW_BOT_HOST", raising=False)
    monkeypatch.setattr(launcher, "_launch_event", lambda event, **fields: events.append((event, fields)))
    monkeypatch.setattr(launcher, "_maybe_start_ollama", lambda **_kwargs: None)
    monkeypatch.setattr(launcher, "_select_app_port", lambda preferred: 8092)
    monkeypatch.setattr(launcher, "_claim_early_splash", lambda: None)
    monkeypatch.setattr(launcher, "_show_splash", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(launcher, "_stop_launcher_helper", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(launcher, "_wait_for_server", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(launcher, "_has_display_server", lambda: True)
    monkeypatch.setattr(launcher, "_find_free_port", lambda start, max_tries=50: 18092)
    monkeypatch.setattr(launcher, "_RowBotProcess", FakeServer)
    monkeypatch.setattr(
        launcher,
        "_block_until_interrupted",
        lambda server, owns_server, **_kwargs: None,
    )

    def fake_open_window(port, control_port=None, page="", *, client_v2=True):
        opened.append((port, control_port, client_v2))
        return SimpleNamespace(pid=2222, wait=lambda: 0)

    monkeypatch.setattr(launcher, "_open_window", fake_open_window)
    args = SimpleNamespace(
        port=8092,
        host=None,
        no_ollama=True,
        no_splash=True,
        server=False,
        no_open=False,
        native=True,
    )

    launcher._run_direct(args)

    assert started == [(8092, "127.0.0.1")]
    assert opened == [(8092, 18092, True)]
    assert terminated == [(2222, "Row-Bot window", 3, True)]
    state = json.loads((tmp_path / "launcher_state.json").read_text(encoding="utf-8"))
    assert state["port"] == 8092
    assert state["mode"] == "native"
    assert state["window_control_port"] == 18092
    assert state["window_pid"] == 2222
    assert state["requested_mode"] == "native"
    assert state["selected_mode"] == "native"
    assert state["opened_mode"] == "native"
    assert state["window_authorized"] is True
    assert state["fallback_reason"] is None
    assert any(event == "native_window_requested" for event, _fields in events)
    assert any(
        event == "server_spawned" and fields["host"] == "127.0.0.1"
        for event, fields in events
    )


@pytest.mark.parametrize("saved", ["native", "ask", None])
def test_direct_mode_honours_saved_native_preference(tmp_path, monkeypatch, saved):
    events = []
    opened = []
    terminated = []

    class FakeServer:
        def __init__(self, port, host=None):
            self.port = port
            self.host = host
            self._proc = SimpleNamespace(pid=1111)

        def start(self, port=None, host=None):
            pass

        def stop(self):
            pass

        @staticmethod
        def _terminate_process(proc, *, label, timeout, kill_tree):
            terminated.append((proc.pid, label, timeout, kill_tree))

        @property
        def is_alive(self):
            return True

    if saved:
        (tmp_path / "app_config.json").write_text(json.dumps({"window_mode": saved}), encoding="utf-8")
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(launcher, "_launch_event", lambda event, **fields: events.append((event, fields)))
    monkeypatch.setattr(launcher, "_maybe_start_ollama", lambda **_kwargs: None)
    monkeypatch.setattr(launcher, "_select_app_port", lambda preferred: 8093)
    monkeypatch.setattr(launcher, "_claim_early_splash", lambda: None)
    monkeypatch.setattr(launcher, "_stop_launcher_helper", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(launcher, "_wait_for_server", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(launcher, "_has_display_server", lambda: True)
    monkeypatch.setattr(launcher, "_find_free_port", lambda start, max_tries=50: 18093)
    monkeypatch.setattr(launcher, "_RowBotProcess", FakeServer)
    monkeypatch.setattr(launcher, "_block_until_interrupted", lambda *_args, **_kwargs: None)

    def fake_open_window(port, control_port=None, page="", *, client_v2=True):
        opened.append((port, control_port, page))
        return SimpleNamespace(pid=2223, wait=lambda: 0)

    monkeypatch.setattr(launcher, "_open_window", fake_open_window)
    args = SimpleNamespace(
        port=8093,
        host=None,
        no_ollama=True,
        no_splash=True,
        server=False,
        no_open=False,
        native=False,
        browser=False,
    )

    monkeypatch.setattr(launcher, "_page_after_restart", lambda _host: "conversations/chat-a")

    launcher._run_direct(args)

    assert opened == [(8093, 18093, "conversations/chat-a")]
    assert terminated == [(2223, "Row-Bot window", 3, True)]
    state = json.loads((tmp_path / "launcher_state.json").read_text(encoding="utf-8"))
    assert state["requested_mode"] == "saved"
    assert state["selected_mode"] == "native"
    assert state["opened_mode"] == "native"


def _stop_event_of_its_own(monkeypatch, event):
    """Only the launcher gets the fake. Patched on the shared module, it also reached threads of other tests: the
    activity log's writer ended on it for good, and later tests failed."""
    monkeypatch.setattr(launcher, "threading", SimpleNamespace(**{**vars(threading), "Event": event}))


def test_direct_monitor_tolerates_launcher_controlled_restart(monkeypatch):
    class FakeStopEvent:
        def __init__(self):
            self.waits = 0

        def wait(self, _timeout):
            self.waits += 1
            return self.waits > 1

    class RestartingServer:
        is_alive = False

        def __init__(self):
            self.stopped = False

        def stop(self):
            self.stopped = True

    server = RestartingServer()
    _stop_event_of_its_own(monkeypatch, FakeStopEvent)

    launcher._block_until_interrupted(
        server,
        owns_server=True,
        restart_in_progress=lambda: True,
    )

    assert server.stopped is True


@pytest.fixture
def ended():
    """The stop signals this process would have died of."""
    seen: list[int] = []
    before = {name: signal.signal(name, lambda number, _frame: seen.append(number))
              for name in (signal.SIGINT, signal.SIGTERM)}
    yield seen
    for name, handler in before.items():
        signal.signal(name, handler)


def test_a_second_stop_while_the_server_closes_never_leaves_it_running(ended):
    stopped: list[bool] = []

    class ClosingServer:
        @property
        def is_alive(self):
            signal.raise_signal(signal.SIGTERM)
            return True

        def stop(self):
            signal.raise_signal(signal.SIGINT)
            signal.raise_signal(signal.SIGTERM)
            stopped.append(True)

    launcher._block_until_interrupted(ClosingServer(), owns_server=True)

    assert (stopped, ended) == ([True], [])


@pytest.mark.parametrize("name", [signal.SIGINT, signal.SIGTERM])
def test_a_stop_while_the_server_starts_ends_python_in_order_so_it_is_stopped(ended, name):
    """Ended by the signal itself, the launcher never ran the clean-up that stops the server."""
    with pytest.raises(SystemExit) as stop, launcher._stop_signals_stop_the_server():
        signal.raise_signal(name)
    signal.raise_signal(name)  # While the clean-up runs.

    assert (stop.value.code, ended) == (0, [])


def test_a_start_that_ends_by_itself_leaves_the_signals_as_they_were(ended):
    with launcher._stop_signals_stop_the_server():
        pass
    signal.raise_signal(signal.SIGTERM)

    assert ended == [signal.SIGTERM]


def test_a_server_that_stops_on_its_own_starts_again_but_not_over_and_over(monkeypatch):
    class FakeStopEvent:
        def wait(self, _timeout):
            return False

    class CrashingServer:
        is_alive = False

        def stop(self):
            pass

    _stop_event_of_its_own(monkeypatch, FakeStopEvent)
    starts: list[int] = []

    with pytest.raises(RuntimeError, match="exited unexpectedly"):
        launcher._block_until_interrupted(CrashingServer(), owns_server=True, restart=lambda: starts.append(1))

    assert len(starts) == launcher._CrashRestarts.LIMIT, "started again up to the limit, then the launcher stops"


class _OwnedServer:
    """The server a tray launcher started, as the launcher sees it: its process alive or not."""

    def __init__(self, alive: bool, secret: str = "") -> None:
        self.is_alive, self.calls = alive, []
        self._launch_environment = {launcher.LAUNCH_SECRET_ENV: secret} if secret else {}

    def stop(self) -> None:
        self.calls.append("stop")
        self.is_alive = False

    def start(self, port, host=None) -> None:
        self.calls.append("start")
        self.is_alive = True


def _tray(monkeypatch, server: _OwnedServer, opened: list[int], port: int = 8193):
    monkeypatch.setattr(launcher, "_create_tray_backend", lambda _entries: object())
    monkeypatch.setattr(launcher, "_launch_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(launcher, "_open_in_browser", opened.append)
    tray = launcher.RowBotTray(no_ollama=True)
    tray._server, tray._owns_server, tray._port = server, True, port
    return tray


def _tray_owning(monkeypatch, server: _OwnedServer, opened: list[int]):
    monkeypatch.setattr(launcher, "_is_row_bot_server", lambda *args, **kwargs: False)  # a busy server misses the ping
    monkeypatch.setattr(launcher, "_is_port_in_use", lambda port: server.is_alive)
    monkeypatch.setattr(launcher, "_wait_for_server", lambda *args, **kwargs: server.is_alive)
    return _tray(monkeypatch, server, opened)


@pytest.fixture
def row_bot_answering():
    """A server on this computer answering the launcher's ping as Row-Bot does since #300: as Row-Bot only to the
    launch secret of the launcher that started it, refused (403) to anyone else. Gives its port and secret."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    secret = "launch-secret-" + "x" * 32

    class Ping(BaseHTTPRequestHandler):
        def do_GET(self):
            ours = self.path == "/api/launcher-ping" and self.headers.get("Authorization") == f"Bearer {secret}"
            body = json.dumps({"app": launcher.APP_PING_ID} if ours else {"ok": False, "error": "forbidden"})
            self.send_response(200 if ours else 403)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Ping)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1], secret
    finally:
        server.shutdown()
        server.server_close()


def test_open_in_browser_on_a_healthy_idle_server_opens_it_without_a_restart(monkeypatch, row_bot_answering):
    """R27's cause: the tray pinged its own server without its secret, was refused, and restarted it every time."""
    port, secret = row_bot_answering
    server, opened = _OwnedServer(alive=True, secret=secret), []
    tray = _tray(monkeypatch, server, opened, port)

    tray._on_open_browser()

    assert server.calls == [] and opened == [port]


def test_show_buddy_opens_the_window_on_a_healthy_owned_server(monkeypatch, row_bot_answering):
    """With no window open, Show Buddy asks its own server with its secret, so it opens one (it did nothing)."""
    port, secret = row_bot_answering
    server, windows = _OwnedServer(alive=True, secret=secret), []
    tray = _tray(monkeypatch, server, [], port)
    monkeypatch.setattr(launcher.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(tray, "_is_window_alive", lambda: bool(windows))
    monkeypatch.setattr(tray, "_launch_window", lambda: windows.append("window") or object())

    assert tray._ensure_native_window_for_buddy() is True
    assert windows == ["window"] and server.calls == [], "the running server is asked, never restarted"


def test_open_in_browser_never_restarts_a_running_server_that_misses_a_ping(monkeypatch):
    """R27: a busy server (voice loading, a long turn) missed the tray's quick ping and was stopped mid-work."""
    server, opened = _OwnedServer(alive=True), []
    tray = _tray_owning(monkeypatch, server, opened)

    tray._on_open_browser()

    assert server.calls == [] and opened == [8193], "it opens the browser; the running server keeps its work"


def test_the_tray_and_the_watchdog_never_both_start_a_stopped_server(monkeypatch):
    server, opened = _OwnedServer(alive=False), []
    tray = _tray_owning(monkeypatch, server, opened)
    start = server.start

    def start_while_the_watchdog_looks(port, host=None):
        start(port, host)
        # The watchdog saw the stop meanwhile; its start must wait out the tray's, never add a second server.
        tray._restart_child_from_control()

    server.start = start_while_the_watchdog_looks

    tray._on_open_browser()

    assert server.calls == ["stop", "start"] and opened == [8193], "started once, then opened"


def test_the_tray_tooltip_names_a_profile_that_is_not_the_default(tmp_path, monkeypatch):
    """Several Row-Bots side by side all read "Row-Bot — running"; each names its data folder (R27 follow-up)."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "profiles" / "general"))
    assert launcher._tray_title("running") == "Row-Bot (general) — running"

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / ".row-bot"))
    assert launcher._tray_title("stopped") == "Row-Bot — stopped", "the default profile needs no name"


@pytest.mark.parametrize("no_open", [True, False])
def test_the_tray_started_with_no_open_opens_no_window_or_browser(tmp_path, monkeypatch, no_open):
    """R6: `Row-Bot.exe --no-open` started the tray and still opened the window; it now starts in the tray only."""
    opened: list[str] = []

    class Server:
        is_alive, _proc, _log_file = True, SimpleNamespace(pid=1111), None

        def start(self, port=None, host=None):
            pass

        def stop(self):
            pass

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(launcher, "_create_tray_backend", lambda _entries: object())
    monkeypatch.setattr(launcher, "_launch_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(launcher, "_maybe_start_ollama", lambda **_kwargs: None)
    monkeypatch.setattr(launcher, "_select_app_port", lambda preferred: 8092)
    monkeypatch.setattr(launcher, "_claim_early_splash", lambda: None)
    monkeypatch.setattr(launcher, "_show_splash", lambda *_args, **_kwargs: opened.append("splash"))
    monkeypatch.setattr(launcher, "_has_display_server", lambda: True)
    monkeypatch.setattr(launcher, "_wait_for_server", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(launcher, "_verify_install_when_ready", lambda *_args: None)
    monkeypatch.setattr(launcher, "_load_window_mode", lambda: "native")
    monkeypatch.setattr(launcher, "_open_in_browser", lambda port, page="": opened.append("browser"))
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append("browser"))
    tray = launcher.RowBotTray(no_ollama=True, no_open=no_open)
    tray._server = Server()
    monkeypatch.setattr(tray, "_ensure_launcher_control", lambda: None)
    monkeypatch.setattr(tray, "_poll_loop", lambda: None)
    monkeypatch.setattr(tray, "_launch_window", lambda page="": opened.append("window"))

    tray._run_startup_sequence()

    state = json.loads((tmp_path / "launcher_state.json").read_text(encoding="utf-8"))
    if no_open:
        assert opened == [] and state["mode"] == "server", "the tray alone, ready to open from its menu"
    else:
        assert "window" in opened, "without --no-open the window still opens"


REFUSED = "Row-Bot didn't start: a restore from a backup isn't finished."


class _Refusing:
    """A server that ends at once and says why, as app.py does when it can't open the data folder."""

    def __init__(self, folder: Path, last: str = REFUSED) -> None:
        self._log_file, self._last, self._proc, self.returncode = folder / "row_bot_app.log", last, None, None
        self._launch_environment, self.port, self.starts, self.is_alive = {}, 0, 0, False

    def start(self, port=None, host=None) -> None:
        self.starts, self.returncode = self.starts + 1, 1
        self._log_file.write_text(f"INFO: starting\n{self._last}\n", encoding="utf-8")

    def stop(self) -> None:
        pass


@pytest.fixture
def refused_start(tmp_path, monkeypatch):
    shown: list[str] = []
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(older_running, "tell", lambda text: shown.append(f"window: {text}"))
    monkeypatch.setattr(launcher, "_create_tray_backend", lambda _entries: SimpleNamespace())
    monkeypatch.setattr(launcher, "_maybe_start_ollama", lambda **_kwargs: None)
    monkeypatch.setattr(launcher, "_select_app_port", lambda preferred, *_args: 8092)
    monkeypatch.setattr(launcher, "_claim_early_splash", lambda: None)
    monkeypatch.setattr(launcher, "_verify_install_when_ready", lambda *_args: None)
    monkeypatch.setattr(launcher, "_is_row_bot_server", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(launcher, "_get_icon", lambda _state: None)
    monkeypatch.setattr(launcher.webbrowser, "open", lambda _url: shown.append("browser"))
    return shown


def test_the_tray_shows_why_the_server_didnt_start_and_quits(refused_start, tmp_path, monkeypatch):
    """Not a loading window, a browser on a dead address and three more tries (U108)."""
    tray = launcher.RowBotTray(no_ollama=True, no_splash=True)
    tray._server = server = _Refusing(tmp_path)
    quit_asked = threading.Event()
    monkeypatch.setattr(tray, "_ensure_launcher_control", lambda: None)
    monkeypatch.setattr(tray, "_on_quit", quit_asked.set)

    tray._run_startup_sequence()

    assert quit_asked.wait(10)
    assert refused_start == [f"window: {REFUSED}"] and server.starts == 1


@pytest.mark.parametrize("mode", ["--no-tray", "--server"])
def test_direct_mode_says_why_the_server_didnt_start(refused_start, tmp_path, monkeypatch, mode):
    server = _Refusing(tmp_path)
    monkeypatch.setattr(launcher, "_RowBotProcess", lambda *_args, **_kwargs: server)
    args = launcher._build_arg_parser().parse_args([mode, "--no-splash", "--no-ollama"])

    with pytest.raises(SystemExit) as ended:
        launcher._run_direct(args)

    assert server.starts == 1
    if mode == "--server":
        assert ended.value.code == REFUSED and refused_start == [], "the last line of `row-bot serve`, and an error"
    else:
        assert refused_start == [f"window: {REFUSED}"]


def test_a_server_that_crashed_is_not_taken_for_one_that_refused(tmp_path):
    server = _Refusing(tmp_path, last="ValueError: something else")
    server.start()
    assert launcher._refusal(server) == ""
    server = _Refusing(tmp_path)
    server.start()
    server.is_alive = True
    assert launcher._refusal(server) == ""


def test_a_crash_right_after_a_refused_start_is_not_read_as_the_old_refusal(tmp_path, monkeypatch):
    """Each start of the server has a log of its own, so what the last one said is no longer in it."""
    said = iter([REFUSED, "ValueError: something else"])

    class Ended:
        pid = 4321

        def __init__(self, _cmd, *, stdout, **_kwargs):
            stdout.write(f"{next(said)}\n")

        def poll(self):
            return 1

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(launcher.subprocess, "Popen", Ended)
    monkeypatch.setattr(launcher, "_end_with_this_launcher", lambda _process: True)
    server = launcher._RowBotProcess(8092)
    server.start()
    assert launcher._refusal(server) == REFUSED
    server.start()
    assert launcher._refusal(server) == ""


def test_crash_restarts_are_counted_over_ten_minutes():
    now = [0.0]
    crashes = launcher._CrashRestarts(clock=lambda: now[0])

    assert [crashes.allow() for _ in range(4)] == [True, True, True, False]
    now[0] = 601.0
    assert crashes.allow() is True, "a crash long after the last ones may start it again"


def test_direct_restart_reloads_durable_host_when_cli_host_was_omitted(monkeypatch):
    started = []
    resolved_inputs = []
    callbacks = []

    class FakeServer:
        def __init__(self, _port, host=None):
            self._proc = SimpleNamespace(pid=1111)
            self.is_alive = True
            started.append(("init", host))

        def start(self, port=None, host=None):
            self.is_alive = True
            started.append((port, host))

        def stop(self):
            self.is_alive = False

    class FakeControl:
        port = None
        open_token = ""
        quit_token = ""

        def __init__(self, callback, **_options):
            callbacks.append(callback)

        def start(self):
            pass

        def stop(self):
            pass

        def child_environment(self):
            return {}

    def resolve_host(value):
        resolved_inputs.append(value)
        return "127.0.0.1" if len(resolved_inputs) == 1 else "0.0.0.0"

    monkeypatch.setattr(launcher, "_resolve_launch_host", resolve_host)
    monkeypatch.setattr(launcher, "_maybe_start_ollama", lambda **_kwargs: None)
    monkeypatch.setattr(
        launcher,
        "_select_app_port",
        lambda preferred: preferred,
    )
    monkeypatch.setattr(launcher, "_claim_early_splash", lambda: None)
    monkeypatch.setattr(launcher, "_RowBotProcess", FakeServer)
    monkeypatch.setattr(launcher, "LauncherControlServer", FakeControl)
    monkeypatch.setattr(launcher, "_wait_for_server", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(launcher, "_is_port_in_use", lambda _port: False)
    monkeypatch.setattr(
        launcher,
        "_write_launcher_state",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(launcher, "_clear_launcher_state", lambda: None)
    monkeypatch.setattr(
        launcher,
        "_stop_launcher_helper",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        launcher,
        "_block_until_interrupted",
        lambda *_args, **_kwargs: callbacks[0](),
    )
    args = SimpleNamespace(
        port=18100,
        host="127.0.0.1",
        _dynamic_host_input=None,
        no_ollama=True,
        no_splash=True,
        server=False,
        no_open=True,
        native=False,
    )

    launcher._run_direct(args)

    assert resolved_inputs == [None, None]
    assert started == [
        ("init", "127.0.0.1"),
        (18100, "127.0.0.1"),
        (18100, "0.0.0.0"),
    ]


def test_windows_tray_keeps_pystray_backend_and_menu(monkeypatch):
    events = []

    class FakeMenu:
        SEPARATOR = object()

        def __init__(self, *items):
            self.items = items

    class FakeMenuItem:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    class FakeIcon:
        def __init__(self, **kwargs):
            events.append(("icon_init", kwargs))
            self.kwargs = kwargs
            self.icon = kwargs["icon"]
            self.title = kwargs["title"]

        def run(self, setup=None):
            events.append(("icon_run", setup))
            assert setup is None

        def stop(self):
            pass

    fake_pystray = SimpleNamespace(Menu=FakeMenu, MenuItem=FakeMenuItem, Icon=FakeIcon)
    monkeypatch.setitem(sys.modules, "pystray", fake_pystray)
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setattr(launcher, "_get_icon", lambda state: object())
    monkeypatch.setattr(launcher, "_launch_event", lambda *args, **kwargs: None)

    tray = launcher.RowBotTray(no_ollama=True)
    monkeypatch.setattr(tray, "_run_startup_sequence", lambda: events.append("startup"))

    tray.run()

    assert isinstance(tray._icon, launcher._PystrayTrayBackend)
    assert events[0][0] == "icon_init"
    menu = events[0][1]["menu"]
    items = [item for item in menu.items if item is not FakeMenu.SEPARATOR]
    labels = [item.args[0] for item in items]
    assert labels == ["Open Row-Bot", "Open in Browser", "Restart to Update", "Show Buddy", "Hide Buddy", "Quit"]
    # Restart to Update shows only while an update is ready.
    assert items[2].kwargs["visible"](items[2]) is False
    assert events[-2:] == ["startup", ("icon_run", None)]


def test_a_keychain_dialog_at_startup_never_stops_the_server_answering(monkeypatch):
    """B422: reading provider secrets can wait on a keychain dialog; the event loop runs on meanwhile."""
    import threading

    app_module = importlib.import_module("row_bot.app")
    dialog_answered = threading.Event()
    calls: list[str] = []

    def keychain_waits() -> bool:
        # Answered by the event loop (call_soon below): only possible while the loop keeps running.
        calls.append("cloud" if dialog_answered.wait(timeout=5) else "loop blocked")
        return True

    monkeypatch.setattr(app_module, "is_cloud_available", keychain_waits)
    monkeypatch.setattr(app_module, "get_current_model", lambda: calls.append("model"))

    async def run_check() -> None:
        startup = asyncio.create_task(app_module._load_cached_model_catalog(lambda status: calls.append(status)))
        await asyncio.sleep(0)
        asyncio.get_running_loop().call_soon(dialog_answered.set)
        await startup

    asyncio.run(run_check())

    assert calls == ["cloud", "☁️ Loading cached model catalog...", "model"]


def test_a_big_launcher_log_is_turned_over_at_start_keeping_three_copies(tmp_path):
    """S4: past 5 MB, launcher.log becomes launcher.log.1 when a launch opens it; the oldest copy past three goes."""
    log = tmp_path / "launcher.log"
    for number, text in ((1, "newest copy"), (2, "middle copy"), (3, "oldest copy")):
        (tmp_path / f"launcher.log.{number}").write_text(text, encoding="utf-8")
    log.write_bytes(b"x" * launcher.LAUNCHER_LOG_BYTES)

    launcher._rotate_launcher_log(log)

    assert not log.exists()
    assert (tmp_path / "launcher.log.1").stat().st_size == launcher.LAUNCHER_LOG_BYTES
    assert [(tmp_path / f"launcher.log.{number}").read_text(encoding="utf-8") for number in (2, 3)] == [
        "newest copy", "middle copy"]
    assert not (tmp_path / "launcher.log.4").exists()

    log.write_text("small", encoding="utf-8")
    launcher._rotate_launcher_log(log)
    assert log.read_text(encoding="utf-8") == "small"
