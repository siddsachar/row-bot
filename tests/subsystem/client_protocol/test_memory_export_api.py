"""Export memories over the client API (5.6 F3): offered to save the one way every Export saves."""
# ruff: noqa: F401, F811 -- imported pytest fixtures are requested by name.
from __future__ import annotations

import io
import json
import zipfile

import pytest

from tests.subsystem.client_protocol.test_protocol_application import _client, service
from tests.subsystem.client_protocol.test_protocol_security import bootstrap
from tests.subsystem.knowledge_graph.test_knowledge_projection_recovery import projection_stack

pytestmark = pytest.mark.subsystem
EXPORT = {"source": {"kind": "memory_export"}}


def test_memories_are_offered_as_a_zip_this_session_saves_once(service, projection_stack):
    kg = projection_stack[0]
    saved = kg.save_entity("preference", "Vegetarian", "Eats no meat.", source="live")
    before = kg.get_entity(saved["id"])
    with _client(service) as client:
        assert client.post("/api/v1/saves", json=EXPORT).status_code in {401, 403}
        _, headers = bootstrap(client)
        offer = client.post("/api/v1/saves", headers=headers, json=EXPORT)
        assert offer.status_code == 200, offer.text
        assert offer.json()["file_name"].startswith("row-bot-memories-")
        assert offer.json()["file_name"].endswith(".zip")

        download = client.get(f"/api/v1/attachments/{offer.json()['reference']}", headers=headers)
        assert download.status_code == 200
        archive = zipfile.ZipFile(io.BytesIO(download.content))
        assert [item["id"] for item in json.loads(archive.read("memories.json"))["memories"]] == [saved["id"]]
        assert {"memories.json", "export-report.md"} <= set(archive.namelist())
        assert client.get(f"/api/v1/attachments/{offer.json()['reference']}", headers=headers).status_code == 404
    assert kg.get_entity(saved["id"]) == before


def test_a_project_scoped_export_offers_only_that_projects_memories(service, projection_stack):
    kg = projection_stack[0]
    ours = kg.save_entity("fact", "Ours", "In project A.", source="extraction", properties={"chat_project_id": "proj-a"})
    kg.save_entity("fact", "Theirs", "In project B.", source="extraction", properties={"chat_project_id": "proj-b"})
    with _client(service) as client:
        _, headers = bootstrap(client)
        offer = client.post("/api/v1/saves", headers=headers,
                            json={"source": {"kind": "memory_export", "scope": "proj-a"}})
        assert offer.status_code == 200, offer.text
        download = client.get(f"/api/v1/attachments/{offer.json()['reference']}", headers=headers)
        archive = zipfile.ZipFile(io.BytesIO(download.content))
        assert [item["id"] for item in json.loads(archive.read("memories.json"))["memories"]] == [ours["id"]]
        bad = client.post("/api/v1/saves", headers=headers,
                          json={"source": {"kind": "memory_export", "scope": "../proj"}})
        assert bad.status_code == 422


def test_an_unreadable_memory_store_is_refused_not_offered_empty(service, projection_stack, monkeypatch):
    from row_bot.application import memory_export

    def unreadable():
        raise memory_export.MemoryExportError("knowledge_unavailable")

    monkeypatch.setattr(memory_export, "_open_store", unreadable)
    with _client(service) as client:
        _, headers = bootstrap(client)
        refused = client.post("/api/v1/saves", headers=headers, json=EXPORT)
        assert refused.status_code == 503 and refused.json()["code"] == "knowledge_unavailable", refused.text
