"""Real Buddy preferences and approved Hatch bind the authenticated conversation."""
# ruff: noqa: F811 -- isolated shared fixtures.
from uuid import uuid4

import pytest

from row_bot.application import buddy_commands
from row_bot.buddy import config, client_service
from row_bot.runtime import admissions
from tests.subsystem.buddy.test_client_buddy_commands import env  # noqa: F401
from tests.subsystem.buddy.test_client_buddy_policy import env as policy_env  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap
from tests.helpers.access import person_window

pytestmark = pytest.mark.subsystem
BASE = "/api/v1/conversations/buddy-conversation/buddy"


def test_global_buddy_projection_is_passive_idle_shell_state(service, env):
    with _client(service) as client:
        unauthenticated = client.get("/api/v1/buddy")
        _, headers = bootstrap(client)
        snapshot = client.get("/api/v1/buddy", headers=headers)
        packs = client.get("/api/v1/buddy/packs", headers=headers)

        assert unauthenticated.status_code == 401
        assert snapshot.status_code == 200, snapshot.text
        assert snapshot.json()["conversation_id"] is None
        assert snapshot.json()["activity"] == "idle"
        assert packs.status_code == 200, packs.text
        pack = next(item for item in packs.json()["packs"] if item["available"] and item["assets"])
        asset = pack["assets"][0]
        media = client.get(
            f"/api/v1/buddy/packs/{pack['id']}/media/{asset['id']}",
            headers=headers,
            params={"revision": pack["revision"]},
        )
        assert media.status_code == 200, media.text
        assert media.content
        assert media.headers["content-type"].startswith(asset["content_type"])
        # A built-in's expression atlas is WebP, declared and served as such.
        glyph = next(item for item in packs.json()["packs"] if item["id"] == "glyph")
        assert {"id": "patches", "content_type": "image/webp"} in glyph["assets"]
        atlas = client.get("/api/v1/buddy/packs/glyph/media/patches", headers=headers,
                           params={"revision": glyph["revision"]})
        assert atlas.status_code == 200, atlas.text
        assert atlas.headers["content-type"] == "image/webp" and atlas.content[8:12] == b"WEBP"
        assert not config._BUDDY_CONFIG_PATH.exists()


def test_passive_buddy_reads_keep_general_query_reserve_available(service, env):
    from fastapi.testclient import TestClient

    from row_bot.api.v1.routes import create_client_platform_app
    from row_bot.api.v1.security import ClientSecurity

    # A frozen clock: the query lane (30 requests, then 2 a second) never refills
    # mid-test, however slowly a loaded machine answers.
    security = ClientSecurity(service.instance_id, clock=lambda: 1_000.0)
    app = create_client_platform_app(service, choices=lambda: {"models": [], "capabilities": []}, security=security, session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 12345)) as client:
        _, headers = bootstrap(client)
        query_statuses = [
            client.get("/api/v1/conversations", headers=headers).status_code
            for _ in range(31)
        ]
        assert 200 in query_statuses
        assert 429 in query_statuses
        assert client.get("/api/v1/buddy", headers=headers).status_code == 200
        assert client.get("/api/v1/buddy/packs", headers=headers).status_code == 200


def prepare(service, monkeypatch, mode="ask"):
    monkeypatch.setattr(service, "_metadata", lambda _: {"approval_mode": mode, "agent_profile_id": ""})


def send(client, headers, revision="missing", changes=None):
    command = {"command_id": str(uuid4()), "client_session_id": headers["X-Client-Session"],
               "expected_revision": "0", "type": "buddy.update", "payload": {
                   "config_revision": revision, "changes": {"visible": False} if changes is None else changes}}
    return command, client.post(BASE + "/commands", headers=headers | {"Idempotency-Key": command["command_id"]}, json=command)


def test_buddy_preferences_real_publication_receipt_and_conversation_owner(service, env, monkeypatch):
    prepare(service, monkeypatch)
    with _client(service) as client:
        _, headers = bootstrap(client)
        read = client.get(BASE, headers=headers)
        assert read.status_code == 200 and read.json()["placement"] == "docked", read.text
        assert not config._BUDDY_CONFIG_PATH.exists()
        command, result = send(client, headers)
        assert result.status_code == 200 and result.json()["status"] == "completed", result.text
        assert not config.read_buddy_config_revision()[0]["visible"]
        saved = config._BUDDY_CONFIG_PATH.read_bytes()
        receipt = client.get(BASE + "/commands/" + command["command_id"], headers=headers)
        assert receipt.status_code == 200 and "_buddy" not in receipt.text, receipt.text
        assert config._BUDDY_CONFIG_PATH.read_bytes() == saved
        assert client.get(BASE.replace("buddy-conversation", "another-conversation") + "/commands/" + command["command_id"], headers=headers).status_code == 404
        _, foreign = bootstrap(client)
        assert client.get(BASE + "/commands/" + command["command_id"], headers=foreign).status_code == 404


def test_blocked_and_invalid_preferences_have_no_file_effect(service, env, monkeypatch):
    prepare(service, monkeypatch, "block")
    with _client(service) as client:
        _, headers = bootstrap(client)
        _, result = send(client, headers)
        assert result.status_code == 409 and result.json()["code"] == "buddy_action_blocked", result.text
        for changes in ({"visible": None}, {}, {"placement": "floating"}):
            command, result = send(client, headers, changes=changes)
            assert result.status_code == 422, result.text
            assert admissions.read_command_metadata(headers["X-Client-Session"], command["command_id"]) is None
        assert not config._BUDDY_CONFIG_PATH.exists()


def test_lost_buddy_save_reply_reconciles_exact_retained_publication(service, env, monkeypatch):
    prepare(service, monkeypatch)
    original = buddy_commands._progress
    def progress(*args, **kwargs):
        if kwargs.get("complete"):
            raise OSError("synthetic lost save reply")
        return original(*args, **kwargs)
    monkeypatch.setattr(buddy_commands, "_progress", progress)
    with _client(service) as client:
        _, headers = bootstrap(client)
        command, result = send(client, headers)
        assert result.status_code != 200, result.text
        saved = config._BUDDY_CONFIG_PATH.read_bytes()
        monkeypatch.setattr(client_service, "update_buddy", lambda *_a, **_kw: pytest.fail("No repeat publication"))
        receipt = client.get(BASE + "/commands/" + command["command_id"], headers=headers)
        assert receipt.status_code == 200 and receipt.json()["status"] == "completed", receipt.text
        assert config._BUDDY_CONFIG_PATH.read_bytes() == saved


@pytest.mark.parametrize("painted", ["all", "some"])
def test_hatch_review_binds_real_policy_nonce_and_captured_auth_before_each_stage(service, env, policy_env, monkeypatch,
                                                                                  painted):
    # The hatch's own step count, never a copy of it: the receipt's schema once allowed seven, the painted
    # mouths made a full hatch nine, and every Buddy action failed its outgoing schema after one.
    from row_bot.buddy import client_hatch, living_hatch
    total = living_hatch.FULL_STEPS
    done = total if painted == "all" else 3
    from row_bot.providers.media_auth import CapturedMediaAuth
    prepare(service, monkeypatch)
    started = []
    with _client(service) as client:
        _, headers = bootstrap(client)
        request = {"action": "full", "prompt": "Synthetic companion", "config_revision": "missing"}
        reviewed = client.post(BASE + "/review", headers=headers, json=request)
        assert reviewed.status_code == 200, reviewed.text
        assert reviewed.json()["provider_calls"] == total
        command = {"command_id": str(uuid4()), "client_session_id": headers["X-Client-Session"], "expected_revision": "0",
                   "type": "buddy.hatch", "payload": {"request": request, "review_id": reviewed.json()["review_id"], "nonce": reviewed.json()["nonce"]}}
        result = client_hatch.HatchResult(1, command["command_id"], "buddy-hatch-" + command["command_id"],
            "completed" if done == total else "running", "completed" if done == total else "painting",
            "hatch-synthetic", done == total, done, total, "", True)
        monkeypatch.setattr(client_hatch, "read_result", lambda *_a, **_kw: result)
        def start(**kwargs):
            started.append(kwargs["command_id"])
            # The painting and its expressions and mouths, all on the reviewed image model.
            for media, selection in [("image", "openai/gpt-image-2")] * total:
                auth = kwargs["validate_provider"](media, selection)
                assert isinstance(auth, CapturedMediaAuth)
                assert auth.selection == selection
            kwargs["checkpoint"](client_hatch.HatchProgress(result.stage, command["command_id"], result.job_id,
                                                            result.pack_id, done, total))
        monkeypatch.setattr(client_hatch, "start_hatch", start)
        forged = {**command, "payload": {**command["payload"], "nonce": "forged"}}
        response = client.post(BASE + "/commands", headers=headers | {"Idempotency-Key": command["command_id"]}, json=forged)
        assert response.status_code == 409 and not started, response.text
        response = client.post(BASE + "/commands", headers=headers | {"Idempotency-Key": command["command_id"]}, json=command)
        assert response.status_code == 200, response.text
        assert (response.json()["hatch"]["completed_clips"], response.json()["hatch"]["total_clips"]) == (done, total)
        assert started == [command["command_id"]]
        assert all(secret not in response.text for secret in policy_env.keys.values())
