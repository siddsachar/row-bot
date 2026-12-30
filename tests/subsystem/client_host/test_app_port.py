import json
from pathlib import Path

import logging

import pytest

import row_bot.app_port as app_port
import row_bot.launcher as launcher


pytestmark = pytest.mark.platform


_LEGACY_PORT_ENV = "THOTH_PORT"
_LEGACY_HOST_ENV = "THOTH_HOST"
_LEGACY_DATA_ENV = "THOTH_DATA_DIR"
_LEGACY_NATIVE_ENV = "THOTH_NATIVE"


def test_get_app_port_defaults_and_validates_env():
    assert app_port.get_app_port(environ={}) == 8080
    assert app_port.get_app_port(environ={"ROW_BOT_PORT": "8123"}) == 8123
    assert app_port.get_app_port(environ={"ROW_BOT_PORT": "0"}) == 8080
    assert app_port.get_app_port(environ={"ROW_BOT_PORT": "70000"}) == 8080
    assert app_port.get_app_port(environ={"ROW_BOT_PORT": "not-a-port"}) == 8080
    assert app_port.get_app_port(environ={_LEGACY_PORT_ENV: "8123"}) == 8080


def test_get_app_host_defaults_and_preserves_explicit_values():
    assert app_port.parse_app_host(None) == "127.0.0.1"
    assert app_port.parse_app_host("") == "127.0.0.1"
    assert app_port.parse_app_host("   ") == "127.0.0.1"
    assert app_port.parse_app_host(" 127.0.0.1 ") == "127.0.0.1"
    assert app_port.parse_app_host("0.0.0.0") == "0.0.0.0"
    assert app_port.parse_app_host("::") == "::"
    assert app_port.parse_app_host("192.168.1.20") == "192.168.1.20"
    assert app_port.parse_app_host("row-bot.local") == "row-bot.local"


def test_get_app_host_uses_only_current_environment_name():
    assert app_port.get_app_host(environ={}) == "127.0.0.1"
    assert app_port.get_app_host(environ={app_port.ROW_BOT_HOST_ENV: " 0.0.0.0 "}) == "0.0.0.0"
    assert app_port.get_app_host(environ={_LEGACY_HOST_ENV: "0.0.0.0"}) == "127.0.0.1"


def test_launcher_host_precedence_is_cli_then_environment_then_loopback(monkeypatch):
    monkeypatch.delenv(app_port.ROW_BOT_HOST_ENV, raising=False)
    assert launcher._resolve_launch_host(None) == "127.0.0.1"

    monkeypatch.setenv(app_port.ROW_BOT_HOST_ENV, "0.0.0.0")
    assert launcher._resolve_launch_host(None) == "0.0.0.0"
    assert launcher._resolve_launch_host(" 192.168.1.20 ") == "192.168.1.20"


def test_launcher_local_url_and_browser_helper_use_explicit_loopback(monkeypatch):
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)

    assert launcher._url_for_port(8123) == "http://127.0.0.1:8123"
    assert launcher._client_url_for_port(8123) == "http://127.0.0.1:8123/app-v2/"
    launcher._open_in_browser(8123)

    assert opened == ["http://127.0.0.1:8123/app-v2/"]


def _sign_in_server(answers: dict[str, str]):
    """A loopback stand-in for the app's launcher sign-in route."""
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - http.server's name
            token = answers.get(self.headers.get("Authorization", ""))
            body = json.dumps({"ok": True, "invitation": token} if token else {"ok": False}).encode()
            self.send_response(200 if token else 403)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_the_window_and_browser_open_signed_in_only_with_this_launchers_server(monkeypatch):
    """A0: only a window or browser the launcher opens signs in; anything else on this computer is view-only."""
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    secret = "s" * 43
    server = _sign_in_server({f"Bearer {secret}": "rbi_v1.inv/ite+token"})
    port = server.server_address[1]
    monkeypatch.setattr(launcher, "_LAUNCH_SECRETS", {})
    try:
        launcher._open_in_browser(port)
        launcher._RowBotProcess(port).set_launch_environment({launcher.LAUNCH_SECRET_ENV: secret})
        launcher._open_in_browser(port)
        launcher._LAUNCH_SECRETS[port] = "w" * 43
        launcher._open_in_browser(port)
    finally:
        server.shutdown()

    plain = f"http://127.0.0.1:{port}/app-v2/"
    assert opened == [plain, plain + "#sign-in=rbi_v1.inv%2Fite%2Btoken", plain]


def test_launcher_native_window_helper_uses_explicit_loopback(monkeypatch):
    captured = {}

    class _FakeStdin:
        def write(self, value):
            captured["script"] = value

        def close(self):
            captured["stdin_closed"] = True

    class _FakePopen:
        pid = 4242
        stdin = _FakeStdin()

        def poll(self):
            return None

        def wait(self):
            return 0

    def _fake_popen(args, **kwargs):
        captured["args"] = args
        captured.update(kwargs)
        Path(kwargs["env"]["ROW_BOT_WINDOW_READY_FILE"]).write_text("ready", encoding="utf-8")
        return _FakePopen()

    monkeypatch.setattr(launcher, "_has_display_server", lambda: True)
    monkeypatch.setattr(launcher.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(launcher.time, "sleep", lambda _seconds: None)

    process = launcher._open_window(8124)

    assert process is not None
    assert captured["args"][1] == "-"
    assert "http://127.0.0.1:8124/app-v2/" in captured["args"]
    assert captured["args"][-1] == "0"
    # The window's own token goes in the pipe with its script, never on the command line.
    assert captured["script"] == f"SIGN_IN = ''\nWINDOW_TOKEN = {launcher._WINDOW_TOKEN!r}\n" + launcher._WINDOW_SCRIPT
    assert not any(launcher._WINDOW_TOKEN in str(arg) for arg in captured["args"])
    assert captured["stdin_closed"] is True

    assert launcher._open_window(8124, 18124, "conversations/chat-a") is not None
    assert "http://127.0.0.1:8124/app-v2/conversations/chat-a" in captured["args"]


def test_only_the_mac_apps_restart_for_a_permission_opens_where_the_person_pressed_it(tmp_path, monkeypatch):
    from row_bot.computer_use import mac_grants

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    assert launcher._page_after_restart(4321) == ""  # An ordinary start opens Home.

    mac_grants._save({mac_grants.RESUME_KEY: {"conversation_id": "chat-a", "revision": "rev-1",
                                              "at": launcher.time.time()}})
    assert launcher._page_after_restart(4321) == "conversations/chat-a"
    assert launcher._page_after_restart(None) == ""
    assert mac_grants.take_resume() == ("chat-a", "rev-1")  # Still the server's to take.
    assert launcher._page_after_restart(4321) == ""

    # Pressed in Settings: back to Computer use there, where the set-up shows as done.
    mac_grants._save({mac_grants.RESUME_KEY: {"conversation_id": "", "revision": "", "at": launcher.time.time()}})
    assert launcher._page_after_restart(4321) == "settings/system#browser-computer-use"
    mac_grants.take_resume()
    assert launcher._page_after_restart(4321) == ""


def test_the_windows_one_time_sign_in_is_never_on_its_command_line(monkeypatch):
    """R5: any account on this computer can read a process's command line while the window starts, so the
    launcher's one-time sign-in goes in the window script's pipe instead."""
    captured = {}

    class _FakeStdin:
        def write(self, value):
            captured["script"] = value

        def close(self):
            pass

    class _FakePopen:
        pid = 4242
        stdin = _FakeStdin()

        def poll(self):
            return None

        def wait(self):  # the launcher's window watch: a window closed normally opens no browser
            return 0

    def _fake_popen(args, **kwargs):
        captured["args"], captured["env"] = args, kwargs["env"]
        Path(kwargs["env"]["ROW_BOT_WINDOW_READY_FILE"]).write_text("ready", encoding="utf-8")
        return _FakePopen()

    secret = "s" * 43
    server = _sign_in_server({f"Bearer {secret}": "rbi_v1.inv/ite+token"})
    port = server.server_address[1]
    monkeypatch.setattr(launcher, "_LAUNCH_SECRETS", {port: secret})
    monkeypatch.setattr(launcher, "_has_display_server", lambda: True)
    monkeypatch.setattr(launcher.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(launcher.time, "sleep", lambda _seconds: None)
    try:
        assert launcher._open_window(port) is not None
    finally:
        server.shutdown()

    command_line = " ".join(captured["args"])
    assert "rbi_" not in command_line and "sign-in" not in command_line
    assert f"http://127.0.0.1:{port}/app-v2/" in captured["args"]
    assert not any("rbi_" in value for value in captured["env"].values())
    assert captured["script"].startswith("SIGN_IN = 'rbi_v1.inv%2Fite%2Btoken'\n")
    compile(captured["script"], "<window>", "exec")


@pytest.mark.parametrize("flags", [["--legacy-ui"], ["--client-v2"], ["--legacy-ui", "--client-v2"]])
def test_deprecated_client_flags_warn_and_the_app_still_opens_react(monkeypatch, caplog, flags):
    launched = []
    monkeypatch.setattr(launcher, "_LAUNCH_FILE_LOGGING", True)
    monkeypatch.setattr(launcher, "_has_display_server", lambda: False)
    monkeypatch.setattr(launcher, "_run_direct", launched.append)

    with caplog.at_level(logging.WARNING, logger=launcher.logger.name):
        launcher.main(["--no-tray", *flags])

    assert len(launched) == 1
    for flag in flags:
        assert f"{flag} is deprecated and does nothing" in caplog.text
    assert "Deprecated; does nothing" in launcher._build_arg_parser().format_help()


def test_launcher_selects_default_port_when_free(monkeypatch):
    checked_ports = []

    def fake_port_in_use(port):
        checked_ports.append(port)
        return False

    monkeypatch.setattr(launcher, "_is_port_in_use", fake_port_in_use)

    assert launcher._select_app_port(preferred=8080, max_tries=3) == 8080
    assert checked_ports == [8080]


def test_launcher_never_takes_over_a_port_in_use(monkeypatch):
    """A port in use is passed over without asking whether it is a Row-Bot: its server answers only the launcher
    that started it, and may be another profile's (R27)."""
    def never_asked(*_args, **_kwargs):
        raise AssertionError("a port in use is never asked whether it is a Row-Bot")

    monkeypatch.setattr(launcher, "_is_port_in_use", lambda port: port in {8080, 8081})
    monkeypatch.setattr(launcher, "_is_row_bot_server", never_asked)

    assert launcher._select_app_port(preferred=8080, max_tries=4) == 8082


def test_launcher_skips_ollama_autostart_for_provider_model(monkeypatch, tmp_path):
    (tmp_path / "model_settings.json").write_text(
        json.dumps({"model": "model:codex:gpt-5.5"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ROW_BOT_AUTO_START_OLLAMA", raising=False)
    monkeypatch.setattr(
        launcher,
        "_start_ollama",
        lambda: (_ for _ in ()).throw(AssertionError("should not start Ollama")),
    )

    assert launcher._should_auto_start_ollama() is False
    launcher._maybe_start_ollama()


def test_launcher_starts_ollama_for_saved_local_model(monkeypatch, tmp_path):
    (tmp_path / "model_settings.json").write_text(
        json.dumps({"model": "model:ollama:qwen3:14b"}),
        encoding="utf-8",
    )
    calls = []
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ROW_BOT_AUTO_START_OLLAMA", raising=False)
    monkeypatch.setattr(launcher, "_start_ollama", lambda: calls.append("start"))

    assert launcher._should_auto_start_ollama() is True
    launcher._maybe_start_ollama()
    assert calls == ["start"]


def test_launcher_starts_ollama_for_legacy_bare_local_model(monkeypatch, tmp_path):
    (tmp_path / "model_settings.json").write_text(
        json.dumps({"model": "huihui_ai/deepseek-r1-abliterated:14b"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ROW_BOT_AUTO_START_OLLAMA", raising=False)

    assert launcher._should_auto_start_ollama() is True


def test_launcher_vision_setting_can_request_ollama(monkeypatch, tmp_path):
    (tmp_path / "model_settings.json").write_text(
        json.dumps({"model": "model:openai:gpt-5.5"}),
        encoding="utf-8",
    )
    (tmp_path / "vision_settings.json").write_text(
        json.dumps({"model": "gemma3:4b"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ROW_BOT_AUTO_START_OLLAMA", raising=False)

    assert launcher._should_auto_start_ollama() is True


def test_launcher_no_ollama_forces_skip(monkeypatch, tmp_path):
    (tmp_path / "model_settings.json").write_text(
        json.dumps({"model": "model:ollama:qwen3:14b"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        launcher,
        "_start_ollama",
        lambda: (_ for _ in ()).throw(AssertionError("should not start Ollama")),
    )

    launcher._maybe_start_ollama(no_ollama=True)


def test_row_bot_process_passes_selected_port_to_app(monkeypatch, tmp_path):
    captured = {}

    class _FakePopen:
        pid = 4242

        def poll(self):
            return None

    def _fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured.update(kwargs)
        return _FakePopen()

    monkeypatch.setattr(launcher.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(launcher.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv(_LEGACY_DATA_ENV, str(tmp_path / ".thoth"))
    monkeypatch.setenv(_LEGACY_PORT_ENV, "9000")
    monkeypatch.setenv(_LEGACY_HOST_ENV, "0.0.0.0")
    monkeypatch.setenv(_LEGACY_NATIVE_ENV, "1")

    process = launcher._RowBotProcess(port=8125, host="127.0.0.1")
    process.start()

    assert captured["env"][app_port.ROW_BOT_PORT_ENV] == "8125"
    assert captured["env"][app_port.ROW_BOT_HOST_ENV] == "127.0.0.1"
    assert _LEGACY_DATA_ENV not in captured["env"]
    assert _LEGACY_PORT_ENV not in captured["env"]
    assert _LEGACY_HOST_ENV not in captured["env"]
    assert captured["env"]["ROW_BOT_NATIVE"] == "1"
    assert _LEGACY_NATIVE_ENV not in captured["env"]
    assert captured["cmd"][-1].endswith("app.py")


def test_row_bot_process_passes_default_host_to_child(monkeypatch, tmp_path):
    captured = {}

    class _FakePopen:
        pid = 4242

        def poll(self):
            return None

    def _fake_popen(_cmd, **kwargs):
        captured.update(kwargs)
        return _FakePopen()

    monkeypatch.delenv(app_port.ROW_BOT_HOST_ENV, raising=False)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(launcher.subprocess, "Popen", _fake_popen)

    process = launcher._RowBotProcess(port=8125)
    process.start()
    process._close_log_handle()

    assert process.host == "127.0.0.1"
    assert captured["env"][app_port.ROW_BOT_HOST_ENV] == "127.0.0.1"


def test_row_bot_process_preserves_environment_remote_host(monkeypatch, tmp_path):
    captured = {}

    class _FakePopen:
        pid = 4242

        def poll(self):
            return None

    def _fake_popen(_cmd, **kwargs):
        captured.update(kwargs)
        return _FakePopen()

    monkeypatch.setenv(app_port.ROW_BOT_HOST_ENV, "0.0.0.0")
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(launcher.subprocess, "Popen", _fake_popen)

    process = launcher._RowBotProcess(port=8125)
    process.start()
    process._close_log_handle()

    assert process.host == "0.0.0.0"
    assert captured["env"][app_port.ROW_BOT_HOST_ENV] == "0.0.0.0"


def test_row_bot_process_stop_closes_parent_log_handle(monkeypatch, tmp_path):
    captured = {}

    class _FakePopen:
        pid = 4242

        def __init__(self):
            self._alive = True

        def poll(self):
            return None if self._alive else 0

        def terminate(self):
            self._alive = False

        def wait(self, timeout=None):  # noqa: ARG002
            self._alive = False
            return 0

        def kill(self):
            self._alive = False

    def _fake_popen(cmd, **kwargs):  # noqa: ARG001
        captured.update(kwargs)
        return _FakePopen()

    monkeypatch.setattr(launcher.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(launcher.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(
        launcher._RowBotProcess,
        "_request_graceful_shutdown",
        lambda self: False,
    )

    process = launcher._RowBotProcess(port=8125, host="127.0.0.1")
    process.start()
    log_handle = captured["stdout"]

    assert not log_handle.closed

    process.stop()

    assert process._log_handle is None
    assert log_handle.closed


@pytest.mark.parametrize(("platform", "killed"), [("darwin", False), ("linux", False), ("win32", True)])
def test_a_server_finishing_its_own_shutdown_after_sigterm_is_not_killed(monkeypatch, tmp_path, platform, killed):
    """RM6: when the shutdown request failed, SIGTERM made the server wait 5 s for open browser connections and
    then clean up, but the launcher killed it at 5 s, so its clean-up never ran. On Windows terminate is a kill."""
    signals: list[str] = []

    class _Server:
        pid = 4242

        def __init__(self):
            self._alive = True

        def poll(self):
            return None if self._alive else 0

        def terminate(self):
            signals.append("term")

        def wait(self, timeout=None):
            if self._alive and signals == ["term"]:
                # 5 s for the open connections, then its clean-up.
                if timeout is not None and timeout < 7:
                    raise launcher.subprocess.TimeoutExpired("server", timeout)
                self._alive = False
            return 0

        def kill(self):
            signals.append("kill")
            self._alive = False

    monkeypatch.setattr(launcher.subprocess, "Popen", lambda cmd, **kwargs: _Server())  # noqa: ARG005
    monkeypatch.setattr(launcher.subprocess, "run", lambda *args, **kwargs: None)  # noqa: ARG005
    monkeypatch.setattr(launcher.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(launcher._RowBotProcess, "_request_graceful_shutdown", lambda self: False)
    monkeypatch.setattr(launcher, "_process_tree", lambda pid: {pid})
    process = launcher._RowBotProcess(port=8125, host="127.0.0.1")
    process.start()
    monkeypatch.setattr(launcher.sys, "platform", platform)

    process.stop()

    assert ("kill" in signals) is killed


def test_launcher_display_detection_on_headless_linux(monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    assert launcher._has_display_server() is False

    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert launcher._has_display_server() is True


def test_designer_publish_uses_active_app_port(monkeypatch):
    import row_bot.designer.publish as publish

    calls = []

    class _FakeTunnelManager:
        def get_url(self, port):
            calls.append(("get_url", port))
            return None

        def is_available(self):
            return False

    monkeypatch.setenv(app_port.ROW_BOT_PORT_ENV, "8126")
    monkeypatch.setattr(publish, "tunnel_manager", _FakeTunnelManager())

    base_url, is_public = publish.resolve_publish_base_url(ensure_public=True)

    assert calls == [("get_url", 8126)]
    assert base_url == "http://127.0.0.1:8126"
    assert is_public is False


def test_plugin_loader_preserves_public_plugin_api_import(monkeypatch):
    import sys

    import row_bot.plugins.api as plugin_api
    from row_bot.plugins import loader

    monkeypatch.delitem(sys.modules, "plugins", raising=False)
    monkeypatch.delitem(sys.modules, "plugins.api", raising=False)

    loader._install_plugin_api_compat_aliases()

    imported_api = __import__("plugins.api", fromlist=["PluginAPI"])
    assert imported_api is plugin_api
