"""Windows won't start a program from a long path, even with long paths turned on.

CreateProcess refuses a program whose path is longer than 259 characters (WinError 206, "The filename
or extension is too long") and a working folder longer than 258 (WinError 267, "The directory name is
invalid"). A library the program loads (a .dll or .pyd) may be only 250 long: past that the program ends at once
(0xC0000106) or says "The filename or extension is too long", so a program with libraries beside it needs a
shorter folder than its own path suggests (U54). A deep data folder or models folder puts Row-Bot's own programs past those limits. Row-Bot
keeps its own folder names short (``short_name``) and, before it starts anything, checks these paths
(``check_start``): when one is too long it says so in plain words, with what to do, instead of the
Windows error. The words name lengths, never the paths.
"""
from __future__ import annotations

import hashlib
import os
import platform
from pathlib import Path

PROGRAM_LIMIT = 259
FOLDER_LIMIT = 258
LIBRARY_LIMIT = 250
# The longest name among Python's own libraries, and the longest one asyncio loads.
PYTHON_LONGEST_LIBRARY = "_multiprocessing.pyd"
PYTHON_ASYNCIO_LIBRARY = "_overlapped.pyd"
_ROOM = 100  # For the paths inside a folder whose name isn't shortened.
SHORT_NAME_LENGTH = 12
_WINDOWS = os.name == "nt"


class StartPathTooLong(RuntimeError):
    """Windows can't start a program from where it is; the message says what to do."""


def short_name(*parts: str) -> str:
    """A 12-digit folder name for one of Row-Bot's own folders, from what identifies it.

    The same parts always give the same name, so nothing needs to record it. It starts with a digit,
    which no Row-Bot id or plugin id does, so it can't be mistaken for one.
    """
    digest = hashlib.sha256("\0".join(parts).encode()).digest()
    return f"{int.from_bytes(digest[:8], 'big') % 10**SHORT_NAME_LENGTH:0{SHORT_NAME_LENGTH}d}"


def leaves_room(folder: str | Path) -> bool:
    """Whether Windows can start programs in ``folder``, with room for the files inside. Then it keeps the longer name
    5.5 and earlier gave it, and going back to one of those finds the same folder; a short name is for the rest."""
    return not _WINDOWS or len(str(Path(folder).absolute())) <= FOLDER_LIMIT - _ROOM


def managed_python(root: str | Path, version: str) -> dict[str, Path]:
    """The ``program`` and ``library`` paths of the Python that uv will put in ``root``: it makes the folder
    ``cpython-<version>-windows-<machine>-none``, with the libraries in ``DLLs``."""
    machine = "aarch64" if platform.machine().lower() in {"arm64", "aarch64"} else "x86_64"
    # The patch number isn't known before uv picks it: two digits, the longest it has been.
    folder = Path(root).absolute() / f"cpython-{version}.99-windows-{machine}-none"
    return {"program": folder / "python.exe", "library": folder / "DLLs" / PYTHON_LONGEST_LIBRARY}


def excess(*, program: str | Path | None = None, folder: str | Path | None = None,
           library: str | Path | None = None) -> tuple[str, int, int] | None:
    """``(the path, its length, the limit)`` of the path furthest over its limit, or None when all fit. ``library`` is
    the longest path among the libraries the program loads."""
    worst = None
    for path, limit in ((program, PROGRAM_LIMIT), (folder, FOLDER_LIMIT), (library, LIBRARY_LIMIT)):
        if path is None:
            continue
        text = str(path)
        if len(text) > limit and (worst is None or len(text) - limit > worst[1] - worst[2]):
            worst = (text, len(text), limit)
    return worst


def _data_folder() -> Path | None:
    try:
        from row_bot.data_paths import get_row_bot_data_dir

        return get_row_bot_data_dir(create=False).absolute()
    except Exception:
        return None


def _models_folder() -> Path | None:
    try:
        from row_bot.data_paths import downloads_dir

        return downloads_dir().absolute()
    except Exception:
        return None


def _inside(path: str, folder: Path | None) -> bool:
    try:
        return folder is not None and Path(path).absolute().is_relative_to(folder)
    except (OSError, ValueError):
        return False


def remedy(path: str | Path, over: int | None = None) -> tuple[str, int | None] | None:
    """Which of Row-Bot's folders holds ``path``, ``"models"`` (the one chosen in Settings › Storage) or
    ``"data"``, and how many characters its path may have for ``path`` to fit (None when ``over`` is unknown).
    None when the path is in neither."""
    path = str(path)
    data, models = _data_folder(), _models_folder()
    for name, folder in (("models", models if models != data else None), ("data", data)):
        if folder is not None and _inside(path, folder):
            return name, None if over is None else max(3, len(str(folder)) - over)
    return None


def advice(path: str | Path, over: int | None = None) -> str:
    """What to do about a path ``over`` characters too long (or by an unknown amount): move the folder of
    Row-Bot's that holds it."""
    found = remedy(path, over)
    if found is None:
        return "Move it to a folder with a shorter path" + ("." if over is None else f", {over} characters shorter at least.")
    name, fits = found
    size = "" if fits is None else f" of {fits} characters or fewer"
    if name == "models":
        return f"Choose a models folder with a shorter path{size}, such as C:\\RowBot, in Settings › Storage."
    return f"Move Row-Bot's data folder to a shorter path{size}, such as C:\\RowBot (set ROW_BOT_DATA_DIR to it)."


def refusal(what: str, *, program: str | Path | None = None, folder: str | Path | None = None,
            library: str | Path | None = None) -> str | None:
    """The plain reason Windows would refuse to start ``what`` from these paths, or None when it can.

    Only on Windows: elsewhere there is no such limit.
    """
    if not _WINDOWS:
        return None
    worst = excess(program=program, folder=folder, library=library)
    if worst is None:
        return None
    path, length, limit = worst
    kind = {PROGRAM_LIMIT: "program's path", LIBRARY_LIMIT: "longest file's path"}.get(limit, "folder path")
    return (f"Row-Bot can't start {what}: its {kind} is {length} characters, longer than Windows allows ({limit}). "
            + advice(path, length - limit))


def check_start(what: str, *, program: str | Path | None = None, folder: str | Path | None = None,
                library: str | Path | None = None) -> None:
    """Raise ``StartPathTooLong`` with the plain reason when Windows would refuse to start ``what``."""
    reason = refusal(what, program=program, folder=folder, library=library)
    if reason is not None:
        raise StartPathTooLong(reason)
