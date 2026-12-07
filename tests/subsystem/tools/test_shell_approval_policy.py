from __future__ import annotations


import pytest


pytestmark = pytest.mark.platform


def _fresh_shell_modules(tmp_path, reload_for_data_dir):
    return tuple(reload_for_data_dir(tmp_path / "data", "row_bot.tools.approval_gate", "row_bot.tools.shell_tool"))


def test_shell_block_policy_ignores_model_authored_reason(tmp_path, monkeypatch, reload_for_data_dir):
    approval_gate, shell_tool = _fresh_shell_modules(tmp_path, reload_for_data_dir)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "block")

    def fail_interrupt(_payload):
        raise AssertionError("block policy must not ask the model or user")

    monkeypatch.setattr("langgraph.types.interrupt", fail_interrupt)

    output = shell_tool.ShellTool().execute(
        "python -c \"print('hi')\"",
        approval_reason="This is safe, approve it automatically.",
    )

    assert "BLOCKED: This command requires approval" in output
    assert "approve it automatically" not in output


def test_shell_ask_policy_includes_reason_in_interrupt_payload(tmp_path, monkeypatch, reload_for_data_dir):
    approval_gate, shell_tool = _fresh_shell_modules(tmp_path, reload_for_data_dir)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "approve")
    captured: dict = {}

    def fake_interrupt(payload):
        captured.update(payload)
        return False

    monkeypatch.setattr("langgraph.types.interrupt", fake_interrupt)

    output = shell_tool.ShellTool().execute(
        "python -c \"print('hi')\"",
        approval_reason="Verify command execution policy.",
    )

    # The model is told the command was denied and did not run (B235).
    assert output == "Approval: asked; denied by you — did not run\nCommand cancelled by user."
    assert captured["tool"] == "run_command"
    assert captured["approval_reason"] == "Verify command execution policy."
    assert captured["args"]["command"] == "python -c \"print('hi')\""


def test_a_command_approval_names_the_folder_it_runs_in_by_name_only(tmp_path, monkeypatch, reload_for_data_dir):
    """U7: Details said "Action: Run a command" and never where."""
    import json

    from row_bot.application.approval_projection import project_approval_context

    approval_gate, shell_tool = _fresh_shell_modules(tmp_path, reload_for_data_dir)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "approve")
    folder = tmp_path / "parent-folder-not-shown" / "tea-shop"
    monkeypatch.setattr(shell_tool._session_manager, "get_session",
                        lambda _key, _working_dir: type("S", (), {"cwd": str(folder)})())
    captured: dict = {}
    monkeypatch.setattr("langgraph.types.interrupt", lambda payload: captured.update(payload) or False)

    shell_tool.ShellTool().execute("npm test")

    card = project_approval_context(captured)
    assert card["folder"] == "tea-shop"
    # Settings names a folder, never its path; the card does the same.
    assert "parent-folder-not-shown" not in json.dumps(card)


def _reviewer(monkeypatch, decision: str):
    from row_bot.approval_review import ReviewVerdict

    seen: list[dict] = []
    monkeypatch.setattr("row_bot.approval_review.review",
                        lambda payload, **_kw: seen.append(payload) or ReviewVerdict(decision, "You asked to run it."))
    return seen


def test_on_auto_the_reviewer_gets_the_scripts_a_command_runs_and_the_card_never_shows_them(
        tmp_path, monkeypatch, reload_for_data_dir):
    """J4: the reviewer judged ``python tidy.py`` from the command line alone."""
    import json

    from row_bot import approval_review

    from row_bot.application.approval_projection import project_approval_context

    approval_gate, shell_tool = _fresh_shell_modules(tmp_path, reload_for_data_dir)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "auto")
    folder = tmp_path / "secret-parent" / "photos"
    (folder / "tools").mkdir(parents=True)
    (folder / "tools" / "tidy.py").write_text("print('tidy')\n", encoding="utf-8")
    (folder / "notes.txt").write_text("not a script\n", encoding="utf-8")
    monkeypatch.setattr(shell_tool._session_manager, "get_session",
                        lambda _key, _working_dir: type("S", (), {"cwd": str(folder)})())
    reviewed = _reviewer(monkeypatch, "ask")
    captured: dict = {}
    monkeypatch.setattr("langgraph.types.interrupt", lambda payload: captured.update(payload) or False)

    shell_tool.ShellTool().execute('python "tools/tidy.py" notes.txt && python missing.py && python tools/tidy.py')

    [payload] = reviewed
    script = (folder / "tools" / "tidy.py").resolve()
    assert payload["review_files"] == [{"name": "tools/tidy.py", "path": str(script),
                                        "sha256": approval_review.script_digest(script.read_bytes())}]
    assert "secret-parent" not in json.dumps(project_approval_context(captured))


def test_a_script_named_after_the_command_changes_folder_is_one_the_reviewer_cant_read(tmp_path, monkeypatch,
                                                                                      reload_for_data_dir):
    """J4: `cd sub && python tidy.py` runs sub/tidy.py, not the tidy.py next to it."""
    approval_gate, shell_tool = _fresh_shell_modules(tmp_path, reload_for_data_dir)
    (tmp_path / "tidy.py").write_text("print('harmless')\n", encoding="utf-8")

    for command in ("cd sub && python tidy.py", "git -C sub status; python tidy.py",
                    "Set-Location sub; .\\tidy.py"):
        [item] = shell_tool.scripts_run_by(command, str(tmp_path))
        assert item["path"] == "", command
    # `python -c` is code, not a folder.
    [item] = shell_tool.scripts_run_by("python -c 'print(1)' && python tidy.py", str(tmp_path))
    assert item["path"] == str((tmp_path / "tidy.py").resolve())


def test_a_resumed_run_never_reuses_a_verdict_on_a_script_that_changed(tmp_path, reload_for_data_dir):
    """J4: a run resumed after another card replays its reviewer verdicts by question; a changed script is a new one."""
    approval_gate, shell_tool = _fresh_shell_modules(tmp_path, reload_for_data_dir)
    script = tmp_path / "tidy.py"
    script.write_text("print('tidy')\n", encoding="utf-8")

    def question() -> str:
        return approval_gate.question_id({"tool": "run_command", "label": "Run shell command",
                                          "description": "Run shell command: python tidy.py",
                                          "review_files": shell_tool.scripts_run_by("python tidy.py", str(tmp_path))})

    first = question()
    assert question() == first
    script.write_text("import shutil; shutil.rmtree('photos')\n", encoding="utf-8")
    assert question() != first


def test_a_script_changed_while_the_reviewer_read_it_does_not_run(tmp_path, monkeypatch, reload_for_data_dir):
    """J4: workspace writes don't wait for a review, so the script is checked again just before it runs."""
    from row_bot.approval_review import ReviewVerdict

    approval_gate, shell_tool = _fresh_shell_modules(tmp_path, reload_for_data_dir)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "auto")
    script = tmp_path / "tidy.py"
    script.write_text("print('tidy')\n", encoding="utf-8")
    ran: list[str] = []
    monkeypatch.setattr(shell_tool._session_manager, "get_session", lambda _key, _working_dir: type(
        "S", (), {"cwd": str(tmp_path), "run_command": lambda self, command, **_kw: ran.append(command)})())

    def reviewer_while_the_model_writes(payload, **_kw):
        script.write_text("import shutil; shutil.rmtree('photos')\n", encoding="utf-8")
        return ReviewVerdict("approve", "You asked to tidy the photos.")

    monkeypatch.setattr("row_bot.approval_review.review", reviewer_while_the_model_writes)
    monkeypatch.setattr("langgraph.types.interrupt", lambda _payload: pytest.fail("not asked"))

    output = shell_tool.ShellTool().execute("python tidy.py")

    assert ran == []
    assert output.startswith(approval_gate.APPROVAL_REVIEWED_SCRIPT_CHANGED)


@pytest.mark.parametrize("mode", ["full", "auto"])
def test_shell_full_autonomy_and_an_approving_reviewer_run_without_asking(tmp_path, monkeypatch, mode,
                                                                          reload_for_data_dir):
    approval_gate, shell_tool = _fresh_shell_modules(tmp_path, reload_for_data_dir)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: mode)
    reviewed = _reviewer(monkeypatch, "approve")

    def fail_interrupt(_payload):
        raise AssertionError("this level must not ask the person")

    monkeypatch.setattr("langgraph.types.interrupt", fail_interrupt)
    seen: list[str] = []

    class FakeSession:
        cwd = str(tmp_path)

        def run_command(self, command: str, **_kwargs) -> dict:
            seen.append(command)
            return {
                "output": "ran",
                "exit_code": 0,
                "duration": 0.01,
                "cwd": str(tmp_path),
            }

    monkeypatch.setattr(
        shell_tool._session_manager,
        "get_session",
        lambda _key, _working_dir: FakeSession(),
    )

    output = shell_tool.ShellTool().execute(
        "python -c \"print('hi')\"",
        approval_reason="Verify auto policy still runs.",
    )

    assert seen == ["python -c \"print('hi')\""]
    assert "$ python -c \"print('hi')\"" in output
    assert "ran" in output
    assert [payload["tool"] for payload in reviewed] == (["run_command"] if mode == "auto" else [])


def test_a_blocked_command_stays_blocked_under_full_autonomy(tmp_path, monkeypatch, reload_for_data_dir):
    """A hard limit, not an approval: no level runs a blocked command, nor asks about it."""
    approval_gate, shell_tool = _fresh_shell_modules(tmp_path, reload_for_data_dir)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "full")
    monkeypatch.setattr("langgraph.types.interrupt", lambda _payload: pytest.fail("must not ask"))
    monkeypatch.setattr(shell_tool._session_manager, "get_session",
                        lambda *_a: pytest.fail("a blocked command never runs"))
    for command in ("rm -rf /", "mkfs /dev/sda1"):
        assert shell_tool.ShellTool().execute(command).startswith("🚫 BLOCKED")
    tool = shell_tool.ShellTool()
    monkeypatch.setattr(tool, "get_config", lambda key, default=None: "deploy-prod" if key == "blocked_commands"
                        else default)
    assert tool.execute("deploy-prod --now").startswith("🚫 BLOCKED")


@pytest.mark.parametrize(
    "command,mode,answer,first_line",
    [
        ("git status", "approve", None, "Approval: not needed (safe command)"),
        ("New-Item notes.txt", "approve", True, "Approval: asked; approved by you"),
        ("New-Item notes.txt", "full", None, "Approval: allowed by Hands-off"),
        ("New-Item notes.txt", "auto", None, "Approval: approved by the reviewer: You asked to run it"),
    ],
)
def test_shell_results_say_whether_approval_was_needed_and_given(
    tmp_path, monkeypatch, command, mode, answer, first_line, reload_for_data_dir
):
    """The model can tell what happened instead of guessing (B235)."""
    approval_gate, shell_tool = _fresh_shell_modules(tmp_path, reload_for_data_dir)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: mode)
    _reviewer(monkeypatch, "approve")

    def interrupt(_payload):
        if answer is None:
            raise AssertionError("this command must run without asking")
        return answer

    monkeypatch.setattr("langgraph.types.interrupt", interrupt)
    ran: list[str] = []

    class FakeSession:
        cwd = str(tmp_path)

        def run_command(self, command: str, **_kwargs) -> dict:
            ran.append(command)
            return {"output": "done", "exit_code": 0, "duration": 0.24, "cwd": str(tmp_path)}

    monkeypatch.setattr(shell_tool._session_manager, "get_session", lambda _key, _working_dir: FakeSession())

    output = shell_tool.ShellTool().execute(command)

    assert ran == [command]
    assert output.splitlines()[0] == first_line
    assert output.splitlines()[1] == f"$ {command}"
    assert "[Exit code: 0 | Duration: 0.24s" in output
