"""
Shared media-capture helpers for all channel adapters.

Hands a chat-app reply the vision frame and every picture and clip its own turn's tools made, in order, so every
channel can attach them (at most ten of each: each goes as its own message). Each is kept under the conversation that made it, and a reply takes only its own
conversation's (R17): another chat's picture, a workflow's or one made outside any chat is never sent.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def _thread_id(config: dict | None) -> str:
    """The conversation a channel turn runs in, from its run config; "" when it names none."""
    return str(((config or {}).get("configurable") or {}).get("thread_id") or "")


def forget_earlier_media(config: dict | None) -> None:
    """At a channel turn's start: drop what this conversation's earlier turns left, so its reply sends only what
    this turn makes, and a failed vision step sends nothing (R17)."""
    grab_vision_capture(config)
    grab_generated_images(config)
    grab_generated_videos(config)


def left_out_note(config: dict | None) -> str:
    """One plain line when this turn made more pictures or clips than its reply carries, else "" (R17)."""
    thread_id = _thread_id(config)
    if not thread_id:
        return ""
    from row_bot.tool_outputs import ConversationLists
    from row_bot.tools.image_gen_tool import made_images_left_out
    from row_bot.tools.video_gen_tool import made_videos_left_out

    pictures, clips = made_images_left_out(thread_id), made_videos_left_out(thread_id)
    counted = [f"{count} more {noun}{'' if count == 1 else 's'}"
               for count, noun in ((pictures, "picture"), (clips, "clip")) if count]
    if not counted:
        return ""
    verb = "was" if pictures + clips == 1 else "were"
    # The rest go with send_file, which reaches the same chat apps (F15).
    return (f"\n\n{' and '.join(counted)} {verb} made but not sent (a chat-app reply carries "
            f"{ConversationLists.MOST} of each at most). Ask and I'll send the rest.")


def note_left_out(config: dict | None, answer: list[str], event_queue=None) -> None:
    """End a chat-app turn's text with ``left_out_note``, streamed too, when there is one."""
    note = left_out_note(config)
    if note:
        answer.append(note)
        if event_queue is not None:
            event_queue.put(("token", note))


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


def grab_generated_images(config: dict | None) -> list[bytes]:
    """Every picture this conversation's turn made, as raw bytes, oldest first; [] when none (R17)."""
    thread_id = _thread_id(config)
    if not thread_id:
        return []
    import base64
    from row_bot.tools.image_gen_tool import take_made_images

    pictures = []
    for encoded in take_made_images(thread_id):
        try:
            pictures.append(base64.b64decode(encoded))
        except Exception:
            log.debug("A made picture couldn't be read for a chat app's reply", exc_info=True)
    return pictures


def grab_generated_videos(config: dict | None) -> list[str]:
    """The saved file path of every clip this conversation's turn made, oldest first; [] when none (R17)."""
    thread_id = _thread_id(config)
    if not thread_id:
        return []
    from row_bot.tools.video_gen_tool import take_made_videos

    return [clip["path"] for clip in take_made_videos(thread_id) if isinstance(clip, dict) and clip.get("path")]
