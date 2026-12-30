"""Shared filesystem paths for local app data during the Row-Bot rebrand."""

from __future__ import annotations

import os
import unicodedata
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from row_bot.brand import APP_DATA_DIR_ENV, default_data_dir


def get_row_bot_target_data_dir(*, create: bool = True) -> Path:
    """Return the canonical Row-Bot target data directory."""
    path = Path(os.environ.get(APP_DATA_DIR_ENV) or default_data_dir())
    path = path.expanduser()
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def get_row_bot_data_dir(*, create: bool = True) -> Path:
    """Return the currently active Row-Bot data directory."""
    return get_row_bot_target_data_dir(create=create)


def use_real_data_folder() -> None:
    """Name the data folder by its real path when a link leads to it, before anything reads it.

    ``~/.row-bot`` moved to another drive with a link left behind, or a home folder that is itself behind a link:
    what Row-Bot writes there refuses links on the way (``file_ownership.guard_directory``), on purpose, so every
    tool stayed off. Without a link nothing changes: a mapped or ``subst`` drive keeps its letter.
    """
    folder = get_row_bot_data_dir(create=False).absolute()
    real = _without_links(folder)
    if real != folder:
        os.environ[APP_DATA_DIR_ENV] = str(real)


def _without_links(path: Path) -> Path:
    """*path* with each link on its way replaced by the folder it leads to. A link that leads nowhere, such as to a
    drive that isn't connected, stays, so no new folder is made in its place."""
    real = Path(path.anchor)
    for part in path.parts[1:]:
        real = real / part
        if real.is_symlink() or real.is_junction():
            try:
                real = Path(os.path.realpath(real, strict=True))
            except OSError:
                return path
    return real


def under_present_name(saved: str | os.PathLike[str], folder: Path) -> Path:
    """A path in *folder* that was saved while the folder had another name (a link to it, or where it was before it
    was moved and a link left behind), by the folder's name now. Any other path comes back as it is."""
    path = Path(saved)
    elsewhere = path.drive.startswith("\\\\") and path.drive.lower() != folder.drive.lower()
    if folder in path.parents or elsewhere:
        return path  # Another computer's folder is never asked about: it may not be connected.
    return _by_present_name(path, folder)


@lru_cache(maxsize=256)
def _by_present_name(path: Path, folder: Path) -> Path:
    """Asked of the disk once for each path: a drive that isn't connected can take seconds to answer."""
    if path.is_absolute():
        for parent in path.parents:
            try:
                if os.path.samefile(parent, folder):
                    return folder / path.relative_to(parent)
            except OSError:
                continue
    return path


# Where Row-Bot keeps what it downloads (SB1): a sandbox is given its host's, so nothing is downloaded twice.
DOWNLOADS_DIR_ENV = "ROW_BOT_DOWNLOADS_DIR"
# The folder the person chose for it (Settings › Storage), recorded in the data folder.
DOWNLOADS_LOCATION_FILE = "downloads_location.json"
# What lives there, by the same relative paths as in the data folder: every runtime except Learning's (which keeps
# its place in the data folder), local models, ffmpeg, the WhatsApp bridge's Node.js and the voice and speech
# models. Moving the location moves exactly these.
DOWNLOAD_FOLDERS = ("runtimes", "local_models", "ffmpeg", "node", "kokoro", "cache/whisper", "cache/sensevoice",
                    "cache/embeddings", "models/speech")
STAYS_IN_DATA_FOLDER = ("runtimes/learning",)


def chosen_downloads_dir() -> Path | None:
    """The folder the person chose for models and runtimes, or None (the data folder)."""
    import json

    record = get_row_bot_data_dir(create=False) / DOWNLOADS_LOCATION_FILE
    try:
        chosen = json.loads(record.read_text(encoding="utf-8")).get("path")
    except (OSError, ValueError, AttributeError):
        return None
    # Another system's path isn't absolute here: it would name a folder inside the current one or on its drive.
    return Path(chosen) if isinstance(chosen, str) and chosen and Path(chosen).is_absolute() else None


def downloads_dir() -> Path:
    """Where Row-Bot keeps the models and runtimes it downloads: a sandbox's host's (``ROW_BOT_DOWNLOADS_DIR``),
    else the folder the person chose in Settings › Storage, else the data folder. Inside it they keep the paths
    they have in the data folder (``DOWNLOAD_FOLDERS``)."""
    configured = str(os.environ.get(DOWNLOADS_DIR_ENV) or "").strip()
    if configured:
        return Path(configured).expanduser()
    return chosen_downloads_dir() or get_row_bot_data_dir(create=False)


def models_folder_words() -> str:
    """Where a download card says a model or runtime is kept: "Row-Bot's models folder (~/…)"."""
    return f"Row-Bot's models folder ({display_path(downloads_dir())})"


def default_workspace_root() -> Path:
    """The workspace folder until the person chooses one: ``ROW_BOT_WORKSPACE`` (a sandbox's own), else
    Documents/Row-Bot in their home."""
    from row_bot.brand import APP_WORKSPACE_ENV, DEFAULT_WORKSPACE_DIR_NAME

    configured = str(os.environ.get(APP_WORKSPACE_ENV) or "").strip()
    return Path(configured).expanduser() if configured else Path.home() / "Documents" / DEFAULT_WORKSPACE_DIR_NAME


@dataclass(frozen=True)
class Workspace:
    """Where Row-Bot works: ``folder``, and the folder saved in Settings when that one isn't here (``missing``)."""

    folder: Path
    missing: str = ""


# The workspace of the turn running here: settled when it starts, so a disk that comes or goes, or another choice in
# Settings, never splits one turn over two folders. None outside a turn.
_turn_workspace: ContextVar[Workspace | None] = ContextVar("turn_workspace", default=None)


def workspace_now(saved: str | None = None, *, for_a_page: bool = False) -> Workspace:
    """The folder chosen in Settings (``filesystem.workspace_root``) while it is there, else Row-Bot's default one.

    A chosen folder that isn't there (another computer's, after a restore; on a disk that isn't connected; deleted or
    renamed) is never made anew and stays saved: once it is back, it counts again. One inside Row-Bot's own program
    folder never counts: an update replaces what is there. *saved* is the choice when the caller read the settings
    itself. A page doesn't wait on a drive that doesn't answer (*for_a_page*).
    """
    from row_bot.tools import registry

    default = default_workspace_root()
    if saved is None:
        saved = registry.get_tool_config("filesystem", "workspace_root", "")
    configured = str(saved or "").strip()
    if not configured:
        return Workspace(default)
    try:
        chosen = Path(configured).expanduser()
        if chosen == default:  # Saved by a Row-Bot before 5.6 at its first use; made when it isn't there.
            return Workspace(default)
        if (_answers(chosen) if for_a_page else folder_is_here(chosen)) and not in_program_folder(chosen):
            return Workspace(chosen)
    except (OSError, ValueError, RuntimeError):  # A name this system can't have, or another person's "~name".
        pass
    return Workspace(default, missing=configured)


def folder_is_here(saved: str | os.PathLike[str]) -> bool:
    """Whether a folder saved in a setting is on this computer. Another system's path never is: "C:\\Users\\…" would be
    a folder inside the current one on a Mac or Linux, and "/Users/…" one on the current drive on Windows."""
    try:
        return Path(saved).is_absolute() and Path(saved).is_dir()
    except (OSError, ValueError):
        return False


def _answers(folder: Path) -> bool:
    from row_bot.conversation_resources import _leads_to

    return folder.is_absolute() and _leads_to(str(folder)) is not None


@lru_cache(maxsize=1)
def program_folders() -> tuple[Path, ...]:
    """The folders of the installed Row-Bot itself, which an update replaces: every version, and the Mac's app.
    None when Row-Bot runs from a source checkout."""
    from row_bot.install_layout import InstallKind, detect
    from row_bot.runtime_paths import app_root

    layout = detect()
    folders = [layout.root] if layout.root is not None else []
    if layout.kind is InstallKind.CONTAINER:
        folders.append(app_root())
    if layout.kind is InstallKind.MACOS:
        from row_bot.computer_use.mac_grants import app_bundle

        folders.append(app_bundle())
    return tuple(folder.resolve() for folder in folders if folder is not None)


def in_program_folder(folder: Path) -> bool:
    """Whether *folder* is Row-Bot's own program folder or in it."""
    try:
        resolved = folder.resolve()
    except (OSError, ValueError):
        return False
    return any(lies_in(resolved, program) for program in program_folders())


def workspace_in_use() -> Workspace:
    """The running turn's workspace, else ``workspace_now``."""
    return _turn_workspace.get() or workspace_now()


def hold_workspace(folder: str = "") -> Workspace:
    """Settle this turn's workspace: *folder*, the one a turn that goes on began in, else the one of now."""
    held = workspace_now()
    if folder and Path(folder) != held.folder:
        held = Workspace(Path(folder))
    _turn_workspace.set(held)
    return held


def let_go_of_workspace() -> None:
    """The turn is over: what runs here next finds the workspace of its own time."""
    _turn_workspace.set(None)


def workspace_folder(*, create: bool = True) -> Path:
    """The person's workspace folder, where the file tools work and the shell starts outside a code folder.

    The one answer for everything that works in it or names it (the file tools, the shell, the approval rules, the
    turn context, drafts, exports, backups, goal checks, watches): the running turn's, else the one of now
    (``workspace_now``). *create* makes the default folder; a chosen one that has gone during the turn raises
    ``FileNotFoundError``, for a folder of that name made anew wouldn't be the person's.
    """
    folder = workspace_in_use().folder
    if create:
        if folder == default_workspace_root():
            folder.mkdir(parents=True, exist_ok=True)
        elif problem := workspace_gone(folder):
            raise FileNotFoundError(problem)
    return folder


def workspace_gone(folder: Path | str) -> str:
    """Why nothing can be done in *folder*, the workspace this turn began in: it isn't there any more. Else ""."""
    if Path(folder).is_dir() or Path(folder) == default_workspace_root():  # The default one is made again.
        return ""
    now = workspace_now().folder
    instead = "" if now == Path(folder) else f" From the next message on, Row-Bot works in {display_path(now)}."
    return (f"The workspace folder {display_path(folder)} isn't there any more (deleted, renamed, or its disk was "
            f"disconnected), so nothing was read or changed. Tell the person.{instead}")


def display_path(path: Path | str) -> str:
    """*path* as the model is told it: ``~/…`` under the home folder, so the account name isn't sent with it.

    A folder elsewhere (``D:\\Work``) is the person's own choice and is shown as it is. The file tools and both
    shells expand ``~``.
    """
    folder = Path(path).expanduser()
    home = Path.home()
    if not folder.is_relative_to(home):
        return str(folder)
    relative = folder.relative_to(home).as_posix()
    return "~" if relative == "." else f"~/{relative}"


def private_data_dirs() -> list[Path]:
    """Row-Bot's data folder, and the server secrets folder when one is in use (a self-hosted install's keys);
    in a sandbox (5.3.1 B4), the real data folder it was started from too, and where this computer's tools keep the
    person's sign-ins (``sandbox_places.login_places``)."""
    from row_bot.secret_store import server_secrets_dir

    folders = [get_row_bot_data_dir(create=False)]
    secrets_dir = server_secrets_dir()
    if secrets_dir is not None:
        folders.append(secrets_dir)
    parent = str(os.environ.get("ROW_BOT_SANDBOX_OF") or "").strip()
    if parent:
        from row_bot.sandbox_places import login_places

        folders += [Path(parent), *login_places()]
    return folders


def sandbox_workspace() -> Path | None:
    """In a sandbox (5.3.1 B4), its own workspace: it lies inside the data folder the sandbox was started
    from, which is otherwise private to it."""
    from row_bot.brand import APP_WORKSPACE_ENV

    configured = str(os.environ.get(APP_WORKSPACE_ENV) or "").strip()
    if not configured or not str(os.environ.get("ROW_BOT_SANDBOX_OF") or "").strip():
        return None
    return Path(configured).expanduser().resolve()


def own_workspaces() -> list[Path]:
    """Workspaces that lie inside a private folder on purpose and stay the agent's to use: a sandbox's own
    (5.3.1 B4); otherwise the default one, Documents/Row-Bot in the home folder. On a computer the home and the
    data folder are apart, but in the container image the home is the data folder (HOME=/data), so the default
    workspace lies inside it. A sandbox never gets the real Row-Bot's workspace."""
    from row_bot.brand import DEFAULT_WORKSPACE_DIR_NAME

    sandbox = sandbox_workspace()
    if sandbox is not None:
        return [sandbox]
    return [(Path.home() / "Documents" / DEFAULT_WORKSPACE_DIR_NAME).expanduser().resolve()]


# A sandbox's own files, inside its folder (``sandboxes/<box-…>/``): its workspace and its media (SB6).
_SANDBOX_FILES = (("workspace",), ("data", "media"))


def sandbox_files(path: str | os.PathLike[str]) -> bool:
    """True when *path*, resolved (``..`` and links followed), lies in the workspace or media of one of this
    Row-Bot's sandboxes (SB6). The person's own local files, as their workspace is: the host's file tools read and
    copy from them without asking. The rest of a sandbox's folder (its settings, chats and sign-ins) stays private.
    Never true in a sandbox itself."""
    import re

    if str(os.environ.get("ROW_BOT_SANDBOX_OF") or "").strip():
        return False
    try:
        resolved = Path(path).expanduser().resolve()
        root = (get_row_bot_data_dir(create=False) / "sandboxes").expanduser().resolve()
        parts = resolved.relative_to(root).parts
    except (OSError, ValueError):
        return False
    return bool(parts) and re.fullmatch(r"box-[0-9a-f]{8}", parts[0]) is not None and any(
        parts[1:1 + len(files)] == files for files in _SANDBOX_FILES)


def _spelled(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def lies_in(path: Path, folder: Path) -> bool:
    """Whether *path* is *folder* or in it, both resolved. A disk that takes ``.Row-Bot`` for ``.row-bot`` (a Mac's)
    keeps the case it was asked with, so another spelling of the folder is looked up there."""
    if path == folder or folder in path.parents:
        return True
    above = Path(*path.parts[:len(folder.parts)])
    try:
        return _spelled(str(above)) == _spelled(str(folder)) and os.path.samefile(above, folder)
    except OSError:
        return False


def is_private_data_path(path: str | os.PathLike[str]) -> bool:
    """True when *path* is Row-Bot's data folder or the server secrets folder, or inside one of them; an own
    workspace (``own_workspaces``) inside one of them is not, nor a sandbox's made-up files (``sandbox_files``)."""
    try:
        resolved = Path(path).expanduser().resolve()
        folders = [folder.expanduser().resolve() for folder in private_data_dirs()]
        workspaces = own_workspaces()
    except (OSError, ValueError):
        return False
    if sandbox_files(resolved):
        return False

    return any(lies_in(resolved, folder)
               and not any(lies_in(resolved, workspace) and folder in workspace.parents for workspace in workspaces)
               for folder in folders)


def private_data_in(folder: Path) -> list[Path]:
    """Row-Bot's private folders beneath *folder* (resolved), such as a code folder opened on the whole home folder.
    Each is written as *folder* is, and beneath it as on the disk, so it compares with what is listed there."""
    found = []
    for private in (item.expanduser().resolve() for item in private_data_dirs()):
        if lies_in(private, folder) and not lies_in(folder, private):
            place = folder
            for name in private.parts[len(folder.parts):]:
                place /= _name_on_disk(place, name)
            found.append(place)
    return found


def _name_on_disk(folder: Path, name: str) -> str:
    try:
        names = os.listdir(folder)
        return name if name in names else next(
            (found for found in names if _spelled(found) == _spelled(name)
             and os.path.samefile(folder / found, folder / name)), name)
    except OSError:
        return name


# Parts of the data folder that hold tools Row-Bot downloaded and results it made, not conversations,
# settings, approvals or keys. A command may use them like any other folder, by the approval level
# (5.3.1 A1): the managed ffmpeg, recordings and exported media, logs.
SHARED_DATA_FOLDERS = frozenset({
    "ffmpeg", "runtimes", "node", "media", "recordings", "exports", "downloads", "channel_outputs",
    "vision-frames", "logs", "font_cache", "published",
})


def shared_data_folder(relative: str) -> bool:
    """True when *relative* (a path inside the data folder, with / separators) lies in a shared part of it."""
    first = relative.strip("/").split("/", 1)[0]
    return first in SHARED_DATA_FOLDERS


def get_tasks_db_path(*, create_parent: bool = True) -> Path:
    """Return the task database path."""
    data_dir = get_row_bot_data_dir(create=create_parent)
    return data_dir / "tasks.db"


def get_memory_db_path(*, create_parent: bool = True) -> Path:
    """Return the memory database path."""
    data_dir = get_row_bot_data_dir(create=create_parent)
    return data_dir / "memory.db"


def get_threads_db_path(*, create_parent: bool = True) -> Path:
    """Return the thread metadata/checkpoint database path."""
    data_dir = get_row_bot_data_dir(create=create_parent)
    return data_dir / "threads.db"


def get_usage_db_path(*, create_parent: bool = True) -> Path:
    """Return the local model-usage ledger path (token counts only)."""
    data_dir = get_row_bot_data_dir(create=create_parent)
    return data_dir / "usage.db"


def get_activity_db_path(*, create_parent: bool = True) -> Path:
    """Return the activity log's path (every tool action, its outcome and who decided)."""
    data_dir = get_row_bot_data_dir(create=create_parent)
    return data_dir / "activity.db"


def get_access_db_path(*, create_parent: bool = True) -> Path:
    """Return the access database path.

    The physical filename remains ``mobile.db`` for a safe in-place migration
    of existing companion devices.
    """
    data_dir = get_row_bot_data_dir(create=create_parent)
    return data_dir / "mobile.db"


def get_mobile_db_path(*, create_parent: bool = True) -> Path:
    """Compatibility alias for :func:`get_access_db_path`."""
    return get_access_db_path(create_parent=create_parent)


def describe_data_paths() -> dict[str, str]:
    """Return support-friendly local data paths."""
    data_dir = get_row_bot_data_dir(create=False)
    return {
        "data_dir": str(data_dir),
        "tasks_db": str(data_dir / "tasks.db"),
        "memory_db": str(data_dir / "memory.db"),
        "threads_db": str(data_dir / "threads.db"),
        "access_db": str(data_dir / "mobile.db"),
        "mobile_db": str(data_dir / "mobile.db"),
        "logs_dir": str(data_dir / "logs"),
    }
