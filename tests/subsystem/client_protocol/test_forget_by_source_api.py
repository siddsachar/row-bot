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


def test_a_forget_says_which_notes_stay_and_settings_lists_and_deletes_them(service, tmp_path, monkeypatch,
                                                                            reload_for_data_dir):
    data = tmp_path / "data"
    kg, wiki, _ = reload_for_data_dir(data, "row_bot.knowledge_graph", "row_bot.wiki_vault",
                                      "row_bot.memory_evolution")
    kg._skip_reindex = True
    wiki.set_vault_path(str(tmp_path / "vault"))
    wiki.set_enabled(True)
    ada = kg.save_entity("person", "Ada", "Ada keeps the harbour records for the town.", source="extraction",
                         properties={"source_thread_id": "chat-a"})
    path = wiki.export_entity(ada)
    path.write_text(path.read_text(encoding="utf-8").replace("\n# Ada", "\nCall her first.\n\n# Ada"),
                    encoding="utf-8")
    assert wiki.sync_article(ada["id"], path) is None
    with _client(service) as client:
        _, headers = bootstrap(client)
        reviewed = client.post(f"{BASE}/review", headers=headers, json={
            "action": "knowledge.forget_source", "catalog_revision": "0" * 64, "targets": [],
            "source": SOURCE}).json()
        assert reviewed["vault"]["notes"] == ["Ada"] and reviewed["vault"]["folder"] == "Kept notes"
        body, run_headers = command(headers, reviewed, reviewed["review_id"])
        assert client.post(f"{BASE}/commands", headers=run_headers, json=body).json()["status"] == "completed"

        kept = client.get("/api/v1/settings/wiki/copies", headers=headers).json()["notes"]
        assert kept["count"] == 1
        [note] = kept["items"]
        assert (note["name"], note["folder"], note["file"], note["whole"]) == ("Ada", "Kept notes", "Ada.md", False)
        file = tmp_path / "vault" / "Kept notes" / "Ada.md"
        assert "Call her first." in file.read_text(encoding="utf-8")

        url = f"/api/v1/settings/wiki/kept-notes/{note['id']}"
        assert client.delete(url).status_code in {401, 403} and file.is_file()
        for _ in range(2):  # Twice is once.
            assert client.delete(url, headers=headers).json() == {"id": note["id"], "status": "deleted"}
        assert not file.exists()
        assert client.get("/api/v1/settings/wiki/copies", headers=headers).json()["notes"] is None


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


def test_a_kept_copy_is_listed_and_deleted_now_only_by_a_signed_session(service, projection_stack):
    kg = projection_stack[0]
    ours = kg.save_entity("fact", "Clinic visit", "Learned in chat A.", source="extraction",
                          properties={"source_thread_id": "chat-a"})
    with _client(service) as client:
        _, headers = bootstrap(client)
        reviewed = client.post(f"{BASE}/review", headers=headers, json={
            "action": "knowledge.forget_source", "catalog_revision": "0" * 64, "targets": [], "source": SOURCE}).json()
        body, run_headers = command(headers, reviewed, reviewed["review_id"])
        assert client.post(f"{BASE}/commands", headers=run_headers, json=body).status_code == 200

        copies = client.get("/api/v1/knowledge/forget-copies", headers=headers,
                            params={"kind": "chat", "source_id": "chat-a"})
        assert copies.status_code == 200, copies.text
        assert [copy["command_id"] for copy in copies.json()["copies"]] == [body["command_id"]]
        assert copies.json()["copies"][0]["forgotten_count"] == 1 and "Clinic" not in copies.text

        copy = f"{BASE}/commands/{body['command_id']}/copy"
        assert client.get(copy).status_code in {401, 403}
        assert client.get(copy, headers=headers).json() == {"command_id": body["command_id"], "vault": None}
        assert client.delete(copy).status_code in {401, 403}
        assert client.get("/api/v1/knowledge/forget-copies", headers=headers,
                          params={"kind": "chat", "source_id": "chat-a"}).json()["copies"]
        deleted = client.delete(f"{BASE}/commands/{body['command_id']}/copy", headers=headers)
        assert deleted.status_code == 200, deleted.text
        assert deleted.json() == {"command_id": body["command_id"], "status": "deleted", "stays": [], "stays_count": 0,
                                  "away": [], "away_count": 0}
        assert client.get(copy, headers=headers).json()["code"] == "knowledge_undo_expired"
        assert client.get("/api/v1/knowledge/forget-copies", headers=headers,
                          params={"kind": "chat", "source_id": "chat-a"}).json()["copies"] == []
        final = client.post(f"{BASE}/commands/{body['command_id']}/undo", headers=headers)
        assert final.status_code == 410 and final.json()["code"] == "knowledge_undo_expired"
        assert kg.get_entity(ours["id"]) is None
