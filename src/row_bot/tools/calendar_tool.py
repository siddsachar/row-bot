"""Google Calendar tools, through Google's own Calendar MCP server (G2).

The tools keep the names and arguments they had over Calendar's REST API, except moving an event to another
calendar, which Google's server doesn't offer. Every change asks first, by the approval level (W21); one that
invites or tells guests is the person's own to approve even under Auto (``approval_card``).
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import threading
from datetime import date, datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from row_bot import account_tokens, google_accounts, google_mcp
from row_bot.tools import registry
from row_bot.tools.base import BaseTool
from row_bot.tools.google_workspace_tool import account_line, card_slot, for_accounts, google_call, with_account

logger = logging.getLogger(__name__)

# Calendar operations — tiered by risk.
_READ_OPS = ["get_current_datetime", "search_events"]
_WRITE_OPS = [
    "create_calendar_event",
    "create_calendar_events",
    "update_calendar_event",
]
_DESTRUCTIVE_OPS = ["delete_calendar_event"]
ALL_OPERATIONS = _READ_OPS + _WRITE_OPS + _DESTRUCTIVE_OPS
DEFAULT_OPERATIONS = _READ_OPS + _WRITE_OPS
# Every change asks first, by the approval level (W21); one that invites or tells guests is the person's own to
# approve even under Auto (``approval_card``).
CHANGE_OPERATIONS = frozenset(_WRITE_OPS + _DESTRUCTIVE_OPS)
# The send_updates values that email an event's guests, and what Google's server calls each.
_TELLS_GUESTS = {"all", "externalOnly"}
_NOTIFY = {"all": "ALL", "externalOnly": "EXTERNAL_ONLY", "none": "NONE"}
_MAX_CALENDARS = 25  # Searched at most in one search; each is one request to Google.

_MUTATIONS = threading.RLock()  # One change at a time, so a duplicate check sees the event made just before.
# The Google account (its keychain slot) this call reads and changes: the default's unless the call names another.
_SLOT: contextvars.ContextVar[str] = contextvars.ContextVar("row_bot_calendar_slot", default="google")


def _json_result(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def _failure_result(operation: str, error: Exception, *, event_id: str = "") -> dict[str, Any]:
    if isinstance(error, google_mcp.GoogleError):
        category, detail = error.code, error.words
    else:
        category, detail = "validation", str(error)
    result: dict[str, Any] = {"ok": False, "operation": operation, "status": "failed",
                              "error": {"category": category, "detail": detail,
                                        "retryable": category in {"unreachable"}}}
    if event_id:
        result["event_id"] = event_id
    return result


def _call(tool: str, arguments: dict[str, Any], *, operation: str, card: dict[str, Any] | None = None) -> Any:
    return google_call("calendar", tool, arguments, tool_name=operation, gated=operation in CHANGE_OPERATIONS,
                       card=card, slot=_SLOT.get())


class _CurrentDatetimeInput(BaseModel):
    calendar_id: str = Field(
        default="primary", description="Calendar ID. Defaults to 'primary'."
    )


class _SearchEventsInput(BaseModel):
    min_datetime: str = Field(
        description="Start datetime in 'YYYY-MM-DD HH:MM:SS' format."
    )
    max_datetime: str = Field(
        description="End datetime in 'YYYY-MM-DD HH:MM:SS' format."
    )
    max_results: int = Field(
        default=10, ge=1, le=250, description="Maximum results per calendar."
    )
    query: Optional[str] = Field(
        default=None, description="Optional free-text event search term."
    )


class _CreateEventInput(BaseModel):
    summary: str = Field(description="The event title.")
    start_datetime: str = Field(
        description="Start in 'YYYY-MM-DD HH:MM:SS' or all-day 'YYYY-MM-DD' format."
    )
    end_datetime: str = Field(
        description="End in 'YYYY-MM-DD HH:MM:SS' or all-day 'YYYY-MM-DD' format."
    )
    timezone: str = Field(description="IANA timezone, for example 'Europe/London'.")
    calendar_id: str = Field(default="primary", description="Destination calendar ID.")
    recurrence: Optional[dict[str, Any]] = Field(default=None)
    location: Optional[str] = Field(default=None)
    description: Optional[str] = Field(default=None)
    attendees: Optional[list[str]] = Field(default=None)
    reminders: None | bool | list[dict[str, Any]] = Field(default=None)
    conference_data: Optional[bool] = Field(default=None)
    color_id: Optional[str] = Field(default=None)
    idempotency_key: Optional[str] = Field(
        default=None,
        description=(
            "Optional stable key used to distinguish intentionally similar events. "
            "Omit it for normal duplicate-safe creation."
        ),
    )


class _BulkCreateEventsInput(BaseModel):
    events: list[_CreateEventInput] = Field(
        min_length=1,
        max_length=100,
        description="Events to create. They are processed safely in the supplied order.",
    )


class _UpdateEventInput(BaseModel):
    event_id: str
    calendar_id: str = "primary"
    summary: Optional[str] = None
    start_datetime: Optional[str] = None
    end_datetime: Optional[str] = None
    timezone: Optional[str] = None
    recurrence: Optional[dict[str, Any]] = None
    location: Optional[str] = None
    description: Optional[str] = None
    attendees: Optional[list[str]] = None
    reminders: None | bool | list[dict[str, Any]] = None
    conference_data: Optional[bool] = None
    color_id: Optional[str] = None
    send_updates: Optional[str] = None


class _DeleteEventInput(BaseModel):
    event_id: str
    calendar_id: str = "primary"
    send_updates: Optional[str] = None


def _event_times(start: str, end: str, timezone: str) -> dict[str, Any]:
    """Google's start, end and time zone for an event: all-day dates, or local times in an IANA zone."""
    try:
        start_date, end_date = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        start_date = end_date = None
    if start_date is not None and end_date is not None and len(start) == 10 and len(end) == 10:
        if end_date <= start_date:
            raise ValueError("The event end date must be after its start date.")
        return {"startTime": start, "endTime": end, "allDay": True}
    try:
        ZoneInfo(timezone)
        start_dt = datetime.strptime(start, "%Y-%m-%d %H:%M:%S")
        end_dt = datetime.strptime(end, "%Y-%m-%d %H:%M:%S")
    except (ValueError, KeyError) as exc:
        raise ValueError(
            "Calendar datetimes must use 'YYYY-MM-DD HH:MM:SS' with a valid IANA timezone, "
            "or both values must be all-day 'YYYY-MM-DD' dates."
        ) from exc
    if end_dt <= start_dt:
        raise ValueError("The event end time must be after its start time.")
    return {"startTime": start_dt.isoformat(), "endTime": end_dt.isoformat(), "timeZone": timezone}


def _validate_attendees(attendees: Optional[list[str]]) -> list[str] | None:
    if attendees is None:
        return None
    email_pattern = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    for email in attendees:
        if not email_pattern.match(email):
            raise ValueError(f"Invalid attendee email address: {email}")
    return list(dict.fromkeys(attendees))


def _reminders(reminders: None | bool | list[dict[str, Any]]) -> dict[str, Any]:
    if reminders is None:
        return {}
    if isinstance(reminders, bool):
        return {"useDefaultReminders": reminders}
    overrides = []
    for reminder in reminders:
        method, minutes = reminder.get("method"), reminder.get("minutes")
        if method not in {"email", "popup"}:
            raise ValueError("Reminder method must be 'email' or 'popup'.")
        if not isinstance(minutes, int) or minutes < 0:
            raise ValueError("Reminder minutes must be a non-negative integer.")
        overrides.append({"method": method, "minutes": minutes})
    return {"useDefaultReminders": False, "overrideReminders": overrides}


def _recurrence(recurrence: Any) -> list[str] | None:
    if recurrence is None:
        return None
    if not isinstance(recurrence, dict):
        raise ValueError("Recurrence must be an object of RRULE fields.")
    return ["RRULE:" + ";".join(f"{key}={value}" for key, value in recurrence.items() if value is not None)]


def _event_arguments(payload: dict[str, Any]) -> dict[str, Any]:
    summary = str(payload.get("summary") or "").strip()
    if not summary:
        raise ValueError("Calendar event summary cannot be empty.")
    attendees = _validate_attendees(payload.get("attendees"))
    return {
        "calendarId": str(payload.get("calendar_id") or "primary"), "summary": summary,
        **_event_times(str(payload["start_datetime"]), str(payload["end_datetime"]), str(payload["timezone"])),
        "location": payload.get("location"), "description": payload.get("description"),
        "attendees": [{"email": email} for email in attendees] if attendees else None,
        "recurrenceData": _recurrence(payload.get("recurrence")),
        "addGoogleMeetUrl": True if payload.get("conference_data") else None,
        "colorId": payload.get("color_id"), **_reminders(payload.get("reminders")),
    }


def _start_of(event: dict[str, Any]) -> str:
    start = event.get("start") or {}
    return str(start.get("dateTime") or start.get("date") or "")


def _same_start(found: str, wanted: str) -> bool:
    """Whether an event's start (Google's, maybe with an offset or in another display zone) is the one asked for."""
    if len(wanted) == 10:
        return found[:10] == wanted
    return found[:19] == wanted[:19]


def _existing(arguments: dict[str, Any]) -> dict[str, Any] | None:
    """An event already there with this title at this start: creating it again would be a duplicate."""
    start = str(arguments["startTime"])
    window_end = (date.fromisoformat(start) + timedelta(days=1)).isoformat() if len(start) == 10 else arguments["endTime"]
    found = _call("list_events", {"calendarId": arguments["calendarId"], "startTime": start, "endTime": window_end,
                                  "timeZone": arguments.get("timeZone"), "pageSize": 50},
                  operation="search_events")
    for event in (found or {}).get("events") or []:
        if (isinstance(event, dict) and str(event.get("summary") or "").strip() == arguments["summary"]
                and _same_start(_start_of(event), start) and event.get("status") != "cancelled"):
            return event
    return None


def _create_one(payload: dict[str, Any]) -> dict[str, Any]:
    operation = "create_calendar_event"
    try:
        arguments = _event_arguments(payload)
        if not payload.get("idempotency_key"):
            existing = _existing(arguments)
            if existing is not None:
                return {"ok": True, "operation": operation, "status": "already_present",
                        "event_id": str(existing.get("id") or ""), "html_link": existing.get("htmlLink", "")}
        event = _call("create_event", arguments, operation=operation, card=payload)
    except (google_mcp.GoogleError, ValueError) as error:
        return _failure_result(operation, error)
    event = event if isinstance(event, dict) else {}
    return {"ok": True, "operation": operation, "status": "created", "event_id": str(event.get("id") or ""),
            "html_link": event.get("htmlLink", "")}


# ── Approval cards ───────────────────────────────────────────────────────────


def _today(zone: str) -> date:
    """Today where the event is (a test stands in here)."""
    try:
        return datetime.now(ZoneInfo(zone)).date()
    except (KeyError, ValueError):
        return datetime.now().date()


def _day(day: date, zone: str) -> str:
    today = _today(zone)
    if day == today:
        return "today"
    if day == today + timedelta(days=1):
        return "tomorrow"
    return f"{day:%a} {day.day} {day:%b %Y}"


def _span(start: str, end: str, zone: str) -> str:
    """An event's time in words ("today 16:55–17:25", "Fri 23 Oct 2026, all day"); as given when it can't be read."""
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end) - timedelta(days=1)  # Google's end is the next day.
        return f"{_day(first, zone)}, all day" if last <= first else f"{_day(first, zone)} – {_day(last, zone)}, all day"
    except ValueError:
        pass
    try:
        begins, ends = datetime.fromisoformat(start), datetime.fromisoformat(end)
    except ValueError:
        return " – ".join(part for part in (start, end) if part)
    if begins.date() == ends.date():
        return f"{_day(begins.date(), zone)} {begins:%H:%M}–{ends:%H:%M}"
    return f"{_day(begins.date(), zone)} {begins:%H:%M} – {_day(ends.date(), zone)} {ends:%H:%M}"


def _event_span(event: dict[str, Any]) -> str:
    start, end = event.get("start") or {}, event.get("end") or {}
    first = str(start.get("dateTime") or start.get("date") or "")
    last = str(end.get("dateTime") or end.get("date") or first)
    return _span(first, last, str(start.get("timeZone") or "UTC")) if first else ""


def _guests(event: dict[str, Any]) -> list[str]:
    """An event's guests: everyone on it but the person themselves."""
    return [str(item["email"]) for item in event.get("attendees") or []
            if isinstance(item, dict) and item.get("email") and not item.get("self")]


def _people(emails: list[str]) -> str:
    shown = list(dict.fromkeys(emails))
    return ", ".join(shown[:5]) + (f" and {len(shown) - 5} more" if len(shown) > 5 else "")


def _short(text: Any, limit: int = 120) -> str:
    words = " ".join(str(text or "").split())
    return words if len(words) <= limit else words[: limit - 1].rstrip() + "…"


def _named(title: Any) -> str:
    return f"“{_short(title)}”" if str(title or "").strip() else "this event"


def _current(calendar_id: str, event_id: str) -> dict[str, Any]:
    """The event a card names, read from Google; empty when it can't be read (the card still asks)."""
    if not event_id:
        return {}
    try:
        found = google_mcp.call("calendar", "get_event", {"calendarId": calendar_id, "eventId": event_id},
                                slot=_SLOT.get())
        return dict(found) if isinstance(found, dict) else {}
    except Exception as exc:  # noqa: BLE001 -- the card still asks, with less detail
        logger.debug("The approval card couldn't read the Calendar event (%s)", type(exc).__name__)
        return {}


def _zone(calendar_id: str, event: dict[str, Any]) -> str:
    """The zone a new wall-clock time for ``event`` is in: the event's own, else its calendar's (never UTC by default,
    which would move the event for anyone not on UTC)."""
    own = (event.get("start") or {}).get("timeZone")
    if own:
        return str(own)
    try:
        found = google_mcp.call("calendar", "list_events", {"calendarId": calendar_id, "pageSize": 1},
                                slot=_SLOT.get())
    except google_mcp.GoogleError:
        return "UTC"
    return str((found if isinstance(found, dict) else {}).get("timeZone") or "UTC")


_EMAILS_GUESTS = {"all": "Yes", "externalOnly": "Only guests outside your organisation", "none": "No"}


def _created(event: dict[str, Any]) -> tuple[str, dict[str, Any], list[str]]:
    """One new event's time in words, its card fields and its guests."""
    zone = str(event.get("timezone") or "UTC")
    when = _span(str(event.get("start_datetime") or ""), str(event.get("end_datetime") or ""), zone)
    guests = [str(email) for email in event.get("attendees") or []]
    calendar_id = str(event.get("calendar_id") or "primary")
    return when, {
        "Event": event.get("summary"), "When": f"{when} ({zone})", "Where": event.get("location"),
        "Calendar": calendar_id if calendar_id != "primary" else None, "Guests": ", ".join(guests) or None,
        "Video call": "Google Meet" if event.get("conference_data") else None,
        "Repeats": event.get("recurrence") or None, "Description": event.get("description"),
    }, guests


def approval_card(tool: str, kwargs: dict[str, Any]) -> tuple[str, str, bool]:
    """A Google Calendar change's approval card, led by the account it changes while several are connected."""
    slot = card_slot(kwargs)
    bound = _SLOT.set(slot)
    try:
        question, description, tells = _card(tool, kwargs)
    finally:
        _SLOT.reset(bound)
    named = account_line(slot)
    return question, (f"Account: {named}\n{description}" if named else description), tells


def _card(tool: str, kwargs: dict[str, Any]) -> tuple[str, str, bool]:
    """A Google Calendar change's approval card: its question, what it will do as labelled fields, and whether it
    invites other people or tells an event's guests, which only the person approves (W21). Reads Google for the
    event an id names."""
    from row_bot.approval_messages import approval_fields

    given = {key: value for key, value in kwargs.items() if value is not None}
    calendar_id = str(given.get("calendar_id") or "primary")
    emails = given.get("send_updates") in _TELLS_GUESTS
    if tool == "create_calendar_events":
        events = [item.model_dump() if isinstance(item, BaseModel) else dict(item) for item in given.get("events") or []]
        if len(events) == 1:
            return _card("create_calendar_event", events[0])
        guests: list[str] = []
        fields: dict[str, Any] = {}
        for number, event in enumerate(events, 1):
            when, _fields, invited = _created(event)
            guests += invited
            fields[f"Event {number}"] = " · ".join(part for part in (
                f"{_named(event.get('summary'))} {when}", str(event.get("location") or ""),
                f"guests {_people(invited)}" if invited else "") if part)
        question = f"Create {len(events)} events" + (f" and send invitations to {_people(guests)}" if guests else "")
        tells = bool(guests)
    elif tool == "create_calendar_event":
        when, fields, guests = _created(given)
        question = f"Create {_named(given.get('summary'))} {when}" + (
            f" and send an invitation to {_people(guests)}" if guests else "")
        tells = bool(guests)
    else:
        event_id = str(given.get("event_id") or "")
        current = _current(calendar_id, event_id)
        title, before = current.get("summary"), _guests(current)
        # Asked to email guests but the event couldn't be read: it may have some.
        told = emails and (bool(before) or not current)
        if tool == "update_calendar_event":
            after = [str(email) for email in given["attendees"]] if "attendees" in given else before
            invited = [email for email in after if email not in before]
            told = emails and (bool(before or after) or not current)
            new_time = "start_datetime" in given and "end_datetime" in given
            zone = str(given.get("timezone") or (_zone(calendar_id, current) if new_time else "UTC"))
            fields = {
                "Event": title or event_id, "New title": given.get("summary") if given.get("summary") != title else None,
                "New time" if new_time else "When": (
                    f"{_span(str(given['start_datetime']), str(given['end_datetime']), zone)} ({zone})"
                    if new_time else _event_span(current)),
                "Where": given.get("location") or current.get("location"), "Guests": ", ".join(after) or None,
                "Emails guests": _EMAILS_GUESTS.get(str(given.get("send_updates") or "")),
                "Repeats": given.get("recurrence") or None, "Description": given.get("description"),
            }
            if told:
                question = f"Change {_named(title)} and email the change to {_people(before + after) or 'its guests'}"
            elif invited:
                question = f"Change {_named(title)} and invite {_people(invited)}"
            else:
                question = f"Change {_named(title)}"
            tells = told or bool(invited)
        else:
            when = _event_span(current)
            fields = {"Event": title or event_id, "When": when, "Calendar": calendar_id,
                      "Guests": ", ".join(before) or None,
                      "Emails guests": _EMAILS_GUESTS.get(str(given.get("send_updates") or ""))}
            question = f"Delete {_named(title)}" + (f" {when}" if when else "") + (
                f" and email {_people(before) or 'its guests'} that it's cancelled" if told else "")
            tells = told
    question = question[:239] + "?"
    return question, approval_fields({key: value for key, value in fields.items() if value}) or question, tells


class CalendarTool(BaseTool):
    @property
    def name(self) -> str:
        return "calendar"

    @property
    def display_name(self) -> str:
        return "📅 Google Calendar"

    @property
    def description(self) -> str:
        return (
            "View, search, create, and manage Google Calendar events. "
            "Use the bulk create operation whenever more than one event is requested."
        )

    @property
    def enabled_by_default(self) -> bool:
        return False

    @property
    def required_api_keys(self) -> dict[str, str]:
        return {}

    @property
    def config_schema(self) -> dict[str, dict]:
        return {
            "credentials_path": {
                "label": "Your own client file (kept outside Row-Bot)",
                "type": "text",
                "default": "",
            },
            "selected_operations": {
                "label": "Allowed operations",
                "type": "multicheck",
                "default": DEFAULT_OPERATIONS,
                "options": ALL_OPERATIONS,
            },
        }

    @property
    def destructive_tool_names(self) -> set[str]:
        return set(CHANGE_OPERATIONS)

    @property
    def untrusted_tool_names(self) -> set[str]:
        # Event titles and descriptions come from whoever sent the invitation.
        return {"search_events"}

    def has_credentials_file(self) -> bool:
        """Whether Google's Desktop client is saved (or the person keeps their own client file)."""
        return account_tokens.google_client() is not None

    def is_authenticated(self) -> bool:
        return any("calendar" in account_tokens.google_granted(item.slot) for item in google_accounts.listed())

    def check_token_health(self) -> tuple[str, str]:
        return account_tokens.check_google()

    def _get_selected_operations(self) -> list[str]:
        configured = self.get_config("selected_operations", DEFAULT_OPERATIONS)
        selected = [operation for operation in configured if operation in ALL_OPERATIONS]
        # Existing installations predate the bulk operation. Enabling single create
        # implicitly enables its safer multi-event companion.
        if "create_calendar_event" in selected and "create_calendar_events" not in selected:
            selected.append("create_calendar_events")
        return selected

    def _get_current_datetime(self, calendar_id: str = "primary") -> str:
        try:
            found = _call("list_events", {"calendarId": calendar_id, "pageSize": 1}, operation="get_current_datetime")
            timezone = str((found or {}).get("timeZone") or "UTC")
            now = datetime.now(ZoneInfo(timezone)).strftime("%Y-%m-%d %H:%M:%S")
        except (google_mcp.GoogleError, KeyError, ValueError) as error:
            return _json_result(_failure_result("get_current_datetime", error))
        return _json_result({"ok": True, "operation": "get_current_datetime", "status": "ok",
                             "calendar_id": calendar_id, "timezone": timezone, "datetime": now})

    def _search_events(self, min_datetime: str, max_datetime: str, max_results: int = 10,
                       query: Optional[str] = None) -> str:
        operation = "search_events"
        try:
            start = datetime.strptime(min_datetime, "%Y-%m-%d %H:%M:%S").isoformat()
            end = datetime.strptime(max_datetime, "%Y-%m-%d %H:%M:%S").isoformat()
            listed = _call("list_calendars", {"pageSize": _MAX_CALENDARS}, operation=operation)
            events: list[dict[str, Any]] = []
            for calendar in ((listed or {}).get("calendars") or [])[:_MAX_CALENDARS]:
                calendar_id = str(calendar.get("id") or "") if isinstance(calendar, dict) else ""
                if not calendar_id:
                    continue
                found = _call("list_events", {
                    "calendarId": calendar_id, "startTime": start, "endTime": end,
                    "timeZone": calendar.get("timeZone"), "pageSize": max(1, min(int(max_results), 250)),
                    "orderBy": "startTime", "fullText": query or None}, operation=operation)
                for event in (found or {}).get("events") or []:
                    if not isinstance(event, dict):
                        continue
                    end_at = event.get("end") or {}
                    events.append({"event_id": event.get("id", ""), "calendar_id": calendar_id,
                                   "summary": event.get("summary", "(no title)"), "start": _start_of(event),
                                   "end": end_at.get("dateTime") or end_at.get("date", ""),
                                   "location": event.get("location", ""), "description": event.get("description", ""),
                                   "calendar": calendar.get("summary", "")})
        except (google_mcp.GoogleError, ValueError) as error:
            return _json_result(_failure_result(operation, error))
        return _json_result({"ok": True, "operation": operation, "status": "ok", "events": events,
                             "count": len(events)})

    def _create_calendar_event(self, **kwargs: Any) -> str:
        with _MUTATIONS:
            return _json_result(_create_one(dict(kwargs)))

    def _create_calendar_events(self, events: list[_CreateEventInput]) -> str:
        with _MUTATIONS:
            results = [_create_one(event.model_dump() if isinstance(event, BaseModel) else dict(event))
                       for event in events]
        counts = {
            "created": sum(result.get("status") == "created" for result in results),
            "already_present": sum(result.get("status") == "already_present" for result in results),
            "failed": sum(not result.get("ok") for result in results),
        }
        return _json_result({"ok": counts["failed"] == 0, "operation": "create_calendar_events",
                             "status": "completed" if counts["failed"] == 0 else "partial_failure",
                             "counts": counts, "results": results})

    def _update_calendar_event(self, **kwargs: Any) -> str:
        operation = "update_calendar_event"
        payload = dict(kwargs)
        event_id = str(payload.pop("event_id"))
        calendar_id = str(payload.pop("calendar_id", "primary"))
        try:
            arguments: dict[str, Any] = {"calendarId": calendar_id, "eventId": event_id}
            start, end = payload.get("start_datetime"), payload.get("end_datetime")
            if (start is None) != (end is None):
                raise ValueError("Start and end must be updated together.")
            current = _current(calendar_id, event_id) if (start is not None or payload.get("attendees") is not None) else {}
            if start is not None:
                zone = payload.get("timezone") or _zone(calendar_id, current)
                arguments.update(_event_times(str(start), str(end), str(zone)))
            attendees = _validate_attendees(payload.get("attendees"))
            if attendees is not None:
                before = [str(item.get("email")) for item in current.get("attendees") or [] if isinstance(item, dict)]
                arguments["addedAttendees"] = [{"email": email} for email in attendees if email not in before] or None
                arguments["removedAttendeeEmails"] = [email for email in before if email not in attendees] or None
            arguments.update({"summary": payload.get("summary"), "location": payload.get("location"),
                              "description": payload.get("description"), "colorId": payload.get("color_id"),
                              "recurrenceData": _recurrence(payload.get("recurrence")),
                              "addGoogleMeetUrl": True if payload.get("conference_data") else None,
                              "notificationLevel": _NOTIFY.get(str(payload.get("send_updates") or "")),
                              **_reminders(payload.get("reminders"))})
            with _MUTATIONS:
                updated = _call("update_event", arguments, operation=operation, card=kwargs)
        except (google_mcp.GoogleError, ValueError) as error:
            return _json_result(_failure_result(operation, error, event_id=event_id))
        updated = updated if isinstance(updated, dict) else {}
        return _json_result({"ok": True, "operation": operation, "status": "updated",
                             "event_id": str(updated.get("id") or event_id), "html_link": updated.get("htmlLink", "")})

    def _delete_calendar_event(self, event_id: str, calendar_id: str = "primary",
                               send_updates: Optional[str] = None) -> str:
        operation = "delete_calendar_event"
        try:
            with _MUTATIONS:
                _call("delete_event", {"calendarId": calendar_id, "eventId": event_id,
                                       "notificationLevel": _NOTIFY.get(str(send_updates or ""))}, operation=operation,
                      card={"event_id": event_id, "calendar_id": calendar_id, "send_updates": send_updates})
        except google_mcp.GoogleError as error:
            return _json_result(_failure_result(operation, error, event_id=event_id))
        return _json_result({"ok": True, "operation": operation, "status": "deleted", "event_id": event_id})

    def as_langchain_tools(self) -> list[StructuredTool]:
        """Return the selected Calendar tools, served by Google's Calendar MCP server."""
        if not self.has_credentials_file() or not self.is_authenticated():
            return []

        tool_definitions = {
            "get_current_datetime": (
                self._get_current_datetime,
                _CurrentDatetimeInput,
                "Get the current date, time, and timezone for a Calendar.",
            ),
            "search_events": (
                self._search_events,
                _SearchEventsInput,
                "Search all accessible Google Calendars in a date/time range.",
            ),
            "create_calendar_event": (
                self._create_calendar_event,
                _CreateEventInput,
                "Create one duplicate-safe Google Calendar event. Use create_calendar_events for two or more events.",
            ),
            "create_calendar_events": (
                self._create_calendar_events,
                _BulkCreateEventsInput,
                "Create multiple Google Calendar events safely in one ordered, duplicate-safe operation.",
            ),
            "update_calendar_event": (
                self._update_calendar_event,
                _UpdateEventInput,
                "Update an existing Google Calendar event.",
            ),
            "delete_calendar_event": (
                self._delete_calendar_event,
                _DeleteEventInput,
                "Delete a Google Calendar event.",
            ),
        }
        tools = []
        for operation in self._get_selected_operations():
            definition = tool_definitions.get(operation)
            if definition is None:
                continue
            function, schema, description = definition
            read = operation not in CHANGE_OPERATIONS
            tools.append(
                StructuredTool.from_function(
                    func=_for_account(function, read=read),
                    name=operation,
                    description=description,
                    args_schema=with_account(schema, read=read),
                )
            )
        return tools

    def execute(self, query: str) -> str:
        return "Use the individual Calendar operations instead."


def _for_account(function: Any, *, read: bool) -> Any:
    """A Calendar operation run with the account the call names (the default's when it names none), or, for a read
    that says all, with every account."""
    def run(**kwargs: Any) -> str:
        account = kwargs.pop("account", "")

        def one(item: google_accounts.GoogleAccount) -> str:
            bound = _SLOT.set(item.slot)
            try:
                return function(**kwargs)
            finally:
                _SLOT.reset(bound)

        return for_accounts(account, read=read, run=one)
    return run


registry.register(CalendarTool())
