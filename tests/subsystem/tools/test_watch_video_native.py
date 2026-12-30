"""watch_video on a native route (5.6 W4): GPT-6.3 Astra reads the stretches it asks for, answered on this computer,
over a stateless Responses loop; the result and its activity row carry the approximate cost; Block sends nothing;
no watch asks for approval. While Row-Bot's frames are used, a connected route that would help is suggested once a
chat. The OpenAI transport, ffmpeg, the speech model and the Vision model are faked: nothing reaches the network."""

from __future__ import annotations

import base64
import io
import json
import re
from pathlib import Path

import pytest

from row_bot import sound, video_watch, video_watch_openai, video_watch_routes
from row_bot.browser import model_view
from row_bot.media_sources import Media
from row_bot.tools import approval_gate, watch_video_tool
from row_bot.video_editing import VideoInfo

pytestmark = pytest.mark.subsystem


def _jpeg() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (16, 9), "navy").save(out, "JPEG")
    return out.getvalue()


FRAME = _jpeg()
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt "


class FakeVision:
    def __init__(self) -> None:
        self.model, self.enabled, self.watch_route, self.looked = "", True, "astra", []

    def cannot_see(self, chat_model=None) -> str:
        return ""

    def analyze_many(self, images, question, *, chat_model=None) -> str:
        self.looked.append(question)
        return "A hand presses the blue button."


class FakeOpenAI:
    """Responses in order (a callable gets the request body); every request body kept as sent."""

    def __init__(self, *responses) -> None:
        self.responses, self.bodies = list(responses), []

    def __call__(self, body):
        self.bodies.append(json.loads(json.dumps(body)))
        reply = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(reply, Exception):
            raise reply
        return reply(body) if callable(reply) else reply


def _read(call: str, start: float, end: float, *, fps: float = 1, audio: bool = True, width: int = 768) -> dict:
    return {"type": "video_read_call", "id": f"vrc_{call}", "call_id": call, "execution": "client",
            "status": "completed", "video_id": "video", "start_seconds": start, "end_seconds": end,
            "modalities": ["frames", "audio"] if audio else ["frames"],
            "frames": {"fps": fps, "size": {"width": width, "height": round(width * 9 / 16)}}, "compression": 0.05}


def _answer(text: str, usage: tuple[int, int] | None = (20_000, 300)) -> dict:
    reply = {"output": [{"type": "reasoning", "id": "rs_2", "encrypted_content": "sealed"},
                        {"type": "message", "role": "assistant",
                         "content": [{"type": "output_text", "text": text}]}]}
    if usage:
        reply["usage"] = {"input_tokens": usage[0], "output_tokens": usage[1]}
    return reply


def _asks(*calls: dict, usage: tuple[int, int] | None = (1_000, 50)) -> dict:
    reply = {"output": [{"type": "reasoning", "id": "rs_1", "encrypted_content": "sealed"}, *calls]}
    if usage:
        reply["usage"] = {"input_tokens": usage[0], "output_tokens": usage[1]}
    return reply


@pytest.fixture
def watching(tmp_path, monkeypatch):
    """A 2:14 video with sound; Astra offered, chosen and its key connected; the chat on Ask."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ROW_BOT_ASTRA_VIDEO", "1")
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video")
    state = {"vision": FakeVision(), "info": VideoInfo(134.0, 1920, 1080, 30.0, True), "key": True,
             "mode": "approve", "ffmpeg_works": True, "cards": [], "openai": FakeOpenAI(_answer("Nothing."))}

    def run(_ffmpeg, args, folder):
        if not state["ffmpeg_works"]:
            return
        target = args[-1].removeprefix("file:")
        if "-vn" in args:
            (Path(folder) / target).write_bytes(WAV)
            return
        for index in range(1, len(re.findall(r"gte\(t,", args[args.index("-vf") + 1])) + 1):
            Path(target % index).write_bytes(FRAME)

    def card(payload, **_kwargs):
        state["cards"].append(payload)
        return None, ""

    monkeypatch.setattr("row_bot.media_sources.resolve",
                        lambda value, conversation, **_: [Media(label="clip.mp4", kind="video", path=clip)]
                        if value == "clip.mp4" else [])
    monkeypatch.setattr("row_bot.ffmpeg_runtime.ensure", lambda *_a, **_k: (object(), ""))
    monkeypatch.setattr("row_bot.video_edits.probe_video", lambda *_a: state["info"])
    monkeypatch.setattr("row_bot.video_check.watched", lambda *_a: state.get("measured", ""))
    monkeypatch.setattr(video_watch, "_run", run)
    monkeypatch.setattr(sound, "can_transcribe", lambda: False)
    monkeypatch.setattr("row_bot.tools.sound_tool.speech_model_consent", lambda *_a, **_k: ("", ""))
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: state["vision"])
    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: True)
    monkeypatch.setattr(watch_video_tool, "_chat_window", lambda: 32_768)
    monkeypatch.setattr(watch_video_tool, "_SPEECH_DECLINED", set())
    monkeypatch.setattr(watch_video_tool, "_OFFERED", set())
    state["chat"] = "chat-1"
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: state["chat"])
    monkeypatch.setattr("row_bot.providers.media.media_api_key", lambda provider: "sk-test" if state["key"] else "")
    monkeypatch.setattr(video_watch_openai, "_post", lambda body: state["openai"](body))
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: state["mode"])
    monkeypatch.setattr(approval_gate, "approval_check", card)
    return state


def test_astra_reads_the_stretches_it_asks_for_from_this_computer_and_answers(watching):
    watching["openai"] = FakeOpenAI(
        _asks({"type": "video_metadata_call", "id": "vmc_1", "call_id": "meta", "execution": "client"}),
        _asks(_read("c1", 12, 16)),
        _answer("A hand presses the blue button at 0:13."))

    said = watch_video_tool.watch_video("clip.mp4", question="What is pressed, and when?")

    first, after_facts, last = watching["openai"].bodies
    assert all(body["model"] == "gpt-6.3-astra" and body["store"] is False
               and body["include"] == ["reasoning.encrypted_content"]
               and body["tools"] == [{"type": "video_read", "execution": "client"}] for body in watching["openai"].bodies)
    assert "previous_response_id" not in last
    prompt, video = first["input"][0]["content"]
    assert "What is pressed, and when?" in prompt["text"] and "2:14 long" in prompt["text"]
    assert video == {"type": "input_video_reference", "execution": "client", "video_id": "video"}
    # Facts asked for are answered from the probe; each later request replays what came before.
    assert after_facts["input"][-1] == {"type": "video_metadata_call_output", "call_id": "meta", "execution": "client",
                                 "output": {"duration_seconds": 134.0, "width": 1920, "height": 1080,
                                            "source_fps": 30.0, "has_audio": True}}
    assert last["input"][:len(after_facts["input"])] == after_facts["input"]
    assert last["input"][len(after_facts["input"]):-1] == [{"type": "reasoning", "id": "rs_1",
                                                     "encrypted_content": "sealed"}, _read("c1", 12, 16)]
    output = last["input"][-1]
    assert (output["type"], output["call_id"], output["execution"], output["status"]) == (
        "video_read_call_output", "c1", "client", "completed")
    assert [frame["timestamp_seconds"] for frame in output["output"]["frames"]] == [12, 13, 14, 15]
    assert base64.b64decode(output["output"]["frames"][0]["image_url"].removeprefix("data:image/jpeg;base64,")) == FRAME
    assert output["output"]["audio"] == {"start_seconds": 12,
                                         "audio_url": "data:audio/wav;base64," + base64.b64encode(WAV).decode()}
    assert said.splitlines() == [
        "Astra watched clip.mp4 (2:14, 1920×1080, with sound): 1 read, about $0.19, sent to OpenAI.",
        "Astra watched 0:12–0:16 (frames at 1 fps and sound) · about $0.01",
        "What it saw and heard: A hand presses the blue button at 0:13.",
    ]
    assert watching["vision"].looked == []


def test_a_request_above_272k_input_tokens_is_billed_whole_at_the_long_rate(watching):
    assert video_watch_openai.request_cost(100_000, 1_000) == pytest.approx(0.84)
    assert video_watch_openai.request_cost(272_000, 1_000) == pytest.approx(2.216)
    assert video_watch_openai.request_cost(272_001, 1_000) == pytest.approx(272_001 * 16e-6 + 0.06)
    watching["openai"] = FakeOpenAI(_asks(_read("c1", 0, 60), usage=(1_000, 50)),
                                    _answer("It's a long walk.", usage=(300_000, 1_000)))

    said = watch_video_tool.watch_video("clip.mp4", question="What happens?")

    assert said.splitlines()[0].endswith(": 1 read, about $4.87, sent to OpenAI.")  # 0.0101 + 4.86


def test_without_usage_the_cost_counts_every_frame_and_second_of_sound_sent_and_replayed(watching):
    # 1920×1080 at 768 wide: about 404 tokens a frame; sound 20 tokens a second.
    assert video_watch_openai.frame_tokens(768, 432) == 404
    watching["openai"] = FakeOpenAI(_asks(_read("c1", 0, 60), usage=None), _asks(_read("c2", 60, 120), usage=None),
                                    _answer("Two scenes.", usage=None))

    said = watch_video_tool.watch_video("clip.mp4", question="How many scenes?")

    head, first, second = said.splitlines()[:3]
    assert first == "Astra watched 0:00–1:00 (frames at 1 fps and sound) · about $0.20"
    assert second == "Astra watched 1:00–2:00 (frames at 1 fps and sound) · about $0.20"
    # The third request replays both reads: about 2 × 25,440 tokens, plus the prompt each time.
    cost = float(re.search(r"about \$(\d+\.\d\d)", head).group(1))
    assert 0.60 <= cost <= 0.65


def test_reads_stop_at_twelve_and_astra_is_told_to_answer_from_what_it_has(watching):
    counter = iter(range(100))
    watching["openai"] = FakeOpenAI(lambda body: _asks(_read(f"c{next(counter)}", 0, 2, audio=False)))

    said = watch_video_tool.watch_video("clip.mp4", question="What happens?")

    bodies = watching["openai"].bodies
    outputs = [item for item in bodies[-1]["input"] if item.get("type") == "video_read_call_output"]
    assert len(outputs) == 13 and all(isinstance(item["output"], dict) for item in outputs[:12])
    assert outputs[12]["output"].startswith("No more reads: the limit of 12 for one question is reached.")
    assert len(bodies) == 14  # Told to answer, it asked again: Row-Bot stopped.
    lines = said.splitlines()
    assert lines[0].startswith("Astra watched clip.mp4") and ": 12 reads, " in lines[0]
    assert "Astra reached Row-Bot's limit of 12 reads for one question; this is its answer so far." in lines
    assert lines[-1] == "What it saw and heard: Astra gave no answer."


def test_a_read_that_cant_be_answered_goes_back_as_a_short_reason_without_a_path(watching, tmp_path):
    watching["ffmpeg_works"] = False
    watching["openai"] = FakeOpenAI(_asks(_read("c1", 12, 16)), _asks(_read("c2", 0, 134, fps=4)),
                                    _asks(_read("c3", 50, 40)), _answer("I couldn't see it."))

    said = watch_video_tool.watch_video("clip.mp4", question="What is pressed?")

    sent = json.dumps(watching["openai"].bodies)
    reasons = [item["output"] for item in watching["openai"].bodies[-1]["input"]
               if item.get("type") == "video_read_call_output"]
    assert reasons == ["Those frames couldn't be taken; try a shorter stretch.",
                       "That's 536 frames, too many for one read; try a shorter stretch or a lower fps.",
                       "That stretch is empty; the video is 2:14 long."]
    for private in (str(tmp_path), str(tmp_path).replace("\\", "/"), str(tmp_path).replace("\\", "\\\\")):
        assert private not in sent and private not in said
    assert ": 0 reads, about $" in said.splitlines()[0]


def test_when_openai_fails_row_bots_frames_watch_instead_and_say_why(watching):
    watching["openai"] = FakeOpenAI(_asks(_read("c1", 12, 16)), video_watch_routes.NativeError("OpenAI couldn't be "
                                                                                                 "reached"))

    with model_view.collect_frames() as shown:
        said = watch_video_tool.watch_video("clip.mp4", start=12, end=14, fps=1)

    assert said.splitlines()[0] == ("GPT-6.3 Astra couldn't watch it: OpenAI couldn't be reached (about $0.01 was "
                                    "used). Row-Bot's frames were used instead.")
    assert said.splitlines()[1].startswith("Watched clip.mp4 (2:14, 1920×1080, with sound) from 0:12 to 0:14")
    assert len(shown) == 2


@pytest.mark.parametrize("mode", ["approve", "auto", "full"])
def test_turning_the_route_on_was_the_consent_so_no_level_asks_again(watching, mode):
    watching["mode"] = mode
    watching["openai"] = FakeOpenAI(_answer("A blue button."))

    said = watch_video_tool.watch_video("clip.mp4", question="What colour?")

    assert watching["cards"] == [] and len(watching["openai"].bodies) == 1
    assert said.endswith("What it saw and heard: A blue button.")


def test_block_sends_nothing_off_the_computer_and_watches_with_row_bots_frames(watching):
    watching["mode"] = "block"

    with model_view.collect_frames() as shown:
        said = watch_video_tool.watch_video("clip.mp4", start=12, end=14, fps=1)

    assert watching["openai"].bodies == [] and watching["cards"] == []
    assert said.splitlines()[0] == ("This chat is on Block, so nothing was sent to OpenAI: Row-Bot's frames were "
                                    "used.")
    assert len(shown) == 2


def test_a_chosen_route_whose_key_was_removed_uses_row_bots_frames_and_says_so(watching):
    watching["key"] = False

    with model_view.collect_frames():
        said = watch_video_tool.watch_video("clip.mp4", start=12, end=14, fps=1)

    assert watching["openai"].bodies == []
    assert said.splitlines()[0] == ("GPT-6.3 Astra needs your OpenAI key, which isn't connected: Row-Bot's frames "
                                    "were used.")


def test_a_route_not_offered_yet_is_never_used_even_when_chosen(watching, monkeypatch):
    monkeypatch.delenv("ROW_BOT_ASTRA_VIDEO")

    with model_view.collect_frames():
        said = watch_video_tool.watch_video("clip.mp4", start=12, end=14, fps=1)

    assert watching["openai"].bodies == [] and said.startswith("Watched clip.mp4")
    assert "Astra" not in said


# ── The suggestion, while Row-Bot's frames watch ──────────────────────────────


SUGGESTED = ("GPT-6.3 Astra (your OpenAI key) could {why}: it sends the stretches it watches, picture and sound, to "
             "OpenAI, {price}. If the question needs that, offer it in one sentence with that cost; set "
             "video_watch_route to astra only after the person says yes.")


def _frames_watch(watching, **kwargs) -> str:
    watching["vision"].watch_route = "frames"
    with model_view.collect_frames():
        return watch_video_tool.watch_video("clip.mp4", **kwargs)


def test_a_video_with_sound_suggests_the_route_that_hears_it_once_a_chat(watching):
    first = _frames_watch(watching, start=12, end=14)
    again = _frames_watch(watching, start=20, end=22)

    # 2:14 at 1 fps with sound, 56,816 tokens in one read, then the answer: $0.0104 + $0.4649.
    assert first.splitlines()[-1] == SUGGESTED.format(why="hear all of its sound, not only speech",
                                                      price="about $0.48 to watch all 2:14 of it")
    assert "video_watch_route" not in again
    watching["chat"] = "chat-2"
    assert "video_watch_route" in _frames_watch(watching, start=12, end=14)


def test_a_long_silent_video_suggests_watching_all_of_it(watching):
    watching["info"] = VideoInfo(420.0, 1280, 720, 30.0, False)

    said = _frames_watch(watching)

    # 7:00 silent: two reads of 240 s and 180 s at 404 tokens a frame, each request replaying the reads before it.
    assert said.splitlines()[-1] == SUGGESTED.format(why="watch the whole of it",
                                                     price="about $2.16 to watch all 7:00 of it")


def test_a_short_silent_video_suggests_nothing(watching):
    watching["info"] = VideoInfo(40.0, 1280, 720, 30.0, False)

    assert "video_watch_route" not in _frames_watch(watching)


def test_nothing_is_suggested_without_the_key_or_before_the_route_is_offered(watching, monkeypatch):
    watching["key"] = False
    assert "video_watch_route" not in _frames_watch(watching)

    watching["key"] = True
    monkeypatch.setenv("ROW_BOT_ASTRA_VIDEO", "0")
    assert "video_watch_route" not in _frames_watch(watching)


def test_a_youtube_link_is_suggested_only_to_a_route_that_takes_links(watching, monkeypatch):
    link = "https://www.youtube.com/watch?v=abc123"
    watching["vision"].watch_route = "frames"

    plain = watch_video_tool.watch_video(link)

    assert plain == "watch_video needs a video file; a YouTube link isn't downloaded."
    linked = video_watch_routes.Route(
        id="linky", label="Linky Flash", short="Linky", company="Linky", key="your Linky key", provider="linky",
        sends="the link", price="about $0.01 a minute", hears=True, connected=lambda: True,
        watch=lambda watching: video_watch_routes.Watched("unused"), links=True)
    monkeypatch.setitem(video_watch_routes.ROUTES, "linky", linked)
    monkeypatch.setenv("ROW_BOT_LINKY_VIDEO", "1")

    offered = watch_video_tool.watch_video(link)

    assert offered.splitlines()[1].startswith("Linky Flash (your Linky key) could watch this link itself: it sends "
                                              "the link to Linky, about $0.01 a minute.")


def test_what_row_bot_measured_goes_with_a_routes_answer(watching):
    watching["openai"] = FakeOpenAI(_answer("It plays smoothly."))
    watching["measured"] = "Measured frame by frame, the whole video: no sudden change measured between frames."

    assert watch_video_tool.watch_video("clip.mp4").splitlines()[-2:] == [
        "What it saw and heard: It plays smoothly.", watching["measured"]]
