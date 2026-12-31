"""watch_video (5.6 W2): watch a stretch of a video, its frames at a chosen rate and what's said then.

The frames go to the chat model itself, right after the result, when Vision is "Same as chat model" and the chat
model sees images (decision D1); otherwise the chosen Vision model looks for the model, with its question, and
answers in words. Frames are shown once and never kept in the conversation, like a browser or computer picture.
The core (frame plan, cache, transcript in chunks) is ``video_watch``.
"""

from __future__ import annotations

import logging
import shutil
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# The window the frame caps assume when the chat model's can't be read, and for the Vision model's one look
# (8 pictures, or two sheets of 12).
DEFAULT_WINDOW = 32_768
VISION_ROUTE_WINDOW = 32_768
# Chats where the person said No to the speech model: later watches there don't ask again.
_SPEECH_DECLINED: set[str] = set()
# Chats already told of a native route that would help (D4): the line goes once a chat.
_OFFERED: set[str] = set()

DESCRIPTION = ("Watch a video from start to end (seconds) at fps: frames with times, and what's said. "
               "First without times for an overview, then the moments that matter, closer.")


class WatchVideoInput(BaseModel):
    video: str = Field(description="Chat file name, workspace path, rec-… or edit-….")
    start: float = 0
    end: float = Field(default=0, description="0: to the end.")
    fps: float = Field(default=0, description="0: as many as fit. Raise it for brief or fast moments.")
    question: str = Field(default="", description="What to look for, only when another model looks for you.")


def _chat_window() -> int:
    try:
        from row_bot import models

        return int(models.get_context_size(allow_probe=False) or DEFAULT_WINDOW)
    except Exception:
        logger.debug("The chat model's window couldn't be read", exc_info=True)
        return DEFAULT_WINDOW


def _chat_model_sees() -> bool:
    """Decision D1: the frames go to the chat model when Vision follows it and it sees images."""
    from row_bot.browser.model_view import model_sees_images
    from row_bot.vision_runtime import get_vision_service

    return not get_vision_service().model and model_sees_images()


def watch_video(video: str, start: float = 0, end: float = 0, fps: float = 0, question: str = "") -> str:
    from row_bot import ffmpeg_runtime, video_watch, video_watch_routes
    from row_bot.browser import model_view
    from row_bot.data_paths import get_row_bot_data_dir
    from row_bot.media_sources import SourceError, resolve
    from row_bot.tool_outputs import current_thread_id
    from row_bot.tools.approval_gate import with_approval
    from row_bot.vision_runtime import get_vision_service

    service = get_vision_service()
    native, why = video_watch_routes.for_this_watch()
    note = f"{why}: Row-Bot's frames were used." if why else ""
    # A native route sees for itself: only Vision switched off stops it. Otherwise said before anything is gathered.
    problem = service.cannot_see() if native is None or not service.enabled else ""
    if problem:
        return f"Couldn't watch the video: {problem}"
    chat_route = native is None and _chat_model_sees()
    if video_watch_routes.is_youtube(str(video)):
        if native is not None and native.links:  # Watched by the route as a link (D7): nothing is downloaded.
            return _native_link(native, str(video).strip(), start, end, fps, question)
        chosen = video_watch_routes.chosen()
        if why and chosen is not None and chosen.links:
            return f"{why}. A YouTube link isn't downloaded, so it wasn't watched."
        offer = _offer(link=True)
        return "watch_video needs a video file; a YouTube link isn't downloaded." + (f"\n{offer}" if offer else "")
    try:
        found = [entry for entry in resolve(str(video), str(current_thread_id() or "")) if entry.kind == "video"]
    except SourceError as exc:
        return str(exc)
    if len(found) != 1:
        return (f"No video is named {video!r}." if not found else
                f"{video!r} names {len(found)} videos; watch one at a time.")
    media = found[0]
    ffmpeg, line = ffmpeg_runtime.ensure("frames", "watch_video")
    if ffmpeg is None:
        return line
    folder = get_row_bot_data_dir() / "video-watch" / "work" / uuid.uuid4().hex
    folder.mkdir(parents=True, exist_ok=True)
    try:
        result = _watch(ffmpeg, media, folder, start, end, fps, question, chat_route, service, native)
    except (SourceError, video_watch.WatchError) as exc:
        result = str(exc)
    except video_watch_routes.NativeError as exc:
        spent = f" ({video_watch_routes.dollars(exc.cost)} was used)" if exc.cost else ""
        note = f"{native.label} couldn't watch it: {exc}{spent}."
        problem = service.cannot_see()
        chat_route = not problem and _chat_model_sees()
        try:
            result = (f"Couldn't watch it with Row-Bot's frames either: {problem}" if problem else
                      _watch(ffmpeg, media, folder, start, end, fps, question, chat_route, service, None))
            note += "" if problem else " Row-Bot's frames were used instead."
        except (SourceError, video_watch.WatchError) as again:
            result = str(again)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if chat_route and isinstance(result, tuple):
        text, frames = result
        if not model_view.show_frames(frames):
            text += "\nThe frames can't be shown here; nothing was seen."
        result = text
    if note and isinstance(result, str):
        result = f"{note}\n{result}"
    return with_approval(line, result) if line else result


def _offer(**why: Any) -> str:
    """The suggestion line for a native route that would help, once a chat (D4); "" when none would."""
    from row_bot import video_watch_routes
    from row_bot.tool_outputs import current_thread_id

    line = video_watch_routes.suggestion(**why)
    chat = str(current_thread_id() or "")
    if not line or chat in _OFFERED:
        return ""
    _OFFERED.add(chat)
    return line


def _native(route: Any, ffmpeg: Any, path: str, folder: Path, key: str, media: Any, info: Any, start: float,
            end: float, fps: float, question: str) -> str:
    from row_bot import video_watch_routes
    from row_bot.video_editing import clock

    watched = route.watch(video_watch_routes.Watching(ffmpeg, path, folder, key, media.label, info, start, end,
                                                      question, fps=fps))
    return _watched(route, watched, f"{media.label} ({clock(info.duration)}, {info.width}×{info.height}, "
                                    f"{'with sound' if info.has_audio else 'no sound'})", sound=info.has_audio)


def _native_link(route: Any, link: str, start: float, end: float, fps: float, question: str) -> str:
    """A public YouTube link watched by the route itself (D7): Row-Bot downloads nothing, so nothing else can watch
    it when the route can't."""
    from row_bot import video_watch_routes

    try:
        watched = route.watch(video_watch_routes.Watching(None, link, Path(), "", link, None, start, end, question,
                                                          fps=fps, link=link))
    except video_watch_routes.NativeError as exc:
        spent = f" ({video_watch_routes.dollars(exc.cost)} was used)" if exc.cost else ""
        return (f"{route.label} couldn't watch the link: {exc}{spent}. A YouTube link isn't downloaded, so it "
                "wasn't watched.")
    return _watched(route, watched, "the YouTube link")  # No URL: the activity row's summary drops links.


def _watched(route: Any, watched: Any, what: str, *, sound: bool = False) -> str:
    count = len(watched.reads)
    lines = [f"{route.short} watched {what}: {count} read{'s' if count != 1 else ''}, "
             f"{route.costs(watched.cost, at_least=watched.at_least)}, sent to {route.company}.",
             *(f"{route.short} {read[0].lower()}{read[1:]}" for read in watched.reads)]
    if watched.note:
        lines.append(watched.note)
    if not route.hears:  # Pictures only (the ChatGPT plan): what was said or played in it wasn't heard.
        if sound:
            lines.append("Its sound wasn't used, so nothing in it was heard.")
        lines.append(f"What it saw: {watched.answer}")
    else:
        lines.append(f"What it saw and heard: {watched.answer}")
    return "\n".join(lines)


def _watch(ffmpeg: Any, media: Any, folder: Path, start: float, end: float, fps: float, question: str,
           chat_route: bool, service: Any, native: Any = None) -> str | tuple[str, list[tuple[bytes, str]]]:
    from row_bot import video_check, video_watch, video_watch_routes
    from row_bot.media_sources import SourceError
    from row_bot.video_editing import EditError, clock
    from row_bot.video_edits import probe_video

    if media.ref:
        source = folder / "video.mp4"
        if not source.is_file():
            source.write_bytes(media.read_bytes())  # A chat file: copied in once for this watch.
        path, heard_from = source.name, (source, b"", "")
    else:
        path, heard_from = str(media.path), (Path(media.path), b"", "")
    try:
        info = probe_video(ffmpeg, path, folder)
    except EditError as exc:
        raise SourceError(f"{media.label}: {exc}") from None
    if not info.duration:
        raise SourceError(f"{media.label} has no length ffmpeg can read.")
    key = video_watch.video_key(media)
    if native is not None:
        answer = _native(native, ffmpeg, path, folder, key, media, info, start, end, fps, question)
        measured = video_check.watched(ffmpeg, path, folder, key, info, start, end)
        return f"{answer}\n{measured}" if measured else answer
    window = _chat_window() if chat_route else VISION_ROUTE_WINDOW
    watch = video_watch.plan(info.duration, start, end, fps, window)
    taken = video_watch.frames(ffmpeg, path, key, watch, label=media.label, folder=folder)
    pictures = _sheets(taken) if watch.sheets else taken
    lines, note = _speech(key, heard_from, watch, info)
    rate = f"{watch.fps:g} fps" + (f" ({watch.lowered})" if watch.lowered else "")
    shown = (f"{len(taken)} frames on {len(pictures)} contact sheets of up to {video_watch.SHEET_TILES}"
             if watch.sheets else f"{len(taken)} frame{'s' if len(taken) != 1 else ''}")
    head = (f"Watched {media.label} ({clock(info.duration)}, {info.width}×{info.height}, "
            f"{'with sound' if info.has_audio else 'no sound'}) from {clock(watch.start)} to {clock(watch.end)} "
            f"at {rate}: {shown}")
    said = _said(lines, note, info.has_audio)
    measured = video_check.watched(ffmpeg, path, folder, key, info, watch.start, watch.end)
    said += f"\n{measured}" if measured else ""
    offer = _offer(sound=info.has_audio, long=info.duration >= video_watch_routes.LONG_SECONDS, info=info)
    said += f"\n{offer}" if offer else ""
    if chat_route:
        return (f"{head}, shown next; they aren't kept, so note what you need.\n{said}", pictures)
    answer = service.analyze_many(pictures, (question or "Describe what happens, in order, with times.")
                                  + "\nEach picture's caption gives its time in the video.")
    return f"{head}, looked at by the Vision model.\n{said}\nWhat it saw: {answer}"


def _speech(key: str, heard_from: tuple[Path | None, bytes, str], watch: Any, info: Any) -> tuple[list[str], str]:
    from row_bot import video_watch

    if not info.has_audio:
        return [], ""
    from row_bot.tool_outputs import current_thread_id
    from row_bot.refusals import BLOCKED_PREFIX
    from row_bot.tools.sound_tool import speech_model_consent
    from row_bot.voice import get_voice_service

    chat = str(current_thread_id() or "")
    if chat in _SPEECH_DECLINED and not get_voice_service().whisper_model_available():
        return [], video_watch.NOT_TRANSCRIBED  # One "No" a chat: a closer look doesn't ask again.
    refusal, _line = speech_model_consent("watch_video", "To hear what's said in videos")
    if refusal:
        if not refusal.startswith(BLOCKED_PREFIX):
            _SPEECH_DECLINED.add(chat)
        return [], video_watch.NOT_TRANSCRIBED
    return video_watch.transcript(key, heard_from, watch.start, watch.end, info.duration)


def _said(lines: list[str], note: str, has_audio: bool) -> str:
    from row_bot import video_watch

    if not has_audio:
        return "The video has no sound."
    if lines:
        return "\n".join(["Speech in this stretch (local transcript):", *lines, video_watch.SOUNDS_NOT_HEARD])
    return f"{note} {video_watch.SOUNDS_NOT_HEARD}"


def _sheets(taken: list[tuple[bytes, str]]) -> list[tuple[bytes, str]]:
    from row_bot import video_watch
    from row_bot.contact_sheet import SheetError, make_sheet

    sheets: list[tuple[bytes, str]] = []
    size = video_watch.SHEET_TILES
    for first in range(0, len(taken), size):
        group = taken[first:first + size]
        try:
            sheet, _tiles = make_sheet(group, width=video_watch.SHEET_WIDTH)
        except SheetError as exc:
            raise video_watch.WatchError(str(exc)) from None
        sheets.append((sheet, f"Contact sheet: {group[0][1]} to {group[-1][1].rsplit(' at ', 1)[-1]}, in reading "
                              "order, each tile captioned with its time"))
    return sheets
