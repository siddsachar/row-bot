import importlib
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest


def _fresh_modules(tmp_path, reload_for_data_dir):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    tasks, threads, storage, *_rest, worktrees, _cleanup = reload_for_data_dir(
        data_dir,
        "row_bot.tasks",
        "row_bot.threads",
        "row_bot.developer.storage",
        "row_bot.developer.todos",
        "row_bot.developer.change_ledger",
        "row_bot.developer.sandbox_runtime",
        "row_bot.developer.inspector_snapshot",
        "row_bot.developer.worktrees",
        "row_bot.thread_cleanup",
    )

    return (
        tasks,
        threads,
        storage,
        worktrees,
    )


def _run_git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def _git_out(repo, *args) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _commit(repo, message="initial"):
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Row Bot Test",
            "-c",
            "user.email=row-bot-test@example.invalid",
            "commit",
            "-m",
            message,
        ],
        check=True,
        capture_output=True,
        text=True,
    )


def _create_repo(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git is required for local worktree allocation")
    # Beside the test's own folder, under a short name: Git refuses a worktree whose admin path passes
    # Windows' length limit ("'$GIT_DIR' too big"), and the test's folder name alone is 30 characters.
    repo = tmp_path.parent / f"r{uuid.uuid4().hex[:6]}" / "repo"
    repo.mkdir(parents=True)
    _run_git(repo, "init")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    (repo / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    _run_git(repo, "add", "README.md", ".gitignore")
    _commit(repo)
    return repo


@pytest.mark.slow
def test_thread_worktree_creates_hidden_workspace_and_preserves_metadata(tmp_path, monkeypatch, reload_for_data_dir):
    _tasks, threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = _create_repo(tmp_path)

    parent = storage.add_or_update_local_workspace(str(repo))
    thread_id = threads.create_thread(
        "Developer thread",
        thread_type="code",
        developer_workspace_id=parent.id,
        project_workspace_id=parent.id,
    )
    allocated = worktrees.allocate_worktree(
        "thread",
        thread_id,
        parent.id,
        objective="Review local change",
        seed_mode="last_commit",
    )

    worktree_path = Path(allocated["worktree_path"])
    assert worktree_path.parent == (repo.parent / ".row-bot-worktrees" / parent.id).resolve()
    assert len(worktree_path.name) <= 30  # Short: the branch's name holds the whole id.
    assert allocated["branch_name"].startswith(f"row-bot/thread-{thread_id}-")
    assert allocated["owner_kind"] == "thread"
    assert allocated["owner_id"] == thread_id
    assert allocated["status"] == "active"
    assert allocated["project_workspace_id"] == parent.id
    assert allocated["worktree_path"] == str(worktree_path.resolve())
    assert allocated["cleanup_state"] == "preserve"
    assert allocated["metadata_json"]["source_dirty"] is False
    assert allocated["base_commit"]
    assert worktree_path.exists()
    child = storage.get_workspace(allocated["worktree_workspace_id"])
    assert child is not None
    assert child.hidden is True
    assert child.approval_mode == parent.approval_mode

    summary = worktrees.worktree_diff_summary("thread", thread_id)
    assert summary["ok"] is True
    assert summary["worktree"]["owner_id"] == thread_id

    preserved = worktrees.mark_worktree_preserved("thread", thread_id, reason="test complete")
    assert preserved["status"] == "preserved"
    assert worktree_path.exists()


@pytest.mark.slow
def test_thread_deletion_removes_clean_worktree_but_retains_branch_and_repository(tmp_path, monkeypatch, reload_for_data_dir):
    _tasks, threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    from row_bot.thread_cleanup import delete_thread

    repo = _create_repo(tmp_path)
    parent = storage.add_or_update_local_workspace(str(repo))
    thread_id = threads.create_thread(
        "Clean worktree",
        thread_type="code",
        developer_workspace_id=parent.id,
        project_workspace_id=parent.id,
    )
    allocated = worktrees.allocate_worktree(
        "thread",
        thread_id,
        parent.id,
        objective="Clean branch",
        seed_mode="last_commit",
    )
    assert allocated["status"] == "active", allocated.get("error")  # A failed one has no folder: never write beside the checkout.
    worktree_path = Path(allocated["worktree_path"])
    branch_name = allocated["branch_name"]

    result = delete_thread(thread_id)

    assert result.retained_worktree_path == ""
    assert repo.exists()
    assert not worktree_path.exists()
    assert worktrees.get_worktree_for_thread(thread_id) is None
    assert storage.get_workspace(allocated["worktree_workspace_id"]) is None
    assert _git_out(repo, "branch", "--list", branch_name).strip()


def test_thread_deletion_keeps_a_worktree_whose_commits_no_other_branch_has(tmp_path, monkeypatch, reload_for_data_dir):
    _tasks, threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    from row_bot.thread_cleanup import delete_thread

    repo = _create_repo(tmp_path)
    parent = storage.add_or_update_local_workspace(str(repo))

    def deleted_after_a_commit(*, merged: bool):
        thread_id = threads.create_thread(f"Merged {merged}", thread_type="code", developer_workspace_id=parent.id,
                                          project_workspace_id=parent.id)
        allocated = worktrees.allocate_worktree("thread", thread_id, parent.id, seed_mode="last_commit")
        assert allocated["status"] == "active", allocated.get("error")
        folder = Path(allocated["worktree_path"])
        (folder / f"{merged}.md").write_text("The work", encoding="utf-8")
        _run_git(folder, "add", ".")
        _commit(folder)
        if merged:
            _run_git(repo, "merge", allocated["branch_name"])
        return folder, delete_thread(thread_id)

    folder, result = deleted_after_a_commit(merged=False)
    assert folder.exists() and result.retained_worktree_path == str(folder)
    assert result.warnings == ("A Developer worktree with commits not merged yet was kept.",)

    folder, result = deleted_after_a_commit(merged=True)
    assert not folder.exists() and result.retained_worktree_path == "" and result.warnings == ()


@pytest.mark.slow
def test_child_delete_captures_owned_allocation_before_purging_run(tmp_path, monkeypatch, reload_for_data_dir):
    _tasks, threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    _profiles, runs = reload_for_data_dir(None, "row_bot.agent_profiles", "row_bot.agent_runs")
    from row_bot.developer.state import DeveloperWorkspace
    from row_bot.thread_cleanup import delete_thread

    project = tmp_path / "synthetic-project"
    project.mkdir()
    sentinel = project / "retained.txt"
    sentinel.write_text("Synthetic project remains", encoding="utf-8")
    # An already absent owned path needs only metadata reconciliation, no Git.
    allocated_path = tmp_path / ".row-bot-worktrees" / "absent-child"
    storage.save_workspace(DeveloperWorkspace(id="owned-child", name="Owned child", path=str(allocated_path)))
    parent = threads.create_thread("Parent owning the child run")
    child = threads.create_thread("Completed child", thread_type="agent_child",
                                  developer_workspace_id="owned-child")
    run = runs.create_agent_run(run_id="owned-child-run", parent_thread_id=parent,
                               thread_id=child, status="completed")
    worktrees._insert_or_update(row_id="owned-allocation", owner_kind="agent_run", owner_id=run["id"],
                               project_workspace_id="synthetic-project", project_path=str(project),
                               worktree_workspace_id="owned-child", worktree_path=str(allocated_path),
                               status="active")
    monkeypatch.setattr(worktrees, "worktree_diff_summary", lambda *args, **kwargs: {"ok": True, "dirty": False})
    monkeypatch.setattr(worktrees.subprocess, "run", lambda *args, **kwargs: pytest.fail("No Git operation needed"))

    result = delete_thread(parent)

    assert result.deleted
    assert not threads._thread_exists(child)
    assert runs.get_agent_run(run["id"]) is None
    assert worktrees.get_worktree("agent_run", run["id"]) is None
    assert storage.get_workspace("owned-child") is None
    assert sentinel.read_text(encoding="utf-8") == "Synthetic project remains"


@pytest.mark.slow
def test_thread_deletion_preserves_dirty_worktree_and_exposes_recovery_workspace(tmp_path, monkeypatch, reload_for_data_dir):
    _tasks, threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    from row_bot.thread_cleanup import delete_thread

    repo = _create_repo(tmp_path)
    parent = storage.add_or_update_local_workspace(str(repo))
    thread_id = threads.create_thread(
        "Dirty worktree",
        thread_type="code",
        developer_workspace_id=parent.id,
        project_workspace_id=parent.id,
    )
    allocated = worktrees.allocate_worktree(
        "thread",
        thread_id,
        parent.id,
        objective="Dirty branch",
        seed_mode="last_commit",
    )
    assert allocated["status"] == "active", allocated.get("error")  # A failed one has no folder: never write beside the checkout.
    worktree_path = Path(allocated["worktree_path"])
    (worktree_path / "recovery.txt").write_text("unimported work\n", encoding="utf-8")

    result = delete_thread(thread_id)

    assert result.retained_worktree_path == str(worktree_path)
    assert worktree_path.exists()
    assert worktrees.get_worktree_for_thread(thread_id)["status"] == "preserved"
    recovery = storage.get_workspace(allocated["worktree_workspace_id"])
    assert recovery is not None
    assert recovery.hidden is False
    assert recovery.default_thread_id == ""


def test_thread_deletion_preserves_clean_worktree_with_unimported_sandbox_changes(tmp_path, monkeypatch, reload_for_data_dir):
    _tasks, threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    from row_bot.thread_cleanup import delete_thread
    sandbox_runtime = importlib.import_module("row_bot.developer.sandbox_runtime")

    repo = _create_repo(tmp_path)
    parent = storage.add_or_update_local_workspace(str(repo))
    thread_id = threads.create_thread(
        "Sandbox worktree",
        thread_type="code",
        developer_workspace_id=parent.id,
        project_workspace_id=parent.id,
    )
    allocated = worktrees.allocate_worktree(
        "thread",
        thread_id,
        parent.id,
        objective="Sandbox branch",
        seed_mode="last_commit",
    )
    assert allocated["status"] == "active", allocated.get("error")  # A failed one has no folder: never write beside the checkout.
    worktree_path = Path(allocated["worktree_path"])
    pending = sandbox_runtime.SandboxPendingChange(
        id="pending-recovery",
        workspace_id=allocated["worktree_workspace_id"],
        thread_id=thread_id,
        command="edit",
        patch="diff --git a/a.txt b/a.txt\n",
        files=["a.txt"],
        created_at="2026-08-24T00:00:00",
    )
    sandbox_runtime._save_pending_payload({"changes": [pending.to_dict()]})

    result = delete_thread(thread_id)

    assert result.retained_sandbox is True
    assert result.retained_worktree_path == str(worktree_path)
    assert worktree_path.exists()
    assert sandbox_runtime.list_pending_changes(
        workspace_id=allocated["worktree_workspace_id"],
        thread_id=thread_id,
    )


@pytest.mark.slow
def test_dirty_current_changes_seed_into_worktree_without_mutating_parent(tmp_path, monkeypatch, reload_for_data_dir):
    _tasks, _threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = _create_repo(tmp_path)
    (repo / "README.md").write_text("staged\nunstaged\n", encoding="utf-8")
    _run_git(repo, "add", "README.md")
    (repo / "README.md").write_text("staged\nunstaged later\n", encoding="utf-8")
    (repo / "notes.md").write_text("untracked\n", encoding="utf-8")
    (repo / "ignored.txt").write_text("ignored\n", encoding="utf-8")

    parent = storage.add_or_update_local_workspace(str(repo))
    allocated = worktrees.allocate_worktree(
        "thread",
        "dirty-thread",
        parent.id,
        objective="Inspect dirty parent",
    )
    worktree_path = allocated["worktree_path"]

    assert allocated["status"] == "active"
    assert allocated["metadata_json"]["source_dirty"] is True
    assert allocated["metadata_json"]["seeded_from_current_changes"] is True
    assert allocated["metadata_json"]["seeded_staged_diff"] is True
    assert allocated["metadata_json"]["seeded_unstaged_diff"] is True
    assert allocated["metadata_json"]["seeded_untracked_files"] == ["notes.md"]
    assert (repo / "README.md").read_text(encoding="utf-8") == "staged\nunstaged later\n"
    assert (repo / "ignored.txt").exists()
    assert (repo / "notes.md").exists()
    assert (repo / ".git").exists()
    assert _git_out(repo, "status", "--porcelain").splitlines() == [
        "MM README.md",
        "?? notes.md",
    ]

    worktree = Path(worktree_path)
    assert (worktree / "README.md").read_text(encoding="utf-8") == "staged\nunstaged later\n"
    assert (worktree / "notes.md").read_text(encoding="utf-8") == "untracked\n"
    assert not (worktree / "ignored.txt").exists()
    worktree_status = _git_out(worktree, "status", "--porcelain").splitlines()
    assert "MM README.md" in worktree_status
    assert "?? notes.md" in worktree_status


@pytest.mark.slow
def test_child_worktree_derives_from_dirty_parent_worktree(tmp_path, monkeypatch, reload_for_data_dir):
    _tasks, _threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = _create_repo(tmp_path)
    parent = storage.add_or_update_local_workspace(str(repo))
    thread_wt = worktrees.allocate_worktree("thread", "parent-thread", parent.id, objective="Parent")
    parent_worktree = storage.get_workspace(thread_wt["worktree_workspace_id"])
    assert parent_worktree is not None

    parent_path = Path(parent_worktree.path)
    (parent_path / "README.md").write_text("dirty parent worktree\n", encoding="utf-8")
    (parent_path / "child-note.md").write_text("child seed\n", encoding="utf-8")
    child = worktrees.allocate_agent_worktree(
        "run-child",
        parent_worktree.id,
        objective="Child sees parent state",
        parent_thread_id="parent-thread",
    )
    assert child["status"] == "active", child.get("error")  # A failed one has no folder: never write beside the checkout.
    child_path = Path(child["worktree_path"])

    assert child["status"] == "active"
    assert child["project_workspace_id"] == parent.id
    assert child["metadata_json"]["source_workspace_id"] == parent_worktree.id
    assert child["metadata_json"]["parent_owner_kind"] == "thread"
    assert child["metadata_json"]["parent_owner_id"] == "parent-thread"
    assert (child_path / "README.md").read_text(encoding="utf-8") == "dirty parent worktree\n"
    assert (child_path / "child-note.md").read_text(encoding="utf-8") == "child seed\n"
    assert (repo / "README.md").read_text(encoding="utf-8") == "hello\n"


def test_allocate_worktree_requires_git_repo(tmp_path, monkeypatch, reload_for_data_dir):
    _tasks, _threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    folder = tmp_path / "plain"
    folder.mkdir()
    parent = storage.add_or_update_local_workspace(str(folder))

    with pytest.raises(ValueError, match="Worktree requires a git repository"):
        worktrees.allocate_agent_worktree("nogit", parent.id, objective="Try")


@pytest.mark.slow
def test_git_summary_distinguishes_nested_folder_from_repo_root(tmp_path, monkeypatch, reload_for_data_dir):
    _tasks, _threads, storage, _worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = _create_repo(tmp_path)
    nested = repo / "src" / "pkg"
    nested.mkdir(parents=True)
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))

    root_summary = storage.detect_git_summary(str(repo))
    nested_summary = storage.detect_git_summary(str(nested))
    plain_summary = storage.detect_git_summary(str(plain))

    assert root_summary["is_git"] is True
    assert root_summary["is_repo_root"] is True
    assert root_summary["repo_root"] == str(repo.resolve())
    assert nested_summary["is_git"] is True
    assert nested_summary["is_repo_root"] is False
    assert nested_summary["repo_root"] == str(repo.resolve())
    assert plain_summary["is_git"] is False
    assert plain_summary["is_repo_root"] is False
    assert plain_summary["repo_root"] == ""
    assert plain_summary["branch"] == ""
    assert plain_summary["error"] == ""


@pytest.mark.slow
def test_a_worktree_git_refuses_records_gits_reason(tmp_path, monkeypatch, reload_for_data_dir):
    _tasks, threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = _create_repo(tmp_path)
    parent = storage.add_or_update_local_workspace(str(repo))
    thread_id = threads.create_thread("Refused worktree", thread_type="code",
                                      developer_workspace_id=parent.id, project_workspace_id=parent.id)

    tries: list[str] = []

    def refuse(_source, _parent, branch, _folder=""):
        tries.append(branch)
        raise subprocess.CalledProcessError(128, ["git", "worktree", "add"],
                                            stderr="Preparing worktree (new branch 'x')\nfatal: could not lock config\n")

    monkeypatch.setattr(worktrees, "create_worktree", refuse)
    allocated = worktrees.allocate_worktree("thread", thread_id, parent.id, objective="Refused",
                                            seed_mode="last_commit")

    assert allocated["status"] == "failed"
    assert allocated["error"] == "Git said: could not lock config"  # Git's reason, not only the command it ran.
    assert len(tries) == 1  # Not a name in use: another name would only be refused again.


def _deep_repo(tmp_path, length: int):
    """A repository whose folder's path is *length* characters long."""
    if shutil.which("git") is None:
        pytest.skip("git is required for local worktree allocation")
    base = tmp_path.parent / f"d{uuid.uuid4().hex[:6]}"
    room = length - len(str(base)) - len("/repo")
    if room < 2:
        pytest.skip("the test's temporary folder is already too deep")
    parts = []
    while room > 1:
        parts.append("d" * min(40, room - 1))
        room -= len(parts[-1]) + 1
    repo = base.joinpath(*parts, "repo")
    repo.mkdir(parents=True)
    assert abs(len(str(repo)) - length) <= 1
    _run_git(repo, "init")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    _run_git(repo, "add", "README.md")
    _commit(repo)
    return repo


@pytest.mark.slow
@pytest.mark.platform
def test_a_chats_copy_of_a_repository_deep_in_folders_is_made(tmp_path, monkeypatch, reload_for_data_dir):
    """On Windows, Git refused the copy once its folder's name took the admin path past the length limit
    ("'$GIT_DIR' too big"): a repository 155 characters deep failed with the whole id in the folder's name."""
    _tasks, threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    repo = _deep_repo(tmp_path, 155)
    parent = storage.add_or_update_local_workspace(str(repo))
    thread_id = threads.create_thread("Footer", thread_type="code", developer_workspace_id=parent.id,
                                      project_workspace_id=parent.id)

    allocated = worktrees.allocate_worktree("thread", thread_id, parent.id, objective="Footer",
                                            seed_mode="last_commit")

    assert allocated["status"] == "active", allocated.get("error")
    assert (Path(allocated["worktree_path"]) / "README.md").exists()
    assert allocated["branch_name"] == f"row-bot/thread-{thread_id}-Footer"


@pytest.mark.slow
@pytest.mark.platform
def test_a_copy_git_refuses_is_tried_once_and_leaves_no_branch(tmp_path, monkeypatch, reload_for_data_dir):
    _tasks, threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    import sys

    if sys.platform != "win32":  # Git's own limit there, which core.longpaths doesn't lift.
        pytest.skip("only Windows limits the path's length")
    repo = _deep_repo(tmp_path, 200)
    parent = storage.add_or_update_local_workspace(str(repo))
    thread_id = threads.create_thread("Too deep", thread_type="code", developer_workspace_id=parent.id,
                                      project_workspace_id=parent.id)

    allocated = worktrees.allocate_worktree("thread", thread_id, parent.id, objective="Footer",
                                            seed_mode="last_commit")

    assert allocated["status"] == "failed"
    assert allocated["error"].startswith("its folder's path is too long for Windows (Git said: ")
    assert _git_out(repo, "branch", "--list", "row-bot/*").strip() == ""  # The try's branch was deleted.
    assert _git_out(repo, "worktree", "list").count("\n") == 1


@pytest.mark.slow
def test_a_copy_made_under_the_old_long_name_still_opens_and_cleans_up(tmp_path, monkeypatch, reload_for_data_dir):
    """Copies made before 5.6 have the branch's whole name as their folder: they are found by the path stored
    with them, never by recomputing a name."""
    _tasks, threads, storage, worktrees = _fresh_modules(tmp_path, reload_for_data_dir)
    from row_bot.thread_cleanup import delete_thread

    repo = _create_repo(tmp_path)
    parent = storage.add_or_update_local_workspace(str(repo))
    thread_id = threads.create_thread("Old copy", thread_type="code", developer_workspace_id=parent.id,
                                      project_workspace_id=parent.id)
    with monkeypatch.context() as before_5_6:
        before_5_6.setattr(worktrees, "_folder_name", lambda kind, owner, slug: f"row-bot-{kind}-{owner}-{slug}")
        allocated = worktrees.allocate_worktree("thread", thread_id, parent.id, objective="Old",
                                                seed_mode="last_commit")
    folder = Path(allocated["worktree_path"])
    assert allocated["status"] == "active", allocated.get("error")
    assert folder.name == f"row-bot-thread-{thread_id}-Old"

    assert worktrees.get_worktree_for_thread(thread_id)["worktree_path"] == str(folder)
    assert worktrees.worktree_diff_summary("thread", thread_id)["ok"] is True
    result = delete_thread(thread_id)

    assert result.retained_worktree_path == "" and not folder.exists()
    assert worktrees.get_worktree_for_thread(thread_id) is None
