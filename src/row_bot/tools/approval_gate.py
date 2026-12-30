"""One place where an action that needs approval gets it, by the approval level.

- **Ask**: the person approves it on the approval card (a LangGraph interrupt).
- **Auto**: the reviewer (``approval_review``) decides first; it approves what
  clearly matches the person's request and otherwise asks the person, with its
  reason on the card.
- **Hands-off**: approved without asking, and recorded.

Some risks are the person's own under Auto, whatever the reviewer would say:
setting Git's identity, posting on X in their name (N7), and a calendar change
that invites or tells other people, its guests (W21).

A workflow's "Always ask me" rule (N9) makes an action the person's own to
approve under every level: the reviewer never decides it, Hands-off never skips
it, and the approval is bound to the exact arguments it was given for
(``person_approval``).

Every decision is recorded on the action's result as its approval line (B235),
so the conversation's activity shows "Approved by the reviewer: …" or "Allowed
by Hands-off". Tools that cannot lead their own result with it get it from
the agent's tool wrapper (``collect_decisions`` / ``with_decisions``).

Each decision is also noted, as data, for the activity log (D1): who decided
(the person, the reviewer, Hands-off, Block) and why. The tool-call middleware
collects the notes (``collect_activity``) and writes one row per call; noting
never changes a decision, a result or what Learning sees.

Under Ask and Auto, a question nobody has decided yet is first checked against
the person's own allowances, before the reviewer: one of their standing
"Always allow" rules (``approval_rules``), then what they allowed for the rest
of the chat or turn ("Allow in this chat", ``approval_grants``). Neither ever
covers an action only the person approves, and a rule never applies in a
conversation other people share. Neither is kept in the call's answer list, so
an allowance switched off while the call waits is decided afresh.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import logging
from collections.abc import Iterable, Iterator, Mapping
from typing import Any, Callable, Literal

from row_bot.refusals import BLOCKED_PREFIX
from row_bot.approval_policy import decision_for_action, normalize_approval_mode

logger = logging.getLogger(__name__)

GateOutcome = Literal["allow", "block", "deny", "take_over"]

# The first line of every approval-gated result, so the model can say whether
# approval was needed, given or refused instead of guessing (B235).
APPROVAL_NOT_NEEDED_SAFE = "Approval: not needed (safe command)"
APPROVAL_NOT_NEEDED_READ_ONLY = "Approval: not needed (read-only)"
APPROVAL_NOT_NEEDED_BY_PERSON = "Approval: not needed (you started it)"
APPROVAL_GIVEN = "Approval: asked; approved by you"
APPROVAL_DENIED = "Approval: asked; denied by you — did not run"
APPROVAL_FULL_AUTONOMY = "Approval: allowed by Hands-off"
APPROVAL_CHANGED = "Approval: asked; what you approved has changed since — did not run"
APPROVAL_ALLOWED_IN_CHAT = "Approval: allowed by you for this chat"
APPROVAL_SANDBOX_USE = "Approval: allowed by you for this sandbox"
REVIEWER_APPROVAL = "Approval: approved by the reviewer"
APPROVAL_REVIEWED_SCRIPT_CHANGED = "Approval: approved by the reviewer; the script changed after the review — did not run"
_APPROVAL_PREFIX = "Approval: "
# Why a person-only card asks: the person's own rule, set on purpose.
PERSON_RULE_REASON = "You asked to approve this yourself."
# An incognito chat's memory write (N11): only the person saves from it, under every level.
INCOGNITO_MEMORY_QUESTION = "Save to memory? This chat is incognito."
INCOGNITO_MEMORY_REASON = "This chat is incognito: only you can save from it to memory."
# A reply Proactive Row-Bot drafted in the background: its words weren't the person's, so only they send it,
# under every level (Hands-off included).
BACKGROUND_DRAFT_REASON = "Row-Bot wrote this reply on its own, so only you can send it."
# A headless run (``row-bot run``) has nobody to ask: what the person would have been asked about is refused, and
# the action's whole result says so (Learning reviewed, 23 Nov). The app's own lines never change.
NO_PERSON_REFUSAL = "Approval: needed; no person is available to approve it in this run — did not run"
_nobody_to_ask = False


@contextlib.contextmanager
def nobody_to_ask() -> Iterator[None]:
    """While a headless run answers every approval with no: each refused action's result is
    :data:`NO_PERSON_REFUSAL` (``refused_for_nobody``)."""

    global _nobody_to_ask
    earlier, _nobody_to_ask = _nobody_to_ask, True
    try:
        yield
    finally:
        _nobody_to_ask = earlier


def asks_nobody() -> bool:
    """A headless run: whatever is asked is answered no, by nobody."""

    return _nobody_to_ask


def refused_for_nobody(notes: Iterable[dict[str, Any]]) -> bool:
    """Whether one tool call's decisions (``collect_activity``) refused what nobody was there to approve."""

    return _nobody_to_ask and any(note.get("stage") == "decided" and note.get("by") == "person"
                                  and note.get("outcome") in {"deny", "changed"} for note in notes)



def approved_by_reviewer(reason: str) -> str:
    """The approval line of an action the reviewer approved under Auto."""

    return f"{REVIEWER_APPROVAL}: {_reason(reason)}"


def allowed_by_rule(words: str) -> str:
    """The approval line of an action one of the person's standing rules allowed."""

    return f"Approval: allowed by your rule: {_reason(words)}"


def after_review(line: str, reason: str) -> str:
    """The person's answer after the reviewer asked them, with the reviewer's reason."""

    return f"{line}. The reviewer asked you: {_reason(reason)}"


def _reason(reason: str) -> str:
    text = " ".join(str(reason or "").split()).rstrip(".")
    return text or "no reason given"


# ── Recording decisions on the result ────────────────────────────────────────

_decisions_var: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar(
    "approval_decisions", default=None
)


@contextlib.contextmanager
def collect_decisions() -> Iterator[list[str]]:
    """Collect the approval lines decided while one tool call runs."""

    decisions: list[str] = []
    token = _decisions_var.set(decisions)
    try:
        yield decisions
    finally:
        _decisions_var.reset(token)


def _record(line: str) -> None:
    decisions = _decisions_var.get()
    if decisions is not None and line:
        decisions.append(line)


def with_decisions(decisions: Iterable[str], result: Any) -> Any:
    """Lead a plain-text result with the approval lines decided for it, unless it has its own."""

    lines = [line[len(_APPROVAL_PREFIX):] if line.startswith(_APPROVAL_PREFIX) else line
             for line in decisions if line]
    if not lines or (isinstance(result, str) and result.startswith(_APPROVAL_PREFIX)):
        return result
    return with_approval(_APPROVAL_PREFIX + "; ".join(dict.fromkeys(lines)), result)


def with_approval(line: str, result: Any) -> Any:
    """Lead a plain-text result with its approval line.

    Structured results (JSON, media markers) are left as they are: the
    transcript reads them as data.
    """

    if not isinstance(result, str) or result.lstrip().startswith(("{", "[", "__")):
        return result
    return f"{line}\n{result}"


# ── Noting decisions for the activity log (D1) ───────────────────────────────

_activity_var: contextvars.ContextVar[list[dict[str, Any]] | None] = contextvars.ContextVar(
    "approval_activity", default=None
)
# Who made the decision ``_decide`` just returned, why, and the rule when one did:
# ("person" | "reviewer" | "hands_off" | "rule" | "chat_grant", reason, rule id).
_decider_var: contextvars.ContextVar[tuple[str, str, str]] = contextvars.ContextVar(
    "approval_decider", default=("", "", ""))
# The action ``_decide`` is deciding, as a standing rule would cover it (None when none may): for its
# allowance, its card and its activity row.
_scope_var: contextvars.ContextVar[Any] = contextvars.ContextVar("approval_rule_scope", default=None)


@contextlib.contextmanager
def collect_activity() -> Iterator[list[dict[str, Any]]]:
    """Collect, for the activity log, the decisions made while one tool call runs (the tool-call middleware)."""

    notes: list[dict[str, Any]] = []
    token = _activity_var.set(notes)
    try:
        yield notes
    finally:
        _activity_var.reset(token)


def _activity_note(stage: str, payload: dict[str, Any], mode: object, **fields: Any) -> None:
    notes = _activity_var.get()
    if notes is None:
        return
    try:
        notes.append({
            "stage": stage,
            "level": normalize_approval_mode(mode),
            "tool": str(payload.get("tool") or ""),
            "label": str(payload.get("label") or "")[:300],
            "description": str(payload.get("description") or "")[:600],
            "risk": "payment" if payload.get("payment") else str(payload.get("risk_class") or payload.get("risk")
                                                                 or "unknown"),
            "person_only": bool(payload.get("person_only")),
            # A payment is never a rule's: it takes no scope, not even one an earlier decision in this context
            # left behind (an allowance pays with no card of its own).
            **(scope.note() if not payload.get("payment") and (scope := _scope_var.get()) is not None else {}),
            **fields,
        })
    except Exception as exc:  # Noting never fails the action.
        logger.debug("The activity log did not see an approval decision (%s)", type(exc).__name__)


# Where a tool result keeps who refused its call, for the chat's row (``refused_by``).
REFUSED_KEY = "platform_refused"
# What the chat's row says of a call whose last decision was a no (``refused_by``): the note's outcome, in the closed
# set the transcript carries. A person who took over themself (``take_over``) refused nothing.
_REFUSED_OUTCOMES = {"block": "block", "deny": "denied", "changed": "changed", "refuse": "policy"}


def refused_by(notes: Iterable[dict[str, Any]]) -> str:
    """Who refused one tool call, from its decisions (``collect_activity``), never from its result's words:
    "block" (the chat's level), "denied" (the person), "changed" (what they approved changed since), "nobody" (a
    headless run) or "policy"; "" when it ran. The last decision counts: a no ends its call."""

    notes = list(notes)
    if refused_for_nobody(notes):
        return "nobody"
    decided = [note for note in notes if note.get("stage") == "decided"]
    if not decided or decided[-1].get("settled"):  # Settled elsewhere: the result says so in its own words.
        return ""
    return _REFUSED_OUTCOMES.get(str(decided[-1].get("outcome") or ""), "")


def refused_by_check(payload: dict[str, Any], reason: str) -> str:
    """*reason*, the result of an action refused without asking by a check of its own (the Developer tools' policy),
    noted as the gate notes its refusals: the activity log and the chat's row say it was refused. In a chat on Block
    the level refused it; elsewhere it is something that never runs."""

    mode = normalize_approval_mode(current_approval_mode())
    _scope_var.set(None)
    if mode == "block":
        _activity_note("decided", payload, mode, outcome="block", by="block", reason="")
    else:
        _activity_note("decided", payload, mode, outcome="refuse", by="policy", reason=str(reason or ""))
    return reason


def note_changed_since(payload: dict[str, Any], *, by: str) -> None:
    """What *by* approved changed before it ran, so it didn't: noted as the person's changed approvals are."""

    _activity_note("decided", payload, current_approval_mode(), outcome="changed", by=by)


def _decided_by(who: str, reason: str = "", rule_id: str = "") -> None:
    _decider_var.set((who, str(reason or ""), str(rule_id or "")))


def decided_by() -> str:
    """Who gave the approval just decided: "person", "reviewer" (Auto), "hands_off", "rule" (the person's standing
    rule) or "chat_grant" (their allowance for this chat); "" when nobody did."""

    return _decider_var.get()[0]


def _asking(payload: dict[str, Any], mode: object, reason: str) -> None:
    """The person is about to be asked: if the call pauses here, its row says "Waiting for you"."""

    _activity_note("asking", payload, mode, reason=str(reason or ""))
    _decided_by("person", reason)


def _note_for_activity(payload: dict[str, Any], mode: object, outcome: str, *, by: str = "") -> None:
    """The decision just made, for the activity log; never part of it (like ``_note_for_learning``)."""

    who, reason, rule_id = _decider_var.get()
    _activity_note("decided", payload, mode, outcome=str(outcome), by=by or who or "person", reason=reason,
                   **({"rule_id": rule_id} if rule_id else {}))


def note_payment_decision(payment: dict[str, Any], *, by: str, outcome: str, reason: str) -> None:
    """A payment decided without a card, for the activity log: an allowance paid it ("allowance", "approve") or
    a limit refused it ("policy", "refuse"). *payment* is the card's own ``payment`` part (its total, never card
    data); the row is the person's alone, so no standing rule learns from it."""

    payload = {"tool": "pay", "label": "Pay", "description": str(payment.get("summary") or ""), "payment": payment,
               "person_only": True}
    _activity_note("decided", payload, current_approval_mode(), outcome=outcome, by=by, reason=str(reason or ""))


def current_approval_mode() -> str:
    """Return the active thread approval level, defaulting to Ask."""

    try:
        from row_bot.agent import get_approval_mode

        return get_approval_mode()
    except Exception:
        from row_bot.approval_policy import DEFAULT_APPROVAL_MODE

        return DEFAULT_APPROVAL_MODE


# ── Each answer bound to its question ────────────────────────────────────────
#
# A LangGraph tool that asks runs again from the start once the person answers,
# and LangGraph hands answers back by position: the first ``interrupt()`` of the
# re-run gets the first answer. Under Auto the reviewer approves some questions
# without a card, and a tool may not ask again what it already has (an app
# already allowed, a tool group already on), so on a re-run positions alone
# would put answers on the wrong questions. So every decision about a question
# is kept in the tool call's answer list under the question's id, in the order
# it was made: the person's answer always sits right after the record of the
# question it answers, and a question uses only its own record and answer. A
# re-run replays the reviewer's verdict instead of asking it again; a question
# with no record of its own is decided afresh.

_RECORD_KEY = "row_bot_approval_question"


def question_id(payload: dict[str, Any]) -> str:
    """A stable id for one approval question: the tool, and what its card says.

    A question bound to its arguments (``binding``) is another question when they change, and so is a
    command whose scripts changed since it was decided (J4: a resumed run never reuses a verdict on the old one).
    """

    import hashlib
    import json

    parts = [str(payload.get("tool") or ""), str(payload.get("label") or ""),
             str(payload.get("description") or "")]
    if payload.get("binding"):
        parts.append(str(payload["binding"]))
    scripts = [f"{item.get('path')}:{item.get('sha256')}" for item in payload.get("review_files") or ()
               if isinstance(item, dict)]
    if scripts:
        parts.append(json.dumps(scripts))
    raw = json.dumps(parts, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:32]


# ── The person's own approval, bound to its arguments ────────────────────────


def call_binding(tool: str, arguments: Any, media: Iterable[str] = ()) -> str:
    """The hash an approval is bound to: the tool, its exact arguments and its media's contents."""

    import hashlib
    import json

    raw = json.dumps([str(tool or ""), arguments, sorted(str(item) for item in media)],
                     sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


def bound_answer(approved: bool, binding: str) -> dict[str, Any]:
    """The answer a person's decision resumes a bound question with."""

    return {"approved": bool(approved), "binding": str(binding)}


def _bound_outcome(response: Any, binding: str) -> str:
    """'allow' only for the person's approval of exactly this binding; 'changed' for an approval of
    other details; else 'deny' (a plain True never counts: nobody but the person answers these)."""

    if not isinstance(response, dict) or response.get("approved") is not True or not response.get("binding"):
        return "deny"
    return "allow" if response["binding"] == binding else "changed"


_approved_call_var: contextvars.ContextVar[str] = contextvars.ContextVar("approved_call", default="")


def in_approved_call() -> bool:
    """Whether the person approved this whole call by its arguments: a card it would show itself isn't shown."""
    return bool(_approved_call_var.get())


@contextlib.contextmanager
def approved_by_person(binding: str) -> Iterator[None]:
    """While one call the person approved runs: what it asks inside is already approved by them."""

    token = _approved_call_var.set(str(binding))
    try:
        yield
    finally:
        _approved_call_var.reset(token)


def person_approval(
    payload: dict[str, Any],
    *,
    binding: str,
    reason: str = PERSON_RULE_REASON,
    approval_callback: Callable[[dict[str, Any]], Any] | None = None,
    learn: bool = False,
) -> tuple[bool, str]:
    """Ask the person themselves, whatever the level: (approved, its approval line).

    The reviewer never decides it and Hands-off never skips it. It is approved only by
    the person's answer for exactly *binding*; an answer for other details never
    runs it, and changed arguments are a new question, asked again. *learn* lets
    Learning (preview) read the decision (payments only, for now).
    """

    payload = {**payload, "person_only": True, "binding": str(binding)}
    response, _line = _decide(payload, approval_mode=current_approval_mode(), approval_callback=approval_callback,
                              person_only=reason)
    outcome = _bound_outcome(response, binding)
    line = {"allow": APPROVAL_GIVEN, "changed": APPROVAL_CHANGED}.get(outcome, APPROVAL_DENIED)
    _record(line)
    _note_for_activity(payload, current_approval_mode(), outcome)
    if learn:
        _note_for_learning(payload, current_approval_mode(), response, line)
    return outcome == "allow", line


def approval_not_used(payload: dict[str, Any]) -> None:
    """The person's answer came too late: what it was for had been settled elsewhere. The tool's result says so in its
    own words, with no line that it was approved or denied, and the activity log never says a yes was used."""

    decisions = _decisions_var.get()
    if decisions and decisions[-1] in {APPROVAL_GIVEN, APPROVAL_DENIED}:
        decisions.pop()
    _activity_note("decided", {**payload, "person_only": True}, current_approval_mode(), outcome="changed", by="person",
                   settled=True)


def note_sandbox_use(sandbox: str, what: str) -> str:
    """Something Row-Bot did by itself in a sandbox the person lets it use (``sandbox_use``): the result's approval
    line, and a row in the activity log saying what, in plain words."""

    payload = {"tool": "sandbox", "label": f"Used {sandbox}", "description": what, "person_only": True}
    _scope_var.set(None)
    _record(APPROVAL_SANDBOX_USE)
    _activity_note("decided", payload, current_approval_mode(), outcome="allow", by="chat_grant",
                   reason=f"You let Row-Bot use {sandbox} in this chat.")
    return APPROVAL_SANDBOX_USE


def person_answer(card: dict[str, Any], *, binding: str) -> Any:
    """The person's answer to a question card, only for exactly *binding* (what the question was made from).

    For a question built from something read again when the turn goes on: one that changed meanwhile is asked
    afresh, and the choice made on the old card is never used for it. Never an approval.
    """

    noted = _activity_var.set(None)  # A question's pause is no approval's row in the activity log.
    try:
        return _decide({"tool": str(card.get("tool") or ""), "label": "Question", "binding": str(binding)},
                       approval_mode=current_approval_mode(),
                       approval_callback=lambda asked: _interrupt({**card, "changed": asked.get("changed") is True}),
                       person_only="Only you can answer this.")[0]
    finally:
        _activity_var.reset(noted)


def note_payment_chat() -> str:
    """Mark the running chat (and the one a delegated Agent's thread was started from) as one where a payment
    was asked about, before any card shows: Learning records nothing of it from then on. The running chat's id
    ("" outside one)."""

    from row_bot import threads
    from row_bot.agent import get_current_thread_id

    chat_id = str(get_current_thread_id() or "")
    threads.mark_payment_asked(chat_id)
    return chat_id


def in_chat_app() -> bool:
    """Whether the running conversation is one in a chat app (Telegram, WhatsApp, Slack …), not Row-Bot's own."""

    from row_bot.agent import get_current_runtime_surface

    return str(get_current_runtime_surface() or "") in {"channel", "approval"}


def app_only_card(payload: Any) -> bool:
    """Whether a card (or a stored approval request holding one) is a payment's, answered only in the app (D3)."""

    if isinstance(payload, str):
        try:
            payload = json.loads(payload or "{}")
        except ValueError:
            return False
    if not isinstance(payload, Mapping):
        return False
    if payload.get("app_only"):
        return True
    items: list[Any] = []
    for key in ("interrupt", "interrupts"):
        value = payload.get(key)
        items += value if isinstance(value, list) else [value]
    return any(isinstance(item, Mapping) and item.get("app_only") for item in items)


def payment_approval(
    payload: dict[str, Any],
    *,
    binding: str,
    blocked_message: str,
    cancelled_message: str,
    approval_callback: Callable[[dict[str, Any]], Any] | None = None,
) -> tuple[str | None, str]:
    """Money always asks the person (PAY0): (refusal or None to go ahead, its approval line).

    For everyone and under every level: neither the reviewer nor Hands-off answers it, no standing rule or
    "allow in this chat" covers it, and the answer holds only for exactly *binding*. Block still refuses.
    The card says so in its own words (a person-only card shows no reviewer's reason).
    """

    note_payment_chat()
    mode = current_approval_mode()
    if decision_for_action(normalize_approval_mode(mode)) == "block":
        resolve_approval_line(payload, approval_mode=mode)  # Noted as Block's decision.
        return blocked_message, ""
    if in_chat_app():
        return (f"Not paid: {APP_ONLY_PAYMENTS} Tell the person to open Row-Bot to pay; don't look for another way "
                "to pay."), ""
    description = f"{str(payload.get('description') or '').rstrip()}\n{PAYMENT_REASON}".strip()
    card = {**payload, "description": description, "risk_class": "high", "app_only": True}
    approved, line = person_approval(card, binding=binding, reason=PAYMENT_REASON,
                                     approval_callback=approval_callback, learn=True)
    return (None, line) if approved else (with_approval(line, cancelled_message), line)


def asked_alone(interrupt: Any) -> dict[str, Any] | None:
    """The card a step's waiting approvals ask first and by itself: the first only the person answers.

    Such an answer is bound to exactly what its card showed, so it never shares a card with another
    action: two memory writes of an incognito chat (N11) made in one step are two cards, one after
    the other (B412). What waits beside it asks again, each for itself, once it is answered.
    """
    items = interrupt if isinstance(interrupt, list) else [interrupt]
    return next((item for item in items
                 if isinstance(item, dict) and item.get("person_only") and item.get("binding")), None)


def _is_record(value: Any) -> bool:
    return isinstance(value, dict) and _RECORD_KEY in value


def _has_record(ledger: "_Ledger", payload: dict[str, Any]) -> bool:
    """Whether this question was already decided once in this tool call (a reviewer's verdict, a card)."""

    question = question_id(payload)
    return any(_is_record(entry) and entry.get(_RECORD_KEY) == question for entry in ledger.kept)


def card_was_shown(payload: dict[str, Any] | None = None) -> bool:
    """Whether this tool call already put a card (*payload*'s, or any) to the person: it runs again now that they
    have answered.

    A tool that lets an action through before it reaches the gate (a new file under Auto) must not on such a
    re-run: the person may have changed the level while the card waited, and their answer decides.
    """

    ledger = _ledger()
    question = question_id(payload) if payload is not None else ""
    return ledger is _UNKNOWN_LEDGER or (isinstance(ledger, _Ledger) and _person_was_asked(ledger, question))


def answers_card(payload: dict[str, Any]) -> bool:
    """Whether this tool call runs again after putting *payload*'s card to the person. False when that can't be told."""

    ledger = _ledger()
    return isinstance(ledger, _Ledger) and _person_was_asked(ledger, question_id(payload))


def _person_was_asked(ledger: "_Ledger", question: str = "") -> bool:
    return any(_asked_the_person(entry) and question in {"", entry.get(_RECORD_KEY)} for entry in ledger.kept)


def _asked_the_person(record: Any) -> bool:
    return _is_record(record) and record.get("review") not in {"approve", "hands_off"}


class _Ledger:
    """One tool call's answer list as LangGraph keeps it, read the way ``interrupt()`` reads it."""

    def __init__(self, scratchpad: Any, send: Callable[[list[tuple[str, Any]]], None], resume_key: str) -> None:
        self._scratchpad = scratchpad
        self._send = send
        self._resume_key = resume_key

    @property
    def kept(self) -> list[Any]:
        return self._scratchpad.resume

    def _keep(self) -> None:
        self._send([(self._resume_key, self._scratchpad.resume)])

    def advance(self) -> int:
        """Take the next place in the list (the one the next ``interrupt()`` would have read)."""

        index = self._scratchpad.interrupt_counter()
        self._keep()
        return index

    def append(self, entry: Any) -> None:
        self._scratchpad.resume.append(entry)
        self._keep()

    def take_waiting_answer(self) -> Any:
        """Take the answer given since the last pause, if no card in this run has taken it yet (else None)."""

        return self._scratchpad.get_null_resume(True)


_UNKNOWN_LEDGER = object()


def _ledger() -> _Ledger | object | None:
    """This tool call's ledger; None outside a graph task; ``_UNKNOWN_LEDGER`` if LangGraph changed."""

    try:
        from langgraph._internal._constants import CONFIG_KEY_SCRATCHPAD, CONFIG_KEY_SEND, RESUME
        from langgraph.config import get_config
    except Exception:
        return _UNKNOWN_LEDGER
    try:
        configurable = get_config().get("configurable") or {}
    except RuntimeError:
        return None  # Not inside a run: nothing can be waiting.
    scratchpad = configurable.get(CONFIG_KEY_SCRATCHPAD)
    if scratchpad is None:
        return None  # Not a graph task (a tool called on its own): nothing to resume.
    send = configurable.get(CONFIG_KEY_SEND)
    if send is None or not all(hasattr(scratchpad, name) for name in
                               ("interrupt_counter", "resume", "get_null_resume")):
        return _UNKNOWN_LEDGER
    return _Ledger(scratchpad, send, RESUME)


# ── The decision ─────────────────────────────────────────────────────────────


def _interrupt(payload: dict[str, Any]) -> Any:
    from langgraph.types import interrupt

    return interrupt(payload)


def _person_line(mode: str, response: Any, reason: str) -> str:
    """The line for the person's answer: empty under Ask (callers keep their own), with the reviewer's reason."""

    if mode != "auto":
        return ""
    line = APPROVAL_GIVEN if response is True else APPROVAL_DENIED
    return after_review(line, reason) if reason else line


def _record_of(payload: dict[str, Any], review: str | None, reason: str = "") -> dict[str, Any]:
    """The answer list's record of a question; one bound to its arguments keeps its tool, to tell it changed."""

    return {_RECORD_KEY: question_id(payload), "review": review, "reason": reason,
            **({"bound": str(payload.get("tool") or "")} if payload.get("binding") else {})}


def _with_review(payload: dict[str, Any], reason: str, mode: str) -> dict[str, Any]:
    """The card the person is asked with: the reviewer's reason, and the scope a rule from it would cover."""

    card = {**payload, "review": {"decision": "ask", "reason": reason}} if reason else payload
    if reason and mode != "auto" and not payload.get("person_only"):
        # Only Auto has a reviewer: at another level the card never says one asked.
        card["review"]["by"] = "rule"
    scope = _scope_var.get()
    return {**card, "always_allow": scope.card()} if scope is not None else card


def _rule_scope(payload: dict[str, Any], risks: Iterable[str], person_only: str) -> Any:
    """The action as a standing rule would cover it, or None (never an error: then no rule applies)."""

    try:
        from row_bot import approval_rules

        return approval_rules.candidate(payload, risks, person_only=bool(person_only))
    except Exception as exc:
        logger.debug("No rule scope for this action (%s)", type(exc).__name__)
        return None


def _conversations_here() -> list[str]:
    """This conversation, and the ones behind it when this is a helper agent's: where a chat grant counts."""

    try:
        from row_bot.approval_rules import conversations_here

        return conversations_here()
    except Exception as exc:
        logger.debug("No conversation for a chat grant (%s)", type(exc).__name__)
        return []


def _allowance(payload: dict[str, Any], mode: str, risks: tuple[str, ...]) -> str:
    """The approval line when one of the person's own allowances covers this action under Ask or Auto, else ''.

    Their standing rule first, then what they allowed for the rest of this chat or turn. Never an action only
    the person approves: the gate's caller has already ruled those out, and their risks are checked here.
    """

    if mode not in {"approve", "auto"} or payload.get("person_only") or any(risk in _PERSON_ONLY_RISKS
                                                                             for risk in risks):
        return ""
    scope = _scope_var.get()
    if scope is not None:
        from row_bot import approval_rules

        rule = approval_rules.match(scope)  # Fails closed: an unreadable store matches nothing.
        if rule is not None:
            _decided_by("rule", "", rule.rule_id)
            approval_rules.note_used(rule.rule_id)
            return allowed_by_rule(rule.words)
    try:
        from row_bot.application import approval_grants

        if any(approval_grants.granted(conversation, payload) for conversation in _conversations_here()):
            _decided_by("chat_grant")
            return APPROVAL_ALLOWED_IN_CHAT
    except Exception as exc:
        logger.debug("Chat grants unavailable; asking (%s)", type(exc).__name__)
    return ""


def first_in_chat(payload: dict[str, Any]) -> dict[str, Any]:
    """The card of an app tool that uses credits: a yes covers it for the rest of this chat, and the card says so.

    The card stays an ordinary one (a yes covers that call alone) where nothing may be allowed for a chat: its kind
    always asks, other people share the conversation, or a workflow runs in it with nobody there.
    """

    card = {**payload, "grant_kind": f"spends:{payload.get('tool') or ''}"}
    try:
        from row_bot.agent import is_background_workflow
        from row_bot.application.approval_grants import approval_kinds
        from row_bot.approval_rules import shared_here

        if is_background_workflow() or not _conversations_here() or shared_here() or not approval_kinds(card):
            return payload
    except Exception as exc:
        logger.debug("No chat to allow this for; asking each time (%s)", type(exc).__name__)
        return payload
    said = "If you approve, Row-Bot won't ask again for this in this chat."
    return {**card, "first_in_chat": True, "description": f"{payload.get('description') or ''}\n{said}".strip()}


def approved_first(payload: dict[str, Any]) -> None:
    """The person approved a ``first_in_chat`` card: the same tool runs without asking for the rest of the chat.

    Only the person's own answer counts: the reviewer's covers its one call, and Hands-off asks nothing."""

    if payload.get("first_in_chat") is not True or decided_by() != "person":
        return
    from row_bot.application import approval_grants

    # The chat itself, also when a helper of it asked: the chat's other helpers don't ask again.
    kinds, conversations = approval_grants.approval_kinds(payload), _conversations_here()
    if kinds and conversations:
        approval_grants.grant(conversations[-1], kinds, "chat")


def _decide(
    payload: dict[str, Any],
    *,
    approval_mode: object,
    risks: Iterable[str] = (),
    approval_callback: Callable[[dict[str, Any]], Any] | None = None,
    person_only: str = "",
) -> tuple[Any, str]:
    """(the answer, its approval line) for an action that needs approval under the level.

    The answer is True when the level gave it; otherwise the person's own
    (True, False or "take over"). The line is empty when the person answered
    under Ask (callers keep their own lines for that). *person_only*: why only
    the person may answer (their own rule); no level answers it for them.
    """

    mode = normalize_approval_mode(approval_mode)
    _decided_by("")
    _scope_var.set(None)
    risks = tuple(risks)
    if not person_only:
        # Money (PAY0) and a download asked for in a chat are the person's own under every level, Hands-off too.
        person_only = next((reason for risk, reason in _PERSON_EVERY_LEVEL.items() if risk in risks), "")
    if not person_only and _approved_call_var.get():
        _decided_by("person")
        return True, APPROVAL_GIVEN  # Inside a call the person approved with its exact details.
    ledger = _ledger()
    if mode == "full" and not person_only and ledger is None:
        _decided_by("hands_off")
        return True, APPROVAL_FULL_AUTONOMY  # No call that could run again: nothing to keep.
    # Once this call put a card to the person, their answer decides that card at every level: Hands-off turned on
    # while it waited covers only what comes after it (``_decide_in_graph``).
    answered = isinstance(ledger, _Ledger) and _person_was_asked(ledger)
    if mode in {"approve", "auto"} or answered:
        _scope_var.set(_rule_scope(payload, risks, person_only))
    ask = approval_callback or _interrupt
    if ledger is _UNKNOWN_LEDGER:
        # LangGraph changed how it keeps answers: the person decides every question, in order, so
        # none can take another's answer.
        logger.warning("Approval answers can't be bound to their questions here; asking the person")
        _asking(payload, mode, person_only)
        response = ask(_with_review(payload, person_only, mode))
        return response, _person_line(mode, response, person_only)
    if not person_only and not (isinstance(ledger, _Ledger) and _has_record(ledger, payload)):
        # The person's own allowance, before the reviewer. It is never kept in the answer list, so one switched
        # off while the call waits is decided afresh; and a question already put to the reviewer or the person
        # keeps that answer.
        line = _allowance(payload, "approve" if mode == "full" and answered else mode, risks)
        if line:
            return True, line
    if isinstance(ledger, _Ledger):
        return _decide_in_graph(payload, mode=mode, risks=risks, ask=ask, ledger=ledger, person_only=person_only)
    return _decide_afresh(payload, mode=mode, risks=risks, ask=ask, ledger=None, person_only=person_only)


def _decide_in_graph(payload: dict[str, Any], *, mode: str, risks: Iterable[str],
                     ask: Callable[[dict[str, Any]], Any], ledger: _Ledger,
                     person_only: str = "") -> tuple[Any, str]:
    """Decide one question of a graph task by its own record, if it has one; else afresh."""

    question = question_id(payload)
    kept = ledger.kept
    passed = False  # Whether a card this run hasn't reached was passed over.
    bound = payload.get("binding") and str(payload.get("tool") or "")
    index = ledger.advance()
    while index < len(kept):
        entry = kept[index]
        if _is_record(entry) and entry.get(_RECORD_KEY) == question:
            reason = str(entry.get("reason") or "")
            if entry.get("review") == "approve":
                if mode in {"auto", "full"} and not person_only:
                    _decided_by("reviewer", reason)
                    return True, approved_by_reviewer(reason)  # The reviewer's verdict, never asked again.
                # The level is stricter now than when the reviewer approved it: ask afresh.
            elif entry.get("review") == "hands_off":
                if mode == "full" and not person_only:
                    _decided_by("hands_off")
                    return True, APPROVAL_FULL_AUTONOMY
                # The level is stricter now: ask afresh.
            elif index + 1 >= len(kept) or not _is_record(kept[index + 1]):
                # The person was asked: their answer is the next entry (or waiting), and is this question's.
                _asking(payload, mode, reason)
                response = ask(_with_review(payload, reason, mode))
                if _is_record(response):  # Never another question's record taken as an answer.
                    response = False
                return response, _person_line(mode, response, reason)
        # Another question's entry (one this run didn't ask again), or an answer kept for none: pass it.
        passed = passed or _asked_the_person(entry)
        if bound and _asked_the_person(entry) and entry.get("bound") == bound:
            payload = {**payload, "changed": True}  # This question as it was when they answered: its card says so.
        index = ledger.advance()
    if index != len(kept):
        # Can't happen while every card reads the list in order; if it does, no kept or waiting answer
        # is used: the question is decided afresh, without a record.
        logger.warning("Approval answers are out of step with this tool call; asking afresh")
        ledger.take_waiting_answer()
        return _decide_afresh(payload, mode=mode, risks=risks, ask=ask, ledger=None, person_only=person_only)
    if mode == "full" and not person_only and not passed:
        # Every card so far has had its answer; this is what comes after them, which Hands-off covers. (One passed
        # over asked about something else: this may be that action, changed, so the person is asked again below.)
        ledger.append(_record_of(payload, "hands_off"))
        _decided_by("hands_off")
        return True, APPROVAL_FULL_AUTONOMY
    if kept and _asked_the_person(kept[-1]):
        # The run paused at that question and hasn't reached it this time: the answer given since is
        # that question's own, so it goes right after it, where that question will find it.
        waiting = ledger.take_waiting_answer()
        if waiting is not None:
            ledger.append(waiting)
            index = ledger.advance()
    elif ledger.take_waiting_answer() is not None:
        # An answer given to a card this run no longer shows (or from before answers were bound to
        # their questions): it isn't this question's, so it is set aside and this question is asked.
        logger.info("An answer for a card no longer shown was set aside; asking this question afresh")
    return _decide_afresh(payload, mode=mode, risks=risks, ask=ask, ledger=ledger, person_only=person_only)


GIT_IDENTITY_RISK = "sets the name and email Git records on commits, which only the person can choose"
X_POST_RISK = "posts, replies, quotes or deletes on X as one of the person's accounts, which only the person approves"
SYSTEM_INSTALL_RISK = "installs software on this computer for everyone, outside Row-Bot, which only the person decides"
SECURITY_CAPABILITY_RISK = ("turns on a tool that acts on this computer (commands, files, the browser, the screen or "
                            "MCP apps), which only the person decides")
CALENDAR_GUESTS_RISK = ("invites other people to an event, or tells its guests of a change or cancellation, "
                        "which only the person approves")
PAYMENT_RISK = "pays, buys, books or moves money, which only the person approves"
PAYMENT_REASON = "Only you can approve payments."
# Row-Bot downloading or installing one of its own tools on the way (Python, ffmpeg, its browser, a voice, an update
# of itself): the owner's "Always ask", 29 Dec 2026. Under Auto the reviewer never answers it; Hands-off runs it.
# What the model's own command installs in its folder (pip install) is the command's, and stays with the reviewer.
OWN_DOWNLOAD_RISK = "downloads or installs one of Row-Bot's own tools on this computer, which only the person decides"
OWN_DOWNLOAD_REASON = "Only you can decide what Row-Bot downloads for itself."
# Row-Bot starting a download because the person asked in a chat (row_bot_update_setting's download rows).
ASKED_DOWNLOAD_RISK = "downloads software or models to this computer, which only the person approves"
ASKED_DOWNLOAD_REASON = "Only you can approve a download."
# Payments are approved in Row-Bot's own app only (D3): a chat app's "yes" could come from whoever holds the phone
# or the account, so no payment card is asked there and none is answered from there.
APP_ONLY_PAYMENTS = "Row-Bot asks for payments only in its own app, never in a chat app like this one."
# Who answers an approval request in Row-Bot's own app (``tasks.respond_to_approval``); a chat app names itself.
APP_SOURCE = "web"
# What the model is told when the person says no to a payment card.
SAID_NO_TO_PAYING = "The person said no; Row-Bot didn't pay. Don't look for another way to pay unless they ask."
# Risks the Auto reviewer never accepts for the person: they go straight to the person's card.
_PERSON_ONLY_RISKS = {GIT_IDENTITY_RISK: "Only you can choose the name and email your commits are from.",
                      X_POST_RISK: "Only you can approve what goes out on X in your name.",
                      SYSTEM_INSTALL_RISK: "Only you can decide what software is installed on this computer.",
                      SECURITY_CAPABILITY_RISK: "Only you can turn on a tool that acts on this computer.",
                      CALENDAR_GUESTS_RISK: "Only you can approve what your calendar sends to other people.",
                      PAYMENT_RISK: PAYMENT_REASON,
                      OWN_DOWNLOAD_RISK: OWN_DOWNLOAD_REASON,
                      ASKED_DOWNLOAD_RISK: ASKED_DOWNLOAD_REASON}
# Of those, the ones no level answers for the person, Hands-off included.
_PERSON_EVERY_LEVEL = {PAYMENT_RISK: PAYMENT_REASON, ASKED_DOWNLOAD_RISK: ASKED_DOWNLOAD_REASON}


def _decide_afresh(payload: dict[str, Any], *, mode: str, risks: Iterable[str], ask: Callable[[dict[str, Any]], Any],
                   ledger: _Ledger | None, person_only: str = "") -> tuple[Any, str]:
    """Decide a question nobody has decided yet: the reviewer first under Auto, then the person.

    A person-only question (the person's own rule) goes straight to the person under every level.
    """

    reason = ""
    risks = tuple(risks)
    if not person_only and mode == "auto":
        person_only = next((_PERSON_ONLY_RISKS[risk] for risk in risks if risk in _PERSON_ONLY_RISKS), "")
    if person_only:
        reason = person_only
        if ledger is not None:
            ledger.append(_record_of(payload, "ask", reason))
    elif mode == "auto":
        from row_bot.approval_review import review

        verdict = review(payload, risks=risks)
        reason = verdict.reason
        if ledger is not None:
            ledger.append(_record_of(payload, "approve" if verdict.approved else "ask", reason))
        if verdict.approved:
            _decided_by("reviewer", reason)
            return True, approved_by_reviewer(reason)
    elif ledger is not None:
        ledger.append(_record_of(payload, None))
    _asking(payload, mode, reason)
    response = ask(_with_review(payload, reason, mode))
    return response, _person_line(mode, response, reason)


def request_approval(
    payload: dict[str, Any],
    *,
    approval_mode: object = None,
    risks: Iterable[str] = (),
    approval_callback: Callable[[dict[str, Any]], Any] | None = None,
) -> Any:
    """Get the approval an action needs, by the level; the answer, as ``interrupt()`` returns it.

    For callers that already know the action needs approval (a Developer push,
    a settings change). True when Hands-off or the reviewer gave it, else
    the person's answer. The decision is recorded on the tool's result.
    ``risks``: the risk flags the caller already worked out, in plain words,
    for the reviewer.
    """

    mode = current_approval_mode() if approval_mode is None else approval_mode
    response, line = _decide(payload, approval_mode=mode, risks=risks, approval_callback=approval_callback)
    _record(line)
    _note_for_learning(payload, mode, response, line)
    _note_for_activity(payload, mode, _outcome(response))
    return response


def _note_for_learning(payload: dict[str, Any], mode: object, response: Any, line: str, *,
                       blocked: bool = False) -> None:
    """Learning (preview) reads the decision made here; it never takes part in it (E8).

    Off: one cached check, nothing else imported.
    """

    from row_bot import learning

    if not learning.is_enabled():
        return
    try:
        from row_bot.agent import note_learning_approval

        note_learning_approval(payload, mode, response, line, blocked=blocked)
    except Exception as exc:
        logger.debug("Learning did not see an approval decision (%s)", type(exc).__name__)


def _outcome(response: Any) -> GateOutcome:
    if response is True:
        return "allow"
    if str(response or "").strip().casefold() == "take over":
        return "take_over"
    return "deny"


def resolve_approval_line(
    payload: dict[str, Any],
    *,
    approval_mode: object,
    read_only: bool = False,
    risks: Iterable[str] = (),
    approval_callback: Callable[[dict[str, Any]], Any] | None = None,
) -> tuple[GateOutcome, str]:
    """Resolve one action through the shared levels: its outcome and approval line."""

    decision = decision_for_action(normalize_approval_mode(approval_mode), read_only=read_only)
    if decision == "allow":
        return "allow", APPROVAL_NOT_NEEDED_READ_ONLY
    if decision == "block":
        _note_for_learning(payload, approval_mode, False, "", blocked=True)
        _decided_by("block")
        _scope_var.set(None)
        _note_for_activity(payload, approval_mode, "block", by="block")
        return "block", ""
    response, line = _decide(payload, approval_mode=approval_mode, risks=risks,
                             approval_callback=approval_callback)
    outcome = _outcome(response)
    if not line:
        line = APPROVAL_GIVEN if outcome == "allow" else APPROVAL_DENIED
    _record(line)
    _note_for_learning(payload, approval_mode, response, line)
    _note_for_activity(payload, approval_mode, outcome)
    return outcome, line


def resolve_approval(
    payload: dict[str, Any],
    *,
    approval_mode: object,
    read_only: bool = False,
    risks: Iterable[str] = (),
    approval_callback: Callable[[dict[str, Any]], bool | str] | None = None,
) -> GateOutcome:
    """Resolve one action through the shared Block/Ask/Auto/Hands-off levels.

    The optional callback keeps deterministic subsystem tests independent from
    LangGraph. Shipped callers omit it and use the normal graph interrupt.
    """

    outcome, _line = resolve_approval_line(
        payload,
        approval_mode=approval_mode,
        read_only=read_only,
        risks=risks,
        approval_callback=approval_callback,
    )
    return outcome


def approval_check(
    payload: dict[str, Any],
    *,
    read_only: bool = False,
    risks: Iterable[str] = (),
    blocked_message: str | None = None,
    cancelled_message: str = "Action cancelled by user.",
) -> tuple[str | None, str]:
    """Resolve one action: its refusal (None when it may run) and approval line.

    A tool that runs the action leads its result with the line; a refusal
    after a denial already carries it.
    """

    mode = current_approval_mode()
    decision, line = resolve_approval_line(
        payload,
        approval_mode=mode,
        read_only=read_only,
        risks=risks,
    )
    if decision == "allow":
        return None, line
    label = str(payload.get("label") or payload.get("tool") or "Action")
    if decision == "block":
        return blocked_message or (
            f"{BLOCKED_PREFIX}{label} is unavailable while this thread is in Block approval mode."
        ), ""
    return with_approval(line, cancelled_message), line


def gate_action(
    payload: dict[str, Any],
    *,
    read_only: bool = False,
    risks: Iterable[str] = (),
    blocked_message: str | None = None,
    cancelled_message: str = "Action cancelled by user.",
) -> str | None:
    """Return None when the action may run, otherwise a user-facing refusal."""

    refusal, _line = approval_check(
        payload,
        read_only=read_only,
        risks=risks,
        blocked_message=blocked_message,
        cancelled_message=cancelled_message,
    )
    return refusal
