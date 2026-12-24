"""Explicit subscription actions use isolated secrets and deterministic transports."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
import logging
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest

from row_bot.application import subscription_controls as controls
from row_bot.providers import chatgpt_siwc, codex, xai_oauth, config, auth_store
from row_bot.runtime import admissions
from tests.subsystem.providers.test_provider_settings_controls import store as store

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


class Client:
    def __init__(self):
        self.closed = Event()
    def close(self):
        self.closed.set()


START = {"codex": "start_codex_device_flow", "chatgpt_siwc": "start_chatgpt_siwc_flow",
         "xai_oauth": "start_xai_oauth_flow"}
EXCHANGE = {"codex": "exchange_codex_device_authorization", "chatgpt_siwc": "exchange_chatgpt_siwc_authorization",
            "xai_oauth": "exchange_xai_oauth_authorization"}


@pytest.fixture(params=controls.PROVIDERS)
def account(request, store, monkeypatch):
    provider = request.param
    real = {"codex": codex, "chatgpt_siwc": chatgpt_siwc, "xai_oauth": xai_oauth}[provider]
    calls = []
    flow = SimpleNamespace(verification_uri="https://example.invalid/device" if provider == "codex" else None,
        authorization_url="https://example.invalid/authorize?state=synthetic", user_code="SYNTHETIC" if provider == "codex" else None,
        expires_at="2030-01-01T00:00:00+00:00", code_verifier="private-verifier", redirect_uri="http://127.0.0.1:1455/callback",
        token_url="https://example.invalid/token", token_endpoint="https://example.invalid/token", client_id="synthetic-client", state="synthetic-state")
    module = SimpleNamespace(**{name: getattr(real, name) for name in dir(real) if not name.startswith("__")})
    def start(**kwargs):
        calls.append("start")
        return flow
    def exchange(*_a, **_kw):
        calls.append("exchange")
        if provider == "chatgpt_siwc":
            return chatgpt_siwc.SIWCTokenSet("synthetic-access", "synthetic-refresh", "synthetic-id",
                                             "2030-01-01T00:00:00+00:00", "oaiapp_synthetic", "synthetic-subject",
                                             chatgpt_siwc.SIWC_SCOPES)
        token_class = codex.CodexTokenSet if provider == "codex" else xai_oauth.XAIOAuthTokenSet
        return token_class(access_token="synthetic-access", refresh_token="synthetic-refresh", account_id="synthetic-account")
    setattr(module, START[provider], start)
    setattr(module, EXCHANGE[provider], exchange)
    module.poll_codex_device_authorization = lambda *_a, **_kw: SimpleNamespace()
    module.authorization_from_xai_oauth_callback = lambda *_a: SimpleNamespace()
    module.authorization_from_chatgpt_siwc_callback = lambda *_a: SimpleNamespace()
    # Signing out of the official route asks OpenAI to revoke first; nothing here reaches it.
    monkeypatch.setattr(chatgpt_siwc, "revoke_chatgpt_siwc_token", lambda *_a, **_kw: True)
    clients = []
    def factory(_guard):
        value = Client()
        clients.append(value)
        return value
    listener_done = Event()
    def listener(_flow, *, ready_callback, **_kw):
        ready_callback()
        listener_done.set()
        return SimpleNamespace()
    owner = controls.SubscriptionFlows(client_factory=factory, listener=listener)
    monkeypatch.setattr(owner, "_module", lambda _: module)
    monkeypatch.setattr("row_bot.application.provider_settings_commands.invalidate_provider_runtime", lambda: calls.append("invalidate"))
    yield provider, owner, module, calls, clients, listener_done
    owner.dispose()
    # The fake callback event precedes the owner's final cleanup. Join the
    # actual owned listener before asserting that shutdown has quiesced.
    for retained in owner._flows.values():
        if retained.thread is not None:
            retained.thread.join(5)
            assert not retained.thread.is_alive()
    assert owner.dispose()


def command(provider, operation="start", flow=None, value=None):
    payload = {"provider_id": provider, "provider_revision": controls.read_accounts().revision}
    if flow:
        payload.update({"flow_id": flow["flow_id"], "server_epoch": flow["server_epoch"]})
    if value is not None:
        payload["value"] = value
    return {"command_id": str(uuid4()), "type": f"provider.subscription.{operation}", "expected_revision": "0", "payload": payload}


def execute(owner, cmd, **kwargs):
    return owner.execute(owner_id=kwargs.get("owner_id", "synthetic-owner"), key=cmd["command_id"], command=cmd,
        validate=kwargs.get("validate", lambda: None), validate_review=kwargs.get("validate_review", lambda _: None))


def _wait_listener(account):
    _, owner, *_, listener_done = account
    assert listener_done.wait(5)
    for retained in owner._flows.values():
        if retained.thread is not None:
            retained.thread.join(5)
            assert not retained.thread.is_alive()


def finish(account, flow):
    provider, owner, *_ = account
    operation = "check"
    return execute(owner, command(provider, operation, flow, "synthetic-code" if operation == "submit" else None))


def test_passive_account_views_have_no_secrets_runtime_or_effects(account, store, monkeypatch):
    provider, owner, module, calls, *_ = account
    before = config.CONFIG_PATH.read_bytes()
    monkeypatch.setattr(auth_store, "get_provider_secret", lambda *_a, **_kw: pytest.fail("No secret reads"))
    snapshot = controls.read_accounts()
    assert len(snapshot.accounts) == 3 and all(item.runtime_state == "unknown" for item in snapshot.accounts)
    assert calls == [] and config.CONFIG_PATH.read_bytes() == before
    assert "private" not in json.dumps(asdict(snapshot))


SAVED_STATES = {
    "no-entry": (None, "disconnected"),
    "signed-out": ({"configured": False}, "disconnected"),
    "cleared-bundle": ({"configured": True, "oauth_bundle_ref": {"cleared": True}}, "disconnected"),
    "external-cli": ({"configured": True, "source": "external_cli"}, "metadata_only"),
    "row-bot-oauth": ({"configured": True, "source": "oauth_pkce"}, "saved"),
    "malformed": ({"configured": "yes"}, "unavailable"),
}


@pytest.mark.parametrize(("entry", "state"), list(SAVED_STATES.values()), ids=list(SAVED_STATES))
def test_saved_credentials_decide_the_account_state_the_client_offers_actions_for(store, entry, state):
    # Connect/Reconnect and Disconnect follow saved_state: a detected CLI login is
    # referenced metadata, a Row-Bot sign-in is a saved credential.
    providers = {} if entry is None else {provider: dict(entry) for provider in controls.PROVIDERS}
    config.save_provider_config({"providers": providers})

    snapshot = controls.read_accounts()

    assert {item.provider_id: item.saved_state for item in snapshot.accounts} == dict.fromkeys(controls.PROVIDERS, state)


def test_a_locked_keychain_stops_a_sign_in_before_it_starts(account, monkeypatch):
    """B370: no flow that would read as connected, or keep another provider waiting."""
    from row_bot import secret_store
    provider, owner, _, calls, *_ = account
    with monkeypatch.context() as locked:
        locked.setattr(secret_store, "is_available", lambda: False)
        with pytest.raises(controls.SubscriptionError, match="subscription_storage_unavailable"):
            execute(owner, command(provider))
    assert calls == [] and not owner._flows
    start = execute(owner, command(provider))
    if provider in controls.LOOPBACK:
        _wait_listener(account)
    assert start["flow"]["state"] in {"waiting", "starting"}


def test_a_sign_in_the_keychain_refuses_ends_without_blocking_the_next(account, monkeypatch):
    from row_bot import secret_store
    provider, owner, module, calls, *_ = account
    start = execute(owner, command(provider))
    if provider in controls.LOOPBACK:
        _wait_listener(account)
    name = "save_xai_oauth_tokens" if provider == "xai_oauth" else f"save_{provider}_oauth_tokens"

    def refuse(*_a, **_kw):
        raise secret_store.SecretStoreError("secure_storage_write_failed")

    with monkeypatch.context() as locked:
        locked.setattr(module, name, refuse)
        with pytest.raises(controls.SubscriptionError, match="subscription_storage_unavailable"):
            finish(account, start["flow"])
    assert controls.read_accounts().accounts[controls.PROVIDERS.index(provider)].saved_state == "disconnected"
    again = execute(owner, command(provider))  # Not "subscription_busy": the refused sign-in ended.
    if provider in controls.LOOPBACK:
        _wait_listener(account)
    assert again["flow"]["flow_id"] != start["flow"]["flow_id"]


def test_explicit_signin_publishes_once_and_durable_receipt_is_redacted(account):
    provider, owner, _, calls, _, listener_done = account
    cmd = command(provider)
    start = execute(owner, cmd)
    if provider in controls.LOOPBACK:
        _wait_listener(account)
    assert start["flow"]["authorization_url"].startswith("https://") and calls == ["start"]
    result = finish(account, start["flow"])
    assert result["flow"]["state"] == "connected" and calls.count("exchange") == 1
    assert auth_store.get_provider_secret(provider, "access_token") == "synthetic-access"
    assert result["flow"]["quiescent"]
    receipt = controls.read_receipt(provider_id=provider, owner_id="synthetic-owner", command_id=result["command_id"], validate=lambda: None)
    assert receipt["published"] and receipt["status"] == "completed"
    encoded = json.dumps(receipt)
    assert all(value not in encoded for value in ("synthetic-access", "synthetic-refresh", "private-verifier", "synthetic-code"))
    saved_start = admissions.receipt("synthetic-owner", cmd["command_id"])
    assert saved_start["flow"]["authorization_url"] is None and saved_start["flow"]["device_code"] is None


@pytest.mark.parametrize("account", ["codex"], indirect=True)
def test_a_device_code_approved_with_no_page_open_still_signs_in(account, caplog):
    """The server checks ChatGPT's device code itself, so approving it after closing the page still
    connects (B342). Nothing but Start is ever sent."""
    provider, owner, module, calls, *_ = account
    approved = Event()
    module.start_codex_device_flow = lambda **_kw: SimpleNamespace(
        verification_uri="https://example.invalid/device", user_code="SYNTHETIC", interval_seconds=0.01,
        expires_at="2030-01-01T00:00:00+00:00")
    module.poll_codex_device_authorization = lambda *_a, **_kw: SimpleNamespace() if approved.is_set() else None

    caplog.set_level(logging.INFO, logger=controls.logger.name)
    start = execute(owner, command(provider))
    assert start["flow"]["state"] == "waiting"
    approved.set()  # The person approves the code on another device; no page asks Row-Bot to check.
    retained = owner._flows[start["flow"]["flow_id"]]
    retained.thread.join(5)

    assert not retained.thread.is_alive() and calls.count("exchange") == 1
    assert auth_store.get_provider_secret(provider, "access_token") == "synthetic-access"
    seen = owner.read(owner_id="synthetic-owner", flow_id=start["flow"]["flow_id"],
                      server_epoch=start["flow"]["server_epoch"], validate=lambda: None)
    assert seen.state == "connected" and seen.quiescent
    # The log says it finished (R22), and never holds the code or a token.
    assert "A ChatGPT sign-in checked on the server finished: connected" in caplog.text
    assert all(value not in caplog.text for value in ("SYNTHETIC", "synthetic-access", "synthetic-refresh"))


@pytest.mark.parametrize("account", ["codex"], indirect=True)
def test_a_device_code_nobody_approves_ends_with_a_log_line_that_says_why(account, caplog, monkeypatch):
    provider, owner, module, calls, *_ = account
    module.start_codex_device_flow = lambda **_kw: SimpleNamespace(
        verification_uri="https://example.invalid/device", user_code="SYNTHETIC", interval_seconds=0.01,
        expires_at="2030-01-01T00:00:00+00:00")
    module.poll_codex_device_authorization = lambda *_a, **_kw: None
    caplog.set_level(logging.INFO, logger=controls.logger.name)

    start = execute(owner, command(provider))
    retained = owner._flows[start["flow"]["flow_id"]]
    retained.deadline = 0  # Ten minutes have passed.
    retained.thread.join(5)

    assert not retained.thread.is_alive() and "exchange" not in calls
    assert "A ChatGPT sign-in checked on the server stopped: subscription_expired" in caplog.text
    assert "SYNTHETIC" not in caplog.text


def test_original_start_receipt_retry_does_not_begin_second_flow(account, monkeypatch):
    provider, owner, _, calls, *_ = account
    original = admissions.complete_command
    monkeypatch.setattr(admissions, "complete_command", lambda *_a: (_ for _ in ()).throw(OSError("synthetic failure")))
    cmd = command(provider)
    with pytest.raises(controls.SubscriptionError):
        execute(owner, cmd)
    monkeypatch.setattr(admissions, "complete_command", original)
    assert execute(owner, cmd)["flow"]["state"] == "waiting"
    assert calls == ["start"]


def test_wrong_owner_and_epoch_cannot_read_or_submit_flow(account):
    provider, owner, _, calls, *_ = account
    flow = execute(owner, command(provider))["flow"]
    for owner_id, epoch in (("other-owner", flow["server_epoch"]), ("synthetic-owner", str(uuid4()))):
        with pytest.raises(controls.SubscriptionError, match="subscription_flow_unavailable"):
            owner.read(owner_id=owner_id, flow_id=flow["flow_id"], server_epoch=epoch, validate=lambda: None)
    with pytest.raises(controls.SubscriptionError, match="subscription_flow_unavailable"):
        execute(owner, command(provider, "check", flow), owner_id="other-owner")
    assert calls == ["start"]


def test_cancel_during_exchange_retains_admission_until_real_return(account, monkeypatch):
    provider, owner, module, calls, clients, listener_done = account
    flow = execute(owner, command(provider))["flow"]
    if provider in controls.LOOPBACK:
        _wait_listener(account)
    arrived, release = Event(), Event()
    name = EXCHANGE[provider]
    original = getattr(module, name)
    def wait(*args, **kwargs):
        arrived.set()
        assert release.wait(5)
        return original(*args, **kwargs)
    monkeypatch.setattr(module, name, wait)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(finish, account, flow)
        try:
            assert arrived.wait(5)
            result = execute(owner, command(provider, "cancel", flow))
            assert result["flow"]["state"] == "draining" and not result["flow"]["quiescent"]
            with pytest.raises(controls.SubscriptionError, match="subscription_busy"):
                execute(owner, command(provider))
            assert clients[-1].closed.is_set()
        finally:
            release.set()
        with pytest.raises(controls.SubscriptionError, match="subscription_cancelled"):
            pending.result(5)
    assert not auth_store.get_provider_secret(provider, "access_token")
    assert owner.read(owner_id="synthetic-owner", flow_id=flow["flow_id"], server_epoch=flow["server_epoch"], validate=lambda: None).quiescent


def test_flow_review_binds_exact_identity(account):
    provider, owner, *_ = account
    flow = execute(owner, command(provider))["flow"]
    revision = controls.read_accounts().revision
    first = controls.review_action(provider, revision, "check", flow_id=flow["flow_id"], server_epoch=flow["server_epoch"], validate=lambda: None)
    other = controls.review_action(provider, revision, "check", flow_id=str(uuid4()), server_epoch=flow["server_epoch"], validate=lambda: None)
    assert first["action_digest"] != other["action_digest"]


def test_uncertain_exchange_is_not_replayed(account, monkeypatch):
    provider, owner, module, calls, _, listener_done = account
    flow = execute(owner, command(provider))["flow"]
    if provider in controls.LOOPBACK:
        _wait_listener(account)
    name = EXCHANGE[provider]
    def fail(*_a, **_kw):
        calls.append("uncertain-exchange")
        raise OSError("synthetic lost reply")
    monkeypatch.setattr(module, name, fail)
    operation = "check"
    cmd = command(provider, operation, flow, "synthetic-code" if operation == "submit" else None)
    with pytest.raises(controls.SubscriptionError, match="subscription_uncertain"):
        execute(owner, cmd)
    with pytest.raises(controls.SubscriptionError, match="subscription_uncertain"):
        execute(owner, cmd)
    assert calls.count("uncertain-exchange") == 1


def test_publication_failure_reuses_held_tokens_without_second_exchange(account, monkeypatch):
    provider, owner, _, calls, _, listener_done = account
    flow = execute(owner, command(provider))["flow"]
    if provider in controls.LOOPBACK:
        _wait_listener(account)
    operation = "check"
    cmd = command(provider, operation, flow, "synthetic-code" if operation == "submit" else None)
    original = auth_store.save_provider_config
    monkeypatch.setattr(auth_store, "save_provider_config", lambda *_a, **_kw: (_ for _ in ()).throw(OSError("synthetic failure")))
    with pytest.raises(controls.SubscriptionError, match="subscription_uncertain"):
        execute(owner, cmd)
    monkeypatch.setattr(auth_store, "save_provider_config", original)
    assert execute(owner, cmd)["flow"]["state"] == "connected"
    assert calls.count("exchange") == 1


def test_passive_published_receipt_and_exact_recovery_do_not_reexchange(account, monkeypatch):
    provider, owner, _, calls, _, listener_done = account
    flow = execute(owner, command(provider))["flow"]
    if provider in controls.LOOPBACK:
        _wait_listener(account)
    operation = "check"
    cmd = command(provider, operation, flow, "synthetic-code" if operation == "submit" else None)
    original = admissions.complete_command
    monkeypatch.setattr(admissions, "complete_command", lambda *_a: (_ for _ in ()).throw(OSError("synthetic reply failure")))
    with pytest.raises(controls.SubscriptionError, match="subscription_uncertain"):
        execute(owner, cmd)
    before = config.CONFIG_PATH.read_bytes()
    receipt = controls.read_receipt(provider_id=provider, owner_id="synthetic-owner", command_id=cmd["command_id"], validate=lambda: None)
    assert receipt["published"] and receipt["status"] == "completed"
    assert config.CONFIG_PATH.read_bytes() == before
    monkeypatch.setattr(admissions, "complete_command", original)
    assert execute(owner, cmd)["flow"]["state"] == "connected"
    assert calls.count("exchange") == 1 and config.CONFIG_PATH.read_bytes() == before


def test_explicit_disconnect_and_restore_preserve_original_bytes(account):
    provider, owner, _, calls, _, listener_done = account
    flow = execute(owner, command(provider))["flow"]
    if provider in controls.LOOPBACK:
        _wait_listener(account)
    finish(account, flow)
    execute(owner, command(provider, "disconnect"))
    assert not auth_store.get_provider_secret(provider, "access_token")
    if provider == "chatgpt_siwc":
        # The official route revoked it at OpenAI: nothing is kept to bring back.
        with pytest.raises(controls.SubscriptionError, match="subscription_recovery_unavailable"):
            execute(owner, command(provider, "restore"))
        assert not auth_store.get_provider_secret(provider, "refresh_token")
        return
    restored = execute(owner, command(provider, "restore"))
    assert restored["status"] == "completed" and auth_store.get_provider_secret(provider, "access_token") == "synthetic-access"
    assert calls.count("exchange") == 1


def test_cold_subscription_snapshot_creates_nothing(tmp_path):
    import os
    import subprocess
    import sys
    cold = tmp_path / "cold-saved-subscriptions"
    code = """
from pathlib import Path
import os,sys
from row_bot.application.subscription_controls import read_accounts
assert len(read_accounts().accounts) == 3
assert 'row_bot.api_keys' not in sys.modules
assert not Path(os.environ['ROW_BOT_DATA_DIR']).exists()
"""
    result = subprocess.run([sys.executable, "-c", code], env={**os.environ, "ROW_BOT_DATA_DIR": str(cold)}, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("chunks,encoding", [([b"x" * (256 * 1024 + 1)], "identity"), ([b"{}"], "gzip")], ids=["oversized", "compressed"])
def test_bounded_auth_client_rejects_large_or_encoded_responses(monkeypatch, chunks, encoding):
    import httpx
    class Response:
        headers = {"content-encoding": encoding}
        status_code = 200
        request = httpx.Request("GET", "https://example.invalid")
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_a):
            return False
        async def aiter_raw(self):
            for chunk in chunks:
                yield chunk
    class Http:
        def __init__(self, **_kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_a):
            return False
        def stream(self, *_a, **kwargs):
            assert kwargs["headers"]["Accept-Encoding"] == "identity"
            return Response()
    monkeypatch.setattr(httpx, "AsyncClient", Http)
    with pytest.raises(controls.SubscriptionError, match="subscription_response_invalid"):
        controls._BoundedClient(lambda: None).get("https://example.invalid")


def test_original_start_cancel_during_admission_wait_retains_real_drain(account, monkeypatch):
    provider, owner, _, calls, *_ = account
    arrived, release = Event(), Event()
    original = admissions.claim_command
    def waiting(*args, **kwargs):
        result = original(*args, **kwargs)
        arrived.set()
        assert release.wait(5)
        return result
    monkeypatch.setattr(admissions, "claim_command", waiting)
    cmd = command(provider)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(execute, owner, cmd)
        try:
            assert arrived.wait(5)
            cancelled = owner.cancel_start(owner_id="synthetic-owner", command_id=cmd["command_id"], validate=lambda: None)
            assert cancelled.state == "draining" and not cancelled.quiescent
            assert owner.has_pending()
            with pytest.raises(controls.SubscriptionError, match="subscription_busy"):
                execute(owner, command(provider))
        finally:
            release.set()
        with pytest.raises(controls.SubscriptionError, match="subscription_cancelled"):
            future.result(5)
    assert calls == [] and not owner.has_pending()
    assert controls.read_receipt(provider_id=provider, owner_id="synthetic-owner", command_id=cmd["command_id"], validate=lambda: None)["status"] == "rejected"


def test_original_start_cancel_during_provider_wait_and_wrong_owner_denial(account, monkeypatch):
    provider, owner, module, calls, *_ = account
    arrived, release = Event(), Event()
    name = START[provider]
    original = getattr(module, name)
    def waiting(**kwargs):
        arrived.set()
        assert release.wait(5)
        return original(**kwargs)
    monkeypatch.setattr(module, name, waiting)
    cmd = command(provider)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(execute, owner, cmd)
        try:
            assert arrived.wait(5)
            with pytest.raises(controls.SubscriptionError, match="subscription_flow_unavailable"):
                owner.cancel_start(owner_id="different-owner", command_id=cmd["command_id"], validate=lambda: None)
            assert owner.cancel_start(owner_id="synthetic-owner", command_id=cmd["command_id"], validate=lambda: None).state == "draining"
            assert not owner.dispose()
        finally:
            release.set()
        with pytest.raises(controls.SubscriptionError, match="subscription_cancelled"):
            future.result(5)
    assert owner.dispose() and not owner.has_pending()
    assert "exchange" not in calls


def test_cancel_after_publication_reports_connected_not_cancelled(account, monkeypatch):
    provider, owner, _, _, _, listener_done = account
    flow = execute(owner, command(provider))["flow"]
    if provider in controls.LOOPBACK:
        _wait_listener(account)
    arrived, release = Event(), Event()
    def after_publication():
        arrived.set()
        assert release.wait(5)
    monkeypatch.setattr("row_bot.application.provider_settings_commands.invalidate_provider_runtime", after_publication)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(finish, account, flow)
        try:
            assert arrived.wait(5)
            result = execute(owner, command(provider, "cancel", flow))
            assert result["flow"]["state"] == "connected" and not result["flow"]["quiescent"]
        finally:
            release.set()
        assert future.result(5)["flow"]["state"] == "connected"
    assert auth_store.get_provider_secret(provider, "access_token") == "synthetic-access"


def test_bounded_auth_client_close_cancels_stalled_body_and_closes_transport(monkeypatch):
    import asyncio
    import httpx
    reading, response_closed, client_closed = Event(), Event(), Event()
    class Response:
        headers = {}
        status_code = 200
        request = httpx.Request("GET", "https://example.invalid")
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_a):
            response_closed.set()
        async def aiter_raw(self):
            reading.set()
            await asyncio.Event().wait()
            yield b"unreachable"
    class Http:
        def __init__(self, **_kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_a):
            client_closed.set()
        def stream(self, *_a, **_kw):
            return Response()
    monkeypatch.setattr(httpx, "AsyncClient", Http)
    client = controls._BoundedClient(lambda: None)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.get, "https://example.invalid")
        try:
            assert reading.wait(5)
        finally:
            client.close()
        with pytest.raises(controls.SubscriptionError, match="subscription_cancelled"):
            future.result(5)
    assert response_closed.is_set() and client_closed.is_set()
    assert client.loop is None and client.task is None


def test_xai_strict_start_does_not_publish_discovery_and_legacy_default_does(store, monkeypatch):
    from tests.subsystem.providers.test_xai_oauth_provider import _HttpClient, _Response, _discovery_payload
    before = config.CONFIG_PATH.read_bytes()
    client = _HttpClient([_Response(payload=_discovery_payload())])
    flow = xai_oauth.start_xai_oauth_flow(http_client=client, persist_discovery=False)
    assert flow.authorization_url.startswith("https://auth.x.ai/")
    assert config.CONFIG_PATH.read_bytes() == before
    xai_oauth.start_xai_oauth_flow(http_client=_HttpClient([_Response(payload=_discovery_payload())]))
    assert config.CONFIG_PATH.read_bytes() != before


def test_xai_strict_listener_releases_accepted_partial_header_after_cancel(monkeypatch):
    import socket
    from tests.subsystem.providers.test_xai_oauth_provider import _free_loopback_port
    port = _free_loopback_port()
    ready, reading, cancel = Event(), Event(), Event()
    original = socket.socket.recv_into
    def receive(connection, *args, **kwargs):
        if connection.getsockname()[1] == port:
            reading.set()
        return original(connection, *args, **kwargs)
    monkeypatch.setattr(socket.socket, "recv_into", receive)
    flow = SimpleNamespace(redirect_uri=f"http://127.0.0.1:{port}/callback")
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(xai_oauth.wait_for_xai_oauth_loopback_authorization, flow,
            open_browser=False, ready_callback=ready.set, cancel_event=cancel,
            timeout_seconds=10, receive_timeout=0.05)
        try:
            assert ready.wait(5)
            with socket.create_connection(("127.0.0.1", port), timeout=5) as peer:
                peer.sendall(b"GET /callback HTTP/1.1\r\nX-Partial:")
                assert reading.wait(5)
                cancel.set()
                with pytest.raises(xai_oauth.XAIOAuthError) as error:
                    future.result(5)
                assert error.value.kind == "loopback_cancelled"
                assert peer.recv(1) == b""
        finally:
            cancel.set()
    with socket.socket() as rebound:
        rebound.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        rebound.bind(("127.0.0.1", port))


@pytest.mark.parametrize("account", ["codex"], indirect=True)
def test_an_expired_device_code_frees_chatgpt_for_a_new_sign_in(account):
    """A code nobody approved in time ends the sign-in; Connect starts a new code at once instead of
    saying another sign-in is still running until Row-Bot restarts (U6)."""
    provider, owner, module, calls, *_ = account
    now = [0.0]
    owner._clock = lambda: now[0]
    module.start_codex_device_flow = lambda **_kw: (calls.append("start"), SimpleNamespace(
        verification_uri="https://example.invalid/device", user_code="SYNTHETIC", interval_seconds=0.01,
        expires_at="2030-01-01T00:00:00+00:00"))[1]
    module.poll_codex_device_authorization = lambda *_a, **_kw: None

    first = execute(owner, command(provider))["flow"]
    now[0] += 3600  # Nobody approves the code before it runs out.
    owner._flows[first["flow_id"]].thread.join(5)
    expired = owner.read(owner_id="synthetic-owner", flow_id=first["flow_id"],
                         server_epoch=first["server_epoch"], validate=lambda: None)
    assert expired.state == "expired"

    second = execute(owner, command(provider))["flow"]
    assert second["flow_id"] != first["flow_id"] and second["state"] == "waiting"
    assert calls.count("start") == 2


def test_a_second_connect_from_the_same_window_picks_up_its_waiting_sign_in(account):
    """Pressing Connect again never makes a second page or code that the first page can't finish (V3). Another
    window's Start, or one when the waiting sign-in is nearly out of time, still starts a new one."""
    provider, owner, _module, calls, *_ = account
    now = [0.0]
    owner._clock = lambda: now[0]

    first = execute(owner, command(provider))["flow"]
    again = execute(owner, command(provider))["flow"]

    assert again["flow_id"] == first["flow_id"] and again["state"] == "waiting"
    assert (again["authorization_url"], again["device_code"]) == (first["authorization_url"], first["device_code"])
    assert calls.count("start") == 1, "nothing new was asked of the provider"

    now[0] += 600 - controls.REUSE_SECONDS + 1
    newer = execute(owner, command(provider))["flow"]
    assert newer["flow_id"] != first["flow_id"] and calls.count("start") == 2


def test_the_official_routes_plan_notice_shows_until_it_is_read_once(account):
    """C1: OpenAI's programme asks for a one-time "You're using your ChatGPT plan"; Got it is an explicit action."""
    provider, owner, *_ = account
    if provider != "chatgpt_siwc":
        with pytest.raises(controls.SubscriptionError, match="invalid_command"):
            execute(owner, command(provider, "acknowledge"))
        return
    flow = execute(owner, command(provider))["flow"]
    _wait_listener(account)
    finish(account, flow)
    official = lambda: controls.read_accounts().accounts[controls.PROVIDERS.index(provider)]  # noqa: E731
    assert official().notice == "plan_notice"

    result = execute(owner, command(provider, "acknowledge"))

    assert result["status"] == "completed"
    assert official().notice is None and official().saved_state == "saved"
