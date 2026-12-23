"""The Developer tools keep Row-Bot's private data folder private, as run_command and the file tools do."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.platform

SECRET = "made-up-value"


@pytest.fixture
def developer(tmp_path, monkeypatch, reload_for_data_dir):
    """A code folder next to ~/.row-bot, and the tools on it."""
    home = tmp_path / "home"
    code = home / "code"
    code.mkdir(parents=True)
    (home / ".row-bot").mkdir()
    (home / ".row-bot" / "keys.txt").write_text(SECRET, encoding="utf-8")
    (code / "notes.txt").write_text("plain words\n--flag here\n", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: home))
    _gate, registry, shell_tool, runtime, tool = reload_for_data_dir(
        home / ".row-bot", "row_bot.tools.approval_gate", "row_bot.tools.registry", "row_bot.tools.shell_tool",
        "row_bot.developer.runtime", "row_bot.tools.developer_tool")

    def run(command: str, level: str = "full", *, confirmed: bool = False):
        return runtime.run_workspace_shell_command(
            str(code), command, level, workspace_id="", thread_id="", confirmed=confirmed)

    def open_folder(folder: Path) -> None:
        monkeypatch.setattr(tool, "_active_workspace", lambda **_kw: (SimpleNamespace(path=str(folder)), folder))

    return SimpleNamespace(home=home, code=code, run=run, tool=tool, registry=registry, open_folder=open_folder)


@pytest.mark.parametrize("command", [
    "cat ../.row-bot/keys.txt",
    "cat ../.row-b*/keys.txt",
    'cat "{home}/.row-bot/keys.txt"',
])
@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_a_command_that_reads_it_is_refused(developer, command, level):
    result = developer.run(command.format(home=developer.home.as_posix()), level, confirmed=True)

    assert not result.ran
    assert "private data folder" in result.stderr
    assert not result.decision.requires_approval


def test_with_the_setting_on_it_asks(developer):
    developer.registry.set_tool_config("shell", "allow_data_folder", True)

    result = developer.run("cat ../.row-bot/keys.txt", "approve")

    assert not result.ran and result.decision.requires_approval


def test_a_search_above_it_asks(developer):
    (developer.home / ".profile").write_text("", encoding="utf-8")
    for command in ("grep -r value ..", "cat ../.*"):  # The pattern takes in everything beside it too.
        result = developer.run(command, "approve")

        assert not result.ran and result.decision.requires_approval, command


def test_an_ordinary_command_still_runs_without_asking(developer):
    result = developer.run("cat *.txt", "approve")

    assert result.ran and "plain words" in result.stdout


def test_the_tools_leave_it_out_of_a_code_folder_that_holds_it(developer, monkeypatch):
    developer.open_folder(developer.home)
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: (_ for _ in ()).throw(FileNotFoundError("rg")))

    assert developer.tool._search(SECRET) == "No matches found."
    assert "code/notes.txt:1" in developer.tool._search("plain words")
    with pytest.raises(ValueError, match="private data folder"):
        developer.tool._read_file(".row-bot/keys.txt")


def test_ripgrep_is_told_to_leave_it_out_and_takes_the_words_as_words(developer, monkeypatch):
    given: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", lambda args, **_k: given.append(args) or SimpleNamespace(stdout=""))
    developer.open_folder(developer.home)
    developer.tool._search("--flag", glob="*.txt")

    args = given[0]
    assert args[-2:] == ["--regexp", "--flag"]
    assert args.index("!/.row-bot/**") > args.index("*.txt"), "the later of two patterns decides"


@pytest.mark.parametrize("command", ["cat ../other/notes.txt", "ls ..", "rg words ..", "git -C ../other log"])
def test_a_read_outside_the_code_folder_asks_and_one_inside_runs(developer, command):
    """5.6 run_cmd: a read-only command outside the code folder asks, as the file tools do."""
    (developer.home / "other").mkdir()
    (developer.home / "other" / "notes.txt").write_text("someone else's\n", encoding="utf-8")

    outside = developer.run(command, "approve")
    inside = developer.run("cat notes.txt", "approve")

    assert not outside.ran and outside.decision.requires_approval
    assert inside.ran and not inside.decision.requires_approval and "plain words" in inside.stdout
