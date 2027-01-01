"""Tool calls Row-Bot closed on: never made a second time by themselves.

A turn's step is saved before its calls run, and their results after it. When Row-Bot goes away in between, the saved
step can't say whether a call went through. So whatever goes on from it (Resume in the chat, Retry, a chat app, a helper,
a workflow) treats a call without a result as one that may have been made: its result says so, and the model looks first
and asks the person. Three kinds of calls are known better:

- One that only reads may run again (``profile_policy.only_reads``; what isn't known to read counts as a change).
- One that waited for the person's answer hadn't run: with the answer it runs. From then on it may have been made, which
  the saved step doesn't show, so it is noted here first (``claim``) and the note goes when it asks again (``release``).
- One whose result the chat already holds keeps that result.
"""
from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable, Mapping
from contextlib import closing
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

# The tasks of the saved step a run goes on from, by id, and whether each waited for the person (run config).
RESUMED_TASKS = "resumed_tasks"
MARK = "Uncertain:"  # How such a result starts: the chat's step shows it as uncertain.
_EVENT = "approved_call_started"
_KEPT = timedelta(days=1)
_SAVED_WITHIN = 10  # Seconds


CLOSED, ENDED = "Row-Bot closed", "the turn ended"  # Why it was cut off.
_CHANGES = {why: (f"{MARK} {why} before this finished, so it may have gone through or not. Row-Bot hasn't done it again. "
                  "Look first whether it was done, and do it again only if the person says yes.")
            for why in (CLOSED, ENDED)}
_READS = {why: f"Error: {why} before this finished. It only looks something up, so it can run again."
          for why in (CLOSED, ENDED)}
_NOT_MADE = f"Cancelled: {CLOSED} before this began, so it wasn't made. It can be made now if it is still wanted."


def words(call: Mapping[str, Any], why: str = CLOSED) -> str:
    """The result of a call that was cut off, for the model and for the person who opens the step."""
    from row_bot.tools.profile_policy import only_reads

    return (_READS if only_reads(str(call.get("name") or ""), call.get("args")) else _CHANGES)[why]


def own_words(content: Any) -> bool:
    """Whether a result is exactly Row-Bot's own words above: the model follows them, so they go out without the fence
    for outside content. Never by how a result starts: a tool could start its own text so."""
    return content in (*_CHANGES.values(), *_READS.values(), _NOT_MADE)


def told_if_closed(make: Callable[..., Any]) -> Callable[..., Any]:
    """*make* (one tool call), but a changing call that Row-Bot's closing reached gets the words above: its tool says
    "stopped by user", or that it failed, yet nobody stopped it, and what it began may be done. One that hadn't begun
    says so; one that ended unaware of the closing keeps its result."""
    from functools import wraps

    from langchain_core.messages import ToolMessage

    from row_bot.cancellation import Notice, noticing
    from row_bot.runtime.executions import current_execution
    from row_bot.tools.profile_policy import only_reads

    @wraps(make)
    def run(request: Any, *args: Any) -> Any:
        turn, call = current_execution(), dict(request.tool_call or {})
        if turn is None or only_reads(str(call.get("name") or ""), call.get("args")):
            return make(request, *args)
        if turn.cancel_scope.is_cancelled() and turn.cancel_scope.reason == "shutdown":
            noticed = Notice(reached=True, never_began=True)
        else:
            with noticing() as noticed:
                result = make(request, *args)
            if not noticed.reached or turn.cancel_scope.reason != "shutdown":
                return result
        return ToolMessage(content=_NOT_MADE if noticed.never_began else words(call),
                           tool_call_id=str(call.get("id") or ""), name=str(call.get("name") or ""))

    return run


def wait_until_saved(configurable: Mapping[str, Any]) -> None:
    """Before a call that may change something: the saved chat holds the step that makes it. LangGraph saves a step
    beside the next one, so without this a call could go out, Row-Bot end, and the chat know nothing of it."""
    from langgraph.checkpoint.sqlite import SqliteSaver

    from row_bot import threads

    saver, steps = configurable.get("__pregel_checkpointer"), configurable.get("checkpoint_map")
    thread_id, step_id = str(configurable.get("thread_id") or ""), (steps or {}).get("")
    if not isinstance(saver, SqliteSaver) or not step_id or threads._thread_write_blocked(thread_id):
        return
    until = time.monotonic() + _SAVED_WITHIN
    while True:
        with saver.cursor(transaction=False) as cur:
            if cur.execute("SELECT 1 FROM checkpoints WHERE thread_id = ? AND checkpoint_ns = '' AND checkpoint_id = ?",
                           (thread_id, step_id)).fetchone():
                return
        if time.monotonic() > until:
            logger.warning("A step wasn't saved within %d s; its call goes on", _SAVED_WITHIN)
            return
        time.sleep(0.005)


def _key(thread_id: str, message_id: str, call_id: str) -> str:
    return f"{_EVENT}:{thread_id}:{message_id}:{call_id}"


def claim(thread_id: str, message_id: str, call_id: str) -> bool:
    """Note that an approved call runs now; False when it was noted before, or that can't be told: it may have been
    made already."""
    from row_bot import threads

    now = datetime.now()
    try:
        threads._ensure_thread_db()
        with closing(threads.open_to_write(timeout=30)) as conn, conn:
            # Notes of other steps, long over: this chat has gone on since. Never this step's, however old it is.
            conn.execute("DELETE FROM thread_events WHERE thread_id = ? AND event_type = ? AND after_message_id != ? "
                         "AND created_at < ?", (thread_id, _EVENT, message_id, (now - _KEPT).isoformat()))
            return conn.execute(
                "INSERT OR IGNORE INTO thread_events (thread_id, event_type, event_key, after_message_id, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (thread_id, _EVENT, _key(thread_id, message_id, call_id), message_id, now.isoformat())).rowcount == 1
    except sqlite3.Error:
        logger.warning("That an approved call runs could not be noted; it isn't made", exc_info=True)
        return False


def release(thread_id: str, message_id: str, call_id: str) -> None:
    """The call asks the person again: it waits, and nothing of it runs."""
    from row_bot import threads

    try:
        with closing(threads.open_to_write(timeout=30)) as conn, conn:
            conn.execute("DELETE FROM thread_events WHERE event_key = ?", (_key(thread_id, message_id, call_id),))
    except sqlite3.Error:
        logger.warning("The note of an approved call could not be taken back", exc_info=True)


def claimed(thread_id: str, message_id: str, call_id: str) -> bool:
    """Whether this approved call may have been made."""
    from row_bot import threads

    threads._ensure_thread_db()
    with closing(sqlite3.connect(threads.DB_PATH, timeout=30)) as conn:
        return conn.execute("SELECT 1 FROM thread_events WHERE event_key = ?",
                            (_key(thread_id, message_id, call_id),)).fetchone() is not None


def resumed_tasks(state: Any, before: Any = None) -> dict[str, bool]:
    """The open tasks of the saved step *state* goes on from, and whether each waited for the person. *before*: the
    same step before a save that gave its tasks new ids and dropped their questions."""
    waited = {tuple(getattr(task, "path", ()) or ()) for task in getattr(before, "tasks", ()) or ()
              if getattr(task, "interrupts", None)}
    return {str(task.id): bool(getattr(task, "interrupts", None)) or tuple(getattr(task, "path", ()) or ()) in waited
            for task in getattr(state, "tasks", ()) or ()}


def settle(thread_id: str) -> None:
    """At the start, for a turn Row-Bot closed on: its open calls get their words in the chat, so the person reads them
    before Resume and whatever goes on reads them too. Left alone: a step where a card may still wait (Resume shows it,
    and tells each call beside it for itself), and one that only reads."""
    from row_bot import threads
    from row_bot.tools.profile_policy import only_reads

    messages = threads.get_latest_checkpoint_messages(thread_id)
    step = next((message for message in reversed(messages) if getattr(message, "type", "") != "tool"), None)
    calls = getattr(step, "tool_calls", None) or []
    if all(only_reads(str(call.get("name") or ""), call.get("args")) for call in calls):
        return
    if threads.paused_at_a_question(thread_id) and not all(
            claimed(thread_id, str(step.id or ""), str(call.get("id") or "")) for call in calls):
        return
    threads.answer_open_tool_calls(thread_id, words)


def handover(thread_id: str) -> str:
    """For a helper that starts its task again in a new chat: what the earlier try already sent or changed outside this
    computer, which that chat can't show; "" for nothing."""
    import json

    from row_bot import threads
    from row_bot.application.conversation_traces import classify_tool_result
    from row_bot.tools.outward import reaches_out

    made: list[str] = []
    results = {}
    for message in reversed(threads.get_latest_checkpoint_messages(thread_id)):
        if getattr(message, "type", "") == "tool":
            results[str(message.tool_call_id or "")] = message
        for call in reversed(getattr(message, "tool_calls", None) or []):
            result = results.pop(str(call.get("id") or ""), None)
            name, args = str(call.get("name") or ""), call.get("args")
            if name == "tool_invoke" and isinstance(args, Mapping):
                name, args = str(args.get("name") or ""), args.get("arguments")
            stands = "uncertain" if result is None else classify_tool_result({"content": result.content})
            if stands in {"blocked", "cancelled"} or not reaches_out(name):
                continue
            said = json.dumps(args, ensure_ascii=False, default=str)
            made.append(f"- {name} {said if len(said) <= 300 else said[:299] + '…'}: "
                        + ("made" if stands == "succeeded" else "it may have gone through or not"))
    if not made:
        return ""
    return ("An earlier try at this task was cut off after these calls. Don't make one of them again by yourself: look "
            "first whether it was done, and do it again only if the person says yes.\n" + "\n".join(reversed(made[:20])))
