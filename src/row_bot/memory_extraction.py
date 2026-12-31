"""Background memory extraction — scans past conversations for personal facts.

Runs once the app is idle after startup, then every 2 hours while it stays
idle, to catch memories the agent missed during live conversation.  Uses the
default chat model (WP C1) to extract personal facts, then deduplicates
against existing memories before saving.

Each conversation keeps a watermark: the last messages read (id and content
hash) and the checkpoint they came from.  A run reads only the messages said
since, with the two before them as context, and keeps the newest when they
do not all fit.  A conversation whose messages did not change (renamed, a
setting switched) is not read again.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from row_bot.data_paths import get_row_bot_data_dir
from row_bot import memory_switch, project_memory
from row_bot.log_redaction import memory_logger
from row_bot.prompts import EXTRACTION_PROMPT

logger = memory_logger(__name__)

# ── Persistence ──────────────────────────────────────────────────────────────
_DATA_DIR = get_row_bot_data_dir()
_DATA_DIR.mkdir(parents=True, exist_ok=True)
_STATE_FILE = _DATA_DIR / "memory_extraction_state.json"
_JOURNAL_FILE = _DATA_DIR / "extraction_journal.json"
_JOURNAL_MAX_ENTRIES = 100

_INTERVAL_S = 2 * 3600  # 2 hours
_IDLE_DELAY_S = 5 * 60
# Memory search vectors moved to the current embedding text per idle run (F54).
_VECTOR_REFRESH_PER_RUN = 500

# Thread IDs to exclude from background extraction: the conversation a client
# opened last (``mark_conversation_open``).
_active_threads: set[str] = set()
_active_lock = threading.Lock()
_activity_lock = threading.Lock()
_last_activity_ts = time.monotonic()
_idle_once_thread: threading.Thread | None = None
_open_thread: str | None = None
# The model a running extraction uses (None while none runs). Learning's resource lease reads it
# (O41): with a local model, extraction and personal-model training would share the graphics card.
_running_lock = threading.Lock()
_running_model: str | None = None


def running_model() -> str | None:
    """The model ref of the extraction running now, or None."""
    with _running_lock:
        return _running_model


def _personal_model_training_here(model_ref: str) -> bool:
    """A personal model is training (Learning's lease) and this extraction's model is local too.

    Read only through ``sys.modules``: it costs nothing while Learning never loaded.
    """
    lease = sys.modules.get("row_bot.learning.lease")
    if lease is None:
        return False
    try:
        return bool(lease.training_holds()) and bool(lease.model_is_local(model_ref))
    except Exception:
        return False


def mark_conversation_open(thread_id: str) -> None:
    """A client opened *thread_id*: it replaces the conversation opened before
    it as the one kept out of extraction."""
    global _open_thread
    with _active_lock:
        previous, _open_thread = _open_thread, thread_id
    set_active_thread(thread_id, previous_id=previous)


def set_active_thread(thread_id: str | None, previous_id: str | None = None) -> None:
    """Tell the extractor which thread is currently active.

    Call this whenever the user switches threads.  *previous_id* (if given)
    is removed from the exclusion set so it becomes eligible for future
    extraction runs.

    Not activity (L-3): a page that loads restores its conversation the same way a switch does,
    and a deleted conversation's clean-up comes here too. Typing, sending and turns mark it.
    """
    with _active_lock:
        if previous_id and previous_id in _active_threads:
            _active_threads.discard(previous_id)
        if thread_id:
            _active_threads.add(thread_id)


def mark_user_activity(reason: str = "user") -> None:
    """Record the person's own action (typing, sending, a turn) so heavy background work waits for idle.

    Learning's lease reads the same clock (``idle_seconds``): training pauses for it."""
    global _last_activity_ts
    with _activity_lock:
        _last_activity_ts = time.monotonic()
    logger.debug("Memory extraction idle timer reset: %s", reason)


def idle_seconds() -> float:
    with _activity_lock:
        return max(0.0, time.monotonic() - _last_activity_ts)


def is_app_idle(min_idle_s: float = _IDLE_DELAY_S) -> bool:
    """Return True when heavyweight background memory work may run."""
    if idle_seconds() < min_idle_s:
        return False
    from row_bot.runtime import executions

    if executions.generation_registry.active():
        return False
    try:
        from row_bot.document_extraction import get_extraction_status
        status = get_extraction_status()
        if status and status.get("status") == "running":
            return False
    except Exception:
        pass
    try:
        from row_bot.tasks import get_running_tasks
        if get_running_tasks():
            return False
    except Exception:
        pass
    return True


def _load_state() -> dict:
    if _STATE_FILE.exists():
        try:
            return json.loads(_STATE_FILE.read_text())
        except Exception:
            pass
    return {}


def get_extraction_status() -> dict:
    """Return extraction status info for the Activity panel."""
    st = _load_state()
    return {
        "last_extraction": st.get("last_extraction"),
        "interval_hours": _INTERVAL_S / 3600,
        "threads_scanned": st.get("threads_scanned", 0),
        "entities_saved": st.get("entities_saved", 0),
        "islands_repaired": st.get("islands_repaired", 0),
    }


def _save_state(state: dict) -> None:
    _STATE_FILE.write_text(json.dumps(state, indent=2))


# ── Extraction journal ───────────────────────────────────────────────────────

def _load_extraction_journal() -> list[dict]:
    if _JOURNAL_FILE.exists():
        try:
            return json.loads(_JOURNAL_FILE.read_text())
        except Exception:
            pass
    return []


def _save_extraction_journal(journal: list[dict]) -> None:
    _JOURNAL_FILE.write_text(json.dumps(journal, indent=2))


def _append_extraction_journal(entry: dict) -> None:
    journal = _load_extraction_journal()
    journal.append(entry)
    if len(journal) > _JOURNAL_MAX_ENTRIES:
        journal = journal[-_JOURNAL_MAX_ENTRIES:]
    _save_extraction_journal(journal)


# ── Core extraction logic ────────────────────────────────────────────────────

def _is_app_event(message) -> bool:
    """A message Row-Bot itself wrote into the conversation (a goal or orchestration event)."""
    kwargs = getattr(message, "additional_kwargs", None)
    if not isinstance(kwargs, dict):
        return False
    ui = kwargs.get("row_bot_ui")
    return bool(kwargs.get("row_bot_internal_event")) or (isinstance(ui, dict) and bool(ui.get("thread_event")))


_PERSON_CHARS = 2_000  # of a person's message; also what a watermark's hash covers of any message
# What is read of one of Row-Bot's answers in a trusted turn (``_answer_excerpt``, P2: reading long
# answers in full cost BEAM 10-12x the tokens for no gain): its first ~1,200 characters, then only
# the later sentences that name a person, place, date, amount or a choice the user made; never code
# blocks, tables or long lists. At most 4,000 characters (about 1,000 tokens), out of the first
# 12,000 of the answer.
_ANSWER_HEAD_CHARS = 1_200
_ANSWER_CHARS = 4_000
_ANSWER_SCAN_CHARS = 12_000
_LONG_LIST_ITEMS = 8  # a list with more items than this is left out
_CODE_BLOCK = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_LIST_ITEM = re.compile(r"^\s*(?:[-*+•]|\d{1,3}[.)])\s+")
_SENTENCE = re.compile(r"[^.!?]+(?:[.!?]+[\"')\]]*|$)")
_MONTHS_AND_DAYS = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
    r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"today|tomorrow|yesterday|tonight|weekend)\b", re.IGNORECASE)
_CHOICE = re.compile(
    r"\byou(?:'ve| have|'ll| will)? (?:chose|chosen|choose|picked|decided|booked|ordered|bought|went with|"
    r"signed up|settled on|agreed)\b|\byour (?:choice|pick|order|booking|plan|appointment|reservation)\b",
    re.IGNORECASE)
_NAME_WORD = re.compile(r"(?<=[\s,;:(])[A-Z][a-z]+(?:[-'][A-Za-z]+)?")
_LEFT_OUT = "[answer left out: this turn read outside content]"
# A fence or untrusted tag, in any message (a child Agent's words, a relayed result).
_FENCE_TAG = re.compile(r"<\s*/?\s*(?:EXTERNAL_CONTENT|untrusted)\b", re.IGNORECASE)
# A file or image the person attached, inlined into their message (``file_context``, channel media).
_ATTACHMENT = re.compile(r"(?:^|\n)\[Attached ")
_SPEAKER_CHARS = 60  # a speaker's name shown in a line's label
# Who said it (the attribution guard): a line of the other side with words of its own, and the
# names the person's lines carry. A fact only the other side said is never saved as the user's.
_OTHER_SIDE_LINE = re.compile(r"^Assistant(?: \([^()\n]{1,60}\))?: (?!\[answer left out)", re.MULTILINE)
_USER_LABEL = re.compile(r"^User \(([^()\n]{1,60})\):", re.MULTILINE)
_USER_WORDS = frozenset({"user", "me", "myself"})
_USER_ONLY_CATEGORIES = frozenset({"preference", "fact", "skill"})  # the prompt defines these as the user's


def _extraction_categories() -> frozenset[str]:
    """What extraction may save: every memory category but ``self_knowledge`` (Learning's lessons)."""
    from row_bot.memory import VALID_CATEGORIES

    return frozenset(VALID_CATEGORIES) - {"self_knowledge"}


def _content_text(content) -> str:
    if isinstance(content, list):
        text_parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text_parts.append(block.get("text", ""))
            elif isinstance(block, str):
                text_parts.append(block)
        content = "\n".join(text_parts)
    if not isinstance(content, str):
        content = str(content) if content else ""
    return content


def _brings_outside_content(message) -> bool:
    """Whether *message* brings outside content into its turn (the trusted-turn rule).

    A tool result the agent stamped untrusted when it stored it (``row_bot_untrusted``: web pages
    and searches, mail, the browser, file reads, command output, MCP, plugin and Custom Tools), a
    fence or untrusted tag in any message (a child Agent's words, a wait's outside text), a file or
    image the person attached, a message Row-Bot added for an event, or a notice of another run.
    Decided by those marks, never by a list of tool names, so a new untrusted tool is covered;
    Row-Bot's own tools (calculator, memory, tasks...) stamp nothing and bring nothing from outside.
    """
    kind = getattr(message, "type", None)
    kwargs = getattr(message, "additional_kwargs", None)
    kwargs = kwargs if isinstance(kwargs, dict) else {}
    ui = kwargs.get("row_bot_ui")
    if kwargs.get("row_bot_untrusted") or _is_app_event(message):
        return True
    if isinstance(ui, dict) and ui.get("channel_notification_key"):
        return True  # a notice of another run's result
    content = getattr(message, "content", "") or ""
    if kind == "human" and isinstance(content, list) and any(
        isinstance(block, dict) and block.get("type") not in (None, "text") for block in content
    ):
        return True  # an image or a file
    text = _content_text(content)
    return bool(_FENCE_TAG.search(text) or _ATTACHMENT.search(text))


def _memory_off() -> bool:
    return not memory_switch.memory_on()


def _said_while_off(thread_id: str, messages: list) -> set[int]:
    """The indexes of the *messages* said while memory was off: never read, then or later.

    A turn counts from when it began. One that kept no time counts as said while memory was off unless the
    turns around it, or the chat's own dates, show it wasn't.
    """
    from row_bot.turn_context import is_person_message, is_turn_context_message, turn_began

    periods = memory_switch.off_periods()
    if not periods:
        return set()
    turns: list[tuple[list[int], datetime | None]] = []
    for index, message in enumerate(messages):
        if not turns or (is_person_message(message) and not _is_app_event(message)):
            turns.append(([], None))
        indexes, began = turns[-1]
        indexes.append(index)
        if began is None and is_turn_context_message(message):
            turns[-1] = (indexes, turn_began(message))
    created = changed = None
    if any(began is None for _indexes, began in turns):
        created, changed = _chat_dates(thread_id)
    left_out: set[int] = set()
    after = created
    for position, (indexes, began) in enumerate(turns):
        if began is not None:
            off, after = periods.covers(began), began
        else:
            before = next((later for _indexes, later in turns[position + 1:] if later is not None), changed)
            off = periods.may_cover(after, before)
        if off:
            left_out.update(indexes)
    return left_out


def _chat_dates(thread_id: str) -> tuple[datetime | None, datetime | None]:
    """When a conversation was started and last changed."""
    from row_bot import threads

    try:
        with closing(sqlite3.connect(threads.DB_PATH, timeout=30)) as conn:
            row = conn.execute("SELECT created_at, updated_at FROM thread_meta WHERE thread_id = ?",
                               (thread_id,)).fetchone()
        return (datetime.fromisoformat(row[0]), datetime.fromisoformat(row[1])) if row else (None, None)
    except (sqlite3.Error, TypeError, ValueError):
        return None, None


def _get_thread_messages(thread_id: str) -> list[dict]:
    """Load the person's and the assistant's messages from a thread's checkpoint.

    Each is ``{"role", "content"}``, with the message's ``id`` when it has one.
    An incognito conversation has none, and one that was incognito only those
    said after it was turned off (N11): every memory reader starts here.

    Only trusted turns (the owner's rule, per turn): a turn runs from one of the
    person's messages to their next. An answer of Row-Bot's is marked
    ``"trusted": True`` only when nothing earlier in its own turn brought outside
    content (``_brings_outside_content``); otherwise the turn gives only the
    person's message. A later turn starts trusted again. Decided here, in code,
    before any prompt.

    A message carries the ``date`` (ISO) its turn began, from the turn's context,
    when it has one.

    Nothing said while memory was off (``_said_while_off``).

    Nothing from the turn in which a payment was first asked about, nor any
    after it (``threads.readable_before_payment``).

    Nothing of a turn Claude declined: its question would have this request refused too.
    """
    try:
        from row_bot.google_content import is_google_tool
        from row_bot.threads import get_latest_checkpoint_messages, incognito_state, readable_before_payment
        from row_bot.turn_context import is_person_message, is_turn_context_message, turn_began, without_declined

        messages = get_latest_checkpoint_messages(thread_id)
        readable_from = incognito_state(thread_id).readable_from(messages)
        messages = messages[:readable_before_payment(thread_id, messages)]
        left_out = _said_while_off(thread_id, messages)
        messages = without_declined(messages, note=False)
        result = []
        outside = False  # something in this turn, so far, came from outside
        google = False  # a Google tool returned earlier in the chat: no later answer is trusted (A1)
        day = ""  # the date of the turn being read, from its context
        undated: list[dict] = []  # its messages said before its context (the person's)
        for index, m in enumerate(messages):
            if is_turn_context_message(m):
                began = turn_began(m)
                if began is not None:
                    day = began.date().isoformat()
                    for entry in undated:
                        entry["date"] = day
                    undated = []
                continue  # Row-Bot's per-turn context (time, state, recalled memories): its own text.
            if is_person_message(m) and not _is_app_event(m):
                outside = False  # A new turn.
                day, undated = "", []  # Its context, just after this message, dates it.
            outside = outside or _brings_outside_content(m)
            google = google or (getattr(m, "type", None) == "tool" and is_google_tool(getattr(m, "name", "")))
            if index < readable_from or index in left_out or _is_app_event(m):
                # Row-Bot's own events: never a source of new memories, and never something the person said.
                continue
            role = "user" if is_person_message(m) else ("assistant" if getattr(m, "type", None) == "ai" else None)
            content = _content_text(getattr(m, "content", "") or "")
            if role and content.strip():
                entry = {"role": role, "content": content[:_PERSON_CHARS if role == "user" else _ANSWER_SCAN_CHARS]}
                if role == "assistant" and not outside and not google:
                    entry["trusted"] = True
                if getattr(m, "id", None):
                    entry["id"] = str(m.id)
                speaker = " ".join(str(getattr(m, "name", "") or "").split())
                if speaker and len(speaker) <= _SPEAKER_CHARS and "(" not in speaker and ")" not in speaker:
                    entry["speaker"] = speaker  # who said it, when the message names them
                if day:
                    entry["date"] = day
                else:
                    undated.append(entry)
                result.append(entry)
        return result
    except Exception as exc:
        logger.debug("Could not load thread %s: %s", thread_id, exc)
        return []


def _without_blocks(text: str) -> str:
    """*text* with its code blocks, tables and long lists each replaced by a short note."""
    text = _CODE_BLOCK.sub("[code left out]", text)
    kept: list[str] = []
    run: list[str] = []  # the list or table being read
    kind = ""

    def close() -> None:
        nonlocal run, kind
        if kind == "table" and len(run) >= 2:
            kept.append("[table left out]")
        elif kind == "list" and len(run) > _LONG_LIST_ITEMS:
            kept.append(f"[list of {len(run)} items left out]")
        else:
            kept.extend(run)
        run, kind = [], ""

    for line in text.split("\n"):
        line_kind = "table" if line.lstrip().startswith("|") else ("list" if _LIST_ITEM.match(line) else "")
        if line_kind != kind:
            close()
            kind = line_kind
        if line_kind:
            run.append(line)
        else:
            kept.append(line)
    close()
    return "\n".join(kept)


def _names_something(sentence: str) -> bool:
    """A sentence worth keeping past an answer's start: it names a person or place (a capitalised word
    after its first), a date, an amount (any digit), or a choice the user made."""
    return bool(re.search(r"\d", sentence) or _MONTHS_AND_DAYS.search(sentence) or _CHOICE.search(sentence)
                or _NAME_WORD.search(sentence.strip()))


def _answer_excerpt(text: str) -> str:
    """What extraction reads of a trusted answer: its first ~1,200 characters, then the later sentences
    that name a person, place, date, amount or a choice; code blocks, tables and long lists left out.
    Deterministic, and at most ``_ANSWER_CHARS``."""
    text = _without_blocks(text).strip()
    if len(text) <= _ANSWER_HEAD_CHARS:
        return text
    head = text[:_ANSWER_HEAD_CHARS]
    # End the start at a sentence or line break when one is near.
    cut = max(head.rfind(". "), head.rfind("\n"), head.rfind("! "), head.rfind("? "))
    if cut >= _ANSWER_HEAD_CHARS * 2 // 3:
        head = head[:cut + 1]
    kept: list[str] = []
    for line in text[len(head):].split("\n"):
        for sentence in _SENTENCE.findall(line):
            sentence = sentence.strip()
            if sentence and not sentence.startswith("[") and _names_something(sentence):
                kept.append(sentence)
    excerpt = head.rstrip()
    for sentence in kept:
        if len(excerpt) + len(sentence) + 7 > _ANSWER_CHARS:
            break
        excerpt += " [...] " + sentence
    return excerpt + " [...]"


def _format_conversation(messages: list[dict]) -> str:
    """Format messages into a readable conversation string.

    The person's messages are read as loaded. An answer of Row-Bot's is read, up
    to ``_ANSWER_CHARS``, only when it is marked trusted (``_get_thread_messages``);
    any other answer is only a placeholder, so nothing of a turn that read a web
    page, an email, a file or a tool result reaches the prompt. Each line names
    its side, with the speaker's name in brackets when the message has one
    ("Assistant (Caroline): ..."), so the prompt can keep who said what.
    """
    lines = []
    for m in messages:
        role = m.get("role") if isinstance(m, dict) else None
        content = m.get("content", "") if isinstance(m, dict) else ""
        if role not in {"user", "assistant"} or not str(content).strip():
            continue
        label = "User" if role == "user" else "Assistant"
        if m.get("speaker"):
            label = f"{label} ({m['speaker']})"
        if role == "user":
            lines.append(f"{label}: {content}")
        elif m.get("trusted") is True:
            lines.append(f"{label}: {_answer_excerpt(str(content))}")
        else:
            lines.append(f"{label}: {_LEFT_OUT}")
    return "\n".join(lines)


def _extraction_answer():
    """The extraction reply as a JSON schema: entities and relations, as the prompt describes."""
    from row_bot.providers.background import json_object, structured_answer

    said_by = {"type": "string", "enum": ["user", "assistant"],
               "description": "Whose lines say it: the user's, or only the other side's."}
    entity = json_object({
        "category": {"type": "string", "enum": sorted(_extraction_categories())},
        "subject": {"type": "string"},
        "content": {"type": "string"},
        "aliases": {"type": "string", "description": "Other names, comma separated, or an empty string."},
        "said_by": said_by,
    })
    relation = json_object({
        "relation_type": {"type": "string"},
        "source_subject": {"type": "string"},
        "target_subject": {"type": "string"},
        "confidence": {"type": "number"},
        "said_by": said_by,
    })
    return structured_answer("memory_extraction", {
        "memories": {"type": "array", "items": {"anyOf": [entity, relation]}},
    })


class _NoReply(list):
    """An extraction that got no reply (an outage, a timeout).

    Empty like a reply with nothing worth saving, but the conversation stays
    unread, so the next run reads it again.
    """


def _name_key(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def _names_the_user(text: str, names: set[str]) -> bool:
    """Whether *text* (a subject, aliases, a relation end) is about the user: "User", "User's ...",
    "me", or one of the user's names, as whole words."""
    words = f" {_name_key(text)} "  # "User's identity" reads "user s identity"
    return any(f" {word} " in words for word in _USER_WORDS) or any(f" {name} " in words for name in names if name)


def _user_names(entries: list[dict], conversation_text: str) -> set[str]:
    """The user's names: the labels of their lines, their saved record's, and those this reply gives them."""
    names = {_name_key(match.group(1)) for match in _USER_LABEL.finditer(conversation_text)}
    records = [entry for entry in entries
               if _name_key(entry.get("subject", "")) == "user" and entry.get("said_by") != "assistant"]
    try:
        from row_bot.memory import find_by_subject

        saved = find_by_subject(None, "User")
        if saved:
            records.append(saved)
    except Exception:
        logger.debug("The user's saved names are unavailable to the attribution guard", exc_info=True)
    for record in records:
        names.update(_name_key(alias) for alias in str(record.get("aliases") or "").split(","))
    return {name for name in names if name}


def _without_the_examples(entries: list[dict], conversation_text: str) -> list[dict]:
    """Leave out what a reply repeats of the prompt's own examples (U91), sentence by sentence: the rest of a memory
    is kept, and so is any name the conversation itself says."""
    from row_bot.prompts import from_an_example

    kept: list[dict] = []
    for entry in entries:
        if any(from_an_example(entry.get(field, ""), conversation_text)
               for field in ("subject", "source_subject", "target_subject")):
            logger.info("Extraction: left out something of the prompt's own example")
            continue
        aliases = entry.get("aliases") or ""
        names = [str(name).strip() for name in (aliases if isinstance(aliases, list) else str(aliases).split(","))]
        if from_an_example(f"{entry.get('content', '')} {' '.join(names)}", conversation_text):
            logger.info("Extraction: left out something of the prompt's own example")
            content = " ".join(part for part in re.split(r"(?<=[.!?])\s+", str(entry["content"]))
                               if not from_an_example(part, conversation_text))
            if not content:
                continue
            entry = {**entry, "content": content, "aliases": ", ".join(
                name for name in names if not from_an_example(name, conversation_text))}
        kept.append(entry)
    return kept


def _attributed(entries: list[dict], conversation_text: str) -> list[dict]:
    """Keep who said what (the attribution guard), in code after the model's reply.

    Facts about the user come only from the user's own lines. When the window has lines of the
    other side with words of their own (Row-Bot's trusted answers, or another person's), a fact
    the reply says only the other side said ("said_by": "assistant") is dropped when it would be
    the user's: an entity under "User", "User's ...", "me" or one of the user's names, one in a
    category that is the user's own (preference, fact, skill), or a relation with the user at
    either end. Without such lines everything came from the user. A reply that leaves "said_by"
    out is read as the user's (the schema asks for it). What is kept records its side
    (``evidence_role``).
    """
    if not _OTHER_SIDE_LINE.search(conversation_text):
        return [{**entry, "said_by": "user", "evidence_role": "user"} for entry in entries]
    names = _user_names(entries, conversation_text)
    kept: list[dict] = []
    for entry in entries:
        said_by = "assistant" if str(entry.get("said_by") or "").strip().lower() == "assistant" else "user"
        if said_by == "assistant":
            if entry.get("relation_type"):
                users = _names_the_user(entry.get("source_subject", ""), names) or _names_the_user(
                    entry.get("target_subject", ""), names)
            else:
                users = (str(entry.get("category") or "").strip().lower() in _USER_ONLY_CATEGORIES
                         or _names_the_user(entry.get("subject", ""), names)
                         or _names_the_user(entry.get("aliases", ""), names))
            if users:
                logger.info("Extraction: left out a %s only the other side said, saved as the user's",
                            "link" if entry.get("relation_type") else "fact")
                continue
        kept.append({**entry, "said_by": said_by, "evidence_role": said_by})
    return kept


def _day_name(day: date, year: int) -> str:
    text = f"{day.strftime('%A')} {day.day} {day.strftime('%B')}"
    return text if day.year == year else f"{text} {day.year}"


def _dated_line(day: date) -> str:
    """The conversation's date, and the weeks either side of it by weekday, so a relative date
    ("last Friday", "next Tuesday") is read off a list, not worked out."""
    before = ", ".join(_day_name(day - timedelta(days=back), day.year) for back in range(7, 0, -1))
    after = ", ".join(_day_name(day + timedelta(days=ahead), day.year) for ahead in range(1, 8))
    return (
        f"This conversation is dated {day.strftime('%A')}, {day.day} {day.strftime('%B %Y')}.\n"
        f"The week before it: {before} {day.year}.\n"
        f"The week after it: {after} {day.year}."
    )


def _extract_from_conversation(conversation_text: str, *, dated: date | None = None) -> list[dict]:
    """Call the LLM to extract personal facts from a conversation said on *dated* (today when not known).

    An unattended background call (WP C1): the default chat model at the
    lowest reasoning effort, a bounded reply, a JSON schema where the provider
    takes one, and the JSON-array parser for every other reply. A call that
    fails returns ``_NoReply()``. The date comes after the instructions, so
    their cached prefix is the same every day.
    """
    try:
        from langchain_core.messages import HumanMessage
        from row_bot.providers.background import invoke_background

        prompt = EXTRACTION_PROMPT.format(conversation=conversation_text, dated=_dated_line(dated or date.today()))
        raw = invoke_background("extraction", [HumanMessage(content=prompt)], answer=_extraction_answer())
    except Exception as exc:
        logger.warning("Memory extraction LLM call failed: %s", exc)
        return _NoReply()
    try:
        from row_bot.providers.background import list_field

        data = list_field(raw, "memories")
        if data is None:
            # Try to find JSON array in the response (bracket-counting
            # handles nested arrays correctly, unlike greedy regex).
            import row_bot.knowledge_graph as _kg_parse
            _json_str = _kg_parse.extract_json_block(raw, "[")
            if not _json_str:
                return []
            data = json.loads(_json_str)
        if not isinstance(data, list):
            return []
        # Validate each entry
        valid = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            # A schema reply fills every field; an empty one was not given.
            entry = {key: value for key, value in entry.items() if value != ""}
            # Entity object: has category + subject + content
            if (
                entry.get("category")
                and entry.get("subject")
                and entry.get("content")
            ):
                valid.append(entry)
            # Relation object: has relation_type + source_subject + target_subject
            elif (
                entry.get("relation_type")
                and entry.get("source_subject")
                and entry.get("target_subject")
            ):
                valid.append(entry)
        return _attributed(_without_the_examples(valid, conversation_text), conversation_text)
    except Exception as exc:
        logger.warning("Memory extraction reply could not be read: %s", exc)
        return []


def _json_props(raw) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "{}")
        except (json.JSONDecodeError, TypeError):
            raw = {}
    return raw if isinstance(raw, dict) else {}


def _extraction_method_for_source(source: str) -> str:
    if source.startswith("document:"):
        return "document"
    if source.startswith("dream_"):
        return "dream"
    if source == "live":
        return "live"
    return "extraction"


def _entry_properties(entry: dict, source: str, source_context: dict | None) -> dict:
    import row_bot.memory_evolution as memory_evo

    props = _json_props(entry.get("properties", {}))
    props.setdefault("extraction_method", _extraction_method_for_source(source))
    nested_context = _json_props(props.get("source_context", {}))
    if source.startswith("document:"):
        nested_context.setdefault("kind", "document")
        nested_context.setdefault("display_name", source.removeprefix("document:"))
        props.setdefault("memory_tier", "resource")
    else:
        nested_context.setdefault("kind", "thread")
    if source_context:
        nested_context.update({k: v for k, v in source_context.items()
                               if v is not None and k != project_memory.KEY})
        if source_context.get(project_memory.KEY):
            project_memory.tag(props, source_context[project_memory.KEY], entry.get("subject", ""))
        if source_context.get("thread_id"):
            props.setdefault("source_thread_id", source_context["thread_id"])
        if source_context.get("thread_name"):
            props.setdefault("source_thread_name", source_context["thread_name"])
        if source_context.get("message_index") is not None:
            props.setdefault("source_message_index", source_context["message_index"])
    props["source_context"] = nested_context
    for key in ("evidence", "evidence_role", "confidence", "memory_tier"):
        if entry.get(key) is not None:
            props.setdefault(key, entry[key])
    return memory_evo.normalize_properties(
        props,
        source=source,
        entity_type=entry.get("category", ""),
    )


def _merge_properties(existing: dict, incoming: dict) -> dict:
    """The properties of a document's memory another reading adds to; where it was first learned stays."""
    import row_bot.memory_evolution as memory_evo
    from row_bot.memory_origins import without_labels

    return memory_evo.merge_properties(
        existing.get("properties", {}),
        without_labels(incoming),
        source=existing.get("source", ""),
        entity_type=existing.get("entity_type", existing.get("category", "")),
        high_authority=False,
    )


def _reconcile_entities(extracted: list[dict], source: str, source_context: dict | None, *,
                        validate=None, invoke=None, dated: date | None = None,
                        stop=None) -> tuple[dict[str, str], int]:
    """Reconcile a chat's (or an import's) new memories with saved ones; their subjects mapped to the
    memories that now hold them, and how many memories were added or changed."""
    import row_bot.knowledge_graph as kg
    import row_bot.memory_reconcile as reconcile

    categories = _extraction_categories()
    memories: list[reconcile.NewMemory] = []
    for entry in extracted:
        category = str(entry.get("category", "")).lower().strip()
        subject = str(entry.get("subject", "")).strip()
        content = str(entry.get("content", "")).strip()
        if category not in categories or not subject or not content:
            continue
        aliases = entry.get("aliases", "")
        if isinstance(aliases, list):
            aliases = ", ".join(str(alias) for alias in aliases)
        memories.append(reconcile.NewMemory(
            category, subject, content, aliases=str(aliases or "").strip(), source=source,
            properties=_entry_properties(entry, source, source_context),
        ))
    if not memories:
        return {}, 0
    outcomes = reconcile.reconcile(memories, actor="extraction", invoke=invoke,
                                   purpose="extraction", validate=validate, today=dated, stop=stop)
    mapped: dict[str, str] = {}
    for outcome in outcomes:
        names = [outcome.memory.subject, *outcome.memory.aliases.split(",")]
        for name in names:
            if name.strip():
                mapped[kg._normalize_subject(name)] = outcome.entity_id
        logger.info("Memory %s: [%s] %s", outcome.action, outcome.memory.category, outcome.entity_id)
    return mapped, sum(1 for outcome in outcomes if outcome.action != "skip")


def _dedup_and_save(
    extracted: list[dict],
    source: str = "extraction",
    source_context: dict | None = None,
    *, validate=None, invoke=None, dated: date | None = None, stop=None,
) -> int:
    """Save extracted memories and relations, deduplicating against existing ones.

    Uses ``find_by_subject(category=None, ...)`` — a deterministic SQL
    lookup by normalised subject across **all** categories.  This avoids
    duplicates when the extraction LLM classifies a fact into a different
    category than the live tool did (e.g. ``event/dad`` vs ``person/Dad``).

    Also processes extracted ``relations`` — connecting entities that
    the LLM identified as related.

    Parameters
    ----------
    source : str
        Value for the ``source`` field on saved entities/relations.
        Defaults to ``"extraction"`` for conversation extraction.
        Document extraction passes ``"document:<filename>"``.
    source_context : dict, optional
        Thread/document provenance to store in entity properties.
    dated : date, optional
        When the conversation was said: reconcile's "today" (``date.today()`` when not given).
    stop : callable, optional
        Asked before each save; True ends the saving there. What Row-Bot saves by itself passes
        ``_memory_off``; an import the person started doesn't.

    Returns the number of new/updated memories + relations.
    """
    from row_bot.memory import find_by_subject, get_memory, save_memory, update_memory
    import row_bot.knowledge_graph as kg

    categories = _extraction_categories()  # never self_knowledge: those are Learning's lessons
    scopes = project_memory.Scopes()
    # The projects these facts belong to: their chat's, or their document's (P5).
    projects = scopes.of({"source": source, "properties": {
        project_memory.KEY: (source_context or {}).get(project_memory.KEY)}})

    def joinable(entity: dict) -> bool:
        """Whether a document's fact may be written into a memory: this document's, or another's when neither is in
        a project (a document's memories move with it). Never what the person or a chat said."""
        held = str(entity.get("source") or "")
        return held == source or (held.startswith("document:") and scopes.of(entity) == projects == frozenset())

    def reachable(entity: dict) -> bool:
        """Whether a fact from here may link to a memory: not to one that belongs only to other projects."""
        if projects == frozenset():
            return True
        theirs = scopes.of(entity)
        return theirs is not None and (not theirs or bool(theirs & (projects or frozenset())))

    saved_count = 0
    strict = {"validate":validate} if validate is not None else {}
    if validate is not None:
        validate()
    # Only this extraction context defers projections; source work is durable.
    with kg.projection_batch(drain_on_exit=False):

        # ── Pass 1: save/update entities and build a subject→id map ──────
        subject_to_id: dict[str, str] = {}

        # Pre-populate the map with the "User" entity if it exists
        user_entity = find_by_subject(None, "User")
        if user_entity:
            subject_to_id[kg._normalize_subject("User")] = user_entity["id"]

        if not source.startswith("document:"):
            mapped, changed = _reconcile_entities(extracted, source, source_context, validate=validate, invoke=invoke,
                                                  dated=dated, stop=stop)
            subject_to_id.update(mapped)
            saved_count += changed
        for entry in extracted if source.startswith("document:") else ():
            if stop is not None and stop():
                break
            if validate is not None:
                validate()
            category = entry.get("category", "").lower().strip()
            if category not in categories:
                continue
            subject = entry["subject"].strip()
            content = entry["content"].strip()
            if not subject or not content:
                continue
            properties = _entry_properties(entry, source, source_context)

            # Extract optional aliases from the LLM output (may be str or list)
            raw_aliases = entry.get("aliases", "")
            if isinstance(raw_aliases, list):
                raw_aliases = ", ".join(str(a) for a in raw_aliases)
            new_aliases = (raw_aliases or "").strip()

            # Check for existing memory with same subject (any category), among documents only: a
            # document never rewrites, relabels or flags something the person said.
            existing = find_by_subject(None, subject, joinable)

            # Semantic fallback — catches synonyms (e.g. "Father" vs "Dad")
            if not existing:
                try:
                    _hits = kg.semantic_search(f"{subject}: {content}", top_k=1, threshold=0.80, accept=joinable)
                    existing = _hits[0] if _hits else None
                except Exception:
                    if validate is not None:
                        raise
                    pass

            if existing:
                subject_to_id[kg._normalize_subject(subject)] = existing["id"]

                # Merge aliases if the LLM provided new ones
                update_kwargs: dict = {}
                if new_aliases:
                    old_aliases = existing.get("aliases", "") or ""
                    old_set = {a.strip().lower() for a in old_aliases.split(",") if a.strip()}
                    new_set = {a.strip() for a in new_aliases.split(",") if a.strip()}
                    to_add = [a for a in new_set if a.lower() not in old_set]
                    if to_add:
                        merged = (old_aliases + ", " + ", ".join(to_add)).strip(", ")
                        update_kwargs["aliases"] = merged
                        # Also register each new alias in the subject→id map
                        for alias in to_add:
                            subject_to_id[kg._normalize_subject(alias)] = existing["id"]

                # Memory about this subject already exists — merge content if
                # the extraction produced genuinely new information.
                old_content = existing.get("content", "").strip()
                if content.lower() in old_content.lower():
                    # Extracted content already captured — nothing new
                    merged_content = old_content
                    content_changed = False
                elif old_content.lower() in content.lower():
                    # Extracted content is a superset — replace
                    merged_content = content
                    content_changed = True
                else:
                    # Both have unique info — check for contradiction before
                    # merging.  Reuse the same LLM-based check that the live
                    # memory tool uses to prevent conflicting facts.
                    try:
                        from row_bot.memory_evolution import on_hold
                        from row_bot.tools.memory_tool import _check_contradiction
                        # Without ``invoke`` this runs on the extraction worker,
                        # outside any turn, so the check uses the default model (D1).
                        # One held for review is read by no model: both stand in it until the person decides.
                        conflict = None if on_hold(existing) else _check_contradiction(old_content, content, subject,
                            **strict, **({"invoke":invoke} if invoke is not None else {}))
                        if conflict:
                            try:
                                import row_bot.memory_evolution as memory_evo

                                memory_evo.mark_needs_review(
                                    existing["id"],
                                    conflict,
                                    actor="document_extraction" if source.startswith("document:") else "extraction",
                                    incoming={
                                        "subject": subject,
                                        "category": category,
                                        "content": content,
                                        "source": source,
                                    },
                                    **strict,
                                )
                            except Exception:
                                if validate is not None:
                                    raise
                                logger.debug("Failed to mark extraction conflict for review", exc_info=True)
                            logger.warning(
                                "Extraction contradicts %s — skipping merge",
                                existing["id"],
                            )
                            merged_content = old_content
                            content_changed = False
                        else:
                            joined = " " if old_content.endswith((".", "!", "?")) else ". "
                            merged_content = f"{old_content}{joined}{content}"
                            content_changed = True
                    except Exception as exc:
                        if validate is not None:
                            raise
                        logger.warning(
                            "Extraction contradiction check failed for %s: %s — keeping existing content",
                            existing["id"], exc,
                        )
                        merged_content = old_content
                        content_changed = False

                if content_changed or update_kwargs:
                    try:
                        update_kwargs["properties"] = _merge_properties(existing, properties)
                        if update_memory(
                            existing["id"],
                            merged_content,
                            expected_updated_at=existing["updated_at"],
                            origin=source,
                            **update_kwargs,
                            **strict,
                        ) is None:
                            # Edited or deleted while the two were compared: what is there stays as it is, and
                            # something it doesn't say is saved on its own.
                            now = get_memory(existing["id"])
                            if not content_changed or (now and content.lower() in (now.get("content") or "").lower()):
                                continue
                            existing = save_memory(category, subject, content, tags="", source=source,
                                                   properties=properties, **strict)
                            subject_to_id[kg._normalize_subject(subject)] = existing["id"]
                        saved_count += 1
                        logger.info(
                            "Updated memory %s via extraction",
                            existing["id"],
                        )
                    except Exception as exc:
                        if validate is not None:
                            raise
                        logger.debug("Failed to update memory: %s", exc)
                # else: existing content is already richer and no alias update needed
            else:
                # No match — save as new
                try:
                    result = save_memory(
                        category, subject, content,
                        tags="", source=source, properties=properties,
                        **strict,
                    )
                    subject_to_id[kg._normalize_subject(subject)] = result["id"]

                    # If we created a new entity with aliases, update it. Saving under "User" adds to the person's
                    # own record instead, which keeps its words, names and source.
                    if new_aliases and result["created_at"] == result["updated_at"]:
                        try:
                            update_memory(
                                result["id"],
                                result["content"],
                                expected_updated_at=result["updated_at"],
                                aliases=new_aliases,
                                **strict,
                            )
                            for alias in new_aliases.split(","):
                                alias = alias.strip()
                                if alias:
                                    subject_to_id[kg._normalize_subject(alias)] = result["id"]
                        except Exception:
                            if validate is not None:
                                raise
                            pass

                    saved_count += 1
                    logger.info("Auto-saved memory: [%s] %s", category, result["id"])
                except Exception as exc:
                    if validate is not None:
                        raise
                    logger.debug("Failed to save memory: %s", exc)

        # ── Pass 2: save extracted relations ─────────────────────────────
        relations = [e for e in extracted if e.get("relation_type")]
        _EXTRACTION_BANNED_TYPES = {
            "related_to", "associated_with", "connected_to", "linked_to",
            "has_relation", "involves", "correlates_with",
        }

        for rel in relations:
            if stop is not None and stop():
                break
            if validate is not None:
                validate()
            src_subj = kg._normalize_subject(rel.get("source_subject", "").strip())
            tgt_subj = kg._normalize_subject(rel.get("target_subject", "").strip())
            rel_type = rel.get("relation_type", "").strip()
            rel_confidence = rel.get("confidence", 0.8)
            if not src_subj or not tgt_subj or not rel_type:
                continue

            # Checked on the canonical label; saved with the one given, so add_relation can turn a
            # label that reads the other way ("written_by") around.
            if kg.normalize_relation_type(rel_type) in _EXTRACTION_BANNED_TYPES:
                logger.info(
                    "Extraction skipped a relation of a vague type",
                )
                continue

            # Reject low-confidence relations (<0.80)
            if isinstance(rel_confidence, (int, float)) and rel_confidence < 0.80:
                logger.info(
                    "Extraction skipped a low-confidence relation (%.2f)",
                    rel_confidence,
                )
                continue

            # Resolve subjects to entity IDs
            src_id = subject_to_id.get(src_subj)
            tgt_id = subject_to_id.get(tgt_subj)

            # Try database lookup if not in our local map
            if not src_id:
                found = find_by_subject(None, rel.get("source_subject", "").strip(), reachable)
                if found:
                    src_id = found["id"]
            if not tgt_id:
                found = find_by_subject(None, rel.get("target_subject", "").strip(), reachable)
                if found:
                    tgt_id = found["id"]

            # Semantic fallback — high threshold to avoid false matches.
            # Catches name variants the LLM uses that don't match subjects or aliases
            # (e.g. "Father" when entity stored as "Dad").
            if not src_id:
                try:
                    _hits = kg.semantic_search(
                        rel.get("source_subject", "").strip(), top_k=1, threshold=0.80, accept=reachable)
                    if _hits:
                        src_id = _hits[0]["id"]
                except Exception:
                    if validate is not None:
                        raise
                    pass
            if not tgt_id:
                try:
                    _hits = kg.semantic_search(
                        rel.get("target_subject", "").strip(), top_k=1, threshold=0.80, accept=reachable)
                    if _hits:
                        tgt_id = _hits[0]["id"]
                except Exception:
                    if validate is not None:
                        raise
                    pass

            if src_id and tgt_id:
                try:
                    rel_props = {}
                    if source_context and source_context.get("thread_id"):
                        rel_props["source_thread_ids"] = [source_context["thread_id"]]
                    evidence = (rel.get("evidence", "") or "").strip()
                    if evidence:
                        rel_props["evidence"] = evidence[:500]
                    result = kg.add_relation(
                        src_id, tgt_id, rel_type,
                        source=source,
                        confidence=rel_confidence if isinstance(rel_confidence, (int, float)) else 0.8,
                        properties=rel_props or None,
                        **strict,
                    )
                    if result:
                        saved_count += 1
                        logger.info(
                            "Auto-linked: %s → %s (%s)",
                            src_id, tgt_id, result["id"],
                        )
                except Exception as exc:
                    if validate is not None:
                        raise
                    logger.debug("Failed to save relation: %s", exc)

    return saved_count


# ── Per-conversation watermark ───────────────────────────────────────────────
#
# Kept in ``thread_meta.memory_extraction_json``, so it goes with the conversation:
#   {"v": 1, "revision": <checkpoint read>, "count": <messages read>,
#    "anchors": [{"id": <message id or "">, "i": <index>, "h": <content hash>}, ...]}
# The anchors are the last messages read, newest last.  A run resumes after the
# newest anchor still there with the same content: a retried answer or an
# edited message is read again, and a history that was replaced is read from
# its end, within the budget.

_NEVER = "2000-01-01T00:00:00"
_WATERMARK_VERSION = 1
_ANCHORS = 3
_OVERLAP_MESSAGES = 2  # messages already read, sent before the new ones as context
_CONVERSATION_BUDGET = 6000  # characters of conversation per extraction call
# Calls in one run, over all conversations: a long backlog is read over several runs, oldest first.
_CALLS_PER_RUN = 24
_EARLIER_LABEL = "[Earlier in this conversation, already read: context only]"
_NEW_LABEL = "[New since then]"

# Conversations where no person states facts about themselves: workflow runs,
# delegated Agents' threads and Row-Bot's own temporary threads.
_WORKFLOW_NAME_PREFIX = "⚡"
_SKIPPED_THREAD_TYPES = frozenset({"agent_child", "proactive"})
_INTERNAL_THREAD_PREFIXES = ("orchestration-synthesis:",)


@dataclass(frozen=True)
class _Unread:
    messages: list[dict]
    start: int  # the first message not read yet
    revision: str  # the checkpoint the messages came from
    updated: str = ""  # when the conversation last changed: the date of messages its turns did not date


def _message_hash(message: dict) -> str:
    # The first 2,000 characters: all that was loaded of any message before answers were read at more,
    # so a watermark saved then still finds its messages.
    text = f"{message.get('role', '')}\n{str(message.get('content', ''))[:_PERSON_CHARS]}"
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def _watermark_for(messages: list[dict], revision: str) -> dict:
    """A watermark at the end of *messages*."""
    first = max(0, len(messages) - _ANCHORS)
    return {
        "v": _WATERMARK_VERSION,
        "revision": str(revision or ""),
        "count": len(messages),
        "anchors": [
            {"id": str(messages[index].get("id") or ""), "i": index, "h": _message_hash(messages[index])}
            for index in range(first, len(messages))
        ],
    }


def _parse_watermark(raw: str) -> dict | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(value, dict) or value.get("v") != _WATERMARK_VERSION:
        return None
    return value if isinstance(value.get("anchors"), list) else None


def _anchor_index(messages: list[dict], anchor: dict) -> int | None:
    digest = str(anchor.get("h") or "")
    message_id = str(anchor.get("id") or "")
    if message_id:
        for index in range(len(messages) - 1, -1, -1):
            if str(messages[index].get("id") or "") == message_id:
                return index if _message_hash(messages[index]) == digest else None
        return None
    index = anchor.get("i")
    if isinstance(index, int) and 0 <= index < len(messages) and _message_hash(messages[index]) == digest:
        return index
    return None


def _resume_index(messages: list[dict], watermark: dict) -> int:
    """The first message after the newest anchor still there unchanged; 0 when none is."""
    for anchor in reversed(watermark.get("anchors") or []):
        if isinstance(anchor, dict):
            index = _anchor_index(messages, anchor)
            if index is not None:
                return index + 1
    return 0


def _thread_watermarks() -> dict[str, tuple[str, str]]:
    """``{thread id: (thread type, watermark json)}`` for every conversation."""
    from row_bot import threads

    try:
        threads._ensure_thread_db()
        with closing(sqlite3.connect(threads.DB_PATH, timeout=30)) as conn:
            rows = conn.execute(
                "SELECT thread_id, COALESCE(thread_type, ''), COALESCE(memory_extraction_json, '') "
                "FROM thread_meta"
            ).fetchall()
    except Exception:
        logger.debug("Could not read the memory extraction watermarks", exc_info=True)
        return {}
    return {str(row[0]): (str(row[1]), str(row[2])) for row in rows}


def _save_watermark(thread_id: str, watermark: dict) -> None:
    from row_bot import threads

    encoded = json.dumps(watermark, sort_keys=True, separators=(",", ":"))
    try:
        with closing(threads.open_to_write(timeout=30)) as conn, conn:
            # Neither updated_at nor client_revision moves: the conversation did not change.
            conn.execute(
                "UPDATE thread_meta SET memory_extraction_json = ? "
                "WHERE thread_id = ? AND COALESCE(memory_extraction_json, '') != ?",
                (encoded, thread_id, encoded),
            )
    except Exception:
        logger.debug("Could not save the memory extraction watermark of %s", thread_id, exc_info=True)


def _checkpoint_revision(thread_id: str) -> str:
    try:
        from row_bot.threads import get_latest_checkpoint_revision

        return str(get_latest_checkpoint_revision(thread_id) or "")
    except Exception:
        logger.debug("Could not read the checkpoint revision of %s", thread_id, exc_info=True)
        return ""


def _skipped_thread(thread_id: str, name: str, thread_type: str, workflow_ids: set[str],
                    incognito_ids: set[str]) -> bool:
    return (
        name.startswith(_WORKFLOW_NAME_PREFIX)
        or thread_id in workflow_ids
        or thread_id in incognito_ids
        or thread_type in _SKIPPED_THREAD_TYPES
        or thread_id.startswith(_INTERNAL_THREAD_PREFIXES)
    )


def read_to_end(thread_id: str) -> None:
    """Move a conversation's watermark to its end: what it holds now is never read (incognito turned off)."""
    revision = _checkpoint_revision(thread_id)  # Before the messages, as _unread reads them.
    _save_watermark(thread_id, _watermark_for(_get_thread_messages(thread_id), revision))


def _unread(thread_id: str, updated: str, watermark: dict | None, cutoff: str,
            created: str = "") -> _Unread | None:
    """What a conversation holds past its watermark, or None when there is nothing to read.

    A conversation whose checkpoint is the one its watermark read is not even
    loaded: a rename or a setting moves ``updated_at`` but writes no message.
    """
    # Read before the messages, so a message written in between is read next time.
    revision = _checkpoint_revision(thread_id)
    if watermark is not None and revision and watermark.get("revision") == revision:
        return None
    messages = _get_thread_messages(thread_id)
    if watermark is None:
        if not updated or updated <= cutoff:
            # Read before watermarks existed, and unchanged since: start from its end.
            _save_watermark(thread_id, _watermark_for(messages, revision))
            return None
        # Started since: read in full. Started before and changed since: its newest window, once (the old rule).
        start = 0 if created and created > cutoff else _newest_window_start(messages)
    else:
        start = _resume_index(messages, watermark)
    if not any(message.get("role") == "user" for message in messages[start:]):
        # Nothing new from the person: no call, the watermark just moves on.
        _save_watermark(thread_id, _watermark_for(messages, revision))
        return None
    return _Unread(messages, start, revision, updated)


def _window_date(messages: list[dict], updated: str) -> date | None:
    """The date of a window's messages: the newest one's turn, else when the conversation last changed."""
    for message in reversed(messages):
        if message.get("date"):
            return date.fromisoformat(str(message["date"]))
    try:
        return datetime.fromisoformat(updated).date() if updated else None
    except ValueError:
        return None


def _newest_window_start(messages: list[dict]) -> int:
    """Where the newest ``_CONVERSATION_BUDGET`` characters of *messages* begin."""
    used = 0
    for index in range(len(messages) - 1, -1, -1):
        used += len(_format_conversation([messages[index]])) + 1
        if used > _CONVERSATION_BUDGET:
            return min(index + 1, len(messages) - 1)
    return 0


def _conversation_windows(messages: list[dict], start: int) -> list[tuple[str, int]]:
    """The unread messages as the texts extraction calls read, oldest first, each with the index just after
    its last message.

    Each window holds up to ``_CONVERSATION_BUDGET`` characters, after up to two messages already read, as
    context. Every unread message is in one window: before, only the newest 6,000 characters of what was
    unread were read and the rest was passed over for good (memory audit, Nov 2026). A message longer than
    the budget gets a window of its own. A window holds one day's messages, so it has one date
    (``_window_date``).
    """
    windows: list[tuple[str, int]] = []
    index = start
    while index < len(messages):
        kept: list[str] = []
        used = 0
        end = index
        day = ""
        while end < len(messages):
            line = _format_conversation([messages[end]])
            said = str(messages[end].get("date") or "")
            if line and kept and (used + len(line) + 1 > _CONVERSATION_BUDGET or (day and said and said != day)):
                break
            day = day or said
            if line:
                kept.append(line)
                used += len(line) + 1
            end += 1
        parts: list[str] = []
        if index:
            context = _format_conversation(messages[max(0, index - _OVERLAP_MESSAGES):index])
            labels = len(_EARLIER_LABEL) + len(_NEW_LABEL) + 3
            if context and used + len(context) + labels <= _CONVERSATION_BUDGET:
                parts += [_EARLIER_LABEL, context, _NEW_LABEL]
        if any(message.get("role") == "user" for message in messages[index:end]):
            windows.append(("\n".join(parts + kept), end))
        else:
            windows.append(("", end))  # Nothing from the person: no call, the watermark moves past it.
        index = end
    return windows


# ── Public API ───────────────────────────────────────────────────────────────

def run_extraction(
    on_status=None,
    exclude_thread_ids: set[str] | None = None,
    *,
    should_continue=None,
) -> int:
    """Read what was said in each conversation since its watermark and save new memories.

    While it runs it says which model it uses (``running_model``), so personal-model training
    waits for it; with a local model it waits instead while a personal model trains (O41).
    The parameters and result are ``_read_conversations``'.
    """
    global _running_model
    from row_bot.models import get_current_model

    if _memory_off():
        if on_status:
            on_status("Memory is off: no conversations are read")
        return 0
    memory_switch.settle()
    model = str(get_current_model() or "").strip()
    with _running_lock:
        # Set first: training checks it before it starts, so the two never both begin.
        _running_model = model or None
    try:
        if model and _personal_model_training_here(model):
            logger.info("Memory extraction deferred — a personal model is training on this computer")
            if on_status:
                on_status("Waiting while your personal model trains")
            return 0
        return _read_conversations(on_status, exclude_thread_ids, should_continue=should_continue)
    finally:
        with _running_lock:
            _running_model = None


def _read_conversations(
    on_status=None,
    exclude_thread_ids: set[str] | None = None,
    *,
    should_continue=None,
) -> int:
    """Read what was said in each conversation since its watermark and save new memories.

    Parameters
    ----------
    on_status : callable, optional
        Called with status strings for UI feedback, e.g. ``on_status("Processing 3 threads…")``.
    exclude_thread_ids : set[str], optional
        Thread IDs to skip (e.g. the currently active conversation) to
        avoid racing with live tool calls.
    should_continue : callable, optional
        Asked before each conversation; False stops the run there and the
        conversations not read yet wait for the next run.
        ``run_extraction_if_idle`` passes ``is_app_idle``, so a person coming
        back or a turn starting stops it.

    Returns
    -------
    int
        Number of new/updated memories saved.
    """
    from row_bot.models import get_current_model
    from row_bot.threads import _list_threads, get_workflow_thread_ids, incognito_state, incognito_thread_ids

    person_away = should_continue

    def should_continue() -> bool:
        return not _memory_off() and (person_away is None or person_away())

    if not str(get_current_model() or "").strip():
        # Nothing is preset (decision 9). Leave the bookmark where it is so the
        # conversations are read once a model is chosen, instead of skipped.
        if on_status:
            on_status("Waiting for a model: memories are read once one is chosen")
        return 0

    state = _load_state()
    # A conversation without a watermark was last read before watermarks existed.
    # It follows the old rule once: read when it changed after the last run then.
    cutoff = str(state.setdefault("watermark_cutoff", state.get("last_extraction") or _NEVER))
    exclude = exclude_thread_ids or set()

    threads = _list_threads()
    if not threads:
        if on_status:
            on_status("No conversations to process")
        state["last_extraction"] = datetime.now().isoformat()
        _save_state(state)
        return 0

    # Workflow runs, delegated Agents' threads and Row-Bot's temporary threads
    # hold no user-stated facts; incognito conversations are never read (N11);
    # the open conversation races live tool calls.
    watermarks = _thread_watermarks()
    workflow_ids = get_workflow_thread_ids()
    incognito_ids = incognito_thread_ids()
    due: list[tuple[str, str, _Unread]] = []
    for tid, name, _created, updated, *_rest in threads:
        if tid in exclude:
            continue
        thread_type, raw_watermark = watermarks.get(str(tid), ("", ""))
        if _skipped_thread(str(tid), str(name or ""), thread_type, workflow_ids, incognito_ids):
            continue
        unread = _unread(str(tid), str(updated or ""), _parse_watermark(raw_watermark), cutoff, str(_created or ""))
        if unread is not None:
            due.append((tid, name, unread))

    if not due:
        if on_status:
            on_status("No new conversations since last extraction")
        state["last_extraction"] = datetime.now().isoformat()
        _save_state(state)
        return 0

    if on_status:
        on_status(f"Scanning {len(due)} conversation(s) for memories…")

    total_saved = 0
    scanned = 0
    calls = 0
    islands_repaired = 0
    journal_entry = {
        "timestamp": datetime.now().isoformat(),
        "threads_scanned": 0,
        "thread_details": [],
        "entities_saved": 0,
        "contradictions_blocked": 0,
        "low_confidence_skipped": 0,
        "errors": [],
    }

    for tid, name, unread in due:
        if not should_continue():
            logger.info("Memory extraction stopped: memory is off, or the app is in use; %d conversation(s) wait",
                        len(due) - scanned)
            break

        if incognito_state(tid).incognito:
            continue  # Turned incognito since the run began: it is not read.
        if calls >= _CALLS_PER_RUN:
            break  # The rest is read next run, from its watermark.

        if on_status:
            on_status(f"Extracting memories from: {name}")

        thread_extracted = thread_saved = 0
        finished = True
        stopped = False
        begin = unread.start
        for text, end in _conversation_windows(unread.messages, unread.start):
            dated = _window_date(unread.messages[begin:end], unread.updated)
            begin = end
            if text:
                if calls >= _CALLS_PER_RUN or not should_continue():
                    finished = False
                    break
                calls += 1
                extracted = _extract_from_conversation(text, dated=dated)
                if incognito_state(tid).incognito:
                    # Turned incognito while it was being read: nothing more from it is saved or read.
                    finished = stopped = False
                    break
                if _memory_off():
                    # Switched off while it was being read: nothing from it is saved, and the run ends.
                    finished, stopped = False, True
                    break
                if isinstance(extracted, _NoReply):
                    # No reply from the model: the rest of this conversation, and the others, stay unread.
                    journal_entry["errors"].append("The model did not reply; the rest waits for the next run")
                    finished, stopped = False, True
                    break
                if extracted:
                    from row_bot.memory_reconcile import ReconcileUnavailable

                    # A project's chat: what is learned there is that project's (P5).
                    project_id = project_memory.chat_project(tid)
                    if project_id is None:
                        journal_entry["errors"].append("A chat's project couldn't be read; the rest waits for the next run")
                        finished, stopped = False, True
                        break
                    try:
                        count = _dedup_and_save(
                            extracted,
                            source="extraction",
                            source_context={
                                "thread_id": tid,
                                "thread_name": name,
                                "chat_project_id": project_id or None,
                            },
                            dated=dated,
                            stop=_memory_off,
                        )
                    except ReconcileUnavailable:
                        journal_entry["errors"].append("The model did not reply; the rest waits for the next run")
                        finished, stopped = False, True
                        break
                    total_saved += count
                    thread_extracted += len(extracted)
                    thread_saved += count
                    if _memory_off():
                        finished, stopped = False, True  # Switched off while it saved: read again once it's on.
                        break
            # Read to here: a later run starts after it. Until the whole conversation is read, the
            # watermark names no checkpoint, so the next run loads the conversation again.
            at_end = end >= len(unread.messages)
            _save_watermark(tid, _watermark_for(unread.messages[:end], unread.revision if at_end else ""))
        scanned += 1
        logger.info("Thread %s: extracted %d, saved %d", tid, thread_extracted, thread_saved)
        journal_entry["thread_details"].append({
            "thread": name or tid,
            "extracted": thread_extracted,
            "saved": thread_saved,
            **({} if finished else {"read_to_end": False}),
        })
        if stopped:
            break

    # One bounded canonical projection drain after all conversation writes.
    projection_pending = False
    try:
        import row_bot.knowledge_graph as kg
        if total_saved:
            projection = kg.repair_projections(max_entities=1000, cancelled=_timer_stop.is_set)
            projection_pending = not projection["complete"]
            if projection_pending:
                journal_entry["errors"].append("Saved memory has pending projection repair")
    except Exception as exc:
        projection_pending = True
        journal_entry["errors"].append("Saved memory projection repair failed")
        logger.warning("Post-extraction projection repair failed: %s", exc)
    finally:
        if total_saved:
            try:
                from row_bot.embedding_config import get_embedding_config
                from row_bot.embedding_providers import release_embedding_resources

                if get_embedding_config().get("auto_unload", False):
                    release_embedding_resources("memory extraction complete")
            except Exception:
                logger.debug("Memory embedding resource release failed", exc_info=True)

    waiting = len(due) - scanned
    state["last_extraction"] = datetime.now().isoformat()
    state["threads_scanned"] = scanned
    state["entities_saved"] = total_saved
    state["projection_pending"] = projection_pending
    _save_state(state)

    # Append journal entry
    journal_entry["threads_scanned"] = scanned
    journal_entry["entities_saved"] = total_saved
    journal_entry["islands_repaired"] = islands_repaired
    journal_entry["summary"] = (
        f"{scanned} thread(s) scanned, {total_saved} saved, "
        f"{islands_repaired} island(s) repaired"
    )
    if waiting:
        journal_entry["threads_waiting"] = waiting
        journal_entry["summary"] += f", {waiting} left for the next run"
    _append_extraction_journal(journal_entry)
    logger.info("Memory extraction complete: %s", journal_entry["summary"])

    if on_status:
        later = f"; {waiting} conversation(s) left for the next run" if waiting else ""
        if total_saved:
            suffix = "; projection repair pending" if projection_pending else ""
            on_status(f"Extracted {total_saved} new memory(s){suffix}{later}")
        else:
            on_status(f"No new memories found{later}")

    return total_saved


def run_extraction_if_idle(on_status=None, exclude_thread_ids: set[str] | None = None) -> int:
    """Run extraction only while the foreground app is idle, stopping when it no longer is."""
    if not is_app_idle():
        logger.info("Memory extraction deferred; app is active (idle %.0fs)", idle_seconds())
        return 0
    count = run_extraction(on_status=on_status, exclude_thread_ids=exclude_thread_ids,
                           should_continue=is_app_idle)
    refresh_memory_vectors_if_idle()
    return count


def refresh_memory_vectors_if_idle() -> int:
    """While idle, move a bounded batch of memory search vectors to the current text (F54).

    Vectors saved before F54 also embedded each memory's properties. They keep
    serving search; each idle run re-embeds up to ``_VECTOR_REFRESH_PER_RUN``
    of them, and stops (dropping the unfinished batch) once the app is busy
    again. Returns how many were refreshed.
    """
    if not is_app_idle():
        return 0
    try:
        import row_bot.knowledge_graph as kg

        outcome = kg.refresh_semantic_vectors(
            max_entities=_VECTOR_REFRESH_PER_RUN,
            cancelled=lambda: _timer_stop.is_set() or not is_app_idle(),
        )
    except Exception as exc:
        logger.info("Memory search vector refresh deferred: %s", exc)
        return 0
    refreshed = int(outcome.get("refreshed") or 0)
    if refreshed:
        try:
            from row_bot.embedding_config import get_embedding_config
            from row_bot.embedding_providers import release_embedding_resources

            if get_embedding_config().get("auto_unload", False):
                release_embedding_resources("memory vector refresh complete")
        except Exception:
            logger.debug("Memory embedding resource release failed", exc_info=True)
    return refreshed


# ── Background timer ─────────────────────────────────────────────────────────

_timer_thread: threading.Thread | None = None
_timer_stop = threading.Event()


def start_periodic_extraction() -> None:
    """Start a daemon thread that runs extraction every 2 hours, while the app is idle."""
    global _timer_thread
    if _timer_thread is not None and _timer_thread.is_alive():
        return

    _timer_stop.clear()

    def _loop():
        while not _timer_stop.wait(timeout=_INTERVAL_S):
            logger.info("Periodic memory extraction starting…")
            try:
                with _active_lock:
                    exclude = set(_active_threads)
                count = run_extraction_if_idle(exclude_thread_ids=exclude)
                logger.info("Periodic extraction complete: %d memories", count)
            except Exception as exc:
                logger.warning("Periodic extraction failed: %s", exc)

    _timer_thread = threading.Thread(target=_loop, daemon=True, name="row-bot-mem-extract")
    _timer_thread.start()
    logger.info("Periodic memory extraction scheduled every %d hours", _INTERVAL_S // 3600)


def schedule_idle_extraction(delay_s: float = _IDLE_DELAY_S) -> None:
    """Schedule one best-effort idle extraction after startup."""
    global _idle_once_thread
    if _idle_once_thread is not None and _idle_once_thread.is_alive():
        return

    def _run() -> None:
        if _timer_stop.wait(timeout=delay_s):
            return
        try:
            with _active_lock:
                exclude = set(_active_threads)
            count = run_extraction_if_idle(exclude_thread_ids=exclude)
            if count:
                logger.info("Startup idle extraction complete: %d memories", count)
        except Exception as exc:
            logger.warning("Startup idle extraction failed: %s", exc)

    _idle_once_thread = threading.Thread(target=_run, daemon=True, name="row-bot-mem-idle-once")
    _idle_once_thread.start()
    logger.info("Startup memory extraction deferred until idle")


def stop_periodic_extraction() -> None:
    """Signal the periodic extraction thread to stop."""
    _timer_stop.set()
