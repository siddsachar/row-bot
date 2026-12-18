"""A Mac's two computer use permissions (CU-MAC-GRANTS): asked for in setup, ticked live, finished by a restart.

macOS is faked at its two probes and two prompts: this process's own answers, and a fresh child's. Off a Mac
nothing changes: no permission state, no step.
"""

from __future__ import annotations

from pathlib import Path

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
        mac_grants.ask("accessibility")


def test_a_mac_without_its_permissions_asks_for_them_before_any_diagnostics(data, monkeypatch) -> None:
    mac = _Mac(monkeypatch, here={"accessibility": True, "screen_recording": False})
    _installed_cua(data, monkeypatch, doctor_ok=True)

    state = readiness(enabled=True)

    assert state.code is ReadinessCode.PERMISSION_MISSING
    assert state.details == {"missing": ["screen_recording"]}
    assert "CuaDriver" not in state.message + state.remediation
    mac.here["screen_recording"] = True
    assert readiness(enabled=True).code is ReadinessCode.READY


def test_allow_asks_macos_for_that_one_permission(data, monkeypatch) -> None:
    mac = _Mac(monkeypatch, here={"accessibility": False, "screen_recording": False})
    monkeypatch.setattr(mac_grants, "open_pane", lambda grant: pytest.fail("macOS's own prompt comes first"))

    assert mac_grants.asked() == ()
    assert mac_grants.ask("screen_recording") is False
    assert mac.prompts == ["screen_recording"]
    assert mac_grants.ask("accessibility") is False
    assert mac.prompts == ["screen_recording", "accessibility"]
    assert mac_grants.asked() == ("accessibility", "screen_recording")
    with pytest.raises(ValueError):
        mac_grants.ask("camera")


def test_screen_recording_is_asked_for_from_a_fresh_process(data, monkeypatch) -> None:
    # macOS 27 ignores the request from the long-running app process: no prompt, and Row-Bot not in the list.
    monkeypatch.setattr(mac_grants.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(mac_grants, "_framework", lambda name: pytest.fail(f"{name} asked from the app itself"))
    ran: list[list[str]] = []
    monkeypatch.setattr(mac_grants.subprocess, "run", lambda argv, **_kw: ran.append(argv))

    assert mac_grants.ask("screen_recording") is False

    assert [argv[0] for argv in ran] == [mac_grants.sys.executable]
    assert "CGRequestScreenCaptureAccess()" in ran[0][-1]
    assert "Preflight" not in ran[0][-1]  # Reading the grant first is what keeps the prompt away.


def test_an_unanswered_screen_recording_dialog_counts_as_asked_and_a_failure_does_not(data, monkeypatch) -> None:
    import subprocess

    monkeypatch.setattr(mac_grants.platform, "system", lambda: "Darwin")
    opened: list[str] = []
    monkeypatch.setattr(mac_grants, "open_pane", opened.append)
    problem: list[Exception] = [subprocess.CalledProcessError(1, "python")]

    def _run(argv, **_kwargs):
        raise problem[0]

    monkeypatch.setattr(mac_grants.subprocess, "run", _run)
    with pytest.raises(subprocess.CalledProcessError):
        mac_grants.ask("screen_recording")
    assert mac_grants.asked() == ()

    # The request may not return until the person answers: the dialog is up, so it was asked.
    problem[0] = subprocess.TimeoutExpired("python", 10)
    assert mac_grants.ask("screen_recording") is False
    assert mac_grants.asked() == ("screen_recording",)
    assert mac_grants.ask("screen_recording") is True
    assert opened == ["screen_recording"]


def test_after_a_denial_allow_asks_again_and_opens_that_permissions_settings(data, monkeypatch) -> None:
    from row_bot.application.settings_commands import _run_system_action

    mac = _Mac(monkeypatch, here={"accessibility": False, "screen_recording": False})
    opened: list[str] = []
    monkeypatch.setattr(mac_grants, "open_pane", opened.append)

    first = _run_system_action("computer_use.ask_screen_recording")
    assert (first["code"], opened) == ("asked", [])
    # Denied, or macOS showed nothing: it may never show its prompt again, so the pane opens too.
    again = _run_system_action("computer_use.ask_screen_recording")

    assert mac.prompts == ["screen_recording", "screen_recording"]
    assert (again["code"], opened) == ("opened", ["screen_recording"])
    assert "Screen Recording" in again["message"] and "Turn on Row-Bot" in again["remediation"]


@pytest.mark.parametrize("unusable", [("accessibility",), ("screen_recording",), ("accessibility", "screen_recording")])
def test_a_permission_ticks_when_it_lands_and_a_restart_finishes_it(data, monkeypatch, unusable) -> None:
    # This run started without it; macOS has it now (a fresh process reads it).
    on = {"accessibility": True, "screen_recording": True}
    mac = _Mac(monkeypatch, here={name: name not in unusable for name in on}, now=on)
    _installed_cua(data, monkeypatch)

    now = mac_grants.status()

    assert now == mac_grants.MacPermissions(accessibility=True, screen_recording=True, restart_needed=True)
    assert now.missing == ()
    assert readiness(enabled=True).code is ReadinessCode.PERMISSION_MISSING
    mac.here = on  # Restarted.
    assert mac_grants.status().restart_needed is False
    assert readiness(enabled=True).code is ReadinessCode.READY


def test_the_settings_snapshot_shows_the_live_permissions_only_while_setup_waits(data, monkeypatch) -> None:
    from row_bot.application.settings_snapshot import _mac_permissions

    _Mac(monkeypatch, here={"accessibility": False, "screen_recording": False},
         now={"accessibility": True, "screen_recording": False})
    monkeypatch.setenv("ROW_BOT_NATIVE_TRAY_HOST", "1")

    assert _mac_permissions("permission_missing") == {
        "accessibility": True, "screen_recording": False, "restart_needed": True, "asked": False,
        "can_restart": True, "other_copy": ""}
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
    mac_grants.restart("chat-a", "rev-1", now=1000.0)
    assert asked == ["relaunch"]
    assert mac_grants.take_resume(now=1060.0) == ("chat-a", "rev-1")
    assert mac_grants.take_resume(now=1061.0) == ("", "")  # Read once.

    mac_grants.restart("chat-b", "rev-1", now=1000.0)
    assert mac_grants.take_resume(now=1000.0 + mac_grants.RESUME_WITHIN_SECONDS + 1) == ("", "")  # Too late.

    answer = LauncherControlStatus.ERROR
    with pytest.raises(RuntimeError):
        mac_grants.restart("chat-c", "rev-1", now=1000.0)
    assert mac_grants.take_resume(now=1001.0) == ("", "")


class _Platform:
    """The chat service's parts the resume reads: what runs, and each chat's latest turn."""

    def __init__(self) -> None:
        self.running: set[str] = set()
        self.turns: dict[str, dict] = {}
        self.registry = self
        self.projection = self

    def active(self, conversation_id: str) -> bool:
        return conversation_id in self.running

    def snapshot(self, conversation_id: str) -> dict:
        return {"generation": self.turns.get(conversation_id)}


def _waiting_chats(monkeypatch) -> tuple[_Platform, dict[str, str]]:
    """chat-a stopped at setup in turn-a, which ended normally; each chat's saved revision."""
    # Imported before its service is faked: first imported after, the tool would keep the fake for later tests.
    import row_bot.tools.computer_use_tool  # noqa: F401  (registers the Computer use tool)
    from row_bot.computer_use.service import ComputerError, ComputerUseService

    computer = ComputerUseService(client_factory=lambda: None)
    computer.note_problem("chat-a", ComputerError("x", code="setup_permission_missing"), "turn-a")
    computer.note_problem("chat-b", ComputerError("x", code="driver"), "turn-b")
    monkeypatch.setattr("row_bot.computer_use.service.get_computer_use_service", lambda: computer)
    platform = _Platform()
    monkeypatch.setattr("row_bot.threads.get_latest_checkpoint_messages", lambda _chat: [])
    platform.turns = {"chat-a": {"generation_id": "turn-a", "status": "completed"},
                      "chat-b": {"generation_id": "turn-b", "status": "completed"}}
    revisions = {"chat-a": "rev-1", "chat-b": "rev-1"}
    monkeypatch.setattr("row_bot.threads.get_latest_checkpoint_revision", lambda chat: revisions.get(chat, ""))
    return platform, revisions


def test_only_a_chat_whose_last_turn_stopped_at_setup_is_kept_for_the_restart(data, monkeypatch) -> None:
    from row_bot.application.conversation_followups import chat_waiting_for_setup

    platform, _revisions = _waiting_chats(monkeypatch)
    assert chat_waiting_for_setup(platform, "chat-a") == ("chat-a", "rev-1")
    assert chat_waiting_for_setup(platform) == ("chat-a", "rev-1")  # The one setup stopped last.
    assert chat_waiting_for_setup(platform, "chat-b") == ("", "")  # Not a setup stop.
    assert chat_waiting_for_setup(platform, "chat-z") == ("", "")  # No stop at all.

    platform.turns["chat-a"]["status"] = "stopped"  # The person stopped that turn.
    assert chat_waiting_for_setup(platform, "chat-a") == ("", "")
    platform.turns["chat-a"] = {"generation_id": "turn-a2", "status": "completed"}  # They wrote again.
    assert chat_waiting_for_setup(platform, "chat-a") == ("", "")
    platform.turns["chat-a"] = {"generation_id": "turn-a", "status": "completed"}
    platform.running.add("chat-a")  # It's working right now.
    assert chat_waiting_for_setup(platform, "chat-a") == ("", "")


def _first_run_chat(monkeypatch, platform: _Platform, revisions: dict[str, str]) -> list:
    """chat-c, computer use still off: the model showed the setup card and the computer tool never ran."""
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from row_bot import self_settings

    monkeypatch.setattr("row_bot.tools.registry.is_enabled", lambda _name: False)
    monkeypatch.setattr(readiness_module, "disclosure_acknowledged", lambda: False)
    call = {"id": "call-1", "name": "row_bot_update_setting",
            "args": {"setting": "tool_toggle", "value": "computer_use:on"}}
    messages = [
        HumanMessage(content="Type hello in TextEdit"),
        AIMessage(content="", tool_calls=[call]),
        ToolMessage(name="row_bot_update_setting", tool_call_id="call-1",
                    content=self_settings.change("tool_toggle", "computer_use:on")),
        AIMessage(content="Once it's set up, I'll type it."),
    ]
    chats = {"chat-c": messages, "chat-b": [HumanMessage(content="Hi"), AIMessage(content="Hello")]}
    monkeypatch.setattr("row_bot.threads.get_latest_checkpoint_messages", lambda chat: chats.get(chat, []))
    platform.turns["chat-c"] = {"generation_id": "turn-c", "status": "completed"}
    revisions["chat-c"] = "rev-1"
    return messages


def test_a_first_run_chat_shown_the_setup_card_carries_on_after_the_restart(data, monkeypatch) -> None:
    from row_bot.application import client_platform, conversation_followups as followups, settings_commands

    platform, revisions = _waiting_chats(monkeypatch)
    _first_run_chat(monkeypatch, platform, revisions)
    monkeypatch.setattr(client_platform, "client_platform_service", platform)
    monkeypatch.setattr(mac_grants, "can_restart", lambda: True)
    monkeypatch.setattr("row_bot.access.launcher_control.request_launcher_relaunch",
                        lambda: type("Answer", (), {"accepted": True})())

    settings_commands._restart_for_mac_permissions("chat-c")

    _Mac(monkeypatch, here={"accessibility": True, "screen_recording": True})
    monkeypatch.setattr(readiness_module, "disclosure_acknowledged", lambda: True)
    _installed_cua(data, monkeypatch, doctor_ok=False)
    monkeypatch.setattr("row_bot.tools.registry.is_enabled", lambda name: name == "computer_use")
    started: list[tuple[str, str]] = []
    monkeypatch.setattr(followups, "start", lambda _service, conversation, followup: started.append(
        (conversation, followup.kind)) or {"status": "accepted"})
    # The launcher looks first, to open the window on that chat; the server then takes it, once.
    assert mac_grants.waiting_resume() == ("chat-c", "rev-1")
    assert followups.continue_after_computer_use_setup(platform) == "chat-c"
    assert followups.continue_after_computer_use_setup(platform) == ""
    assert started == [("chat-c", "setup")]


@pytest.mark.parametrize("change", ["wrote", "stopped", "running", "no_card"])
def test_a_first_run_chat_is_kept_only_while_the_card_is_its_latest_finished_turn(
        data, monkeypatch, change) -> None:
    from langchain_core.messages import AIMessage, HumanMessage

    from row_bot.application.conversation_followups import chat_waiting_for_setup

    platform, revisions = _waiting_chats(monkeypatch)
    messages = _first_run_chat(monkeypatch, platform, revisions)
    assert chat_waiting_for_setup(platform, "chat-c") == ("chat-c", "rev-1")
    chat = "chat-c"
    if change == "wrote":
        messages += [HumanMessage(content="Never mind"), AIMessage(content="OK")]
        platform.turns[chat] = {"generation_id": "turn-c2", "status": "completed"}
    elif change == "stopped":
        platform.turns[chat]["status"] = "stopped"
    elif change == "running":
        platform.running.add(chat)
    else:
        chat = "chat-b"  # The id alone proves nothing: its latest turn showed no such card.

    assert chat_waiting_for_setup(platform, chat) == ("", "")


def test_a_restart_for_accessibility_alone_carries_the_chat_on(data, monkeypatch) -> None:
    from row_bot.application import client_platform, conversation_followups as followups, settings_commands

    platform, _revisions = _waiting_chats(monkeypatch)
    mac = _Mac(monkeypatch, here={"accessibility": False, "screen_recording": True},
               now={"accessibility": True, "screen_recording": True})
    _installed_cua(data, monkeypatch, doctor_ok=False)
    monkeypatch.setenv("ROW_BOT_NATIVE_TRAY_HOST", "1")
    monkeypatch.setattr(client_platform, "client_platform_service", platform)
    monkeypatch.setattr("row_bot.tools.registry.is_enabled", lambda name: name == "computer_use")
    monkeypatch.setattr("row_bot.access.launcher_control.request_launcher_relaunch",
                        lambda: type("Answer", (), {"accepted": True})())
    started: list[str] = []
    monkeypatch.setattr(followups, "start", lambda _service, conversation, _followup: started.append(
        conversation) or {"status": "accepted"})
    assert mac_grants.status().restart_needed is True

    settings_commands._restart_for_mac_permissions("chat-a")
    mac.here["accessibility"] = True  # The new run can use it.

    assert followups.continue_after_computer_use_setup(platform) == "chat-a"
    assert started == ["chat-a"]


def test_after_the_restart_the_waiting_chat_carries_on_once_never_twice(data, monkeypatch) -> None:
    from row_bot.application import conversation_followups as followups

    platform, revisions = _waiting_chats(monkeypatch)
    _Mac(monkeypatch, here={"accessibility": True, "screen_recording": True})
    _installed_cua(data, monkeypatch, doctor_ok=False)
    monkeypatch.setattr("row_bot.tools.registry.is_enabled", lambda name: name == "computer_use")
    started: list[tuple[str, followups.Followup]] = []
    monkeypatch.setattr(followups, "start", lambda _service, conversation, followup: started.append(
        (conversation, followup)) or {"status": "accepted"})
    mac_grants._save({mac_grants.RESUME_KEY: {"conversation_id": "chat-a", "revision": "rev-1",
                                              "at": __import__("time").time()}})

    assert followups.continue_after_computer_use_setup(platform) == "chat-a"
    assert followups.continue_after_computer_use_setup(platform) == ""  # Never twice.
    assert [(conversation, followup.kind) for conversation, followup in started] == [("chat-a", "setup")]
    assert started[0][1].prompt.startswith("This is Row-Bot, not the person")


@pytest.mark.parametrize("change", ["wrote", "running", "not_ready"])
def test_after_the_restart_a_chat_that_changed_or_isnt_ready_waits_for_the_person(
        data, monkeypatch, change) -> None:
    from row_bot.application import conversation_followups as followups

    platform, revisions = _waiting_chats(monkeypatch)
    mac = _Mac(monkeypatch, here={"accessibility": True, "screen_recording": True})
    _installed_cua(data, monkeypatch, doctor_ok=False)
    monkeypatch.setattr("row_bot.tools.registry.is_enabled", lambda name: name == "computer_use")
    started: list[str] = []
    monkeypatch.setattr(followups, "start", lambda _service, conversation, _followup: started.append(
        conversation) or {"status": "accepted"})
    mac_grants._save({mac_grants.RESUME_KEY: {"conversation_id": "chat-a", "revision": "rev-1",
                                              "at": __import__("time").time()}})
    if change == "wrote":
        revisions["chat-a"] = "rev-2"
    elif change == "running":
        platform.running.add("chat-a")
    else:
        mac.here["screen_recording"] = False

    assert followups.continue_after_computer_use_setup(platform) == ""
    assert started == []
    assert mac_grants.take_resume() == ("", "")  # Read once either way.


def test_the_restart_action_keeps_only_the_chat_that_waits_for_setup(data, monkeypatch) -> None:
    from row_bot.application import client_platform, settings_commands
    from row_bot.application.settings_commands import SettingsCommandError, _normal_value

    platform, _revisions = _waiting_chats(monkeypatch)
    monkeypatch.setattr(client_platform, "client_platform_service", platform)
    restarted: list[tuple[str, str]] = []
    monkeypatch.setattr(mac_grants, "restart", lambda chat, revision: restarted.append((chat, revision)))

    with pytest.raises(SettingsCommandError):
        _normal_value("system", "computer_use.restart", "../../not a chat")
    assert _normal_value("system", "computer_use.restart", "chat-z")[2] == "chat-z"

    assert settings_commands._restart_for_mac_permissions("chat-z")["code"] == "restarting"
    settings_commands._restart_for_mac_permissions("chat-b")
    settings_commands._restart_for_mac_permissions(True)
    assert restarted == [("", ""), ("", ""), ("chat-a", "rev-1")]


def test_another_copy_with_the_same_bundle_id_is_named(data, monkeypatch, tmp_path) -> None:
    import plistlib
    import subprocess

    here = tmp_path / "Here" / "Row-Bot.app"
    (here / "Contents" / "MacOS").mkdir(parents=True)
    (here / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "ai.row-bot.assistant"}))
    download = tmp_path / "Downloads" / "Row-Bot-old.app"
    other = Path("/Applications/Row-Bot.app")
    monkeypatch.setenv("ROW_BOT_HOST_EXECUTABLE", str(here / "Contents" / "MacOS" / "row-bot"))
    asked: list[list[str]] = []

    def _mdfind(command, **_kwargs):
        asked.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=f"{here}\n{download}\n{other}\n", stderr="")

    monkeypatch.setattr(mac_grants.subprocess, "run", _mdfind)
    monkeypatch.setattr(mac_grants, "_OTHER_COPY", None)
    assert mac_grants.other_copy() == str(other)  # The installed copy before an old download.
    assert mac_grants.other_copy() == str(other)  # Looked for once.
    assert asked == [["mdfind", "kMDItemCFBundleIdentifier == 'ai.row-bot.assistant'"]]


@pytest.mark.parametrize("pressed", ["chat", "settings", "long_ago", "never"])
def test_restart_to_finish_runs_the_check_by_itself(data, monkeypatch, pressed) -> None:
    """After the restart the setup card still wanted one more press, on Check (N20)."""
    import time

    from row_bot.application import conversation_followups as followups

    platform, _revisions = _waiting_chats(monkeypatch)
    _Mac(monkeypatch, here={"accessibility": True, "screen_recording": True})
    _installed_cua(data, monkeypatch, doctor_ok=False)
    monkeypatch.setattr("row_bot.tools.registry.is_enabled", lambda name: name == "computer_use")
    order: list[str] = []
    monkeypatch.setattr(readiness_module, "run_cua_diagnostics", lambda: order.append("check"))
    monkeypatch.setattr(followups, "start", lambda *_args: order.append("chat") or {"status": "accepted"})
    chat = ("chat-a", "rev-1") if pressed == "chat" else ("", "")
    if pressed != "never":
        ago = mac_grants.RESUME_WITHIN_SECONDS + 5 if pressed == "long_ago" else 0
        mac_grants._save({mac_grants.RESUME_KEY: {"conversation_id": chat[0], "revision": chat[1],
                                                  "at": time.time() - ago}})

    followups.continue_after_computer_use_setup(platform)
    followups.continue_after_computer_use_setup(platform)  # The next start: nothing is left to finish.

    assert order == {"chat": ["check", "chat"], "settings": ["check"]}.get(pressed, [])
