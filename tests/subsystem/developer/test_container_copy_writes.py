"""Edits in a container's copy of the code folder stay in it, also when something still running in the container puts
a link in the place of a folder or file after the path was checked."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

from tests.subsystem.developer.test_edits_and_git_folder import Studio

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

OWN = "one\nthe person's own\n"
PATCH = "diff --git a/app/own.txt b/app/own.txt\n--- a/app/own.txt\n+++ b/app/own.txt\n@@ -1,2 +1,2 @@\n-one\n+two\n {}\n"


class Copy(Studio):
    """A code folder's container copy with ``app/own.txt``, and a folder outside it with a file of the same name."""

    def __init__(self, tmp_path, monkeypatch, reload_for_data_dir) -> None:
        super().__init__(tmp_path, monkeypatch, reload_for_data_dir)
        self.container()
        self.root = self.root.resolve()
        self.app, self.outside, self.aside = self.root / "app", tmp_path / "outside", tmp_path / "aside"
        self.app.mkdir(exist_ok=True)
        self.outside.mkdir()
        (self.app / "own.txt").write_text("one\nthe copy's\n", encoding="utf-8", newline="\n")
        (self.outside / "own.txt").write_text(OWN, encoding="utf-8", newline="\n")

    def swap(self) -> None:
        if self.aside.exists():
            return
        self.app.rename(self.aside)
        if sys.platform == "win32":  # A junction needs no special rights.
            subprocess.run(["cmd", "/c", "mklink", "/J", str(self.app), str(self.outside)], check=True, capture_output=True)
        else:
            self.app.symlink_to(self.outside, target_is_directory=True)

    def swap_after(self, owner: object, name: str) -> None:
        """Swap ``app`` for a link that leads out as soon as *name* has answered for the copy."""
        real = getattr(owner, name)

        def then_swap(root, *args, **kwargs):
            found = real(root, *args, **kwargs)
            if root.resolve() == self.root:
                self.swap()
            return found
        self.monkeypatch.setattr(owner, name, then_swap)

    def write(self, path: str, content: str):
        return self.sandbox.write_file_in_docker_sandbox(self.workspace, path, content, thread_id=self.thread_id)

    def patch(self, patch: str):
        return self.sandbox.apply_patch_in_docker_sandbox(self.workspace, patch, thread_id=self.thread_id)

    def unharmed(self) -> bool:
        return {path.name: path.read_text(encoding="utf-8") for path in self.outside.iterdir()} == {"own.txt": OWN}


@pytest.fixture
def copy(tmp_path, monkeypatch, reload_for_data_dir):
    here = Copy(tmp_path, monkeypatch, reload_for_data_dir)
    yield here
    here.context.reset_context(here.tokens)


@pytest.mark.parametrize("path", ["app/own.txt", "app/new.txt", "app/deeper/new.txt"])
def test_a_file_written_there_stays_in_the_copy(copy, path):
    copy.swap_after(copy.sandbox, "_validate_shadow_relative_path")

    said = copy.write(path, "changed\n")

    assert copy.unharmed()
    assert said.returncode is None and said.stderr


def test_a_patch_changes_only_the_copy(copy):
    copy.swap_after(copy.edits, "refuse_git_folder_patch")

    said = copy.patch(PATCH.format("the person's own"))

    assert copy.unharmed()
    assert said.returncode is None and said.stderr


def test_a_patch_stays_there_also_when_the_folder_goes_once_git_is_done(copy):
    real = subprocess.run

    def run(args, *rest, **kwargs):
        done = real(args, *rest, **kwargs)
        if list(args[:2]) == ["git", "apply"] and "--numstat" not in args and "--check" not in args:
            copy.swap()
        return done
    copy.monkeypatch.setattr(subprocess, "run", run)

    said = copy.patch(PATCH.format("the copy's"))

    assert copy.unharmed()
    assert said.returncode is None and said.stderr


def test_putting_a_file_back_stays_in_the_copy(copy):
    (copy.repo / "app" / "own.txt").write_text("the code folder's\n", encoding="utf-8", newline="\n")
    copy.swap_after(copy.sandbox, "_validate_shadow_relative_path")

    with pytest.raises(OSError):
        copy.sandbox.restore_shadow_files(copy.workspace, ["app/own.txt"])

    assert copy.unharmed()


def test_files_are_written_changed_and_put_back_as_before(copy):
    (copy.app / "own.txt").write_bytes(b"one\r\ntwo\r\n")

    assert copy.write("app/own.txt", "one\nthree\n").changed_files == ["app/own.txt"]
    assert (copy.app / "own.txt").read_bytes() == b"one\r\nthree\r\n"  # Its own line endings.
    assert copy.write("new folder/für dich.txt", "new\n").changed_files == ["new folder/für dich.txt"]

    copy.sandbox.restore_shadow_files(copy.workspace, ["app/own.txt", "new folder/für dich.txt", "readme.txt"])
    assert not (copy.app / "own.txt").exists()
    assert not (copy.root / "new folder" / "für dich.txt").exists()
    assert (copy.root / "readme.txt").read_bytes() == (copy.repo / "readme.txt").read_bytes()
    assert not [path for path in copy.root.rglob("*.tmp")]


def test_a_patch_makes_moves_and_deletes_files_as_git_does(copy):
    (copy.root / "gone").mkdir()
    (copy.root / "gone" / "old.txt").write_text("old\n", encoding="utf-8", newline="\n")
    (copy.root / "bytes.bin").write_bytes(b"\0left alone\0")
    said = copy.patch(
        "diff --git a/app/own.txt b/moved/its new place.txt\nsimilarity index 50%\nrename from app/own.txt\n"
        "rename to moved/its new place.txt\n--- a/app/own.txt\n+++ b/moved/its new place.txt\n"
        "@@ -1,2 +1,2 @@\n-one\n+two\n the copy's\n"
        "diff --git a/gone/old.txt b/gone/old.txt\ndeleted file mode 100644\n--- a/gone/old.txt\n+++ /dev/null\n"
        "@@ -1 +0,0 @@\n-old\n"
        "diff --git a/tool.sh b/tool.sh\nnew file mode 100755\n--- /dev/null\n+++ b/tool.sh\n@@ -0,0 +1 @@\n+echo für dich\n")

    assert said.returncode == 0, said.stderr
    assert sorted(said.changed_files) == ["app/own.txt", "gone/old.txt", "moved/its new place.txt", "tool.sh"]
    assert (copy.root / "moved" / "its new place.txt").read_text(encoding="utf-8") == "two\nthe copy's\n"
    assert (copy.root / "tool.sh").read_text(encoding="utf-8") == "echo für dich\n"
    assert not (copy.root / "gone").exists() and not (copy.app / "own.txt").exists()
    assert (copy.root / "bytes.bin").read_bytes() == b"\0left alone\0"
    if os.name != "nt":
        assert (copy.root / "tool.sh").stat().st_mode & 0o100


def test_a_patch_turns_a_file_into_a_folder_and_back(copy):
    turn = ("diff --git a/readme.txt b/readme.txt\ndeleted file mode 100644\n--- a/readme.txt\n+++ /dev/null\n"
            "@@ -1 +0,0 @@\n-one\ndiff --git a/readme.txt/in.txt b/readme.txt/in.txt\nnew file mode 100644\n--- /dev/null\n"
            "+++ b/readme.txt/in.txt\n@@ -0,0 +1 @@\n+in\n")
    assert copy.patch(turn).returncode == 0
    assert (copy.root / "readme.txt" / "in.txt").read_text(encoding="utf-8") == "in\n"
    back = ("diff --git a/readme.txt/in.txt b/readme.txt/in.txt\ndeleted file mode 100644\n--- a/readme.txt/in.txt\n"
            "+++ /dev/null\n@@ -1 +0,0 @@\n-in\ndiff --git a/readme.txt b/readme.txt\nnew file mode 100644\n--- /dev/null\n"
            "+++ b/readme.txt\n@@ -0,0 +1 @@\n+one\n")
    assert copy.patch(back).returncode == 0
    assert (copy.root / "readme.txt").read_text(encoding="utf-8") == "one\n"


def test_a_patch_that_can_t_be_finished_leaves_the_copy_as_it_was(copy):
    from row_bot.developer import container_files

    before, real = copy.files(), container_files.put

    def put(root: pathlib.Path, path: str, what) -> None:
        if root == copy.root and path == "z.txt" and what is not None:
            raise OSError("The disk is full.")
        real(root, path, what)
    copy.monkeypatch.setattr(container_files, "put", put)

    said = copy.patch(PATCH.format("the copy's") + "diff --git a/z.txt b/z.txt\nnew file mode 100644\n--- /dev/null\n"
                      "+++ b/z.txt\n@@ -0,0 +1 @@\n+z\n")

    assert "disk is full" in said.stderr and copy.files() == before


@pytest.mark.skipif(os.name == "nt", reason="Windows needs special rights to make a link.")
def test_a_patch_still_makes_and_deletes_links(copy):
    header = "diff --git a/to-app b/to-app\n{} file mode 120000\n--- {}\n+++ {}\n@@ {} @@\n{}app\n\\ No newline at end of file\n"

    assert copy.patch(header.format("new", "/dev/null", "b/to-app", "-0,0 +1", "+")).stderr == ""
    assert os.readlink(copy.root / "to-app") == "app"
    assert copy.patch(header.format("deleted", "a/to-app", "/dev/null", "-1 +0,0", "-")).stderr == ""
    assert not os.path.lexists(copy.root / "to-app") and (copy.app / "own.txt").is_file()
