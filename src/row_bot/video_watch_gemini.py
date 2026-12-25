"""Gemini 3.8 Flash watches a video (5.6 W5), on the person's Google key.

Only the stretch asked about leaves the computer: it is cut here into a small MP4 (at most 720 high) and sent inline
when it is small enough, else uploaded with the Files API and deleted right after the answer, on every path; Google
would otherwise keep it up to 48 hours. A public YouTube link goes to Google as a link: Row-Bot downloads nothing.
Each video goes with ``processing: static`` (the asked fps, and for a link the asked start and end) at low
resolution, through the Interactions API with ``store: false``.

Prices (Google, from 1 Jan 2027): $1.50 per 1M input tokens, $7.50 per 1M output (thinking included). At low
resolution a frame is 66 tokens and sound 32 tokens a second: about 100 tokens a second at 1 fps. The cost is read
from the answer's usage when Google gives it, else estimated from what was sent (``estimate`` counts the same way).
A link's length isn't known here, so without usage its cost is only a floor: "at least $X".
On the free tier nothing is charged, but Google may use what is sent to improve its products.
"""

from __future__ import annotations

import base64
import logging
import math
import threading
from pathlib import Path
from typing import Any

from row_bot.video_watch_routes import NativeError, Watched, Watching, dollars

logger = logging.getLogger(__name__)

MODEL = "gemini-3.8-flash"
INPUT_PER_M, OUTPUT_PER_M = 1.50, 7.50
FRAME_TOKENS = 66  # Low resolution.
SOUND_TOKENS_A_SECOND = 32
# What a watch's words cost when Google reports no usage: the prompt sent and the answer read back.
PROMPT_TOKENS, ANSWER_TOKENS = 300, 200
MAX_FPS = 24.0
# Under Google's 20 MB a request once base64 (4/3) and the prompt are added.
INLINE_BYTES = 14 * 1024 * 1024
CLIP = "gemini-clip.mp4"
CUT_SECONDS = 900
UPLOAD_SECONDS = 300  # How long an upload may stay "processing" before Row-Bot gives up (and deletes it).
POLL_SECONDS = 2.0
REQUEST_MS = 300_000
STOPPED_DELETE_SECONDS = 5.0


def request_cost(input_tokens: int, output_tokens: int) -> float:
    return (input_tokens * INPUT_PER_M + output_tokens * OUTPUT_PER_M) / 1_000_000


def video_tokens(seconds: float, fps: float, sound: bool) -> int:
    return math.ceil(max(0.0, seconds) * (FRAME_TOKENS * fps + (SOUND_TOKENS_A_SECOND if sound else 0)))


def estimate(info: Any) -> float:
    """What watching all of *info*'s video once costs, as a watch Google reports no usage for is counted."""
    return request_cost(PROMPT_TOKENS + video_tokens(info.duration, 1.0, info.has_audio), ANSWER_TOKENS)


def _client() -> Any:
    from row_bot.providers.media import media_api_key
    from row_bot.providers.transports.google_gemini import google_media_client

    key = media_api_key("google")
    if not key:
        raise NativeError("the Google key isn't connected")
    return google_media_client(key, busy_retries=1, http_options={"timeout": REQUEST_MS})


def _refused(exc: Exception, *, link: bool = False) -> Exception:
    """A failed Google call in a few words, never a path or the key. Stop is no failure: it stays as it is."""
    import httpx

    if isinstance(exc, InterruptedError):
        return exc
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(code, int):
        if code in {401, 403}:
            return NativeError("Google didn't accept the key")
        if code == 429:
            return NativeError("Google is busy or the key's limit is reached; try again later")
        if code == 400 and link:
            return NativeError("Google couldn't watch that link; only public YouTube videos can be watched")
        said = " ".join(str(getattr(exc, "message", "") or "").split())[:160]
        return NativeError(f"Google refused it ({code}{': ' + said if said else ''})")
    if isinstance(exc, (httpx.HTTPError, OSError, TimeoutError)):
        return NativeError("Google couldn't be reached")
    logger.warning("Gemini's watch failed unexpectedly", exc_info=True)
    return NativeError("Google's answer couldn't be read")


def _offset(seconds: float) -> str:
    return f"{round(seconds, 3):g}s"


def _prompt(watching: Watching, start: float, end: float) -> str:
    from row_bot.video_editing import clock

    question = watching.question.strip() or "Describe what happens, in order, with times."
    if watching.link:
        where = f" Watch it from {clock(start)} to {clock(end)}." if end else (
            f" Watch it from {clock(start)}." if start else "")
        return f"Watch the YouTube video given.{where} Answer in plain words with times (m:ss).\nQuestion: {question}"
    info = watching.info
    sound = "with sound" if info.has_audio else "without sound"
    if start > 0 or end < info.duration:
        clip = (f"This clip is {clock(start)} to {clock(end)} of a {clock(info.duration)} video, {sound}. Give times "
                f"in the whole video: the clip's 0:00 is {clock(start)}.")
    else:
        clip = f"The video is {clock(info.duration)} long, {sound}."
    return f"{clip} Answer in plain words with times (m:ss).\nQuestion: {question}"


class _Watch:
    def __init__(self, watching: Watching, client: Any) -> None:
        self.watching, self.client = watching, client
        self.uploaded: Any = None
        self.deleted = False

    def run(self) -> Watched:
        """The answer; an upload is deleted on every path, and a delete that failed is said."""
        try:
            watched = self._run()
        except NativeError as exc:
            self._delete()
            if self.uploaded is not None and not self.deleted:
                raise NativeError(f"{exc}; Row-Bot couldn't delete the upload, which Google deletes within 48 "
                                  "hours") from None
            raise
        finally:
            self._delete()
        if self.uploaded is not None:
            watched.note = ("The upload was deleted from Google after the answer." if self.deleted else
                            "Row-Bot couldn't delete the upload from Google; Google deletes it within 48 hours.")
        return watched

    def _run(self) -> Watched:
        from row_bot.video_editing import clock

        watching = self.watching
        fps = min(MAX_FPS, watching.fps) if watching.fps > 0 else 0.0
        processing: dict[str, Any] = {"type": "static"}
        if fps:
            processing["fps"] = fps
        if watching.link:
            start, end, sound = max(0.0, watching.start), max(0.0, watching.end), True
            if end and end <= start:
                raise NativeError("That stretch is empty.")
            if start:
                processing["start_offset"] = _offset(start)
            if end:
                processing["end_offset"] = _offset(end)
            part: dict[str, Any] = {"type": "video", "uri": watching.link}
            what = f"{clock(start)}–{clock(end)}" if end else (f"from {clock(start)}" if start else "all of it")
        else:
            info = watching.info
            start = min(max(0.0, watching.start), info.duration)
            end = min(watching.end or info.duration, info.duration)
            if end <= start:
                raise NativeError(f"That stretch is empty; the video is {clock(info.duration)} long.")
            sound = bool(info.has_audio)
            part = self._clip(start, end, sound)
            what = f"{clock(start)}–{clock(end)}"
        part.update({"resolution": "low", "processing": processing})
        answer, cost, reported = self._ask(_prompt(watching, start, end), part, (end - start) if end else 0.0,
                                           fps or 1.0, sound)
        heard = "picture and sound" if sound else "picture"
        at_least = bool(watching.link) and not reported
        return Watched(answer=answer or "Gemini gave no answer.",
                       reads=[f"Watched {what} ({heard}) · {dollars(cost, at_least=at_least)}"], cost=cost,
                       at_least=at_least)

    def _clip(self, start: float, end: float, sound: bool) -> dict[str, Any]:
        """The stretch cut on this computer: inline when small, else uploaded (and deleted by ``run``)."""
        from row_bot import ffmpeg_runtime, video_watch
        from row_bot.video_editing import watch_clip_arguments

        watching = self.watching
        clip = watching.folder / CLIP
        clip.unlink(missing_ok=True)
        try:
            encoder = ffmpeg_runtime.h264_encoder(watching.ffmpeg)
            video_watch._run(watching.ffmpeg, watch_clip_arguments(watching.source, start, end - start, clip.name,
                                                                   encoder=encoder, sound=sound),
                             watching.folder, timeout=CUT_SECONDS)
            size = clip.stat().st_size
        except (video_watch.WatchError, ffmpeg_runtime.FfmpegError, OSError):
            raise NativeError("The stretch couldn't be cut on this computer; try a shorter one.") from None
        if not size:
            raise NativeError("The stretch couldn't be cut on this computer; try a shorter one.")
        if size <= INLINE_BYTES:
            return {"type": "video", "mime_type": "video/mp4", "data": base64.b64encode(clip.read_bytes()).decode()}
        self._upload(clip)
        return {"type": "video", "mime_type": "video/mp4", "uri": self.uploaded.uri}

    def _upload(self, clip: Path) -> None:
        """Up with the Files API, then wait until Google has taken it in; ``run`` deletes it whatever happens."""
        from row_bot.providers.transports.cancellable_http import sleep_until_stop

        try:
            self.uploaded = self.client.files.upload(file=str(clip), config={"mime_type": "video/mp4",
                                                                            "display_name": "row-bot-watch"})
        except Exception as exc:
            raise _refused(exc) from None
        waited = 0.0
        while True:
            state = str(getattr(self.uploaded.state, "name", self.uploaded.state) or "").upper()
            if "ACTIVE" in state:
                return
            if "FAILED" in state:
                raise NativeError("Google couldn't read the video")
            if waited >= UPLOAD_SECONDS:
                raise NativeError("Google took too long to take the video in; try a shorter stretch")
            sleep_until_stop(POLL_SECONDS)
            waited += POLL_SECONDS
            try:
                self.uploaded = self.client.files.get(name=self.uploaded.name)
            except Exception as exc:
                raise _refused(exc) from None

    def _delete(self) -> None:
        if self.uploaded is None or self.deleted:
            return
        from row_bot.cancellation import current_cancellation_scope

        def delete() -> None:
            try:
                self.client.files.delete(name=self.uploaded.name)
                self.deleted = True
            except Exception:
                logger.warning("Couldn't delete a watched video from Google's Files API", exc_info=True)

        # On a thread of its own, outside the run: Stop ends the run's requests, and this one must still be sent.
        # A stopped turn doesn't wait long for a Google that doesn't answer; the thread goes on.
        worker = threading.Thread(target=delete, name="gemini-watch-delete", daemon=True)
        worker.start()
        scope = current_cancellation_scope()
        worker.join(STOPPED_DELETE_SECONDS if scope is not None and scope.is_cancelled() else None)

    def _ask(self, prompt: str, part: dict[str, Any], seconds: float, fps: float,
             sound: bool) -> tuple[str, float, bool]:
        """The answer, its cost and whether Google reported it (else it is estimated from what was sent)."""
        try:
            response = self.client.interactions.create(model=MODEL, store=False,
                                                       input=[{"type": "text", "text": prompt}, part])
        except Exception as exc:
            raise _refused(exc, link=bool(self.watching.link)) from None
        answer = str(getattr(response, "output_text", "") or "").strip()
        usage = getattr(response, "usage", None)
        used_in = getattr(usage, "total_input_tokens", None)
        if isinstance(used_in, int):
            used_out = sum(value for value in (getattr(usage, "total_output_tokens", None),
                                               getattr(usage, "total_thought_tokens", None))
                           if isinstance(value, int))
            return answer, request_cost(used_in, used_out), True
        # No usage: what was sent and a short answer, as ``estimate`` counts it.
        return answer, request_cost(PROMPT_TOKENS + video_tokens(seconds, fps, sound), ANSWER_TOKENS), False


def watch(watching: Watching, client: Any = None) -> Watched:
    """Gemini answers *watching*'s question from the stretch asked about, or from a YouTube link."""
    return _Watch(watching, client or _client()).run()
