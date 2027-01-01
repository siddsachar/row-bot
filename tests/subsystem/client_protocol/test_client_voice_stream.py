"""The Row-Bot Voice socket: ticket, origin and session binding, and a spoken turn end to end.

The engine runs with fake speech and turn models; the agent is the scripted
normal-chat stream. No audio device, model or network is used.
"""
# ruff: noqa: F811 -- shared isolated fixtures.
from __future__ import annotations

import json
import struct
import threading
import time
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from starlette.websockets import WebSocketDisconnect

from row_bot.voice.client_transport import DictationError
from row_bot.voice.coordinator import VoiceSessionCoordinator
from row_bot.voice.provider_base import VoiceProviderError
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream
from tests.helpers.voice_fakes import (
    EVENT_SECONDS, SILENT, VOICED, FakeClock, FakeSpeechToText, fake_browser_speech, fake_engine_parts, receive_before,
)
from tests.subsystem.client_protocol.test_protocol_application import (  # noqa: F401
    _client, _command, _remote_client, service,
)
from tests.subsystem.client_protocol.test_protocol_security import bootstrap
from tests.subsystem.voice.test_dictation_lifecycle import Voice

pytestmark = pytest.mark.subsystem
STREAM = "ws://localhost/api/v1/voice/stream"


def _bind(service, *finals: str):
    clock = FakeClock()
    stt = FakeSpeechToText(clock, *finals)
    engine = SimpleNamespace(readiness=lambda: None, build=lambda: fake_engine_parts(clock, stt))
    voice = Voice()
    service.bind_voice(VoiceSessionCoordinator(), browser_service=lambda: fake_browser_speech(voice),
                       voice_engine=engine)
    service.talk.tick_seconds = 0.05
    service.readiness_factory = lambda controls: True
    return stt


def _conversation(client, headers):
    result = _command(client, headers, "conversation.create", {"title": "Synthetic voice"})
    assert result.status_code == 200
    conversation = result.json()["conversation_id"]
    body = {"request_id": str(uuid4()), "conversation_revision": result.json()["revision"],
            "model_selection": {"provider_id": "fixture", "model_ref": "model:fixture:model"}, "write_targets": []}
    return conversation, body


def _start(client, headers, conversation, body):
    response = client.post(f"/api/v1/conversations/{conversation}/voice/talk", headers=headers, json=body)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def voice(service):
    stt = _bind(service, "Synthetic spoken request")
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation, body = _conversation(client, headers)
        yield SimpleNamespace(client=client, headers=headers, conversation=conversation, body=body,
                              service=service, stt=stt)
    service.close_voice()


def _end(socket) -> None:
    """End the session and wait for the server to close it, so its clean-up (the lease's end) has run.

    Leaving the socket's block without waiting closes it from this side and cancels the server's task, which can
    still be cleaning up: what the test checks next would race it (macOS nightly, 13 Dec).
    """
    socket.send_text(json.dumps({"type": "end"}))
    deadline = time.monotonic() + EVENT_SECONDS
    while receive_before(socket, "the socket to close", deadline)["type"] != "websocket.close":
        pass


def _until(socket, kind: str, *, limit: int = 400) -> dict:
    deadline, last = time.monotonic() + EVENT_SECONDS, "nothing"
    for _ in range(limit):
        message = receive_before(socket, f"a {kind} event (last came {last})", deadline)
        if message["type"] == "websocket.close":
            raise AssertionError(f"closed ({message.get('code')}) before a {kind} event")
        if message.get("text"):
            event = json.loads(message["text"])
            last = event["type"]
            if last == kind:
                return event
    raise AssertionError(f"no {kind} event")


def _played(socket, text: str) -> None:
    """Play *text*'s speech as the page does: once all of its audio came, say that nothing is left to play."""
    deadline = time.monotonic() + EVENT_SECONDS
    pieces, size = 0, 0
    while size < 480 * len(text):  # The fake voice's 10 ms a character.
        message = receive_before(socket, "the rest of its audio", deadline)
        if message.get("bytes"):
            pieces, size = pieces + 1, size + len(message["bytes"]) - 5
    socket.send_text(json.dumps({"type": "playback", "state": "idle", "played": pieces}))


def _refused(client, ticket, *, origin="http://localhost"):
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(STREAM, headers={"Origin": origin}) as socket:
            socket.send_text(json.dumps({"type": "hello", "ticket": ticket}))
            socket.receive_text()
    return closed.value.code


@pytest.mark.parametrize("missing", ["kokoro_model_missing", "whisper_model_missing"])
def test_talk_says_what_it_needs_before_anyone_starts_it(voice, missing):
    """5.5.2 T31: without the voice it answers in, Talk was offered as ready and could never start."""
    def reason() -> str:
        found = voice.client.get("/api/v1/voice/dictation/capability", headers=voice.headers).json()
        assert found["talk_available"] is True
        return found["talk_reason"]

    voice.service.talk.engine.readiness = lambda: missing
    assert reason() == missing
    refused = voice.client.post(f"/api/v1/conversations/{voice.conversation}/voice/talk", headers=voice.headers,
                                json=voice.body)
    assert refused.status_code == 409 and refused.json()["code"] == missing

    voice.service.talk.engine.readiness = lambda: None  # Installed: the same page can start it.
    assert reason() == "available"


def test_the_socket_needs_a_live_single_use_ticket(voice):
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    assert _refused(voice.client, "not-a-ticket-but-long-enough") == 1008
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
        socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        ready = _until(socket, "ready")
        assert ready["input_sample_rate"] == 16000 and ready["captions"] is True
        _end(socket)
    # Used once: the same ticket never opens a second socket.
    assert _refused(voice.client, started["ticket"]) == 1008
    # Ending from the bar stops the lease, and its ticket route refuses afterwards.
    handle = started["snapshot"]["handle"]
    url = f"/api/v1/conversations/{voice.conversation}/voice/talk/{handle['lease_id']}/ticket"
    identity = {"voice_session_id": handle["voice_session_id"], "server_epoch": handle["server_epoch"]}
    assert voice.client.post(url, headers=voice.headers, json=identity).status_code == 410


@pytest.fixture
def late(monkeypatch):
    """The server loop's clock stands still, so how slow this computer is adds nothing; `late(seconds)` moves it."""
    import asyncio

    now = [time.monotonic()]
    monkeypatch.setattr(asyncio.BaseEventLoop, "time", lambda loop: now[0])

    def by(seconds: float) -> None:
        now[0] += seconds

    return by


def test_a_hello_the_server_reads_late_still_opens_voice(voice, late):
    """5.6 S10: a cold Talk stalled the server's event loop 5.3 s, and the hello was waited for 5 s, so the socket
    closed with its hello on the way. The hello is waited for while its ticket lives."""
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
        late(6.0)  # The server's loop runs 6 s late before it reads the hello.
        socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        _until(socket, "ready")
        _end(socket)


def test_a_socket_opened_before_its_ticket_still_waits_for_the_hello(voice, late):
    """A window may open the socket and then ask for its ticket: with no ticket alive yet, the hello is still
    waited for a few seconds, not closed at once."""
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
        late(4.0)  # The ticket comes 4 s after the socket opened.
        started = _start(voice.client, voice.headers, voice.conversation, voice.body)
        socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        _until(socket, "ready")
        _end(socket)


def test_an_unknown_or_expired_ticket_is_still_refused(voice, monkeypatch):
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    assert _refused(voice.client, "not-a-ticket-but-long-enough") == 1008
    later = time.monotonic() + 31  # The ticket's 30 seconds are over.
    monkeypatch.setattr(voice.service.talk, "_clock", lambda: later)
    assert _refused(voice.client, started["ticket"]) == 1008


@pytest.mark.parametrize(("failure", "code"), [
    (VoiceProviderError("speech_model_missing"), "speech_model_missing"),
    (VoiceProviderError("speech_engine_closed"), "speech_engine_closed"),
    (OSError("the model file could not be read"), "voice_start_failed"),
])
def test_voice_that_cannot_start_says_why_before_it_closes(voice, failure, code):
    """The bar said only "Voice disconnected." when the host's models failed to load: it hears the reason first."""
    def warm() -> None:
        raise failure

    voice.stt.warm = warm
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
        socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        assert _until(socket, "error") == {"type": "error", "code": code}
        assert socket.receive()["type"] == "websocket.close"


def test_a_reloaded_page_starts_voice_at_once_but_never_over_a_live_session(voice):
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    _, reloaded = bootstrap(voice.client)  # The same person's new page.
    again = {**voice.body, "request_id": str(uuid4())}
    url = f"/api/v1/conversations/{voice.conversation}/voice/talk"
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
        socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        _until(socket, "ready")
        busy = voice.client.post(url, headers=reloaded, json=again)
        assert busy.status_code == 429 and busy.json()["code"] == "voice_session_busy"
    # The old page went without ending voice: once its socket is gone, the new one isn't kept waiting.
    deadline = time.monotonic() + 10
    while (reply := voice.client.post(url, headers=reloaded, json=again)).status_code == 429:
        assert time.monotonic() < deadline
        time.sleep(0.5)  # Asked more often, the start's rate limit refuses it too.
    assert reply.status_code == 200, reply.text


def test_a_voice_socket_cut_off_while_it_ends_still_lets_go_of_voice(voice):
    import anyio

    from row_bot.voice.client_duplex import run_socket_session, session_settings

    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    redeemed = voice.service.talk.redeem(started["ticket"])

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
            await run_socket_session(voice.service.talk, redeemed, link=Link(), receive=anyio.sleep_forever,
                                     validate=lambda: None, revalidate=revalidate, settings=session_settings())

        async with anyio.create_task_group() as group:
            group.start_soon(run)
            await ready.wait()
            group.cancel_scope.cancel()  # Every wait in its clean-up is refused too.

    anyio.run(cut_off)
    _, reloaded = bootstrap(voice.client)  # The same person's new page.
    _start(voice.client, reloaded, voice.conversation, {**voice.body, "request_id": str(uuid4())})


def _fresh_ticket(voice, started, headers):
    handle = started["snapshot"]["handle"]
    return voice.client.post(
        f"/api/v1/conversations/{voice.conversation}/voice/talk/{handle['lease_id']}/ticket", headers=headers,
        json={"voice_session_id": handle["voice_session_id"], "server_epoch": handle["server_epoch"]})


def test_a_page_takes_its_own_voice_back_before_the_server_notices_its_lost_connection(voice):
    """U176: a phone goes from Wi-Fi to mobile data. The page's end of the connection is gone and it reconnects at
    once, while the server still holds the old one: voice goes on, and the old one ends as any dropped one does."""
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    _, other = bootstrap(voice.client)  # The same person's other window.
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as lost:
        lost.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        _until(lost, "ready")
        # Another window can't have it: not by a ticket for this session, nor by a start of its own.
        assert _fresh_ticket(voice, started, other).status_code == 403
        busy = voice.client.post(f"/api/v1/conversations/{voice.conversation}/voice/talk", headers=other,
                                 json={**voice.body, "request_id": str(uuid4())})
        assert busy.status_code == 429 and busy.json()["code"] == "voice_session_busy"

        ticket = _fresh_ticket(voice, started, voice.headers).json()["ticket"]
        with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as back:
            back.send_text(json.dumps({"type": "hello", "ticket": ticket}))
            _until(back, "ready")
            deadline = time.monotonic() + EVENT_SECONDS
            while receive_before(lost, "the lost connection to close", deadline)["type"] != "websocket.close":
                pass
            # It is held as before: this chat's turns are spoken, and another window still waits its turn.
            assert voice.service.voice_live(voice.conversation)
            busy = voice.client.post(f"/api/v1/conversations/{voice.conversation}/voice/talk", headers=other,
                                     json={**voice.body, "request_id": str(uuid4())})
            assert busy.status_code == 429 and busy.json()["code"] == "voice_session_busy"
            _end(back)
    _start(voice.client, other, voice.conversation, {**voice.body, "request_id": str(uuid4())})


@pytest.mark.parametrize("noticed", [False, True])
def test_pressing_talk_again_takes_the_place_of_the_pages_lost_voice(voice, noticed):
    """U198: the network went and Talk ended in the page, whose stop never came. The server holds that session, for
    minutes once it has *noticed* the lost connection: the page's next Talk starts at once, and it lets go."""
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    _, other = bootstrap(voice.client)  # The same person's other window.
    url = f"/api/v1/conversations/{voice.conversation}/voice/talk"
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as lost:
        lost.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        _until(lost, "ready")
        # Dictate beside a Talk that runs never ends it.
        dictate = voice.client.post(f"/api/v1/conversations/{voice.conversation}/voice/dictation",
                                    headers=voice.headers, json={"request_id": str(uuid4())})
        assert dictate.status_code == 429 and dictate.json()["code"] == "voice_session_busy"
        if noticed:
            lost.close()
            assert _soon(lambda: not voice.service.voice_live(voice.conversation))
        again = _start(voice.client, voice.headers, voice.conversation, {**voice.body, "request_id": str(uuid4())})
        # The one it replaced is over for good, should it come back.
        refused = _fresh_ticket(voice, started, voice.headers)
        assert refused.status_code == 410 and refused.json()["code"] == "voice_session_expired"
        with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
            socket.send_text(json.dumps({"type": "hello", "ticket": again["ticket"]}))
            _until(socket, "ready")
            if not noticed:
                deadline = time.monotonic() + EVENT_SECONDS
                while receive_before(lost, "the lost connection to close", deadline)["type"] != "websocket.close":
                    pass
            assert voice.service.voice_live(voice.conversation)
            busy = voice.client.post(url, headers=other, json={**voice.body, "request_id": str(uuid4())})
            assert busy.status_code == 429 and busy.json()["code"] == "voice_session_busy"
            _end(socket)


@pytest.mark.slow
def test_a_card_that_waits_stays_when_talk_starts_again_and_a_yes_does_not_answer_it(service):
    """U198: the new Talk never asked about the card, so what is said in it is the person's next message."""
    _bind(service, "Tidy my files", "Yes, go ahead.")
    said, answers = [], []

    def stream(text, _enabled, _config, *, stop_event=None):
        said.append(text)
        if len(said) == 1:
            yield "interrupt", [{"__interrupt_id": "card-1", "tool": "workspace_move_file",
                                 "label": "Move / rename file", "description": "Move / rename file: 'a.md'",
                                 "args": {"source_path": "a.md", "destination_path": "notes/a.md"}}]
        else:
            yield "token", "Yes to what?"
            yield "done", None

    def resume(_enabled, _config, approved, *, interrupt_ids=None, stop_event=None):
        answers.append(approved)
        yield "done", None

    service.stream_factory, service.resume_factory = stream, resume
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation, body = _conversation(client, headers)
        started = _start(client, headers, conversation, body)
        with client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as lost:
            lost.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
            _until(lost, "ready")
            for frame in [VOICED] * 30 + [SILENT] * 20:
                lost.send_bytes(frame)
            card = _until(lost, "approval", limit=2000)["approval_id"]
            for run in service.registry.active(conversation):
                assert run.producer_done.wait(EVENT_SECONDS)
            again = _start(client, headers, conversation, {**body, "request_id": str(uuid4())})
            with client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
                socket.send_text(json.dumps({"type": "hello", "ticket": again["ticket"]}))
                _until(socket, "ready")
                assert service.get_approval(card)["status"] == "pending"
                for frame in [VOICED] * 30 + [SILENT] * 20:
                    socket.send_bytes(frame)
                assert _caption(socket, role="assistant")["text"] == "Yes to what?"
                _end(socket)
        assert said == ["Tidy my files", "Yes, go ahead."] and answers == []
    service.close_voice()


def _soon(happened) -> bool:
    deadline = time.monotonic() + EVENT_SECONDS
    while not happened() and time.monotonic() < deadline:
        time.sleep(0.01)
    return happened()


def test_another_devices_voice_session_is_never_taken_over(voice):
    _start(voice.client, voice.headers, voice.conversation, voice.body)
    transport = voice.service.dictation
    holder = transport.coordinator._dictation_lease.owner
    other = replace(holder, client_session_id=str(uuid4()), access_binding="session:another-device:http://localhost")
    with pytest.raises(DictationError, match="voice_session_busy"):
        transport.start(other, request_id=str(uuid4()), validate=lambda: None)


def test_another_origin_or_a_stopped_lease_is_refused(voice):
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    assert _refused(voice.client, started["ticket"], origin="http://evil.example") == 1008
    with pytest.raises(WebSocketDisconnect):
        with voice.client.websocket_connect(STREAM) as socket:  # No Origin at all.
            socket.receive_text()
    handle = started["snapshot"]["handle"]
    ticket = voice.client.post(
        f"/api/v1/conversations/{voice.conversation}/voice/talk/{handle['lease_id']}/ticket",
        headers=voice.headers,
        json={"voice_session_id": handle["voice_session_id"], "server_epoch": handle["server_epoch"]}).json()["ticket"]
    stop = voice.client.post(
        f"/api/v1/conversations/{voice.conversation}/voice/talk/{handle['lease_id']}/stop", headers=voice.headers,
        json={"voice_session_id": handle["voice_session_id"], "server_epoch": handle["server_epoch"]})
    assert stop.status_code == 200
    assert _refused(voice.client, ticket) == 1008


def test_a_signed_out_device_loses_its_open_voice_socket(service):
    _bind(service)
    client, active = _remote_client(service)
    with client:
        _, headers = bootstrap(client)
        conversation, body = _conversation(client, headers)
        started = _start(client, headers, conversation, body)
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
                socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
                _until(socket, "ready")
                active["value"] = False
                socket.send_bytes(SILENT)
                while True:  # Nothing more arrives: the server closes the socket.
                    socket.receive_text()
    service.close_voice()


def test_speech_sent_while_the_host_loads_its_models_is_heard_from_its_first_frame(voice):
    # A cold start: the client sends what the person said from the microphone's opening, before the host
    # has loaded its speech models and said it listens. All of it must reach speech to text.
    warming = threading.Event()
    voice.stt.warm = lambda: warming.wait(5)
    voice.service.stream_factory = ScriptedAgentStream((("token", "Paris."), ("done", None))).stream
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    speech = [VOICED] * 30
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
        socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        for frame in speech + [SILENT] * 20:
            socket.send_bytes(frame)
        warming.set()
        _until(socket, "ready")
        assert _caption(socket, role="user", final=True)["text"] == "Synthetic spoken request"
        _end(socket)
    assert bytes(voice.stt.streams[0].audio).startswith(b"".join(speech))


@pytest.mark.slow
def test_a_spoken_turn_runs_the_normal_agent_and_its_answer_comes_back_as_speech(voice):
    heard = []
    scripted = ScriptedAgentStream((("token", "Hello there. "), ("token", "How can I help?"),
                                    CheckpointCommit((AIMessage(id="spoken-answer",
                                                                content="Hello there. How can I help?"),),
                                                     "spoken-answer"), ("done", None)))

    def stream(text, *args, **kwargs):
        heard.append(text)
        yield from scripted.stream(text, *args, **kwargs)

    voice.service.stream_factory = stream
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    captions, audio = [], 0
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
        socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        _until(socket, "ready")
        for frame in [VOICED] * 30 + [SILENT] * 20:
            socket.send_bytes(frame)
        deadline = time.monotonic() + EVENT_SECONDS
        for _ in range(400):
            message = receive_before(socket, "both sentences", deadline)
            if message.get("bytes"):
                kind, segment = struct.unpack("<BI", message["bytes"][:5])
                assert kind == 1 and segment >= 1
                audio += len(message["bytes"]) - 5
            elif message.get("text"):
                event = json.loads(message["text"])
                if event["type"] == "caption" and event["final"] and event["text"]:
                    captions.append((event["role"], event["text"]))
                if ("assistant", "How can I help?") in captions:
                    break
        _end(socket)
    assert ("user", "Synthetic spoken request") in captions
    assert [text for role, text in captions if role == "assistant"] == ["Hello there.", "How can I help?"]
    assert audio > 0
    assert any("Synthetic spoken request" in text for text in heard)
    assert voice.service.dictation.coordinator._dictation_lease.revoked


def _call(call_id, name):
    return {"id": call_id, "name": name, "args": {}, "type": "tool_call"}


def _spoken_turn(voice, *steps, last: str):
    """One spoken turn over the socket, run by *steps*; returns what was said aloud and the run's configs."""
    configs = []
    scripted = ScriptedAgentStream(tuple(steps))

    def stream(text, tools, config, *, stop_event=None):
        configs.append(config["configurable"])
        yield from scripted.stream(text, tools, config, stop_event=stop_event)

    voice.service.stream_factory = stream
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    said = []
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
        socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        _until(socket, "ready")
        for frame in [VOICED] * 30 + [SILENT] * 20:
            socket.send_bytes(frame)
        deadline = time.monotonic() + EVENT_SECONDS
        for _ in range(2000):
            message = receive_before(socket, f"{last!r} to be said", deadline)
            if message.get("text"):
                event = json.loads(message["text"])
                if event["type"] == "caption" and event["role"] == "assistant":
                    said.append(event["text"])
                    if event["text"] == last:
                        break
        _end(socket)
    return said, configs


@pytest.mark.slow
def test_a_multi_agent_turn_speaks_its_whole_answer_never_its_tool_results(voice):
    final = " ".join(f"Helper finding {index} is worth hearing." for index in range(1, 9))
    said, configs = _spoken_turn(voice, ("token", "Let me ask two helpers. "), ("token", final), CheckpointCommit((
        AIMessage(id="plan", content="Let me ask two helpers.", tool_calls=[_call("call-delegate", "delegate_work")]),
        ToolMessage(content="Started helpers A and B.", tool_call_id="call-delegate", name="delegate_work"),
        AIMessage(id="wait", content="", tool_calls=[_call("call-wait", "agent_wait")]),
        ToolMessage(content="Helper A: private tool output.", tool_call_id="call-wait", name="agent_wait"),
        AIMessage(id="final", content=final)), "final"), ("done", None),
        last="Helper finding 8 is worth hearing.")
    # A spoken turn runs in voice mode, and the whole answer is heard, with no cap.
    assert configs and all(config.get("voice_mode") is True for config in configs)
    assert said == ["Let me ask two helpers."] + [f"Helper finding {index} is worth hearing." for index in range(1, 9)]
    assert not any("private tool output" in text or "Started helpers" in text for text in said)


@pytest.mark.slow
def test_a_final_answer_written_with_a_tool_call_is_spoken_without_the_code(voice):
    answer = 'I saved that to your notes. Here is the gist: buy milk.\n```json\n{"note": "buy milk"}\n```'
    said, _ = _spoken_turn(voice, ("token", answer), CheckpointCommit((
        AIMessage(id="final", content=answer, tool_calls=[_call("call-save", "save_note")]),
        ToolMessage(content='{"saved": true}', tool_call_id="call-save", name="save_note")), "final"),
        ("done", None), last="Here is the gist: buy milk.")
    assert said == ["I saved that to your notes.", "Here is the gist: buy milk."]


def _typed(voice, text: str) -> str:
    response = _command(voice.client, voice.headers, "conversation.submit", {
        "submission_id": str(uuid4()), "text": text, "attachment_refs": [],
        "model_selection": voice.body["model_selection"], "write_targets": []},
        target=voice.conversation, revision=voice.body["conversation_revision"])
    assert response.status_code == 202, response.text
    return response.json()["generation_id"]


def _recording(voice):
    configs = []

    def stream(text, tools, config, *, stop_event=None):
        configs.append(config["configurable"])
        yield from ScriptedAgentStream((("token", "Typed answer, heard aloud. "), ("done", None))).stream(
            text, tools, config, stop_event=stop_event)

    voice.service.stream_factory = stream
    return configs


@pytest.mark.slow
def test_typed_turns_while_voice_listens_run_in_voice_mode_and_are_spoken(voice):
    configs = _recording(voice)
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
        socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        _until(socket, "ready")
        first = _typed(voice, "Typed while voice is on")
        caption = _until(socket, "caption", limit=2000)
        while caption.get("role") != "assistant":
            caption = _until(socket, "caption", limit=2000)
        assert caption["text"] == "Typed answer, heard aloud."
        _end(socket)
    assert voice.service.registry.conversation_generation(voice.conversation, first).producer_done.wait(5)
    assert configs[-1].get("voice_mode") is True
    # With voice ended, a typed turn is text only again.
    run = _typed(voice, "Typed after voice")
    assert voice.service.registry.conversation_generation(voice.conversation, run).producer_done.wait(5)
    assert not configs[-1].get("voice_mode")


@pytest.mark.parametrize("listening", [True, False])
def test_a_typed_turn_runs_in_voice_mode_only_while_voice_listens(voice, listening):
    configs = _recording(voice)
    listener = lambda event, handle: None  # noqa: E731 -- a voice session's listener
    listener.live = lambda: listening  # Paused (or ended) sessions do not listen.
    voice.service.voice_listeners[voice.conversation] = listener
    try:
        run = _typed(voice, "Typed with voice open")
        assert voice.service.registry.conversation_generation(voice.conversation, run).producer_done.wait(5)
    finally:
        voice.service.voice_listeners.pop(voice.conversation, None)
    assert configs and bool(configs[-1].get("voice_mode")) is listening


def _caption(socket, **match) -> dict:
    while True:
        caption = _until(socket, "caption", limit=2000)
        if all(caption.get(key) == value for key, value in match.items()):
            return caption


@pytest.mark.slow
def test_a_spoken_yes_after_the_summary_approves_an_undoable_action_through_the_card(service):
    stt = _bind(service, "Tidy my files", "Yes, go ahead.")
    answers = []

    def stream(_text, _enabled, _config, *, stop_event=None):
        yield "interrupt", [{"__interrupt_id": "card-1", "tool": "workspace_move_file", "label": "Move / rename file",
                             "description": "Move / rename file: 'a.md' to 'notes/a.md'",
                             "args": {"source_path": "a.md", "destination_path": "notes/a.md"}}]

    def resume(_enabled, _config, approved, *, interrupt_ids=None, stop_event=None):
        answers.append(approved)
        yield "token", "Moved it."
        yield "done", None

    service.stream_factory, service.resume_factory = stream, resume
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation, body = _conversation(client, headers)
        started = _start(client, headers, conversation, body)
        with client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
            socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
            _until(socket, "ready")
            for frame in [VOICED] * 30 + [SILENT] * 20:
                socket.send_bytes(frame)
            asked = _until(socket, "approval", limit=2000)
            assert asked["voice"] is True and asked["card"]["action_label"] == "workspace_move_file"
            # The client sends back the title its card shows; that is what is said.
            socket.send_text(json.dumps({"type": "approval_title", "approval_id": asked["approval_id"],
                                         "title": "Move a file?"}))
            summary = _caption(socket, kind="approval")
            assert summary["text"] == "I need your OK. Move a file? Say yes or no, or tap the card."
            _played(socket, summary["text"])
            for frame in [VOICED] * 30 + [SILENT] * 20:
                socket.send_bytes(frame)
            assert _until(socket, "approval", limit=2000)["approval_id"] == ""
            assert _caption(socket, role="assistant")["text"] == "Moved it."
            _end(socket)
    assert answers == [True]
    assert [text for text, _ in stt.finished] == ["Tidy my files", "Yes, go ahead."]
    service.close_voice()


@pytest.mark.slow
@pytest.mark.parametrize("noticed", [True, False], ids=["after-a-drop", "before-the-server-notices"])
def test_a_yes_said_after_voice_comes_back_never_answers_the_card(service, noticed):
    """Only the connection that asked about a card takes a spoken answer to it: a yes said after it was lost is the
    person's next message and approves nothing, whether or not the server had noticed (U176)."""
    _bind(service, "Tidy my files", "Yes, go ahead.")
    said, answers = [], []

    def stream(text, _enabled, _config, *, stop_event=None):
        said.append(text)
        if len(said) > 1:
            yield "token", "Yes to what?"
            yield "done", None
            return
        yield "interrupt", [{"__interrupt_id": "card-1", "tool": "workspace_move_file", "label": "Move / rename file",
                             "description": "Move / rename file: 'a.md' to 'notes/a.md'",
                             "args": {"source_path": "a.md", "destination_path": "notes/a.md"}}]

    def resume(_enabled, _config, approved, *, interrupt_ids=None, stop_event=None):
        answers.append(approved)
        yield "done", None

    service.stream_factory, service.resume_factory = stream, resume
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation, body = _conversation(client, headers)
        voice = SimpleNamespace(client=client, conversation=conversation)
        started = _start(client, headers, conversation, body)
        with client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as lost:
            lost.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
            _until(lost, "ready")
            for frame in [VOICED] * 30 + [SILENT] * 20:
                lost.send_bytes(frame)
            asked = _until(lost, "approval", limit=2000)
            assert asked["voice"] is True
            # A person speaks long after the turn that asked has ended. Said while it still ends, the same words wait
            # as a follow-up (test_voice_approvals.py), so the test may not race it.
            for run in service.registry.active(conversation):
                assert run.producer_done.wait(EVENT_SECONDS)
            ticket = _fresh_ticket(voice, started, headers).json()["ticket"]
            if noticed:
                lost.close()
            with client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as back:
                back.send_text(json.dumps({"type": "hello", "ticket": ticket}))
                _until(back, "ready")
                for frame in [VOICED] * 30 + [SILENT] * 20:
                    back.send_bytes(frame)
                _caption(back, role="user", text="Yes, go ahead.")
                assert _caption(back, role="assistant")["text"] == "Yes to what?"
                _end(back)
        assert said == ["Tidy my files", "Yes, go ahead."] and answers == []
        assert service.get_approval(asked["approval_id"])["status"] == "cancelled"  # As a typed message does.
    service.close_voice()


def _jpeg() -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (96, 64), (30, 90, 160)).save(out, "JPEG")
    return out.getvalue()


@pytest.mark.slow
def test_a_spoken_turn_while_sharing_carries_the_still_as_an_image_of_the_persons_message(voice, monkeypatch):
    from row_bot import threads, vision_runtime
    from row_bot.application import workspace_setup
    from row_bot.application.attachments import read_attachment

    monkeypatch.setattr(workspace_setup, "sees_images", lambda model_ref: None)  # Not known not to: it may.

    looked = []

    class Vision:
        enabled = True

        def effective_model(self, chat_model=None):
            return chat_model or ""

        def analyze(self, data, question, *, chat_model=None):
            looked.append(data)
            return "A blue card held up to the camera."

    monkeypatch.setattr(vision_runtime, "get_vision_service", lambda: Vision())
    heard = []
    scripted = ScriptedAgentStream((("token", "That is a blue card."), ("done", None)))

    def stream(text, *args, **kwargs):
        heard.append(text)
        yield from scripted.stream(text, *args, **kwargs)

    voice.service.stream_factory = stream
    still = _jpeg()
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
        socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        assert _until(socket, "ready")["sees_images"] is True
        socket.send_text(json.dumps({"type": "share", "source": "camera"}))
        assert _until(socket, "sharing")["source"] == "camera"
        for frame in [VOICED] * 30 + [SILENT] * 20:
            socket.send_bytes(frame)
        _until(socket, "look")
        socket.send_text(json.dumps({"type": "still", "bytes": len(still)}))
        socket.send_bytes(still)
        caption = _until(socket, "caption", limit=2000)
        while caption.get("role") != "assistant":
            caption = _until(socket, "caption", limit=2000)
        _end(socket)
    # The agent read the still as an attached image, already described for it.
    assert looked == [still]
    assert heard and "[Attached image: Live camera.jpg" in heard[0]
    assert "A blue card held up to the camera." in heard[0]
    # The chat shows it as part of the person's message, saved like an image they attached.
    person = [message for message in threads.get_latest_checkpoint_messages(voice.conversation)
              if getattr(message, "type", "") == "human"][-1]
    attached = person.additional_kwargs["platform_attachments"]
    assert [(item["name"], item["mime_type"]) for item in attached] == [("Live camera.jpg", "image/jpeg")]
    assert read_attachment(attached[0]["attachment_ref"])[1] == still


def test_a_model_known_not_to_see_images_is_never_sent_a_still(voice, monkeypatch):
    from row_bot.application import workspace_setup

    monkeypatch.setattr(workspace_setup, "sees_images", lambda model_ref: False)
    started = _start(voice.client, voice.headers, voice.conversation, voice.body)
    with voice.client.websocket_connect(STREAM, headers={"Origin": "http://localhost"}) as socket:
        socket.send_text(json.dumps({"type": "hello", "ticket": started["ticket"]}))
        assert _until(socket, "ready")["sees_images"] is False
        socket.send_text(json.dumps({"type": "share", "source": "screen"}))
        assert _until(socket, "notice")["code"] == "voice_share_unavailable"
        _end(socket)
