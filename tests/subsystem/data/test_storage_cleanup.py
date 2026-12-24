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
    copies = [_made(data / f"memory.db.pre-review-2026010{index}-120000", 400) for index in range(1, 5)]
    parts = [_made(data / "media" / "chat" / f"a{index}.part", age) for index, age in enumerate((1, 2, 3, 45))]
    old_name = [_made(data / f"thoth_app.log{suffix}", 400) for suffix in ("", ".prev")]
    theirs = [_made(workspace / "Backups" / "my notes.zip", 400), _made(data / "crashes.txt", 400),
              _made(workspace / "draft.part", 400), _made(data / "learning" / "run.part", 400),
              _made(data / "sandboxes" / "box-1" / "data" / "x.part", 400)]

    result = clean_up()

    assert [path.exists() for path in crashes] == [True, True, True, False, False]
    assert all(path.exists() for path in backups), "the person's backups are theirs: the daily pass leaves them"
    assert [path.exists() for path in asides] == [True, True, True, False]
    assert all(path.exists() for path in copies), "these go by the date in their name, at the kept copies' sweep"
    assert [path.exists() for path in parts] == [True, True, True, False]
    assert all(path.exists() for path in old_name), "only two: the newest three stay"
    assert all(path.exists() for path in theirs), "never the person's files, Learning's or a sandbox's"
    assert result["crash reports"] == 2 and result["bytes_freed"] == 40
    assert notes == [{"stage": "decided", "label": "Cleaned up Row-Bot's old leftovers",
                      "description": "Deleted 1 copy set aside by a restore, 2 crash reports, "
                                     "1 unfinished temporary file (1 MB). The newest 3 of each are kept."}]


def test_old_backups_go_only_when_the_person_frees_them(folders):
    """An old backup zip survives the daily pass; Settings › Storage › Backups › Free up lists it, by the same
    rule, and deletes it, saying so in Activity."""
    from row_bot.storage_cleanup import BACKUPS, clean_up, counted, free_up, leftovers

    _data, workspace, notes = folders
    backups = [_made(workspace / "Backups" / f"Row-Bot backup 2026-0{index + 1}-01 1200.zip", age)
               for index, age in enumerate((1, 2, 3, 400))]

    clean_up()
    assert all(path.exists() for path in backups) and notes == []

    assert counted(leftovers(area=BACKUPS)) == [("1 backup", 10)]
    assert [item.path for item in free_up(BACKUPS)] == [backups[3]]
    assert [path.exists() for path in backups] == [True, True, True, False]
    assert notes == [{"stage": "decided", "label": "Cleaned up Row-Bot's old leftovers",
                      "description": "Deleted 1 backup (1 MB). The newest 3 of each are kept."}]


def _link(link: Path, target: Path) -> None:
    """A folder link: a symlink, or on Windows without the right to make one, a junction."""
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


def test_never_a_link_nor_what_it_points_to_nor_a_video_draft(folders, tmp_path):
    """A link named like a leftover, a link to a folder of old .part files, and video drafts' temporary files stay,
    however old, even where the rule would take the oldest of a kind."""
    from row_bot.storage_cleanup import clean_up

    data, _workspace, notes = folders
    elsewhere = tmp_path / "elsewhere"
    old_files = [_made(elsewhere / f"photo-{index}.part", 400) for index in range(4)]
    asides = [_made(data / f"before-restore-2026010{index}", 1, folder=True) for index in range(3)]
    _link(data / "before-restore-20250101", elsewhere)
    _link(data / "media" / "linked", elsewhere)
    drafts = [_made(data / "video-projects" / "chat" / f"project.json.{index}.part", 400) for index in range(4)]

    clean_up()

    assert (data / "before-restore-20250101").exists() and all(path.exists() for path in asides)
    assert all(path.exists() for path in old_files), "nothing behind a link is touched"
    assert all(path.exists() for path in drafts), "video drafts are the video projects' own"
    assert notes == []


def test_nothing_old_enough_deletes_nothing_and_notes_nothing(folders):
    from row_bot.storage_cleanup import clean_up

    data, _workspace, notes = folders
    kept = [_made(data / "crashes" / f"crash-{index}.txt", 29) for index in range(6)]

    assert clean_up()["bytes_freed"] == 0
    assert all(path.exists() for path in kept) and notes == []
