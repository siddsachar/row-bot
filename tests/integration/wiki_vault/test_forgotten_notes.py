"""Forget takes the memory's own text out of the vault after its 30 days; what the person wrote stays theirs.

Run through the reviewed Forget and Undo commands the dialogs use, never by calling the clean-up's parts.
"""
from __future__ import annotations

import json
import os
import time
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

from tests.helpers.kept_copies import first_days_over
from tests.integration.wiki_vault.test_own_text import NOTE, OWN_TEXT, _before_56, _edit

pytestmark = [pytest.mark.integration, pytest.mark.subsystem, pytest.mark.platform]

TEXT = "Ada keeps the harbour records and has plenty to say."
LATER = "Ada moved the harbour records to the new office."
CHAT = "chat:chat-a"  # Whose words a change brings: the chat's that is forgotten, so the memory goes with it.


@pytest.fixture
def ada(wiki_stack, tmp_path, monkeypatch, reload_for_data_dir):
    """Ada, learned in a chat and connected to Bob, with a published article."""
    from row_bot import tasks
    from row_bot.application import knowledge_commands

    monkeypatch.setattr(tasks, "_DB_PATH", str(tmp_path / "tasks.db"))
    monkeypatch.setattr(tasks, "_SCHEMA_READY_PATH", None)
    wiki, kg = wiki_stack["wiki_vault"], wiki_stack["kg"]
    # As in the app, each change exports by itself; only the search index stays out of it.
    for name in ("_upsert_index", "_remove_from_index", "rebuild_index"):
        monkeypatch.setattr(kg, name, lambda *args, **kwargs: None)
    kg._skip_reindex = False
    wiki.set_enabled(True)
    bob = kg.save_entity("person", "Bob", "Bob looks after the boats down at the harbour.")
    entity = _learned(kg, "Ada", TEXT)
    kg.add_relation(entity["id"], bob["id"], "knows")
    wiki.export_entity(bob)
    path = wiki.export_entity(entity)
    return {**wiki_stack, "id": entity["id"], "bob": bob["id"], "path": path, "api": knowledge_commands}


def _learned(kg, subject, text):
    return kg.save_entity("person", subject, text, properties={
        "status": "active", "source_thread_id": "chat-a", "source_context": {"kind": "thread", "thread_id": "chat-a"}})


def _sync(ada):
    return ada["wiki_vault"].sync_article(ada["id"], ada["path"])


def _with_note(ada, where="a section below Connections"):
    _edit(ada, OWN_TEXT[where])
    assert _sync(ada) is None


def _learn_more(ada, text=LATER):
    """Something newer replaces the article, so an older copy of it is put aside."""
    ada["kg"].update_entity(ada["id"], text, origin=CHAT)
    assert ada["wiki_vault"].export_entity_projection(ada["kg"].get_entity(ada["id"])).complete


def _review(ada, action="knowledge.forget_source"):
    payload = {"catalog_revision": "0" * 64, "targets": [], "source": {"kind": "chat", "id": "chat-a"}}
    if action == "knowledge.delete_all":
        from row_bot import knowledge_views
        payload = {"catalog_revision": knowledge_views.list_saved_entities(limit=1).revision, "targets": []}
    return ada["api"].read_knowledge_maintenance_review(action, payload, validate=lambda: None)


def _run(ada, reviewed):
    command = {"command_id": str(uuid4()), "type": reviewed["action"], "payload": {
        "catalog_revision": reviewed["catalog_revision"], "targets": [], "action_digest": reviewed["action_digest"],
        "review_id": "test-review", **({"source": reviewed["source"]} if "source" in reviewed else {})}}
    receipt = ada["api"].execute_knowledge_maintenance_command(
        command, owner_id="owner", key=command["command_id"], validate=lambda: None,
        validate_review=lambda command, review: None)
    assert receipt["status"] == "completed", receipt
    return command["command_id"]


def _forget(ada):
    return _run(ada, _review(ada))


def _undo(ada, command_id):
    return ada["api"].undo_forget_source(command_id=command_id, validate=lambda: None)


def _thirty_days_later(vault):
    """The sweep that runs while Row-Bot does, over a vault whose copies are 40 days old."""
    from row_bot import kept_copies

    then = time.time() - 40 * 86400
    for path in (vault / "wiki" / ".row-bot-recovery").iterdir():
        os.utime(path, (then, then))
    first_days_over()
    kept_copies.sweep()


def _holding(vault, words):
    """Every file under the vault with any of these words in it, or in its name."""
    return sorted(path.relative_to(vault).as_posix() for path in vault.rglob("*") if path.is_file()
                  and any(word.encode("utf-8") in path.read_bytes() for word in words))


def _notes(ada):
    return {path.name: path.read_text(encoding="utf-8") for path in (ada["vault"] / "Kept notes").glob("*")}


@pytest.mark.parametrize("where", OWN_TEXT)
def test_the_memorys_text_goes_after_thirty_days_and_the_notes_stay(ada, where):
    _with_note(ada, where)
    _learn_more(ada)
    reviewed = _review(ada)
    assert reviewed["vault"] == {"notes": ["Ada"], "unsynced": [], "whole": [], "notes_count": 1,
                                 "unsynced_count": 0, "whole_count": 0, "away": [], "away_count": 0,
                                 "synced": [], "synced_count": 0, "folder": "Kept notes"}

    _run(ada, reviewed)

    [(name, text)] = _notes(ada).items()
    assert name == "Ada.md" and text.count(NOTE) == 1
    assert "harbour records" not in text and "knows" not in text
    assert _holding(ada["vault"], [TEXT, LATER])  # Its copy waits its 30 days.
    _thirty_days_later(ada["vault"])
    assert _holding(ada["vault"], [TEXT, LATER, "harbour records"]) == []
    assert _notes(ada) == {name: text}


def test_without_notes_nothing_is_said_or_kept(ada):
    _learn_more(ada)
    assert _review(ada)["vault"] is None

    _forget(ada)
    _thirty_days_later(ada["vault"])

    assert _notes(ada) == {} and _holding(ada["vault"], [TEXT, LATER]) == []


def test_a_short_memorys_text_leaves_the_list_of_its_kind(ada):
    ada["kg"].update_entity(ada["id"], "Likes kippers.", origin=CHAT)
    ada["wiki_vault"].export_entity(ada["kg"].get_entity(ada["id"]))
    index = ada["vault"] / "wiki" / "person" / "_index.md"
    assert "Likes kippers." in index.read_text(encoding="utf-8")

    _forget(ada)

    assert "kippers" not in index.read_text(encoding="utf-8")
    _thirty_days_later(ada["vault"])
    assert _holding(ada["vault"], ["kippers", TEXT]) == []


def test_syncing_an_article_nobody_changed_does_nothing(ada):
    wiki = ada["wiki_vault"]
    before, saved = wiki._read_manifest(), ada["kg"].get_entity(ada["id"])

    assert _sync(ada) is None

    assert wiki._read_manifest() == before and ada["kg"].get_entity(ada["id"]) == saved
    assert _review(ada)["vault"] is None, "not taken for an edited one"


def _short(ada, text="Likes kippers."):
    ada["kg"].update_entity(ada["id"], text, origin=CHAT)
    index = ada["vault"] / "wiki" / "person" / "_index.md"
    assert text in index.read_text(encoding="utf-8")
    return index


@pytest.mark.parametrize("change", [
    {"description": LATER}, {"description": LATER, "subject": "Ada Lovelace"},
    {"description": "Likes kippers.", "subject": "Ada Lovelace"},
    {"description": "Likes kippers.", "entity_type": "fact"}, {"description": LATER, "entity_type": "fact"},
], ids=["longer", "longer and renamed", "renamed", "another kind", "longer and another kind"])
@pytest.mark.parametrize("together", [False, True], ids=["one save", "a batch"])
def test_a_list_drops_a_short_text_when_its_memory_changes(ada, change, together):
    kg, wiki = ada["kg"], ada["wiki_vault"]
    index = _short(ada)

    kg._skip_reindex = together
    kg.update_entity(ada["id"], **change, origin=CHAT)
    if together:
        assert wiki.export_entities_projection([kg.get_entity(ada["id"])])[0].complete
        kg._skip_reindex = False

    listed = index.read_text(encoding="utf-8")
    assert "- **Ada**" not in listed and "[[Bob]]" in listed
    _forget(ada)
    _thirty_days_later(ada["vault"])
    assert _holding(ada["vault"], ["kippers", TEXT, LATER]) == []


def test_a_list_drops_the_text_when_the_article_was_edited_too(ada):
    index = _short(ada)
    (index.parent / "Ada.md").write_text("Somebody else's file\n", encoding="utf-8")

    ada["kg"].update_entity(ada["id"], LATER)

    assert "kippers" not in index.read_text(encoding="utf-8")


def test_the_list_links_the_newest_article_when_an_edit_keeps_an_older_one(ada):
    wiki, index = ada["wiki_vault"], ada["vault"] / "wiki" / "person" / "_index.md"
    wiki.rebuild_vault()
    _edit(ada, OWN_TEXT["a section below Connections"])
    ada["kg"].update_entity(ada["id"], TEXT, subject="A new name")  # Sorts before the old one.
    assert ada["path"].is_file() and (index.parent / "A new name.md").is_file()

    wiki.rebuild_vault()
    ada["kg"].update_entity(ada["bob"], "Bob looks after the boats and the nets.")

    listed = index.read_text(encoding="utf-8")
    assert "- [[A new name]]" in listed and "[[Ada" not in listed


def _stale(ada, line="- **Ada before**: Likes kippers."):
    """A list an older version left: it still has a memory under the name it had once."""
    wiki = ada["wiki_vault"]
    with wiki._export_lock:
        manifest = wiki._read_manifest()
        text = wiki._render_type_index("person", list(ada["kg"].iter_entities_snapshot("person")),
                                       wiki._article_names(manifest)) + line + "\n"
        wiki._publish(manifest, {"person/_index.md": wiki._stage(text)})
    path = ada["vault"] / "wiki" / "person" / "_index.md"
    assert "kippers" in path.read_text(encoding="utf-8")
    return path


@pytest.mark.parametrize("enabled", [True, False], ids=["vault on", "vault off"])
def test_a_forget_and_the_clean_up_put_an_older_versions_list_right(ada, enabled):
    from row_bot import kept_copies
    index = _stale(ada)
    ada["wiki_vault"].set_enabled(enabled)
    kept_copies.sweep()
    assert "kippers" not in index.read_text(encoding="utf-8") and "[[Bob]]" in index.read_text(encoding="utf-8")

    index = _stale(ada)
    _forget(ada)
    assert "kippers" not in index.read_text(encoding="utf-8") and "[[Bob]]" in index.read_text(encoding="utf-8")
    _thirty_days_later(ada["vault"])
    assert _holding(ada["vault"], ["kippers", TEXT]) == []


def test_a_list_in_a_vault_that_is_off_gets_nothing_new(ada):
    from row_bot import kept_copies
    index = _stale(ada)
    ada["wiki_vault"].set_enabled(False)
    ada["kg"].save_entity("person", "Carol", "Likes herring.")
    kept_copies.sweep()

    listed = index.read_text(encoding="utf-8")
    assert "kippers" not in listed and "Carol" not in listed and "[[Bob]]" in listed


@pytest.mark.parametrize("person", ["edits", "replaces", "deletes"])
def test_a_list_the_person_changed_stays_and_row_bots_own_copy_of_it_goes(ada, person):
    index = _stale(ada)
    mine = index.read_text(encoding="utf-8").replace("- **Ada before**: Likes kippers.", NOTE)
    if person == "edits":
        with index.open("r+", encoding="utf-8", newline="") as handle:
            handle.write(mine)
            handle.truncate()
    else:
        index.unlink()
        if person == "replaces":
            index.write_text(mine, encoding="utf-8")
    _forget(ada)
    _thirty_days_later(ada["vault"])

    assert _holding(ada["vault"], ["kippers", TEXT]) == []
    if person != "deletes":
        assert NOTE in index.read_text(encoding="utf-8")


def test_an_edited_list_with_an_earlier_name_is_said_to_stay(ada):
    index = _stale(ada)
    index.write_text(index.read_text(encoding="utf-8") + f"\n{NOTE}\n", encoding="utf-8")

    assert _review(ada)["vault"]["unsynced"] == ["the list of kind “person”"]


def test_a_list_that_cannot_be_written_is_not_called_deleted(ada, monkeypatch):
    _stale(ada)
    wiki, rename = ada["wiki_vault"], os.rename

    def in_use(source, target):
        if str(source).endswith("_index.md"):
            raise PermissionError("in use")
        return rename(source, target)

    monkeypatch.setattr(os, "rename", in_use)
    with pytest.raises(AssertionError, match="partial"):
        _forget(ada)
    assert wiki.delete_copies_now([ada["id"]]).failed == ["the list of kind “person”"]
    monkeypatch.setattr(os, "rename", rename)
    assert wiki.delete_copies_now([ada["id"]]).failed == []
    assert _holding(ada["vault"], ["kippers", TEXT]) == []


@pytest.mark.parametrize("where", OWN_TEXT)
def test_undo_puts_the_notes_back_in_the_article(ada, where):
    _with_note(ada, where)
    _learn_more(ada)
    before = ada["path"].read_text(encoding="utf-8")

    command_id = _forget(ada)
    assert not ada["path"].exists() and _notes(ada)
    _undo(ada, command_id)

    assert ada["path"].read_text(encoding="utf-8") == before
    assert _notes(ada) == {}


def test_a_notes_file_the_person_changed_stays_after_an_undo(ada):
    _with_note(ada)
    command_id = _forget(ada)
    file = ada["vault"] / "Kept notes" / "Ada.md"
    file.write_text(file.read_text(encoding="utf-8") + "\nAnd the ferry.\n", encoding="utf-8")

    _undo(ada, command_id)

    assert NOTE in ada["path"].read_text(encoding="utf-8")
    assert "And the ferry." in file.read_text(encoding="utf-8")


def test_a_note_deleted_after_an_undo_does_not_come_back_at_the_next_forget(ada):
    _with_note(ada)
    _undo(ada, _forget(ada))
    text = ada["path"].read_text(encoding="utf-8")
    _edit(ada, lambda text: text[:text.index("## My notes")])
    assert NOTE in text and _sync(ada) is None

    _forget(ada)
    _thirty_days_later(ada["vault"])

    assert _notes(ada) == {} and _holding(ada["vault"], [NOTE, TEXT]) == []


def test_an_edited_article_no_sync_took_is_named_and_never_brings_the_memory_back(ada):
    wiki, kg = ada["wiki_vault"], ada["kg"]
    _edit(ada, OWN_TEXT["a section below Connections"])
    edited = ada["path"].read_bytes()
    reviewed = _review(ada)
    assert reviewed["vault"]["unsynced"] == ["Ada"] and reviewed["vault"]["notes"] == []

    _run(ada, reviewed)

    assert ada["path"].read_bytes() == edited and _notes(ada) == {}
    assert _sync(ada) == "forgotten"
    assert wiki.rebuild_vault()["complete"]
    kg.repair_projections()
    _thirty_days_later(ada["vault"])
    assert kg.get_entity(ada["id"]) is None and ada["path"].read_bytes() == edited
    # Row-Bot doesn't read it either: it said it won't recall what was forgotten.
    assert wiki.search_vault("harbour records") == [] and wiki.read_article("Ada") is None
    assert [hit["title"] for hit in wiki.search_vault("boats")] == ["Bob"]
    assert _holding(ada["vault"], [TEXT]) == ["wiki/person/Ada.md"]  # Nowhere else.

    ada["path"].unlink()  # The person deletes it: no copy of it is left behind.
    _thirty_days_later(ada["vault"])
    assert _holding(ada["vault"], [TEXT, NOTE]) == []


def test_an_undo_makes_an_edited_article_syncable_again(ada):
    _edit(ada, OWN_TEXT["a section below Connections"])
    _undo(ada, _forget(ada))

    assert ada["wiki_vault"].search_vault("harbour records")
    assert _sync(ada) is None
    assert NOTE in ada["path"].read_text(encoding="utf-8")


def _copy_from_before_56(ada, change=None):
    """Ada's article as a 5.5 sync left it in recovery, its memory deleted since."""
    _edit(ada, change or OWN_TEXT["a section below Connections"])
    assert _sync(ada) is None
    _learn_more(ada)
    _before_56(ada)
    ada["path"].write_text(ada["path"].read_text(encoding="utf-8").replace(NOTE, ""), encoding="utf-8")
    ada["path"].unlink()  # Its export had dropped the notes, and 5.5 retired it.
    conn = ada["kg"]._get_conn()
    conn.execute("DELETE FROM entities WHERE id=?", (ada["id"],))
    conn.commit()
    conn.close()


def test_a_copy_from_before_56_is_split_once_its_memory_is_gone(ada):
    _copy_from_before_56(ada)

    _thirty_days_later(ada["vault"])

    [text] = _notes(ada).values()
    assert text.count(NOTE) == 1 and "- call first" in text
    # Nothing says who wrote a line that looks like Row-Bot's connection: it is shown, not dropped.
    assert "Lines that may be yours" in text and "- knows → [[Bob]]" in text
    assert _holding(ada["vault"], [TEXT, LATER]) == []


@pytest.mark.parametrize("change", [
    lambda text: f"{text}\n## Connections\n\n{NOTE}\n",
    lambda text: text.replace("\n# Ada", "\n#Ada").replace("subject:", "about:") + NOTE,
], ids=["two Connections headings", "no title"])
def test_a_copy_that_cannot_be_split_stays_whole_and_is_listed(ada, change):
    _copy_from_before_56(ada)
    folder = ada["vault"] / "wiki" / ".row-bot-recovery"
    copies = {path: change(path.read_text(encoding="utf-8")) for path in folder.glob("*.retained")
              if NOTE in path.read_text(encoding="utf-8")}
    for copy, text in copies.items():
        copy.write_text(text, encoding="utf-8")
        sidecar = copy.with_suffix(".json")
        sidecar.write_text(json.dumps({**json.loads(sidecar.read_text(encoding="utf-8")),
                                       "expected_hash": sha256(copy.read_bytes()).hexdigest()}), encoding="utf-8")

    _thirty_days_later(ada["vault"])

    assert copies and all(copy.read_text(encoding="utf-8") == text for copy, text in copies.items())
    assert not any(NOTE in text for text in _notes(ada).values())
    items = [item for item in ada["wiki_vault"].kept_notes() if item.whole]
    assert {(item.name, item.file) for item in items} == {("Ada", copy.name) for copy in copies}
    assert all(ada["wiki_vault"].delete_kept_notes(item.id) for item in items)
    assert _holding(ada["vault"], [TEXT, NOTE]) == []


def test_a_notes_file_that_cannot_be_written_leaves_every_copy(ada, monkeypatch):
    wiki = ada["wiki_vault"]
    _with_note(ada)
    write = wiki._write_notes

    def full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(wiki, "_write_notes", full)
    _forget(ada)
    _thirty_days_later(ada["vault"])
    assert any(name.endswith(".retained") for name in _holding(ada["vault"], [NOTE]))

    monkeypatch.setattr(wiki, "_write_notes", write)
    _thirty_days_later(ada["vault"])
    assert _holding(ada["vault"], [NOTE]) == ["Kept notes/Ada.md", "wiki/.row-bot-ownership.json"]


def test_deleting_a_notes_file_takes_the_notes_from_the_copies_too(ada):
    wiki = ada["wiki_vault"]
    _with_note(ada)
    command_id = _forget(ada)
    [item] = wiki.kept_notes()
    assert (item.name, item.folder, item.whole) == ("Ada", "Kept notes", False)

    assert wiki.delete_kept_notes(item.id) is True

    assert _holding(ada["vault"], [NOTE, TEXT]) == [] and wiki.kept_notes() == []
    assert wiki.delete_kept_notes(item.id) is False
    _undo(ada, command_id)  # The memory still comes back; the notes they deleted don't.
    text = ada["path"].read_text(encoding="utf-8")
    assert TEXT in text and NOTE not in text


def test_a_notes_file_never_takes_the_name_of_another(ada):
    theirs = ada["vault"] / "Kept notes" / "Ada.md"
    theirs.parent.mkdir()
    theirs.write_text("My own page.", encoding="utf-8")
    _with_note(ada)

    _forget(ada)

    assert theirs.read_text(encoding="utf-8") == "My own page."
    assert NOTE in _notes(ada)["Ada (2).md"]


def test_delete_all_keeps_the_notes_alone(ada):
    _with_note(ada)
    _learn_more(ada)
    reviewed = _review(ada, "knowledge.delete_all")
    assert reviewed["vault"]["notes"] == ["Ada"]

    _run(ada, reviewed)

    assert _holding(ada["vault"], [TEXT, LATER, "looks after the boats"]) == []
    assert NOTE in _notes(ada)["Ada.md"]


def test_the_copies_can_go_today(ada):
    _with_note(ada)
    _forget(ada)
    assert _holding(ada["vault"], [TEXT])

    assert ada["wiki_vault"].copies_left([ada["id"]]) == ada["wiki_vault"].CopiesLeft([], [], [], [])
    assert ada["wiki_vault"].delete_copies_now([ada["id"]]) == ada["wiki_vault"].CopiesLeft([], [], [], [])

    assert _holding(ada["vault"], [TEXT]) == [] and NOTE in _notes(ada)["Ada.md"]


def test_a_copy_that_cannot_go_today_is_told_apart_from_one_that_stays(ada, monkeypatch):
    wiki = ada["wiki_vault"]
    _with_note(ada)
    _learn_more(ada)
    _forget(ada)
    with monkeypatch.context() as held:
        unlink = Path.unlink

        def in_use(path, *args, **kwargs):
            if path.suffix == ".retained":
                raise PermissionError("open in another app")
            return unlink(path, *args, **kwargs)

        held.setattr(Path, "unlink", in_use)
        left = wiki.delete_copies_now([ada["id"]])
    assert (left.stay, left.failed, left.away) == ([], ["Ada"], [])
    assert _holding(ada["vault"], [TEXT])

    assert wiki.delete_copies_now([ada["id"]]) == wiki.CopiesLeft([], [], [], [])
    assert _holding(ada["vault"], [TEXT]) == []


def test_a_copy_that_cannot_be_opened_is_reported(ada, monkeypatch):
    wiki = ada["wiki_vault"]
    _forget(ada)
    monkeypatch.setattr(wiki, "_known_copies", {})  # As in an app that has just started.
    with monkeypatch.context() as held:
        opened, read = Path.open, Path.read_bytes

        def locked(real):
            def open_one(path, *args, **kwargs):
                if path.suffix == ".candidate":
                    raise PermissionError("open in another app")
                return real(path, *args, **kwargs)
            return open_one

        held.setattr(Path, "open", locked(opened))
        held.setattr(Path, "read_bytes", locked(read))
        assert wiki.copies_left([ada["id"]]).failed == ["a copy Row-Bot can’t open"]
        assert "a copy Row-Bot can’t open" in wiki.delete_copies_now([ada["id"]]).failed
    assert _holding(ada["vault"], [TEXT])

    assert wiki.delete_copies_now([ada["id"]]) == wiki.CopiesLeft([], [], [], [])
    assert _holding(ada["vault"], [TEXT]) == []


def test_a_copy_that_cannot_be_split_is_named_before_it_is_kept_today(ada):
    wiki = ada["wiki_vault"]
    _copy_from_before_56(ada)
    for copy in (ada["vault"] / "wiki" / ".row-bot-recovery").glob("*.retained"):
        if NOTE in copy.read_text(encoding="utf-8"):
            copy.write_text(copy.read_text(encoding="utf-8") + "\nedited\n", encoding="utf-8")
    before = {path: path.read_bytes() for path in ada["vault"].rglob("*") if path.is_file()}

    named = wiki.copies_left([ada["id"]])

    assert named == wiki.CopiesLeft(["Ada"], [], [], [])
    assert before == {path: path.read_bytes() for path in ada["vault"].rglob("*") if path.is_file()}
    assert wiki.delete_copies_now([ada["id"]]) == named


def test_a_memory_saved_again_keeps_its_copies(ada):
    _with_note(ada)
    command_id = _forget(ada)
    _undo(ada, command_id)
    before = _holding(ada["vault"], [TEXT])

    assert ada["wiki_vault"].delete_copies_now([ada["id"]]) == ada["wiki_vault"].CopiesLeft([], [], [], [])

    assert before and _holding(ada["vault"], [TEXT]) == before


def test_the_review_only_reads_and_a_vault_changed_since_is_asked_about_again(ada):
    _with_note(ada)
    before = {path: path.read_bytes() for path in ada["vault"].rglob("*") if path.is_file()}
    reviewed = _review(ada)
    assert before == {path: path.read_bytes() for path in ada["vault"].rglob("*") if path.is_file()}

    ada["path"].write_text(ada["path"].read_text(encoding="utf-8") + "\nAdded since.\n", encoding="utf-8")
    with pytest.raises(Exception) as refused:
        _run(ada, reviewed)

    assert getattr(refused.value, "code", "") == "knowledge_changed"
    assert ada["kg"].get_entity(ada["id"]) is not None
    assert _review(ada)["vault"]["unsynced"] == ["Ada"]


def test_a_review_makes_no_vault_folder(ada, tmp_path):
    wiki = ada["wiki_vault"]
    wiki.set_enabled(False)
    wiki.set_vault_path(str(tmp_path / "never made"))
    ada["vault"].rename(tmp_path / "gone")

    reviewed = _review(ada)["vault"]

    assert reviewed["away"] == [ada["vault"].name] and not reviewed["notes"] and not reviewed["unsynced"]
    assert not (tmp_path / "never made").exists() and not ada["vault"].exists()


def test_a_saved_memorys_copy_goes_once_its_notes_are_all_in_the_article(ada):
    """After 30 days: it used to stay for good, with the memory's old text in it."""
    _with_note(ada)
    _learn_more(ada)
    assert [name for name in _holding(ada["vault"], [TEXT]) if name.endswith(".retained")]
    ada["path"].write_text(ada["path"].read_text(encoding="utf-8").replace(NOTE, ""), encoding="utf-8")
    _thirty_days_later(ada["vault"])
    assert _holding(ada["vault"], [TEXT]), "the article hasn't the note: the copy is the only one with it"

    ada["path"].write_text(ada["path"].read_text(encoding="utf-8") + f"\n{NOTE}\n", encoding="utf-8")
    _thirty_days_later(ada["vault"])

    assert _holding(ada["vault"], [TEXT]) == [] and NOTE in ada["path"].read_text(encoding="utf-8")


CODE = "Gate 4417."


def _with_a_short_memory(ada):
    """Code, too short for an article: its text is in its kind's list, and in that list's copies."""
    short = _learned(ada["kg"], "Code", CODE)
    ada["wiki_vault"].rebuild_vault()
    return short["id"]


def test_deleting_the_copies_now_takes_a_short_memorys_text_from_the_lists_copies(ada):
    ids = [ada["id"], _with_a_short_memory(ada)]
    _forget(ada)
    assert any(".row-bot-recovery" in name for name in _holding(ada["vault"], [CODE]))
    wiki = ada["wiki_vault"]

    assert wiki.copies_left(ids) == wiki.delete_copies_now(ids) == wiki.CopiesLeft([], [], [], [])

    assert _holding(ada["vault"], [CODE, TEXT]) == []


def test_a_lists_copy_from_before_56_goes_after_thirty_days(ada):
    _with_a_short_memory(ada)
    _forget(ada)
    for sidecar in (ada["vault"] / "wiki" / ".row-bot-recovery").glob("*.json"):
        note = json.loads(sidecar.read_text(encoding="utf-8"))
        sidecar.write_text(json.dumps({name: note[name] for name in ("original", "expected_hash", "retained")}),
                           encoding="utf-8")

    _thirty_days_later(ada["vault"])

    assert _holding(ada["vault"], [CODE]) == []


def test_a_list_edited_by_hand_stays_and_is_named(ada):
    short = _with_a_short_memory(ada)
    path = ada["vault"] / "wiki" / "person" / "_index.md"
    path.write_text(path.read_text(encoding="utf-8") + f"\n{NOTE}\n", encoding="utf-8")
    assert _review(ada)["vault"]["unsynced"] == ["the list of kind “person”"]
    _forget(ada)

    left = ada["wiki_vault"].delete_copies_now([ada["id"], short])

    assert (left.stay, left.edited, left.failed) == ([], ["the list of kind “person”"], [])
    assert NOTE in path.read_text(encoding="utf-8")


def test_an_article_that_was_not_taken_back_goes_with_the_copies(ada, monkeypatch):
    with monkeypatch.context() as failed:
        failed.setattr(ada["kg"], "_wiki_delete_entity", lambda entity: None)
        _forget(ada)
    assert ada["path"].is_file()

    assert ada["wiki_vault"].delete_copies_now([ada["id"]]) == ada["wiki_vault"].CopiesLeft([], [], [], [])

    assert _holding(ada["vault"], [TEXT]) == []


def test_a_folder_that_is_not_there_is_named_until_its_copies_would_be_over(ada, tmp_path):
    wiki = ada["wiki_vault"]
    _forget(ada)
    ada["vault"].rename(tmp_path / "unplugged")
    name = ada["vault"].name
    entity = {"id": ada["id"], "entity_type": "person", "subject": "Ada"}

    assert wiki.copies_left([ada["id"]]).away == wiki.delete_copies_now([ada["id"]]).away == [name]
    assert wiki.deletion_leaves([entity])["away"] == [name]

    # Its drive is there, so the folder was moved or deleted: it isn't named for ever.
    seen = wiki._CONFIG_PATH.with_name("wiki_vaults_seen.json")
    seen.write_text(json.dumps({folder: at - 31 * 86400 for folder, at in json.loads(
        seen.read_text(encoding="utf-8")).items()}), encoding="utf-8")
    assert wiki.copies_left([ada["id"]]).away == wiki.deletion_leaves([entity])["away"] == []

    (tmp_path / "unplugged").rename(ada["vault"])
    assert wiki.delete_copies_now([ada["id"]]) == wiki.CopiesLeft([], [], [], [])
    assert _holding(ada["vault"], [TEXT]) == []


def test_copies_deleted_today_in_a_folder_that_is_away_go_when_it_is_back(ada, tmp_path):
    """The next sweep that finds the folder deletes them, not one 30 days later; also with the forget made meanwhile."""
    from row_bot import kept_copies
    wiki, away = ada["wiki_vault"], tmp_path / "unplugged"
    _with_note(ada)
    _learn_more(ada)
    ada["vault"].rename(away)
    _forget(ada)
    assert not ada["vault"].exists(), "nothing is written where the vault should be"
    assert wiki.delete_copies_now([ada["id"]]).away == [ada["vault"].name]
    assert _holding(away, [TEXT])

    kept_copies.sweep()
    away.rename(ada["vault"])
    kept_copies.sweep()

    assert _holding(ada["vault"], [TEXT, "new office"]) == []
    assert NOTE in _notes(ada)["Ada.md"]


def test_a_forget_with_the_vaults_drive_missing_is_not_called_finished(ada, tmp_path):
    from row_bot import kept_copies
    wiki = ada["wiki_vault"]
    drive = tmp_path / "drive"
    wiki.set_vault_path(str(drive / "Notes"))
    wiki.rebuild_vault()
    drive.rename(tmp_path / "taken out")

    assert _review(ada)["vault"]["away"] == ["Notes"]
    entity = ada["kg"].get_entity(ada["id"])
    assert ada["kg"].delete_entity(ada["id"])
    with pytest.raises(OSError):
        wiki.delete_entity_md(entity, only_if_entity_absent=True)
    assert not drive.exists()

    (tmp_path / "taken out").rename(drive)
    kept_copies.sweep()
    wiki.delete_copies_now([ada["id"]])
    assert _holding(drive, [TEXT]) == _holding(ada["vault"], [TEXT]) == []


def test_an_empty_folder_where_a_drive_was_mounted_counts_as_away(ada, tmp_path):
    wiki = ada["wiki_vault"]
    _forget(ada)
    ada["vault"].rename(tmp_path / "unmounted")
    ada["vault"].mkdir()

    assert wiki.delete_copies_now([ada["id"]]).away == [ada["vault"].name]
    assert list(ada["vault"].iterdir()) == []


@pytest.fixture
def alone(ada):
    """Ada without a connection, so without that heading in the article."""
    for relation in ada["kg"].get_relations(ada["id"]):
        ada["kg"].delete_relation(relation["id"])
    ada["wiki_vault"].export_entity(ada["kg"].get_entity(ada["id"]))
    assert "## Connections" not in ada["path"].read_text(encoding="utf-8")
    return ada


def test_a_section_in_an_article_without_links_is_the_persons(alone):
    article = f"## My notes\n\n{NOTE}\n\n### Later\n\n- one more"
    alone["path"].write_text(alone["path"].read_text(encoding="utf-8").rstrip() + f"\n\n{article}\n", encoding="utf-8")
    assert alone["wiki_vault"].sync_article(alone["id"], alone["path"]) is None
    assert alone["kg"].get_entity(alone["id"])["description"] == TEXT

    _learn_more(alone)
    text = alone["path"].read_text(encoding="utf-8")
    assert "new office" in text and article in text
    alone["path"].write_text(text.replace("one more", "one more thing"), encoding="utf-8")
    assert alone["wiki_vault"].sync_article(alone["id"], alone["path"]) is None
    assert "one more" not in alone["kg"].get_entity(alone["id"])["description"]

    reviewed = _review(alone)
    assert reviewed["vault"]["notes"] == ["Ada"] and reviewed["vault"]["synced"] == []
    _run(alone, reviewed)
    _thirty_days_later(alone["vault"])

    assert _holding(alone["vault"], [TEXT, "new office"]) == []
    assert NOTE in _notes(alone)["Ada.md"] and "one more thing" in _notes(alone)["Ada.md"]


@pytest.mark.parametrize("edit", [
    lambda text: text.replace(TEXT, f"{TEXT}\n\nShe also keeps the keys."),
    lambda text: text.replace(TEXT, f"## At the harbour\n\n{TEXT}"),
    lambda text: text.replace(TEXT, f"{TEXT}\n\n```\n# not a heading\n```"),
], ids=["a paragraph", "a heading above the memory's text", "code"])
def test_an_edit_of_the_text_itself_still_goes_into_the_memory(alone, edit):
    alone["path"].write_text(edit(alone["path"].read_text(encoding="utf-8")), encoding="utf-8")
    assert alone["wiki_vault"].sync_article(alone["id"], alone["path"]) is None

    assert alone["kg"].get_entity(alone["id"])["description"] == edit(TEXT)


def test_a_section_an_older_version_synced_is_said_to_go(alone):
    kg = alone["kg"]
    kg.update_entity(alone["id"], f"{TEXT}\n\n## My notes\n\n{NOTE}", origin=CHAT)
    alone["wiki_vault"].export_entity(kg.get_entity(alone["id"]))

    reviewed = _review(alone)
    assert reviewed["vault"]["synced"] == ["Ada"] and reviewed["vault"]["notes"] == []

    entity = kg.get_entity(alone["id"])
    _run(alone, reviewed)
    leaves = alone["wiki_vault"].deletion_leaves
    assert leaves([entity])["synced"] == ["Ada"], "the copies still have it"
    _thirty_days_later(alone["vault"])
    assert _holding(alone["vault"], [TEXT, NOTE]) == []
    assert leaves([entity])["synced"] == []


def test_a_section_is_said_to_go_when_the_folder_is_away(alone, tmp_path):
    entity = {**alone["kg"].get_entity(alone["id"]), "description": f"{TEXT}\n\n## My notes\n\n{NOTE}"}
    _forget(alone)
    alone["vault"].rename(tmp_path / "unplugged")

    assert alone["wiki_vault"].deletion_leaves([entity])["synced"] == ["Ada"]


def test_a_folder_on_a_missing_drive_is_always_named(ada, tmp_path):
    wiki = ada["wiki_vault"]
    wiki.set_vault_path(str(tmp_path / "drive" / "Notes"))
    _forget(ada)
    assert wiki.copies_left([ada["id"]]).away == []
    (tmp_path / "drive").rename(tmp_path / "taken out")

    assert wiki.copies_left([ada["id"]]).away == ["Notes"]


def test_the_clean_up_reaches_a_vault_turned_off_and_a_folder_used_before(ada, tmp_path):
    wiki, kg, old = ada["wiki_vault"], ada["kg"], ada["vault"]
    _with_note(ada)
    wiki.set_vault_path(str(tmp_path / "moved"))
    wiki.rebuild_vault()
    wiki.set_enabled(False)
    new = tmp_path / "moved"
    assert _holding(new, [TEXT]) and _holding(old, [TEXT])
    assert _review(ada)["vault"]["notes"] == ["Ada"]

    _forget(ada)
    _thirty_days_later(old)
    _thirty_days_later(new)

    assert _holding(new, [TEXT]) == [] and _holding(old, [TEXT]) == []
    assert NOTE in (old / "Kept notes" / "Ada.md").read_text(encoding="utf-8")
    assert [item.folder for item in wiki.kept_notes()] == ["vault/Kept notes"]
    assert kg.get_entity(ada["bob"]) and (new / "wiki" / "person" / "Bob.md").is_file()


@pytest.mark.parametrize("undone", [False, True])
def test_a_folder_that_was_away_is_cleaned_once_it_is_back(ada, tmp_path, undone):
    """An unplugged drive, with a vault used before on it."""
    wiki, old, away = ada["wiki_vault"], ada["vault"], tmp_path / "unplugged"
    _with_note(ada)
    article = ada["path"].read_bytes()
    wiki.set_vault_path(str(tmp_path / "moved"))
    wiki.rebuild_vault()
    old.rename(away)
    command_id = _forget(ada)
    if undone:
        _undo(ada, command_id)
    _thirty_days_later(tmp_path / "moved")
    assert _holding(away, [TEXT])

    away.rename(old)
    _thirty_days_later(old)
    _thirty_days_later(old)

    if undone:
        assert ada["path"].read_bytes() == article
    else:
        assert _holding(old, [TEXT]) == [] and NOTE in _notes(ada)["Ada.md"]


def test_an_article_left_when_the_vault_was_off_goes_at_the_next_sweep(ada, monkeypatch):
    """Before 5.6 a delete with the vault off left the article, and nothing took it back later."""
    with monkeypatch.context() as before:
        before.setattr(ada["kg"], "_wiki_delete_entity", lambda entity: None)
        _forget(ada)
    assert ada["path"].is_file()

    _thirty_days_later(ada["vault"])
    _thirty_days_later(ada["vault"])

    assert _holding(ada["vault"], [TEXT]) == []


def test_an_old_hashed_copy_goes_with_its_memory(ada):
    folder = ada["vault"] / "raw" / ".row-bot-retired" / "hashed-names-2026-10-01" / "person"
    folder.mkdir(parents=True)
    mine, bobs = folder / f"entity-{'a' * 64}.md", folder / f"entity-{'b' * 64}.md"
    mine.write_text(OWN_TEXT["a property"](ada["path"].read_text(encoding="utf-8")), encoding="utf-8")
    bobs.write_text((ada["vault"] / "wiki" / "person" / "Bob.md").read_text(encoding="utf-8"), encoding="utf-8")
    then = time.time() + 3600  # Written well after its memory was saved, so a person may have been in it.
    os.utime(mine, (then, then))

    _forget(ada)
    _thirty_days_later(ada["vault"])

    assert not mine.exists() and bobs.is_file()
    assert any(NOTE in text for text in _notes(ada).values())
    assert _holding(ada["vault"], [TEXT]) == []


def test_the_naming_tidy_keeps_the_article_of_a_short_memory_with_notes(ada):
    wiki, kg = ada["wiki_vault"], ada["kg"]
    _with_note(ada)
    kg.update_entity(ada["id"], "Too short.")
    wiki.export_entity(kg.get_entity(ada["id"]))
    hashed = ada["path"].with_name(f"{wiki._entity_filename(ada['id'])}.md")
    ada["path"].rename(hashed)
    manifest_path = ada["vault"] / "wiki" / ".row-bot-ownership.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][f"person/{hashed.name}"] = manifest["files"].pop("person/Ada.md")
    manifest.pop("naming")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    wiki.tidy_vault()

    assert NOTE in ada["path"].read_text(encoding="utf-8")


def test_a_linked_notes_folder_is_never_written_through(ada, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    try:
        Path(ada["vault"] / "Kept notes").symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip("this account can't make links")
    _with_note(ada)

    _forget(ada)
    _thirty_days_later(ada["vault"])

    assert list(elsewhere.iterdir()) == []
    assert any(name.endswith(".retained") for name in _holding(ada["vault"], [NOTE]))
