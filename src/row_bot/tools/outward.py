"""Which tools reach somebody or something outside this computer.

The check of a finished job (``final_check``) doesn't run one of these a second time: a mail goes out once, a card is
charged once, an issue is filed once. Putting local files right is what the check is for, so those tools stay free.

- **Row-Bot's own tools** by name (``OUTSIDE``). A new one that does this belongs there; a test asks about every own
  tool that needs approval.
- **Connected apps and plugins** by what Row-Bot knows about the tool (``mcp_client.safety``: its server's hints, its
  name, its description), never by its name alone: whatever isn't known to only read counts. The reviewed app for files
  on this computer is the exception, as Row-Bot knows that it works on local files only.
- **Any other name** (a chat app's own extra tool) by its words.

What a page in the browser, an app on the screen or a command does isn't known here: the check's note covers those.
Reads what is already known and connects to nothing.
"""
from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

OUTSIDE = frozenset({
    # Mail
    "send_gmail_message", "outlook_send_mail", "outlook_reply_mail", "outlook_forward_mail", "outlook_delete_mail",
    # Calendars: a change reaches the event's guests
    "create_calendar_event", "create_calendar_events", "update_calendar_event", "delete_calendar_event",
    "outlook_create_event", "outlook_update_event", "outlook_cancel_event", "outlook_respond_event",
    # Google Drive, Docs, Sheets and Tasks: what would be there twice, reaches others or is gone. Writing the right
    # text or number over a wrong one stays free.
    "drive_create_file", "drive_share_file", "drive_trash_file", "docs_append_text", "sheets_append_rows", "tasks_create",
    "tasks_delete",
    # X, GitHub, a published design, the Row-Bot team
    "x_post", "x_engage", "developer_push_current_branch", "developer_create_pull_request", "designer_publish_link",
    "row_bot_send_feedback",
    # Another chat or a workflow, which may itself send
    "conversation_start", "conversation_send", "task_run_now",
})
# Row-Bot's own whose words below sound like it, but which stay with the person or on this computer, or are the browser's.
_STAYS = frozenset({"send_file", "developer_fast_forward_merge", "browser_upload"})
# The reviewed apps that only work on files on this computer (``integrations/apps.json``).
_LOCAL_FILE_APPS = frozenset({"filesystem"})
_REACHES_OUT = re.compile(
    r"(?:^|_)(?:send|post|reply|forward|tweet|comment|publish|share|invite|submit|call|dial|sms|email|pay|payment|payout|"
    r"buy|purchase|checkout|order|book|booking|reserve|charge|refund|transfer|withdraw|merge|push|deploy|upload|issue|"
    r"ticket|event|pull_request)s?(?:_|$)")


def words_of(name: str) -> str:
    """A tool's name with its words apart: ``sendEmail`` and ``send-email`` are ``send_email``."""
    from row_bot.mcp_client.safety import sanitize_name_component

    apart = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", str(name or ""))
    return sanitize_name_component(apart)


# Known to only look, or to act in a browser's page (which the note covers).
_FREE = frozenset({"read_only", "interaction"})


def _only_reads(name: str, description: str = "", hints: dict | None = None) -> bool:
    from row_bot.mcp_client.safety import classify_tool_effect

    return classify_tool_effect(words_of(name), description, {"annotations": hints or {}}) in _FREE


def _app_tool(name: str) -> bool | None:
    """The answer for a connected app's tool; None when no connected app has it."""
    from row_bot.integrations import permissions
    from row_bot.mcp_client import runtime

    found = runtime.tools_named(name)
    if not found:
        return True if name.startswith("mcp_") else None  # An app that is gone: nothing is known about it.
    for info, server in found:
        if info is None:
            continue  # The list and read helpers Row-Bot adds for an app's resources and prompts.
        reads = info.effect in _FREE or _only_reads(info.name, info.description, info.annotations)
        if not reads and permissions.app_id(server) not in _LOCAL_FILE_APPS:
            return True
    return False


def _plugin_tool(name: str) -> bool | None:
    """The answer for a plugin's or a custom tool; None when no plugin has it."""
    from row_bot.plugins import registry

    if not registry.get_plugin_tool_names():
        return None
    record = next((item for item in registry.get_enabled_plugin_tool_records() if item.get("runtime_name") == name), None)
    if record is None:
        return None
    return bool(record.get("destructive")) or not _only_reads(name, str(record.get("description") or ""))


def reaches_out(name: str) -> bool:
    """Whether running this tool a second time could reach somebody or something outside a second time. When Row-Bot
    can't tell for an app's or a plugin's tool, it says yes."""
    if name in OUTSIDE:
        return True
    if name in _STAYS:
        return False
    try:
        for known in (_app_tool, _plugin_tool):
            answer = known(name)
            if answer is not None:
                return answer
    except Exception:
        logger.warning("Whether %s reaches outside could not be read", name, exc_info=True)
        return True
    return bool(_REACHES_OUT.search(words_of(name))) and not _only_reads(name)
