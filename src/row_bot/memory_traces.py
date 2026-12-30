"""What Row-Bot's own records quote of a memory goes when the memory does (5.6 F2).

Three journals in the data folder name memories or repeat their words: the Dream Cycle's (what it merged,
rewrote and linked), the memory change journal and the recall trace. memory.db keeps more: the table from before
the knowledge graph, and the words of deleted rows in its search index. Other stores repeat a memory too: the
activity log and answered approvals of its delete, Proactive's reminders, and Learning's lessons (``_STORES``).

:func:`clean_up` takes the text of memories that are gone out of all of them and keeps the rest of each record
(what happened, when, how much), so Activity still reads. It works out what is gone from what is saved now, so it
can run at any time and twice is once: after every delete, when a kept copy goes, and at the sweep, which also
covers memories deleted before this existed. A memory an Undo can still bring back isn't gone, nor is one the Dream
Cycle merged into another that is still there. Logs never name a memory.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
from typing import Any

from row_bot import file_replace, kept_copies, sqlite_cleanup
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.log_redaction import memory_logger

logger = memory_logger(__name__)

DREAMS, CHANGES, RECALLS = "dream_journal.json", "memory_evolution_journal.json", "memory_recall_trace.json"
#: Held while one of the journals is read and written back: two writers would lose one's entry.
LOCK = threading.RLock()
_REVIEWS = "memory_review"  # Review memory's receipts: what its Undo puts back.
# An extraction conflict's reason is the model's own sentence about both memories; every other reason is Row-Bot's.
_QUOTING_ACTORS = frozenset({"extraction", "document_extraction"})
_waiting = threading.local()


@contextmanager
def together() -> Iterator[None]:
    """One clean-up after a run of deletes on this thread, once what an Undo needs is written."""
    if getattr(_waiting, "on", False):
        yield
        return
    _waiting.on = True
    try:
        yield
    finally:
        _waiting.on = False
        clean_up()


def clean_up(*, releasing: str = "") -> bool:
    """Take the text of memories that are gone out of Row-Bot's own records. ``releasing`` is a kept copy (its hold
    id) about to be deleted: what it holds counts as gone. False, and logged, when something couldn't be read or
    written; that record is left as it was, and the next sweep tries again."""
    if getattr(_waiting, "on", False):
        return True
    from row_bot import knowledge_graph as kg

    try:
        # Saved, held, then saved again: a forget or an Undo that runs meanwhile moves a memory from one to the other.
        saved = kg.saved_ids()
        kept = held(releasing)
        there = saved | set(kept) | kg.saved_ids()
    except Exception as error:
        logger.warning("Old records of deleted memories stay until the next sweep (%s)", type(error).__name__)
        return False
    done = True
    journals = ((DREAMS, _blank_dream), (CHANGES, _blank_change), (RECALLS, _blank_recall))
    with LOCK:
        try:
            merged = _merges(_read(DREAMS))
        except (OSError, ValueError):
            merged = {}  # Its own turn below says so.
        except Exception as error:  # Damaged, yet JSON: no reason for a delete to fail.
            logger.warning("%s isn't as expected, so it was left as it is (%s)", DREAMS, type(error).__name__)
            merged, done, journals = {}, False, journals[1:]
        for name, blank in journals:
            try:
                rows = _read(name)
                # Every row, not the first that changes: any() would stop there.
                if rows and any([blank(row, there, merged) for row in rows if isinstance(row, dict)]):
                    _write(name, rows)
            except ValueError:  # Not a journal any more: whoever writes it next starts it over.
                logger.warning("%s isn't readable, so it was left as it is", name)
            except OSError as error:
                logger.warning("%s keeps old text until the next sweep (%s)", name, type(error).__name__)
                done = False
            except Exception as error:
                logger.warning("%s isn't as expected, so it was left as it is (%s)", name, type(error).__name__)
                done = False
    try:
        kg.drop_deleted_text(there)
    except Exception as error:
        logger.warning("memory.db keeps old text until the next sweep (%s)", type(error).__name__)
        done = False
    for name, forget in _STORES:
        try:
            if _path(name).is_file():  # Nothing of a store that was never used is made, or its code read.
                forget(lambda identifier: is_gone(identifier, there, merged), kept)
        except Exception as error:
            logger.warning("%s keeps old text until the next sweep (%s)", name, type(error).__name__)
            done = False
    return done


# Said by the card that asks to delete a memory from a chat, and by the tool's result: a chat isn't rewritten.
STAYS_IN_CHAT = "Messages in this chat that mention it stay until you delete the chat."


def deletion_words(label: str, subject: Any, text: Any) -> str:
    """What the approval of a memory's delete says it is."""
    words = " ".join(str(text or "").split())
    if len(words) > 200:
        words = f"{words[:200].rstrip()}…"
    return f"{label}: {subject}" + (f": {words}" if words else "")


def _in_activity(gone: Callable[[str], bool], held: dict[str, dict[str, Any]]) -> None:
    from row_bot import activity_log, knowledge_graph as kg

    def saved() -> Iterator[str]:
        for entity in (*kg.iter_entities_snapshot(), *held.values()):
            words = deletion_words("Delete memory", entity.get("subject"), entity.get("description"))
            yield from (words, f"{words}\n{STAYS_IN_CHAT}")  # As a card said it until 5.5, and since.

    activity_log.forget_deleted_memories(saved)


def _in_approvals(gone: Callable[[str], bool], held: dict[str, dict[str, Any]]) -> None:
    from row_bot import tasks

    tasks.forget_deleted_memories(gone)


def _in_reminders(gone: Callable[[str], bool], held: dict[str, dict[str, Any]]) -> None:
    from row_bot.proactive import store

    store.forget_deleted_memories(gone)


def _in_lessons(gone: Callable[[str], bool], held: dict[str, dict[str, Any]]) -> None:
    from row_bot import evolution, learning

    lessons = evolution.forget_deleted_lessons(gone)
    if learning.store_exists():
        from row_bot.learning.store import LearningStore

        LearningStore().forget_lesson_words(gone, lessons)


def _in_earlier_texts(gone: Callable[[str], bool], held: dict[str, dict[str, Any]]) -> None:
    from row_bot import earlier_texts

    earlier_texts.forget(gone)


#: A lesson in use is one with Learning off, so its proposals' file is what says there may be any.
_STORES = (("activity.db", _in_activity), ("tasks.db", _in_approvals), ("proactive.db", _in_reminders),
           ("controlled_evolution.json", _in_lessons), ("earlier_memory_texts.json", _in_earlier_texts))


def tidy_files() -> None:
    """Take what these stores already deleted out of their files too: their unused space once, and their write-ahead
    logs. Learning's two overwrite what they delete since they were made, and only need their logs emptied. They go by
    path: with Learning off nothing of it is loaded, and nothing here reads the sealed vault's tasks (``audit.db``).

    It tries each for a second at most: a file in use then is done at the next sweep."""
    for name, marker in (("activity.db", "user_version"), ("tasks.db", "application_id"),  # Its schema has the other.
                         ("proactive.db", "user_version"), ("learning.db", ""), ("learning/audit.db", "")):
        path = _path(name)
        if not path.is_file():
            continue
        try:
            with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True, timeout=1)) as connection:
                if marker:
                    sqlite_cleanup.compact_once(connection, path, 1, marker=marker)
                sqlite_cleanup.empty_log(connection)
        except (OSError, sqlite3.Error) as error:
            logger.warning("%s keeps deleted words until the next sweep (%s)", name, error)


def held(releasing: str = "") -> dict[str, dict[str, Any]]:
    """By id, the memories an Undo can still bring back. ``OSError`` when a copy can't be read now: nothing is gone then."""
    found: dict[str, dict[str, Any]] = {}
    folder = kept_copies.folder(kept_copies.FORGOTTEN)
    for path in folder.glob("*.json") if folder.is_dir() else ():
        try:
            held = kept_copies.read(path)
        except FileNotFoundError:
            continue
        if (held is None or held.get("status") != "held" or kept_copies.is_over(held)
                or (releasing and held.get("hold_id") == releasing)):
            continue
        found.update(_by_id(held.get("entities")))
    for path in kept_copies.folder(_REVIEWS).glob("*/receipt.json"):
        try:
            receipt = kept_copies.read(path)
        except FileNotFoundError:
            continue
        if receipt is None or receipt.get("status") != "applied":
            continue
        applied = receipt.get("applied_ts")
        if isinstance(applied, (int, float)) and kept_copies.now() - applied <= kept_copies.KEEP_SECONDS:
            for change in receipt.get("changes") or []:
                found.update(_by_id(change.get("entities")) if isinstance(change, dict) else {})
    return found


def _by_id(entities: Any) -> dict[str, dict[str, Any]]:
    return {str(entity["id"]): entity for entity in entities or [] if isinstance(entity, dict) and entity.get("id")}


# The journals -------------------------------------------------------------------------------------------------

def _path(name: str) -> Path:
    return get_row_bot_data_dir() / name


def _read(name: str) -> list[Any]:
    """A journal's rows, none when there is no file. ``OSError`` or ``ValueError`` when it can't be read."""
    try:
        rows = json.loads(_path(name).read_bytes() or b"[]")
    except FileNotFoundError:
        return []
    if not isinstance(rows, list):
        raise ValueError("not a journal")
    return rows


def _write(name: str, rows: list[Any]) -> None:
    path = _path(name)
    handle, temporary = tempfile.mkstemp(prefix=f"{path.stem}-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as sink:
            json.dump(rows, sink, indent=2)  # ASCII: the Dream Cycle reads its journal in the system's encoding.
        file_replace.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _merges(runs: list[Any]) -> dict[str, str]:
    """Which memory the Dream Cycle merged each duplicate into, as its journal tells it."""
    return {str(merge["duplicate_id"]): str(merge["survivor_id"])
            for run in runs if isinstance(run, dict)
            for merge in run.get("merges") or []
            if isinstance(merge, dict) and merge.get("duplicate_id") and merge.get("survivor_id")}


def merged_into() -> dict[str, str]:
    """Which memory each one the Dream Cycle merged away is part of now; empty when its journal can't be read."""
    try:
        return _merges(_read(DREAMS))
    except Exception as error:
        logger.warning("%s couldn't be read (%s)", DREAMS, type(error).__name__)
        return {}


def is_gone(identifier: Any, there: set[str], merged: dict[str, str]) -> bool:
    identifier = str(identifier)
    seen: set[str] = set()
    while identifier not in there:
        if identifier in seen or identifier not in merged:
            return True
        seen.add(identifier)
        identifier = merged[identifier]
    return False


# What went wrong in a run, as it is kept: the step and where_failed()'s words. Earlier versions kept the error's own
# message there, which could quote a memory or name its article.
_ERROR = re.compile(r"((?:Compare|Enrich|Decay|Infer|Insights|Insight store|JSON parse) error"
                    r"|(?:Snapshot collection|Insights LLM call) failed): (?!\w+(?: \w+)? at \w+\.py:\d+\Z).*", re.DOTALL)


def _blank_dream(run: dict[str, Any], there: set[str], merged: dict[str, str]) -> bool:
    """One run: every word of an entry about a memory that is gone, the other memory it names too (they were
    written about together). The entry stays, with its ids, lengths and scores. An error's old message goes whatever
    it is about: nothing tells which memory it quotes."""
    changed = False
    errors = run.get("errors") if isinstance(run.get("errors"), list) else []
    for index, error in enumerate(errors):
        if isinstance(error, str) and (old := _ERROR.fullmatch(error)):
            errors[index] = old[1]
            changed = True
    for entries in run.values():
        for entry in entries if isinstance(entries, list) else ():
            if not isinstance(entry, dict):
                continue
            about = [value for key, value in entry.items() if key.endswith("_id") and key != "relation_id" and value]
            if not any(is_gone(value, there, merged) for value in about):
                continue
            for key, value in entry.items():
                if isinstance(value, str) and value and not key.endswith("_id"):
                    entry[key] = ""
                    changed = True
    return changed


def _blank_change(row: dict[str, Any], there: set[str], merged: dict[str, str]) -> bool:
    ids = row.get("entity_ids") if isinstance(row.get("entity_ids"), list) else []
    if not any(is_gone(value, there, merged) for value in (*ids, row.get("entity_id")) if value):
        return False
    changed = False
    if row.get("reason") and row.get("actor") in _QUOTING_ACTORS:
        row["reason"] = ""
        changed = True
    details = row.get("details")
    if isinstance(details, dict) and "vault_path" in details:  # A vault article is named after its memory.
        del details["vault_path"]
        changed = True
    return changed


def _blank_recall(row: dict[str, Any], there: set[str], merged: dict[str, str]) -> bool:
    """Only traces from before 5.6 name what they weighed; Activity finds a saved memory's name by its id."""
    changed = False
    for key in ("top_scores", "rejected", "selected"):
        for item in row.get(key) if isinstance(row.get(key), list) else ():
            if isinstance(item, dict) and item.get("subject") and is_gone(item.get("id"), there, merged):
                del item["subject"]
                changed = True
    return changed
