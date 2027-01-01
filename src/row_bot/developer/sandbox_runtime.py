from __future__ import annotations

import dataclasses
import difflib
import hashlib
import json
import logging
import os
import pathlib
import shlex
import shutil
import stat
import subprocess
import tempfile
import time
import threading
import uuid
from functools import wraps
from dataclasses import dataclass, field
from datetime import datetime

from row_bot import file_replace, text_files
from row_bot.cancellation import current_cancellation_scope
from row_bot.developer import container_files, sandbox_egress
from row_bot.developer.executables import resolve_docker, resolve_podman
from row_bot.developer.state import DeveloperWorkspace
from row_bot.developer.storage import DEVELOPER_DIR
from row_bot.runtime_paths import is_containerized_runtime

logger = logging.getLogger(__name__)


SANDBOX_ROOT = DEVELOPER_DIR / "sandboxes"
PENDING_CHANGES_PATH = SANDBOX_ROOT / "pending_changes.json"
# One file for every code folder, with the patches of the changes already imported too.
PENDING_CHANGES_BYTES = 64 * 1024 * 1024
_PENDING_LOCK = threading.RLock()


def _pending_mutation(function):
    @wraps(function)
    def guarded(*args, **kwargs):
        with _PENDING_LOCK:
            _load_client_pending()
            return function(*args, **kwargs)
    return guarded


def _load_client_pending() -> dict:
    if not PENDING_CHANGES_PATH.exists():
        return {"changes": []}
    if PENDING_CHANGES_PATH.stat().st_size > PENDING_CHANGES_BYTES:
        raise ValueError("sandbox_history_unavailable")
    try:
        value = json.loads(PENDING_CHANGES_PATH.read_text(encoding="utf-8"))
        if type(value) is not dict or type(value.get("changes")) is not list or any(type(item) is not dict for item in value["changes"]):
            raise ValueError
        return value
    except (ValueError, TypeError, OSError):
        raise ValueError("sandbox_history_unavailable") from None


def validate_client_pending() -> None:
    with _PENDING_LOCK:
        _load_client_pending()


def prepared_shadow_workspace(workspace: DeveloperWorkspace) -> pathlib.Path:
    from row_bot.developer.review import scoped_workspace_path
    shadow = sandbox_shadow_path(workspace.id)
    _check_shadow_start(shadow)
    try:
        scoped_workspace_path(SANDBOX_ROOT, shadow.relative_to(SANDBOX_ROOT).as_posix())
        if not shadow.is_dir():
            raise ValueError
        return shadow
    except (OSError, ValueError):
        raise ValueError("sandbox_unprepared") from None

SESSIONS_PATH = SANDBOX_ROOT / "sessions.json"
_TEXT_LIMIT = 1_000_000
# The before/after copies a pending change keeps so it can be carried over (B334).
_CARRY_TEXT_LIMIT = 512 * 1024
_COPY_SKIP_DIRS = {
    ".row-bot-edit-recovery",
    # The packages Prepare sandbox installs (F18): only ever in the sandbox's copy.
    ".row-bot-sandbox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "env",
    "node_modules",
    "venv",
}
_SNAPSHOT_SKIP_DIRS = _COPY_SKIP_DIRS | {".git", ".hg", ".svn"}
# Every sandbox command sees the Python packages Prepare sandbox installed (F18).
SANDBOX_ENV = {"PYTHONUSERBASE": "/workspace/.row-bot-sandbox/python"}


def sandbox_env_args() -> list[str]:
    """``-e NAME=value`` for each of the sandbox's own variables, for docker run and exec."""
    args: list[str] = []
    for name, value in SANDBOX_ENV.items():
        args.extend(["-e", f"{name}={value}"])
    return args


OFFICIAL_CONTAINER_SANDBOX_UNAVAILABLE = (
    "Running Developer commands in a container is not available inside the Row-Bot application "
    "container. Run Row-Bot on the host to use containers, or use Local mode "
    "with an explicitly mounted workspace."
)


@dataclass(frozen=True)
class SandboxProbe:
    available: bool
    binary: str = ""
    version: str = ""
    message: str = ""


@dataclass(frozen=True)
class SandboxProcessInfo:
    pid: int
    command: str
    log_path: str = ""
    started_at: str = ""

    def to_dict(self) -> dict:
        return {
            "pid": self.pid,
            "command": self.command,
            "log_path": self.log_path,
            "started_at": self.started_at,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "SandboxProcessInfo":
        return cls(
            pid=int(raw.get("pid") or 0),
            command=str(raw.get("command", "")),
            log_path=str(raw.get("log_path", "")),
            started_at=str(raw.get("started_at", "")),
        )


@dataclass(frozen=True)
class SandboxStatus:
    available: bool
    backend: str = "docker"
    container_name: str = ""
    running: bool = False
    exists: bool = False
    image: str = ""
    network: str = "off"
    shadow_workspace: str = ""
    runtime_version: str = ""
    message: str = ""
    processes: list[SandboxProcessInfo] = field(default_factory=list)


@dataclass(frozen=True)
class SandboxCommandOutcome:
    command: str
    cwd: str
    returncode: int | None
    stdout: str = ""
    stderr: str = ""
    changed_files: list[str] = field(default_factory=list)
    pending_change_id: str = ""
    execution_mode: str = "docker"
    sandbox_backend: str = "docker"
    sandbox_workspace: str = ""
    container_name: str = ""

    @property
    def ran(self) -> bool:
        return self.returncode is not None


@dataclass(frozen=True)
class SandboxPendingChange:
    id: str
    workspace_id: str
    thread_id: str
    command: str
    patch: str
    files: list[str]
    created_at: str
    imported: bool = False
    # Why it was not imported, once set aside (B334); a set-aside change is no longer waiting.
    set_aside: str = ""
    # Each file as the sandbox had it before and after, so the change can be carried over
    # onto a code folder that changed since (B334). Empty when too large to keep.
    texts: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        row = {
            "id": self.id,
            "workspace_id": self.workspace_id,
            "thread_id": self.thread_id,
            "command": self.command,
            "patch": self.patch,
            "files": list(self.files),
            "created_at": self.created_at,
            "imported": self.imported,
        }
        if self.set_aside:
            row["set_aside"] = self.set_aside
        if self.texts:
            row["texts"] = {path: dict(sides) for path, sides in self.texts.items()}
        return row

    @classmethod
    def from_dict(cls, raw: dict) -> "SandboxPendingChange":
        return cls(
            id=str(raw.get("id", "")),
            workspace_id=str(raw.get("workspace_id", "")),
            thread_id=str(raw.get("thread_id", "")),
            command=str(raw.get("command", "")),
            patch=str(raw.get("patch", "")),
            files=[str(item) for item in raw.get("files", []) if str(item or "").strip()],
            created_at=str(raw.get("created_at", "")),
            imported=bool(raw.get("imported", False)),
            set_aside=str(raw.get("set_aside") or ""),
            texts=_saved_texts(raw.get("texts")),
        )

    @property
    def waiting(self) -> bool:
        return not self.imported and not self.set_aside


def _saved_texts(value: object) -> dict:
    """The saved before/after copies, or nothing when any of them is malformed."""
    if not isinstance(value, dict):
        return {}
    texts: dict[str, dict[str, str | None]] = {}
    for path, sides in value.items():
        if not isinstance(path, str) or not isinstance(sides, dict):
            return {}
        before, after = sides.get("before"), sides.get("after")
        if not all(item is None or isinstance(item, str) for item in (before, after)):
            return {}
        texts[path] = {"before": before, "after": after}
    return texts


def detect_container_runtime() -> SandboxProbe:
    if is_containerized_runtime():
        return SandboxProbe(
            available=False,
            message=OFFICIAL_CONTAINER_SANDBOX_UNAVAILABLE,
        )
    for name, resolver in (("docker", resolve_docker), ("podman", resolve_podman)):
        binary = resolver()
        if not binary:
            continue
        try:
            proc = subprocess.run(
                [binary, "--version"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except Exception as exc:
            return SandboxProbe(False, binary=binary, message=str(exc))
        if proc.returncode == 0:
            version = (proc.stdout or proc.stderr).strip()
            if name == "docker":
                try:
                    server_proc = subprocess.run(
                        [binary, "info", "--format", "{{.ServerVersion}}"],
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                    )
                except Exception as exc:
                    message = _friendly_docker_engine_error(str(exc))
                    return SandboxProbe(False, binary=binary, version=version, message=f"Docker CLI is installed but the engine is not accessible: {message}")
                if server_proc.returncode != 0:
                    message = _friendly_docker_engine_error(server_proc.stderr or server_proc.stdout or "Docker engine is not accessible.")
                    return SandboxProbe(False, binary=binary, version=version, message=f"Docker CLI is installed but the engine is not accessible: {message}")
                server_version = (server_proc.stdout or "").strip()
                if server_version:
                    version = f"{version} (engine {server_version})"
            return SandboxProbe(True, binary=binary, version=version)
        return SandboxProbe(False, binary=binary, message=(proc.stderr or proc.stdout or "Container runtime failed.").strip())
    return SandboxProbe(False, message="Docker or Podman was not found on PATH.")


def sandbox_shadow_path(workspace_id: str) -> pathlib.Path:
    """The sandbox's copy of a workspace, where 5.5 has it too: both versions then see the same changes, and the
    container they share has them. From a deep data folder it is ``<workspace id>/w``, short so that Windows can start
    Docker and Git in it."""
    from row_bot.windows_start_paths import leaves_room

    digest = hashlib.sha1(workspace_id.encode("utf-8")).hexdigest()[:12]
    longer, short = SANDBOX_ROOT / workspace_id / digest / "workspace", SANDBOX_ROOT / workspace_id / "w"
    return longer if longer.is_dir() or (not short.is_dir() and leaves_room(longer)) else short


def _check_shadow_start(shadow: pathlib.Path) -> None:
    """Docker and Git start in the copy: Windows refuses a working folder past its limit, in words of its own."""
    from row_bot.windows_start_paths import check_start

    check_start("this workspace's sandbox", folder=shadow.absolute())


def sandbox_container_name(workspace_id: str) -> str:
    digest = hashlib.sha1(workspace_id.encode("utf-8")).hexdigest()[:16]
    return f"row-bot-dev-{digest}"


def get_docker_sandbox_status(workspace: DeveloperWorkspace) -> SandboxStatus:
    probe = detect_container_runtime()
    name = sandbox_container_name(workspace.id)
    shadow = sandbox_shadow_path(workspace.id)
    if not probe.available:
        return SandboxStatus(
            available=False,
            container_name=name,
            image=workspace.sandbox_image,
            network=workspace.sandbox_network,
            shadow_workspace=str(shadow),
            message=probe.message,
            processes=list_sandbox_processes(workspace.id),
        )
    exists, running = _container_state(probe.binary, name)
    image_present = exists or _docker_image_exists(probe.binary, workspace.sandbox_image)
    message = "Running" if running else ("Stopped" if exists else "Not created")
    if not image_present:
        message = _missing_image_message(workspace.sandbox_image)
    return SandboxStatus(
        available=image_present,
        container_name=name,
        exists=exists,
        running=running,
        image=workspace.sandbox_image,
        network=workspace.sandbox_network,
        shadow_workspace=str(shadow),
        runtime_version=probe.version,
        message=message,
        processes=list_sandbox_processes(workspace.id),
    )


def list_pending_changes(*, workspace_id: str, thread_id: str | None = None, include_imported: bool = False) -> list[SandboxPendingChange]:
    payload = _load_pending_payload()
    rows: list[SandboxPendingChange] = []
    for raw in payload.get("changes", []):
        if not isinstance(raw, dict):
            continue
        change = SandboxPendingChange.from_dict(raw)
        if change.workspace_id != workspace_id:
            continue
        if thread_id is not None and change.thread_id != thread_id:
            continue
        if not change.waiting and not include_imported:
            continue
        rows.append(change)
    rows.sort(key=lambda item: item.created_at, reverse=True)
    return rows


def get_pending_change(change_id: str) -> SandboxPendingChange | None:
    payload = _load_pending_payload()
    for raw in payload.get("changes", []):
        if isinstance(raw, dict) and raw.get("id") == change_id:
            return SandboxPendingChange.from_dict(raw)
    return None


@_pending_mutation
def mark_pending_change_imported(change_id: str, *, expected_revision: str | None = None,
                                command_id: str | None = None, validate=None) -> None:
    payload = _load_pending_payload()
    found = False
    for raw in payload.get("changes", []):
        if isinstance(raw, dict) and raw.get("id") == change_id:
            if validate:
                validate()
            if expected_revision is not None:
                revision = pending_change_revision(raw)
                if raw.get("imported") and raw.get("import_command_id") == command_id:
                    return
                if revision != expected_revision:
                    raise ValueError("sandbox_change_revision_conflict")
            raw["imported"] = True
            if command_id is not None:
                raw["import_command_id"] = command_id
            found = True
            break
    if expected_revision is not None and not found:
        raise ValueError("sandbox_change_unavailable")
    if validate:
        validate()
    _save_pending_payload(payload)


@_pending_mutation
def set_pending_change_aside(change_id: str, reason: str) -> None:
    """Take a change that can't be imported off the waiting list, saying why (B334)."""
    payload = _load_pending_payload()
    for raw in payload.get("changes", []):
        if isinstance(raw, dict) and raw.get("id") == change_id and not raw.get("imported"):
            raw["set_aside"] = str(reason or "code_folder_changed")
            _save_pending_payload(payload)
            return


@_pending_mutation
def discard_pending_change(workspace: DeveloperWorkspace, change_id: str, *, expected_revision: str) -> None:
    """Throw a change away that wasn't imported, and put the container's copies of its files back to the code folder's."""
    payload = _load_pending_payload()
    row = next((raw for raw in payload["changes"] if raw.get("id") == change_id and not raw.get("imported")), None)
    if row is None:
        raise ValueError("sandbox_change_unavailable")
    if pending_change_revision(row) != expected_revision:
        raise ValueError("sandbox_change_revision_conflict")
    payload["changes"] = [raw for raw in payload["changes"] if raw is not row]
    _save_pending_payload(payload)
    # A file that another waiting change has too stays as that change left it.
    kept = {path for other in list_pending_changes(workspace_id=workspace.id) for path in other.files}
    try:
        restore_shadow_files(workspace, [path for path in row["files"] if path not in kept])
    except (OSError, ValueError):
        logger.warning("The container's copies were not put back after a change was thrown away", exc_info=True)


def carry_over_pending_change(change: SandboxPendingChange, host_root: pathlib.Path) -> dict[str, str | None] | None:
    """The code folder's files with this change merged in, or None when it can't be carried over (B334).

    A three-way merge of each file: the code folder's copy now, the sandbox's copy before
    the change, and the sandbox's copy after it. A change that removes or creates a file the
    code folder has since changed, an overlapping edit, or a change saved without its copies
    can't be carried over.
    """
    if not change.texts or set(change.texts) != set(change.files):
        return None
    merged: dict[str, str | None] = {}
    for rel_path in change.files:
        base, theirs = change.texts[rel_path]["before"], change.texts[rel_path]["after"]
        target = _validate_shadow_relative_path(host_root, rel_path)
        if target.exists() and not target.is_file():
            return None
        ours = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None
        if ours == theirs or ours == base:
            merged[rel_path] = theirs
            continue
        if ours is None or base is None or theirs is None:
            return None
        result = _merge_text(ours, base, theirs)
        if result is None:
            return None
        merged[rel_path] = result
    return merged


def _merge_text(ours: str, base: str, theirs: str) -> str | None:
    with tempfile.TemporaryDirectory(prefix="row-bot-merge-") as folder:
        names = []
        for name, value in (("ours", ours), ("base", base), ("theirs", theirs)):
            target = pathlib.Path(folder) / name
            target.write_bytes(value.encode("utf-8"))
            names.append(str(target))
        try:
            merged = subprocess.run(["git", "merge-file", "-p", "--quiet", *names],
                                    capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
    if merged.returncode != 0:
        return None
    return merged.stdout.decode("utf-8", errors="replace")


def restore_shadow_files(workspace: DeveloperWorkspace, paths: list[str]) -> None:
    """Put the sandbox's copies of these files back to the code folder's (B334).

    A change that was set aside stays out of the code folder; with its files as the code
    folder has them, the sandbox agrees again and the change can be made afresh.
    """
    shadow = sandbox_shadow_path(workspace.id)
    if not shadow.is_dir():
        return
    host_root = pathlib.Path(workspace.path).expanduser().resolve()
    shadow_root = shadow.resolve()
    for rel_path in paths:
        source = _validate_shadow_relative_path(host_root, rel_path)
        target = _validate_shadow_relative_path(shadow_root, rel_path)
        name = target.relative_to(shadow_root).as_posix()
        now = container_files.read(shadow_root, name)
        if source.is_file():
            container_files.put(shadow_root, name, container_files.Kept(source.read_bytes(), mode=now and now.mode))
        elif now is not None:
            container_files.put(shadow_root, name, None)


def pending_change_revision(raw: dict) -> str:
    """Bind the full canonical row, including retained unknown metadata."""
    return hashlib.sha256(json.dumps(raw, sort_keys=True, ensure_ascii=True,
        separators=(",", ":"), allow_nan=False).encode("ascii")).hexdigest()


def read_pending_import_rows(workspace_id: str, thread_id: str) -> list[dict]:
    """Validated saved rows only; never prepare a sandbox or mutate its history."""
    with _PENDING_LOCK:
        payload = _load_client_pending()
        rows, identities = [], set()
        for raw in payload["changes"]:
            identity = raw.get("id")
            if type(identity) is not str or not identity or len(identity) > 128 or identity in identities:
                raise ValueError("sandbox_history_unavailable")
            identities.add(identity)
            if raw.get("workspace_id") != workspace_id or raw.get("thread_id") != thread_id:
                continue
            if (type(raw.get("patch")) is not str or type(raw.get("files")) is not list or
                    any(type(path) is not str for path in raw["files"]) or type(raw.get("imported", False)) is not bool):
                raise ValueError("sandbox_history_unavailable")
            import copy
            rows.append(copy.deepcopy(raw))
        return rows


@_pending_mutation
def cleanup_thread_pending_changes(thread_id: str) -> dict[str, int]:
    """Drop imported records for a thread and retain every unimported change."""

    clean = str(thread_id or "").strip()
    stats = {"imported_removed": 0, "unimported_retained": 0}
    if not clean:
        return stats
    payload = _load_pending_payload()
    retained: list[dict] = []
    changed = False
    for raw in payload.get("changes", []):
        if not isinstance(raw, dict) or str(raw.get("thread_id") or "") != clean:
            retained.append(raw)
            continue
        if bool(raw.get("imported")):
            stats["imported_removed"] += 1
            changed = True
        else:
            stats["unimported_retained"] += 1
            retained.append(raw)
    if changed:
        payload["changes"] = retained
        _save_pending_payload(payload)
    return stats


@_pending_mutation
def cleanup_orphaned_imported_changes(owner_thread_ids: set[str]) -> int:
    """Remove imported pending-change rows whose conversation no longer exists."""

    owners = {str(thread_id) for thread_id in owner_thread_ids}
    payload = _load_pending_payload()
    existing = list(payload.get("changes", []))
    retained = [
        raw
        for raw in existing
        if not (
            isinstance(raw, dict)
            and bool(raw.get("imported"))
            and str(raw.get("thread_id") or "") not in owners
        )
    ]
    removed = len(existing) - len(retained)
    if removed:
        payload["changes"] = retained
        _save_pending_payload(payload)
    return removed


def run_docker_sandbox_command(
    workspace: DeveloperWorkspace,
    command: str,
    *,
    thread_id: str,
    timeout: int = 120,
) -> SandboxCommandOutcome:
    probe = detect_container_runtime()
    if not probe.available:
        return SandboxCommandOutcome(
            command=command,
            cwd=workspace.path,
            returncode=None,
            stderr=f"The container is not available: {probe.message}",
        )

    try:
        container_name, shadow = ensure_docker_sandbox(workspace, probe=probe)
    except Exception as exc:
        return SandboxCommandOutcome(
            command=command,
            cwd=workspace.path,
            returncode=None,
            stderr=str(exc),
        )
    scope = current_cancellation_scope()
    if scope is not None and scope.is_cancelled():
        return SandboxCommandOutcome(command=command, cwd="/workspace", returncode=130,
                                     stderr="Command stopped before it started.")
    before, links = _snapshot(shadow)
    mark = uuid.uuid4().hex
    docker_args = _docker_exec_args(probe.binary, container_name, command, mark)
    ended = threading.Event()
    stopper = threading.Thread(target=_end_in_container, args=(probe.binary, container_name, mark, ended),
                               name="row-bot-container-stop", daemon=True)
    # Ending Docker's own program here would leave the command running in the container. Ended in there, this returns.
    unregister = scope.register(stopper.start, "container.command") if scope is not None else None
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            docker_args,
            cwd=str(shadow),
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        after_timeout, skipped = _after_command(shadow, before, links)
        pending = _record_pending_change(workspace, thread_id, command, before, after_timeout)
        return SandboxCommandOutcome(
            command=command,
            cwd="/workspace",
            returncode=None,
            stdout=(exc.stdout or "")[-20_000:] if isinstance(exc.stdout, str) else "",
            stderr=_with_network_note(workspace.id, "\n".join(filter(None, [
                f"Container command timed out after {timeout}s.", skipped]))),
            changed_files=pending.files if pending else [],
            pending_change_id=pending.id if pending else "",
            sandbox_workspace=str(shadow),
            container_name=container_name,
        )
    finally:
        ended.set()
        if unregister is not None:
            unregister()
    stopped = scope is not None and scope.is_cancelled()
    if stopped and stopper.ident is not None:
        stopper.join(STOP_SECONDS)  # What it left behind may still be writing.
    elapsed = time.perf_counter() - started
    if elapsed > 5:
        logger.info("developer sandbox command completed in %.3fs workspace=%s", elapsed, workspace.id)
    after, skipped = _after_command(shadow, before, links)
    pending = _record_pending_change(workspace, thread_id, command, before, after)
    return SandboxCommandOutcome(
        command=command,
        cwd="/workspace",
        returncode=130 if stopped else completed.returncode,
        stdout=(completed.stdout or "")[-20_000:],
        stderr=_with_network_note(workspace.id, "\n".join(filter(None, [
            (completed.stderr or "")[-20_000:], "Command stopped by user." if stopped else "", skipped]))),
        changed_files=pending.files if pending else [],
        pending_change_id=pending.id if pending else "",
        sandbox_workspace=str(shadow),
        container_name=container_name,
    )


def write_file_in_docker_sandbox(
    workspace: DeveloperWorkspace,
    path: str,
    content: str,
    *,
    thread_id: str,
    prepared_only: bool = False,
    expected_digest: str = "",
    command_id: str = "",
    persist_recovery=None,
    recovery=None,
    validate=None,
    expected_identity: str | None = None,
    expected_metadata: str | None = None,
    expected_parent_identity: str | None = None,
) -> SandboxCommandOutcome:
    if prepared_only:
        from row_bot.developer.edits import FileEditError, publish_text_revision, read_edit_bytes
        shadow = prepared_shadow_workspace(workspace)
        validate_client_pending()
        if recovery is None:
            source, _, _, _ = read_edit_bytes(shadow, path)
            before_text = source.decode("utf-8") if source is not None else None
            # Git's configured attributes/EOL policy owns host import. A patch
            # cannot promise that a newline-only intent survives that policy.
            if before_text is not None and before_text != content and before_text.splitlines() == content.splitlines():
                raise FileEditError("sandbox_patch_unavailable")
            _client_file_patch(path, before_text, content)
        publication = publish_text_revision(shadow, path, content, expected_digest=expected_digest,
            command_id=command_id, persist_recovery=persist_recovery, recovery=recovery, validate=validate,
            expected_identity=expected_identity, expected_metadata=expected_metadata,
            expected_parent_identity=expected_parent_identity)
        if not publication.changed:
            return SandboxCommandOutcome(f"write {path}", "/workspace", 0)
        try:
            pending = _record_pending_change(workspace, thread_id, f"write {path}",
                {path: publication.before_text}, {path: content}, command_id=command_id)
            if pending is None:
                raise ValueError("sandbox_patch_unavailable")
        except Exception:
            raise FileEditError("sandbox_history_incomplete", publication.recovery, file_saved=True) from None
        return SandboxCommandOutcome(f"write {path}", "/workspace", 0, changed_files=[path],
            pending_change_id=pending.id if pending else "", sandbox_workspace=str(shadow),
            container_name=sandbox_container_name(workspace.id))
    try:
        ensure_docker_sandbox(workspace)
        container_name, shadow = _ensure_shadow_workspace(workspace)
    except Exception as exc:
        return SandboxCommandOutcome(
            command=f"write {path}",
            cwd=workspace.path,
            returncode=None,
            stderr=str(exc),
        )
    before = _snapshot_text_files(shadow)
    try:
        root = shadow.resolve()
        target = _validate_shadow_relative_path(root, path)
        name = target.relative_to(root).as_posix()
        old = container_files.read(root, name)
        if old is not None and old.mode is not None and not old.mode & stat.S_IWUSR:
            raise PermissionError(f"{path} is read-only.")
        data = text_files.encode_like(content, old.data if old else None, suffix=target.suffix)
        container_files.put(root, name, container_files.Kept(data, mode=old and old.mode))
    except Exception as exc:
        return SandboxCommandOutcome(
            command=f"write {path}",
            cwd="/workspace",
            returncode=None,
            stderr=str(exc),
            sandbox_workspace=str(shadow),
            container_name=container_name,
        )
    after = _snapshot_text_files(shadow)
    pending = _record_pending_change(workspace, thread_id, f"write {path}", before, after)
    return SandboxCommandOutcome(
        command=f"write {path}",
        cwd="/workspace",
        returncode=0,
        stdout=f"Wrote {path} in the container's copy of the code folder. No container command was needed.",
        changed_files=pending.files if pending else [],
        pending_change_id=pending.id if pending else "",
        sandbox_workspace=str(shadow),
        container_name=container_name,
    )


def apply_patch_in_docker_sandbox(
    workspace: DeveloperWorkspace,
    patch: str,
    *,
    thread_id: str,
    summary: str = "",
) -> SandboxCommandOutcome:
    try:
        ensure_docker_sandbox(workspace)
        container_name, shadow = _ensure_shadow_workspace(workspace)
    except Exception as exc:
        return SandboxCommandOutcome(
            command=summary or "apply patch",
            cwd=workspace.path,
            returncode=None,
            stderr=str(exc),
        )
    before = _snapshot_text_files(shadow)
    try:
        paths = _paths_from_patch(shadow, patch)
        if not paths:
            raise ValueError("Patch did not include any workspace file paths.")
        # The code folder's own line endings and attributes count here, never settings in the container's copy.
        container_files.apply_patch(shadow.resolve(), patch, like=pathlib.Path(workspace.path).expanduser().resolve())
    except Exception as exc:
        return SandboxCommandOutcome(
            command=summary or "apply patch",
            cwd="/workspace",
            returncode=None,
            stderr=str(exc),
            sandbox_workspace=str(shadow),
            container_name=container_name,
        )
    after = _snapshot_text_files(shadow)
    pending = _record_pending_change(workspace, thread_id, summary or "apply patch", before, after)
    return SandboxCommandOutcome(
        command=summary or "apply patch",
        cwd="/workspace",
        returncode=0,
        stdout="Applied patch in the container's copy of the code folder. No container command was needed.",
        changed_files=pending.files if pending else [],
        pending_change_id=pending.id if pending else "",
        sandbox_workspace=str(shadow),
        container_name=container_name,
    )


def ensure_docker_sandbox(
    workspace: DeveloperWorkspace,
    *,
    probe: SandboxProbe | None = None,
    rebuild: bool = False,
) -> tuple[str, pathlib.Path]:
    probe = probe or detect_container_runtime()
    if not probe.available:
        raise RuntimeError(f"The container is not available: {probe.message}")
    host_root = pathlib.Path(workspace.path).expanduser().resolve()
    if not host_root.is_dir():
        raise ValueError(f"Workspace folder does not exist: {workspace.path}")

    container_name = sandbox_container_name(workspace.id)
    shadow = sandbox_shadow_path(workspace.id)
    docker = docker_caller(probe.binary)
    if rebuild:
        _remove_container(probe.binary, container_name)
        sandbox_egress.remove_gate(docker, workspace.id)
        _remove_shadow_workspace(workspace.id)
    if not shadow.exists():
        _prepare_shadow_workspace(workspace.id, host_root)

    # Before the sandbox starts: its only way out is the gate (sandbox_egress). When the gate
    # can't start, the sandbox runs with its network off, never on Docker's default network.
    workspace = _behind_gate_or_offline(docker, workspace, probe.binary)
    networked = workspace.sandbox_network != "off"
    exists, running = _container_state(probe.binary, container_name)
    if exists and _container_network_mismatch(probe.binary, container_name, workspace):
        logger.info(
            "Developer sandbox network policy changed; recreating container %s for workspace %s",
            container_name,
            workspace.id,
        )
        _remove_container(probe.binary, container_name)
        if not networked:
            sandbox_egress.remove_gate(docker, workspace.id)
        exists = False
        running = False
    if exists and running:
        return container_name, shadow
    if exists:
        proc = subprocess.run(
            [probe.binary, "start", container_name],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or "Failed to start the container.").strip())
        return container_name, shadow

    if not _docker_image_exists(probe.binary, workspace.sandbox_image):
        raise RuntimeError(_missing_image_message(workspace.sandbox_image))

    args = _docker_create_args(probe.binary, workspace, shadow, container_name)
    proc = subprocess.run(
        args,
        cwd=str(shadow),
        shell=False,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(_friendly_docker_error(proc.stderr or proc.stdout or "Failed to create the container."))
    return container_name, shadow


# Why a networked sandbox is running with its network off, per code folder (empty when it isn't).
_NETWORK_PROBLEMS: dict[str, str] = {}


def _behind_gate_or_offline(docker: sandbox_egress.Docker, workspace: DeveloperWorkspace, binary: str) -> DeveloperWorkspace:
    """The workspace as the sandbox runs it: behind a running gate, or with its network off and the reason kept."""
    if workspace.sandbox_network == "off":
        _NETWORK_PROBLEMS.pop(workspace.id, None)
        return workspace
    try:
        sandbox_egress.ensure_gate(docker, workspace.id, binary=binary)
    except sandbox_egress.GateUnavailable as exc:
        logger.warning("Developer sandbox for workspace %s runs with its network off: %s", workspace.id, exc)
        _NETWORK_PROBLEMS[workspace.id] = str(exc)
        return dataclasses.replace(workspace, sandbox_network="off")
    _NETWORK_PROBLEMS.pop(workspace.id, None)
    return workspace


def network_problem(workspace_id: str) -> str:
    """A line for the person and the agent when a networked sandbox is running with its network off, else ``""``."""
    reason = " ".join(_NETWORK_PROBLEMS.get(workspace_id, "").split())
    if not reason:
        return ""
    if not reason.endswith((".", "!", "?")):
        reason += "."
    return f"The container's network is off for now. {reason} Row-Bot tries again with the next command."


def _with_network_note(workspace_id: str, stderr: str) -> str:
    note = network_problem(workspace_id)
    return "\n".join(part for part in (note, stderr) if part)


def rebuild_docker_sandbox(workspace: DeveloperWorkspace) -> SandboxStatus:
    ensure_docker_sandbox(workspace, rebuild=True)
    return get_docker_sandbox_status(workspace)


def cleanup_workspace_sandbox(workspace_id: str) -> bool:
    probe = detect_container_runtime()
    container_name = sandbox_container_name(workspace_id)
    if probe.binary:
        _remove_container(probe.binary, container_name)
        sandbox_egress.remove_gate(docker_caller(probe.binary), workspace_id)
    _NETWORK_PROBLEMS.pop(workspace_id, None)
    _clear_sandbox_processes(workspace_id)
    target = SANDBOX_ROOT / workspace_id
    resolved = target.resolve()
    root = SANDBOX_ROOT.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Refusing to clean sandbox outside sandbox root: {target}") from exc
    if not resolved.exists():
        return False
    _safe_rmtree(resolved)
    return True


def start_docker_sandbox_process(
    workspace: DeveloperWorkspace,
    command: str,
    *,
    thread_id: str = "",
) -> SandboxCommandOutcome:
    del thread_id
    probe = detect_container_runtime()
    if not probe.available:
        return SandboxCommandOutcome(
            command=command,
            cwd=workspace.path,
            returncode=None,
            stderr=f"The container is not available: {probe.message}",
        )
    try:
        container_name, shadow = ensure_docker_sandbox(workspace, probe=probe)
    except Exception as exc:
        return SandboxCommandOutcome(
            command=command,
            cwd=workspace.path,
            returncode=None,
            stderr=str(exc),
        )
    log_name = f"row-bot-dev-{hashlib.sha1((command + str(time.time())).encode('utf-8')).hexdigest()[:10]}.log"
    log_path = f"/tmp/{log_name}"
    script = f"nohup /bin/sh -lc {shlex.quote(command)} > {shlex.quote(log_path)} 2>&1 & echo $!"
    proc = subprocess.run(
        [probe.binary, "exec", *sandbox_env_args(), container_name, "/bin/sh", "-lc", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        return SandboxCommandOutcome(
            command=command,
            cwd="/workspace",
            returncode=None,
            stderr=(proc.stderr or proc.stdout or "Failed to start the container process.").strip(),
            sandbox_workspace=str(shadow),
            container_name=container_name,
        )
    try:
        pid = int((proc.stdout or "").strip().splitlines()[-1])
    except Exception:
        pid = 0
    if pid:
        _record_sandbox_process(
            workspace.id,
            SandboxProcessInfo(
                pid=pid,
                command=command,
                log_path=log_path,
                started_at=datetime.now().isoformat(),
            ),
        )
    return SandboxCommandOutcome(
        command=command,
        cwd="/workspace",
        returncode=0,
        stdout=f"Started container PID {pid}" if pid else "Started container process",
        stderr=_with_network_note(workspace.id, ""),
        sandbox_workspace=str(shadow),
        container_name=container_name,
    )


def list_sandbox_processes(workspace_id: str) -> list[SandboxProcessInfo]:
    payload = _load_sessions_payload()
    raw = payload.get("processes", {}).get(workspace_id, [])
    if not isinstance(raw, list):
        return []
    return [SandboxProcessInfo.from_dict(item) for item in raw if isinstance(item, dict)]


def _docker_create_args(binary: str, workspace: DeveloperWorkspace, shadow: pathlib.Path, container_name: str) -> list[str]:
    args = [
        binary,
        "run",
        "-d",
        "--name",
        container_name,
        "--label",
        f"row_bot.developer.workspace_id={workspace.id}",
        "-v",
        f"{str(shadow)}:/workspace",
        "-w",
        "/workspace",
        *sandbox_env_args(),
        # No raw sockets: nothing to craft packets with on the gate's network.
        "--cap-drop",
        "NET_RAW",
    ]
    networked = workspace.sandbox_network != "off"
    if networked:
        args.extend(sandbox_egress.sandbox_network_args(workspace.id))
    else:
        args.extend(["--network", "none"])
    for name in workspace.sandbox_env_allowlist:
        if networked and sandbox_egress.is_proxy_variable(name):
            continue
        value = os.environ.get(name)
        if value is not None:
            args.extend(["-e", f"{name}={value}"])
    args.extend([workspace.sandbox_image, "/bin/sh", "-lc", "sleep infinity"])
    return args


def docker_caller(binary: str) -> sandbox_egress.Docker:
    """One call of the container runtime's CLI, for ``sandbox_egress``."""

    def call(*args: str, timeout: float = 30) -> subprocess.CompletedProcess:
        return subprocess.run([binary, *args], capture_output=True, text=True, timeout=timeout, check=False)

    return call


def _docker_exec_args(binary: str, container_name: str, command: str, mark: str) -> list[str]:
    return [binary, "exec", *sandbox_env_args(), "-e", f"{RUN_MARK}={mark}", container_name, "/bin/sh", "-lc", command]


# A command in the container carries its own mark in its environment, and so does whatever it starts.
RUN_MARK = "ROW_BOT_RUN"
STOP_SECONDS = 15
# Ends one marked command: every process with the mark, and their children (one may have dropped its environment or
# run as another user), asked first and a second later forced. Prints how many it found. Nothing else in the container
# is touched.
_STOP_SCRIPT = r'''
pids=" "
for entry in $(grep -l "$1" /proc/[0-9]*/environ 2>/dev/null); do
  entry=${entry#/proc/}; pids="$pids${entry%%/*} "
done
more=1
while [ -n "$more" ]; do
  more=
  for entry in /proc/[0-9]*; do
    pid=${entry#/proc/}
    case "$pids" in *" $pid "*) continue;; esac
    { read -r stat < "$entry/stat"; } 2>/dev/null || continue
    set -- ${stat##*) }
    case "$pids" in *" $2 "*) pids="$pids$pid "; more=1;; esac
  done
done
set -- $pids
echo $#
[ $# -eq 0 ] && exit
kill -TERM "$@" 2>/dev/null
sleep 1
kill -KILL "$@" 2>/dev/null
'''


def _stop_args(binary: str, container_name: str, mark: str) -> list[str]:
    return [binary, "exec", container_name, "/bin/sh", "-c", _STOP_SCRIPT, "sh", f"{RUN_MARK}={mark}"]


def _end_in_container(binary: str, container_name: str, mark: str, ended: threading.Event) -> None:
    """End the marked command in the container, until nothing of it is left there."""
    deadline = time.monotonic() + STOP_SECONDS
    while time.monotonic() < deadline:
        try:
            found = subprocess.run(_stop_args(binary, container_name, mark), capture_output=True, text=True,
                                   timeout=10, check=False)
        except (OSError, subprocess.SubprocessError):
            logger.warning("Docker didn't answer when a container command was stopped", exc_info=True)
            return
        # Not there yet while Docker is still starting it, so look again until it ends.
        if ended.is_set() and (found.stdout or "").strip() in {"", "0"}:
            return
        ended.wait(0.5)
    logger.warning("A stopped container command may still be running in %s", container_name)


def _docker_image_exists(binary: str, image: str) -> bool:
    proc = subprocess.run(
        [binary, "image", "inspect", image],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    return proc.returncode == 0


def _container_state(binary: str, container_name: str) -> tuple[bool, bool]:
    proc = subprocess.run(
        [binary, "inspect", "-f", "{{.State.Running}}", container_name],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if proc.returncode != 0:
        return False, False
    return True, (proc.stdout or "").strip().lower() == "true"


def _container_network_mismatch(binary: str, container_name: str, workspace: DeveloperWorkspace) -> bool:
    if workspace.sandbox_network == "off":
        mode = _container_network_mode(binary, container_name)
        return bool(mode) and mode != "none"
    # A networked sandbox is on its private network alone. One made before the gate sat on
    # Docker's default network, with this computer in reach: it is recreated.
    networks = _container_networks(binary, container_name)
    return networks is not None and networks != {sandbox_egress.network_name(workspace.id)}


def _container_networks(binary: str, container_name: str) -> set[str] | None:
    proc = subprocess.run(
        [binary, "inspect", "-f", "{{range $name, $_ := .NetworkSettings.Networks}}{{$name}} {{end}}", container_name],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return set((proc.stdout or "").split())


def _container_network_mode(binary: str, container_name: str) -> str:
    proc = subprocess.run(
        [binary, "inspect", "-f", "{{.HostConfig.NetworkMode}}", container_name],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    return (proc.stdout or "").strip().lower()


def _missing_image_message(image: str) -> str:
    return (
        f"Container image '{image}' is not available locally. "
        "Row-Bot will not auto-pull container images during command execution because "
        "Docker credential-helper and network failures can otherwise interrupt the chat. "
        f"Pull the image manually with `docker pull {image}`, or choose a container image "
        "that already exists locally."
    )


def _remove_container(binary: str, container_name: str) -> None:
    proc = subprocess.run(
        [binary, "rm", "-f", container_name],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        logger.warning(
            "Failed to remove Developer sandbox container %s: %s",
            container_name,
            (proc.stderr or proc.stdout or "").strip(),
        )


def _safe_rmtree(path: pathlib.Path) -> None:
    def _onerror(func, target, exc_info):
        try:
            os.chmod(target, 0o700)
            func(target)
        except Exception:
            raise exc_info[1]

    last_error: Exception | None = None
    for _attempt in range(3):
        try:
            shutil.rmtree(path, onerror=_onerror)
            return
        except FileNotFoundError:
            return
        except Exception as exc:
            last_error = exc
            time.sleep(0.2)
    raise RuntimeError(f"Failed to remove the container's folder {path}: {last_error}") from last_error


def _remove_shadow_workspace(workspace_id: str) -> bool:
    target = SANDBOX_ROOT / workspace_id
    resolved = target.resolve()
    root = SANDBOX_ROOT.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Refusing to remove sandbox outside sandbox root: {target}") from exc
    if not resolved.exists():
        return False
    _safe_rmtree(resolved)
    return True


def _record_sandbox_process(workspace_id: str, process: SandboxProcessInfo) -> None:
    payload = _load_sessions_payload()
    processes = payload.setdefault("processes", {})
    rows = [item for item in processes.get(workspace_id, []) if isinstance(item, dict)]
    rows = [item for item in rows if int(item.get("pid") or 0) != process.pid]
    rows.append(process.to_dict())
    processes[workspace_id] = rows
    _save_sessions_payload(payload)


def _clear_sandbox_processes(workspace_id: str) -> None:
    payload = _load_sessions_payload()
    processes = payload.setdefault("processes", {})
    processes.pop(workspace_id, None)
    _save_sessions_payload(payload)


def _prepare_shadow_workspace(workspace_id: str, host_root: pathlib.Path) -> pathlib.Path:
    shadow = sandbox_shadow_path(workspace_id)
    root = SANDBOX_ROOT.resolve()
    shadow_parent = shadow.parent.resolve()
    try:
        shadow_parent.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Refusing to prepare sandbox outside sandbox root: {shadow}") from exc
    if shadow.exists():
        _safe_rmtree(shadow)
    shadow.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(host_root, shadow, ignore=_copy_ignore)
    return shadow


def _ensure_shadow_workspace(workspace: DeveloperWorkspace) -> tuple[str, pathlib.Path]:
    host_root = pathlib.Path(workspace.path).expanduser().resolve()
    if not host_root.is_dir():
        raise ValueError(f"Workspace folder does not exist: {workspace.path}")
    shadow = sandbox_shadow_path(workspace.id)
    _check_shadow_start(shadow)
    if not shadow.exists():
        _prepare_shadow_workspace(workspace.id, host_root)
    from row_bot.data_paths import private_data_in

    for private in private_data_in(host_root):  # Left out of a copy that is there already too.
        if (kept := shadow / private.relative_to(host_root)).is_dir():
            _safe_rmtree(kept)
        elif kept.is_file():  # Where a program keeps a sign-in, in a sandbox.
            kept.unlink()
    return sandbox_container_name(workspace.id), shadow


def _copy_ignore(directory: str, names: list[str]) -> set[str]:
    """What a container's copy leaves out: large folders tools make again, and Row-Bot's private data, whether it lies
    in the code folder (the whole home folder, say) or a link there leads to it."""
    from row_bot.data_paths import is_private_data_path, private_data_in

    here = pathlib.Path(directory).resolve()
    private = set(private_data_in(here))
    return {name for name in names if name in _COPY_SKIP_DIRS or here / name in private or (
        ((here / name).is_symlink() or (here / name).is_junction()) and is_private_data_path(here / name))}


def _friendly_docker_error(message: str) -> str:
    text = (message or "The container failed.").strip()
    if "docker-credential-desktop" in text and "not found" in text:
        return (
            text
            + "\n\nDocker is trying to use the Docker Desktop credential helper, but "
            "docker-credential-desktop is not on PATH. Start Docker Desktop once, repair "
            "the Docker Desktop install, or remove/adjust the credsStore entry in your "
            "Docker config. File edits for the container can still use its copy of the code folder, "
            "but running container commands requires a working Docker engine and image pull."
        )
    if "Unable to find image" in text:
        return (
            text
            + "\n\nThe container image is not available locally. Start Docker Desktop and "
            "pull the image, or choose an image that already exists locally."
        )
    return text


def _friendly_docker_engine_error(message: str) -> str:
    text = (message or "Docker engine is not accessible.").strip()
    lowered = text.lower()
    if "permission denied" in lowered:
        return text
    stopped_markers = (
        "dockerdesktoplinuxengine",
        "the system cannot find the file specified",
        "open //./pipe/docker",
        "open \\\\.\\pipe\\docker",
        "error during connect",
        "is the docker daemon running",
        "cannot connect to the docker daemon",
    )
    if any(marker in lowered for marker in stopped_markers):
        return (
            "Docker Desktop is installed but not running. Start Docker Desktop and wait "
            "until the engine is ready, then retry the container command."
        )
    return text


def _validate_shadow_relative_path(root: pathlib.Path, rel_path: str) -> pathlib.Path:
    clean = (rel_path or "").strip().replace("\\", "/")
    if not clean or clean == "/dev/null":
        raise ValueError("Empty container path.")
    if clean.startswith(("a/", "b/")):
        clean = clean[2:]
    if clean.startswith("/") or clean.startswith("../") or "/../" in clean:
        raise ValueError(f"Path escapes the container's workspace: {rel_path}")
    target = (root / clean).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Path escapes the container's workspace: {rel_path}") from exc
    from row_bot.developer.edits import refuse_git_folder

    refuse_git_folder(root, clean, target)
    return target


def _paths_from_patch(root: pathlib.Path, patch: str) -> list[str]:
    paths: list[str] = []
    for line in (patch or "").splitlines():
        text = line.strip()
        candidates: list[str] = []
        if text.startswith("diff --git "):
            parts = text.split()
            if len(parts) >= 4:
                candidates.extend([parts[2], parts[3]])
        elif text.startswith("--- ") or text.startswith("+++ "):
            parts = text.split(maxsplit=1)
            if len(parts) == 2:
                candidates.append(parts[1].split("\t", 1)[0])
        for candidate in candidates:
            if candidate == "/dev/null":
                continue
            clean = candidate[2:] if candidate.startswith(("a/", "b/")) else candidate
            _validate_shadow_relative_path(root, clean)
            if clean not in paths:
                paths.append(clean)
    return paths


def _files_and_links_out(root: pathlib.Path) -> tuple[list[pathlib.Path], list[str]]:
    """The files kept in *root*, and the names of the links in it that lead out of it: a container can make those,
    and what they lead to on this computer is never read."""
    real, files, links = root.resolve(), [], []
    for folder, folders, names in os.walk(root):
        for name in [*folders, *names]:
            path = pathlib.Path(folder, name)
            rel = path.relative_to(root).as_posix()
            if _is_skipped_path(rel):
                continue
            try:
                link = path.is_symlink() or path.is_junction()
                if link and not path.resolve().is_relative_to(real):
                    links.append(rel)
                elif path.is_file():
                    files.append(path)
            except OSError:  # It can't be followed, so it isn't read.
                links.append(rel)
        folders[:] = [name for name in folders
                      if not _is_skipped_path(pathlib.Path(folder, name).relative_to(root).as_posix())
                      and not pathlib.Path(folder, name).is_junction()]
    return files, links


def _read_kept(root: pathlib.Path, path: pathlib.Path) -> bytes | None:
    """The start of a file kept in *root*, one byte more than a text may have at most. OSError when what is there by
    now isn't a file in it: something still running in the container can put a link in its place at any moment, so
    what was opened counts, not the name."""
    real = root.resolve()
    parts = path.resolve(strict=True).relative_to(real).parts
    if os.name == "nt":
        with path.open("rb") as handle:
            if not _opened_inside(handle.fileno(), real):
                raise PermissionError(f"{path.name} leads out of the copy.")
            return handle.read(_TEXT_LIMIT + 1)
    folder = os.open(real, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            inner = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
            os.close(folder)
            folder = inner
        with os.fdopen(os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder), "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise PermissionError(f"{path.name} isn't a file.")
            return handle.read(_TEXT_LIMIT + 1)
    finally:
        os.close(folder)


def _opened_inside(descriptor: int, real: pathlib.Path) -> bool:
    """Whether Windows says that the file opened as *descriptor* is in *real*."""
    import ctypes
    import msvcrt

    name = ctypes.create_unicode_buffer(32_768)
    ask = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    ask.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
    if not 0 < ask(msvcrt.get_osfhandle(descriptor), name, len(name), 0) < len(name):
        return False
    plain = name.value.removeprefix("\\\\?\\")
    return pathlib.Path("\\\\" + plain[4:] if plain.startswith("UNC\\") else plain).is_relative_to(real)


def _after_command(shadow: pathlib.Path, before: dict[str, str | None], links: list[str]) -> tuple[dict, str]:
    """The copy's files after a command, and what its result says about links it made that lead out of the copy.
    What such a link stands in for counts as unchanged, not as deleted."""
    after, out = _snapshot(shadow)
    for name, text in before.items():
        if name not in after and any(name == link or name.startswith(f"{link}/") for link in out):
            after[name] = text
    new = [name for name in out if name not in links]
    if not new:
        return after, ""
    shown = ", ".join(new[:5]) + (f" and {len(new) - 5} more" if len(new) > 5 else "")
    return after, f"Skipped, because it's a link that leads out of the code folder's copy: {shown}"


def _snapshot(root: pathlib.Path) -> tuple[dict[str, str | None], list[str]]:
    """The texts kept in *root*, and the names of the links in it that lead out."""
    snapshot: dict[str, str | None] = {}
    files, links = _files_and_links_out(root)
    for path in files:
        rel = path.relative_to(root).as_posix()
        try:
            data = _read_kept(root, path)
        except FileNotFoundError:
            continue  # Deleted by now.
        except (OSError, ValueError):
            links.append(rel)
            continue
        if len(data) <= _TEXT_LIMIT and b"\0" not in data[:4096]:
            snapshot[rel] = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    return snapshot, links


def _snapshot_text_files(root: pathlib.Path) -> dict[str, str | None]:
    return _snapshot(root)[0]


@_pending_mutation
def _record_pending_change(
    workspace: DeveloperWorkspace,
    thread_id: str,
    command: str,
    before: dict[str, str | None],
    after: dict[str, str | None],
    *, command_id: str | None = None,
) -> SandboxPendingChange | None:
    changed = sorted(path for path in (set(before) | set(after)) if before.get(path) != after.get(path))
    if not changed:
        return None
    patch_parts: list[str] = []
    for path in changed:
        patch = (_client_file_patch(path, before.get(path), after.get(path)) if command_id
                 else _unified_file_patch(path, before.get(path), after.get(path)))
        if patch:
            patch_parts.append(patch)
    combined_patch = ("".join(patch_parts) if command_id else "\n".join(patch_parts).strip() + "\n") if patch_parts else ""
    if not combined_patch:
        return None
    texts = {path: {"before": before.get(path), "after": after.get(path)} for path in changed}
    if sum(len(sides["before"] or "") + len(sides["after"] or "") for sides in texts.values()) > _CARRY_TEXT_LIMIT:
        texts = {}
    change_id = ("sbox_" + uuid.uuid5(uuid.NAMESPACE_URL, "row-bot:client-edit:" + command_id).hex if command_id
                 else f"sbox_{hashlib.sha1((workspace.id + command + str(time.time())).encode('utf-8')).hexdigest()[:12]}")
    payload = _load_client_pending() if command_id else _load_pending_payload()
    if command_id:
        matches = [row for row in payload["changes"] if row.get("id") == change_id]
        if matches:
            existing = SandboxPendingChange.from_dict(matches[0])
            if len(matches) != 1 or (existing.workspace_id, existing.thread_id, existing.command, existing.patch, existing.files) != (workspace.id, thread_id, command, combined_patch, changed):
                raise ValueError("sandbox_history_identity_conflict")
            return existing
    change = SandboxPendingChange(
        id=change_id,
        workspace_id=workspace.id,
        thread_id=thread_id,
        command=command,
        patch=combined_patch,
        files=changed,
        created_at=datetime.now().isoformat(),
        texts=texts,
    )
    payload.setdefault("changes", []).append(change.to_dict())
    _save_pending_payload(payload)
    return change


def _client_file_patch(path: str, before: str | None, after: str | None) -> str:
    """Retain patch line endings; host import still uses Git's EOL policy."""
    if before == after:
        return ""
    def git_lines(value):
        parts = (value or "").split("\n")
        return [part + "\n" for part in parts[:-1]] + ([parts[-1]] if parts[-1] else [])
    before_lines, after_lines = git_lines(before), git_lines(after)
    lines = difflib.unified_diff(before_lines, after_lines,
        fromfile="/dev/null" if before is None else f"a/{path}\t",
        tofile="/dev/null" if after is None else f"b/{path}\t", lineterm="\n")
    body = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)
    if body:
        # A preceding empty-file mode block otherwise consumes this file's
        # ordinary headers as its own. Every emitted file needs a boundary.
        mode = "new file mode 100644\n" if before is None else "deleted file mode 100644\n" if after is None else ""
        return f"diff --git a/{path} b/{path}\n" + mode + body
    # Empty-file creation has no hunk; Git represents it using mode/index.
    if before is None and after == "":
        return f"diff --git a/{path} b/{path}\nnew file mode 100644\nindex 0000000..e69de29\n"
    if before == "" and after is None:
        return f"diff --git a/{path} b/{path}\ndeleted file mode 100644\nindex e69de29..0000000\n"
    raise ValueError("sandbox_patch_unavailable")


def _unified_file_patch(path: str, before: str | None, after: str | None) -> str:
    # Both callers ultimately emit the same Git patch. Dropping line endings
    # made no-final-newline edits inapplicable and silently omitted empty files.
    return _client_file_patch(path, before, after).rstrip("\n")


def _is_skipped_path(rel_path: str) -> bool:
    from row_bot.developer.edits import is_git_name

    return any(part in _SNAPSHOT_SKIP_DIRS or is_git_name(part) for part in pathlib.PurePosixPath(rel_path).parts)


def _load_pending_payload() -> dict:
    SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
    if not PENDING_CHANGES_PATH.exists():
        return {"changes": []}
    try:
        payload = json.loads(PENDING_CHANGES_PATH.read_text(encoding="utf-8"))
    except Exception:
        logger.exception("Failed to load Developer sandbox pending changes from %s", PENDING_CHANGES_PATH)
        return {"changes": []}
    if not isinstance(payload, dict):
        return {"changes": []}
    payload.setdefault("changes", [])
    return payload


def _save_pending_payload(payload: dict) -> None:
    SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
    fd: int | None = None
    tmp_path: pathlib.Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix="pending_changes.", suffix=".tmp", dir=SANDBOX_ROOT)
        tmp_path = pathlib.Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = None
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        file_replace.replace(tmp_path, PENDING_CHANGES_PATH)
    finally:
        if fd is not None:
            os.close(fd)
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                logger.debug("Failed to remove temp sandbox pending file %s", tmp_path, exc_info=True)


def _load_sessions_payload() -> dict:
    SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
    if not SESSIONS_PATH.exists():
        return {"processes": {}}
    try:
        payload = json.loads(SESSIONS_PATH.read_text(encoding="utf-8"))
    except Exception:
        logger.exception("Failed to load Developer sandbox sessions from %s", SESSIONS_PATH)
        return {"processes": {}}
    if not isinstance(payload, dict):
        return {"processes": {}}
    payload.setdefault("processes", {})
    return payload


def _save_sessions_payload(payload: dict) -> None:
    SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
    fd: int | None = None
    tmp_path: pathlib.Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix="sessions.", suffix=".tmp", dir=SANDBOX_ROOT)
        tmp_path = pathlib.Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = None
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        file_replace.replace(tmp_path, SESSIONS_PATH)
    finally:
        if fd is not None:
            os.close(fd)
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                logger.debug("Failed to remove temp sandbox session file %s", tmp_path, exc_info=True)
