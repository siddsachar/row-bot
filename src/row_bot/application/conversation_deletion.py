"""Deleting a chat, or a project with its chats, while something still works in it (U194).

The work stops first, while the chat is still an ordinary one, so that what an answer had said so far is saved. Only
then is the chat closed and deleted, with Undo. Work that doesn't stop in time leaves everything as it was. Until the
chat is closed nothing about the delete is saved, so a crash before that leaves an ordinary chat too.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from row_bot.runtime import admissions

_LOG = logging.getLogger(__name__)

STOP_SECONDS = 10.0


def at_work(conversation_id: str) -> bool:
    """A turn, a workflow or a helper of the chat is still going."""
    from row_bot.thread_cleanup import _thread_has_active_producer

    return _thread_has_active_producer(conversation_id)


def _ask_to_stop(service: Any, conversation_id: str) -> None:
    from row_bot import agent_runner, agent_runs, tasks

    service.registry.stop(conversation_id, reason="delete")
    service.stop_conversation(conversation_id)  # As the person's Stop: its waiting messages are paused with it.
    tasks.stop_task(conversation_id)
    runs = agent_runs.list_agent_runs(parent_thread_id=conversation_id, limit=500)
    own = agent_runs.get_agent_run_for_thread(conversation_id)
    live = set(agent_runner.list_active_agent_run_ids())
    for run in [*runs, *([own] if own else [])]:
        if str(run.get("status") or "") not in agent_runs.TERMINAL_STATUSES or str(run.get("id") or "") in live:
            agent_runner.stop_agent_run(str(run["id"]))


@contextmanager
def stopped_first(service: Any, *conversation_ids: str) -> Iterator[None]:
    """Stop the chats' work and wait for that, at most ``STOP_SECONDS`` in all. Inside, nothing new starts in them;
    the caller looks at ``at_work`` once more under the command lock. Never called with that lock held: a turn needs
    it to end."""
    with admissions.nothing_starts(*conversation_ids):
        working = [conversation_id for conversation_id in conversation_ids if at_work(conversation_id)]
        for conversation_id in working:
            try:
                _ask_to_stop(service, conversation_id)
            except Exception:
                _LOG.warning("Work in %s could not be asked to stop", conversation_id, exc_info=True)
        until = time.monotonic() + STOP_SECONDS
        while any(at_work(conversation_id) for conversation_id in working) and time.monotonic() < until:
            time.sleep(0.05)
        yield


def delete_now(conversation_id: str, *, undo: bool) -> dict[str, Any]:
    """Delete a chat in which nothing works any more; one still at work stays an ordinary chat."""
    from row_bot.thread_cleanup import delete_or_keep, hold_thread_deletion, start_purge_timer

    if at_work(conversation_id):
        return {"conversation_id": conversation_id, "status": "DeleteBlocked"}
    if undo:
        admissions.close_admission(conversation_id, keep_waiting=True)
        hold_thread_deletion(conversation_id)
        return {"conversation_id": conversation_id, "status": "DeleteCompleted"}
    result = delete_or_keep(conversation_id)
    start_purge_timer()  # Once more: it also overwrites what the chat's saves left in the file.
    if result.deleted:
        from row_bot import waiting_changes
        from row_bot.application import approval_grants

        approval_grants.end_chat(conversation_id)
        waiting_changes.end_chat(conversation_id)
    return {
        "conversation_id": conversation_id,
        "status": "DeleteCompleted" if result.deleted else "DeleteBlocked",
        "deletion_warnings": list(result.warnings),
        "retained_developer_work": bool(result.retained_worktree_path or result.retained_sandbox),
    }


def execute_delete(service: Any, command: dict, target: str, *, owner_id: str, key: str,
                   validate: Callable[[], None]) -> dict[str, Any]:
    """The ``conversation.delete`` command. It is claimed before the wait, so a page that lost its connection
    meanwhile can ask what became of it."""
    from row_bot.application.client_platform import _COMMAND_LOCK, ClientPlatformError, MovedOn

    claimed = False
    try:
        with _COMMAND_LOCK:
            validate()
            replay = admissions.claim_command(owner_id, key, command, target)
            if replay is not None:
                return replay
            claimed = True
            validate()
            revision = str(service._metadata(target)["client_revision"])
            if str(command.get("expected_revision")) != revision:
                raise MovedOn("revision_conflict", revision)
        # From here its revision may move: the turn that ends moves it.
        with stopped_first(service, target), _COMMAND_LOCK:
            validate()
            service._metadata(target)
            result = delete_now(target, undo=bool((command.get("payload") or {}).get("undo")))
            result["command_id"] = command["command_id"]
            admissions.complete_command(owner_id, key, result)
            return result
    except admissions.AdmissionError as exc:
        if claimed:
            admissions.reject_command(owner_id, key, str(exc), exc.current_revision)
        raise ClientPlatformError(str(exc), exc.current_revision) from exc
    except ClientPlatformError as exc:
        if claimed and exc.code != "checkpoint_unavailable":
            admissions.reject_command(owner_id, key, exc.code, exc.current_revision,
                                      wrote_nothing=isinstance(exc, MovedOn))
        raise
