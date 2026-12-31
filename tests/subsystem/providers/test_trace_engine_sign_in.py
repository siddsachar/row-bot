"""Connecting Trace Engine (OAuth device flow on 127.0.0.1), with Trace Engine faked on a loopback port."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from tests.subsystem.providers import test_provider_settings_controls as fixtures

store = fixtures.store
pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

PENDING = {"error": "authorization_pending"}


@pytest.fixture
def trace(monkeypatch):
    """A fake Trace Engine; saving is recorded. ``approved`` lets the token request succeed."""
    from row_bot.application import trace_engine_sign_in

    state = SimpleNamespace(asked=[], saved=[], approved=threading.Event(), redirect_to=None, error=None,
                            base_url=None, module=trace_engine_sign_in, code={}, code_answer=None, token_answer=None,
                            models=["qwen3"], opened=0, save=trace_engine_sign_in._save)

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
                self._json(*state.code_answer or (200, {"device_code": "device-secret", "user_code": "TULIP-42",
                                                        "interval": 0.05, "expires_in": 60, **state.code}))
            elif state.token_answer:
                self._json(*state.token_answer)
            elif state.approved.is_set():
                self._json(200, {"access_token": "te-synthetic", "base_url": state.base_url})
            else:
                self._json(400, {"error": state.error or "authorization_pending"})

        def do_GET(self) -> None:  # noqa: N802
            known = self.headers["Authorization"] == "Bearer te-synthetic"
            if self.path == "/v1/models" and known and state.models is not None:
                self._json(200, {"object": "list", "data": [{"id": name} for name in state.models]})
            else:
                self._json(404, {"error": "te-synthetic is not for a log"})

        def _json(self, status: int, answer) -> None:
            data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    state.port = server.server_address[1]
    state.base_url = f"http://127.0.0.1:{state.port}/v1"
    monkeypatch.setattr(trace_engine_sign_in, "INTERVAL_SECONDS", (0.02, 0.05, 30.0))
    monkeypatch.setattr(trace_engine_sign_in, "_read_port", lambda: state.port)
    monkeypatch.setattr(trace_engine_sign_in, "_open_app", lambda: False)
    monkeypatch.setattr(trace_engine_sign_in, "_save", lambda *found: state.saved.append(found) or (1, "remote"))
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
    assert trace.saved == [(trace.base_url, "te-synthetic")]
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
    ({"error": "expired_token"}, "expired"),
    ({"error": "invalid_grant"}, "expired"),
    ({"error": "server_error"}, "failed"),
    ({"code_answer": (429, {"error": "slow_down"})}, "failed"),
])
def test_why_it_did_not_connect_is_said(trace, change, phase):
    vars(trace).update(change)
    flow = trace.module.start(owner_id="owner")

    assert _until(trace, flow, phase)["message"]
    assert trace.saved == []


@pytest.mark.parametrize("address", [
    "http://192.0.2.1:{port}/v1", "https://127.0.0.1:{port}/v1", "http://127.0.0.1:1/v1", "http://127.0.0.1/v1",
    "http://localhost:{port}/v1", "http://127.0.0.1:{port}@192.0.2.1/v1", "http://me:pw@127.0.0.1:{port}/v1",
    "http://127.0.0.1:{port}/v1?key=te-synthetic", "http://127.0.0.1:{port}/v1#x", "http://127.0.0.1:{port}/../v1/a b",
    "http://127.0.0.1:nine/v1", "http://[::1/v1", "http://127.0.0.1:{port}/" + "v" * 300, "", None, 7, ["x"],
])
def test_only_the_trace_engine_that_was_asked_can_be_the_address(trace, address):
    trace.base_url = address.replace("{port}", str(trace.port)) if isinstance(address, str) else address
    trace.approved.set()
    _until(trace, trace.module.start(owner_id="owner"), "failed")
    assert trace.saved == []


def test_a_sign_in_is_only_its_owners(trace):
    from row_bot.application.client_platform import ClientPlatformError

    flow = trace.module.start(owner_id="owner")
    with pytest.raises(ClientPlatformError):
        trace.module.read(owner_id="someone-else", flow_id=flow["flow_id"])


# --- A Trace Engine that isn't there -----------------------------------------------------------------------------


def _unused_port() -> int:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.mark.parametrize("left_over", ["nobody", "another_program", "not_json", "a_list", "too_much"])
def test_a_port_left_over_or_taken_by_something_else_opens_the_app_and_waits_for_the_new_one(
        trace, monkeypatch, left_over):
    port = trace.port
    answers = {"another_program": (404, {"detail": "Not Found"}), "not_json": (200, b"<html>hello</html>"),
               "a_list": (200, ["device_code", "user_code"]), "too_much": (200, b'{"a":"' + b"x" * 100_000 + b'"}')}
    trace.code_answer = answers.get(left_over)
    if left_over == "nobody":
        trace.port = _unused_port()

    def opens() -> bool:
        trace.opened += 1
        trace.port, trace.code_answer = port, None
        return True

    monkeypatch.setattr(trace.module, "_open_app", opens)
    trace.approved.set()

    _until(trace, trace.module.start(owner_id="owner"), "done")
    assert trace.opened == 1 and trace.saved == [(trace.base_url, "te-synthetic")]


def test_a_trace_engine_that_never_answers_ends_with_what_to_do(trace, monkeypatch):
    trace.port = _unused_port()
    monkeypatch.setattr(trace.module, "_open_app", lambda: True)
    monkeypatch.setattr(trace.module, "START_SECONDS", 0.6)

    said = _until(trace, trace.module.start(owner_id="owner"), "missing")["message"]
    assert "didn't answer" in said and "connect again" in said


def test_a_running_trace_engine_is_not_opened_again(trace, monkeypatch):
    monkeypatch.setattr(trace.module, "_open_app", lambda: pytest.fail("It already runs"))
    _until(trace, trace.module.start(owner_id="owner"), "waiting")


@pytest.mark.parametrize(("written", "port"), [
    ('{"port": 47631, "pid": 1, "version": "0.4.2"}', 47631), ('{"port": "47631"}', None), ('{"port": 80}', None),
    ('{"port": 70000}', None), ('{"port": true}', None), ('{"port": 47631.0}', None), ("[47631]", None), ("{", None),
    ("[" * 100_000, None), ('{"port": 47631' + " " * 100_000 + "}", None), (None, None),
], ids=range(11))
def test_only_a_sensible_port_is_read(monkeypatch, tmp_path, written, port):
    from row_bot.application import trace_engine_sign_in

    monkeypatch.setattr(trace_engine_sign_in, "_state_dir", lambda: tmp_path)
    if written is not None:
        (tmp_path / "gateway.json").write_text(written, encoding="utf-8")
    assert trace_engine_sign_in._read_port() == port


# --- Answers that can't be used ----------------------------------------------------------------------------------


@pytest.mark.parametrize("answer", [
    {"user_code": "<b>TULIP</b>"}, {"user_code": "T" * 200}, {"user_code": ""}, {"user_code": 42},
    {"device_code": "line\nbreak"}, {"device_code": "x" * 5000}, {"device_code": None},
])
def test_an_odd_code_is_never_shown(trace, answer):
    trace.code = answer
    ended = _until(trace, trace.module.start(owner_id="owner"), "failed")
    assert ended["user_code"] is None and "can't use" in ended["message"]


@pytest.mark.parametrize("answer", [
    (200, b"not json"), (200, []), (200, {}), (200, {"access_token": ""}), (200, {"access_token": "a\r\nHost: x"}),
    (200, {"access_token": "k" * 5000}), (200, b"[" * 5000), (200, b"x" * 100_000), (500, {}),
])
def test_an_odd_token_answer_saves_nothing_and_says_so(trace, answer):
    trace.token_answer = answer
    assert "can't use" in _until(trace, trace.module.start(owner_id="owner"), "failed")["message"]
    assert trace.saved == []


@pytest.mark.parametrize(("value", "used"), [
    (5, 5), (0, 1), (-9, 1), (1e300, 30), (10 ** 400, 30), (float("nan"), 5), (float("inf"), 5), ("2", 5), (True, 5),
    (None, 5), ([1], 5),
])
def test_the_time_between_questions_is_kept_sane(value, used):
    from row_bot.application import trace_engine_sign_in as module

    assert module._within(value, (1.0, 5.0, 30.0)) == used


def test_a_code_that_runs_out_is_not_asked_about_for_ever(trace, monkeypatch):
    monkeypatch.setattr(trace.module, "EXPIRY_SECONDS", (0.05, 0.1, 0.2))
    trace.code = {"expires_in": 10 ** 9}
    ended = _until(trace, trace.module.start(owner_id="owner"), "expired")
    assert "Connect again for a new one" in ended["message"] and trace.saved == []


def test_the_key_and_the_codes_are_never_logged_or_said(trace, caplog, monkeypatch):
    def refused(base_url, key):
        raise RuntimeError(f"could not store {key}")

    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(trace.module, "_save", refused)
    trace.approved.set()
    ended = _until(trace, trace.module.start(owner_id="owner"), "failed")
    trace.token_answer = (200, {"access_token": "te-synthetic", "base_url": "http://192.0.2.1/te-synthetic"})
    other = _until(trace, trace.module.start(owner_id="owner"), "failed")
    words = caplog.text + json.dumps([ended, other]) + repr(list(trace.module._FLOWS.values()))
    assert "te-synthetic" not in words and "device-secret" not in words
    assert "couldn't be saved: RuntimeError" in caplog.text


# --- Trying again ------------------------------------------------------------------------------------------------


def test_a_second_connect_ends_the_first_and_only_the_second_saves(trace):
    first = trace.module.start(owner_id="owner")
    _until(trace, first, "waiting")
    second = trace.module.start(owner_id="owner")

    assert trace.module.read(owner_id="owner", flow_id=first["flow_id"])["phase"] == "cancelled"
    _until(trace, second, "waiting")
    trace.approved.set()
    _until(trace, second, "done")
    _ended()
    assert len(trace.saved) == 1


def test_a_window_away_too_long_is_told_why_nothing_was_connected(trace, monkeypatch):
    flow = trace.module.start(owner_id="owner")
    _until(trace, flow, "waiting")
    monkeypatch.setattr(trace.module, "GONE_SECONDS", 0)
    _ended()
    assert "nothing was connected" in trace.module.read(owner_id="owner", flow_id=flow["flow_id"])["message"]


# --- What is saved -----------------------------------------------------------------------------------------------


def _connect(trace, monkeypatch) -> dict:
    monkeypatch.setattr(trace.module, "_save", trace.save)
    trace.approved.set()
    return _until(trace, trace.module.start(owner_id="owner"), "done")


def test_it_is_saved_as_the_careful_case_with_its_key_in_the_secret_store(trace, store, monkeypatch):
    from row_bot.providers import config, custom
    from row_bot.providers.catalog import is_own_model_server, provider_billing

    done = _connect(trace, monkeypatch)
    assert (done["model_count"], done["execution_location"], done["message"]) == (1, "remote", "")
    saved = custom.get_custom_endpoint("trace-engine")
    assert (saved["name"], saved["base_url"], saved["execution_location"], saved["risk_label"]) == (
        "Trace Engine", trace.base_url, "remote", "custom_endpoint")
    assert custom.custom_endpoint_secret("custom_openai_trace-engine") == "te-synthetic"
    assert "te-synthetic" not in config.CONFIG_PATH.read_text(encoding="utf-8")
    # Nothing takes its models for private or free ones.
    assert not is_own_model_server("custom_openai_trace-engine")
    assert provider_billing("custom_openai_trace-engine", "qwen3") != "local"


def test_connecting_again_keeps_what_the_person_chose(trace, store, monkeypatch):
    from row_bot.providers import custom

    _connect(trace, monkeypatch)
    custom.save_custom_endpoint({**custom.get_custom_endpoint("trace-engine"), "execution_location": "local",
                                 "name": "My computers", "reasoning_mode": "off"})
    done = _connect(trace, monkeypatch)
    saved = custom.get_custom_endpoint("trace-engine")
    assert done["execution_location"] == "local"
    assert (saved["execution_location"], saved["risk_label"], saved["name"], saved["reasoning_mode"]) == (
        "local", "local_private", "My computers", "off")
    assert len(custom.list_custom_endpoints()) == 1


def test_a_server_of_the_persons_with_that_name_elsewhere_is_left_alone(trace, store, monkeypatch):
    from row_bot.providers import custom

    custom.save_custom_endpoint({"id": "trace-engine", "name": "Mine", "base_url": "https://models.example.invalid/v1",
                                 "execution_location": "remote"})
    _connect(trace, monkeypatch)
    assert custom.get_custom_endpoint("trace-engine")["base_url"] == "https://models.example.invalid/v1"
    assert custom.get_custom_endpoint("trace-engine-2")["base_url"] == trace.base_url


@pytest.mark.parametrize("models", [[], None])
def test_connected_without_a_model_says_what_to_do(trace, store, monkeypatch, caplog, models):
    from row_bot.providers import custom

    trace.models = models
    done = _connect(trace, monkeypatch)
    assert done["model_count"] == 0 and "Add a model in Trace Engine" in done["message"]
    assert custom.get_custom_endpoint("trace-engine") is not None
    assert "te-synthetic" not in caplog.text


# --- Opening its app ---------------------------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Windows opens a link with os.startfile")
@pytest.mark.parametrize("installed", [True, False])
def test_windows_opens_the_link_only_when_an_app_takes_it(monkeypatch, installed):
    import winreg

    from row_bot.application import trace_engine_sign_in as module

    opened = []

    def open_key(root, path):
        assert (root, path) == (winreg.HKEY_CLASSES_ROOT, r"traceengine\shell\open\command")
        if not installed:
            raise FileNotFoundError(path)

    monkeypatch.setattr(winreg, "OpenKey", open_key)
    monkeypatch.setattr(winreg, "CloseKey", lambda _key: None)
    monkeypatch.setattr(module.os, "startfile", opened.append)
    monkeypatch.setattr(module.subprocess, "Popen", lambda *_a, **_k: pytest.fail("No program is started"))
    assert module._open_app() is installed
    assert opened == (["traceengine://connect"] if installed else [])


@pytest.mark.parametrize(("system", "taken", "opened"), [
    ("darwin", "", ["/usr/bin/open", "traceengine://connect"]),
    ("linux", "trace-engine.desktop\n", ["xdg-open", "traceengine://connect"]),
    ("linux", "", None),
])
def test_a_mac_and_linux_open_it_without_a_shell(monkeypatch, system, taken, opened):
    from row_bot.application import trace_engine_sign_in as module

    ran = []

    def popen(command, **options):
        assert not options.get("shell")
        ran.append(command)
        return SimpleNamespace(wait=lambda timeout: 0)

    monkeypatch.setattr(module.sys, "platform", system)
    monkeypatch.setattr(module.subprocess, "Popen", popen)
    monkeypatch.setattr(module.subprocess, "run", lambda command, **_k: SimpleNamespace(stdout=taken.encode()))
    assert module._open_app() is (opened is not None)
    assert ran == ([opened] if opened else [])


def test_an_opener_that_stays_open_has_done_its_work(monkeypatch):
    from row_bot.application import trace_engine_sign_in as module

    def waits(timeout):
        raise subprocess.TimeoutExpired("xdg-open", timeout)

    monkeypatch.setattr(module.subprocess, "Popen", lambda *_a, **_k: SimpleNamespace(wait=waits))
    assert module._hand_over(["xdg-open", "traceengine://connect"]) is True


# --- Only on Row-Bot's own computer ------------------------------------------------------------------------------


def _post(client, headers):
    return client.post("/api/v1/settings/providers/trace-engine/sign-in", headers=headers, json={})


def test_the_api_connects_only_from_row_bots_own_computer(trace, monkeypatch):
    from tests.subsystem.client_protocol.test_protocol_security import bootstrap, client_app

    here, _, _ = client_app()
    with here:
        _, headers = bootstrap(here)
        started = _post(here, headers)
        assert started.status_code == 200, started.text
        read = here.get(f"/api/v1/settings/providers/trace-engine/sign-in/{started.json()['flow_id']}", headers=headers)
        assert read.status_code == 200
        ended = here.post(f"/api/v1/settings/providers/trace-engine/sign-in/{started.json()['flow_id']}/cancel",
                          headers=headers, json={})
        assert ended.json()["phase"] == "cancelled"
        _ended()
        trace.asked.clear()

        for name, value in (("ROW_BOT_CONTAINERIZED", "1"), ("ROW_BOT_HOSTED_BY", "pikapods")):
            with monkeypatch.context() as env:
                env.setenv(name, value)
                refused = _post(here, headers)
                assert (name, refused.status_code, refused.json()["code"]) == (name, 409, "desktop_only")

    phone, _, _ = client_app(remote=True)
    with phone:
        _, headers = bootstrap(phone)
        refused = _post(phone, headers)
        assert refused.status_code == 409 and refused.json()["code"] == "desktop_only"
    assert trace.asked == []
