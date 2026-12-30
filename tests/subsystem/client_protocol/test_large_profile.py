"""The made-up large profile (``scripts/dev/make_large_profile.py``) that Projects' timing checks and rollback
rehearsal run on: its 200-chat slice builds with every kind of chat, and the script never opens a real profile."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from scripts.dev import make_large_profile

pytestmark = pytest.mark.subsystem

ROOT = Path(__file__).resolve().parents[3]


def test_it_refuses_the_real_profile_and_a_folder_that_already_holds_something(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    for folder in (home / ".row-bot", home / ".row-bot" / "inside", home):
        monkeypatch.setenv("ROW_BOT_DATA_DIR", str(folder))
        with pytest.raises(SystemExit, match="real Row-Bot profile"):
            make_large_profile._require_scratch()
    used = tmp_path / "used"
    used.mkdir()
    (used / "threads.db").write_bytes(b"someone's chats")
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(used))
    with pytest.raises(SystemExit, match="not empty"):
        make_large_profile._require_scratch()
    monkeypatch.delenv("ROW_BOT_DATA_DIR")
    with pytest.raises(SystemExit, match="Set ROW_BOT_DATA_DIR"):
        make_large_profile._require_scratch()
    assert (used / "threads.db").read_bytes() == b"someone's chats"


@pytest.mark.slow
def test_the_200_chat_slice_builds_every_kind_of_chat_with_their_messages_and_memories(tmp_path):
    profile = tmp_path / "profile"
    env = {name: value for name, value in os.environ.items() if not name.startswith("ROW_BOT_")}
    env.update(ROW_BOT_DATA_DIR=str(profile), PYTHONPATH=str(ROOT / "src"), PYTHONIOENCODING="utf-8")
    finished = subprocess.run([sys.executable, str(ROOT / "scripts" / "dev" / "make_large_profile.py"),
                               "--chats", "200"], cwd=ROOT, env=env, capture_output=True, text=True,
                              encoding="utf-8", timeout=600, check=False)
    assert finished.returncode == 0, finished.stderr[-4000:]
    counts = json.loads((profile / "synthetic-profile.json").read_text(encoding="utf-8"))

    with closing(sqlite3.connect(profile / "threads.db")) as conn:
        def count(where: str) -> int:
            return conn.execute(f"SELECT COUNT(*) FROM thread_meta WHERE {where}").fetchone()[0]

        assert count("1=1") == sum(counts["chats"].values()) == 200
        assert count("COALESCE(project_id, '') != ''") == counts["chats"]["design"] == 20
        assert count("thread_type = 'code'") == counts["chats"]["code"] == 10
        assert count("thread_type = 'agent_child'") == counts["chats"]["delegated"] == 4
        assert count("incognito = 1") == counts["chats"]["incognito"] == 3
        assert count("COALESCE(forked_from_id, '') != ''") == counts["chats"]["fork"] == 2
        assert count("COALESCE(pinned_at, '') != ''") == 10
        assert count("COALESCE(deleted_at, '') != ''") == counts["held_for_undo"] == 3
        kinds = {item["kind"] for (raw,) in conn.execute(
            "SELECT resource_bindings_json FROM thread_meta WHERE resource_bindings_json != ''")
            for item in json.loads(raw)}
        assert kinds == {"workspace", "artifact"}
        # Every chat has messages, and they are spread over most of a year, as a real profile's are.
        with_messages = conn.execute("SELECT COUNT(DISTINCT thread_id) FROM checkpoints").fetchone()[0]
        assert with_messages == 200
        first, last = conn.execute("SELECT MIN(updated_at), MAX(updated_at) FROM thread_meta "
                                   "WHERE thread_id LIKE 'syn%'").fetchone()
        assert first[:7] == "2026-01" and last[:7] in {"2026-11", "2026-12"}
    with closing(sqlite3.connect(profile / "memory.db")) as conn:
        assert conn.execute("SELECT COUNT(*) FROM entities WHERE json_extract(properties, '$.source_thread_id') "
                            "IS NOT NULL").fetchone()[0] == counts["memories"] == 400
        assert conn.execute("SELECT COUNT(*) FROM relations").fetchone()[0] == counts["relations"] > 500
    # Row-Bot's start then finishes the deletes it holds, without an error.
    start = ("from datetime import datetime, timedelta, timezone; from row_bot.thread_cleanup import "
             "finish_held_deletions as finish; print('removed', finish(now=datetime.now(timezone.utc) + "
             "timedelta(minutes=1)))")
    started = subprocess.run([sys.executable, "-c", start], cwd=ROOT, env=env, capture_output=True, text=True,
                             encoding="utf-8", timeout=300, check=False)
    assert started.returncode == 0, started.stderr[-4000:]
    assert "removed 3" in started.stdout and "Traceback" not in started.stderr
    assert counts["documents"] == 10 and counts["workflows"] == 2 and counts["code_folders"] == 2
