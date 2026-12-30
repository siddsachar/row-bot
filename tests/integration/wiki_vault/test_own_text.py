"""What a person writes in an article stays theirs: a sync, an export and the clean-up never remove it.

Before 5.6 a sync marked the whole edited file as Row-Bot's, so the next export replaced it with the memory's own
text, and the clean-up deleted the only copy of the rest after 30 days.
"""
from __future__ import annotations

import json
import os
import time

import pytest

from tests.helpers.kept_copies import first_days_over

pytestmark = [pytest.mark.integration, pytest.mark.subsystem, pytest.mark.platform]

NOTE = "Ask about the lighthouse trip"
TEXT = "Ada keeps the harbour records and has plenty to say."


@pytest.fixture
def ada(wiki_stack):
    """Ada, connected to Bob, with a published article."""
    wiki, kg = wiki_stack["wiki_vault"], wiki_stack["kg"]
    wiki.set_enabled(True)
    bob = kg.save_entity("person", "Bob", "Bob looks after the boats down at the harbour.")
    entity = kg.save_entity("person", "Ada", TEXT, tags="harbour, records", properties={
        "status": "active", "memory_tier": "semantic", "evidence": []})
    kg.add_relation(entity["id"], bob["id"], "knows")
    wiki.export_entity(bob)
    path = wiki.export_entity(entity)
    assert "- knows → [[Bob]]" in path.read_text(encoding="utf-8")
    return {**wiki_stack, "id": entity["id"], "bob": bob["id"], "path": path}


def _edit(ada, change):
    text = change(ada["path"].read_text(encoding="utf-8"))
    ada["path"].write_text(text, encoding="utf-8", newline="")
    return text


def _sync(ada):
    return ada["wiki_vault"].sync_article(ada["id"], ada["path"])


def _export(ada, description=None):
    """The next export, after Row-Bot learned something newer if a description is given."""
    kg, wiki = ada["kg"], ada["wiki_vault"]
    if description:
        kg.update_entity(ada["id"], description)
    assert wiki.export_entity_projection(kg.get_entity(ada["id"])).complete
    return ada["path"].read_text(encoding="utf-8")


def _before_56(ada):
    """The vault as a 5.5 version leaves it: nothing says whose text is whose."""
    root = ada["vault"] / "wiki"
    manifest = json.loads((root / ".row-bot-ownership.json").read_text(encoding="utf-8"))
    for entry in manifest["files"].values():
        for key in ("wrote", "own", "edited"):
            entry.pop(key, None)
    (root / ".row-bot-ownership.json").write_text(json.dumps(manifest), encoding="utf-8")
    for sidecar in (root / ".row-bot-recovery").glob("*.json"):
        saved = json.loads(sidecar.read_text(encoding="utf-8"))
        for key in ("row_bot_only", "own", "carried", "entity_id"):
            saved.pop(key, None)
        sidecar.write_text(json.dumps(saved), encoding="utf-8")


def _after_thirty_days(ada):
    folder = ada["vault"] / "wiki" / ".row-bot-recovery"
    then = time.time() - 40 * 86400
    for copy in folder.iterdir():
        os.utime(copy, (then, then))
    first_days_over()
    with ada["wiki_vault"]._export_lock:
        ada["wiki_vault"].prune_recovery_copies()
    return [copy.read_text(encoding="utf-8") for copy in folder.glob("*.retained")]


OWN_TEXT = {
    "a section below Connections": lambda text: f"{text}\n## My notes\n\n{NOTE}\n\n- call first\n- bring the map\n",
    "text between sections": lambda text: f"{text}\n{NOTE}\n\n## Later\n\nMore of the same.\n",
    "text above the links": lambda text: text.replace("## Connections\n", f"## Connections\n\n{NOTE}\n"),
    "a property": lambda text: text.replace("\nsource:", f"\nmood: {NOTE}\nseen:\n  - spring\n  - autumn\nsource:"),
    "text above the title": lambda text: text.replace("\n# Ada", f"\n> {NOTE}\n\n# Ada"),
}


@pytest.mark.parametrize("where", OWN_TEXT)
def test_text_outside_the_memory_survives_a_sync_and_every_export(ada, where):
    _edit(ada, OWN_TEXT[where])
    assert _sync(ada) is None

    first = _export(ada, "Ada moved the harbour records to the new office.")

    assert first.count(NOTE) == 1 and "new office" in first
    assert first.count("- knows → [[Bob]]") == 1 and first.count("## Connections") == 1
    assert NOTE not in ada["kg"].get_entity(ada["id"])["description"]
    assert _export(ada) == first


def test_a_section_above_connections_goes_into_the_memory_and_stays_in_the_article(ada):
    _edit(ada, lambda text: text.replace(TEXT, f"{TEXT}\n\n## Trips\n\n{NOTE}"))
    assert _sync(ada) is None

    text = _export(ada)

    assert NOTE in ada["kg"].get_entity(ada["id"])["description"]
    assert text.count(NOTE) == 1 and text.index("## Trips") < text.index("## Connections")
    assert _export(ada) == text


def test_everything_at_once_round_trips_and_a_second_edit_replaces_only_what_changed(ada):
    def everything(text):
        for number, change in enumerate(OWN_TEXT.values()):
            text = change(text).replace(NOTE, f"note {number}")
        return text.replace(TEXT, f"{TEXT}\n\n## Trips\n\nnote 9")

    _edit(ada, everything)
    assert _sync(ada) is None
    text = _export(ada)
    notes = ["note 0", "note 1", "note 2", "note 3", "note 4", "note 9"]
    assert [text.count(note) for note in notes] == [1] * 6
    for line in ("- call first", "- bring the map", "## Later", "  - spring", "  - autumn"):
        assert text.count(line) == 1, line
    assert _export(ada) == text
    ada["wiki_vault"].rebuild_vault()
    assert ada["path"].read_text(encoding="utf-8") == text

    _edit(ada, lambda text: text.replace("note 0", "note zero"))
    assert _sync(ada) is None
    assert _export(ada) == text.replace("note 0", "note zero").replace(
        next(line for line in text.split("\n") if line.startswith("updated:")),
        f"updated: {ada['kg'].get_entity(ada['id'])['updated_at']}",
    ).replace(
        next(line for line in text.split("\n") if line.startswith("last_user_modified_at:")),
        next(line for line in ada["path"].read_text(encoding="utf-8").split("\n")
             if line.startswith("last_user_modified_at:")),
    )


NOT_TAKEN = {
    "an added connection": (lambda text: f"{text.rstrip()}\n- likes {NOTE}\n", "connection"),
    "an added connection after a gap": (lambda text: f"{text.rstrip()}\n\n- likes → [[Bob]]\n", "connection"),
    "a changed connection": (lambda text: text.replace("- knows →", "- met →"), "connection"),
    "a removed connection": (lambda text: text.replace("- knows → [[Bob]]\n", ""), "connection"),
    "a note under a connection": (lambda text: text.replace("[[Bob]]", f"[[Bob]]\n  - {NOTE}"), "connection"),
    "another title": (lambda text: text.replace("# Ada", "# Ada of the harbour"), "title"),
    "a changed property of Row-Bot's": (lambda text: text.replace('memory_tier: "semantic"', "memory_tier: gold"),
                                        "details"),
    "a status no memory has": (lambda text: text.replace('status: "active"', "status: someday"), "details"),
    "a kind no memory has": (lambda text: text.replace("type: person", "type: sailor"), "details"),
    "no properties": (lambda text: text[text.index("# Ada"):], "unreadable"),
    "a name without its closing quote": (lambda text: text.replace('subject: "Ada"', 'subject: "Ada'), "unreadable"),
    "a name without its colon": (lambda text: text.replace('subject: "Ada"', 'subject "Ada"'), "unreadable"),
    "no name": (lambda text: text.replace('subject: "Ada"', "subject:"), "unreadable"),
    "a list without its end": (lambda text: text.replace("'records']", "'records'"), "unreadable"),
    "a property of their own that says nothing": (lambda text: text.replace("\nsource:", '\nmood: "calm\nsource:'),
                                                 "unreadable"),
}


@pytest.mark.parametrize("edit", NOT_TAKEN)
def test_an_edit_row_bot_cannot_take_leaves_the_article_and_the_memory_alone(ada, edit):
    change, reason = NOT_TAKEN[edit]
    before = ada["path"].read_text(encoding="utf-8")
    _edit(ada, lambda text: change(text).replace(TEXT, f"{TEXT} And more."))
    edited, memory = ada["path"].read_bytes(), ada["kg"].get_entity(ada["id"])
    assert edited.decode("utf-8") != before

    assert _sync(ada) == reason

    assert ada["path"].read_bytes() == edited and ada["kg"].get_entity(ada["id"]) == memory
    assert [item["status"] for item in ada["wiki_vault"].check_vault_sync()] == ["edited"]  # Still not synced.
    ada["kg"].update_entity(ada["id"], "Row-Bot learned something newer about Ada and the harbour.")
    assert not ada["wiki_vault"].export_entity_projection(ada["kg"].get_entity(ada["id"])).complete
    assert ada["path"].read_bytes() == edited
    assert _sync(ada) in {reason, "both_changed"}
    assert ada["path"].read_bytes() == edited


def test_lines_row_bot_writes_itself_never_stop_a_sync(ada):
    """Row-Bot doesn't quote a source, so one with a colon and a space is no YAML; nobody broke that article."""
    ada["kg"].update_entity(ada["id"], TEXT, source="import: harbour list", aliases="Ada \"H\" O'Neil")
    assert "\nsource: import: harbour list\n" in _export(ada)
    _edit(ada, lambda text: text.replace(TEXT, f"{TEXT} And more."))

    assert _sync(ada) is None

    saved = ada["kg"].get_entity(ada["id"])
    assert (saved["subject"], saved["source"]) == ("Ada", "import: harbour list")
    assert saved["description"] == f"{TEXT} And more."


@pytest.mark.parametrize("written, name", [("'Ada H'", "Ada H"), ("Ada H", "Ada H"), ("1984", "1984"),
                                           ('"Ada \\u2693 \\ud83d\\ude00"', "Ada \u2693 \U0001f600")])
def test_a_name_is_read_however_it_is_quoted(ada, written, name):
    _edit(ada, lambda text: text.replace('subject: "Ada"', f"subject: {written}"))

    assert _sync(ada) is None
    assert ada["kg"].get_entity(ada["id"])["subject"] == name


def test_a_sync_leaves_tags_and_aliases_without_stray_quotes(ada):
    ada["kg"].update_entity(ada["id"], TEXT, aliases="Ada H, O'Ada")
    _export(ada)
    _edit(ada, lambda text: text.replace(TEXT, f"{TEXT} And more."))
    assert _sync(ada) is None

    saved = ada["kg"].get_entity(ada["id"])
    assert (saved["tags"], saved["aliases"]) == ("harbour, records", "Ada H, O'Ada")


def test_two_edits_that_disagree_leave_the_article(ada):
    _edit(ada, lambda text: text.replace(TEXT, "Ada sold the records."))
    ada["kg"].update_entity(ada["id"], "Ada burned the records last year.")
    edited = ada["path"].read_bytes()

    assert _sync(ada) == "both_changed"
    assert ada["path"].read_bytes() == edited


def test_properties_an_editor_rewrote_sync_without_losing_any(ada):
    """Obsidian writes every property again when one is added: lists one item to a line, quotes gone."""
    def rewritten(text):
        for old, new in (("tags: ['harbour', 'records']", "tags:\n  - harbour\n  - records"), ('"Ada"', "Ada"),
                         ('"active"', "active"), ('"semantic"', "semantic"), ("evidence: []", "evidence:\n  []"),
                         ("\nsource:", f"\nmood: {NOTE}\nsource:")):
            assert old in text, old
            text = text.replace(old, new)
        return text.replace("\n", "\r\n")

    _edit(ada, rewritten)
    assert _sync(ada) is None

    saved = ada["kg"].get_entity(ada["id"])
    assert (saved["subject"], saved["tags"], saved["description"]) == ("Ada", "harbour, records", TEXT)
    text = _export(ada)
    assert text.count(NOTE) == 1 and "- knows → [[Bob]]" in text


def test_notes_follow_a_renamed_memory_and_keep_the_article_of_a_short_one(ada):
    wiki, kg = ada["wiki_vault"], ada["kg"]
    _edit(ada, OWN_TEXT["a section below Connections"])
    assert _sync(ada) is None
    _export(ada)

    renamed = wiki.export_entity(kg.update_entity(ada["id"], TEXT, subject="Ada Harbour"))
    assert renamed.name == "Ada Harbour.md" and not ada["path"].exists()
    assert renamed.read_text(encoding="utf-8").count(NOTE) == 1

    short = wiki.export_entity(kg.update_entity(ada["id"], "Too short."))
    assert short == renamed and NOTE in short.read_text(encoding="utf-8")
    assert wiki.rebuild_vault()["complete"]
    assert NOTE in short.read_text(encoding="utf-8")


def test_notes_stay_when_the_last_connection_goes_and_when_one_comes_back(ada):
    kg = ada["kg"]
    _edit(ada, OWN_TEXT["a section below Connections"])
    assert _sync(ada) is None
    for relation in kg.get_relations(ada["id"]):
        kg.delete_relation(relation["id"])

    alone = _export(ada, "Ada works alone at the harbour these days.")
    assert alone.count(NOTE) == 1 and "## Connections" not in alone
    _edit(ada, lambda text: text.replace("works alone", "worked alone"))
    assert _sync(ada) is None
    assert kg.get_entity(ada["id"])["description"] == "Ada worked alone at the harbour these days."

    kg.add_relation(ada["id"], ada["bob"], "knows")
    text = _export(ada)
    assert text.count(NOTE) == 1 and text.index("## Connections") < text.index(NOTE)


@pytest.mark.parametrize("where", OWN_TEXT)
def test_an_article_synced_before_56_keeps_its_text_at_the_first_export(ada, where):
    _edit(ada, OWN_TEXT[where])
    assert _sync(ada) is None
    _before_56(ada)

    text = _export(ada, "Ada moved the harbour records to the new office.")

    assert text.count(NOTE) == 1 and text.count("- knows → [[Bob]]") == 1
    assert _export(ada) == text


def test_an_untouched_article_from_before_56_gets_nothing_extra(ada):
    _before_56(ada)
    for relation in ada["kg"].get_relations(ada["id"]):
        ada["kg"].delete_relation(relation["id"])

    text = _export(ada, "Ada works alone at the harbour these days.")

    assert "knows" not in text and "Connections" not in text


def test_the_clean_up_keeps_a_copy_until_a_persons_text_is_all_in_the_article(ada):
    _export(ada, "Ada moved the harbour records to the new office.")  # A copy of Row-Bot's own text alone.
    _edit(ada, OWN_TEXT["a section below Connections"])
    assert _sync(ada) is None
    _export(ada, "Ada moved the harbour records once more, to the tower.")

    ada["path"].write_text(ada["path"].read_text(encoding="utf-8").replace(NOTE, ""), encoding="utf-8")
    kept = _after_thirty_days(ada)
    assert len(kept) == 1 and NOTE in kept[0]

    ada["path"].write_text(ada["path"].read_text(encoding="utf-8") + f"\n{NOTE}\n", encoding="utf-8")
    assert _after_thirty_days(ada) == []


def test_the_clean_up_leaves_copies_from_before_56_and_says_which_hold_lost_notes(ada):
    wiki = ada["wiki_vault"]
    _edit(ada, OWN_TEXT["a section below Connections"])
    assert _sync(ada) is None
    _export(ada, "Ada moved the harbour records to the new office.")
    assert wiki.older_own_copies(ada["vault"]) == []  # The article still has the notes.
    _before_56(ada)
    text = ada["path"].read_text(encoding="utf-8")
    ada["path"].write_text(text[:text.index("## My notes")], encoding="utf-8")  # As a 5.5 export left it.

    kept = _after_thirty_days(ada)

    assert any(NOTE in copy for copy in kept)
    [(article, name)] = wiki.older_own_copies(ada["vault"])
    assert article == "person/Ada.md"
    assert NOTE in (ada["vault"] / "wiki" / ".row-bot-recovery" / name).read_text(encoding="utf-8")
    ada["path"].write_text(text, encoding="utf-8")  # Put back: nothing left to say.
    assert wiki.older_own_copies(ada["vault"]) == []
