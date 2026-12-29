"""Row-Bot's HTTP clients end a request at once on Stop: over TLS, from async code, before it is sent.

Each request registers with the run's cancellation scope as it starts, and Stop shuts its socket down (closing it
doesn't wake a read blocked in another thread on Linux). These send requests to a provider on loopback that holds
them open and read what reached it.
"""

import asyncio
import contextvars
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import pytest

from row_bot.cancellation import CancellationScope, use_cancellation_scope
from row_bot.providers.transports.cancellable_http import (
    RequestStopped,
    cancellable_async_http_client,
    cancellable_http_client,
)
from tests.helpers.fake_provider_http import HOLD, Hold, Reply, fake_provider_http

# How a blocked read is ended differs by OS (closing a socket doesn't wake it on Linux), so these run everywhere.
pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

# Stop ends the request at once; the bound only keeps a broken test from hanging.
PROMPTLY = 2.0


def _under_scope(call, scope: CancellationScope) -> tuple[threading.Thread, dict]:
    outcome: dict = {}

    def run() -> None:
        with use_cancellation_scope(scope):
            try:
                outcome["result"] = call()
            except BaseException as error:  # noqa: BLE001 - the test reads it
                outcome["error"] = error

    worker = threading.Thread(target=contextvars.copy_context().run, args=(run,), daemon=True)
    worker.start()
    return worker, outcome


def _read_stream(client: httpx.Client, url: str, first: threading.Event) -> list[bytes]:
    received = []
    with client.stream("POST", url, json={"stream": True}) as response:
        for chunk in response.iter_raw():
            received.append(chunk)
            first.set()
    return received


# Nightly only (B395): on a loaded Windows runner the TLS handshake with the loopback provider sometimes never
# completed (the client's own ConnectTimeout, nothing to do with Stop), failing the PR lane at random. The
# plain-HTTP cases below keep Stop, waiting for headers and mid-stream, sync and async, in the PR lane.
@pytest.mark.slow
@pytest.mark.parametrize("mid_stream", [False, True], ids=["waiting for headers", "mid-stream"])
def test_stop_ends_a_request_over_tls(mid_stream: bool) -> None:
    reply = Hold(chunks=(b"data: first\n\n",)) if mid_stream else HOLD
    with fake_provider_http([reply], tls=True) as server:
        client = cancellable_http_client(verify=server.client_tls)
        first = threading.Event()
        scope = CancellationScope()
        worker, outcome = _under_scope(lambda: _read_stream(client, f"{server.url}/v1/chat", first), scope)
        try:
            held = server.held(0)
        except AssertionError as error:
            # B395: say what the client got, too.
            raise AssertionError(f"{error}; the client: {outcome or 'still sending'}") from None
        if mid_stream:
            assert first.wait(PROMPTLY)

        scope.cancel("user")
        worker.join(PROMPTLY)

        assert not worker.is_alive()
        assert held.hung_up.wait(PROMPTLY)
        assert isinstance(outcome.get("error"), RequestStopped if not mid_stream else httpx.TransportError)


@pytest.mark.parametrize("mid_stream", [False, True], ids=["waiting for headers", "mid-stream"])
def test_stop_ends_an_async_request(mid_stream: bool) -> None:
    reply = Hold(chunks=(b"data: first\n\n",)) if mid_stream else HOLD
    with fake_provider_http([reply]) as server:
        first = threading.Event()

        async def send() -> list[bytes]:
            async with cancellable_async_http_client() as client:
                received = []
                async with client.stream("POST", f"{server.url}/v1/chat", json={}) as response:
                    async for chunk in response.aiter_raw():
                        received.append(chunk)
                        first.set()
                return received

        scope = CancellationScope()
        worker, outcome = _under_scope(lambda: asyncio.run(send()), scope)
        held = server.held(0)
        if mid_stream:
            assert first.wait(PROMPTLY)

        scope.cancel("user")
        worker.join(PROMPTLY)

        assert not worker.is_alive()
        assert held.hung_up.wait(PROMPTLY)
        assert isinstance(outcome.get("error"), RequestStopped if not mid_stream else httpx.TransportError)


@contextmanager
def _provider_that_never_notices(answer: bytes) -> Iterator[tuple[str, threading.Event]]:
    """A provider that takes a request, sends *answer* and then neither reads nor closes: its URL, and whether it
    has the request."""
    asked, over = threading.Event(), threading.Event()
    with socket.create_server(("127.0.0.1", 0)) as server:
        def serve() -> None:
            connection, _ = server.accept()
            with connection:
                connection.recv(65536)
                connection.sendall(answer)
                asked.set()
                over.wait(30)

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.getsockname()[1]}", asked
        finally:
            over.set()
            worker.join(5)


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("mid_stream", [False, True], ids=["waiting for headers", "mid-stream"])
def test_stop_ends_a_request_whose_provider_never_notices(mid_stream: bool, asynchronous: bool) -> None:
    """U52: on Windows a shutdown alone left the read waiting until its timeout, 15 minutes for a chat."""
    # In chunks, as providers stream: without them or a length, the closed line on Linux is the answer's normal end.
    answer = (b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n"
              b"d\r\ndata: first\n\n\r\n") if mid_stream else b""
    with _provider_that_never_notices(answer) as (url, asked):
        first = threading.Event()

        async def send() -> None:
            async with cancellable_async_http_client(timeout=20) as client:
                async with client.stream("POST", url, json={}) as response:
                    async for _ in response.aiter_raw():
                        first.set()

        scope = CancellationScope()
        worker, outcome = _under_scope(
            (lambda: asyncio.run(send())) if asynchronous else
            (lambda: _read_stream(cancellable_http_client(timeout=20), url, first)), scope)
        assert asked.wait(PROMPTLY)
        if mid_stream:
            assert first.wait(PROMPTLY)

        scope.cancel("user")
        worker.join(PROMPTLY)

        assert not worker.is_alive()
        assert isinstance(outcome.get("error"), RequestStopped if not mid_stream else httpx.TransportError)


def test_a_silent_provider_still_times_out_when_it_should() -> None:
    with _provider_that_never_notices(b"") as (url, _asked):
        with use_cancellation_scope(CancellationScope()), pytest.raises(httpx.ReadTimeout):
            cancellable_http_client(timeout=0.8).post(url, json={})


@pytest.mark.parametrize("mid_stream", [False, True], ids=["waiting for headers", "mid-stream"])
def test_stop_doesnt_wait_for_a_server_too_busy_to_notice(mid_stream: bool) -> None:
    """A local model server working on the prompt never looks at its connection, so it doesn't hang up on Stop."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        first, scope = threading.Event(), CancellationScope()
        worker, outcome = _under_scope(lambda: _read_stream(
            cancellable_http_client(timeout=30), f"http://127.0.0.1:{server.getsockname()[1]}/v1/chat", first), scope)
        connection, _address = server.accept()
        with connection:
            assert connection.recv(65536)
            if mid_stream:
                connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\ndata: first\n\n")
                assert first.wait(PROMPTLY)

            scope.cancel("user")
            worker.join(PROMPTLY)

            assert not worker.is_alive()
            if mid_stream:  # An error on Windows; elsewhere a stream without a length just ends.
                assert outcome.get("result") == [b"data: first\n\n"] or isinstance(outcome.get("error"), httpx.TransportError)
            else:
                assert isinstance(outcome.get("error"), RequestStopped)


def test_a_request_stopped_before_it_is_sent_raises_the_clients_own_error() -> None:
    class SdkStopped(RequestStopped):
        pass

    with fake_provider_http([HOLD]) as server:
        client = cancellable_http_client(stopped=SdkStopped)
        scope = CancellationScope()
        scope.cancel("user")
        with use_cancellation_scope(scope), pytest.raises(SdkStopped):
            client.post(f"{server.url}/v1/chat", json={})

        assert server.seen == []


def test_a_request_that_failed_after_stop_raises_the_clients_own_error() -> None:
    class SdkStopped(RequestStopped):
        pass

    with fake_provider_http([HOLD]) as server:
        client = cancellable_http_client(stopped=SdkStopped)
        scope = CancellationScope()
        worker, outcome = _under_scope(lambda: client.post(f"{server.url}/v1/chat", json={}), scope)
        server.held(0)

        scope.cancel("user")
        worker.join(PROMPTLY)

        assert isinstance(outcome.get("error"), SdkStopped)
        assert isinstance(outcome["error"].__cause__, httpx.TransportError)


def test_requests_without_a_scope_and_after_a_stop_work_as_usual() -> None:
    with fake_provider_http([HOLD, Reply(body=b'{"ok": true}')]) as server:
        client = cancellable_http_client()
        scope = CancellationScope()
        worker, _ = _under_scope(lambda: client.post(f"{server.url}/v1/chat", json={}), scope)
        server.held(0)
        scope.cancel("user")
        worker.join(PROMPTLY)

        assert client.post(f"{server.url}/v1/chat", json={}).json() == {"ok": True}


def test_stop_ends_a_request_after_an_earlier_one_finished() -> None:
    # The provider would keep the first connection; each request goes out on its own, so Stop finds its socket
    # even before the provider answers.
    with fake_provider_http([Reply(body=b'{"ok": true}', keep_alive=True), HOLD]) as server:
        client = cancellable_http_client()
        assert client.post(f"{server.url}/v1/chat", json={}).json() == {"ok": True}
        scope = CancellationScope()
        worker, outcome = _under_scope(lambda: client.post(f"{server.url}/v1/chat", json={}), scope)
        held = server.held(1)

        scope.cancel("user")
        worker.join(PROMPTLY)

        assert held.connection != server.seen[0].connection
        assert not worker.is_alive()
        assert isinstance(outcome.get("error"), RequestStopped)
        assert held.hung_up.wait(PROMPTLY)


def test_a_client_that_keeps_connections_and_borrows_the_hooks_stops_a_stream_on_a_kept_one() -> None:
    # Another library's client given these clients' hooks (documents with a local model): its second request
    # goes out on the first one's connection, whose socket the stop learns when the response arrives.
    first_answer = Reply(body=b'{"ok": true}', keep_alive=True)
    with fake_provider_http([first_answer, Hold(chunks=(b"data: first\n\n",))]) as server:
        client = httpx.Client(event_hooks=cancellable_http_client().event_hooks)
        assert client.post(f"{server.url}/api/chat", json={}).json() == {"ok": True}
        first = threading.Event()
        scope = CancellationScope()
        worker, _ = _under_scope(lambda: _read_stream(client, f"{server.url}/api/chat", first), scope)
        held = server.held(1)
        assert first.wait(PROMPTLY)

        scope.cancel("user")
        worker.join(PROMPTLY)

        assert held.connection == server.seen[0].connection  # it went out on the kept connection
        assert not worker.is_alive()
        assert held.hung_up.wait(PROMPTLY)


def test_cancellable_http_client_preserves_caller_event_hooks():
    seen: list[str] = []

    def custom_hook(response: httpx.Response) -> None:
        seen.append("custom")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True})

    client = cancellable_http_client(
        transport=httpx.MockTransport(handler),
        event_hooks={"response": [custom_hook]},
    )

    client.get("http://example.test/ping")

    assert seen == ["custom"]
