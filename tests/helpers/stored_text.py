"""Whether a text was stored anywhere: every file under a folder, databases and logs included, read as bytes."""

from __future__ import annotations

import time
from pathlib import Path

_TRIES = 50


def files_holding(text: bytes, folder: Path) -> list[str]:
    """The names of the files under *folder* that hold *text*. What Windows won't let be read while it is open must be
    a lock or a database's ``-shm`` (where its pages are, never what they say; ``-wal`` has that, and is read)."""
    for attempt in range(1, _TRIES + 1):
        try:
            return _holding(text, folder)
        except (PermissionError, FileNotFoundError) as problem:
            # A database that closes puts its -wal into itself and removes it: all are read again, itself included.
            assert attempt < _TRIES, f"{Path(problem.filename or '').name} couldn't be read"
            time.sleep(0.1)
    return []


def _holding(text: bytes, folder: Path) -> list[str]:
    found = []
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        try:
            data = path.read_bytes()
        except PermissionError:
            if "lock" in path.name.casefold() or path.name.endswith("-shm"):
                continue
            raise
        if text in data:
            found.append(path.name)
    return found
