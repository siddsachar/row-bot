"""Ending a launch smoke stops everything the launched command started (B203).

The launcher runs the server as a child process. On Windows the smoke ended the
launcher with TerminateProcess, which no handler can catch, so the launcher never
stopped its server: it kept running after the smoke. (On macOS and Linux the
smoke sends SIGTERM and the launcher stops its server itself.)
"""
from __future__ import annotations

import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import psutil
import pytest

import scripts.smoke_app as smoke_app


pytestmark = [
    pytest.mark.subsystem,
    pytest.mark.installer,
    pytest.mark.platform,
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "win32", reason="POSIX launchers stop their server on SIGTERM"),
]

FAKE_LAUNCHER = textwrap.dedent("""
    import http.server
    import json
    import subprocess
    import sys

    import psutil

    server_child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    with open(sys.argv[2], "w", encoding="utf-8") as handle:
        handle.write(f"{server_child.pid} {psutil.Process(server_child.pid).create_time()!r}")

    class Health(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"ok": True, "status": "alive"}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), Health).serve_forever()
""")


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _server_child(written: Path) -> psutil.Process | None:
    """The very process the fake launcher started, or None once it is gone (its number may be another's by now)."""
    pid, started = written.read_text(encoding="utf-8").split()
    try:
        process = psutil.Process(int(pid))
        return process if process.create_time() == float(started) else None
    except psutil.NoSuchProcess:
        return None


def _smoke_ends_the_server_child(tmp_path: Path) -> None:
    launcher = tmp_path / "fake_launcher.py"
    launcher.write_text(FAKE_LAUNCHER, encoding="utf-8")
    written = tmp_path / "server-child.txt"
    port = _free_port()
    result = smoke_app.run_app_smoke(
        command=[sys.executable, str(launcher), str(port), str(written)],
        cwd=tmp_path, port=port, timeout=30, check_root=False, public_probes=True,
        data_dir=tmp_path / "data",
    )
    child = _server_child(written) if written.exists() else None
    try:
        assert result.ok, result.messages
        if child is not None:
            child.wait(timeout=5)
    except psutil.TimeoutExpired:
        pytest.fail("the launched command's child outlived the smoke")
    finally:
        if child is not None and child.is_running():
            child.kill()


def test_the_launchers_server_child_stops_with_the_smoke(tmp_path) -> None:
    _smoke_ends_the_server_child(tmp_path)


def test_a_child_started_at_once_stops_with_the_smoke_on_a_slow_computer(tmp_path, monkeypatch) -> None:
    """The smoke goes on only once the command has started its server, or is held from starting anything."""
    start = subprocess.Popen
    written = tmp_path / "server-child.txt"

    def slow_start(*args, **kwargs):
        process = start(*args, **kwargs)
        started = psutil.Process(process.pid)
        deadline = time.monotonic() + 30
        while not written.exists() and started.status() != psutil.STATUS_STOPPED and time.monotonic() < deadline:
            time.sleep(0.01)
        return process

    monkeypatch.setattr(smoke_app.subprocess, "Popen", slow_start)
    _smoke_ends_the_server_child(tmp_path)
