"""What the person removed doesn't come back by way of a backup: restored on another computer, where nothing lists the
removals, and with search rebuilt there. Real removals, backups, restores and rebuilds; only the search model is a
stand-in. Data safety, so these stay in the PR lane.
"""
# ruff: noqa: F811 -- the shared library fixtures.
from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

import pytest

from row_bot import file_replace, profile_restore, storage_areas
from row_bot.application import profile_backup as backup
from tests.subsystem.knowledge_graph import test_document_removal as library
from tests.subsystem.knowledge_graph.test_document_removal import LEASES, document, rebuilt_texts, search, stack, two_leases  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

MODULES = {"jobs": "row_bot.document_jobs", "index": "row_bot.document_index", "docs": "row_bot.documents",
           "kg": "row_bot.knowledge_graph", "wiki": "row_bot.wiki_vault"}
EDITED = b"Synthetic document in the person's own words"


@pytest.fixture
def home(stack, search, tmp_path):
    """The library with its wiki vault in the data folder, where a backup holds it."""
    stack["wiki"].set_vault_path(str(tmp_path / "data" / "vault"))
    stack["wiki"].set_enabled(True)
    stack["data"] = tmp_path / "data"
    return stack


@pytest.fixture
def move(home, monkeypatch, tmp_path, reload_for_data_dir):
    """Back up, restore into an empty profile elsewhere, and choose the vault there; gives the backup's files."""
    def moved(name):
        made = backup.create_backup(home["data"], tmp_path / "backups" / name)
        with zipfile.ZipFile(made["path"]) as archive:
            held = {item: archive.read(item) for item in archive.namelist()}
        assert made["files"] == len(held) - 1, "each once, and the manifest"
        new = tmp_path / name
        new.mkdir()
        backup.stage_restore(Path(made["path"]), new, source_name="backup.zip")
        assert profile_restore.apply_pending(new)["status"] == "applied"
        for key, module in MODULES.items():
            (home[key],) = reload_for_data_dir(new, module)
        home["wiki"].set_vault_path(str(new / "vault"))
        home["data"] = new
        return held
    return moved


def finds(stack, monkeypatch):
    """What a search finds after Rebuild, by name."""
    find = library.search.__wrapped__(stack, monkeypatch)
    stack["docs"].rebuild_vector_store_from_vault()
    return find()


def added(stack, name):
    from row_bot import document_extraction

    doc = document(stack, name)
    job, details = doc["job"], doc["raw"].parent / ".metadata" / f"{doc['job'].stored_name}.json"
    details.parent.mkdir(exist_ok=True)
    details.write_bytes(document_extraction._raw_copy_details(job.stored_name, name, job.id, job.content_sha256))
    return doc


def remove(stack, doc):
    return stack["docs"].remove_document_details(doc["job"].id)


def _aside(stack, doc, monkeypatch, tmp_path):
    assert remove(stack, doc)["status"] == "complete"


def _copies_deleted_now(stack, doc, monkeypatch, tmp_path):
    assert storage_areas.delete_removed(remove(stack, doc)["removal_id"])["outcome"] == "deleted"


def _in_use(stack, doc, monkeypatch, tmp_path):
    rename = file_replace.rename

    def refuse(source, target):
        if "raw" in Path(source).parts:
            raise PermissionError(13, "in use", str(source))
        return rename(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(file_replace, "rename", refuse)
        assert remove(stack, doc)["status"] == "partial" and doc["raw"].is_file()


def _vault_off_and_away(stack, doc, monkeypatch, tmp_path):
    vault = stack["wiki"].get_vault_path()
    stack["wiki"].set_enabled(False)
    os.rename(vault, tmp_path / "unplugged")
    assert remove(stack, doc)["status"] == "complete"
    os.rename(tmp_path / "unplugged", vault)
    assert doc["raw"].is_file()


def _left_before_5_6(stack, doc, monkeypatch, tmp_path):
    assert remove(stack, doc)["status"] == "complete"
    doc["raw"].write_bytes(doc["content"])  # As the old Remove all left it.


@pytest.mark.parametrize("how", [_aside, _copies_deleted_now, _in_use, _vault_off_and_away, _left_before_5_6])
def test_a_removed_documents_copy_isnt_in_a_backup(home, move, monkeypatch, tmp_path, how):
    gone, kept = added(home, "gone.txt"), added(home, "kept.txt")
    how(home, gone, monkeypatch, tmp_path)

    held = move("laptop")

    assert not [name for name, data in held.items() if "gone" in name or gone["content"] in data]
    assert held[f"vault/raw/{kept['job'].stored_name}"] == kept["content"]
    assert finds(home, monkeypatch) == [kept["job"].stored_name]


@pytest.mark.parametrize("everything", [False, True])
def test_a_copy_the_person_edited_goes_along_and_stays_out_of_search(home, move, monkeypatch, everything):
    """It is theirs, so it is never dropped; its document was removed, whichever computer it is on."""
    gone = added(home, "gone.txt")
    gone["raw"].write_bytes(EDITED)
    home["docs"].clear_documents_details() if everything else remove(home, gone)
    (gone["raw"].parent / "my own notes.txt").write_text("Synthetic document the person put there", encoding="utf-8")

    for name in ("laptop", "and from there to a desktop"):
        assert move(name)[f"vault/raw/{gone['job'].stored_name}"] == EDITED
        assert finds(home, monkeypatch) == ["my own notes.txt"]
        assert (home["data"] / "vault" / "raw" / gone["job"].stored_name).read_bytes() == EDITED


def test_a_copy_that_may_be_a_removed_documents_is_never_read_as_the_others(home, move, monkeypatch):
    """Two documents from before 4.6.0 with one name, and one copy in the vault: whose it is isn't known."""
    raw = home["wiki"].get_vault_path() / "raw"
    two_leases(home, raw)
    assert home["docs"].remove_document_details(LEASES[0])["status"] == "complete"

    assert move("laptop")["vault/raw/lease.txt"] == b"Synthetic letter in the vault"
    with pytest.raises(home["docs"].DocumentRebuildRefused, match="lease.txt"):
        finds(home, monkeypatch)
    # What the refusal asks for: a file put there is the listed document's.
    (home["data"] / "vault" / "raw" / "lease.txt").write_text("Synthetic scan again", encoding="utf-8")
    assert rebuilt_texts(home) == {LEASES[1]: ["Synthetic scan again"]}


def test_a_listed_document_with_a_removed_ones_stored_name_stays_in_the_backup(home, monkeypatch):
    monkeypatch.setattr(home["jobs"], "collision_safe_stored_name", lambda name, _job: name)
    gone = added(home, "notes.txt")
    assert remove(home, gone)["status"] == "complete"
    kept = added(home, "notes.txt")

    assert home["docs"].vault_copies_for_a_backup([kept["raw"].parent]) == (set(), {})


def test_a_damaged_list_of_old_names_doesnt_let_a_removed_copy_through(home, monkeypatch, tmp_path):
    gone = added(home, "gone.txt")
    _left_before_5_6(home, gone, monkeypatch, tmp_path)
    home["docs"].PROCESSED_FILES_PATH.write_text("{", encoding="utf-8")

    made = backup.create_backup(home["data"], tmp_path / "backups")
    with zipfile.ZipFile(made["path"]) as archive:
        assert not [name for name in archive.namelist() if "gone" in name]


def test_one_copy_that_cant_be_compared_is_marked_and_the_others_still_stay_out(home, monkeypatch, tmp_path):
    locked, gone = added(home, "locked.txt"), added(home, "gone.txt")
    for doc in (locked, gone):
        _left_before_5_6(home, doc, monkeypatch, tmp_path)
    hashed = home["docs"]._hash_file

    def in_use(path):
        if path == locked["raw"]:
            raise PermissionError(13, "in use")
        return hashed(path)

    monkeypatch.setattr(home["docs"], "_hash_file", in_use)
    left_out, marked = home["docs"].vault_copies_for_a_backup([gone["raw"].parent])
    assert gone["raw"] in left_out and locked["raw"] not in left_out
    assert list(marked) == [locked["raw"]] and json.loads(marked[locked["raw"]])["removed"] is True
