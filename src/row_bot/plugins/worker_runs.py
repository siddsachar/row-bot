"""The folder each run of a package's Python has as its home (``plugin_worker_runs/<12 hex>``): gone with its program.

A run's folder goes once its own program has ended (``remove``). One that a crash left goes at a later start
(``set_aside``, then ``delete``), only when all of this holds:

1. No running Row-Bot has runs in this data folder: each that starts one holds the lock file shared until it ends.
2. No running program has the folder as its home or works in it: one a crash left behind, or an older Row-Bot's,
   which holds no lock.
3. Its name is one this code gives (or gave, in 5.5), and it is a real folder inside the data folder, reached
   without a link. A link inside it is deleted as a link and never followed.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from uuid import uuid4

from row_bot.data_folder_lock import DataFolderLock

logger = logging.getLogger(__name__)

FOLDER = "plugin_worker_runs"
_RUN = re.compile(r"[a-f0-9]{12}")
_OLDER_RUN = re.compile(r"[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}")  # In a folder named after its package.
_GOING = re.compile(r"\.gone-[a-f0-9]{12}")
_guard = threading.Lock()
_held: dict[Path, DataFolderLock] = {}  # By data folder, for the life of this process.


def _data() -> Path:
    from row_bot.data_paths import get_row_bot_data_dir

    return get_row_bot_data_dir(create=False).absolute()


def _lock(data: Path) -> DataFolderLock:
    return DataFolderLock(data / f"{FOLDER}.lock")


def hold(*, wait: float = 5.0) -> None:
    """Before this process makes a run's folder: from now on no other Row-Bot takes its folders for leftovers. Another
    one's ``set_aside`` is waited for; it only renames."""
    data = _data()
    with _guard:
        if data in _held:
            return
        lock, until = _lock(data), time.monotonic() + wait
        while not lock.acquire(exclusive=False):
            if time.monotonic() > until:
                raise OSError("the folders of package runs are locked")
            time.sleep(0.05)
        _held[data] = lock


def _ours(data: Path, folder: Path) -> bool:
    """Whether *folder* is a real folder that lies where a run's does, with no link on the way."""
    from row_bot.plugins.sandbox import _checked_path

    try:
        _checked_path(data, folder)
        return folder.is_dir()
    except (OSError, ValueError, RuntimeError):
        return False


def _take(data: Path, folder: Path) -> Path | None:
    """Rename *folder* out of the way: all of it or, when something uses it, nothing."""
    going = data / FOLDER / f".gone-{uuid4().hex[:12]}"
    try:
        folder.rename(going)
    except OSError:
        return None
    return going


def delete(folders: Iterable[Path]) -> None:
    """Delete folders that were set aside. What can't be deleted now goes at a later start."""
    for folder in folders:
        shutil.rmtree(folder, ignore_errors=True)


def remove(folder: Path) -> None:
    """Delete the folder of a run whose program has ended."""
    data = _data()
    if folder.parent == data / FOLDER and _RUN.fullmatch(folder.name) and _ours(data, folder):
        going = _take(data, folder)
        delete([going] if going else [])


def _leftovers(data: Path) -> list[Path]:
    root = data / FOLDER
    found = []
    for folder in sorted(root.iterdir()) if _ours(data, root) else []:
        if not _ours(data, folder):
            continue
        if _RUN.fullmatch(folder.name) or _GOING.fullmatch(folder.name):
            found.append(folder)
        else:
            found += [run for run in sorted(folder.iterdir()) if _OLDER_RUN.fullmatch(run.name) and _ours(data, run)]
    return found


def _in_use(root: Path) -> list[Path]:
    """The folders below *root* that running programs have as their home or work in."""
    import psutil

    roots = {root, Path(os.path.realpath(root))}
    used = []
    for process in psutil.process_iter(["cwd", "environ"], ad_value=None):
        environment = process.info["environ"] or {}
        for place in (process.info["cwd"], environment.get("HOME"), environment.get("USERPROFILE")):
            used += [root / Path(place).relative_to(base) for base in roots if place and Path(place).is_relative_to(base)]
    return used


def set_aside() -> list[Path]:
    """At a start, before this process runs any package: take what earlier runs left out of the way, for ``delete``."""
    data = _data()
    with _guard:
        if data in _held or not _leftovers(data):
            return []
        lock = _lock(data)
        if not lock.acquire(exclusive=True):
            return []
        try:
            found = _leftovers(data)
            used = _in_use(data / FOLDER)
            going = [taken for folder in found if not any(place.is_relative_to(folder) for place in used)
                     and (taken := folder if _GOING.fullmatch(folder.name) else _take(data, folder))]
            for older in {folder.parent for folder in found} - {data / FOLDER}:
                if not any(older.iterdir()):
                    older.rmdir()
        finally:
            lock.release()
    if going:
        logger.info("Removing %d folders that earlier package runs left", len(going))
    return going
