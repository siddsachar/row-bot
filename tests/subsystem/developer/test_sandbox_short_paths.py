"""The Docker sandbox's copy of a workspace in a short folder, so Docker and Git start in it from a deep
data folder, and plain words when Windows still couldn't (a working folder over 258 characters)."""
from __future__ import annotations

import hashlib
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


def _longer(sandboxes: Path) -> Path:
    return sandboxes / WORKSPACE.id / hashlib.sha1(WORKSPACE.id.encode()).hexdigest()[:12] / "workspace"


@pytest.mark.parametrize("deep", [False, True])
def test_a_new_copy_is_where_5_5_looks_for_it_unless_that_is_too_deep_for_windows(tmp_path, monkeypatch, deep):
    """Going back to 5.5 finds the same copy, with its unsaved changes, and the container they share has that folder."""
    monkeypatch.setattr(windows_start_paths, "_WINDOWS", True)
    root = Path(tmp_path.anchor) / ("d" * 150 if deep else "row-bot-test") / "sandboxes"  # Never made: only named.
    monkeypatch.setattr(sandbox_runtime, "SANDBOX_ROOT", root)
    assert sandbox_runtime.sandbox_shadow_path(WORKSPACE.id) == (root / WORKSPACE.id / "w" if deep else _longer(root))


def test_a_copy_already_in_the_short_folder_stays_the_one_that_is_used(sandboxes, monkeypatch):
    monkeypatch.setattr(windows_start_paths, "_WINDOWS", False)
    (sandboxes / WORKSPACE.id / "w").mkdir(parents=True)
    assert sandbox_runtime.sandbox_shadow_path(WORKSPACE.id) == sandboxes / WORKSPACE.id / "w"


def test_a_copy_made_by_an_earlier_row_bot_is_used_where_it_is(sandboxes):
    """No rebuild: its container was made with that folder, and the pending changes are in it."""
    earlier = _longer(sandboxes)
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
