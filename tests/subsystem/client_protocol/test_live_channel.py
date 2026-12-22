"""One app-wide push channel for background state (B407).

Every open client hears which background state changed (a workflow run, an
approval, the conversation list) on one authenticated stream, and reads it
again through the normal APIs. The stream carries topic names and revisions,
never content.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from row_bot.api.v1.routes import create_client_platform_app
from row_bot.api.v1.schemas import LiveFrame
from row_bot.api.v1.security import ClientSecurity
from row_bot.application import live_updates as live_module
from row_bot.application.live_updates import TOPICS, LiveUpdates
from tests.subsystem.client_protocol.test_protocol_security import Service, bootstrap
from tests.helpers.access import person_window

pytestmark = pytest.mark.subsystem


@pytest.fixture
def live(monkeypatch):
    fresh = LiveUpdates()
    monkeypatch.setattr(live_module, "live_updates", fresh)
    return fresh


def live_client():
    security = ClientSecurity("fixture", clock=lambda: 10.0)
    app = create_client_platform_app(Service(), security=security, choices=lambda: {"models": [], "capabilities": []}, session_authenticator=person_window)
    return app, security


def quiet_service():
    """One conversation in which nothing happens."""
    service = Service()
    service.snapshot = lambda conversation: {
        "conversation_id": conversation, "server_epoch": service.server_epoch, "projection_revision": "0",
        "cursor": "0", "checkpoint_revision": "", "rows": [], "generation": None}
    service.events_since = lambda *_: {"server_epoch": service.server_epoch, "snapshot_required": False, "events": []}
    return service


def read_stream(app, headers, *, frames: int, during=None, query: bytes = b"", path: str = "/api/v1/live",
                kinds: tuple[str, ...] = ("live",), name: bool = False) -> list:
    """Read `frames` live frames from the stream, running `during` after the first."""

    async def run() -> list[dict]:
        disconnected = asyncio.Event()
        received: list[dict] = []
        buffer = ""

        async def receive():
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            nonlocal buffer
            if message["type"] == "http.response.start":
                assert message["status"] == 200, message
            if message["type"] != "http.response.body" or not message.get("body"):
                return
            buffer += message["body"].decode()
            while "\n\n" in buffer:
                frame, buffer = buffer.split("\n\n", 1)
                kind = frame.split("event: ", 1)[-1].split("\n", 1)[0]
                if kind in kinds:
                    received.append(kind if name else json.loads(frame.split("data: ", 1)[1]))
                    if len(received) == 1 and during:
                        during()
                    if len(received) >= frames:
                        disconnected.set()

        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
                 "http_version": "1.1", "method": "GET", "scheme": "http", "path": path,
                 "raw_path": path.encode(), "root_path": "", "query_string": query,
                 "headers": [(b"host", b"localhost"), *((key.lower().encode(), value.encode())
                                                        for key, value in headers.items())],
                 "client": ("127.0.0.1", 1234), "server": ("localhost", 80)}
        await asyncio.wait_for(app(scope, receive, send), timeout=5)
        return received

    return asyncio.run(run())


def test_topics_move_on_from_any_thread_and_bursts_count_once(live):
    start = live.frame()
    workers = [threading.Thread(target=lambda: [live.publish("runs", "conversations") for _ in range(50)])
               for _ in range(4)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    frame = live.frame()
    assert frame["epoch"] == start["epoch"]
    assert frame["topics"]["runs"] == frame["topics"]["conversations"] == 200
    assert frame["topics"]["approvals"] == 0
    assert frame["revision"] == start["revision"] + 200
    with pytest.raises(ValueError):
        live.publish("conversation")  # a typo is caught where it is written


def test_the_stream_sends_revisions_at_once_then_one_frame_per_burst(live):
    app, security = live_client()
    live.publish("monitor")
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)

        def burst():
            for _ in range(25):
                live.publish("runs", "conversations")
            live.publish("approvals")

        first, second = read_stream(app, headers, frames=2, during=burst)
    # The first frame says where things stand, so a client resumes from it.
    assert first["topics"]["monitor"] == 1 and first["topics"]["runs"] == 0
    # The burst arrives coalesced: one frame with each topic's latest revision.
    assert second["topics"]["runs"] == 25 and second["topics"]["approvals"] == 1
    # Topic names and numbers only: nothing a client could not already read.
    for frame in (first, second):
        LiveFrame.model_validate(frame)
        assert set(frame) == {"epoch", "revision", "topics"}
        assert set(frame["topics"]) == set(TOPICS)
        assert all(isinstance(value, int) for value in frame["topics"].values())
    assert security._live == {}


def test_a_window_s_first_frame_says_what_moved_on_since_it_signed_in_over_both_transports(live):
    """A watch made between a screen's read and the stream's first frame was never shown."""
    app, _security = live_client()
    live.publish("approvals")
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)
        # After the window signed in and its screens read, before its first frame.
        live.publish("waits")
        first, = read_stream(app, headers, frames=1, query=b"baseline=1")
        polled = client.get("/api/v1/live/poll", headers=headers, params={"baseline": 1}).json()
        # Without asking, frames are as they always were.
        plain, = read_stream(app, headers, frames=1)
        plain_poll = client.get("/api/v1/live/poll", headers=headers).json()
    for frame in (first, polled):
        LiveFrame.model_validate(frame)
        assert frame["baseline"]["topics"]["waits"] == 0 < frame["topics"]["waits"]
        assert frame["baseline"]["topics"]["approvals"] == 1 == frame["topics"]["approvals"]
        assert frame["baseline"]["revision"] == 1 < frame["revision"]
        assert set(frame["baseline"]) == {"revision", "topics"}
    for frame in (plain, plain_poll):
        assert set(frame) == {"epoch", "revision", "topics"}


def test_an_open_conversation_s_stream_carries_the_revisions_too_when_asked(live):
    """One connection per window: a browser allows six to one address, all its windows together."""
    app = create_client_platform_app(quiet_service(), security=ClientSecurity("fixture", clock=lambda: 10.0),
                                     choices=lambda: {"models": [], "capabilities": []},
                                     session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)
        live.publish("waits")
        sub = client.post("/api/v1/conversations/idle/subscriptions", headers=headers).json()
        query = urlencode({"subscription_id": sub["subscription_id"], "cursor": sub["cursor"], "live": 1}).encode()
        first, second = read_stream(app, headers, frames=2, during=lambda: live.publish("approvals", "runs"),
                                    query=query, path="/api/v1/events")
    for frame in (first, second):
        LiveFrame.model_validate(frame)
    assert first["baseline"]["topics"]["waits"] == 0 < first["topics"]["waits"]
    assert second["topics"]["approvals"] == first["topics"]["approvals"] + 1
    assert "baseline" not in second


def test_a_device_whose_access_ended_gets_no_more_revisions_on_a_conversation_s_stream(live):
    """It gives them to nobody ``/live`` would refuse, and checks afresh where that takes a second-old check."""
    revoked = threading.Event()
    app = create_client_platform_app(
        quiet_service(), security=ClientSecurity("fixture", clock=lambda: 10.0),
        choices=lambda: {"models": [], "capabilities": []},
        session_authenticator=lambda scope, provenance: None if revoked.is_set() else person_window(scope, provenance))
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)
        sub = client.post("/api/v1/conversations/idle/subscriptions", headers=headers).json()
        query = {"subscription_id": sub["subscription_id"], "cursor": sub["cursor"], "live": 1}
        assert client.get("/api/v1/live").status_code == 401
        assert client.get("/api/v1/events", params=query).status_code == 401

        def ends():
            revoked.set()
            live.publish("approvals")

        # The stream ends by itself: the change after the access ended never arrives.
        frames = read_stream(app, headers, frames=99, during=ends, query=urlencode(query).encode(),
                             path="/api/v1/events")
    assert [frame["topics"]["approvals"] for frame in frames] == [0]


def test_a_running_reply_keeps_its_pace_and_order_while_the_revisions_move_fast(live):
    """At most one frame of them a tick, after the reply's own words; a page that never asked gets none."""
    service = quiet_service()
    sent = {"count": 0}

    def events_since(_conversation, revision):
        live.publish("runs", "approvals", "conversations")
        sent["count"] += 1
        number = sent["count"]
        return {"server_epoch": service.server_epoch, "snapshot_required": False, "events": [{
            "protocol_version": "1.0", "event_id": f"word-{number}", "server_epoch": service.server_epoch,
            "conversation_id": "idle", "projection_revision": str(number), "source": "resource",
            "source_stream_id": "idle", "source_epoch": service.server_epoch, "source_sequence_start": str(number),
            "source_sequence_end": str(number), "type": "resource.changed", "payload": {"revision": str(number)}}]}

    service.events_since = events_since
    app = create_client_platform_app(service, security=ClientSecurity("fixture", clock=lambda: 10.0),
                                     choices=lambda: {"models": [], "capabilities": []},
                                     session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)
        seen = {}
        for asked in (0, 1):
            sub = client.post("/api/v1/conversations/idle/subscriptions", headers=headers).json()
            query = urlencode({"subscription_id": sub["subscription_id"], "cursor": sub["cursor"], "live": asked})
            seen[asked] = read_stream(app, headers, frames=6 if not asked else 12, query=query.encode(),
                                      path="/api/v1/events", kinds=("domain", "live"), name=True)
    assert seen[0] == ["domain"] * 6
    assert seen[1] == ["domain", "live"] * 6


def test_a_baseline_from_another_server_process_is_left_out(live, monkeypatch):
    app, _security = live_client()
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)
        monkeypatch.setattr(live_module, "live_updates", LiveUpdates())
        polled = client.get("/api/v1/live/poll", headers=headers, params={"baseline": 1}).json()
    # A new epoch reads every topic again anyway.
    assert "baseline" not in polled


def test_the_log_says_when_a_window_s_stream_opened_and_why_it_ended(live, caplog):
    """A dropped window left no trace in the log (#568)."""
    app, _security = live_client()
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)
        with caplog.at_level(logging.INFO, logger="row_bot.api.v1.routes"):
            read_stream(app, headers, frames=1)
    records = [record for record in caplog.records if "Live stream" in record.getMessage()]
    # At INFO, so a sandbox's log shows it (SB9); one line at open and one at the end, so it can't flood.
    assert [record.levelno for record in records] == [logging.INFO, logging.INFO]
    lines = [record.getMessage() for record in records]
    assert lines[0].startswith("Live stream opened (session ")
    assert lines[-1].startswith("Live stream ended after ") and ": the window went away" in lines[-1]


def test_a_client_that_missed_changes_resumes_and_a_new_server_resyncs(live, monkeypatch):
    app, _ = live_client()
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)
        seen = client.get("/api/v1/live/poll", headers=headers).json()
        # Changes while the client was away (asleep, offline) are in its next answer.
        live.publish("approvals")
        live.publish("approvals", "conversations")
        page = client.get("/api/v1/live/poll", headers=headers,
                          params={"after": seen["revision"], "epoch": seen["epoch"]})
        assert page.status_code == 200, page.text
        resumed = page.json()
        assert resumed["topics"]["approvals"] == seen["topics"]["approvals"] + 2
        assert resumed["topics"]["conversations"] == seen["topics"]["conversations"] + 1
        assert resumed["topics"]["runs"] == seen["topics"]["runs"]
        # Another server process numbers again from its own epoch: answered at once.
        restarted = LiveUpdates()
        monkeypatch.setattr(live_module, "live_updates", restarted)
        fresh = client.get("/api/v1/live/poll", headers=headers,
                           params={"after": resumed["revision"], "epoch": resumed["epoch"]}).json()
        assert fresh["epoch"] == restarted.epoch != resumed["epoch"]


def test_the_stream_needs_a_signed_in_client_and_is_bounded(live):
    app, security = live_client()
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        assert client.get("/api/v1/live").status_code == 401
        assert client.get("/api/v1/live/poll").status_code == 401
        _, headers = bootstrap(client)
        forged = {**headers, "X-CSRF-Token": "forged"}
        assert client.get("/api/v1/live/poll", headers=forged).status_code == 403
        assert client.get("/api/v1/live/poll", headers=headers, params={"after": -1}).status_code == 422
        # A handful of streams per window; the rest are refused, not queued.
        current = security._sessions[headers["X-Client-Session"]]
        for _ in range(4):
            security.enter_live(current)
        assert client.get("/api/v1/live/poll", headers=headers).status_code == 429
        for _ in range(4):
            security.leave_live(current)
        assert security._live == {}
