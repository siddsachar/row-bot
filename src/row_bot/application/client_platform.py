"""Application services shared by authenticated clients."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from dataclasses import asdict
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from row_bot.voice.coordinator import VoiceSessionCoordinator
    from row_bot.voice.browser_local import BrowserLocalVoiceService
    from row_bot.voice.client_transport import ClientDictationTransport
    from row_bot.conversation_resources import ResourceSnapshot

from row_bot.runtime import admissions
from row_bot.runtime.executions import generation_registry
from row_bot.projection.conversation import conversation_projection, without_saved_steps
from row_bot.application.live_updates import publish as _publish_live, publishes as _publishes_live


class ClientPlatformError(ValueError):
    def __init__(self, code: str, current_revision: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.current_revision = current_revision


class MovedOn(ClientPlatformError):
    """Refused over a version before anything was written or could run: a message may go again under its own id."""


_COMMAND_LOCK = threading.RLock()
# What ends a local model's silent wait: its first output, or the turn ending without one (P1-6c).
_MODEL_OUTPUT = frozenset({"thinking", "thinking_token", "token", "tool_call", "tool_start", "tool_writing", "done",
                           "error", "interrupt", "provider_refusal"})
_SENDING: set[str] = set()  # Messages whose request is still running: only that request may decide them.
# A setup receipt's own notes, never in an answer (receipt() leaves out every "_..." one).
_SETUP_PRIVATE = frozenset({"_empty_workspace", "_clone_workspace", "_named_by_person", "draft_workspace"})
# A chat's approval nobody answered for this long is withdrawn (G2): its turn is long over, and an answer
# days later would act on what the chat has since moved past.
STALE_APPROVAL = timedelta(days=1)
_STALE_RESULT = "Cancelled: withdrawn after a day without an answer, so it didn't run."
_STALE_LINE = ("Nobody answered for a day, so Row-Bot withdrew that request and didn't do it. "
               "Ask again if you still want it.")
_LOG = logging.getLogger(__name__)
# Best-effort work run off the caller's thread (an outside change's page
# refresh, a smart name). It reads module state such as threads.checkpointer
# and its shared connection when it runs, so it stays owned until it ends:
# whoever closes or replaces that state settles it first (settle_background).
_BACKGROUND_LOCK = threading.RLock()  # Re-entrant: a start that runs its work at once may finish under it.
_BACKGROUND: set[threading.Thread] = set()


@contextmanager
def _turn_end_step(conversation_id: str, step: str) -> Iterator[None]:
    """One step of ending a turn. A step that fails is logged and the turn still ends: its conversation
    never keeps showing a reply being written with nothing running (B396)."""
    try:
        yield
    except Exception:
        _LOG.warning("Ending a turn in %s: %s failed", conversation_id, step, exc_info=True)


def _settled_send(owner_id: str, command_id: str) -> dict | None:
    """What became of a message whose request failed, or None while its saved chat can't tell."""
    try:
        admissions.settle_send(owner_id, command_id)
        result = admissions.receipt(owner_id, command_id, include_type=True)
    except Exception:
        _LOG.warning("Whether message %s was sent is still unknown", command_id, exc_info=True)
        return None
    return result if result and result["status"] != "admitting" else None


def _sent_or_refused(owner_id: str, command_id: str, failure: Exception) -> dict:
    """The answer to a message whose own request failed: sent after all, surely not sent, or the failure itself."""
    settled = _settled_send(owner_id, command_id)
    if settled is None:
        raise failure
    _LOG.warning("Message %s was %s although its request failed", command_id, settled["status"], exc_info=failure)
    if settled["status"] == "rejected":
        raise ClientPlatformError(settled["code"]) from failure
    return {key: value for key, value in settled.items() if not key.startswith("_")}


def run_in_background(target: Callable[[], None], *, name: str) -> None:
    """Run ``target`` on a daemon thread that ``settle_background`` can wait for."""
    def run() -> None:
        try:
            target()
        finally:
            with _BACKGROUND_LOCK:
                _BACKGROUND.discard(thread)

    thread = threading.Thread(target=run, daemon=True, name=name)
    # Registered and started as one step: settle_background never sees (and joins) a thread not yet started.
    with _BACKGROUND_LOCK:
        _BACKGROUND.add(thread)
        try:
            thread.start()
        except BaseException:
            _BACKGROUND.discard(thread)
            raise


def settle_background(timeout: float | None = None) -> bool:
    """Wait for the background work started so far, and any it starts in turn.

    True once none is left; False if some is still running at the timeout.
    """
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        with _BACKGROUND_LOCK:
            pending = [thread for thread in _BACKGROUND if thread is not threading.current_thread()]
        if not pending:
            return True
        for thread in pending:
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                return False
            thread.join(remaining)
# The client shows a trailing marker as a "Stopped" chip (TranscriptMessage).
_STOPPED_MARKER = "\n\n⏹️ *[Stopped]*"
_CUT_MARKER = "\n\n⏹️ *[Cut off]*"  # Nobody pressed Stop: an error, the provider's filter, Row-Bot closing.
# Conversation listings by group. The sidebar's type filters (B239) read the
# conversations the client shows under each type: a thread's category
# (threads.classify_thread) plus its resource bindings (conversation_resources,
# derived from the legacy columns while none are stored). Filtering in SQL keeps
# a page one bounded scan of thread_meta, never a read of the whole library.
_BOUND = ("EXISTS(SELECT 1 FROM json_each(CASE WHEN json_valid(resource_bindings_json) "
          "THEN resource_bindings_json ELSE '[]' END) WHERE json_extract(value,'$.kind')='{}')")
_CODE_THREAD = "(COALESCE(thread_type,'')='code' OR COALESCE(developer_workspace_id,'')<>'')"
_DESIGN = f"(COALESCE(project_id,'')<>'' OR {_BOUND.format('artifact')})"
_CODE = (f"((COALESCE(project_id,'')='' AND {_CODE_THREAD}) OR {_BOUND.format('workspace')} "
         "OR (COALESCE(resource_bindings_json,'')='' AND (COALESCE(developer_workspace_id,'')<>'' "
         "OR COALESCE(project_workspace_id,'')<>'')))")
_WORKFLOW = (f"(COALESCE(project_id,'')='' AND NOT {_CODE_THREAD} "
             "AND thread_id IN (SELECT value FROM json_each(:workflows)))")
_LIST_GROUPS = {"all": "1=1", "pinned": "COALESCE(pinned_at,'')<>''", "artifact": _DESIGN,
                "workspace": _CODE, "workflow": _WORKFLOW,
                "chat": f"NOT {_DESIGN} AND NOT {_CODE} AND NOT {_WORKFLOW}"}


def project_checkpoint_records(reader: Any, records: list[tuple[int, dict]], *, maximum: int = 128 * 1024) -> list[tuple[int, dict]]:
    """Project public checkpoint rows and bounded canonical tool traces."""

    from row_bot.application.answer_components import asks_for_code
    from row_bot.application.conversation_traces import project_assistant_row_traces
    from row_bot.application.transcript_blocks import canonical_transcript_blocks

    rows: list[dict] = []
    code_asked = False  # The latest person's message asked for the code: its replies show JSON as code (F3).
    for _, record in records:
        row = reader.public_row(record, maximum=maximum)
        if row.get("role") == "user":
            code_asked = asks_for_code(" ".join(str(block.get("text") or "") for block in row.get("blocks") or ()
                                                if isinstance(block, dict) and block.get("type") == "text"))
        rows.append({"row": canonical_transcript_blocks(row, code_asked=code_asked and row.get("role") == "assistant"),
                     "tool_calls": record.get("tool_calls", [])})
    projected = project_assistant_row_traces(rows)
    return [(indexed[0], row) for indexed, row in zip(records, projected)]


def _tapped_choice(conversation_id: str, value: Any) -> dict[str, str] | None:
    """A reply button's tap, kept only when it names a reply of this conversation (F3)."""

    if not value:
        return None
    if not isinstance(value, dict):
        raise ClientPlatformError("invalid_command")
    from langchain_core.messages import AIMessage
    from row_bot import threads

    message_id = str(value.get("message_id") or "")[:256]
    if not message_id or not any(isinstance(message, AIMessage) and message.id == message_id
                                 for message in threads.get_latest_checkpoint_messages(conversation_id)):
        raise ClientPlatformError("invalid_command")
    label = str(value.get("label") or "")[:40]
    return {"message_id": message_id, **({"label": label} if label else {})}


def _surface_action(conversation_id: str, value: Any) -> tuple[str, str] | None:
    """A press on a surface's button (generative UI): (what the agent reads, what the chat shows).

    The reply must be one of this conversation's, the surface one it drew, and the action and its context
    keys ones that surface declares; Row-Bot writes the message from the surface itself.
    """

    if not value:
        return None
    if not isinstance(value, dict):
        raise ClientPlatformError("invalid_command")
    from datetime import datetime, timezone

    from row_bot.application import surfaces

    surface = surfaces.reply_surface(conversation_id, str(value.get("message_id") or "")[:256],
                                     str(value.get("surface_id") or ""))
    if surface is None:
        raise ClientPlatformError("invalid_command")
    try:
        return surfaces.action_message(surface, str(value.get("name") or ""), value.get("context") or {},
                                       str(value.get("source_component_id") or ""),
                                       datetime.now(timezone.utc).isoformat(timespec="seconds"))
    except surfaces.SurfaceError:
        raise ClientPlatformError("invalid_command") from None


VIDEO_PANEL_ACTIONS = frozenset({"comment", "swap", "new_take", "make"})


def _video_panel(value: Any) -> dict[str, str] | None:
    """The Video panel's request sent as the person's message (C1): which of its buttons sent it."""
    if not value:
        return None
    if not isinstance(value, dict) or set(value) != {"action"} or value.get("action") not in VIDEO_PANEL_ACTIONS:
        raise ClientPlatformError("invalid_command")
    return {"action": str(value["action"])}


def _sign_in_reason(refusal: Any) -> str:
    """The reason kept with a turn refused because its model isn't signed in; "" for any other refusal."""
    from row_bot.application.turn_failure import sign_in_reason
    if not isinstance(refusal, dict) or refusal.get("code") != "sign_in_required":
        return ""
    return sign_in_reason(str(refusal.get("provider") or "your account"))


def with_run_failures(conversation_id: str, rows: list[dict]) -> list[dict]:
    """A workflow run that didn't finish says why under its last line in the chat; one waiting to try again says so.

    A run's lines are its first message's note and the notes of the messages after it; a run's outcome lives
    with the run (``tasks.runs_by_first_message``), never in the saved messages the model reads.
    """
    lines = [row["message_id"] for row in rows if row.get("note") == "continuation" and row.get("message_id")]
    if not lines:
        return rows
    from row_bot import tasks
    try:
        runs = tasks.runs_by_first_message(conversation_id, lines)
    except sqlite3.Error:
        _LOG.debug("Could not read the workflow runs of %s", conversation_id, exc_info=True)
        return rows
    last_line: dict[str, int] = {}
    current = ""
    for index, row in enumerate(rows):
        if row.get("note") != "continuation":
            continue
        current = row.get("message_id") if row.get("message_id") in runs else current
        if current:
            last_line[current] = index
    failed = {last_line[first]: runs[first]["notice"] or "The run didn't finish."
              for first in last_line if runs[first]["status"] == "failed"
              and not _error_follows(rows, last_line[first])}
    retrying = {last_line[first]: runs[first]["notice"] for first in last_line
                if runs[first]["status"] == "running" and tasks.waits_to_retry(runs[first]["notice"])}
    return [{**row, "run_failure": failed[index][:512]} if index in failed
            else {**row, "run_retry": retrying[index][:512]} if index in retrying else row
            for index, row in enumerate(rows)]


def _error_follows(rows: list[dict], line: int) -> bool:
    """Whether the turn after a run's line already shows its error ("⚠️ Rate limit reached…")."""
    for row in rows[line + 1:]:
        if row.get("role") == "user":
            return False
        text = next((str(block.get("text") or "") for block in row.get("blocks") or []
                     if block.get("type") in {"text", "markdown"}), "")
        if row.get("role") == "assistant" and text.lstrip().startswith("⚠"):
            return True
    return False


def _buddy(conversation_id: str, event_type: str, label: str, **payload: Any) -> None:
    """Tell Buddy what a turn is doing; Buddy never breaks a turn."""
    try:
        from row_bot.buddy.events import emit_buddy_event
        emit_buddy_event(event_type, source="client_platform",
                         payload={"thread_id": conversation_id, "label": label, **payload})
    except Exception:
        _LOG.debug("Buddy event failed for %s", conversation_id, exc_info=True)


def _keeps_notes(event: tuple, calls: set[str]) -> bool:
    """Whether a tool event is a task_update, how a workflow's run keeps its notes for the next run. It
    doesn't end the run's answer: the notes are often kept after it's written (F4)."""
    payload = event[1] if len(event) > 1 else None
    if event[0] == "tool_call":
        if getattr(payload, "runtime_name", "") != "task_update":
            return False
        calls.add(str(getattr(payload, "call_id", "") or ""))
        return True
    return isinstance(payload, dict) and str(payload.get("tool_call_id") or "") in calls


def _buddy_follows(conversation_id: str, event: tuple, handle: Any = None) -> None:
    kind, payload = event[0], event[1] if len(event) > 1 else None
    if kind == "tool_call":
        name = str(getattr(payload, "get", lambda *_: "")("name") or "")
        _buddy(conversation_id, "tool.started", "Using a tool", tool=name[:128])
    elif kind == "tool_done":
        _buddy(conversation_id, "tool.finished", "Tool finished")
    elif kind == "interrupt":
        # An action the person already allowed for this chat never gets here: the gate allowed it (B333).
        from row_bot.questions import question_item
        asking = question_item(payload) is not None
        _buddy(conversation_id, "approval.needed", "Row-Bot has a question" if asking else "Approval pending",
               approval_id=str(getattr(handle, "approval_id", "") or ""), **({"question": True} if asking else {}))
    elif kind == "done":
        _buddy(conversation_id, "generation.done", "Done")
    elif kind == "error":
        _buddy(conversation_id, "generation.error", "Error")
    elif kind == "orchestration_waiting" and payload.get("output_kind") == "steering":
        # Written while the reply before it waits for its agents: that one takes it up, and this turn ends with no
        # "done". Or Buddy goes on "Thinking" while only the agents work, and for minutes after.
        _buddy(conversation_id, "generation.done", "Done")
        from row_bot.agent_orchestrator import tell_buddy
        tell_buddy(str(payload.get("orchestration_id") or ""), conversation_id)


def _question_answer(asked: dict | None, payload: dict) -> dict | None:
    """The resume value a resolve carries for Row-Bot's question: its answers (Answer) or skipped (Skip).

    Answers are checked against the question's own options; answers sent for an approval are refused, so an
    answer can never stand in for one.
    """
    from row_bot import questions

    answers = payload.get("answers")
    if asked is None:
        if answers is not None:
            raise ClientPlatformError("question_answer_invalid")
        return None
    if payload.get("decision") != "approve":
        return questions.skipped()
    try:
        return questions.answer(asked, answers)
    except questions.QuestionError:
        raise ClientPlatformError("question_answer_invalid") from None


def _x_post_edit(interrupt: Any, payload: dict) -> tuple[str, dict]:
    """(the card's interrupt id, its resume value) for the person's edit of an X post on its card (G2).

    Only a post, reply or quote asked by itself is edited, and only files its card showed are kept; the tool
    asks again with what was edited, so an edit never approves anything.
    """
    items = interrupt if isinstance(interrupt, list) else [interrupt]
    edit = payload.get("edit")
    post = items[0].get("x_post") if len(items) == 1 and isinstance(items[0], dict) else None
    if (not isinstance(edit, dict) or not isinstance(post, dict) or post.get("action") not in {"post", "reply", "quote"}
            or not items[0].get("__interrupt_id")):
        raise ClientPlatformError("approval_edit_invalid")
    shown = {str(item.get("sha256")) for item in post.get("media") or [] if isinstance(item, dict)}
    kept = [str(item) for item in edit.get("media") or []]
    if not set(kept) <= shown:
        raise ClientPlatformError("approval_edit_invalid")
    return str(items[0]["__interrupt_id"]), {"x_post_edit": {"text": str(edit.get("text") or ""), "media": kept}}


_DENIED_INSTRUCTION = (
    "The person said no to the last action, so it wasn't done, and no tools are available now. Reply in one short "
    "sentence: what wasn't done. Only when the earlier steps already found something their request asked for, give "
    "that first, as briefly as it can be said. No recap of the steps, no details of what they declined (its text, "
    "times or settings), no ids, no question, and no other way to do it.")
# An id in a step: the value of an argument or a field named id or …_id. The reply is written without them.
_STEP_ID = re.compile(r"""(?:\b|_)id["']?\s*[:=]?\s*["']?((?=[\w-]*\d)[\w-]{6,})""", re.IGNORECASE)


def _denied_reply(conversation_id: str, model_ref: str) -> str:
    """After a no, what the turn had already found (U19): one call to the chat's own model with no tools, so it
    can't try the declined action again or another way round it. Empty when nothing was found before the no, or
    the call fails (the plain reply stands)."""
    from langchain_core.messages import HumanMessage, SystemMessage
    from row_bot import threads
    from row_bot.tools.approval_gate import APPROVAL_DENIED
    from row_bot.turn_context import is_turn_context_message

    def words(message: Any) -> str:
        content = getattr(message, "content", "")
        if isinstance(content, list):
            content = " ".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
        return str(content or "").strip()

    messages = [message for message in threads.get_latest_checkpoint_messages(conversation_id)
                if not is_turn_context_message(message)]
    start = max((index for index, message in enumerate(messages) if getattr(message, "type", "") == "human"),
                default=-1)
    turn = messages[start + 1:]
    if start < 0 or not any(message.type == "tool" and not words(message).startswith(APPROVAL_DENIED)
                            for message in turn):
        return ""
    steps = []
    for message in turn:
        if message.type == "ai":
            steps += [words(message)] if words(message) else []
            steps += [f"Ran {call.get('name')} {json.dumps(call.get('args') or {}, ensure_ascii=False)[:500]}"
                      for call in getattr(message, "tool_calls", ()) or ()]
        elif message.type == "tool":
            steps.append(f"Result of {getattr(message, 'name', '') or 'the step'}:\n{words(message)[:4000]}")
    found = "\n\n".join(steps)
    for known in sorted(set(_STEP_ID.findall(found)), key=len, reverse=True):
        found = found.replace(known, "…")
    try:
        from row_bot.models import get_llm_for
        from row_bot.providers.resolution import resolve_provider_config
        from row_bot.providers.usage_ledger import with_usage_purpose

        model = with_usage_purpose(get_llm_for(resolve_provider_config(model_ref, allow_legacy_local=True).selection_ref),
                                   "main", thread_id=conversation_id)
        answer = model.invoke([SystemMessage(content=_DENIED_INSTRUCTION), HumanMessage(content=(
            f"Their request:\n{words(messages[start])[:4000]}\n\nThe steps so far:\n{found}"))])
        return str(answer.text).strip()
    except Exception as exc:  # A provider failure keeps the plain reply; nothing is lost but the summary.
        _LOG.warning("The reply after a no for %s failed (%s)", conversation_id, type(exc).__name__)
        return ""


def _settled_denial(events: Iterable[tuple], *, conversation_id: str, identity: str,
                    expected_results: int, computer: bool, memory: bool = False,
                    model_ref: str = "", way_on: str = "") -> Iterator[tuple]:
    """A denied approval ends the turn once the denied calls have their results.

    The model is not asked to go on, so it cannot retry the action or reach for
    another way to do it: the stream is closed there, and the reply says so.
    Closing it before LangGraph saves the tool step leaves the results unsaved,
    so they are recorded before the reply (B234). The reply never claims nothing
    happened: earlier steps of the turn may have acted (U13), and what they found
    is reported (U19). *way_on*: the card's own sentence on what the person can
    ask for instead (its ``after_no``), since the model isn't there to offer it.
    """
    message = ("You said no, so Row-Bot didn't use the computer for that." if computer
               else "You chose not to save that, so Row-Bot didn't." if memory
               else "You said no, so Row-Bot stopped there.")
    iterator = iter(events)
    settled = 0
    try:
        for event in iterator:
            kind = event[0] if isinstance(event, tuple) and event else ""
            if kind in {"tool_call", "token", "thinking", "thinking_token", "summarizing"}:
                continue  # a replayed pending call or a new model attempt
            if kind in {"interrupt", "done"}:
                break
            yield event
            if kind == "error":
                return
            if kind == "tool_done":
                settled += 1
                if settled >= max(1, expected_results):
                    break
    finally:
        close = getattr(iterator, "close", None)
        if callable(close):
            close()
    from langchain_core.messages import AIMessage
    from row_bot import threads
    from row_bot.tools.approval_gate import APPROVAL_DENIED
    if model_ref and not computer and not memory:
        # The denied calls get their results first, so the reply is written from the turn as it ended.
        threads.answer_open_tool_calls(conversation_id, APPROVAL_DENIED)
        message = _denied_reply(conversation_id, model_ref) or message
    message = f"{message} {way_on}" if way_on else message
    threads.put_back_first_answer(conversation_id)  # Before the line below, which answers only the refusal.
    if threads.answer_open_tool_calls(conversation_id, APPROVAL_DENIED,
                                      then=[AIMessage(id=identity, content=message)]):
        yield ("output_binding", {"native_message_id": identity,
                                  "checkpoint_revision": threads.get_latest_checkpoint_revision(conversation_id)})
    yield ("done", message)


def _accepted_config(conversation_id: str) -> dict:
    """What the turn being continued was started with."""
    from row_bot.application.client_queue import _staged
    _, values = _staged(conversation_id)
    return (values.get("accepted_context") or {}).get("configurable") or {}


def _accepted_app_scope(conversation_id: str) -> dict | None:
    """What the turn being continued left out (see integrations.scope); continuing never widens it."""
    scope = _accepted_config(conversation_id).get("app_scope")
    return scope if isinstance(scope, dict) else None


@_publishes_live("approvals", "conversations")
def _withdraw_turn_approvals(conversation_id: str, generation_id: str = "", *,
                             only: set[str] | None = None, reason: str = "") -> list[str]:
    """Withdraw the conversation's waiting approvals (only one turn's, with ``generation_id``; only these, with
    ``only``). *reason*: why, for the conversations that asked this one."""
    from row_bot.tasks import _get_conn
    withdrawn, paused = [], set()
    with closing(_get_conn()) as conn:
        rows = conn.execute(
            "SELECT id, approval_payload_json FROM approval_requests "
            "WHERE source_thread_id=? AND resume_kind='conversation' AND status='pending'",
            (conversation_id,)).fetchall()
        for row in rows:
            if only is not None and str(row["id"]) not in only:
                continue
            try:
                context = json.loads(row["approval_payload_json"] or "{}")
            except ValueError:
                context = {}
            if generation_id and str(context.get("generation_id") or "") != generation_id:
                continue
            if conn.execute("UPDATE approval_requests SET status='cancelled', responded_at=? "
                            "WHERE id=? AND status='pending'",
                            (datetime.now().isoformat(), row["id"])).rowcount:
                withdrawn.append(str(row["id"]))
                paused.add(str(context.get("generation_id") or ""))
        conn.commit()
    from row_bot import linked_conversations
    linked_conversations.never_goes_on(conversation_id, paused, reason)
    from row_bot.agent_orchestrator import turn_never_goes_on
    turn_never_goes_on(conversation_id, paused)
    return withdrawn


def _kept_out_view(removed: tuple[str, ...]) -> list[dict[str, Any]]:
    from row_bot.pasted_keys import kept_out
    return kept_out(removed)


def _holds_draft(conversation_id: str) -> bool:
    from row_bot import threads

    draft = threads.load_thread_draft(conversation_id) or {}
    return bool(str(draft.get("text") or "").strip() or draft.get("attachments"))


class ClientPlatformService:
    def __init__(self, stream_factory: Callable | None = None,
                 resume_factory: Callable | None = None,
                 readiness_factory: Callable | None = None) -> None:
        self.stream_factory = stream_factory
        self.resume_factory = resume_factory
        self.readiness_factory = readiness_factory
        self.registry = generation_registry
        self.projection = conversation_projection
        self.dictation: ClientDictationTransport | None = None
        self.talk = None
        self.realtime = None
        self.wake = None
        self.voice_admission = None
        # A live Row-Bot Voice session hears its conversation's run events.
        self.voice_listeners: dict[str, Callable[[tuple, Any], None]] = {}
        # Answers to a card given while the run that asked was still ending, by its pass: they go on once it ends.
        self._answers_after_end: dict[str, tuple[str, dict, str]] = {}
        self._voice_binding: tuple[Any, ...] | None = None
        self._voice_binding_lock = threading.Lock()
        from row_bot.application.subscription_controls import SubscriptionFlows
        self.subscription_flows = SubscriptionFlows()

    def close_settings(self) -> bool:
        """Cancel account handshakes and retain ownership until actual completion."""
        return self.subscription_flows.dispose()

    def bind_voice(self, coordinator: VoiceSessionCoordinator, *,
                   browser_service: Callable[[], BrowserLocalVoiceService],
                   clock: Callable[[], float] = time.monotonic,
                   realtime_provider_factory: Callable[[str], Any] | None = None,
                   voice_engine: Any = None, wake_options: Any = None) -> None:
        """Expose the host's existing voice owner without starting a service."""
        binding = (coordinator, browser_service, clock, realtime_provider_factory, voice_engine, wake_options)
        with self._voice_binding_lock:
            if self._voice_binding is not None:
                if all(old is new for old, new in zip(self._voice_binding, binding)):
                    return
                raise ValueError("voice_owner_already_bound")
            from row_bot.voice.client_transport import ClientDictationTransport
            self.dictation = ClientDictationTransport(coordinator=coordinator,
                                                      browser_service=browser_service, clock=clock)
            from row_bot.application.client_voice import ClientVoiceAdmission, realtime_provider
            from row_bot.voice.client_duplex import DuplexTalkTransport, LocalVoiceEngine
            from row_bot.voice.client_realtime import ClientRealtimeTransport
            self.voice_admission = ClientVoiceAdmission(self)
            self.talk = DuplexTalkTransport(dictation=self.dictation, admission=self.voice_admission,
                engine=voice_engine or LocalVoiceEngine(browser_service), listeners=self.voice_listeners,
                clock=clock)
            self.realtime = ClientRealtimeTransport(dictation=self.dictation,
                provider_factory=realtime_provider_factory or realtime_provider,
                submit=self.voice_admission.submit, active_generation=self.voice_admission.active,
                control_generation=self.voice_admission.control,
                session_context=self.voice_admission.front_context, save_front=self.voice_admission.save_front,
                run_view=self.voice_admission.run_view, listeners=self.voice_listeners)
            from row_bot.voice.wake import WakeListening
            self.wake = WakeListening(voice_busy=self.dictation.holds_microphone, clock=clock,
                                      options=wake_options)
            self._voice_binding = binding

    def close_voice(self) -> bool:
        """Invalidate voice delivery and report actual admitted-work quiescence."""
        return self.dictation.close() if self.dictation is not None else True

    @property
    def instance_id(self) -> str:
        return admissions.instance_identity()

    @property
    def server_epoch(self) -> str:
        return self.registry.server_epoch

    def admit_execution(self, conversation_id: str, config: dict, *, text: str | None = None,
                        cancel_scope: Any = None, queued_pass_id: str = "", queue_context: dict | None = None,
                        resume_pending: bool = False,
                        attachments: list[dict[str, Any]] | None = None,
                        note: str = "", retry: bool = False, shown: dict[str, str] | None = None,
                        linked: dict[str, Any] | None = None, held: tuple[dict, ...] = (),
                        tapped_choice: dict[str, str] | None = None,
                        video_panel: dict[str, str] | None = None, buy_press: bool = False,
                        kept_out: list[dict[str, Any]] | None = None,
                        editor: dict[str, str] | None = None) -> Any:
        """Single admission path for every conversation turn.

        ``retry`` runs the person's last message again in place: the turn it replaces goes in the same write that
        admits the new one, after every check has passed (``threads.append_checkpoint_messages``). ``shown``: what
        the transcript shows instead of the text, and its note (the person's message sent from a page). ``held``:
        with a note, the messages other conversations left for a workflow run, shown under its line. ``kept_out``:
        the keys and sign-in code removed from the person's message (V17, ``pasted_keys.kept_out``), shown under it. ``editor``: the editor the person sent this
        message from (``row-bot mcp``), shown with it."""
        from langchain_core.messages import HumanMessage
        from row_bot import threads
        from row_bot.models import get_current_model
        from row_bot.providers.selection import model_choice_value
        with _COMMAND_LOCK:
            configurable = config.setdefault("configurable", {})
            metadata = self._metadata(conversation_id)
            if "agent_profile_id" not in configurable and "agent_profile_snapshot" not in configurable:
                configurable["agent_profile_id"] = metadata.get("agent_profile_id") or metadata.get("agent_profile_slug") or ""
            from row_bot.application.profile_controls import freeze_profile
            freeze_profile(configurable)
            configurable["model_override"] = model_choice_value(
                configurable.get("model_override") or get_current_model())
            from row_bot.application.reasoning_controls import freeze_reasoning, restore_resume_reasoning
            if text is None:
                restore_resume_reasoning(configurable, conversation_id)
            freeze_reasoning(configurable, conversation_id)
            threads.migrate_checkpoint_message_ids(conversation_id)
            if self.registry.active(conversation_id):
                raise ClientPlatformError("generation_active")
            # Nothing runs here: a turn this process left behind (its end couldn't be recorded, or it was
            # admitted and never started) can't keep the conversation from taking a message (B399).
            if settled := admissions.settle_leftovers(conversation_id, self.registry.server_epoch):
                _LOG.warning("Settled %d leftover turn(s) in %s", settled, conversation_id)
            submission_id = str(configurable.get("platform_submission_id") or uuid.uuid4())
            generation_id = str(configurable.get("generation_id") or uuid.uuid4())
            admitted = admissions.reserve(conversation_id, submission_id, generation_id,
                                           command_id=str(configurable.get("platform_command_id") or ""),
                                           queued_pass_id=queued_pass_id, resume_pending=resume_pending)
            public_metadata = (
                {
                    "platform_public_content": text,
                    "platform_attachments": [dict(item) for item in attachments],
                }
                if attachments
                else {}
            )
            if linked:
                from row_bot.linked_conversations import shown_as  # A message from another conversation (5.3.1 C).
                public_metadata = shown_as(linked["id"], linked["title"], linked["text"], reply=bool(linked.get("reply")))
            elif note:
                # A server-started follow-up: the transcript shows the note,
                # the model reads the prompt.
                public_metadata = {"platform_public_content": note, "platform_note": "continuation"}
                if held:
                    from row_bot.runtime.checkpoint_reader import HELD_TEXT_CHARS, MAX_HELD_SHOWN
                    cut = HELD_TEXT_CHARS - 1
                    public_metadata["row_bot_ui"] = {"held": [
                        {"id": item["id"], "title": item["title"][:160],
                         "text": item["text"] if len(item["text"]) <= HELD_TEXT_CHARS else item["text"][:cut] + "…"}
                        for item in held[-MAX_HELD_SHOWN:]]}
            elif shown:
                # The person's message from a page (N5): the chat shows its decisions in words, the model reads
                # them with their structured list. Its note keeps it from counting as the person's request when
                # the Auto reviewer decides an approval: a page's decision never approves a tool call.
                # Keep going's first message (``keep_going``) is the same: the person's words shown, the model
                # reads them in its own prompt, and its files show with it.
                public_metadata = {**public_metadata, "platform_public_content": shown["text"],
                                   "platform_note": shown["note"]}
            elif configurable.get("voice_still") in {"camera", "screen"} and attachments:
                # A spoken turn carrying a live still of the camera or screen (V6): marked for Learning, which
                # keeps the words and the description but not the picture. Metadata only: never sent to a model.
                public_metadata = {**public_metadata, "voice_still": configurable["voice_still"]}
            elif tapped_choice:
                # A reply button's tap (F3): the person's own message, its words the button's; this only says which
                # reply offered it. Never a note: the turn stays the person's request.
                public_metadata = {**public_metadata, "tapped_choice": dict(tapped_choice)}
            elif video_panel:
                # The Video panel's request (C1): the person's own words, from one of its buttons. Never a note: the
                # turn stays the person's request; this only says which button sent it.
                public_metadata = {**public_metadata, "video_panel": dict(video_panel)}
            elif buy_press:
                # A product card's Buy press (J7): the person's own words; the browser stops at the shop's payment
                # with the basket ready (browser_tool._basket_ready). Never a note: the turn stays the person's.
                public_metadata = {**public_metadata, "buy_press": True}
            if kept_out and text is not None:
                public_metadata = {**public_metadata, "row_bot_ui": {
                    **dict(public_metadata.get("row_bot_ui") or {}), "kept_out": [dict(item) for item in kept_out]}}
            if editor and not (linked or note or shown):
                # Typed in an editor (E4): the person's own message, shown with where it came from. Never a note:
                # it stays the person's request (decision 10).
                public_metadata = {**public_metadata, "row_bot_ui": {
                    **dict(public_metadata.get("row_bot_ui") or {}),
                    "from_editor": {"id": str(editor["id"]), "name": str(editor["name"])}}}
            first_message = text is not None and not note and not threads.get_latest_checkpoint_revision(conversation_id)
            # A retry finds the turn it replaces by what the chat shows of the person's message.
            retry_text = ((shown["text"] if shown else text)
                          if retry and text is not None and not note and not self._approval_waiting(conversation_id)
                          else "")
            if text is not None and not threads.append_checkpoint_messages(
                    conversation_id, [HumanMessage(content=text, id=submission_id, additional_kwargs=public_metadata)],
                    retry_text=retry_text):
                raise ClientPlatformError("checkpoint_unavailable")
            if first_message:
                # Named before the cut is published, so pages re-reading it see the name (B230).
                from row_bot.application.conversation_naming import name_first_message
                keep_going = bool(shown) and shown["note"] == "keep_going"
                name_first_message(conversation_id, shown["text"] if keep_going else text, reply_too=not keep_going)
            # Admission is already durable at this point. Publish that exact
            # checkpoint cut before exposing the running generation so every
            # client can adopt the submitted user row without waiting for the
            # first assistant token (or for generation settlement).
            if text is not None:
                self._refresh_checkpoint(conversation_id)
            admissions.admit(admitted["pass_id"], threads.get_latest_checkpoint_revision(conversation_id))
            from row_bot.application.client_queue import remember_context
            remember_context(conversation_id, generation_id, config, queue_context)
            handle = self.registry.register(conversation_id, generation_id=generation_id,
                                            pass_id=admitted["pass_id"], cancel_scope=cancel_scope)
            try:
                admissions.start(handle.pass_id, handle.execution_id, handle.server_epoch)
                handle.segment_id = admissions.start_segment(handle.pass_id)
            except BaseException:
                # Never launched: the conversation must not look busy for good (B399).
                self.registry.finish(handle, status="interrupted")
                raise
            handle.input_checkpoint_revision = threads.get_latest_checkpoint_revision(conversation_id)
            handle.model_ref = str(configurable.get("model_override") or "")
            handle.submission_id = submission_id
            handle.runtime_surface = str(configurable.get("runtime_surface") or "normal_chat")
            configurable.update({"generation_id": generation_id, "platform_submission_id": submission_id,
                                 "platform_pass_id": handle.pass_id, "platform_segment_id": handle.segment_id})
            self.projection.publish(conversation_id, "generation.state", handle.view())
            self._publish_queue(conversation_id)
        if not note:
            # The person's own turn (not a server-started follow-up) keeps
            # heavy background memory work waiting for idle.
            from row_bot.memory_extraction import mark_user_activity
            mark_user_activity("conversation turn")
        return handle

    def _publish_queue(self, conversation_id: str, *, finishing: str = "") -> None:
        self.projection.publish(conversation_id, "queue.updated", {
            "submission_ids": admissions.queued_submission_ids(conversation_id, excluding_pass=finishing),
            "revision": str(self.projection.revision(conversation_id) + 1)})

    def finish_execution(self, handle: Any, status: str) -> None:
        # Admission cannot overtake terminal publication. The actual worker's
        # acknowledgement is the final operation after durable/projector cleanup.
        with _COMMAND_LOCK:
            if handle.producer_done.is_set():
                return
            conversation_id = handle.conversation_id
            cancelled = handle.cancel_scope.is_cancelled()
            status = "stopped" if cancelled else status
            with _turn_end_step(conversation_id, "keeping what the person sent meanwhile"):
                self._keep_read_messages(handle)
            if cancelled and handle.cancel_scope.reason == "shutdown" and not self._answered(handle):
                # Row-Bot closed while it answered: nobody pressed Stop, so the chat offers to go on, as after a
                # crash (``admissions.recover``).
                status = "interrupted"
            if status not in {"completed", "waiting_approval"}:
                self._put_back_first_answer(conversation_id)
            if cancelled or status == "interrupted":
                self._keep_shown_words(handle, cut=status == "interrupted")
            if status not in {"completed", "waiting_approval"}:
                self._answer_open_calls(conversation_id, status)
            # Clients reset on a checkpoint installed below and resubscribe
            # from a snapshot, which carries no queue: an update published
            # after it never reaches them and they kept "1 queued" (B97).
            with _turn_end_step(conversation_id, "publishing the queue"):
                self._publish_queue(conversation_id, finishing=handle.pass_id)
            with _turn_end_step(conversation_id, "reading the saved reply in"):
                self._refresh_checkpoint(conversation_id)
            from row_bot.application.live_content import discard, references
            for reference in references(conversation_id):
                if reference.startswith(f"live:{handle.pass_id}:"):
                    with _turn_end_step(conversation_id, "retiring the live reply"):
                        self.projection.settle_live(conversation_id, "assistant:" + reference, adopted=False)
                        discard(conversation_id, reference)
            with _turn_end_step(conversation_id, "recording the turn"):
                status = admissions.finish(handle.pass_id, status, boundary={
                    "execution_id": handle.execution_id, "server_epoch": handle.server_epoch,
                    "segment_id": handle.segment_id, "message_id": handle.output_message_id,
                    "checkpoint_revision": handle.output_checkpoint_revision,
                    "handed_over": handle.handed_over}, failure_reason=handle.failure_reason,
                    withdrawn=handle.withdrawn)
            with _turn_end_step(conversation_id, "publishing the queue"):
                self._publish_queue(conversation_id)
            from row_bot.application import client_queue
            # Pause waiting inputs before announcing the terminal state, so a
            # client that re-reads its waiting messages on that state sees
            # their paused revision rather than a stale one.
            if status != "completed":
                with _turn_end_step(conversation_id, "pausing waiting messages"):
                    client_queue.pause_pending(self, conversation_id)
            final_view = {**handle.view(), "status": status, "revision": str(handle.revision + 1),
                          "quiesced": True, "cleanup_complete": True, "can_stop": False}
            if status == "interrupted" and handle.failure_reason:
                # A reload reads the turn's state, not the error event: it keeps the reason (I4).
                final_view["failure_reason"] = handle.failure_reason
                if handle.withdrawn:
                    final_view["withdrawn"] = True
            # And Row-Bot's reply (or its question) moves it up again when the turn ends.
            with _turn_end_step(conversation_id, "moving the chat up the list"):
                from row_bot.threads import touch_thread
                touch_thread(conversation_id)
            self.projection.publish(conversation_id, "generation.state", final_view)
            self.registry.finish(handle, status=status)
            self._voice_follows(conversation_id, ("finished", status), handle)
            from row_bot.application import approval_grants
            if status != "waiting_approval":
                approval_grants.end_turn(handle.conversation_id)
                from row_bot import activity_log
                activity_log.settle_pending(handle.conversation_id)
            if status == "completed":
                try:
                    client_queue.dispatch(self, handle.conversation_id, automatic=True)
                except Exception:
                    client_queue.pause_pending(self, handle.conversation_id)
            if handle.followups:
                from row_bot.application import conversation_followups
                conversation_followups.after_finish(self, handle, status)
            answered = self._answers_after_end.pop(handle.pass_id, None)
            if answered is not None:
                approval_id, payload, surface = answered
                try:
                    self._resolve_approval_locked(approval_id, payload, runtime_surface=surface)
                except ClientPlatformError as exc:  # Stopped or withdrawn meanwhile: the card says so.
                    _LOG.info("An approval answered while its turn ended did not go on: %s", exc.code)

    @staticmethod
    def _sent_files(conversation_id: str, references: list[str]) -> list[dict[str, Any]]:
        """The files sent with a message, checked: this chat's own, and within one upload's size."""
        from row_bot.application.attachments import inspect_attachment, UPLOAD_BATCH_BYTES
        if len(references) > 32:
            raise ClientPlatformError("payload_too_large")
        views: list[dict[str, Any]] = []
        for reference in references:
            if not str(reference).startswith(conversation_id + ":"):
                raise ClientPlatformError("action_denied")
            views.append(inspect_attachment(reference))
            if sum(int(view["size_bytes"]) for view in views) > UPLOAD_BATCH_BYTES:
                raise ClientPlatformError("payload_too_large")
        return views

    @staticmethod
    def _keep_read_messages(handle: Any) -> None:
        """A turn that ends as it reads a waiting message never saves the step that held it: the chat keeps it."""
        from row_bot import threads
        if not handle.read_messages:
            return
        with threads.checkpoint_mutation(handle.conversation_id):
            kept = {message.id for message in threads.get_latest_checkpoint_messages(handle.conversation_id)}
            lost = [message for message in handle.read_messages if message.id not in kept]
            if lost:
                threads.append_checkpoint_messages(handle.conversation_id, lost)
        handle.read_messages = []

    @staticmethod
    def _answered(handle: Any) -> bool:
        """The turn's own answer is already saved: only its wrap-up was cut short."""
        from row_bot import threads
        if not handle.segment_committed or handle.segment_id in handle.kept_segments:
            return False
        try:
            messages = threads.get_latest_checkpoint_messages(handle.conversation_id)
        except Exception:
            _LOG.warning("Whether %s was answered could not be read", handle.conversation_id, exc_info=True)
            return False
        last = messages[-1] if messages else None
        return getattr(last, "type", "") == "ai" and not getattr(last, "tool_calls", None)

    @staticmethod
    def _keep_shown_words(handle: Any, *, cut: bool) -> str:
        """A reply that ends early keeps the words the person already saw (B149, U125); returns its message id.

        The model's message is only saved when its step completes, so a stop or an error mid-answer left
        nothing but the live text this turn's cleanup discards. The current segment's text becomes the
        assistant's reply, marked; a segment whose message was already saved (a tool-calling step, or one that
        finished just before) is left as it is. A tool call it had begun is never part of that text.
        ``cut``: nobody pressed Stop, so Resume goes on from these words (``turn_context.CUT_REPLY_KEY``).
        Words the provider's own filter stopped stay on the screen only: sent back, they would be refused again.
        Those Claude took back stay nowhere (``agent._leave_declined_turn_out`` saved what stands for them).
        """
        from langchain_core.messages import AIMessage
        from row_bot import threads
        from row_bot.agent import turn_went_on_after
        from row_bot.application.live_content import read_text
        from row_bot.providers.stop_reason import FILTERED, WITHDRAWN
        from row_bot.turn_context import CUT_REPLY_KEY
        conversation_id = handle.conversation_id
        ended_by = str((handle.refusal or {}).get("code") or "")
        if not handle.segment_id or handle.segment_committed or ended_by == WITHDRAWN:
            return ""
        try:
            if admissions.deletion_state(conversation_id) != "active":
                return ""
            text = read_text(conversation_id, f"live:{handle.pass_id}:{handle.segment_id}").rstrip()
            if not text.strip():
                return ""
            messages = threads.get_latest_checkpoint_messages(conversation_id)
            last = messages[-1] if messages else None
            if getattr(last, "type", "") == "ai" and not turn_went_on_after(last, text):
                # Its step completed: the text is saved (with any tool calls).
                return ""
            # One Stop ends a message's turn; a turn cut short can be cut again, on Resume or by its backup.
            key = (f"row-bot:cut:{handle.pass_id}:{handle.segment_id}" if cut
                   else f"row-bot:stopped:{handle.submission_id or handle.pass_id}")
            identity = str(uuid.uuid5(uuid.NAMESPACE_URL, key))
            shown = text + (_CUT_MARKER if cut else _STOPPED_MARKER)
            if cut and ended_by == FILTERED:
                reply = AIMessage(id=identity, content="", additional_kwargs={"platform_public_content": shown})
            else:
                reply = AIMessage(id=identity, content=shown, additional_kwargs={CUT_REPLY_KEY: True} if cut else {})
            return identity if threads.append_checkpoint_messages(conversation_id, [reply]) else ""
        except Exception:
            _LOG.warning("The words shown so far could not be kept for %s", conversation_id, exc_info=True)
            return ""

    def _keep_words_before_takeover(self, conversation_id: str, handle: Any) -> None:
        """Another model finishes this turn: what the first one said stays above its answer (U125)."""
        identity = self._keep_shown_words(handle, cut=True)
        if not identity:
            return
        from row_bot.application.live_content import discard
        handle.segment_committed = True  # The next words are a reply of their own.
        handle.kept_segments.add(handle.segment_id)
        self._refresh_checkpoint(conversation_id, settled_as=f"assistant:checkpoint:{identity}",
                                 settle=(f"assistant:live:{handle.pass_id}:{handle.segment_id}", False))
        discard(conversation_id, f"live:{handle.pass_id}:{handle.segment_id}")

    @staticmethod
    def _answer_open_calls(conversation_id: str, status: str) -> None:
        """A turn that ended early leaves no call looking as if it still runs (B234)."""
        from row_bot import threads
        reason = ("Cancelled: stopped before it finished." if status == "stopped"
                  else "Error: the turn ended before it finished.")
        try:
            threads.answer_open_tool_calls(conversation_id, reason)
        except Exception:
            _LOG.warning("Unanswered tool calls could not be closed for %s", conversation_id, exc_info=True)

    @staticmethod
    def _put_back_first_answer(conversation_id: str) -> None:
        """The check of a finished job ended early: the answer it began from is the answer again."""
        from row_bot import threads
        try:
            threads.put_back_first_answer(conversation_id)
        except Exception:
            _LOG.warning("The answer from before the check could not be put back in %s", conversation_id, exc_info=True)

    def _metadata(self, conversation_id: str) -> dict:
        from row_bot import threads
        threads._ensure_thread_db()
        with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM thread_meta WHERE thread_id=?", (conversation_id,)).fetchone()
            if not row:
                raise ClientPlatformError("not_found")
            return dict(row)

    @staticmethod
    def _awaiting_approval(conversation_ids: list[str]) -> set[str]:
        """Conversations whose own turn is paused on a pending approval.

        A paused turn is quiesced, so it has no live generation state; the
        durable request is the only signal that the conversation needs you.
        A delegated agent's thread counts too: its turn waits the same way (B162).
        So does the conversation that started it: a helper never waits on an
        approval its chat doesn't show (B348).
        """
        if not conversation_ids:
            return set()
        from row_bot.tasks import _get_conn
        placeholders = ",".join("?" for _ in conversation_ids)
        try:
            with closing(_get_conn()) as conn:
                return {str(row[0]) for row in conn.execute(
                    "SELECT source_thread_id FROM approval_requests "
                    "WHERE resume_kind IN ('conversation','agent_run') AND status='pending' "
                    f"AND source_thread_id IN ({placeholders}) "
                    "UNION SELECT parent_thread_id FROM approval_requests "
                    "WHERE resume_kind='agent_run' AND status='pending' "
                    f"AND parent_thread_id IN ({placeholders})", [*conversation_ids, *conversation_ids])}
        except sqlite3.Error:
            return set()

    @staticmethod
    def _keep_going_runs(conversation_ids: list[str]) -> dict[str, dict]:
        """Each conversation's Keep going run that hasn't ended (5.6 K4): its status, whether it rests on a
        wait, when it started and its tokens. One whose newest run needs the person ("Needs you", blocked)
        marks the conversation as needing them (B315)."""
        if not conversation_ids:
            return {}
        from row_bot import waits
        from row_bot.tasks import _get_conn
        from row_bot.utils.times import utc_text
        placeholders = ",".join("?" for _ in conversation_ids)
        try:
            with closing(_get_conn()) as conn:
                newest: dict[str, tuple[str, str, int]] = {}
                for thread_id, status, created_at, tokens in conn.execute(
                        f"SELECT thread_id,status,created_at,tokens_used FROM thread_goals "
                        f"WHERE thread_id IN ({placeholders}) ORDER BY rowid", conversation_ids):
                    newest[str(thread_id)] = (str(status), str(created_at or ""), int(tokens or 0))
        except sqlite3.Error:
            return {}
        going = {thread_id for thread_id, (status, _, _) in newest.items() if status == "active"}
        resting = {str(wait["conversation_id"]) for wait in (waits.waiting() if going else [])
                   if wait.get("status") in {"waiting", "due"} and wait.get("kind") != "watch"}
        return {thread_id: {"status": status, "resting": thread_id in going & resting,
                            "started_at": utc_text(created_at), "tokens_used": max(0, tokens)}
                for thread_id, (status, created_at, tokens) in newest.items()
                if status in {"active", "waiting_approval", "blocked", "paused"}}

    def get_conversation(
        self, conversation_id: str, *, workflow_thread_ids: set[str] | None = None,
        parent_conversation_id: str | None = None,
        orchestration_activity: dict | None = None,
        awaiting_approval: bool | None = None,
        keep_going: dict | None = None,
        started_from: str | None = None,
        row: dict | None = None,
        resources: ResourceSnapshot | None = None,
        live_projects: set[str] | None = None,
        ended: str | None = None,
    ) -> dict:
        # A listing page passes each row's metadata and bindings, read for the whole page at once.
        row = row if row is not None else self._metadata(conversation_id)
        from row_bot import threads
        if resources is None:
            from row_bot.conversation_resources import list_bindings
            resources = list_bindings(conversation_id)
        if parent_conversation_id is None:
            from row_bot import agent_runs
            own_run = agent_runs.get_agent_run_for_thread(conversation_id)
            parent_conversation_id = str(own_run.get("parent_thread_id") or "") if own_run else ""
        if started_from is None:
            from row_bot.linked_conversations import started_from as linked_sources
            started_from = linked_sources([conversation_id]).get(conversation_id, "")
        if orchestration_activity is None:
            from row_bot.agent_orchestrator import get_thread_orchestration_activity
            orchestration_activity = get_thread_orchestration_activity([conversation_id]).get(conversation_id, {})
        if awaiting_approval is None:
            awaiting_approval = conversation_id in self._awaiting_approval([conversation_id])
        if keep_going is None:
            keep_going = self._keep_going_runs([conversation_id]).get(conversation_id, {})
        if awaiting_approval:
            # Nothing urgent is hidden: a paused approval needs the user.
            orchestration_activity = {"state": "attention", "phase": "waiting_approval"}
        else:
            if keep_going.get("status") == "blocked" and orchestration_activity.get("state") != "active":
                orchestration_activity = {"state": "attention", "phase": "goal_needs_you"}
        if ended is None:
            from row_bot.coordinated_chats import ended_early
            ended = ended_early([conversation_id]).get(conversation_id, "")
        from row_bot.application.conversation_writer import waiting_for_folder
        project = str(row.get("chat_project_id") or "")
        if project and live_projects is None:
            from row_bot.chat_projects import live_project_ids
            live_projects = live_project_ids()
        return {"id": conversation_id, "revision": str(row["client_revision"]),
                "title": row["name"], "pinned": bool(row["pinned_at"]),
                "incognito": bool(row.get("incognito")),
                "updated_at": str(row.get("updated_at") or ""),
                "parent_conversation_id": parent_conversation_id or None,
                "started_from": started_from or None,
                "forked_from": self._fork_origin(str(row.get("forked_from_id") or "")),
                # Its project (5.6); none while that project is deleted with Undo on offer.
                "project_id": project if project and project in (live_projects or set()) else None,
                "activity_state": orchestration_activity.get("state"),
                "activity_phase": str(orchestration_activity.get("phase") or "")[:64],
                "category": threads.classify_thread(
                    str(row.get("project_id") or ""), conversation_id,
                    workflow_tids=workflow_thread_ids,
                    thread_type=str(row.get("thread_type") or ""),
                    developer_workspace_id=str(row.get("developer_workspace_id") or ""),
                ),
                "generation_state": [h.view() for h in self.registry.active(conversation_id)],
                "resource_bindings": [asdict(binding) for binding in resources.bindings],
                "keep_going": keep_going or None,
                "last_turn": ended or None,
                "folder_wait": conversation_id in waiting_for_folder(),
                # Read for a chat that still has a new chat's name: lists leave the unused ones out.
                "unsent": row["name"] == "New conversation" and _holds_draft(conversation_id)}

    @staticmethod
    def _fork_origin(source_id: str) -> dict | None:
        """The conversation a fork was copied from, while it still exists: its id and name."""
        if not source_id:
            return None
        from row_bot import threads
        with closing(sqlite3.connect(threads.DB_PATH)) as conn:
            row = conn.execute("SELECT name FROM thread_meta WHERE thread_id=? AND COALESCE(deleted_at,'')=''",
                               (source_id,)).fetchone()
        return {"id": source_id, "title": str(row[0] or "Untitled")[:256]} if row else None

    def register_attachment(self, *, owner_id: str, idempotency_key: str, command_id: str,
                            client_session_id: str, conversation_id: str, name: str,
                            data: bytes, mime_type: str, validate: Callable[[], None] | None = None) -> dict:
        from row_bot.application.attachments import register_attachment, read_attachment
        self._metadata(conversation_id)
        command = {"command_id": command_id, "client_session_id": client_session_id,
                   "type": "attachment.register", "payload": {"name": name, "mime_type": mime_type,
                   "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}}
        with _COMMAND_LOCK:
            try:
                if validate:
                    validate()
                replay = admissions.claim_command(owner_id, idempotency_key, command, conversation_id)
                if replay:
                    metadata, _ = read_attachment(replay["attachment_ref"])
                    return metadata
                if validate:
                    validate()
                metadata = register_attachment(conversation_id, name, data, mime_type)
                admissions.complete_command(owner_id, idempotency_key,
                    {"command_id": command_id, "attachment_ref": metadata["attachment_ref"], "status": "completed"})
                return metadata
            except admissions.AdmissionError as exc:
                raise ClientPlatformError(str(exc)) from exc

    def list_conversations(self, limit: int = 50, cursor: str | None = None, group: str = "all",
                           project: str = "") -> dict:
        """A page of the person's chats, pinned then newest; ``project`` keeps one project's (``none``: no project's)."""
        from row_bot import threads
        threads._ensure_thread_db()
        limit = min(200, max(1, limit))
        if group not in _LIST_GROUPS:
            raise ClientPlatformError("invalid_command")
        workflow_thread_ids = threads.get_workflow_thread_ids()
        in_project = ("" if not project else
                      "AND chat_project_id NOT IN (SELECT id FROM chat_projects WHERE deleted_at='') " if project == "none"
                      else "AND chat_project_id=:project "
                      "AND :project IN (SELECT id FROM chat_projects WHERE deleted_at='') ")
        with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
            from row_bot.application.conversation_search import _library_revision
            from row_bot.chat_projects import projects_revision
            # A project deleted or restored changes which chats show it, though no chat's own row changed.
            revision = _library_revision(conn) + ":" + group + ":" + project + ":" + projects_revision(conn)
            after = None
            if cursor:
                try:
                    cut, after = json.loads(base64.urlsafe_b64decode(cursor))
                    if cut != revision or not isinstance(after, list) or len(after) != 3:
                        raise ValueError()
                except (ValueError, TypeError) as exc:
                    raise ClientPlatformError("cursor_expired") from exc
            pinned, recent, thread_id = after or (0, "", "")
            rows = conn.execute(
                "SELECT thread_id,CASE WHEN COALESCE(pinned_at,'')<>'' THEN 1 ELSE 0 END AS pinned,"
                "COALESCE(updated_at,'') AS recent FROM thread_meta "
                # Proactive Row-Bot's own preparation threads are never the person's conversations.
                + "WHERE COALESCE(deleted_at,'')='' AND COALESCE(thread_type,'')<>'proactive' AND ("
                + _LIST_GROUPS[group] + ") " + in_project
                + ("AND (CASE WHEN COALESCE(pinned_at,'')<>'' THEN 1 ELSE 0 END,COALESCE(updated_at,''),thread_id)"
                   "<(:pinned,:recent,:thread_id) " if after else "")
                + "ORDER BY pinned DESC,recent DESC,thread_id DESC LIMIT :limit",
                {"pinned": pinned, "recent": recent, "thread_id": thread_id, "limit": limit + 1,
                 "workflows": json.dumps(sorted(workflow_thread_ids)), "project": project},
            ).fetchall()
        more = len(rows) > limit
        selected = rows[:limit]
        from row_bot import agent_runs
        agent_runs.ensure_agent_run_schema()
        parent_ids: dict[str, str] = {}
        if selected:
            with closing(agent_runs._get_conn()) as runs_conn:
                placeholders = ",".join("?" for _ in selected)
                for child_id, parent_id in runs_conn.execute(
                    f"SELECT thread_id,parent_thread_id FROM agent_runs WHERE kind='subagent' AND thread_id IN ({placeholders}) ORDER BY updated_at DESC,created_at DESC",
                    [row[0] for row in selected],
                ):
                    parent_ids.setdefault(str(child_id), str(parent_id))
        from row_bot.agent_orchestrator import get_thread_orchestration_activity
        activity = get_thread_orchestration_activity([row[0] for row in selected]) if selected else {}
        awaiting = self._awaiting_approval([row[0] for row in selected])
        runs = self._keep_going_runs([row[0] for row in selected])
        from row_bot.linked_conversations import started_from as linked_sources
        sources = linked_sources([row[0] for row in selected])
        from row_bot.coordinated_chats import ended_early
        ended = ended_early([row[0] for row in selected])
        # The page's metadata and bindings in two reads, not two connections per conversation.
        metadata: dict[str, dict] = {}
        if selected:
            with closing(sqlite3.connect(threads.DB_PATH)) as conn:
                conn.row_factory = sqlite3.Row
                metadata = {str(meta["thread_id"]): dict(meta) for meta in conn.execute(
                    f"SELECT * FROM thread_meta WHERE thread_id IN ({','.join('?' for _ in selected)})",
                    [row[0] for row in selected])}
        from row_bot.conversation_resources import list_bindings_many
        from row_bot.chat_projects import live_project_ids
        bindings = list_bindings_many(list(metadata))
        live_projects = live_project_ids() if any(meta.get("chat_project_id") for meta in metadata.values()) else set()
        items = []
        for row in selected:
            # One deleted while the page was read (a workflow's conversation goes with its workflow)
            # is left out, never the whole list.
            if row[0] not in metadata or row[0] not in bindings:
                continue
            items.append(self.get_conversation(row[0], workflow_thread_ids=workflow_thread_ids,
                         parent_conversation_id=parent_ids.get(row[0], ""),
                         orchestration_activity=activity.get(row[0], {}),
                         awaiting_approval=row[0] in awaiting, keep_going=runs.get(row[0], {}),
                         started_from=sources.get(row[0], ""), row=metadata[row[0]],
                         resources=bindings[row[0]], live_projects=live_projects,
                         ended=ended.get(row[0], "")))
        return {"items": items, "has_more": more,
                "next_cursor": base64.urlsafe_b64encode(json.dumps([revision, [selected[-1][1], selected[-1][2], selected[-1][0]]]).encode()).decode() if more else None}

    def _refresh_checkpoint(self, conversation_id: str, *, settle: tuple[str, bool] | None = None,
                            settled_as: str = "", reread: bool = False) -> None:
        """Read the saved messages in; with *settle* (a live row, adopted or not), retire that live row in the
        same step, so no read shows the saved answer and its live row together; *settled_as* is the saved row
        that takes its place (and its key). *reread*: read them in again
        though they're unchanged (what's shown beside them, a run's outcome, changed)."""
        from row_bot import threads
        from row_bot.runtime.checkpoint_reader import open_checkpoint
        with threads.checkpoint_mutation(conversation_id):
            threads.migrate_checkpoint_message_ids(conversation_id)
            with open_checkpoint(conversation_id) as reader:
                if reader and (reread or reader.revision != self.projection.snapshot(conversation_id)["checkpoint_revision"]):
                    records = list(reader.records(start=-100))
                    rows = with_run_failures(conversation_id,
                                             [row for _, row in project_checkpoint_records(reader, records)])
                    live = self.projection.live_messages(conversation_id)
                    saved = live & {row["id"] for row in rows}
                    if live - saved:  # Not saved yet, or further up the chat than these rows.
                        saved = live & {f"user:submission:{record['message_id']}" for _, record in reader.records()}
                    self.projection.install_rows(conversation_id, reader.revision, rows, settle=settle,
                                                 settled_as=settled_as, replace=reread, saved=saved)
                    return
        if settle is not None:
            self.projection.settle_live(conversation_id, settle[0], adopted=settle[1], settled_as=settled_as)

    def _read_in_step(self, conversation_id: str, handle: Any, call_id: str, kind: str) -> None:
        """A step's saved row read in before the step is shown, so it and its media are drawn in the place they
        stay. The message that calls a tool is saved before the tool runs, but it reached the chat only on a
        later read: the step and its pictures were drawn in the live answer, then drawn anew in their saved row.
        Once at the step's call and once at its result at most (the call can come before its save is written),
        and only while this chat lacks the row. A read that fails is logged; the step is shown as before.

        Reading the saved tail takes tens of milliseconds in a long chat, so it runs outside the command lock
        every chat's commands share; only putting its rows in the chat takes that lock, as every other change
        to the chat does, and only while what was read is still the newest save that isn't in yet."""
        tried = handle.__dict__.setdefault("step_reads", {}).setdefault(call_id, set())
        if kind in tried:
            return
        tried.add(kind)
        try:
            read = self._read_tail(conversation_id)
            if read is not None:
                with _COMMAND_LOCK:
                    self._install_tail(conversation_id, *read)
        except Exception:  # noqa: BLE001 - never stop the turn's stream for this
            _LOG.warning("Couldn't read a step's saved row in before showing it", exc_info=True)

    def _read_tail(self, conversation_id: str) -> tuple[str, list[dict], set[str]] | None:
        """The newest save's last rows, and the row ids it holds that may retire live rows (those rows', and the
        whole chat's messages from the person when a live one is further up); None when it is already in."""
        from row_bot import threads
        from row_bot.runtime.checkpoint_reader import open_checkpoint
        with threads.checkpoint_mutation(conversation_id):
            threads.migrate_checkpoint_message_ids(conversation_id)
            with open_checkpoint(conversation_id) as reader:
                if not reader or reader.revision == self.projection.snapshot(conversation_id)["checkpoint_revision"]:
                    return None
                records = list(reader.records(start=-100))
                rows = with_run_failures(conversation_id,
                                         [row for _, row in project_checkpoint_records(reader, records)])
                saved = {row["id"] for row in rows}
                if self.projection.live_messages(conversation_id) - saved:
                    saved |= {f"user:submission:{record['message_id']}" for _, record in reader.records()}
                return reader.revision, rows, saved

    def _install_tail(self, conversation_id: str, revision: str, rows: list[dict], saved: set[str]) -> None:
        """Put a read tail in the chat (the caller holds the command lock), unless the chat moved on meanwhile:
        a newer save (its own refresh brings it in) or this one, already in."""
        from row_bot import threads
        with threads.checkpoint_mutation(conversation_id):
            if (revision != threads.get_latest_checkpoint_revision(conversation_id)
                    or revision == self.projection.snapshot(conversation_id)["checkpoint_revision"]):
                return
            self.projection.install_rows(conversation_id, revision, rows,
                                         saved=self.projection.live_messages(conversation_id) & saved)

    def conversation_changed(self, conversation_id: str, *, reread: bool = False) -> None:
        """A conversation was written outside its own turns (a delegated
        agent's approval notice in its parent, the agent's paused turn), or a
        workflow run in it ended (*reread*): pages showing it re-read it (B186).
        Best effort, off the writer's thread."""

        def publish() -> None:
            try:
                with _COMMAND_LOCK:
                    before = self.projection.snapshot(conversation_id)["projection_revision"]
                    self._refresh_checkpoint(conversation_id, reread=reread)
                    current = self.projection.snapshot(conversation_id)
                    if current["projection_revision"] == before:
                        self.projection.publish(conversation_id, "transcript.checkpoint",
                                                {"checkpoint_revision": current["checkpoint_revision"]})
            except Exception:
                _LOG.debug("Could not publish an outside change to %s", conversation_id, exc_info=True)

        run_in_background(publish, name="conversation-changed")

    def _paused_approval_generation(self, conversation_id: str) -> dict | None:
        """The paused turn of a conversation whose approval is still pending.

        The live generation state is in memory only, so after a restart a
        pending approval had nothing to show it and the turn could neither be
        approved nor resumed. The durable request restores the waiting state.
        A delegated agent's paused turn is never live in this projection, so
        its thread shows the card from the request too (B162).
        """
        from row_bot.tasks import _get_conn
        try:
            with closing(_get_conn()) as conn:
                row = conn.execute(
                    "SELECT id, approval_payload_json FROM approval_requests "
                    "WHERE source_thread_id=? AND resume_kind IN ('conversation','agent_run') "
                    "AND status='pending' ORDER BY requested_at DESC LIMIT 1",
                    (conversation_id,)).fetchone()
        except sqlite3.Error:
            return None
        if row is None:
            return None
        approval_id = str(row["id"])
        try:
            context = json.loads(str(row["approval_payload_json"] or "{}"))
        except (TypeError, ValueError):
            context = {}
        pass_id = str(context.get("pass_id") or "") if isinstance(context, dict) else ""
        restored = f"approval:{approval_id}"
        return {"execution_id": restored, "conversation_id": conversation_id,
                "generation_id": restored, "pass_id": pass_id or restored,
                "segment_id": None, "status": "waiting_approval", "revision": "0",
                "cancel_requested": False, "quiesced": True, "cleanup_complete": True,
                "external_outcome": "not_applicable", "approval_id": approval_id,
                "can_stop": False}

    @staticmethod
    def _interrupted_generation(conversation_id: str) -> dict | None:
        """The conversation's last turn, when it ended interrupted (it failed, or Row-Bot closed while it ran).

        Its live state is in memory only, so after a restart the chat showed neither that it stopped nor Resume
        (D6); the turn's own record restores both. Resume reads the saved conversation, not that state.
        """
        try:
            with admissions.reading() as conn:
                row = conn.execute(
                    "SELECT pass_id, generation_id, state, failure_reason, withdrawn FROM generation_passes "
                    "WHERE conversation_id=? AND "
                    "state IN ('terminal','interrupted') ORDER BY admission_sequence DESC LIMIT 1",
                    (conversation_id,)).fetchone()
        except sqlite3.Error:
            return None
        if row is None or row["state"] != "interrupted":
            return None
        return {"execution_id": f"pass:{row['pass_id']}", "conversation_id": conversation_id,
                "generation_id": str(row["generation_id"]), "pass_id": str(row["pass_id"]), "segment_id": None,
                "status": "interrupted", "revision": "0", "cancel_requested": False, "quiesced": True,
                "cleanup_complete": True, "external_outcome": "not_applicable", "approval_id": None,
                "can_stop": False, **({"withdrawn": True} if row["withdrawn"] else {}),
                **({"failure_reason": str(row["failure_reason"])} if row["failure_reason"] else {})}

    def snapshot(self, conversation_id: str) -> dict:
        from row_bot.application.live_content import references
        with _COMMAND_LOCK:
            self._metadata(conversation_id)
            self._refresh_checkpoint(conversation_id)
            snapshot = self.projection.snapshot(conversation_id)
            if snapshot.get("generation") is None and not self.registry.active(conversation_id):
                snapshot["generation"] = (self._paused_approval_generation(conversation_id)
                                          or self._interrupted_generation(conversation_id))
            present = {row["id"] for row in snapshot["rows"]}
            # Only live rows the projection dropped to stay within its bound come back from their live text. A
            # live row retired as the twin of its saved answer never does: it came back as an empty "Paged
            # content" row that stayed after its text was thrown away (B401).
            evicted = self.projection.evicted_live_rows(conversation_id)
            for reference in references(conversation_id)[-100:]:
                row_id = "assistant:" + reference
                if row_id not in present and row_id in evicted:
                    row = {"id": row_id, "role": "assistant", "blocks": [],
                           "content_status": "lazy", "content_ref": reference,
                           "render_revision": snapshot["projection_revision"]}
                    snapshot["rows"].append(row)
                    while len(json.dumps(snapshot["rows"], ensure_ascii=False).encode()) > self.projection.MAX_CONTENT_BYTES:
                        snapshot["rows"].pop(0)
            snapshot["rows"] = without_saved_steps(snapshot["rows"])
            return snapshot

    def transcript(self, conversation_id: str, limit: int = 100, cursor: str | None = None) -> dict:
        snap = self.snapshot(conversation_id)
        from row_bot.runtime.checkpoint_reader import open_checkpoint
        offset = 0
        if cursor:
            try:
                pinned, offset = json.loads(base64.urlsafe_b64decode(cursor.encode()))
                offset = int(offset)
                if pinned != snap["checkpoint_revision"] or offset < 0:
                    raise ValueError()
            except Exception as exc:
                raise ClientPlatformError("cursor_expired") from exc
        bounded = []
        size = 0
        more, end = False, offset
        with open_checkpoint(conversation_id, snap["checkpoint_revision"]) as reader:
            if reader:
                records = list(reader.records(start=max(0, offset - 256)))
                projected = project_checkpoint_records(reader, records)
                rows = with_run_failures(conversation_id, [row for _, row in projected])
                for (index, _), row in zip(projected, rows):
                    if index < offset:
                        continue
                    encoded_size = len(json.dumps(row, ensure_ascii=False).encode())
                    if len(bounded) >= min(100, max(1, limit)) or (bounded and size + encoded_size > 256 * 1024):
                        more = True
                        break
                    bounded.append(row)
                    size += encoded_size
                    end = index + 1
        return {**{k: v for k, v in snap.items() if k != "rows"}, "rows": bounded,
                "has_more": more, "previous_cursor": None,
                "next_cursor": base64.urlsafe_b64encode(json.dumps([snap["checkpoint_revision"], end]).encode()).decode() if more else None}

    def lazy_content(self, conversation_id: str, message_id: str, limit_bytes: int = 65536,
                     cursor: str | None = None) -> dict:
        """Read exact public content from a checkpoint pinned by an opaque cursor."""
        self._metadata(conversation_id)
        if message_id.startswith("live:"):
            from row_bot.application.live_content import read_page
            return read_page(conversation_id, message_id, limit_bytes=limit_bytes, cursor=cursor)
        from row_bot.runtime.checkpoint_reader import open_checkpoint
        with open_checkpoint(conversation_id) as reader:
            if reader is None:
                raise ClientPlatformError("not_found")
            revision, offset = reader.revision, 0
            if cursor:
                try:
                    pinned, identity, offset = json.loads(base64.urlsafe_b64decode(cursor))
                    if pinned != revision or identity != message_id or not isinstance(offset, int) or offset < 0:
                        raise ValueError()
                except Exception as exc:
                    raise ClientPlatformError("cursor_expired") from exc
            native_id = message_id.removesuffix(":tool_calls")
            matches = [record for _, record in reader.records() if record["message_id"] == native_id]
            if len(matches) != 1:
                raise ClientPlatformError("not_found")
            limit_bytes = min(65536, max(1, limit_bytes))
            selected, position, more = bytearray(), 0, False
            chunks = reader.tool_ids_chunks(matches[0]) if message_id.endswith(":tool_calls") else reader.content_chunks(matches[0])
            for chunk in chunks:
                end = position + len(chunk)
                if end > offset:
                    available = chunk[max(0, offset - position):]
                    take = min(limit_bytes - len(selected), len(available))
                    selected.extend(available[:take])
                    if take < len(available):
                        more = True
                        break
                position = end
        next_cursor = base64.urlsafe_b64encode(json.dumps([revision, message_id, offset + len(selected)]).encode()).decode() if more else None
        return {"conversation_id": conversation_id, "content_ref": message_id,
                "checkpoint_revision": revision, "encoding": "base64", "media_type": "application/json",
                "data": base64.b64encode(selected).decode(), "has_more": more, "next_cursor": next_cursor}

    def events_since(self, conversation_id: str, cursor: str | None = None) -> dict:
        self._metadata(conversation_id)
        return self.projection.events_since(conversation_id, cursor)

    def receipt(self, owner_id: str, command_id: str) -> dict:
        result = admissions.receipt(owner_id, command_id, include_type=True)
        if result is None:
            raise ClientPlatformError("not_found")
        if (result["status"] == "admitting" and result["_command_type"] in admissions.SENDS
                and command_id not in _SENDING):
            result = _settled_send(owner_id, command_id) or result
        command_type = result.pop("_command_type", None)
        target = result.pop("_target", None)
        if result["status"] == "rejected" and command_type in admissions.SENDS:
            # A page takes an answer only for the chat it asked about: without this every refusal read back
            # from a check stayed "couldn't confirm", and the chat took no more messages.
            result.setdefault("conversation_id", target)
        if command_type == "conversation.create" and result.get("status") == "admitting" and result.get("conversation_id"):
            from row_bot import threads
            conversation = result["conversation_id"]
            if threads._thread_exists(conversation) and not threads._thread_write_blocked(conversation):
                return {**result, "status": "completed", "revision": str(self._metadata(conversation)["client_revision"])}
        from row_bot.application.workspace_setup import reconcile_setup_receipt
        # Every owner's private proof ("_..."), not a list each new owner must remember to join.
        return {key: value for key, value in reconcile_setup_receipt(result).items()
                if not key.startswith("_") and key != "draft_workspace"}

    def execute(self, *, owner_id: str, idempotency_key: str, command: dict, target: str,
                validate: Callable[[], None] | None = None, authorized_folder: Any = None,
                validate_approval: Callable[..., None] | None = None,
                resolve_upload: Callable[[str], bytes] | None = None,
                frozen_context: dict | None = None,
                runtime_surface: str = "normal_chat",
                editor: dict[str, str] | None = None) -> dict:
        """Run one client command. ``editor``: a message an editor sent (``row-bot mcp``), never from a route."""
        if (frozen_context is not None or editor is not None) and command["type"] != "conversation.submit":
            raise ClientPlatformError("invalid_command")
        if command["type"] in {"artifact.design.control", "artifact.asset.upload", "artifact.preset.mutate", "artifact.document.import", "artifact.notes.generate"}:
            from row_bot.application.artifact_design_commands import execute_artifact_design_command
            return execute_artifact_design_command(self, command, target, owner_id=owner_id, key=idempotency_key,
                validate=validate or (lambda: None), resolve_upload=resolve_upload, validate_confirmation=validate_approval)
        if command["type"] in {"task.run", "task.stop"}:
            if target != "tasks":
                raise ClientPlatformError("invalid_command")
            from row_bot.application.task_run_commands import execute_task_run_command
            return execute_task_run_command(owner_id=owner_id, key=idempotency_key, command=command,
                                            validate=validate or (lambda: None))
        if command["type"] == "artifact.export":
            from row_bot.application.artifact_exports import execute_export
            return execute_export(self, command, target, owner_id=owner_id, key=idempotency_key,
                                  validate=validate or (lambda: None))
        if command["type"] == "artifact.share":
            from row_bot.application.artifact_sharing import execute_sharing
            return execute_sharing(self, command, target, owner_id=owner_id, key=idempotency_key,
                                   validate=validate or (lambda: None))
        if command["type"] in {"workspace.process.start", "workspace.process.stop", "workspace.process.recover"}:
            from row_bot.application.workspace_process_commands import execute_workspace_process_command
            return execute_workspace_process_command(self, command, target, owner_id=owner_id,
                key=idempotency_key, validate=validate or (lambda: None), validate_approval=validate_approval)
        with _COMMAND_LOCK:
            if command["type"] == "workspace.edit":
                from row_bot.application.workspace_edit_commands import execute_workspace_edit
                return execute_workspace_edit(self, command, target, owner_id=owner_id, key=idempotency_key,
                                              validate=validate or (lambda: None))
            if command["type"] in {"task.create", "task.update", "task.delete", "task.duplicate", "task.delivery.update", "task.settings.update", "task.webhook.rotate"}:
                if target != "tasks":
                    raise ClientPlatformError("invalid_command")
                from row_bot.application.task_commands import execute_task_command
                return execute_task_command(owner_id=owner_id, key=idempotency_key,
                                            command=command, validate=validate or (lambda: None))
            claimed = False
            sending = str(command["command_id"]) if command["type"] in admissions.SENDS else ""
            try:
                if validate:
                    validate()
                if sending:
                    _SENDING.add(sending)
                # What a later look for it in the saved chat needs, if this request never gets to say.
                submission = command["payload"].get("submission_id") or command["payload"].get("steering_id")
                replay = admissions.claim_command(owner_id, idempotency_key, command, target,
                    initial_result={"_submission_id": str(submission)} if sending and submission else None)
                if replay is not None:
                    return {key: value for key, value in replay.items() if key not in _SETUP_PRIVATE}
                claimed = True
                if validate:
                    validate()
                if command["type"] in {"resource.setup", "resource.continue"}:
                    from row_bot.application.workspace_setup import setup
                    result = setup(self, command, target, owner_id=owner_id, key=idempotency_key,
                                   authorized_folder=authorized_folder, validate=validate)
                elif command["type"] == "resource.forget":
                    from row_bot.application.workspace_setup import forget_saved_resource
                    result = forget_saved_resource(command, target, validate=validate)
                elif command["type"] == "artifact.edit":
                    from row_bot.application.artifact_controls import edit_artifact
                    result = edit_artifact(self, command, target, validate=validate)
                else:
                    if command["type"] == "conversation.create":
                        conversation = str(uuid.uuid5(uuid.UUID(str(command["command_id"])), "conversation"))
                        admissions.command_progress(owner_id, idempotency_key, {
                            "command_id": command["command_id"], "conversation_id": conversation, "status": "admitting",
                        })
                    result = self._execute(
                        command,
                        target,
                        runtime_surface=runtime_surface,
                        **({"frozen_context": frozen_context} if frozen_context is not None else {}),
                        **({"editor": editor} if editor is not None else {}),
                    )
                result["command_id"] = command["command_id"]
                admissions.complete_command(owner_id, idempotency_key, result)
                return {key: value for key, value in result.items() if key not in _SETUP_PRIVATE}
            except admissions.AdmissionError as exc:
                if str(exc) == "operation_uncertain" and command["type"] == "conversation.create":
                    recovered = self.receipt(owner_id, command["command_id"])
                    if recovered.get("status") == "completed":
                        return recovered
                if claimed:
                    admissions.reject_command(owner_id, idempotency_key, str(exc), exc.current_revision)
                raise ClientPlatformError(str(exc), exc.current_revision) from exc
            except ClientPlatformError as exc:
                if claimed and exc.code != "checkpoint_unavailable":
                    admissions.reject_command(owner_id, idempotency_key, exc.code, exc.current_revision,
                                              wrote_nothing=isinstance(exc, MovedOn))
                elif claimed and sending:
                    return _sent_or_refused(owner_id, sending, exc)
                raise
            except Exception as exc:
                if claimed and sending:
                    return _sent_or_refused(owner_id, sending, exc)
                raise
            finally:
                _SENDING.discard(sending)

    def _execute(
        self,
        command: dict,
        target: str,
        *,
        frozen_context: dict | None = None,
        runtime_surface: str = "normal_chat",
        editor: dict[str, str] | None = None,
    ) -> dict:
        from row_bot import threads
        payload = command.get("payload") or {}
        kind = command["type"]
        if kind == "conversation.create":
            conversation_id = str(uuid.uuid5(uuid.UUID(str(command["command_id"])), "conversation"))
            profile_id = str(payload.get("agent_profile_id") or "")
            profile = None
            if profile_id:
                from row_bot.agent_profiles import AgentProfileError, require_agent_profile

                try:
                    profile = require_agent_profile(profile_id, enabled_only=True)
                except AgentProfileError as exc:
                    raise ClientPlatformError("invalid_command") from exc
            project_id = str(payload.get("project_id") or "")
            from row_bot.application.chat_project_commands import NewChatDefaults, bind_default_folder, new_chat_defaults
            starts = NewChatDefaults()
            if project_id:
                from row_bot.chat_projects import ChatProjectError, require_open_project
                try:
                    require_open_project(project_id)
                except ChatProjectError as exc:
                    raise ClientPlatformError(exc.code) from exc
                # A new chat in a project starts with its defaults (5.6 P3); an agent the person picked wins.
                starts = new_chat_defaults(project_id)
                profile = profile or starts.profile
            coordinator = bool(payload.get("coordinator"))
            if coordinator:
                from row_bot.chat_projects import ChatProjectError, get_project
                project = get_project(project_id) if project_id else None
                if project is None:
                    raise ClientPlatformError("invalid_command")
                if project["coordinator_id"]:  # One per project: pressed again, it opens.
                    return {"conversation_id": project["coordinator_id"],
                            "revision": str(threads.get_thread_composer_context(
                                project["coordinator_id"])["client_revision"]), "status": "completed"}
                payload = {**payload, "title": f"{project['name']} coordinator"}
            threads.create_thread(
                str(payload.get("title") or "New conversation"),
                thread_id=conversation_id,
                agent_profile_id=str(profile["id"]) if profile else "",
                agent_profile_slug=str(profile["slug"]) if profile else "",
                incognito=bool(payload.get("incognito")),
                chat_project_id=project_id,
                model_override=starts.model_ref,
                approval_mode=starts.approval_mode,
                # A coordinator keeps its role's name: its first message never renames it (P9).
                **({"name_source": threads.THREAD_NAME_SOURCE_MANUAL} if coordinator else {}),
            )
            bind_default_folder(conversation_id, starts.workspace_id)
            if coordinator:
                from row_bot.chat_projects import make_coordinator
                try:
                    made = make_coordinator(project_id, conversation_id)
                except ChatProjectError as exc:
                    raise ClientPlatformError(exc.code) from exc
                if made != conversation_id:  # Another window made one a moment ago: this chat is a plain one.
                    _LOG.info("Project %s already had coordinator %s", project_id, made)
            if profile:
                skills = profile.get("skill_policy_json") or {}
                raw_skills = skills.get("skills_override") if isinstance(skills, dict) else None
                selected = (
                    list(dict.fromkeys(
                        item.strip() for item in raw_skills
                        if isinstance(item, str) and item.strip()
                    ))
                    if isinstance(raw_skills, list) else []
                )
                threads.set_thread_skills_override(conversation_id, selected or None)
            revision = (
                threads.get_thread_composer_context(conversation_id)["client_revision"]
                if profile or project_id else 0
            )
            return {"conversation_id": conversation_id, "revision": str(revision), "status": "completed"}
        if kind == "approval.resolve":
            approval = self.get_approval(target)
            if str(command.get("expected_revision")) != approval["revision"]:
                raise ClientPlatformError("revision_conflict", approval["revision"])
            return self._resolve_approval(target, payload, runtime_surface=runtime_surface)
        if kind == "conversation.restore":
            # Undo of a held delete (B343); once it has been removed, it is too late.
            from row_bot.thread_cleanup import restore_held_thread
            if not restore_held_thread(target):
                raise ClientPlatformError("restore_expired")
            return {"conversation_id": target, "status": "completed"}
        row = self._metadata(target)
        expected = command.get("expected_revision")
        if expected is None or str(expected) != str(row["client_revision"]):
            raise MovedOn("revision_conflict", str(row["client_revision"]))
        if kind == "resource.discard":
            from row_bot.application.conversation_resource_commands import discard
            return discard(self, target, str(payload["binding_id"]), expected_revision=str(expected))
        if kind == "resource.rename":
            from row_bot.application.conversation_resource_commands import rename
            return rename(self, target, str(payload["binding_id"]), str(payload["name"]))
        if kind == "resource.delete":
            from row_bot.application.conversation_resource_commands import delete_design
            return delete_design(self, target, str(payload["binding_id"]),
                                 expected_resource_revision=str(payload["expected_resource_revision"]))
        if kind in {"agent.stop", "agent.message", "agent.start", "agent.resume", "agent.dismiss"}:
            from row_bot.application import delegated_activity
            if kind == "agent.stop":
                delegated_activity.stop_run(self, target, str(payload["run_id"]))
            elif kind == "agent.message":
                delegated_activity.message_run(self, target, str(payload["run_id"]), str(payload["text"]),
                                               str(payload["message_id"]))
            elif kind == "agent.resume":
                delegated_activity.resume_work(self, target)
            elif kind == "agent.dismiss":
                delegated_activity.dismiss_work(self, target)
            else:
                delegated_activity.start_run(self, target, str(payload["text"]))
            return {"conversation_id": target, "revision": str(row["client_revision"]), "status": "completed"}
        if kind == "conversation.link.continue":
            # The person's Continue: this conversation reads what waits for it since before Row-Bot closed.
            from row_bot.linked_conversations import go_on
            go_on(target)
            return {"conversation_id": target, "revision": str(row["client_revision"]), "status": "accepted"}
        if kind in {"conversation.link.start", "conversation.link.dismiss"}:
            # The person's Start or Not now on a proposed conversation (5.3.1 C).
            from row_bot import linked_conversations as linked
            act = linked.start_proposal if kind.endswith("start") else linked.dismiss_proposal
            try:
                card = act(str(payload["link_id"]), source_id=target)
            except linked.LinkError as exc:
                raise ClientPlatformError("not_found") from exc
            return {"conversation_id": target, "revision": str(row["client_revision"]), "status": "completed",
                    "linked_conversation_id": card["conversation_id"]}
        if kind == "media.save":
            from row_bot.application.conversation_media_copy import save_output
            try:
                name = save_output(target, str(payload["media_ref"]))
            except ValueError as exc:
                raise ClientPlatformError(str(exc)) from exc
            return {"conversation_id": target, "revision": str(row["client_revision"]),
                    "saved_name": name, "status": "completed"}
        if kind == "conversation.fork":
            # Edit and resend, Fork from here (B5): a new conversation; this one is only read.
            if self.registry.active(target):
                raise ClientPlatformError("generation_active")
            try:
                fork = threads.fork_conversation(
                    target, at_message_id=str(payload["at_message_id"]), include_message=payload["mode"] == "fork",
                    thread_id=str(uuid.uuid5(uuid.UUID(str(command["command_id"])), "fork")))
            except threads.ForkError as exc:
                raise ClientPlatformError(exc.code) from exc
            return {"conversation_id": target, "revision": str(row["client_revision"]), "status": "completed",
                    "forked_conversation_id": fork.conversation_id,
                    "draft_attachments": list(fork.draft_attachments)}
        if kind == "conversation.incognito":
            incognito = bool(payload.get("incognito"))
            if bool(row.get("incognito")) == incognito:
                return {"conversation_id": target, "revision": str(row["client_revision"]), "status": "completed"}
            if not incognito and self.registry.active(target):
                # The reply under way answers what was said incognito: it ends first (N11).
                raise ClientPlatformError("generation_active")
            threads.set_thread_incognito(target, incognito)
            revision = str(self._metadata(target)["client_revision"])
            self.projection.publish(target, "resource.changed", {"revision": revision})
            return {"conversation_id": target, "revision": revision, "status": "completed"}
        if kind in {"conversation.rename", "conversation.pin"}:
            with closing(threads.open_to_write()) as conn, conn:
                if kind.endswith("rename"):
                    field, value = "name", str(payload.get("title") or "").strip()[:120]
                    if not value:
                        raise ClientPlatformError("invalid_command")
                else:
                    field, value = "pinned_at", datetime.now(timezone.utc).isoformat() if payload.get("pinned") else ""
                changed = conn.execute(f"UPDATE thread_meta SET {field}=?,client_revision=client_revision+1 WHERE thread_id=? AND client_revision=?",
                                       (value, target, row["client_revision"])).rowcount
                if not changed:
                    raise ClientPlatformError("revision_conflict")
                if kind.endswith("rename"):
                    conn.execute("UPDATE thread_meta SET name_source='manual' WHERE thread_id=?", (target,))
            _publish_live("conversations")
            return {"conversation_id": target, "revision": str(row["client_revision"] + 1), "status": "completed"}
        if kind == "conversation.controls":
            if self.registry.active(target) and not self._only_the_level_changes(target, row, payload):
                raise ClientPlatformError("generation_active")
            from row_bot.providers.selection import parse_model_ref
            selection = payload.get("model_selection")
            model = selection["model_ref"] if selection else str(row.get("model_override") or "")
            if selection and (parse_model_ref(model) or (None,))[0] != selection["provider_id"]:
                raise ClientPlatformError("model_selection_mismatch")
            from row_bot.agent_profiles import require_agent_profile
            profile = require_agent_profile(payload["profile_id"], enabled_only=True) if payload.get("profile_id") else None
            from row_bot import full_autonomy
            from row_bot.application.workspace_setup import conversation_controls
            from row_bot.approval_policy import normalize_approval_mode
            level = payload["approval_mode"]
            if level == conversation_controls(target, row)["approval_mode"]:
                # The level as the chat shows it, sent with another change: what the person chose for the chat stays,
                # so it counts again once an agent with a stricter level of its own is gone.
                level = full_autonomy.cap_for_conversation(target, normalize_approval_mode(row.get("approval_mode")))
            if level == "full" and normalize_approval_mode(row.get("approval_mode")) != "full":
                # Only for the person's own chats, and after its one-time dialog on this install.
                if full_autonomy.is_shared_conversation(target):
                    raise ClientPlatformError("full_autonomy_shared_conversation")
                if full_autonomy.reached_from_editor(target):
                    raise ClientPlatformError("full_autonomy_editor_conversation")
                try:
                    full_autonomy.require_choice("full", confirmed=bool(payload.get("confirm_full_autonomy")))
                except full_autonomy.FullAutonomyError as exc:
                    raise ClientPlatformError(exc.code) from exc
            from row_bot.application.reasoning_controls import validated_control, merged_selection
            reasoning_control = payload.get("reasoning")
            reasoning_selection = validated_control(model, reasoning_control) if reasoning_control is not None else None
            with closing(threads.open_to_write()) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                current = conn.execute("SELECT reasoning_selections_json FROM thread_meta WHERE thread_id=?", (target,)).fetchone()
                reasoning_json = current[0] if current else ""
                if reasoning_selection is not None:
                    reasoning_json = merged_selection(reasoning_json, model, reasoning_selection)
                changed = conn.execute(
                    "UPDATE thread_meta SET model_override=?,approval_mode=?,agent_profile_id=?,agent_profile_slug=?,"
                    "client_runtime_mode=?,reasoning_selections_json=?,client_revision=client_revision+1 WHERE thread_id=? AND client_revision=?",
                    (model, level, profile["id"] if profile else "", profile["slug"] if profile else "",
                     payload["runtime_mode"], reasoning_json, target, row["client_revision"]),
                ).rowcount
                if not changed:
                    raise ClientPlatformError("revision_conflict")
            if normalize_approval_mode(level) != normalize_approval_mode(row.get("approval_mode")):
                # The person's choice: what works in this chat now uses it from its next action (turn_approval), the
                # activity log says when, and new conversations start there.
                from row_bot import activity_log, turn_approval
                turn_approval.person_chose(target, level)
                activity_log.level_changed(target, row.get("approval_mode"), level)
                full_autonomy.remember_level(level)
            if reasoning_selection is not None:
                from row_bot.providers.reasoning import clear_reasoning_suppression, remember_reasoning_choice
                clear_reasoning_suppression(target, model)
                # The person's choice: new chats with this model start there.
                remember_reasoning_choice(model, reasoning_selection)
            self.projection.publish(target, "resource.changed", {"revision": str(row["client_revision"] + 1)})
            return {"conversation_id": target, "revision": str(row["client_revision"] + 1), "status": "completed"}
        if kind == "conversation.skills":
            if self.registry.active(target):
                raise ClientPlatformError("generation_active")
            from row_bot.application.conversation_composer import apply_conversation_skill_command

            changed = apply_conversation_skill_command(
                target,
                payload["action"],
                composer_revision=payload["composer_revision"],
                skill_id=payload.get("skill_id", ""),
            )
            revision = str(changed["conversation_revision"])
            self.projection.publish(target, "resource.changed", {"revision": revision})
            return {"conversation_id": target, "revision": revision, "status": "completed"}
        if kind == "conversation.apps":
            from row_bot.integrations import builtin, facts
            from row_bot.threads import set_thread_app
            item = facts.read(str(payload["item_id"])) or builtin.read(str(payload["item_id"]))
            if item is None or item["kind"] not in {"mcp", "builtin"}:
                raise ClientPlatformError("not_found")
            revision = str(set_thread_app(target, item["id"], bool(payload["on"])))
            self.projection.publish(target, "resource.changed", {"revision": revision})
            return {"conversation_id": target, "revision": revision, "status": "completed"}
        if kind in {"conversation.bind", "conversation.unbind"}:
            from row_bot.conversation_resources import bind, unbind, ResourceError
            try:
                if kind.endswith("unbind"):
                    resources = unbind(target, str(payload["binding_id"]), expected_revision=int(expected))
                else:
                    resources = bind(target, str(payload["kind"]), str(payload["resource_id"]),
                                     role=str(payload.get("role") or "context"), expected_revision=int(expected),
                                     expected_resource_revision=payload.get("expected_resource_revision"))
            except ResourceError as exc:
                raise ClientPlatformError(exc.code, str(exc.current_revision) if exc.current_revision is not None else None) from exc
            self.projection.publish(target, "resource.changed", {"revision": str(resources.revision)})
            return {"conversation_id": target, "revision": str(resources.revision), "status": "completed"}
        if kind in {"conversation.submit", "conversation.resume"}:
            from row_bot.tasks import _get_conn
            with _get_conn() as conn:
                waiting = {str(row[0]) for row in conn.execute(
                    "SELECT id FROM approval_requests WHERE source_thread_id=? AND resume_kind='conversation' "
                    "AND status='pending'", (target,))}
            if kind == "conversation.resume" and waiting:
                raise ClientPlatformError("approval_required")
            if kind == "conversation.resume" and (self._interrupted_generation(target) or {}).get("withdrawn"):
                raise ClientPlatformError("reply_withdrawn")
            started = self._start(target, payload, resume=kind.endswith("resume"), command_id=str(command["command_id"]),
                                  runtime_surface=runtime_surface, editor=editor,
                                  **({"frozen_context": frozen_context} if frozen_context is not None else {}))
            if waiting:
                # A new message replaces the turn that was waiting: its card goes, since nothing can go on with it.
                _withdraw_turn_approvals(target, only=waiting)
            try:
                # A workflow's chat carried on after its run failed: the person has dealt with it (Needs you).
                from row_bot.tasks import settle_failed_run
                settle_failed_run(thread_id=target)
            except sqlite3.Error:
                _LOG.debug("Could not settle the failed run of %s", target, exc_info=True)
            return started
        if kind == "conversation.stop":
            return self.stop_conversation(target, str(payload.get("generation_id") or ""))
        if kind == "conversation.steer":
            from row_bot.agent_orchestrator import get_active_orchestration, route_parent_steering
            from row_bot.pasted_keys import scrub
            steering = scrub(str(payload.get("text") or ""))  # V17, as a sent message
            files = self._sent_files(target, list(payload.get("attachment_refs") or ()))
            # Agents' guidance is words alone: a message with files waits for this turn, or becomes the next one.
            orchestration = get_active_orchestration(target) if not files else None
            routed = route_parent_steering(parent_thread_id=target,
                incoming_generation_id=str(payload.get("steering_id") or command["command_id"]),
                content=steering.text) if orchestration else None
            if not routed:
                from row_bot.application.client_queue import enqueue
                return enqueue(self, target, str(payload.get("steering_id") or command["command_id"]),
                               str(payload.get("text") or ""), command_id=str(command["command_id"]), files=files)
            return {"conversation_id": target, "status": "accepted"}
        if kind in {"conversation.queue.edit", "conversation.queue.remove", "conversation.queue.dispatch"}:
            from row_bot.application import client_queue
            if kind.endswith("dispatch"):
                return client_queue.dispatch(self, target, submission_id=str(payload["submission_id"]),
                    expected_revision=str(payload["expected_queue_revision"]), shown=str(payload.get("shown") or ""))
            return client_queue.change(self, target, str(payload["submission_id"]),
                str(payload["expected_queue_revision"]), text=payload.get("text"), remove=kind.endswith("remove"))
        if kind == "conversation.delete":
            from row_bot.thread_cleanup import delete_thread, start_purge_timer
            admissions.close_admission(target)
            self.registry.stop(target, reason="delete")
            if self.registry.active(target):
                return {"conversation_id": target, "status": "DeleteBlocked"}
            if payload.get("undo"):
                from row_bot.thread_cleanup import hold_thread_deletion
                hold_thread_deletion(target)
                return {"conversation_id": target, "status": "DeleteCompleted"}
            result = delete_thread(target)
            start_purge_timer()  # Once more: it also overwrites what the chat's saves left in the file.
            if result.deleted:
                from row_bot import waiting_changes
                from row_bot.application import approval_grants
                approval_grants.end_chat(target)
                waiting_changes.end_chat(target)
            return {
                "conversation_id": target,
                "status": "DeleteCompleted" if result.deleted else "DeleteBlocked",
                "deletion_warnings": list(result.warnings),
                "retained_developer_work": bool(result.retained_worktree_path or result.retained_sandbox),
            }
        raise ClientPlatformError("invalid_command")

    @staticmethod
    def _retried_page_message(conversation_id: str, text: str) -> tuple[str, dict[str, str]] | None:
        """The person's last message, when it was sent from a page and the chat shows it as ``text``: what the
        agent read, and what the chat shows with its note."""
        from row_bot import threads
        from row_bot.turn_context import is_person_message
        messages = threads.get_latest_checkpoint_messages(conversation_id)
        last = next((message for message in reversed(messages) if is_person_message(message)), None)
        extra = getattr(last, "additional_kwargs", None) or {}
        shown = extra.get("platform_public_content")
        note = extra.get("platform_note")
        # A message sent from a page or by a press on a surface's button runs again as Row-Bot wrote it.
        if (last is None or note not in {"page", "surface"} or not isinstance(shown, str)
                or shown.strip() != text.strip() or not isinstance(last.content, str)):
            return None
        return last.content, {"text": shown, "note": str(note)}

    @staticmethod
    def _approval_waiting(conversation_id: str) -> bool:
        """An approval of any kind waits in this conversation: a retry then never replaces its turn."""
        from row_bot.tasks import _get_conn
        with _get_conn() as conn:
            return conn.execute("SELECT 1 FROM approval_requests WHERE source_thread_id=? AND status='pending'",
                                (conversation_id,)).fetchone() is not None

    def stop_conversation(self, conversation_id: str, generation_id: str = "") -> dict:
        """Stop a conversation's turn, and the computer use it holds.

        The computer is released first, then the turn is cancelled; every
        approval the turn waits on is withdrawn, since nothing will go on with
        it (answering one later must not start the run again).
        """
        with _COMMAND_LOCK:
            from row_bot.application.client_computer_controls import stop_computer_use
            waiting = (self.projection.snapshot(conversation_id).get("generation")
                       or self._paused_approval_generation(conversation_id))
            withdrawn = stop_computer_use(conversation_id, generation_id=generation_id)
            from row_bot.linked_conversations import PERSON_STOPPED, followed
            withdrawn += _withdraw_turn_approvals(conversation_id, generation_id, reason=PERSON_STOPPED)
            if generation_id:
                # A Buddy click owns the displayed run even if a replacement
                # has started before dispatch. Never stop that replacement or
                # pause its queue through an old generation's control.
                handle = self.registry.conversation_generation(conversation_id, generation_id)
                if handle is not None:
                    self.registry.cancel(handle)
            else:
                self.registry.stop(conversation_id)
                from row_bot.application.client_queue import pause_pending
                pause_pending(self, conversation_id)
                if not self.registry.active(conversation_id):
                    from row_bot.application.conversation_followups import stop_between_steps
                    stop_between_steps(conversation_id)
            # The helpers the chat's turns started stop with it (B202), the stopped turn's only for a
            # Buddy click on that turn.
            from row_bot.agent_orchestrator import stop_thread_work
            stop_thread_work(conversation_id, generation_id)
            for handle in self.registry.active(conversation_id):
                self.projection.publish(conversation_id, "generation.state", handle.view())
            if followed(conversation_id):  # The chats that follow it show it stopping.
                from row_bot.application.live_updates import publish
                publish("links")
            if (waiting and waiting.get("approval_id") in withdrawn
                    and not self.registry.active(conversation_id)):
                # The paused call will never run: it gets its result, and
                # every client drops its card.
                self._put_back_first_answer(conversation_id)
                self._answer_open_calls(conversation_id, "stopped")
                self._refresh_checkpoint(conversation_id)
                self.projection.publish(conversation_id, "generation.state", {
                    **waiting, "status": "stopped", "approval_id": None, "cancel_requested": True,
                    "quiesced": True, "cleanup_complete": True, "can_stop": False,
                    "revision": str(int(str(waiting.get("revision") or "0")) + 1)})
            return {"conversation_id": conversation_id, "status": "cancel_requested"}

    def withdraw_stale_approvals(self, now: datetime | None = None) -> list[str]:
        """Withdraw every chat's approval that has waited longer than ``STALE_APPROVAL`` (G2).

        Its paused calls get their results and the chat a line saying why nothing ran; the card goes
        from every client and channel. A chat whose turn runs again is left to that turn.
        """
        from langchain_core.messages import AIMessage
        from row_bot import threads
        from row_bot.tasks import _get_conn, _resolve_approval_on_channels
        cutoff = ((now or datetime.now()) - STALE_APPROVAL).isoformat()
        with closing(_get_conn()) as conn:
            rows = conn.execute("SELECT id, source_thread_id FROM approval_requests WHERE resume_kind='conversation' "
                                "AND status='pending' AND requested_at < ?", (cutoff,)).fetchall()
        stale: dict[str, set[str]] = {}
        for approval_id, conversation_id in rows:
            stale.setdefault(str(conversation_id), set()).add(str(approval_id))
        withdrawn: list[str] = []
        for conversation_id, ids in stale.items():
            with _COMMAND_LOCK:
                if self.registry.active(conversation_id):
                    continue
                waiting = (self.projection.snapshot(conversation_id).get("generation")
                           or self._paused_approval_generation(conversation_id))
                gone = _withdraw_turn_approvals(conversation_id, only=ids)
                if not gone:
                    continue
                line = AIMessage(id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"row-bot:stale-approval:{sorted(gone)[0]}")),
                                 content=_STALE_LINE)
                threads.put_back_first_answer(conversation_id)
                threads.answer_open_tool_calls(conversation_id, _STALE_RESULT, then=[line])
                self._refresh_checkpoint(conversation_id)
                if waiting and waiting.get("approval_id") in gone:
                    self.projection.publish(conversation_id, "generation.state", {
                        **waiting, "status": "stopped", "approval_id": None, "cancel_requested": True,
                        "quiesced": True, "cleanup_complete": True, "can_stop": False,
                        "revision": str(int(str(waiting.get("revision") or "0")) + 1)})
            for approval_id in gone:
                _resolve_approval_on_channels(approval_id, "cancelled", source_channel="system")
            _LOG.info("Withdrew %d approval(s) in %s after a day without an answer", len(gone), conversation_id)
            withdrawn += gone
        return withdrawn

    def _start(self, conversation_id: str, payload: dict, *, resume: bool, command_id: str = "",
               approval_context: dict | None = None, queue_record: dict | None = None,
               frozen_context: dict | None = None,
               runtime_surface: str = "normal_chat",
               followup: Any = None, kept_out: tuple[str, ...] = (),
               editor: dict[str, str] | None = None, accepted: str = "") -> dict:
        """Run a turn. ``kept_out``: what was already removed from a queued message's text (V17). ``accepted``: what the
        person saw a waiting message may write to now, when they pressed Send now on it (``client_queue.dispatch``).
        ``editor``: the editor that sent it (``row-bot mcp``)."""
        if self.registry.active(conversation_id):
            raise ClientPlatformError("generation_active")
        from row_bot.application import client_queue
        frozen_config = (frozen_context or {}).get("configurable") or {}
        selection = payload.get("model_selection") or {}
        if frozen_context is not None:
            from row_bot.providers.selection import parse_model_ref
            captured_model = str(frozen_config.get("model_override") or "")
            parsed_model = parse_model_ref(captured_model)
            selection = {"provider_id": parsed_model[0] if parsed_model else "", "model_ref": captured_model}
        model_ref = str(selection.get("model_ref") or "")
        provider_id = str(selection.get("provider_id") or "")
        if not model_ref or not provider_id:
            raise ClientPlatformError("model_selection_required")
        from row_bot.providers.selection import parse_model_ref, model_choice_value
        parsed = parse_model_ref(model_ref)
        if parsed and parsed[0] != provider_id:
            raise ClientPlatformError("model_selection_mismatch")
        model_ref = model_choice_value(model_ref, provider_id=provider_id)
        from row_bot import turn_approval
        from row_bot.approval_policy import normalize_approval_mode, stricter_approval_mode
        from row_bot.full_autonomy import cap_for_conversation
        level_since = turn_approval.number()  # Before the chat's level is read: no later choice is missed.
        row = self._metadata(conversation_id)
        if frozen_context is not None:
            # A queued message runs at the chat's level as it is when it starts.
            level = row.get("approval_mode") if queue_record is not None else frozen_config.get("approval_mode")
            row = {**row, "approval_mode": level,
                   "agent_profile_id": frozen_config.get("agent_profile_id"),
                   "client_runtime_mode": frozen_config.get("runtime_mode")}
        from row_bot.workflow_turns import person_rules, turn_kind
        # What started this turn goes with it to its tools, its cards and its helpers: a run is never taken for
        # the person, nor the person writing in a workflow's chat for a run. None: its card didn't say.
        started_by = ((approval_context or {}).get("turn_kind") if resume
                      else turn_kind(conversation_id, followup.kind if followup is not None else ""))
        if resume:
            # After its card a turn goes on as the turn it was. One of the person's from before Row-Bot kept when it
            # began goes on at the chat's level.
            level, since = turn_approval.going_on(row.get("approval_mode"), _accepted_config(conversation_id))
            if started_by != "" or since is not None:
                row = {**row, "approval_mode": level}
            level_since = level_since if since is None else since
        # A turn that works on a stricter conversation's message is held to that one's level, and stays so after a card.
        level_limit = (followup.level_limit if followup is not None
                       else str(_accepted_config(conversation_id).get("level_limit") or "") if resume
                       else str(frozen_config.get("level_limit") or "") if queue_record is None else "")
        # In a sandbox: the level of the chat that sent this message or answer, beside the one the turn had.
        if sent_for := str((approval_context or {} if resume else payload).get("level_limit") or ""):
            level_limit = stricter_approval_mode(level_limit, sent_for) if level_limit else sent_for
        if level_limit:
            row = {**row, "approval_mode": stricter_approval_mode(row.get("approval_mode"), level_limit)}
        runtime_mode = row.get("client_runtime_mode") or "agent"
        # Designs and code folders are created by the assistant's own tools
        # when the work needs one (conversation_setup_tool), never from the
        # wording of a message.
        from row_bot.conversation_resources import list_bindings, describe, same_place, write_place
        captured_bindings = list_bindings(conversation_id).bindings
        write_places: dict[str, dict] = {}
        targets = frozen_context.get("write_targets") if frozen_context is not None else payload.get("write_targets")
        if frozen_context is not None:
            from row_bot.conversation_resources import ResourceBinding
            stopped, places = client_queue.held_back(conversation_id, frozen_context, waited=queue_record is not None)
            # Only the person's own press on this message, and only for exactly what it showed them.
            if stopped and not (stopped.shown and accepted == stopped.shown):
                raise ClientPlatformError(client_queue.STOPPED_CODES.get(stopped.reason, "resource_target_changed"))
            captured_bindings = tuple(ResourceBinding(**value) for value in frozen_context["bindings"])
            write_places.update(places)
            frozen_context = {**frozen_context, "write_places": places}  # What is written during this turn waits on this.
        if targets is not None:
            from row_bot.application.workspace_setup import generation_readiness
            if not generation_readiness(self, {"model_selection": selection, "runtime_mode": runtime_mode},
                                        conversation_id):
                raise ClientPlatformError("model_configuration_required")
            selected = []
            seen_kinds = set()
            for target in targets:
                binding = next((item for item in captured_bindings if item.binding_id == target["binding_id"]), None)
                if binding is None or binding.resource_id != target["resource_id"] or binding.kind != target["kind"] or binding.revision != target["binding_revision"]:
                    raise ClientPlatformError("resource_binding_revoked")
                if binding.kind in seen_kinds:
                    raise ClientPlatformError("resource_ambiguous")
                seen_kinds.add(binding.kind)
                write_places[binding.binding_id] = write_place(binding)
                descriptor = describe(binding)
                if not descriptor.available:
                    raise ClientPlatformError("resource_unavailable")
                if frozen_context is None and descriptor.resource_revision != target["resource_revision"]:
                    raise MovedOn("resource_revision_conflict")
                selected.append(binding)
            captured_bindings = tuple(selected)
        if not resume:
            from row_bot.application import approval_grants
            approval_grants.end_turn(conversation_id)
        submission_id = str(payload.get("submission_id") or uuid.uuid4())
        # An approved turn keeps the paused turn's identity when its computer
        # session is still held: the lease belongs to that generation.
        generation_id = (str(queue_record["generation_id"]) if queue_record
                         else str((approval_context or {}).get("generation_id") or uuid.uuid4()))
        text = str(payload.get("text") or "")
        if followup is not None:
            text = followup.prompt
        elif not resume:
            # A key or sign-in code the person pasted never reaches history, memory or the model (V17).
            from row_bot.pasted_keys import scrub
            cleaned = scrub(text)
            text, kept_out = cleaned.text, (*kept_out, *cleaned.removed)
        attachment_refs = list(payload.get("attachment_refs") or ())
        page_id = str(payload.get("page_id") or "")
        if page_id and (resume or followup is not None or queue_record is not None or frozen_context is not None
                        or attachment_refs or payload.get("retry")):
            raise ClientPlatformError("invalid_command")
        tapped = _tapped_choice(conversation_id, payload.get("tapped_choice"))
        if tapped and (page_id or resume or followup is not None or queue_record is not None
                       or frozen_context is not None or attachment_refs):
            raise ClientPlatformError("invalid_command")
        panel = _video_panel(payload.get("video_panel"))
        if panel and (tapped or page_id or resume or followup is not None or queue_record is not None
                      or frozen_context is not None or attachment_refs):
            raise ClientPlatformError("invalid_command")
        pressed = _surface_action(conversation_id, payload.get("surface_action"))
        buy_press = payload.get("buy_press") is True
        if buy_press and (tapped or panel or pressed or page_id or resume or followup is not None
                          or queue_record is not None or frozen_context is not None or attachment_refs
                          or payload.get("retry")):
            raise ClientPlatformError("invalid_command")
        if pressed and (tapped or panel or page_id or resume or followup is not None or queue_record is not None
                        or frozen_context is not None or attachment_refs or payload.get("retry")):
            raise ClientPlatformError("invalid_command")
        # Retry on the reply to a message sent from a page runs that message again: the same decisions, as the
        # page wrote them, still marked as from the page (never the words the chat shows, as the person's own).
        retried_page = (self._retried_page_message(conversation_id, text)
                        if not resume and followup is None and queue_record is None and frozen_context is None
                        and not page_id and not attachment_refs and payload.get("retry") is True else None)
        if retried_page is not None:
            text = retried_page[0]
        attachment_views = self._sent_files(conversation_id, attachment_refs)
        effective_surface = str(
            frozen_config.get("runtime_surface")
            if frozen_context is not None
            else runtime_surface
        )
        # "proactive": the morning brief's and end-of-day wrap's workflow turns, which only read. The server
        # starts those itself; no route takes a surface from a client.
        if effective_surface not in {"normal_chat", "remote_client"} and not (
                effective_surface == "proactive" and followup is not None):
            raise ClientPlatformError("invalid_command")
        config = {"configurable": {"thread_id": conversation_id, "runtime_surface": effective_surface,
                  "runtime_mode": runtime_mode, "generation_id": generation_id,
                  # A conversation other people share runs on Auto at most, never Hands-off.
                  "approval_mode": cap_for_conversation(conversation_id, normalize_approval_mode(row.get("approval_mode"))),
                  "approval_turn": {"since": level_since},
                  "agent_profile_id": row.get("agent_profile_id") or "",
                  "platform_submission_id": submission_id,
                  "platform_command_id": command_id,
                  "model_override": model_ref}}
        if followup is not None:
            # Continues the conversation's own work; never routed as steering. Its kind tells a goal step from
            # Row-Bot's other follow-ups (Learning scopes those as their conversation).
            config["configurable"]["internal_goal_continuation"] = True
            config["configurable"]["followup_kind"] = followup.kind
        if started_by is not None:
            config["configurable"]["turn_kind"] = started_by
        if level_limit:
            config["configurable"]["level_limit"] = level_limit
        # A workflow's "Always ask me" apps and tools wait for the person in every turn of its
        # conversation, under every approval level (N9).
        if rules := person_rules(conversation_id):
            config["configurable"]["person_rules"] = rules
        from row_bot.schedule_zones import is_zone
        # The person's device zone: "local time" in this turn means it, and a new schedule keeps it (M10).
        if is_zone(device_zone := payload.get("time_zone")):
            config["configurable"]["device_time_zone"] = device_zone
        from copy import deepcopy
        from row_bot.application.profile_controls import freeze_profile
        if frozen_context is not None:
            for field in ("agent_profile_snapshot", "agent_profile_frozen", "tool_allowlist", "reasoning_snapshot",
                          "device_time_zone", "voice_mode", "voice_still"):
                if field in frozen_config:
                    config["configurable"][field] = deepcopy(frozen_config[field])
        if not resume and followup is None and self.voice_live(conversation_id):
            # Typed while voice listens: the answer is spoken, so it is written for listening too.
            config["configurable"]["voice_mode"] = True
        freeze_profile(config["configurable"], frozen=frozen_context is not None)
        # Apps: the profile is the ceiling; this chat's switches and the message's mentions only narrow
        # it. A queued message narrows by its own mentions (never by the turn it waited behind); a
        # continued turn keeps what it left out; today's switches always apply.
        from row_bot.integrations.scope import turn_scope
        previous = _accepted_app_scope(conversation_id) if resume else None
        try:
            narrowed = turn_scope(conversation_id, "" if resume else text,
                                  config["configurable"].get("tool_allowlist"), previous)
        except Exception:
            from row_bot.threads import get_thread_apps_off
            _LOG.warning("Apps for %s could not be read", conversation_id, exc_info=True)
            if previous or get_thread_apps_off(conversation_id):
                raise ClientPlatformError("dependency_unavailable") from None  # Never widen what this chat switched off.
            narrowed = None
        from row_bot.threads import load_products
        if not resume and not load_products(conversation_id):
            # A request for one kind of media leaves the other media tools out of its turn. They stay
            # bound (the tool list is the same every turn); a call to one is refused (WP A5). A
            # continued turn keeps this through its accepted scope. In a chat with products read,
            # "show me pictures" means their photos: the card shows them, and a note about media
            # tools sent the model off to fetch pictures instead (F1).
            from row_bot.application.conversation_creation import media_left_out
            from row_bot.integrations.scope import with_tools_left_out
            from row_bot.tools import registry as media_tools_registry
            narrowed = with_tools_left_out(narrowed, media_left_out(
                text, [tool.name for tool in media_tools_registry.get_enabled_tools()],
                has_design=any(binding.kind == "artifact" for binding in captured_bindings)))
        if narrowed is not None:
            config["configurable"]["app_scope"] = narrowed
        from row_bot.application.reasoning_controls import freeze_reasoning, restore_resume_reasoning
        if resume:
            restore_resume_reasoning(config["configurable"], conversation_id,
                                     pass_id=str((approval_context or {}).get("pass_id") or ""))
        freeze_reasoning(config["configurable"], conversation_id, revalidate=frozen_context is not None)
        # Learning (preview, L2c2): a new message of a kind of work the person gave their personal model
        # runs on it, with the main model finishing a stuck turn. Nothing in use: one path check.
        learning_route = None
        if not resume and frozen_context is None and followup is None:
            from row_bot import learning
            learning_route = learning.route_turn(
                conversation_id=conversation_id, text=text, model_ref=model_ref, surface=effective_surface,
                attachments=[str(view.get("name") or "") for view in attachment_views],
                apps=[str(app) for app in (narrowed.get("focus") or ())] if isinstance(narrowed, dict) else [],
                code_folder=any(binding.kind == "workspace" for binding in captured_bindings))
            if learning_route is not None:
                routed = {**deepcopy(config["configurable"]), "model_override": learning_route.personal_ref}
                routed.pop("reasoning_snapshot", None)
                freeze_reasoning(routed, conversation_id)
                learning_route = learning_route.with_configurable(routed)
        queue_context = frozen_context or client_queue.freeze_context(config, captured_bindings, targets, write_places)
        if frozen_context is not None:  # Remembered for a resume: this turn's own apps, not those it was queued behind.
            kept = {key: value for key, value in queue_context["configurable"].items() if key != "app_scope"}
            queue_context = {**queue_context, "configurable": {**kept, **({"app_scope": deepcopy(narrowed)} if narrowed else {})}}
        shown = retried_page[1] if retried_page is not None else None
        if pressed:
            # A press on a surface's button: like a page's Send, the chat shows the button's words and the agent
            # reads A2UI's action message; its note keeps it from ever approving a tool call.
            text, shown = pressed[0], {"text": pressed[1], "note": "surface"}
        if followup is not None and followup.persons:
            shown = {"text": followup.shown, "note": "keep_going"}
        if page_id:
            # The person's Send to Row-Bot under a page (N5): its decisions, written by Row-Bot from the page
            # (never the client's words), move to sent now and come back if the message isn't admitted.
            from row_bot import pages
            try:
                text, shown_text = pages.claim(page_id, conversation_id, submission_id)
            except pages.PageError as exc:
                raise ClientPlatformError(exc.code) from None
            shown = {"text": shown_text, "note": "page"}
        if not resume and self._approval_waiting(conversation_id):
            # A new message takes the place of a check that waited at its card: the answer it began from stays, above it.
            self._put_back_first_answer(conversation_id)
        try:
            handle = self.admit_execution(conversation_id, config, text=None if resume else text,
                queued_pass_id=str(queue_record["pass_id"]) if queue_record else "", queue_context=queue_context,
                resume_pending=resume, attachments=None if resume else attachment_views,
                note=followup.note if followup is not None else "",
                retry=not resume and queue_record is None and followup is None and payload.get("retry") is True,
                shown=shown,
                linked=({"text": followup.shown or followup.prompt, **(followup.linked_from or {})}
                        if followup is not None and followup.kind == "linked" else None),
                held=followup.held if followup is not None else (),
                tapped_choice=tapped, video_panel=panel, buy_press=buy_press,
                kept_out=_kept_out_view(kept_out) if kept_out and followup is None else None,
                editor=None if resume else editor)
        except BaseException:
            if page_id:
                from row_bot import pages
                pages.release(page_id, submission_id)
            raise
        handle.followups = True
        handle.turn_kind = started_by
        if resume:
            from row_bot import linked_conversations
            from row_bot.agent_orchestrator import turn_goes_on
            paused_generation = str((approval_context or {}).get("paused_generation_id") or "")
            linked_conversations.goes_on(conversation_id, generation_id=generation_id, paused=paused_generation)
            turn_goes_on(conversation_id, generation_id=generation_id, paused=paused_generation)
        elif followup is not None and followup.goes_on_from:
            from row_bot import linked_conversations
            linked_conversations.goes_on(conversation_id, generation_id=generation_id, paused=followup.goes_on_from)
        elif followup is not None and followup.kind == "goal":
            from row_bot import linked_conversations
            linked_conversations.goal_goes_on(conversation_id, generation_id)
        if not resume and frozen_context is None and queue_record is None and followup is None and command_id:
            from row_bot.application.conversation_drafts import consume_admitted_draft
            try:
                consume_admitted_draft(self, conversation_id, text, attachment_refs)
            except Exception:
                _LOG.warning("The sent draft could not be cleared for %s", conversation_id, exc_info=True)
        admitted = {"pass_id": handle.pass_id, "submission_id": submission_id, "generation_id": generation_id}
        if followup is None and not resume and str(payload.get("text") or "").strip():
            # The person wrote: a carry-on still pending from the last reply is theirs to steer now (R1).
            from row_bot.application.conversation_followups import discard as discard_followup
            discard_followup(conversation_id, "carry_on")
            # The person's message answers a goal that waits on them (B318).
            from row_bot import goals
            try:
                goals.resume_goal_for_answer(conversation_id)
            except Exception:
                # The turn is admitted: it still runs, or it would never end (B399).
                _LOG.warning("The goal waiting in %s could not take the answer", conversation_id, exc_info=True)

        def producer() -> None:
            from row_bot.application.conversation_followups import after_platform_turn, live_goal
            from row_bot.agent import _append_step_words
            status = "interrupted"
            final_text = ""
            last_reply = ""  # What the model wrote after its last tool call.
            run_answer: list[str] = []  # The same for a workflow's run, which its notes for the next run don't end (F4).
            run_earlier: list[str] = []  # What the run wrote before each later tool call, latest last.
            run_result: list[str] | None = None  # What it wrote after its last task_update (its result).
            notes_calls: set[str] = set()
            after_notes = False  # The words after its notes are a new step, a new paragraph.
            used_tools = False
            answered_later = False  # By the turn that waits for its agents.
            error_text = ""  # A provider limit here makes a goal wait (B244).
            sign_in = ""  # Why, when its model isn't signed in: trying again can't help.
            broke_off = False  # It ended in an exception, which no event told Buddy.
            started_goal = None
            _buddy(conversation_id, "generation.started", "Thinking")

            def waiting(phase: str) -> None:
                with _COMMAND_LOCK:
                    if not model_waits.is_set():  # never after the model's first output
                        self.projection.publish(conversation_id, "generation.wait", {"phase": phase})

            # Until the first output, the chat says what it waits for: the memories, or a local model that is loading
            # or reading (P1-6c, U128).
            from row_bot.application.model_wait import watch
            model_waits = threading.Event()
            watch(model_ref, waiting, model_waits, generation_id=generation_id)
            try:
                # A chat on one local runtime: Row-Bot's own model on the other leaves the card first (G15).
                from row_bot.local_release import before_turn
                before_turn(model_ref)
                # The goal this turn works on, even if the model finishes it mid-turn.
                started_goal = live_goal(conversation_id)
                self.registry.check_dispatch(handle)
                files = []
                if attachment_refs:
                    from row_bot.application.attachments import read_attachment
                    for reference in attachment_refs:
                        self.registry.check_dispatch(handle)
                        metadata, data = read_attachment(reference)
                        files.append({"name": metadata["name"], "data": data})
                from row_bot.agent import resume_stream_agent, stream_agent, stream_agent_without_backup
                from row_bot.tools import registry as tool_registry
                # Every enabled tool, every turn: what this message leaves out is in its app scope.
                enabled = [tool.name for tool in tool_registry.get_enabled_tools()]
                from row_bot.conversation_resources import execution_context
                from row_bot.application.conversation_writer import writer_run
                from row_bot.application.attachment_context import prepared_attachments
                from contextlib import nullcontext
                self.registry.check_dispatch(handle)
                write_workspace = next((binding.resource_id for binding in captured_bindings
                                        if binding.kind == "workspace"), "")
                if write_workspace:
                    # A code-targeted turn uses Developer's ledger and lease.
                    enabled = [name for name in enabled if name not in {"filesystem", "shell"}]
                lease = writer_run(conversation_id, write_workspace, handle.execution_id,
                                   handle.cancel_scope.stop_event,
                                   final_status=lambda: status,
                                   on_status=lambda status, run_id: self.projection.publish(
                                       conversation_id, "agent.activity", {
                                           "run_id": run_id, "status": status, "revision": "1",
                                       },
                                   )) if write_workspace else nullcontext("")
                with lease as writer_id, execution_context(conversation_id, captured_bindings=captured_bindings), prepared_attachments(conversation_id, files, model_ref=model_ref) as attachment_context:
                    if writer_id:
                        config["configurable"]["agent_run_id"] = writer_id
                    self.registry.check_dispatch(handle)
                    prepared_text = text + ("\n\n" + attachment_context if attachment_context else "")
                    if attachment_context and not resume:
                        from row_bot.threads import replace_admitted_human_content
                        handle.input_checkpoint_revision = replace_admitted_human_content(
                            conversation_id, submission_id, prepared_text, expected_revision=handle.input_checkpoint_revision)
                    self.registry.check_dispatch(handle)

                    def writes_where_it_did(binding: Any) -> None:
                        was, now = write_places[binding.binding_id], write_place(binding)
                        if not same_place(was, now, waited=queue_record is not None):
                            raise ClientPlatformError("resource_target_changed")
                        if was != now:
                            write_places[binding.binding_id] = now
                            client_queue.found_place(conversation_id, handle.generation_id, binding.binding_id, now)

                    if frozen_context is not None:
                        current = list_bindings(conversation_id)
                        for binding in captured_bindings:
                            if binding not in current.bindings or not describe(binding).available:
                                raise ClientPlatformError("resource_binding_revoked")
                            writes_where_it_did(binding)
                    if targets is not None:
                        # Scheduling/attachment preparation can yield to a resource
                        # change. Recheck at the effect boundary that it is still this
                        # chat's and writes to the same place; an edit of its content
                        # meanwhile doesn't stop the message.
                        current = list_bindings(conversation_id)
                        for target in targets:
                            binding = next((item for item in current.bindings if item.binding_id == target["binding_id"]), None)
                            if binding not in captured_bindings or binding is None:
                                raise ClientPlatformError("resource_binding_revoked")
                            if not describe(binding).available:
                                raise ClientPlatformError("resource_unavailable")
                            writes_where_it_did(binding)
                    if learning_route is not None:
                        from row_bot.learning import routing as learning_routing
                        # Learning finishes a stuck personal model with the main model: no backup on top.
                        events = learning_routing.stream(
                            learning_route, self.stream_factory or stream_agent_without_backup, prepared_text, enabled, config,
                            stop_event=handle.cancel_scope.stop_event)
                    else:
                        # A question's answer resumes its own interrupt only (N4).
                        answered = ({"resume_values": approval_context["resume_values"]}
                                    if (approval_context or {}).get("resume_values") else {})
                        events = ((self.resume_factory or resume_stream_agent)(enabled, config,
                                  bool((approval_context or {}).get("approved")),
                                  interrupt_ids=(approval_context or {}).get("interrupt_ids"), stop_event=handle.cancel_scope.stop_event,
                                  **answered)
                                  if resume else (self.stream_factory or stream_agent)(prepared_text, enabled, config, stop_event=handle.cancel_scope.stop_event))
                    # A denial ends the turn, but a "no" to one card asked by itself (resume_values) leaves what
                    # waited beside it to ask again for itself (B412).
                    if (approval_context is not None and not approval_context.get("approved")
                            and not approval_context.get("resume_values")):
                        from row_bot.agent_orchestrator import turn_declined
                        turn_declined(conversation_id, generation_id)
                        events = _settled_denial(
                            events, conversation_id=conversation_id,
                            identity=str(uuid.uuid5(uuid.NAMESPACE_URL, f"row-bot:denied:{handle.pass_id}")),
                            expected_results=len(approval_context.get("interrupt_ids") or ()),
                            computer=bool(approval_context.get("computer")),
                            memory=bool(approval_context.get("memory")), model_ref=handle.model_ref,
                            way_on=str(approval_context.get("way_on") or ""))
                    for event in events:
                        if event[0] in _MODEL_OUTPUT:
                            model_waits.set()
                        self.registry.check_dispatch(handle)
                        if self.stream_factory is not None and event[0] in {"token", "tool_start", "tool_done", "output_binding"}:
                            client_queue.acknowledge_consumed(handle)
                        self.observe_event(conversation_id, event, handle)
                        _buddy_follows(conversation_id, event, handle)
                        if event[0] == "tool_call":
                            from row_bot.coordinated_chats import note_step
                            note_step(handle, event[1])
                        if event[0] == "token":
                            piece = str(event[1] or "") if len(event) > 1 else ""
                            last_reply += piece
                            if piece:
                                _append_step_words(run_answer, piece, after_notes)
                                after_notes = False
                                if run_result is not None:
                                    run_result.append(piece)
                        elif event[0] in {"tool_call", "tool_done"}:
                            last_reply = ""  # A progress line before a tool isn't how the turn ended (F7).
                            after_notes = _keeps_notes(event, notes_calls)
                            run_result = [] if after_notes else None
                            if not after_notes:
                                if "".join(run_answer).strip():
                                    run_earlier.append("".join(run_answer))
                                run_answer = []
                            used_tools = True
                        if event[0] == "done":
                            status = "completed"
                            final_text = str(event[1] or "") if len(event) > 1 else ""
                        elif event[0] == "orchestration_waiting":
                            answered_later = True
                            if event[1].get("output_kind") == "steering":
                                status, handle.handed_over = "completed", True
                        elif event[0] == "interrupt":
                            status = "waiting_approval"
                        elif event[0] == "provider_refusal":
                            sign_in = _sign_in_reason(event[1])
                            if handle.withdrawn:  # What Claude took back goes nowhere: no goal, run or other chat.
                                last_reply, run_answer, run_result = "", [], None
                        elif event[0] == "error":
                            status = "interrupted"
                            error_text = str(event[1] if len(event) > 1 else "")
            except InterruptedError:
                status = "stopped"
            except Exception as exc:
                broke_off = True
                from row_bot.providers.runtime import ProviderSignInRequired
                if isinstance(exc, ProviderSignInRequired):
                    # Not just "interrupted · Resume": resuming fails the same way until the person signs in again.
                    _LOG.warning("Conversation generation needs a new %s sign-in for %s", exc.label, conversation_id)
                    refusal = {"code": "sign_in_required", "provider": exc.label}
                    sign_in = handle.failure_reason = _sign_in_reason(refusal)
                    error_text = str(exc)
                    self.projection.publish(conversation_id, "generation.error", refusal)
                else:
                    _LOG.exception("Conversation generation failed for %s", conversation_id)
                    self.projection.publish(conversation_id, "generation.error", {"code": "generation_failed"})
            finally:
                model_waits.set()
                if handle.cancel_scope.is_cancelled():
                    status = "stopped"
                    _buddy(conversation_id, "generation.stopped", "Stopped")
                elif broke_off and status == "interrupted":
                    # Or Buddy goes on "Thinking" for minutes after the chat has said it failed.
                    _buddy(conversation_id, "generation.error", "Error")
                try:
                    from row_bot.application.client_computer_controls import release_after_turn
                    release_after_turn(conversation_id, generation_id, status)
                except Exception:
                    _LOG.warning("Computer use was not released after a turn in %s", conversation_id,
                                 exc_info=True)
                if status == "interrupted":
                    # Monitor checks a failed local model's server again (B252).
                    try:
                        from row_bot.application.client_diagnosis import recheck_after_failed_turn
                        recheck_after_failed_turn(model_ref)
                    except Exception:
                        _LOG.warning("Monitor could not recheck the model after a failed turn", exc_info=True)
                # Row-Bot closing isn't the person's Stop: the next start settles the goal and what other
                # conversations asked, with that reason.
                closing = handle.cancel_scope.reason == "shutdown"
                with _turn_end_step(conversation_id, "the goal's step"):
                    if not closing:
                        after_platform_turn(conversation_id, generation_id=generation_id, status=status,
                                            assistant_text=final_text, last_reply=last_reply, model_ref=model_ref,
                                            goal_id=str((started_goal or {}).get("id") or ""),
                                            error_text=error_text,
                                            followup_kind=followup.kind if followup is not None else "",
                                            followup_depth=followup.depth if followup is not None else 0,
                                            used_tools=used_tools, answered_later=answered_later, service=self,
                                            level_limit=level_limit)
                with _turn_end_step(conversation_id, "the workflow's run"):
                    # A workflow's run moves on when its turn ends: its next message, or its outcome (F31).
                    from row_bot.workflow_turns import after_turn as after_workflow_turn, run_answer as answer_of
                    after_workflow_turn(conversation_id, status=status, reply=final_text, error_text=error_text,
                                        can_retry=not sign_in and not handle.withdrawn,
                                        answer=answer_of(run_earlier, "".join(run_answer)),
                                        result="".join(run_result or ()))
                self.finish_execution(handle, status)
                with _turn_end_step(conversation_id, "linked conversations"):
                    # The reply to a message from another conversation goes back to it, and the next waiting
                    # message starts here (5.3.1 C).
                    from row_bot.linked_conversations import CANCELLED_WHY, after_turn as after_linked_turn
                    if not closing:
                        after_linked_turn(
                            conversation_id, generation_id=generation_id, status=status, reply=final_text,
                            reason=CANCELLED_WHY.get(handle.cancel_scope.reason) or sign_in or error_text)
                from row_bot.application.conversation_naming import after_turn
                after_turn(self, conversation_id, status=status, reply=final_text, model_ref=model_ref,
                           withdrawn=handle.withdrawn)
        def start_failed(_exc: BaseException) -> None:
            try:
                self.projection.publish(conversation_id, "generation.error", {"code": "generation_failed"})
            finally:
                self.finish_execution(handle, "interrupted")
                from row_bot import linked_conversations
                linked_conversations.never_goes_on(conversation_id, {generation_id})
        try:
            self.registry.launch(handle, producer, on_entry_failure=start_failed)
        except (RuntimeError, OSError) as exc:
            if handle.producer_done.is_set():
                raise ClientPlatformError("generation_failed") from exc
            raise
        if not resume:
            # The chats list follows activity: a message sent moves its chat to the top.
            from row_bot.threads import touch_thread
            touch_thread(conversation_id)
        return {"conversation_id": conversation_id, **admitted, "execution_id": handle.execution_id,
                "status": "accepted"}

    def observe_event(self, conversation_id: str, event: tuple, handle: Any) -> None:
        if event[0] in {"tool_call", "tool_done"}:
            # Before the command lock: a read in a long chat takes tens of milliseconds, and every chat's commands
            # wait on that lock. The chat's own checkpoint lock still orders it with its other reads and writes.
            getter = getattr(event[1], "get", lambda key, default="": default)
            call_id = str(getter("tool_call_id") or getter("id") or "")
            if call_id and not self.projection.holds_tool_call(conversation_id, call_id):
                self._read_in_step(conversation_id, handle, call_id, event[0])
        elif event[0] == "final_check" or (event[0] == "platform_segment" and getattr(handle, "check_unread", False)):
            # The first answer joins the check's steps at once; the next model call reads it in when its save was
            # still being written.
            handle.check_unread = event[0] == "final_check"
            self._read_in_step(conversation_id, handle, "final_check", event[0])
        with _COMMAND_LOCK:
            self._observe_event_locked(conversation_id, event, handle)
        self._voice_follows(conversation_id, event, handle)

    def voice_live(self, conversation_id: str) -> bool:
        """A Row-Bot Voice session is open and listening in this conversation (not paused)."""
        listener = self.voice_listeners.get(conversation_id)
        return bool(listener is not None and getattr(listener, "live", lambda: False)())

    def voice_later_answer(self, conversation_id: str, text: str) -> None:
        """An answer that came after its turn ended (a later orchestration wake): an open voice session says it
        at its next pause; with none open, nothing is said."""
        self._voice_follows(conversation_id, ("later_answer", str(text or "")), None)

    def _voice_follows(self, conversation_id: str, event: tuple, handle: Any) -> None:
        listener = self.voice_listeners.get(conversation_id)
        if listener is not None:
            try:
                listener(event, handle)
            except Exception:
                _LOG.warning("Row-Bot Voice missed a run event in %s", conversation_id, exc_info=True)

    def _observe_event_locked(self, conversation_id: str, event: tuple, handle: Any) -> None:
        kind, payload = event
        if kind == "platform_segment":
            handle.segment_id = str(payload["segment_id"])
            handle.segment_committed = False
        elif kind in {"backup_model", "learning_fallback"}:
            self._keep_words_before_takeover(conversation_id, handle)
        elif kind == "messages_read":
            # From here they are ordinary messages at this point of the turn, no longer waiting ones.
            from row_bot.application.transcript_blocks import canonical_transcript_blocks
            from row_bot.projection.conversation import message_read
            for message in payload["messages"]:
                self.projection.add_message(conversation_id, canonical_transcript_blocks(message_read(message)))
            self.projection.publish(conversation_id, "queue.changed", {
                "generation_id": handle.generation_id, "submission_ids": [message.id for message in payload["messages"]]})
        elif kind == "token":
            if handle.segment_committed:
                handle.segment_id = admissions.start_segment(handle.pass_id)
                handle.segment_committed = False
            row_id = f"assistant:live:{handle.pass_id}:{handle.segment_id}"
            text = str(payload)
            from row_bot.application.live_content import append
            append(conversation_id, f"live:{handle.pass_id}:{handle.segment_id}", text)
            for offset in range(0, len(text), 8192):
                self.projection.publish(conversation_id, "transcript.delta", {
                    "pass_id": handle.pass_id, "segment_id": handle.segment_id, "row_id": row_id,
                    "render_revision": str(self.projection.revision(conversation_id) + 1),
                    "public_text_delta": text[offset:offset + 8192]})
        elif kind == "output_binding":
            from row_bot.projection.canonical import exact_assistant_equal
            from row_bot import threads
            native_id = str(payload.get("native_message_id") or "")
            revision = str(payload.get("checkpoint_revision") or "")
            snapshot = self.projection.snapshot(conversation_id)
            target_segment = str(payload.get("segment_id") or handle.segment_id)
            if target_segment in handle.kept_segments:
                target_segment = handle.segment_id  # It holds the first model's words; this answer came after them.
            row_id = f"assistant:live:{handle.pass_id}:{target_segment}"
            live = next((r for r in snapshot["rows"] if r["id"] == row_id), None)
            from row_bot.runtime.checkpoint_reader import open_checkpoint
            native_row = None
            native_text_only = False
            with open_checkpoint(conversation_id, revision) as reader:
                if reader:
                    matches = [record for _, record in reader.records() if record["message_id"] == native_id]
                    if len(matches) == 1:
                        native_row = reader.public_row(matches[0])
                        native_text_only = reader.text_only(matches[0])
            adopted = bool(native_row and native_row["role"] == "assistant" and live
                           and live.get("content_status") != "lazy" and native_row.get("content_status") != "lazy"
                           and native_text_only and not native_row["tool_call_ids"] and not native_row.get("tool_calls_ref")
                           and exact_assistant_equal(live["blocks"], native_row["blocks"]))
            if native_row and native_row["role"] == "assistant" and revision:
                if handle.segment_committed and not payload.get("segment_id"):
                    target_segment = handle.segment_id = admissions.start_segment(handle.pass_id)
                admissions.bind_output(handle.pass_id, target_segment, native_id, revision, snapshot["projection_revision"])
                if target_segment == handle.segment_id:
                    handle.segment_committed = True
                    handle.output_message_id = native_id
                    handle.output_checkpoint_revision = revision
            # The saved answer replaces its live row in one step: a reader never sees both (a reply twice).
            settled_as = str(native_row["id"]) if native_row and native_row["role"] == "assistant" else ""
            self._refresh_checkpoint(conversation_id, settle=(row_id, adopted), settled_as=settled_as)
            from row_bot.application.live_content import discard
            discard(conversation_id, f"live:{handle.pass_id}:{target_segment}")
        elif kind in {"tool_call", "tool_done"}:
            getter = getattr(payload, "get", lambda key, default="": default)
            from row_bot.application.conversation_traces import (
                CARD_SPECIALIZATIONS,
                _public_specialization as public_specialization,
                build_trace_item,
                canonical_group,
                canonical_tool_name,
            )

            raw_tool = str(getter("raw_name") or "")
            design_step = raw_tool if re.fullmatch(r"designer_[a-z_]{1,55}", raw_tool) else ""
            call_id = str(getter("tool_call_id") or getter("id") or "")
            # A live step carries the tool's own name, as its saved step does, never its display name ("🌐
            # Browser"): it reads the same before and after it settles, and the browser's steps group as the
            # browser's, so the chat shows the live browser step (U16). Its result keeps the name its call had.
            names = handle.__dict__.setdefault("tool_names", {})
            own_name = names.get(call_id) or str(getter("runtime_name") or raw_tool or "")
            if call_id and own_name:
                names[call_id] = own_name
            tool_name = canonical_tool_name(own_name or getter("name") or getter("tool_name"))
            if not call_id:
                call_id = hashlib.sha256(
                    f"{handle.pass_id}:{handle.segment_id}:{getter('message_id')}:{tool_name}".encode()
                ).hexdigest()[:32]
            group_name, group_kind = canonical_group(tool_name)
            group_id = f"{handle.segment_id}:{group_kind}:{group_name}"[:256]
            from row_bot.application.conversation_traces import media_prompt, safe_tool_input

            safe_input = safe_tool_input(getter("args") or {})
            result_message_id = str(getter("message_id") or "")
            # The app a call belongs to, read when it starts and kept for its result.
            from row_bot.application.conversation_traces import app_of_tool
            apps = handle.__dict__.setdefault("tool_apps", {})
            if call_id not in apps:
                apps[call_id] = app_of_tool(getter("runtime_name") or raw_tool, getter("args"), words=True)
            app = apps[call_id]
            # A picture's or video's prompt, read when its call starts: it names the output (5.3.3).
            prompts = handle.__dict__.setdefault("media_prompts", {})
            if call_id not in prompts:
                prompts[call_id] = media_prompt(own_name, getter("media_prompt"))
            prompt = prompts[call_id]
            item = build_trace_item(
                item_id=call_id,
                group_id=group_id,
                call_id=call_id,
                call_order=0,
                group_order=0,
                tool_name=tool_name,
                result={
                    "name": tool_name,
                    "content": getter("content") or "",
                    "media": getter("media") or [],
                    "media_error": getter("media_error") or "",
                },
                result_message_id=result_message_id,
                pending=kind == "tool_call",
                external_outcome=str(getter("external_outcome") or ""),
                content_ref=result_message_id if kind == "tool_done" else "",
                safe_input=safe_input,
                args=getter("args"),
                app=app,
                media_prompt=prompt,
                refused=str(getter("refused") or "") if kind == "tool_done" else "",
            )
            self.projection.publish(conversation_id, "tool.activity", {
                "tool_name": tool_name[:128],
                **({"runtime_tool": design_step} if design_step else {}),
                "state": kind, "tool_call_id": call_id,
                "message_id": str(getter("message_id") or ""),
                "pass_id": handle.pass_id, "segment_id": handle.segment_id,
                "item_id": item.item_id, "group_id": item.group_id,
                "group_name": group_name, "group_kind": group_kind,
                "status": item.status, "safe_input": item.safe_input,
                "safe_summary": item.safe_summary,
                "summary_truncated": item.summary_truncated,
                "content_ref": item.content_ref,
                **({"app": dict(app)} if app else {}),
                **({"refused": item.refused} if item.refused else {}),
                **({"specialization": public_specialization(item.specialization)}
                   if item.specialization is not None
                   and item.specialization.kind in CARD_SPECIALIZATIONS | {"request_corrected"}
                   else {})})
            if kind == "tool_done":
                for metadata in getter("media", []) or []:
                    self.projection.publish(conversation_id, metadata["type"], {
                        **metadata["payload"],
                        **({"prompt": prompt} if prompt and metadata["type"] == "media.available" else {}),
                        "tool_call_id": str(getter("tool_call_id") or ""),
                        "message_id": str(getter("message_id") or "")})
                if getter("media_error"):
                    self.projection.publish(conversation_id, "media.error", {"code": "media_unavailable",
                        "tool_call_id": str(getter("tool_call_id") or ""), "message_id": str(getter("message_id") or "")})
        elif kind == "thinking":
            self.projection.publish(conversation_id, "generation.activity", {"state": "thinking"})
        elif kind == "tool_writing" and isinstance(payload, dict):
            from row_bot.application.conversation_traces import canonical_tool_name
            # The tool's own name, as its step carries it: the client words it ("Writing a page"), never as
            # the tool's display name ("📁 Pages").
            self.projection.publish(conversation_id, "generation.activity", {
                "state": "writing", "tool": canonical_tool_name(str(payload.get("name") or ""))[:120],
                "bytes": max(0, int(payload.get("bytes") or 0))})
        elif kind == "tool_progress" and isinstance(payload, dict):
            # A document being read in full, section by section (H4).
            self.projection.publish(conversation_id, "generation.activity", {
                "state": "reading", "tool": str(payload.get("name") or "")[:120],
                "done": max(0, int(payload.get("done") or 0)), "total": max(0, int(payload.get("total") or 0))})
        elif kind in {
            "context_usage",
            "compaction_started",
            "compaction_succeeded",
            "compaction_failed",
        }:
            from row_bot.application.context_status import project_live_usage

            self.projection.publish(
                conversation_id,
                "context.updated",
                project_live_usage(conversation_id, payload, kind),
            )
        elif kind == "interrupt":
            from row_bot.application.approval_projection import project_approval_context, streamed_context
            from row_bot.tasks import create_approval_request
            from row_bot.providers.selection import parse_model_ref
            from row_bot import threads
            parsed = parse_model_ref(handle.model_ref)
            items = payload if isinstance(payload, list) else [payload]
            interrupt_ids = [str(item["__interrupt_id"]) for item in items
                             if isinstance(item, dict) and item.get("__interrupt_id")]
            context = {"model_selection": {"provider_id": parsed[0] if parsed else "", "model_ref": handle.model_ref},
                       "interrupt_ids": interrupt_ids, "interrupt": payload,
                       "checkpoint_revision": threads.get_latest_checkpoint_revision(conversation_id), "pass_id": handle.pass_id,
                       "generation_id": handle.generation_id, "turn_kind": handle.turn_kind}
            public_approval = project_approval_context(payload)
            _, handle.approval_id = create_approval_request(
                handle.pass_id, "", "conversation", public_approval["reason"], resume_kind="conversation",
                source_thread_id=conversation_id, parent_thread_id=conversation_id,
                approval_payload_json=context)
            handle.status = "waiting_approval"
            # What the person allowed for this chat is decided in the approval gate, before any card: every
            # card here is the person's to answer.
            self.projection.publish(conversation_id, "approval.required", {
                "status": "waiting_approval", "approval_id": handle.approval_id,
                **streamed_context(public_approval)})
        elif kind == "provider_refusal":
            handle.refusal = dict(payload)
        elif kind == "error":
            from row_bot.application.turn_failure import failure_reason
            handle.failure_reason = ((handle.refusal or {}).get("message") or _sign_in_reason(handle.refusal)
                                     or failure_reason(str(payload or "")))
            from row_bot.providers.stop_reason import FILTERED
            told = handle.refusal if (handle.refusal or {}).get("code") != FILTERED else None
            self.projection.publish(conversation_id, "generation.error", told or {
                "code": "generation_failed", "message": handle.failure_reason})

    def get_approval(self, approval_id: str, *, whole: bool = False, covers: bool = False) -> dict:
        """A waiting approval as its card shows it, and whether that is ``cut``. *whole*: with every word of what it
        asks and what its files would change, for Review; ``cut`` is then only what Row-Bot itself doesn't have.
        *covers*: with what "Allow in this chat" covers of a command, for a page that knows that field."""
        from row_bot.application.approval_projection import (
            SHORTENED, project_approval_context, waiting_file_changes, whole_cut)
        from row_bot.tasks import _get_conn
        with closing(_get_conn()) as conn:
            row = conn.execute("SELECT * FROM approval_requests WHERE id=?", (approval_id,)).fetchone()
        if row is None:
            raise ClientPlatformError("not_found")
        try:
            context = json.loads(str(row["approval_payload_json"] or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError):
            context = {}
        if not isinstance(context, dict):
            context = {}
        # A delegated agent's request keeps its interrupts as a list, with the
        # reason in words beside them (B162).
        agent_request = row["resume_kind"] == "agent_run"
        interrupt = context.get("interrupts") if agent_request else context.get("interrupt")
        fallback = str((context.get("reason") if agent_request else "") or row["message"] or "")
        full = project_approval_context(interrupt, fallback_reason=fallback, whole=True)
        public_context = full if whole else project_approval_context(interrupt, fallback_reason=fallback)
        changes = waiting_file_changes(interrupt)
        cut = whole_cut(interrupt, full) or not whole and (
            bool(changes) or any(public_context.get(key) != full.get(key) for key in SHORTENED))
        from row_bot.application.approval_grants import approval_kinds, covers_in_words
        asked = context.get("interrupt")
        # Approving an app tool that uses credits already covers it for the chat: there is nothing more to allow.
        once = all(isinstance(item, dict) and item.get("first_in_chat") is True
                   for item in (asked if isinstance(asked, list) else [asked]))
        repeatable = row["resume_kind"] == "conversation" and not once and approval_kinds(asked) is not None
        # "Always allow…" (D1): one action whose card the gate gave a rule scope, still one a rule may cover.
        from row_bot import approval_rules
        rule_eligible = row["status"] == "pending" and approval_rules.from_interrupt(
            context.get("interrupts") if agent_request else context.get("interrupt")) is not None
        return {"id": row["id"], "status": row["status"], "revision": "0" if row["status"] == "pending" else "1",
                "requested_at": row["requested_at"], "repeatable": repeatable, "rule_eligible": rule_eligible,
                "expires_at": row["timeout_at"], "summary": str(row["message"] or "Review the pending action.")[:4096],
                "policy_revision": "1", "action_digest": admissions.keyed_digest(dict(row)),
                # Said only when there is something to say: a page still open from before an update takes no field it
                # doesn't know, so it goes on answering every request that its card shows whole.
                **({"changes": changes} if whole and changes else {}),
                **({"cut": True} if cut else {}),
                **({"covers": words} if covers and repeatable and (words := covers_in_words(asked)) else {}),
                **public_context}

    @staticmethod
    def _only_the_level_changes(conversation_id: str, row: dict, payload: dict) -> bool:
        """Whether a chat's controls are saved with nothing changed but the approval level: a running turn can take
        that up, never another model, agent, mode or thinking."""
        from row_bot.application.workspace_setup import conversation_controls
        controls = conversation_controls(conversation_id, row)
        selection, current = payload.get("model_selection"), controls.get("model_selection")
        return (payload.get("reasoning") is None
                and (not selection or (current or {}).get("model_ref") == selection["model_ref"])
                and str(payload.get("profile_id") or "") == str(controls.get("profile_id") or "")
                and payload["runtime_mode"] == controls["runtime_mode"])

    def claim_legacy_approval(self, approval_id: str, conversation_id: str, approved: bool) -> dict:
        """Consume the same durable approval before the retained renderer resumes."""
        from row_bot.tasks import _get_conn, claim_conversation_approval
        with _COMMAND_LOCK:
            with _get_conn() as conn:
                row = conn.execute("SELECT * FROM approval_requests WHERE id=?", (approval_id,)).fetchone()
            if not row or row["source_thread_id"] != conversation_id:
                raise ClientPlatformError("approval_already_resolved")
            if admissions.deletion_state(conversation_id) != "active":
                raise ClientPlatformError("conversation_deleting")
            if self.registry.active(conversation_id):
                raise ClientPlatformError("generation_active")
            from row_bot.application.reasoning_controls import restore_resume_reasoning
            context = json.loads(row["approval_payload_json"])
            try:
                restore_resume_reasoning({"model_override": context["model_selection"]["model_ref"]},
                                         conversation_id, pass_id=str(context.get("pass_id") or ""))
            except ClientPlatformError as exc:
                if exc.code != "reasoning_snapshot_unavailable":
                    raise
                # A later turn replaced the one that waits on this card: it can never go on, so the card goes.
                _withdraw_turn_approvals(conversation_id, only={approval_id})
                raise ClientPlatformError("approval_expired") from None
            claimed = claim_conversation_approval(approval_id, approved,
                expected_payload=row["approval_payload_json"], expected_timeout=row["timeout_at"])
            if not claimed:
                raise ClientPlatformError("approval_already_resolved")
            return json.loads(claimed["approval_payload_json"])

    def pending_approval_model_ref(self, approval_id: str, conversation_id: str) -> str:
        """Read the frozen selection for the retained client's readiness check."""
        from row_bot.tasks import _get_conn
        with _COMMAND_LOCK, _get_conn() as conn:
            row = conn.execute("SELECT approval_payload_json FROM approval_requests WHERE id=? AND source_thread_id=? "
                               "AND resume_kind='conversation' AND status='pending'", (approval_id, conversation_id)).fetchone()
            if not row:
                raise ClientPlatformError("approval_already_resolved")
            context = json.loads(row["approval_payload_json"])
            return str(context["model_selection"]["model_ref"])

    def _resolve_approval(self, approval_id: str, payload: dict, *,
                          runtime_surface: str = "normal_chat") -> dict:
        with _COMMAND_LOCK:
            return self._resolve_approval_locked(approval_id, payload, runtime_surface=runtime_surface)

    def _resolve_approval_locked(self, approval_id: str, payload: dict, *,
                                 runtime_surface: str = "normal_chat") -> dict:
        from row_bot.tasks import _get_conn, respond_to_approval
        from row_bot.tools.approval_gate import APP_SOURCE
        with _get_conn() as conn:
            row = conn.execute("SELECT * FROM approval_requests WHERE id=?", (approval_id,)).fetchone()
        if not row or row["status"] != "pending":
            raise ClientPlatformError("approval_already_resolved")
        from row_bot import questions
        asked = questions.stored_question(row["approval_payload_json"])
        editing = payload.get("decision") == "edit"
        if editing != (payload.get("edit") is not None) or (editing and (asked is not None
                                                                         or row["resume_kind"] != "conversation")):
            raise ClientPlatformError("approval_edit_invalid")
        answer = _question_answer(asked, payload)
        if row["resume_kind"] == "conversation" and (ending := self._run_still_ending(row)) is not None:
            # The card shows while the run that asked is still ending, and only one run goes at a time: the
            # answer goes on as soon as that run has ended (finish_execution), never refused.
            if ending.pass_id in self._answers_after_end:
                raise ClientPlatformError("approval_already_resolved")
            self._answers_after_end[ending.pass_id] = (approval_id, dict(payload), runtime_surface)
            return {"approval_id": approval_id, "conversation_id": str(row["source_thread_id"]),
                    "status": "accepted"}
        if row["resume_kind"] == "conversation" and asked is not None:
            return self._answer_question_locked(approval_id, row, asked, answer, runtime_surface=runtime_surface,
                                                level_limit=payload.get("level_limit"))
        if row["resume_kind"] == "conversation":
            conversation_id = str(row["source_thread_id"])
            approved = payload.get("decision") == "approve"
            from row_bot.application import client_computer_controls as computer
            stored = computer.approval_context(row["approval_payload_json"])
            edited = _x_post_edit(stored.get("interrupt"), payload) if editing else None
            # A computer the turn was using keeps its session when the turn goes on.
            lease_generation = computer.prepare_approval_resume(
                self, conversation_id, stored, approved=approved, runtime_surface=runtime_surface)
            interrupt = stored.get("interrupt")
            context = self.claim_legacy_approval(approval_id, conversation_id, approved)
            # A card only the person answers is asked by itself (B412): this answer is its own, and what waits
            # beside it (another incognito memory write, say) asks again for itself, so it never ends the turn.
            from row_bot.tools.approval_gate import asked_alone
            alone = asked_alone(interrupt)
            alone_id = str((alone or {}).get("__interrupt_id") or "")
            # So is the answer to what a sandbox waits on: a no is sent there too, and the turn goes on to say what
            # the sandbox did with it, never that it was told no before it was.
            asks_again = (alone_id in context["interrupt_ids"]
                          and (len(context["interrupt_ids"]) > 1 or bool((alone or {}).get("sandbox"))))
            from row_bot.application.conversation_followups import after_approval
            after_approval(conversation_id, approved=approved or asks_again or edited is not None)
            # Answered, by the person or by what they approved for this turn:
            # Buddy stops saying "Needs approval" now, not when the turn ends (B333).
            _buddy(conversation_id, "approval.approved" if approved else "approval.denied",
                   "Approved" if approved else "Edited" if edited else "Denied", approval_id=approval_id)
            if approved and payload.get("scope") in {"turn", "chat"} and alone is None:
                from row_bot.application import approval_grants
                kinds = approval_grants.approval_kinds(interrupt)
                if kinds:
                    approval_grants.grant(conversation_id, kinds, payload["scope"])
            answered = ({"interrupt_ids": [edited[0]], "resume_values": {edited[0]: edited[1]}} if edited
                        else {"interrupt_ids": [alone_id], "resume_values": {alone_id: approved}} if asks_again
                        else {"interrupt_ids": context["interrupt_ids"]})
            result = self._go_on(approval_id, conversation_id, context,
                                 approval_context={"approved": approved, **answered,
                                                   "level_limit": payload.get("level_limit"),
                                                   "pass_id": context.get("pass_id"),
                                                   "paused_generation_id": context.get("generation_id"),
                                                   "generation_id": lease_generation,
                                                   "computer": any(
                                                       isinstance(item, dict) and item.get("tool") == "computer"
                                                       for item in (interrupt if isinstance(interrupt, list) else [interrupt])),
                                                   # An incognito chat's memory write (N11): Don't save.
                                                   "memory": any(
                                                       isinstance(item, dict) and isinstance(item.get("memory_save"), dict)
                                                       for item in (interrupt if isinstance(interrupt, list) else [interrupt])),
                                                   # What the person can ask for instead, said after a no (5.6).
                                                   "way_on": next((
                                                       str(item["after_no"])
                                                       for item in (interrupt if isinstance(interrupt, list) else [interrupt])
                                                       if isinstance(item, dict) and item.get("after_no")), "")})
            return {**result, "approval_id": approval_id}
        if not respond_to_approval(row["resume_token"], payload.get("decision") == "approve", answer=answer,
                                   source=APP_SOURCE):
            raise ClientPlatformError("approval_already_resolved")
        return {"approval_id": approval_id, "status": "completed"}

    def _go_on(self, approval_id: str, conversation_id: str, context: dict, *, approval_context: dict) -> dict:
        """The turn goes on with the person's answer. When it can't start, the answer wasn't used: the card waits
        again, so they can answer it again."""
        from row_bot.workflow_turns import paused_turn_kind
        kind: str | None = paused_turn_kind(conversation_id, context)
        if not kind and not isinstance(context.get("turn_kind"), str):
            kind = None  # Asked before Row-Bot 5.6: the card doesn't say who started its turn.
        try:
            return self._start(conversation_id, {"model_selection": context["model_selection"]}, resume=True,
                               approval_context={**approval_context,
                                                 "turn_kind": kind})
        except ClientPlatformError as exc:
            if exc.code != "generation_failed":  # That one had begun: its turn has ended.
                from row_bot.tasks import unclaim_conversation_approval
                unclaim_conversation_approval(approval_id)
            raise

    def _run_still_ending(self, row: Any) -> Any | None:
        """The run that asked for this card, when it has not yet ended."""
        try:
            pass_id = str(json.loads(row["approval_payload_json"] or "{}").get("pass_id") or "")
        except ValueError:
            return None
        return next((handle for handle in self.registry.active(str(row["source_thread_id"]))
                     if pass_id and handle.pass_id == pass_id), None)

    def _answer_question_locked(self, approval_id: str, row: Any, asked: dict, answer: dict, *,
                                runtime_surface: str, level_limit: str | None = None) -> dict:
        """The person answered (or skipped) Row-Bot's question in a conversation: only the question goes on (N4).

        Never an approval: the turn resumes the question's own interrupt with the answer, and any action asked
        beside it asks again for itself.
        """
        from row_bot import questions
        from row_bot.application import client_computer_controls as computer
        conversation_id = str(row["source_thread_id"])
        stored = computer.approval_context(row["approval_payload_json"])
        try:
            resume_values = questions.resume_values(stored.get("interrupt"), answer)
        except questions.QuestionError:
            raise ClientPlatformError("approval_already_resolved") from None
        answered = questions.outcome(answer) == "answered"
        # A computer the turn was using keeps its session when the turn goes on, as after an approval.
        lease_generation = computer.prepare_approval_resume(self, conversation_id, stored, approved=True,
                                                            runtime_surface=runtime_surface)
        context = self.claim_legacy_approval(approval_id, conversation_id, answered)
        from row_bot.application.conversation_followups import after_approval
        # A goal waiting on its question goes on either way: skipping is not a denial.
        after_approval(conversation_id, approved=True)
        _buddy(conversation_id, "approval.approved" if answered else "approval.denied",
               "Answered" if answered else "Skipped", approval_id=approval_id)
        result = self._go_on(approval_id, conversation_id, context,
                             approval_context={"approved": True, "interrupt_ids": context["interrupt_ids"],
                                               "level_limit": level_limit,
                                               "resume_values": resume_values,
                                               "pass_id": context.get("pass_id"),
                                               "paused_generation_id": context.get("generation_id"),
                                               "generation_id": lease_generation, "computer": False})
        return {**result, "approval_id": approval_id}


client_platform_service = ClientPlatformService()
