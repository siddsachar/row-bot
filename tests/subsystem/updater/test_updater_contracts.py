from __future__ import annotations


import pytest


pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _reload_updater(reload_for_data_dir, tmp_path):
    (updater,) = reload_for_data_dir(tmp_path, "row_bot.updater")
    return updater


def test_updater_manifest_and_version_contracts(tmp_path, reload_for_data_dir) -> None:
    updater = _reload_updater(reload_for_data_dir, tmp_path)

    assert updater.compare_versions("3.17.0", "3.18.0") > 0
    assert updater.compare_versions("3.17.0", "3.17.0") == 0
    assert updater.compare_versions("3.17.0", "3.16.5") < 0
    assert updater.compare_versions("not-a-version", "3.18.0") == 0

    body = (
        "# Notes\n\n<!-- row-bot-update-manifest -->\n"
        "```manifest\nschema: 1\nfiles:\n"
        "  Row-Bot-3.18.0-Windows-x64.exe: sha256=" + "a" * 64 + "\n"
        "  Row-Bot-3.18.0-macOS-arm64.dmg: sha256=" + "b" * 64 + "\n"
        "```\n"
    )
    parsed = updater.parse_manifest(body)
    assert parsed["Row-Bot-3.18.0-Windows-x64.exe"] == "a" * 64
    assert parsed["Row-Bot-3.18.0-macOS-arm64.dmg"] == "b" * 64
    assert updater.parse_manifest("") == {}
    assert updater.parse_manifest("plain release notes, no manifest") == {}
    assert updater.parse_manifest("<!-- row-bot-update-manifest -->\n```manifest\nfiles:\n  bad-line\n```\n") == {}


def test_update_state_persists_skipped_versions(tmp_path, reload_for_data_dir) -> None:
    updater = _reload_updater(reload_for_data_dir, tmp_path)

    state = updater.get_update_state()
    assert state.channel == "stable"
    updater.skip_version("9.9.9")

    updater._state = None
    reloaded = updater.get_update_state()
    assert "9.9.9" in reloaded.skipped_versions


def test_update_status_tool_self_knowledge_and_manifest_helpers(tmp_path, reload_for_data_dir) -> None:
    updater = _reload_updater(reload_for_data_dir, tmp_path)
    from scripts.append_sha_manifest import build_manifest_block, merge_into_body

    summary = updater.summary_for_status()
    for key in (
        "current_version",
        "channel",
        "auto_check",
        "last_check",
        "last_success",
        "update_available",
        "available_version",
        "skipped_versions",
        "dev_install",
    ):
        assert key in summary
    assert isinstance(summary["update_available"], bool)
    assert isinstance(summary["skipped_versions"], list)

    block = build_manifest_block({"a.exe": "a" * 64, "b.dmg": "b" * 64})
    merged = merge_into_body("# Notes", block)
    updated = merge_into_body(merged, build_manifest_block({"new.exe": "c" * 64}))
    assert updated.count("<!-- row-bot-update-manifest -->") == 1
    assert "new.exe" in updated
    assert "a.exe" not in updated


def test_an_updates_download_card_says_download_and_its_restart_card_keeps_approve(monkeypatch) -> None:
    """The first only downloads; the second restarts Row-Bot, which "Download" wouldn't say."""
    from types import SimpleNamespace

    from row_bot import updater
    from row_bot.tools import updater_tool

    cards: list[dict] = []
    release = SimpleNamespace(version="9.9.9", html_url="https://example.invalid/release", asset_size=0)
    ready = {"version": ""}
    monkeypatch.setattr(updater_tool, "external_mode", lambda: False, raising=False)
    monkeypatch.setattr(updater, "is_dev_install", lambda: False)
    monkeypatch.setattr(updater, "get_engine", lambda: object())
    monkeypatch.setattr(updater, "ready_update", lambda: ready["version"])
    monkeypatch.setattr(updater, "get_update_state", lambda: SimpleNamespace(available=release))
    monkeypatch.setattr(updater_tool, "gate_action", lambda payload, **_: cards.append(payload) or "not now")

    updater_tool._install_update()
    ready["version"] = "9.9.9"
    updater_tool._install_update()

    assert [(card["label"], card.get("approve_verb", "")) for card in cards] == [
        ("Download Row-Bot v9.9.9", "Download"), ("Restart Row-Bot to install v9.9.9", "")]


def test_updater_tool_and_status_query_are_registered(tmp_path, reload_for_data_dir) -> None:
    _reload_updater(reload_for_data_dir, tmp_path)
    from row_bot.tools import registry
    from row_bot.tools.row_bot_status_tool import _QUERY_HANDLERS

    tool = registry.get_tool("row_bot_updater")
    assert tool is not None
    tool_names = {tool.name for tool in tool.as_langchain_tools()}
    assert {"row_bot_check_for_updates", "row_bot_install_update"} <= tool_names

    assert "updates" in _QUERY_HANDLERS
    assert "**Updates**" in _QUERY_HANDLERS["updates"]()
