"""The picture a model that sees images gets with each browser or computer action.

A browser action's result is text (the page outline), and so is a computer
action's (the window and its controls). For a chat model that can see images,
the action also keeps a picture (the page with protected fields covered, or
the window); the model's next call gets it as one extra message right after
the action's result. The picture lives only in memory, is never saved to the
conversation, and only the latest one is sent, so earlier pictures never
cost tokens again.

A video watched with watch_video (5.6 W2) gives frames the same way, but per
tool call: each call's frames go with its own result, so calls made side by
side each keep theirs, and they too are sent only right after that result.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator
from contextlib import contextmanager
import contextvars
from dataclasses import dataclass
import logging
import threading
from typing import Any

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()


_BROWSER_CAPTION = "The browser page after that action (password and card fields are covered)."


@dataclass
class _Picture:
    jpeg: bytes
    caption: str = _BROWSER_CAPTION
    call: str = ""  # The tool call it was bound to, once a model call saw it.


_PICTURES: dict[str, _Picture] = {}

# Frames a tool call shows (watch_video): gathered while the call runs, then kept by thread and call id.
_SHOWN: contextvars.ContextVar[list[tuple[bytes, str]] | None] = contextvars.ContextVar("row_bot_shown_frames",
                                                                                         default=None)
_FRAMES: dict[str, dict[str, list[tuple[bytes, str]]]] = {}


def model_sees_images(model: str | None = None) -> bool:
    """Whether the chat model is known to take images (unknown counts as no: text only)."""

    if model is None:
        try:
            from row_bot import models

            model = str(models._active_model_override.get() or models.get_current_model() or "")
        except Exception:
            return False
    model = str(model or "").strip()
    if not model:
        return False
    try:
        from row_bot.providers.selection import parse_model_ref

        parsed = parse_model_ref(model)
        provider, model_id = parsed if parsed else ("", model)
        from row_bot.providers.capabilities import snapshot_supports_surface

        if not provider or provider in {"local", "ollama"}:
            from row_bot.providers.capability_resolution import ollama_vision_snapshot

            return bool(snapshot_supports_surface(ollama_vision_snapshot(model_id), "vision"))
        from row_bot.providers.capability_resolution import resolve_capability_snapshot

        snapshot = resolve_capability_snapshot(provider, model_id)
        if not snapshot or not snapshot_supports_surface(snapshot, "vision"):
            return False
        from row_bot.vision import vision_model_compatibility

        return bool(vision_model_compatibility(model).get("usable"))
    except Exception:
        logger.debug("Could not tell whether the chat model sees images", exc_info=True)
        return False


def keep(thread_id: str, jpeg: bytes | None, *, caption: str = _BROWSER_CAPTION) -> None:
    """Keep the picture after one browser or computer action (it replaces the previous one)."""

    with _LOCK:
        if jpeg:
            _PICTURES[str(thread_id)] = _Picture(bytes(jpeg), str(caption))
        else:
            _PICTURES.pop(str(thread_id), None)


def forget(thread_id: str) -> None:
    with _LOCK:
        _PICTURES.pop(str(thread_id), None)
        _FRAMES.pop(str(thread_id), None)


@contextmanager
def collect_frames() -> Iterator[list[tuple[bytes, str]]]:
    """Gather the frames one tool call shows with :func:`show_frames`, for :func:`keep_frames`."""

    shown: list[tuple[bytes, str]] = []
    token = _SHOWN.set(shown)
    try:
        yield shown
    finally:
        _SHOWN.reset(token)


def show_frames(frames: list[tuple[bytes, str]]) -> bool:
    """Show *frames* (JPEG, caption) to the chat model right after this tool call's result.

    False when no tool call of a chat is running to show them with (nothing is kept).
    """

    shown = _SHOWN.get()
    if shown is None:
        return False
    shown.extend((bytes(jpeg), str(caption)) for jpeg, caption in frames)
    return True


def keep_frames(thread_id: str, call_id: str, frames: list[tuple[bytes, str]]) -> None:
    """Keep the frames tool call *call_id* showed, for the model call right after its result."""

    if not frames or not call_id:
        return
    with _LOCK:
        _FRAMES.setdefault(str(thread_id), {})[str(call_id)] = list(frames)


def _trailing_calls(messages: list[Any]) -> list[str]:
    """The call ids of the tool results that end *messages*, in order."""
    from langchain_core.messages import ToolMessage

    calls: list[str] = []
    for message in reversed(messages):
        if not isinstance(message, ToolMessage):
            break
        calls.append(str(getattr(message, "tool_call_id", "") or ""))
    return calls[::-1]


def with_page_picture(messages: list[Any], thread_id: str, *, model: str | None = None) -> list[Any]:
    """*messages* with what the tool results that end them showed, for a model that sees images.

    The frames each of those results showed (watch_video), in order, then the latest picture after the browser
    or computer action that took it, when the last message is that action's result. A retried call gets them
    again; frames of results no longer at the end are dropped. Otherwise *messages* unchanged.
    """

    if not messages:
        return messages
    from langchain_core.messages import HumanMessage

    calls = _trailing_calls(messages)
    if not calls:
        return messages
    call = calls[-1]
    framed: list[tuple[bytes, str]] = []
    with _LOCK:
        kept = _FRAMES.get(str(thread_id))
        if kept:
            for stale in [known for known in kept if known not in calls]:
                kept.pop(stale)
            for each in calls:
                framed.extend(kept.get(each, ()))
        picture = _PICTURES.get(str(thread_id))
        if picture is not None and call:
            if not picture.call:
                picture.call = call
            if picture.call != call:
                picture = None
        else:
            picture = None
        jpeg, caption = (picture.jpeg, picture.caption) if picture is not None else (b"", "")
    if not (framed or jpeg) or not model_sees_images(model):
        return messages
    parts: list[dict[str, Any]] = []
    for frame, label in framed:
        parts.extend(_image_parts(frame, label))
    if jpeg:
        parts.extend(_image_parts(jpeg, caption))
    return [*messages, HumanMessage(content=parts, additional_kwargs={"ephemeral": True})]


def _image_parts(jpeg: bytes, caption: str) -> list[dict[str, Any]]:
    encoded = base64.b64encode(jpeg).decode("ascii")
    return [{"type": "text", "text": caption},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}]
