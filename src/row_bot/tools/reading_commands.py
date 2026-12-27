"""Which command lines only read, by the shell that runs them.

``shell_tool`` and ``developer.runtime`` let a command that only reads run without asking. Two things decide that here:

* ``pipeline`` splits a line as one shell does: sh, fish, PowerShell and cmd each have their own quotes, escapes and
  comments. A line it isn't sure of is None, and None never only reads.
* ``only_reads`` looks each command up in a list of commands that read and the options of each that do nothing else.
  An option that isn't on the list asks, whether or not it would have written anything.

Several shells may run the same line (a terminal's shell isn't known, a container has sh): then it only reads when it
does in each of them. Nothing here runs a command or knows the approval levels.
"""

from __future__ import annotations

import os
import platform
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

SH, FISH, POWERSHELL, CMD = "sh", "fish", "powershell", "cmd"


def shells_here() -> tuple[str, ...]:
    """The shell ``run_command`` starts on this computer."""
    if platform.system() == "Windows":
        return (POWERSHELL,)
    name = Path(os.environ.get("SHELL") or "/bin/bash").name.lower()
    return (FISH,) if name == "fish" else (POWERSHELL,) if name in ("pwsh", "powershell") else (SH,)


def terminal_shells(app: str) -> tuple[str, ...]:
    """The shells a command typed into the terminal *app* may reach: any that this computer has, unless its name says."""
    name = re.sub(r"[^a-z]", "", app.lower().removesuffix(".exe"))
    if name in ("powershell", "windowspowershell", "pwsh"):
        return (POWERSHELL,)
    if name in ("cmd", "commandprompt"):
        return (CMD,)
    if name in ("mintty", "gitbash"):
        return (SH,)
    return (POWERSHELL, CMD, SH) if platform.system() == "Windows" else tuple(dict.fromkeys((*shells_here(), SH)))


# ── Splitting a line ─────────────────────────────────────────────────────────

class Word(str):
    """A word of a command as its program gets it. ``pattern``: it starts with an unquoted wildcard, so the shell may
    put any file name in its place. ``quoted``: it starts with a quote."""

    pattern = False
    quoted = False


# PowerShell reads these as quotes and dashes, and the other shells as plain characters.
_LOOKALIKE_QUOTES = frozenset("\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f")
_LOOKALIKE_DASHES = frozenset("\u2013\u2014\u2015")
# Outside quotes these chain, run in the background, redirect, open a subshell, a script block or a list of words.
_OPERATORS = {
    SH: frozenset(";&<>(){}`"),
    FISH: frozenset(";&<>(){}`"),
    POWERSHELL: frozenset(";&<>(){}`"),
    CMD: frozenset("&<>"),
}
# Discarding output is the one redirect a command that only reads may use.
_DISCARD = {
    SH: re.compile(r">>?[ \t]*(/dev/null|\$null)(?=[ \t|]|$)", re.IGNORECASE),
    CMD: re.compile(r">>?[ \t]*(nul|/dev/null|\$null)(?=[ \t|]|$)", re.IGNORECASE),
}
# cmd puts a variable's value there, also inside quotes; "%h %an" names none.
_CMD_VARIABLE = re.compile(r"%[A-Za-z_]\w*(?:\(x86\))?[%:]|![^!\s]+!", re.IGNORECASE)
# The number of the stream that a redirect is for, straight before it.
_STREAM = {
    SH: re.compile(r"(?:^|(?<=[ \t]))\d>"),
    POWERSHELL: re.compile(r"(?:^|(?<=[ \t]))[1-6*]>"),
}
_VARIABLE = re.compile(r"\$[\w{(@?:$!#*^\[-]")
# The home and the current folder, which start a path and never an option.
_FOLDER_VARIABLE = re.compile(r"\$(?:HOME|PWD|\{HOME\}|\{PWD\}|env:USERPROFILE|env:HOME)(?=[\\/\"' \t]|$)", re.IGNORECASE)
# What makes PowerShell read a word in another way: a variable's values ("@name") and everything after "--%" as it is.
_POWERSHELL_WORD = re.compile(r"@[^~\d\s]|--%")

# Where-Object with a script block that only compares the item's properties with plain values
# ("{ $_.LastWriteTime -gt (Get-Date).AddDays(-1) -and $_.Name -like '*.log' }"). A command, a method call, a
# variable or an expanding string in it could run anything, so those still ask.
_WHERE_FILTER = re.compile(r"where-object[ \t]+(-filterscript[ \t]+)?\{(?P<body>[^{}]*)\}[ \t]*(?=\||$)", re.IGNORECASE)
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
_WHERE = "where-object {}"  # The name of a part that is such a block.


def _folder_variable(line: str, at: int, shell: str) -> re.Match[str] | None:
    known = _FOLDER_VARIABLE.match(line, at)
    return known if known and (shell == POWERSHELL or known[0].strip("${}") in ("HOME", "PWD")) else None


def _where_filter(line: str, at: int, shell: str) -> int:
    """Where a Where-Object block that only compares ends, or 0 when none starts *at*."""
    match = _WHERE_FILTER.match(line, at)
    if match is None or not _LOOKALIKE_QUOTES.isdisjoint(match[0]) or (shell == CMD and re.search(r"[&|<>^%]", match[0])):
        return 0
    body, position = match["body"], 0
    while position < len(body):
        token = _WHERE_TOKEN.match(body, position)
        if token is None:
            return 0
        position = token.end()
    return match.end()


def _quoted(line: str, i: int, shell: str, folders: bool) -> tuple[str, int] | None:
    """The text of the quoted string that starts at *i* and where it ends, or None when that isn't certain."""
    quote, text = line[i], []
    double = quote == '"'
    i += 1
    while i < len(line):
        char = line[i]
        if char in _LOOKALIKE_QUOTES:
            return None  # PowerShell ends the string here.
        if char == quote:
            if line[i + 1:i + 2] != quote:
                return "".join(text), i + 1
            if double or shell == FISH:
                return None  # A doubled quote is one quote to PowerShell and two strings to sh.
            text.append(quote if shell == POWERSHELL else "")
            i += 2
            continue
        if char == "\\" and shell != POWERSHELL:
            following = line[i + 1:i + 2]
            if following == quote and (double or shell == FISH):
                return None  # Escaped here, and the end of the string to another shell.
            if following and following in ("\\$" if double else "\\") and shell != CMD and (double or shell == FISH):
                text.append(following)
                i += 2
                continue
        if double:
            if shell == CMD:
                if _CMD_VARIABLE.match(line, i):
                    return None
            elif char == "`":
                return None
            elif folders and not text and (known := _folder_variable(line, i, shell)):
                text.append(known[0])
                i = known.end()
                continue
            elif _VARIABLE.match(line, i):
                return None
        text.append(char)
        i += 1
    return None


def pipeline(line: str, shell: str, *, typed: bool = False, folders: bool = False) -> list[list[Word]] | None:
    """The commands that *line* pipes one into the next, each as its words; None for a line that does more (chains,
    redirects, substitutes, uses a variable) or that *shell* may read in another way than it looks.

    *typed*: into a terminal, where sh also reads "!" as an earlier command. *folders*: a path may start with the
    variable of the home or the current folder, which stays in the word as written.
    """
    line = line.strip(" \t")
    if not line:
        return None
    parts: list[list[Word]] = [[]]
    word: list[str] = []
    in_word = pattern = quoted = False
    i, end = 0, len(line)

    def end_word() -> None:
        nonlocal in_word, pattern, quoted
        if in_word:
            made = Word("".join(word))
            made.pattern, made.quoted = pattern, quoted
            parts[-1].append(made)
        word.clear()
        in_word = pattern = quoted = False

    while i < end:
        char = line[i]
        if char in " \t":
            end_word()
            i += 1
            continue
        if not char.isprintable() or char in _LOOKALIKE_QUOTES:
            return None
        if not in_word:
            if len(parts) > 1 and not parts[-1] and (after := _where_filter(line, i, shell)):
                parts[-1].append(Word(_WHERE))
                i = after
                continue
            if char == "#" or (shell == POWERSHELL and (char in _LOOKALIKE_DASHES or _POWERSHELL_WORD.match(line, i))) or (
                    shell == FISH and char == "^"):
                return None  # A comment, a parameter, a variable's values or, in an old fish, a redirect.
            if stream := _STREAM.get(shell, _STREAM[SH]).match(line, i):
                i = stream.end() - 1
                char = ">"
        if char == ">" and in_word and shell == POWERSHELL:
            return None  # Part of the word there, and a redirect elsewhere.
        if char == ">" and not in_word and len(parts) > 1 and not parts[-1]:
            return None  # PowerShell takes it for the next command's name.
        if char == ">" and (null := _DISCARD.get(shell, _DISCARD[SH]).match(line, i)):
            end_word()
            i = null.end()
            continue
        if shell == POWERSHELL and in_word and line[i - 1] == ":" and (char == "-" or char in _LOOKALIKE_DASHES):
            return None  # Inside a list ("a,-n:-x") what follows the colon is a word of its own, so an option.
        if char == "|":
            end_word()
            if not parts[-1] or line[i + 1:i + 2] in ("|", "&"):
                return None
            parts.append([])
            i += 1
            continue
        if folders and not in_word and shell != CMD and (known := _folder_variable(line, i, shell)):
            word.append(known[0])
            in_word = True
            i = known.end()
            continue
        if shell == CMD and _CMD_VARIABLE.match(line, i):
            return None
        if shell == CMD and char == "^":  # The next character as it is.
            if line[i + 1:i + 2] in ("", "^", '"', " ", "\t"):
                return None
            word.append(line[i + 1])
            in_word = True
            i += 2
            continue
        if char in _OPERATORS[shell] or (shell != CMD and (_VARIABLE.match(line, i) or line[i:i + 2] in ("$'", '$"'))):
            return None  # sh reads escapes inside $'…'.
        if typed and char == "!" and shell == SH and line[i + 1:i + 2] not in ("", " ", "\t", "="):
            return None
        if char == '"' or (char == "'" and shell != CMD):
            read = _quoted(line, i, shell, folders and not word)
            if read is None or (typed and shell == SH and char == '"' and "!" in read[0]):
                return None
            # PowerShell also starts a word after a list's comma and a parameter's colon ('a,"b"--c' is two words).
            option = shell == POWERSHELL and in_word and re.search(r"(^|,)-", "".join(word))
            if option and line[i - 1] == ".":
                return None  # A dot ends an option there, and the quoted text is a word of its own.
            starts = not in_word or (shell == POWERSHELL and (line[i - 1] == "," or (line[i - 1] == ":" and option)))
            if shell == POWERSHELL and in_word and line[i - 1] == ":" and read[0].startswith("-"):
                return None  # As below.
            quoted = quoted or not in_word
            if shell == POWERSHELL and ("".join(word).rpartition(",")[2] == "." or (starts and line[read[1]:read[1] + 1] in tuple(".[:"))):
                return None  # A property of the quoted text.
            word.append(read[0])
            in_word = True
            i = read[1]
            if starts and shell == POWERSHELL:
                end_word()  # What follows the quote there is the next word.
            continue
        if char == "\\":
            following = line[i + 1:i + 2]
            if shell in (SH, FISH):
                # Before a quote or an operator it changes what the rest of the line is; at the end it joins the next.
                if not following or not following.isprintable() or following in "'\"#|$" or following in _OPERATORS[SH] or (
                        shell == FISH and following.isalnum()):
                    return None
                in_word = True
                word.append(following)
                i += 2
                continue
            if following == '"':
                return None  # To the program that gets the word, this quote is escaped.
        if char in "*?[" and not "".join(word):
            pattern = True
        word.append(char)
        in_word = True
        i += 1
    if shell == POWERSHELL and line.endswith(","):
        return None  # The next line goes on with this list.
    end_word()
    return parts if parts[-1] else None


# ── Commands that only read ──────────────────────────────────────────────────

_PLAIN_NUMBER = re.compile(r"-\d+")
_COUNT_VALUE = re.compile(r"[\d.,]+")


@dataclass(frozen=True)
class _Reads:
    """The options of a command that only reads; any other asks."""

    flags: str = ""  # One-letter options, alone or together ("-la").
    values: str = ""  # One-letter options with a value: the rest of the word, or the next one.
    long: frozenset[str] = frozenset()  # "--name" or "--name=value", without the dashes, as written.
    parameters: frozenset[str] = frozenset()  # PowerShell's "-Name", in any case and also shortened.
    numbers: bool = False  # "-20".
    slash: frozenset[str] | None = None  # Windows' "/x" options; None for a program with none that does more.
    plain: re.Pattern[str] | None = None  # What a word that isn't an option may be; None for anything.
    # It has options that write or run a program, which aren't on these lists. A wildcard mustn't turn a file's name
    # into one, and a word after an option isn't taken for its value on trust, except after *takes*.
    writes: bool = False
    takes: str = ""
    ends: bool = True  # "--" ends its options.
    # For a program that reads its options itself, not as getopt does. *counts*: after one of these it reads a number
    # and then goes on with more options ("less -j5oNAME" writes NAME), also in the next word, so only a number may
    # follow. *last*: its value is always a later word, so other letters after it are options ("tree -Po").
    counts: frozenset[str] = frozenset()
    last: str = ""

    def allows(self, args: list[Word], folder: Path | None, shell: str) -> bool:
        # "sort -o" is the program's own option where sort isn't PowerShell's Sort-Object.
        parameters = self.parameters if shell == POWERSHELL or not self.writes else frozenset()
        skip = counted = False
        for index, arg in enumerate(args):
            if counted and not _COUNT_VALUE.fullmatch(arg):
                return False
            counted = False
            if self.writes and arg.pattern and not _no_file_looks_like_an_option(folder):
                return False
            if skip:
                skip = False
                continue
            if arg == "--" and self.ends:
                return self.plain is None or all(self.plain.fullmatch(word) for word in args[index + 1:])
            if not arg.startswith("-") or arg == "-":
                if self.slash is not None and arg.startswith("/") and (
                        "/" not in arg[1:] or "/" + arg.split("/")[1].lower() in self.slash):
                    if arg.split(":", 1)[0].lower() not in self.slash and not re.fullmatch(r"/\+\d+", arg):
                        return False
                elif self.plain is not None and not self.plain.fullmatch(arg):
                    return False
                continue
            if arg.startswith("--"):
                name, given, value = arg[2:].partition("=")
                if name not in self.long or (self.counts and given and not _COUNT_VALUE.fullmatch(value)):
                    return False
                counted = name in self.counts and not given
                continue
            if self.numbers and _PLAIN_NUMBER.fullmatch(arg):
                continue
            taken = self._cluster(arg[1:])
            if taken is None:
                name = re.split("[:=]", arg[1:], maxsplit=1)[0].lower()
                if not name or not any(parameter.startswith(name) for parameter in parameters):
                    return False
                continue
            skip = taken != "" and (not self.writes or taken in self.takes)
            counted = taken in self.counts and not skip
        return True

    def _cluster(self, letters: str) -> str | None:
        """The option at the end of *letters* that takes the next word, "" for none; None when one isn't listed."""
        for index, letter in enumerate(letters):
            if letter in self.values:
                value = letters[index + 1:]
                if value and (letter in self.last or letter in self.counts) and not (
                        letter in self.counts and _COUNT_VALUE.fullmatch(value)):
                    return None
                return "" if value else letter
            if letter not in self.flags:
                return None
        return ""


def _no_file_looks_like_an_option(folder: Path | None) -> bool:
    """Whether a wildcard in *folder* can't become an option: no name there starts with a dash."""
    if folder is None:
        return False
    try:
        with os.scandir(folder) as entries:
            return not any(entry.name.startswith("-") for entry in entries)
    except OSError:
        return False


def _reads(flags: str = "", values: str = "", long: str = "", parameters: str = "", *, slash: str | None = None,
           plain: str | None = None, numbers: bool = False, writes: bool = False, takes: str = "",
           ends: bool = True, counts: str = "", last: str = "") -> _Reads:
    return _Reads(flags, values, frozenset(long.split()), frozenset((parameters + _COMMON).split()) if parameters else frozenset(),
                  numbers, None if slash is None else frozenset(slash.split()),
                  None if plain is None else re.compile(plain), writes, takes, ends,
                  frozenset(counts.split()), last)


_COMMON = " erroraction ea verbose vb debug db warningaction wa informationaction infa progressaction"
_ANY = _reads(plain=None, flags="", ends=True)
_CONTENT = ("path literalpath totalcount head first tail last readcount raw encoding delimiter filter include exclude "
            "force wait stream asbytestream")
_LISTING = ("path literalpath filter include exclude recurse depth force name attributes directory file hidden readonly "
            "system followsymlink ad af ah ar as")
_LS = _reads("aAbBcCdDfFgGhHiklLmnNopPqQrRsStuUvWxXZ1eOTy%,@", "Iw",
             "all almost-all author escape block-size ignore-backups color directory dired classify file-type format "
             "full-time group-directories-first no-group human-readable si dereference-command-line "
             "dereference-command-line-symlink-to-dir hide hyperlink indicator-style inode ignore kibibytes dereference "
             "numeric-uid-gid literal hide-control-chars show-control-chars quote-name quoting-style reverse recursive "
             "size sort time time-style tabsize width context zero help version append-exe", _LISTING)
# "+" starts a command of less itself, which can run a program: only a place in the file is one.
_PAGER_WORD = r"(?!\+).*|\+(?:F|G|\d+G?|/[\w .-]+)"

# By the command's own name (its first word, not a prefix of it, so "fdisk" is not "fd").
# Not here: curl/wget (prompt injection vectors), env/printenv (they print every secret in the environment).
_COMMANDS: dict[str, _Reads] = {
    # Navigation and listing
    "ls": _LS, "dir": _LS, "get-childitem": _reads(parameters=_LISTING),
    "pwd": _reads("LPW", long="help version", parameters="stack stackname psdrive psprovider"),
    "get-location": _reads(parameters="stack stackname psdrive psprovider"),
    "cd": _reads("LPe@", parameters="path literalpath passthru stackname", numbers=True),
    "set-location": _reads(parameters="path literalpath passthru stackname"),
    "pushd": _reads("n", parameters="path literalpath passthru stackname", numbers=True),
    "popd": _reads("n", parameters="passthru stackname", numbers=True),
    # -o writes the listing to a file, and -R with a level runs tree again for a file in each folder.
    "tree": _reads("adlfxqNQpugshDFvtcUrinCASXJ", "LPIHT",
                   "all noreport dirsfirst filesfirst filelimit prune gitignore gitfile matchdirs metafirst ignore-case "
                   "inodes device du si timefmt sort charset info infofile fromfile fromtabfile fflinks hintro houtro "
                   "nolinks hyperlink help version", writes=True, takes="LPI", ends=False, counts="L", last="PIHT"),
    # Reading
    "cat": _reads("AbeElnstTuv", long="show-all number-nonblank show-ends number squeeze-blank show-tabs "
                                      "show-nonprinting help version", parameters=_CONTENT),
    "get-content": _reads(parameters=_CONTENT),
    "head": _reads("qvz", "nc", "bytes lines quiet silent verbose zero-terminated help version", numbers=True),
    "tail": _reads("fFrqvz", "nbcs", "bytes follow lines max-unchanged-stats pid quiet silent retry sleep-interval "
                                     "verbose zero-terminated help version", numbers=True),
    "less": _reads("aBcCdeEfFgGiIJmMnNqQrRsSuUwWX~", "bhjxyz",
                   "quit-if-one-screen quit-at-eof RAW-CONTROL-CHARS raw-control-chars chop-long-lines LINE-NUMBERS "
                   "line-numbers ignore-case IGNORE-CASE no-init squeeze-blank-lines quiet silent status-column tabs "
                   "help version", plain=_PAGER_WORD, writes=True, numbers=True, counts="b h j x y z tabs"),
    "more": _reads("dflcsue", "n", "silent logical no-pause print-over clean-print squeeze plain lines help version",
                   "paths", plain=_PAGER_WORD, writes=True, numbers=True, counts="n lines"),
    "type": _reads("aftpP", parameters=_CONTENT),
    "select-string": _reads(parameters="path literalpath pattern simplematch casesensitive quiet list raw noemphasis "
                                       "include exclude notmatch allmatches encoding context inputobject culture"),
    "import-csv": _reads(parameters="path literalpath delimiter header useculture encoding"),
    "wc": _reads("cmlwL", long="bytes chars lines words max-line-length files0-from total libxo help version"),
    # -C writes a compiled magic file, and -p sets the files' times back.
    "file": _reads("bikILhnN0rszZSdlvE", "efFmP",
                   "brief mime mime-type mime-encoding apple extension keep-going list dereference no-dereference "
                   "no-buffer no-pad print0 raw special-files uncompress uncompress-noreport no-sandbox debug exclude "
                   "exclude-quiet files-from separator magic-file parameter help version", writes=True, takes="F"),
    "stat": _reads("FlLnqrsx", "cft", "dereference file-system format printf terse cached append-exe help version"),
    "du": _reads("0abcDHhkLlmPSsxrngAi", "BdtXI",
                 "null all apparent-size block-size bytes total dereference-args max-depth files0-from human-readable "
                 "inodes dereference count-links no-dereference separate-dirs si summarize threshold time time-style "
                 "exclude-from exclude one-file-system help version"),
    "df": _reads("ahHiklmPTvbgInycYZ", "Btx",
                 "all block-size human-readable si inodes local no-sync output portability total type print-type "
                 "exclude-type help version"),
    # Info
    "echo": _ANY, "write-output": _ANY, "write-host": _ANY,
    "whoami": _reads(long="help version"),
    "uname": _reads("asnrvmpioKU", long="all kernel-name nodename kernel-release kernel-version machine processor "
                                        "hardware-platform operating-system help version"),
    "which": _reads("asvV", long="all read-alias skip-alias read-functions skip-functions skip-dot skip-tilde show-dot "
                                 "show-tilde tty-only help version"),
    "where": _reads("acmpswS", parameters="property value eq ne like match gt lt"),
    "get-command": _reads(parameters="name module commandtype type all syntax noun verb argumentlist totalcount "
                                     "listimported parametername parametertype fullyqualifiedmodule showcommandinfo"),
    # Search
    "grep": _reads("EFGPiywxzsvVbnHhoqaIrRLlcTZUuOpSJMX", "efmdDBAC",
                   "extended-regexp fixed-strings basic-regexp perl-regexp regexp file ignore-case no-ignore-case "
                   "word-regexp line-regexp null-data no-messages invert-match version help max-count byte-offset "
                   "line-number line-buffered with-filename no-filename label only-matching quiet silent binary-files "
                   "text directories devices recursive dereference-recursive include include-dir exclude exclude-from "
                   "exclude-dir files-without-match files-with-matches count initial-tab null before-context "
                   "after-context context color colour binary unix-byte-offsets decompress mmap", numbers=True),
    "findstr": _reads("bBeElLrRsSiIxXvVnNmMoOpP", "cCgGfFdDaA"),
    # --pre and --hostname-bin run a program.
    "rg": _reads(".0FHILNPSUVabchilnopqsuvwxz", "ABCEMTefgjmrtd",
                 "after-context auto-hybrid-regex no-auto-hybrid-regex before-context binary no-binary block-buffered "
                 "no-block-buffered byte-offset case-sensitive color colors column no-column context context-separator "
                 "no-context-separator count count-matches crlf no-crlf debug dfa-size-limit encoding no-encoding engine "
                 "field-context-separator field-match-separator file files files-with-matches files-without-match "
                 "fixed-strings no-fixed-strings follow no-follow generate glob glob-case-insensitive heading no-heading "
                 "help hidden no-hidden iglob ignore ignore-case ignore-dot ignore-file ignore-file-case-insensitive "
                 "ignore-files ignore-global ignore-parent ignore-vcs include-zero invert-match json no-json "
                 "line-buffered no-line-buffered line-number line-regexp max-columns max-columns-preview max-count "
                 "max-depth maxdepth max-filesize mmap no-mmap multiline no-multiline multiline-dotall no-config "
                 "no-filename no-ignore no-ignore-dot no-ignore-exclude no-ignore-files no-ignore-global "
                 "no-ignore-messages no-ignore-parent no-ignore-vcs no-line-number no-messages no-pcre2-unicode no-pre "
                 "no-require-git no-stats no-text no-trim no-unicode null null-data one-file-system only-matching "
                 "passthru passthrough path-separator pcre2 no-pcre2 pcre2-version pretty quiet regex-size-limit regexp "
                 "replace search-zip no-search-zip smart-case sort sort-files sortr stats stop-on-nonmatch text threads "
                 "trace trim type type-add type-clear type-list type-not unicode unrestricted version vimgrep "
                 "with-filename word-regexp", writes=True, takes="ABCEMTefgjmrtd"),
    # -x and -X (--exec, --exec-batch) run a program.
    "fd": _reads("HIsialLp01qFguhV", "dteEoSjc",
                 "hidden no-hidden ignore no-ignore no-ignore-vcs no-ignore-parent no-global-ignore-file no-require-git "
                 "unrestricted case-sensitive ignore-case glob regex fixed-strings and absolute-path relative-path "
                 "list-details follow no-follow full-path print0 max-depth maxdepth min-depth exact-depth exclude prune "
                 "type extension size changed-within changed-before change-newer-than change-older-than newer older "
                 "owner format ignore-file color hyperlink threads max-results quiet has-results show-errors "
                 "base-directory path-separator search-path strip-cwd-prefix one-file-system mount xdev gen-completions "
                 "help version", writes=True, takes="dteEoSjc"),
    "ag": _reads("acDfFHilLnoQrRsStuUvVwz0", "gGmpABCW",
                 "ackmate after all-text all-types before break nobreak color nocolor color-line-number color-match "
                 "color-path column context count debug depth file-search-regex filename nofilename "
                 "files-with-matches files-without-matches fixed-strings follow nofollow group nogroup heading "
                 "noheading help hidden ignore ignore-case ignore-dir invert-match line-numbers list-file-types literal "
                 "match max-count mmap nommap multiline nomultiline no-numbers null numbers one-device only-matching "
                 "parallel passthrough passthru path-to-ignore print-all-files print-long-lines print0 recurse "
                 "norecurse search-binary search-files search-zip silent skip-vcs-ignores smart-case stats stats-only "
                 "unrestricted version vimgrep width word-regexp workers case-sensitive "
                 "python js ts java cc cpp csharp go rust ruby html css json yaml md markdown shell php sql xml swift "
                 "kotlin perl lua", numbers=True, writes=True),
    # System info
    "systeminfo": _reads(slash="/fo /nh /?", plain=r"[^/].*"),  # /s asks another computer, and signs in to it.
    "tasklist": _reads(slash="/v /svc /m /fi /fo /nh /apps /?", plain=r"[^/].*"),
    "ver": _reads(), "lsb_release": _reads("asdcrivh", long="all short description codename release id version help"),
    # -ComputerName signs in to another computer.
    "get-process": _reads(parameters="name id module fileversioninfo includeusername inputobject"),
    "ping": _reads("46aAbBdDfLnoOqrRUvx", "cCgGhHiIklmMnpQsStTvwWz"),
    "nslookup": _reads(parameters="type querytype query class debug nodebug d2 timeout retry port recurse norecurse "
                                  "search nosearch vc novc"),
    # -f sends each line of a file to a name server, and -k reads a key.
    "dig": _reads("46imruvh", "bcpqtx"),
    "traceroute": _reads("46dFInrvTUAeaSED", "fgimpqstwzlPMNx"),
    "tracert": _reads("dR46", "hjwS"),
}
_COMMANDS["gc"] = _COMMANDS["get-content"]

_GIT_DIFF = (
    "patch no-patch unified function-context no-function-context raw patch-with-raw patch-with-stat numstat shortstat "
    "dirstat cumulative dirstat-by-file check summary name-only name-status stat no-stat stat-width stat-name-width "
    "stat-graph-width stat-count compact-summary no-compact-summary binary full-index no-full-index color no-color "
    "ws-error-highlight abbrev no-abbrev src-prefix dst-prefix line-prefix no-prefix default-prefix inter-hunk-context "
    "output-indicator-new output-indicator-old output-indicator-context break-rewrites find-renames irreversible-delete "
    "find-copies find-copies-harder no-find-copies-harder no-renames renames rename-empty no-rename-empty follow "
    "no-follow minimal ignore-all-space ignore-space-change ignore-space-at-eol ignore-cr-at-eol ignore-blank-lines "
    "ignore-matching-lines indent-heuristic no-indent-heuristic patience histogram diff-algorithm anchored word-diff "
    "word-diff-regex color-words color-moved no-color-moved color-moved-ws no-color-moved-ws relative no-relative text "
    "no-text exit-code no-exit-code quiet no-quiet no-ext-diff no-textconv ignore-submodules submodule "
    "ita-invisible-in-index ita-visible-in-index pickaxe-all pickaxe-regex rotate-to skip-to find-object diff-filter "
    "max-depth cc combined-all-paths ")
_GIT_LOG = _GIT_DIFF + (
    "oneline graph no-graph decorate no-decorate decorate-refs decorate-refs-exclude clear-decorations date pretty "
    "format abbrev-commit no-abbrev-commit full-diff log-size source mailmap no-mailmap use-mailmap walk-reflogs "
    "reflog reverse topo-order date-order author-date-order parents children skip no-walk do-walk cherry cherry-pick "
    "cherry-mark expand-tabs no-expand-tabs merge stdin relative-date encoding not all branches tags remotes glob "
    "exclude exclude-hidden first-parent exclude-first-parent-only merges no-merges max-count max-age since "
    "since-as-filter after min-age until before min-parents max-parents no-min-parents no-max-parents alternate-refs "
    "ancestry-path basic-regexp extended-regexp fixed-strings perl-regexp bisect boundary grep-reflog ignore-missing "
    "left-only right-only left-right regexp-ignore-case remove-empty show-linear-break show-notes-by-default "
    "show-notes notes no-notes show-pulls single-worktree dense sparse full-history simplify-merges "
    "simplify-by-decoration author committer grep all-match invert-grep diff-merges no-diff-merges dd remerge-diff "
    "count timestamp no-commit-id root always end-of-options")
_GIT_LOG_READS = _reads("pusizwbaRDEFPgqmcrtWh", "UMCBlSGOnLX", _GIT_LOG, numbers=True, writes=True, takes="SG")
# Git's subcommands come straight after "git": "git -c core.pager=... log" runs the pager it names. Their options that
# aren't listed: --output writes a file, --ext-diff and --textconv run the repository's own programs.
_GIT_READS = {
    "log": _GIT_LOG_READS, "show": _GIT_LOG_READS,
    "diff": _reads("pusizwbaRDEFqmcrtWh0123", "UMCBlSGOX", _GIT_DIFF + "cached staged base ours theirs no-index merge-base",
                   writes=True, takes="SG"),
    "status": _reads("sbvzh", "uM", "short branch no-branch show-stash porcelain long verbose untracked-files ignored "
                                    "ignore-submodules column no-column ahead-behind no-ahead-behind renames "
                                    "no-renames find-renames null", writes=True),
}
_GIT_LISTINGS = {
    "branch": frozenset({"-a", "-r", "-v", "-vv", "-l", "--all", "--remotes", "--list", "--show-current"}),
    "remote": frozenset({"-v", "--verbose"}),
    "tag": frozenset({"-l", "--list"}),
}
# Read-only subcommands of other programs.
_PIP = ("help verbose quiet no-color no-input disable-pip-version-check isolated no-python-version-warning format user "
        "local path exclude exclude-editable include-editable editable ")
_SUBCOMMANDS: dict[str, dict[str, _Reads]] = {
    # Not listed: --log writes a file and --python runs the program it names.
    "pip": {
        "list": _reads("hvqoule", long=_PIP + "outdated uptodate not-required pre", writes=True),
        "show": _reads("hvqf", long=_PIP + "files", writes=True),
        "freeze": _reads("hvqle", "r", _PIP + "all requirement", writes=True),
    },
    "conda": {
        "list": _reads("hvqfcer", "np", "help verbose quiet json name prefix full-name canonical export explicit md5 "
                                        "sha256 show-channel-urls revisions no-pip auth reverse"),
        "info": _reads("haelsvq", "np", "help verbose quiet json all base envs license system name prefix"),
    },
}
# Exact lines that print a version.
_VERSION_CHECKS = frozenset({("python", "--version"), ("python3", "--version"), ("node", "--version"),
                             ("npm", "--version"), ("pip", "--version")})

# find's words that start with a dash. Not listed: -delete, -exec, -execdir, -ok, -okdir, -fprint, -fprint0, -fprintf
# and -fls.
_FIND_WORDS = frozenset(
    "H L P E X s x d a o and or not daystart follow nowarn warn regextype depth files0-from maxdepth mindepth mount noleaf "
    "xdev ignore_readdir_race noignore_readdir_race amin anewer atime cmin cnewer context ctime empty false fstype gid "
    "group ilname iname inum ipath iwholename iregex links lname mmin mtime name newer nouser nogroup path perm regex "
    "readable writable executable wholename size true type uid used user xtype print print0 printf ls prune quit Bmin "
    "Bnewer Btime flags xattr xattrname acl sparse samefile mnewer -help -version help version".split())
_FIND_VALUE = re.compile(r"-newer[aBcm][aBcmt]|-O[0-3]|-\d.*|-[ugoa]*[+=-][rwxstXugo]+")

_HOSTNAME = frozenset({"-s", "-f", "-d", "-i", "-I", "-A", "--short", "--fqdn", "--long", "--domain", "--ip-address",
                       "--all-ip-addresses", "--all-fqdns", "--help", "--version"})
_MAC_IPCONFIG = frozenset({"getifaddr", "getiflist", "getoption", "getpacket", "getv6packet", "getsummary", "getra",
                           "ifcount"})

# What a read-only listing may be piped into: they only sort, pick, count or lay out what they're given.
_TABLE = _reads(parameters="property autosize hidetableheaders wrap groupby view showerror displayerror expand force "
                           "repeatheader")
_COUNT = _reads(parameters="property line word character average sum maximum minimum standarddeviation allstats "
                           "ignorewhitespace")
_SELECT = _reads(parameters="property excludeproperty expandproperty unique caseinsensitive first last skip skiplast "
                            "index wait")
_SORT_PARAMETERS = "property descending unique casesensitive culture stable"
_COMPARISONS = "eq ne gt ge lt le like notlike match notmatch contains notcontains in notin".split()
_FILTERS: dict[str, _Reads] = {
    "select-object": _SELECT, "select": _SELECT, "measure-object": _COUNT, "measure": _COUNT,
    "sort-object": _reads(parameters=_SORT_PARAMETERS + " top bottom"),
    # sort is the program outside PowerShell: -o and Windows' /o write a file, -T puts its temporary files elsewhere.
    "sort": _reads("bdfgiMhnRrVcCmsuz", "ktS",
                   "ignore-leading-blanks dictionary-order ignore-case general-numeric-sort ignore-nonprinting "
                   "month-sort human-numeric-sort numeric-sort random-sort random-source reverse sort version-sort "
                   "batch-size check debug files0-from key merge stable buffer-size field-separator parallel unique "
                   "zero-terminated help version", _SORT_PARAMETERS, slash="/r /l /m /rec /c /unique /uni /?",
                   writes=True, takes="kt", numbers=True),
    "group-object": _reads(parameters="property noelement ashashtable asstring casesensitive culture"),
    "format-table": _TABLE, "ft": _TABLE, "format-list": _TABLE, "fl": _TABLE,
    "convertto-json": _reads(parameters="depth compress asarray enumsasstrings escapehandling"),
    "convertto-csv": _reads(parameters="delimiter notypeinformation includetypeinformation useculture usequotes "
                                       "quotefields noheader"),
    "out-string": _reads(parameters="width stream nonewline"),
    "where-object": _reads(parameters=" ".join(["property value not is isnot", *_COMPARISONS,
                                                *("i" + name for name in _COMPARISONS),
                                                *("c" + name for name in _COMPARISONS)]), numbers=True),
}

# PowerShell resolves these to provider-aware cmdlets: a path such as "env:" lists environment variables
# and "HKLM:" reads the registry, not files.
_POWERSHELL_PATH_COMMANDS = frozenset({
    "ls", "dir", "cat", "type", "more", "cd", "pushd", "gc",
    "get-childitem", "get-content", "set-location", "select-string", "import-csv",
})
# What PowerShell runs itself. Any other program gets the words through its own command line, where Windows PowerShell
# doesn't escape a quote inside a word.
_POWERSHELL_OWN = _POWERSHELL_PATH_COMMANDS | frozenset({
    "echo", "pwd", "popd", "ps", "where", "select", "sort", "measure", "ft", "fl"})
_NAMES_NO_FILES = frozenset({"echo", "write-output", "write-host"})
_PROVIDER_PATH = re.compile(r"^(env|variable|function|alias|cert|hklm|hkcu|wsman):|\w::", re.IGNORECASE)
# \\server\share, with any two slashes: reading it connects to that server and, on Windows, signs in to it. "\??\" is
# how Windows itself starts such a path.
_NETWORK_PATH = re.compile(r"[\\/](?:[\\/]|\?\?[\\/])[\\/]*[^\\/\s]")
_OPTION_PREFIX = re.compile(r"--?[\w-]+[=:]?|/\w+:")
# What separates the paths in one word: a list in PowerShell, and several signs for cmd's own commands.
_LISTS = {POWERSHELL: ",", CMD: ",;="}


def _names_other_location(name: str, arg: Word, shell: str) -> bool:
    separators = "" if shell == POWERSHELL and arg.quoted else _LISTS.get(shell, "")
    if name == "findstr":
        separators += ";"  # In its own list of folders.
    for piece in re.split(f"[{separators}]", arg) if separators else [arg]:
        for path in (piece.strip(), _OPTION_PREFIX.sub("", piece.strip(), count=1)):
            if _NETWORK_PATH.match(path) or (name in _POWERSHELL_PATH_COMMANDS and _PROVIDER_PATH.search(path)):
                return True
    return False


def _as_the_program_may_get_them(name: str, args: list[Word], shell: str) -> list[list[Word]]:
    """The ways *args* may reach the program *name*. Windows PowerShell hands another program one line of text, without
    escaping a quote or an ending backslash inside a word and without its empty words, so there the pieces of the words
    may be options too."""
    if shell != POWERSHELL:
        return [args]
    if name in _POWERSHELL_OWN or "-" in name:  # A quoted word is never the name of a parameter.
        return [[Word(" " + arg) if arg.quoted and arg.startswith("-") else arg for arg in args]]
    pieces = [piece for arg in args if "," in arg for piece in arg.split(",")[1:]]
    if any(not arg or '"' in arg or arg.endswith("\\") for arg in args):
        pieces += [piece for arg in args for piece in re.split(r'[\s"]+', arg)]
    options = [piece if _NETWORK_PATH.match(piece) else piece.lstrip("\\") for piece in pieces
               if _NETWORK_PATH.match(piece) or piece.lstrip("\\").startswith("-")]
    if not options:
        return [args]
    lead = args[:2 if args[0] == "stash" else 1] if name == "git" or name in _SUBCOMMANDS else []
    return [args, *([*lead, Word(option)] for option in options)]


def _processes(args: list[Word]) -> bool:
    """ps without its "e" (or, on a Mac, "-E") that adds each program's environment, with its secrets."""
    skip = False
    for arg in args:
        if skip and not arg.startswith("-"):
            skip = False
            continue
        skip = False
        if arg.startswith("--"):
            if arg[2:].split("=", 1)[0] not in {"pid", "ppid", "user", "User", "group", "Group", "tty", "sid", "sort",
                                                "format", "forest", "headers", "no-headers", "cols", "columns", "width",
                                                "rows", "lines", "cumulative", "deselect", "quick-pid", "help",
                                                "version", "info"}:
                return False
            continue
        dashed = arg.startswith("-")
        if re.fullmatch(r"[\d,]+", arg):
            continue
        if re.match(r"-\w*C.*E", arg):
            return False  # On a Mac, C has no value and E is another option.
        for index, letter in enumerate(arg.lstrip("-")):
            if letter in ("E" if dashed else "eE") or not (letter.isalnum() or letter == ","):
                return False
            if letter in ("oOpkUGgCqtnsu" if dashed else "oOpkUqtN"):
                if letter in "oO" and "env" in arg.lower():
                    return False
                skip = index == len(arg.lstrip("-")) - 1
                break
    return not any("environ" in arg.lower() for arg in args)


def _finds(args: list[Word], folder: Path | None) -> bool:
    if any(arg.pattern for arg in args) and not _no_file_looks_like_an_option(folder):
        return False
    return all(not arg.startswith("-") or arg == "-" or arg[1:] in _FIND_WORDS or _FIND_VALUE.fullmatch(arg) for arg in args)


def _date(args: list[Word]) -> bool:
    """date that shows a time; a plain date or "-s" sets the clock, unless a Mac's "-j" says not to."""
    skip, keeps = False, any(re.fullmatch(r"-[Rnu]*j[Rnu]*", arg) for arg in args)
    for index, arg in enumerate(args):
        if skip:
            skip = False
        elif arg.startswith("+") or re.fullmatch(r"-[Rujn]+|-I\w*|-v[+-]?\w+|/t", arg):
            continue
        elif arg.startswith("--"):
            name, given, _value = arg[2:].partition("=")
            if name not in {"date", "utc", "universal", "iso-8601", "rfc-email", "rfc-2822", "rfc-3339", "reference",
                            "debug", "resolution", "help", "version"}:
                return False
            skip = name in {"date", "reference"} and not given
        elif re.fullmatch(r"-[Ru]*[dr].*", arg) and not arg.lower().startswith("-date"):
            skip = len(re.sub(r"^-[Ru]*[dr]", "", arg)) == 0
        elif re.fullmatch(r"-u?f(o(r(m(a(t)?)?)?)?)?", arg, re.IGNORECASE) and (keeps or len(arg) > 3):
            skip = True
        elif not keeps or arg.startswith("-"):
            return False
    return True


def _git_reads(args: list[Word], folder: Path | None, shell: str) -> bool:
    if not args:
        return False
    subcommand, rest = args[0], args[1:]
    if subcommand in _GIT_LISTINGS:
        if any(arg.pattern for arg in rest) and not _no_file_looks_like_an_option(folder):
            return False
        if subcommand == "remote" and rest and rest[0] in ("show", "get-url"):
            return all(not arg.startswith("-") or arg in ("-n", "--push", "--all") for arg in rest[1:])
        if subcommand == "tag" and rest and rest[0] in ("-l", "--list"):
            return not any(arg.startswith("-") for arg in rest[1:])
        return all(arg in _GIT_LISTINGS[subcommand] for arg in rest)
    if args[:2] == ["stash", "list"]:
        return _GIT_LOG_READS.allows(rest[1:], folder, shell)
    return subcommand in _GIT_READS and _GIT_READS[subcommand].allows(rest, folder, shell)


def _only_reads(words: list[Word], shell: str, folder: Path | None, filters: bool) -> bool:
    name = words[0].lower().removesuffix(".exe")
    if filters and words[0].lower() in _FILTERS:
        return all(_FILTERS[words[0].lower()].allows(args, folder, shell)
                   for args in _as_the_program_may_get_them(name, words[1:], shell))
    return all(_command_reads(name, args, shell, folder)
               for args in _as_the_program_may_get_them(name, words[1:], shell))


def _command_reads(name: str, args: list[Word], shell: str, folder: Path | None) -> bool:
    if name not in _NAMES_NO_FILES and any(_names_other_location(name, arg, shell) for arg in args):
        return False
    if name in _COMMANDS:
        return _COMMANDS[name] is _ANY or _COMMANDS[name].allows(args, folder, shell)
    if name == "ps":
        if shell != POWERSHELL:
            return _processes(args)
        # Get-Process there: "-c" is short for -ComputerName. sh's options are only an error to it.
        return _COMMANDS["get-process"].allows(args, folder, shell) or (_processes(args) and not any(
            re.match(r"-c(o|n\b|\b)", arg, re.IGNORECASE) for arg in args))
    if name == "find":
        return _finds(args, folder)
    if name == "git":
        return _git_reads(args, folder, shell)
    if (name, *args) in _VERSION_CHECKS:
        return True
    if name in _SUBCOMMANDS:
        return bool(args) and args[0] in _SUBCOMMANDS[name] and _SUBCOMMANDS[name][args[0]].allows(args[1:], folder, shell)
    if name == "command":
        return args[:1] in (["-v"], ["-V"])
    if name == "date":
        return _date(args)
    if name == "hostname":
        # A name, "-F file" or "-b" sets it.
        return all(arg in _HOSTNAME for arg in args)
    if name == "top":
        return args[:2] == ["-l", "1"] and all(
            not arg.startswith("-") or arg in ("-n", "-o", "-O", "-s", "-stats", "-pid", "-R", "-F", "-S", "-U", "-u")
            for arg in args[2:])
    if name == "ip":
        return args[:1] == ["addr"] and args[1:2] in ([], ["show"], ["list"]) and not any(
            arg.startswith("-") for arg in args)
    if name == "ipconfig":
        # Windows "/release", "/renew" and "/flushdns", or macOS "set", change the network.
        return all(arg.lower() in ("/all", "/displaydns", "/allcompartments", "/?") for arg in args) or (
            args[0].lower() in _MAC_IPCONFIG)
    if name == "ifconfig":
        # An interface name followed by anything ("en0 down") changes it.
        return all(arg in ("-a", "-l", "-s", "-v") for arg in args) or (
            len(args) == 1 and not args[0].startswith("-"))
    return False


def only_reads(line: str, *, shells: Iterable[str], folder: str | os.PathLike[str] | None = None, typed: bool = False,
               folders: bool = False, commands: Iterable[str] | None = None) -> bool:
    """Whether *line* only reads in each of *shells*: a command that does, or one piped into others that only sort,
    pick, count or read what they are given. A program that runs its input (sh, iex, xargs, python) or writes (tee) is
    none of these.

    *folder*: where it runs, when that is known. *commands*: only these, and no pipe. For *typed* and *folders* see
    ``pipeline``.
    """
    here = Path(folder) if folder is not None else None
    shells = list(dict.fromkeys(shells))
    for shell in shells:  # PowerShell joins them below, for a command that only it has.
        parts = pipeline(line, shell, typed=typed, folders=folders)
        if parts and "-" in parts[0][0] and parts[0][0].lower() in _COMMANDS and POWERSHELL not in shells:
            shells.append(POWERSHELL)
        if parts is None or (commands is not None and (
                len(parts) > 1 or parts[0][0].lower().removesuffix(".exe") not in commands)):
            return False
        if not all((index and words == [_WHERE]) or _only_reads(words, shell, here, bool(index))
                   for index, words in enumerate(parts)):
            return False
    return True
