"""``row-bot --version``: prints the version and exits 0, before anything is loaded or written."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from row_bot import launcher
from row_bot.version import __version__

pytestmark = [pytest.mark.subsystem, pytest.mark.installer, pytest.mark.platform]


def _contents(folder: Path) -> dict[str, int]:
    return {str(path.relative_to(folder)): path.stat().st_size for path in folder.rglob("*") if path.is_file()}


def test_version_prints_the_version_exits_0_and_writes_nothing(capsys):
    data_dir = Path(os.environ["ROW_BOT_DATA_DIR"])
    before = _contents(data_dir)

    with pytest.raises(SystemExit) as stopped:
        launcher.main(["--version"])

    assert stopped.value.code == 0
    assert capsys.readouterr().out.strip() == f"Row-Bot {__version__}"
    assert _contents(data_dir) == before
