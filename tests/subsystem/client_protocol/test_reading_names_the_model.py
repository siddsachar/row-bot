"""Every way of reading a document names the model first: a model that isn't on this computer gets nothing of a document
before the person said yes to that model for it. Real calls to a server of the test's own, which counts them."""
# ruff: noqa: F811 -- shared isolated application/job fixtures.
from __future__ import annotations

import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from row_bot import document_jobs as jobs
from row_bot.application.document_processing import SETTINGS_PROCESSING_SCOPE
from tests.subsystem.client_protocol.test_document_processing_api import providers, reviewed, send  # noqa: F401
from tests.subsystem.client_protocol.test_document_queue_api import (  # noqa: F401
    completed,
    isolated_queue_environment,
    page,
    queue,
    queued,
    reviewed as control_reviewed,
)
from tests.subsystem.client_protocol.test_document_upload_api import (  # noqa: F401
    fake_disk_capacity,
    reviewed as upload_review,
    send as upload_send,
)
from tests.subsystem.client_protocol.test_documents_after_restart import restart, work  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]
TEXT = b"The spare key is under the third pot. " * 3


@pytest.fixture
def box():
    """A model server that keeps what it is sent. It listens here; its settings say whose computer it is."""
    received: list[str] = []
    near: list[str] = []  # What the same server got as a model on this computer.
    found = SimpleNamespace(received=received, near=near, meanwhile=None)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            (near if self.path.startswith("/near") else received).append(
                self.rfile.read(int(self.headers["Content-Length"])).decode())
            if found.meanwhile is not None:
                found.meanwhile, act = None, found.meanwhile
                act()
            words = "[]" if (len(received) + len(near)) % 3 == 0 else "A detailed synthetic article about the retained reviewed source."
            body = json.dumps({"id": "x", "object": "chat.completion", "created": 0, "model": "reader", "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": words}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    found.url = f"http://127.0.0.1:{server.server_port}/v1"
    found.near_url = f"http://127.0.0.1:{server.server_port}/near/v1"
    yield found
    server.shutdown()
    server.server_close()


@pytest.fixture
def library(monkeypatch, tmp_path, service, box, reload_for_data_dir, request):
    from row_bot.providers import runtime

    chat_model = runtime.captured_chat_model
    providers = request.getfixturevalue("providers")
    monkeypatch.setattr(runtime, "captured_chat_model", chat_model)  # The calls are real here.
    from row_bot import embedding_config, embedding_providers
    from row_bot.providers import config as provider_config, custom
    from row_bot.providers.saved_model_settings import update_saved_model_settings

    queue = request.getfixturevalue("queue")
    reload_for_data_dir(None, "row_bot.knowledge_graph")
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(embedding_providers, "_cached_snapshot", lambda _model: tmp_path)
    providers["config"].update(provider="local", local_model="qwen3-0.6b")
    monkeypatch.setitem(embedding_config.LOCAL_MODELS["qwen3-0.6b"], "dimension", 1536)  # As the stand-in answers.

    def read_with(where, name="Far box", url=box.url):
        identifier = name.split()[0].lower()
        custom.save_custom_endpoint({"id": identifier, "name": name, "base_url": url, "execution_location": where,
                                     "auth_required": False, "manual_models": ["reader"]})
        update_saved_model_settings(lambda current: {
            **current, "model": f"model:{custom.custom_provider_id(identifier)}:reader"})

    read_with("remote")
    with _client(service) as client:
        _, headers = bootstrap(client)
        yield SimpleNamespace(client=client, headers=headers, owner=queue.service, queue=queue, providers=providers,
                              read_with=read_with, received=box.received)


def earlier(library, name="notes.txt", status="queued"):
    """A document in an upload from before Row-Bot asked who may read it."""
    batch, job = queued(library.queue, name)
    if status == "failed":
        library.owner.claim_next("synthetic-worker")
        library.owner.mark_failed(job.id, "synthetic", "synthetic", stage="parse")
        library.owner.finalize_batch(batch)
        library.owner.release_lease("synthetic-worker")
    elif status == "paused":
        library.owner.pause_batch(batch)
    library.owner.adopt_earlier_batches()
    return library.owner.get_job(job.id)


def uploaded(library, name="notes.txt", text=TEXT):
    _, command = upload_review(library.client, library.headers, [{"name": name, "size_bytes": len(text)}])
    result = upload_send(library.client, library.headers, command, [text])
    assert result.status_code == 200, result.text
    return result.json()["batch_id"]


def row(library, batch):
    return next(item for item in page(library.client, library.headers)["items"] if item["id"] == batch)


def control(library, action, target):
    _, command = control_reviewed(library.client, library.headers, action, target)
    return completed(library.client, library.headers, command)


def start(library, batch, *, asks):
    """Start reading: whether it has something to ask first, then the yes."""
    review, command = reviewed(library.client, library.headers, SETTINGS_PROCESSING_SCOPE, batch)
    assert review["asks"] is asks
    result = send(library.client, library.headers, SETTINGS_PROCESSING_SCOPE, command)
    assert result.json()["processing"] == "admitted", result.text
    return review


def run(library):
    work(library.owner)
    library.owner.release_lease("synthetic-worker")


def nothing_sent(library):
    run(library)
    return not library.received and not library.providers["embed"]


@pytest.mark.parametrize("status, action", [
    ("queued", None), ("failed", "document.job.retry"), ("paused", "document.batch.resume")])
def test_an_earlier_upload_asks_before_another_computer_gets_it(library, status, action):
    job = earlier(library, status=status)
    if action:
        assert nothing_sent(library)
        control(library, action, job.id if action == "document.job.retry" else job.batch_id)
    assert nothing_sent(library)

    waiting = row(library, job.batch_id)
    assert (waiting["status"], waiting["reason"], waiting["sends_to"]) == ("paused", "asks", "Far box")
    review = start(library, job.batch_id, asks=True)
    assert review["chat"]["connection"] == "Far box"
    assert not library.received, "the question itself sends nothing"


@pytest.mark.slow  # The whole way a document goes.
def test_after_the_yes_only_that_model_reads_it(library):
    job = earlier(library, status="failed")
    control(library, "document.job.retry", job.id)
    assert nothing_sent(library)
    start(library, job.batch_id, asks=True)
    run(library)
    assert "synthetic document" in library.received[0]
    assert library.owner.get_job(job.id).status == "completed"


@pytest.mark.slow
@pytest.mark.parametrize("status, action", [
    ("queued", None), ("failed", "document.job.retry"), ("paused", "document.batch.resume")])
def test_a_model_on_this_computer_reads_an_earlier_upload_without_asking(library, status, action):
    library.read_with("local", "Here")
    job = earlier(library, status=status)
    if action:
        control(library, action, job.id if action == "document.job.retry" else job.batch_id)
    run(library)
    assert library.owner.get_job(job.id).status == "completed" and library.received
    assert row(library, job.batch_id)["status"] == "completed"


def reading(library, box, kind):
    """Two documents a model on this computer may read, queued now or by an earlier Row-Bot."""
    library.read_with("local", "Near box", box.near_url)
    if kind == "earlier":
        batch = library.owner.create_batch()
        for number in range(2):
            job = library.owner.create_staging_job(batch, number, f"{number}.txt")
            source = Path(job.staged_path)
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(b"The words of document %d. " % number * 5)
            library.owner.complete_staging(job.id, hashlib.sha256(source.read_bytes()).hexdigest(),
                                           source.stat().st_size, source)
        library.owner.finish_batch_staging(batch)
        return batch
    contents = [b"The words of document %d. " % number * 5 for number in range(2)]
    _, command = upload_review(library.client, library.headers, [
        {"name": f"{number}.txt", "size_bytes": len(data)} for number, data in enumerate(contents)])
    batch = upload_send(library.client, library.headers, command, contents).json()["batch_id"]
    start(library, batch, asks=False)
    return batch


def going_on(library, box, kind, way, restart, change):
    """Takes *way* back to reading, with *change* made before it goes on. The batch, as it is named now."""
    batch = reading(library, box, kind)
    first, _ = library.owner.list_jobs(batch)
    if way != "restart":
        library.owner.adopt_earlier_batches()  # As a start does; a restart does it itself.
    current = lambda: library.owner.get_job(first.id).batch_id  # noqa: E731
    if way == "meanwhile":
        box.meanwhile = change
        worker = jobs.DocumentSupervisor(library.owner)
        worker.start()  # The real loop, which decides what a refused document means for the rest.
        try:
            wait_until(lambda: library.owner.get_batch(current()).status not in {"queued", "running"})
        finally:
            worker.stop()
            worker._thread.join(30)
        return current()
    library.owner.claim_next("synthetic-worker")
    if way == "restart":
        library.owner.mark_searchable(first.id)
        library.owner.claim_next("synthetic-worker")  # Being read when Row-Bot closes.
        change()
        restart()
        jobs._supervisor.stop()
        jobs._supervisor._thread.join(30)
        return current()
    if way == "retry":
        library.owner.mark_failed(first.id, "synthetic", "synthetic", stage="parse")
    library.owner.pause_batch(current())
    if way == "resume":
        library.owner.recover_unfinished()
    library.owner.release_lease("synthetic-worker")
    change()
    control(library, *(("document.job.retry", first.id) if way == "retry" else ("document.batch.resume", current())))
    run(library)
    return current()


def wait_until(done, seconds=60):
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "still going on"
        time.sleep(0.05)


WAYS = ("retry", "resume", "meanwhile", "restart")


@pytest.mark.parametrize("kind", ["earlier", "uploaded"])
@pytest.mark.parametrize("way", [
    way if way != "meanwhile" else pytest.param(way, marks=pytest.mark.slow) for way in WAYS])
def test_a_model_elsewhere_gets_nothing_however_reading_goes_on(library, box, restart, way, kind):
    batch = going_on(library, box, kind, way, restart, lambda: library.read_with("remote"))

    assert not library.received
    assert len(box.near) == (1 if way == "meanwhile" else 0), "nothing after the change"
    waiting = row(library, batch)
    assert (waiting["status"], waiting["sends_to"]) == ("paused", "Far box")
    assert waiting["reason"] in {"asks", "changed", "restarted"}
    assert not {"failed", "cancelled"} & {job.status for job in library.owner.list_jobs(batch)}
    assert len(library.owner.list_jobs(batch)) == 2
    assert all(Path(job.staged_path).is_file() for job in library.owner.list_jobs(batch)), "nothing is lost"
    assert start(library, batch, asks=True)["chat"]["connection"] == "Far box"
    assert not library.received


@pytest.mark.slow
@pytest.mark.parametrize("kind", ["earlier", "uploaded"])
@pytest.mark.parametrize("way", ["retry", "resume", "meanwhile"])
def test_a_model_on_this_computer_goes_on_without_asking(library, box, restart, way, kind):
    batch = going_on(library, box, kind, way, restart, lambda: None)
    assert row(library, batch)["status"] == "completed"
    assert box.near and not library.received


@pytest.mark.slow
def test_what_else_went_wrong_as_a_go_ahead_ended_is_in_the_log(library, box, restart, monkeypatch, caplog):
    def breaks(*_args, **_kwargs):
        library.read_with("remote")
        raise RuntimeError("the words of document 0, for https://far.example")

    monkeypatch.setattr(jobs.DocumentSupervisor, "_process_job", breaks)
    with caplog.at_level("INFO", logger=jobs.logger.name):
        batch = going_on(library, box, "uploaded", "meanwhile", restart, lambda: None)
    first, _ = library.owner.list_jobs(batch)
    lines = [record.getMessage() for record in caplog.records]
    assert any(first.id in line and "RuntimeError" in line for line in lines)
    assert not [line for line in lines if "words of document" in line or "far.example" in line]


def test_the_model_changed_since_a_batch_started(library):
    library.read_with("local", "Here")
    batch = uploaded(library)
    start(library, batch, asks=False)
    library.read_with("remote")
    assert nothing_sent(library)
    waiting = row(library, batch)
    assert (waiting["reason"], waiting["sends_to"]) == ("changed", "Far box")
    start(library, batch, asks=True)
    assert not library.received


def read_in_full(library, box, kind):
    """A batch a model on this computer read, whose last step is left: search over what it learned."""
    batch = reading(library, box, kind)
    first, _ = library.owner.list_jobs(batch)
    library.owner.adopt_earlier_batches()
    worker = jobs.DocumentSupervisor(library.owner)
    while (job := library.owner.claim_next("synthetic-worker")) is not None:
        worker._process_job(job)
    library.owner.release_lease("synthetic-worker")
    assert {job.status for job in library.owner.list_jobs(library.owner.get_job(first.id).batch_id)} == {"completed"}
    return library.owner.get_job(first.id).batch_id


def last_step(library, monkeypatch, change, during):
    """The last step as the worker does it, with *change* made before it or in the middle of it."""
    from row_bot import knowledge_graph

    real = knowledge_graph.repair_projections

    def repair(**options):
        monkeypatch.setattr(knowledge_graph, "repair_projections", real)
        change()
        return real(**options)

    if during:
        monkeypatch.setattr(knowledge_graph, "repair_projections", repair)
    else:
        change()
    worker = jobs.DocumentSupervisor(library.owner)
    for _ in range(3):  # As often as the worker looks again.
        assert library.owner.claim_next("synthetic-worker") is None
        worker._finalize_ready_batches()
    library.owner.release_lease("synthetic-worker")


@pytest.mark.slow
@pytest.mark.parametrize("kind", ["earlier", "uploaded"])
@pytest.mark.parametrize("during", [False, True])
def test_documents_read_in_full_are_finished_though_the_model_changed(library, box, monkeypatch, kind, during):
    batch = read_in_full(library, box, kind)
    last_step(library, monkeypatch, lambda: library.read_with("remote"), during)
    assert (row(library, batch)["status"], row(library, batch)["reason"]) == ("completed", None)
    assert not library.received


@pytest.mark.parametrize("kind", ["earlier", "uploaded"])
@pytest.mark.parametrize("during", [False, True])
def test_a_search_model_elsewhere_still_asks_before_the_last_step(library, box, monkeypatch, kind, during):
    """What a document taught goes to the search model: with that one elsewhere it waits, and names only that one."""
    batch = read_in_full(library, box, kind)
    before = len(library.providers["embed"])

    def change():
        library.read_with("remote")
        library.providers["config"].update(provider="cloud")

    last_step(library, monkeypatch, change, during)
    waiting = row(library, batch)
    assert (waiting["status"], waiting["sends_to"]) == ("paused", "OpenAI API")
    assert waiting["reason"] in {"asks", "changed", "approval"}
    assert len(library.providers["embed"]) == before and not library.received


def test_a_stopped_batch_with_nothing_left_to_read_names_nobody_and_goes_on(library, box):
    """As an earlier Row-Bot left it. The person's own pause stays."""
    batch = read_in_full(library, box, "uploaded")
    control(library, "document.batch.pause", batch)
    run(library)
    assert row(library, batch)["status"] == "paused"
    control(library, "document.batch.resume", batch)
    library.owner.stop_batch(batch, "asks")
    library.read_with("remote")
    waiting = row(library, batch)
    assert (waiting["status"], waiting["sends_to"]) == ("paused", None)
    run(library)
    assert row(library, batch)["status"] == "completed" and not library.received


@pytest.mark.slow
def test_documents_read_in_full_are_finished_after_a_restart(library, box, restart):
    batch = read_in_full(library, box, "uploaded")
    library.read_with("remote")
    restart()
    wait_until(lambda: row(library, batch)["status"] == "completed", seconds=30)
    assert not library.received


@pytest.mark.parametrize("kind", ["earlier", "uploaded"])
def test_without_a_model_a_waiting_document_says_so_and_names_nobody(library, kind):
    from row_bot.application import client_monitor
    from row_bot.application.document_processing import who_gets_documents
    from row_bot.providers.saved_model_settings import update_saved_model_settings

    if kind == "uploaded":
        batch = uploaded(library)
        start(library, batch, asks=True)
    update_saved_model_settings(lambda current: {key: value for key, value in current.items() if key != "model"})
    if kind == "earlier":
        job = earlier(library, status="failed")
        control(library, "document.job.retry", job.id)
        batch = job.batch_id
    assert nothing_sent(library)
    waiting = row(library, batch)
    assert (waiting["status"], waiting["reason"], waiting["sends_to"]) == ("paused", "no_model", None)
    assert who_gets_documents() == "" and client_monitor._document_problems() == []

    library.read_with("remote")  # Chosen now: its name is asked about, as always.
    waiting = row(library, batch)
    assert waiting["reason"] in {"asks", "approval", "changed"} and waiting["sends_to"] == "Far box"
    start(library, batch, asks=kind == "earlier")
    assert not library.received


def test_a_yes_is_for_the_document_and_the_model_and_its_address(library, box):
    batch = uploaded(library)
    start(library, batch, asks=True)
    assert not library.received
    library.owner.pause_batch(batch)

    def asks():
        return reviewed(library.client, library.headers, SETTINGS_PROCESSING_SCOPE, batch)[0]["asks"]

    assert asks() is False, "said yes already"
    library.read_with("remote", url=box.url.replace("127.0.0.1", "localhost"))
    assert asks() is True, "the same name at another address"
    library.read_with("remote", "Other box")
    assert asks() is True


def test_a_yes_for_one_document_is_none_for_another(library):
    start(library, uploaded(library), asks=True)
    other = uploaded(library, "other.txt", b"Another document's own words")
    assert reviewed(library.client, library.headers, SETTINGS_PROCESSING_SCOPE, other)[0]["asks"] is True


def test_the_same_file_added_again_keeps_its_yes_until_it_is_removed(library):
    batch = uploaded(library)
    start(library, batch, asks=True)
    library.owner.cancel_batch(batch)
    again = uploaded(library)
    assert reviewed(library.client, library.headers, SETTINGS_PROCESSING_SCOPE, again)[0]["asks"] is False
    (job,) = library.owner.list_jobs(batch)
    library.owner.begin_removal(job.id, {}, {"status": "partial"}, removal_id=uuid4().hex)
    assert reviewed(library.client, library.headers, SETTINGS_PROCESSING_SCOPE, again)[0]["asks"] is True


@pytest.mark.slow
def test_retrying_what_was_agreed_goes_on(library):
    batch = uploaded(library)
    start(library, batch, asks=True)
    (job,) = library.owner.list_jobs(batch)
    library.owner.claim_next("synthetic-worker")
    library.owner.mark_failed(job.id, "synthetic", "synthetic", stage="parse")
    library.owner.release_lease("synthetic-worker")
    control(library, "document.job.retry", job.id)
    run(library)
    assert TEXT.decode().strip() in library.received[0]
    assert library.owner.get_job(job.id).status == "completed"


def test_after_a_restart_only_a_changed_model_asks(library, restart):
    batch = uploaded(library)
    start(library, batch, asks=True)
    restart()
    waiting = row(library, batch)
    assert (waiting["status"], waiting["reason"], waiting["sends_to"]) == ("paused", "restarted", "Far box")
    assert not library.received
    review, _ = reviewed(library.client, library.headers, SETTINGS_PROCESSING_SCOPE, batch)
    assert review["asks"] is False


def test_an_upgrade_asks_once_for_the_documents_that_waited(library, restart, monkeypatch):
    from row_bot import notifications
    told = []
    monkeypatch.setattr(notifications, "notify", lambda title, words, **_kwargs: told.append(words))
    _, job = queued(library.queue)

    again = restart()

    batch = again.get_job(job.id).batch_id
    waiting = row(library, batch)
    assert (waiting["reason"], waiting["sends_to"]) == ("asks", "Far box")
    assert len(told) == 1 and "sends them to Far box" in told[0]
    from row_bot.application import client_monitor
    (need,) = [item for item in client_monitor.read_attention(include_update=False)["problems"] if item["id"] == "documents"]
    assert need["title"] == "example.txt waits for you"
    assert need["detail"] == "Reading it sends its text to Far box."
    restart()
    assert len(told) == 1 and not library.received


def test_a_search_model_elsewhere_asks_too(library, monkeypatch):
    from row_bot import memory_switch
    library.read_with("local", "Here")
    library.providers["config"].update(provider="cloud")
    monkeypatch.setattr(memory_switch, "memory_on", lambda: False)
    job = earlier(library)
    assert nothing_sent(library)
    assert row(library, job.batch_id)["sends_to"] == "OpenAI API"
    review = start(library, job.batch_id, asks=True)
    assert review["depth"] == "search" and review["embedding"]["execution_location"] == "remote"
    assert not library.providers["embed"] and not library.received


def test_only_searchable_is_never_turned_into_a_read_by_going_on(library):
    library.read_with("local", "Here")
    batch = uploaded(library)
    review, command = reviewed(library.client, library.headers, SETTINGS_PROCESSING_SCOPE, batch)
    assert review["asks"] is False
    queue_row = row(library, batch)
    search = library.client.post(
        f"/api/v1/conversations/{SETTINGS_PROCESSING_SCOPE}/documents/processing/review", headers=library.headers,
        json={"batch_id": batch, "revision": queue_row["revision"], "depth": "search"}).json()
    command["payload"].update(revision=search["revision"], review_id=search["review_id"], depth="search")
    assert send(library.client, library.headers, SETTINGS_PROCESSING_SCOPE, command).status_code == 200
    library.owner.pause_batch(batch)
    assert reviewed(library.client, library.headers, SETTINGS_PROCESSING_SCOPE, batch)[0]["asks"] is True


def test_documents_read_by_name_never_reach_a_model_elsewhere(library, tmp_path, monkeypatch):
    from row_bot import document_extraction, documents
    source = tmp_path / "notes.txt"
    source.write_bytes(TEXT)
    assert document_extraction.extract_from_document(str(source), "notes.txt")["status"] != "completed"
    library.providers["config"].update(provider="cloud")
    source.write_bytes(b"Other words. " * 9)
    monkeypatch.setattr(documents, "get_embedding_config", lambda: dict(library.providers["config"]))
    with pytest.raises(PermissionError):
        documents.load_and_vectorize_document(str(source))
    assert not library.received and not library.providers["embed"]


def test_a_big_earlier_upload_is_asked_about_in_parts(library, monkeypatch):
    monkeypatch.setattr(jobs, "MAX_REVIEWED_DOCUMENTS", 2)
    batch = library.owner.create_batch()
    for number in range(5):
        job = library.owner.create_staging_job(batch, number, f"{number}.txt")
        source = Path(job.staged_path)
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"words %d" % number)
        library.owner.complete_staging(job.id, hashlib.sha256(source.read_bytes()).hexdigest(), source.stat().st_size, source)
    library.owner.finish_batch_staging(batch)
    assert library.owner.adopt_earlier_batches() == 3
    assert library.owner.adopt_earlier_batches() == 0
    items = page(library.client, library.headers)["items"]
    assert sorted(item["document_count"] for item in items) == [1, 2, 2]
    assert nothing_sent(library)
