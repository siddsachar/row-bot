"""Clears what an install that Row-Bot's end cut short left in ``mcp_packages``.

An install that fails or is stopped removes its own folders. One cut short by a crash can't: its throwaway
folder and its half-made package stay, and so does a finished package whose app was never saved. Once per
start, in the background, a folder goes only when all of this holds:

1. Its name is one this code gives, and it is a real folder: never a file, a link or a junction.
2. Nothing Row-Bot keeps names it: the settings, a copy of them it may put back, or an unfinished setup. When
   any of those can't be read, every package stays. A throwaway folder is never named anywhere.
3. Nothing directly in it is newer than a day, so an install still running keeps its folders.

What's removed is renamed first, all of it or nothing, so a folder in use stays whole. Two starts at once don't
share the work: the second leaves it to the first. The log says how many went and how much space, never a path or an app's name.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from row_bot.data_folder_lock import DataFolderLock
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.mcp_client import packages

logger = logging.getLogger(__name__)

_STAGING = re.compile(r"\.r[a-f0-9]{10}")
_DAY = 24 * 60 * 60.0
_DELAY = 60.0  # Seconds after start-up, when apps have started.
_COPY_BYTES = 64 * 1024 * 1024


class _Unreadable(Exception):
    """Something that may name a package can't be read, so no package may go."""


def _real_folder(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink() and not path.is_junction()


def _newest(folder: Path) -> float:
    """When the folder, or anything directly in it, last changed."""
    with os.scandir(folder) as entries:
        return max([folder.lstat().st_mtime, *(entry.stat(follow_symlinks=False).st_mtime for entry in entries)])


def _inside(folder: Path) -> Iterator[Path]:
    """Everything in it but the folders themselves. A link or junction is given as it is and never followed
    (``os.walk`` follows junctions)."""
    waiting = [folder]
    while waiting:
        for path in waiting.pop().iterdir():
            if _real_folder(path):
                waiting.append(path)
            else:
                yield path


def _size(folder: Path) -> int:
    """Bytes of the files in it."""
    total = 0
    for path in _inside(folder):
        try:
            found = path.lstat()
        except OSError:
            continue
        total += found.st_size if stat.S_ISREG(found.st_mode) else 0
    return total


def _kept_copies(data: Path) -> list[Path]:
    """Copies of the settings Row-Bot may put back: of a save (all of it, whatever its name), of a move from
    another app, and of the profile a restore set aside. A backup file holds its own packages."""
    copies = []
    saves = data / ".row-bot-edit-recovery"
    if os.path.lexists(saves):
        if not _real_folder(saves):
            raise _Unreadable
        copies += _inside(saves)
    for name in ("mcp_servers.json", "plugin_state.json"):
        copies += [*data.glob("migration-backups/*/" + name), *data.glob("before-restore-*/" + name)]
    return copies


def _named(wanted: set[str]) -> set[str]:
    """Which of the WANTED package folders the settings, their kept copies or an unfinished setup name. Any text
    with the folder's name in it counts, so a doubt keeps the folder."""
    from row_bot.mcp_client import config
    from row_bot.plugins import state
    from row_bot.runtime import admissions
    data = get_row_bot_data_dir(create=False)
    texts: list[bytes] = []
    try:
        if Path(config.CONFIG_PATH).parent != data or Path(state._STATE_PATH).parent != data:
            raise _Unreadable
        if config.configuration_recovery_required():
            raise _Unreadable
        saved = config.read_saved_configuration()
        if not saved.exists:  # A package is only ever made for a saved app: its settings are missing.
            raise _Unreadable
        plugins = config.read_saved_document(state._STATE_PATH, configuration=False)
        texts += [json.dumps(document).encode() for document in (saved.document, plugins.document)]
        for copy in _kept_copies(data):
            if copy.is_symlink() or not copy.is_file() or copy.stat().st_size > _COPY_BYTES:
                raise _Unreadable
            texts.append(copy.read_bytes())
        unfinished = admissions.read_unfinished_commands(prefixes=("settings:mcp", "settings:plugin:", "integrations:plan:"))
        if unfinished["overflow"]:
            raise _Unreadable
        for row in unfinished["items"]:
            texts.append(json.dumps(admissions.receipt(row["owner_id"], row["command_id"])).encode())
    except (OSError, ValueError, sqlite3.Error, config.McpConfigurationError, admissions.AdmissionError) as error:
        raise _Unreadable from error
    return {name for name in wanted if any(name.encode() in text for text in texts)}


def _remove(folder: Path) -> int | None:
    """Delete a folder whole and say how much space that freed; None when it is in use or already gone."""
    going = packages._staging_folder()
    try:
        size = _size(folder)
        folder.rename(going)
    except OSError:
        return None
    shutil.rmtree(going, ignore_errors=True)
    try:
        return size - _size(going)  # What couldn't be deleted goes another day.
    except OSError:
        return size


def _old_folders(root: Path, before: float) -> list[Path]:
    """The folders this code made in which nothing changed since BEFORE."""
    if not _real_folder(root):
        return []
    old = []
    for folder in sorted(root.iterdir()):
        try:
            if ((_STAGING.fullmatch(folder.name) or packages._PACKAGE_ID.fullmatch(folder.name))
                    and _real_folder(folder) and _newest(folder) < before):
                old.append(folder)
        except OSError:  # Changing or closed to us: not ours to judge.
            continue
    return old


def clear(*, now: float | None = None) -> tuple[int, int]:
    """Remove the leftovers; returns how many folders went and the bytes they took."""
    data = get_row_bot_data_dir(create=False)
    root, before = data / "mcp_packages", (time.time() if now is None else now) - _DAY
    if not _old_folders(root, before):
        return 0, 0
    alone = DataFolderLock(data / "mcp_packages.lock")
    if not alone.acquire(exclusive=True):
        return 0, 0
    try:
        return _clear(_old_folders(root, before))
    finally:
        alone.release()


def _clear(old: list[Path]) -> tuple[int, int]:
    made = {folder.name for folder in old if packages._PACKAGE_ID.fullmatch(folder.name)}
    try:
        kept = _named(made) if made else set()
    except _Unreadable:
        logger.info("Unfinished app installs weren't cleared: Row-Bot's app settings can't all be read right now")
        kept = made
    freed = [size for folder in old if folder.name not in kept and (size := _remove(folder)) is not None]
    if freed:
        logger.info("Removed %d leftover app install folders (%.1f MB)", len(freed), sum(freed) / 1_000_000)
    return len(freed), sum(freed)


def start(*, delay: float = _DELAY) -> threading.Timer:
    """Clear the leftovers in the background, a while after start-up."""
    def run() -> None:
        try:
            clear()
        except Exception as error:
            logger.warning("Unfinished app installs couldn't be cleared (%s)", type(error).__name__)
    timer = threading.Timer(delay, run)
    timer.name, timer.daemon = "app-install-leftovers", True
    timer.start()
    return timer
