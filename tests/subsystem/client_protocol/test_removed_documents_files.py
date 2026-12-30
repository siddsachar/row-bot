"""A document added in the app has one file of its own, and none is left under ``document_ingestion`` once it is
removed and its 30 days are over, or its copy is deleted by hand. With the ids and folders Row-Bot itself makes."""
# ruff: noqa: F811 -- shared isolated application/job fixtures.
from __future__ import annotations

import os
from pathlib import Path
import uuid

import pytest

from row_bot import document_copies, document_jobs, documents, kept_copies, removed_copies, storage_areas
from tests.helpers.kept_copies import first_days_over
from tests.subsystem.client_protocol.test_document_processing_api import providers  # noqa: F401
from tests.subsystem.client_protocol.test_document_queue_api import (  # noqa: F401
    isolated_queue_environment,
    queue,
)
from tests.subsystem.client_protocol.test_document_upload_api import fake_disk_capacity  # noqa: F401
from tests.subsystem.client_protocol.test_documents_after_restart import (  # noqa: F401
    add,
    library,
    restart,
)
from tests.subsystem.client_protocol.test_protocol_application import service  # noqa: F401
from tests.subsystem.data.test_removed_copies import DAY, START, _sweep

# Deletes files: it stays in the pull request lane.
pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def shelf(library, monkeypatch):
    """The app's library, a clock the test moves, and a first sweep of this version that is over."""
    client, owner = library
    for name, value in (("DATA_DIR", owner.data_dir), ("VECTOR_STORE_DIR", owner.data_dir / "vector_store"),
                        ("PROCESSED_FILES_PATH", owner.data_dir / "processed_files.json")):
        monkeypatch.setattr(documents, name, value)
    clock = [START]
    monkeypatch.setattr(kept_copies, "now", lambda: clock[0])
    kept_copies.folder(kept_copies.DOCUMENT_REMOVALS).mkdir()
    return client, owner, clock


def _with_the_words(owner, name: str) -> list[Path]:
    """Every file under ``document_ingestion`` that holds the document's bytes."""
    words = f"synthetic contents of {name}".encode()

    def holds_them(path: Path) -> bool:
        try:
            return words in path.read_bytes()
        except FileNotFoundError:
            if not path.name.endswith(("-wal", "-journal")):
                raise
            return False  # SQLite took its side file away with the last connection.

    return sorted(path for path in owner.root.rglob("*")
                  if path.is_file() and path.name != "supervisor.lock"
                  and not path.name.endswith("-shm")  # Only an index of the -wal, and Windows refuses it while locked.
                  and holds_them(path))


def _homes(owner, name: str) -> set[Path]:
    """The folders they are in: a removal gives the file it keeps a second name beside it, for one that is cut short."""
    return {path.parent for path in _with_the_words(owner, name)}


def _second_name(owner, job) -> Path:
    """As every version before 5.6 left it when it finished a document."""
    folder = owner.root / "recovery_orphans" / f"finalize-{job.id}"
    folder.mkdir(parents=True)
    second = folder / f"{uuid.uuid4().hex}.source"
    os.link(owner.completed_root / job.id / job.stored_name, second)
    return second


def _kept(owner, job) -> Path:
    return owner.completed_root / job.id / job.stored_name


def _remove(job) -> str:
    result = documents.remove_document_details(job.id)
    assert result["status"] == "complete" and result["removed"], result["failures"]
    return result["removal_id"]


def test_a_finished_document_has_one_file(shelf):
    client, owner, _clock = shelf
    (job,) = owner.list_jobs(add(client, owner, ["lease.txt"]))
    assert job.id.startswith("upload_") and job.status == "completed"
    assert _with_the_words(owner, "lease.txt") == [_kept(owner, job)]
    assert document_copies.found() == []


@pytest.mark.parametrize("how", ["30 days", "delete now", "delete all", "remove all"])
def test_no_file_of_a_removed_document_is_left(shelf, how):
    client, owner, clock = shelf
    (job, other) = sorted(owner.list_jobs(add(client, owner, ["lease.txt", "other.txt"])),
                          key=lambda job: job.original_name)
    _second_name(owner, job)
    if how == "remove all":
        assert documents.clear_documents_details()["status"] == "complete"
        assert len(removed_copies.kept()) == 2
    else:
        removal_id = _remove(job)
        (copy,) = removed_copies.kept()
        assert (copy.copy_id, copy.words, copy.size) == (removal_id, "lease.txt", job.size_bytes)
        assert _homes(owner, "lease.txt") == {owner.root / "retired" / removal_id}

    if how in ("30 days", "remove all"):
        clock[0] = START + 30 * DAY - 60
        _sweep()
        assert _with_the_words(owner, "lease.txt")
        clock[0] = START + 30 * DAY
        _sweep()
    else:
        assert len(removed_copies.delete_now(removal_id if how == "delete now" else None).gone) == 1

    assert _with_the_words(owner, "lease.txt") == [] and removed_copies.kept() == []
    assert _with_the_words(owner, "other.txt") == ([] if how == "remove all" else [_kept(owner, other)])


def test_a_copy_set_aside_by_hand_goes_with_its_removed_document(shelf):
    client, owner, _clock = shelf
    (job,) = owner.list_jobs(add(client, owner, ["lease.txt"]))
    words = _kept(owner, job).read_bytes()
    work = owner.work_root / job.id
    work.mkdir(parents=True)
    (work / f"source-{job.content_sha256}.txt").write_bytes(words)
    assert len(document_copies.set_aside(now=START)) == 1
    removal_id = _remove(job)
    assert len(_homes(owner, "lease.txt")) == 2
    assert removed_copies.delete_now(removal_id).gone
    assert _with_the_words(owner, "lease.txt") == [] and document_copies.held() == []


def test_a_source_an_earlier_build_set_aside_goes_with_delete_the_copy_now(shelf):
    """Builds of 5.6 before its release moved a removed document's source to the copies set aside by hand."""
    client, owner, _clock = shelf
    (job,) = owner.list_jobs(add(client, owner, ["lease.txt"]))
    removal_id = _remove(job)
    aside = owner.root / "held" / "20261220" / "recovery" / removal_id
    aside.mkdir(parents=True)
    (aside / job.stored_name).write_bytes((owner.root / "retired" / removal_id / job.stored_name).read_bytes())
    assert removed_copies.delete_now(removal_id).gone
    assert _with_the_words(owner, "lease.txt") == []


@pytest.mark.parametrize("home", ["completed", "staging"])
def test_a_file_of_the_persons_own_in_a_documents_folder_stays(shelf, home):
    client, owner, _clock = shelf
    (job,) = owner.list_jobs(add(client, owner, ["lease.txt"]))
    theirs = owner.root / home / job.id / "my notes.txt"
    theirs.parent.mkdir(parents=True, exist_ok=True)
    theirs.write_text("mine", encoding="utf-8")
    left = theirs.with_name(job.stored_name)
    removal_id = _remove(job)
    left.write_bytes(b"synthetic contents of lease.txt")
    assert removed_copies.delete_now(removal_id).gone
    assert _with_the_words(owner, "lease.txt") == [] and theirs.read_text(encoding="utf-8") == "mine"
    _sweep()
    assert removed_copies.kept() == [], "a folder with only their file isn't a copy of the document"


@pytest.mark.parametrize("where", ["home", "held"])
def test_a_link_on_the_way_to_a_copy_is_never_followed(shelf, tmp_path, where):
    from tests.subsystem.client_protocol.test_document_work_copies import _link

    client, owner, _clock = shelf
    (job,) = owner.list_jobs(add(client, owner, ["lease.txt"]))
    removal_id = _remove(job)
    home = owner.root / "work" if where == "home" else owner.root / "held"
    inside = Path(job.id) if where == "home" else Path("20261220") / "finished" / job.id
    outside = tmp_path / "outside"
    (outside / inside).mkdir(parents=True)
    (outside / inside / "theirs.txt").write_text("keep", encoding="utf-8")
    if home.exists():
        home.rmdir()
    _link(home, outside)
    done = removed_copies.delete_now(removal_id)
    assert (outside / inside / "theirs.txt").read_text(encoding="utf-8") == "keep"
    assert (done.gone, done.left) == ([], 1)


def test_the_upload_of_a_document_that_couldnt_be_read_goes_too(shelf):
    client, owner, clock = shelf

    def unreadable(owner):
        job = owner.claim_next("synthetic-worker")
        owner.mark_failed(job.id, "parse_failed", "Synthetic parse failure", stage="parse")

    (job,) = owner.list_jobs(add(client, owner, ["lease.txt"], through=unreadable))
    assert documents.remove_document_details(job.id)["removed"]
    owner.recover_unfinished()  # A start sets the upload of what left the list aside.
    (copy,) = removed_copies.kept()
    assert (copy.size, copy.deleted_on) == (job.size_bytes, "2027-01-23") and document_copies.found() == []
    clock[0] = START + 30 * DAY
    _sweep()
    assert _with_the_words(owner, "lease.txt") == [] and removed_copies.kept() == []


def test_it_isnt_called_deleted_while_a_copy_of_it_is_left(shelf, tmp_path, monkeypatch):
    from row_bot import file_replace

    client, owner, _clock = shelf
    (job,) = owner.list_jobs(add(client, owner, ["lease.txt"]))
    removal_id = _remove(job)
    left = owner.root / "recovery_orphans" / f"work-{job.id}-20261201T101010123456"
    left.mkdir(parents=True)
    (left / "source.txt").write_bytes((owner.root / "retired" / removal_id / job.stored_name).read_bytes())
    with monkeypatch.context() as patch:
        patch.setattr(file_replace, "remove_tree", lambda path: (_ for _ in ()).throw(PermissionError(13, "held")))
        done = removed_copies.delete_now(removal_id)
    assert (done.gone, done.left) == ([], 1)
    (copy,) = removed_copies.kept()
    assert copy.copy_id == removal_id and _with_the_words(owner, "lease.txt") == [left / "source.txt"]
    _sweep()
    assert _with_the_words(owner, "lease.txt") == [] and removed_copies.kept() == []


def test_a_profile_from_5_5_2(shelf):
    """The second names go at the first start; what is left of documents removed long ago is listed for 30 days."""
    client, owner, clock = shelf
    names = ["alone.txt", "gone.txt", "here.txt", "only.txt"]
    alone, gone, here, only = sorted(owner.list_jobs(add(client, owner, names)), key=lambda job: job.original_name)
    removed = _remove(gone)
    second = owner.root / "recovery_orphans" / f"finalize-{gone.id}" / f"{uuid.uuid4().hex}.source"
    second.parent.mkdir(parents=True)
    os.link(owner.root / "retired" / removed / gone.stored_name, second)
    beside = {job.id: _second_name(owner, job) for job in (alone, here, only)}
    last = _remove(alone)  # Its own file went some other way: only the second name is left.
    os.makedirs(beside[alone.id].parent, exist_ok=True)
    os.replace(owner.root / "retired" / last / alone.stored_name, beside[alone.id])
    for left in (owner.root / "retired" / last).iterdir():
        left.unlink()
    _kept(owner, only).unlink()
    records = kept_copies.folder(kept_copies.DOCUMENT_REMOVALS)
    for record in records.iterdir():
        record.unlink()
    records.rmdir()  # This version hasn't swept yet.

    _sweep()

    assert _with_the_words(owner, "here.txt") == [_kept(owner, here)]
    assert _with_the_words(owner, "only.txt") == [beside[only.id]], "the only copy of a document in the library"
    assert _homes(owner, "gone.txt") == {owner.root / "retired" / removed}
    assert _with_the_words(owner, "alone.txt") == [beside[alone.id]]
    plan = storage_areas.free_up_plan(storage_areas.DOCUMENTS)
    assert plan["removed_before_update"] and {(item["words"], item["size_bytes"], item["deleted_on"])
                                              for item in plan["removed"]} == {
        ("alone.txt", alone.size_bytes, "2027-01-23"), ("gone.txt", gone.size_bytes, "2027-01-23")}
    assert plan["goes"] == []

    clock[0] = START + 30 * DAY
    first_days_over()
    _sweep()
    assert [_with_the_words(owner, name) for name in names] == [[], [], [_kept(owner, here)], [beside[only.id]]]


def test_an_interrupted_finish_keeps_both_names_until_it_is_finished(shelf, restart, monkeypatch):
    client, owner, _clock = shelf

    def stopped(owner):
        while (job := owner.claim_next("synthetic-worker")) is not None and job.status == "indexing":
            owner.mark_searchable(job.id)
        with monkeypatch.context() as patch:
            patch.setattr(document_jobs.DocumentJobService, "_publish_job_record",
                          lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("stopped")))
            with pytest.raises(OSError):
                owner.mark_completed(owner.list_jobs()[0].id)

    batch = add(client, owner, ["lease.txt"], through=stopped)
    (job,) = owner.list_jobs(batch)
    both = _with_the_words(owner, "lease.txt")
    assert job.status != "completed" and len(both) == 2
    restart()  # It isn't finished without the yes of this run.
    _sweep()
    assert _with_the_words(owner, "lease.txt") == both and document_copies.found() == []

    monkeypatch.setattr(owner, "processing_admission", lambda _batch: None)  # The person started it again.
    assert owner.mark_completed(job.id).status == "completed"
    assert _with_the_words(owner, "lease.txt") == [_kept(owner, job)]


@pytest.mark.parametrize("other", ["changed", "theirs", "linked"])
def test_only_the_same_file_under_row_bots_own_name_goes(shelf, tmp_path, other):
    client, owner, _clock = shelf
    (job,) = owner.list_jobs(add(client, owner, ["lease.txt"]))
    second = _second_name(owner, job)
    if other == "changed":
        second.unlink()
        second.write_bytes(b"x" * job.size_bytes)
        stays = second
    elif other == "theirs":
        stays = second.with_name("my notes.txt")
        os.replace(second, stays)
    else:
        from tests.subsystem.client_protocol.test_document_work_copies import _link

        outside = tmp_path / "outside"
        os.replace(second.parent, outside)
        _link(second.parent, outside)
        stays = outside / second.name
    before = stays.read_bytes()
    _sweep()
    assert stays.read_bytes() == before and _kept(owner, job).is_file()


def test_storage_offers_the_working_folder_of_a_document_added_in_the_app(shelf):
    """What 5.5.2 left of a finished one in ``work/upload_…`` (U97)."""
    client, owner, _clock = shelf
    (job,) = owner.list_jobs(add(client, owner, ["lease.txt"]))
    work = owner.root / "work" / job.id
    work.mkdir(parents=True)
    (work / "content.json").write_bytes(b"synthetic contents of lease.txt")

    assert [(copy.kind, copy.path) for copy in document_copies.found()] == [(document_copies.FINISHED, work)]
    assert [copy.path for copy in document_copies.set_aside()] == [work]
    (held,) = document_copies.held()
    assert not work.exists() and document_copies.put_back(held.hold_id) and work.is_dir()
    document_copies.set_aside()
    assert len(document_copies.delete_held()) == 1
    assert _with_the_words(owner, "lease.txt") == [_kept(owner, job)]
