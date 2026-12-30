"""U108: a profile an earlier Row-Bot restored a backup into may be damaged, and nothing said so.

Its databases are read once with SQLite's own check, in a quiet moment, and never changed. What is damaged is said in
Monitor and in Settings › Storage until it is sound again or the person dismisses it.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest

from row_bot import profile_restore, restored_data, status_checks
from row_bot.application import client_data_backup, client_diagnosis
from tests.subsystem.client_protocol.test_protocol_security import _native_proof, client_app

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

BACKUP = "Row-Bot backup 2026-12-28 1709.zip"
SENTENCE = "Your workflows were damaged when an earlier Row-Bot restored a backup. Settings › Storage says what to do."


def _database(path: Path, *, damaged: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE rows (words TEXT, number INTEGER, UNIQUE (words, number))")
        conn.executemany("INSERT INTO rows VALUES ('words', ?)", [(number,) for number in range(300)])
        conn.commit()
        if damaged:  # An index that misses rows of its table, as the restores left them.
            conn.execute("PRAGMA writable_schema=ON")
            conn.execute("UPDATE sqlite_schema SET sql = 'CREATE TABLE rows (words TEXT, number INTEGER)'"
                         " WHERE name = 'rows'")
            conn.execute("DELETE FROM sqlite_schema WHERE type = 'index'")
            conn.commit()
    if damaged:
        size = path.stat().st_size
        with open(path, "r+b") as file:  # And a page that is not one any more.
            file.seek(size - 4096)
            file.write(b"\x99" * 4096)
    return path


@pytest.fixture
def data(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(folder))
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.setattr(client_diagnosis, "_scheduler", None)
    for name in ("threads.db", "tasks.db", "tracker/tracker.db"):
        _database(folder / name)
    return folder


def _restored(data: Path, stamp: str = "20261228-171500", *, said: bool = True, whole: bool = False) -> None:
    (data / f"{profile_restore.ASIDE_PREFIX}{stamp}").mkdir()
    if said:
        (data / profile_restore.RESULT_FILE).write_text(json.dumps({
            "status": "applied", "applied_at": "2026-12-28T17:15:00", "source_name": BACKUP,
            "kept_aside": f"{profile_restore.ASIDE_PREFIX}{stamp}", **({"databases_whole": True} if whole else {}),
        }), encoding="utf-8")


@pytest.fixture
def reads(monkeypatch) -> list[str]:
    seen: list[str] = []
    real = restored_data._is_damaged
    monkeypatch.setattr(restored_data, "_is_damaged", lambda path: seen.append(path.name) or real(path))
    return seen


def test_without_a_restore_nothing_is_read_or_kept(data, reads):
    assert restored_data.check() is None
    assert reads == [] and not (data / restored_data.FILE).exists()


def test_a_sound_restored_profile_is_read_once_and_nothing_is_said(data, reads):
    _restored(data)
    before = {path: path.read_bytes() for path in data.rglob("*.db")}
    assert restored_data.check() is None
    assert sorted(reads) == ["tasks.db", "threads.db", "tracker.db"]
    assert restored_data.check() is None
    assert len(reads) == 3, "it is remembered that it was done"
    assert {path: path.read_bytes() for path in data.rglob("*.db")} == before
    assert status_checks.check_restored_data() == []


@pytest.mark.parametrize("said", [True, False])
def test_a_damaged_database_is_said_with_what_is_known_of_the_restore(data, said):
    _restored(data, said=said)
    damaged = _database(data / "tasks.db", damaged=True)
    before = damaged.read_bytes()
    assert restored_data.check() == {
        "holds": ["workflows"], "source_name": BACKUP if said else "",
        "restored_at": "2026-12-28T17:15:00", "in_the_backup": False}
    [result] = status_checks.check_restored_data()
    assert (result.name, result.status, result.detail) == ("Restored data", "error", SENTENCE)
    assert damaged.read_bytes() == before, "never repaired by itself"


def test_an_index_that_doesnt_fit_its_table_is_damage(data):
    """What most of the damaged databases had. SQLite's quick check doesn't see this in every version."""
    _restored(data)
    with closing(sqlite3.connect(data / "threads.db")) as conn:
        conn.execute("CREATE INDEX by_number ON rows (number)")
        conn.execute("PRAGMA writable_schema=ON")
        conn.execute("UPDATE sqlite_schema SET sql = 'CREATE INDEX by_number ON rows (words)'"
                     " WHERE name = 'by_number'")
        conn.commit()
    with closing(sqlite3.connect(data / "threads.db")) as conn:
        assert conn.execute("PRAGMA quick_check").fetchall() == [("ok",)]
    assert restored_data.check()["holds"] == ["chats"]


def test_the_backups_name_is_kept_when_the_restores_own_words_are_put_away_first(data):
    _restored(data)
    _database(data / "tasks.db", damaged=True)
    client_data_backup.dismiss_result()
    assert profile_restore.result(data) is None
    assert restored_data.check()["source_name"] == BACKUP


def test_a_database_that_cant_be_read_now_isnt_called_damaged_and_is_tried_again(data, reads):
    _restored(data)
    _database(data / "tasks.db", damaged=True)
    with closing(sqlite3.connect(data / "threads.db")) as conn:
        conn.execute("PRAGMA locking_mode=EXCLUSIVE")
        conn.execute("BEGIN EXCLUSIVE")
        assert restored_data.check()["holds"] == ["workflows"]
    reads.clear()
    assert restored_data.check()["holds"] == ["workflows"]
    assert sorted(reads) == ["tasks.db", "threads.db"]
    reads.clear()
    restored_data.check()
    assert reads == ["tasks.db"], "only what is damaged is looked at again"


def test_it_goes_when_the_data_is_sound_again_or_another_restore_gave_sound_data(data):
    _restored(data)
    _database(data / "tasks.db", damaged=True)
    assert restored_data.check()
    _database(data / "tasks.db")
    assert restored_data.check() is None and restored_data.found() is None

    _database(data / "threads.db", damaged=True)
    assert restored_data.check() is None, "what was sound after the restore isn't the restore's"
    _restored(data, "20261229-080000", whole=True)
    assert restored_data.check()["in_the_backup"] is True
    assert restored_data.words(restored_data.found()).startswith(
        "Your chats are damaged, and were in the backup you restored.")
    _database(data / "threads.db")
    _restored(data, "20261230-080000", whole=True)
    assert restored_data.check() is None


def test_one_thing_and_several_are_said_as_people_say_them():
    shown = {"source_name": "", "restored_at": "", "in_the_backup": False}
    assert restored_data.words({**shown, "holds": ["usage history"]}).startswith(
        "Your usage history was damaged when")
    assert restored_data.words({**shown, "holds": ["chats", "workflows", "memories"]}).startswith(
        "Your chats, workflows and memories were damaged when")


def test_monitor_and_storage_say_it_until_it_is_dismissed(data):
    _restored(data)
    _database(data / "tasks.db", damaged=True)
    client_diagnosis._record(client_diagnosis._results((status_checks.check_restored_data,), network=False))
    [problem] = client_diagnosis.attention_problems()
    assert problem["detail"] == SENTENCE
    assert problem["fix"]["href"] == "/settings/storage#restored-data"

    client, _, _ = client_app()
    with client:
        _proof, headers = _native_proof(client)
        shown = client.get("/api/v1/storage", headers=headers).json()["restored_damage"]
        assert shown == {"holds": ["workflows"], "source_name": BACKUP, "restored_at": "2026-12-28T17:15:00",
                         "in_the_backup": False}
        answer = client.delete("/api/v1/storage/restored-damage",
                               headers={**headers, "Idempotency-Key": str(uuid4())})
        assert answer.status_code == 200, answer.text
        assert answer.json()["restored_damage"] is None
    assert client_diagnosis.attention_problems() == []
    assert status_checks.check_restored_data() == [], "and it stays away"


def test_nothing_waits_for_it_a_busy_row_bot_puts_it_off(data, monkeypatch, reads):
    monkeypatch.setattr(status_checks, "LOCAL_CHECKS", (status_checks.check_restored_data,))
    monkeypatch.setattr("row_bot.memory_extraction.is_app_idle", lambda *_: False)
    _restored(data)
    _database(data / "tasks.db", damaged=True)
    client_diagnosis.run_local_checks()
    assert reads == []
    monkeypatch.setattr("row_bot.memory_extraction.is_app_idle", lambda *_: True)
    client_diagnosis.run_local_checks()
    assert [check["id"] for check in client_diagnosis.read_system_health()["checks"]] == ["restored-data"]
    _database(data / "tasks.db")
    client_diagnosis.run_local_checks()
    assert client_diagnosis.read_system_health()["checks"] == []
