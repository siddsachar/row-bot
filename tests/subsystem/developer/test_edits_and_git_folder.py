"""Developer's file edits leave Git's own files alone, at every approval level and however its name is written."""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys

import pytest

from tests.subsystem.developer.test_developer_workspace_tools import _fresh_modules, _init_repo

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

REFUSAL = "Row-Bot doesn't change Git's own files here."
SPELLINGS = [".git/note", ".GIT/note", "./.git/note", ".git./note", ".git::$INDEX_ALLOCATION/note", "GIT~1/note",
             ".g\u200cit/note", "app/.git/note", "app/.git", "link/note"]


class Studio:
    def __init__(self, tmp_path, monkeypatch, reload_for_data_dir) -> None:
        (self.storage, self.context, self.edits, self.ledger, self.sandbox,
         self.tool) = _fresh_modules(tmp_path, reload_for_data_dir)
        self.monkeypatch = monkeypatch
        self.repo = tmp_path / "repo"
        _init_repo(self.repo)
        (self.repo / "readme.txt").write_text("one\n", encoding="utf-8", newline="\n")
        (self.repo / "app").mkdir()
        self.workspace = self.storage.add_or_update_local_workspace(str(self.repo))
        self.thread_id = self.storage.ensure_workspace_thread(self.workspace.id)
        self.root = self.repo
        monkeypatch.setattr(self.tool, "interrupt", lambda _card: True)
        self.level("allow_all")
        self.tokens = self.context.set_context(workspace_id=self.workspace.id, thread_id=self.thread_id)

    def level(self, mode: str) -> None:
        self.monkeypatch.setattr(self.tool, "_active_approval_mode", lambda: mode)

    def container(self) -> None:
        self.storage.set_workspace_execution_settings(self.workspace.id, execution_mode="docker")
        self.workspace = self.storage.get_workspace(self.workspace.id)
        self.monkeypatch.setattr(self.sandbox, "ensure_docker_sandbox", lambda _workspace, **_kwargs: None)
        self.root = pathlib.Path(self.sandbox._ensure_shadow_workspace(self.workspace)[1])

    def link(self, name: str, target: str) -> None:
        link, target = self.root / name, self.root / target
        if sys.platform == "win32":  # A junction needs no special rights.
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
        else:
            link.symlink_to(target, target_is_directory=True)

    def files(self) -> dict[str, bytes]:
        return {path.relative_to(self.root).as_posix(): path.read_bytes()
                for path in self.root.rglob("*") if path.is_file()}

    def said(self, action, *args) -> str:
        try:
            return str(action(*args))
        except ValueError as exc:
            return str(exc)


@pytest.fixture(params=["code folder", "container"])
def studio(request, tmp_path, monkeypatch, reload_for_data_dir):
    here = Studio(tmp_path, monkeypatch, reload_for_data_dir)
    if request.param == "container":
        here.container()
    yield here
    here.context.reset_context(here.tokens)


@pytest.fixture
def folder(tmp_path, monkeypatch, reload_for_data_dir):
    here = Studio(tmp_path, monkeypatch, reload_for_data_dir)
    yield here
    here.context.reset_context(here.tokens)


def _new_file(path: str) -> str:
    return f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n@@ -0,0 +1 @@\n+text\n"


@pytest.mark.parametrize("path", SPELLINGS)
def test_a_file_is_never_written_there(studio, path):
    studio.link("link", ".git")
    before = studio.files()

    assert REFUSAL in studio.said(studio.tool._write_file, path, "text\n")
    assert REFUSAL in studio.said(studio.tool._apply_patch, _new_file(path))
    assert studio.files() == before


@pytest.mark.parametrize("mode", ["approve", "auto", "allow_all"])
def test_no_approval_level_opens_it(studio, mode):
    studio.level(mode)
    before = studio.files()

    assert REFUSAL in studio.said(studio.tool._write_file, ".git/note", "text\n")
    assert REFUSAL in studio.said(studio.tool._apply_patch, _new_file(".git/note"))
    assert studio.files() == before


@pytest.mark.parametrize("patch", [
    'diff --git "a/link/note" "b/link/note"\nnew file mode 100644\n--- /dev/null\n+++ "b/link/note"\n'
    "@@ -0,0 +1 @@\n+text\n",
    "--- /dev/null\n+++ other/link/note\n@@ -0,0 +1 @@\n+text\n",
    "diff --git a/readme.txt b/readme.txt\nsimilarity index 100%\nrename from readme.txt\nrename to link/note\n",
    "diff --git a/moved.txt b/moved.txt\nsimilarity index 100%\nrename from link/description\nrename to moved.txt\n",
], ids=["quoted", "no prefix", "moved in", "moved out"])
def test_what_git_reads_from_a_patch_counts_not_how_its_headers_look(studio, patch):
    studio.link("link", ".git")
    (studio.root / ".git" / "description").write_text("mine\n", encoding="utf-8", newline="\n")
    before = studio.files()

    assert REFUSAL in studio.said(studio.tool._apply_patch, patch)
    assert studio.files() == before


def test_git_s_folder_under_another_name_counts_too(studio):
    subprocess.run(["git", "init", "--quiet", "--bare", str(studio.root / "history")], check=True, capture_output=True)
    before = studio.files()

    assert REFUSAL in studio.said(studio.tool._write_file, "history/note", "text\n")
    assert REFUSAL in studio.said(studio.tool._write_file, "history/info/note", "text\n")
    assert studio.files() == before


@pytest.mark.parametrize("path", [".gitignore", ".gitattributes", ".gitmodules", ".github/workflows/ci.yml",
                                  "app/.gitkeep", "git/note.md", "docs/dot.git.md"])
def test_files_that_only_sound_like_it_are_edited_as_ever(studio, path):
    studio.said(studio.tool._write_file, path, "*.log\n")
    assert (studio.root / path).read_bytes().split() == [b"*.log"]

    (studio.root / path).unlink()
    studio.said(studio.tool._apply_patch, _new_file(path))
    assert (studio.root / path).read_bytes().split() == [b"text"]


def test_generated_media_stays_out(folder, monkeypatch):
    from row_bot.application import attachments, conversation_writer

    monkeypatch.setattr(attachments, "read_attachment", lambda _ref: ({"mime_type": "image/png"}, b"picture"))
    monkeypatch.setattr(conversation_writer, "require_execution_writer", lambda *_args, **_kwargs: None)
    before = folder.files()

    with pytest.raises(ValueError, match=REFUSAL):
        folder.edits.import_conversation_media(
            workspace_id=folder.workspace.id, thread_id=folder.thread_id, media_ref=f"{folder.thread_id}:one",
            path=".git/picture.png", approval_mode="allow_all")
    assert folder.files() == before


def test_an_import_leaves_out_only_the_change_that_would_touch_it(folder):
    folder.container()
    folder.root = folder.repo
    for path in (".GIT/note", "app/new.txt"):
        folder.sandbox._record_pending_change(folder.workspace, folder.thread_id, "python fix.py", {path: None},
                                              {path: "text\n"})
    before = folder.files()

    said = folder.tool._import_sandbox_changes()

    assert REFUSAL in said and ".GIT/note" in said
    assert {name: data for name, data in folder.files().items() if name != "app/new.txt"} == before
    assert (folder.repo / "app" / "new.txt").read_bytes().split() == [b"text"]
    assert not folder.sandbox.list_pending_changes(workspace_id=folder.workspace.id)


def test_an_import_never_goes_through_a_link(folder):
    """New, changed, removed and merged files, where the folder has a link that the container's copy did not."""
    folder.container()
    folder.root = folder.repo
    folder.link("link", ".git")
    (folder.repo / ".git" / "note").write_text("1\n2\n3\n4\nmine\n", encoding="utf-8", newline="\n")
    for before, after in (({"link/new": None}, {"link/new": "text\n"}),
                          ({"link/note": "1\n2\n3\n4\nmine\n"}, {"link/note": "1\nchanged\n3\n4\nmine\n"}),
                          ({"link/note": "1\n2\n3\n4\nold\n"}, {"link/note": "1\nchanged\n3\n4\nold\n"}),
                          ({"link/note": "1\n2\n3\n4\nmine\n"}, {"link/note": None})):
        folder.sandbox._record_pending_change(folder.workspace, folder.thread_id, "python fix.py", before, after)
        kept = folder.files()

        assert REFUSAL in folder.tool._import_sandbox_changes()
        assert folder.files() == kept


def test_putting_the_copy_s_files_back_leaves_it_alone(folder):
    folder.container()
    kept = folder.files()

    with pytest.raises(ValueError, match=REFUSAL):
        folder.sandbox.restore_shadow_files(folder.workspace, [".git/config"])
    assert folder.files() == kept


def test_undo_leaves_it_alone(folder):
    """A change saved by an earlier Row-Bot, from before edits stayed out."""
    note = folder.repo / ".git" / "note"
    note.write_text("text\n", encoding="utf-8", newline="\n")
    change = folder.ledger.record_change_set(
        workspace_id=folder.workspace.id, thread_id=folder.thread_id, summary="Edit", files=[
            folder.ledger.FileChange(path=".git/note", action="create", before_hash="",
                                     after_hash=folder.ledger.text_hash("text\n"), before_text=None)])

    with pytest.raises(ValueError, match=REFUSAL):
        folder.edits.revert_change_set(folder.workspace.id, change.id)
    assert note.read_bytes() == b"text\n"


@pytest.mark.parametrize("path", [".git/note", "GIT~1/note", "app/.git/note", "link/note", "history/note"])
def test_the_person_s_editor_and_reviewed_imports_stay_out(folder, path):
    """Both publish through the editor's own check of a path."""
    folder.link("link", ".git")
    (folder.repo / "app" / ".git").mkdir()
    subprocess.run(["git", "init", "--quiet", "--bare", str(folder.repo / "history")], check=True, capture_output=True)

    with pytest.raises(folder.edits.FileEditError, match="workspace_path_denied"):
        folder.edits._edit_path(folder.repo, path)
    assert folder.edits._edit_path(folder.repo, ".gitignore") == folder.repo / ".gitignore"


def test_what_can_t_be_checked_is_refused(folder, monkeypatch):
    def unreadable(*_args):
        raise OSError("not readable")

    monkeypatch.setattr(folder.edits.os.path, "samefile", unreadable)

    assert folder.said(folder.tool._write_file, "app/new.txt", "text\n") == REFUSAL
    assert not (folder.repo / "app" / "new.txt").exists()


def test_git_in_the_copy_sees_none_of_the_copy_s_settings(folder):
    folder.container()
    subprocess.run(["git", "-C", str(folder.root), "config", "row.bot", "copy"], check=True)
    subprocess.run(["git", "-C", str(folder.repo), "config", "row.bot", "folder"], check=True)
    subprocess.run(["git", "-C", str(folder.repo), "config", "core.eol", "lf"], check=True)

    with folder.edits.git_without_folder_settings(folder.root, like=folder.repo) as env:
        def read(name):
            return subprocess.run(["git", "config", "--get", name], cwd=folder.root, env=env, capture_output=True,
                                  text=True, check=False).stdout.strip()

        assert read("row.bot") == ""
        assert read("core.eol") == "lf"
        assert not pathlib.Path(env["GIT_DIR"]).is_relative_to(folder.root)


def test_a_patch_in_the_copy_works_whatever_its_settings_say(folder):
    folder.container()
    (folder.root / ".git" / "config").write_text("not a setting\n", encoding="utf-8")

    said = folder.tool._apply_patch(_new_file("app/new.txt"))

    assert "Applied patch in the container" in said
    assert (folder.root / "app" / "new.txt").read_bytes().split() == [b"text"]


@pytest.mark.parametrize("data", [b"one\ntwo\nthree\n", b"one\r\ntwo\r\nthree\r\n", b"one\r\ntwo\nthree\r\n"],
                         ids=["lf", "crlf", "mixed"])
@pytest.mark.parametrize("setting", ["", "true", "input"])
@pytest.mark.parametrize("attributes", ["", "*.txt text eol=crlf", "*.txt -text"])
def test_line_endings_in_the_copy_are_what_plain_git_gives(folder, data, setting, attributes):
    subprocess.run(["git", "-C", str(folder.repo), "config", "core.autocrlf", setting or "false"], check=True)
    if attributes:
        (folder.repo / ".git" / "info").mkdir(exist_ok=True)
        (folder.repo / ".git" / "info" / "attributes").write_text(attributes + "\n", encoding="utf-8")
    (folder.repo / "lines.txt").write_bytes(data)
    folder.container()
    shutil.copytree(folder.root, folder.root.parent / "plain")
    patch = ("diff --git a/lines.txt b/lines.txt\n--- a/lines.txt\n+++ b/lines.txt\n@@ -1,3 +1,3 @@\n"
             + "".join(f"{sign}{line}\n" for sign, line in (
                 (" ", data.decode().split("\n")[0]), ("-", data.decode().split("\n")[1]),
                 ("+", "changed" + ("\r" if data.split(b"\n")[1].endswith(b"\r") else "")),
                 (" ", data.decode().split("\n")[2]))))
    plain = subprocess.run(["git", "apply", "--whitespace=nowarn", "-"], cwd=folder.root.parent / "plain", input=patch,
                           text=True, capture_output=True, check=False)

    folder.said(folder.tool._apply_patch, patch)

    result = (folder.root / "lines.txt").read_bytes()
    assert result == (folder.root.parent / "plain" / "lines.txt").read_bytes()
    assert (b"changed" in result) == (plain.returncode == 0)
