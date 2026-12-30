"""Copies Row-Bot made of documents while processing them, and the 30-day hold they go to (R11).

Row-Bot's own ``document_ingestion`` folder keeps, besides each document's saved source:

- ``work/<job>``: the copy parsing took of a document that has since finished ("finished");
- ``work/<id>`` that no document lists, left by documents removed before 5.5.1 ("removed");
- ``recovery_orphans/<name>``: folders start-up or an interrupted finish set aside ("interrupted").

Finishing a document gives its saved source a second name, ``recovery_orphans/finalize-<job>/<random>.source``, for a
finish that is interrupted; it goes once the document is finished (``drop_second_names``).

A removed document's saved source (``retired/<removal>``) goes by its own date (``removed_copies``), and with it every
other copy of that document here (``of_document``), so those aren't listed here; one that a build before that set
aside here ("recovery") keeps the date it was given.

Settings › Storage sets them aside: each folder moves, whole, to ``held/<YYYYmmdd>/<kind>/<name>`` in the same
folder, where it can be put back until the daily pass deletes it 30 days later (``storage_cleanup``'s rule). The
person can also delete what is held at once. Nothing else is touched: never a document that still needs a folder
(one still processing, failed and waiting for its retry, or being removed), never one of a document in the library
whose own saved source isn't in its place (this may be the only copy left), never the search index or a saved
source, never a name Row-Bot doesn't make, and never a folder holding a link.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import time
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from row_bot import file_replace

logger = logging.getLogger(__name__)

HOLD_DAYS = 30
_DAY = 86400.0
FINISHED, REMOVED, INTERRUPTED, RECOVERY = "finished", "removed", "interrupted", "recovery"
KINDS = (FINISHED, REMOVED, INTERRUPTED, RECOVERY)
# Said in Storage and Activity, one and more.
WORDS = {
    FINISHED: ("processing copy of a finished document", "processing copies of finished documents"),
    REMOVED: ("copy from a document removed earlier", "copies from documents removed earlier"),
    INTERRUPTED: ("copy set aside after interrupted processing", "copies set aside after interrupted processing"),
    RECOVERY: ("recovery copy of a removed document", "recovery copies of removed documents"),
}
# Said after the document's name in the held list: "Launch checklist.md · processing copy".
SHORT = {FINISHED: "processing copy", REMOVED: "processing copy", INTERRUPTED: "processing copy",
         RECOVERY: "recovery copy"}
_ID = re.compile(r"(?:upload_)?[a-f0-9]{32}")  # "upload_": added in the app.
_ORPHAN = re.compile(r"(?:(?:work|staging)-[A-Za-z0-9_-]{1,128}-\d{8}T\d{12}|finalize-(?:upload_)?[a-f0-9]{32})")
_JOB_IN = re.compile(r"(?:work|staging)-([A-Za-z0-9_-]{1,128})-\d{8}T\d{12}|finalize-((?:upload_)?[a-f0-9]{32})")
_SECOND_NAME = re.compile(r"[a-f0-9]{32}\.source")
_NAMED = re.compile(r"[A-Za-z0-9_-]{1,128}")
_HOMES = ("staging", "work", "completed", "recovery_orphans")
STORED_NAME = re.compile(r".+-[a-zA-Z0-9_-]{10}(?:\.[^.]*)?", re.DOTALL)  # document_jobs.collision_safe_stored_name
_NAME_LENGTH = 120
_DAY_NAME = re.compile(r"\d{8}")
HOLD_ID = re.compile(r"(\d{8})-(finished|removed|interrupted|recovery)-([A-Za-z0-9_-]{1,200})")


@dataclass(frozen=True)
class Copy:
    kind: str
    path: Path
    size: int


@dataclass(frozen=True)
class Held:
    hold_id: str
    kind: str
    path: Path
    size: int
    deleted_on: str  # ISO date the daily pass deletes it.
    name: str = ""  # The document's name, when the queue still knows it.


def root() -> Path:
    from row_bot.data_paths import get_row_bot_data_dir

    return get_row_bot_data_dir(create=False) / "document_ingestion"


def held_root() -> Path:
    return root() / "held"


def _home(kind: str) -> Path:
    base = root()
    return {FINISHED: base / "work", REMOVED: base / "work", INTERRUPTED: base / "recovery_orphans",
            RECOVERY: base / "retired"}[kind]


def _linked(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def _plain_tree(path: Path) -> bool:
    """A real folder, holding no link anywhere: a moved or deleted folder never reaches past itself."""
    if _linked(path) or not path.is_dir():
        return False
    for folder, names, files in os.walk(path):
        for name in (*names, *files):
            if _linked(Path(folder) / name):
                return False
    return True


def _held_place(path: Path) -> bool:
    """A held folder where Row-Bot put it, and nowhere else: ``held/<YYYYmmdd>/<kind>/<plain name>``, directly, with
    no link or junction on the way (the ingestion folder, the hold, the day, the kind) or anywhere inside it."""
    kind, day = path.parent, path.parent.parent
    return (day.parent == held_root() and bool(_DAY_NAME.fullmatch(day.name)) and kind.name in KINDS
            and bool(HOLD_ID.fullmatch(f"{day.name}-{kind.name}-{path.name}"))
            and not any(_linked(step) for step in (root(), held_root(), day, kind)) and _plain_tree(path))


def _home_place(kind: str) -> bool:
    """Where a kind is put back to: a real folder in the ingestion folder, not a link or junction."""
    return not _linked(root()) and not _linked(_home(kind))


def _size(path: Path) -> int:
    total = 0
    for folder, _names, files in os.walk(path):
        for name in files:
            with contextlib.suppress(OSError):
                total += (Path(folder) / name).stat().st_size
    return total


def _children(folder: Path) -> list[Path]:
    try:
        return sorted(folder.iterdir(), key=lambda path: path.name)
    except OSError:
        return []


def _state() -> dict | None:
    """What the queue's database says, read only: each document's status, which have their searchable record, and
    which removals finished. None when there's no database (nothing was ever processed) or it can't be read."""
    path = root() / "jobs.db"
    if not path.is_file():
        return None
    try:
        with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)) as conn:
            jobs = dict(conn.execute("SELECT id, status FROM document_jobs").fetchall())
            records = {row[0]: (row[1], row[2]) for row in conn.execute(
                "SELECT document_id, stored_name, size_bytes FROM document_records")}
            removals = {}
            for removal_id, target, result in conn.execute("SELECT id, target, result FROM document_removals"):
                try:
                    status = json.loads(result or "{}").get("status")
                except (ValueError, AttributeError):
                    status = None
                removals[removal_id] = (target, status)
    except sqlite3.Error:
        logger.warning("The document queue couldn't be read to find processing copies", exc_info=True)
        return None
    return {"jobs": jobs, "records": records, "removals": removals}


def _document_id(kind: str, folder: str) -> str:
    """The document a folder belongs to, by Row-Bot's own name for it."""
    if kind != INTERRUPTED:
        return folder
    match = _JOB_IN.fullmatch(folder)
    return (match.group(1) or match.group(2)) if match else ""


def _only_copy(kind: str, folder: str, records: dict[str, tuple[str, int]]) -> bool:
    """Whether this may hold the last copy of a document in the library: its own source isn't in its place."""
    document = _document_id(kind, folder)
    if kind == RECOVERY or document not in records:
        return False
    stored_name, size = records[document]
    for home in ("completed", "staging"):
        source = root() / home / document / stored_name
        try:
            if source.is_file() and source.stat().st_size == size:
                return False
        except OSError:
            continue
    return True


def _same_file(path: Path, kept: Path) -> bool:
    if os.path.samefile(path, kept):
        return True
    if path.stat().st_size != kept.stat().st_size:
        return False
    hashes = []
    for file in (path, kept):
        with file.open("rb") as handle:
            hashes.append(hashlib.file_digest(handle, "sha256").digest())
    return hashes[0] == hashes[1]


def drop_second_names(document_id: str, kept: Path) -> bool:
    """Delete the names a finish gave a document's saved source, now that the same file is there as *kept*; whether
    none is left. Anything else in that folder, or a link on the way, stays."""
    folder = root() / "recovery_orphans" / f"finalize-{document_id}"
    if not os.path.lexists(folder):
        return True
    if any(_linked(step) for step in (root(), folder.parent, folder, kept)) or not kept.is_file():
        return False
    for path in _children(folder):
        if (_SECOND_NAME.fullmatch(path.name) and not _linked(path) and path.is_file() and _same_file(path, kept)):
            file_replace.unlink(path)
    with contextlib.suppress(OSError):
        folder.rmdir()
    return not folder.exists()


def _document_of(home: str, name: str) -> str:
    """The document a folder in one of the four homes is about, by the name Row-Bot gives it; empty for another's."""
    if home != "recovery_orphans":
        return name if _NAMED.fullmatch(name) else ""
    if name.startswith("finalize-"):
        name = name.removeprefix("finalize-")
        return name if _NAMED.fullmatch(name) else ""
    return _document_id(INTERRUPTED, name)


def by_document() -> dict[str, list[Path]]:
    """Every document's folders here, besides a removal's own ``retired/<removal>`` and what was set aside by hand.
    Each home is listed once."""
    found: dict[str, list[Path]] = {}
    for home in _HOMES:
        for path in _children(root() / home):
            if document_id := _document_of(home, path.name):
                found.setdefault(document_id, []).append(path)
    return found


def of_document(document_id: str, removals: Collection[str]) -> list[Path]:
    """One removed document's folders here, with what was set aside by hand, also of its *removals*."""
    if not _NAMED.fullmatch(document_id):
        return []  # Named by its file, from before 4.6.0: it has none.
    folders = [root() / home / document_id for home in _HOMES[:-1]]
    folders += [path for path in _children(root() / _HOMES[-1]) if _document_of(_HOMES[-1], path.name) == document_id]
    for day in _children(held_root()):
        for kind in _children(day) if _DAY_NAME.fullmatch(day.name) else ():
            folders += [path for path in _children(kind) if (
                path.name in removals if kind.name == RECOVERY
                else kind.name in KINDS and _document_id(kind.name, path.name) == document_id)]
    return [path for path in folders if os.path.lexists(path)]


def own_files(folder: Path, stored_name: str = "") -> list[Path]:
    """The files Row-Bot itself put in a document's folder. All of a processing folder is Row-Bot's; beside a source
    it is the source, by *stored_name* when that is known, and what an upload or a finish that was cut short left."""
    if _linked(folder):
        return []
    if folder.parent.name in ("work", FINISHED, REMOVED) or folder.name.startswith("work-"):
        return [Path(inner) / name for inner, _names, files in os.walk(folder) for name in files]

    def own(name: str) -> bool:
        if _SECOND_NAME.fullmatch(name):
            return folder.name.startswith("finalize-")
        for ending in (".uploading", ".retiring"):
            if name.startswith(".") and name.endswith(ending):
                name = name[1:].removesuffix(ending)
                name = name[:-33] if re.fullmatch(r".+\.[a-f0-9]{32}", name) else name
        return name == stored_name if stored_name else bool(STORED_NAME.fullmatch(name))

    return [path for path in _children(folder) if own(path.name) and path.is_file() and not _linked(path)]


def delete_own_files(folder: Path, stored_name: str = "") -> bool:
    """Delete them, and the folder with them unless something that isn't Row-Bot's is in it; False when a link is."""
    way = [step for step in folder.parents if step == root() or root() in step.parents]
    if root() not in way or any(_linked(step) for step in way) or not _plain_tree(folder):
        return False
    if folder.parent.name in ("work", FINISHED, REMOVED) or folder.name.startswith("work-"):
        file_replace.remove_tree(folder)
        return True
    for path in own_files(folder, stored_name):
        file_replace.unlink(path)
    with contextlib.suppress(OSError):
        folder.rmdir()
    return True


def _names() -> dict[str, str]:
    """Each document's name by its id, and each removal's by its own: what the queue still knows, read only."""
    path = root() / "jobs.db"
    if not path.is_file():
        return {}
    names: dict[str, str] = {}
    try:
        with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)) as conn:
            for table, column in (("document_jobs", "id"), ("document_records", "document_id")):
                names.update(conn.execute(f"SELECT {column}, original_name FROM {table}").fetchall())  # noqa: S608
            for removal_id, target, snapshot in conn.execute("SELECT id, target, snapshot FROM document_removals"):
                try:
                    record = json.loads(snapshot or "{}").get("record") or {}
                    name = record.get("original_name") if isinstance(record, dict) else None
                except (ValueError, AttributeError):
                    name = None
                if isinstance(name, str) and name:
                    names.setdefault(removal_id, name)
                    names.setdefault(target, name)
    except sqlite3.Error:
        logger.debug("The document queue couldn't be read for the held copies' names", exc_info=True)
        return {}
    return {key: value for key, value in names.items() if isinstance(key, str) and isinstance(value, str)}


def _shown(name: str) -> str:
    """A document's name as the list shows it: one line, no control characters, and not too long."""
    plain = " ".join("".join(" " if ord(char) < 32 or ord(char) == 127 else char for char in name).split())
    return plain if len(plain) <= _NAME_LENGTH else plain[: _NAME_LENGTH - 1].rstrip() + "…"


def _document_name(kind: str, folder: str, names: dict[str, str]) -> str:
    folder = _document_id(kind, folder)
    return _shown(names.get(folder, "")) if folder else ""


def found() -> list[Copy]:
    """The copies Row-Bot can set aside now, by kind; nothing while the queue can't be read."""
    state = _state()
    if state is None:
        return []
    jobs, records, removals = state["jobs"], state["records"], state["removals"]
    removing = {target for target, _status in removals.values()}  # Removed ones go by their removal's own date.
    picked: list[tuple[str, Path]] = []
    for path in _children(_home(FINISHED)):
        name = path.name
        if not _ID.fullmatch(name) or name in removing:
            continue
        if jobs.get(name) == "completed" and name in records:
            picked.append((FINISHED, path))
        elif name not in jobs:
            picked.append((REMOVED, path))
    for path in _children(_home(INTERRUPTED)):
        if not _ORPHAN.fullmatch(path.name):
            continue
        if _document_id(INTERRUPTED, path.name) in removing:
            continue
        if path.name.startswith("finalize-"):
            job = path.name.removeprefix("finalize-")
            # An interrupted finish reads it until its document is finished, or gone.
            if job in jobs and not (jobs[job] == "completed" and job in records):
                continue
        picked.append((INTERRUPTED, path))
    return [Copy(kind, path, _size(path)) for kind, path in picked
            if not _only_copy(kind, path.name, records) and _plain_tree(path)]


def _day(now: float) -> str:
    return time.strftime("%Y%m%d", time.localtime(now))


def _deleted_on(day: str) -> str:
    held = time.mktime(time.strptime(day, "%Y%m%d"))
    return time.strftime("%Y-%m-%d", time.localtime(held + HOLD_DAYS * _DAY + 3600))


def deleted_on(now: float | None = None) -> str:
    """The date what is set aside now is deleted."""
    return _deleted_on(_day(time.time() if now is None else now))


def set_aside(*, now: float | None = None) -> list[Copy]:
    """Move what ``found`` lists now into the hold; what moved."""
    day = _day(time.time() if now is None else now)
    moved = []
    for copy in found():
        destination = held_root() / day / copy.kind / copy.path.name
        try:
            if destination.exists():
                continue
            # Each step checked before it's made: never a folder made, or a copy moved, through a link.
            for step in (root(), held_root(), destination.parent.parent, destination.parent):
                if _linked(step):
                    logger.warning("The hold for processing copies is a link, so nothing is set aside")
                    return moved
                step.mkdir(exist_ok=True)
            os.replace(copy.path, destination)
        except OSError:
            logger.debug("A processing copy couldn't be set aside (in use?)", exc_info=True)
            continue
        moved.append(copy)
    return moved


def held(*, now: float | None = None) -> list[Held]:
    """What is in the hold, newest first."""
    items = []
    if _linked(root()) or _linked(held_root()):
        return []
    names = _names()
    for day in reversed(_children(held_root())):
        if not _DAY_NAME.fullmatch(day.name) or _linked(day):
            continue
        for kind in KINDS:
            if _linked(day / kind):
                continue
            for path in _children(day / kind):
                hold_id = f"{day.name}-{kind}-{path.name}"
                if _held_place(path):
                    items.append(Held(hold_id, kind, path, _size(path), _deleted_on(day.name),
                                      _document_name(kind, path.name, names)))
    return items


def put_back(hold_id: str) -> str:
    """Move one held folder back where it was: ``restored``, ``taken`` (something has its name there now) or
    ``gone`` (no longer held)."""
    match = HOLD_ID.fullmatch(hold_id or "")
    if match is None:
        return "gone"
    day, kind, name = match.groups()
    source = held_root() / day / kind / name
    if not _held_place(source):
        return "gone"
    destination = _home(kind) / name
    if destination.exists() or _linked(destination) or not _home_place(kind):
        return "taken"
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, destination)
    except OSError:
        logger.warning("A held processing copy couldn't be put back", exc_info=True)
        return "taken"
    return "restored"


def _remove(path: Path) -> bool:
    if not _held_place(path):
        return False
    try:
        shutil.rmtree(path)
        return True
    except OSError:
        logger.debug("A held processing copy couldn't be deleted (in use?)", exc_info=True)
        return False


def delete_held(*, older_than_days: int | None = None, now: float | None = None) -> list[Held]:
    """Delete what is held: all of it (the person's Delete now), or what has been held *older_than_days* (the daily
    pass); what was deleted. An emptied day folder goes too. One that may be the last copy of a document in the
    library stays held, and so does everything while the queue is there but can't say."""
    state = _state()
    if state is None and (root() / "jobs.db").exists():
        return []
    records = state["records"] if state else {}
    moment = time.time() if now is None else now
    today = time.strftime("%Y-%m-%d", time.localtime(moment))
    gone = []
    for item in held(now=moment):
        if older_than_days is not None and item.deleted_on > today:
            continue
        if _only_copy(item.kind, item.path.name, records):
            logger.warning("A held copy stays: the document is in the library and its own source is missing")
            continue
        if _remove(item.path):
            gone.append(item)
    if _linked(root()) or _linked(held_root()):
        return gone
    for day in _children(held_root()):
        if _DAY_NAME.fullmatch(day.name) and not _linked(day):
            for kind in _children(day):
                if _linked(kind):
                    continue
                with contextlib.suppress(OSError):
                    kind.rmdir()
            with contextlib.suppress(OSError):
                day.rmdir()
    return gone


def counted(kinds: list[str], sizes: list[int]) -> list[tuple[str, str, int]]:
    """Each kind as said, with its size: [("finished", "2 processing copies of finished documents", 14_000_000)]."""
    totals: dict[str, list[int]] = {}
    for kind, size in zip(kinds, sizes):
        totals.setdefault(kind, []).append(size)
    return [(kind, f"{len(totals[kind])} {WORDS[kind][len(totals[kind]) > 1]}", sum(totals[kind]))
            for kind in KINDS if kind in totals]
