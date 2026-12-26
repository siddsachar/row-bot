"""A chat app's reply attaches only the pictures and videos its own conversation's tools made (R17).

The vision frame, the generated image and the generated video a channel reply attaches used to come from one
process-wide "last" slot: a screenshot another conversation took (a different chat, a workflow) went out in a
Telegram shopping reply. Each is now kept under the conversation that made it; a reply takes only its own.
"""

from __future__ import annotations

import contextvars
import importlib
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.subsystem

OTHER = "best-man-speech-chat"
VISION = {"name": "👁️ Vision", "raw_name": "analyze_image"}
IMAGE = {"name": "Image", "raw_name": "generate_image"}
VIDEO = {"name": "Video", "raw_name": "generate_video"}


@pytest.fixture
def vision(monkeypatch):
    """The real vision service, its screen capture faked: each call returns a frame naming its conversation."""
    from row_bot import agent, vision as vision_mod
    from row_bot.tools import vision_tool

    monkeypatch.setattr(vision_mod, "_load_settings", lambda: {})
    monkeypatch.setattr(vision_mod, "capture_screenshot",
                        lambda: f"frame of {agent.get_current_thread_id()}".encode())
    service = vision_mod.VisionService()
    monkeypatch.setattr(vision_tool, "_get_vision_service", lambda: service)
    # Each test starts with no conversation's pictures or clips left by another test.
    from row_bot.tool_outputs import ConversationLists
    from row_bot.tools import image_gen_tool, video_gen_tool

    monkeypatch.setattr(image_gen_tool, "_last_generated_images", ConversationLists())
    monkeypatch.setattr(video_gen_tool, "_last_generated_videos", ConversationLists())
    return service


def _in(thread_id: str, action) -> None:
    """Run *action* as a tool call of *thread_id* does."""
    from row_bot import agent

    def run():
        agent._current_thread_id_var.set(thread_id)
        action()

    contextvars.copy_context().run(run)


def _left_by_another_chat(vision) -> None:
    """What the other conversation's tools left: a screenshot, a made picture and a made video."""
    import base64

    from row_bot.tools import image_gen_tool, video_gen_tool

    _in(OTHER, vision.screenshot)
    _in(OTHER, lambda: image_gen_tool._set_pending_image(base64.b64encode(b"other chat's picture").decode()))
    _in(OTHER, lambda: video_gen_tool._set_pending_video({"path": "other-chat.mp4"}))


def _turn(monkeypatch, name: str, thread_id: str, *, made=None, steps=(VISION, IMAGE, VIDEO)):
    """One channel turn whose tools report a vision look, a picture and a video; *made* runs as its own tools."""
    from row_bot import agent
    from row_bot.tools import registry as tool_registry

    channel = importlib.import_module(f"row_bot.channels.{name}")

    def stream_agent(_text, _enabled, config, *_args, **_kwargs):
        agent._current_thread_id_var.set(config["configurable"]["thread_id"])
        if made is not None:
            made()
        yield from [("tool_done", step) for step in steps]
        yield "done", "Here."

    monkeypatch.setattr(channel, "_agent_mod", lambda: SimpleNamespace(stream_agent=stream_agent))
    monkeypatch.setattr(tool_registry, "get_enabled_tools", lambda: [])
    result = contextvars.copy_context().run(
        channel._run_agent_sync, "Find me running shoes", {"configurable": {"thread_id": thread_id}})
    return result[2], result[3]


@pytest.mark.parametrize("name", ["telegram", "discord_channel", "slack", "whatsapp"])
def test_another_conversations_capture_picture_or_video_never_goes_out_in_this_reply(monkeypatch, vision, name):
    _left_by_another_chat(vision)

    images, videos = _turn(monkeypatch, name, f"{name}-shopping")

    assert images == [] and videos == []
    # Still there for the conversation that made them, never handed to anyone else.
    assert vision.captures.take(OTHER) == f"frame of {OTHER}".encode()


@pytest.mark.parametrize("name", ["telegram", "discord_channel", "slack", "whatsapp"])
def test_this_conversations_own_capture_picture_and_video_still_reach_its_reply(monkeypatch, vision, name):
    import base64

    from row_bot.tools import image_gen_tool, video_gen_tool

    _left_by_another_chat(vision)
    thread_id = f"{name}-screen"

    def made():
        vision.screenshot()
        image_gen_tool._set_pending_image(base64.b64encode(b"this chat's picture").decode())
        video_gen_tool._set_pending_video({"path": "this-chat.mp4"})

    images, videos = _turn(monkeypatch, name, thread_id, made=made)

    assert images == [f"frame of {thread_id}".encode(), b"this chat's picture"]
    assert videos == ["this-chat.mp4"]


@pytest.mark.parametrize("name", ["telegram", "discord_channel", "slack", "whatsapp"])
def test_a_failed_vision_step_sends_nothing_not_even_this_chats_earlier_capture(monkeypatch, vision, name):
    """The Discord trigger: a browser screenshot, then analyze_image can't find it by name; the failed step is still
    a Vision step, and used to send whatever capture was waiting."""
    import base64

    from row_bot.tools import image_gen_tool, vision_tool

    thread_id = f"{name}-shopping"
    _left_by_another_chat(vision)
    _in(thread_id, vision.screenshot)  # This conversation's earlier turn (or the app) left a capture and a picture.
    _in(thread_id, lambda: image_gen_tool._set_pending_image(base64.b64encode(b"earlier picture").decode()))
    looked: list[str] = []

    images, videos = _turn(monkeypatch, name, thread_id, made=lambda: looked.append(
        vision_tool._analyze_image("What size is shown?", file_path="screenshot-2026-12-11-152930.png")))

    assert "screenshot-2026-12-11-152930.png" in looked[0] and "Couldn't find" in looked[0]
    assert images == [] and videos == []


@pytest.mark.parametrize("name", ["telegram", "discord_channel", "slack", "whatsapp"])
def test_a_capture_from_an_earlier_turn_is_never_resent_in_a_later_turn_of_the_same_chat(monkeypatch, vision, name):
    import base64

    from row_bot.tools import image_gen_tool, video_gen_tool

    thread_id = f"{name}-shopping"

    def turn_one():  # Its tools leave a capture, a picture and a video its reply doesn't send (no media step).
        vision.screenshot()
        image_gen_tool._set_pending_image(base64.b64encode(b"turn one picture").decode())
        video_gen_tool._set_pending_video({"path": "turn-one.mp4"})

    first = _turn(monkeypatch, name, thread_id, made=turn_one, steps=())
    # Turn two's vision, image and video steps all fail: they make nothing.
    second = _turn(monkeypatch, name, thread_id)

    assert first == ([], []) and second == ([], [])


def test_a_plugin_channel_attaches_only_its_own_conversations_media(monkeypatch, vision, tmp_path):
    from row_bot.plugins import channel_runtime

    _left_by_another_chat(vision)
    monkeypatch.setattr(channel_runtime, "_save_channel_output", lambda data, name: f"{name}:{data.decode()}")

    other = channel_runtime._capture_generated_files(
        {"configurable": {"thread_id": "plugin-chat"}}, used_vision=True, used_image_gen=True, used_video_gen=True)
    own = channel_runtime._capture_generated_files(
        {"configurable": {"thread_id": OTHER}}, used_vision=True, used_image_gen=True, used_video_gen=True)

    assert other == []
    assert own == [f"vision.png:frame of {OTHER}", "generated-image.png:other chat's picture", "other-chat.mp4"]


def test_a_capture_made_outside_any_conversation_is_never_sent(monkeypatch, vision):
    from row_bot.channels.media_capture import grab_vision_capture

    vision.screenshot()  # No conversation: a Buddy look, a startup check.

    assert grab_vision_capture({"configurable": {"thread_id": ""}}) is None
    assert grab_vision_capture({"configurable": {"thread_id": "any-chat"}}) is None
