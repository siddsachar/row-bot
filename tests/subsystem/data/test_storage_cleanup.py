"""S4: Row-Bot's own leftovers are cleaned up in the idle pass by one rule, on a scratch data folder."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

DAY = 86400.0


@pytest.fixture
def folders(tmp_path, monkeypatch):
    data, workspace = tmp_path / "data", tmp_path / "workspace"
    data.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    monkeypatch.delenv("ROW_BOT_DOWNLOADS_DIR", raising=False)
    monkeypatch.setattr("row_bot.application.conversation_creation.configured_workspace_root", lambda: workspace)
    notes: list[dict] = []
    monkeypatch.setattr("row_bot.activity_log.record", lambda call: notes.append(dict(call.decisions[0])))
    return data, workspace, notes


def _made(path: Path, days_old: float, *, folder: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if folder:
        path.mkdir()
        (path / "threads.db").write_bytes(b"x" * 10)
    else:
        path.write_bytes(b"x" * 10)
    stamp = time.time() - days_old * DAY
    os.utime(path, (stamp, stamp))
    return path


def test_of_each_kind_the_newest_three_stay_and_older_ones_past_30_days_go(folders):
    from row_bot.storage_cleanup import clean_up

    data, workspace, notes = folders
    crashes = [_made(data / "crashes" / f"crash-{index}.txt", age) for index, age in enumerate((1, 40, 50, 60, 70))]
    backups = [_made(workspace / "Backups" / f"Row-Bot backup 2026-0{index + 1}-01 1200.zip", age)
               for index, age in enumerate((31, 32, 33, 34))]
    asides = [_made(data / f"before-restore-2026010{index}", age, folder=True)
              for index, age in enumerate((90, 91, 92, 93))]
    copies = [_made(data / f"memory.db.pre-review-{index}", age) for index, age in enumerate((5, 10, 20, 25))]
    parts = [_made(data / "media" / "chat" / f"a{index}.part", age) for index, age in enumerate((1, 2, 3, 45))]
    old_name = [_made(data / f"thoth_app.log{suffix}", 400) for suffix in ("", ".prev")]
    theirs = [_made(workspace / "Backups" / "my notes.zip", 400), _made(data / "crashes.txt", 400),
              _made(workspace / "draft.part", 400), _made(data / "learning" / "run.part", 400),
              _made(data / "sandboxes" / "box-1" / "data" / "x.part", 400)]

    result = clean_up()

    assert [path.exists() for path in crashes] == [True, True, True, False, False]
    assert [path.exists() for path in backups] == [True, True, True, False]
    assert [path.exists() for path in asides] == [True, True, True, False]
    assert all(path.exists() for path in copies), "none past 30 days: all stay"
    assert [path.exists() for path in parts] == [True, True, True, False]
    assert all(path.exists() for path in old_name), "only two: the newest three stay"
    assert all(path.exists() for path in theirs), "never the person's files, Learning's or a sandbox's"
    assert result["crash reports"] == 2 and result["bytes_freed"] == 50
    assert notes == [{"stage": "decided", "label": "Cleaned up Row-Bot's old leftovers",
                      "description": "Deleted 1 copy set aside by a restore, 2 crash reports, 1 backup, "
                                     "1 unfinished temporary file (1 MB). The newest 3 of each are kept."}]


def test_nothing_old_enough_deletes_nothing_and_notes_nothing(folders):
    from row_bot.storage_cleanup import clean_up

    data, _workspace, notes = folders
    kept = [_made(data / "crashes" / f"crash-{index}.txt", 29) for index in range(6)]

    assert clean_up()["bytes_freed"] == 0
    assert all(path.exists() for path in kept) and notes == []
