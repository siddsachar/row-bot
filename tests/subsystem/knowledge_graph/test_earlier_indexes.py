"""An index a rebuild set aside can be the last to have a document nobody removed: it stays until every document in it
is accounted for, and a rebuild takes the others back from it (5.6). Built the way 5.5.2 leaves them."""
# ruff: noqa: F811 -- the shared library fixtures.
import hashlib
import json
from pathlib import Path
import uuid

import pytest

from row_bot import file_replace, kept_copies, removed_copies, storage_areas
from tests.helpers.kept_copies import first_days_over
from tests.subsystem.knowledge_graph.test_document_removal import (  # noqa: F401
    damage, document, kept, save_index_of_old_versions, search, stack)

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

DAY = 86400.0


@pytest.fixture
def sweep(stack, monkeypatch):
    """The real sweep, as if this many days after the update."""
    start = kept_copies.now()
    monkeypatch.setattr(kept_copies, "_sweep_memory_backups", lambda: None)

    def on_day(day):
        monkeypatch.setattr(kept_copies, "now", lambda: start + day * DAY)
        first_days_over()  # Row-Bot was used on the days between too.
        kept_copies.sweep()
    return on_day


def rebuild_of_5_5_2(stack):
    """What ``rebuild_vector_store_from_vault`` of 5.5.2 did: the files in the vault's raw folder and nothing else."""
    docs, index = stack["docs"], stack["index"]
    raw, rebuild_id = stack["wiki"].get_vault_path() / "raw", uuid.uuid4().hex
    built = docs.DOCUMENT_INDEX_DIR.with_name(f"document_index.rebuild-{rebuild_id}")
    index.initialize_index(built)
    for path in sorted(raw.iterdir()):
        if not path.is_file() or path.suffix.lower() not in docs.DocumentLoader.supported_file_types:
            continue
        sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
        document_id = uuid.uuid5(uuid.NAMESPACE_URL, f"row-bot:{path.name}:{sha256}").hex
        said = {"original_name": path.name, "stored_name": path.name, "document_id": document_id,
                "content_sha256": sha256}
        work = built.with_name("work") / document_id
        manifest = index.build_unpublished_document(
            **said, chunks=docs.iter_document_chunks(path, {"source": path.name, **said}), work_document_dir=work,
            embedding=docs.get_embedding_model(), embedding_metadata=index.active_embedding_metadata())
        index.publish_document(work, manifest, index_root=built)
    backup = docs.DOCUMENT_INDEX_DIR.with_name(f"document_index.rebuild-backup-{rebuild_id}")
    if docs.DOCUMENT_INDEX_DIR.exists():
        file_replace.replace(docs.DOCUMENT_INDEX_DIR, backup)
    file_replace.replace(built, docs.DOCUMENT_INDEX_DIR)
    old = docs._recoverable_retire(docs.VECTOR_STORE_DIR, "legacy-backup")
    docs.clear_processed_files()
    return backup, old


def before_4_6_0(stack, texts, *, in_vault=()):
    stack["docs"].PROCESSED_FILES_PATH.write_text(json.dumps(list(texts)), encoding="utf-8")
    save_index_of_old_versions(stack, texts)
    raw = stack["wiki"].get_vault_path() / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    for name in in_vault:
        (raw / name).write_text(f"Synthetic vault words of {name}", encoding="utf-8")


def indexed(stack, *names):
    """Documents with their text in search, as reading them leaves it."""
    found = [document(stack, name) for name in names]
    assert stack["docs"].rebuild_vector_store_from_vault() == len(names)
    for path in stack["docs"].DATA_DIR.glob("document_index.rebuild-backup-*"):
        file_replace.remove_tree(path)
    return found


def lose_every_copy(stack, doc):
    doc["raw"].unlink()
    kept(stack, doc).unlink()


def words():
    return {copy.copy_id: (copy.words, copy.deleted_on != "", copy.last_text) for copy in removed_copies.kept()}


ONE = "Earlier search index: has the text of 1 document that is no longer in search"
UNKNOWN = "Earlier search index: Row-Bot can't tell which documents it has"


def test_an_old_document_a_rebuild_dropped_keeps_its_last_text(stack, search, sweep):
    before_4_6_0(stack, {"in vault.txt": ["Synthetic older words"], "old manual.pdf": ["Synthetic page"]},
                 in_vault=["in vault.txt"])
    _backup, old = rebuild_of_5_5_2(stack)
    assert search() == ["in vault.txt"] and not stack["docs"].load_processed_files()
    for day in (0, 30, 60):
        sweep(day)
        assert (old / "index.pkl").is_file()
        assert words()[old.name] == (ONE, False, True)


def test_a_listed_document_without_a_copy_keeps_its_last_text(stack, search, sweep):
    lost, other = indexed(stack, "lost.txt", "other.txt")
    lose_every_copy(stack, lost)
    backup, _old = rebuild_of_5_5_2(stack)
    assert search() == [other["job"].stored_name]
    for day in (0, 30, 60):
        sweep(day)
        assert backup.is_dir() and words() == {backup.name: (ONE, False, True)}


def test_an_index_whose_documents_are_all_accounted_for_goes_after_30_days(stack, search, sweep):
    docs = stack["docs"]
    removed, source, vault = indexed(stack, "removed.txt", "source.txt", "vault.txt")
    before_4_6_0(stack, {"in vault.txt": ["Synthetic older words"], "taken out.pdf": ["Synthetic page"]},
                 in_vault=["in vault.txt"])
    assert docs.remove_document_details("taken out.pdf")["status"] == "complete"
    source["raw"].unlink()  # Not in search any more, but Row-Bot has its saved source.
    kept(stack, vault).unlink()
    backup, old = rebuild_of_5_5_2(stack)
    assert docs.remove_document_details(removed["job"].id)["status"] == "complete"
    sweep(0)
    assert {name: words()[name] for name in (backup.name, old.name)} == dict.fromkeys(
        (backup.name, old.name), ("Earlier search index", True, False))
    sweep(29.9)
    assert backup.is_dir() and old.is_dir()
    sweep(30.1)
    assert not backup.exists() and not old.exists() and words() == {}


def test_it_is_asked_again_just_before_it_goes(stack, search, sweep):
    lost, _other = indexed(stack, "lost.txt", "other.txt")
    backup, _old = rebuild_of_5_5_2(stack)
    sweep(0)
    assert words()[backup.name][1:] == (True, False)
    lose_every_copy(stack, lost)
    (entry,) = [item for item in stack["index"].read_corpus_manifest(stack["docs"].DOCUMENT_INDEX_DIR)["documents"]
                if item["stored_name"] == lost["job"].stored_name]
    damage(stack, entry["document_id"], "its vectors differ")  # Only reading it all shows that.
    for day in (30.1, 30.5, 61):
        sweep(day)
        assert backup.is_dir() and words() == {backup.name: (ONE, False, True)}


def test_a_rebuild_takes_them_back_and_then_the_index_goes(stack, search, sweep):
    docs = stack["docs"]
    lost, other = indexed(stack, "lost.txt", "other.txt")
    lose_every_copy(stack, lost)
    before_4_6_0(stack, {"old manual.pdf": ["Synthetic page one", "Synthetic page two"]})
    backup, old = rebuild_of_5_5_2(stack)
    sweep(0)
    everything = sorted([lost["job"].stored_name, other["job"].stored_name, "old manual.pdf"])

    for _ in range(2):
        assert docs.rebuild_vector_store_from_vault() == 3
        assert search() == everything and docs._strict_names(docs.PROCESSED_FILES_PATH) == {"old manual.pdf"}
    sweep(1)
    assert words()[backup.name][1:] == words()[old.name][1:] == (True, False)
    sweep(31.1)
    assert not backup.exists() and not old.exists() and search() == everything

    assert docs.remove_document_details("old manual.pdf")["status"] == "complete"
    assert docs.rebuild_vector_store_from_vault() == 2 and "old manual.pdf" not in search()


@pytest.mark.parametrize("manifest", [None, b"not a list"])
def test_a_rebuild_still_repairs_a_damaged_index_beside_an_earlier_one(stack, search, manifest):
    docs = stack["docs"]
    current, = indexed(stack, "current.txt")
    before_4_6_0(stack, {"old manual.pdf": ["Synthetic page"]})
    rebuild_of_5_5_2(stack)
    listed = docs.DOCUMENT_INDEX_DIR / stack["index"].CORPUS_MANIFEST_NAME
    listed.unlink() if manifest is None else listed.write_bytes(manifest)
    assert docs.rebuild_vector_store_from_vault() == 2
    assert search() == sorted([current["job"].stored_name, "old manual.pdf"])


def test_a_newer_document_with_the_same_name_isnt_the_old_one(stack, search, sweep):
    newer, = indexed(stack, "manual.txt")
    before_4_6_0(stack, {"manual.txt": ["Synthetic older manual"]})
    _backup, old = rebuild_of_5_5_2(stack)
    sweep(0)
    assert words()[old.name] == (ONE, False, True)
    # It would be one more with that name in the list, and couldn't be told from the newer one.
    assert stack["docs"].rebuild_vector_store_from_vault() == 1 and search() == [newer["job"].stored_name]
    sweep(60)
    assert (old / "index.pkl").is_file()


def test_what_the_person_removed_never_comes_back_from_an_earlier_index(stack, search):
    docs = stack["docs"]
    before_4_6_0(stack, {"manual.pdf": ["Synthetic page"], "other.txt": ["Synthetic other"]})
    assert docs.rebuild_vector_store_from_vault() == 2
    assert docs.remove_document_details("manual.pdf")["status"] == "complete"
    assert docs.rebuild_vector_store_from_vault() == 1 and search() == ["other.txt"]


def test_text_of_a_name_the_library_didnt_list_stays_but_isnt_taken_back(stack, search, sweep):
    """Before 4.6.0 a removal took the name off the list even when it couldn't delete the text."""
    docs = stack["docs"]
    before_4_6_0(stack, {"manual.pdf": ["Synthetic page"], "not listed.pdf": ["Synthetic other"]})
    docs.PROCESSED_FILES_PATH.write_text('["manual.pdf"]', encoding="utf-8")
    for _ in range(2):
        assert docs.rebuild_vector_store_from_vault() == 1 and search() == ["manual.pdf"]
    for day in (0, 60):
        sweep(day)
        (old,) = docs.DATA_DIR.glob("vector_store.legacy-backup-*")
        assert words()[old.name] == (ONE, False, True)


@pytest.mark.parametrize("kind", ["old index", "rebuilt index"])
def test_one_that_cant_be_read_stays_until_the_person_told_so_deletes_it(stack, search, sweep, kind):
    docs = stack["docs"]
    leaving, _staying = indexed(stack, "leaving.txt", "staying.txt")
    before_4_6_0(stack, {"in vault.txt": ["Synthetic older words"]}, in_vault=["in vault.txt"])
    backup, old = rebuild_of_5_5_2(stack)
    unreadable, fine = (old, backup) if kind == "old index" else (backup, old)
    (unreadable / ("index.pkl" if kind == "old index" else "manifest.json")).write_bytes(b"not what it was")
    assert docs.remove_document_details(leaving["job"].id)["status"] == "complete"
    for day in (0, 60):
        sweep(day)
        assert unreadable.is_dir() and words()[unreadable.name] == (UNKNOWN, False, True)
    assert not fine.exists()

    plan = storage_areas.delete_removed(None)  # "Delete all copies now" leaves it out.
    assert unreadable.is_dir() and [item["last_text"] for item in plan["removed"]] == [True]
    plan = storage_areas.delete_removed(unreadable.name)
    assert unreadable.is_dir() and plan["outcome"] == "last_text"
    plan = storage_areas.delete_removed(unreadable.name, last_text=True)
    assert not unreadable.exists() and plan["outcome"] == "deleted" and plan["removed"] == []


def test_an_index_that_turns_out_to_have_a_last_text_isnt_deleted_by_a_page_that_didnt_say_so(stack, search, sweep):
    lost, _other = indexed(stack, "lost.txt", "other.txt")
    backup, _old = rebuild_of_5_5_2(stack)
    sweep(0)
    lose_every_copy(stack, lost)
    file_replace.remove_tree(stack["docs"].DOCUMENT_INDEX_DIR / "documents")
    assert storage_areas.delete_removed(backup.name)["outcome"] == "last_text"
    assert backup.is_dir() and words()[backup.name][1:] == (False, True)


def test_the_indexes_4_6_0_cleared_go_after_30_days(stack, search, sweep):
    """Only "Clear all documents" and "Delete all knowledge" named them this way, and cleared the list too."""
    indexed(stack, "newer.txt")
    before_4_6_0(stack, {"cleared.pdf": ["Synthetic page"]})
    data: Path = stack["docs"].DATA_DIR
    stack["docs"].clear_processed_files()
    old = data / "vector_store.retired-20260301T101010"
    file_replace.replace(stack["docs"].VECTOR_STORE_DIR, old)
    shards = data / "document_index.retired-20260301T101010"
    stack["index"].initialize_index(shards)
    sweep(0)
    assert words() == dict.fromkeys((old.name, shards.name), ("Earlier search index", True, False))
    sweep(30.1)
    assert not old.exists() and not shards.exists()
