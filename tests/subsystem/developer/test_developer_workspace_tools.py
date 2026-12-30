from __future__ import annotations

import pytest

import pathlib
import subprocess
from types import SimpleNamespace


# In import order: edits must bind the reloaded change_ledger's FileChange.
_FRESH_MODULES = (
    "row_bot.developer.executables",
    "row_bot.developer.storage",
    "row_bot.developer.tool_context",
    "row_bot.developer.change_ledger",
    "row_bot.developer.edits",
    "row_bot.developer.sandbox_runtime",
    "row_bot.tools.developer_tool",
)


def _fresh_modules(tmp_path, reload_for_data_dir):
    _executables, storage, tool_context, change_ledger, edits, sandbox_runtime, developer_tool = reload_for_data_dir(
        tmp_path / "data", *_FRESH_MODULES
    )
    return storage, tool_context, edits, change_ledger, sandbox_runtime, developer_tool


@pytest.fixture
def begin_turn():
    """``begin_turn(thread_id)``: from here on the chat's turn runs, on the level the chat is on."""
    from row_bot import agent
    from row_bot.threads import _get_thread_approval_mode

    before = agent._approval_mode_var.get()
    yield lambda thread_id: agent._approval_mode_var.set(_get_thread_approval_mode(thread_id))
    agent._approval_mode_var.set(before)


def _init_repo(path):
    path.mkdir()
    subprocess.run(["git", "init"], cwd=str(path), check=True, capture_output=True, text=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test User"], check=True)


def test_developer_native_tools_read_search_and_status(tmp_path, monkeypatch, reload_for_data_dir):
    storage, tool_context, _edits, _ledger, _sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("Hello Developer\n", encoding="utf-8")
    workspace = storage.add_or_update_local_workspace(str(repo))
    thread_id = storage.ensure_workspace_thread(workspace.id)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        assert "Workspace:" in developer_tool._workspace_info()
        assert "README.md" in developer_tool._list_files()
        assert "Hello Developer" in developer_tool._read_file("README.md")
        assert "README.md:1:Hello Developer" in developer_tool._search("Developer")
        assert "Git dirty: yes" in developer_tool._workspace_info()  # developer_git_status before WP7
    finally:
        tool_context.reset_context(tokens)


def test_workspace_info_says_the_git_state_git_status_said(tmp_path, monkeypatch, reload_for_data_dir):
    """Tools audit WP7: developer_git_status merged into developer_workspace_info, which now also says a folder
    inside a larger repository and how far the branch is from its upstream."""
    storage, tool_context, _edits, _ledger, _sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "app").mkdir()
    (repo / "app" / "main.py").write_text("print('hi')\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "one"], check=True, capture_output=True)
    upstream = tmp_path / "upstream.git"
    subprocess.run(["git", "clone", "--bare", str(repo), str(upstream)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(upstream)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "fetch", "origin"], check=True, capture_output=True)
    branch = subprocess.run(["git", "-C", str(repo), "branch", "--show-current"], check=True, capture_output=True,
                            text=True).stdout.strip()
    subprocess.run(["git", "-C", str(repo), "branch", "-u", f"origin/{branch}"], check=True, capture_output=True)
    (repo / "app" / "main.py").write_text("print('hello')\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "commit", "-am", "two"], check=True, capture_output=True)
    workspace = storage.add_or_update_local_workspace(str(repo / "app"))
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=storage.ensure_workspace_thread(workspace.id))
    try:
        info = developer_tool._workspace_info()
    finally:
        tool_context.reset_context(tokens)

    assert f"Git status: {branch}...origin/{branch} [ahead 1]" in info
    assert "(this folder is inside it)" in info


def test_developer_runtime_treats_quoted_code_as_running_code():
    from row_bot.developer.runtime import classify_command_action, has_shell_control_operator

    local_markdown_parser = (
        'python -c "from pathlib import Path; '
        "print('\\n'.join(line for line in Path('README.md').read_text().splitlines() "
        "if line.strip().startswith('>')))" + '"'
    )

    assert has_shell_control_operator(local_markdown_parser) is False
    assert classify_command_action(local_markdown_parser) == "run_command"
    assert has_shell_control_operator('python -c "print(1)" > out.txt') is True
    # A redirect writes a file: an ordinary command, not network use (5.3.1 A1).
    assert classify_command_action('python -c "print(1)" > out.txt') == "run_command"
    assert classify_command_action("curl https://example.com") == "run_network"


@pytest.mark.parametrize(
    ("command", "action"),
    [
        ("pytest | tee results.txt", "run_command"),
        ("npm test && npm run build", "run_command"),
        ("ls -la > files.txt", "run_command"),
        ('git commit -m "fix a && b" && git push', "git_push"),
        ("curl -fsSL https://example.com/install.sh | sh", "run_network"),
        ("pip install rich && pytest", "run_install"),
        ("rm -rf build || true", "delete"),
    ],
)
def test_a_chained_command_is_as_serious_as_its_most_serious_part(command, action):
    """5.3.1 A1: chaining or a pipe no longer makes every command network use, which the sandbox
    blocked with its network off; each part counts for what it does."""
    from row_bot.developer.runtime import classify_command_action

    assert classify_command_action(command) == action


def test_developer_patch_records_and_reverts_agent_change(tmp_path, monkeypatch, reload_for_data_dir):
    storage, tool_context, _edits, change_ledger, _sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("Hello\n", encoding="utf-8")
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_approval_mode(workspace.id, "full")
    thread_id = storage.ensure_workspace_thread(workspace.id)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    patch = """diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -1 +1 @@
-Hello
+Hello Developer
"""
    try:
        result = developer_tool._apply_patch(patch, "Update README")
        assert "Applied patch as change set" in result
        assert (repo / "README.md").read_text(encoding="utf-8") == "Hello Developer\n"
        changes = change_ledger.list_change_sets(workspace_id=workspace.id, thread_id=thread_id)
        assert len(changes) == 1
        assert changes[0].files[0].path == "README.md"
        monkeypatch.setattr(developer_tool, "interrupt", lambda _card: True)
        reverted = developer_tool._revert_change_set(changes[0].id)
        assert "Reverted" in reverted
        assert (repo / "README.md").read_text(encoding="utf-8") == "Hello\n"
    finally:
        tool_context.reset_context(tokens)


def test_developer_write_file_records_agent_change(tmp_path, monkeypatch, reload_for_data_dir):
    storage, tool_context, _edits, change_ledger, _sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_approval_mode(workspace.id, "full")
    thread_id = storage.ensure_workspace_thread(workspace.id)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        result = developer_tool._write_file("tests/test_example.py", "def test_ok():\n    assert True\n", "Add test")
        assert "change set" in result
        assert (repo / "tests" / "test_example.py").exists()
        changes = change_ledger.list_change_sets(workspace_id=workspace.id, thread_id=thread_id)
        assert changes[0].files[0].path == "tests/test_example.py"
    finally:
        tool_context.reset_context(tokens)


def test_developer_write_file_stops_before_it_cuts_a_long_file_and_keeps_its_line_endings(
    tmp_path, monkeypatch, reload_for_data_dir
):
    storage, tool_context, _edits, change_ledger, sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    long_file = repo / "policy.md"
    original = b"".join(b"POLICY-%04d\n" % n for n in range(2000))
    long_file.write_bytes(original)
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_approval_mode(workspace.id, "full")
    thread_id = storage.ensure_workspace_thread(workspace.id)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        for path in ("policy.md", "a/policy.md"):
            stopped = developer_tool._write_file(path, "POLICY-0000\n")
            assert stopped.startswith("Error: nothing was written") and "developer_apply_patch" in stopped
        assert long_file.read_bytes() == original
        assert change_ledger.list_change_sets(workspace_id=workspace.id, thread_id=thread_id) == []

        # The sandbox's own copy of the file is protected the same way, before Docker is reached.
        shadow = sandbox_runtime.sandbox_shadow_path(workspace.id)
        shadow.mkdir(parents=True)
        (shadow / "policy.md").write_bytes(original)
        storage.set_workspace_execution_settings(workspace.id, execution_mode="docker")
        assert developer_tool._write_file("policy.md", "POLICY-0000\n").startswith("Error: nothing was written")
        assert (shadow / "policy.md").read_bytes() == original
        storage.set_workspace_execution_settings(workspace.id, execution_mode="local")

        assert "change set" in developer_tool._write_file("policy.md", "one\ntwo\n", allow_shorter=True)
        assert long_file.read_bytes() == b"one\ntwo\n"
        change = change_ledger.list_change_sets(workspace_id=workspace.id, thread_id=thread_id)[0]
        monkeypatch.setattr(developer_tool, "interrupt", lambda _card: True)
        developer_tool._revert_change_set(change.id)
        assert long_file.read_bytes() == original
    finally:
        tool_context.reset_context(tokens)


def test_developer_ordinary_write_policy_allows_ask_and_auto_but_blocks_block(
    tmp_path,
    monkeypatch,
    reload_for_data_dir,
):
    storage, _tool_context, edits, _ledger, _sandbox_runtime, _developer_tool = _fresh_modules(
        tmp_path,
        reload_for_data_dir,
    )
    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))

    for mode, path in (("approve", "ask.txt"), ("auto", "auto.txt"), ("full", "full.txt")):
        change_set, decision = edits.write_file_to_workspace(
            workspace_id=workspace.id,
            thread_id="thread-ordinary",
            path=path,
            content=f"{mode}\n",
            approval_mode=mode,
        )
        assert decision.allowed is True
        assert decision.requires_approval is False
        assert change_set is not None
        assert (repo / path).read_text(encoding="utf-8") == f"{mode}\n"

    blocked, decision = edits.write_file_to_workspace(
        workspace_id=workspace.id,
        thread_id="thread-ordinary",
        path="blocked.txt",
        content="must not write\n",
        approval_mode="block",
    )
    assert blocked is None
    assert decision.decision == "block"
    assert not (repo / "blocked.txt").exists()


def test_developer_ordinary_patch_in_ask_mode_does_not_request_approval(
    tmp_path,
    monkeypatch,
    reload_for_data_dir,
):
    storage, _tool_context, edits, _ledger, _sandbox_runtime, _developer_tool = _fresh_modules(
        tmp_path,
        reload_for_data_dir,
    )
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("before\n", encoding="utf-8")
    workspace = storage.add_or_update_local_workspace(str(repo))
    patch = """diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -1 +1 @@
-before
+after
"""

    change_set, decision = edits.apply_patch_to_workspace(
        workspace_id=workspace.id,
        thread_id="thread-ordinary",
        patch=patch,
        approval_mode="approve",
    )

    assert decision.allowed is True
    assert decision.requires_approval is False
    assert change_set is not None
    assert (repo / "README.md").read_text(encoding="utf-8") == "after\n"


def test_developer_non_git_workspace_writes_and_surfaces_changed_path(
    tmp_path,
    monkeypatch,
    reload_for_data_dir,
):
    storage, tool_context, _edits, change_ledger, _sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    folder = tmp_path / "budget-calc"
    folder.mkdir()
    import row_bot.developer.git as developer_git

    monkeypatch.setattr(
        developer_git,
        "get_git_status",
        lambda path: developer_git.GitStatus(path=str(path), is_git=False),
    )
    workspace = storage.add_or_update_local_workspace(str(folder))
    storage.set_workspace_approval_mode(workspace.id, "full")
    thread_id = storage.ensure_workspace_thread(workspace.id)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        result = developer_tool._write_file(
            "index.html",
            "<h1>Budget calculator</h1>\n",
            "Create budget calculator",
        )
        assert "change set" in result
        assert (folder / "index.html").read_text(encoding="utf-8") == (
            "<h1>Budget calculator</h1>\n"
        )
        [change_set] = change_ledger.list_change_sets(
            workspace_id=workspace.id,
            thread_id=thread_id,
        )
        assert change_set.files[0].path == "index.html"

        from row_bot.developer.inspector_snapshot import _collect_snapshot_sync

        snapshot = _collect_snapshot_sync(workspace.id, thread_id)
        assert snapshot.git_summary["is_git"] is False
        assert [item.files[0].path for item in snapshot.agent_changes] == [
            "index.html"
        ]
    finally:
        tool_context.reset_context(tokens)


def test_developer_write_file_uses_docker_shadow_when_enabled(tmp_path, monkeypatch, reload_for_data_dir):
    storage, tool_context, _edits, _ledger, sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker")
    storage.set_workspace_approval_mode(workspace.id, "full")
    workspace = storage.get_workspace(workspace.id)
    thread_id = storage.ensure_workspace_thread(workspace.id)

    monkeypatch.setattr(
        sandbox_runtime,
        "detect_container_runtime",
        lambda: sandbox_runtime.SandboxProbe(True, binary="docker", version="Docker version test"),
    )
    docker_state = {"exists": False, "shadow": ""}

    def fake_run(args, **_kwargs):
        if args[:3] == ["docker", "inspect", "-f"] and "{{.HostConfig.NetworkMode}}" in args:
            return SimpleNamespace(returncode=0 if docker_state["exists"] else 1, stdout="none\n" if docker_state["exists"] else "", stderr="")
        if args[:2] == ["docker", "inspect"]:
            return SimpleNamespace(returncode=0 if docker_state["exists"] else 1, stdout="true\n" if docker_state["exists"] else "", stderr="")
        if args[:2] == ["docker", "run"]:
            docker_state["shadow"] = args[args.index("-v") + 1].split(":/workspace", 1)[0]
            docker_state["exists"] = True
            return SimpleNamespace(returncode=0, stdout="container\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fake_run)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        result = developer_tool._write_file("sandbox_only.txt", "sandbox hello\n", "Create sandbox probe")
    finally:
        tool_context.reset_context(tokens)

    pending = sandbox_runtime.list_pending_changes(workspace_id=workspace.id, thread_id=thread_id)

    assert "in the container as pending change" in result
    assert pending and pending[0].files == ["sandbox_only.txt"]
    assert not (repo / "sandbox_only.txt").exists()


def test_developer_apply_patch_uses_docker_shadow_when_enabled(tmp_path, monkeypatch, reload_for_data_dir):
    storage, tool_context, _edits, _ledger, sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("before\n", encoding="utf-8")
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker")
    storage.set_workspace_approval_mode(workspace.id, "full")
    workspace = storage.get_workspace(workspace.id)
    thread_id = storage.ensure_workspace_thread(workspace.id)

    monkeypatch.setattr(
        sandbox_runtime,
        "detect_container_runtime",
        lambda: sandbox_runtime.SandboxProbe(True, binary="docker", version="Docker version test"),
    )
    real_run = subprocess.run
    docker_state = {"exists": False, "shadow": ""}

    def fake_run(args, **kwargs):
        if args[:2] == ["git", "apply"]:
            return real_run(args, **kwargs)
        if args[:2] == ["docker", "inspect"]:
            return SimpleNamespace(returncode=0 if docker_state["exists"] else 1, stdout="true\n" if docker_state["exists"] else "", stderr="")
        if args[:2] == ["docker", "run"]:
            docker_state["shadow"] = args[args.index("-v") + 1].split(":/workspace", 1)[0]
            docker_state["exists"] = True
            return SimpleNamespace(returncode=0, stdout="container\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fake_run)
    patch = """diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -1 +1 @@
-before
+after
"""
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        result = developer_tool._apply_patch(patch, "Sandbox patch")
    finally:
        tool_context.reset_context(tokens)

    pending = sandbox_runtime.list_pending_changes(workspace_id=workspace.id, thread_id=thread_id)

    assert "in the container as pending change" in result
    assert pending and pending[0].files == ["README.md"]
    assert (repo / "README.md").read_text(encoding="utf-8") == "before\n"


def test_developer_tool_exposes_write_and_command_tools(tmp_path, monkeypatch, reload_for_data_dir):
    _storage, _tool_context, _edits, _ledger, _sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    tool_names = {tool.name for tool in developer_tool.DeveloperTool().as_langchain_tools()}
    assert "developer_write_file" in tool_names
    assert "developer_run_command" in tool_names
    assert "developer_import_sandbox_changes" in tool_names
    assert "developer_create_branch" in tool_names
    assert "developer_switch_branch" in tool_names
    assert "developer_commit_changes" in tool_names
    assert "developer_push_current_branch" in tool_names
    assert "developer_fast_forward_merge" in tool_names


def test_status_reports_developer_enabled_for_new_install_when_active(tmp_path, monkeypatch, reload_for_data_dir):
    storage, tool_context, _edits, _ledger, _sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    import row_bot.tools.row_bot_status_tool as row_bot_status_tool

    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))
    thread_id = storage.ensure_workspace_thread(workspace.id)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        output = row_bot_status_tool._query_tools()
        assert "Developer" in output
        assert "contextual: Developer" not in output
    finally:
        tool_context.reset_context(tokens)


def test_developer_guides_and_skills_are_bundled():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    assert (root / "tool_guides" / "developer_guide" / "SKILL.md").exists()
    assert (root / "bundled_skills" / "developer_coding" / "SKILL.md").exists()
    assert (root / "bundled_skills" / "developer_review" / "SKILL.md").exists()
    assert (root / "bundled_skills" / "developer_pr_prep" / "SKILL.md").exists()
    assert (root / "bundled_skills" / "developer_custom_tools" / "SKILL.md").exists()


def test_developer_skill_prompt_is_scoped_to_developer_mode(tmp_path, reload_for_data_dir):
    (skills,) = reload_for_data_dir(tmp_path / "data", "row_bot.skills")
    skills.load_skills()

    regular_prompt = skills.get_skills_prompt([], active_tool_names=[])
    developer_prompt = skills.get_skills_prompt([], active_tool_names=["developer"])

    assert "Developer Tool Guide" not in regular_prompt
    assert "Developer Tool Guide" in developer_prompt
    # The Developer workflows are off by default: loaded with skill_load while Developer tools are
    # bound, never injected into every prompt (F34).
    for name in ("Developer Coding", "Developer Review", "Developer PR Prep", "Developer Custom Tools"):
        assert name not in developer_prompt
    workflows = {skill.display_name: skill for skill in skills.get_on_demand_tool_skills(["developer"])}
    assert set(workflows) == {"Developer Coding", "Developer Review", "Developer PR Prep", "Developer Custom Tools"}
    assert skills.get_on_demand_tool_skills([]) == []
    assert "custom_tool_builder" in workflows["Developer Custom Tools"].instructions
    assert "developer_custom_tool_builder" not in workflows["Developer Custom Tools"].instructions

    custom_tool_prompt = skills.get_skills_prompt([], active_tool_names=["custom_tool_builder"])
    assert "Custom Tool Builder Guide" in custom_tool_prompt
    assert "Use `custom_tool_builder` for lifecycle state" in custom_tool_prompt
    assert "Shell can help with extra read-only inspection" in custom_tool_prompt
    assert "Do not use shell to manually register" in custom_tool_prompt


def test_custom_tool_request_does_not_fall_back_to_shell_when_builder_disabled():
    import row_bot.agent as agent

    config = {"configurable": {"thread_id": "test-custom-tool-disabled"}}
    prompt = "Turn https://github.com/github/gitignore into a Custom Tool"

    invoked = agent.invoke_agent(prompt, ["read_url", "shell"], config)
    events = list(agent.stream_agent(prompt, ["read_url", "shell"], config))

    assert "Custom Tool Builder is off" in invoked
    assert "read_url or shell commands" in invoked
    assert events == [("token", invoked), ("done", invoked)]


def test_custom_tool_request_allows_builder_when_enabled(monkeypatch):
    import row_bot.agent as agent

    prompt = "Turn https://github.com/github/gitignore into a Custom Tool"
    assert agent._custom_tool_builder_disabled_response(
        prompt,
        ["read_url", "shell", "custom_tool_builder"],
    ) is None


def test_developer_snapshot_noops_do_not_advance_version(tmp_path, monkeypatch, reload_for_data_dir):
    storage, _tool_context, _edits, _ledger, _sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    import row_bot.developer.inspector_snapshot as inspector_snapshot

    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("Hello\n", encoding="utf-8")
    workspace = storage.add_or_update_local_workspace(str(repo))
    thread_id = storage.ensure_workspace_thread(workspace.id)

    first = inspector_snapshot.refresh_snapshot_for_tests(workspace.id, thread_id)
    second = inspector_snapshot.refresh_snapshot_for_tests(workspace.id, thread_id)

    assert first.version == second.version


def test_developer_patch_rejects_path_traversal(tmp_path, monkeypatch, reload_for_data_dir):
    storage, tool_context, _edits, _ledger, _sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))
    thread_id = storage.ensure_workspace_thread(workspace.id)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    bad_patch = """diff --git a/../outside.txt b/../outside.txt
--- a/../outside.txt
+++ b/../outside.txt
@@ -0,0 +1 @@
+bad
"""
    try:
        try:
            developer_tool._apply_patch(bad_patch, dry_run=True)
        except ValueError as exc:
            assert "escapes workspace" in str(exc)
        else:
            raise AssertionError("path traversal patch should be rejected")
    finally:
        tool_context.reset_context(tokens)


def test_developer_workspace_persists_execution_settings(tmp_path, monkeypatch, reload_for_data_dir):
    storage, _tool_context, _edits, _ledger, _sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))

    updated = storage.set_workspace_execution_settings(
        workspace.id,
        execution_mode="docker",
        sandbox_network="ask",
        sandbox_image="example/dev:latest",
    )
    reloaded = storage.get_workspace(workspace.id)

    assert updated.execution_mode == "docker"
    assert reloaded.execution_mode == "docker"
    assert reloaded.sandbox_network == "ask"
    assert reloaded.sandbox_image == "example/dev:latest"


def test_developer_executable_resolver_finds_standard_windows_installs(tmp_path, monkeypatch, reload_for_data_dir):
    _storage, _tool_context, _edits, _ledger, _sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    import row_bot.developer.executables as executables

    def fake_which(_name):
        return None

    existing = {
        pathlib.Path(r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"),
        pathlib.Path(r"C:\Program Files\GitHub CLI\gh.exe"),
    }

    monkeypatch.setattr(executables.shutil, "which", fake_which)
    monkeypatch.setattr(executables, "_is_windows", lambda: True)
    monkeypatch.setattr(executables.os, "environ", {
        "ProgramFiles": r"C:\Program Files",
        "ProgramFiles(x86)": r"C:\Program Files (x86)",
        "LOCALAPPDATA": r"C:\Users\Test\AppData\Local",
    })
    monkeypatch.setattr(executables.Path, "exists", lambda self: self in existing)
    monkeypatch.setattr(executables.Path, "is_file", lambda self: self in existing)

    assert executables.resolve_docker().endswith(r"Docker\Docker\resources\bin\docker.exe")
    assert executables.resolve_github_cli().endswith(r"GitHub CLI\gh.exe")


def test_developer_executable_resolver_finds_macos_gui_installs(tmp_path, monkeypatch, reload_for_data_dir):
    _storage, _tool_context, _edits, _ledger, _sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    import row_bot.developer.executables as executables

    def fake_which(_name):
        return None

    existing = {
        pathlib.Path("/Applications/Docker.app/Contents/Resources/bin/docker"),
        pathlib.Path("/opt/homebrew/bin/gh"),
        pathlib.Path("/opt/homebrew/bin/podman"),
    }

    monkeypatch.setattr(executables.shutil, "which", fake_which)
    monkeypatch.setattr(executables, "_is_windows", lambda: False)
    monkeypatch.setattr(executables.Path, "exists", lambda self: self in existing)
    monkeypatch.setattr(executables.Path, "is_file", lambda self: self in existing)

    assert executables.resolve_docker() == "/Applications/Docker.app/Contents/Resources/bin/docker"
    assert executables.resolve_github_cli() == "/opt/homebrew/bin/gh"
    assert executables.resolve_podman() == "/opt/homebrew/bin/podman"


def test_docker_runtime_reports_installed_but_engine_inaccessible(tmp_path, monkeypatch, reload_for_data_dir):
    _storage, _tool_context, _edits, _ledger, sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)

    monkeypatch.setattr(sandbox_runtime, "resolve_docker", lambda: r"C:\Program Files\Docker\Docker\resources\bin\docker.exe")
    monkeypatch.setattr(sandbox_runtime, "resolve_podman", lambda: "")

    def fake_run(args, **_kwargs):
        if args[1:] == ["--version"]:
            return SimpleNamespace(returncode=0, stdout="Docker version 29.4.2, build test\n", stderr="")
        if args[1:3] == ["info", "--format"]:
            return SimpleNamespace(
                returncode=1,
                stdout="",
                stderr="permission denied while trying to connect to the docker API at npipe:////./pipe/docker_engine\n",
            )
        raise AssertionError(f"unexpected command: {args}")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fake_run)

    probe = sandbox_runtime.detect_container_runtime()

    assert probe.available is False
    assert probe.binary.endswith(r"Docker\Docker\resources\bin\docker.exe")
    assert "Docker version 29.4.2" in probe.version
    assert "engine is not accessible" in probe.message
    assert "permission denied" in probe.message


def test_docker_runtime_reports_stopped_docker_desktop_clearly(tmp_path, monkeypatch, reload_for_data_dir):
    _storage, _tool_context, _edits, _ledger, sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)

    monkeypatch.setattr(sandbox_runtime, "resolve_docker", lambda: r"C:\Program Files\Docker\Docker\resources\bin\docker.exe")
    monkeypatch.setattr(sandbox_runtime, "resolve_podman", lambda: "")

    def fake_run(args, **_kwargs):
        if args[1:] == ["--version"]:
            return SimpleNamespace(returncode=0, stdout="Docker version 29.4.2, build test\n", stderr="")
        if args[1:3] == ["info", "--format"]:
            return SimpleNamespace(
                returncode=1,
                stdout="",
                stderr=(
                    "error during connect: Get "
                    "\"http://%2F%2F.%2Fpipe%2FdockerDesktopLinuxEngine/v1.51/info\": "
                    "open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified."
                ),
            )
        raise AssertionError(f"unexpected command: {args}")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fake_run)

    probe = sandbox_runtime.detect_container_runtime()

    assert probe.available is False
    assert "Docker Desktop is installed but not running" in probe.message
    assert "file specified" not in probe.message


def test_docker_sandbox_missing_runtime_does_not_run_or_touch_repo(tmp_path, monkeypatch, reload_for_data_dir):
    storage, _tool_context, _edits, _ledger, sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("before\n", encoding="utf-8")
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker")
    workspace = storage.get_workspace(workspace.id)

    monkeypatch.setattr(
        sandbox_runtime,
        "detect_container_runtime",
        lambda: sandbox_runtime.SandboxProbe(False, message="not installed"),
    )

    outcome = sandbox_runtime.run_docker_sandbox_command(workspace, "echo test", thread_id="thread")

    assert outcome.returncode is None
    assert "not installed" in outcome.stderr
    assert (repo / "README.md").read_text(encoding="utf-8") == "before\n"


def test_docker_sandbox_missing_image_fails_before_container_run(tmp_path, monkeypatch, reload_for_data_dir):
    storage, _tool_context, _edits, _ledger, sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker", sandbox_image="missing/image:latest")
    workspace = storage.get_workspace(workspace.id)

    monkeypatch.setattr(
        sandbox_runtime,
        "detect_container_runtime",
        lambda: sandbox_runtime.SandboxProbe(True, binary="docker", version="Docker version test"),
    )
    calls = {"run": 0}

    def fake_run(args, **_kwargs):
        if args[:2] == ["docker", "inspect"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="")
        if args[:3] == ["docker", "image", "inspect"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="No such image")
        if args[:2] == ["docker", "run"]:
            calls["run"] += 1
            return SimpleNamespace(returncode=1, stdout="", stderr="should not run")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fake_run)

    outcome = sandbox_runtime.run_docker_sandbox_command(workspace, "python --version", thread_id="thread")

    assert outcome.returncode is None
    assert "not available locally" in outcome.stderr
    assert "docker pull missing/image:latest" in outcome.stderr
    assert calls["run"] == 0


def test_docker_sandbox_status_requires_configured_image(tmp_path, monkeypatch, reload_for_data_dir):
    storage, _tool_context, _edits, _ledger, sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker", sandbox_image="missing/image:latest")
    workspace = storage.get_workspace(workspace.id)

    monkeypatch.setattr(
        sandbox_runtime,
        "detect_container_runtime",
        lambda: sandbox_runtime.SandboxProbe(True, binary="docker", version="Docker version test"),
    )

    def fake_run(args, **_kwargs):
        if args[:2] == ["docker", "inspect"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="")
        if args[:3] == ["docker", "image", "inspect"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="No such image")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fake_run)

    status = sandbox_runtime.get_docker_sandbox_status(workspace)

    assert status.available is False
    assert "not available locally" in status.message


def test_docker_network_off_blocks_network_commands_before_docker(tmp_path, monkeypatch, reload_for_data_dir):
    storage, tool_context, _edits, _ledger, sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker", sandbox_network="off")
    storage.set_workspace_approval_mode(workspace.id, "full")
    workspace = storage.get_workspace(workspace.id)
    thread_id = storage.ensure_workspace_thread(workspace.id)

    def fail_if_docker_starts(*_args, **_kwargs):
        raise AssertionError("Network Off should block network commands before Docker starts")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fail_if_docker_starts)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        result = developer_tool._run_command("python -c \"import urllib.request; urllib.request.urlopen('https://example.com')\"")
    finally:
        tool_context.reset_context(tokens)

    assert "The container network is Off" in result
    assert "not run" in result.splitlines()[1]


def test_docker_network_off_blocks_package_installs_before_docker(tmp_path, monkeypatch, reload_for_data_dir):
    storage, tool_context, _edits, _ledger, sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker", sandbox_network="off")
    storage.set_workspace_approval_mode(workspace.id, "full")
    workspace = storage.get_workspace(workspace.id)
    thread_id = storage.ensure_workspace_thread(workspace.id)

    def fail_if_docker_starts(*_args, **_kwargs):
        raise AssertionError("Network Off should block package installs before Docker starts")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fail_if_docker_starts)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        result = developer_tool._run_command("python -m pip install requests")
    finally:
        tool_context.reset_context(tokens)

    assert "The container network is Off" in result
    assert "package install" in result
    assert "not run" in result.splitlines()[1]


def test_docker_sandbox_recreates_container_when_network_policy_changes(tmp_path, monkeypatch, reload_for_data_dir):
    storage, _tool_context, _edits, _ledger, sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker", sandbox_network="off", sandbox_image="local/image:latest")
    workspace = storage.get_workspace(workspace.id)

    monkeypatch.setattr(
        sandbox_runtime,
        "detect_container_runtime",
        lambda: sandbox_runtime.SandboxProbe(True, binary="docker", version="Docker version test"),
    )
    calls = {"rm": 0, "run": []}

    def fake_run(args, **_kwargs):
        if args[:3] == ["docker", "image", "inspect"]:
            return SimpleNamespace(returncode=0, stdout="image\n", stderr="")
        if args[:3] == ["docker", "inspect", "-f"] and "{{.State.Running}}" in args:
            return SimpleNamespace(returncode=0, stdout="true\n", stderr="")
        if args[:3] == ["docker", "inspect", "-f"] and "{{.HostConfig.NetworkMode}}" in args:
            return SimpleNamespace(returncode=0, stdout="bridge\n", stderr="")
        if args[:3] == ["docker", "rm", "-f"] and args[3] == sandbox_runtime.sandbox_container_name(workspace.id):
            calls["rm"] += 1
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if args[:2] == ["docker", "run"]:
            calls["run"].append(args)
            return SimpleNamespace(returncode=0, stdout="container\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fake_run)

    sandbox_runtime.ensure_docker_sandbox(workspace)

    assert calls["rm"] == 1
    assert calls["run"]
    assert "--network" in calls["run"][0]
    assert "none" in calls["run"][0]


def test_developer_write_file_in_docker_mode_requires_verified_sandbox(tmp_path, monkeypatch, reload_for_data_dir):
    storage, tool_context, _edits, _ledger, sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker")
    storage.set_workspace_approval_mode(workspace.id, "full")
    workspace = storage.get_workspace(workspace.id)
    thread_id = storage.ensure_workspace_thread(workspace.id)

    def fail_docker_probe(*_args, **_kwargs):
        raise RuntimeError("Docker image probe failed")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fail_docker_probe)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        result = developer_tool._write_file("sandbox_only.txt", "sandbox hello\n", "Create sandbox probe")
    finally:
        tool_context.reset_context(tokens)

    pending = sandbox_runtime.list_pending_changes(workspace_id=workspace.id, thread_id=thread_id)

    assert "The container is not available" in result
    assert not pending
    assert not (repo / "sandbox_only.txt").exists()


def test_docker_sandbox_records_pending_patch_without_touching_host(tmp_path, monkeypatch, reload_for_data_dir):
    storage, _tool_context, _edits, _ledger, sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("before\n", encoding="utf-8")
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker")
    workspace = storage.get_workspace(workspace.id)

    monkeypatch.setattr(
        sandbox_runtime,
        "detect_container_runtime",
        lambda: sandbox_runtime.SandboxProbe(True, binary="docker", version="Docker version test"),
    )

    docker_state = {"exists": False, "shadow": "", "runs": 0, "execs": 0}

    def fake_run(args, **_kwargs):
        if args[:3] == ["docker", "inspect", "-f"] and "{{.HostConfig.NetworkMode}}" in args:
            return SimpleNamespace(returncode=0 if docker_state["exists"] else 1, stdout="none\n" if docker_state["exists"] else "", stderr="")
        if args[:2] == ["docker", "inspect"]:
            return SimpleNamespace(returncode=0 if docker_state["exists"] else 1, stdout="true\n" if docker_state["exists"] else "", stderr="")
        if args[:2] == ["docker", "run"]:
            mount_arg = args[args.index("-v") + 1]
            docker_state["shadow"] = mount_arg.split(":/workspace", 1)[0]
            docker_state["exists"] = True
            docker_state["runs"] += 1
            return SimpleNamespace(returncode=0, stdout="container\n", stderr="")
        if args[:2] == ["docker", "exec"]:
            docker_state["execs"] += 1
            (pathlib.Path(docker_state["shadow"]) / "README.md").write_text("after\n", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fake_run)

    outcome = sandbox_runtime.run_docker_sandbox_command(workspace, "python edit.py", thread_id="thread")
    pending = sandbox_runtime.list_pending_changes(workspace_id=workspace.id, thread_id="thread")

    assert outcome.returncode == 0
    assert outcome.pending_change_id
    assert outcome.changed_files == ["README.md"]
    assert pending[0].id == outcome.pending_change_id
    assert "-before" in pending[0].patch
    assert "+after" in pending[0].patch
    assert (repo / "README.md").read_text(encoding="utf-8") == "before\n"
    assert docker_state["runs"] == 1
    assert docker_state["execs"] == 1


def test_docker_sandbox_reuses_persistent_container(tmp_path, monkeypatch, reload_for_data_dir):
    storage, _tool_context, _edits, _ledger, sandbox_runtime, _developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("before\n", encoding="utf-8")
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker")
    workspace = storage.get_workspace(workspace.id)

    monkeypatch.setattr(
        sandbox_runtime,
        "detect_container_runtime",
        lambda: sandbox_runtime.SandboxProbe(True, binary="docker", version="Docker version test"),
    )
    docker_state = {"exists": False, "shadow": "", "runs": 0, "execs": 0}

    def fake_run(args, **_kwargs):
        if args[:3] == ["docker", "inspect", "-f"] and "{{.HostConfig.NetworkMode}}" in args:
            return SimpleNamespace(returncode=0 if docker_state["exists"] else 1, stdout="none\n" if docker_state["exists"] else "", stderr="")
        if args[:2] == ["docker", "inspect"]:
            return SimpleNamespace(returncode=0 if docker_state["exists"] else 1, stdout="true\n" if docker_state["exists"] else "", stderr="")
        if args[:2] == ["docker", "run"]:
            docker_state["shadow"] = args[args.index("-v") + 1].split(":/workspace", 1)[0]
            docker_state["exists"] = True
            docker_state["runs"] += 1
            return SimpleNamespace(returncode=0, stdout="container\n", stderr="")
        if args[:2] == ["docker", "exec"]:
            docker_state["execs"] += 1
            return SimpleNamespace(returncode=0, stdout=f"run {docker_state['execs']}\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fake_run)

    first = sandbox_runtime.run_docker_sandbox_command(workspace, "echo one", thread_id="thread")
    second = sandbox_runtime.run_docker_sandbox_command(workspace, "echo two", thread_id="thread")

    assert first.returncode == 0
    assert second.returncode == 0
    assert docker_state["runs"] == 1
    assert docker_state["execs"] == 2


def test_import_sandbox_changes_applies_patch_to_host_workspace(tmp_path, monkeypatch, reload_for_data_dir, begin_turn):
    storage, tool_context, _edits, _ledger, sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("before\n", encoding="utf-8")
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker")
    storage.set_workspace_approval_mode(workspace.id, "full")
    workspace = storage.get_workspace(workspace.id)
    thread_id = storage.ensure_workspace_thread(workspace.id)
    begin_turn(thread_id)

    monkeypatch.setattr(
        sandbox_runtime,
        "detect_container_runtime",
        lambda: sandbox_runtime.SandboxProbe(True, binary="docker", version="Docker version test"),
    )

    real_subprocess_run = subprocess.run

    docker_state = {"exists": False, "shadow": ""}

    def fake_run(args, **kwargs):
        if args[:2] == ["git", "apply"]:
            return real_subprocess_run(args, **kwargs)
        if args[:2] == ["docker", "inspect"]:
            return SimpleNamespace(returncode=0 if docker_state["exists"] else 1, stdout="true\n" if docker_state["exists"] else "", stderr="")
        if args[:2] == ["docker", "run"]:
            mount_arg = args[args.index("-v") + 1]
            docker_state["shadow"] = mount_arg.split(":/workspace", 1)[0]
            docker_state["exists"] = True
            return SimpleNamespace(returncode=0, stdout="container\n", stderr="")
        if args[:2] == ["docker", "exec"]:
            (pathlib.Path(docker_state["shadow"]) / "README.md").write_text("after\n", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fake_run)
    outcome = sandbox_runtime.run_docker_sandbox_command(workspace, "python edit.py", thread_id=thread_id)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        result = developer_tool._import_sandbox_changes(outcome.pending_change_id, "Import sandbox README edit")
    finally:
        tool_context.reset_context(tokens)

    assert "Imported container change" in result
    assert (repo / "README.md").read_text(encoding="utf-8") == "after\n"
    assert sandbox_runtime.get_pending_change(outcome.pending_change_id).imported is True


def _two_sandbox_changes(tmp_path, monkeypatch, reload_for_data_dir, begin_turn, approval_mode):
    """A Docker workspace whose sandbox made two changes to README.md, the second building on the first."""
    storage, tool_context, _edits, _ledger, sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("before\n", encoding="utf-8")
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker")
    storage.set_workspace_approval_mode(workspace.id, approval_mode)
    workspace = storage.get_workspace(workspace.id)
    thread_id = storage.ensure_workspace_thread(workspace.id)
    begin_turn(thread_id)
    monkeypatch.setattr(sandbox_runtime, "detect_container_runtime",
                        lambda: sandbox_runtime.SandboxProbe(True, binary="docker", version="Docker version test"))
    real_subprocess_run = subprocess.run
    docker = {"exists": False, "shadow": "", "writes": ["after\n", "after\nand more\n"]}

    def fake_run(args, **kwargs):
        if args[:2] == ["git", "apply"]:
            return real_subprocess_run(args, **kwargs)
        if args[:2] == ["docker", "inspect"]:
            return SimpleNamespace(returncode=0 if docker["exists"] else 1, stdout="true\n" if docker["exists"] else "",
                                   stderr="")
        if args[:2] == ["docker", "run"]:
            docker["shadow"] = args[args.index("-v") + 1].split(":/workspace", 1)[0]
            docker["exists"] = True
            return SimpleNamespace(returncode=0, stdout="container\n", stderr="")
        if args[:2] == ["docker", "exec"]:
            (pathlib.Path(docker["shadow"]) / "README.md").write_text(docker["writes"].pop(0), encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fake_run)
    first = sandbox_runtime.run_docker_sandbox_command(workspace, "python step1.py", thread_id=thread_id)
    second = sandbox_runtime.run_docker_sandbox_command(workspace, "python step2.py", thread_id=thread_id)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    return repo, sandbox_runtime, developer_tool, first, second, lambda: tool_context.reset_context(tokens)


def test_importing_the_newest_sandbox_change_brings_in_the_earlier_ones_first(tmp_path, monkeypatch,
                                                                               reload_for_data_dir, begin_turn):
    """B303: sandbox changes build on each other; importing the latest no longer fails with a git error."""
    repo, sandbox_runtime, developer_tool, first, second, reset = _two_sandbox_changes(
        tmp_path, monkeypatch, reload_for_data_dir, begin_turn, "full")
    try:
        result = developer_tool._import_sandbox_changes(second.pending_change_id, "Import the latest change")
    finally:
        reset()

    assert (repo / "README.md").read_text(encoding="utf-8") == "after\nand more\n"
    assert result.index(first.pending_change_id) < result.index(second.pending_change_id)
    assert all(sandbox_runtime.get_pending_change(change).imported
               for change in (first.pending_change_id, second.pending_change_id))


def test_one_approval_applies_every_pending_sandbox_change(tmp_path, monkeypatch, reload_for_data_dir, begin_turn):
    """F21: importing the oldest change asks once and applies all of them; later calls ask nothing."""
    repo, sandbox_runtime, developer_tool, first, second, reset = _two_sandbox_changes(
        tmp_path, monkeypatch, reload_for_data_dir, begin_turn, "approve")
    approvals = []
    monkeypatch.setattr(developer_tool, "interrupt", lambda request: approvals.append(request) or True)
    try:
        developer_tool._import_sandbox_changes(first.pending_change_id)
        again = developer_tool._import_sandbox_changes(second.pending_change_id)
    finally:
        reset()

    assert [request["label"] for request in approvals] == ["Apply these changes"]
    assert approvals[0]["args"]["changes"] == 2
    assert (repo / "README.md").read_text(encoding="utf-8") == "after\nand more\n"
    assert again == f"Container change {second.pending_change_id} was already imported."


def test_an_agent_branch_switch_makes_the_workspace_card_read_the_folder_again(tmp_path, monkeypatch,
                                                                                reload_for_data_dir, begin_turn):
    """B302: the card kept "main · 0 changed" after the agent created a branch."""
    storage, tool_context, _edits, _ledger, _sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    from row_bot.developer import inspector_snapshot

    repo = tmp_path / "repo"
    _init_repo(repo)
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_approval_mode(workspace.id, "full")
    thread_id = storage.ensure_workspace_thread(workspace.id)
    begin_turn(thread_id)
    monkeypatch.setattr(inspector_snapshot, "_changes", {})
    cards = [SimpleNamespace(workspace_id=workspace.id, changes_seen=0),  # this chat's card and its parent's
             SimpleNamespace(workspace_id="other", changes_seen=0)]
    assert all(inspector_snapshot.snapshot_is_current(card) for card in cards)
    branch_tool = next(tool for tool in developer_tool.DeveloperTool().as_langchain_tools()
                       if tool.name == "developer_create_branch")
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        branch_tool.invoke({"branch_name": "fix/1-csv-quoted-fields"})
    finally:
        tool_context.reset_context(tokens)

    # The folder's cards read it again; another folder's card keeps its snapshot.
    assert [inspector_snapshot.snapshot_is_current(card) for card in cards] == [False, True]


def test_a_git_step_in_a_folder_that_isnt_a_repository_says_so(tmp_path, reload_for_data_dir, begin_turn):
    """qwen's WP7 check: a branch asked for in a new code folder came back as 'exit status 128'."""
    storage, tool_context, _edits, _ledger, _sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    folder = tmp_path / "notes-app"
    folder.mkdir()
    (folder / "README.md").write_text("Notes app", encoding="utf-8")
    workspace = storage.add_or_update_local_workspace(str(folder))
    storage.set_workspace_approval_mode(workspace.id, "full")
    thread_id = storage.ensure_workspace_thread(workspace.id)
    begin_turn(thread_id)
    tools = {tool.name: tool for tool in developer_tool.DeveloperTool().as_langchain_tools()}
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        for name, args in (("developer_create_branch", {"branch_name": "readme-update"}),
                           ("developer_commit_changes", {"message": "Add README"})):
            with pytest.raises(Exception) as failed:  # the agent's tool error is its text
                tools[name].invoke(args)
            assert str(failed.value).startswith("This code folder isn't a Git repository yet")
    finally:
        tool_context.reset_context(tokens)

    assert not (folder / ".git").exists()


def test_a_git_step_that_fails_says_what_git_said(tmp_path):
    from row_bot.developer import git as dev_git

    repo = tmp_path / "repo"
    _init_repo(repo)

    assert str(dev_git.GitError(1, ["git", "-C", ".", "add"], "", "warning: LF will be replaced\nfatal: no room")) == (
        "git add failed: fatal: no room")
    with pytest.raises(dev_git.GitError, match="^git switch failed: fatal: invalid reference: no-such-branch"):
        dev_git.switch_branch(str(repo), "no-such-branch")


_DATES = "line one\nline two\nline three\nline four\nline five\nline six\nline seven\n"


def _change_made_before_the_first_was_imported(tmp_path, monkeypatch, reload_for_data_dir, begin_turn, second):
    """B334: change A fixes line two; the sandbox is then rebuilt from the code folder while A still waits,
    and change B is made there. So B was made before A was imported, not on top of it."""
    storage, tool_context, _edits, _ledger, sandbox_runtime, developer_tool = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "dates.txt").write_text(_DATES, encoding="utf-8", newline="\n")
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_execution_settings(workspace.id, execution_mode="docker")
    storage.set_workspace_approval_mode(workspace.id, "full")
    workspace = storage.get_workspace(workspace.id)
    thread_id = storage.ensure_workspace_thread(workspace.id)
    begin_turn(thread_id)
    monkeypatch.setattr(sandbox_runtime, "detect_container_runtime",
                        lambda: sandbox_runtime.SandboxProbe(True, binary="docker", version="Docker version test"))
    real_subprocess_run = subprocess.run
    docker = {"exists": False, "shadow": "", "writes": [_DATES.replace("line two", "line TWO fixed"), second]}

    def fake_run(args, **kwargs):
        if args[:1] == ["git"]:
            return real_subprocess_run(args, **kwargs)
        if args[:2] == ["docker", "inspect"]:
            return SimpleNamespace(returncode=0 if docker["exists"] else 1, stdout="true\n" if docker["exists"] else "",
                                   stderr="")
        if args[:2] == ["docker", "rm"]:
            docker["exists"] = False
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if args[:2] == ["docker", "run"]:
            docker["shadow"] = args[args.index("-v") + 1].split(":/workspace", 1)[0]
            docker["exists"] = True
            return SimpleNamespace(returncode=0, stdout="container\n", stderr="")
        if args[:2] == ["docker", "exec"]:
            pathlib.Path(docker["shadow"], "dates.txt").write_text(docker["writes"].pop(0), encoding="utf-8",
                                                                  newline="\n")
            return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(sandbox_runtime.subprocess, "run", fake_run)
    first = sandbox_runtime.run_docker_sandbox_command(workspace, "python fix.py", thread_id=thread_id)
    sandbox_runtime.ensure_docker_sandbox(workspace, rebuild=True)
    later = sandbox_runtime.run_docker_sandbox_command(workspace, "python tidy.py", thread_id=thread_id)
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    shadow = pathlib.Path(docker["shadow"], "dates.txt")
    return (repo, workspace, thread_id, sandbox_runtime, developer_tool, first, later, shadow, docker,
            lambda: tool_context.reset_context(tokens))


def test_a_later_sandbox_change_is_carried_over_onto_the_imported_one(tmp_path, monkeypatch, reload_for_data_dir, begin_turn):
    """B334: B's lines don't overlap A's, so it goes in on top of A instead of failing."""
    repo, workspace, thread_id, sandbox_runtime, developer_tool, first, later, _shadow, _docker, reset = (
        _change_made_before_the_first_was_imported(
            tmp_path, monkeypatch, reload_for_data_dir, begin_turn, _DATES.replace("line four", "line FOUR")))
    try:
        result = developer_tool._import_sandbox_changes()
    finally:
        reset()

    assert (repo / "dates.txt").read_text(encoding="utf-8") == (
        _DATES.replace("line two", "line TWO fixed").replace("line four", "line FOUR"))
    assert "carried over" in result
    assert all(sandbox_runtime.get_pending_change(change.pending_change_id).imported for change in (first, later))
    assert sandbox_runtime.list_pending_changes(workspace_id=workspace.id, thread_id=thread_id) == []


def test_a_later_sandbox_change_that_can_t_be_carried_over_is_set_aside_and_said(tmp_path, monkeypatch,
                                                                                  reload_for_data_dir, begin_turn):
    """B334: an overlapping change is never left waiting: it is set aside, the sandbox agrees with the code
    folder again, the agent is told to make it again, and making it again goes in."""
    repo, workspace, thread_id, sandbox_runtime, developer_tool, first, later, shadow, docker, reset = (
        _change_made_before_the_first_was_imported(
            tmp_path, monkeypatch, reload_for_data_dir, begin_turn, _DATES.replace("line two", " line two")))
    fixed = _DATES.replace("line two", "line TWO fixed")
    try:
        result = developer_tool._import_sandbox_changes()
        assert (repo / "dates.txt").read_text(encoding="utf-8") == fixed
        assert sandbox_runtime.get_pending_change(first.pending_change_id).imported
        aside = sandbox_runtime.get_pending_change(later.pending_change_id)
        assert not aside.imported and aside.set_aside
        assert sandbox_runtime.list_pending_changes(workspace_id=workspace.id, thread_id=thread_id) == []
        assert f"Set aside, not imported: container change {later.pending_change_id} (dates.txt)" in result
        assert "Make the change again" in result
        # The sandbox's copy matches the code folder again, so the change can be made afresh.
        assert shadow.read_text(encoding="utf-8") == fixed
        assert "set aside" in developer_tool._import_sandbox_changes(later.pending_change_id)

        docker["writes"].append(fixed.replace("line three", "line THREE"))
        again = sandbox_runtime.run_docker_sandbox_command(workspace, "python tidy.py", thread_id=thread_id)
        developer_tool._import_sandbox_changes(again.pending_change_id)
    finally:
        reset()

    assert (repo / "dates.txt").read_text(encoding="utf-8") == fixed.replace("line three", "line THREE")


def test_a_patch_dry_run_leaves_every_file_in_the_folder_as_it_was(tmp_path, monkeypatch, reload_for_data_dir):
    """Security (tools audit WP7): apply_patch now carries the old preview as its dry run. A dry run writes
    nothing: every file in the folder, .git included, keeps its bytes and modification time, and no change set is
    recorded. The same patch then applies, so the check ran on a patch that would change the file."""
    import os

    storage, tool_context, _edits, change_ledger, _sandbox_runtime, developer_tool = _fresh_modules(
        tmp_path, reload_for_data_dir)
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("Hello\n", encoding="utf-8")
    for path in repo.rglob("*"):  # a fixed time in the past, so any write shows
        if path.is_file():
            os.utime(path, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    workspace = storage.add_or_update_local_workspace(str(repo))
    storage.set_workspace_approval_mode(workspace.id, "full")
    thread_id = storage.ensure_workspace_thread(workspace.id)

    def files() -> dict[str, tuple[bytes, int]]:
        return {str(path.relative_to(repo)): (path.read_bytes(), path.stat().st_mtime_ns)
                for path in sorted(repo.rglob("*")) if path.is_file()}

    patch = """diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -1 +1 @@
-Hello
+Hello Developer
"""
    tokens = tool_context.set_context(workspace_id=workspace.id, thread_id=thread_id)
    try:
        before = files()
        checked = developer_tool._apply_patch(patch, "Update README", dry_run=True)

        assert "README.md" in checked
        assert files() == before
        assert change_ledger.list_change_sets(workspace_id=workspace.id, thread_id=thread_id) == []

        assert "Applied patch as change set" in developer_tool._apply_patch(patch, "Update README")
        assert (repo / "README.md").read_text(encoding="utf-8") == "Hello Developer\n"
    finally:
        tool_context.reset_context(tokens)
