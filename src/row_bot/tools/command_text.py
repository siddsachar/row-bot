"""A command's text made ready to be split into words: what a shell reads before that, for ``workspace_delete``.

Comments, output sent to a file and text written into one (sh's ``<<EOF``, PowerShell's ``@'…'@``) are no words of the
command. What ``$(…)``, sh's backquotes and PowerShell's ``(…)`` give is read where that is plain (the folder it is
in, ``Join-Path``, a listing) and is otherwise a word nobody can read, ``$__row_bot_run_N__``: the Nth thing that runs
there, which is given back too. cmd's text is made PowerShell's.
"""

from __future__ import annotations

import re

from row_bot.tools.command_paths import _QUOTES, command_words

# Read as variables: one that is never set, a folder made for the occasion, and the folder such are made in.
UNREAD = "$__row_bot_unread__"
TEMP_NAME, TEMP_FOLDER_NAME = "__row_bot_temp__", "__row_bot_temp_folder__"
# Words of their own: a sh subshell begins or ends, and "&&" or "||" comes before the next command.
ENTERS, LEAVES, AND, OR = "__row_bot_enters__", "__row_bot_leaves__", "__row_bot_and__", "__row_bot_or__"
RUNS = re.compile(r"__row_bot_run_(\d+)__")
# ("sh" or "code", its text): a command, or code given to python, node…
Inner = tuple[str, str]

# PowerShell's options that take a value: its cmdlets' common ones, a target, and the ones that choose among names.
PS_COMMON_VALUES = frozenset({
    "-erroraction", "-ea", "-warningaction", "-wa", "-informationaction", "-infa", "-progressaction", "-proga",
    "-errorvariable", "-ev", "-warningvariable", "-wv", "-informationvariable", "-iv", "-outvariable", "-ov",
    "-outbuffer", "-ob", "-pipelinevariable", "-pv", "-attributes", "-credential", "-stream",
})
PS_TARGETS = frozenset({"-path", "-literalpath", "-lp", "-pspath"})
PS_NAMES = frozenset({"-filter", "-include"})
_PS_OTHER_VALUES = frozenset({"-exclude", "-depth", "-childpath", "-additionalchildpath"})

# What the text of a heredoc or a here-string is given to, where a command begins.
_BEGINS = r"(?:^|[|;&\n({])\s*(?:(?:sudo|env|exec|command|uv\s+run|poetry\s+run)\s+(?:-\S+\s+)*)*(?:[^\s|;&()<>]*/)?"
_ENDS = r"(?:\.exe)?(?=[\s<]|$)"
_SHELL_RUNS = re.compile(_BEGINS + r"(?:(?:ba|z|da|k)?sh|powershell|pwsh|iex|invoke-expression|cmd)" + _ENDS,
                         re.IGNORECASE)
_CODE_RUNS = re.compile(_BEGINS + r"(?:python[\d.]*|py|node|deno|bun|ruby|perl|php)" + _ENDS, re.IGNORECASE)
_HEREDOC = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\?([^\s;|&<>()'\"`\\]+))")
_REDIRECT = re.compile(r">{1,2}[ \t]*(?:&\d|&-|\|?[ \t]*(?:\"[^\"]*\"|'[^']*'|[^\s;|&()\"'])+)")
_HERE_STRING = re.compile(r"@(['\"])[ \t]*\r?\n(.*?)\r?\n\1@", re.S)
_PS_GRAMMAR = re.compile(r"(?:^|[\s;{}(])(?:if|elseif|while|until|for|foreach|switch|catch|param|trap)$|"
                         r"\bfunction\s+[\w-]+$", re.IGNORECASE)
_PS_BARE_VALUE = re.compile(r"\$[A-Za-z_]\w*[ \t]*=[ \t]*(?=[A-Za-z])(?!(?:if|switch|for|foreach|while|try|do)\b)",
                            re.IGNORECASE)
_PS_LITERALS = re.compile(r"(?:'[^']*'|\"[^\"$`]*\")(?:\s*,\s*(?:'[^']*'|\"[^\"$`]*\"))*\s*(?=\|)")
_PS_NAME_LISTS = re.compile(
    r"(-(?:exclude|include))[ \t:]+((?:'[^']*'|\"[^\"]*\"|[^\s,;|(){}'\"]+)(?:\s*,\s*(?:'[^']*'|\"[^\"]*\"|"
    r"[^\s,;|(){}'\"]+))+)", re.IGNORECASE)
_PS_TEMP = re.compile(r"\[(?:system\.)?io\.path\]::gettemppath\(\)", re.IGNORECASE)
_PS_TYPED = re.compile(r"(^|[;\n{])([ \t]*)\[[\w.\[\]]+\][ \t]*(?=\$[\w:]+[ \t]*=)")
_PS_SCOPED = re.compile(r"\$(?:script|global|local|private):(?=\w)", re.IGNORECASE)
_CMD_FOR = re.compile(r"\bfor\s+(?:/[dr]\s+(?:(?!%)\S+\s+)?)?%+(\w)\s+in\s+\(([^)]*)\)\s+do\s+", re.IGNORECASE)
_PS_PATH_OF = re.compile(r"\.(?:path|fullname|providerpath|pspath)\b(?!\()", re.IGNORECASE)
_PS_MEMBER = re.compile(r"[.\[][\w.\[\]]*")


def read_text(command: str, *, powershell: bool, sent: list[str] | None = None) -> tuple[str, list[Inner]]:
    """*command* with what it substitutes read, and each thing that runs inside it, by its number in the text. *sent*
    gets each ``>`` with where it sends output, as written; "" for one that can't be read."""
    inners: list[Inner] = []
    text = _powershell(command.translate(_QUOTES), inners, sent) if powershell else _sh(command, inners, sent)
    return text, inners


def _runs(inners: list[Inner], text: str, kind: str = "sh") -> str:
    """The name that stands for *text*, which runs where the name is."""
    inners.append((kind, text))
    return f"__row_bot_run_{len(inners) - 1}__"


def _fed(line: str, body: str) -> Inner:
    """What reading *body* from its input makes the commands of *line* run: nothing, for most."""
    return ("sh", body) if _SHELL_RUNS.search(line) else ("code", body) if _CODE_RUNS.search(line) else ("sh", "")


def _piped(out: list[str]) -> bool:
    """Whether the line ends in a pipe, and so goes on."""
    return "".join(out[-20:]).rstrip()[-1:] == "|"


def _new_word(out: list[str]) -> bool:
    """Whether what comes next in *out* begins a word: not after an escaped space."""
    return not out or (out[-1][-1:] in " \t\r\n;&|(){}" and not (len(out[-1]) == 2 and out[-1][0] in "\\`"))


# sh.


def _sh(command: str, inners: list[Inner], sends: list[str] | None = None) -> str:
    out: list[str] = []
    waiting: list[tuple[str, bool, int]] = []  # Heredocs whose text begins on the next line.
    line_from = 0
    i, quoted = 0, False
    while i < len(command):
        char = command[i]
        if char == "\\" and i + 1 < len(command):
            out.append(command[i:i + 2])
            i += 2
            continue
        if char == '"':
            quoted = not quoted
        elif char == "'" and not quoted:
            end = _quote_end(command, i, powershell=False, ansi=out[-1:] == ["$"])
            out.append(command[i:end])
            i = end
            continue
        elif command.startswith("$((", i) and (end := _closing(command, i + 2, powershell=False) + 1) < len(
                command) and command[end] == ")":
            out.append("0")  # A sum.
            i = end + 1
            continue
        elif command.startswith("$(", i) or char == "`":
            if char == "`":
                end = command.find("`", i + 1)
                end = len(command) if end < 0 else end
                inner = command[i + 1:end]
            else:
                end = _closing(command, i + 1, powershell=False)
                inner = command[i + 2:end]
            out.append(_sh_output(inner) or "${" + _runs(inners, inner) + "}")
            i = end + 1
            continue
        elif not quoted:
            if char == "\n":
                line = command[line_from:i]
                i += 1
                for tag, tabs, number in waiting:
                    body, i = _heredoc(command, i, tag, tabs=tabs) or ("", i)
                    inners[number] = _fed(line, body)
                waiting, line_from = [], i
                out.append(" " if _piped(out) else "\n")
                continue
            if char == "#" and _new_word(out):
                end = command.find("\n", i)
                i = len(command) if end < 0 else end
                continue
            if command.startswith("<<<", i):
                out.append(" ")
                i += 3
                continue
            if char == "<" and (opens := _opens_heredoc(command, i)):
                tag, tabs, i = opens
                out.append(" $" + _runs(inners, "") + " ")
                waiting.append((tag, tabs, len(inners) - 1))
                continue
            if command.startswith("&&", i) or command.startswith("||", i):
                out.append(f";{AND if char == '&' else OR};")
                i += 2
                continue
            if char in "()":
                out.append(f";{ENTERS if char == '(' else LEAVES};")
                i += 1
                continue
            if char == ">" or (char == "&" and command.startswith("&>", i)):
                sent = _REDIRECT.match(command, i + (char == "&"))
                if sends is not None:
                    sends.append(sent[0] if sent else "")
                if sent:
                    _without_number(out)
                    i = sent.end()
                    continue
            if command.startswith("!(", i) and out and out[-1][-1:] in " \t/":
                i = _closing(command, i + 1, powershell=False) + 1
                out.append("*")  # bash's "everything but": it still takes the rest.
                continue
        out.append(char)
        i += 1
    return "".join(out)


def _without_number(out: list[str]) -> None:
    """Take back the "2" of "2>", or PowerShell's "*" of "*>"."""
    if out and out[-1] in "0123456789*" and (len(out) == 1 or out[-2][-1:] in " \t"):
        out.pop()


def _sh_output(inner: str) -> str:
    """The word for what a command writes; "" when it can't be read."""
    words = inner.split()
    if words in (["pwd"], ["pwd", "-P"], ["pwd", "-L"]):
        return "${PWD}"
    if words[:1] == ["mktemp"] and all(word in {"-d", "-q", "-dq", "--directory", "-t"} or not word.startswith("-")
                                       and "/" not in word for word in words[1:]):
        return "${" + TEMP_NAME + "}"
    return ""


def _opens_heredoc(command: str, i: int) -> tuple[str, bool, int] | None:
    """The word that ends the heredoc opened at *i*, whether tabs may come before it, and where the line goes on;
    None for a "<<" that opens none, such as a sum's: no line ends it."""
    opens = _HEREDOC.match(command, i)
    if opens is None:
        return None
    tag, tabs = opens[2] or opens[3] or opens[4], bool(opens[1])
    line = command.find("\n", opens.end())
    if line < 0 or _heredoc(command, line + 1, tag, tabs=tabs) is None:
        return None
    return tag, tabs, opens.end()


def _heredoc(command: str, start: int, tag: str, *, tabs: bool) -> tuple[str, int] | None:
    """The text of a heredoc whose first line begins at *start*, and where the command goes on; None when no line
    ends it."""
    i = start
    while i < len(command):
        end = command.find("\n", i)
        end = len(command) if end < 0 else end
        line = command[i:end].rstrip("\r")
        if (line.lstrip("\t") if tabs else line) == tag:
            return command[start:i], min(end + 1, len(command))
        i = end + 1
    return None


# Both shells.


def _quote_end(text: str, start: int, *, powershell: bool, ansi: bool = False) -> int:
    """Where what follows the quotes opened at *start* begins (*ansi*: sh's ``$'…'``, where a backslash escapes)."""
    quote, i = text[start], start + 1
    while i < len(text):
        if (quote == '"' or ansi) and text[i] == ("`" if powershell else "\\"):
            i += 2
            continue
        if quote == '"' and text.startswith("$(", i):
            i = _closing(text, i + 1, powershell=powershell) + 1
            continue
        if text[i] == quote:
            if powershell and text[i + 1:i + 2] == quote:
                i += 2
                continue
            return i + 1
        i += 1
    return len(text)


def _closing(text: str, start: int, *, powershell: bool) -> int:
    """Where the ``(`` at *start* closes, past quotes and text written into a file."""
    depth, i = 0, start
    while i < len(text):
        char = text[i]
        if char == ("`" if powershell else "\\"):
            i += 2
            continue
        if powershell and char == "@" and (here := _HERE_STRING.match(text, i)):
            i = here.end()
            continue
        if not powershell and text.startswith("<<<", i):
            i += 3
            continue
        if not powershell and char == "<" and (opens := _opens_heredoc(text, i)):
            found = _heredoc(text, text.find("\n", opens[2]) + 1, opens[0], tabs=opens[1])
            i = found[1] if found else opens[2]
            continue
        if char in "'\"":
            i = _quote_end(text, i, powershell=powershell)
            continue
        depth += {"(": 1, ")": -1}.get(char, 0)
        if not depth:
            return i
        i += 1
    return len(text)


# PowerShell.


def _powershell(command: str, inners: list[Inner], sends: list[str] | None = None) -> str:
    command = re.sub(r"\$\{([\w:]+)\}", "$\ue004\\1\ue005", command)  # Its braces aren't a block's.
    command = _PS_SCOPED.sub("$", _PS_TYPED.sub(r"\1\2", _PS_TEMP.sub("$" + TEMP_FOLDER_NAME, command)))
    around = _HERE_STRING.sub(" ", command)
    out: list[str] = []
    i = 0
    quoted = False
    while i < len(command):
        char = command[i]
        before = "".join(out[-40:]).rstrip(" \t") if not quoted and char in "$'\"(@" else ""
        if char == "`" and i + 1 < len(command):
            out.append(command[i:i + 2])
            i += 2
            continue
        if command.startswith("$(", i):
            end = _closing(command, i + 1, powershell=True)
            values = _value(command[i + 2:end], inners, sends)
            i = end + 1
            out.append(values[0] if len(values) == 1 else UNREAD)
            continue
        if char == '"':
            quoted = not quoted
        elif quoted:
            pass
        elif here := _HERE_STRING.match(command, i):
            fed = _fed(around, here[2])
            out.append("$" + _runs(inners, fed[1], fed[0]) if fed[1] else "'text'")
            i = here.end()
            continue
        elif char == "'":
            end = _quote_end(command, i, powershell=True)
            if _starts(before) and (listed := _PS_LITERALS.match(command, i)):
                out.append("Get-Item " + listed[0])  # 'dist','build' | Remove-Item
                i = listed.end()
                continue
            out.append(command[i:end])
            i = end
            continue
        elif char == "\n" and _piped(out):
            out.append(" ")
            i += 1
            continue
        elif command.startswith("<#", i):
            end = command.find("#>", i)
            i = len(command) if end < 0 else end + 2
            continue
        elif char == "#" and _new_word(out):
            end = command.find("\n", i)
            i = len(command) if end < 0 else end
            continue
        elif char == ">" and (sent := _REDIRECT.match(command, i)):
            if sends is not None:
                sends.append(sent[0])
            _without_number(out)
            i = sent.end()
            continue
        elif command.startswith("&&", i) or command.startswith("||", i):
            out.append(f";{AND if char == '&' else OR};")
            i += 2
            continue
        elif char == "$" and _starts(before) and (named := _PS_BARE_VALUE.match(command, i)):
            end = _statement_end(command, named.end())  # $root = Get-Location
            values = _value(command[named.end():end], inners, sends)
            out.append(named[0] + _as_words(values))
            i = end
            continue
        elif char == "(" or command.startswith("@(", i):
            opens = i + (char == "@")
            if char == "@" and _starts(before):  # @('dist', 'build') | Remove-Item
                end = _closing(command, opens, powershell=True)
                if re.match(r"\s*\|(?!\|)", command[end + 1:]):
                    out.append("Get-Item ")
            if char == "@" or not (_starts(before) or _PS_GRAMMAR.search(before)):
                end = _closing(command, opens, powershell=True)
                values = _value(command[opens + 1:end], inners, sends)
                calls = char == "(" and out[-1][-1:] not in " \t:,="  # The arguments of a method.
                i = end + 1
                if path := _PS_PATH_OF.match(command, i):
                    i = path.end()
                elif member := _PS_MEMBER.match(command, i):
                    i, values = member.end(), [values[0] if _is_run(values) else UNREAD]
                out.append((values[0] if _is_run(values) else UNREAD) if calls else _as_words(values))
                continue
        if char == '"' and quoted and _starts(before) and (listed := _PS_LITERALS.match(command, i)):
            out.append("Get-Item " + listed[0])
            i, quoted = listed.end(), False
            continue
        out.append(char)
        i += 1
    return _PS_NAME_LISTS.sub(lambda m: " ".join(  # -Exclude a,b
        f"{m[1]} {name}" for name in re.findall(r"'[^']*'|\"[^\"]*\"|[^\s,'\"]+", m[2])), "".join(out))


def _is_run(values: list[str]) -> bool:
    return len(values) == 1 and RUNS.fullmatch(values[0][1:]) is not None


def _starts(before: str) -> bool:
    """Whether a command begins after *before*."""
    return not before or before[-1] in ";|&{}(\n" or before.endswith("\r")


def _statement_end(command: str, start: int) -> int:
    i = start
    while i < len(command):
        char = command[i]
        if char == "`":
            i += 2
        elif char in "'\"":
            i = _quote_end(command, i, powershell=True)
        elif char == "(":
            i = _closing(command, i, powershell=True) + 1
        elif char == "{":
            end = command.find("}", i)
            i = len(command) if end < 0 else end + 1
        elif char in ";\n}":
            return i
        else:
            i += 1
    return len(command)


def _as_words(values: list[str]) -> str:
    return ",".join(f'"{value}"' for value in values)


def _value(inner: str, inners: list[Inner], sends: list[str] | None = None) -> list[str]:
    """The paths a PowerShell expression gives; the name of what runs there when they can't be read."""
    if inner.lstrip()[:1] in {"'", '"'}:
        inner = re.sub(r"(?<=['\",])\s*\n\s*(?=['\"])", ",", inner.strip())  # A list, one to a line.
    values = _plain_value(_powershell(inner, inners, sends))
    return ["$" + _runs(inners, inner)] if values is None else values


def _plain_value(text: str) -> list[str] | None:
    parts = command_words(text, powershell=True)
    if len(parts) != 1:
        return None
    words = parts[0][1]
    if any('"' in word or "`" in word or "\n" in word for word in words):
        return None
    if text.lstrip()[:1] in {"'", '"', "$"}:  # Itself a value, or a list of them, unless it is worked out.
        return None if len(words) > 1 and any(word[:1] in {"+", "-", "="} for word in words[1:]) else words
    name, options, named = words[0].lower(), *ps_arguments(words)
    given = [*options.get("-path", []), *options.get("-literalpath", []), *options.get("-lp", []), *named]
    if name in {"get-location", "gl", "pwd"}:
        return ["$PWD"]
    if name in {"resolve-path", "rvpa", "convert-path", "cvpa", "get-item", "gi"}:
        return given or None
    if name == "join-path":
        joined = [*given, *options.get("-childpath", []), *options.get("-additionalchildpath", [])]
        return ["/".join(joined)] if len(joined) > 1 else None
    if name == "split-path" and set(options) <= {"-path", "-parent", "-literalpath"} and given:
        return [given[0] + "/.."]
    if name in {"get-childitem", "gci", "ls", "dir"}:
        names = [*options.get("-filter", []), *options.get("-include", [])]
        deep = any(len(option) > 1 and "-recurse".startswith(option) for option in options)
        if names and deep:
            return None
        return [f"{folder}/{pattern}" for folder in given or ["."] for pattern in names or ["*"]]
    if name == "new-temporaryfile":
        return ["$" + TEMP_NAME]
    return None


def ps_arguments(words: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    """A PowerShell command's options, each with its values (``[]`` for a switch), and its other words."""
    options: dict[str, list[str]] = {}
    named: list[str] = []
    takes: list[str] | None = None
    for word in words[1:]:
        if takes is not None:
            takes.append(word)
            takes = None
            continue
        if not word.startswith("-") or len(word) < 2:
            named.append(word)
            continue
        option, colon, value = word.partition(":")
        values = options.setdefault(option.lower(), [])
        if colon and value:
            values.append(value)
        elif option.lower() in PS_COMMON_VALUES | PS_TARGETS | PS_NAMES | _PS_OTHER_VALUES:
            takes = values
    return options, named


# cmd.


def cmd_as_powershell(line: str) -> str:
    """cmd's *line* in PowerShell's words, for reading: ``'`` and ``#`` are plain in cmd, ``^`` escapes, brackets hold
    a block and ``for %i in (…) do`` runs its command for each name."""
    loop = _CMD_FOR.search(line)
    if loop:
        body = re.sub(rf"\"?%+(?:~\w*)?{loop[1]}\b\"?", "$_", line[loop.end():])
        listed = ",".join(re.findall(r'"[^"]*"|[^\s,"]+', loop[2])) or "."
        return f"{cmd_as_powershell(line[:loop.start()])} Get-Item {listed} | % {{ {cmd_as_powershell(body)} }}"
    out: list[str] = []
    quoted = False
    i = 0
    while i < len(line):
        char = line[i]
        quoted ^= char == '"'
        if char == "`":
            char = "``"
        elif not quoted and char == "^" and i + 1 < len(line):
            i += 1
            char = "`" + line[i]
        elif not quoted and char in "'#":
            char = "`" + char
        elif not quoted and char in "()":
            char = "{" if char == "(" else "}"
        elif char == "@" and "".join(out).rstrip()[-1:] in {"", "&", "|", "{", "\n"}:
            char = ""  # "@echo off"
        out.append(char)
        i += 1
    return "".join(out)
