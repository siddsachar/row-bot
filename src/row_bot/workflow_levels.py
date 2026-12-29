"""What a chat may do to a workflow, by the two approval levels.

A workflow runs by itself on its own level, later, with nobody there. So nothing a chat makes, changes or starts is
looser than the chat, unless the person says yes to exactly that:

- **Same level or stricter**: it just happens. Left out, a new workflow's level is the chat's own.
- **Looser than the chat**: on Ask and Auto the person is asked, on a card with the whole workflow; on Block it is
  refused. No standing rule or "Allow in this chat" covers it, and the answer holds for exactly what was shown.
- **Auto from a chat on Auto**: a new or changed one goes to the reviewer, by the person's words in this chat: its
  message counts as the person's request when it runs (``approval_review``). Its notes, and a message left for its
  next run, never do, so they go ahead.
- **Hands-off** asks nothing, as everywhere.
- **A switched-off one** is never started from a chat, whatever the level: switching it on is a change like any other,
  except where the person hasn't said so: after a question they didn't answer, or after a start they asked for was
  refused because it is off. Then only they switch it on, on a card that says its schedule runs again too.
- **What it sets off counts too**: starting one, or giving it a time, or switching it on, is also about each looser
  one that starts when it ends. So is changing the agent a looser one works as (``agent_card``).

``ask`` is for the tool. ``check`` is where a workflow is stored or started (``tasks``), so a caller that forgot to
ask is refused there. Outside a chat's tool call (the person's own press, the schedule, a webhook) neither does anything.
Pausing a workflow, or taking its schedule away, is always allowed, and so is a reminder, which runs nothing.
"""

from __future__ import annotations

import contextlib
import contextvars
import sys
from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime
from typing import Any, Literal

from row_bot.approval_policy import approval_label, approval_rank

Doing = Literal["make", "change", "start"]
Verdict = Literal["", "review", "person", "refuse"]

# What the scheduler and the runs themselves keep in a workflow's row.
_BOOKKEEPING = frozenset({"last_run", "sort_order", "persistent_thread_id", "disabled_reason", "re_enabled_at"})
# How it looks, never what a run does.
_LOOKS = frozenset({"icon", "notify_label"})
_FIELD_WORDS = {"name": "name", "description": "description", "prompts": "message", "schedule": "schedule",
                "at": "time", "timezone": "time zone", "safety_mode": "level", "model_override": "model",
                "agent_profile_id": "agent", "workspace_id": "code folder", "channels": "where results go",
                "delivery_channel": "where results go", "delivery_target": "where results go", "notes": "notes",
                "next_message": "a message for its next run"}
_LEVEL_WORDS = {
    "block": "It only reads: every change is refused.",
    "approve": "It asks you before each action.",
    "auto": "It runs by itself: a reviewer approves its actions, and asks you only when it isn't sure.",
    "full": "It runs by itself, and nothing it does asks you.",
}
# What one card can show whole (``approval_projection.REASON_CHARS``), with room to spare.
_CARD_CHARS = 15_000
# What a run reads as information, never as the person's request.
_INFORMATION = frozenset({"notes", "next_message"})
_PERSON_REASON = "It is looser than this chat, so only you can say yes."
_UNANSWERED_REASON = "You didn't answer a question just before this, so only you can switch it on."
_START_REFUSED_REASON = "It wasn't started because it is switched off, and only you can switch it on."

# What the person or the reviewer just said yes to, while it is done: each workflow's id and its level.
_approved: contextvars.ContextVar[Mapping[str, str]] = contextvars.ContextVar("workflow_level_approved", default={})


class LooserThanChat(ValueError):
    """A chat's tool call stored or started a workflow it had no yes for."""


def chat_level() -> str:
    """The level of the tool call running now; ``""`` outside one."""

    agent = sys.modules.get("row_bot.agent")  # A tool call runs in it; nothing else has a level.
    return agent.current_action_level() if agent is not None else ""


def default_level() -> str:
    """The level of a new workflow that names none: the chat's own, or outside a chat the one new ones start at."""

    here = chat_level()
    if here and here != "full":
        return here
    from row_bot.full_autonomy import new_level

    return new_level()


def _level(task: Mapping[str, Any]) -> str:
    from row_bot.tasks import get_task_approval_mode

    return get_task_approval_mode(dict(task))


def _verdict(task: Mapping[str, Any], doing: Doing, changes: Mapping[str, Any] | None = None) -> Verdict:
    here = chat_level()
    if not here or here == "full" or task.get("notify_only"):
        return ""
    level = _level(task)
    if approval_rank(level) > approval_rank(here):
        return "refuse" if here == "block" else "person"
    if (changes or {}).get("enabled") and (_question_unanswered() or _start_refused(task)):
        return "refuse" if here == "block" else "person"
    told = bool(changes) and _INFORMATION.issuperset(changes or ())
    return "review" if level == here == "auto" and doing != "start" and not told else ""


def _question_unanswered() -> bool:
    agent = sys.modules.get("row_bot.agent")
    if agent is None:
        return False
    from row_bot import questions

    return questions.unanswered(agent.current_turn_messages())


def _start_refused(task: Mapping[str, Any]) -> bool:
    """Whether this workflow, off as saved, was to be started since the person last wrote: that asked for a run, not for
    its schedule back. "Switch it on and run it", in that order, is no such start."""

    agent = sys.modules.get("row_bot.agent")
    if agent is None or not _saved_off(task):
        return False
    from row_bot.approval_review import is_persons_own

    calls: list[str] = []  # Newest first, those about this workflow.
    for message in reversed(agent.current_turn_messages()):
        if is_persons_own(message):
            break
        calls += [str(call.get("name")) for call in reversed(getattr(message, "tool_calls", None) or [])
                  if str((call.get("args") or {}).get("task_id") or "").strip() == str(task.get("id") or "")]
    # The change running now is the newest one; a start beside it but after it was not refused before it.
    return "task_run_now" in (calls[calls.index("task_update") + 1:] if "task_update" in calls else calls)


def _saved_off(task: Mapping[str, Any]) -> bool:
    from row_bot import tasks

    saved = tasks.get_task(str(task.get("id") or ""))
    return bool(saved) and _is_off(saved)


def _harmless(changes: Mapping[str, Any]) -> bool:
    """Whether these changes only pause it, take its times away, or change how it looks."""

    return all(key in _BOOKKEEPING or key in _LOOKS or (key in {"enabled", "schedule", "at"} and not value)
               for key, value in changes.items())


def _own_notes(task: Mapping[str, Any], changes: Mapping[str, Any]) -> bool:
    """A workflow's run keeping its own notes for its next one; not a turn a stricter conversation asked for there."""

    agent = sys.modules.get("row_bot.agent")
    return (set(changes) == {"notes"} and agent is not None and agent.current_turn_kind() == "workflow"
            and not agent.current_level_limit()
            and bool(task.get("persistent_thread_id"))
            and agent.get_current_thread_id() == task.get("persistent_thread_id"))


def _verdicts(task: Mapping[str, Any], doing: Doing,
              changes: Mapping[str, Any] | None) -> list[tuple[Mapping[str, Any], Verdict]]:
    """What the workflow needs, then what each one needs that this sets off: by starting it, or by giving it a time
    or switching it on, which starts it later."""

    found = [(task, _verdict(task, doing, changes))]
    if chat_level() in {"", "full"}:
        return found
    later = doing == "change" and any((changes or {}).get(key) for key in ("enabled", "schedule", "at", "trigger"))
    if doing == "start" or later:
        found += [(one, _verdict(one, "start")) for one in _starts(task)[1:]]
    return found


def _is_off(task: Mapping[str, Any]) -> bool:
    return not task.get("enabled", True)


def _starts(task: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """A workflow, and each one that starts when it finishes, one after the other."""

    from row_bot import tasks

    found, every = [task], tasks.list_tasks()
    for one in found:
        known = {item["id"] for item in found}
        found += [other for other in every if other["id"] not in known and other.get("enabled", True)
                  and isinstance(other.get("trigger"), dict) and other["trigger"].get("type") == "task_complete"
                  and other["trigger"].get("target_task") == one["id"]]
    return found


# ── Where it is stored or started ────────────────────────────────────────────


def check(task: Mapping[str, Any], doing: Doing, changes: Mapping[str, Any] | None = None) -> None:
    """Refuse what a chat's tool call has no yes for. *task* is the workflow as it will be."""

    if changes is not None and (_harmless(changes) or _own_notes(task, changes)):
        return
    if doing == "start" and chat_level() and _is_off(task):
        raise LooserThanChat("a chat doesn't start a workflow that is switched off.")
    for one, verdict in _verdicts(task, doing, changes):
        given = _approved.get().get(str(one.get("id") or ""))
        if verdict and (given is None or approval_rank(_level(one)) > approval_rank(given)):
            raise LooserThanChat("this needs the person's yes in the chat first.")


@contextlib.contextmanager
def approved(levels: Mapping[str, str]) -> Iterator[None]:
    """While what was just approved is done: each workflow's id, and the level it was approved at."""

    token = _approved.set({**_approved.get(), **levels})
    try:
        yield
    finally:
        _approved.reset(token)


# ── Asking ───────────────────────────────────────────────────────────────────


def ask(tool: str, task: Mapping[str, Any], doing: Doing, *, changes: Mapping[str, Any] | None = None,
        when: str = "") -> tuple[str | None, dict[str, str]]:
    """Get the yes this needs: (the refusal, or None to go ahead; what ``approved`` takes while it is done).

    *task* is the workflow as it will be, with ``notes`` or ``next_message`` when those are what changes. *when*:
    its time in words, when it counts from the yes.
    """

    from row_bot.tools import approval_gate

    if changes is not None and (_harmless(changes) or _own_notes(task, changes)):
        return None, {}
    if doing == "start" and _is_off(task):
        return (f"Nothing was started: “{_line(task.get('name'), 80)}” is switched off, and a chat only starts "
                "workflows that are switched on. Say so in a line and stop there: they can ask you to switch it on, or "
                "run it themselves in Workflows. Don't switch it on, do its work in another way, or put up a question "
                "card about it (ask_person), unless they ask you to."), {}
    found = _verdicts(task, doing, changes)
    those, verdicts = [one for one, _needs in found], {needs for _one, needs in found}
    needing = [one for one, needs in found if needs]
    if not needing:
        return None, {}
    yes = {str(one.get("id") or ""): _level(one) for one in needing}
    loosest = max(needing, key=lambda one: approval_rank(_level(one)))  # The workflow itself, when it is as loose.
    level = approval_label(_level(loosest))
    if "refuse" in verdicts:
        approval_gate.resolve_approval_line({"tool": tool, "label": _label(doing), "args": {}},
                                            approval_mode="block")  # Noted as Block's decision.
        if approval_rank(_level(loosest)) <= approval_rank("block"):
            return ("BLOCKED: this chat is on Block, and the person hasn't asked for this workflow to be switched on, so "
                    "it stays switched off. Say so in a line: they can switch it on themselves in Workflows."), {}
        return _refused_on_block(doing if loosest is task else "start", level), {}
    name = _line(task.get("name"), 80) or "a workflow"
    after = "" if loosest is task else f"When it ends, “{_line(loosest.get('name'), 80)}” runs by itself on {level}."
    everything = "\n".join(_words(task, changes=None, when=when, also=those[1:]))
    # A change of its level, or switching it on, is about all of it; any other names only what changes.
    whole = not changes or "safety_mode" in changes or bool(changes.get("enabled"))
    description = "\n".join(_words(task, changes=changes, when=when, also=those[1:], whole=whole))
    if len(description) > _CARD_CHARS:
        return (f"Not done: this is too long for the person to read whole on a card ({len(description):,} characters, "
                f"at most {_CARD_CHARS:,}). Tell them: they can do it themselves in Workflows, or ask for a shorter "
                "one."), {}
    messages = [str(text) for text in task.get("prompts") or []] if whole or "prompts" in (changes or ()) else []
    payload = {
        "tool": tool,
        "label": _label(doing),
        "question": _switch_on_question(task, name, level) if set(changes or ()) == {"enabled"} and not after else {
                     "make": f"Make “{name}”, which runs by itself on {level}?",
                     "change": f"Change “{name}”? {after}" if after else
                     f"Change “{name}”, which runs by itself on {level}?",
                     "start": f"Start “{name}” now? {after or f'It runs by itself on {level}.'}"}[doing],
        "description": description,
        "args": {**({"messages": messages} if messages else {}), **{key: task[key] for key in ("notes", "next_message") if task.get(key)}},
        "risk_class": "medium",
    }
    if "person" in verdicts:
        binding = approval_gate.call_binding(tool, [doing, str(task.get("id") or ""), sorted(yes.items()), everything,
                                                    description])
        looser = any(approval_rank(_level(one)) > approval_rank(chat_level()) for one in needing)
        said_yes, line = approval_gate.person_approval(payload, binding=binding,
                                                       reason=_PERSON_REASON if looser else _UNANSWERED_REASON
                                                       if _question_unanswered() else _START_REFUSED_REASON)
        if said_yes:
            return None, yes
        return approval_gate.with_approval(line, _said_no(doing)), {}
    refusal, _approval = approval_gate.approval_check(
        payload,
        risks=("sets up work that runs later without the person there; its message then counts as their request",),
        cancelled_message=_said_no(doing),
    )
    return (refusal, {}) if refusal is not None else (None, yes)


def levels_with(task: Mapping[str, Any]) -> dict[str, str]:
    """A workflow's level and those of each one that starts when it ends, by id: what a yes to all of it covers."""

    return {str(one["id"]): _level(one) for one in _starts(task)}


def looser_words(task: Mapping[str, Any]) -> list[str]:
    """A line for the workflow, and for each one that starts when it ends, that runs looser than this chat."""

    here = chat_level()
    return [f"“{_line(one.get('name'), 80)}” runs by itself on {approval_label(_level(one))} here, which is looser "
            "than this chat." for one in (_starts(task) if here else []) if approval_rank(_level(one)) > approval_rank(here)]


def agent_card(slug: str, given: Mapping[str, Any]) -> tuple[str, str] | None:
    """(the question, what it says) when saving this agent changes what a looser workflow does, for the person's own
    yes; None when none works as it."""

    here = chat_level()
    if not here or here == "full":
        return None
    from row_bot import tasks
    from row_bot.agent_profiles import get_agent_profile

    saved = get_agent_profile(slug, enabled_only=False)
    if not saved:
        return None
    refs = {str(saved.get("id")), str(saved.get("slug"))}
    looser = [task for task in tasks.list_tasks() if str(task.get("agent_profile_id") or "") in refs
              and not task.get("notify_only") and approval_rank(_level(task)) > approval_rank(here)]
    if not looser:
        return None
    name = _line(saved.get("display_name") or slug, 80)
    works = [f"Works as it: “{_line(task.get('name'), 80)}”, on {approval_label(_level(task))}" for task in looser]
    from row_bot.approval_messages import approval_fields

    level = approval_label(max((_level(task) for task in looser), key=approval_rank))
    return (f"Change the agent “{name}”, which a workflow on {level} works as?",
            "\n".join([*works, approval_fields(dict(given), max_chars=_CARD_CHARS)]))


def _by_itself(task: Mapping[str, Any]) -> bool:
    return bool(task.get("schedule") or task.get("at") or task.get("trigger"))


def _switch_on_question(task: Mapping[str, Any], name: str, level: str) -> str:
    """Both things a yes does: it is on, and its times count again."""

    looser = approval_rank(_level(task)) > approval_rank(chat_level())
    return (f"Switch on “{name}”{f', which runs by itself on {level}' if looser else ''}? "
            + (f"It then runs again {schedule_words(task)}." if _by_itself(task)
               else "It has no schedule, so it runs only when it's started."))


def _label(doing: Doing) -> str:
    return {"make": "Make a workflow", "change": "Change a workflow", "start": "Start a workflow"}[doing]


def _said_no(doing: Doing) -> str:
    done = {"make": "no workflow was made", "change": "the workflow stays as it was", "start": "it wasn't started"}[doing]
    return (f"The person said no: {done}. That's their decision and nothing went wrong, so don't try for it again or "
            "in another way until they write that they want it. Say in a line that it wasn't done.")


def _refused_on_block(doing: Doing, level: str) -> str:
    from row_bot.refusals import BLOCKED_PREFIX

    what = {"make": f"can't make a workflow that runs on {level}",
            "change": f"can't change a workflow that runs on {level}, or make one looser",
            "start": f"can't start a workflow that runs on {level}"}[doing]
    agent = sys.modules.get("row_bot.agent")
    if agent is not None and agent.current_level_limit():  # The chat itself may be on another level.
        return (f"{BLOCKED_PREFIX}the chat that sent this message is on Block, so this turn {what}. Don't try for it "
                "in another way. Say in your reply that it wasn't done, and that the person can do it themselves in "
                "Workflows.")
    return (f"{BLOCKED_PREFIX}this chat is on Block, so it {what}. Don't try for it in another way. Tell the person: "
            "they can do it themselves in Workflows, or choose Ask as this chat's approval level and ask again.")


# ── The workflow in words ────────────────────────────────────────────────────


def _line(value: object, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _words(task: Mapping[str, Any], *, changes: Mapping[str, Any] | None, when: str,
           also: Sequence[Mapping[str, Any]], whole: bool = True) -> list[str]:
    """Everything a run of it does, its message last: that is the chat's own text and can hold any line. Not
    *whole*: its level and only what *changes*."""

    def shown(*keys: str) -> bool:
        return whole or any(key in (changes or ()) for key in keys)

    level = _level(task)
    lines = [f"Level: {approval_label(level)}. {_LEVEL_WORDS[level]}"]
    if changes:
        changed = dict.fromkeys(_FIELD_WORDS[key] for key in changes if key in _FIELD_WORDS)
        if changes.get("enabled"):
            changed["switched on, so it runs by itself again" if _by_itself(task) else "switched on"] = None
        if changed:
            lines.append(f"Changes: {', '.join(changed)}")
    if shown("schedule", "at", "timezone"):
        lines.append(f"Runs: {when or schedule_words(task)}"
                     + ("" if task.get("enabled", True) else " (switched off now)"))
    if shown("workspace_id") and (task.get("workspace_id") or not whole):
        folder = task.get("workspace_name") or task.get("workspace_id") or "none"
        lines.append(f"Code folder: {_line(folder, 120)}")
    if shown("channels", "delivery_channel", "delivery_target"):
        lines.append(f"Sends its result to: {_delivery(task)}")
    if shown("agent_profile_id") and ((agent := _agent_name(task)) or not whole):
        lines.append(f"Agent: {agent or 'the usual one'}")
    if shown("model_override") and (task.get("model_override") or not whole):
        lines.append(f"Model: {_line(task.get('model_override') or 'the usual one', 200)}")
    about = " ".join(str(task.get("description") or "").split())
    if shown("description") and (about or not whole):
        lines.append(f"About: {about or 'nothing'}")
    for other in also:
        lines.append(f"When it ends, it starts “{_line(other.get('name'), 80)}”, on {approval_label(_level(other))}")
    if "notes" in task:
        lines.append(f"Notes for its next run: {task['notes'] or 'cleared'}")
    if task.get("next_message"):
        lines.append(f"Its next run also reads: {task['next_message']}")
    if not shown("prompts"):
        return lines
    messages = [str(text).strip() for text in task.get("prompts") or [] if str(text or "").strip()]
    lines += [f"Message{f' {number}' if len(messages) > 1 else ''}: {text}"
              for number, text in enumerate(messages, 1)] or ["Message: none"]
    return lines


def schedule_words(task: Mapping[str, Any]) -> str:
    """When a workflow runs, as a person says it."""

    from row_bot.tasks import _parse_schedule, get_task
    from row_bot.utils.times import interval_words

    trigger = task.get("trigger")
    kind = trigger.get("type") if isinstance(trigger, dict) else ""
    if kind == "webhook":
        started = "when its webhook is called"
    elif kind == "task_complete":
        before = get_task(str(trigger.get("target_task") or "")) or {}
        started = f"when “{_line(before.get('name'), 80) or 'another workflow'}” finishes"
    else:
        started = ""
    if task.get("schedule"):
        saved = str(task["schedule"])
        found = _parse_schedule(saved) or {}
        days = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday",
                "sat": "Saturday", "sun": "Sunday"}
        words = {
            "daily": lambda: f"every day at {found['hour']:02d}:{found['minute']:02d}",
            "weekly": lambda: (f"every {days.get(found['day'], found['day'])} at "
                               f"{found['hour']:02d}:{found['minute']:02d}"),
            "interval": lambda: interval_words(found["hours"] * 60),
            "interval_minutes": lambda: interval_words(found["minutes"]),
            "cron": lambda: f"on the schedule {found['expr']}",
        }.get(str(found.get("kind")), lambda: saved)()
        zone = str(task.get("timezone") or "")
        timed = f"{words} ({zone})" if zone and found.get("kind") in {"daily", "weekly", "cron"} else words
    elif task.get("at"):
        try:
            at = datetime.fromisoformat(str(task["at"]))
            timed = f"once, on {at.day} {at:%B %Y at %H:%M}"
        except ValueError:
            timed = f"once, at {task['at']}"
    else:
        timed = ""
    return " and ".join(part for part in (timed, started) if part) or "only when it's started"


def _delivery(task: Mapping[str, Any]) -> str:
    from row_bot.tasks import get_effective_task_channel_names

    names = [f"{name} ({_line(task['delivery_target'], 200)})"
             if name == task.get("delivery_channel") and task.get("delivery_target") else str(name)
             for name in get_effective_task_channel_names(dict(task))]
    return f"Row-Bot and {', '.join(names)}" if names else "Row-Bot only"


def _agent_name(task: Mapping[str, Any]) -> str:
    """The agent it works as, unless it is the one every workflow has."""

    from row_bot.tasks import DEFAULT_WORKFLOW_AGENT_PROFILE_ID

    ref = str(task.get("agent_profile_id") or "")
    if not ref or ref == DEFAULT_WORKFLOW_AGENT_PROFILE_ID:
        return ""
    from row_bot.agent_profiles import get_agent_profile

    return _line((get_agent_profile(ref) or {}).get("display_name") or ref, 120)
