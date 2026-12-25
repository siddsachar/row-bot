"""Keep in Knowledge (5.6 H2): a chat's own file, copied into Knowledge by one reviewed press, and read or only made
searchable in that chat's scope. Real stores in an isolated folder, fake models; nothing reaches the network."""
# ruff: noqa: F401, F811 -- imported pytest fixtures are requested by name.
from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import uuid4

import pytest

from row_bot.runtime import admissions
from tests.subsystem.client_protocol.test_document_processing_api import conversation, providers, uploaded
from tests.subsystem.client_protocol.test_document_processing_api import reviewed as process_reviewed
from tests.subsystem.client_protocol.test_document_processing_api import review_response as process_review
from tests.subsystem.client_protocol.test_document_queue_api import isolated_queue_environment, queue
from tests.subsystem.client_protocol.test_document_upload_api import fake_disk_capacity
from tests.subsystem.client_protocol.test_protocol_application import _client, service
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]
WORDS = b"The boiler resets when you hold the red button for ten seconds.\n"


def attach(chat, name="manual.txt", data=WORDS):
    from row_bot.application.attachments import register_attachment
    return register_attachment(chat, name, data, "text/plain")["attachment_ref"]


def base(chat):
    return f"/api/v1/conversations/{chat}/documents/keep"


def review(client, headers, chat, reference):
    return client.post(base(chat) + "/review", headers=headers, json={"attachment_ref": reference})


def keep(client, headers, chat, reference, *, depth="read", review_id=None, command_id=None):
    if review_id is None:
        shown = review(client, headers, chat, reference)
        assert shown.status_code == 200, shown.text
        review_id = shown.json()["review_id"]
    command = {"command_id": command_id or str(uuid4()), "client_session_id": headers["X-Client-Session"],
               "type": "document.keep", "expected_revision": "0", "payload": {
                   "conversation_id": chat, "attachment_ref": reference, "depth": depth, "review_id": review_id}}
    return command, send(client, headers, chat, command)


def send(client, headers, chat, command):
    return client.post(base(chat) + "/commands", headers={**headers, "Idempotency-Key": command["command_id"]},
                       json=command)


def work(service_, name="synthetic-worker"):
    """Run the queue to its end, as the supervisor does."""
    from row_bot import document_jobs
    supervisor = document_jobs.DocumentSupervisor(service_)
    states = []
    while (job := service_.claim_next(name)) is not None:
        states.append(job.status)
        supervisor._process_job(job)
    supervisor._finalize_ready_batches()
    return states


def test_the_review_says_what_reading_takes_and_changes_nothing(service, queue, providers):
    chat = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        shown = review(client, headers, chat, attach(chat)).json()
        assert (shown["state"], shown["name"], shown["size_bytes"]) == ("ready", "manual.txt", len(WORDS))
        assert shown["chat"]["model_ref"] == "model:openai:gpt-4o"  # The chat's own model.
        assert shown["reads"] == 3 and shown["review_id"]  # One section, its summary, its facts.
        assert queue.service.list_jobs() == [] or all(job.original_name != "manual.txt" for job in queue.service.list_jobs())
        assert providers["factory"] == providers["start"] == []


def test_the_rough_number_of_reads_grows_with_the_text():
    from row_bot.application.attachment_documents import rough_reads
    assert rough_reads(0, 8000) == 0
    one, many = rough_reads(1_000, 8_000), rough_reads(900_000, 8_000)
    assert one == 3 and many > 40
    assert rough_reads(900_000, 200_000) < many  # A model that takes more reads fewer, longer sections.


def test_read_all_copies_the_chats_file_and_reads_just_it(service, queue, providers):
    chat = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = attach(chat)
        command, result = keep(client, headers, chat, reference)
        assert result.status_code == 200, result.text
        receipt = result.json()
        assert (receipt["status"], receipt["processing"]) == ("completed", "admitted")
        job = queue.service.get_job(receipt["document_id"])
        assert job.content_sha256 == hashlib.sha256(WORDS).hexdigest() and Path(job.staged_path).read_bytes() == WORDS
        proof = queue.service.processing_admission(receipt["batch_id"])
        assert proof["conversation_id"] == chat and "depth" not in proof
        assert providers["start"] == [queue.service] and providers["factory"] == []

        # The same press sent again keeps one copy, and its receipt reads the same.
        assert send(client, headers, chat, command).json() == receipt
        again = client.get(f"{base(chat)}/commands/{command['command_id']}", headers=headers)
        assert again.json() == receipt
        assert len([item for item in queue.service.list_jobs() if item.original_name == "manual.txt"]) == 1

        # While it is being added, asking again points at it.
        waiting = review(client, headers, chat, reference).json()
        assert (waiting["state"], waiting["document_id"], waiting["review_id"]) == ("adding", job.id, None)


def test_only_make_it_searchable_never_calls_the_chat_model(service, queue, providers):
    chat = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = attach(chat)
        receipt = keep(client, headers, chat, reference, depth="search")[1].json()
        assert receipt["processing"] == "admitted"
        assert queue.service.processing_admission(receipt["batch_id"])["depth"] == "search"
        assert work(queue.service) == ["indexing", "extracting"]
        assert queue.service.get_job(receipt["document_id"]).status == "completed"
        assert queue.service.get_batch(receipt["batch_id"]).status == "completed"
        assert providers["embed"] and providers["chat"] == []
        assert not any(kind == "chat" for kind, _ in providers["factory"])

        rows = client.get("/api/v1/knowledge/documents", headers=headers).json()["items"]
        assert next(row for row in rows if row["id"] == receipt["document_id"])["status"] == "searchable"
        shown = review(client, headers, chat, reference).json()
        assert (shown["state"], shown["document_id"]) == ("in_knowledge", receipt["document_id"])


@pytest.mark.parametrize("depth, status", [("read", "completed"), ("search", "searchable")])
def test_an_incognito_chats_file_is_kept_by_the_persons_press(service, queue, providers, depth, status):
    """The press is the person's own choice: the file they name is kept, and the chat stays incognito."""
    from row_bot import threads
    chat = conversation()
    threads.set_thread_incognito(chat, True)
    with _client(service) as client:
        _, headers = bootstrap(client)
        receipt = keep(client, headers, chat, attach(chat), depth=depth)[1].json()
        assert receipt["processing"] == "admitted"
        work(queue.service)
        assert queue.service.get_batch(receipt["batch_id"]).status == "completed"
        rows = client.get("/api/v1/knowledge/documents", headers=headers).json()["items"]
        assert next(row for row in rows if row["id"] == receipt["document_id"])["status"] == status
    assert threads.incognito_state(chat).incognito


def test_the_worker_refuses_a_model_call_for_a_search_only_document(service, queue, providers):
    chat = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        receipt = keep(client, headers, chat, attach(chat), depth="search")[1].json()
        with queue.service.processing_scope(receipt["batch_id"]) as policy:
            with pytest.raises(Exception, match="document_processing_denied"):
                policy.invoke("read this")
    assert providers["chat"] == []


# ── While memory is off ──────────────────────────────────────────────────────

def memory(on):
    import row_bot.tools.memory_tool  # noqa: F401 - registers the switch
    from row_bot.tools import registry
    registry.set_enabled("memory", on)


def listed(client, headers, document_id):
    rows = client.get("/api/v1/knowledge/documents", headers=headers).json()["items"]
    return next(row["status"] for row in rows if row["id"] == document_id)


def test_a_chats_file_kept_while_memory_is_off_is_only_made_searchable(service, queue, providers):
    chat = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = attach(chat)
        memory(False)
        assert review(client, headers, chat, reference).json()["memory_off"] is True
        receipt = keep(client, headers, chat, reference, depth="read")[1].json()  # Whatever is asked.
        assert receipt["processing"] == "admitted"
        memory(True)  # What the press said holds: nothing reads it by itself afterwards.
        work(queue.service)
        assert listed(client, headers, receipt["document_id"]) == "searchable"
    assert providers["embed"] and providers["chat"] == []


def test_an_upload_read_while_memory_is_off_is_only_made_searchable(service, queue, providers):
    chat = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        batch, _ = uploaded(client, headers)
        shown = process_review(client, headers, chat, batch).json()
        assert (shown["depth"], shown["memory_off"]) == ("read", False)
        memory(False)
        shown, command = process_reviewed(client, headers, chat, batch)
        assert (shown["depth"], shown["memory_off"]) == ("search", True)
        command["payload"]["depth"] = shown["depth"]
        path = f"/api/v1/conversations/{chat}/documents/processing/commands"
        sent = client.post(path, json=command, headers={**headers, "Idempotency-Key": command["command_id"]})
        assert sent.json()["processing"] == "admitted"
        work(queue.service)
        document = next(job.id for job in queue.service.list_jobs() if job.batch_id == batch)
        assert listed(client, headers, document) == "searchable"
    assert providers["chat"] == []


def test_a_press_shown_while_memory_was_on_does_not_cover_memory_off(service, queue, providers):
    chat = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = attach(chat)
        shown = review(client, headers, chat, reference).json()["review_id"]
        memory(False)
        assert keep(client, headers, chat, reference, review_id=shown)[1].status_code in {403, 409}
        assert all(job.original_name != "manual.txt" for job in queue.service.list_jobs())


@pytest.mark.parametrize("reads", [0, 1, 2, 3])
def test_a_document_part_way_when_memory_goes_off_never_says_it_was_read_in_full(service, queue, providers, reads):
    """Off before any of the model's three reads, or during one: the section, its summary, its facts."""
    memory(True)  # Its switch is loaded, as it is in a running Row-Bot.
    chat = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        receipt = keep(client, headers, chat, attach(chat))[1].json()
        if reads == 0:
            memory(False)
        else:
            providers["chat"] = AtRead(reads, lambda: memory(False))
        work(queue.service)
        assert len(providers["chat"]) == reads
        assert queue.service.get_job(receipt["document_id"]).status == "completed"
        assert queue.service.get_batch(receipt["batch_id"]).status == "completed"
        assert listed(client, headers, receipt["document_id"]) == "searchable"


class AtRead(list):
    """The model's calls so far: *then* runs during the *number*th."""

    def __init__(self, number, then):
        super().__init__()
        self.number, self.then = number, then

    def append(self, call):
        super().append(call)
        if len(self) == self.number:
            self.then()


def test_a_document_left_then_read_after_all_says_it_was_read_in_full(service, queue, providers, monkeypatch):
    """Row-Bot stopped after leaving it searchable and before finishing it; memory is on when it starts again."""
    chat = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        receipt = keep(client, headers, chat, attach(chat))[1].json()
        document, mark = receipt["document_id"], queue.service.mark_searchable
        monkeypatch.setattr(queue.service, "mark_searchable", lambda job_id, **kwargs: (
            mark(job_id, **kwargs), queue.service.leave_searchable(job_id)))
        work(queue.service)
        assert len(providers["chat"]) == 3 and listed(client, headers, document) == "completed"


def test_another_chat_can_neither_name_the_file_nor_process_its_copy(service, queue, providers, monkeypatch):
    from row_bot.application import document_processing
    chat, other = conversation(), conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = attach(chat)
        assert review(client, headers, other, reference).status_code == 404
        # Staged, but its reading couldn't start: it waits, and only its chat or Knowledge may read it.
        real = document_processing.execute_document_processing
        monkeypatch.setattr(document_processing, "execute_document_processing",
                            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("interrupted")))
        receipt = keep(client, headers, chat, reference)[1].json()
        assert (receipt["status"], receipt["processing"]) == ("completed", "paused")
        assert queue.service.claim_next("synthetic-worker") is None  # Nothing runs before admission.
        monkeypatch.setattr(document_processing, "execute_document_processing", real)
        batch = receipt["batch_id"]

        def process(scope):
            shown = process_review(client, headers, scope, batch)
            assert shown.status_code == 200, shown.text
            command = {"command_id": str(uuid4()), "client_session_id": headers["X-Client-Session"],
                       "type": "document.batch.process", "expected_revision": "0", "payload": {
                           "conversation_id": scope, "batch_id": batch, "revision": shown.json()["revision"],
                           "review_id": shown.json()["review_id"]}}
            return client.post(f"/api/v1/conversations/{scope}/documents/processing/commands", json=command,
                               headers={**headers, "Idempotency-Key": command["command_id"]})

        assert process(other).status_code == 403
        assert queue.service.get_batch(batch).status == "paused" and providers["factory"] == []
        assert process(chat).json()["processing"] == "admitted"


@pytest.mark.parametrize("change", ["nonce", "model", "depth"])
def test_a_press_covers_only_what_it_showed(service, queue, providers, change):
    from row_bot import threads
    chat = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = attach(chat)
        shown = review(client, headers, chat, reference).json()["review_id"]
        if change == "model":
            threads._set_thread_model_override(chat, "model:openai:gpt-4o-mini")
        command, result = keep(client, headers, chat, reference, review_id="forged" if change == "nonce" else shown,
                               depth="everything" if change == "depth" else "read")
        assert result.status_code in {403, 409, 422}, result.text
        assert admissions.read_command_metadata(headers["X-Client-Session"], command["command_id"]) is None
        assert all(job.original_name != "manual.txt" for job in queue.service.list_jobs())


def test_a_file_with_no_text_or_of_another_kind_or_too_big_is_refused(service, queue, providers, monkeypatch):
    from row_bot.application import document_upload_commands
    chat = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        assert review(client, headers, chat, attach(chat, "blank.txt", b" \n \n")).json()["state"] == "no_text"
        broken = review(client, headers, chat, attach(chat, "broken.docx", b"not a Word file")).json()
        assert broken["state"] == "unreadable" and broken["review_id"] is None
        assert review(client, headers, chat, attach(chat, "table.csv", b"a,b\n1,2\n")).status_code == 422
        reference = attach(chat, "big.txt")
        monkeypatch.setattr(document_upload_commands, "_MAX_BYTES", len(WORDS) - 1)
        assert review(client, headers, chat, reference).status_code == 422


def test_a_deleted_chats_file_is_not_kept(service, queue, providers):
    from row_bot import threads
    chat = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = attach(chat)
        shown = review(client, headers, chat, reference).json()["review_id"]
        threads._delete_thread(chat)
        assert keep(client, headers, chat, reference, review_id=shown)[1].status_code == 404
        assert all(job.original_name != "manual.txt" for job in queue.service.list_jobs())
