"""
Row-Bot – Shared Approval / Interrupt Helpers
=============================================
Centralised logic used by *all* channels to:

* **Resume** a paused agent graph after user approval/denial
* **Format** interrupt details as plain text
* **Extract** interrupt IDs for multi-interrupt resume
* **Classify** user text as approval / denial / unrelated

Any new channel adapter only needs to import these helpers rather than
re-implementing the resume logic.
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from collections import Counter, deque
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from row_bot.approval_messages import ApprovalText, approval_words
from row_bot.channels.agent_output import take_back_if_withdrawn

log = logging.getLogger("row_bot.channels.approval")


# ── Agent resume ─────────────────────────────────────────────────────

def resume_agent_sync(
    config: dict,
    approved: bool,
    *,
    interrupt_ids: list[str] | None = None,
) -> tuple[str, Any, list]:
    """Resume a paused agent graph after interrupt approval/denial.

    Mirrors the event-collection logic of each channel's
    ``_run_agent_sync`` but calls ``agent_mod.resume_stream_agent``
    instead of ``stream_agent``.

    Returns ``(answer_text, new_interrupt_data_or_None, captured_images)``.
    """
    import row_bot.agent as agent_mod
    from row_bot.channels.runtime import level_for_config
    from row_bot.tools import registry as tool_registry

    enabled = [t.name for t in tool_registry.get_enabled_tools()]
    config = {
        **config,
        "configurable": {
            **(config.get("configurable") or {}),
            "runtime_surface": "approval",
            "runtime_mode": "agent",
            **level_for_config(config, "approval"),
        },
    }
    answer_tokens: list[str] = []
    interrupt_data: Any = None

    for event_type, payload in agent_mod.resume_stream_agent(
        enabled, config, approved, interrupt_ids=interrupt_ids
    ):
        if event_type == "token":
            answer_tokens.append(payload)
        elif event_type == "interrupt":
            interrupt_data = payload
        elif event_type == "provider_refusal":
            take_back_if_withdrawn(answer_tokens, payload)
        elif event_type == "done":
            if payload and not answer_tokens:
                answer_tokens.append(payload)

    answer = "".join(answer_tokens).strip()
    return answer, interrupt_data, []


# ── Interrupt formatting ─────────────────────────────────────────────

def asked_words(data: Any) -> ApprovalText:
    """All that a waiting request says, for a chat app to show (``approval_words``)."""
    return approval_words(asked_now(data))


def pushed_words(heading: str, config: dict) -> ApprovalText:
    """A helper's request as Row-Bot pushes it to a chat app: under its *heading*, all it says, and whether it is
    all there (``tasks.push_approval_to_parent_channel``)."""
    said = str(config.get("message") or "Approval required to continue.")
    return ApprovalText((("lead", heading), ("lead", said)), config.get("whole") is not False)


def format_interrupt_text(data: Any) -> str:
    """A waiting request as **plain text**, all of it, suitable for any channel."""
    return asked_words(data).text


def asked_now(data: Any) -> list[Any]:
    """The interrupts one answer goes to: all of them, or only a card the person answers by itself.

    A memory write of an incognito chat (N11) is asked and answered on its own, one write at a time
    (B412); what waits beside it asks again once it is answered. Row-Bot's question (N4) still goes first.
    """
    from row_bot.tools.approval_gate import asked_alone

    alone = asked_alone(data) if question_of(data) is None else None
    if alone is not None:
        return [alone]
    return data if isinstance(data, list) else [data]


# ── Interrupt ID extraction ──────────────────────────────────────────

def extract_interrupt_ids(data: Any) -> list[str] | None:
    """Extract ``__interrupt_id`` values from interrupt data.

    Returns every explicit ID the answer goes to (``asked_now``) so even a
    single nested interrupt resumes by identity instead of relying on scalar
    interrupt ordering.
    """
    if data is None:
        return None
    items = asked_now(data)
    ids = [
        item.get("__interrupt_id")
        for item in items
        if isinstance(item, dict) and item.get("__interrupt_id")
    ]
    return ids or None


# ── Text classification ─────────────────────────────────────────────

_YES_WORDS = frozenset({"yes", "y", "approve", "ok", "continue"})
_NO_WORDS = frozenset({"no", "n", "deny", "reject", "cancel"})


def is_approval_text(text: str) -> bool | None:
    """Classify *text* as approval, denial, or unrelated.

    Returns ``True`` for approval, ``False`` for denial,
    ``None`` if the text is not a clear yes/no.
    """
    t = text.strip().lower()
    if t in _YES_WORDS:
        return True
    if t in _NO_WORDS:
        return False
    return None


# ── A request goes out whole, or it can't be approved there ─────────
#
# Approve is offered in a chat app only under a text the person got whole: in
# one message, or in several with the buttons (or "Reply YES") on the last. A
# text that Row-Bot had to cut, that needs too many messages, or of which one
# didn't go out has only Deny.

OWN_CHANNELS = frozenset({"telegram", "slack", "discord", "whatsapp", "sms"})
PLUGIN_CHARS = 16_000  # What a plugin's chat app may be asked to show of one request.
MOST_MESSAGES = 8
MOST_SMS = 3  # Each one costs the person money.
# A helper's request waits in Row-Bot too; one the person's own turn in the chat app asks waits only there.
READ_IN_APP = "Read it in Row-Bot to approve."
ASK_IN_APP = "Not all of it can be shown here, so it can't be approved here. Deny it, then ask for it again in Row-Bot."
NOT_ALL_SENT = "Row-Bot couldn't send all of this request here."
STILL_SENDING = "The request is still being sent. Read all of it first, then answer."
_TAG = len("(8 of 8)\n")


@dataclass(frozen=True)
class ApprovalMessages:
    """What a chat app sends for one request: the texts ``before``, then the ``last``, which alone can be answered.
    ``approve``: the person can read all of it there. ``unsent``: the last one instead, when any didn't go out."""

    before: tuple[str, ...]
    last: str
    approve: bool
    refusal: str
    unsent: str


def _fits(text: str, limit: int, size: Callable[[str], int]) -> int:
    """How many characters of *text* fit in *limit*, as the chat app counts them."""
    if size(text) <= limit:
        return len(text)
    low, high = 1, min(len(text), limit)
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if size(text[:middle]) <= limit else (low, middle - 1)
    return low


def split_whole(text: str, limit: int, size: Callable[[str], int] = len) -> list[str]:
    """*text* in pieces that fit, at line ends or spaces where it can; joined they are the text again, unchanged."""
    pieces = []
    while text:
        end = _fits(text, limit, size)
        if end < len(text):
            end = next((at for at in (text.rfind("\n", 0, end) + 1, text.rfind(" ", 0, end) + 1) if at > end // 2), end)
        pieces.append(text[:end])
        text = text[end:]
    return pieces


def approval_messages(text: str, whole: bool, *, limit: int, most: int = MOST_MESSAGES,
                      size: Callable[[str], int] = len, in_app: bool = False) -> ApprovalMessages:
    """How *text* goes out in messages of at most *limit*: whole in at most *most*, or only its start with no
    Approve. ``in_app``: the request waits in Row-Bot too, where the person can read and approve it."""
    refusal = READ_IN_APP if in_app else ASK_IN_APP
    start = text[:_fits(text, max(limit // 2, 200), size)].rstrip() or "Approval required."
    unsent = f"{start}…\n\n{NOT_ALL_SENT} {refusal}"
    if whole:
        if size(text) <= limit:
            return ApprovalMessages((), text, True, refusal, unsent)
        pieces = split_whole(text, limit - _TAG, size)
        if len(pieces) <= most:
            tagged = [f"({number} of {len(pieces)})\n{piece}" for number, piece in enumerate(pieces, 1)]
            return ApprovalMessages(tuple(tagged[:-1]), tagged[-1], True, refusal, unsent)
    start = text[:_fits(text, limit - size(refusal) - 4, size)].rstrip()
    return ApprovalMessages((), f"{start}…\n\n{refusal}", False, refusal, unsent)


def deliver_approval(messages: ApprovalMessages, send: Callable[[str], Any],
                     send_last: Callable[[str, bool], Any]) -> tuple[Any, bool]:
    """Send one request in order: what the last message returned, and whether it may be approved there. When any of
    it doesn't go out, no message with Approve follows: the person is told, with Deny. Raises only when that can't
    be sent either."""
    try:
        for text in messages.before:
            send(text)
        return send_last(messages.last, messages.approve), messages.approve
    except Exception:
        log.warning("An approval request didn't go out whole, so it can't be approved there", exc_info=True)
    return send_last(messages.unsent, False), False


async def deliver_approval_async(messages: ApprovalMessages, send: Callable[[str], Awaitable[Any]],
                                 send_last: Callable[[str, bool], Awaitable[Any]]) -> tuple[Any, bool]:
    """``deliver_approval`` for a chat app that sends from its own event loop."""
    try:
        for text in messages.before:
            await send(text)
        return await send_last(messages.last, messages.approve), messages.approve
    except Exception:
        log.warning("An approval request didn't go out whole, so it can't be approved there", exc_info=True)
    return await send_last(messages.unsent, False), False


_sending: Counter[tuple[str, str]] = Counter()
_sending_lock = threading.Lock()


@contextmanager
def sending(channel: str, place: Any) -> Iterator[None]:
    """While a request goes out to a chat, an answer from there approves nothing."""
    key = (channel, str(place))
    with _sending_lock:
        _sending[key] += 1
    try:
        yield
    finally:
        with _sending_lock:
            _sending[key] -= 1
            if _sending[key] <= 0:
                del _sending[key]


def is_sending(channel: str, place: Any) -> bool:
    with _sending_lock:
        return (channel, str(place)) in _sending


_codes: deque[str] = deque(maxlen=40)  # The last ones given out: an old one never fits a newer request.


def answerable(messages: ApprovalMessages, others: Sequence[dict | None], at: tuple[str, Any]) -> dict[str, Any]:
    """What a waiting request's entry keeps about how it may be answered. A yes in words needs its ``code`` when it
    came in several messages or another request waits in the same chat: the yes may have been meant for that one.
    ``at``: the chat app and the chat it waits in."""
    waiting = [entry for entry in others if entry]
    taken = {entry.get("code") for entry in waiting}
    with _sending_lock:
        free = [code for code in map(str, range(10, 100)) if code not in taken]
        code = secrets.choice([code for code in free if code not in _codes] or free or [""])
        _codes.append(code)
    return {"approve": messages.approve, "refusal": messages.refusal, "code": code, "at": (at[0], str(at[1])),
            "needs_code": bool(messages.before or waiting)}


def may_approve(entry: dict | None) -> bool:
    return entry is None or entry.get("approve") is not False


def how_to_answer(entry: dict[str, Any]) -> str:
    """The line that ends a request answered in words: "Reply YES or NO.". A code it names is one the person knows."""
    if entry.get("needs_code") and entry.get("at"):
        with _sending_lock:
            _told.append((entry["at"], entry["code"], time.monotonic()))
    code = f" {entry['code']}" if entry.get("needs_code") else ""
    return f"Reply YES{code} or NO{code}." if may_approve(entry) else f"Reply NO{code} to deny it."


_told: deque[tuple[tuple[str, str], str, float]] = deque(maxlen=200)  # The codes said in each chat, and when.
_TOLD_SECONDS = 30 * 60
# The longest line how_to_answer writes, with the space around it.
ANSWER_ROOM = len("\n\nReply YES 47 or NO 47.")
_ANSWER = re.compile(r"\s*(?:(\d{2})\s*)?([a-z]+)[\s,.:!#]*(\d{2})?[\s.!]*", re.IGNORECASE)


def _answer(text: str) -> tuple[bool | None, str]:
    """A reply that is a yes or no and nothing else, and the code with it: "yes", "yes 47", "YES47", "47 yes"."""
    given = _ANSWER.fullmatch(str(text or ""))
    if given is None or (given.group(1) and given.group(3)):
        return None, ""
    code = given.group(1) or given.group(3) or ""
    decision = is_approval_text(given.group(2))
    return (decision, code) if decision is not None else (None, "")


def answer_in_words(text: str, waiting: Sequence[dict | None], *, busy: bool = False,
                    ask: str = "Approval pending. Reply YES or NO.") -> tuple[bool | None, list[dict], str]:
    """A reply while requests wait in a chat: the decision and the requests it answers, or ``(None, [], words)`` with
    what to tell the person. A yes that could be meant for another request, that came while one was still going out
    (*busy*), or for one not shown whole approves nothing. A plain no is always safe: it denies all that wait."""
    entries = [entry for entry in waiting if entry]
    decision, code = _answer(text)
    if busy and decision is not None:
        return None, [], STILL_SENDING
    lead = "Approval pending."
    if decision is not None and code:
        chosen = [entry for entry in entries if entry.get("code") == code]
        if not chosen:
            lead = no_longer_waits(code)
    elif decision is False:
        chosen = entries
    else:
        chosen = entries if decision and len(entries) == 1 and not entries[0].get("needs_code") else []
    if chosen and decision and not may_approve(chosen[0]):
        return None, [], f"{chosen[0]['refusal']} {how_to_answer(chosen[0])}"
    if chosen:
        return decision, chosen, ""
    if len(entries) == 1:
        only = entries[0]
        if may_approve(only) and not only.get("needs_code") and not code:
            return None, [], ask
        return None, [], f"{lead} {how_to_answer(only)}"
    lines = [f"• {request_name(entry)}: {how_to_answer({**entry, 'needs_code': True})}"
             for entry in entries if entry.get("code")]
    return None, [], "\n".join([f"{lead} More than one waits here. Say which one you answer, or NO to deny them all:",
                                *lines])


def request_name(entry: dict[str, Any]) -> str:
    return str(entry.get("task_name") or "What this chat asked")


def no_longer_waits(code: str) -> str:
    return f"No request with the code {code} waits here any more."


_CODED = re.compile(r"\s*(?:(?:yes|no)\s*(\d{2})|(\d{2})\s*(?:yes|no))\s*", re.IGNORECASE)


def old_code(text: str, channel: str, place: Any) -> str:
    """What to say to "yes 47" when nothing waits in this chat: that request was answered already. Only for a code the
    chat was told a short while ago; anything else is an ordinary message ("Yes 20", to "how many?"), and is empty."""
    given = _CODED.fullmatch(str(text or ""))
    code = given and (given.group(1) or given.group(2))
    known = code and _was_told((channel, str(place)), code, since=time.monotonic() - _TOLD_SECONDS)
    return no_longer_waits(code) if known else ""


def _was_told(at: tuple[str, str] | None, code: str, *, since: float = 0) -> bool:
    with _sending_lock:
        return any(told == at and said == code and when >= since for told, said, when in _told)


def names_one(text: str, waiting: Sequence[dict | None]) -> bool:
    """Whether a reply is a yes or no with the code of one of these requests, so it is for that one, whatever else
    waits for an answer in the chat. A code nobody was told is only a number: "Yes 20", to a question."""
    decision, code = _answer(text)
    return decision is not None and bool(code) and any(
        entry and entry.get("code") == code and _was_told(entry.get("at"), code) for entry in waiting)


# Where an approval is answered in words, one chat can have several helpers' requests waiting: the newest is kept
# under the chat, each with the ``older`` one behind it.


def all_waiting(store: dict[str, dict], place: str) -> list[dict]:
    """The requests waiting in a chat, newest first (call with the store's lock held)."""
    waiting, entry = [], store.get(place)
    while entry is not None:
        waiting.append(entry)
        entry = entry.get("older")
    return waiting


def forget(store: dict[str, dict], place: str, gone: dict) -> bool:
    """Take one request out of a chat's waiting ones; whether it was there (call with the store's lock held)."""
    waiting = all_waiting(store, place)
    kept = [entry for entry in waiting if entry is not gone]
    if len(kept) == len(waiting):
        return False
    store.pop(place, None)
    for entry, older in zip(kept, [*kept[1:], None]):
        entry["older"] = older
    if kept:
        store[place] = kept[0]
    return True


def reference(place: str, entry: dict) -> str:
    """How Row-Bot names a request it pushed to a chat, to say there later how it was answered."""
    return f"{place}#{entry['code']}" if entry.get("code") else place


def forget_reference(store: dict[str, dict], ref: str, lock: Any) -> str:
    """A pushed request was answered elsewhere: it no longer waits in its chat, whose id this returns."""
    place, _, code = str(ref).partition("#")
    with lock:
        waiting = all_waiting(store, place)
        gone = next((entry for entry in waiting if not code or entry.get("code") == code), None)
        if gone is not None:
            forget(store, place, gone)
    return place


def said_while_sending(text: str, channel: str, place: Any) -> bool:
    """A yes or no that came while a request was still going out: it answers nothing."""
    return is_sending(channel, place) and answer_in_words(text, [], busy=True)[2] == STILL_SENDING


def ask_in_words(channel: str, place: str, entry: dict[str, Any], words: ApprovalText, *, store: dict[str, dict],
                 stores: Sequence[dict[str, dict]], lock: Any, send: Callable[[str], Any], limit: int,
                 most: int = MOST_MESSAGES, in_app: bool = False, size: Callable[[str], int] = len) -> None:
    """Ask for an approval where it is answered in words (SMS, WhatsApp): all of it, then how to answer. It waits in
    ``store`` (one of the chat's ``stores``) once its last message is out. Raises when nothing of a request that
    waits in Row-Bot could be sent."""
    messages = approval_messages(words.text, words.whole, limit=limit - ANSWER_ROOM, most=most, size=size,
                                 in_app=in_app)
    with sending(channel, place):
        with lock:
            # With the one this replaces, if any: a yes may still be on its way for that.
            others = [entry for kept in stores for entry in all_waiting(kept, place)]
            if not in_app:
                store.pop(place, None)  # A turn waits on one request at a time.
        entry.update(answerable(messages, others, (channel, place)))

        def last(text: str, approve: bool) -> Any:
            return send(f"{text}\n\n{how_to_answer({**entry, 'approve': approve})}")

        try:
            _sent, entry["approve"] = deliver_approval(messages, send, last)
        except Exception:
            if in_app:
                raise
            # Nothing got through. It still waits, so the person's next message is told about it, with only no.
            entry.update(approve=False, refusal=f"{NOT_ALL_SENT} {ASK_IN_APP}")
            log.error("An approval request couldn't be sent to %s", channel, exc_info=True)
        with lock:
            entry["older"] = store.get(place) if in_app else None
            store[place] = entry


# ── Row-Bot's questions (N4) ─────────────────────────────────────────
#
# A question waits where an approval would, but is answered, never approved:
# the chat shows its options (as buttons on Telegram, Slack and Discord,
# numbered elsewhere), the person taps or replies with the number(s) or their
# own words, or "skip", one question at a time, and the turn goes on with
# that answer for the question alone.

_SKIP_WORDS = frozenset({"skip", "/skip"})
_NUMBERS = re.compile(r"\s*\d+(?:\s*[,\s]\s*\d+)*\s*")


def question_of(data: Any) -> dict[str, Any] | None:
    """The question an interrupt (or a workflow's pushed request) asks, if it is one."""
    from row_bot.questions import question_item

    return question_item(data)


def question_progress(pending: dict) -> dict[str, Any]:
    """Where the person is in a waiting question: its step and the answers so far (kept on the pending entry)."""
    return pending.setdefault("question_progress", {"step": 0, "answers": [], "picked": []})


def question_prompt(item: dict[str, Any], step: int = 0, *, numbered: bool = True) -> str:
    """One question of a card as plain text: the header, the question and its options, and how to answer."""
    questions = item["questions"]
    question = questions[step]
    count = f" ({step + 1} of {len(questions)})" if len(questions) > 1 else ""
    lines = [f"❓ Row-Bot has a question{count}: {question['header']}", question["question"]]
    for index, option in enumerate(question["options"], start=1):
        label = option["label"] + (" (recommended)" if option["recommended"] else "")
        lead = f"{index}. " if numbered else "• "
        lines.append(f"{lead}{label}" + (f": {option['description']}" if option["description"] else ""))
    if numbered:
        how = ("Reply with one or more numbers, like 1 3, or write your own answer."
               if question["multi_select"] else "Reply with a number, or write your own answer.")
    else:
        how = ("Tap the ones you want, then Done, or reply with your own answer."
               if question["multi_select"] else "Tap one, or reply with your own answer.")
    lines.extend(["", how + " Reply skip to skip."])
    return "\n".join(lines)


def start_question(pending: dict) -> dict[str, Any]:
    """Begin a question card with buttons on its pending entry: its progress, with the token its buttons carry."""
    progress = question_progress(pending)
    progress["token"] = secrets.token_hex(4)
    return progress


def question_card_text(item: dict[str, Any], step: int) -> str:
    """One question of a card with buttons, as Markdown: the header, the question, what each option means, and how
    to answer (S19: Slack and Discord; Telegram draws the same in HTML)."""
    questions = item["questions"]
    question = questions[step]
    count = f" ({step + 1} of {len(questions)})" if len(questions) > 1 else ""
    lines = [f"❓ **Row-Bot has a question**{count} · {question['header']}", f"**{question['question']}**"]
    lines.extend(f"• {option['label']}: {option['description']}" for option in question["options"]
                 if option["description"])
    how = ("Tap the ones you want, then Done, or reply with your own answer." if question["multi_select"]
           else "Tap one, or reply with your own answer.")
    lines.extend(["", f"_{how}_"])
    return "\n".join(lines)


def question_buttons(item: dict[str, Any], progress: dict[str, Any]) -> list[tuple[str, str]]:
    """The buttons of the step showing: ``(label, choice)``, one per option (a toggle when several may be picked),
    then Done (several only) and Skip. A tap carries ``<token>:<step>:<choice>``."""
    question = item["questions"][progress["step"]]
    buttons = []
    for index, option in enumerate(question["options"]):
        label = option["label"] + (" (recommended)" if option["recommended"] else "")
        if question["multi_select"]:
            label = ("☑ " if index in progress["picked"] else "☐ ") + label
        buttons.append((label, str(index)))
    if question["multi_select"]:
        buttons.append(("Done", "d"))
    buttons.append(("Skip", "s"))
    return buttons


def question_tap(pending: dict, step: int, choice: str) -> tuple[str, Any]:
    """A tap on a question's button.

    ``("stale", None)`` for a step already answered, ``("ignored", None)`` for a tap that does nothing (Done with
    nothing picked), ``("toggled", None)`` when one of several was picked or unpicked, ``("next", step)`` for the
    next question, ``("answered", value)`` or ``("skipped", value)`` when the card is done.
    """
    from row_bot.questions import skipped

    item = question_of(pending.get("data"))
    progress = question_progress(pending)
    if item is None or progress["step"] != step:
        return "stale", None
    question = item["questions"][step]
    if choice == "s":
        return "skipped", skipped()
    if choice == "d":
        if not progress["picked"]:
            return "ignored", None
        return question_step(pending, {"choices": sorted(progress["picked"]), "other": ""})
    if choice.isdigit() and int(choice) < len(question["options"]):
        index = int(choice)
        if question["multi_select"]:
            progress["picked"] = sorted(set(progress["picked"]) ^ {index})
            return "toggled", None
        return question_step(pending, {"choices": [index], "other": ""})
    return "ignored", None


def interrupt_prompt(data: Any, approval_hint: str) -> str:
    """What a text channel sends for a waiting interrupt: the question's first step, or the approval and its hint."""
    item = question_of(data)
    if item is not None:
        return question_prompt(item)
    return f"{format_interrupt_text(data)}\n\n{approval_hint}"


def question_step(pending: dict, entry: dict[str, Any]) -> tuple[str, Any]:
    """Record one question's answer: ``("next", prompt)`` for the next one, or ``("answered", resume value)``."""
    from row_bot.questions import answer

    item = question_of(pending.get("data"))
    if item is None:
        raise ValueError("not a question")
    progress = question_progress(pending)
    progress["answers"].append(entry)
    progress["step"] += 1
    progress["picked"] = []
    if progress["step"] < len(item["questions"]):
        return "next", progress["step"]
    return "answered", answer(item, progress["answers"])


def question_reply(pending: dict, text: str, *, numbered: bool = True) -> tuple[str, Any]:
    """Take the person's reply to a waiting question.

    ``("again", prompt)`` when it isn't an answer; ``("next", prompt)`` for the next question;
    ``("answered", resume value)`` or ``("skipped", resume value)`` when the card is done.
    """
    from row_bot.questions import OTHER_CHARS, skipped

    item = question_of(pending.get("data"))
    if item is None:
        raise ValueError("not a question")
    progress = question_progress(pending)
    question = item["questions"][progress["step"]]
    reply = " ".join(str(text or "").split())
    if reply.casefold() in _SKIP_WORDS:
        return "skipped", skipped()
    count = len(question["options"])
    if numbered and _NUMBERS.fullmatch(reply):
        picks = [int(number) - 1 for number in re.findall(r"\d+", reply)]
        if (any(not 0 <= pick < count for pick in picks) or len(set(picks)) != len(picks)
                or (len(picks) > 1 and not question["multi_select"])):
            hint = (f"Reply with numbers from 1 to {count}" if question["multi_select"]
                    else f"Reply with one number from 1 to {count}")
            return "again", f"{hint}, or write your own answer. Reply skip to skip."
        entry: dict[str, Any] = {"choices": sorted(picks), "other": ""}
    elif not reply:
        return "again", question_prompt(item, progress["step"], numbered=numbered)
    elif len(reply) > OTHER_CHARS:
        return "again", f"Keep your own answer under {OTHER_CHARS} characters, or reply skip to skip."
    else:
        entry = {"choices": [], "other": reply}
    state, value = question_step(pending, entry)
    if state == "next":
        return "next", question_prompt(item, value, numbered=numbered)
    return state, value


def question_resume(data: Any, value: dict[str, Any]) -> dict[str, Any]:
    """The resume values that go on with the question's own interrupt only."""
    from row_bot.questions import resume_values

    return resume_values(data, value)


def answered_text(data: Any, value: Any) -> str:
    """What the chat shows once the card is done: "You chose: …", or that it was skipped."""
    from row_bot.questions import outcome, readable

    item = question_of(data)
    shown = readable(item, value) if item is not None else []
    if outcome(value) != "answered" or not shown:
        return "Skipped. Row-Bot goes on with its recommendation."
    if len(shown) == 1:
        return f"You chose: {shown[0]['answer']}"
    return "You chose: " + "; ".join(f"{entry['header']}: {entry['answer']}" for entry in shown)


_RESOLUTION_WORDS = {
    "approved": "✅ Approved",
    "denied": "❌ Denied",
    "answered": "✅ Answered",
    "skipped": "⏭️ Skipped",
    "timed_out": "⌛ No answer in time",
    "cancelled": "↩️ Withdrawn",
}


# A chat app's answer to a payment's card isn't taken: the card waits in Row-Bot's own app (D3). The chat app
# says so, and its copy of the card reads PAYMENT_CARD_WAITS, never "Approved" or "Denied".
PAYMENT_IN_APP = "Payments are approved only in the Row-Bot app. Open Row-Bot to approve or decline this one."
PAYMENT_CARD_WAITS = "Approve in the Row-Bot app"


def waits_for_app(resume_token: str) -> bool:
    """Whether a pending approval is a payment's card, which only Row-Bot's own app answers (D3)."""

    from row_bot.tasks import waits_for_app as pending_payment_card

    return pending_payment_card(resume_token)


_ANSWERED_ELSEWHERE = ("approved", "denied", "answered", "skipped")


def not_taken_text(resume_token: str) -> str:
    """What every chat app says when its answer to an approval wasn't taken, from the same status its card shows
    (F1): a payment's card waits in the app; one answered elsewhere says how; one out of time or withdrawn, that it
    wasn't run; one Row-Bot no longer has, that it is no longer pending."""

    from row_bot.tasks import approval_status

    if waits_for_app(resume_token):
        return PAYMENT_IN_APP
    status = approval_status(resume_token)
    if status in _ANSWERED_ELSEWHERE:
        return f"Already answered in Row-Bot: {status}."
    if status == "timed_out":
        return "⌛ No answer in time, so it wasn't run."
    if status == "cancelled":
        return "↩️ Withdrawn, so it wasn't run."
    if status == "pending":
        from row_bot.tasks import approval_shown_whole

        if not approval_shown_whole(resume_token):
            return READ_IN_APP  # Trying again never helps.
        return "That answer didn't go through. Try again, or answer in Row-Bot."
    return NO_LONGER_PENDING


def resolution_words(status: str) -> str:
    """How a resolved request reads in a chat: "✅ Approved", "✅ Answered", "⏭️ Skipped"…"""
    return _RESOLUTION_WORDS.get(str(status or ""), "❌ Denied")


NO_LONGER_PENDING = "This approval is no longer pending."


def card_after_refusal(resume_token: str) -> str | None:
    """What a chat app's approval card reads when the approvals store didn't take a press on it (L2): a payment's
    card waits in the app; one answered or ended elsewhere reads how it ended ("✅ Approved", "⌛ No answer in
    time"); one Row-Bot no longer has, that it is no longer pending. ``None``: still pending, left as it is."""

    from row_bot.tasks import approval_status

    if waits_for_app(resume_token):
        return PAYMENT_CARD_WAITS
    status = approval_status(resume_token)
    if status == "pending":
        return None
    return resolution_words(status) if status in _RESOLUTION_WORDS else NO_LONGER_PENDING
