"""One free-space check for everything big Row-Bot writes (S6): downloads, installs, updates, backups and renders.

Each one asks before it starts, with the size it is about to write: when the disk can't take it plus a margin, it
starts nothing and says so plainly ("Needs 9.4 GB, 3.1 GB free on C:."). A disk that fills half-way is the worst
case, for SQLite above all.
"""

from __future__ import annotations

import errno
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

# Kept free on the disk after a big write, so the app, its databases and the system can still work.
MARGIN_BYTES = 1024**3
# Said to the model after a download refused for want of room: the person frees space or moves the models folder.
TELL_THE_PERSON = ("Tell the person; they can free up space or choose another models folder in Settings › Storage. "
                   "Don't delete files to make room.")


def size_words(size: int) -> str:
    """A size in decimal units, as a file manager says it: "1.4 TB", "9.4 GB", "38 MB"."""
    if size >= 1_000_000_000_000:
        return f"{size / 1_000_000_000_000:.1f} TB"
    if size >= 1_000_000_000:
        return f"{size / 1_000_000_000:.1f} GB"
    return f"{max(1 if size else 0, round(size / 1_000_000))} MB"


def _existing(path: Path) -> Path:
    """*path*, or its nearest folder that exists (a download's folder may not be made yet)."""
    probe = Path(path).expanduser().absolute()
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    return probe


def free_bytes(path: str | os.PathLike[str]) -> int:
    """The free space on the disk that holds *path* (or would, once its folders are made)."""
    return int(shutil.disk_usage(_existing(Path(path))).free)


def drive_name(path: str | os.PathLike[str]) -> str:
    """The disk *path* is on, as the person knows it: "C:" on Windows, else its mount point ("/", "/Volumes/Big")."""
    probe = _existing(Path(path))
    if os.name == "nt":
        drive = probe.drive
        return drive.rstrip("\\/") or drive or "this disk"
    while not os.path.ismount(probe) and probe.parent != probe:
        probe = probe.parent
    return str(probe)


@dataclass(frozen=True)
class Shortfall:
    """Not enough room: what the write needs (with the margin), what is free, and on which disk."""

    needed_bytes: int
    free_bytes: int
    drive: str

    def words(self) -> str:
        return f"Needs {size_words(self.needed_bytes)}, {size_words(self.free_bytes)} free on {self.drive}."

    def facts(self) -> dict[str, int | str]:
        return {"needed_bytes": self.needed_bytes, "free_bytes": self.free_bytes, "drive": self.drive}


class NotEnoughSpace(OSError):
    """A big write refused before it started: ``shortfall`` says by how much."""

    def __init__(self, shortfall: Shortfall) -> None:
        super().__init__(errno.ENOSPC, shortfall.words())
        self.shortfall = shortfall

    def __str__(self) -> str:
        return self.shortfall.words()


def shortfall(path: str | os.PathLike[str], size: int, *, margin: int = MARGIN_BYTES) -> Shortfall | None:
    """None when the disk holding *path* has room for *size* bytes plus *margin*; else what is missing."""
    needed = max(0, int(size)) + max(0, int(margin))
    free = free_bytes(path)
    return None if free >= needed else Shortfall(needed, free, drive_name(path))


def require(path: str | os.PathLike[str], size: int, *, margin: int = MARGIN_BYTES) -> None:
    """Raise :class:`NotEnoughSpace` unless the disk holding *path* has room for *size* bytes plus *margin*."""
    missing = shortfall(path, size, margin=margin)
    if missing is not None:
        raise NotEnoughSpace(missing)


def disk_full(error: OSError) -> bool:
    """True when *error* is the disk (or the person's quota) running out of room mid-write."""
    return isinstance(error, NotEnoughSpace) or error.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)) \
        or getattr(error, "winerror", None) in (39, 112)
