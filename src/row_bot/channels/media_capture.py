"""
Shared media-capture helpers for all channel adapters.

Hands a chat-app reply the vision frame, generated image or generated video its own turn's tools made, so every
channel can attach them. Each is kept under the conversation that made it, and a reply takes only its own
conversation's (R17): another chat's picture, a workflow's or one made outside any chat is never sent.
"""

from __future__ import annotations


def _thread_id(config: dict | None) -> str:
    """The conversation a channel turn runs in, from its run config; "" when it names none."""
    return str(((config or {}).get("configurable") or {}).get("thread_id") or "")


def forget_earlier_media(config: dict | None) -> None:
    """At a channel turn's start: drop what this conversation's earlier turns left, so its reply sends only what
    this turn makes, and a failed vision step sends nothing (R17)."""
    grab_vision_capture(config)
    grab_generated_image(config)
    grab_generated_video(config)


def grab_vision_capture(config: dict | None) -> bytes | None:
    """The frame this conversation's vision tool last looked at, if any."""
    thread_id = _thread_id(config)
    if not thread_id:
        return None
    try:
        from row_bot.tools.vision_tool import _get_vision_service
        svc = _get_vision_service()
        return svc.captures.take(thread_id) if svc else None
    except Exception:
        return None


def grab_generated_image(config: dict | None) -> bytes | None:
    """The image this conversation's image tool last made, as raw bytes, if any."""
    thread_id = _thread_id(config)
    if not thread_id:
        return None
    try:
        import base64
        from row_bot.tools.image_gen_tool import get_and_clear_last_image
        b64 = get_and_clear_last_image(thread_id)
        if b64:
            return base64.b64decode(b64)
    except Exception:
        pass
    return None


def grab_generated_video(config: dict | None) -> str | None:
    """The saved file path of the video this conversation's video tool last made, if any."""
    thread_id = _thread_id(config)
    if not thread_id:
        return None
    try:
        from row_bot.tools.video_gen_tool import get_and_clear_last_video
        vid = get_and_clear_last_video(thread_id)
        if vid and vid.get("path"):
            return vid["path"]
    except Exception:
        pass
    return None
