"""The version Windows' Apps list shows for Row-Bot, kept right after a background update.

Setup writes this account's entry in Apps when it installs. A background update never runs Setup, so the entry kept
the version Setup installed. The version that runs writes its own number there once it has started well, and going
back writes the earlier one's (a 5.5 doesn't do this itself).

It changes one value, ``DisplayVersion``, of Setup's own entry under ``HKEY_CURRENT_USER``, and only when that entry
is for this install's folder. It never makes an entry: an install without one has none to correct.
"""

from __future__ import annotations

import logging
import ntpath
from pathlib import Path
from typing import Protocol

from row_bot.updates.legacy import LEGACY_UNINSTALL_KEY as APPS_KEY

logger = logging.getLogger(__name__)


class Entry(Protocol):
    """Row-Bot's entry in this account's Apps list."""

    def read(self, name: str) -> str | None:
        """A value of the entry; None when it, or the entry, isn't there."""

    def write(self, name: str, value: str) -> None:
        """Set a value of the entry, which exists."""


class _WindowsEntry:
    def read(self, name: str) -> str | None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPS_KEY) as key:
                return str(winreg.QueryValueEx(key, name)[0])
        except OSError:
            return None

    def write(self, name: str, value: str) -> None:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPS_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def _folder(path: str) -> str:
    return ntpath.normcase(ntpath.normpath(path))


def keep(root: Path, version: str, entry: Entry | None = None) -> bool:
    """Make the entry of the install in *root* name *version*; True when it was changed. Never raises."""
    try:
        entry = entry or _WindowsEntry()
        installed_in = entry.read("InstallLocation")
        if not installed_in or _folder(installed_in) != _folder(str(root)) or entry.read("DisplayVersion") == version:
            return False
        entry.write("DisplayVersion", version)
    except Exception:
        logger.debug("Could not correct the version in Windows' Apps list", exc_info=True)
        return False
    logger.info("Windows' Apps list now shows Row-Bot %s", version)
    return True
