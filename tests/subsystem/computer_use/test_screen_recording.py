"""Recording the screen through Cua Driver (F2): only with Computer use set up, always asking first.

Without Computer use the tool says plainly what's needed and how to set it up. On Windows Cua's
video needs ffmpeg: without one the same card asks to download it first (F3), and Cua then finds
the downloaded ffmpeg first on its PATH; if Cua still can't, it says so and leaves nothing running. The recording runs on a Cua client of
its own, always into one private folder under Row-Bot's data, which goes once the video is saved
to the conversation. The model's actions and the generic client paths still can't reach the
recording tools. Cua is a fake transport here: nothing records.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from row_bot import recordings
from row_bot.computer_use.client import CuaClient
from row_bot.computer_use.readiness import CuaReadiness, ReadinessCode
from row_bot.mcp_client.results import RawCallContent, RawCallResult
from row_bot.tools import approval_gate
from tests.subsystem.client_protocol.test_protocol_application import service  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

_MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64


class _RecordingTransport:
    """Cua's recording tools: start writes turn folders and a video into output_dir; stop finalizes it."""

    def __init__(self, *, video_active: bool = True, last_error: str = "") -> None:
        self.video_active, self.last_error = video_active, last_error
        self.calls: list[tuple[str, dict]] = []
        self.closed = False
        self.folder: Path | None = None

    def open(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    def call_raw(self, name: str, arguments: dict | None = None) -> RawCallResult:
        args = dict(arguments or {})
        self.calls.append((name, args))
        state: dict = {}
        if name == "start_recording":
            self.folder = Path(args["output_dir"])
            (self.folder / "turn-00001").mkdir(parents=True)
            (self.folder / "turn-00001" / "action.json").write_text('{"text": "secret"}', encoding="utf-8")
            state = {"recording": True, "video_active": self.video_active, "last_error": self.last_error or None}
        elif name == "stop_recording":
            if self.video_active and self.folder is not None:
                (self.folder / "recording.mp4").write_bytes(_MP4)
            state = {"recording": False, "video_active": False,
                     "last_video_path": str(self.folder / "recording.mp4") if self.folder else None}
        return RawCallResult((RawCallContent(kind="text", text="ok"),), state, False)


@pytest.fixture
def screen(service, tmp_path, monkeypatch):  # noqa: F811
    from row_bot import threads

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("platform.system", lambda: "Windows")
    chat = threads.create_thread("Demo", seed_default_skills=False)
    from row_bot import ffmpeg_runtime

    state = SimpleNamespace(chat=chat, mode="approve", answer=True, asked=[], transport=_RecordingTransport(),
                            ready=ReadinessCode.READY, environments=[], installs=[],
                            ffmpeg=ffmpeg_runtime.Ffmpeg(executable="C:/Tools/ffmpeg/ffmpeg.exe", source="path",
                                                         version="7.1", licence="GPL version 3 or later"))
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: state.ffmpeg)
    monkeypatch.setattr("row_bot.agent.get_active_runtime_context",
                        lambda: {"thread_id": state.chat, "runtime_surface": "normal_chat"})
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: state.mode)
    monkeypatch.setattr("langgraph.types.interrupt", lambda payload: state.asked.append(payload) or state.answer)
    monkeypatch.setattr("row_bot.computer_use.readiness.readiness",
                        lambda **_kw: CuaReadiness(state.ready, "fixture"))
    monkeypatch.setattr("row_bot.computer_use.recording._default_client",
                        lambda: CuaClient("fake-cua-driver.exe",
                                          transport_factory=lambda _exe, _session, env: state.environments.append(
                                              env) or state.transport))
    yield state
    recordings.stop_all(timeout=5)


def _computer(action: str, **kwargs) -> str:
    from row_bot.tools.computer_use_tool import computer_record

    return computer_record({"start_recording": "start", "stop_recording": "stop"}.get(action, action), **kwargs)


@pytest.mark.parametrize("code", [ReadinessCode.NOT_INSTALLED, ReadinessCode.HASH_MISMATCH])
def test_without_computer_use_set_up_it_says_how_to_set_it_up(screen, code):
    screen.ready = code
    result = _computer("start_recording")

    assert result == (
        "Recording your screen needs Computer use set up. Open Settings › System › Browser and computer use, "
        "turn on Computer use and finish its setup (it installs Cua Driver after you review it), then ask again."
    )
    assert screen.asked == [] and screen.transport.calls == []


def test_it_asks_records_into_a_private_folder_and_saves_the_video_to_the_chat(screen):
    from row_bot.application.attachments import read_attachment
    from row_bot.data_paths import get_row_bot_data_dir

    started = _computer("start_recording", minutes=2)

    [asked] = screen.asked
    assert asked["question"] == "Record your screen?"
    assert "everything on your main screen, including other apps and notifications, for up to 2 minutes" in (
        asked["description"])
    assert started.startswith("Recording rec-")
    record = recordings.active_for(screen.chat, "screen")
    assert record is not None and record.max_seconds == 120
    name, args = screen.transport.calls[-1]
    assert name == "start_recording" and set(args) == {"output_dir", "record_video"}
    assert args["record_video"] is True
    assert Path(args["output_dir"]).is_relative_to(get_row_bot_data_dir())

    stopped = _computer("stop_recording")

    # Its output first (W4): history masking keeps a result's first line.
    assert stopped.startswith(f'Recording {record.recording_id}: Output "screen-recording" v1 (working) · '
                              "generated-screen-recording.mp4\nSaved 0:")
    assert (record.status, record.stopped_by) == ("saved", "agent")
    assert read_attachment(record.media_ref)[1] == _MP4
    assert screen.transport.closed is True
    assert not Path(args["output_dir"]).exists()  # Cua's turn folders (screenshots, typed text) go too.


def test_a_screen_recording_started_in_a_turn_ends_with_it_and_its_video_is_saved(screen, monkeypatch):
    """5.6: one Row-Bot started stops when the turn that started it ends without stopping it (the agent's
    seam calls ``end_turn`` for every turn that ends), within its time limit."""
    from row_bot.application.attachments import read_attachment

    monkeypatch.setattr("row_bot.agent.get_active_runtime_context",
                        lambda: {"thread_id": screen.chat, "runtime_surface": "normal_chat", "generation_id": "turn-3"})
    started = _computer("start_recording", minutes=30)
    record = recordings.active_for(screen.chat, "screen")
    assert "until it's stopped, this turn ends or 30 minutes pass." in started
    assert "for up to 30 minutes while it works on this reply" in screen.asked[0]["description"]
    assert (record.started_by, record.turn) == ("agent", "turn-3")

    assert recordings.end_turn(screen.chat, "turn-2") == 0 and record.status == "recording", "another turn's end"
    assert recordings.end_turn(screen.chat, "turn-3") == 1
    assert recordings.wait(record, 10)

    assert (record.status, record.stopped_by) == ("saved", "turn_ended")
    assert "stop_recording" in [name for name, _args in screen.transport.calls]
    assert read_attachment(record.media_ref)[1] == _MP4


def test_without_ffmpeg_it_says_so_and_leaves_nothing_running(screen):
    screen.transport = _RecordingTransport(video_active=False, last_error="ffmpeg not found on PATH")
    result = _computer("start_recording")

    assert result.startswith("Recording your screen on this computer needs ffmpeg, and Cua Driver couldn't find it.")
    assert [name for name, _args in screen.transport.calls if "recording" in name] == [
        "start_recording", "stop_recording"]
    assert screen.transport.closed is True
    assert recordings.list_recordings(screen.chat) == []
    assert not screen.transport.folder.exists()


def _without_ffmpeg(screen, monkeypatch, wheel_key: str | None = "windows-x86_64"):
    from row_bot import ffmpeg_runtime

    from row_bot.data_paths import get_row_bot_data_dir

    screen.ffmpeg = None
    folder = get_row_bot_data_dir() / "ffmpeg" / "imageio-ffmpeg-0.6.0-windows-x86_64"
    downloaded = ffmpeg_runtime.Ffmpeg(executable=str(folder / "ffmpeg.exe"), source="row_bot", version="7.1",
                                       licence="GPL version 3 or later")
    monkeypatch.setattr(ffmpeg_runtime, "current_wheel",
                        lambda *_a, **_k: ffmpeg_runtime.WHEELS.get(wheel_key or ""))
    monkeypatch.setattr(ffmpeg_runtime, "install", lambda **_kw: screen.installs.append(1) or downloaded)
    return downloaded


def test_without_ffmpeg_one_card_asks_to_download_it_and_record_and_cua_finds_it(screen, monkeypatch):
    downloaded = _without_ffmpeg(screen, monkeypatch)

    started = _computer("start_recording", minutes=2)

    [asked] = screen.asked
    assert asked["question"] == ("To record your screen, Row-Bot needs a one-time 30 MB video tool download. "
                                 "Download it and record your screen?")
    assert "approve_verb" not in asked, "its yes also records, so the button isn't just Download"
    assert "from PyPI (files.pythonhosted.org)" in asked["description"]
    assert "This happens once. Then Row-Bot will record everything on your main screen" in asked["description"]
    assert asked["args"]["from"] == "files.pythonhosted.org" and asked["args"]["minutes"] == 2
    assert screen.installs == [1] and started.startswith("Recording rec-")
    path = screen.environments[-1].get("PATH") or screen.environments[-1].get("Path")
    assert path.split(os.pathsep)[0] == downloaded.folder


def test_a_denied_ffmpeg_download_records_nothing(screen, monkeypatch):
    _without_ffmpeg(screen, monkeypatch)
    screen.answer = False

    assert "didn't allow recording the screen" in _computer("start_recording")
    assert screen.installs == [] and screen.transport.calls == []


def test_where_ffmpeg_cant_be_downloaded_it_says_how_to_install_it(screen, monkeypatch):
    _without_ffmpeg(screen, monkeypatch, wheel_key=None)
    monkeypatch.setattr("platform.machine", lambda: "ARM64")

    assert "winget install Gyan.FFmpeg" in _computer("start_recording")
    assert screen.asked == [] and screen.transport.calls == []


def test_an_ffmpeg_on_path_is_left_to_cua_s_own_path(screen):
    assert _computer("start_recording").startswith("Recording rec-")
    path = screen.environments[-1].get("PATH") or screen.environments[-1].get("Path") or ""
    assert not path.startswith("C:/Tools/ffmpeg")


def test_block_refuses_and_a_denial_records_nothing(screen):
    screen.mode = "block"
    assert _computer("start_recording") == "BLOCKED: Recording the screen needs approval, and this chat is on Block."
    screen.mode, screen.answer = "approve", False
    assert "didn't allow recording the screen" in _computer("start_recording")
    assert screen.transport.calls == []


def test_hands_off_records_without_asking(screen):
    screen.mode = "full"
    assert _computer("start_recording").startswith("Recording rec-")
    assert screen.asked == []


def test_the_recording_tools_stay_out_of_the_models_and_generic_paths(screen):
    client = CuaClient("fake-cua-driver.exe", transport_factory=lambda *_args: screen.transport)
    for tool in ("start_recording", "stop_recording"):
        with pytest.raises(PermissionError):
            client.call(tool, {"output_dir": "/tmp/x"})
    with pytest.raises(PermissionError):
        client.call_recording("install_ffmpeg", {"confirm": True})
    with pytest.raises(PermissionError):
        client.call_recording("start_recording", {"output_dir": "relative/folder"})
    with pytest.raises(PermissionError):
        client.call_recording("start_recording", {"output_dir": str(Path.cwd()), "record_video": False})
    assert screen.transport.calls == []


@pytest.mark.parametrize("context", [{"runtime_surface": "channel"}, {"channel_streaming": True}])
def test_a_channel_chat_never_records_the_screen(screen, monkeypatch, context):
    """The person is usually away from this computer's screen; a chat, workflow or helper may (5.3.1 B4)."""
    monkeypatch.setattr("row_bot.agent.get_active_runtime_context", lambda: dict(context))

    assert _computer("start_recording").startswith("Recording the screen works in Row-Bot on this computer, "
                                                   "not from a channel chat")
    assert screen.asked == [] and screen.transport.calls == []


def test_beats_marked_while_the_screen_records_are_kept_with_it_for_its_video(screen):
    """C9: a screen recording takes beats as a browser recording does, and its video's scenes come from them."""
    assert _computer("beat", note="Open the report").startswith("The screen isn't being recorded in this chat")
    _computer("start_recording")

    marked = _computer("beat", beat="live", note="Open the report", line="Here is this week's report.")
    worked = _computer("beat", beat="work", note="Waiting for the export")
    stopped = _computer("stop_recording")

    assert marked.startswith("Marked live at 0:00: shown as it happens.") and "Its line takes about" in marked
    assert worked.startswith("Marked work at 0:00: sped up in the video.")
    record = recordings.latest_for(screen.chat, "screen")
    assert [(kind, note) for _at, kind, note, _line in record.beats] == [
        ("live", "Open the report"), ("work", "Waiting for the export")]
    assert f"The video tool makes scenes from them (recording={record.recording_id})." in stopped


def test_what_row_bot_does_on_the_screen_while_it_records_is_logged_where_it_is_on_the_main_display(
        turn, monkeypatch, tmp_path):
    """C9: each click is logged with its control's box on the main display (the screen recorded), typing goes into
    the control clicked, and a click on another monitor isn't in the recording, so it isn't logged."""
    from row_bot.computer_use.recording import ScreenRecording
    from tests.subsystem.computer_use.test_task_suite import click

    capture = ScreenRecording(tmp_path / "rec", max_seconds=60, size_limit=10 ** 9, on_end=lambda *_args: None)
    monkeypatch.setattr(recordings, "active_for", lambda _chat, kind: SimpleNamespace(capture=capture)
                        if kind == "screen" else None)
    monkeypatch.setattr("row_bot.computer_use.display.main_display_size", lambda: (2560.0, 1440.0))
    turn.mode = "full"

    click(turn, turn.call("screenshot", app="Calculator"), "Seven")
    turn.call("type", text="12")
    click(turn, turn.call("screenshot", app="Microsoft Edge"), "Sign out")  # On the monitor left of the main one.

    assert [action[2] for action in capture.actions] == ["click", "type"]
    seven = (1321 / 2560, 501 / 1440, 80 / 2560, 60 / 1440)  # Calculator's "Seven", on screen at 1321,501, 80×60.
    for action in capture.actions:
        assert action[3:7] == pytest.approx(seven, abs=1e-3)
    assert capture.trail and capture.trail[-1][1:] == pytest.approx((seven[0] + seven[2] / 2, seven[1] + seven[3] / 2),
                                                                    abs=1e-3)


@pytest.mark.parametrize("front", ["page", "app"])
def test_a_screen_recording_of_row_bot_records_normally_while_computer_use_stays_off_it(screen, turn, desktop, front):
    """R15 keeps computer use off Row-Bot's own page; a recording of the screen showing Row-Bot (a demo video) is
    another tool on its own Cua client, and nothing of R15 stops, pauses or blanks it."""
    from row_bot.application.attachments import read_attachment
    from tests.subsystem.computer_use.test_task_suite import OWN_PAGE, _edge

    turn.monkeypatch.setattr("row_bot.computer_use.service._this_instance", lambda: (8197, frozenset()))
    turn.thread_id, turn.mode, screen.mode = screen.chat, "full", "full"
    turn._patch_turn()
    if front == "page":
        _edge(desktop, "Row-Bot - Personal - Microsoft Edge", address="127.0.0.1:8197/app-v2/#/chat/1")
    else:
        desktop.front = 901  # Row-Bot's own app window.

    assert _computer("start_recording", minutes=2).startswith("Recording rec-")
    record = recordings.active_for(screen.chat, "screen")
    refused = turn.call("screenshot", app="Microsoft Edge" if front == "page" else "Row-Bot")

    assert refused == OWN_PAGE if front == "page" else refused.startswith("Error: No window")
    # The recording ran on through it: still recording, and its Cua was told nothing after the start.
    assert recordings.active_for(screen.chat, "screen") is record and record.status == "recording"
    assert [name for name, _args in screen.transport.calls][-1] == "start_recording"
    assert "stop_recording" not in [name for name, _args in screen.transport.calls]

    _computer("stop_recording")

    assert (record.status, record.stopped_by) == ("saved", "agent")
    assert read_attachment(record.media_ref)[1] == _MP4



def test_the_model_is_told_the_same_time_limit_a_recording_keeps() -> None:
    from row_bot.tools.computer_use_tool import ComputerRecordInput

    told = ComputerRecordInput.model_json_schema()["properties"]["minutes"]["description"]
    longest, default = recordings.minutes(10_000), recordings.minutes(0)

    assert f"default {default}, at most {longest})" in told
