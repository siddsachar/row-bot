"""Google's data in Row-Bot (A1): what the Google Workspace AI Tools Addendum asks of a tool driven by an AI agent.

- **Known at capture.** A chat is marked the first time a Google tool returns in it
  (``threads.mark_google_content``), and Google's tools are known by name (:data:`GOOGLE_TOOLS`), the same since
  Gmail and Calendar arrived, so a chat from before the mark is known too (:func:`brings_google_content`).
- **No training or evaluation on it.** Learning records nothing of such a chat from then on, never reads one from
  the past, and drops what it holds from one (``learning.scope``'s ``GOOGLE_CHAT``).
- **Nothing kept after disconnect.** A memory the agent saves in such a chat has :data:`MEMORY_SOURCE`, unless the
  person asked for it in their own words; disconnecting Google deletes, by default, the memories (and their
  knowledge-graph and wiki facts) that still have no other source, and Google's results kept for paging.
- **Several accounts (EC-G4).** The chat also notes whose data it was, and its memories say so
  (``google:<subject>[,<subject>…]``), so removing one account deletes the memories that came from it. A memory
  from a chat that can't say (marked before, or a sign-in that never named its account) keeps the plain source and
  goes with the account that never said, or when the last account goes.
- **Proactive** keeps nothing from Google's mail and calendar after disconnect, and no moment from them longer
  than :data:`RETENTION_DAYS` days.
- **Google Technical Information** (IDs and metadata) is kept :data:`RETENTION_DAYS` days at most.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable

logger = logging.getLogger(__name__)

# Every tool whose result comes from Google: Gmail and Calendar (named so since 5.2; ``move_calendar_event`` until
# 5.6), Drive, Docs, Sheets and Tasks.
GOOGLE_TOOLS = frozenset({
    "search_gmail", "get_gmail_message", "get_gmail_thread", "create_gmail_draft", "send_gmail_message",
    "get_current_datetime", "search_events", "create_calendar_event", "create_calendar_events",
    "update_calendar_event", "move_calendar_event", "delete_calendar_event",
    "drive_search_files", "drive_read_file", "drive_create_file", "drive_share_file", "drive_trash_file",
    "docs_read", "docs_append_text", "docs_replace_text",
    "sheets_get_values", "sheets_update_values", "sheets_append_rows",
    "tasks_list", "tasks_list_lists", "tasks_create", "tasks_complete", "tasks_delete",
})
MEMORY_SOURCE = "google"
RETENTION_DAYS = 30
# Proactive's watchers' names for Google's mail and calendar (``proactive.sources``).
PROACTIVE_SOURCES = frozenset({"gmail", "google_calendar"})


def is_google_tool(name: object) -> bool:
    return str(name or "") in GOOGLE_TOOLS


def brings_google_content(messages: Iterable[object]) -> bool:
    """Whether any of a conversation's *messages* is a Google tool's result (a chat from before the mark)."""
    return any(str(getattr(message, "type", "") or "") == "tool" and is_google_tool(getattr(message, "name", ""))
               for message in messages)


def note_google_result(slot: str = "google") -> None:
    """A Google tool returned in the running chat, from the account in *slot*: mark it (and the chats that started
    it) from now on, with whose data it was."""
    from row_bot import google_accounts, threads
    from row_bot.tool_outputs import current_thread_id

    chat_id = current_thread_id()
    if chat_id:
        threads.mark_google_content(chat_id, account=google_accounts.subject_of(slot))


def is_google_source(source: object) -> bool:
    """Whether a memory's *source* is Google's (any account's)."""
    text = str(source or "")
    return text == MEMORY_SOURCE or text.startswith(MEMORY_SOURCE + ":")


def source_accounts(source: str) -> frozenset[str]:
    """The accounts a Google memory's *source* names; empty for the plain source, which can't say."""
    return frozenset(filter(None, source.split(":", 1)[1].split(","))) if ":" in source else frozenset()


def _tagged(accounts: Iterable[str]) -> str:
    from row_bot.google_accounts import UNKNOWN_SUBJECT

    accounts = frozenset(accounts)
    if not accounts or UNKNOWN_SUBJECT in accounts:
        return MEMORY_SOURCE
    return f"{MEMORY_SOURCE}:{','.join(sorted(accounts))}"


def merged_source(first: str, second: str) -> str:
    """One memory known from two Google sources: from every account either names (plain if either can't say)."""
    if first == MEMORY_SOURCE or second == MEMORY_SOURCE:
        return MEMORY_SOURCE
    return _tagged(source_accounts(first) | source_accounts(second))


def saved_memory_source(asked_in_own_words: Callable[[], bool]) -> str:
    """The source of a memory the agent saves now: Google's in a chat Google's data came into, unless the person
    asked for it in their own words this turn (then it is theirs, as any other)."""
    from row_bot import threads
    from row_bot.tool_outputs import current_thread_id

    chat_id = current_thread_id()
    if chat_id and threads.google_content(chat_id) and not asked_in_own_words():
        return _tagged(threads.google_content_accounts(chat_id))
    return "live"


def forget_google_data(*, memories: bool = True, account: str | None = None) -> dict[str, int]:
    """Disconnecting Google (A1): Google's results kept for paging, the activity log's rows of Google's tools,
    anything Learning holds from a chat with Google's data, what Proactive holds from Google's mail and calendar
    (moments, drafts, the hidden threads that wrote them), and (by default) the memories whose only source is
    Google, with their knowledge-graph facts and wiki pages. With *account* (one of several removed, EC-G4) only that
    account's memories go: those whose source names it, and the plain ones when it is the account that never said.
    Never raises: what can't be done is logged."""
    from row_bot import activity_log, tool_outputs

    done = {"kept_results": 0, "activity_rows": 0, "learning_chats": 0, "proactive_moments": 0, "memories": 0}
    _each(done, "kept_results", lambda: tool_outputs.forget_outputs_from(GOOGLE_TOOLS))
    _each(done, "activity_rows", lambda: activity_log.forget_tools(GOOGLE_TOOLS))
    _each(done, "learning_chats", _forget_in_learning)
    _each(done, "proactive_moments", _forget_in_proactive)
    if memories:
        _each(done, "memories", lambda: _forget_memories(account))
    logger.info("Google disconnected: removed %s", ", ".join(f"{count} {what}" for what, count in done.items()))
    return done


def keep_within_retention(*, now: float | None = None) -> dict[str, int]:
    """Idle maintenance (A1): Google's IDs and metadata go after :data:`RETENTION_DAYS` days (the activity log's rows
    of Google's tools, Google's results kept for paging), and Learning drops any chat holding Google's data."""
    import time

    from row_bot import activity_log, tool_outputs

    before = (time.time() if now is None else float(now)) - RETENTION_DAYS * 86_400
    done = {"kept_results": 0, "activity_rows": 0, "learning_chats": 0, "proactive_moments": 0}
    _each(done, "kept_results", lambda: tool_outputs.forget_outputs_from(GOOGLE_TOOLS, before=before))
    _each(done, "activity_rows", lambda: activity_log.forget_tools(GOOGLE_TOOLS, before=before))
    _each(done, "learning_chats", _forget_in_learning)
    _each(done, "proactive_moments", lambda: _forget_in_proactive(before=before))
    return done


def _each(done: dict[str, int], what: str, step) -> None:
    try:
        done[what] = int(step() or 0)
    except Exception:
        logger.warning("Could not remove Google's %s", what.replace("_", " "), exc_info=True)


def _forget_in_learning() -> int:
    """Learning's records of every chat holding a Google tool's result; only when Learning has a store."""
    from row_bot import learning

    if not learning.store_exists():
        return 0
    from row_bot.learning.store import LearningStore
    from row_bot.thread_cleanup import _forget_in_training_runs

    purged = LearningStore().purge_google_chats(GOOGLE_TOOLS)
    if purged:
        _forget_in_training_runs(purged)
    return len(purged)


def _forget_in_proactive(*, before: float | None = None) -> int:
    """Proactive's moments from Google's mail and calendar, their drafts and the hidden threads that wrote them."""
    from row_bot.proactive import store

    if not store.exists():
        return 0
    from row_bot.thread_cleanup import delete_thread

    done = store.forget_sources(PROACTIVE_SOURCES, before=before)
    for thread_id in sorted(done["threads"]):
        delete_thread(thread_id)
    return int(done["moments"])


def _forget_memories(account: str | None = None) -> int:
    """Google's memories: every one, or (with *account*) those that came from it."""
    from row_bot import knowledge_graph
    from row_bot.google_accounts import UNKNOWN_SUBJECT

    removed = 0
    if account is None or account in {"", UNKNOWN_SUBJECT}:
        removed += knowledge_graph.delete_entities_by_source(MEMORY_SOURCE)
    for source in knowledge_graph.sources_with_prefix(MEMORY_SOURCE + ":"):
        if account is None or account in source_accounts(source):
            removed += knowledge_graph.delete_entities_by_source(source)
    return removed
