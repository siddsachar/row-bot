"""Which folder a helper may be given, and what the person is asked before it starts.

Row-Bot edits files in a code folder without a card at every level but Block, so only the person makes a folder one. A
model that names a folder gets this chat's own, or one the person has added; any other asks first, and some are never
given. Starting something in its own copy of a repository makes a folder and a branch beside it: that asks too, on the
same card.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from row_bot.data_paths import is_private_data_path, lies_in, private_data_dirs, private_data_in
from row_bot.developer import storage
from row_bot.refusals import BLOCKED_PREFIX

NEW_FOLDER_RISK = ("gives a helper a folder the person hasn't added to Row-Bot: it reads and changes files there, outside "
                   "the workspace and this chat's code folder, without asking again")
OWN_COPY_RISK = "makes a new folder and a new Git branch beside the person's repository"
_OWN_COPY_KIND = "own_copy"  # "Allow in this chat" on a copy covers later copies, never a new folder.
_NO_WAY_ROUND = "Don't look for another way to do this unless the person asks."

# Folders of the system and its programs, with everything in them.
_SYSTEM_FOLDERS = ("/bin", "/sbin", "/lib", "/lib32", "/lib64", "/usr", "/etc", "/boot", "/dev", "/proc", "/sys",
                   "/var/lib", "/var/log", "/var/db", "/System", "/Library", "/Applications")
_NOT_SYSTEM_FOLDERS = ("/usr/local", "/usr/src")  # What people put there themselves: these ask like any other.
_WINDOWS_FOLDERS = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData")


@dataclass(frozen=True)
class Folder:
    """A folder a model named: *workspace_id* once Row-Bot knows it, and whether it may be given without asking."""

    path: Path
    workspace_id: str = ""
    known: bool = False


def never_given(path: Path) -> str:
    """Why *path*, resolved, is never given to a helper at any approval level, or ""."""
    home = Path.home().resolve()
    if path == Path(path.anchor):
        return "it's a whole drive"
    if is_private_data_path(path) or path in [folder.expanduser().resolve() for folder in private_data_dirs()]:
        return "it's Row-Bot's own data"
    if lies_in(home, path):
        return "it's the home folder" if lies_in(path, home) else "the home folder is in it"
    if private_data_in(path):
        return "Row-Bot's own data is in it"
    if sys.platform == "win32":
        system, apart = [os.environ.get(name, "") for name in _WINDOWS_FOLDERS], []
    else:
        system, apart = list(_SYSTEM_FOLDERS), [Path(name).resolve() for name in _NOT_SYSTEM_FOLDERS]
    if any(lies_in(path, Path(name).resolve()) for name in system if name) and not any(
            lies_in(path, folder) for folder in apart):
        return "it belongs to the system or its programs"
    return ""


def _chat_folders(conversation_id: str) -> set[str]:
    """The ids of a chat's own code folder and its project's."""
    if not conversation_id:
        return set()
    from row_bot import chat_projects, threads

    project_id = chat_projects.project_of(conversation_id)
    project = chat_projects.get_project(project_id) if project_id else None
    return {str(value) for value in (
        threads._get_thread_developer_workspace(conversation_id),
        threads._get_thread_project_workspace(conversation_id),
        ((project or {}).get("defaults") or {}).get("workspace_id")) if value}


def _added_by_person(workspace: storage.DeveloperWorkspace, own: set[str]) -> bool:
    """Whether it's the chat's, on the person's list of code folders, or Row-Bot's own copy of one of those. A copy
    is judged by the folder its files came from, not by where it's kept."""
    from row_bot.developer.worktrees import get_worktree_for_workspace

    seen: set[str] = set()
    found: storage.DeveloperWorkspace | None = workspace
    while found is not None and found.id not in seen:
        if found.id in own or not found.hidden:
            return True
        seen.add(found.id)
        copy = get_worktree_for_workspace(found.id) or {}
        came_from = (copy.get("metadata_json") or {}).get("source_workspace_id") or copy.get("project_workspace_id")
        found = storage.get_workspace(str(came_from)) if came_from else None
    return False


def _by_name(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)).rstrip("\\/")


def _on_another_computer(given: str, workspaces: list[storage.DeveloperWorkspace]) -> bool:
    """A network path the person hasn't added, nor a folder that holds it. Told by its name: only looking at a folder
    on another computer signs in to it. Linux on this computer (WSL) has such a path too, but isn't one."""
    if not (start := given.replace("\\", "/").casefold()).startswith("//") or start.startswith(
            ("//wsl$/", "//wsl.localhost/")):
        return False
    named = Path(_by_name(given))
    inside = {_by_name(str(folder)) for folder in (named, *named.parents)}
    return not any(_by_name(item.path) in inside for item in workspaces if not item.hidden)


def find(given: str, conversation_id: str) -> Folder:
    """The folder a model named, by its path or its id; ValueError says why it can't be used."""
    given = str(given or "").strip()
    is_path = any(mark in given for mark in ("/", "\\")) or given.startswith("~")
    if given[:4].replace("\\", "/") in {"//?/", "//./"} and given[5:6] == ":":
        given = given[4:]  # Windows' long way to write a path on this computer: judged by its usual name.
    workspaces = storage.list_workspaces(include_hidden=True)
    if is_path and _on_another_computer(given, workspaces):
        raise ValueError(f"{BLOCKED_PREFIX}{given} is on another computer. The person can add it as a code folder "
                         f"themselves. {_NO_WAY_ROUND}")
    if not is_path:
        workspace = next((item for item in workspaces if item.id == given), None)
        if workspace is None:
            raise ValueError(f"No code folder has the id {given}. Leave code_folder empty for this chat's, or give a "
                             "folder's full path.")
        given = workspace.path
    path = Path(given).expanduser().resolve()
    if not path.is_dir():
        raise ValueError(f"Workspace folder does not exist: {given}")
    own = _chat_folders(conversation_id)
    workspace_id = storage._workspace_id_for_path(path)
    registered = next((item for item in workspaces if item.id == workspace_id), None)
    never = never_given(path)
    if never and not (workspace_id in own and not is_private_data_path(path)):
        instead = ("Name the folder inside it that the work needs." if path in Path.home().resolve().parents
                   or path in {Path.home().resolve(), Path(path.anchor)} else _NO_WAY_ROUND)
        raise ValueError(f"{BLOCKED_PREFIX}a helper is never given {path}: {never}. {instead}")
    for item in workspaces:
        root = Path(item.path)
        # What lies in a folder is as open as the folder; one Row-Bot never gives opens only what the chat itself has.
        if lies_in(path, root) and _added_by_person(item, own) and (item.id in own or not never_given(root)):
            return Folder(path, registered.id if registered else "", True)
    return Folder(path, registered.id if registered else "")


def register(folder: Folder) -> str:
    """The folder's id, kept as a code folder. It joins the person's list only when they themselves said yes to it:
    otherwise it's for this helper alone, and the next one asks again."""
    from row_bot.tools.approval_gate import decided_by, in_approved_call

    if folder.workspace_id and folder.known:
        return folder.workspace_id
    # In a call approved by its arguments the person saw what the model wrote, not the folder it leads to.
    listed = not folder.known and not in_approved_call() and decided_by() in {"person", "chat_grant"}
    return storage.add_or_update_local_workspace(str(folder.path), listed=listed).id


def refusal(*, tool: str, starting: str, task: str, new_folder: Path | None = None, copy_of: Path | None = None) -> str:
    """Ask once, by the approval level, before *starting* ("a helper") in a folder that isn't the person's
    (*new_folder*), in its own copy of a repository (*copy_of*), or both: why it may not start, or ""."""
    if new_folder is None and copy_of is None:
        return ""
    from row_bot.developer.worktrees import copies_folder, no_copy_reason
    from row_bot.tools.approval_gate import approval_check

    if copy_of is not None and (why := no_copy_reason(copy_of)):
        return why
    lines, risks = [], []
    if new_folder is not None:
        lines.append(f"Folder: {new_folder}\nIf you approve, Row-Bot adds it to your code folders, where it reads and "
                     "changes files without asking each time.")
        risks.append(NEW_FOLDER_RISK)
    if copy_of is not None:
        lines.append(f"This work happens in its own copy of {copy_of.name}, on a new Git branch. The copy goes in "
                     f"{copies_folder(copy_of)}; the files in {copy_of.name} stay as they are.")
        risks.append(OWN_COPY_RISK)
    where = str(new_folder) if new_folder is not None else f"its own copy of {copy_of.name}"
    label = (f"Let {starting} work in {new_folder.name}" if new_folder is not None else f"Start {starting} in {where}")
    asked, _line = approval_check(
        {"tool": tool, "label": label, "question": f"{label}?",
         "description": "\n".join(lines), "args": {"task": " ".join(str(task or "").split())[:600]},
         "grant_kind": f"{tool}:{new_folder}" if new_folder is not None else _OWN_COPY_KIND},
        risks=risks,
        blocked_message=(f"{BLOCKED_PREFIX}this chat is on Block, so {starting} can't work in {where}. "
                         f"{_NO_WAY_ROUND}"),
        cancelled_message=f"The person didn't allow {starting} to work in {where}, so nothing was started. {_NO_WAY_ROUND}",
    )
    return asked or ""
