"""A memory the search model couldn't take yet waits, says so, and is added to search by itself.

"Building it failed. Rebuild to try again." was shown for any search update that didn't happen, even a save that
only waited for a busy search model. Now a save or removal that waits reads as pending and is retried by itself;
only a rebuild or repair that failed says so, with why; without the search model's files the index says to
download it again.
"""
from __future__ import annotations

import errno
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from tests.subsystem.knowledge_graph.test_knowledge_projection_recovery import (  # noqa: F401
    CountingEmbedding,
    add,
    projection_stack,
)

pytestmark = pytest.mark.subsystem


@pytest.fixture(autouse=True)
def quiet_retry():
    """Saves that wait wake the retry; the app starts its loop, a test never leaves one running."""
    from row_bot import memory_index_retry

    memory_index_retry._stop.clear()
    yield
    memory_index_retry.stop()
    memory_index_retry._wake.clear()
    memory_index_retry._now.clear()


def status(kg, model=None):
    from row_bot.application.settings_snapshot import memory_index_status

    return memory_index_status(Path(kg.DB_PATH), model=model)


def recorded(kg):
    with sqlite3.connect(kg.DB_PATH) as conn:
        return conn.execute("SELECT vector_error FROM knowledge_projection_state WHERE singleton=1").fetchone()[0]


def test_a_save_the_search_model_could_not_take_waits_and_is_added_to_search_by_itself(projection_stack,
                                                                                       monkeypatch):
    from row_bot import memory_index_retry

    kg, embedding, _fingerprint, _config = projection_stack
    add(kg, "Built before")
    kg.rebuild_index()
    monkeypatch.setattr(kg, "_skip_reindex", False)
    embedding.failure = TimeoutError("the search model is busy")
    entity = add(kg, "Saved while it was busy")

    # Saved, and it waits: not "failed", and nothing for the person to press.
    assert kg.get_entity(entity["id"])["subject"] == "Saved while it was busy"
    assert recorded(kg) == "upsert_incomplete:timed_out"
    assert status(kg, {"state": "ready"}) == {"state": "pending", "detail": (
        "New memories are waiting to be added to search: the search model took too long. Row-Bot tries again by itself.")}
    assert kg.deferred_search_work()
    assert memory_index_retry._wake.is_set()  # the retry was told

    retrier = memory_index_retry.Retrier(model_here=lambda: True)
    # Still busy: a background repair leaves it waiting (not failed), and the next try is later.
    assert retrier.step() == memory_index_retry.BACKOFF_SECONDS[1]
    assert status(kg, {"state": "ready"})["state"] == "pending"

    embedding.failure = None
    assert retrier.step() is None
    assert not kg.deferred_search_work()
    assert recorded(kg) is None
    assert kg.memory_vector_status()["ready"]
    assert status(kg, {"state": "ready"})["state"] == "not_checked"


def test_a_rebuild_that_failed_says_why(projection_stack):
    kg, embedding, _fingerprint, _config = projection_stack
    add(kg)
    embedding.failure = OSError(errno.ENOSPC, "No space left on device")
    with pytest.raises(OSError):
        kg.rebuild_index()
    assert recorded(kg) == "rebuild_incomplete:disk_full"
    assert status(kg, {"state": "ready"}) == {
        "state": "failed", "detail": "Building it failed: the disk is full. Free some space, then Rebuild."}

    embedding.failure = RuntimeError("something nobody named")
    with pytest.raises(RuntimeError):
        kg.rebuild_index()
    assert status(kg, {"state": "ready"}) == {
        "state": "failed", "detail": "Building it failed. Rebuild to try again."}


def test_without_its_search_model_the_index_says_to_download_it(projection_stack):
    from row_bot.application.settings_snapshot import MODEL_GONE, MODEL_NOT_YET, MODEL_PARTLY_DOWNLOADED

    kg, _embedding, _fingerprint, _config = projection_stack
    add(kg)
    # Never built: the model was never downloaded.
    assert status(kg, {"state": "missing"}) == {"state": "missing", "detail": MODEL_NOT_YET}
    kg.rebuild_index()
    # Built with it, then its files went: download it again, not Rebuild.
    assert status(kg, {"state": "missing"}) == {"state": "missing", "detail": MODEL_GONE}
    assert "Download it again in Settings › Models" in MODEL_GONE
    assert status(kg, {"state": "partial"}) == {"state": "missing", "detail": MODEL_PARTLY_DOWNLOADED}
    # A cloud search model has no files here.
    assert status(kg, None)["state"] == "not_checked"


def test_an_index_made_before_the_first_memory_never_says_the_model_was_removed(projection_stack, monkeypatch):
    """Found live: the first save looks for a duplicate first, which left an empty index, and Settings said the model
    "isn't on this computer any more" when it had never been there."""
    from row_bot.application.settings_snapshot import MODEL_NOT_YET
    from row_bot.embedding_providers import LocalEmbeddingUnavailable

    kg, embedding, _fingerprint, _config = projection_stack
    embedding.failure = LocalEmbeddingUnavailable("local_model_missing", "The search model isn't downloaded yet.")
    assert kg.semantic_search("Synthetic fact") == []
    add(kg)
    with sqlite3.connect(kg.DB_PATH) as conn:
        assert conn.execute("SELECT generation FROM knowledge_projection_state").fetchone()[0]  # The empty index.
    assert status(kg, {"state": "missing"}) == {"state": "missing", "detail": MODEL_NOT_YET}


def test_an_index_emptied_without_the_model_never_says_the_model_was_removed(projection_stack):
    """5.6's real-user test on a Mac: two memories saved and deleted, the search model never downloaded."""
    from row_bot.application.settings_snapshot import MODEL_GONE, MODEL_NOT_YET
    from row_bot.embedding_providers import LocalEmbeddingUnavailable

    kg, embedding, _fingerprint, _config = projection_stack
    embedding.failure = LocalEmbeddingUnavailable("local_model_missing", "The search model isn't downloaded yet.")
    for entity in [add(kg, "First fact"), add(kg, "Second fact")]:
        kg.delete_entity(entity["id"])
    kg.rebuild_index()  # Nothing to embed: it works without the model.
    with sqlite3.connect(kg.DB_PATH) as conn:
        assert conn.execute("SELECT vector_revision FROM knowledge_projection_state").fetchone()[0] > 0
    assert status(kg, {"state": "missing"}) == {"state": "missing", "detail": MODEL_NOT_YET}

    embedding.failure = None
    add(kg, "A fact the model read")
    kg.rebuild_index()
    assert status(kg, {"state": "missing"})["detail"] == MODEL_GONE


def test_the_retry_waits_longer_each_time_and_never_loads_a_model_that_is_not_here():
    from row_bot.memory_index_retry import BACKOFF_SECONDS, Retrier

    repairs = []
    here = {"model": False}
    retrier = Retrier(pending=lambda: True, model_here=lambda: here["model"], repair=lambda: repairs.append(1))
    assert retrier.first_delay() == 5.0
    assert [retrier.step() for _ in range(7)] == [60.0, 120.0, 240.0, 480.0, 900.0, 900.0, 900.0]
    assert repairs == []  # its files aren't here: nothing to load
    here["model"] = True
    assert retrier.step() == BACKOFF_SECONDS[-1]
    assert repairs == [1]

    done = Retrier(pending=lambda: False, model_here=lambda: True, repair=lambda: repairs.append(2))
    assert done.first_delay() is None and done.step() is None
    assert repairs == [1]


def test_a_finished_download_adds_waiting_memories_at_once_and_a_save_does_not():
    from row_bot import memory_index_retry

    tried = threading.Event()
    waiting = {"left": True}

    def repair():
        waiting["left"] = False
        tried.set()
        return True

    retrier = memory_index_retry.Retrier(pending=lambda: waiting["left"], model_here=lambda: True, repair=repair)
    assert memory_index_retry.start(retrier=retrier, clock=time.monotonic)
    assert memory_index_retry.start(retrier=retrier, clock=time.monotonic)  # one per process
    assert [t.name for t in threading.enumerate()].count("row-bot-memory-index-retry") == 1
    assert not tried.wait(0.3)  # work waiting at start-up, or a save that waited: the first try is seconds away
    memory_index_retry.wake(now=True)  # the search model was downloaded
    assert tried.wait(5)
    # Shutdown leaves no thread behind.
    assert memory_index_retry.stop(5)
    assert "row-bot-memory-index-retry" not in [t.name for t in threading.enumerate()]


def test_a_test_app_or_a_sandbox_never_starts_the_retry_by_itself(monkeypatch):
    from row_bot import memory_index_retry

    assert memory_index_retry.start() is False  # a test, without its own clock
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    monkeypatch.setenv("ROW_BOT_SANDBOX", "1")
    assert memory_index_retry.start() is False
    assert "row-bot-memory-index-retry" not in [t.name for t in threading.enumerate()]


def test_the_retry_stops_when_the_data_folder_changes_under_it():
    from row_bot import memory_index_retry

    folder = {"now": "first/memory.db"}
    begun = threading.Event()
    steps = []

    def now_in():
        try:
            return folder["now"]
        finally:
            begun.set()

    retrier = memory_index_retry.Retrier(pending=lambda: True, model_here=lambda: True,
                                         repair=lambda: steps.append(1))
    memory_index_retry._stop.clear()
    loop = threading.Thread(target=memory_index_retry._loop, args=(retrier, time.monotonic, now_in), daemon=True)
    loop.start()
    assert begun.wait(5)  # It knows the folder it began in; a busy machine starts the thread late.
    folder["now"] = "second/memory.db"
    memory_index_retry.wake(now=True)
    loop.join(5)
    assert not loop.is_alive() and steps == []


def test_the_home_status_check_points_at_the_download_when_the_model_is_gone(tmp_path, monkeypatch):
    from row_bot import status_checks
    from row_bot.application import settings_snapshot

    monkeypatch.setattr(status_checks, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(settings_snapshot, "_local_embedding_status",
                        lambda _config: {"state": "missing", "detail": "Not available in the local cache."})
    monkeypatch.setattr(settings_snapshot, "memory_index_status",
                        lambda _path, *, model=None: {"state": "missing", "detail": settings_snapshot.MODEL_GONE}
                        if model else {"state": "not_checked", "detail": "Up to date."})
    check = status_checks.check_memory_index()
    assert (check.status, check.detail, check.settings_tab) == ("warn", settings_snapshot.MODEL_GONE, "Models")

    # Its fix opens the search model's Search index, on the page its words name, not Memory.
    from row_bot.application.client_diagnosis import fix_for_check

    fix = fix_for_check("memory-index", {"status": check.status, "name": check.name, "detail": check.detail,
                                         "settings_tab": check.settings_tab})
    assert (fix["kind"], fix["href"], fix["name"]) == ("open", "/settings/models#search-index", "Models")


def test_a_5_5_2_memory_db_whose_save_waited_reads_waiting_not_failed(tmp_path):
    """The owner's case: 5.5.2 recorded a bare ``upsert_incomplete`` and Settings said "Building it failed"."""
    from row_bot.application.settings_snapshot import DEFERRED_INDEX, memory_index_status

    database = tmp_path / "memory.db"
    with sqlite3.connect(database) as conn:
        conn.executescript((Path(__file__).resolve().parents[2] / "fixtures" / "data_folder_552" / "memory.sql")
                           .read_text(encoding="utf-8"))
        assert conn.execute("SELECT vector_error FROM knowledge_projection_state").fetchone()[0] == "upsert_incomplete"
    conn.close()
    assert memory_index_status(database, model={"state": "cached"}) == {"state": "pending", "detail": DEFERRED_INDEX}
    assert memory_index_status(database) == {"state": "pending", "detail": DEFERRED_INDEX}  # a cloud search model
