"""A ``row-bot run`` told to commit does, where Git has no name and nobody is there to give one.

It lost finished work: Git refused the commit ("Please tell me who you are"), the run could ask nobody, and its
changes stayed uncommitted. The command's result now says how to make that one commit in Row-Bot's name, with an
address that can't belong to anyone, and the run records it. Only under Hands-off, only when the task asks for a
commit, and never over a name Git already has. Approval behaviour: it stays in the pull request lane.
"""
from __future__ import annotations

import subprocess

import pytest
from langchain_core.tools import tool

from row_bot.headless import commit_name
from row_bot.headless.cli import APPROVALS, RunOptions
from row_bot.headless.run import drive, harness_text
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

AS_ROW_BOT = f"git -c user.name={commit_name.NAME} -c user.email={commit_name.EMAIL} commit -m fix"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repository with a staged change, on a computer whose Git has no name and email and guesses none."""
    config = tmp_path / "gitconfig"
    config.write_text("[user]\n\tuseConfigOnly = true\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
                 "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delenv(name, raising=False)
    folder = tmp_path / "shop"
    folder.mkdir()
    _git(folder, "init", "-q")
    (folder / "app.py").write_text("print('hello')\n", encoding="utf-8")
    _git(folder, "add", "app.py")
    return folder


def _git(folder, *args) -> str:
    return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, text=True).stdout.strip()


def _turns(monkeypatch, repo, *commands, approval="hands-off"):
    """A conversation whose model runs *commands* in *repo* with the app's own command tool, then says "Done."."""
    from row_bot.tools import shell_tool

    session = shell_tool.ShellSession(str(repo))
    shell = shell_tool.ShellTool()
    monkeypatch.setattr(shell, "_session_for", lambda _config: ("run_1", "run_1", session))
    monkeypatch.setattr(shell, "_workspace_root_for", lambda _config: str(repo))

    @tool
    def run_command(command: str) -> str:
        """Run a command."""
        return shell.execute(command)

    model = ScriptedModel(responses=[*(asks(call("run_command", f"c{index}", command=command))
                                       for index, command in enumerate(commands)), says("Done.")], seen=[])
    return AgentTurns(monkeypatch, model, [run_command], approval_mode=APPROVALS[approval]), model


def _run(monkeypatch, repo, *commands, task="Fix the date bug, then commit your work.", approval="hands-off"):
    """Drive a ``row-bot run`` with that conversation: (result, what its model read)."""
    turns, model = _turns(monkeypatch, repo, *commands, approval=approval)
    options = RunOptions(task=task, workspace=repo, model="test-model", approval=approval)
    result = drive(turns.thread_id, turns.model_ref, options)
    return result, [str(message.content) for message in model.seen[-1] if message.type == "tool"]


def test_a_run_told_to_commit_makes_that_one_commit_in_row_bots_name_and_records_it(monkeypatch, repo):
    result, read = _run(monkeypatch, repo, "git commit -m fix", AS_ROW_BOT)

    assert f"`-c user.name={commit_name.NAME} -c user.email={commit_name.EMAIL}`" in read[0]
    assert _git(repo, "log", "-1", "--format=%an <%ae> %s") == f"{commit_name.NAME} <{commit_name.EMAIL}> fix"
    assert result.commit_identity == {"name": commit_name.NAME, "email": commit_name.EMAIL}
    assert (result.status, result.refused_actions) == ("done", []), "at Hands-off nothing stopped it"
    # Git's own settings are as they were, for the repository and the computer.
    assert "user." not in _git(repo, "config", "--local", "--list")
    assert _git(repo, "config", "--global", "--get-regexp", r"^user\.") == "user.useconfigonly true"
    assert commit_name.COMMIT_NOTE in harness_text()["lines"].values()


@pytest.mark.parametrize(("task", "approval"), [
    ("Fix the date bug, then commit your work.", "auto"),
    ("Fix the date bug, then commit your work.", "ask"),
    ("Fix the date bug.", "hands-off"),
    ("Fix the date bug. Don't commit anything.", "hands-off"),
])
def test_it_offers_no_name_below_hands_off_or_where_the_task_asks_for_no_commit(monkeypatch, repo, task, approval):
    refused = "On branch main\nPlease tell me who you are.\nfatal: unable to auto-detect email address"

    with commit_name.for_the_task(task, APPROVALS[approval], record := {}):
        assert commit_name.after_command("git commit -m fix", refused, 128, str(repo)) == ""
        assert commit_name.after_command(AS_ROW_BOT, "", 0, str(repo)) == ""
    assert record == {}


def _never_the_reviewers(monkeypatch):
    def review(*_args, **_kwargs):
        raise AssertionError("whose name a commit carries is never the Auto reviewer's to decide")

    monkeypatch.setattr("row_bot.approval_review.review", review)


@pytest.mark.parametrize("approval", ["ask", "auto"])
def test_below_hands_off_a_run_never_commits_in_a_name_it_chose(monkeypatch, repo, approval):
    _never_the_reviewers(monkeypatch)

    result, read = _run(monkeypatch, repo, AS_ROW_BOT, approval=approval)

    assert "did not run" in read[0] and _commits(repo) == 0
    assert result.status == "refused" and len(result.refused_actions) == 1 and result.commit_identity == {}


@pytest.mark.parametrize("place", [{}, {"runtime_surface": "workflow", "turn_kind": "workflow"}],
                         ids=["chat", "workflow"])
@pytest.mark.parametrize("approval", ["ask", "auto"])
def test_in_a_chat_or_a_workflow_that_commit_waits_for_the_person(monkeypatch, repo, approval, place):
    _never_the_reviewers(monkeypatch)
    turns, _model = _turns(monkeypatch, repo, AS_ROW_BOT, approval=approval)

    events = turns.send("Fix the date bug, then commit your work.", **place)

    [[card]] = [payload for kind, payload in events if kind == "interrupt"]
    assert card["args"]["command"] == AS_ROW_BOT and _commits(repo) == 0
    turns.answer(False, events)
    assert _commits(repo) == 0


def _commits(repo) -> int:
    return int(_git(repo, "rev-list", "--all", "--count"))


def test_a_name_git_already_has_stays(monkeypatch, repo):
    _git(repo, "config", "user.name", "Sam")

    with commit_name.for_the_task("Commit your work.", APPROVALS["hands-off"], {}):
        only_the_address = commit_name.after_command(
            "git commit -m fix", "fatal: no email was given and auto-detection is disabled", 128, str(repo))
        _git(repo, "config", "user.email", "sam@example.com")
        done = commit_name.after_command("git commit -m fix", "[main 3f2a91c] fix", 0, str(repo))

    assert f"`-c user.email={commit_name.EMAIL}`" in only_the_address and "user.name" not in only_the_address
    assert done == ""


def test_outside_a_run_a_refused_commit_offers_no_name():
    assert commit_name.after_command("git commit -m fix", "Please tell me who you are.", 128, ".") == ""


@pytest.mark.parametrize("task", [
    "Fix the bug and commit.", "Commit your changes when the tests pass.", "- fix the bug\n- commit the fix",
    "When you are done commit all your work", "Make a single commit with the fix.", "Leave everything committed.",
    "Don't push, but commit the fix.", "Don't forget to commit.", "Finish with `git commit`.",
    "3. Commit without the build folder.",
])
def test_a_task_that_asks_for_a_commit(task):
    assert commit_name.asks_for_a_commit(task)


@pytest.mark.parametrize("task", [
    "Fix the bug.", "Don't commit anything.", "Fix it without committing.", "Do not push or commit.",
    "Explain what the last commit changed.", "Say which commit broke the build.", "Write a commit message for this.",
    "Never make a commit.", "Fix it. No commits.", "The change must not be committed.", "Go back to commit 3f2a91c.",
])
def test_a_task_that_asks_for_none(task):
    assert not commit_name.asks_for_a_commit(task)
