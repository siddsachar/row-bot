"""``row-bot --version`` and ``--help``: they print and exit 0, before anything is loaded or written."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from row_bot import launcher
from row_bot.version import __version__

pytestmark = [pytest.mark.subsystem, pytest.mark.installer, pytest.mark.platform]


def _contents(folder: Path) -> dict[str, int]:
    return {str(path.relative_to(folder)): path.stat().st_size for path in folder.rglob("*") if path.is_file()}


@pytest.mark.parametrize("word, said", [("--version", f"Row-Bot {__version__}\n"), ("--help", "usage: "),
                                        ("-h", "usage: ")])
def test_it_prints_exits_0_and_writes_nothing(capsys, word, said):
    data_dir = Path(os.environ["ROW_BOT_DATA_DIR"])
    before = _contents(data_dir)

    with pytest.raises(SystemExit) as stopped:
        launcher.main([word])

    assert stopped.value.code == 0
    assert capsys.readouterr().out.startswith(said)
    assert _contents(data_dir) == before
