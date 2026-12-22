"""Google Workspace tools over Google's own MCP servers (G2): the shared call path, and Drive, Docs, Sheets and Tasks.

Gmail and Calendar keep their own modules (their tools, cards and watchers predate G2) and call through
``google_call`` too. Every product shares the one Google sign-in; a product's tools are offered only when that
sign-in allowed it.

Approvals: Row-Bot's own gate stays first (a change asks by the approval level before anything is sent). When Google
also wants the person to confirm a call, it is answered with the person's own yes to this exact call, given on
Row-Bot's card just now; otherwise the person is asked on a card of its own, at every level, Hands-off too. Google is
never told "always".
"""
from __future__ import annotations

import json
import logging
from typing import Any, Callable

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field, create_model

from row_bot import account_tokens, google_accounts, google_content, google_mcp
from row_bot.tools import registry
from row_bot.tools.base import BaseTool, NullMeansUnset

logger = logging.getLogger(__name__)

_RESULT_CHARS = 30_000  # The most of one result the model reads at once; the rest stays readable by handle.


def own_card(tool_name: str, kwargs: dict[str, Any]) -> tuple[str, str, bool] | None:
    """Row-Bot's card for a Google change, from the tool's own arguments: (question, what it does, whether it reaches
    other people). The same card asks under Ask and when Google wants the person to confirm. None for a read."""
    from row_bot.tools import calendar_tool, gmail_tool

    if tool_name in calendar_tool.CHANGE_OPERATIONS:
        return calendar_tool.approval_card(tool_name, kwargs)
    if tool_name == "send_gmail_message":
        return gmail_tool.approval_card(kwargs)
    return approval_card(tool_name, kwargs)


def _confirm(tool_name: str, arguments: dict[str, Any], gated: bool,
             card: dict[str, Any] | None) -> Callable[[google_mcp.Confirmation], bool]:
    def ask(question: google_mcp.Confirmation) -> bool:
        from row_bot.approval_messages import approval_fields, plain_tool_call
        from row_bot.tools.approval_gate import call_binding, decided_by, person_approval

        if gated and decided_by() == "person":
            return True  # The person approved exactly this call on Row-Bot's card a moment ago.
        # Row-Bot's own card for the step: who it reaches and what it says. Google's message is Markdown written for
        # its own client and names only its tool, so it is never shown.
        own = None
        if card is not None:
            try:
                own = own_card(tool_name, card)
            except Exception:  # noqa: BLE001 -- the card still asks, in fewer words
                logger.warning("%s's card couldn't be written; it asks with what is sent", tool_name, exc_info=True)
        if own is not None:
            asked, description, _tells = own
        else:
            asked = f"{plain_tool_call(tool_name, {})}?"
            sent = {key: value for key, value in arguments.items() if not key.lower().endswith("id")}
            description = approval_fields(sent) or asked
        from row_bot.agent import _DESTRUCTIVE_LABELS  # The step's name as its card under Ask gives it.

        payload = {"tool": tool_name, "label": _DESTRUCTIVE_LABELS.get(tool_name, tool_name), "question": asked,
                   "description": description, "args": card if card is not None else arguments}
        allowed, _line = person_approval(payload, binding=call_binding(tool_name, arguments),
                                         reason=f"{google_mcp.PRODUCTS[question.product].name} asks you to confirm "
                                                "this yourself.")
        return allowed
    return ask


def google_call(product: str, google_tool: str, arguments: dict[str, Any], *, tool_name: str,
                gated: bool, card: dict[str, Any] | None = None, slot: str = "google") -> Any:
    """One call to Google's server for ``product`` on behalf of Row-Bot's ``tool_name``, with the sign-in in ``slot``
    (the default account's unless it names another); ``card`` is the tool's own arguments, which word the card if
    Google wants the person to confirm. Raises GoogleError."""
    given = {key: value for key, value in arguments.items() if value is not None}
    if card is not None and (named := account_line(slot)):
        card = {**card, "account": named}  # Google's own confirmation names the account this call acts as.
    result = google_mcp.call(product, google_tool, given, confirm=_confirm(tool_name, given, gated, card), slot=slot)
    google_content.note_google_result(slot)  # Google's data is in this chat from now on (A1), and whose (EC-G4)
    return result


# ── Several Google accounts (EC-G4) ───────────────────────────────────────────


def with_account(schema: type[BaseModel], *, read: bool) -> type[BaseModel]:
    """A tool's arguments, with ``account`` added only while several Google accounts are connected: with one, the
    model sees exactly what it always did."""
    accounts = google_accounts.listed()
    if len(accounts) < 2:
        return schema
    words = (f"Which Google account, by its address: {google_accounts.names(accounts)}. Leave it empty for the "
             f"default, {accounts[0].label}" + (", or say all for every account." if read else "."))
    return create_model(schema.__name__, __base__=schema, account=(str, Field(default="", description=words)))


def for_accounts(account: Any, *, read: bool, run: Callable[[google_accounts.GoogleAccount], str]) -> str:
    """Run a tool's call for the account it names (the default when it names none), or for every account when a
    read says all, each result headed by the account's address."""
    try:
        accounts = google_accounts.resolve(str(account or ""), read=read)
    except google_accounts.GoogleAccountChoice as error:
        return json.dumps({"ok": False, "error": "account", "detail": str(error)}, ensure_ascii=False)
    if len(accounts) == 1:
        return run(accounts[0])
    return "\n\n".join(f"== {item.label} ==\n{run(item)}" for item in accounts)


def account_line(slot: str) -> str:
    """"From work@company.com" for a card while several accounts are connected; "" with one."""
    accounts = google_accounts.listed()
    if len(accounts) < 2:
        return ""
    found = next((item for item in accounts if item.slot == slot), None)
    return found.label if found is not None else ""


def result_text(value: Any, *, tool_name: str) -> str:
    """A result as compact JSON (or its text), bounded for the model."""
    from row_bot.tool_outputs import bounded, compact_json

    text = compact_json(value) if isinstance(value, (dict, list)) else str(value)
    if text.strip() in {"", "{}", "[]"}:
        return "Done: Google returned nothing (for a search or list: nothing found)."
    return bounded(text, tool_name=tool_name, max_chars=_RESULT_CHARS)


def failure_text(error: google_mcp.GoogleError) -> str:
    # A step the person said no to didn't run: its step reads cancelled, as Row-Bot's own denials do, not failed.
    denied = {"cancelled": True} if error.code == "denied" else {}
    return json.dumps({"ok": False, **denied, "error": error.code, "detail": error.words}, ensure_ascii=False)


# A tool of a product: (Google's tool, its arguments, the arguments sent from the model's, its description). Its
# kind is ``google_mcp.OPERATIONS``'.
Operation = tuple[str, type[BaseModel], Callable[[dict[str, Any]], dict[str, Any]], str]


class GoogleProductTool(BaseTool):
    """One Google product's tools, offered while Google's sign-in allows the product."""

    product = ""
    icon = ""
    operations: dict[str, Operation] = {}
    untrusted: frozenset[str] = frozenset()

    @property
    def name(self) -> str:
        return self.product

    @property
    def display_name(self) -> str:
        return f"{self.icon} {google_mcp.PRODUCTS[self.product].name}"

    @property
    def enabled_by_default(self) -> bool:
        return False  # On once the person signs in to Google and allows it.

    @property
    def required_api_keys(self) -> dict[str, str]:
        return {}

    @property
    def config_schema(self) -> dict[str, dict]:
        return {"selected_operations": {"label": "Allowed operations", "type": "multicheck",
                                        "default": self.default_operations, "options": list(self.operations)}}

    @property
    def default_operations(self) -> list[str]:
        return [name for name, kind in google_mcp.OPERATIONS[self.product].items() if kind != "high"]

    @property
    def destructive_tool_names(self) -> set[str]:
        return {name for name, kind in google_mcp.OPERATIONS[self.product].items() if kind != "read"}

    @property
    def untrusted_tool_names(self) -> set[str]:
        return set(self.untrusted)

    def has_credentials_file(self) -> bool:
        return account_tokens.google_client() is not None

    def is_authenticated(self) -> bool:
        return any(self.product in account_tokens.google_granted(item.slot) for item in google_accounts.listed())

    def check_token_health(self) -> tuple[str, str]:
        return account_tokens.check_google()

    def _selected(self) -> list[str]:
        return [name for name in self.get_config("selected_operations", self.default_operations)
                if name in self.operations]

    def _tool(self, name: str) -> StructuredTool:
        google_tool, schema, build, description = self.operations[name]
        kind = google_mcp.OPERATIONS[self.product][name]

        def run(**kwargs: Any) -> str:
            account = kwargs.pop("account", "")

            def one(item: google_accounts.GoogleAccount) -> str:
                try:
                    return result_text(google_call(self.product, google_tool, build(kwargs), tool_name=name,
                                                   gated=kind != "read", card=kwargs, slot=item.slot), tool_name=name)
                except google_mcp.GoogleError as error:
                    return failure_text(error)

            return for_accounts(account, read=kind == "read", run=one)

        return StructuredTool.from_function(func=run, name=name, description=description,
                                            args_schema=with_account(schema, read=kind == "read"))

    def as_langchain_tools(self) -> list:
        if not self.has_credentials_file() or not self.is_authenticated():
            return []
        return [self._tool(name) for name in self._selected()]

    def execute(self, query: str) -> str:
        return f"Use the individual {google_mcp.PRODUCTS[self.product].name} operations instead."


def _same(kwargs: dict[str, Any]) -> dict[str, Any]:
    return dict(kwargs)


# ── Google Drive ──────────────────────────────────────────────────────────────


class _DriveSearch(NullMeansUnset):
    query: str = Field(description="Drive query, e.g. title contains 'budget' or fullText contains 'invoice'.")
    page_size: int = Field(default=10, ge=1, le=50)


class _DriveFile(BaseModel):
    file_id: str


class _DriveCreate(NullMeansUnset):
    title: str
    text: str = Field(description="The file's text.")
    mime_type: str = Field(default="text/plain", description="text/plain, text/markdown, text/csv…")
    folder_id: str = ""


class _DriveShare(NullMeansUnset):
    file_id: str
    email: str = Field(description="Who to share it with.")
    role: str = Field(default="reader", description="reader, commenter or writer.")


class GoogleDriveTool(GoogleProductTool):
    product, icon = "google_drive", "🗂️"
    untrusted = frozenset({"drive_search_files", "drive_read_file"})
    operations = {
        "drive_search_files": ("search_files", _DriveSearch,
                               lambda a: {"query": a["query"], "pageSize": a.get("page_size", 10)},
                               "Search the person's Google Drive files."),
        "drive_read_file": ("read_file_content", _DriveFile, lambda a: {"fileId": a["file_id"]},
                            "Read a Google Drive file's text."),
        "drive_create_file": ("create_file", _DriveCreate,
                              lambda a: {"title": a["title"], "textContent": a["text"],
                                         "contentMimeType": a.get("mime_type") or "text/plain",
                                         "parentId": a.get("folder_id") or None},
                              "Create a text file in Google Drive."),
        "drive_share_file": ("share_file", _DriveShare,
                             lambda a: {"fileId": a["file_id"], "emailAddress": a["email"],
                                        "role": a.get("role") or "reader"},
                             "Share a Google Drive file with someone."),
        "drive_trash_file": ("trash_file", _DriveFile, lambda a: {"fileId": a["file_id"]},
                             "Move a Google Drive file to the bin."),
    }

    @property
    def description(self) -> str:
        return "Search, read, create and share files in Google Drive."


# ── Google Docs ───────────────────────────────────────────────────────────────


class _DocsRead(BaseModel):
    document_id: str


class _DocsInsert(BaseModel):
    document_id: str
    text: str = Field(description="Text added at the end of the document.")


class _DocsReplace(BaseModel):
    document_id: str
    find: str
    replace_with: str


class GoogleDocsTool(GoogleProductTool):
    product, icon = "google_docs", "📄"
    untrusted = frozenset({"docs_read"})
    operations = {
        "docs_read": ("read_doc", _DocsRead, lambda a: {"documentId": a["document_id"]},
                      "Read a Google Docs document."),
        "docs_append_text": ("update_doc", _DocsInsert,
                             lambda a: {"documentId": a["document_id"], "requests": [
                                 {"insertText": {"endOfSegmentLocation": {}, "text": a["text"]}}]},
                             "Add text at the end of a Google Docs document."),
        "docs_replace_text": ("update_doc", _DocsReplace,
                              lambda a: {"documentId": a["document_id"], "requests": [{"replaceAllText": {
                                  "containsText": {"text": a["find"], "matchCase": True},
                                  "replaceText": a["replace_with"]}}]},
                              "Replace every match of some text in a Google Docs document."),
    }

    @property
    def description(self) -> str:
        return "Read and edit Google Docs documents."


# ── Google Sheets ─────────────────────────────────────────────────────────────


class _SheetsRange(BaseModel):
    spreadsheet_id: str
    range: str = Field(description="A1 range, e.g. Sheet1!A1:D20.")


class _SheetsValues(_SheetsRange):
    values: list[list[Any]] = Field(description="Rows of cell values.")


def _values(arguments: dict[str, Any]) -> dict[str, Any]:
    return {"spreadsheetId": arguments["spreadsheet_id"], "range": arguments["range"],
            **({"values": arguments["values"]} if "values" in arguments else {})}


class GoogleSheetsTool(GoogleProductTool):
    product, icon = "google_sheets", "📊"
    untrusted = frozenset({"sheets_get_values"})
    operations = {
        "sheets_get_values": ("get_values", _SheetsRange, _values, "Read a range of a Google Sheets spreadsheet."),
        "sheets_update_values": ("update_values", _SheetsValues, _values,
                                 "Set the values of a range in a Google Sheets spreadsheet."),
        "sheets_append_rows": ("append_values", _SheetsValues, _values,
                               "Add rows after the table in a Google Sheets range."),
    }

    @property
    def description(self) -> str:
        return "Read and change Google Sheets spreadsheets."


# ── Google Tasks ──────────────────────────────────────────────────────────────


class _TasksList(NullMeansUnset):
    task_list_id: str = ""
    state: str = Field(default="UNCOMPLETED", description="UNCOMPLETED, COMPLETED or ALL.")


class _TasksNone(BaseModel):
    pass


class _TasksCreate(NullMeansUnset):
    title: str
    notes: str = ""
    due_date: str = Field(default="", description="YYYY-MM-DD.")
    task_list_id: str = ""


class _TaskId(BaseModel):
    task_id: str


class GoogleTasksTool(GoogleProductTool):
    product, icon = "google_tasks", "✅"
    untrusted = frozenset({"tasks_list", "tasks_list_lists"})
    operations = {
        "tasks_list": ("list_tasks", _TasksList,
                       lambda a: {"filter": {"state": a.get("state") or "UNCOMPLETED",
                                             **({"taskListId": a["task_list_id"]} if a.get("task_list_id") else {})}},
                       "List the person's Google Tasks."),
        "tasks_list_lists": ("list_task_lists", _TasksNone, lambda a: {}, "List the person's Google Tasks lists."),
        "tasks_create": ("create_task", _TasksCreate,
                         lambda a: {"title": a["title"], "description": a.get("notes") or None,
                                    "deadlineDate": a.get("due_date") or None,
                                    "taskListId": a.get("task_list_id") or None},
                         "Add a to-do to the person's Google Tasks: what \"add a task\" means. A reminder or "
                         "workflow that runs by itself is task_create."),
        "tasks_complete": ("complete_task", _TaskId, lambda a: {"taskId": a["task_id"]},
                           "Mark a to-do in Google Tasks done (\"mark the task done\")."),
        "tasks_delete": ("delete_task", _TaskId, lambda a: {"taskId": a["task_id"]}, "Delete a Google Tasks task."),
    }

    @property
    def description(self) -> str:
        return "See, add and finish tasks in Google Tasks."


# ── Cards ─────────────────────────────────────────────────────────────────────

_CAN = {"reader": "View", "commenter": "Comment", "writer": "Edit"}


def card_slot(kwargs: dict[str, Any]) -> str:
    """The sign-in a change's card reads titles with: the account the call names, else the default's."""
    try:
        return google_accounts.resolve(str(kwargs.get("account") or ""), read=False)[0].slot
    except google_accounts.GoogleAccountChoice:
        return google_accounts.DEFAULT_SLOT


def with_account_field(fields: dict[str, Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    """A card's fields, led by the account it acts as while several are connected (``Account: work@x.com``)."""
    named = account_line(card_slot(kwargs))
    return {"Account": named, **fields} if named else fields


def _lookup(product: str, google_tool: str, arguments: dict[str, Any], slot: str = "google") -> dict[str, Any]:
    """A read for a card's words (a file's or a task's title); empty when the product isn't allowed or it fails."""
    if product not in account_tokens.google_granted(slot):
        return {}
    try:
        found = google_mcp.call(product, google_tool, arguments, slot=slot)
    except google_mcp.GoogleError:
        return {}
    google_content.note_google_result(slot)  # the card shows what Google said
    return found if isinstance(found, dict) else {}


def _file_title(file_id: str, slot: str = "google") -> str:
    """A Drive file's title (Docs and Sheets are Drive files too)."""
    return str(_lookup("google_drive", "get_file_metadata", {"fileId": file_id}, slot).get("title") or "")


def _task_title(task_id: str, slot: str = "google") -> str:
    tasks = _lookup("google_tasks", "list_tasks", {"filter": {"state": "ALL"}}, slot).get("tasks") or []
    return next((str(task.get("title") or "") for task in tasks if isinstance(task, dict) and task.get("id") == task_id),
                "")


def _named(title: str, otherwise: str) -> str:
    return f"“{title}”" if title else otherwise


def _rows(values: list[list[Any]], most: int = 3) -> str:
    shown = "\n".join(" | ".join(str(cell) for cell in row) for row in values[:most])
    return shown + ("\n…" if len(values) > most else "")


def approval_card(tool: str, kwargs: dict[str, Any]) -> tuple[str, str, bool] | None:
    """The card for a Drive, Docs, Sheets or Tasks change: what it changes (by title, read from Google) and, for a
    share, who it reaches; never a tool's name or an id where a title can be had. None for a read."""
    from row_bot.approval_messages import approval_fields, excerpt

    given = {key: value for key, value in kwargs.items() if value not in (None, "")}
    slot = card_slot(given)
    tells = False
    if tool == "drive_create_file":
        question = f"Add {_named(str(given.get('title') or ''), 'a file')} to Drive"
        fields = {"Text": excerpt(given.get("text"))}
    elif tool in {"drive_share_file", "drive_trash_file"}:
        title = _file_title(str(given.get("file_id") or ""), slot)
        fields = {"File": title or given.get("file_id")}
        if tool == "drive_share_file":
            role = str(given.get("role") or "reader")
            question = f"Share {_named(title, 'this file')} with {given.get('email')}"
            fields.update({"With": given.get("email"), "They can": _CAN.get(role, role)})
            tells = True
        else:
            question = f"Move {_named(title, 'this file')} to the bin"
    elif tool in {"docs_append_text", "docs_replace_text"}:
        title = _file_title(str(given.get("document_id") or ""), slot)
        fields = {"Document": title or given.get("document_id")}
        if tool == "docs_append_text":
            question = f"Add text to {_named(title, 'this document')}"
            fields["Text"] = excerpt(given.get("text"))
        else:
            question = f"Replace text in {_named(title, 'this document')}"
            fields.update({"Find": excerpt(given.get("find")), "Replace with": excerpt(given.get("replace_with"))})
    elif tool in {"sheets_update_values", "sheets_append_rows"}:
        title = _file_title(str(given.get("spreadsheet_id") or ""), slot)
        values = list(given.get("values") or [])
        if tool == "sheets_update_values":
            question = f"Change {given.get('range')} in {_named(title, 'this spreadsheet')}"
        else:
            question = f"Add {len(values)} {'row' if len(values) == 1 else 'rows'} to {_named(title, 'this spreadsheet')}"
        fields = {"Spreadsheet": title or given.get("spreadsheet_id"), "Range": given.get("range"),
                  "Values": _rows(values)}
    elif tool == "tasks_create":
        question = f"Add the task {_named(str(given.get('title') or ''), 'a task')}"
        fields = {"Due": given.get("due_date"), "Notes": excerpt(given.get("notes"))}
    elif tool in {"tasks_complete", "tasks_delete"}:
        title = _task_title(str(given.get("task_id") or ""), slot)
        verb = "Mark {} done" if tool == "tasks_complete" else "Delete {}"
        question = verb.format(_named(title, "this task"))
        fields = {"Task": title or given.get("task_id")}
    else:
        return None
    question = question[:239] + "?"
    fields = with_account_field(fields, given)
    return question, approval_fields({key: value for key, value in fields.items() if value}) or question, tells


for _tool in (GoogleDriveTool(), GoogleDocsTool(), GoogleSheetsTool(), GoogleTasksTool()):
    registry.register(_tool)
