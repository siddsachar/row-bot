""" "Delete the copy now" is a promise: afterwards no file under the wiki vault holds the forgotten text, except one
the dialog named before the person confirmed. Run through the commands the dialog uses."""
# ruff: noqa: F811 -- the imported fixture is requested by name.
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from row_bot import kept_copies
from tests.integration.wiki_vault.test_forgotten_notes import (  # noqa: F401
    CHAT, LATER, TEXT, _forget, _holding, _learn_more, _learned, _notes, _review, _undo, _with_note, ada)
from tests.integration.wiki_vault.test_own_text import NOTE

pytestmark = [pytest.mark.integration, pytest.mark.subsystem, pytest.mark.platform]


def _asked(ada, command_id):
    """What the dialog says stays in the vault."""
    return ada["api"].read_forget_copy(command_id=command_id, validate=lambda: None)["vault"]


def _delete(ada, command_id):
    return ada["api"].delete_forget_copy(command_id=command_id, validate=lambda: None)


def _offered(ada):
    return [copy["command_id"] for copy in ada["api"].read_forget_copies(
        kind="chat", source_id="chat-a", validate=lambda: None)["copies"]]


def _code(call, *arguments):
    with pytest.raises(Exception) as refused:
        call(*arguments)
    return getattr(refused.value, "code", "")


def test_no_file_in_the_vault_holds_the_forgotten_text_and_bobs_stays(ada):
    _learn_more(ada)
    command_id = _forget(ada)
    assert _holding(ada["vault"], [TEXT]) and _holding(ada["vault"], [LATER])
    assert _asked(ada, command_id) is None

    assert _delete(ada, command_id) == {"command_id": command_id, "status": "deleted", "stays": [], "stays_count": 0,
                                        "away": [], "away_count": 0}

    assert _holding(ada["vault"], [TEXT, LATER]) == [] and _offered(ada) == []
    assert _holding(ada["vault"], ["Bob looks after the boats"])
    assert _code(_undo, ada, command_id) == _code(_asked, ada, command_id) == "knowledge_undo_expired"
    assert _delete(ada, command_id)["status"] == "deleted"  # Twice is once.


def test_the_persons_notes_are_named_first_and_alone_stay(ada):
    _with_note(ada)
    command_id = _forget(ada)
    files = {path: path.read_bytes() for path in ada["vault"].rglob("*") if path.is_file()}
    assert _asked(ada, command_id)["notes"] == ["Ada"]
    assert {path: path.read_bytes() for path in ada["vault"].rglob("*") if path.is_file()} == files  # Only a read.

    assert _delete(ada, command_id)["stays"] == []

    assert _holding(ada["vault"], [TEXT]) == [] and NOTE in _notes(ada)["Ada.md"]


def test_a_note_in_an_article_without_links_is_named_and_kept_too(ada):
    kg, wiki = ada["kg"], ada["wiki_vault"]
    solo = _learned(kg, "Solo", "Solo rows across the harbour every morning before work.")
    path = wiki.export_entity(kg.get_entity(solo["id"]))
    path.write_text(f"{path.read_text(encoding='utf-8')}\n## My notes\n\n{NOTE}\n", encoding="utf-8")
    assert wiki.sync_article(solo["id"], path) is None
    assert NOTE not in kg.get_entity(solo["id"])["description"]
    command_id = _forget(ada)
    assert _asked(ada, command_id)["notes"] == ["Solo"]

    _delete(ada, command_id)

    assert _holding(ada["vault"], [TEXT, "Solo rows across"]) == [] and NOTE in _notes(ada)["Solo.md"]


def test_text_an_older_sync_took_into_a_memory_is_named_before_it_goes(ada):
    ada["kg"].update_entity(ada["id"], f"{TEXT}\n\n## My notes\n\n{NOTE}", origin=CHAT)
    ada["wiki_vault"].export_entity(ada["kg"].get_entity(ada["id"]))
    command_id = _forget(ada)

    assert _asked(ada, command_id)["synced"] == ["Ada"]


def test_with_the_vault_off_its_copies_go_too(ada):
    command_id = _forget(ada)
    ada["wiki_vault"].set_enabled(False)

    _delete(ada, command_id)

    assert _holding(ada["vault"], [TEXT]) == []


def test_an_article_the_forget_could_not_take_back_goes_as_well(ada, monkeypatch):
    with monkeypatch.context() as failing:
        failing.setattr(ada["wiki_vault"], "delete_entity_md",
                        lambda *args, **kwargs: (_ for _ in ()).throw(PermissionError("in use")))
        reviewed, command_id = _review(ada), str(uuid4())
        receipt = ada["api"].execute_knowledge_maintenance_command(
            {"command_id": command_id, "type": reviewed["action"], "payload": {
                "catalog_revision": reviewed["catalog_revision"], "targets": [], "source": reviewed["source"],
                "action_digest": reviewed["action_digest"], "review_id": "test-review"}},
            owner_id="owner", key=command_id, validate=lambda: None, validate_review=lambda command, review: None)
        assert receipt["status"] == "partial"
    assert ada["path"].is_file() and _offered(ada) == [command_id]

    _delete(ada, command_id)

    assert not ada["path"].exists() and _holding(ada["vault"], [TEXT]) == []


def test_a_file_in_use_is_never_called_deleted_and_can_be_tried_again(ada, monkeypatch):
    command_id = _forget(ada)
    locked = next(path for path in (ada["vault"] / "wiki" / ".row-bot-recovery").glob("*.retained")
                  if TEXT.encode() in path.read_bytes())
    unlink = Path.unlink

    def in_use(self, *args, **kwargs):
        if self == locked:
            raise PermissionError("in use")
        return unlink(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", in_use)
        assert _code(_delete, ada, command_id) == "knowledge_copy_not_deleted"
    assert locked.is_file() and _offered(ada) == [command_id]

    assert _delete(ada, command_id)["stays"] == [] and _holding(ada["vault"], [TEXT]) == []


def test_an_article_with_unsynced_edits_is_named_first_and_stays(ada):
    ada["path"].write_text(ada["path"].read_text(encoding="utf-8") + "\nNot synced.\n", encoding="utf-8")
    command_id = _forget(ada)
    assert _asked(ada, command_id)["unsynced"] == ["Ada"]

    assert _delete(ada, command_id)["stays"] == ["Ada"]

    assert _holding(ada["vault"], [TEXT]) == ["wiki/person/Ada.md"]


def test_old_lists_lose_a_short_memory_too(ada):
    kg, wiki = ada["kg"], ada["wiki_vault"]
    code = "XK7Q"  # As short as a gate's code, with letters no hash, id or date in the vault's files has.
    short = _learned(kg, "Gate", f"Gate {code}.")
    wiki.export_entity(kg.get_entity(short["id"]))
    wiki.rebuild_vault()
    assert "wiki/person/_index.md" in _holding(ada["vault"], [code])
    command_id = _forget(ada)

    _delete(ada, command_id)

    assert _holding(ada["vault"], [code]) == []


def test_a_folder_not_connected_is_named_and_its_copies_go_at_the_next_sweep_that_finds_it(ada, tmp_path):
    command_id = _forget(ada)
    ada["vault"].rename(tmp_path / "unplugged")
    assert _asked(ada, command_id)["away"] == ["vault"]

    assert _delete(ada, command_id)["away"] == ["vault"]
    assert _offered(ada) == [] and _holding(tmp_path / "unplugged", [TEXT])

    (tmp_path / "unplugged").rename(ada["vault"])
    kept_copies.sweep()

    assert _holding(ada["vault"], [TEXT]) == []


def test_a_vault_that_cannot_be_read_is_never_called_deleted(ada, monkeypatch):
    command_id = _forget(ada)
    with monkeypatch.context() as patch:
        patch.setattr(ada["wiki_vault"], "_read_manifest",
                      lambda *args, **kwargs: (_ for _ in ()).throw(OSError("unreadable")))
        assert _code(_asked, ada, command_id) == "knowledge_unavailable"
        assert _code(_delete, ada, command_id) == "knowledge_copy_not_deleted"
    assert _offered(ada) == [command_id]


def test_brought_back_the_memory_keeps_its_article(ada):
    command_id = _forget(ada)
    _undo(ada, command_id)

    _delete(ada, command_id)

    assert ada["kg"].get_entity(ada["id"]) and ada["path"].is_file() and _holding(ada["vault"], [TEXT])
