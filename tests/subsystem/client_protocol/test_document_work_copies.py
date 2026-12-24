"""R11: a finished document keeps no processing copy, and everything after it works from what is kept.

Processing takes a copy of the saved source into ``work/<job>`` to parse, and builds the index there before
publishing it. Once the document is completed (a final state: no job leaves it), that folder goes. What stays
is the saved source, the searchable record and the published index; search, restarts and removal use those.
"""
# ruff: noqa: F811 -- shared isolated application/job fixtures.
from __future__ import annotations

import pytest

from row_bot import document_index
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
from tests.subsystem.client_protocol.test_documents_after_restart import (  # noqa: F401
    add,
    earlier_version_marked,
    finish,
    finished,
    library,
    restart,
    seen,
    work,
)
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def published(job_id: str) -> bool:
    from row_bot import documents

    manifest = document_index.read_corpus_manifest(documents.DOCUMENT_INDEX_DIR)
    return job_id in {entry["document_id"] for entry in manifest["documents"]}


@pytest.mark.slow  # The whole way a document goes, and a restart.
def test_a_finished_document_keeps_no_processing_copy_and_stays_found_after_a_restart(library, restart):
    client, owner = library
    batch = add(client, owner, ["garden-notes.txt"], through=work)
    (job,) = owner.list_jobs(batch)
    assert job.status == "completed"
    assert not (owner.work_root / job.id).exists(), "the copy processing took is gone"
    # What stays: the saved source, and the published index that search reads.
    assert (owner.completed_root / job.id / job.stored_name).is_file()
    assert published(job.id)
    # Start-up checks every finished document against what is kept: it stays finished, and found.
    restart()
    assert seen(client, batch) == finished("garden-notes.txt")
    assert published(job.id)


# Deleting Row-Bot's own files: its guards stay in the pull request lane.
def test_only_a_completed_document_with_its_record_loses_its_processing_folder(library):
    client, owner = library
    batch = add(client, owner, ["kept.txt", "failed.txt"])
    kept, failed = sorted(owner.list_jobs(batch), key=lambda job: job.original_name)
    for job in (kept, failed):
        folder = owner.work_root / job.id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"source-{job.content_sha256}.txt").write_bytes(b"synthetic")
    # A job that failed keeps its folder for its retry; an unknown one is left alone.
    earlier_version_marked(owner, failed.id)
    assert owner.drop_finished_work(failed.id) is False
    assert (owner.work_root / failed.id).is_dir()
    assert owner.drop_finished_work("no-such-job") is False

    assert owner.drop_finished_work(kept.id) is True
    assert not (owner.work_root / kept.id).exists()
    assert (owner.completed_root / kept.id / kept.stored_name).is_file()
    # Nothing outside its own folder is touched, and asking again is harmless.
    assert (owner.work_root / failed.id).is_dir()
    assert owner.drop_finished_work(kept.id) is True


def test_a_document_being_removed_keeps_its_folder_for_the_removal(library, monkeypatch):
    client, owner = library
    batch = add(client, owner, ["leaving.txt"])
    (job,) = owner.list_jobs(batch)
    folder = owner.work_root / job.id
    folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(owner, "latest_removal", lambda job_id: {"removal_id": "synthetic"})
    assert owner.drop_finished_work(job.id) is False
    assert folder.is_dir()


@pytest.mark.slow  # The whole way a document goes, then a rebuild of search.
def test_rebuilding_search_works_without_any_processing_copy(library, tmp_path, monkeypatch):
    """A new search model rebuilds search from the vault's copies of each document, never from ``work``.

    The vault's copy is taken from the saved source (``extract_document_job``), so it is put here from the
    kept source the same way, after processing has finished and left no ``work`` folder.
    """
    import shutil

    import row_bot.documents as documents
    import row_bot.wiki_vault as wiki_vault
    from tests.subsystem.knowledge_graph.test_document_index_shards import FakeEmbeddings

    client, owner = library
    batch = add(client, owner, ["field-guide.txt"], through=work)
    (job,) = owner.list_jobs(batch)
    assert job.status == "completed" and not (owner.work_root / job.id).exists()
    wiki_vault.set_vault_path(str(tmp_path / "vault"))
    wiki_vault.set_enabled(True)
    raw = tmp_path / "vault" / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(owner.completed_root / job.id / job.stored_name, raw / job.stored_name)

    monkeypatch.setattr(documents, "get_embedding_model", lambda config=None: FakeEmbeddings())
    assert documents.rebuild_vector_store_from_vault() == 1
    manifest = document_index.read_corpus_manifest(documents.DOCUMENT_INDEX_DIR)
    assert len(manifest["documents"]) == 1
