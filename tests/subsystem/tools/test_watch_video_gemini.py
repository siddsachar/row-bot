"""watch_video on the Gemini route (5.6 W5): the stretch asked about is cut on this computer and sent inline when
small, else uploaded with the Files API and deleted after the answer on every path; ``processing: static`` carries
the asked rate (and, for a link, the stretch); a public YouTube link goes to Google as a link and nothing is
downloaded. The price Row-Bot suggests is the same estimate, rounded the same way, as the watch's own row.
The genai client, ffmpeg, the speech model and the Vision model are faked: nothing reaches the network."""

from __future__ import annotations

import base64
import io
import json
import re
import shutil
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from google.genai import errors as genai_errors
from google.genai._gaos.errors.genaierror import GenAiError

from row_bot import self_settings, sound, video_watch, video_watch_gemini, video_watch_openai, video_watch_routes
from row_bot.browser import model_view
from row_bot.cancellation import CancellationScope, current_cancellation_scope, use_cancellation_scope
from row_bot.media_sources import Media
from row_bot.tools import approval_gate, watch_video_tool
from row_bot.video_editing import VideoInfo

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

LINK = "https://youtu.be/dQw4w9WgXcQ"
UPLOADED = "files/w5-watch"


def _jpeg() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (16, 9), "navy").save(out, "JPEG")
    return out.getvalue()


FRAME = _jpeg()


class FakeVision:
    def __init__(self) -> None:
        self.model, self.enabled, self.watch_route = "", True, "gemini"

    def cannot_see(self, chat_model=None) -> str:
        return ""

    def analyze_many(self, images, question, *, chat_model=None) -> str:
        return "A hand presses the blue button."


class FakeGenai:
    """The google-genai client's ``files`` and ``interactions`` as Row-Bot uses them; every call kept in order."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.states: list = ["PROCESSING", "ACTIVE"]  # The upload's state, then each ``get``'s.
        self.reply: object = SimpleNamespace(output_text="A hand presses the blue button at 0:13.",
                                             usage=SimpleNamespace(total_input_tokens=10_000, total_output_tokens=1_000,
                                                                   total_thought_tokens=1_000))
        self.delete_fails = False
        self.files = SimpleNamespace(upload=self._upload, get=self._get, delete=self._delete)
        self.interactions = SimpleNamespace(create=self._create)

    def _file(self) -> SimpleNamespace:
        state = self.states.pop(0)
        if isinstance(state, Exception):
            raise state
        return SimpleNamespace(name=UPLOADED, uri=f"https://generativelanguage.googleapis.com/v1beta/{UPLOADED}",
                               mime_type="video/mp4", state=state)

    def _upload(self, *, file, config):
        self.calls.append(("upload", Path(file).read_bytes(), config))
        return self._file()

    def _get(self, *, name):
        self.calls.append(("get", name))
        return self._file()

    def _delete(self, *, name):
        self.calls.append(("delete", name))
        if self.delete_fails:
            raise httpx.ConnectError("offline")

    def _create(self, **request):
        self.calls.append(("create", json.loads(json.dumps(request))))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def created(self) -> dict:
        [request] = [call[1] for call in self.calls if call[0] == "create"]
        return request

    def names(self) -> list[str]:
        return [call[0] for call in self.calls]


@pytest.fixture
def watching(tmp_path, monkeypatch):
    """A 2:14 video with sound; Gemini offered, chosen and its key connected; the chat on Ask."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ROW_BOT_GEMINI_VIDEO", "1")
    monkeypatch.delenv("ROW_BOT_ASTRA_VIDEO", raising=False)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video")
    state = {"vision": FakeVision(), "info": VideoInfo(134.0, 1920, 1080, 30.0, True), "keys": {"google"},
             "mode": "approve", "genai": FakeGenai(), "clip": b"cut-clip" * 4, "ffmpeg": [], "resolved": [],
             "cards": [], "chat": "chat-1"}

    def run(_ffmpeg, args, folder, timeout=None):
        state["ffmpeg"].append(args)
        target = args[-1].removeprefix("file:")
        if target == video_watch_gemini.CLIP:
            (Path(folder) / target).write_bytes(state["clip"])
            return
        if "-vn" in args:  # Astra's sound.
            (Path(folder) / target).write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
            return
        for index in range(1, len(re.findall(r"gte\(t,", args[args.index("-vf") + 1])) + 1):
            Path(target % index).write_bytes(FRAME)

    def resolve(value, conversation, **_):
        state["resolved"].append(value)
        return [Media(label="clip.mp4", kind="video", path=clip)] if value == "clip.mp4" else []

    def card(payload, **_kwargs):
        state["cards"].append(payload)
        return None, ""

    monkeypatch.setattr("row_bot.media_sources.resolve", resolve)
    monkeypatch.setattr("row_bot.ffmpeg_runtime.ensure", lambda *_a, **_k: (object(), ""))
    monkeypatch.setattr("row_bot.ffmpeg_runtime.h264_encoder", lambda _ffmpeg: "libx264")
    monkeypatch.setattr("row_bot.video_edits.probe_video", lambda *_a: state["info"])
    monkeypatch.setattr("row_bot.video_check.watched", lambda *_a: "")  # Measured in test_watch_video_tool.
    monkeypatch.setattr(video_watch, "_run", run)
    monkeypatch.setattr(sound, "can_transcribe", lambda: False)
    monkeypatch.setattr("row_bot.tools.sound_tool.speech_model_consent", lambda *_a, **_k: ("", ""))
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: state["vision"])
    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: True)
    monkeypatch.setattr(watch_video_tool, "_chat_window", lambda: 32_768)
    monkeypatch.setattr(watch_video_tool, "_SPEECH_DECLINED", set())
    monkeypatch.setattr(watch_video_tool, "_OFFERED", set())
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: state["chat"])
    monkeypatch.setattr("row_bot.providers.media.media_api_key",
                        lambda provider: f"{provider}-test-key" if provider in state["keys"] else "")
    monkeypatch.setattr(video_watch_gemini, "_client", lambda: state["genai"])
    monkeypatch.setattr(video_watch_gemini, "POLL_SECONDS", 0.0)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: state["mode"])
    monkeypatch.setattr(approval_gate, "approval_check", card)
    return state


def _watch(*args, **kwargs) -> str:
    with model_view.collect_frames():
        return watch_video_tool.watch_video(*args, **kwargs)


# ── A file: cut here, inline or uploaded by size ──────────────────────────────


def test_a_small_stretch_is_cut_here_and_sent_inline_with_static_processing(watching):
    said = _watch("clip.mp4", start=12, end=20, fps=2, question="What is pressed, and when?")

    [cut] = watching["ffmpeg"]
    assert cut[cut.index("-ss") + 1:cut.index("-ss") + 4] == ["12", "-t", "8"]  # Only the stretch asked about.
    assert cut[-1] == f"file:{video_watch_gemini.CLIP}"
    assert watching["genai"].names() == ["create"]  # Nothing uploaded, so nothing to delete.
    request = watching["genai"].created()
    assert (request["model"], request["store"]) == ("gemini-3.8-flash", False)
    prompt, video = request["input"]
    assert prompt["type"] == "text" and "What is pressed, and when?" in prompt["text"]
    assert "This clip is 0:12 to 0:20 of a 2:14 video, with sound." in prompt["text"]
    assert video == {"type": "video", "mime_type": "video/mp4", "data": base64.b64encode(watching["clip"]).decode(),
                     "resolution": "low", "processing": {"type": "static", "fps": 2}}
    # 10,000 tokens in at $1.50 a million, 2,000 out (thinking included) at $7.50: $0.03.
    assert said.splitlines() == [
        "Gemini watched clip.mp4 (2:14, 1920×1080, with sound): 1 read, about $0.03, sent to Google.",
        "Gemini watched 0:12–0:20 (picture and sound) · about $0.03",
        "What it saw and heard: A hand presses the blue button at 0:13.",
    ]


@pytest.mark.parametrize(("extra", "how"), [(0, "inline"), (1, "upload")])
def test_inline_or_upload_is_chosen_by_the_cut_stretchs_size(watching, monkeypatch, extra, how):
    monkeypatch.setattr(video_watch_gemini, "INLINE_BYTES", len(watching["clip"]) - extra)

    said = _watch("clip.mp4", question="What happens?")

    [cut] = watching["ffmpeg"]
    assert "-ss" in cut and cut[cut.index("-t") + 1] == "134"  # The whole video, re-encoded small.
    video = watching["genai"].created()["input"][1]
    if how == "inline":
        assert watching["genai"].names() == ["create"]
        assert base64.b64decode(video["data"]) == watching["clip"] and "uri" not in video
        assert "upload" not in said
        return
    assert watching["genai"].names() == ["upload", "get", "create", "delete"]
    upload = watching["genai"].calls[0]
    assert upload[1] == watching["clip"] and upload[2]["mime_type"] == "video/mp4"
    assert video == {"type": "video", "mime_type": "video/mp4",
                     "uri": f"https://generativelanguage.googleapis.com/v1beta/{UPLOADED}", "resolution": "low",
                     "processing": {"type": "static"}}
    assert "data" not in video
    assert watching["genai"].calls[-1] == ("delete", UPLOADED)
    assert said.splitlines()[2] == "The upload was deleted from Google after the answer."


def _uploading(watching, monkeypatch) -> None:
    monkeypatch.setattr(video_watch_gemini, "INLINE_BYTES", 1)


@pytest.mark.parametrize("failure", ["answer refused", "unreadable answer", "processing failed", "unreachable",
                                     "too slow"])
def test_the_upload_is_deleted_on_every_error_and_row_bots_frames_watch_instead(watching, monkeypatch, failure):
    _uploading(watching, monkeypatch)
    genai = watching["genai"]
    if failure == "answer refused":
        genai.reply = GenAiError("boom", httpx.Response(500, text="boom"))
        why = "Google refused it (500: boom)"
    elif failure == "unreadable answer":
        genai.reply = ValueError("unexpected shape")
        why = "Google's answer couldn't be read"
    elif failure == "processing failed":
        genai.states = ["PROCESSING", "FAILED"]
        why = "Google couldn't read the video"
    elif failure == "unreachable":
        genai.states = ["PROCESSING", httpx.ConnectError("offline")]
        why = "Google couldn't be reached"
    else:
        genai.states = ["PROCESSING"]
        monkeypatch.setattr(video_watch_gemini, "UPLOAD_SECONDS", 0)
        why = "Google took too long to take the video in; try a shorter stretch"

    said = _watch("clip.mp4", start=12, end=14, fps=1)

    assert genai.calls[0][0] == "upload" and genai.calls[-1] == ("delete", UPLOADED)
    assert genai.names().count("delete") == 1
    assert said.splitlines()[0] == f"Gemini 3.8 Flash couldn't watch it: {why}. Row-Bot's frames were used instead."
    assert said.splitlines()[1].startswith("Watched clip.mp4 (2:14, 1920×1080, with sound) from 0:12 to 0:14")


@pytest.mark.parametrize("deleting", ["quick", "stuck"])
def test_stop_ends_the_watch_and_the_upload_is_still_deleted(watching, monkeypatch, deleting):
    _uploading(watching, monkeypatch)
    monkeypatch.setattr(video_watch_gemini, "STOPPED_DELETE_SECONDS", 5.0 if deleting == "quick" else 0.1)
    genai, scope, seen, answered = watching["genai"], CancellationScope(), [], threading.Event()
    genai.states = ["PROCESSING"]
    monkeypatch.setattr(video_watch_gemini, "POLL_SECONDS", 30)
    upload, delete = genai.files.upload, genai.files.delete

    def upload_then_stop(**request):
        scope.cancel("user")
        return upload(**request)

    def delete_outside_the_run(**request):
        if deleting == "stuck":
            answered.wait(10)
        seen.append(current_cancellation_scope())  # In the stopped run it would not be sent.
        delete(**request)

    genai.files.upload, genai.files.delete = upload_then_stop, delete_outside_the_run

    try:
        with use_cancellation_scope(scope), pytest.raises(InterruptedError):
            _watch("clip.mp4", start=12, end=14)
        assert "create" not in genai.names()
        assert seen == ([None] if deleting == "quick" else [])
    finally:
        answered.set()


def test_a_delete_that_fails_is_said_with_googles_48_hours(watching, monkeypatch):
    _uploading(watching, monkeypatch)
    watching["genai"].delete_fails = True

    answered = _watch("clip.mp4", question="What happens?")

    assert "Row-Bot couldn't delete the upload from Google; Google deletes it within 48 hours." in answered
    watching["genai"].calls.clear()
    watching["genai"].states = ["PROCESSING", "ACTIVE"]
    watching["genai"].reply = genai_errors.ClientError(429, {"error": {"message": "quota", "status": "EXHAUSTED"}})

    failed = _watch("clip.mp4", start=12, end=14)

    assert watching["genai"].calls[-1] == ("delete", UPLOADED)
    assert failed.splitlines()[0] == (
        "Gemini 3.8 Flash couldn't watch it: Google is busy or the key's limit is reached; try again later; Row-Bot "
        "couldn't delete the upload, which Google deletes within 48 hours. Row-Bot's frames were used instead.")


def test_a_key_google_refuses_is_said_without_the_key(watching):
    watching["genai"].reply = genai_errors.ClientError(403, {"error": {"message": "google-test-key is invalid",
                                                                      "status": "PERMISSION_DENIED"}})

    said = _watch("clip.mp4", start=12, end=14)

    assert said.splitlines()[0] == ("Gemini 3.8 Flash couldn't watch it: Google didn't accept the key. Row-Bot's "
                                    "frames were used instead.")
    assert "google-test-key" not in said


# ── A YouTube link: passed as a link, never downloaded ────────────────────────


def test_a_youtube_link_goes_to_gemini_as_a_link_and_nothing_is_downloaded(watching):
    said = watch_video_tool.watch_video(LINK, start=60, end=90, question="What is said about the chorus?")

    assert watching["resolved"] == [] and watching["ffmpeg"] == []  # Nothing fetched, nothing cut.
    assert watching["genai"].names() == ["create"]
    prompt, video = watching["genai"].created()["input"]
    assert video == {"type": "video", "uri": LINK, "resolution": "low",
                     "processing": {"type": "static", "start_offset": "60s", "end_offset": "90s"}}
    assert "Watch it from 1:00 to 1:30." in prompt["text"] and "What is said about the chorus?" in prompt["text"]
    assert said.splitlines() == [
        "Gemini watched the YouTube link: 1 read, about $0.03, sent to Google.",
        "Gemini watched 1:00–1:30 (picture and sound) · about $0.03",
        "What it saw and heard: A hand presses the blue button at 0:13.",
    ]


def test_a_link_google_reports_no_usage_for_costs_at_least_what_is_known_to_be_sent(watching):
    # A link's length isn't known here: without usage only the prompt and a short answer are certain.
    watching["genai"].reply = SimpleNamespace(output_text="A song.", usage=None)

    said = watch_video_tool.watch_video(LINK, question="What is it?")

    # 300 tokens in at $1.50 a million and 200 out at $7.50: $0.00195, so at least $0.001.
    assert said.splitlines()[:2] == ["Gemini watched the YouTube link: 1 read, at least $0.001, sent to Google.",
                                     "Gemini watched all of it (picture and sound) · at least $0.001"]
    watching["genai"].reply = SimpleNamespace(output_text="A song.", usage=SimpleNamespace(
        total_input_tokens=180_000, total_output_tokens=400, total_thought_tokens=0))

    reported = watch_video_tool.watch_video(LINK, question="What is it?")

    # Once Google reports it, the row gives that cost: 180,000 in, 400 out, $0.273.
    assert reported.splitlines()[0] == "Gemini watched the YouTube link: 1 read, about $0.27, sent to Google."


def test_a_link_gemini_cant_watch_is_said_and_nothing_else_watches_it(watching):
    watching["genai"].reply = genai_errors.ClientError(400, {"error": {"message": "private", "status": "BAD"}})

    said = watch_video_tool.watch_video(LINK)

    assert watching["resolved"] == [] and watching["ffmpeg"] == []
    assert said == ("Gemini 3.8 Flash couldn't watch the link: Google couldn't watch that link; only public YouTube "
                    "videos can be watched. A YouTube link isn't downloaded, so it wasn't watched.")


def test_block_or_a_missing_key_sends_no_link_and_says_why(watching):
    watching["mode"] = "block"
    blocked = watch_video_tool.watch_video(LINK)
    watching["mode"], watching["keys"] = "approve", set()
    keyless = watch_video_tool.watch_video(LINK)

    assert watching["genai"].calls == [] and watching["resolved"] == [] and watching["ffmpeg"] == []
    assert blocked == ("This chat is on Block, so nothing was sent to Google. A YouTube link isn't downloaded, so it "
                       "wasn't watched.")
    assert keyless == ("Gemini 3.8 Flash needs your Google key, which isn't connected. A YouTube link isn't "
                       "downloaded, so it wasn't watched.")


def test_with_row_bots_frames_chosen_a_link_suggests_gemini_with_its_price_and_free_tier_terms(watching):
    watching["vision"].watch_route = "frames"

    said = watch_video_tool.watch_video(LINK)

    assert watching["genai"].calls == [] and watching["resolved"] == []
    assert said.splitlines() == [
        "watch_video needs a video file; a YouTube link isn't downloaded.",
        "Gemini 3.8 Flash (your Google key) could watch this link itself: it sends the stretch it watches, picture "
        "and sound, or a YouTube link, to Google, about $0.01 a minute. Free tier: Google may use what you send to "
        "improve its products. To watch it, offer this in one sentence with that "
        "cost; set video_watch_route to gemini only after the person says yes.",
    ]


def test_with_no_google_key_nothing_is_offered(watching):
    watching["keys"], watching["vision"].watch_route = set(), "frames"

    assert video_watch_routes.settings_options()[1]["available"] is False
    assert "video_watch_route" not in watch_video_tool.watch_video(LINK)
    assert "video_watch_route" not in _watch("clip.mp4", start=12, end=14)


# ── The price: the suggestion and the row are the same estimate ───────────────


def _astra_reads_all_of_it(info: VideoInfo):
    """Astra's fake: reads all of the video at 1 fps, 768 wide, with its sound, 240 s at a time; no usage given."""
    def reply(body):
        done = sum(1 for item in body["input"] if item.get("type") == "video_read_call_output")
        start = done * video_watch_openai.MAX_FRAMES_A_READ
        if start >= info.duration:
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "Seen."}]}]}
        end = min(info.duration, start + video_watch_openai.MAX_FRAMES_A_READ)
        return {"output": [{"type": "video_read_call", "call_id": f"c{done}", "execution": "client",
                            "start_seconds": start, "end_seconds": end,
                            "modalities": ["frames", "audio"] if info.has_audio else ["frames"],
                            "frames": {"fps": 1, "size": {"width": 768}}}]}
    return reply


@pytest.mark.parametrize("route", ["astra", "gemini"])
@pytest.mark.parametrize("info", [VideoInfo(20.0, 1920, 1080, 30.0, True), VideoInfo(134.0, 1280, 720, 25.0, True),
                                  VideoInfo(420.0, 1920, 1080, 30.0, False)], ids=["0:20", "2:14", "7:00 silent"])
def test_the_price_suggested_is_the_price_the_watchs_row_shows(watching, monkeypatch, route, info):
    monkeypatch.setenv("ROW_BOT_GEMINI_VIDEO", "1" if route == "gemini" else "0")
    monkeypatch.setenv("ROW_BOT_ASTRA_VIDEO", "1" if route == "astra" else "0")
    watching["keys"], watching["info"] = {"google", "openai"}, info
    watching["genai"].reply = SimpleNamespace(output_text="Seen.", usage=None)  # Estimated, as before the watch.
    monkeypatch.setattr(video_watch_openai, "_post", _astra_reads_all_of_it(info))
    watching["vision"].watch_route = "frames"

    offered = _watch("clip.mp4", start=0, end=4)
    watching["vision"].watch_route = route
    watched = _watch("clip.mp4", question="What happens?")

    suggested = re.search(r", ((?:about|under) \$\d+\.\d\d) to watch all \S+ of it\.", offered).group(1)
    # The activity row's text, read from the result's first line as the client reads it.
    row = re.search(r"^\S+ watched .*?: \d+ reads?, ((?:about|under) \$\d+\.\d\d)", watched, re.M).group(1)
    assert suggested == row


def test_with_both_keys_the_cheaper_route_that_would_help_is_suggested(watching, monkeypatch):
    monkeypatch.setenv("ROW_BOT_ASTRA_VIDEO", "1")
    watching["keys"], watching["vision"].watch_route = {"google", "openai"}, "frames"

    said = _watch("clip.mp4", start=12, end=14)

    assert said.splitlines()[-1].startswith("Gemini 3.8 Flash (your Google key) could hear all of its sound, not "
                                            "only speech: it sends the stretch it watches, picture and sound, or a "
                                            "YouTube link, to Google, about $0.02 to watch all 2:14 of it. Free "
                                            "tier: Google may use what you send")


# ── The setting ───────────────────────────────────────────────────────────────


def test_settings_offers_three_choices_and_a_yes_turns_gemini_on_with_its_terms_and_undo(watching, monkeypatch):
    monkeypatch.setenv("ROW_BOT_ASTRA_VIDEO", "1")
    watching["keys"], watching["vision"].watch_route = {"google", "openai"}, "frames"

    options = video_watch_routes.settings_options()
    answer = self_settings.change("video_watch_route", "gemini")  # The person's yes: the card is approved.

    assert [(option["value"], option["label"], option["available"]) for option in options] == [
        ("frames", "Row-Bot's frames", True), ("astra", "GPT-6.3 Astra", True), ("gemini", "Gemini 3.8 Flash", True)]
    hint = ("Sends the stretch it watches, picture and sound, or a YouTube link, to Google, about $0.01 a minute. "
            "Free tier: Google may use what you send to improve its products.")
    assert options[2]["hint"] == hint
    # The Settings row keeps to what the person must know; Details holds the rest (W8).
    assert options[2]["summary"] == "Free tier: Google may use what you send to improve its products."
    [card] = watching["cards"]
    assert card["change"]["after"] == "Gemini 3.8 Flash (your Google key)"
    assert card["description"].endswith(f"{hint} Each watch shows its cost.")
    assert watching["vision"].watch_route == "gemini"
    undo = self_settings.parse_undo(answer)
    assert self_settings.undo(undo["setting"], undo["value"], undo["now"])[0] == "undone"
    assert watching["vision"].watch_route == "frames"


def test_gemini_is_not_offered_until_its_switch_is_on(watching, monkeypatch):
    monkeypatch.delenv("ROW_BOT_GEMINI_VIDEO")
    watching["vision"].watch_route = "frames"

    assert video_watch_routes.settings_options() == []
    assert "Gemini" not in _watch("clip.mp4", start=12, end=14)
    assert watch_video_tool.watch_video(LINK) == "watch_video needs a video file; a YouTube link isn't downloaded."


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="No ffmpeg on this computer")
def test_real_ffmpeg_cuts_the_stretch_into_a_small_mp4_with_its_sound(tmp_path):
    from row_bot import ffmpeg_runtime
    from row_bot.video_editing import watch_clip_arguments
    from row_bot.video_edits import probe_video

    real = ffmpeg_runtime.find()
    subprocess.run([real.executable, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=1920x1080:rate=25:duration=3", "-f", "lavfi", "-i", "sine=frequency=1000:duration=3",
                    "-pix_fmt", "yuv420p", "-shortest", str(tmp_path / "clip.mp4")], check=True)

    video_watch._run(real, watch_clip_arguments("clip.mp4", 1.0, 1.5, "cut.mp4",
                                                encoder=ffmpeg_runtime.h264_encoder(real), sound=True), tmp_path)

    cut = probe_video(real, "cut.mp4", tmp_path)
    assert (cut.width, cut.height, cut.has_audio) == (1280, 720, True)
    assert cut.duration == pytest.approx(1.5, abs=0.15)
