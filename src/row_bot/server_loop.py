"""On Windows, Row-Bot's server keeps accepting connections after one is dropped before it is accepted.

When a client drops a connection while it waits to be accepted (a tab closed or reloaded, a
WebView navigating, a request cut off), Windows completes the server's pending accept with
``ERROR_NETNAME_DELETED`` (WinError 64). The proactor event loop that uvicorn uses on Windows answers
any accept error by closing the listening socket: the server keeps running but never accepts
another connection, and Row-Bot looks disconnected until it is restarted. CPython fixed this in
3.14.11 and 3.15.3 (python/cpython#93821); 3.13, which Row-Bot ships, only takes security fixes.

``WindowsServerLoop`` is a ``ProactorEventLoop`` whose accept, after a connection dropped before it
was accepted (WinError 64, 1236 or 10054), closes that socket and accepts the next connection:
at once the first time, then after 50 ms, doubling up to 1 s while accepts keep failing, with one
warning per burst. Every other error, cancellation and a closed loop keep CPython's behaviour, and
on a Python that has the fix the loop is CPython's own. It is handed to uvicorn through its ``loop``
setting (``uvicorn_loop``) on Windows only; nothing in asyncio is patched.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import struct
import sys
from collections.abc import Sequence

logger = logging.getLogger(__name__)

# What Windows reports when the client went away before its connection was accepted.
ERROR_NETNAME_DELETED = 64
ERROR_CONNECTION_ABORTED = 1236
WSAECONNRESET = 10054
DROPPED_BEFORE_ACCEPT = frozenset({ERROR_NETNAME_DELETED, ERROR_CONNECTION_ABORTED, WSAECONNRESET})
FIRST_BACKOFF_SECONDS = 0.05
LONGEST_BACKOFF_SECONDS = 1.0


def python_keeps_accepting(version: Sequence[int] = sys.version_info) -> bool:
    """Whether this Python's own proactor keeps serving after a connection dropped before accept."""
    release = tuple(version[:3])
    return release >= (3, 15, 3) or (3, 14, 11) <= release < (3, 15)


def uvicorn_loop() -> str:
    """uvicorn's ``loop`` setting for Row-Bot's server: this loop on Windows, uvicorn's own elsewhere."""
    if sys.platform == "win32" and not python_keeps_accepting():
        return f"{__name__}:WindowsServerLoop"
    return "auto"


if sys.platform == "win32":
    from asyncio import windows_events

    class _Dropped(ConnectionResetError):
        """An accept whose client went away before its connection was accepted."""

    class _Accepting:
        """One accept that, after a dropped connection, accepts the next one on the same listener."""

        def __init__(self, proactor: _KeepAcceptingProactor, listener: socket.socket) -> None:
            self.proactor = proactor
            self.listener = listener
            self.loop = proactor._loop
            self.result: asyncio.Future = self.loop.create_future()
            self.pending: asyncio.Future | None = None
            self.timer: asyncio.TimerHandle | None = None
            self.dropped = 0
            self.delay = 0.0
            self.result.add_done_callback(self._finished)

        def start(self) -> None:
            # The first accept raises here, as CPython's does, when the listener can't accept.
            self._watch(self.proactor._accept_once(self.listener))

        def _again(self) -> None:
            self.timer = None
            if self.result.done():
                return
            try:
                pending = self.proactor._accept_once(self.listener)
            except BaseException as exc:  # handed on as CPython's accept would raise it
                self.result.set_exception(exc)
                return
            self._watch(pending)

        def _watch(self, pending: asyncio.Future) -> None:
            self.pending = pending
            pending.add_done_callback(self._accepted)

        def _accepted(self, pending: asyncio.Future) -> None:
            if self.result.done():
                # Cancelled while the accept completed: close what it accepted.
                if not pending.cancelled() and pending.exception() is None:
                    pending.result()[0].close()
                return
            if pending.cancelled():
                self.result.cancel()
                return
            error = pending.exception()
            if isinstance(error, _Dropped):
                self.dropped += 1
                if self.dropped == 1:
                    logger.warning("A connection was dropped before the server accepted it (WinError %s); "
                                   "the server keeps accepting", error.winerror)
                if self.delay:
                    self.timer = self.loop.call_later(self.delay, self._again)
                else:
                    self.loop.call_soon(self._again)
                self.delay = min(max(self.delay * 2, FIRST_BACKOFF_SECONDS), LONGEST_BACKOFF_SECONDS)
                return
            if error is not None:
                self.result.set_exception(error)
                return
            if self.dropped > 1:
                logger.info("The server accepted a connection after %d were dropped", self.dropped)
            self.result.set_result(pending.result())

        def _finished(self, result: asyncio.Future) -> None:
            if not result.cancelled():
                return
            if self.timer is not None:
                self.timer.cancel()
            if self.pending is not None and not self.pending.done():
                self.pending.cancel()

    class _KeepAcceptingProactor(windows_events.IocpProactor):
        def accept(self, listener: socket.socket) -> asyncio.Future:
            if python_keeps_accepting():
                return super().accept(listener)
            accepting = _Accepting(self, listener)
            accepting.start()
            return accepting.result

        def _accept_once(self, listener: socket.socket) -> asyncio.Future:
            # CPython 3.13's IocpProactor.accept, with python/cpython#93821's fix: a connection
            # dropped before it was accepted closes its socket and fails as _Dropped.
            overlapped = windows_events._overlapped
            self._register_with_iocp(listener)
            conn = self._get_accept_socket(listener.family)
            ov = overlapped.Overlapped(windows_events.NULL)
            ov.AcceptEx(listener.fileno(), conn.fileno())

            def finish_accept(trans, key, ov):
                try:
                    ov.getresult()
                except OSError as exc:
                    conn.close()
                    if exc.winerror in DROPPED_BEFORE_ACCEPT:
                        raise _Dropped(*exc.args) from None
                    raise
                # SO_UPDATE_ACCEPT_CONTEXT makes getsockname() and the like work.
                buf = struct.pack("@P", listener.fileno())
                conn.setsockopt(socket.SOL_SOCKET, overlapped.SO_UPDATE_ACCEPT_CONTEXT, buf)
                conn.settimeout(listener.gettimeout())
                return conn, conn.getpeername()

            async def accept_coro(future, conn):
                try:
                    await future
                except asyncio.CancelledError:
                    conn.close()
                    raise
                except _Dropped:
                    pass  # handed to _Accepting through the future

            future = self._register(ov, listener, finish_accept)
            asyncio.ensure_future(accept_coro(future, conn), loop=self._loop)
            return future

    class WindowsServerLoop(asyncio.ProactorEventLoop):
        """A proactor event loop whose servers keep accepting after a connection is dropped."""

        def __init__(self) -> None:
            super().__init__(_KeepAcceptingProactor())
