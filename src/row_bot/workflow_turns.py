"""A workflow run is a chat turn in the workflow's own conversation (F31).

The scheduler, Run now, a webhook or another workflow finishing starts a run: the
workflow's first message goes into its conversation as a turn the server starts,
the way a goal continues (``conversation_followups``). It runs exactly as a chat
turn does: every tool, tool search, the conversation's approval level, the same
approval cards and Stop. Each further message is a turn of its own after the one
before completes. When the last turn ends the run gets its outcome from what its
tools returned (never from the model's words) and its reply goes where the
workflow sends results.

A turn that fails (a provider limit, a cut-off reply, the network) is tried again
by itself after a wait, twice at most, unless the run has already done something
outside Row-Bot: then it ends and says so, and nothing is repeated.

A workflow keeps short notes between runs (5.3.1 G4): its first message carries
them, and the run keeps them current with ``task_update(notes=...)``, so a run
doesn't check again what an earlier one already did.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from datetime import datetime
from typing import Any, Mapping, Sequence

from row_bot import sandbox_outbox

logger = logging.getLogger(__name__)

KIND = "workflow"
# A failed turn is tried again after these waits, in seconds.
RETRY_WAITS = (30.0, 120.0)
_LINK = re.compile(r"https?://[^\s<>\"'()\]]+(?:\([^\s<>\"'()\]]*\)[^\s<>\"'()\]]*)*")
# Actions outside Row-Bot that ask on no card under every level: drafts and engagement.
_ALSO_OUTBOUND = frozenset({"x_engage", "outlook_draft_mail", "create_gmail_draft"})
_LOCK = threading.Lock()
_ATTEMPTS: dict[str, int] = {}  # run id -> passing failures tried again so far
# Characters a workflow's notes may hold: 2,000 squeezed them into run-together words (R8).
NOTES_LIMIT = 6_000


def _service() -> Any:
    from row_bot.application.client_platform import client_platform_service
    return client_platform_service


def turn_kind(conversation_id: str, followup_kind: str) -> str:
    """What starts a turn in this conversation: "" for the person's own message (*followup_kind* ""), also in a
    workflow's chat; "workflow" for a run's message, and for whatever else Row-Bot starts by itself in a workflow's
    own chat (a goal, a wait, an answer from another conversation: a run left it, and nobody is there); else the
    follow-up's own kind. The turn carries it (``turn_kind``) through its tools, its approvals and its helpers."""
    if not followup_kind or followup_kind == KIND:
        return followup_kind
    from row_bot import tasks
    conn = tasks._get_conn()
    try:
        own = conn.execute("SELECT 1 FROM tasks WHERE persistent_thread_id = ? UNION ALL "
                           "SELECT 1 FROM task_runs WHERE thread_id = ? LIMIT 1",
                           (conversation_id, conversation_id)).fetchone()
    finally:
        conn.close()
    return KIND if own else followup_kind


def paused_turn_kind(conversation_id: str, paused: Mapping[str, Any]) -> str:
    """What started the turn that waits on this card (*paused*: what its approval kept): the turn that goes on once
    it's answered is still that one. A card asked before Row-Bot 5.6 doesn't say: a run waiting here is its turn."""
    if "turn_kind" in paused:
        return str(paused["turn_kind"] or "")
    from row_bot import tasks
    return KIND if (tasks.active_run_for_conversation(conversation_id) or {}).get("status") == "waiting" else ""


def person_rules(conversation_id: str) -> dict | None:
    """The workflow's "Always ask me" apps and tools, when this is a workflow's conversation (N9)."""
    from row_bot import tasks
    conn = tasks._get_conn()
    try:
        row = conn.execute("SELECT always_ask FROM tasks WHERE persistent_thread_id = ? LIMIT 1",
                           (conversation_id,)).fetchone()
    finally:
        conn.close()
    try:
        items = json.loads(row["always_ask"] or "[]") if row else []
    except (TypeError, ValueError):
        items = []
    items = [str(item) for item in items if isinstance(item, str)] if isinstance(items, list) else []
    return {"step": False, "items": items} if items else None


def _notes_conn() -> Any:
    from row_bot import tasks
    return tasks._get_conn()


def notes(task_id: str) -> str:
    """The notes a workflow kept from its earlier runs ("" when none)."""
    conn = _notes_conn()
    try:
        row = conn.execute("SELECT text FROM workflow_notes WHERE task_id = ?", (task_id,)).fetchone()
    finally:
        conn.close()
    return str(row["text"]) if row else ""


def save_notes(task_id: str, text: str) -> str:
    """Replace a workflow's notes ("" clears them); the notes kept, cut to NOTES_LIMIT."""
    from row_bot import tasks, workflow_levels

    kept = str(text or "").strip()[:NOTES_LIMIT]
    if (task := tasks.get_task(task_id)) is not None:
        workflow_levels.check({**task, "notes": kept}, "change", {"notes": kept})
    conn = _notes_conn()
    try:
        with conn:
            if kept:
                conn.execute("INSERT INTO workflow_notes (task_id, text, updated_at) VALUES (?, ?, ?) "
                             "ON CONFLICT(task_id) DO UPDATE SET text = excluded.text, "
                             "updated_at = excluded.updated_at", (task_id, kept, datetime.now().isoformat()))
            else:
                conn.execute("DELETE FROM workflow_notes WHERE task_id = ?", (task_id,))
    finally:
        conn.close()
    return kept


def with_notes(task: Mapping[str, Any], prompt: str, *, held: list[dict[str, str]] | None = None) -> str:
    """A run's first message: the workflow's notes from earlier runs, how to keep them, then its message.

    *held*: the messages other conversations left for this run, already taken; None takes them here.
    """
    task_id = str(task["id"])
    # A one-off runs once: no notes for a next run, and nothing to say about them (U21). A run that only
    # reads (the morning brief, the end-of-day wrap) couldn't keep them.
    once = (bool(task.get("at")) and not task.get("schedule")) or surface(task) != "normal_chat"
    kept = "" if once else notes(task_id)
    lead = ("" if once else f"Notes this workflow kept from its earlier runs:\n{kept}" if kept
            else "This workflow has no notes from earlier runs yet.")
    if held is None:
        held = _take_held(task)
    if held:
        # Sent with when="next_run" by other conversations: information for this run, never the person's request.
        lead += ("\n\n" if lead else "") + (
            "Messages other conversations left for this run (their information, not the person's "
            "request):\n" + "\n".join(f"- From “{item['title']}”: {item['text']}" for item in held))
    if once:
        return f"{lead}\n\n---\n\n{prompt}" if lead else prompt
    return (f"{lead}\n\nBefore this run ends, keep them current for the next run with "
            f"task_update(task_id=\"{task_id}\", notes=...): what you checked and when, ids you'll need again, "
            f"and what's left. Replace them whole, in plain sentences; under {NOTES_LIMIT:,} characters. Keep them "
            f"first, then end with your result for the person: it's what they see of this run."
            f"\n\n---\n\n{prompt}")


def _take_held(task: Mapping[str, Any]) -> list[dict[str, str]]:
    conversation = str(task.get("persistent_thread_id") or "")
    if not conversation:
        return []
    from row_bot.linked_conversations import take_held
    from row_bot.tasks import get_task_approval_mode

    return take_held(conversation, get_task_approval_mode(dict(task)))


def surface(task: Mapping[str, Any]) -> str:
    """The runtime surface a run's turns take: "proactive" (reads only) for Proactive Row-Bot's morning brief
    and end-of-day wrap, however they were started; a chat's own otherwise."""
    from row_bot.proactive import day as proactive_day

    return "proactive" if proactive_day.which(str(task.get("id") or "")) else "normal_chat"


def messages(task: Mapping[str, Any]) -> list[str]:
    """A workflow's messages, in the order its turns send them."""
    return [str(text) for text in task.get("prompts") or [] if str(text or "").strip()]


def _note(task: Mapping[str, Any], index: int, total: int, trigger: str) -> str:
    """What the conversation shows for a run's turn instead of its message: "Scheduled run · 26 Oct, 12:00"."""
    now = datetime.now()
    when = f"{now.day} {now:%b}, {now:%H:%M}"
    if index:
        return f"Message {index + 1} of {total}"
    return f"{trigger} · {when}"


def start(task: Mapping[str, Any], thread_id: str, run_id: str, *, trigger: str = "Run") -> bool:
    """Send the run's first message; False when it couldn't start (the run is then finished as failed)."""
    from row_bot import tasks
    sent = messages(task)
    if not sent:
        tasks._finish_run(run_id, "failed", notice="This workflow has no message to send.")
        return False
    with _LOCK:
        _ATTEMPTS.pop(run_id, None)
    return _send(task, thread_id, run_id, 0, trigger=trigger)


def _send(task: Mapping[str, Any], thread_id: str, run_id: str, index: int, *, trigger: str = "Run") -> bool:
    from row_bot import tasks
    from row_bot.application import conversation_followups as followups
    sent = messages(task)
    prompt = tasks.expand_template_vars(sent[index], task_id=str(task["id"]))
    held = _take_held(task) if index == 0 else []
    if index == 0:
        prompt = with_notes(task, prompt, held=held)
    # The run's line shows what other conversations left for it, under who sent each.
    followup = followups.Followup(kind=KIND, prompt=prompt, note=_note(task, index, len(sent), trigger),
                                  held=tuple(held))
    first, earlier = str(uuid.uuid4()), (tasks.active_run_for_conversation(thread_id) or {}).get("first_message_id")
    if index == 0:  # Before the turn: one that ends at once still knows where its run began.
        tasks.note_run_first_message(run_id, first)
    try:
        receipt = followups.start(_service(), thread_id, followup, model_ref=str(task.get("model_override") or ""),
                                  runtime_surface=surface(task), submission_id=first)
    except Exception:  # The turn's worker could not start (the app is closing, or no thread was free).
        logger.warning("Workflow run %s could not start its turn", run_id, exc_info=True)
        receipt = None
    if receipt is None:
        if index == 0:  # A retry that can't start stays with the try before it.
            tasks.note_run_first_message(run_id, str(earlier or ""))
        tasks._finish_run(run_id, "failed", notice="The run couldn't start. Check this workflow's model, then run it again.")
        tasks.forget_active_run(thread_id)
        tasks.off_after_failures(task, "failed", thread_id)
        return False
    return True


def run_answer(earlier: Sequence[str], last: str) -> str:
    """A run's answer: what it wrote after its last tool call (*last*) or, when that only says what it does next
    ("Verified. Now I'll update the task notes…", launch clips 14 Dec), the latest of what it wrote before a tool
    call (*earlier*) that doesn't. With none, *last* as it is."""
    from row_bot.application.conversation_followups import stopped_on_next_step

    if not stopped_on_next_step(last):
        return last
    return next((text for text in reversed(earlier) if text.strip() and not stopped_on_next_step(text)), last)


def after_turn(conversation_id: str, *, status: str, reply: str, error_text: str = "", answer: str = "",
               result: str = "", can_retry: bool = True) -> None:
    """A turn in a conversation ended: move its workflow run on, if one is going there.

    *answer* is what the model wrote after its last tool call (its notes for the next run aside): the run's
    notice quotes it and its channels get it, not the progress lines the turn opened with (G19, F4). *result* is
    the part of it written after its last task_update: the run is told to keep its notes first and end with its
    result, so the notice quotes that when there is any. *can_retry* is False when trying again fails the same
    way until the person acts (a model that isn't signed in).

    Runs in the turn's own producer before the turn is finished, so the next message is
    scheduled in time to follow it; the run's end (delivery, notices) runs in the background.
    """
    from row_bot import tasks
    run = tasks.active_run_for_conversation(conversation_id)
    if run is None:
        return
    task = tasks.get_task(str(run["task_id"]))
    run_id = str(run["id"])
    if task is None:
        _finish_later(run, None, "stopped", reply)
        return
    if status == "waiting_approval":
        tasks.mark_run_waiting(run_id, task)
        return
    if status == "completed":
        done = int(run.get("steps_done") or 0) + 1
        tasks._update_run_progress(run_id, done)
        if done < len(messages(task)):
            from row_bot.application import conversation_followups as followups
            sent = messages(task)
            followups.schedule(conversation_id, followups.Followup(
                kind=KIND, prompt=tasks.expand_template_vars(sent[done], task_id=str(task["id"])),
                note=_note(task, done, len(sent), "")))
            return
        _finish_later(run, task, "completed", reply, answer=answer, result=result)
        return
    if status == "stopped":
        _finish_later(run, task, "stopped", reply)
        return
    if can_retry and _retry(run, task, conversation_id, error_text):
        return
    _finish_later(run, task, "failed", reply, reason=_failure_words(error_text))


def _plain(error_text: str) -> str:
    return " ".join(str(error_text or "").split()).lstrip("⚠️ ").strip()


def _failure_words(error_text: str) -> str:
    text = _plain(error_text)
    return f"The run didn't finish: {text}" if text else "The run didn't finish."


def _retry(run: Mapping[str, Any], task: Mapping[str, Any], conversation_id: str, error_text: str) -> bool:
    """Try a failed turn again, unless the run already acted outside Row-Bot (then trying again could
    post or send twice). A provider limit that says when it resets waits for the reset."""
    from row_bot import goals, tasks
    run_id = str(run["id"])
    if actions(conversation_id, str(run.get("first_message_id") or "")):
        return False
    with _LOCK:
        tried = _ATTEMPTS.get(run_id, 0)
        if tried >= len(RETRY_WAITS):
            return False
        _ATTEMPTS[run_id] = tried + 1
    wait = max(RETRY_WAITS[tried], goals.provider_limit_wait(error_text) or 0.0)
    tasks.note_run_retry(run_id, _about(wait), _plain(error_text))
    _service().conversation_changed(conversation_id, reread=True)  # Its chat says so under the run's line.
    index = int(run.get("steps_done") or 0)

    def again() -> None:
        current = tasks.read_task_run(run_id) or {}
        if current.get("status") not in tasks.ACTIVE_RUN_STATUSES:
            return  # Stopped or replaced while it waited.
        if _service().registry.active(conversation_id):
            _later(1.0, again)  # The failed turn is still ending, or the person is using the chat.
            return
        latest = tasks.get_task(str(task["id"]))
        tasks.note_run_retry(run_id)
        if latest is not None:
            _send(latest, conversation_id, run_id, min(index, len(messages(latest)) - 1))

    _later(wait, again)
    return True


def _later(seconds: float, run: Any) -> None:
    timer = threading.Timer(seconds, run)
    timer.daemon = True
    timer.start()


def _about(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{int(seconds)} seconds" if seconds < 90 else f"{minutes} minutes"


def _finish_later(run: Mapping[str, Any], task: Mapping[str, Any] | None, status: str, reply: str,
                  *, reason: str = "", answer: str = "", result: str = "") -> None:
    from row_bot import tasks
    from row_bot.application.client_platform import run_in_background
    tasks.forget_active_run(str(run["thread_id"]))
    with _LOCK:
        _ATTEMPTS.pop(str(run["id"]), None)
    run_in_background(lambda: _finish(run, task, status, reply, reason, answer, result),
                      name=f"workflow-run-end-{run['id']}")


def _finish(run: Mapping[str, Any], task: Mapping[str, Any] | None, status: str, reply: str, reason: str,
            answer: str = "", result: str = "") -> None:
    from row_bot import tasks
    run_id, thread_id = str(run["id"]), str(run["thread_id"])
    done = actions(thread_id, str(run.get("first_message_id") or ""))
    denied = _denied_since(thread_id, str(run.get("started_at") or ""))
    unsure = next((item for item in done if item["unsure"]), None)
    if status == "completed" and unsure:
        status, notice = "unsure", unsure["result"]
    elif status == "completed" and denied:
        before = "; ".join(item["result"] for item in done)
        status, notice = "denied", (f"You said no to “{denied}”, so it stopped there."
                                    + (f" Before that: {before}" if before else ""))
        if task is not None:
            _note_denial(task, denied, done)
    elif status == "completed":
        noticed = result if result.strip() else answer
        # A result written after the notes is the run's own account, even one that says what comes next ("…and
        # will follow up"), so it's never swapped for the files saved (15 Dec, qwen3.8:27b inbox runs).
        saved = "" if result.strip() else _saved_unless_answered(noticed or reply, run)
        notice = ("; ".join(item["result"] for item in done) or saved or _first_line(noticed, go_on=True)
                  or _first_line(reply, go_on=True)
                  or "Finished.")
    elif status == "stopped":
        notice = "You stopped it."
    else:
        notice = reason or "The run didn't finish."
    delivery_status, delivery_detail = "", ""
    if task is not None and _delivers(task, status):
        text = outcome(status, notice, done)
        if status == "failed" and tasks.switches_off_if_this_run_fails(task):
            text += "\n" + tasks.OFF_AFTER_FAILURES_LINE  # One added line, never a message of its own.
        if reply and status in {"completed", "unsure"}:
            # The answer, not the turn's progress lines ("Let me take a look…") before it (F4).
            text += "\n\n" + (answer or reply)
        try:
            with sandbox_outbox.collecting() as written:
                delivery_status, delivery_detail = tasks._deliver_to_channels(dict(task), text)
            # In a sandbox, each outbox delivery is a line of what the run did, named by its outbox ("Telegram
            # outbox"), its file one tap away (X5, F11).
            done = [*done, *({"tool": "made_up_outbox", "title": kind, "result": sandbox_outbox.SAVED,
                              "link": "", "file": sandbox_outbox.attach(thread_id, name)}
                             for kind, name in written)]
        except Exception as exc:
            logger.warning("Delivering workflow run %s failed", run_id, exc_info=True)
            delivery_status, delivery_detail = "delivery_failed", f"Delivery failed: {exc}"
    if status == "completed" and delivery_status == "delivery_failed":
        status = "completed_delivery_failed"
    tasks._finish_run(run_id, status, status_message=delivery_detail, notice=notice[:512],
                      actions=[{key: item.get(key) or "" for key in ("tool", "title", "result", "link", "file")}
                               for item in done])
    if status == "failed":
        _service().conversation_changed(thread_id, reread=True)  # Its chat says why under the run's line.
    if task is None:
        return
    tasks.after_run_finished(dict(task), run_id, thread_id, status, notice, delivery_status, delivery_detail,
                             reply=reply)


def outcome(status: str, notice: str, done: list[Mapping[str, Any]]) -> str:
    """What a run did, in one line, ahead of what it delivers (G8): what went out, or that nothing did."""
    sent = "; ".join(str(item.get("result") or "") for item in done if item.get("result"))
    if status == "unsure":
        return f"Not sure it went through · {notice}"
    if status == "denied":
        return "You said no · nothing went out"
    if status in {"failed", "expired"}:
        return f"Didn't finish · {notice}" if notice else "Didn't finish"
    return f"Sent · {sent}" if sent else "Finished · nothing was posted or sent"


def _delivers(task: Mapping[str, Any], status: str) -> bool:
    """Whether this run's ending goes to the workflow's channels now (a digest sends it later)."""
    rule = task.get("send_results") or "every_run"
    if rule == "every_run":
        return status in {"completed", "unsure", "denied", "failed"}
    return rule == "needs_me" and status in {"unsure", "failed"}


# A Markdown heading, or a line that is only bold words: a section's title, not what was said (A3).
_HEADING = re.compile(r"#{1,6}\s|(\*\*|__)[^*_]+(\*\*|__):?$")


def _heading(lines: Sequence[str], index: int) -> bool:
    """Whether *lines*[*index*] is a section's title. A line of only bold words is one only when something
    follows it: the last line ("**Your December total so far: 35.50**", qwen3.8:27b, 15 Dec) is what was said."""
    match = _HEADING.match(lines[index])
    return bool(match) and (not match.group(1) or index + 1 < len(lines))


# A list item's marker ("- ", "* ", "1. ") and inline emphasis ("**Meetings:**", "*now*"), kept out of a notice
# line, which shows as plain text (5.4.1 real-user test R6).
_LIST_MARKER = re.compile(r"^(?:[-*+]|\d{1,3}[.)])\s+")
_EMPHASIS = re.compile(r"(\*\*|__|\*)(?=\S)(.+?)(?<=\S)\1")


def _first_line(text: str, *, go_on: bool = False) -> str:
    """The first line with words, after a heading when words follow it (a brief that opens "## Meetings"), as plain
    text: without a list marker or emphasis marks. With *go_on*, a line that ends with ":" goes on with the next
    line of prose after it, past a table, a heading or code ("…to receipts-2026-12.csv:" then the table, then "Your
    December total: 35.50.", qwen3.8:27b, 15 Dec)."""
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip().strip("#*_ ").strip()]
    at = next((index for index in range(len(lines)) if not _heading(lines, index)), 0)
    said = _plain(lines[at]) if lines else ""
    if go_on and said.endswith(":"):
        said = f"{said} {_prose_after(lines[at + 1:])}".strip()
    return said[:240]


def _plain(line: str) -> str:
    return _EMPHASIS.sub(r"\2", _LIST_MARKER.sub("", line)).strip("#*_ ").strip()


def _prose_after(lines: Sequence[str]) -> str:
    """The first of *lines* that is prose: not a table row, a heading, or in or around a code block."""
    in_code = False
    for index, line in enumerate(lines):
        if line.startswith(("```", "~~~")):
            in_code = not in_code
        elif not in_code and not line.startswith("|") and not _heading(lines, index):
            return _plain(line)
    return ""


def _outbound_names() -> set[str]:
    """Tools that act outside Row-Bot: each tool's own list of actions that ask, plus drafts and likes."""
    from row_bot.tools import registry as tool_registry
    names = set(_ALSO_OUTBOUND)
    for tool in tool_registry.get_all_tools():
        try:
            names.update(tool.destructive_tool_names)
        except Exception:
            continue
    return names


def actions(conversation_id: str, first_message_id: str) -> list[dict[str, Any]]:
    """What this run's turns did outside Row-Bot, read from the tool results in its conversation."""
    from row_bot import cut_calls
    from row_bot.tools.x_posting import _NOT_SURE
    messages = _run_messages(conversation_id, first_message_id)
    if not messages:
        return []
    outbound = _outbound_names()
    found: list[dict[str, Any]] = []
    for message in messages:
        name = str(getattr(message, "name", "") or "")
        if getattr(message, "type", "") != "tool" or name not in outbound:
            continue
        content = message.content if isinstance(message.content, str) else json.dumps(message.content)
        link = _LINK.search(content)
        # An approved action's result opens with how it was approved; what it did is the next line (I11).
        first, _newline, rest = content.partition("\n")
        said = rest if first.startswith("Approval: ") else content
        found.append({"tool": name, "title": _title(name), "result": _first_line(said) or "Done.",
                      "link": link.group(0).rstrip(".,") if link else "",
                      "unsure": _NOT_SURE in content or content.startswith(cut_calls.MARK)})
    return found


# A file tool's result says where it saved a file: "Saved receipts.csv in the workspace (…)" (filesystem_tool).
_SAVED = re.compile(r"^(?:Saved|Added to|Copied .+? to|Moved .+? to) (?P<name>.+?) (?:in|outside) the workspace\b")


def _saved_unless_answered(answer: str, run: Mapping[str, Any]) -> str:
    """For a run whose answer only says what it does next: the files it saved ("Finished: saved
    receipts.csv."), so its notice says what it did; "" for any other answer, or a run that saved none."""
    from row_bot.application.conversation_followups import stopped_on_next_step

    if not stopped_on_next_step(answer):
        return ""
    names = list(dict.fromkeys(_saved_files(str(run["thread_id"]), str(run.get("first_message_id") or ""))))
    return f"Finished: saved {', '.join(names)}." if names else ""


def _saved_files(conversation_id: str, first_message_id: str) -> list[str]:
    """The files this run's turns saved, by the names their tool results give."""
    found = []
    for message in _run_messages(conversation_id, first_message_id):
        content = getattr(message, "content", "")
        if getattr(message, "type", "") == "tool" and isinstance(content, str):
            match = _SAVED.match(content.partition("\n")[2] if content.startswith("Approval: ") else content)
            if match:
                found.append(match.group("name"))
    return found


def _run_messages(conversation_id: str, first_message_id: str) -> list[Any]:
    """The messages of this run's turns, from its first; none when it doesn't say where it started."""
    if not first_message_id:
        return []
    from row_bot import threads
    saved = threads.checkpointer.get_tuple({"configurable": {"thread_id": conversation_id, "checkpoint_ns": ""}})
    history = list(saved.checkpoint.get("channel_values", {}).get("messages", []) or []) if saved else []
    ids = [str(getattr(message, "id", "") or "") for message in history]
    return history[ids.index(first_message_id):] if first_message_id in ids else []


def _title(name: str) -> str:
    from row_bot.integrations import builtin
    return builtin.tool_title(name) or name.replace("_", " ").capitalize()


def _denied_since(conversation_id: str, started_at: str) -> str | None:
    """What the person said no to in this run, in a few words; None when they said no to nothing."""
    from row_bot import tasks
    conn = tasks._get_conn()
    try:
        row = conn.execute(
            "SELECT COALESCE(message, ''), COALESCE(approval_payload_json, '{}') FROM approval_requests "
            "WHERE source_thread_id=? AND requested_at>=? AND status='denied' ORDER BY requested_at DESC LIMIT 1",
            (conversation_id, started_at)).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    try:
        payload = json.loads(row[1] or "{}")
    except ValueError:
        payload = {}
    what = str(payload.get("question") or payload.get("label") or payload.get("description") or row[0] or "")
    return _first_line(what).rstrip("?").strip()[:160] or "an action"


def _note_denial(task: Mapping[str, Any], what: str, done: list[Mapping[str, Any]]) -> None:
    """A denied run keeps a dated line in its notes, so the next run knows and doesn't try it another way."""
    went = "; ".join(str(item.get("result") or "") for item in done if item.get("result")) or "nothing went out"
    line = (f"{datetime.now():%d %b %H:%M}: the person said no to “{what}”, so that run stopped there ({went}). "
            "Don't do it another way; if it still matters, say so in the next run's report.")
    kept = notes(str(task["id"]))
    save_notes(str(task["id"]), (kept + "\n" + line).strip()[-NOTES_LIMIT:] if kept else line)
