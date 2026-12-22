"""Google Calendar's tools over Google's Calendar MCP server (G2), against a fake of it.

What each tool sends Google and returns: one change at a time, an event already there not made twice, a bulk create
reporting each event in order, updates naming only the guests added and removed, and Google's refusals as
structured failures. Deleting is confirmed with Google only by the person's own approval of that call.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langgraph.prebuilt import ToolNode
from langgraph.runtime import Runtime

from row_bot.tools import approval_gate, calendar_tool
from tests.helpers.fake_google_mcp import FakeGoogleWorkspace

pytestmark = pytest.mark.subsystem


def _event_args(index: int = 1, *, summary: str | None = None) -> dict[str, Any]:
    return {
        "summary": summary or f"World Cup Match {index}",
        "start_datetime": f"2026-07-{10 + index:02d} 20:00:00",
        "end_datetime": f"2026-07-{10 + index:02d} 22:30:00",
        "timezone": "Europe/London",
        "calendar_id": "primary",
        "location": "Test Stadium",
        "description": "Deterministic Calendar test event",
        "reminders": True,
    }


@pytest.fixture
def google(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    return FakeGoogleWorkspace().install(monkeypatch)


@pytest.fixture
def tool(google, monkeypatch) -> calendar_tool.CalendarTool:
    tool = calendar_tool.CalendarTool()
    monkeypatch.setattr(tool, "_get_selected_operations", lambda: list(calendar_tool.ALL_OPERATIONS))
    return tool


def test_calendar_tool_exposes_native_bulk_operation_and_gates_every_change(tool) -> None:
    subtools = {subtool.name: subtool for subtool in tool.as_langchain_tools()}

    assert set(subtools) == set(calendar_tool.ALL_OPERATIONS)
    assert "move_calendar_event" not in subtools, "Google's Calendar server has no move between calendars"
    assert "multiple" in subtools["create_calendar_events"].description.lower()
    # Every change asks first (W21); only the reads don't.
    assert tool.destructive_tool_names == set(calendar_tool.ALL_OPERATIONS) - {"get_current_datetime",
                                                                                "search_events"}


def test_same_turn_toolnode_fanout_makes_each_event_once(tool, google) -> None:
    [create] = [item for item in tool.as_langchain_tools() if item.name == "create_calendar_event"]
    calls = [{"name": "create_calendar_event", "args": _event_args(index), "id": f"call-{index}",
              "type": "tool_call"} for index in range(1, 9)]

    result = ToolNode([create]).invoke({"messages": [AIMessage(content="", tool_calls=calls)]},
                                       {"configurable": {"__pregel_runtime": Runtime()}})

    assert [json.loads(message.content)["status"] for message in result["messages"]] == ["created"] * 8
    assert sorted(event["summary"] for event in google.events.values()) == sorted(
        f"World Cup Match {index}" for index in range(1, 9))
    [created] = [arguments for _product, name, arguments in google.calls if name == "create_event"][:1]
    assert (created["startTime"], created["endTime"], created["timeZone"]) == (
        "2026-07-11T20:00:00", "2026-07-11T22:30:00", "Europe/London")
    assert created["useDefaultReminders"] is True


def test_an_event_already_there_is_not_made_twice(tool, google) -> None:
    first = json.loads(tool._create_calendar_event(**_event_args(summary="Final")))
    again = json.loads(tool._create_calendar_event(**_event_args(summary="Final")))

    assert (first["status"], again["status"]) == ("created", "already_present")
    assert again["event_id"] == first["event_id"]
    assert [event["summary"] for event in google.events.values()] == ["Final"]


def test_an_all_day_event_is_sent_as_dates(tool, google) -> None:
    result = json.loads(tool._create_calendar_event(summary="Holiday", start_datetime="2026-08-03",
                                                    end_datetime="2026-08-05", timezone="Europe/London"))

    assert result["status"] == "created"
    [created] = [arguments for _product, name, arguments in google.calls if name == "create_event"]
    assert (created["startTime"], created["endTime"], created["allDay"]) == ("2026-08-03", "2026-08-05", True)


def test_bulk_create_preserves_order_and_reports_partial_failure(tool, google) -> None:
    google.fail["create_event"] = (200, "Invalid event")
    # The first create is the one Google refuses; the lookups before each create still run.
    events = [calendar_tool._CreateEventInput(**_event_args(index, summary=name))
              for index, name in enumerate(("Bad Match", "Second Match", "Third Match"), start=1)]

    result = json.loads(tool._create_calendar_events(events))

    assert (result["ok"], result["status"]) == (False, "partial_failure")
    assert result["counts"] == {"already_present": 0, "created": 2, "failed": 1}
    assert [item["status"] for item in result["results"]] == ["failed", "created", "created"]
    assert result["results"][0]["error"]["category"] == "failed"


def test_search_reads_every_calendar_and_update_names_only_the_guests_that_change(tool, google) -> None:
    google.calendars.append({"id": "team", "summary": "Team", "timeZone": "Europe/London"})
    google.add_event({"id": "ev1", "summary": "Standup", "start": {"dateTime": "2026-07-14T09:00:00"},
                      "end": {"dateTime": "2026-07-14T09:15:00"},
                      "attendees": [{"email": "me@example.test", "self": True}, {"email": "amy@example.test"}]})
    google.add_event({"id": "ev2", "summary": "Retro", "start": {"dateTime": "2026-07-15T16:00:00"},
                      "end": {"dateTime": "2026-07-15T17:00:00"}}, calendar_id="team")

    searched = json.loads(tool._search_events("2026-07-01 00:00:00", "2026-07-31 23:59:59"))
    updated = json.loads(tool._update_calendar_event(
        event_id="ev1", calendar_id="primary", summary="Daily standup",
        attendees=["me@example.test", "ben@example.test"], send_updates="all"))

    assert [(item["summary"], item["calendar_id"]) for item in searched["events"]] == [
        ("Standup", "primary"), ("Retro", "team")]
    assert updated["status"] == "updated"
    [sent] = [arguments for _product, name, arguments in google.calls if name == "update_event"]
    assert sent["addedAttendees"] == [{"email": "ben@example.test"}]
    assert sent["removedAttendeeEmails"] == ["amy@example.test"]
    assert sent["notificationLevel"] == "ALL"
    assert google.events[("primary", "ev1")]["summary"] == "Daily standup"


def test_a_new_time_without_a_zone_is_in_the_calendars_own_zone(tool, google) -> None:
    google.calendars[0]["timeZone"] = "Australia/Sydney"
    google.add_event({"id": "ev1", "summary": "Dentist", "start": {"dateTime": "2026-12-23T16:00:00+11:00"},
                      "end": {"dateTime": "2026-12-23T16:45:00+11:00"}})

    tool._update_calendar_event(event_id="ev1", calendar_id="primary",
                                start_datetime="2026-12-23 17:00:00", end_datetime="2026-12-23 17:45:00")

    [sent] = [arguments for _product, name, arguments in google.calls if name == "update_event"]
    assert (sent["startTime"], sent["timeZone"]) == ("2026-12-23T17:00:00", "Australia/Sydney")


def test_a_delete_is_confirmed_with_google_only_by_the_persons_own_approval(tool, google, monkeypatch) -> None:
    google.add_event({"id": "ev1", "summary": "Dentist", "start": {"dateTime": "2026-07-14T09:00:00"},
                      "end": {"dateTime": "2026-07-14T10:00:00"}})
    # The person approved exactly this call on Row-Bot's card just now.
    monkeypatch.setattr(approval_gate, "decided_by", lambda: "person")

    deleted = json.loads(tool._delete_calendar_event("ev1", "primary", send_updates="none"))

    assert deleted["status"] == "deleted"
    assert google.answers == [("delete_event", "ALLOW_ONCE")]
    assert google.events == {}
    [sent] = [arguments for _product, name, arguments in google.calls if name == "delete_event"]
    assert sent["notificationLevel"] == "NONE"


def test_the_current_time_is_in_the_calendars_own_zone(tool) -> None:
    result = json.loads(tool._get_current_datetime())

    assert (result["ok"], result["timezone"]) == (True, "Europe/London")


def test_googles_refusal_is_a_structured_failure_not_retried(tool, google) -> None:
    google.fail["list_calendars"] = (429, "Too many requests")

    result = json.loads(tool._search_events("2026-07-01 00:00:00", "2026-07-31 23:59:59"))

    assert (result["ok"], result["error"]["category"], result["error"]["retryable"]) == (False, "quota", False)
    assert [name for _product, name, _arguments in google.calls] == []
