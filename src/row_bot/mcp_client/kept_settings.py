"""What the person can still go back to besides the app settings in use: copies of them, and setups not finished yet.

One list, for whatever clears something those settings may name (a replaced sign-in in the keychain, the folder of an
app's package). A new place that keeps a copy of the settings belongs here."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from row_bot import profile_restore
from row_bot.runtime import admissions

_COPY_BYTES = 32 * 1024 * 1024
_SETTINGS = ("mcp_servers", "plugin_state")


class Unreadable(Exception):
    """One of them can't be read, so nobody can tell what it names: nothing may be deleted."""


def read() -> list[str]:
    """The text of each: the settings beside the ones in use, in a profile a restore set aside, in a restore waiting for
    the next start, in what a save replaced and in what an import replaced; and what every unfinished command, of any
    kind, has saved so far. Raises ``Unreadable`` when one can't be read."""
    from row_bot.mcp_client import config
    from row_bot.plugins import state
    try:
        texts = admissions.read_unfinished_results()
        for data in {Path(config.CONFIG_PATH).parent, Path(state._STATE_PATH).parent}:
            for path in _copies(data):
                if path.stat().st_size > _COPY_BYTES:
                    raise Unreadable
                texts.append(path.read_bytes().decode("utf-8", "replace"))
    except (OSError, admissions.AdmissionError) as error:
        raise Unreadable from error
    return texts


def _copies(data: Path) -> Iterator[Path]:
    for profile in (data, data / profile_restore.PENDING_DIR / "files", *_named(data, profile_restore.ASIDE_PREFIX)):
        yield from _files(_named(profile, *_SETTINGS))
        yield from _files(_named(profile / ".row-bot-edit-recovery"))  # What a save of the settings replaced.
    for backup in _named(data / "migration-backups"):  # What an import from another assistant replaced.
        yield from _files(_named(backup, *_SETTINGS))


def _files(waiting: list[Path]) -> Iterator[Path]:
    """Every file among them and in their folders, however deep. A link to a folder isn't followed, so it counts as
    unreadable, as one that leads nowhere does."""
    while waiting:
        path = waiting.pop()
        if not path.is_dir():
            yield path
        elif _link(path):
            raise Unreadable
        else:
            waiting += path.iterdir()


def _link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _named(folder: Path, *starts: str) -> list[Path]:
    """What a folder holds, by how names start; nothing when there is no such folder. One that can't be opened raises
    (``Path.glob`` would give nothing for it), and so does a link that leads nowhere."""
    try:
        return [path for path in folder.iterdir() if not starts or path.name.startswith(starts)]
    except (FileNotFoundError, NotADirectoryError):
        if _link(folder):
            raise
        return []
