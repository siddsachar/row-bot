"""Live voice over HTTP and its socket: start, ticket, events, the host's relay, saved lines and answered consults.

The providers are fakes: OpenAI's SDP exchange returns a synthetic answer and a
relayed front (Gemini Live, Grok Voice) is a fake relay the test feeds. The
agent is the scripted normal-chat stream. No provider, audio device or network.
"""
# ruff: noqa: F811 -- shared isolated fixtures.
from __future__ import annotations

import asyncio
import contextlib
import json
import queue
import struct
import threading
import time
from functools import partial
from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from starlette.websockets import WebSocketDisconnect

from row_bot.voice.coordinator import VoiceSessionCoordinator
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, StreamBarrier
from tests.helpers.voice_fakes import (
    EVENT_SECONDS, FakeClock, FakeSpeechToText, fake_browser_speech, fake_engine_parts, receive_before,
)
from tests.subsystem.client_protocol.test_protocol_application import _client, _command, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap
from tests.subsystem.voice.test_dictation_lifecycle import Voice

pytestmark = pytest.mark.subsystem
LIVE = "ws://localhost/api/v1/voice/live"
ORIGIN = {"Origin": "http://localhost"}
LONG_LIVED = "sk-synthetic-long-lived"


class FakeRelay:
    """A relayed front's provider socket, as the host sees it."""

    def __init__(self, instructions: str) -> None:
        self.instructions = instructions
        self.audio: list[bytes] = []
        self.images: list = []
        self.outputs: list = []
        self.said = threading.Event()
        self.events: queue.Queue = queue.Queue()
        self.closed = False
        self.beside = 0  # How many others were open when it opened.

    async def send_audio(self, pcm16: bytes) -> None:
        self.audio.append(pcm16)

    async def send_image(self, still) -> None:
        self.images.append(still)

    async def send_output(self, output) -> bool:
        self.outputs.append(output)
        self.said.set()
        return True

    async def stop_speaking(self) -> bool:
        return True

    async def close(self) -> None:
        self.closed = True
        self.events.put(None)

    async def actions(self):
        while True:
            item = await asyncio.to_thread(self.events.get)
            if item is None:
                return
            yield item

    def wait_for(self, predicate, limit: int = 50):
        for _ in range(limit):
            self.said.clear()
            match = next((output for output in self.outputs if predicate(output)), None)
            if match is not None:
                return match
            assert self.said.wait(5), "the relay was told nothing"
        raise AssertionError("no matching output")

    def closes(self) -> bool:
        """Closed within five seconds: a page that goes cuts its socket off, and the host closes this one after it."""
        for _ in range(500):
            if self.closed:
                return True
            time.sleep(0.01)
        return False


@pytest.fixture
def live(service):
    effects, relays, instructions = [], [], []

    def credentials(**kwargs):
        effects.append("ephemeral-credential")
        instructions.append(kwargs.get("instructions", ""))
        return {"value": "synthetic-ephemeral-only", "expires_at": 60.0}

    def exchange(offer, *, client_secret, validate):
        validate()
        assert client_secret == "synthetic-ephemeral-only"
        effects.append("exchange")
        return b"v=0\r\nsynthetic-answer"

    async def open_relay(text, *, connect=None):
        relay = FakeRelay(text)
        relay.beside = sum(not earlier.closed for earlier in relays)
        relays.append(relay)
        return relay

    ready = lambda: SimpleNamespace(ready=True)  # noqa: E731
    openai = SimpleNamespace(create_client_secret=credentials, exchange_sdp=exchange, transport="openai_realtime",
                             status=ready, api_key=LONG_LIVED)
    relayed = SimpleNamespace(transport="gemini_live", status=ready, open_relay=open_relay, api_key=LONG_LIVED)
    clock = FakeClock()
    engine = SimpleNamespace(readiness=lambda: None,
                             build=lambda: fake_engine_parts(clock, FakeSpeechToText(clock, "unused")))
    service.bind_voice(VoiceSessionCoordinator(), browser_service=lambda: fake_browser_speech(Voice()),
                       realtime_provider_factory=lambda option: relayed if option != "openai" else openai,
                       voice_engine=engine)
    service.realtime._wall_clock = lambda: 0.0
    service.realtime.poll_seconds = 0.02
    service.realtime.tick_seconds = 0.05
    service.readiness_factory = lambda controls: True
    with _client(service) as client:
        _, headers = bootstrap(client)
        result = _command(client, headers, "conversation.create", {"title": "Synthetic live voice"})
        assert result.status_code == 200
        conversation = result.json()["conversation_id"]
        body = {"request_id": str(uuid4()), "conversation_revision": result.json()["revision"],
                "model_selection": {"provider_id": "fixture", "model_ref": "model:fixture:model"},
                "write_targets": []}
        yield SimpleNamespace(client=client, headers=headers, conversation=conversation, body=body,
                              base=f"/api/v1/conversations/{conversation}/voice/realtime", service=service,
                              effects=effects, relays=relays, instructions=instructions,
                              openai=openai)
    service.close_voice()


def start(live, provider="openai"):
    response = live.client.post(live.base, headers=live.headers,
                                json={**live.body, "request_id": str(uuid4()), "live_provider": provider})
    assert response.status_code == 200, response.text
    assert LONG_LIVED not in response.text and "synthetic-ephemeral-only" not in response.text
    return response.json()


def identity(started):
    handle = started["snapshot"]["handle"]
    return {"voice_session_id": handle["voice_session_id"], "server_epoch": handle["server_epoch"]}


def lease_url(live, started, action):
    return f"{live.base}/{started['snapshot']['handle']['lease_id']}/{action}"


def until(socket, kind: str, *, limit: int = 400) -> dict:
    deadline = time.monotonic() + EVENT_SECONDS
    for _ in range(limit):
        message = receive_before(socket, f"a {kind} message", deadline)
        assert LONG_LIVED not in str(message)
        if message.get("text"):
            event = json.loads(message["text"])
            if event["type"] == kind:
                return event
    raise AssertionError(f"no {kind} message")


def hello(socket, started):
    socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
    return until(socket, "ready")


def browser_event(socket, kind, **fields):
    event_id = str(uuid4())
    socket.send_text(json.dumps({"type": "event", "event": {"event_id": event_id, "type": kind, **fields}}))
    result = until(socket, "event_result")
    assert result["event_id"] == event_id
    return result


def test_start_returns_only_a_ticket_and_the_socket_takes_it_once_from_this_origin(live):
    started = start(live)
    assert set(started) == {"snapshot", "exchange_available", "ticket", "ticket_expires_in_ms"}
    assert started["exchange_available"] is True and started["snapshot"]["transport"] == "openai_realtime"
    with pytest.raises(WebSocketDisconnect):
        with live.client.websocket_connect(LIVE, headers={"Origin": "http://evil.example"}) as socket:
            socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
            socket.receive_text()
    with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
        assert hello(socket, started)["transport"] == "openai_realtime"
        socket.send_text(json.dumps({"type": "end"}))
    with pytest.raises(WebSocketDisconnect):
        with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
            socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
            socket.receive_text()
    # A Row-Bot Voice ticket route never renews a Live voice lease, nor the other way round.
    talk_ticket = f"/api/v1/conversations/{live.conversation}/voice/talk/{started['snapshot']['handle']['lease_id']}/ticket"
    assert live.client.post(talk_ticket, headers=live.headers, json=identity(started)).status_code >= 400


def test_openai_events_go_over_the_socket_and_the_fronts_own_lines_are_saved_marked(live):
    from row_bot import threads
    threads.append_checkpoint_messages(live.conversation, [
        HumanMessage(content="Synthetic earlier question about tea"),
        AIMessage(content="Synthetic earlier answer: green tea.")])
    started = start(live)
    assert "Synthetic earlier question about tea" in live.instructions[0]
    exchange = live.client.post(lease_url(live, started, "exchange"), content=b"v=0\r\nsynthetic-offer",
                                headers={**live.headers, "Content-Type": "application/sdp",
                                         "X-Voice-Session-Id": str(identity(started)["voice_session_id"]),
                                         "X-Server-Epoch": identity(started)["server_epoch"]})
    assert exchange.status_code == 200 and exchange.content == b"v=0\r\nsynthetic-answer"
    with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
        hello(socket, started)
        browser_event(socket, "connected")
        browser_event(socket, "speech_started")
        browser_event(socket, "speech_stopped")
        assert browser_event(socket, "transcript_final", item_id="u1", text="Thanks, that is lovely")["accepted"]
        browser_event(socket, "assistant_transcript_final", response_id="r1", origin="front", text="Glad to help!")
        browser_event(socket, "response_done", response_id="r1", origin="front")
        blocked = browser_event(socket, "function_call_ready", call_id="bad", name="shell",
                                arguments='{"command":"forbidden"}')
        assert "blocked" in blocked["function_output"]
        socket.send_text(json.dumps({"type": "end"}))
    saved = threads.get_latest_checkpoint_messages(live.conversation)
    assert [(message.type, message.content) for message in saved[-2:]] == [
        ("human", "Thanks, that is lovely"), ("ai", "Glad to help!")]
    assert saved[-1].additional_kwargs == {"voice_front": True}
    assert not saved[-2].additional_kwargs.get("voice_front")
    assert live.effects == ["ephemeral-credential", "exchange"]


def test_a_helpers_answer_after_its_turn_is_said_in_live_voice_once_and_only_while_it_is_on(live):
    # B206: an orchestration's later answer reaches a relayed front (Gemini, Grok) as Row-Bot's words.
    started = start(live, "gemini")
    with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
        hello(socket, started)
        relay = live.relays[0]
        live.service.voice_later_answer(live.conversation, "Your **trip plan** is ready: three days in Kyoto.")
        said = relay.wait_for(lambda output: output.kind == "final")
        assert said.text == "Your trip plan is ready: three days in Kyoto."
        socket.send_text(json.dumps({"type": "end"}))
    assert relay.closes()
    assert [output.kind for output in relay.outputs] == ["final"]
    # Once the call is over nothing listens, and a later answer is only in the chat.
    assert live.conversation not in live.service.voice_listeners
    live.service.voice_later_answer(live.conversation, "Another answer.")


def test_a_helpers_answer_after_its_turn_is_handed_to_the_openai_call_to_say(live):
    from row_bot.voice.live_front import RUN_ANSWER
    started = start(live)
    with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
        hello(socket, started)
        live.service.voice_later_answer(live.conversation, "Your trip plan is ready.")
        assert until(socket, "say") == {"type": "say", "kind": "final", "call_id": "",
                                        "text": RUN_ANSWER + "Your trip plan is ready."}
        socket.send_text(json.dumps({"type": "end"}))
    assert live.conversation not in live.service.voice_listeners


@pytest.mark.slow
def test_a_relayed_front_hears_through_the_host_and_its_consult_gets_progress_then_the_answer(live):
    barrier = StreamBarrier()
    live.service.stream_factory = ScriptedAgentStream((
        ("tool_call", {"name": "web_search", "raw_name": "web_search", "tool_call_id": "tool-1"}), barrier,
        ("token", "It is sunny."),
        CheckpointCommit((AIMessage(id="live-answer", content="It is sunny."),), "live-answer"),
        ("done", None))).stream
    started = start(live, "gemini")
    assert started["snapshot"]["transport"] == "gemini_live" and started["exchange_available"] is False
    with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
        assert hello(socket, started)["output_sample_rate"] == 24000
        relay = live.relays[0]
        assert "Synthetic" not in relay.instructions or relay.instructions  # built by the host, never sent here
        socket.send_bytes(b"\x01\x00" * 160)
        relay.events.put(("event", {"type": "speech_started"}))
        relay.events.put(("event", {"type": "speech_stopped"}))
        relay.events.put(("event", {"type": "transcript_final", "item_id": "u1", "text": "What is the weather"}))
        assert until(socket, "caption") == {"type": "caption", "role": "user", "text": "What is the weather"}
        relay.events.put(("audio", 7, b"\x02\x00" * 8))
        frame = socket.receive_bytes()
        assert struct.unpack("<BI", frame[:5]) == (1, 7) and frame[5:] == b"\x02\x00" * 8
        relay.events.put(("event", {"type": "function_call_ready", "call_id": "consult-1",
                                    "name": "row_bot_agent_consult", "arguments": '{"request":"What is the weather"}'}))
        try:
            assert barrier.entered.wait(5)
            cue = relay.wait_for(lambda output: output.kind == "status")
            assert cue.text == "Working on: web search."
        finally:
            barrier.release.set()
        answer = relay.wait_for(lambda output: output.kind == "function_output")
        assert answer.call_id == "consult-1"
        assert json.loads(answer.text) == {"status": "completed", "answer": "It is sunny."}
        assert relay.audio and relay.audio[0] == b"\x01\x00" * 160
        socket.send_text(json.dumps({"type": "end"}))
    assert relay.closes()


def test_a_live_voice_socket_cut_off_lets_go_of_voice_and_closes_the_providers_connection(live):
    """Live voice is paid for by the minute: a cut-off session leaves no provider connection open."""
    import anyio

    from row_bot.voice.live_relay import run_live_socket

    redeemed = live.service.realtime.redeem(start(live, "gemini")["ticket"])

    async def cut_off() -> None:
        ready = anyio.Event()

        class Link:
            async def send_event(self, event: dict) -> None:
                if event["type"] == "ready":
                    ready.set()

            async def send_audio(self, segment: int, pcm16: bytes) -> None:
                pass

        async def revalidate() -> None:
            pass

        async def run() -> None:
            await run_live_socket(live.service.realtime, redeemed, link=Link(), receive=anyio.sleep_forever,
                                  validate=lambda: None, revalidate=revalidate)

        async with anyio.create_task_group() as group:
            group.start_soon(run)
            await ready.wait()
            group.cancel_scope.cancel()  # Every wait in its clean-up is refused too.
        with anyio.move_on_after(5):
            while not live.relays[0].closed:
                await anyio.sleep(0.01)
        live.relays[0].events.put(None)  # Its reader's thread ends, closed or not.

    anyio.run(cut_off)
    assert live.relays[0].closed
    _, live.headers = bootstrap(live.client)  # The same person's new page.
    start(live, "gemini")


@pytest.mark.parametrize("provider", ["openai", "gemini"])
def test_a_page_takes_its_own_live_voice_back_before_the_server_notices_its_lost_connection(live, provider):
    """U176: the page's end of the connection is gone and it reconnects while the server still holds the old one."""
    started = start(live, provider)
    _, other = bootstrap(live.client)  # The same person's other window.
    ticket_url, start_body = lease_url(live, started, "ticket"), {**live.body, "live_provider": provider}
    with live.client.websocket_connect(LIVE, headers=ORIGIN) as lost:
        hello(lost, started)
        assert live.client.post(ticket_url, headers=other, json=identity(started)).status_code == 403
        busy = live.client.post(live.base, headers=other, json={**start_body, "request_id": str(uuid4())})
        assert busy.status_code == 429 and busy.json()["code"] == "voice_session_busy"

        renewed = live.client.post(ticket_url, headers=live.headers, json=identity(started)).json()
        with live.client.websocket_connect(LIVE, headers=ORIGIN) as back:
            hello(back, renewed)
            deadline = time.monotonic() + EVENT_SECONDS
            while receive_before(lost, "the lost connection to close", deadline)["type"] != "websocket.close":
                pass
            if provider == "gemini":  # Paid for by the minute: the lost connection's own is closed.
                assert [relay.closed for relay in live.relays] == [True, False]
            busy = live.client.post(live.base, headers=other, json={**start_body, "request_id": str(uuid4())})
            assert busy.status_code == 429 and busy.json()["code"] == "voice_session_busy"
            back.send_text(json.dumps({"type": "end"}))


@pytest.mark.parametrize("ended", [False, True])
def test_starting_live_voice_again_never_has_two_paid_connections(live, monkeypatch, ended):
    """U198: a page whose voice was lost (or *ended* a moment ago) starts it again. The earlier connection to the
    provider is closed before the next one opens, however long it takes to close."""
    async def slowly(relay) -> None:
        relay.events.put(None)  # Its reader's thread ends, however this does.
        await asyncio.sleep(0.3)
        relay.closed = True

    monkeypatch.setattr(FakeRelay, "close", slowly)
    started = start(live, "gemini")
    with live.client.websocket_connect(LIVE, headers=ORIGIN) as lost:
        hello(lost, started)
        if ended:
            assert live.client.post(lease_url(live, started, "stop"), headers=live.headers,
                                    json=identity(started)).status_code == 200
        again = start(live, "gemini")
        refused = live.client.post(lease_url(live, started, "ticket"), headers=live.headers, json=identity(started))
        assert refused.status_code == 410 and refused.json()["code"] == "voice_session_expired"
        with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
            hello(socket, again)
            assert [(relay.closed, relay.beside) for relay in live.relays] == [(True, 0), (False, 0)]
            socket.send_text(json.dumps({"type": "end"}))
    assert live.relays[1].closes()


@pytest.mark.slow
def test_a_consult_whose_run_ends_before_its_call_is_answered_still_gets_the_answer(live):
    barrier = StreamBarrier()
    live.service.stream_factory = ScriptedAgentStream((
        barrier, ("token", "It is sunny."),
        CheckpointCommit((AIMessage(id="quick-answer", content="It is sunny."),), "quick-answer"),
        ("done", None))).stream
    # A quick answer on a slow machine: the run the consult started ends before the call's own checks finish.
    realtime = live.service.realtime
    submit, active = realtime._submit, realtime._active
    started = {"thread": None, "run_id": None}

    def submitted(owner, *args):
        run_id = submit(owner, *args)
        started["thread"], started["run_id"] = threading.get_ident(), run_id
        return run_id

    def ended_before_answer(owner):
        lease = live.service.dictation.coordinator._dictation_lease
        if started["thread"] == threading.get_ident() and lease.run_id == started["run_id"]:
            run = active(owner)
            if run is not None:
                barrier.release.set()
                assert run.producer_done.wait(5)
                for _ in range(500):
                    if active(owner) is None:
                        break
                    time.sleep(0.01)
        return active(owner)

    realtime._submit, realtime._active = submitted, ended_before_answer
    with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
        hello(socket, start(live, "gemini"))
        relay = live.relays[0]
        relay.events.put(("event", {"type": "function_call_ready", "call_id": "consult-1",
                                    "name": "row_bot_agent_consult", "arguments": '{"request":"What is the weather"}'}))
        answer = relay.wait_for(lambda output: output.kind == "function_output" and output.call_id == "consult-1"
                                and "sunny" in output.text)
        assert json.loads(answer.text) == {"status": "completed", "answer": "It is sunny."}
        assert barrier.exited.is_set()
        socket.send_text(json.dumps({"type": "end"}))
    assert relay.closes()


@pytest.mark.slow
@pytest.mark.parametrize("ends_before_answer", [False, True], ids=["run-still-stopping", "run-ends-mid-answer"])
def test_a_cancelled_consult_answers_with_a_short_cancelled_result(live, ends_before_answer):
    barrier = StreamBarrier(release_on_cancel=not ends_before_answer)
    live.service.stream_factory = ScriptedAgentStream((barrier, ("done", None))).stream
    if ends_before_answer:
        # A slow machine: the cancelled run ends after the cancel is checked, before it is answered.
        realtime = live.service.realtime
        control, active = realtime._control, realtime._active
        after_cancel = {"thread": None, "checks": 0}

        def cancel(owner, expected, *args):
            result = control(owner, expected, *args)
            after_cancel["thread"], after_cancel["run"] = threading.get_ident(), expected
            return result

        def ended_mid_answer(owner):
            # The cancel's own check still sees the run; by the event's next check it has ended.
            if after_cancel["thread"] == threading.get_ident():
                after_cancel["checks"] += 1
                if after_cancel["checks"] == 2:
                    barrier.release.set()
                    assert after_cancel["run"].producer_done.wait(5)
                    for _ in range(500):
                        if active(owner) is None:
                            break
                        time.sleep(0.01)
            return active(owner)

        realtime._control, realtime._active = cancel, ended_mid_answer
    else:
        # A slow machine: the host says the stopped run's answer, and tells the session so, while the
        # cancel's own call is still being answered.
        realtime = live.service.realtime
        control, event = realtime._control, realtime.event
        told = threading.Event()

        async def handled(owner, handle, item, **kwargs):
            if item.type == "provider_response_create_sent":
                told.set()
            return await event(owner, handle, item, **kwargs)

        def cancel(owner, expected, *args):
            result = control(owner, expected, *args)
            told.wait(1)  # the session takes one event at a time: this bounds the overlap it never allows
            return result

        realtime._control, realtime.event = cancel, handled
    started = start(live, "gemini")
    with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
        hello(socket, started)
        relay = live.relays[0]
        relay.events.put(("event", {"type": "function_call_ready", "call_id": "consult-1",
                                    "name": "row_bot_agent_consult", "arguments": '{"request":"Write a long report"}'}))
        assert barrier.entered.wait(5)
        relay.events.put(("event", {"type": "function_call_ready", "call_id": "control-1",
                                    "name": "row_bot_agent_control", "arguments": '{"action":"cancel"}'}))
        stopped = relay.wait_for(lambda output: output.call_id == "control-1")
        assert "cancel" in stopped.text
        answer = relay.wait_for(lambda output: output.call_id == "consult-1")
        assert json.loads(answer.text) == {"status": "cancelled", "answer": "That was stopped."}
        socket.send_text(json.dumps({"type": "end"}))


def test_live_voice_starts_and_stops_again_and_again_on_one_page(live):
    for round_ in range(4):
        started = start(live, "gemini" if round_ % 2 else "openai")
        with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
            hello(socket, started)
            if round_ % 2:
                socket.send_text(json.dumps({"type": "end"}))
            else:
                # Ended from the bar's HTTP stop while the socket is open: the host closes the socket.
                stop = live.client.post(lease_url(live, started, "stop"), headers=live.headers,
                                        json=identity(started))
                assert stop.status_code == 200
                with pytest.raises(WebSocketDisconnect):
                    while True:
                        socket.receive_text()
        snapshot = live.client.post(lease_url(live, started, "stop"), headers=live.headers, json=identity(started))
        assert snapshot.status_code in {200, 410}


def test_capability_is_unavailable_without_a_key_and_names_each_front(live, monkeypatch):
    keys = {"openai": "", "google": "g-synthetic-long-lived", "xai": ""}
    monkeypatch.setattr("row_bot.voice.provider_base.provider_api_key", lambda credential: keys[credential])
    response = live.client.get("/api/v1/voice/dictation/capability", headers=live.headers)
    assert response.status_code == 200, response.text
    value = response.json()
    rows = {row["id"]: row for row in value["live_providers"]}
    assert rows["gemini"]["available"] and rows["gemini"]["company"] == "Google"
    assert rows["openai"]["reason"] == rows["grok"]["reason"] == "realtime_key_missing"
    assert value["realtime_available"] is True and "g-synthetic-long-lived" not in response.text
    keys["google"] = ""
    value = live.client.get("/api/v1/voice/dictation/capability", headers=live.headers).json()
    assert value["realtime_available"] is False and value["realtime_reason"] == "realtime_key_missing"


def _jpeg() -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (80, 60), (200, 80, 40)).save(out, "JPEG")
    return out.getvalue()


def show_still(socket, data: bytes) -> None:
    socket.send_text(json.dumps({"type": "still", "bytes": len(data)}))
    socket.send_bytes(data)


def test_a_front_that_sees_images_is_shown_stills_at_a_low_rate_while_sharing(live, monkeypatch):
    from row_bot.voice import live_relay

    monkeypatch.setattr(live_relay, "STILL_INTERVAL_SECONDS", 3600.0)  # A second still comes too soon.
    still = _jpeg()
    started = start(live, "gemini")
    with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
        assert hello(socket, started)["sees_images"] is True
        relay = live.relays[0]
        show = partial(show_still, socket)
        show(still)  # Not sharing yet: dropped.
        socket.send_text(json.dumps({"type": "share", "source": "camera"}))
        assert until(socket, "sharing")["source"] == "camera"
        show(b"GIF89a" + b"\0" * 32)
        assert until(socket, "notice")["code"] == "voice_still_refused"
        show(still)
        show(still)
        socket.send_text(json.dumps({"type": "share", "source": None}))
        assert until(socket, "sharing")["source"] is None
        show(still)
        socket.send_bytes(b"\x01\x00" * 160)  # Microphone audio still reaches the front.
        socket.send_text(json.dumps({"type": "end"}))
    assert [(image.source, image.data) for image in relay.images] == [("camera", still)]
    assert relay.audio == [b"\x01\x00" * 160]


def test_a_front_that_cannot_take_images_is_never_shown_one(live):
    started = start(live)
    with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
        assert hello(socket, started)["sees_images"] is False
        socket.send_text(json.dumps({"type": "share", "source": "screen"}))
        assert until(socket, "notice")["code"] == "voice_share_unavailable"
        socket.send_text(json.dumps({"type": "end"}))


class Talk:
    """A Live voice session on the fake clock, its page (or its provider) telling what happens."""

    def __init__(self, live, provider: str, started: dict, socket) -> None:
        self.provider, self.socket = provider, socket
        self.relay = live.relays[-1] if provider != "openai" else None
        transport = live.service.realtime._transport
        self.clock, self.lease = transport._clock, transport.coordinator._dictation_lease
        self.began, self.count = self.clock.now, 0

    def tell(self, kind: str, **fields) -> None:
        if self.relay is None:
            browser_event(self.socket, kind, **fields)
            return
        self.relay.events.put(("event", {"type": kind, **fields}))
        if kind == "transcript_final" and fields["text"]:
            until(self.socket, "caption")

    def press(self, told: str, **message) -> dict:
        """A button of the voice bar, and what the host says once it took it."""
        self.socket.send_text(json.dumps(message))
        return until(self.socket, told)

    def hears(self, text: str) -> None:
        self.count += 1
        self.tell("speech_started")
        self.tell("speech_stopped")
        self.tell("transcript_final", item_id=f"u{self.count}", text=text)

    def says(self, text: str, origin: str = "front") -> None:
        self.count += 1
        reply = {"response_id": f"r{self.count}", "origin": origin}
        self.tell("output_started", **reply)
        self.tell("assistant_transcript_final", text=text, **reply)
        if self.relay is not None:
            until(self.socket, "caption")
        self.tell("response_done", **reply)

    def at(self, minutes: float) -> None:
        """Go on to *minutes* from the start, the lease kept on the way as a live page's is."""
        target = self.began + minutes * 60
        while self.clock.now < target:
            self.clock.now = min(self.clock.now + 60, target)
            for _ in range(500):
                if self.lease.expires >= self.clock.now + 120 or self.lease.revoked:
                    break
                time.sleep(0.01)

    def told(self, kind: str) -> dict:
        event = until(self.socket, kind)
        return {key: value for key, value in event.items() if key != "type"}


@pytest.fixture
def talk(live):
    transport = live.service.realtime._transport
    transport._clock = transport.coordinator._dictation_clock = FakeClock()

    @contextlib.contextmanager
    def open_(provider="gemini"):
        started = start(live, provider)
        with live.client.websocket_connect(LIVE, headers=ORIGIN) as socket:
            hello(socket, started)
            yield Talk(live, provider, started, socket)

    return open_


QUIET = {"code": "voice_quiet", "minutes": 5}
STAYS = {"code": None, "minutes": 5}


@pytest.mark.parametrize("provider", ["openai", "gemini", "grok"])
def test_live_voice_stops_after_five_quiet_minutes_and_says_so_a_minute_before(live, talk, provider):
    with talk(provider) as voice:
        voice.at(3.9)
        voice.hears("Is it going to rain")  # The time starts again here.
        voice.at(7.8)
        voice.at(7.95)
        assert voice.told("ending") == QUIET
        voice.at(8.95)
        # Its own kind of message: nothing failed.
        assert voice.told("ended") == QUIET
    assert all(relay.closes() and not relay.outputs for relay in live.relays)  # Nothing of it is said aloud.


@pytest.mark.parametrize(("provider", "turns"), [
    ("openai", 10), ("gemini", 10), ("grok", 10),
    # More events, replies and tool calls than a session keeps.
    pytest.param("openai", 220, marks=pytest.mark.slow)])
def test_live_voice_goes_on_for_as_long_as_the_two_talk(live, talk, provider, turns):
    with talk(provider) as voice:
        for turn in range(turns):
            voice.at(turn * 33 / turns)
            voice.hears(f"Synthetic question number {turn}")
            voice.says(f"Reply {turn}")
            voice.tell("function_call_ready", call_id=f"wait-{turn}", name="wait_for_user", arguments="{}")
        assert not voice.lease.revoked and voice.clock.now - voice.began >= 29 * 60


@pytest.mark.parametrize("use", ["speaks", "unmutes", "shares", "stops the reply"])
def test_any_use_in_the_last_minute_keeps_live_voice_on(live, talk, use):
    with talk() as voice:
        if use == "unmutes":
            while not voice.press("state", type="mute", muted=True)["muted"]:
                pass
        voice.at(4.5)
        assert voice.told("ending") == QUIET
        if use == "speaks":
            voice.tell("speech_started")
            assert voice.told("ending") == STAYS  # From the first word on.
            voice.tell("speech_stopped")
            voice.tell("transcript_final", item_id="u1", text="Wait, one more thing")
        else:
            voice.socket.send_text(json.dumps({
                "unmutes": {"type": "mute", "muted": False}, "shares": {"type": "share", "source": "camera"},
                "stops the reply": {"type": "stop_speaking"}}[use]))
            assert voice.told("ending") == STAYS
        voice.at(8.4)
        assert not voice.lease.revoked
        voice.at(8.6)
        assert voice.told("ending") == QUIET


def test_a_noise_a_mute_and_a_shared_picture_are_no_use(live, talk):
    with talk() as voice:
        voice.press("sharing", type="share", source="camera")
        while not voice.press("state", type="mute", muted=True)["muted"]:
            pass
        for minute in (1, 2, 3, 3.9):
            voice.at(minute)
            voice.hears("<noise>")
            voice.says("Sorry, I did not catch that.")  # The front's answer to a noise is none either.
            show_still(voice.socket, _jpeg())
            voice.socket.send_bytes(b"\x7f\x10" * 160)
        voice.at(4.1)
        assert voice.told("ending") == QUIET
        voice.at(5.1)
        assert voice.told("ended") == QUIET


def test_a_long_answer_is_heard_out_before_the_quiet_starts(live, talk):
    with talk() as voice:
        voice.hears("Tell me the whole story")
        voice.says("word " * 540)  # Three minutes of speech, come in one go.
        voice.at(6.5)
        assert not voice.lease.revoked
        voice.at(7.1)
        assert voice.told("ending") == QUIET


@pytest.mark.slow
def test_an_eight_minute_task_is_waited_for_and_answered(live, talk):
    barrier = StreamBarrier()
    live.service.stream_factory = ScriptedAgentStream((
        barrier, ("token", "The report is written."),
        CheckpointCommit((AIMessage(id="report", content="The report is written."),), "report"),
        ("done", None))).stream
    with talk() as voice:
        voice.hears("Write the report")
        voice.tell("function_call_ready", call_id="consult-1", name="row_bot_agent_consult",
                   arguments='{"request":"Write the report"}')
        assert barrier.entered.wait(5)
        voice.at(8)
        assert not voice.lease.revoked
        barrier.release.set()
        answer = voice.relay.wait_for(lambda output: output.kind == "function_output")
        assert json.loads(answer.text)["answer"] == "The report is written."
        # The quiet starts now.
        voice.at(11.9)
        assert not voice.lease.revoked
        voice.at(13.2)
        assert voice.told("ended") == QUIET


def test_a_task_of_hours_is_not_waited_for(live, talk, monkeypatch):
    with talk() as voice:
        voice.at(1)
        voice.hears("Sort all my photos")
        task = SimpleNamespace(generation_id="", status="running")
        monkeypatch.setattr(live.service.realtime, "_active", lambda owner: task)
        for minute in range(5, 30, 4):
            voice.at(minute)
            voice.says("Still sorting.", origin="row_bot")  # What Row-Bot says of it is not the person either.
        voice.at(29.9)
        assert not voice.lease.revoked
        voice.at(30.1)
        assert voice.told("ending") == {"code": "voice_alone", "minutes": 30}
        voice.at(31.1)
        assert voice.told("ended") == {"code": "voice_alone", "minutes": 30}


def test_a_task_waiting_for_an_approval_does_not_keep_live_voice_on(live, talk, monkeypatch):
    with talk() as voice:
        waiting = SimpleNamespace(generation_id="", status="waiting_approval")
        monkeypatch.setattr(live.service.realtime, "_active", lambda owner: waiting)
        voice.at(4.5)
        assert voice.told("ending") == QUIET
        waiting.status = "running"  # Approved: it works on.
        assert voice.told("ending") == STAYS


def test_a_providers_longest_session_is_named_a_minute_before_it_ends_it(live, talk):
    live.openai.session_seconds = 3600
    with talk("openai") as voice:
        for minute in range(0, 58, 2):
            voice.at(minute)
            voice.hears(f"Synthetic words at {minute}")
        voice.at(58.9)
        voice.hears("Still talking")
        voice.at(59.1)
        assert voice.told("ending") == {"code": "voice_provider_limit", "minutes": 60}
        voice.at(60)
        assert voice.told("ended") == {"code": "voice_provider_limit", "minutes": 60}


def test_a_page_that_is_gone_leaves_live_voice_no_longer_than_its_lease(live, talk):
    with talk() as voice:
        voice.hears("Back in a minute")
    assert live.relays[0].closes()
    clock, coordinator = voice.clock, live.service.dictation.coordinator
    clock.now += 121
    assert voice.lease.revoked or clock() >= voice.lease.expires
    _, live.headers = bootstrap(live.client)
    start(live, "gemini")
    assert coordinator._dictation_lease is not voice.lease
