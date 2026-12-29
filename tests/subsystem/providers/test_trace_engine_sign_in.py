"""Connecting Trace Engine (OAuth device flow on 127.0.0.1), with Trace Engine faked on a loopback port."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.subsystem


@pytest.fixture
def trace(monkeypatch):
    """A fake Trace Engine; saving is recorded. ``approved`` lets the token request succeed."""
    from row_bot.application import trace_engine_sign_in

    state = SimpleNamespace(asked=[], saved=[], approved=threading.Event(), redirect_to=None, error=None,
                            base_url="http://127.0.0.1:47631/v1", module=trace_engine_sign_in)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 -- http.server's name
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.asked.append((self.path, body))
            if state.redirect_to:
                self.send_response(307)
                self.send_header("Location", state.redirect_to + self.path)
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif self.path == "/oauth/device_authorization":
                self._json(200, {"device_code": "device-secret", "user_code": "TULIP-42", "interval": 0.05,
                                 "expires_in": 60})
            elif state.approved.is_set():
                self._json(200, {"access_token": "te-synthetic", "base_url": state.base_url})
            else:
                self._json(400, {"error": state.error or "authorization_pending"})

        def _json(self, status: int, answer: dict) -> None:
            data = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    state.port = server.server_address[1]
    monkeypatch.setattr(trace_engine_sign_in, "_read_port", lambda: state.port)
    monkeypatch.setattr(trace_engine_sign_in, "_open_app", lambda: False)
    monkeypatch.setattr(trace_engine_sign_in, "_save", lambda *found: state.saved.append(found))
    trace_engine_sign_in._FLOWS.clear()
    yield state
    for flow in trace_engine_sign_in._FLOWS.values():
        trace_engine_sign_in._cancel(flow)
    trace_engine_sign_in._FLOWS.clear()
    server.shutdown()
    server.server_close()


def _until(trace, flow, phase: str) -> dict:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        now = trace.module.read(owner_id="owner", flow_id=flow["flow_id"])
        if now["phase"] == phase:
            return now
        time.sleep(0.01)
    raise AssertionError(f"still {now['phase']}, not {phase}")


def _ended() -> None:
    """The connecting thread has finished, so nothing more can be saved."""
    for thread in threading.enumerate():
        if thread.name == "row-bot-trace-engine":
            thread.join(10)
            assert not thread.is_alive()


def test_the_approved_code_becomes_the_saved_address_and_key(trace):
    flow = trace.module.start(owner_id="owner")

    assert _until(trace, flow, "waiting")["user_code"] == "TULIP-42"
    assert trace.saved == []
    trace.approved.set()
    assert _until(trace, flow, "done")["user_code"] is None
    assert trace.saved == [("http://127.0.0.1:47631/v1", "te-synthetic")]
    assert trace.asked[0] == ("/oauth/device_authorization", {"client_name": "Row-Bot"})


def test_a_redirect_is_not_followed(trace):
    elsewhere = []

    class Elsewhere(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            elsewhere.append(self.path)

        def log_message(self, *_args) -> None:
            pass

    other = ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)
    threading.Thread(target=other.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    try:
        flow = trace.module.start(owner_id="owner")
        _until(trace, flow, "waiting")
        trace.redirect_to = f"http://127.0.0.1:{other.server_address[1]}"
        _until(trace, flow, "failed")
    finally:
        other.shutdown()
        other.server_close()
    assert elsewhere == [] and trace.saved == []


def test_cancel_works_before_there_is_a_code(trace, monkeypatch):
    port, trace.port = trace.port, None
    monkeypatch.setattr(trace.module, "_open_app", lambda: True)
    flow = trace.module.start(owner_id="owner")

    assert trace.module.cancel(owner_id="owner", flow_id=flow["flow_id"])["phase"] == "cancelled"
    trace.port = port
    trace.approved.set()
    _ended()
    assert trace.asked == [] and trace.saved == []


def test_cancel_before_trace_engine_is_opened_never_opens_it(trace, monkeypatch):
    looking, cancelled, opened = threading.Event(), threading.Event(), []

    def read_port():
        looking.set()
        assert cancelled.wait(10)

    monkeypatch.setattr(trace.module, "_read_port", read_port)
    monkeypatch.setattr(trace.module, "_open_app", lambda: opened.append(True))
    flow = trace.module.start(owner_id="owner")
    assert looking.wait(10)
    trace.module.cancel(owner_id="owner", flow_id=flow["flow_id"])
    cancelled.set()
    _ended()
    assert opened == [] and trace.saved == []


def test_nothing_is_saved_when_it_is_approved_after_cancel(trace):
    flow = trace.module.start(owner_id="owner")
    _until(trace, flow, "waiting")
    trace.module.cancel(owner_id="owner", flow_id=flow["flow_id"])
    trace.approved.set()
    _ended()
    assert trace.saved == []
    assert trace.module.read(owner_id="owner", flow_id=flow["flow_id"])["phase"] == "cancelled"


def test_a_window_that_closed_without_cancelling_saves_nothing(trace, monkeypatch):
    flow = trace.module.start(owner_id="owner")
    _until(trace, flow, "waiting")
    monkeypatch.setattr(trace.module, "GONE_SECONDS", 0)
    trace.approved.set()
    _ended()
    assert trace.saved == []


@pytest.mark.parametrize(("change", "phase"), [
    ({"port": None}, "missing"),
    ({"error": "access_denied"}, "denied"),
    ({"error": "expired_token"}, "failed"),
])
def test_why_it_did_not_connect_is_said(trace, change, phase):
    vars(trace).update(change)
    flow = trace.module.start(owner_id="owner")

    assert _until(trace, flow, phase)["message"]
    assert trace.saved == []


def test_an_address_off_this_computer_is_refused(trace):
    trace.base_url = "http://192.0.2.1:47631/v1"
    trace.approved.set()
    _until(trace, trace.module.start(owner_id="owner"), "failed")
    assert trace.saved == []


def test_a_sign_in_is_only_its_owners(trace):
    from row_bot.application.client_platform import ClientPlatformError

    flow = trace.module.start(owner_id="owner")
    with pytest.raises(ClientPlatformError):
        trace.module.read(owner_id="someone-else", flow_id=flow["flow_id"])
