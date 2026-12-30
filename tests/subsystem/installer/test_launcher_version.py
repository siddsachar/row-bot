"""``row-bot --version`` and ``--help``: they print and exit 0, before anything is loaded or written."""

from __future__ import annotations

import pytest

from row_bot.version import __version__

pytestmark = [pytest.mark.subsystem, pytest.mark.installer, pytest.mark.platform]


@pytest.mark.parametrize("word, said", [("--version", f"Row-Bot {__version__}\n"), ("--help", "usage: "),
                                        ("-h", "usage: ")])
def test_it_prints_exits_0_and_writes_nothing(capsys, tmp_path, reload_for_data_dir, word, said):
    # A folder of its own: work of an earlier test may still be writing to the session's.
    data_dir = tmp_path / "data"
    [launcher] = reload_for_data_dir(data_dir, "row_bot.launcher")
    before = sorted(tmp_path.rglob("*"))

    with pytest.raises(SystemExit) as stopped:
        launcher.main([word])

    assert stopped.value.code == 0
    assert capsys.readouterr().out.startswith(said)
    assert sorted(tmp_path.rglob("*")) == before
    assert [path for path in before if path.is_file()] == []
