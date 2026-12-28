"""U82: a vault folder that isn't there (moved, or on an unplugged drive) is never made again; what waited is written
once it is back or chosen again."""
import hashlib
import json
from pathlib import Path

import pytest

from row_bot import kept_copies

pytestmark = [pytest.mark.integration, pytest.mark.subsystem, pytest.mark.platform]

LONG = "keeps bees behind the bakery and sells the honey."


def _save(stack, name):
    """Save a memory with the vault's part of the save, which the fixture turns off with the search model's."""
    kg = stack["kg"]
    entity = kg.save_entity("person", name, f"{name} {LONG}")
    kg._skip_reindex = False
    try:
        kg._wiki_export_entity(entity)
    finally:
        kg._skip_reindex = True
    return entity


@pytest.fixture
def vault(wiki_stack):
    """A vault with one article, whose folder then goes away."""
    wiki_stack["wiki_vault"].set_enabled(True)
    ada = _save(wiki_stack, "Ada")
    assert (wiki_stack["vault"] / "wiki/person/Ada.md").is_file()
    wiki_stack["ada"] = ada
    wiki_stack["away"] = wiki_stack["vault"].with_name("elsewhere")
    wiki_stack["vault"].rename(wiki_stack["away"])
    return wiki_stack


def _files(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_nothing_is_written_or_made_while_the_folder_is_missing(vault):
    kg, wiki, before = vault["kg"], vault["wiki_vault"], _files(vault["away"])
    bram = _save(vault, "Bram")
    kg.delete_entity(vault["ada"]["id"])
    wiki.export_entity(bram)
    wiki.tidy_vault()
    wiki.clear_wiki_folder()
    kept_copies.sweep()
    kg.write_waiting_vault_work()
    repaired = kg.repair_projections()

    assert wiki.export_conversation("t1", [{"role": "user", "content": "Hello"}]) is None
    assert wiki.rebuild_vault() == {"error": wiki.FOLDER_AWAY}
    assert not vault["vault"].exists() and _files(vault["away"]) == before
    # It waits, and nothing else is told to repair anything meanwhile.
    assert repaired["pending"]["wiki"] and not repaired["wiki_enabled"]
    assert "wiki_projection_incomplete" not in repaired["failures"]


@pytest.mark.parametrize("chosen_again", [False, True], ids=["back", "chosen again where it is now"])
def test_what_waited_is_written_once_the_folder_is_there(vault, chosen_again):
    kg, wiki, away = vault["kg"], vault["wiki_vault"], vault["away"]
    note = away / "wiki/person/My own page.md"
    note.write_text("mine", encoding="utf-8")
    for number in range(3):
        _save(vault, f"Bram {number}")
    kg.delete_entity(vault["ada"]["id"])
    if chosen_again:
        cfg, revision = wiki.read_control_config()
        wiki.configure_vault(enabled=cfg["enabled"], vault_path=away, expected_revision=revision,
                             validate=lambda: None, proof={})
        folder = away
    else:
        away.rename(vault["vault"])
        folder = vault["vault"]

    kg.write_waiting_vault_work(batch=2)

    assert sorted(path.name for path in (folder / "wiki/person").glob("[!_]*.md")) == [
        "Bram 0.md", "Bram 1.md", "Bram 2.md", "My own page.md"]
    assert note.name == "My own page.md" and (folder / "wiki/person/My own page.md").read_text() == "mine"
    assert not kg.repair_projections()["pending"]["wiki"] and wiki.what_waits() is None


def test_delete_all_meanwhile_reaches_the_folder_once_it_is_back(vault):
    """Its articles, and their copies, held the deleted memories' text; the person's own page stays."""
    kg, wiki, away = vault["kg"], vault["wiki_vault"], vault["away"]
    (away / "wiki/person/My own page.md").write_text("mine", encoding="utf-8")
    assert kg.delete_all_entities() == 1
    assert not vault["vault"].exists() and (away / "wiki/person/Ada.md").is_file()
    away.rename(vault["vault"])

    kg.write_waiting_vault_work()

    left = {name: text for name, text in _files(vault["vault"]).items() if b"bakery" in text}
    assert left == {} and (vault["vault"] / "wiki/person/My own page.md").read_text() == "mine"


def test_work_that_never_waited_for_the_folder_is_left_to_the_usual_repair(wiki_stack):
    """Turning the vault on doesn't write every memory by itself: Rebuild vault files does."""
    kg, wiki = wiki_stack["kg"], wiki_stack["wiki_vault"]
    kg.save_entity("person", "Ada", f"Ada {LONG}")
    wiki.set_enabled(True)

    assert kg.write_waiting_vault_work() == 0
    assert not (wiki_stack["vault"] / "wiki/person/Ada.md").exists()


def test_the_default_folder_is_made_at_first_and_never_again(wiki_stack):
    wiki = wiki_stack["wiki_vault"]
    default = wiki_stack["data_dir"] / "vault"
    wiki._save_config({"enabled": True, "vault_path": str(default)})
    _save(wiki_stack, "Ada")
    assert (default / "wiki/person/Ada.md").is_file()

    default.rename(default.with_name("moved"))
    _save(wiki_stack, "Bram")
    assert not default.exists()


def _document(vault, jobs, extraction, name, text):
    """A document added while the folder is missing: its copy for the vault waits."""
    service = jobs.DocumentJobService()
    job = service.create_staging_job(service.create_batch(), 0, name)
    source = Path(job.staged_path)
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(text)
    job = service.complete_staging(job.id, hashlib.sha256(text).hexdigest(), len(text), source)
    assert extraction._copy_to_vault_raw(job.staged_path, job.stored_name, original_name=job.original_name,
                                         document_id=job.id, validate=lambda: None,
                                         expected_sha256=job.content_sha256) is None
    return job


@pytest.mark.parametrize("removed", [False, True])
def test_a_document_added_meanwhile_gets_its_copy_later(vault, reload_for_data_dir, removed, monkeypatch):
    jobs, extraction = reload_for_data_dir(vault["data_dir"], "row_bot.document_jobs", "row_bot.document_extraction")
    job = _document(vault, jobs, extraction, "Bees.txt", b"About bees")
    assert not vault["vault"].exists() and vault["wiki_vault"].what_waits() == {job.id}
    if removed:
        monkeypatch.setattr(jobs.DocumentJobService, "removed_document_ids", lambda self: {job.id})
    vault["away"].rename(vault["vault"])
    vault["kg"].write_waiting_vault_work()

    copy = vault["vault"] / "raw" / job.stored_name
    assert copy.is_file() is not removed and (removed or copy.read_bytes() == b"About bees")
    assert vault["wiki_vault"].what_waits() is None


@pytest.mark.parametrize("step", ["the copy", "its details", "forgetting it"])
def test_row_bot_closed_in_the_middle_makes_every_copy_the_next_time(vault, reload_for_data_dir, monkeypatch, step):
    from row_bot.developer import edits

    jobs, extraction = reload_for_data_dir(vault["data_dir"], "row_bot.document_jobs", "row_bot.document_extraction")
    texts = {b"About bees": "Bees.txt", b"About hives": "Hives.txt", b"About honey": "Honey.txt"}
    made = {_document(vault, jobs, extraction, name, text).id: text for text, name in texts.items()}
    first, second, third = sorted(made)
    wiki, kg = vault["wiki_vault"], vault["kg"]
    _save(vault, "Bram")
    vault["away"].rename(vault["vault"])

    class Closed(BaseException):
        """Row-Bot ends here: nothing after it runs, not even what handles errors."""

    rename, forget = edits._rename_edit_no_replace, wiki.stop_waiting

    def cut_rename(source, target, **more):
        if second in str(source) and str(source).endswith(".copying" if step == "the copy" else ".json"):
            raise Closed
        return rename(source, target, **more)

    def cut_forget(document=None):
        if document == second:
            raise Closed
        forget(document)

    with monkeypatch.context() as patch:
        if step == "forgetting it":
            patch.setattr(wiki, "stop_waiting", cut_forget)
        else:
            patch.setattr(edits, "_rename_edit_no_replace", cut_rename)
        with pytest.raises(Closed):
            kg.write_waiting_vault_work()
    assert wiki.what_waits() == {second, third}

    kg.write_waiting_vault_work()

    raw = vault["vault"] / "raw"
    assert sorted(path.read_bytes() for path in raw.iterdir() if path.is_file()) == sorted(texts)
    details = [json.loads(path.read_bytes()) for path in (raw / ".metadata").iterdir()]
    assert {item["document_id"]: item["original_name"] for item in details} == {
        document: texts[text] for document, text in made.items()}
    assert (vault["vault"] / "wiki/person/Bram.md").is_file() and wiki.what_waits() is None


def test_the_agent_and_the_checks_say_the_folder_is_missing(vault):
    from row_bot import status_checks
    from row_bot.tools import wiki_tool

    wiki = vault["wiki_vault"]
    assert wiki_tool._search_wiki("bees") == wiki_tool._read_article("Ada") == wiki.FOLDER_AWAY
    assert wiki_tool._export_conversation() == wiki.FOLDER_AWAY
    checked = status_checks.check_wiki_vault()
    assert (checked.status, checked.detail) == ("warn", "Row-Bot can't find its folder")
    assert not vault["vault"].exists()
