"""Every change to a memory reaches search by itself, and what still waits never stops the search.

A memory added or edited in Knowledge only queued its search work: nothing did it, and nothing knew it waited, so
Row-Bot's own memory search failed until someone pressed Rebuild (5.6's real-user test on Windows, U144).
"""
# ruff: noqa: F811 -- the shared projection fixture.
from __future__ import annotations

import errno
import itertools
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from uuid import uuid4

import pytest

from tests.subsystem.knowledge_graph.test_knowledge_projection_recovery import projection_stack  # noqa: F401

pytestmark = pytest.mark.subsystem

TOPICS = ("tea", "car", "music")


class TopicEmbedding:
    """A small made-up search model: a text is near another about the same things."""

    def __init__(self):
        self.batches, self.queries, self.failure = [], [], None

    def _vector(self, text):
        words = text.lower().replace("brew", "tea").replace("drive", "car").replace("song", "music")
        return [float(topic in words) for topic in TOPICS] + [0.1]

    def embed_documents(self, texts):
        self.batches.append(list(texts))
        if self.failure:
            raise self.failure
        return [self._vector(text) for text in texts]

    def embed_query(self, text):
        self.queries.append(text)
        if self.failure:
            raise self.failure
        return self._vector(text)


@pytest.fixture
def memories(projection_stack, tmp_path, monkeypatch, reload_for_data_dir):
    """Three memories in search, a made-up search model, and saving as the app does it."""
    from row_bot import memory_index_retry, tasks

    kg, _embedding, fingerprint, config = projection_stack
    monkeypatch.setattr(tasks, "_DB_PATH", str(tmp_path / "tasks.db"))
    monkeypatch.setattr(tasks, "_SCHEMA_READY_PATH", None)
    reload_for_data_dir(None, "row_bot.memory_evolution")
    fingerprint["dimension"] = 4
    embedding = TopicEmbedding()
    monkeypatch.setattr(kg, "_get_embedding_model", lambda **_kw: embedding)
    monkeypatch.setattr(kg, "_skip_reindex", False)
    kept = [kg.save_entity("fact", subject, text, source="live") for subject, text in (
        ("Oolong", "The user has oolong tea at four."),
        ("Hatchback", "The user has a small blue car."),
        ("Vinyl", "The user collects music on vinyl."))]
    assert kg.memory_vector_status()["ready"]
    embedding.batches.clear()
    memory_index_retry._wake.clear()
    memory_index_retry._stop.clear()
    yield kg, embedding, kept, fingerprint, config
    memory_index_retry.stop()


def until(done, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if done():
            return True
        time.sleep(0.01)
    return False


def running(backoff=(0.01, 60.0), model_here=lambda: True):
    from row_bot import memory_index_retry

    retrier = memory_index_retry.Retrier(model_here=model_here, backoff=backoff)
    assert memory_index_retry.start(retrier=retrier, clock=time.monotonic)
    return retrier


def in_search(kg):
    return not kg.waiting_for_search() and kg.memory_vector_status()["ready"]


def by_hand(kind, entity=None, **changes):
    """One change as Knowledge sends it."""
    from row_bot.application import knowledge_commands as api

    payload = {"entity_id": entity["id"] if entity else None, "revision": api._digest(entity) if entity else ""}
    if kind in {"knowledge.create", "knowledge.edit"}:
        fields = {name: (entity or {}).get(name, "") for name in ("entity_type", "subject", "description", "aliases", "tags")}
        payload["fields"] = {**fields, **changes}
    review = api.read_knowledge_review(kind, payload, validate=lambda: None)
    payload.update(revision=review["revision"], review_id="test-review")
    command = {"command_id": str(uuid4()), "type": kind, "payload": payload}
    return api.execute_knowledge_command(
        command, key=command["command_id"], owner_id="test-owner", authority_id="test-session",
        validate=lambda: None, validate_action=lambda _kind: None, validate_review=lambda _command, _review: None)


def status(kg, model={"state": "ready"}):  # noqa: B006 - read only
    from row_bot.application.settings_snapshot import memory_index_status

    return memory_index_status(Path(kg.DB_PATH), model=model)


def add_by_hand(kg, subject="Brewing", text="The user brews it for three minutes."):
    by_hand("knowledge.create", entity_type="fact", subject=subject, description=text)
    return next(entity for entity in kg.list_entities(limit=100) if entity["subject"] == subject)


def archived(entity):
    return {**json.loads(entity["properties"] or "{}"), "status": "archived"}


CHANGES = {
    "add by hand": lambda kg, _kept: add_by_hand(kg),
    "edit by hand": lambda _kg, kept: by_hand("knowledge.edit", kept[0], description="The user prefers a song now."),
    "archive by hand": lambda _kg, kept: by_hand("knowledge.archive", kept[0]),
}
# The other ways a memory changes, each inside a batch that leaves its search work to be done later.
BATCHED = {
    "import": lambda kg, _kept: [kg.save_entity("fact", f"Imported {n}", "A song.", source="import") for n in range(3)],
    "document": lambda kg, _kept: kg.save_entity("fact", "From a paper", "Tea grows.", source="document:paper.pdf"),
    "replace": lambda kg, kept: kg.update_entity_properties_pair(
        (kept[0], {"status": "superseded", "superseded_by": kept[1]["id"]}), (kept[1], {"supersedes": [kept[0]["id"]]})),
    "review": lambda kg, kept: kg.update_entity(kept[0]["id"], "The user drives.", subject="Driving"),
    "undo": lambda kg, kept: (kg.update_entity(kept[0]["id"], "Wrong."), kg.restore_entities([kept[0]])),
    "put back": lambda kg, kept: (kg.delete_entity(kept[0]["id"]), kg.restore_entities([kept[0]])),
    "archive": lambda kg, kept: kg.update_entity(kept[0]["id"], kept[0]["description"], properties=archived(kept[0])),
    "merge": lambda kg, kept: (kg.update_entity(kept[0]["id"], "Tea and a car."), kg.delete_entity(kept[1]["id"])),
    "delete": lambda kg, kept: kg.delete_entity(kept[0]["id"]),
}


@pytest.mark.parametrize("change", CHANGES)
def test_a_change_by_hand_reaches_search_by_itself(memories, change):
    kg, _embedding, kept, _fingerprint, _config = memories
    running()
    CHANGES[change](kg, kept)
    assert until(lambda: in_search(kg)), status(kg)
    assert status(kg)["state"] == "not_checked"


@pytest.mark.parametrize("change", BATCHED)
def test_every_other_change_reaches_search_by_itself(memories, change):
    kg, _embedding, kept, _fingerprint, _config = memories
    running()
    with kg.projection_batch(drain_on_exit=False):
        BATCHED[change](kg, kept)
    assert until(lambda: in_search(kg)), status(kg)


def test_a_change_that_stopped_halfway_still_reaches_search(memories):
    kg, _embedding, _kept, _fingerprint, _config = memories
    running()
    with pytest.raises(ValueError), kg.projection_batch(drain_on_exit=False):
        kg.save_entity("fact", "Saved before it stopped", "Tea.", source="import")
        raise ValueError("the import stopped")
    assert until(lambda: in_search(kg))


def test_the_first_try_is_seconds_away_and_what_an_earlier_run_left_a_minute(memories, monkeypatch):
    from row_bot import memory_index_retry

    kg, _embedding, _kept, _fingerprint, _config = memories
    add_by_hand(kg)
    assert memory_index_retry._wake.is_set()
    assert memory_index_retry.Retrier().first_delay() == 5.0

    given = []
    monkeypatch.setattr(memory_index_retry, "_loop", lambda retrier, _clock: given.append(retrier.first_delay()))
    memory_index_retry.start(clock=time.monotonic)
    assert until(lambda: given) and given == [60.0]


def test_many_that_wait_are_added_in_small_portions_and_searched_as_they_come(memories, monkeypatch):
    kg, embedding, _kept, _fingerprint, _config = memories
    with kg.projection_batch(drain_on_exit=False):
        for number in range(40):
            kg.save_entity("fact", f"Song {number}", f"Song number {number}.", source="import")
    seen = []
    embed = embedding.embed_documents

    def watched(texts):
        seen.append(len(kg.semantic_search("Which music?", top_k=50, threshold=0.5, for_auto_recall=True)))
        return embed(texts)

    monkeypatch.setattr(embedding, "embed_documents", watched)
    kg.add_waiting_to_search()
    sizes = [len(batch) for batch in embedding.batches]
    assert sum(sizes) == 40 and max(sizes) <= 16
    assert seen[0] == 1 and seen[-1] > 16  # A search in between finds what is there already.
    assert in_search(kg)


def test_one_waiting_memory_never_stops_the_search(memories):
    from row_bot.tools import memory_tool

    kg, embedding, _kept, _fingerprint, _config = memories
    add_by_hand(kg, "Kombucha", "The user brews it in the cellar.")

    # The others are found by meaning, the waiting one by its words, and the model is told.
    found = memory_tool._search_memory("What does the user drive?")
    assert "Hatchback" in found and "Error" not in found
    assert "1 new or changed memory isn't in the search by meaning yet" in found
    assert "Kombucha" in memory_tool._search_memory("kombucha cellar")
    assert not any("Kombucha" in text for batch in embedding.batches for text in batch)  # Searching adds nothing.

    # A category without it says nothing about it.
    assert "by meaning yet" not in memory_tool._search_memory("tea", "person")

    kg.add_waiting_to_search()
    assert "by meaning yet" not in memory_tool._search_memory("What does the user drive?")


def test_an_edited_memory_is_never_found_by_what_it_said_before(memories):
    kg, _embedding, kept, _fingerprint, _config = memories
    by_hand("knowledge.edit", kept[0], subject="Quiet hour", description="The user naps at four.")
    how: dict = {}
    found = kg.retrieve_memory_candidates("Which music does the user like?", diagnostics=how, hops=0)
    assert "Vinyl" in [memory["subject"] for memory in found if memory["semantic_score"]]
    assert how["semantic_status"] == "used" and how["semantic_waiting"] == 1
    assert "Quiet hour" not in [memory["subject"]
                                for memory in kg.semantic_search("tea", threshold=0.5, for_auto_recall=True)]


def test_a_waiting_memory_with_a_one_word_name_is_still_recalled(memories):
    """Such a name is left to the search by meaning, which can't know this memory yet."""
    from row_bot import memory_policy

    kg, _embedding, _kept, _fingerprint, _config = memories
    add_by_hand(kg, "Zephyr", "Zephyr is the user's boat.")
    decision = memory_policy.build_auto_recall("What do you remember about my Zephyr?", [], thread_id="chat",
                                               generation_id="reply", runtime_surface="chat")
    assert "Zephyr" in [memory["subject"] for memory in decision.selected]
    assert memory_policy.consume_recall_fallback_notices("reply") == []  # Nothing for the person to do.


def test_a_stop_in_the_middle_is_no_failure_and_the_rest_still_waits(memories):
    kg, embedding, _kept, _fingerprint, _config = memories
    add_by_hand(kg)
    stopped = lambda: bool(embedding.batches)  # noqa: E731 - Row-Bot closes while the model works
    with pytest.raises(kg.KnowledgeProjectionIncomplete):
        kg.add_waiting_to_search(cancelled=stopped)
    embedding.batches.clear()
    assert not kg.repair_projections(cancelled=stopped)["complete"]
    assert kg._projection_state()["vector_error"] is None
    assert status(kg)["state"] == "pending" and kg.deferred_search_work()


def test_a_look_that_fails_does_not_end_the_retry(memories):
    from row_bot import memory_index_retry

    kg, _embedding, _kept, _fingerprint, _config = memories
    looks = []

    def pending():
        looks.append(1)
        if len(looks) == 1:
            raise OSError("the database is locked")
        return kg.deferred_search_work()

    retrier = memory_index_retry.Retrier(pending=pending, model_here=lambda: True, backoff=(0.01, 60.0))
    memory_index_retry.start(retrier=retrier, clock=time.monotonic)
    assert until(lambda: looks)
    add_by_hand(kg)
    memory_index_retry.wake(now=True)
    assert until(lambda: in_search(kg))


def test_updating_is_said_only_while_it_runs(memories, monkeypatch):
    from row_bot.application.settings_snapshot import DEFERRED_INDEX

    kg, embedding, _kept, _fingerprint, _config = memories
    add_by_hand(kg)
    assert status(kg) == {"state": "pending", "detail": DEFERRED_INDEX}
    during = []
    embed = embedding.embed_documents
    monkeypatch.setattr(embedding, "embed_documents", lambda texts: (during.append(status(kg)["state"]), embed(texts))[1])
    kg.add_waiting_to_search()
    assert during == ["updating"]
    assert status(kg)["state"] == "not_checked"


def test_a_search_model_that_keeps_failing_is_tried_less_often_and_settings_says_why(memories):
    from row_bot import memory_index_retry

    kg, embedding, _kept, _fingerprint, _config = memories
    add_by_hand(kg)
    embedding.failure = TimeoutError("busy")
    retrier = memory_index_retry.Retrier(model_here=lambda: True)
    assert [retrier.step() for _ in range(7)] == [60.0, 120.0, 240.0, 480.0, 900.0, 900.0, 900.0]
    assert len(embedding.batches) == 7  # One try each time, not a loop.
    assert status(kg) == {"state": "pending", "detail": (
        "New memories are waiting to be added to search: the search model took too long. Row-Bot tries again by itself.")}
    embedding.failure = None
    assert retrier.step() is None and in_search(kg)
    assert retrier.tries == 0


def test_a_memory_edited_again_and_again_meanwhile_ends_the_try_and_is_no_failure(memories, monkeypatch):
    kg, embedding, _kept, _fingerprint, _config = memories
    added = add_by_hand(kg)
    embed = embedding.embed_documents

    def overtaken(texts):
        kg.touch_recalled([added["id"]])
        with kg.projection_batch(drain_on_exit=False):
            kg.update_entity(added["id"], f"Tea, edition {len(embedding.batches)}.")
        return embed(texts)

    with monkeypatch.context() as patched:
        patched.setattr(embedding, "embed_documents", overtaken)
        with pytest.raises(kg.KnowledgeProjectionIncomplete):
            kg.add_waiting_to_search()
        assert len(embedding.batches) == 3
        assert not kg.repair_projections()["complete"]
    assert status(kg)["state"] == "pending"
    kg.add_waiting_to_search()
    assert in_search(kg)


def test_a_memory_put_back_while_a_try_runs_is_in_search_seconds_later(memories, monkeypatch):
    """A delete saves its work, then takes the memory out of search: a try can run in between."""
    from row_bot import memory_index_retry

    kg, _embedding, kept, _fingerprint, _config = memories
    worked, restored = threading.Event(), threading.Event()
    remove = kg._remove_from_index

    def held():
        fine = memory_index_retry._repair()
        worked.set()
        assert restored.wait(20)
        return fine

    def removed_after_a_try(*args, **kwargs):
        memory_index_retry.wake()
        assert worked.wait(20)
        remove(*args, **kwargs)

    monkeypatch.setattr(kg, "_remove_from_index", removed_after_a_try)
    retrier = memory_index_retry.Retrier(model_here=lambda: True, repair=held, backoff=(0.01, 60.0))
    memory_index_retry.start(retrier=retrier, clock=time.monotonic)
    with kg.projection_batch(drain_on_exit=False):
        BATCHED["put back"](kg, kept)
    restored.set()
    assert until(lambda: in_search(kg)), status(kg)


def edit(kg, entity, text):
    with kg.projection_batch(drain_on_exit=False):
        kg.update_entity(entity["id"], text)


def after_the_work(kg, _embedding, monkeypatch, change):
    repair = kg.repair_projections
    monkeypatch.setattr(kg, "repair_projections", lambda **kw: (repair(**kw), change())[0])


def before_and_during_the_last_look(kg, embedding, monkeypatch, change):
    repair, embed = kg.repair_projections, embedding.embed_documents

    def overtaken(**kwargs):
        change()
        with monkeypatch.context() as patched:
            patched.setattr(embedding, "embed_documents", lambda texts: (change(), embed(texts))[1])
            return repair(**kwargs)

    monkeypatch.setattr(kg, "repair_projections", overtaken)


def each_time_it_adds(_kg, embedding, monkeypatch, change):
    embed = embedding.embed_documents
    monkeypatch.setattr(embedding, "embed_documents", lambda texts: (change(), embed(texts))[1])


@pytest.mark.parametrize("when", [after_the_work, before_and_during_the_last_look, each_time_it_adds])
def test_changes_that_keep_coming_during_a_try_are_no_failure_and_wait_seconds(memories, monkeypatch, when):
    from row_bot import memory_index_retry

    kg, embedding, kept, _fingerprint, _config = memories
    edit(kg, kept[0], "Tea, to begin with.")
    editions = itertools.count()
    retrier = memory_index_retry.Retrier(model_here=lambda: True)
    retrier.tries = 3  # The search model was away before.
    with monkeypatch.context() as patched:
        when(kg, embedding, patched, lambda: edit(kg, kept[0], f"Tea, edition {next(editions)}."))
        assert [retrier.step() for _ in range(4)] == [5.0] * 4  # Never at once: no loop without a pause.
    assert len(embedding.batches) <= 12
    assert status(kg)["state"] == "pending"
    assert retrier.step() is None and in_search(kg)


def test_a_change_during_a_try_that_failed_leaves_the_growing_pauses(memories, monkeypatch):
    from row_bot import memory_index_retry

    kg, embedding, kept, _fingerprint, _config = memories
    edit(kg, kept[0], "Tea, to begin with.")
    retrier = memory_index_retry.Retrier(model_here=lambda: True)
    embed, repair, editions = embedding.embed_documents, kg.repair_projections, itertools.count()

    def change():
        edit(kg, kept[0], f"Tea, edition {next(editions)}.")

    embedding.failure = TimeoutError("busy")
    with monkeypatch.context() as patched:
        patched.setattr(embedding, "embed_documents", lambda texts: (change(), embed(texts))[1])
        assert [retrier.step() for _ in range(2)] == [60.0, 120.0]

    def fails_at_the_end(**kwargs):
        change()
        embedding.failure = OSError(errno.ENOSPC, "No space left on device")
        return repair(**kwargs)

    embedding.failure = None  # What waited is added; the model goes away while the newer change is.
    with monkeypatch.context() as patched:
        patched.setattr(kg, "repair_projections", fails_at_the_end)
        assert retrier.step() == 240.0
    assert "the disk is full" in status(kg)["detail"]


def test_work_that_stays_though_nothing_changed_is_tried_less_and_less_often(memories, monkeypatch):
    from row_bot import memory_index_retry

    kg, _embedding, kept, _fingerprint, _config = memories
    edit(kg, kept[0], "Tea.")
    monkeypatch.setattr(kg, "_publish_vector_projection", lambda **_kw: None)
    retrier = memory_index_retry.Retrier(model_here=lambda: True)
    assert [retrier.step() for _ in range(2)] == [60.0, 120.0]


def test_without_its_model_here_nothing_is_tried_and_settings_offers_the_download(memories):
    from row_bot import memory_index_retry
    from row_bot.application.settings_snapshot import MODEL_GONE

    kg, embedding, _kept, _fingerprint, _config = memories
    add_by_hand(kg)
    retrier = memory_index_retry.Retrier(model_here=lambda: False)
    assert [retrier.step() for _ in range(2)] == [60.0, 120.0]
    assert embedding.batches == []
    assert status(kg, {"state": "missing"}) == {"state": "missing", "detail": MODEL_GONE}


def test_the_first_memory_waits_and_a_missing_model_is_still_what_the_search_names(memories):
    from row_bot.embedding_providers import LocalEmbeddingUnavailable
    from row_bot.tools import memory_tool

    kg, embedding, _kept, _fingerprint, _config = memories
    kg.delete_all_entities()
    add_by_hand(kg, "Kombucha", "The user has it in the cellar.")
    found = memory_tool._search_memory("piano lessons")
    assert found.startswith("No memories found") and "by meaning yet" in found
    embedding.failure = LocalEmbeddingUnavailable("local_model_missing", "The search model isn't downloaded yet.")
    failed = memory_tool._search_memory("piano lessons")
    assert failed.startswith("Error:") and "The search model isn't downloaded yet." in failed and "Download" in failed


def test_after_choosing_another_search_model_only_a_rebuild_sends_the_memories(memories):
    """A cloud model gets the memories' text: the person's Rebuild starts that, never a change to one of them."""
    kg, embedding, _kept, fingerprint, config = memories
    config["provider"] = "cloud"
    fingerprint["model"] = "another-model"
    before = kg._projection_state()["generation"]
    add_by_hand(kg)
    assert not kg.deferred_search_work()
    kg.save_entity("fact", "Said in a chat", "Tea.", source="live")
    assert not kg.deferred_search_work()
    kg.add_waiting_to_search()
    assert embedding.batches == [] and kg._projection_state()["generation"] == before
    kg.rebuild_index()
    assert in_search(kg)


def test_memories_from_before_there_was_an_index_wait_for_rebuild_with_a_cloud_model(memories):
    kg, _embedding, _kept, _fingerprint, config = memories
    config["provider"] = "cloud"
    conn = kg._get_conn()
    conn.execute("UPDATE knowledge_projection_state SET generation=NULL,vector_error=NULL")
    conn.execute("""INSERT INTO knowledge_projection_work(entity_id,revision) SELECT id,0 FROM entities WHERE true
        ON CONFLICT(entity_id) DO UPDATE SET revision=0,semantic_pending=1""")  # As an update from before 5.0 leaves it.
    conn.commit()
    conn.close()
    assert not kg.deferred_search_work()
    assert status(kg, None) == {"state": "missing", "detail": "Rebuild to make it from your saved memories."}
    config["provider"] = "local"  # On this computer nothing is sent: it is made by itself.
    assert kg.deferred_search_work()
    assert status(kg)["state"] == "pending"
    kg.add_waiting_to_search()
    assert in_search(kg)


def test_an_index_whose_files_are_gone_is_made_again(memories):
    """A restored backup has the memories and no index files."""
    kg, embedding, _kept, _fingerprint, config = memories
    generation = kg._VECTOR_DIR / "generations" / kg._projection_state()["generation"]
    generation.rename(generation.with_name("elsewhere"))
    config["provider"] = "cloud"
    assert not kg.deferred_search_work()  # Nothing changed, so nothing is sent.
    config["provider"] = "local"
    assert kg.deferred_search_work()
    kg.add_waiting_to_search()
    assert in_search(kg) and sum(map(len, embedding.batches)) == 3


_RUN = textwrap.dedent('''
    import sys, time
    from row_bot import embedding_config, embedding_providers, knowledge_graph as kg, memory_index_retry

    class Model:
        def embed_documents(self, texts): return [[float(len(text)), 1.0, 2.0] for text in texts]
        def embed_query(self, text): return [float(len(text)), 1.0, 2.0]

    embedding_config.get_embedding_config = lambda: {"batch_size": 32}
    embedding_config.active_embedding_metadata = lambda *_a, **_kw: {
        "version": 1, "provider": "fake", "model": "m", "dimension": 3, "normalize": True}
    kg._get_embedding_model = lambda **_kw: Model()
    kg._get_conn().close()
    if sys.argv[1] == "save":
        kg.save_entity("fact", "Before", "In search.")
        with kg.projection_batch(drain_on_exit=False):  # As Knowledge saves.
            kg.save_entity("fact", "By hand", "Closed right after.")
        print(len(kg.waiting_for_search()))
    else:
        print(len(kg.waiting_for_search()), end=" ")
        memory_index_retry.start(retrier=memory_index_retry.Retrier(model_here=lambda: True, backoff=(0.01, 60.0)),
                                 clock=time.monotonic)
        end = time.monotonic() + 60
        while kg.waiting_for_search() and time.monotonic() < end:
            time.sleep(0.02)
        memory_index_retry.stop()
        print(len(kg.waiting_for_search()), kg.memory_vector_status()["ready"])
''')


@pytest.mark.slow
def test_what_waited_when_row_bot_closed_is_added_by_the_next_start(tmp_path):
    source = str(Path(__file__).resolve().parents[3] / "src")
    environment = {**os.environ, "ROW_BOT_DATA_DIR": str(tmp_path / "data"), "PYTHONPATH": source,
                   "ROW_BOT_WORKSPACE": str(tmp_path / "workspace")}

    def run(what):
        done = subprocess.run([sys.executable, "-c", _RUN, what], env=environment, cwd=tmp_path, capture_output=True,
                              text=True, timeout=180, stdin=subprocess.DEVNULL)
        assert done.returncode == 0, done.stderr[-2000:]
        return done.stdout.split()

    assert run("save") == ["1"]
    assert run("start") == ["1", "0", "True"]
