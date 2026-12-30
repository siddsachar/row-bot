"""What is forgotten leaves Row-Bot's own records too (5.6 F2).

A memory's words are also in the journals Activity reads, in memory.db's old table and search index, and in the
log. Destructive on purpose and never past what is gone, so these run in the pull request lane.
"""
# ruff: noqa: F811 -- the Dream Cycle's fixtures.
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from functools import partial
import json
import logging
from pathlib import Path
import re
import sqlite3
import threading
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage
import pytest

from row_bot import kept_copies, memory_backups, memory_traces, sqlite_cleanup
from row_bot.application import memory_export
from row_bot.log_redaction import memory_logger, protect
from row_bot.logging_config import JsonFormatter
from tests.helpers.data_folder import read_every_file
from tests.helpers.kept_copies import first_days_over
from tests.subsystem.dream_cycle.test_dream_cycle_memory_upkeep import _memory, _search, night  # noqa: F401
from tests.subsystem.knowledge_graph.test_forget_by_source import clock  # noqa: F401

pytestmark = pytest.mark.subsystem

HOLD = "a" * 32
DAY = 24 * 3600
NEEDLE = b"barquux"  # Of "zanzibarquux", without the start a search index may share with the word before it.


def data() -> Path:
    return kept_copies.folder("")


def files_with_the_word() -> set[str]:
    """Every file that holds the word, but the chats themselves."""
    kept = ((path.relative_to(data()), content) for path, content in read_every_file(data()).items()
            if not path.name.startswith("threads.db"))
    return {path.as_posix() for path, content in kept if NEEDLE in (content + str(path).encode()).lower()}


def rows(name: str) -> list[dict]:
    return json.loads((data() / name).read_text(encoding="utf-8"))


def learned(kg, kind, subject, description, day, chat="chat-a"):
    """A memory saved from a chat, so forgetting the chat forgets it."""
    entity = _memory(kg, kind, subject, description, day)
    conn = kg._get_conn()
    conn.execute("UPDATE entities SET properties = ? WHERE id = ?", (json.dumps(
        {"source_thread_id": chat, "source_context": {"kind": "thread", "thread_id": chat}}), entity["id"]))
    conn.commit()
    conn.close()
    return kg.get_entity(entity["id"])


def old_table(kg, *kept: tuple[str, str]) -> None:
    """The table a profile from before the knowledge graph still has."""
    with sqlite3.connect(kg.DB_PATH) as conn:
        conn.execute("CREATE TABLE memories_v35_backup (id TEXT PRIMARY KEY, category TEXT, subject TEXT, content TEXT)")
        conn.executemany("INSERT INTO memories_v35_backup VALUES (?, 'fact', 'Old', ?)", kept)


def old_ids(kg) -> set[str]:
    with sqlite3.connect(kg.DB_PATH) as conn:
        return {row[0] for row in conn.execute("SELECT id FROM memories_v35_backup")}


def forget(kg, chat="chat-a", hold=HOLD) -> dict:
    from row_bot import knowledge_views

    conn = kg._get_conn()
    try:
        selection = knowledge_views.source_selection(conn, "chat", chat)
    finally:
        conn.close()
    return kg.forget_reviewed_source("chat", chat, selection_revision=selection.revision, hold_id=hold,
                                     validate=lambda: None)


def dreamt(*entries: tuple[str, dict]) -> None:
    """A Dream Cycle's journal with one run."""
    run = {"cycle_id": "c1", "timestamp": "2026-12-01T03:00:00", "summary": "1 merge(s)", "duration_s": 4.5,
           "merges": [], "superseded": [], "enrichments": [], "inferred_relations": [], "errors": ["kept as it is"]}
    for kind, entry in entries:
        run[kind].append(entry)
    (data() / memory_traces.DREAMS).write_text(json.dumps([run]), encoding="utf-8")


def enriched(entity: dict, text="zanzibarquux") -> tuple[str, dict]:
    return "enrichments", {"entity_id": entity["id"], "subject": entity["subject"], "old_length": 4,
                           "new_length": 9, "old_description": text, "new_description": text}


@pytest.fixture
def store(night, clock, monkeypatch, reload_for_data_dir):
    """The Dream Cycle's fixtures with the vault on inside the data folder, and the app's file log at full detail."""
    _threads, kg, evolution, dream, model = night
    wiki, _policy = reload_for_data_dir(None, "row_bot.wiki_vault", "row_bot.memory_policy")
    from row_bot.application import memory_import, memory_review  # Before the clock: they keep it at import.

    for module in (memory_import, memory_review):
        monkeypatch.setattr(module, "_now", lambda: clock[0])
    monkeypatch.setattr("time.time", lambda: clock[0])
    wiki.set_vault_path(str(data() / "vault"))
    wiki.set_enabled(True)
    (data() / "logs").mkdir(exist_ok=True)
    handler = logging.FileHandler(data() / "logs" / "row-bot.log", encoding="utf-8")
    handler.setFormatter(JsonFormatter())
    protect(handler)
    logger = logging.getLogger("row_bot")
    monkeypatch.setattr(logger, "level", logger.level)
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    yield kg, evolution, dream, model
    logger.removeHandler(handler)
    handler.close()


def test_a_forgotten_word_is_nowhere_in_the_data_folder_after_thirty_days(store, night, clock, monkeypatch):
    """The one test that protects all of it: saved, merged, rewritten, linked, recalled, exported, forgotten."""
    kg, evolution, dream, model = store
    threads = night[0]
    from row_bot import memory_policy, wiki_vault
    from row_bot.application import memory_review

    marina = learned(kg, "place", "Zanzibarquux marina", "Zanzibarquux marina by the lake.", 1)
    again = learned(kg, "place", "The marina", "Zanzibarquux marina is near the lake.", 2)
    fee = learned(kg, "fact", "Berth fee", "The zanzibarquux berth costs 10 pounds.", 3)
    price = learned(kg, "fact", "Berth price", "The zanzibarquux berth costs 20 pounds now.", 4)
    bob = _memory(kg, "person", "Bob", "Bob, a neighbour.", 5)
    old_table(kg, (marina["id"], "zanzibarquux"), (again["id"], "zanzibarquux"), (bob["id"], "Bob"))
    for thread, text in (("t1", "Bob sails from Zanzibarquux marina near the lake."),
                         ("t2", "Zanzibarquux marina near the lake has a boat for Bob.")):
        threads.create_thread(thread, thread_id=thread, seed_default_skills=False)
        threads.append_checkpoint_messages(thread, [HumanMessage(id=f"{thread}-h", content=text),
                                                    AIMessage(id=f"{thread}-a", content="Noted.")])
    _search(kg, monkeypatch, {frozenset((marina["id"], again["id"])): 0.9, frozenset((fee["id"], price["id"])): 0.9})
    model.decide = lambda block: "same" if "marina" in block else "replaces"
    model.merged = "Zanzibarquux marina near the lake."

    def answer(prompt, **options):
        if "thin description" in prompt and "Zanzibarquux marina" in prompt.split("excerpt")[0]:
            return '{"description": "Zanzibarquux marina near the lake has a boat for Bob."}'
        if "co-occur in" in prompt:
            return json.dumps({"has_relation": True, "relation_type": "sails_from", "confidence": 0.9, "source": "Bob",
                               "target": "Zanzibarquux marina", "evidence": "Bob sails from Zanzibarquux marina"})
        return model(prompt, **options)

    monkeypatch.setattr(dream, "_llm_call", answer)
    summary = dream.run_dream_cycle()
    assert [len(summary[key]) for key in ("merges", "superseded", "enrichments", "inferred_relations")] == [1, 1, 1, 1]
    # Enriched from two other conversations, it would stay (U122): here it is as if both were the forgotten chat.
    enriched_now = json.loads(kg.get_entity(marina["id"])["properties"])
    assert {"chat:t1", "chat:t2"} < set(enriched_now["learned_from"])
    kg.update_entity(marina["id"], None, origin="", properties={
        **enriched_now, "learned_from": [f"chat:{enriched_now['source_thread_id']}"]})
    wiki_vault.rebuild_vault()
    memory_review.backup()
    evolution.mark_needs_review(fee["id"], "10 pounds at zanzibarquux, or 20?", actor="extraction")
    evolution.append_journal("wiki_import", entity_id=marina["id"], details={"vault_path": "Zanzibarquux marina.md"})
    memory_policy.record_recall_trace(memory_policy.MemoryRecallDecision(
        True, "selected", "where is the boat", [marina], 1,
        {"top_scores": [{"id": marina["id"], "subject": marina["subject"], "final": 0.9}]}))

    before = files_with_the_word()
    assert {"memory.db", memory_traces.DREAMS, memory_traces.CHANGES} <= before
    assert any(name.startswith("vault/") for name in before)
    assert memory_backups.WHOLE_GRAPH in before and any(name.startswith(memory_backups.REVIEW_PREFIX) for name in before)
    assert not {name for name in before if name.startswith("logs/")} and memory_traces.RECALLS not in before

    forget(kg)
    clock[0] += 29 * DAY
    kept_copies.sweep()
    assert any(name.startswith(kept_copies.FORGOTTEN) for name in files_with_the_word())  # Undo still works.
    clock[0] += DAY + 1
    kept_copies.sweep()

    assert files_with_the_word() == set()
    assert kg.get_entity(bob["id"])["description"] == "Bob, a neighbour." and old_ids(kg) == {bob["id"]}
    [run] = rows(memory_traces.DREAMS)
    [merge] = run["merges"]
    assert merge["survivor_id"] == marina["id"] and merge["survivor_subject"] == ""
    assert merge["score"] == summary["merges"][0]["score"]
    assert run["timestamp"] == summary["timestamp"] and run["summary"] == summary["summary"]
    assert run["enrichments"][0]["new_length"] == summary["enrichments"][0]["new_length"]


def test_until_the_copy_goes_nothing_is_taken_out_and_undo_brings_it_all_back(store):
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is called zanzibarquux.", 1)
    old_table(kg, (boat["id"], "zanzibarquux"))
    dreamt(enriched(boat))
    before = (data() / memory_traces.DREAMS).read_bytes()

    forget(kg)
    kept_copies.sweep()
    assert (data() / memory_traces.DREAMS).read_bytes() == before and old_ids(kg) == {boat["id"]}

    assert kg.bring_back_forgotten(HOLD)["restored_count"] == 1
    kept_copies.sweep()
    assert (data() / memory_traces.DREAMS).read_bytes() == before and old_ids(kg) == {boat["id"]}
    assert kg.get_entity(boat["id"]) == boat


def test_deleting_the_copy_now_takes_the_text_out_now(store):
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is called zanzibarquux.", 1)
    old_table(kg, (boat["id"], "zanzibarquux"))
    dreamt(enriched(boat))
    forget(kg)

    assert kg.delete_forgotten_copy(HOLD) == {"status": "deleted", "stays": [], "away": []}

    # The wiki vault keeps its own copy for 30 days; deleting that now is its own change.
    assert {name for name in files_with_the_word() if not name.startswith("vault/")} == set()
    assert old_ids(kg) == set()


def test_the_copy_stays_when_the_records_cannot_be_written(store, monkeypatch):
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is called zanzibarquux.", 1)
    dreamt(enriched(boat))
    forget(kg)
    with monkeypatch.context() as held:
        held.setattr(memory_traces, "_write", lambda *_args: (_ for _ in ()).throw(PermissionError("in use")))
        with pytest.raises(ValueError, match="knowledge_copy_not_deleted"):
            kg.delete_forgotten_copy(HOLD)
    assert kg.bring_back_forgotten(HOLD)["restored_count"] == 1  # Never said to be deleted, and it isn't.


@pytest.mark.parametrize("way", ["one", "several", "all", "document"])
def test_a_deleted_memory_leaves_at_once_and_no_other_does(store, way):
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is called zanzibarquux.", 1)
    dog = _memory(kg, "fact", "Dog", "The dog is called Miso.", 2)
    old_table(kg, (boat["id"], "zanzibarquux"), (dog["id"], "Miso"))
    dreamt(enriched(boat), enriched(dog, "Miso"))
    if way == "one":
        assert kg.delete_entity(boat["id"])
    elif way == "document":
        conn = kg._get_conn()
        conn.execute("UPDATE entities SET source = 'document:boats.pdf' WHERE id = ?", (boat["id"],))
        conn.commit()
        conn.close()
        assert kg.delete_entities_by_source("document:boats.pdf") == 1
    else:
        from row_bot import knowledge_views

        every = {"catalog_revision": knowledge_views.list_saved_entities(limit=1).revision, "delete_all": True}
        one = {"expected_revisions": {boat["id"]: knowledge_views.read_saved_entity_detail(boat["id"]).revision}}
        outcome = kg.delete_reviewed_entities(**(every if way == "all" else one), validate=lambda: None)
        assert boat["id"] in outcome["deleted"]

    [run] = rows(memory_traces.DREAMS)
    assert run["enrichments"][0] == {**enriched(boat)[1], "subject": "", "old_description": "", "new_description": ""}
    assert run["errors"] == ["kept as it is"] and run["duration_s"] == 4.5
    if way == "all":
        assert old_ids(kg) == set() and run["enrichments"][1]["subject"] == ""
    else:
        assert old_ids(kg) == {dog["id"]} and run["enrichments"][1] == enriched(dog, "Miso")[1]


def test_the_sweep_cleans_up_after_memories_deleted_before_this_version(store):
    """Their text is only in the records now; a merged one's stays while the memory it went into is there."""
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is red.", 1)
    gone, merged = {"id": "gone1", "subject": "Zanzibarquux"}, {"id": "dup1", "subject": "The red boat"}
    old_table(kg, ("gone1", "zanzibarquux"), (boat["id"], "The boat is red."))
    merge = {"survivor_id": boat["id"], "survivor_subject": "Boat", "duplicate_id": "dup1",
             "duplicate_subject": "The red boat", "merged_description": "The boat is red.", "aliases": "The red boat"}
    dreamt(enriched(gone), enriched(merged, "red"), ("merges", merge))
    (data() / memory_traces.RECALLS).write_text(json.dumps(
        [{"allowed": True, "top_scores": [{"id": "gone1", "subject": "Zanzibarquux", "final": 0.9}]}]), encoding="utf-8")

    kept_copies.sweep()

    assert files_with_the_word() == set() and old_ids(kg) == {boat["id"]}
    [run] = rows(memory_traces.DREAMS)
    assert run["merges"] == [merge] and run["enrichments"][1] == enriched(merged, "red")[1]
    assert rows(memory_traces.RECALLS)[0]["top_scores"] == [{"id": "gone1", "final": 0.9}]
    settled = (data() / memory_traces.DREAMS).stat().st_mtime_ns
    kept_copies.sweep()
    assert (data() / memory_traces.DREAMS).stat().st_mtime_ns == settled  # Twice is once.


@pytest.mark.parametrize("unreadable", ["copy", "store", "journal"])
def test_a_read_error_changes_nothing(store, monkeypatch, unreadable):
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is called zanzibarquux.", 1)
    old_table(kg, (boat["id"], "zanzibarquux"))
    dreamt(enriched(boat))
    before = (data() / memory_traces.DREAMS).read_bytes()
    forget(kg)

    def refuse(*_args, **_kwargs):
        raise PermissionError("in use")

    if unreadable == "copy":
        monkeypatch.setattr(kept_copies, "read", refuse)
    elif unreadable == "store":
        monkeypatch.setattr(kg, "saved_ids", refuse)
    else:
        monkeypatch.setattr(memory_traces, "_read", refuse)
    assert memory_traces.clean_up() is False
    assert (data() / memory_traces.DREAMS).read_bytes() == before and old_ids(kg) == {boat["id"]}


@pytest.mark.parametrize(("name", "damaged", "readable"), [
    (memory_traces.DREAMS, [{"merges": 5}], False),
    (memory_traces.CHANGES, [{"entity_ids": 5, "details": 3}], True),
    (memory_traces.RECALLS, [{"top_scores": 5}], True)])
def test_a_damaged_record_never_fails_a_delete(store, name, damaged, readable):
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is called zanzibarquux.", 1)
    dog = _memory(kg, "fact", "Dog", "The dog is called Miso.", 2)
    old_table(kg, (boat["id"], "zanzibarquux"), (dog["id"], "Miso"))
    dreamt(enriched(boat))
    (data() / name).write_text(json.dumps(damaged), encoding="utf-8")

    assert kg.delete_entity(boat["id"])

    assert files_with_the_word() == set() and old_ids(kg) == {dog["id"]}  # Every other record is cleaned.
    assert memory_traces.clean_up() is readable and rows(name) == damaged


def test_an_error_nobody_foresaw_leaves_that_record_and_no_other(store, monkeypatch):
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is called zanzibarquux.", 1)
    old_table(kg, (boat["id"], "zanzibarquux"))
    dreamt(enriched(boat))

    def broken(*_args):
        raise TypeError("zanzibarquux")

    monkeypatch.setattr(memory_traces, "_blank_dream", broken)
    assert kg.delete_entity(boat["id"]) and memory_traces.clean_up() is False
    assert files_with_the_word() == {memory_traces.DREAMS} and old_ids(kg) == set()


class Renumbering(sqlite3.Connection):
    """SQLite may give the rows of a table other rowids when it compacts a database; this one always does."""

    def execute(self, sql, *args):
        done = super().execute(sql, *args)
        if sql == "VACUUM":
            triggers = [tuple(row) for row in super().execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'entities'")]
            for trigger, _sql in triggers:
                super().execute(f"DROP TRIGGER {trigger}")
            super().execute("UPDATE entities SET rowid = -rowid")
            for _name, statement in triggers:
                super().execute(statement)
            self.commit()
        return done


def deleted_long_ago(kg, *entities: dict) -> None:
    """Deleted the way versions before 5.6 did: the words stay in the file's unused space."""
    with sqlite3.connect(kg.DB_PATH) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA secure_delete=OFF")
        conn.executemany("DELETE FROM entities WHERE id = ?", [(entity["id"],) for entity in entities])
    conn.close()


def many(kg, count=60) -> list[dict]:
    return [_memory(kg, "fact", f"Zanzibarquux {n}", f"A zanzibarquux secret {n}. " + "And more. " * 40, 1)
            for n in range(count)]


@pytest.mark.parametrize("renumbered", [False, True])
def test_words_deleted_by_an_earlier_version_leave_memory_db_at_the_sweep(store, monkeypatch, renumbered):
    kg, *_ = store
    first, gone = _memory(kg, "fact", "Dog", "The dog is called Miso.", 1), many(kg)
    last = _memory(kg, "fact", "Cat", "The cat is called Tosca.", 2)
    deleted_long_ago(kg, *gone)
    assert memory_traces.clean_up() and "memory.db" in files_with_the_word()  # In no table, yet in the file.
    if renumbered:
        connect = sqlite3.connect
        monkeypatch.setattr(kg.sqlite3, "connect", lambda *args, **options: connect(
            *args, **{"factory": Renumbering, **options}))

    kept_copies.sweep()

    assert files_with_the_word() == set()
    for memory, word in ((first, "Miso"), (last, "Tosca")):
        assert [hit["id"] for hit in kg.fts_search_entities(word)] == [memory["id"]]
    assert kg._lexical_projection_current()
    kg.update_entity(last["id"], "The cat is called Aida.")  # The index follows the memory's rowid.
    assert kg.fts_search_entities("Tosca") == [] and len(kg.fts_search_entities("Aida")) == 1
    assert kg.delete_entity(first["id"]) and kg.fts_search_entities("Miso") == []


@pytest.mark.parametrize("held_up", ["read", "disk"])
def test_compacting_waits_for_the_next_sweep_and_then_happens_once(store, monkeypatch, held_up):
    kg, *_ = store
    deleted_long_ago(kg, *many(kg))
    with monkeypatch.context() as now:
        if held_up == "disk":
            now.setattr(kg.shutil, "disk_usage", lambda _path: SimpleNamespace(free=0))
            kept_copies.sweep()
            assert "memory.db" in files_with_the_word()
        else:
            connect = sqlite3.connect
            now.setattr(kg.sqlite3, "connect", lambda *args, **options: connect(*args, **{**options, "timeout": 0}))
            now.setattr(kg, "_LOG_WAIT", 0)
            reader = connect(kg.DB_PATH)
            reader.execute("BEGIN")
            reader.execute("SELECT COUNT(*) FROM entities").fetchone()
            kept_copies.sweep()
            assert "memory.db" in files_with_the_word()
            reader.close()

    kept_copies.sweep()
    assert files_with_the_word() == set()

    monkeypatch.setattr(kg.shutil, "disk_usage", lambda _path: pytest.fail("compacted again"))
    assert kg.compact_once()


@contextmanager
def exporting():
    """A real export of the memories, still reading them until the block ends."""
    reading, finish, made = threading.Event(), threading.Event(), []

    def validate() -> None:  # Asked first before it opens memory.db, then after each batch it reads.
        validate.asked += 1
        if validate.asked == 2:
            reading.set()
            assert finish.wait(60)

    validate.asked = 0
    export = threading.Thread(target=lambda: made.append(memory_export.build_memory_export(validate=validate)))
    export.start()
    try:
        assert reading.wait(10)
        yield
    finally:
        finish.set()
        export.join()
    assert made


def saved_meanwhile(kg, work, monkeypatch) -> None:
    """Do *work* and save a memory in every pause its clean-up makes, which is when anyone can write.

    The clean-up's clock moves only in those pauses, so how long a machine takes for a save changes nothing. (Saves
    one after the other for as long as the work took left a slow one's delete no moment to write in: nightly
    51907168629.)"""
    clock, saved = [0.0], []

    def save() -> None:
        subject = f"Thing {len(saved)}"
        assert kg.save_entity("fact", subject, f"{subject} was seen.")
        saved.append(subject)

    def pause(seconds: float) -> None:
        someone.submit(save).result(60)
        clock[0] += seconds

    with ThreadPoolExecutor(1) as someone, monkeypatch.context() as patch:
        patch.setattr(sqlite_cleanup, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=pause))
        work()
    assert saved, "the clean-up never let anyone write"
    subjects = {entity["subject"] for entity in kg.list_entities(limit=1000)}
    assert subjects >= set(saved)


def at_once(*work) -> None:
    with ThreadPoolExecutor(len(work)) as threads:
        for done in [threads.submit(one) for one in work]:
            done.result()


def test_no_clean_up_waits_for_a_reader_with_the_lock_a_save_needs(store, monkeypatch):
    """Counted, not timed: whatever a computer's speed, a save that gives up at once gets in at every pause."""
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is called zanzibarquux.", 1)
    connect, tries, saved = kg._get_conn, [], []

    def traced() -> sqlite3.Connection:
        conn = connect()
        waits = [5000]  # As sqlite3.connect sets it.

        def ran(statement: str) -> None:
            if timeout := re.match(r"PRAGMA busy_timeout\s*=\s*(\d+)", statement):
                waits.append(int(timeout[1]))
            elif "wal_checkpoint" in statement:
                tries.append(waits[-1])

        conn.set_trace_callback(ran)
        return conn

    def pause(_seconds: float) -> None:
        with closing(sqlite3.connect(kg.DB_PATH, timeout=0)) as writer, writer:
            writer.execute("UPDATE entities SET updated_at = updated_at")
        saved.append(True)

    monkeypatch.setattr(kg, "_get_conn", traced)
    monkeypatch.setattr(kg, "_LOG_WAIT", 0.05)
    monkeypatch.setattr(sqlite_cleanup.time, "sleep", pause)
    with closing(sqlite3.connect(kg.DB_PATH, isolation_level=None)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM entities").fetchone()
        kg.delete_entity(boat["id"])
        assert saved and files_with_the_word()
        after_delete = len(saved)
        kept_copies.sweep()
        assert len(saved) > after_delete
    assert set(tries) == {0}  # None of them waited.


@pytest.mark.slow
@pytest.mark.parametrize("which", ["the delete itself", "the sweep", "both at once"])
def test_a_memory_is_saved_while_a_clean_up_waits_for_a_long_export(store, monkeypatch, which):
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is called zanzibarquux.", 1)
    clean_up = partial(kg.delete_entity, boat["id"])
    with exporting():
        if which == "the sweep":
            clean_up()
            clean_up = kept_copies.sweep
        elif which == "both at once":
            clean_up = partial(at_once, clean_up, kept_copies.sweep)
        saved_meanwhile(kg, clean_up, monkeypatch)  # The export still reads.
        assert kg.get_entity(boat["id"]) is None
        assert files_with_the_word()  # In the write-ahead log, for as long as the export reads.

    kept_copies.sweep()
    assert files_with_the_word() == set()


@pytest.mark.slow
def test_a_reader_there_at_every_sweep_only_keeps_the_words_in_the_files_until_it_is_done(
        store, monkeypatch, caplog):
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is called zanzibarquux.", 1)
    kg.delete_entity(boat["id"])
    assert files_with_the_word() == set()
    car = learned(kg, "fact", "Car", "The car is called zanzibarquux.", 1)
    with exporting():
        kg.delete_entity(car["id"])
        for _sweep in range(3):
            caplog.clear()
            saved_meanwhile(kg, kept_copies.sweep, monkeypatch)
            assert files_with_the_word()
            assert "until the next sweep" in caplog.text  # It says so each time, and names no memory.
            assert "zanzibarquux" not in caplog.text

    kept_copies.sweep()
    assert files_with_the_word() == set()


def test_a_review_that_can_be_undone_holds_its_memories_text(store, clock):
    kg, *_ = store
    boat = learned(kg, "fact", "Boat", "The boat is called zanzibarquux.", 1)
    dreamt(enriched(boat))
    first_days_over()
    receipt = data() / "memory_review" / ("b" * 32) / "receipt.json"
    receipt.parent.mkdir(parents=True)
    with memory_traces.together():
        kg.delete_entity(boat["id"])
        receipt.write_text(json.dumps({"status": "applied", "applied_ts": clock[0], "changes": [
            {"kind": "restore", "entities": [boat], "relations": []}]}), encoding="utf-8")

    kept_copies.sweep()
    assert rows(memory_traces.DREAMS)[0]["enrichments"][0]["subject"] == "Boat"
    clock[0] += 30 * DAY + 1
    kept_copies.sweep()  # Nobody opened Review memory: the receipt goes on its day all the same.
    assert not receipt.exists() and memory_traces.DREAMS not in files_with_the_word()


def the_log() -> str:
    return (data() / "logs" / "row-bot.log").read_text(encoding="utf-8")


def test_learning_logs_which_memory_and_never_its_words(store, monkeypatch):
    """Saved, made richer, contradicted, linked, turned down and failing, from a chat and from a document."""
    kg, *_ = store
    from row_bot import memory_extraction
    from row_bot.tools import memory_tool

    said = {"subject": "Zanzibarquux marina", "category": "place", "content": "Zanzibarquux marina is by the lake."}
    boat = {"subject": "Zanzibarquux boat", "category": "fact", "content": "A zanzibarquux boat."}
    links = [{"source_subject": said["subject"], "target_subject": boat["subject"], "confidence": sure,
              "relation_type": kind} for kind, sure in (("zanzibarquux_of", 0.9), ("related_to", 0.9), ("near", 0.2))]
    more = {**said, "content": "The zanzibarquux marina has forty berths, a crane and a small cafe that opens in May."}
    longer = {**more, "content": more["content"] + " Its zanzibarquux harbour master is called Ida."}

    def broken(*_args, **_options):
        raise RuntimeError("zanzibarquux could not be compared")

    for source in ("extraction", "document:boats.pdf"):
        learn = partial(memory_extraction._dedup_and_save, source=source, invoke=lambda _prompt: json.dumps(
            {"decisions": [{"fact": 1, "action": "add"}]}))
        monkeypatch.setattr(memory_tool, "_check_contradiction", lambda *_args, **_options: None)
        assert learn([said, boat, *links])
        learn([more])
        monkeypatch.setattr(memory_tool, "_check_contradiction", lambda *_args, **_options: "zanzibarquux, or not?")
        learn([longer])
        monkeypatch.setattr(memory_tool, "_check_contradiction", broken)
        learn([longer])
    with monkeypatch.context() as failing:
        failing.setattr(kg, "save_entity", broken)
        learn([{**said, "subject": "Zanzibarquux pier"}])

    log = the_log()
    assert "zanzibarquux" not in log.lower()
    saved = {row["id"] for row in kg.list_entities(limit=20) if row["subject"] == said["subject"]}
    assert any(f"Auto-saved memory: [place] {one}" in log for one in saved)
    assert any(f"Extraction contradicts {one}" in log for one in saved)
    assert "Auto-linked" in log and "RuntimeError" in log


def test_the_vault_logs_which_memory_and_never_its_article(store):
    """An article is named after its memory, and so is every file error about it."""
    kg, *_ = store
    from row_bot import wiki_vault

    marina = learned(kg, "place", "Zanzibarquux marina", "Zanzibarquux marina by the lake, with forty berths.", 1)
    wiki_vault.rebuild_vault()
    [article] = [path for path in (data() / "vault").rglob("*.md") if "Zanzibarquux marina" in path.stem]
    article.write_text(article.read_text(encoding="utf-8").replace("forty", "fifty"), encoding="utf-8")
    wiki_vault.export_entity(kg.get_entity(marina["id"]))
    assert wiki_vault.import_from_vault(marina["id"], article)
    assert "fifty" in kg.get_entity(marina["id"])["description"]

    log = the_log()
    assert "zanzibarquux" not in log.lower() and marina["id"] in log
    assert not [row for row in rows(memory_traces.CHANGES) if NEEDLE.decode() in json.dumps(row).lower()]


def test_an_error_is_logged_by_its_kind_and_place(store):
    logger, word = memory_logger("row_bot.memory_test_log"), "zanzibarquux"
    assert memory_logger("row_bot.memory_test_log") is logger and len(logger.filters) == 1
    try:
        try:
            raise PermissionError(13, "Permission denied", f"vault/{word} marina.md")
        except PermissionError as error:
            logger.debug("An article stays: %s", error)
            raise RuntimeError(word) from error
    except RuntimeError:
        logger.warning("The vault could not be written", exc_info=True)

    first, second = (json.loads(line) for line in the_log().splitlines()[-2:])
    assert first["msg"] == "An article stays: PermissionError 13"
    assert "RuntimeError" in second["exc"] and "PermissionError 13" in second["exc"]
    assert "test_an_error_is_logged_by_its_kind_and_place" in second["exc"]  # Where it failed is still there.
    assert word not in first["msg"] + second["msg"] + second["exc"]


def test_a_run_keeps_what_went_wrong_and_never_the_words_it_was_working_on(store, monkeypatch):
    kg, _evolution, dream, _model = store
    marina = learned(kg, "place", "Zanzibarquux marina", "Zanzibarquux marina by the lake.", 1)
    _memory(kg, "person", "Bob", "Bob, a neighbour.", 2)

    def broken(*_args, **_options):
        raise RuntimeError("zanzibarquux marina")

    monkeypatch.setattr(dream, "_prepare_enrichment_inputs", lambda entities, _least: (entities, {}))
    said = dream._Conversations()
    said.mentions = {marina["id"]: ["one", "two"]}
    monkeypatch.setattr(dream, "_read_conversations", lambda *_args: said)
    monkeypatch.setattr(dream, "_enrich_entity", broken)
    errors = dream.run_dream_cycle()["errors"]

    [enrich] = [error for error in errors if error.startswith("Enrich error")]
    assert re.fullmatch(r"Enrich error: RuntimeError at dream_cycle\.py:\d+", enrich)
    kept = (data() / memory_traces.DREAMS).read_bytes()
    assert NEEDLE not in kept.lower() and enrich.encode() in kept
    assert memory_traces.clean_up() and (data() / memory_traces.DREAMS).read_bytes() == kept


def test_errors_an_earlier_version_kept_lose_their_message(store):
    dreamt()
    [run] = rows(memory_traces.DREAMS)
    run["errors"] = ["Compare error: zanzibarquux marina", "Enrich error: [Errno 13] in use:\n'Zanzibarquux.md'",
                     "Insights LLM call failed: no reply about zanzibarquux", "Infer error: Zanzibarquux",
                     "Decay error: OperationalError SQLITE_BUSY at knowledge_graph.py:12",
                     "Saved knowledge has pending projection repair"]
    (data() / memory_traces.DREAMS).write_text(json.dumps([run]), encoding="utf-8")

    kept_copies.sweep()

    assert rows(memory_traces.DREAMS)[0]["errors"] == [
        "Compare error", "Enrich error", "Insights LLM call failed", "Infer error",
        "Decay error: OperationalError SQLITE_BUSY at knowledge_graph.py:12",
        "Saved knowledge has pending projection repair"]


def test_merging_duplicates_cleans_up_once(store, monkeypatch):
    kg, *_ = store
    boats = [_memory(kg, "fact", "Boat", f"The boat is called zanzibarquux{'.' * n}", n + 1) for n in range(4)]
    old_table(kg, *((boat["id"], "zanzibarquux") for boat in boats))
    monkeypatch.setattr(kg, "semantic_search", lambda *_args, **_options: boats)
    cleaned = []
    tidy = kg.drop_deleted_text
    monkeypatch.setattr(kg, "drop_deleted_text", lambda there: cleaned.append(len(there)) or tidy(there))

    assert kg.consolidate_duplicates() == 3

    [left] = kg.list_entities(limit=10)
    assert cleaned == [1] and old_ids(kg) == {left["id"]}
