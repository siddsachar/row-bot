"""The client's Delete and Undo on one tile of a chat's Files (5.6), over the real protocol."""

# ruff: noqa: F401, F811 -- imported pytest fixtures are requested by name.

from __future__ import annotations

import pytest

from tests.subsystem.client_protocol.test_protocol_application import _client, service
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture
def chats(service, monkeypatch):
    from row_bot import chat_file_delete, threads

    monkeypatch.setattr(chat_file_delete, "_schedule", lambda delay=600.0: None)
    return (threads.create_thread("Logo ideas", seed_default_skills=False),
            threads.create_thread("Plans", seed_default_skills=False))


def _add(chat: str, name: str, version: int = 1) -> str:
    from row_bot.application.attachments import register_attachment

    return register_attachment(chat, name, PNG + bytes([version]), role="final", output_id="logo-1",
                               version=version)["attachment_ref"]


def test_a_tile_is_deleted_listed_for_undo_and_brought_back(service, chats):
    chat, _other = chats
    refs = [_add(chat, "logo.png", version) for version in (1, 2)]
    with _client(service) as client:
        _, headers = bootstrap(client)

        def post(step: str, body: dict, where: str = chat) -> dict:
            response = client.post(f"/api/v1/conversations/{where}/files/{step}", json=body, headers=headers)
            assert response.status_code == 200, response.text
            return response.json()

        def page() -> dict:
            return client.get("/api/v1/outputs", params={"conversation_id": chat}, headers=headers).json()

        plan = post("delete-plan", {"ref": refs[1]})
        assert (plan["title"], plan["versions"], plan["parts"], plan["size_bytes"], plan["why"]) == (
            "Logo", 2, 1, 2 * (len(PNG) + 1), "")
        done = post("delete", {"ref": refs[1]})
        assert done["why"] == "" and page()["items"] == []
        assert [item["hold_id"] for item in page()["deleted"]] == [done["item"]["hold_id"]]
        asked = client.get(f"/api/v1/deleted-files/{done['item']['hold_id']}", headers=headers).json()
        assert asked["item"]["conversation_id"] == chat

        assert post("undo-delete", {"hold_id": done["item"]["hold_id"]})["item"]["title"] == "Logo"
        assert page()["items"][0]["version_count"] == 2 and page()["deleted"] == []
        asked = client.get(f"/api/v1/deleted-files/{done['item']['hold_id']}", headers=headers).json()
        assert asked == {"item": None, "why": "", "back": True}
        again = post("undo-delete", {"hold_id": done["item"]["hold_id"]})
        assert again["item"] is None and "gone for good" in again["why"]


def test_a_chat_cant_delete_another_chats_file_and_a_refusal_says_why(service, chats):
    from row_bot import media_library

    chat, other = chats
    ref = _add(chat, "maya.png")
    media_library.set_tags(ref, ["character: maya"])
    with _client(service) as client:
        _, headers = bootstrap(client)
        base = f"/api/v1/conversations/{other}/files"
        assert client.post(f"{base}/delete-plan", json={"ref": ref}, headers=headers).status_code == 404
        refused = client.post(f"{base}/delete", json={"ref": ref}, headers=headers).json()
        assert refused["item"] is None and "no such file in this chat" in refused["why"]

        base = f"/api/v1/conversations/{chat}/files"
        why = client.post(f"{base}/delete-plan", json={"ref": ref}, headers=headers).json()["why"]
        assert "your saved character “maya”" in why
        refused = client.post(f"{base}/delete", json={"ref": ref}, headers=headers).json()
        assert (refused["item"], refused["why"]) == (None, why)
    assert media_library.items()[0]["ref"] == ref
