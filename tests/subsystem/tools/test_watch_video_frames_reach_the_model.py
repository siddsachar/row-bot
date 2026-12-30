"""The frames watch_video shows reach the chat model's next request, through a real Agent turn (W2).

qwen3.8:27b watched a clip in a headless run and described frames it was never sent: the request after the
watch_video result grew by 216 tokens, not the thousands four contact sheets take (22 Dec).
"""

from __future__ import annotations

import pytest
from langchain_core.messages import HumanMessage
from langchain_core.tools import tool

from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = [pytest.mark.subsystem]

FRAME = b"\xff\xd8\xff\xe0frame"


@tool
def watch_fake(video: str) -> str:
    """Show one frame of a video, as watch_video does."""
    from row_bot.browser import model_view

    shown = model_view.show_frames([(FRAME, f"{video} at 0:17.0")])
    return "Watched it, shown next." if shown else "The frames can't be shown here; nothing was seen."


def _pictures(request: list) -> list[str]:
    return [part["text"] for message in request if isinstance(message, HumanMessage)
            and isinstance(message.content, list) for part in message.content
            if isinstance(part, dict) and part.get("type") == "text"]


def test_the_frames_a_tool_shows_are_in_the_next_request(monkeypatch):
    from row_bot.browser import model_view

    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: True)
    model = ScriptedModel(responses=[asks(call("watch_fake", "w1", video="clip.mp4")), says("Red, 4831.")])
    model.seen = []
    turns = AgentTurns(monkeypatch, model, [watch_fake])

    turns.send("What happens in clip.mp4?")

    assert len(model.seen) == 2
    assert _pictures(model.seen[1]) == ["clip.mp4 at 0:17.0"]


def test_two_watches_in_one_step_both_reach_the_next_request(monkeypatch):
    """qwen watched 0:00-0:20 and 0:20-0:40 in one step (22 Dec): the first stretch held the answer."""
    from row_bot.browser import model_view

    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: True)
    model = ScriptedModel(responses=[
        asks(call("watch_fake", "w1", video="first.mp4"), call("watch_fake", "w2", video="second.mp4")),
        says("Red, 4831."),
    ])
    model.seen = []

    AgentTurns(monkeypatch, model, [watch_fake]).send("What happens in the two halves?")

    assert _pictures(model.seen[1]) == ["first.mp4 at 0:17.0", "second.mp4 at 0:17.0"]
