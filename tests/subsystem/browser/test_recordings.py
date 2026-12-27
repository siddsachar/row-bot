"""Recording Row-Bot's browser (F2): starting asks by the approval level, stopping never does, and a
recording runs until it's stopped, carrying on in parts before a video outgrows the chat (V8). One Row-Bot
started stops by itself after an hour, and after 10 minutes in which its page didn't change (5.6).

The approval tests use a fake capture (nothing records); the encoder tests write a real H.264
MP4 from a few pictures through PyAV, with a clock that runs fast.
"""

from __future__ import annotations

import io
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from row_bot import recordings
from row_bot.approval_review import ReviewVerdict
from row_bot.browser.recording import PageRecorder, draw_touch, encoder_problem, touch_at
from row_bot.browser.service import BrowserSessionManager
from row_bot.tools import approval_gate, browser_tool

pytestmark = pytest.mark.subsystem


class _Capture:
    def __init__(self, on_end):
        self.on_end = on_end
        self.stopped: list[str] = []

    def request_stop(self, reason: str) -> None:
        self.stopped.append(reason)
        self.on_end(reason, None)


@pytest.fixture
def browser(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    manager = BrowserSessionManager()
    monkeypatch.setattr(browser_tool, "_session_manager", manager)
    state = SimpleNamespace(mode="approve", answer=True, asked=[], reviewed=[], captures=[], limits=[],
                            verdict=ReviewVerdict("approve", "You asked for a recording of the sign-up."))
    monkeypatch.setattr(browser_tool, "_get_thread_id", lambda: "conversation-a")
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: state.mode)
    monkeypatch.setattr("langgraph.types.interrupt", lambda payload: state.asked.append(payload) or state.answer)
    monkeypatch.setattr("row_bot.approval_review.review",
                        lambda payload, **_kw: state.reviewed.append(payload) or state.verdict)
    monkeypatch.setattr("row_bot.browser.recording.encoder_problem", lambda: "")
    session = manager.get_session("conversation-a")
    monkeypatch.setattr(session, "current_url", lambda _thread="default": "http://localhost:5173/signup")

    def start_recording(path, *, size_limit, on_end, show_pointer=False, thread_id="default", max_seconds=0.0,
                        idle_seconds=0.0):
        capture = _Capture(on_end)
        state.captures.append((thread_id, show_pointer, size_limit, capture))
        state.limits.append((max_seconds, idle_seconds))
        return capture

    monkeypatch.setattr(session, "start_recording", start_recording)
    yield state
    recordings.stop_all(timeout=1)
    manager.kill_all()


def _record(action: str, **kwargs) -> str:
    tools = {tool.name: tool for tool in browser_tool.BrowserTool().as_langchain_tools()}
    return tools["browser_record"].func(action, **kwargs)


def test_ask_asks_before_recording_and_says_what_is_recorded(browser):
    result = _record("start")

    [asked] = browser.asked
    assert asked["question"] == "Record Row-Bot's browser in this chat?"
    assert "while it works on this reply (an hour at most)" in asked["description"]
    assert "Password and card fields are hidden" in asked["description"]
    assert result.startswith("Recording rec-") and (
        "recording Row-Bot's browser in this chat until it's stopped, this turn ends, 60 minutes pass or the page "
        "doesn't change for 10 minutes. Stop it when the steps are done." in result)
    assert "drawn pointer" not in result
    [(conversation, show_pointer, size_limit, _capture)] = browser.captures
    assert (conversation, show_pointer, size_limit) == ("conversation-a", False, recordings.SIZE_LIMIT), \
        "no pointer drawn unless asked (V8)"
    assert browser.limits == [(3600, 600)], "an hour at most, and 10 minutes with no change on the page (5.6)"
    [record] = recordings.list_recordings("conversation-a")
    assert recordings.view(record)["max_seconds"] == 3600 and record.started_by == "agent"


def test_a_pointer_is_drawn_only_when_asked(browser):
    result = _record("start", pointer=True)

    [(_conversation, show_pointer, _size, _capture)] = browser.captures
    assert show_pointer is True and "with a drawn pointer" in result


def test_a_denied_recording_never_starts(browser):
    browser.answer = False
    result = _record("start")

    assert "didn't allow recording" in result
    assert browser.captures == [] and recordings.list_recordings("conversation-a") == []


def test_auto_asks_the_reviewer_and_hands_off_doesnt_ask(browser):
    browser.mode = "auto"
    _record("start")
    assert browser.asked == [] and len(browser.reviewed) == 1
    _record("stop")

    browser.mode = "full"
    _record("start")
    assert browser.asked == [] and len(browser.reviewed) == 1
    assert len(browser.captures) == 2


def test_block_refuses_recording(browser):
    browser.mode = "block"
    result = _record("start")

    assert result == "BLOCKED: Recording needs approval, and this chat is on Block."
    assert browser.captures == []


def test_stopping_never_asks_and_says_what_happened(browser):
    _record("start")
    browser.mode = "block"  # Even on Block, a stop goes through.
    result = _record("stop")

    [(_, _, _, capture)] = browser.captures
    assert capture.stopped == ["agent"]
    assert result.startswith("Recording rec-") and "nothing was recorded" in result
    [record] = recordings.list_recordings("conversation-a")
    assert (record.status, record.stopped_by, record.problem) == ("failed", "agent", "nothing_recorded")
    assert len(browser.asked) == 1


def test_one_browser_recording_at_a_time_per_chat(browser):
    first = _record("start")
    second = _record("start")

    assert second == first.split(" Do the steps")[0]
    assert len(browser.captures) == 1 and len(browser.asked) == 1


def test_without_a_page_there_is_nothing_to_record(browser, monkeypatch):
    session = browser_tool._session_manager.get_session("conversation-a")
    monkeypatch.setattr(session, "current_url", lambda _thread="default": "")

    assert _record("start").startswith("Open a page with browser_navigate first")
    assert browser.asked == []


def test_a_copy_without_video_support_says_so_plainly(browser, monkeypatch):
    monkeypatch.setattr("row_bot.browser.recording.encoder_problem",
                        lambda: "Recording needs Row-Bot's video support, which isn't installed in this copy.")

    assert _record("start").startswith("Recording needs Row-Bot's video support")
    assert browser.asked == []


# ── The encoder ─────────────────────────────────────────────────────────────

needs_encoder = pytest.mark.skipif(bool(encoder_problem()), reason="PyAV with H.264 isn't installed")


def _jpeg(colour: tuple[int, int, int], size=(320, 200)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="JPEG")
    return buffer.getvalue()


class _Clock:
    """A clock that runs fast; with ``stop_at``, the recording is stopped once that many seconds have passed."""

    def __init__(self, step: float, stop_at: float | None = None) -> None:
        self.now, self.step, self.stop_at = 0.0, step, stop_at
        self.recorder: PageRecorder | None = None

    def __call__(self) -> float:
        self.now += self.step
        if self.stop_at is not None and self.recorder is not None and self.now >= self.stop_at:
            self.recorder.request_stop("agent")
        return self.now


def _recorder(path: Path, clock: _Clock, **kwargs) -> PageRecorder:
    recorder = PageRecorder(path, clock=clock, tick=0.001, **{"size_limit": 10_000_000, **kwargs})
    clock.recorder = recorder
    return recorder


@needs_encoder
def test_a_recording_runs_until_it_is_stopped_with_a_playable_video(tmp_path):
    ended: list[tuple[str, Path | None]] = []
    recorder = _recorder(tmp_path / "rec.mp4", _Clock(0.25, stop_at=2.0),
                         on_end=lambda reason, video: ended.append((reason, video)))
    recorder.offer_frame(_jpeg((200, 30, 30)))
    recorder.start()
    assert recorder.join(10)

    [(reason, video)] = ended
    assert reason == "agent" and video == tmp_path / "rec.mp4" and recorder.parts == [video]
    assert recorder.frames >= 30, "it ran until it was stopped"
    data = video.read_bytes()
    assert data[4:8] == b"ftyp"  # An MP4 a chat can show.
    import av

    with av.open(str(video)) as container:
        stream = container.streams.video[0]
        assert stream.codec_context.name == "h264"
        assert (stream.codec_context.width, stream.codec_context.height) == (320, 200)


@needs_encoder
def test_a_recording_keeps_its_size_whatever_size_its_pictures_come_at(tmp_path):
    """A narrow picture first (the page at a narrow pane's size for a moment) never sets the video's shape."""
    ended: list[tuple[str, Path | None]] = []
    clock = _Clock(0.05, stop_at=1.0)
    recorder = _recorder(tmp_path / "rec.mp4", clock, size=(1920, 1080),
                         on_end=lambda reason, video: ended.append((reason, video)))
    recorder.offer_frame(_jpeg((200, 30, 30), size=(632, 1840)))
    recorder.start()
    while clock.now < 0.5:
        time.sleep(0.001)
    recorder.offer_frame(_jpeg((30, 30, 200), size=(1920, 1080)))
    assert recorder.join(10)

    [(_reason, video)] = ended
    import av

    with av.open(str(video)) as container:
        stream = container.streams.video[0]
        assert (stream.codec_context.width, stream.codec_context.height) == (1920, 1080)
        last = list(container.decode(video=0))[-1].to_image()
    assert last.getpixel((10, 540))[2] > 150, "the full-size picture fills the frame, edge to edge"


def test_a_recording_keeps_where_its_pointer_went_for_another_shape(tmp_path):
    clock = _Clock(0.0)
    recorder = PageRecorder(tmp_path / "rec.mp4", size_limit=10_000_000, on_end=lambda *_: None, clock=clock)
    recorder.started_at = 1.0
    clock.now = 3.5
    recorder.pointer(0.25, 0.75, click=True)
    clock.now = 4.0
    recorder.pointer(1.4, -2)

    assert recorder.trail == [(2.5, 0.25, 0.75), (3.0, 1.0, 0.0)], "seconds into it, and on the page"


def test_a_recording_logs_what_was_done_and_where_for_the_videos_camera(tmp_path):
    """5.3.2: a video's camera follows what Row-Bot did, so each action is kept with the control's box."""
    clock = _Clock(0.0)
    recorder = PageRecorder(tmp_path / "rec.mp4", size_limit=10_000_000, on_end=lambda *_: None, clock=clock)
    recorder.started_at = 1.0
    clock.now = 3.0
    recorder.act("type", (0.8, 0.1, 0.5, 0.05), 'textbox "Email"')
    clock.now = 5.5
    recorder.act_done()
    recorder.act("open", note="example.com")

    assert recorder.actions == [[2.0, 4.5, "type", 0.8, 0.1, 0.2, 0.05, 'textbox "Email"'],
                                [4.5, 4.5, "open", 0.0, 0.0, 1.0, 1.0, "example.com"]], \
        "from when to when, the box kept on the page, and the whole page for a page opened"
    with pytest.raises(ValueError):
        recorder.act("wave")


@needs_encoder
def test_a_long_recording_carries_on_in_parts_before_a_video_outgrows_the_chat(tmp_path):
    """V8: past a part's size the recording goes on in a new file, each a whole video, none a frame short."""
    import av

    ended: list[tuple[str, Path | None]] = []
    recorder = _recorder(tmp_path / "rec.mp4", _Clock(0.05, stop_at=2.0), size_limit=2_000,
                         on_end=lambda reason, video: ended.append((reason, video)))
    recorder.offer_frame(_jpeg((30, 200, 30)))
    recorder.start()
    assert recorder.join(20)

    [(reason, video)] = ended
    assert reason == "agent" and video == tmp_path / "rec.mp4"
    assert len(recorder.parts) >= 2 and recorder.parts[1] == tmp_path / "rec-2.mp4"
    decoded = 0
    for part in recorder.parts:
        with av.open(str(part)) as container:
            frames = list(container.decode(video=0))
        assert frames and frames[0].pts == 0, "each part plays from its own start"
        decoded += len(frames)
    assert decoded == recorder.frames, "every frame is in one part or the next"


class _Changing(_Clock):
    """A clock whose page shows a new picture every time it's read (a page that keeps changing), or one of
    ``cycle`` pictures in turn (a caret blinking)."""

    def __init__(self, step: float, pictures: list[bytes], cycle: int = 0) -> None:
        super().__init__(step)
        self.pictures, self.cycle, self.read, self.offering = pictures, cycle or len(pictures), 0, False

    def __call__(self) -> float:
        now = super().__call__()
        if self.recorder is not None and not self.offering:
            self.offering = True  # A new picture reads the clock too.
            self.recorder.offer_frame(self.pictures[self.read % self.cycle])
            self.offering = False
            self.read += 1
        return now


def _pictures(count: int) -> list[bytes]:
    return [_jpeg((10 + 6 * number, 40, 200 - 4 * number)) for number in range(count)]


@needs_encoder
def test_a_recording_stops_and_is_saved_once_its_page_hasnt_changed_for_its_idle_time(tmp_path):
    """5.6: a recording ran on an idle page for 20 hours. Its page showed the same picture from the start."""
    ended: list[tuple[str, Path | None]] = []
    clock = _Clock(0.05)
    recorder = _recorder(tmp_path / "rec.mp4", clock, idle_seconds=2.0, max_seconds=60.0,
                         on_end=lambda reason, video: ended.append((reason, video)))
    recorder.offer_frame(_jpeg((200, 30, 30)))
    recorder.start()
    assert recorder.join(20)

    assert ended == [("idle", tmp_path / "rec.mp4")], "stopped, with its video kept"
    assert 1.9 <= clock.now <= 3.0, "after its idle time, not at its limit"


@needs_encoder
def test_a_blinking_caret_isnt_a_change_but_a_page_that_keeps_changing_records_to_its_limit(tmp_path):
    ended: list[str] = []
    blinking = _Changing(0.05, _pictures(2))
    recorder = _recorder(tmp_path / "blink.mp4", blinking, idle_seconds=2.0, max_seconds=60.0,
                         on_end=lambda reason, _video: ended.append(reason))
    recorder.start()
    assert recorder.join(20)
    assert ended == ["idle"], "two pictures in turn are the same page"

    changing = _Changing(0.05, _pictures(200))
    recorder = _recorder(tmp_path / "rec.mp4", changing, idle_seconds=2.0, max_seconds=6.0,
                         on_end=lambda reason, _video: ended.append(reason))
    recorder.start()
    assert recorder.join(20)
    assert ended[1] == "limit" and changing.now >= 6.0, "never idle while it changes: it stops at its limit"


def test_what_is_done_on_the_page_keeps_a_recording_going_as_its_pictures_do(tmp_path):
    clock = _Clock(0.0)
    recorder = PageRecorder(tmp_path / "rec.mp4", size_limit=10_000_000, on_end=lambda *_: None, clock=clock,
                            idle_seconds=600, max_seconds=3600)
    recorder.started_at = recorder.changed_at = 1.0  # As start() sets them.
    picture = _jpeg((200, 30, 30))

    clock.now = 400.0
    recorder.offer_frame(picture)
    assert recorder.due_stop() == "", "a new picture is a change"
    clock.now = 900.0
    recorder.offer_frame(picture)
    assert recorder.due_stop() == "", "the same picture again isn't, but 10 minutes haven't passed since"
    clock.now = 1000.0
    assert recorder.due_stop() == "idle"
    recorder.act("click", (0.1, 0.1, 0.1, 0.1), "Save")
    assert recorder.due_stop() == "", "a click on the page is something happening"
    clock.now = 1500.0
    recorder.pointer(0.5, 0.5)
    recorder.beat("work")
    clock.now = 2050.0
    assert recorder.due_stop() == ""
    clock.now = 3601.0
    assert recorder.due_stop() == "limit", "an hour at most, however busy"
    assert PageRecorder(tmp_path / "x.mp4", size_limit=1, on_end=lambda *_: None, clock=clock).due_stop() == "", \
        "a recording without either limit never stops by itself"


@needs_encoder
def test_a_recording_stops_when_the_disk_has_no_room_for_another_part(tmp_path, monkeypatch):
    from row_bot.browser import recording

    monkeypatch.setattr(recording.shutil, "disk_usage", lambda _path: SimpleNamespace(free=3_000))
    ended: list[tuple[str, Path | None]] = []
    recorder = _recorder(tmp_path / "rec.mp4", _Clock(0.05), size_limit=2_000,
                         on_end=lambda reason, video: ended.append((reason, video)))
    recorder.offer_frame(_jpeg((30, 200, 30)))
    recorder.start()
    assert recorder.join(20)

    assert ended == [("disk", tmp_path / "rec.mp4")] and recorder.parts == [tmp_path / "rec.mp4"]


@needs_encoder
def test_a_hidden_page_is_recorded_as_a_blank_frame(tmp_path):
    import av

    ended: list[Path | None] = []
    recorder = _recorder(tmp_path / "rec.mp4", _Clock(0.25, stop_at=1.0),
                         on_end=lambda _reason, video: ended.append(video))
    recorder.offer_frame(_jpeg((250, 250, 250)))
    recorder.shielded = True  # A password field is on the page.
    recorder.start()
    assert recorder.join(10)

    with av.open(str(ended[0])) as container:
        frame = next(container.decode(video=0)).to_image()
    red, green, blue = frame.resize((1, 1)).getpixel((0, 0))
    assert max(red, green, blue) < 80  # Dark "hidden" frame, not the white page.


@needs_encoder
def test_stopping_before_any_picture_saves_nothing(tmp_path):
    ended: list[tuple[str, Path | None]] = []
    recorder = PageRecorder(tmp_path / "rec.mp4", size_limit=10_000_000,
                            on_end=lambda reason, video: ended.append((reason, video)))
    recorder.start()
    recorder.request_stop("you")
    assert recorder.join(10)

    assert ended == [("you", None)]
    assert not (tmp_path / "rec.mp4").exists()


# ── The drawn pointer, paced steps and beats (5.3.1 B4) ─────────────────────


def test_the_drawn_pointer_eases_to_each_target_and_rings_where_it_clicks():
    from row_bot.browser.recording import MOVE_SECONDS, RING_SECONDS, draw_pointer, pointer_at

    events = [(1.0, 0.2, 0.2, False, 0.2, 0.2), (2.0, 0.8, 0.6, True, 0.2, 0.2)]
    assert pointer_at(events, 0.5) is None, "no pointer before the first step points"
    assert pointer_at(events, 1.5) == (0.2, 0.2, 0.0)
    halfway = pointer_at(events, 2.0 + MOVE_SECONDS / 2)
    assert halfway[:2] == (0.5, 0.4) and 0 < halfway[2] < 1, "half way there, eased, with its ring growing"
    assert pointer_at(events, 2.0 + MOVE_SECONDS)[:2] == (0.8, 0.6)
    assert pointer_at(events, 2.0 + RING_SECONDS + 0.01)[2] == 0.0, "the ring is gone"

    from PIL import Image

    picture = Image.new("RGB", (400, 300), (200, 30, 30))
    draw_pointer(picture, 0.5, 0.5)
    assert picture.getpixel((202, 154)) == (255, 255, 255), "a white arrow at the point"
    assert picture.getpixel((380, 20)) == (200, 30, 30), "nothing elsewhere"

    tall = Image.new("RGB", (632, 1920), (200, 30, 30))
    draw_pointer(tall, 0.5, 0.5, size=32)
    assert tall.getpixel((322, 976)) == (255, 255, 255), "a white arrow at the point"
    assert tall.getpixel((322, 1000)) == (200, 30, 30), "as tall as asked, not sized from a tall picture's height"


@needs_encoder
@pytest.mark.parametrize("show_pointer", [False, True])
def test_a_recording_draws_the_pointer_only_when_asked_and_keeps_its_beats(tmp_path, show_pointer):
    import av

    ended: list[Path | None] = []
    recorder = _recorder(tmp_path / "rec.mp4", _Clock(0.05, stop_at=1.5), show_pointer=show_pointer,
                         on_end=lambda _reason, video: ended.append(video))
    recorder.offer_frame(_jpeg((200, 30, 30), size=(400, 300)))
    recorder.start()
    recorder.pointer(0.5, 0.5)
    recorder.beat("work", "Waiting for the build")
    with pytest.raises(ValueError):
        recorder.beat("slow")
    assert recorder.join(10)

    with av.open(str(ended[0])) as container:
        last = list(container.decode(video=0))[-1].to_image()
    if show_pointer:
        assert min(last.getpixel((204, 156))) > 200, "the pointer is drawn into the video"
    else:
        assert last.getpixel((204, 156))[0] > 150 and last.getpixel((204, 156))[1] < 90, "no pointer: the page"
    assert recorder.trail, "where it pointed is kept either way, for a video's camera"
    [(at, kind, note, _line)] = recorder.beats
    assert kind == "work" and note == "Waiting for the build" and at >= 0


def test_beats_are_marked_while_recording_and_kept_with_the_saved_recording(browser, monkeypatch):
    class _Pointed(_Capture):
        def __init__(self, on_end):
            super().__init__(on_end)
            self.beats: list[tuple[float, str, str]] = []
            self.actions = [[3.0, 4.0, "click", 0.1, 0.2, 0.3, 0.1, "Save"]]

        def pointer(self, x, y, *, click=False):
            pass

        def beat(self, kind, note="", line=""):
            self.beats.append((12.0, kind, note, line))
            return 12.0

    session = browser_tool._session_manager.get_session("conversation-a")
    monkeypatch.setattr(session, "start_recording", lambda path, *, size_limit, on_end, show_pointer=False,
                        thread_id="default", **_limits: browser.captures.append(_Pointed(on_end)) or browser.captures[-1])
    assert "isn't being recorded" in _record("beat", beat="work")
    _record("start")
    assert _record("beat", beat="work", note="Waiting for the build") == "Marked work at 0:12: sped up in the video."
    assert _record("beat", beat="live", note="Orders", line="Here are this morning's orders, newest first.") == (
        "Marked live at 0:12: shown as it happens. Its line takes about 3 s to say: stay on this step about that long.")
    record = recordings.active_for("conversation-a", "browser")
    video = Path(recordings.working_path(record))
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64)
    from row_bot.application import attachments

    monkeypatch.setattr(attachments, "register_attachment", lambda conversation, name, data, **_lineage: {
        "attachment_ref": f"{conversation}:rec", "mime_type": "video/mp4"})
    recordings.finished(record, "agent", video)
    assert record.beats == [[12.0, "work", "Waiting for the build", ""],
                            [12.0, "live", "Orders", "Here are this morning's orders, newest first."]]
    assert record.actions == [[3.0, 4.0, "click", 0.1, 0.2, 0.3, 0.1, "Save"]]
    assert recordings._load(recordings._record_path(record)).actions == record.actions, "kept with the recording"
    assert "Beats: 0:12 work (Waiting for the build)" in recordings.summary(record)
    assert recordings._load(recordings._record_path(record)).beats == record.beats


def test_a_recording_in_parts_saves_each_part_and_only_then_do_its_working_files_go(browser, monkeypatch):
    """V8: each part is a file of the chat, in order; the capture's own files are removed then, and kept after a crash."""
    from row_bot.application import attachments

    saved: list[tuple[str, str, bytes]] = []
    monkeypatch.setattr(attachments, "register_attachment", lambda conversation, name, data, **lineage: saved.append(
        (name, lineage["output_id"], data)) or {"attachment_ref": f"{conversation}:{len(saved)}",
                                                "mime_type": "video/mp4"})
    _record("start")
    record = recordings.active_for("conversation-a", "browser")
    first = Path(recordings.working_path(record))
    parts = [first, first.with_name(f"{first.stem}-2.mp4"), first.with_name(f"{first.stem}-3.mp4")]
    for number, part in enumerate(parts, start=1):
        part.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * (100 * number))
    record.capture.parts = parts

    recordings.finished(record, "agent", first)

    assert [(name, output) for name, output, _data in saved] == [
        ("generated-recording.mp4", record.recording_id),
        ("generated-recording-part-2.mp4", f"{record.recording_id}-2"),
        ("generated-recording-part-3.mp4", f"{record.recording_id}-3")]
    assert (record.status, record.media_ref, record.later_parts) == (
        "saved", "conversation-a:1", ["conversation-a:2", "conversation-a:3"])
    assert record.size_bytes == sum(len(data) for _name, _output, data in saved)
    told = recordings.summary(record)
    assert "in 3 parts" in told
    assert told.endswith(" Part 2: conversation-a:2. Part 3: conversation-a:3. The video tool joins the parts into "
                         f"one video (inputs: {record.recording_id})."), "every part named, and how to join them"
    record.stopped_by = "idle"
    assert recordings.summary(record).startswith(
        f"Recording {record.recording_id}: stopped after 10 minutes with no change on the page. Saved ")
    record.stopped_by, record.max_seconds = "limit", 3600
    assert recordings.summary(record).startswith(
        f"Recording {record.recording_id}: stopped at its 60-minute limit. Saved ")
    record.stopped_by = "disk"
    assert recordings.summary(record).startswith(
        f"Recording {record.recording_id}: stopped early because the disk was full. Saved "), \
        "the model can say what it has, never a whole recording"
    assert recordings.view(record)["later_parts"] == ["conversation-a:2", "conversation-a:3"]
    assert recordings._load(recordings._record_path(record)).later_parts == record.later_parts
    assert not any(part.exists() for part in parts), "the capture's own files go"

    # Row-Bot closed while a long recording ran: at the next start its parts are still there (5.6).
    left = recordings.Recording(recording_id="rec-0badc0de", conversation_id="conversation-a", kind="browser",
                                started_at=1.0, max_seconds=0)
    leftovers = [Path(recordings.working_path(left)), Path(recordings.working_path(left)).with_name("rec-0badc0de-2.mp4")]
    for leftover in leftovers:
        leftover.write_bytes(b"part")
    recordings._save(left)
    assert recordings.sweep_leftovers() == 1
    assert recordings.kept_videos(recordings.get("rec-0badc0de")) == leftovers
    assert first.parent.exists(), "only that recording's files"


def test_while_recording_clicks_and_typing_go_at_a_viewers_pace_with_the_pointer(browser, monkeypatch):
    import asyncio

    pointed: list[tuple[float, float, bool]] = []
    typed: list[tuple[str, str]] = []

    acted: list[tuple] = []

    class _Capture2:
        def pointer(self, x, y, *, click=False):
            pointed.append((round(x, 2), round(y, 2), click))

        def act(self, kind, box=None, note=""):
            acted.append((kind, tuple(round(value, 2) for value in box), note))

        def act_done(self):
            acted.append(("done",))

    class _Locator:
        async def bounding_box(self, timeout=None):
            return {"x": 100, "y": 50, "width": 40, "height": 20}

        async def click(self, **_kw):
            typed.append(("click", ""))

        async def fill(self, text, timeout=None):
            typed.append(("fill", text))

        async def press_sequentially(self, text, delay=0, timeout=None):
            typed.append(("keys", text))

    class _Mouse:
        async def move(self, x, y, steps=1):
            typed.append(("move", f"{x},{y}"))

    tab = SimpleNamespace(page=SimpleNamespace(url="", mouse=_Mouse(), evaluate=lambda _js: _async((400, 200))))
    session = browser_tool._session_manager.get_session("conversation-a")
    monkeypatch.setattr(session, "inspect", lambda _thread, _ref: {"name": "Email", "role": "textbox"})
    monkeypatch.setattr(session, "locate", lambda _tab, _ref: _async(_Locator()))
    monkeypatch.setattr(browser_tool, "_run", lambda _session, _thread, _label, step, **_kw: asyncio.run(step(tab)))
    monkeypatch.setattr(browser_tool, "_recording", lambda _thread: _Capture2())
    monkeypatch.setattr("row_bot.browser.recording.MOVE_SECONDS", 0)

    assert browser_tool.browser_click("e1") == 'Clicked textbox "Email".'
    assert pointed == [(0.3, 0.3, False), (0.3, 0.3, True)], "to the middle of the control, then a click ring"
    typed.clear()
    browser_tool.browser_type("e1", "ada@example.com")
    assert [kind for kind, _ in typed] == ["move", "fill", "keys"] and typed[-1][1] == "ada@example.com"
    assert acted == [("click", (0.25, 0.25, 0.1, 0.1), 'textbox "Email"'), ("done",),
                     ("type", (0.25, 0.25, 0.1, 0.1), 'textbox "Email"'), ("done",)], \
        "each action logged on the control's box, never the words typed"


def test_a_click_that_opens_a_page_ends_its_ring_there(browser, monkeypatch):
    """A4: after "Learn more" opened its page, the ring stayed at the old spot over the new page for ~0.5 s. The
    click logs the page it opened, which the video's marks end at, as they do at a page Row-Bot opens."""
    import asyncio

    from row_bot.video_screen import marks

    acted: list[list] = []
    clock = iter([2.0, 2.4])  # the click, then the page it opened

    class _Capture:
        def pointer(self, x, y, *, click=False):
            return None

        def act(self, kind, box=None, note=""):
            at = next(clock)
            acted.append([at, at, kind, *(box or (0.0, 0.0, 1.0, 1.0)), note])

        def act_done(self):
            acted[-1][1] = 2.3

    class _Mouse:
        async def move(self, x, y, steps=1):
            return None

    page = SimpleNamespace(mouse=_Mouse(), evaluate=lambda _js: _async((400, 200)), url="https://example.com/")

    class _Locator:
        async def bounding_box(self, timeout=None):
            return {"x": 100, "y": 50, "width": 40, "height": 20}

        async def click(self, **_kw):
            page.url = "https://example.com/more"

    session = browser_tool._session_manager.get_session("conversation-a")
    monkeypatch.setattr(session, "inspect", lambda _thread, _ref: {"name": "Learn more", "role": "link"})
    monkeypatch.setattr(session, "locate", lambda _tab, _ref: _async(_Locator()))
    monkeypatch.setattr(browser_tool, "_run",
                        lambda _session, _thread, _label, step, **_kw: asyncio.run(step(SimpleNamespace(page=page))))
    monkeypatch.setattr(browser_tool, "_recording", lambda _thread: _Capture())
    monkeypatch.setattr("row_bot.browser.recording.MOVE_SECONDS", 0)

    browser_tool.browser_click("e1")

    assert [action[2] for action in acted] == ["click", "open"] and acted[1][-1] == "https://example.com/more"
    shown = marks(acted, 0.0, 6.0, camera="spotlight")
    assert shown and all(mark[1] <= 2.4 for mark in shown), "no ring once the new page is there"


async def _async(value):
    return value


def test_on_a_touch_screen_a_tap_shows_where_it_lands_and_fades_with_no_pointer_between_taps():
    """5.3.2: a phone demo showed a desktop arrow gliding over the screen."""
    from PIL import Image

    events = [(1.0, 0.5, 0.6, False, 0.1, 0.1), (1.45, 0.5, 0.6, True, 0.5, 0.6)]
    assert touch_at(events, 0.5) is None, "nothing before the first touch"
    assert touch_at(events, 1.1)[:3] == (0.5, 0.6, 0.0), "it lands where the control is, without travelling there"
    x, y, ring, strength = touch_at(events, 1.7)
    assert 0 < ring < 1 and strength == 1.0, "the tap rings"
    assert touch_at(events, 3.0) is None, "and then it's gone"
    image = Image.new("RGB", (390, 844), (0, 0, 0))
    draw_touch(image, 0.5, 0.6, 0.5, 1.0, size=24)
    assert image.getpixel((195, 506))[0] > 100, "a soft round mark where it lands"


@pytest.mark.parametrize(("stopped_by", "status", "problem"), [
    ("turn_ended", "saved", ""), ("idle", "saved", ""), ("you", "failed", "deleted"), ("limit", "failed", "too_large")])
def test_a_record_says_only_what_5_5_can_read_and_still_all_of_it_here(tmp_path, monkeypatch, stopped_by, status, problem):
    """5.5 answers a chat's whole list of recordings with an error when one record says a word it doesn't know."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    record = recordings.Recording(recording_id="rec-0123abcd", conversation_id="chat", kind="browser", started_at=5.0,
                                  max_seconds=0, status=status, stopped_by=stopped_by, problem=problem)
    recordings._save(record)

    [path] = (tmp_path / "data").rglob("rec-0123abcd.json")
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["stopped_by"] in {"", "you", "agent", "limit", "size", "disk", "conversation", "quit", "closed", "error"}
    assert saved["problem"] in {"", "not_saved", "too_large", "nothing_recorded"}
    read = recordings._load(path)
    assert (read.stopped_by, read.status, read.problem) == (stopped_by, status, problem)
