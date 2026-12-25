"""Stop ends a picture or a video being made or watched, and each is asked for once.

These calls don't go through a chat model: each provider has its own route, and most sent plain HTTP requests, or
gave a provider's SDK its own HTTP client, that Stop couldn't end. Between the looks at a video's job no request is
open, so that wait has its own end. A picture or video is paid for, so none that may have been made is asked for again. These send
each route's real request to a provider on loopback.
"""

from __future__ import annotations

import contextvars
import json
import threading
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from row_bot.cancellation import CancellationScope, use_cancellation_scope
from tests.helpers.fake_provider_http import HOLD, HangUp, Hold, Reply, fake_provider_http

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

# Stop ends the call at once; the bound only keeps a broken test from hanging, and is shorter than any wait.
PROMPTLY = 2.0
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="

PICTURES = {"openai": "gpt-image-2", "requesty": "openai/gpt-image-2", "google": "gemini-3-pro-image",
            "xai": "grok-imagine-image", "codex": "gpt-image-2", "openrouter": "a/b", "together": "a/b",
            "minimax": "image-01", "zai": "cogview-4", "dashscope": "qwen-image", "atlascloud": "a/b"}
VIDEOS = {"google": "veo-3.1", "google-omni": "gemini-omni-flash", "xai": "grok-imagine-video", "openrouter": "a/b",
          "together": "a/b", "minimax": "MiniMax-H3", "zai": "cogvideox-3", "dashscope": "wan2.7-t2v",
          "atlascloud": "a/b"}
CALLS = [*(("picture", name) for name in PICTURES), *(("video", name) for name in VIDEOS),
         ("watch", "gemini"), ("watch", "openai")]


def _json(value: dict) -> Reply:
    return Reply(body=json.dumps(value).encode())


@pytest.fixture
def make(monkeypatch) -> Callable[[str, str, str], Callable[[], Any]]:
    """``make(url, what, name)``: the call that makes (or watches) it, with every provider at ``url``."""
    from row_bot.providers import codex, codex_media, media, xai_media
    from row_bot.tools import image_gen_tool, video_gen_tool

    monkeypatch.setattr(media, "media_api_key", lambda _provider: "test-key")
    monkeypatch.setattr(codex, "codex_runtime_credentials", lambda **_kwargs: SimpleNamespace(
        access_token="t", account_id="a", refresh_token="", plan_type="plus"))

    def point(url: str, what: str, name: str) -> Callable[[], Any]:
        monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", url)
        monkeypatch.setenv("OPENAI_BASE_URL", url)
        monkeypatch.setattr(xai_media, "XAI_API_BASE_URL", url)
        monkeypatch.setattr(codex_media, "CODEX_RESPONSES_BASE_URL", url)
        for owner in (media.IMAGE_PROVIDER_META, media.VIDEO_PROVIDER_META):
            for row in owner.values():
                if "base_url" in row:
                    monkeypatch.setitem(row, "base_url", url)
        if what == "watch":
            return _watch(name, url, monkeypatch)
        tool, models = (image_gen_tool, PICTURES) if what == "picture" else (video_gen_tool, VIDEOS)
        monkeypatch.setattr(tool.registry, "get_tool_config", lambda *_args: f"{name.split('-')[0]}/{models[name]}")
        return lambda: (tool._generate_image if what == "picture" else tool._generate_video)("a lighthouse")

    return point


def _watch(name: str, url: str, monkeypatch) -> Callable[[], Any]:
    from row_bot import video_watch_gemini, video_watch_openai
    from row_bot.video_watch_routes import Watching

    if name == "openai":
        monkeypatch.setattr(video_watch_openai, "URL", url)
        return lambda: video_watch_openai._post({"model": "m"})
    link = "https://www.youtube.com/watch?v=abcdefghijk"
    return lambda: video_watch_gemini.watch(Watching(None, link, None, "", link, None, 0.0, 0.0, "What happens?",
                                                     link=link))


def _stop_once(call: Callable[[], Any], ready: Callable[[], Any]) -> dict:
    """Make *call* in a run, stop the run once *ready* returns, and say how the call ended."""
    scope, outcome = CancellationScope(), {}

    def run() -> None:
        with use_cancellation_scope(scope):
            try:
                outcome["answer"] = call()
            except Exception as error:  # noqa: BLE001 - read by the test
                outcome["error"] = error

    worker = threading.Thread(target=contextvars.copy_context().run, args=(run,), daemon=True)
    worker.start()
    ready()
    scope.cancel("user")
    worker.join(PROMPTLY)
    assert not worker.is_alive()
    return outcome


@pytest.mark.parametrize(("what", "name"), CALLS)
def test_stop_ends_a_request_the_provider_has_not_answered(what, name, make) -> None:
    with fake_provider_http([HOLD]) as server:
        outcome = _stop_once(make(server.url, what, name), server.held)

        # Stop, not a failure to tell the model about.
        assert isinstance(outcome.get("error"), InterruptedError)
        assert server.held().hung_up.wait(PROMPTLY)
        assert len(server.seen) == 1


def test_stop_reaches_a_picture_the_agents_tool_makes(make) -> None:
    """The agent runs its tools on threads of their own: the run's Stop goes with them."""
    from langchain_core.messages import AIMessage
    from langchain_core.tools import tool
    from langgraph.graph import START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode

    with fake_provider_http([HOLD]) as server:
        picture = make(server.url, "picture", "google")

        @tool
        def generate_image() -> str:
            """Make a picture."""
            return picture()

        graph = StateGraph(MessagesState).add_node("tools", ToolNode([generate_image])).add_edge(START, "tools").compile()
        asked = AIMessage("", tool_calls=[{"name": "generate_image", "args": {}, "id": "call-1"}])
        _stop_once(lambda: graph.invoke({"messages": [asked]}), server.held)

        assert server.held().hung_up.wait(PROMPTLY)
        assert len(server.seen) == 1


OPENROUTER_JOB, ID = _json({"id": "job-1"}), {"id": "job-1"}
OMNI = _json({"id": "i1", "status": "completed", "steps": [{"type": "model_output", "content": [
    {"type": "video", "uri": "https://generativelanguage.googleapis.com/v1beta/files/abc:download?alt=media"}]}]})
STARTED = {
    ("picture", "atlascloud"): [_json({"data": ID})],
    ("video", "google"): [_json({"name": "models/veo-3.1/operations/1"})],
    ("video", "google-omni"): [OMNI, _json({"name": "files/abc", "state": "PROCESSING"})],
    ("video", "xai"): [_json({"request_id": "job-1"})],
    ("video", "openrouter"): [OPENROUTER_JOB],
}


@pytest.mark.parametrize(("what", "name"), STARTED)
def test_stop_ends_the_wait_between_looks_at_a_job(what, name, make, monkeypatch) -> None:
    from row_bot.tools import video_gen_tool

    monkeypatch.setattr(video_gen_tool, "_GOOGLE_FILE_POLL", 30)
    replies = STARTED[what, name]
    # The answer is read once the client has closed the connection.
    kept = [Reply(body=reply.body, keep_alive=True) for reply in replies]
    with fake_provider_http(kept) as server:
        outcome = _stop_once(make(server.url, what, name),
                             lambda: server.arrived(len(replies) - 1).hung_up.wait(10))

        assert isinstance(outcome.get("error"), InterruptedError)
        assert len(server.seen) == len(replies)


def _downloads(url: str) -> dict[tuple[str, str], list[Reply]]:
    link = f"{url}/made"
    return {
        ("picture", "openai"): [_json({"created": 1, "data": [{"url": link}]})],
        ("picture", "openrouter"): [_json({"data": [{"url": link}]})],
        ("video", "xai"): [_json({"request_id": "job-1"}), _json({"status": "done", "video": {"url": link}})],
        ("video", "google-omni"): [OMNI, _json({"name": "files/abc", "state": "ACTIVE"})],
        ("video", "openrouter"): [OPENROUTER_JOB, _json({"status": "completed"})],
        ("video", "minimax"): [_json({"task_id": "job-1"}),
                               _json({"task": {"status": "succeeded", "content": {"url": link}}})],
    }


@pytest.mark.parametrize(("what", "name"), _downloads(""))
def test_stop_ends_the_download_of_what_was_made(what, name, make, monkeypatch) -> None:
    from row_bot.tools import video_gen_tool

    monkeypatch.setattr(video_gen_tool, "_XAI_POLL_INTERVAL", 0)
    monkeypatch.setattr(video_gen_tool, "_JOB_POLL_INTERVAL", 0)
    with fake_provider_http([HOLD]) as server:
        made = _downloads(server.url)[what, name]
        server.answer_with([*made, Hold(chunks=(b"part",), content_type="video/mp4")])

        outcome = _stop_once(make(server.url, what, name), lambda: server.held(len(made)))

        assert isinstance(outcome.get("error"), InterruptedError)
        assert server.held(len(made)).hung_up.wait(PROMPTLY)


def _answer(call: Callable[[], Any]) -> str:
    try:
        return str(call())
    except Exception as error:  # noqa: BLE001 - a watch raises its reason, the tools answer with it
        return str(error)


@pytest.mark.parametrize("reply", [HangUp(), Reply(body=b"{}", status=500)], ids=["connection-lost", "error"])
@pytest.mark.parametrize(("what", "name"), CALLS)
def test_what_may_have_been_made_is_not_asked_for_again(what, name, reply, make) -> None:
    with fake_provider_http([reply]) as server:
        answer = _answer(make(server.url, what, name))

        assert any(word in answer for word in ("failed", "refused", "couldn't be reached"))
        assert len(server.seen) == 1


@pytest.mark.parametrize(("what", "name"), [("picture", "openai"), ("picture", "requesty"), ("picture", "google"),
                                            ("video", "google"), ("video", "google-omni")])
def test_a_provider_that_never_answers_is_asked_once(what, name, make, monkeypatch) -> None:
    from row_bot.providers.transports import google_gemini

    limit = httpx.Timeout(0.3, connect=5.0)
    monkeypatch.setattr(google_gemini, "GOOGLE_TIMEOUT", limit)
    monkeypatch.setattr("openai._base_client.DEFAULT_TIMEOUT", limit)
    with fake_provider_http([HOLD]) as server:
        answer = _answer(make(server.url, what, name))

        assert "timed out" in answer
        assert len(server.seen) == 1
        assert "x-server-timeout" not in server.seen[0].headers


# A provider too busy to begin did no work: its SDK asks again, and the person gets their picture.
ASKED_AGAIN_WHEN_BUSY = {
    ("picture", "openai"): [_json({"created": 1, "data": [{"b64_json": PNG}]})],
    ("picture", "requesty"): [_json({"created": 1, "data": [{"b64_json": PNG}]})],
    ("video", "google-omni"): [OMNI, _json({"name": "files/abc", "state": "ACTIVE"}),
                               Reply(body=b"mp4", content_type="video/mp4")],
}


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize(("what", "name"), ASKED_AGAIN_WHEN_BUSY)
def test_a_busy_provider_is_asked_again_and_makes_one(what, name, status, make, monkeypatch) -> None:
    from row_bot.providers.transports import cancellable_http
    from row_bot.tools import image_gen_tool, video_gen_tool

    saved: list = []
    monkeypatch.setattr(cancellable_http, "sleep_until_stop", lambda _seconds, **_kwargs: None)
    monkeypatch.setattr(image_gen_tool, "_save_image_to_disk", lambda *made, **_kwargs: saved.append(made) or None)
    monkeypatch.setattr(video_gen_tool, "_save_video_to_disk", lambda *made, **_kwargs: saved.append(made) or None)
    busy, made = Reply(body=b"{}", status=status), ASKED_AGAIN_WHEN_BUSY[what, name]
    with fake_provider_http([busy, busy, *made]) as server:
        answer = _answer(make(server.url, what, name))

        assert "successfully" in answer
        assert len(saved) == 1
        assert len(server.seen) == 2 + len(made)


def test_a_busy_gemini_is_asked_to_watch_twice(make, monkeypatch) -> None:
    from row_bot.providers.transports import cancellable_http

    monkeypatch.setattr(cancellable_http, "sleep_until_stop", lambda _seconds, **_kwargs: None)
    with fake_provider_http([Reply(body=b"{}", status=429)]) as server:
        assert "Google is busy" in _answer(make(server.url, "watch", "gemini"))
        assert len(server.seen) == 2


@pytest.mark.parametrize(("what", "name"), ASKED_AGAIN_WHEN_BUSY)
def test_stop_ends_the_wait_for_a_busy_provider(what, name, make) -> None:
    busy = Reply(body=b"{}", status=503, keep_alive=True, retry_after=60)
    with fake_provider_http([busy]) as server:
        outcome = _stop_once(make(server.url, what, name), lambda: server.arrived().hung_up.wait(10))

        assert isinstance(outcome.get("error"), InterruptedError)
        assert len(server.seen) == 1


def test_reading_a_picture_that_is_too_large_stops_at_the_limit() -> None:
    from row_bot.providers.media import media_request

    # The rest never comes: only reading on would wait for it.
    with fake_provider_http([Hold(chunks=(b"x" * 100, b"x"), content_type="image/png")]) as server:
        with pytest.raises(ValueError, match="generated_media_too_large"):
            media_request("GET", server.url, timeout=10, limit=100)
    with fake_provider_http([Reply(body=b"x" * 100, content_type="image/png")]) as server:
        assert media_request("GET", server.url, timeout=10, limit=100).content == b"x" * 100
