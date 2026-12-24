"""Forget by source over the client API (5.6 F2): reviewed with a count first, run only with that review's
approval, and undone from the kept copy."""
# ruff: noqa: F401, F811 -- imported pytest fixtures are requested by name.
from __future__ import annotations

from uuid import uuid4

import pytest

from tests.subsystem.client_protocol.test_protocol_application import _client, service
from tests.subsystem.client_protocol.test_protocol_security import bootstrap
from tests.subsystem.knowledge_graph.test_knowledge_projection_recovery import projection_stack

pytestmark = pytest.mark.subsystem
BASE = "/api/v1/knowledge/maintenance"
SOURCE = {"kind": "chat", "id": "chat-a"}


def command(headers, reviewed, review_id):
    body = {"command_id": str(uuid4()), "client_session_id": headers["X-Client-Session"],
            "type": "knowledge.forget_source", "payload": {
                "catalog_revision": reviewed["catalog_revision"], "targets": [], "source": SOURCE,
                "action_digest": reviewed["action_digest"], "review_id": review_id}}
    return body, headers | {"Idempotency-Key": body["command_id"]}


def test_a_chat_is_forgotten_only_with_its_review_and_undo_puts_it_back(service, projection_stack):
    kg = projection_stack[0]
    ours = kg.save_entity("fact", "Trip fact", "Learned in chat A.", source="extraction",
                          properties={"source_thread_id": "chat-a"})
    other = kg.save_entity("fact", "Other fact", "Learned in chat B.", source="extraction",
                           properties={"source_thread_id": "chat-b"})
    before = kg.get_entity(ours["id"])
    with _client(service) as client:
        _, headers = bootstrap(client)
        reviewed = client.post(f"{BASE}/review", headers=headers, json={
            "action": "knowledge.forget_source", "catalog_revision": "0" * 64, "targets": [], "source": SOURCE})
        assert reviewed.status_code == 200, reviewed.text
        reviewed = reviewed.json()
        assert reviewed["entity_count"] == 1 and reviewed["subjects"] == ["Trip fact"]

        forged, forged_headers = command(headers, reviewed, "forged")
        assert client.post(f"{BASE}/commands", headers=forged_headers, json=forged).status_code == 409
        assert kg.get_entity(ours["id"]) is not None

        body, run_headers = command(headers, reviewed, reviewed["review_id"])
        receipt = client.post(f"{BASE}/commands", headers=run_headers, json=body)
        assert receipt.status_code == 200, receipt.text
        assert receipt.json()["deleted"] == [ours["id"]] and receipt.json()["undo_until"]
        assert kg.get_entity(ours["id"]) is None and kg.get_entity(other["id"]) is not None
        # The receipt reads back the same, and the command never runs twice.
        assert client.get(f"{BASE}/commands/{body['command_id']}", headers=headers).json()["deleted"] == [ours["id"]]

        assert client.post(f"{BASE}/commands/{body['command_id']}/undo").status_code in {401, 403}
        undone = client.post(f"{BASE}/commands/{body['command_id']}/undo", headers=headers)
        assert undone.status_code == 200, undone.text
        assert undone.json() == {"command_id": body["command_id"], "status": "restored", "restored_count": 1}
        assert kg.get_entity(ours["id"]) == before

        unknown = client.post(f"{BASE}/commands/{uuid4()}/undo", headers=headers)
        assert unknown.status_code == 410 and unknown.json()["code"] == "knowledge_undo_expired"
