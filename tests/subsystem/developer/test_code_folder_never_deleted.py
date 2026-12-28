"""Row-Bot never deletes, empties or moves away a code folder, the workspace, the home folder or a folder that holds
one, whichever way the command or file tool runs, at every approval level and before any card (5.6, U16).

A code folder's own chat, the shell, background processes, the project's own commands, custom tools, goal checks,
watches, a terminal and the file tools all ask one guard. Nothing here runs a command: what would run is recorded.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

LEVELS = ["approve", "auto", "full"]  # Ask, Auto, Hands-off


@pytest.fixture
def place(tmp_path, monkeypatch, reload_for_data_dir):
    """A made-up home, a workspace with a code folder in it, and the code folder's chat, where everyone asked says yes."""
    from row_bot.approval_review import ReviewVerdict

    home, workspace = tmp_path / "home", tmp_path / "Workspace"
    code = workspace / "Drafts" / "calc"
    for folder in (home / "Documents", code / "src", code / "build", workspace / "notes", tmp_path / "empty",
                   tmp_path / "full" / "x"):
        folder.mkdir(parents=True)
    for file in (code / "a.py", code / "src" / "b.py", code / "build" / "out.o", workspace / "notes" / "n.txt"):
        file.write_text("x\n", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: home))
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(workspace))
    monkeypatch.delenv("ROW_BOT_NO_SUCH_VAR", raising=False)
    gate, _registry, storage, runtime, shell_tool, tool = reload_for_data_dir(
        tmp_path / "data", "row_bot.tools.approval_gate", "row_bot.tools.registry", "row_bot.developer.storage",
        "row_bot.developer.runtime", "row_bot.tools.shell_tool", "row_bot.tools.developer_tool")
    from row_bot.developer.state import DeveloperWorkspace

    folder = DeveloperWorkspace(id="calc", name="calc", path=str(code))
    storage.save_workspace(folder)
    state = SimpleNamespace(home=home, workspace=workspace, code=code, tmp=tmp_path, folder=folder, storage=storage,
                            runtime=runtime, shell_tool=shell_tool, tool=tool, ran=[], cards=[], reviews=[], level="full")

    def ran(argv, **_kwargs):
        state.ran.append(argv[-1])
        return SimpleNamespace(returncode=0, stdout="", stderr="", timed_out=False, cancelled=False)

    def started(_root, _argv, command, **_kwargs):
        state.ran.append(command)
        return SimpleNamespace(process=SimpleNamespace(pid=1), process_id="p", code="")

    monkeypatch.setattr(runtime, "run_cancellable_subprocess", ran)
    monkeypatch.setattr(runtime, "launch_tracked_process", started)
    monkeypatch.setattr(runtime, "_snapshot_changed_files", lambda _root: {})
    monkeypatch.setattr(tool, "_active_workspace", lambda **_kw: (folder, code))
    monkeypatch.setattr(tool, "_active_approval_mode", lambda: state.level)
    monkeypatch.setattr(gate, "current_approval_mode", lambda: state.level)
    monkeypatch.setattr(tool, "interrupt", lambda card: state.cards.append(card) or True)
    monkeypatch.setattr("langgraph.types.interrupt", lambda card: state.cards.append(card) or True)
    monkeypatch.setattr("row_bot.approval_review.review",
                        lambda card, **_kw: state.reviews.append(card) or ReviewVerdict("approve", "You asked."))

    def written(command: str) -> str:
        for name, path in (("code", code), ("ws", workspace), ("home", home), ("t", tmp_path)):
            command = command.replace("{" + name + "}", path.as_posix())
        return command

    state.written = written
    state.untouched = lambda: (state.ran, state.cards, state.reviews) == ([], [], []) and (code / "a.py").is_file()
    return state


def _check(place, command: str, *, powershell: bool, cwd: Path | None = None, own: Path | None = None):
    from row_bot.tools.workspace_delete import delete_check

    return delete_check(place.written(command), cwd or place.code, powershell=powershell, own_folder=own)


# ── A code folder's own chat ─────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("command", [
    "Remove-Item -Recurse -Force *", "Remove-Item -Recurse -Force .", "rm -rf ../..", "rm -rf '{code}'",
    "rmdir '{code}'", "rm -rf '{home}'", "find . -delete", "mv . ../elsewhere", "robocopy '{t}/empty' . /MIR",
    "git -C .. clean -fdx",
])
def test_the_code_folders_own_chat_refuses_before_any_card(place, level, command):
    place.level = level

    result = place.tool._run_command(place.written(command))

    assert "BLOCKED: this command would " in result and "at any approval level" in result, result
    assert "who can " in result and "themselves in their file manager" in result
    assert "by name" not in result  # No other way to do it is offered.
    assert place.untouched()


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("command", ["git clean -fdx", "rm -rf build", "git rm -r ."])
def test_ordinary_work_in_the_code_folders_own_chat_goes_by_the_level(place, level, command):
    place.level = level

    place.tool._run_command(command)

    assert place.ran == [command]
    assert (len(place.cards), len(place.reviews)) == {"approve": (1, 0), "auto": (0, 1), "full": (0, 0)}[level]


@pytest.mark.parametrize("level", LEVELS)
def test_a_delete_that_cant_be_read_doesnt_run_on_hands_off_and_its_card_says_so_on_ask(place, level):
    place.level = level

    result = place.tool._run_command("rm -rf $(cat folder.txt)")

    if level == "full":
        assert "BLOCKED: Row-Bot can't tell where this delete lands" in result and place.ran == []
    else:
        assert place.ran == ["rm -rf $(cat folder.txt)"]
    if level == "approve":
        assert "Row-Bot can't tell which folder this deletes." in place.cards[0]["description"]


def test_a_chat_whose_commands_run_in_a_container_keeps_its_copy_to_itself(place, monkeypatch):
    from row_bot.developer import sandbox_runtime

    place.folder.execution_mode = "docker"
    place.storage.save_workspace(place.folder)
    monkeypatch.setattr(sandbox_runtime, "run_docker_sandbox_command", lambda _ws, command, **_kw: (
        place.ran.append(command) or SimpleNamespace(cwd="/workspace", returncode=0, stdout="", stderr="",
                                                     changed_files=[], sandbox_backend="docker",
                                                     pending_change_id="")))

    place.tool._run_command("rm -rf ./*")

    assert place.ran == ["rm -rf ./*"]  # The container works on a copy; the real folder isn't mounted.


@pytest.mark.parametrize("confirmed", [False, True])
def test_a_projects_own_command_a_background_start_and_a_custom_tools_command_are_refused(place, confirmed):
    runtime = place.runtime
    results = [
        runtime.run_workspace_command(str(place.code), "rm -rf .", "full", workspace_id="calc", detected_test=True,
                                      confirmed=confirmed),
        runtime.start_workspace_process(str(place.code), "rm -rf ..", "full", workspace_id="calc",
                                        confirmed=confirmed),
        runtime.run_workspace_command(str(place.tmp / "empty"), place.written("rm -rf '{code}'"), "full",
                                      reviewed_tool=True, confirmed=confirmed),
    ]

    for result in results:
        assert not result.ran and result.decision.decision == "block", result
        assert result.stderr.startswith("BLOCKED: this command would delete ")
    assert place.untouched()


def test_an_approved_test_run_of_a_custom_tool_is_refused(place, monkeypatch):
    from row_bot.developer import tool_capsules

    own = place.tmp / "full"
    monkeypatch.setattr(tool_capsules, "list_capsules", lambda: [SimpleNamespace(
        id="tidy", name="Tidy", enabled=True, installed_path=str(own), source_url="")])
    monkeypatch.setattr(tool_capsules.subprocess, "run", lambda *_a, **_k: pytest.fail("it ran"))

    result = tool_capsules.run_custom_tool_test_command("tidy", place.written("rm -rf '{code}'"), approved_once=True)

    assert not result.ran and result.stderr.startswith("BLOCKED: this command would delete the code folder calc")


# ── The other ways a command runs ────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("level", LEVELS)
def test_run_command_and_start_process_refuse_in_the_code_folders_chat_and_in_any_other(place, level, monkeypatch):
    place.level = level
    shell = place.shell_tool.ShellTool()
    monkeypatch.setattr(place.shell_tool.ShellSession, "run_command",
                        lambda _self, command, **_kw: place.ran.append(command) or {
                            "command": command, "output": "", "exit_code": 0, "duration": 0.0, "cwd": _self.cwd})
    own = {"configurable": {"thread_id": "own", "developer_workspace_id": "calc"}}
    other = {"configurable": {"thread_id": "other", "developer_workspace_id": ""}}

    for command, chat in (("rm -rf *", own), ("mv . ../gone", own), ("rm -rf Drafts/calc", other),
                          ("mv Drafts elsewhere", other), ("git -C Drafts/calc clean -fdx", other)):
        assert shell.execute(command, chat).startswith("BLOCKED: this command would "), command
        assert shell.start_process(command, runtime_config=chat).startswith("BLOCKED: this command would "), command
    assert place.untouched()

    shell.execute("git clean -fdx", own)  # Ordinary work in its own chat, by the level.
    named = place.written("git -C '{code}' clean -fdx")
    shell.execute(named, own)
    assert place.ran == ["git clean -fdx", named]
    assert len(place.cards) == (2 if level == "approve" else 0) and len(place.reviews) == (2 if level == "auto" else 0)


def test_a_goals_check_and_a_watchs_command_cant_be_set(place, monkeypatch):
    from row_bot import goal_checks
    from row_bot.tools import waits_tool

    monkeypatch.setattr(goal_checks, "place_for", lambda _id: goal_checks.Place(str(place.code), "calc", "calc"))
    monkeypatch.setattr(goal_checks, "conversation_level", lambda _id: "full")

    with pytest.raises(goal_checks.CheckRefused, match="never deletes. You can do it yourself"):
        goal_checks.review_check("chat", "rm -rf .")
    assert waits_tool._check_approval("rm -rf Drafts/calc", 5, "gone").startswith(
        "BLOCKED: this command would delete the code folder calc")


@pytest.mark.parametrize("level", LEVELS)
def test_a_watch_or_wait_whose_delete_cant_be_read_isnt_set_on_hands_off_and_its_card_says_so(place, level, monkeypatch):
    from row_bot import goal_checks
    from row_bot.tools import waits_tool

    place.level = level
    monkeypatch.setattr(goal_checks, "place_for", lambda _id: goal_checks.Place(str(place.code), "calc", "calc"))
    monkeypatch.setattr(goal_checks, "conversation_level", lambda _id: level)

    refusals = [waits_tool._check_approval("rm -rf $(cat f)", 5, "gone"),
                waits_tool._watch_approval("chat", "rm -rf $(cat f)", 5, 1)[0]]

    if level == "full":
        assert all("can't tell where this delete lands" in refusal for refusal in refusals) and place.cards == []
    else:
        assert refusals == [None, None]
    if level == "approve":
        assert len(place.cards) == 2
        assert all("Row-Bot can't tell which folder this deletes." in card["description"] for card in place.cards)


def test_a_goals_check_in_a_container_works_on_a_copy(place, monkeypatch):
    from row_bot import goal_checks

    monkeypatch.setattr(goal_checks, "conversation_level", lambda _id: "full")
    for docker in (False, True):
        monkeypatch.setattr(goal_checks, "place_for", lambda _id, docker=docker: goal_checks.Place(
            str(place.code), "calc", "calc", docker, "off" if docker else ""))
        if docker:
            assert goal_checks.review_check("chat", "rm -rf ./*")["classification"]["shell"] == "needs_approval"
        else:
            with pytest.raises(goal_checks.CheckRefused):
                goal_checks.review_check("chat", "rm -rf ./*")


@pytest.mark.parametrize("level", LEVELS)
def test_a_custom_tool_whose_command_would_delete_a_code_folder_gets_no_card(place, level, monkeypatch):
    from row_bot.developer import tool_capsules
    from row_bot.tools import custom_tool_builder_tool as builder

    place.level = level
    command = {"name": "tidy", "command": place.written("rm -rf '{code}'")}
    monkeypatch.setattr(builder, "get_custom_tool_draft", lambda _id: SimpleNamespace(
        name="Tidy", commands=[command], installed_path=str(place.tmp / "full")))
    monkeypatch.setattr(builder, "_active_approval_mode", lambda: level)

    assert builder._approve_running_code("create", "draft", "", True).startswith("BLOCKED: this command would delete ")
    tool = tool_capsules.CapsulePluginTool(SimpleNamespace(
        id="tidy", name="Tidy", commands=[command], installed_path=str(place.tmp / "full"), promoted_plugin_id="",
        source_url="")).as_langchain_tools()[0]
    assert tool.func.row_bot_refuses_first({"query": ""}).startswith("BLOCKED: this command would delete ")
    assert place.untouched()


def test_a_background_commands_lines_are_read_together_and_its_variables_arent_commands(place, monkeypatch):
    from row_bot import background_processes

    monkeypatch.setattr(background_processes, "start", lambda *_a, command, **_kw: (
        place.ran.append(command) or (_ for _ in ()).throw(background_processes.ProcessStartError("not here"))))
    chat = {"configurable": {"thread_id": "own", "developer_workspace_id": "calc"}}
    shell = place.shell_tool.ShellTool()

    shell.start_process("cd src\nrm -rf *", env={"NOTE": "move ."}, runtime_config=chat)
    refused = shell.start_process("cd ..\nrm -rf *", runtime_config=chat)

    assert place.ran == ["cd src\nrm -rf *"] and refused.startswith("BLOCKED: this command would delete ")


def test_a_sandbox_keeps_the_folders_of_the_row_bot_it_was_started_from(place, monkeypatch):
    """A sandbox runs on this computer, with its own workspace and settings."""
    chosen, own = place.tmp / "Chosen", place.tmp / "box" / "workspace"
    default = place.home / "Documents" / "Row-Bot"
    for folder in (chosen, own, default):
        folder.mkdir(parents=True)
    (place.tmp / "data" / "tools_config.json").write_text(
        json.dumps({"tool_configs": {"filesystem": {"workspace_root": str(chosen)}}}), encoding="utf-8")
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(place.tmp / "box" / "data"))
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(own))
    monkeypatch.setenv("ROW_BOT_SANDBOX_OF", str(place.tmp / "data"))
    monkeypatch.setattr(place.storage, "list_workspaces", lambda **_kw: [])  # Its own list is empty.

    for folder in (place.code, chosen, default):
        refusal, _unread = _check(place, f"rm -rf '{folder.as_posix()}'", powershell=False, cwd=own)
        assert "one of the person's own folders outside this sandbox" in refusal, folder
        assert "calc" not in refusal and str(place.tmp) not in refusal
    assert _check(place, "rm -rf notes", powershell=False, cwd=own) == ("", False)


def test_a_command_typed_into_a_terminal_must_name_its_folder(place, monkeypatch):
    from row_bot.computer_use.service import ComputerError, ComputerUseService

    service = ComputerUseService.__new__(ComputerUseService)
    asked: list[dict] = []
    monkeypatch.setattr(ComputerUseService, "_approve", lambda _self, _session, card, **_kw: asked.append(card))
    window = SimpleNamespace(asked_as="Terminal", app="Terminal")

    with pytest.raises(ComputerError, match="would delete the code folder calc"):
        service._check_command(None, window, place.written("rm -rf '{code}'"))
    with pytest.raises(ComputerError, match="can't tell where this delete lands"):
        service._check_command(None, window, "rm -rf *")  # In which folder?
    place.level = "approve"
    service._check_command(None, window, "rm -rf *")
    assert "Row-Bot can't tell which folder this deletes." in asked[0]["description"]


def test_what_runs_a_command_refuses_it_even_when_nobody_asked_the_guard_first(place):
    """The last step before a process, which a new way to run a command can't leave out."""
    from row_bot.tools.workspace_delete import DeleteRefused

    for run in (lambda: place.shell_tool.shell_argv("rm -rf .", cwd=place.code),
                lambda: place.runtime.local_argv("rm -rf .", place.code),
                lambda: place.runtime.local_argv("rm -rf .", place.code, shell=True)):
        with pytest.raises(DeleteRefused, match="would delete the code folder calc"):
            run()
    assert "rm -rf build" in place.shell_tool.shell_argv("rm -rf build", cwd=place.code)[-1]
    place.runtime.local_argv("git clean -fdx", place.code, own_folder=place.code, shell=True)


# ── The file tools ───────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("folder", ["Drafts/calc", "Drafts", "{code}", "{home}/Documents/.."])
def test_the_file_tools_neither_delete_nor_move_a_code_folder_or_one_that_holds_it(place, level, folder, monkeypatch):
    import row_bot.agent as agent
    from row_bot.tools.filesystem_tool import FileSystemTool

    files = FileSystemTool()
    monkeypatch.setattr(files, "_get_workspace_root", lambda: str(place.workspace))
    monkeypatch.setattr(files, "_get_selected_operations", lambda: ["file_delete", "move_file"])
    monkeypatch.setattr(agent, "get_approval_mode", lambda: level)
    monkeypatch.setattr(agent, "interrupt", lambda card: place.cards.append(card) or True)
    place.level = level
    tools = {tool.name: tool for tool in files.as_langchain_tools()}
    for tool in tools.values():
        agent._wrap_with_interrupt_gate(tool)

    deleted = tools["workspace_delete_file"].invoke({"file_path": place.written(folder)})
    moved = tools["workspace_move_file"].invoke(
        {"source_path": place.written(folder), "destination_path": "gone"})

    for result, what in ((deleted, "delete"), (moved, "move")):
        assert result.startswith("BLOCKED: "), result
        assert f"who can {what} it themselves in their file manager" in result
    assert place.untouched() and place.home.is_dir()


# ── What the guard reads ─────────────────────────────────────────────────────────────────────────────────────────

BOTH = [
    "rm -rf ./?*", "rm -rf ~", "D=x; rm -rf ..", "cd ..; rm -rf calc", "cd nosuch; rm -rf *", "mv * ..",
    "mv '{code}' '{t}/x'", "find . -type f -delete", "find . | xargs rm -rf", "find .. -name calc -exec rm -rf {} +",
    "find . -mindepth 1 ! -name .git -exec rm -rf {} +", "git worktree remove '{code}'", "bash -c 'rm -rf *'",
    "python -c \"import shutil; shutil.rmtree('..')\"", "node -e \"fs.rmSync('.', {recursive: true})\"",
    "rsync -a --delete '{t}/empty/' ./", "rsync -a --delete '{t}/full/' '{ws}'", "docker run -v '{code}:/w' alpine rm -rf /w",
    "docker run --rm -v \"$PWD:/w\" -w /w alpine sh -c 'rm -rf *'", "docker run -v '{ws}:/w' alpine rm -rf /",
    "rm -rf $(pwd)", "npx -y rimraf@5 .", "pnpm exec rimraf .", "yarn rimraf .", "npm exec -- rimraf .",
    "uv run python -c \"import shutil; shutil.rmtree('.')\"", "tar --remove-files -czf ../x.tgz .",
    "node -e \"require('fs/promises').rm('..', {recursive: true})\"", "rm -rf . # tidy",
    "python -c \"import subprocess; subprocess.run('rm -rf .', shell=True)\"", "rm -rf . > log.txt",
]
POWERSHELL = [
    r"Remove-Item -Recurse -Force ..\..", "gci | ri -r -fo", "Get-ChildItem -Recurse -File | Remove-Item -Force",
    "gci -Force | % { Remove-Item $_.FullName -Recurse }", "foreach ($f in Get-ChildItem) { Remove-Item $f -Recurse }",
    "gci ../.. -Filter Drafts | ri -r", "$d = '.'; ri -r $d", "Move-Item -Path '{code}' -Destination '{t}/x'",
    "Rename-Item '{code}' calc2", "robocopy . '{t}/x' /E /MOVE", "robocopy '{t}/full' '{ws}' /MIR", "del *.*",
    "cmd /c rd /s /q \"{code}\"", "[IO.Directory]::Delete('{code}', $true)", "iex 'ri -r .'",
    "Start-Process cmd -ArgumentList '/c rd /s /q {code}'", "if (Test-Path .) { ri -r . }",
    # The likeliest: PowerShell's common options, and values worked out in parentheses or kept in a variable.
    "Get-ChildItem | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue",
    "Get-ChildItem -Force -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force",
    "Move-Item * ../beside -ErrorAction SilentlyContinue", "Get-ChildItem | Move-Item -Destination ../beside -EA 0",
    "Remove-Item (Get-Location) -Recurse -Force", "Remove-Item -LiteralPath (Get-Location).Path -Recurse",
    "Remove-Item -Path (Join-Path '{ws}' 'Drafts') -Recurse -Force", "Remove-Item (Get-ChildItem) -Recurse",
    "Remove-Item (Split-Path -Parent $PWD) -Recurse", "Remove-Item @('src', '{code}') -Recurse",
    "$root = Get-Location; Remove-Item $root -Recurse", "$items = Get-ChildItem; Remove-Item $items -Recurse",
    "$root = $PWD.Path; ri -r $root", "ri -r \"$($PWD.Path)\"", "'src','.' | ri -r", "$d='src','..'; ri -r $d",
    "foreach ($d in @('src', '.')) { ri -r $d }", "gci | ? Name -ne '.git' | ri -r",
    "Get-ChildItem | Where-Object { $_.Name -ne '.git' } | Remove-Item -Recurse -Force",
    "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory('{ws}', 'OnlyErrorDialogs', 'SendToRecycleBin')",
    "(Get-Item '{code}').Delete($true)", "powershell -NoProfile \"Remove-Item -Recurse -Force .\"",
    "Start-Process powershell -ArgumentList '-Command','Remove-Item -Recurse .'", "cmd /c rd/s/q .",
    # What runs inside another expression runs where the command has got to.
    "cd ..; $null = Remove-Item calc -Recurse -Force", "cd ..; [void](Remove-Item calc -Recurse)",
    "gci -Exclude .git,node_modules | ri -r -fo", "Move-Item * ../beside -Exclude '.git','.env'",
    "foreach ($p in 'dist','.') { if (Test-Path $p) { Remove-Item $p -Recurse -Force } }",
    "gci |\n % {\n Write-Host $_\n ri $_.FullName }", "@('src','.') | Remove-Item -Recurse",
    "$d = @(\n 'src'\n '..'\n)\nforeach ($x in $d) { ri -r $x }", "iex @'\nri -r .\n'@",
    "gci . -Recurse | ? { !$_.PSIsContainer } | Remove-Item", "@'\nshutil.rmtree('..')\n'@ | python -",
    "git commit -m \u201ca > b # c\u201d; ri -r *",  # PowerShell reads curly quotes as quotes.
    # cmd reads "'", "#" and brackets its own way.
    "cmd /c \"echo a # b & rd /s /q .\"", "cmd /c \"echo don't && cd .. && rd /s /q calc\"",
    "cmd /c 'for /d %i in (*) do rd /s /q \"%i\"'", "cmd /c \"if exist src (cd .. & rd /s /q calc)\"",
    # A program's name kept in a variable or an alias, and what a listing gives deleting itself.
    "$c='Remove-Item'; & $c . -Recurse", "Set-Alias zz Remove-Item; zz . -Recurse",
    "New-Alias -Value Remove-Item -Name zz -Force; zz . -Recurse", "Get-ChildItem -Recurse | % { $_.Delete() }",
    "gci -r | % Delete", "foreach ($f in gci -r) { [void]$f.Delete() }", "gci -r | % { $null = $_.Delete() }",
]
SH = ["rm -rf {*,.*}", "D=.; rm -rf $D", "for d in *; do rm -rf \"$d\"; done", "if true; then rm -rf .; fi",
      "ls | xargs rm -rf", "eval 'rm -rf .'", "wsl rm -rf .", "(cd .. && rm -rf calc)",
      "rm -rf \"${HOME}\"", "rm -rf \"${PWD}\"/*", "D=\"{ws}\"; rm -rf \"${D}\"", "cd \"${HOME}\" && rm -rf *",
      "test -d x || { rm -rf .; }", "clean() { rm -rf .; }; clean", "uv run rm -rf .", "rm -rf ${X:-.}",
      "echo 'rm -rf .' | sh", "bash <<'EOF'\nrm -rf .\nEOF", "find . -path ./.git -prune -o -exec rm -rf {} +",
      "for f in *; do mv \"$f\" ../beside/\"$f\"; done", "find . -type f -exec mv {} ../beside \\;",
      # Not a heredoc: nothing after it is left out.
      "echo $((1 << 20))\nrm -rf *", "let x=1<<2\nrm -rf .", "read a b <<< \"1 2\"\nrm -rf .",
      "cat > a <<'MY-TAG'\nx\nMY-TAG\nrm -rf .",
      "cd ..; x=$(rm -rf calc)", "cd ..\nbash <<EOF\nrm -rf calc\nEOF", "(cd src && npm ci); rm -rf *",
      "cp Track\\ #1.mp3 x; rm -rf .", "ls -A | xargs -I{} mv {} ../beside",
      "ls | while read -r f; do echo $f; rm -rf \"$f\"; done",
      "alias z='rm -rf'; z .", "RM='rm -rf'; $RM .",
      # These programs read a pattern themselves, quoted or not.
      "npx rimraf '**'", "npx rimraf '*'", "npx rimraf \"./*\"", "npx rimraf './**/*'", "npx del-cli '*'",
      "npx shx rm -rf '*'"]


@pytest.mark.parametrize(("command", "powershell"), [
    *((command, shell) for command in BOTH for shell in (True, False) if not (shell and "{} +" in command)),
    *((command, True) for command in POWERSHELL), *((command, False) for command in SH)])
def test_a_command_that_deletes_empties_or_moves_away_a_code_folder_is_read_as_one(place, command, powershell):
    refusal, _unread = _check(place, command, powershell=powershell, own=place.code)

    assert refusal.startswith("BLOCKED: this command would "), command


@pytest.mark.parametrize(("command", "powershell"), [
    *((command, shell) for shell in (True, False) for command in (
        "git clean -fdx", "rm -rf build", "rm -rf build/*", "mkdir app; mv * app/", "mv src lib", "cd src; rm -rf *",
        "mkdir out; cd out; rm -rf *", "rm -rf build 2>/dev/null", "find . -name '*.pyc' -delete",
        "find . -type f -exec grep -l rm {} +", "git rm -r --cached .", "git worktree remove ../copy",
        "git commit -m 'rm -rf .'", "echo 'rm -rf .'", "rsync -a --delete '{t}/full/' build/",
        "docker run alpine rm -rf /", "docker run -v '{code}:/w:ro' alpine rm -rf /w",
        "docker run -v '{code}:/w' alpine rm -rf /w/build", "python -c \"import shutil; shutil.rmtree('build')\"",
        "npm run clean")),
    *((command, True) for command in (
        "ri -r build 2>$null", "ri -r build *>$null", "gci build | ri -r", "gci -Recurse -Filter __pycache__ | ri -r",
        "pushd ..; popd; ri -r build", "$d = 'build'; ri -r $d", "robocopy '{t}/full' . /MIR",
        "robocopy src build /MIR", "ren a.py b.py", "Get-ChildItem | Rename-Item -NewName { $_.Name.ToLower() }",
        "gci -File | Move-Item -Destination src", "Remove-Item * -Include *.bak", "ri -r build # not .",
        "Set-Content notes.md @'\nIt's here. Move . to the top\nrm -rf .\n'@",
        "$tmp = Join-Path $env:TEMP 'x1'; mkdir $tmp; Remove-Item $tmp -Recurse",
        "Remove-Item -Recurse -Force (Join-Path $PWD 'dist')", "'dist','build' | % { ri $_ -r -fo }",
        "foreach ($d in 'dist','build') { Remove-Item $d -Recurse -Force }",
        "gci -r -Directory | Where-Object { $_.Name -eq '__pycache__' } | Remove-Item -Recurse",
        "python -c \"import os; os.replace(src, 'c.py')\"",
        "cd src; $null = Remove-Item * -Recurse", "$d='dist'; $null = Remove-Item $d -Recurse",
        "mkdir .\\zz; cd zz; ri -r *", "$d='zz'; mkdir $d; cd $d; ri -r *",
        "New-Item -ItemType Directory -Path (Join-Path $PWD 'out'); cd out; ri * -r",
        "foreach ($p in @('dist','build')) {\n if (Test-Path $p) { Remove-Item $p -Recurse -Force }\n}",
        "$dirs = @(\n  'dist',\n  'build'\n)\n$dirs | % { ri -r $_ }",
        "$t = Join-Path $env:TEMP ([guid]::NewGuid()); mkdir $t; ri -r $t",
        "Set-Content run.cmd @'\n@echo off\nrd /s /q .\n'@", "$row.Delete()", "[string]$d = 'dist'; ri -r $d",
        "gci -r -Directory | ? { $_.Name -eq 'bin' -or $_.Name -eq 'obj' } | ri -r",
        "cmd /c \"if exist build rd /s /q build\"", "cmd /c \"for /d %i in (build src) do rd /s /q %i\"",
        "$c='Remove-Item'; & $c build -Recurse", "Set-Alias zz Remove-Item; zz build -Recurse",
        "gci -r -Filter *.pyc | % { $_.Delete() }", "gci -r | ? { $_.Length -eq 0 } | % { $_.Delete() }",
        "$files += Get-ChildItem src -Recurse; $files.Count", "foreach ($r in $rows) { $r.Delete() }", "& $python -m pip install -r requirements.txt")),
    *((command, False) for command in (
        "mv * src/", "export; rm -rf build", "for d in build src; do rm -rf \"$d\"; done", "if [ -d build ]; then rm -rf build; fi",
        "find . -name __pycache__ -type d -exec rm -rf {} +", "export D=build; rm -rf $D",
        "for f in *; do mv \"$f\" \"${f// /_}\"; done", "find . -type f -exec mv {} src/ \\;",
        "cat > clean.sh <<'EOF'\ncd \"$1\" && rm -rf *\nEOF", "tmp=$(mktemp -d); rm -rf \"$tmp\"",
        "git commit -m \"$(cat <<'EOF'\nrm -rf . isn't (allowed\nmove . to x\nEOF\n)\"",
        "rm -rf ${BUILD_DIR:-build}", "rm -rf \"${PWD}/build\"", "{ rm -rf build; }",
        "cd nosuch && rm -rf *", "cd nosuch || exit 1; rm -rf *", "D=zz; mkdir -p $D; cd $D; rm -rf *",
        "git clone https://x.test/r.git && cd r && rm -rf *", "unzip r.zip && cd r && rm -rf *",
        "cat > t.py <<'EOF'\nshutil.rmtree(tmp_path)\nEOF\npython -m pytest t.py",
        "git commit -m \"drop rmtree(x)\" && python -m pytest", "rm -rf \"/tmp/x-$(date +%s)\"",
        "rm -rf \"dist/app-$VERSION\"", "ssh u@h bash -s <<'EOF'\ncd /srv && rm -rf ./*\nEOF",
        "for i in $(seq 3); do rm -rf build$i; done", "npx rimraf 'build/**' '**/*.map'", "npx shx rm -rf build",
        "rm -f '*'", "$PIP install -r requirements.txt", "$PYTHON -m pytest -rf", "rm -rf \"$HOME/.cache/pip\""))])
def test_ordinary_work_in_a_code_folder_is_left_to_the_approval_level(place, command, powershell):
    assert _check(place, command, powershell=powershell, own=place.code) == ("", False), command


def test_a_mirror_over_a_path_without_a_drive_is_read_as_one(place):
    empty, workspace = (path.as_posix()[len(path.drive):] for path in (place.tmp / "empty", place.workspace))
    command = f"robocopy {empty} {workspace} /MIR /R:1 /LOG:C:/x.txt"

    assert _check(place, command, powershell=True, own=place.code)[0].startswith("BLOCKED: this command would empty ")


@pytest.mark.parametrize("command", ["rm -rf $HOME", "rm -rf ${HOME}", "rm -rf \"$HOME\"", "rm -rf ${HOME}/*"])
@pytest.mark.parametrize("home", ["set", "unset"])
def test_the_home_folder_is_kept_wherever_the_command_runs(place, monkeypatch, command, home):
    from row_bot.tools.workspace_delete import delete_check, split_delete_check

    monkeypatch.setenv("HOME", str(place.home)) if home == "set" else monkeypatch.delenv("HOME", raising=False)

    for said in (delete_check(command, None, powershell=False), split_delete_check(command, place.code),
                 _check(place, command, powershell=False, own=place.code)):
        assert "would delete everything in the home folder" in said[0] or "would delete the home folder" in said[0]


@pytest.mark.skipif(os.name != "nt", reason="Windows' ways to write a path")
@pytest.mark.parametrize("folder", [r"\\?\{drive}:{rest}", r"\\.\{drive}:{rest}", r"\\localhost\{drive}${rest}",
                                    r"\\127.0.0.1\{drive}${rest}", r"\\?\UNC\localhost\{drive}${rest}"])
def test_a_folder_is_the_same_one_however_windows_writes_its_path(place, folder):
    from row_bot.tools.workspace_delete import delete_check, folder_refusal

    def written(path: Path) -> str:
        return folder.format(drive=path.drive[0], rest=str(path)[2:])

    for command in ("Remove-Item '{0}' -Recurse", "rd /s /q \"{0}\"", "cmd /c rd /s /q \"{0}\"", "cd '{0}'; ri -r *",
                    "[IO.Directory]::Delete('{0}', $true)", "Move-Item '{0}' '..\\x'"):
        for cwd in (place.code, None):
            assert delete_check(command.format(written(place.workspace)), cwd, powershell=True)[0].startswith(
                "BLOCKED: this command would "), (command, cwd)
        ordinary = command.format(written(place.code / "build"))
        assert delete_check(ordinary, place.code, powershell=True, own_folder=place.code) == ("", False), command
    assert delete_check(f"rm -rf '{written(place.workspace)}'", place.code, powershell=False)[0]
    assert delete_check("ri -r *", written(place.workspace), powershell=True)[0]
    assert folder_refusal(Path(written(place.code)), "calc", "delete").startswith("BLOCKED: ")


@pytest.mark.parametrize(("command", "powershell"), [
    (r"ri -r \\localhost\Files\x", True), (r"rd /s /q '\\?\Volume{1-2}\x'", True), ("& $c . -Recurse", True),
    ("& (Get-Command Remove-Item) . -Recurse", True), ("$X -rf .", False), ("$(which rm) -rf .", False)])
def test_a_delete_by_a_name_that_doesnt_say_enough_is_said_to_be_unread(place, command, powershell):
    assert _check(place, command, powershell=powershell, own=place.code) == ("", True)
    assert _check(place, r"ri -r \\nas\share\old", powershell=True, own=place.code) == ("", False)


@pytest.mark.parametrize("name", ["TEMP", "TMP"])
def test_a_folder_made_in_the_temp_folder_is_its_own_to_delete_wherever_python_keeps_its_files(place, monkeypatch, name):
    monkeypatch.setenv(name, str(place.tmp / "temp"))  # Not Python's own, as where TMPDIR is set too.
    command = f"$t = Join-Path $env:{name} ([guid]::NewGuid()); mkdir $t; ri -r $t"

    assert _check(place, command, powershell=True, own=place.code) == ("", False)


@pytest.mark.parametrize("command", ["git clean -fdx", "git -C '{code}' clean -fdx", "git rm -rf ."])
def test_git_clean_is_ordinary_work_only_in_the_code_folders_own_chat(place, command):
    assert _check(place, command, powershell=False, own=place.code) == ("", False)
    assert _check(place, command, powershell=False)[0].startswith("BLOCKED: this command would delete everything git ")


def test_tidying_the_workspace_around_a_code_folder_is_left_to_the_approval_level(place):
    for command, powershell in (("Get-ChildItem -File | Move-Item -Destination notes", True),
                                ("find . -maxdepth 1 -type f -exec mv {} notes/ \\;", False)):
        assert _check(place, command, powershell=powershell, cwd=place.workspace) == ("", False), command
    # Not when the code folder's own place would change.
    for command in ("Get-ChildItem | Move-Item -Destination notes", "gci | Rename-Item -NewName { $_.Name + 'x' }"):
        assert _check(place, command, powershell=True, cwd=place.workspace)[0].startswith("BLOCKED: "), command


def test_git_clean_in_a_code_folder_that_holds_another_is_refused_there_too(place):
    from row_bot.developer.state import DeveloperWorkspace

    place.storage.save_workspace(DeveloperWorkspace(id="inner", name="inner", path=str(place.code / "src")))

    assert _check(place, "git clean -fdx", powershell=False, own=place.code)[0].startswith("BLOCKED: ")


@pytest.mark.parametrize("command", [
    "rm -rf \"$1\"", "rm -rf \"$DIR\"/x", "rm -rf \"x-$V/../..\"", "make; cd nosuch; rm -rf *",
    "python -c \"import shutil, os; os.chdir('..'); shutil.rmtree('calc')\"",
    "python -c \"import os; [os.remove(f) for f in os.listdir('.')]\"",
])
def test_a_delete_whose_folder_cant_be_said_is_said_to_be_unread(place, command):
    assert _check(place, command, powershell=False, own=place.code) == ("", True)


def test_in_a_folder_that_isnt_known_everything_there_cant_be_read(place):
    from row_bot.tools.workspace_delete import delete_check

    for command in ("mv * ..", "del *.*", "gci | ri", "ri *"):
        assert delete_check(command, None, powershell=True) == ("", True), command
    for command in ("del *.txt", "ri a.py", "mv a.py b.py"):
        assert delete_check(command, None, powershell=True) == ("", False), command


def test_what_comes_after_a_long_text_is_read_too(place):
    text = "it's (long) `$x\n" * 5_000

    for command, powershell in ((f"cat > a <<'EOF'\n{text}EOF\nrm -rf .", False),
                                (f"Set-Content a @'\n{text}'@\nri -r .", True)):
        assert _check(place, command, powershell=powershell)[0].startswith("BLOCKED: "), powershell


def test_a_command_too_big_to_read_isnt_taken_for_harmless(place, monkeypatch):
    monkeypatch.setattr("row_bot.tools.command_paths.MAX_STEPS", 1)

    assert _check(place, "rm -rf a/b/c/* build", powershell=False) == ("", True)


def test_a_folder_whose_name_only_starts_like_the_data_folders_isnt_the_data_folder(place):
    """With the data folder at …/data, …/data-ws is an ordinary folder."""
    from row_bot.tools.command_paths import Reach

    reach = place.shell_tool.private_data_reach
    for sibling in ("data-ws", "data2", "data.old", "data_ws/notes.txt"):
        assert reach(f"cat {place.tmp.as_posix()}/{sibling}", place.code) is Reach.NO, sibling
    for private in ("data", "data/threads.db", "data-ws/../data/threads.db", "data*"):
        assert reach(f"cat {place.tmp.as_posix()}/{private}", place.code) is not Reach.NO, private
    if os.name == "nt":  # Windows drops a dot at a name's end.
        assert reach(f"cat {place.tmp.as_posix()}/data./threads.db", place.code) is Reach.YES
