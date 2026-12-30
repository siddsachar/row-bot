"""What Row-Bot says when it can't do what the person set up: their workspace folder isn't on this computer (after a
restore from another one, on a disk that isn't connected, deleted), or one of its tools couldn't start.

Each is said once while Row-Bot runs, as a notice on every open client, and again only after it was put right in
between. A missing folder also stays under Needs you on Home, with the way to choose one, until it is back, another
one is chosen or the person keeps the folder in use.
"""
from __future__ import annotations

import logging
import threading

from row_bot.data_paths import Workspace, workspace_now

logger = logging.getLogger(__name__)

TITLE = "Your workspace folder isn’t here"
SETTING = "/settings/system#workspace-folder"
_PATH_SHOWN = 200
_LOCK = threading.Lock()
_said_missing = ""
_said_tools: dict[str, str] = {}  # A tool that couldn't start, by its id, and why, as said.


def folder_words(folder: object) -> str:
    """A folder's path as a person reads it, its end kept when it is long."""
    text = str(folder)
    return text if len(text) <= _PATH_SHOWN else f"…{text[1 - _PATH_SHOWN:]}"


def in_use_words(used: Workspace) -> str:
    """The folder in use as Settings names it: the chosen one's name, or "Documents › Row-Bot"."""
    from row_bot.application.settings_snapshot import workspace_folder_words
    from row_bot.data_paths import default_workspace_root

    return workspace_folder_words("" if used.folder == default_workspace_root() else str(used.folder))[:255]


def words(used: Workspace) -> str:
    return (f"Row-Bot can’t find “{folder_words(used.missing)}” on this computer, so it works in "
            f"{in_use_words(used)} for now.")


def tell(used: Workspace) -> None:
    """Say once that the saved folder isn't here; it is said again if it went missing again after it was back."""
    global _said_missing
    with _LOCK:
        if used.missing == _said_missing:
            return
        _said_missing = used.missing
    if used.missing:
        logger.warning("The saved workspace folder isn't there; working in the default one")
        _post(TITLE, f"{words(used)} If it’s on a disk, connect it; or choose another folder in Settings › System.")


def missing() -> dict[str, str] | None:
    """The missing folder for Home's Needs you and Monitor, or None."""
    used = workspace_now(for_a_page=True)
    if not used.missing:
        return None
    # Home shows one line of it: where Row-Bot works now comes first.
    detail = (f"Row-Bot works in {in_use_words(used)} for now. It can’t find “{folder_words(used.missing)}” on this "
              "computer; once it’s back, Row-Bot uses it again.")
    return {"title": TITLE, "detail": detail, "href": SETTING}


def tell_unbuilt(unbuilt: dict[str, tuple[str, str]], built: set[str]) -> None:
    """Say once which tools (id: name and why) this chat goes without; one that was *built* since can be said again."""
    with _LOCK:
        for name in [name for name in _said_tools if name in built]:
            del _said_tools[name]
        new = {name: said for name, said in unbuilt.items() if _said_tools.get(name) != said[1]}
        _said_tools.update({name: why for name, (_label, why) in new.items()})
    for label, why in new.values():
        _post(f"{label} couldn’t start", f"Row-Bot’s chats work without it for now. {why}")


def _post(title: str, message: str) -> None:
    from row_bot.application.app_notices import app_notices

    try:
        app_notices.post(title=title, message=message, level="warning", source="workspace")
    except Exception:
        logger.warning("The notice couldn't be shown: %s", title, exc_info=True)
