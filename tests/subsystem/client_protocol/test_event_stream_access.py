"""An open page's event stream checks access often enough to end within a second of a revocation, and no
more: it no longer reads the access store eight times a second while nothing happens (5.3.1)."""
from __future__ import annotations

import asyncio
import threading
import time
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from row_bot.api.v1.routes import create_client_platform_app
from row_bot.api.v1.security import ClientSecurity
from tests.helpers.access import person_window
from tests.subsystem.client_protocol.test_protocol_security import Service, bootstrap

pytestmark = pytest.mark.subsystem


def test_an_idle_stream_checks_access_twice_a_second_and_ends_soon_after_a_revocation():
    checks: list[float] = []
    revoked = threading.Event()

    def gate(scope, provenance):
        checks.append(time.monotonic())
        return None if revoked.is_set() else person_window(scope, provenance)

    service = Service()
    service.snapshot = lambda conversation: {"conversation_id": conversation, "server_epoch": service.server_epoch,
        "projection_revision": "0", "cursor": "0", "checkpoint_revision": "", "rows": [], "generation": None}
    service.events_since = lambda *_: {"server_epoch": service.server_epoch, "snapshot_required": False, "events": []}
    app = create_client_platform_app(service, security=ClientSecurity("fixture"),
                                     choices=lambda: {"models": [], "capabilities": []}, session_authenticator=gate)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)
        sub = client.post("/api/v1/conversations/idle/subscriptions", headers=headers).json()

        async def stream() -> tuple[float, float]:
            async def receive():
                await asyncio.sleep(3600)

            async def send(message):
                pass

            scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
                     "http_version": "1.1", "method": "GET", "scheme": "http", "path": "/api/v1/events",
                     "raw_path": b"/api/v1/events", "root_path": "",
                     "query_string": urlencode({"subscription_id": sub["subscription_id"],
                                                "cursor": sub["cursor"]}).encode(),
                     "headers": [(b"host", b"localhost"), *((key.lower().encode(), value.encode())
                                                            for key, value in headers.items())],
                     "client": ("127.0.0.1", 1234), "server": ("localhost", 80)}

            async def revoke_later() -> float:
                await asyncio.sleep(1.0)
                revoked.set()
                return time.monotonic()

            revoking = asyncio.create_task(revoke_later())
            await asyncio.wait_for(app(scope, receive, send), timeout=5)
            return await revoking, time.monotonic()

        before = len(checks)
        opened = time.monotonic()
        revoked_at, ended_at = asyncio.run(stream())
        idle = [at for at in checks[before:] if opened <= at < revoked_at]

    # Opening it checks once, then about every half second: before, two checks every quarter second (8).
    assert len(idle) <= 4, f"{len(idle)} checks in 1 s of an idle stream"
    assert ended_at - revoked_at < 1.0, "a revoked session's stream ends within a second"


def test_a_window_that_goes_away_leaves_one_line_when_its_stream_opened_and_one_saying_why_it_ended(caplog):
    """SB9: a sandbox's log (which Copy diagnostics copies) shows each drop and each reconnect, two lines a stream."""
    import logging

    service = Service()
    service.snapshot = lambda conversation: {"conversation_id": conversation, "server_epoch": service.server_epoch,
        "projection_revision": "0", "cursor": "0", "checkpoint_revision": "", "rows": [], "generation": None}
    service.events_since = lambda *_: {"server_epoch": service.server_epoch, "snapshot_required": False, "events": []}
    app = create_client_platform_app(service, security=ClientSecurity("fixture"),
                                     choices=lambda: {"models": [], "capabilities": []})
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)
        sub = client.post("/api/v1/conversations/idle/subscriptions", headers=headers).json()

        async def stream() -> None:
            async def receive():
                await asyncio.sleep(0.3)  # the window goes away
                return {"type": "http.disconnect"}

            async def send(message):
                pass

            scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
                     "http_version": "1.1", "method": "GET", "scheme": "http", "path": "/api/v1/events",
                     "raw_path": b"/api/v1/events", "root_path": "",
                     "query_string": urlencode({"subscription_id": sub["subscription_id"],
                                                "cursor": sub["cursor"]}).encode(),
                     "headers": [(b"host", b"localhost"), *((key.lower().encode(), value.encode())
                                                            for key, value in headers.items())],
                     "client": ("127.0.0.1", 1234), "server": ("localhost", 80)}
            await asyncio.wait_for(app(scope, receive, send), timeout=5)

        with caplog.at_level(logging.INFO, logger="row_bot.api.v1.routes"):
            asyncio.run(stream())

    lines = [record for record in caplog.records if "Event stream" in record.getMessage()]
    assert [record.levelno for record in lines] == [logging.INFO, logging.INFO], "one at open, one at its end"
    assert lines[0].getMessage().startswith("Event stream opened (session ")
    assert lines[1].getMessage().startswith("Event stream ended after ")
    assert lines[1].getMessage().endswith(": the window went away, or Row-Bot is stopping (session "
                                          f"{lines[0].getMessage().split('(session ')[1]}")


def test_a_stream_that_fails_says_what_kind_of_error_ended_it_and_never_its_words(caplog):
    """S10 (5.5.1 real-user test): a failure inside the stream logged as "the window went away", like a closed window."""
    import contextlib
    import logging

    service = Service()
    service.snapshot = lambda conversation: {"conversation_id": conversation, "server_epoch": service.server_epoch,
        "projection_revision": "0", "cursor": "0", "checkpoint_revision": "", "rows": [], "generation": None}
    app = create_client_platform_app(service, security=ClientSecurity("fixture"),
                                     choices=lambda: {"models": [], "capabilities": []})
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)
        sub = client.post("/api/v1/conversations/idle/subscriptions", headers=headers).json()

        def events_since(*_):
            raise RuntimeError("private words from the conversation")

        service.events_since = events_since

        async def stream() -> None:
            async def receive():
                await asyncio.sleep(3600)

            async def send(message):
                pass

            scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
                     "http_version": "1.1", "method": "GET", "scheme": "http", "path": "/api/v1/events",
                     "raw_path": b"/api/v1/events", "root_path": "",
                     "query_string": urlencode({"subscription_id": sub["subscription_id"],
                                                "cursor": sub["cursor"]}).encode(),
                     "headers": [(b"host", b"localhost"), *((key.lower().encode(), value.encode())
                                                            for key, value in headers.items())],
                     "client": ("127.0.0.1", 1234), "server": ("localhost", 80)}
            with contextlib.suppress(Exception):
                await asyncio.wait_for(app(scope, receive, send), timeout=5)

        with caplog.at_level(logging.INFO, logger="row_bot.api.v1.routes"):
            asyncio.run(stream())

    [ended] = [record.getMessage() for record in caplog.records if "Event stream ended" in record.getMessage()]
    assert ": failed (RuntimeError) (session " in ended
    assert not any("private words" in record.getMessage() for record in caplog.records
                   if record.name == "row_bot.api.v1.routes")


def test_a_stream_whose_window_released_it_is_logged_as_released_not_as_a_lost_window(caplog):
    """S10: a window re-subscribes at every turn and model choice, dropping the old stream as it deletes it.

    Each of those logged "the window went away", 330 times in one real day, and read like disconnections.
    """
    import contextlib
    import logging

    service = Service()
    service.snapshot = lambda conversation: {"conversation_id": conversation, "server_epoch": service.server_epoch,
        "projection_revision": "0", "cursor": "0", "checkpoint_revision": "", "rows": [], "generation": None}
    service.events_since = lambda *_: {"server_epoch": service.server_epoch, "snapshot_required": False, "events": []}
    app = create_client_platform_app(service, security=ClientSecurity("fixture"),
                                     choices=lambda: {"models": [], "capabilities": []})
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)
        sub = client.post("/api/v1/conversations/idle/subscriptions", headers=headers).json()

        async def stream() -> None:
            streaming, dropped = asyncio.Event(), asyncio.Event()

            async def receive():
                await dropped.wait()
                return {"type": "http.disconnect"}

            async def send(message):
                if message["type"] == "http.response.start":
                    streaming.set()

            scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
                     "http_version": "1.1", "method": "GET", "scheme": "http", "path": "/api/v1/events",
                     "raw_path": b"/api/v1/events", "root_path": "",
                     "query_string": urlencode({"subscription_id": sub["subscription_id"],
                                                "cursor": sub["cursor"]}).encode(),
                     "headers": [(b"host", b"localhost"), *((key.lower().encode(), value.encode())
                                                            for key, value in headers.items())],
                     "client": ("127.0.0.1", 1234), "server": ("localhost", 80)}
            running = asyncio.ensure_future(app(scope, receive, send))
            await asyncio.wait_for(streaming.wait(), timeout=5)
            # As the client does: delete the subscription and drop its request together.
            released = await asyncio.to_thread(
                client.delete, f"/api/v1/subscriptions/{sub['subscription_id']}", headers=headers)
            assert released.status_code == 200
            dropped.set()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(running, timeout=5)

        with caplog.at_level(logging.INFO, logger="row_bot.api.v1.routes"):
            asyncio.run(stream())

    [ended] = [record.getMessage() for record in caplog.records if "Event stream ended" in record.getMessage()]
    assert "the window released it, to follow something new or as it closed" in ended
    assert "went away" not in ended
