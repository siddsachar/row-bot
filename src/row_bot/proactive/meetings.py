"""The calendar: meeting prep about ten minutes before, and meetings that moved or were cancelled.

- **Meeting prep**: an event with other people or files, starting within ``LEAD_SECONDS``, is urgent: it
  doesn't wait for a break. Row-Bot prepares a brief for it (read-only) while it waits.
- **Changes**: an event with other people that moved or was cancelled. The first pass only remembers what
  is there; changes are what differs from the last pass.

Every moment is re-checked just before it is shown: a meeting that was cancelled or moved since drops its
prep moment, and a "moved" moment whose meeting moved again is stale too.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from row_bot.proactive import sources as proactive_sources
from row_bot.proactive.model import Candidate, Evidence
from row_bot.proactive.watchers import Watcher

LEAD_SECONDS = 15 * 60
AHEAD_SECONDS = 24 * 3600


def _clock(value: float, now: float) -> str:
    moment = datetime.fromtimestamp(value)
    same_day = moment.date() == datetime.fromtimestamp(now).date()
    return moment.strftime("%H:%M") if same_day else moment.strftime("%a %H:%M")


def shown_title(moment: dict[str, Any], now: float) -> str:
    """A meeting prep moment's title as a surface shows it now: "Design review in 7 minutes", counted when it is
    shown, never when the moment was made (R3). Any other moment's title as it is."""
    title = str(moment.get("title") or "")
    if moment.get("kind") != "meeting_prep":
        return title
    seen = next((str(item.get("seen") or "") for item in moment.get("evidence") or []
                 if item.get("type") == "event"), "")
    if not seen.isdigit() or float(seen) <= now:
        return title
    minutes = max(1, round((float(seen) - now) / 60))
    return f"{title} in {minutes} minute{'' if minutes == 1 else 's'}"


class CalendarWatcher(Watcher):
    name = "calendar"
    source = "calendar"
    every_seconds = 5 * 60

    def __init__(self, calendars: list[Any] | None = None) -> None:
        self.calendars = proactive_sources.calendar_sources() if calendars is None else calendars

    def _ready(self) -> list[Any]:
        return [source for source in self.calendars if source.available()]

    def available(self) -> bool:
        return bool(self._ready())

    def scan(self, cursor: dict[str, Any], now: float) -> tuple[list[Candidate], dict[str, Any]]:
        known: dict[str, dict[str, Any]] | None = cursor.get("events")
        current: dict[str, dict[str, Any]] = {}
        found: list[Candidate] = []
        ready = self._ready()
        for source in ready:
            for event in source.events(now, now + AHEAD_SECONDS):
                if event.cancelled:
                    continue
                current[event.id] = {"source": source.name, "title": event.title, "start": event.start,
                                     "people": len(event.attendees)}
                if (event.attendees or event.has_files) and 0 < event.start - now <= LEAD_SECONDS:
                    found.append(self._prep(source.name, event, now))
        if known is not None:
            for event_id, before in known.items():
                if before["start"] <= now or not before["people"]:
                    continue
                if event_id in current:
                    if current[event_id]["start"] != before["start"]:
                        found.append(self._moved(event_id, before, current[event_id]["start"], now))
                    continue
                source = next((item for item in ready if item.name == before["source"]), None)
                if source is None:
                    continue
                event = source.event(event_id)
                if event is None or event.cancelled:
                    found.append(self._cancelled(event_id, before, now))
                elif event.start != before["start"]:
                    found.append(self._moved(event_id, before, event.start, now))
        return found, {"events": current}

    @staticmethod
    def _prep(source: str, event: Any, now: float) -> Candidate:
        people = len(event.attendees)
        return Candidate(
            kind="meeting_prep", key=f"meeting:{event.id}:{int(event.start)}",
            # No "in 14 minutes" in the title: it would still say so when shown later (R3). Each surface says how
            # soon when it shows the moment (``shown_title``; the client counts from ``starts_at``).
            # With several Google accounts, the meeting names the account whose calendar it is in.
            title=(event.title or "A meeting") + (f" ({event.account})" if getattr(event, "account", "") else ""),
            summary=(f"A meeting starts at {_clock(event.start, now)} with {people} other "
                     f"{'person' if people == 1 else 'people'}{' and files' if event.has_files else ''}."),
            evidence=(Evidence("event", event.id, event.title, source, seen=str(int(event.start))),),
            topic=event.title, urgency="urgent", expires_at=event.start + 5 * 60,
            untrusted=f"Event title: {event.title}\nAttendees: {', '.join(event.attendees[:10])}",
            actions=({"id": "open_brief", "label": "Open brief"},))

    def upcoming(self, start: float, end: float) -> list[tuple[Candidate, str]]:
        """Meetings with people or files between *start* and *end*, as the prep moment each will become (same
        dedupe key) and its title: Dream Cycle prepares their briefs ahead."""
        found = []
        for source in self._ready():
            for event in source.events(start, end):
                if not event.cancelled and (event.attendees or event.has_files):
                    candidate = self._prep(source.name, event, event.start - LEAD_SECONDS)
                    found.append((candidate, f"{event.title or 'A meeting'} at {_clock(event.start, event.start)}"))
        return found

    @staticmethod
    def _moved(event_id: str, before: dict[str, Any], start: float, now: float) -> Candidate:
        return Candidate(
            kind="change", key=f"moved:{event_id}:{int(start)}", title=f"“{before['title']}” moved to {_clock(start, now)}",
            summary=f"A meeting with {before['people']} others moved from {_clock(before['start'], now)} to {_clock(start, now)}.",
            evidence=(Evidence("event", event_id, before["title"], before["source"], seen=str(int(start))),),
            topic=before["title"], expires_at=start, untrusted=f"Event title: {before['title']}",
            actions=({"id": "open_source", "label": "Open calendar"},))

    @staticmethod
    def _cancelled(event_id: str, before: dict[str, Any], now: float) -> Candidate:
        return Candidate(
            kind="change", key=f"cancelled:{event_id}:{int(before['start'])}",
            title=f"“{before['title']}” at {_clock(before['start'], now)} was cancelled",
            summary=f"A meeting with {before['people']} others at {_clock(before['start'], now)} was cancelled.",
            evidence=(Evidence("event", event_id, before["title"], before["source"], seen="cancelled"),),
            topic=before["title"], expires_at=before["start"], untrusted=f"Event title: {before['title']}",
            actions=({"id": "open_source", "label": "Open calendar"},))

    def recheck(self, moment: dict[str, Any], now: float) -> bool | None:
        evidence = next((item for item in moment["evidence"] if item["type"] == "event"), None)
        source = next((item for item in self.calendars if evidence and item.name == evidence["source"]), None)
        if evidence is None or source is None or not source.available():
            return None
        event = source.event(evidence["id"])
        if evidence["seen"] == "cancelled":
            return event is None or event.cancelled
        return event is not None and not event.cancelled and str(int(event.start)) == evidence["seen"]
