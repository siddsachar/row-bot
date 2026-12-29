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
    """A new search model rebuilds search from the vault's copies of each document, never from ``work``."""
    import row_bot.documents as documents
    import row_bot.wiki_vault as wiki_vault
    from tests.subsystem.knowledge_graph.test_document_index_shards import FakeEmbeddings

    monkeypatch.setattr(wiki_vault, "_CONFIG_PATH", tmp_path / "wiki_config.json")  # Its own, not every test's.
    wiki_vault.set_vault_path(str(tmp_path / "vault"))
    wiki_vault.set_enabled(True)
    monkeypatch.setattr(wiki_vault, "is_enabled", lambda: True)  # The providers fixture keeps it off.
    client, owner = library
    for name, value in (("DATA_DIR", owner.data_dir), ("VECTOR_STORE_DIR", owner.data_dir / "vector_store"),
                        ("PROCESSED_FILES_PATH", owner.data_dir / "processed_files.json")):
        monkeypatch.setattr(documents, name, value)  # An earlier test may have bound them to its own folder.
    batch = add(client, owner, ["field-guide.txt"], through=work)
    (job,) = owner.list_jobs(batch)
    assert job.status == "completed" and not (owner.work_root / job.id).exists()
    assert (tmp_path / "vault" / "raw" / job.stored_name).is_file()

    monkeypatch.setattr(documents, "get_embedding_model", lambda config=None: FakeEmbeddings())
    assert documents.rebuild_vector_store_from_vault() == 1
    manifest = document_index.read_corpus_manifest(documents.DOCUMENT_INDEX_DIR)
    assert len(manifest["documents"]) == 1


class _StandInLoader:
    """Any document type's parser, standing in: its bytes as one page of text."""

    def __init__(self, path: str) -> None:
        self.path = path

    def lazy_load(self):
        from langchain_core.documents import Document

        from pathlib import Path

        yield Document(page_content=Path(self.path).read_bytes().decode("latin-1"), metadata={"page": 0})


@pytest.fixture
def any_type(monkeypatch):
    from row_bot.documents import DocumentLoader

    for extension in list(DocumentLoader.supported_file_types):
        monkeypatch.setitem(DocumentLoader.supported_file_types, extension, _StandInLoader)
    return sorted(set(DocumentLoader.supported_file_types) - {".doc"})  # Refused at upload (H1).


@pytest.mark.slow  # Each type the whole way, with the vault off and on.
@pytest.mark.parametrize("vault", ["off", "on"])
def test_every_type_of_document_keeps_its_source_whole_before_its_processing_copy_goes(
        library, any_type, vault, tmp_path, monkeypatch):
    """Every document reaches ``work`` the same way, by the Documents upload, whatever its type. Before the copy
    goes, the document's saved copy is whole, and with the vault on so is the vault's copy."""
    import hashlib

    import row_bot.wiki_vault as wiki_vault

    if vault == "on":
        monkeypatch.setattr(wiki_vault, "_CONFIG_PATH", tmp_path / "wiki_config.json")  # Its own, not every test's.
        wiki_vault.set_vault_path(str(tmp_path / "vault"))
        wiki_vault.set_enabled(True)
        monkeypatch.setattr(wiki_vault, "is_enabled", lambda: True)  # The providers fixture keeps it off.
    client, owner = library
    names = [f"kind{extension}" for extension in any_type]
    batch = add(client, owner, names, through=work)
    for job in owner.list_jobs(batch):
        assert job.status == "completed", job.original_name
        saved = owner.completed_root / job.id / job.stored_name
        assert hashlib.sha256(saved.read_bytes()).hexdigest() == job.content_sha256
        if vault == "on":
            raw = tmp_path / "vault" / "raw" / job.stored_name
            assert hashlib.sha256(raw.read_bytes()).hexdigest() == job.content_sha256
        assert not (owner.work_root / job.id).exists(), job.original_name


@pytest.mark.parametrize("damage", ["missing", "changed"])
def test_a_processing_copy_stays_while_the_kept_source_isnt_whole(library, damage):
    client, owner = library
    (job,) = owner.list_jobs(add(client, owner, ["atlas.txt"]))
    folder = owner.work_root / job.id
    folder.mkdir(parents=True, exist_ok=True)
    saved = owner.completed_root / job.id / job.stored_name
    if damage == "missing":
        saved.unlink()
    else:
        saved.write_bytes(b"x" * job.size_bytes)  # Same size, other bytes.
    assert owner.drop_finished_work(job.id) is False
    assert folder.is_dir()


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """The wiki vault, on, in a folder of its own."""
    import row_bot.wiki_vault as wiki_vault

    monkeypatch.setattr(wiki_vault, "_CONFIG_PATH", tmp_path / "wiki_config.json")
    wiki_vault.set_vault_path(str(tmp_path / "vault"))
    wiki_vault.set_enabled(True)
    monkeypatch.setattr(wiki_vault, "is_enabled", lambda: True)  # The providers fixture keeps it off.
    return wiki_vault


def test_a_document_only_made_searchable_keeps_no_processing_folder_with_the_vault_on(library, vault):
    """The vault gets no copy of it. A folder an earlier version left for want of one shows in Storage."""
    from row_bot import document_copies

    client, owner = library
    (job,) = owner.list_jobs(add(client, owner, ["only-searchable.txt"]))
    folder = owner.work_root / job.id
    folder.mkdir(parents=True)
    (folder / f"source-{job.content_sha256}.txt").write_bytes(b"synthetic")
    assert not (vault.get_vault_path() / "raw" / job.stored_name).exists()
    assert [(copy.kind, copy.path) for copy in document_copies.found()] == [("finished", folder)]

    assert owner.drop_finished_work(job.id) is True

    assert not folder.exists() and not document_copies.found()
    assert (owner.completed_root / job.id / job.stored_name).is_file(), "the document itself stays"


def test_an_article_waiting_in_the_vault_holds_no_document_up(library, vault, monkeypatch):
    """An edit of the person's own waits in the vault beside Row-Bot's newer text; the document is finished."""
    import row_bot.knowledge_graph as kg
    from row_bot import document_jobs

    memory = kg.save_entity("person", "Bram", "Bram repairs the club's boats every winter in the old shed.")
    article = vault.export_entity(memory)
    edited = article.read_text(encoding="utf-8") + "\nMy own line.\n"
    article.write_text(edited, encoding="utf-8")
    kg.update_entity(memory["id"], "Bram repairs the club's boats every winter, now in the new shed by the pier.")
    told = []
    monkeypatch.setattr(document_jobs, "_notify_batch_complete", lambda _service, batch: told.append(batch.status))
    client, owner = library

    def through(owner):
        finish_steps(owner)
        document_jobs.DocumentSupervisor(owner)._finalize_ready_batches()

    batch = add(client, owner, ["boiler.txt"], through=through)

    assert owner.get_batch(batch).status == "completed" and told == ["completed"]
    assert article.read_text(encoding="utf-8") == edited, "the person's edit is as it was"
    assert not kg.repair_projections()["complete"], "and Row-Bot's newer text still waits beside it"


def finish_steps(owner) -> None:
    while (job := owner.claim_next("synthetic-worker")) is not None:
        (owner.mark_searchable if job.status == "indexing" else owner.mark_completed)(job.id)


def _link(link, target) -> None:
    import os

    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


@pytest.mark.parametrize("where", ["inside", "itself"])
def test_a_link_in_or_as_the_processing_folder_is_never_followed(library, tmp_path, where):
    """A junction (Windows) or symlink planted in ``work/<job>``, or standing for it, pointing at a folder outside:
    nothing is deleted, and the outside folder is untouched."""
    client, owner = library
    (job,) = owner.list_jobs(add(client, owner, ["map.txt"]))
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "theirs.txt").write_text("keep", encoding="utf-8")
    folder = owner.work_root / job.id
    folder.parent.mkdir(parents=True, exist_ok=True)
    if where == "inside":
        folder.mkdir()
        _link(folder / "index", outside)
    else:
        _link(folder, outside)
    assert owner.drop_finished_work(job.id) is False
    assert (outside / "theirs.txt").read_text(encoding="utf-8") == "keep"
    assert folder.exists()


def test_a_backup_made_after_the_copy_went_holds_no_processing_folder(library, tmp_path):
    """Export: Settings › Data › Back up writes the data folder into a zip, leaving out ``document_ingestion``
    (``profile_restore.LOCAL_ENTRIES``): it never read the processing copy, and works the same once it's gone."""
    import zipfile

    from row_bot.application import profile_backup
    from row_bot.data_paths import get_row_bot_data_dir

    client, owner = library
    (job,) = owner.list_jobs(add(client, owner, ["ledger.txt"]))
    (owner.work_root / job.id).mkdir(parents=True, exist_ok=True)
    assert owner.drop_finished_work(job.id) is True
    made = profile_backup.create_backup(get_row_bot_data_dir(), tmp_path / "backups")
    with zipfile.ZipFile(made["path"]) as archive:
        members = archive.namelist()
    assert members, "a backup holds the rest of the data folder"
    assert not [name for name in members if "document_ingestion" in name]
