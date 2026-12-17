"""A Mac's two computer use permissions (CU-MAC-GRANTS): asked for in setup, ticked live, finished by a restart.

macOS is faked at its two probes and two prompts: this process's own answers, and a fresh child's. Off a Mac
nothing changes: no permission state, no step.
"""

from __future__ import annotations

import pytest

from row_bot.computer_use import mac_grants
from row_bot.computer_use import readiness as readiness_module
from row_bot.computer_use.readiness import ReadinessCode, acknowledge_disclosure, readiness
from row_bot.mcp_client import requirements

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


class _Mac:
    """macOS as Row-Bot sees it: this process's answers and a fresh child's, and the prompts it raised."""

    def __init__(self, monkeypatch, *, here: dict[str, bool], now: dict[str, bool] | None = None) -> None:
        self.here = dict(here)
        self.now = dict(now or here)
        self.prompts: list[str] = []
        monkeypatch.setattr(mac_grants.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(mac_grants.platform, "machine", lambda: "arm64")
        monkeypatch.setattr(mac_grants, "_here", lambda: dict(self.here))
        monkeypatch.setattr(mac_grants, "_fresh", lambda: dict(self.now))
        monkeypatch.setattr(mac_grants, "_prompt_accessibility", lambda: self.prompts.append("accessibility"))
        monkeypatch.setattr(mac_grants, "_prompt_screen_recording", lambda: self.prompts.append("screen_recording"))


def _installed_cua(tmp_path, monkeypatch, *, doctor_ok: bool = True) -> None:
    monkeypatch.setattr(requirements, "runtimes_dir", lambda: tmp_path / "runtimes")
    acknowledge_disclosure()
    asset = readiness_module.selected_asset()
    assert asset is not None
    root = requirements.runtimes_dir() / "cua-driver" / "0.20.0"
    executable = root / "CuaDriver.app" / "Contents" / "MacOS" / "cua-driver"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"reviewed")
    requirements._write_manifest("cua-driver", {
        "installed": True, "version": "0.20.0", "archive_sha256": asset["sha256"], "root": str(root),
        "executable_path": str(executable), "source": "reviewed-pinned-archive", "doctor_ok": doctor_ok,
    })


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    return tmp_path


def test_off_a_mac_there_are_no_permissions_and_setup_is_unchanged(data, monkeypatch) -> None:
    monkeypatch.setattr(mac_grants.platform, "system", lambda: "Windows")
    monkeypatch.setattr(mac_grants, "_here", lambda: pytest.fail("no macOS probe off a Mac"))

    assert mac_grants.status() is None
    assert mac_grants.missing_here() == ()
    assert mac_grants.can_restart({"ROW_BOT_NATIVE_TRAY_HOST": "1"}) is False
    with pytest.raises(RuntimeError):
        mac_grants.ask()


def test_a_mac_without_its_permissions_asks_for_them_before_any_diagnostics(data, monkeypatch) -> None:
    mac = _Mac(monkeypatch, here={"accessibility": True, "screen_recording": False})
    _installed_cua(data, monkeypatch, doctor_ok=True)

    state = readiness(enabled=True)

    assert state.code is ReadinessCode.PERMISSION_MISSING
    assert state.details == {"missing": ["screen_recording"]}
    assert "CuaDriver" not in state.message + state.remediation
    mac.here["screen_recording"] = True
    assert readiness(enabled=True).code is ReadinessCode.READY


def test_allow_raises_macos_own_prompts_once_only_for_what_is_missing(data, monkeypatch) -> None:
    mac = _Mac(monkeypatch, here={"accessibility": False, "screen_recording": True})

    assert mac_grants.asked() is False
    mac_grants.ask()

    assert mac.prompts == ["accessibility"]
    assert mac_grants.asked() is True


def test_screen_recording_ticks_when_it_lands_and_a_restart_finishes_it(data, monkeypatch) -> None:
    # This run started without Screen Recording; macOS has it now (a fresh process reads it).
    _Mac(monkeypatch, here={"accessibility": True, "screen_recording": False},
         now={"accessibility": True, "screen_recording": True})

    now = mac_grants.status()

    assert now == mac_grants.MacPermissions(accessibility=True, screen_recording=True, restart_needed=True)
    assert now.missing == ()


def test_the_settings_snapshot_shows_the_live_permissions_only_while_setup_waits(data, monkeypatch) -> None:
    from row_bot.application.settings_snapshot import _mac_permissions

    _Mac(monkeypatch, here={"accessibility": False, "screen_recording": False},
         now={"accessibility": True, "screen_recording": False})
    monkeypatch.setenv("ROW_BOT_NATIVE_TRAY_HOST", "1")

    assert _mac_permissions("permission_missing") == {
        "accessibility": True, "screen_recording": False, "restart_needed": False, "asked": False,
        "can_restart": True}
    assert _mac_permissions("ready") is None


def test_restart_saves_the_waiting_chat_once_and_only_a_launcher_restart_keeps_it(data, monkeypatch) -> None:
    from row_bot.access import launcher_control
    from row_bot.access.launcher_control import LauncherControlResult, LauncherControlStatus

    _Mac(monkeypatch, here={"accessibility": True, "screen_recording": False})
    asked: list[str] = []
    answer = LauncherControlStatus.ACCEPTED

    def _relaunch(**_kwargs):
        asked.append("relaunch")
        return LauncherControlResult(answer, answer is not LauncherControlStatus.ACCEPTED)

    monkeypatch.setattr(launcher_control, "request_launcher_relaunch", _relaunch)
    monkeypatch.delenv("ROW_BOT_NATIVE_TRAY_HOST", raising=False)
    with pytest.raises(RuntimeError):  # A source run: nothing would start Row-Bot again.
        mac_grants.restart("chat-a", now=1000.0)
    assert asked == []

    monkeypatch.setenv("ROW_BOT_NATIVE_TRAY_HOST", "1")
    mac_grants.restart("chat-a", now=1000.0)
    assert asked == ["relaunch"]
    assert mac_grants.take_resume(now=1060.0) == "chat-a"
    assert mac_grants.take_resume(now=1061.0) == ""  # Read once.

    mac_grants.restart("chat-b", now=1000.0)
    assert mac_grants.take_resume(now=1000.0 + mac_grants.RESUME_WITHIN_SECONDS + 1) == ""  # Too late.

    answer = LauncherControlStatus.ERROR
    with pytest.raises(RuntimeError):
        mac_grants.restart("chat-c", now=1000.0)
    assert mac_grants.take_resume(now=1001.0) == ""


@pytest.mark.parametrize(("ready", "carried_on"), [(True, "chat-a"), (False, "")])
def test_after_the_restart_the_waiting_chat_carries_on_only_once_computer_use_is_ready(
        data, monkeypatch, ready, carried_on) -> None:
    from row_bot.application import conversation_followups as followups

    mac = _Mac(monkeypatch, here={"accessibility": True, "screen_recording": True})
    _installed_cua(data, monkeypatch, doctor_ok=False)
    monkeypatch.setattr("row_bot.tools.registry.is_enabled", lambda name: name == "computer_use")
    mac_grants._save({mac_grants.RESUME_KEY: {"conversation_id": "chat-a", "at": __import__("time").time()}})
    if not ready:
        mac.here["screen_recording"] = False
    started: list[tuple[str, followups.Followup]] = []
    monkeypatch.setattr(followups, "start", lambda _service, conversation, followup: started.append(
        (conversation, followup)) or {"status": "accepted"})

    assert followups.continue_after_computer_use_setup(object()) == carried_on

    if ready:
        assert [(conversation, followup.kind) for conversation, followup in started] == [("chat-a", "setup")]
        assert started[0][1].prompt.startswith("This is Row-Bot, not the person")
    else:
        assert started == []
    assert mac_grants.take_resume() == ""  # Either way, read once.


def test_the_restart_action_takes_the_waiting_chat_or_the_one_setup_stopped_last(data, monkeypatch) -> None:
    from row_bot.application import settings_commands
    from row_bot.application.settings_commands import SettingsCommandError, _normal_value
    from row_bot.computer_use.service import ComputerError, ComputerUseService

    restarted: list[str] = []
    monkeypatch.setattr(mac_grants, "restart", restarted.append)
    service = ComputerUseService(client_factory=lambda: None)
    service.note_problem("chat-a", ComputerError("x", code="setup_permission_missing"))
    service.note_problem("chat-b", ComputerError("x", code="driver"))
    service.note_problem("chat-c", ComputerError("x", code="setup_not_installed"))
    service.note_problem("chat-a", ComputerError("x", code="setup_permission_missing"))
    monkeypatch.setattr("row_bot.computer_use.service.get_computer_use_service", lambda: service)

    with pytest.raises(SettingsCommandError):
        _normal_value("system", "computer_use.restart", "../../not a chat")
    assert _normal_value("system", "computer_use.restart", "chat-z")[2] == "chat-z"

    assert settings_commands._restart_for_mac_permissions("chat-z")["code"] == "restarting"
    settings_commands._restart_for_mac_permissions(True)
    assert restarted == ["chat-z", "chat-a"]
