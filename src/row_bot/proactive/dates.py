"""Dates that matter, from memory: birthdays and anniversaries a week ahead, renewals and deadlines three days.

A date is a memory's property (``birthday: 1965-03-15``, ``renewal: 2026-12-01``) or, for a memory with none, a
date its words give (``dates_in_text``: what was said in chat is saved as words). Birthdays and anniversaries come
round every year; the rest happen once. One moment per date per year, re-checked just before it is shown (the
memory still says that date).
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import Any

from row_bot.proactive import sources as proactive_sources
from row_bot.proactive.model import Candidate, Evidence
from row_bot.proactive.watchers import Watcher

YEARLY = frozenset({"birthday", "anniversary"})
LEAD_DAYS = {"birthday": 7, "anniversary": 7}
DEFAULT_LEAD_DAYS = 3
_FULL = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")
_MONTH_DAY = re.compile(r"^(?:--)?(\d{2})-(\d{2})$")


# A date in a memory's words (English only: other words give no date, so no moment). Restraint first: the date must
# follow its kind's word with only linking words between ("birthday is on 19 December", "renews on 16 December"),
# so a passing mention ("birthday party planning doc, updated 2 December") or a date in another sentence is no
# date. A rule that can't tell gives none (a miss, never a wrong moment).
_KINDS = (("birthday", r"birthday|born"), ("anniversary", r"anniversary"),
          ("renewal", r"renewal|renews|renew|(?:is|are) due for renewal"), ("deadline", r"deadline"),
          ("due", r"due"), ("expires", r"expires|expiry(?: date)?|expiring|expiration(?: date)?"))
_MONTHS = {name: number for number, names in enumerate((
    ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",), ("june", "jun"),
    ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"), ("october", "oct"), ("november", "nov"),
    ("december", "dec")), start=1) for name in names}
_MONTH = r"(?P<{0}>" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?"
_DAY = r"(?:the\s+)?(?P<{0}>[0-3]?\d)(?:st|nd|rd|th)?"
_YEAR = r"(?:,?\s+(?P<year>(?:19|20)\d\d))?"
_DATE = (r"(?:(?P<iso>\d{4}-\d{2}-\d{2})"
         rf"|{_DAY.format('day')}(?:\s+of)?\s+{_MONTH.format('month')}{_YEAR}"
         rf"|{_MONTH.format('month2')}\s+{_DAY.format('day2')}(?!\d){_YEAR.replace('year', 'year2')})(?![\w-])")
# Only these between the kind's word and its date; a past tense ("was", "expired") is no coming date.
_LINK = r"(?:\s*[:\-\u2013\u2014]\s*|\s+(?:(?:is|falls|will\s+be|comes|on|by|in|date|day)\s+)*)"
_PAST = re.compile(r"\b(?:was|were|had|did|used\s+to|renewed|expired|ended)\b", re.IGNORECASE)
_KIND_DATES = [(field, re.compile(rf"(?P<owner>\b[\w\-]+(?:'|\u2019)s\s+)?\b(?:{words})\b(?P<link>{_LINK}){_DATE}",
                                  re.IGNORECASE)) for field, words in _KINDS]


def dates_in_text(subject: str, text: str, saved_on: date) -> dict[str, str]:
    """The dates *text* (a memory's words about *subject*) gives, by kind: a yearly date without its year as
    ``MM-DD``, any other as ``YYYY-MM-DD`` (one without its year: its first time on or after *saved_on*). A date
    said to be in the past, or another's birthday ("Ana's birthday" in a memory about Ben), gives none."""
    found: dict[str, str] = {}
    for field, pattern in _KIND_DATES:
        for match in pattern.finditer(text or ""):
            owner = (match.group("owner") or "").strip()[:-2].strip("'\u2019").lower()
            if owner and owner not in subject.lower() and field in YEARLY:
                continue
            before = text[max(0, match.start() - 40):match.start()]
            if field not in YEARLY and (_PAST.search(match.group("link")) or _PAST.search(before.split(".")[-1])):
                continue
            value = _value(match, field, saved_on)
            if value:
                found.setdefault(field, value)
                break
    return found


def _value(match: re.Match[str], field: str, saved_on: date) -> str | None:
    if match.group("iso"):
        return match.group("iso")
    groups = match.groupdict()
    month = _MONTHS[(groups["month"] or groups["month2"]).lower().rstrip(".")]
    day, year = int(groups["day"] or groups["day2"]), groups["year"] or groups["year2"]
    try:
        if year:
            return date(int(year), month, day).isoformat()
        if field in YEARLY:
            date(2000, month, day)  # A day the month has (2000 has a 29 February).
            return f"{month:02d}-{day:02d}"
        found = _on(saved_on.year, month, day)
        return (found if found >= saved_on else _on(saved_on.year + 1, month, day)).isoformat()
    except ValueError:
        return None


def next_date(value: str, field: str, today: date) -> date | None:
    """The next time *value* comes round from *today* (yearly fields), or the date itself; None if past or
    unreadable."""
    text = value.strip()
    full, month_day = _FULL.match(text), _MONTH_DAY.match(text)
    try:
        if full:
            year, month, day = (int(part) for part in full.groups())
        elif month_day and field in YEARLY:
            year, (month, day) = today.year, (int(part) for part in month_day.groups())
        else:
            return None
        if field in YEARLY:
            occurrence = _on(today.year, month, day)
            return occurrence if occurrence >= today else _on(today.year + 1, month, day)
        found = date(year, month, day)
    except ValueError:
        return None
    return found if found >= today else None


def _on(year: int, month: int, day: int) -> date:
    try:
        return date(year, month, day)
    except ValueError:  # 29 February in a year without one.
        return date(year, month, day - 1)


def _days_words(days: int, occurrence: date) -> str:
    return "today" if days == 0 else "tomorrow" if days == 1 else f"on {occurrence:%A %d %B}"


def day_of(moment: dict[str, Any]) -> float | None:
    """The day a date's moment is about, at noon (so a phone in another time zone still counts the same days);
    None for any other moment."""
    if moment["kind"] != "date":
        return None
    try:
        return datetime.combine(date.fromisoformat(moment["dedupe_key"].rsplit(":", 1)[-1]), time(12)).timestamp()
    except ValueError:
        return None


def remembered(moments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*moments* without the reminders whose memory isn't saved any more: a Forget keeps their words until its Undo
    ends, but nothing shows them meanwhile."""
    from row_bot import knowledge_graph

    return [moment for moment in moments if all(
        knowledge_graph.get_entity(str(item.get("id") or "")) is not None
        for item in moment["evidence"] if item.get("source") == "memory")]


class DatesWatcher(Watcher):
    name = "dates"
    source = "memory"
    every_seconds = 6 * 3600

    def __init__(self, memory: Any | None = None) -> None:
        self.memory = proactive_sources.MemorySource() if memory is None else memory

    def scan(self, cursor: dict[str, Any], now: float) -> tuple[list[Candidate], dict[str, Any]]:
        today = datetime.fromtimestamp(now).date()
        found: list[Candidate] = []
        for item in self.memory.dated():
            occurrence = next_date(item.value, item.field, today)
            if occurrence is None:
                continue
            days = (occurrence - today).days
            if days > LEAD_DAYS.get(item.field, DEFAULT_LEAD_DAYS):
                continue
            when = _days_words(days, occurrence)
            title = (f"{item.subject}'s {item.field} is {when}" if item.field in YEARLY
                     else f"{item.subject}: {item.field} {when}")
            end_of_day = datetime.combine(occurrence + timedelta(days=1), datetime.min.time()).timestamp()
            found.append(Candidate(
                kind="date", key=f"date:{item.entity_id}:{item.field}:{occurrence.isoformat()}", title=title,
                summary=f"Memory says {item.subject}'s {item.field} is {occurrence.isoformat()} ({when}).",
                evidence=(Evidence("memory", item.entity_id, item.subject, "memory", seen=item.value),),
                topic=item.subject, expires_at=end_of_day, actions=({"id": "open_source", "label": "Open memory"},)))
        return found, {}

    def recheck(self, moment: dict[str, Any], now: float) -> bool | None:
        evidence = moment["evidence"][0]
        field = moment["dedupe_key"].split(":")[2]
        return self.memory.value(evidence["id"], field) == evidence["seen"]
