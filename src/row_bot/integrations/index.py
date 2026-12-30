"""The local Registry mirror: a derived SQLite FTS5 index in the data folder.

It is built at start-up from the shipped snapshot (and rebuilt there when a
release ships a newer one), or from its own rows plus an update the user asked
for, always into a new generation file. The new file serves only after an atomic
pointer swap, so a failed build leaves the previous index in use. Records pass
through one at a time, so a build takes no more memory when the Registry grows.
Searching only reads: it never builds, writes or contacts a source.

The person may go back to an earlier Row-Bot, which must find a list it can read. So
an index's file names carry the number of its shape (``SCHEMA``), and no version
changes another's files: 5.5 has ``registry.json`` and ``registry-*.sqlite3``. A newer
list made there, by an update the person asked for, is taken over at the next start here.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, MutableMapping
from datetime import datetime, timezone
from typing import TYPE_CHECKING
import hashlib
import json
import logging
import lzma
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from uuid import uuid4
import zlib

from row_bot import file_replace
from row_bot.integrations import apps, registry_rules
from row_bot.integrations.safe import write_atomic
from row_bot.mcp_client import registry_signals

if TYPE_CHECKING:
    from row_bot.mcp_client.marketplace import MarketplaceEntry

SCHEMA = 5  # The shape of the tables, the stored records and the pointer: a change of any needs a new number.
log = logging.getLogger(__name__)
# What reading a damaged index raises: not a database, a record that doesn't unpack, or one of another shape.
UNREADABLE = (OSError, ValueError, TypeError, LookupError, AttributeError, sqlite3.Error, zlib.error)
_POINTER, _FILES = f"mirror-{SCHEMA}.json", f"mirror-{SCHEMA}-"
_EARLIER, _EARLIER_POINTER, _EARLIER_FILES = 4, "registry.json", "registry-"  # Row-Bot 5.5's.
_LOCK = threading.RLock()
_READY: dict = {}
_TABLES = """
CREATE TABLE entries(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, title TEXT NOT NULL, app TEXT NOT NULL,
    verified INTEGER NOT NULL, featured INTEGER, setup INTEGER NOT NULL, updated INTEGER NOT NULL, icon TEXT,
    quality INTEGER NOT NULL, hosted INTEGER NOT NULL, sign_in INTEGER NOT NULL, merit REAL NOT NULL,
    stars INTEGER NOT NULL, pushed INTEGER NOT NULL, archived INTEGER NOT NULL, first INTEGER NOT NULL, row BLOB NOT NULL);
CREATE INDEX entries_app ON entries(app) WHERE app != '';
CREATE VIRTUAL TABLE fts USING fts5(name, title, app_names, publisher, about, content='',
    tokenize='unicode61 remove_diacritics 2', prefix='2 3');
"""


def folder(*, create: bool = False) -> Path:
    from row_bot.data_paths import get_row_bot_data_dir
    path = get_row_bot_data_dir(create=create) / "catalogs"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def pointer_file() -> Path:
    """Where the generation in use is named: it changes with the list."""
    return folder() / _POINTER


def pointer() -> dict | None:
    """The generation in use, if its pointer is intact."""
    return _pointed(_POINTER, SCHEMA, _FILES)


def _pointed(name: str, schema: int, files: str) -> dict | None:
    try:
        value = json.loads((folder() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (not isinstance(value, dict) or value.get("schema") != schema
            or not re.fullmatch(re.escape(files) + r"[0-9a-f]{16}\.sqlite3", str(value.get("file")))
            or not (folder() / value["file"]).is_file()):
        return None
    return value


def _earlier() -> dict | None:
    """The list Row-Bot 5.5 has in this data folder. It is only read: 5.5 finds it as it left it."""
    value = _pointed(_EARLIER_POINTER, _EARLIER, _EARLIER_FILES)
    kept = {"captured_at": (int, float), "watermark": str, "etag": str, "digest": str, "updated_at": (int, float)}
    if value is None or any(not isinstance(value.get(key), kind) for key, kind in kept.items()):
        return None
    return value


def _clear_unreadable_earlier() -> None:
    """A 5.6 release candidate kept its own records in 5.5's files, where 5.5 can't read them and so finds nothing.
    Without those files 5.5 makes its list again. One 5.5 made itself is never touched."""
    value = _pointed(_EARLIER_POINTER, _EARLIER, _EARLIER_FILES)
    if value is None:
        return
    try:
        db = _connect(folder() / value["file"])
        try:
            first = db.execute("SELECT row FROM entries LIMIT 1").fetchone()
        finally:
            db.close()
        if first is None or "id" in json.loads(zlib.decompress(first[0])):
            return
        (folder() / _EARLIER_POINTER).unlink()
        for old in folder().glob(_EARLIER_FILES + "*.sqlite3*"):
            old.unlink()
    except UNREADABLE as exc:  # Damaged: 5.5 checks its own and makes it again.
        log.warning("The app list of an earlier Row-Bot could not be checked: %s", type(exc).__name__)


def epoch(day: str) -> int:
    try:
        return int(datetime.strptime(day[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    except (TypeError, ValueError):
        return 0


# Placeholder and test records: template titles and descriptions, staging namespaces. Hidden unless asked for.
_TEMPLATE_TITLES = {"my mcp server", "my mcp serv", "my server", "my first mcp server", "my mcp", "mcp", "mcp server", "server",
                    "test", "test server", "test mcp server", "mcp test server", "demo", "demo server", "example server",
                    "example mcp server", "sample server", "sample mcp server", "hello world", "untitled"}
_TEMPLATE = re.compile(r"(description of|this is) (my|the|your|an?) (mcp )?server.*|non functional server.*|"
                       r"(an? |my |the )?(simple )?(mcp )?(test|demo|example|sample) (mcp )?server( for testing)?|"
                       r"todo|tbd|lorem ipsum.*|placeholder|description|hello world|(an? |my )?mcp server")


def owner_label(namespace: str) -> str:
    """The part of a Registry namespace that names its owner: ``io.github.acme`` and ``com.acme`` both give
    ``acme``. Prefixes like ``io.github`` or ``com`` would otherwise match half the Registry."""
    parts = namespace.casefold().split(".")
    if parts[:2] == ["io", "github"] and len(parts) > 2:
        return ".".join(parts[2:])
    return parts[1] if len(parts) > 1 else parts[0]


def _words_of(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", str(text or "").casefold()))


def low_quality(entry: MarketplaceEntry) -> bool:
    """A placeholder or test record: a template title or description, or a staging namespace."""
    name = (entry.metadata or {}).get("canonical_name") or entry.id
    title, description = _words_of(entry.name), _words_of(entry.description)
    return (not description or bool(_TEMPLATE.fullmatch(description)) or title in _TEMPLATE_TITLES
            or ".staging." in "." + name.split("/", 1)[0] + ".")


_SIGN_IN = {"none": 0, "required": 1, "unknown": 2}


def derive(entry: MarketplaceEntry) -> dict:
    """What ranking and the filters need about one record, worked out as ``sources._McpCatalog.row`` and
    ``sources.rank`` do: its app, vendor verification, setup order, where it runs, sign-in and quality."""
    from row_bot.integrations import sources
    metadata = entry.metadata or {}
    canonical = metadata.get("canonical_name", "")
    refs = apps.registry_refs(canonical)  # The namespace only; see sources._McpCatalog.row.
    app = apps.match(refs)
    install = entry.install or {}
    supported = sources.launchable(install)
    # Authentication is known for local servers, and for hosted ones whose app documents it.
    known = metadata.get("auth_mode") in {"oauth", "api_key", "none"} or not install.get("url") or bool(
        app and app.auth in {"oauth", "api_key", "none"})
    identity = sources.mcp_identity(install, metadata.get("version", ""), canonical,
                                    own_client=metadata.get("oauth_client") == "required")
    how = sources.catalog_method(identity, metadata.get("auth_mode") or ("oauth" if entry.requires_auth else ""))
    sign_in = sources.sign_in(install, metadata.get("auth_mode", ""), entry.requires_auth)
    updated = epoch(metadata.get("updated_at", ""))
    shipped = sources.shipped_signals(entry.url, canonical, updated)
    stars = (shipped["signals"] or {}).get("stars") or 0
    merit = sources.merit(stars=stars, words=len(sources.plain_text(entry.description[:2048], 2048).split()),
                          licence=bool(metadata.get("license") or shipped["licence"]),
                          icon=bool(metadata.get("icon") or (app and app.icon)), sign_in_known=sign_in != "unknown",
                          fork=shipped["fork"])
    return {"app": app.id if app else "", "verified": apps.verified(app, refs), "featured": app.featured_rank if app else None,
            "setup": sources.setup_order(how, 0 if supported and known else 1 if supported else 2),
            "hosted": identity.startswith("mcp:endpoint:"), "sign_in": _SIGN_IN[sign_in], "merit": merit, "stars": stars,
            "pushed": shipped["pushed_at"] or updated, "archived": shipped["archived"], "first": shipped["first_published"],
            "updated": updated, "app_names": " ".join(apps.names(app)),
            "about": " ".join([app.publisher, app.summary] if app else [])}


class Staged(MutableMapping):
    """Records kept by name in a temporary file until a build reads them, sorted; closing it removes the file."""

    def __init__(self) -> None:
        self._db = sqlite3.connect("")  # SQLite's own temporary file, which it spills to and deletes.
        self._db.executescript("CREATE TABLE staged(name TEXT PRIMARY KEY, key BLOB NOT NULL, row BLOB NOT NULL) WITHOUT ROWID;"
                               "CREATE INDEX staged_keys ON staged(key);")

    def __setitem__(self, name: str, entry: MarketplaceEntry) -> None:
        self._db.execute("INSERT OR REPLACE INTO staged VALUES (?, ?, ?)",
                         (name, registry_rules.listing_key(entry), zlib.compress(_line(entry))))

    def __getitem__(self, name: str) -> MarketplaceEntry:
        from row_bot.mcp_client.registry_snapshot import expand
        found = self._db.execute("SELECT row FROM staged WHERE name = ?", (name,)).fetchone()
        if found is None:
            raise KeyError(name)
        return expand(json.loads(zlib.decompress(found[0])))

    def __delitem__(self, name: str) -> None:
        if not self._db.execute("DELETE FROM staged WHERE name = ?", (name,)).rowcount:
            raise KeyError(name)

    def __iter__(self) -> Iterator[str]:
        return (name for (name,) in self._db.execute("SELECT name FROM staged ORDER BY name"))

    def __len__(self) -> int:
        return self._db.execute("SELECT count(*) FROM staged").fetchone()[0]

    def keyed(self, key: bytes) -> list[str]:
        """The records with this ``registry_rules.listing_key``."""
        return [name for (name,) in self._db.execute("SELECT name FROM staged WHERE key = ? ORDER BY name", (key,))]

    def shared(self) -> list[list[str]]:
        """The records that share a key, in groups."""
        found = self._db.execute("SELECT key FROM staged WHERE key != x'' GROUP BY key HAVING count(*) > 1").fetchall()
        return [self.keyed(key) for (key,) in found]

    def close(self) -> None:
        self._db.close()


def merged(kept: Iterable[MarketplaceEntry], changed: MutableMapping[str, MarketplaceEntry], deleted: set[str]) -> Iterator:
    """The mirror's records with an update's in their place, still in name order."""
    names = iter(changed)
    upcoming = next(names, None)
    for entry in kept:
        name = canonical(entry)
        while upcoming is not None and upcoming < name:
            yield changed[upcoming]
            upcoming = next(names, None)
        if upcoming == name:
            yield changed[name]
            upcoming = next(names, None)
        elif name not in deleted:
            yield entry
    while upcoming is not None:
        yield changed[upcoming]
        upcoming = next(names, None)


def canonical(entry: MarketplaceEntry) -> str:
    return (entry.metadata or {}).get("canonical_name") or entry.id


def _line(entry: MarketplaceEntry) -> bytes:
    from row_bot.mcp_client.registry_snapshot import compact
    return json.dumps(compact(entry), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _listing(entry: MarketplaceEntry) -> int:
    """The same number for copies of one listing: the same title and description, whatever the punctuation."""
    text = _words_of(entry.name) + "\n" + _words_of(entry.description)
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big", signed=True)


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, check_same_thread=False)


def build(entries: Iterable, *, captured_at: float, watermark: str, etag: str = "", updated_at: float = 0,
          cancelled: Callable[[], bool] = lambda: False) -> dict:
    """Write a new generation from records in name order, check it, then swap the pointer. Returns the new pointer.

    ``digest`` is the sha256 of the sorted compact records, the same digest as a snapshot
    of the same records, so a mirror built from the shipped snapshot can be checked."""
    with _LOCK:
        registry_signals.prepare()
        digest, count, last = hashlib.sha256(), 0, ""
        root = folder(create=True)
        previous = (pointer() or {}).get("file", "")
        name = _FILES + uuid4().hex[:16] + ".sqlite3"
        building = root / (name + ".building")
        try:
            db = sqlite3.connect(building)
            try:
                db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-32000;" + _TABLES
                                 + "CREATE TEMP TABLE listings(id INTEGER PRIMARY KEY, listing INTEGER NOT NULL);")
                for entry in registry_signals.during(entries):
                    if cancelled():
                        raise ValueError("integration_search_cancelled")
                    name_key, found, line = canonical(entry), derive(entry), _line(entry)
                    if count and name_key <= last:
                        raise ValueError("catalog_records_unsorted")
                    digest.update((b"\n" if count else b"") + line)
                    count, last = count + 1, name_key
                    preferred = found["verified"] or found["featured"] is not None  # Never hidden by the floor.
                    quality = 0 if preferred else 1 if low_quality(entry) else 0  # Copies (2) are known at the end.
                    # Rows are stored compressed (their text repeats); icons get a column for updates.
                    namespace, _, server = name_key.rpartition("/")
                    title = server if entry.name == name_key else entry.name  # The name its card shows.
                    cursor = db.execute("INSERT INTO entries(name, title, app, verified, featured, setup, updated, icon, quality,"
                        " hosted, sign_in, merit, stars, pushed, archived, first, row)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (name_key, title, found["app"],
                        int(found["verified"]), found["featured"], found["setup"], found["updated"], (entry.metadata or {}).get("icon"),
                        quality, int(found["hosted"]), found["sign_in"], found["merit"], found["stars"], found["pushed"],
                        int(found["archived"]), found["first"], zlib.compress(line)))
                    db.execute("INSERT INTO listings VALUES (?, ?)", (cursor.lastrowid, _listing(entry)))
                    # Only words people search for: the server part, a real title, the app's names and the namespace's
                    # owner, never "io", "github" or "com" from the namespace itself.
                    db.execute("INSERT INTO fts(rowid, name, title, app_names, publisher, about) VALUES (?, ?, ?, ?, ?, ?)",
                               (cursor.lastrowid, server, title,
                                " ".join([found["app_names"], *(entry.metadata or {}).get("also", ())]), owner_label(namespace),
                                found["about"] + " " + entry.description))
                # Copies of one listing collapse into the best: vendor, featured, ready, fresh.
                db.execute("UPDATE entries SET quality = 2 WHERE quality = 0 AND NOT verified AND featured IS NULL AND id IN ("
                           "SELECT id FROM (SELECT id, row_number() OVER (PARTITION BY listing ORDER BY NOT verified,"
                           " featured IS NULL, setup, updated DESC, name) AS place FROM listings JOIN entries USING (id))"
                           " WHERE place > 1)")
                db.commit()
                if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValueError("catalog_index_corrupt")
            finally:
                db.close()
            with open(building, "rb+") as stream:
                os.fsync(stream.fileno())
            if cancelled():
                raise ValueError("integration_search_cancelled")
            file_replace.replace(building, root / name)
            value = {"schema": SCHEMA, "file": name, "apps": apps.digest(), "signals": registry_signals.digest(),
                     "captured_at": captured_at, "watermark": watermark,
                     "etag": etag, "digest": digest.hexdigest(), "count": count, "updated_at": updated_at,
                     "built_at": time.time()}
            for attempt in range(5):  # A search may hold the pointer open for a moment (Windows).
                try:
                    write_atomic(root / _POINTER, json.dumps(value, indent=2))
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        except BaseException:
            for leftover in (building, root / name):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass
            raise
        _READY.clear()
        # The previous generation stays one more build, for searches that already read the old pointer.
        for old in root.glob(_FILES + "*.sqlite3*"):
            if old.name not in {name, previous}:
                try:
                    old.unlink()
                except OSError:  # Still open in a reader (Windows); removed after a later build.
                    pass
        return value


def ensure() -> dict:
    """The index in use, built first when it is missing, outdated by a newer release snapshot, or derived under
    other app rules or other shipped signals: from the newest of the shipped snapshot, its own records and the
    list of an earlier Row-Bot here."""
    from row_bot.mcp_client import registry_snapshot
    with _LOCK:
        current = pointer()
        try:
            shipped_key = (str(registry_snapshot.SHIPPED), registry_snapshot.SHIPPED.stat().st_mtime_ns,
                           registry_signals.digest())
        except OSError:
            shipped_key = None
        if current and _READY.get("key") == (current["file"], shipped_key):
            return current
        registry_signals.prepare()  # Search reads them too, so a lost or damaged copy is made again without a build.
        try:
            shipped = registry_snapshot.read_header()
        except (OSError, ValueError, EOFError, lzma.LZMAError):
            shipped = None
        # Keep a mirror that is newer than the release snapshot (or is that snapshot).
        if current and not _intact(folder() / current["file"]):
            current = None  # Torn by a crash or damaged: rebuilt from the release snapshot.
        value = _newest(current, shipped)
        _clear_unreadable_earlier()
        _READY["key"] = (value["file"], shipped_key)
        return value


def _newest(current: dict | None, shipped: dict | None) -> dict:
    from row_bot.mcp_client import registry_snapshot

    def made(value: dict | None) -> str:
        return registry_snapshot.instant(value["watermark"]) if value else ""
    earlier = _earlier()
    if earlier and made(earlier) > max(made(current), made(shipped)) and _intact(folder() / earlier["file"]):
        try:
            return _again(earlier)
        except UNREADABLE as exc:
            log.warning("The newer app list of an earlier Row-Bot could not be taken over: %s", type(exc).__name__)
    if current and (shipped is None or current["digest"] == shipped["digest"] or made(current) > made(shipped)):
        if current["apps"] == apps.digest() and current.get("signals", "") == registry_signals.digest():
            return current
        return _again(current)
    if shipped is None:
        raise ValueError("catalog_snapshot_unavailable")
    return build(registry_snapshot.records(), captured_at=shipped["captured_at"], watermark=shipped["watermark"])


def _again(value: dict) -> dict:
    """A new generation of the same records, worked out under this release's rules."""
    return build(rows(value), captured_at=value["captured_at"], watermark=value["watermark"], etag=value["etag"],
                 updated_at=value["updated_at"])


def _intact(path: Path) -> bool:
    try:
        db = _connect(path)
        try:
            return db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        finally:
            db.close()
    except sqlite3.Error:
        return False


def current() -> dict:
    """The index in use, for reading. Raises ``catalog_index_preparing`` before start-up built it."""
    value = pointer()
    if value is None:
        raise LookupError("catalog_index_preparing")
    return value


def rows(index: dict | None = None) -> Iterator[MarketplaceEntry]:
    """Every record of the mirror in use."""
    from row_bot.mcp_client.registry_snapshot import expand
    index = index or current()
    db = _connect(folder() / index["file"])
    try:
        for (row,) in db.execute("SELECT row FROM entries ORDER BY name"):
            yield expand(json.loads(zlib.decompress(row)))
    finally:
        db.close()


def lookup(entry_id: str) -> MarketplaceEntry | None:
    """One record by its ``name@version`` id, or None."""
    entry = record(entry_id.rpartition("@")[0])
    return entry if entry and entry.id == entry_id else None


def record(name: str) -> MarketplaceEntry | None:
    """The Registry's record of a server, whatever its version, or None."""
    from row_bot.mcp_client.registry_snapshot import expand
    try:
        db = _connect(folder() / current()["file"])
    except LookupError:
        return None
    try:
        found = db.execute("SELECT row FROM entries WHERE name = ?", (name,)).fetchone()
    finally:
        db.close()
    return expand(json.loads(zlib.decompress(found[0]))) if found else None


def status_of(name: str) -> str:
    """What the Registry says about a record by its name, whichever version: ``active``, ``deprecated``, or "" when
    this mirror doesn't have it or can't be read: a damaged list never costs the person their own connection."""
    try:
        found = record(name)
        return str((found.metadata or {}).get("status", "")) if found else ""
    except UNREADABLE as exc:
        log.warning("The Registry's word on a connection could not be read: %s", type(exc).__name__)
        return ""


def icon_urls(index: dict) -> list[str]:
    """Declared raster icons to cache during an update, only those served from their publisher's
    own domain: app records and vendor-verified ones first, then the freshest."""
    from row_bot.integrations.icons import publisher_host
    db = _connect(folder() / index["file"])
    try:
        found = db.execute("SELECT icon, name FROM entries WHERE icon IS NOT NULL "
                           "ORDER BY app = '', NOT verified, updated DESC, name").fetchall()
    finally:
        db.close()
    return [url for url, name in found if publisher_host(url, name.split("/", 1)[0])]


def _words(query: str) -> list[str]:
    words = [word for word in re.findall(r"\w+", query.casefold()) if re.search(r"[^\W_]", word)]
    return [word for word in words if len(word) > 1] or words


def _match(words: list[str], columns: str = "") -> str:
    terms = " AND ".join('"' + word.replace('"', '') + '"' + ("*" if len(word) > 1 else "") for word in words)
    return f"{{{columns}}} : ({terms})" if columns else terms


def _order(strong: str) -> str:
    """``sources.order`` and ``sources.quality`` in SQL, so SQLite keeps only the top rows however many match.
    A Registry record is official when verified and community otherwise."""
    from row_bot.integrations.sources import ACTIVE, ALIVE, ARCHIVED, NEW, NEW_DAYS
    match = f"CASE WHEN lower(e.title) = :wanted OR e.app IN (SELECT value FROM json_each(:apps)) THEN 0 WHEN {strong} THEN 1 ELSE 2 END"
    quality = (f"e.merit + CASE WHEN e.archived THEN {ARCHIVED} WHEN e.pushed = 0 THEN 0 WHEN :now - e.pushed <= {90 * 86400} "
               f"THEN {ACTIVE} WHEN :now - e.pushed <= {365 * 86400} THEN {ALIVE} ELSE 0 END - CASE WHEN e.first > 0 AND "
               f":now - e.first < {NEW_DAYS * 86400} AND e.stars = 0 THEN {NEW} ELSE 0 END")
    return (f"ORDER BY ({match}) = 2, NOT e.verified, CASE WHEN e.verified THEN {match} ELSE 0 END, "
            f"COALESCE(e.featured, 1000000), -({quality}), {match}, e.setup, lower(e.title), e.name LIMIT :limit")


_NAMESPACE = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+(/[a-z0-9._-]*)?")


def search(query: str, *, now: float | None = None, everything: bool = False, labels: frozenset[str] | None = None,
           runs: str = "anywhere", no_sign_in: bool = False) -> tuple[list[MarketplaceEntry], int, dict, int]:
    """The top 200 records for a query (the empty query lists app records only), the number that
    matched, the index in use, and how many placeholder or duplicate records were left out
    (``everything`` keeps them). A query that is itself a namespace matches that namespace
    exactly. The search filters (labels, where it runs, no sign-in) apply before the top 200."""
    from row_bot.mcp_client.registry_snapshot import expand
    index, words, wanted = current(), _words(query), query.casefold().strip()
    named = [app.id for app in apps.catalog()[0].values() if wanted and app.name.casefold() == wanted]
    values = {"wanted": wanted or "\0", "apps": json.dumps(named), "now": time.time() if now is None else now, "limit": 200,
              "prefix": wanted.rstrip("/") + "/"}
    select = "SELECT e.row FROM entries e "
    floor = "" if everything else " AND e.quality = 0"
    filters = ""
    if labels is not None and not {"official", "community"} <= labels:
        filters += " AND e.verified" if "official" in labels else " AND NOT e.verified" if "community" in labels else " AND 0"
    if runs != "anywhere":
        filters += " AND e.hosted" if runs == "hosted" else " AND NOT e.hosted"
    if no_sign_in:
        filters += " AND e.sign_in = 0"
    db = _connect(folder() / index["file"])
    try:
        where = "WHERE (lower(e.name) = :wanted OR substr(lower(e.name), 1, length(:prefix)) = :prefix)"
        if _NAMESPACE.fullmatch(wanted) and db.execute("SELECT 1 FROM entries e " + where + " LIMIT 1", values).fetchone():
            matched, strong = where, "1"  # "io.github.zoom" or "com.notion/mcp" names a namespace: exactly that.
        elif words:
            values |= {"query": _match(words), "strong": _match(words, "name title app_names")}
            matched, strong = "JOIN fts ON fts.rowid = e.id WHERE fts MATCH :query", "e.id IN (SELECT rowid FROM fts WHERE fts MATCH :strong)"
        else:
            matched, strong = "WHERE e.app != ''", "1"
        top = db.execute(select + matched + filters + floor + " " + _order(strong), values).fetchall()
        # One count for both: everything that matched, and how much of it the floor leaves out.
        found, low = db.execute("SELECT count(*), total(e.quality > 0) FROM entries e " + matched + filters, values).fetchone()
        hidden = 0 if everything else int(low)
        return [expand(json.loads(zlib.decompress(row[0]))) for row in top], found - hidden, index, hidden
    finally:
        db.close()


def by_app(app_id: str) -> list[MarketplaceEntry]:
    """An app's own records (its ways to connect), best first; never placeholders or copies."""
    from row_bot.mcp_client.registry_snapshot import expand
    try:
        db = _connect(folder() / current()["file"])
    except LookupError:
        return []
    try:
        found = db.execute("SELECT row FROM entries WHERE app = ? AND quality = 0 ORDER BY NOT verified, setup, updated DESC, name "
                           "LIMIT 32", (app_id,)).fetchall()
    finally:
        db.close()
    return [expand(json.loads(zlib.decompress(row[0]))) for row in found]
