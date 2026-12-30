"""Gmail tools: search, read, draft and send, through Google's own Gmail MCP server (G2).

The tools keep the names and arguments they had over Gmail's REST API; each call goes to
``gmailmcp.googleapis.com`` with the one Google sign-in (``google_mcp``). Sending asks first (Row-Bot's gate),
and a send Google wants confirmed is confirmed only with the person's own yes.
"""

from __future__ import annotations

import base64
import logging
import mimetypes
import os
from enum import Enum
from pathlib import Path
from typing import Any, List, Optional

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field, field_validator

from row_bot import account_tokens, google_content, google_mcp
from row_bot.data_paths import get_row_bot_data_dir
from row_bot.tools import registry
from row_bot.tools.base import BaseTool
from row_bot.tools.google_workspace_tool import (account_line, card_slot, failure_text, for_accounts, google_call,
                                                 with_account)

logger = logging.getLogger(__name__)

_DATA_DIR = get_row_bot_data_dir()

# Gmail operations — grouped by risk level
_READ_OPS = ["search_gmail", "get_gmail_message", "get_gmail_thread"]
_COMPOSE_OPS = ["create_gmail_draft"]
_SEND_OPS = ["send_gmail_message"]
ALL_OPERATIONS = _READ_OPS + _COMPOSE_OPS + _SEND_OPS
DEFAULT_OPERATIONS = _READ_OPS + _COMPOSE_OPS  # send disabled by default

_ATTACHMENT_BYTES = 25 * 1024 * 1024  # Gmail's own limit for one message's attachments.


# ── Path resolution (shared with Outlook) ─────────────────────────────────

def _resolve_file_path(file_path: str) -> str:
    """Resolve relative paths against workspace root, tracker exports, cwd."""
    p = Path(file_path)
    if p.is_absolute() and p.is_file():
        return str(p)
    try:
        from row_bot.tools import registry as _reg
        fs_tool = _reg.get_tool("filesystem")
        if fs_tool:
            ws_root = fs_tool.get_config("workspace_root", "")
            if ws_root:
                candidate = Path(ws_root) / p
                if candidate.is_file():
                    return str(candidate.resolve())
    except Exception:
        pass
    try:
        tracker_exports = _DATA_DIR / "tracker" / "exports"
        candidate = tracker_exports / p
        if candidate.is_file():
            return str(candidate.resolve())
    except Exception:
        pass
    candidate = Path.cwd() / p
    if candidate.is_file():
        return str(candidate.resolve())
    return file_path


def _attachments(paths: Optional[List[str]]) -> tuple[list[dict[str, str]], list[str]]:
    """Files to attach as Gmail's MCP server takes them (name, type, base64), and the ones that couldn't be."""
    found, missing, total = [], [], 0
    for given in paths or []:
        resolved = _resolve_file_path(given)
        if not os.path.isfile(resolved):
            missing.append(given)
            continue
        size = os.path.getsize(resolved)
        total += size
        if total > _ATTACHMENT_BYTES:
            raise ValueError("The attachments come to more than Gmail's 25 MB for one message.")
        with open(resolved, "rb") as file:
            content = base64.b64encode(file.read()).decode("ascii")
        found.append({"filename": os.path.basename(resolved), "content": content,
                      "mimeType": mimetypes.guess_type(resolved)[0] or "application/octet-stream"})
    return found, missing


class _EmailRecipientsInput(BaseModel):
    to: list[str] = Field(description="Recipient email address(es).")
    cc: list[str] | None = Field(
        default=None, description="CC recipients.",
    )
    bcc: list[str] | None = Field(
        default=None, description="BCC recipients.",
    )
    reply_to_message_id: str | None = Field(
        default=None, description="For a reply: the id of the message it answers, so it joins that conversation.",
    )

    @field_validator("to", "cc", "bcc", mode="before")
    @classmethod
    def _normalize_recipient_lists(cls, value):
        if isinstance(value, str):
            return [value]
        return value


class _SendMessageInput(_EmailRecipientsInput):
    message: str = Field(description="The email body text.")
    subject: str = Field(description="The email subject line.")
    attachments: Optional[List[str]] = Field(
        default=None,
        description=(
            "Optional list of file paths to attach. Accepts workspace-relative "
            "paths (e.g. 'report.pdf') or absolute paths."
        ),
    )


class _CreateDraftInput(_EmailRecipientsInput):
    message: str = Field(description="The draft email body text.")
    subject: str = Field(description="The email subject line.")
    attachments: Optional[List[str]] = Field(
        default=None,
        description=(
            "Optional list of file paths to attach. Accepts workspace-relative "
            "paths (e.g. 'report.pdf') or absolute paths."
        ),
    )


def _compose(tool_name: str, google_tool: str, done: str, kwargs: dict[str, Any], *, extra: dict | None = None,
             slot: str = "google") -> str:
    try:
        attached, missing = _attachments(kwargs.get("attachments"))
    except (OSError, ValueError) as exc:
        return f"Error: {exc}"
    arguments = {"to": kwargs.get("to"), "cc": kwargs.get("cc") or None, "bcc": kwargs.get("bcc") or None,
                 "subject": kwargs.get("subject", ""), "body": kwargs.get("message", ""),
                 "attachments": attached or None, "replyToMessageId": kwargs.get("reply_to_message_id") or None,
                 **(extra or {})}
    try:
        result = google_call("gmail", google_tool, arguments, tool_name=tool_name, gated=True, card=kwargs, slot=slot)
    except google_mcp.GoogleError as error:
        return failure_text(error)
    note = f" with {len(attached)} attachment(s)" if attached else ""
    skipped = f" Not found, so not attached: {', '.join(missing)}." if missing else ""
    found = result if isinstance(result, dict) else {}
    return f"{done}{note}. {'Draft' if google_tool == 'create_draft' else 'Message'} Id: {found.get('id', '')}{skipped}"


def _readable(kwargs: dict[str, Any]) -> dict[str, Any]:
    """The email with a link to a chat as that chat's name: nothing outside Row-Bot opens one. The approval card
    and the email both read this, so what is approved is what is sent."""
    from row_bot.chat_links import as_words

    return {**kwargs, "message": as_words(str(kwargs.get("message") or ""))}


def _send_gmail_message(**kwargs: Any) -> str:
    from row_bot import sandbox_outbox

    kwargs = _readable(kwargs)

    if sandbox_outbox.active():  # In a sandbox an email is written to its outbox, never sent (X5).
        recipients = ", ".join(kwargs.get("to") or [])
        return sandbox_outbox.sent_line(sandbox_outbox.write("Email outbox", recipients, kwargs.get("subject", ""),
                                                             kwargs.get("message", "")))
    account = kwargs.get("account", "")
    return for_accounts(account, read=False, run=lambda item: _compose(
        "send_gmail_message", "send_message", "Message sent", kwargs, slot=item.slot))


def _create_gmail_draft(**kwargs: Any) -> str:
    kwargs = _readable(kwargs)
    account = kwargs.get("account", "")
    return for_accounts(account, read=False, run=lambda item: _compose(
        "create_gmail_draft", "create_draft", "Draft created", kwargs, slot=item.slot))


def approval_card(kwargs: dict[str, Any]) -> tuple[str, str, bool]:
    """A Gmail send's card: who it goes to (with their names where Google has them), its subject, what it answers,
    its attachments and the opening of its message; the whole message stays in the card's details."""
    from row_bot.approval_messages import approval_fields, excerpt

    given = {key: value for key, value in _readable(kwargs).items() if value not in (None, "", [])}
    names: dict[str, str] = {}
    replied: dict[str, Any] = {}
    if given.get("reply_to_message_id"):
        try:
            found = google_mcp.call("gmail", "get_message", {"messageId": str(given["reply_to_message_id"])},
                                    slot=card_slot(given))
            replied = found if isinstance(found, dict) else {}
            google_content.note_google_result(card_slot(given))  # the card shows what Google said
        except google_mcp.GoogleError:
            replied = {}
        for item in replied.get("addressDisplayNames") or []:
            if isinstance(item, dict) and item.get("emailAddress") and item.get("displayName"):
                names[str(item["emailAddress"]).strip().lower()] = str(item["displayName"])

    def who(address: str) -> str:
        name = names.get(address.strip().lower())
        return f"{name} <{address.strip()}>" if name and "<" not in address else address.strip()

    def people(value: Any) -> str:
        return ", ".join(who(str(item)) for item in ([value] if isinstance(value, str) else list(value or [])))

    fields = {
        "From": account_line(card_slot(given)),  # While several Google accounts are connected.
        "To": people(given.get("to")), "Cc": people(given.get("cc")), "Bcc": people(given.get("bcc")),
        "Subject": given.get("subject") or "(no subject)",
        "In reply to": (f"“{replied['subject']}” from {who(str(replied.get('sender') or ''))}"
                        if replied.get("subject") else None),
        "Attachments": ", ".join(os.path.basename(str(path)) for path in given.get("attachments") or []),
        "Message": excerpt(given.get("message")),
    }
    return "Send this email?", approval_fields({key: value for key, value in fields.items() if value}), False


def send_reply(to: list[str], subject: str, message: str, thread_id: str = "", slot: str = "google") -> str:
    """Send a message the person approved on their own card (Proactive's drafts), from the account its thread is
    in: Google's own confirmation for it, if it asks one, is that same yes. Raises GoogleError."""
    arguments = {"to": to, "subject": subject, "body": message, **({"replyThreadId": thread_id} if thread_id else {})}
    sent = google_mcp.call("gmail", "send_message", arguments, confirm=lambda _question: True, slot=slot)
    return f"Sent. Message Id: {(sent if isinstance(sent, dict) else {}).get('id', '')}"


class GmailTool(BaseTool):

    @property
    def name(self) -> str:
        return "gmail"

    @property
    def display_name(self) -> str:
        return "📧 Gmail"

    @property
    def description(self) -> str:
        return (
            "Search, read, draft, and send emails via Gmail. "
            "Use this when the user asks about emails, wants to search "
            "their inbox, read messages, draft, or send emails."
        )

    @property
    def destructive_tool_names(self) -> set[str]:
        return {"send_gmail_message"}

    @property
    def untrusted_tool_names(self) -> set[str]:
        return set(_READ_OPS)

    @property
    def enabled_by_default(self) -> bool:
        return False  # Must set up OAuth credentials first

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

    # ── Auth helpers ─────────────────────────────────────────────────────────
    def has_credentials_file(self) -> bool:
        """Whether Google's Desktop client is saved (or the person keeps their own client file)."""
        return account_tokens.google_client() is not None

    def is_authenticated(self) -> bool:
        from row_bot import google_accounts

        return any("gmail" in account_tokens.google_granted(item.slot) for item in google_accounts.listed())

    def check_token_health(self) -> tuple[str, str]:
        """Probe the Google sign-in, refreshing it if needed: (status, detail), status one of ``valid``,
        ``refreshed``, ``expired``, ``missing`` or ``error``."""
        return account_tokens.check_google()

    # ── Build toolkit tools ──────────────────────────────────────────────────
    def _get_selected_operations(self) -> list[str]:
        ops = self.get_config("selected_operations", DEFAULT_OPERATIONS)
        return [op for op in ops if op in ALL_OPERATIONS]

    def as_langchain_tools(self) -> list:
        """Return the selected Gmail tools, served by Google's Gmail MCP server."""
        if not self.has_credentials_file() or not self.is_authenticated():
            return []
        selected = self._get_selected_operations()
        tools = [_gmail_read_tool(name) for name in _READ_OPS if name in selected]
        if "create_gmail_draft" in selected:
            tools.append(StructuredTool.from_function(
                func=_create_gmail_draft,
                name="create_gmail_draft",
                description=(
                    "Create a Gmail draft email, optionally with files attached "
                    "(workspace-relative or absolute paths in attachments). "
                    "For a reply, pass reply_to_message_id so it joins "
                    "that conversation."
                ),
                args_schema=with_account(_CreateDraftInput, read=False),
            ))
        if "send_gmail_message" in selected:
            tools.append(StructuredTool.from_function(
                func=_send_gmail_message,
                name="send_gmail_message",
                description=(
                    "Send an email via Gmail, optionally with files attached "
                    "(workspace-relative or absolute paths in attachments). "
                    "For a reply, pass reply_to_message_id so it joins "
                    "that conversation."
                ),
                args_schema=with_account(_SendMessageInput, read=False),
            ))
        return tools

    def execute(self, query: str) -> str:
        return "Use the individual Gmail operations instead."


# ── Read tools ───────────────────────────────────────────────────────────

# One message reads in full up to a cap, beyond which the rest stays readable by handle.
_MESSAGE_BODY_CHARS = 30_000


class _SearchResource(str, Enum):
    THREADS = "threads"
    MESSAGES = "messages"


class _SearchInput(BaseModel):
    # From https://support.google.com/mail/answer/7190?hl=en
    query: str = Field(
        ...,
        description="The Gmail query. Example filters include from:sender,"
        " to:recipient, subject:subject, -filtered_term,"
        " in:folder, is:important|read|starred, after:year/mo/date, "
        "before:year/mo/date, label:label_name"
        ' "exact phrase".'
        " Search newer/older than using d (day), m (month), and y (year): "
        "newer_than:2d, older_than:1y."
        " Attachments with extension example: filename:pdf. Multiple term"
        " matching example: from:amy OR from:david.",
    )
    resource: _SearchResource = Field(
        default=_SearchResource.MESSAGES,
        description="Whether to search for threads or messages.",
    )
    max_results: int = Field(default=10, description="The maximum number of results to return.")


class _GetMessageInput(BaseModel):
    message_id: str = Field(
        ...,
        description="The unique ID of the email message, retrieved from a search.",
    )


class _GetThreadInput(BaseModel):
    thread_id: str = Field(..., description="The thread ID.")


def _summary(message: dict[str, Any], thread_id: str = "") -> dict[str, Any]:
    return {"id": message.get("id", ""), "threadId": message.get("threadId") or thread_id,
            "date": message.get("date", ""), "sender": message.get("sender", ""),
            "subject": message.get("subject", ""), "snippet": message.get("snippet", "")}


def _search_gmail(query: str, resource: _SearchResource = _SearchResource.MESSAGES, max_results: int = 10,
                  slot: str = "google") -> Any:
    found = google_call("gmail", "search_threads", {"query": query, "pageSize": max(1, min(int(max_results), 50))},
                        tool_name="search_gmail", gated=False, slot=slot)
    threads = [thread for thread in (found or {}).get("threads") or [] if isinstance(thread, dict)]
    if _SearchResource(resource) is _SearchResource.THREADS:
        return [{"id": thread.get("id", ""), "messages": [_summary(message, thread.get("id", ""))
                                                          for message in thread.get("messages") or []]}
                for thread in threads]
    messages = [_summary(message, thread.get("id", "")) for thread in threads for message in thread.get("messages") or []]
    return messages[:max(1, int(max_results))]


def _get_gmail_message(message_id: str, slot: str = "google") -> Any:
    from row_bot.tool_outputs import bounded

    message = google_call("gmail", "get_message", {"messageId": message_id}, tool_name="get_gmail_message",
                          gated=False, slot=slot)
    if not isinstance(message, dict) or not message:
        return message
    body = str(message.get("plaintextBody") or "")
    return {**_summary(message), "to": message.get("toRecipients") or [],
            "body": bounded(body, tool_name="get_gmail_message", max_chars=_MESSAGE_BODY_CHARS),
            "attachments": [item.get("filename") for item in message.get("attachments") or []
                            if isinstance(item, dict) and item.get("filename")]}


def _get_gmail_thread(thread_id: str, slot: str = "google") -> Any:
    thread = google_call("gmail", "get_thread", {"threadId": thread_id}, tool_name="get_gmail_thread", gated=False,
                         slot=slot)
    if not isinstance(thread, dict) or not thread:
        return thread
    return {"id": thread.get("id", thread_id),
            "messages": [_summary(message, thread_id) for message in thread.get("messages") or []
                         if isinstance(message, dict)]}


_READ_TOOLS = {
    "search_gmail": (_search_gmail, _SearchInput, (
        "Use this tool to search for email messages or threads."
        " The input must be a valid Gmail query."
        " The output is a JSON list of the requested resource."
    )),
    "get_gmail_message": (_get_gmail_message, _GetMessageInput, (
        "Use this tool to fetch an email by message ID."
        " Returns the thread ID, snippet, body, subject, and sender."
    )),
    "get_gmail_thread": (_get_gmail_thread, _GetThreadInput, (
        "Use this tool to search for email messages."
        " The input must be a valid Gmail query."
        " The output is a JSON list of messages."
    )),
}

_EMPTY_MESSAGES: dict[str, str] = {
    "search_gmail": (
        "No emails were found matching that query. "
        "The inbox search returned zero results."
    ),
    "get_gmail_message": "No message content was returned.",
    "get_gmail_thread": "No thread content was returned.",
}


def _gmail_read_tool(name: str) -> StructuredTool:
    """A Gmail read: a compact result, or a plain "nothing found" so the model never makes emails up."""
    from row_bot.tool_outputs import compact_json

    read, schema, description = _READ_TOOLS[name]

    def _read(**kwargs):
        account = kwargs.pop("account", "")

        def one(item) -> str:
            try:
                result = read(**kwargs, slot=item.slot)
            except google_mcp.GoogleError as error:
                return failure_text(error)
            if not result:
                return _EMPTY_MESSAGES[name]
            return compact_json(result) if isinstance(result, (dict, list)) else str(result)

        return for_accounts(account, read=True, run=one)

    return StructuredTool.from_function(func=_read, name=name, description=description,
                                        args_schema=with_account(schema, read=True))


registry.register(GmailTool())
