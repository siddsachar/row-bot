"""``search_memory`` with a category finds the memory of that category however many closer ones other categories have,
in every step of the search, and links from other categories still lead to it. Searches the real index.
"""
from __future__ import annotations

import json

import pytest

from tests.subsystem.knowledge_graph.test_project_memory_crowd import CROWD, QUESTION, _add, crowd  # noqa: F401

pytestmark = pytest.mark.subsystem


def _found(world, query: str, category: str) -> list[str]:
    return [memory["subject"] for memory in json.loads(world["tool"]._search_memory(query, category))]


@pytest.mark.parametrize("chat", ["in Orchard", "outside projects"])
def test_by_meaning(crowd, chat):  # noqa: F811
    if chat == "outside projects":
        crowd["monkeypatch"].setattr("row_bot.tool_outputs.current_thread_id", lambda: "")
    _add(crowd, "Orchard", "chat", [("own", "Irrigation pump", "Own: the pump needs a new valve.")], kind="project")
    _add(crowd, "Orchard", "chat", [(f"closer{n}", f"Tree {n}", f"Closer: tree {n}.") for n in range(CROWD)])
    _add(crowd, "Orchard", "chat", [(f"far{n}", f"Invoice {n}", f"Invoice {n} was paid.") for n in range(100)])
    crowd["kg"].rebuild_index()

    assert _found(crowd, QUESTION, "project") == ["Irrigation pump"]
    assert _found(crowd, QUESTION, " Project ") == ["Irrigation pump"]
    assert crowd["tool"]._search_memory(QUESTION, "event") == "No memories found matching that query."
    # Without a category, the ten closest, as before.
    assert len(everything := json.loads(crowd["tool"]._search_memory(QUESTION))) == 10
    assert {memory["category"] for memory in everything} == {"fact"}


@pytest.mark.parametrize("index", ["full text", "keywords"])
def test_by_words(crowd, index):  # noqa: F811
    _add(crowd, "Orchard", "chat", [("own", "Shed", "The pump and the valve are in the shed by the gate.")], kind="place")
    _add(crowd, "Orchard", "chat", [(f"valve{n}", f"Pump valve {n}", "Pump valve gasket.") for n in range(CROWD)])
    crowd["kg"].rebuild_index()
    crowd["kg"].rebuild_fts_index()
    if index == "keywords":
        crowd["monkeypatch"].setattr(crowd["kg"], "fts_search_entities", lambda *_a, **_kw: [])
    else:
        crowd["monkeypatch"].setattr(crowd["kg"], "_keyword_candidate_hits", lambda *_a, **_kw: [])

    assert _found(crowd, "pump valve", "place") == ["Shed"]


def test_by_links(crowd):  # noqa: F811
    """A place is found through the person the question names, and through a place only the category keeps in reach."""
    kg = crowd["kg"]
    kg._skip_reindex = False
    save = lambda kind, subject, text: kg.save_entity(kind, subject, text, source="extraction")["id"]  # noqa: E731
    mara, leeds = save("person", "Mara", "Closer: she plants pear trees."), save("place", "Leeds", "A city.")
    kg.add_relation(mara, leeds, "lives_in")
    assert _found(crowd, QUESTION, "place") == ["Leeds"]

    barn, yard = save("place", "Barn", "Own: the tools are kept there."), save("place", "Yard", "Behind the house.")
    kg.add_relation(barn, yard, "located_in")
    _add(crowd, "Orchard", "chat", [(f"closer{n}", f"Tree {n}", f"Closer: tree {n}.") for n in range(CROWD)])
    kg.rebuild_index()
    assert {"Barn", "Yard"} <= set(_found(crowd, QUESTION, "place"))
