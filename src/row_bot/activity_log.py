"""The activity log (D1): every tool action Row-Bot took, its outcome, and who let it.

One row per tool call, and one per question a call asked, from chats, workflows, helper agents, goals, channels,
Proactive Row-Bot and Developer Studio: the tool, a short redacted summary,
the approval level, the outcome ("Ran", "You approved", "Reviewer approved",
"Hands-off", "You said no", "Blocked", ...) and who decided. Decisions are
captured where they are made (the approval gate notes them, the tool-call
middleware writes the row), never parsed from a result's text.

The log lives in ``activity.db`` in the data folder, on this computer only.
Rows older than 90 days are pruned during idle maintenance, the table is
capped at 200,000 rows, a conversation's rows go when it is deleted, and the
person can clear it all. No tool reads or writes it.

Writes never block a tool call and never raise: a call costs one append to a
bounded queue (the oldest entry is dropped when it is full) and one writer
thread does the rest. Rows are keyed by the tool call's id and the question,
so a call that paused for an approval ("Waiting for you") becomes its final row
when it runs, and one that asks a second question keeps the first one's answer.
Incognito chats are logged, with the summary left blank: the action happened,
its words stay out.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import sys
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from row_bot.data_paths import get_activity_db_path

logger = logging.getLogger(__name__)

RETENTION_DAYS = 90
MAX_ROWS = 200_000
QUEUE_LIMIT = 4096
IDLE_SECONDS = 0.2
SUMMARY_MAX = 300
REASON_MAX = 180
INCOGNITO_SUMMARY = "In an incognito chat"

OUTCOMES: tuple[str, ...] = (
    "ran", "asked", "approved_by_you", "approved_by_reviewer", "hands_off", "allowed_by_rule",
    "allowed_in_chat", "denied", "changed", "blocked", "failed",
)
DECIDERS: tuple[str, ...] = ("none", "person", "reviewer", "hands_off", "rule", "chat_grant", "block", "policy",
                              "allowance")
SURFACES: tuple[str, ...] = ("chat", "workflow", "agent", "goal", "channel", "proactive", "developer")
LEVELS: tuple[str, ...] = ("block", "approve", "auto", "full")
# "payment": every decision about a payment (PAY2), whatever its card's own risk: the Payments chip's rows.
RISKS: tuple[str, ...] = ("low", "medium", "high", "critical", "unknown", "payment")
# What a filter chip shows: everything that needed an approval, what the person (or a change) refused,
# and what was blocked.
OUTCOME_GROUPS: dict[str, tuple[str, ...]] = {
    "needed": ("asked", "approved_by_you", "approved_by_reviewer", "hands_off", "allowed_by_rule",
               "allowed_in_chat", "denied", "changed"),
    "denied": ("denied", "changed"),
    "blocked": ("blocked",),
}

_SURFACE_OF = {
    "": "chat", "normal_chat": "chat", "interactive": "chat", "remote_client": "chat", "designer": "chat",
    "workflow": "workflow", "agent": "agent", "agent_child": "agent", "goal": "goal",
    "channel": "channel", "approval": "channel", "proactive": "proactive", "developer": "developer",
}
_BY_ORDER = ("person", "reviewer", "chat_grant", "rule", "allowance", "hands_off")

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS actions ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "at REAL NOT NULL, "
    "call_id TEXT NOT NULL UNIQUE, "
    "conversation_id TEXT NOT NULL DEFAULT '', "
    "surface TEXT NOT NULL DEFAULT 'chat', "
    "source_id TEXT NOT NULL DEFAULT '', "
    "tool TEXT NOT NULL DEFAULT '', "
    "title TEXT NOT NULL DEFAULT '', "
    "app_id TEXT NOT NULL DEFAULT '', "
    "app_name TEXT NOT NULL DEFAULT '', "
    "summary TEXT NOT NULL DEFAULT '', "
    "level TEXT NOT NULL DEFAULT '', "
    "outcome TEXT NOT NULL DEFAULT 'ran', "
    "decided_by TEXT NOT NULL DEFAULT 'none', "
    "reason TEXT NOT NULL DEFAULT '', "
    # Room for standing rules and their dry run (D1 WP3): which rule allowed it, the action's kind and scope.
    "rule_id TEXT NOT NULL DEFAULT '', "
    "kind TEXT NOT NULL DEFAULT '', "
    "scope_folder TEXT NOT NULL DEFAULT '', "
    "scope_app TEXT NOT NULL DEFAULT '', "
    "person_only INTEGER NOT NULL DEFAULT 0, "
    "risk TEXT NOT NULL DEFAULT 'unknown', "
    "status TEXT NOT NULL DEFAULT 'final', "
    "scope_command TEXT NOT NULL DEFAULT '', "
    # Which of its call's questions the row is (``by_question``), "" for a call nobody was asked about.
    "question TEXT NOT NULL DEFAULT '')"
)
# Columns added after the table was first made, for a log written by an earlier version.
_ADDED_COLUMNS = (("scope_command", "TEXT NOT NULL DEFAULT ''"), ("question", "TEXT NOT NULL DEFAULT ''"))
_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_actions_conversation ON actions(conversation_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_actions_at ON actions(at)",
    "CREATE INDEX IF NOT EXISTS idx_actions_outcome ON actions(outcome, id)",
)
_COLUMNS = ("at", "call_id", "conversation_id", "surface", "source_id", "tool", "title", "app_id", "app_name",
            "summary", "level", "outcome", "decided_by", "reason", "rule_id", "kind", "scope_folder", "scope_app",
            "person_only", "risk", "status", "scope_command", "question")
# A paused question's row ("Waiting for you") becomes its final row when the call runs; a final row stays as it is,
# except one settled as "asked" that was answered after all.
_UPSERT = (
    f"INSERT INTO actions ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' * len(_COLUMNS))}) "
    "ON CONFLICT(call_id) DO UPDATE SET "
    "outcome = excluded.outcome, decided_by = excluded.decided_by, "
    "reason = CASE WHEN excluded.reason <> '' THEN excluded.reason ELSE actions.reason END, "
    "summary = CASE WHEN excluded.summary <> '' THEN excluded.summary ELSE actions.summary END, "
    "title = CASE WHEN excluded.title <> '' THEN excluded.title ELSE actions.title END, "
    "level = excluded.level, risk = excluded.risk, status = excluded.status, "
    "person_only = MAX(actions.person_only, excluded.person_only), "
    "rule_id = excluded.rule_id, question = excluded.question, "
    "kind = CASE WHEN excluded.kind <> '' THEN excluded.kind ELSE actions.kind END, "
    "scope_folder = CASE WHEN excluded.kind <> '' THEN excluded.scope_folder ELSE actions.scope_folder END, "
    "scope_app = CASE WHEN excluded.kind <> '' THEN excluded.scope_app ELSE actions.scope_app END, "
    "scope_command = CASE WHEN excluded.kind <> '' THEN excluded.scope_command ELSE actions.scope_command END "
    "WHERE actions.status = 'pending' OR actions.outcome = 'asked'"
)


@dataclass(frozen=True)
class ToolCall:
    """One tool call as the middleware saw it: what ran, where, and the decisions noted while it ran."""

    call_id: str
    tool: str
    args: Mapping[str, Any] = field(default_factory=dict)
    thread_id: str = ""
    surface: str = ""
    agent_run_id: str = ""
    level: str = ""
    decisions: tuple[Mapping[str, Any], ...] = ()
    paused: bool = False
    failed: bool = False
    blocked: bool = False
    at: float = 0.0


@dataclass(frozen=True)
class Outcome:
    outcome: str
    decided_by: str
    reason: str = ""
    level: str = ""
    summary: str = ""
    title: str = ""
    risk: str = "unknown"
    person_only: bool = False
    status: str = "final"
    # The rule that allowed it, and the action's kind and scope as a rule would match them (D1 WP3).
    rule_id: str = ""
    rule_kind: str = ""
    rule_app: str = ""
    rule_folder: str = ""
    rule_command: str = ""


# ── Outcome: decided by structure, never by a result's words ─────────────────


def outcome_of(call: ToolCall) -> Outcome | None:
    """The row a call's decisions make; None for a pause before any approval (a question card).

    No decision: "ran" (nothing needed approval). A refusal leads: Block, then the person's "no" or a
    change after approval. A result the call still refused (a ``BLOCKED`` line) is "blocked" by policy
    unless the gate noted Block. An allowed call whose tool raised or returned an error "failed".
    """

    decided = [note for note in call.decisions if note.get("stage") == "decided"]
    asking = [note for note in call.decisions if note.get("stage") == "asking"]
    notes = decided or asking
    last = notes[-1] if notes else {}
    described = next((note for note in reversed(notes) if note.get("description") or note.get("label")), {})
    scoped = next((note for note in reversed(notes) if note.get("rule_kind")), {})
    base = dict(
        level=str(last.get("level") or call.level or ""),
        summary=str(described.get("description") or described.get("label") or ""),
        title=str(described.get("label") or ""),
        risk=str(last.get("risk") or "unknown"),
        person_only=any(bool(note.get("person_only")) for note in notes),
        reason=next((str(note.get("reason") or "") for note in reversed(notes) if note.get("reason")), ""),
        rule_id=next((str(note.get("rule_id") or "") for note in reversed(decided) if note.get("rule_id")), ""),
        **{key: str(scoped.get(key) or "") for key in ("rule_kind", "rule_app", "rule_folder", "rule_command")},
    )
    if call.paused:
        if not call.decisions:
            return None  # Paused at something that isn't an approval: a question, "Carry on?".
        # Decided, and the call waits on something else: the decision shows now, and the rest when the call ends.
        base["status"] = "pending"
        if call.decisions[-1].get("stage") == "asking":
            return Outcome("asked", "person", **base)
    if any(note.get("outcome") == "block" for note in decided):
        return Outcome("blocked", "block", **base)
    refused = next((note for note in decided if note.get("outcome") in {"deny", "take_over", "changed"}), None)
    if refused is not None:
        return Outcome("changed" if refused.get("outcome") == "changed" else "denied",
                       str(refused.get("by") or "person"), **base)
    if call.blocked or any(note.get("outcome") == "refuse" for note in decided):
        return Outcome("blocked", "policy", **base)
    by = next((who for who in _BY_ORDER if any(note.get("by") == who for note in decided)), "none")
    if call.failed:
        return Outcome("failed", by, **base)
    outcome = {"person": "approved_by_you", "reviewer": "approved_by_reviewer", "hands_off": "hands_off",
               "rule": "allowed_by_rule", "allowance": "allowed_by_rule", "chat_grant": "allowed_in_chat"}.get(by, "ran")
    return Outcome(outcome, by, **base)


def _question(note: Mapping[str, Any]) -> str:
    """Which question a decision answers: the tool, and what its card says ("" for one that says nothing)."""

    if not (note.get("label") or note.get("description")):
        return ""
    raw = json.dumps([str(note.get(key) or "") for key in ("tool", "label", "description")])
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:16]


def by_question(call: ToolCall) -> dict[str, ToolCall]:
    """*call* as one call per question it asked, in order: each has its own row, with its own answer.

    A question asked again after its answer (its details had changed) is another one. How the call itself ended
    (it failed, it was refused, it still waits) belongs to the last it came to. A call nobody was asked about is
    itself, under "".
    """

    asked: dict[str, list[Mapping[str, Any]]] = {}
    times: dict[str, int] = {}
    question = next((said for note in call.decisions if (said := _question(note))), "")
    for note in call.decisions:
        question = _question(note) or question
        key = f"{question}.{times.setdefault(question, 1)}"
        if note.get("stage") == "asking" and any(item.get("stage") == "decided" for item in asked.get(key, ())):
            times[question] += 1
            key = f"{question}.{times[question]}"
        # The last it came to goes last.
        asked[key] = [*asked.pop(key, ()), note]
    if not asked:
        return {"": call}
    last = next(reversed(asked))
    return {key: replace(call, decisions=tuple(notes),
                         paused=call.paused or key != last and all(note.get("stage") == "asking" for note in notes),
                         failed=call.failed and key == last, blocked=call.blocked and key == last)
            for key, notes in asked.items()}


# ── The writer: one bounded queue, one thread ────────────────────────────────

_queue: deque[tuple[str, str, Any]] = deque(maxlen=QUEUE_LIMIT)
_wake = threading.Event()
_writer_lock = threading.Lock()
_writer: threading.Thread | None = None
_db_lock = threading.RLock()
_schema_ready: set[str] = set()
_full_warned = False


def _path() -> str:
    return str(get_activity_db_path(create_parent=False))


def _enqueue(kind: str, payload: Any) -> None:
    global _full_warned
    if len(_queue) >= QUEUE_LIMIT and not _full_warned:
        _full_warned = True
        logger.warning("The activity log is behind; its oldest waiting entries are dropped")
    _queue.append((kind, _path(), payload))
    _wake.set()
    _start_writer()


def _start_writer() -> None:
    global _writer
    with _writer_lock:
        if _writer is None:
            # Kept only once it runs: one the system couldn't start would stop the log until a restart.
            writer = threading.Thread(target=_write_loop, name="row-bot-activity-log", daemon=True)
            writer.start()
            _writer = writer


def _write_loop() -> None:
    global _writer
    while True:
        if not _wake.wait(IDLE_SECONDS):
            # Idle: the writer ends, and the next note starts another (nothing outlives the work).
            with _writer_lock:
                if not _queue:
                    _writer = None
                    return
        _wake.clear()
        while _queue:
            try:
                kind, path, payload = _queue.popleft()
            except IndexError:
                break
            if kind == "flush":
                payload.set()
                continue
            try:
                _apply(kind, path, payload)
            except Exception:
                logger.debug("Activity log write skipped", exc_info=True)
                _schema_ready.discard(path)


def record(call: ToolCall) -> None:
    """Note one tool call for the log. Never raises and never waits."""

    try:
        if call.paused and call.thread_id:
            _waiting_in().add(str(call.thread_id))
        _enqueue("call", call if call.at else replace(call, at=time.time()))
    except Exception:
        logger.debug("Activity log record skipped", exc_info=True)


def level_changed(conversation_id: str, before: Any, after: Any, *, by: str = "You changed the approval level") -> None:
    """Note that a chat's approval level was changed; *by* says who or what did. Never raises and never waits."""

    from row_bot.approval_policy import approval_label, normalize_approval_mode

    level = normalize_approval_mode(after)
    record(ToolCall(call_id="", tool="approval_level", thread_id=conversation_id, level=level, decisions=({
        "stage": "decided", "label": by, "level": level,
        "description": f"{approval_label(before)} to {approval_label(after)}"},)))


# Conversations that may have a row waiting for the person: a turn's end in any other conversation (most of
# them) writes nothing. Read from the log once per process, so a card still waiting from before a restart
# settles too.
_waiting: set[str] | None = None
_waiting_lock = threading.Lock()


def _waiting_in() -> set[str]:
    global _waiting
    with _waiting_lock:
        if _waiting is None:
            _waiting = set()
            path = _existing()
            if path is not None:
                try:
                    with _db_lock, closing(_connect(path)) as connection:
                        _waiting.update(str(row[0]) for row in connection.execute(
                            "SELECT DISTINCT conversation_id FROM actions WHERE status = 'pending'"))
                except Exception:
                    logger.debug("Activity log could not read its waiting rows", exc_info=True)
        return _waiting


def settle_pending(conversation_id: str) -> None:
    """The turn ended without waiting: a card it left unanswered is no longer "Waiting for you"."""

    try:
        waiting = _waiting_in()
        if conversation_id and str(conversation_id) in waiting:
            waiting.discard(str(conversation_id))
            _enqueue("settle", str(conversation_id))
    except Exception:
        logger.debug("Activity log settle skipped", exc_info=True)


def rule_used(rule_id: str) -> None:
    """A standing rule just allowed an action: its count and last use, written by the writer."""

    try:
        _enqueue("rule_used", (str(rule_id), time.time()))
    except Exception:
        logger.debug("Activity log rule use skipped", exc_info=True)


def flush(timeout: float = 5.0) -> bool:
    """Wait until everything noted so far is written (tests, deletion, export)."""

    done = threading.Event()
    _queue.append(("flush", "", done))
    _wake.set()
    _start_writer()
    return done.wait(timeout)


def _connect(path: str) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=5)
    if path not in _schema_ready:
        try:
            connection.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            logger.debug("Activity log could not switch to WAL", exc_info=True)
        connection.execute(_SCHEMA)
        present = {str(row[1]) for row in connection.execute("PRAGMA table_info(actions)")}
        for name, definition in _ADDED_COLUMNS:
            if name not in present:
                connection.execute(f"ALTER TABLE actions ADD COLUMN {name} {definition}")
        for statement in _INDEXES:
            connection.execute(statement)
        connection.commit()
        _schema_ready.add(path)
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute("PRAGMA secure_delete=ON")  # A row that goes takes its words along.
    return connection


def _apply(kind: str, path: str, payload: Any) -> None:
    if not Path(path).parent.is_dir():
        return  # The data folder is gone (a test's, or a moved profile): nothing to write to.
    with _db_lock, closing(_connect(path)) as connection, connection:
        if kind == "call":
            _write_call(connection, payload)
        elif kind == "rule_used":
            rule_id, at = payload
            connection.execute("UPDATE approval_rules SET uses = uses + 1, last_used_at = ? WHERE id = ?",
                               (float(at), str(rule_id)))
        elif kind == "settle":
            # A helper agent's card waits on after its parent's turn ends: only the turn's own rows settle.
            connection.execute("UPDATE actions SET status = 'final' WHERE conversation_id = ? AND status = 'pending' "
                               "AND surface <> 'agent'", (payload,))


def _write_call(connection: sqlite3.Connection, call: ToolCall) -> None:
    """One row per question of *call*: the first under the call's own id, the others under the question's too."""

    mine, questions = call.call_id[:230], by_question(call)
    # A server may count its calls from 0 in every chat: an id another chat's row has gets this chat's in front.
    # A helper's rows are kept with the chat behind it, so its run says which are its own (U175).
    own = f"{call.thread_id}:{mine}"[:230]
    helper = _surface(call) == "agent" and bool(call.agent_run_id)
    whose = "surface <> 'agent' OR source_id <> ?" if helper else "surface = 'agent' OR conversation_id <> ?"
    if mine and connection.execute(f"SELECT 1 FROM actions WHERE call_id = ? OR (call_id = ? AND ({whose}))",
                                   (own, mine, (call.agent_run_id if helper else call.thread_id)[:256])).fetchone():
        mine = own
    rows = {str(question): (str(row_id), str(outcome)) for row_id, question, outcome in connection.execute(
        "SELECT call_id, question, outcome FROM actions WHERE call_id = ? OR (call_id >= ? AND call_id < ?) ORDER BY id",
        (mine, f"{mine}#", f"{mine}$"))} if mine else {}
    # Its cards that still wait but that this run didn't come to again: a question whose details changed is asked
    # anew, and its row goes on as the new question's.
    waiting = [row_id for question, (row_id, outcome) in rows.items() if outcome == "asked" and question not in questions]
    for question, item in questions.items():
        if question in rows:
            row_id = rows[question][0]
        elif waiting:
            row_id = waiting.pop(0)
        elif rows and not question:
            continue  # Its questions' rows already say how it went.
        else:
            row_id = f"{mine}#{question}" if rows else mine
        row = _row(replace(item, call_id=row_id), question)
        if row is not None:
            connection.execute(_UPSERT, row)
            rows.setdefault(question, (row_id, ""))
    if not call.paused:
        # The call ended before what an answered card was about (another question was refused first): it neither
        # waits nor went unanswered, and nothing of it ran.
        connection.executemany("DELETE FROM actions WHERE call_id = ? AND outcome = 'asked'",
                               [(row_id,) for row_id in waiting])


# ── One row ──────────────────────────────────────────────────────────────────


def _clean(value: Any, maximum: int) -> str:
    from row_bot.approval_review import _clean as redact

    return redact(" ".join(str(value or "").split()), maximum)


def _choice(value: Any, allowed: Iterable[str], default: str) -> str:
    text = str(value or "").strip().casefold()
    return text if text in allowed else default


def _loaded(name: str) -> Any:
    """A module only if it is already loaded: the writer never imports one (importing threads migrates its DB)."""

    return sys.modules.get(name)


def _conversation_of(thread_id: str) -> str:
    """A helper agent's own thread reports to the person's conversation behind it."""

    runs = _loaded("row_bot.agent_runs")
    current = str(thread_id or "")
    for _ in range(4):
        if runs is None or not current:
            return current
        try:
            run = runs.get_agent_run_for_thread(current)
        except Exception:
            return current
        parent = str((run or {}).get("parent_thread_id") or "")
        if not parent or parent == current:
            return current
        current = parent
    return current


def _workflow_of(conversation_id: str) -> str:
    tasks = _loaded("row_bot.tasks")
    if tasks is None or not conversation_id:
        return ""
    try:
        run = tasks.active_run_for_conversation(conversation_id)
    except Exception:
        return ""
    return str((run or {}).get("task_id") or "")


def _incognito(conversation_id: str) -> bool:
    threads = _loaded("row_bot.threads")
    if threads is None or not conversation_id:
        return False
    try:
        return bool(threads.incognito_state(conversation_id).incognito)
    except Exception:
        return False


def tool_words(tool: str) -> str:
    """A tool's own name in words ("Read url"): the title of a call that had no label or app tool. The client
    says such a call in the words its chat steps use instead (W19)."""

    from row_bot.application.conversation_traces import canonical_tool_name

    words = canonical_tool_name(tool).replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else "Tool"


def _title(tool: str, app: Mapping[str, Any] | None, label: str) -> str:
    if app and app.get("tool"):
        return str(app["tool"])
    return label or tool_words(tool)


def _surface(call: ToolCall) -> str:
    return _SURFACE_OF.get(str(call.surface or "").strip().casefold(), "chat")


def _row(call: ToolCall, question: str = "") -> tuple[Any, ...] | None:
    outcome = outcome_of(call)
    if outcome is None:
        return None
    surface = _surface(call)
    conversation = _conversation_of(call.thread_id) if surface == "agent" else str(call.thread_id or "")
    source = str(call.agent_run_id or "") if surface == "agent" else ""
    if surface == "chat":
        workflow = _workflow_of(conversation)
        if workflow:
            surface, source = "workflow", workflow
    from row_bot.application.conversation_traces import app_of_tool

    app = app_of_tool(call.tool, dict(call.args))
    tool = str(call.tool or "")[:180]
    # What an approval card said; a call that asked nobody has none (its arguments are internal: W19).
    summary = outcome.summary
    reason = outcome.reason
    if _incognito(conversation):
        summary, reason = INCOGNITO_SUMMARY, ""
    return (
        float(call.at or time.time()),
        str(call.call_id or "")[:256] or f"row-bot:{uuid.uuid4().hex}",
        conversation[:256],
        surface,
        source[:256],
        tool,
        _clean(_title(tool, app, outcome.title), 160),
        str((app or {}).get("item_id") or "")[:256],
        _clean((app or {}).get("name") or "", 128),
        _clean(summary, SUMMARY_MAX),
        _choice(outcome.level, LEVELS, ""),
        outcome.outcome,
        outcome.decided_by if outcome.decided_by in DECIDERS else "none",
        _clean(reason, REASON_MAX),
        outcome.rule_id[:32],
        outcome.rule_kind[:256],
        outcome.rule_folder[:1024],
        outcome.rule_app[:256],
        int(outcome.person_only),
        _choice(outcome.risk, RISKS, "unknown"),
        outcome.status,
        outcome.rule_command[:500],
        question,
    )


# ── Reading, deleting and pruning (the person's, through the app only) ──────


def _existing() -> str | None:
    path = _path()
    return path if Path(path).is_file() else None


def _filters(*, surface: str = "", outcome: str = "", conversation: str = "", app: str = "", q: str = "",
             since: float | None = None) -> tuple[list[str], list[Any]]:
    where: list[str] = []
    values: list[Any] = []
    if surface:
        where.append("surface = ?")
        values.append(surface)
    group = OUTCOME_GROUPS.get(outcome)
    if outcome == "payments":
        where.append("risk = 'payment'")
    elif group:
        where.append(f"outcome IN ({', '.join('?' * len(group))})")
        values.extend(group)
    elif outcome in OUTCOMES:
        where.append("outcome = ?")
        values.append(outcome)
    if conversation:
        where.append("conversation_id = ?")
        values.append(conversation)
    if app:
        where.append("app_id = ?")
        values.append(app)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("(title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\' OR tool LIKE ? ESCAPE '\\')")
        values.extend([f"%{escaped}%"] * 3)
    if since is not None:
        where.append("at >= ?")
        values.append(float(since))
    return where, values


@dataclass(frozen=True)
class HelperAnswer:
    """What became of a helper's last card: ``answer`` is "waiting", "approved" or "denied" by the person, or ""."""

    thread_id: str = ""
    answer: str = "waiting"


def settle_helpers(answers: Callable[[list[str]], Mapping[str, HelperAnswer]]) -> None:
    """Rows of helpers' cards that no longer wait get their answer, before the person reads the log (U175).

    A no stops the helper, so its call never runs again to finish its row; nor does the call of one stopped or
    failed while it waited. *answers* says, by run id, what became of each run's card. A run it leaves out, or
    calls "waiting", keeps its rows as they are: a card that may still wait never reads as answered.
    """

    path = _existing()
    if path is None:
        return
    still = "surface = 'agent' AND outcome = 'asked' AND status = 'pending'"
    with _db_lock, closing(_connect(path)) as connection:
        runs = [str(row[0]) for row in connection.execute(
            f"SELECT DISTINCT source_id FROM actions WHERE {still} AND source_id <> ''")]
    if not runs:
        return
    found = answers(runs)
    flush(2.0)  # A helper that has ended may have rows not written yet: those know better.
    with _db_lock, closing(_connect(path)) as connection, connection:
        for run_id, helper in found.items():
            for row_id, call_id, question in connection.execute(
                    f"SELECT id, call_id, question FROM actions WHERE {still} AND source_id = ?", (run_id,)).fetchall():
                base = str(call_id).removesuffix(f"#{question}")
                own = f"{helper.thread_id}:{base}"[:230]
                if helper.thread_id and connection.execute(
                        "SELECT 1 FROM actions WHERE call_id IN (?, ?) AND source_id = ? AND question = ? AND id <> ? "
                        "AND outcome <> 'asked'", (own, f"{own}#{question}", run_id, question, row_id)).fetchone():
                    # An earlier version wrote the answer beside the row that waited.
                    connection.execute("DELETE FROM actions WHERE id = ?", (row_id,))
                elif helper.answer != "waiting":
                    outcome = {"approved": "approved_by_you", "denied": "denied"}.get(helper.answer, "asked")
                    connection.execute("UPDATE actions SET outcome = ?, decided_by = 'person', status = 'final' "
                                       "WHERE id = ?", (outcome, row_id))


def query(*, before: int = 0, limit: int = 50, **filters: Any) -> tuple[list[dict[str, Any]], int | None]:
    """Rows newest first, keyset-paged by id: (rows, the id to read before for the next page, or None)."""

    path = _existing()
    if path is None:
        return [], None
    where, values = _filters(**filters)
    if before > 0:
        where.append("id < ?")
        values.append(int(before))
    sql = "SELECT * FROM actions" + (f" WHERE {' AND '.join(where)}" if where else "") + " ORDER BY id DESC LIMIT ?"
    limit = max(1, int(limit))
    with _db_lock, closing(_connect(path)) as connection:
        connection.row_factory = sqlite3.Row
        rows = [dict(row) for row in connection.execute(sql, (*values, limit + 1))]
    more = len(rows) > limit
    rows = rows[:limit]
    return rows, (int(rows[-1]["id"]) if more and rows else None)


def rule_candidates(kind: str, outcomes: Iterable[str], *, since: float) -> list[dict[str, Any]]:
    """Rows since *since* of one action kind (a rule's ``kind:tool``) with one of *outcomes*, newest first,
    never an action only the person may approve, nor a card still waiting (the card a rule is being made
    from among them): what a draft rule's dry run weighs."""

    path = _existing()
    if path is None or not kind:
        return []
    wanted = tuple(outcomes)
    with _db_lock, closing(_connect(path)) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(
            f"SELECT id, at, conversation_id, outcome, title, summary, app_name, scope_app, scope_folder, "
            f"scope_command FROM actions WHERE kind = ? AND at >= ? AND person_only = 0 AND status = 'final' "
            f"AND outcome IN ({', '.join('?' * len(wanted))}) ORDER BY id DESC LIMIT 5000",
            (kind, float(since), *wanted))]


def summary(*, since: float) -> dict[str, int]:
    """How many actions since *since*, how many asked the person, and how many they said no to."""

    path = _existing()
    if path is None:
        return {"total": 0, "asked": 0, "denied": 0}
    with _db_lock, closing(_connect(path)) as connection:
        total, asked, denied = connection.execute(
            "SELECT COUNT(*), SUM(CASE WHEN decided_by IN ('person', 'chat_grant') THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN outcome IN ('denied', 'changed') THEN 1 ELSE 0 END) FROM actions WHERE at >= ?",
            (float(since),),
        ).fetchone()
    return {"total": int(total or 0), "asked": int(asked or 0), "denied": int(denied or 0)}


def delete_conversation(conversation_id: str) -> int:
    """A deleted conversation's rows go with it (its helpers' too). Returns how many."""

    clean = str(conversation_id or "").strip()
    if not clean:
        return 0
    flush(2.0)
    path = _existing()
    if path is None:
        return 0
    with _db_lock, closing(_connect(path)) as connection, connection:
        return int(connection.execute("DELETE FROM actions WHERE conversation_id = ?", (clean,)).rowcount or 0)


def clear() -> int:
    """The person's "Clear activity": every row goes. Returns how many."""

    flush(2.0)
    path = _existing()
    if path is None:
        return 0
    with _db_lock, closing(_connect(path)) as connection, connection:
        return int(connection.execute("DELETE FROM actions").rowcount or 0)


def forget_tools(tools: Iterable[str], *, before: float | None = None) -> int:
    """Drop the rows of *tools* (all of them, or those logged before *before*): a service's data that may be kept
    only so long, or not after it is disconnected (Google's, A1). Returns how many went."""

    names = sorted({str(tool) for tool in tools})
    path = _existing()
    if path is None or not names:
        return 0
    marks = ", ".join("?" for _ in names)
    where = f"tool IN ({marks})" + (" AND at < ?" if before is not None else "")
    with _db_lock, closing(_connect(path)) as connection, connection:
        return int(connection.execute(f"DELETE FROM actions WHERE {where}",  # noqa: S608 - placeholders only
                                      [*names, *([float(before)] if before is not None else [])]).rowcount or 0)


def forget_deleted_memories(saved: Callable[[], Iterable[str]]) -> int:
    """Take the memory's words out of what a delete approval said, once no memory reads that way (5.6 F2): the row
    stays, with what was done, when, and who decided. It doesn't name the memory's id, so *saved*, asked only when
    there is such a row, gives what the card of each memory still there says. Returns how many rows changed."""

    path = _existing()
    if path is None:
        return 0
    flush(2.0)
    with _db_lock, closing(_connect(path)) as connection, connection:
        rows = connection.execute("SELECT id, summary FROM actions WHERE tool = 'delete_memory' AND status = 'final' "
                                  "AND summary NOT IN ('', title, ?)", (INCOGNITO_SUMMARY,)).fetchall()
        if not rows:
            return 0
        there = {_clean(words, SUMMARY_MAX) for words in saved()}
        gone = [(int(row[0]),) for row in rows if str(row[1]) not in there]
        # A reviewer's reason is a sentence about the action, so it may repeat the words too.
        connection.executemany("UPDATE actions SET summary = title, reason = CASE WHEN decided_by = 'reviewer' "
                               "THEN '' ELSE reason END WHERE id = ?", gone)
    return len(gone)


def prune(*, now: float | None = None, retention_days: int = RETENTION_DAYS, max_rows: int = MAX_ROWS) -> int:
    """Drop rows past the retention window, then the oldest beyond the cap (idle maintenance)."""

    path = _existing()
    if path is None:
        return 0
    cutoff = float(now if now is not None else time.time()) - retention_days * 86_400
    with _db_lock, closing(_connect(path)) as connection, connection:
        removed = int(connection.execute("DELETE FROM actions WHERE at < ?", (cutoff,)).rowcount or 0)
        removed += int(connection.execute(
            "DELETE FROM actions WHERE id <= (SELECT id FROM actions ORDER BY id DESC LIMIT 1 OFFSET ?)",
            (max(0, int(max_rows)),),
        ).rowcount or 0)
    return removed
