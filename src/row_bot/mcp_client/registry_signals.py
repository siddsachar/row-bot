"""Quality signals shipped beside the Registry snapshot; searches only ever read a local copy.

Release preparation writes them (``scripts/build_catalog_signals.py``): for each source
repository the snapshot names, its stars, last push, whether it is archived, the
repository it was forked from and its licence; for each Registry record, when its
first version was published and how many versions it has. The file is xz-compressed JSON
lines: a header, then one line per repository and per record. ``prepare`` copies it once
per release into a small SQLite file in the data folder, so the app looks a name up on
disk and never holds them all. Signals are as fresh as the installed release: updating a
catalog refreshes Registry records only, and Row-Bot never asks GitHub for any of this itself.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
import hashlib
from itertools import groupby
import json
import logging
import lzma
from pathlib import Path
import sqlite3
import threading
from uuid import uuid4

from row_bot import file_replace
from row_bot.integrations import pack

SHIPPED = pack.part("registry_signals.json.xz")
SCHEMA = 2  # 2: JSON lines, read one at a time.
MAX_BYTES = 64 * 1024 * 1024
MAX_LINE = 64 * 1024
log = logging.getLogger(__name__)
_LOCAL = threading.local()
_TABLES = """
CREATE TABLE repositories(name TEXT PRIMARY KEY, stars INTEGER NOT NULL, pushed INTEGER NOT NULL, archived INTEGER NOT NULL,
    parent TEXT NOT NULL, licence TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE records(name TEXT PRIMARY KEY, first INTEGER NOT NULL, versions INTEGER NOT NULL) WITHOUT ROWID;
"""


@dataclass(frozen=True)
class Repository:
    stars: int
    pushed: int  # Seconds since the epoch; 0 when unknown.
    archived: bool
    parent: str  # The repository it was forked from (``host/owner/repo``), or "".
    licence: str
    fork: bool = False  # A fork whose parent is listed too: worked out when it is read.


def encode(*, captured_at: float, snapshot_digest: str, repositories: dict[str, Repository],
           records: dict[str, tuple[int, int]]) -> bytes:
    """The file's bytes: the same signals always give the same bytes."""
    rows = [{"schema_version": SCHEMA, "captured_at": captured_at, "snapshot_digest": snapshot_digest,
             "repositories": len(repositories), "records": len(records)},
            *([name, r.stars, r.pushed, int(r.archived), r.parent, r.licence] for name, r in sorted(repositories.items())),
            *([name, *found] for name, found in sorted(records.items()))]
    text = "\n".join(json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False) for row in rows) + "\n"
    return lzma.compress(text.encode("utf-8"), preset=9)


def read_header(path: Path | None = None) -> dict:
    """What the file says of itself: when it was read, for which snapshot, and how much it holds."""
    path = path or SHIPPED
    if path.is_symlink():
        raise ValueError("invalid_registry_signals")
    with lzma.open(path, "rb") as stream:
        header = json.loads(stream.readline(MAX_LINE))
    if not isinstance(header, dict) or header.get("schema_version") != SCHEMA \
            or any(type(header.get(key)) is not int or header[key] < 0 for key in ("repositories", "records")):
        raise ValueError("invalid_registry_signals")
    return header


@lru_cache(4)
def _digest(path: str, stamp: int, size: int) -> str:
    try:
        read_header(Path(path))
        with open(path, "rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()[:16]
    except FileNotFoundError:
        return ""
    except (OSError, ValueError, EOFError, lzma.LZMAError) as exc:
        log.warning("Registry signals are unreadable; search ranks without them: %s", type(exc).__name__)
        return ""


def digest() -> str:
    """Changes with the shipped signals, so the index ranks with the current ones; "" without any."""
    try:
        found = SHIPPED.stat()
    except OSError:
        return ""
    return _digest(str(SHIPPED), found.st_mtime_ns, found.st_size)


def _copy(create: bool = False) -> Path | None:
    from row_bot.integrations.index import folder
    name = digest()
    return folder(create=create) / f"signals-{name}.sqlite3" if name else None


def _rows(path: Path) -> Iterator[tuple[str, list]]:
    header, left = read_header(path), MAX_BYTES
    with lzma.open(path, "rb") as stream:
        stream.readline(MAX_LINE)
        for number in range(header["repositories"] + header["records"]):
            line = stream.readline(MAX_LINE)
            left -= len(line)
            if not line.endswith(b"\n") or left < 0:
                raise ValueError("invalid_registry_signals")
            row = json.loads(line)
            if number < header["repositories"]:
                yield "repositories", [str(row[0]), int(row[1]), int(row[2]), int(bool(row[3])), str(row[4]), str(row[5])[:64]]
            else:
                yield "records", [str(row[0]), int(row[1]), int(row[2])]
        if stream.readline(MAX_LINE):
            raise ValueError("invalid_registry_signals")


def read_all(path: Path) -> tuple[dict[str, Repository], dict[str, tuple[int, int]]]:
    """Every signal at once, for release preparation: the repositories and the records."""
    found: dict[str, list[list]] = {"repositories": [], "records": []}
    for table, row in _rows(path):
        found[table].append(row)
    return ({name: Repository(stars, pushed, bool(archived), parent, licence)
             for name, stars, pushed, archived, parent, licence in found["repositories"]},
            {name: (first, versions) for name, first, versions in found["records"]})


def _whole(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            return db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        finally:
            db.close()
    except sqlite3.Error:
        return False


def prepare() -> None:
    """Copy the shipped signals into the data folder, once per release (start-up, before the index is built).
    Without a usable file search ranks as if nothing was known."""
    path = _copy()
    if path is None or _whole(path):
        return
    building = _copy(create=True).with_name(path.name + "." + uuid4().hex[:8] + ".building")
    try:
        db = sqlite3.connect(building)
        try:
            db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;" + _TABLES)
            for table, rows in groupby(_rows(SHIPPED), key=lambda found: found[0]):
                places = {"repositories": "?, ?, ?, ?, ?, ?", "records": "?, ?, ?"}[table]
                db.executemany(f"INSERT INTO {table} VALUES ({places})", (row for _, row in rows))  # noqa: S608
            db.commit()
        finally:
            db.close()
        file_replace.replace(building, path)
    except (OSError, ValueError, TypeError, LookupError, EOFError, lzma.LZMAError, sqlite3.Error) as exc:
        log.warning("Registry signals could not be prepared; search ranks without them: %s", type(exc).__name__)
        building.unlink(missing_ok=True)
        return
    for old in path.parent.glob("signals-*"):
        if old != path:
            try:
                old.unlink()
            except OSError:  # Still open in a reader (Windows); removed with a later release.
                pass


def _open() -> sqlite3.Connection | None:
    path = _copy()
    if path is None or not path.is_file():
        return None
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, check_same_thread=False)
    try:
        db.execute("PRAGMA cache_size=-8000")  # A build asks for every name, in no useful order.
        db.execute("SELECT 1 FROM repositories LIMIT 1")
    except sqlite3.Error as exc:  # Start-up makes a damaged copy again.
        log.warning("Registry signals could not be read; search ranks without them: %s", type(exc).__name__)
        db.close()
        return None
    return db


@contextmanager
def reading() -> Iterator[sqlite3.Connection | None]:
    """The prepared copy, open once for everything read inside (None when there is no usable one)."""
    if getattr(_LOCAL, "reading", False):
        yield _LOCAL.db
        return
    _LOCAL.reading, _LOCAL.db = True, _open()
    try:
        yield _LOCAL.db
    finally:
        db, _LOCAL.reading, _LOCAL.db = _LOCAL.db, False, None
        if db is not None:
            db.close()


def during(entries: Iterable) -> Iterator:
    """The same entries, with the prepared copy kept open while they are read."""
    with reading():
        yield from entries


def _one(query: str, name: str) -> tuple | None:
    if not name:
        return None
    try:
        with reading() as db:
            return db.execute(query, (name,)).fetchone() if db is not None else None
    except sqlite3.Error as exc:
        log.warning("Registry signals could not be read: %s", type(exc).__name__)
        return None


def repository(name: str) -> Repository | None:
    """Signals for a normalised repository (``host/owner/repo``), if it was listed at release."""
    found = _one("SELECT stars, pushed, archived, parent, licence, EXISTS(SELECT 1 FROM repositories p WHERE p.name = r.parent)"
                 " FROM repositories r WHERE name = ?", name)
    return Repository(found[0], found[1], bool(found[2]), found[3], found[4], bool(found[5])) if found else None


def record(name: str) -> tuple[int, int]:
    """A Registry record's first publish time (seconds) and version count, or (0, 0)."""
    return _one("SELECT first, versions FROM records WHERE name = ?", name) or (0, 0)
