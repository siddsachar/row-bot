"""httpx clients whose requests Stop ends at once, on every OS.

Stop cancels the run's ``CancellationScope``. Each request sent through these clients registers with the scope
active where it is sent, as it starts, and Stop shuts the request's socket down: a read blocked on it ends at
once, whether the provider has sent headers yet or is mid-stream, and the provider sees the client go, so it
stops working on the answer. Closing the response or the client isn't enough: on Linux a close doesn't wake a
read blocked in another thread and the server never sees the client leave, so a turn stayed "stopping" until
the provider answered (and before headers nothing was registered at all, on any OS). On Windows it is the other
way round, so there a plain socket is closed too (``_shut``).

- httpcore's ``trace`` extension hands over the request's socket as it connects (with TLS, the TLS socket); a
  request Stop came before is shut down as it connects, and one Stop came before it was sent isn't sent.
- What ``_shut`` can't close on Windows (a TLS socket, an async client's) would hold a stopped request until its read
  timeout when the provider doesn't notice the client leave: there, a read also looks for Stop itself, twice a second
  (``end_reads_on_stop``).
- One connection per request (no keep-alive), so a request's socket is its own: Stop for one run never touches
  another run's request on a shared client. A request on a connection opened earlier (a client that keeps
  connections and borrows these hooks) learns its socket when the response arrives.
- Stop during a TLS handshake ends the request once the handshake is over (TLS takes the socket over while it
  runs), within the connect timeout at the latest.
- A request Stop ended raises ``RequestStopped``. Provider SDKs retry a request that failed to connect or read;
  given their own subclass (``stopped=``), which the SDK passes on as one of its own errors, they don't send it
  again.
- After a failure an SDK waits before it sends the request again, for up to a minute, or as long as the provider
  asks. No request is open then, so that wait has its own end: ``stop_ends_retry_waits``.

Row-Bot's own transports (``openai_compatible.py``, ``codex_responses.py``, ...) send through these clients, and
SDK chat models get them as their caller-owned HTTP clients.
"""

from __future__ import annotations

import inspect
import socket
import ssl
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from types import ModuleType
from typing import Any

import httpcore
import httpx

from row_bot.cancellation import current_cancellation_scope

# One connection per request: a request's socket is its own.
ONE_REQUEST_PER_CONNECTION = httpx.Limits(max_keepalive_connections=0)
_CONNECTED = (".connect_tcp.complete", ".start_tls.complete")
# What a busy provider answers: it did no work, so asking again costs nothing.
BUSY_STATUSES = (429, 503)
# Failures before the provider had any of the request: trying again asks it for the first time.
_NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.UnsupportedProtocol, httpx.ProxyError)
_ENDED = (".response_closed.started", ".connect_tcp.failed", ".start_tls.failed")


class RequestStopped(InterruptedError):
    """Stop ended this request, or came before it was sent."""


def _shut(sock: Any) -> None:
    # A shutdown, not a close: only a shutdown wakes a read blocked in another thread on Linux, and it tells the
    # provider the client has gone. The plain socket's shutdown also takes a TLS socket's, with no TLS goodbye;
    # an async client's socket is asyncio's wrapper, which has its own.
    try:
        if isinstance(sock, socket.socket):
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
        else:
            sock.shutdown(socket.SHUT_RDWR)
    except (AttributeError, OSError):
        pass  # already closed
    # On Windows the blocked read then ends only once the other end hangs up as well, which a model server busy with
    # the prompt does late: closing the socket ends it now. Not a TLS socket: OpenSSL keeps the closed socket's
    # number, which another connection may have by then, and the servers that speak TLS hang up by themselves.
    if sys.platform == "win32" and isinstance(sock, socket.socket) and not isinstance(sock, ssl.SSLSocket):
        sock.close()


_READ_STEP_SECONDS = 0.5


def end_reads_on_stop(stream: Any, stopped: Callable[[], bool]) -> None:
    """On Windows, make a blocked read of this connection (httpcore's stream, sync or async) end once ``stopped()``."""
    if sys.platform != "win32":
        return  # A shutdown wakes the read.
    read = type(stream).read.__get__(stream)

    def steps(timeout: float | None) -> Iterator[float]:
        """How long to read before each look for Stop, until the read's own timeout."""
        ends = None if timeout is None else time.monotonic() + timeout
        yield _READ_STEP_SECONDS if ends is None else min(_READ_STEP_SECONDS, timeout)
        while ends is None or (left := ends - time.monotonic()) > 0:
            if stopped():
                raise httpcore.ReadError("The request was stopped.")
            yield _READ_STEP_SECONDS if ends is None else min(_READ_STEP_SECONDS, left)

    def read_until_stop(max_bytes: int, timeout: float | None = None) -> bytes:
        for step in steps(timeout):
            try:
                return read(max_bytes, step)
            except httpcore.ReadTimeout as error:
                late = error
        raise late

    async def aread_until_stop(max_bytes: int, timeout: float | None = None) -> bytes:
        for step in steps(timeout):
            try:
                return await read(max_bytes, step)
            except httpcore.ReadTimeout as error:
                late = error
        raise late

    stream.read = aread_until_stop if inspect.iscoroutinefunction(read) else read_until_stop


def sleep_until_stop(seconds: float, *, stopped: type[RequestStopped] = RequestStopped) -> None:
    """``time.sleep``, but Stop ends it at once: the run it is in raises ``stopped``. Outside a run it only sleeps."""
    scope = current_cancellation_scope()
    if scope is None:
        time.sleep(seconds)
    elif scope.stop_event.wait(seconds):
        raise stopped("execution_cancelled")


class _TimeUntilStop:
    """``time``, but a sleep ends when the run it is in is stopped."""

    def __init__(self, stopped: type[RequestStopped]) -> None:
        self._stopped = stopped

    def __getattr__(self, name: str) -> Any:
        return getattr(time, name)

    def sleep(self, seconds: float) -> None:
        sleep_until_stop(seconds, stopped=self._stopped)


def stop_ends_retry_waits(sdk: ModuleType, *, stopped: type[RequestStopped] = RequestStopped) -> None:
    """Make Stop end the waits of a provider SDK between its tries, as it ends its requests.

    ``sdk`` is the SDK's module that waits; no SDK takes a wait of the caller's own. Outside a run it waits as before.
    """
    sdk.time = _TimeUntilStop(stopped)  # type: ignore[attr-defined]


class _Request:
    """One request, which Stop ends by shutting its socket down, connected yet or not."""

    def __init__(self, earlier: Callable[..., Any] | None) -> None:
        self._lock = threading.Lock()
        self._socket: Any = None
        self._stopped = False
        self._ended = False
        self._earlier = earlier
        self.unregister: Callable[[], None] = lambda: None

    def stop(self) -> None:
        # Under the lock: once the request is over its connection closes, and its socket is never shut after that.
        with self._lock:
            self._stopped = True
            if self._socket is not None:
                _shut(self._socket)

    def learn(self, sock: Any) -> None:
        with self._lock:
            if self._ended or sock is None:
                return
            self._socket = sock
            if self._stopped:
                _shut(sock)

    def _see(self, event: str, info: Mapping[str, Any]) -> None:
        if event.endswith(_CONNECTED):
            end_reads_on_stop(info["return_value"], lambda: self._stopped)
            self.learn(info["return_value"].get_extra_info("socket"))
        elif event.endswith(".start_tls.started"):
            # TLS takes the connected socket over; its own socket is learned once TLS is up.
            with self._lock:
                self._socket = None
        elif event.endswith(_ENDED):
            with self._lock:
                self._socket, self._ended = None, True
            self.unregister()

    def trace(self, event: str, info: Mapping[str, Any]) -> None:
        """httpcore's ``trace`` extension (sync clients)."""
        self._see(event, info)
        if self._earlier is not None:
            self._earlier(event, info)

    async def atrace(self, event: str, info: Mapping[str, Any]) -> None:
        """httpcore's ``trace`` extension (async clients)."""
        self._see(event, info)
        if self._earlier is not None:
            await self._earlier(event, info)


def _start(request: httpx.Request, stopped: type[RequestStopped], *, asynchronous: bool) -> None:
    scope = current_cancellation_scope()
    if scope is None:
        return
    if scope.is_cancelled():
        raise stopped("execution_cancelled")
    stop = _Request(request.extensions.get("trace"))
    request.extensions["trace"] = stop.atrace if asynchronous else stop.trace
    stop.unregister = scope.register(stop.stop, "cancellable_http.request.stop")


def _learn_from_response(response: httpx.Response) -> None:
    stop = getattr(response.request.extensions.get("trace"), "__self__", None)
    stream = response.extensions.get("network_stream")
    if isinstance(stop, _Request) and stream is not None:
        end_reads_on_stop(stream, lambda: stop._stopped)
        stop.learn(stream.get_extra_info("socket"))


async def _alearn_from_response(response: httpx.Response) -> None:
    _learn_from_response(response)


def _raise_if_stopped(stopped: type[RequestStopped], error: Exception) -> None:
    scope = current_cancellation_scope()
    if scope is not None and scope.is_cancelled() and not isinstance(error, RequestStopped):
        raise stopped("execution_cancelled") from error


class _StoppableClient(httpx.Client):
    def __init__(self, *, stopped: type[RequestStopped], unanswered: type[Exception] | None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._stopped = stopped
        self._unanswered = unanswered

    def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        try:
            return super().send(request, **kwargs)
        except Exception as error:
            _raise_if_stopped(self._stopped, error)
            if self._unanswered is not None and isinstance(error, httpx.TransportError) and not isinstance(
                    error, _NEVER_SENT):
                why = "the request timed out." if isinstance(error, httpx.TimeoutException) else str(error)
                raise self._unanswered(f"The provider sent no answer: {why}") from error
            raise


class _StoppableAsyncClient(httpx.AsyncClient):
    def __init__(self, *, stopped: type[RequestStopped], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._stopped = stopped

    async def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        try:
            return await super().send(request, **kwargs)
        except Exception as error:
            _raise_if_stopped(self._stopped, error)
            raise


def request_stop_hooks(
    *, asynchronous: bool = False, stopped: type[RequestStopped] = RequestStopped
) -> dict[str, list[Callable[..., Any]]]:
    """The event hooks that make a client's requests stoppable: each registers with Stop as it starts.

    These module's clients carry them; a client another library builds can take them too, with
    ``limits=ONE_REQUEST_PER_CONNECTION`` (only these module's clients also turn a failure after Stop into
    ``stopped``).
    """
    if asynchronous:
        async def astart(request: httpx.Request) -> None:
            _start(request, stopped, asynchronous=True)

        return {"request": [astart], "response": [_alearn_from_response]}

    def start(request: httpx.Request) -> None:
        _start(request, stopped, asynchronous=False)

    return {"request": [start], "response": [_learn_from_response]}


def _client_kwargs(kwargs: dict[str, Any], *, asynchronous: bool, stopped: type[RequestStopped]) -> dict[str, Any]:
    hooks = dict(kwargs.pop("event_hooks", None) or {})
    for event, ours in request_stop_hooks(asynchronous=asynchronous, stopped=stopped).items():
        hooks[event] = [*hooks.get(event, []), *ours]
    kwargs.setdefault("limits", ONE_REQUEST_PER_CONNECTION)
    return {**kwargs, "event_hooks": hooks}


def cancellable_http_client(*, stopped: type[RequestStopped] = RequestStopped,
                            unanswered: type[Exception] | None = None, **kwargs: Any) -> httpx.Client:
    """An ``httpx.Client`` whose requests Stop ends at once (see the module docstring).

    ``stopped`` is the error a stopped request raises: an SDK's own subclass of ``RequestStopped``, so the SDK
    doesn't retry it. ``unanswered`` is the error for a request that was sent and got no answer, in time or because
    the connection was lost, for an SDK that would send it again: the provider may still be working on it, and charge
    for each. A caller's event hooks run first.
    """
    return _StoppableClient(stopped=stopped, unanswered=unanswered,
                            **_client_kwargs(kwargs, asynchronous=False, stopped=stopped))


def cancellable_async_http_client(
    *, stopped: type[RequestStopped] = RequestStopped, **kwargs: Any
) -> httpx.AsyncClient:
    """An ``httpx.AsyncClient`` whose requests Stop ends at once (see ``cancellable_http_client``)."""
    return _StoppableAsyncClient(stopped=stopped, **_client_kwargs(kwargs, asynchronous=True, stopped=stopped))
