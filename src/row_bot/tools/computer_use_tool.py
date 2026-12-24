"""Computer use as tools: ``computer`` (look at and work in an app) and ``computer_record`` (a video).

``computer`` is one small tool. Each action says in a line what it did, then
names the window and lists its controls with their positions; a model that
sees images also gets the window's picture right after the result
(``browser.model_view``), and checks it itself. Coordinates are in that
picture. Errors say what went wrong and how to fix it.
"""

from __future__ import annotations

import concurrent.futures
import platform
import re
from typing import Any, Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field

from row_bot import agent_budget
from row_bot.computer_use import recipes, timing
from row_bot.recordings import DEFAULT_MINUTES, MAX_MINUTES
from row_bot.computer_use.service import ACTIONS, SETUP_FIX, ComputerError, get_computer_use_service
from row_bot.tools import registry
from row_bot.tools.base import BaseTool

# The text of a result: about 1 KB with a picture; a model without one gets more of the controls list.
TEXT_BUDGET_WITH_PICTURE = 1000
TEXT_BUDGET_WITHOUT_PICTURE = 3000


# The actions a batch may hold (S3): input aimed at the window in the picture, and wait.
STEP_ACTIONS = ("click", "double_click", "right_click", "type", "key", "scroll", "drag", "wait")
MOST_STEPS = 8
_STEP_FIELDS = frozenset({"action", "id", "x", "y", "to_x", "to_y", "text", "keys", "scroll", "seconds"})


class ComputerStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["click", "double_click", "right_click", "type", "key", "scroll", "drag", "wait"]
    id: int | None = None
    x: int | None = None
    y: int | None = None
    to_x: int | None = None
    to_y: int | None = None
    text: str | None = None
    keys: str | None = None
    scroll: str | None = None
    seconds: float | None = None


class ComputerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str = Field(description=(
        "screenshot, click, double_click, right_click, type, key, scroll, drag, wait, open_app, open_url (a web "
        "address in the person's own browser), settings_page (this computer's Settings at a page named in text, e.g. "
        "bluetooth), menu (a command from the app's menu bar, items in path), list_apps, "
        "show (when the person asks where or how to do something themselves: marks the place on their screen, "
        "clicks nothing), find (controls named with text, anywhere in the window, with their ids), zoom (a closer "
        "look at x,y to to_x,to_y), steps, or a whole chore: save_as or open_file (the file's full path in path), "
        "close (the window; a prompt about unsaved changes comes back to you), upload_files (id: the page's "
        "upload button; path: the files, one a line)"))
    app: str | None = Field(default=None, description=(
        "For screenshot or open_app: the app's name, or words from its window's title. Later actions use that "
        "window."))
    id: int | None = Field(default=None, description=(
        "For click, double_click, right_click or type: a control's [id] from the latest Controls list or find, "
        "instead of x,y. type with an id sets that field's text."))
    x: int | None = Field(default=None, description="X in the latest screenshot (click, drag start, scroll)")
    y: int | None = Field(default=None, description="Y in the latest screenshot")
    to_x: int | None = Field(default=None, description="Drag end X")
    to_y: int | None = Field(default=None, description="Drag end Y")
    text: str | None = Field(default=None, description=(
        "For type: the text, typed where the last click put the caret. For find: words in a control's name. "
        "For show: the step in a few words that "
        'name the control, e.g. "Open the View menu"; one show per step, in order (Buddy numbers them)'))
    keys: str | None = Field(default=None, description="For key: one key or chord, e.g. enter, tab, ctrl+s")
    scroll: str | None = Field(default=None, description='For scroll: "down", "up 3", "left" or "right"; give x and y on the list or page to scroll')
    seconds: float | None = Field(default=None, description="For wait: 1-10 seconds (default 2)")
    path: str | None = Field(default=None, description=(
        'For save_as or open_file: the file\'s full path. For menu: its items, e.g. "File > Export > PDF"'))
    url: str | None = Field(default=None, description="For open_url: the web address, http:// or https://")
    shape: Literal["circle", "box", "arrow", "label", "clear"] | None = Field(default=None, description=(
        "For show: circle or box the control at x,y (box: to x2,y2 as to_x,to_y), an arrow from x,y to to_x,to_y, "
        "a label, or clear"))
    steps: list[ComputerStep] | None = Field(default=None, max_length=MOST_STEPS, description=(
        "For steps: up to 8 actions you can predict from this picture (tick two boxes, tab then space, page down "
        "twice), each with its own x, y, text or keys. They run in order and stop at the first that fails, needs "
        "the person's OK or opens a window; you get what each did and one picture at the end."))


class ComputerRecordInput(BaseModel):
    action: str = Field(description="start, stop, or beat: mark this moment while it records")
    minutes: int = Field(default=0, description=(
        f"For start: stop by itself after this many minutes (default {DEFAULT_MINUTES}, at most {MAX_MINUTES})"))
    beat: Literal["live", "work", "cut"] = Field(
        default="live", description="For beat: live (watch as it is), work (a wait to speed up) or cut (leave out)")
    note: str = Field(default="", description="For beat: what happens next, in a few words (its title)")
    line: str = Field(default="", description="For beat: the words said over this part (voiced in the video)")


def _context() -> tuple[str, str]:
    """This conversation and turn; a ``ComputerError`` from a channel chat.

    A chat, a workflow, a goal or a helper agent may use the computer (5.3.1 B4): each app still asks
    the first time by the approval level, the Stop bar still shows and Esc still ends it, and one
    conversation uses the computer at a time. A channel chat (Telegram, Slack...) can't: the person
    is usually away from this computer's screen.
    """

    try:
        from row_bot.agent import get_active_runtime_context

        context = get_active_runtime_context()
    except Exception:
        context = {}
    if context.get("channel_streaming") or str(context.get("runtime_surface") or "") == "channel":
        raise ComputerError("Computer use works in Row-Bot on this computer, not from a channel chat.",
                            code="surface")
    thread_id = str(context.get("thread_id") or "")
    if not thread_id:
        raise ComputerError("Computer use works only in a chat.", code="surface")
    return thread_id, str(context.get("generation_id") or "")


def _setup() -> None:
    """A ``ComputerError`` with the fix when computer use isn't ready to run."""

    from row_bot.computer_use.readiness import ReadinessCode, readiness

    state = readiness(enabled=True)
    if state.code in {ReadinessCode.READY, ReadinessCode.DEGRADED}:
        return
    message = {
        ReadinessCode.NOT_INSTALLED: "Computer use isn't set up yet.",
        ReadinessCode.UNSUPPORTED: "Computer use works on Windows and macOS only.",
        ReadinessCode.PERMISSION_MISSING: "Row-Bot doesn't have permission to see or control this computer.",
        ReadinessCode.HASH_MISMATCH: "Cua Driver doesn't match the reviewed version.",
        ReadinessCode.VERSION_MISMATCH: "Computer use needs the newer Cua Driver Row-Bot uses now.",
    }.get(state.code, "Computer use isn't ready.")
    fix = {
        ReadinessCode.NOT_INSTALLED: f"{SETUP_FIX} › Install.",
        ReadinessCode.UNSUPPORTED: "Use Row-Bot's browser for websites.",
        ReadinessCode.PERMISSION_MISSING: f"{SETUP_FIX} › Allow on this Mac.",
        ReadinessCode.HASH_MISMATCH: f"{SETUP_FIX} › Install, to reinstall it.",
        ReadinessCode.VERSION_MISMATCH: f"{SETUP_FIX} › Install.",
    }.get(state.code, f"{SETUP_FIX} › Check setup.")
    raise ComputerError(message, fix=fix, code=f"setup_{state.code.value}")


# A Save or Save As dialog (Windows' own, macOS's sheet): browsing its folder list cost minutes (R24, K3).
SAVE_DIALOG_LINE = ("A Save dialog: click the File name box{at}, type the full path, then press Enter; don't browse "
                    "the folder list.")
# The Open dialog of a page's upload button: the person's browser shows it (the YouTube uploads, 20 Dec).
OPEN_DIALOG_LINE = ("An Open dialog: click the File name box{at}, type the full path, then press Enter; don't browse "
                    "the folder list.")
_OPEN_TITLE = re.compile(r"^\s*(?:open|file upload|choose files?(?: to upload)?)\s*$", re.IGNORECASE)
_SAVE_TITLE = re.compile(r"^\s*save(?:\s+as)?\s*$", re.IGNORECASE)
_FILE_NAME_BOX = re.compile(r"^\s*(?:file\s*name|save\s+as)\s*:?\s*$", re.IGNORECASE)


def _file_dialog(shot: Any) -> str:
    """The Open or Save dialog's line when *shot* is one, else empty. Open: its title and a file-name field. Save: a
    window titled "Save As", or a file-name field beside a Save button (macOS's sheet). A menu or a toolbar that says
    "Save as" isn't one (K3), nor is a message of the dialog's own ("Path does not exist."), which has its title and
    no field."""

    titled = bool(_SAVE_TITLE.match(shot.window.title or "")) and (shot.has_field() or not shot.elements)
    box = shot.field_at(_FILE_NAME_BOX)
    sheet = box is not None and any(label.strip().casefold() == "save" for label in shot.labels())
    if not (titled or sheet):
        opens = box is not None and _OPEN_TITLE.match(shot.window.title or "")
        return OPEN_DIALOG_LINE.format(at=f" at {box[0]},{box[1]}") if opens else ""
    return SAVE_DIALOG_LINE.format(at=f" at {box[0]},{box[1]}" if box else "")


def _result(done: str, shot: Any, thread_id: str) -> str:
    """What the model reads after an action (the picture goes with it when the model sees images); just what
    was done when the action closed the app's last window."""

    from row_bot.browser import model_view

    if shot is None:
        model_view.forget(thread_id)
        return done
    from row_bot.agent_budget import note_result_picture

    note_result_picture(shot.image)  # A screenshot or wait that polls: a change on screen is progress.
    sees = model_view.model_sees_images()
    window = shot.window
    head = (f'{done}\n{window.shown} · "{window.title[:90]}" · screenshot {shot.size[0]}×{shot.size[1]}'
            + ("" if sees else " (no picture: this model reads the controls below)"))
    if shot.note:
        head += "\n" + shot.note
    if dialog := _file_dialog(shot):
        head += "\n" + dialog
    if shot.says:
        head += f'\nIt says: "{shot.says}"'
    if registry.is_enabled("browser") and _first_browser_window(thread_id, window.app):
        head += "\n" + BROWSER_NOTE
    budget = (TEXT_BUDGET_WITH_PICTURE if sees else TEXT_BUDGET_WITHOUT_PICTURE) - len(head) - 12
    controls = shot.controls(max(0, budget))
    if sees:
        model_view.keep(thread_id, shot.image, caption=(
            f"{window.shown} after that action ({shot.size[0]}×{shot.size[1]}; x,y are in this picture)."))
    else:
        model_view.forget(thread_id)
    return head + (f"\nControls: {controls}" if controls else "\nControls: none listed; aim by the picture.")


# Said once a chat, the first time the computer tool works in a web browser (S8): a plain web task is faster with
# Row-Bot's own browser tools, which read the page; the person's own browser stays theirs to ask for. Only when
# those tools are on: a chat without them is never pointed at them.
BROWSER_NOTE = ("Note: this is a web browser. For a website, Row-Bot's browser tools (browser_*) read the page "
                "directly and are faster; keep to this browser only when the person asked for their own.")
_TOLD_BROWSER: set[str] = set()


def _first_browser_window(thread_id: str, app: str) -> bool:
    """True the first time in chat *thread_id* that a computer result shows a web browser's window."""
    from row_bot.computer_use import policy

    if not policy.is_browser(app) or thread_id in _TOLD_BROWSER:
        return False
    if len(_TOLD_BROWSER) > 1000:
        _TOLD_BROWSER.clear()
    _TOLD_BROWSER.add(thread_id)
    return True


# Actions aimed at the latest picture: after the person used the computer, they wait for a fresh one.
_AIMED = frozenset({"click", "double_click", "right_click", "type", "key", "scroll", "drag", "steps", "zoom",
                    *recipes.RECIPES})


def _paused_words(seconds: float) -> str:
    return f"Paused {max(1, round(seconds))} s while the person used the computer. " if seconds > 0 else ""


def computer(
    action: str,
    app: str | None = None,
    x: int | None = None,
    y: int | None = None,
    to_x: int | None = None,
    to_y: int | None = None,
    text: str | None = None,
    keys: str | None = None,
    scroll: str | None = None,
    seconds: float | None = None,
    shape: str | None = None,
    steps: list[Any] | None = None,
    id: int | None = None,  # noqa: A002 - the model's word for a control's id
    path: str | None = None,
    url: str | None = None,
) -> str:
    """Look at and work in an app on this computer."""

    action = str(action or "").strip().casefold()
    service = get_computer_use_service()
    # One log line per call with the time in each phase (CU-WP0).
    with service.timed(action) as step:
        thread_id = generation_id = ""
        try:
            if action not in ACTIONS and action != "steps" and action not in recipes.RECIPES:
                raise ComputerError(f'"{action}" isn\'t an action.', code="input",
                                    fix=f"Use one of: {', '.join(ACTIONS)}, steps, {', '.join(recipes.RECIPES)}.")
            plans = _plans(steps) if action == "steps" else []
            thread_id, generation_id = _context()
            if service.gave_up(thread_id, generation_id):
                # Told to stop and tell the person, the model called again: the turn ends at its next step.
                step.outcome = "gave_up"
                agent_budget.end_turn_without_progress()
                return GAVE_UP_AGAIN
            _setup()
            service.begin(thread_id, generation_id)
            # The person's own mouse and keyboard pause Row-Bot; once they stop, it goes on by itself.
            # A mark in the window it already works in sends no input: it waits for nobody, and finds its place itself.
            marks = action == "show" and (not app or service.working_in(str(app)))
            with timing.phase("person"):
                paused, fresh, still, changed = ((0.0, None, False, "") if marks
                                                 else service.settle(refresh=action in _AIMED))
            lead = _paused_words(paused)
            if still:
                step.outcome = "person_busy"
                service.refused(thread_id, generation_id, action, None)
                return (f"{lead}They are still using it, so nothing was done for this call. Call computer again to go "
                        "on once they stop.")
            if fresh is not None or changed:
                step.outcome = "refreshed"
                service.refused(thread_id, generation_id, action, None)
                said = lead or "The person used the computer since your last picture. "
                if fresh is None:  # The app's last window closed meanwhile.
                    return f"{said}Nothing was done for this call. {changed}"
                if changed:  # A menu they closed, a window they opened.
                    return _result(f"{said}Nothing was done for this call. {changed} Take your next step from this "
                                   "picture, not from your last one.", fresh, thread_id)
                return _result(said + "Nothing was done for this call; this is the window now: take your next step "
                               "from it, not from your last picture.", fresh, thread_id)
            if action == "list_apps":
                result = lead + service.list_apps()
            elif action == "open_app":
                opened = service.open_app(str(app or ""))
                if (capture := _screen_capture(thread_id)) is not None:
                    capture.act("open")  # A new window: a video's camera eases out before it.
                said = f"Opened {app}." if app else "Opened."
                if app and (installed := service.opened_as(str(app))):  # The name opened nothing; this app did.
                    said = f'Opened {installed} (nothing opens by the name "{app}"). Use app="{installed}" from now on.'
                if app and service.started(str(app)):
                    said += (" It wasn't open: when you're done, close it unless the person used it, or tell them "
                             "it's still open.")
                result = _result(lead + said, opened, thread_id)
            elif action == "open_url":
                opened = service.open_url(str(url or ""))
                if (capture := _screen_capture(thread_id)) is not None:
                    capture.act("open")
                result = _result(lead + f"Opened {url} in {opened.window.shown}.", opened, thread_id)
            elif action == "settings_page":
                opened = service.open_settings(str(text or ""))
                if (capture := _screen_capture(thread_id)) is not None:
                    capture.act("open")
                result = _result(lead + f"Opened {opened.window.shown} at {text}.", opened, thread_id)
            elif action == "screenshot":
                shot = service.screenshot(str(app or ""))
                said = lead + "Took a screenshot." + (service.also_elsewhere(str(app)) if app else "")
                result = _result(said, shot, thread_id)
            elif action == "find":
                result = lead + service.find_controls(str(text or ""))
            elif action == "zoom":
                said, picture = service.zoom(x, y, to_x, to_y)
                from row_bot.browser import model_view

                if model_view.model_sees_images():
                    model_view.keep(thread_id, picture, caption=said)
                    result = lead + said
                else:
                    result = lead + "This model gets no pictures, so there's nothing to look at closer."
            elif action == "show":
                if app and not marks:
                    service.use(str(app))
                said, now = service.show(str(shape or "circle"), x=x, y=y, to_x=to_x, to_y=to_y, text=str(text or ""))
                result = lead + (_result(said, now, thread_id) if now is not None else said)
            else:
                if app:
                    service.aim_in(str(app))
                if action == "steps":
                    done, shot = _run_steps(service, plans, thread_id)
                elif action in recipes.RECIPES:
                    done, shot = recipes.run(service, lambda step, **rest: _act(service, thread_id, action=step, **rest),
                                             action, str(path or ""), id)
                elif action == "menu":
                    done, shot = _act(service, thread_id, action=action, menu=path)
                else:
                    done, shot = _act(service, thread_id, action=action, id=id, x=x, y=y, to_x=to_x, to_y=to_y,
                                      text=text, keys=keys, scroll=scroll, seconds=seconds)
                result = _result(lead + done, shot, thread_id)
            service.note_problem(thread_id, None)
            service.refused(thread_id, generation_id, action, None)
            return result + _still_blocked(service, thread_id, generation_id, action)
        except ComputerError as error:
            step.outcome = error.code
            if thread_id and error.code.startswith(("setup", "permission")):
                service.note_problem(thread_id, error, generation_id)
            text = error.text() + _same_again(service, thread_id, generation_id, action, error)
            if not service.gave_up(thread_id, generation_id):
                text += _still_blocked(service, thread_id, generation_id, action)
            # Nothing was done, and the window as it is now comes with it (a click on no control, T3).
            return _result(text, error.shot, thread_id) if error.shot is not None else text
        except concurrent.futures.CancelledError:
            raise


# The same refusal again and again in one turn (23 Dec: 150 double clicks, each "a window came over that point"):
# the third says what to do instead, the fifth stops computer use for the turn.
SAME_REFUSAL_ADVICE = ("That's the same answer {count} times in a row, so the same call again won't help. Take a "
                       "screenshot and go by what it shows now, or try another way: keys, the app's menu or another "
                       "control. If something is in the way that you can't move, stop and tell the person what it is.")
SAME_REFUSAL_STOPPED = ("That's the same answer {count} times in a row, so Row-Bot has stopped using the computer for "
                        "this request and sent nothing more. Don't call computer again now: tell the person what "
                        "blocked you (the answer above) and what they can do, for example close or move what's in "
                        "the way, then ask you again.")
GAVE_UP_AGAIN = ("Row-Bot has stopped using the computer for this request after the same answer came again and again, "
                 "so nothing was done for this call. Don't call computer again now: tell the person what blocked you "
                 "and what they can do.")


BLOCKED_STOPPED = ("{named} is still in front after {count} tries, and Row-Bot can't use it, so Row-Bot has stopped "
                   "using the computer for this request and will send nothing more. Don't call computer again now: "
                   "tell the person {named} is in front and ask them to answer or close it, then to ask you again.")


def _still_blocked(service: Any, thread_id: str, generation_id: str, action: str) -> str:
    """What an input action adds when the window Row-Bot can't use has stayed in front through it and the ones before
    it, that many times this turn: that computer use has stopped for the turn; nothing before that."""

    if not thread_id:
        return ""
    count, named = service.still_blocked(thread_id, generation_id, action)
    return "\n" + BLOCKED_STOPPED.format(named=named, count=count) if count >= service.BLOCKED_STOP else ""


def _same_again(service: Any, thread_id: str, generation_id: str, action: str, error: ComputerError) -> str:
    """What a refusal adds when it came again and again in a row: what to do instead, then that computer use has
    stopped for the turn; nothing the first two times."""

    if not thread_id:
        return ""
    count = service.refused(thread_id, generation_id, action, error)
    if count >= service.SAME_REFUSAL_STOP:
        return "\n" + SAME_REFUSAL_STOPPED.format(count=count)
    if count >= service.SAME_REFUSAL_ADVICE:
        return "\n" + SAME_REFUSAL_ADVICE.format(count=count)
    return ""


def _act(service: Any, thread_id: str, *, action: str, id: int | None = None,  # noqa: A002
         x: int | None = None, y: int | None = None, to_x: int | None = None, to_y: int | None = None,
         text: str | None = None, keys: str | None = None, scroll: str | None = None, seconds: float | None = None,
         ids_from: Any = None, menu: str | None = None) -> tuple[str, Any]:
    """One action with real input: what it did, and the window after it. *ids_from*: in steps, where the ids came
    from (the picture and find before the first step)."""

    capture = _screen_capture(thread_id)
    try:
        return service.act(action, element=id, ids_from=ids_from, x=x, y=y, to_x=to_x, to_y=to_y,
                           text=str(text or ""), keys=str(keys or ""), scroll=str(scroll or ""), seconds=seconds,
                           menu=str(menu or ""), before_input=_logger(capture, action) if capture is not None else None)
    finally:
        if capture is not None:
            capture.act_done()


def _plans(steps: list[Any] | None) -> list[dict[str, Any]]:
    """A batch's steps as each action's arguments, refused whole before any input when one can't run."""

    if not steps or len(steps) > MOST_STEPS:
        raise ComputerError(f"Put up to {MOST_STEPS} actions in steps.", code="input",
                            fix='For example steps=[{"action": "click", "x": 40, "y": 60}, '
                                '{"action": "key", "keys": "tab"}].')
    plans = []
    for number, step in enumerate(steps, 1):
        arguments = (step.model_dump(exclude_none=True) if isinstance(step, BaseModel)
                     else dict(step) if isinstance(step, dict) else None)
        if arguments is None:
            raise ComputerError(f"Step {number} isn't an action.", code="input",
                                fix='Give each step as {"action": ..., and its x, y, text or keys}.')
        unknown = sorted(set(arguments) - _STEP_FIELDS)
        if unknown:
            raise ComputerError(f"Step {number} has unknown fields: {', '.join(unknown)}.", code="input",
                                fix="A step takes action, id, x, y, to_x, to_y, text, keys, scroll and seconds; "
                                    "the app goes on the call.")
        arguments["action"] = str(arguments.get("action") or "").strip().casefold()
        if arguments["action"] not in STEP_ACTIONS:
            raise ComputerError(f'"{arguments["action"]}" can\'t be a step.', code="input",
                                fix=f"Steps are {', '.join(STEP_ACTIONS)}; call it on its own.")
        plans.append(arguments)
    return plans


def _run_steps(service: Any, plans: list[dict[str, Any]], thread_id: str) -> tuple[str, Any]:
    """A batch's steps in order (S3), each checked as a call of its own: what each did, and the window at the end.

    It stops at the first step that fails or would ask the person (before its input), when the person used the
    computer between steps, and when a step opens or closes a window (the steps after it were meant for the
    window before). Esc or Stop ends the call as it does any action."""

    said: list[str] = []
    shot = service.latest()
    ids_from = service.ids_now()  # The picture and find every step's id came from.
    for number, arguments in enumerate(plans, 1):
        if number > 1:
            with timing.phase("person"):
                paused, fresh, still, changed = service.settle(refresh=True)
            # Also when Row-Bot's picture after the last step already shows what they did: the steps were planned
            # on the picture before it.
            if still or fresh is not None or paused > 0 or changed:
                said.append(f"Step {number} wasn't done: the person used the computer, so the steps from it on "
                            "weren't done. This is the window now: take your next step from it.")
                return "\n".join(said), fresh if fresh is not None else service.latest()
        before = shot
        try:
            with service.asking(number == 1):
                done, shot = _act(service, thread_id, **arguments, ids_from=ids_from)
        except ComputerError as error:
            if number == 1:
                raise
            said.append(f"Step {number} wasn't done: {error.message} Nothing after it was done."
                        if error.code == "needs_ok" else f"Step {number}: {error.text()} Nothing after it was done.")
            return "\n".join(said), service.latest()
        said.append(f"Step {number}: {done}")
        moved_on = shot is None or before is None or shot.window.window_id != before.window.window_id
        if moved_on and number < len(plans):
            said.append("The steps after it weren't done: they were meant for the window before.")
            break
    return "\n".join(said), shot


# What a screen recording logs of each action (C9): clicks and typing on their control, scrolls on the whole screen.
_LOGGED = {"click": "click", "double_click": "click", "right_click": "click", "type": "type", "scroll": "scroll"}
# A control larger than this share of the screen across or down is logged as the point clicked, not its box.
_LARGEST_CONTROL = 0.5


def _screen_capture(thread_id: str) -> Any:
    """This chat's screen recording while it runs (it logs what is done, C9), else None."""
    from row_bot import recordings

    record = recordings.active_for(thread_id, "screen")
    return record.capture if record is not None and hasattr(record.capture, "act") else None


def on_display(shot: Any, point: tuple[float, float]) -> tuple[float, float, float, float] | None:
    """Where on the main display (the screen a recording records) a point of a window's picture is: the control
    under it (x, y, width, height, 0–1 across the display), or the point itself when the control is most of the
    screen or there is none; None when it isn't on the main display, or the system doesn't say where that is."""
    from row_bot.computer_use import display

    size = display.main_display_size()
    if size is None:
        return None
    width, height = size
    screen_x, screen_y = shot.to_screen(*point)
    if not (0 <= screen_x < width and 0 <= screen_y < height):
        return None
    control = shot.control_box(*point)
    if control is not None and control[2] / width <= _LARGEST_CONTROL and control[3] / height <= _LARGEST_CONTROL:
        return control[0] / width, control[1] / height, control[2] / width, control[3] / height
    return screen_x / width, screen_y / height, 0.0, 0.0


def _logger(capture: Any, action: str) -> Any:
    """What logs an action into the screen recording as its input is sent."""
    kind = _LOGGED.get(action)

    def log(shot: Any, point: tuple[float, float] | None) -> None:
        if kind is None:
            return
        box = on_display(shot, point) if point is not None else None
        if kind == "click" and box is None:
            return  # Off the main display: not in the recording.
        capture.act(kind, box)

    return log


def _screen_recording_approval(minutes: int) -> dict[str, Any]:
    return {
        "tool": "computer_record",
        "label": "Record the screen",
        "question": "Record your screen?",
        "description": (
            f"Row-Bot will record everything on your main screen, including other apps and notifications, "
            f"for up to {minutes} minutes while it works on this reply, and save the video to this chat's files. "
            f"You can stop it at any time."
        ),
        "args": {"action": "start", "minutes": minutes},
    }


def computer_record(action: str, minutes: int = 0, beat: str = "live", note: str = "", line: str = "") -> str:
    """Start or stop recording the whole screen through Cua (F2), or mark a beat while it records; plain words,
    never JSON."""

    from row_bot import recordings
    from row_bot.computer_use.recording import ScreenRecording, setup_problem

    action = str(action or "").strip().casefold()
    if action not in {"start", "stop", "beat"}:
        return 'Use action "start", "stop" or "beat".'
    try:
        conversation, _generation = _context()
    except ComputerError:
        return "Recording the screen works in Row-Bot on this computer, not from a channel chat."
    if action == "beat":
        capture = _screen_capture(conversation)
        if capture is None:
            return "The screen isn't being recorded in this chat: start a recording first."
        if beat not in recordings.BEATS:
            return "A beat is live, work or cut."
        return recordings.beat_words(beat, capture.beat(beat, note, line), line)
    if action == "stop":
        record = recordings.active_for(conversation, "screen")
        if record is None:
            latest = recordings.latest_for(conversation, "screen")
            return recordings.summary(latest) if latest else "The screen isn't being recorded in this chat."
        recordings.stop(record.recording_id, by="agent")
        recordings.wait(record, 30)
        return recordings.summary(record)
    running = recordings.active_for(conversation, "screen")
    if running is not None:
        return recordings.summary(running)
    problem = setup_problem()
    if problem:
        return problem
    chosen = recordings.minutes(minutes)
    from row_bot import ffmpeg_runtime
    from row_bot.tools.approval_gate import approval_check

    # On Windows Cua's video needs ffmpeg (F3): the one on PATH, the one Row-Bot downloaded, or (asked
    # for on this same card, so there is one question) a download first.
    ffmpeg = ffmpeg_runtime.find() if platform.system().casefold() == "windows" else None
    download = platform.system().casefold() == "windows" and ffmpeg is None
    approval = _screen_recording_approval(chosen)
    risks: tuple[str, ...] = ("records the whole screen, including other apps, to a video",)
    if download:
        wheel = ffmpeg_runtime.current_wheel()
        if wheel is None:
            return ffmpeg_runtime.unavailable_reason()
        consent = ffmpeg_runtime.consent_request("screen", "computer_record", wheel=wheel)
        approval = {
            **approval,
            # Its yes also starts recording, so the button stays "Approve", never "Download".
            "question": (f"To record your screen, Row-Bot needs a one-time {ffmpeg_runtime.size_words(wheel.size)} "
                         "video tool download. Download it and record your screen?"),
            "description": f"{consent['description']} Then {approval['description']}",
            "args": {**approval["args"], **consent["args"]},
        }
        risks += ffmpeg_runtime.consent_risks(wheel)
    refusal, _line = approval_check(
        approval,
        risks=risks,
        blocked_message="BLOCKED: Recording the screen needs approval, and this chat is on Block.",
        cancelled_message="The person didn't allow recording the screen; nothing was recorded.",
    )
    if refusal:
        return refusal
    if download:
        try:
            ffmpeg = ffmpeg_runtime.install(check=ffmpeg_runtime.turn_check())
        except ffmpeg_runtime.FfmpegNoRoom as exc:
            from row_bot import disk_space

            return (f"There isn't room for ffmpeg. {exc.shortfall.words()} The screen wasn't recorded. "
                    f"{disk_space.TELL_THE_PERSON}")
        except ffmpeg_runtime.FfmpegError as exc:
            return f"{exc} The screen wasn't recorded."
    ffmpeg_folder = ffmpeg.folder if ffmpeg is not None and ffmpeg.source == "row_bot" else ""

    def begin(record, folder):
        capture = ScreenRecording(
            folder,
            max_seconds=record.max_seconds,
            size_limit=recordings.SIZE_LIMIT,
            on_end=lambda reason, video: recordings.finished(record, reason, video),
            ffmpeg_folder=ffmpeg_folder,
        )
        capture.begin()
        return capture

    try:
        record = recordings.start(conversation, "screen", max_minutes=chosen, begin=begin)
    except recordings.RecordingError as exc:
        return str(exc)
    except Exception:
        return "The screen recording couldn't start. Try again in a moment."
    return (recordings.summary(record) + " Do the steps to record, then call computer_record with action stop; "
            "the video is saved to this chat's files.")


DESCRIPTION = (
    "Use an app on this computer with the real mouse and keyboard while the person watches (Esc stops you); only "
    "for desktop tasks. Don't use it to click or read the Row-Bot you're running in (its chats, panels, "
    "outputs or files); tell the person where to open it. Recording the screen, and driving a separate demo "
    "copy of Row-Bot, are fine. Start with list_apps, then "
    "screenshot or open_app with app=. Each action returns what it did, the window's controls with their x,y "
    "in the latest screenshot and, if you see images, its picture: check it before going on. "
    "Click a field before you type. Between steps, one short line at most. For websites use the "
    "browser tools unless the person wants their own browser."
)


class ComputerUseTool(BaseTool):
    @property
    def name(self) -> str:
        return "computer_use"

    @property
    def display_name(self) -> str:
        return "Computer use"

    @property
    def description(self) -> str:
        return DESCRIPTION

    @property
    def enabled_by_default(self) -> bool:
        return False

    @property
    def destructive_tool_names(self) -> set[str]:
        # Risk depends on the app and the control: the service asks first (D19).
        return set()

    @property
    def untrusted_tool_names(self) -> set[str]:
        return {"computer"}

    def as_langchain_tools(self) -> list:
        return [
            StructuredTool.from_function(func=computer, name="computer", description=DESCRIPTION,
                                         args_schema=ComputerInput),
            StructuredTool.from_function(
                func=computer_record, name="computer_record", args_schema=ComputerRecordInput,
                description=("Record the whole screen to a video in the chat: start (asks first), do the steps "
                             "(for a video, a beat before each, as in browser_record), then stop."),
            ),
        ]


registry.register(ComputerUseTool())
