"""What one approval of a shell command may cover for the rest of a chat ("Allow in this chat").

Allowing a command allows later ones of the same kind in the same folder. The kind is what the command does:

* ``run_command``: runs a program or makes a new file. What a program does (a test run, a script) isn't read here,
  and the card says so.
* ``change_files``: replaces, empties, edits, adds to, moves or renames a file that is there.
* an install, network use, a commit or starting a server, as :mod:`row_bot.developer.runtime` names them.

A command that does two of these needs both. One that deletes, publishes, changes the computer itself, reaches outside
the folder, or can't be read is never covered: it asks each time. When it can't be told whether a file is there,
writing it counts as changing it.

Words are read as the shell reads them, by the reader of :mod:`row_bot.tools.workspace_delete`: quotes, variables,
where a ``cd`` leads, wildcards, links, chains and commands given to another shell. Nothing here runs anything, and
nothing it says lets a command run that asked before: it only takes away from what an earlier yes covers.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from row_bot.data_paths import sandbox_files
from row_bot.tools.command_paths import _AS_WRITTEN, _WILDCARD, Reach, _on_another_computer, command_words, unusual_path
from row_bot.tools.command_text import AND, ENTERS, LEAVES, OR, RUNS, UNREAD, read_text
from row_bot.tools.reading_commands import FISH, POWERSHELL, SH, Word, _git_reads, _only_reads, shells_here
from row_bot.tools.workspace_delete import (_CODE_RUNNERS, _DELETERS, _FOLDER_CHANGES, _LISTINGS, _LOST, _MAX_DEPTH,
                                            _MOVERS, _POWERSHELLS, _PRINTERS, _SHELLS, _Deletes, _git_words,
                                            _inner_command, _loops, _moves, _past_keywords, _program, _text,
                                            _unwrapped)

logger = logging.getLogger(__name__)

RUNS_PROGRAMS, CHANGES_FILES = "run_command", "change_files"
_OWN_KINDS = ("run_install", "run_network", "git_commit", "start_server")
_ALWAYS_ASK = frozenset({"delete", "git_push", "git_pr"})

_NOWHERE = frozenset({"$null", "nul", "/dev/null", "/dev/stdout", "/dev/stderr", "/dev/stdin", "/dev/tty", "-"})
# The shell's own words, and commands that change no file by what they are given.
_NOTHING = frozenset({
    "", ":", "true", "false", "exit", "return", "break", "continue", "throw", "try", "finally", "catch", "begin",
    "process", "end", "function", "param", "fi", "done", "esac", "case", "in", "for", "foreach", "foreach-object", "%",
    "where-object", "where", "?", "switch", "set", "export", "local", "readonly", "declare", "unset", "shift", "read",
    "wait", "sleep", "start-sleep", "[", "[[", "test", "test-path", "get-date", "popd", "pop-location",
    "select-object", "select", "sort-object", "measure-object", "measure", "group-object", "group", "format-table",
    "ft", "format-list", "fl", "out-string", "out-null", "out-host", "out-default", "convertto-json",
    "convertfrom-json", "convertto-csv", "convertfrom-csv", "join-path", "split-path", "resolve-path", "get-filehash",
    "compare-object", "diff", "cmp", "basename", "dirname", "realpath", "seq", "tr", "cut", "alias",
    "set-alias", "new-alias", "sal", "nal", "set-strictmode", "chcp", "clear", "cls", "tput",
})
_PRINTS = _PRINTERS | {"write-host", "write-error", "write-warning", "write-verbose", "write-information"}
# Programs that change the computer itself, or something of it that isn't a file in the folder.
_COMPUTER = frozenset({
    "sudo", "doas", "su", "runas", "gsudo", "pkexec", "reg", "regedit", "regedt32", "setx", "schtasks", "at", "sc",
    "net", "netsh", "shutdown", "restart-computer", "stop-computer", "rename-computer", "systemctl", "service",
    "launchctl", "crontab", "defaults", "dscl", "bcdedit", "diskpart", "diskutil", "format", "mount", "umount",
    "takeown", "wmic", "wsl", "taskkill", "kill", "killall", "pkill", "stop-process", "spps", "set-service",
    "new-service", "stop-service", "start-service", "restart-service", "set-executionpolicy", "set-date",
    "register-scheduledtask", "set-acl", "osascript", "set-mppreference", "add-mppreference", "set-itemproperty", "sp",
    "new-itemproperty", "clear-itemproperty", "invoke-command", "icm", "clear-recyclebin", "format-volume", "vssadmin",
    "fsutil", "cipher", "powercfg", "dism", "msiexec", "wevtutil",
})
# Programs that run a command they are given as text, or one this reader doesn't follow.
_GIVEN_TO_RUN = frozenset({"watch", "parallel", "script", "flock", "chroot", "unshare", "setsid", "entr", "expect",
                           "batch", "screen", "tmux", "fakeroot", "busybox", "toybox", "trap", "coproc", "nu", "xonsh",
                           "forfiles", "conhost", "pcalua", "rundll32", "mshta", "bitsadmin", "certutil", "esentutl"})
# Programs that act on another computer, or in an account of the person's there.
_ELSEWHERE = frozenset({
    "ssh", "scp", "sftp", "ftp", "telnet", "nc", "ncat", "aws", "az", "gcloud", "gsutil", "kubectl", "helm",
    "terraform", "pulumi", "ansible", "ansible-playbook", "heroku", "vercel", "netlify", "firebase", "fly", "flyctl",
    "wrangler", "twine", "enter-pssession", "new-pssession",
})
_PACKAGERS = frozenset({"npm", "pnpm", "yarn", "bun", "cargo", "poetry", "uv", "gem", "hatch", "flit"})
_GH_READS = frozenset({"view", "list", "status", "diff", "checks", "watch"})
_NETWORK = frozenset({"curl", "wget", "invoke-webrequest", "iwr", "invoke-restmethod", "irm", "start-bitstransfer"})
# Windows' programs that take options such as "/s", which are no paths.
_SLASH_OPTIONS = frozenset({
    "robocopy", "xcopy", "copy", "move", "dir", "type", "findstr", "find", "where", "tasklist", "msbuild", "attrib",
    "icacls", "tree", "sort", "more", "fc", "comp", "cl", "link", "csc", "cmd", "set", "start", "mklink", "chcp",
    "timeout", "choice", "ipconfig", "systeminfo", "expand",
})
_COPIERS = frozenset({"cp", "copy", "copy-item", "cpi", "xcopy", "robocopy", "rsync", "ditto", "install", "ln",
                      "mklink"})
# PowerShell's commands that write a file, and "tee".
_WRITERS = frozenset({
    "set-content", "add-content", "ac", "clear-content", "clc", "out-file", "tee-object", "tee", "export-csv",
    "epcsv", "export-clixml", "new-item", "ni", "compress-archive", "start-transcript", "set-item", "si", "clear-item",
    "cli",
})
_PS_TO = ("-path", "-literalpath", "-pspath", "-lp", "-filepath", "-destinationpath", "-outfile", "-destination")
_PS_TAKES = ("-value", "-encoding", "-delimiter", "-width", "-inputobject", "-stream", "-itemtype", "-type", "-name",
             "-compressionlevel", "-depth", "-filter", "-include", "-exclude", "-variable", "-erroraction", "-ea",
             "-credential", "-target")
_EDITORS = frozenset({"truncate", "patch", "ed", "ex", "vi", "vim", "nvim", "nano", "emacs", "gzip", "gunzip", "bzip2",
                      "bunzip2", "xz", "unxz", "zstd", "unzstd", "dos2unix", "unix2dos", "sponge", "split", "csplit",
                      "expand", "extrac32", "replace", "cpio", "pax", "unrar", "unar"})
_PACKERS = frozenset({"tar", "bsdtar", "unzip", "zip", "7z", "7za", "7zz", "expand-archive", "sort", "uniq", "dd"})
_GNU = frozenset({"sed", "cp", "mv", "tee", "truncate", "dd", "sort", "install", "ln", "tar", "find", "rm", "rmdir",
                  "unlink", "shred", "split", "csplit", "uniq", "xargs", "touch"})
_SEARCHERS = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "findstr", "select-string", "sls", "sed", "jq"})
# A search told its patterns by an option, or that searches none.
_NO_PATTERN = re.compile(r"-[a-zA-Z]*[ef]|--(?:regexp|file|files|expression)\b|/[cg]:")
_TEXT_OPTIONS = {
    "git": r"-[a-z]*m|--message", "find": r"-i?(?:name|path|regex|wholename)", "gh": r"-b|--body|-t|--title",
    "select-string": r"-pattern", "sls": r"-pattern", "set-content": r"-v\w*", "add-content": r"-v\w*",
    "ac": r"-v\w*", "new-item": r"-v\w*", "ni": r"-v\w*",
}
_AWKS = frozenset({"awk", "gawk", "mawk", "nawk"})
# One step of a sed script that only prints, leaves out or replaces in what it shows.
_SED_STEP = re.compile(r"(?:[\d,$!]*|/[^/]*/!?|/[^/]*/,/[^/]*/)(?:[pdq=]|"
                       r"s([/|#,:@!%])(?:(?!\1).|\\.)*\1(?:(?!\1).|\\.)*\1[gpiI\d]*)\s*(?:;\s*|$)", re.S)
_AWK_WRITES = re.compile(r"\bprintf?\b[^;}\n]*[>|]|\bsystem\s*\(|\|\s*&?\s*getline")
# .NET calls that only work out a value.
_VALUE_CALL = re.compile(r"\.(?:trim|trimstart|trimend|split|tostring|toupper|tolower|substring|startswith|endswith|"
                         r"contains|indexof|padleft|padright|add(?:days|hours|minutes|seconds)|gettype)\$__row_bot_",
                         re.IGNORECASE)
_VALUE_TYPE = re.compile(r"\[(?:system\.)?(?:math|datetime|string|int|int32|int64|double|guid|timespan|version|char|"
                         r"regex|convert)\]", re.IGNORECASE)
# PowerShell running what a variable or an expression holds.
_PS_CALLS = re.compile(r"(?:^|[\s;|{(=])[&.]\s*[$(\[]")
_PS_STORE = re.compile(r"(?:registry|hk\w+|cert|wsman)::?", re.IGNORECASE)
_PS_NO_FILE = re.compile(r"(?:env|variable|function|alias):", re.IGNORECASE)
_PS_NO_PATH = re.compile(_PS_NO_FILE.pattern + r"|(?:-\w+:)?\$(?:true|false|null)$", re.IGNORECASE)
_CODE_TEXT = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"")
_CODE_PLACE = re.compile(r"/[\w.]|~|\\\\|//|[A-Za-z]:[\\/]|\.\.(?:[\\/]|$)")

# Git's commands that change no file in the folder; any other may, an alias of the person's too.
_GIT_KEEPS = frozenset({
    "add", "stage", "fetch", "init", "clone", "tag", "branch", "config", "remote", "notes", "worktree", "gc",
    "maintenance", "archive", "bundle", "format-patch", "help", "version", "status", "log", "diff", "show", "blame",
    "annotate", "grep", "ls-files", "ls-remote", "ls-tree", "cat-file", "rev-parse", "rev-list", "describe",
    "shortlog", "reflog", "count-objects", "fsck", "var", "for-each-ref", "merge-base", "check-ignore", "check-attr",
    "whatchanged", "cherry", "range-diff", "difftool", "name-rev", "symbolic-ref", "show-ref", "update-index",
    "update-ref", "write-tree", "commit-tree", "hash-object", "diff-tree", "diff-index", "diff-files", "verify-commit",
    "verify-tag", "repack", "prune-packed", "pack-refs", "interpret-trailers", "stripspace", "mailinfo",
})


class _Effects(_Deletes):
    """What a command does to files, told by the words it runs. *root* is the folder the chat works in; in a
    *container*, which works on a copy, no path leads out of it. *given*: the environment variables it gets."""

    def __init__(self, root: str, *, powershell: bool, container: bool = False,
                 given: Mapping[str, str] | None = None) -> None:
        super().__init__({}, powershell=powershell)
        self.given = {name.lower(): value for name, value in (given or {}).items()}
        self.root, self.container = root, container
        self.root_key = _text(root)
        self.kinds: set[str] = set()
        # Never covered by an earlier yes: it leads out, deletes, publishes or can't be read.
        self.each_time = False
        self.each_known = False  # Whether what a loop goes through was listed in the folder.

    # Where a path leads.

    def _environment(self, name: str) -> str:
        if self.container or name.lower() in self.given:
            return self.given[name.lower()]
        return super()._environment(name)

    def _protected(self, path: str) -> bool:
        return not self.moving and self._outside(path)

    def _outside(self, path: str) -> bool:
        key = _text(path)
        return not self.container and key != self.root_key and not key.startswith(self.root_key + "/") and (
            not sandbox_files(path))

    def _entered(self, path: str) -> str | None:
        found = super()._entered(path)
        if found is None:
            self.each_time = True  # A link to another computer.
        return found

    def _goes_to(self, words: list[str], places: list[str]) -> list[str]:
        if self.container:
            named = [word for word in words[1:] if not word.startswith("-")]
            read = self._expanded(named[0], places) if named else None
            if read is None or read.startswith(("/", "~")):  # The container's own path.
                inside = re.fullmatch(r"/workspace(?:/(.*))?", read or "", re.S)
                return [os.path.join(self.root, inside[1] or "")] if inside and ".." not in read else [_LOST]
        return super()._goes_to(words, places)

    def _reach(self, word: str, places: list[str], *, named: bool = True, strict: bool = True,
               slashes: bool = False) -> None:
        """Ask each time when *word* leads out of the folder. *named*: it isn't the program's own name. *strict*: a
        word that can't be read counts too. *slashes*: "/x" may be an option."""
        if word.lower() in _NOWHERE or self.container or (self.powershell and _PS_NO_PATH.match(word)):
            return
        if self._is_each(word):
            self.each_time = self.each_time or (strict and not self.each_known)
            return
        read = self._expanded(word, places)
        if read is None:
            self.each_time = self.each_time or strict
            return
        if _PS_STORE.match(read) or re.match(r"file:", read, re.IGNORECASE):
            self.each_time = True
            return
        known = [place for place in places if place != _LOST]
        for path in self._paths(read):
            plain = path.translate(_AS_WRITTEN)
            if (not named and "/" not in plain and "\\" not in plain) or plain.lower() in _NOWHERE:
                continue
            drive = re.match(r"([A-Za-z]:)(?![\\/])", plain) if self.backslashes else None
            if (_on_another_computer(plain) or unusual_path(plain) or plain.startswith(("//", "\\\\"))
                    or (drive and not self.root_key.startswith(drive[1].lower()))):
                self.each_time = True
                return
            if slashes and re.fullmatch(r"/[\w?-]+(?::[^/]*)?", plain) and not os.path.lexists(plain):
                continue
            reached, _ends = self._follow(path, known)
            if reached is not Reach.NO or self.unsure:
                self.each_time = True
                return

    def _files(self, word: str, places: list[str]) -> list[str] | None:
        """Where a file named *word* would be; None when that can't be told."""
        read = None if self._is_each(word) or _LOST in places else self._expanded(word, places)
        if read is None:
            return None
        found = []
        for path in self._paths(read):
            if _WILDCARD.search(path):
                return None
            path = path.translate(_AS_WRITTEN)
            if self.container and path.startswith(("/", "~")):
                inside = re.fullmatch(r"/workspace(?:/(.*))?", path, re.S)
                if inside is None:
                    return None
                found.append(os.path.join(self.root, inside[1] or ""))
                continue
            found += [os.path.join(place, os.path.expanduser(path)) for place in places]
        return found

    def _writes(self, word: str, places: list[str]) -> None:
        """The command writes the file *word*: a change when it is there, or when that can't be told."""
        if word.lower() in _NOWHERE or (self.powershell and _PS_NO_FILE.match(word)):
            return
        self._reach(word, places)
        files = self._files(word, places)
        # A name with ":" is another part of a file that is there.
        there = files is None or any(os.path.lexists(file) or ":" in os.path.splitdrive(file)[1] for file in files)
        self.kinds.add(CHANGES_FILES if there else RUNS_PROGRAMS)

    def _writes_into(self, word: str, places: list[str], names: list[str] | None = None) -> None:
        """The command writes into the folder *word*, or the file: *names* when they are known. A new folder holds
        nothing to change."""
        self._reach(word, places)
        folders = self._files(word, places)
        if folders is None or (names is None and any(os.path.lexists(folder) for folder in folders)):
            self.kinds.add(CHANGES_FILES)
            return
        for folder in folders:
            if not os.path.isdir(folder):
                self.kinds.add(CHANGES_FILES if os.path.lexists(folder) else RUNS_PROGRAMS)
                continue
            for name in names or []:
                read = None if self._is_each(name) else self._expanded(name, places)
                base = re.split(r"[\\/]", (read or "*").translate(_AS_WRITTEN).rstrip("\\/"))[-1]
                unknown = base in {"", ".", ".."} or _WILDCARD.search(read or "*") is not None
                self.kinds.add(CHANGES_FILES if unknown or os.path.lexists(os.path.join(folder, base))
                               else RUNS_PROGRAMS)

    # Reading the line.

    def read(self, command: str, cwd: str) -> None:
        places = [self._place(Path(os.path.realpath(cwd)))]
        if self._outside(places[0]):
            self.each_time = True
            return
        try:
            self._in(command, places, self.powershell, 0)
        except Exception:  # The limit on what one command may look at, or a folder that can't be listed.
            logger.debug("Could not read what a command does", exc_info=True)
            self.each_time = True
        self.each_time = self.each_time or self.unsure

    def _in(self, command: str, places: list[str], powershell: bool, depth: int) -> str:
        if depth > _MAX_DEPTH:
            self.each_time = True
            return ""
        self.powershell = powershell
        if powershell and _PS_CALLS.search(command):
            self.each_time = True
        sent: list[str] = []
        given = command
        command, inners = read_text(command, powershell=powershell, sent=sent)
        around: list[list[str]] = []
        left: list[list[str]] = []
        been = list(places)  # Every folder it is ever in: where what it sends to a file may land.
        lists = False  # Whether a listing of the folder feeds this part of a pipe.
        printed = ""
        for before, words in command_words(command, powershell=powershell):
            if words[0] in {ENTERS, LEAVES, AND, OR}:
                if words[0] == ENTERS:
                    around.append(places)
                elif words[0] == LEAVES:
                    places = around.pop() if around else places
                elif words[0] == AND and self.missing:
                    places = self.missing
                if words[0] != OR:
                    self.missing = None
                been = list(dict.fromkeys([*been, *places]))
                continue
            for number in dict.fromkeys(RUNS.findall(" ".join(words))):
                kind, text = inners[int(number)]
                if kind == "code":
                    self._code(text, places)
                elif text:
                    self._in(text, places, powershell, depth + 1)
                    self.powershell = powershell
                if kind == "code" or not text:  # Text given to a program, not a word of its own.
                    words = [word for word in words if word.strip("${}") != f"__row_bot_run_{number}__"]
            words = _past_keywords(words)
            if not words:
                continue
            if before not in {"|", "{"}:
                lists = False
            if _loops(words):  # PowerShell's foreach ($each in …)
                each, words = words[0].lower(), words[2:]
                self.variables.pop(each[1:], None)
                listing = _program(words[0]) in _LISTINGS
                self.each = each
                self.each_known = listing or all(self._expanded(word, places) is not None for word in words)
                for word in words[listing:]:
                    self._reach(word, places)
                continue
            if self._sets_variable(words, places):
                for word in words[1:] if len(words) > 1 else words:
                    self._reach(word, places, strict=False)
                    self._calls(word)
                continue
            if words[0] == "function" and "{" in words:  # sh's "function f { …"
                words = _past_keywords(words[words.index("{") + 1:])
                if not words:
                    continue
            whole = words
            words, fed = self._run_by_name(words, places)
            begins = len(whole) - len(words) if whole[len(whole) - len(words):] == words else 0
            for word in whole[:begins]:  # sudo, env, NAME=value…
                if _program(word) in _COMPUTER or (_program(word) in {"npx", "bunx"} and {"-c", "--call"} & set(whole)):
                    self.each_time = True
                self._reach(word, places, named="=" in word)
            if not words:
                continue
            name = _program(words[0])
            if name.startswith("g") and name[1:] in _GNU:  # As Homebrew names them.
                name = name[1:]
            if re.match(r"cmd(?:\.exe)?/", words[0], re.IGNORECASE):
                self.each_time = True  # "cmd/c …"
            if name in {"alias", "set-alias", "new-alias", "sal", "nal"}:
                self._keeps_alias(words)
            if words[0].startswith(("$", "[", "@")) and name not in {"[", "[["}:
                self._expression(words, places)
                continue
            if name in {"foreach-object", "%", "foreach"} and before == "|":
                self.each, self.each_known = "$_", lists
                if len(words) > 1 and re.match(r"delete|moveto|copyto|replace|create|open", words[1], re.IGNORECASE):
                    self.each_time = True  # Calls that on each file.
            if name == "read" and before == "|" and not powershell:
                self.each, self.each_known = f"${words[-1]}", lists
                continue
            if name in _FOLDER_CHANGES or name in {"popd", "pop-location"}:
                if name in {"pushd", "push-location"}:
                    left.append(places)
                if name in {"popd", "pop-location"}:
                    places = left.pop() if left else [_LOST]
                else:
                    for word in words[1:]:
                        if word.lower() != "/d":
                            self._reach(word, places)
                    places = self._goes_to(words, places)
                self.ran = True
                if any(place != _LOST and self._outside(place) for place in places):
                    self.each_time = True
                been = list(dict.fromkeys([*been, *places]))
                continue
            if _LOST in places and name not in _NOTHING | _PRINTS:
                self.each_time = True  # It runs in a folder that can't be told.
            self.ran = self.ran or name not in _PRINTS
            if name in {"mkdir", "md", "new-item", "ni", "git"}:
                self._makes(words, places)
            inner = _inner_command(name, words)
            if inner is None and before == "|" and name in _SHELLS | _POWERSHELLS | {"iex", "invoke-expression"}:
                if printed:
                    inner = printed, name not in _SHELLS
                elif RUNS.search(" ".join(words)) is None:
                    self.each_time = True  # A shell that runs what it is sent.
            if inner is None and name in _SHELLS | _POWERSHELLS and "<<<" in given:
                self.each_time = True
            printed = " ".join(words[1:]) if name in _PRINTERS else ""
            if inner is not None:
                self._reach(words[0], places, named=False)
                if name in _COMPUTER or any(word.lower() == "runas" for word in words) or (
                        re.match(r"\s*[$%(]", inner[0]) and not re.match(r"\s*\$[\w:]+\s*=", inner[0])):
                    self.each_time = True  # Text that is worked out, run as a command.
                self._in(inner[0].translate(_AS_WRITTEN), places, inner[1], depth + 1)
                self.powershell = powershell
                continue
            self._one(name, words, places, fed=fed, lists=lists, piped=before == "|")
            lists = (lists and name in _NOTHING) or name in _LISTINGS | {"fd"} or (
                name == "git" and _git_words(words[1:])[1][:1] in (["ls-files"], ["diff"])) or (
                name in {"grep", "rg"} and any(re.match(r"-[a-zA-Z]*l|--files", word) for word in words[1:]))
        for target in sent:
            self._sent(target, been)
        return ""

    def _sent(self, target: str, places: list[str]) -> None:
        """What ``>`` sends output to, as written."""
        target = re.sub(r"^>{1,2}[ \t]*\|?[ \t]*", "", target)
        if re.match(r"&(?:\d|-)", target):
            return  # 2>&1
        parts = command_words(target, powershell=self.powershell) if target else []
        word = parts[0][1][0] if parts else ""
        if not word or word.endswith("$"):
            self.each_time = True  # A name that is worked out.
            return
        for name in {word, word.rstrip("}")} if word.rstrip("}") else {word}:
            self._writes(name, places)

    def _expression(self, words: list[str], places: list[str]) -> None:
        """A PowerShell value or .NET call; in sh, a program that a variable names."""
        first = words[0]
        if not self.powershell:
            self.each_time = True
            return
        for word in words:
            self._calls(word)
        if len(words) > 1 and re.match(r"[+\-*/]?=", words[1]) and "." in first:
            self.kinds.add(CHANGES_FILES)  # $file.LastWriteTime = …
        for word in words[1:]:
            self._reach(word, places, strict=False)

    def _calls(self, word: str) -> None:
        """A .NET call in a PowerShell word may do anything, to any file."""
        if self.powershell and word.startswith(("$", "[")) and (RUNS.search(word) or UNREAD in word) and (
                "." in word or "::" in word) and not _VALUE_CALL.search(word) and _VALUE_TYPE.match(word) is None:
            self.each_time = True

    def _code(self, text: str, places: list[str]) -> None:
        """Code given to python, node…: a program, whose own places in quotes count."""
        self.kinds.add(RUNS_PROGRAMS)
        for found in _CODE_TEXT.finditer(text.translate(_AS_WRITTEN)):
            place = found[1] or found[2] or ""
            if _CODE_PLACE.match(place) and " " not in place:
                self._reach(place, places, strict=False)

    # What each command does.

    def _one(self, name: str, words: list[str], places: list[str], *, fed: bool = False, lists: bool = False,
             piped: bool = False) -> None:
        if name in _PRINTS:
            return
        if name in _COMPUTER | _ELSEWHERE | _GIVEN_TO_RUN:
            self.each_time = True
            return
        if self.powershell and any(re.fullmatch(r"@[A-Za-z_]\w*", word) for word in words[1:]):
            self.each_time = True  # What it is given is kept in a table.
        takes = name in _MOVERS | _COPIERS | _WRITERS | _EDITORS | _DELETERS
        if fed and not lists:
            self.each_time = True  # What it is given comes from somewhere that isn't read.
        if takes and fed:
            self.kinds.add(CHANGES_FILES)
        if self.powershell and piped and not lists and name in _MOVERS | {"copy-item", "cpi", "copy", "cp"}:
            self.each_time = True
        if self.powershell and any(re.match(r"-(?:computername|cn|session)(?::|$)", word, re.IGNORECASE)
                                   for word in words[1:]):
            self.each_time = True
        texts = self._texts(name, words)
        slashes = self.backslashes and name in _SLASH_OPTIONS
        for index, word in enumerate(words):
            if index not in texts:
                self._reach(word, places, named=index > 0, slashes=slashes)
        if name in _DELETERS:
            self.each_time = True
        elif name == "find" and not (self.backslashes and len(words) > 1 and words[1].startswith("/")):
            self._find(words, places)
        elif name == "git":
            self._git(words, places)
        elif name in _MOVERS | _EDITORS:
            self.kinds.add(CHANGES_FILES)
        elif name in _COPIERS:
            self._copies(name, words, places)
        elif name in _WRITERS:
            self._ps_writes(name, words, places)
        elif name in _PACKERS:
            self._packs(name, words, places)
        elif name == "sed":
            self._sed(words)
        elif name in _NETWORK:
            self._fetches(name, words, places)
        elif name not in _NOTHING and not self._just_reads(words):
            self._runs(name, words, places)

    def _just_reads(self, words: list[str]) -> bool:
        plain = [Word(word.translate(_AS_WRITTEN)) for word in words]
        return _only_reads(plain, POWERSHELL if self.powershell else SH, None, True)

    def _texts(self, name: str, words: list[str]) -> set[int]:
        """Which words are text, code or a pattern, and no path."""
        options = _TEXT_OPTIONS.get(name)
        code = _CODE_RUNNERS.match(name) is not None
        if name in {"new-item", "ni"} and re.search(r"\b(?:symboliclink|junction|hardlink)\b", " ".join(words),
                                                   re.IGNORECASE):
            options = None  # Its value is where the link leads.
        if code:
            options = r"-[a-zA-Z]*[cep]|--eval|--print"
        elif name in _SEARCHERS | _AWKS and options is None:
            options = r"-[a-zA-Z]*e|--regexp|--expression"
        found = {index + 1 for index, word in enumerate(words[:-1]) if index and re.fullmatch(
            options, word, re.IGNORECASE if self.powershell and not code else 0)} if options else set()
        if code:  # A program's own "-c" may name a file.
            return {index for index in found if re.search(r"[\s()'\";=]", words[index])}
        if not found and name in _SEARCHERS | _AWKS and not any(_NO_PATTERN.match(word) for word in words[1:]):
            valued = {index + 1 for index, word in enumerate(words) if name in _AWKS and word in {"-F", "-v"}}
            begins = ("-", "/") if name == "findstr" else "-"
            first = next((index for index, word in enumerate(words)
                          if index and index not in valued and not word.startswith(begins)), 0)
            if not (name in {"select-string", "sls"} and words[1:] and words[1].startswith("-")):
                found = {first, *valued} - {0}
        if name == "find":  # What it runs on each file is read by itself.
            found |= {index for index, word in enumerate(words) if "{}" in word}
        if not found and name in {"set-content", "add-content", "ac"}:  # What they write comes last.
            plain = [index for index, word in enumerate(words) if index and not word.startswith("-")]
            found = set(plain[1:][-1:])
        return found

    def _find(self, words: list[str], places: list[str]) -> None:
        for index, word in enumerate(words):
            if word == "-delete":
                self.each_time = True
            elif word in {"-exec", "-execdir", "-ok", "-okdir"}:
                runs = words[index + 1:]
                runs = runs[:next((at for at, part in enumerate(runs) if part in {";", "+"}), len(runs))]
                runs, _fed = _unwrapped(runs)
                name = _program(runs[0]) if runs else ""
                if not runs or name in _SHELLS | _POWERSHELLS | {"cmd", "find"}:
                    self.each_time = True
                    return
                kept = self.each, self.each_known
                self.each, self.each_known = "{}", True
                self._one(name, runs, places, fed=True, lists=True)
                self.each, self.each_known = kept
            elif word in {"-fprint", "-fprint0", "-fprintf", "-fls"}:
                self._writes(words[index + 1] if index + 1 < len(words) else "*", places)

    def _is_each(self, word: str) -> bool:
        within = self.each == "{}" and "{}" in word.translate(_AS_WRITTEN) and ".." not in word
        return within or super()._is_each(word)

    def _git(self, words: list[str], places: list[str]) -> None:
        _folder, rest = _git_words(words[1:])
        plain = [Word(word.translate(_AS_WRITTEN)) for word in rest]
        if not rest or (len(rest) == len(words) - 1 and _git_reads(plain, None, POWERSHELL if self.powershell else SH)):
            return
        sub, options = rest[0], {word.split("=", 1)[0] for word in rest[1:] if word.startswith("-")}
        letters = "".join(option[1:] for option in options if not option.startswith("--"))
        after = rest[1] if len(rest) > 1 else ""
        dry = "--dry-run" in options or "n" in letters
        for index, word in enumerate(rest[1:], 1):  # diff, log and archive write what they show to a file.
            if word.startswith("--output="):
                self._writes(word.split("=", 1)[1], places)
            elif word in {"-o", "--output"} and sub == "archive" or (sub, word) == ("bundle", "create"):
                self._writes(rest[index + 1] if index + 1 < len(rest) else "*", places)
            elif word.startswith(("-o", "--output-directory")) and sub == "format-patch":
                self.kinds.add(CHANGES_FILES)
        if (sub in {"push", "send-email", "request-pull"} or (sub in {"clean", "rm"} and not dry)
                or (sub in {"branch", "tag"} and ("d" in letters.lower() or "--delete" in options))
                or f"{sub} {after}" in {"stash drop", "stash clear", "worktree remove", "worktree prune",
                                        "reflog expire", "reflog delete", "remote remove", "remote rm"}
                or (sub == "update-ref" and "d" in letters) or (sub == "gc" and "--prune" in options)
                or (sub == "config" and options & {"--global", "--system"})):
            self.each_time = True
        elif sub == "commit":
            self.kinds.add("git_commit")
        elif (sub in _GIT_KEEPS
              or (sub, after) in {("stash", "list"), ("stash", "show"), ("submodule", "status")}
              or (sub == "reset" and not options & {"--hard", "--merge", "--keep"})
              or (sub == "apply" and options & {"--check", "--stat", "--numstat"})
              or (sub in {"checkout", "switch"} and options & {"-b", "-c", "--create", "--orphan"} and "--" not in rest)
              or (sub == "restore" and "--staged" in options and "--worktree" not in options and "W" not in letters)):
            self.kinds.add(RUNS_PROGRAMS)
        else:
            self.kinds.add(CHANGES_FILES)
            if sub not in {"checkout", "switch", "restore", "reset", "stash", "merge", "cherry-pick", "revert", "am",
                           "apply", "mv"}:
                self.kinds.add(RUNS_PROGRAMS)  # It fetches, or runs what it is given.

    def _copies(self, name: str, words: list[str], places: list[str]) -> None:
        options = {word.lower() for word in words[1:]}
        if name in {"robocopy", "xcopy", "rsync"}:
            option = re.compile(r"-.+" if name == "rsync" else r"[/-][A-Za-z][^/\\:]*(:.*)?", re.S)
            named = [word for word in words[1:] if not option.fullmatch(word)]
            if options & {"/mir", "/purge", "/move", "/mov", "--remove-source-files"} or any(
                    word.startswith("--del") for word in options):
                self.each_time = True
            if len(named) < 2 or any(re.match(r"[^/\\]{2,}:", word) for word in named):
                self.each_time = True  # Another computer's folder, or one that isn't named.
                return
            self._writes_into(named[1] if name == "robocopy" else named[-1], places)
            return
        sources, destination = _moves(words)
        if name == "ln":
            self._writes(destination, places)
        elif name == "mklink":
            self.kinds.add(CHANGES_FILES)
        else:
            self._writes_into(destination, places, sources or None)

    def _ps_writes(self, name: str, words: list[str], places: list[str]) -> None:
        """PowerShell's writers, and sh's tee."""
        if name == "tee" and not self.powershell:
            for word in words[1:]:
                if not word.startswith("-"):
                    self._writes(word, places)
            return
        targets: list[str] = []
        named: list[str] = []
        forced, own, valued = False, "", False
        index = 1
        while index < len(words):
            option, colon, value = words[index].partition(":")
            option = option.lower()
            if not re.match(r"-[a-z]", option):
                named.append(words[index])
            else:
                to = len(option) > 2 and any(full.startswith(option) for full in _PS_TO)
                takes = to or option in {"-v", "-n"} or (
                    len(option) > 2 and any(full.startswith(option) for full in _PS_TAKES))
                if takes and not (colon and value):
                    index += 1
                    value = words[index] if index < len(words) else ""
                if to:
                    targets.append(value)
                elif takes and "-name".startswith(option):
                    own = value
                valued = valued or option.startswith("-v")
                forced = forced or (len(option) > 2 and "-force".startswith(option))
            index += 1
        if name in {"new-item", "ni"}:
            for path in targets or named[:1] or ["."]:
                if forced or len(named) > 1:
                    self._writes(f"{path}/{own}" if own else path, places)
                else:
                    self.kinds.add(RUNS_PROGRAMS)  # It never replaces one.
            return
        if name == "compress-archive":  # What it packs comes first.
            given = [*named, *targets]
            targets, named = given[-1:] if len(given) > 1 else [], []
        if name in {"set-content", "add-content", "ac", "set-item", "si"} and named:
            value = named.pop() if not valued and (targets or len(named) > 1) else ""
            if value and targets and not named and re.search(r"\s", value) is None:
                # What it writes, or the second of the files it writes to.
                self._reach(value, places, strict=False)
                if any(map(os.path.lexists, self._files(value, places) or [])):
                    self.kinds.add(CHANGES_FILES)
            targets, named = [*targets, *named], []
        if not targets:
            targets, named = named[:1], named[1:]
        if not targets or named:
            self.kinds.add(CHANGES_FILES)  # A list of files, or one that isn't named here.
        for target in targets:
            self._writes(target, places)

    def _packs(self, name: str, words: list[str], places: list[str]) -> None:
        rest = words[1:]
        named = [word for word in rest if not word.startswith("-")]
        is_tar = name in {"tar", "bsdtar"}
        letters = "".join(word.lstrip("-") for index, word in enumerate(rest)
                          if (word.startswith("-") and not word.startswith("--")) or (index == 0 and is_tar))

        def value(*options: str) -> str:
            return next((rest[index + 1] for index, word in enumerate(rest[:-1]) if word in options
                         or (self.powershell and word.lower() in options)), "")

        if name == "dd":
            for word in rest:
                if word.startswith("of="):
                    self._writes(word[3:], places)
            return
        if name == "sort":
            target = value("-o", "--output") or next((word.split("=", 1)[1] for word in rest
                                                      if word.startswith("--output=")), "")
            if target:
                self._writes(target, places)
            elif any(re.match(r"-[a-zA-Z]*o|/o", word) for word in rest):
                self.kinds.add(CHANGES_FILES)
            return
        if name == "uniq":
            if len(named) > 1:
                self._writes(named[-1], places)
            return
        if "--remove-files" in rest or "-sdel" in rest or (name == "zip" and ("m" in letters or "--move" in rest)):
            self.each_time = True
        if is_tar:
            if "x" in letters or "--extract" in rest:
                self._writes_into(value("-C", "--directory") or ".", places)
            elif "t" not in letters:
                target = next((rest[index + 1] for index, word in enumerate(rest[:-1])
                               if re.fullmatch(r"-?[a-zA-Z]*f", word)), "")
                self._writes(target or "*", places)
        elif name == "unzip":
            if not set(letters) & set("ltZv"):
                self._writes_into(value("-d") or ".", places)
        elif name == "expand-archive":
            self._writes_into(value("-destinationpath") or (named[1] if len(named) > 1 else "."), places)
        elif name == "zip":
            target = named[0] if named else "*"
            self._writes(target if "." in target else f"{target}.zip", places)
        elif named[:1] and named[0] in {"x", "e"}:
            self._writes_into(next((word[2:] for word in rest if word.startswith("-o")), ""), places)
        elif not named or named[0] not in {"l", "t"}:
            self._writes(named[1] if len(named) > 1 else "*", places)

    def _sed(self, words: list[str]) -> None:
        if any(re.match(r"-[a-zA-Z]*i|--in-place", word) for word in words[1:]):
            self.kinds.add(CHANGES_FILES)
        scripts = [words[index].translate(_AS_WRITTEN).strip() for index in self._texts("sed", words)]
        for script in scripts:
            while script and (step := _SED_STEP.match(script)) and step.end():
                script = script[step.end():]
            if re.search(r"[wWe]", script):
                self.each_time = True  # sed's "w" writes a file, and its "e" runs a command.
        if not scripts:
            self.each_time = True

    def _fetches(self, name: str, words: list[str], places: list[str]) -> None:
        self.kinds.add("run_network")
        rest = words[1:]
        for index, word in enumerate(rest):
            after = rest[index + 1] if index + 1 < len(rest) else "*"
            if re.match(r"-(?:outf\w*|dest\w*)$", word, re.IGNORECASE):
                self._writes(after, places)
            elif name == "curl":
                if re.fullmatch(r"-[a-zA-Z]*[oDc]|--(?:output|dump-header|cookie-jar|trace|trace-ascii|stderr|"
                                r"etag-save|libcurl|hsts|alt-svc)", word):
                    self._writes(after, places)
                elif found := re.match(r"(?:-[a-zA-Z]*o|--output=)(.+)", word):
                    self._writes(found[1], places)
                elif word in {"-K", "--config", "--output-dir"}:
                    self.kinds.add(CHANGES_FILES)
                elif re.fullmatch(r"-[a-zA-Z]*O[a-zA-Z]*", word) or word.startswith("--remote-name"):
                    links = [link for link in rest if "/" in link and not link.startswith("-")]
                    base = links[0].split("?")[0].rstrip("/").rsplit("/", 1)[-1] if len(links) == 1 else ""
                    self._writes(base if base and "J" not in word else "*", places)
            elif name == "wget":
                if re.fullmatch(r"-[a-zA-Z]*[Ooa]|--(?:output-document|output-file|append-output)", word):
                    self._writes(after, places)
                elif found := re.match(r"(?:-[a-zA-Z]*O|--output-document=)(.+)", word):
                    self._writes(found[1], places)
                elif re.fullmatch(r"-[a-zA-Z]*[Nmrc][a-zA-Z]*|--(?:mirror|recursive|timestamping|continue)", word):
                    self.kinds.add(CHANGES_FILES)

    def _runs(self, name: str, words: list[str], places: list[str]) -> None:
        """Any other program: what it does isn't read, but for what its own words say."""
        from row_bot.developer.runtime import _classify_one_action

        rest = [word.lower() for word in words[1:]]
        options = {word for word in rest if word.startswith("-")}
        if name in _PACKAGERS and ("publish" in rest[:3] or options & {"-g", "--global"}):
            self.each_time = True
        if name == "gh" and not (len(rest) > 1 and rest[1] in _GH_READS):
            self.each_time = True
        if name in {"npx", "npm", "bunx"} and options & {"-c", "--call"}:
            self.each_time = True  # A command as text.
        if name in {"docker", "podman", "nerdctl"} and set(rest[:3]) & {"push", "rm", "rmi", "prune", "down", "login"}:
            self.each_time = True
        if name in {"perl", "ruby", "yq"} | _AWKS and any(re.match(r"-[a-hj-zA-Z]*i|--in-?place", word) for word in words[1:]):
            self.kinds.add(CHANGES_FILES)
        if name in _AWKS and any(_AWK_WRITES.search(word.translate(_AS_WRITTEN)) for word in words[1:]):
            self.each_time = True  # awk's own ">" and "|" name files and commands.
        if _CODE_RUNNERS.match(name):
            for option, code in zip(words, words[1:]):
                if re.fullmatch(r"-[a-zA-Z]*[cep]|--eval|--print", option):
                    self._code(code, places)
        if "$" in name or "%" in name or (name in _POWERSHELLS and any(
                re.match(r"-e(?:c|n\w*)?$", word) for word in options)):
            self.each_time = True  # A program, or a command, that can't be read.
        action = _classify_one_action(" ".join([name, *words[1:]]).translate(_AS_WRITTEN), "sh")
        if action in _ALWAYS_ASK:
            self.each_time = True
        self.kinds.add(action if action in _OWN_KINDS else RUNS_PROGRAMS)


def covered_kinds(command: str, cwd: str | os.PathLike[str], root: str | os.PathLike[str], *,
                  shells: Iterable[str] | None = None, container: bool = False,
                  variables: Mapping[str, str] | None = None) -> list[str]:
    """The kinds a yes to *command*, run in *cwd*, covers for the rest of a chat that works in *root*; ``[]`` when it
    covers only this one. *container*: it runs in the code folder's container, on a copy. *variables*: what else the
    program is given."""
    from row_bot.developer.runtime import classify_command_action

    try:
        action = classify_command_action(command)
        if action in _ALWAYS_ASK:
            return []
        folder = os.path.realpath(os.path.expanduser(str(root)))
        kinds: set[str] = {action} if action in _OWN_KINDS else set()
        for shell in dict.fromkeys(shells or ((SH,) if container else shells_here())):
            if shell not in {SH, FISH, POWERSHELL}:
                return []
            effects = _Effects(folder, powershell=shell == POWERSHELL, container=container, given=variables)
            effects.read(command, str(cwd))
            for value in (variables or {}).values():
                effects._reach(str(value), [effects._place(Path(os.path.realpath(cwd)))], strict=False)
            if effects.each_time:
                return []
            kinds |= effects.kinds
    except Exception:
        logger.debug("Could not tell what a command does; it asks each time", exc_info=True)
        return []
    return sorted(kinds or {"run_safe_command" if action == "run_safe_command" else RUNS_PROGRAMS})


def allowance(command: str, cwd: str | os.PathLike[str], root: str | os.PathLike[str], **given: Any) -> dict[str, Any]:
    """What a command's card carries (its ``command_covers``) for :mod:`row_bot.application.approval_grants`: its
    kinds, and the folder they count in."""
    return {"kinds": covered_kinds(command, cwd, root, **given), "folder": _text(os.path.realpath(str(root)))}


_WORDS = {
    RUNS_PROGRAMS: "tests, scripts and commands like it", CHANGES_FILES: "commands that change, replace or move files",
    "run_install": "installs", "run_network": "commands that go online, to any site", "git_commit": "commits",
    "start_server": "commands that start a server", "run_safe_command": "commands that only read",
}
# How the command runs, by the tool that asks.
_HOW = {"start_process": ", in the background", "wait_for": ", run again and again while this chat waits"}


def covers_in_words(kinds: Iterable[str], tool: str = "") -> str:
    """The line under "Allow in this chat" on a command's card: what the yes covers, and what still asks."""
    kinds = set(kinds)
    said = [words for kind, words in _WORDS.items() if kind in kinds]
    if not said:
        return ""
    what = f"{', '.join(said[:-1])} and {said[-1]}" if len(said) > 1 else said[0]
    line = f"Approves this, and later {what} in this folder{_HOW.get(tool, '')}."
    if kinds & {RUNS_PROGRAMS, "run_install", "start_server"}:
        line += " Row-Bot can’t see what a script does: it may change or delete files."
    if CHANGES_FILES in kinds:
        return f"{line} Deleting, or going outside the folder, still asks."
    return f"{line} A command that changes a file, deletes or goes outside the folder still asks."
