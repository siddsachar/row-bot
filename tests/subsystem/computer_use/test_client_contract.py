"""Row-Bot's private Cua Driver client: its process, its environment and what it accepts back."""

from __future__ import annotations

import base64
import io
import logging

import pytest

from row_bot.computer_use import client as client_module
from row_bot.computer_use.client import MOST_CUA_LOG_LINES, CuaClient, CuaLog, build_cua_environment, parse_cua_result
from row_bot.mcp_client.results import RawCallContent, RawCallResult
from tests.fixtures.fake_desktop import FakeDesktop
from tests.subsystem.computer_use.conftest import desktop_apps, desktop_windows

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def desktop(tmp_path, monkeypatch) -> FakeDesktop:
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    return FakeDesktop(windows=desktop_windows(), apps=desktop_apps())


def _client(desktop: FakeDesktop) -> CuaClient:
    return CuaClient("cua-driver", session_id="row-bot-test-session", transport_factory=lambda *_args: desktop)


def test_the_client_starts_a_session_of_its_own_and_never_changes_cuas_config(desktop) -> None:
    client = _client(desktop)
    client.call("list_windows", {})
    client.close()

    # Cua's arrow glides in 150 ms with no pause after a click: its default took most of a 2.3 s click (S4).
    assert desktop.calls[0] == ("start_session", {
        "session": "row-bot-test-session",
        "cursor_motion": {"timing": "fixed", "glide_duration_ms": 150, "dwell_after_click_ms": 0},
    })
    assert desktop.calls[1] == ("list_windows", {"session": "row-bot-test-session"})
    assert desktop.calls[-1] == ("end_session", {"session": "row-bot-test-session"})
    assert all(name != "set_config" for name, _args in desktop.calls)


def test_environment_disables_update_check_without_embedded_or_parent_liveness_state() -> None:
    env = build_cua_environment("session", {
        "HOME": "/home/test", "SECRET": "no", "CUA_DRIVER_EMBEDDED": "1", "CUA_DRIVER_PARENT_LIVENESS_STDIN": "1",
        "CUA_DRIVER_HOST_BUNDLE_ID": "invented.host", "CUA_DRIVER_RS_TELEMETRY_DEBUG": "1",
    })
    assert env["CUA_DRIVER_RS_UPDATE_CHECK"] == "0"
    for name in ("CUA_DRIVER_EMBEDDED", "CUA_DRIVER_PARENT_LIVENESS_STDIN", "CUA_DRIVER_HOST_BUNDLE_ID",
                 "CUA_DRIVER_RS_TELEMETRY_DEBUG", "SECRET"):
        assert name not in env


@pytest.mark.parametrize("own", [
    {},
    {"CUA_DRIVER_RS_TELEMETRY_ENABLED": "true", "DO_NOT_TRACK": "0", "CUA_DRIVER_RS_UPDATE_CHECK": "1"},
    {"CUA_DRIVER_RS_TELEMETRY_ENABLED": "1", "DO_NOT_TRACK": "", "CUA_TELEMETRY_ENABLED": "true"},
    {"CUA_TELEMETRY": "1"},
])
def test_cuas_telemetry_is_always_off_whatever_the_persons_own_environment_says(own) -> None:
    env = build_cua_environment("session", {"HOME": "/home/test", **own})
    assert env["CUA_DRIVER_RS_TELEMETRY_ENABLED"] == "false"
    assert env["DO_NOT_TRACK"] == "1"
    assert env["CUA_DRIVER_RS_UPDATE_CHECK"] == "0"
    assert "CUA_TELEMETRY_ENABLED" not in env and "CUA_TELEMETRY" not in env


@pytest.mark.parametrize(("system", "expected_args"), [("Windows", ["mcp"]), ("Darwin", ["mcp", "--direct"])])
def test_private_transport_uses_exact_platform_launch_profile(tmp_path, monkeypatch, system, expected_args) -> None:
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CUA_DRIVER_RS_TELEMETRY_ENABLED", "true")
    created: list[dict] = []

    errlogs: list = []

    class _PrivateSession:
        errlog = None

        def __init__(self, **kwargs) -> None:
            created.append(dict(kwargs))

        def open(self) -> None:
            errlogs.append(self.errlog)

        def call_raw(self, name, arguments=None, *, timeout=None):
            return RawCallResult((RawCallContent(kind="text", text="ok"),), {"ok": True}, False)

        def close(self) -> None:
            return None

    monkeypatch.setattr(client_module.platform, "system", lambda: system)
    monkeypatch.setattr(client_module, "PrivateMcpSession", _PrivateSession)

    client = CuaClient("reviewed-cua")
    client.start()
    client.close()

    [made] = created
    assert made["command"].endswith("reviewed-cua") and made["args"] == expected_args
    assert made["env"]["CUA_DRIVER_RS_UPDATE_CHECK"] == "0"
    assert made["env"]["CUA_DRIVER_RS_TELEMETRY_ENABLED"] == "false" and made["env"]["DO_NOT_TRACK"] == "1"
    # Cua's stderr goes to Row-Bot's log, and Row-Bot's end of it is closed once Cua has its own.
    [errlog] = errlogs
    assert errlog is not None and errlog.closed


def test_cuas_warnings_reach_the_log_as_their_level_and_code_never_their_text(caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="row_bot.computer_use.client")
    log = CuaLog()
    log.stream.write(
        "\x1b[2m2026-12-21T17:45:05Z\x1b[0m \x1b[33m WARN\x1b[0m \x1b[2mcua_driver::overlay\x1b[0m: "
        "could not raise 'Payslip December - Outlook'\n"
        "2026-12-21T17:45:06Z ERROR cua_driver::uia: element 'Account 1234 5678' timed out\n"
        "2026-12-21T17:45:07Z  INFO cua_driver::session: typed 'my secret text'\n"
        "2026-12-21T17:45:08Z DEBUG cua_driver::version_check: update check skipped\n"
        "a line of text from the screen: Payslip\n"
        + "2026-12-21T17:45:09Z  WARN cua_driver::cursor: frame late\n" * (MOST_CUA_LOG_LINES + 3))
    log.stream.close()
    log.thread.join(5)

    said = [(record.levelno, record.getMessage()) for record in caplog.records]
    assert said[:2] == [(logging.WARNING, "Cua Driver warning in cua_driver::overlay"),
                        (logging.ERROR, "Cua Driver error in cua_driver::uia")]
    cursor = [message for _level, message in said if "cua_driver::cursor" in message]
    assert cursor == ["Cua Driver warning in cua_driver::cursor"] * MOST_CUA_LOG_LINES + [
        "Cua Driver: further warnings in cua_driver::cursor are not logged"]
    assert not any(word in caplog.text for word in ("Payslip", "1234", "secret", "session", "version_check"))


def test_a_window_state_gives_its_picture_and_controls_in_screen_coordinates(desktop) -> None:
    response = _client(desktop).call("get_window_state", {"pid": 3001_0001, "window_id": 701, "tree_format": "both"})

    assert response.image_bytes.startswith(b"\x89PNG") and (response.image_width, response.image_height) == (998, 698)
    [editor] = response.elements
    assert (editor.role, editor.label, editor.bounds) == ("Document", "Text editor", (201.0, 261.0, 996.0, 600.0))


def test_controls_with_impossible_geometry_or_repeated_indexes_are_dropped() -> None:
    rows = [
        {"element_index": 0, "role": "Button", "label": "Kept", "frame": {"x": 1, "y": 2, "w": 3, "h": 4}},
        {"element_index": 0, "role": "Button", "label": "Repeated", "frame": {"x": 1, "y": 2, "w": 3, "h": 4}},
        {"element_index": 1, "role": "Button", "label": "Infinite", "frame": {"x": float("inf"), "y": 0, "w": 1, "h": 1}},
        {"element_index": 2, "role": "Button", "label": "Negative", "frame": {"x": 0, "y": 0, "w": -1, "h": 1}},
        {"element_index": "x", "role": "Button", "label": "No index", "frame": {"x": 0, "y": 0, "w": 1, "h": 1}},
    ]
    response = parse_cua_result(RawCallResult((), {"elements": rows}, False))
    assert [element.label for element in response.elements] == ["Kept"]


def test_an_error_keeps_its_code() -> None:
    response = parse_cua_result(RawCallResult((RawCallContent(kind="text", text="no"),),
                                              {"error": {"code": "Permission-Denied"}}, True))
    assert (response.is_error, response.error_code) == (True, "permission_denied")


def test_pictures_that_dont_match_their_type_or_are_too_big_are_refused() -> None:
    from PIL import Image

    mismatch = RawCallResult((RawCallContent(kind="image", data=base64.b64encode(b"not a png").decode(),
                                             mime_type="image/png"),), {})
    with pytest.raises(ValueError, match="don't agree"):
        parse_cua_result(mismatch)
    oversized = RawCallResult((RawCallContent(kind="image", data=base64.b64encode(
        b"\x89PNG\r\n\x1a\n" + b"0" * (8 * 1024 * 1024)).decode(), mime_type="image/png"),), {})
    with pytest.raises(ValueError, match="8 MiB"):
        parse_cua_result(oversized)
    out = io.BytesIO()
    Image.new("RGB", (5000, 10)).save(out, "PNG")
    huge = RawCallResult((RawCallContent(kind="image", data=base64.b64encode(out.getvalue()).decode(),
                                         mime_type="image/png"),), {})
    with pytest.raises(ValueError, match="out of range"):
        parse_cua_result(huge)


def test_a_lost_driver_is_reported_not_retried(desktop) -> None:
    client = _client(desktop)
    client.call("list_windows", {})

    def disconnected(_name, _arguments=None, *, timeout=None):
        raise ConnectionError("gone")

    desktop.call_raw = disconnected
    with pytest.raises(ConnectionError):
        client.call("click", {"pid": 3001_0001, "window_id": 701, "x": 1, "y": 1})


def test_the_drivers_process_is_the_one_this_client_started(desktop, tmp_path, monkeypatch) -> None:
    """The process Row-Bot's window may let bring an app forward (Windows): this client's own Cua Driver, not the
    screen recording's (the same program, another session) nor any other program the server started."""

    import psutil

    executable = tmp_path / "cua-driver.exe"

    class _Child:
        def __init__(self, pid: int, exe: str, session: str | None) -> None:
            self.pid, self._exe, self._session = pid, exe, session

        def exe(self) -> str:
            if self._session is None:
                raise psutil.AccessDenied(self.pid)
            return self._exe

        def environ(self) -> dict[str, str]:
            return {"ROW_BOT_CUA_SESSION_ID": self._session or ""}

    children = [_Child(6001, str(tmp_path / "python.exe"), "row-bot-test-session"),
                _Child(6002, str(executable), "row-bot-recording-session"),
                _Child(6003, str(executable), None),
                _Child(6004, str(executable), "row-bot-test-session")]
    monkeypatch.setattr(psutil, "Process", lambda *_args: type("_Server", (), {
        "children": lambda self, recursive=False: children})())
    client = CuaClient(str(executable), session_id="row-bot-test-session", transport_factory=lambda *_args: desktop)

    assert client.process_id() == 0  # Not started: no process of its own.
    client.start()
    assert client.process_id() == 6004
    client.close()
    assert client.process_id() == 0
