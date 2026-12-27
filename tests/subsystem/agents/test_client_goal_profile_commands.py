"""Phase 4 goal and profile settings have one reviewed mutation owner."""

from __future__ import annotations

import importlib
import json
import time
from uuid import UUID

import pytest

from row_bot import agent_profiles, goals, tasks
from row_bot.application import client_goal_profile_commands as commands


pytestmark = pytest.mark.subsystem


def _valid() -> None:
    return None


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    current_tasks = importlib.import_module("row_bot.tasks")
    for owner in {tasks, current_tasks}:
        monkeypatch.setattr(owner, "_DB_PATH", tmp_path / "tasks.db")
        monkeypatch.setattr(owner, "_SCHEMA_READY_PATH", None)
    monkeypatch.setattr(agent_profiles, "_SCHEMA_READY", False)


def _profile_fields(**overrides):
    value = {
        "slug": "focused_writer",
        "display_name": "Focused Writer",
        "description": "Writes within a reviewed workspace.",
        "when_to_use": "Use for focused edits.",
        "instructions": "Keep private workspace details private.",
        "capability": "write_capable",
        "skills": ["local-style"],
        "context_mode": "focused",
        "workspace_mode": "single_writer",
        "approval_mode": "inherit",
        "enabled": True,
    }
    value.update(overrides)
    return value


def _profile_request(operation: str, **overrides):
    value = {
        "profile_id": None,
        "revision": "none",
        "operation": operation,
        "fields": _profile_fields() if operation == "create" else None,
        "target_slug": None,
        "target_name": None,
    }
    value.update(overrides)
    return value


def _goal_request(conversation_id: str, operation: str, **overrides):
    current = goals.get_current_goal(conversation_id, include_terminal=True)
    value = {
        "conversation_id": conversation_id,
        "goal_id": current["id"] if current else None,
        "revision": str(current["revision"]) if current else "none",
        "operation": operation,
        "objective": "Finish the isolated migration" if operation == "start" else None,
        "reason": None if operation == "start" else "User requested this change.",
    }
    value.update(overrides)
    return value


def _execute_goal(request: dict, *, command_id: int = 1, validate=_valid):
    review = commands.review_goal_command(request, validate=_valid)
    command = {
        "command_id": str(UUID(int=command_id)),
        "type": "goal.control",
        "payload": request,
    }
    return commands.execute_goal_command(
        owner_id="owner",
        key=command["command_id"],
        command=command,
        validate=validate,
        validate_review=lambda current: (
            current == review or pytest.fail("review changed")
        ),
    )


def _execute_profile(request: dict, *, command_id: int = 100, validate=_valid):
    review = commands.review_profile_command(request, validate=_valid)
    command = {
        "command_id": str(UUID(int=command_id)),
        "type": "profile.mutate",
        "payload": request,
    }
    return commands.execute_profile_command(
        owner_id="owner",
        key=command["command_id"],
        command=command,
        validate=validate,
        validate_review=lambda current: (
            current == review or pytest.fail("review changed")
        ),
    )


def test_goal_reads_are_conversation_scoped_bounded_and_redacted():
    first = goals.start_goal(
        "conversation-a", "Use D:/private/work and sk-private123456"
    )
    goals.start_goal("conversation-b", "Never enumerate this conversation")
    page = commands.read_goals("conversation-a", validate=_valid)
    assert page["scope"] == "conversation"
    assert page["current_goal_id"] == first["id"]
    assert page["current_revision"] == str(first["revision"])
    assert [item["conversation_id"] for item in page["items"]] == ["conversation-a"]
    public = json.dumps(page)
    assert "D:/private/work" not in public
    assert "sk-private123456" not in public
    assert "conversation-b" not in public


def test_profile_reads_are_global_bounded_and_never_return_instruction_bodies():
    saved = agent_profiles.save_agent_profile(
        _profile_fields(
            id="private-profile",
            instructions="Private C:/Users/alice/work sk-private123456 instruction",
        )
    )
    detail = commands.read_profile(saved["id"], validate=_valid)
    assert detail["profile"]["group"] == ""
    assert detail["profile"]["icon"] == ""
    assert detail["profile"]["surface_scope"] == "global"
    assert detail["profile"]["instruction_edit"] == {
        "mode": "replace_only",
        "stored": True,
    }
    public = json.dumps(detail)
    assert "Private" not in public
    assert "C:/Users/alice/work" not in public
    assert "sk-private123456" not in public
    assert detail["profile"]["instructions_preview"] == ""
    assert detail["profile"]["instructions_truncated"] is True


def test_builtin_profile_projection_exposes_only_bounded_ui_metadata():
    page = commands.read_profiles(validate=_valid)
    everyday = next(item for item in page["items"] if item["source"] == "builtin")
    assert everyday["group"] in {"Everyday", "Work", "Creative", "Developer", "Advanced/Internal"}
    assert everyday["icon"]
    assert everyday["instructions_preview"] == ""


def test_goal_review_is_closed_and_detects_revision_conflict():
    request = _goal_request("conversation-a", "start")
    with pytest.raises(commands.GoalProfileCommandError, match="invalid_command"):
        commands.review_goal_command({**request, "surprise": True}, validate=_valid)
    for limit in ("max_turns", "max_minutes"):
        with pytest.raises(commands.GoalProfileCommandError, match="invalid_command"):
            commands.review_goal_command({**request, limit: 12}, validate=_valid)
    goals.start_goal("conversation-a", "Already running")
    with pytest.raises(
        commands.GoalProfileCommandError, match="goal_revision_conflict"
    ):
        commands.review_goal_command(request, validate=_valid)


def test_goal_commands_start_pause_resume_complete_and_replay_once(monkeypatch):
    start_request = _goal_request("conversation-a", "start")
    start = _execute_goal(start_request)
    assert start["status"] == "completed"
    assert start["goal"]["status"] == "active"

    calls = 0
    original = goals.set_goal_status

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(goals, "set_goal_status", counted)
    pause_request = _goal_request("conversation-a", "pause")
    pause = _execute_goal(pause_request, command_id=2)
    command_id = str(UUID(int=2))
    replay = commands.execute_goal_command(
        owner_id="owner",
        key=command_id,
        command={
            "command_id": command_id,
            "type": "goal.control",
            "payload": pause_request,
        },
        validate=_valid,
        validate_review=lambda _current: pytest.fail("replay was re-reviewed"),
    )
    assert replay == pause
    assert calls == 1
    assert goals.get_goal(start["goal"]["id"])["status"] == "paused"

    resumed = _execute_goal(_goal_request("conversation-a", "resume"), command_id=3)
    assert resumed["goal"]["status"] == "active"
    completed = _execute_goal(_goal_request("conversation-a", "complete"), command_id=4)
    assert completed["goal"]["status"] == "completed"


def test_stop_ends_the_run_however_far_it_got_since_the_person_saw_it():
    """Each step's goal_update moves the run on, and its Stop button was refused as out of date."""
    first = goals.start_goal("conversation-a", "Make the tests pass")
    stop = _goal_request("conversation-a", "clear", reason="Stopped by you.")
    goals.update_goal_progress(goal_id=first["id"], progress="Fixed the parser")
    review = commands.review_goal_command(stop, validate=_valid)
    goals.update_goal_progress(goal_id=first["id"], progress="Fixed the lexer")  # Between its review and the stop.
    command_id = str(UUID(int=1))

    stopped = commands.execute_goal_command(
        owner_id="owner", key=command_id,
        command={"command_id": command_id, "type": "goal.control", "payload": stop},
        validate=_valid, validate_review=lambda current: current == review or pytest.fail("review changed"))

    assert stopped["status"] == "completed"
    assert goals.get_goal(first["id"])["status"] == "cleared"

    # A run started since is another one: that Stop doesn't end it.
    second = goals.start_goal("conversation-a", "Write the docs")
    with pytest.raises(commands.GoalProfileCommandError, match="goal_revision_conflict"):
        commands.review_goal_command(stop, validate=_valid)
    assert goals.get_goal(second["id"])["status"] == "active"


def test_stop_leaves_no_run_showing_not_the_one_that_finished_before_it():
    """The row went back to the last finished run and read "Done" right after Stop."""
    finished = goals.start_goal("conversation-a", "Make the tests pass")
    _execute_goal(_goal_request("conversation-a", "complete"), command_id=1)
    stopped = goals.start_goal("conversation-a", "Write the README")
    _execute_goal(_goal_request("conversation-a", "clear", reason="Stopped by you."), command_id=2)

    page = commands.read_goals("conversation-a", validate=_valid)
    assert page["current_goal_id"] is None
    assert {item["id"]: item["status"] for item in page["items"]} == {
        finished["id"]: "completed", stopped["id"]: "cleared"}

    # The stopped run's last step ends after the Stop: it counts for no run.
    goals.after_turn(thread_id="conversation-a", turn_id="turn-1", assistant_text="Half a README.")
    assert goals.get_goal(finished["id"])["turns_used"] == 0

    # The next run starts as in a chat with none.
    third = _execute_goal(_goal_request("conversation-a", "start"), command_id=3)
    page = commands.read_goals("conversation-a", validate=_valid)
    assert page["current_goal_id"] == third["goal"]["id"]


def test_a_run_started_after_the_clock_went_back_is_the_one_that_shows(monkeypatch):
    goals.start_goal("conversation-a", "Make the tests pass")
    _execute_goal(_goal_request("conversation-a", "complete"), command_id=1)
    monkeypatch.setattr(goals, "_now", lambda: "2020-01-01T01:10:00")
    going = goals.start_goal("conversation-a", "Write the README")

    page = commands.read_goals("conversation-a", validate=_valid)
    assert page["current_goal_id"] == going["id"]


def test_a_goal_reports_when_it_started_and_no_turn_or_time_limit():
    summary = _execute_goal(_goal_request("conversation-a", "start"))["goal"]
    assert (summary["turns_used"], summary["tokens_used"]) == (0, 0)
    assert summary["started_at"]
    assert not {"max_turns", "max_minutes", "window_started_at"} & set(summary)
    assert "default_max_turns" not in commands.read_goals("conversation-a", validate=_valid)


def test_editing_what_done_means_replaces_the_draft_and_is_revision_checked():
    goal = goals.start_goal("conversation-a", "Fix the docs links")
    goals.update_goal_progress(goal_id=goal["id"], done_means="Done when the links work.")
    stale = _goal_request("conversation-a", "edit", reason=None, done_means="Done when CI passes.")
    goals.pause_goal("conversation-a")
    with pytest.raises(commands.GoalProfileCommandError, match="goal_revision_conflict"):
        commands.review_goal_command(stale, validate=_valid)

    request = _goal_request("conversation-a", "edit", reason=None, done_means="  Done when CI passes.  ")
    edited = _execute_goal(request)

    assert edited["status"] == "completed"
    assert (edited["goal"]["done_means"], edited["goal"]["status"]) == ("Done when CI passes.", "paused")
    assert goals.get_goal(goal["id"])["revision"] > int(request["revision"])


@pytest.mark.parametrize("fields", [
    {"done_means": None}, {"done_means": "   "}, {"done_means": "Done.", "objective": "Something else"},
    {"done_means": "Done.", "reason": "Because."}, {"done_means": "Done.", "check_command": "npm test"},
])
def test_an_edit_needs_the_new_words_and_nothing_else(fields):
    goals.start_goal("conversation-a", "Fix the docs links")
    with pytest.raises(commands.GoalProfileCommandError, match="invalid_command"):
        commands.review_goal_command(
            _goal_request("conversation-a", "edit", **{"reason": None, **fields}), validate=_valid)


def test_a_finished_goal_cannot_be_edited():
    goals.start_goal("conversation-a", "Fix the docs links")
    goals.complete_goal("conversation-a")
    with pytest.raises(commands.GoalProfileCommandError, match="goal_action_unavailable"):
        commands.review_goal_command(
            _goal_request("conversation-a", "edit", reason=None, done_means="Done."), validate=_valid)


@pytest.mark.parametrize(("calls", "spend"), [
    ([], None),
    ([("ollama", None), ("ollama", None)], {"billing": "local", "cost_usd": None, "on_this_computer": True}),
    ([("ollama", None), ("codex", None)], {"billing": "plan", "cost_usd": None}),
    ([("openai", 0.25), ("openai", 0.5), ("ollama", None)], {"billing": "paid", "cost_usd": 0.75}),
    ([("openai", None)], {"billing": "paid", "cost_usd": None}),
    # Nothing says what a server that isn't known to be the person's own costs: never "free".
    ([("custom_openai_gone", None)], None),
    ([("ollama", None), ("custom_openai_gone", None)], None),
])
def test_the_page_says_what_the_run_has_spent_since_it_started(tmp_path, monkeypatch, calls, spend):
    from row_bot.prompt_cache import ModelUsage
    from row_bot.providers.usage_ledger import UsageRecord, record_model_usage

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    goals.start_goal("conversation-a", "Summarise the inbox")
    now = time.time()

    def record(thread_id: str, provider: str, cost: float | None, at: float) -> None:
        assert record_model_usage(UsageRecord(
            purpose="main", provider=provider, model="fixture-model", thread_id=thread_id, created_at=at,
            usage=ModelUsage(input_tokens=100, output_tokens=10, cost=cost)))

    record("conversation-a", "openai", 9.0, now - 3600)  # Before the run started.
    record("conversation-b", "openai", 9.0, now + 1)  # Another conversation's.
    for provider, cost in calls:
        record("conversation-a", provider, cost, now + 1)

    def shown():
        return commands.read_goals("conversation-a", validate=_valid)["spend"]

    def finished_at():
        [summary] = commands.read_goals("conversation-a", validate=_valid)["items"]
        return summary["finished_at"]

    assert shown() == spend and finished_at() == ""
    goals.complete_goal("conversation-a")
    assert shown() == spend, "a finished run still says what it cost"
    assert finished_at()
    goals.clear_goal("conversation-a")
    assert shown() is None


def _server_in_los_angeles(monkeypatch) -> None:
    """The Row-Bot computer's zone is Los Angeles, whatever this machine's is (M11)."""
    from row_bot import schedule_zones

    monkeypatch.setattr(schedule_zones, "local_zone_name", lambda: "America/Los_Angeles")


def test_goal_times_go_out_in_utc_with_their_offset_whatever_the_servers_zone(tmp_path, monkeypatch):
    """M11: a goal started a minute ago on a Mac in Los Angeles read "7 h 59 min" in a London browser, which took
    the offset-less time for its own. Every goal time now says its offset."""
    _server_in_los_angeles(monkeypatch)
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(tmp_path))
    monkeypatch.setattr(goals, "_now", lambda: "2026-11-16T09:01:58.325300")
    request = _goal_request("conversation-a", "start", check_command="npm test")
    started = _execute_goal(request)["goal"]
    assert started["started_at"] == "2026-11-16T17:01:58+00:00"

    goals.request_completion(goals.get_goal(started["id"]), source="goal_update", reason="Done.")
    goals.mark_check_running(started["id"])
    goals.finish_check(started["id"], state="failed", result={
        "exit_code": 1, "started_at": "2026-11-16T09:03:00", "finished_at": "2026-11-16T09:03:05",
        "duration_seconds": 5, "output_tail": ""})
    [listed] = commands.read_goals("conversation-a", validate=_valid)["items"]
    assert listed["started_at"] == "2026-11-16T17:01:58+00:00"
    assert (listed["check"]["result"]["started_at"], listed["check"]["result"]["finished_at"]) == (
        "2026-11-16T17:03:00+00:00", "2026-11-16T17:03:05+00:00")


def test_goal_revision_cas_rejects_a_change_after_review(monkeypatch):
    started = goals.start_goal("conversation-a", "Initial")
    request = _goal_request("conversation-a", "pause")
    review = commands.review_goal_command(request, validate=_valid)
    original = commands._execute_goal

    def race(current, *, goal_owner):
        goals.set_goal_status(
            started["id"],
            "paused",
            reason="Concurrent owner",
            expected_revision=started["revision"],
        )
        return original(current, goal_owner=goal_owner)

    monkeypatch.setattr(commands, "_execute_goal", race)
    command_id = str(UUID(int=8))
    with pytest.raises(
        commands.GoalProfileCommandError, match="goal_revision_conflict"
    ):
        commands.execute_goal_command(
            owner_id="owner",
            key=command_id,
            command={
                "command_id": command_id,
                "type": "goal.control",
                "payload": request,
            },
            validate=_valid,
            validate_review=lambda current: (
                current == review or pytest.fail("review changed")
            ),
        )


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"done_means": 7}, "invalid_fields"),
        ({"done_means": "x" * 1001}, "invalid_fields"),
        ({"check_command": "x" * 501}, "invalid_fields"),
        ({"check_command": ["npm", "test"]}, "invalid_fields"),
        ({"check_command": "npm test\nrm -rf build"}, "invalid_fields"),
    ],
)
def test_goal_review_validates_done_means_and_the_check(tmp_path, monkeypatch, fields, code):
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(tmp_path))
    with pytest.raises(commands.GoalProfileCommandError, match=code):
        commands.review_goal_command(_goal_request("conversation-a", "start", **fields), validate=_valid)


def test_only_a_goal_start_takes_done_means_or_a_check(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(tmp_path))
    goals.start_goal("conversation-a", "Running")
    for field in ("done_means", "check_command"):
        with pytest.raises(commands.GoalProfileCommandError, match="invalid_command"):
            commands.review_goal_command(_goal_request("conversation-a", "pause", **{field: "npm test"}),
                                         validate=_valid)


def test_goal_review_discloses_the_check_and_the_goal_shows_its_states(tmp_path, monkeypatch):
    """B3: the review says where the check runs; the card reads every state and the redacted output."""
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(tmp_path))
    request = _goal_request("conversation-a", "start", done_means="  Every link works  ",
                            check_command="npm test")
    from row_bot.data_paths import display_path, workspace_folder

    # The workspace folder the file tools and the shell use (R10): chosen in Settings, else the default one.
    runs_in = f"Row-Bot's workspace ({display_path(workspace_folder())})"
    review = commands.review_goal_command(request, validate=_valid)
    assert (review["done_means"], review["check_command"]) == ("Every link works", "npm test")
    assert review["check"]["runs_in"] == runs_in
    assert review["disclosures"] == [
        f"Each time Row-Bot thinks it's done, it runs `npm test` in {runs_in}. "
        "It counts as done only when that exits 0."]
    page = commands.read_goals("conversation-a", validate=_valid)
    assert page["check_place"] == {"available": True, "runs_in": runs_in, "suggestions": []}

    started = _execute_goal(request)["goal"]
    assert started["done_means"] == "Every link works"
    assert started["check"] == {"command": "npm test", "runs_in": runs_in, "state": "",
                                "result": None}

    def state():
        return commands.read_goal("conversation-a", started["id"], validate=_valid)["goal"]["check"]

    goal = goals.get_goal(started["id"])
    goals.request_completion(goal, source="goal_update", reason="Done.")
    assert state()["state"] == "pending"
    goals.mark_check_running(started["id"])
    assert state()["state"] == "running"
    goals.finish_check(started["id"], state="failed", result={
        "exit_code": 1, "started_at": "2026-11-15T14:00:00", "finished_at": "2026-11-15T14:02:14",
        "duration_seconds": 134, "output_tail": "FAIL C:/Users/alice/docs/index.md token=sk-secret123456789"})
    failed = state()
    assert failed["state"] == "failed" and failed["result"]["exit_code"] == 1
    assert failed["result"]["duration_seconds"] == 134
    assert "alice" not in failed["result"]["output_tail"]
    assert "sk-secret123456789" not in failed["result"]["output_tail"]
    goals.request_completion(goals.get_goal(started["id"]), source="goal_update", reason="Done.")
    goals.mark_check_running(started["id"])
    goals.finish_check(started["id"], state="passed", result={"exit_code": 0, "duration_seconds": 3})
    passed = commands.read_goal("conversation-a", started["id"], validate=_valid)["goal"]
    assert (passed["status"], passed["check"]["state"]) == ("completed", "passed")


def test_profile_create_edit_preserves_instruction_and_uses_revision_cas():
    created = _execute_profile(_profile_request("create"))
    assert created["status"] == "completed"
    profile = agent_profiles.get_agent_profile(created["profile_id"])
    assert profile["instructions"] == "Keep private workspace details private."

    fields = _profile_fields(
        display_name="Focused Editor",
        instructions=None,
        capability="orchestrator",
    )
    edited = _execute_profile(
        _profile_request(
            "edit",
            profile_id=profile["id"],
            revision=str(profile["revision"]),
            fields=fields,
        ),
        command_id=101,
    )
    saved = agent_profiles.get_agent_profile(profile["id"])
    assert edited["profile"]["display_name"] == "Focused Editor"
    assert saved["instructions"] == "Keep private workspace details private."
    assert saved["revision"] == profile["revision"] + 1


def test_profile_review_blocks_builtin_writes_and_slug_collisions():
    builtin = agent_profiles.list_agent_profiles(enabled_only=False)[0]
    with pytest.raises(commands.GoalProfileCommandError, match="profile_read_only"):
        commands.review_profile_command(
            _profile_request(
                "disable",
                profile_id=builtin["id"],
                revision=str(builtin["revision"]),
            ),
            validate=_valid,
        )
    first = agent_profiles.save_agent_profile(
        _profile_fields(id="first", slug="first", display_name="First")
    )
    agent_profiles.save_agent_profile(
        _profile_fields(id="second", slug="second", display_name="Second")
    )
    with pytest.raises(commands.GoalProfileCommandError, match="profile_slug_conflict"):
        commands.review_profile_command(
            _profile_request(
                "edit",
                profile_id=first["id"],
                revision=str(first["revision"]),
                fields=_profile_fields(slug="second"),
            ),
            validate=_valid,
        )


def test_profile_duplicate_disable_delete_and_replay():
    source = agent_profiles.save_agent_profile(
        _profile_fields(id="source", slug="source", display_name="Source")
    )
    duplicate = _execute_profile(
        _profile_request(
            "duplicate",
            profile_id=source["id"],
            revision=str(source["revision"]),
            target_slug="source_copy",
            target_name="Source Copy",
        ),
        command_id=110,
    )
    copied = agent_profiles.get_agent_profile(duplicate["profile_id"])
    assert copied["slug"] == "source_copy"
    disabled_request = _profile_request(
        "disable",
        profile_id=copied["id"],
        revision=str(copied["revision"]),
    )
    disabled = _execute_profile(disabled_request, command_id=111)
    assert disabled["profile"]["enabled"] is False
    command_id = str(UUID(int=111))
    assert (
        commands.execute_profile_command(
            owner_id="owner",
            key=command_id,
            command={
                "command_id": command_id,
                "type": "profile.mutate",
                "payload": disabled_request,
            },
            validate=_valid,
            validate_review=lambda _current: pytest.fail("replay was re-reviewed"),
        )
        == disabled
    )

    current = agent_profiles.get_agent_profile(copied["id"])
    deleted = _execute_profile(
        _profile_request(
            "delete",
            profile_id=current["id"],
            revision=str(current["revision"]),
        ),
        command_id=112,
    )
    assert deleted["profile"] is None
    assert agent_profiles.get_agent_profile(copied["id"]) is None


def test_profile_auth_revocation_after_saved_effect_retains_partial_receipt():
    checks = 0

    def revoked_after_write():
        nonlocal checks
        checks += 1
        if checks >= 6:
            raise RuntimeError("authentication revoked")

    request = _profile_request("create")
    result = _execute_profile(request, command_id=120, validate=revoked_after_write)
    assert result["status"] == "partial"
    assert result["code"] == "profile_saved_read_unconfirmed"
    profile = agent_profiles.get_agent_profile("focused_writer")
    assert profile is not None
    command_id = str(UUID(int=120))
    replay = commands.execute_profile_command(
        owner_id="owner",
        key=command_id,
        command={
            "command_id": command_id,
            "type": "profile.mutate",
            "payload": request,
        },
        validate=_valid,
        validate_review=lambda _current: pytest.fail("replay was re-reviewed"),
    )
    assert replay == result
    assert (
        len(
            [
                item
                for item in agent_profiles.list_agent_profiles(enabled_only=False)
                if item["slug"] == "focused_writer"
            ]
        )
        == 1
    )


def test_receipts_are_bound_to_owner_target_and_command_type():
    request = _profile_request("create")
    receipt = _execute_profile(request, command_id=130)
    command_id = str(UUID(int=130))
    assert (
        commands.read_profile_receipt(
            "focused_writer",
            owner_id="owner",
            command_id=command_id,
            validate=_valid,
        )
        == receipt
    )
    with pytest.raises(commands.GoalProfileCommandError, match="receipt_unavailable"):
        commands.read_profile_receipt(
            "other",
            owner_id="owner",
            command_id=command_id,
            validate=_valid,
        )
