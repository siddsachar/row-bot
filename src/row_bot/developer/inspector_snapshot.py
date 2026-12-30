from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import logging
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from row_bot.developer.change_ledger import ChangeSet
from row_bot.developer.devcontainer import DevcontainerInfo
from row_bot.developer.review import ChangedFile, DiffStats
from row_bot.developer.runtime import CommandSpec
from row_bot.developer.sandbox_runtime import SandboxPendingChange, SandboxProbe, SandboxStatus
from row_bot.developer.state import DeveloperTodo, DeveloperWorkspace

if TYPE_CHECKING:
    from row_bot.developer.project_notes import NoteFile

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class InspectorSnapshot:
    workspace_id: str
    thread_id: str | None
    version: int
    created_at: float
    workspace: DeveloperWorkspace
    git_summary: dict[str, Any]
    todos: list[DeveloperTodo]
    changed_files: list[ChangedFile]
    diff_stats: DiffStats | None
    agent_changes: list[ChangeSet]
    command_specs: list[CommandSpec]
    devcontainer: DevcontainerInfo
    sandbox_probe: SandboxProbe
    sandbox_status: SandboxStatus | None
    sandbox_pending_changes: list[SandboxPendingChange]
    # The folder's project notes: names, states and sizes; their text never leaves the prompt (B2).
    project_notes: tuple[NoteFile, ...] = ()
    error: str = ""
    fingerprint: str = ""
    # The workspace's change count when the collection began: an older count means a tool changed it since.
    changes_seen: int = 0


@dataclass
class _RefreshState:
    task: asyncio.Task | None = None
    pending: bool = False
    last_requested_at: float = 0.0
    error: str = ""


_snapshots: dict[tuple[str, str | None], InspectorSnapshot] = {}
_states: dict[tuple[str, str | None], _RefreshState] = {}
_version = 0
_changes: dict[str, int] = {}
_change_counter = itertools.count(1)


def get_snapshot(workspace_id: str, thread_id: str | None) -> InspectorSnapshot | None:
    return _snapshots.get((workspace_id, thread_id))


def invalidate_workspace_snapshots(workspace_id: str) -> None:
    """Mark every conversation's cached snapshot of one workspace out of date, so the next Inspector read scans
    it again: an agent changed its branch or files, and the card kept "main · 0 changed" (B302).

    The snapshots stay readable meanwhile: dropping them made a read already under way, or the Changes
    pages of the revision the client holds, answer 503 inspector_unavailable. Tools call this from worker
    threads; the counter's next() is atomic."""
    _changes[workspace_id] = next(_change_counter)


def snapshot_is_current(snapshot: InspectorSnapshot) -> bool:
    """False once a tool changed the workspace after this snapshot's collection began."""
    return snapshot.changes_seen == _changes.get(snapshot.workspace_id, 0)


def _collect(workspace_id: str, thread_id: str | None, changes_seen: int) -> InspectorSnapshot:
    return replace(_collect_snapshot_sync(workspace_id, thread_id), changes_seen=changes_seen)


def clear_thread_snapshots(thread_id: str) -> int:
    """Drop cached Inspector snapshots and pending refreshes for one thread."""

    clean = str(thread_id or "").strip()
    if not clean:
        return 0
    keys = {key for key in (*_snapshots.keys(), *_states.keys()) if key[1] == clean}
    for key in keys:
        _snapshots.pop(key, None)
        state = _states.pop(key, None)
        if state is not None and state.task is not None and not state.task.done():
            state.task.cancel()
    return len(keys)


def request_snapshot_refresh(
    workspace_id: str,
    thread_id: str | None,
    *,
    reason: str = "manual",
    debounce: float = 0.35,
) -> None:
    """Refresh Developer Inspector data in the background.

    This module intentionally has no UI imports. Callers can request a refresh
    freely from streaming/tool events; the active UI only observes snapshot
    version changes and never performs git/file scans directly.
    """

    if not workspace_id:
        return
    key = (workspace_id, thread_id)
    state = _states.setdefault(key, _RefreshState())
    state.last_requested_at = time.time()
    if state.task and not state.task.done():
        state.pending = True
        return

    async def _runner() -> None:
        try:
            while _states.get(key) is state:
                await asyncio.sleep(max(0.0, debounce))
                state.pending = False
                started = time.perf_counter()
                snapshot = await asyncio.to_thread(_collect, workspace_id, thread_id, _changes.get(workspace_id, 0))
                # Clearing a conversation invalidates an in-flight collection even
                # when its thread cannot be interrupted during a filesystem read.
                if _states.get(key) is not state:
                    return
                _store_snapshot(snapshot)
                state.error = ""
                elapsed = time.perf_counter() - started
                if elapsed > 0.75:
                    logger.info("perf: developer inspector snapshot refreshed in %.3fs", elapsed)
                if not state.pending:
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            # Keep the last confirmed snapshot. The next request can retry.
            state.error = "inspector_refresh_failed"
            logger.warning("Developer inspector snapshot refresh failed", exc_info=True)
        finally:
            if _states.get(key) is state:
                state.task = None

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # Supported synchronous callers during startup have no event loop.
        _store_snapshot(_collect(workspace_id, thread_id, _changes.get(workspace_id, 0)))
    else:
        state.task = loop.create_task(_runner(), name="developer inspector snapshot")


def get_snapshot_refresh_error(workspace_id: str, thread_id: str | None) -> str:
    """Return a safe refresh error without exposing filesystem exception details."""
    state = _states.get((workspace_id, thread_id))
    return state.error if state else ""


async def wait_for_snapshot_refresh(workspace_id: str, thread_id: str | None) -> InspectorSnapshot | None:
    """Observe the existing coalesced refresh; cancelling a reader keeps it alive."""
    state = _states.get((workspace_id, thread_id))
    if state is not None and state.task is not None:
        await asyncio.shield(state.task)
    return get_snapshot(workspace_id, thread_id)


async def shutdown_snapshot_refreshes() -> None:
    """Invalidate pending collections and release owned scheduler tasks."""

    tasks = [state.task for state in _states.values() if state.task is not None]
    _states.clear()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def update_snapshot_approval_mode(
    workspace_id: str,
    thread_id: str | None,
    approval_mode: str,
) -> None:
    """Patch the cached snapshot immediately after a local approval-mode change."""

    key = (workspace_id, thread_id)
    snapshot = _snapshots.get(key)
    if snapshot is None:
        return
    workspace = replace(snapshot.workspace, approval_mode=approval_mode)  # type: ignore[arg-type]
    _store_snapshot(replace(snapshot, workspace=workspace, created_at=time.time()))


def refresh_snapshot_for_tests(workspace_id: str, thread_id: str | None) -> InspectorSnapshot:
    snapshot = _collect(workspace_id, thread_id, _changes.get(workspace_id, 0))
    _store_snapshot(snapshot)
    stored = get_snapshot(workspace_id, thread_id)
    assert stored is not None
    return stored


def _store_snapshot(snapshot: InspectorSnapshot) -> None:
    global _version
    snapshot = replace(snapshot, fingerprint=snapshot.fingerprint or _fingerprint_snapshot(snapshot))
    previous = _snapshots.get((snapshot.workspace_id, snapshot.thread_id))
    if previous is not None and previous.fingerprint == snapshot.fingerprint:
        if previous.changes_seen != snapshot.changes_seen:
            # Nothing the Inspector shows changed: the same revision, now current again.
            _snapshots[(snapshot.workspace_id, snapshot.thread_id)] = replace(
                previous, changes_seen=snapshot.changes_seen)
        return
    _version += 1
    _snapshots[(snapshot.workspace_id, snapshot.thread_id)] = replace(snapshot, version=_version)


def _branch_pull_request(snapshot: InspectorSnapshot) -> dict | None:
    from row_bot.developer.github import branch_pull_request

    branch = str((snapshot.git_summary or {}).get("branch") or "")
    return branch_pull_request(snapshot.workspace_id, branch) if branch else None


def _fingerprint_snapshot(snapshot: InspectorSnapshot) -> str:
    payload = {
        "workspace": {
            "id": snapshot.workspace.id,
            "name": snapshot.workspace.name,
            "path": snapshot.workspace.path,
            "repo_url": snapshot.workspace.repo_url,
            "approval_mode": snapshot.workspace.approval_mode,
            "execution_mode": snapshot.workspace.execution_mode,
            "sandbox_network": snapshot.workspace.sandbox_network,
            "sandbox_image": snapshot.workspace.sandbox_image,
            "sandbox_env_allowlist": snapshot.workspace.sandbox_env_allowlist,
            "trusted": snapshot.workspace.trusted,
            "hidden": snapshot.workspace.hidden,
        },
        "git": snapshot.git_summary,
        # A pull request the branch opened changes what the Git tab shows (B336).
        "pull_request": _branch_pull_request(snapshot),
        "todos": [
            {
                "id": todo.id,
                "label": todo.label,
                "status": todo.status,
                "detail": todo.detail,
                "reference": todo.reference,
            }
            for todo in snapshot.todos
        ],
        "changed": [
            {
                "path": item.path,
                "status": item.status,
                "additions": item.additions,
                "deletions": item.deletions,
            }
            for item in snapshot.changed_files
        ],
        "diff_stats": {
            "files": snapshot.diff_stats.files,
            "additions": snapshot.diff_stats.additions,
            "deletions": snapshot.diff_stats.deletions,
        }
        if snapshot.diff_stats
        else None,
        "agent_changes": [
            {
                "id": change.id,
                "summary": change.summary,
                "reverted": change.reverted,
                "reviewed": change.reviewed,
                "files": [(file.path, file.action, file.before_hash, file.after_hash) for file in change.files],
            }
            for change in snapshot.agent_changes
        ],
        "commands": [(spec.label, spec.command, spec.kind) for spec in snapshot.command_specs],
        "devcontainer": {
            "present": snapshot.devcontainer.present,
            "path": snapshot.devcontainer.path,
            "name": snapshot.devcontainer.name,
            "image": snapshot.devcontainer.image,
            "dockerfile": snapshot.devcontainer.dockerfile,
            "message": snapshot.devcontainer.message,
        },
        "sandbox_probe": {
            "available": snapshot.sandbox_probe.available,
            "binary": snapshot.sandbox_probe.binary,
            "version": snapshot.sandbox_probe.version,
            "message": snapshot.sandbox_probe.message,
        },
        "sandbox_status": {
            "available": snapshot.sandbox_status.available,
            "container_name": snapshot.sandbox_status.container_name,
            "running": snapshot.sandbox_status.running,
            "exists": snapshot.sandbox_status.exists,
            "image": snapshot.sandbox_status.image,
            "network": snapshot.sandbox_status.network,
            "shadow_workspace": snapshot.sandbox_status.shadow_workspace,
            "message": snapshot.sandbox_status.message,
            "processes": [(p.pid, p.command, p.log_path) for p in snapshot.sandbox_status.processes],
        }
        if snapshot.sandbox_status
        else None,
        "sandbox_pending": [
            {
                "id": item.id,
                "workspace_id": item.workspace_id,
                "thread_id": item.thread_id,
                "command": item.command,
                "files": item.files,
                "created_at": item.created_at,
                "imported": item.imported,
            }
            for item in snapshot.sandbox_pending_changes
        ],
        "project_notes": [(item.path, item.state, item.characters, item.used_characters)
                          for item in snapshot.project_notes],
        "error": snapshot.error,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True, default=str)
    return hashlib.sha1(encoded.encode("utf-8")).hexdigest()


def _inspector_change_sets(workspace_id: str, thread_id: str | None) -> list[ChangeSet]:
    from row_bot.developer.change_ledger import list_change_sets
    from row_bot.runtime import admissions
    rows = list_change_sets(workspace_id=workspace_id, thread_id=thread_id or "", include_reverted=True)
    retained = []
    for change in rows:
        if not change.reverted:
            retained.append(change)
        elif change.undo_command_id:
            metadata = admissions.read_command_metadata("developer-undo:" + change.thread_id, change.undo_command_id)
            if (metadata and metadata["type"] == "workspace.undo.retained"
                    and metadata["target"] == "workspace-undo:" + workspace_id + ":" + change.id
                    and metadata["status"] not in {"completed", "rejected"}):
                retained.append(change)
    return retained


def _collect_snapshot_sync(workspace_id: str, thread_id: str | None) -> InspectorSnapshot:
    from pathlib import Path

    from row_bot.developer.devcontainer import detect_devcontainer
    from row_bot.developer.project_notes import read_project_notes
    from row_bot.developer.review import list_changed_files
    from row_bot.developer.runtime import detect_project_commands
    from row_bot.developer.sandbox_runtime import SandboxStatus, detect_container_runtime, get_docker_sandbox_status, list_pending_changes
    from row_bot.developer.storage import detect_git_summary, get_workspace
    from row_bot.developer.todos import list_todos

    workspace = get_workspace(workspace_id)
    if workspace is None:
        raise ValueError(f"Developer workspace not found: {workspace_id}")
    if thread_id:
        try:
            from row_bot.threads import _get_thread_approval_mode

            workspace = replace(workspace, approval_mode=_get_thread_approval_mode(thread_id))  # type: ignore[arg-type]
        except Exception:
            logger.debug("Developer snapshot approval-mode lookup failed", exc_info=True)
    error = ""
    try:
        git_summary = detect_git_summary(workspace.path)
    except Exception as exc:
        git_summary = {"is_git": False, "error": str(exc)}
        error = str(exc)
    try:
        changed_files = list_changed_files(workspace.path) if git_summary.get("is_git") else []
    except Exception as exc:
        logger.debug("Developer snapshot changed-file scan failed", exc_info=True)
        changed_files = []
        error = error or str(exc)
    diff_stats = (
        DiffStats(
            files=len(changed_files),
            additions=sum(item.additions for item in changed_files),
            deletions=sum(item.deletions for item in changed_files),
        )
        if git_summary.get("is_git")
        else None
    )
    try:
        command_specs = detect_project_commands(workspace.path)
    except Exception:
        logger.debug("Developer snapshot command detection failed", exc_info=True)
        command_specs = []
    try:
        devcontainer = detect_devcontainer(workspace.path, check_docker=False)
    except Exception as exc:
        logger.debug("Developer snapshot devcontainer detection failed", exc_info=True)
        from row_bot.developer.devcontainer import DevcontainerInfo

        devcontainer = DevcontainerInfo(present=False, message=str(exc))
    if workspace.execution_mode == "docker":
        try:
            sandbox_probe = detect_container_runtime()
        except Exception as exc:
            sandbox_probe = SandboxProbe(False, message=str(exc))
        try:
            sandbox_status = get_docker_sandbox_status(workspace)
        except Exception as exc:
            sandbox_status = SandboxStatus(
                available=False,
                image=workspace.sandbox_image,
                network=workspace.sandbox_network,
                message=str(exc),
            )
    else:
        sandbox_probe = SandboxProbe(False, message="Commands don't run in a container.")
        sandbox_status = None
    try:
        sandbox_pending_changes = list_pending_changes(workspace_id=workspace.id, thread_id=thread_id)
    except Exception:
        logger.debug("Developer snapshot sandbox pending scan failed", exc_info=True)
        sandbox_pending_changes = []
    return InspectorSnapshot(
        workspace_id=workspace_id,
        thread_id=thread_id,
        version=0,
        created_at=time.time(),
        workspace=workspace,
        git_summary=git_summary,
        todos=list_todos(thread_id),
        changed_files=changed_files,
        diff_stats=diff_stats,
        agent_changes=_inspector_change_sets(workspace.id, thread_id),
        command_specs=command_specs,
        devcontainer=devcontainer,
        sandbox_probe=sandbox_probe,
        sandbox_status=sandbox_status,
        sandbox_pending_changes=sandbox_pending_changes,
        project_notes=read_project_notes(Path(workspace.path)).files,
        error=error,
    )
