"""Clears what an install that Row-Bot's end cut short left in ``mcp_packages``.

An install that fails or is stopped removes its own folders. One cut short by a crash can't: its throwaway
folder and its half-made package stay, and so does a finished package whose app was never saved. Once per
start, in the background, a folder goes only when all of this holds:

1. Its name is one this code gives, and it is a real folder: never a file, a link or a junction.
2. Nothing names it: the settings in use, nor anything the person can still go back to (``kept_settings``). When
   any of those can't be read, every package stays. A throwaway folder is never named anywhere.
3. Nothing directly in it is newer than a day, so an install still running keeps its folders.

What's removed is renamed first, all of it or nothing, so a folder in use stays whole. Two starts at once don't
share the work: the second leaves it to the first. The log says how many went and how much space, never a path or
an app's name. A new install always gets a folder of its own: a new random name, never one that is there already.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from row_bot.data_folder_lock import DataFolderLock
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.mcp_client import kept_settings, packages

logger = logging.getLogger(__name__)

_STAGING = re.compile(r"\.r[a-f0-9]{10}")
_DAY = 24 * 60 * 60.0
_DELAY = 60.0  # Seconds after start-up, when apps have started.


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


def _named(wanted: set[str]) -> set[str]:
    """Which of the WANTED package folders the settings name, or anything the person can still go back to. Any text
    with the folder's name in it counts, so a doubt keeps the folder."""
    from row_bot.mcp_client import config
    from row_bot.plugins import state
    data = get_row_bot_data_dir(create=False)
    try:
        if Path(config.CONFIG_PATH).parent != data or Path(state._STATE_PATH).parent != data:
            raise kept_settings.Unreadable
        if config.configuration_recovery_required():
            raise kept_settings.Unreadable
        saved = config.read_saved_configuration()
        if not saved.exists:  # A package is only ever made for a saved app: its settings are missing.
            raise kept_settings.Unreadable
        plugins = config.read_saved_document(state._STATE_PATH, configuration=False)
    except config.McpConfigurationError as error:
        raise kept_settings.Unreadable from error
    texts = [json.dumps(saved.document), json.dumps(plugins.document), *kept_settings.read()]
    return {name for name in wanted if any(name in text for text in texts)}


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
    except kept_settings.Unreadable:
        logger.info("Unfinished app installs weren't cleared: Row-Bot's app settings can't all be read right now")
        kept = made
    freed = [size for folder in old if folder.name not in kept and (size := _remove(folder)) is not None]
    if freed:
        logger.info("Removed %d leftover app install folders (%.1f MB)", len(freed), sum(freed) / 1_000_000)
    return len(freed), sum(freed)


def clear_caches() -> None:
    """Remove what npm and uv kept for apps like none that is left (U72). An app that is off, or whose setup stopped,
    still counts; while the settings can't be read, the caches stay."""
    from row_bot.mcp_client import config
    from row_bot.plugins import state
    try:
        if config.configuration_recovery_required():
            return
        servers = config.read_saved_configuration().document.get("servers", {})
        plugins = json.dumps(config.read_saved_document(state._STATE_PATH, configuration=False).document)
    except config.McpConfigurationError:
        return
    used = {packages.kind(cfg) for cfg in servers.values()} - {None}
    if '"managed_launch"' in plugins:  # A package's own server has one: which kind is not worth a mistake.
        used |= {"npm", "pypi"}
    packages.forget_caches(used)


def start(*, delay: float = _DELAY) -> threading.Timer:
    """Clear the leftovers in the background, a while after start-up."""
    def run() -> None:
        try:
            clear()
            clear_caches()
        except Exception as error:
            logger.warning("Unfinished app installs couldn't be cleared (%s)", type(error).__name__)
    timer = threading.Timer(delay, run)
    timer.name, timer.daemon = "app-install-leftovers", True
    timer.start()
    return timer
