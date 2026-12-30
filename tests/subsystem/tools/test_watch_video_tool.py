"""watch_video (5.6 W2): the frames go to the chat model right after the result when Vision follows a chat model
that sees images, or the Vision model looks and answers in words; each call keeps its own frames. ffmpeg, the
speech model and the Vision model are faked."""

from __future__ import annotations

import io
import re
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from row_bot import sound, video_check, video_watch
from row_bot.browser import model_view
from row_bot.media_sources import Media
from row_bot.tools import watch_video_tool
from row_bot.video_check import Measures
from row_bot.video_editing import EditError, VideoInfo

pytestmark = pytest.mark.subsystem


def _jpeg() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (16, 9), "navy").save(out, "JPEG")
    return out.getvalue()


FRAME = _jpeg()


class FakeVision:
    def __init__(self, model: str = "", cannot: str = "") -> None:
        self.model, self.cannot, self.looked, self.watch_route = model, cannot, [], "frames"

    def cannot_see(self, chat_model=None) -> str:
        return self.cannot

    def analyze_many(self, images, question, *, chat_model=None) -> str:
        self.looked.append(([caption for _picture, caption in images], question))
        return "A hand presses the blue button at 0:13."


@pytest.fixture
def watching(tmp_path, monkeypatch):
    """A 2:14 video with sound in the workspace; ffmpeg writes numbered frames; the speech model hears two lines."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video")
    state = {"vision": FakeVision(), "sees": True, "info": VideoInfo(134.0, 1920, 1080, 30.0, True), "reads": 0,
             "asked": [], "measures": Measures(None, None), "measured": []}

    def measure(_ffmpeg, _path, _folder, *, info, seek, timeout):
        state["measured"].append(seek)
        if isinstance(state["measures"], Exception):
            raise state["measures"]
        return info, state["measures"]

    def run(_ffmpeg, args, _folder):
        state["reads"] += 1
        pattern = args[-1].removeprefix("file:")
        for index in range(1, len(re.findall(r"gte\(t,", args[args.index("-vf") + 1])) + 1):
            Path(pattern % index).write_bytes(FRAME)

    said = [(12.4, 12.7, "Now"), (12.8, 13.6, "press it."), (17.0, 17.9, "It opens.")]

    def transcribe(_path, start=0.0, end=None):
        words = tuple(word for word in said if start <= word[0] < end)
        return ([sound.Segment(words[0][0], words[-1][1], "", words)] if words else []), "en"

    def consent(tool, purpose="Transcribing"):
        state["asked"].append(tool)
        state["purpose"] = purpose
        return state.get("refuse", ""), ""

    monkeypatch.setattr("row_bot.media_sources.resolve",
                        lambda value, conversation, **_: [Media(label="clip.mp4", kind="video", path=clip)]
                        if value == "clip.mp4" else [])
    monkeypatch.setattr("row_bot.ffmpeg_runtime.ensure", lambda *_a, **_k: (object(), ""))
    monkeypatch.setattr("row_bot.video_edits.probe_video", lambda *_a: state["info"])
    monkeypatch.setattr("row_bot.video_edits.measure_file", measure)
    monkeypatch.setattr(video_check, "_MEASURED", {})
    monkeypatch.setattr(video_watch, "_run", run)
    monkeypatch.setattr(sound, "can_transcribe", lambda: True)
    monkeypatch.setattr(sound, "transcribe", transcribe)
    monkeypatch.setattr(sound, "_spelt_back", lambda: {})
    monkeypatch.setattr("row_bot.tools.sound_tool.speech_model_consent", consent)
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: state["vision"])
    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: state["sees"])
    monkeypatch.setattr(watch_video_tool, "_chat_window", lambda: 32_768)
    monkeypatch.setattr(watch_video_tool, "_SPEECH_DECLINED", set())
    state["chat"] = "chat-1"
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: state["chat"])
    state["installed"] = False
    monkeypatch.setattr("row_bot.voice.get_voice_service",
                        lambda: type("Voice", (), {"whisper_model_available": lambda self: state["installed"]})())
    return state


def test_the_chat_model_gets_the_frames_right_after_the_result_with_whats_said(watching):
    with model_view.collect_frames() as shown:
        said = watch_video_tool.watch_video("clip.mp4", start=12, end=16, fps=1)

    assert said.splitlines() == [
        "Watched clip.mp4 (2:14, 1920×1080, with sound) from 0:12 to 0:16 at 1 fps: 4 frames, shown next; they "
        "aren't kept, so note what you need.",
        "Speech in this stretch (local transcript):",
        "[0:12.4] Now press it.",
        "Row-Bot's frames hear speech only: music, tones and other sounds may be there but aren't heard.",
    ]
    assert [caption for _picture, caption in shown] == ["clip.mp4 at 0:12.5", "clip.mp4 at 0:13.5",
                                                         "clip.mp4 at 0:14.5", "clip.mp4 at 0:15.5"]
    assert watching["vision"].looked == []


def test_a_rate_that_doesnt_fit_is_lowered_and_said(watching):
    with model_view.collect_frames() as shown:
        said = watch_video_tool.watch_video("clip.mp4", start=0, end=60, fps=4)

    assert "at 0.4 fps (asked 4 fps; sent 0.4 fps): 24 frames on 2 contact sheets of up to 12" in said
    assert [caption.split(":")[0] for _picture, caption in shown] == ["Contact sheet", "Contact sheet"]


def test_another_vision_model_looks_and_answers_in_words_with_the_question(watching):
    watching["vision"] = FakeVision(model="openai/gpt-vision")

    with model_view.collect_frames() as shown:
        said = watch_video_tool.watch_video("clip.mp4", start=12, end=14, fps=1, question="What is pressed?")

    assert shown == []
    assert said.endswith("What it saw: A hand presses the blue button at 0:13.")
    (captions, question), = watching["vision"].looked
    assert captions == ["clip.mp4 at 0:12.5", "clip.mp4 at 0:13.5"] and question.startswith("What is pressed?")


def test_a_chat_model_that_cant_see_hands_the_frames_to_the_vision_model(watching):
    watching["sees"] = False

    said = watch_video_tool.watch_video("clip.mp4", start=12, end=14, fps=1)

    assert "looked at by the Vision model" in said and watching["vision"].looked


def test_when_no_model_can_see_it_says_so_and_decodes_nothing(watching):
    watching["sees"] = False
    watching["vision"] = FakeVision(cannot="The chat model can't see images.")

    said = watch_video_tool.watch_video("clip.mp4")

    assert said == "Couldn't watch the video: The chat model can't see images."
    assert watching["reads"] == 0


def test_with_vision_switched_off_nothing_is_watched(watching):
    watching["vision"] = FakeVision(cannot="Vision is disabled. Enable it in Settings › Models.")

    with model_view.collect_frames() as shown:
        said = watch_video_tool.watch_video("clip.mp4")

    assert said == "Couldn't watch the video: Vision is disabled. Enable it in Settings › Models."
    assert shown == [] and watching["reads"] == 0


def test_frames_with_no_chat_call_to_go_with_say_nothing_was_seen(watching):
    said = watch_video_tool.watch_video("clip.mp4", start=12, end=14, fps=1)

    assert said.endswith("The frames can't be shown here; nothing was seen.")


def test_a_silent_video_says_so_and_never_asks_for_the_speech_model(watching):
    watching["info"] = VideoInfo(30.0, 640, 360, 25.0, False)

    with model_view.collect_frames():
        said = watch_video_tool.watch_video("clip.mp4")

    assert "(0:30, 640×360, no sound)" in said and said.endswith("The video has no sound.")
    assert watching["asked"] == []


def test_without_the_speech_model_the_speech_isnt_transcribed(watching):
    watching["refuse"] = "The person didn't allow downloading the speech model; nothing was downloaded."

    with model_view.collect_frames():
        said = watch_video_tool.watch_video("clip.mp4", start=12, end=14)

    assert watching["asked"] == ["watch_video"]
    assert "The speech wasn't transcribed: the Whisper speech model isn't on this computer" in said
    # A tone or music may still be there: the result never reads as a silent video.
    assert said.endswith("music, tones and other sounds may be there but aren't heard.")
    assert "no sound" not in said and "silent" not in said


def test_a_no_to_the_speech_model_holds_for_the_chat_until_it_is_installed(watching):
    """An overview and then closer looks ask once; another chat asks for itself; installed in Settings, it hears."""
    watching["refuse"] = "The person didn't allow downloading the speech model; nothing was downloaded."
    with model_view.collect_frames():
        first = watch_video_tool.watch_video("clip.mp4")
        closer = watch_video_tool.watch_video("clip.mp4", start=12, end=14)
    assert watching["asked"] == ["watch_video"]
    assert "The speech wasn't transcribed" in first and "The speech wasn't transcribed" in closer

    watching["chat"] = "chat-2"
    with model_view.collect_frames():
        watch_video_tool.watch_video("clip.mp4", start=12, end=14)
    assert watching["asked"] == ["watch_video", "watch_video"]

    watching["chat"], watching["installed"], watching["refuse"] = "chat-1", True, ""
    with model_view.collect_frames():
        heard = watch_video_tool.watch_video("clip.mp4", start=12, end=14)
    assert "[0:12.4] Now press it." in heard


def test_a_chat_on_block_is_asked_again_once_its_level_allows(watching):
    watching["refuse"] = "BLOCKED: transcribing needs the speech model"
    with model_view.collect_frames():
        watch_video_tool.watch_video("clip.mp4", start=12, end=14)
        watching["refuse"] = ""
        heard = watch_video_tool.watch_video("clip.mp4", start=12, end=14)
    assert watching["asked"] == ["watch_video", "watch_video"] and "[0:12.4] Now press it." in heard


def test_the_speech_models_card_leads_with_plain_words_and_keeps_the_model_in_the_details(monkeypatch):
    from row_bot.tools import sound_tool

    cards = []
    monkeypatch.setattr("row_bot.voice.get_voice_service", lambda: type("Voice", (), {
        "whisper_model_available": lambda self: False, "whisper_size": "small"})())
    monkeypatch.setattr("row_bot.tools.approval_gate.approval_check",
                        lambda payload, **_: (cards.append(payload) or "No.", ""))

    sound_tool.speech_model_consent("watch_video", "To hear what's said in videos")
    sound_tool.speech_model_consent("transcribe")

    assert [card["question"] for card in cards] == [
        "To hear what's said in videos, Row-Bot needs a one-time 486 MB speech download.",
        "To transcribe this, Row-Bot needs a one-time 486 MB speech download."]
    assert all("Whisper small" in card["description"] and "Whisper" not in card["question"] for card in cards)


def test_a_video_that_isnt_there_is_said_plainly(watching):
    assert watch_video_tool.watch_video("missing.mp4") == "No video is named 'missing.mp4'."


# ── The frames reach the model with their own result ─────────────────────────


def _results(*calls: str) -> list:
    asked = AIMessage(content="", tool_calls=[{"name": "watch_video", "args": {}, "id": call} for call in calls])
    return [HumanMessage(content="What happens?"), asked,
            *(ToolMessage(content=f"Watched {call}", tool_call_id=call) for call in calls)]


def _captions(message) -> list[str]:
    return [part["text"] for part in message.content if part["type"] == "text"]


def test_calls_made_side_by_side_each_keep_their_frames(monkeypatch):
    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: True)
    model_view.keep_frames("chat-w2", "a", [(b"\xff\xd8a", "a.mp4 at 0:01.0")])
    model_view.keep_frames("chat-w2", "b", [(b"\xff\xd8b", "b.mp4 at 0:02.0"), (b"\xff\xd8c", "b.mp4 at 0:03.0")])

    *sent, frames = model_view.with_page_picture(_results("a", "b"), "chat-w2")

    assert frames.additional_kwargs == {"ephemeral": True}
    assert _captions(frames) == ["a.mp4 at 0:01.0", "b.mp4 at 0:02.0", "b.mp4 at 0:03.0"]
    assert sum(part["type"] == "image_url" for part in frames.content) == 3
    model_view.forget("chat-w2")


def test_frames_go_once_and_a_later_call_drops_them(monkeypatch):
    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: True)
    model_view.keep_frames("chat-w2b", "a", [(b"\xff\xd8a", "a.mp4 at 0:01.0")])
    first = _results("a")
    assert len(model_view.with_page_picture(first, "chat-w2b")) == len(first) + 1
    assert len(model_view.with_page_picture(first, "chat-w2b")) == len(first) + 1  # A retried call sees them again.

    later = [*first, AIMessage(content="", tool_calls=[{"name": "read_file", "args": {}, "id": "c"}]),
             ToolMessage(content="text", tool_call_id="c")]

    assert model_view.with_page_picture(later, "chat-w2b") == later
    assert model_view.with_page_picture(first, "chat-w2b") == first  # Dropped: never sent again.


def test_frames_and_a_page_picture_go_in_one_message(monkeypatch):
    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: True)
    model_view.keep_frames("chat-w2c", "a", [(b"\xff\xd8a", "a.mp4 at 0:01.0")])
    model_view.keep("chat-w2c", b"\xff\xd8page", caption="The window after that action.")

    *_, extra = model_view.with_page_picture(_results("a", "b"), "chat-w2c")

    assert _captions(extra) == ["a.mp4 at 0:01.0", "The window after that action."]
    model_view.forget("chat-w2c")


def test_a_model_that_cant_see_gets_no_frames(monkeypatch):
    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: False)
    model_view.keep_frames("chat-w2d", "a", [(b"\xff\xd8a", "a.mp4 at 0:01.0")])
    messages = _results("a")

    assert model_view.with_page_picture(messages, "chat-w2d") == messages
    model_view.forget("chat-w2d")


def test_the_frames_become_input_images_on_the_chatgpt_plan_and_images_on_ollama(monkeypatch):
    from langchain_ollama import ChatOllama

    from row_bot.providers.transports.codex_responses import _messages_to_responses_input

    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: True)
    model_view.keep_frames("chat-w2e", "a", [(b"\xff\xd8a", "a.mp4 at 0:01.0"), (b"\xff\xd8b", "a.mp4 at 0:02.0")])
    *_, frames = model_view.with_page_picture(_results("a"), "chat-w2e")
    model_view.forget("chat-w2e")

    _instructions, items = _messages_to_responses_input([frames])
    content = next(item for item in items if item.get("role") == "user")["content"]
    assert [part["type"] for part in content] == ["input_text", "input_image", "input_text", "input_image"]
    sent = ChatOllama(model="qwen3.8:27b")._convert_messages_to_ollama_messages([frames])
    assert len(sent[-1]["images"]) == 2


def test_analyze_image_points_a_video_to_watch_video(watching, monkeypatch):
    from row_bot.tools import vision_tool

    monkeypatch.setattr(vision_tool, "_get_vision_service", lambda: watching["vision"])
    monkeypatch.setattr(vision_tool, "_video_frames",
                        lambda media, count, ffmpeg, folder: [(b"\xff\xd8", f"{media.label} at 0:{n}0")
                                                              for n in range(count)])

    said = vision_tool._analyze_image("What happens?", files=["clip.mp4"])

    assert said.endswith("Those were evenly spread stills: use watch_video to look at chosen moments.")


def _measures(*changes: float, seconds: float = 5.0, **found) -> Measures:
    """A read of a smooth video at 30 frames a second whose picture changes suddenly at *changes*."""
    at = {round(change * 30) for change in changes}
    return Measures(loudness=found.pop("loudness", None), peak=None, **found,
                    steps=[(round(index / 30, 4), 0.6 if index in at else 0.04) for index in range(round(seconds * 30))])


def test_a_sudden_change_is_measured_and_said_with_its_time(watching):
    watching["info"], watching["measures"] = VideoInfo(5.0, 1280, 720, 30.0, False), _measures(1.2)

    with model_view.collect_frames():
        said = watch_video_tool.watch_video("clip.mp4", question="Does it play fine?")
        closer = watch_video_tool.watch_video("clip.mp4", start=1, end=1.4, fps=10)

    line = ("Measured on every frame of the file, not only those shown here: at 0:01.2 the picture changes suddenly "
            "between two frames that follow each other. That's a cut, a new page, a flash, or something jumping as if "
            "frames were missing: watch from 0:00.9 to 0:01.5 at 10 fps, then say which.")
    assert line in said.splitlines() and line in closer.splitlines()
    assert watching["measured"] == [None], "a closer look doesn't read the video again"


def test_a_video_without_a_sudden_change_says_so_too(watching):
    watching["info"], watching["measures"] = VideoInfo(5.0, 1280, 720, 30.0, False), _measures()

    with model_view.collect_frames():
        said = watch_video_tool.watch_video("clip.mp4")

    assert said.splitlines()[-1] == (
        "Measured on every frame of the file, not only those shown here: no sudden change measured between frames that "
        "follow each other. A small one, or one in a shaking shot, can be missed.")


def test_black_still_and_quiet_stretches_are_said_and_many_cuts_are_counted(watching):
    watching["info"] = VideoInfo(40.0, 1280, 720, 30.0, True)
    watching["measures"] = _measures(3, 9, 15, 21, seconds=40, loudness=-40.0, black=[(0.0, 0.8), (12.0, 13.5)],
                                     frozen=[(5.0, 4.0), (22.0, 12.0)])

    with model_view.collect_frames():
        said = watch_video_tool.watch_video("clip.mp4")

    assert ("changes suddenly between two frames that follow each other 4 times, the largest at 0:09, 0:15, 0:21; "
            "black 0:12–0:13.5; nothing moves 0:22 for 12 s; sound: too quiet (-40.0 LUFS") in said
    assert "watch the 0.3 seconds on each side of it at 10 fps, then say which." in said


def test_of_a_long_video_only_the_stretch_watched_is_measured_in_the_videos_time(watching):
    watching["info"], watching["measures"] = VideoInfo(3600.0, 1280, 720, 30.0, False), _measures(2.0)

    with model_view.collect_frames():
        assert "Measured" not in watch_video_tool.watch_video("clip.mp4")
        said = watch_video_tool.watch_video("clip.mp4", start=600, end=604)

    assert watching["measured"] == [(599.5, 5.0)]
    assert "Measured on every frame from 9:59.5 to 10:04.5, not only those shown here: at 10:01.5 the picture" in said
    assert "watch from 10:01.2 to 10:01.8 at 10 fps" in said


def test_a_video_that_cant_be_measured_is_still_watched(watching):
    watching["measures"] = EditError("Checking took too long.")

    with model_view.collect_frames() as shown:
        said = watch_video_tool.watch_video("clip.mp4", start=12, end=14, fps=1)
        watch_video_tool.watch_video("clip.mp4", start=12, end=14, fps=2)

    assert shown and "Measured" not in said and "took too long" not in said
    assert watching["measured"] == [None], "it isn't tried again on every closer look"
