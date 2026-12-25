"""Which documents only an earlier search index still has (5.6).

Rebuilding search sets the index it replaced aside, and with it the one from before 4.6.0. Until 5.6 a rebuild read
the files in the wiki vault's ``raw`` folder and nothing else, so a document without a copy there left search, and one
from before 4.6.0 left the library too: the index set aside is then the last to have its text. ``removed_copies``
deletes such an index only when every document in it is accounted for: the person removed it, or its text is in the
index in use, or its saved source or its copy in the vault can be read. A rebuild takes the others back from it.

Nothing is written here, and no search model is loaded. Whatever can't be read or told apart raises, so the index
stays: ``CantTell``, or the error itself.
"""
from __future__ import annotations

from collections import Counter
import contextlib
from dataclasses import dataclass
from datetime import datetime
import json
import logging
from pathlib import Path
import re
from typing import Any

logger = logging.getLogger(__name__)

REBUILT = re.compile(r"vector_store\.legacy-backup-\d{8}T\d{6}|document_index\.rebuild-backup-[a-f0-9]{32}")
_OLD = "vector_store."  # The index from before 4.6.0, which knows a document only by its name.
# The library's names when a rebuild of 5.6 set such an index aside. Another name in it was no document of the library
# any more: versions before 4.6.0 took a removed one's name off the list even when deleting its text failed.
LISTED = "library.json"


class CantTell(ValueError):
    """An index doesn't say which documents it has."""


@dataclass(frozen=True)
class LastText:
    """A document whose text is in the earlier index at ``root`` and nowhere else."""

    name: str
    root: Path
    entry: dict[str, Any] | None  # Its entry there, or None in an index from before 4.6.0.


def _entries(root: Path) -> list[dict[str, Any]]:
    from row_bot.document_index import CORPUS_MANIFEST_NAME

    value = json.loads((root / CORPUS_MANIFEST_NAME).read_text(encoding="utf-8"))
    entries = value.get("documents") if isinstance(value, dict) else None
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise CantTell("The index has no list of its documents")
    return entries


def _whole(root: Path, entry: dict[str, Any], *, thorough: bool) -> bool:
    """Whether all of a document's text is in the index at *root*: by its own list of parts, or by reading them."""
    from row_bot.document_index import _document_directory, published_chunks

    try:
        if thorough:
            return any([True for _ in published_chunks(entry, index_root=root)])
        folder = _document_directory(root, entry)
        said = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        parts = said["segments"]
        return (said["complete"] is True and len(parts) > 0
                and all((folder / part["name"] / "index.faiss").is_file()
                        and any((folder / part["name"] / name).is_file() for name in ("index.json", "index.pkl"))
                        for part in parts))
    except Exception as error:
        logger.warning("A document's text in search isn't complete (%s)", type(error).__name__)
        return False


class _Library:
    """What the person removed, what is in the library, and what search has now."""

    def __init__(self, data: Path, search: list[dict[str, Any]], *, thorough: bool) -> None:
        from row_bot import documents, wiki_vault
        from row_bot.document_jobs import DocumentJobService

        self.data, self.thorough, self.documents = data, thorough, documents
        self.root = data / "document_index"
        self.raw = wiki_vault.get_vault_path() / "raw"
        service = DocumentJobService(data, read_only=True)
        rows = service.list_document_records()
        self.by_id = {str(row["document_id"]): row for row in rows}
        self.files = Counter(str(row["stored_name"]) for row in rows)
        self.by_file = {str(row["stored_name"]): row for row in rows}
        self.known = self.by_id.keys() | {job.id for job in service.list_jobs()}
        self.removed_files = service.removed_stored_names()
        self.removed: dict[str, float] = {}  # Each removed document, by its id or its name, and when that was last.
        with contextlib.closing(service._connect()) as conn:
            for target, snapshot, asked in conn.execute("SELECT target, snapshot, created_at FROM document_removals"):
                for item in (json.loads(snapshot).get("documents") or []) if target == "*" else [target]:
                    self.removed[str(item)] = max(_moment(asked), self.removed.get(str(item), 0.0))
        self.search = search
        self.taken_out: set[str] = set()  # Names removed from the index from before 4.6.0; a rebuild took the list too.
        for home in (self.root, *data.glob("document_index.*")):
            with contextlib.suppress(OSError, ValueError):
                self.taken_out |= documents._strict_names(home / "legacy_tombstones.json")

    def _in_search(self, entry: dict[str, Any]) -> bool:
        return _whole(self.root, entry, thorough=self.thorough)

    def _shared(self, file: str) -> bool:
        return self.files[file] > 1 or file in self.removed_files

    def _vault_has(self, file: str, sha256: str = "") -> bool:
        """Whether the vault has a readable copy with this name. An edited one counts, as in a rebuild, unless the
        name isn't one document's alone: then only the same bytes do."""
        if not file or Path(file).name != file or not (self.raw / file).is_file():
            return False
        if self._shared(file) and self.documents._hash_file(self.raw / file) != sha256:
            return False
        return self.documents._readable(self.raw / file)

    def _source_is_kept(self, document_id: str, file: str, sha256: str) -> bool:
        """Its saved source, whether or not the document is still listed: a damaged list may have been replaced."""
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", document_id) or not file or Path(file).name != file or not sha256:
            return False
        for home in ("completed", "staging"):
            path = self.data / "document_ingestion" / home / document_id / file
            if path.is_file() and self.documents._hash_file(path) == sha256 and self.documents._readable(path):
                return True
        return False

    def has(self, entry: dict[str, Any]) -> bool:
        """Whether a document of a rebuilt index was removed, or can be found somewhere else."""
        document_id, file, name, sha256 = (str(entry.get(key) or "") for key in (
            "document_id", "stored_name", "original_name", "content_sha256"))
        # A rebuild until 5.6 gave each document another id: its file's name says which it is.
        row = self.by_id.get(document_id) or (self.by_file.get(file) if self.files[file] == 1 else None)
        if document_id in self.removed or (row is None and file in self.removed_files):
            return True
        # One known only by its name, removed by it while this index was in use.
        made = _moment(entry.get("created_at"))
        if row is None and document_id not in self.known and 0 < made < self.removed.get(name, 0.0):
            return True
        for item in self.search:
            same = (item.get("document_id") == document_id or (sha256 and item.get("content_sha256") == sha256)
                    or (file and item.get("stored_name") == file and not self._shared(file)))
            if same and self._in_search(item):
                return True
        if self._source_is_kept(document_id, file, sha256) or self._vault_has(file, sha256):
            return True
        return row is not None and self._source_is_kept(str(row["document_id"]), str(row["stored_name"]),
                                                         str(row["content_sha256"]))

    def has_name(self, name: str, names: set[str]) -> bool:
        """The same for a document of the index from before 4.6.0. A newer document with its name isn't it."""
        if name in self.taken_out or name in self.removed:
            return True
        file = self.documents._vault_name(name, names) or ""
        if file in self.files or file in self.removed_files:
            file = ""
        for item in self.search:
            stored = str(item.get("stored_name") or "")
            if (item.get("document_id") not in self.known and stored not in self.files
                    and stored not in self.removed_files
                    and (item.get("original_name") == name or (file and stored == file)) and self._in_search(item)):
                return True
        return self._vault_has(file)


def _moment(value: Any) -> float:
    """When something was, or 0 when it can't be read."""
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0.0


def _only_in(place: Path, library: _Library) -> list[LastText]:
    from row_bot import document_index

    if place.name.startswith(_OLD):
        names: set[str] = set()
        for chunk in document_index._load_safe_segment(place).chunks:
            source = (chunk.metadata or {}).get("source")
            if type(source) is str and source:
                names.add(source)
            elif chunk.page_content.strip():  # Those versions started an index with one blank part.
                raise CantTell("A part of the index names no document")
        if not names:
            raise CantTell("The index names no documents")
        return [LastText(name, place, None) for name in sorted(names) if not library.has_name(name, names)]
    entries = _entries(place)
    found = [LastText(str(entry.get("original_name") or ""), place, entry) for entry in entries
             if document_index._document_directory(place, entry).is_dir() and not library.has(entry)]
    listed = {str(entry.get("document_id")) for entry in entries}
    documents = place / document_index.DOCUMENTS_DIR_NAME
    for folder in documents.iterdir() if documents.is_dir() else ():
        if folder.name not in listed and not library.has({"document_id": folder.name}):
            raise CantTell("The index has a document it doesn't list")
    return found


def only_in(place: Path, *, thorough: bool = False) -> list[LastText]:
    """The documents only the earlier index at *place* has. ``thorough`` reads the text search has of the others too,
    not only its list of parts: just before the index is deleted. Raises when it can't be told."""
    return _only_in(place, _Library(place.parent, _entries(place.parent / "document_index"), thorough=thorough))


def last_texts(data: Path) -> list[LastText]:
    """What a rebuild can take back: the documents only an earlier index has, the newest index first. An index in use
    that can't be read has none, as for the rebuild, which is what repairs it. A name the library didn't list when
    5.6 set the index aside may be one the person removed: it isn't taken back, and its text stays where it is."""
    from row_bot import document_copies
    from row_bot.document_index import read_corpus_manifest

    places = [path for path in document_copies._children(data)
              if REBUILT.fullmatch(path.name) and document_copies._plain_tree(path)]
    if not places:
        return []
    search = [entry for entry in read_corpus_manifest(data / "document_index")["documents"] if isinstance(entry, dict)]
    library, found = _Library(data, search, thorough=False), []
    for place in sorted(places, key=lambda path: path.stat().st_mtime, reverse=True):
        try:
            listed = library.documents._strict_names(place / LISTED) if (place / LISTED).exists() else None
            found += [item for item in _only_in(place, library)
                      if item.entry is not None or listed is None or item.name in listed]
        except Exception as error:
            logger.warning("An earlier search index can't be read (%s): it stays", type(error).__name__)
    return found
