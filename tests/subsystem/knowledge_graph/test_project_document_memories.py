"""A memory taken from a document belongs to the projects the document is in now (5.6 P4 and P5).

It is recalled in those projects' chats and outside projects, never in another project's, whenever it was saved:
adding the document to a project, moving it, taking it out or deleting the project moves its memories too.
"""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.subsystem

DOCUMENT = "upload_orchard"
OTHER_DOCUMENT = "upload_fleet"


@pytest.fixture
def world(tmp_path, monkeypatch, reload_for_data_dir):
    data = tmp_path / "data"
    threads, chat_projects, kg = reload_for_data_dir(
        data, "row_bot.threads", "row_bot.chat_projects", "row_bot.knowledge_graph")
    reload_for_data_dir(data, "row_bot.memory")
    policy, extraction, memory_tool = reload_for_data_dir(
        data, "row_bot.memory_policy", "row_bot.memory_extraction", "row_bot.tools.memory_tool")
    kg._skip_reindex = True

    def semantic_search(query, top_k=5, threshold=0.5, *, for_auto_recall=False, stats=None, accept=None, calibrated_min=0.0):
        """Every memory is a close match: only its projects decide who recalls it."""
        if stats is not None:
            stats["mean"] = 0.4
        return [{**entity, "score": 0.82} for entity in kg.list_entities(limit=top_k, accept=accept)]

    monkeypatch.setattr(kg, "semantic_search", semantic_search)
    ids = {name: chat_projects.create_project(name)["id"] for name in ("Orchard", "Fleet", "Writing")}
    return {
        "chat_projects": chat_projects, "kg": kg, "policy": policy, "extraction": extraction,
        "tool": memory_tool, "monkeypatch": monkeypatch, **ids,
        "chats": {name: threads.create_thread(f"{name} chat", chat_project_id=project)
                  for name, project in ids.items()} | {"none": threads.create_thread("Plain chat")},
    }


def _learn(world, document_id: str, subject: str, content: str) -> None:
    """Row-Bot reads a document and saves what it learned; no two facts contradict each other."""
    world["extraction"]._dedup_and_save(
        [{"category": "person", "subject": subject, "content": content}],
        source=f"document:{document_id}",
        source_context={"kind": "document", "document_id": document_id, "actor": "document_extraction"},
        invoke=lambda _prompt: "NO",
    )


def _learn_mara(world) -> None:
    _learn(world, DOCUMENT, "Mara Ellis", "Mara Ellis planted the pear trees in 2019 and prunes them.")


def _recalled_in(world, subject: str = "Mara Ellis") -> set[str]:
    """The chats that recall a memory by themselves; its search tool must agree in each."""
    import row_bot.tool_outputs as tool_outputs

    found = set()
    for name, chat in world["chats"].items():
        decision = world["policy"].build_auto_recall(
            f"What did {subject} do with the pear trees?", [], thread_id=chat, runtime_surface="agent",
            context_window=200_000)
        recalled = subject in [memory["subject"] for memory in decision.selected]
        world["monkeypatch"].setattr(tool_outputs, "current_thread_id", lambda chat=chat: chat)
        assert (subject in world["tool"]._search_memory(subject)) is recalled
        assert (subject in world["tool"]._list_memories()) is recalled
        if recalled:
            found.add(name)
    return found


EVERYWHERE = {"Orchard", "Fleet", "Writing", "none"}


def test_a_project_documents_memory_is_recalled_in_its_project_and_outside_projects_only(world):
    world["chat_projects"].link_documents(world["Orchard"], [DOCUMENT])
    _learn_mara(world)

    assert _recalled_in(world) == {"Orchard", "none"}


def test_memories_saved_before_their_document_joined_a_project_join_it_too(world):
    _learn_mara(world)
    assert _recalled_in(world) == EVERYWHERE

    world["chat_projects"].link_documents(world["Orchard"], [DOCUMENT])
    assert _recalled_in(world) == {"Orchard", "none"}


def test_a_document_in_two_projects_teaches_both(world):
    projects = world["chat_projects"]
    projects.link_documents(world["Orchard"], [DOCUMENT])
    _learn_mara(world)
    projects.link_documents(world["Fleet"], [DOCUMENT])

    assert _recalled_in(world) == {"Orchard", "Fleet", "none"}


def test_a_moved_documents_memories_move_and_one_taken_out_makes_them_general(world):
    projects = world["chat_projects"]
    projects.link_documents(world["Orchard"], [DOCUMENT])
    _learn_mara(world)

    projects.link_documents(world["Fleet"], [DOCUMENT])
    projects.unlink_document(world["Orchard"], DOCUMENT)
    assert _recalled_in(world) == {"Fleet", "none"}

    projects.unlink_document(world["Fleet"], DOCUMENT)
    assert _recalled_in(world) == EVERYWHERE


def test_deleting_a_project_makes_its_documents_memories_general_once_undo_ends(world):
    projects = world["chat_projects"]
    projects.link_documents(world["Orchard"], [DOCUMENT])
    _learn_mara(world)

    projects.hold_deletion(world["Orchard"])
    # While Undo is on offer the project's own chat counts as outside projects; the others still leave it out.
    assert _recalled_in(world) == {"Orchard", "none"}
    projects.restore_held(world["Orchard"])
    assert _recalled_in(world) == {"Orchard", "none"}

    projects.hold_deletion(world["Orchard"])
    projects.finish_held_deletions(now=datetime.now(timezone.utc) + timedelta(days=1))
    assert _recalled_in(world) == EVERYWHERE


def test_what_a_document_says_about_the_person_stays_general(world):
    kg = world["kg"]
    world["chat_projects"].link_documents(world["Orchard"], [DOCUMENT])
    kg.save_entity("person", "User", "The user owns the orchard.", source=f"document:{DOCUMENT}")

    from row_bot.project_memory import Scopes

    assert not Scopes().left_out(kg.find_by_subject(None, "User"), world["Writing"])


def test_a_project_documents_fact_never_rewrites_another_scopes_memory(world):
    """Else the fact would stay with a memory that doesn't move with its document."""
    kg = world["kg"]
    _learn(world, OTHER_DOCUMENT, "Mara Ellis", "Mara Ellis services the vans.")
    world["chat_projects"].link_documents(world["Orchard"], [DOCUMENT])

    _learn(world, DOCUMENT, "Mara Ellis", "Mara Ellis planted the pear trees in 2019.")
    _learn(world, OTHER_DOCUMENT, "Mara Ellis", "Mara Ellis drives on Fridays.")
    _learn(world, DOCUMENT, "Mara Ellis", "Mara Ellis grafts the apple trees.")

    assert {entity["source"]: entity["description"] for entity in kg.list_entities()
            if entity["subject"] == "Mara Ellis"} == {
        f"document:{OTHER_DOCUMENT}": "Mara Ellis services the vans. Mara Ellis drives on Fridays.",
        f"document:{DOCUMENT}": "Mara Ellis planted the pear trees in 2019. Mara Ellis grafts the apple trees.",
    }


@pytest.mark.parametrize(("second", "linked"), [(DOCUMENT, True), (OTHER_DOCUMENT, False)],
                         ids=["a project's document read again", "two documents in no project"])
def test_facts_still_update_one_memory(world, second, linked):
    kg = world["kg"]
    if linked:
        world["chat_projects"].link_documents(world["Orchard"], [DOCUMENT])
    _learn_mara(world)

    _learn(world, second, "Mara Ellis", "Mara Ellis also grafts the apple trees.")

    assert [entity["description"] for entity in kg.list_entities() if entity["subject"] == "Mara Ellis"] == [
        "Mara Ellis planted the pear trees in 2019 and prunes them. Mara Ellis also grafts the apple trees."]


def test_two_documents_of_one_project_keep_their_own_facts_so_each_can_move_alone(world):
    projects = world["chat_projects"]
    projects.link_documents(world["Orchard"], [DOCUMENT, OTHER_DOCUMENT])
    _learn_mara(world)
    _learn(world, OTHER_DOCUMENT, "Mara Ellis", "Mara Ellis charges 400 a day.")

    projects.link_documents(world["Fleet"], [OTHER_DOCUMENT])
    projects.unlink_document(world["Orchard"], OTHER_DOCUMENT)

    from row_bot.project_memory import Scopes

    scopes = Scopes()
    facts = {name: [entity["description"] for entity in world["kg"].list_entities()
                    if entity["subject"] == "Mara Ellis" and scopes.own(entity, world[name])]
             for name in ("Orchard", "Fleet")}
    assert facts == {"Orchard": ["Mara Ellis planted the pear trees in 2019 and prunes them."],
                     "Fleet": ["Mara Ellis charges 400 a day."]}


@pytest.mark.parametrize("document_survives", [True, False])
def test_a_chats_fact_is_never_merged_with_a_documents_so_it_stays_when_the_document_moves(world, document_survives):
    import row_bot.dream_cycle as dream
    from row_bot.project_memory import Scopes

    kg, projects = world["kg"], world["chat_projects"]
    projects.link_documents(world["Orchard"], [DOCUMENT])
    _learn_mara(world)
    pair = [kg.find_by_subject(None, "Mara Ellis"),
            kg.save_entity("person", "Mara E.", "Mara's fee is 400.", source="extraction",
                           properties={"chat_project_id": world["Orchard"]})]
    if not document_survives:
        pair.reverse()

    assert dream.merge_into(*pair, "Mara Ellis planted the pear trees; her fee is 400.") is None

    projects.link_documents(world["Fleet"], [DOCUMENT])
    projects.unlink_document(world["Orchard"], DOCUMENT)
    scopes = Scopes()
    assert {entity["subject"]: scopes.of(entity) for entity in kg.list_entities()
            if entity["subject"].startswith("Mara")} == {
        "Mara Ellis": {world["Fleet"]}, "Mara E.": {world["Orchard"]}}


@pytest.fixture
def unreadable_links(world):
    """A project's document has taught Row-Bot something, and which projects it is in can't be read just now."""
    world["chat_projects"].link_documents(world["Orchard"], [DOCUMENT])
    _learn_mara(world)

    def locked():
        raise sqlite3.OperationalError("database is locked")

    world["monkeypatch"].setattr(world["chat_projects"], "document_projects", locked)
    return world


def test_while_the_links_cant_be_read_no_project_recalls_a_documents_memory(unreadable_links):
    assert _recalled_in(unreadable_links) == {"none"}


def test_while_the_links_cant_be_read_nothing_is_merged_or_linked_across_documents(unreadable_links):
    world, kg = unreadable_links, unreadable_links["kg"]
    _learn(world, OTHER_DOCUMENT, "Mara Ellis", "Mara Ellis services the vans.")

    assert sorted(entity["description"] for entity in kg.list_entities() if entity["subject"] == "Mara Ellis") == [
        "Mara Ellis planted the pear trees in 2019 and prunes them.", "Mara Ellis services the vans."]

    from row_bot.project_memory import Scopes

    first, second = [entity for entity in kg.list_entities() if entity["subject"] == "Mara Ellis"]
    assert not Scopes().may_merge(first, second)


@pytest.mark.parametrize("scope", ["", "general", "Orchard"])
def test_while_the_links_cant_be_read_there_is_no_export(unreadable_links, scope):
    from row_bot.application.memory_export import MemoryExportError, build_memory_export

    with pytest.raises(MemoryExportError) as refused:
        build_memory_export(scope=unreadable_links.get(scope, scope))
    assert refused.value.code == "knowledge_unavailable"


def test_while_the_links_cant_be_read_knowledge_says_so_instead_of_general(unreadable_links):
    from row_bot import knowledge_views
    from row_bot.api.v1 import schemas

    memory = unreadable_links["kg"].find_by_subject(None, "Mara Ellis")["id"]
    general = unreadable_links["kg"].save_entity("place", "Leeds", "Where the pears are.")["id"]

    graph = {node.id: node.project_ids for node in knowledge_views.read_knowledge_graph().nodes}
    assert (graph[memory], graph[general]) == (None, ())
    for shape, read in ((schemas.KnowledgeEntityDetail, knowledge_views.read_saved_entity_detail),
                        (schemas.KnowledgeMemoryProvenance, knowledge_views.read_memory_provenance)):
        assert shape.model_validate_json(json.dumps(asdict(read(memory)))).project_ids is None


def test_exploring_connections_in_a_project_leaves_out_another_projects_memories(world):
    import row_bot.tool_outputs as tool_outputs

    kg, tool = world["kg"], world["tool"]
    world["chat_projects"].link_documents(world["Orchard"], [DOCUMENT])
    _learn_mara(world)
    county = kg.save_entity("place", "Kent", "The county the user lives in.")
    leeds = kg.save_entity("place", "Leeds", "A city.")
    kg.add_relation(kg.find_by_subject(None, "Mara Ellis")["id"], county["id"], "lives_in")
    kg.add_relation(county["id"], leeds["id"], "part_of")

    world["monkeypatch"].setattr(tool_outputs, "current_thread_id", lambda: world["chats"]["Writing"])
    elsewhere = tool._explore_connections("Kent")
    assert "Leeds" in elsewhere and "Mara" not in elsewhere
    assert "not found" in tool._explore_connections("Mara Ellis")

    world["monkeypatch"].setattr(tool_outputs, "current_thread_id", lambda: world["chats"]["Orchard"])
    assert "Mara Ellis" in tool._explore_connections("Kent")


def _exported(scope: str) -> list[dict]:
    from row_bot.application.memory_export import build_memory_export

    with zipfile.ZipFile(io.BytesIO(build_memory_export(scope=scope).data)) as archive:
        return json.loads(archive.read("memories.json"))["memories"]


def test_every_projects_export_and_scope_holds_the_memory_however_many_there_are(world):
    from row_bot import knowledge_views

    _learn_mara(world)
    ids = sorted(world["chat_projects"].create_project(f"Orchard {number}")["id"] for number in range(22))
    for project in ids:
        world["chat_projects"].link_documents(project, [DOCUMENT])

    assert [project for project in ids if [item["subject"] for item in _exported(project)] != ["Mara Ellis"]] == []
    assert [list(node.project_ids) for node in knowledge_views.read_knowledge_graph().nodes
            if node.subject == "Mara Ellis"] == [ids]


def test_knowledge_and_the_export_show_a_documents_memory_under_each_project(world):
    from row_bot import knowledge_views

    _learn_mara(world)
    memory = world["kg"].find_by_subject(None, "Mara Ellis")["id"]

    assert [item["project_ids"] for item in _exported("general")] == [[]]
    for project in (world["Orchard"], world["Fleet"]):
        world["chat_projects"].link_documents(project, [DOCUMENT])
    both = sorted([world["Orchard"], world["Fleet"]])

    graph = {node.id: list(node.project_ids) for node in knowledge_views.read_knowledge_graph().nodes}
    assert graph[memory] == both
    assert list(knowledge_views.read_saved_entity_detail(memory).project_ids) == both
    assert [item["project_ids"] for item in _exported("")] == [both]
    # One project's export doesn't name the other.
    assert [item["project_ids"] for item in _exported(world["Fleet"])] == [[world["Fleet"]]]
    assert _exported("general") == _exported(world["Writing"]) == []


def test_reading_memories_makes_no_chats_database(tmp_path, monkeypatch, reload_for_data_dir):
    (kg,) = reload_for_data_dir(tmp_path / "data", "row_bot.knowledge_graph")
    kg._skip_reindex = True
    kg.save_entity("person", "Mara Ellis", "Mara Ellis prunes the pears.", source=f"document:{DOCUMENT}")

    from row_bot import knowledge_views

    assert [node.project_ids for node in knowledge_views.read_knowledge_graph().nodes] == [()]
    assert not (tmp_path / "data" / "threads.db").exists()
