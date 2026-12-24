"""Row-Bot backs up when asked in a chat (row_bot_update_setting 'back_up_now'): the same backup as Settings › Data's
Back up, into the workspace's Backups folder on this computer and nowhere else, approved by the chat's level. Its
Undo deletes the one file it made, and only while it's still that file.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from row_bot import self_settings
from row_bot.application import client_data_backup as data
from row_bot.application import profile_backup
from row_bot.application.conversation_traces import _setting_change_specialization
from tests.subsystem.tools.test_row_bot_update_setting import level, person  # noqa: F401

pytestmark = pytest.mark.subsystem

SECRET = "sk-SYNTHETIC-never-archived"


@pytest.fixture
def places(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "tools_config.json").write_text('{"enabled": ["web_search"]}', encoding="utf-8")
    (profile / "api_keys.json").write_text(f'{{"openai": "{SECRET}"}}', encoding="utf-8")
    workspace = tmp_path / "Row-Bot"
    workspace.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(profile))
    monkeypatch.setattr("row_bot.agent.clear_agent_cache", lambda: None)
    monkeypatch.setattr(data, "_workspace", lambda: workspace)
    data._JOB.clear()
    yield profile, workspace / "Backups"
    data._JOB.clear()


def _undo(answer: str) -> tuple[str, str]:
    found = self_settings.parse_undo(answer)
    assert found is not None, answer
    return self_settings.undo(found["setting"], found["value"], found["now"])


def test_back_up_now_writes_one_local_zip_as_settings_does_and_says_where(places, level, person):  # noqa: F811
    profile, backups = places

    answer = self_settings.change("back_up_now", "now")

    [card] = person["cards"]
    assert card["label"] == "Back up now" and card["change"]["where"] == "Settings › Data › Back up and restore"
    # Asked as itself, "Back up now?" with a Back up button; its Undo keeps the change's own words.
    assert (card["change"]["before"], card["change"]["after"]) == ("", "Back up now")
    assert card["change"]["action"] == {"verb": "Back up", "doing": "Backing up…", "declined": "No backup was made."}
    [made] = list(backups.iterdir())
    assert answer.startswith(f"Backed up to Row-Bot › Backups › {made.name} on this computer")
    with zipfile.ZipFile(made) as archive:
        assert not any(SECRET.encode() in archive.read(name) for name in archive.namelist())
    view = data.read_state()
    assert view["job"]["status"] == "completed" and view["last_backup_name"] == made.name


def test_its_undo_deletes_only_the_file_it_made(places, level, person):  # noqa: F811
    profile, backups = places
    earlier = profile_backup.create_backup(profile, backups)["path"]  # Made from Settings › Data.
    (backups / "notes.txt").write_text("the person's own", encoding="utf-8")

    answer = self_settings.change("back_up_now", "now")
    made = [path for path in backups.iterdir() if str(path) != earlier and path.suffix == ".zip"]
    assert len(made) == 1

    status, words = _undo(answer)

    assert status == "undone" and words.startswith("Undone: deleted the backup Row-Bot made")
    assert not made[0].exists()
    card = _setting_change_specialization("row_bot_update_setting", answer).setting_change
    assert card["after"].startswith("Backed up to ") and card["action"]["verb"] == "Back up"  # What its step's card says.
    assert sorted(path.name for path in backups.iterdir()) == sorted(["notes.txt", Path(earlier).name])
    assert data.read_state()["last_backup_name"] is None, "the page no longer offers a backup that's gone"


def test_row_bot_asked_to_undo_it_asks_to_delete_that_file_by_name(places, level, person):  # noqa: F811
    _profile, backups = places
    found = self_settings.parse_undo(self_settings.change("back_up_now", "now"))
    [made] = list(backups.iterdir())
    person["answer"] = False

    assert self_settings.change("back_up_now", found["value"]) == "The backup was kept."

    card = person["cards"][-1]  # "Delete the backup Row-Bot made?", naming the file, with a Delete button.
    assert (card["change"]["before"], card["change"]["after"]) == ("", "Delete the backup Row-Bot made")
    assert made.name in card["description"]
    assert card["change"]["action"] == {"verb": "Delete", "doing": "Deleting the backup…",
                                        "declined": "The backup was kept."}
    assert made.exists()


def test_deleting_it_offers_no_undo_because_the_file_is_gone(places, level, person):  # noqa: F811
    """Found live: after "Undo that", the step said "Changed Back up and restore to Deleted", with an Undo that
    could never bring the file back."""
    _profile, backups = places
    found = self_settings.parse_undo(self_settings.change("back_up_now", "now"))

    answer = self_settings.change("back_up_now", found["value"])

    assert "Deleted the backup Row-Bot made" in answer and not list(backups.iterdir())
    assert self_settings.parse_undo(answer) is None
    assert _setting_change_specialization("row_bot_update_setting", answer) is None


def test_its_undo_leaves_a_file_that_changed_since(places, level, person):  # noqa: F811
    _profile, backups = places
    answer = self_settings.change("back_up_now", "now")
    [made] = list(backups.iterdir())
    made.write_bytes(made.read_bytes() + b"more")

    status, _words = _undo(answer)

    assert status != "undone" and made.exists()


@pytest.mark.parametrize("place", ["D:/OneDrive/Backups", "s3://bucket/row-bot", "google drive", "~/Dropbox"])
def test_row_bot_backs_up_nowhere_else(places, level, person, place):  # noqa: F811
    _profile, backups = places

    answer = self_settings.change("back_up_now", place)

    assert "backs up nowhere else" in answer
    assert person["cards"] == [] and not backups.exists()


def test_the_undo_value_never_deletes_another_file(places, level, person):  # noqa: F811
    profile, backups = places
    earlier = profile_backup.create_backup(profile, backups)
    for value in (f"delete:{earlier['name']}", "delete:" + "0" * 32, "delete:../profile"):
        assert "left alone" in self_settings.change("back_up_now", value)
    assert (backups / earlier["name"]).exists() and person["cards"] == []


def test_a_backup_already_running_is_said_and_none_is_added(places, level, person):  # noqa: F811
    _profile, backups = places
    data._JOB.update(kind="backup", status="running")

    answer = self_settings.change("back_up_now", "now")

    assert answer == "A backup or restore is already running; Settings › Data shows it."
    assert not backups.exists() or not any(backups.iterdir())


def test_with_no_workspace_folder_nothing_is_asked_or_made(places, level, person, monkeypatch):  # noqa: F811
    monkeypatch.setattr(data, "_workspace", lambda: None)

    answer = self_settings.change("back_up_now", "now")

    assert "no workspace folder" in answer and "/settings/system#workspace-folder" in answer
    assert person["cards"] == []


def test_a_declined_backup_makes_nothing(places, level, person):  # noqa: F811
    _profile, backups = places
    person["answer"] = False

    assert self_settings.change("back_up_now", "now") == "No backup was made."
    assert not backups.exists()


def test_without_room_it_says_the_sizes_before_the_card_and_makes_nothing(places, level, person, monkeypatch):  # noqa: F811
    from row_bot import disk_space

    _profile, backups = places
    monkeypatch.setattr(disk_space, "free_bytes", lambda _path: 5_000_000)

    answer = self_settings.change("back_up_now", "now")

    assert answer.startswith("There isn't room for a backup: Needs 1.1 GB, 5 MB free on ")
    assert "/settings/storage" in answer and person["cards"] == [] and not backups.exists()


def test_a_disk_that_fills_while_the_card_waits_writes_nothing_and_says_the_sizes(places, level, person,  # noqa: F811
                                                                                  monkeypatch):
    from row_bot import disk_space

    _profile, backups = places
    room = {"free": 50 * 1024**3}
    monkeypatch.setattr(disk_space, "free_bytes", lambda _path: room["free"])
    original = person.copy()

    def answer_then_fill(payload):
        original["cards"].append(payload)
        room["free"] = 5_000_000  # Something else filled the disk meanwhile.
        return True

    import langgraph.types

    monkeypatch.setattr(langgraph.types, "interrupt", answer_then_fill)

    answer = self_settings.change("back_up_now", "now")

    assert answer.startswith("There wasn't room for the backup, so nothing was written. Needs ")
    assert not backups.exists() or not any(backups.iterdir())


def test_a_disk_full_part_way_leaves_no_partial_file(places, level, person, monkeypatch):  # noqa: F811
    import errno

    _profile, backups = places

    def full(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(zipfile.ZipFile, "writestr", full)

    answer = self_settings.change("back_up_now", "now")

    assert answer.startswith("The backup didn't finish")
    assert not any(backups.iterdir()), "no .zip and no .zip.partial"
