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
apps, memory) finds the final one only. While the check runs the model reads its reply exactly as it wrote it, and the
note right after it, in every request (``during_the_check``, ``with_note``): without the note it would take its reply
for sent, and end on "I checked it" alone. Later turns are sent the final reply only, as the person got it. When no
reply follows (Stop, an error, the step limit, Row-Bot closed), the first one becomes the answer again
(``threads.put_back_first_answer``).

What has left this computer is never done a second time by the check, also when a helper of the job did it, and the
check gives no work to a run of its own, which would know nothing of either (``refusal``).

The person can turn it off (Settings › Preferences › Check larger jobs before answering, ``switch_on``).

Otherwise pure: it reads the turn's messages and imports nothing that starts anything.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import datetime
from pathlib import PurePath
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from row_bot.turn_context import (
    CUT_REPLY_KEY, FINAL_CHECK_KEY, FIRST_ANSWER_CONTENT_KEY, MAX_FIRST_ANSWER_BYTES, is_hidden_message,
    is_person_message, reply_content, turn_began,
)

logger = logging.getLogger(__name__)

#: The person's switch in ``user_config.json``, on unless turned off.
SAVED_SWITCH = "check_larger_jobs"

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
_CHAT_APPS = frozenset({"channel", "approval"})  # A chat app's turn, and the same one after its card was answered.
_ROW_BOTS_PROMPT = "This is Row-Bot, not the person:"

_LOOKING = re.compile(
    r"(?:^|_)(?:read|get|list|search|find|query|status|info|snapshot|screenshot|check|wait|waits|fetch|view|show|"
    r"weather|calculate|analyze|transcript|todos|explore|diff|preview|lint|memory|memories|alpha)(?:_|$)")
# They look, or show what is there, though their names don't say so. The browser is mostly how something is looked up.
_ALSO_LOOKING = re.compile(r"^(?:browser_\w+|watch_video|transcribe|present|speak|suggest_apps|conversation_links|"
                           r"agent_profiles|feature_cards|hero_callout|pricing_cards|stats_band|testimonial_quote|"
                           r"timeline_steps)$")
_WRITING = re.compile(r"(?:^|_)(?:write|edit|copy|move|delete|patch|update|insert|replace|create|add)(?:_|$)")
_FAILED = re.compile(r"^(?:Error\b|Failed\b|Cancelled: |BLOCKED:|Could(?: not|n['\u2019]t)\b)", re.IGNORECASE)
_MAY_HAVE_WORKED = re.compile(r"\btim(?:ed|e) ?out|\bmay (?:have|still)\b|\bnot sure\b|\bcouldn['\u2019]t tell\b",
                              re.IGNORECASE)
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
    "- What has left this computer or can't be undone (sent, posted, bought, booked, deleted, pushed) isn't repeated "
    "or followed up. Look at it where you can; if something is wrong with it, tell them.\n"
    "{facts}"
    "- Write nothing to them until then. Then write your whole reply, without mentioning this note. If this put "
    "something right, or you couldn't check something, say so in one short sentence; otherwise say nothing about "
    "checking.\n\n"
    "What they asked:\n{request}")
_ASKS_LESS = ("- Prefer checks that don't need the person's OK, such as reading and opening. Name what you left "
              "unchecked instead of asking for a row of approvals.\n")
_REFUSED = "- What was refused or stopped stays that way: don't try it again another way.\n"
NOT_AGAIN = ("Not done again: {name} already ran in this job and may reach somebody or change something outside this "
             "computer, so it doesn't run a second time while you check your reply. Look at what it did where you can. If "
             "something is wrong or missing there, tell the person in your reply.")
A_HELPER_DID = ("Not done again: {name} already ran in this job, in a helper's own chat, and may reach somebody or change "
                "something outside this computer, so it doesn't run a second time while you check your reply. If something is "
                "wrong or missing there, tell the person in your reply.")
NOT_KNOWN = ("Not done: {name} may reach somebody or change something outside this computer, and Row-Bot can't tell whether a "
             "helper, another chat or a workflow of this job did it already. Look at it where you can, and tell the person "
             "in your reply what may still be missing.")
NOT_HANDED_ON = ("Not done: {name} gives work to a helper, another chat or a later run, and none of these starts while you "
                 "check your reply. Do what is still missing yourself; if you can't, tell the person in your reply.")
# Tools that give work to a run of its own, which isn't in the check and would send again what this job sent.
_HANDS_ON = frozenset({"delegate_work", "agent_retry", "agent_message", "conversation_start", "conversation_send",
                       "task_run_now", "wait_for"})
_STARTS_HELPERS = frozenset({"delegate_work", "agent_retry"})
# What these started is no helper of this chat, so what it did isn't looked up.
_STARTS_OTHERS = frozenset({"conversation_start", "conversation_send", "task_run_now"})
_STARTED = re.compile(r'"ok":\s*true')
NOT_CHECKED = "\n\n*Row-Bot: nothing was run or opened after the last change, so this isn't checked.*"


def switch_on() -> bool:
    """The person's switch (read on every call): on unless they turned it off."""
    from row_bot.data_paths import get_row_bot_data_dir

    try:
        saved = json.loads((get_row_bot_data_dir(create=False) / "user_config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return not isinstance(saved, dict) or saved.get(SAVED_SWITCH) is not False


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
    content, words = message.content, _text_of(message)
    rest = "" if isinstance(content, str) else [block for block in content if not (
        isinstance(block, str) or (isinstance(block, Mapping) and block.get("type") == "text"))]
    kept = {} if content == words else {FIRST_ANSWER_CONTENT_KEY: content}
    return message.model_copy(update={"content": rest, "additional_kwargs": {
        **(message.additional_kwargs or {}), FINAL_CHECK_KEY: words, **kept}})


def first_answer_alone(messages: Sequence[Any]) -> int | None:
    """Where the folded closing of the running check is; None when a reply to the person came after it, or a message
    that began another turn (one they sent while this one worked begins none)."""
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if isinstance(_mark(message), str):
            return index
        if _is_closing(message) or (is_person_message(message)
                                    and (getattr(message, "additional_kwargs", None) or {}).get("mid_turn") is not True):
            return None
    return None


def during_the_check(messages: Sequence[Any]) -> list[Any]:
    """The conversation for a request: the running check's own closing as the model wrote it, block for block. Any
    earlier one stays folded, and an empty reply is in no request: the reply after it took its place."""
    index = first_answer_alone(messages)
    if index is None:
        return list(messages)
    closing = messages[index].model_copy(update={"content": reply_content(messages[index])})
    return [*messages[:index], closing, *messages[index + 1:]]


def with_note(request: Sequence[Any], conversation: Sequence[Any], *, turn_kind: str = "", approval_mode: str = "approve",
              refused: bool = False) -> list[Any]:
    """*request* with the check's note right after the closing it is about, in every request of the running check. It
    is written from what came before it, so it stays the same and a provider's cache of the request holds."""
    index = first_answer_alone(conversation)
    if index is None:
        return list(request)
    text = note(conversation[:index + 1], turn_kind=turn_kind, approval_mode=approval_mode, refused=refused)
    entry = HumanMessage(content=text, additional_kwargs={"ephemeral": True, "row_bot_note": "final_check"})
    places = {getattr(message, "id", None): place for place, message in enumerate(request)}
    at = places.get(conversation[index].id)
    if conversation[index].id is None or at is None:
        # A summary took the closing in: the note goes before the first step of the check that is still there.
        at = next((places[message.id] for message in conversation[index + 1:]
                   if message.id is not None and message.id in places), len(request)) - 1
    return [*request[:at + 1], entry, *request[at + 1:]]


def put_back(message: AIMessage) -> AIMessage:
    """The folded closing as the answer again. Its mark stays, so the job isn't checked a second time."""
    marks = {key: value for key, value in message.additional_kwargs.items() if key != FIRST_ANSWER_CONTENT_KEY}
    return message.model_copy(update={"content": reply_content(message),
                                      "additional_kwargs": {**marks, FINAL_CHECK_KEY: True}})


def sent_before(messages: Sequence[Any], name: str, turn_kind: str = "", *,
                reaches_out: Callable[[str], bool]) -> bool:
    """While the check runs: whether *name* already ran in this job and *reaches_out* (``tools.outward``). What the job
    forgot to send at all may still go out once, by the same approvals as ever."""
    if first_answer_alone(messages) is None:
        return False
    _asked, job = _job(messages, turn_kind)
    return any(done == name and _may_have_run(result) for done, _args, result in _calls(job)) and reaches_out(name)


def _may_have_run(result: str) -> bool:
    return "did not run" not in result.split("\n", 1)[0] and bool(
        not _FAILED.match(result) or _MAY_HAVE_WORKED.search(result))


def refusal(messages: Sequence[Any], name: str, args: Mapping[str, Any], turn_kind: str = "", *,
            reaches_out: Callable[[str], bool],
            helpers: Callable[[datetime | None, int], Collection[str] | None]) -> str:
    """Why the running check may not make this call, "" when it may: no work is given to another run, and what the job
    or one of its helpers did outside this computer isn't done again (``sent_before``). *helpers* is given when the
    job began and how many it started, and names the tools they ran; None when that isn't known."""
    if first_answer_alone(messages) is None:
        return ""
    # A workflow that runs once at a time soon is a later run of this work; a reminder or a recurring one isn't.
    once = name == "task_create" and (args.get("delay_minutes") or args.get("run_at")) and not args.get("notify_only")
    if name in _HANDS_ON or once:
        return NOT_HANDED_ON.format(name=name)
    if sent_before(messages, name, turn_kind, reaches_out=reaches_out):
        return NOT_AGAIN.format(name=name)
    if not reaches_out(name):
        return ""
    _asked, job = _job(messages, turn_kind)
    ran = [(done, result) for done, _args, result in _calls(job) if _may_have_run(result)]
    done_there = None if any(done in _STARTS_OTHERS for done, _result in ran) else helpers(
        _began(messages, job), sum(done in _STARTS_HELPERS and bool(_STARTED.search(result)) for done, result in ran))
    if done_there is None:
        return NOT_KNOWN.format(name=name)
    return A_HELPER_DID.format(name=name) if name in done_there else ""


def _began(messages: Sequence[Any], job: Sequence[Any]) -> datetime | None:
    """When the job began: the newest turn's time before its first reply; None when no turn there kept one."""
    first = next((message for message in job if isinstance(message, AIMessage)), None)
    before = messages[:next((index for index, message in enumerate(messages) if message is first), len(messages))]
    return next((at for message in reversed(before) if (at := turn_began(message)) is not None), None)


def helpers_ran(thread_id: str, began: datetime | None, started: int) -> set[str] | None:
    """The tools that this chat's helpers at work since *began* ran or may have run, and their helpers in turn, read
    from their own chats now. None when that isn't known: one still works or waits, its chat can't be read, or fewer
    are found than the *started* ones."""
    from row_bot import agent_runs, threads

    since = began.astimezone().replace(tzinfo=None).isoformat() if began is not None else ""
    found: set[str] = set()
    seen, waiting = {thread_id}, [(thread_id, "")]
    try:
        while waiting:
            chat, run_id = waiting.pop()
            runs = {run["id"]: run for run in agent_runs.list_agent_runs(parent_thread_id=chat, limit=100_000)} if chat else {}
            if run_id:
                runs |= {run["id"]: run for run in agent_runs.list_child_runs(parent_run_id=run_id)}
            runs = {key: run for key, run in runs.items() if str(run.get("updated_at") or "") >= since}
            if not run_id and len(runs) < started:
                return None
            for key, run in runs.items():
                own = str(run.get("thread_id") or "")
                if key in seen or own == thread_id:
                    continue
                seen.add(key)
                if run.get("status") not in agent_runs.TERMINAL_STATUSES:
                    return None
                messages = threads.get_latest_checkpoint_messages(own) if own else []
                if not messages and (run.get("started_at") or run["status"] not in {"stopped", "cancelled"}):
                    return None  # Only one that was stopped before it began has done nothing.
                answered = {str(message.tool_call_id) for message in messages if isinstance(message, ToolMessage)}
                # A call without a result: it was stopped while it ran, so it may have worked.
                found |= {done for done, _args, result in _calls(messages) if _may_have_run(result)}
                found |= {called(call)[0] for message in messages if isinstance(message, AIMessage)
                          for call in message.tool_calls if str(call.get("id")) not in answered}
                waiting.append((own, key))
    except Exception:
        logger.warning("What the helpers of this job did could not be read", exc_info=True)
        return None
    return None if found & _STARTS_OTHERS else found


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
            found.append((*called(call), results[str(call.get("id"))]))
    return found


def called(call: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """(the tool a call runs, its arguments), also of one called through ``tool_invoke``."""
    name, args = str(call.get("name") or ""), call.get("args")
    args = dict(args) if isinstance(args, Mapping) else {}
    if name == "tool_invoke" and args.get("name"):
        inner = args.get("arguments") or args.get("args")
        name, args = str(args["name"]).strip(), dict(inner) if isinstance(inner, Mapping) else {}
    return name, args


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


def may_close(messages: Sequence[Any], *, on: bool = True, turn_kind: str = "", surface: str = "",
              approval_mode: str = "approve", rounds_left: int | None = None, seconds_left: float | None = None,
              agents_working: Callable[[], bool] = lambda: False) -> bool:
    """Whether a closing written now would be checked first: judged before the model writes it, so that its words are
    held back from the start (``agent._pre_model_trim``)."""
    if (not on or turn_kind not in _KINDS or surface in _OTHER_SURFACES or approval_mode == "block"
            or (rounds_left is not None and rounds_left < ROUNDS_LEFT)):
        return False
    if approval_mode == "approve" and (turn_kind == "workflow" or surface in _CHAT_APPS):
        return False  # A card would hold up a result that is ready, with the person elsewhere.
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
    if not any(_changes(name, args) for name, args, _result in calls) and not (several and rounds >= ROUNDS_ONLY_LOOKING):
        return False
    return not agents_working()  # The turn goes on once they are done, and its closing then is the one to check.


def _seconds_needed(job: Sequence[Any]) -> float:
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
