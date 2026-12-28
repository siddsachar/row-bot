"""The workspace folder itself is never deleted or moved away, whatever the approval level.

A model once called workspace_delete_file with "." as its first step; under Hands-off nothing but the tool stands
between that and the person's files. Named files and folders inside the workspace are deleted and moved as before.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

DELETE_REFUSAL = ("BLOCKED: You can't delete the whole workspace. Don't look for another way to do it: tell "
                  "the person, who can delete it themselves in their file manager.")
MOVE_REFUSAL = ("BLOCKED: You can't move the whole workspace. Don't look for another way to do it: tell "
                  "the person, who can move it themselves in their file manager.")


@pytest.fixture(params=["approve", "auto", "full"])
def files(request, tmp_path, monkeypatch):
    """The file tools on a workspace with a file and a folder in it, at each level, where every question asked
    (the person on Ask, the reviewer on Auto) is answered yes: only the tool itself can refuse."""
    workspace = tmp_path / "Workspace"
    (workspace / "sub").mkdir(parents=True)
    (workspace / "keep.txt").write_text("keep\n")
    (workspace / "sub" / "a.txt").write_text("a\n")
    from row_bot.tools import approval_gate
    from row_bot.tools.filesystem_tool import FileSystemTool

    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: request.param)
    monkeypatch.setattr(approval_gate, "approval_check", lambda *_a, **_k: (None, ""))
    filesystem = FileSystemTool()
    monkeypatch.setattr(filesystem, "_get_workspace_root", lambda: str(workspace))
    monkeypatch.setattr(filesystem, "_get_selected_operations", lambda: ["file_delete", "move_file"])
    tools = {tool.name: tool for tool in filesystem.as_langchain_tools()}
    return SimpleNamespace(tools=tools, workspace=workspace, elsewhere=tmp_path / "elsewhere")


def _untouched(files) -> bool:
    return (files.workspace / "keep.txt").is_file() and (files.workspace / "sub" / "a.txt").is_file()


@pytest.mark.parametrize("path", [".", "", "./", "/", "..", "Workspace", "WORKSPACE", "{ws}", "{ws}/", "{ws}/.."])
def test_deleting_the_workspace_itself_is_refused_in_plain_words(files, path):
    path = path.replace("{ws}", str(files.workspace))

    result = files.tools["workspace_delete_file"].invoke({"file_path": path})

    assert result == DELETE_REFUSAL
    assert _untouched(files)


@pytest.mark.parametrize("path", [".", "", "{ws}", "{ws}/.."])
def test_moving_the_workspace_itself_anywhere_is_refused(files, path):
    files.elsewhere.mkdir()
    path = path.replace("{ws}", str(files.workspace))

    result = files.tools["workspace_move_file"].invoke(
        {"source_path": path, "destination_path": str(files.elsewhere / "taken")})

    assert result == MOVE_REFUSAL
    assert _untouched(files)
    assert not (files.elsewhere / "taken").exists()


def test_named_files_and_folders_are_still_deleted_and_moved(files):
    files.tools["workspace_delete_file"].invoke({"file_path": "keep.txt"})
    files.tools["workspace_move_file"].invoke({"source_path": "sub", "destination_path": "renamed"})

    assert not (files.workspace / "keep.txt").exists()
    assert (files.workspace / "renamed" / "a.txt").is_file() and not (files.workspace / "sub").exists()
