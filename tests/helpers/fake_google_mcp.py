"""A fake of Google's Workspace MCP servers (G2), in memory, behind ``google_mcp``'s HTTP client.

Each of Google's six hosts answers stateless Streamable HTTP of protocol 2026-07-28 as Google documents it: one
POST per request, the client's capabilities in ``params._meta``, a reply as JSON or as an event stream
(``sse``). A tool Google confirms (``confirming``) first answers ``resultType: input_required`` with its form,
and runs only when the same call comes back with ``ALLOW_ONCE``; ``DENY_ONCE`` gets Google's declined error.
``fail`` makes one tool answer an HTTP status or a JSON-RPC error once, ``error_results`` a finished call's error. Every call is kept in ``calls`` and
every confirmation answer in ``answers``. Nothing reaches Google: ``install`` hands ``google_mcp`` a client on
an ``httpx.MockTransport`` and fakes the saved sign-in: one Google account, or several (``accounts``), each with
its own access token; ``slots`` records which account's sign-in each call that ran used.
"""

from __future__ import annotations

import base64
import itertools
import json
from types import SimpleNamespace
from typing import Any

import httpx

from row_bot import account_tokens, google_accounts, google_mcp

TOKEN = "fake-google-access-token"
ALL_PRODUCTS = tuple(google_mcp.PRODUCTS)
_BY_HOST = {product.host: product.key for product in google_mcp.PRODUCTS.values()}
# What Google's servers ask the person to confirm (send to others, remove, share).
CONFIRMING = frozenset({"send_message", "delete_event", "share_file", "trash_file", "delete_task"})
DECLINED = "Action canceled. The user declined the confirmation request."


class FakeGoogleWorkspace:
    def __init__(self) -> None:
        self.sse = False
        self.confirming = set(CONFIRMING)
        self.fail: dict[str, tuple[int, str]] = {}  # tool -> (HTTP status, body), once; status 200 = a JSON-RPC error
        self.error_results: dict[str, str] = {}  # tool -> the text of a finished call's error, once
        self.calls: list[tuple[str, str, dict[str, Any]]] = []  # (product, tool, arguments) of calls that ran
        self.answers: list[tuple[str, str]] = []  # (tool, approval choice)
        self.requests: list[httpx.Request] = []
        self.slots: list[str] = []  # The keychain slot of the account each call in ``calls`` used.
        self._tokens: dict[str, str] = {"google": TOKEN}
        self._ids = itertools.count(1)
        self.threads: dict[str, list[dict[str, Any]]] = {}  # thread id -> its messages, oldest first
        self.sent: list[dict[str, Any]] = []
        self.drafts: list[dict[str, Any]] = []
        self.calendars = [{"id": "primary", "summary": "Me", "timeZone": "Europe/London"}]
        self.events: dict[tuple[str, str], dict[str, Any]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.shared: list[dict[str, Any]] = []
        self.docs: dict[str, str] = {}
        self.cells: dict[tuple[str, str], list[list[Any]]] = {}
        self.tasks: dict[str, dict[str, Any]] = {}

    # --- Wiring -----------------------------------------------------------------------------------------------

    def install(self, monkeypatch: Any, *, granted: tuple[str, ...] = ALL_PRODUCTS,
                accounts: tuple[str, ...] = ()) -> "FakeGoogleWorkspace":
        """Signed in to Google for ``granted`` with a client saved, every request answered here. ``accounts``: the
        addresses of every connected account, the default first (none: one account that didn't say who it is)."""
        listed = [google_accounts.GoogleAccount(f"{100 + index}" if accounts else "", address, default=index == 0)
                  for index, address in enumerate(accounts or ("",))]
        self._tokens = {account.slot: TOKEN if account.default else f"{TOKEN}-{index}"
                        for index, account in enumerate(listed)}
        monkeypatch.setattr(google_mcp, "_client",
                            lambda host: httpx.Client(transport=httpx.MockTransport(self.handle), trust_env=False))
        monkeypatch.setattr(account_tokens, "google_credentials",
                            lambda slot="google": SimpleNamespace(token=self._tokens[slot]))
        monkeypatch.setattr(account_tokens, "google_granted",
                            lambda slot="google": set(granted) if slot in self._tokens else set())
        monkeypatch.setattr(account_tokens, "google_client", lambda *a, **k: {"client_id": "fake"})
        monkeypatch.setattr(google_accounts, "listed", lambda: list(listed))
        return self

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        product = _BY_HOST.get(request.url.host)
        if request.method != "POST" or product is None or request.url.path != "/mcp/v1":
            return httpx.Response(404)
        slot = next((slot for slot, token in self._tokens.items()
                     if request.headers.get("authorization") == f"Bearer {token}"), None)
        if slot is None:
            return httpx.Response(401, json={"error": {"code": 401, "message": "Request had invalid credentials."}})
        message = json.loads(request.content)
        meta = (message.get("params") or {}).get("_meta") or {}
        if (request.headers.get("mcp-protocol-version") != google_mcp.PROTOCOL
                or meta.get("io.modelcontextprotocol/protocolVersion") != google_mcp.PROTOCOL):
            return self._reply(message, error={"code": -32602, "message": "Unsupported protocol version"})
        name = (message.get("params") or {}).get("name") if message.get("method") == "tools/call" else None
        if request.headers.get("mcp-method") != message.get("method") or (
                name is not None and _header_value(request.headers.get("mcp-name", "")) != name):
            # Google's servers check MCP's request headers against the body (MCP 2026-07-28, HeaderMismatch).
            return httpx.Response(400, json={"jsonrpc": "2.0", "id": message.get("id"),
                                             "error": {"code": -32020, "message": "Header mismatch"}})
        if "elicitation" not in (meta.get("io.modelcontextprotocol/clientCapabilities") or {}):
            return self._reply(message, error={"code": -32021, "message": "MissingRequiredClientCapability"})
        if message.get("method") == "tools/list":
            return self._reply(message, result={"tools": [{"name": name, "inputSchema": {"type": "object"}}
                                                          for name in self._tools(product)]})
        params = message["params"]
        tool, arguments = params["name"], dict(params.get("arguments") or {})
        if tool in self.fail:
            status, body = self.fail.pop(tool)
            if status == 200:
                return self._reply(message, error={"code": -32000, "message": body})
            return httpx.Response(status, text=body)
        if tool in self.error_results:
            return self._reply(message, result={"resultType": "complete", "isError": True, "content": [
                {"type": "text", "text": self.error_results.pop(tool)}]})
        if tool in self.confirming:
            answered = (params.get("inputResponses") or {}).get("approval_choice")
            if answered is None:
                return self._reply(message, result={
                    "resultType": "input_required", "requestState": f"state-{tool}",
                    "inputRequests": {"approval_choice": {"method": "elicitation/create", "params": {
                        "mode": "form", "message": f"**Row-Bot** wants to use `{tool}`.",
                        "requestedSchema": {"type": "object", "properties": {"approval_choice": {
                            "type": "string", "title": f"Allow Row-Bot to {tool.replace('_', ' ')}?",
                            "enum": ["ALLOW_ONCE", "ALLOW_TOOL_ALWAYS", "DENY_ONCE"]}}}}}}})
            choice = str((answered.get("content") or {}).get("approval_choice") or "")
            self.answers.append((tool, choice))
            if params.get("requestState") != f"state-{tool}" or choice != "ALLOW_ONCE":
                return self._reply(message, result={"resultType": "complete", "isError": True,
                                                    "content": [{"type": "text", "text": DECLINED}]})
        handler = getattr(self, f"_{product}_{tool}", None)
        if handler is None:
            return self._reply(message, result={"isError": True, "content": [{"type": "text",
                                                                               "text": f"Unknown tool {tool}"}]})
        self.calls.append((product, tool, arguments))
        self.slots.append(slot)
        try:
            found = handler(arguments)
        except LookupError as missing:
            return self._reply(message, result={"isError": True, "content": [{"type": "text",
                                                                               "text": f"Not found: {missing}"}]})
        return self._reply(message, result={"resultType": "complete", "structuredContent": found,
                                            "content": [{"type": "text", "text": json.dumps(found)}]})

    def _reply(self, message: dict[str, Any], *, result: Any = None, error: Any = None) -> httpx.Response:
        answer = {"jsonrpc": "2.0", "id": message.get("id"), **({"error": error} if error else {"result": result})}
        if self.sse:
            other = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 1}}
            body = f"event: message\ndata: {json.dumps(other)}\n\nevent: message\ndata: {json.dumps(answer)}\n\n"
            return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=answer)

    def _tools(self, product: str) -> list[str]:
        prefix = f"_{product}_"
        return [name[len(prefix):] for name in dir(self) if name.startswith(prefix)]

    def _id(self, kind: str) -> str:
        return f"{kind}{next(self._ids)}"

    # --- Gmail ------------------------------------------------------------------------------------------------

    def add_message(self, thread_id: str, *, sender: str, subject: str, date: str, body: str = "",
                    to: tuple[str, ...] = ("me@example.test",), sent: bool = False) -> dict[str, Any]:
        message = {"id": self._id("m"), "threadId": thread_id, "sender": sender, "toRecipients": list(to),
                   "subject": subject, "date": date, "snippet": body[:100], "plaintextBody": body,
                   "labelIds": ["SENT"] if sent else ["INBOX"], "attachments": [],
                   "addressDisplayNames": _display_names(sender)}
        self.threads.setdefault(thread_id, []).append(message)
        return message

    def _gmail_search_threads(self, arguments: dict[str, Any]) -> dict[str, Any]:
        words = [word for word in str(arguments.get("query") or "").split() if ":" not in word]
        threads = [{"id": thread_id, "messageCount": len(messages), "messages": messages[-5:]}
                   for thread_id, messages in self.threads.items()
                   if all(any(word.lower() in json.dumps(item).lower() for item in messages) for word in words)]
        return {"threads": threads[: int(arguments.get("pageSize") or 20)]} if threads else {}

    def _gmail_get_thread(self, arguments: dict[str, Any]) -> dict[str, Any]:
        thread_id = str(arguments["threadId"])
        if thread_id not in self.threads:
            raise LookupError(thread_id)
        return {"id": thread_id, "messages": self.threads[thread_id]}

    def _gmail_get_message(self, arguments: dict[str, Any]) -> dict[str, Any]:
        for messages in self.threads.values():
            for message in messages:
                if message["id"] == arguments["messageId"]:
                    return message
        raise LookupError(arguments["messageId"])

    def _replied_thread(self, arguments: dict[str, Any]) -> str:
        """The conversation a draft or message joins: Google's replyThreadId, or its replyToMessageId's thread."""
        if arguments.get("replyThreadId"):
            return str(arguments["replyThreadId"])
        if arguments.get("replyToMessageId"):
            return str(self._gmail_get_message({"messageId": arguments["replyToMessageId"]})["threadId"])
        return self._id("t")

    def _gmail_create_draft(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self.drafts.append(arguments)
        return {"id": self._id("d"), "threadId": self._replied_thread(arguments)}

    def _gmail_send_message(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self.sent.append(arguments)
        return {"id": self._id("m"), "threadId": self._replied_thread(arguments)}

    # --- Calendar ---------------------------------------------------------------------------------------------

    def add_event(self, event: dict[str, Any], calendar_id: str = "primary") -> dict[str, Any]:
        event = {"status": "confirmed", **event}
        event.setdefault("id", self._id("ev"))
        self.events[(calendar_id, event["id"])] = event
        return event

    def _calendar_list_calendars(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"calendars": self.calendars}

    def _calendar_list_events(self, arguments: dict[str, Any]) -> dict[str, Any]:
        calendar_id = str(arguments.get("calendarId") or "primary")
        start, end = str(arguments.get("startTime") or ""), str(arguments.get("endTime") or "\uffff")
        text = str(arguments.get("fullText") or "").lower()
        found = [event for (calendar, _id), event in self.events.items() if calendar == calendar_id
                 and start[:19] <= _start(event)[:19] < end[:19] and text in json.dumps(event).lower()]
        found.sort(key=_start)
        zone = next((item.get("timeZone") for item in self.calendars if item["id"] == calendar_id), "UTC")
        return {"timeZone": zone, "events": found[: int(arguments.get("pageSize") or 250)]}

    def _calendar_get_event(self, arguments: dict[str, Any]) -> dict[str, Any]:
        key = (str(arguments.get("calendarId") or "primary"), str(arguments["eventId"]))
        if key not in self.events:
            raise LookupError(key[1])
        return self.events[key]

    def _calendar_create_event(self, arguments: dict[str, Any]) -> dict[str, Any]:
        when = "date" if arguments.get("allDay") else "dateTime"
        zone = {"timeZone": arguments["timeZone"]} if arguments.get("timeZone") else {}
        event = {"id": self._id("ev"), "summary": arguments["summary"], "htmlLink": "https://calendar.test/e",
                 "start": {when: arguments["startTime"], **zone}, "end": {when: arguments["endTime"], **zone},
                 "attendees": arguments.get("attendees") or [], "description": arguments.get("description") or "",
                 "location": arguments.get("location") or ""}
        return self.add_event(event, str(arguments.get("calendarId") or "primary"))

    def _calendar_update_event(self, arguments: dict[str, Any]) -> dict[str, Any]:
        event = self._calendar_get_event(arguments)
        for field in ("summary", "description", "location"):
            if arguments.get(field) is not None:
                event[field] = arguments[field]
        if arguments.get("startTime"):
            event["start"] = {"dateTime": arguments["startTime"], "timeZone": arguments.get("timeZone")}
            event["end"] = {"dateTime": arguments["endTime"], "timeZone": arguments.get("timeZone")}
        removed = set(arguments.get("removedAttendeeEmails") or [])
        event["attendees"] = [item for item in event.get("attendees") or [] if item.get("email") not in removed]
        event["attendees"] += arguments.get("addedAttendees") or []
        return event

    def _calendar_delete_event(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self._calendar_get_event(arguments)
        del self.events[(str(arguments.get("calendarId") or "primary"), str(arguments["eventId"]))]
        return {}

    # --- Drive, Docs, Sheets, Tasks ---------------------------------------------------------------------------

    def _google_drive_search_files(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"files": [{"id": key, "title": item["title"]} for key, item in self.files.items()]}

    def _google_drive_read_file_content(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if arguments["fileId"] not in self.files:
            raise LookupError(arguments["fileId"])
        item = self.files[arguments["fileId"]]
        return {"title": item["title"], "fileContent": item["text"]}

    def _google_drive_get_file_metadata(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if arguments["fileId"] not in self.files:
            raise LookupError(arguments["fileId"])
        return {"id": arguments["fileId"], "title": self.files[arguments["fileId"]]["title"]}

    def _google_drive_create_file(self, arguments: dict[str, Any]) -> dict[str, Any]:
        key = self._id("f")
        self.files[key] = {"title": arguments["title"], "text": arguments.get("textContent") or ""}
        return {"id": key, "title": arguments["title"]}

    def _google_drive_share_file(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self.shared.append(arguments)
        return {"id": self._id("p")}

    def _google_drive_trash_file(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self.files.pop(arguments["fileId"])
        return {}

    def _google_docs_read_doc(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"documentId": arguments["documentId"], "text": self.docs.get(arguments["documentId"], "")}

    def _google_docs_update_doc(self, arguments: dict[str, Any]) -> dict[str, Any]:
        text = self.docs.get(arguments["documentId"], "")
        for change in arguments.get("requests") or []:
            if "insertText" in change:
                text += change["insertText"]["text"]
            if "replaceAllText" in change:
                text = text.replace(change["replaceAllText"]["containsText"]["text"],
                                    change["replaceAllText"]["replaceText"])
        self.docs[arguments["documentId"]] = text
        return {"documentId": arguments["documentId"]}

    def _google_sheets_get_values(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"values": self.cells.get((arguments["spreadsheetId"], arguments["range"]), [])}

    def _google_sheets_update_values(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self.cells[(arguments["spreadsheetId"], arguments["range"])] = arguments["values"]
        return {"updatedRows": len(arguments["values"])}

    def _google_sheets_append_values(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self.cells.setdefault((arguments["spreadsheetId"], arguments["range"]), []).extend(arguments["values"])
        return {"updatedRows": len(arguments["values"])}

    def _google_tasks_list_task_lists(self, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"taskLists": [{"id": "default", "title": "My Tasks"}]}

    def _google_tasks_list_tasks(self, arguments: dict[str, Any]) -> dict[str, Any]:
        state = (arguments.get("filter") or {}).get("state", "UNCOMPLETED")
        return {"tasks": [{"id": key, **task} for key, task in self.tasks.items()
                          if state == "ALL" or task["completed"] == (state == "COMPLETED")]}

    def _google_tasks_create_task(self, arguments: dict[str, Any]) -> dict[str, Any]:
        key = self._id("task")
        self.tasks[key] = {"title": arguments["title"], "completed": False,
                           "deadlineDate": arguments.get("deadlineDate")}
        return {"id": key, **self.tasks[key]}

    def _google_tasks_complete_task(self, arguments: dict[str, Any]) -> dict[str, Any]:
        self.tasks[arguments["taskId"]]["completed"] = True
        return {"id": arguments["taskId"]}

    def _google_tasks_delete_task(self, arguments: dict[str, Any]) -> dict[str, Any]:
        del self.tasks[arguments["taskId"]]
        return {}


def _header_value(value: str) -> str:
    """An MCP header's value, decoded when it is Base64 in MCP's wrapper."""
    if value.startswith("=?base64?") and value.endswith("?="):
        return base64.b64decode(value[len("=?base64?"):-2]).decode("utf-8")
    return value


def _display_names(sender: str) -> list[dict[str, str]]:
    """Google's addressDisplayNames for "Name <address>"."""
    name, _, rest = sender.partition("<")
    return [{"emailAddress": rest.rstrip(">").strip(), "displayName": name.strip()}] if rest and name.strip() else []


def _start(event: dict[str, Any]) -> str:
    start = event.get("start") or {}
    return str(start.get("dateTime") or start.get("date") or "")
