"""The earlier version of a memory over HTTP (U50): read, add back, undo, don't show again."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

from contextlib import closing
import sqlite3

import pytest

from row_bot import memory_backups
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap
from tests.subsystem.client_protocol.test_saved_memory_undo import kg  # noqa: F401

pytestmark = pytest.mark.subsystem


def test_an_earlier_version_is_read_added_back_and_undone(service, kg, tmp_path):
    user = kg.save_entity("person", "User", "Is allergic to penicillin. Plays the cello.")["id"]
    with closing(sqlite3.connect(kg.DB_PATH)) as live:
        with closing(sqlite3.connect(tmp_path / "data" / memory_backups.WHOLE_GRAPH)) as copy:
            live.backup(copy)
        live.execute("UPDATE entities SET description='Works in London now.'")
        live.commit()
    where = f"/api/v1/knowledge/entities/{user}/earlier"
    with _client(service) as client:
        assert client.get(where).status_code in {401, 403}
        _, headers = bootstrap(client)

        def act(action: str, *ids: str):
            answer = client.post(where, headers=headers, json={"action": action, "sentence_ids": list(ids)})
            assert answer.status_code == 200, answer.text
            return answer.json()["status"]

        def offered() -> list[dict]:
            return client.get(where, headers=headers).json()["sentences"]

        [allergy, cello] = offered()
        assert (allergy["text"], cello["text"]) == ("Is allergic to penicillin.", "Plays the cello.")
        assert act("add", allergy["sentence_id"]) == "added"
        assert kg.get_entity(user)["description"] == "Works in London now. Is allergic to penicillin."
        assert offered() == [cello]
        assert act("undo") == "undone" and act("undo") == "changed"
        assert kg.get_entity(user)["description"] == "Works in London now."
        assert act("hide") == "hidden" and offered() == []
        assert act("show") == "shown" and offered() == [allergy, cello]
        assert client.post(where, headers=headers, json={"action": "add", "sentence_ids": ["../x"]}).status_code == 422
        where = "/api/v1/knowledge/entities/nothing/earlier"
        assert offered() == [] and act("add", cello["sentence_id"]) == act("hide") == "gone"


def test_what_an_update_changed_unasked_is_read_put_back_and_undone(service, kg):
    from row_bot import unasked_changes

    user = kg.save_entity("person", "User", "Lives in Leeds. Works for Anvil.")["id"]
    after = kg.update_entity(user, "Lives in London. Works for Beacon.")
    unasked_changes.note({"description": "Lives in Leeds. Works for Anvil."}, after, "I work for Beacon now.",
                         conversation_id="conversation-a", call_id="call-a")
    where = f"/api/v1/knowledge/entities/{user}/unasked"
    with _client(service) as client:
        assert client.get(where).status_code in {401, 403}
        _, headers = bootstrap(client)
        view = client.get(where, headers=headers).json()
        [change] = view["changes"]
        assert (view["conversation_id"], view["call_id"], change["said"], change["now"]) == (
            "conversation-a", "call-a", "Lives in Leeds", "Lives in London")
        assert client.post(where, json={"action": "put_back", "change_id": change["change_id"]}).status_code in {401, 403}

        def act(action: str, change_id: str = change["change_id"]):
            return client.post(where, headers=headers, json={"action": action, "change_id": change_id})

        assert act("put_back").json()["status"] == "put_back"
        assert kg.get_entity(user)["description"] == "Lives in Leeds. Works for Beacon."
        assert client.get(where, headers=headers).json()["changes"] == []
        assert act("undo").json()["status"] == "undone" and act("undo").json()["status"] == "changed"
        assert client.get(where, headers=headers).json() == view
        assert act("put_back", "../x").status_code == 422
