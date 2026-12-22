"""A change Row-Bot was making when it closed, or whose request failed, never stops the next one (T33)."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from uuid import uuid4

import psutil
import pytest

from row_bot import tool_configuration
from row_bot.mcp_client import config as mcp_config
from row_bot.runtime import admissions

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

KINDS = [
    ("settings.update", "settings:snapshot:computer:cloudflared.install"),
    ("channel.control", "settings:channel:slack"),
    ("goal.control", "goal:chat"),
    ("profile.mutate", "profile:writer"),
    ("insight.apply", "insight:proposal:one"),
    ("learning.pause", "learning:settings"),
    ("learning.hf_start", "learning:settings"),
    ("dream.run", "monitor:dream"),
    ("plugin.configure", "settings:plugin:weather"),
    ("plugin.lifecycle.refresh", "settings:plugin:lifecycle:marketplace"),
    ("knowledge.delete_all", "knowledge:maintenance"),
    ("custom-tool.inspect", "custom-tool:library"),
    ("developer.repository.commit", "developer-repository:chat"),
    ("mcp.configuration.save", "settings:mcp"),
    ("skill.hub.install", "settings:skill:notes"),
]
RECOVERED_ELSEWHERE = [
    ("integrations.plan", "integrations:plan:mcp:one"),
    ("workspace.undo.retained", "workspace-undo:folder:change"),
    ("mcp.auth.start", "settings:mcp"),
    ("mcp.runtime.install", "settings:mcp-runtime-install:node"),
    ("mcp.configuration.secret_migration", "settings:mcp"),
    ("plugin.lifecycle.install", "settings:plugin:lifecycle:weather"),
    ("skill.hub.maintenance", "settings:skill:notes"),
]


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    from row_bot import tasks

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(tasks, "_DB_PATH", str(tmp_path / "tasks.db"))
    monkeypatch.setattr(tasks, "_SCHEMA_READY_PATH", None)
    monkeypatch.setattr(mcp_config, "CONFIG_PATH", tmp_path / "mcp_servers.json")
    monkeypatch.setattr(mcp_config, "_config_cache", None)
    return tmp_path


def claim(kind: str, target: str, **options) -> str:
    command_id = str(uuid4())
    admissions.claim_command("person", command_id, {"command_id": command_id, "type": kind}, target,
                             exclusive_target=True, **options)
    return command_id


def by(process: tuple[int, float], monkeypatch, method, *args, **options):
    """``method`` as that process ran it, its rows left as they are."""
    with monkeypatch.context() as patch:
        patch.setattr(admissions, "_this_process", lambda: process)
        return method(*args, **options)


def gone() -> tuple[int, float]:
    # This very process id, used by an earlier process: after a Docker restart the server is pid 1 again.
    return os.getpid(), 1.0


def alive() -> tuple[int, float]:
    return os.getppid(), psutil.Process(os.getppid()).create_time()


def older_version_row(data: Path, kind: str, target: str) -> str:
    """A row as 5.5.1 writes it, also into a table this version already extended."""
    command_id = str(uuid4())
    with sqlite3.connect(data / "tasks.db") as conn:
        conn.execute("INSERT INTO client_commands(owner_id,key,command_id,target,type,verifier,status,result_json) "
                     "VALUES('person',?,?,?,?,'v','admitting','{}')", (command_id, command_id, target, kind))
    conn.close()
    return command_id


def status(command_id: str) -> str:
    return admissions.read_command_metadata("person", command_id)["status"]


@pytest.mark.parametrize("kind,target", KINDS)
def test_one_left_by_a_closed_row_bot_lets_the_next_through(kind, target, monkeypatch):
    left = by(gone(), monkeypatch, claim, kind, target)

    claim(kind, target)

    assert status(left) == "admitting"  # Neither done nor undone: nobody knows.


@pytest.mark.parametrize("kind,target", KINDS + RECOVERED_ELSEWHERE)
def test_one_another_process_runs_is_waited_for(kind, target, monkeypatch):
    by(alive(), monkeypatch, claim, kind, target)

    with pytest.raises(admissions.AdmissionError, match="operation_pending"):
        claim(kind, target)


@pytest.mark.parametrize("kind,target", RECOVERED_ELSEWHERE)
def test_one_with_its_own_recovery_waits_for_that(kind, target, monkeypatch):
    by(gone(), monkeypatch, claim, kind, target)

    admissions.close_leftovers()

    with pytest.raises(admissions.AdmissionError, match="operation_pending"):
        claim(kind, target)


def test_a_dropped_request_runs_until_its_work_ends():
    claimed, finish = threading.Event(), threading.Event()

    def install():
        claim("settings.update", "settings:snapshot:computer:cloudflared.install")
        claimed.set()
        finish.wait(10)
        raise RuntimeError("the download failed")

    def request():
        with pytest.raises(RuntimeError):
            admissions.work(install)

    thread = threading.Thread(target=request)
    thread.start()
    assert claimed.wait(10)
    with pytest.raises(admissions.AdmissionError, match="operation_pending"):
        claim("settings.update", "settings:snapshot:computer:cloudflared.install")
    finish.set()
    thread.join(10)

    claim("settings.update", "settings:snapshot:computer:cloudflared.install")


def test_start_up_closes_what_older_versions_left_and_nothing_a_live_process_runs(data, monkeypatch):
    admissions.instance_identity()
    older_version_row(data, "settings.update", "settings:snapshot:computer:cloudflared.install")
    older_version_row(data, "mcp.auth.start", "settings:mcp")
    by(alive(), monkeypatch, claim, "channel.control", "settings:channel:slack")
    with pytest.raises(admissions.AdmissionError, match="operation_pending"):
        claim("settings.update", "settings:snapshot:computer:cloudflared.install")  # Nothing says it is over.

    admissions.close_leftovers()

    claim("settings.update", "settings:snapshot:computer:cloudflared.install")
    for kind, target in (("channel.control", "settings:channel:slack"), ("mcp.auth.start", "settings:mcp")):
        with pytest.raises(admissions.AdmissionError, match="operation_pending"):
            claim(kind, target)


def test_a_store_the_last_version_made_is_read_and_healed(data):
    from row_bot import tasks

    tasks._get_conn().close()
    with sqlite3.connect(data / "tasks.db") as conn:
        conn.execute("CREATE TABLE client_commands(owner_id TEXT NOT NULL, key TEXT NOT NULL, command_id TEXT NOT NULL, "
                     "target TEXT NOT NULL, type TEXT NOT NULL, verifier TEXT NOT NULL, status TEXT NOT NULL, "
                     "result_json TEXT NOT NULL DEFAULT '{}', PRIMARY KEY(owner_id,key), UNIQUE(owner_id,command_id))")
    conn.close()
    older_version_row(data, "tool.configuration.legacy_save", "settings:tools")
    assert tool_configuration.recovery_required()

    admissions.close_leftovers()

    assert not tool_configuration.recovery_required()


def test_a_late_finisher_records_its_own_end_only(monkeypatch):
    late = by(gone(), monkeypatch, claim, "channel.control", "settings:channel:slack")
    newer = claim("channel.control", "settings:channel:slack")
    admissions.complete_command("person", newer, {"status": "completed", "running": True})

    admissions.complete_command("person", late, {"status": "completed", "running": False})

    assert admissions.receipt("person", newer)["running"] is True
    assert admissions.receipt("person", late)["running"] is False


def test_an_export_waits_only_for_another_export(monkeypatch):
    by(alive(), monkeypatch, claim, "artifact.share", "chat")
    claim("conversation.export", "chat", same_type=True)

    with pytest.raises(admissions.AdmissionError, match="operation_pending"):
        claim("conversation.export", "chat", same_type=True)


def test_checking_a_change_says_when_it_was_cut_short(monkeypatch):
    target = "settings:snapshot:computer:cloudflared.install"
    from row_bot.application.settings_commands import read_settings_receipt
    initial = {"status": "partial", "code": "settings_save_unconfirmed"}

    def check(command_id):
        return admissions.work(read_settings_receipt, command_id, owner_id="person", validate=lambda: None)

    running = by(alive(), monkeypatch, claim, "settings.update", target, initial_result=initial)
    assert check(running)["status"] == "partial"  # Still at work: its page keeps waiting.

    left = by(gone(), monkeypatch, claim, "settings.update", target + ".other", initial_result=initial)
    with pytest.raises(admissions.AdmissionError, match="operation_cut_short"):
        check(left)


@pytest.mark.parametrize("code", ["operation_pending", "operation_cut_short", "channel_test_cut_short"])
def test_its_page_gets_the_reason_not_a_failed_server(code):
    from row_bot.api.v1.routes import problem

    answer = problem(admissions.AdmissionError(code))

    assert answer.status_code == 409 and f'"code":"{code}"'.encode() in answer.body


def test_a_change_with_its_own_recovery_keeps_its_own_answer():
    """An installer that failed for good says why, each time it is asked."""
    kind, target = "mcp.runtime.install", "mcp:runtime:node"
    failed = {"status": "partial", "code": "checksum_mismatch"}
    command_id = claim(kind, target)
    admissions.complete_command("person", command_id, {"command_id": command_id, **failed})

    assert admissions.work(lambda: admissions.receipt("person", command_id)) == {"command_id": command_id, **failed}


def test_a_first_answer_that_is_uncertain_is_still_given():
    def request():
        command_id = claim("channel.control", "settings:channel:slack")
        return {"command_id": command_id, "status": "partial", "code": "channel_operation_unconfirmed"}

    first = admissions.work(request)

    assert first["code"] == "channel_operation_unconfirmed"
    with pytest.raises(admissions.AdmissionError, match="operation_cut_short"):
        admissions.work(lambda: first)


def _interrupted_save(data: Path, monkeypatch, name: str, save) -> None:
    """Row-Bot closes between setting the old settings file aside and giving the new one its name."""
    from row_bot.developer import edits

    class Closed(BaseException):
        pass

    rename = edits._rename_edit_no_replace

    def close_after(source, destination, **options):
        rename(source, destination, **options)
        raise Closed

    with monkeypatch.context() as patch:
        patch.setattr(edits, "_rename_edit_no_replace", close_after)
        with pytest.raises(Closed):
            by(gone(), monkeypatch, save)
    assert not (data / name).exists()


SAVES = {
    "tools_config.json": lambda value: tool_configuration.legacy_publish(
        tool_configuration.configuration_path(), {"global": {"choice": value}}),
    "mcp_servers.json": lambda value: mcp_config.save_config(
        {"version": 1, "enabled": value == "kept", "servers": {}}),
}


@pytest.mark.parametrize("name", SAVES)
def test_start_up_puts_back_a_settings_file_whose_save_stopped_halfway(name, data, monkeypatch):
    SAVES[name]("kept")
    before = (data / name).read_bytes()
    _interrupted_save(data, monkeypatch, name, lambda: SAVES[name]("lost"))

    admissions.close_leftovers()

    assert (data / name).read_bytes() == before
    SAVES[name]("next")
    assert (data / name).read_bytes() != before


@pytest.mark.parametrize("name", SAVES)
def test_a_save_before_start_up_never_replaces_a_missing_file_with_defaults(name, data, monkeypatch):
    SAVES[name]("kept")
    before = (data / name).read_bytes()
    _interrupted_save(data, monkeypatch, name, lambda: SAVES[name]("lost"))

    with pytest.raises(ValueError, match="revision_conflict"):  # What it was based on wasn't the saved settings.
        SAVES[name]("next")

    assert (data / name).read_bytes() == before
    SAVES[name]("next")


def test_a_kept_settings_copy_that_changed_is_not_put_back(data, monkeypatch):
    SAVES["tools_config.json"]("kept")
    _interrupted_save(data, monkeypatch, "tools_config.json", lambda: SAVES["tools_config.json"]("lost"))
    copy = next((data / ".row-bot-edit-recovery").glob("*/previous"))
    copy.write_text("{", encoding="utf-8")

    admissions.close_leftovers()

    assert not (data / "tools_config.json").exists()
    assert copy.read_text(encoding="utf-8") == "{"


def test_a_settings_file_deleted_later_stays_deleted(data, monkeypatch):
    SAVES["tools_config.json"]("kept")
    _interrupted_save(data, monkeypatch, "tools_config.json", lambda: SAVES["tools_config.json"]("lost"))
    admissions.close_leftovers()
    (data / "tools_config.json").unlink()

    admissions.close_leftovers()

    assert not (data / "tools_config.json").exists()


@pytest.mark.slow
def test_two_processes(data):
    """The other process holds the setting while it lives, and no longer."""
    script = """
import os, sys
from uuid import uuid4
from row_bot.runtime import admissions
key = str(uuid4())
admissions.claim_command("person", key, {"command_id": key, "type": "settings.update"}, "settings:one", exclusive_target=True)
print("claimed", flush=True)
sys.stdin.read()
os._exit(1)  # As a crash does: nothing is tidied.
"""
    admissions.instance_identity()
    other = subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={
        **os.environ, "ROW_BOT_DATA_DIR": str(data), "PYTHONPATH": str(Path(__file__).parents[3] / "src")})
    try:
        assert other.stdout.readline().strip() == "claimed"
        admissions.close_leftovers()
        with pytest.raises(admissions.AdmissionError, match="operation_pending"):
            claim("settings.update", "settings:one")
    finally:
        other.communicate(timeout=20)

    claim("settings.update", "settings:one")
