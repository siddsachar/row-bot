"""Forget what Row-Bot learned from one chat or one document (5.6 F2).

Destructive and approval-gated, so these run in the pull request lane: the count comes first, the run takes
exactly what was reviewed through the reviewed maintenance path, it never touches another chat's or project's
memories, and Undo puts back exactly what it kept (rows, links, recall stamps).
"""
# ruff: noqa: F811 -- the isolated projection fixture.
from __future__ import annotations

from datetime import datetime
import json
import os
import time
from uuid import uuid4

import pytest

from row_bot import kept_copies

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
    assert reviewed["kept"] == [{"entity_id": elsewhere["id"], "subject": "Lives in Leeds",
                                  "called_before": "", "put_back": False}]
    assert reviewed["put_back_elsewhere"] == [] and reviewed["returning"] == []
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


def test_the_review_names_what_comes_back_into_use(client):
    from row_bot import memory_evolution

    _, kg, _ = client
    home = kg.save_entity("place", "Home", "Lives in Oslo.", source="live")
    moved = learned(kg, "New home", "chat-a")
    memory_evolution.mark_superseded(home["id"], moved["id"], reason="A newer statement replaces it")

    reviewed = review(client, "chat", "chat-a")
    assert (reviewed["returning_count"], reviewed["returning"]) == (1, ["Home"])
    run(client, reviewed)
    assert json.loads(kg.get_entity(home["id"])["properties"])["status"] == "active"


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

    assert deleted == {"command_id": ours, "status": "deleted", "stays": [], "stays_count": 0, "away": [], "away_count": 0}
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


DAY = 24 * 3600


class RunningApp:
    """The app's scheduler on a fake clock: what start-up schedules, run as the days pass."""

    def __init__(self, clock):
        self.clock, self.jobs = clock, []

    def start(self):
        self.jobs = []
        kept_copies.schedule(self)
        self.pass_days(0)

    def add_job(self, job, *, trigger, hours, next_run_time, misfire_grace_time, **_options):
        assert trigger == "interval" and misfire_grace_time is None  # a sleeping computer skips nothing
        assert next_run_time <= datetime.now()  # at start-up, not only after the first interval
        self.jobs.append([job, hours * 3600, self.clock[0]])

    def pass_days(self, days):
        end = self.clock[0] + days * DAY
        for entry in self.jobs:
            job, every, due = entry
            while due <= end:
                self.clock[0] = due
                job()
                due += every
            entry[2] = due
        self.clock[0] = end


@pytest.fixture
def clock(monkeypatch):
    # Ahead of the real time, which the files these tests make carry, whatever day it is.
    moment = [float((int(time.time()) // 86_400 + 17) * 86_400 + 8 * 3_600)]
    monkeypatch.setattr(kept_copies, "now", lambda: moment[0])
    return moment


def copies_on_disk():
    folder = kept_copies.folder(kept_copies.FORGOTTEN)
    return sorted(folder.iterdir()) if folder.exists() else []


def undo_code(api, command_id):
    with pytest.raises(Exception) as refused:
        api.undo_forget_source(command_id=command_id, validate=lambda: None)
    return getattr(refused.value, "code", "")


def test_with_the_app_left_running_one_forget_and_no_other_is_gone_after_thirty_days(client, clock):
    api, kg, _ = client
    gone = learned(kg, "Private clinic appointment", "chat-a")
    app = RunningApp(clock)
    app.start()
    command_id, _ = run(client, review(client, "chat", "chat-a"))
    copy, = copies_on_disk()
    # A sync or a restore can change the file's own date: it counts for nothing, either way.
    os.utime(copy, (clock[0] + 400 * DAY,) * 2)

    app.pass_days(29)
    assert copies_on_disk() == [copy]
    app.pass_days(2)

    assert copies_on_disk() == []
    assert api.read_forget_copies(kind="chat", source_id="chat-a", validate=lambda: None)["copies"] == []
    assert undo_code(api, command_id) == "knowledge_undo_expired" and kg.get_entity(gone["id"]) is None


def test_with_the_app_closed_past_day_thirty_the_copy_is_gone_at_the_next_start(client, clock):
    _, kg, _ = client
    learned(kg, "Private clinic appointment", "chat-a")
    run(client, review(client, "chat", "chat-a"))
    clock[0] += 45 * DAY
    assert len(copies_on_disk()) == 1  # nothing ran while it was closed

    RunningApp(clock).start()

    assert copies_on_disk() == []


def test_a_twenty_nine_day_copy_stays_and_undo_still_works(client, clock):
    api, kg, _ = client
    ours = learned(kg, "Allergic to nuts", "chat-a")
    before = full_rows(kg)
    command_id, _ = run(client, review(client, "chat", "chat-a"))
    copy, = copies_on_disk()
    os.utime(copy, (clock[0] - 400 * DAY,) * 2)
    clock[0] += 29 * DAY

    RunningApp(clock).start()

    assert copies_on_disk() == [copy]
    assert api.undo_forget_source(command_id=command_id, validate=lambda: None)["restored_count"] == 1
    assert full_rows(kg) == before and kg.get_entity(ours["id"])


def test_undo_is_refused_after_thirty_days_even_before_the_sweep(client, clock):
    api, kg, _ = client
    learned(kg, "Old fact", "chat-a")
    command_id, _ = run(client, review(client, "chat", "chat-a"))
    clock[0] += 30 * DAY
    assert undo_code(api, command_id) == "knowledge_undo_expired"
    assert api.read_forget_copies(kind="chat", source_id="chat-a", validate=lambda: None)["copies"] == []


def test_a_locked_copy_is_logged_without_its_contents_and_tried_again(client, clock, monkeypatch, caplog):
    from pathlib import Path

    api, kg, _ = client
    learned(kg, "Private clinic appointment", "chat-a")
    learned(kg, "Other chat fact", "chat-b")
    ours, _ = run(client, review(client, "chat", "chat-a"))
    locked, = copies_on_disk()
    run(client, review(client, "chat", "chat-b"))
    unlink = Path.unlink

    def held_open(path, *args, **options):
        if path == locked:
            raise PermissionError(13, "in use", str(path))
        return unlink(path, *args, **options)

    with monkeypatch.context() as patch, caplog.at_level("DEBUG"):
        patch.setattr(Path, "unlink", held_open)
        # "Delete the copy now" goes the same way, and never says a copy is deleted that is still there.
        with pytest.raises(Exception) as refused:
            api.delete_forget_copy(command_id=ours, validate=lambda: None)
        assert getattr(refused.value, "code", "") == "knowledge_copy_not_deleted"
        clock[0] += 31 * DAY
        assert kept_copies.sweep() == 1  # the other one still goes
        assert copies_on_disk() == [locked]
    assert locked.name in caplog.text and "clinic" not in caplog.text

    assert kept_copies.sweep() == 1 and copies_on_disk() == []


def test_brought_back_while_the_copy_is_locked_is_still_brought_back(client, monkeypatch, caplog):
    api, kg, _ = client
    fact = learned(kg, "Private clinic appointment", "chat-a")
    learned(kg, "Second fact", "chat-a")
    before = full_rows(kg)
    command_id, _ = run(client, review(client, "chat", "chat-a"))
    copy, = copies_on_disk()

    def undo():
        return api.undo_forget_source(command_id=command_id, validate=lambda: None)

    def offered():
        return api.read_forget_copies(kind="chat", source_id="chat-a", validate=lambda: None)["copies"]

    def locked(path, _value):
        raise PermissionError(13, "in use", str(path))

    content = copy.read_bytes()
    assert len(offered()) == 1
    with monkeypatch.context() as patch, caplog.at_level("DEBUG"):
        patch.setattr(kept_copies, "write", locked)
        assert undo()["restored_count"] == 2  # never "it failed" once they are back
    assert full_rows(kg) == before and offered() == []
    assert copy.read_bytes() == content  # listing never rewrites a copy
    assert copy.name in caplog.text and "clinic" not in caplog.text

    # Changed since, then Undo again: what the memory says now stays, and the copy keeps no memory any more.
    kg.update_entity(fact["id"], "Moved to Tuesday")
    changed = full_rows(kg)
    assert undo()["restored_count"] == 2
    assert full_rows(kg) == changed and b"clinic" not in copy.read_bytes()


@pytest.mark.parametrize(("content", "reason"), [
    (b"", "readable"), (b'{"subject": "clinic', "readable"), (b"\xff\xfe\x00", "readable"), (b"[]", "readable"),
    (b'{"subject": "clinic"}', "no usable date"), (b'{"undo_until": null}', "no usable date"),
    (b'{"undo_until": "clinic"}', "no usable date"), (b'{"undo_until": true}', "no usable date"),
    (b'{"undo_until": NaN}', "no usable date"), (b'{"undo_until": Infinity}', "no usable date"),
    (b'{"undo_until": 1' + b"0" * 400 + b"}", "no usable date"),
])
def test_a_copy_no_undo_could_use_is_never_kept_forever(client, clock, caplog, content, reason):
    _, kg, _ = client
    learned(kg, "Good fact", "chat-a")
    run(client, review(client, "chat", "chat-a"))
    good, = copies_on_disk()
    bad = good.parent / f"{'0' * 16}-{'a' * 32}.json"
    bad.write_bytes(content)

    with caplog.at_level("DEBUG"):
        assert kept_copies.sweep() == 1 and copies_on_disk() == [good]
    assert bad.name in caplog.text and reason in caplog.text  # why, and never what it held
    assert "clinic" not in caplog.text and good.name not in caplog.text


@pytest.mark.parametrize("content", [b"{cut short", b"{}"])
def test_undo_of_a_copy_that_cannot_be_used_says_it_is_gone(client, clock, content):
    api, kg, _ = client
    learned(kg, "Old fact", "chat-a")
    command_id, _ = run(client, review(client, "chat", "chat-a"))
    copies_on_disk()[0].write_bytes(content)
    assert undo_code(api, command_id) == "knowledge_undo_expired"  # its words say so; never a general error


def test_forgotten_while_the_clock_was_years_behind(client, clock):
    """A flat clock battery, say. Until the clock is put right Undo works; after that the copy's date is long
    past, so the copy goes early and Undo says it is gone. It is never kept longer than promised."""
    api, kg, _ = client
    right = clock[0]
    clock[0] = right - 6 * 365 * DAY
    app = RunningApp(clock)
    app.start()
    learned(kg, "First fact", "chat-a")
    learned(kg, "Second fact", "chat-b")
    first, _ = run(client, review(client, "chat", "chat-a"))
    second, _ = run(client, review(client, "chat", "chat-b"))
    assert api.undo_forget_source(command_id=first, validate=lambda: None)["restored_count"] == 1
    memories = full_rows(kg)

    clock[0] = right

    assert undo_code(api, second) == "knowledge_undo_expired"
    app.start()
    assert copies_on_disk() == [] and full_rows(kg) == memories


def test_a_clock_reset_at_start_up_deletes_nothing(client, clock, caplog):
    """A flat battery: Row-Bot starts in 2019 and sweeps at once, and the time is only set a minute later."""
    api, kg, _ = client
    learned(kg, "Private clinic appointment", "chat-a")
    memories = full_rows(kg)
    command_id, _ = run(client, review(client, "chat", "chat-a"))
    copy, = copies_on_disk()
    right = clock[0]
    clock[0] = 1_546_300_800.0
    with caplog.at_level("DEBUG"):
        RunningApp(clock).start()
    assert copy.exists() and copy.name in caplog.text and "clinic" not in caplog.text
    # Offered all the while, without a date that this clock makes nonsense.
    shown, = api.read_forget_copies(kind="chat", source_id="chat-a", validate=lambda: None)["copies"]
    assert shown["forgotten_at"] is None and shown["keep_until"] is None and shown["forgotten_count"] == 1

    clock[0] = right + 60
    app = RunningApp(clock)
    app.start()
    assert copies_on_disk() == [copy]  # the note went too: the recorded date counts again
    shown, = api.read_forget_copies(kind="chat", source_id="chat-a", validate=lambda: None)["copies"]
    assert shown["keep_until"]
    app.pass_days(28)
    assert api.undo_forget_source(command_id=command_id, validate=lambda: None)["restored_count"] == 1
    assert full_rows(kg) == memories
    app.pass_days(3)
    assert copies_on_disk() == []


def test_a_copy_dated_years_ahead_goes_thirty_days_after_it_is_first_seen(client, clock, caplog):
    api, kg, _ = client
    right = clock[0]
    clock[0] = right + 6 * 365 * DAY
    learned(kg, "Private clinic appointment", "chat-a")
    learned(kg, "Second fact", "chat-b")
    first, _ = run(client, review(client, "chat", "chat-a"))
    second, _ = run(client, review(client, "chat", "chat-b"))
    clock[0] = right
    app = RunningApp(clock)
    with caplog.at_level("DEBUG"):
        app.start()
        app.pass_days(29)
        assert api.undo_forget_source(command_id=second, validate=lambda: None)["restored_count"] == 1
        assert api.read_forget_copies(kind="chat", source_id="chat-a", validate=lambda: None)["copies"]
        app.pass_days(2)
    assert copies_on_disk() == [] and undo_code(api, first) == "knowledge_undo_expired"
    assert "too far ahead" in caplog.text and "clinic" not in caplog.text


def test_a_copy_dated_years_ahead_goes_at_the_next_start_when_the_app_was_closed(client, clock):
    _, kg, _ = client
    clock[0] += 6 * 365 * DAY
    learned(kg, "Old fact", "chat-a")
    run(client, review(client, "chat", "chat-a"))
    clock[0] -= 6 * 365 * DAY
    RunningApp(clock).start()
    clock[0] += 29 * DAY
    RunningApp(clock).start()
    assert copies_on_disk() != []
    clock[0] += 2 * DAY
    RunningApp(clock).start()
    assert copies_on_disk() == []


@pytest.mark.parametrize("battery", ["moved back once", "starts over every day"])
def test_a_clock_that_moves_back_never_keeps_a_copy_forever(client, clock, battery):
    _, kg, _ = client
    learned(kg, "Old fact", "chat-a")
    run(client, review(client, "chat", "chat-a"))
    clock[0] = reset = clock[0] - 6 * 365 * DAY
    app = RunningApp(clock)
    app.start()
    if battery == "moved back once":
        app.pass_days(20)
        clock[0] -= 365 * DAY
        app.start()
        app.pass_days(9)
        assert copies_on_disk() != []  # and not sooner for it
        app.pass_days(2)
    else:
        for _start in range(29 * 4):
            clock[0] = reset
            RunningApp(clock).start()
        assert copies_on_disk() != []
        for _start in range(2 * 4):
            clock[0] = reset
            RunningApp(clock).start()
    assert copies_on_disk() == []


@pytest.mark.parametrize("note", [b"", b"[]", b'{"waited": 9e99, "seen": "x"}', b'{"waited": Infinity, "seen": 1.0}'])
def test_a_damaged_wait_starts_over_and_one_without_its_copy_goes(client, clock, note):
    _, kg, _ = client
    learned(kg, "Old fact", "chat-a")
    run(client, review(client, "chat", "chat-a"))
    copy, = copies_on_disk()
    clock[0] -= 6 * 365 * DAY
    beside = copy.with_name(copy.name + ".wait")
    beside.write_bytes(note)
    app = RunningApp(clock)
    app.start()
    app.pass_days(29)
    assert copies_on_disk() == [copy, beside]
    copy.unlink()
    kept_copies.sweep()
    assert copies_on_disk() == []


def test_deleting_a_waiting_copy_now_leaves_nothing_beside_it(client, clock):
    api, kg, _ = client
    learned(kg, "Old fact", "chat-a")
    command_id, _ = run(client, review(client, "chat", "chat-a"))
    clock[0] -= 6 * 365 * DAY
    kept_copies.sweep()
    assert len(copies_on_disk()) == 2
    api.delete_forget_copy(command_id=command_id, validate=lambda: None)
    assert copies_on_disk() == []


def test_a_copy_being_written_is_left_alone_and_one_cut_short_goes(client, clock):
    folder = kept_copies.folder(kept_copies.FORGOTTEN)
    folder.mkdir(parents=True)
    writing, cut_short = folder / "tmp-now.json", folder / "tmp-old.json"
    for path, age in ((writing, 5), (cut_short, 2 * DAY)):
        path.write_text('{"entities": [', encoding="utf-8")
        os.utime(path, (clock[0] - age,) * 2)
    assert kept_copies.sweep() == 1 and copies_on_disk() == [writing]


def test_a_bad_source_is_refused_before_any_read(client):
    api, _, _ = client
    for source in ({"kind": "chat", "id": "../x"}, {"kind": "folder", "id": "x"}, {"kind": "chat"}):
        with pytest.raises(Exception) as refused:
            api.read_knowledge_maintenance_review(
                "knowledge.forget_source", {"catalog_revision": ZERO, "targets": [], "source": source},
                validate=lambda: None)
        assert getattr(refused.value, "code", "") == "invalid_knowledge_command"


@pytest.mark.parametrize("general", [False, True], ids=["in a project", "made general"])
def test_bring_back_puts_each_memory_where_it_belongs_now(client, general, reload_for_data_dir):
    """A chat's memory comes back to its project, a document's to the projects its document has moved to, and one
    the person made general stays general."""
    _threads, chat_projects = reload_for_data_dir(None, "row_bot.threads", "row_bot.chat_projects")
    from row_bot.project_memory import Scopes, make_general

    api, kg, _ = client
    before, after = (chat_projects.create_project(name)["id"] for name in ("Orchard", "Fleet"))
    props = {"source_context": {"kind": "document", "document_id": "upload_x"}}
    if general:
        props = make_general(props, "document:upload_x")
    kg.save_entity("fact", "Pear trees", "Planted in 2019.", source="document:upload_x", properties=props)
    learned(kg, "Launch date", "chat-a", project=before)
    chat_projects.link_documents(before, ["upload_x"])

    commands = [run(client, review(client, kind, source))[0]
                for kind, source in (("document", "upload_x"), ("chat", "chat-a"))]
    assert kg.find_by_subject(None, "Pear trees") is None and kg.find_by_subject(None, "Launch date") is None
    chat_projects.link_documents(after, ["upload_x"])
    chat_projects.unlink_document(before, "upload_x")
    for command in commands:
        assert api.undo_forget_source(command_id=command, validate=lambda: None)["status"] == "restored"

    scopes = Scopes()
    assert scopes.of(kg.find_by_subject(None, "Launch date")) == {before}
    assert scopes.of(kg.find_by_subject(None, "Pear trees")) == (set() if general else {after})
