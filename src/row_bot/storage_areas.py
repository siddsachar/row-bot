"""Settings › Storage (S1): what Row-Bot keeps, by area, with each area's size.

Each area is a list of folders and files; its size is summed in the background (a big models folder takes a while)
and kept until something changes it, so the page never waits. Links are never followed, and nothing is counted
twice: Learning's runtime is Learning's, the workspace's Backups folder is the backups'.

An area's one action is what the person can do about it: free up Row-Bot's own leftovers by the clean-up rule
(``storage_cleanup``), or set aside the document processing copies for 30 days (``document_copies``) and delete what
is kept of removed documents before its date (``removed_copies``), move the models and runtimes
(``downloads_location``), open its folder, or manage it on its own page. Nothing here deletes the person's chats, files, media or models.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

logger = logging.getLogger(__name__)

Action = Literal["free_up", "move", "open", "apps", "learning", "sandboxes"]
# Sizes older than this are summed again when the page is next opened; until then the page shows these.
STALE_SECONDS = 30.0
DOCUMENTS = "documents"


@dataclass(frozen=True)
class Area:
    area_id: str
    label: str
    explanation: str
    action: Action
    # (what to count, what to leave out of it), and the folder "Open folder" opens.
    parts: Callable[[], tuple[list[Path], list[Path]]]
    folder: Callable[[], Path | None] = lambda: None


def _data() -> Path:
    from row_bot.data_paths import get_row_bot_data_dir

    return get_row_bot_data_dir(create=False)


def _workspace() -> Path | None:
    from row_bot import storage_cleanup

    return storage_cleanup._workspace()


def _starting(folder: Path, *prefixes: str) -> list[Path]:
    try:
        return [path for path in folder.iterdir() if path.name.startswith(prefixes)]
    except OSError:
        return []


def _chats() -> tuple[list[Path], list[Path]]:
    data, workspace = _data(), _workspace()
    own = [data / name for name in ("media", "recordings", "thread_ui", "memory_vectors", "vector_store", "vault",
                                    "document_index", "document_ingestion")]
    own += _starting(data, "threads.db", "memory.db") + [data / "inbox"]
    leave = _starting(data, "memory.db.pre-") + _duplicates()[0] + _document_copies()[0]
    if workspace is not None:
        own.append(workspace)
        leave.append(workspace / "Backups")
    return own, leave


def _models() -> tuple[list[Path], list[Path]]:
    from row_bot.data_paths import DOWNLOAD_FOLDERS, STAYS_IN_DATA_FOLDER, downloads_dir

    root = downloads_dir()
    return [root / name for name in DOWNLOAD_FOLDERS], [_data() / name for name in STAYS_IN_DATA_FOLDER]


def _duplicates() -> tuple[list[Path], list[Path]]:
    from row_bot.storage_cleanup import duplicate_received_files

    return duplicate_received_files(), []


def _document_copies() -> tuple[list[Path], list[Path]]:
    from row_bot import document_copies, removed_copies

    return ([copy.path for copy in document_copies.found()] + [document_copies.held_root()]
            + removed_copies.places()), []


def _apps() -> tuple[list[Path], list[Path]]:
    data = _data()
    return [data / name for name in ("mcp_packages", "mcp_servers", "installed_plugins", "plugin_data")], []


def _learning() -> tuple[list[Path], list[Path]]:
    from row_bot.data_paths import STAYS_IN_DATA_FOLDER

    data = _data()
    return _starting(data, "learning") + [data / name for name in STAYS_IN_DATA_FOLDER], []


def _sandboxes() -> tuple[list[Path], list[Path]]:
    from row_bot.sandboxes import sandboxes_root

    return [sandboxes_root()], []


def _videos() -> tuple[list[Path], list[Path]]:
    from row_bot.video_projects import projects_root

    return [projects_root()], []


def _backups() -> tuple[list[Path], list[Path]]:
    from row_bot.profile_restore import ASIDE_PREFIX

    data, workspace = _data(), _workspace()
    own = _starting(data, ASIDE_PREFIX, "memory.db.pre-")
    if workspace is not None:
        own.append(workspace / "Backups")
    return own, []


def _logs() -> tuple[list[Path], list[Path]]:
    data = _data()
    own = [data / name for name in ("logs", "crashes", "catalogs")]
    own += _starting(data, "launcher.log", "thoth_")
    own += [path for path in _starting(data, "") if path.name.endswith("_cache.json")]
    return own, []


def _backups_folder() -> Path | None:
    workspace = _workspace()
    return workspace / "Backups" if workspace is not None else None


AREAS: tuple[Area, ...] = (
    Area("chats", "Chats and files", "Your chats, memory, attachments and the files in your workspace.", "open",
         _chats, lambda: _workspace()),
    Area("models", "Models and runtimes",
         "Local models, voices, ffmpeg, browsers and the other tools Row-Bot downloads.", "move", _models),
    Area("apps", "Apps", "What your apps installed and keep. Removing an app deletes what it installed.", "apps", _apps),
    Area("learning", "Learning", "What Learning keeps to learn from, and its model versions.", "learning",
         _learning),
    Area("sandboxes", "Sandboxes", "Each sandbox's own chats, data and workspace.", "sandboxes", _sandboxes),
    Area("videos", "Videos", "Your video projects and their drafts.", "open", _videos,
         lambda: _videos()[0][0]),
    Area("backups", "Backups", "Backups, and copies Row-Bot kept before a restore or a memory change.", "free_up",
         _backups, _backups_folder),
    Area("logs", "Logs and caches", "Logs, crash reports, catalogs Row-Bot keeps to start faster, and unfinished "
         "temporary files.", "free_up", _logs, lambda: _data() / "logs"),
    # R11: shown only while there are some, set aside for 30 days rather than deleted.
    Area(DOCUMENTS, "Document copies", "Copies Row-Bot made of your documents while processing them, and what it "
         "keeps for 30 days of documents you removed. Your documents, and finding things in them, stay as they are.",
         "free_up", _document_copies),
    # S2's one-time tidy: the page shows it only while there are some.
    Area("duplicates", "Duplicate received files", "Second copies Row-Bot kept of files sent to you in chat apps.",
         "free_up", _duplicates),
)
MOST_LISTED = 500  # Removed documents, the first to go first; Delete all copies now takes every one.
FREE_UP_AREAS = frozenset(area.area_id for area in AREAS if area.action == "free_up")


def area(area_id: str) -> Area | None:
    return next((item for item in AREAS if item.area_id == area_id), None)


def _linked(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def size_of(paths: list[Path], leave: list[Path]) -> int:
    """The bytes in *paths* (files, or folders walked without following links), leaving out *leave*. A file with two
    names (hard links, as a removed document's copy has) counts once."""
    skip = {os.path.normcase(os.path.abspath(path)) for path in leave}
    total, pending, counted = 0, list(paths), set()
    while pending:
        path = pending.pop()
        if os.path.normcase(os.path.abspath(path)) in skip:
            continue
        try:
            if _linked(path):
                continue
            if path.is_dir():
                pending.extend(Path(entry.path) for entry in os.scandir(path))
            elif path.is_file():
                found = path.stat()
                if found.st_nlink > 1:
                    if (found.st_dev, found.st_ino) in counted:
                        continue
                    counted.add((found.st_dev, found.st_ino))
                total += found.st_size
        except OSError:
            continue
    return total


_LOCK = threading.Lock()
_sizes: dict[str, int] = {}
_summed_at = 0.0
_summing = False


def _sum_all() -> None:
    global _summed_at, _summing
    try:
        sizes = {}
        for item in AREAS:
            own, leave = item.parts()
            sizes[item.area_id] = size_of(own, leave)
        with _LOCK:
            _sizes.clear()
            _sizes.update(sizes)
            _summed_at = time.time()
    except Exception:
        logger.warning("Storage sizes weren't worked out", exc_info=True)
    finally:
        with _LOCK:
            _summing = False


def _start_sum() -> None:
    threading.Thread(target=_sum_all, name="storage-sizes", daemon=True).start()


def forget_sizes() -> None:
    """Something changed an area (a free-up, a move): sum the sizes again when the page next asks."""
    global _summed_at
    with _LOCK:
        _summed_at = 0.0


def view(*, now: float | None = None) -> dict:
    """The areas with their sizes, or ``None`` sizes while the first sum runs; starts a sum when they're stale."""
    global _summing
    from row_bot import disk_space
    from row_bot.data_paths import display_path

    moment = time.time() if now is None else now
    with _LOCK:
        start = not _summing and moment - _summed_at > STALE_SECONDS
        if start:
            _summing = True
        sizes, summing = dict(_sizes), _summing
    if start:
        _start_sum()
    data = _data()
    areas = []
    for item in AREAS:
        folder = item.folder()
        areas.append({"area_id": item.area_id, "label": item.label, "explanation": item.explanation,
                      "action": item.action, "size_bytes": sizes.get(item.area_id),
                      "folder": display_path(folder) if folder is not None else ""})
    return {"areas": areas, "summing": summing, "free_bytes": disk_space.free_bytes(data),
            "drive": disk_space.drive_name(data)}


def _documents_plan(goes: list, size: int, *, outcome: str = "") -> dict:
    """The document copies: what Free up sets aside (or set aside), what is held, and what is kept of removed
    documents, each until when."""
    from row_bot import document_copies, removed_copies

    held, removed = document_copies.held(), removed_copies.kept()
    return {"area_id": DOCUMENTS, "goes": goes, "size_bytes": size, "sets_aside": True,
            "deleted_on": document_copies.deleted_on(),
            "held": [{"hold_id": item.hold_id, "words": _held_words(item),
                      "size_bytes": item.size, "deleted_on": item.deleted_on} for item in held],
            "held_bytes": sum(item.size for item in held),
            "removed": [{"copy_id": item.copy_id, "words": item.words, "size_bytes": item.size,
                         "deleted_on": item.deleted_on, "last_text": item.last_text}
                        for item in removed[:MOST_LISTED]],
            "removed_count": len(removed), "removed_bytes": sum(item.size for item in removed),
            "removed_before_update": any(item.before_update for item in removed), "outcome": outcome}


def _held_words(item) -> str:
    """"Launch checklist.md · processing copy", or the kind's words when the document's name is gone."""
    from row_bot import document_copies

    if item.name:
        return f"{item.name} · {document_copies.SHORT[item.kind]}"
    return document_copies.WORDS[item.kind][0].capitalize()


def _copies_goes(copies: list) -> list[dict]:
    from row_bot import document_copies

    return [{"words": words, "size_bytes": size, "kind": kind}
            for kind, words, size in document_copies.counted([copy.kind for copy in copies],
                                                             [copy.size for copy in copies])]


def _changed(area_id: str, freed: int) -> None:
    with _LOCK:
        if area_id in _sizes:
            _sizes[area_id] = max(0, _sizes[area_id] - freed)
    forget_sizes()


def free_up_plan(area_id: str) -> dict:
    """What Free up would delete in this area now, by kind with sizes; what stays is the rule itself."""
    from row_bot import document_copies, storage_cleanup

    if area_id == DOCUMENTS:
        copies = document_copies.found()
        return _documents_plan(_copies_goes(copies), sum(copy.size for copy in copies))
    items = storage_cleanup.leftovers(area=area_id)
    return {"area_id": area_id, "goes": [{"words": words, "size_bytes": size}
                                         for words, size in storage_cleanup.counted(items)],
            "size_bytes": sum(item.size for item in items)}


def free_up(area_id: str) -> dict:
    """Free up the area by the rule now; what went, with its size. The area's size drops by that at once; all are
    summed again in the background. The document processing copies are set aside instead; the area keeps their size
    until they are deleted."""
    from row_bot import storage_cleanup

    if area_id == DOCUMENTS:
        moved = storage_cleanup.set_aside_document_copies()
        forget_sizes()
        return _documents_plan(_copies_goes(moved), sum(copy.size for copy in moved))
    gone = storage_cleanup.free_up(area_id)
    _changed(area_id, sum(item.size for item in gone))
    return {"area_id": area_id, "goes": [{"words": words, "size_bytes": size}
                                         for words, size in storage_cleanup.counted(gone)],
            "size_bytes": sum(item.size for item in gone)}


def put_back(hold_id: str) -> dict:
    """Put one held processing copy back; the area's plan after it, saying how it went."""
    from row_bot import document_copies

    outcome = document_copies.put_back(hold_id)
    forget_sizes()
    copies = document_copies.found()
    return _documents_plan(_copies_goes(copies), sum(copy.size for copy in copies), outcome=outcome)


def delete_removed(copy_id: str | None, *, last_text: bool = False) -> dict:
    """Delete what is kept of one removed document now, or of all of them; the area's plan after it. *last_text* is
    for an earlier search index whose text is nowhere else, once the person was told."""
    from row_bot import document_copies, storage_cleanup

    done = storage_cleanup.delete_removed_copies(copy_id, last_text=last_text)
    _changed(DOCUMENTS, sum(item.size for item in done.gone))
    copies = document_copies.found()
    outcome = ("in_use" if done.left else "vault_away" if done.away else "last_text" if done.last_text
               else "deleted" if done.gone else "gone")
    return {**_documents_plan(_copies_goes(copies), sum(copy.size for copy in copies), outcome=outcome),
            "edited_in_vault": done.edited[:20]}


def delete_held() -> dict:
    """Delete every held processing copy now, as the person's choice; the area's plan after it."""
    from row_bot import document_copies, storage_cleanup

    gone = storage_cleanup.delete_held_document_copies()
    _changed(DOCUMENTS, sum(item.size for item in gone))
    copies = document_copies.found()
    return _documents_plan(_copies_goes(copies), sum(copy.size for copy in copies),
                           outcome="deleted" if gone else "")


def open_folder(area_id: str, opener: Callable[[Path], bool]) -> dict[str, str]:
    """Open the area's folder in the file manager on this computer."""
    item = area(area_id)
    folder = item.folder() if item is not None else None
    if folder is None or not folder.is_dir():
        return {"status": "not_found"}
    return {"status": "opened" if opener(folder) else "unavailable"}
