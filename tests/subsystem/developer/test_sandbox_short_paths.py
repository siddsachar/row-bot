"""The Docker sandbox's copy of a workspace in a short folder, so Docker and Git start in it from a deep
data folder, and plain words when Windows still couldn't (a working folder over 258 characters)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from row_bot import windows_start_paths
from row_bot.developer import sandbox_runtime

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

WORKSPACE = SimpleNamespace(id="dev_0123456789abcdef", path="")


@pytest.fixture
def sandboxes(tmp_path, monkeypatch):
    root = tmp_path / "developer" / "sandboxes"
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(sandbox_runtime, "SANDBOX_ROOT", root)
    return root


def test_a_new_copy_is_one_short_folder_in_the_workspaces_own(sandboxes):
    assert sandbox_runtime.sandbox_shadow_path(WORKSPACE.id) == sandboxes / WORKSPACE.id / "w"


def test_a_copy_made_by_an_earlier_row_bot_is_used_where_it_is(sandboxes):
    """No rebuild: its container was made with that folder, and the pending changes are in it."""
    import hashlib

    digest = hashlib.sha1(WORKSPACE.id.encode()).hexdigest()[:12]
    earlier = sandboxes / WORKSPACE.id / digest / "workspace"
    earlier.mkdir(parents=True)

    assert sandbox_runtime.sandbox_shadow_path(WORKSPACE.id) == earlier
    assert sandbox_runtime.prepared_shadow_workspace(WORKSPACE) == earlier


def test_a_copy_too_deep_for_windows_says_so_before_docker_or_git_start(tmp_path, monkeypatch):
    data = tmp_path / ("d" * (230 - len(str(tmp_path)) - 1))
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    monkeypatch.setattr(sandbox_runtime, "SANDBOX_ROOT", data / "developer" / "sandboxes")
    monkeypatch.setattr(windows_start_paths, "_WINDOWS", True)
    host = tmp_path / "project"
    host.mkdir()
    workspace = SimpleNamespace(id=WORKSPACE.id, path=str(host))

    with pytest.raises(windows_start_paths.StartPathTooLong) as refused:
        sandbox_runtime._ensure_shadow_workspace(workspace)

    words = str(refused.value)
    assert words.startswith("Row-Bot can't start this workspace's sandbox: its folder path is")
    assert "Move Row-Bot's data folder to a shorter path of" in words
    assert not Path(sandbox_runtime.SANDBOX_ROOT).exists()  # Nothing was copied.
    with pytest.raises(windows_start_paths.StartPathTooLong):
        sandbox_runtime.prepared_shadow_workspace(workspace)
