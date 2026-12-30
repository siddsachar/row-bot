"""The managed browser from a deep models folder: plain words before anything downloads."""
from __future__ import annotations

import pytest

from row_bot import windows_start_paths
from row_bot.browser import runtime

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

CONTRACT = runtime.PlaywrightContract("1.62.0", "1234", "151.0.7922.34")


def test_a_models_folder_too_deep_for_windows_says_so_before_anything_downloads(tmp_path, monkeypatch) -> None:
    """Windows loads no library whose path is over 250 characters: those beside the headless shell are the deepest."""
    monkeypatch.setattr(windows_start_paths, "_WINDOWS", True)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    root = tmp_path / ("r" * (180 - len(str(tmp_path)) - 1))

    result = runtime.install_managed_browser_runtime(
        root, contract=CONTRACT, runner=lambda *a, **k: pytest.fail("a download started"))

    assert not result.ok
    assert result.message.startswith("Row-Bot can't start the browser it uses: its longest file's path is")
    assert "Move Row-Bot's data folder to a shorter path of" in result.message
    assert not root.exists()
