"""What Row-Bot says when it can't do what the person set up: their workspace folder isn't on this computer (after a
restore from another one, on a disk that isn't connected, deleted), or one of its tools couldn't start.

Each is said once while Row-Bot runs, as a notice on every open client, and again only after it was put right in
between. A missing folder also stays under Needs you on Home, with the way to choose one, until it is back, another
one is chosen or the person keeps the folder in use.
"""
from __future__ import annotations

import contextlib
import logging
import os
import re
import threading
from pathlib import Path

from row_bot.data_paths import Workspace, folder_is_here, in_program_folder, program_folders, workspace_now
from row_bot.runtime_paths import app_root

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
    return f"{_why(used)}, so it works in {in_use_words(used)} for now."


def _why(used: Workspace) -> str:
    if _in_program(used.missing):
        return f"Row-Bot can’t keep your files in “{folder_words(used.missing)}”, inside its own program folder"
    return f"Row-Bot can’t find “{folder_words(used.missing)}” on this computer"


def _in_program(saved: str) -> bool:
    return folder_is_here(saved) and in_program_folder(Path(saved))


def left_behind(saved: str, used: Workspace | None = None) -> list[Path]:
    """Folders with files that a Row-Bot before 5.6 made or used because of a saved folder that isn't really one here.

    It took another system's path as it stood: "D:\\Work" became a folder of that name inside the program folder on a
    Mac, where an update removes it, and "/data/workspace" one on the program's drive on Windows. Nothing is moved: the
    person is told where their files are."""
    saved = saved.strip()
    places = {app_root()}
    with contextlib.suppress(OSError):  # The folder Row-Bot was started in may be gone.
        places.add(Path.cwd())
    for program in program_folders():
        places |= {program / "Contents" / "Resources" / "app", *program.glob("versions/*/app"),
                   *program.glob("releases/*/app")}
    found = [Path(saved)] if _in_program(saved) else []
    if saved and not Path(saved).is_absolute() and saved[0] not in "~.":
        found += [_led_to(place, saved) for place in places]
    if os.name != "nt":  # Also once another folder was chosen: the files are still where an update removes them.
        found += [Path(entry) for place in places if place.is_dir() for entry in os.scandir(place)
                  if re.match(r"[A-Za-z]:[\\/]", entry.name)]
    in_use = (used or workspace_now(for_a_page=True)).folder
    return sorted({folder for folder in found if folder != in_use and _has_files(folder)})


def _led_to(place: Path, saved: str) -> Path:
    """What *saved*, not absolute here, meant to a program started in *place*: on Windows "/data" is on its drive."""
    return Path(os.path.abspath(place / saved))


def _has_files(folder: Path) -> bool:
    try:
        return any(files for _where, _folders, files in os.walk(folder))
    except ValueError:  # A name no folder can have.
        return False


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
    detail = f"Row-Bot works in {in_use_words(used)} for now. {_why(used).replace('Row-Bot', 'It', 1)}"
    detail += ("; choose another folder." if _in_program(used.missing) else "; once it’s back, Row-Bot uses it again.")
    return {"title": TITLE, "detail": detail, "href": SETTING}


def files_elsewhere() -> dict[str, str] | None:
    """Files an earlier Row-Bot kept in a folder it made up from the saved path (``left_behind``), or None."""
    from row_bot.tools import registry

    used = workspace_now(for_a_page=True)
    left = left_behind(str(registry.get_tool_config("filesystem", "workspace_root", "") or ""), used)
    if not left:
        return None
    in_program = any(in_program_folder(folder) for folder in left)
    risk = (" That is inside Row-Bot’s own program folder, and an update can remove them." if in_program else "")
    return {"title": "Some of your files are in another folder", "href": SETTING, "detail":
            f"They’re in {' and '.join(f'“{folder_words(folder)}”' for folder in left[:2])}, where an earlier Row-Bot "
            f"kept them.{risk} Copy what you need to {in_use_words(used)}."}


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
