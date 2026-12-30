"""A read-only shell command that reaches outside the workspace asks, as the file tools do (5.6 run_cmd).

In a real run a "safe" Get-ChildItem listed the folder above the workspace without asking and found another run's
file. Read-only commands still run at once inside the workspace, and in the folder the shell is in, which is the
workspace or one the person approved a "cd" to. Nothing runs here: the shell session is a fake.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

SAFE = "Approval: not needed (safe command)"
OUTSIDE = "reaches files outside the workspace"


class _Session:
    def __init__(self, cwd: Path, ran: list[str]) -> None:
        self.cwd, self.ran = str(cwd), ran

    def run_command(self, command: str, **_kwargs) -> dict:
        self.ran.append(command)
        return {"output": "done", "exit_code": 0, "duration": 0.0, "cwd": self.cwd}


@pytest.fixture
def shell(tmp_path, monkeypatch, reload_for_data_dir):
    approval_gate, shell_tool = reload_for_data_dir(
        tmp_path / "data", "row_bot.tools.approval_gate", "row_bot.tools.shell_tool")
    workspace = tmp_path / "home" / "Row-Bot"
    (workspace / "src").mkdir(parents=True)
    (workspace / "README.md").write_text("notes\n", encoding="utf-8")
    other = tmp_path / "home" / "other-run"
    other.mkdir()
    (other / "receipts.csv").write_text("total,12\n", encoding="utf-8")
    monkeypatch.setattr(shell_tool, "workspace_folder", lambda: workspace)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "approve")
    ran: list[str] = []
    cards: list[dict] = []

    def ask(payload: dict) -> bool:
        cards.append(payload)
        return False

    monkeypatch.setattr("langgraph.types.interrupt", ask)

    def run(command: str, cwd: Path = workspace) -> str:
        monkeypatch.setattr(shell_tool._session_manager, "get_session", lambda *_: _Session(cwd, ran))
        return shell_tool.ShellTool().execute(command)

    return type("Shell", (), {"run": staticmethod(run), "ran": ran, "cards": cards, "workspace": workspace,
                              "other": other, "module": shell_tool, "gate": approval_gate})


@pytest.mark.parametrize("command", [
    "ls ..",
    "Get-ChildItem -Recurse ..",
    "cat ../other-run/receipts.csv",
    "rg total ..",
    "find .. -name '*.csv'",
    "cat ~/.ssh/config",
    "git -C ../other-run status",
])
def test_a_read_outside_the_workspace_asks_and_a_no_runs_nothing(shell, command):
    result = shell.run(command)

    assert [card["tool"] for card in shell.cards] == ["run_command"]
    assert result == "Approval: asked; denied by you — did not run\nCommand cancelled by user."
    assert shell.ran == []


def test_a_named_folder_elsewhere_asks_too(shell):
    shell.run(f"Get-Content {shell.other / 'receipts.csv'}")

    assert len(shell.cards) == 1 and shell.ran == []


@pytest.mark.parametrize("command", [
    "ls", "cat README.md", "Get-ChildItem src", "git status", "git log -- src", "rg notes", "grep -r notes .",
    "find . -name '*.md'", "cat src/../README.md", "echo /usr is a folder", "whoami",
])
def test_a_read_in_the_workspace_still_runs_at_once(shell, command):
    result = shell.run(command)

    assert shell.cards == []
    assert result.startswith(SAFE) and shell.ran == [command]


@pytest.mark.skipif(sys.platform != "linux", reason="a file system where Row-Bot and row-bot are two folders")
def test_a_folder_that_differs_from_the_workspace_only_in_case_is_elsewhere_on_linux(shell):
    twin = shell.workspace.parent / "row-bot"
    twin.mkdir()
    (twin / "notes.txt").write_text("someone else's\n", encoding="utf-8")

    shell.run(f"cat {twin / 'notes.txt'}")

    assert len(shell.cards) == 1 and shell.ran == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows folders ignore case")
def test_the_workspace_named_in_another_case_is_still_inside_on_windows(shell):
    command = f"Get-Content {str(shell.workspace / 'README.md').lower()}"

    assert shell.run(command).startswith(SAFE)
    assert shell.cards == [] and shell.ran == [command]


def test_the_folder_the_shell_was_approved_into_is_read_at_once_and_above_it_asks(shell):
    """After an approved "cd ../other-run", its files are read without asking again; the folder above it asks."""
    assert shell.run("cat receipts.csv", cwd=shell.other).startswith(SAFE)
    assert shell.run("ls ../Row-Bot", cwd=shell.other).startswith(SAFE)
    assert shell.cards == []

    shell.run("ls ../..", cwd=shell.other)

    assert len(shell.cards) == 1 and shell.ran == ["cat receipts.csv", "ls ../Row-Bot"]


def test_on_auto_the_reviewer_is_told_it_reaches_outside(shell, monkeypatch):
    from row_bot.approval_review import ReviewVerdict

    monkeypatch.setattr(shell.gate, "current_approval_mode", lambda: "auto")
    seen: list[dict] = []
    monkeypatch.setattr("row_bot.approval_review.review",
                        lambda payload, **kw: seen.append({**payload, **kw}) or ReviewVerdict("approve", "Asked for."))

    result = shell.run("cat ../other-run/receipts.csv")

    assert len(seen) == 1 and OUTSIDE in str(seen[0])
    assert result.startswith("Approval: approved by the reviewer") and shell.ran == ["cat ../other-run/receipts.csv"]


def test_a_background_read_started_in_a_folder_elsewhere_asks(shell, monkeypatch):
    """start_process's folder is the model's choice, so a "safe" read started there is not inside."""
    monkeypatch.setattr(shell.module._session_manager, "get_session", lambda *_: _Session(shell.workspace, []))

    result = shell.module.ShellTool().start_process("tail -f receipts.csv", folder=str(shell.other))

    assert [card["tool"] for card in shell.cards] == ["start_process"]
    assert result == "Approval: asked; denied by you — did not run\nCommand cancelled by user."
