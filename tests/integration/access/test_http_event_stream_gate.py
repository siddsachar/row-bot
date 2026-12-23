"""HTTP routes and the React event stream share one session gate.

The event stream re-checks access on every tick, so a revoked session ends
an open stream within the tick's bound, as it did for the NiceGUI socket.
"""
from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.testclient import TestClient

from row_bot.access.config import AccessConfig
from row_bot.access.middleware import AccessMiddleware
from row_bot.access.request_context import SessionIdentity
from row_bot.api.v1 import routes as v1_routes
from row_bot.api.v1.security import ProtocolError


class FakeSessionAuthenticator:
    def __init__(self) -> None:
        self.active = {"owner-token": "owner-session"}
        self.calls = 0
        self.admitted = threading.Event()  # A request was let in on a live session.

    def revoke(self, token: str) -> None:
        self.active.pop(token, None)

    def authenticate_scope(self, scope, provenance):  # noqa: ARG002
        self.calls += 1
        headers = {
            bytes(name).lower(): bytes(value).decode("latin-1")
            for name, value in scope.get("headers", [])
        }
        cookie = headers.get(b"cookie", "")
        token = next(
            (
                item.split("=", 1)[1]
                for item in cookie.split(";")
                if item.strip().startswith("row_bot_test=")
            ),
            "",
        ).strip()
        result = self.active.get(token)
        if result is None:
            return None
        self.admitted.set()
        return SessionIdentity(
            device_id=f"{result}-device",
            session_id=result,
        )


def _build_app(authenticator: FakeSessionAuthenticator, clock: dict | None = None) -> TestClient:
    clock = clock if clock is not None else {"now": 0.0}
    app = FastAPI()

    @app.get("/")
    async def root():
        return {"surface": "desktop"}

    @app.get("/api/private")
    async def private():
        return {"ok": True}

    @app.get("/api/access/devices")
    async def devices():
        return {"devices": []}

    @app.get("/api/v1/events")
    async def events(request: Request) -> StreamingResponse:
        # As the React event stream does: every tick re-checks access.
        async def stream():
            try:
                while True:
                    await v1_routes._context(request)
                    yield ": heartbeat\n\n"
                    await asyncio.sleep(0.02)
            except ProtocolError:
                return

        return StreamingResponse(stream(), media_type="text/event-stream")

    @app.get("/api/v1/live")
    async def live(request: Request):
        # As the live stream does: checks that deliver nothing, reusing a recent answer.
        for _tick in range(3):
            await v1_routes._context(request, reuse=True)
        return {"ok": True}

    async def outcome(request: Request, *, reuse: bool) -> str:
        try:
            await v1_routes._context(request, reuse=reuse)
        except ProtocolError:
            return "refused"
        return "allowed"

    @app.get("/api/v1/live-signed-out")
    async def live_signed_out(request: Request):
        authenticator.revoke("owner-token")  # signed out while the stream is open
        ticks = [await outcome(request, reuse=True)]
        clock["now"] += 0.5
        ticks.append(await outcome(request, reuse=True))
        clock["now"] += 0.5  # a second after the last check: the tick reads the store again
        ticks.append(await outcome(request, reuse=True))
        return JSONResponse({"ticks": ticks})

    @app.get("/api/v1/data-signed-out")
    async def data_signed_out(request: Request):
        first = await outcome(request, reuse=True)  # the route's first check
        authenticator.revoke("owner-token")  # signed out while the route read its data
        return JSONResponse({"checks": [first, await outcome(request, reuse=False)]})

    middleware = AccessMiddleware(
        app,
        config=AccessConfig.build(
            deployment_mode="server",
            allowed_hosts=("localhost",),
        ),
        session_authenticator=authenticator,
        websocket_revalidation_seconds=0.05,
    )
    return TestClient(
        middleware,
        base_url="http://localhost:8080",
        client=("127.0.0.1", 51000),
        follow_redirects=False,
    )


def test_server_http_and_the_event_stream_use_the_same_session_gate() -> None:
    authenticator = FakeSessionAuthenticator()
    client = _build_app(authenticator)
    cookie_header = {"cookie": "row_bot_test=owner-token"}
    stream_headers = {"accept": "text/event-stream", "origin": "http://localhost:8080"}

    assert client.get("/api/private").status_code == 401
    assert client.get("/api/private", headers=cookie_header).status_code == 200

    unpaired = client.get("/api/v1/events", headers=stream_headers)
    assert unpaired.status_code == 401
    assert unpaired.json()["code"] == "authentication_required"


def test_revocation_blocks_http_immediately_and_ends_an_open_stream_within_bound() -> None:
    authenticator = FakeSessionAuthenticator()
    client = _build_app(authenticator)
    cookie_header = {"cookie": "row_bot_test=owner-token"}
    revoked_at: list[float] = []

    def revoke_soon() -> None:
        # Once the stream is let in and has streamed a while: on a slow runner, a fixed wait from
        # here could revoke the session before the request even arrived.
        assert authenticator.admitted.wait(10)
        time.sleep(0.2)
        authenticator.revoke("owner-token")
        revoked_at.append(time.monotonic())

    threading.Thread(target=revoke_soon, daemon=True).start()
    stream = client.get("/api/v1/events", headers={
        "accept": "text/event-stream", "origin": "http://localhost:8080", **cookie_header})
    ended_at = time.monotonic()

    assert stream.status_code == 200
    assert ": heartbeat" in stream.text  # it streamed while the session was valid
    assert revoked_at and ended_at - revoked_at[0] < 1.0
    assert client.get("/api/private", headers=cookie_header).status_code == 401


@pytest.fixture
def clock(monkeypatch) -> dict:
    """The access middleware's monotonic clock, moved on by hand."""
    from row_bot.access import middleware

    now = {"now": 1000.0}
    monkeypatch.setattr(middleware, "time", SimpleNamespace(monotonic=lambda: now["now"]))
    return now


def test_a_live_streams_ticks_reuse_the_requests_session_check(clock) -> None:
    authenticator = FakeSessionAuthenticator()
    client = _build_app(authenticator, clock)
    cookie_header = {"cookie": "row_bot_test=owner-token"}

    assert client.get("/api/v1/live", headers=cookie_header).status_code == 200
    assert authenticator.calls == 1  # admission's check, reused by the three ticks
    assert client.get("/api/v1/live", headers=cookie_header).status_code == 200
    assert authenticator.calls == 2  # the next request checks again


def test_a_signed_out_devices_live_stream_ends_within_a_second(clock) -> None:
    authenticator = FakeSessionAuthenticator()
    client = _build_app(authenticator, clock)
    cookie_header = {"cookie": "row_bot_test=owner-token"}

    response = client.get("/api/v1/live-signed-out", headers=cookie_header)

    assert response.json() == {"ticks": ["allowed", "allowed", "refused"]}
    assert client.get("/api/private", headers=cookie_header).status_code == 401


def test_a_signed_out_device_gets_no_data_from_a_request_under_way(clock) -> None:
    authenticator = FakeSessionAuthenticator()
    client = _build_app(authenticator, clock)

    response = client.get("/api/v1/data-signed-out", headers={"cookie": "row_bot_test=owner-token"})

    assert response.json() == {"checks": ["allowed", "refused"]}


def test_phone_session_can_use_owner_management_routes() -> None:
    authenticator = FakeSessionAuthenticator()
    authenticator.active["phone-token"] = "phone-session"
    client = _build_app(authenticator)

    response = client.get(
        "/api/access/devices",
        headers={"cookie": "row_bot_test=phone-token"},
    )

    assert response.status_code == 200
    assert response.json() == {"devices": []}
