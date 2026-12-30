"""What the watchers read: the person's own connected mail, calendars, chats, memory and Monitor.

Each source is a small read-only adapter over an integration Row-Bot already has (Gmail and Google Calendar
through the Google sign-in, Outlook mail and calendar through Microsoft Graph, chats in threads.db, memory
in the knowledge graph, Monitor's kept checks). A source is *available* only when its integration is
signed in and its tool is on; otherwise its watcher is skipped. Nothing here sends, changes or deletes,
and nothing here calls a model. Tests hand the watchers fakes with the same shape.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Protocol

from row_bot import memory_switch

logger = logging.getLogger(__name__)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SNIPPET_CHARS = 300


@dataclass(frozen=True)
class MailThread:
    """A thread whose last message is the person's (``sent``) or someone else's (waiting on the person)."""

    source: str  # gmail or outlook
    thread_id: str
    last_message_id: str
    other: str  # Who it is with: their address or name.
    subject: str
    at: float  # When its last message was sent or received.
    snippet: str = ""  # The last message's opening words: untrusted, from outside.
    account: str = ""  # Which Google account it is in, while several are connected ("" otherwise).


@dataclass(frozen=True)
class Event:
    source: str  # google_calendar or outlook_calendar
    id: str
    title: str
    start: float
    end: float
    attendees: tuple[str, ...] = ()
    has_files: bool = False
    cancelled: bool = False
    account: str = ""  # Which Google account's calendar it is in, while several are connected ("" otherwise).


@dataclass(frozen=True)
class ChatLine:
    """One of the person's own messages in a chat."""

    conversation_id: str
    conversation_title: str
    text: str

    @property
    def id(self) -> str:
        return text_id(self.text)


def text_id(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class MailSource(Protocol):
    name: str

    def available(self) -> bool: ...
    def unanswered_sent(self, since: float, before: float) -> list[MailThread]: ...
    def waiting_on_me(self, since: float, before: float) -> list[MailThread]: ...
    def still_last(self, thread_id: str, message_id: str) -> bool | None: ...


class CalendarSource(Protocol):
    name: str

    def available(self) -> bool: ...
    def events(self, start: float, end: float) -> list[Event]: ...
    def event(self, event_id: str) -> Event | None: ...


def _tool_ready(name: str) -> bool:
    from row_bot.tools import registry

    tool = registry.get_tool(name)
    return bool(tool is not None and registry.is_enabled(name) and tool.is_authenticated())


def _google_working(slot: str = "google") -> bool:
    """A Google sign-in can be read now (H1). One that has lapsed pauses the watchers reading it until the
    person signs in again; otherwise Google's own check runs, which costs nothing while the access is fresh
    and renews it (as the scan would) when it has run out, so a refused renewal pauses them at once."""
    from row_bot import account_tokens

    return not account_tokens.lapsed(slot) and account_tokens.check_google(slot)[0] != "expired"


def _google_accounts(product: str) -> list[tuple[str, str]]:
    """The Google accounts a watcher reads, as (keychain slot, the address a moment names it by: "" with one
    account): every connected account whose sign-in allows the product and works now."""
    from row_bot import account_tokens, google_accounts

    accounts = google_accounts.listed()
    named = len(accounts) > 1
    return [(item.slot, item.label if named else "") for item in accounts
            if product in account_tokens.google_granted(item.slot) and _google_working(item.slot)]


_OTHER_ACCOUNT = "|g:"  # Joins an id from another Google account than the default to its account's subject.


def own_id(google_id: str, slot: str) -> str:
    """Google's id for a thread or event, marked with its account unless it is the default's."""
    return google_id if slot == "google" else f"{google_id}{_OTHER_ACCOUNT}{slot.removeprefix('google:')}"


def google_id(own: str) -> tuple[str, str]:
    """(Google's id, the keychain slot of its account) for an id :func:`own_id` made."""
    found, _sep, subject = own.partition(_OTHER_ACCOUNT)
    return found, (f"google:{subject}" if subject else "google")


def _address(text: str) -> str:
    found = _EMAIL.search(text or "")
    return found.group(0).lower() if found else ""


def _iso(value: float) -> str:
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_time(value: str) -> float:
    """An ISO time from Google or Graph (Graph sends seven fraction digits and no zone: UTC)."""
    text = re.sub(r"(\.\d{6})\d+", r"\1", str(value or "").replace("Z", "+00:00"))
    moment = datetime.fromisoformat(text)
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp()



def _saved_on(entity: dict[str, Any]) -> date:
    """The local day a memory was last saved (today when it doesn't say)."""
    try:
        return datetime.fromtimestamp(_parse_time(str(entity.get("updated_at") or entity.get("created_at")))).date()
    except (TypeError, ValueError):
        return date.today()


# --- Gmail and Google Calendar -----------------------------------------------------------------------------

def _google(product: str, tool: str, arguments: dict[str, Any], slot: str = "google") -> dict:
    """One read from Google's MCP server for a product (G2). Never confirms anything: watchers only read."""
    from row_bot import google_mcp

    found = google_mcp.call(product, tool, arguments, slot=slot)
    return found if isinstance(found, dict) else {}


def _mail_time(value: Any) -> float:
    """A Gmail message's date: RFC 3339, or the mail header's own form."""
    from email.utils import parsedate_to_datetime

    try:
        return _parse_time(str(value))
    except ValueError:
        try:
            return parsedate_to_datetime(str(value)).timestamp()
        except (TypeError, ValueError):
            return 0.0


class GmailSource:
    name = "gmail"

    def available(self) -> bool:
        return _tool_ready("gmail") and bool(_google_accounts("gmail"))

    @staticmethod
    def _last(thread: dict, slot: str) -> dict:
        """A thread's newest message; Google's search lists only a few, so a longer thread is read whole."""
        messages = [item for item in thread.get("messages") or [] if isinstance(item, dict)]
        if int(thread.get("messageCount") or len(messages)) > len(messages):
            messages = _google("gmail", "get_thread", {"threadId": thread["id"]}, slot).get("messages") or messages
        return max(messages, key=lambda item: _mail_time(item.get("date")), default={})

    def _scan(self, query: str, since: float, before: float, *, mine: bool) -> list[MailThread]:
        result = []
        for slot, named in _google_accounts("gmail"):  # Every account's mail; with several, each names its own.
            found = _google("gmail", "search_threads", {"query": query, "pageSize": 25}, slot)
            for thread in found.get("threads") or []:
                last = self._last(thread, slot)
                at = _mail_time(last.get("date"))
                if ("SENT" in (last.get("labelIds") or [])) != mine or not since <= at <= before:
                    continue
                other = ", ".join(last.get("toRecipients") or []) if mine else str(last.get("sender") or "")
                result.append(MailThread("gmail", own_id(str(thread["id"]), slot), str(last.get("id") or ""),
                                         _address(other) or other.strip(), str(last.get("subject") or ""), at,
                                         str(last.get("snippet") or "")[:_SNIPPET_CHARS], named))
        return result

    def unanswered_sent(self, since: float, before: float) -> list[MailThread]:
        return self._scan(f"in:sent after:{int(since)} before:{int(before)}", since, before, mine=True)

    def waiting_on_me(self, since: float, before: float) -> list[MailThread]:
        return self._scan(f"in:inbox category:primary is:important -from:me after:{int(since)} before:{int(before)}",
                          since, before, mine=False)

    def still_last(self, thread_id: str, message_id: str) -> bool | None:
        found, slot = google_id(thread_id)
        messages = _google("gmail", "get_thread", {"threadId": found}, slot).get("messages") or []
        newest = max(messages, key=lambda item: _mail_time(item.get("date")), default={})
        return bool(messages) and newest.get("id") == message_id


class GoogleCalendarSource:
    name = "google_calendar"

    def available(self) -> bool:
        return _tool_ready("calendar") and bool(_google_accounts("calendar"))

    @staticmethod
    def _event(calendar_id: str, item: dict, slot: str = "google", named: str = "") -> Event | None:
        start, end = item.get("start", {}).get("dateTime"), item.get("end", {}).get("dateTime")
        if not start or not end:
            return None  # All-day: nothing to prepare for at a time of day.
        attendees = tuple(str(person.get("email") or "") for person in item.get("attendees") or []
                          if not person.get("self") and not person.get("resource"))
        return Event("google_calendar", own_id(f"{calendar_id}|{item.get('id', '')}", slot),
                     str(item.get("summary") or ""), _parse_time(start), _parse_time(end), attendees,
                     bool(item.get("attachments")), item.get("status") == "cancelled", named)

    def events(self, start: float, end: float) -> list[Event]:
        found: list[Event] = []
        for slot, named in _google_accounts("calendar"):  # Every account's calendars.
            for calendar in _google("calendar", "list_calendars", {}, slot).get("calendars") or []:
                calendar_id = str(calendar.get("id") or "")
                items = _google("calendar", "list_events", {"calendarId": calendar_id, "startTime": _iso(start),
                                                            "endTime": _iso(end), "orderBy": "startTime",
                                                            "pageSize": 50}, slot)
                found.extend(event for item in items.get("events") or []
                             if (event := self._event(calendar_id, item, slot, named)))
        return found

    def event(self, event_id: str) -> Event | None:
        from row_bot import google_mcp

        found, slot = google_id(event_id)
        calendar_id, _sep, google_event = found.partition("|")
        from row_bot import google_accounts

        accounts = google_accounts.listed()
        named = next((item.label for item in accounts if item.slot == slot), "") if len(accounts) > 1 else ""
        try:
            item = _google("calendar", "get_event", {"calendarId": calendar_id, "eventId": google_event}, slot)
        except google_mcp.GoogleError as error:
            if error.code == "failed" and re.search(r"not ?found|404|410|deleted", error.words, re.I):
                return None
            raise
        return self._event(calendar_id, item, slot, named) if item else None


# --- Outlook mail and calendar (Microsoft Graph) -----------------------------------------------------------

def _graph(path: str, params: dict) -> list[dict]:
    """A Graph read for a watcher. A sign-in Microsoft no longer accepts is remembered as failed, so the
    Outlook watchers pause (their tools read it as needing a new sign-in) instead of failing every pass (H1)."""
    from row_bot import account_tokens, microsoft_account

    try:
        return microsoft_account.graph("GET", path, params=params,
                                       headers={"Prefer": 'outlook.timezone="UTC"'}).get("value") or []
    except microsoft_account.SignInError as error:
        if error.code in {"revoked", "not_signed_in", "client"}:
            account_tokens.record_check("microsoft", "expired")
        raise
    except microsoft_account.GraphError as error:
        if error.status == 401:
            account_tokens.record_check("microsoft", "expired")
        raise


def _graph_me() -> str:
    from row_bot import microsoft_account

    me = microsoft_account.graph("GET", "/me", params={"$select": "mail,userPrincipalName"})
    return str(me.get("mail") or me.get("userPrincipalName") or "").lower()


def _sender(message: dict) -> str:
    return str(((message.get("from") or {}).get("emailAddress") or {}).get("address") or "").lower()


class OutlookSource:
    name = "outlook"

    def available(self) -> bool:
        return _tool_ready("outlook_mail")

    @staticmethod
    def _conversation(conversation_id: str) -> list[dict]:
        quoted = conversation_id.replace("'", "''")
        messages = _graph("/me/messages", {"$filter": f"conversationId eq '{quoted}'", "$top": 25,
                                           "$select": "id,from,receivedDateTime,sentDateTime,bodyPreview"})
        return sorted(messages, key=lambda item: str(item.get("receivedDateTime") or item.get("sentDateTime") or ""))

    def _scan(self, folder: str, field: str, since: float, before: float, *, mine: bool) -> list[MailThread]:
        me = _graph_me()
        found = _graph(f"/me/mailFolders/{folder}/messages", {
            "$filter": f"{field} ge {_iso(since)} and {field} le {_iso(before)}", "$top": 25,
            "$select": "id,conversationId,subject,from,toRecipients,sentDateTime,receivedDateTime"})
        result, seen = [], set()
        for message in found:
            conversation = str(message.get("conversationId") or "")
            if not conversation or conversation in seen:
                continue
            seen.add(conversation)
            last = (self._conversation(conversation) or [message])[-1]
            if (_sender(last) == me) != mine:
                continue
            if mine:
                people = [(item.get("emailAddress") or {}).get("address", "") for item in message.get("toRecipients") or []]
                other = ", ".join(person for person in people if person)
            else:
                other = _sender(last)
            result.append(MailThread("outlook", conversation, str(last.get("id") or ""), other,
                                     str(message.get("subject") or ""),
                                     _parse_time(str(last.get("receivedDateTime") or last.get("sentDateTime"))),
                                     str(last.get("bodyPreview") or "")[:_SNIPPET_CHARS]))
        return result

    def unanswered_sent(self, since: float, before: float) -> list[MailThread]:
        return self._scan("sentitems", "sentDateTime", since, before, mine=True)

    def waiting_on_me(self, since: float, before: float) -> list[MailThread]:
        return self._scan("inbox", "receivedDateTime", since, before, mine=False)

    def still_last(self, thread_id: str, message_id: str) -> bool | None:
        messages = self._conversation(thread_id)
        return bool(messages) and str(messages[-1].get("id") or "") == message_id


class OutlookCalendarSource:
    name = "outlook_calendar"
    _FIELDS = "id,subject,start,end,attendees,isCancelled,hasAttachments,isAllDay"

    def available(self) -> bool:
        return _tool_ready("outlook_calendar")

    @staticmethod
    def _event(item: dict) -> Event | None:
        if item.get("isAllDay"):
            return None
        attendees = tuple(str((person.get("emailAddress") or {}).get("address") or "")
                          for person in item.get("attendees") or [])
        return Event("outlook_calendar", str(item.get("id") or ""), str(item.get("subject") or ""),
                     _parse_time(item["start"]["dateTime"]), _parse_time(item["end"]["dateTime"]), attendees,
                     bool(item.get("hasAttachments")), bool(item.get("isCancelled")))

    def events(self, start: float, end: float) -> list[Event]:
        items = _graph("/me/calendarView", {"startDateTime": _iso(start), "endDateTime": _iso(end), "$top": 50,
                                            "$select": self._FIELDS})
        return [event for item in items if (event := self._event(item))]

    def event(self, event_id: str) -> Event | None:
        from row_bot import microsoft_account
        from row_bot.microsoft_account import GraphError, segment

        try:
            item = microsoft_account.graph("GET", f"/me/events/{segment(event_id)}", params={"$select": self._FIELDS},
                                           headers={"Prefer": 'outlook.timezone="UTC"'})
        except GraphError as error:
            if error.status == 404:
                return None
            raise
        return self._event(item)


# --- Chats, memory and Monitor -----------------------------------------------------------------------------

# Conversations Proactive never reads: its own preparation, helpers' threads, and incognito chats.
_UNREAD_TYPES = ("proactive", "agent_child")


class ChatSource:
    """The person's own messages in their chats (never workflows', helpers', incognito or Proactive's own)."""

    name = "chats"

    def available(self) -> bool:
        return True

    def conversations(self, since: float) -> list[tuple[str, str]]:
        """(id, title) of chats changed since *since*, newest first."""
        from row_bot import threads

        threads._ensure_thread_db()
        with closing(sqlite3.connect(threads.DB_PATH)) as conn:
            rows = conn.execute(
                "SELECT thread_id, name FROM thread_meta WHERE COALESCE(deleted_at, '') = '' "
                f"AND COALESCE(thread_type, '') NOT IN ({', '.join('?' * len(_UNREAD_TYPES))}) "
                "AND COALESCE(incognito, 0) = 0 AND COALESCE(updated_at, '') > ? ORDER BY updated_at DESC LIMIT 50",
                (*_UNREAD_TYPES, datetime.fromtimestamp(since).isoformat())).fetchall()
        workflows = threads.get_workflow_thread_ids()
        return [(str(row[0]), str(row[1] or "")) for row in rows if row[0] not in workflows]

    def lines(self, conversation_id: str, title: str = "") -> list[ChatLine]:
        """The person's own messages in one chat, oldest first: none from a payment's turn on."""
        from row_bot import threads
        from row_bot.approval_review import person_messages
        from row_bot.turn_context import without_declined

        messages = threads.get_latest_checkpoint_messages(conversation_id)
        messages = without_declined(messages[:threads.readable_before_payment(conversation_id, messages)])
        return [ChatLine(conversation_id, title, text) for text in person_messages(messages, limit=200)]

    def still_there(self, conversation_id: str, line_id: str) -> bool | None:
        """Whether the chat is still there and still holds that message."""
        from row_bot import threads

        with closing(sqlite3.connect(threads.DB_PATH)) as conn:
            row = conn.execute("SELECT COALESCE(deleted_at, '') FROM thread_meta WHERE thread_id = ?",
                               (conversation_id,)).fetchone()
        if row is None or row[0]:
            return False
        return any(line.id == line_id for line in self.lines(conversation_id))


@dataclass(frozen=True)
class DatedMemory:
    entity_id: str
    subject: str
    field: str
    value: str


class MemorySource:
    """Dates kept in memory: an entity's properties like ``birthday`` or ``renewal``."""

    name = "memory"
    FIELDS = ("birthday", "anniversary", "renewal", "renews", "deadline", "due", "expires", "expiry", "date")

    def available(self) -> bool:
        return memory_switch.memory_on()

    def dated(self) -> list[DatedMemory]:
        from row_bot import knowledge_graph

        found: list[DatedMemory] = []
        if not self.available():
            return found
        for entity in knowledge_graph.iter_entities_snapshot():
            subject = str(entity.get("subject") or "")
            found.extend(DatedMemory(str(entity["id"]), subject, field, value)
                         for field, value in self._dates(entity).items())
        return found

    def value(self, entity_id: str, field: str) -> str | None:
        from row_bot import knowledge_graph

        entity = knowledge_graph.get_entity(entity_id) if self.available() else None
        return None if entity is None else self._dates(entity).get(field)

    def _dates(self, entity: dict[str, Any]) -> dict[str, str]:
        """An entity's dates by kind: its date properties or, with none, what its words say (said in chat, a date
        is saved in a memory's words, not as a property)."""
        from row_bot.memory_evolution import on_hold
        from row_bot.proactive.dates import dates_in_text

        if on_hold(entity):  # It waits for the person's review: nothing is made of it until then.
            return {}
        properties = entity.get("properties") or {}
        if isinstance(properties, str):
            try:
                properties = json.loads(properties or "{}")
            except ValueError:
                return {}
        kept = {str(field).lower(): value.strip() for field, value in
                (properties.items() if isinstance(properties, dict) else ())
                if str(field).lower() in self.FIELDS and isinstance(value, str) and value.strip()}
        if kept:
            return kept
        subject = str(entity.get("subject") or "")
        return dates_in_text(subject, f"{subject}. {entity.get('description') or ''}", _saved_on(entity))


class MonitorSource:
    """Monitor's own kept checks (they run on their own schedule; nothing is checked again here)."""

    name = "monitor"

    def available(self) -> bool:
        return True

    def checks(self) -> list[dict[str, Any]]:
        from row_bot.application.client_diagnosis import read_system_health

        return list(read_system_health()["checks"])


def mail_sources() -> list[MailSource]:
    return [GmailSource(), OutlookSource()]


def calendar_sources() -> list[CalendarSource]:
    return [GoogleCalendarSource(), OutlookCalendarSource()]
