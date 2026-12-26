"""Git that Row-Bot starts takes no folder of ordinary files for a repository by itself, edits count their paths from
the code folder, and a container command's links are never followed out of its copy."""

from __future__ import annotations

import pathlib
import subprocess
import sys
from types import SimpleNamespace

import pytest

from row_bot.developer import git_places
from tests.subsystem.developer.test_edits_and_git_folder import Studio, _new_file

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

LEVELS = {"approve": "Ask", "auto": "Auto", "allow_all": "Auto, by its old name", "full": "Hands-off"}
LEFT_ALONE = "cannot use bare repository"
TOO_OLD = "too old to leave them alone"


@pytest.fixture
def folder(tmp_path, monkeypatch, reload_for_data_dir):
    here = Studio(tmp_path, monkeypatch, reload_for_data_dir)
    yield here
    here.context.reset_context(here.tokens)


def files_like_git_s(folder: pathlib.Path) -> pathlib.Path:
    """Ordinary files under the names Git uses in its own folder."""
    for name, text in (("HEAD", "ref: refs/heads/main\n"), ("objects/a.txt", "a\n"), ("refs/a.txt", "a\n"),
                       ("config", "[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tworktree = ..\n")):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
    return folder


def link(link: pathlib.Path, target: pathlib.Path) -> None:
    if sys.platform == "win32":  # A junction needs no special rights.
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


class Shell:
    """The shell tool in a folder of its own, at an approval level: who was asked, and what Git found."""

    def __init__(self, folder: pathlib.Path, monkeypatch, level: str, *, reviewer: str = "approve") -> None:
        from row_bot import approval_review
        from row_bot.approval_policy import normalize_approval_mode
        from row_bot.tools import shell_tool

        self.cards, self.reviews = [], []
        monkeypatch.setattr("row_bot.tools.approval_gate.current_approval_mode", lambda: normalize_approval_mode(level))
        monkeypatch.setattr("langgraph.types.interrupt", lambda card: self.cards.append(card) or self.answer)
        monkeypatch.setattr(approval_review, "review", lambda payload, **said: self.reviews.append(said["risks"])
                            or approval_review.ReviewVerdict(reviewer, "fixture"))
        self.answer = False
        self.tool = shell_tool.ShellTool()
        session = shell_tool.ShellSession(str(folder))
        monkeypatch.setattr(self.tool, "_session_for", lambda _config: ("chat", "chat", session))
        monkeypatch.setattr(self.tool, "_workspace_root_for", lambda _config: str(folder))

    def run(self, command: str) -> str:
        return str(self.tool.execute(command))


@pytest.fixture
def old_git(monkeypatch):
    """A Git from before 2.38: it doesn't know the setting, so only what Row-Bot checks itself counts."""
    monkeypatch.setattr(git_places, "only_named_repositories", lambda _base=None: {})
    monkeypatch.setattr(git_places, "_git_knows_the_setting", lambda _program: False)


# ── A folder that only looks like a repository ───────────────────────────────

@pytest.mark.parametrize("command", ["git status", "git log", "cd notes\ngit status", "cd ./notes\n\ngit diff",
                                     "git status --short | Select-Object -First 5"])
def test_the_person_decides_whether_git_reads_such_a_folder(tmp_path, monkeypatch, command):
    notes = files_like_git_s(tmp_path / "ws" / "notes")
    shell = Shell(notes.parent if command.startswith("cd") else notes, monkeypatch, "approve")

    said = shell.run(command)

    [card] = shell.cards
    assert "look like a Git repository" in card["description"]
    assert "[Exit code" not in said


def test_a_yes_from_the_person_lets_git_read_it(tmp_path, monkeypatch):
    shell = Shell(files_like_git_s(tmp_path / "ws" / "notes"), monkeypatch, "approve")
    shell.answer = True

    assert "[Exit code: 0" in shell.run("git rev-parse --git-dir")


@pytest.mark.parametrize("level", ["auto", "allow_all", "full"])
@pytest.mark.parametrize("version", ["this Git", "an older Git"])
def test_no_other_yes_does(tmp_path, monkeypatch, request, level, version):
    """Auto's reviewer and Hands-off let the command run, and Git leaves the folder alone; one too old to be told
    that isn't started."""
    if version == "an older Git":
        request.getfixturevalue("old_git")
    notes = files_like_git_s(tmp_path / "ws" / "notes")
    shell = Shell(notes, monkeypatch, level)

    said = shell.run("git status")

    assert not shell.cards
    assert bool(shell.reviews) == (level != "full")
    assert all(any("pass for a repository" in risk for risk in risks) for risks in shell.reviews)
    assert (TOO_OLD if version == "an older Git" else LEFT_ALONE) in said
    assert ("[Exit code" in said) == (version != "an older Git")


def test_block_refuses_it(tmp_path, monkeypatch):
    shell = Shell(files_like_git_s(tmp_path / "ws" / "notes"), monkeypatch, "block")

    assert "BLOCKED" in shell.run("git status")
    assert not shell.cards


@pytest.mark.parametrize("kind", ["--bare", "--separate-git-dir"])
def test_a_repository_the_person_made_works_once_they_approve(tmp_path, monkeypatch, kind):
    history = tmp_path / "ws" / "history"
    subprocess.run(["git", "init", "--quiet", *(["--bare", str(history)] if kind == "--bare" else
                    [f"--separate-git-dir={history}", str(tmp_path / "ws" / "files")])], check=True, capture_output=True)
    shell = Shell(history, monkeypatch, "approve")
    shell.answer = True

    assert "[Exit code: 0" in shell.run("git branch --list")
    assert len(shell.cards) == 1
    if kind != "--bare":  # Its working folder names it, so nothing is unclear there.
        shell.tool._session_for(None)[2].cwd = str(tmp_path / "ws" / "files")
        assert "On branch" in shell.run("git status")
        assert len(shell.cards) == 1


def test_what_cant_be_read_asks(tmp_path, monkeypatch):
    (tmp_path / "ws").mkdir()
    real = pathlib.Path.lstat

    def lstat(path):
        if path == tmp_path / "ws" / "HEAD":
            raise PermissionError(13, "fixture")
        return real(path)
    monkeypatch.setattr(pathlib.Path, "lstat", lstat)
    shell = Shell(tmp_path / "ws", monkeypatch, "approve")

    shell.run("git status")
    assert len(shell.cards) == 1


def test_the_look_upwards_starts_nothing(tmp_path, monkeypatch):
    (tmp_path / "a" / "b").mkdir(parents=True)
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_k: pytest.fail("a program was started"))
    monkeypatch.setattr(pathlib.Path, "iterdir", lambda _path: pytest.fail("a folder was listed"))

    git_places.finds_a_lookalike(tmp_path / "a" / "b")


@pytest.mark.parametrize("level", LEVELS)
def test_an_ordinary_folder_asks_nothing(tmp_path, monkeypatch, level):
    repo = tmp_path / "ws" / "repo"
    (repo / "app").mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True, capture_output=True)
    (repo / "app" / "new.txt").write_text("text\n", encoding="utf-8")
    shell = Shell(repo.parent, monkeypatch, level)

    assert "[Exit code: 0" in shell.run("cd repo")
    assert "app/" in shell.run("git status --short")
    assert "On branch" in shell.run("cd app\ngit status")
    assert not shell.cards and not shell.reviews


def test_a_workspace_without_a_repository_asks_nothing(tmp_path, monkeypatch):
    (tmp_path / "ws").mkdir()
    shell = Shell(tmp_path / "ws", monkeypatch, "approve")

    shell.run("git status")
    assert not shell.cards


def test_a_background_command_is_judged_the_same(tmp_path, monkeypatch):
    notes = files_like_git_s(tmp_path / "ws" / "notes")
    shell = Shell(notes.parent, monkeypatch, "approve")

    shell.tool.start_process("git status", folder="notes")
    assert len(shell.cards) == 1

    (notes.parent / "plain").mkdir()
    shell.tool.start_process("git status", folder="plain", env={"GIT_DIR": "tree"})
    assert len(shell.cards) == 2


@pytest.mark.parametrize("level", LEVELS)
def test_a_developer_command_is_judged_the_same(folder, monkeypatch, level):
    from row_bot import approval_review

    files_like_git_s(folder.repo / "notes")
    other = folder.storage.add_or_update_local_workspace(str(folder.repo / "notes"))
    cards, reviews = [], []
    monkeypatch.setattr(folder.tool, "interrupt", lambda card: cards.append(card) or True)
    monkeypatch.setattr(approval_review, "review", lambda payload, **_said: reviews.append(payload)
                        or approval_review.ReviewVerdict("approve", "fixture"))
    folder.level(level)
    tokens = folder.context.set_context(workspace_id=other.id, thread_id=folder.thread_id)
    try:
        said = folder.tool._run_command("git status")
    finally:
        folder.context.reset_context(tokens)

    assert (len(cards), len(reviews)) == {"approve": (1, 0), "full": (0, 0)}.get(level, (0, 1))
    assert (LEFT_ALONE in said) == (level != "approve"), said


def test_a_developer_command_isnt_started_with_an_older_git(folder, old_git):
    files_like_git_s(folder.repo / "notes")
    other = folder.storage.add_or_update_local_workspace(str(folder.repo / "notes"))

    result = folder.tool.run_workspace_shell_command(other.path, "git status", "full", workspace_id=other.id,
                                                     thread_id=folder.thread_id, confirmed=True, by_person=False)
    assert result.returncode is None and TOO_OLD in result.stderr


def test_a_developer_command_in_an_ordinary_folder_asks_nothing(folder):
    result = folder.tool.run_workspace_shell_command(
        folder.workspace.path, "git status", "approve", workspace_id=folder.workspace.id, thread_id=folder.thread_id)

    assert result.returncode == 0 and "readme.txt" in result.stdout


@pytest.mark.parametrize("version", ["this Git", "an older Git"])
def test_row_bot_s_own_git_calls_find_nothing_there(folder, request, version):
    if version == "an older Git":
        request.getfixturevalue("old_git")
    from row_bot.developer import git, review

    notes = files_like_git_s(folder.repo.parent / "elsewhere" / "notes")

    assert not git.get_git_status(str(notes)).is_git
    assert review.list_changed_files(str(notes)) == []
    assert git.get_git_status(str(folder.repo)).is_git
    assert [row.path for row in review.list_changed_files(str(folder.repo))] == ["readme.txt"]


def test_a_repository_s_own_folders_are_told_apart(tmp_path):
    subprocess.run(["git", "init", "--quiet", str(tmp_path / "repo")], check=True, capture_output=True)
    subprocess.run(["git", "init", "--quiet", "--bare", str(tmp_path / "history")], check=True, capture_output=True)
    (tmp_path / "repo" / "a" / "b").mkdir(parents=True)
    (tmp_path / "half" / "objects").mkdir(parents=True)
    (tmp_path / "half" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    files_like_git_s(tmp_path / "notes")
    (tmp_path / "notes" / "sub").mkdir()
    (tmp_path / "notes" / ".git").mkdir()  # An empty one is no repository, for Git either.

    assert not git_places.finds_a_lookalike(tmp_path / "repo")
    assert not git_places.finds_a_lookalike(tmp_path / "repo" / "a" / "b")
    assert not git_places.finds_a_lookalike(tmp_path / "half")
    files_like_git_s(tmp_path / "repo")  # Its own .git comes first, for Git too.
    assert not git_places.finds_a_lookalike(tmp_path / "repo" / "a")
    for asks in ("history", "notes", "notes/sub", "notes/objects"):
        assert git_places.finds_a_lookalike(tmp_path / asks), asks


def test_a_wait_stops_when_its_folder_becomes_one(tmp_path, monkeypatch):
    from row_bot import waits

    place = tmp_path / "ws"
    place.mkdir()
    spec = {"command": "git status", "text": "never there", "folder": str(place), "reads": True}
    assert waits._check_command("chat", spec).met is False

    files_like_git_s(place)
    stopped = waits._check_command("chat", spec)
    assert stopped.met and "Set it again" in stopped.words


# ── A code folder inside a bigger repository ─────────────────────────────────

@pytest.fixture
def inner(folder):
    """The code folder is ``repo/app``; the repository is ``repo``."""
    folder.root = folder.repo / "app"
    (folder.root / "here.txt").write_text("one\n", encoding="utf-8", newline="\n")
    folder.workspace = folder.storage.add_or_update_local_workspace(str(folder.root))
    folder.thread_id = folder.storage.ensure_workspace_thread(folder.workspace.id)
    outer = folder.context.set_context(workspace_id=folder.workspace.id, thread_id=folder.thread_id)
    yield folder
    folder.context.reset_context(outer)


def test_a_patch_s_paths_count_from_the_code_folder(inner):
    before = inner.files()

    inner.tool._apply_patch(_new_file("new.txt"))
    assert inner.files() == {**before, "new.txt": inner.files()["new.txt"]}
    [change] = inner.ledger.list_change_sets(workspace_id=inner.workspace.id)
    assert [item.path for item in change.files] == ["new.txt"]

    assert inner.edits.revert_change_set(inner.workspace.id, change.id)
    assert inner.files() == before


def test_a_patch_for_a_folder_of_the_same_name_lands_there(inner):
    inner.tool._apply_patch(_new_file("app/new.txt"))

    assert (inner.root / "app" / "new.txt").read_bytes().split() == [b"text"]
    assert not (inner.root / "new.txt").exists()


@pytest.mark.parametrize("header", ["", "diff --git a/here.txt b/here.txt\n"], ids=["plain", "from Git"])
def test_a_patch_changes_and_deletes_files_there(inner, header):
    inner.tool._apply_patch(header + "--- a/here.txt\n+++ b/here.txt\n@@ -1 +1 @@\n-one\n+two\n")
    assert (inner.root / "here.txt").read_bytes().split() == [b"two"]

    (inner.root / "here.txt").write_text("two\n", encoding="utf-8", newline="\n")
    inner.tool._apply_patch((header and header + "deleted file mode 100644\n")
                            + "--- a/here.txt\n+++ /dev/null\n@@ -1 +0,0 @@\n-two\n")
    assert not (inner.root / "here.txt").exists()


def test_the_check_looks_where_the_patch_lands(inner):
    link(inner.root / "link", inner.repo / ".git")
    before = {path: path.read_bytes() for path in (inner.repo / ".git").rglob("*") if path.is_file()}

    for path in ("link/note", "app/link/note"):
        inner.said(inner.tool._apply_patch, _new_file(path))

    assert {path: path.read_bytes() for path in (inner.repo / ".git").rglob("*") if path.is_file()} == before


def test_container_changes_come_in_there(inner):
    inner.container()
    inner.root = inner.repo / "app"
    inner.sandbox._record_pending_change(inner.workspace, inner.thread_id, "python fix.py",
                                         {"here.txt": "one\n", "new.txt": None},
                                         {"here.txt": "two\n", "new.txt": "text\n"})

    inner.tool._import_sandbox_changes()

    assert (inner.root / "here.txt").read_bytes().split() == [b"two"]
    assert (inner.root / "new.txt").read_bytes().split() == [b"text"]


def test_a_command_s_changes_there_are_kept_under_their_own_names(inner):
    subprocess.run(["git", "-C", str(inner.repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(inner.repo), "commit", "--quiet", "-m", "start"], check=True, capture_output=True)
    code = "import pathlib; pathlib.Path('here.txt').write_text('two'); pathlib.Path('../readme.txt').write_text('x')"

    result = inner.tool.run_workspace_shell_command(
        inner.workspace.path, f'& "{sys.executable}" -c "{code}"' if sys.platform == "win32"
        else f'"{sys.executable}" -c "{code}"', "approve", confirmed=True, workspace_id=inner.workspace.id, thread_id=inner.thread_id)

    assert result.changed_files == ["here.txt"], result.stderr
    [change] = inner.ledger.list_change_sets(workspace_id=inner.workspace.id)
    assert change.files[0].before_text == "one\n"


# ── A container command's links ──────────────────────────────────────────────

def test_a_command_s_links_out_of_the_copy_are_never_followed(folder, monkeypatch, tmp_path):
    folder.container()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "own.txt").write_text("the person's own words\n", encoding="utf-8")
    monkeypatch.setattr(folder.sandbox, "detect_container_runtime",
                        lambda: SimpleNamespace(available=True, binary="docker", message=""))

    real = subprocess.run

    monkeypatch.setattr(folder.sandbox, "ensure_docker_sandbox", lambda *_args, **_kwargs: ("box", folder.root))

    def command(args, **kwargs):
        if args[0] != "docker":  # Making a link here, or Git.
            return real(args, **kwargs)
        (folder.root / "readme.txt").write_text("two\n", encoding="utf-8")
        link(folder.root / "out", outside)
        link(folder.root / "inside", folder.root / "app")
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(folder.sandbox.subprocess, "run", command)
    result = folder.sandbox.run_docker_sandbox_command(folder.workspace, "make", thread_id=folder.thread_id)

    assert result.changed_files == ["readme.txt"], result.stderr
    [pending] = folder.sandbox.list_pending_changes(workspace_id=folder.workspace.id)
    assert "own words" not in pending.patch and "own.txt" not in pending.patch
    assert "Skipped" in result.stderr and result.stderr.rstrip().endswith("copy: out")


def test_a_file_that_became_a_link_out_is_not_reported_deleted(folder, monkeypatch, tmp_path):
    folder.container()
    before = folder.sandbox._snapshot_text_files(folder.root)
    (tmp_path / "outside").mkdir()
    (folder.root / "app" / "kept.txt").write_text("mine\n", encoding="utf-8")
    before = folder.sandbox._snapshot_text_files(folder.root)
    (folder.root / "app" / "kept.txt").unlink()
    (folder.root / "app").rmdir()
    link(folder.root / "app", tmp_path / "outside")

    after, said = folder.sandbox._after_command(folder.root, before, [])

    assert after == before and "app" in said
