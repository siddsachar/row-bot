"""GPT-6.3 Astra watches a video in client mode (5.6 W4), on the person's OpenAI key.

The video stays on this computer. Astra asks for stretches (``video_read_call``: start, end, frames at a rate and
size, sound) and Row-Bot answers each one here: frames through ``video_watch``'s cache, sound as 16 kHz WAV. Every
request is stateless (``store: false``, with ``reasoning.encrypted_content`` included, so the loop replays Astra's
own output); nothing is kept by OpenAI as a response. A read that can't be answered goes back as a short reason,
never a path. At most ``MAX_READS`` reads a question: past that Astra is told to answer from what it has.

Prices (OpenAI, Dec 2026): $8 per 1M input tokens and $40 per 1M output; a request above 272,000 input tokens is
billed whole at $16 and $60. A 768×432 frame is about 404 tokens, sound 20 tokens a second. The cost of each request
is read from its ``usage`` when OpenAI gives it, else estimated from what was sent, replayed reads included.

On the ChatGPT plan (W8) the same loop runs on OpenAI's official sign-in (C1's ``chatgpt_siwc_responses``, which
keeps that route's rules), pictures only: the route takes no video or sound. Astra asks for still pictures with a
``read_frames`` function, and each read comes back as images in the person's turn, taken just as a key read's frames
are. Nothing is charged; the plan's limits apply.
"""

from __future__ import annotations

import base64
import logging
import math
import uuid
from collections.abc import Callable
from typing import Any

from row_bot.video_watch_routes import PLAN_PRICE, NativeError, Watched, Watching, dollars

logger = logging.getLogger(__name__)

MODEL = "gpt-6.3-astra"
URL = "https://api.openai.com/v1/responses"
VIDEO_ID = "video"
MAX_READS = 12
# A loop that only asks for the video's facts still ends.
MAX_REQUESTS = MAX_READS + 4
REQUEST_SECONDS = 300
INPUT_PER_M, OUTPUT_PER_M = 8.0, 40.0
LONG_INPUT_PER_M, LONG_OUTPUT_PER_M = 16.0, 60.0
LONG_REQUEST = 272_000
FRAME_PIXELS, FRAME_TOKENS = 768 * 432, 404
SOUND_TOKENS_A_SECOND = 20
DEFAULT_WIDTH = 768
MAX_WIDTH = 1568
MAX_FRAMES_A_READ = 240
SOUND_BYTES_A_SECOND = 32_000  # 16 kHz mono 16-bit.
MAX_SOUND_BYTES = 60 * 1024 * 1024  # Under OpenAI's 64 MiB of decoded sound.
MAX_INLINE_BYTES = 480 * 1024 * 1024  # Under its 512 MiB of inline data a request, replays included.
# What a request's words cost when OpenAI reports no usage: the prompt sent and the words (or reasoning) back.
PROMPT_TOKENS, ANSWER_TOKENS = 300, 200
# On the plan the question goes as the person's message; these are the route's instructions.
PLAN_INSTRUCTIONS = ("Answer the question about a video you can't play. Look at the stretches you need with "
                     "read_frames, which gives still pictures and no sound, then answer.")
READ_FRAMES: dict[str, Any] = {
    "type": "function", "name": "read_frames",
    "description": "Still pictures of a stretch of the video, each after its time; no sound.",
    "parameters": {"type": "object", "properties": {
        "start_seconds": {"type": "number"}, "end_seconds": {"type": "number"},
        "fps": {"type": "number", "description": "Pictures a second (default 1)."},
        "width": {"type": "integer", "description": f"Picture width in pixels (default {DEFAULT_WIDTH})."},
        "crop": {"type": "object", "description": "A closer look: x, y, width, height in the video's pixels.",
                 "properties": {key: {"type": "integer"} for key in ("x", "y", "width", "height")}},
    }, "required": ["start_seconds", "end_seconds"]},
}

Transport = Callable[[dict[str, Any]], dict[str, Any]]


def request_cost(input_tokens: int, output_tokens: int) -> float:
    """Dollars for one request: above 272,000 input tokens the whole request is billed at the long rate."""
    long = input_tokens > LONG_REQUEST
    return (input_tokens * (LONG_INPUT_PER_M if long else INPUT_PER_M)
            + output_tokens * (LONG_OUTPUT_PER_M if long else OUTPUT_PER_M)) / 1_000_000


def frame_tokens(width: int, height: int) -> int:
    return max(1, math.ceil(width * height * FRAME_TOKENS / FRAME_PIXELS))


def estimate(info: Any) -> float:
    """What watching all of *info*'s video once costs, as a watch OpenAI reports no usage for is counted: Astra reads
    it at 1 fps, 768 wide, with its sound, at most ``MAX_FRAMES_A_READ`` seconds a read, each request replaying the
    reads before it, then answers."""
    wide, high = max(1, info.width), max(1, info.height)
    shown = min(DEFAULT_WIDTH, wide)
    sent, cost, start = PROMPT_TOKENS, 0.0, 0.0
    while start < info.duration:
        cost += request_cost(sent, ANSWER_TOKENS)
        end = min(info.duration, start + MAX_FRAMES_A_READ)
        sent += math.ceil((end - start) - 1e-9) * frame_tokens(shown, round(high * shown / wide))
        sent += math.ceil((end - start) * SOUND_TOKENS_A_SECOND) if info.has_audio else 0
        start = end
    return cost + request_cost(sent, ANSWER_TOKENS)


def _post(body: dict[str, Any]) -> dict[str, Any]:
    """One Responses request on the person's OpenAI key; failures in a few words."""
    import httpx

    from row_bot.providers.media import media_api_key, media_error_text, media_request

    key = media_api_key("openai")
    if not key:
        raise NativeError("the OpenAI key isn't connected")
    try:
        response = media_request("POST", URL, json=body, timeout=REQUEST_SECONDS,
                                 headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError:
        raise NativeError("OpenAI couldn't be reached") from None
    if response.status_code in {401, 403}:
        raise NativeError("OpenAI didn't accept the key")
    if response.status_code == 429:
        raise NativeError("OpenAI is busy or the key's limit is reached; try again later")
    if response.status_code >= 400:
        raise NativeError(f"OpenAI refused it ({response.status_code}: {media_error_text(response)[:160]})")
    try:
        return response.json()
    except ValueError:
        raise NativeError("OpenAI's answer couldn't be read") from None


def _plan_transport() -> Transport:
    """Requests on the person's official ChatGPT sign-in, one session for the whole question; failures in a few
    words."""
    session = str(uuid.uuid4())

    def post(body: dict[str, Any]) -> dict[str, Any]:
        import httpx

        from row_bot.providers import chatgpt_siwc as siwc
        from row_bot.providers.transports.chatgpt_siwc_responses import responses_output
        from row_bot.providers.transports.codex_responses import CodexBusyError

        said = {siwc.USAGE_LIMIT: "the ChatGPT plan's usage limit is reached; try again later",
                siwc.SIGN_IN_AGAIN: "the official ChatGPT sign-in ended; sign in again in Models",
                siwc.PLAN_USAGE_OFF: "plan usage wasn't allowed at sign-in; sign in again in Models",
                siwc.NOT_ELIGIBLE: "OpenAI says this account can't use its plan in other apps"}
        try:
            return responses_output(model=body["model"], instructions=PLAN_INSTRUCTIONS, items=body["input"],
                                    tools=body["tools"], session=session, timeout=REQUEST_SECONDS)
        except (httpx.HTTPError, CodexBusyError):
            raise NativeError("ChatGPT couldn't be reached or is busy; try again later") from None
        except RuntimeError as exc:
            if str(exc) in said:
                raise NativeError(said[str(exc)]) from None
            logger.warning("The ChatGPT plan refused a watch: %s", exc)
            raise NativeError("ChatGPT refused it") from None

    return post


def _prompt(watching: Watching, *, pictures: bool = False) -> str:
    from row_bot.video_editing import clock

    info = watching.info
    heard = "with sound" if info.has_audio else "without sound"
    if pictures:
        heard = "seen here only as still pictures you ask for with read_frames, without its sound"
    where = ""
    if watching.start or watching.end:
        where = (f" Look from {clock(watching.start)} to {clock(watching.end or info.duration)} first; read other "
                 "stretches only if the question needs them.")
    question = watching.question.strip() or "Describe what happens, in order, with times."
    return (f"The video is {clock(info.duration)} long, {info.width}×{info.height}, "
            f"{heard}.{where} Read only what the question needs. "
            f"Answer in plain words with times (m:ss).\nQuestion: {question}")


class _Loop:
    """Astra on the person's key: it reads the video itself (``video_read``), frames and sound."""

    plan = False
    tools: list[dict[str, Any]] = [{"type": "video_read", "execution": "client"}]

    def __init__(self, watching: Watching, transport: Transport) -> None:
        self.watching, self.transport = watching, transport
        self.reads: list[str] = []
        self.asked = 0
        self.cost = 0.0
        self.sent_tokens = 0  # Estimated input of the next request: the prompt and every read so far.
        self.inline_bytes = 0

    # ── One read ──────────────────────────────────────────────────────────────

    def answer(self, call: dict[str, Any]) -> list[dict[str, Any]]:
        output: Any
        try:
            output = self._read(call)
        except NativeError as exc:
            output = str(exc)
        return [self._said(call, output)]

    @staticmethod
    def _said(call: dict[str, Any], output: Any) -> dict[str, Any]:
        return {"type": "video_read_call_output", "call_id": call.get("call_id"), "execution": "client",
                "status": "completed", "output": output}

    def _first_input(self, prompt: str) -> list[dict[str, Any]]:
        return [{"role": "user", "content": [
            {"type": "input_text", "text": prompt},
            {"type": "input_video_reference", "execution": "client", "video_id": VIDEO_ID}]}]

    def _calls(self, items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """(reads, facts): what Astra asked for in this response."""
        return ([item for item in items if item.get("type") == "video_read_call"],
                [item for item in items if item.get("type") == "video_metadata_call"])

    @staticmethod
    def _in_order(answers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return answers

    def _read(self, call: dict[str, Any]) -> dict[str, Any]:
        from row_bot import video_watch
        from row_bot.video_editing import clock

        info = self.watching.info
        start = min(max(0.0, _number(call.get("start_seconds"), 0.0)), info.duration)
        end = min(_number(call.get("end_seconds"), info.duration), info.duration)
        if end <= start:
            raise NativeError(f"That stretch is empty; the video is {clock(info.duration)} long.")
        modalities = [str(part) for part in call.get("modalities") or ["frames"]]
        frames = call.get("frames") if isinstance(call.get("frames"), dict) else {}
        fps = _number(frames.get("fps"), 1.0)
        size = frames.get("size") if isinstance(frames.get("size"), dict) else {}
        width = int(min(MAX_WIDTH, max(64, _number(size.get("width"), DEFAULT_WIDTH))))
        crop = _crop(frames.get("crop"), info)
        output: dict[str, Any] = {}
        tokens, parts, added = 0, [], 0
        if "frames" in modalities:
            if fps <= 0:
                raise NativeError("Ask for frames at a rate above 0.")
            count = math.ceil((end - start) * fps - 1e-9)
            if count > MAX_FRAMES_A_READ:
                raise NativeError(f"That's {count} frames, too many for one read; try a shorter stretch or a "
                                  "lower fps.")
            times = [round(start + index / fps, 3) for index in range(count)]
            try:
                taken = video_watch.timed_frames(self.watching.ffmpeg, self.watching.source, self.watching.key,
                                                 times, width, folder=self.watching.folder, crop=crop)
            except video_watch.WatchError:
                taken = []
            if not taken:
                raise NativeError("Those frames couldn't be taken; try a shorter stretch.")
            output["frames"] = [{"timestamp_seconds": moment,
                                 "image_url": "data:image/jpeg;base64," + base64.b64encode(picture).decode()}
                                for moment, picture in taken]
            added += sum(len(picture) for _moment, picture in taken)
            wide, high = (crop[2], crop[3]) if crop else (max(1, info.width), max(1, info.height))
            shown = min(width, wide)
            tokens += len(taken) * frame_tokens(shown, round(high * shown / wide))
            parts.append(f"frames at {fps:g} fps")
        if "audio" in modalities and info.has_audio:
            sound = self._sound(start, end)
            output["audio"] = {"start_seconds": start,
                               "audio_url": "data:audio/wav;base64," + base64.b64encode(sound).decode()}
            added += len(sound)
            tokens += math.ceil((end - start) * SOUND_TOKENS_A_SECOND)
            parts.append("sound")
        if not output:
            raise NativeError("The video has no sound; ask for frames.")
        if self.inline_bytes + added * 4 // 3 > MAX_INLINE_BYTES:
            raise NativeError("That's more than one question can send; answer from what you have, or read a "
                              "shorter stretch.")
        self.inline_bytes += added * 4 // 3
        self.sent_tokens += tokens
        rate = (LONG_INPUT_PER_M if self.sent_tokens > LONG_REQUEST else INPUT_PER_M) / 1_000_000
        price = PLAN_PRICE if self.plan else dollars(tokens * rate)
        self.reads.append(f"Watched {clock(start)}–{clock(end)} ({' and '.join(parts)}) · {price}")
        return output

    def _sound(self, start: float, end: float) -> bytes:
        from row_bot import video_watch
        from row_bot.video_editing import sound_arguments

        if (end - start) * SOUND_BYTES_A_SECOND > MAX_SOUND_BYTES:
            raise NativeError("That much sound is too long for one read; try a shorter stretch.")
        wav = self.watching.folder / "sound.wav"
        wav.unlink(missing_ok=True)
        try:
            video_watch._run(self.watching.ffmpeg, sound_arguments(self.watching.source, start, end - start,
                                                                    wav.name), self.watching.folder)
            return wav.read_bytes()
        except (video_watch.WatchError, OSError):
            raise NativeError("The sound couldn't be taken; try a shorter stretch, or frames only.") from None
        finally:
            wav.unlink(missing_ok=True)

    def metadata(self, call: dict[str, Any]) -> dict[str, Any]:
        info = self.watching.info
        return {"type": "video_metadata_call_output", "call_id": call.get("call_id"), "execution": "client",
                "output": {"duration_seconds": info.duration, "width": info.width, "height": info.height,
                           "source_fps": info.fps, "has_audio": info.has_audio}}

    # ── The loop ──────────────────────────────────────────────────────────────

    def run(self) -> Watched:
        from row_bot.cancellation import current_cancellation_scope

        self.sent_tokens = PROMPT_TOKENS
        sent = self._first_input(_prompt(self.watching, pictures=self.plan))
        said: list[str] = []
        note = ""
        for _request in range(MAX_REQUESTS):
            scope = current_cancellation_scope()
            if scope is not None and scope.is_cancelled():
                note = "Stopped before Astra finished."
                break
            body = {"model": MODEL, "store": False, "include": ["reasoning.encrypted_content"],
                    "tools": self.tools, "input": sent}
            try:
                response = self.transport(body)
            except NativeError as exc:
                raise NativeError(str(exc), self.cost) from None
            self._count(response)
            items = [item for item in response.get("output") or [] if isinstance(item, dict)]
            said += _text(items)
            reads, facts = self._calls(items)
            if not reads and not facts:
                break
            if note and reads:  # Told to answer, it asked again: what it said so far is the answer.
                break
            answers = [self.metadata(item) for item in facts]
            for item in reads:
                if self.asked >= MAX_READS:
                    note = (f"Astra reached Row-Bot's limit of {MAX_READS} reads for one question; this is its "
                            "answer so far.")
                    answers.append(self._said(item, f"No more reads: the limit of {MAX_READS} for one question "
                                                      "is reached. Answer now from what you have seen."))
                else:
                    self.asked += 1
                    answers += self.answer(item)
            sent = [*sent, *items, *self._in_order(answers)]
        else:
            note = note or "Astra kept asking without answering; this is what it said so far."
        answer = "\n".join(part for part in said if part).strip()
        return Watched(answer=answer or "Astra gave no answer.", reads=self.reads, cost=self.cost, note=note)

    def _count(self, response: dict[str, Any]) -> None:
        if self.plan:  # The plan's limits, no money.
            return
        usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
        used_in, used_out = usage.get("input_tokens"), usage.get("output_tokens")
        if isinstance(used_in, int) and isinstance(used_out, int):
            self.cost += request_cost(used_in, used_out)
        else:  # No usage: what was sent, replays included, and a short answer, as ``estimate`` counts it.
            self.cost += request_cost(self.sent_tokens, ANSWER_TOKENS)


class _PictureLoop(_Loop):
    """The same loop on the ChatGPT plan, which takes no video or sound: Astra asks for still pictures with the
    ``read_frames`` function, and each read's frames, taken as a key read's are, come back as images in the person's
    turn after the calls' outputs."""

    plan = True
    tools = [READ_FRAMES]

    def _first_input(self, prompt: str) -> list[dict[str, Any]]:
        return [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}]

    def _calls(self, items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        return [_as_read(item) for item in items
                if item.get("type") == "function_call" and item.get("name") == READ_FRAMES["name"]], []

    def answer(self, call: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            frames = self._read(call)["frames"]
        except NativeError as exc:
            return [self._said(call, str(exc))]
        content: list[dict[str, Any]] = []
        for frame in frames:
            content += [{"type": "input_text", "text": f"At {_moment(frame['timestamp_seconds'])}:"},
                        {"type": "input_image", "image_url": frame["image_url"]}]
        return [self._said(call, f"{len(frames)} still pictures follow in the next message, each after its time."),
                {"type": "message", "role": "user", "content": content}]

    @staticmethod
    def _said(call: dict[str, Any], output: Any) -> dict[str, Any]:
        return {"type": "function_call_output", "call_id": call.get("call_id"), "output": str(output)}

    @staticmethod
    def _in_order(answers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # Every call's output first, then the pictures, so a response's calls are answered together.
        return sorted(answers, key=lambda item: item.get("type") != "function_call_output")


def _as_read(item: dict[str, Any]) -> dict[str, Any]:
    """A ``read_frames`` call as the loop reads a ``video_read_call``: frames only, never sound."""
    import json

    try:
        asked = json.loads(str(item.get("arguments") or "{}"))
    except ValueError:
        asked = {}
    asked = asked if isinstance(asked, dict) else {}
    frames: dict[str, Any] = {"fps": asked.get("fps", 1.0), "size": {"width": asked.get("width", DEFAULT_WIDTH)}}
    if isinstance(asked.get("crop"), dict):
        frames["crop"] = asked["crop"]
    return {"call_id": item.get("call_id"), "start_seconds": asked.get("start_seconds"),
            "end_seconds": asked.get("end_seconds"), "modalities": ["frames"], "frames": frames}


def _moment(seconds: float) -> str:
    """``0:03``, ``1:02.5``: the time to a tenth of a second."""
    whole, tenths = divmod(round(seconds * 10), 10)
    return f"{whole // 60}:{whole % 60:02d}" + (f".{tenths}" if tenths else "")


def watch(watching: Watching, transport: Transport | None = None, *, plan: bool = False) -> Watched:
    """Astra answers *watching*'s question, reading the stretches it asks for from this computer: on the person's
    OpenAI key, or with *plan* on their ChatGPT plan, pictures only."""
    if plan:
        return _PictureLoop(watching, transport or _plan_transport()).run()
    return _Loop(watching, transport or _post).run()


def _text(items: list[dict[str, Any]]) -> list[str]:
    said = []
    for item in items:
        if item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "output_text" and part.get("text"):
                said.append(str(part["text"]))
    return said


def _number(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _crop(value: Any, info: Any) -> tuple[int, int, int, int] | None:
    """(x, y, width, height) in source pixels, kept inside the picture; None when not asked or not usable."""
    if not isinstance(value, dict):
        return None
    x, y = int(_number(value.get("x"), -1)), int(_number(value.get("y"), -1))
    width, height = int(_number(value.get("width"), 0)), int(_number(value.get("height"), 0))
    if x < 0 or y < 0 or width < 2 or height < 2 or x >= info.width or y >= info.height:
        return None
    return x, y, min(width, info.width - x), min(height, info.height - y)
