"""On Windows the server keeps accepting after a client drops a connection before it is accepted.

Windows completes the pending accept with WinError 64 when the client goes away first; Python 3.13's
proactor loop then closes the listening socket and Row-Bot looks disconnected until it is restarted
(python/cpython#93821). Most of these tests fake that completion at the ``_overlapped`` boundary, so
they are deterministic; one makes a real client reset its connection in the listen queue.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import struct
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import uvicorn

from row_bot import server_loop

pytestmark = pytest.mark.platform

windows = pytest.mark.skipif(sys.platform != "win32", reason="the proactor event loop is Windows-only")
REPO_ROOT = Path(__file__).resolve().parents[3]
SHORT = 10  # seconds: a bound for what should take milliseconds


class _DropsAccepts:
    """``_overlapped`` as Windows has it, except the next accepts complete as dropped connections."""

    def __init__(self, real, winerror: int, count: int) -> None:
        self._real = real
        self.winerror = winerror
        self.left = count

    def __getattr__(self, name):
        return getattr(self._real, name)

    def Overlapped(self, *args):  # noqa: N802 - the name _overlapped has
        return _Overlapped(self._real.Overlapped(*args), self)


class _Overlapped:
    def __init__(self, real, owner: _DropsAccepts) -> None:
        self._real = real
        self._owner = owner
        self._accept = False

    def __getattr__(self, name):
        return getattr(self._real, name)

    def AcceptEx(self, *args):  # noqa: N802
        self._accept = True
        return self._real.AcceptEx(*args)

    def getresult(self):
        result = self._real.getresult()
        if self._accept and self._owner.left > 0:
            self._owner.left -= 1
            raise OSError(22, "The specified network name is no longer available", None, self._owner.winerror)
        return result


@pytest.fixture
def drops(monkeypatch):
    def install(count: int, winerror: int = server_loop.ERROR_NETNAME_DELETED) -> _DropsAccepts:
        from asyncio import windows_events

        fake = _DropsAccepts(windows_events._overlapped, winerror, count)
        monkeypatch.setattr(windows_events, "_overlapped", fake)
        return fake

    return install


async def _ask(port: int, *, read: bool = True) -> bytes:
    """One client: what the server answers, or b"" when the connection is dropped or refused."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), SHORT)
    except OSError:
        return b""
    if not read:
        writer.close()
        return b""
    try:
        return await asyncio.wait_for(reader.read(), SHORT)
    except (OSError, asyncio.TimeoutError):
        return b""
    finally:
        writer.close()


def _serve_clients(loop_factory, clients: int) -> tuple[list[bytes], list[dict]]:
    """Start a server on a fresh loop, connect ``clients`` clients one after another, and report
    what each was answered and what reached the loop's exception handler."""
    failures: list[dict] = []

    async def scenario() -> list[bytes]:
        asyncio.get_running_loop().set_exception_handler(lambda loop, context: failures.append(context))

        async def answer(reader, writer):
            writer.write(b"served")
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(answer, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            return [await _ask(port) for _ in range(clients)]
        finally:
            server.close()

    loop = loop_factory()
    try:
        return loop.run_until_complete(scenario()), failures
    finally:
        loop.close()


def _listener_after_a_failed_accept(loop_factory) -> tuple[bool, list[str]]:
    """Start a server, fail its first accept, and report whether its listening socket was closed
    and what reached the exception handler. (Asking again would wait out Windows' two-second refusal,
    and CPython 3.13 never closes the dropped client's socket, so the client doesn't wait for it.)"""
    messages: list[str] = []

    async def scenario() -> bool:
        reported = asyncio.Event()

        def handler(loop, context) -> None:
            messages.append(context["message"])
            if context["message"] == "Accept failed on a socket":
                reported.set()

        asyncio.get_running_loop().set_exception_handler(handler)
        server = await asyncio.start_server(lambda reader, writer: writer.close(), "127.0.0.1", 0)
        listener = server.sockets[0]
        try:
            await _ask(listener.getsockname()[1], read=False)
            await asyncio.wait_for(reported.wait(), SHORT)
            return listener.fileno() == -1
        finally:
            server.close()

    loop = loop_factory()
    try:
        return loop.run_until_complete(scenario()), messages
    finally:
        loop.close()

@windows
def test_a_connection_dropped_before_accept_leaves_the_server_accepting(drops, caplog) -> None:
    caplog.set_level(logging.WARNING, logger=server_loop.__name__)
    drops(1)

    answers, failures = _serve_clients(server_loop.WindowsServerLoop, clients=2)

    assert answers == [b"", b"served"]
    assert failures == []
    assert [record.levelno for record in caplog.records] == [logging.WARNING]


@windows
def test_python_3_13s_own_loop_stops_accepting_after_one(drops) -> None:
    # The negative check: CPython's loop closes its listener.
    if server_loop.python_keeps_accepting():
        pytest.skip("this Python has the fix")
    drops(1)

    closed, messages = _listener_after_a_failed_accept(asyncio.ProactorEventLoop)

    assert closed
    assert "Accept failed on a socket" in messages


@windows
@pytest.mark.parametrize("winerror", sorted(server_loop.DROPPED_BEFORE_ACCEPT))
def test_a_burst_of_dropped_connections_backs_off_and_warns_once(drops, caplog, winerror) -> None:
    caplog.set_level(logging.WARNING, logger=server_loop.__name__)
    fake = drops(3, winerror)

    answers, failures = _serve_clients(server_loop.WindowsServerLoop, clients=4)

    assert answers == [b"", b"", b"", b"served"]
    assert fake.left == 0
    assert failures == []
    assert len(caplog.records) == 1


@windows
def test_any_other_accept_error_keeps_pythons_behaviour(drops) -> None:
    drops(1, winerror=87)  # ERROR_INVALID_PARAMETER: not a dropped connection

    closed, messages = _listener_after_a_failed_accept(server_loop.WindowsServerLoop)

    assert closed
    assert "Accept failed on a socket" in messages


@windows
def test_closing_the_server_while_it_backs_off_ends_cleanly(drops) -> None:
    drops(2)  # the second drop waits out a backoff when the server closes
    failures: list[dict] = []

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda loop, context: failures.append(context))
        server = await asyncio.start_server(lambda reader, writer: writer.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        assert await _ask(port) == b""
        assert await _ask(port) == b""
        server.close()
        await asyncio.wait_for(server.wait_closed(), SHORT)

    loop = server_loop.WindowsServerLoop()
    try:
        loop.run_until_complete(scenario())
        loop.run_until_complete(asyncio.sleep(0))
    finally:
        loop.close()
    assert failures == []


@windows
def test_a_real_client_reset_in_the_listen_queue_leaves_the_server_accepting() -> None:
    # Both connects complete while the loop is blocked: the first is taken by the pending accept,
    # the second waits in the listen queue and is reset there (SO_LINGER 0), so Windows completes
    # the next accept with WinError 64.
    async def scenario() -> bytes:
        async def answer(reader, writer):
            writer.write(b"served")
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(answer, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        first = socket.create_connection(("127.0.0.1", port))
        second = socket.create_connection(("127.0.0.1", port))
        second.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("HH", 1, 0))
        second.close()
        try:
            return await _ask(port)
        finally:
            first.close()
            server.close()

    loop = server_loop.WindowsServerLoop()
    try:
        assert loop.run_until_complete(scenario()) == b"served"
    finally:
        loop.close()


@windows
def test_uvicorn_runs_the_server_on_this_loop(drops) -> None:
    config = uvicorn.Config(lambda scope, receive, send: None, loop=server_loop.uvicorn_loop())
    drops(1)

    answers, failures = _serve_clients(config.get_loop_factory(), clients=2)

    assert answers == [b"", b"served"]
    assert failures == []


@pytest.mark.skipif(sys.platform == "win32", reason="elsewhere uvicorn keeps its own loop")
def test_elsewhere_uvicorn_keeps_its_own_loop() -> None:
    assert server_loop.uvicorn_loop() == "auto"


@pytest.mark.parametrize(("version", "fixed"), [
    ((3, 13, 14), False), ((3, 14, 10), False), ((3, 14, 11), True), ((3, 15, 0), False),
    ((3, 15, 2), False), ((3, 15, 3), True), ((3, 16, 0), True),
])
def test_pythons_that_have_the_fix_use_their_own_loop(version, fixed) -> None:
    assert server_loop.python_keeps_accepting(version) is fixed


# The real server, row_bot/app.py, up to where it would listen: uvicorn.run reports its loop.
REAL_SERVER = textwrap.dedent("""
    import json, runpy
    import uvicorn
    def report(app, **kwargs):
        print(json.dumps({"loop": kwargs.get("loop", "auto")}))
        raise SystemExit(0)
    uvicorn.run = report
    runpy.run_path("app.py", run_name="__main__")
""")


@pytest.mark.slow
def test_the_real_server_starts_uvicorn_on_this_loop(tmp_path) -> None:
    result = subprocess.run(
        [sys.executable, "-c", REAL_SERVER], cwd=REPO_ROOT, capture_output=True, text=True, timeout=300,
        env={**os.environ, "ROW_BOT_DATA_DIR": str(tmp_path), "ROW_BOT_INSTALL_COUNT": "0"},
    )

    assert result.returncode == 0, result.stderr[-4000:]
    assert json.loads(result.stdout.strip().splitlines()[-1]) == {"loop": server_loop.uvicorn_loop()}
