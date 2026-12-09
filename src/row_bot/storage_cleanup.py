"""Row-Bot's own leftovers, cleaned up in the idle pass by one rule (S4).

Of each kind below, the newest 3 always stay, and any other older than 30 days is deleted: copies a restore set
aside, crash reports, copies of the memory database kept before a change, backups in the workspace's Backups
folder, logs from Row-Bot's old name, and temporary ``.part`` files a write or download left behind. Sandboxes
unused for 30 days go too, after a week's notice (``sandboxes.sweep_idle``).

Nothing else is ever touched: never the person's chats, files, media or models, never Learning's data, never a
sandbox's own folder (its own Row-Bot cleans up after itself), and never a link. Video drafts are the video
projects' own to keep. Each pass that deletes something, or gives a sandbox notice, says so in Activity.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

KEEP_NEWEST = 3
OLDER_THAN_DAYS = 30
_DAY = 86400.0


@dataclass(frozen=True)
class _Kind:
    words: tuple[str, str]  # Said in Activity, one and more: "1 crash report", "2 crash reports".
    folder: Path
    name: re.Pattern[str]


def _kinds(data: Path, workspace: Path | None) -> list[_Kind]:
    from row_bot.profile_restore import ASIDE_PREFIX

    kinds = [
        _Kind(("copy set aside by a restore", "copies set aside by a restore"), data,
              re.compile(re.escape(ASIDE_PREFIX) + r".+")),
        _Kind(("crash report", "crash reports"), data / "crashes", re.compile(r".+")),
        _Kind(("copy of the memory database", "copies of the memory database"), data, re.compile(r"memory\.db\.pre-.+")),
        _Kind(("log from Row-Bot's old name", "logs from Row-Bot's old name"), data, re.compile(r"thoth_.+")),
    ]
    if workspace is not None:
        kinds.append(_Kind(("backup", "backups"), workspace / "Backups",
                           re.compile(r"Row-Bot backup .+\.zip(?:\.partial)?")))
    return kinds


def _linked(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def _entries(kind: _Kind) -> list[Path]:
    try:
        return [path for path in kind.folder.iterdir() if kind.name.fullmatch(path.name) and not _linked(path)]
    except OSError:
        return []


def _part_files(roots: list[Path], skip: set[Path]) -> list[Path]:
    """Every ``.part`` file under these folders, leaving out Learning's, the sandboxes', those in *skip* and any
    link."""
    found: list[Path] = []
    for root in roots:
        for folder, names, files in os.walk(root):
            names[:] = [name for name in names if not name.startswith("learning") and name != "sandboxes"
                        and not _linked(Path(folder) / name) and Path(folder) / name not in skip]
            found.extend(Path(folder) / name for name in files if name.endswith(".part"))
    return found


def _size(path: Path) -> int:
    try:
        if path.is_dir():
            return sum(item.stat().st_size for item in path.rglob("*") if item.is_file() and not item.is_symlink())
        return path.stat().st_size
    except OSError:
        return 0


def _old_ones(paths: list[Path], now: float) -> list[Path]:
    """The rule: past the newest ``KEEP_NEWEST``, those older than ``OLDER_THAN_DAYS``."""
    dated = []
    for path in paths:
        try:
            dated.append((path.stat().st_mtime, path))
        except OSError:
            continue
    dated.sort(key=lambda item: item[0], reverse=True)
    cutoff = now - OLDER_THAN_DAYS * _DAY
    return [path for moment, path in dated[KEEP_NEWEST:] if moment < cutoff]


def _delete(path: Path) -> bool:
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        return True
    except OSError:
        logger.debug("A leftover couldn't be deleted (in use?)", exc_info=True)
        return False


def _workspace() -> Path | None:
    try:
        from row_bot.application.conversation_creation import configured_workspace_root

        return configured_workspace_root()
    except Exception:
        return None


def _note(label: str, summary: str) -> None:
    from row_bot import activity_log

    activity_log.record(activity_log.ToolCall(
        call_id=f"storage-cleanup-{uuid.uuid4().hex}", tool="storage_cleanup",
        decisions=({"stage": "decided", "label": label, "description": summary},)))


def clean_up(*, now: float | None = None) -> dict[str, int]:
    """Apply the rule to each kind, and the idle-sandbox rule; what went, as counts by kind and bytes freed."""
    from row_bot import disk_space, sandboxes
    from row_bot.data_paths import downloads_dir, get_row_bot_data_dir
    from row_bot.video_projects import projects_root

    moment = time.time() if now is None else now
    data = get_row_bot_data_dir(create=False)
    groups = [(kind.words, _entries(kind)) for kind in _kinds(data, _workspace())]
    roots = [data] + [folder for folder in [downloads_dir()] if folder.resolve() != data.resolve()]
    parts = _part_files([root for root in roots if root.is_dir()], skip={projects_root()})  # Video drafts: lane 4's.
    groups.append((("unfinished temporary file", "unfinished temporary files"), parts))
    counts: dict[tuple[str, str], int] = {}
    freed = 0
    for words, paths in groups:
        for path in _old_ones(paths, moment):
            size = _size(path)
            if _delete(path):
                counts[words] = counts.get(words, 0) + 1
                freed += size
    if counts:
        listed = ", ".join(f"{count} {words[count > 1]}" for words, count in counts.items())
        _note("Cleaned up Row-Bot's old leftovers",
              f"Deleted {listed} ({disk_space.size_words(freed)}). The newest {KEEP_NEWEST} of each are kept.")
        logger.info("Cleaned up Row-Bot's leftovers: %s, %d bytes", counts, freed)
    try:
        deleted, noticed = sandboxes.sweep_idle(now=moment)
    except Exception:
        logger.warning("Idle sandboxes weren't checked", exc_info=True)
        deleted, noticed = [], []
    for name in deleted:
        _note("Deleted an unused sandbox",
              f'Deleted the sandbox "{name}": it wasn\'t used for {sandboxes.IDLE_DAYS} days.')
    for name, when in noticed:
        _note("A sandbox will be deleted",
              f'The sandbox "{name}" hasn\'t been used for {sandboxes.IDLE_DAYS - sandboxes.NOTICE_DAYS} days. '
              f"It will be deleted on {time.strftime('%d %b', time.localtime(when)).lstrip('0')} unless it's "
              "started before then.")
    return {**{words[1]: count for words, count in counts.items()}, "bytes_freed": freed, "sandboxes_deleted": len(deleted), "sandboxes_noticed": len(noticed)}
