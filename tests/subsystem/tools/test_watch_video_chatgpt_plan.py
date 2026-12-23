"""watch_video on the ChatGPT plan (5.6 W8): Astra's loop through the ChatGPT sign-in's transport. The `video_read`
tool and its items go out and come back through it, with the plan's rules (`store: false`, `stream: true`, no system
role); nothing is priced in dollars. A plan that refuses video (any 400) is answered with Row-Bot's frames in the same
call, said in one line. The route is offered only while ROW_BOT_CHATGPT_PLAN_VIDEO=1. The Codex backend is a fake HTTP
client answering in SSE; ffmpeg, the speech model and the Vision model are faked: nothing reaches the network."""

from __future__ import annotations

import base64
import io
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from row_bot import sound, video_watch, video_watch_routes
from row_bot.browser import model_view
from row_bot.media_sources import Media
from row_bot.providers import codex
from row_bot.providers.transports import codex_responses
from row_bot.tools import approval_gate, watch_video_tool
from row_bot.video_editing import VideoInfo

pytestmark = pytest.mark.subsystem


def _jpeg() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (16, 9), "red").save(out, "JPEG")
    return out.getvalue()


FRAME = _jpeg()
READ = {"type": "video_read_call", "id": "vrc_1", "call_id": "c1", "execution": "client", "status": "completed",
        "video_id": "video", "start_seconds": 0, "end_seconds": 4, "modalities": ["frames"],
        "frames": {"fps": 1, "size": {"width": 640, "height": 360}}}
REASONING = {"type": "reasoning", "id": "rs_1", "encrypted_content": "sealed"}


def _sse(*items: dict, usage: dict | None = None) -> list[bytes]:
    events = [{"type": "response.created", "response": {"id": "resp"}},
              *({"type": "response.output_item.done", "output_index": index, "item": item}
                for index, item in enumerate(items)),
              {"type": "response.completed", "response": {"id": "resp", "usage": usage or {}}}]
    lines: list[bytes] = []
    for event in events:
        lines += [f"event: {event['type']}".encode(), f"data: {json.dumps(event)}".encode(), b""]
    return lines


def _said(text: str) -> dict:
    return {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}


class FakeCodex:
    """The Codex backend: each request answered in turn with SSE lines, or a status with ChatGPT's error."""

    def __init__(self) -> None:
        self.answers: list = []
        self.requests: list[SimpleNamespace] = []

    def post(self, url, **kwargs):
        self.requests.append(SimpleNamespace(url=url, body=json.loads(json.dumps(kwargs["json"])),
                                             headers=dict(kwargs["headers"])))
        answer = self.answers.pop(0)
        if isinstance(answer, tuple):
            status, message = answer
            payload = {"error": {"message": message}}
            return SimpleNamespace(status_code=status, text=json.dumps(payload), json=lambda: payload,
                                   iter_lines=lambda: iter(()))
        return SimpleNamespace(status_code=200, text="", iter_lines=lambda: iter(answer))

    def close(self) -> None:
        pass


class FakeVision:
    def __init__(self) -> None:
        self.model, self.enabled, self.watch_route = "", True, "astra_plan"

    def cannot_see(self, chat_model=None) -> str:
        return ""


@pytest.fixture
def plan(tmp_path, monkeypatch):
    """An 8 s silent video; Astra on the ChatGPT plan offered, chosen and signed in; the chat on Ask."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ROW_BOT_CHATGPT_PLAN_VIDEO", "1")
    for switch in ("ROW_BOT_ASTRA_VIDEO", "ROW_BOT_GEMINI_VIDEO"):
        monkeypatch.delenv(switch, raising=False)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video")
    state = {"vision": FakeVision(), "codex": FakeCodex(), "signed_in": True, "keys": set(), "chat": "chat-1"}

    def run(_ffmpeg, args, folder):
        for index in range(1, len(re.findall(r"gte\(t,", args[args.index("-vf") + 1])) + 1):
            Path(args[-1].removeprefix("file:") % index).write_bytes(FRAME)

    def credentials(**_kwargs):
        return codex.CodexTokenSet(access_token="synthetic-access" if state["signed_in"] else "",
                                   account_id="synthetic-account" if state["signed_in"] else "")

    monkeypatch.setattr(codex, "codex_runtime_credentials", credentials)
    monkeypatch.setattr(codex, "check_codex_token_health", lambda **_k: codex.CodexTokenHealth(
        "valid" if state["signed_in"] else "missing", "", credentials()))
    monkeypatch.setattr(codex_responses, "_new_http_client", lambda timeout: state["codex"])
    monkeypatch.setattr("row_bot.media_sources.resolve",
                        lambda value, conversation, **_: [Media(label="clip.mp4", kind="video", path=clip)]
                        if value == "clip.mp4" else [])
    monkeypatch.setattr("row_bot.ffmpeg_runtime.ensure", lambda *_a, **_k: (object(), ""))
    monkeypatch.setattr("row_bot.video_edits.probe_video", lambda *_a: VideoInfo(8.0, 640, 360, 25.0, False))
    monkeypatch.setattr(video_watch, "_run", run)
    monkeypatch.setattr(sound, "can_transcribe", lambda: False)
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: state["vision"])
    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: True)
    monkeypatch.setattr(watch_video_tool, "_chat_window", lambda: 32_768)
    monkeypatch.setattr(watch_video_tool, "_OFFERED", set())
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: state["chat"])
    monkeypatch.setattr("row_bot.providers.media.media_api_key",
                        lambda provider: "sk-test" if provider in state["keys"] else "")
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "approve")
    return state


def test_astra_on_the_plan_sends_video_read_through_chatgpt_and_reads_its_items_back(plan):
    plan["codex"].answers = [_sse(REASONING, READ, usage={"input_tokens": 900, "output_tokens": 40}),
                             _sse(_said("A red ball rolls left at 0:02."))]

    said = watch_video_tool.watch_video("clip.mp4", question="Which way does the ball roll?")

    first, second = plan["codex"].requests
    for request in (first, second):
        assert request.url == "https://chatgpt.com/backend-api/codex/responses"
        assert request.headers["ChatGPT-Account-ID"] == "synthetic-account"
        body = request.body
        assert (body["model"], body["store"], body["stream"]) == ("gpt-6.3-astra", False, True)
        assert body["tools"] == [{"type": "video_read", "execution": "client"}]
        assert body["instructions"] and not [item for item in body["input"] if item.get("role") == "system"]
    assert first.headers["session_id"] == second.headers["session_id"]  # One session for the question.
    question, video = first.body["input"][0]["content"]
    assert "Which way does the ball roll?" in question["text"]
    assert video == {"type": "input_video_reference", "execution": "client", "video_id": "video"}
    # Astra's own items come back as it sent them, then Row-Bot's answer to its read.
    assert second.body["input"][1:3] == [REASONING, READ]
    output = second.body["input"][3]
    assert (output["type"], output["call_id"], output["execution"]) == ("video_read_call_output", "c1", "client")
    assert [frame["timestamp_seconds"] for frame in output["output"]["frames"]] == [0, 1, 2, 3]
    assert base64.b64decode(output["output"]["frames"][0]["image_url"].split(",", 1)[1]) == FRAME
    assert said.splitlines() == [
        "Astra watched clip.mp4 (0:08, 640×360, no sound): 1 read, uses your ChatGPT plan, sent to OpenAI.",
        "Astra watched 0:00–0:04 (frames at 1 fps) · uses your ChatGPT plan",
        "What it saw and heard: A red ball rolls left at 0:02.",
    ]


@pytest.mark.parametrize("refusal", [
    "Unsupported tool type: video_read",
    "The 'gpt-6.3-astra' model is not supported when using Codex with a ChatGPT account.",
])
def test_a_plan_that_refuses_video_is_answered_with_row_bots_frames_and_says_why_in_one_line(plan, refusal):
    plan["codex"].answers = [(400, refusal)]

    with model_view.collect_frames() as shown:
        said = watch_video_tool.watch_video("clip.mp4", start=0, end=2, fps=1)

    assert len(plan["codex"].requests) == 1  # A refusal isn't asked again.
    lines = said.splitlines()
    assert lines[0] == "The ChatGPT plan wouldn't take video, so Row-Bot's frames were used."
    assert lines[1].startswith("Watched clip.mp4 (0:08, 640×360, no sound) from 0:00 to 0:02 at 1 fps")
    assert len(shown) == 2


def test_a_refusal_after_a_read_still_answers_with_row_bots_frames(plan):
    plan["codex"].answers = [_sse(READ), (400, "Unsupported input: video_read_call_output")]

    with model_view.collect_frames() as shown:
        said = watch_video_tool.watch_video("clip.mp4", start=0, end=2, fps=1)

    assert len(plan["codex"].requests) == 2
    assert said.splitlines()[0] == "The ChatGPT plan wouldn't take video, so Row-Bot's frames were used."
    assert "$" not in said and len(shown) == 2


def test_the_plan_option_is_hidden_while_its_switch_is_off(plan, monkeypatch):
    monkeypatch.delenv("ROW_BOT_CHATGPT_PLAN_VIDEO")

    assert video_watch_routes.settings_options() == []
    with model_view.collect_frames():
        said = watch_video_tool.watch_video("clip.mp4", start=0, end=2, fps=1)
    assert plan["codex"].requests == [] and said.startswith("Watched clip.mp4")  # Chosen before; never used now.

    monkeypatch.setenv("ROW_BOT_CHATGPT_PLAN_VIDEO", "1")
    plan["signed_in"] = False
    [frames, waiting] = video_watch_routes.settings_options()
    assert (waiting["value"], waiting["available"], waiting["hint"]) == (
        "astra_plan", False, "Sign in to ChatGPT in Models first.")

    plan["signed_in"] = True
    [frames, offered] = video_watch_routes.settings_options()
    assert frames["value"] == "frames"
    assert {key: offered[key] for key in ("value", "label", "hint", "summary", "available", "provider")} == {
        "value": "astra_plan", "label": "GPT-6.3 Astra (ChatGPT plan)",
        "hint": "Sends the stretches it watches, picture and sound, to OpenAI. Uses your ChatGPT plan.",
        "summary": "Uses your ChatGPT plan; no charge.", "available": True, "provider": "codex"}


def test_with_both_signed_in_and_a_key_the_plan_is_suggested_first_without_dollars(plan, monkeypatch):
    monkeypatch.setenv("ROW_BOT_ASTRA_VIDEO", "1")
    monkeypatch.setattr("row_bot.video_edits.probe_video", lambda *_a: VideoInfo(420.0, 640, 360, 25.0, False))
    plan["keys"], plan["vision"].watch_route = {"openai"}, "frames"

    with model_view.collect_frames():
        said = watch_video_tool.watch_video("clip.mp4", start=0, end=2, fps=1)

    assert said.splitlines()[-1] == (
        "GPT-6.3 Astra (ChatGPT plan) (your ChatGPT sign-in) could watch the whole of it: it sends the stretches it "
        "watches, picture and sound, to OpenAI, uses your ChatGPT plan. If the question needs that, offer it in one "
        "sentence with that cost; set video_watch_route to astra_plan only after the person says yes.")
