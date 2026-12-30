"""watch_video on the ChatGPT plan (5.6 W8): Astra's loop on OpenAI's official ChatGPT sign-in (C1), pictures only.

That route takes no video or sound, so Astra asks for still pictures with a ``read_frames`` function and each read
comes back as images; the body keeps the route's rules (``store: false``, ``stream: true``, none of the fields plan
usage refuses, no system role, the whole history in ``input``). Nothing is priced in dollars, and the route is never
offered for sound. It is offered only while ROW_BOT_CHATGPT_PLAN_VIDEO=1, and connected only with the official
sign-in. OpenAI's ``/v1/responses`` is a fake HTTP client answering in SSE; the sign-in's saved tokens, ffmpeg, the
speech model and the Vision model are faked: nothing reaches the network."""

from __future__ import annotations

import base64
import io
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from row_bot import sound, video_watch, video_watch_routes
from row_bot.browser import model_view
from row_bot.media_sources import Media
from row_bot.providers import chatgpt_siwc, codex
from row_bot.providers.models import AuthMethod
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
READ = {"type": "function_call", "id": "fc_1", "call_id": "c1", "name": "read_frames", "status": "completed",
        "arguments": json.dumps({"start_seconds": 0, "end_seconds": 4, "fps": 1, "width": 640})}
REASONING = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "sealed"}
# What plan usage refuses (developers.openai.com/siwc/token-sharing-open-source/preview-limitations).
REFUSED_FIELDS = ("previous_response_id", "background", "conversation", "max_output_tokens", "max_tool_calls",
                  "metadata", "prompt_cache_retention", "safety_identifier", "temperature", "top_logprobs", "top_p",
                  "truncation", "user")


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


class FakeOpenAI:
    """api.openai.com/v1/responses: each request answered in turn with SSE lines, or a status with OpenAI's error."""

    def __init__(self) -> None:
        self.answers: list = []
        self.requests: list[SimpleNamespace] = []

    def post(self, url, **kwargs):
        self.requests.append(SimpleNamespace(url=url, body=json.loads(json.dumps(kwargs["json"])),
                                             headers=dict(kwargs["headers"])))
        answer = self.answers.pop(0)
        if isinstance(answer, tuple):
            status, code = answer
            payload = {"error": {"code": code, "message": f"refused: {code}"}}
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
    """An 8 s video with sound; Astra on the ChatGPT plan offered, chosen and signed in (the official sign-in, with
    plan usage allowed); the chat on Ask."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ROW_BOT_CHATGPT_PLAN_VIDEO", "1")
    for switch in ("ROW_BOT_ASTRA_VIDEO", "ROW_BOT_GEMINI_VIDEO", "ROW_BOT_HOSTED_BY"):
        monkeypatch.delenv(switch, raising=False)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video")
    state = {"vision": FakeVision(), "openai": FakeOpenAI(), "official": "signed in", "codex": False,
             "keys": set(), "chat": "chat-1", "info": VideoInfo(8.0, 640, 360, 25.0, True)}

    def run(_ffmpeg, args, folder):
        for index in range(1, len(re.findall(r"gte\(t,", args[args.index("-vf") + 1])) + 1):
            Path(args[-1].removeprefix("file:") % index).write_bytes(FRAME)

    def saved_sign_in(provider_id):
        """The official sign-in as Row-Bot saved it: C1's own code reads whether it can run."""
        assert provider_id == chatgpt_siwc.CHATGPT_SIWC_PROVIDER_ID
        if state["official"] == "signed out":
            return {}, {}, "r0"
        scope = " ".join(chatgpt_siwc.SIWC_SCOPES)
        if state["official"] == "no plan usage":
            scope = scope.replace(chatgpt_siwc.SIWC_PLAN_SCOPE, "")
        expires = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        return ({"access_token": "synthetic-access", "refresh_token": "synthetic-refresh"},
                {"auth_method": AuthMethod.OAUTH_PKCE.value, "expires_at": expires, "scope": scope}, "r1")

    monkeypatch.setattr("row_bot.providers.auth_store.read_provider_oauth_bundle_snapshot", saved_sign_in)
    monkeypatch.setattr(codex, "check_codex_token_health", lambda **_k: codex.CodexTokenHealth(
        "valid" if state["codex"] else "missing", "", codex.CodexTokenSet(access_token="codex-access")))
    monkeypatch.setattr(codex_responses, "_new_http_client", lambda timeout: state["openai"])
    monkeypatch.setattr("row_bot.media_sources.resolve",
                        lambda value, conversation, **_: [Media(label="clip.mp4", kind="video", path=clip)]
                        if value == "clip.mp4" else [])
    monkeypatch.setattr("row_bot.ffmpeg_runtime.ensure", lambda *_a, **_k: (object(), ""))
    monkeypatch.setattr("row_bot.video_edits.probe_video", lambda *_a: state["info"])
    monkeypatch.setattr("row_bot.video_check.watched", lambda *_a: "")  # Measured in test_watch_video_tool.
    monkeypatch.setattr(video_watch, "_run", run)
    monkeypatch.setattr(sound, "can_transcribe", lambda: False)
    monkeypatch.setattr("row_bot.tools.sound_tool.speech_model_consent", lambda *_a, **_k: ("", ""))
    monkeypatch.setattr(watch_video_tool, "_SPEECH_DECLINED", set())
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: state["vision"])
    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: True)
    monkeypatch.setattr(watch_video_tool, "_chat_window", lambda: 32_768)
    monkeypatch.setattr(watch_video_tool, "_OFFERED", set())
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: state["chat"])
    monkeypatch.setattr("row_bot.providers.media.media_api_key",
                        lambda provider: "sk-test" if provider in state["keys"] else "")
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "approve")
    chatgpt_siwc.clear_usage_pause()
    yield state
    chatgpt_siwc.clear_usage_pause()


def _types(value) -> set[str]:
    """Every item and part type in *value*, however deep."""
    if isinstance(value, list):
        return set().union(*map(_types, value)) if value else set()
    if isinstance(value, dict):
        own = {str(value["type"])} if "type" in value else set()
        return own.union(*map(_types, value.values()))
    return set()


def test_astra_on_the_plan_reads_still_pictures_on_openais_official_route_with_its_rules(plan):
    plan["openai"].answers = [_sse(REASONING, READ, usage={"input_tokens": 900, "output_tokens": 40}),
                              _sse(_said("A red ball rolls left at 0:02."))]

    said = watch_video_tool.watch_video("clip.mp4", question="Which way does the ball roll?")

    first, second = plan["openai"].requests
    for request in (first, second):
        assert request.url == "https://api.openai.com/v1/responses"
        assert request.headers["Authorization"] == "Bearer synthetic-access"
        body = request.body
        assert (body["model"], body["store"], body["stream"]) == ("gpt-6.3-astra", False, True)
        assert [(tool["type"], tool["name"]) for tool in body["tools"]] == [("function", "read_frames")]
        assert body["instructions"] and all(item.get("role") != "system" for item in body["input"])
        assert not [field for field in REFUSED_FIELDS if field in body]
        # Pictures and words only: no video, no sound, in any request.
        assert _types(body["input"]) <= {"message", "input_text", "input_image", "output_text", "reasoning",
                                         "function_call", "function_call_output"}
        assert not re.search(r"video_|_video|audio", json.dumps(body["input"]))
    assert first.body["prompt_cache_key"] == second.body["prompt_cache_key"]  # One session for the question.
    [question] = first.body["input"]
    assert "Which way does the ball roll?" in question["content"][0]["text"]
    # The whole history goes again: Astra's own items, then the call's output, then its pictures.
    assert second.body["input"][1:3] == [REASONING, {"type": "function_call", "call_id": "c1", "name": "read_frames",
                                                      "arguments": READ["arguments"]}]
    output, pictures = second.body["input"][3:]
    assert (output["type"], output["call_id"]) == ("function_call_output", "c1")
    assert (pictures["role"], [part["text"] for part in pictures["content"] if part["type"] == "input_text"]) == (
        "user", ["At 0:00:", "At 0:01:", "At 0:02:", "At 0:03:"])
    images = [part["image_url"] for part in pictures["content"] if part["type"] == "input_image"]
    assert len(images) == 4 and base64.b64decode(images[0].split(",", 1)[1]) == FRAME
    assert said.splitlines() == [
        "Astra watched clip.mp4 (0:08, 640×360, with sound): 1 read, uses your ChatGPT plan, sent to OpenAI.",
        "Astra watched 0:00–0:04 (frames at 1 fps) · uses your ChatGPT plan",
        "Its sound wasn't used, so nothing in it was heard.",
        "What it saw: A red ball rolls left at 0:02.",
    ]


def test_a_plan_that_cannot_answer_is_followed_by_row_bots_frames_in_the_same_call(plan):
    plan["openai"].answers = [(429, "subscription_sharing_usage_limit_exceeded")]

    with model_view.collect_frames() as shown:
        said = watch_video_tool.watch_video("clip.mp4", start=0, end=2, fps=1)

    assert len(plan["openai"].requests) == 1
    lines = said.splitlines()
    assert lines[0] == ("GPT-6.3 Astra (ChatGPT plan) couldn't watch it: the ChatGPT plan's usage limit is reached; "
                        "try again later. Row-Bot's frames were used instead.")
    assert lines[1].startswith("Watched clip.mp4 (0:08, 640×360, with sound) from 0:00 to 0:02 at 1 fps")
    assert len(shown) == 2 and "$" not in said


def test_the_plan_option_is_hidden_while_its_switch_is_off_and_connected_only_by_the_official_sign_in(
        plan, monkeypatch):
    monkeypatch.delenv("ROW_BOT_CHATGPT_PLAN_VIDEO")

    assert video_watch_routes.settings_options() == []
    with model_view.collect_frames():
        said = watch_video_tool.watch_video("clip.mp4", start=0, end=2, fps=1)
    assert plan["openai"].requests == [] and said.startswith("Watched clip.mp4")  # Chosen before; never used now.

    monkeypatch.setenv("ROW_BOT_CHATGPT_PLAN_VIDEO", "1")
    plan["codex"] = True  # The Codex sign-in alone doesn't connect it.
    for official in ("signed out", "no plan usage"):
        plan["official"] = official
        [_frames, waiting] = video_watch_routes.settings_options()
        assert (waiting["value"], waiting["available"], waiting["hint"]) == (
            "astra_plan", False, "Sign in to ChatGPT (official) in Models first.")

    plan["official"] = "signed in"
    [frames, offered] = video_watch_routes.settings_options()
    assert frames["value"] == "frames"
    assert {key: offered[key] for key in ("value", "label", "hint", "summary", "available", "provider")} == {
        "value": "astra_plan", "label": "GPT-6.3 Astra (ChatGPT plan)",
        "hint": "Sends still pictures of the stretches it watches to OpenAI. Uses your ChatGPT plan. Sound isn't "
                "used on the ChatGPT plan.",
        "summary": "Uses your ChatGPT plan's limits; no extra charge.", "available": True,
        "provider": "chatgpt_siwc"}


def test_the_plan_is_offered_to_watch_all_of_a_long_video_but_never_for_its_sound(plan, monkeypatch):
    monkeypatch.setenv("ROW_BOT_GEMINI_VIDEO", "1")
    plan["vision"].watch_route = "frames"

    with model_view.collect_frames():
        short = watch_video_tool.watch_video("clip.mp4", start=0, end=2, fps=1)
    assert "video_watch_route" not in short  # Sound is the only reason here, and the plan can't hear.

    plan["keys"], plan["chat"] = {"google"}, "chat-2"
    with model_view.collect_frames():
        heard = watch_video_tool.watch_video("clip.mp4", start=0, end=2, fps=1)
    assert "video_watch_route to gemini" in heard.splitlines()[-1]  # Gemini hears it; the plan isn't named.
    assert "astra_plan" not in heard

    plan["keys"], plan["chat"], plan["info"] = set(), "chat-3", VideoInfo(420.0, 640, 360, 25.0, True)
    with model_view.collect_frames():
        long = watch_video_tool.watch_video("clip.mp4", start=0, end=2, fps=1)
    assert long.splitlines()[-1] == (
        "GPT-6.3 Astra (ChatGPT plan) (your official ChatGPT sign-in) could watch the whole of it: it sends still "
        "pictures of the stretches it watches to OpenAI, uses your ChatGPT plan. Sound isn't used on the ChatGPT "
        "plan. If the question needs that, offer it in one sentence with that cost; set video_watch_route to "
        "astra_plan only after the person says yes.")


def test_each_picture_is_labelled_with_its_time_rounded_to_a_tenth(plan):
    read = {**READ, "arguments": json.dumps({"start_seconds": 2.96, "end_seconds": 4.5, "fps": 1})}
    plan["openai"].answers = [_sse(REASONING, read), _sse(_said("Done."))]

    watch_video_tool.watch_video("clip.mp4", question="What happens?")

    pictures = plan["openai"].requests[1].body["input"][-1]
    assert [part["text"] for part in pictures["content"] if part["type"] == "input_text"] == ["At 0:03:", "At 0:04:"]
