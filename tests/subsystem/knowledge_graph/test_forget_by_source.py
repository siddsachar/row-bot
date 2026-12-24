"""Forget what Row-Bot learned from one chat or one document (5.6 F2).

Destructive and approval-gated, so these run in the pull request lane: the count comes first, the run takes
exactly what was reviewed through the reviewed maintenance path, it never touches another chat's or project's
memories, and Undo puts back exactly what it kept (rows, links, recall stamps).
"""
# ruff: noqa: F811 -- the isolated projection fixture.
from __future__ import annotations

import json
import os
import time
from uuid import uuid4

import pytest

from tests.subsystem.knowledge_graph.test_knowledge_projection_recovery import projection_stack  # noqa: F401

ZERO = "0" * 64


@pytest.fixture
def client(projection_stack, tmp_path, monkeypatch, reload_for_data_dir):
    from row_bot import tasks
    from row_bot.application import knowledge_commands as api

    kg = projection_stack[0]  # Search indexing is skipped: these tests are about what is forgotten.
    monkeypatch.setattr(tasks, "_DB_PATH", str(tmp_path / "tasks.db"))
    monkeypatch.setattr(tasks, "_SCHEMA_READY_PATH", None)
    reload_for_data_dir(None, "row_bot.memory_evolution")
    return api, kg, {"owner_id": "test-owner"}


def learned(kg, subject, chat, *, updated_in=None, project=None):
    props = {"source_thread_id": chat, "source_thread_name": f"Chat {chat}",
             "source_context": {"kind": "thread", "thread_id": updated_in or chat}}
    if project:
        props["chat_project_id"] = project
    return kg.save_entity("fact", subject, f"{subject}, learned in {chat}.", source="extraction", properties=props)


def review(client, kind, identifier):
    api, _, _ = client
    return api.read_knowledge_maintenance_review(
        "knowledge.forget_source",
        {"catalog_revision": ZERO, "targets": [], "source": {"kind": kind, "id": identifier}},
        validate=lambda: None)


def run(client, reviewed, *, validate_review=lambda command, review: None):
    api, _, context = client
    command = {"command_id": str(uuid4()), "type": "knowledge.forget_source", "payload": {
        "catalog_revision": reviewed["catalog_revision"], "targets": [], "source": reviewed["source"],
        "action_digest": reviewed["action_digest"], "review_id": "test-review"}}
    receipt = api.execute_knowledge_maintenance_command(
        command, owner_id=context["owner_id"], key=command["command_id"], validate=lambda: None,
        validate_review=validate_review)
    return command["command_id"], receipt


def full_rows(kg):
    conn = kg._get_conn()
    try:
        entities = {row["id"]: dict(row) for row in conn.execute("SELECT * FROM entities")}
        relations = {row["id"]: dict(row) for row in conn.execute("SELECT * FROM relations")}
        stamps = dict(conn.execute("SELECT entity_id, recalled_at FROM knowledge_recall_stamps").fetchall())
    finally:
        conn.close()
    return entities, relations, stamps


def test_a_chat_is_counted_first_then_forgotten_exactly_and_never_another_chats(client):
    _, kg, _ = client
    ours = [learned(kg, f"Trip fact {i}", "chat-a") for i in range(3)]
    elsewhere = learned(kg, "Lives in Leeds", "chat-b", updated_in="chat-a")
    other = learned(kg, "Other chat fact", "chat-b")
    mine = kg.save_entity("fact", "Pre-5.6 save", "No chat recorded.", source="live",
                          properties={"source_context": {"actor": "manual"}})
    attached = kg.add_relation(ours[0]["id"], other["id"], "mentions")
    only_here = kg.add_relation(other["id"], elsewhere["id"], "near", properties={"source_thread_ids": ["chat-a"]})
    shared = kg.add_relation(mine["id"], other["id"], "knows", properties={"source_thread_ids": ["chat-a", "chat-b"]})

    reviewed = review(client, "chat", "chat-a")

    assert reviewed["entity_count"] == 3 and reviewed["link_count"] == 1
    assert reviewed["kept_elsewhere_count"] == 1 and reviewed["unrecorded_count"] == 1
    assert sorted(reviewed["subjects"]) == sorted(item["subject"] for item in ours)
    assert reviewed["action"] == "knowledge.forget_source" and len(reviewed["action_digest"]) == 64

    _, receipt = run(client, reviewed)

    assert receipt["status"] == "completed" and receipt["deleted_count"] == 3
    assert receipt["links_deleted_count"] == 1 and receipt["undo_until"]
    entities, relations, _ = full_rows(kg)
    assert not {item["id"] for item in ours} & set(entities)
    assert {elsewhere["id"], other["id"], mine["id"]} <= set(entities)
    assert attached["id"] not in relations and only_here["id"] not in relations
    assert shared["id"] in relations


def test_a_project_memory_from_another_chat_stays_in_its_project(client):
    _, kg, _ = client
    forgotten = learned(kg, "Launch date", "chat-a", project="proj-1")
    stays = learned(kg, "Client name", "chat-c", project="proj-1")

    _, receipt = run(client, review(client, "chat", "chat-a"))

    assert receipt["deleted"] == [forgotten["id"]]
    kept = kg.get_entity(stays["id"])
    assert json.loads(kept["properties"])["chat_project_id"] == "proj-1"


def test_undo_puts_back_rows_links_and_recall_stamps_exactly(client):
    api, kg, _ = client
    ours = learned(kg, "Allergic to nuts", "chat-a", project="proj-1")
    other = learned(kg, "Sister Sam", "chat-b")
    third = learned(kg, "Cat Miso", "chat-b")
    kg.add_relation(other["id"], ours["id"], "worries_about")
    kg.add_relation(other["id"], third["id"], "owns", properties={"source_thread_ids": ["chat-a"]})
    kg.touch_recalled([ours["id"], other["id"]])
    before = full_rows(kg)

    command_id, _ = run(client, review(client, "chat", "chat-a"))
    assert ours["id"] not in full_rows(kg)[0]

    undone = api.undo_forget_source(command_id=command_id, validate=lambda: None)
    assert undone == {"command_id": command_id, "status": "restored", "restored_count": 1}
    assert full_rows(kg) == before
    # Twice is once.
    assert api.undo_forget_source(command_id=command_id, validate=lambda: None)["status"] == "restored"
    assert full_rows(kg) == before


def test_the_kept_copy_is_only_for_undo_and_nothing_reads_it(client):
    """A person forgetting for privacy is told a copy stays 30 days: recall, search, Knowledge, Dream Cycle and
    an export never see what the copy holds, only Undo does."""
    import zipfile
    from io import BytesIO

    from row_bot.application import memory_export

    _, kg, _ = client
    gone = learned(kg, "Private clinic appointment", "chat-a")
    kept = learned(kg, "Kept fact", "chat-b")
    run(client, review(client, "chat", "chat-a"))

    copy = next(kg._forget_folder().iterdir())
    assert "Private clinic appointment" in copy.read_text(encoding="utf-8")  # the copy Undo needs, and only it
    assert kg.get_entity(gone["id"]) is None  # recall's search results come back through this read
    assert kg.find_by_subject("fact", "Private clinic appointment") is None
    assert not kg.search_entities("clinic")  # keyword recall and Knowledge's search
    assert [item["id"] for item in kg.list_entities(limit=100_000)] == [kept["id"]]  # Knowledge and Dream Cycle
    conn = kg._get_conn()
    try:
        assert not conn.execute("SELECT 1 FROM entities_fts WHERE entity_id=?", (gone["id"],)).fetchall()
    finally:
        conn.close()
    exported = memory_export.build_memory_export()
    with zipfile.ZipFile(BytesIO(exported.data)) as bundle:
        text = "".join(bundle.read(name).decode("utf-8") for name in bundle.namelist())
    assert exported.exported == 1 and "clinic" not in text and "Kept fact" in text


def test_a_change_since_the_review_forgets_nothing_and_keeps_no_copy(client, monkeypatch):
    _, kg, _ = client
    learned(kg, "First fact", "chat-a")
    reviewed = review(client, "chat", "chat-a")
    learned(kg, "Learned after the review", "chat-a")
    before = full_rows(kg)

    with pytest.raises(Exception) as refused:
        run(client, reviewed)
    assert getattr(refused.value, "code", "") == "knowledge_changed"
    assert full_rows(kg) == before

    # A change that lands after the run's own check, before its write: the write's transaction refuses it.
    reviewed = review(client, "chat", "chat-a")
    forget = kg.forget_reviewed_source

    def racing(*args, **kwargs):
        learned(kg, "Learned in the gap", "chat-a")
        return forget(*args, **kwargs)

    monkeypatch.setattr(kg, "forget_reviewed_source", racing)
    _, receipt = run(client, reviewed)
    assert receipt["status"] == "rejected" and receipt["code"] == "knowledge_changed"
    assert len(full_rows(kg)[0]) == len(before[0]) + 1
    folder = kg._forget_folder()
    assert not folder.exists() or not any(folder.iterdir())


def test_the_run_needs_its_review_approved(client):
    _, kg, _ = client
    learned(kg, "Keep me", "chat-a")
    before = full_rows(kg)

    def refused(_command, _review):
        raise PermissionError("review not approved")

    with pytest.raises(PermissionError):
        run(client, review(client, "chat", "chat-a"), validate_review=refused)
    assert full_rows(kg) == before


def test_a_document_forgets_its_facts_and_keeps_its_own_memory(client):
    _, kg, _ = client
    context = {"kind": "document", "document_id": "job-1", "display_name": "handbook.pdf"}
    hub = kg.save_entity("media", "handbook", "The staff handbook.", source="document:job-1",
                         properties={"source_context": context, "memory_tier": "resource"})
    facts = [kg.save_entity("fact", f"Policy {i}", "From the handbook.", source="document:job-1",
                            properties={"source_context": context}) for i in range(2)]
    user = kg.save_entity("person", "User", "The person.", source="live")
    unrelated = kg.save_entity("fact", "Other document fact", "x", source="document:job-2",
                               properties={"source_context": {**context, "document_id": "job-2"}})
    uploaded = kg.add_relation(user["id"], hub["id"], "uploaded", source="document:job-1")

    reviewed = review(client, "document", "job-1")
    assert reviewed["entity_count"] == 2 and reviewed["unrecorded_count"] == 0

    _, receipt = run(client, reviewed)

    entities, relations, _ = full_rows(kg)
    assert receipt["deleted_count"] == 2 and not {fact["id"] for fact in facts} & set(entities)
    assert {hub["id"], user["id"], unrelated["id"]} <= set(entities)
    assert uploaded["id"] in relations


def test_undo_runs_out_after_thirty_days_and_the_copy_is_swept(client):
    api, kg, _ = client
    learned(kg, "Old fact", "chat-a")
    command_id, _ = run(client, review(client, "chat", "chat-a"))
    copy = next(kg._forget_folder().iterdir())
    later = time.time() + kg.FORGET_KEEP_SECONDS + 60

    held = json.loads(copy.read_text(encoding="utf-8"))
    held["undo_until"] = time.time() - 1
    copy.write_text(json.dumps(held), encoding="utf-8")
    with pytest.raises(Exception) as expired:
        api.undo_forget_source(command_id=command_id, validate=lambda: None)
    assert getattr(expired.value, "code", "") == "knowledge_undo_expired"

    os.utime(copy, (later - kg.FORGET_KEEP_SECONDS - 120,) * 2)
    kg.sweep_forget_copies(now=later)
    assert not copy.exists()


def test_a_chats_kept_copies_are_listed_by_counts_alone_and_only_its_own(client):
    api, kg, _ = client
    learned(kg, "Trip fact", "chat-a")
    learned(kg, "Second trip fact", "chat-a")
    learned(kg, "Other chat fact", "chat-b")
    ours, _ = run(client, review(client, "chat", "chat-a"))
    theirs, _ = run(client, review(client, "chat", "chat-b"))

    listed = api.read_forget_copies(kind="chat", source_id="chat-a", validate=lambda: None)

    assert [copy["command_id"] for copy in listed["copies"]] == [ours]
    copy = listed["copies"][0]
    assert copy["forgotten_count"] == 2 and copy["link_count"] == 0
    assert copy["forgotten_at"] < copy["keep_until"]
    assert "Trip fact" not in json.dumps(listed)  # counts and times, never what the copy holds
    assert [item["command_id"] for item in api.read_forget_copies(
        kind="chat", source_id="chat-b", validate=lambda: None)["copies"]] == [theirs]
    for kind, source_id in (("chat", "../x"), ("folder", "chat-a")):
        with pytest.raises(Exception) as refused:
            api.read_forget_copies(kind=kind, source_id=source_id, validate=lambda: None)
        assert getattr(refused.value, "code", "") == "invalid_knowledge_query"


def test_brought_back_the_copy_keeps_no_memory_and_is_no_longer_offered(client):
    api, kg, _ = client
    learned(kg, "Private clinic appointment", "chat-a")
    command_id, _ = run(client, review(client, "chat", "chat-a"))

    api.undo_forget_source(command_id=command_id, validate=lambda: None)

    assert api.read_forget_copies(kind="chat", source_id="chat-a", validate=lambda: None)["copies"] == []
    note = next(kg._forget_folder().iterdir()).read_text(encoding="utf-8")
    assert "clinic" not in note  # the memories are in the store again; the note only makes a second Undo once
    assert api.undo_forget_source(command_id=command_id, validate=lambda: None)["restored_count"] == 1


def test_deleting_the_copy_now_makes_the_forget_final_and_touches_no_other(client):
    api, kg, _ = client
    gone = learned(kg, "Private clinic appointment", "chat-a")
    learned(kg, "Other chat fact", "chat-b")
    ours, _ = run(client, review(client, "chat", "chat-a"))
    theirs, _ = run(client, review(client, "chat", "chat-b"))

    deleted = api.delete_forget_copy(command_id=ours, validate=lambda: None)

    assert deleted == {"command_id": ours, "status": "deleted"}
    remaining = [entry.read_text(encoding="utf-8") for entry in kg._forget_folder().iterdir()]
    assert len(remaining) == 1 and "clinic" not in "".join(remaining)
    assert api.read_forget_copies(kind="chat", source_id="chat-a", validate=lambda: None)["copies"] == []
    with pytest.raises(Exception) as final:
        api.undo_forget_source(command_id=ours, validate=lambda: None)
    assert getattr(final.value, "code", "") == "knowledge_undo_expired"
    assert kg.get_entity(gone["id"]) is None
    # Twice is once, and the other chat's copy still brings its memory back.
    assert api.delete_forget_copy(command_id=ours, validate=lambda: None)["status"] == "deleted"
    assert api.undo_forget_source(command_id=theirs, validate=lambda: None)["restored_count"] == 1


def test_a_copy_past_its_thirty_days_is_not_offered(client):
    api, kg, _ = client
    learned(kg, "Old fact", "chat-a")
    run(client, review(client, "chat", "chat-a"))
    later = time.time() + kg.FORGET_KEEP_SECONDS + 60
    assert kg.forgotten_copies("chat", "chat-a", now=later) == []


def test_the_copy_is_deleted_after_thirty_days_even_when_nothing_else_is_ever_forgotten(client):
    """The dialog promises it, so it can't depend on another forget: start-up and a timer sweep too."""
    from datetime import datetime

    _, kg, _ = client
    learned(kg, "Old fact", "chat-a")
    learned(kg, "New fact", "chat-b")
    run(client, review(client, "chat", "chat-a"))
    old = next(kg._forget_folder().iterdir())
    run(client, review(client, "chat", "chat-b"))
    past = time.time() - kg.FORGET_KEEP_SECONDS - 60
    os.utime(old, (past, past))
    jobs = []

    class Scheduler:
        def add_job(self, job, **options):
            jobs.append((job, options))

    kg.schedule_forget_sweep(Scheduler())

    (job, options), = jobs
    assert options["trigger"] == "interval" and options["hours"] <= 24
    assert options["next_run_time"] <= datetime.now()  # at start-up, not only after the first interval
    job()
    assert not old.exists() and len(list(kg._forget_folder().iterdir())) == 1


def test_a_copy_named_by_the_first_builds_is_still_listed_brought_back_and_deleted(client):
    api, kg, _ = client
    for chat in ("chat-a", "chat-b"):
        learned(kg, f"Fact of {chat}", chat)
    ids = [run(client, review(client, "chat", chat))[0] for chat in ("chat-a", "chat-b")]
    for copy in list(kg._forget_folder().iterdir()):
        copy.rename(copy.with_name(copy.name.rpartition("-")[2]))

    for chat, command_id in zip(("chat-a", "chat-b"), ids):
        listed = api.read_forget_copies(kind="chat", source_id=chat, validate=lambda: None)["copies"]
        assert [copy["command_id"] for copy in listed] == [command_id]
    assert api.undo_forget_source(command_id=ids[0], validate=lambda: None)["restored_count"] == 1
    api.delete_forget_copy(command_id=ids[1], validate=lambda: None)
    assert api.read_forget_copies(kind="chat", source_id="chat-b", validate=lambda: None)["copies"] == []


def test_a_bad_source_is_refused_before_any_read(client):
    api, _, _ = client
    for source in ({"kind": "chat", "id": "../x"}, {"kind": "folder", "id": "x"}, {"kind": "chat"}):
        with pytest.raises(Exception) as refused:
            api.read_knowledge_maintenance_review(
                "knowledge.forget_source", {"catalog_revision": ZERO, "targets": [], "source": source},
                validate=lambda: None)
        assert getattr(refused.value, "code", "") == "invalid_knowledge_command"
