"""Cross-subsystem conversation deletion and idle storage maintenance.

The public deletion helpers in this module are the product boundary for
conversation removal.  Low-level owners keep their own storage primitives;
this service coordinates them without introducing a separate cleanup UX.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import pathlib
import re
import shutil
import sqlite3
import sys
import threading
import time
import uuid
from collections.abc import Iterable
from typing import Any
from row_bot.application.live_updates import publishes as _publishes_live


logger = logging.getLogger(__name__)

# S5, one rule: a database with over a quarter of its pages free, and twice its size free on its disk for
# VACUUM's copy, gives that space back in the idle pass. VACUUM holds the write lock while it rewrites the file
# (3.5 GB took ~85 s, I29), which is why it runs only while Row-Bot is idle.
SQLITE_COMPACT_MIN_FREE_RATIO = 0.25
STALE_TEMP_FILE_AGE = timedelta(days=1)
AGENT_CHILD_ORPHAN_GRACE = timedelta(days=1)


@dataclass(frozen=True)
class ThreadDeletionResult:
    thread_id: str
    deleted: bool
    retained_worktree_path: str = ""
    retained_sandbox: bool = False
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class BulkThreadDeletionResult:
    results: tuple[ThreadDeletionResult, ...]
    failures: tuple[tuple[str, str], ...] = ()

    @property
    def deleted(self) -> int:
        return sum(1 for result in self.results if result.deleted)

    @property
    def retained_worktrees(self) -> tuple[str, ...]:
        return tuple(
            result.retained_worktree_path
            for result in self.results
            if result.retained_worktree_path
        )

    @property
    def retained_sandboxes(self) -> int:
        return sum(1 for result in self.results if result.retained_sandbox)


_deletion_lock = threading.RLock()
_deleting_threads: dict[str, str] = {}
# Deleted while a turn still ran: closed to anything new, but what that turn had said may still be saved, so Undo
# loses nothing. Only for this process: after a restart nothing of it runs.
_ending: set[str] = set()
_maintenance_lock = threading.Lock()


def normalize_thread_id(thread_id: str) -> str:
    """Return a safe database identifier or raise ``ValueError``.

    Colons are valid because internal orchestration threads use them.  Path
    separators and control characters are rejected because thread ids also
    participate in managed filenames.
    """

    clean = str(thread_id or "").strip()
    if not clean:
        raise ValueError("Conversation id is required.")
    if len(clean) > 512:
        raise ValueError("Conversation id is too long.")
    if clean in {".", ".."} or "/" in clean or "\\" in clean:
        raise ValueError("Conversation id contains an unsafe path segment.")
    if any(ord(char) < 32 or ord(char) == 127 for char in clean):
        raise ValueError("Conversation id contains a control character.")
    return clean


def resolve_managed_path(
    root: str | pathlib.Path,
    candidate: str | pathlib.Path,
    *,
    allow_root: bool = False,
) -> pathlib.Path:
    """Resolve *candidate* and prove it is contained by *root*.

    This helper follows symlinks for the containment decision.  Destructive
    callers therefore cannot escape through ``..`` or a managed-root symlink.
    """

    managed_root = pathlib.Path(root).expanduser().resolve(strict=False)
    raw_candidate = pathlib.Path(candidate).expanduser()
    if not raw_candidate.is_absolute():
        raw_candidate = managed_root / raw_candidate
    resolved = raw_candidate.resolve(strict=False)
    try:
        resolved.relative_to(managed_root)
    except ValueError as exc:
        raise ValueError(
            f"Refusing to modify a path outside the managed root: {resolved}"
        ) from exc
    if not allow_root and resolved == managed_root:
        raise ValueError(f"Refusing to modify the managed root itself: {managed_root}")
    return resolved


def is_thread_deleting(thread_id: str | None, *, initialized_read: bool = False) -> bool:
    clean = str(thread_id or "").strip()
    if not clean:
        return False
    with _deletion_lock:
        if clean in _deleting_threads:
            return True
    from row_bot.runtime.admissions import deletion_state, read_deletion_state
    return (read_deletion_state(clean) if initialized_read else deletion_state(clean)) != "active"


def still_says_its_last(thread_id: str | None) -> bool:
    with _deletion_lock:
        return str(thread_id or "").strip() in _ending


def allow_thread_recreation(thread_id: str | None) -> None:
    """Reopen an explicitly recreated conversation after proven deletion."""

    clean = str(thread_id or "").strip()
    if not clean:
        return
    with _deletion_lock:
        if clean in _deleting_threads:
            raise RuntimeError("Conversation is being deleted.")
        from row_bot.runtime.admissions import reopen_completed_conversation
        reopen_completed_conversation(clean)


def _mark_thread_deleting(thread_id: str) -> str:
    token = uuid.uuid4().hex
    with _deletion_lock:
        _deleting_threads[thread_id] = token
    return token


def _purge_thread_files(thread_id: str) -> int:
    from row_bot import threads

    removed = 0
    ui_names = (
        f"{thread_id}.media.json",
        f"{thread_id}.images.json",
        f"{thread_id}.draft.json",
        f"{thread_id}.answers.json",
    )
    for name in ui_names:
        path = resolve_managed_path(threads._THREAD_UI_DIR, name)  # noqa: SLF001
        if path.exists():
            path.unlink()
            removed += 1

    media_dir = resolve_managed_path(threads._MEDIA_DIR, thread_id)  # noqa: SLF001
    if media_dir.exists():
        if media_dir.is_dir():
            shutil.rmtree(media_dir)
        else:
            media_dir.unlink()
        removed += 1

    from row_bot.tool_outputs import delete_thread_outputs

    removed += delete_thread_outputs(thread_id)  # Long tool results saved for paging.
    from row_bot.background_processes import delete_conversation_logs

    removed += delete_conversation_logs(thread_id)  # Its background processes' logs.
    from row_bot.recordings import delete_conversation as delete_recordings

    removed += delete_recordings(thread_id)  # Its recordings' records, and videos not saved to it.
    from row_bot.video_edits import delete_conversation as delete_video_edits

    removed += delete_video_edits(thread_id)  # Its video edits' records (the results are its media).
    from row_bot.video_projects import delete_conversation as delete_video_projects

    removed += delete_video_projects(thread_id)  # Its video projects (their videos are its media).
    from row_bot.developer.sandbox_prepare import delete_conversation as delete_sandbox_jobs

    removed += delete_sandbox_jobs(thread_id)  # Its Prepare sandbox records (the packages stay in the sandbox).
    from row_bot.file_deliveries import delete_conversation as delete_deliveries

    removed += delete_deliveries(thread_id)  # Files it sent to the devices, and the records of its sends.
    from row_bot.pages import delete_conversation as delete_pages

    removed += delete_pages(thread_id)  # Its pages, their versions, state and decisions (N5).
    return removed


def _request_thread_cancellation(thread_id: str, *, deletion_token: str = "",
                                 _seen: set[str] | None = None) -> bool:
    """Request every known producer to stop; return whether work was active."""

    seen = _seen if _seen is not None else set()
    if thread_id in seen:
        return False
    seen.add(thread_id)
    from row_bot.runtime import admissions
    from row_bot.runtime.executions import generation_registry
    if deletion_token:
        admissions.close_admission(thread_id, keep_waiting=True)
        admissions.advance_deletion(thread_id, "stop_requested")
    active = bool(generation_registry.active(thread_id) or admissions.unproven_producer(thread_id))
    generation_registry.stop(thread_id, reason="conversation deleted")

    try:
        from row_bot.tasks import get_running_tasks, stop_task

        active = active or thread_id in get_running_tasks()
        stop_task(thread_id)
    except Exception:
        pass

    try:
        from row_bot.agent_runs import TERMINAL_STATUSES, list_agent_runs, stop_agent_run

        for run in list_agent_runs(parent_thread_id=thread_id, limit=500):
            if str(run.get("status") or "") not in TERMINAL_STATUSES:
                active = True
                stop_agent_run(str(run.get("id") or ""))
            child_id = str(run.get("thread_id") or "")
            if child_id and child_id != thread_id:
                child_active = _request_thread_cancellation(child_id, deletion_token=deletion_token, _seen=seen)
                active = active or child_active
    except Exception:
        logger.debug("Could not stop Agent work for %s", thread_id, exc_info=True)

    try:
        from row_bot.background_processes import stop_conversation

        stop_conversation(thread_id)  # Each with everything it started; waits for them to end.
    except Exception:
        logger.debug("Could not stop background processes for %s", thread_id, exc_info=True)

    try:
        from row_bot import recordings

        recordings.stop_conversation(thread_id)  # Its recordings stop with it (F2).
    except Exception:
        logger.debug("Could not stop recordings for %s", thread_id, exc_info=True)

    try:
        from row_bot import video_projects

        video_projects.stop_conversation(thread_id)  # No line of its videos is said after this one (5.6).
    except Exception:
        logger.debug("Could not stop voicing videos for %s", thread_id, exc_info=True)

    try:
        from row_bot import video_edits

        video_edits.stop_conversation(thread_id)  # Its video edits stop with it (F3).
    except Exception:
        logger.debug("Could not stop video edits for %s", thread_id, exc_info=True)

    try:
        from row_bot.developer import sandbox_prepare

        sandbox_prepare.stop_conversation(thread_id)  # Prepare sandbox stops with it, network off (F18).
    except Exception:
        logger.debug("Could not stop sandbox jobs for %s", thread_id, exc_info=True)

    try:
        from row_bot.tools.shell_tool import clear_shell_history, get_session_manager

        get_session_manager().kill_session(thread_id)
        clear_shell_history(thread_id)
    except Exception:
        logger.debug("Could not clear shell state for %s", thread_id, exc_info=True)

    try:
        from row_bot.tools.browser_tool import clear_browser_history
        from row_bot.tools.browser_tool import get_session_manager as get_browser_session_manager

        get_browser_session_manager().kill_session(thread_id)
        clear_browser_history(thread_id)
    except Exception:
        logger.debug("Could not clear browser state for %s", thread_id, exc_info=True)

    try:
        from row_bot.tools.browser_tool import get_session_manager as get_browser_session_manager

        get_browser_session_manager().revoke_local_addresses(thread_id)  # Its local-address grants (F4).
    except Exception:
        logger.debug("Could not remove local-address grants for %s", thread_id, exc_info=True)

    try:
        from row_bot.computer_use.service import get_computer_use_service

        get_computer_use_service().forget(thread_id)  # Its session, and the apps it was allowed to use.
    except Exception:
        logger.debug("Could not clear computer use state for %s", thread_id, exc_info=True)

    return active


def _clear_in_memory_state(thread_id: str) -> None:
    app_module = sys.modules.get("row_bot.app")
    app_state = getattr(app_module, "state", None) if app_module else None
    if app_state is not None:
        try:
            app_state.invalidate_thread_cache(thread_id)
            app_state.context_usage_cache.pop(thread_id, None)
            app_state.context_policy_notice_keys.pop(thread_id, None)
        except Exception:
            logger.debug("Could not clear UI cache for %s", thread_id, exc_info=True)

    try:
        from row_bot.designer.session import clear_thread_session

        clear_thread_session(thread_id)
    except Exception:
        logger.debug("Could not clear Designer session for %s", thread_id, exc_info=True)

    try:
        from row_bot.developer.inspector_snapshot import clear_thread_snapshots

        clear_thread_snapshots(thread_id)
    except Exception:
        logger.debug("Could not clear Developer Inspector cache for %s", thread_id, exc_info=True)

    from row_bot import turn_approval

    turn_approval.forget(thread_id)

    try:
        from row_bot.product_reader import forget as forget_products

        forget_products(thread_id)
    except Exception:
        logger.debug("Could not clear the products read in %s", thread_id, exc_info=True)

    try:
        from row_bot.memory_extraction import set_active_thread

        set_active_thread(None, previous_id=thread_id)
    except Exception:
        pass


def _purge_learning_state(thread_id: str) -> int:
    """Learning's step: purge what the conversation owns and mark what was derived
    from it. Only when Learning has a store: while it has none this is one path
    check, and nothing else from Learning is imported."""

    from row_bot import learning

    if not learning.store_exists():
        return 0
    from row_bot.learning.store import LearningStore

    removed = LearningStore().purge_thread(thread_id).total
    _forget_in_training_runs([thread_id])
    return removed


def _forget_in_training_runs(thread_ids: list[str]) -> int:
    """A personal-model run that hasn't finished training on a deleted conversation is discarded
    (L2c). One path check while there are no runs; nothing else is imported then."""

    from row_bot.data_paths import get_row_bot_data_dir

    models = get_row_bot_data_dir(create=False) / "learning_models"
    if not models.is_dir():
        return 0
    try:
        from row_bot.learning.training import kept_rows

        kept_rows.forget(thread_ids)  # a version's kept rows from the deleted chat go too (C1)
    except Exception:
        logger.warning("Learning couldn't remove a deleted chat's rows from its versions", exc_info=True)
    if not (models / "runs").is_dir():
        return 0
    try:
        from row_bot.learning.training.dataset import forget_conversations

        return forget_conversations(thread_ids)
    except Exception:
        logger.warning("Learning couldn't check its training runs for a deleted chat", exc_info=True)
        return 0


def _purge_owned_state(thread_id: str) -> tuple[int, tuple[str, ...]]:
    """Run idempotent database/file purges and return changes plus warnings."""

    from row_bot import threads

    changed = threads._purge_thread_rows(thread_id)  # noqa: SLF001
    warnings: list[str] = []
    try:
        from row_bot.tasks import cleanup_thread_state

        changed += sum(cleanup_thread_state(thread_id).values())
    except Exception as exc:
        warnings.append("Some workflow or notification state could not be removed.")
        logger.warning(
            "Task cleanup failed for thread %s: %s",
            thread_id,
            exc,
            exc_info=True,
        )
    try:
        from row_bot.agent_runs import cleanup_thread_agent_runs

        stats = cleanup_thread_agent_runs(thread_id)
        changed += int(stats.get("runs_deleted", 0))
        changed += int(stats.get("threads_deleted", 0))
        warnings.extend(str(item) for item in stats.get("warnings", ()) if item)
    except Exception:
        warnings.append("Some Agent state could not be removed.")
        logger.warning("Agent cleanup failed for thread %s", thread_id, exc_info=True)
    try:
        changed += _purge_thread_files(thread_id)
    except Exception:
        warnings.append("Some conversation attachments could not be removed.")
        logger.warning("File cleanup failed for thread %s", thread_id, exc_info=True)
    try:
        from row_bot.skills_activation import delete_thread_activation_state

        delete_thread_activation_state(thread_id)
    except Exception:
        logger.debug("Skill activation cleanup failed for %s", thread_id, exc_info=True)
    try:
        from row_bot.skill_offers import forget_conversation

        changed += forget_conversation(thread_id)
    except Exception:
        warnings.append("Some skill offers from this chat could not be removed.")
        logger.warning("Skill offer cleanup failed for thread %s", thread_id, exc_info=True)
    try:
        from row_bot.browser.demo import forget as forget_demo

        changed += int(forget_demo(thread_id))
    except Exception:
        logger.debug("Demo cleanup failed for %s", thread_id, exc_info=True)
    try:
        from row_bot.providers.usage_ledger import delete_thread_usage

        delete_thread_usage(thread_id)
    except Exception:
        logger.debug("Usage ledger cleanup failed for %s", thread_id, exc_info=True)
    try:
        from row_bot.activity_log import delete_conversation

        delete_conversation(thread_id)
    except Exception:
        logger.debug("Activity log cleanup failed for %s", thread_id, exc_info=True)
    try:
        from row_bot import sandbox_use

        sandbox_use.forget(conversation_id=thread_id)
    except Exception:
        logger.warning("Sandbox permissions could not be removed for %s", thread_id, exc_info=True)
    try:
        changed += _purge_learning_state(thread_id)
    except Exception:
        # Every purge pass retries it; idle maintenance sweeps what is left.
        warnings.append("Some Learning data could not be removed.")
        logger.warning("Learning cleanup failed for thread %s", thread_id, exc_info=True)
    return changed, tuple(warnings)


def finish_thread_deletion(thread_id: str, token: str | None = None) -> None:
    """Perform the late-writer purge and release an active deletion guard."""

    clean = str(thread_id or "").strip()
    if not clean:
        return
    with _deletion_lock:
        current = _deleting_threads.get(clean)
        if current is None or (token is not None and current != token):
            return
    try:
        _purge_owned_state(clean)
        _clear_in_memory_state(clean)
    finally:
        with _deletion_lock:
            if _deleting_threads.get(clean) == current:
                _deleting_threads.pop(clean, None)


def _thread_has_active_producer(thread_id: str) -> bool:
    from row_bot.runtime import executions

    if executions.generation_registry.active(thread_id):
        return True
    try:
        from row_bot.agent_runner import list_active_agent_run_ids
        from row_bot.agent_runs import get_agent_run_for_thread, list_agent_runs

        active_run_ids = set(list_active_agent_run_ids())
        if active_run_ids:
            owned_run_ids = {
                str(run.get("id") or "")
                for run in list_agent_runs(parent_thread_id=thread_id, limit=500)
            }
            owner_run = get_agent_run_for_thread(thread_id)
            if owner_run:
                owned_run_ids.add(str(owner_run.get("id") or ""))
            if active_run_ids & owned_run_ids:
                return True
    except Exception:
        pass
    try:
        from row_bot.tasks import get_running_tasks

        if thread_id in get_running_tasks():
            return True
    except Exception:
        pass
    try:
        from row_bot.agent_runs import TERMINAL_STATUSES, list_agent_runs

        return any(
            str(run.get("status") or "") not in TERMINAL_STATUSES
            for run in list_agent_runs(parent_thread_id=thread_id, limit=500)
        )
    except Exception:
        return False


def _deferred_finish(thread_id: str, token: str) -> None:
    """Finalize only after every known checkpoint producer has stopped."""

    while True:
        with _deletion_lock:
            if _deleting_threads.get(thread_id) != token:
                return
        if not _thread_has_active_producer(thread_id):
            finish_thread_deletion(thread_id, token)
            return
        time.sleep(0.25)


@_publishes_live("conversations", "runs", "approvals")
def delete_thread(thread_id: str) -> ThreadDeletionResult:
    clean = normalize_thread_id(thread_id)
    from row_bot import threads
    from row_bot.runtime import admissions
    from row_bot.runtime.executions import generation_registry

    context = threads._get_thread_cleanup_context(clean)  # noqa: SLF001
    if admissions.deletion_receipt(clean):
        _purge_thread_files(clean)
        return ThreadDeletionResult(thread_id=clean, deleted=True)
    resuming_delete = admissions.deletion_state(clean) != "active"
    if not context.get("exists") and not resuming_delete:
        # Old interrupted cleanups can leave exact owned sidecars after their
        # metadata row is gone. Never treat a missing row as proof of quiescence.
        if generation_registry.active(clean) or admissions.unproven_producer(clean):
            admissions.close_admission(clean)
            generation_registry.stop(clean, reason="delete")
            return ThreadDeletionResult(thread_id=clean, deleted=False)
        return ThreadDeletionResult(thread_id=clean, deleted=bool(_purge_thread_files(clean)))
    if context.get("exists"):
        _let_it_finish(clean)
    admissions.close_admission(clean, keep_waiting=True)
    admissions.advance_deletion(clean, "stop_requested")
    generation_registry.stop(clean, reason="delete")
    with _deletion_lock:
        if clean in _deleting_threads:
            return ThreadDeletionResult(
                thread_id=clean,
                deleted=False,
            )
        token = _mark_thread_deleting(clean)
    active_work = False
    warnings: list[str] = []
    retained_worktree_path = ""
    retained_sandbox = False
    changed = 0
    try:
        active_work = _request_thread_cancellation(clean, deletion_token=token)
        if active_work or generation_registry.active(clean):
            with _deletion_lock:
                _deleting_threads.pop(clean, None)
            if context.get("exists"):
                hold_thread_deletion(clean)  # Whoever asked: gone from the lists, and removed once its work has stopped.
            return ThreadDeletionResult(thread_id=clean, deleted=False,
                                        warnings=("Stop requested; owned work has not acknowledged cleanup.",))
        with threads.checkpoint_mutation(clean), _deletion_lock:  # After a save that is under way.
            _ending.discard(clean)
        admissions.advance_deletion(clean, "producer_released")
        admissions.close_admission(clean)
        admissions.advance_deletion(clean, "children_cleaned")
        # Capture allocation authority while its durable run still exists.
        # A later workspace lookup may identify a resource shared with a parent.
        owned_agent_run_id = ""
        try:
            from row_bot.agent_runs import get_agent_run_for_thread

            owned_run = get_agent_run_for_thread(clean)
            if owned_run and str(owned_run.get("thread_id") or "") == clean:
                owned_agent_run_id = str(owned_run.get("id") or "")
        except Exception:
            warnings.append("Agent workspace ownership could not be verified; unproven allocations were kept.")
            logger.warning("Agent workspace ownership could not be verified for %s", clean, exc_info=True)
        first_changed, first_warnings = _purge_owned_state(clean)
        changed += first_changed
        warnings.extend(first_warnings)

        project_id = str(context.get("project_id") or "")
        if project_id:
            try:
                from row_bot.designer.storage import detach_thread

                changed += int(detach_thread(project_id, clean))
            except Exception:
                warnings.append("The design could not be detached from its deleted conversation.")
                logger.warning(
                    "Designer detach failed for project %s thread %s",
                    project_id,
                    clean,
                    exc_info=True,
                )

        try:
            from row_bot.developer.worktrees import cleanup_thread_developer_state

            developer_result = cleanup_thread_developer_state(
                clean,
                workspace_id=str(context.get("developer_workspace_id") or ""),
                project_workspace_id=str(context.get("project_workspace_id") or ""),
                owned_agent_run_id=owned_agent_run_id,
            )
            retained_worktree_path = str(
                developer_result.get("retained_worktree_path") or ""
            )
            retained_sandbox = bool(developer_result.get("retained_sandbox"))
            changed += int(developer_result.get("changed", 0))
            warnings.extend(str(item) for item in developer_result.get("warnings", ()) if item)
        except Exception:
            warnings.append("Some Developer state could not be reconciled.")
            logger.warning("Developer cleanup failed for thread %s", clean, exc_info=True)

        second_changed, second_warnings = _purge_owned_state(clean)
        changed += second_changed
        warnings.extend(second_warnings)
        _clear_in_memory_state(clean)
        admissions.advance_deletion(clean, "resources_cleaned")
        admissions.advance_deletion(clean, "physical_delete_ready")
    except Exception:
        with _deletion_lock:
            if _deleting_threads.get(clean) == token:
                _deleting_threads.pop(clean, None)
        raise

    finish_thread_deletion(clean, token)
    admissions.deletion_completed(clean)
    from row_bot import waiting_changes
    from row_bot.application import approval_grants
    approval_grants.end_chat(clean)
    waiting_changes.end_chat(clean)

    return ThreadDeletionResult(
        thread_id=clean,
        deleted=bool(context.get("exists") or changed or resuming_delete),
        retained_worktree_path=retained_worktree_path,
        retained_sandbox=retained_sandbox,
        warnings=tuple(dict.fromkeys(warnings)),
    )


@_publishes_live("conversations", "runs", "approvals")
def delete_threads(thread_ids: Iterable[str]) -> BulkThreadDeletionResult:
    results: list[ThreadDeletionResult] = []
    failures: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw_thread_id in thread_ids:
        display_id = str(raw_thread_id or "")
        try:
            clean = normalize_thread_id(display_id)
            if clean in seen:
                continue
            seen.add(clean)
            results.append(delete_thread(clean))
        except Exception as exc:
            failures.append((display_id, str(exc)))
            logger.exception("Conversation deletion failed for %s", display_id)
    return BulkThreadDeletionResult(tuple(results), tuple(failures))


def _sqlite_space_stats(db_path: pathlib.Path) -> dict[str, int | float]:
    with sqlite3.connect(str(db_path), timeout=1.0) as connection:
        page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
        page_count = int(connection.execute("PRAGMA page_count").fetchone()[0])
        freelist_count = int(connection.execute("PRAGMA freelist_count").fetchone()[0])
    free_bytes = page_size * freelist_count
    total_bytes = page_size * page_count
    return {
        "page_size": page_size,
        "page_count": page_count,
        "freelist_count": freelist_count,
        "free_bytes": free_bytes,
        "free_ratio": (free_bytes / total_bytes) if total_bytes else 0.0,
    }


def compact_sqlite_database(
    db_path: str | pathlib.Path,
    *,
    min_free_ratio: float = SQLITE_COMPACT_MIN_FREE_RATIO,
) -> dict[str, Any]:
    """Compact one SQLite database by the S5 rule (``SQLITE_COMPACT_MIN_FREE_RATIO``), at most once."""

    path = pathlib.Path(db_path).expanduser().resolve(strict=False)
    result: dict[str, Any] = {"path": str(path), "compacted": False, "reason": "missing"}
    if not path.exists() or not path.is_file():
        return result
    stats = _sqlite_space_stats(path)
    result.update(stats)
    if float(stats["free_ratio"]) <= float(min_free_ratio):
        result["reason"] = "below_free_ratio_threshold"
        return result

    required_free = path.stat().st_size * 2
    if shutil.disk_usage(path.parent).free < required_free:
        result["reason"] = "insufficient_temporary_space"
        return result
    try:
        with sqlite3.connect(str(path), timeout=1.0, isolation_level=None) as connection:
            connection.execute("PRAGMA busy_timeout=1000")
            connection.execute("VACUUM")
        result["compacted"] = True
        result["reason"] = "compacted"
    except sqlite3.Error as exc:
        result["reason"] = "locked_or_failed"
        result["error"] = str(exc)
        logger.info("SQLite compaction deferred for %s: %s", path, exc)
    return result


def trim_sqlite_wal(db_path: str | pathlib.Path) -> bool:
    """Copy a database's write-ahead log back into it and cut the log file to nothing (I29: it had grown
    to 3.5 GB). The passive checkpoint copies without holding writers back, so the truncating one has
    little left and gives up within a second while another connection is busy. True when the log was cut."""
    from contextlib import closing

    path = pathlib.Path(db_path)
    if not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(str(path), timeout=1.0, isolation_level=None)) as connection:
            connection.execute("PRAGMA busy_timeout=1000")
            connection.execute("PRAGMA wal_checkpoint(PASSIVE)")
            busy = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
    except sqlite3.Error as exc:
        logger.info("Write-ahead log of %s not trimmed: %s", path, exc)
        return False
    return not busy


# A delete with Undo (B343) takes effect at once: the conversation leaves every
# list, takes no new turns and is removed for good when the window ends. Undo
# inside the window brings it back as it was. The window outlasts the client's
# Undo notice, so a late click still lands.
UNDO_DELETE_SECONDS = 30.0
_purging: set[str] = set()
# Work that hasn't stopped by the end of Undo is asked again this often. A chat whose work still runs after that many
# tries (5 minutes, not counting the computer's sleep) comes back as an ordinary one: nothing goes on unseen.
STOP_AGAIN_SECONDS = 3.0
STOP_TRIES = 100
_stop_tries: dict[str, int] = {}
_stopping_again = False


# The unused space overwritten as soon as a chat is gone; more waits for the idle pass. A database up to the second
# size is rewritten there after a delete, which takes a second or two; a larger one isn't, only its unused pages are.
OVERWRITE_AT_ONCE_BYTES = 64 * 1024 ** 2
REWRITE_BYTES = 256 * 1024 ** 2
_overwrite_lock = threading.Lock()


def overwrite_deleted_chats(*, idle: bool = False, rewritten: bool = False) -> bool:
    """Take the words of deleted chats out of threads.db's unused space and its write-ahead log; True when done.

    A chat's rows are overwritten as they go; this is for the older copies its saves left behind. Outside the idle
    pass only a little space is done at once, and the log. No chat's rows are read, moved or changed here, so nothing
    is lost if Row-Bot stops in the middle; whatever it can't do waits for the next idle pass, as does a database
    that should have been *rewritten* just before and wasn't.
    """
    from contextlib import closing
    from row_bot import sqlite_cleanup, threads

    path = pathlib.Path(threads.DB_PATH)
    if not path.is_file() or not _overwrite_lock.acquire(blocking=False):
        return False
    try:
        with closing(sqlite3.connect(path, timeout=1)) as conn:
            deletes = conn.execute("PRAGMA user_version").fetchone()[0]
            if threads.overwritten_to_date(conn):
                return True
            space = idle or _sqlite_space_stats(path)["free_bytes"] <= OVERWRITE_AT_ONCE_BYTES
            if space:
                sqlite_cleanup.overwrite_free_pages(conn)
            sqlite_cleanup.empty_log(conn)
            if idle and (rewritten or path.stat().st_size > REWRITE_BYTES):
                conn.execute(f"PRAGMA application_id={deletes + 1}")
            return space
    except (OSError, sqlite3.Error) as error:
        logger.info("threads.db keeps words of deleted chats until the next idle pass (%s)", error)
        return False
    finally:
        _overwrite_lock.release()


def _chats_in_use() -> bool:
    """A chat is answering, a workflow is running or an approval waits: no time to rewrite their database."""
    from row_bot import tasks
    from row_bot.runtime.executions import generation_registry

    return bool(generation_registry.active() or tasks.get_running_tasks() or tasks.get_pending_approvals()
                or tasks.count_waiting_runs())


def _compact_chats() -> dict[str, Any]:
    """threads.db by the S5 rule; and whatever its free space, unless it is large, after a chat was deleted, which
    also clears the gaps between the rows. The first idle pass of 5.6 does it for the chats deleted before."""
    from contextlib import closing
    from row_bot import threads

    path = pathlib.Path(threads.DB_PATH)
    if _chats_in_use():
        return {"path": str(path), "compacted": False, "reason": "in_use"}  # The next idle pass does it.
    ratio = SQLITE_COMPACT_MIN_FREE_RATIO
    if path.is_file() and path.stat().st_size <= REWRITE_BYTES:
        with closing(sqlite3.connect(path, timeout=1)) as conn:
            if not threads.overwritten_to_date(conn):
                ratio = -1.0
    return compact_sqlite_database(path, min_free_ratio=ratio)


def _held_rows(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return [(str(row[0]), str(row[1])) for row in conn.execute(
        "SELECT thread_id, deleted_at FROM thread_meta WHERE COALESCE(deleted_at, '') <> ''")]


def _start_purge_timer(delay: float) -> None:
    timer = threading.Timer(delay, finish_held_deletions)
    timer.daemon = True
    timer.name = "row-bot-held-deletes"
    timer.start()


def start_purge_timer() -> None:
    """Remove what was deleted with Undo on offer (chats and projects) once Undo has ended, and overwrite its words."""
    _start_purge_timer(UNDO_DELETE_SECONDS + 1)


@_publishes_live("conversations", "runs", "approvals")
def hold_thread_deletion(*thread_ids: str) -> None:
    """Delete conversations now with Undo on offer (the caller has stopped their work)."""

    clean = [normalize_thread_id(thread_id) for thread_id in thread_ids]
    from contextlib import closing
    from datetime import timezone
    from row_bot import threads

    threads._ensure_thread_db()  # noqa: SLF001
    now = datetime.now(timezone.utc).isoformat()
    with _deletion_lock, closing(threads.open_to_write()) as conn, conn:
        held = conn.executemany("UPDATE thread_meta SET deleted_at=? WHERE thread_id=? AND COALESCE(deleted_at, '')=''",
                                [(now, thread_id) for thread_id in clean]).rowcount
    if held:
        _start_purge_timer(UNDO_DELETE_SECONDS + 1)


def _stop_work(thread_id: str) -> bool:
    """Ask the chat's turn and its helpers at work to stop; whether anything was running."""
    from row_bot import agent_orchestrator, agent_runner, agent_runs
    from row_bot.runtime.executions import generation_registry

    running = generation_registry.stop(thread_id, reason="delete")
    live = set(agent_runner.list_active_agent_run_ids())  # One marked stopped may still wait for its model.
    helpers = [str(run.get("id") or "") for run in agent_runs.list_agent_runs(parent_thread_id=thread_id, limit=500)
               if str(run.get("status") or "") in {"queued", "running", "stopping"} or str(run.get("id") or "") in live]
    if helpers:
        agent_orchestrator.stop_thread_work(thread_id)
        for run_id in helpers:
            agent_runner.stop_agent_run(run_id)
    return running or bool(helpers)


def _let_it_finish(thread_id: str) -> None:
    """Before the chat is closed: the turn that runs now may still save what it said."""
    from row_bot.runtime.executions import generation_registry

    if generation_registry.active(thread_id):
        with _deletion_lock:
            _ending.add(thread_id)


def end_and_hold(*thread_ids: str) -> None:
    """Delete conversations now with Undo on offer, whatever still runs in them (U194).

    They leave every list and take nothing new at once. Their work is asked to stop, and each is removed when Undo
    has ended and its work has stopped. Until then Undo brings back all of it: the words a stopped turn had said are
    kept, and so are the messages that waited, paused.
    """
    from row_bot.runtime import admissions

    clean = [normalize_thread_id(thread_id) for thread_id in thread_ids]
    for thread_id in clean:
        _let_it_finish(thread_id)
        admissions.close_admission(thread_id, keep_waiting=True)
        try:
            _stop_work(thread_id)
        except Exception:
            logger.warning("Work of the deleted conversation %s is asked to stop again later", thread_id, exc_info=True)
    hold_thread_deletion(*clean)


@_publishes_live("conversations", "runs", "approvals")
def restore_held_thread(thread_id: str) -> bool:
    """Undo a held delete; False once its removal has begun or it was never held."""

    clean = normalize_thread_id(thread_id)
    from contextlib import closing
    from row_bot import threads
    from row_bot.runtime import admissions

    with _deletion_lock:
        if clean in _purging or clean in _deleting_threads:
            return False
        if admissions.deletion_state(clean) not in {"active", "admission_closed", "stop_requested"}:
            return False  # Its removal has begun.
        with closing(threads.open_to_write()) as conn, conn:
            restored = conn.execute("UPDATE thread_meta SET deleted_at='' WHERE thread_id=? AND COALESCE(deleted_at, '')<>''",
                                    (clean,)).rowcount
        if restored:
            admissions.reopen_admission(clean)
            _ending.discard(clean)
            _stop_tries.pop(clean, None)
        return bool(restored)


def _give_back(thread_id: str) -> None:
    """The work of a deleted chat can't be stopped: it is an ordinary chat again, and the person is told why."""
    from contextlib import closing
    from row_bot import notifications, threads

    if not restore_held_thread(thread_id):
        return
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        name, kind = conn.execute("SELECT name, thread_type FROM thread_meta WHERE thread_id=?",
                                  (thread_id,)).fetchone() or ("", "")
    logger.warning("Conversation %s was not deleted: its work did not stop", thread_id)
    if kind in {"agent_child", "proactive"}:
        return  # Not in the person's lists; the sweep of such chats takes it later.
    name = " ".join(str(name or "").split())[:80] or "New conversation"
    notifications.notify("A chat wasn't deleted", f"“{name}” is back in your chats because its work didn't stop. "
                         "Restart Row-Bot to end it, then delete the chat again.",
                         toast_type="warning", conversation_id=thread_id)


def _stop_again_soon() -> None:
    """Look at the deleted chats whose work still runs again, once however many of them there are."""
    global _stopping_again
    with _deletion_lock:
        if _stopping_again:
            return
        _stopping_again = True
    _start_purge_timer(STOP_AGAIN_SECONDS)


def finish_held_deletions(*, now: datetime | None = None) -> int:
    """Remove every held conversation whose Undo window has ended; returns how many."""

    from contextlib import closing
    from datetime import timezone
    from row_bot import threads

    global _stopping_again
    threads._ensure_thread_db()  # noqa: SLF001
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=UNDO_DELETE_SECONDS)
    with _deletion_lock:
        _stopping_again = False
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        held = _held_rows(conn)
    removed = 0
    at_work: list[str] = []
    for thread_id, deleted_at in held:
        try:
            due = datetime.fromisoformat(deleted_at) <= cutoff
        except ValueError:
            due = True
        if not due:
            continue
        with _deletion_lock:
            if thread_id in _purging:
                continue
            with closing(sqlite3.connect(threads.DB_PATH)) as conn:
                if (thread_id, deleted_at) not in _held_rows(conn):
                    continue  # Undone meanwhile.
            _purging.add(thread_id)
        try:
            if not _stop_work(thread_id) and delete_thread(thread_id).deleted:
                removed += 1
                _stop_tries.pop(thread_id, None)
            else:
                at_work.append(thread_id)
        except Exception:
            logger.warning("A deleted conversation could not be removed yet: %s", thread_id, exc_info=True)
        finally:
            with _deletion_lock:
                _purging.discard(thread_id)
    for thread_id in at_work:
        _stop_tries[thread_id] = _stop_tries.get(thread_id, 0) + 1
        if _stop_tries[thread_id] >= STOP_TRIES:
            _give_back(thread_id)
        else:
            _stop_again_soon()
    overwrite_deleted_chats()
    from row_bot.chat_projects import finish_held_deletions as finish_held_projects

    finish_held_projects(now=now)
    return removed


def resume_held_deletions() -> None:
    """At start-up, finish (off the start-up path) the deletes held when the app last stopped.

    A chat closed for a delete that never held it, as before 5.6 when its work hadn't stopped yet (U194), was
    listed but couldn't be opened. Nothing of it was removed: it is an ordinary chat again. One whose removal had
    begun when the app stopped is removed.
    """

    from contextlib import closing
    from row_bot import threads
    from row_bot.runtime import admissions

    threads._ensure_thread_db()  # noqa: SLF001
    from row_bot.chat_projects import has_held

    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        held = _held_rows(conn)
        kept = {str(row[0]) for row in conn.execute("SELECT thread_id FROM thread_meta WHERE COALESCE(deleted_at, '')=''")}
    for thread_id, begun in admissions.closed_conversations().items():
        if thread_id in kept and begun:
            hold_thread_deletion(thread_id)
        elif thread_id in kept:
            admissions.reopen_admission(thread_id)
    if held or has_held():
        _start_purge_timer(UNDO_DELETE_SECONDS + 1)


def _thread_ids() -> set[str]:
    from row_bot.threads import _list_threads

    return {str(row[0]) for row in _list_threads(include_details=False)}


def _project_ids() -> set[str]:
    from row_bot.designer.storage import PROJECTS_DIR

    if not PROJECTS_DIR.exists():
        return set()
    # A malformed-but-present project is still an owner.  Keeping its history
    # and publication is safer than treating a load error as proof of orphaning.
    return {candidate.stem for candidate in PROJECTS_DIR.glob("*.json")}


def _historical_agent_child(row: tuple, *, now: datetime) -> bool:
    return _untouched_since(row, now - AGENT_CHILD_ORPHAN_GRACE)


def _untouched_since(row: tuple, cutoff: datetime) -> bool:
    """Created and last updated before *cutoff* (a ``_list_threads`` row); False when it can't be told."""
    timestamps = [str(row[index] or "") for index in (2, 3) if len(row) > index]
    parsed: list[datetime] = []
    for value in timestamps:
        if not value:
            continue
        try:
            candidate = datetime.fromisoformat(value)
            if candidate.tzinfo is not None and cutoff.tzinfo is None:
                candidate = candidate.replace(tzinfo=None)
            parsed.append(candidate)
        except (TypeError, ValueError):
            return False
    return bool(parsed) and max(parsed) <= cutoff


def _sweep_proactive_threads(rows: list[tuple], *, now: datetime) -> dict[str, int]:
    """Proactive Row-Bot's hidden preparation threads (``thread_type`` "proactive").

    Their drafts go first (``proactive.store.prune_drafts``: a week after the moment settled, or after an
    overnight draft no moment came for); then a thread no draft links to any more, untouched for that long,
    is deleted. A thread a draft still links to is never deleted, and nothing is when the drafts can't be read.
    """
    candidates = [str(row[0]) for row in rows if len(row) > 6 and str(row[6] or "") == "proactive"]
    stats = {"proactive_candidates": len(candidates), "proactive_deleted": 0, "proactive_failures": 0}
    if not candidates:
        return stats
    from row_bot.proactive import store

    if not store.exists():
        return stats
    try:
        store.prune_drafts(now.timestamp())
        linked = store.draft_threads()
    except sqlite3.Error:
        logger.info("Proactive drafts are unavailable; keeping its preparation threads", exc_info=True)
        return stats
    cutoff = now - timedelta(days=store.DRAFTS_KEPT_DAYS)
    by_id = {str(row[0]): row for row in rows}
    for thread_id in candidates:
        if thread_id in linked or not _untouched_since(by_id[thread_id], cutoff) \
                or _thread_has_active_producer(thread_id):
            continue
        try:
            result = delete_thread(thread_id)
            stats["proactive_deleted"] += int(bool(result.deleted))
            stats["proactive_failures"] += int(bool(result.warnings))
        except Exception:
            stats["proactive_failures"] += 1
            logger.warning("Could not remove a Proactive preparation thread %s", thread_id, exc_info=True)
    return stats


def _agent_child_ownership_states(
    thread_ids: Iterable[str],
) -> dict[str, str] | None:
    """Return owned/unknown/orphan states, or ``None`` when proof is unavailable."""

    candidates = sorted({str(thread_id or "").strip() for thread_id in thread_ids})
    candidates = [thread_id for thread_id in candidates if thread_id]
    if not candidates:
        return {}
    try:
        from row_bot.agent_runs import ensure_agent_run_schema
        from row_bot.tasks import _get_conn

        ensure_agent_run_schema()
        placeholders = ", ".join("?" for _ in candidates)
        conn = _get_conn()
        try:
            states = {thread_id: "orphan" for thread_id in candidates}
            run_rows = conn.execute(
                f"SELECT thread_id, parent_thread_id FROM agent_runs "
                f"WHERE thread_id IN ({placeholders}) "
                f"OR parent_thread_id IN ({placeholders})",
                [*candidates, *candidates],
            ).fetchall()
            for row in run_rows:
                for column in ("thread_id", "parent_thread_id"):
                    thread_id = str(row[column] or "")
                    if thread_id in states:
                        # Any raw row is ownership evidence, including a row
                        # whose other fields are too malformed to parse.
                        states[thread_id] = "owned"
            orchestration_rows = conn.execute(
                f"SELECT parent_thread_id FROM agent_orchestrations "
                f"WHERE parent_thread_id IN ({placeholders})",
                candidates,
            ).fetchall()
            for row in orchestration_rows:
                thread_id = str(row["parent_thread_id"] or "")
                if thread_id in states:
                    states[thread_id] = "owned"

            unknown_queries = (
                (
                    f"SELECT thread_id FROM agent_write_locks "
                    f"WHERE thread_id IN ({placeholders})",
                    candidates,
                    ("thread_id",),
                ),
                (
                    f"SELECT source_thread_id, parent_thread_id FROM approval_requests "
                    f"WHERE source_thread_id IN ({placeholders}) "
                    f"OR parent_thread_id IN ({placeholders})",
                    [*candidates, *candidates],
                    ("source_thread_id", "parent_thread_id"),
                ),
                (
                    f"SELECT thread_id FROM task_runs "
                    f"WHERE thread_id IN ({placeholders})",
                    candidates,
                    ("thread_id",),
                ),
                (
                    f"SELECT thread_id FROM channel_thread_refs "
                    f"WHERE thread_id IN ({placeholders})",
                    candidates,
                    ("thread_id",),
                ),
                (
                    f"SELECT thread_id FROM channel_thread_notifications "
                    f"WHERE thread_id IN ({placeholders})",
                    candidates,
                    ("thread_id",),
                ),
            )
            for sql, params, columns in unknown_queries:
                for row in conn.execute(sql, params).fetchall():
                    for column in columns:
                        thread_id = str(row[column] or "")
                        if thread_id in states and states[thread_id] == "orphan":
                            states[thread_id] = "unknown"
            return states
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        logger.info("Agent-child orphan ownership is unavailable; retaining candidates", exc_info=True)
        return None
    except Exception:
        logger.warning("Agent-child orphan ownership is malformed; retaining candidates", exc_info=True)
        return None


def _sweep_orphaned_agent_child_threads(
    rows: list[tuple],
    *,
    now: datetime,
) -> dict[str, int]:
    candidates = [
        row
        for row in rows
        if len(row) > 6 and str(row[6] or "") == "agent_child"
    ]
    stats = {
        "agent_child_candidates": len(candidates),
        "agent_child_deleted": 0,
        "agent_child_owned": 0,
        "agent_child_unknown": 0,
        "agent_child_recent": 0,
        "agent_child_failures": 0,
    }
    historical: list[str] = []
    for row in candidates:
        if _historical_agent_child(row, now=now):
            historical.append(str(row[0]))
        else:
            stats["agent_child_recent"] += 1
    ownership = _agent_child_ownership_states(historical)
    if ownership is None:
        stats["agent_child_unknown"] += len(historical)
        return stats

    for thread_id in historical:
        state = ownership.get(thread_id, "unknown")
        if state == "owned":
            stats["agent_child_owned"] += 1
            continue
        if state != "orphan" or _thread_has_active_producer(thread_id):
            stats["agent_child_unknown"] += 1
            continue
        # Confirm the empty ownership snapshot immediately before deletion.
        confirmation = _agent_child_ownership_states([thread_id])
        if confirmation is None or confirmation.get(thread_id) != "orphan":
            if confirmation and confirmation.get(thread_id) == "owned":
                stats["agent_child_owned"] += 1
            else:
                stats["agent_child_unknown"] += 1
            continue
        try:
            result = delete_thread(thread_id)
            if result.deleted:
                stats["agent_child_deleted"] += 1
            if result.warnings:
                stats["agent_child_failures"] += 1
        except Exception:
            stats["agent_child_failures"] += 1
            logger.warning("Could not repair orphan Agent child %s", thread_id, exc_info=True)
    return stats


def _remove_stale_temp_files(
    roots: Iterable[pathlib.Path],
    *,
    cutoff: datetime,
) -> int:
    removed = 0
    cutoff_ts = cutoff.timestamp()
    for root in roots:
        if not root.exists():
            continue
        for candidate in root.glob("*.tmp"):
            try:
                path = resolve_managed_path(root, candidate)
                if path.is_file() and path.stat().st_mtime < cutoff_ts:
                    path.unlink()
                    removed += 1
            except (OSError, ValueError):
                logger.debug("Skipping unsafe or busy temp file %s", candidate, exc_info=True)
    return removed


_DATA_DIR_LEFTOVERS = (
    # The launcher's splash and window markers, one per launch (and the window-mode chooser's, before 5.4).
    (re.compile(r"launcher-([0-9a-f]{32})-(?:splash\.ready|window\.ready|window-mode-chooser\.(?:ready|result))"),
     timedelta(minutes=10)),
    # Smart Skills activation writes through a temp file that a failed
    # replace used to leave behind.
    (re.compile(r"\.skills_activation\.[a-z0-9_]{8}\.json"), timedelta(hours=1)),
    # NamedTemporaryFile's default name, from settings writes cut short.
    (re.compile(r"tmp[a-z0-9_]{8}"), STALE_TEMP_FILE_AGE),
)


def hold_incognito_drafts() -> int:
    """How many incognito conversations still have unsent text here, waiting for one window to take it.

    Row-Bot 5.3 to 5.5 saved it with the conversation. The first run starts its 30 days, a later one deletes
    what nobody opened in time (``threads.waiting_draft``).
    """
    from row_bot import threads

    waiting = 0
    for thread_id in threads.held_draft_ids():
        try:
            waiting += threads.hold_draft_for_window(thread_id)
        except Exception:
            logger.warning("The unsent text of %s could not be checked", thread_id[:8], exc_info=True)
    return waiting


def sweep_data_dir_leftovers(
    data_dir: pathlib.Path,
    *,
    keep_launch: str = "",
    now: datetime | None = None,
) -> int:
    """Remove temp and splash files Row-Bot left in its data folder (B126).

    Only regular files directly in the folder whose whole name matches one
    of the patterns above, and old enough not to be in use, are removed;
    this launch's splash markers stay. Nothing else is ever touched.
    """
    moment = (now or datetime.now()).timestamp()
    removed = 0
    try:
        entries = list(pathlib.Path(data_dir).iterdir())
    except OSError:
        return 0
    for entry in entries:
        for pattern, age in _DATA_DIR_LEFTOVERS:
            match = pattern.fullmatch(entry.name)
            if not match:
                continue
            if match.groups() and match.group(1) == keep_launch:
                break
            try:
                if (
                    not entry.is_symlink()
                    and entry.is_file()
                    and entry.stat().st_mtime < moment - age.total_seconds()
                ):
                    entry.unlink()
                    removed += 1
            except OSError:
                logger.debug("Skipping busy leftover %s", entry.name, exc_info=True)
            break
    if removed:
        logger.info("Removed %d leftover temp and splash files from the data folder", removed)
    return removed


def _sweep_orphaned_learning_threads(owners: set[str], *, older_than: float) -> int:
    """Learning data of conversations that are gone (a deletion whose Learning step
    failed). Only when Learning has a store; nothing is imported otherwise."""

    from row_bot import learning

    if not learning.store_exists():
        return 0
    from row_bot.learning.store import LearningStore

    purged = LearningStore().purge_missing_threads(owners, older_than=older_than)
    if purged:
        from row_bot.data_paths import get_row_bot_data_dir

        runs = get_row_bot_data_dir(create=False) / "learning_models" / "runs"
        if runs.is_dir():
            from row_bot.learning.training.dataset import read_manifest

            gone = set()
            for entry in runs.iterdir():
                manifest = read_manifest(entry / "data") or {}
                gone.update(str(item) for item in manifest.get("conversations") or () if str(item) not in owners)
            if gone:
                _forget_in_training_runs(sorted(gone))
    return purged


def sweep_orphaned_thread_artifacts(
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    """Remove only unambiguous Row-Bot-owned orphan artifacts."""

    from row_bot import threads
    from row_bot.designer.history import HISTORY_DIR
    from row_bot.designer.publish import PUBLISHED_DIR
    from row_bot.designer.storage import PROJECTS_DIR
    from row_bot.developer.sandbox_runtime import SANDBOX_ROOT
    from row_bot.developer.storage import DEVELOPER_DIR
    from row_bot.developer.todos import TODOS_DIR, _todo_path

    maintenance_now = now or datetime.now()
    from row_bot.threads import _list_threads

    thread_rows = _list_threads(include_details=True)
    owners = {str(row[0]) for row in thread_rows}
    projects = _project_ids()
    stats = {
        "media_dirs": 0,
        "thread_ui_files": 0,
        "developer_todos": 0,
        "designer_history": 0,
        "designer_published": 0,
        "pending_changes": 0,
        "temp_files": 0,
    }
    stats.update(
        _sweep_orphaned_agent_child_threads(
            thread_rows,
            now=maintenance_now,
        )
    )
    stats.update(_sweep_proactive_threads(thread_rows, now=maintenance_now))

    if threads._MEDIA_DIR.exists():  # noqa: SLF001
        for child in list(threads._MEDIA_DIR.iterdir()):  # noqa: SLF001
            if child.name in owners:
                continue
            try:
                path = resolve_managed_path(threads._MEDIA_DIR, child)  # noqa: SLF001
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
                stats["media_dirs"] += 1
            except (OSError, ValueError):
                logger.warning("Could not remove orphan media path %s", child, exc_info=True)

    suffixes = (".media.json", ".images.json", ".draft.json", ".answers.json")
    if threads._THREAD_UI_DIR.exists():  # noqa: SLF001
        for candidate in list(threads._THREAD_UI_DIR.iterdir()):  # noqa: SLF001
            matched = next((suffix for suffix in suffixes if candidate.name.endswith(suffix)), "")
            if not matched or candidate.name[: -len(matched)] in owners:
                continue
            try:
                resolve_managed_path(threads._THREAD_UI_DIR, candidate).unlink()  # noqa: SLF001
                stats["thread_ui_files"] += 1
            except (OSError, ValueError):
                logger.warning("Could not remove orphan thread UI file %s", candidate, exc_info=True)

    if TODOS_DIR.exists():
        owned_todo_stems = {_todo_path(thread_id).stem for thread_id in owners}
        for candidate in list(TODOS_DIR.glob("*.json")):
            if candidate.stem in owned_todo_stems:
                continue
            try:
                resolve_managed_path(TODOS_DIR, candidate).unlink()
                stats["developer_todos"] += 1
            except (OSError, ValueError):
                logger.warning("Could not remove orphan Developer todo %s", candidate, exc_info=True)

    if HISTORY_DIR.exists():
        for child in list(HISTORY_DIR.iterdir()):
            if child.name in projects:
                continue
            try:
                path = resolve_managed_path(HISTORY_DIR, child)
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
                stats["designer_history"] += 1
            except (OSError, ValueError):
                logger.warning("Could not remove orphan Designer history %s", child, exc_info=True)

    if PUBLISHED_DIR.exists():
        for candidate in list(PUBLISHED_DIR.glob("*.html")):
            if candidate.stem in projects:
                continue
            try:
                resolve_managed_path(PUBLISHED_DIR, candidate).unlink()
                stats["designer_published"] += 1
            except (OSError, ValueError):
                logger.warning("Could not remove orphan published design %s", candidate, exc_info=True)

    try:
        from row_bot.developer.sandbox_runtime import cleanup_orphaned_imported_changes

        stats["pending_changes"] = cleanup_orphaned_imported_changes(owners)
    except Exception:
        logger.debug("Could not clean imported sandbox orphans", exc_info=True)

    cutoff = maintenance_now - STALE_TEMP_FILE_AGE
    try:
        stats["learning_threads"] = _sweep_orphaned_learning_threads(owners, older_than=cutoff.timestamp())
    except Exception:
        logger.warning("Could not clean Learning data of deleted conversations", exc_info=True)
    from row_bot.google_content import keep_within_retention

    stats["google_data"] = sum(keep_within_retention().values())  # Google's IDs and metadata: 30 days (A1)
    try:
        from row_bot.tool_outputs import sweep_orphaned_outputs

        stats["tool_outputs"] = sweep_orphaned_outputs(owners, older_than=cutoff.timestamp())
    except Exception:
        logger.debug("Could not clean orphaned tool outputs", exc_info=True)
    try:
        from row_bot.recordings import sweep_orphaned

        stats["recordings"] = sweep_orphaned(owners, older_than=cutoff.timestamp())
    except Exception:
        logger.warning("Could not clean recordings of deleted conversations", exc_info=True)
    stats["temp_files"] = _remove_stale_temp_files(
        (
            PROJECTS_DIR,
            DEVELOPER_DIR,
            TODOS_DIR,
            SANDBOX_ROOT,
        ),
        cutoff=cutoff,
    )
    return stats


def prune_checkpoints_while_busy() -> dict[str, int] | None:
    """Hourly, busy or not: the old checkpoints of chats quiet for half an hour (I32).

    A long workflow chat saves its whole history at each step (34 MB a step for the owner's
    883-message chat), and the idle maintenance waits while workflows keep the app busy, so
    threads.db grew 16 GB in four hours. Pruning deletes in small batches, so it never holds
    the write lock long, and skips every chat in use. None while the idle maintenance runs.
    """
    if not _maintenance_lock.acquire(blocking=False):
        return None
    try:
        from row_bot import threads

        return threads.cleanup_old_checkpoints()
    finally:
        _maintenance_lock.release()


def run_idle_maintenance() -> dict[str, Any]:
    """Run checkpoint pruning, safe orphan repair, and thresholded compaction."""

    if not _maintenance_lock.acquire(blocking=False):
        return {"skipped": "already_running"}
    try:
        from row_bot import tasks, threads

        finish_held_deletions()  # Any a busy conversation held back.
        checkpoint_stats = threads.cleanup_old_checkpoints()
        orphan_stats = sweep_orphaned_thread_artifacts()
        compaction = []
        checkpointer_lock = getattr(threads.checkpointer, "lock", None)
        if checkpointer_lock is None:
            compaction.append(_compact_chats())
            trim_sqlite_wal(threads.DB_PATH)
        else:
            with checkpointer_lock:
                compaction.append(_compact_chats())
                trim_sqlite_wal(threads.DB_PATH)
        overwrite_deleted_chats(idle=True, rewritten=bool(compaction[0]["compacted"]))
        compaction.append(compact_sqlite_database(tasks._DB_PATH))  # noqa: SLF001
        from row_bot.data_paths import get_activity_db_path, get_memory_db_path, get_usage_db_path

        for path in (get_memory_db_path(create_parent=False), get_activity_db_path(create_parent=False),
                     get_usage_db_path(create_parent=False)):
            compaction.append(compact_sqlite_database(path))  # Busy: it waits for the next idle pass.
        usage_pruned = 0
        try:
            from row_bot.providers.usage_ledger import prune_usage

            usage_pruned = prune_usage()
        except Exception:
            logger.debug("Usage ledger pruning skipped", exc_info=True)
        activity_pruned = 0
        try:
            from row_bot.activity_log import prune

            activity_pruned = prune()
        except Exception:
            logger.debug("Activity log pruning skipped", exc_info=True)
        leftovers: dict[str, int] = {}
        try:
            from row_bot.storage_cleanup import clean_up

            leftovers = clean_up()  # Row-Bot's own leftovers and idle sandboxes, by one rule (S4)
        except Exception:
            logger.warning("Cleaning up Row-Bot's leftovers skipped", exc_info=True)
        moved_leftovers = 0
        try:
            from row_bot.downloads_location import remove_leftovers

            moved_leftovers = remove_leftovers()  # old copies a models-and-runtimes move found in use
        except Exception:
            logger.debug("Removing a move's old copies skipped", exc_info=True)
        logger.info(
            "Idle conversation maintenance checkpoints=%s orphans=%s compaction=%s usage_pruned=%s "
            "activity_pruned=%s",
            checkpoint_stats,
            orphan_stats,
            [item.get("reason") for item in compaction],
            usage_pruned,
            activity_pruned,
        )
        return {
            "checkpoints": checkpoint_stats,
            "orphans": orphan_stats,
            "compaction": compaction,
            "usage_pruned": usage_pruned,
            "activity_pruned": activity_pruned,
            "moved_leftovers": moved_leftovers,
            "leftovers": leftovers,
        }
    finally:
        _maintenance_lock.release()
