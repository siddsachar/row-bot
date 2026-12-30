"""What Row-Bot keeps of the documents the person removed, for 30 days (5.6).

Removing a document moves its saved source to ``document_ingestion/retired/<removal>``; Remove all, and rebuilding
the search index, set a whole index aside beside the one in use. Each such folder has a record in ``kept_copies``'
``document_removals``, named after the folder, that says when it goes: ``kept_copies.sweep`` then deletes the folder
and the record, and the person can do it sooner in Settings › Storage. A folder without a record, kept by an earlier
version or by a removal cut short, gets one at the next sweep: its 30 days start then.

With it go the document's other copies in ``document_ingestion``, whatever made them (``document_copies.of_document``):
a second name of its source an interrupted finish needed, an unfinished upload, a processing copy, also one set aside
by hand. A document whose only copies left are such ones has a record like any other.

Only a folder with one of Row-Bot's own names for these is ever deleted, found from the record's name and never from
what the record says. Of a source's folder only the files Row-Bot put there go. A folder stays while its removal
isn't finished, while a document in the library reads from it, while the list of documents can't be read, while it
is an earlier index and there's none in use, and while a link is on the way to it. The wiki vault's own copy of a
document has a record too, ``vault-<removal>`` (``removed_vault_copies``). One document's index goes with its
removal; one that couldn't is deleted at the next sweep, for the person already removed that document.

An index a rebuild set aside can be the last to have a document nobody removed (``earlier_indexes``). It gets a date
only when every document in it is accounted for, which is asked again just before it is deleted. Until then, or while
that can't be told, its record has ``last_text`` instead of a date: it stays, and goes only when the person, told so,
deletes it. The indexes Remove all set aside have only what the person removed: ``vector_store.retired-<removal>``,
and the two 4.6.0 named by the time (nothing else in that version made them).

A list of documents that was damaged, which Row-Bot set aside as ``document_ingestion/jobs.corrupt-<time>.db`` before
it started a new one, can hold the notes of removed documents. It goes the same way, but never while there is no list
in use, nor while a document is being read.
"""
from __future__ import annotations

from collections.abc import Iterator
import contextlib
from dataclasses import dataclass, field
import json
import logging
import math
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any

from row_bot import document_copies, earlier_indexes, file_replace, kept_copies, memory_backups, removed_vault_copies
from row_bot.data_paths import get_row_bot_data_dir

logger = logging.getLogger(__name__)

_SOURCE = re.compile(r"[a-f0-9]{32}")
_INDEX = re.compile(r"vector_store\.(?:retired-(?P<removal>[a-f0-9]{32})|(?:retired|legacy-backup)-\d{8}T\d{6})"
                    r"|document_index\.(?:retired-\d{8}T\d{6}|rebuild-backup-[a-f0-9]{32})")
_DAMAGED = re.compile(r"jobs\.corrupt-\d{8}T\d{6}(?:-[a-f0-9]{8})?")  # A file, with ".db" after it.
_REMOVED_INDEX = re.compile(r".+-([a-f0-9]{32})")
_RECORD = re.compile(rf"{_SOURCE.pattern}|{_INDEX.pattern}|{_DAMAGED.pattern}|{removed_vault_copies.RECORD.pattern}")


@dataclass(frozen=True)
class Copy:
    copy_id: str
    words: str
    size: int
    deleted_on: str  # ISO date, or "" while its date can't be right (a clock that was wrong) or can't be read.
    before_update: bool
    last_text: bool = False  # It may be the last to have a document's text, so it stays until the person deletes it.


@dataclass
class _Library:
    removals: dict[str, str | None] = field(default_factory=dict)  # Each removal and how far it got.
    targets: dict[str, str] = field(default_factory=dict)  # Each removal's document.
    names: dict[str, tuple[str, str]] = field(default_factory=dict)  # Its document's name, and its file's.
    documents: set[str] = field(default_factory=set)
    sources: set[tuple[str, str]] = field(default_factory=set)  # The last two folders of each saved source.
    kept: dict[str, Path] = field(default_factory=dict)  # A finished document's own file.
    vault_copies: dict[str, dict[str, str]] = field(default_factory=dict)  # What each removal set aside in a vault.
    folders: dict[str, list[Path]] | None = None  # Every document's folders, listed once.
    there: bool = False  # Whether there is a list at all.
    reading: bool = False  # Whether a document is being read now.


@dataclass
class Deleted:
    """How "Delete the copy now" went, for the copies asked for."""

    gone: list[Copy] = field(default_factory=list)
    left: int = 0  # Still there: a file open in another app, say.
    away: int = 0  # In a vault whose folder isn't there now.
    edited: list[str] = field(default_factory=list)  # Copies in the vault the person edited: theirs, so they stay.
    last_text: int = 0  # Earlier indexes that turned out to have the last text of a document: they stay.


def _data() -> Path:
    return get_row_bot_data_dir(create=False)


def _records() -> Path:
    return kept_copies.folder(kept_copies.DOCUMENT_REMOVALS)


def _record(copy_id: str) -> Path:
    return _records() / f"{copy_id}.json"


def _place(copy_id: str) -> Path | None:
    if _SOURCE.fullmatch(copy_id):
        return _data() / "document_ingestion" / "retired" / copy_id
    if _DAMAGED.fullmatch(copy_id):
        return _data() / "document_ingestion" / f"{copy_id}.db"
    return _data() / copy_id if _INDEX.fullmatch(copy_id) else None


def _linked(place: Path) -> bool:
    return any(document_copies._linked(step) for step in (place, *place.parents) if _data() in step.parents)


def _there(place: Path) -> bool:
    return os.path.lexists(place)


def _library(removal_id: str = "") -> _Library | None:
    """What the list of documents says, read only, of one removal or all; ``None`` while it is there and can't be
    read."""
    path = _data() / "document_ingestion" / "jobs.db"
    found = _Library()
    if not path.is_file():
        return found
    try:
        with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)) as conn:
            found.there = True
            found.reading = conn.execute("SELECT EXISTS(SELECT 1 FROM document_jobs WHERE status IN "
                                         "('indexing','extracting'))").fetchone()[0] == 1
            for document_id, stored_name, staged_path in conn.execute(
                    "SELECT document_id, stored_name, staged_path FROM document_records "
                    "WHERE ?='' OR document_id=? OR instr(staged_path, ?) OR "
                    "document_id=(SELECT target FROM document_removals WHERE id=?)", (removal_id,) * 4):
                found.documents.add(str(document_id))
                home = tuple(re.split(r"[\\/]", str(staged_path))[-3:-1])
                found.sources.add(home)
                if home == ("completed", str(document_id)) and Path(str(stored_name)).name == stored_name:
                    found.kept[str(document_id)] = path.parent.joinpath(*home, stored_name)
            for removal_id, target, snapshot, result in conn.execute(
                    "SELECT id, target, snapshot, result FROM document_removals WHERE ?='' OR id=? OR "
                    "target=(SELECT target FROM document_removals WHERE id=?) ORDER BY created_at, rowid",
                    (removal_id,) * 3):
                found.removals[removal_id] = _of(result).get("status")
                if target != "*":
                    found.targets[removal_id] = str(target)
                record = _of(_of(snapshot).get("record"))
                found.names[removal_id] = (str(record.get("original_name") or ""), str(record.get("stored_name") or ""))
                if in_vault := removed_vault_copies.about(removal_id, _of(result), record):
                    found.vault_copies[removal_id] = in_vault
    except sqlite3.Error as error:
        logger.warning("The document list couldn't be read to check removed copies (%s)", type(error).__name__)
        return None
    return found


def _of(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return {}
    return value if isinstance(value, dict) else {}


def _needed(copy_id: str, library: _Library) -> bool:
    """Whether something still reads this folder: a removal that isn't finished, or a document in the library. An
    earlier index is needed until there's one in use: a rebuild cut short left the only one there. So is a damaged
    list, and nothing is taken from beside the list in use while a document is being read."""
    if _DAMAGED.fullmatch(copy_id):
        in_use = _data() / "document_ingestion" / "jobs.db"
        return not library.there or library.reading or os.path.samefile(in_use, in_use.with_name(f"{copy_id}.db"))
    named = _INDEX.fullmatch(copy_id)
    if named and named["removal"] is None:
        from row_bot.document_index import CORPUS_MANIFEST_NAME  # Search's own libraries: only when there is one.

        if not (_data() / "document_index" / CORPUS_MANIFEST_NAME).is_file():
            return True
    removal = named["removal"] if named else copy_id
    target = library.targets.get(removal)
    return (library.removals.get(removal, "complete") != "complete" or copy_id in library.documents
            or (target is not None and (target in library.documents or any(
                library.removals[other] != "complete" for other, its in library.targets.items() if its == target)))
            or ("retired", copy_id) in library.sources)


def _own_files(copy_id: str, place: Path, library: _Library) -> list[str]:
    """The files Row-Bot itself put in a removed source's folder."""
    stored_name = library.names.get(copy_id, ("", ""))[1]

    def own(name: str) -> bool:
        if stored_name:
            return name == stored_name or (name.startswith(f".{stored_name}.") and name.endswith(".retiring"))
        return bool(document_copies.STORED_NAME.fullmatch(name))  # Its removal isn't known any more.

    return sorted(path.name for path in place.iterdir()
                  if own(path.name) and path.is_file() and not document_copies._linked(path))


def _about(copy_id: str, place: Path, library: _Library, *, before_update: bool = False) -> dict[str, Any] | None:
    """What the record of a folder says, or ``None`` when nothing in the folder is Row-Bot's to delete."""
    source = bool(_SOURCE.fullmatch(copy_id))
    try:
        files = _own_files(copy_id, place, library) if source and _there(place) else []
    except OSError:  # Can't be read now: it is listed all the same, and looked into when it goes.
        files = None
    if source and files == [] and not _others(copy_id, library):
        return None
    return {"schema_version": 1, "copy_id": copy_id, "files": files,
            "name": document_copies._shown(library.names.get(copy_id, ("", ""))[0]) if source else "",
            "before_update": before_update, "undo_until": kept_copies.now() + kept_copies.KEEP_SECONDS}


def _last_text(place: Path, *, thorough: bool = False) -> dict[str, Any] | None:
    """How many documents only this rebuilt index still has, ``0`` when that can't be told; ``None`` when each one
    in it is accounted for."""
    try:
        found = earlier_indexes.only_in(place, thorough=thorough)
    except Exception as error:
        logger.warning("An earlier search index stays: what is in it can't be told (%s)", type(error).__name__)
        return {"documents": 0, "thorough": thorough}
    return {"documents": len(found), "thorough": thorough} if found else None


def _decide(copy_id: str, place: Path, held: dict[str, Any], *, thorough: bool = False) -> bool:
    """Give a rebuilt index its 30 days, or write down why it stays; whether it may go. Once reading all of search's
    text showed one missing, only reading it all again can clear it."""
    before = held.get("last_text")
    thorough = thorough or (isinstance(before, dict) and before.get("thorough") is True)
    last = _last_text(place, thorough=thorough)
    about = {"schema_version": 1, "copy_id": copy_id, "files": [], "name": "",
             "before_update": held.get("before_update") is True}
    if last is None:
        if kept_copies.goes_at(held) is None:
            _write(_record(copy_id), {**about, "undo_until": kept_copies.now() + kept_copies.KEEP_SECONDS})
        return True
    if last != before:
        kept_copies.write(_record(copy_id), {**about, "last_text": last})
    return False


def _others(copy_id: str, library: _Library) -> list[Path]:
    """The other files Row-Bot made for the document of a removal, whatever made them, or a link in their place. One
    set aside by hand is listed as such, not here."""
    target = library.targets.get(copy_id) if _SOURCE.fullmatch(copy_id) else None
    if not target:
        return []
    if library.folders is None:
        library.folders = document_copies.by_document()
    stored_name = library.names.get(copy_id, ("", ""))[1]
    return [path for folder in library.folders.get(target, ())
            for path in ([folder] if _linked(folder) else document_copies.own_files(folder, stored_name))]


def _set_aside(library: _Library | None) -> Iterator[tuple[str, Path]]:
    sources = {path.name: path for path in document_copies._children(_data() / "document_ingestion" / "retired")
               if _SOURCE.fullmatch(path.name)}
    yield from sources.items()
    # A document whose saved source is gone, or never was, can have other copies left: its last removal dates them.
    targets = library.targets if library is not None else {}
    dated = {targets[copy_id] for copy_id in sources if copy_id in targets}
    for copy_id in {target: copy_id for copy_id, target in targets.items() if target not in dated}.values():
        if (place := _place(copy_id)) is not None and _others(copy_id, library):
            yield copy_id, place
    for path in document_copies._children(_data()):
        if _INDEX.fullmatch(path.name):
            yield path.name, path
    for path in document_copies._children(_data() / "document_ingestion"):
        if path.suffix == ".db" and _DAMAGED.fullmatch(path.stem):
            yield path.stem, path


def _write(record: Path, about: dict[str, Any]) -> None:
    """Save a record whose 30 days start now. A clock that shows a time before this version was made is wrong: the
    30 days would be over once it is put right, so the next sweep dates the copy instead."""
    if kept_copies.now() < memory_backups.MADE:
        logger.warning("The computer's clock is behind: %s isn't dated yet", record.stem)
        return
    kept_copies.write(record, about)


def _date(copy_id: str, place: Path, library: _Library, *, before_update: bool = False) -> None:
    kind = (place.is_file() if _DAMAGED.fullmatch(copy_id)
            else place.is_dir() or (not _there(place) and bool(_others(copy_id, library))))
    if _record(copy_id).exists() or _linked(place) or not kind or _needed(copy_id, library):
        return
    if earlier_indexes.REBUILT.fullmatch(copy_id):
        _decide(copy_id, place, {"before_update": before_update})
        return
    about = _about(copy_id, place, library, before_update=before_update)
    if about is not None:
        _write(_record(copy_id), about)


def _date_vault_copy(removal_id: str, library: _Library, *, before_update: bool = False) -> None:
    record, held = _record(f"vault-{removal_id}"), library.vault_copies.get(removal_id)
    if held is None or library.removals.get(removal_id) != "complete" or record.exists():
        return
    try:
        own = removed_vault_copies.files(removal_id, held).own
    except OSError:  # Can't be read now: it is listed all the same, and only goes once it is read and not edited.
        own = removed_vault_copies.files(removal_id, held, check=False).own
    if not own:  # Gone, edited since, or in a vault that is away.
        return
    _write(record, {"schema_version": 1, "copy_id": record.stem, **held,
                               "name": document_copies._shown(library.names[removal_id][0]),
                               "before_update": before_update,
                               "undo_until": kept_copies.now() + kept_copies.KEEP_SECONDS})


def keep(removal_id: str) -> None:
    """Start the 30 days of what a finished removal set aside. Never raises: the next sweep does it otherwise."""
    try:
        library = _library(removal_id)
        for copy_id in (removal_id, f"vector_store.retired-{removal_id}"):
            place = _place(copy_id)
            if library is not None and place is not None:
                _date(copy_id, place, library)
        if library is not None:
            _drop_second_names(library)
            _date_vault_copy(removal_id, library)
    except Exception as error:
        logger.warning("A removed document's copy isn't dated yet (%s)", type(error).__name__)


def sweep() -> None:
    """Delete the indexes of removed documents that couldn't go with them, and date what has no record yet."""
    library = _library()
    if library is None:
        return
    _delete_left_indexes(library)
    _drop_second_names(library)
    first = not _records().is_dir()  # Everything found by the first sweep was kept by a version before this one.
    for copy_id, place in _set_aside(library):
        try:
            _date(copy_id, place, library, before_update=first)
        except OSError as error:
            logger.warning("A removed document's copy isn't dated yet (%s)", type(error).__name__)
    for removal_id in library.vault_copies:
        try:
            _date_vault_copy(removal_id, library, before_update=first)
        except OSError as error:
            logger.warning("A removed document's copy in the vault isn't dated yet (%s)", type(error).__name__)


def _drop_second_names(library: _Library) -> None:
    """Finishing a document gave its saved source a second name, which earlier versions never took away. It goes while
    the same file is there under its own name: of a document in the library, or as what a removal keeps."""
    removed = {target: copy_id for copy_id, target in library.targets.items()
               if library.removals.get(copy_id) == "complete" and (_place(copy_id) or Path()).is_dir()}
    for folder in document_copies._children(_data() / "document_ingestion" / "recovery_orphans"):
        document_id = folder.name.removeprefix("finalize-")
        if document_id == folder.name:
            continue
        kept = library.kept.get(document_id)
        if kept is None and document_id in removed:
            place, stored_name = _place(removed[document_id]), library.names[removed[document_id]][1]
            kept = place / stored_name if stored_name and Path(stored_name).name == stored_name else None
        try:
            if kept is not None and not _linked(kept):
                document_copies.drop_second_names(document_id, kept)
        except OSError as error:
            logger.warning("A document's second name is still there (%s): the next sweep tries again",
                           type(error).__name__)


def _delete_left_indexes(library: _Library) -> None:
    for path in document_copies._children(_data() / "document_index" / "retired"):
        named = _REMOVED_INDEX.fullmatch(path.name)
        if (named is None or library.removals.get(named[1], "complete") != "complete"
                or _linked(path) or not document_copies._plain_tree(path)):
            continue
        try:
            file_replace.remove_tree(path)
        except OSError as error:
            logger.warning("A removed document's index is still there (%s): the next sweep tries again",
                           type(error).__name__)


def redate(record: Path, held: dict[str, Any] | None) -> bool:
    """A record that doesn't say when its folder goes: give it 30 days from now. True when no folder is left, or when
    the sweep makes the record again from the list of documents."""
    if _in_vault(record):
        if held is None:
            return _library() is not None
        _write(record, {**held, "undo_until": kept_copies.now() + kept_copies.KEEP_SECONDS})
        return False
    place = _place(record.stem)
    if place is None:
        return True
    if not _there(place):
        library = _library(record.stem) if _SOURCE.fullmatch(record.stem) else _Library()
        if library is None or not _others(record.stem, library):
            return library is not None
    if earlier_indexes.REBUILT.fullmatch(record.stem):
        library = _library()
        if library is not None and not _linked(place) and not _needed(record.stem, library):
            _decide(record.stem, place, held or {})
        return False
    if held is not None:
        _write(record, {**held, "undo_until": kept_copies.now() + kept_copies.KEEP_SECONDS})
        return False
    library = _library()
    about = _about(record.stem, place, library) if library is not None and not _linked(place) else None
    if about is not None:
        _write(record, about)
    return False


def _in_vault(record: Path) -> str:
    """The removal a record of a vault's copy is about, or nothing for another record."""
    named = removed_vault_copies.RECORD.fullmatch(record.stem)
    return named[1] if named else ""


def is_record(path: Path) -> bool:
    return path.parent == _records() and path.suffix == ".json" and bool(_RECORD.fullmatch(path.stem))


def delete_files(record: Path) -> bool:
    """Delete what a record is about; False when it is still there, or still needed, and the record must stay."""
    if removal_id := _in_vault(record):
        library = _library(removal_id)
        return (library is not None and not _needed(removal_id, library)
                and removed_vault_copies.delete(removal_id, kept_copies.read(record) or {}))
    copy_id, place = record.stem, _place(record.stem)
    if place is None or not (_there(place) or _SOURCE.fullmatch(copy_id)):
        return True
    named = _INDEX.fullmatch(copy_id)
    library = _library((named["removal"] or "") if named else copy_id)
    if library is None or _needed(copy_id, library):
        return False
    if _linked(place):
        logger.warning("A removed document's copy stays: a link is on the way to it")
        return False
    if _SOURCE.fullmatch(copy_id):
        # Only names in the folder itself: what the record says never leads out of it.
        if _there(place):
            listed = (kept_copies.read(record) or {}).get("files")
            ours = listed if isinstance(listed, list) else _own_files(copy_id, place, library)
            for path in list(place.iterdir()):
                if path.name in ours and path.is_file() and not document_copies._linked(path):
                    file_replace.unlink(path)
            with contextlib.suppress(OSError):  # Something that isn't Row-Bot's is in it: that stays.
                place.rmdir()
        return _delete_others(copy_id, library)
    if _DAMAGED.fullmatch(copy_id):
        file_replace.unlink(place)
        return True
    if not document_copies._plain_tree(place):
        logger.warning("A search index set aside stays: it holds a link")
        return False
    if earlier_indexes.REBUILT.fullmatch(copy_id):
        held = kept_copies.read(record) or {}
        if held.get("asked") is not True and not _decide(copy_id, place, held, thorough=True):
            return False
    file_replace.remove_tree(place)
    return True


def _delete_others(copy_id: str, library: _Library) -> bool:
    """The document's other copies; False while one is left, so its page doesn't say they are deleted."""
    left, target = False, library.targets.get(copy_id)
    removals = {removal_id for removal_id, its in library.targets.items() if its == target}
    for place in document_copies.of_document(target, removals) if target else []:
        if not document_copies.delete_own_files(place, library.names.get(copy_id, ("", ""))[1]):
            logger.warning("A removed document's other copy stays: a link is in it, or on the way to it")
            left = True
    return not left


def places() -> list[Path]:
    """Every folder and vault file kept now, for the size of its Storage area."""
    library = _library()
    return ([path for copy_id, place in _set_aside(library) if _record(copy_id).is_file()
             for path in _folders(copy_id, place, library)]
            + [path for _removal_id, _held, paths in _vault_kept() for path in paths])


def _folders(copy_id: str, place: Path, library: _Library | None) -> list[Path]:
    others = _others(copy_id, library) if library is not None else []
    return [path for path in (place, *others) if _there(path) and not _linked(path)]


def _vault_kept() -> Iterator[tuple[str, dict[str, Any], list[Path]]]:
    """Each removal with a dated copy in the vault that is there now: what its record says, and the files."""
    for record in document_copies._children(_records()):
        removal_id = _in_vault(record) if is_record(record) else ""
        if not removal_id:
            continue
        held = _said(record)
        try:
            paths = removed_vault_copies.files(removal_id, held or {}, check=False).own
        except OSError:
            paths = []
        if held is not None and (paths or not held):
            yield removal_id, held, paths


def _said(record: Path) -> dict[str, Any] | None:
    """What a record says: ``{}`` while it can't be read or is damaged, so its copy is listed without a day, and
    ``None`` when there is no record."""
    try:
        return kept_copies.read(record) or {}
    except FileNotFoundError:
        return None
    except OSError as error:
        logger.warning("The record %s can't be read now (%s)", record.name, type(error).__name__)
        return {}


def kept() -> list[Copy]:
    """What is kept of removed documents, the first to go first. A document's own copy and the vault's are one."""
    from row_bot import storage_areas

    held_by_id: dict[str, tuple[dict[str, Any], int]] = {}
    library = _library()
    for copy_id, place in _set_aside(library):
        held = _said(_record(copy_id))
        if held is not None and (folders := _folders(copy_id, place, library)):
            held_by_id[copy_id] = held, storage_areas.size_of(folders, [])
    for removal_id, held, paths in _vault_kept():
        size = storage_areas.size_of(paths, [])
        other, other_size = held_by_id.get(removal_id, (held, 0))
        later = max(held, other, key=lambda item: kept_copies.goes_at(item) or 0)
        held_by_id[removal_id] = later, size + other_size
    found: list[tuple[float, Copy]] = []
    for copy_id, (held, size) in held_by_id.items():
        until, name = kept_copies.goes_at(held), held.get("name")
        last = held.get("last_text") if earlier_indexes.REBUILT.fullmatch(copy_id) else None
        words = (_last_words(last) if last is not None else "Earlier search index" if _INDEX.fullmatch(copy_id)
                 else "Damaged list of documents" if _DAMAGED.fullmatch(copy_id)
                 else document_copies._shown(name) if isinstance(name, str) and name
                 else "Removed document")
        # A day that passed while the copy stays (kept_copies.first_days) was a wrong clock's.
        far = until is None or kept_copies.is_far_ahead(held) or (
            held.get("before_update") is True and kept_copies.is_over(held))
        # One that stays comes first: only the first of a long list are shown.
        found.append((-math.inf if last is not None else math.inf if until is None else until,
                      Copy(copy_id, words, size, "" if far else time.strftime("%Y-%m-%d", time.localtime(until)),
                           held.get("before_update") is True, last is not None)))
    return [copy for _until, copy in sorted(found, key=lambda item: (item[0], item[1].copy_id))]


def _last_words(last: Any) -> str:
    count = last.get("documents") if isinstance(last, dict) else None
    if type(count) is not int or count < 1:
        return "Earlier search index: Row-Bot can't tell which documents it has"
    return ("Earlier search index: has the text of "
            + ("1 document that is" if count == 1 else f"{count:,} documents that are") + " no longer in search")


def _found_last_text(copy_id: str) -> bool:
    """Whether an index that had a date turns out to have the last text of a document, now that it is to go."""
    record = _record(copy_id)
    return bool(earlier_indexes.REBUILT.fullmatch(copy_id) and record.is_file() and not kept_copies.remove(record)
                and "last_text" in (_said(record) or {}))


def delete_now(copy_id: str | None = None, *, last_text: bool = False) -> Deleted:
    """"Delete the copy now", for one or (``None``) all of them, with the vault's copy of each. One that can't go now
    (open in another app, say, or in a vault on an unplugged drive) is due at once, so the next sweeps try it again.

    An earlier index that may be the last to have a document's text goes only by itself, and only when the person was
    told that (*last_text*)."""
    done = Deleted()
    for copy in kept():
        if (copy.last_text if copy_id is None else copy.copy_id != copy_id):
            continue
        if copy.last_text and last_text:
            record = _record(copy.copy_id)
            kept_copies.write(record, {**(_said(record) or {}), "asked": True, "undo_until": kept_copies.now()})
        elif copy.last_text or _found_last_text(copy.copy_id):
            done.last_text += 1
            continue
        in_vault, stays, away = _record(f"vault-{copy.copy_id}"), 0, 0
        edited = _edited(in_vault) if in_vault.is_file() else []
        for record in (_record(copy.copy_id), in_vault):
            if record.is_file() and not kept_copies.remove(record):
                _due_now(record)
                if record == in_vault and _vault_away(record):
                    away = 1
                else:
                    stays = 1
        if not in_vault.is_file():
            done.edited += edited
        done.left += stays
        done.away += away and not stays
        if not stays and not away:
            done.gone.append(copy)
    return done


def _edited(record: Path) -> list[str]:
    """Where in the vault the person's edited copy is, as the vault's own path. Its second name isn't told."""
    try:
        removal_id = _in_vault(record)
        found = removed_vault_copies.files(removal_id, kept_copies.read(record) or {}).edited
    except OSError:
        return []
    named = [path for path in found if not path.name.endswith(".retiring")] or found
    return ["/".join(path.parts[-4:]) for path in named]


def _vault_away(record: Path) -> bool:
    try:
        return removed_vault_copies.is_away(kept_copies.read(record) or {})
    except OSError:
        return False


def _due_now(record: Path) -> None:
    try:
        held = kept_copies.read(record)
        if held is not None and not kept_copies.is_over(held):
            kept_copies.write(record, {**held, "undo_until": kept_copies.now()})
    except OSError as error:
        logger.warning("A removed document's copy keeps its date (%s)", type(error).__name__)
