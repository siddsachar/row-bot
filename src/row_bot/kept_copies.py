"""Copies of what the person removed, kept for 30 days so an Undo can bring it back, then deleted (5.6 F2).

One folder of the data folder per kind of removal (``FOLDERS``); each copy is one JSON object whose ``undo_until``
(seconds since the epoch) says when it goes. The person is told "a copy is kept for 30 days, then it's deleted",
so :func:`schedule` sweeps at start-up and while Row-Bot runs, whatever else they do. Only the recorded date
counts, never the file's own, which a sync or a restore changes; one too far ahead to be right waits first, since
the clock may be what is wrong. Logs name a copy, never what it holds.

What a version before 5.6 kept goes no sooner than 30 days after 5.6 first ran (:func:`first_days`): it can be the
only place where an earlier text of a memory still is.
"""
from __future__ import annotations

from datetime import datetime
import importlib
import json
import math
import os
from pathlib import Path
import tempfile
import time
from typing import Any

from row_bot import file_replace
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.log_redaction import memory_logger

logger = memory_logger(__name__)

KEEP_SECONDS = 30 * 24 * 3600
FORGOTTEN = "knowledge_forget"  # What was forgotten by chat or document.
DOCUMENT_REMOVALS = "document_removals"  # When each removed document's files go; the files stay where they are.
#: Every folder the sweep covers; a profile backup leaves them all out, or it would keep a copy past its date.
FOLDERS = (FORGOTTEN, DOCUMENT_REMOVALS)
SWEEP_HOURS = 6
_WRITING = "tmp-"
_WRITING_SECONDS = 3600  # A copy still being written after this long was cut short.
FIRST_DAYS = "kept_copies_first_days.json"  # In the data folder: how long 5.6 has run on it.
_LONGEST_STEP = 7 * 24 * 3600.0  # The longest time between two sweeps that is taken at its word.
_RECEIPTS = ("memory_import", "memory_review")
_WAITING = ".wait"  # Beside a copy dated too far ahead: how long it has waited (see _waited).


def now() -> float:
    return time.time()


def folder(name: str) -> Path:
    return get_row_bot_data_dir() / name


def write(path: Path, value: dict[str, Any]) -> None:
    """Write one copy whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=_WRITING, suffix=".json", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as sink:
            json.dump(value, sink, ensure_ascii=False)
        file_replace.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def read(path: Path) -> dict[str, Any] | None:
    """What a copy holds, or ``None`` when its content isn't a copy. ``OSError`` when it can't be read now."""
    data = path.read_bytes()
    try:
        value = json.loads(data)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def goes_at(held: dict[str, Any] | None) -> float | None:
    """When a copy goes, or ``None`` when it doesn't say in a way anything could use."""
    until = held.get("undo_until") if held else None
    if isinstance(until, bool) or not isinstance(until, (int, float)):
        return None
    try:
        until = float(until)
    except OverflowError:
        return None
    return until if math.isfinite(until) else None


def is_over(held: dict[str, Any] | None, moment: float | None = None) -> bool:
    """Whether a copy's time is over. One without a usable date is over too: nothing could say when it goes."""
    until = goes_at(held)
    return until is None or (now() if moment is None else moment) >= until


def is_far_ahead(held: dict[str, Any] | None, moment: float | None = None) -> bool:
    """Whether a copy's date is further ahead than two keeps, so this clock or the one that dated it is wrong.
    Which one can't be told: the copy still works, but its dates aren't worth showing."""
    until = goes_at(held)
    return until is not None and until > (now() if moment is None else moment) + 2 * KEEP_SECONDS


def remove(path: Path) -> bool:
    """Delete one copy: the sweep's way and "Delete the copy now"'s. False, and logged, when it is still there
    (a file held open, say); the next sweep tries again once its time is over."""
    if path.parent == folder(DOCUMENT_REMOVALS) and not _delete_removed_files(path):
        return False
    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        logger.warning("The kept copy %s couldn't be deleted (%s)", path.name, type(error).__name__)
        return False
    _drop_wait(path)
    return True


def _delete_removed_files(record: Path) -> bool:
    """A document's removal: its files go first, and the record stays while they do."""
    try:
        from row_bot import removed_copies

        return not removed_copies.is_record(record) or removed_copies.delete_files(record)
    except Exception as error:
        logger.warning("A removed document's copy couldn't be deleted (%s)", type(error).__name__)
        return False


def _wait_note(path: Path) -> Path:
    return path.with_name(path.name + _WAITING)


def _drop_wait(path: Path) -> None:
    try:
        _wait_note(path).unlink(missing_ok=True)
    except OSError:
        logger.debug("The note beside %s stays until the next sweep", path.name)


def _waited(path: Path, moment: float) -> float:
    """How long a copy dated too far ahead has waited, over the sweeps that saw it so (0 at the first).

    A flat battery starts a computer years behind until its clock is set, and every good copy looks dated far
    ahead then, so such a copy waits a whole keep before it goes. The time is added up from sweep to sweep: a
    clock that moved back adds one sweep's time, so one that starts over every day can't keep a copy forever.
    """
    note = _wait_note(path)
    try:
        before = read(note) or {}
    except FileNotFoundError:
        before = {}
    waited, seen = before.get("waited"), before.get("seen")
    if isinstance(waited, float) and isinstance(seen, float) and math.isfinite(seen) and 0 <= waited < math.inf:
        waited += moment - seen if moment > seen else SWEEP_HOURS * 3600.0
    else:
        waited = 0.0
        logger.warning("The kept copy %s is dated too far ahead: it goes in 30 days unless the clock is put right",
                       path.name)
    write(note, {"waited": waited, "seen": float(moment)})
    return waited


def _first_days() -> dict[str, Any] | None:
    try:
        state = read(folder(FIRST_DAYS))
    except FileNotFoundError:
        return None
    except OSError as error:
        logger.warning("How long this version has run can't be read (%s): earlier copies stay", type(error).__name__)
        return None
    good = state is not None and all(isinstance(state.get(name), float) and math.isfinite(state[name])
                                     for name in ("waited", "seen")) and isinstance(state.get("held"), list)
    return state if good else None


def first_days() -> bool:
    """Whether what a version before 5.6 kept stays for now: until 5.6 has run on this data folder for 30 days."""
    state = _first_days()
    return state is None or state["waited"] < KEEP_SECONDS


def held_from_before(name: str) -> bool:
    """Whether the receipt *name* (``memory_review/<run>``) was there when the 30 days began, so stays while they
    last."""
    state = _first_days()
    return state is None or (state["waited"] < KEEP_SECONDS and name in state["held"])


def _count_first_days(moment: float) -> None:
    """Add the time since the last sweep. It is added up, not counted from a date, so starting twice changes nothing
    and a clock years ahead can't end the 30 days. A gap of more than a week can be a clock put right, or weeks in an
    earlier version: the first adds nothing, each later one a week, so they end for someone who is seldom here too.
    A copy an earlier version makes meanwhile gets 30 days of its own."""
    from row_bot.memory_backups import MADE

    if moment < MADE:
        return  # Before this version was made: the clock is behind, and says nothing.
    state = _first_days()
    step = moment - state["seen"] if state else 0.0
    if state is None:
        held = [f"{name}/{entry.name}" for name in _RECEIPTS if folder(name).is_dir() for entry in folder(name).iterdir()]
        state = {"waited": 0.0, "held": held, "gap": False}
    else:
        gap = step > _LONGEST_STEP
        if gap:
            step = _LONGEST_STEP if state.get("gap") else 0.0
        elif step < 0:
            step = SWEEP_HOURS * 3600.0  # As in _waited.
        state = {"waited": state["waited"] + step, "held": state["held"], "gap": gap or bool(state.get("gap"))}
    if state["waited"] >= KEEP_SECONDS:
        state["held"] = []
    write(folder(FIRST_DAYS), {"schema_version": 1, **state, "seen": float(moment)})


def _due(path: Path, moment: float) -> bool:
    if path.name.startswith(_WRITING):
        return abs(moment - path.stat().st_mtime) > _WRITING_SECONDS
    if path.name.endswith(_WAITING):  # Left behind by a copy that is gone.
        return path.exists() and not path.with_name(path.name.removesuffix(_WAITING)).exists()
    held = read(path)
    if goes_at(held) is None and path.parent == folder(DOCUMENT_REMOVALS):
        from row_bot import removed_copies

        # Without its record nothing would ever delete the files, so it is never just dropped.
        return not removed_copies.is_record(path) or removed_copies.redate(path, held)
    if path.parent == folder(DOCUMENT_REMOVALS) and held.get("before_update") is True and first_days():
        return False
    if goes_at(held) is None:
        logger.warning("The kept copy %s is deleted before its time: %s", path.name,
                       "its content isn't readable" if held is None else "it has no usable date")
        return True
    return is_due(path, goes_at(held), moment)


def is_due(path: Path, until: float, moment: float) -> bool:
    """Whether the copy *path*, dated to go at *until*, goes now."""
    if until <= moment + 2 * KEEP_SECONDS:
        _drop_wait(path)  # The clock was put right: the recorded date counts again.
        return moment >= until
    if _waited(path, moment) < KEEP_SECONDS:
        return False
    logger.warning("The kept copy %s is deleted: its date is still too far ahead after 30 days", path.name)
    return True


def sweep() -> int:
    """Delete every copy whose time is over; how many went. One that can't be read or deleted now is tried
    again at the next sweep, and never stops the others."""
    moment = now()
    removed = 0
    try:
        _count_first_days(moment)
    except OSError as error:
        logger.warning("How long this version has run can't be saved (%s)", type(error).__name__)
    for name in FOLDERS:
        try:
            entries = [entry for entry in folder(name).iterdir() if entry.is_file() and not entry.is_symlink()]
        except FileNotFoundError:
            continue
        except OSError as error:
            logger.warning("The kept copies in %s couldn't be listed (%s)", name, type(error).__name__)
            continue
        for entry in entries:
            try:
                due = _due(entry, moment)
            except FileNotFoundError:
                continue
            except OSError as error:
                logger.warning("The kept copy %s couldn't be checked (%s)", entry.name, type(error).__name__)
                continue
            if due and remove(entry):
                removed += 1
    _sweep_receipts()
    _sweep_memory_backups()
    _sweep_vault()
    _sweep_documents()
    from row_bot import knowledge_graph, memory_traces

    memory_traces.clean_up()  # Last: what the copies that just went held is gone now.
    try:
        knowledge_graph.retire_deleted_vectors()
    except Exception as error:
        logger.warning("Memory search keeps deleted memories' numbers until the next sweep (%s)", type(error).__name__)
    knowledge_graph.compact_once()
    memory_traces.tidy_files()
    return removed


def _sweep_receipts() -> None:
    """Imports and Review memory keep what their own Undo needs, for 7 and 30 days; only opening them swept that."""
    for name in ("memory_import", "memory_review"):
        if not folder(name).is_dir():
            continue
        try:
            importlib.import_module(f"row_bot.application.{name}").sweep()
        except Exception as error:
            logger.warning("The receipts in %s couldn't be swept (%s)", name, type(error).__name__)


def _sweep_memory_backups() -> None:
    try:
        from row_bot import memory_backups

        memory_backups.sweep()
    except Exception as error:
        logger.warning("The copies of memory.db couldn't be swept (%s)", type(error).__name__)


def _sweep_vault() -> None:
    """The wiki vault keeps the text of deleted memories for 30 days too, on or off; only an export cleaned it up."""
    try:
        from row_bot import knowledge_graph, wiki_vault

        knowledge_graph.retire_deleted_articles()
        wiki_vault.clean_up_vaults()
    except Exception as error:
        logger.warning("The vault's old copies couldn't be cleaned up (%s)", type(error).__name__)


def _sweep_documents() -> None:
    """What was read of a document goes when it is removed; versions before 5.6 kept it. Its files go after 30 days."""
    try:
        from row_bot import removed_copies

        removed_copies.sweep()
    except Exception as error:
        logger.warning("The copies of removed documents couldn't be checked (%s)", type(error).__name__)
    try:
        from row_bot import document_reading

        document_reading.forget_removed()
    except Exception as error:
        logger.warning("What chats keep of removed documents couldn't be cleaned up (%s)", type(error).__name__)
    try:
        from row_bot.document_jobs import DocumentJobService

        if not (get_row_bot_data_dir(create=False) / "document_ingestion" / "jobs.db").is_file():
            return
        service = DocumentJobService()
        if not service.read_only:
            service.clean_up_removed()
            service.compact_once()
    except Exception as error:
        logger.warning("What was read of removed documents couldn't be cleaned up (%s)", type(error).__name__)


def schedule(scheduler: Any) -> None:
    """Sweep at start-up, then every few hours while Row-Bot runs. A sweep the computer slept through runs when
    it wakes (no grace time), rather than being skipped."""
    scheduler.add_job(sweep, trigger="interval", hours=SWEEP_HOURS, id="kept_copies_sweep", replace_existing=True,
                      coalesce=True, max_instances=1, misfire_grace_time=None, next_run_time=datetime.now())


def schedule_vault_work(scheduler: Any) -> None:
    """Look every minute whether the vault's folder is back, while something waits for it."""
    scheduler.add_job(_write_waiting_vault_work, trigger="interval", minutes=1, id="vault_waiting_work",
                      replace_existing=True, coalesce=True, max_instances=1, misfire_grace_time=None)


def _write_waiting_vault_work() -> None:
    """A vault folder on a drive just connected, or chosen again after a move, gets what waited for it."""
    try:
        from row_bot import knowledge_graph

        knowledge_graph.write_waiting_vault_work()
    except Exception as error:
        logger.warning("The vault's waiting work couldn't be checked (%s)", type(error).__name__)
