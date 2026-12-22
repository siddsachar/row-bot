"""The models-and-runtimes location (SB1, S8): where it is, how big it is, and moving it.

Row-Bot keeps the models and runtimes it downloads in one place (``data_paths.downloads_dir``): the data folder
until the person chooses another folder or drive in Settings › Storage, as LM Studio lets them choose its models
folder. A sandbox uses its host's, so nothing is downloaded twice.

A move:

1. checks the target first: its free space against the size of what moves, and that it is a place of its own (an
   empty folder, one Row-Bot made for this, or the data folder when moving back); a folder that already holds other
   files gets a ``Row-Bot`` folder inside it;
2. copies everything (``data_paths.DOWNLOAD_FOLDERS``; Learning's runtime keeps its place), then copies again what
   changed meanwhile, and points the records that name a file there (manifests, a SenseVoice model) at the copy;
3. switches, then deletes the old copies. What is in use and can't be deleted now goes at the next idle pass.

Until it switches it can be cancelled, and then nothing changed: the copies made so far are deleted. Only the
moved folders are ever deleted, never anything else in either place.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from row_bot import disk_space, file_replace
from row_bot.data_paths import (
    DOWNLOAD_FOLDERS,
    DOWNLOADS_DIR_ENV,
    DOWNLOADS_LOCATION_FILE,
    STAYS_IN_DATA_FOLDER,
    chosen_downloads_dir,
    downloads_dir,
    get_row_bot_data_dir,
)

logger = logging.getLogger(__name__)

# A folder Row-Bot made to hold the models and runtimes carries this file.
MARKER = ".row-bot-downloads"
# The folder made inside a chosen folder that already holds other files.
OWN_FOLDER = "Row-Bot"
# Records that may name a file inside the moved folders are this small, and lie this deep under each one.
_RECORD_BYTES = 1024 * 1024
_RECORD_DEPTH = 3
_CHUNK = 4 * 1024 * 1024

Problem = Literal["", "sandbox", "same_place", "inside", "not_writable", "not_enough_space", "busy", "downloading"]
State = Literal["idle", "copying", "cleaning", "done", "cancelled", "failed"]


class MoveStopped(Exception):
    """The person cancelled the move before it switched."""


@dataclass(frozen=True)
class Plan:
    """What a move to ``target`` would do: its size, the room there, and why it can't (``problem``), if so."""

    target: Path
    size_bytes: int
    free_bytes: int
    drive: str
    problem: Problem = ""

    @property
    def ok(self) -> bool:
        return not self.problem


@dataclass
class Move:
    """The running or last move, as Settings shows it."""

    state: State = "idle"
    target: str = ""
    done_bytes: int = 0
    total_bytes: int = 0
    problem: str = ""
    leftovers: list[str] = field(default_factory=list)


_LOCK = threading.Lock()
_MOVE = Move()
_STOP = threading.Event()
_THREAD: threading.Thread | None = None


# ── What moves ──────────────────────────────────────────────────────────────


def items(root: Path) -> list[str]:
    """The moved folders that exist under *root*, as relative paths: each runtime but Learning's, and the rest of
    ``DOWNLOAD_FOLDERS``."""
    found: list[str] = []
    for name in DOWNLOAD_FOLDERS:
        path = root / name
        if name == "runtimes":
            try:
                children = sorted(child.name for child in path.iterdir() if child.is_dir() or child.is_file())
            except OSError:
                children = []
            found.extend(f"runtimes/{child}" for child in children if f"runtimes/{child}" not in STAYS_IN_DATA_FOLDER)
        elif path.exists():
            found.append(name)
    return found


def _files(path: Path) -> list[Path]:
    if path.is_symlink() or path.is_file():
        return [path]
    out: list[Path] = []
    for folder, _dirs, names in os.walk(path):
        out.extend(Path(folder) / name for name in names)
    return out


def _size(path: Path) -> int:
    try:
        return path.lstat().st_size
    except OSError:
        return 0


def size_bytes(root: Path) -> int:
    """How much the moved folders under *root* hold."""
    return sum(_size(file) for item in items(root) for file in _files(root / item))


def _same(a: Path, b: Path) -> bool:
    return os.path.normcase(str(a.absolute())) == os.path.normcase(str(b.absolute()))


def _inside(child: Path, parent: Path) -> bool:
    child, parent = Path(os.path.normcase(str(child.absolute()))), Path(os.path.normcase(str(parent.absolute())))
    return child == parent or parent in child.parents


# ── Planning ────────────────────────────────────────────────────────────────


def resolve_target(chosen: Path | None) -> Path:
    """Where the models and runtimes would go for the folder the person chose (None: back to the data folder): the
    folder itself when it is empty or one Row-Bot made for this, else a ``Row-Bot`` folder inside it."""
    data = get_row_bot_data_dir(create=False)
    if chosen is None or _same(chosen, data):
        return data
    try:
        empty = not chosen.exists() or not any(chosen.iterdir())
    except OSError:
        empty = False
    if empty or (chosen / MARKER).is_file():
        return chosen
    return chosen / OWN_FOLDER


def _downloading() -> bool:
    """A download into the location is running (a local model or its runtime, a speech model, ffmpeg)."""
    local = sys.modules.get("row_bot.application.client_local_runtime")
    speech = sys.modules.get("row_bot.application.client_speech_models")
    ffmpeg = sys.modules.get("row_bot.ffmpeg_runtime")
    try:
        return bool(
            (local is not None and local.installer().running())
            or (speech is not None and speech.installer().running())
            or (ffmpeg is not None and ffmpeg.download_state().get("status") in {"downloading", "unpacking"})
        )
    except Exception:  # noqa: BLE001 - a module that can't say is not downloading
        return False


def plan(chosen: Path | None) -> Plan:
    """What moving to the folder the person chose (None: back to the data folder) would take."""
    current = downloads_dir()
    target = resolve_target(chosen)
    size = size_bytes(current)
    try:
        free = disk_space.free_bytes(target)
        drive = disk_space.drive_name(target)
    except OSError:
        return Plan(target, size, 0, "", "not_writable")

    def refused(problem: Problem) -> Plan:
        return Plan(target, size, free, drive, problem)

    data = get_row_bot_data_dir(create=False)
    if str(os.environ.get(DOWNLOADS_DIR_ENV) or "").strip():
        return refused("sandbox")
    if running():
        return refused("busy")
    if _same(target, current):
        return refused("same_place")
    moving_back = _same(target, data)
    if (not moving_back and _inside(target, data)) or any(_inside(target, current / item) for item in items(current)) \
            or (not _same(current, data) and _inside(current, target)):
        return refused("inside")
    if _downloading():
        return refused("downloading")
    if not moving_back and not _writable(target):
        return refused("not_writable")
    if disk_space.shortfall(target, size) is not None:
        return refused("not_enough_space")
    return Plan(target, size, free, drive)


def _writable(target: Path) -> bool:
    probe = target / f"{MARKER}.probe"
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


# ── Moving ──────────────────────────────────────────────────────────────────


def status() -> dict[str, Any]:
    with _LOCK:
        return asdict(_MOVE)


def running() -> bool:
    thread = _THREAD
    return thread is not None and thread.is_alive()


def start(chosen: Path | None) -> Plan:
    """Start moving to the folder the person chose (None: back to the data folder), when its plan has no problem."""
    global _THREAD
    with _LOCK:
        checked = plan(chosen)
        if not checked.ok:
            return checked
        _STOP.clear()
        _MOVE.state, _MOVE.target, _MOVE.problem, _MOVE.leftovers = "copying", str(checked.target), "", []
        _MOVE.done_bytes, _MOVE.total_bytes = 0, checked.size_bytes
        _THREAD = threading.Thread(target=_run, args=(downloads_dir(), checked.target), daemon=True,
                                   name="row-bot-downloads-move")
        _THREAD.start()
    return checked


def cancel() -> bool:
    """Stop a move that hasn't switched yet; True when one was stopped."""
    with _LOCK:
        if not running() or _MOVE.state != "copying":
            return False
        _STOP.set()
        return True


def wait(timeout: float | None = None) -> None:
    thread = _THREAD
    if thread is not None:
        thread.join(timeout)


def _set(**changes: Any) -> None:
    with _LOCK:
        for name, value in changes.items():
            setattr(_MOVE, name, value)


def _copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.is_symlink():
        if destination.is_symlink() or destination.exists():
            destination.unlink()
        os.symlink(os.readlink(source), destination)
        return
    with open(source, "rb") as reader, open(destination, "wb") as writer:
        while chunk := reader.read(_CHUNK):
            if _STOP.is_set():
                raise MoveStopped
            writer.write(chunk)
            with _LOCK:
                _MOVE.done_bytes += len(chunk)
    shutil.copystat(source, destination)


def _changed(source: Path, destination: Path) -> bool:
    try:
        before, after = source.lstat(), destination.lstat()
    except OSError:
        return True
    return before.st_size != after.st_size or int(before.st_mtime) != int(after.st_mtime)


def _copy(old: Path, new: Path, moved: list[str], *, only_changed: bool) -> None:
    for item in moved:
        for source in _files(old / item):
            if _STOP.is_set():
                raise MoveStopped
            destination = new / source.relative_to(old)
            if only_changed and not _changed(source, destination):
                continue
            _copy_file(source, destination)


def _rebase_text(value: Any, old: str, new: str) -> Any:
    if isinstance(value, str):
        head = value[:len(old)]
        rest = value[len(old):]
        if os.path.normcase(head) == os.path.normcase(old) and (not rest or rest[0] in "\\/"):
            return new + rest
        return value
    if isinstance(value, list):
        return [_rebase_text(item, old, new) for item in value]
    if isinstance(value, dict):
        return {key: _rebase_text(item, old, new) for key, item in value.items()}
    return value


def _rebase_record(path: Path, old: Path, new: Path) -> None:
    """Point a JSON record that names files in the old place (a runtime's manifest, a model record) at the copy."""
    try:
        if path.is_symlink() or path.stat().st_size > _RECORD_BYTES:
            return
        before = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return
    after = before
    for old_text, new_text in ((str(old.absolute()), str(new.absolute())),
                               (old.absolute().as_posix(), new.absolute().as_posix())):
        after = _rebase_text(after, old_text, new_text)
    if after != before:
        path.write_text(json.dumps(after, indent=2), encoding="utf-8")


def _rebase_records(old: Path, new: Path, moved: list[str]) -> None:
    for item in moved:
        top = new / item
        if top.is_file():
            continue
        for folder, dirs, names in os.walk(top):
            if len(Path(folder).relative_to(top).parts) >= _RECORD_DEPTH:
                dirs.clear()
            for name in names:
                if name.endswith(".json"):
                    _rebase_record(Path(folder) / name, old, new)
    _rebase_record(get_row_bot_data_dir(create=False) / "voice_settings.json", old, new)


def _switch(new: Path) -> None:
    """Make *new* the location: recorded in the data folder, or the record removed when it is the data folder."""
    data = get_row_bot_data_dir(create=False)
    record = data / DOWNLOADS_LOCATION_FILE
    if _same(new, data):
        record.unlink(missing_ok=True)
        return
    (new / MARKER).write_text("Row-Bot keeps the models and runtimes it downloads here.\n", encoding="utf-8")
    partial = record.with_suffix(".json.part")
    partial.write_text(json.dumps({"path": str(new.absolute())}, indent=2), encoding="utf-8")
    file_replace.replace(partial, record)


def _remove(paths: list[Path]) -> list[str]:
    """Delete these moved folders and files; return the ones in use (left for the idle pass)."""
    left: list[str] = []
    for path in paths:
        try:
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)
        except OSError:
            logger.info("A moved folder is still in use; it is removed at the next idle pass")
            left.append(str(path))
    return left


def _tidy(old: Path) -> None:
    """Remove the parent folders the move emptied, and an old chosen folder Row-Bot made, once it is empty."""
    data = get_row_bot_data_dir(create=False)
    for name in ("runtimes", "cache", "models"):
        try:
            (old / name).rmdir()
        except OSError:
            pass
    if not _same(old, data):
        try:
            (old / MARKER).unlink(missing_ok=True)
            old.rmdir()
        except OSError:
            pass


def _run(old: Path, new: Path) -> None:
    moved = items(old)
    existed = {item for item in moved if (new / item).exists()}
    try:
        _copy(old, new, moved, only_changed=False)
        _copy(old, new, items(old), only_changed=True)  # what changed or arrived while it copied
        moved = items(old)
        _rebase_records(old, new, moved)
        _switch(new)
    except MoveStopped:
        _remove([new / item for item in moved if item not in existed])
        _set(state="cancelled")
        logger.info("Moving the models and runtimes was cancelled; nothing changed")
        return
    except OSError as error:
        _remove([new / item for item in moved if item not in existed])
        problem = "not_enough_space" if disk_space.disk_full(error) else "copy_failed"
        _set(state="failed", problem=problem)
        logger.warning("Moving the models and runtimes failed (%s); nothing changed", type(error).__name__)
        return
    _set(state="cleaning")
    left = _remove([old / item for item in moved])
    _tidy(old)
    _record_leftovers(left)
    _set(state="done", leftovers=left)
    logger.info("Moved the models and runtimes (%d folders)", len(moved))


# ── Leftovers ───────────────────────────────────────────────────────────────


def _leftovers_file() -> Path:
    return get_row_bot_data_dir(create=False) / "downloads_leftovers.json"


def _record_leftovers(paths: list[str]) -> None:
    record = _leftovers_file()
    known = _read_leftovers()
    wanted = sorted(set(known) | set(paths))
    if wanted:
        record.write_text(json.dumps(wanted, indent=2), encoding="utf-8")
    else:
        record.unlink(missing_ok=True)


def _read_leftovers() -> list[str]:
    try:
        value = json.loads(_leftovers_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def remove_leftovers() -> int:
    """Delete old copies a move couldn't delete while they were in use (the idle pass). Only paths a move recorded,
    and only while they are not the current location's: returns how many went."""
    known = _read_leftovers()
    if not known or running():
        return 0
    current = downloads_dir()
    safe = [Path(item) for item in known
            if not any(_inside(Path(item), current / name) for name in DOWNLOAD_FOLDERS)]
    left = _remove(safe)
    _leftovers_file().unlink(missing_ok=True)
    if left:
        _record_leftovers(left)
    return len(safe) - len(left)


def view() -> dict[str, Any]:
    """The location as Settings › Storage shows it (sizes are worked out here: call it off the event loop)."""
    from row_bot.data_paths import display_path

    current = downloads_dir()
    data = get_row_bot_data_dir(create=False)
    try:
        free = disk_space.free_bytes(current)
        drive = disk_space.drive_name(current)
    except OSError:
        free, drive = 0, ""
    return {
        "path": display_path(current),
        "drive": drive,
        "in_data_folder": _same(current, data),
        "shared_from_host": bool(str(os.environ.get(DOWNLOADS_DIR_ENV) or "").strip()),
        "chosen": chosen_downloads_dir() is not None,
        "size_bytes": size_bytes(current),
        "free_bytes": free,
        "move": status(),
        "projects_python": _projects_python(),
    }


def _projects_python() -> dict[str, str] | None:
    """The Python installed for the person's code (L3-5): its version and size."""
    from row_bot import python_runtime

    found = python_runtime.installed()
    if found is None:
        return None
    return {"version": found["version"], "size_bytes": sum(_size(file) for file in _files(python_runtime.install_root()))}
