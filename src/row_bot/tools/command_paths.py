"""Where the paths in a shell command lead, read as the shell that runs it reads them.

``shell_tool`` finds a private folder that a command names in so many words. This finds the rest: a pattern that
matches the folder, a link to it, and a name put together from quotes, escapes or braces. A pattern that takes it in
along with everything beside it, and a search of everything beneath a folder above it, count as "can't say": it asks.

Only the names in the folders a pattern reads are looked at, up to a limit, and no file is opened. What a pattern goes
on to within a private folder counts when it is really there, as in the shell. When the limit is reached or a folder can't be listed, the answer is
"can't say" too, never "no".
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from enum import IntEnum
from pathlib import Path

from row_bot.data_paths import private_data_dirs


class Reach(IntEnum):
    NO = 0
    UNSURE = 1
    YES = 2


# What one command may look at: names in folders, and folders or links opened.
MAX_NAMES = 50_000
MAX_STEPS = 4_000
_MAX_BRACES = 64
_MAX_PLACES = 16

_HOME = re.compile(r"(\$env:userprofile|\$env:home|%userprofile%|\$\{home\}|\$home|~)(?=/|$)", re.IGNORECASE)
_DRIVE = re.compile(r"^([A-Za-z]:)(/?)")
_PROVIDER = re.compile(r"^.*filesystem::", re.IGNORECASE)
_WILDCARD = re.compile(r"[*?]|\[.*\]")
# Windows' device names of a path ("\\?\D:\x", "\??\D:\x"; "?" as sh's quotes keep it too).
_DEVICE = re.compile(r"[\\/]{1,2}(?:[?.\ue001]|(?<=[\\/])[?\ue001]{2})[\\/]")
_DEVICE_SHARE = re.compile(_DEVICE.pattern + r"unc[\\/]+", re.IGNORECASE)
_SHARED_DRIVE = re.compile(r"([A-Za-z])\$(?=[\\/]|$)[\\/]*")
_FOLDER_CHANGES = frozenset({"cd", "chdir", "pushd", "set-location", "sl", "push-location"})
# PowerShell reads these as quotes.
_QUOTES = str.maketrans("\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f", "''''\"\"\"\"")
# In sh a quoted or escaped pattern character is a plain one: kept apart until the pattern is read.
_PLAIN = str.maketrans("*?[]{},", "\ue000\ue001\ue002\ue003\ue004\ue005\ue006")
_AS_WRITTEN = {ord(mark): char for char, mark in zip("*?[]{},", "\ue000\ue001\ue002\ue003\ue004\ue005\ue006")}
_ANSI_ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]{1,2})|u([0-9a-fA-F]{1,4})|U([0-9a-fA-F]{1,8})|([0-7]{1,3})|(.))", re.S)

# PowerShell: a listing of everything beneath a folder, piped into one that shows what each file holds.
_LISTINGS = frozenset({"ls", "dir", "gci", "get-childitem"})
_CONTENT_READERS = frozenset({"cat", "type", "gc", "get-content", "select-string", "sls", "import-csv", "more"})


class _TooMuch(Exception):
    """The limit on what one command may look at was reached."""


def _ansi(match: re.Match[str]) -> str:
    for digits, base in ((match[1], 16), (match[2], 16), (match[3], 16), (match[4], 8)):
        if digits:
            return chr(min(int(digits, base), 0x10FFFF))
    return match[5]


def command_words(command: str, *, powershell: bool) -> list[tuple[str, list[str]]]:
    """The command's parts, each as (what came before it: "|" for a pipe, "{" for a block's edge, its words), quotes
    and escapes read."""
    text = command.translate(_QUOTES) if powershell else command
    escape = "`" if powershell else "\\"
    parts: list[tuple[str, list[str]]] = [("", [])]
    inner: list[tuple[str, list[str]]] = []
    word: list[str] | None = None

    def end_word() -> None:
        nonlocal word
        if word is not None:
            parts[-1][1].append("".join(word))
        word = None

    i, end = 0, len(text)
    while i < end:
        char = text[i]
        if char == escape and i + 1 < end:
            if text[i + 1] != "\n":
                word = word or []
                word.append(text[i + 1] if powershell else text[i + 1].translate(_PLAIN))
            i += 2
            continue
        if char in "'\"":
            body, i = _quoted(text, i, char, escape, powershell)
            word = word or []
            if not powershell and word and word[-1] == "$":
                word.pop()  # sh's $'…' and $"…"
                if char == "'":
                    body = _ANSI_ESCAPE.sub(_ansi, body)
            if char == '"' and ("$(" in body or (not powershell and "`" in body)):
                inner += command_words(body, powershell=powershell)  # What it runs inside the quotes.
            word.append(body if powershell else body.translate(_PLAIN))
            continue
        i += 1
        if char in " \t\r<>" or (powershell and char == ","):
            end_word()
        elif char in "\n;&|()" or char == ("{" if powershell else "`") or (powershell and char == "}"):
            end_word()
            piped = char == "|" and text[i:i + 1] != "|" and text[max(i - 2, 0):i - 1] != "|"
            parts.append(("|" if piped else "{" if char in "{}" else "", []))
        else:
            word = word or []
            word.append(char)
    end_word()
    return [part for part in (*parts, *inner) if part[1]]


def _quoted(text: str, start: int, quote: str, escape: str, powershell: bool) -> tuple[str, int]:
    """The text between quotes that open at *start*, and where what follows them begins."""
    body: list[str] = []
    ansi = not powershell and quote == "'" and text[max(start - 1, 0):start] == "$"
    i = start + 1
    while i < len(text):
        char = text[i]
        if char == quote:
            if powershell and text[i + 1:i + 2] == quote:
                body.append(quote)
                i += 2
                continue
            return "".join(body), i + 1
        if ansi and char == "\\":
            body.append(text[i:i + 2])
            i += 2
            continue
        if char == escape and quote == '"' and i + 1 < len(text) and (powershell or text[i + 1] in '$`"\\\n'):
            body.append("" if text[i + 1] == "\n" else text[i + 1])
            i += 2
            continue
        body.append(char)
        i += 1
    return "".join(body), i


def _without_braces(word: str) -> list[str]:
    """sh's ``{a,b}`` written out; a range such as ``{a..e}`` becomes a wildcard."""
    waiting, found = [word], []
    while waiting:
        if len(waiting) + len(found) > _MAX_BRACES:
            raise _TooMuch
        text = waiting.pop()
        choices = _first_braces(text)
        if choices is None:
            found.append(text)
        else:
            waiting += choices
    return found


def _first_braces(word: str) -> list[str] | None:
    """*word* with its first brace group written out, once for each choice; None without one."""
    start = word.find("{")
    while start >= 0:
        depth, commas = 0, [start]
        for i in range(start, len(word)):
            if word[i] == "{":
                depth += 1
            elif word[i] == "," and depth == 1:
                commas.append(i)
            elif word[i] == "}":
                depth -= 1
                if depth == 0:
                    choices = [word[a + 1:b] for a, b in zip(commas, [*commas[1:], i])]
                    if len(choices) > 1:
                        return [word[:start] + choice + word[i + 1:] for choice in choices]
                    if ".." in choices[0]:
                        return [word[:start] + "*" + word[i + 1:]]
                    break
        start = word.find("{", start + 1)
    return None


def usual_path(path: str) -> str:
    """*path* by its drive letter when it is written as a device or through this computer's own share of the drive:
    ``\\\\?\\D:\\x`` and ``\\\\localhost\\D$\\x`` are ``D:/x``."""
    if path[:1] not in {"/", "\\"}:
        return path
    path = _DEVICE_SHARE.sub("//", path, count=1) if _DEVICE_SHARE.match(path) else path
    if device := _DEVICE.match(path):
        rest = path[device.end():]
        return (rest if len(rest) > 2 else rest + "/") if _DRIVE.match(rest) else path
    share = _own_share(path)
    drive = _SHARED_DRIVE.match(share) if share else None
    return f"{drive[1]}:/{share[drive.end():]}" if share and drive else path


def _own_share(path: str) -> str | None:
    """What follows this computer's own name in a network path; None for any other path."""
    named = re.match(r"[\\/]{1,2}([^\\/]+)[\\/]+", path)
    own = {"localhost", "::1", "[::1]", (os.environ.get("COMPUTERNAME") or "localhost").lower()}
    if named and (named[1].lower() in own or re.fullmatch(r"127(?:\.\d+){3}", named[1])):
        return path[named.end():]
    return None


def unusual_path(path: str) -> bool:
    """Whether *path* is on this computer by a name that doesn't say where: a volume's own, or a share's."""
    path = usual_path(path)
    return re.match(r"[\\/]{2}", path) is not None and (_DEVICE.match(path) or _own_share(path)) is not None


def _on_another_computer(path: str) -> bool:
    """A folder that looking at would connect to."""
    if path.startswith(("//", "\\\\")) and not re.match(r"[\\/]{2}[?.][\\/][A-Za-z]:", path):
        return True
    drive = _DRIVE.match(path)
    if drive is None or os.name != "nt":
        return False
    import ctypes

    return ctypes.windll.kernel32.GetDriveTypeW(f"{drive[1]}\\") == 4  # DRIVE_REMOTE


def _text(path: str) -> str:
    return re.sub(r"/+", "/", path.lower().replace("\\", "/"))


def _pattern(part: str) -> re.Pattern[str]:
    """One part of a path as sh and PowerShell match it. ``[…]`` counts as anything: the two read it differently."""
    part = re.sub(r"\*+", "*", re.sub(r"\[.*\]", "*", part.lower()))
    return re.compile("".join(
        ".*" if char == "*" else "." if char == "?" else re.escape(char.translate(_AS_WRITTEN))
        for char in part), re.DOTALL)


class CommandPaths:
    """*folders* are the private folders by their real paths, lower case and with ``/``; *is_private* says whether a
    real path is in a private part of one (an agent's own workspace or a shared part of it isn't)."""

    def __init__(self, folders: list[str], is_private: Callable[[str], bool], *, powershell: bool) -> None:
        self.folders, self.is_private, self.powershell = folders, is_private, powershell
        self.names, self.steps, self.unsure = 0, 0, False
        self._identities: dict[tuple[int, int], str] | None = None

    def reach(self, command: str, cwd: str | os.PathLike[str] | None) -> Reach:
        """Whether a path in *command*, run in *cwd*, leads to a private folder. Without a *cwd*, only the paths that
        don't count from one are followed."""
        try:
            if self._leads_there(command, cwd):
                return Reach.YES
        except _TooMuch:
            return Reach.UNSURE
        return Reach.UNSURE if self.unsure else Reach.NO

    def _leads_there(self, command: str, cwd: str | os.PathLike[str] | None) -> bool:
        places: list[str] = []
        if cwd is not None:
            start = os.path.abspath(os.path.expanduser(str(cwd)))
            places = list(dict.fromkeys(self._place(Path(path)) for path in (start, os.path.realpath(start))))
        # PowerShell: what a listing earlier in this pipeline lists, and whether also what lies within its folders.
        listed: list[str] = []
        within = False
        for before, words in command_words(command, powershell=self.powershell):
            name = words[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
            options = [word for word in words[1:] if word.startswith("-")]
            named = [word for word in words[1:] if not word.startswith("-")]
            if name in _FOLDER_CHANGES:
                targets = [word for word in named if word.lower() != "/d"] or ["~"]
                for path in self._paths(targets[0]):
                    reached, ends = self._follow(path, places)
                    if reached is Reach.YES:
                        return True
                    self.unsure = self.unsure or reached is Reach.UNSURE
                    places = list(dict.fromkeys(places + ends))
                if len(places) > _MAX_PLACES:
                    raise _TooMuch
                continue
            ends = []
            beside = False  # A pattern takes a private folder in along with what is beside it.
            for index, word in enumerate(words):
                for path in self._paths(word):
                    if index == 0 and "/" not in path:
                        continue  # The program's name, found on PATH.
                    reached, found = self._follow(path, places)
                    if reached is Reach.YES:
                        return True
                    beside = beside or reached is Reach.UNSURE
                    if index:
                        ends += found
            lists = self.powershell and name in _LISTINGS
            recursive = lists and any(re.match(r"-(r|s$|s:|d)", option.lower())  # -Recurse, its -s, -Depth
                                      and not option.lower().startswith("-di") for option in options)
            if beside and (recursive if lists else not self._only_names(name, options)):
                self.unsure = True
            if not before:
                listed, within = [], False
            if name in _CONTENT_READERS and within:
                self._reads_beneath(listed, hidden=True)
            if self._searches_beneath(name, options, named):
                hidden = name not in {"rg", "ag"} or any(
                    option in {"--hidden", "--unrestricted"} or re.match(r"-[a-zA-Z]*[u.]", option)
                    for option in options)
                self._reads_beneath(ends + (places if len(named) < 2 else []), hidden=hidden)
            if lists:
                within = recursive or bool(listed)  # A second listing goes into the folders the first one found.
                listed = ends if named else listed or places
        return False

    def _only_names(self, name: str, options: list[str]) -> bool:
        """sh's ``ls -d`` shows the names a pattern matches, and nothing within the folders among them."""
        return not self.powershell and name == "ls" and any(
            option == "--directory" or re.match(r"-[a-zA-Z]*d", option) for option in options) and not any(
            option == "--recursive" or re.match(r"-[a-zA-Z]*R", option) for option in options)

    @staticmethod
    def _searches_beneath(name: str, options: list[str], named: list[str]) -> bool:
        """A read-only program that shows what the files beneath a folder hold."""
        if name == "grep":
            return any(re.match(r"-[a-zA-Z]*[rR]|--r|--d.*recurse", option) for option in options) or "recurse" in named
        return name in {"rg", "ag"} or (name == "git" and "--no-index" in options)

    def _reads_beneath(self, folders: list[str], *, hidden: bool) -> None:
        """Every file beneath *folders* is read: whether one is private can't be said when a private folder is there."""
        if any(self._holds_private(folder, hidden=hidden) for folder in folders):
            self.unsure = True

    def _holds_private(self, folder: str, *, hidden: bool) -> bool:
        """Whether *folder* is private or a private folder lies beneath it, with *hidden* also within hidden folders."""
        above = _text(folder).rstrip("/") + "/"
        return self.is_private(folder) or any(
            private.startswith(above) and (hidden or "/." not in "/" + private[len(above):])
            for private in self.folders)

    def _paths(self, word: str) -> Iterator[str]:
        """The paths a word may give: itself, or an option's value."""
        values = [word[2:] if word.startswith("-") else word]
        if "=" in word:
            values += [word.split("=", 1)[1], word.rsplit("=", 1)[1]]
        if word.startswith("-") and ":" in word:
            values.append(word.split(":", 1)[1])
        for value in dict.fromkeys(values):
            for path in [value] if self.powershell else _without_braces(value):
                if self.powershell:
                    path = _PROVIDER.sub("", path.replace("\\", "/"))
                path = usual_path(path)
                if path and "\0" not in path:
                    yield path

    def _follow(self, path: str, places: list[str]) -> tuple[Reach, list[str]]:
        """Whether *path* leads to a private folder from one of *places*, and the folders it leads to. ``UNSURE``: it
        ends in a pattern that takes the folder in along with what is beside it."""
        home = _HOME.match(path)
        if home:
            path = str(Path.home()).replace("\\", "/") + path[home.end():]
        elif path.startswith("~") and not self.powershell:
            path = os.path.expanduser(path)  # ~name
        if _on_another_computer(path) and not any(_text(path)[:2] == folder[:2] for folder in self.folders):
            return Reach.NO, []
        drive = _DRIVE.match(path)
        rest = path[drive.end():] if drive else path
        if path.startswith("/") or (drive and drive[2]):
            if drive or places:
                starts = [(drive[1] if drive else os.path.splitdrive(places[0])[0]) + "/"]
            else:  # Which drive it is on isn't known: each one with a folder to look for (none has a letter off Windows).
                starts = sorted({(folder[:2] if folder[1:2] == ":" else "") + "/" for folder in self.folders})
        else:
            starts = places
        if not ("/" in path or path in {".", ".."} or _WILDCARD.search(path)):
            starts = [start for start in starts
                      if os.path.lexists(os.path.join(start, rest.translate(_AS_WRITTEN)))]
        parts = [part for part in rest.split("/") if part not in {"", "."}]
        # PowerShell reads "link/.." as the folder the link is in, sh as the folder above where it leads.
        kept: list[str] = []
        for part in parts:
            if part == ".." and kept and kept[-1] != "..":
                kept.pop()
            else:
                kept.append(part)
        ends: list[str] = []
        most = Reach.NO
        for start in starts:
            for reading in [parts] if kept == parts else [parts, kept]:
                reached, found = self._walk(start, reading)
                if reached is Reach.YES:
                    return reached, []
                most = max(most, reached)
                ends += found
        return most, list(dict.fromkeys(ends))

    def _walk(self, start: str, parts: list[str]) -> tuple[Reach, list[str]]:
        reached = [start]
        beside = matched = False
        for index, part in enumerate(parts):
            last = index == len(parts) - 1
            pattern = _pattern(part) if _WILDCARD.search(part) else None
            following: dict[str, None] = {}
            for folder in reached:
                if part == "..":
                    following[os.path.dirname(folder)] = None
                elif pattern is None:
                    path = os.path.join(folder, part.translate(_AS_WRITTEN))
                    # Beyond a pattern, sh and PowerShell go on only to what is there.
                    child = self._entered(path) if not matched or self._is_there(path) else None
                    if child is not None:
                        following[child] = None
                else:
                    # sh's "**" may go deeper than the folders looked at here; PowerShell's is "*".
                    deep = part == "**" and not self.powershell and self._holds_private(folder, hidden=False)
                    if deep and not last:
                        self.unsure = True
                    matches = dict(self._matching(folder, part, pattern))
                    if last:
                        private = [path for path in matches if self.is_private(path)]
                        if private and (len(private) == len(matches) or self.is_private(folder)):
                            return Reach.YES, []
                        beside = beside or deep or bool(private)
                    following.update((path, None) for path, leads_on in matches.items() if leads_on)
                    if part == "**":
                        following[folder] = None
                    if part.startswith(".") and not self.powershell and pattern.fullmatch(".."):
                        following[os.path.dirname(folder)] = None  # An older sh's ".*" is ".." too.
            matched = matched or pattern is not None
            reached = list(following)
        if parts and _WILDCARD.search(parts[-1]):
            return Reach.UNSURE if beside else Reach.NO, reached
        return Reach.YES if any(self.is_private(path) for path in reached) else Reach.NO, reached

    def _is_there(self, path: str) -> bool:
        self._step()
        try:
            os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            return False
        except (OSError, ValueError):
            self.unsure = True
        return True

    def _matching(self, folder: str, part: str, pattern: re.Pattern[str]) -> Iterator[tuple[str, bool]]:
        """What *part* matches in *folder*, links followed, and whether a path can go on from it: not from a file."""
        self._step()
        dotted = part.startswith(".")
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    self.names += 1
                    if self.names > MAX_NAMES:
                        raise _TooMuch
                    if not pattern.fullmatch(entry.name.lower()):
                        continue
                    if entry.name.startswith(".") and not (dotted or self.powershell):
                        continue  # sh's "*" leaves out hidden names.
                    if entry.is_symlink() or entry.is_junction():
                        child = self._entered(entry.path)
                        yield (entry.path, False) if child is None else (child, True)
                    elif entry.is_dir(follow_symlinks=False):
                        yield self._own_name(entry.path), True
                    else:
                        yield entry.path, False
        except (FileNotFoundError, NotADirectoryError):
            return
        except OSError:
            self.unsure = True

    def _entered(self, path: str) -> str | None:
        """*path*, a link or Windows's short or padded name replaced by the real path; None for a link to another
        computer."""
        self._step()
        name = os.path.basename(path)
        try:
            if os.path.islink(path) or os.path.isjunction(path):
                if _on_another_computer(os.readlink(path)):
                    return None
            elif os.name != "nt" or not ("~" in name or name.endswith((".", " "))):
                return self._own_name(path)
            return self._own_name(os.path.realpath(path))
        except (OSError, ValueError):
            return path

    def _place(self, path: Path) -> str:
        place = path.anchor
        for part in path.parts[1:]:
            place = self._own_name(os.path.join(place, part))
        return place

    def _own_name(self, path: str) -> str:
        """A private folder by its own path, when *path* is another real path to it: macOS's /System/Volumes/Data, or a
        folder mounted twice."""
        if self._identities is None:
            self._identities = {}
            for folder in private_data_dirs():
                real = os.path.realpath(folder.expanduser())
                try:
                    info = os.stat(real)
                except OSError:
                    continue
                self._identities[info.st_dev, info.st_ino] = real
        try:
            info = os.stat(path)
        except (OSError, ValueError):
            return path
        return self._identities.get((info.st_dev, info.st_ino), path)

    def _step(self) -> None:
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise _TooMuch
