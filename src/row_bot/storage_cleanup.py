"""Row-Bot's own leftovers, cleaned up in the idle pass by one rule (S4).

Of each kind below, the newest 3 always stay, and any other older than 30 days is deleted: copies a restore set
aside, crash reports, logs from Row-Bot's old name, and temporary ``.part`` files a write or download left
behind. Sandboxes unused for 30 days go too, after a week's notice (``sandboxes.sweep_idle``).

Nothing else is ever touched: never the person's chats, files, media, models or backups, never Learning's data,
never a sandbox's own folder (its own Row-Bot cleans up after itself), and never a link. Video drafts are the
video projects' own to keep. Each pass that deletes something, or gives a sandbox notice, says so in Activity.

Copies of memory.db kept before a change go by their own recorded date (``memory_backups``), and what is kept of a
removed document by its own (``removed_copies``).

Document processing copies the person set aside in Settings › Storage (``document_copies``) are deleted here 30
days later; Settings › Storage can put them back until then, or delete them at once.

Settings › Storage frees one area now by the same rule (``free_up``), after showing what goes (``leftovers``).
Only there, as the person's own choice, does the rule reach the backups in the workspace's Backups folder: they
are the person's safety net, so the daily pass leaves them. It also offers, once, to delete the second copies of
received files kept before 5.5 (``DUPLICATES``; S2's tidy).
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
# The Storage page's areas these are freed from (S1).
BACKUPS, LOGS, DUPLICATES = "backups", "logs", "duplicates"
_DUPLICATE_WORDS = ("duplicate received file", "duplicate received files")


@dataclass(frozen=True)
class _Kind:
    words: tuple[str, str]  # Said in Activity, one and more: "1 crash report", "2 crash reports".
    area: str
    folder: Path
    name: re.Pattern[str]
    daily: bool = True  # False: only when the person frees its area in Settings › Storage, never the daily pass.


@dataclass(frozen=True)
class Leftover:
    """One of Row-Bot's own leftovers the rule takes now."""
    words: tuple[str, str]
    area: str
    path: Path
    size: int


def _kinds(data: Path, workspace: Path | None) -> list[_Kind]:
    from row_bot.profile_restore import ASIDE_PREFIX

    kinds = [
        _Kind(("copy set aside by a restore", "copies set aside by a restore"), BACKUPS, data,
              re.compile(re.escape(ASIDE_PREFIX) + r".+")),
        _Kind(("crash report", "crash reports"), LOGS, data / "crashes", re.compile(r".+")),
        _Kind(("log from Row-Bot's old name", "logs from Row-Bot's old name"), LOGS, data, re.compile(r"thoth_.+")),
    ]
    if workspace is not None:
        kinds.append(_Kind(("backup", "backups"), BACKUPS, workspace / "Backups",
                           re.compile(r"Row-Bot backup .+\.zip(?:\.partial)?"), daily=False))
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


def duplicate_received_files() -> list[Path]:
    """Copies in Row-Bot's inbox of files sent in chat apps that are also, byte for byte, in the workspace's Received
    Files: before 5.5 each was kept twice (S2). Only the inbox copy is Row-Bot's to delete; never a link."""
    import filecmp

    from row_bot.data_paths import get_row_bot_data_dir

    workspace = _workspace()
    inbox = get_row_bot_data_dir(create=False) / "inbox"
    if workspace is None or _linked(inbox):
        return []
    received: dict[int, list[Path]] = {}
    try:
        for path in (workspace / "Received Files").iterdir():
            if path.is_file() and not _linked(path):
                received.setdefault(path.stat().st_size, []).append(path)
        copies = [path for path in inbox.iterdir() if path.is_file() and not _linked(path)]
    except OSError:
        return []
    found = []
    for copy in copies:
        try:
            if any(filecmp.cmp(copy, twin, shallow=False) for twin in received.get(copy.stat().st_size, [])):
                found.append(copy)
        except OSError:
            continue
    return found


def leftovers(*, area: str | None = None, now: float | None = None) -> list[Leftover]:
    """What the rule takes now, in one area (``BACKUPS``, ``LOGS``) or, for the daily pass, all but the person's
    backups: of each kind, past the newest ``KEEP_NEWEST``, those older than ``OLDER_THAN_DAYS``. ``DUPLICATES``
    (only when asked for by name, never in the daily pass): every duplicate received file."""
    from row_bot.data_paths import downloads_dir, get_row_bot_data_dir
    from row_bot.video_projects import projects_root

    if area == DUPLICATES:
        return [Leftover(_DUPLICATE_WORDS, DUPLICATES, path, _size(path)) for path in duplicate_received_files()]

    moment = time.time() if now is None else now
    data = get_row_bot_data_dir(create=False)
    groups = [(kind.words, kind.area, _entries(kind)) for kind in _kinds(data, _workspace())
              if kind.daily or area == kind.area]
    roots = [data] + [folder for folder in [downloads_dir()] if folder.resolve() != data.resolve()]
    parts = _part_files([root for root in roots if root.is_dir()], skip={projects_root()})  # Video drafts: lane 4's.
    groups.append((("unfinished temporary file", "unfinished temporary files"), LOGS, parts))
    return [Leftover(words, kind_area, path, _size(path)) for words, kind_area, paths in groups
            if area in (None, kind_area) for path in _old_ones(paths, moment)]


def counted(items: list[Leftover]) -> list[tuple[str, int]]:
    """Each kind as said, with its size: [("2 crash reports", 14_000_000), ...]."""
    totals: dict[tuple[str, str], list[int]] = {}
    for item in items:
        totals.setdefault(item.words, []).append(item.size)
    return [(f"{len(sizes)} {words[len(sizes) > 1]}", sum(sizes)) for words, sizes in totals.items()]


def _delete_all(items: list[Leftover]) -> list[Leftover]:
    return [item for item in items if _delete(item.path)]


def _say_deleted(gone: list[Leftover], stays: str = f"The newest {KEEP_NEWEST} of each are kept.") -> None:
    from row_bot import disk_space

    if not gone:
        return
    listed = ", ".join(words for words, _size in counted(gone))
    freed = sum(item.size for item in gone)
    _note("Cleaned up Row-Bot's old leftovers", f"Deleted {listed} ({disk_space.size_words(freed)}). {stays}")
    logger.info("Cleaned up Row-Bot's leftovers: %s, %d bytes", listed, freed)


def free_up(area: str, *, now: float | None = None) -> list[Leftover]:
    """Settings › Storage › Free up (S1): the rule now, in one area; what was deleted, said in Activity too."""
    gone = _delete_all(leftovers(area=area, now=now))
    if area == DUPLICATES:
        _say_deleted(gone, "Their copies in Received Files stay.")
    else:
        _say_deleted(gone)
    return gone


def _copies_words(kinds: list[str], sizes: list[int]) -> str:
    from row_bot import document_copies

    return ", ".join(words for _kind, words, _size in document_copies.counted(kinds, sizes))


def set_aside_document_copies(*, now: float | None = None) -> list:
    """Settings › Storage › Free up for the document processing copies: set aside for 30 days, said in Activity."""
    from row_bot import disk_space, document_copies

    moved = document_copies.set_aside(now=now)
    if moved:
        size = sum(copy.size for copy in moved)
        when = time.strftime("%d %b %Y", time.strptime(document_copies.deleted_on(now), "%Y-%m-%d")).lstrip("0")
        _note("Set aside document processing copies",
              f"Set aside {_copies_words([copy.kind for copy in moved], [copy.size for copy in moved])} "
              f"({disk_space.size_words(size)}). They're deleted on {when}; until then Settings › Storage › "
              "Document copies can put them back.")
    return moved


def _say_held_deleted(gone: list, why: str) -> None:
    from row_bot import disk_space

    if gone:
        size = sum(item.size for item in gone)
        _note("Deleted document processing copies",
              f"Deleted {_copies_words([item.kind for item in gone], [item.size for item in gone])} "
              f"({disk_space.size_words(size)}) {why}.")


def delete_held_document_copies() -> list:
    """Settings › Storage: delete what is set aside now, as the person's choice; said in Activity."""
    from row_bot import document_copies

    gone = document_copies.delete_held()
    _say_held_deleted(gone, "set aside earlier")
    return gone


def delete_removed_copies(copy_id: str | None = None, *, last_text: bool = False):
    """Settings › Storage › Delete the copy now, for one removed document or all; said in Activity. How it went, as
    ``removed_copies.Deleted``."""
    from row_bot import disk_space, removed_copies

    done = removed_copies.delete_now(copy_id, last_text=last_text)
    if (gone := done.gone) and gone[0].last_text:
        _note("Deleted an earlier search index",
              f"Deleted an earlier search index you chose ({disk_space.size_words(gone[0].size)}).")
    elif gone:
        listed = "the copy of a removed document" if len(gone) == 1 else f"{len(gone)} copies of removed documents"
        _note("Deleted copies of removed documents",
              f"Deleted {listed} ({disk_space.size_words(sum(copy.size for copy in gone))}).")
    return done


def clean_up(*, now: float | None = None) -> dict[str, int]:
    """Apply the rule to each kind, and the idle-sandbox rule; what went, as counts by kind and bytes freed."""
    from row_bot import sandboxes

    moment = time.time() if now is None else now
    gone = _delete_all(leftovers(now=moment))
    _say_deleted(gone)
    try:
        from row_bot import document_copies

        expired = document_copies.delete_held(older_than_days=document_copies.HOLD_DAYS, now=moment)
        _say_held_deleted(expired, f"set aside {document_copies.HOLD_DAYS} days ago")
    except Exception:
        logger.warning("Set-aside document processing copies weren't checked", exc_info=True)
        expired = []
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
    counts: dict[str, int] = {}
    for item in gone:
        counts[item.words[1]] = counts.get(item.words[1], 0) + 1
    return {**counts, "bytes_freed": sum(item.size for item in gone) + sum(item.size for item in expired),
            "document_copies_deleted": len(expired), "sandboxes_deleted": len(deleted),
            "sandboxes_noticed": len(noticed)}
