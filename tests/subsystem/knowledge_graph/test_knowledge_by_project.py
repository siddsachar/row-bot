"""Knowledge shows one project's memories, or general memory, however many others are saved and better linked: they are
chosen before the read's limit cuts, so "none here" is only said when it is true, and a search finds the rest.
"""
from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import asdict

import pytest

from row_bot import knowledge_views as views
from tests.subsystem.client_protocol.test_protocol_security import bootstrap, client_app
from tests.subsystem.knowledge_graph.test_project_memory_crowd import CROWD, _add, crowd  # noqa: F401

pytestmark = pytest.mark.subsystem

LIMIT = 10  # A quarter of the other project's memories, all of them better linked.


@pytest.fixture
def library(crowd, monkeypatch):  # noqa: F811
    """Fleet: forty linked memories. Orchard: one its chats taught and one its document did, linked. General: one."""
    kg = crowd["kg"]
    # A document in both projects too: its memory shows under each.
    crowd["chat_projects"].link_documents(crowd["Orchard"], ["in_both"])
    crowd["chat_projects"].link_documents(crowd["Fleet"], ["in_both"])
    trucks = _add(crowd, "Fleet", "chat", [(f"truck{n}", f"Truck {n}", "Checked.") for n in range(CROWD)])
    for first, second in zip(trucks, trucks[1:] + trucks[:1]):
        kg.add_relation(first, second, "uses")
    _add(crowd, "Orchard", "chat", [("pump", "Irrigation pump", "It needs a new valve.")])
    _add(crowd, "Orchard", "document", [("manual", "Pump manual", "The valve is 20 mm.")])
    conn = kg._get_conn()
    conn.execute("INSERT INTO entities(id,entity_type,subject,description,properties,source,created_at,updated_at) VALUES"
                 "('both','fact','Shared shed','Both keep tools there.','{}','document:in_both','a','a'),"
                 "('general','place','Leeds','A city with a valve museum.','not-json','manual','a','a')")
    conn.commit()
    conn.close()
    kg.add_relation("pump", "manual", "uses")
    kg.add_relation("pump", "general", "located_in")
    return crowd


def _links_unreadable(monkeypatch) -> None:
    def locked():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("row_bot.chat_projects.document_projects", locked)


def test_the_map_holds_a_projects_memories_behind_better_linked_ones(library):
    everything = views.read_knowledge_graph(limit=LIMIT)
    assert not {"manual", "both"} & {node.id for node in everything.nodes}  # Cut: they are the least linked.
    assert (everything.total_entities, everything.truncated) == (CROWD + 4, True)

    orchard = views.read_knowledge_graph(limit=LIMIT, project=library["Orchard"])

    assert {node.id for node in orchard.nodes} == {"pump", "manual", "both"}
    assert [(edge.source_id, edge.target_id) for edge in orchard.edges] == [("pump", "manual")]
    assert (orchard.project, orchard.total_entities, orchard.total_relations) == (library["Orchard"], 3, 1)
    assert orchard.truncated is False
    # What isn't the scope's own covers every saved memory, in every scope.
    for graph in (everything, orchard):
        assert graph.saved_entities == CROWD + 4 and graph.left_out == 0
        assert graph.status_counts.active == CROWD + 4
        assert graph.project_counts == {library["Fleet"]: CROWD + 1, library["Orchard"]: 3}


def test_a_scope_that_is_cut_says_how_many_it_has(library):
    fleet = views.read_knowledge_graph(limit=LIMIT, project=library["Fleet"])

    assert (fleet.shown_entities, fleet.total_entities, fleet.truncated) == (LIMIT, CROWD + 1, True)
    assert fleet.total_relations == CROWD
    assert {node.project_ids for node in fleet.nodes} == {(library["Fleet"],)}


def test_general_memory_and_an_empty_project(library):
    empty = library["chat_projects"].create_project("Writing")["id"]

    general = views.read_knowledge_graph(limit=LIMIT, project=views.GENERAL)
    assert [node.id for node in general.nodes] == ["general"] and general.total_entities == 1
    nothing = views.read_knowledge_graph(limit=LIMIT, project=empty)
    assert (nothing.nodes, nothing.edges, nothing.total_entities, nothing.truncated) == ((), (), 0, False)
    assert nothing.availability == "available" and nothing.saved_entities == CROWD + 4


def test_while_the_links_cant_be_read_documents_memories_are_in_no_scope_and_counted(library, monkeypatch):
    _links_unreadable(monkeypatch)

    for scope, shown in ((library["Orchard"], {"pump"}), (views.GENERAL, {"general"})):
        graph = views.read_knowledge_graph(limit=LIMIT, project=scope)
        assert {node.id for node in graph.nodes} == shown
        assert graph.left_out == 2
        assert views.list_saved_entities(project=scope).total == len(shown)


def test_a_search_covers_the_whole_scope_and_nothing_else(library):
    def found(query: str, project: str) -> set[str]:
        return {item.id for item in views.list_saved_entities(query=query, project=project).items}

    assert found("valve", library["Orchard"]) == {"pump", "manual"}
    assert found("valve", views.GENERAL) == {"general"}
    assert found("valve", "") == {"pump", "manual", "general"}
    assert found("valve", library["Fleet"]) == set()

    first = views.list_saved_entities(query="Truck", project=library["Fleet"], limit=30)
    rest = views.list_saved_entities(query="Truck", project=library["Fleet"], limit=30, cursor=first.next_cursor)
    assert first.total == CROWD and len({item.id for item in first.items + rest.items}) == CROWD
    with pytest.raises(views.KnowledgeViewError, match="cursor_expired"):
        views.list_saved_entities(query="Truck", project=library["Orchard"], limit=30, cursor=first.next_cursor)


def test_the_memory_named_so_comes_before_every_mention_of_it(library):
    _add(library, "Fleet", "chat", [
        ("a-mention", "Route", "Truck 7 takes it."), ("z-exact", "truck", "What the user calls the van."),
        ("z-within", "Old truck", "Sold.")])

    ids = [item.id for item in views.list_saved_entities(query="Truck", project=library["Fleet"], limit=100).items]

    assert ids[0] == "z-exact" and ids[-2:] == ["z-within", "a-mention"]
    assert ids[1:-2] == sorted(f"truck{number}" for number in range(CROWD))


def test_a_memorys_links_are_counted_as_they_are_saved(library):
    """Archived, deleted and gone memories, links both ways, several links between two, and one to itself."""
    kg = library["kg"]
    kg.add_relation("truck1", "truck0", "follows")  # Back the other way.
    kg.add_relation("truck0", "truck1", "follows")  # A second link of another kind.
    kg.add_relation("truck2", "general", "parked_in")
    kg.update_entity("truck3", "Sold.", properties={"status": "archived"})
    assert kg.delete_entity("truck5")
    conn = kg._get_conn()
    # What only an older or damaged file holds: a link to itself, and links whose other memory is gone.
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.executemany(
        "INSERT INTO relations(id,source_id,target_id,relation_type,created_at,updated_at) VALUES(?,?,?,'uses','a','a')",
        [("own", "truck7", "truck7"), ("gone-to", "truck8", "missing"), ("gone-from", "missing", "truck8")])
    conn.commit()
    links = Counter()
    for source, target in conn.execute("SELECT source_id,target_id FROM relations"):
        links.update([source, target])
    saved = {row[0]: row[1] for row in conn.execute("SELECT id,updated_at FROM entities")}
    conn.close()
    expected = sorted(sorted(saved), key=lambda entity: (links[entity], saved[entity]), reverse=True)

    graph = views.read_knowledge_graph(limit=1000)

    assert {node.id: node.relation_count for node in graph.nodes} == {entity: links[entity] for entity in saved}
    assert [node.id for node in graph.nodes] == expected  # The most linked first, then the newest.
    counted = {node.id: node.relation_count for node in graph.nodes}
    assert (counted["truck0"], counted["truck4"], counted["truck7"], counted["truck8"]) == (4, 1, 4, 4)
    assert next(node for node in graph.nodes if node.id == "truck3").status == "archived"
    assert "truck5" not in counted
    # The same counts inside a project, and after a cut.
    fleet = views.read_knowledge_graph(limit=5, project=library["Fleet"])
    assert [(node.id, node.relation_count) for node in fleet.nodes] == [
        (entity, links[entity]) for entity in expected if entity.startswith("truck") or entity == "both"][:5]


@pytest.mark.slow
def test_a_very_large_library_still_has_its_map_its_list_and_its_search(library, monkeypatch):
    """60,000 memories and their links: the map, the list and the search all stopped working before that."""
    monkeypatch.setattr(views, "_QUERY_SECONDS", 60)  # The work is what counts here, not a busy computer's clock.
    size = 60_000
    conn = library["kg"]._get_conn()
    conn.executemany(
        "INSERT INTO entities(id,entity_type,subject,description,properties,source,created_at,updated_at) "
        "VALUES(?,'fact',?,?,'{}','manual','a','a')",
        [(f"n{n}", f"Note {n}", "One of very many notes. " * 12) for n in range(size)])
    conn.executemany(
        "INSERT INTO relations(id,source_id,target_id,relation_type,created_at,updated_at) VALUES(?,?,?,'uses','a','a')",
        [(f"l{n}-{step}", f"n{n}", f"n{(n + step) % size}") for n in range(size) for step in (1, 7, 13)])
    conn.commit()
    conn.close()

    everything = views.read_knowledge_graph(limit=2000)
    assert (everything.availability, everything.total_entities) == ("available", size + CROWD + 4)
    assert len(everything.nodes) == 2000 and everything.nodes[0].relation_count == 6 and everything.edges
    orchard = views.read_knowledge_graph(limit=2000, project=library["Orchard"])
    assert {node.id for node in orchard.nodes} == {"pump", "manual", "both"}

    assert views.list_saved_entities().total == size + CROWD + 4
    assert [item.id for item in views.list_saved_entities(query="Note 59999").items] == ["n59999"]
    assert [item.id for item in views.list_saved_entities(query="valve", project=library["Orchard"]).items] == [
        "manual", "pump"]


def test_the_client_reads_one_project(library):
    client, _service, _ = client_app()
    with client:
        _, headers = bootstrap(client)

        def read(path: str, **params):
            return client.get(f"/api/v1/knowledge/{path}", headers=headers, params=params)

        graph = read("graph", limit=LIMIT, project=library["Orchard"])
        entities = read("entities", query="valve", project=library["Orchard"])
        refused = read("graph", project="../other")

    expected = views.read_knowledge_graph(limit=LIMIT, project=library["Orchard"])
    assert graph.status_code == entities.status_code == 200, graph.text
    assert {node["id"] for node in graph.json()["nodes"]} == {"pump", "manual", "both"}
    assert graph.json()["project_counts"] == asdict(expected)["project_counts"]
    assert {item["id"] for item in entities.json()["items"]} == {"pump", "manual"}
    assert refused.status_code == 422, refused.text
