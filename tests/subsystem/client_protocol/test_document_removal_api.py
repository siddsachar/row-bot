"""Document removal HTTP uses exact reviews and the original K07 operation."""
# ruff: noqa: F811 -- shared isolated owner fixtures.
import copy
import hashlib
import json
import sqlite3
from uuid import uuid4

import pytest

from row_bot.application import document_commands
from row_bot.application.client_platform import ClientPlatformError
from row_bot.runtime import admissions
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap
from tests.subsystem.knowledge_graph.test_document_removal import (  # noqa: F401
    OLD,
    document,
    never_searchable,
    old_library,
    search,
    stack,
)

pytestmark = pytest.mark.subsystem
BASE = "/api/v1/knowledge/documents"


def review(client, headers, document_id):
    result = client.post(BASE + "/removal-review", headers=headers, json={"document_id": document_id})
    assert result.status_code == 200, result.text
    snapshot = result.json()
    return {"command_id": str(uuid4()), "client_session_id": headers["X-Client-Session"],
        "expected_revision": "0", "type": "document.remove", "payload": {name:snapshot[name] for name in ("document_id", "source_revision", "review_id")}}


def send(client, headers, command):
    return client.post(BASE + "/commands", headers={**headers,"Idempotency-Key":command["command_id"]}, json=command)


@pytest.mark.slow
def test_remove_binds_exact_target_and_retains_canonical_recovery_copies(service, stack):
    saved = document(stack)
    with _client(service) as client:
        _, headers = bootstrap(client)
        original = review(client, headers, saved["job"].id)
        forged = copy.deepcopy(original)
        forged["payload"]["document_id"] = None
        response = send(client, headers, forged)
        assert response.status_code == 409, response.text
        assert admissions.read_command_metadata(headers["X-Client-Session"], original["command_id"]) is None
        assert saved["live"].exists() and saved["raw"].exists()
        result = send(client, headers, original)
        assert result.status_code == 200, result.text
        outcome = result.json()["removal"]
        assert outcome["status"] == "complete" and outcome["retained_copy_count"] >= 3
        assert outcome["derived_entities_removed"] == 1
        catalog = client.get(BASE, headers=headers)
        assert catalog.status_code == 200, catalog.text
        assert next(row for row in catalog.json()["items"] if row["id"] == saved["job"].id)["record_state"] == "removed"
        assert not saved["live"].exists() and stack["kg"].get_entity(saved["entity"]["id"]) is None
        assert "_document_removal" not in result.text and str(saved["raw"]) not in result.text
        observed = client.get(BASE + "/removals/" + original["command_id"], headers=headers)
        assert observed.status_code == 200 and observed.json()["removal"] == outcome, observed.text
        _, foreign = bootstrap(client)
        assert client.get(BASE + "/removals/" + original["command_id"], headers=foreign).status_code == 409
        # A same-ID replacement must not inherit an older cleanup's state.
        with sqlite3.connect(stack["service"].db_path) as connection:
            connection.execute("UPDATE document_jobs SET content_sha256=? WHERE id=?", ("f" * 64, saved["job"].id))
        current = client.get(BASE, headers=headers)
        assert next(row for row in current.json()["items"] if row["id"] == saved["job"].id)["record_state"] == "partial"


@pytest.mark.parametrize("everything", [False, True])
def test_a_removed_documents_page_never_shows_what_row_bot_wrote_of_it(service, stack, everything):
    saved = document(stack)
    job = saved["job"].id
    for index in range(3):
        stack["service"].store_map_summary(job, index, f"Zanzibar section {index}")
    with _client(service) as client:
        _, headers = bootstrap(client)
        before = client.get(BASE + "/" + job, headers=headers).json()
        assert before["sections"]["total"] == 3 and before["facts"]["total"] == 1
        result = send(client, headers, review(client, headers, None if everything else job))
        assert result.status_code == 200 and result.json()["removal"]["status"] == "complete", result.text
        page = client.get(BASE + "/" + job, headers=headers)
        assert page.status_code == 200, page.text
        assert not page.json()["sections"]["items"] and not page.json()["sections"]["total"]
        assert not page.json()["facts"]["items"] and "Zanzibar" not in page.text
        assert page.json()["document"]["record_state"] == "removed"


@pytest.mark.slow
def test_partial_receipt_and_duplicate_do_not_retry_until_explicit_same_operation_review(service, stack, monkeypatch):
    saved = document(stack)
    rebuild = stack["kg"].rebuild_fts_index
    calls = []
    def failed(*, validate=None):
        if validate is not None:
            validate()
        calls.append("fts")
        raise OSError("synthetic partial cleanup")
    monkeypatch.setattr(stack["kg"], "rebuild_fts_index", failed)
    with _client(service) as client:
        _, headers = bootstrap(client)
        command = review(client, headers, saved["job"].id)
        result = send(client, headers, command)
        assert result.status_code == 200 and result.json()["removal"]["status"] == "partial", result.text
        removal_id = result.json()["removal"]["removal_id"]
        assert len(calls) == 1, result.text
        assert send(client, headers, command).json()["removal"]["removal_id"] == removal_id
        assert client.get(BASE + "/removals/" + command["command_id"], headers=headers).status_code == 200
        assert len(calls) == 1
        response = client.post(BASE + "/removals/" + command["command_id"] + "/retry-review", headers=headers, json={})
        assert response.status_code == 200, response.text
        reviewed = response.json()
        assert reviewed["removal_id"] == removal_id
        monkeypatch.setattr(stack["kg"], "rebuild_fts_index", rebuild)
        retry = {**command, "command_id":str(uuid4()), "type":"document.removal.retry", "payload":{
            "source_command_id":command["command_id"], "review_id":reviewed["review_id"]}}
        result = send(client, headers, retry)
        assert result.status_code == 200 and result.json()["removal"]["status"] == "complete", result.text
        assert result.json()["removal"]["removal_id"] == removal_id


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_removing_a_document_that_never_reached_search_is_confirmed(service, stack, status):
    """Its only step is leaving the list, and the answer says so: the removal used to work and be refused (T43)."""
    _, job, _, _ = never_searchable(stack, status=status)
    with _client(service) as client:
        _, headers = bootstrap(client)
        command = review(client, headers, job.id)
        result = send(client, headers, command)
        assert result.status_code == 200, result.text
        assert result.json()["status"] == "completed"
        outcome = result.json()["removal"]
        assert (outcome["status"], outcome["removed"]) == ("complete", True)
        assert {step["stage"]: step["status"] for step in outcome["stages"]} == {"worker": "complete", "queue": "complete"}
        observed = client.get(BASE + "/removals/" + command["command_id"], headers=headers)
        assert observed.status_code == 200 and observed.json()["removal"] == outcome, observed.text
        assert all(row["id"] != job.id for row in client.get(BASE, headers=headers).json()["items"])


def old_id(name):
    return "legacy:" + hashlib.sha256(name.encode()).hexdigest()


def test_a_document_from_before_the_library_is_removed_from_its_row(service, stack, search):
    """The list named them by an id every removal refused, so only Remove all took one out."""
    old_library(stack)
    with _client(service) as client:
        _, headers = bootstrap(client)
        listed = {row["name"]: row["id"] for row in client.get(BASE, headers=headers).json()["items"]}
        assert listed == {name: old_id(name) for name in OLD}
        command = review(client, headers, listed["manual.pdf"])
        swapped = copy.deepcopy(command)
        swapped["payload"]["document_id"] = listed["old manual.pdf"]
        assert send(client, headers, swapped).status_code == 409, "a review is of one document"
        result = send(client, headers, command)
        assert result.status_code == 200, result.text
        outcome = result.json()["removal"]
        assert outcome["status"] == "complete" and outcome["document_id"] == listed["manual.pdf"]
        # The person is told: Row-Bot never deletes this copy by itself.
        assert "unverified_raw_copy" in outcome["retained_kinds"] and "raw_copy" not in outcome["retained_kinds"]
        assert "manual.pdf" not in result.text
        assert send(client, headers, command).json()["removal"] == outcome, "a replay only reads"
        observed = client.get(BASE + "/removals/" + command["command_id"], headers=headers)
        assert observed.json()["removal"] == outcome
        assert {row["name"] for row in client.get(BASE, headers=headers).json()["items"]} == set(OLD) - {"manual.pdf"}
        gone = client.post(BASE + "/removal-review", headers=headers, json={"document_id": listed["manual.pdf"]})
        assert (gone.status_code, gone.json()["code"]) == (422, "invalid_document_target")


def test_only_the_exact_id_of_a_listed_old_document_is_accepted(service, stack, search):
    raw = old_library(stack)
    current = document(stack, "manual (1).pdf")  # The list shows this one, never the old one of the same name.
    before = {path.name: path.read_bytes() for path in raw.iterdir() if path.is_file()}
    good = old_id("manual.pdf")
    with _client(service) as client:
        _, headers = bootstrap(client)
        for value in (good.upper(), good + "\n", old_id("never listed.pdf"), old_id("manual (1).pdf")):
            answer = client.post(BASE + "/removal-review", headers=headers, json={"document_id": value})
            assert answer.status_code == 422, (value, answer.text)
    # The owner checks it again, whatever a route let through.
    for value in (good.upper(), good[:-1], good + "0", good + "\n", "legacy:", "legacy:manual.pdf",
                  "Legacy:" + good[7:], "other:" + good[7:], "manual.pdf", "../manual.pdf",
                  old_id("never listed.pdf"), old_id("manual (1).pdf"), old_id(current["job"].id)):
        with pytest.raises(ClientPlatformError, match="invalid_document_target"):
            document_commands.read_document_removal_review(value, validate=lambda: None)
    assert {path.name: path.read_bytes() for path in raw.iterdir() if path.is_file()} == before
    assert stack["docs"]._strict_names(stack["docs"].PROCESSED_FILES_PATH) == set(OLD)


def test_an_old_documents_removal_that_stopped_is_finished_from_its_receipt(service, stack, search, monkeypatch):
    old_library(stack)
    rebuild = stack["kg"].rebuild_fts_index
    stack["kg"].save_entity("fact", "Manual", "Synthetic knowledge.", source="document:manual.pdf")

    def failed(**_kwargs):
        raise OSError("synthetic partial cleanup")

    monkeypatch.setattr(stack["kg"], "rebuild_fts_index", failed)
    with _client(service) as client:
        _, headers = bootstrap(client)
        command = review(client, headers, old_id("manual.pdf"))
        first = send(client, headers, command).json()["removal"]
        assert first["status"] == "partial" and first["document_id"] == old_id("manual.pdf")
        monkeypatch.setattr(stack["kg"], "rebuild_fts_index", rebuild)
        again = client.post(BASE + f"/removals/{command['command_id']}/retry-review", headers=headers, json={})
        assert again.status_code == 200 and again.json()["document_id"] == old_id("manual.pdf"), again.text
        retry = {"command_id": str(uuid4()), "client_session_id": headers["X-Client-Session"], "expected_revision": "0",
                 "type": "document.removal.retry",
                 "payload": {name: again.json()[name] for name in ("source_command_id", "review_id")}}
        done = send(client, headers, retry)
        assert done.status_code == 200 and done.json()["removal"]["status"] == "complete", done.text
    assert json.loads(stack["docs"].PROCESSED_FILES_PATH.read_text(encoding="utf-8")) == ["manual (1).pdf", "old manual.pdf"]


def test_removing_everything_says_how_many_are_known_only_by_name(service, stack, search):
    """Each document counts once, whether or not a rebuild gave an old one an entry of its own."""
    old_library(stack)
    document(stack, "newer.txt")
    with _client(service) as client:
        _, headers = bootstrap(client)

        def counts(value):
            answer = client.post(BASE + "/removal-review", headers=headers, json={"document_id": value})
            assert answer.status_code == 200, answer.text
            return answer.json()["source_count"], answer.json()["by_name_count"]

        newer = next(row["id"] for row in client.get(BASE, headers=headers).json()["items"] if row["name"] == "newer.txt")
        assert (counts(None), counts(newer), counts(old_id("manual.pdf"))) == ((4, 3), (1, 0), (1, 1))
        for name in OLD:
            (stack["wiki"].get_vault_path() / "raw" / name.replace(".pdf", ".txt")).unlink()
        stack["docs"].rebuild_vector_store_from_vault()
        assert (counts(None), counts(newer), counts(old_id("manual.pdf"))) == ((4, 3), (1, 0), (1, 1))
