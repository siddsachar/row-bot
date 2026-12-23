"""A shell command that would delete the workspace, or a folder that holds it, never runs (5.6 Shell-b).

The owner's decision: blocked at every approval level, Hands-off included, before any approval card. The guard
reads which folders a delete command takes, as the shell would: quotes, escapes, ``~``, variables, relative paths
from the folder it runs in and where a ``cd`` before it leads, wildcards, links and junctions, and a command run by
another shell (``bash -c``, ``cmd /c``, ``powershell -Command``). A pattern that takes every name in such a folder
(``rm -rf ~/*``) empties it, and ``git clean -fdx`` there does the same to what git doesn't keep.

Protected: the workspace the file tools use, the default one, every Developer code folder, the home folder, and each
folder that holds one of them up to the drive's root. A file or folder inside the workspace is deleted as before,
behind the usual approval. A target that can't be read (a command substitution, an unknown variable) is left to that
approval too: the delete always asks there except under Hands-off.
"""

from __future__ import annotations

import base64
import binascii
import logging
import os
import re
from pathlib import Path

from row_bot.refusals import BLOCKED_PREFIX
from row_bot.tools.command_paths import CommandPaths, Reach, command_words

logger = logging.getLogger(__name__)

_IS_WINDOWS = os.name == "nt"

# Programs that delete what they are given: sh's, cmd's and PowerShell's (with its aliases), and common helpers.
_DELETERS = frozenset({
    "rm", "rmdir", "rd", "del", "erase", "unlink", "remove-item", "ri", "rimraf", "trash", "trash-put", "shred",
    "srm",
})
# cmd's own options ("/s", "/q", "/a:h"), for its delete commands only: "rm /s" names a folder.
_CMD_DELETERS = frozenset({"rd", "rmdir", "del", "erase"})
_CMD_OPTION = re.compile(r"/[a-z](:\S*)?", re.IGNORECASE)
# PowerShell's Remove-Item options that take a value: a target, or something else.
_PS_TARGET_OPTIONS = frozenset({"-path", "-literalpath", "-lp", "-pspath"})
_PS_VALUE_OPTIONS = frozenset({"-filter", "-include", "-exclude", "-credential", "-stream"})
# Words that run the rest of the line as a command of its own.
_WRAPPERS = frozenset({"sudo", "doas", "env", "command", "builtin", "exec", "nohup", "nice", "time", "stdbuf",
                       "timeout", "xargs", "npx", "bunx", "pnpx"})
_WRAPPER_VALUES = {
    "sudo": {"-u", "-g", "-h", "-p", "-c", "-r", "-t", "-d"},
    "doas": {"-u", "-c"},
    "env": {"-u", "-c", "-s", "--unset", "--chdir"},
    "nice": {"-n"},
    "xargs": {"-i", "-n", "-d", "-l", "-p", "-s", "-e", "-a"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
}
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "busybox"})
_POWERSHELLS = frozenset({"powershell", "pwsh"})
_FOLDER_CHANGES = frozenset({"cd", "chdir", "pushd", "set-location", "sl", "push-location"})
# find's tests: with any of them find deletes only what matches, not the folder it starts from.
_FIND_TESTS = frozenset({
    "-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-regex", "-iregex", "-type", "-newer",
    "-mtime", "-mmin", "-atime", "-amin", "-ctime", "-cmin", "-size", "-user", "-group", "-perm", "-empty",
    "-links", "-inum", "-samefile", "-lname", "-ilname", "-uid", "-gid", "-nouser", "-nogroup", "-prune",
})
_MAX_DEPTH = 4

_SH_VARIABLE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")
_PS_VARIABLE = re.compile(r"\$(?:env:([A-Za-z_][A-Za-z0-9_()]*)|(pwd|home|pshome)\b)", re.IGNORECASE)
_CMD_VARIABLE = re.compile(r"%([A-Za-z_][A-Za-z0-9_()]*)%")
_UNREAD = re.compile(r"\$\(|`|\$[{A-Za-z_(]|%[A-Za-z_]")


def _text(path: str) -> str:
    """A path to compare: lower case, ``/`` separators, no ``/`` at its end (a root is ``c:`` or ``""``)."""
    return re.sub(r"/+", "/", str(path).replace("\\", "/")).lower().rstrip("/")


def _real(path: Path) -> Path | None:
    try:
        return Path(os.path.realpath(path.expanduser()))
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


def protected_folders() -> dict[str, str]:
    """Each folder no command may delete, compared by :func:`_text`, and what it is called in a refusal."""
    from row_bot.data_paths import own_workspaces, workspace_folder

    workspaces: list[Path] = [*own_workspaces()]
    try:
        workspaces.append(workspace_folder(create=False))
    except Exception:
        logger.debug("No workspace folder to protect", exc_info=True)
    try:
        from row_bot.developer.storage import list_workspaces

        workspaces += [Path(workspace.path) for workspace in list_workspaces(include_hidden=True) if workspace.path]
    except Exception:
        logger.debug("No Developer code folders to protect", exc_info=True)
    named: dict[str, str] = {}
    home = _real(Path.home())
    for folder, name in [*((workspace, "the workspace") for workspace in workspaces),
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


class _Deletes(CommandPaths):
    """Where a command's delete targets lead, by :class:`CommandPaths`'s reading of paths."""

    def __init__(self, protected: dict[str, str], *, powershell: bool) -> None:
        super().__init__(sorted(protected), self._protected, powershell=powershell)
        self.protected = protected
        # The protected folder a path reached, or None: "" is a key too (the root, "/", off Windows).
        self.hit: str | None = None
        self.moving = False
        # A recursive delete whose target can't be read: refused on Hands-off, said on the card elsewhere.
        self.unread = False

    def _protected(self, path: str) -> bool:
        key = _text(path)
        if key in self.protected and not self.moving:  # A "cd" into one deletes nothing: only where it leads counts.
            self.hit = key
            return True
        return False

    def deleted(self, command: str, cwd: str | os.PathLike[str] | None) -> str:
        """The protected folder *command* deletes (or empties, ``"*"`` before it), or ``""``."""
        places: list[str] = []
        if cwd is not None:
            start = os.path.abspath(os.path.expanduser(str(cwd)))
            places = list(dict.fromkeys(self._place(Path(path)) for path in (start, os.path.realpath(start))))
        try:
            return self._in(command, places, self.powershell, 0)
        except Exception:  # The limit on what one command may look at, or a folder that can't be read.
            logger.debug("Could not read the delete targets of a command", exc_info=True)
            return ""

    def _in(self, command: str, places: list[str], powershell: bool, depth: int) -> str:
        if depth > _MAX_DEPTH:
            return ""
        command, inners = _without_substitutions(command, powershell=powershell)
        for inner in inners:  # What a $(…) runs runs too.
            found = self._in(inner, places, powershell, depth + 1)
            if found:
                return found
        self.powershell = powershell
        for _before, words in command_words(command, powershell=powershell):
            words, fed = _unwrapped(words)
            if not words:
                continue
            name = _program(words[0])
            if name in _FOLDER_CHANGES:
                named = [word for word in words[1:] if not word.startswith("-") and word.lower() != "/d"]
                target = self._expanded(named[0] if named else "~", places)
                if target is None:
                    places = [_LOST]  # Where it leads can't be said: a relative path after it can't be read.
                    continue
                moved: list[str] = []
                self.moving = True
                try:
                    for path in self._paths(target):
                        _reached, ends = self._follow(path, [place for place in places if place != _LOST])
                        moved += ends
                finally:
                    self.moving = False
                places = list(dict.fromkeys(moved))[:16]
                continue
            inner = _inner_command(name, words)
            if inner is not None:
                found = self._in(inner[0], places, inner[1], depth + 1)
                self.powershell = powershell
                if found:
                    return found
                continue
            recursive = _recursive(name, words)
            targets = _targets(name, words, powershell=powershell)
            # Where it lands: find's start folders whatever its tests, any other command's targets.
            lands = _find_starts(words) if name == "find" else [target for target, _what in targets]
            if recursive and (fed or not lands):
                self.unread = True  # xargs or a pipe gives it its targets: nothing here says which.
            if recursive and any(self._unreadable(word, places) for word in lands):
                self.unread = True
            for target, what in targets:
                if self._expanded(target, [place for place in places if place != _LOST]) is None:
                    continue
                found = self._takes(target, places)
                if found:
                    return what + found.removeprefix("everything in ") if what else found
        return ""

    def _unreadable(self, word: str, places: list[str]) -> bool:
        """Whether where a delete of *word* lands can't be read: a command's output, a variable not set, or a
        relative path after a "cd" that couldn't be read."""
        word = self._expanded(word, places)
        if word is None:
            return True
        relative = not (word.startswith(("/", "\\", "~")) or re.match(r"[A-Za-z]:", word))
        return relative and _LOST in places

    def _takes(self, word: str, places: list[str]) -> str:
        """The protected folder a delete of *word* takes or empties, or ``""``."""
        places = [place for place in places if place != _LOST]
        word = self._expanded(word, places)
        if word is None:
            return ""
        shown = word.replace("\\", "/") if self.powershell else word
        folder, _slash, last = shown.rpartition("/")
        candidates = [(word, "")]
        if last and set(last) == {"*"}:
            # "folder/*": every name in it, so the folder is emptied.
            if re.fullmatch(r"[A-Za-z]:", folder) or (_slash and not folder):
                folder += "/"  # "C:\\*" and "/*": the drive's root, not the folder the drive is in now
            candidates.insert(0, (folder or ".", "everything in "))
        for candidate, emptied in candidates:
            for path in self._paths(candidate):
                self.hit = None
                reached, _ends = self._follow(path, places)
                if reached is Reach.YES and self.hit is not None:
                    return emptied + self.protected[self.hit]
        return ""

    def _expanded(self, word: str, places: list[str]) -> str | None:
        """*word* with its variables read; None when one can't be (a command's output, a variable not set)."""
        here = places[0] if places and places[0] != _LOST else ""

        def value(name: str) -> str:
            if name.lower() in {"pwd", "cd"}:
                if not here:
                    raise KeyError(name)
                return here
            if name.lower() in {"home"}:
                return str(Path.home())
            found = os.environ.get(name)
            if found is None and _IS_WINDOWS:
                found = next((v for k, v in os.environ.items() if k.lower() == name.lower()), None)
            if found is None:
                raise KeyError(name)
            return found

        try:
            if self.powershell:
                word = _PS_VARIABLE.sub(lambda m: value(m[1] or m[2]), word)
                word = _CMD_VARIABLE.sub(lambda m: value(m[1]), word)
            else:
                word = _SH_VARIABLE.sub(lambda m: value(m[1] or m[2]), word)
        except KeyError:
            return None
        return None if _UNREAD.search(word) else word


# A command's output in a word ($(…), or sh's `…`): read as a variable that is never set.
_SUBSTITUTED = "$__row_bot_unread__"


def _without_substitutions(command: str, *, powershell: bool) -> tuple[str, list[str]]:
    """*command* with each ``$(…)`` (and in sh each ```…```) outside single quotes as one word that can't be read,
    and the commands they run."""
    inners: list[str] = []
    out: list[str] = []
    i, quoted = 0, False
    while i < len(command):
        char = command[i]
        if char == "'":
            quoted = not quoted
        if not quoted and command.startswith("$(", i):
            depth, j = 1, i + 2
            while j < len(command) and depth:
                depth += {"(": 1, ")": -1}.get(command[j], 0)
                j += 1
            inners.append(command[i + 2:j - 1])
            out.append(_SUBSTITUTED)
            i = j
            continue
        if not quoted and not powershell and char == "`":
            end = command.find("`", i + 1)
            if end > i:
                inners.append(command[i + 1:end])
                out.append(_SUBSTITUTED)
                i = end + 1
                continue
        out.append(char)
        i += 1
    return "".join(out), inners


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
    aliases), rimraf, find with -delete, git clean -fdx."""
    rest = [word.lower() for word in words[1:]]
    if name == "rimraf":
        return True
    if name == "find":
        return "-delete" in rest or any(part in {"-exec", "-execdir"} for part in rest)
    if name == "git":
        return bool(_git_clean_targets(words[1:]))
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


def _program(word: str) -> str:
    return word.replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")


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
        if name not in _WRAPPERS:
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


def _inner_command(name: str, words: list[str]) -> tuple[str, bool] | None:
    """The command another shell is given to run, and whether it is read as PowerShell; None for any other."""
    rest = words[1:]
    if name in _SHELLS:
        for index, word in enumerate(rest):
            if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", word) and index + 1 < len(rest):
                return rest[index + 1], False
        return None
    if name == "cmd":
        for index, word in enumerate(rest):
            if word.lower() in {"/c", "/k", "/r"}:
                return " ".join(rest[index + 1:]), True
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
                return " ".join(rest[index + 1:]), True
        return None
    return None


def _targets(name: str, words: list[str], *, powershell: bool) -> list[tuple[str, str]]:
    """The paths a delete command is given, each with how its refusal names what goes, or ``[]``."""
    if name == "git":
        return [(path, "everything git doesn't keep in ") for path in _git_clean_targets(words[1:])]
    return [(path, "") for path in _paths_given(name, words)]


def _paths_given(name: str, words: list[str]) -> list[str]:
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
                option, colon, value = lowered.partition(":")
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
    if name == "find":
        starts = []
        for index, word in enumerate(rest):
            if word.startswith("-") or word in {"(", "!", ")"}:
                expression = [part.lower() for part in rest[index:]]
                deletes = "-delete" in expression or any(
                    part in {"-exec", "-execdir", "-ok", "-okdir"} and index_ + 1 < len(expression)
                    and _program(expression[index_ + 1]) in _DELETERS for index_, part in enumerate(expression))
                if deletes and not any(part in _FIND_TESTS for part in expression):
                    return starts or ["."]
                return []
            starts.append(word)
        return []
    return []


def _git_clean_targets(rest: list[str]) -> list[str]:
    """``git clean`` with ``-f``, ``-d`` and ``-x``: the folders it clears, from ``-C`` or where it runs."""
    folder = ""
    index = 0
    while index < len(rest) and rest[index].startswith("-"):
        if rest[index] in {"-C", "-c"} and index + 1 < len(rest):
            if rest[index] == "-C":
                folder = os.path.join(folder, rest[index + 1]) if folder else rest[index + 1]
            index += 2
        else:
            index += 1
    if index >= len(rest) or rest[index] != "clean":
        return []
    options = [word for word in rest[index + 1:] if word.startswith("-") and word != "--"]
    letters = "".join(word[1:] for word in options if not word.startswith("--"))
    longs = {word.split("=", 1)[0] for word in options if word.startswith("--")}
    if not (("f" in letters or "--force" in longs) and "d" in letters and "x" in letters):
        return []
    after = rest[index + 1:]
    paths = after[after.index("--") + 1:] if "--" in after else [word for word in after if not word.startswith("-")]
    base = folder or "."
    return [os.path.join(base, path) if folder else path for path in paths] or [base]


UNREAD_DELETE_REFUSAL = (f"{BLOCKED_PREFIX}Row-Bot can't tell where this delete lands; write the folder's path out in "
                         "full.")
# On the card under Ask, and for the reviewer under Auto.
UNREAD_DELETE_RISK = "deletes a folder and all it holds, and where it lands can't be read before it runs"


def delete_check(command: str, cwd: str | os.PathLike[str] | None = None, *,
                 powershell: bool = _IS_WINDOWS) -> tuple[str, bool]:
    """The refusal when *command*, run in *cwd*, would delete or empty the workspace, the home folder or a folder
    that holds either (``""`` for any other command), and whether a recursive delete in it has a target that can't
    be read. Without *cwd*, a relative target is read only after a "cd" that names its folder in full."""
    lowered = command.lower()
    if not any(word in lowered for word in (*_DELETERS, "find", "clean", "-e")):
        return "", False
    deletes = _Deletes(protected_folders(), powershell=powershell)
    what = deletes.deleted(command, cwd)
    if not what:
        return "", deletes.unread
    return (f"{BLOCKED_PREFIX}this command would delete {what}. Row-Bot never deletes its workspace, the home folder or a "
            "folder that holds them, at any approval level. Delete the files or folders you mean by name inside "
            "it instead. If the person wants the whole folder gone, they can delete it themselves in their file manager."), deletes.unread


def workspace_delete_refusal(command: str, cwd: str | os.PathLike[str] | None = None, *,
                             powershell: bool = _IS_WINDOWS) -> str:
    """The refusal when *command* would delete or empty the workspace or a folder holding it (:func:`delete_check`)."""
    return delete_check(command, cwd, powershell=powershell)[0]
