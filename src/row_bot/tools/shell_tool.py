"""Shell tool — execute shell commands with a persistent working directory.

Provides the agent with a ``run_command`` tool that executes shell commands
on the user's machine.  Working directory is tracked across calls within
the same thread (conversation).  The workspace folder is shared with the
Filesystem tool (configured once in Settings › Devices & remote access).

Safety
------
* **Blocked commands** — patterns that match catastrophic/irreversible
  operations (e.g. ``rm -rf /``, ``format C:``) are refused outright.
* **Safe commands** — read-only / informational commands (``ls``, ``pwd``,
  ``git status``, …) execute automatically without user approval, unless they
  reach outside the workspace and the folder the shell is in (5.6 run_cmd).
* **Everything else** — triggers a LangGraph ``interrupt()`` so the user
  can approve or deny before execution.

Shell history is persisted to ``~/.row-bot/shell_history.json`` so that it
survives app restarts (the subprocess session itself does not survive).
"""

from __future__ import annotations

import json
import logging
import os
import platform
import posixpath
import re
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field
from row_bot.refusals import BLOCKED_PREFIX
from row_bot.approval_policy import normalize_approval_mode
from row_bot.approval_rules import COMMAND_RISK
from row_bot.brand import APP_DATA_DIR_ENV, DEFAULT_DATA_DIR_NAME
from row_bot.data_paths import (
    get_row_bot_data_dir,
    own_workspaces,
    private_data_dirs,
    sandbox_files,
    shared_data_folder,
    workspace_folder,
)
from row_bot.process_cancellation import run_cancellable_subprocess
from row_bot.secret_store import SERVER_SECRETS_DIR_ENV
from row_bot.tools.base import BaseTool
from row_bot.tools import registry
from row_bot.tools import approval_gate
from row_bot.tools.command_paths import CommandPaths, Reach, command_words
from row_bot.tools.workspace_delete import (UNREAD_DELETE_REFUSAL, UNREAD_DELETE_RISK, delete_check, refuse_delete,
                                            workspace_delete_refusal)
from row_bot.tools.approval_gate import (
    APPROVAL_DENIED,
    APPROVAL_NOT_NEEDED_SAFE,
    APPROVAL_REVIEWED_SCRIPT_CHANGED,
    REVIEWER_APPROVAL,
    approval_check,
    resolve_approval_line,
    with_approval,
)

logger = logging.getLogger(__name__)

# ── Data directory for shell history ─────────────────────────────────────────
DATA_DIR = get_row_bot_data_dir()
DATA_DIR.mkdir(parents=True, exist_ok=True)
_HISTORY_PATH = DATA_DIR / "shell_history.json"
# What the model is told about a background process's life (an app quit stops it; a row-bot run leaves it running).
_WHEN_IT_STOPS = "In the app it stops when Row-Bot quits; in a row-bot run task it keeps running after the run ends."
# How long run_command waits for a command before it carries on in the background. A build or a test run may ask for
# up to ten minutes, so it ends in one call instead of starting, then checking again and again (T4, Terminal-Bench).
DEFAULT_WAIT_MINUTES = 2
MAX_WAIT_MINUTES = 10
# In a row-bot run with a --timeout, a wait ends a minute before the run does, so the model still has time to act on
# what it finds (T4 follow-up, 7 Dec: ten-minute waits outlasted Terminal-Bench's time budget, timeouts 2 to 4).
_RUN_ENDS_AT: float | None = None  # time.monotonic()
_RUN_END_MARGIN_SECONDS = 60
_SHORTEST_WAIT_SECONDS = 10


@contextmanager
def waits_end_by(timeout_seconds: float | None) -> Iterator[None]:
    """While a headless run with *timeout_seconds* runs, run_command's waits end before it does."""
    global _RUN_ENDS_AT
    before = _RUN_ENDS_AT
    _RUN_ENDS_AT = time.monotonic() + timeout_seconds if timeout_seconds else None
    try:
        yield
    finally:
        _RUN_ENDS_AT = before


# ═════════════════════════════════════════════════════════════════════════════
# SAFETY CLASSIFICATION
# ═════════════════════════════════════════════════════════════════════════════

# Patterns that are ALWAYS blocked, at every approval level: wiping a drive or the system, which
# nobody asks an assistant for. Power, registry, install scripts piped to a shell and PowerShell's
# Invoke-Expression are ordinary commands that follow the approval level (5.3.1 A1).
_BLOCKED_PATTERNS: list[re.Pattern] = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"\brm\s+(-[a-z]*f[a-z]*\s+)?/(\s*$|\*)",      # rm -rf / AND rm -rf /*
        r"\brm\s+-[a-z]*r[a-z]*\s+/(etc|var|usr|home|boot|sys|proc)\b",  # rm system dirs
        r"\brm\s+-[a-z]*f[a-z]*\s+~/?$",               # rm -rf ~
        r"\bmkfs\b",                                     # format filesystem
        r"\bdd\s+.*of=/dev/",                            # dd to device
        r"\bformat\s+[a-z]:",                            # Windows format drive
        r">\s*/dev/sd[a-z]",                             # overwrite disk
        r"Remove-Item\s+.*-Recurse.*\s+[A-Z]:\\$",      # PowerShell rm C:\
        r"del\s+/[sq]\s+[A-Z]:\\",                       # Windows del /s C:\
        r":\(\)\s*\{\s*:\|:&\s*\};\s*:",               # fork bomb
        r"\bchmod\s+(-R\s+)?000\s+/",                    # chmod 000 /
    ]
]

# Read-only commands that run without approval, by the command's own name (the first word, not a prefix of
# it, so "fdisk" is not "fd"). The value lists the options that make the command write a file, delete or
# run another program; with any of them the command asks like any other. A "--long" option also matches
# an abbreviation of it, and a one-letter "-x" also matches inside a cluster such as "-Hx".
# Not here: curl/wget (prompt injection vectors), env/printenv (they print every secret in the environment).
_SAFE_COMMANDS: dict[str, tuple[str, ...]] = {
    # Navigation & listing
    "ls": (), "dir": (), "pwd": (), "cd": (), "pushd": (), "popd": (), "tree": ("-o",),
    "get-location": (), "set-location": (), "get-childitem": (),
    # Reading
    "cat": (), "head": (), "tail": (), "less": ("-o", "--log-file"), "more": (), "type": (),
    "get-content": (), "select-string": (), "import-csv": (),
    "wc": (), "file": ("-c", "--compile"), "stat": (), "du": (), "df": (),
    # Info
    "echo": (), "whoami": (), "uname": (), "which": (), "where": (), "get-command": (),
    "write-output": (), "write-host": (),
    # Search
    "find": ("-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls"),
    "grep": (), "rg": ("--pre", "--hostname-bin"), "fd": ("-x", "--exec", "--exec-batch"), "ag": ("--pager",),
    # System info
    "systeminfo": (), "ver": (), "lsb_release": (), "ps": (), "tasklist": (),
    # -ComputerName (or any abbreviation of it) signs in to another computer.
    "get-process": ("-c",),
    "ping": (), "nslookup": (), "dig": (), "traceroute": (), "tracert": (),
}
# Exact read-only command lines.
_VERSION_CHECKS = frozenset({
    ("python", "--version"), ("python3", "--version"), ("node", "--version"), ("npm", "--version"),
    ("pip", "--version"),
})
# Read-only subcommands, and the options that make them write or run another program.
_READ_ONLY_SUBCOMMANDS: dict[str, tuple[frozenset[str], tuple[str, ...]]] = {
    "pip": (frozenset({"list", "show", "freeze"}), ("--log",)),
    "conda": (frozenset({"list", "info"}), ()),
}
# Git subcommands come straight after "git": "git -c core.pager=... log" runs the pager it names.
_READ_ONLY_GIT = frozenset({"status", "log", "diff", "show"})
_GIT_WRITING_OPTIONS = ("--output", "--ext-diff", "--textconv")
_GIT_LISTING_OPTIONS = {
    "branch": frozenset({"-a", "-r", "-v", "-vv", "-l", "--all", "--remotes", "--list", "--show-current"}),
    "remote": frozenset({"-v", "--verbose"}),
    "tag": frozenset({"-l", "--list"}),
}
_HOSTNAME_READ_OPTIONS = frozenset({"-s", "-f", "-d", "-i", "-I", "-A", "--short", "--fqdn", "--long", "--domain",
                                    "--ip-address", "--all-ip-addresses", "--all-fqdns"})
# PowerShell resolves these to provider-aware cmdlets: a path such as "env:" lists environment variables
# and "HKLM:" reads the registry, not files.
_POWERSHELL_PATH_COMMANDS = frozenset({
    "ls", "dir", "cat", "type", "more", "cd", "pushd",
    "get-childitem", "get-content", "set-location", "select-string", "import-csv",
})
_PROVIDER_PATH = re.compile(r"^(env|variable|function|alias|cert|hklm|hkcu|wsman):|\w::", re.IGNORECASE)
# \\server\share (or //server/share): reading it connects to that server and, on Windows, signs in to it.
_NETWORK_PATH = re.compile(r"^(\\\\|//)[^\\/\s]")
_OPTION_PREFIX = re.compile(r"^--?[\w-]+[=:]")

# Outside quotes, these chain, background, pipe, redirect, open a subshell or script block, or substitute.
_OPERATOR_CHARACTERS = frozenset(";&|<>(){}`")
# PowerShell also reads these as quotes, where sh reads them as plain characters.
_LOOKALIKE_QUOTES = frozenset("\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f")
# Discarding output is the one redirect a read-only command may use.
_NULL_REDIRECT = re.compile(r">>?[ \t]*(/dev/null|\$null)(?=[ \t]|$)", re.IGNORECASE)
_VARIABLE = re.compile(r"\$[\w{(@?:$!#*-]")


def _shell_words(line: str) -> list[str] | None:
    """Split one command line into words, or ``None`` when it does more than run one program.

    The same text must mean the same thing to sh and to PowerShell, so anything either would read as
    chaining, backgrounding, piping, redirecting (except to the null device), substitution, a script block
    or a variable returns ``None``, as does quoting the two shells read differently.
    """
    words: list[str] = []
    word: list[str] = []
    in_word = False
    i, end = 0, len(line)
    while i < end:
        char = line[i]
        if char in " \t":
            if in_word:
                words.append("".join(word))
                word, in_word = [], False
            i += 1
            continue
        if char.isspace() or char < " " or char == "\x7f" or char in _LOOKALIKE_QUOTES:
            return None
        if char == ">" and (null := _NULL_REDIRECT.match(line, i)):
            if word not in ([], ["1"], ["2"], ["*"]):  # the stream number belongs to the redirect
                words.append("".join(word))
            word, in_word = [], False
            i = null.end()
            continue
        if char in _OPERATOR_CHARACTERS or _VARIABLE.match(line, i) or line[i:i + 2] in ("$'", '$"'):
            return None  # sh reads escapes inside $'…'.
        if char in "'\"":
            close = line.find(char, i + 1)
            if close < 0:
                return None
            body = line[i + 1:close]
            # sh reads \" as an escaped quote and PowerShell as the end of the string; PowerShell reads a
            # doubled quote as an escaped one and sh as two strings, and ends a string at a lookalike quote.
            # Inside double quotes both still expand.
            if line[close + 1:close + 2] == char or not _LOOKALIKE_QUOTES.isdisjoint(body):
                return None
            if char == '"' and (body.endswith("\\") or "`" in body or _VARIABLE.search(body)):
                return None
            word.append(body)
            in_word = True
            i = close + 1
            continue
        word.append(char)
        in_word = True
        i += 1
    if in_word:
        words.append("".join(word))
    return words


# ffmpeg or ffprobe run as a command: first on a line, or after a pipe or a chaining operator.
_FFMPEG_COMMAND = re.compile(r"(?:^|[|;&]\s*|\n\s*)(?:ffmpeg|ffprobe)(?:\.exe)?(?=\s|$)", re.IGNORECASE)
# Python or pip run as a command, the same way (L3-5).
_PYTHON_COMMAND = re.compile(r"(?:^|[|;&]\s*|\n\s*)(?:python3?|pip3?|py)(?:\.exe)?(?=\s|$)", re.IGNORECASE)


def _python_missing(command: str, tool: str) -> str:
    """Why *command* can't run when it uses Python, the computer has none and the person didn't let Row-Bot
    install one for their projects (asked once, L3-5); "" when it can (there already, or installed now)."""
    if not _PYTHON_COMMAND.search(command):
        return ""
    from row_bot import python_runtime
    from row_bot.developer.runtime import command_environment

    env = command_environment()
    installed, line = python_runtime.ensure(tool, env.get(next((name for name in env if name.upper() == "PATH"),
                                                               "PATH"), ""))
    return line if installed is None else ""

# What a read-only listing may be piped into: they only sort, pick, count or lay out what they're given. The
# words of each part go through _shell_words, so no script block, variable or substitution reaches here.
_PIPE_FILTERS: dict[str, tuple[str, ...]] = {
    "select-object": (), "select": (), "sort-object": (), "measure-object": (), "measure": (),
    "group-object": (), "format-table": (), "ft": (), "format-list": (), "fl": (),
    "convertto-json": (), "convertto-csv": (), "out-string": (),
    "sort": ("-o", "--output", "--compress-program"),
    "where-object": (),
}

# Where-Object with a script block that only compares the item's properties with plain values
# ("{ $_.LastWriteTime -gt (Get-Date).AddDays(-1) -and $_.Name -like '*.log' }"). A command, a method call, a
# variable or an expanding string in it could run anything, so those still ask.
_WHERE_FILTER = re.compile(r"where-object[ \t]+(-filterscript[ \t]+)?\{(?P<body>[^{}]*)\}", re.IGNORECASE)
_WHERE_TOKEN = re.compile(r"""
    [ \t]+
    | \$(_|psitem)(\.[a-z_]\w*)*(?![\w.(\[])
    | \$(true|false|null)\b
    | '(?:[^']|'')*'
    | "[^"$`\\]*"
    | \(get-date\)(\.add(days|hours|minutes|seconds|months|years)\(-?\d+(\.\d+)?\))?(?![\w.(\[])
    | -?\d+(\.\d+)?(kb|mb|gb|tb)?\b
    | -[ic]?(eq|ne|gt|ge|lt|le|like|notlike|match|notmatch|contains|notcontains|in|notin)\b
    | -(and|or|xor|not)\b
    | [!(),]
""", re.IGNORECASE | re.VERBOSE)


def _where_filter(part: str) -> bool:
    match = _WHERE_FILTER.fullmatch(part)
    if match is None or not _LOOKALIKE_QUOTES.isdisjoint(part):
        return False
    body, position = match["body"], 0
    while position < len(body):
        token = _WHERE_TOKEN.match(body, position)
        if token is None:
            return False
        position = token.end()
    return True


def _pipe_parts(line: str) -> list[str] | None:
    """The parts of a plain pipeline ("ls -t | head -5"), or None when the line has no pipe or isn't one.

    A "|" inside quotes is text; "||" chains, so it isn't a pipeline.
    """
    parts, start, quote = [], 0, ""
    for index, char in enumerate(line):
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "|":
            if line[index + 1:index + 2] == "|" or line[index - 1:index] == "|":
                return None
            parts.append(line[start:index])
            start = index + 1
    if not parts or quote:
        return None
    parts.append(line[start:])
    return [part.strip() for part in parts]


def _read_only_pipeline(line: str) -> bool:
    """True for a pipeline of read-only programs: a read-only command, then filters or read-only commands.

    Each part is checked as it would be alone; a filter only reorders, picks or counts its input. A program
    that runs its input (sh, iex, xargs, python) or writes (tee) is none of these, so it still asks.
    """
    parts = _pipe_parts(line)
    if not parts:
        return False
    for index, part in enumerate(parts):
        if index and _where_filter(part):
            continue
        words = _shell_words(part)
        if not words:
            return False
        name = words[0].lower()
        if index and name in _PIPE_FILTERS:
            if _uses_option([word.lower() for word in words[1:]], _PIPE_FILTERS[name]):
                return False
        elif not _is_read_only(words):
            return False
    return True


def _uses_option(args: list[str], options: tuple[str, ...]) -> bool:
    for arg in args:
        name = arg.split("=", 1)[0].lower()
        for option in options:
            if option.startswith("--"):
                if len(name) > 2 and name.startswith("--") and (option.startswith(name) or name.startswith(option)):
                    return True
            elif len(option) == 2:
                if name.startswith("-") and not name.startswith("--") and option[1] in name[1:]:
                    return True
            elif name == option:
                return True
    return False


def _names_other_location(name: str, arg: str) -> bool:
    path = _OPTION_PREFIX.sub("", arg)
    if _NETWORK_PATH.match(path):
        return True
    return name in _POWERSHELL_PATH_COMMANDS and _PROVIDER_PATH.search(path) is not None


def _is_read_only_git(args: list[str]) -> bool:
    if not args:
        return False
    subcommand, rest = args[0], args[1:]
    if subcommand in _GIT_LISTING_OPTIONS:
        if subcommand == "remote" and rest[:1] in (["show"], ["get-url"]):
            return True
        if subcommand == "tag" and rest[:1] in (["-l"], ["--list"]):
            return not any(arg.startswith("-") for arg in rest[1:])
        return all(arg in _GIT_LISTING_OPTIONS[subcommand] for arg in rest)
    if args[:2] == ["stash", "list"]:
        return True
    return subcommand in _READ_ONLY_GIT and not _uses_option(rest, _GIT_WRITING_OPTIONS)


def _is_read_only(words: list[str]) -> bool:
    """True for a command line that only reads: a safe command without an option that writes or runs."""
    lowered = [word.lower() for word in words]
    name, args = lowered[0].removesuffix(".exe"), lowered[1:]
    if name in _SAFE_COMMANDS:
        return not _uses_option(args, _SAFE_COMMANDS[name]) and not any(
            _names_other_location(name, arg) for arg in words[1:])
    if (name, *args) in _VERSION_CHECKS:
        return True
    if name == "git":
        return _is_read_only_git(args)
    if name in _READ_ONLY_SUBCOMMANDS:
        subcommands, writing = _READ_ONLY_SUBCOMMANDS[name]
        return bool(args) and args[0] in subcommands and not _uses_option(args[1:], writing)
    if name == "command":
        return args[:1] == ["-v"]
    if name == "date":
        # "date -s", "date --set" and BSD "date 0101..." set the clock.
        return not _uses_option(args, ("-s", "--set")) and not any(re.fullmatch(r"[\d.]+", arg) for arg in args)
    if name == "hostname":
        # A name, "-F file" or "-b" sets it.
        return all(word in _HOSTNAME_READ_OPTIONS for word in words[1:])
    if name == "top":
        return args[:2] == ["-l", "1"]
    if name == "ip":
        return args[:1] == ["addr"] and args[1:2] in ([], ["show"], ["list"])
    if name == "ipconfig":
        # Windows "/release", "/renew" and "/flushdns", or macOS "set", change the network.
        return all(arg in ("/all", "/displaydns", "/?") for arg in args) or (
            bool(args) and (args[0].startswith("get") or args[0] == "ifcount"))
    if name == "ifconfig":
        # An interface name followed by anything ("en0 down") changes it.
        return all(arg in ("-a", "-l", "-s", "-v") for arg in args) or (
            len(args) == 1 and not args[0].startswith("-"))
    return False


def _parts_words(line: str) -> list[list[str] | None]:
    """The words of each program on *line*, as the shell reads them; None for a part they can't be read from."""
    words = _shell_words(line)
    if words is not None:
        return [words]
    return [_shell_words(part) for part in _pipe_parts(line) or () if not _where_filter(part)] or [None]


def runs_git(command: str) -> bool:
    """Whether *command* may run Git, by the words the shell reads and not by how they are typed: a line they can't be
    read from counts."""
    def is_git(word: str) -> bool:  # A backslash separates folders, or sh leaves it out.
        return "git" in {name.lower().removesuffix(".exe") for name in (re.split(r"[\\/]", word)[-1], word.replace("\\", ""))}
    return any(words is None or (words and is_git(words[0]))
               for line in command.splitlines() if not line.strip().startswith("#")
               for words in _parts_words(line.strip()))


_MOVES_FOLDER = frozenset({"cd", "chdir", "sl", "set-location", "pushd", "push-location", "popd", "pop-location"})


def _moved(here: Path, words: list[str]) -> Path | None:
    """The folder that a "cd" of these *words* leads to from *here*, or None when that isn't certain: a "cd" that
    fails leaves the shell where it was."""
    follows, options = (({"cd", "chdir", "sl", "set-location", "pushd", "push-location"}, {"--", "-path", "-literalpath"})
                        if _IS_WINDOWS else ({"cd"}, {"--"}))
    name = words[0].lower() if _IS_WINDOWS else words[0]
    places = [word for word in words[1:] if word.lower() not in options]
    if name not in follows or len(places) != 1 or re.search(r"[*?\[\]$%~`]|^-|^[a-z]:(?![\\/])", places[0], re.IGNORECASE):
        return None
    there = here / places[0]
    whole = Path(os.path.abspath(there))  # As the shell reads "..", also after a link.
    return whole if there.is_dir() and whole.is_dir() and os.access(whole, os.X_OK) else None


def git_reads_a_lookalike(command: str, cwd: str | os.PathLike[str]) -> bool:
    """Whether a read-only *command*, started in *cwd*, may run Git where it would take ordinary files for its own
    folder (``finds_a_lookalike``): then it isn't read-only. A "cd" moves the lines after it; one that can't be
    followed counts."""
    from row_bot.developer.git_places import finds_a_lookalike

    here: Path | None = Path(cwd)
    for line in command.splitlines():
        parts = _parts_words(line.strip())
        moves = any(words and words[0].lower() in _MOVES_FOLDER for words in parts)
        if runs_git(line) and (here is None or moves or finds_a_lookalike(here)):
            return True
        if moves:
            here = _moved(here, parts[0]) if here is not None and len(parts) == 1 and parts[0] else None
    return False


OLD_GIT_REFUSAL = ("This folder's own files look like a Git repository, and the Git on this computer is too old to leave "
                   "them alone, so Row-Bot didn't run the command. Git 2.38 or later can.")


def unasked_git(lookalike: bool, env: Mapping[str, str]) -> dict[str, str]:
    """What *env* gets for a command that only reads and that the person didn't approve themself (the reviewer's or
    Hands-off's yes isn't theirs): the Git it runs, or that a program it runs starts, leaves lookalikes alone. A
    ValueError says why a command that would use *lookalike* files can't run: a Git too old to be told that."""
    from row_bot.developer.git_places import git_too_old, only_named_repositories

    if lookalike and git_too_old(env):
        raise ValueError(OLD_GIT_REFUSAL)
    return only_named_repositories(env)


def _added_to_git(classification: str, reads: bool, lookalike: bool) -> dict[str, str] | None:
    """``unasked_git`` for a command as just decided; None for one that does more than read, or that the person
    approved."""
    from row_bot.developer.runtime import command_environment

    if not reads or (classification != "safe" and approval_gate.decided_by() == "person"):
        return None
    return unasked_git(lookalike, command_environment())


# Ways a command can name the home folder, so "~/.row-bot" and "$env:USERPROFILE\.row-bot" both match.
_HOME_REFERENCES = re.compile(r"(\$env:userprofile|\$env:home|%userprofile%|\$\{home\}|\$home|~)(?=/|$)")
# A relative ".row-bot" (the data folder named from the home folder). A project's own ".row-bot"
# folder further down a path is not the data folder.
_DATA_DIR_SEGMENT = re.compile(r"(^|[\s\"'=:])" + re.escape(DEFAULT_DATA_DIR_NAME.lower()) + r"($|[/\s\"'*])")
PRIVATE_DATA_REFUSAL = (
    f"{BLOCKED_PREFIX}this command reads Row-Bot's private data folder (conversations, settings, keys), which agents "
    "can't read. The person can allow it, with approval each time, in Settings › System › Advanced. Connected "
    "MCP servers are used through their tools, never through their configuration files."
)
SANDBOX_PRIVATE_DATA_REFUSAL = (
    f"{BLOCKED_PREFIX}this command reads Row-Bot's private data folder (conversations, settings, keys) or a sign-in a "
    "program keeps on this computer, which a sandbox never does, whatever its settings say."
)


def private_data_refusal() -> str:
    """Why a command may not read the private data folder, or "" when the person's setting lets it ask. A sandbox
    never may: the folder there is the person's real one, and Row-Bot can use a sandbox's settings (``sandbox_use``)."""
    from row_bot.sandboxes import is_sandbox

    if is_sandbox():
        return SANDBOX_PRIVATE_DATA_REFUSAL
    return "" if registry.get_tool_config("shell", "allow_data_folder", False) is True else PRIVATE_DATA_REFUSAL


# This computer's own names for itself, as a command writes them; from a container, the computer it runs on.
_THIS_COMPUTER = re.compile(
    r"(?<![\w.-])(?:127(?:\.\d{1,3}){1,3}|(?:[\w-]+\.)*localhost|0(?:\.0){1,3}|0(?=:\d)|\[::1?\]|::1)(?![\w-]|\.\w)"
    r"|\[::ffff:127\.[\d.]+\]", re.IGNORECASE)
_CONTAINERS_COMPUTER = re.compile(r"(?<![\w.-])host\.docker\.internal(?![\w-]|\.\w)", re.IGNORECASE)
OUTSIDE_REFUSAL = (
    f"{BLOCKED_PREFIX}this command reaches the Row-Bot this sandbox belongs to, or another of its sandboxes, which a "
    "sandbox never does, whatever anyone approves. Work with what is in this sandbox."
)


def outside_refusal(command: str, *, container: bool = False) -> str:
    """In a sandbox: why a command that names this computer with the port of the Row-Bot that made it, or of another
    of its sandboxes, doesn't run, whatever anyone approves; "" for any other command, and outside a sandbox. Its own
    port and other local servers stay open to it. A guard that reads the command as written: that Row-Bot's own
    sign-in is what protects it."""
    from row_bot.sandboxes import HOST_PORT_ENV, outside_ports

    ports = outside_ports()
    if not ports:
        return ""
    elsewhere = False
    for found in (_CONTAINERS_COMPUTER if container else _THIS_COMPUTER).finditer(command):
        own = re.match(r"\.?:(\d{1,5})(?!\d)", command[found.end():])
        if own and int(own[1]) in ports:
            return OUTSIDE_REFUSAL
        elsewhere = elsewhere or own is None
    # Named without a port of its own, that may stand anywhere else in the command.
    named = HOST_PORT_ENV.lower() in command.lower() or any(
        int(number) in ports for number in re.findall(r"(?<![\d.])\d{2,5}(?![\d.]*\d)", command))
    return OUTSIDE_REFUSAL if elsewhere and named else ""


def _slashes(text: str) -> str:
    return re.sub(r"/+", "/", text.lower().replace("\\", "/"))


def _folded(path: str) -> str:
    """*path* as this computer tells folders apart: case is folded only where the file system ignores it (Windows),
    so on Linux a sibling "row-bot" is never taken for the workspace "Row-Bot". (`_slashes` folds case everywhere:
    right for the private-data guard, which may only ever match more.)"""
    return re.sub(r"/+", "/", os.path.normcase(path).replace("\\", "/"))


def private_data_reach(command: str, cwd: str | os.PathLike[str] | None = None) -> Reach:
    """``YES`` when a command names a private part of Row-Bot's data folder or the server secrets folder: a
    path in any common spelling, or its variable; with *cwd*, the folder the command runs in, a relative path
    there too (F5). A pattern that matches it, a link to it and a name put together from quotes or escapes name it
    as well. ``UNSURE`` when that can't be said, or the command searches everything beneath a folder above it: such
    a command is never safe.

    The data folder's shared parts (the managed ffmpeg, recordings, exports, logs) are not private: a
    command naming only them is classified like any other (5.3.1 A1).
    """
    if _names_private_data(command) or (cwd is not None and _reaches_private_data(command, cwd)):
        return Reach.YES
    data_dir = _slashes(str(get_row_bot_data_dir(create=False).expanduser().resolve()))
    owns = [_slashes(str(workspace)) for workspace in own_workspaces()]
    folders = [_slashes(str(folder.expanduser().resolve())) for folder in private_data_dirs()]
    return CommandPaths(folders, lambda path: _private_place(_slashes(path), folders, data_dir, owns),
                        powershell=_IS_WINDOWS).reach(command, cwd)


def _names_private_data(command: str) -> bool:
    """The data folder named in full, by its variable, or as a ".row-bot" word of its own."""
    from row_bot.sandboxes import SANDBOX_OF_ENV, is_sandbox

    text = _slashes(command)
    named = (APP_DATA_DIR_ENV, SERVER_SECRETS_DIR_ENV, *((SANDBOX_OF_ENV,) if is_sandbox() else ()))
    if any(name.lower() in text for name in named):
        return True
    home = _slashes(str(Path.home()))
    text = _HOME_REFERENCES.sub(lambda _match: home, text)
    data_dir = _slashes(str(get_row_bot_data_dir(create=False).expanduser().resolve()))
    owns = [_slashes(str(workspace)) for workspace in own_workspaces()]
    for folder in (_slashes(str(folder.expanduser().resolve())) for folder in private_data_dirs()):
        start = text.find(folder)
        while start != -1:
            rest = text[start + len(folder):]
            if re.match(r"[\w-]|\.+[\w-]", rest):
                start = text.find(folder, start + 1)  # Another folder whose name only starts the same.
                continue
            inside = re.split(r"[\s\"'*;|&<>]", rest[1:], maxsplit=1)[0] if rest.startswith("/") else ""
            # An own workspace inside a private folder (a sandbox's, or the container's default) is the agent's.
            in_own = ".." not in inside.split("/") and any(
                own.startswith(folder + "/") and text.startswith(own, start)
                and re.match(r"(/|[\s\"';|&<>]|$)", text[start + len(own):]) is not None
                for own in owns)
            # The folder itself, or anything in it but its shared parts (the secrets folder has none);
            # ".." could climb out of a shared part.
            if not in_own and (folder != data_dir or not shared_data_folder(inside) or ".." in inside.split("/")):
                return True
            start = text.find(folder, start + 1)
    return _DATA_DIR_SEGMENT.search(text) is not None


# What a command reaches by a relative path depends on the folder it runs in (F5): the shell session's own,
# and wherever a "cd" earlier on the line moved it. In the container image the default workspace and the home
# folder lie inside the data folder (HOME=/data), and on a computer "../.." from Documents/Row-Bot is the home
# folder with ".row-bot" in it, so "cat ../../.row-bot/threads.db" names no private folder in so many words.
_FOLDER_CHANGES = frozenset({"cd", "chdir", "pushd", "set-location", "sl", "push-location"})
# Where one command ends and the next begins: sh's and PowerShell's separators, cmd's "&", a pipe, a new line.
_COMMAND_BREAKS = re.compile(r"&&|\|\||[;&|\n]")
_COMMAND_WORDS = re.compile(r"\"([^\"]*)\"|'([^']*)'|([^\s\"']+)")
_GLOB = re.compile(r"[*?\[]")
_DRIVE_ROOT = re.compile(r"^[a-z]:/")
# Folders a line may be in, at most: each "cd" adds where it leads from each folder so far.
_MAX_FOLDERS = 16


def _absolute_path(word: str, folder: str, home: str) -> str:
    """*word* (with / separators, lower case) as an absolute path from *folder*, "~" and its spellings
    being the home folder."""
    word = _HOME_REFERENCES.sub(lambda _match: home, word)
    if not (word.startswith("/") or _DRIVE_ROOT.match(word)):
        word = f"{folder.rstrip('/')}/{word}"
    return posixpath.normpath(word)


def _private_place(path: str, folders: list[str], data_dir: str, owns: list[str]) -> bool:
    """True when the absolute *path* is a private folder or inside one, by the rules for a path named in full:
    an own workspace inside it is the agent's, and so are the data folder's shared parts."""
    for folder in folders:
        if path != folder and not path.startswith(folder + "/"):
            continue
        if any(path == own or path.startswith(own + "/") for own in owns if own.startswith(folder + "/")):
            continue
        inside = path[len(folder):].strip("/")
        if folder == data_dir and inside and shared_data_folder(inside):
            continue
        return True
    return False


# Safe commands that read no file, whatever words they are given.
_READS_NO_FILES = frozenset({
    "pwd", "get-location", "echo", "write-output", "write-host", "whoami", "uname", "which", "where", "get-command",
    "systeminfo", "ver", "lsb_release", "ps", "tasklist", "get-process", "ping", "nslookup", "dig", "traceroute",
    "tracert", "hostname", "date",
})


def outside_workspace_reach(command: str, cwd: str | os.PathLike[str], *inside: str | os.PathLike[str]) -> bool:
    """Whether *command*, run in *cwd*, reads or names a place outside the folders *inside*: a path that leads out
    ("..", "~", another folder or drive), a pattern or search that may, or a *cwd* outside them. A read-only command
    that does asks, as the file tools do outside the workspace (5.6 run_cmd). *inside* is the workspace and the
    folder the shell is in, which is the workspace or one the person approved a "cd" to. A sandbox's workspace and
    media count as inside, as they do for the file tools (SB6)."""
    names = {words[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
             for _before, words in command_words(command, powershell=_IS_WINDOWS) if words}
    if names and names <= _READS_NO_FILES:
        return False  # "echo /usr is a folder" names a path and reads nothing.
    try:
        here = str(Path(cwd).expanduser().resolve())
        roots = {_folded(str(Path(folder).expanduser().resolve())).rstrip("/") for folder in inside}
    except OSError:
        return True

    def outside(path: str) -> bool:
        place = _folded(path).rstrip("/")
        return not any(place == root or place.startswith(root + "/") for root in roots) and not sandbox_files(path)

    return outside(here) or CommandPaths([], outside, powershell=_IS_WINDOWS).reach(command, here) is not Reach.NO


def _reaches_private_data(command: str, cwd: str | os.PathLike[str]) -> bool:
    """True when a word of *command*, taken as a path from the folder it runs in, lands in a private folder.

    A word with a separator, ".", "..", "~" or a wildcard is a path; any other word counts when a file or
    folder of that name is there (``cat threads.db`` run inside the data folder). A "cd", "pushd" or
    "Set-Location" moves what follows it on the line, and where it leads counts too.
    """
    home_real = str(Path.home())
    home = _slashes(home_real)
    data_dir = _slashes(str(get_row_bot_data_dir(create=False).expanduser().resolve()))
    owns = [_slashes(str(workspace)) for workspace in own_workspaces()]
    folders = [_slashes(str(folder.expanduser().resolve())) for folder in private_data_dirs()]
    start = os.path.abspath(os.path.expanduser(str(cwd)))
    places = [(_slashes(start), start)]

    def private(word: str, folder: str) -> bool:
        return _private_place(_absolute_path(_slashes(word), folder, home), folders, data_dir, owns)

    for segment in _COMMAND_BREAKS.split(command):
        words = [next(group for group in match.groups() if group is not None).strip("(){},")
                 for match in _COMMAND_WORDS.finditer(segment)]
        words = [word for word in words if word]
        if not words:
            continue
        if words[0].lower().removesuffix(".exe") in _FOLDER_CHANGES:
            # "cd" alone (or "cd ~") goes home; cmd's "/d" and options are not the folder.
            targets = [word for word in words[1:] if not word.startswith("-") and word.lower() != "/d"]
            target = targets[0] if targets else "~"
            moved = []
            for folder, real in places:
                if targets and private(target, folder):
                    return True
                expanded = home_real + target[1:] if target.startswith("~") else target
                moved_real = os.path.normpath(os.path.join(real, expanded))
                moved.append((_absolute_path(_slashes(target), folder, home), moved_real))
            places = (places + moved)[:_MAX_FOLDERS]
            continue
        for index, word in enumerate(words):
            for part in (word, word.rsplit("=", 1)[1]) if "=" in word else (word,):
                if not part or part.startswith("-"):
                    continue
                slashed = part.replace("\\", "/")
                pathlike = ("/" in slashed or part in (".", "..") or part.startswith("~")
                            or _GLOB.search(part) is not None)
                if index == 0 and "/" not in slashed:
                    continue  # The program's name, found on PATH.
                for folder, real in places:
                    if not pathlike and not os.path.lexists(os.path.join(real, part)):
                        continue
                    if private(part, folder):
                        return True
    return False


def _append_process_note(output: str, note: str) -> str:
    text = str(output or "").rstrip()
    return f"{text}\n{note}" if text else note


def classify_command(
    command: str,
    extra_blocked: list[re.Pattern] | None = None,
    *,
    cwd: str | os.PathLike[str] | None = None,
    own_folder: str | os.PathLike[str] | None = None,
) -> str:
    """Classify a command as ``'safe'``, ``'needs_approval'``, ``'private_data'`` or ``'blocked'``.

    Parameters
    ----------
    command : str
        The shell command to classify.
    extra_blocked : list[re.Pattern] | None
        Additional user-configured blocked patterns.
    cwd : str | os.PathLike | None
        The folder it runs in, the shell session's own: a relative path into the data folder from
        there is private data too (F5).
    own_folder : str | os.PathLike | None
        The code folder whose own chat runs it (``workspace_delete.delete_check``).

    Returns
    -------
    str
        One of ``'safe'``, ``'needs_approval'``, ``'private_data'`` (it names Row-Bot's data folder),
        ``'blocked'``.
    """
    # Deleting the workspace, the home folder or a folder holding them: never, at any level (5.6 Shell-b). Read whole:
    # a "cd" on one line moves the lines after it.
    if workspace_delete_refusal(command.strip(), cwd, own_folder=own_folder):
        return "blocked"
    return classify_apart_from_deletes(command, extra_blocked, cwd=cwd)


def classify_apart_from_deletes(command: str, extra_blocked: list[re.Pattern] | None = None, *,
                                cwd: str | os.PathLike[str] | None = None) -> str:
    """:func:`classify_command` without the check of what the command deletes."""
    cmd = command.strip()
    if outside_refusal(cmd):
        return "blocked"

    # Multi-line commands: classify each line, take the most severe.
    if '\n' in cmd:
        severities = {"blocked": 3, "private_data": 2, "needs_approval": 1, "safe": 0}
        worst = "safe"
        lines = cmd.split('\n')
        for index, line in enumerate(lines):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            line_class = classify_apart_from_deletes(line, extra_blocked, cwd=cwd)
            # A trailing backslash joins the next line onto this one in sh, so "find . -name \" and
            # "ls -delete" are each safe but together delete.
            if line_class == "safe" and line.endswith("\\") and index < len(lines) - 1:
                line_class = "needs_approval"
            if severities.get(line_class, 0) > severities.get(worst, 0):
                worst = line_class
            if worst == "blocked":
                return "blocked"
        # A "cd" on one line moves the lines after it, which run in the same shell.
        if severities[worst] < severities["private_data"]:
            reach = private_data_reach(cmd, cwd)
            if reach is Reach.YES:
                return "private_data"
            if reach is Reach.UNSURE:
                return "needs_approval"
        if worst == "safe" and cwd is not None and git_reads_a_lookalike(cmd, cwd):
            return "needs_approval"
        return worst

    # Check built-in blocked patterns
    for pattern in _BLOCKED_PATTERNS:
        if pattern.search(cmd):
            return "blocked"

    # Check user-configured blocked patterns
    if extra_blocked:
        for pattern in extra_blocked:
            if pattern.search(cmd):
                return "blocked"

    reach = private_data_reach(cmd, cwd)
    if reach is Reach.YES:
        return "private_data"
    if reach is Reach.UNSURE:
        return "needs_approval"

    # Safe when the line runs one read-only program, or pipes one into read-only filters: no chaining,
    # backgrounding, redirects or substitution (operators inside quotes are plain text), and no option that
    # writes or runs.
    words = _shell_words(cmd)
    if words and _is_read_only(words):
        return "needs_approval" if cwd is not None and git_reads_a_lookalike(cmd, cwd) else "safe"
    # A read-only listing piped into a sort, a pick or a count still only reads ("Get-ChildItem -Recurse |
    # Sort-Object LastWriteTime | Select-Object -First 20"), so a Block workflow can use it.
    if words is None and _read_only_pipeline(cmd):
        return "needs_approval" if cwd is not None and git_reads_a_lookalike(cmd, cwd) else "safe"
    return "needs_approval"


# ═════════════════════════════════════════════════════════════════════════════
# SHELL SESSION — tracks working directory across commands
# ═════════════════════════════════════════════════════════════════════════════

_IS_WINDOWS = platform.system() == "Windows"
_CWD_MARKER = "___ROW_BOT_CWD___"


def shell_argv(command: str, *, cwd: str | os.PathLike[str], own_folder: str | os.PathLike[str] | None = None,
               report_cwd: bool = True) -> list[str]:
    """The platform shell running *command* in *cwd*, as ``run_command`` runs it. A command that would delete the
    workspace or a code folder raises ``DeleteRefused``, whatever was asked before (*own_folder*:
    ``workspace_delete.delete_check``).

    PowerShell starts fresh for every call, so its error list and native status are cleared
    before the command; a native exit code is kept, and any PowerShell error record fails the
    command even when a later statement succeeded. With *report_cwd* the folder the command
    ended in is written last to stderr (``_CWD_MARKER``), so ``cd`` carries over.
    """
    refuse_delete(command, cwd, own_folder=own_folder)
    if _IS_WINDOWS:
        wrapped = (
            "$global:Error.Clear()\n"
            "$global:LASTEXITCODE = 0\n"
            "$__row_bot_terminated = $false\n"
            "try {\n"
            f"& {{\n{command}\n}}\n"
            "$__row_bot_ok = $?\n"
            "} catch {\n"
            "$__row_bot_ok = $false\n"
            "$__row_bot_terminated = $true\n"
            "[Console]::Error.WriteLine([string]$_)\n"
            "}\n"
            "$__row_bot_native_exit = $LASTEXITCODE\n"
            "$__row_bot_error_count = $Error.Count\n"
            + (f"[Console]::Error.WriteLine('{_CWD_MARKER}' + (Get-Location).Path)\n" if report_cwd else "")
            + "if ($__row_bot_native_exit -ne 0) { exit $__row_bot_native_exit }\n"
            "if ($__row_bot_terminated -or -not $__row_bot_ok -or "
            "$__row_bot_error_count -gt 0) { exit 1 }"
        )
        return ["powershell", "-NoProfile", "-NoLogo", "-Command", wrapped]
    # The marker keeps the command's own exit code.
    wrapped = (
        f"{command}\n__row_bot_status=$?\n"
        f'echo "{_CWD_MARKER}$(pwd)" >&2\nexit $__row_bot_status'
        if report_cwd else command
    )
    return [os.environ.get("SHELL", "/bin/bash"), "-c", wrapped]


# On the card when a recursive delete's target can't be read (5.6 Shell-b).
UNREAD_DELETE_LINE = "\nRow-Bot can't tell which folder this deletes."


def _unread_delete_refusal(unread: bool) -> str:
    """A recursive delete whose target can't be read is refused on Hands-off, where nobody is asked; on Ask and
    Auto it asks, and the card says the target couldn't be read (5.6 Shell-b)."""
    if (unread and normalize_approval_mode(approval_gate.current_approval_mode()) == "full"
            and not approval_gate.card_was_shown()):  # Asked on Ask or Auto: the person's answer decides.
        return UNREAD_DELETE_REFUSAL
    return ""


def _split_cwd(output: str) -> tuple[str, str]:
    """(output without the folder marker, the folder the command ended in or '')."""
    if _CWD_MARKER not in output:
        return output, ""
    position = output.rfind(_CWD_MARKER)
    rest = output[position + len(_CWD_MARKER):]
    folder, _newline, after = rest.partition("\n")
    return (output[:position] + after).rstrip(), folder.strip()



def _sets_git_identity(command: str) -> bool:
    """Whether the command chooses who Git says a commit is from (only the person may)."""
    from row_bot.developer.runtime import sets_git_identity

    return sets_git_identity(command)


def _installs_system_software(command: str) -> bool:
    """Whether the command installs software for everyone on the computer (only the person may)."""
    from row_bot.developer.runtime import installs_system_software

    return installs_system_software(command)


# Script files a command may run, by their extension: the Auto reviewer reads them whole (J4).
_SCRIPT_SUFFIXES = frozenset({".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".sh", ".bash", ".zsh", ".ps1",
                              ".bat", ".cmd", ".rb", ".pl", ".php", ".r"})
_WORD = re.compile(r"""[^\s"'&|;<>()]+|"[^"]*"|'[^']*'""")
# Words that move a command to another folder first (``cd sub && python tidy.py``, ``git -C``, ``npm --prefix``):
# a relative script name then means a file the reviewer can't be sure of.
_CHANGES_FOLDER = frozenset({"cd", "chdir", "pushd", "set-location", "sl", "push-location", "-c", "--prefix",
                             "--cwd", "--cd", "--dir", "--directory", "-workingdirectory"})


# One command of a line: the text between `&&`, `||`, `;`, `|`, `&` and line ends outside quotes.
_SEGMENT = re.compile(r"""(?:[^"'&|;\r\n]|"[^"]*"|'[^']*')+""")
# Programs that run a package.json script, and the words that name one (L2-2b).
_PACKAGE_RUNNERS = frozenset({"npm", "pnpm", "yarn", "bun"})
_RUN_WORDS = frozenset({"run", "run-script"})
_NAMED_SCRIPTS = {"test": "test", "t": "test", "tst": "test", "start": "start", "stop": "stop", "restart": "restart"}
# Options that run another package's scripts: a package.json the reviewer isn't shown.
_OTHER_PACKAGE = frozenset({"-w", "--workspace", "--workspaces", "-ws", "--filter", "-F", "-r", "--recursive",
                            "workspace", "workspaces"})
_PACKAGE_VALUE_OPTIONS = frozenset({"--prefix", "-C", "--cwd", "--dir", "-w", "--workspace", "--filter", "-F"})
_MAKES = frozenset({"make", "gmake", "mingw32-make"})
_MAKEFILES = ("GNUmakefile", "makefile", "Makefile")
_MAKE_VALUE_OPTIONS = frozenset({"-j", "-l", "-o", "-I", "--jobs", "--load-average", "--old-file",
                                 "--include-dir"})
# How deep scripts that run other scripts are followed; deeper ones are asked of the person.
_MAX_NESTED = 2
# A recipe that runs make again, on a Makefile the reviewer isn't shown.
_SUB_MAKE = re.compile(r"\$[({]MAKE[)}]")


def _program(word: str) -> str:
    name = word.replace("\\", "/").rsplit("/", 1)[-1].casefold()
    for suffix in (".cmd", ".exe", ".bat", ".ps1"):
        name = name.removesuffix(suffix)
    return name


def _reviewed_file(path: Path) -> tuple[str, str] | None:
    """A file's full path and digest, or None when it isn't one that can be read."""
    from row_bot.approval_review import script_digest

    try:
        return (str(path.resolve()), script_digest(path.read_bytes())) if path.is_file() else None
    except OSError:
        return None


def _package_scripts(path: str) -> dict[str, str]:
    try:
        scripts = json.loads(Path(path).read_text(encoding="utf-8")).get("scripts")
    except (OSError, ValueError, AttributeError):
        return {}
    return {str(key): value for key, value in scripts.items() if isinstance(value, str)} \
        if isinstance(scripts, dict) else {}


def _package_script_run(words: list[str], cwd: str, moves: bool, depth: int) -> list[dict[str, str]]:
    """The package.json script ``npm run clean`` (``npm test``, ``yarn build``) runs, and the script files it
    names; an entry with no path when it can't be read (no package.json, another folder or package)."""
    runner, rest = _program(words[0]), words[1:]
    other = moves or any(word in _OTHER_PACKAGE or word.startswith(("--workspace=", "--filter="))
                         for word in rest)
    plain = [word for index, word in enumerate(rest) if not word.startswith("-")
             and not (index and rest[index - 1] in _PACKAGE_VALUE_OPTIONS)]
    if not plain:
        return []
    first = plain[0].casefold()
    if first in _RUN_WORDS:
        if len(plain) < 2:
            return []  # `npm run` alone lists the scripts.
        script = plain[1]
        if runner == "bun" and Path(script).suffix.casefold() in _SCRIPT_SUFFIXES:
            return []  # `bun run build.ts` runs the file itself.
    elif first in _NAMED_SCRIPTS and runner != "bun":
        script = _NAMED_SCRIPTS[first]
    elif runner in {"yarn", "pnpm"}:
        script = plain[0]  # `yarn build`: a script when package.json has one, else one of yarn's own commands.
    else:
        return []
    name = f"package.json: {runner} run {script}"
    package = None if other else _reviewed_file(Path(cwd) / "package.json")
    if package is None:
        return [] if first not in _RUN_WORDS and first not in _NAMED_SCRIPTS else [{"name": name, "path": ""}]
    path, digest = package
    scripts = _package_scripts(path)
    if first not in _RUN_WORDS and first not in _NAMED_SCRIPTS and script not in scripts:
        return []
    found = [{"name": name, "path": path, "sha256": digest, "part": f"npm:{script}"}]
    for text in (scripts.get(f"pre{script}"), scripts.get(script), scripts.get(f"post{script}")):
        if text:
            found += scripts_run_by(text, str(Path(path).parent), _depth=depth + 1)
    return found


def _make_run(words: list[str], cwd: str, moves: bool, depth: int) -> list[dict[str, str]]:
    """The Makefile ``make clean`` runs, with the targets it asks for, and the code its recipes run; no path when
    it can't be read (a sub-make among them: it runs a Makefile not shown)."""
    makefile, targets, skip = "", [], False
    for index, word in enumerate(words[1:], start=1):
        if skip:
            skip = False
            continue
        if word in {"-f", "--file", "--makefile"}:
            makefile = words[index + 1] if index + 1 < len(words) else ""
            skip = True
        elif word.startswith(("--file=", "--makefile=")):
            makefile = word.split("=", 1)[1]
        elif word.startswith("-f") and len(word) > 2 and not word.startswith("--"):
            makefile = word[2:]
        elif word.startswith(("-C", "--directory")):
            moves = True
        elif word in _MAKE_VALUE_OPTIONS:
            skip = index + 1 < len(words) and (word not in {"-j", "-l"} or words[index + 1].isdigit())
        elif not word.startswith("-") and "=" not in word:
            targets.append(word)
    name = f"{Path(makefile).name or 'Makefile'}: make {' '.join(targets)}".rstrip()
    if moves and not (makefile and Path(makefile).expanduser().is_absolute()):
        return [{"name": name, "path": ""}]
    if makefile:
        given = Path(makefile).expanduser()
        found = _reviewed_file(given if given.is_absolute() else Path(cwd) / given)
    else:
        found = next(filter(None, (_reviewed_file(Path(cwd) / candidate) for candidate in _MAKEFILES)), None)
    if found is None:
        return [{"name": name, "path": ""}]
    entries = [{"name": name, "path": found[0], "sha256": found[1], "part": "make:" + " ".join(targets)}]
    from row_bot.approval_review import makefile_recipes

    try:
        recipes = makefile_recipes(Path(found[0]).read_text(encoding="utf-8"), targets) or []
    except (OSError, UnicodeDecodeError):
        recipes = []  # The review finds it can't be read.
    folder = str(Path(found[0]).parent)
    for line in recipes:
        line = line.lstrip("@-+ ")
        if _SUB_MAKE.search(line):
            entries.append({"name": f"{Path(found[0]).name}: {line[:160]}", "path": ""})
        entries += scripts_run_by(line, folder, _depth=depth + 1)
    return entries


def scripts_run_by(command: str, cwd: str, *, _depth: int = 0) -> list[dict[str, str]]:
    """The code a command runs that the reviewer can read, each once: script files it names (``python tidy.py``,
    ``.\\build.ps1``), the package.json script of ``npm run clean`` and the Makefile of ``make clean`` (L2-2b),
    with the name the command gives it, the file's full path (relative names count from *cwd*), its digest and,
    for a package script or a make target, which ``part``.

    Code it can't read comes with no path, so the person is asked: a relative name in a command that changes
    folder first, ``npm run`` with no package.json here, ``make`` with no Makefile.
    """
    words = [word.strip("\"'") for word in _WORD.findall(command)]
    # `npm --prefix=sub` moves as `--prefix sub` does.
    moves = any(word.split("=", 1)[0].casefold() in _CHANGES_FOLDER and (word != "-c") for word in words)
    found: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(item: dict[str, str]) -> None:
        key = (item["path"], item.get("part", "")) if item["path"] else (item["name"], "")
        if key not in seen:
            seen.add(key)
            found.append(item)

    for name in words:
        if Path(name).suffix.casefold() not in _SCRIPT_SUFFIXES:
            continue
        path = Path(name).expanduser()
        if moves and not path.is_absolute():
            add({"name": name, "path": ""})
            continue
        file = _reviewed_file(path if path.is_absolute() else Path(cwd) / path)
        if file is not None:
            add({"name": name, "path": file[0], "sha256": file[1]})
    for segment in _SEGMENT.findall(command):
        words = [word.strip("\"'") for word in _WORD.findall(segment)]
        while words and ("=" in words[0] or words[0].casefold() in {"env", "cross-env"}):
            words = words[1:]
        if not words:
            continue
        program = _program(words[0])
        if program in _PACKAGE_RUNNERS | _MAKES and _depth > _MAX_NESTED:
            add({"name": " ".join(words)[:160], "path": ""})  # Nested too deep to follow: the person decides.
        elif program in _PACKAGE_RUNNERS:
            for item in _package_script_run(words, cwd, moves, _depth):
                add(item)
        elif program in _MAKES:
            for item in _make_run(words, cwd, moves, _depth):
                add(item)
    return found


def _scripts_changed(files: list[dict[str, str]]) -> bool:
    """Whether a script the reviewer read has changed (or gone) since."""
    from row_bot.approval_review import script_digest

    for item in files:
        try:
            if script_digest(Path(item["path"]).read_bytes()) != item["sha256"]:
                return True
        except (OSError, KeyError):
            return True
    return False


class ShellSession:
    """A logical shell session that tracks cwd across commands.

    Each ``run_command`` call starts the platform shell through Row-Bot's process manager
    (``background_processes``), but the working directory is carried forward between calls
    so ``cd`` works as expected. A command still running after the inline limit carries on
    in the background, owned by the conversation.
    """

    def __init__(self, working_dir: str | None = None):
        self.cwd: str = working_dir or os.path.expanduser("~")
        self.own_folder: str = ""  # The code folder this conversation works in.
        self._lock = threading.Lock()

    def run_command(
        self,
        command: str,
        timeout: int = 120,
        *,
        conversation_id: str = "default",
        background: bool = False,
        env: dict[str, str] | None = None,
    ) -> dict:
        """Execute *command* and return a result dict. *env*: variables to add to its environment.

        Returns
        -------
        dict
            ``{command, output, exit_code, cwd, duration}``; a command carrying on in the
            background also has ``process_id`` (and ``exit_code`` None).
        """
        from row_bot import background_processes
        from row_bot.cancellation import current_cancellation_scope

        start = time.time()
        scope = current_cancellation_scope()
        if scope is not None and scope.is_cancelled():
            return {"command": command, "output": "Command stopped before it started.", "exit_code": 130,
                    "cwd": self.cwd, "duration": 0.0}
        with self._lock:
            try:
                outcome = background_processes.run_command(
                    conversation_id,
                    shell_argv(command, cwd=self.cwd, own_folder=self.own_folder),
                    command=command,
                    folder=self.cwd,
                    timeout=timeout,
                    background=background,
                    **({"own_env": env} if env else {}),
                )
            except background_processes.ProcessLimitError as exc:
                return {"command": command, "output": f"Error: {exc}", "exit_code": -1, "cwd": self.cwd,
                        "duration": round(time.time() - start, 2)}
            except background_processes.ProcessStartError:
                if background:
                    raise
                # Without process containment here (an old Linux kernel), commands still run in the turn.
                return self._run_plain(command, timeout, start, env)
            except Exception as exc:
                return {"command": command, "output": f"Error: {exc}", "exit_code": -1, "cwd": self.cwd,
                        "duration": round(time.time() - start, 2)}
            if not outcome.finished:
                tail, _earlier = outcome.record.log.tail(8_000)
                return {"command": command, "output": _split_cwd(tail)[0], "exit_code": None, "cwd": self.cwd,
                        "duration": round(time.time() - start, 2), "process_id": outcome.record.process_id}
            output, folder = _split_cwd(outcome.output)
            if folder and os.path.isdir(folder):
                self.cwd = folder
            if outcome.earlier_output_dropped:
                output = (f"[Earlier output was not kept: Row-Bot keeps the last "
                          f"{2 * background_processes.LOG_ROTATE_BYTES // (1024 * 1024)} MB of a command's output.]\n"
                          + output)
            if outcome.cancelled:
                output = _append_process_note(output, "Command stopped by user.")
            if outcome.limit_message:
                output = _append_process_note(
                    output, f"Stopped after {timeout}s instead of carrying on in the background: "
                            f"{outcome.limit_message}")
            return {
                "command": command,
                "output": output.rstrip(),
                "exit_code": outcome.exit_code if outcome.exit_code is not None else -1,
                "cwd": self.cwd,
                "duration": round(time.time() - start, 2),
            }

    def _run_plain(self, command: str, timeout: int, start: float, env: dict[str, str] | None = None) -> dict:
        """Run *command* as a plain subprocess (no background continuation): stopped at *timeout*."""
        # Saved keys, Row-Bot's own secrets and its own Python stay out of the command's environment.
        from row_bot.developer.runtime import command_environment

        try:
            proc = run_cancellable_subprocess(
                shell_argv(command, cwd=self.cwd, own_folder=self.own_folder),
                cwd=self.cwd,
                timeout=timeout,
                text=True,
                encoding="utf-8", errors="replace",
                env={**command_environment(), **(env or {})},
            )
            if proc.timed_out:
                return {"command": command, "output": f"Command timed out after {timeout}s", "exit_code": -1,
                        "cwd": self.cwd, "duration": timeout}
            stdout, stderr = (proc.stdout or "").rstrip(), proc.stderr or ""
            stderr, folder = _split_cwd(stderr)
            if folder and os.path.isdir(folder):
                self.cwd = folder
            if proc.cancelled:
                stderr = _append_process_note(stderr, "Command stopped by user.")
            output = stdout
            if stderr.strip():
                output = f"{output}\n{stderr.rstrip()}" if output else stderr.rstrip()
            return {"command": command, "output": output, "exit_code": proc.returncode, "cwd": self.cwd,
                    "duration": round(time.time() - start, 2)}
        except Exception as exc:
            return {"command": command, "output": f"Error: {exc}", "exit_code": -1, "cwd": self.cwd,
                    "duration": round(time.time() - start, 2)}


class ShellSessionManager:
    """One :class:`ShellSession` per ``thread_id``."""

    def __init__(self):
        self._sessions: dict[str, ShellSession] = {}
        self._lock = threading.Lock()

    def get_session(self, thread_id: str, working_dir: str | None = None) -> ShellSession:
        with self._lock:
            if thread_id not in self._sessions:
                self._sessions[thread_id] = ShellSession(working_dir)
            return self._sessions[thread_id]

    def kill_session(self, thread_id: str) -> None:
        with self._lock:
            self._sessions.pop(thread_id, None)

    def kill_all(self) -> None:
        with self._lock:
            self._sessions.clear()


# Global session manager
_session_manager = ShellSessionManager()


def get_session_manager() -> ShellSessionManager:
    """Return the global session manager (for cleanup from UI code)."""
    return _session_manager


# ═════════════════════════════════════════════════════════════════════════════
# SHELL HISTORY PERSISTENCE
# ═════════════════════════════════════════════════════════════════════════════

def _load_history() -> dict[str, list[dict]]:
    if _HISTORY_PATH.exists():
        try:
            return json.loads(_HISTORY_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _save_history(history: dict[str, list[dict]]) -> None:
    try:
        _HISTORY_PATH.write_text(
            json.dumps(history, default=str), encoding="utf-8"
        )
    except OSError:
        logger.warning("Failed to save shell history", exc_info=True)


def get_shell_history(thread_id: str) -> list[dict]:
    """Get shell history for a thread."""
    return _load_history().get(thread_id, [])


def append_shell_history(thread_id: str, entry: dict) -> None:
    """Append a command entry to shell history for a thread."""
    history = _load_history()
    history.setdefault(thread_id, []).append(entry)
    _save_history(history)


def clear_shell_history(thread_id: str) -> None:
    """Clear shell history for a thread."""
    history = _load_history()
    if thread_id in history:
        del history[thread_id]
        _save_history(history)


# ═════════════════════════════════════════════════════════════════════════════
# SHELL TOOL
# ═════════════════════════════════════════════════════════════════════════════

class ShellTool(BaseTool):

    @property
    def name(self) -> str:
        return "shell"

    @property
    def display_name(self) -> str:
        return "🖥️ Shell"

    @property
    def description(self) -> str:
        return (
            "Execute shell commands on the user's computer. "
            "Use this when the user asks to run terminal commands, install packages, "
            "check system information, run scripts, manage processes, or perform "
            "any task that requires command-line access. "
            "Commands run in a persistent session — cd persists across calls "
            "within the same conversation."
        )

    @property
    def enabled_by_default(self) -> bool:
        return True

    @property
    def config_schema(self) -> dict[str, dict]:
        return {
            "blocked_commands": {
                "label": "Additional blocked patterns (comma-separated)",
                "type": "text",
                "default": "",
            },
            "allow_data_folder": {
                "label": "Let the agent read Row-Bot's data folder (asks each time)",
                "type": "bool",
                "default": False,
            },
        }

    @property
    def destructive_tool_names(self) -> set[str]:
        # Empty — the tool self-gates via interrupt() based on per-command
        # safety classification (safe commands auto-run, others prompt).
        return set()

    @property
    def untrusted_tool_names(self) -> set[str]:
        # Process output is whatever the program printed.
        return {"run_command", "read_terminal", "start_process", "check_process", "stop_process"}

    def _get_developer_workspace_root(
        self,
        thread_id: str = "",
        developer_workspace_id: str = "",
    ) -> str | None:
        """Infer the active Developer workspace for a thread, if one exists."""
        clean_thread_id = str(thread_id or "").strip()
        clean_workspace_id = str(developer_workspace_id or "").strip()
        if not clean_workspace_id and (
            not clean_thread_id or clean_thread_id == "default"
        ):
            return None
        try:
            from row_bot.developer.storage import get_workspace
            from row_bot.threads import _get_thread_developer_workspace

            workspace_id = clean_workspace_id or _get_thread_developer_workspace(
                clean_thread_id
            )
            workspace = get_workspace(workspace_id) if workspace_id else None
        except Exception:
            logger.debug("Could not resolve Developer workspace for shell cwd", exc_info=True)
            return None
        if workspace and workspace.path and os.path.isdir(workspace.path):
            return workspace.path
        return None

    def _get_workspace_root(
        self,
        thread_id: str = "",
        developer_workspace_id: str = "",
    ) -> str:
        """Resolve shell cwd: a Developer thread's code folder, else the workspace folder the file tools use.

        With no workspace chosen in Settings (or the chosen folder missing), it's Row-Bot's default workspace,
        created if need be, never the home folder: the prompt says the shell starts in the workspace.
        """
        developer_root = self._get_developer_workspace_root(
            thread_id,
            developer_workspace_id,
        )
        if developer_root:
            return developer_root
        return str(workspace_folder())

    def _get_runtime_configurable(
        self,
        runtime_config: RunnableConfig | None,
    ) -> Mapping[str, Any]:
        """Return LangChain runtime ``configurable`` values, if available."""
        if isinstance(runtime_config, Mapping):
            configurable = runtime_config.get("configurable")
            if isinstance(configurable, Mapping):
                return configurable
        return {}

    def _get_shell_context_ids(
        self,
        runtime_config: RunnableConfig | None = None,
    ) -> tuple[str, str]:
        """Resolve the current thread and Developer workspace for shell execution."""
        configurable = self._get_runtime_configurable(runtime_config)
        thread_id = str(configurable.get("thread_id") or "").strip()
        developer_workspace_id = str(
            configurable.get("developer_workspace_id") or ""
        ).strip()

        if not thread_id or not developer_workspace_id:
            try:
                from row_bot.developer import tool_context

                thread_id = thread_id or str(tool_context.get_thread_id() or "").strip()
                developer_workspace_id = developer_workspace_id or str(
                    tool_context.get_workspace_id() or ""
                ).strip()
                if thread_id and not developer_workspace_id:
                    developer_workspace_id = str(
                        tool_context.infer_workspace_id_from_thread(thread_id) or ""
                    ).strip()
            except Exception:
                logger.debug("Could not resolve Developer shell context", exc_info=True)

        if not thread_id:
            try:
                from row_bot.agent import _current_thread_id_var

                thread_id = _current_thread_id_var.get() or ""
            except ImportError:
                thread_id = ""

        if not thread_id:
            thread_id = "default"
        return thread_id, developer_workspace_id

    def _get_extra_blocked(self) -> list[re.Pattern]:
        """Parse user-configured additional blocked patterns."""
        raw = self.get_config("blocked_commands", "")
        if not raw:
            return []
        patterns = []
        for part in raw.split(","):
            part = part.strip()
            if part:
                try:
                    patterns.append(re.compile(re.escape(part), re.IGNORECASE))
                except re.error:
                    pass
        return patterns

    def _gate(
        self,
        *,
        command: str,
        classification: str,
        payload: dict[str, Any],
        risks: tuple[str, ...],
        private_description: str,
        blocked_message: str,
    ) -> tuple[str | None, str]:
        """The approval a classified command needs, as run_command asks it: (refusal or None, approval line).

        Safe commands run without asking; the private data folder needs its setting and then
        asks (the reviewer under Auto, allowed under Hands-off); anything else asks by the
        conversation's approval level. Blocked patterns never reach here.
        """
        approval = APPROVAL_NOT_NEEDED_SAFE
        if classification == "private_data":
            refused = private_data_refusal()
            if refused:
                return refused, ""
            mode = normalize_approval_mode(approval_gate.current_approval_mode())
            if mode == "block":
                return f"{BLOCKED_PREFIX}this command reads Row-Bot's private data folder: {command}", ""
            # Asked under Ask; under Auto the reviewer approves it only when the person clearly asked
            # for it; Hands-off allows it (the setting above still has to be on).
            outcome, approval = resolve_approval_line(
                {**payload, "label": "Read Row-Bot's private data?", "description": private_description},
                approval_mode=mode,
                risks=("reads Row-Bot's private data folder (conversations, settings, keys)", *risks[1:]),
            )
            if outcome != "allow":
                return with_approval(approval or APPROVAL_DENIED, "Command cancelled by user."), approval
        if classification == "needs_approval":
            blocked, approval = approval_check(
                payload,
                risks=risks,
                blocked_message=blocked_message,
                cancelled_message="Command cancelled by user.",
            )
            if blocked:
                return blocked, approval
        return None, approval

    def _workspace_root_for(self, runtime_config: RunnableConfig | None) -> str:
        """The workspace this conversation's shell belongs to: what a read-only command may read without asking."""
        return self._get_workspace_root(*self._get_shell_context_ids(runtime_config))

    def _session_for(self, runtime_config: RunnableConfig | None) -> tuple[str, str, ShellSession]:
        """This conversation's id, its shell session's key and the session (the folder ``cd`` left it in)."""
        thread_id, developer_workspace_id = self._get_shell_context_ids(runtime_config)
        working_dir = self._get_workspace_root(thread_id, developer_workspace_id)
        session_key = (
            thread_id
            if thread_id and thread_id != "default"
            else f"developer:{developer_workspace_id}" if developer_workspace_id else "default"
        )
        session = _session_manager.get_session(session_key, working_dir)
        session.own_folder = self._get_developer_workspace_root(thread_id, developer_workspace_id) or ""
        return thread_id, session_key, session

    def execute(
        self,
        command: str,
        runtime_config: RunnableConfig | None = None,
        approval_reason: str = "",
        background: bool = False,
        wait_minutes: int = DEFAULT_WAIT_MINUTES,
    ) -> str:
        """Run a shell command.  Self-gates with ``interrupt()`` for
        non-safe commands. The turn waits *wait_minutes* (at most ``MAX_WAIT_MINUTES``) for it to end
        before it carries on in the background."""
        command = command.strip()
        if not command:
            return "No command provided."

        # ── Safety classification ────────────────────────────────────────
        extra = self._get_extra_blocked()
        own = self._get_developer_workspace_root(*self._get_shell_context_ids(runtime_config)) or ""
        classification = classify_command(command, extra, own_folder=own)

        if classification == "blocked":
            return outside_refusal(command) or workspace_delete_refusal(command, own_folder=own) or (
                f"{BLOCKED_PREFIX}This command matches a blocked pattern and "
                f"cannot be executed: {command}"
            )
        # From the folder this conversation's shell is in now: a relative path counts from there (F5).
        thread_id, session_key, session = self._session_for(runtime_config)
        deletes_workspace, unread_delete = delete_check(command, session.cwd, own_folder=own)
        if deletes_workspace:
            return deletes_workspace
        unread_refusal = _unread_delete_refusal(unread_delete)
        if unread_refusal:
            return unread_refusal
        reads = classification == "safe"
        lookalike = reads and git_reads_a_lookalike(command, session.cwd)
        if classification != "private_data":
            reach = private_data_reach(command, session.cwd)
            if reach is Reach.YES:
                classification = "private_data"
            elif reach is Reach.UNSURE:
                classification = "needs_approval"
        # A read-only command that reaches outside the workspace asks, as the file tools do (5.6 run_cmd).
        outside = classification == "safe" and outside_workspace_reach(
            command, session.cwd, session.cwd, self._workspace_root_for(runtime_config))
        if outside or (classification == "safe" and lookalike):
            classification = "needs_approval"

        risks: tuple[str, ...] = (COMMAND_RISK, *((UNREAD_DELETE_RISK,) if unread_delete else ()),
                                  *((OUTSIDE_WORKSPACE_RISK,) if outside else ()),
                                  *((GIT_LOOKALIKE_RISK,) if lookalike else ()))
        if background:
            risks += (_BACKGROUND_RISK,)
        if _sets_git_identity(command):
            risks += (approval_gate.GIT_IDENTITY_RISK,)
        if _installs_system_software(command):
            # The Auto reviewer passed `winget install` as "a necessary step" of a video (D3): never its call.
            risks += (approval_gate.SYSTEM_INSTALL_RISK,)
        review_files = scripts_run_by(command, session.cwd)
        refusal, approval = self._gate(
            command=command,
            classification=classification,
            payload={
                "tool": "run_command",
                "label": "Run shell command",
                "description": (f"Run shell command: {command}" + (UNREAD_DELETE_LINE if unread_delete else "")
                                + (GIT_LOOKALIKE_LINE if lookalike else "")),
                "approval_reason": approval_reason,
                "args": {"command": command},
                # Where it runs, by the folder's name only, as Settings names it (U7).
                "folder": Path(session.cwd).name or session.cwd,
                # And the folder itself, for a standing rule's scope (never shown, never to the reviewer).
                "folder_path": str(session.cwd),
                # The scripts it runs, which the Auto reviewer reads whole (J4; never shown on the card).
                "review_files": review_files,
            },
            risks=risks,
            private_description=(
                "This reads Row-Bot's private data folder (conversations, settings, keys): "
                f"{command}"
            ),
            blocked_message=(
                f"{BLOCKED_PREFIX}This command requires approval and cannot run "
                f"in Block approval mode: {command}"
            ),
        )
        if refusal:
            return refusal
        if approval.startswith(REVIEWER_APPROVAL) and _scripts_changed(review_files):
            # Workspace writes don't wait for a review: the script may have changed while it was read (J4).
            return with_approval(APPROVAL_REVIEWED_SCRIPT_CHANGED,
                                 "Run the command again to have the script reviewed as it is now.")
        # A command using ffmpeg on a computer without one gets Row-Bot's own, asked once (5.3.1 A1): once
        # downloaded it's on every command's PATH.
        if _FFMPEG_COMMAND.search(command):
            from row_bot import ffmpeg_runtime

            if ffmpeg_runtime.find() is None:
                found, line = ffmpeg_runtime.ensure("command", "run_command")
                if found is None:
                    return with_approval(approval, f"$ {command}\n{line}")
        missing = _python_missing(command, "run_command")
        if missing:
            return with_approval(approval, f"$ {command}\n{missing}")

        # ── Execute ──────────────────────────────────────────────────────
        try:
            added = _added_to_git(classification, reads, lookalike)
        except ValueError as exc:
            return with_approval(approval, f"{BLOCKED_PREFIX}{exc}")
        try:
            minutes = _wait_minutes(wait_minutes)
            seconds = _wait_seconds(minutes)
            result = session.run_command(command, timeout=seconds, conversation_id=thread_id,
                                         background=background,
                                         env=added)
        except Exception as exc:
            from row_bot.background_processes import ProcessStartError

            if not isinstance(exc, ProcessStartError):
                raise
            return with_approval(approval, f"$ {command}\nError: {exc}")

        # Persist to history
        result["timestamp"] = datetime.now().isoformat()
        append_shell_history(session_key, result)

        # Format for LLM
        output = result["output"]
        exit_code = result["exit_code"]
        duration = result["duration"]
        cwd = result["cwd"]

        if result.get("process_id"):
            return with_approval(approval, _carried_on_text(result, started=background, waited_seconds=seconds,
                                                                  run_nearly_over=seconds < minutes * 60))

        parts = [f"$ {command}"]
        if output:
            # Long output keeps its head and tail here; the whole of it stays readable by handle.
            from row_bot.tool_outputs import COMMAND_OUTPUT_CHARS, bounded

            parts.append(bounded(output, tool_name="run_command", max_chars=COMMAND_OUTPUT_CHARS))
        parts.append(f"\n[Exit code: {exit_code} | Duration: {duration}s | cwd: {cwd}]")

        return with_approval(approval, "\n".join(parts))

    # ── Background processes (F1) ────────────────────────────────────────

    def start_process(
        self,
        command: str,
        folder: str = "",
        env: dict[str, str] | None = None,
        name: str = "",
        approval_reason: str = "",
        runtime_config: RunnableConfig | None = None,
    ) -> str:
        """Start a program that keeps running in the background; asks first like run_command."""
        from row_bot import background_processes as processes
        from row_bot.data_paths import is_private_data_path

        command = str(command or "").strip()
        if not command:
            return "No command provided."
        try:
            variables = processes.check_environment(env)
        except ValueError as exc:
            return f"Error: {exc}"
        thread_id, session_key, session = self._session_for(runtime_config)
        where = Path(session.cwd)
        if str(folder or "").strip():
            chosen = Path(os.path.expanduser(str(folder).strip()))
            where = chosen if chosen.is_absolute() else where / chosen
        try:
            where = where.resolve()
        except OSError:
            pass
        if not where.is_dir():
            return f"Error: the folder {where} doesn't exist. Pass an existing folder, or leave it out to use {session.cwd}."

        # Classified exactly like run_command; the variables' values count as part of the command.
        whole = "\n".join([command, *variables.values()])
        own = session.own_folder
        deletes_workspace, unread_delete = delete_check(command, where, own_folder=own)
        classification = "blocked" if deletes_workspace else classify_apart_from_deletes(
            whole, self._get_extra_blocked(), cwd=where)
        if classification == "blocked":
            return outside_refusal(whole) or deletes_workspace or (
                f"{BLOCKED_PREFIX}This command matches a blocked pattern and "
                f"cannot be executed: {command}"
            )
        if classification != "blocked" and is_private_data_path(where):
            classification = "private_data"
        # The folder it starts in is the model's choice: only the workspace and the shell's own folder are inside.
        outside = classification == "safe" and outside_workspace_reach(
            whole, where, session.cwd, self._workspace_root_for(runtime_config))
        reads = classify_command(whole) == "safe"
        lookalike = reads and git_reads_a_lookalike(command, where)
        # Git also takes its folder, its settings and programs from variables.
        if outside or (classification == "safe" and variables and (
                runs_git(command) or any(name.upper().startswith("GIT_") for name in variables))):
            classification = "needs_approval"
        label = " ".join(str(name or "").split())[: processes.MAX_NAME_CHARS]
        unread_refusal = _unread_delete_refusal(unread_delete)
        if unread_refusal:
            return unread_refusal
        payload = start_process_approval(command, str(where), variables, label, approval_reason)
        if unread_delete:
            payload["description"] = str(payload.get("description") or "") + UNREAD_DELETE_LINE
        if lookalike:
            payload["description"] = str(payload.get("description") or "") + GIT_LOOKALIKE_LINE
        refusal, approval = self._gate(
            command=command,
            classification=classification,
            payload=payload,
            risks=(
                COMMAND_RISK,
                *((UNREAD_DELETE_RISK,) if unread_delete else ()),
                *((OUTSIDE_WORKSPACE_RISK,) if outside else ()),
                *((GIT_LOOKALIKE_RISK,) if lookalike else ()),
                _BACKGROUND_RISK,
                *((approval_gate.GIT_IDENTITY_RISK,) if _sets_git_identity(command) else ()),
            ),
            private_description=(
                "This starts a background process that reads Row-Bot's private data folder "
                f"(conversations, settings, keys): {command}"
            ),
            blocked_message=(
                f"{BLOCKED_PREFIX}This command requires approval and cannot start "
                f"in Block approval mode: {command}"
            ),
        )
        if refusal:
            return refusal
        missing = _python_missing(command, "start_process")
        if missing:
            return with_approval(approval, missing)
        try:
            added = _added_to_git(classification, reads, lookalike)
        except ValueError as exc:
            return with_approval(approval, f"{BLOCKED_PREFIX}{exc}")
        try:
            record = processes.start(
                thread_id,
                shell_argv(command, cwd=where, own_folder=own, report_cwd=False),
                command=command,
                folder=str(where),
                kind="process",
                env=variables,
                own_env=added,
                name=label,
            )
        except (processes.ProcessLimitError, processes.ProcessStartError) as exc:
            return with_approval(approval, f"Error: {exc}")
        # Its first moments: until it ends, prints a local address, or a few seconds pass.
        deadline = time.monotonic() + START_WATCH_SECONDS
        while time.monotonic() < deadline and not record.urls:
            if processes.wait(record, 0.1):
                break
        _saw_output(record)
        return with_approval(approval, process_text(record, lines=40, conversation_id=thread_id))

    def check_process(
        self,
        process_id: str = "",
        lines: int = 40,
        runtime_config: RunnableConfig | None = None,
    ) -> str:
        """A background process's status and the end of its output, or this conversation's list."""
        from row_bot import background_processes as processes

        thread_id, _key, _session = self._session_for(runtime_config)
        process_id = str(process_id or "").strip()
        if not process_id:
            return processes_list_text(thread_id)
        record = processes.get(process_id)
        if record is None or record.conversation_id != thread_id:
            return (f"No background process {process_id!r} in this conversation. "
                    "Call check_process without a process_id to list them.")
        _wait_for_news(record)
        _saw_output(record)
        return process_text(record, lines=lines, conversation_id=thread_id, spill_full=True)

    def stop_process(self, process_id: str, runtime_config: RunnableConfig | None = None) -> str:
        """Stop a background process of this conversation and everything it started."""
        from row_bot import background_processes as processes

        thread_id, _key, _session = self._session_for(runtime_config)
        process_id = str(process_id or "").strip()
        record = processes.get(process_id)
        if record is None or record.conversation_id != thread_id:
            return (f"No background process {process_id!r} in this conversation. "
                    "Call check_process without a process_id to list them.")
        if record.running:
            processes.stop(process_id, by="agent")
            processes.wait(record, 15)
        return process_text(record, lines=10, conversation_id=thread_id)

    def as_langchain_tools(self) -> list:
        """Return ``run_command``, ``read_terminal`` and the background process tools."""
        tool_instance = self

        def guarded(call):
            try:
                return call()
            except Exception as exc:
                from langgraph.errors import GraphInterrupt
                if isinstance(exc, GraphInterrupt):
                    raise
                logger.error("Shell tool error: %s", exc, exc_info=True)
                return f"Error executing command: {exc}"

        def run_command(
            command: str,
            approval_reason: str = "",
            background: bool = False,
            wait_minutes: int = DEFAULT_WAIT_MINUTES,
            config: RunnableConfig = None,
        ) -> str:
            """Execute a shell command on the user's computer.

            Commands run in a persistent session — cd, environment changes,
            etc. persist across calls within the same conversation.
            Safe commands (ls, pwd, git status, …) run automatically;
            other commands require user approval.

            Args:
                command: The shell command to execute
                        (e.g. 'ls -la', 'pip install requests',
                         'git status').
                approval_reason: One short user-facing sentence explaining
                        why this command is needed if approval is required.
                background: Start it as a background process and return at
                        once, for a command that takes long (a build, a
                        download). A command still running after its wait
                        carries on in the background anyway.
                wait_minutes: How long to wait for it here: 2 by default, up
                        to 10 for a build or a test run.
            """
            return guarded(lambda: tool_instance.execute(
                command,
                runtime_config=config,
                approval_reason=approval_reason,
                background=bool(background),
                wait_minutes=wait_minutes,
            ))

        def start_process(
            command: str,
            folder: str = "",
            env: dict[str, str] | None = None,
            name: str = "",
            approval_reason: str = "",
            config: RunnableConfig = None,
        ) -> str:
            return guarded(lambda: tool_instance.start_process(
                command, folder=folder, env=env, name=name, approval_reason=approval_reason,
                runtime_config=config,
            ))

        def check_process(process_id: str = "", lines: int = 40, config: RunnableConfig = None) -> str:
            return guarded(lambda: tool_instance.check_process(process_id, lines=lines, runtime_config=config))

        def stop_process(process_id: str, config: RunnableConfig = None) -> str:
            return guarded(lambda: tool_instance.stop_process(process_id, runtime_config=config))

        def read_terminal(lines: int = 50) -> str:
            """Read recent output from the user's interactive terminal.

            This reads the scrollback buffer of the user's xterm.js
            terminal — both user-typed commands and replayed agent
            command results.  Use when the user says "look at my
            terminal" or "what does the terminal show".

            Args:
                lines: Number of recent lines to return (default 50,
                       max 500).  Increase for verbose output.
            """
            try:
                from row_bot.terminal_bridge import TerminalBridge
                bridge = TerminalBridge.get_instance()
                output = bridge.read_output(lines=lines)
                if not output.strip():
                    return "(Terminal is empty — no recent output)"
                return output
            except Exception as exc:
                logger.debug("read_terminal error: %s", exc)
                return f"Could not read terminal: {exc}"

        return [
            StructuredTool.from_function(
                func=run_command,
                name="run_command",
                description=(
                    "Run a shell command on this computer (cd persists). Safe ones run at once; others ask "
                    "the person: give approval_reason, one short sentence. It waits 2 minutes, or wait_minutes "
                    "up to 10 for a build or a test run; one still running then (or "
                    "background=true) carries on in the background. For a server or watcher, use start_process."
                ),
            ),
            StructuredTool.from_function(
                func=start_process,
                name="start_process",
                args_schema=_StartProcessInput,
                description=(
                    "Start a program that keeps running (a dev server or watcher): use it, not run_command, for "
                    "anything that serves or watches. Asks like run_command. Returns its process_id, first output "
                    "and local address. Stop one used for a preview when done."
                ),
            ),
            StructuredTool.from_function(
                func=check_process,
                name="check_process",
                args_schema=_CheckProcessInput,
                description=(
                    "A background process of this conversation: running or not, exit code, run time, local "
                    "address and last output lines; waits up to 60 s for new output or its end. Without a "
                    "process_id, all of them."
                ),
            ),
            StructuredTool.from_function(
                func=stop_process,
                name="stop_process",
                args_schema=_StopProcessInput,
                description=(
                    "Stop a background process of this conversation and everything it started. "
                    "Needs no approval."
                ),
            ),
            StructuredTool.from_function(
                func=read_terminal,
                name="read_terminal",
                description=(
                    "Read recent output from the user's terminal. Returns "
                    "the last N lines of plain text visible in the terminal. "
                    "Use when the user references terminal content or you "
                    "need to inspect what a previous command produced. "
                    "Default 50 lines, max 500."
                ),
            ),
        ]


# ═════════════════════════════════════════════════════════════════════════════
# BACKGROUND PROCESS TEXT
# ═════════════════════════════════════════════════════════════════════════════

OUTSIDE_WORKSPACE_RISK = "reaches files outside the workspace"
GIT_LOOKALIKE_RISK = "runs Git in a folder whose own files can pass for a repository, with settings of its own"
GIT_UNKNOWN_FOLDER_RISK = "runs Git in a folder that Row-Bot doesn't know, with the settings kept there"
GIT_UNKNOWN_FOLDER_LINE = "\nRow-Bot can't tell which folder that terminal is in, so it can't check what Git would use there."
GIT_LOOKALIKE_LINE = "\nThis folder's own files look like a Git repository, and Git would use the settings in them."
_BACKGROUND_RISK = "keeps running in the background after this reply, until it ends, is stopped or Row-Bot quits"
# start_process watches a new process this long for an early failure or its local address.
START_WATCH_SECONDS = 5.0
_TAIL_CHARS = 6_000
# check_process on a running process with no new output since the last look waits for news, as agent_wait waits
# for its helper: at most agent_wait's own wait a call (its timeout_seconds, 60 s), and at once on new output, the
# end, or the turn's Stop, which it looks at every CHECK_PROCESS_WAIT_STEP seconds.
CHECK_PROCESS_WAIT_SECONDS = 60.0
CHECK_PROCESS_WAIT_STEP = 0.1
_monotonic = time.monotonic
# Where each process's output stood when the agent last saw it (start_process or check_process), in memory only.
_SEEN_OUTPUT: dict[str, int] = {}
_SEEN_LOCK = threading.Lock()


def _saw_output(record) -> None:
    with _SEEN_LOCK:
        if record.running:
            _SEEN_OUTPUT[record.process_id] = record.log.written
        else:
            _SEEN_OUTPUT.pop(record.process_id, None)


def _wait_for_news(record) -> None:
    """Wait while *record* runs with nothing new since the agent last saw it: up to CHECK_PROCESS_WAIT_SECONDS."""
    from row_bot import background_processes as processes
    from row_bot.cancellation import current_cancellation_scope

    with _SEEN_LOCK:
        seen = _SEEN_OUTPUT.get(record.process_id)
    # A process with no tracked handle (still starting, or already retired) has nothing to wait on: answer now
    # rather than spin.
    if seen is None or record.tracked is None:
        return
    scope = current_cancellation_scope()
    deadline = _monotonic() + CHECK_PROCESS_WAIT_SECONDS
    while record.running and record.log.written == seen:
        remaining = deadline - _monotonic()
        if remaining <= 0 or (scope is not None and scope.is_cancelled()):
            return
        if processes.wait(record, min(CHECK_PROCESS_WAIT_STEP, remaining)):
            return


class _StartProcessInput(BaseModel):
    command: str = Field(description="As typed in the shell, e.g. 'npm run dev'.")
    folder: str = Field(default="", description="Empty: the shell's current folder.")
    env: dict[str, str] = Field(default_factory=dict, description="Extra environment variables.")
    name: str = Field(default="", description="e.g. 'Dev server'.")
    approval_reason: str = Field(default="", description="One short sentence for the person, if it asks.")


class _CheckProcessInput(BaseModel):
    process_id: str = Field(default="", description="proc-…; empty lists them.")
    lines: int = Field(default=40, description="Last output lines, at most 200.")


class _StopProcessInput(BaseModel):
    process_id: str = Field(description="proc-…")


def start_process_approval(
    command: str, folder: str, variables: dict[str, str], name: str, approval_reason: str,
) -> dict[str, Any]:
    """The approval request for starting a background process: what runs, with what, and where.

    The command leads; the folder comes last, where a long path doesn't hide the rest.
    """
    what = f"Start “{name}” in the background" if name else "Start in the background"
    description = f"{what}: {command}"
    if variables:
        shown = ", ".join(f"{key}={value[:40]}{'…' if len(value) > 40 else ''}" for key, value in variables.items())
        description += f" with {shown}"
    description += f". It keeps running after this reply until it's stopped or Row-Bot quits. Folder: {folder}"
    args: dict[str, Any] = {"command": command, "folder": folder}
    if variables:
        args["env"] = sorted(variables)
    return {
        "tool": "start_process",
        "label": "Start a background process",
        "description": description,
        "approval_reason": approval_reason,
        "args": args,
    }


def _status_words(record) -> str:
    from row_bot.background_processes import duration_words

    took = duration_words(record.runtime_seconds())
    status = record.status
    if status == "running":
        return f"running for {took}"
    if status == "stopping":
        return "stopping"
    if status == "finished":
        return f"finished (exit code 0) after {took}"
    if status == "failed":
        code = record.exit_code
        return f"failed ({'exit code ' + str(code) if code is not None else 'it could not start'}) after {took}"
    who = {"you": "by the person", "agent": "by you", "quit": "when Row-Bot quit",
           "restart": "when Row-Bot restarted", "conversation": "with its conversation",
           "limit": "at the limit"}.get(record.stopped_by, "")
    return f"stopped {who} after {took}".replace("  ", " ")


def process_text(record, *, lines: int, conversation_id: str, spill_full: bool = False) -> str:
    """A background process for the agent: its handle line first, then what it runs and its output."""
    from row_bot import background_processes as processes
    from row_bot.tool_outputs import READER_TOOL_NAME, spill

    lines = max(1, min(int(lines or 40), 200))
    parts = [f"Background process {record.process_id}: {_status_words(record)}."]
    parts.append(f"$ {record.command}")
    parts.append(f"Folder: {record.folder}")
    if record.name:
        parts.append(f"Name: {record.name}")
    if record.env_names:
        parts.append("Environment: " + ", ".join(record.env_names))
    served = processes.addresses(record)
    if served:
        listening = set(record.ports)
        parts.append("Serving: " + ", ".join(
            f"{url}{' (listening)' if int(url.rsplit(':', 1)[1]) in listening else ''}" for url in served))
    tail, earlier = record.log.tail(_TAIL_CHARS)
    shown = tail.splitlines()[-lines:]
    more = earlier or len(tail.splitlines()) > len(shown)
    if shown:
        parts.append(f"Last {len(shown)} lines of output:" if more else "Output:")
        parts.append("\n".join(shown))
    else:
        parts.append("No output yet." if record.running else "No output.")
    if more and spill_full:
        text, dropped = record.log.text()
        handle = spill(text, thread_id=conversation_id, source="check_process")
        if handle:
            note = " (earlier output is no longer kept)" if dropped else ""
            parts.append(f"[The whole output so far{note} is {len(text):,} characters, saved as {handle}: "
                         f'read it with {READER_TOOL_NAME}(handle="{handle}", offset=0).]')
    elif more:
        parts.append(f'[More output: check_process(process_id="{record.process_id}") saves all of it for reading.]')
    if record.running:
        parts.append(f'Check it with check_process(process_id="{record.process_id}"); stop it with '
                     f'stop_process(process_id="{record.process_id}"). {_WHEN_IT_STOPS}')
    return "\n".join(parts)


def _wait_minutes(value: object) -> int:
    """run_command's wait in minutes: the model's number, within 1 and ``MAX_WAIT_MINUTES``."""
    try:
        minutes = int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return DEFAULT_WAIT_MINUTES
    return max(1, min(MAX_WAIT_MINUTES, minutes))


def _wait_seconds(minutes: int) -> float:
    """run_command's wait: *minutes*, ended early in a headless run whose --timeout comes first."""
    seconds = float(minutes * 60)
    if _RUN_ENDS_AT is not None:
        left = _RUN_ENDS_AT - time.monotonic() - _RUN_END_MARGIN_SECONDS
        seconds = max(float(_SHORTEST_WAIT_SECONDS), min(seconds, left))
    return seconds


def _carried_on_text(result: dict, *, started: bool, waited_seconds: float, run_nearly_over: bool = False) -> str:
    """run_command's result for a command that carries on in the background (F6)."""
    process_id = str(result["process_id"])
    seconds = int(waited_seconds)
    waited = (f"{seconds // 60} {'minute' if seconds == 60 else 'minutes'}" if seconds % 60 == 0 else
              f"{seconds} seconds")
    if started:
        lead = "started in the background"
    elif run_nearly_over:  # A headless run's --timeout comes first.
        lead = f"still running after {waited}; this run has under a minute left, so it carries on in the background"
    else:
        lead = f"still running after {waited}, so it carries on in the background"
    parts = [f"Background process {process_id}: {lead}.", f"$ {result['command']}"]
    output = str(result.get("output") or "").rstrip()
    if output:
        shown = output.splitlines()[-20:]
        parts.append("Output so far (last lines):" if len(shown) < len(output.splitlines()) else "Output so far:")
        parts.append("\n".join(shown))
    parts.append(f'Check it with check_process(process_id="{process_id}"); stop it with '
                 f'stop_process(process_id="{process_id}"). {_WHEN_IT_STOPS}')
    parts.append(f"\n[Exit code: still running | Duration: {result['duration']}s | cwd: {result['cwd']}]")
    return "\n".join(parts)


def processes_list_text(conversation_id: str) -> str:
    """This conversation's background processes, for the agent."""
    from row_bot import background_processes as processes

    records = processes.list_processes(conversation_id)
    if not records:
        return "No background processes in this conversation. Start one with start_process."
    running = sum(record.running for record in records)
    lines = [f"Background processes in this conversation ({running} running, at most "
             f"{processes.MAX_RUNNING_PER_CONVERSATION} at once):"]
    for record in records[:20]:
        served = processes.addresses(record) if record.running else []
        lines.append(" · ".join(filter(None, (
            f"- {record.process_id}", _status_words(record), record.name, record.command[:200],
            ", ".join(served),
        ))))
    if len(records) > 20:
        lines.append(f"…and {len(records) - 20} older ones.")
    return "\n".join(lines)


registry.register(ShellTool())
