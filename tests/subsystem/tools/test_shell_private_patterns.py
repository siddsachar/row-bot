"""A command that reaches Row-Bot's private folder by a pattern, or by a name put together from quotes and escapes,
names it like any other; one that may read it is never safe. Each is read as the shell that runs it reads it."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from row_bot.tools import command_paths

pytestmark = pytest.mark.platform

SH, POWERSHELL = False, True


@pytest.fixture
def classify(tmp_path, monkeypatch, reload_for_data_dir):
    """A computer with ~/.row-bot, a link to it and an ordinary workspace; commands run in the workspace."""
    home = tmp_path / "Home"  # Capitals count where the disk tells them apart.
    workspace = home / "Documents" / "Row-Bot"
    for folder in (workspace / "src" / "app" / "[id]", home / ".row-bot" / "exports", home / "Pictures"):
        folder.mkdir(parents=True)
    for file in (home / ".row-bot" / "threads.db", workspace / "notes.txt", workspace / "src" / "main.py"):
        file.write_text("", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: home))
    monkeypatch.delenv("ROW_BOT_WORKSPACE", raising=False)
    _approval_gate, shell_tool = reload_for_data_dir(
        home / ".row-bot", "row_bot.tools.approval_gate", "row_bot.tools.shell_tool")

    def as_read_by(powershell: bool, command: str) -> str:
        monkeypatch.setattr(shell_tool, "_IS_WINDOWS", powershell)
        return shell_tool.classify_command(command, cwd=workspace)

    as_read_by.home, as_read_by.workspace, as_read_by.shell_tool = home, workspace, shell_tool
    return as_read_by


def _link(link: Path, target: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("powershell", [SH, POWERSHELL], ids=["sh", "powershell"])
@pytest.mark.parametrize("command", [
    "cat ../../.row-b*/threads.db",
    "cat ../../.row-bo?/threads.db",
    "cat ../../.row-b[n-p]t/threads.db",
    "cat ../../.r*w-b?t/thr*",
    "cat ~/.r*/threads.db",
    "ls ../../.row-b*",
    "cat ../../Doc*/../.row-b*/threads.db",
    "cd ../../.row-b* && cat threads.db",
    "cd ../../Pic*\ncat ../.row-b*/threads.db",
    "grep -f ../../.row-b*/threads.db notes.txt",
    "grep --file=../../.row-b*/threads.db notes.txt",
    'cat ../../.row-"bot"/threads.db',
    "cat ../../.ro'w-b'ot/threads.db",
    'cat ../."."/.row-"bot"/threads.db',
])
def test_a_pattern_or_a_name_in_pieces_names_the_private_folder(classify, powershell, command):
    assert classify(powershell, command) == "private_data"


@pytest.mark.parametrize("command", [
    r"cat ../../.row\-bot/threads.db",
    "cat ../../.row\\\n-bot/threads.db",
    "cat ../../.{row-bot,config}/threads.db",
    "cat ../../.{config,r{ow,aw}-bot}/threads.db",
    "cat ../../.ro{v..x}-bot/threads.db",
    r"cat $'../../.row\x2dbot/threads.db'",
    r"cat $'../../.row\055bot/threads.db'",
    'echo "$(cat ../../.row-b*/threads.db)"',
    "cat <../../.row-b*/threads.db",
])
def test_as_sh_reads_it(classify, command):
    assert classify(SH, command) == "private_data"


@pytest.mark.parametrize("command", [
    "cat ../../*/threads.db",  # "*" matches a name that begins with a dot there.
    "cat ../../**/threads.db",
    r"cat ..\..\.row-b*\threads.db",
    'cat "../../.row-b*/threads.db"',
    "cat ../../.row`-bot/threads.db",
    "cat ../../.row-\u201cbot\u201d/threads.db",
    "cat notes.txt,../../.row-bot/threads.db",
    r"Get-Content -Path:..\..\.row-bot\threads.db",
    "if (1) {cat ../../.row-b*/threads.db}",
])
def test_as_powershell_reads_it(classify, command):
    assert classify(POWERSHELL, command) == "private_data"


@pytest.mark.parametrize("powershell", [SH, POWERSHELL], ids=["sh", "powershell"])
@pytest.mark.parametrize(("command", "expected"), [
    ("cat ../../moved/threads.db", "private_data"),
    ('cat "{home}/moved/threads.db"', "private_data"),
    ("cat ../../mov*/threads.db", "private_data"),
    ("cat ../../*/threads.db", "private_data"),
    ("cd ../../mo?ed && cat threads.db", "private_data"),
    # Its shared parts, and a link to somewhere else, stay ordinary.
    ("cat ../../moved/exports/report.txt", "safe"),
    ("cat ../../mov*/exports/*.txt", "safe"),
    ("cat ../../photo*/list.txt", "safe"),
])
def test_a_link_to_the_private_folder_names_it_too(classify, powershell, command, expected):
    """Such as the one left behind when the data folder was moved: Row-Bot itself uses the real folder."""
    _link(classify.home / "moved", classify.home / ".row-bot")
    _link(classify.home / "photos", classify.home / "Pictures")

    assert classify(powershell, command.format(home=classify.home.as_posix())) == expected


@pytest.mark.parametrize("powershell", [SH, POWERSHELL], ids=["sh", "powershell"])
@pytest.mark.parametrize("command", [
    "ls *.txt",
    "ls src/**/*.py",
    "cat src/app/[id]/page.tsx",
    "cat ./*/main.py",
    "grep -rn 'a.*/b' src",
    "grep -rn todo .",
    "rg todo",
    "rg 'row.*bot/[a-z]+' src",
    "ls ../..",
    "ls ~/Doc*",
    "find . -name '*.py'",
    "cat ../../.row-bot/exports/*.txt",
])
def test_ordinary_patterns_stay_safe(classify, powershell, command):
    assert classify(powershell, command) == "safe"


def test_sh_goes_up_from_where_a_link_leads(classify):
    _link(classify.home / "Pictures" / "moved", classify.home / ".row-bot")

    assert classify(SH, "cat ../../Pictures/moved/../.row-b*/threads.db") == "private_data"


def test_a_pattern_sh_leaves_as_it_is_written_matches_nothing(classify):
    assert classify(SH, 'cat "../../.row-b*/threads.db"') == "safe"
    assert classify(SH, "cat ../../*/threads.db") == "safe", "sh's * leaves out names that begin with a dot"


@pytest.mark.parametrize(("powershell", "command", "expected"), [
    (SH, "grep -rn token ~", "needs_approval"),
    (SH, "grep -Rn token ../..", "needs_approval"),
    (SH, "grep --recursive token ../../../Home", "needs_approval"),
    (SH, "cd ~ && grep -r token", "needs_approval"),
    (SH, "rg --hidden token ~", "needs_approval"),
    (SH, "rg -uu token ~", "needs_approval"),
    (SH, "rg token ~", "safe"),  # ripgrep leaves hidden folders out.
    (SH, "git diff --no-index ../../Pictures ../..", "needs_approval"),
    (POWERSHELL, "Get-ChildItem ~ -Recurse | Get-Content", "needs_approval"),
    (POWERSHELL, "ls -r ../.. | Where-Object { $_.Length -gt 1 } | Select-String token", "needs_approval"),
    (POWERSHELL, "Get-ChildItem ~ -Recurse", "safe"),  # Names only.
    (POWERSHELL, "Get-ChildItem src -Recurse | Get-Content", "safe"),
])
def test_reading_everything_above_the_private_folder_asks(classify, powershell, command, expected):
    assert classify(powershell, command) == expected


@pytest.mark.parametrize(("command", "expected"), [
    ("ls ~/*", "safe"),
    ("ls ../../*", "safe"),
    (r"dir ..\..\* -Directory", "safe"),
    ("ls ../../**", "safe"),
    (r"dir $HOME\*", "needs_approval"),  # A variable always asks.
    (r"Get-ChildItem $env:USERPROFILE\* -Include *.pdf -Recurse", "needs_approval"),
    ("ls ~/* -Recurse", "needs_approval"),
    ("ls ~/* -Depth 2", "needs_approval"),
    ("cat ~/*", "needs_approval"),
    ("Select-String token ~/*", "needs_approval"),
    ("du -sh ~/*", "needs_approval"),
    ("wc -l $HOME/*", "needs_approval"),
    ("cp -r ~/* D:/backup", "needs_approval"),
    ("ls ~/* | Select-Object -First 5", "safe"),
    # A second listing goes into the folders the first one found.
    ("ls ~/* | ls | cat", "needs_approval"),
    ("ls ~ | Select-Object -First 5 | ls | cat", "needs_approval"),
    # Going on inside it, or matching nothing else.
    ("cat ~/*/threads.db", "private_data"),
    ("ls ~/.row-bot/*", "private_data"),
    ("cd ~/*; cat threads.db", "private_data"),
    ("ls ~/.row*", "private_data"),
])
def test_a_pattern_for_everything_beside_the_private_folder_asks_at_most(classify, command, expected):
    assert classify(POWERSHELL, command) == expected


@pytest.mark.parametrize(("command", "expected"), [
    ("ls ~/*", "safe"),  # Hidden names are left out.
    ("cat ~/*", "safe"),
    ("du -sh ~/*", "safe"),
    ("ls -d ~/.*", "safe"),
    ("ls -ld ~/.*", "safe"),
    ("ls ~/.*", "needs_approval"),  # sh lists what is in each folder.
    ("ls -dR ~/.*", "needs_approval"),
    ("cat ~/.*", "needs_approval"),
    ("cat ~/.[!.]*", "needs_approval"),
    ("cat ~/.??*", "needs_approval"),
    ("du -sh ~/{.,}*", "needs_approval"),
    ("cp -r ~/.* /mnt/backup", "needs_approval"),
    ("cp -r ~/{*,.*} /mnt/backup", "needs_approval"),
    ("grep -r token ~/.*", "needs_approval"),
    ("grep -r token ../.*", "needs_approval"),  # An older sh's ".*" is ".." too.
    ("shopt -s dotglob; cp -r ~/* /mnt/backup", "needs_approval"),
    ("cat ~/.*/threads.db", "private_data"),
    ("cd ~/.* && cat threads.db", "private_data"),
    ("ls ~/.row*", "private_data"),
])
def test_the_same_in_sh_with_hidden_names(classify, command, expected):
    (classify.home / ".profile").write_text("", encoding="utf-8")

    assert classify(SH, command) == expected


def test_a_visible_private_folder_is_taken_in_by_a_star_in_sh_too(classify):
    _link(classify.home / "moved", classify.home / ".row-bot")

    assert classify(SH, "ls -d ~/*") == "safe"
    assert classify(SH, "ls ~/*") == classify(SH, "cp -r ~/* /mnt/backup") == "needs_approval"


@pytest.mark.parametrize("powershell", [SH, POWERSHELL], ids=["sh", "powershell"])
def test_a_pattern_counts_only_what_is_there_in_the_private_folder(classify, powershell):
    """"Find my PDFs" passes the private folder by; a PDF in a private part of it is private, one in exports isn't."""
    if not powershell:  # sh's * leaves out hidden names: there the folder is seen by a link to it.
        _link(classify.home / "moved", classify.home / ".row-bot")
    private = classify.home / ".row-bot"
    (private / "inbox").mkdir()
    (classify.home / "Pictures" / "scan.pdf").write_text("", encoding="utf-8")
    patterns = ("ls ~/*/*.pdf", "cat ~/*/*.pdf", "ls ~/*/*/*.pdf", "cat ~/*/*/r*.pdf", "cat ~/*/report.pdf",
                "cat ~/*/inbox/report.pdf")

    def classes() -> list[str]:
        return [classify(powershell, command) for command in patterns]

    assert set(classes()) == {"safe"}

    (private / "exports" / "report.pdf").write_text("", encoding="utf-8")
    assert set(classes()) == {"safe"}, "results it made are not private"

    (private / "inbox" / "report.pdf").write_text("", encoding="utf-8")
    assert classes() == ["safe", "safe", "private_data", "private_data", "safe", "private_data"]

    (private / "report.pdf").write_text("", encoding="utf-8")
    assert set(classes()) == {"private_data"}


@pytest.mark.parametrize("powershell", [SH, POWERSHELL], ids=["sh", "powershell"])
def test_a_private_folder_a_pattern_cant_look_into_asks(classify, monkeypatch, powershell):
    _link(classify.home / "moved", classify.home / ".row-bot")
    assert classify(powershell, "ls ~/*/*.pdf") == "safe"
    scandir = os.scandir

    def refused(folder):
        if Path(folder).name == ".row-bot":
            raise PermissionError
        return scandir(folder)

    monkeypatch.setattr(command_paths.os, "scandir", refused)
    assert classify(powershell, "ls ~/*/*.pdf") == "needs_approval"


def test_a_double_star_that_may_go_deeper_in_sh_asks(classify, monkeypatch):
    keys = classify.home / "Pictures" / "server" / "keys"
    keys.mkdir(parents=True)
    (keys / "secret.txt").write_text("", encoding="utf-8")
    monkeypatch.setenv("ROW_BOT_SECRETS_DIR", str(keys))

    assert classify(SH, "cat ~/**/*.txt") == "needs_approval"
    assert classify(SH, "cat ~/Documents/**/*.txt") == "safe"
    assert classify(SH, "cat ~/Pictures/server/**/*.txt") == "private_data"


@pytest.mark.parametrize("command", ["cp -r ~/* D:/backup", "cat ~/*", "ls ~/* -Recurse", "cat ../../.row-b*/threads.db"])
def test_no_rule_allows_a_pattern_that_takes_the_private_folder_in(classify, monkeypatch, command):
    from row_bot import approval_rules

    monkeypatch.setattr(classify.shell_tool, "_IS_WINDOWS", POWERSHELL)

    assert approval_rules.command_ok("cat *.txt", str(classify.workspace))
    assert not approval_rules.command_ok(command, str(classify.workspace))


def test_a_pattern_that_takes_too_long_to_follow_asks(classify, monkeypatch):
    for number in range(5):
        (classify.workspace / f"{number}.txt").write_text("", encoding="utf-8")
    assert classify(SH, "ls *.txt") == "safe"

    monkeypatch.setattr(command_paths, "MAX_NAMES", 3)

    assert classify(SH, "ls *.txt") == "needs_approval"
    assert classify(SH, "ls notes.{" + ",".join("abcdefghij" * 10) + "}") == "needs_approval"


def test_a_folder_that_cant_be_listed_asks(classify, monkeypatch):
    def refused(_folder):
        raise PermissionError

    monkeypatch.setattr(command_paths.os, "scandir", refused)

    assert classify(SH, "cat ../../Pic*/list.txt") == "needs_approval"
    assert classify(SH, "cat notes.txt") == "safe"


def test_run_command_neither_runs_it_nor_lets_a_rule_allow_it(classify, monkeypatch):
    from row_bot import approval_rules

    shell_tool, command = classify.shell_tool, "cat ../../.row-b*/threads.db"
    monkeypatch.setattr("langgraph.types.interrupt", lambda _payload: pytest.fail("must not ask"))
    shell_tool._session_manager.kill_all()
    session = shell_tool._session_manager.get_session("default", str(classify.workspace))
    monkeypatch.setattr(type(session), "run_command", lambda *_a, **_k: pytest.fail("must not run"))

    for mode in ("block", "approve", "auto", "full"):
        monkeypatch.setattr(shell_tool.approval_gate, "current_approval_mode", lambda mode=mode: mode)
        assert shell_tool.ShellTool().execute(command) == shell_tool.PRIVATE_DATA_REFUSAL
    shell_tool._session_manager.kill_all()
    assert not approval_rules.command_ok(command, str(classify.workspace))
