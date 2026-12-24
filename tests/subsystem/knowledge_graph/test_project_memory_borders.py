"""What a project taught Row-Bot stays in the project, by whichever way a chat reads it (5.6 P5): the names in a
recalled memory's links, a memory found by name, the wiki, a surface. A project that can't be read is never "no
project", for a chat or for a memory.
"""
# ruff: noqa: F811 -- the shared fixture.
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from tests.subsystem.knowledge_graph.test_project_document_memories import world  # noqa: F401

pytestmark = pytest.mark.subsystem


def _in_chat(world, name: str) -> None:
    import row_bot.tool_outputs as tool_outputs

    world["monkeypatch"].setattr(tool_outputs, "current_thread_id", lambda: world["chats"][name])


def _learned(world, project: str, subject: str, text: str, kind: str = "person") -> dict:
    """A memory a chat in *project* taught, or a general one (``""``)."""
    return world["kg"].save_entity(kind, subject, text, source="extraction",
                                   properties={"chat_project_id": world[project]} if project else {})


def _locked(*_args, **_kwargs):
    raise sqlite3.OperationalError("database is locked")


def _recall(world, chat: str, text: str):
    return world["policy"].build_auto_recall(text, [], thread_id=world["chats"][chat], runtime_surface="agent",
                                             context_window=200_000)


@pytest.fixture
def linked(world):
    """Leeds is general memory; Mara, whom Orchard's chats taught, lives there. Only Mara matches a question about
    pears, so Leeds is found through the link between them."""
    kg = world["kg"]
    mara = _learned(world, "Orchard", "Mara Ellis", "Mara Ellis prunes the pear trees.")
    leeds = _learned(world, "", "Leeds", "A city in the north.", "place")
    kg.add_relation(mara["id"], leeds["id"], "lives_in")

    def only_mara(query, top_k=5, threshold=0.5, *, for_auto_recall=False, stats=None):
        if stats is not None:
            stats["mean"] = 0.4
        return [{**kg.get_entity(mara["id"]), "score": 0.95}]

    world["monkeypatch"].setattr(kg, "semantic_search", only_mara)
    return world


@pytest.mark.parametrize(("chat", "named"), [("Orchard", True), ("none", True), ("Fleet", False)])
def test_a_recalled_memorys_links_name_no_other_projects_memory(linked, chat, named):
    _in_chat(linked, chat)

    found = linked["tool"]._search_memory("Who prunes the pear trees?")

    assert "Leeds" in found
    assert ("Mara Ellis → lives_in → Leeds" in found, "Mara Ellis" in found) == (named, named)


def test_a_memory_recalled_only_through_a_left_out_one_doesnt_say_so(linked):
    decision = _recall(linked, "Fleet", "Help me decide what to do about the pear trees this winter")

    block = linked["policy"].format_recall_block(decision.selected)
    assert "Leeds" in block and "Mara Ellis" not in block


def test_a_name_two_projects_share_means_this_projects_memory(world):
    kg, tool = world["kg"], world["tool"]
    raj = {name: _learned(world, name, "Raj", f"Raj works on {name}.") for name in ("Orchard", "Fleet")}
    van = _learned(world, "Fleet", "The van", "The van needs a service.", "fact")
    assert kg.find_by_subject(None, "Raj")["id"] == raj["Fleet"]["id"]  # the one looked at first

    _in_chat(world, "Orchard")
    assert "Raj" in tool._explore_connections("Raj")
    assert "not found" in tool._link_memories("Raj", "The van", "drives")
    assert "not found" in tool._link_memories("Raj", van["id"], "drives")
    pears = _learned(world, "", "Pears", "Pears ripen in October.", "concept")
    assert "successfully" in tool._link_memories("Raj", "Pears", "grows")

    assert [link["peer_id"] for link in kg.get_relations(pears["id"])] == [raj["Orchard"]["id"]]
    assert kg.get_relations(van["id"]) == []


@pytest.fixture
def unread_chat(world):
    """Which project the chats are in can't be read just now."""
    _learned(world, "Orchard", "Mara Ellis", "Mara Ellis prunes the pear trees.")
    _learned(world, "", "Pear season", "The pear trees are pruned in winter.", "fact")
    world["monkeypatch"].setattr(world["chat_projects"], "project_of", _locked)
    return world


def test_a_chat_whose_project_cant_be_read_recalls_general_memory_only_and_says_so(unread_chat):
    _in_chat(unread_chat, "Fleet")

    subjects = [memory["subject"] for memory in _recall(unread_chat, "Fleet", "Who prunes the pear trees?").selected]
    assert subjects == ["Pear season"]
    for answer in (unread_chat["tool"]._search_memory("pear trees"), unread_chat["tool"]._list_memories()):
        assert "Pear season" in answer and "Mara Ellis" not in answer
        assert "some memories were left out" in answer


def test_a_chat_whose_project_cant_be_read_saves_nothing_as_general_memory(unread_chat):
    _in_chat(unread_chat, "Orchard")
    before = unread_chat["kg"].count_entities()

    answer = unread_chat["tool"]._save_memory("person", "Raj", "Raj buys the pears.")

    assert answer.startswith("Error: nothing was saved")
    assert unread_chat["kg"].count_entities() == before


def test_reading_chats_waits_when_a_chats_project_cant_be_read(world, monkeypatch):
    """What a chat taught is saved with its project, on a later run, instead of as general memory now."""
    from row_bot import models

    extraction, kg = world["extraction"], world["kg"]
    monkeypatch.setattr(models, "_current_model", "model:ollama:fixture-model")
    monkeypatch.setattr(extraction, "_get_thread_messages", lambda tid, **_kwargs: (
        [{"role": "user", "content": "Mara Ellis prunes the pear trees.", "id": "m1"}]
        if tid == world["chats"]["Orchard"] else []))
    monkeypatch.setattr(extraction, "_extract_from_conversation", lambda _text, **_kwargs: [
        {"category": "person", "subject": "Mara Ellis", "content": "Mara Ellis prunes the pear trees."}])
    readable = world["chat_projects"].project_of
    monkeypatch.setattr(world["chat_projects"], "project_of", _locked)

    extraction.run_extraction()
    assert kg.find_by_subject(None, "Mara Ellis") is None

    monkeypatch.setattr(world["chat_projects"], "project_of", readable)
    extraction.run_extraction()
    from row_bot.project_memory import Scopes

    assert Scopes().of(kg.find_by_subject(None, "Mara Ellis")) == {world["Orchard"]}


@pytest.fixture
def wiki(world, tmp_path, reload_for_data_dir):
    """The wiki holds an article on Mara (Orchard's), one on Raj from each project, one on Leeds, and a note."""
    (vault,) = reload_for_data_dir(None, "row_bot.wiki_vault")
    vault.set_vault_path(str(tmp_path / "vault"))
    vault.set_enabled(True)
    kg = world["kg"]
    more = " There is more than enough about it here to be worth an article of its own."
    mara = _learned(world, "Orchard", "Mara Ellis", "Mara Ellis prunes the pear trees." + more)
    leeds = _learned(world, "", "Leeds", "Leeds has pear trees." + more, "place")
    for name in ("Orchard", "Fleet"):
        _learned(world, name, "Raj", f"Raj buys pear trees for {name}." + more)
    kg.add_relation(mara["id"], leeds["id"], "lives_in")
    vault.rebuild_vault()
    (tmp_path / "vault" / "wiki" / "My note.md").write_text("# My note\n\nAsk about the pear trees.", encoding="utf-8")
    return world


def test_the_wiki_shows_a_projects_chat_no_other_projects_article(wiki):
    from row_bot.tools import wiki_tool

    _in_chat(wiki, "Fleet")
    found = wiki_tool._search_wiki("pear trees")
    assert "Leeds" in found and "My note" in found and "Raj" in found
    assert "Mara" not in found and "for Orchard" not in found
    assert "No wiki articles" in wiki_tool._search_wiki("prunes")
    assert "No wiki article" in wiki_tool._read_article("Mara Ellis")
    for listing in ("_index", "_INDEX", "index"):
        assert "No wiki article" in wiki_tool._read_article(listing)
    assert "for Fleet" in wiki_tool._read_article("Raj")
    leeds = wiki_tool._read_article("Leeds")
    assert "Leeds has pear trees" in leeds and "Mara" not in leeds
    assert "Mara" not in wiki_tool._search_wiki("lives_in")

    _in_chat(wiki, "Orchard")
    assert "for Orchard" in wiki_tool._read_article("Raj")
    assert "Mara Ellis" in wiki_tool._read_article("Leeds")

    _in_chat(wiki, "none")
    assert "prunes" in wiki_tool._read_article("Mara Ellis")
    assert "Mara" in wiki_tool._search_wiki("prunes")


def test_a_surface_in_a_projects_chat_shows_no_other_projects_memory(world):
    from row_bot.application.surface_sources import resolve

    _learned(world, "Orchard", "Mara Ellis", "Mara Ellis prunes the pear trees.")
    _learned(world, "", "Pear season", "The pear trees are pruned in winter.", "fact")
    sources = {"/people": {"@call": "rowbot.memory", "args": {"query": "pear trees"}}}

    def shown(chat: str) -> set[str]:
        values, problems = resolve(sources, world["chats"][chat])
        assert not problems
        return {row["subject"] for row in values["/people"]}

    assert shown("Fleet") == {"Pear season"}
    assert shown("Orchard") == shown("none") == {"Mara Ellis", "Pear season"}


def test_a_deleted_projects_memories_become_general_later_when_they_cant_be_changed_now(world, monkeypatch):
    kg, projects = world["kg"], world["chat_projects"]
    _learned(world, "Orchard", "Mara Ellis", "Mara Ellis prunes the pear trees.")
    projects.hold_deletion(world["Orchard"])
    ended = datetime.now(timezone.utc) + timedelta(days=1)
    from row_bot.project_memory import Scopes

    with monkeypatch.context() as unreadable:
        unreadable.setattr(kg, "entities_with_property", _locked)
        assert projects.finish_held_deletions(now=ended) == 0
    assert Scopes().of(kg.find_by_subject(None, "Mara Ellis")) == {world["Orchard"]}

    assert projects.finish_held_deletions(now=ended) == 1
    assert Scopes().of(kg.find_by_subject(None, "Mara Ellis")) == frozenset()


def test_merging_duplicates_keeps_each_projects_memory(world, monkeypatch):
    kg = world["kg"]
    for project in ("Orchard", "Fleet", "Fleet"):
        # save_entity makes a second memory of the same name.
        _learned(world, project, "Raj", "Raj buys the trees.")

    assert kg.consolidate_duplicates() == 1

    from row_bot.project_memory import Scopes

    scopes = Scopes()
    assert sorted(next(iter(scopes.of(entity))) for entity in kg.list_entities()) == sorted(
        [world["Orchard"], world["Fleet"]])
