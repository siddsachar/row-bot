"""Documents added in the app, looked at again after Row-Bot restarts."""
# ruff: noqa: F811 -- shared isolated application/job fixtures.
from __future__ import annotations

from pathlib import Path

import pytest

from row_bot import document_jobs as jobs
from row_bot.application.document_processing import SETTINGS_PROCESSING_SCOPE
from tests.subsystem.client_protocol.test_document_processing_api import (  # noqa: F401
    providers,
    reviewed,
    send,
)
from tests.subsystem.client_protocol.test_document_queue_api import (  # noqa: F401
    completed,
    isolated_queue_environment,
    queue,
    reviewed as control_reviewed,
)
from tests.subsystem.client_protocol.test_document_upload_api import (  # noqa: F401
    fake_disk_capacity,
    reviewed as upload_review,
    send as upload_send,
)
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]
_START_SUPERVISOR = jobs.ensure_document_supervisor  # The providers fixture replaces it.


@pytest.fixture(params=["cloud", "local"])
def search_model(request, providers, monkeypatch):
    """Both kinds of search model, each a stand-in: nothing is loaded and nothing is called."""
    if request.param == "local":
        from row_bot import embedding_config, embedding_providers

        providers["config"].update(provider="local", local_model="qwen3-0.6b", dimension=1536)
        monkeypatch.setitem(embedding_config.LOCAL_MODELS["qwen3-0.6b"], "dimension", 1536)
        monkeypatch.setattr(embedding_providers, "_cached_snapshot", lambda _model: "synthetic-cache")
    return request.param


@pytest.fixture
def restart(monkeypatch):
    """Row-Bot closes and starts again: a new queue service, opened by start-up's own step."""
    started = []

    def stop():
        if started:
            started[-1].stop()
            started[-1]._thread.join(10)
            assert not started[-1].running

    def again():
        stop()
        monkeypatch.setattr(jobs, "ensure_document_supervisor", _START_SUPERVISOR)
        monkeypatch.setattr(jobs, "_supervisor", None)
        assert jobs.open_document_queue()
        started.append(jobs._supervisor)
        return jobs._supervisor.service

    yield again
    stop()


def work(owner):
    """The queue's worker itself: it reads, searches and learns from each document, with stand-in models."""
    worker = jobs.DocumentSupervisor(owner)
    while (job := owner.claim_next("synthetic-worker")) is not None:
        worker._process_job(job)
    worker._finalize_ready_batches()


def finish(owner):
    """The steps that are saved, without the reading and learning between them."""
    while (job := owner.claim_next("synthetic-worker")) is not None:
        (owner.mark_searchable if job.status == "indexing" else owner.mark_completed)(job.id)
    owner.finalize_batch(owner.list_jobs()[0].batch_id)


def add(client, owner, names, through=finish):
    """Documents added in the app: uploaded, Process pressed, and taken through to the end."""
    _, headers = bootstrap(client)
    contents = [f"synthetic contents of {name}".encode() for name in names]
    _, upload = upload_review(client, headers, [
        {"name": name, "size_bytes": len(data)} for name, data in zip(names, contents)])
    sent = upload_send(client, headers, upload, contents)
    assert sent.status_code == 200, sent.text
    batch = sent.json()["batch_id"]
    _, command = reviewed(client, headers, SETTINGS_PROCESSING_SCOPE, batch)
    result = send(client, headers, SETTINGS_PROCESSING_SCOPE, command)
    assert result.status_code == 200 and result.json()["processing"] == "admitted", result.text
    through(owner)
    owner.release_lease("synthetic-worker")
    return batch


def seen(client, batch):
    """What the app shows: the Documents page, its counts by status, and the upload queue."""
    _, headers = bootstrap(client)

    def read(path, **params):
        response = client.get("/api/v1" + path, headers=headers, params=params)
        assert response.status_code == 200, response.text
        return response.json()

    catalog = read("/knowledge/documents")
    upload = next(item for item in read("/documents/queue")["items"] if item["id"] == batch)
    return {
        "documents": {item["name"]: (item["status"], item["error_code"]) for item in catalog["items"]},
        "failed": read("/knowledge/documents", status="failed")["total"],
        "completed": read("/knowledge/documents", status="completed")["total"],
        "upload": (upload["status"], upload["failed_count"]),
        "jobs": {item["name"]: item["status"] for item in read("/documents/queue", kind="jobs")["items"]},
    }


def finished(*names):
    return {
        "documents": {name: ("completed", None) for name in names},
        "failed": 0, "completed": len(names), "upload": ("completed", 0),
        "jobs": {name: "completed" for name in names},
    }


@pytest.fixture
def library(service, queue, providers, reload_for_data_dir):
    from row_bot.providers.saved_model_settings import update_saved_model_settings

    reload_for_data_dir(None, "row_bot.knowledge_graph")
    update_saved_model_settings(lambda current: {**current, "model": "model:openai:gpt-4o-mini"})
    with _client(service) as client:
        yield client, queue.service


@pytest.mark.slow  # The whole way a document goes, for both kinds of search model.
def test_documents_stay_added_after_every_restart(search_model, library, providers, restart):
    client, owner = library
    batch = add(client, owner, ["one.txt", "two.txt"], through=work)
    assert providers["embed"] and providers["chat"]
    assert seen(client, batch) == finished("one.txt", "two.txt")
    before, rows = {key: len(providers[key]) for key in ("embed", "chat", "factory")}, owner.list_jobs(batch)

    for _ in range(2):
        again = restart()
        assert seen(client, batch) == finished("one.txt", "two.txt")
        assert again.list_jobs(batch) == rows, "a finished document isn't written again"
    assert {key: len(providers[key]) for key in before} == before


def earlier_version_marked(owner, *job_ids):
    """What a start of 5.5.1 wrote over a finished document."""
    with owner._connect() as conn:
        for job_id in job_ids:
            conn.execute(
                "UPDATE document_jobs SET status='failed',stage='finalize',error_code='finalization_incomplete',"
                "error_message='Document processing requires current reviewed policy',updated_at=? WHERE id=?",
                (jobs.utc_now(), job_id))
        conn.commit()
    conn.close()


def test_documents_an_earlier_version_marked_as_failed_are_put_right(library, providers, restart):
    client, owner = library
    batch = add(client, owner, ["one.txt", "two.txt"])
    rows = owner.list_jobs(batch)
    earlier_version_marked(owner, *(row.id for row in rows))
    # Try again on one of them, as the page offered, left its upload "with errors".
    _, headers = bootstrap(client)
    _, retry = control_reviewed(client, headers, "document.job.retry", rows[0].id)
    completed(client, headers, retry)
    assert seen(client, batch)["upload"] == ("completed_with_errors", 1)
    before = {key: len(providers[key]) for key in ("embed", "chat", "factory")}

    again = restart()

    assert seen(client, batch) == finished("one.txt", "two.txt")
    assert again.get_job(rows[1].id) == rows[1], "as it was before the restart that marked it"
    assert {key: len(providers[key]) for key in before} == before


@pytest.mark.parametrize("marked", [False, True])
@pytest.mark.parametrize("problem", ["missing", "changed"])
def test_a_document_whose_file_is_gone_or_changed_stays_failed(library, restart, problem, marked):
    client, owner = library
    batch = add(client, owner, ["one.txt", "two.txt"])
    good, bad = owner.list_jobs(batch)
    if marked:
        earlier_version_marked(owner, good.id, bad.id)
    source = Path(bad.staged_path)
    if problem == "missing":
        source.unlink()
    else:
        source.write_bytes(b"Other bytes than the ones that were added")

    for _ in range(2):
        restart()
        view = seen(client, batch)
        assert view["documents"] == {good.original_name: ("completed", None),
                                     bad.original_name: ("failed", "finalization_incomplete")}
        assert (view["completed"], view["failed"]) == (1, 1)


def test_a_document_that_really_failed_stays_failed(library, restart):
    client, owner = library
    batch = add(client, owner, ["one.txt", "two.txt"])
    _, other = owner.list_jobs(batch)
    with owner._connect() as conn:
        conn.execute("UPDATE document_jobs SET status='failed',stage='knowledge_map',"
                     "error_code='knowledge_map_failed' WHERE id=?", (other.id,))
        conn.commit()
    conn.close()

    restart()

    assert seen(client, batch)["documents"][other.original_name] == ("failed", "knowledge_map_failed")


def test_a_document_still_being_finished_asks_for_process_again(library, restart):
    """The approval of one run never carries over to the next."""
    client, owner = library
    batch = add(client, owner, ["one.txt"])
    (job,) = owner.list_jobs(batch)
    with owner._connect() as conn:
        conn.execute("UPDATE document_jobs SET status='extracting',stage='knowledge_map',completed_at='' WHERE id=?", (job.id,))
        conn.execute("UPDATE document_records SET completed_at='' WHERE document_id=?", (job.id,))
        conn.execute("UPDATE document_batches SET status='running' WHERE id=?", (batch,))
        conn.commit()
    conn.close()

    again = restart()

    assert again.claim_next("another-worker") is None
    with pytest.raises(jobs.DocumentJobError, match="reviewed policy"):
        again.processing_admission(batch)
    assert again.get_job(job.id).status == "searchable"
