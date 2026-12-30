"""The wiki vault's own copy of a removed document goes 30 days later too (5.6), and nothing else in the vault does.
Scratch folders and a faked clock only."""
# ruff: noqa: F811 -- the shared library fixture.
import os
from pathlib import Path
import shutil

import pytest

from row_bot import kept_copies, profile_restore, removed_copies, removed_vault_copies, storage_areas
from tests.helpers.kept_copies import first_days_over
from tests.subsystem.data.test_document_copies import _plant
from tests.subsystem.knowledge_graph.test_document_removal import document, stack  # noqa: F401
from tests.subsystem.knowledge_graph.test_removed_document_expiry import _expire

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _removed(stack, name="Lease.txt") -> tuple[str, Path, bytes]:
    """Remove a new document; its removal, and where the vault's copy is now."""
    doc = document(stack, name)
    result = stack["docs"].remove_document_details(doc["job"].id)
    assert result["status"] == "complete", result["failures"]
    path = next(Path(row["path"]) for row in result["retained_copies"]
                if row["kind"] == "raw_copy" and not row["path"].endswith(".retiring"))
    assert path.read_bytes() == doc["content"]
    return result["removal_id"], path, doc["content"]


def _record(removal_id: str) -> Path:
    return kept_copies.folder(kept_copies.DOCUMENT_REMOVALS) / f"vault-{removal_id}.json"


def test_both_copies_are_one_line_and_go_together(stack, monkeypatch):
    removal_id, copy, content = _removed(stack)
    vault = stack["wiki"].get_vault_path()
    (vault / "raw" / "mine.pdf").write_bytes(b"mine")
    (kept,) = removed_copies.kept()
    assert (kept.copy_id, kept.words, kept.size) == (removal_id, "Lease.txt", 2 * len(content))
    own, leave = storage_areas.area(storage_areas.DOCUMENTS).parts()
    assert copy in own and storage_areas.size_of(own, leave) == 2 * len(content)

    _expire(monkeypatch, 29.9)
    assert copy.is_file()
    _expire(monkeypatch, 30.1)
    assert not copy.parent.exists() and not _record(removal_id).exists() and removed_copies.kept() == []
    assert (vault / "raw" / "mine.pdf").read_bytes() == b"mine"


def test_copies_an_earlier_version_left_in_the_vault_start_their_30_days_now(stack, monkeypatch):
    _removal_id, copy, _content = _removed(stack)
    shutil.rmtree(kept_copies.folder(kept_copies.DOCUMENT_REMOVALS))
    stack["wiki"].set_enabled(False)  # On or off, what is there is still Row-Bot's to clean up.
    removed_copies.sweep()
    assert [kept.before_update for kept in removed_copies.kept()] == [True]
    first_days_over()
    _expire(monkeypatch, 29.9)
    assert copy.is_file()
    _expire(monkeypatch, 30.1)
    assert not copy.exists()


@pytest.mark.parametrize("dated", [True, False])
def test_a_copy_the_person_edited_stays(stack, monkeypatch, dated):
    """Edited before it was dated it is never listed; after, it stays when its time is over and isn't dated again."""
    removal_id, copy, _content = _removed(stack)
    if not dated:
        _record(removal_id).unlink()
    copy.write_bytes(b"my own notes")
    removed_copies.sweep()
    assert _record(removal_id).exists() == dated
    _expire(monkeypatch, 30.1)
    removed_copies.sweep()
    assert copy.read_bytes() == b"my own notes" and not _record(removal_id).exists()
    assert removed_copies.kept() == []


def test_delete_the_copy_now_takes_both_and_names_the_one_that_was_edited(stack):
    first, copy, _content = _removed(stack, "One.txt")
    second, edited, _content = _removed(stack, "Two.txt")
    edited.write_bytes(b"my own notes")
    plan = storage_areas.delete_removed(first)
    assert plan["outcome"] == "deleted" and plan["edited_in_vault"] == [] and not copy.exists()
    plan = storage_areas.delete_removed(None)
    assert plan["outcome"] == "deleted" and plan["removed"] == []
    assert plan["edited_in_vault"] == [f"raw/.row-bot-retired/{second}/{edited.name}"]
    assert edited.read_bytes() == b"my own notes"


@pytest.mark.parametrize("empty", [True, False])
def test_a_vault_that_isnt_there_now_is_waited_for(stack, monkeypatch, empty):
    """An unplugged drive's folder is missing, or an empty mount point."""
    removal_id, copy, _content = _removed(stack)
    vault = stack["wiki"].get_vault_path()
    away = vault.with_name("unplugged")
    os.rename(vault, away)
    if empty:
        vault.mkdir()
    _expire(monkeypatch, 40)
    assert _record(removal_id).exists() and removed_copies.kept() == []
    if empty:
        vault.rmdir()
    os.rename(away, vault)
    _expire(monkeypatch, 40)
    assert not copy.exists() and not _record(removal_id).exists()


def test_delete_now_with_the_vault_away_deletes_that_copy_once_it_is_back(stack):
    removal_id, copy, _content = _removed(stack)
    vault = stack["wiki"].get_vault_path()
    os.rename(vault, vault.with_name("unplugged"))
    plan = storage_areas.delete_removed(removal_id)
    assert plan["outcome"] == "vault_away" and plan["removed"] == []
    os.rename(vault.with_name("unplugged"), vault)
    assert copy.is_file()
    kept_copies._delete_removed_files(_record(removal_id))
    record = _record(removal_id)
    assert kept_copies._due(record, kept_copies.now()) and kept_copies.remove(record) and not copy.exists()


@pytest.mark.parametrize("moved", [True, False])
def test_another_vault_in_use_never_hides_the_copy(stack, tmp_path, monkeypatch, moved):
    """The person moves the vault's folder, or starts another and unplugs the first."""
    removal_id, copy, _content = _removed(stack)
    vault, other = stack["wiki"].get_vault_path(), tmp_path / "other"
    if moved:
        os.rename(vault, other)
        copy = other / copy.relative_to(vault)
    else:
        (other / "raw").mkdir(parents=True)
        os.rename(vault, tmp_path / "unplugged")
    stack["wiki"].set_vault_path(str(other))
    _expire(monkeypatch, 30.1)
    if moved:
        assert not copy.exists() and not _record(removal_id).exists()
    else:
        assert _record(removal_id).exists() and (tmp_path / "unplugged" / copy.relative_to(vault)).is_file()


def test_a_vault_that_is_read_only_is_tried_again(stack, monkeypatch):
    from row_bot import file_replace

    removal_id, copy, _content = _removed(stack)
    unlink = file_replace.unlink
    with monkeypatch.context() as patch:
        def refuse(path):
            if "vault" in Path(path).parts:
                raise PermissionError(13, "read only", str(path))
            unlink(path)

        patch.setattr(file_replace, "unlink", refuse)
        _expire(monkeypatch, 30.1)
        assert copy.is_file() and _record(removal_id).exists()
        assert storage_areas.delete_removed(removal_id)["outcome"] == "in_use"
    _expire(monkeypatch, 30.1)
    assert not copy.exists() and not _record(removal_id).exists()


def test_what_row_bot_never_dated_stays(stack, monkeypatch):
    """A copy without a saved hash, the naming tidy's folder, and a file the person put beside Row-Bot's."""
    removal_id, copy, content = _removed(stack)
    retired = copy.parent.parent
    theirs = [copy.with_name("my notes.txt"), retired / "hashed-names-2026-12-20" / "Memory-a1b2.md",
              retired / ("f" * 32) / "Old lease.txt", retired / "Keep" / copy.name]
    for path in theirs:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    removed_copies.sweep()
    _expire(monkeypatch, 40)
    removed_copies.delete_now()
    assert not copy.exists() and all(path.read_bytes() == content for path in theirs)


@pytest.mark.parametrize("step", ["raw", ".row-bot-retired", "removal", "file"])
def test_no_link_in_the_vault_is_followed(stack, tmp_path, monkeypatch, step):
    removal_id, copy, content = _removed(stack)
    vault = stack["wiki"].get_vault_path()
    linked = {"raw": vault / "raw", ".row-bot-retired": copy.parent.parent, "removal": copy.parent, "file": copy}[step]
    outside = tmp_path / "outside"
    if step == "file":
        outside.mkdir()
        copy.unlink()
        _plant(copy, outside)
        outside.joinpath("theirs.txt").write_bytes(content)
        target = outside / "theirs.txt"
    else:
        os.rename(linked, outside)
        _plant(linked, outside)
        target = outside / copy.relative_to(linked)
    _expire(monkeypatch, 40)
    removed_copies.delete_now()
    assert target.read_bytes() == content
    assert removal_id


def test_a_record_can_only_name_its_own_removals_folder(stack, monkeypatch):
    removal_id, copy, _content = _removed(stack)
    vault = stack["wiki"].get_vault_path()
    mine = vault / "raw" / "mine.txt"
    mine.write_bytes(copy.read_bytes())
    held = kept_copies.read(_record(removal_id))
    for file in ("../../mine.txt", str(mine), "..", "", None, 5):
        kept_copies.write(_record(removal_id), {**held, "file": file})
        kept_copies.remove(_record(removal_id))
    assert mine.is_file()


@pytest.mark.parametrize("content", [b"", b"[]", b'{"undo_until": null}'])
def test_a_damaged_record_of_a_vault_copy_gets_a_new_date(stack, monkeypatch, content):
    removal_id, copy, _content = _removed(stack)
    _record(removal_id).write_bytes(content)
    _expire(monkeypatch, 30.1)
    assert copy.is_file()
    _expire(monkeypatch, 60.2)
    _expire(monkeypatch, 90.3)
    assert not copy.exists() and not _record(removal_id).exists()


def test_a_restore_keeps_the_record():
    assert profile_restore.kept_in_place(kept_copies.DOCUMENT_REMOVALS)


def test_a_copy_that_cant_be_read_is_listed_and_stays_until_it_can(stack, monkeypatch):
    removal_id, copy, content = _removed(stack)
    _record(removal_id).unlink()  # As an earlier version left it: not dated yet.

    def held(_path):
        raise PermissionError("held by another app")

    with monkeypatch.context() as other_app:
        other_app.setattr(removed_vault_copies, "_sha256", held)
        removed_copies.sweep()
        assert _record(removal_id).is_file() and removed_copies.kept()[0].size == 2 * len(content)
        _expire(other_app, 30.1)
        assert copy.read_bytes() == content and [kept.size for kept in removed_copies.kept()] == [len(content)]
    _expire(monkeypatch, 30.1)
    assert not copy.exists() and removed_copies.kept() == []
