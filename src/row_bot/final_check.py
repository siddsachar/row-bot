"""One look back at the request before a larger job's reply goes out (5.6).

A model that ends a long job writes its closing from memory of the work: a point the person mentioned in passing is
missed, a file changed last was never run again, and the reply says it is done. Every request already carries a line
asking for that check. This is started by code instead: when the model's closing would end a larger job, the turn
goes on once, on a note that sends it back to the person's own words. It is the way the turn already goes on after
an empty reply (``agent._post_model_hook``): inside the same turn, so approvals, Block, Stop, budgets and time limits
hold as they are, and the note is in one request only, never stored and never in the instructions every request
carries. Small jobs, questions and refusals end as before.

The person never sees two endings. The closing the check may replace is held back while it is written (``may_close``,
``agent._stream_graph``). When the check starts, its words move from the message's text into the message's mark
(``fold``): the chat shows them with the check's steps, and everything that reads replies (exports, search, chat
apps, memory) finds the final one only. The model still reads them in place (``unfold``). When no reply follows (Stop,
an error, the step limit, Row-Bot closed), they become the answer again (``threads.put_back_first_answer``).

Pure: it reads the turn's messages and imports nothing that starts anything.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import PurePath
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage

from row_bot.turn_context import (
    CUT_REPLY_KEY, FINAL_CHECK_KEY, MAX_FIRST_ANSWER_BYTES, is_hidden_message, is_person_message, turn_began,
)

# The marks of a reply the turn went on from (``agent._post_model_hook``): it ended nothing.
_WENT_ON = frozenset({FINAL_CHECK_KEY, CUT_REPLY_KEY, "row_bot_progress_line", "row_bot_empty_reply", "row_bot_open_items"})

# A larger job: this many rounds of tools, or fewer when the request itself has several points.
ROUNDS = 10
ROUNDS_FOR_SEVERAL_POINTS = 4
# Looking things up changes nothing, so only a long search for a request with several points counts.
ROUNDS_ONLY_LOOKING = 14
SEVERAL_POINTS_WORDS = 70
# Model calls that must be left for the check, its corrections and the reply.
ROUNDS_LEFT = 8
# Of a run with a time limit: what must be left at least, and as a share of the time the job took so far.
SECONDS_LEFT, SHARE_LEFT = 120.0, 0.3
MAX_REQUEST_CHARS = 4000

# What started the turn (``agent.current_turn_kind``): the person, a workflow, or Row-Bot carrying on with the
# person's work. Keep going has a check of its own, a watch and a wait only report, and another conversation's
# message isn't the person's.
_KINDS = frozenset({"", "workflow", "carry_on", "resource"})
_OTHER_SURFACES = frozenset({"agent_child", "goal", "proactive", "live_voice"})
_ROW_BOTS_PROMPT = "This is Row-Bot, not the person:"

_LOOKING = re.compile(
    r"(?:^|_)(?:read|get|list|search|find|query|status|info|snapshot|screenshot|check|wait|waits|fetch|view|show|"
    r"weather|calculate|analyze|transcript|todos|explore|diff|preview|lint|memory|memories|alpha)(?:_|$)")
# They look, or show what is there, though their names don't say so. The browser is mostly how something is looked up.
_ALSO_LOOKING = re.compile(r"^(?:browser_\w+|watch_video|transcribe|present|speak|suggest_apps|conversation_links|"
                           r"agent_profiles|feature_cards|hero_callout|pricing_cards|stats_band|testimonial_quote|"
                           r"timeline_steps)$")
_WRITING = re.compile(r"(?:^|_)(?:write|edit|copy|move|delete|patch|update|insert|replace|create|add)(?:_|$)")
_COMMANDS = frozenset({"run_command", "developer_run_command", "developer_run_detected_test", "start_process"})
_PATHS = ("file_path", "path", "destination_path")
_EXIT_CODE = re.compile(r"\[Exit code: (-?\d+) \|")
_POINT = re.compile(r"^\s*(?:\d{1,2}[.)]|[-*•]|\[ \])\s+\S", re.MULTILINE)
_SAYS_UNCHECKED = re.compile(
    r"\b(?:not|never|haven['’]t|hasn['’]t|didn['’]t|couldn['’]t|can['’]t|wasn['’]t|weren['’]t)\b[^.\n]{0,40}"
    r"\b(?:check|test|verif|tried|try|run|ran|open|confirm)|\bun(?:checked|tested|verified)\b", re.IGNORECASE)

CHECK_NOTE = (
    "Row-Bot note, not from the person: your reply is held back, so the person hasn't seen it. Before you answer, go "
    "back to what they asked (below).\n"
    "- Take each thing they asked for, also what they mentioned in passing. Run or open something that shows it, the "
    "way they would use it. What you ran since your last change counts; your memory of the work doesn't.\n"
    "- Settle anything that surprised you on the way. Put right what is missing or wrong, and nothing they didn't "
    "ask for.\n"
    "{facts}"
    "- Write nothing to them until then. Then write your whole reply, without mentioning this note. If this put "
    "something right, or you couldn't check something, say so in one short sentence; otherwise say nothing about "
    "checking.\n\n"
    "What they asked:\n{request}")
_ASKS_LESS = ("- Prefer checks that don't need the person's OK, such as reading and opening. Name what you left "
              "unchecked instead of asking for a row of approvals.\n")
_REFUSED = "- What was refused or stopped stays that way: don't try it again another way.\n"
NOT_CHECKED = "\n\n*Row-Bot: nothing was run or opened after the last change, so this isn't checked.*"


def _text_of(message: Any) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content.strip()
    return "".join(str(block.get("text") or "") for block in content or []
                   if isinstance(block, Mapping) and block.get("type") == "text").strip()


def _mark(message: Any) -> Any:
    return (getattr(message, "additional_kwargs", None) or {}).get(FINAL_CHECK_KEY)


def _is_closing(message: Any) -> bool:
    """A reply that ended a turn: words, no tool call, and no mark that the turn went on from it."""
    return (isinstance(message, AIMessage) and not message.tool_calls and bool(_text_of(message))
            and (_mark(message) is True or _WENT_ON.isdisjoint(message.additional_kwargs or {})))


def fold(message: AIMessage) -> AIMessage:
    """The closing as it is kept while the check runs and after it: its words in its mark, none in its text."""
    content = message.content
    rest = "" if isinstance(content, str) else [block for block in content if not (
        isinstance(block, str) or (isinstance(block, Mapping) and block.get("type") == "text"))]
    return message.model_copy(update={"content": rest, "additional_kwargs": {
        **(message.additional_kwargs or {}), FINAL_CHECK_KEY: _text_of(message)}})


def _with_its_words(message: Any) -> Any:
    words = _mark(message)
    if not isinstance(words, str):
        return message
    rest = message.content
    return message.model_copy(update={
        "content": words if isinstance(rest, str) else [*rest, {"type": "text", "text": words}]})


def unfold(messages: Sequence[Any]) -> list[Any]:
    """The conversation as the model wrote it: every folded closing with its words in place."""
    return [_with_its_words(message) for message in messages]


def first_answer_alone(messages: Sequence[Any]) -> int | None:
    """Where the last folded closing is, when no reply to the person came after it; None otherwise."""
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(_mark(messages[index]), str):
            return index
        if _is_closing(messages[index]):
            return None
    return None


def went_on_from(message: Any) -> bool:
    """Whether a check began from this closing."""
    return bool(_mark(message))


def put_back(message: AIMessage) -> AIMessage:
    """The folded closing as the answer again. Its mark stays, so the job isn't checked a second time."""
    whole = _with_its_words(message)
    return whole.model_copy(update={"additional_kwargs": {**whole.additional_kwargs, FINAL_CHECK_KEY: True}})


def _own_words(message: Any) -> str:
    """What the person typed in *message*, "" for anything Row-Bot or another conversation put there."""
    from row_bot.approval_review import _message_text, is_persons_own

    text = _message_text(message).strip() if is_persons_own(message) and not is_hidden_message(message) else ""
    return "" if text.startswith(_ROW_BOTS_PROMPT) else text


def _job(messages: Sequence[Any], turn_kind: str) -> tuple[list[str], list[Any]]:
    """(what the person asked, everything since) of the job the last message belongs to; ([], []) when no message of
    theirs began it. What they sent while it was worked on is part of it, and so is a turn Row-Bot carried on."""
    asked: list[str] = []
    start = 0
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if is_person_message(message) and not is_hidden_message(message):
            words = _own_words(message)
            if not words and turn_kind == "workflow" and not asked:
                words = _text_of(message)  # A workflow's own instructions: what the person set it to do.
            if words:
                asked.insert(0, words)
                start = index
        elif asked and _is_closing(message):
            break
    return (asked, list(messages[start:])) if asked else ([], [])


def _calls(messages: Sequence[Any]) -> list[tuple[str, dict[str, Any], str]]:
    """Every tool call that has a result, in order: (its name, its arguments, the result's text)."""
    results = {str(message.tool_call_id): _text_of(message) for message in messages if isinstance(message, ToolMessage)}
    found = []
    for message in messages:
        for call in getattr(message, "tool_calls", None) or [] if isinstance(message, AIMessage) else []:
            if str(call.get("id")) not in results:
                continue
            name, args = str(call.get("name") or ""), call.get("args")
            args = dict(args) if isinstance(args, Mapping) else {}
            if name == "tool_invoke" and args.get("name"):
                inner = args.get("arguments") or args.get("args")
                name, args = str(args["name"]), dict(inner) if isinstance(inner, Mapping) else {}
            found.append((name, args, results[str(call.get("id"))]))
    return found


def _writes(name: str) -> bool:
    return name not in _COMMANDS and bool(_WRITING.search(name)) and "memory" not in name and "todos" not in name


def _changes(name: str, args: Mapping[str, Any]) -> bool:
    """Whether a call may have made or changed something, rather than looked."""
    if name in _COMMANDS:
        from row_bot.developer.runtime import classify_command_action

        return classify_command_action(str(args.get("command") or "")) != "run_safe_command"
    if _ALSO_LOOKING.match(name):
        return False
    return _writes(name) or not _LOOKING.search(name)


def _rounds(messages: Sequence[Any]) -> int:
    return sum(isinstance(message, AIMessage) and bool(message.tool_calls) for message in messages)


def _several_points(asked: Sequence[str]) -> bool:
    text = "\n".join(asked)
    return len(text.split()) >= SEVERAL_POINTS_WORDS or len(_POINT.findall(text)) >= 3


def may_close(messages: Sequence[Any], *, turn_kind: str = "", surface: str = "", approval_mode: str = "approve",
              rounds_left: int | None = None, seconds_left: float | None = None) -> bool:
    """Whether a closing written now would be checked first. Everything but the closing itself is judged here, so
    the same answer holds before the model writes it (its words are held back) and after."""
    if (turn_kind not in _KINDS or surface in _OTHER_SURFACES or approval_mode == "block"
            or (rounds_left is not None and rounds_left < ROUNDS_LEFT)):
        return False
    asked, job = _job(messages, turn_kind)
    if not asked or any(_mark(message) for message in job):
        return False  # Once in a job.
    if seconds_left is not None and seconds_left < _seconds_needed(job):
        return False
    rounds = _rounds(job)
    several = _several_points(asked)
    if rounds < (ROUNDS_FOR_SEVERAL_POINTS if several else ROUNDS):
        return False
    calls = _calls(job)
    if any(name == "wait_for" for name, _args, _result in calls):
        return False  # What it waits for brings the conversation back: the job isn't over.
    if any(_changes(name, args) for name, args, _result in calls):
        return True
    return several and rounds >= ROUNDS_ONLY_LOOKING


def _seconds_needed(job: Sequence[Any]) -> float:
    from datetime import datetime

    began = next((at for message in job if (at := turn_began(message)) is not None), None)
    taken = (datetime.now(began.tzinfo) - began).total_seconds() if began is not None else 0.0
    return max(SECONDS_LEFT, SHARE_LEFT * taken)


def is_finish(reply: str) -> bool:
    """The closing says the job is over: it asks the person nothing, and doesn't stop on a step still to come."""
    from row_bot.application.conversation_followups import hands_over, stopped_on_next_step

    return (bool(reply.strip()) and len(reply.encode()) <= MAX_FIRST_ANSWER_BYTES
            and not hands_over(reply) and not stopped_on_next_step(reply))


def ran_nothing_since_change(messages: Sequence[Any], turn_kind: str = "") -> bool:
    """After the check: nothing was run or opened for it, and the job's last step was a change nobody looked at."""
    _asked, job = _job(messages, turn_kind)
    calls = _calls(job)
    return (any(_mark(message) for message in job)
            and bool(calls) and _writes(calls[-1][0]) and not _SAYS_UNCHECKED.search(_text_of(job[-1])))


def _facts(job: Sequence[Any]) -> str:
    """What the turn's own steps show, for the note: files changed and not used since, a last command that failed."""
    calls = _calls(job)
    since: list[str] = []
    for name, args, _result in reversed(calls):
        if not _writes(name):
            break
        path = next((str(args[key]) for key in _PATHS if args.get(key)), "")
        if path and PurePath(path.replace("\\", "/")).name not in since:
            since.append(PurePath(path.replace("\\", "/")).name)
    lines = []
    if since:
        lines.append(f"- Changed last, and not run or opened since: {', '.join(reversed(since[:6]))}.\n")
    code = next((match.group(1) for name, _args, result in reversed(calls)
                 if name in _COMMANDS and (match := _EXIT_CODE.search(result))), "0")
    if code != "0":
        lines.append(f"- The last command you ran ended with exit code {code}.\n")
    return "".join(lines)


def note(messages: Sequence[Any], *, turn_kind: str = "", approval_mode: str = "approve", refused: bool = False) -> str:
    """The note the check goes on with: the person's own words, and only what Row-Bot saw itself."""
    asked, job = _job(messages, turn_kind)
    request = "\n\n".join(asked)
    if len(request) > MAX_REQUEST_CHARS:
        half = MAX_REQUEST_CHARS // 2
        request = f"{request[:half]}\n[…]\n{request[-half:]}"
    facts = _facts(job) + (_ASKS_LESS if approval_mode == "approve" else "") + (_REFUSED if refused else "")
    return CHECK_NOTE.format(facts=facts, request=request)
