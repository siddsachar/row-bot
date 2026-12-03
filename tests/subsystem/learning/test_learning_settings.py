"""Learning's settings: saved through the reviewed Settings commands, read back in
the snapshot; on by default with its experimental parts and the personal model
off (O195); turning it on creates the store and turning it off keeps the data;
the switch is cached, follows the file and is off when the file can't be read."""

from __future__ import annotations

import json

import pytest

from row_bot import learning
from row_bot.api.v1.schemas import SettingsSnapshot
from tests.fixtures.learning import learning_files, save_learning_settings
from tests.subsystem.client_protocol.test_settings_snapshot_api import BASE, _execute, _review, api  # noqa: F401

pytestmark = pytest.mark.subsystem

DEFAULTS = {
    "availability": "available",
    "enabled": True,
    "paused": False,
    "sources": {"my_chats": True, "workflows_and_goals": True, "past_chats": False},
    "apply_mode": "ask_first",
    "monthly_token_limit": 2_000_000,
    "experimental": False,
    "train_in_quiet_hours": False,
    "train_where": "this_computer",
    "has_data": False,
}


def _save(client, headers, field, value):
    snapshot = client.get(BASE, headers=headers).json()
    request = {"settings_revision": snapshot["revision"], "page": "learning", "field": field, "value": value}
    review = _review(client, headers, request)
    response = _execute(client, headers, request, review)
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["status"] == "completed", receipt
    return review, receipt["snapshot"]


def test_learning_is_on_by_default_with_its_experimental_parts_and_the_personal_model_off(api):
    # O195: learning from corrections is on; reading past chats, practice, the quick question, the strategy
    # trials and training a personal model wait for the person.
    client, headers, data, _ = api
    snapshot = client.get(BASE, headers=headers).json()
    SettingsSnapshot.model_validate(snapshot)
    assert snapshot["learning"] == DEFAULTS
    assert snapshot["defaults"]["learning"] == {
        "enabled": True,
        "paused": False,
        "sources.my_chats": True,
        "sources.workflows_and_goals": True,
        "sources.past_chats": False,
        "apply_mode": "ask_first",
        "monthly_token_limit": 2_000_000,
        "experimental": False,
        "train_in_quiet_hours": False,
        "train_where": "this_computer",
    }
    assert learning.is_enabled() is True and learning.experimental_enabled() is False
    # Reading creates nothing: the store comes with the first thing Learning records.
    assert learning_files(data) == []


@pytest.mark.parametrize(
    ("field", "value", "path"),
    [
        ("sources.my_chats", False, ("sources", "my_chats")),
        ("sources.workflows_and_goals", False, ("sources", "workflows_and_goals")),
        ("sources.past_chats", True, ("sources", "past_chats")),
        ("apply_mode", "automatic", ("apply_mode",)),
        ("monthly_token_limit", 500_000, ("monthly_token_limit",)),
        ("monthly_token_limit", 0, ("monthly_token_limit",)),
        ("monthly_token_limit", 75_000_000, ("monthly_token_limit",)),
        ("monthly_token_limit", None, ("monthly_token_limit",)),
        ("experimental", True, ("experimental",)),
        ("train_in_quiet_hours", True, ("train_in_quiet_hours",)),
        ("train_where", "hugging_face", ("train_where",)),
    ],
)
def test_each_learning_setting_round_trips_through_the_commands_and_snapshot(api, field, value, path):
    client, headers, data, _ = api
    save_learning_settings(data, enabled=False)  # turned off, so saving a choice starts nothing
    _, snapshot = _save(client, headers, field, value)

    saved = json.loads((data / "learning_config.json").read_text(encoding="utf-8"))
    for part in path:
        saved = saved[part]
    assert saved == value
    shown = snapshot["learning"]
    for part in path:
        shown = shown[part]
    assert shown == value
    assert client.get(BASE, headers=headers).json()["learning"] == snapshot["learning"]
    # Nothing acts on these yet, and saving them while Learning is off creates no data.
    assert snapshot["learning"]["enabled"] is False
    assert learning_files(data) == ["learning_config.json"]


def test_turning_learning_on_creates_its_store_and_turning_it_off_keeps_the_data(api):
    client, headers, data, _ = api
    skills_before = client.get(BASE, headers=headers).json()["preferences"]["identity"]["self_improvement_enabled"]

    review, snapshot = _save(client, headers, "enabled", True)
    assert review["value_summary"].startswith("Turn on Learning")
    assert snapshot["learning"]["enabled"] is True and snapshot["learning"]["has_data"] is True
    assert (data / "learning.db").is_file() and (data / "learning" / "blobs").is_dir()
    assert learning.is_enabled() is True

    review, snapshot = _save(client, headers, "enabled", False)
    assert review["value_summary"].startswith("Turn off Learning")
    assert "kept" in review["value_summary"]
    assert snapshot["learning"]["enabled"] is False and snapshot["learning"]["has_data"] is True
    assert (data / "learning.db").is_file()
    assert learning.is_enabled() is False
    # Preferences' "Learn new skills" is untouched (it moves in L1a, D29).
    after = client.get(BASE, headers=headers).json()["preferences"]["identity"]["self_improvement_enabled"]
    assert after == skills_before


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("enabled", "yes", "invalid_settings_command"),
        ("experimental", "yes", "invalid_settings_command"),
        ("monthly_token_limit", -1, "invalid_settings_command"),
        ("monthly_token_limit", 1_000_000_001, "invalid_settings_command"),
        ("monthly_token_limit", 2.5, "invalid_settings_command"),
        ("monthly_token_limit", True, "invalid_settings_command"),
        ("apply_mode", "always", "invalid_settings_command"),
        ("train_where", "the_cloud", "invalid_settings_command"),
        ("sources.email", True, "settings_action_unavailable"),
        ("delete_all", True, "settings_action_unavailable"),
    ],
)
def test_invalid_learning_changes_are_refused_without_writing(api, field, value, code):
    client, headers, data, _ = api
    snapshot = client.get(BASE, headers=headers).json()
    response = client.post(
        BASE + "/review",
        headers=headers,
        json={"settings_revision": snapshot["revision"], "page": "learning", "field": field, "value": value},
    )
    assert response.status_code >= 400
    assert response.json()["code"] == code
    assert learning_files(data) == []


def test_start_up_makes_the_store_while_learning_is_on_as_turning_it_on_does(data_dir):
    # O195: a profile that never turned Learning on has it on, so start-up makes the store turning it on would.
    learning.ensure_store()
    assert learning.store_exists() is True and learning_files(data_dir) == ["learning", "learning.db",
                                                                            "learning/blobs"]
    learning.ensure_store()  # already there: nothing more
    assert learning_files(data_dir) == ["learning", "learning.db", "learning/blobs"]


def test_on_a_new_profile_the_first_learning_change_saves_though_start_up_made_the_store_since(api):
    # L-6: Settings read on a brand-new profile (no learning_config.json, no store), then start-up made Learning's
    # store (on by default, O195). The first change failed: "Settings changed after you opened them", Retry
    # failed again, and nothing was written.
    client, headers, data, _ = api
    opened = client.get(BASE, headers=headers).json()
    assert opened["learning"]["has_data"] is False and learning_files(data) == []
    learning.ensure_store()  # start-up's step, after the page read Settings

    request = {"settings_revision": opened["revision"], "page": "learning", "field": "train_in_quiet_hours",
               "value": True}
    response = _execute(client, headers, request, _review(client, headers, request))
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["status"] == "completed" and receipt["snapshot"]["learning"]["has_data"] is True
    assert json.loads((data / "learning_config.json").read_text(encoding="utf-8"))["train_in_quiet_hours"] is True

    # A setting changed elsewhere since the page read it still makes its change stale.
    save_learning_settings(data, train_in_quiet_hours=True, apply_mode="automatic")
    stale = client.post(BASE + "/review", headers=headers, json={
        **request, "settings_revision": receipt["snapshot"]["revision"], "field": "sources.my_chats", "value": False})
    assert stale.status_code == 409 and stale.json()["code"] == "settings_changed"


def test_start_up_makes_nothing_while_learning_is_off(data_dir):
    save_learning_settings(data_dir, enabled=False)
    learning.ensure_store()
    assert learning_files(data_dir) == ["learning_config.json"]


def test_the_switch_follows_the_saved_file(data_dir):
    assert learning.is_enabled() is True  # nothing saved: on by default (O195)
    save_learning_settings(data_dir, apply_mode="ask_first")
    assert learning.is_enabled() is True  # other choices saved, the switch never: still the default
    save_learning_settings(data_dir, enabled=False)
    assert learning.is_enabled() is False
    save_learning_settings(data_dir, enabled=True)
    assert learning.is_enabled() is True
    save_learning_settings(data_dir, enabled=False, apply_mode="automatic")
    assert learning.is_enabled() is False
    assert learning.read_settings().apply_mode == "automatic"


@pytest.mark.parametrize(
    "content",
    ["{not json", json.dumps(["enabled"]), json.dumps({"enabled": "true"}), json.dumps({"enabled": 1})],
)
def test_the_switch_is_off_when_the_setting_cant_be_read(data_dir, content):
    (data_dir / "learning_config.json").write_text(content, encoding="utf-8")
    learning.invalidate()
    assert learning.is_enabled() is False


def test_an_unreadable_settings_file_shows_as_unavailable(data_dir):
    from row_bot.application.settings_snapshot import read_settings_snapshot

    (data_dir / "learning_config.json").write_text("{not json", encoding="utf-8")
    learning.invalidate()
    section = read_settings_snapshot()["learning"]
    assert section["availability"] == "unavailable" and section["enabled"] is False


def test_saved_values_that_cant_be_read_fall_back_to_the_safe_choice(data_dir):
    save_learning_settings(
        data_dir, enabled=True, apply_mode="sometimes", train_where="moon", monthly_token_limit=-5,
        sources={"my_chats": "no"}, train_in_quiet_hours=None,
    )
    settings = learning.read_settings()
    assert settings.enabled is True
    # Ask first, train here, the default limit; a source or schedule that can't be read is off.
    assert (settings.apply_mode, settings.train_where, settings.monthly_token_limit) == (
        "ask_first", "this_computer", 2_000_000,
    )
    assert (settings.my_chats, settings.workflows_and_goals, settings.train_in_quiet_hours) == (False, True, False)


def test_no_monthly_limit_is_reviewed_in_plain_words_and_a_limit_brings_it_back(api):
    client, headers, data, _ = api
    review, snapshot = _save(client, headers, "monthly_token_limit", None)

    assert review["value_summary"] == (
        "No monthly limit for Learning: nothing caps its spending, comparing methods included; "
        "what it spends still shows each month"
    )
    assert snapshot["learning"]["monthly_token_limit"] is None
    assert learning.read_settings().monthly_token_limit is None
    _, snapshot = _save(client, headers, "monthly_token_limit", 5_000_000)
    assert snapshot["learning"]["monthly_token_limit"] == 5_000_000
    assert json.loads((data / "learning_config.json").read_text(encoding="utf-8"))["monthly_token_limit"] == 5_000_000


@pytest.mark.parametrize(
    ("saved", "reads"),
    [
        ({"monthly_token_limit": 3_000_000}, 3_000_000),  # an amount that was never one of the choices
        ({"monthly_token_limit": 0}, 0),
        ({}, 2_000_000),  # a file from before the limit was saved
        ({"monthly_token_limit": None}, None),
        ({"monthly_token_limit": "none"}, 2_000_000),
        ({"monthly_token_limit": 1_000_000_001}, 2_000_000),
    ],
)
def test_saved_monthly_limits_load_as_they_were_saved(data_dir, saved, reads):
    save_learning_settings(data_dir, enabled=True, **saved)
    assert learning.read_settings().monthly_token_limit == reads


def test_turning_learning_on_reads_past_chats_only_when_that_box_is_ticked(api, monkeypatch):
    from row_bot.learning import past_chats

    started: list[bool] = []
    monkeypatch.setattr(past_chats, "start_background", lambda: started.append(True) or True)
    client, headers, _data, _ = api

    _save(client, headers, "sources.past_chats", False)
    _save(client, headers, "enabled", True)
    assert started == []
    _save(client, headers, "sources.past_chats", True)  # ticked later: read them now
    assert started == [True]
    _save(client, headers, "enabled", False)
    _save(client, headers, "enabled", True)  # on again: an unfinished import carries on
    assert started == [True, True]
