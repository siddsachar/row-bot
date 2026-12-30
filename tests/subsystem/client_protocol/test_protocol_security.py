from __future__ import annotations

import json
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from row_bot.access.config import AccessConfig, DeploymentMode
from row_bot.access.request_context import RequestContextResolver, SessionIdentity
from row_bot.api.v1.routes import create_client_platform_app
from row_bot.api.v1.schemas import Command, Event
from row_bot.api.v1.security import ClientSecurity, ProtocolError
from tests.helpers.access import person_window

pytestmark = pytest.mark.subsystem


class Service:
    instance_id = "fixture-instance"
    server_epoch = "fixture-epoch"

    def __init__(self):
        self.commands = []

    def execute(self, **kwargs):
        kwargs["validate"]()
        self.commands.append(kwargs)
        return {"status": "completed", "command_id": kwargs["command"]["command_id"]}

    def list_conversations(self, *args):
        return {"items": [], "has_more": False}


def client_app(*, remote=False):
    service = Service()
    active = {"value": True}
    config = AccessConfig(deployment_mode=DeploymentMode.SERVER if remote else DeploymentMode.DESKTOP)
    def authenticate(scope, provenance):
        if remote and active["value"]:
            return SessionIdentity("fixture-device", "fixture-session")
        # On this computer the fixture is the person's own window, signed in (A0).
        return None if remote else person_window(scope, provenance)
    app = create_client_platform_app(service, access_config=config, session_authenticator=authenticate,
                                     choices=lambda: {"models": [], "capabilities": [], "catalog_stale": True})
    return TestClient(app, base_url="http://localhost", client=("127.0.0.1", 12345)), service, active


def bootstrap(client):
    response = client.post("/api/v1/handshake", json={}, headers={"Origin": "http://localhost"})
    assert response.status_code == 200, response.text
    data = response.json()
    return data, {"Origin": "http://localhost", "X-Client-Session": data["client_session_id"],
                  "X-CSRF-Token": data["csrf_token"]}


def test_authenticated_command_revalidates_and_masks_errors():
    client, service, active = client_app(remote=True)
    with client:
        data, headers = bootstrap(client)
        command = {"command_id": str(uuid4()), "client_session_id": data["client_session_id"],
                   "type": "conversation.create", "expected_revision": "0", "payload": {"title": "Fixture"}}
        headers["Idempotency-Key"] = str(uuid4())
        assert client.post("/api/v1/conversations/commands", json=command, headers=headers).status_code == 200
        active["value"] = False
        response = client.get("/api/v1/conversations", headers=headers)
        assert response.status_code == 401
        assert response.json()["code"] == "authentication_required"
        assert len(service.commands) == 1


def test_many_windows_never_lock_out_a_new_one_and_the_one_in_use_stays_signed_in():
    """Found live: after 256 sign-ins in 12 hours every new window got 429 until a restart. At the cap the least
    recently used session gives way instead; the one in use keeps working."""
    now = [100.0]
    app = create_client_platform_app(
        Service(), access_config=AccessConfig(deployment_mode=DeploymentMode.DESKTOP),
        security=ClientSecurity("fixture", clock=lambda: now[0]),
        choices=lambda: {"models": [], "capabilities": []}, session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 12345)) as client:
        _, first = bootstrap(client)
        _, in_use = bootstrap(client)
        for _ in range(254):
            now[0] += 1
            bootstrap(client)
        now[0] += 1
        assert client.get("/api/v1/conversations", headers=in_use).status_code == 200  # Used just now.
        now[0] += 1
        _, newest = bootstrap(client)  # The 257th: admitted, not refused.
        assert client.get("/api/v1/conversations", headers=newest).status_code == 200
        assert client.get("/api/v1/conversations", headers=in_use).status_code == 200
        gone = client.get("/api/v1/conversations", headers=first)  # The least recently used gave way.
        assert gone.status_code == 401 and gone.json()["code"] == "session_expired"


def test_query_revoked_during_store_wait_never_delivers_data():
    client, service, active = client_app(remote=True)
    def read(*args):
        active["value"] = False
        return {"items": [], "has_more": False, "next_cursor": None}
    service.list_conversations = read
    with client:
        _, headers = bootstrap(client)
        response = client.get("/api/v1/conversations", headers=headers)
        assert response.status_code == 401
        assert "items" not in response.json()


def test_choice_discovery_reads_metadata_without_plugin_construction_or_refresh(monkeypatch):
    from row_bot.api.v1.routes import cached_choices
    from row_bot.providers import client_status, model_catalog_cache
    from row_bot.tools import registry as tool_registry
    from row_bot.plugins import registry as plugin_registry, state
    from row_bot.mcp_client import runtime
    monkeypatch.setattr(model_catalog_cache, "read_model_catalog_cache", lambda: SimpleNamespace(is_stale=True))
    monkeypatch.setattr(client_status, "picker_choices", lambda surface, current="": [{"provider_id": "fixture",
        "selection_ref": "fixture::model", "label": "Fixture", "available": True, "unavailable_reason": None,
        "billing": None, "api_key": "PRIVATE_SENTINEL"}])
    tool = SimpleNamespace(name="fixture_tool", destructive_tool_names={"fixture_delete"},
                           as_langchain_tools=lambda: pytest.fail("Discovery constructed plugin tools"))
    monkeypatch.setattr(tool_registry, "get_all_tools", lambda: [])
    monkeypatch.setattr(plugin_registry, "get_loaded_manifests", lambda: [SimpleNamespace(id="fixture")])
    monkeypatch.setattr(plugin_registry, "get_plugin_tools", lambda _: [tool])
    monkeypatch.setattr(state, "is_plugin_enabled", lambda _: False)
    monkeypatch.setattr(runtime, "get_catalog_snapshot", lambda: {})
    monkeypatch.setattr(runtime, "discover_enabled_servers", lambda: pytest.fail("Discovery refreshed MCP"))
    result = cached_choices()
    assert result["catalog_stale"]
    assert result["capabilities"] == [{"id": "fixture_tool", "available": False,
                                       "requires_approval": True, "unavailable_reason": "unavailable"}]
    assert "PRIVATE_SENTINEL" not in json.dumps(result)


@pytest.mark.parametrize("origin", [None, "null", "http://foreign.invalid", "http://localhost:9999"])
def test_handshake_rejects_missing_or_foreign_origin(origin):
    client, _, _ = client_app()
    with client:
        response = client.post("/api/v1/handshake", json={}, headers={"Origin": origin} if origin else {})
        assert response.status_code == 403


def test_incompatible_protocol_negotiates_update_without_session():
    client, _, _ = client_app()
    with client:
        response = client.post("/api/v1/handshake", headers={"Origin": "http://localhost"}, json={"protocol_major": 2})
        assert response.status_code == 426
        assert response.json()["recovery"] == "update_client"
        assert "client_session_id" not in response.json()


def test_handshake_separates_application_and_presentation_capabilities():
    local, _, _ = client_app()
    remote, _, _ = client_app(remote=True)
    request = {
        "client_build": "row-bot-client-v2/5.0.0",
        "presentation_features": ["responsive", "pwa", "forged-native"],
    }
    with local, remote:
        local_view = local.post(
            "/api/v1/handshake",
            headers={"Origin": "http://localhost"},
            json=request,
        ).json()
        remote_view = remote.post(
            "/api/v1/handshake",
            headers={"Origin": "http://localhost"},
            json=request,
        ).json()
    assert local_view["client_compatibility"] == remote_view["client_compatibility"] == "current"
    assert local_view["presentation_capabilities"] == remote_view["presentation_capabilities"] == [
        "pwa",
        "responsive",
    ]
    assert "native:bridge" in local_view["application_capabilities"]
    assert "native:bridge" not in remote_view["application_capabilities"]
    assert local_view["native_adapter"]["available"] is True
    assert remote_view["native_adapter"]["available"] is False


def test_handshake_tells_a_device_the_server_clock_offset():
    """Saved times are the server's wall clock without an offset; a remote device in another
    timezone reads them with this (B341)."""
    from datetime import datetime

    remote, _, _ = client_app(remote=True)
    with remote:
        view = remote.post(
            "/api/v1/handshake",
            headers={"Origin": "http://localhost"},
            json={"client_build": "row-bot-client-v2/5.0.0", "presentation_features": []},
        ).json()
    expected = round(datetime.now().astimezone().utcoffset().total_seconds() / 60)
    assert view["server_utc_offset_minutes"] == expected


@pytest.mark.parametrize(
    ("build", "status"),
    [("row-bot-client-v1", 426), ("row-bot-client-v3", 200), ("unknown", 200)],
)
def test_client_build_compatibility_is_bounded_and_deterministic(build, status):
    client, _, _ = client_app()
    with client:
        response = client.post(
            "/api/v1/handshake",
            headers={"Origin": "http://localhost"},
            json={"client_build": build},
        )
    assert response.status_code == status
    if status == 200:
        assert response.json()["client_compatibility"] == (
            "newer" if build == "row-bot-client-v3" else "unknown"
        )


def test_remote_command_dispatch_is_authoritatively_labeled_remote():
    client, service, _ = client_app(remote=True)
    with client:
        data, headers = bootstrap(client)
        command = {
            "command_id": str(uuid4()),
            "client_session_id": data["client_session_id"],
            "type": "conversation.create",
            "expected_revision": "0",
            "payload": {"title": "Remote fixture"},
        }
        response = client.post(
            "/api/v1/conversations/commands",
            json=command,
            headers={**headers, "Idempotency-Key": command["command_id"]},
        )
    assert response.status_code == 200
    assert service.commands[-1]["runtime_surface"] == "remote_client"


def test_native_attestation_is_one_shot_document_bound_and_policy_revocable():
    client, _, _ = client_app()
    with client:
        handshake, _ = bootstrap(client)
        adapter = handshake["native_adapter"]
        request = {
            "attestation": adapter["attestation"],
            "instance_id": adapter["instance_id"],
            "window_id": "window-a",
            "window_epoch": 1,
        }
        exchange = client.post(
            "/api/v1/native/attest",
            json=request,
            headers={"Origin": "http://localhost"},
        )
        assert exchange.status_code == 200
        authority = exchange.json()
        proof = {
            **authority,
            "instance_id": adapter["instance_id"],
            "window_id": "window-a",
            "window_epoch": 1,
        }
        assert client.post(
            "/api/v1/native/authorize",
            json=proof,
            headers={"Origin": "http://localhost"},
        ).status_code == 200
        assert client.post(
            "/api/v1/native/attest",
            json=request,
            headers={"Origin": "http://localhost"},
        ).status_code == 403
        assert client.post(
            "/api/v1/native/authorize",
            json={**proof, "window_id": "window-b"},
            headers={"Origin": "http://localhost"},
        ).status_code == 403


def _native_proof(client):
    handshake, headers = bootstrap(client)
    adapter = handshake["native_adapter"]
    exchange = client.post(
        "/api/v1/native/attest",
        json={
            "attestation": adapter["attestation"],
            "instance_id": adapter["instance_id"],
            "window_id": "window-a",
            "window_epoch": 1,
        },
        headers={"Origin": "http://localhost"},
    )
    assert exchange.status_code == 200
    return {
        **exchange.json(),
        "instance_id": adapter["instance_id"],
        "window_id": "window-a",
        "window_epoch": 1,
    }, headers


def test_native_folder_reference_is_exact_opaque_and_one_shot(tmp_path):
    client, service, _ = client_app()
    with client:
        proof, headers = _native_proof(client)
        selected = client.post(
            "/api/v1/native/selections/complete",
            headers={"Origin": "http://localhost"},
            json={
                **proof,
                "selection_kind": "folder",
                "intent_id": str(uuid4()),
                "intent": "resource_setup",
                "conversation_id": None,
                "destination": "workspace:existing_folder",
                "path": str(tmp_path),
            },
        )
        assert selected.status_code == 200
        assert str(tmp_path) not in selected.text
        grant = selected.json()["reference"]
        command = {
            "command_id": str(uuid4()),
            "client_session_id": headers["X-Client-Session"],
            "type": "resource.setup",
            "expected_revision": "0",
            "payload": {
                "kind": "workspace",
                "intent": "create",
                "folder_grant": grant,
            },
        }
        response = client.post(
            "/api/v1/resources/commands",
            headers={**headers, "Idempotency-Key": command["command_id"]},
            json=command,
        )
        assert response.status_code == 200
        assert service.commands[-1]["authorized_folder"].path == tmp_path
        command["command_id"] = str(uuid4())
        replay = client.post(
            "/api/v1/resources/commands",
            headers={**headers, "Idempotency-Key": command["command_id"]},
            json=command,
        )
        assert replay.status_code == 409


def test_native_window_revoke_invalidates_selection_before_dispatch(tmp_path):
    client, service, _ = client_app()
    with client:
        proof, headers = _native_proof(client)
        selected = client.post(
            "/api/v1/native/selections/complete",
            headers={"Origin": "http://localhost"},
            json={
                **proof,
                "selection_kind": "folder",
                "intent_id": str(uuid4()),
                "intent": "resource_setup",
                "conversation_id": None,
                "destination": "workspace:existing_folder",
                "path": str(tmp_path),
            },
        )
        assert selected.status_code == 200
        assert client.post(
            "/api/v1/native/revoke",
            headers={"Origin": "http://localhost"},
            json=proof,
        ).json() == {"revoked": True}
        command = {
            "command_id": str(uuid4()),
            "client_session_id": headers["X-Client-Session"],
            "type": "resource.setup",
            "expected_revision": "0",
            "payload": {
                "kind": "workspace",
                "intent": "create",
                "folder_grant": selected.json()["reference"],
            },
        }
        response = client.post(
            "/api/v1/resources/commands",
            headers={**headers, "Idempotency-Key": command["command_id"]},
            json=command,
        )
        assert response.status_code == 409
        assert service.commands == []


def test_native_bootstrap_is_local_exact_origin_only():
    local, _, _ = client_app()
    remote, _, _ = client_app(remote=True)
    with local, remote:
        assert local.get(
            "/api/v1/native/bootstrap",
            headers={"Origin": "http://localhost"},
        ).json() == {"instance_id": "fixture-instance"}
        assert remote.get(
            "/api/v1/native/bootstrap",
            headers={"Origin": "http://localhost"},
        ).status_code == 403


def test_native_terminal_lease_is_session_bound_revocable_and_bounded(monkeypatch):
    from row_bot.terminal_bridge import TerminalBridge

    class TerminalClient:
        def __init__(self, authority, authorize):
            self.authority = authority
            self.authorize = authorize
            self.inputs = []
            self.sizes = []
            self.closed = False

        def require(self):
            if not self.authorize(self.authority):
                raise RuntimeError("capability_revoked")

        def read(self, cursor=0, _max_bytes=65536):
            self.require()
            return {
                "cursor": cursor + 1,
                "latest": cursor + 1,
                "truncated": False,
                "frames": [{"sequence": cursor + 1, "data": "fixture output"}],
                "status": "running",
            }

        def input(self, data):
            self.require()
            self.inputs.append(data)

        def resize(self, cols, rows):
            self.require()
            self.sizes.append((cols, rows))

        def disconnect(self):
            self.closed = True

    class Bridge:
        is_running = True

        def __init__(self):
            self.clients = []

        def open_native_client(
            self, authority, *, authorize, local_owner, direct_loopback
        ):
            assert local_owner and direct_loopback and authorize(authority)
            client = TerminalClient(authority, authorize)
            self.clients.append(client)
            return client

    bridge = Bridge()
    monkeypatch.setattr(
        TerminalBridge, "get_instance", classmethod(lambda _cls: bridge)
    )
    client, _, _ = client_app()
    with client:
        proof, headers = _native_proof(client)
        opened = client.post(
            "/api/v1/native/terminal/open",
            headers={"Origin": "http://localhost"},
            json={**proof, "conversation_id": None},
        )
        assert opened.status_code == 200
        terminal = opened.json()["terminal_id"]
        output = client.get(
            f"/api/v1/native/terminals/{terminal}?cursor=0&max_bytes=4096",
            headers=headers,
        )
        assert output.json()["frames"] == [
            {"sequence": 1, "data": "fixture output"}
        ]
        assert client.post(
            f"/api/v1/native/terminals/{terminal}/input",
            headers=headers,
            json={"data": "echo fixture\r"},
        ).status_code == 200
        assert client.post(
            f"/api/v1/native/terminals/{terminal}/resize",
            headers=headers,
            json={"cols": 120, "rows": 30},
        ).status_code == 200
        assert bridge.clients[0].inputs == ["echo fixture\r"]
        assert bridge.clients[0].sizes == [(120, 30)]
        assert client.post(
            "/api/v1/native/revoke",
            headers={"Origin": "http://localhost"},
            json=proof,
        ).status_code == 200
        assert client.get(
            f"/api/v1/native/terminals/{terminal}", headers=headers
        ).status_code == 403


def test_typing_in_the_terminal_is_not_rate_limited_and_keeps_the_stop_reserve(monkeypatch):
    """Keystrokes and the reads that echo them have their own budget (B248).

    A person typing at ten keys a second, with the client reading output
    after each key, is never refused, and Stop keeps its reserve.
    """
    from row_bot.terminal_bridge import TerminalBridge

    typed = []

    class TerminalClient:
        def __init__(self, authority):
            self.authority = authority

        def read(self, cursor=0, _max_bytes=65536):
            return {"cursor": cursor, "latest": cursor, "truncated": False,
                    "frames": [], "status": "running"}

        def input(self, data):
            typed.append(data)

        def disconnect(self):
            pass

    class Bridge:
        is_running = True

        def open_native_client(self, authority, *, authorize, local_owner, direct_loopback):
            assert local_owner and direct_loopback and authorize(authority)
            return TerminalClient(authority)

    monkeypatch.setattr(TerminalBridge, "get_instance", classmethod(lambda _cls: Bridge()))
    now = [10.0]
    service = Service()
    service.receipt = lambda *_: (_ for _ in ()).throw(ProtocolError("not_found", 404))
    app = create_client_platform_app(
        service, access_config=AccessConfig(deployment_mode=DeploymentMode.DESKTOP),
        security=ClientSecurity("fixture", clock=lambda: now[0]),
        choices=lambda: {"models": [], "capabilities": []}, session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 12345)) as client:
        proof, headers = _native_proof(client)
        terminal = client.post("/api/v1/native/terminal/open", headers={"Origin": "http://localhost"},
                               json={**proof, "conversation_id": None}).json()["terminal_id"]
        for key in "dir\r" * 30:
            now[0] += 0.1
            response = client.post(f"/api/v1/native/terminals/{terminal}/input",
                                   headers=headers, json={"data": key})
            assert response.status_code == 200, response.text
            for _ in range(4):
                response = client.get(f"/api/v1/native/terminals/{terminal}?cursor=0", headers=headers)
                assert response.status_code == 200, response.text
        assert "".join(typed) == "dir\r" * 30
        identity = str(uuid4())
        response = client.post(
            "/api/v1/conversations/chat-1/commands", headers={**headers, "Idempotency-Key": identity},
            json={"command_id": identity, "client_session_id": headers["X-Client-Session"],
                  "type": "conversation.stop", "expected_revision": "0", "payload": {}})
        assert response.status_code == 200, response.text
        assert len(service.commands) == 1


def _record_external_terminal(monkeypatch, outcome=None):
    from row_bot.application import external_terminal

    opened = []

    def open_external_terminal(conversation_id, *, validate):
        validate()
        opened.append(conversation_id)
        if outcome is not None:
            raise outcome

    monkeypatch.setattr(external_terminal, "open_external_terminal", open_external_terminal)
    return opened


def test_native_external_terminal_needs_the_documents_live_grant(monkeypatch):
    opened = _record_external_terminal(monkeypatch)
    client, _, _ = client_app()
    with client:
        proof, headers = _native_proof(client)
        route = "/api/v1/native/terminal/external"
        local = {"Origin": "http://localhost"}
        assert client.post(route, headers=local, json={**proof, "conversation_id": "conversation-1"}).json() == {
            "ok": True}
        assert client.post(route, headers=local, json={**proof, "conversation_id": None}).status_code == 200
        assert opened == ["conversation-1", None]
        # A page's session is not the document's grant, and paths are refused.
        assert client.post(route, headers=headers, json={"conversation_id": None}).status_code == 422
        assert client.post(route, headers=local, json={**proof, "conversation_id": "../x"}).status_code == 422
        assert client.post(route, headers=local, json={**proof, "path": "C:\\Users"}).status_code == 422
        assert client.post(route, headers=local, json={**proof, "window_id": "window-b"}).status_code == 403
        assert client.post(route, headers={"Origin": "http://foreign.invalid"},
                           json={**proof, "conversation_id": None}).status_code == 403
        assert client.post("/api/v1/native/revoke", headers=local, json=proof).status_code == 200
        revoked = client.post(route, headers=local, json={**proof, "conversation_id": None})
        assert revoked.status_code == 403 and revoked.json()["code"] == "action_denied"
    assert opened == ["conversation-1", None]


def test_native_external_terminal_is_local_owner_only(monkeypatch):
    opened = _record_external_terminal(monkeypatch)
    client, _, _ = client_app(remote=True)
    with client:
        response = client.post("/api/v1/native/terminal/external", headers={"Origin": "http://localhost"}, json={
            "session_id": str(uuid4()), "policy_revision": "a" * 64, "authority_grant": "g" * 43,
            "instance_id": "fixture-instance", "window_id": "window-a", "window_epoch": 1,
            "conversation_id": None})
    assert response.status_code == 403
    assert opened == []


def test_native_external_terminal_reports_why_it_could_not_open(monkeypatch):
    from row_bot.application.client_platform import ClientPlatformError

    opened = _record_external_terminal(monkeypatch, ClientPlatformError("capability_unavailable"))
    client, _, _ = client_app()
    with client:
        proof, _ = _native_proof(client)
        response = client.post("/api/v1/native/terminal/external", headers={"Origin": "http://localhost"},
                               json={**proof, "conversation_id": None})
    assert response.status_code == 403
    assert response.json()["code"] == "capability_unavailable"
    assert opened == [None]


def test_no_csrf_no_command_and_no_validation_input_leak():
    client, service, _ = client_app()
    with client:
        data, headers = bootstrap(client)
        response = client.get("/api/v1/conversations", headers={"X-Client-Session": data["client_session_id"]})
        assert response.status_code == 403
        command = {"command_id": str(uuid4()), "client_session_id": data["client_session_id"],
                   "type": "conversation.create", "expected_revision": "0",
                   "payload": {"title": "fixture", "secret": "SECRET_SENTINEL"}}
        response = client.post("/api/v1/conversations/commands", json=command, headers=headers)
        assert response.status_code == 422
        assert "SECRET_SENTINEL" not in response.text
        assert not service.commands


def test_json_bound_before_decode():
    client, service, _ = client_app()
    with client:
        _, headers = bootstrap(client)
        response = client.post("/api/v1/conversations/commands", content=b"x" * (256 * 1024 + 1),
                               headers={**headers, "Content-Type": "application/json"})
        assert response.status_code == 413
        assert not service.commands


def context(*, remote=False, session_id="fixture-session"):
    scope = {"type": "http", "scheme": "http", "client": ("127.0.0.1", 1234),
             "headers": [(b"host", b"localhost")]}
    config = AccessConfig(deployment_mode=DeploymentMode.SERVER if remote else DeploymentMode.DESKTOP)
    return RequestContextResolver(config).resolve(scope, session=SessionIdentity("device", session_id) if remote else None)


def test_group_resume_cannot_choose_other_group_or_session():
    security = ClientSecurity("fixture")
    a = security.handshake(context())
    b = security.handshake(context())
    remote = security.handshake(context(remote=True))
    assert a.group_id == b.group_id
    assert remote.group_id != a.group_id
    with pytest.raises(ProtocolError):
        security.handshake(context(remote=True), group_id=a.group_id)
    with pytest.raises(ProtocolError):
        security.handshake(context(remote=True), session_id=a.id, group_id=a.group_id)
    assert security.handshake(context(remote=True), session_id=remote.id).id == remote.id


def test_cursors_ack_and_stream_ownership_are_independent():
    security = ClientSecurity("fixture")
    a, b = security.handshake(context()), security.handshake(context())
    sa, sb = security.subscribe(a, "conversation", "epoch"), security.subscribe(b, "conversation", "epoch")
    ca, cb = security.cursor(sa, "3"), security.cursor(sb, "3")
    security.acknowledge(sa, ca)
    assert sa.acknowledged == 3 and sb.acknowledged == 0
    with pytest.raises(ProtocolError):
        security.decode_cursor(sb, ca)
    with pytest.raises(ProtocolError):
        security.subscription(b, sa.id)
    assert security.decode_cursor(sb, cb) == "3"
    security.enter_stream(sa)
    with pytest.raises(ProtocolError):
        security.enter_stream(sa)
    security.leave_stream(sa)
    security.enter_stream(sa)


def test_approval_nonce_binds_session_revision_effect_and_deadline():
    now = [10.0]
    security = ClientSecurity("fixture", clock=lambda: now[0])
    a, b = security.handshake(context()), security.handshake(context())
    nonce = security.approval_nonce(a, "approval", "2", "effect", ttl=10)
    with pytest.raises(ProtocolError):
        security.consume_nonce(b, "approval", "2", "effect", nonce, "command")
    with pytest.raises(ProtocolError):
        security.consume_nonce(a, "approval", "2", "changed-effect", nonce, "command")
    security.consume_nonce(a, "approval", "2", "effect", nonce, "command")
    security.consume_nonce(a, "approval", "2", "effect", nonce, "command")
    with pytest.raises(ProtocolError):
        security.consume_nonce(a, "approval", "2", "effect", nonce, "opposite-command")
    now[0] = 21
    with pytest.raises(ProtocolError):
        security.consume_nonce(a, "approval", "2", "effect", nonce, "command")


def test_mutation_saturation_preserves_stop_reserve():
    security = ClientSecurity("fixture", clock=lambda: 10)
    current = security.handshake(context())
    for _ in range(10):
        security.rate(current, "mutation")
    with pytest.raises(ProtocolError):
        security.rate(current, "mutation")
    security.rate(current, "control")


@pytest.mark.parametrize("lane,capacity", [("view", 60), ("observation", 120), ("acknowledgement", 30),
                                           ("terminal", 240)])
def test_navigation_lanes_are_bounded_and_preserve_command_reserves(lane, capacity):
    security = ClientSecurity("fixture", clock=lambda: 10)
    current = security.handshake(context())
    for _ in range(capacity):
        security.rate(current, lane)
    with pytest.raises(ProtocolError, match="rate_limited"):
        security.rate(current, lane)
    security.rate(current, "control")
    security.rate(current, "mutation")


def test_forty_observer_switches_keep_stop_available_through_public_routes():
    now = [10.0]
    security = ClientSecurity("fixture", clock=lambda: now[0])
    service = Service()
    service.snapshot = lambda conversation: {"conversation_id": conversation, "server_epoch": service.server_epoch,
        "projection_revision": "0", "cursor": "0", "checkpoint_revision": "", "rows": [], "generation": None}
    service.events_since = lambda *_: {"server_epoch": service.server_epoch, "snapshot_required": False, "events": []}
    def missing(*_):
        raise ProtocolError("not_found", 404)
    service.receipt = missing
    app = create_client_platform_app(service, security=security, choices=lambda: {"models": [], "capabilities": []}, session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        data, headers = bootstrap(client)
        for index in range(40):
            now[0] += 0.3
            response = client.post(f"/api/v1/conversations/chat-{index % 2}/subscriptions", headers=headers)
            assert response.status_code == 200, response.text
            sub = response.json()
            assert client.get("/api/v1/events/poll", params={"subscription_id": sub["subscription_id"],
                "cursor": sub["cursor"]}, headers=headers).status_code == 200
            assert client.put(f"/api/v1/subscriptions/{sub['subscription_id']}/ack", json={"cursor": sub["cursor"]},
                headers=headers).status_code == 200
            assert client.delete(f"/api/v1/subscriptions/{sub['subscription_id']}", headers=headers).status_code == 200
        identity = str(uuid4())
        response = client.post("/api/v1/conversations/chat-1/commands", headers={**headers, "Idempotency-Key": identity},
            json={"command_id": identity, "client_session_id": data["client_session_id"], "type": "conversation.stop",
                  "expected_revision": "0", "payload": {}})
        assert response.status_code == 200, response.text
        assert len(service.commands) == 1
        assert not security._subscriptions


def test_idle_event_stream_flushes_acceptance_before_replay_or_heartbeat():
    security = ClientSecurity("fixture", clock=lambda: 10.0)
    service = Service()
    service.snapshot = lambda conversation: {"conversation_id": conversation, "server_epoch": service.server_epoch,
        "projection_revision": "0", "cursor": "0", "checkpoint_revision": "", "rows": [], "generation": None}
    service.events_since = lambda *_: {"server_epoch": service.server_epoch, "snapshot_required": False, "events": []}
    app = create_client_platform_app(service, security=security, choices=lambda: {"models": [], "capabilities": []}, session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        _, headers = bootstrap(client)
        response = client.post("/api/v1/conversations/idle/subscriptions", headers=headers)
        assert response.status_code == 200
        sub = response.json()

        async def read_first_frame():
            from urllib.parse import urlencode
            disconnected = asyncio.Event()
            sent = []

            async def receive():
                await disconnected.wait()
                return {"type": "http.disconnect"}

            async def send(message):
                sent.append(message)
                if message["type"] == "http.response.body" and message.get("body"):
                    disconnected.set()

            scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
                "http_version": "1.1", "method": "GET", "scheme": "http", "path": "/api/v1/events",
                "raw_path": b"/api/v1/events", "root_path": "",
                "query_string": urlencode({"subscription_id": sub["subscription_id"], "cursor": sub["cursor"]}).encode(),
                "headers": [(b"host", b"localhost"), *((key.lower().encode(), value.encode()) for key, value in headers.items())],
                "client": ("127.0.0.1", 1234), "server": ("localhost", 80)}
            await asyncio.wait_for(app(scope, receive, send), timeout=2)
            assert sent[0]["status"] == 200
            assert next(item["body"] for item in sent if item["type"] == "http.response.body") == b": connected\n\n"

        asyncio.run(read_first_frame())
        assert not security._subscriptions[sub["subscription_id"]].streaming


def test_approval_response_uses_control_reserve_after_mutation_saturation():
    service = Service()
    service.get_approval = lambda _, **_more: {"id": "fixture-approval", "status": "pending", "revision": "0",
                                     "expires_at": None, "policy_revision": "1", "action_digest": "fixture-digest"}
    def missing(*args):
        raise ProtocolError("not_found", 404)
    service.receipt = missing
    security = ClientSecurity("fixture-instance", clock=lambda: 10)
    app = create_client_platform_app(service, security=security, choices=lambda: {"models": [], "capabilities": []}, session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        handshake, headers = bootstrap(client)
        nonce = client.get("/api/v1/approvals/fixture-approval", headers=headers).json()["nonce"]
        current = security._sessions[handshake["client_session_id"]]
        for _ in range(10):
            security.rate(current, "mutation")
        body = {"command_id": str(uuid4()), "client_session_id": current.id, "type": "approval.resolve",
                "expected_revision": "0", "payload": {"decision": "approve", "nonce": nonce}}
        response = client.post("/api/v1/approvals/fixture-approval/commands", json=body,
                               headers={**headers, "Idempotency-Key": str(uuid4())})
        assert response.status_code == 200, response.text
        assert len(service.commands) == 1


def test_the_card_reads_its_approval_after_background_reads_use_up_their_budget():
    """A reply sets off many reads at once; the new card still loads what it asks."""
    service = Service()
    service.get_approval = lambda _, **_more: {"id": "fixture-approval", "status": "pending", "revision": "0",
                                     "expires_at": None, "policy_revision": "1", "action_digest": "fixture-digest"}
    security = ClientSecurity("fixture-instance", clock=lambda: 10)
    app = create_client_platform_app(service, security=security, choices=lambda: {"models": [], "capabilities": []}, session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        handshake, headers = bootstrap(client)
        current = security._sessions[handshake["client_session_id"]]
        with pytest.raises(ProtocolError, match="rate_limited"):
            for _ in range(31):
                security.rate(current, "query")
        response = client.get("/api/v1/approvals/fixture-approval", headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["nonce"]


def test_a_sent_files_card_reads_after_background_reads_use_up_their_budget():
    """The card the person is looking at is a view, not a background read (5.3.1)."""
    service = Service()
    security = ClientSecurity("fixture-instance", clock=lambda: 10)
    app = create_client_platform_app(service, security=security, choices=lambda: {"models": [], "capabilities": []}, session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234)) as client:
        handshake, headers = bootstrap(client)
        current = security._sessions[handshake["client_session_id"]]
        with pytest.raises(ProtocolError, match="rate_limited"):
            for _ in range(31):
                security.rate(current, "query")
        response = client.get("/api/v1/deliveries/fixture-delivery", headers=headers)
        assert response.status_code != 429, response.text


def test_nonce_current_policy_fingerprint_revokes_same_action_without_leaking_policy():
    private_policy = {"enabled": True, "registration": 1, "private_key": "PRIVATE_SENTINEL"}
    security = ClientSecurity("fixture", policy=lambda: private_policy)
    current = security.handshake(context())
    revision = security.policy_revision
    assert revision.isdecimal() and len(revision) <= 20 and "PRIVATE_SENTINEL" not in revision
    nonce = security.approval_nonce(current, "approval", "0", "same-action")
    private_policy["enabled"] = False
    assert security.policy_revision != revision
    with pytest.raises(ProtocolError, match="approval_expired"):
        security.consume_nonce(current, "approval", "0", "same-action", nonce, "command")
    private_policy["enabled"] = True
    private_policy["registration"] = 2
    with pytest.raises(ProtocolError, match="approval_expired"):
        security.consume_nonce(current, "approval", "0", "same-action", nonce, "command")
    fresh = security.approval_nonce(current, "approval", "0", "same-action")
    security.consume_nonce(current, "approval", "0", "same-action", fresh, "command")


def test_policy_snapshot_observes_real_owner_enablement_and_registration_epochs(monkeypatch):
    from row_bot.api.v1.security import current_policy_snapshot
    from row_bot.tools import registry as tool_registry
    from row_bot.plugins import registry as plugin_registry
    from row_bot.mcp_client import runtime
    from row_bot import tool_configuration
    monkeypatch.setattr(tool_registry, "_tools", {'fixture': SimpleNamespace(name="fixture", destructive_tool_names={"delete"})})
    monkeypatch.setattr(tool_registry, "_active_config_path", tool_configuration.configuration_path())
    monkeypatch.setattr(tool_registry, "_enabled", {'fixture': True})
    monkeypatch.setattr(tool_registry, "_global_config", {"fixture_policy": True})
    monkeypatch.setattr(plugin_registry, "get_loaded_manifests", lambda: [])
    monkeypatch.setattr(runtime, "_get_effective_config", lambda: {"enabled": True, "servers": {}})
    monkeypatch.setattr(runtime, "_servers", {"fixture": object()})
    monkeypatch.setattr(runtime, "_catalog", {})
    security = ClientSecurity("fixture", policy=current_policy_snapshot)
    before = security.policy_revision
    tool_registry._enabled['fixture'] = False
    after = security.policy_revision
    assert before != after
    runtime._servers["fixture"] = object()
    assert security.policy_revision != after
    after = security.policy_revision
    tool_registry._global_config["fixture_policy"] = False
    assert security.policy_revision != after


def test_the_policy_for_reading_documents_leaves_out_the_memory_switch_and_nothing_else(tmp_path, monkeypatch):
    from row_bot import tool_configuration
    from row_bot.api.v1.security import current_policy_snapshot
    from row_bot.tools import registry as tool_registry
    from row_bot.application.settings_commands import _write_tool_setting
    import row_bot.tools.calculator_tool  # noqa: F401 - registers it
    import row_bot.tools.filesystem_tool  # noqa: F401 - registers it
    import row_bot.tools.memory_tool  # noqa: F401 - registers the switch
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "policy"))
    tool_registry.reload_saved_config()
    # Its other options are filled in from their defaults in memory only, until the settings are next loaded.
    tool_registry.set_tool_config("filesystem", "workspace_root", str(tmp_path))
    security = ClientSecurity("fixture", policy=current_policy_snapshot)

    def changed_by(change):
        before = security.policy_revision, security.policy_but_memory
        change()
        return security.policy_revision != before[0], security.policy_but_memory != before[1]

    for on in (False, True, False):  # In Settings, which loads the tool settings again, then in a chat.
        assert changed_by(lambda on=on: _write_tool_setting(
            tmp_path / "policy", "knowledge", "memory_enabled", on)) == (True, False)
    for on in (True, False):
        assert changed_by(lambda on=on: tool_registry.set_enabled("memory", on)) == (True, False)
    assert changed_by(lambda: tool_registry.set_enabled("calculator", False)) == (True, True)
    assert changed_by(lambda: tool_registry.set_tool_config("calculator", "fixture_policy", True)) == (True, True)
    assert changed_by(lambda: tool_configuration.configuration_path().write_text("{", encoding="utf-8")) == (True, True)


def test_cookie_scheme_and_instance_are_not_interchangeable():
    from row_bot.access.cookies import AccessCookieManager
    first, second = AccessCookieManager("fixture-a"), AccessCookieManager("fixture-b")
    insecure = f"{first.names.http}=insecure"
    assert first.extract(insecure, context="https") == ""
    assert second.extract(insecure, context="http") == ""
    both = insecure + f"; {first.names.https}=secure"
    assert first.extract(both, context="https") == "secure"


def test_command_and_event_schema_are_closed_tagged_unions():
    for cls in (Command, Event):
        schema = cls.model_json_schema()
        assert schema["discriminator"]["propertyName"] == "type"
        assert schema["oneOf"]
        for branch in schema["oneOf"]:
            variant = schema["$defs"][branch["$ref"].split("/")[-1]]
            assert variant["additionalProperties"] is False
            payload = variant["properties"]["payload"]
            assert "$ref" in payload
