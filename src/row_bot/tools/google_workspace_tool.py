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
from pydantic import BaseModel, Field

from row_bot import account_tokens, google_mcp
from row_bot.tools import registry
from row_bot.tools.base import BaseTool, NullMeansUnset

logger = logging.getLogger(__name__)

_RESULT_CHARS = 30_000  # The most of one result the model reads at once; the rest stays readable by handle.


# The steps Google asks the person to confirm, as Row-Bot's card asks them. Any other gets Row-Bot's words for its tool.
_QUESTIONS = {
    "send_gmail_message": "Send this email?",
    "delete_calendar_event": "Delete this event?",
    "drive_share_file": "Share this Drive file?",
    "drive_trash_file": "Move this Drive file to the bin?",
    "tasks_delete": "Delete this task?",
}


def _confirm(tool_name: str, arguments: dict[str, Any], gated: bool) -> Callable[[google_mcp.Confirmation], bool]:
    def ask(question: google_mcp.Confirmation) -> bool:
        from row_bot.approval_messages import approval_fields, plain_tool_call
        from row_bot.tools.approval_gate import call_binding, decided_by, person_approval

        if gated and decided_by() == "person":
            return True  # The person approved exactly this call on Row-Bot's card a moment ago.
        # Row-Bot's own words and exactly what goes to Google; Google's message is Markdown written for its own client.
        asked = _QUESTIONS.get(tool_name) or f"{plain_tool_call(tool_name, {})}?"
        payload = {"tool": tool_name, "label": google_mcp.PRODUCTS[question.product].name, "question": asked,
                   "description": approval_fields(arguments) or asked, "args": arguments}
        allowed, _line = person_approval(payload, binding=call_binding(tool_name, arguments),
                                         reason=f"{google_mcp.PRODUCTS[question.product].name} asks you to confirm "
                                                "this yourself.")
        return allowed
    return ask


def google_call(product: str, google_tool: str, arguments: dict[str, Any], *, tool_name: str,
                gated: bool) -> Any:
    """One call to Google's server for ``product`` on behalf of Row-Bot's ``tool_name``. Raises GoogleError."""
    given = {key: value for key, value in arguments.items() if value is not None}
    return google_mcp.call(product, google_tool, given, confirm=_confirm(tool_name, given, gated))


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
        return self.product in account_tokens.google_granted()

    def check_token_health(self) -> tuple[str, str]:
        return account_tokens.check_google()

    def _selected(self) -> list[str]:
        return [name for name in self.get_config("selected_operations", self.default_operations)
                if name in self.operations]

    def _tool(self, name: str) -> StructuredTool:
        google_tool, schema, build, description = self.operations[name]
        kind = google_mcp.OPERATIONS[self.product][name]

        def run(**kwargs: Any) -> str:
            try:
                return result_text(google_call(self.product, google_tool, build(kwargs), tool_name=name,
                                               gated=kind != "read"), tool_name=name)
            except google_mcp.GoogleError as error:
                return failure_text(error)

        return StructuredTool.from_function(func=run, name=name, description=description, args_schema=schema)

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
                         "Add a task to Google Tasks."),
        "tasks_complete": ("complete_task", _TaskId, lambda a: {"taskId": a["task_id"]},
                           "Mark a Google Tasks task done."),
        "tasks_delete": ("delete_task", _TaskId, lambda a: {"taskId": a["task_id"]}, "Delete a Google Tasks task."),
    }

    @property
    def description(self) -> str:
        return "See, add and finish tasks in Google Tasks."


for _tool in (GoogleDriveTool(), GoogleDocsTool(), GoogleSheetsTool(), GoogleTasksTool()):
    registry.register(_tool)
