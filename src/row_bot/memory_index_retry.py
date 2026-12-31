"""Memory search updates that had to wait catch up by themselves.

A memory changed by hand, or saved (or removed) while the search model couldn't embed it, is still saved, and its
search work stays queued; recall matches it by its words meanwhile. This does that work a few seconds later and, when
it fails, less and less often: 1, 2, 4 and 8 minutes later and then every 15, until none is left, so the person never
has to press Rebuild for it. A try that worked while newer changes came didn't fail: those are done a few seconds
later, never at once. What an earlier run of Row-Bot left is done a minute after the start. It never loads a
search model whose files aren't on this computer: a finished download wakes it at once.

The app starts it once (``start``) and stops it at shutdown (``stop``); until then ``wake`` only notes that work
waits. It stops by itself if the data folder changes under it.
"""
from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from row_bot.log_redaction import memory_logger

logger = memory_logger(__name__)

BACKOFF_SECONDS = (5.0, 60.0, 120.0, 240.0, 480.0, 900.0)
IDLE_LOOK_SECONDS = 900.0  # With nothing known to wait, one small question to the database this often.

_wake = threading.Event()
_now = threading.Event()
_stop = threading.Event()
_thread: threading.Thread | None = None
_thread_lock = threading.Lock()
_working = 0
_working_lock = threading.Lock()


@contextmanager
def at_work() -> Iterator[None]:
    """While something is being added to memory search, whoever does it."""
    global _working
    with _working_lock:
        _working += 1
    try:
        yield
    finally:
        with _working_lock:
            _working -= 1


def working() -> bool:
    """Whether memory search is being updated now, for Settings and Knowledge to say so."""
    return _working > 0


def _pending() -> bool:
    from row_bot import knowledge_graph

    return knowledge_graph.deferred_search_work()


def _model_here() -> bool:
    """The search model can be tried: a cloud one, or a local one whose files are all on this computer."""
    from row_bot.embedding_config import get_embedding_config
    from row_bot.search_model_files import local_model_complete

    config = get_embedding_config()
    if config.get("provider") != "local":
        return True
    return local_model_complete(str(config.get("local_model") or "mxbai-large-v1"))


def _repair() -> bool:
    """Add what waits. True when nothing failed, also when a newer change overtook it; raises, or False, when it can't."""
    from row_bot import knowledge_graph
    from row_bot.embedding_config import get_embedding_config

    try:
        knowledge_graph.add_waiting_to_search(cancelled=_stop.is_set)
        # The word index and the wiki articles that waited beside it.
        done = knowledge_graph.repair_projections(max_entities=1000, cancelled=_stop.is_set)
        return "semantic_projection_incomplete" not in done["failures"]
    except knowledge_graph.KnowledgeProjectionRaced:
        return True
    finally:
        if get_embedding_config().get("auto_unload", False):  # the person's choice: its memory back after use
            from row_bot.embedding_providers import release_embedding_resources

            release_embedding_resources("memory search caught up")


def _retire() -> None:
    from row_bot import knowledge_graph

    knowledge_graph.retire_deleted_vectors()


class Retrier:
    """One try at a time, and when the next one is due."""

    def __init__(self, *, pending: Callable[[], bool] = _pending, model_here: Callable[[], bool] = _model_here,
                 repair: Callable[[], bool] = _repair, retire: Callable[[], None] = _retire,
                 backoff: tuple[float, ...] = BACKOFF_SECONDS) -> None:
        self._pending, self._model_here, self._repair, self._backoff = pending, model_here, repair, backoff
        self._retire = retire
        self.tries = 0

    def first_delay(self) -> float | None:
        """When to try after work started waiting; None when nothing waits."""
        if not self._pending():
            self.tries = 0
            return None
        return self._backoff[min(self.tries, len(self._backoff) - 1)]

    def step(self) -> float | None:
        """Try once if anything waits: the seconds until the next try, or None when nothing is left."""
        if not self._pending():
            self.tries = 0
            return None
        fine = False
        if self._model_here():
            try:
                fine = self._repair()
            except Exception as exc:  # noqa: BLE001 - it stays queued and is tried again
                logger.info("Memory search update still waiting: %s", type(exc).__name__)
            if not self._pending():
                logger.info("Memory search caught up with the memories saved while it waited")
                self.tries = 0
                return None
        else:  # What was deleted leaves search without the model.
            try:
                self._retire()
            except Exception as exc:  # noqa: BLE001 - it stays queued and is tried again
                logger.info("Taking deleted memories out of search still waits: %s", type(exc).__name__)
        if fine:  # What waits now came while it ran: it starts waiting now, as after any change.
            self.tries = 0
            return self._backoff[0]
        self.tries += 1
        return self._backoff[min(self.tries, len(self._backoff) - 1)]


def wake(*, now: bool = False) -> None:
    """Search work may wait (a change, a save that failed), or the search model is back (*now*, after a download)."""
    if now:
        _now.set()
    _wake.set()


def _memory_db() -> str:
    from row_bot import knowledge_graph

    return str(knowledge_graph.DB_PATH)


def _loop(retrier: Retrier, clock: Callable[[], float] = time.monotonic,
          folder: Callable[[], str] = _memory_db) -> None:
    due: float | None = None
    started_for = folder()
    while not _stop.is_set():
        _wake.wait(IDLE_LOOK_SECONDS if due is None else max(0.0, due - clock()))
        if _stop.is_set():
            return
        if folder() != started_for:
            # Another data folder (a restore, a test's own folder): this loop's work belonged to the old one.
            logger.info("Memory search retry stopped: the data folder changed")
            return
        woken, now = _wake.is_set(), _now.is_set()
        _wake.clear()
        _now.clear()
        if woken and due is not None and not now:
            continue  # already scheduled: another save waiting doesn't put the next try off
        try:
            # Work that just started waiting is tried seconds later, together with what comes next.
            delay = retrier.first_delay() if due is None and not now else retrier.step()
        except Exception:  # noqa: BLE001 - the loop never dies
            logger.warning("Memory search retry failed", exc_info=True)
            delay = BACKOFF_SECONDS[-1]
        due = None if delay is None else clock() + delay


def start(*, retrier: Retrier | None = None, clock: Callable[[], float] | None = None) -> bool:
    """Start the retry loop once per process (the app's start-up); work a previous run left waiting is tried soon.

    Not in a sandbox (its memories are the sandbox's own, short-lived) or a test, unless the test passes its own
    *clock*. True when a loop is running afterwards.
    """
    global _thread
    if clock is None and (os.environ.get("ROW_BOT_SANDBOX") == "1" or "PYTEST_CURRENT_TEST" in os.environ):
        return False
    with _thread_lock:
        if _thread is not None and _thread.is_alive():
            return True
        _stop.clear()
        if retrier is None:
            retrier = Retrier()
            retrier.tries = 1  # What an earlier run left waits a minute, for the start to be over.
        _thread = threading.Thread(target=_loop, args=(retrier, clock or time.monotonic),
                                   name="row-bot-memory-index-retry", daemon=True)
        _thread.start()
    wake()
    return True


def stop(timeout: float = 5.0) -> bool:
    """Stop the loop (shutdown); True when no loop is left running. A try under way finishes first."""
    global _thread
    _stop.set()
    _wake.set()
    with _thread_lock:
        thread, _thread = _thread, None
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout)
        if thread.is_alive():
            with _thread_lock:
                _thread = thread
            return False
    _wake.clear()
    _now.clear()
    return True
