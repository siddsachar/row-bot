"""A project's chats recall its own memories and general memory, never another project's (5.6 P5).

A focus boundary, not a secret: chats outside projects recall everything, as before; what is learned in a project
stays that project's, the person's own record stays general, and deleting a project makes its memories general.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from row_bot import project_memory

pytestmark = pytest.mark.subsystem


def _props(entity: dict) -> dict:
    raw = entity.get("properties", "{}")
    return json.loads(raw or "{}") if isinstance(raw, str) else dict(raw or {})


@pytest.fixture
def world(tmp_path, monkeypatch, reload_for_data_dir):
    data = tmp_path / "data"
    threads, chat_projects, kg = reload_for_data_dir(
        data, "row_bot.threads", "row_bot.chat_projects", "row_bot.knowledge_graph")
    reload_for_data_dir(data, "row_bot.memory")
    (policy,) = reload_for_data_dir(data, "row_bot.memory_policy")
    kg._skip_reindex = True
    monkeypatch.setattr(kg, "semantic_search", lambda *args, **kwargs: [])
    writing = chat_projects.create_project("Writing")["id"]
    client = chat_projects.create_project("Client work")["id"]
    return {
        "threads": threads, "chat_projects": chat_projects, "kg": kg, "policy": policy,
        "writing": writing, "client": client,
        "in_writing": threads.create_thread("Chapter two", chat_project_id=writing),
        "in_client": threads.create_thread("Invoices", chat_project_id=client),
        "plain": threads.create_thread("Plain chat"),
    }


def _meaning(kg, monkeypatch, scores: dict[str, float], *, mean: float = 0.4):
    """Matching by meaning, faked: these memories at these similarities."""
    def semantic_search(query, top_k=5, threshold=0.5, *, for_auto_recall=False, stats=None, accept=None, calibrated_min=0.0):
        if stats is not None:
            stats["mean"] = mean
        hits = []
        for entity_id, score in sorted(scores.items(), key=lambda item: -item[1]):
            if score >= threshold:
                entity = kg.get_entity(entity_id)
                entity["score"] = score
                hits.append(entity)
        return list(filter(accept, hits))[:top_k]

    monkeypatch.setattr(kg, "semantic_search", semantic_search)


def _recalled(world, thread_id: str, text: str) -> list[str]:
    decision = world["policy"].build_auto_recall(text, [], thread_id=thread_id, runtime_surface="agent",
                                                 context_window=200_000)
    return [memory["subject"] for memory in decision.selected]


def _three_memories(world, monkeypatch) -> None:
    kg = world["kg"]
    own = kg.save_entity("person", "Editor Maya", "Maya edits the novel and wants chapter two by Friday.",
                         properties={"chat_project_id": world["writing"]})
    other = kg.save_entity("person", "Client contact Raj", "Raj at Acme signs off every invoice by Friday.",
                           properties={"chat_project_id": world["client"]})
    general = kg.save_entity("preference", "Friday plans", "The user keeps Friday afternoons for review.")
    _meaning(kg, monkeypatch, {own["id"]: 0.82, other["id"]: 0.82, general["id"]: 0.8})


def test_a_projects_chat_recalls_its_own_and_general_memory_never_another_projects(world, monkeypatch):
    _three_memories(world, monkeypatch)

    recalled = _recalled(world, world["in_writing"], "who needs what from me by Friday this week")

    assert "Editor Maya" in recalled and "Friday plans" in recalled
    assert "Client contact Raj" not in recalled


def test_a_chat_outside_projects_recalls_every_projects_memory_as_before(world, monkeypatch):
    _three_memories(world, monkeypatch)

    recalled = _recalled(world, world["plain"], "who needs what from me by Friday this week")

    assert {"Editor Maya", "Client contact Raj", "Friday plans"} <= set(recalled)


def test_a_projects_own_memory_wins_a_near_tie_with_general_memory(world, monkeypatch):
    kg = world["kg"]
    own = kg.save_entity("person", "The client (Acme)", "The client is Acme; Raj signs off.",
                         properties={"chat_project_id": world["client"]})
    general = kg.save_entity("person", "The client (Bolt)", "The client is Bolt; Sam signs off.")
    _meaning(kg, monkeypatch, {general["id"]: 0.81, own["id"]: 0.8})

    assert _recalled(world, world["in_client"], "remind me who the client is and who signs off")[0] == (
        "The client (Acme)")
    assert _recalled(world, world["plain"], "remind me who the client is and who signs off")[0] == (
        "The client (Bolt)")


def test_search_memory_in_a_projects_chat_leaves_out_another_projects(world, monkeypatch, reload_for_data_dir):
    kg = world["kg"]
    other = kg.save_entity("person", "Client contact Raj", "Raj at Acme signs off every invoice.",
                           properties={"chat_project_id": world["client"]})
    general = kg.save_entity("person", "Accountant Lee", "Lee files the invoices each quarter.")
    _meaning(kg, monkeypatch, {other["id"]: 0.8, general["id"]: 0.8})
    (memory_tool,) = reload_for_data_dir(None, "row_bot.tools.memory_tool")
    import row_bot.tool_outputs as tool_outputs

    monkeypatch.setattr(tool_outputs, "current_thread_id", lambda: world["in_writing"])
    in_project = [row["subject"] for row in json.loads(memory_tool._search_memory("who handles invoices"))]
    monkeypatch.setattr(tool_outputs, "current_thread_id", lambda: world["plain"])
    plain = [row["subject"] for row in json.loads(memory_tool._search_memory("who handles invoices"))]

    assert in_project == ["Accountant Lee"]
    assert set(plain) == {"Client contact Raj", "Accountant Lee"}


def test_what_is_saved_in_a_projects_chat_is_the_projects_but_the_persons_record_stays_general(
        world, monkeypatch, reload_for_data_dir):
    (memory_tool,) = reload_for_data_dir(None, "row_bot.tools.memory_tool")
    import row_bot.tool_outputs as tool_outputs

    monkeypatch.setattr(tool_outputs, "current_thread_id", lambda: world["in_writing"])
    memory_tool._save_memory("person", "Editor Maya", "Maya edits the novel.")
    memory_tool._save_memory("person", "User", "The user writes in the mornings.")
    monkeypatch.setattr(tool_outputs, "current_thread_id", lambda: world["plain"])
    memory_tool._save_memory("place", "Home office", "The user works from a home office.")

    kg = world["kg"]
    assert _props(kg.find_by_subject(None, "Editor Maya")).get("chat_project_id") == world["writing"]
    assert "chat_project_id" not in _props(kg.find_by_subject(None, "User"))
    assert "chat_project_id" not in _props(kg.find_by_subject(None, "Home office"))


def test_a_fact_from_one_project_never_changes_another_projects_memory(world, reload_for_data_dir):
    kg = world["kg"]
    theirs = kg.save_entity("person", "Raj", "Raj at Acme signs off the invoices.",
                            properties={"chat_project_id": world["client"]})
    (extraction,) = reload_for_data_dir(None, "row_bot.memory_extraction")

    extraction._dedup_and_save(
        [{"category": "person", "subject": "Raj", "content": "Raj is the novel's illustrator."}],
        source="extraction",
        source_context={"thread_id": world["in_writing"], "chat_project_id": world["writing"]},
        invoke=lambda _prompt: json.dumps({"decisions": [{"fact": 1, "action": "add"}]}),
    )

    assert kg.get_entity(theirs["id"])["description"] == "Raj at Acme signs off the invoices."
    ours = [entity for entity in kg.list_entities(limit=10)
            if _props(entity).get("chat_project_id") == world["writing"]]
    assert [entity["description"] for entity in ours] == ["Raj is the novel's illustrator."]


def test_a_projects_chat_updating_a_general_memory_keeps_it_general(world, reload_for_data_dir):
    kg = world["kg"]
    office = kg.save_entity("place", "Office", "The user's office is in Leeds.")
    (extraction,) = reload_for_data_dir(None, "row_bot.memory_extraction")

    extraction._dedup_and_save(
        [{"category": "place", "subject": "Office", "content": "The user's office is in Leeds, on Park Row."}],
        source="extraction",
        source_context={"thread_id": world["in_writing"], "chat_project_id": world["writing"]},
        invoke=lambda _prompt: json.dumps({"decisions": [
            {"fact": 1, "action": "update", "memory_id": office["id"],
             "text": "The user's office is in Leeds, on Park Row."}]}),
    )

    kept = kg.get_entity(office["id"])
    assert kept["description"] == "The user's office is in Leeds, on Park Row."
    assert "chat_project_id" not in _props(kept)
    # Still recalled from another project's chat.
    assert not project_memory.Scopes().left_out(kept, world["client"])


def test_deleting_a_project_makes_its_memories_general_once_undo_ends(world):
    kg, chat_projects = world["kg"], world["chat_projects"]
    learned = kg.save_entity("person", "Editor Maya", "Maya edits the novel.",
                             properties={"chat_project_id": world["writing"]})

    chat_projects.hold_deletion(world["writing"])
    assert _props(kg.get_entity(learned["id"])).get("chat_project_id") == world["writing"]  # Undo still possible.
    chat_projects.finish_held_deletions(now=datetime.now(timezone.utc) + timedelta(days=1))

    assert "chat_project_id" not in _props(kg.get_entity(learned["id"]))
    assert kg.get_entity(learned["id"])["description"] == "Maya edits the novel."


def test_moving_a_chat_changes_where_its_next_memories_go_not_its_earlier_ones(world, monkeypatch,
                                                                               reload_for_data_dir):
    (memory_tool,) = reload_for_data_dir(None, "row_bot.tools.memory_tool")
    import row_bot.tool_outputs as tool_outputs

    monkeypatch.setattr(tool_outputs, "current_thread_id", lambda: world["in_writing"])
    memory_tool._save_memory("person", "Editor Maya", "Maya edits the novel.")
    world["chat_projects"].move_conversations([world["in_writing"]], world["client"])
    memory_tool._save_memory("person", "Client contact Raj", "Raj at Acme signs off every invoice.")

    kg = world["kg"]
    assert _props(kg.find_by_subject(None, "Editor Maya")).get("chat_project_id") == world["writing"]
    assert _props(kg.find_by_subject(None, "Client contact Raj")).get("chat_project_id") == world["client"]


# What a 5.5.x build (which the launcher may go back to by itself) reads of memory, copied from the v5.5.2 tag
# (knowledge_graph.py's entities table, knowledge_views.py's status read). A project is only a key in a memory's
# properties: no new column, table or value 5.5.x would refuse.
_ENTITY_COLUMNS_5_5 = ["id", "entity_type", "subject", "description", "aliases", "tags", "properties", "source",
                       "created_at", "updated_at"]
_READ_5_5 = ("SELECT id, subject, CASE WHEN json_valid(properties) THEN lower(COALESCE("
             "json_extract(properties,'$.status'),'active')) ELSE 'active' END FROM entities ORDER BY id")


def test_a_5_5_build_still_reads_every_memory_of_a_database_with_project_memories(world, monkeypatch,
                                                                                  reload_for_data_dir):
    import sqlite3
    from contextlib import closing

    (memory_tool,) = reload_for_data_dir(None, "row_bot.tools.memory_tool")
    import row_bot.tool_outputs as tool_outputs

    monkeypatch.setattr(tool_outputs, "current_thread_id", lambda: world["in_writing"])
    memory_tool._save_memory("person", "Editor Maya", "Maya edits the novel.")
    memory_tool._save_memory("person", "User", "The user writes in the mornings.")
    world["chat_projects"].hold_deletion(world["client"])
    kg = world["kg"]
    kg.save_entity("person", "Raj", "Raj signs off invoices.", properties={"chat_project_id": world["client"]})

    with closing(sqlite3.connect(kg.DB_PATH)) as conn:
        assert [row[1] for row in conn.execute("PRAGMA table_info(entities)")] == _ENTITY_COLUMNS_5_5
        read = conn.execute(_READ_5_5).fetchall()
        assert sorted(subject for _id, subject, _status in read) == ["Editor Maya", "Raj", "User"]
        assert {status for _id, _subject, status in read} == {"active"}
        for (raw,) in conn.execute("SELECT properties FROM entities"):
            assert isinstance(json.loads(raw), dict)
