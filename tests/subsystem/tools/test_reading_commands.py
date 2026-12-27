"""Which lines only read, by the shell that runs them. The lines here are only classified: none of them runs."""

from __future__ import annotations

import pytest

from row_bot.tools import reading_commands as reading
from row_bot.tools.reading_commands import CMD, FISH, POWERSHELL, SH, only_reads, pipeline

pytestmark = pytest.mark.platform

EVERY = (SH, FISH, POWERSHELL, CMD)

# Lines that do more than read, or that can't be told, in the shells named.
TRICKY = [
    # Quotes and backslashes
    (r'ls \"; rm notes.txt #"', EVERY),
    (r"ls \'; rm notes.txt #'", (SH, FISH, CMD)),
    (r"ls \'; rm notes.txt #''", (SH, FISH, CMD)),
    (r'ls "a\"; Remove-Item notes.txt #"', (POWERSHELL, CMD)),
    (r"ls 'a\' 'b; rm notes.txt #'", (FISH,)),
    ("ls 'a & del notes.txt'", (CMD,)),
    ("grep 'a|del notes.txt' b", (CMD,)),
    ('ls "a', EVERY),
    ("ls 'a", (SH, FISH, POWERSHELL)),
    ('ls """; rm notes.txt; """', EVERY),
    ("ls “a”; rm notes.txt", EVERY),
    ("ls ‘a", EVERY),
    ("ls $'a\\'; rm notes.txt #'", (SH, FISH, POWERSHELL)),
    ("ls a\\", (SH, FISH)),
    ("find . -name \\", (SH, FISH)),
    ("ls ^", (CMD,)),
    ("ls `", (SH, POWERSHELL)),
    # A comment hides the rest of the line from one shell only
    ("ls # rm notes.txt", EVERY),
    ("ls 'a' # b", (SH, FISH, POWERSHELL)),
    ('ls ""# b', (POWERSHELL,)),
    ("ls <# a #> b", EVERY),
    # Chains, redirects, substitutions and variables
    ("ls; rm notes.txt", (SH, FISH, POWERSHELL)),
    ("ls & del notes.txt", EVERY),
    ("ls && rm notes.txt", EVERY),
    ("ls || rm notes.txt", EVERY),
    ("ls |& sh", EVERY),
    ("ls\nrm notes.txt", EVERY),
    ("ls\x00a", EVERY),
    ("ls > notes.txt", EVERY),
    ("cat a>notes.txt", EVERY),
    ("ls | >$null sort", EVERY),
    ('rg a,"b"--pre=x', (POWERSHELL,)),
    ('rg "a",\'b\'--pre=x', (POWERSHELL,)),
    ('rg a,"--pre=x"', (POWERSHELL,)),
    ('git log -n:"1"--output=notes.txt', (POWERSHELL,)),
    ('git log a,-n:"1"--output=notes.txt', (POWERSHELL,)),
    ("git log a,-n:--output=notes.txt", (POWERSHELL,)),
    ('rg -g."a"--pre=x', (POWERSHELL,)),
    ("rg -g.'--pre=x'", (POWERSHELL,)),
    ("rg a,.'--pre=x'", (POWERSHELL,)),
    ('git log a,-n:"--output=notes.txt"', (POWERSHELL,)),
    ("cat a>$null", (POWERSHELL,)),  # A file's name there.
    ("ls ^out", (FISH,)),
    ("ls $(rm notes.txt)", (SH, FISH, POWERSHELL)),
    ('ls "$(rm notes.txt)"', (SH, FISH, POWERSHELL)),
    ('ls "`rm notes.txt`"', (SH, POWERSHELL)),
    ("ls (rm notes.txt)", (SH, FISH, POWERSHELL)),
    ("ls {a,b}", (SH, FISH, POWERSHELL)),
    ("rg x $OPTIONS", (SH, FISH, POWERSHELL)),
    ("echo $^", (SH, POWERSHELL)),
    ("echo $[1+1]", (SH, POWERSHELL)),
    ("echo %OPENAI_API_KEY%", (CMD,)),
    ('echo "%OPENAI_API_KEY%"', (CMD,)),
    ("echo !OPENAI_API_KEY!", (CMD,)),
    ("echo @env:OPENAI_API_KEY", (POWERSHELL,)),
    ("Get-Process @a", (POWERSHELL,)),
    # PowerShell's own rules for words
    ('rg "a"--pre=./x.sh b', (POWERSHELL,)),
    ("rg a --% --pre=./x.sh", EVERY),
    ("Get-Process –ComputerName server01", (POWERSHELL,)),
    ("Get-Content a,", (POWERSHELL,)),
    ('ls "a".Delete()', (SH, FISH, POWERSHELL)),
    ("""rg 'a" --pre=./x.sh "b' src""", (POWERSHELL,)),
    ("""rg 'a b\\' 'c --pre=./x.sh'""", (POWERSHELL,)),
    ("rg -e '' -e --pre=./x.sh", (POWERSHELL,)),
    ("""rg 'a" --pre=./x.sh "b' -- src""", (POWERSHELL,)),
    # Escapes that spell an option
    (r"rg \--pre=./x.sh a", (SH, FISH)),
    (r"rg \x2d-pre=./x.sh a", (FISH,)),
    ("rg '--pre'=./x.sh a", (SH, FISH, POWERSHELL)),
    ('rg --"pre" ./x.sh a', EVERY),
    ("rg ^--pre=./x.sh a", (CMD,)),
    # Options that write a file, run a program, reach another computer or show secrets
    ("git stash list --output=notes.txt", EVERY),
    ("git stash list -p --ext-diff", EVERY),
    ("git log --outpu=notes.txt", EVERY),
    ("git log -p --textconv", EVERY),
    ("git show --output notes.txt", EVERY),
    ("git status --anything", EVERY),
    ("git remote show --anything origin", EVERY),
    ("git --exec-path=. status", EVERY),
    ("git Status", EVERY),
    ("tree -o notes.txt", EVERY),
    ("tree -ao notes.txt", EVERY),
    ("tree -R -L 1 -H .", EVERY),
    # These read their own options, and go on after a value
    ("tree -Lo 3 notes.txt", EVERY),
    ("tree -L3o notes.txt", EVERY),
    ("tree -Po x notes.txt", EVERY),
    ("tree -Io x notes.txt", EVERY),
    ("tree -Ho . notes.txt", EVERY),
    ("tree -To t notes.txt", EVERY),
    ("cat a | less -j5onotes.txt", EVERY),
    ("less -b5onotes.txt a", EVERY),
    ("less -h5onotes.txt a", EVERY),
    ("less -x4,8onotes.txt a", EVERY),
    ("less -y5onotes.txt a", EVERY),
    ("less -z5onotes.txt a", EVERY),
    ("less -j 5onotes.txt a", EVERY),
    ("less --tabs=4onotes.txt a", EVERY),
    ("less --tabs 4onotes.txt a", EVERY),
    ("more -n5onotes.txt a", EVERY),
    ("ps -C -E", EVERY),
    ("ps -CE", EVERY),
    ("tasklist /v/s server01", EVERY),
    ("cat a | sort /r/o notes.txt", EVERY),
    # Another computer's files, however the path starts or where it stands
    (r"cat \/server/share/x", (POWERSHELL, CMD)),
    (r"cat /\server\x", (POWERSHELL, CMD)),
    ("tree \\/server/s", (POWERSHELL, CMD)),
    ("dir /\\server\\s", (POWERSHELL, CMD)),
    (r"cat \??\UNC\server\x", (POWERSHELL, CMD)),
    (r"gc a,\\server\x", (POWERSHELL, CMD)),
    (r"type a;\\server\x", (POWERSHELL, CMD)),
    (r"import-csv a,\\server\s", EVERY),
    (r"rg foo a,\\server\s", (POWERSHELL, CMD)),
    (r"rg foo 'a',\\server\s", (POWERSHELL, CMD)),
    (r"rg -f\\server\x src", (POWERSHELL, CMD)),
    ("grep -f//server/x src", EVERY),
    (r"findstr /g:\\server\x a", (POWERSHELL, CMD)),
    (r"findstr /f:\\server\x a", (POWERSHELL, CMD)),
    (r"findstr /d:a;\\server\x foo", EVERY),
    ("git diff --no-index a \\/server/x", (POWERSHELL, CMD)),
    (r"pip freeze -r \\server\x", (POWERSHELL, CMD)),
    ("date -r //server/x", EVERY),
    # PowerShell's other drives, inside a list
    ("cat a,env:OPENAI_API_KEY", (POWERSHELL, CMD)),
    ("cat a, env:OPENAI_API_KEY", EVERY),
    ("gc -Path a,env:X", (POWERSHELL, CMD)),
    ("gc 'a','env:X'", (POWERSHELL,)),
    ("gc -Path:env:X", EVERY),
    ("select-string foo a,env:*", EVERY),
    (r"get-childitem -path a,hkcu:\Software", EVERY),
    ("tree -L 1 --output=notes.txt", EVERY),
    ("rg --hostname-bin prog x", EVERY),
    ("rg --pre prog x", EVERY),
    ("rg -n --pre=prog x", EVERY),
    ("fd -x rm", EVERY),
    ("fd -Hx rm", EVERY),
    ("fd --exec=rm", EVERY),
    ("ag --pager prog x", EVERY),
    ("find . -delete", EVERY),
    ("find . -fprintf notes.txt %p", EVERY),
    ("find . -okdir rm", EVERY),
    ("file -C -m magic", EVERY),
    ("less -o notes.txt a.log", EVERY),
    ("less --log-file=notes.txt a.log", EVERY),
    ("less -k keys a.log", EVERY),
    ('less "+!rm notes.txt" a.log', EVERY),
    ("ls | sort -o notes.txt", EVERY),
    ("ls | sort -ro notes.txt", EVERY),
    ("ls | sort /o notes.txt", EVERY),
    ("ls | sort --compress-program=prog", EVERY),
    ("ls | sort -bottom", (SH, FISH, CMD)),
    ("pip list --python ./python", EVERY),
    ("pip freeze --log=notes.txt", EVERY),
    ("date 01010000", EVERY),
    ("date 01-01-2020", (SH, FISH, CMD)),
    ("date -us 2020-01-01", EVERY),
    ("date -f %Y 2020", EVERY),
    ("hostname attacker", EVERY),
    ("dig -f notes.txt @server.example", EVERY),
    ("systeminfo /s server01", EVERY),
    ("tasklist /s server01 /u a /p b", EVERY),
    ("Get-Process -c server01", EVERY),
    ("ps -c server01", (POWERSHELL,)),
    ("ps auxe", (SH, FISH, CMD)),
    ("ps -E", (SH, FISH, CMD)),
    ("gc env:OPENAI_API_KEY", EVERY),
    ("git diff --no-index //server/a b", EVERY),
    # An option nobody listed
    ("ls --anything", EVERY),
    ("grep --anything x", EVERY),
    ("Get-ChildItem -Anything x", EVERY),
    # A program that isn't on the list
    ("lsof", EVERY),
    ("=ls", EVERY),
    ("'ls -la'", (SH, FISH, POWERSHELL)),
]


@pytest.mark.parametrize(("line", "shells"), TRICKY)
def test_a_line_that_does_more_or_cant_be_told_never_only_reads(line, shells, tmp_path):
    assert [shell for shell in shells if only_reads(line, shells=(shell,), folder=tmp_path)] == []


# What each shell makes of a line it is certain of.
@pytest.mark.parametrize(("line", "shell", "words"), [
    (r"ls foo\ bar", SH, ["ls", "foo bar"]),
    (r"ls foo\ bar", POWERSHELL, ["ls", "foo\\", "bar"]),
    (r"dir C:\Users", CMD, ["dir", r"C:\Users"]),
    (r'dir "C:\Program Files\"', POWERSHELL, ["dir", "C:\\Program Files\\"]),
    (r"find . -name \*.py", SH, ["find", ".", "-name", "*.py"]),
    (r'grep "a\\.b" c', SH, ["grep", r"a\.b", "c"]),
    (r'grep "a\\.b" c', POWERSHELL, ["grep", r"a\\.b", "c"]),
    ("echo 'it''s'", SH, ["echo", "its"]),
    ("echo 'it''s'", POWERSHELL, ["echo", "it's"]),
    ("echo 'a b'", CMD, ["echo", "'a", "b'"]),
    ("echo 'a'b", SH, ["echo", "ab"]),
    ("echo 'a'b", POWERSHELL, ["echo", "a", "b"]),
    ("echo a#b", SH, ["echo", "a#b"]),
    ("echo ^&", CMD, ["echo", "&"]),
    ("git log --format=%h", CMD, ["git", "log", "--format=%h"]),
    ("ls 2>/dev/null", SH, ["ls"]),
    ("ls 2>$null", POWERSHELL, ["ls"]),
    ("dir 2>nul", CMD, ["dir"]),
])
def test_a_line_is_split_as_its_shell_splits_it(line, shell, words):
    assert pipeline(line, shell) == [words]


# Ordinary lines, in every shell that can run them.
@pytest.mark.parametrize("line", [
    "ls -la", "ls -lah --color=auto src", "ls *.py", "dir /s /b", "tree -a -L 3 --dirsfirst", "tree /f /a", "tree -L2 src", "tree -H . -T Files src", "cat a | less -N -j5 -x4",
    "less -j 5 a", "more -n 5 a",
    "cat -n app.py", "head -20 app.py", "head -c 200 app.py", "tail -f app.log", "wc -l app.py",
    "grep -rnE foo src --include=*.py", "grep -A3 -B 2 foo a.txt", "grep -- -x a.txt", "rg -n foo -g *.py",
    "rg --hidden --no-ignore -C3 foo src", "rg -tpy -e foo -e bar", "fd -e py", "fd -t f foo src",
    "find . -name a -type f -mtime -7", "find . -size +10M -print0", "du -sh .", "df -h", "stat app.py",
    "file -b --mime-type a.png", "git status --short --branch", "git status -uno", "git log --oneline --graph --all -20",
    "git log -p -S foo -- app.py", "git log --since=2.weeks --author=Ana --stat", "git diff --stat --cached",
    "git diff -U10 main...HEAD", "git diff --name-only", "git show --stat HEAD~2", "git show HEAD:app.py", "git branch -a",
    "git branch --show-current", "git tag -l v1.0", "git remote -v", "git remote get-url origin", "git stash list",
    "git stash list --stat --date=relative", "pip list --outdated --format=json", "pip show -f requests", "date",
    "date +%F", "whoami", "uname -a", "ping -c 4 example.com", "nslookup -type=mx example.com", "echo hello",
    "ls | sort -r | head -5", "cat a.txt | sort -t : -k2 | wc -l", "git log --oneline | head -5",
])
def test_ordinary_reading_lines_only_read_in_every_shell(line, tmp_path):
    assert [shell for shell in EVERY if not only_reads(line, shells=(shell,), folder=tmp_path)] == []


@pytest.mark.parametrize("line", [
    "Get-ChildItem -Recurse -Filter *.py -ErrorAction SilentlyContinue",
    "Get-ChildItem -Rec -File | Sort-Object Length -Descending | Select-Object -First 5 Name, Length",
    r'dir "C:\Program Files\"',
    "dir C:\\Users\\",
    "Get-Content app.log -Tail 100 | Select-String -Pattern '-Error-' -SimpleMatch",
    "Get-Process | Where-Object CPU -gt -1 | Format-Table Name, Id -AutoSize",
    "Import-Csv sales.csv -Delimiter ','",
    """rg '"name": "x"' package.json""",
    "ps python",
])
def test_ordinary_powershell_lines_only_read(line, tmp_path):
    assert only_reads(line, shells=(POWERSHELL,), folder=tmp_path)


def test_a_line_only_reads_when_it_does_in_each_shell_that_may_run_it(tmp_path):
    line = r"find . -name \*.py ; "
    assert not only_reads(line, shells=(SH, POWERSHELL), folder=tmp_path)
    line = "grep 'a|b' notes.txt"
    assert only_reads(line, shells=(SH, POWERSHELL), folder=tmp_path)
    assert not only_reads(line, shells=(SH, POWERSHELL, CMD), folder=tmp_path)


def test_a_wildcard_asks_where_a_files_name_would_become_an_option(tmp_path):
    assert only_reads("rg foo *.py", shells=(SH,), folder=tmp_path)
    assert not only_reads("rg foo *.py", shells=(SH,))  # The folder isn't known.
    (tmp_path / "--pre=x.py").write_text("", encoding="utf-8")
    assert not only_reads("rg foo *.py", shells=(SH,), folder=tmp_path)
    assert not only_reads("find * -name a", shells=(SH,), folder=tmp_path)
    assert not only_reads("rg foo ''*", shells=(SH,), folder=tmp_path)
    assert not only_reads("rg -e *", shells=(SH,), folder=tmp_path)
    assert only_reads("rg -- foo *.py", shells=(SH,), folder=tmp_path)
    assert only_reads("rg foo src/*.py", shells=(SH,), folder=tmp_path)
    assert only_reads("cat *", shells=(SH,), folder=tmp_path)  # None of its options does more.


def test_a_typed_line_may_not_use_an_earlier_one(tmp_path):
    assert only_reads("echo !rm", shells=(SH,), folder=tmp_path)
    assert not only_reads("echo !rm", shells=(SH,), folder=tmp_path, typed=True)
    assert not only_reads('echo "!rm"', shells=(SH,), folder=tmp_path, typed=True)
    assert only_reads("find . ! -name a", shells=(SH,), folder=tmp_path, typed=True)


def test_the_folder_variables_start_a_path_only_where_they_are_asked_for(tmp_path):
    for line in ("ls $HOME/projects", 'cat "$PWD/a b.txt"', "ls ${HOME}"):
        assert only_reads(line, shells=(SH, POWERSHELL), folder=tmp_path, folders=True)
        assert not only_reads(line, shells=(SH,), folder=tmp_path)
    assert not only_reads("ls $home/a", shells=(SH,), folder=tmp_path, folders=True)
    assert not only_reads("ls $HOMES", shells=(SH,), folder=tmp_path, folders=True)


@pytest.mark.parametrize(("system", "shell", "expected"), [
    ("Windows", None, (POWERSHELL,)), ("Linux", None, (SH,)), ("Darwin", "/bin/zsh", (SH,)),
    ("Linux", "/usr/bin/fish", (FISH,)), ("Darwin", "/usr/local/bin/pwsh", (POWERSHELL,)),
])
def test_the_shell_is_the_one_commands_run_in(monkeypatch, system, shell, expected):
    monkeypatch.setattr(reading.platform, "system", lambda: system)
    monkeypatch.delenv("SHELL", raising=False)
    if shell:
        monkeypatch.setenv("SHELL", shell)
    assert reading.shells_here() == expected


def test_a_terminals_shell_is_known_only_by_its_name(monkeypatch):
    monkeypatch.setattr(reading.platform, "system", lambda: "Windows")
    assert reading.terminal_shells("Windows PowerShell") == (POWERSHELL,)
    assert reading.terminal_shells("cmd.exe") == (CMD,)
    assert reading.terminal_shells("Git Bash") == (SH,)
    assert set(reading.terminal_shells("WindowsTerminal")) == {POWERSHELL, CMD, SH}


def test_lines_are_joined_in_sh_and_a_folder_change_is_followed(tmp_path):
    from row_bot.tools.shell_tool import classify_command

    assert classify_command("find . -name \\\nls -delete", shells=(SH,)) == "needs_approval"
    assert classify_command("ls -la\nrg foo *.py", cwd=tmp_path, shells=(SH,)) == "safe"
    assert classify_command("rg foo *.py", files_in=tmp_path, shells=(SH,)) == "safe"
    assert classify_command("cd src\nrg foo *.py", cwd=tmp_path, shells=(SH,)) == "needs_approval"


DEVELOPER = [
    (r'ls "a\"; Remove-Item notes.txt #"', (POWERSHELL,), "delete"),
    (r'ls \"; rm notes.txt #"', (SH,), "delete"),
    (r"ls \'; rm notes.txt #''", (SH,), "delete"),
    (r'echo "a\"; git push #"', (POWERSHELL, SH), "git_push"),
    ("git status; rm -rf build", (SH,), "delete"),
    ("git status\nnpm install", (SH,), "run_install"),
    ("ls & rm notes.txt", (SH,), "delete"),
    ("& rm notes.txt", (POWERSHELL,), "delete"),
    ("tree -o notes.txt", (SH,), "run_command"),
    ("tree -R -L 1 -H .", (SH,), "run_command"),
    ("rg --hostname-bin prog x", (SH,), "run_command"),
    ("gc env:OPENAI_API_KEY", (POWERSHELL,), "run_command"),
    ("python version", (SH,), "run_command"),
    ("yarn version", (SH,), "run_command"),
    ("npm version", (SH,), "run_safe_command"),
    ("python -V", (SH,), "run_safe_command"),
    ("python script.py 2>&1", (SH,), "run_command"),
    ("ls $PWD/src", (SH,), "run_safe_command"),
    ("git log --oneline -5", (SH, POWERSHELL), "run_safe_command"),
    ("ls | head", (SH,), "run_command"),  # As before: a pipe isn't on Developer Studio's list.
]


@pytest.mark.parametrize(("line", "shells", "action"), DEVELOPER)
def test_developer_studio_reads_a_line_as_its_shell_does(line, shells, action, tmp_path):
    from row_bot.developer.runtime import classify_command_action

    assert classify_command_action(line, shells, tmp_path) == action
