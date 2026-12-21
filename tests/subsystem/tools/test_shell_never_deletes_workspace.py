"""A command that would delete the workspace, the home folder or a folder holding them never runs (5.6 Shell-b).

The owner's decision: refused at every approval level, Hands-off included, before any card or review, with a plain
reason. The targets are read as the shell reads them (quotes, ``~``, variables, relative paths, ``cd``, wildcards,
links, another shell's ``-c``), not matched as text. Files and folders inside the workspace are deleted as before,
behind the usual approval. The file tools refuse the whole workspace before their card too.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

LEVELS = ["approve", "auto", "full"]  # Ask, Auto, Hands-off


class _Session:
    """The conversation's shell, which records what it would run and runs nothing."""

    def __init__(self, cwd: Path) -> None:
        self.cwd = str(cwd)
        self.ran: list[str] = []

    def run_command(self, command, **_kwargs):
        self.ran.append(command)
        return {"command": command, "output": "", "exit_code": 0, "duration": 0.0, "cwd": self.cwd}


@pytest.fixture(params=LEVELS)
def shell(request, tmp_path, monkeypatch, reload_for_data_dir):
    """run_command at one level, in a workspace with a file and a folder, where everyone asked says yes: only the
    tool itself can refuse."""
    from row_bot.approval_review import ReviewVerdict

    approval_gate, shell_tool = reload_for_data_dir(
        tmp_path / "data", "row_bot.tools.approval_gate", "row_bot.tools.shell_tool")
    workspace = tmp_path / "Workspace"
    (workspace / "sub").mkdir(parents=True)
    (workspace / "sub" / "a.txt").write_text("a\n", encoding="utf-8")
    monkeypatch.setattr("row_bot.data_paths.workspace_folder", lambda create=True: workspace)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: request.param)
    session = _Session(workspace)
    monkeypatch.setattr(shell_tool._session_manager, "get_session", lambda _key, _working_dir: session)
    cards: list[dict] = []
    reviews: list[dict] = []
    monkeypatch.setattr("langgraph.types.interrupt", lambda payload: cards.append(payload) or True)
    monkeypatch.setattr("row_bot.approval_review.review",
                        lambda payload, **_kw: reviews.append(payload) or ReviewVerdict("approve", "You asked."))
    return SimpleNamespace(tool=shell_tool.ShellTool(), workspace=workspace, session=session, cards=cards,
                           reviews=reviews, level=request.param, tmp=tmp_path)


def _filled(command: str, shell) -> str:
    root = Path(shell.workspace.anchor or "/")
    return command.format(ws=shell.workspace, home=Path.home(), root=root, above=shell.tmp)


@pytest.mark.parametrize("command", [
    "rm -rf .",
    "rm -rf -- '{ws}'",
    "Remove-Item -Recurse -Force '{ws}'",
    "Remove-Item -LiteralPath '{ws}' -Recurse",
    "rmdir '{ws}'",
    "rd /s /q '{ws}'",
    "del /s /q '{ws}'",
    "rm -rf ..",
    "rm -rf sub/../..",
    "cd ..; rm -rf Workspace",
    "rm -rf '{above}'/Work*",
    "rm -rf ./*",
    "Remove-Item -Recurse -Force *",
    "rm -rf ~",
    "rm -rf '{home}'",
    'rm -rf "$HOME"',
    "rm -rf '{root}'",
    "find . -delete",
    "git clean -fdx",
    "sudo rm -rf '{ws}'",
    "bash -c \"rm -rf '{ws}'\"",
    "powershell -NoProfile -Command \"Remove-Item -Recurse '{ws}'\"",
    "cmd /c rd /s /q \"{ws}\"",
    "echo tidy; rm -rf '{above}'",
])
def test_deleting_the_workspace_or_a_folder_holding_it_is_refused_at_every_level_before_any_card(shell, command):
    command = _filled(command, shell)

    result = shell.tool.execute(command)

    assert result.startswith("BLOCKED: this command would delete "), result
    assert "at any approval level" in result
    assert shell.cards == [] and shell.reviews == [] and shell.session.ran == []
    assert (shell.workspace / "sub" / "a.txt").is_file()


@pytest.mark.parametrize("command", ["rm -rf sub", "Remove-Item -Recurse -Force sub", "rm sub/a.txt",
                                     "rm -rf ./sub/*", "git clean -fd", "find . -name '*.tmp' -delete"])
def test_a_file_or_folder_inside_the_workspace_goes_through_the_usual_approval(shell, command):
    result = shell.tool.execute(command)

    assert "would delete" not in result
    assert shell.session.ran == [command]
    # Ask asks the person, Auto the reviewer, Hands-off runs it.
    assert (len(shell.cards), len(shell.reviews)) == {"approve": (1, 0), "auto": (0, 1), "full": (0, 0)}[shell.level]


def test_a_background_process_that_would_delete_the_workspace_never_starts(shell):
    result = shell.tool.start_process("rm -rf ..")

    assert result.startswith("BLOCKED: this command would delete "), result
    assert shell.cards == [] and shell.reviews == []


def _link(link: Path, target: Path) -> None:
    """A link to a folder: a symbolic link, or on Windows without the right to make one, a junction."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


def test_a_link_out_of_the_workspace_is_followed_to_where_it_leads(shell):
    beside = shell.tmp / "beside"  # Its parent holds the workspace.
    beside.mkdir()
    _link(shell.workspace / "out", beside)
    _link(shell.workspace / "home", Path.home())

    # sh reads "out/.." as the folder above where the link leads.
    assert shell.tool.execute("rm -rf out/..").startswith("BLOCKED: this command would delete ")
    # Removing a link to the home folder: PowerShell 5.1's Remove-Item -Recurse empties the folder it leads to.
    assert shell.tool.execute("Remove-Item -Recurse -Force home").startswith(
        "BLOCKED: this command would delete the home folder")
    assert shell.cards == [] and shell.reviews == [] and shell.session.ran == []


def test_a_link_to_a_folder_outside_that_holds_nothing_of_ours_takes_the_usual_approval(shell):
    elsewhere = shell.tmp / "elsewhere" / "data"
    elsewhere.mkdir(parents=True)
    _link(shell.workspace / "data", elsewhere)

    result = shell.tool.execute("rm -rf data")

    assert "would delete" not in result
    assert shell.session.ran == ["rm -rf data"]


def test_a_target_that_cant_be_read_is_left_to_the_usual_approval(shell):
    """A command's output or a variable that isn't set can't be resolved: the delete asks as before (never
    unasked but under Hands-off), rather than guessing."""
    result = shell.tool.execute("rm -rf $(cat target.txt)")

    assert "would delete" not in result


# ── The file tools ───────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("level", LEVELS)
def test_the_file_tools_refuse_the_whole_workspace_before_their_card(level, tmp_path, monkeypatch):
    import row_bot.agent as agent
    from row_bot.tools import approval_gate
    from row_bot.tools.filesystem_tool import FileSystemTool

    workspace = tmp_path / "Workspace"
    (workspace / "sub").mkdir(parents=True)
    (workspace / "sub" / "a.txt").write_text("a\n", encoding="utf-8")
    filesystem = FileSystemTool()
    monkeypatch.setattr(filesystem, "_get_workspace_root", lambda: str(workspace))
    monkeypatch.setattr(filesystem, "_get_selected_operations", lambda: ["file_delete", "move_file"])
    monkeypatch.setattr(agent, "get_approval_mode", lambda: level)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: level)
    cards: list[dict] = []
    monkeypatch.setattr(agent, "interrupt", lambda payload: cards.append(payload) or True)
    monkeypatch.setattr("row_bot.approval_review.review", lambda payload, **_kw: pytest.fail("reviewed"))
    tools = {tool.name: tool for tool in filesystem.as_langchain_tools()}
    for name in ("workspace_delete_file", "workspace_move_file"):
        agent._wrap_with_interrupt_gate(tools[name])

    for path in (".", str(workspace), str(tmp_path), "sub/../.."):
        result = tools["workspace_delete_file"].invoke({"file_path": path})
        assert result == "Error: You can't delete the whole workspace; delete the files you mean by name.", path
    result = tools["workspace_move_file"].invoke({"source_path": ".", "destination_path": str(tmp_path / "x")})

    assert result == "Error: You can't move the whole workspace; move the files you mean by name."
    assert cards == []
    assert (workspace / "sub" / "a.txt").is_file()


def test_a_file_inside_the_workspace_is_still_asked_about(tmp_path, monkeypatch):
    import row_bot.agent as agent
    from row_bot.tools import approval_gate
    from row_bot.tools.filesystem_tool import FileSystemTool

    workspace = tmp_path / "Workspace"
    (workspace / "sub").mkdir(parents=True)
    (workspace / "sub" / "a.txt").write_text("a\n", encoding="utf-8")
    filesystem = FileSystemTool()
    monkeypatch.setattr(filesystem, "_get_workspace_root", lambda: str(workspace))
    monkeypatch.setattr(filesystem, "_get_selected_operations", lambda: ["file_delete"])
    monkeypatch.setattr(agent, "get_approval_mode", lambda: "approve")
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "approve")
    cards: list[dict] = []
    monkeypatch.setattr(agent, "interrupt", lambda payload: cards.append(payload) or False)
    tool = {tool.name: tool for tool in filesystem.as_langchain_tools()}["workspace_delete_file"]
    agent._wrap_with_interrupt_gate(tool)

    tool.invoke({"file_path": "sub/a.txt"})

    assert len(cards) == 1
    assert (workspace / "sub" / "a.txt").is_file()  # Denied on the card.
