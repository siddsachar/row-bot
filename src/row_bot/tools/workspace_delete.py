"""Nothing Row-Bot runs deletes, empties or moves away the workspace, a code folder or a folder that holds one (5.6
Shell-b).

The owner's decision: blocked at every approval level, Hands-off included, before any approval card. Every way a
command runs asks here: :func:`delete_check` before its card, and :func:`refuse_delete` once more where its arguments
are made (``shell_tool.shell_argv``, ``runtime.local_argv``), so a new way to run one can't leave it out. The file
tools ask :func:`folder_refusal`.

The guard reads which folders a delete command takes, as the shell would: quotes, escapes, ``~``, variables, relative
paths from the folder it runs in and where a ``cd`` before it leads, wildcards, links and junctions, and a command run
by another shell (``bash -c``, ``cmd /c``, ``powershell -Command``). A pattern that takes every name in such a folder
(``rm -rf ~/*``) empties it, and so does a listing of all of it given to a delete, a mirror of an empty folder, or
moving everything out of it. ``git clean -fdx`` does the same to what git doesn't keep: ordinary work in a code
folder's own chat (*own_folder*), refused everywhere else. A script's own code isn't read, only code written on the
line.

Protected: the workspace the file tools use, the default one, every Developer code folder, the home folder, and each
folder that holds one of them up to the drive's root. A file or folder inside the workspace is deleted as before,
behind the usual approval. A target that can't be read (a command substitution, an unknown variable) is left to that
approval too: the delete always asks there except under Hands-off.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import posixpath
import re
import sys
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path

from row_bot.refusals import BLOCKED_PREFIX
from row_bot.tools.command_paths import (_AS_WRITTEN, CommandPaths, Reach, command_words, unusual_path,
                                         usual_path)
from row_bot.tools.command_text import (AND, ENTERS, LEAVES, OR, PS_COMMON_VALUES, PS_NAMES, PS_TARGETS, RUNS,
                                        TEMP_FOLDER_NAME, TEMP_NAME, UNREAD, cmd_as_powershell, ps_arguments,
                                        read_text)

logger = logging.getLogger(__name__)

_IS_WINDOWS = os.name == "nt"

# Programs that delete what they are given: sh's, cmd's and PowerShell's (with its aliases), and common helpers.
_DELETERS = frozenset({
    "rm", "rmdir", "rd", "del", "erase", "unlink", "remove-item", "ri", "rimraf", "trash", "trash-put", "shred",
    "srm", "del-cli",
})
# Programs that read a pattern themselves, quoted or not; "shx" does it for the command after it.
_OWN_PATTERNS = frozenset({"rimraf", "del-cli", "trash"})
_ALIASES = frozenset({"alias", "set-alias", "new-alias", "sal", "nal"})
# cmd's own options ("/s", "/q", "/a:h"), for its delete commands only: "rm /s" names a folder.
_CMD_DELETERS = frozenset({"rd", "rmdir", "del", "erase"})
_CMD_OPTION = re.compile(r"/[a-z](:\S*)?", re.IGNORECASE)
# PowerShell's Remove-Item options that take a value: a target, or something else.
_PS_TARGET_OPTIONS = PS_TARGETS
_PS_VALUE_OPTIONS = PS_COMMON_VALUES | PS_NAMES | {"-exclude"}
# Words that run the rest of the line as a command of its own.
_WRAPPERS = frozenset({"sudo", "doas", "env", "command", "builtin", "exec", "nohup", "nice", "time", "stdbuf",
                       "timeout", "xargs", "npx", "bunx", "pnpx", "shx", "busybox", "setsid", "ionice", "caffeinate",
                       "call"})
# The same, in two words: "uv run", "npm exec".
_RUNNERS = {
    "uv": {"run"}, "poetry": {"run"}, "pipenv": {"run"}, "conda": {"run"}, "hatch": {"run"}, "npm": {"exec", "x"},
    "pnpm": {"exec", "dlx"}, "yarn": {"exec", "dlx", "run"}, "bun": {"x"}, "gio": set(),
}
_WRAPPER_VALUES = {
    "npx": {"-p", "--package"},
    "npm": {"-p", "--package"},
    "uv": {"--with", "--python", "-p", "--extra", "--group", "--directory", "--project"},
    "conda": {"-n", "--name", "-p", "--prefix"},
    "ionice": {"-c", "-n"},
    "sudo": {"-u", "-g", "-h", "-p", "-c", "-r", "-t", "-d"},
    "doas": {"-u", "-c"},
    "env": {"-u", "-c", "-s", "--unset", "--chdir"},
    "nice": {"-n"},
    "xargs": {"-i", "-n", "-d", "-l", "-p", "-s", "-e", "-a"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
}
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish"})
_POWERSHELLS = frozenset({"powershell", "pwsh"})
# powershell.exe's options that take a value; what follows them and its switches is a command.
_POWERSHELL_VALUES = frozenset({
    "-executionpolicy", "-ep", "-ex", "-version", "-v", "-windowstyle", "-w", "-inputformat", "-outputformat",
    "-configurationname", "-psconsolefile", "-workingdirectory", "-wd", "-settingsfile", "-custompipename",
})
_PRINTERS = frozenset({"echo", "printf", "write-output"})
_FOLDER_CHANGES = frozenset({"cd", "chdir", "pushd", "set-location", "sl", "push-location"})
# Programs that move or rename what they are given.
_RENAMERS = frozenset({"ren", "rename", "rename-item", "rni"})
_MOVERS = _RENAMERS | {"mv", "move", "move-item", "mi"}
_PS_DESTINATION_OPTIONS = frozenset({"-destination", "-newname"})
_CONTAINERS = frozenset({"docker", "podman", "nerdctl"})
# What makes the folder a "cd" after it goes to.
_MAKERS = frozenset({"mkdir", "md", "new-item", "ni", "git"})
# Names that, kept in a variable, may have their options with them: RM="rm -rf".
_NAMED = _DELETERS | _MOVERS | _WRAPPERS | _RUNNERS.keys() | {"git", "find", "cmd"}
# The options of a delete of a whole folder, and of little else: rm's come first.
_RM_ALL = re.compile(r"-(?=[a-zA-Z]*[rR])(?=[a-zA-Z]*f)[rRfvidI]+$")
_PS_ALL = re.compile(r"-rec\w*$", re.IGNORECASE)
# Words before a command that belong to the shell's own grammar.
_KEYWORDS = frozenset({"then", "do", "else", "if", "elif", "while", "until", "!", "not", "{", "}"})
_LISTINGS = frozenset({"get-childitem", "gci", "dir", "ls", "get-item", "gi", "find"})
# Programs given code on the line, and the calls in it that take a folder: Python's, Node's, Ruby's and .NET's.
_CODE_RUNNERS = re.compile(r"(python[\d.]*|py|node|deno|bun|ruby|perl|php)$")
_CODE_DELETES = re.compile(
    r"(?:\brmtree|\brmSync|\brmdirSync|\bfs(?:\.promises)?\.rm|\)\.rm|(?<![\w.])rm(?=\()|\brm_rf|\brm_r|\bremove_dir|"
    r"\bremoveSync|\bemptyDir(?:Sync)?|\bsend2trash|\bshutil\.move|\bos\.rename|\bos\.replace|\brenameSync)\s*"
    r"\((?:\s*(?:pathlib\.)?Path\()?\s*r?(?:[\\`]*['\"]([^'\"]*?)[\\`]*['\"])?", re.IGNORECASE)
_CODE_MOVES = re.compile(r"move(?!Sync|_dir)|rename|replace", re.IGNORECASE)
_PATH_RENAMES = re.compile(r"\bPath\(\s*r?['\"]([^'\"]*)['\"]\s*\)\.(?:rename|replace)\(")
# Commands that code runs: os.system('…'), subprocess.run(['rm', …]), execSync("…").
_CODE_COMMANDS = re.compile(
    r"(?:\bos\.system|\bos\.popen|\bsubprocess\.\w+|\bexec(?:File)?(?:Sync)?|\bspawn(?:Sync)?)\(\s*"
    r"(?:[rf]?(['\"])(.+?)\1|\[\s*((?:['\"][^'\"]*['\"][\s,]*)+)\])")
# Code that deletes each file of a listing, and code that goes to another folder first.
_CODE_LISTS = re.compile(r"\b(?:listdir|glob|scandir|iterdir|walk|readdir)")
_CODE_UNLINKS = re.compile(r"\b(?:os\.(?:remove|unlink)|unlink(?:Sync)?)\(")
_CODE_GOES = re.compile(r"\b(?:os|process)\.chdir\(")
_DOTNET_DELETE = re.compile(
    r"(?:directory\]::(?:delete|move)|(?:delete|move)(?:directory|folder))\s*\(\s*(?:'([^']*)'|\"([^\"]*)\")?",
    re.IGNORECASE)
_PS_ITEM_DELETE = re.compile(
    r"(?:\(\s*(?:get-item|gi)\s+(?:-\w+\s+)*(?:'([^']*)'|\"([^\"]*)\"|([^\s)'\"]+))\s*(?:-\w+\s*)*\)|\$[\w.]+)"
    r"\.delete\(\s*\$true\s*\)", re.IGNORECASE)
# docker run's options that take their value as the next word.
_CONTAINER_VALUES = frozenset({
    "-v", "--volume", "--mount", "-w", "--workdir", "-e", "--env", "--env-file", "--name", "-p", "--publish",
    "--network", "--net", "--entrypoint", "-u", "--user", "--platform", "-h", "--hostname", "-l", "--label", "-m",
    "--memory", "--cpus", "--add-host", "--gpus", "--shm-size", "--pull", "--cap-add", "--cap-drop", "--security-opt",
    "--tmpfs", "--restart", "--ulimit", "--device", "--dns", "--volumes-from",
})
# find's tests: with any of them find deletes only what matches, not the folder it starts from.
_FIND_NAMES = frozenset({"-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-regex", "-iregex"})
# (Not -type: every file of a folder is all it holds.)
_FIND_TESTS = _FIND_NAMES | frozenset({
    "-newer",
    "-mtime", "-mmin", "-atime", "-amin", "-ctime", "-cmin", "-size", "-user", "-group", "-perm", "-empty",
    "-links", "-inum", "-samefile", "-lname", "-ilname", "-uid", "-gid", "-nouser", "-nogroup",
})
_MAX_DEPTH = 4

_SH_VARIABLE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")
# sh's "${NAME:-other}": the variable, or what stands for it.
_SH_DEFAULT = re.compile(r"\$\{([A-Za-z_]\w*):?([-=?])([^{}]*)\}")
_QUOTED_BRACES = re.compile("\\$\ue004([^\ue004\ue005]*)\ue005")
# Where a part of a path that can't be read is.
_HOLE = "\ue010"
_PS_VARIABLE = re.compile(r"\$(?:env:([A-Za-z_][A-Za-z0-9_()]*)|(pwd|home|pshome)\b(?:\.(?:provider)?path\b)?)",
                          re.IGNORECASE)
_PS_OWN_VARIABLE = re.compile(r"\$([A-Za-z_]\w*)(?:\.(?:path|fullname|providerpath|pspath)\b)?(?![\w:.\[])",
                              re.IGNORECASE)
# What a pipe or a loop gives a command: each thing listed before it.
_EACH = re.compile(r"\$(?:_|psitem)(?:\.(?:fullname|pspath|name))?$", re.IGNORECASE)
# PowerShell's "$_.Delete()", as command_text leaves it.
_EACH_DELETED = re.compile(r"(?:^|[=\]])(\$\w+)\.delete(?=\$__row_bot_)", re.IGNORECASE)
_CMD_VARIABLE = re.compile(r"%([A-Za-z_][A-Za-z0-9_()]*)%")
_UNREAD = re.compile(r"\$\([^)]*\)?|`|\$\{[^}]*\}?|\$[A-Za-z_(][\w:.]*|\$[\d@*]|%[A-Za-z_]\w*%?")


def _text(path: str) -> str:
    """A path to compare: ``/`` separators, no ``/`` at its end (a root is ``c:`` or ``""``), and lower case except on
    Linux, where "row-bot" is another folder than "Row-Bot"."""
    text = re.sub(r"/+", "/", str(path).replace("\\", "/")).rstrip("/")
    return text if sys.platform.startswith("linux") else text.lower()


def _real(path: Path) -> Path | None:
    try:
        return Path(os.path.realpath(usual_path(str(path.expanduser()))))
    except (OSError, ValueError):
        return None


def _drive_roots() -> list[Path]:
    """Every drive's root on Windows (``C:\\``, ``D:\\``…), so a drive that holds neither the workspace nor the home
    folder is protected too; ``[]`` elsewhere, where ``/`` holds them both."""
    listdrives = getattr(os, "listdrives", None)
    if listdrives is None:
        return []
    try:
        return [Path(drive) for drive in listdrives()]
    except OSError:
        logger.debug("Could not list the drives", exc_info=True)
        return []


def _outside_a_sandbox() -> list[tuple[Path, str]]:
    """In a sandbox (5.3.1 B4), which runs on this computer too: the workspace and code folders of the Row-Bot it was
    started from, read from that one's settings. ``[]`` outside one."""
    from row_bot.brand import DEFAULT_WORKSPACE_DIR_NAME

    parent = str(os.environ.get("ROW_BOT_SANDBOX_OF") or "").strip()
    if not parent:
        return []
    found = [Path.home() / "Documents" / DEFAULT_WORKSPACE_DIR_NAME]

    def saved(*parts: str) -> dict:
        try:
            read = json.loads(Path(parent, *parts).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.debug("No %s to read outside the sandbox", parts[-1])
            return {}
        return read if isinstance(read, dict) else {}

    tools = saved("tools_config.json").get("tool_configs")
    files = tools.get("filesystem") if isinstance(tools, dict) else None
    code = saved("developer", "workspaces.json").get("workspaces")
    for folder in [files, *(code if isinstance(code, list) else [])]:
        path = (folder.get("workspace_root") or folder.get("path")) if isinstance(folder, dict) else None
        if isinstance(path, str) and path.strip():
            found.append(Path(path))
    return [(path, "one of the person's own folders outside this sandbox") for path in found]


def protected_folders() -> dict[str, str]:
    """Each folder no command may delete, compared by :func:`_text`, and what it is called in a refusal."""
    from row_bot.data_paths import own_workspaces, workspace_folder

    workspaces: list[Path] = [*own_workspaces()]
    code: list[tuple[Path, str]] = []
    try:
        workspaces.append(workspace_folder(create=False))
    except Exception:
        logger.debug("No workspace folder to protect", exc_info=True)
    try:
        from row_bot.developer.storage import list_workspaces

        code = [(Path(workspace.path), f"the code folder {workspace.name}" if workspace.name else "a code folder")
                for workspace in list_workspaces(include_hidden=True) if workspace.path]
    except Exception:
        logger.debug("No Developer code folders to protect", exc_info=True)
    named: dict[str, str] = {}
    home = _real(Path.home())
    for folder, name in [*((workspace, "the workspace") for workspace in workspaces), *code, *_outside_a_sandbox(),
                         *([(home, "the home folder")] if home else [])]:
        real = _real(folder)
        if real is None:
            continue
        named.setdefault(_text(str(real)), name)
        for above in real.parents:
            above_name = "the root of a drive" if above.parent == above else (
                "the home folder" if home is not None and above == home else f"a folder that holds {name}")
            named.setdefault(_text(str(above)), above_name)
    for root in _drive_roots():
        named.setdefault(_text(str(root)), "the root of a drive")
    return named


class _Listed:
    """What a listing earlier in a pipeline gives the command after it."""

    def __init__(self, folders: list[str], pattern: str, *, sifted: bool = False, files: bool = False) -> None:
        # *pattern*: the names it takes ("a|b"), "" for all, "=" for the folders themselves. *sifted*: only some of
        # them, which can't be said. *files*: no folder among them.
        self.folders, self.pattern, self.sifted, self.files = folders, pattern, sifted, files


class _Deletes(CommandPaths):
    """Where the targets of a command that deletes or moves lead, by :class:`CommandPaths`'s reading of paths."""

    backslashes = _IS_WINDOWS  # Whether a path may be written with them.

    def __init__(self, protected: dict[str, str], *, powershell: bool, own: str | None = None) -> None:
        super().__init__(sorted(key.lower() for key in protected), self._protected, powershell=powershell)
        self.protected = protected
        # The code folder whose own chat runs the command (by _text): "git clean -fdx" is ordinary work there.
        self.own = own
        # The protected folder a path reached, or None: "" is a key too (the root, "/", off Windows).
        self.hit: str | None = None
        self.moving = False
        # A recursive delete whose target can't be read: refused on Hands-off, said on the card elsewhere.
        self.unread = False
        # What the refusal says the command does.
        self.verb = "delete"
        # The command's own variables, and the folders it makes itself.
        self.temp = tempfile.gettempdir().replace("\\", "/")
        self.variables: dict[str, str] = {TEMP_NAME: f"{self.temp}/made", TEMP_FOLDER_NAME: self.temp}
        self.lists: dict[str, list[str]] = {}  # PowerShell's $names = 'dist', 'build'
        self.aliases: dict[str, list[str]] = {}
        self.made: set[str] = set()
        # What a loop or a pipe into one goes through, and the name it gives each.
        self.each_listed: _Listed | None = None
        self.each = "$_"
        # Where a "cd" to a folder that isn't there would have led, and whether a command ran before it.
        self.missing: list[str] | None = None
        self.ran = False

    def _protected(self, path: str) -> bool:
        key = _text(path)
        if key in self.protected and not self.moving:  # A "cd" into one deletes nothing: only where it leads counts.
            self.hit = key
            return True
        return False

    def _follow(self, path: str, places: list[str]) -> tuple[Reach, list[str]]:
        # Git Bash's, Cygwin's and WSL's names of a drive.
        drive = None if self.powershell or not _IS_WINDOWS else re.match(r"/(?:mnt/|cygdrive/)?([A-Za-z])(?=/|$)", path)
        return super()._follow(f"{drive[1]}:{path[drive.end():] or '/'}" if drive else path, places)

    def deleted(self, command: str, cwd: str | os.PathLike[str] | None) -> str:
        """The protected folder *command* deletes (or empties, ``"*"`` before it) or moves away, or ``""``. Without
        *cwd* a relative path can't be read."""
        places = [_LOST]
        if cwd is not None:
            start = os.path.abspath(usual_path(os.path.expanduser(str(cwd))))
            places = list(dict.fromkeys(self._place(Path(path)) for path in (start, os.path.realpath(start))))
        try:
            return self._in(command, places, self.powershell, 0)
        except Exception:  # The limit on what one command may look at, or a folder that can't be read.
            logger.debug("Could not read the delete targets of a command", exc_info=True)
            self.unread = True  # What wasn't read isn't known to be harmless.
            return ""

    def _in(self, command: str, places: list[str], powershell: bool, depth: int) -> str:
        if depth > _MAX_DEPTH:
            self.unread = True
            return ""
        self.powershell = powershell
        command = RUNS.sub(UNREAD[1:], command)  # Names given in the command this one is part of.
        if powershell and (found := self._by_dotnet(command, places)):
            return found
        command, inners = read_text(command, powershell=powershell)
        around: list[list[str]] = []  # The folders outside each sh subshell.
        left: list[list[str]] = []  # The folders a "popd" goes back to.
        listed: _Listed | None = None
        printed = ""  # What an "echo" before a pipe gives the shell after it.
        for before, words in command_words(command, powershell=powershell):
            if words[0] in {ENTERS, LEAVES, AND, OR}:
                if words[0] == ENTERS:
                    around.append(places)
                elif words[0] == LEAVES:
                    places = around.pop() if around else places
                elif words[0] == AND and self.missing:
                    places = self.missing  # "cd there && …": only runs there.
                if words[0] != OR:
                    self.missing = None
                continue
            for number in dict.fromkeys(RUNS.findall(" ".join(words))):  # What a $(…) runs, here.
                kind, text = inners[int(number)]
                found = self._by_code(text, places) if kind == "code" else self._in(
                    text, places, powershell, depth + 1)
                self.powershell = powershell
                if found:
                    return found
            words = _past_keywords(words)
            each = _EACH_DELETED.search(words[-1]) if powershell and words else None
            deleted = each is not None and self._is_each(each[1])
            if words and not deleted and self._sets_variable(words, places):
                continue
            shx = "shx" in map(_program, words[:3])
            words, fed = self._run_by_name(words, places)
            if not words:
                continue
            name = _program(words[0])
            if shx or name in _OWN_PATTERNS:
                # Theirs reads "**/*" as everything, the folder's own names too.
                words = [re.sub(r"(^|/)(?:\*\*/)+(?=\*+$)", r"\1", word.translate(_AS_WRITTEN)) for word in words]
            if name in _ALIASES:
                self._keeps_alias(words)
            if name in {"foreach-object", "%", "foreach"} and before == "|" and " ".join(words[1:]).lower() == "delete":
                self.each, self.each_listed, deleted = "$_", listed, True
            if deleted:
                # Each thing listed deletes itself. When which ones can't be said, it goes by the level.
                known = self.each_listed is not None and not self.each_listed.sifted and self.each_listed.pattern != "="
                name, words = "remove-item", ["Remove-Item", self.each, *(["-Recurse"] if known else [])]
            self.verb = "delete"
            if self.missing and name in {"exit", "return", "throw"}:
                places = self.missing  # "cd there || exit": what comes after only runs there.
            if name not in _FOLDER_CHANGES:
                self.missing = None
            if before not in {"|", "{"} and not _loops(words):
                listed = None
            if _loops(words):  # PowerShell's foreach ($f in Get-ChildItem) {…}
                self.variables.pop(words[0][1:].lower(), None)
                each, words = words[0], words[2:]
                lists = bool(words) and _program(words[0]) in _LISTINGS
                listed = self._listing(_program(words[0]), words) if lists else _Listed(self._spread(words), "=")
                self.each, self.each_listed = each.lower(), listed
                continue
            if name == "read" and before == "|" and not powershell:  # ls | while read -r file; do …
                self.each, self.each_listed = f"${words[-1]}", listed
                continue
            if name in {"foreach-object", "%", "foreach"} and before == "|":
                self.each, self.each_listed = "$_", listed
            if powershell and len(words) == 1 and words[0].startswith("$") and before != "|":
                listed = _Listed(self._spread(words), "=")  # $folders | Remove-Item
                continue
            if name in _FOLDER_CHANGES or name in {"popd", "pop-location"}:
                if name in {"pushd", "push-location"}:
                    left.append(places)
                if name in {"popd", "pop-location"}:
                    places = left.pop() if left else [_LOST]
                else:
                    places = self._goes_to(words, places)
                self.ran = True
                continue
            self.ran = self.ran or name not in _PRINTERS | {"set", "export", "write-host"}
            if name in _MAKERS:
                self._makes(words, places)
            inner = _inner_command(name, words)
            if inner is None and printed and before == "|" and name in _SHELLS | _POWERSHELLS | {"iex"}:
                inner = printed, name not in _SHELLS
            printed = " ".join(words[1:]) if name in _PRINTERS else ""
            if inner is not None:
                # What was quoted for this shell is a pattern again for that one.
                found = self._in(inner[0].translate(_AS_WRITTEN), places, inner[1], depth + 1)
                self.powershell = powershell
                if found:
                    return found
                continue
            contained = _in_a_container(name, words)
            if contained is not None:
                found = self._within_container(*contained, places, depth)
                self.powershell = powershell
                if found:
                    return found
                continue
            if _CODE_RUNNERS.match(name):
                for option, code in zip(words, words[1:]):
                    if re.fullmatch(r"-[a-zA-Z]*[cerp]|--eval|--print", option) and (
                            found := self._by_code(code.translate(_AS_WRITTEN), places)):
                        return found
            found = (self._cleared(name, words, places)
                     or self._moved_away(name, words, places, listed, before, fed=fed)
                     or self._deletes(name, words, places, listed, fed=fed, before=before))
            if found:
                return found
            if name in _LISTINGS:
                listed = self._listing(name, words)
            elif listed is not None and (sift := _name_test(name, words)) is not None:
                listed.sifted, listed.pattern = False, sift or listed.pattern
            elif listed is not None and name == "-or":
                listed.sifted = True
            elif listed is not None and before == "|" and not _passes_all(name, words):
                listed.sifted = True  # Where-Object, grep…: only some of it goes on.
        return ""

    def _run_by_name(self, words: list[str], places: list[str]) -> tuple[list[str], bool]:
        """:func:`_unwrapped`, with a program's name read when a variable or an alias stands for it. One that can't be
        read, with the options of a delete of a whole folder, may be one."""
        words, fed = _unwrapped(words)
        for _again in range(_MAX_DEPTH):
            if not words or _loops(words):
                break
            kept = self.aliases.get(words[0].lower())
            if kept is None and words[0].startswith("$") and len(words) > 1 and not self._is_each(words[0]):
                read = (self._expanded(words[0], places) or "").translate(_AS_WRITTEN)
                parts = read.split()
                kept = parts if parts and _program(parts[0]) in _NAMED else [read] if read else None
            if kept is None:
                first = words[1] if len(words) > 1 else ""
                if (words[0].startswith("$") or words[0] in {".", ".."}) and not first.endswith("="):  # Not "$x += …".
                    self.unread = self.unread or _RM_ALL.match(first) is not None or (
                        self.powershell and any(_PS_ALL.match(word) for word in words[1:]))
                break
            words, also = _unwrapped([*kept, *words[1:]])
            fed = fed or also
        return words, fed

    def _keeps_alias(self, words: list[str]) -> None:
        """``Set-Alias zz Remove-Item``, and sh's ``alias z='rm -rf'``."""
        if words[0].lower() == "alias":
            for word in words[1:]:
                name, equals, value = word.translate(_AS_WRITTEN).partition("=")
                if equals and value.split():
                    self.aliases[name.lower()] = value.split()
            return
        rest = list(words[1:])
        given: dict[str, str] = {}
        for option in ("-name", "-value"):
            at = next((index for index, word in enumerate(rest[:-1]) if word.lower() == option), None)
            if at is not None:
                given[option] = rest[at + 1]
                del rest[at:at + 2]
        named = [word for word in rest if not word.startswith("-")]
        for option in ("-name", "-value"):
            if option not in given and named:
                given[option] = named.pop(0)
        if len(given) == 2:
            self.aliases[given["-name"].lower()] = [given["-value"]]

    def _makes(self, words: list[str], places: list[str]) -> None:
        """Keep the folders a ``mkdir`` or ``git clone`` makes, with those above them."""
        named = [word for word in words[1:] if not word.startswith("-")]
        if words[0].lower() == "git":
            named = [re.sub(r"(?:\.git)?/?$", "", word).rsplit("/", 1)[-1] for word in named if named[0] == "clone"]
        for word in named:
            read = self._expanded(word, places)
            for path in self._paths(read) if read else ():
                for place in places:
                    made = _text(os.path.normpath(os.path.join(place, path)))
                    while place != _LOST and made not in self.made and made.startswith(_text(place) + "/"):
                        self.made.add(made)
                        made = made.rpartition("/")[0]

    def _sets_variable(self, words: list[str], places: list[str]) -> bool:
        """Whether *words* only set a variable, kept for the commands after it: ``D=build``, ``$d = 'build'``,
        ``for d in *``."""
        if self.powershell:
            if first := re.match(r"(\$[A-Za-z_]\w*)=(.*)", words[0], re.S):
                words = [first[1], "=", *([first[2]] if first[2] else []), *words[1:]]  # $d='a','b'
            whole = re.fullmatch(r"\$([A-Za-z_]\w*)\s*=\s*(\S.*)?", " ".join(words[:3]), re.S)
            if whole is not None:
                self.lists.pop(whole[1].lower(), None)
            if whole is None or len(words) > 3:
                if whole is not None:
                    self.variables.pop(whole[1].lower(), None)
                    if words[1] == "=" and not any(re.match(r"[+\-=]", word) for word in words[3:]):
                        self.lists[whole[1].lower()] = self._spread(words[2:])
                return whole is not None
            name, value = whole[1].lower(), whole[2]
        else:
            words = words[1:] if words[:1] and words[0] in {"export", "local", "readonly", "declare"} else words
            if words[:1] == ["for"] and words[2:3] == ["in"]:
                name, value = words[1], words[3] if len(words) == 4 else "{" + ",".join(words[3:]) + "}"
            else:
                every = [re.fullmatch(r"([A-Za-z_]\w*)=(.*)", word, re.S) for word in words]
                if not words or not all(every):
                    return False
                for word in words[:-1]:
                    self._sets_variable([word], places)
                name, _equals, value = words[-1].partition("=")
        read = self._expanded(value, places) if value else None
        self.variables[name] = _SUBSTITUTED if read is None else read
        return True

    def _goes_to(self, words: list[str], places: list[str]) -> list[str]:
        """Where a "cd" leads. One to a folder that isn't there leaves the shell where it was, unless the command made
        the folder itself."""
        named = [word for word in words[1:] if (not word.startswith("-") or word == "-") and word.lower() != "/d"]
        target = self._expanded(named[0] if named else "~", places)
        if target is None or target == "-":
            return [_LOST]  # Where it leads can't be said: a relative path after it can't be read.
        known = [place for place in places if place != _LOST]
        moved: list[str] = []
        self.moving = True
        try:
            for path in self._paths(target):
                _reached, ends = self._follow(path, known)
                moved += ends
        finally:
            self.moving = False
        there = [path for path in moved if self._is_folder(path)]
        if there:
            return list(dict.fromkeys(there))[:16]
        would_be = [os.path.normpath(os.path.join(place, target)) for place in known]
        if any(_text(path) in self.made for path in would_be):
            return would_be
        self.missing = would_be or None
        # Something before it may have made it: then where it leads can't be said.
        return [_LOST] if self.ran else places

    @staticmethod
    def _is_folder(path: str) -> bool:
        return os.path.isdir(path)

    # What each kind of command takes.

    def _deletes(self, name: str, words: list[str], places: list[str], listed: _Listed | None, *, fed: bool,
                 before: str) -> str:
        recursive = _recursive(name, words)
        targets = self._spread(_targets(name, words))
        if name in _DELETERS:
            if self.powershell and (names := _included(words)):  # Remove-Item * -Include *.bak
                folders = [target.replace("\\", "/").rpartition("/")[0] or "." for target in targets if "*" in target]
                targets = [target for target in targets if "*" not in target]
                found = self._takes_listed(_Listed(folders, names), places)
                if found or not targets:
                    return found
            each = [target for target in targets if self._is_each(target)]
            if each or fed or (not targets and before == "|"):
                listed = self.each_listed if each and not fed else listed
                targets = [target for target in targets if target not in each]
                if listed is None or listed.sifted:
                    self.unread = self.unread or recursive  # Nothing here says which.
                else:
                    found = self._takes_listed(listed, places)
                    if found:
                        return found
                    self.unread = self.unread or (recursive and any(self._unreadable(folder, places)
                                                                   for folder in listed.folders))
                if not targets:
                    return ""
        # Where it lands: find's start folders whatever its tests, any other command's targets.
        lands = _find_starts(words) if name == "find" else targets
        if recursive and (not lands or any(self._unreadable(word, places) for word in lands)):
            self.unread = True
        if name == "find" and recursive and (moved := _find_moves(words)) is not None:
            self.verb = "move"
            found = self._takes_listed(self._listing(name, words), places)
            return "" if found and self._stays_inside(moved, places, files=_only_files(words)) else found
        if name == "find" and recursive and not targets:
            return self._takes_listed(self._listing(name, words), places)
        for target in targets:
            found = self._takes(target, places)
            if found:
                return found
        return ""

    def _is_each(self, word: str) -> bool:
        if not self.powershell:
            return word == self.each or (self.each[1:] and word == "${" + self.each[1:] + "}") or (
                word.translate(_AS_WRITTEN) == "{}")
        return _EACH.match(word) is not None or word.lower().split(".", 1)[0] == self.each

    def _cleared(self, name: str, words: list[str], places: list[str]) -> str:
        """Git's own ways to clear a folder, and a mirror of an empty one."""
        if name == "git":
            folder, rest = _git_words(words[1:])
            if rest[:1] == ["worktree"] and rest[1:2] in (["remove"], ["move"]):
                self.verb = "move" if rest[1] == "move" else "delete"
                named = [word for word in rest[2:] if not word.startswith("-")][:1]
                return next(filter(None, (self._takes(_joined(folder, word), places) for word in named)), "")
            cleared, what = _git_clean_targets(words[1:]), "everything git doesn't keep in "
            if not cleared:
                cleared, what = _git_rm_targets(words[1:]), "everything git keeps in "
            elif any(self._unreadable(word, places) for word in cleared):
                self.unread = True
            for word in cleared:
                found = self._takes(word, places)
                if found and not (self.own is not None and self.hit == self.own and not self._holds_more(self.own)):
                    self.verb = "delete"
                    return what + found.removeprefix("everything in ")
            return ""
        for word in _archived(name, words):
            found = self._takes(word, places)
            if found:
                return found
        mirror = _mirror(name, words)
        if mirror is None:
            return ""
        sources, destination, moves = mirror
        if moves:
            self.verb = "move"
            return next(filter(None, (self._takes(source, places) for source in sources)), "")
        found = self._takes(destination, places)
        if not found:
            return ""
        assert self.hit is not None
        hit = self.hit
        # A full folder over a code folder is a copy that tidies up: that asks as usual. An empty one empties it, and
        # one over a folder that holds another takes that one along.
        if self._holds_more(hit) or not any(self._has_something(source, places) for source in sources):
            self.verb = "empty"
            return found.removeprefix("everything in ")
        return ""

    def _has_something(self, word: str, places: list[str]) -> bool:
        for folder in self._ends(word, places):
            try:
                with os.scandir(folder) as entries:
                    if next(iter(entries), None) is not None:
                        return True
            except OSError:
                continue
        return False

    def _moved_away(self, name: str, words: list[str], places: list[str], listed: _Listed | None, before: str, *,
                    fed: bool) -> str:
        if name not in _MOVERS:
            return ""
        sources, destination = _moves(words)
        sources = self._spread(sources)
        self.verb = "move"
        if self.powershell and (names := _included(words)):
            folders = [source.replace("\\", "/").rpartition("/")[0] or "." for source in sources if "*" in source]
            sources = [source for source in sources if "*" not in source]
            if found := self._takes_listed(_Listed(folders, names), places):
                return found
        each = [source for source in sources if self._is_each(source)]
        if each:
            listed = listed if fed else self.each_listed
        renames = name in _RENAMERS
        if (each or (not sources and before == "|")) and listed is not None and not listed.sifted:
            found = self._takes_listed(listed, places)
            if found and not (listed.pattern == "" and (
                    (renames and (listed.files or not self._holds_more(self.hit or "")))
                    or self._stays_inside(destination, places, files=listed.files))):
                return found
        for source in sources:
            if source in each:
                continue
            found = self._takes(source, places)
            # sh's "for f in *; do mv "$f" "${f// /_}"": each gets a new name where it is.
            renamed = re.match(r"\$\w+$", source) is not None and re.match(
                rf"\$[{{\ue004]?{source[1:]}\b(?!.*\.\.)", destination) is not None
            if found and not (found.startswith("everything in ") and (
                    (renamed and not self._holds_more(self.hit or "")) or self._stays_inside(destination, places))):
                return found
        self.verb = "delete"
        return ""

    def _spread(self, words: list[str]) -> list[str]:
        """*words* with each PowerShell list in them written out."""
        return [each for word in words for each in (
            self.lists.get(word[1:].lower(), [word]) if self.powershell and word.startswith("$") else [word])]

    def _stays_inside(self, destination: str, places: list[str], *, files: bool = False) -> bool:
        """Everything in the folder just reached moves into a folder of its own, and none of it is another protected
        one (only its *files*: none can be): tidying up, not taking it away."""
        hit = self.hit
        if hit is None or (self._holds_more(hit) and not files):
            return False
        word = self._expanded(destination, places)
        known = [place for place in places if place != _LOST]
        if word is None or not known:
            return False
        ends = {_text(end) for end in self._ends(word, places)} or {
            _text(os.path.normpath(os.path.join(place, word))) for place in known}
        return all(end.startswith(hit + "/") for end in ends)

    def _holds_more(self, key: str) -> bool:
        """Whether another protected folder lies beneath this one."""
        return any(other.startswith(key + "/") for other in self.protected)

    def _listing(self, name: str, words: list[str]) -> _Listed:
        """What a listing lists: the folders it starts from, and the pattern their names must match (``""``: all)."""
        if name == "find":
            names = _find_names(words)
            return _Listed(_find_starts(words), "|".join(names[0]), sifted=names[1], files=_only_files(words))
        options, named = ps_arguments(words)
        folders = self._spread([value for option in PS_TARGETS for value in options.get(option, [])] + named)
        pattern = _included(words)
        if name in {"get-item", "gi"}:
            return _Listed([], "", sifted=True) if not folders else _Listed(folders, "=")
        return _Listed(folders or ["."], pattern, files="-file" in options)

    def _takes_listed(self, listed: _Listed, places: list[str]) -> str:
        """The protected folder that deleting everything *listed* takes or empties, or ``""``."""
        if listed.sifted:
            return ""
        for folder in listed.folders:
            found = self._takes(folder, places)
            if listed.pattern == "=":  # Get-Item gives the folder itself.
                if found:
                    return found
                continue
            if found and not listed.pattern:
                return found if found.startswith("everything in ") else "everything in " + found
            if not listed.pattern:
                continue
            for end in map(_text, self._ends(folder, places)):
                for key, name in self.protected.items():
                    last = key.rsplit("/", 1)[-1]
                    if key.startswith(end + "/") and any(
                            re.fullmatch(re.escape(pattern).replace(r"\*", ".*").replace(r"\?", "."), last,
                                         re.IGNORECASE) for pattern in listed.pattern.split("|")):
                        self.hit = key
                        return name
        return ""

    def _by_dotnet(self, command: str, places: list[str]) -> str:
        """The protected folder that PowerShell takes by a call: ``[IO.Directory]::Delete``, ``(Get-Item x).Delete``."""
        calls = [(call[1] or call[2], "move" in call[0].split("(")[0].lower())
                 for call in _DOTNET_DELETE.finditer(command)]
        calls += [(call[1] or call[2] or call[3], False) for call in _PS_ITEM_DELETE.finditer(command)]
        return self._called(calls, places)

    def _called(self, calls: list[tuple[str | None, bool]], places: list[str]) -> str:
        for path, moves in calls:
            powershell, self.powershell = self.powershell, _IS_WINDOWS  # Its path is a plain one: no escapes to read.
            try:
                found = self._takes(path.replace("\\\\", "\\"), places) if path else ""
                if not found and not moves and (not path or self._unreadable(path, places)):
                    self.unread = True
            finally:
                self.powershell = powershell
            if found:
                self.verb = "move" if moves else "delete"
                return found
        return ""

    def _by_code(self, written: str, places: list[str]) -> str:
        """The protected folder that code run on the line (``python -c``, ``node -e``) takes."""
        if _CODE_GOES.search(written):
            places = [_LOST]
        if _CODE_LISTS.search(written) and _CODE_UNLINKS.search(written):
            self.unread = True
        for ran in _CODE_COMMANDS.finditer(written):
            line = ran[2] or " ".join(_sh_quoted(word) for word in re.findall(r"['\"]([^'\"]*)['\"]", ran[3]))
            powershell = self.powershell
            found = self._in(line, places, _IS_WINDOWS, _MAX_DEPTH)
            self.powershell = powershell
            if found:
                return found
        calls = [(call[1], bool(_CODE_MOVES.search(call[0].split("(")[0]))) for call in _CODE_DELETES.finditer(written)]
        calls += [(call[1], True) for call in _PATH_RENAMES.finditer(written)]
        return self._called(calls, places)

    def _within_container(self, mounts: list[tuple[str, str]], workdir: str, command: list[str], places: list[str],
                          depth: int) -> str:
        """The protected folder a command in a container takes, through a folder of this computer mounted there."""
        found: list[tuple[str, str]] = []
        for source, target in mounts:
            read = self._expanded(source, places)
            if read is None:
                continue
            found += [(target, end) for end in self._ends(read, places)]
        if not found or not command:
            return ""
        inner = _Contained(self.protected, found)
        what = inner._in(" ".join(map(_sh_quoted, command)), [workdir or "/"], False, depth + 1)
        self.unread = self.unread or inner.unread
        self.verb, self.hit = inner.verb, inner.hit
        return what

    # Where a word leads.

    def _ends(self, word: str, places: list[str]) -> list[str]:
        """The places *word* leads to."""
        read = self._expanded(word, places)
        if read is None:
            return []
        self.moving = True
        try:
            return [end for path in self._paths(read)
                    for end in self._follow(path, [place for place in places if place != _LOST])[1]]
        finally:
            self.moving = False

    def _unreadable(self, word: str, places: list[str]) -> bool:
        """Whether where a delete of *word* lands can't be read: a command's output, a variable not set, or a
        relative path after a "cd" that couldn't be read."""
        word = self._expanded(word, places)
        if word is None:
            return True
        if unusual_path(word):
            return True
        relative = not (word.startswith(("/", "\\", "~")) or re.match(r"[A-Za-z]:", word))
        return relative and _LOST in places

    def _takes(self, word: str, places: list[str]) -> str:
        """The protected folder a delete of *word* takes or empties, or ``""``."""
        word = self._expanded(word, places)
        lost = _LOST in places
        places = [place for place in places if place != _LOST]
        if word is None:
            return ""
        for path in self._paths(word):  # Each choice of sh's "{*,.*}".
            folder, slash, last = path.rpartition("/")
            candidates = [(path, "")]
            if last == "*.*" or ("*" in last and set(last) <= {"*", "?"}):
                # "folder/*": every name in it, so the folder is emptied.
                if re.fullmatch(r"[A-Za-z]:", folder) or (slash and not folder):
                    folder += "/"  # "C:\\*" and "/*": the drive's root, not the folder the drive is in now
                candidates.insert(0, (folder or ".", "everything in "))
            if lost and set(candidates[0][0]) <= set("./"):
                self.unread = True  # All of a folder, or it: which one can't be said.
            for candidate, emptied in candidates:
                self.hit = None
                reached, _ends = self._follow(candidate, places)
                if reached is Reach.YES and self.hit is not None:
                    return emptied + self.protected[self.hit]
        return ""

    def _expanded(self, word: str, places: list[str]) -> str | None:
        """*word* with its variables read (:meth:`_read`), as a path in its usual form."""
        read = self._read(word, places)
        if read is not None and self.backslashes and not self.powershell:
            read = read.replace("\\", "/")  # What sh's quotes keep of them is a path's.
        return None if read is None else usual_path(read)

    def _read(self, word: str, places: list[str]) -> str | None:
        """*word* with its variables read; None when one can't be (a command's output, a variable not set). One that
        only ends a name begun before it, as in ``app-$VERSION``, is read as a pattern."""
        here = places[0] if places and places[0] != _LOST else ""

        def value(name: str, *, own: bool = True) -> str:
            kept = self.variables.get(name.lower() if self.powershell else name) if own else None
            if kept is not None:
                if kept == _SUBSTITUTED:
                    raise KeyError(name)
                return kept
            if name.lower() in {"pwd", "cd"}:
                if not here:
                    raise KeyError(name)
                return here
            if self.powershell and own:
                raise KeyError(name)  # PowerShell's $name is never the environment's.
            return self._environment(name)

        def read(name: str, *, own: bool = True) -> str:
            try:
                return value(name, own=own)
            except KeyError:
                return _HOLE

        def braced(match: re.Match[str]) -> str:
            scope, colon, name = match[1].partition(":")
            if colon:
                return read(name, own=False) if scope.lower() == "env" else _HOLE
            return read(scope, own=scope.lower() not in {"pwd", "home"})

        if self.powershell:
            word = _QUOTED_BRACES.sub(braced, word)
            word = _PS_VARIABLE.sub(lambda m: read(m[1] or m[2], own=False), word)
            word = _PS_OWN_VARIABLE.sub(lambda m: read(m[1]), word)
            word = _CMD_VARIABLE.sub(lambda m: read(m[1], own=False), word)
        else:
            word = _QUOTED_BRACES.sub(lambda m: "${" + m[1].translate(_AS_WRITTEN) + "}", word)
            word = _SH_DEFAULT.sub(lambda m: _or_default(value, m), word)
            word = _SH_VARIABLE.sub(lambda m: read(m[1] or m[2]), word)
        word = _UNREAD.sub(_HOLE, word)
        if _HOLE not in word:
            return word
        known, _hole, rest = word.partition(_HOLE)
        folder, _slash, begun = known.replace("\\", "/").rpartition("/")
        if ".." in re.split(r"[\\/]", rest) or begun.startswith("~"):
            return None
        if folder and _text(folder) in {"/tmp", *(_text(place) for place in (
                self.temp, *map(os.environ.get, ("TEMP", "TMP", "TMPDIR"))) if place)}:
            return word.replace(_HOLE, "x*")  # What it is called in the folder for such doesn't matter.
        return word.replace(_HOLE, "*") if begun.strip(".") and not begun.endswith(":") else None

    def _environment(self, name: str) -> str:
        if name.startswith("__row_bot_"):
            raise KeyError(name)
        if name.lower() == "home":
            return str(Path.home())
        found = os.environ.get(name)
        if found is None and _IS_WINDOWS:
            found = next((v for k, v in os.environ.items() if k.lower() == name.lower()), None)
        if found is None:
            raise KeyError(name)
        return found


class _Contained(_Deletes):
    """A command in a container: its paths are the container's, and *mounts* say which are this computer's folders."""

    backslashes = False

    def __init__(self, protected: dict[str, str], mounts: list[tuple[str, str]]) -> None:
        super().__init__(protected, powershell=False)
        self.mounts = [(posixpath.normpath(target), folder) for target, folder in mounts]

    def _follow(self, path: str, places: list[str]) -> tuple[Reach, list[str]]:
        ends = [posixpath.normpath(posixpath.join(place, path)) for place in places or ["/"]]
        for end in ends:
            for target, folder in self.mounts:
                if target == end or target.startswith(end.rstrip("/") + "/"):
                    taken = folder
                elif end.startswith(target.rstrip("/") + "/"):
                    taken = os.path.join(folder, end[len(target.rstrip("/")) + 1:])
                else:
                    continue
                if self._protected(os.path.realpath(taken)):
                    return Reach.YES, ends
        return Reach.NO, ends

    @staticmethod
    def _is_folder(path: str) -> bool:
        return True

    def _environment(self, name: str) -> str:
        raise KeyError(name)  # The container's own.


# A command's output in a word ($(…), or sh's `…`): read as a variable that is never set.
_SUBSTITUTED = UNREAD


def _or_default(value: Callable[[str], str], match: re.Match[str]) -> str:
    """sh's ``${NAME:-other}`` and ``${NAME:?message}``."""
    try:
        return value(match[1])
    except KeyError:
        return _HOLE if match[2] == "?" else match[3]


def _included(words: list[str]) -> str:
    """The names PowerShell's -Filter and -Include take, as "a|b", or "" for all."""
    options, _named = ps_arguments(words)
    return "|".join(value for option in ("-filter", "-include") for value in options.get(option, [])
                    if value not in {"*", "*.*"})


def _name_test(name: str, words: list[str]) -> str | None:
    """The names that PowerShell's ``Where-Object`` lets on by a test of the name, as "a|b"; "" when it only leaves
    some out, and None for any other command or test."""
    if name in {"where-object", "where", "?"}:
        words = words[1:]
    if re.fullmatch(r"(?:!|-not )\$(?:_|psitem)\.psiscontainer", " ".join(words), re.IGNORECASE):
        return ""  # Every file: all a folder holds.
    if len(words) < 3 or not re.fullmatch(r"(?:\$(?:_|psitem)\.)?name", words[0], re.IGNORECASE):
        return None
    test, rest = words[1].lower(), words[2:]
    lowered = [word.lower() for word in rest]
    if "-or" in lowered:
        either = lowered.index("-or")
        first, second = _name_test("", words[:either + 2]), _name_test("", rest[either + 1:])
        return f"{first}|{second}" if first and second else None
    last = next((index for index, word in enumerate(rest) if word.lower() == "-and"), len(rest))
    if test in {"-ne", "-notin", "-notlike", "-notmatch"}:
        return _name_test("", rest[last + 1:]) if rest[last:] else ""
    return "|".join(rest[:last]) if test in {"-eq", "-like", "-in"} else None


def _passes_all(name: str, words: list[str]) -> bool:
    """Whether a command in a pipe hands on everything it is given."""
    if name in {"select-object", "select", "sort-object", "sort"}:
        return not any(re.match(r"-(?:fi|l|sk|ind|u)", word.lower()) for word in words[1:])
    return name in {"foreach-object", "%", "foreach", "xargs", "tee", "tee-object", "write-output", "tr"}


def _only_files(words: list[str]) -> bool:
    """find's ``-type f``: no folder is among what it finds."""
    return any(word == "-type" and after == "f" for word, after in zip(words, words[1:]))


def _find_starts(words: list[str]) -> list[str]:
    """The folders find starts from: the words before its expression, or "."."""
    starts = []
    for word in words[1:]:
        if word.startswith("-") or word in {"(", "!", ")"}:
            break
        starts.append(word)
    return starts or ["."]


# Where a "cd" that couldn't be read leads: a place that matches no path.
_LOST = "\0lost"


def _recursive(name: str, words: list[str]) -> bool:
    """A delete that takes a folder with all it holds: rm -r, rd or rmdir /s, del /s, Remove-Item -Recurse (and its
    aliases), rimraf, find with -delete."""
    rest = [word.lower() for word in words[1:]]
    if name in {"rimraf", "del-cli"}:
        return True
    if name == "find":
        return _find_deletes(rest)
    if name not in _DELETERS:
        return False
    if name in _CMD_DELETERS and "/s" in rest:
        return True
    for word in rest:
        if word == "--":
            break
        if word.startswith("--"):
            if word == "--recursive":
                return True
        elif word.startswith("-") and len(word) > 1:
            option = word.split(":", 1)[0]
            if len(option) > 2 and "-recurse".startswith(option):  # PowerShell's -Recurse, -Rec, -r
                return True
            if option == "-r" or (name == "rm" and re.fullmatch(r"-[a-z]{0,3}r[a-z]{0,3}", option)):
                return True
    return False


def _find_deletes(rest: list[str]) -> bool:
    """Whether find deletes or moves what it finds: -delete, or -exec with a command that does."""
    if "-delete" in rest:
        return True
    for index, part in enumerate(rest):
        if part in {"-exec", "-execdir", "-ok", "-okdir"}:
            runs, _fed = _unwrapped(rest[index + 1:])
            name = _program(runs[0]) if runs else ""
            script = " ".join(runs).split() if name in _SHELLS else [name]
            if any(_program(word) in _DELETERS | _MOVERS for word in script):
                return True
    return False


def _find_moves(words: list[str]) -> str | None:
    """Where ``find … -exec mv {} there`` moves what it finds; None when it doesn't move."""
    for index, word in enumerate(words):
        if word in {"-exec", "-execdir", "-ok", "-okdir"}:
            runs, _fed = _unwrapped(words[index + 1:])
            if runs and _program(runs[0]) in _MOVERS:
                ends = next((at for at, part in enumerate(runs) if part in {";", "+"}), len(runs))
                return _moves(runs[:ends])[1]
    return None


def _find_names(words: list[str]) -> tuple[list[str], bool]:
    """The names find's tests look for (``[]``: it takes everything), and whether only another test (its age, its
    size…) says what it takes. A name left out ("! -name .git") still leaves everything else."""
    names: list[str] = []
    other = left_out = False
    if "-prune" in words and "-o" in words:
        words = words[len(words) - words[::-1].index("-o"):]  # What it leaves out comes first.
    for index, word in enumerate(words):
        test = word.lower()
        if test in {"!", "-not"}:
            left_out = True
            continue
        if test in _FIND_TESTS:
            if test in _FIND_NAMES:
                value = words[index + 1] if index + 1 < len(words) else "*"
                if not left_out and test in {"-name", "-iname"}:
                    names += [value] if set(value.translate(_AS_WRITTEN)) - {"*"} else []
                elif not left_out:
                    other = True
            else:
                other = True
        if word.startswith("-"):
            left_out = False
    return [name.translate(_AS_WRITTEN) for name in names], other and not names


def _past_keywords(words: list[str]) -> list[str]:
    """The command after the shell's own words: ``then rm …``, ``do rd …``, cmd's ``if exist folder rd …``."""
    index = 0
    while index < len(words) and words[index].lower() in _KEYWORDS:
        index += 1
        if index < len(words) and words[index].lower() == "exist":
            index += 2
    return words[index:]


def _loops(words: list[str]) -> bool:
    """The inside of PowerShell's ``foreach ($each in …)``."""
    return len(words) > 2 and words[0].startswith("$") and words[1].lower() == "in"


def _program(word: str) -> str:
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
    return re.sub(r"(?<=\w)@[\w.^~*-]+$", "", name)  # npx's rimraf@5


def _unwrapped(words: list[str]) -> tuple[list[str], bool]:
    """The command a line runs, past ``sudo``, ``env NAME=value``, ``xargs`` and the like, and whether ``xargs``
    gives it more words from its input."""
    index = 0
    fed = False
    while index < len(words):
        word = words[index]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", word, re.S):
            index += 1  # sh's NAME=value before a command
            continue
        name = _program(word)
        after = words[index + 1].lower() if index + 1 < len(words) else ""
        if name in _RUNNERS and (after in _RUNNERS[name] or _program(after) in _DELETERS):
            index += after in _RUNNERS[name]
        elif name not in _WRAPPERS:
            break
        fed = fed or name == "xargs"
        index += 1
        if name == "timeout":
            while index < len(words) and words[index].startswith("-"):
                index += 2 if words[index].lower() in _WRAPPER_VALUES["timeout"] else 1
            index += 1  # its duration
            continue
        values = _WRAPPER_VALUES.get(name, set())
        while index < len(words) and words[index].startswith("-") and words[index] != "-":
            index += 2 if words[index].lower() in values else 1
            if index <= len(words) and words[index - 1] == "--":
                break
    return words[index:], fed


def _rejoined(words: list[str], quote: str = "'") -> str:
    """The command another shell reads from *words*: one word is the whole of it, more keep their spaces."""
    return words[0] if len(words) == 1 else " ".join(
        quote + word.replace(quote, quote * 2) + quote if re.search(r"[\s;&|(){}]", word) else word for word in words)


def _sh_quoted(word: str) -> str:
    import shlex

    return shlex.quote(word.translate(_AS_WRITTEN))


def _inner_command(name: str, words: list[str]) -> tuple[str, bool] | None:
    """The command another shell is given to run, and whether it is read as PowerShell; None for any other."""
    rest = words[1:]
    if name in _SHELLS:
        for index, word in enumerate(rest):
            if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", word) and index + 1 < len(rest):
                return rest[index + 1], False
        return None
    if name == "eval":
        return " ".join(rest), False
    if name in {"iex", "invoke-expression"}:
        return " ".join(word for word in rest if word.lower() != "-command"), True
    if name == "wsl":
        while rest and rest[0].startswith("-"):
            rest = rest[2 if rest[0] in {"-d", "--distribution", "-u", "--user", "--cd"} else 1:]
        return (" ".join(map(_sh_quoted, rest)), False) if rest else None
    if name in {"start-process", "saps", "start"}:
        rest = [word for word in rest if not re.match(r"-(?!(?:rf|fr|r|recurse|fo|force)$)", word.lower())
                and not re.fullmatch(r"/[a-z]+", word.lower()) or word.lower() in {"/c", "/k"}]
        # Its arguments may come as one string.
        return (" ".join(rest), True) if len(rest) > 1 else None
    if name == "cmd":
        for index, word in enumerate(rest):
            if word.lower() in {"/c", "/k", "/r"}:
                line = _rejoined(rest[index + 1:] or [""], '"')
                line = re.sub(r"\b(rd|rmdir|del|erase)(?=/[a-z])", r"\1 ", line, flags=re.IGNORECASE)  # rd/s/q
                line = re.sub(r"(?<=\s)(/[a-z])(?=/[a-z]\b)", r"\1 ", line, flags=re.IGNORECASE)
                return cmd_as_powershell(line), True
        return None
    if name in _POWERSHELLS:
        for index, word in enumerate(rest):
            lowered = word.lower()
            if lowered in {"-e", "-ec", "-en", "-enc", "-encodedcommand"} or (
                    len(lowered) > 4 and "-encodedcommand".startswith(lowered)):
                try:
                    return base64.b64decode(rest[index + 1]).decode("utf-16-le"), True
                except (IndexError, ValueError, binascii.Error, UnicodeDecodeError):
                    return None
            if lowered == "-c" or (len(lowered) > 2 and "-command".startswith(lowered)):
                return _rejoined(rest[index + 1:] or [""]), True
            if lowered in {"-f", "-file"}:
                return None
            if not word.startswith("-") and (not index or rest[index - 1].lower() not in _POWERSHELL_VALUES):
                return _rejoined(rest[index:]), True  # powershell "Remove-Item …"
        return None
    return None


def _in_a_container(name: str, words: list[str]) -> tuple[list[tuple[str, str]], str, list[str]] | None:
    """What ``docker run`` runs: this computer's folders mounted in it (folder, where), the folder it starts in and
    its command; None for any other command."""
    if name not in _CONTAINERS or "run" not in words[1:3]:
        return None
    mounts: list[tuple[str, str]] = []
    workdir, entry = "/", []
    index = words.index("run") + 1
    while index < len(words) and words[index].startswith("-"):
        option, equals, value = words[index].partition("=")
        index += 1
        if not equals and option in _CONTAINER_VALUES:
            value = words[index] if index < len(words) else ""
            index += 1
        if option in {"-v", "--volume"}:
            volume = re.fullmatch(r"((?:[A-Za-z]:)?[^:]*):(/[^:]*)(?::(.*))?", value, re.S)
            if volume and "ro" not in (volume[3] or "").split(","):
                mounts.append((volume[1], volume[2]))
        elif option == "--mount":
            fields = dict(part.partition("=")[::2] for part in value.split(","))
            source = fields.get("source") or fields.get("src")
            target = fields.get("target") or fields.get("dst") or fields.get("destination")
            if source and target and not {"readonly", "ro"} & fields.keys():
                mounts.append((source, target))
        elif option in {"-w", "--workdir"}:
            workdir = value
        elif option == "--entrypoint":
            entry = [value]
    return mounts, workdir, entry + words[index + 1:]


def _targets(name: str, words: list[str]) -> list[str]:
    """The paths a delete command is given, or ``[]``."""
    rest = words[1:]
    if name in _DELETERS:
        targets: list[str] = []
        index = 0
        while index < len(rest):
            word = rest[index]
            lowered = word.lower()
            if word == "--":
                targets += rest[index + 1:]
                break
            if name in _CMD_DELETERS and _CMD_OPTION.fullmatch(word):
                pass
            elif word.startswith("-") and len(word) > 1:
                option, colon, _value = lowered.partition(":")
                if option in _PS_TARGET_OPTIONS:
                    if colon:
                        targets.append(word.split(":", 1)[1])
                    elif index + 1 < len(rest):
                        targets.append(rest[index + 1])
                        index += 1
                elif option in _PS_VALUE_OPTIONS and not colon:
                    index += 1
            else:
                targets.append(word)
            index += 1
        return targets
    if name == "find" and _find_deletes([word.lower() for word in rest]) and _find_names(words) == ([], False):
        return _find_starts(words)
    return []


def _moves(words: list[str]) -> tuple[list[str], str]:
    """What a move takes, and where to ("." when it doesn't say)."""
    named: list[str] = []
    sources: list[str] = []
    destination = ""
    rest = words[1:]
    index = 0
    while index < len(rest):
        word = rest[index]
        option, mark, value = word.partition("=" if word.startswith("--") else ":")
        option = option.lower()
        takes_to = option in _PS_DESTINATION_OPTIONS or option in {"-t", "--target-directory"}
        if takes_to or option in _PS_TARGET_OPTIONS or option in _PS_VALUE_OPTIONS:
            if not mark:
                index += 1
                value = rest[index] if index < len(rest) else ""
            if takes_to:
                destination = value
            elif option in _PS_TARGET_OPTIONS:
                sources.append(value)
        elif not word.startswith("-") and not re.fullmatch(r"/-?[a-zA-Z]", word):
            named.append(word)
        index += 1
    if not destination and (len(named) > 1 or (sources and named)):
        destination = named.pop()
    return sources + named, destination or "."


def _mirror(name: str, words: list[str]) -> tuple[list[str], str, bool] | None:
    """A copy that also deletes: what it copies, the folder it makes the same, and whether it moves instead; None
    for any other command."""
    rest = words[1:]
    options = {word.lower() for word in rest}
    if name == "robocopy":
        named = [word for word in rest if not re.fullmatch(r"/[A-Za-z][^/\\:]*(:.*)?", word)]  # "/a/b" is a path.
        if len(named) < 2 or not options & {"/mir", "/purge", "/move", "/mov"}:
            return None
        return named[:1], named[1], bool(options & {"/move", "/mov"}) and not options & {"/mir", "/purge"}
    if name == "rsync" and any(option.startswith("--del") for option in options):
        named = [word for word in rest if not word.startswith("-")]
        if len(named) < 2 or re.match(r"[^/\\]{2,}:", named[-1]):
            return None  # Another computer's folder.
        return named[:-1], named[-1], False
    return None


def _archived(name: str, words: list[str]) -> list[str]:
    """What a program packs or copies and then deletes: ``tar --remove-files``, ``zip -m``, ``7z a -sdel`` and
    ``rsync --remove-source-files``."""
    rest = words[1:]
    named = [word for word in rest if not word.startswith("-")]
    if name == "tar" and "--remove-files" in rest:
        folder = rest[rest.index("-C") + 1] if "-C" in rest[:-1] else ""
        return [_joined(folder, word) for word in named]
    if name == "zip" and any(re.fullmatch(r"-[a-zA-Z]*m[a-zA-Z]*|--move", word) for word in rest):
        return named
    if name in {"7z", "7za", "7zz"} and "-sdel" in rest:
        return named
    if name == "rsync" and "--remove-source-files" in rest:
        return named[:-1]
    return []


def _joined(folder: str, path: str) -> str:
    return os.path.join(folder, path) if folder else path


def _git_words(rest: list[str]) -> tuple[str, list[str]]:
    """The folder ``git -C`` names, and the words from its command on."""
    folder = ""
    index = 0
    while index < len(rest) and rest[index].startswith("-"):
        if rest[index] in {"-C", "-c"} and index + 1 < len(rest):
            if rest[index] == "-C":
                folder = _joined(folder, rest[index + 1])
            index += 2
        else:
            index += 1
    return folder, rest[index:]


def _git_paths(folder: str, after: list[str]) -> list[str]:
    paths = after[after.index("--") + 1:] if "--" in after else [word for word in after if not word.startswith("-")]
    return [_joined(folder, path) for path in paths]


def _git_clean_targets(rest: list[str]) -> list[str]:
    """``git clean`` with ``-f``, ``-d`` and ``-x``: the folders it clears, from ``-C`` or where it runs."""
    folder, rest = _git_words(rest)
    if rest[:1] != ["clean"]:
        return []
    options = [word for word in rest[1:] if word.startswith("-") and word != "--"]
    letters = "".join(word[1:] for word in options if not word.startswith("--"))
    longs = {word.split("=", 1)[0] for word in options if word.startswith("--")}
    if not (("f" in letters or "--force" in longs) and "d" in letters and "x" in letters):
        return []
    return _git_paths(folder, rest[1:]) or [folder or "."]


def _git_rm_targets(rest: list[str]) -> list[str]:
    """``git rm -r``: the folders it deletes the files of ("--cached" leaves them)."""
    folder, rest = _git_words(rest)
    options = [word for word in rest[1:] if word.startswith("-")]
    recursive = any(re.fullmatch(r"-[a-z]*r[a-z]*", word) for word in options)
    if rest[:1] != ["rm"] or "--cached" in options or not recursive:
        return []
    return _git_paths(folder, rest[1:])


# How a refusal ends: whose move it is, and no way round it.
ONLY_THEM = ("Don't look for another way to do it: tell the person, who can {what} it themselves in their file "
           "manager.")
_NEVER = ("Row-Bot never deletes, empties or moves its workspace, a code folder, the home folder or a folder that "
          "holds one, at any approval level. ")
UNREAD_DELETE_REFUSAL = (f"{BLOCKED_PREFIX}Row-Bot can't tell where this delete lands; write the folder's path out in "
                         "full.")
# On the card under Ask, and for the reviewer under Auto.
UNREAD_DELETE_RISK = "deletes a folder and all it holds, and where it lands can't be read before it runs"


# What a command that deletes or moves has in it; any other is not read.
_WORDS = (*_DELETERS, *_MOVERS, "find", "clean", "-e", "worktree", "git", "/mir", "/purge", "/mov", "rsync",
          "rmtree", "rmsync", "directory]", "remove_dir", "rename", "replace", "deletedirectory", "movedirectory",
          "folder(", ".delete(", "removesync", "emptydir", "remove-files", "remove-source", "zip", "sdel", "unlink",
          "os.remove", "-rec", "-rf", "-fr")


def _key(folder: str | os.PathLike[str] | None) -> str | None:
    real = _real(Path(folder)) if folder else None
    return _text(str(real)) if real is not None else None


def delete_check(command: str, cwd: str | os.PathLike[str] | None = None, *, powershell: bool = _IS_WINDOWS,
                 own_folder: str | os.PathLike[str] | None = None) -> tuple[str, bool]:
    """The refusal when *command*, run in *cwd*, would delete, empty or move away the workspace, a code folder, the
    home folder or a folder that holds one (``""`` for any other command), and whether a recursive delete in it has a
    target that can't be read, as a relative one without *cwd*. *own_folder*: the code folder whose own chat runs it,
    where ``git clean -fdx`` is ordinary work."""
    lowered = command.lower()
    if not any(word in lowered for word in _WORDS):
        return "", False
    deletes = _Deletes(protected_folders(), powershell=powershell, own=_key(own_folder))
    what = deletes.deleted(command, cwd)
    if not what:
        return "", deletes.unread
    return (f"{BLOCKED_PREFIX}this command would {deletes.verb} {what}. {_NEVER}"
            + ONLY_THEM.format(what=deletes.verb)), deletes.unread


def workspace_delete_refusal(command: str, cwd: str | os.PathLike[str] | None = None, *,
                             powershell: bool = _IS_WINDOWS,
                             own_folder: str | os.PathLike[str] | None = None) -> str:
    """The refusal when *command* would delete, empty or move away a protected folder (:func:`delete_check`)."""
    return delete_check(command, cwd, powershell=powershell, own_folder=own_folder)[0]


class DeleteRefused(PermissionError):
    """A command that would delete, empty or move away a protected folder; its words are the refusal."""


def split_delete_check(command: str, cwd: str | os.PathLike[str], *,
                       own_folder: str | os.PathLike[str] | None = None) -> tuple[str, bool]:
    """:func:`delete_check` for a command that runs without a shell, split into words as sh splits it, on Windows
    too: read both ways there."""
    refusal, unread = delete_check(command, cwd, own_folder=own_folder)
    if refusal or not _IS_WINDOWS:
        return refusal, unread
    refusal, also = delete_check(command, cwd, powershell=False, own_folder=own_folder)
    return refusal, unread or also


def refuse_delete(command: str, cwd: str | os.PathLike[str], *, split: bool = False,
                  own_folder: str | os.PathLike[str] | None = None) -> None:
    """Raise :class:`DeleteRefused` for a command :func:`delete_check` refuses. Called where a command's arguments are
    made, just before it runs, whatever was asked before. *split*: it runs without a shell."""
    refusal, _unread = (split_delete_check if split else delete_check)(command, cwd, own_folder=own_folder)
    if refusal:
        raise DeleteRefused(refusal)


def folder_refusal(path: Path, given: str, verb: str, also: Iterable[Path] = ()) -> str:
    """Why a file tool may not *verb* ("delete" or "move") the folder *path*, written as *given*: it is a protected
    folder or one of *also* (Row-Bot's data), or holds one; ``""`` for any other."""
    real = _real(path)
    if real is None:
        return ""
    inside = _text(str(real))
    held = {**protected_folders(), **{_text(str(_real(folder) or folder)): "Row-Bot's data" for folder in also}}
    name = held.get(inside)
    if name is None:
        beneath = next((held[folder] for folder in held if folder.startswith(inside + "/")), None)
        if beneath is None:
            return ""
        name = f"a folder that holds {beneath}"
    return f"{BLOCKED_PREFIX}{given} is {name}. {_NEVER}{ONLY_THEM.format(what=verb)}"
