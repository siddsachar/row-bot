"""How long a Gemini Live call lasts: a fake Google that keeps its published limits, on a fake clock.

The limits are those of Google's session-management page: a session without context compression ends after
15 minutes of audio or 2 with video, a connection ends after about 10 (with a ``goAway`` before it), and a
socket is closed with 1008 after 120 seconds without a message from the client (pings don't count).
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
from types import SimpleNamespace

from PIL import Image
import pytest
from websockets.exceptions import ConnectionClosedError
from websockets.frames import Close

from row_bot.voice import gemini_live, live_relay
from row_bot.voice.client_realtime import TimeLeft
from row_bot.voice.gemini_live import GeminiLiveProvider
from row_bot.voice.live_front import RUN_ANSWER
from row_bot.voice.live_relay import LiveOutput, run_live_socket
from tests.helpers.voice_fakes import FakeClock

pytestmark = pytest.mark.subsystem
TICK = 5.0  # One check of the host's is five seconds of the call.
SPOKEN = b"\x10\x27" * 320


def picture() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 48), (90, 120, 200)).save(out, "JPEG")
    return out.getvalue()


class Connection:
    """Google's end of one WebSocket."""

    def __init__(self, google) -> None:
        self.google, self.received, self.frames = google, [], asyncio.Queue()
        self.opened = self.last_input = google.clock()
        self.setup: dict = {}
        self.video = self.closed = self.leaving = False

    async def send(self, data: str) -> None:
        if self.closed:
            raise ConnectionClosedError(Close(1006, ""), None)
        message = json.loads(data)
        if "setup" in message:
            self.setup = message["setup"]
            self.tell({"setupComplete": {}})
            return
        self.last_input = self.google.clock()
        self.video = self.video or "video" in message.get("realtimeInput", {})
        self.received.append(message)

    def tell(self, message: dict) -> None:
        self.frames.put_nowait(json.dumps(message).encode())

    def end(self, code: int, reason: str) -> None:
        self.closed = True
        self.google.ends.append(reason)
        self.frames.put_nowait(ConnectionClosedError(Close(code, reason), None))

    async def recv(self) -> bytes:
        frame = await self.frames.get()
        if isinstance(frame, Exception):
            raise frame
        return frame

    def __aiter__(self):
        return self

    __anext__ = recv

    async def close(self) -> None:
        self.closed = True

    def rules(self) -> None:
        now = self.google.clock()
        if self.closed or not self.setup:
            return
        if "sessionResumption" in self.setup:
            self.google.handles += 1
            self.tell({"sessionResumptionUpdate": {"newHandle": f"handle-{self.google.handles}", "resumable": True}
                       if not self.google.working else {"resumable": False}})
        if now - self.last_input >= 120:
            self.end(1008, "Session closed due to client inactivity.")
        elif "contextWindowCompression" not in self.setup and now - self.opened >= (120 if self.video else 900):
            self.end(1008, "the session's own limit")
        elif now - self.opened >= 600:
            self.end(1008, "the connection's limit")
        elif now - self.opened >= 550 and not self.leaving:
            self.leaving = True
            self.tell({"goAway": {"timeLeft": "50s"}})


class Google:
    def __init__(self, clock: FakeClock) -> None:
        self.clock, self.connections, self.ends = clock, [], []
        self.handles, self.working = 0, False

    async def connect(self, url: str, *, headers: dict) -> Connection:
        self.connections.append(Connection(self))
        return self.connections[-1]

    def inputs(self, kind: str) -> list[dict]:
        return [message["realtimeInput"][kind] for connection in self.connections
                for message in connection.received if kind in message.get("realtimeInput", {})]

    def audio(self) -> list[bytes]:
        return [base64.b64decode(item["data"]) for item in self.inputs("audio")]


class Call:
    """One Live voice socket on the host, its page played by the test a tick at a time."""

    def __init__(self, monkeypatch) -> None:
        self.clock = FakeClock()
        self.google = Google(self.clock)
        self.events: list[dict] = []
        self.incoming: asyncio.Queue = asyncio.Queue()
        self.host: list = []
        self.relay = None
        monkeypatch.setattr(gemini_live, "monotonic", self.clock, raising=False)
        monkeypatch.setattr(live_relay, "STILL_INTERVAL_SECONDS", 0.0)

    async def send_event(self, event: dict) -> None:
        self.events.append(event)

    async def send_audio(self, segment: int, pcm16: bytes) -> None:
        pass

    def say(self, message) -> None:
        self.incoming.put_nowait(message)

    def show(self, still: bytes) -> None:
        self.say({"type": "still", "bytes": len(still)})
        self.say(still)

    def errors(self) -> list[str]:
        return [event["code"] for event in self.events if event["type"] == "error"]

    async def last(self, seconds: float, page) -> None:
        """Hold the call for *seconds*; ``page(tick)`` is what the page does each tick."""
        ticks = 0

        async def settle() -> None:
            for _ in range(60):
                await asyncio.sleep(0)

        async def tick() -> None:
            nonlocal ticks
            if ticks * TICK >= seconds:
                self.say({"type": "end"})
                await settle()
                return
            page(ticks)
            await settle()
            ticks += 1
            self.clock.advance(TICK * 1000)
            self.google.connections[-1].rules()
            await settle()

        async def event(owner, handle, item, *, validate):
            self.host.append(item)
            return SimpleNamespace(accepted=False, caption="", function_output="", call_id="", silent=False,
                                   event_id=item.event_id, snapshot=SimpleNamespace(run_id=None, state="listening"))

        async def open_relay(instructions, *, connect):
            self.relay = await GeminiLiveProvider(api_key="g_synthetic").open_relay(instructions, connect=connect)
            return self.relay

        transport = SimpleNamespace(
            attach=lambda redeemed, end: ("gemini_live", SimpleNamespace(open_relay=open_relay), "Synthetic front"),
            generation=lambda owner, handle: "", event=event, run_view=None, tick_seconds=0.0, poll_seconds=3600.0,
            keepalive=lambda owner, handle: TimeLeft(3600.0, "voice_quiet", 5), used=lambda owner, handle: None,
            held=lambda redeemed: None, listen=lambda redeemed, follow: None, detach=lambda redeemed, *, stop: None)
        try:
            await run_live_socket(transport, SimpleNamespace(owner=None, handle=None), link=self,
                                  receive=self.incoming.get, validate=lambda: None, revalidate=tick,
                                  connect=lambda url, *, headers: self.google.connect(url, headers=headers))
        except ConnectionClosedError:
            self.events.append({"type": "error", "code": "the call broke off"})
        self.lasted = ticks * TICK


def test_sharing_a_screen_for_minutes_does_not_end_the_call(monkeypatch):
    async def scenario():
        call = Call(monkeypatch)
        still = picture()
        call.say({"type": "share", "source": "screen"})
        await call.last(300, lambda tick: (call.say(SPOKEN), call.show(still)))
        assert (call.lasted, call.errors(), call.google.ends) == (300, [], [])
        assert len(call.google.inputs("video")) == 60
    asyncio.run(scenario())


def test_a_long_mute_keeps_the_call_and_sends_nothing_that_was_recorded(monkeypatch):
    async def scenario():
        call = Call(monkeypatch)

        def page(tick):
            if tick == 0:
                call.say(SPOKEN)
                call.say({"type": "mute", "muted": True})
            elif tick < 80:
                call.say(SPOKEN)  # Even a page that kept sending while muted.
            elif tick == 80:
                call.say({"type": "mute", "muted": False})
                call.say(SPOKEN)

        await call.last(420, page)
        assert (call.lasted, call.errors(), call.google.ends) == (420, [], [])
        audio = call.google.audio()
        assert audio[0] == audio[-1] == SPOKEN and audio.count(SPOKEN) == 2
        # What keeps it open is silence, and little of it: under a second for nearly seven minutes.
        quiet = [item for item in audio if item != SPOKEN]
        assert quiet and not any(b"".join(quiet)) and len(b"".join(quiet)) < 2 * 16000
        # Google hears at once that the microphone stopped, so what was said just before is answered.
        kinds = [next(iter(message["realtimeInput"])) for message in call.google.connections[0].received[:2]]
        assert kinds == ["audio", "audioStreamEnd"]
    asyncio.run(scenario())


def test_the_call_goes_on_in_a_new_connection_when_google_ends_the_old_one(monkeypatch):
    async def scenario():
        call = Call(monkeypatch)
        await call.last(1200, lambda tick: call.say(tick.to_bytes(2, "little") * 320))
        assert (call.lasted, call.errors(), call.google.ends) == (1200, [], [])
        assert len(call.google.connections) == 3
        assert [c.setup["sessionResumption"] for c in call.google.connections] == [
            {}, {"handle": "handle-110"}, {"handle": "handle-220"}]
        # Every word arrived once and in order, whichever connection carried it.
        assert call.google.audio() == [tick.to_bytes(2, "little") * 320 for tick in range(240)]
        assert all(connection.closed for connection in call.google.connections)
    asyncio.run(scenario())


def test_an_answer_still_being_worked_on_is_said_in_the_new_connection(monkeypatch):
    """Google hands out no handle while a call of its tools is open: the old connection is left only at its end."""
    async def scenario():
        call = Call(monkeypatch)
        google = call.google

        def page(tick):
            call.say(SPOKEN)
            if tick == 100:
                google.working = True
                google.connections[0].tell({"toolCall": {"functionCalls": [
                    {"id": "call-1", "name": "row_bot_agent_consult", "args": {"request": "weather"}}]}})
            elif tick == 121:
                google.working = False
                answers.append(asyncio.create_task(call.relay.send_output(LiveOutput(
                    "a", "function_output", '{"status":"completed","answer":"Sunny."}', "call-1"))))

        answers: list[asyncio.Task] = []
        await call.last(620, page)
        assert call.errors() == [] and len(google.connections) == 2
        assert google.connections[1].setup["sessionResumption"] == {"handle": "handle-100"}
        assert await answers[0] is True  # Gemini was asked to speak.
        said = [message["clientContent"] for message in google.connections[1].received if "clientContent" in message]
        assert said == [{"turns": [{"role": "user", "parts": [{"text": RUN_ANSWER + "Sunny."}]}], "turnComplete": True}]
        assert not any("toolResponse" in message for c in google.connections for message in c.received)
    asyncio.run(scenario())


def test_a_tool_answered_just_as_the_connection_ends_goes_on_in_the_new_one():
    """Whoever finds the old connection gone moves the call: an answer sent while a message is handled too."""
    async def scenario():
        google = Google(FakeClock())
        relay = await GeminiLiveProvider(api_key="g_synthetic").open_relay("Synthetic front", connect=google.connect)
        old = google.connections[0]
        for message in (
            {"sessionResumptionUpdate": {"newHandle": "handle-1", "resumable": True}},
            {"serverContent": {"outputTranscription": {"text": "Let me check"}}},
            {"goAway": {"timeLeft": "5s"}},
            {"toolCall": {"functionCalls": [{"id": "call-1", "name": "row_bot_agent_consult", "args": {}}]}},
        ):
            old.tell(message)
        old.end(1008, "the connection's limit")
        kinds = []
        async for action in relay.actions():
            kinds.append(action[1]["type"])
            if kinds[-1] == "function_call_ready":
                assert await relay.send_output(LiveOutput("a", "function_output", '{"answer":"Sunny."}', "call-1"))
                google.connections[1].tell({"serverContent": {"outputTranscription": {"text": "Sunny."}}})
            if kinds.count("output_started") == 2:
                break
        # The turn that was cut off ends, so nothing waits for it.
        assert kinds == ["output_started", "function_call_ready", "assistant_transcript_final", "response_cancelled",
                         "output_started"]
        assert [connection.setup["sessionResumption"] for connection in google.connections] == [
            {}, {"handle": "handle-1"}]
        assert google.connections[1].received[0]["clientContent"]["turns"][0]["parts"] == [
            {"text": RUN_ANSWER + "Sunny."}]
    asyncio.run(asyncio.wait_for(scenario(), 10))


def test_what_was_being_said_as_the_call_moves_is_neither_lost_nor_said_twice():
    """The handle is where Google last kept the call: what it heard since goes to the new connection."""
    async def scenario():
        google = Google(FakeClock())
        relay = await GeminiLiveProvider(api_key="g_synthetic").open_relay("Synthetic front", connect=google.connect)
        old = google.connections[0]
        answered, first, rest = b"\x01\x00" * 160, b"\x02\x00" * 160, b"\x03\x00" * 160
        saved = {"sessionResumptionUpdate": {"newHandle": "handle-1", "resumable": True}}
        await relay.send_audio(answered)
        old.tell({"serverContent": {"inputTranscription": {"text": "Hello"}}})
        old.tell({"serverContent": {"outputTranscription": {"text": "Hi!"}}})
        old.tell({"serverContent": {"turnComplete": True}})
        actions = relay.actions()
        while (await anext(actions))[1]["type"] != "response_done":
            pass
        await relay.send_audio(first)
        # Google says the end is near. Its newest handle is from before this turn, so the call waits for one after.
        old.tell({"goAway": {"timeLeft": "50s"}})
        reading = asyncio.create_task(anext(actions))
        await asyncio.sleep(0.01)
        assert len(google.connections) == 1
        old.tell(saved)
        await asyncio.sleep(0.01)
        new = google.connections[1]
        assert old.closed and new.setup["sessionResumption"] == {"handle": "handle-1"}
        await relay.send_audio(rest)
        assert google.audio() == [answered, first, rest]
        # Cut off before Google kept the last words: they are sent again, what was answered is not.
        new.tell({"goAway": {"timeLeft": "1s"}})
        new.end(1008, "the connection's limit")
        await asyncio.sleep(0.01)
        third = [base64.b64decode(message["realtimeInput"]["audio"]["data"])
                 for message in google.connections[2].received]
        assert third == [rest]
        reading.cancel()
    asyncio.run(asyncio.wait_for(scenario(), 10))


@pytest.mark.parametrize("refused", [True, False])
def test_a_call_that_cannot_go_on_in_a_new_connection_says_why_it_ended(monkeypatch, refused):
    async def scenario():
        call = Call(monkeypatch)
        google = call.google

        async def connect(url, *, headers):
            raise OSError("synthetic refusal")

        def page(tick):
            call.say(SPOKEN)
            if tick == 20:
                google.connect = connect
                google.connections[0].tell({"goAway": {"timeLeft": "5s"}})
            elif tick == 21:
                google.connections[0].end(1008, "the connection's limit")

        google.working = not refused  # Google has given no handle.
        await call.last(300, page)
        assert call.errors() == ["realtime_not_resumed"]
    asyncio.run(scenario())
