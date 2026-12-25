"""The wiki vault's own copies of documents the person removed (5.6): which are Row-Bot's to delete, and where.

Removing a document moves its copy in the vault to ``raw/.row-bot-retired/<removal>``, once its bytes were checked
against the document's saved hash. ``removed_copies`` dates it, in a record that names the vault, the file and that
hash, and deletes it 30 days later. Only that file goes, and only while its bytes are still the document's: one the
person edited is theirs, and stays. Nothing else in the folder is Row-Bot's to delete, a copy from before 4.6.0
included (nothing recorded its hash). While the vault's folder isn't there (an unplugged drive), its copies wait.
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
import hashlib
import logging
import os
from pathlib import Path
import re
from typing import Any

from row_bot import document_copies, file_replace

logger = logging.getLogger(__name__)

RECORD = re.compile(r"vault-([a-f0-9]{32})")
_RETIRED = ("raw", ".row-bot-retired")
_HASH = re.compile(r"[a-f0-9]{64}")


@dataclass
class Files:
    """The files of one removal that are in the vault now. ``linked``: a link is on the way, so none are."""

    own: list[Path] = field(default_factory=list)
    edited: list[Path] = field(default_factory=list)
    linked: bool = False


def about(removal_id: str, result: dict[str, Any], record: dict[str, Any]) -> dict[str, str] | None:
    """Where a finished removal set the vault's copy aside, by its result and its document's *record*."""
    file, sha256 = str(record.get("stored_name") or ""), str(record.get("content_sha256") or "")
    for item in result.get("retained_copies") or []:
        if not isinstance(item, dict) or item.get("kind") != "raw_copy" or not _HASH.fullmatch(sha256):
            continue
        parts = Path(str(item.get("path"))).parts
        if len(parts) > 4 and parts[-4:] == (*_RETIRED, removal_id, file):
            return {"vault": str(Path(*parts[:-4])), "file": file, "sha256": sha256}
    return None


def _roots(held: dict[str, Any]) -> list[Path]:
    """The vault the copy was set aside in, then the one in use: the person may have moved the folder."""
    from row_bot import wiki_vault

    named = held.get("vault")
    found = [Path(named)] if isinstance(named, str) and named else []
    present = wiki_vault.get_vault_path()
    return found if [os.path.normcase(path) for path in found] == [os.path.normcase(present)] else [*found, present]


def files(removal_id: str, held: dict[str, Any], *, check: bool = True) -> Files:
    """The copy, wherever the vault is now; without *check* an edited one counts as Row-Bot's (for its size only).
    ``OSError`` when one can't be read now."""
    found = Files()
    name, sha256 = held.get("file"), held.get("sha256")
    if not isinstance(name, str) or not name or not isinstance(sha256, str) or not _HASH.fullmatch(sha256):
        return found
    for root in _roots(held):
        folder = root.joinpath(*_RETIRED, removal_id)
        if any(document_copies._linked(step) for step in (folder, folder.parent, folder.parent.parent)):
            found.linked = True
            continue
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            half = path.name.startswith(f".{name}.") and path.name.endswith(".retiring")
            if (path.name == name or half) and path.is_file() and not document_copies._linked(path):
                (found.own if not check or _sha256(path) == sha256 else found.edited).append(path)
    return found


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def is_away(held: dict[str, Any]) -> bool:
    """Whether the vault the copy was set aside in isn't there now; an unmounted drive's folder is empty."""
    root = _roots(held)[0]
    try:
        return not any(root.iterdir())
    except OSError:
        return True


def delete(removal_id: str, held: dict[str, Any]) -> bool:
    """Delete the copy. False while it may still be there: a vault that is away, or a link on the way to it."""
    found = files(removal_id, held)
    if found.linked:
        logger.warning("A removed document's copy in the vault stays: a link is on the way to it")
        return False
    if not found.own and not found.edited and is_away(held):
        return False
    for path in found.own:
        file_replace.unlink(path)
    for folder in {path.parent for path in found.own}:
        with contextlib.suppress(OSError):  # Something that isn't Row-Bot's is in it: that stays.
            folder.rmdir()
    return True
