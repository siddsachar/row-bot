"""What the approval log, answered approvals, reminders and Learning keep of a memory goes with it (5.6 F2)."""
# ruff: noqa: F811 -- the Dream Cycle's fixtures.
from __future__ import annotations

from contextlib import closing
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from row_bot import kept_copies, sqlite_cleanup
from tests.fixtures.learning import episode, save_learning_settings, signal
from tests.subsystem.dream_cycle.test_dream_cycle_memory_upkeep import night  # noqa: F401
from tests.subsystem.knowledge_graph.test_forget_by_source import clock  # noqa: F401
from tests.subsystem.knowledge_graph.test_forgotten_text import HOLD, data, files_with_the_word, forget, learned, store  # noqa: F401

pytestmark = pytest.mark.subsystem


@pytest.fixture
def everywhere(store, monkeypatch, reload_for_data_dir):
    """The other stores on the same data folder, as a running app has them."""
    kg, *_ = store
    tasks, proactive, learning = reload_for_data_dir(
        None, "row_bot.tasks", "row_bot.proactive.store", "row_bot.learning.store")
    return kg, tasks, proactive, learning


def asked_to_delete(tasks, memory: dict, call_id: str, by: str = "person", outcome: str = "allow") -> None:
    """What the approval of a chat's delete leaves: its row in the activity log and its answered request."""
    from row_bot import activity_log
    from row_bot.agent import _enrich_description

    words = _enrich_description("delete_memory", "Delete memory", "", {"memory_id": memory["id"]})
    asking = {"tool": "delete_memory", "label": "Delete memory", "description": words, "args": {"memory_id": memory["id"]}}
    activity_log.record(activity_log.ToolCall(
        call_id=call_id, tool="delete_memory", args={"memory_id": memory["id"]}, thread_id="chat-b",
        decisions=({"stage": "decided", "outcome": outcome, "by": by, "label": "Delete memory", "description": words},)))
    assert activity_log.flush()
    tasks.create_approval_request("run", "", "conversation", words, resume_kind="conversation", source_thread_id="chat-b",
                                  approval_payload_json={"interrupt": [asking]})
    with closing(tasks._get_conn()) as conn, conn:
        conn.execute("UPDATE approval_requests SET status = 'approved'")


def renews_tomorrow(kg, clock, memory_id: str) -> None:
    """A date in the memory near enough for a reminder, whatever day the fake clock starts on."""
    day = date.fromtimestamp(clock[0]) + timedelta(days=1)
    conn = kg._get_conn()
    with closing(conn), conn:
        conn.execute("UPDATE entities SET properties = json_set(properties, '$.renewal', ?) WHERE id = ?",
                     (day.isoformat(), memory_id))


def test_a_deleted_memorys_words_leave_every_other_store(everywhere, clock):
    kg, tasks, proactive, learning = everywhere
    from row_bot.learning import changes
    from row_bot.proactive.dates import DatesWatcher

    boat = learned(kg, "event", "Zanzibarquux boat", "The zanzibarquux boat's renewal is on 20 January.", 1)
    renews_tomorrow(kg, clock, boat["id"])
    found, _cursor = DatesWatcher().scan({}, clock[0])
    assert [proactive.add_moment(item, title=item.title, body=item.summary, now=clock[0]) for item in found]
    lesson = kg.save_entity("self_knowledge", "Zanzibarquux lesson", "Say zanzibarquux first.")
    learning.LearningStore().create()
    change = changes.draft_saved_lesson(lesson["id"])
    changes._lesson_record(learning.LearningStore(), change, lesson["id"], clock[0], status="in_use")
    for number, memory in enumerate((boat, lesson)):
        asked_to_delete(tasks, memory, f"call-{number}")

    kg.delete_entity(boat["id"])
    kg.delete_entity(lesson["id"])
    kept_copies.sweep()

    assert files_with_the_word() == set()


def activity_rows() -> list[tuple]:
    with closing(sqlite3.connect(data() / "activity.db")) as conn:
        return conn.execute("SELECT title, summary, outcome, decided_by FROM actions ORDER BY id").fetchall()


def approvals() -> list[tuple]:
    with closing(sqlite3.connect(data() / "tasks.db")) as conn:
        return conn.execute("SELECT message, status, approval_payload_json FROM approval_requests").fetchall()


def dated(kg, proactive, clock, subject="Zanzibarquux boat", day=1) -> tuple[dict, dict]:
    """A memory with a date, and the reminder made from it."""
    from row_bot.proactive.dates import DatesWatcher

    memory = learned(kg, "event", subject, f"The {subject.lower()} is insured.", day)
    renews_tomorrow(kg, clock, memory["id"])
    item, = [item for item in DatesWatcher().scan({}, clock[0])[0] if item.topic == subject]
    return memory, proactive.add_moment(item, title=item.title, body=item.summary, now=clock[0])


def test_the_record_of_an_approved_delete_stays_and_a_saved_memorys_keeps_its_words(everywhere):
    kg, tasks, *_ = everywhere
    gone = learned(kg, "fact", "Zanzibarquux boat", "The zanzibarquux boat is red.", 1)
    kept = learned(kg, "fact", "Garden", "The garden has mint.", 2)
    asked_to_delete(tasks, gone, "call-1")
    asked_to_delete(tasks, kept, "call-2", outcome="deny")
    kg.delete_entity(gone["id"])

    assert activity_rows() == [
        ("Delete memory", "Delete memory", "approved_by_you", "person"),
        ("Delete memory", "Delete memory: Garden: The garden has mint. "
         "Messages in this chat that mention it stay until you delete the chat.", "denied", "person")]
    (message, status, payload), (_, _, untouched) = approvals()
    assert (message, status) == ("Delete memory", "approved")
    asked, = json.loads(payload)["interrupt"]
    assert asked == {"tool": "delete_memory", "label": "Delete memory", "description": "", "args": {"memory_id": gone["id"]}}
    assert "The garden has mint." in untouched


def test_a_memory_deleted_in_a_chat_leaves_the_log_as_soon_as_its_card_is_answered(everywhere, monkeypatch):
    """In a real turn the log's row is written once the delete has run, after the delete's own clean-up."""
    from langchain_core.tools import tool

    from row_bot import activity_log
    from row_bot.agent import _enrich_description
    from row_bot.tools import approval_gate
    from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

    kg, *_ = everywhere
    boat = learned(kg, "fact", "Zanzibarquux boat", "The zanzibarquux boat is red.", 1)

    @tool
    def delete_memory(memory_id: str) -> str:
        """Delete a memory (asks first)."""
        refusal = approval_gate.gate_action({
            "tool": "delete_memory", "label": "Delete memory",
            "description": _enrich_description("delete_memory", "Delete memory", "", {"memory_id": memory_id})})
        return refusal or f"Deleted: {kg.delete_entity(memory_id)}"

    model = ScriptedModel(responses=[asks(call("delete_memory", "d1", memory_id=boat["id"])), says("Done.")], seen=[])
    turns = AgentTurns(monkeypatch, model, [delete_memory], approval_mode="approve")
    events = turns.send("Forget the boat.")
    assert activity_log.flush() and "zanzibarquux" in activity_rows()[0][1]  # The card waits, and says what it deletes.

    turns.answer(True, events)
    assert activity_log.flush()
    assert activity_rows() == [("Delete memory", "Delete memory", "approved_by_you", "person")]
    assert b"zanzibarquux" not in (data() / "activity.db").read_bytes().lower()


def test_an_approval_still_waiting_keeps_what_it_asks(everywhere):
    kg, tasks, *_ = everywhere
    boat = learned(kg, "fact", "Zanzibarquux boat", "The zanzibarquux boat is red.", 1)
    asked_to_delete(tasks, boat, "call-1")
    with closing(tasks._get_conn()) as conn, conn:
        conn.execute("UPDATE approval_requests SET status = 'pending'")
    kg.delete_entity(boat["id"])
    assert "zanzibarquux" in approvals()[0][2]


def test_all_of_it_waits_until_an_undo_can_no_longer_bring_the_memory_back(everywhere, clock):
    kg, tasks, proactive, _learning = everywhere
    boat, moment = dated(kg, proactive, clock)
    asked_to_delete(tasks, boat, "call-1", outcome="deny")
    forget(kg)
    kept_copies.sweep()
    assert {"activity.db", "tasks.db", "proactive.db"} <= files_with_the_word()

    clock[0] += 30 * 24 * 3600 + 1
    kept_copies.sweep()
    assert files_with_the_word() == set()


def test_delete_the_copy_now_clears_the_wiki_vault_and_these_stores_at_once(everywhere, clock):
    from row_bot import wiki_vault

    kg, tasks, proactive, _learning = everywhere
    boat, _moment = dated(kg, proactive, clock)
    asked_to_delete(tasks, boat, "call-1", outcome="deny")
    wiki_vault.rebuild_vault()
    kept_copies.sweep()  # An earlier one has compacted these files once.
    held = files_with_the_word()
    assert {"activity.db", "tasks.db", "proactive.db"} <= held and any(name.startswith("vault/") for name in held)

    forget(kg)
    assert kg.delete_forgotten_copy(HOLD) == {"status": "deleted", "stays": [], "away": []}
    assert files_with_the_word() == set()


def test_a_reminder_is_shown_nowhere_once_its_memory_is_forgotten(everywhere, clock):
    from datetime import datetime

    from row_bot.application import client_proactive
    from row_bot.proactive import day

    kg, _tasks, proactive, _learning = everywhere
    _boat, moment = dated(kg, proactive, clock)
    at = datetime.fromtimestamp(clock[0])
    assert [item["moment_id"] for item in client_proactive.for_you()["items"]] == [moment["id"]]
    assert "Zanzibarquux" in day.for_you(at)[0] and "Zanzibarquux" in day.day_wrap(at)

    forget(kg)  # Its words stay for the Undo, and only for that.
    assert client_proactive.for_you()["items"] == []
    assert day.for_you(at) == ("", []) and "Zanzibarquux" not in day.day_wrap(at)


def test_a_reminder_that_was_shown_keeps_when_and_loses_its_words_and_others_stay(everywhere, clock):
    kg, _tasks, proactive, _learning = everywhere
    boat, moment = dated(kg, proactive, clock)
    _garden, other = dated(kg, proactive, clock, "Garden", 2)
    for item in (moment, other):
        proactive.move(item["id"], "shown", from_states=("pending",), now=clock[0], shown_at=clock[0], surface="buddy")
        proactive.log("moment", f"You dismissed \u201c{item['title']}\u201d.", now=clock[0], moment_id=item["id"])
    kg.delete_entity(boat["id"])

    left = {item["id"]: item for item in proactive.list_moments()}
    assert left[other["id"]]["title"] == other["title"] and left[other["id"]]["state"] == "shown"
    shown = left[moment["id"]]
    assert (shown["title"], shown["body"], shown["state"], shown["shown_at"]) == (
        proactive.MEMORY_GONE, "", "dropped_stale", clock[0])
    assert [row["summary"] for row in proactive.activity()] == [
        f"You dismissed \u201c{other['title']}\u201d.", "You dismissed \u201cA memory deleted since\u201d."]


def lesson_change(changes, title: str, text: str) -> str:
    from row_bot import evolution

    learning = {"issue": "x", "kind_of_work": "document_lookups", "state": "tested", "why": {}}
    return str(evolution.create_proposal(insight_ids=[], proposal_type="lesson", title=title, rationale="found", payload={
        "text": text, "kind_of_work": "document_lookups", "learning": learning}, status="ready", dedupe=False)["id"])


def test_a_lesson_keeps_its_words_after_undo_and_loses_them_when_its_memory_is_deleted(everywhere):
    kg, _tasks, _proactive, learning = everywhere
    from row_bot.learning import changes

    store = learning.LearningStore()
    store.create()
    undone = lesson_change(changes, "Garden", "Say mint first.")
    changes.use(undone)
    changes.undo(undone)
    deleted = lesson_change(changes, "Zanzibarquux", "Say zanzibarquux first.")
    changes.use(deleted)
    kg.delete_entity(changes.block(changes.get(deleted))["memory_id"])
    kept_copies.sweep()

    assert files_with_the_word() == set()
    assert changes.view_state(changes.get(deleted)) == "not_used"
    kept = changes.get(undone)
    assert (kept["title"], kept["payload"]["text"]) == ("Garden", "Say mint first.")
    for change, title, status in ((undone, "Garden", "off"), (deleted, "", "deleted")):
        record = store.get("lesson", changes.block(changes.get(change))["lesson_id"])
        assert (record.title, record.status) == (title, status)
    changes.edit(undone, "Say mint last.")  # Still the person's to change and test again.


def test_stores_that_were_never_used_are_not_made(store):
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is red.", 1)
    before = {path.name for path in data().iterdir()}
    kg.delete_entity(boat["id"])
    kept_copies.sweep()
    after = {path.name for path in data().iterdir()} - before
    assert not after & {"activity.db", "tasks.db", "proactive.db", "learning.db", "learning", "controlled_evolution.json"}


@pytest.mark.parametrize("name", ["activity.db", "tasks.db", "proactive.db", "learning.db", "controlled_evolution.json"])
def test_a_damaged_store_never_stops_a_delete_or_the_others(everywhere, clock, name):
    kg, tasks, proactive, learning = everywhere
    learning.LearningStore().create()
    boat, _moment = dated(kg, proactive, clock)
    asked_to_delete(tasks, boat, "call-1", outcome="deny")
    (data() / "controlled_evolution.json").write_text("{}", encoding="utf-8")
    for suffix in ("-wal", "-shm"):
        (data() / f"{name}{suffix}").unlink(missing_ok=True)
    (data() / name).write_bytes(b"{ zanzibarquux \x00 not a store")

    assert kg.delete_entity(boat["id"])
    kept_copies.sweep()
    assert kg.get_entity(boat["id"]) is None
    assert files_with_the_word() - {f"{name}{suffix}" for suffix in ("", "-wal", "-shm")} == set()


def test_an_agent_paused_at_an_approval_keeps_what_it_goes_on_with(everywhere):
    from row_bot import agent_runs

    kg, tasks, *_ = everywhere
    boat = learned(kg, "fact", "Zanzibarquux boat", "The zanzibarquux boat is red.", 1)
    waits = {"approval_id": "a", "interrupts": [{"__interrupt_id": "i", "tool": "delete_memory", "label": "Delete memory",
             "description": "Delete memory: Zanzibarquux boat", "args": {"memory_id": boat["id"]}}]}
    for run_id in ("paused", "over"):
        agent_runs.create_agent_run(run_id=run_id, prompt="Tidy up", resume_state_json=waits)
    with closing(tasks._get_conn()) as conn, conn:
        conn.execute("UPDATE agent_runs SET status = CASE id WHEN 'paused' THEN 'waiting_approval' ELSE 'completed' END")
    kg.delete_entity(boat["id"])

    assert agent_runs.get_agent_run("paused")["resume_state_json"] == waits
    over = agent_runs.get_agent_run("over")["resume_state_json"]
    assert over == {**waits, "interrupts": [{**waits["interrupts"][0], "description": ""}]}


def test_a_brief_that_named_the_memory_loses_its_text_and_other_briefs_keep_theirs(everywhere, clock):
    from row_bot.proactive.model import Candidate

    kg, _tasks, proactive, _learning = everywhere
    boat, _moment = dated(kg, proactive, clock, "Zan", 1)
    texts = {"about": "Your ZAN renewal is close.", "other": "Zanzibar has rain today."}
    for number, (key, text) in enumerate(texts.items(), 1):
        brief = Candidate(watcher="briefs", kind="brief", title="Morning brief", summary="", key=key, evidence=())
        proactive.add_moment(brief, title="Morning brief", body=text, now=clock[0] + number)
    kg.delete_entity(boat["id"])
    left = [moment["body"] for moment in proactive.list_moments() if moment["kind"] == "brief"]
    assert sorted(left) == [proactive.BRIEF_GONE, texts["other"]]


def test_a_rule_of_the_persons_stays_and_the_line_on_what_it_left_out_loses_the_name(everywhere, clock):
    from datetime import datetime

    from row_bot.proactive import engine, feedback, settings
    from row_bot.proactive.dates import DatesWatcher

    kg, _tasks, proactive, _learning = everywhere
    boat = learned(kg, "event", "Zanzibarquux boat", "The boat is insured.", 1)
    renews_tomorrow(kg, clock, boat["id"])
    rule = proactive.save_rule(feedback.check_rule({"type": "never_about", "topic": "Zanzibarquux"}), now=clock[0])
    at = datetime.fromtimestamp(clock[0])
    assert engine._gather(DatesWatcher().scan({}, clock[0])[0], settings.load(), at) == []
    assert "Zanzibarquux boat" in proactive.activity()[0]["summary"]

    kg.delete_entity(boat["id"])
    assert [line["summary"] for line in proactive.activity()] == [proactive.LEFT_OUT_GONE]
    assert proactive.rules() == [rule]


@pytest.mark.slow
def test_words_deleted_before_this_version_leave_the_files_once_and_a_busy_one_is_tried_again(everywhere):
    kg, tasks, proactive, _learning = everywhere
    learned(kg, "fact", "Garden", "The garden has mint.", 1)
    names = {"activity.db": "user_version", "proactive.db": "user_version", "tasks.db": "application_id"}
    asked_to_delete(tasks, {"id": "x", "subject": "Garden", "description": "Mint."}, "call-1")
    proactive.log("pass", "Looked.", now=1.0)
    schema = tasks._get_conn().execute("PRAGMA user_version").fetchone()[0]
    for name in names:
        with closing(sqlite3.connect(data() / name)) as conn, conn:  # As 5.5 deleted: nothing overwritten.
            conn.execute("PRAGMA secure_delete=OFF")
            conn.execute("CREATE TABLE old (words TEXT)")
            conn.executemany("INSERT INTO old VALUES (?)", [("zanzibarquux " * 30,)] * 200)
            conn.commit()
            conn.execute("DROP TABLE old")
    assert {"activity.db", "tasks.db", "proactive.db"} <= {name.removesuffix("-wal") for name in files_with_the_word()}

    with closing(sqlite3.connect(data() / "tasks.db", isolation_level=None)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM approval_requests").fetchone()
        kept_copies.sweep()
        assert {name.removesuffix("-wal") for name in files_with_the_word()} == {"tasks.db"}
    kept_copies.sweep()
    assert files_with_the_word() == set()
    for name, marker in names.items():
        with closing(sqlite3.connect(data() / name)) as conn:
            assert conn.execute(f"PRAGMA {marker}").fetchone()[0] == 1
    assert tasks._get_conn().execute("PRAGMA user_version").fetchone()[0] == schema


def at_each_pause(monkeypatch, work) -> None:
    """Do *work* whenever a clean-up pauses, on a clock that only its pauses move."""
    clock = [0.0]

    def sleep(seconds: float) -> None:
        clock[0] += seconds
        work()

    monkeypatch.setattr(sqlite_cleanup, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))


@pytest.mark.parametrize("clean_up", ["the log", "the one-time rewrite"])
def test_a_write_gets_in_at_every_pause_while_a_reader_keeps_a_clean_up_trying(tmp_path, monkeypatch, clean_up):
    """Counted, not timed: the writer gives up at once, so it only gets in when the clean-up holds nothing."""
    path, written = tmp_path / "any.db", []

    def write() -> None:
        with closing(sqlite3.connect(path, timeout=0)) as writer, writer:
            writer.execute("INSERT INTO t VALUES ('more')")
        written.append(True)

    def tidy(conn: sqlite3.Connection) -> None:
        if clean_up == "the log":
            sqlite_cleanup.empty_log(conn)
        else:
            sqlite_cleanup.compact_once(conn, path, 1, lambda _conn: renumbered.append(True))

    renumbered: list[bool] = []
    at_each_pause(monkeypatch, write)
    with closing(sqlite3.connect(path, timeout=0.5)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE t (words TEXT)")
        write()
        with closing(sqlite3.connect(path, isolation_level=None)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT count(*) FROM t").fetchone()
            write()  # So the log holds what the reader doesn't see yet.
            with pytest.raises(sqlite3.OperationalError, match="being read"):
                tidy(conn)
        assert len(written) >= 7 and not renumbered  # Two before, and one at each pause of half a second.
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 500  # The caller's own, as it was.
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
        tidy(conn)
        assert Path(f"{path}-wal").stat().st_size == 0 or clean_up != "the log"
        assert bool(renumbered) == (clean_up != "the log")
        assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == len(written)


def write_activity(everywhere, number: int) -> None:
    from row_bot import activity_log

    asked = {"id": "x", "subject": "Garden", "description": "Mint."}
    activity_log.record(activity_log.ToolCall(
        call_id=f"call-{number}", tool="delete_memory", args={"memory_id": asked["id"]}, thread_id="chat-b",
        decisions=({"stage": "decided", "outcome": "deny", "by": "person", "label": "Delete memory"},)))
    assert activity_log.flush()


def write_tasks(everywhere, number: int) -> None:
    everywhere[1].create_approval_request("run", "", "conversation", f"Garden {number}?", resume_kind="conversation",
                                          source_thread_id="chat-b")


def write_learning(everywhere, number: int) -> None:
    everywhere[3].LearningStore().set_meta_values({f"garden {number}": "mint"})


@pytest.mark.parametrize("name,table,write", [
    ("activity.db", "actions", write_activity), ("tasks.db", "approval_requests", write_tasks),
    ("learning.db", "meta", write_learning)])  # proactive.db keeps no write-ahead log.
def test_a_store_in_use_saves_at_every_pause_of_a_sweep_that_a_reader_keeps_trying(
        everywhere, monkeypatch, name, table, write):
    everywhere[3].LearningStore().create()

    def rows() -> int:
        with closing(sqlite3.connect(data() / name)) as conn:
            return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    write(everywhere, 0)
    before, pauses = rows(), []

    def save() -> None:
        pauses.append(True)
        write(everywhere, len(pauses))

    at_each_pause(monkeypatch, save)
    with closing(sqlite3.connect(data() / name, isolation_level=None)) as reader:
        reader.execute("BEGIN")
        reader.execute(f"SELECT count(*) FROM {table}").fetchone()
        write(everywhere, 1000)
        kept_copies.sweep()
    assert 10 <= len(pauses) <= 11  # A second of trying, once in a sweep.
    assert rows() == before + 1 + len(pauses)


@pytest.mark.parametrize("learning", [{}, {"enabled": False}, {"paused": True}], ids=["on", "off", "paused"])
def test_a_purge_leaves_the_log_of_a_store_being_read_to_the_sweep_and_refuses_no_write(
        everywhere, monkeypatch, learning):
    store = everywhere[3].LearningStore()
    store.create()
    store.put_many([episode("chat-b"), signal("chat-b", note="zanzibarquux " * 30)])
    save_learning_settings(data(), **learning)
    written = []

    def write_from_elsewhere() -> None:  # Another process: it doesn't share the store's own lock.
        with closing(sqlite3.connect(data() / "learning.db", timeout=0)) as other, other:
            other.execute("INSERT INTO meta VALUES (?, 'mint')", (f"garden {len(written)}",))
        written.append(True)

    at_each_pause(monkeypatch, write_from_elsewhere)
    with closing(sqlite3.connect(data() / "learning.db", isolation_level=None)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM records").fetchone()
        assert store.purge_thread("chat-b").total == 2
        assert 10 <= len(written) <= 11  # A second of trying.
        assert files_with_the_word()
        reader.execute("COMMIT")
        kept_copies.sweep()  # Its connection stays open: closing the last one would empty the log by itself.
        assert files_with_the_word() == set()
    assert store.find("signal") == [] and store.meta_value("garden 0") == "mint"


@pytest.mark.slow
def test_a_workflow_at_work_is_never_refused_by_the_sweep_which_tries_again_later(everywhere):
    _kg, tasks, _proactive, _learning = everywhere

    def approval() -> None:
        tasks.create_approval_request("run", "", "conversation", "Zanzibarquux?", resume_kind="conversation",
                                      source_thread_id="chat-b")

    def compacted() -> bool:
        with closing(sqlite3.connect(data() / "tasks.db")) as conn:
            return conn.execute("PRAGMA application_id").fetchone()[0] == 1

    approval()
    with closing(sqlite3.connect(data() / "tasks.db", isolation_level=None)) as workflow:
        workflow.execute("BEGIN IMMEDIATE")  # It is writing: the tidy leaves the file for the next sweep.
        workflow.execute("UPDATE approval_requests SET message = 'Written'")
        kept_copies.sweep()
        workflow.execute("COMMIT")
    assert not compacted()

    with closing(sqlite3.connect(data() / "tasks.db", isolation_level=None)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM approval_requests").fetchone()
        approval()  # So the write-ahead log can't be emptied while the reader stays.
        tidy = threading.Thread(target=kept_copies.sweep)
        tidy.start()
        waits = []
        while tidy.is_alive():
            began = time.monotonic()
            approval()
            waits.append(time.monotonic() - began)
        tidy.join()
    assert waits and max(waits) < 4  # A write waits at most 5 s before it fails.
    assert not compacted()

    kept_copies.sweep()
    assert compacted()
    with closing(tasks._get_conn()) as conn:
        assert conn.execute("SELECT count(*), sum(message = 'Written') FROM approval_requests").fetchone()[:] == (
            len(waits) + 2, 1)
