"""Windows' handler for ``row-bot://`` install links (EC-M1), kept by the installed app itself (F14).

Setup registers the link when it installs. A Row-Bot that updates itself in the background never runs Setup again,
so an install from before install links has no handler, and **Add to Row-Bot** on a web page does nothing. At each
start the installed app registers it when it is missing, or when it names a Row-Bot.exe that is gone.

It writes only Setup's own keys under ``HKEY_CURRENT_USER`` (no admin), with Setup's fixed command for this
install's ``Row-Bot.exe``: ``"<install>\\Row-Bot.exe" --open-link "%1"``. It never replaces another program's
handler, nor one of another Row-Bot that is still installed.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Literal, Protocol

logger = logging.getLogger(__name__)

CLASS_KEY = r"Software\Classes\row-bot"
ICON_KEY = CLASS_KEY + r"\DefaultIcon"
COMMAND_KEY = CLASS_KEY + r"\shell\open\command"
# Setup's command (installer/row_bot_setup.iss), for any folder: how a handler is known to be Row-Bot's own.
_ROW_BOT_COMMAND = re.compile(r'"(?P<exe>[^"]*[\\/]Row-Bot\.exe)" --open-link "%1"', re.IGNORECASE)

Outcome = Literal["current", "written", "another", "absent"]


class Registry(Protocol):
    """The two things the handler needs from the registry."""

    def command(self) -> str | None:
        """The ``row-bot`` link's command as Windows runs it (the user's own, else the machine's), if any."""

    def write(self, subkey: str, name: str, value: str) -> None:
        """Set a string value under ``HKEY_CURRENT_USER\\<subkey>`` (``name`` "" for the default)."""


class _WindowsRegistry:
    def command(self) -> str | None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"row-bot\shell\open\command") as key:
                value, _kind = winreg.QueryValueEx(key, "")
        except OSError:
            return None
        return str(value)

    def write(self, subkey: str, name: str, value: str) -> None:
        import winreg

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def command_for(exe: Path) -> str:
    """Setup's command for *exe*: the link is passed alone, quoted, and the launcher refuses anything beside it."""
    return f'"{exe}" --open-link "%1"'


def keep(exe: Path, registry: Registry | None = None) -> Outcome:
    """Register ``row-bot://`` for *exe* (this install's ``Row-Bot.exe``) when no handler works.

    ``current``: the handler already runs *exe*. ``written``: there was none, or Row-Bot's own named a Row-Bot.exe
    that is gone, and it now runs *exe*. ``another``: another program's handler, or another installed Row-Bot's,
    left as it is. ``absent``: *exe* isn't there, so nothing is written.
    """
    if not exe.is_file():
        return "absent"
    registry = registry or _WindowsRegistry()
    wanted = command_for(exe)
    found = registry.command()
    if found is not None and found.strip() == wanted:
        return "current"
    if found is not None and found.strip():
        ours = _ROW_BOT_COMMAND.fullmatch(found.strip())
        if ours is None or Path(ours.group("exe")).is_file():
            return "another"
    registry.write(CLASS_KEY, "", "URL:Row-Bot")
    registry.write(CLASS_KEY, "URL Protocol", "")
    registry.write(ICON_KEY, "", f'"{exe}",0')
    registry.write(COMMAND_KEY, "", wanted)
    logger.info("Registered row-bot:// install links for this install")
    return "written"
