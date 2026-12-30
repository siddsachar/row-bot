"""A save of the shared app settings that Row-Bot never saw end (#2137): what is saved decides, nothing is saved
again, and it never stands in the way of an app it isn't about."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from row_bot.developer.edits import FileEditError
from row_bot.integrations import facts
from row_bot.mcp_client import config
from row_bot.runtime import admissions
from tests.subsystem.integrations.test_plans import item, owner  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]
SAVING = {"configuration_recovery", "change_unconfirmed", "change_in_progress"}


class Closed(BaseException):
    """Row-Bot closing at this point: nothing after it runs."""


@pytest.fixture
def two(item, owner, monkeypatch):  # noqa: F811
    """Two connections, both off, in the one settings file."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(config.CONFIG_PATH.parent))
    document = config.read_saved_configuration().document
    document["servers"]["Other"] = {**document["servers"]["Synthetic"], "enabled": False, "tools": {}}
    config.CONFIG_PATH.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(config, "_config_cache", None)
    facts.invalidate()
    assert marked() == {"Synthetic": set(), "Other": set()}
    return owner


def marked() -> dict[str, set[str]]:
    """Each connection's marks of an unfinished change, as Apps reads them."""
    facts.invalidate()
    return {row["name"]: {b["code"] for b in row["blockers"]} & SAVING for row in facts.inventory()[0]
            if row["kind"] == "mcp"}


def stops(monkeypatch, where, name, change, error=Closed):
    """``change`` while Row-Bot closes (or its disk fails) at ``name``; the next start then finds what it left."""
    def stop(*_args, **_kwargs):
        raise error()
    with monkeypatch.context() as patch:
        patch.setattr(where, name, stop)
        with pytest.raises((error, FileEditError)):
            change()


def switch_apps_off():
    """What "turn MCP off" and an import from another assistant save: the whole file."""
    config.save_config({**config.load_config(), "enabled": False})


def left() -> list[dict]:
    return admissions.read_unfinished_commands(prefixes=("settings:mcp",))["items"]


def saved_as_before(before: bytes) -> None:
    assert config.CONFIG_PATH.read_bytes() == before


@pytest.mark.parametrize("restarted", [True, False])
def test_a_whole_file_save_that_landed_marks_no_connection(two, monkeypatch, restarted):
    stops(monkeypatch, admissions, "complete_command", switch_apps_off)
    if restarted:
        admissions.close_leftovers()
    assert [row["type"] for row in left()] == ["mcp.configuration.legacy_save"]
    before = config.CONFIG_PATH.read_bytes()

    assert marked() == {"Synthetic": set(), "Other": set()}
    assert left() == []  # Over: its kept copies, keys and all, may go too.
    saved_as_before(before)
    assert config.read_saved_configuration().document["enabled"] is False


def test_a_whole_file_save_that_never_landed_marks_no_connection(two, monkeypatch):
    from row_bot.developer import edits
    before = config.CONFIG_PATH.read_bytes()
    stops(monkeypatch, edits, "_rename_edit_no_replace", switch_apps_off)
    admissions.close_leftovers()
    assert len(left()) == 1

    assert marked() == {"Synthetic": set(), "Other": set()} and left() == []
    saved_as_before(before)


def test_a_whole_file_save_that_failed_while_row_bot_runs_marks_no_connection(two, monkeypatch):
    from row_bot.developer import edits
    before = config.CONFIG_PATH.read_bytes()
    stops(monkeypatch, edits, "_rename_edit_no_replace", switch_apps_off, OSError)

    assert marked() == {"Synthetic": set(), "Other": set()} and left() == []
    saved_as_before(before)


def test_one_that_later_changes_replaced_marks_no_connection(two, monkeypatch):
    """Someone who comes from 5.5.2 has set apps up since: what they saved stays."""
    from row_bot.developer import edits
    stops(monkeypatch, edits, "_rename_edit_no_replace", switch_apps_off)
    admissions.close_leftovers()
    config.save_config({**config.load_config(), "enabled": True})
    before = config.CONFIG_PATH.read_bytes()

    assert marked() == {"Synthetic": set(), "Other": set()} and left() == []
    saved_as_before(before)


def test_the_old_file_is_put_back_before_a_half_way_save_is_over(two, monkeypatch):
    from row_bot.developer import edits
    before = config.CONFIG_PATH.read_bytes()
    move, moves = edits._rename_edit_no_replace, []

    def once(source, target, **kwargs):
        if moves:
            raise Closed
        moves.append(source)
        move(source, target, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(edits, "_rename_edit_no_replace", once)
        patch.setattr(edits.os, "link", lambda *_a, **_k: (_ for _ in ()).throw(Closed()))
        with pytest.raises(Closed):
            switch_apps_off()
    assert not config.CONFIG_PATH.exists()

    command = left()[0]
    checked = facts.reconcile_command(command["owner_id"], command["command_id"], "mcp", lambda: None)
    assert checked["settled"] and left() == []
    saved_as_before(before)


def test_a_save_still_at_work_is_waited_for(two, monkeypatch):
    """Another Row-Bot process on this folder is saving: nothing is decided for it."""
    stops(monkeypatch, admissions, "complete_command", switch_apps_off)
    monkeypatch.setattr(admissions, "_running", lambda row: True)

    assert marked() == {"Synthetic": {"change_in_progress"}, "Other": {"change_in_progress"}} and len(left()) == 1


def test_an_app_that_was_never_added_marks_no_other(two, monkeypatch):
    """Row-Bot closed while adding an app: the save names one that isn't there, and every other app was marked."""
    from row_bot.application import capability_configuration_controls as controls
    document = config.read_saved_configuration()
    command_id = str(uuid4())
    command = {"command_id": command_id, "type": "mcp.configuration.save"}
    admissions.claim_command("owner", command_id, command, "settings:mcp", exclusive_target=True)
    admissions.command_progress("owner", command_id, {"command_id": command_id, "status": "admitting",
        "_mcp_configuration": {"server_ids": [controls._server_id("Never added")], "affected_names": ["Never added"],
                               "operation": "create", "target": None, "process": {"pid": 1, "birth": 1.0}}})
    admissions._RUNNING.clear()
    admissions.close_leftovers()

    assert marked() == {"Synthetic": set(), "Other": set()}
    assert config.read_saved_configuration() == document


def test_a_save_cut_short_before_it_named_an_app_marks_none(two):
    before = config.CONFIG_PATH.read_bytes()
    command_id = str(uuid4())
    admissions.claim_command("owner", command_id, {"command_id": command_id, "type": "mcp.configuration.save"},
                             "settings:mcp", exclusive_target=True)
    admissions._RUNNING.clear()
    admissions.close_leftovers()

    assert marked() == {"Synthetic": set(), "Other": set()} and left() == []
    saved_as_before(before)
