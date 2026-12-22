"""workspace_delete_file on a folder: an empty one is deleted, one with things in it is named and kept.

qwen3.8:27b asked it to delete an emptied folder and got "Error: [WinError 5] Access is denied" (the file tool's
os.remove can't delete a folder), then deleted the folder with a shell command instead (5.6 Shell-b check, 22 Dec).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture(params=["approve", "auto", "full"])
def files(request, tmp_path, monkeypatch):
    """The delete tool on a workspace holding an empty folder and a folder with two files, at each level, where
    every question asked is answered yes: only the tool itself decides."""
    workspace = tmp_path / "Workspace"
    (workspace / "empty").mkdir(parents=True)
    (workspace / "full").mkdir()
    (workspace / "full" / "a.txt").write_text("a\n")
    (workspace / "full" / "b.txt").write_text("b\n")
    from row_bot.tools import approval_gate
    from row_bot.tools.filesystem_tool import FileSystemTool

    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: request.param)
    monkeypatch.setattr(approval_gate, "approval_check", lambda *_a, **_k: (None, ""))
    filesystem = FileSystemTool()
    monkeypatch.setattr(filesystem, "_get_workspace_root", lambda: str(workspace))
    monkeypatch.setattr(filesystem, "_get_selected_operations", lambda: ["file_delete"])
    tools = {tool.name: tool for tool in filesystem.as_langchain_tools()}
    return SimpleNamespace(delete=tools["workspace_delete_file"], workspace=workspace, elsewhere=tmp_path / "elsewhere")


@pytest.mark.parametrize("path", ["empty", "empty/", "./empty", "{ws}/empty"])
def test_an_empty_folder_is_deleted(files, path):
    result = files.delete.invoke({"file_path": path.replace("{ws}", str(files.workspace))})

    assert result.startswith("Folder deleted successfully:")
    assert not (files.workspace / "empty").exists()
    assert (files.workspace / "full" / "a.txt").is_file()


def test_a_folder_with_things_in_it_is_named_and_kept(files):
    result = files.delete.invoke({"file_path": "full"})

    assert result == ("Error: full is a folder with 2 items in it. Delete them first, or ask the person before "
                      "deleting the whole folder.")
    assert (files.workspace / "full" / "a.txt").is_file() and (files.workspace / "full" / "b.txt").is_file()


def test_its_files_then_the_emptied_folder_are_deleted(files):
    for name in ("full/a.txt", "full/b.txt"):
        assert files.delete.invoke({"file_path": name}).startswith("File deleted successfully")

    assert files.delete.invoke({"file_path": "full"}) == "Folder deleted successfully: full."
    assert not (files.workspace / "full").exists()


def test_one_item_is_said_as_one(files):
    (files.workspace / "full" / "b.txt").unlink()

    assert "a folder with 1 item in it" in files.delete.invoke({"file_path": "full"})


def test_a_folder_outside_the_workspace_once_allowed_is_treated_the_same(files):
    (files.elsewhere / "gone").mkdir(parents=True)
    (files.elsewhere / "kept").mkdir()
    (files.elsewhere / "kept" / "c.txt").write_text("c\n")

    assert files.delete.invoke({"file_path": str(files.elsewhere / "gone")}).startswith("Folder deleted successfully")
    assert "is a folder with 1 item in it" in files.delete.invoke({"file_path": str(files.elsewhere / "kept")})
    assert not (files.elsewhere / "gone").exists() and (files.elsewhere / "kept" / "c.txt").is_file()
