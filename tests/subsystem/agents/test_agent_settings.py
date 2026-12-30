from __future__ import annotations

import json

import pytest

from row_bot.agent_settings import (
    MAX_ROUNDS,
    AgentRuntimeSettings,
    agent_runtime_settings_path,
    load_agent_runtime_settings,
    reset_agent_runtime_settings,
    save_agent_runtime_settings,
)


def test_missing_settings_use_reviewed_defaults(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))

    settings = load_agent_runtime_settings()

    assert settings == AgentRuntimeSettings()
    assert not agent_runtime_settings_path().exists()


def test_rounds_are_a_safety_ceiling_not_a_setting(tmp_path, monkeypatch) -> None:
    """F31: a turn goes on while it makes progress; a saved "steps per run" from before is ignored."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    agent_runtime_settings_path().write_text(
        json.dumps({**AgentRuntimeSettings().to_dict(), "max_iterations": 90}), encoding="utf-8"
    )

    loaded = load_agent_runtime_settings()

    assert loaded == AgentRuntimeSettings()
    assert loaded.max_iterations == MAX_ROUNDS == 1000
    assert "max_iterations" not in loaded.to_dict()


def test_settings_round_trip_atomically_at_call_time(tmp_path, monkeypatch) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(first))
    saved = save_agent_runtime_settings(
        AgentRuntimeSettings(
            max_spawn_depth=4,
            max_concurrent_children=7,
            max_active_children_global=16,
            child_timeout_seconds=900,
        )
    )
    assert load_agent_runtime_settings() == saved
    assert not list(first.glob("agent_settings.json.*.tmp"))

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(second))
    assert load_agent_runtime_settings() == AgentRuntimeSettings()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_spawn_depth", True),
        ("max_spawn_depth", -1),
        ("max_concurrent_children", 1.5),
        ("max_active_children_global", 0),
        ("child_timeout_seconds", -1),
    ],
)
def test_invalid_complete_form_does_not_replace_prior_settings(
    tmp_path,
    monkeypatch,
    field: str,
    value: object,
) -> None:
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    prior = save_agent_runtime_settings(AgentRuntimeSettings(max_spawn_depth=2))
    raw = prior.__dict__ | {field: value}

    with pytest.raises(ValueError):
        save_agent_runtime_settings(raw)

    assert load_agent_runtime_settings() == prior


def test_corrupt_file_falls_back_without_rewriting(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    path = agent_runtime_settings_path()
    path.write_text("{not json", encoding="utf-8")

    assert load_agent_runtime_settings() == AgentRuntimeSettings()
    assert path.read_text(encoding="utf-8") == "{not json"


def test_reset_persists_defaults(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    save_agent_runtime_settings(AgentRuntimeSettings(max_concurrent_children=5))

    reset = reset_agent_runtime_settings()

    assert reset == AgentRuntimeSettings()
    assert json.loads(agent_runtime_settings_path().read_text(encoding="utf-8"))[
        "max_concurrent_children"
    ] == 3


def test_a_saved_goal_turn_limit_from_before_keep_going_is_ignored_and_dropped(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    older = {**AgentRuntimeSettings(max_spawn_depth=2).to_dict(), "goal_max_turns": 30}
    agent_runtime_settings_path().write_text(json.dumps(older), encoding="utf-8")

    loaded = load_agent_runtime_settings()
    saved = save_agent_runtime_settings(loaded.to_dict())

    assert loaded.max_spawn_depth == 2 and saved == loaded
    assert "goal_max_turns" not in json.loads(agent_runtime_settings_path().read_text(encoding="utf-8"))
