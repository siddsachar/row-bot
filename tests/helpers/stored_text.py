"""Whether a text was stored anywhere: every file under a folder, databases and logs included, read as bytes."""

from __future__ import annotations

from pathlib import Path


def files_holding(text: bytes, folder: Path) -> list[str]:
    """The names of the files under *folder* that hold *text*. What Windows won't let be read while it is open must be
    a lock or a database's ``-shm`` (where its pages are, never what they say; ``-wal`` has that, and is read)."""
    found = []
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        try:
            data = path.read_bytes()
        except PermissionError:
            assert "lock" in path.name.casefold() or path.name.endswith("-shm"), f"{path.name} couldn't be read"
            continue
        if text in data:
            found.append(path.name)
    return found
