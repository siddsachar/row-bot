"""workspace_delete_file on a folder: inside the workspace, the folder goes with everything in it, on one card.

qwen3.8:27b asked it to delete an emptied folder and got "Error: [WinError 5] Access is denied" (the file tool's
os.remove can't delete a folder), then deleted the folder with a shell command instead (5.6 Shell-b check, 22 Dec).
Then, on Ask, a folder with things in it was asked about, approved and only then refused, and the model deleted it
item by item, one card each (UX audit F3): now the one card says "Delete folder drafts and the 3 items in it?".
What can't be deleted (the workspace, a folder holding another workspace or Row-Bot's data, a folder with things in
it outside the workspace) is refused before any card.
"""

from __future__ import annotations

from types import SimpleNamespace

import os

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

WAY_OUT = "If the person wants the whole folder gone, they can delete it themselves in their file manager."


def _workspace(tmp_path):
    workspace = tmp_path / "Workspace"
    (workspace / "empty").mkdir(parents=True)
    (workspace / "drafts" / "old").mkdir(parents=True)
    (workspace / "drafts" / "a.txt").write_text("a\n")
    (workspace / "drafts" / "old" / "b.txt").write_text("b\n")
    (workspace / "keep.txt").write_text("keep\n")
    return workspace


def _delete_tool(workspace, monkeypatch):
    from row_bot.tools.filesystem_tool import FileSystemTool

    filesystem = FileSystemTool()
    monkeypatch.setattr(filesystem, "_get_workspace_root", lambda: str(workspace))
    monkeypatch.setattr(filesystem, "_get_selected_operations", lambda: ["file_delete"])
    return {tool.name: tool for tool in filesystem.as_langchain_tools()}["workspace_delete_file"]


@pytest.fixture(params=["approve", "auto", "full"])
def files(request, tmp_path, monkeypatch):
    """The delete tool alone, at each level, where every question asked is answered yes: only the tool decides."""
    from row_bot.tools import approval_gate

    workspace = _workspace(tmp_path)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: request.param)
    monkeypatch.setattr(approval_gate, "approval_check", lambda *_a, **_k: (None, ""))
    return SimpleNamespace(delete=_delete_tool(workspace, monkeypatch), workspace=workspace,
                           elsewhere=tmp_path / "elsewhere")


@pytest.mark.parametrize("path", ["empty", "empty/", "./empty", "{ws}/empty"])
def test_an_empty_folder_is_deleted(files, path):
    result = files.delete.invoke({"file_path": path.replace("{ws}", str(files.workspace))})

    assert result.startswith("Folder deleted successfully:")
    assert not (files.workspace / "empty").exists()
    assert (files.workspace / "drafts" / "a.txt").is_file()


@pytest.mark.parametrize("path", ["drafts", "drafts/", "{ws}/drafts"])
def test_a_workspace_folder_goes_with_everything_in_it(files, path):
    result = files.delete.invoke({"file_path": path.replace("{ws}", str(files.workspace))})

    assert result.startswith("Folder deleted successfully:") and result.endswith(", with the 3 items in it.")
    assert not (files.workspace / "drafts").exists()
    assert (files.workspace / "keep.txt").is_file() and (files.workspace / "empty").is_dir()


def test_a_link_to_a_folder_is_deleted_as_a_link_and_what_it_leads_to_stays(files):
    (files.elsewhere / "theirs").mkdir(parents=True)
    (files.elsewhere / "theirs" / "c.txt").write_text("c\n")
    try:
        (files.workspace / "shortcut").symlink_to(files.elsewhere / "theirs", target_is_directory=True)
    except OSError:
        pytest.skip("this computer doesn't let a test make a folder link")

    files.delete.invoke({"file_path": "shortcut"})

    assert (files.elsewhere / "theirs" / "c.txt").is_file()


def test_what_is_behind_a_link_is_not_counted_and_stays(files):
    """The link in the folder is one item; the files it leads to are neither counted nor deleted."""
    theirs, link = files.elsewhere / "theirs", files.workspace / "drafts" / "shared"
    theirs.mkdir(parents=True)
    for name in ("c.txt", "d.txt"):
        (theirs / name).write_text("kept\n")
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(theirs), str(link))
    else:
        link.symlink_to(theirs, target_is_directory=True)

    result = files.delete.invoke({"file_path": "drafts"})

    assert result.endswith(", with the 4 items in it.")  # Its own three, and the link.
    assert not (files.workspace / "drafts").exists()
    assert sorted(path.name for path in theirs.iterdir()) == ["c.txt", "d.txt"]


def test_a_folder_with_things_in_it_outside_the_workspace_is_refused_and_kept(files):
    (files.elsewhere / "gone").mkdir(parents=True)
    (files.elsewhere / "kept").mkdir()
    (files.elsewhere / "kept" / "c.txt").write_text("c\n")

    assert files.delete.invoke({"file_path": str(files.elsewhere / "gone")}).startswith("Folder deleted successfully")
    refused = files.delete.invoke({"file_path": str(files.elsewhere / "kept")})

    assert refused.startswith("BLOCKED: ") and "is a folder with 1 item in it, outside the workspace" in refused
    assert refused.endswith(WAY_OUT)
    assert not (files.elsewhere / "gone").exists() and (files.elsewhere / "kept" / "c.txt").is_file()


def test_a_workspace_folder_holding_rowbots_data_is_refused(files, monkeypatch):
    from row_bot import data_paths

    data = files.workspace / "drafts" / "old"
    monkeypatch.setattr(data_paths, "private_data_dirs", lambda: [data])

    refused = files.delete.invoke({"file_path": "drafts"})

    assert refused.startswith("BLOCKED: drafts is a folder that holds Row-Bot's data. Row-Bot never deletes")
    assert refused.endswith("tell the person, who can delete it themselves in their file manager.")
    assert (files.workspace / "drafts" / "a.txt").is_file()


# ── Through the approval gate ───────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def gated(tmp_path, monkeypatch):
    """The delete tool behind the approval gate on a level, with each card kept and answered as the test says."""
    import row_bot.agent as agent
    from row_bot.tools import approval_gate

    workspace = _workspace(tmp_path)
    state = SimpleNamespace(cards=[], answer=True, workspace=workspace, elsewhere=tmp_path / "elsewhere")

    def at(level: str):
        monkeypatch.setattr(agent, "get_approval_mode", lambda: level)
        monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: level)
        monkeypatch.setattr(agent, "interrupt", lambda payload: state.cards.append(payload) or state.answer)
        monkeypatch.setattr("row_bot.approval_review.review", lambda payload, **_kw: pytest.fail("reviewed"))
        tool = _delete_tool(workspace, monkeypatch)
        agent._wrap_with_interrupt_gate(tool)
        return tool

    state.at = at
    return state


def test_on_ask_a_folder_is_one_card_that_says_folder_and_counts_what_goes(gated):
    delete = gated.at("approve")

    result = delete.invoke({"file_path": "drafts"})

    [card] = gated.cards
    assert card["label"] == "Delete folder"
    assert card["question"] == "Delete folder drafts and the 3 items in it?"
    assert card["description"] == "Delete folder: 'drafts'"
    assert result.endswith("Folder deleted successfully: drafts, with the 3 items in it.")
    assert not (gated.workspace / "drafts").exists()


def test_a_no_on_the_card_keeps_the_folder(gated):
    gated.answer = False
    delete = gated.at("approve")

    delete.invoke({"file_path": "drafts"})

    assert len(gated.cards) == 1
    assert (gated.workspace / "drafts" / "old" / "b.txt").is_file()


def test_an_empty_folder_and_a_file_say_what_they_are(gated):
    gated.answer = False
    delete = gated.at("approve")

    delete.invoke({"file_path": "empty"})
    delete.invoke({"file_path": "keep.txt"})

    folder, file = gated.cards
    assert (folder["label"], folder["question"]) == ("Delete folder", "Delete the empty folder empty?")
    assert file["label"] == "Delete file" and "question" not in file


def test_on_hands_off_the_folder_goes_without_a_card(gated):
    delete = gated.at("full")

    result = delete.invoke({"file_path": "drafts"})

    assert gated.cards == []
    assert result.endswith("Folder deleted successfully: drafts, with the 3 items in it.")
    assert not (gated.workspace / "drafts").exists()


@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_what_cant_be_deleted_is_refused_before_any_card(gated, level):
    (gated.elsewhere / "kept").mkdir(parents=True)
    (gated.elsewhere / "kept" / "c.txt").write_text("c\n")
    delete = gated.at(level)

    assert delete.invoke({"file_path": "."}) == (
        "BLOCKED: You can't delete the whole workspace. Don't look for another way to do it: tell the person, who can "
        "delete it themselves in their file manager.")
    assert delete.invoke({"file_path": str(gated.elsewhere / "kept")}).endswith(WAY_OUT)
    assert gated.cards == []
    assert (gated.workspace / "drafts" / "a.txt").is_file() and (gated.elsewhere / "kept" / "c.txt").is_file()
