from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest


pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _reload_updater(reload_for_data_dir, tmp_path):
    (updater,) = reload_for_data_dir(tmp_path, "row_bot.updater")
    return updater


def _release(version: str, *, prerelease: bool = False, asset_name: str = "Row-Bot-9.0.0-Windows-x64.exe") -> dict:
    body = (
        "# Release notes\n\n"
        "- deterministic updater coverage\n\n"
        "<!-- row-bot-update-manifest -->\n"
        "```manifest\nschema: 1\nfiles:\n"
        f"  {asset_name}: sha256={'a' * 64}\n"
        "```\n"
    )
    return {
        "tag_name": f"v{version}",
        "prerelease": prerelease,
        "published_at": "2026-06-23T12:00:00Z",
        "html_url": f"https://github.com/siddsachar/row-bot/releases/tag/v{version}",
        "body": body,
        "assets": [
            {
                "name": asset_name,
                "size": 123,
                "browser_download_url": f"https://github.com/siddsachar/row-bot/releases/download/v{version}/{asset_name}",
            }
        ],
    }


def test_import_and_cached_read_do_not_create_a_fresh_profile(tmp_path, reload_for_data_dir) -> None:
    profile = tmp_path / "fresh-profile"
    updater = _reload_updater(reload_for_data_dir, profile)
    assert not profile.exists()
    assert updater.get_update_state().available is None
    assert not profile.exists()


def test_load_state_normalizes_invalid_fields_and_state_mutators_notify(tmp_path, reload_for_data_dir) -> None:
    updater = _reload_updater(reload_for_data_dir, tmp_path)
    updater._CONFIG_PATH.write_text(
        json.dumps(
            {
                "channel": "nightly",
                "auto_check": False,
                "check_interval_hours": 0,
                "last_check": "2026-06-23T00:00:00+00:00",
                "last_success": "2026-06-23T01:00:00+00:00",
                "skipped_versions": ["8.0.0", 9],
                "dismissed_banner_versions": ["7.0.0", None],
            }
        ),
        encoding="utf-8",
    )
    updater._state = None
    state = updater.get_update_state()
    assert state.skipped_versions == ["8.0.0"]
    seen: list[tuple[str, list[str], list[str], object]] = []
    unsubscribe = updater.subscribe(
        lambda st: seen.append((st.channel, list(st.skipped_versions), list(st.dismissed_banner_versions), st.available))
    )
    state.available = updater.UpdateInfo(
        version="9.0.0",
        channel="stable",
        published_at="",
        notes_md="",
        notes_summary="",
        asset_name="Row-Bot-9.0.0-Windows-x64.exe",
        asset_url="https://github.com/siddsachar/row-bot/releases/download/v9.0.0/Row-Bot-9.0.0-Windows-x64.exe",
        asset_size=1,
        sha256="a" * 64,
        html_url="",
        is_prerelease=False,
    )

    updater.skip_version("9.0.0")
    updater.dismiss_banner("9.0.0")
    unsubscribe()

    assert state.channel == "stable"
    assert state.auto_check is False
    assert state.check_interval_hours == 1
    # Skipping the offered release makes it the only skip that matters (B261).
    assert state.skipped_versions == ["9.0.0"]
    assert state.dismissed_banner_versions[:1] == ["7.0.0"]
    assert seen[-1] == ("stable", ["9.0.0"], ["7.0.0", "9.0.0"], None)


def test_parse_release_selects_platform_asset_and_summarizes_notes(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    updater = _reload_updater(reload_for_data_dir, tmp_path)
    monkeypatch.setattr(updater.platform, "system", lambda: "Windows")

    info = updater._parse_release(_release("9.0.0"), "stable")

    assert info is not None
    assert info.version == "9.0.0"
    assert info.asset_name == "Row-Bot-9.0.0-Windows-x64.exe"
    assert info.sha256 == "a" * 64
    assert "deterministic updater coverage" in info.notes_summary
    assert "manifest" not in info.notes_summary.lower()
    assert updater._parse_release({"tag_name": "v9.0.0", "assets": []}, "stable") is None
    assert updater._parse_release({**_release("9.0.0"), "tag_name": ""}, "stable") is None


def test_check_for_updates_filters_channel_versions_and_fetch_failures(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    updater = _reload_updater(reload_for_data_dir, tmp_path)
    monkeypatch.setattr(updater.platform, "system", lambda: "Windows")
    monkeypatch.setattr(updater, "__version__", "4.0.0")
    state = updater.get_update_state()
    state.channel = "beta"
    releases = [
        _release("4.1.0"),
        _release("4.2.0", prerelease=True),
        _release("3.9.0"),
    ]
    monkeypatch.setattr(updater, "_fetch_releases_payload", lambda _channel: releases)

    best = updater.check_for_updates(force=True)

    assert best is not None
    assert best.version == "4.2.0"
    assert updater.get_update_state().available is best
    assert updater.get_update_state().last_success is not None

    monkeypatch.setattr(updater, "_fetch_releases_payload", lambda _channel: None)
    assert updater.check_for_updates(force=True) is best


def test_a_skip_only_holds_back_the_release_on_offer(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    """B261: skips of old or never-offered versions were listed for good."""
    (updater,) = reload_for_data_dir(tmp_path, "row_bot.updater")
    monkeypatch.setattr(updater.platform, "system", lambda: "Windows")
    monkeypatch.setattr(updater, "__version__", "4.0.0")
    state = updater.get_update_state()
    # Old, installed, never offered, and the release on offer.
    state.skipped_versions = ["3.9.0", "4.0.0", "9.9.9", "4.3.0"]
    releases = [_release("4.1.0"), _release("4.3.0")]
    monkeypatch.setattr(updater, "_fetch_releases_payload", lambda _channel: releases)
    # Until a check says which release is on offer, leftovers are not shown.
    assert updater.skipped_release() is None

    # The newest release is skipped, so nothing older is offered instead.
    assert updater.check_for_updates(force=True) is None
    assert state.skipped_versions == ["4.3.0"]
    assert updater.skipped_release() == "4.3.0"
    saved = json.loads(updater._CONFIG_PATH.read_text(encoding="utf-8"))
    assert saved["skipped_versions"] == ["4.3.0"]

    # A newer release is offered and the old skip goes.
    releases.append(_release("4.4.0"))
    assert updater.check_for_updates(force=True).version == "4.4.0"
    assert state.skipped_versions == []
    assert updater.skipped_release() is None


def test_check_for_updates_debounce_returns_cached_update_without_fetching(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    updater = _reload_updater(reload_for_data_dir, tmp_path)
    state = updater.get_update_state()
    state.available = updater.UpdateInfo(
        version="9.0.0",
        channel="stable",
        published_at="",
        notes_md="",
        notes_summary="",
        asset_name="Row-Bot-9.0.0-Windows-x64.exe",
        asset_url="https://github.com/siddsachar/row-bot/releases/download/v9.0.0/Row-Bot-9.0.0-Windows-x64.exe",
        asset_size=1,
        sha256="a" * 64,
        html_url="",
        is_prerelease=False,
    )
    state.last_check = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(
        updater,
        "_fetch_releases_payload",
        lambda _channel: pytest.fail("debounced update check should not fetch release metadata"),
    )

    assert updater.check_for_updates(force=False) is state.available


def test_scheduler_is_idempotent_and_disabled_for_dev_installs(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    updater = _reload_updater(reload_for_data_dir, tmp_path)
    monkeypatch.setattr(updater, "is_dev_install", lambda: True)

    updater.start_update_scheduler()
    updater.start_update_scheduler()
    updater.stop_update_scheduler()

    assert updater._scheduler_thread is None


def test_open_windows_hear_of_an_update_found_by_itself(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    from row_bot.application import live_updates as live_module

    updater = _reload_updater(reload_for_data_dir, tmp_path)
    live = live_module.LiveUpdates()
    monkeypatch.setattr(live_module, "live_updates", live)
    monkeypatch.setattr(updater, "_fetch_releases_payload", lambda channel: [])
    monkeypatch.setattr(updater, "get_engine", lambda: None)
    updater.scheduler_tick()
    assert live.frame()["topics"]["monitor"] >= 2  # it started, and it ended
