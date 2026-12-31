"""Filesystem tool — sandboxed file operations within a user-configured workspace."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from pathlib import Path

from langchain_community.tools.file_management import MoveFileTool, WriteFileTool
from langchain_community.tools.file_management.utils import (
    INVALID_PATH_TEMPLATE, BaseFileToolMixin, FileValidationError,
)
from langchain_core.tools import BaseTool as LangChainTool
from pydantic import BaseModel, Field

from row_bot.refusals import BLOCKED_PREFIX, is_blocked
from row_bot import text_files
from row_bot.data_paths import is_private_data_path, workspace_gone
from row_bot.tools.base import BaseTool
from row_bot.tools.workspace_delete import ONLY_THEM
from row_bot.tools import file_change_text, registry

# Operations the user can enable, grouped by risk level
_SAFE_OPS = ["read_file", "list_directory", "file_search"]
_WRITE_OPS = ["write_file", "copy_file", "export_to_pdf"]
_DESTRUCTIVE_OPS = ["move_file", "file_delete"]
ALL_OPERATIONS = _SAFE_OPS + _WRITE_OPS + _DESTRUCTIVE_OPS

# Default: every operation. Moving and deleting ask by the approval level like any change (5.3.1 A1).
DEFAULT_OPERATIONS = ALL_OPERATIONS
# The operations workspace_find runs: with no pattern it lists a folder, with one it searches beneath it.
_FIND_OPS = ("list_directory", "file_search")
# Said once, on the tool that saves a new file; the turn context names the workspace folder (B1).
_SCOPE_NOTE = (
    "(Paths are relative to the workspace folder. An absolute path elsewhere on this "
    "computer works too, after the person's approval.)"
)

class FileSystemTool(BaseTool):

    @property
    def name(self) -> str:
        return "filesystem"

    @property
    def display_name(self) -> str:
        return "📁 Filesystem"

    @property
    def description(self) -> str:
        return (
            "Read, write, search, copy, move, and delete files within a "
            "sandboxed workspace folder. Use this when the user asks to "
            "create files, read local files, organise folders, save notes, "
            "or manage files on disk."
        )

    @property
    def enabled_by_default(self) -> bool:
        return True

    @property
    def required_api_keys(self) -> dict[str, str]:
        return {}

    @property
    def config_schema(self) -> dict[str, dict]:
        return {
            "workspace_root": {
                "label": "Workspace folder",
                "type": "folder",
                "default": "",
            },
            "selected_operations": {
                "label": "Allowed operations",
                "type": "multicheck",
                "default": DEFAULT_OPERATIONS,
                "options": ALL_OPERATIONS,
            },
        }

    @property
    def destructive_tool_names(self) -> set[str]:
        return {"workspace_move_file", "workspace_delete_file"}

    @property
    def untrusted_tool_names(self) -> set[str]:
        return {"workspace_read_file"}

    # ── Build the toolkit tools ──────────────────────────────────────────────
    def _get_workspace_root(self) -> str:
        """The turn's workspace folder. A default one is never saved as the person's choice: on another computer,
        after a restore, that folder wouldn't be there."""
        from row_bot.data_paths import workspace_folder

        folder = workspace_folder(create=False)
        # One that has gone during the turn keeps its tools: each says so (``workspace_gone``) and makes nothing.
        return str(folder if workspace_gone(folder) else workspace_folder())

    def _get_selected_operations(self) -> list[str]:
        ops = self.get_config("selected_operations", DEFAULT_OPERATIONS)
        return [op for op in ops if op in ALL_OPERATIONS]

    def as_langchain_tools(self) -> list:
        """Return the selected FileManagementToolkit tools, sandboxed to
        the configured workspace root.  The default ``read_file`` tool is
        replaced with a custom version that can also read PDF files."""
        from langchain_community.agent_toolkits import FileManagementToolkit

        root = self._get_workspace_root()

        selected = self._get_selected_operations()
        if not selected:
            return []

        # Separate custom tools from LangChain FileManagementToolkit tools. Listing and searching are
        # one tool, workspace_find; each stays its own allowed operation.
        _CUSTOM_OPS = {"write_file", "export_to_pdf", *_FIND_OPS}
        lc_selected = [op for op in selected if op not in _CUSTOM_OPS]

        tools = []
        if lc_selected:
            toolkit = FileManagementToolkit(
                root_dir=root,
                selected_tools=lc_selected,
            )
            tools = [_MoveFileTool(root_dir=root) if tool.name == "move_file" else tool for tool in toolkit.get_tools()]
        if "write_file" in selected:  # Editing part of a file is the same permission as writing one.
            tools += [_WriteFileTool(root_dir=root), _EditFileTool(root_dir=root)]

        # Wrap each built-in tool to normalise paths, add sandbox
        # redirect for out-of-workspace paths, rename to workspace_*,
        # and enrich descriptions with scope info.
        tools = [_wrap_tool_with_path_fix(t, root) for t in tools]

        # Replace the default read_file with our PDF-aware version
        if "read_file" in selected:
            tools = [t for t in tools if t.name != "workspace_read_file"]
            tools.append(_make_pdf_aware_read_tool(root))

        finding = [op for op in _FIND_OPS if op in selected]
        if finding:
            tools.append(_make_find_tool(root, finding))

        # Add export_to_pdf sub-tool
        if "export_to_pdf" in selected:
            tools.append(_make_export_to_pdf_tool(root))

        return tools

    def execute(self, query: str) -> str:
        # Not used — as_langchain_tools() provides individual tools directly
        return "Use the individual file operations instead."


def _within(path: Path, root: str | Path) -> bool:
    """True when *path* is *root* or inside it; a sibling such as ``Row-Bot2`` beside ``Row-Bot`` is not."""
    import os

    resolved = os.path.normcase(str(Path(path).resolve()))
    base = os.path.normcase(str(Path(root).resolve()))
    return resolved == base or resolved.startswith(base.rstrip(os.sep) + os.sep)


def _normalise_path(file_path: str, root_dir: str) -> str:
    """Strip the workspace folder name from the front of *file_path* if the
    LLM redundantly included it, and convert absolute paths that fall inside
    the workspace to relative ones.

    Examples (root_dir = ``D:\\Row-BotWorkspace``):
    - ``Row-BotWorkspace/notes.txt``  →  ``notes.txt``
    - ``D:\\Row-BotWorkspace\\notes.txt``  →  ``notes.txt``
    - ``notes.txt``  →  ``notes.txt``  (unchanged)
    """
    import os
    from pathlib import Path

    fp = file_path.replace("\\", "/").strip().strip("/")
    root_name = Path(root_dir).name  # e.g. "Row-BotWorkspace"

    # Strip leading workspace folder name (case-insensitive)
    if fp.lower().startswith(root_name.lower() + "/"):
        fp = fp[len(root_name) + 1:]
    elif fp.lower() == root_name.lower():
        fp = "."

    # Handle absolute paths inside the workspace. The stripping above drops a POSIX path's leading "/", so an
    # absolute path resolves from what was given. The turn context names the workspace in its ``~`` form.
    try:
        given = Path(file_path.strip()).expanduser()
        resolved = (given if given.is_absolute() else Path(fp)).resolve()
        root_resolved = Path(root_dir).resolve()
        if _within(resolved, root_resolved):
            rel = os.path.relpath(resolved, root_resolved)
            fp = rel.replace("\\", "/")
    except (OSError, ValueError):
        pass

    return fp


def _is_outside_workspace(value: str, root_dir: str) -> bool:
    """Return True if *value* looks like an absolute path that falls outside
    the workspace *root_dir*.  Relative paths are assumed to resolve inside; ``~`` is the home folder."""
    import os
    from pathlib import Path

    v = os.path.expanduser(value.strip()).replace("\\", "/")
    # Only flag absolute paths (Windows drive letter or Unix /)
    if not (v.startswith("/") or (len(v) >= 2 and v[1] == ":")):
        return False
    try:
        resolved = Path(v).resolve()
        root_resolved = Path(root_dir).resolve()
        return not _within(resolved, root_resolved)
    except (OSError, ValueError):
        return False


PRIVATE_DATA_PATH_REFUSAL = (
    "Error: this path is inside Row-Bot's private data folder (conversations, settings, keys), which agents "
    "can't read or change."
)

def private_path_refusal() -> str:
    """Why a path is private: Row-Bot's data folder; in a sandbox, a sign-in of the person's on this computer too."""
    from row_bot.sandboxes import is_sandbox

    if not is_sandbox():
        return PRIVATE_DATA_PATH_REFUSAL
    return ("Error: this path is inside Row-Bot's private data folder (conversations, settings, keys), or is where a "
            "program on this computer keeps the person's sign-in. A sandbox can't read or change either.")


# The workspace itself is never deleted or moved away, at any approval level: not by ".", "", its own path or a
# folder holding it. Its files and folders, named, are.
_WHOLE_WORKSPACE_REFUSALS = {
    "file_delete": ("file_path", f"{BLOCKED_PREFIX}You can't delete the whole workspace. "
                                 + ONLY_THEM.format(what="delete")),
    "move_file": ("source_path", f"{BLOCKED_PREFIX}You can't move the whole workspace. "
                                 + ONLY_THEM.format(what="move")),
}


def _whole_workspace_refusal(operation: str, kwargs: dict, root_dir: str) -> str:
    """The refusal when *operation* would delete or move the workspace folder itself, else ''."""

    key, refusal = _WHOLE_WORKSPACE_REFUSALS.get(operation, ("", ""))
    value = kwargs.get(key)
    if not isinstance(value, str):
        return ""
    try:
        return refusal if _within(Path(root_dir), _absolute(value, root_dir)) else ""
    except (OSError, ValueError):
        return ""


def _taken_from_git(source: Path, written: str) -> str:
    """The refusal for moving Git's own folder, or a file in it, away; a bare repository moves whole, as a folder."""
    from row_bot.developer.edits import GIT_FOLDER_REFUSAL, in_git_folder, is_git_name

    names = [*written.replace("\\", "/").split("/"), *source.parts]
    refused = any(is_git_name(name) for name in names) or in_git_folder("", source.parent)
    return f"{BLOCKED_PREFIX}{GIT_FOLDER_REFUSAL}" if refused else ""


def _git_folder_refusal(target: Path, written: str, root_dir: str = "") -> str:
    """The refusal when a file saved as *written* would land in Git's own folder; "" for every other file. The same
    at every approval level, as for Developer's edits."""
    from row_bot.developer.edits import GIT_FOLDER_REFUSAL, in_git_folder

    root = Path(root_dir).resolve() if root_dir else None
    return f"{BLOCKED_PREFIX}{GIT_FOLDER_REFUSAL}" if in_git_folder(written, target, root) else ""


# File operations that only read: outside the workspace they still ask, since they reach the person's
# other files, but the card says reading.
_READING_OPERATIONS = {"read_file", "list_directory", "file_search"}


def outside_workspace_refusal(operation: str, paths: list[Path], *, tool: str = "",
                              replacing: list[Path] | None = None,
                              change: _Change | None = None) -> tuple[str | None, str]:
    """Ask by the approval level before a file operation reaches outside the workspace (5.3.1 B1).

    Returns the refusal (None when it may run) and the approval line for the result. Row-Bot's data
    folder stays refused at every level. *replacing*: files there now that it overwrites, which the
    card says (#1822), so this one card covers them; *change*: what it does to the file, for its Review.
    """
    from row_bot.data_paths import sandbox_files
    from row_bot.tools.approval_gate import approval_check

    if any(is_private_data_path(path) for path in paths):
        return private_path_refusal(), ""
    reading = operation in _READING_OPERATIONS
    if reading:
        # A sandbox's workspace and media are read without asking, as the workspace is (SB6).
        paths = [path for path in paths if not sandbox_files(path)]
        if not paths:
            return None, ""
    names = [str(path) for path in paths]
    replaced = [str(path) for path in replacing or []]
    payload = {
        "tool": tool or f"workspace_{operation}",
        "label": "Read outside the workspace?" if reading else "Change files outside the workspace?",
        # The card asks by the tool ("Write a file?"); this line says where.
        "description": "Outside the workspace: " + ", ".join(names) + (
            f". What is there now at {', '.join(replaced)} is replaced." if replaced else ""),
        "args": {"paths": names},
        # Allowing one tool's reading in a chat never allows its saving.
        **({"grant_kind": f"{tool}:read"} if reading and tool and not tool.startswith("workspace_") else {}),
    }

    def ask(card: dict) -> tuple[str | None, str]:
        return approval_check(
            card,
            risks=("reaches files outside the workspace", *((REPLACE_RISK,) if replaced else ())),
            blocked_message=(f"{BLOCKED_PREFIX}{', '.join(names)} is outside the workspace, and this chat is on Block. "
                             f"{_NO_WAY_ROUND}"),
            cancelled_message=f"Cancelled: nothing outside the workspace was read or changed. {_NO_WAY_ROUND_UNLESS_ASKED}",
        )

    return ask(payload) if change is None else ask_showing(change, payload, ask)


def _absolute(value: str, root_dir: str) -> Path:
    given = Path(value.strip()).expanduser()
    return (given if given.is_absolute() else Path(root_dir) / _normalise_path(value, root_dir)).resolve()


# ── Changing files in the workspace goes through the level (GitHub #1822) ────
# Ask asks before anything that makes changes, and Block runs nothing that does, as the levels promise and as
# run_command already did: a command that writes a new file asks under Ask too. A new file loses nothing, so
# Auto and Hands-off save it unasked. Replacing, editing, adding to or copying over a file that is there goes
# through the level like any other change: the person under Ask, the reviewer first under Auto (a web page that
# says "overwrite thesis.txt" doesn't get its way), refused under Block. The cards speak as the video tool's do.

REPLACE_RISK = "overwrites an existing file in the workspace"
CHANGE_RISK = "changes an existing file in the workspace"
# "Allow in this chat" on one of these covers later ones of the same kind only: allowing new files never
# allows replacing one.
_NEW_KIND = "workspace_file:new"
_CHANGE_KIND = "workspace_file:change"


class _Change(BaseModel):
    """One file change inside the workspace, as its card and refusal say it."""

    tool: str
    path: str  # relative to the workspace, with forward slashes
    kind: str  # "new", "replace", "edit" or "append"
    copy_of: str = ""  # a copy's source, as given
    what: str = "new text"  # what a file there now is replaced with
    parts: int = 0  # an edit's number of changes
    # What a yes to it covers: another one by the time of the yes is asked again.
    binding: str = ""
    approved: str = ""  # What the file must still hold when it is written (the write and edit tools' *approved*).
    # The change itself, worked out only when the person is asked; never part of the card (``waiting_changes``).
    show: Callable[[], str] | None = Field(default=None, exclude=True, repr=False)


def _shown(target: Path, root_dir: str) -> str:
    return os.path.relpath(target, Path(root_dir).resolve()).replace("\\", "/")


def _change_card(change: _Change) -> dict:
    card = _change_words(change)
    return {**card, "binding": change.binding} if change.binding else card


def _change_words(change: _Change) -> dict:
    path = change.path
    if change.kind == "new":
        detail = f" as a copy of {change.copy_of}" if change.copy_of else ""
        return {"tool": change.tool, "label": "Save a file", "question": f"Save {path} in the workspace?",
                "description": f"Row-Bot will save {path}{detail} in the workspace. Nothing there now is changed.",
                "risk_class": "low", "args": {"path": path}, "grant_kind": _NEW_KIND}
    if change.kind == "replace":
        what = f"a copy of {change.copy_of}" if change.copy_of else change.what
        return {"tool": change.tool, "label": "Replace a file", "question": f"Replace {path} in the workspace?",
                "description": f"Row-Bot will overwrite {path} in the workspace with {what}. What is there now "
                               "is replaced.",
                "risk_class": "medium", "args": {"path": path}, "grant_kind": _CHANGE_KIND}
    if change.kind == "append":
        return {"tool": change.tool, "label": "Add to a file", "question": f"Add to {path} in the workspace?",
                "description": f"Row-Bot will add text to the end of {path} in the workspace. What is there now "
                               "stays.",
                "risk_class": "medium", "args": {"path": path}, "grant_kind": _CHANGE_KIND}
    parts = f"{change.parts} part{'s' if change.parts != 1 else ''}"
    return {"tool": change.tool, "label": "Edit a file", "question": f"Edit {path} in the workspace?",
            "description": f"Row-Bot will change {parts} of {path} in the workspace; the rest stays as it is.",
            "risk_class": "medium", "args": {"path": path}, "grant_kind": _CHANGE_KIND}


# A refusal says not to route round it: the model offered to delete a file Block kept and write it again.
_NO_WAY_ROUND = ("Don't look for another way to do this: the person can allow it by choosing another approval level "
                 "for this chat.")
_NO_WAY_ROUND_UNLESS_ASKED = "Don't look for another way to do this unless they ask."
_CHANGE_WORDS = {"new": ("Saving", "saving", "nothing was saved"),
                 "replace": ("Replacing", "replacing", "it was left as it is"),
                 "edit": ("Editing", "editing", "it was left as it is"),
                 "append": ("Adding to", "adding to", "it was left as it is")}


def ask_showing(change: _Change, card: dict,
                ask: Callable[[dict], tuple[str | None, str]]) -> tuple[str | None, str]:
    """*ask* with *change*'s *card*, whose Review shows the change for as long as it waits.

    The text stays in memory (``waiting_changes``): the card is stored, and holds only what binds the yes to exactly
    this change. A yes given to a card from before Row-Bot restarted, which couldn't show it, writes nothing.
    """
    from row_bot import waiting_changes
    from row_bot.approval_policy import normalize_approval_mode
    from row_bot.tools import approval_gate

    if not change.binding or change.show is None:
        return ask(card)
    show = change.show
    (refusal, line), unseen = waiting_changes.ask_showing(
        {**card, "binding": change.binding}, lambda: (show(),), ask,
        asks=normalize_approval_mode(approval_gate.current_approval_mode()) in {"approve", "auto"})
    if refusal is None and unseen and approval_gate.decided_by() == "person":
        return (f"Nothing was written to {change.path}: Row-Bot restarted while the person was being asked, so their "
                "card couldn't show the change. Call the tool again; they'll be asked with the change."), line
    return refusal, line


def change_refusal(change: _Change) -> str | None:
    """Ask by the level before *change* runs: the refusal, or None when it may run."""
    from row_bot.approval_policy import normalize_approval_mode
    from row_bot.tools import approval_gate

    card = _change_card(change)
    # Unless its card was shown on Ask before the level was changed: then the person's answer decides.
    if (change.kind == "new" and not approval_gate.card_was_shown(card)
            and normalize_approval_mode(approval_gate.current_approval_mode()) in {"auto", "full"}):
        return None
    doing, asked, left = _CHANGE_WORDS[change.kind]
    refusal, _line = ask_showing(change, card, lambda asked_card: approval_gate.approval_check(
        asked_card,
        risks=() if change.kind == "new" else (REPLACE_RISK if change.kind == "replace" else CHANGE_RISK,),
        blocked_message=(f"{BLOCKED_PREFIX}{doing} {change.path} needs approval, and this chat is on Block; {left}. "
                         f"{_NO_WAY_ROUND}"),
        cancelled_message=(f"The person didn't allow {asked} {change.path}; {left}. "
                           f"{_NO_WAY_ROUND_UNLESS_ASKED}"),
    ))
    return refusal


def made_files(path: str, files: list[tuple[Path, str]], *, tool: str, what: str, covers: object,
               sizes: Callable[[], list[int | None]]) -> _Change:
    """Files *tool* made itself (*what*: "a new video"), each with its place and its name in the workspace, as one
    change named *path*: its card shows nothing of what is in them, and says so. A yes is to exactly *covers*, over
    what is there now. *sizes*: theirs, read only when the person is asked."""
    from row_bot.tools.approval_gate import call_binding

    now = [target.stat().st_size if target.is_file() else None for target, _name in files]
    return _Change(tool=tool, path=path, kind="new" if all(size is None for size in now) else "replace", what=what,
                   binding=call_binding(tool, [path, what, covers, *(file_change_text.mark(at) for at, _name in files)]),
                   show=lambda: file_change_text.not_texts(
                       [(name, there, size) for (_at, name), there, size in zip(files, now, sizes(), strict=True)],
                       f"It's {what}: what's in it isn't shown here." if len(files) == 1
                       else f"They're {what}: what's in them isn't shown here."))


def _climbs(name: str, root_dir: str) -> bool:
    """Whether a relative *name* leaves the workspace by its own words ("../"), not through a link."""
    if Path(name.strip()).expanduser().is_absolute():
        return False
    return os.path.normpath(_normalise_path(name, root_dir)).split(os.sep)[0] == os.pardir


def _climbs_refusal(name: str, root_dir: str) -> str:
    return f"Error: path '{name}' climbs out of the workspace folder ({root_dir}); give the file's full path instead."


def ask_to_save(name: str, root_dir: str, *, tool: str, what: str) -> tuple[Path, str]:
    """Where a tool that makes a file (*what*, "a new PDF") saves it under *name*, and why it may not, or "".

    Found as every other file tool finds a path (#1822): one elsewhere, by its full path or through a link in the
    workspace, asks first, Row-Bot's data folder and Git's own never, and one that climbs out is refused.
    """
    path = _absolute(name, root_dir)
    if is_private_data_path(path):
        return path, private_path_refusal()
    inside = _within(path, root_dir)
    if refusal := _git_folder_refusal(path, name, root_dir if inside else ""):
        return path, refusal
    there = path.is_file()
    if not inside and _climbs(name, root_dir):
        refusal = _climbs_refusal(name, root_dir)
    elif not inside:
        refusal, _line = outside_workspace_refusal(tool, [path], tool=tool, replacing=[path] if there else [],
                                                   change=_made(path, str(path), tool=tool, what=what))
    else:
        refusal = change_refusal(_made(path, _shown(path, root_dir), tool=tool, what=what))
    return path, refusal or ""


def _made(target: Path, path: str, *, tool: str, what: str) -> _Change:
    """A file a tool makes itself (*what*, "a new PDF"): its card shows nothing of what is in it, and says so."""
    from row_bot.tools.approval_gate import call_binding

    now = target.stat().st_size if target.is_file() else None
    kept = file_change_text.mark(target)
    return _Change(tool=tool, path=path, kind="new" if now is None else "replace", what=what,
                   binding=call_binding(tool, [path, what, kept]),
                   show=lambda: file_change_text.not_text(
                       path, f"It's {what}: what's in it isn't shown here.", now, None))


def ask_to_read(name: str, root_dir: str, *, tool: str) -> tuple[Path, str]:
    """The file *name* leads to, found the same way, and why *tool* may not read it, or ""."""
    path = _absolute(name, root_dir)
    if is_private_data_path(path):
        return path, private_path_refusal()
    if _within(path, root_dir):
        return path, ""
    if _climbs(name, root_dir):
        return path, _climbs_refusal(name, root_dir)
    return path, outside_workspace_refusal("read_file", [path], tool=tool)[0] or ""


def _change_for(operation: str, kwargs: dict, target: Path, root_dir: str, *, tool: str,
                given_source: object = None) -> _Change | None:
    """The change a write, edit or copy to *target* makes; None when it changes nothing (the tool then says why:
    a missing file, an edit that can't be made, a write it stops). *given_source*: a copy's source as the model
    wrote it."""
    from row_bot.tools.approval_gate import call_binding

    if operation not in {"write_file", "edit_file", "copy_file"}:
        return None
    path = _shown(target, root_dir) if _within(target, root_dir) else str(target)
    there = target.is_file()
    try:
        if operation == "copy_file":
            source = str(kwargs.get("source_path") or "").strip()
            now = target.stat().st_size if there else None
            copied, made_from = _copied(source, root_dir, str(given_source or source))
            return _Change(tool=tool, path=path, kind="replace" if there else "new", copy_of=source,
                           binding=call_binding(tool, [path, source, made_from, file_change_text.mark(target)]),
                           show=lambda: file_change_text.not_text(
                               path, f"It's a copy of {source}: what's in it isn't shown here.", now, copied))
        old = target.read_bytes() if there else None
        if operation == "edit_file":
            if old is None:
                return None
            edits = kwargs.get("edits") or []
            new, _words = text_files.apply_edits(old, edits)
            covers = _edits_mark(old, edits)
            return _Change(tool=tool, path=path, kind="edit", parts=len(edits),
                           binding=call_binding(tool, [path, covers]), approved=covers,
                           show=lambda: file_change_text.saved(path, old, new))
        text = str(kwargs.get("text") or "")
        append = bool(kwargs.get("append")) and old is not None
        data = text_files.encode_like(text, old, suffix=target.suffix, append=append)
        if old is None:
            kind, kept = "new", ""
        elif append:
            kind, kept = "append", ""  # It writes over nothing, so what else the file gets meanwhile doesn't matter.
        elif not kwargs.get("allow_shorter") and text_files.much_shorter(old, text):
            return None
        else:
            kind, kept = "replace", file_change_text.digest(old)
        return _Change(tool=tool, path=path, kind=kind, approved=kept,
                       binding=call_binding(tool, [path, kind, kept, file_change_text.digest(data)]),
                       show=lambda: (file_change_text.added(path, old, data) if append and old is not None
                                     else file_change_text.saved(path, old, data)))
    except (OSError, ValueError):
        # Read or worked out it can't be, but it still asks before the tool tries.
        if operation == "edit_file":
            return None
        source = str(kwargs.get("source_path") or "").strip() if operation == "copy_file" else ""
        kind = "new" if not there else "append" if operation == "write_file" and kwargs.get("append") else "replace"
        return _Change(tool=tool, path=path, kind=kind, copy_of=source)


def _edits_mark(old: bytes, edits: list) -> str:
    """What a yes to these edits covers: each part's old and new text, and the lines it is in as they are now. The
    rest of the file may change meanwhile: another edit of the same reply does that, and nothing is written over."""
    parts = [[edit.old_text, edit.new_text, edit.replace_all] for edit in edits]
    return file_change_text.digest(repr([parts, text_files.edited_lines(old, edits)]).encode("utf-8", "backslashreplace"))


def _decided_on_its_card() -> bool:
    """Whether the change just approved was judged as it was then, by the person or Auto's reviewer: it must still be
    that one when it is written. Hands-off and the person's allowances cover whatever the file holds."""
    from row_bot.tools.approval_gate import decided_by

    return decided_by() in {"person", "reviewer"}


def _copied(source: str, root_dir: str, given: str) -> tuple[int | None, str]:
    """The size of the file a copy takes, found as the copy finds it, and what it holds now; (None, "") when there
    is none. *given*: the source as the model wrote it ("./x" is the workspace's own)."""
    there = _absolute(source, root_dir)
    if there.is_file() and not _is_bare_name(given):
        return there.stat().st_size, file_change_text.mark(there)
    attached = _chat_file(source, exact=there.is_file())
    if attached is not None:
        return len(attached), file_change_text.digest(attached)
    return (there.stat().st_size, file_change_text.mark(there)) if there.is_file() else (None, "")


def _chat_file(source: str, *, exact: bool) -> bytes | None:
    """What the one file of this chat that ``_copy_chat_file`` would copy for *source* holds, or None."""
    from row_bot.application.attachments import AttachmentError, read_attachment
    from row_bot.media_sources import SourceError, find
    from row_bot.tool_outputs import current_thread_id

    conversation = str(current_thread_id() or "")
    if not conversation:
        return None
    try:
        found = [media for media in find(source, conversation, kinds=None, outside=False) if media.ref]
        if len(found) != 1 or (exact and found[0].label.casefold() != source.strip().casefold()):
            return None
        return read_attachment(found[0].ref)[1]
    except (SourceError, AttachmentError, OSError):
        return None


# The operations that leave a file somewhere, and the argument naming where.
_SAVED_TO = {"write_file": "file_path", "edit_file": "file_path", "copy_file": "destination_path",
             "move_file": "destination_path"}
# One model reply can write and edit the same file in parallel: each change reads and saves the file on its own.
_CHANGING = threading.Lock()


class _WriteFileInput(BaseModel):
    file_path: str
    text: str = Field(description="The whole file, or what to append.")
    append: bool = Field(default=False, description="Add to the end.")
    allow_shorter: bool = Field(default=False, description="Only if a long file should lose most of its text.")


class _WriteFileTool(WriteFileTool):
    """LangChain's, but it stops before a write that would cut a long file (#1495) and keeps the file's line endings."""

    args_schema: type[BaseModel] = _WriteFileInput
    description: str = "Save a new text file, or replace a whole one. To change part of a file use workspace_edit_file."

    def _run(self, file_path: str, text: str, append: bool = False, allow_shorter: bool = False,
             run_manager=None, may_replace: bool = True, approved: str = "") -> str:
        """*may_replace*: False when it was approved as a new file; one there by now is left alone. *approved*: what
        the file held when replacing it was approved; one that holds something else by now is left alone too."""
        try:
            target = self.get_relative_path(file_path)
        except FileValidationError:
            return INVALID_PATH_TEMPLATE.format(arg_name="file_path", value=file_path)
        try:
            with _CHANGING:
                target.parent.mkdir(parents=True, exist_ok=True)
                old = target.read_bytes() if target.exists() else None
                if old is not None and not may_replace:
                    return f"Error: {file_path} appeared while saving, so it wasn't replaced. Save it again to replace it."
                if approved and not append and (old is None or file_change_text.digest(old) != approved):
                    return _changed_meanwhile(file_path)
                data = text_files.encode_like(text, old, suffix=target.suffix, append=append)
                if old is None:
                    target.write_bytes(data)
                    return ""
                if append:
                    with target.open("ab") as stream:
                        stream.write(data)
                    return ""
                if not allow_shorter and text_files.much_shorter(old, text):
                    return text_files.shorter_refusal(file_path, old, text, edit_with="workspace_edit_file")
                text_files.replace_file(target, data)
                return text_files.replaced_counts(old, text)
        except (OSError, ValueError) as exc:
            return f"Error: {exc}"


def _changed_meanwhile(path: str) -> str:
    return (f"Error: nothing was written: {path} changed while this was being approved. Read it again, then make the "
            "change again if it's still right.")


class _Edit(BaseModel):
    old_text: str = Field(description="Exact text in the file now, with enough around it to be found once.")
    new_text: str
    replace_all: bool = Field(default=False, description="Change every match.")


class _EditFileInput(BaseModel):
    file_path: str
    edits: list[_Edit]


class _EditFileTool(BaseFileToolMixin, LangChainTool):
    name: str = "edit_file"
    args_schema: type[BaseModel] = _EditFileInput
    description: str = ("Change parts of a text file by replacing exact text; the rest stays as it is. All edits are "
                        "made, or none.")

    def _run(self, file_path: str, edits: list[_Edit], run_manager=None, approved: str = "") -> str:
        """*approved*: what the approval covered (``_edits_mark``); a file whose lines are others by now stays."""
        try:
            target = self.get_relative_path(file_path)
        except FileValidationError:
            return INVALID_PATH_TEMPLATE.format(arg_name="file_path", value=file_path)
        if not target.is_file():
            return (f"Error: file not found: {file_path}. A file attached to this chat is copied into the workspace "
                    "before it's changed.")
        try:
            with _CHANGING:
                old = target.read_bytes()
                data, changed = text_files.apply_edits(old, edits)
                if approved and _edits_mark(old, edits) != approved:
                    return _changed_meanwhile(file_path)
                text_files.replace_file(target, data)
            return changed
        except text_files.EditError as exc:
            return f"Error: nothing was changed in {file_path}. {str(exc)[:1].upper()}{str(exc)[1:]}"
        except (OSError, ValueError) as exc:
            return f"Error: nothing was changed in {file_path}: {exc}"


def _move_taken(source: Path, target: Path, written: str) -> str:
    """The refusal for a move onto something that is there, or "": a move never replaces anything, at any level.
    Into a folder it keeps its name, and a new spelling of its own name ("Notes.txt" to "notes.txt") is a rename."""
    if target.is_dir() and not (source.exists() and target.samefile(source)):
        target, written = target / source.name, f"{written.rstrip('/').rstrip(chr(92))}/{source.name}"
    if not os.path.lexists(target) or (source.exists() and target.exists() and target.samefile(source)):
        return ""
    return (f"Error: {written} is there already, so nothing was moved. Move it under another name; replace what is "
            "there only if the person wants that, by deleting it first.")


class _MoveFileTool(MoveFileTool):
    """LangChain's, but it never replaces a file: when one is at the new place, nothing is moved."""

    def _run(self, source_path: str, destination_path: str, run_manager=None) -> str:
        try:
            source, target = self.get_relative_path(source_path), self.get_relative_path(destination_path)
        except FileValidationError:
            return super()._run(source_path, destination_path)  # It says which of the two is refused.
        with _CHANGING:
            return _move_taken(source, target, destination_path) or super()._run(source_path, destination_path)


def _make_folder_for(relative: str, root_dir: str) -> None:
    """Make the workspace folder a file is saved into before the file tool checks its path (S2): on Windows a
    parallel write creating the same new folder made that check read the path as outside the workspace. Only a
    folder that lies inside the workspace by its name alone; anything else is left to the tool to refuse."""
    import os

    base = os.path.normcase(os.path.normpath(root_dir))
    folder = os.path.normcase(os.path.normpath(os.path.join(root_dir, os.path.dirname(relative))))
    if folder != base and folder.startswith(base.rstrip(os.sep) + os.sep):
        try:
            os.makedirs(os.path.join(root_dir, os.path.dirname(relative)), exist_ok=True)
        except OSError:
            pass  # The tool's own write says what went wrong.


def _where_saved(operation: str, result, kwargs: dict, target: Path, root_dir: str):
    """A write, edit, copy or move result that says where the file now is (A2), so the reply can name it.

    The place is shown as the turn context names folders: ``~/…`` under the home folder, as it is elsewhere.
    A refusal or error is returned unchanged.
    """
    from row_bot.data_paths import display_path

    if not isinstance(result, str) or result.startswith("Error") or is_blocked(result) or not target.is_file():
        return result
    inside = _within(target, root_dir)
    shown = os.path.relpath(target, Path(root_dir).resolve()).replace("\\", "/") if inside else target.name
    detail = ""
    if operation in {"write_file", "edit_file"}:
        lead = f"{'Edited' if operation == 'edit_file' else 'Added to' if kwargs.get('append') else 'Saved'} {shown}"
        detail = f" {result}" if result else ""
    else:
        source = str(kwargs.get("source_path") or "").strip()
        lead = f"{'Copied' if operation == 'copy_file' else 'Moved'} {source} to {shown}"
    if inside:
        return f"{lead} in the workspace ({display_path(target)}).{detail}"
    return f"{lead} outside the workspace: {display_path(target)}.{detail}"


def _is_bare_name(value: str) -> bool:
    """A file's name alone, with no folder: the way a chat names its own files ("./x" is the workspace's x)."""
    return bool(value.strip()) and "/" not in value.replace("\\", "/")


def _copy_chat_file(source: str, destination: str, root_dir: str, *, exact: bool = False,
                    may_replace: bool = False) -> str | None:
    """A copy whose source is a file of this chat (a recording, a made video, an upload), by the name every tool
    finds it by: saved into the workspace (G38: "save it in my workspace" found no file at a guessed path).
    None when the source names no file of this chat; with *exact*, none whose own name it is."""
    from row_bot.application.attachments import AttachmentError, read_attachment
    from row_bot.data_paths import display_path
    from row_bot.media_sources import SourceError, find
    from row_bot.tool_outputs import current_thread_id

    conversation = str(current_thread_id() or "")
    if not conversation:
        return None
    try:
        found = [media for media in find(source, conversation, kinds=None, outside=False) if media.ref]
    except SourceError:
        return None
    if not found or (exact and found[0].label.casefold() != source.strip().casefold()):
        return None
    if len(found) > 1:
        return (f"Error: {source} names {len(found)} files of this chat: "
                f"{', '.join(media.label for media in found)}; copy each one by its own name.")
    target = (Path(root_dir) / destination).resolve()
    if is_private_data_path(target):
        return private_path_refusal()
    if target.exists() and not (may_replace and target.is_file()):
        return (f"Error: {destination} is already in the workspace; save it under another name, or ask the person "
                f"before replacing it.")
    # Said only when the workspace had a file of that name before this copy, never about the copy itself.
    shadowed = f' The workspace\'s own {source} is "./{source}".' if (Path(root_dir) / source).is_file() else ""
    try:
        data = read_attachment(found[0].ref)[1]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    except (AttachmentError, OSError) as exc:
        return f"Error: {source} couldn't be saved to the workspace: {exc}"
    return f"Copied {source} from this chat to {display_path(target)} in the workspace.{shadowed}"


# Verb first, as every other file tool reads (workspace_file_delete is still accepted, tool_names.RENAMED).
_RENAMED = {"file_delete": "workspace_delete_file"}
# A model once called delete on a made-up path to see whether it existed, and stopped at the approval card.
_DESCRIPTIONS = {"file_delete": "Delete a file or folder the person wants gone (asks first); to check a path, use "
                                "workspace_find."}


# A folder's card counts what it holds up to this many; past it, the card says "more than".
_COUNT_CAP = 10_000
_WAY_OUT = "If the person wants the whole folder gone, they can delete it themselves in their file manager."


def _is_link(path: Path) -> bool:
    """A symbolic link or a Windows junction: deleting it removes the link, never what it leads to."""
    return path.is_symlink() or os.path.isjunction(path)


def _folder_items(target: Path) -> int:
    """How many files and folders *target* holds at every depth (links not followed), counted to _COUNT_CAP + 1."""
    count = 0
    for root, folders, files in os.walk(target):
        count += len(folders) + len(files)
        if count > _COUNT_CAP:
            break
        # A junction is a folder to os.walk: what it leads to stays, so it isn't counted.
        folders[:] = [name for name in folders if not _is_link(Path(root) / name)]
    return count


def _items(count: int) -> str:
    return f"more than {_COUNT_CAP:,} items" if count > _COUNT_CAP else (
        "1 item" if count == 1 else f"{count:,} items")


def _delete_target(kwargs: dict, root_dir: str, key: str = "file_path") -> Path | None:
    """The folder a delete (or a move's *key*) names, as given (a link is not followed), or None when it names no folder."""
    value = kwargs.get(key)
    if not isinstance(value, str) or not value.strip():
        return None
    given = Path(value.strip()).expanduser()
    target = given if given.is_absolute() else Path(root_dir) / _normalise_path(value, root_dir)
    try:
        return None if _is_link(target) or not target.is_dir() else target
    except OSError:
        return None


def _folder_name(target: Path, root_dir: str) -> str:
    """A workspace folder as the person knows it: its path inside the workspace."""
    return os.path.relpath(target.resolve(), Path(root_dir).resolve()).replace("\\", "/")


def _delete_refusal(kwargs: dict, root_dir: str) -> str:
    """Why a delete is refused at every level, before anyone is asked, else "": the workspace or a folder above it
    (5.6 Shell-b); a code folder, Row-Bot's data or a folder holding one; a folder with things in it
    outside the workspace, which Row-Bot never deletes whole."""
    whole = _whole_workspace_refusal("file_delete", kwargs, root_dir)
    target = None if whole else _delete_target(kwargs, root_dir)
    if target is None:
        return whole
    given = str(kwargs["file_path"]).strip()
    if kept := _kept_folder_refusal(target, given, "delete"):
        return kept
    if not _within(target, root_dir):
        count = _folder_items(target)
        return (f"{BLOCKED_PREFIX}{given} is a folder with {_items(count)} in it, outside the workspace. Row-Bot "
                f"deletes a whole folder only inside the workspace. Delete the files you mean by name. {_WAY_OUT}"
                ) if count else ""
    return ""


def _kept_folder_refusal(folder: Path, given: str, verb: str) -> str:
    """The refusal when *folder* is a workspace, a code folder, the home folder or Row-Bot's data, or holds one."""
    from row_bot.data_paths import private_data_dirs
    from row_bot.tools.workspace_delete import folder_refusal

    return folder_refusal(folder, given, verb, private_data_dirs())


def _move_refusal(kwargs: dict, root_dir: str) -> str:
    """Why a move is refused at every level, before anyone is asked, else ""."""
    whole = _whole_workspace_refusal("move_file", kwargs, root_dir)
    source = None if whole else _delete_target(kwargs, root_dir, "source_path")
    return whole if source is None else _kept_folder_refusal(source, str(kwargs["source_path"]).strip(), "move")


def _delete_card(kwargs: dict, root_dir: str) -> tuple[str, str] | None:
    """A workspace folder's card says it is a folder and how much it holds: one card deletes all of it."""
    target = _delete_target(kwargs, root_dir)
    if target is None or not _within(target, root_dir):
        return None
    name = _folder_name(target, root_dir)
    count = _folder_items(target)
    return "Delete folder", (f"Delete folder {name} and the {_items(count)} in it?" if count else
                             f"Delete the empty folder {name}?")


def _delete_folder(target: Path, given: str, *, whole: bool) -> str | None:
    """Delete *target* when it is a folder: with everything in it when *whole* (a folder inside the workspace, on
    its one card), else only when empty. None for a file or a link: the file tool deletes it. (The file tool's
    os.remove can't delete a folder and said "Access is denied".)"""
    import shutil

    if _is_link(target) or not target.is_dir():
        return None
    count = _folder_items(target)
    if count and not whole:
        return (f"Error: {given} is a folder with {_items(count)} in it. Delete the files you mean by name. "
                f"{_WAY_OUT}")
    try:
        if count:
            shutil.rmtree(target)
        else:
            target.rmdir()
    except OSError as exc:
        return (f"Error: the folder {given} couldn't be deleted completely: {exc}. Some of what it held may "
                "already be gone; list it to see what is left.")
    return f"Folder deleted successfully: {given}" + (f", with the {_items(count)} in it." if count else ".")


def _wrap_tool_with_path_fix(tool, root_dir: str, *, card_tool: str = ""):
    """Return a copy of *tool* that:
    1. Rejects absolute paths outside the workspace with a redirect hint.
    2. Normalises paths the LLM provides (strips redundant workspace prefix).
    3. Renames the tool to ``workspace_<name>`` so the LLM knows the scope.
    4. Appends workspace-scope notice to the description.
    """
    from langchain_core.tools import StructuredTool

    # Resolve the callable — class-based tools use _run, function tools use func
    original_func = getattr(tool, "func", None) or getattr(tool, "_run", None)
    if original_func is None:
        return tool  # can't wrap tools without a callable

    import inspect
    sig = inspect.signature(original_func)
    # Identify which parameters look like paths
    _path_params = [
        p.name for p in sig.parameters.values()
        if "path" in p.name.lower() or "dir" in p.name.lower()
           or p.name in ("source", "destination")
    ]
    if not _path_params:
        # list_directory uses no named path param — its first arg is dir_path
        if tool.name == "list_directory":
            _path_params = list(sig.parameters.keys())[:1]

    operation = tool.name.removeprefix("workspace_")
    card_name = card_tool or _RENAMED.get(tool.name, f"workspace_{tool.name}")

    def _outside(**kwargs):
        """A path elsewhere on this computer: ask by the level, then run the same tool rooted there."""
        import os

        keys = [key for key in _path_params if isinstance(kwargs.get(key), str)]
        paths = {key: _absolute(kwargs[key], root_dir) for key in keys}
        try:
            # The folder holding every path; a list_directory path is the folder itself.
            folders = [path if operation == "list_directory" else path.parent for path in paths.values()]
            common = Path(os.path.commonpath([str(folder) for folder in folders]))
        except ValueError:
            return "Error: these paths are on different drives; copy them with run_command instead."
        # The decision is recorded on the result by the agent's tool wrapper. A path in the workspace needs no
        # asking, nor a copy's source in a sandbox's workspace or media (SB6): its outputs come out by a copy.
        from row_bot.data_paths import sandbox_files

        asking = [path for key, path in paths.items() if not _within(path, root_dir)
                  and not (operation == "copy_file" and key == "source_path" and sandbox_files(path))]
        saving = paths.get(_SAVED_TO.get(operation, ""))
        change = None
        if saving is not None and (refusal := _git_folder_refusal(saving, kwargs[_SAVED_TO[operation]])):
            return refusal
        if asking:
            # A file there now that this overwrites is said on the same card (#1822).
            replacing = [saving] if (saving is not None and operation in {"write_file", "copy_file"}
                                     and not kwargs.get("append") and saving.is_file()) else []
            change = _change_for(operation, kwargs, saving, root_dir, tool=card_name) if saving is not None else None
            refusal, _line = outside_workspace_refusal(operation, asking, tool=card_tool, replacing=replacing,
                                                       change=change)
            if refusal:
                return refusal
        elif saving is not None and _within(saving, root_dir):
            # Only the source was elsewhere (a sandbox's file): saving it in the workspace asks as any change does.
            change = _change_for(operation, kwargs, saving, root_dir, tool=card_name)
            refusal = change_refusal(change) if change is not None else None
            if refusal:
                return refusal
        if saving is not None and operation != "edit_file" and _within(saving, root_dir):
            # A copy from elsewhere into a new workspace folder ("Sandbox outputs/…") makes the folder, as it does
            # from inside the workspace.
            saving.parent.mkdir(parents=True, exist_ok=True)
        if operation == "file_delete" and "file_path" in paths:
            folder = _delete_folder(paths["file_path"], kwargs["file_path"], whole=False)
            if folder is not None:
                return folder
        if change is not None and _decided_on_its_card():
            if operation != "copy_file":
                kwargs["approved"] = change.approved
                if operation == "write_file" and change.kind == "new":
                    kwargs["may_replace"] = False
            elif (now := _change_for(operation, kwargs, saving, root_dir, tool=card_name)) is None or (
                    now.binding != change.binding):
                return _changed_meanwhile(change.path)
        rooted = type(tool)(root_dir=str(common))
        given = {key: value for key, value in kwargs.items() if key not in {"approved", "may_replace"}}
        for key, path in paths.items():
            kwargs[key] = os.path.relpath(path, common).replace("\\", "/")
        result = rooted._run(**kwargs)
        if operation in _SAVED_TO and _SAVED_TO[operation] in paths:
            return _where_saved(operation, result, given, paths[_SAVED_TO[operation]], root_dir)
        return result

    def _moves_git(kwargs: dict) -> str:
        source = kwargs.get("source_path")
        if operation == "move_file" and isinstance(source, str) and source.strip() and (
                refusal := _taken_from_git(_absolute(source, root_dir), source)):
            return refusal
        to = kwargs.get(_SAVED_TO.get(operation, ""))
        if not isinstance(to, str) or not to.strip():
            return ""
        target = _absolute(to, root_dir)
        return _git_folder_refusal(target, to, root_dir if _within(target, root_dir) else "")

    def _moves_onto(kwargs: dict) -> str:
        source, to = kwargs.get("source_path"), kwargs.get("destination_path")
        if not (isinstance(source, str) and source.strip() and isinstance(to, str) and to.strip()):
            return ""
        here, there = _absolute(source, root_dir), _absolute(to, root_dir)
        if not (_within(here, root_dir) and _within(there, root_dir)) or is_private_data_path(there):
            return ""
        return _move_taken(here, there, to)

    def _wrapped(**kwargs):
        if gone := workspace_gone(root_dir):
            return f"Error: {gone}"
        given_source = kwargs.get("source_path")
        whole = (_delete_refusal(kwargs, root_dir) if operation == "file_delete" else
                 _move_refusal(kwargs, root_dir) if operation == "move_file" else "")
        if whole or (operation == "move_file" and (whole := _moves_git(kwargs))):
            return whole
        # A path outside the workspace asks first (5.3.1 B1); inside it, paths are normalised.
        if any(isinstance(kwargs.get(key), str) and _is_outside_workspace(kwargs[key], root_dir)
               for key in _path_params):
            return _outside(**kwargs)
        for key in _path_params:
            if key in kwargs and isinstance(kwargs[key], str):
                kwargs[key] = _normalise_path(kwargs[key], root_dir)
                if is_private_data_path(Path(root_dir) / kwargs[key]):
                    return private_path_refusal()
        saving = kwargs.get(_SAVED_TO.get(operation, ""))
        change = None
        if isinstance(saving, str):
            target = (Path(root_dir) / saving).resolve()
            if _within(target, root_dir) and (refusal := _git_folder_refusal(target, saving, root_dir)):
                return refusal
            # A path that climbs out is the tool's to refuse; anything else it changes asks by the level first.
            change = _change_for(operation, kwargs, target, root_dir, tool=card_name,
                                 given_source=given_source) if _within(target, root_dir) else None
            refusal = change_refusal(change) if change is not None else None
            if refusal:
                return refusal
        if operation == "write_file" and change is not None and change.kind == "new":
            kwargs["may_replace"] = False  # Approved as new: a file there by the time it saves is left alone.
        elif change is not None and change.approved and _decided_on_its_card():
            kwargs["approved"] = change.approved
        elif operation == "copy_file" and change is not None and change.kind == "replace" and _decided_on_its_card():
            now = _change_for(operation, kwargs, target, root_dir, tool=card_name, given_source=given_source)
            if now is None or now.binding != change.binding:
                return _changed_meanwhile(change.path)
        if isinstance(saving, str) and operation != "edit_file":
            _make_folder_for(saving, root_dir)
        source = kwargs.get("source_path")
        if operation == "copy_file" and isinstance(source, str) and isinstance(saving, str):
            # This chat's file of that name first (S2), so the name an attachment's line gives never copies another
            # file; any other chat file a name finds only when the workspace has none.
            in_workspace = (Path(root_dir) / source).exists()
            if not in_workspace or (isinstance(given_source, str) and _is_bare_name(given_source)):
                copied = _copy_chat_file(source, saving, root_dir, exact=in_workspace,
                                         may_replace=change is not None and change.kind == "replace")
                if copied is not None:
                    return copied
        if operation == "file_delete" and isinstance(kwargs.get("file_path"), str):
            target = Path(root_dir) / kwargs["file_path"]
            folder = _delete_folder(target, kwargs["file_path"], whole=_within(target, root_dir))
            if folder is not None:
                return folder
        result = original_func(**kwargs)
        target = kwargs.get(_SAVED_TO.get(operation, ""))
        if isinstance(target, str):
            return _where_saved(operation, result, kwargs, (Path(root_dir) / target).resolve(), root_dir)
        return result

    def gone_first() -> str:
        gone = workspace_gone(root_dir)
        return f"Error: {gone}" if gone else ""

    if operation == "file_delete":
        # Read by the approval gate before it asks: what can't be deleted gets no card (5.6 Shell-b), and a
        # workspace folder's card names it a folder and counts what goes with it.
        _wrapped.row_bot_refuses_first = lambda kwargs: gone_first() or _delete_refusal(kwargs, root_dir)
        _wrapped.row_bot_card = lambda kwargs: _delete_card(kwargs, root_dir)
    elif operation in _WHOLE_WORKSPACE_REFUSALS:
        # Read by the approval gate before it asks: moving the whole workspace gets no card (5.6 Shell-b).
        # Nor does one onto a file in the workspace; elsewhere the tool says so only once it may look there.
        _wrapped.row_bot_refuses_first = lambda kwargs: (gone_first() or _move_refusal(kwargs, root_dir) or _moves_git(kwargs)
                                                         or _moves_onto(kwargs))

    # Rename to workspace_*; the scope note goes once, on the tool that saves a new file.
    new_name = _RENAMED.get(tool.name, f"workspace_{tool.name}")
    new_desc = _DESCRIPTIONS.get(tool.name, tool.description)
    if tool.name == "write_file":
        new_desc = f"{new_desc} {_SCOPE_NOTE}"

    # Preserve the original input schema so StructuredTool passes kwargs
    # correctly.  Class-based LangChain tools expose their schema via
    # get_input_schema(); without this, **kwargs eats everything.
    original_schema = None
    if hasattr(tool, "get_input_schema"):
        original_schema = tool.get_input_schema()

    return StructuredTool.from_function(
        func=_wrapped,
        name=new_name,
        description=new_desc,
        args_schema=original_schema,
    )


def _make_pdf_aware_read_tool(root_dir: str):
    """Create a ``read_file`` StructuredTool that can read both text and PDF
    files.  Paths are resolved relative to *root_dir* and validated to stay
    within the sandbox.  Text is read a page of lines at a time, with fixed
    budgets (not scaled to the model's context), so every part of a long file
    can be reached with ``offset``."""
    import tempfile
    from contextlib import ExitStack
    from pathlib import Path
    from langchain_core.tools import StructuredTool
    from pydantic import BaseModel as _BM, Field as _F

    from row_bot.tool_outputs import PAGE_CHARS, PAGE_LINES, page_lines

    class _ReadFileInput(_BM):
        file_path: str = _F(description="Relative to the workspace, or a full path. Excel: add '::Sheet'.")
        offset: int = _F(
            default=0,
            description="First line, or row of a table (1-based); 0: the top, with a table's summary.",
        )
        limit: int = _F(default=PAGE_LINES, description="Most lines or rows.")

    def _page(text: str, offset: int, limit: int) -> str:
        page, footer = page_lines(
            text, offset=max(1, offset), limit=limit, max_chars=PAGE_CHARS, tool_name="workspace_read_file"
        )
        return f"{page}\n{footer}" if footer else page

    def _chat_copy(name: str, stack: ExitStack, *, exact: bool) -> Path | None:
        """This chat's own file of that name, the newest (S2: an attachment is kept in its chat only), copied to a
        scratch folder for this read so it reads like any file. None when the chat has none; with *exact*, none
        whose own name it is."""
        from row_bot.application.attachments import AttachmentError, read_attachment
        from row_bot.media_sources import SourceError, find
        from row_bot.tool_outputs import current_thread_id

        conversation = str(current_thread_id() or "")
        if not conversation:
            return None
        try:
            found = [media for media in find(name, conversation, kinds=None, outside=False) if media.ref]
            if exact:
                found = [media for media in found if media.label.casefold() == name.strip().casefold()]
            data = read_attachment(found[0].ref)[1] if found else None
        except (SourceError, AttachmentError):
            return None
        if data is None:
            return None
        folder = Path(stack.enter_context(
            tempfile.TemporaryDirectory(prefix="row-bot-chat-file-", ignore_cleanup_errors=True)))
        copy = folder / Path(found[0].label).name
        copy.write_bytes(data)
        return copy

    def read_file(file_path: str, offset: int = 0, limit: int = PAGE_LINES) -> str:
        """Read the contents of a file. For PDF files, extracts all text
        from every page. For CSV/Excel/JSON tables, returns schema, stats
        and the first rows, then rows from offset. The file_path is relative to the workspace root.
        For Excel files, append '::SheetName' to read a specific sheet
        (e.g. 'data.xlsx::Sheet2')."""
        notes: list[str] = []
        with ExitStack() as stack:
            text = _read(file_path, offset, limit, stack, notes)
        return "\n".join([*notes, text])

    def _read(file_path: str, offset: int, limit: int, stack: ExitStack, notes: list[str]) -> str:
        # Parse optional sheet specifier for Excel files
        sheet_name = ""
        if "::" in file_path:
            file_path, sheet_name = file_path.rsplit("::", 1)
        bare = _is_bare_name(file_path)

        if _is_outside_workspace(file_path, root_dir):
            # A file elsewhere on this computer: read after asking by the level (5.3.1 B1).
            resolved = Path(file_path.strip()).expanduser().resolve()
            refusal, _line = outside_workspace_refusal("read_file", [resolved])
            if refusal:
                return refusal
        else:
            file_path = _normalise_path(file_path, root_dir)
            resolved = (Path(root_dir) / file_path).resolve()
            # Sandbox check — a relative path must stay within root
            if not _within(resolved, root_dir):
                return (
                    f"Error: path '{file_path}' climbs out of the workspace folder ({root_dir}); "
                    f"give the file's full path instead."
                )
            if is_private_data_path(resolved):
                return private_path_refusal()

        if bare:
            # A name this chat has a file by is that file (S2), so the line an attachment gives never leads to
            # another one; the workspace's own file of that name is "./name". Any other chat file a name finds,
            # then an older chat's copy in "Received Files", only when the workspace has none.
            chat_copy = _chat_copy(file_path, stack, exact=resolved.exists())
            received = Path(root_dir) / "Received Files" / file_path
            if chat_copy is not None:
                if resolved.is_file():
                    notes.append(f'This is the file attached to this chat; the workspace\'s own {file_path} is "./{file_path}".')
                resolved = chat_copy
            elif not resolved.exists() and received.resolve().exists():
                resolved = received.resolve()
                file_path = f"Received Files/{file_path}"

        if not resolved.exists():
            gone = workspace_gone(root_dir)  # A file of this chat's own is still read.
            return f"Error: {gone}" if gone else f"Error: file not found: {file_path}"

        # ── Image files — what they are, never their bytes as text ────
        from row_bot.file_context import IMAGE_EXTENSIONS
        if resolved.suffix.lower() in IMAGE_EXTENSIONS:
            try:
                size_kb = resolved.stat().st_size / 1024
                if size_kb >= 1024:
                    size_str = f"{size_kb / 1024:.1f} MB"
                else:
                    size_str = f"{size_kb:.0f} KB"
                from row_bot.agent import tool_offered
                from row_bot.tools.vision_tool import pictures_unseen

                look = pictures_unseen() or (
                    f"To look at it, use analyze_image with source='file' and file_path='{file_path}'")
                show = next((f"; to show it to the person, use {name}" for name, parent in (
                    ("present", "presentation"), ("send_file", "file_delivery")) if tool_offered(name, parent=parent)), "")
                return f"Image: {file_path} ({size_str}). {look}{show}."
            except Exception as exc:
                return f"Error reading image '{file_path}': {exc}"

        # ── Videos, by their content — what they are, never their bytes as text ────
        from row_bot.media_sources import is_video
        try:
            with resolved.open("rb") as handle:
                video = is_video(handle.read(64))
        except OSError:
            video = False  # Said below, as for any file that can't be read.
        if video:
            from row_bot.agent import tool_offered

            watch = (f"watch_video shows it: video='{file_path}'" if tool_offered("watch_video", parent="vision") else
                     "It can't be watched here, so nothing is known of what it shows or whether it plays well")
            return f"Video: {file_path} ({max(1, round(resolved.stat().st_size / 1024)):,} KB), not text. {watch}."

        # ── Structured data files (CSV, Excel, JSON) ────────────────────
        from row_bot.data_reader import NotATable, can_read_data_files, is_data_file, read_table
        if is_data_file(resolved.name) and can_read_data_files():
            try:
                return read_table(resolved, sheet=sheet_name, offset=offset, limit=limit, max_chars=PAGE_CHARS,
                                  read_on="Continue with offset={offset}.")
            except NotATable as why:  # a settings file, say: read as text below
                notes.extend([str(why)] if str(why) else [])

        if resolved.suffix.lower() == ".pdf":
            try:
                from pypdf import PdfReader
                reader = PdfReader(str(resolved))
                pages = []
                for i, page in enumerate(reader.pages, 1):
                    text = page.extract_text() or ""
                    if text.strip():
                        pages.append(f"--- Page {i} ---\n{text}")
                if not pages:
                    return f"PDF file '{file_path}' contains no extractable text."
                return _page("\n\n".join(pages), offset, limit)
            except Exception as exc:
                return f"Error reading PDF '{file_path}': {exc}"
        elif resolved.suffix.lower() in {".docx", ".epub", ".doc"}:
            # A paragraph a line, or headed sections: the text an attachment's offset counts in (H1).
            from row_bot.document_text import DocumentTextError, document_text
            try:
                with resolved.open("rb") as handle:
                    text = document_text(handle, resolved.suffix)
            except DocumentTextError as exc:
                return f"Can't read '{file_path}': {exc}"
            if not text.strip():
                return f"'{file_path}' contains no text."
            return _page(text, offset, limit)
        else:
            try:
                text = text_files.plain_newlines(text_files.decode(resolved.read_bytes(), "replace")[0])
                return _page(text, offset, limit)
            except Exception as exc:
                return f"Error reading '{file_path}': {exc}"

    return StructuredTool.from_function(
        func=read_file,
        name="workspace_read_file",
        description=(
            "Read a file in pages: text, PDF, Word, EPUB, CSV, Excel or JSON (an image: its size only). "
            "A long file ends with the offset to read on from."
        ),
        args_schema=_ReadFileInput,
    )


def _make_find_tool(root_dir: str, operations: list[str]):
    """``workspace_find``: with no pattern it lists a folder, with one it finds files beneath it (B1).

    Each half is the LangChain tool it was before, wrapped the same way, so a path outside the
    workspace asks first and Row-Bot's data folder is refused. The person's Allowed operations still
    say whether listing, searching or both may run.
    """
    from langchain_community.tools.file_management import FileSearchTool, ListDirectoryTool
    from langchain_core.tools import StructuredTool
    from pydantic import BaseModel as _BM, Field as _F

    listing = (_wrap_tool_with_path_fix(ListDirectoryTool(root_dir=root_dir), root_dir, card_tool="workspace_find")
               if "list_directory" in operations else None)
    searching = (_wrap_tool_with_path_fix(FileSearchTool(root_dir=root_dir), root_dir, card_tool="workspace_find")
                 if "file_search" in operations else None)

    class _FindInput(_BM):
        path: str = _F(default=".", description="A folder; relative to the workspace, or a full path.")
        pattern: str = _F(default="", description="e.g. '*.pdf': find files beneath path. Empty lists path.")

    def find(path: str = ".", pattern: str = "") -> str:
        if str(pattern or "").strip():
            if searching is None:
                return "Error: searching files is switched off in this workspace's Allowed operations."
            return searching.func(dir_path=path, pattern=pattern)
        if listing is None:
            return "Error: listing folders is switched off in this workspace's Allowed operations."
        return listing.func(dir_path=path)

    return StructuredTool.from_function(
        func=find,
        name="workspace_find",
        description="List a folder, or find files beneath it by a name pattern.",
        args_schema=_FindInput,
    )


# ── Export to PDF ────────────────────────────────────────────────────────────

def _make_export_to_pdf_tool(root_dir: str):
    """Return a tool that exports text/markdown content to a PDF file."""
    from langchain_core.tools import StructuredTool
    from pydantic import BaseModel as _BM, Field as _F

    class _ExportPdfInput(_BM):
        content: str = _F(
            description=(
                "The text or markdown content to render as a PDF. "
                "Plain text and basic markdown are supported."
            ),
        )
        filename: str = _F(
            description=(
                "Output filename (e.g. 'report.pdf'). Saved in the workspace folder. "
                "The .pdf extension is added automatically if missing."
            ),
        )

    def export_to_pdf(content: str, filename: str) -> str:
        """Render markdown/text content as a PDF in the workspace."""
        if gone := workspace_gone(root_dir):
            return f"Error: {gone}"
        fname = filename.strip()
        if not fname.lower().endswith(".pdf"):
            fname += ".pdf"
        out_path, refusal = ask_to_save(fname, root_dir, tool="export_to_pdf", what="a new PDF")
        if refusal:
            return refusal
        out_path.parent.mkdir(parents=True, exist_ok=True)
        from row_bot.chat_links import as_words

        return _render_pdf(as_words(content), out_path)

    return StructuredTool.from_function(
        func=export_to_pdf,
        name="export_to_pdf",
        description=(
            "Export text or markdown content to a PDF file in the workspace. "
            "Returns the absolute file path — useful for sending the "
            "PDF via Telegram or email. "
            "(WORKSPACE ONLY — saves to the configured workspace folder.)"
        ),
        args_schema=_ExportPdfInput,
    )


def _render_pdf(content: str, out_path: Path) -> str:
    """Write *content* as a PDF at *out_path*, once its approval is settled."""
    import concurrent.futures
    import re as _re

    # Try Playwright (headless Chromium) for full Unicode/styling
    try:
        from playwright.sync_api import sync_playwright
        import markdown2

        html_body = markdown2.markdown(
            content,
            extras=["fenced-code-blocks", "tables", "code-friendly"],
        )
        css = (
            "@page { size: A4; margin: 20mm 18mm; }"
            "body { font-family: -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;"
            "  font-size: 11pt; line-height: 1.5; color: #222; margin: 0; padding: 0; }"
            "pre { background: #f5f5f5; border: 1px solid #ddd; border-radius: 4px;"
            "  padding: 8px 10px; font-size: 9pt; white-space: pre-wrap; word-break: break-all;"
            "  font-family: Consolas, 'Courier New', monospace; }"
            "code { background: #f0f0f0; padding: 1px 4px; border-radius: 3px;"
            "  font-size: 9.5pt; font-family: Consolas, 'Courier New', monospace; }"
            "pre code { background: none; padding: 0; }"
            "table { border-collapse: collapse; margin: 8px 0; font-size: 10pt; }"
            "th, td { border: 1px solid #ccc; padding: 4px 8px; text-align: left; }"
            "th { background: #f0f0f0; font-weight: 600; }"
            "blockquote { border-left: 3px solid #ccc; margin: 8px 0; padding: 4px 12px; color: #555; }"
            "img { max-width: 100%; height: auto; }"
        )
        html = (
            f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
            f"<style>{css}</style></head><body>{html_body}</body></html>"
        )

        def _render_in_worker() -> None:
            pw = sync_playwright().start()
            try:
                browser = pw.chromium.launch(headless=True)
                page = browser.new_page()
                page.set_content(html, wait_until="networkidle")
                page.pdf(
                    path=str(out_path),
                    format="A4",
                    margin={
                        "top": "20mm",
                        "right": "18mm",
                        "bottom": "20mm",
                        "left": "18mm",
                    },
                    print_background=True,
                )
                page.close()
                browser.close()
            finally:
                pw.stop()

        # Playwright sync API must run outside the app's asyncio loop.
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(_render_in_worker).result()
        return f"PDF saved to: {out_path}"

    except Exception:
        pass  # fall through to fpdf2

    # Fallback: fpdf2 (basic text, no Unicode emoji support)
    try:
        from fpdf import FPDF
    except ImportError:
        return "Error: fpdf2 is not installed. Run: pip install fpdf2"

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.add_page()

    def _safe(text: str) -> str:
        return text.encode("latin-1", errors="replace").decode("latin-1")

    # Strip markdown syntax for plain-text fallback
    text = content
    text = _re.sub(r'\*\*(.*?)\*\*', r'\1', text)
    text = _re.sub(r'```[\s\S]*?```', '[code block]', text)
    text = _re.sub(r'#{1,6}\s+', '', text)

    pdf.set_font("Helvetica", "", 10)
    pdf.multi_cell(0, 5, _safe(text))

    pdf.output(str(out_path))
    return f"PDF saved to: {out_path}"


registry.register(FileSystemTool())
