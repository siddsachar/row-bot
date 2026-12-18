"""Gemini Live (Google) as a Live voice front, relayed by the host.

The browser speaks only to Row-Bot. The host opens Gemini's Live WebSocket
with the person's Google key (never sent to the browser), sends the setup
(model, the front's instructions and the bridge tools), relays 16 kHz audio up
and 24 kHz audio down, and maps Gemini's messages onto Row-Bot's Live voice
events. The consult is asynchronous (``NON_BLOCKING``), so Gemini keeps talking
while the agent works; its answer comes back as a ``toolResponse``. While the
person shares their camera or screen, the host relays stills to it as video
frames (at most one a second).

Google ends a session after 2 minutes with video (15 without), a connection
after about 10 and a socket it hears nothing on after 120 seconds. Compression
lifts the first, resumption carries the call into a new connection when Google
says it is ending the old one (``goAway``), and a moment of silence now and
then keeps a muted call.
"""
from __future__ import annotations

import asyncio
import base64
from collections import deque
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from time import monotonic
from typing import Any

from websockets.exceptions import ConnectionClosed

from row_bot.voice.agent_bridge import realtime_bridge_tool_declarations
from row_bot.voice.closing import close_apart
from row_bot.voice.engine.stills import Still
from row_bot.voice.live_front import RUN_ANSWER, RUN_STATUS, front_instructions
from row_bot.voice.live_relay import CallNotResumed, LiveOutput, connect_socket
from row_bot.voice.provider_base import VoiceProviderStatus, live_voice_status, provider_api_key

logger = logging.getLogger(__name__)

GEMINI_LIVE_URL = ("wss://generativelanguage.googleapis.com/ws/"
                   "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")
GEMINI_LIVE_MODEL = "gemini-3.8-live"
INPUT_RATE = 16000
# Google closes a socket after 120 s without a message from the client; a WebSocket ping is none.
QUIET_SECONDS = 60.0
_SILENCE = b"\0\0" * (INPUT_RATE // 10)
MOVE_SECONDS = 15.0  # A new connection that takes longer than this has failed.
_UNKEPT_FRAMES = 500  # Ten seconds of the page's 20 ms frames.
_CONSULT = "row_bot_agent_consult"
# The bridge's consult runs while the front keeps talking (asynchronous function calling).
_NON_BLOCKING = {_CONSULT}
# Gemini sees what the person shares; the agent behind the consult does not.
SHARE_LINE = ("When the person shares their camera or screen you see it too: answer questions about what it "
              "shows yourself, and say so when you can't make it out. Anything to do about it goes to "
              "row_bot_agent_consult.")


def _schema(value: Any) -> Any:
    """A JSON schema in Gemini's OpenAPI subset: upper-case types, no additionalProperties."""
    if isinstance(value, dict):
        return {key: (str(item).upper() if key == "type" else _schema(item))
                for key, item in value.items() if key != "additionalProperties"}
    if isinstance(value, list):
        return [_schema(item) for item in value]
    return value


def function_declarations() -> list[dict[str, Any]]:
    declarations = []
    for tool in realtime_bridge_tool_declarations():
        declaration = {"name": tool["name"], "description": tool["description"],
                       "parameters": _schema(tool["parameters"])}
        if tool["name"] in _NON_BLOCKING:
            declaration["behavior"] = "NON_BLOCKING"
        declarations.append(declaration)
    return declarations


class GeminiLiveProvider:
    provider_id = "gemini_live"
    display_name = "Gemini Live"
    credential = "google"
    transport = "gemini_live"

    def __init__(self, *, api_key: str | None = None) -> None:
        self.api_key = api_key

    def _api_key(self) -> str:
        return self.api_key if self.api_key is not None else provider_api_key(self.credential)

    def status(self) -> VoiceProviderStatus:
        return live_voice_status(self, bool(self._api_key()))

    def setup_message(self, *, instructions: str = "") -> dict[str, Any]:
        return {"setup": {
            "model": f"models/{GEMINI_LIVE_MODEL}",
            "generationConfig": {"responseModalities": ["AUDIO"]},
            "systemInstruction": {"parts": [{"text": (instructions or front_instructions()) + "\n" + SHARE_LINE}]},
            "tools": [{"functionDeclarations": function_declarations()}],
            "inputAudioTranscription": {},
            "outputAudioTranscription": {},
            # The oldest of a long call is dropped from what Gemini keeps, not the call.
            "contextWindowCompression": {"slidingWindow": {}},
            "sessionResumption": {},
        }}

    async def open_relay(self, instructions: str, *,
                         connect: Callable[..., Awaitable[Any]] = connect_socket) -> GeminiRelay:
        api_key = self._api_key()
        if not api_key:
            raise RuntimeError("Google API key is not configured.")
        setup = self.setup_message(instructions=instructions)

        async def open_socket(handle: str = "") -> Any:
            """A connection that has taken the setup: a new session, or the one *handle* names, gone on with."""
            if handle:
                setup["setup"]["sessionResumption"] = {"handle": handle}
            socket = await connect(GEMINI_LIVE_URL, headers={"x-goog-api-key": api_key})
            try:
                await socket.send(json.dumps(setup, ensure_ascii=False))
                # Nothing else may be sent until Gemini has taken the setup.
                while "setupComplete" not in _decode(await socket.recv()):
                    pass
            except BaseException:  # Cut off too: nobody else has the connection to close it.
                close_apart(socket.close)
                raise
            return socket

        return GeminiRelay(await open_socket(), reopen=open_socket)


class GeminiRelay:
    """One Gemini Live session's socket: Row-Bot's events out of Gemini's messages."""

    def __init__(self, socket: Any, *, reopen: Callable[[str], Awaitable[Any]] | None = None) -> None:
        self._socket = socket
        self._reopen = reopen
        # Held while the call moves to a new connection: what is said meanwhile goes there.
        self._sending = asyncio.Lock()
        self._sent_at = monotonic()
        self._leaving = False  # Google said it is ending this connection.
        self._handle = ""  # Where the call can go on from, and whether that is up to now.
        self._resumable = False
        # The microphone's messages since that handle or the last answer: the new connection gets them again.
        self._unkept: deque[str] = deque(maxlen=_UNKEPT_FRAMES)
        self._counter = 0
        self._heard = ""
        self._heard_item = ""
        self._turn: dict[str, Any] | None = None
        self._row_bot_next = False
        self._names: dict[str, str] = {}
        self._left_open: set[str] = set()  # The calls made before the last move.

    async def _send(self, message: dict) -> bool:
        """False when the call moved first, and the tool call *message* answers stayed behind."""
        data = json.dumps(message, ensure_ascii=False)
        async with self._sending:
            try:
                await self._socket.send(data)
            except ConnectionClosed:
                if not self._goes_on(self._socket):
                    raise
                await self._move()
                if "toolResponse" in message:
                    return False
                await self._socket.send(data)
            self._sent_at = monotonic()
            if message.get("realtimeInput", {}).keys() & {"audio", "audioStreamEnd"}:
                self._unkept.append(data)
            return True

    async def keep_alive(self) -> None:
        """A tenth of a second of silence when nothing was sent for a while (the person is muted)."""
        if monotonic() - self._sent_at >= QUIET_SECONDS:
            await self.send_audio(_SILENCE)

    async def audio_paused(self) -> None:
        """The microphone stopped: Gemini answers what it heard instead of listening on for its end."""
        await self._send({"realtimeInput": {"audioStreamEnd": True}})

    async def send_audio(self, pcm16: bytes) -> None:
        await self._send({"realtimeInput": {"audio": {
            "data": base64.b64encode(pcm16).decode("ascii"), "mimeType": f"audio/pcm;rate={INPUT_RATE}"}}})

    async def send_image(self, still: Still) -> None:
        """What the person shares on camera or screen, as one video frame."""
        await self._send({"realtimeInput": {"video": {
            "data": base64.b64encode(still.data).decode("ascii"), "mimeType": still.mime_type}}})

    async def send_output(self, output: LiveOutput) -> bool:
        """Say Row-Bot's answer or status; True when Gemini was asked to speak."""
        if output.kind == "function_output":
            name = self._names.get(output.call_id)
            if not name:
                return False
            try:
                parsed = json.loads(output.text)
            except ValueError:
                parsed = None
            response = parsed if isinstance(parsed, dict) else {"output": output.text}
            if output.call_id in self._left_open:
                # Nothing says the new connection knows the call: its answer goes there as Row-Bot's words.
                if name != _CONSULT or output.silent:
                    return False
                return await self.send_output(LiveOutput(output.id, "final",
                                                         str(response.get("answer") or output.text)))
            if name == _CONSULT:
                # The agent's answer, said now; a silent result is only kept.
                response = {**response, "scheduling": "SILENT" if output.silent else "INTERRUPT"}
                self._row_bot_next = not output.silent
            if not await self._send({"toolResponse": {"functionResponses": [
                    {"id": output.call_id, "name": name, "response": response}]}}):
                return await self.send_output(output)
            return name == _CONSULT and not output.silent
        if output.kind == "status" and self._turn is not None:
            return False  # A status waits for nothing: dropped while the front is speaking.
        self._row_bot_next = True
        prompt = (RUN_ANSWER if output.kind == "final" else RUN_STATUS) + output.text
        await self._send({"clientContent": {"turns": [{"role": "user", "parts": [{"text": prompt}]}],
                                            "turnComplete": True}})
        return True

    async def stop_speaking(self) -> bool:
        return False  # Gemini stops on its own when the person speaks.

    async def close(self) -> None:
        await self._socket.close()

    def _end_heard(self) -> list[tuple]:
        if not self._heard:
            return []
        heard, self._heard = self._heard, ""
        return [("event", {"type": "speech_stopped"}),
                ("event", {"type": "transcript_final", "text": heard[:4000], "item_id": self._heard_item})]

    def _start_turn(self) -> list[tuple]:
        if self._turn is not None:
            return []
        actions = self._end_heard()
        self._counter += 1
        self._turn = {"id": f"gemini-{self._counter}", "segment": self._counter,
                      "origin": "row_bot" if self._row_bot_next else "front", "text": ""}
        self._row_bot_next = False
        self._unkept.clear()  # It is answered.
        return [*actions, ("event", {"type": "output_started", "response_id": self._turn["id"],
                                     "origin": self._turn["origin"]})]

    def _end_turn(self, kind: str) -> list[tuple]:
        turn, self._turn = self._turn, None
        if turn is None:
            return []
        actions = []
        if turn["text"]:
            actions.append(("event", {"type": "assistant_transcript_final", "response_id": turn["id"],
                                      "origin": turn["origin"], "text": turn["text"][:4000]}))
        return [*actions, ("event", {"type": kind, "response_id": turn["id"], "origin": turn["origin"]})]

    def map_message(self, message: dict) -> list[tuple]:
        actions: list[tuple] = []
        content = message.get("serverContent") or {}
        heard = (content.get("inputTranscription") or {}).get("text")
        if heard:
            if not self._heard:
                self._counter += 1
                self._heard_item = f"heard-{self._counter}"
                actions.append(("event", {"type": "speech_started"}))
            self._heard = (self._heard + heard)[:4000]
        if content.get("interrupted"):
            # The person spoke over the reply: stop what is still queued to play.
            actions.append(("flush",))
            actions.append(("event", {"type": "barge_in_cancelled",
                                      "response_id": self._turn["id"] if self._turn else ""}))
            actions += self._end_turn("response_cancelled")
        for part in (content.get("modelTurn") or {}).get("parts") or []:
            data = (part.get("inlineData") or {}).get("data")
            if data:
                actions += self._start_turn()
                actions.append(("audio", self._turn["segment"], base64.b64decode(data)))
        spoken = (content.get("outputTranscription") or {}).get("text")
        if spoken:
            actions += self._start_turn()
            self._turn["text"] += spoken
        for call in (message.get("toolCall") or {}).get("functionCalls") or []:
            call_id, name = str(call.get("id") or ""), str(call.get("name") or "")
            if not call_id or len(call_id) > 128 or len(self._names) >= 200:
                continue
            self._names[call_id] = name
            actions += self._end_heard()
            actions.append(("event", {"type": "function_call_ready", "call_id": call_id, "name": name,
                                      "arguments": json.dumps(call.get("args") or {})[:8192],
                                      "response_id": self._turn["id"] if self._turn else ""}))
        if content.get("turnComplete"):
            actions += self._end_turn("response_done")
        return actions

    def _note(self, message: dict) -> None:
        """Where the call can go on from, and that this connection is about to end."""
        update = message.get("sessionResumptionUpdate")
        if isinstance(update, dict):
            handle = str(update.get("newHandle") or "")
            self._resumable = bool(update.get("resumable") and handle)
            if self._resumable:
                self._handle = handle
                self._unkept.clear()
        content = message.get("serverContent") or {}
        if "toolCall" in message or content.keys() & {"inputTranscription", "modelTurn", "outputTranscription"}:
            self._resumable = False  # The handle is from before this.
        self._leaving = self._leaving or "goAway" in message

    def _goes_on(self, socket: Any) -> bool:
        """Whether the call outlives *socket*: it moved already, or Google said the end was coming."""
        return self._socket is not socket or self._leaving

    async def _move(self) -> None:
        """Go on with the call in a new connection (``_sending`` is held)."""
        await self._socket.close()
        if not self._handle:
            raise CallNotResumed
        try:
            async with asyncio.timeout(MOVE_SECONDS):
                self._socket = await self._reopen(self._handle)
                for data in self._unkept:
                    await self._socket.send(data)
        except Exception as exc:
            raise CallNotResumed from exc
        self._sent_at = monotonic()
        self._leaving = self._resumable = False
        self._left_open = set(self._names)
        logger.info("Gemini Live went on in a new connection")

    async def actions(self) -> AsyncIterator[tuple]:
        while True:
            socket = self._socket
            try:
                async for frame in socket:
                    message = _decode(frame)
                    self._note(message)
                    for action in self.map_message(message):
                        yield action
                    if self._leaving and self._resumable and self._turn is None and not self._heard:
                        break  # Between two turns, with time left.
                else:
                    if not self._goes_on(socket):
                        return
            except ConnectionClosed:
                if not self._goes_on(socket):
                    raise
            for action in [*self._end_heard(), *self._end_turn("response_cancelled")]:
                yield action
            async with self._sending:
                if self._socket is socket:
                    await self._move()


def _decode(frame: Any) -> dict:
    """A frame as JSON (Gemini sends text frames as binary); anything else is ignored."""
    try:
        value = json.loads(frame.decode("utf-8") if isinstance(frame, bytes) else frame)
    except (ValueError, UnicodeDecodeError, AttributeError):
        return {}
    return value if isinstance(value, dict) else {}
