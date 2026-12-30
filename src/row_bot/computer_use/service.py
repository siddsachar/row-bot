"""Computer use: Row-Bot works in an app on this computer with the real mouse and keyboard, in view.

One session at a time (there is one mouse): it belongs to the chat whose turn
is using the computer and ends with that turn. Across every Row-Bot on the
desktop too: a session holds the desktop's lock (``screen_lock``) from its
start to its end, and while another Row-Bot holds it nothing is sent or asked
(23 Dec: two Row-Bots drove one screen at once). While the turn does other work
(a tool that isn't ``computer`` still running after ``OTHER_WORK_SECONDS``, or
the person's hand on the mouse when Row-Bot hasn't used it for
``ASIDE_SECONDS``) it is set aside: the Stop bar goes, the
person's input isn't watched and nothing says Row-Bot is using the computer;
the next ``computer`` call takes it up again, with no new card. The session:

- brings the chosen window to the front and acts on it with real input
  (Cua Driver's foreground delivery), one action at a time;
- says where it is about to act before it does, on Buddy's stage (presence
  events: the spark, the ring, the words it will type), with Buddy's pill in
  place of the Stop bar, or the Tk Stop bar when the pill can't show
  (``stage_bar``); Esc or Stop end the turn at once, as the chat's own Stop
  does from any device. The stage is never in the model's pictures (they are
  of one window) but is on the screen, so screen recordings show it;
- teach mode (``show``): marks a place for the person and sends no input;
- pauses while the person uses their own mouse and keyboard ("Paused while
  you use the computer"); once they stop for a moment it goes on by itself,
  from a fresh picture of the window. Only Esc or Stop end it;
- expects the person's input while it waits for a step it asked them to do
  (a sign-in, a code, a permission), and goes on when they answer;
- takes a picture of the window after every action: the model checks it
  itself. There are no verdicts: an action says what it did.

Asking first (D19): the first use of each app in a chat, and paying, buying,
booking with a charge, sending, posting, deleting and system settings
(``policy``), through the shared approval levels. Row-Bot never types into a
password, code or card field. Pictures stay in memory and are never saved.
"""

from __future__ import annotations

import concurrent.futures
import contextvars
import logging
import math
import os
import platform
import re
import threading
import time
import urllib.parse
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterator

from langgraph.errors import GraphBubbleUp

from row_bot.buddy import presence
from row_bot.cancellation import current_cancellation_scope
from row_bot.computer_use import display, policy, timing
from row_bot.computer_use.client import MAX_FIELD_CHARS, CuaClient, CuaElement, CuaResponse
from row_bot.computer_use.control_bar import ControlBar
from row_bot.computer_use.screen import Scaling, Shot, Window, cut, menu_change, opened_menu, take
from row_bot.computer_use.stage_bar import StageBar

logger = logging.getLogger(__name__)

ACTIONS = ("screenshot", "click", "double_click", "right_click", "type", "key", "scroll", "drag", "wait",
           "open_app", "open_url", "settings_page", "menu", "list_apps", "show", "find", "zoom")
# Actions that may aim at a control by its id (S2).
BY_ID = frozenset({"click", "double_click", "right_click", "type"})
# Most controls a find answers with.
MOST_FOUND = 20
# Teach mode (``show``): marks on Buddy's stage for the person to follow; never input.
SHOW_SHAPES = ("circle", "box", "arrow", "label", "clear")
# A mark with no control under it rings this much of the picture around its point.
_SHOW_REACH = 24
SETUP_FIX = "Open Settings › System › Browser and computer use › Set up…"
# Another Row-Bot on this desktop (another data folder, a test copy) holds the screen: nothing is sent or asked.
SCREEN_BUSY = "Another Row-Bot is using the screen right now. Try again when it has finished."
# Shell windows that aren't apps a person works in.
_SHELL_TITLES = frozenset({
    "program manager", "windows input experience", "microsoft text input application", "task switching",
    "task view", "start", "search", "notification center", "action center", "new notification",
    "row-bot stage", "row-bot pill", "row-bot buddy",  # Buddy and its stage: never an app to use.
})
_SHELL_PROCESSES = frozenset({
    "textinputhost", "shellexperiencehost", "startmenuexperiencehost", "searchhost", "searchapp", "lockapp",
    "dwm", "systemsettingsbroker", "widgets", "gamebar",
})
# Processes that host other apps' windows (Store apps, Python apps): their windows go by their titles.
_PYTHON_HOSTS = frozenset({"python", "pythonw"})
_FRAME_HOSTS = frozenset({"applicationframehost"}) | _PYTHON_HOSTS
# Windows' own file picker, which a Store app's Open or Save shows in a process of its own (Media Player's "Open
# file(s)", T23): a dialog of the app it belongs to, not another app.
_PICKER_HOSTS = frozenset({"pickerhost"})
_DONE = {"click": "Clicked", "double_click": "Double-clicked", "right_click": "Right-clicked"}
# The calls that send input (or would have): counted while a window Row-Bot can't use stays in front.
_INPUT_ACTIONS = frozenset({"click", "double_click", "right_click", "type", "key", "scroll", "drag", "steps", "menu",
                            "save_as", "open_file", "close", "upload_files"})
# The stage says what comes next before the input ("Clicking "D14""), then what was done.
_AHEAD = {"click": "Clicking", "double_click": "Double-clicking", "right_click": "Right-clicking",
          "drag": "Dragging", "scroll": "Scrolling"}
# The stage's state for each of the session's.
_PRESENCE_STATES = {"working": "acting", "paused": "paused", "waiting_approval": "waiting", "waiting_person": "waiting"}
# How far (physical pixels) the pointer may be from where a click aimed: Cua rounds to whole pixels.
_POINTER_SLACK = 3
# Input Cua can deliver to a window behind the one in front (its background delivery): never a drag or a menu.
_BEHIND_ACTIONS = frozenset({"click", "double_click", "right_click", "type", "key", "scroll"})
# A click on one of these is Cua's UI Automation invoke, not the mouse; any other click, a double or right click
# and a drag are real mouse input, which lands in whatever window is at the point.
_INVOKED_ROLES = frozenset({"button", "splitbutton", "menubutton", "hyperlink", "link", "menuitem", "menubaritem"})
# How near (model pixels) a click with no control under it must be to one to be judged by it: Cua's hit test counts
# a box's edges and whole pixels, and an app's own hit region can reach past the box it reports (T3, 23 Dec: 500,50
# pressed Explorer's menu's Delete, two pixels past its box, with no card).
_HIT_SLOP = 8
# The longest text one type sends. More is refused, never cut.
MOST_TYPED_CHARS = 4000
# Controls that hold typed words, whose value Cua reads back after a type.
_HOLDS_WORDS = policy.HOLDS_WORDS
_FIELD_UNREAD = " Row-Bot couldn't read the field back, so check the picture to see that the words are there."
# Without a rename box open, letters only pick a file, and Enter then opens it (File Explorer, 25 Dec).
_TYPED_IN_A_LIST = (" But a list had the keyboard, not a text box, so nothing was written: letters there only pick an "
                    "item, and Enter would open it. Open the text box first, then type.")
_PERHAPS_IN_A_LIST = (" But a list seems to have the keyboard, not a text box, so probably nothing was written: check the "
                      "picture. If the words aren't there, don't press Enter, which could open an item: open the text "
                      "box first, then type.")
# Plain words, nothing to press: what a tooltip holds.
_WORD_ROLES = frozenset({"text", "statictext", "tooltip"})
# A popup smaller than this each way that lists nothing is a tooltip (Paint's "Black" is 84×62); a menu an app draws
# itself lists nothing either, but is larger.
_TOOLTIP_SIDE = 160


def _only_words(shot: Shot) -> bool:
    """Whether a popup's read has nothing to act on: no control the controls list names, only words, or nothing at
    all in a tiny window. A tooltip, which a WinUI app shows in a "Pop-upHost" window of its own (Paint's "Edit
    colours", 23 Dec): followed, the model's next actions went to it."""

    if shot.controls(4096):
        return False
    _x, _y, width, height = shot.window.bounds
    words = bool(shot.says) or any(element.label and policy.role_of(element.role) in _WORD_ROLES
                                   for element in shot.elements)
    return words or max(width, height) < _TOOLTIP_SIDE


def _busy(shot: Shot | None, window: Window) -> list[tuple[float, float, float, float]]:
    """Where the window shows words: its labelled controls' boxes (never the words), smallest first.

    Containers (a quarter of the window or more) say nothing about empty space and are left out.
    """

    if shot is None or shot.window.window_id != window.window_id:
        return []
    _left, _top, width, height = window.bounds
    quarter = width * height / 4
    boxes = sorted(
        {tuple(float(value) for value in element.bounds) for element in shot.elements
         if (element.label or element.value) and 0 < element.bounds[2] * element.bounds[3] < quarter},
        key=lambda box: box[2] * box[3])
    return boxes[:presence.MOST_BUSY]


# False while a batch runs a step after its first (S3): a card would run the whole call again when it is answered,
# and do the steps before it twice, so a step that would ask stops the batch before its input instead.
_MAY_ASK: contextvars.ContextVar[bool] = contextvars.ContextVar("computer_use_may_ask", default=True)


class ComputerError(RuntimeError):
    """What went wrong, in words the model and the person read, and how to fix it."""

    def __init__(self, message: str, *, fix: str = "", code: str = "failed", shot: Shot | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.fix = fix
        self.code = code
        # The window as it is now, for the model to aim again from (nothing was done).
        self.shot = shot

    def text(self) -> str:
        """The tool's result: "Blocked:" for what Row-Bot won't do, the person's own "no" as the card said it,
        "Error:" for what went wrong, then the fix."""

        lead = ("" if self.code == "denied" else "Blocked: " if self.code in {"secret", "not_allowed"}
                else "Cancelled: " if self.code == "stopped" else "Error: ")
        return lead + self.message + (f"\nFix: {self.fix}" if self.fix else "")


def _key(value: object) -> str:
    text = re.sub(r"\.(?:exe|app)$", "", str(value or "").strip().casefold())
    return "".join(character for character in text if character.isalnum())


def _words_of(value: object) -> set[str]:
    return {word for word in re.findall(r"[a-z0-9]+", str(value or "").casefold()) if word}


def _name_words(value: object) -> tuple[str, ...]:
    """An app's name as its whole words, in order, any letters ("Microsoft Word" → ("microsoft", "word"))."""

    return tuple(re.findall(r"[^\W_]+", str(value or "").casefold()))


def _in_order(words: tuple[str, ...], within: tuple[str, ...]) -> bool:
    """Every one of *words* is a whole word of *within*, in the same order."""

    rest = iter(within)
    return all(word in rest for word in words)


def _program_path(target: str) -> str:
    """The full path of the .exe a launch path or shortcut starts; "" for a packaged app's id or anything else."""

    target = " ".join(str(target or "").split())
    if target.casefold().startswith("shell:appsfolder\\"):
        return ""
    if target.startswith('"'):
        target = target[1:].split('"', 1)[0]
    else:
        whole = re.match(r"(.+?\.exe)(?:\s|$)", target, flags=re.IGNORECASE)
        target = whole.group(1) if whole else target
    return target if re.search(r"[\\/]", target) and target.casefold().endswith(".exe") and target.isprintable() else ""


def _same_program(one: str, other: str) -> bool:
    return bool(one and other) and os.path.normcase(os.path.normpath(one)) == os.path.normcase(os.path.normpath(other))


def _program_of(target: str) -> str:
    """The program a launch path or shortcut starts, by its file's name ("WINWORD.EXE"), or a packaged app's id
    (its AUMID, its bundle id); "" when there is none."""

    target = " ".join(str(target or "").split())
    if target.casefold().startswith("shell:appsfolder\\"):
        target = target.split("\\", 1)[1]
    elif target.startswith('"'):
        target = target[1:].split('"', 1)[0]
    else:
        whole = re.match(r"(.+?\.(?:exe|app))(?:\s|$)", target, flags=re.IGNORECASE)
        target = whole.group(1) if whole else target
    program = re.split(r"[\\/]", target.rstrip("\\/ "))[-1].strip()
    return program[:80] if program.isprintable() else ""


def _named(wanted: str, words: set[str], window: Window) -> int:
    """How well an app's name or a title's words name *window*: 4 its app, 3 part of the app's name, 2 words of
    its title, 1 part of its title, 0 not at all."""

    names = (window.shown, window.app)
    return (4 if wanted in {_key(name) for name in names}
            else 3 if any(words <= _words_of(name) or wanted in _key(name) for name in names)
            else 2 if words and words <= _words_of(window.title) else 1 if wanted in _key(window.title) else 0)


def _stop_turn(thread_id: str) -> None:
    """Stop a chat's turn as the chat's own Stop does (the bar's Stop and Esc)."""

    from row_bot.application.client_platform import client_platform_service

    client_platform_service.stop_conversation(thread_id)


# How Cua says a read ran out of time: 0.20's "timed out after 4s", 0.64's "timeout budget ran out" for the controls
# and "did not finish within 4s" for the picture.
_TIMED_OUT = ("timed out", "timeout budget", "did not finish within")


def _why_no_picture(response: CuaResponse) -> str:
    """Why Cua's read came without a picture, as a kind for the log: never Cua's words, which can name a window.
    Cua 0.64 says it in ``screenshot_error`` beside a tree it did read, whose text isn't looked at."""

    said = str(response.structured.get("screenshot_error") or (response.text if response.is_error else "")).casefold()
    if "minimized" in said or response.error_code == "minimized":
        return "minimized"
    if "occluded" in said:
        return "covered"  # Windows' capture failed, and another window lies over the app's on screen.
    if any(words in said for words in _TIMED_OUT):
        return "timed out"
    if "graphics.capture" in said or "fallback failed" in said:
        return "capture failed"
    return "error" if response.is_error else "no image"


@dataclass
class _Session:
    thread_id: str
    generation_id: str
    client: CuaClient | None = None
    bar: ControlBar | None = None
    window: Window | None = None
    shot: Shot | None = None
    # The latest find in the window (S2): its controls' ids are good until the next picture.
    found: "_Found | None" = None
    # Each window's latest read by Cua: a control's token names it, whichever read its id came from (S2).
    snapshots: dict[int, str] = field(default_factory=dict)
    # The app's windows at the last picture: one that shows up after an action is new (a menu, a dialog).
    seen: frozenset[int] = frozenset()
    # Windows the model knows are there (F9): each one in front at a picture, and each window of another app it was
    # told of. A new one in front, Cua listing it or not, is named once, never taken in by a picture unsaid.
    told: frozenset[int] = frozenset()
    # The window in front Row-Bot named to the model as one it can't use, and its name: counted while it stays in front.
    blocker: tuple[int, str] | None = None
    # The window the chosen one belongs to (a dialog's), or 0.
    owner: int = 0
    # The app's window, while the chosen one is a dialog of it that another process shows (its file picker).
    dialog_of: Window | None = None
    live: tuple[bytes, float] | None = None
    state: str = "working"  # working | waiting_approval | waiting_person | paused | aside
    doing: str = ""
    # The app an approval asks about: it has no picture yet, and the last app's isn't it.
    asking: str = ""
    mark: tuple[float, float] | None = None
    # Between steps the model is deciding: Buddy's stage says so until the next step is announced.
    thinking: bool = False
    # What the pill says while Row-Bot works in this window (teach mode says it is showing).
    words: str = ""
    armed_after: float = math.inf
    # The person's own input: when it last came, when the pause it caused began, the seconds paused since
    # Row-Bot last said so, and whether the window may have changed since Row-Bot's last picture.
    person_last: float = -math.inf
    paused_since: float | None = None
    paused_seconds: float = 0.0
    moved: bool = False
    answered: float = -math.inf
    last_control: policy.Control | None = None
    # Where the last click landed on the screen, and its control's box: typing goes there.
    last_point: tuple[float, float] | None = None
    last_box: tuple[float, float, float, float] | None = None
    # Whether the last typing went to a list, which takes no text: display.list_class's "list", "maybe" or "".
    typed_in_list: str = ""
    # A browser titled as a Row-Bot page whose address couldn't be read: it may be this Row-Bot, so its
    # approval cards are never decided from here (R15).
    maybe_own: bool = False
    # Apps Row-Bot started itself in this run (open_app on an app that wasn't open): it closes them when done.
    started: set[str] = field(default_factory=set)
    # open_app's name that opened nothing → the installed app it opened instead ("microsoftword" → "Word").
    opened_as: dict[str, str] = field(default_factory=dict)
    # The person pressed Stop or Esc: the pill says so when the run ends.
    stopped: bool = False
    # "Show again", after the run: a look at its window, not a run of its own.
    apart: bool = False
    # macOS: the log has that Cua didn't raise a window that was in front all the same (said once a run).
    front_told: bool = False
    # Apps whose windows couldn't be read because they don't respond: how often in a row, and when last.
    frozen: dict[int, tuple[int, float]] = field(default_factory=dict)
    # Apps that stopped responding right after Row-Bot read them, and the turn that did: left alone until the
    # person's next message (Paint with its colour picker open froze for good on a read, 22 Dec).
    left_frozen: dict[int, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _Mark:
    """One of teach mode's marks, as the model placed it in its picture."""

    shot: Shot
    shape: str
    point: tuple[float, float]
    end: tuple[float, float] | None
    words: str

    def on(self, now: Shot) -> tuple[dict[str, Any], tuple[float, float], Any] | None:
        """The mark on the window as it is *now*: its event, the place it is about (on screen) and the control there.
        None when that place isn't there any more."""

        point, end = self.point, self.end
        if end is None:
            aimed = point
        else:  # An arrow is about where it points, a box about its middle.
            aimed = end if self.shape == "arrow" else ((point[0] + end[0]) / 2, (point[1] + end[1]) / 2)
        shift = self.shot.shift_to(now, aimed)
        if shift is None:
            return None
        point, end, place = shift(*point), shift(*end) if end is not None else None, now.to_screen(*shift(*aimed))
        if self.shape == "arrow":
            event = presence.annotate("arrow", points=[now.to_screen(*point), now.to_screen(*end)], text=self.words)
            return event, place, now.control_at(*end)
        if end is not None:
            (left, top), (right, bottom) = now.to_screen(*point), now.to_screen(*end)
            rect = (min(left, right), min(top, bottom), abs(right - left), abs(bottom - top))
        else:
            rect = now.control_box(*point)
            if rect is None:
                (left, top), (right, bottom) = (now.to_screen(point[0] - _SHOW_REACH, point[1] - _SHOW_REACH),
                                                now.to_screen(point[0] + _SHOW_REACH, point[1] + _SHOW_REACH))
                rect = (left, top, right - left, bottom - top)
        return presence.annotate(self.shape, rect=rect, text=self.words), place, now.control_at(*point)


@dataclass
class _Taught:
    """The marks on the screen: the window they are on, where it was, and the places they are about."""

    thread_id: str
    window: Window
    marks: list[_Mark]
    places: list[tuple[float, float]]
    box: tuple[float, float, float, float] | None
    # Taken away, because the window changed: only "Show again" draws them now.
    lapsed: bool = False
    # When the run ended (or they were last drawn after it), and whether "Show again" is drawing them.
    ended: float | None = None
    again: bool = False
    # Other marks took their place, or a new run began.
    over: threading.Event = field(default_factory=threading.Event)


def _this_instance() -> tuple[int, frozenset[str]]:
    """This Row-Bot's own port, and the remote addresses the person set up for it (host[:port]); in a sandbox, the
    addresses of the Row-Bot that made it and of its other sandboxes too."""

    from urllib.parse import urlsplit

    from row_bot.app_port import get_app_port

    from row_bot.sandboxes import outside_ports

    hosts = {f"{host}:{port}" for port in outside_ports() for host in ("127.0.0.1", "localhost", "[::1]")}
    try:
        from row_bot.access.access_routes import AccessRouteConfigStore

        for origin in AccessRouteConfigStore().load_or_default().configured_origins:
            netloc = urlsplit(str(origin)).netloc.casefold()
            if netloc:
                hosts.add(netloc)
    except Exception as exc:
        logger.debug("Computer use couldn't read the remote addresses (%s)", type(exc).__name__)
    return get_app_port(), frozenset(hosts)


def _other_instance_pids() -> set[int]:
    """The processes of the other Row-Bots this one started (its sandboxes and demo copies), with their children:
    their windows are ordinary apps."""

    try:
        import psutil

        from row_bot import sandboxes

        pids: set[int] = set()
        for process in list(sandboxes._PROCESSES.values()):
            if process.poll() is not None:
                continue
            pids.add(process.pid)
            try:
                pids.update(child.pid for child in psutil.Process(process.pid).children(recursive=True))
            except psutil.Error:
                continue
        return pids
    except Exception as exc:
        logger.debug("Computer use couldn't list the other Row-Bots (%s)", type(exc).__name__)
        return set()


def _launcher_allows_foreground(pid: int) -> bool:
    """Ask Row-Bot's launcher to have its app window, while in front, let process *pid* set the foreground window.
    With no launcher (browser or server mode) nothing is sent."""

    from row_bot.access.launcher_control import request_allow_foreground

    return request_allow_foreground(pid).accepted


def _unchanged(before: Shot, after: Shot | None) -> bool:
    """The same window, its picture and controls just as before an input: the app may not have answered yet."""

    return (after is not None and after.window.window_id == before.window.window_id
            and after.image == before.image and after.elements == before.elements)


# A menu open in a window's own read (its "menu" container in the tree; a menu bar's or the title bar's "System" items
# are menu items too, so they don't count): a click on no item there is refused, not sent.
_OPEN_MENU_ROLES = frozenset({"menu"})
# Controls a panel holds and a menu doesn't: what a person types into, ticks or sets.
_PANEL_ROLES = frozenset({"edit", "textfield", "textbox", "textarea", "searchfield", "combobox", "securetextfield",
                          "checkbox", "radiobutton", "radio", "slider", "spinner", "spinbutton"})


def _reads_as_menu(elements: tuple[CuaElement, ...]) -> bool:
    """Whether a popup's read (a window without a title bar) is a menu's: it holds a "menu" container, or it holds
    no field, checkbox or the like and at least half its labelled controls are menu items. Anything else is a panel
    (Word's floating "Apply Styles": fields, buttons, a checkbox and one menu item), where a click on its own blank
    space (its title, its close button that Cua doesn't list) runs as in any window. A popup with nothing labelled
    counts as a menu: no blind click there."""

    roles = [policy.role_of(element.role) for element in elements if element.label]
    if any(policy.role_of(element.role) in _OPEN_MENU_ROLES for element in elements):
        return True
    items = sum(role == "menuitem" for role in roles)
    return 2 * items >= len(roles) or not any(role in _PANEL_ROLES for role in roles)


# A dropdown's open list that Cua can't read (Office's REListBox20W, 23 Dec): what the model is told, and how to choose.
_LIST_UNREAD = "A dropdown's list is open there, and Row-Bot can't read its items, so nothing was clicked."
_LIST_KEYS = ("Choose by keys: press Down or Up until the dropdown shows the item (its value is in the controls), or "
              "type the item's first letters, then press Enter.")
_LIST_OPENED_UNREAD = (" Its list opened, but Row-Bot can't read the items: choose by Down/Up or the first letters, "
                       "then Enter.")
# Ids of a dropdown list's items Row-Bot read itself (Windows' list box messages): never Cua's, which number a
# read's controls from 0 (at most 1500 of them).
_LIST_IDS = 90000
_LIST_ITEM_ROLES = frozenset({"listitem", "option"})
# How far (physical pixels) past a dropdown's box its list is looked for, and how near its edge the list must be.
_LIST_PROBE, _LIST_GAP = 6, 12


class ComputerUseService:
    """The one computer use session, the chats' app approvals, and what went wrong last."""

    # After an input Row-Bot looks at the window FIRST_LOOK_SECONDS later; a window that shows no change yet is
    # looked at once more when SETTLE_SECONDS have passed since the input (S4: a fixed 0.5 s before every look was
    # 4.6 min of the 21 Dec Studio run, and most inputs change the window at once).
    FIRST_LOOK_SECONDS = 0.15
    SETTLE_SECONDS = 0.5
    # A busy app takes typed keys from Windows' queue at its own pace (a web editor that works on every key, a file
    # dialog's name box): how long its field has to show them all, read again this often while it still changes.
    READ_BACK_SECONDS = 6.0
    READ_BACK_STEP = 0.5
    # How long a busy app gets to answer before its window is read, and how long one that didn't, twice, is let be.
    ANSWER_SECONDS = 5.0
    FROZEN_SECONDS = 60.0
    LAUNCH_WAIT_SECONDS = 10.0
    # How long macOS has to switch to a full-screen app's desktop.
    SPACE_WAIT_SECONDS = 3.0
    # How long a minimized window Row-Bot showed again has to come back.
    RESTORE_SECONDS = 1.0
    LIVE_PICTURE_SECONDS = 1.5
    # After the person answered Row-Bot (an OK, a question), their hand on the mouse doesn't count yet.
    PERSON_GRACE_SECONDS = 1.0
    # The person's input pauses Row-Bot; this long without it, Row-Bot goes on by itself.
    IDLE_SECONDS = 1.75
    # macOS: how long the Stop bar or the pill gets to come to the desktop in view, and how long before that the
    # bar's helper gets to start and look at all (about 2.5 s on one Mac, more on a busy one).
    STOP_WAIT_SECONDS = 4.0
    STOP_START_SECONDS = 12.0
    # How long Buddy's pill gets to be small again once the request it showed whole is answered.
    PILL_WAIT_SECONDS = 3.0
    # How often the window under teach mode's marks is looked at, and how long they are kept after the run (the
    # stage closes 30 s after it).
    MARKS_LOOK_SECONDS = 0.4
    MARKS_KEPT_SECONDS = 40.0
    # An action waits this long at most for the person to stop, then says nothing was done.
    LONGEST_PAUSE_SECONDS = 60.0
    # Windows kept the window behind the one the person is typing in: this long at most for a pause in their input.
    RAISE_WAIT_SECONDS = 3.0
    # This long without a computer call, the person's own input sets the computer aside instead of pausing a
    # Row-Bot that isn't using it (the owner, 22 Dec: "paused" and "using" in turn while it rendered a video).
    ASIDE_SECONDS = 30.0
    # Another tool still running this long after Row-Bot last used the computer sets the computer aside: a quick
    # read between two clicks leaves the Stop bar be.
    OTHER_WORK_SECONDS = 5.0
    # The same refusal this many times in a row in one turn: the answer says what to do instead, and then computer
    # use stops for the turn (qwen double-clicked into "foreground" 150 times until its time ran out, 23 Dec).
    SAME_REFUSAL_ADVICE = 3
    SAME_REFUSAL_STOP = 5
    # The same window Row-Bot can't use, named to the model as such, still in front through this many input actions
    # in one turn (each refused or sent in behind it): computer use stops for the turn and the model asks the person
    # (qwen tried 127 steps around Windows' untitled "Pick an app" for 10 minutes, varying its calls, 23 Dec). A look
    # neither counts nor starts the count again; the window going does.
    BLOCKED_STOP = 4

    def __init__(
        self,
        *,
        client_factory: Callable[[], CuaClient] | None = None,
        bar_factory: Callable[..., Any] | None = None,
        stop_turn: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        window_display: Callable[[int], display.WindowDisplay | None] = display.window_display,
        cursor_position: Callable[[], tuple[int, int] | None] = display.cursor_position,
        real_input: Any = display,
        wait: Callable[[float], bool] | None = None,
        spawn: Callable[[Callable[[], None]], None] | None = None,
        other_instances: Callable[[], set[int]] | None = None,
        presence_bus: presence.PresenceBus | None = None,
        allow_foreground: Callable[[int], bool] | None = None,
        screen_lock: Callable[[], Any] | None = None,
    ) -> None:
        from row_bot.computer_use.client import default_client

        self._client_factory = client_factory or default_client
        # Buddy's pill when the desktop app shows the stage; the Tk Stop bar otherwise (WP5).
        self._bar_factory = bar_factory or StageBar
        self._stop_turn = stop_turn or _stop_turn
        self._clock = clock
        self._window_display = window_display
        self._cursor_position = cursor_position
        # Windows: the window at a point, the foreground window, and Row-Bot's own real drag and typing.
        self._real_input = real_input
        self._lock = threading.RLock()
        self._acting = threading.Lock()
        self._driver = threading.RLock()
        self._cancel = threading.Event()
        # Waits (True: computer use stopped meanwhile), and runs the watch that ends a pause by itself.
        self._wait = wait or self._cancel.wait
        self._spawn = spawn or _spawn
        self._other_instances = other_instances or _other_instance_pids
        # Windows: Row-Bot's launcher has its app window, while in front, let Cua Driver's process bring an app
        # forward (False: it didn't, or there is no launcher).
        self._allow_foreground = allow_foreground or _launcher_allows_foreground
        self._presence = presence_bus
        # The desktop's lock (one run per desktop across every Row-Bot): taken as a session starts, held until it
        # ends; None from the factory while another Row-Bot holds it.
        self._take_screen = screen_lock or _take_screen
        self._screen: Any = None
        self._session: _Session | None = None
        # Teach mode's marks and their window, kept after the run for "Show again" only.
        self._taught: _Taught | None = None
        self._revision = 0
        self._names: dict[int, str] = {}
        # The name a process's own file gives its app (Windows), asked once.
        self._file_names: dict[int, str] = {}
        # Per chat: the apps it may use ({app key: "person" | "reviewer"}) and what went wrong last.
        self._allowed: dict[str, dict[str, str]] = {}
        self._problems: dict[str, tuple[ComputerError, str]] = {}
        # Per chat: its turn's latest refusal and how many times in a row it came; the turn computer use stopped in
        # because of it.
        self._refusals: dict[str, tuple[str, tuple[str, str, int, str], int]] = {}
        self._gave_up: dict[str, str] = {}
        self._blocked: dict[str, tuple[str, int]] = {}
        # The session's steps so far, timed (CU-WP0): its closing log line.
        self._totals = timing.Totals()
        # The computer calls running now, and when Row-Bot last used the computer (a call ended, a picture).
        self._calls = 0
        self._call_ended = -math.inf
        # Other tools running now in the session's turn.
        self._others = 0

    # ── The session ──────────────────────────────────────────────────────────

    def begin(self, thread_id: str, generation_id: str) -> None:
        """This chat's turn uses the computer (the session starts, or carries on)."""

        with self._lock:
            session = self._session
            set_aside_elsewhere = session is not None and session.thread_id != thread_id and session.state == "aside"
        if set_aside_elsewhere:
            self.stop()  # Another chat's turn isn't using the computer now: this one may.
        with self._lock:
            session = self._session
            if session is not None and session.thread_id != thread_id:
                raise ComputerError("Row-Bot is using the computer in another chat.",
                                    fix="Wait for it to finish there, or stop it with Esc.", code="busy")
            taken_up = session is not None and session.state == "aside"
            if session is None:
                # Before anything is sent or asked: another Row-Bot on this desktop may be using the screen.
                held = self._take_screen()
                if held is None:
                    logger.info("Computer use refused: another Row-Bot is using the screen")
                    raise ComputerError(SCREEN_BUSY, fix="Tell the person.", code="screen_busy")
                self._screen = held
            self._call_ended = max(self._call_ended, self._clock())
            if session is None:
                self._cancel.clear()
                self._session = _Session(thread_id, generation_id)
                self._forget_marks()
                self._bump()
            else:
                if session.generation_id != generation_id:
                    # The turn before ended on a card nobody answered: that question is over.
                    session.asking, session.mark = "", None
                session.generation_id = generation_id
                if taken_up:
                    session.state = "working"
                    self._revision += 1
        if taken_up:
            logger.info("Computer use taken up again after other work")
        if taken_up and session.window is not None:
            # Back to the app it was working in: the Stop bar and the pill say so again.
            self._bar(session)
            self._show(session)

    @contextmanager
    def other_work(self, thread_id: str) -> Iterator[None]:
        """Another tool runs in *thread_id*'s turn; still running ``OTHER_WORK_SECONDS`` after Row-Bot last used the
        computer, it sets the computer aside."""

        with self._lock:
            session = self._session
            watched = session is not None and session.thread_id == thread_id and session.state in {"working", "paused"}
            self._others += 1
        if watched:
            self._spawn(lambda: self._aside_if_still_elsewhere(session))
        try:
            yield
        finally:
            with self._lock:
                self._others -= 1

    def _aside_if_still_elsewhere(self, session: _Session) -> None:
        if self._wait(self.OTHER_WORK_SECONDS):
            return  # Computer use stopped meanwhile.
        with self._lock:
            due = (self._session is session and self._others > 0 and not self._calls
                   and self._clock() - self._call_ended >= self.OTHER_WORK_SECONDS)
        if due:
            self.set_aside(session.thread_id)

    def set_aside(self, thread_id: str) -> None:
        """The turn goes on with other work: the computer is given back until its next ``computer`` call.

        The Stop bar goes, the person's input isn't watched, and the pill and the chat no longer say Row-Bot is
        using the computer. The apps the chat may use, the window and its picture stay, so the next call takes
        it up again with no new card. A session waiting for the person's OK or step keeps it.
        """

        with self._lock:
            session = self._session
            if session is None or session.thread_id != thread_id or session.state not in {"working", "paused"}:
                return
            bar, session.bar = session.bar, None
            session.state, session.thinking, session.doing = "aside", False, ""
            session.paused_since, session.paused_seconds = None, 0.0
            session.armed_after = math.inf
            self._revision += 1
        logger.info("Computer use set aside while the turn does other work")
        if bar is not None:
            bar.close()
        self._publish(presence.state("done", conversation_id=thread_id))

    def _current(self) -> _Session:
        with self._lock:
            session = self._session
        if session is None:
            raise concurrent.futures.CancelledError("Computer use stopped")
        return session

    def _bump(self) -> None:
        with self._lock:
            self._revision += 1

    @contextmanager
    def timed(self, action: str) -> Iterator[timing.Step]:
        """Time one ``computer`` call and log it as one line (CU-WP0); the caller sets its outcome."""

        step: timing.Step | None = None
        with self._lock:
            self._calls += 1
        try:
            with timing.step(action, self._clock) as step:
                yield step
        finally:
            with self._lock:
                self._calls -= 1
                self._call_ended = self._clock()
            if step is not None:
                with self._lock:
                    number = self._totals.add(step)
                logger.info("%s", step.words(number))

    def stop(self, *, by_person: bool = False) -> None:
        """End the session: input stops, the bar goes, the driver closes. The chats' approvals stay. *by_person*:
        they stopped Row-Bot, so the pill says that and not that it is done."""

        with self._lock:
            session, self._session = self._session, None
            screen, self._screen = self._screen, None
            self._cancel.set()
            self._names.clear()
            self._file_names.clear()
            self._revision += 1
            totals, self._totals = self._totals, timing.Totals()
            if session is not None and self._taught is not None:
                self._taught.ended = self._clock()
        try:
            if session is None:
                return
            self._publish(presence.state("done", conversation_id=session.thread_id,
                                         label="Stopped" if by_person or session.stopped else ""))
            if totals.steps:
                logger.info("%s", totals.words())
            if session.client is not None:
                session.client.close(graceful=False)
            if session.bar is not None:
                session.bar.close()
        finally:
            if screen is not None:  # Last, once the driver and the bar are gone: another Row-Bot may start.
                screen.release()

    def close_for_thread(self, thread_id: str, *, by_person: bool = False) -> None:
        with self._lock:
            belongs = self._session is not None and self._session.thread_id == thread_id
        if belongs:
            self.stop(by_person=by_person)

    def forget(self, thread_id: str) -> None:
        """A deleted chat: its session, approvals and problems go."""

        self.close_for_thread(thread_id)
        with self._lock:
            self._allowed.pop(thread_id, None)
            self._problems.pop(thread_id, None)
            self._refusals.pop(thread_id, None)
            self._blocked.pop(thread_id, None)
            self._gave_up.pop(thread_id, None)

    def refused(self, thread_id: str, generation_id: str, action: str, error: ComputerError | None) -> int:
        """How many times in a row this turn's ``computer`` calls got *error*: the same action, refusal and window
        (0 after a call that didn't fail; any other outcome starts again at 1). The fifth in a row stops computer
        use for the rest of the turn: no more input, the bar and the pill go as at any stop."""

        with self._lock:
            if error is None:
                self._refusals.pop(thread_id, None)
                return 0
            session = self._session
            window = (session.window.window_id if session is not None and session.thread_id == thread_id
                      and session.window is not None else 0)
            signature = (action, error.code, window, error.message)
            turn, last, count = self._refusals.get(thread_id, ("", None, 0))
            count = count + 1 if (turn, last) == (generation_id, signature) else 1
            self._refusals[thread_id] = (generation_id, signature, count)
            stops = count >= self.SAME_REFUSAL_STOP
            if stops and generation_id:
                self._gave_up[thread_id] = generation_id
        if stops:
            logger.info("Computer use stopped for the turn: the same refusal (%s) %d times in a row", error.code,
                        count)
            self.close_for_thread(thread_id)
        return count

    def still_blocked(self, thread_id: str, generation_id: str, action: str) -> tuple[int, str]:
        """How many input actions this turn (a click, keys, typing, a drag...: refused, or sent in behind it) ended
        with the same window Row-Bot can't use still in front, after Row-Bot named it to the model as such, and its
        name ((0, "") once it is gone or there is none). A look (*action* not input) neither counts nor starts the count
        again; only the window going does. The ``BLOCKED_STOP``th stops computer use for the rest of the turn, as the
        same refusal again and again does."""

        if action not in _INPUT_ACTIONS:
            return 0, ""
        with self._lock:
            session = self._session
            blocker = session.blocker if session is not None and session.thread_id == thread_id else None
        front = self._real_input.foreground() if blocker is not None and platform.system() != "Darwin" else None
        if blocker is None or front is None or front[0] != blocker[0]:
            with self._lock:
                if session is not None and blocker is not None and session.blocker == blocker:
                    session.blocker = None
                self._blocked.pop(thread_id, None)
            return 0, ""
        with self._lock:
            turn, count = self._blocked.get(thread_id, ("", 0))
            count = count + 1 if turn == generation_id else 1
            self._blocked[thread_id] = (generation_id, count)
            stops = count >= self.BLOCKED_STOP
            if stops and generation_id:
                self._gave_up[thread_id] = generation_id
        if stops:
            logger.info("Computer use stopped for the turn: a window it can't use stayed in front through %d calls",
                        count)
            self.close_for_thread(thread_id)
        return count, blocker[1]

    def gave_up(self, thread_id: str, generation_id: str) -> bool:
        """Computer use stopped in this turn after the same refusal again and again (``refused``)."""

        with self._lock:
            return bool(generation_id) and self._gave_up.get(thread_id) == generation_id

    def allow(self, thread_id: str, app: str) -> None:
        """The person allowed *app* in this chat themselves (Settings' Test)."""

        with self._lock:
            self._allowed.setdefault(thread_id, {})[_key(app)] = "person"

    def _check_cancelled(self) -> None:
        scope = current_cancellation_scope()
        if self._cancel.is_set() or (scope is not None and scope.is_cancelled()):
            raise concurrent.futures.CancelledError("Computer use stopped")

    def _pause(self, seconds: float, phase: str = "pause") -> None:
        if seconds > 0:
            with timing.phase(phase):
                stopped = self._wait(seconds)
            if stopped:
                raise concurrent.futures.CancelledError("Computer use stopped")
        self._check_cancelled()

    # ── The Stop bar and the person's input ──────────────────────────────────

    def _bar(self, session: _Session) -> ControlBar:
        if session.bar is None:
            thread_id = session.thread_id
            session.bar = self._bar_factory(on_stop=lambda by: self._bar_stop(thread_id, by),
                                            on_input=lambda kind: self._person_input(thread_id, kind))
        return session.bar

    def _bar_stop(self, thread_id: str, by: str) -> None:
        logger.info("Computer use stopped from the Stop bar (%s)", "Esc" if by == "esc" else "Stop")
        with self._lock:
            if self._session is None or self._session.thread_id != thread_id:
                return
            self._session.stopped = True
            self._cancel.set()
        try:
            self._stop_turn(thread_id)
        except Exception:
            logger.warning("The Stop bar couldn't stop the turn", exc_info=True)
        self.stop()

    def _person_input(self, thread_id: str, _kind: str) -> None:
        """The person's own mouse or keyboard: Row-Bot pauses until they stop for a moment."""

        with self._lock:
            session = self._session
            if (session is None or session.thread_id != thread_id or session.state not in {"working", "paused"}
                    or self._clock() < session.armed_after):
                return
            idle = (session.state == "working" and not self._calls
                    and self._clock() - self._call_ended >= self.ASIDE_SECONDS)
        if idle:
            # Row-Bot hasn't used the computer for a while: it gives it back rather than pause.
            self.set_aside(thread_id)
            return
        with self._lock:
            if session.state not in {"working", "paused"}:
                return
            session.person_last = self._clock()
            session.moved = True
            starts = session.state == "working"
            if starts:
                session.state, session.paused_since = "paused", session.person_last
            self._revision += 1
        if starts:
            self._show(session, "Paused while you use the computer")
            self._spawn(lambda: self._watch_pause(session))

    def _watch_pause(self, session: _Session) -> None:
        """Ends a pause once the person stops (the bar says Row-Bot is working again), even between actions."""

        while self._session is session and not self._resume_if_idle(session):
            if self._wait(0.1):
                return

    def _resume_if_idle(self, session: _Session) -> bool:
        """End the pause when the person has stopped for ``IDLE_SECONDS``; whether Row-Bot may act now."""

        with self._lock:
            if session.state != "paused":
                return session.state == "working"
            now = self._clock()
            if now - session.person_last < self.IDLE_SECONDS:
                return False
            session.paused_seconds += now - (session.paused_since if session.paused_since is not None else now)
            session.state, session.paused_since = "working", None
            self._revision += 1
        self._show(session)
        return True

    def settle(self, *, refresh: bool) -> tuple[float, Shot | None, bool, str]:
        """Before an action: wait while the person uses the computer, then go on by itself.

        Returns the seconds Row-Bot was paused since it last said so, a fresh picture of its window when the
        person used the computer since Row-Bot's last picture and *refresh* asks for one (an action aimed at the
        old picture mustn't land on whatever is there now), whether the person is still using it after
        ``LONGEST_PAUSE_SECONDS``, and what changed among the app's windows meanwhile ("" for nothing): a menu
        the person's click closed leaves its app's window, as after an action (T21: "The File Explorer window
        ("PopupHost") closed", the pause and the picture lost).
        """

        session = self._current()
        deadline = self._clock() + self.LONGEST_PAUSE_SECONDS
        while not self._resume_if_idle(session):
            if session.state != "paused":
                break  # Waiting for an OK or for the person's step: that turn is waiting, not this action.
            if self._clock() >= deadline:
                with self._lock:
                    now = self._clock()
                    paused = session.paused_seconds + now - (session.paused_since or now)
                    session.paused_seconds, session.paused_since = 0.0, now
                return paused, None, True, ""
            if self._wait(0.1):
                raise concurrent.futures.CancelledError("Computer use stopped")
            self._check_cancelled()
        with self._lock:
            paused, session.paused_seconds = session.paused_seconds, 0.0
            moved = session.moved
        if not (refresh and moved and session.window is not None):
            return paused, None, False, ""
        window = self._require_window(session)
        with self._acting:
            if platform.system() == "Darwin" or not self._real_input.is_popup(window.window_id):
                try:  # Never a menu's owner just for a picture: raising it closes the menu.
                    self._front(session, window, strict=False)
                except ComputerError as error:
                    if error.code != "no_window":
                        raise  # Closed meanwhile: _after says what is left, after the pause.
            note, shot = self._after(session, window)
        self._arm(session)
        return paused, shot, False, note.strip()

    def started(self, app: str) -> bool:
        """Row-Bot itself started *app* in this run (it wasn't open when open_app was called)."""

        with self._lock:
            session = self._session
            return session is not None and _key(" ".join(str(app or "").split())) in session.started

    def opened_as(self, app: str) -> str:
        """The installed app open_app opened in this run for *app*, a name that opened nothing; else ""."""

        with self._lock:
            session = self._session
            return session.opened_as.get(_key(" ".join(str(app or "").split())), "") if session is not None else ""

    def also_elsewhere(self, app: str) -> str:
        """macOS: only the app was named, and it also has a document in full screen or on another desktop: a
        sentence that says so, or ""."""

        session = self._current()
        window = session.window
        if (platform.system() != "Darwin" or window is None
                or not any(_words_of(app) <= _words_of(name) for name in (window.shown, window.app))):
            return ""
        other = next((item for item in self.windows(session) if item.pid == window.pid and not item.on_screen
                      and not item.minimized and item.window_id != window.window_id), None)
        if other is None:
            return ""
        return (f' {window.shown} also has "{_title_of(other)[:60]}" open in full screen or on another desktop: tell '
                f'the person you used "{_title_of(window)[:60]}".')

    def working_in(self, app: str) -> bool:
        """Whether *app* names the window Row-Bot already works in."""

        session = self._current()
        return session.window is not None and self.find(app, session).window_id == session.window.window_id

    @contextmanager
    def asking(self, allowed: bool) -> Iterator[None]:
        """Whether an approval may show a card meanwhile: not for a batch's steps after its first (S3)."""

        token = _MAY_ASK.set(allowed)
        try:
            yield
        finally:
            _MAY_ASK.reset(token)

    def _arm(self, session: _Session) -> None:
        """Count the person's input from now (not just after they answered Row-Bot in the chat)."""

        with self._lock:
            session.armed_after = max(self._clock(), session.answered + self.PERSON_GRACE_SECONDS)
            self._call_ended = max(self._call_ended, self._clock())  # It just used the window.

    def _show(self, session: _Session, words: str = "") -> None:
        window = session.window
        if window is None:
            return
        if session.state == "working" and words:
            session.words = words
        app = window.shown
        words = words or (session.words if session.state == "working" else "") or f"Row-Bot is using {app}"
        if session.bar is not None:
            session.bar.show(words, window.bounds)
        mark = session.shot.to_screen(*session.mark) if session.mark and session.shot else None
        state = ("thinking" if session.state == "working" and session.thinking
                 else _PRESENCE_STATES.get(session.state, "acting"))
        self._publish(presence.state(state, conversation_id=session.thread_id, label=words, app=app,
                                     rect=window.bounds, mark=mark, busy=_busy(session.shot, window)))

    def _think(self, session: _Session, thinking: bool) -> None:
        """The model has the picture and is deciding (or has decided): the stage and pill say which."""

        with self._lock:
            changed = session.thinking != thinking
            session.thinking = thinking
        if changed and session.state == "working":
            self._show(session)

    # ── Buddy's stage ────────────────────────────────────────────────────────

    def _bus(self) -> presence.PresenceBus:
        return self._presence or presence.bus()

    def _publish(self, event: dict[str, Any]) -> None:
        """Tell the stage; its trouble never stops computer use."""

        try:
            self._bus().publish(event)
        except Exception:
            logger.debug("Buddy's stage missed a presence event", exc_info=True)

    def _announce(self, session: _Session, action: str, shot: Shot, point: tuple[float, float] | None,
                  end: tuple[float, float] | None, text: str, ahead: str = "") -> None:
        """Before the input: show where it goes and what comes next ("Clicking "D14""), or what will be
        typed, then give the spark its lead."""

        if point is not None and end is not None:
            event = presence.carry(shot.to_screen(*point), shot.to_screen(*end), label="Dragging")
        elif point is not None:
            at = shot.to_screen(*point)
            event = presence.point(*at, why=ahead, rect=shot.control_box(*point))
        elif action == "type":
            # Computer use has refused a password, code or card field before this; a key-shaped value in an
            # ordinary field still never shows.
            from row_bot.evolution import redact_secrets

            event = presence.typing(redact_secrets(text), rect=session.last_box, at=session.last_point)
        else:
            return
        self._publish(event)
        self._pause(self._bus().lead())

    def _no_input_while_asking(self, session: _Session) -> None:
        """No input goes while an approval waits for the person: Buddy's pill shows Approve and Deny then,
        and nothing Row-Bot sends (a click from a parallel step, say) may land on them."""

        with self._lock:
            asking = session.state == "waiting_approval"
        if asking:
            raise ComputerError("Row-Bot is waiting for the person's OK and sends no input meanwhile.",
                                code="waiting", fix="Wait for the person's answer, then take a screenshot.")

    def _wait_for_the_pill(self) -> None:
        """Buddy's pill grows to show a whole request and takes clicks: once it is answered, from wherever, nothing is
        sent and the screen isn't copied until its window is small again."""

        deadline = self._clock() + self.PILL_WAIT_SECONDS
        while self._real_input.pill_grown():
            if self._clock() >= deadline:
                logger.warning("Computer use: Buddy's pill stayed grown for %g s", self.PILL_WAIT_SECONDS)
                raise ComputerError("Buddy's bar still shows a whole request over the screen, so nothing was done.",
                                    code="foreground", fix="Take a screenshot and try once more. If it happens again, "
                                                           "tell the person, and that restarting Row-Bot may help.")
            self._pause(0.05, "pill")

    def _set_state(self, session: _Session, state: str, words: str = "") -> None:
        with self._lock:
            session.state = state
            session.paused_since = None
            if state != "working":
                session.armed_after = math.inf  # The person answers in the chat: that isn't using the computer.
            self._revision += 1
        self._show(session, words)

    def waiting_for_person(self, thread_id: str, step: str) -> None:
        """Row-Bot asked the person to do a step (a sign-in, a code, a permission): their input is expected."""

        with self._lock:
            session = self._session
            if session is None or session.thread_id != thread_id or session.state == "waiting_person":
                return
        self._set_state(session, "waiting_person", f"Waiting for you: {' '.join(step.split())[:80]}")

    def person_answered(self, thread_id: str, *, answered: bool = True) -> None:
        """The person answered Row-Bot's question: Row-Bot goes on from a fresh picture of its window.

        Not *answered* (an unattended run has nobody to answer, or nobody answered in time): it goes on from
        its own picture, as nobody used the computer meanwhile.
        """

        with self._lock:
            session = self._session
            if session is None or session.thread_id != thread_id or session.state != "waiting_person":
                return
            if answered:
                session.answered = self._clock()
        self._set_state(session, "working")
        with self._lock:
            session.armed_after = max(self._clock(), session.answered + self.PERSON_GRACE_SECONDS)
            if answered:
                session.moved = True  # They did the step: the window has changed since Row-Bot's last picture.

    # ── The driver ───────────────────────────────────────────────────────────

    def _call(self, session: _Session, tool: str, arguments: dict[str, Any]) -> CuaResponse:
        self._check_cancelled()
        if session.client is None:
            try:
                with timing.phase("driver_start"):
                    client = self._client_factory()
                    client.start()
            except Exception as exc:
                logger.info("Cua Driver didn't start", exc_info=True)
                raise ComputerError("Cua Driver didn't start.", code="setup",
                                    fix=f"Run Check setup in {SETUP_FIX[5:]}") from exc
            with self._lock:
                if self._session is not (None if session.apart else session):
                    client.close(graceful=False)
                    raise concurrent.futures.CancelledError("Computer use stopped")
                session.client = client
        try:
            with self._driver, timing.phase(tool):
                response = session.client.call(tool, arguments)
        except ConnectionError as exc:
            self._check_cancelled()  # Stopped on purpose (Esc, Stop): not a driver failure.
            self.stop()
            raise ComputerError("Cua Driver stopped while Row-Bot was using the computer.", code="driver",
                                fix=f"Try again. If it keeps happening, run Check setup in {SETUP_FIX[5:]}") from exc
        except PermissionError:
            raise
        except TimeoutError as exc:
            # Cua is stuck on that read (a dialog the app waits on): it may answer nothing else, so it is stopped
            # and the next call starts a fresh one.
            self._check_cancelled()
            logger.info("Cua Driver call %s didn't answer in time; Cua is restarted", tool)
            with self._lock:
                stuck, session.client = session.client, None
            if stuck is not None:
                stuck.close(graceful=False)
            raise ComputerError("The window didn't answer in time.", code="driver",
                                fix="A dialog may be open in it, or the app is busy: wait a moment, or ask the "
                                    "person to close or answer the dialog, then try again.") from exc
        except Exception as exc:
            self._check_cancelled()
            logger.info("Cua Driver call %s failed", tool, exc_info=True)
            raise ComputerError("Cua Driver couldn't do that.", code="driver",
                                fix="Take a screenshot and try again.") from exc
        self._check_cancelled()
        if response.is_error and response.error_code == "permission_denied":
            raise ComputerError("Row-Bot doesn't have permission to see or control this computer.", code="permission",
                                fix=f"{SETUP_FIX} › Check setup, and allow Row-Bot in Privacy & Security on a Mac.")
        return response

    # ── Windows ──────────────────────────────────────────────────────────────

    def _app_names(self, session: _Session, pids: set[int]) -> None:
        """The names people know apps by (Cua's list of apps is slow: asked only for processes not seen yet)."""

        if not pids - set(self._names):
            return
        self._names.update({pid: "" for pid in pids})
        response = self._call(session, "list_apps", {})
        for row in response.structured.get("apps") or []:
            if isinstance(row, dict) and row.get("running") and row.get("name"):
                try:
                    self._names[int(row.get("pid") or 0)] = str(row["name"])[:80]
                except (TypeError, ValueError):
                    continue

    def windows(self, session: _Session | None = None) -> list[Window]:
        """The windows a person works in, front first (never Row-Bot's own, nor the shell's)."""

        session = session or self._current()
        response = self._call(session, "list_windows", {})
        if response.is_error:
            raise ComputerError("Row-Bot couldn't list the open windows.", code="driver",
                                fix="Try again in a moment.")
        rows = [row for row in response.structured.get("windows") or [] if isinstance(row, dict)]
        own = {session.bar.pid} if session.bar is not None and session.bar.pid else set()
        candidates: list[tuple[dict[str, Any], int]] = []
        for row in rows:
            try:
                pid = int(row.get("pid") or 0)
            except (TypeError, ValueError):
                continue
            if pid in own:
                continue
            candidates.append((row, pid))
        self._app_names(session, {pid for _row, pid in candidates})
        others = self._other_instances()
        found: list[Window] = []
        for row, pid in candidates:
            title = " ".join(str(row.get("title") or "").split())[:1000]
            process = str(row.get("app_name") or row.get("name") or "")
            bounds = row.get("bounds") if isinstance(row.get("bounds"), dict) else {}
            try:
                box = (float(bounds.get("x") or 0), float(bounds.get("y") or 0),
                       float(bounds.get("width") or 0), float(bounds.get("height") or 0))
                window_id = int(row.get("window_id") or 0)
                front = int(row.get("z_index") or 0)
            except (TypeError, ValueError):
                continue
            minimized = bool(row.get("minimized"))
            if not title or not window_id or title.casefold() in _SHELL_TITLES or _key(process) in _SHELL_PROCESSES:
                continue
            if not minimized and (box[2] < 8 or box[3] < 8):
                continue
            app = self._names.get(pid) or re.sub(r"\.(?:exe|app)$", "", process, flags=re.IGNORECASE) or title
            hosted = _key(app) in _FRAME_HOSTS or _key(process) in _FRAME_HOSTS
            if hosted:
                app = title  # A Store or Python app's window (Calculator, Settings) goes by its title.
            if (policy.own_window(app, title) or policy.own_window(process, title)) and pid not in others:
                continue  # This Row-Bot's own window; another Row-Bot's (a demo copy) is an ordinary app.
            if _key(process) in _PYTHON_HOSTS:  # Any Python program sets its own window's title.
                name, program = ("Python" if display.is_known_name(app) else ""), process[:60]
            else:
                name, program = ("", "") if hosted else self._known_name(pid, app, process)
            found.append(Window(pid, window_id, app[:80], title, box, minimized, front, hosted, name[:80], program,
                                row.get("is_on_screen") is not False, process[:60]))
        found.sort(key=lambda window: (window.minimized, -window.front))
        return found

    def _known_name(self, pid: int, app: str, process: str) -> tuple[str, str]:
        """The name people know an app by: "Paint", where Cua knows only its program's name ("mspaint.exe").
        With its program when only its own file says the name; a file that claims a Windows app's name is not
        believed at all."""

        plain = re.sub(r"\.(?:exe|app)$", "", app, flags=re.IGNORECASE) or app
        if _key(app) != _key(process):
            return plain, ""
        known = display.known_name(plain)
        if known != plain:
            return known, ""
        if pid not in self._file_names:
            said = "".join(character for character in self._real_input.app_name(pid) if character.isprintable())
            self._file_names[pid] = "" if display.is_known_name(said) else " ".join(said.split())
        said = self._file_names[pid]
        return (said, process[:60]) if said and _key(said) != _key(process) else (said or plain, "")

    def list_apps(self) -> str:
        session = self._current()
        windows = self.windows(session)
        if not windows:
            return "No app windows are open. Open one with open_app."
        apps: dict[str, list[str]] = {}
        for window in windows:
            apps.setdefault(window.shown, []).append(window.title + (" (minimized)" if window.minimized else ""))
        lines = ["Open windows:"]
        for app, titles in list(apps.items())[:25]:
            shown = "; ".join(f'"{title[:70]}"' for title in titles[:4])
            more = f" and {len(titles) - 4} more" if len(titles) > 4 else ""
            lines.append(f"- {app}: {shown}{more}")
        lines.append('Use one with app="…" (the app\'s name, or words from its window\'s title).')
        return "\n".join(lines)[:2000]

    def find(self, app: str, session: _Session | None = None) -> Window:
        """The window *app* names: an app's name, or words from a window's title (the front one wins, but never
        over an app whose own program has the name). An app's menu or other popup only when its title is named or
        Row-Bot works in it: open_app("File Explorer") chose the right-click menu's strip in front of the window,
        with Delete on it (T3)."""

        session = session or self._current()
        wanted, words = _key(app), _words_of(app)
        if not wanted:
            raise ComputerError("Say which app: app=\"Microsoft Edge\", for example.", code="input",
                                fix="Call list_apps to see what's open.")
        best: tuple[tuple[int, bool, int, int], Window] | None = None
        for window in self.windows(session):
            score = _named(wanted, words, window)
            if not score:
                continue
            own = score > 2 and (not window.program or (wanted == _key(window.app) and not window.hosted))
            working = session.window is not None and window.window_id == session.window.window_id
            # An app with windows on several desktops of a Mac: the one the person sees.
            # Never another document than the one Row-Bot works in, though that one is on another desktop now.
            kept = working and not window.on_screen and not window.minimized
            # A menu Row-Bot works in stays (raising its owner would close it); one it doesn't comes last.
            popup = self._real_input.is_popup(window.window_id)
            named = (bool(words) and words <= _words_of(window.title)) or wanted in _key(window.title)
            main = 2 if popup and working else 1 if named or not popup else 0
            rank = (score, own, main, 2 if kept else int(window.on_screen))
            if score and (best is None or rank > best[0]):
                best = (rank, window)
        if best is None:
            raise ComputerError(f'No window of "{app}" is open.', code="no_window",
                                fix="Call list_apps to see what's open, or open_app to open it.")
        return best[1]

    def _require_window(self, session: _Session) -> Window:
        if session.window is None:
            raise ComputerError("No app is chosen yet.", code="input",
                                fix='Call screenshot or open_app with app="…" first.')
        return session.window

    # ── Asking first ─────────────────────────────────────────────────────────

    def _allow(self, session: _Session, app: str, *, name: str = "", opening: bool = False,
               address: str = "", instead_of: str = "", runs: str = "") -> None:
        """The first use of an app in a chat asks once (by the chat's approval level), by the *name* people know.
        Opened with a web *address*, it asks once per site (host) in the chat instead: an address can carry the
        chat's words out in its query, so a new site always asks. The card names the site and shows the whole
        address, the reviewer's request carries it untruncated, and a yes also lets Row-Bot use the browser.
        *instead_of*: the name open_app was given, which opened nothing; the card says this app opens instead, and
        *runs*, the full path of its program, so a shortcut named like the app that starts something else shows."""

        from row_bot.approval_policy import normalize_approval_mode
        from row_bot.tools.approval_gate import APPROVAL_FULL_AUTONOMY, current_approval_mode

        site = (urllib.parse.urlsplit(address).hostname or "").casefold() if address else ""
        key = f"{_key(app)} @ {site}" if site else _key(app)
        with self._lock:
            given = self._allowed.get(session.thread_id, {}).get(key)
        if given == "person" or (given == "reviewer" and normalize_approval_mode(current_approval_mode()) == "auto"):
            return
        app = name or display.known_name(app)
        question = f"Let Row-Bot {'open and use' if opening else 'use'} {app} in this chat?"
        shown = address if len(address) <= _SHOWN_ADDRESS else address[:_SHOWN_ADDRESS - 1] + "…"
        if site:
            question = f"Let Row-Bot open {site} in {app} and use {app} in this chat?"
        with self._lock:
            session.asking = app
        line = self._approve(
            session,
            {
                "tool": "computer",
                "label": "Use an app on this computer",
                "action": "use_app",
                "question": question,
                "description": ((f"It opens {shown} in {app}. " if site else "")
                                + (f'Nothing opened by the name "{instead_of}", so this opens the installed app '
                                   f"{app}. " if instead_of else "")
                                + (f"The program it starts is {runs}. " if runs else "")
                                + f"Row-Bot will use {app} with your mouse and keyboard while you watch. "
                                "A bar on the screen shows it; press Esc or Stop to stop it at any time."),
                "risk_class": "medium",
                "args": {"app": app, **({"address": address} if site else {}),
                         **({"instead_of": instead_of} if instead_of else {}),
                         **({"program": runs} if runs else {})},
            },
            risks=(f"controls {app} on this computer with the real mouse and keyboard",),
            blocked_message=(f"BLOCKED: Using {app} needs approval, and this chat is on Block. "
                             "Ask the person to change the approval level."),
            cancelled_message=f"The person said no: Row-Bot won't use {app}.",
        )
        if line != APPROVAL_FULL_AUTONOMY:
            by = "reviewer" if line.startswith("Approval: approved by the reviewer") else "person"
            with self._lock:
                allowed = self._allowed.setdefault(session.thread_id, {})
                allowed[key] = by
                if site:  # Using the browser it opened in.
                    allowed.setdefault(_key(app), by)

    def _ask_first(self, session: _Session, consequence: policy.Consequence,
                   point: tuple[float, float] | None) -> None:
        from row_bot.tools.approval_gate import SAID_NO_TO_PAYING, call_binding

        payload = policy.approval_request(consequence)
        self._approve(
            session,
            payload,
            risks=(consequence.risk,),
            blocked_message=(f"BLOCKED: {consequence.question()[:-1]} needs approval, and this chat is on "
                             "Block. Ask the person to do it themselves, or to change the approval level."),
            # The card's own question goes with the No: the model and the person reading the chat see what
            # was asked, and a card that asked the wrong thing shows.
            cancelled_message=(SAID_NO_TO_PAYING if consequence.moves_money
                               else f'The person said no to "{consequence.question()}"; Row-Bot didn\'t '
                                    f"{consequence.doing}. Don't try it again unless they ask."),
            mark=point,
            # Money is the person's own at every level, bound to exactly this click (PAY0).
            payment=call_binding("computer", {**payload["args"], "doing": consequence.doing})
            if consequence.moves_money else "",
        )

    def _approve(self, session: _Session, payload: dict[str, Any], *, risks: tuple[str, ...], blocked_message: str,
                 cancelled_message: str, mark: tuple[float, float] | None = None, payment: str = "") -> str:
        """Get an approval by the chat's level: its approval line, or a ``ComputerError`` with the refusal.

        While the person may be asked, the session waits (the bar says so, and their mouse and keyboard
        don't count as using the computer); once they've answered, they get a moment to let go of the mouse.
        *payment*: the binding of a click that moves money, which only the person approves, at every level.
        """

        from row_bot.approval_policy import normalize_approval_mode
        from row_bot.tools.approval_gate import (
            ASKED_DOWNLOAD_RISK,
            PAYMENT_RISK,
            approval_check,
            card_was_shown,
            current_approval_mode,
            payment_approval,
        )

        mode = normalize_approval_mode(current_approval_mode())
        if not _MAY_ASK.get() and (payment or mode in {"approve", "auto"}
                                   or any(risk in {PAYMENT_RISK, ASKED_DOWNLOAD_RISK} for risk in risks)):
            question = payload.get("question") or payload.get("label") or "This step"
            raise ComputerError(f'"{question}" needs the person\'s OK. Call computer with that step on its own; it '
                                "asks them.", code="needs_ok")
        # Also on Hands-off when its card was shown before the person turned that on: the session still waits on it.
        waits = bool(payment) or mode != "full" or card_was_shown()
        with self._lock:
            session.mark = mark
        if waits:
            self._set_state(session, "waiting_approval", "Row-Bot is waiting for your OK in the chat")
        try:
            with timing.phase("approval"):
                if payment:
                    refusal, line = payment_approval(payload, binding=payment, blocked_message=blocked_message,
                                                     cancelled_message=cancelled_message)
                else:
                    refusal, line = approval_check(payload, risks=risks, blocked_message=blocked_message,
                                                   cancelled_message=cancelled_message)
        except GraphBubbleUp:
            raise  # The turn waits on the card: the session waits with it, ring and all.
        except BaseException:
            self._done_waiting(session, waits)
            raise
        self._done_waiting(session, waits)
        if line.startswith("Approval: asked"):  # The person answered the card.
            with self._lock:
                session.answered = self._clock()
        if refusal:
            raise ComputerError(refusal, code="denied")
        return line

    def _check_command(self, session: _Session, window: Window, text: str) -> None:
        """What's typed into a terminal runs as a command: checked as the shell tool checks one.

        Blocked commands and Row-Bot's private data never run; anything that isn't plainly read-only asks
        by the approval level, on the same card as run_command. Which folder the terminal is in isn't known, so
        what the person allowed for the chat's other commands never covers one typed here: it asks each time.
        """

        from row_bot.tools import approval_gate, registry
        from row_bot.tools.reading_commands import terminal_shells
        from row_bot.tools.shell_tool import (GIT_UNKNOWN_FOLDER_LINE, GIT_UNKNOWN_FOLDER_RISK, PRIVATE_DATA_REFUSAL,
                                             UNREAD_DELETE_LINE, classify_command, runs_git)
        from row_bot.tools.workspace_delete import UNREAD_DELETE_REFUSAL, UNREAD_DELETE_RISK, delete_check

        shell = registry.get_tool("shell")
        command = text.strip()
        if policy.searches_user_folder(command):
            raise ComputerError(policy.USER_FOLDER_SEARCH_REFUSAL, code="not_allowed")
        # Which folder the terminal is in isn't known: a delete there must name its folder in full.
        # On Windows it may be PowerShell or Git Bash.
        deletes, unread = delete_check(command)
        deletes = deletes or delete_check(command, powershell=False)[0]
        if deletes or (unread and approval_gate.current_approval_mode() == "full"):
            raise ComputerError(deletes or UNREAD_DELETE_REFUSAL, code="not_allowed")
        shells = terminal_shells(window.app)
        kind = classify_command(command, shell._get_extra_blocked() if shell is not None else None, shells=shells,
                                typed=True)
        if kind == "blocked":
            raise ComputerError(f"BLOCKED: that command matches a blocked pattern, in a terminal as with the "
                                f"shell tool: {command[:200]}", code="not_allowed")
        if kind == "private_data":
            raise ComputerError(PRIVATE_DATA_REFUSAL, code="not_allowed")
        unknown = ""
        if kind == "safe" and runs_git(command, shells):  # Which folder Git would read isn't known, nor can its settings be set.
            kind, unknown = "needs_approval", GIT_UNKNOWN_FOLDER_LINE
        if kind == "needs_approval":
            self._approve(
                session,
                {"tool": "run_command", "label": "Run shell command",
                 # Whole: the card, Buddy and the chat apps each say when it doesn't fit there.
                 "description": (f"Type into {window.asked_as} and run: {command}"
                                 + (UNREAD_DELETE_LINE if unread else "") + unknown),
                 "args": {"command": command},
                 # What the person allowed for this chat's other read-only commands doesn't cover it.
                 **({"grant_kind": "git_unknown_folder"} if unknown else {})},
                risks=("runs a command in a terminal on this computer", *((UNREAD_DELETE_RISK,) if unread else ()),
                       *((GIT_UNKNOWN_FOLDER_RISK,) if unknown else ())),
                blocked_message=(f"BLOCKED: This command requires approval and cannot run in Block approval "
                                 f"mode: {command[:200]}"),
                cancelled_message="The person said no; Row-Bot didn't type that command.",
            )

    def _done_waiting(self, session: _Session, waited: bool) -> None:
        with self._lock:
            session.mark = None
            session.asking = ""
        if waited and self._session is session:
            self._set_state(session, "working")

    # ── Choosing a window ────────────────────────────────────────────────────

    def use(self, app: str, *, found: Window | None = None) -> Shot:
        """Work in *app*'s window from now on (it asks first the first time in this chat)."""

        session = self._current()
        window = found or self.find(app, session)
        reason = policy.unusable_app(window.app, window.title, ours=window.pid not in self._other_instances())
        if reason:
            raise ComputerError(reason, code="not_allowed")
        # A dialog of the app's that another process shows (its file picker) is the app's: the app is what's asked.
        current, asked = session.window, window
        if current is not None and self._dialog_of(window, current):
            asked = current
        elif current is not None and current.window_id == window.window_id and session.dialog_of is not None:
            asked = session.dialog_of
        self._allow(session, asked.allowed_as, name=asked.asked_as)
        return self._select(session, window)

    def aim_in(self, app: str) -> None:
        """An action that names *app*: the window it names, unless that is the window Row-Bot works in. That one
        stays as it is, so the action aims at the picture the model saw (qwen names the app on every action, the
        S7 trace of 23 Dec), without a second read of the window before each action."""

        session = self._current()
        current = session.window
        if current is None or session.shot is None:
            self.use(app)
            return
        if _named(_key(app), _words_of(app), current) >= 3:
            return
        window = self.find(app, session)
        if session.dialog_of is not None and session.dialog_of.window_id == window.window_id:
            return  # A dialog of the app's that another process shows (its file picker): the app's name means it.
        if (window.pid, window.window_id) != (current.pid, current.window_id):
            self.use(app, found=window)

    def open_app(self, app: str) -> Shot:
        """Open *app* (or use its window when it's open already)."""

        session = self._current()
        name = " ".join(str(app or "").split())
        if not name or len(name) > 80 or re.search(r"[\\/:]|://|\s--?\w|[\x00-\x1f]", name):
            raise ComputerError("open_app takes an app's name, not a path, an address or arguments.", code="input",
                                fix='Use the name people know it by: app="Calculator".')
        with self._lock:
            known = session.opened_as.get(_key(name), "")  # The app this name opened earlier in the run.
        for each in dict.fromkeys(filter(None, (name, known))):
            try:
                return self.use(each)
            except ComputerError as error:
                if error.code != "no_window":
                    raise
        reason = policy.unusable_app(name)
        if reason:
            raise ComputerError(reason, code="not_allowed")
        self._allow(session, name, opening=True)
        return self._launch(session, name)

    def open_url(self, url: str) -> Shot:
        """Open a web address in the person's own default browser (S5): the browser Row-Bot looks up itself, never
        one the model names, asked for as open_app asks, with the address on the card."""

        session = self._current()
        address = web_address(url)
        browser = " ".join(str(self._real_input.default_browser() or "").split())
        if not browser:
            raise ComputerError("Row-Bot couldn't tell which browser opens web addresses on this computer.",
                                code="no_app", fix="Open the browser with open_app, then type the address in it.")
        reason = policy.unusable_app(browser)
        if reason:
            raise ComputerError(reason, code="not_allowed")
        self._allow(session, browser, opening=True, address=address)
        # The system's own handler, as a link opens: a new tab in the browser's last window, or its first window.
        # Cua's launch_app with urls answered with a launcher's pid on Windows, and Edge put the page in a tab of
        # an open window and opened a blank window too, which Row-Bot then picked (5.6 suite run, 21 Dec).
        before = {window.window_id: window.title for window in self.windows(session)}
        if not self._real_input.open_uri(address):
            raise ComputerError(f"Row-Bot couldn't open the address in {browser}.", code="no_app",
                                fix=f"Open {browser} with open_app, then type the address in it.")
        return self._launched(session, browser, 0, before=before)

    def open_settings(self, page: str) -> Shot:
        """Open a page of the computer's own Settings by its name (S5): a Windows ms-settings: page or a Mac System
        Settings pane from Row-Bot's own list, never an address the model gives; asked for as open_app asks."""

        session = self._current()
        mac = platform.system() == "Darwin"
        name = "System Settings" if mac else "Settings"
        address = settings_address(page, mac=mac)
        self._allow(session, name, opening=True)
        if not self._real_input.open_uri(address):
            raise ComputerError(f"Row-Bot couldn't open {name}.", code="no_app",
                                fix=f"Open {name} with open_app, then go to the page in it.")
        return self._launched(session, name, 0)

    def confirm_upload(self, files: list[Path]) -> None:
        """Ask first, by the chat's approval level, before *files* go on the page in the window Row-Bot works in
        (upload_files, S5): they leave this computer. Hands-off, chosen by the person, goes ahead."""

        session = self._current()
        window = self._require_window(session)
        names = ", ".join(file.name for file in files)
        count = f"{len(files)} files" if len(files) > 1 else "a file"
        self._ask_first(session, policy.Consequence("send", window.asked_as, _title_of(window),
                                                    f"upload {count} ({names})"), None)

    def _launch(self, session: _Session, name: str) -> Shot:
        """Start an app Cua's launch_app knows by *name*, and select its window once it shows.

        A name that opens nothing ("Microsoft Word", where the Start menu says "Word"): the one installed app
        whose name is all whole words of it, in order, asked for on its own card that names it and its program,
        as the person approves what runs (5.6 T8). Two or more such apps, or none, open nothing."""

        response = self._call(session, "launch_app", {"name": name})
        opened = name
        if response.is_error:
            opened, program, path = self._installed_as(session, name)
            shown = f"{opened} ({program})"
            reason = policy.unusable_app(opened)
            if reason:
                raise ComputerError(reason, code="not_allowed")
            self._allow(session, opened, name=shown, opening=True, instead_of=name, runs=path)
            response = self._call(session, "launch_app", {"name": opened})
            if response.is_error:
                raise ComputerError(f"Row-Bot couldn't open {shown}.", code="no_app",
                                    fix="Try once more in a moment; if it still doesn't open, tell the person.")
        try:
            launched = int(response.structured.get("pid") or 0)
        except (TypeError, ValueError):
            launched = 0
        shot = self._launched(session, opened, launched)
        if opened != name and path:
            # The card named the program by its path: what opened must be it, or Row-Bot doesn't use it.
            window = session.window
            running = self._real_input.process_path(window.pid) if window is not None else ""
            if not _same_program(running, path):
                with self._lock:
                    session.window = session.shot = None
                    self._revision += 1
                what = f"the program {running}" if running else "a program Row-Bot couldn't tell"
                raise ComputerError(f"{opened} opened as {what}, not {path}, the program the person approved, so "
                                    "Row-Bot won't use it.", code="not_allowed",
                                    fix="Tell the person which program opened; it is still open.")
        if opened != name:
            with self._lock:
                session.started.add(_key(name))
                session.opened_as[_key(name)] = opened
        return shot

    def _installed_as(self, session: _Session, asked: str) -> tuple[str, str, str]:
        """The one installed app (its name and program) that *asked* names: every word of its name is a whole word
        of *asked*, in order ("Word" in "Microsoft Word"; never "Go" in "Google Chrome", nor "Word" in "WordPad").
        The names are Cua's list of apps and the Start menu's shortcuts (Cua opens a Start menu name it doesn't
        list, as Word and Excel). An app whose program can't be told isn't one: the card names what runs. A
        shortcut is only a file: it counts only when it starts a program file that exists. Its name, its program
        and that program's full path ("" for a packaged app Cua lists)."""

        wanted = _name_words(asked)
        response = self._call(session, "list_apps", {})
        rows = [] if response.is_error else [row for row in response.structured.get("apps") or []
                                             if isinstance(row, dict)]
        named = [(str(row.get("name") or ""), str(row.get("launch_path") or row.get("bundle_id") or ""), False)
                 for row in rows]
        try:
            named += [(str(app), str(target), True) for app, target in self._real_input.start_menu_apps()]
        except Exception:
            logger.debug("Couldn't read the Start menu's apps", exc_info=True)
        found: dict[tuple[str, str], tuple[str, str, str]] = {}
        for app, target, shortcut in named:
            app, program, path = " ".join(app.split())[:80], _program_of(target), _program_path(target)
            words = _name_words(app)
            if not program or not words or words == wanted or not _in_order(words, wanted):
                continue
            if (shortcut or path) and not (path and self._real_input.program_exists(path)):
                continue
            found.setdefault((app.casefold(), program.casefold()), (app, program, path))
        if len(found) == 1:
            return next(iter(found.values()))
        if not found:
            raise ComputerError(f"Row-Bot couldn't open {asked}.", code="no_app",
                                fix="Call open_app again with the app's name as the Start menu or Applications "
                                    'shows it: often shorter, without the company\'s name ("Word", not '
                                    '"Microsoft Word").')
        names = list(dict.fromkeys(f'"{app}"' for app, _program, _path in found.values()))
        more = f" and {len(names) - 6} more" if len(names) > 6 else ""
        raise ComputerError(f"Row-Bot couldn't open {asked}: nothing opens by that name, and more than one installed "
                            f"app could be it: {', '.join(names[:6])}{more}.", code="no_app",
                            fix="Call open_app with one of those exact names, the one the person meant. If you "
                                "can't tell which, ask the person.")

    def _launched(self, session: _Session, name: str, launched: int, *,
                  before: dict[int, str] | None = None) -> Shot:
        """Select the window of the app just started (process *launched*, or by *name*) once it shows. With
        *before* (each window's title just before an address was opened), only a window of the app that is new or
        whose title changed since: the one showing the page, never another window the app already had open.
        A window that closes as it is chosen is the app's splash ("Opening - Excel", 5.6 T10), not its window: the
        wait goes on for the next one."""

        deadline = self._clock() + self.LAUNCH_WAIT_SECONDS
        closed: set[int] = set()
        while True:
            for window in self.windows(session):
                if (before is not None and before.get(window.window_id) == window.title) or window.window_id in closed:
                    continue
                if (launched and window.pid == launched) or _key(name) in {_key(window.app), _key(window.shown)} or (
                        _words_of(name) <= _words_of(window.title)):
                    ours = window.pid not in self._other_instances()
                    if policy.unusable_app(window.app, window.title, ours=ours):
                        raise ComputerError(policy.unusable_app(window.app, window.title, ours=ours),
                                            code="not_allowed")
                    if window.program and window.pid != launched:
                        self._allow(session, window.allowed_as, name=window.asked_as)  # It only says it's the app.
                    with self._lock:
                        self._allowed.setdefault(session.thread_id, {}).setdefault(
                            _key(window.allowed_as), self._allowed[session.thread_id].get(_key(name), "person"))
                        session.started.add(_key(name))
                    try:
                        return self._select(session, window)
                    except ComputerError as error:
                        if error.code != "no_window":  # Only a window that closed says no_window here.
                            raise
                        closed.add(window.window_id)
                        break
            if self._clock() >= deadline:
                if before is not None:
                    raise ComputerError(f"The address was handed to {name}, but no window of it showed the page.",
                                        code="no_window", fix=f"Call list_apps, then take a screenshot of {name}.")
                raise ComputerError(f"{name} started, but no window of it showed up.", code="no_window",
                                    fix="Wait a moment and call list_apps.")
            self._pause(0.25, "launch_wait")

    def _select(self, session: _Session, window: Window) -> Shot:
        with self._lock:
            # The same window again (a screenshot that names its app): the field clicked in it is still the field,
            # so a password field still refuses the typing.
            if session.window is None or (session.window.pid, session.window.window_id) != (window.pid,
                                                                                           window.window_id):
                session.words = ""
                session.last_control = session.last_point = session.last_box = None
            session.window = window
            self._revision += 1
        self._bar(session)
        self._show(session)
        with self._acting:
            self._front(session, window, strict=False)
            listed = self._brought_back(session, window) if window.minimized else None
            shot = ((None if window.minimized else self._waiting_shot(session, window))
                    or self._capture(session, listed=listed, past_tooltip=True))
        self._arm(session)
        return shot

    def _brought_back(self, session: _Session, window: Window) -> list[Window]:
        """A minimized window Row-Bot chose: Cua's raise restores it. When Windows kept it down (someone was using
        another window), Row-Bot shows it again where it was, behind the window in front. The windows as they are
        then; a plain error when it is still minimized or no longer listed, never "closed" (T3's "Pick an app")."""

        listed = self.windows(session)
        now = next((item for item in listed if item.window_id == window.window_id), None)
        if (now is not None and now.minimized and platform.system() != "Darwin"
                and self._real_input.restore_window(window.window_id)):
            deadline = self._clock() + self.RESTORE_SECONDS
            while now is not None and now.minimized and self._clock() < deadline:
                self._pause(0.1, "restore")
                listed = self.windows(session)
                now = next((item for item in listed if item.window_id == window.window_id), None)
        if now is not None and not now.minimized:
            return listed
        named = _named_window(window)
        logger.info("Computer use: %s's minimized window %s", window.shown,
                    "stayed minimized" if now is not None else "wasn't listed after the raise")
        with self._lock:
            session.window = session.shot = None
            self._revision += 1
        if now is not None:
            raise ComputerError(f"{named} is minimized, and Row-Bot couldn't bring it back.", code="minimized",
                                fix=f'Ask the person to click {window.shown} on the taskbar, then call screenshot with '
                                    f'app="{window.shown}".')
        raise ComputerError(f"{named} was minimized, and it isn't open now: it may have closed as Row-Bot brought it "
                            "back.", code="minimized", fix="Call list_apps to see what's open.")

    def _front(self, session: _Session, window: Window, *, strict: bool = True) -> None:
        """Bring the window to the front. Not *strict* (a picture): Windows keeping another window in front
        is fine, the picture is of the window itself; input needs it in front.

        Not when it is in front already, or a window of its own is (S16): raising it closes the colour picker,
        menu or flyout it has open, and the model opens it again and again. Nor when it is a menu or other popup
        of the app in front (S17): Windows never makes a popup the window in front, and its app is already;
        a popup of an app in the background brings that app's window forward instead."""

        raised = window.window_id
        if platform.system() != "Darwin":
            front = self._real_input.foreground()
            if front is not None and (front[0] == window.window_id or self._own_popup(window, front)
                                      or self._popup_of_front(window, front)):
                return
            if self._real_input.is_popup(window.window_id):
                raised = self._real_input.owner_of(window.window_id) or raised
            self._let_driver_raise(session, front)
        response = self._call(session, "bring_to_front", {"pid": window.pid, "window_id": raised})
        if response.is_error and _refused_foreground(response):
            if strict:
                raise _KeptBehind()
            return
        if not response.is_error or self._in_front_on_mac(session, response):
            return
        if window.minimized and not strict:
            return  # A picture of it: _brought_back shows it again, or says plainly that it couldn't.
        if not self._switch_space(session, window):
            self._window_gone(session, window)
        if strict:  # On screen isn't enough for input: the app must be the one in front now.
            response = self._call(session, "bring_to_front", {"pid": window.pid, "window_id": window.window_id})
            if response.is_error and not self._in_front_on_mac(session, response):
                self._window_gone(session, window)

    def _let_driver_raise(self, session: _Session, front: tuple[int, int, int] | None) -> None:
        """Windows: Row-Bot's own window is in front (the person just asked there), and Windows' foreground lock
        would keep it there, refusing Cua's raise. Microsoft's rule lets the process in front allow another one to
        set the foreground window (``AllowSetForegroundWindow``): Row-Bot's launcher has its window allow Cua
        Driver's process, once. Not while a card or the person's own step waits; nothing is raised or pressed
        here, and with any other window in front, or no launcher, nothing is asked."""

        client = session.client
        if front is None or client is None or not self._row_bot_in_front(front) or not self._may_raise(session):
            return
        pid = client.process_id()
        if pid and self._allow_foreground(pid):
            logger.info("Computer use: Row-Bot's window let Cua Driver bring the app forward")

    def _row_bot_in_front(self, front: tuple[int, int, int]) -> bool:
        """Windows: whether the window in front is this Row-Bot's own (by the rule its window list leaves it out by);
        another Row-Bot's (a demo copy) is an ordinary app."""

        process = self._real_input.process_name(front[1])
        return (policy.own_window(process, self._real_input.window_title(front[0]))
                and front[1] not in self._other_instances())

    def _front_for_input(self, session: _Session, window: Window, may_go_behind: Callable[[], bool]) -> bool:
        """Bring the window to the front for input; whether the input goes to it behind the window in front instead.

        Windows may refuse the raise: its foreground lock keeps another app in front while the person types or
        clicks in it, so their next keys can't land in this one (Cua Driver 0.64 is refused where 0.20 wasn't).
        Row-Bot never forces it. In order: the input goes in Cua's background delivery, which never takes the
        person's keyboard or pointer, where the action can (*may_go_behind*); else, while the person is using the
        computer, Row-Bot waits a moment for a pause and asks once more; else nothing is done, and the person is
        asked to click the app once."""

        try:
            self._front(session, window)
            return False
        except _KeptBehind:
            if may_go_behind():
                return True
        self._raise_after_a_pause(session, window)
        return False

    def _raise_after_a_pause(self, session: _Session, window: Window) -> None:
        """Windows kept the window back and the input can't go behind it: while the person is typing or moving the
        mouse (Windows' last input is recent), wait up to ``RAISE_WAIT_SECONDS`` for them to stop for
        ``IDLE_SECONDS``, then ask Cua once more. Not while a card or the person's own step waits, and never on a
        Mac. Refused again, or no pause, or no one at the keyboard: ``_no_foreground``, nothing done."""

        idle = self._real_input.idle_seconds() if platform.system() != "Darwin" else None
        if idle is not None and idle < self.IDLE_SECONDS and self._may_raise(session):
            deadline = self._clock() + self.RAISE_WAIT_SECONDS
            with timing.phase("raise_wait"):
                while idle is not None and idle < self.IDLE_SECONDS and self._clock() < deadline:
                    if self._wait(0.1):
                        raise concurrent.futures.CancelledError("Computer use stopped")
                    idle = self._real_input.idle_seconds()
            if idle is not None and idle >= self.IDLE_SECONDS and self._may_raise(session):
                try:
                    self._front(session, window)
                    logger.info("Computer use: raised %s after the person paused", window.shown)
                    return
                except _KeptBehind:
                    pass
        front, unlisted = self._front_named(session)
        logger.info("Computer use: Windows kept %s behind %s; nothing was done", window.shown, front or "another window")
        raise _no_foreground(window, front, unlisted)

    def _may_raise(self, session: _Session) -> bool:
        with self._lock:  # Not while a card or the person's own step waits: their hand is expected then.
            return session.state in {"working", "paused"}

    def _may_go_behind(self, session: _Session, window: Window, shot: Shot, action: str,
                       point: tuple[float, float] | None, keys: tuple[tuple[str, ...], str] | None) -> bool:
        """Windows: whether this input can go to the window behind the one in front, in Cua's background delivery
        (UI Automation, or messages to the window itself). Not a drag or a menu, nor a key that closes a window;
        and a click or scroll only where the window itself shows at the point, as Cua finds the control there."""

        if platform.system() == "Darwin" or action not in _BEHIND_ACTIONS:
            return False
        if keys is not None and _closes_a_window(*keys):
            return False
        if action in {"key", "type"} and self._real_input.is_popup(window.window_id):
            return False  # A menu or flyout takes no keys sent behind: T3's Esc did nothing, and read as pressed.
        if point is None:
            return True
        return shot.scaling is not None and self._covering(window, shot.to_screen(*point), self._bar(session)) is None

    def _in_front_on_mac(self, session: _Session, response: CuaResponse) -> bool:
        """Cua says it couldn't raise a window that is in front already: in full screen, where a window of the
        app's toolbar lies over it. Only when Cua says the app is the one in front, and this window is on screen
        and has the keyboard, so input can't go to another. What it said is logged, once a run when it held."""

        effect = response.structured.get("exact_window_effect")
        effect = effect if isinstance(effect, dict) else {}
        facts = (response.structured.get("process_activated"), effect.get("target_visible_ordinary"),
                 effect.get("focused"))
        in_front = all(fact is True for fact in facts)
        if platform.system() == "Darwin" and not (in_front and session.front_told):
            session.front_told = session.front_told or in_front
            logger.info("Computer use: Cua didn't raise the window: app in front %s, window on screen %s, window "
                        "focused %s, frontmost window %s", *facts, effect.get("frontmost_ordinary"))
        return in_front

    def _switch_space(self, session: _Session, window: Window) -> bool:
        """A Mac app in full screen, or on another desktop: Cua can't raise its window from here. Raising that window
        through Accessibility makes macOS switch to it; activating the app, as a click on it in the Dock does, only
        when the app has no window at all on this desktop, hidden and minimized ones included. Whether its window is
        on screen then."""

        def there() -> bool:
            return any(item.window_id == window.window_id and item.on_screen for item in self.windows(session))

        # As the windows are now: the person may have left its desktop since the last picture.
        app = [item for item in self.windows(session) if item.pid == window.pid and not item.minimized]
        if window.window_id not in {item.window_id for item in app} or any(item.on_screen for item in app):
            return False
        if not (self._real_input.raise_window(window.pid, window.window_id)
                or self._real_input.activate_app(window.pid)):
            return False
        deadline = self._clock() + self.SPACE_WAIT_SECONDS
        while self._clock() < deadline:
            self._pause(0.25, "space")
            if there():
                self._pause(self.SETTLE_SECONDS, "space")  # macOS slides across; a click meanwhile would miss.
                return True
        return False

    def _window_gone(self, session: _Session, window: Window) -> None:
        listed = self.windows(session)
        left = next((item for item in listed if item.window_id == window.window_id), None)
        if left is not None and not left.on_screen and not left.minimized and platform.system() == "Darwin":
            here = next((item for item in listed if item.pid == window.pid and item.on_screen), None)
            if here is not None:
                title, other = _title_of(left)[:60], _title_of(here)[:60]
                raise ComputerError(
                    f'"{title}" in {window.shown} is in full screen or on another desktop. macOS doesn\'t switch to it, '
                    f'because {window.shown} has "{other}" open on this desktop too. Nothing was done.', code="space",
                    fix=f'If "{other}" is the right one, use app="{other}". If not, end your answer by asking the '
                        f'person: "Please switch to {title} in {window.shown}, then tell me to carry on."')
            raise ComputerError(
                f"{window.shown} is in full screen or on another desktop, and macOS didn't switch to it, so nothing "
                "was done.", code="space",
                fix=f'End your answer by asking the person: "Please click {window.shown} in the Dock, or take it out '
                    'of full screen, then tell me to carry on."')
        if left is not None:
            raise ComputerError(f"Row-Bot couldn't bring {window.shown} to the front.", code="driver",
                                fix="Try again in a moment.")
        with self._lock:
            session.window = session.shot = None
        raise ComputerError(f'The {window.shown} window ("{window.title[:60]}") closed.', code="no_window",
                            fix="Call list_apps and choose a window, or open_app.")

    # ── Pictures ─────────────────────────────────────────────────────────────

    def _capture(self, session: _Session, *, controls: bool = True, window: Window | None = None,
                 listed: list[Window] | None = None, keep: bool = True, past_tooltip: bool = False,
                 passed: frozenset[int] = frozenset(), recover: bool = True, popup: bool = False) -> Shot:
        """A picture of the session's window (or *window*), from *listed* when the windows were just listed. Not
        *keep*: for a look of Row-Bot's own; the model's points stay in the picture it saw. *past_tooltip*: the app
        was chosen by name, and a window that holds only a tooltip isn't it. Not *recover*: no second try when
        Cua gives no picture (``_no_picture``). *popup*: a popup of the app's own, kept only when its read has
        something to act on (``_only_words``)."""

        started = self._clock()
        window = window or self._require_window(session)
        listed = self.windows(session) if listed is None else listed
        current = next((item for item in listed if item.window_id == window.window_id), None)
        if current is None:
            self._window_gone(session, window)
        assert current is not None
        self._wait_for_app(session, current, ours=not controls)
        response = self._call(session, "get_window_state", {
            "pid": current.pid, "window_id": current.window_id, "include_screenshot": True,
            "max_elements": 1500 if controls else 1, "max_depth": 25 if controls else 1,
            # Cua 0.64 sends only its Markdown tree unless asked: the elements are the controls, the tree says
            # what a dialog says.
            "tree_format": "both",
        })
        if not self._real_input.answers(current.window_id):
            # It answered just before the read and doesn't now: the read left it stuck, in Cua 0.20 and 0.64
            # alike. Nothing more goes to it this turn, and the person is told what to do.
            raise self._left_frozen(session, current)
        if response.is_error and any(words in response.text.casefold() for words in _TIMED_OUT):
            raise self._not_responding(session, current)
        if response.is_error or response.image_bytes is None:
            return self._no_picture(session, current, listed, response, started=started, own=controls and keep,
                                    recover=recover and controls and keep, past_tooltip=past_tooltip, passed=passed)
        return self._keep(session, current, listed, response, started, controls=controls, keep=keep,
                          past_tooltip=past_tooltip, passed=passed, popup=popup)

    def _keep(self, session: _Session, current: Window, listed: list[Window], response: CuaResponse, started: float,
              *, controls: bool = True, keep: bool = True, past_tooltip: bool = False,
              passed: frozenset[int] = frozenset(), made: tuple[bytes, tuple[int, int]] | None = None,
              popup: bool = False) -> Shot:
        """The picture of *current* from Cua's read of it, kept as the session's (``_capture``). *made*: a picture
        Row-Bot made of the window's frame itself, Cua's way (one pixel inside it, the screen's pixels 1:1), beside
        Cua's read of its controls. *popup*: as in ``_capture``."""

        session.frozen.pop(current.pid, None)
        if snapshot := str(response.structured.get("snapshot_id") or ""):
            session.snapshots[current.window_id] = snapshot
        if response.tooltip and past_tooltip and controls and keep:
            # Only a tooltip in front of the app (a WinUI app's "Pop-upHost"): the app's own window is what the
            # model asked for, never an answer read off a tooltip (Paint's "Black", 22 Dec).
            passed = passed | {current.window_id}
            behind = next((item for item in listed if item.pid == current.pid and item.window_id not in passed
                           and not item.minimized), None)
            if behind is not None:
                return self._capture(session, window=behind, listed=listed, past_tooltip=True, passed=passed)
        port, hosts = _this_instance()
        own = policy.own_address(response.elements, port, hosts)
        if own:
            # This Row-Bot's own page in a browser, whatever its title says (R15): no picture of it, no action
            # in it. Another Row-Bot (a demo copy on its own port) is an ordinary page.
            with self._lock:
                session.window = session.shot = None
                self._revision += 1
            raise ComputerError(policy.OWN_WINDOW_REFUSAL, code="not_allowed")
        if made is None:
            # Windows: how the window draws on its display, so a point maps to where it really is on screen.
            with timing.phase("display"):
                facts = self._window_display(current.window_id)
            image, size, scaling = (response.image_bytes or b"", (response.image_width, response.image_height),
                                    facts.scaling if facts else None)
        else:
            image, size, scaling = made[0], made[1], Scaling()  # The screen as it is: 1:1 from the inset corner.
        elements = response.elements if controls else ()
        if controls and keep and scaling is not None and (opened := self._open_list(session, current)):
            # A dropdown's open list Cua can't see: its items, read by Windows, first in the controls.
            elements = tuple(item for item in self._list_read(opened, elements)
                             if item.index >= _LIST_IDS) + elements
        with timing.phase("picture"):
            shot = take(current, image, size, elements, scaling,
                        says=response.says if controls else "", revision=_revision_of(response.structured))
            shot.loose = response.loose if controls else ()
        if controls:
            timing.controls(len(response.elements))
        keep = keep and controls and not (popup and _only_words(shot))
        if keep:
            # A menu that opened inside the window (Office's ribbon flyouts): its items lead the controls, which
            # list ~1000 of the ribbon's otherwise and cut them off (F8).
            shot.opened = opened_menu(session.shot, shot)
        owner = self._real_input.owner_of(current.window_id) if keep else 0
        front = self._real_input.foreground() if keep and platform.system() != "Darwin" else None
        with self._lock:
            if keep:
                if front is not None:
                    session.told |= {front[0]}
                if session.window is None or session.window.window_id != current.window_id:
                    session.dialog_of = None
                elif not owner:
                    owner = session.owner  # The same window again: what it belonged to still holds (a file picker).
                session.window, session.shot, session.found = current, shot, None
                session.seen = frozenset(item.window_id for item in listed)
                session.owner = owner
                session.maybe_own = own is None and policy.row_bot_title(current.app, current.title)
                if session.person_last < started:
                    session.moved = False  # Row-Bot's picture shows what the person did.
            session.live = (shot.thumbnail(), self._clock())
            self._revision += 1
        return shot

    def _no_picture(self, session: _Session, window: Window, listed: list[Window], response: CuaResponse, *,
                    started: float, own: bool, recover: bool, past_tooltip: bool, passed: frozenset[int]) -> Shot:
        """Cua read *window* but gave no picture of it. Paint, just after a click opened its menu (23 Dec): Cua
        crops the screen when Windows' capture fails, and refuses the crop while another window lies over the
        app's. A window of the app's own in front of it (a menu, a flyout, a dialog) is pictured instead, and the
        next actions go to it. When *window* is itself the app's menu (Cua 0.64.4 can't picture Paint's open File
        menu at all), its picture is cut from one of the app's window behind it, and the menu's items, which Cua
        read, stay the controls. On Windows, Row-Bot's own picture of the window comes before that, when Cua's
        capture failed or found it covered and only the app's own windows can be in it (``display.own_picture``).
        Otherwise one more read once the app has settled (a menu still opening), and then the model is told
        what's wrong and what helps: Escape only when it is known to be a menu or other popup, never a dialog,
        which may hold what the person typed. *recover*: try at all. *own*: a picture for the model, which
        Row-Bot may take itself."""

        why = _why_no_picture(response)
        logger.info("Computer use: Cua gave no picture of a window (%s)", why)
        timing.note(f"no picture ({why})")
        shown = window.shown
        if why == "minimized":
            raise ComputerError(f"Row-Bot couldn't take a picture of {shown}.", code="no_picture",
                                fix="Make sure its window is on the screen and not minimized, then try again.")
        over = self._in_front_of(window)
        if recover and over is not None:
            target = next((item for item in listed if item.window_id == over[0]), None)
            if target is not None:
                try:
                    shot = self._capture(session, window=target, listed=listed, recover=False)
                except ComputerError as exc:
                    if exc.code != "no_picture":
                        raise
                else:
                    timing.note("pictured the window in front")
                    kind = "a menu or popup" if over[1] else "a window"
                    shot.note = (f"{shown} has {kind} open in front of its window, and Row-Bot couldn't take a "
                                 "picture of the window behind it. This picture is of what's in front, and your "
                                 "next actions go to it.")
                    return shot
        if own and why in {"covered", "capture failed"}:
            shot = self._own_picture(session, window, listed, response, started)
            if shot is not None:
                if over is not None and over[1]:  # Its menu shows in the picture, but its items weren't read.
                    shot.note = (f"{shown} has a menu or popup open in front of its window, which this picture "
                                 "shows, but Row-Bot can't read its items: press Escape once to close it, then go "
                                 "on.")
                return shot
        if recover and (behind := self._behind(window, listed)) is not None:
            shot = self._cut_from(session, window, behind, listed, response, started)
            if shot is not None:
                return shot
        if recover and over is None and why != "timed out":
            self._pause(self.SETTLE_SECONDS, "picture_again")
            return self._capture(session, window=window, listed=self.windows(session), recover=False,
                                 past_tooltip=past_tooltip, passed=passed)
        if over is not None and over[1]:
            raise ComputerError(f"Row-Bot couldn't take a picture of {shown}: a menu or popup of it is open in "
                                "front of its window.", code="no_picture",
                                fix="Press Escape once to close the menu or popup, then take a screenshot.")
        if over is not None:
            raise ComputerError(f"Row-Bot couldn't take a picture of {shown}: another window of it is open in front "
                                "of the one you're using.", code="no_picture",
                                fix=f"Call list_apps, and take a screenshot of the {shown} window that's in front "
                                    "by its title.")
        if self._real_input.is_popup(window.window_id):  # The app's own menu or popup, which nothing could picture.
            raise ComputerError(f"Row-Bot couldn't take a picture of {shown}: {shown}'s menu or popup is open, and "
                                "neither it nor the window behind it could be pictured.", code="no_picture",
                                fix="Press Escape once to close the menu or popup, then take a screenshot.")
        covered = " Another window may be in front of it." if why == "covered" else ""
        raise ComputerError(f"Row-Bot couldn't take a picture of {shown}.{covered}", code="no_picture",
                            fix=f'Take a screenshot with app="{shown}", which brings it to the front. If there\'s '
                                f"still no picture, stop and tell the person Row-Bot can't see {shown} right now.")

    def _own_picture(self, session: _Session, window: Window, listed: list[Window], response: CuaResponse,
                     started: float) -> Shot | None:
        """Windows: Row-Bot's own picture of *window*, with the controls Cua read in it, or None. Only the app's own
        windows are ever in it (``display.own_picture``)."""

        self._wait_for_the_pill()
        with timing.phase("own picture"):
            made = self._real_input.own_picture(window.window_id, window.pid, self._bar(session).leave_copies)
        if made is None:
            return None
        left, top, right, bottom = made.frame
        framed = replace(window, bounds=(float(left), float(top), float(right - left), float(bottom - top)))
        shot = self._keep(session, framed, listed, response, started, made=(made.png, made.size))
        logger.info("Computer use: the picture of a window is Row-Bot's own, as Cua had none")
        timing.note("Row-Bot's own picture")
        return shot

    def _behind(self, window: Window, listed: list[Window]) -> Window | None:
        """Windows: the app's own listed window that *window* belongs to, when *window* is a menu or other popup of
        it, or a window it owns (a dialog): the one it lies over. None for any other window, and for a Store or
        Python app, whose process shows other apps' windows too."""

        mine = [item for item in listed if item.pid == window.pid and item.window_id != window.window_id
                and not item.minimized and not item.hosted]
        if window.hosted or not mine:
            return None
        owner = window.window_id
        for _hop in range(4):  # A flyout of a menu of the window: a short chain of owners.
            owner = self._real_input.owner_of(owner)
            if not owner:
                break
            if (found := next((item for item in mine if item.window_id == owner), None)) is not None:
                return found
        if not self._real_input.is_popup(window.window_id):
            return None
        x, y, width, height = window.bounds
        middle = (x + width / 2, y + height / 2)
        return next((item for item in mine if item.bounds[0] <= middle[0] < item.bounds[0] + item.bounds[2]
                     and item.bounds[1] <= middle[1] < item.bounds[1] + item.bounds[3]), None)

    def _cut_from(self, session: _Session, window: Window, behind: Window, listed: list[Window],
                  response: CuaResponse, started: float) -> Shot | None:
        """*window*'s picture cut from a picture of the app's window *behind* it (never raised), with the controls
        Cua read in *window*, so its ids and points act on it as on any picture of it; None when there's no
        picture of *behind* either."""

        try:
            seen = self._capture(session, window=behind, listed=listed, controls=False, keep=False, recover=False)
        except ComputerError as exc:
            if exc.code != "no_picture":
                raise
            return None
        made = cut(seen, window.bounds)
        if made is None:
            return None
        shot = self._keep(session, window, listed, response, started, made=made)
        timing.note("cut from the window behind")
        shown = window.shown
        if not self._real_input.is_popup(window.window_id):
            shot.note = (f"A window of {shown} is open in front, and Row-Bot can't take a picture of it. This "
                         f"picture of where it is was cut from a picture of the {shown} window behind it, so the "
                         "window may not show in it: use its controls by their ids in the list below.")
            return shot
        items = _items(shot)
        head = (f"{shown}'s menu is open in front of its window, and Row-Bot can't take a picture of the menu. This "
                f"picture of where it is was cut from a picture of the {shown} window behind it, so the menu may not "
                "show in it.")
        shot.note = (f"{head} The menu's items: {items}. Click one by its id, or press Escape once to close the menu."
                     if items else f"{head} Its items can't be read: press Escape once to close the menu.")
        return shot

    def _in_front_of(self, window: Window) -> tuple[int, bool] | None:
        """Windows: a window of the app's own lying over *window* where Cua checks whether it is covered (its
        middle and corners), and whether it is a menu or other popup; None when none of the app's is there."""

        x, y, width, height = window.bounds
        if width <= 4 or height <= 4:
            return None
        for point in ((x + width / 2, y + height / 2), (x + 2, y + 2), (x + width - 3, y + 2),
                      (x + 2, y + height - 3), (x + width - 3, y + height - 3)):
            hit = self._real_input.window_at(*point)
            if hit is None or hit[0] == window.window_id:
                continue
            owner = hit[0]
            for _hop in range(4):  # A flyout of a menu of the window: a short chain of owners.
                owner = self._real_input.owner_of(owner)
                if not owner or owner == window.window_id:
                    break
            if (hit[1] == window.pid and not window.hosted) or owner == window.window_id:
                return hit[0], self._real_input.is_popup(hit[0])
        return None

    def _wait_for_app(self, session: _Session, window: Window, *, ours: bool) -> None:
        """A busy app gets time to answer before its window is read, and a frozen one isn't read: a read that gets
        no answer stays with the app, and the next ones pile up behind it. *ours*: the small live picture, which
        nobody waits for."""

        if session.left_frozen.get(window.pid) == session.generation_id:
            raise self._left_frozen(session, window)
        tries, last = session.frozen.get(window.pid, (0, 0.0))
        if tries >= 2 and self._clock() - last < self.FROZEN_SECONDS:
            raise self._not_responding(session, window, again=False)
        until = self._clock() + self.ANSWER_SECONDS
        while not self._real_input.answers(window.window_id):
            if ours:
                raise ComputerError(f"{window.shown} isn't responding.", code="not_responding")
            if self._clock() >= until:
                raise self._not_responding(session, window)
            self._pause(0.25, "answer")

    def _left_frozen(self, session: _Session, window: Window) -> ComputerError:
        """The app stopped responding as Row-Bot read it: stop at once, and the person hears it in plain words."""

        session.left_frozen[window.pid] = session.generation_id
        app = window.shown
        return ComputerError(
            f"{app} stopped responding while Row-Bot was looking at it, so Row-Bot has stopped and won't touch it "
            "again unless the person asks.", code="not_responding",
            fix=(f'Stop here and tell the person: "{app} stopped responding while I was looking at it. I\'ve stopped '
                 f"and won't touch {app} again unless you ask. Give it a minute; if it stays frozen, close {app} "
                 f'from the taskbar (anything unsaved in it may be lost)." Don\'t try it again or look at the '
                 "screen another way."))

    def _not_responding(self, session: _Session, window: Window, *, again: bool = True) -> ComputerError:
        """Paint froze, was called minimized, and the model went on trying for two minutes (18 Dec)."""

        tries = session.frozen.get(window.pid, (0, 0.0))[0]
        if again:
            tries += 1
            session.frozen[window.pid] = (tries, self._clock())
        if tries < 2:
            return ComputerError(f"{window.shown} isn't responding.", code="not_responding",
                                 fix="Wait 10 seconds, then take one more screenshot of it.")
        return ComputerError(f"{window.shown} still isn't responding, so Row-Bot has stopped trying.",
                             code="not_responding",
                             fix=f"Stop here and tell the person that {window.shown} isn't responding. More clicks, "
                                 "opening it again or another way to look at the screen won't help.")

    def screenshot(self, app: str = "") -> Shot:
        if app:
            session = self._current()
            window = session.window
            try:
                chosen = self.find(app, session)
            except ComputerError as error:
                # The window in front that Cua doesn't list, asked for by its name ("OpenWith" for "Pick an app",
                # 5.6 T21): Row-Bot can't picture or use it, and says so instead of "no window".
                named, unlisted = self._front_named(session) if error.code == "no_window" else ("", False)
                if unlisted and _key(app) and _key(app) in _key(named):
                    raise ComputerError(f"{named} is in front, but Row-Bot can't see into it or use it.",
                                        code="no_window", fix="Ask the person to answer or close it, then take a "
                                                              "screenshot.") from error
                raise
            if platform.system() != "Darwin" and (front := self._real_input.foreground()) is not None and (
                    self._stands_in_for_front(chosen, front, self.windows(session),
                                              self._real_input.process_name(front[1]))):
                named = self._unlisted_front(session, front) or _named_window(chosen)
                raise ComputerError(f"{named} is in front, but Row-Bot can't see into it or use it.", code="no_window",
                                    fix="Ask the person to answer or close it, then take a screenshot.")
            # The same window again: a window of another app that came in front since the last look is named, as
            # for a screenshot without an app (F9).
            others = (self._others_opened(session, window, self.windows(session), in_front=True)
                      if window is not None and chosen.window_id == window.window_id else "")
            shot = self.use(app, found=chosen)
            if others:
                shot.note = f"{shot.note}{others}".strip()
            self._think(session, True)
            return shot
        session = self._current()
        window = self._require_window(session)
        listed = self.windows(session)
        current = next((item for item in listed if item.window_id == window.window_id), None)
        # Minimized since the last picture: shown again, as when it is chosen by name.
        if current is not None and current.minimized:
            shot = self._select(session, current)
        elif (shot := self._waiting_shot(session, window)) is None:
            # A window of another app that came in front after the last action's look ("Pick an app" after "Choose
            # another app", F9) is named here, before this picture counts it as seen.
            others = self._others_opened(session, window, listed, in_front=True)
            shot = self._capture(session, listed=listed)
            if others:
                shot.note = f"{shot.note}{others}".strip()
        self._think(session, True)
        return shot

    def _waiting_shot(self, session: _Session, window: Window) -> Shot | None:
        """A picture of the dialog *window* waits for, saying so, when one keeps it from taking input (else None):
        the picture, its controls and the next actions are all the dialog's (T21)."""

        waiting = self._to_waiting_dialog(session, window)
        if waiting is None:
            return None
        dialog, shot = waiting
        shot.note = (f'{window.shown}\'s "{_title_of(dialog)[:60]}" window is open and waits for an answer, so this '
                     "picture is of it, and your next actions go to it.")
        return shot

    def latest(self) -> Shot | None:
        with self._lock:
            return self._session.shot if self._session else None

    # ── Actions ──────────────────────────────────────────────────────────────

    def act(self, action: str, *, element: int | None = None, **rest: Any) -> tuple[str, Shot | None]:
        """Do one action with real input on the chosen window (``_act_once``); *element*: a control's id (S2).

        A type into a control by id sets its value; one that doesn't take a value that way is clicked and typed into,
        as the model would have done. The type's checks and its approval come first, before any input: an approval
        runs the call again from the top, and the click and type that stand in for it carry that one approval."""

        try:
            return self._act_once(action, element=element, **rest)
        except _NoValue:
            clicked, _after = self._act_once("click", element=element, ids_from=rest.get("ids_from"),
                                             before_input=rest.get("before_input"))
            typed, after = self._act_once("type", text=str(rest.get("text") or ""), approved=True,
                                          before_input=rest.get("before_input"))
            return f"{clicked} {typed}", after

    def _act_once(
        self,
        action: str,
        *,
        element: int | None = None,
        ids_from: "_Ids | None" = None,
        approved: bool = False,
        x: float | None = None,
        y: float | None = None,
        to_x: float | None = None,
        to_y: float | None = None,
        text: str = "",
        keys: str = "",
        scroll: str = "",
        seconds: float | None = None,
        menu: str = "",
        before_input: Callable[[Shot, tuple[float, float] | None], None] | None = None,
    ) -> tuple[str, Shot | None]:
        """Do one action with real input on the chosen window; what was done, and the window after it (None
        when the action closed the app's last window).
        ``before_input`` hears the moment the input is sent, with the picture and point it aims at (a screen
        recording logs it, C9)."""

        session = self._current()
        window = self._require_window(session)
        shot = session.shot
        if shot is None:
            raise ComputerError("Take a screenshot first.", code="input", fix="Call screenshot.")
        if action == "wait":
            waited = max(0.5, min(float(seconds or 2), 10.0))
            self._pause(waited, "wait")
            note, after = self._after(session, window)
            self._think(session, True)
            return f"Waited {waited:g} seconds.{note}", after

        if (behind := self._behind_tooltip(session, window, shot)) is not None:
            # The picture is of a tooltip, which holds nothing to act on: the next action is for the app's window.
            return (f"Nothing was done for this call: the picture was of a tooltip of {window.shown}, not of its "
                    "window. This is its window now: take your step from it."), self._capture(session, window=behind)

        if (waiting := self._to_waiting_dialog(session, window)) is not None:
            # It opened after the last picture: Windows drops input to the window behind it, or gives it out later.
            dialog, pictured = waiting
            return (f'Nothing was done for this call: {window.shown}\'s "{_title_of(dialog)[:60]}" window is open and '
                    "waits for an answer. The picture is of it, and your next actions go to it."), pictured

        items = _menu_items(menu) if action == "menu" else ()
        aim = self._aim(session, shot, action, element, ids_from) if element is not None else None
        point: tuple[float, float] | None = None
        if aim is not None and action != "type":
            if aim.centre is not None:  # Its very middle, as the picture has it: never "clicked beside it".
                point = self._point(shot, *aim.centre)
        elif action in {"click", "double_click", "right_click", "drag"} or (action == "scroll" and x is not None):
            point = self._point(shot, x, y)
        end = self._point(shot, to_x, to_y) if action == "drag" else None
        control = shot.control_at(*point) if point and action != "drag" else None
        if aim is not None and action != "type":
            control = aim.control  # The control the id names, not the smallest one under its middle.
        if items:  # The menu command, judged as a click on it is: Delete, Send, Pay and the like ask first.
            control = policy.Control(role="MenuItem", label=items[-1])
        # Where real mouse input goes down: a drag's start, and any click Cua doesn't invoke through UI Automation.
        pressed = point if action in {"drag", "double_click", "right_click"} or (
            action == "click" and (control is None or policy.role_of(control.role) not in _INVOKED_ROLES)) else None
        # The window a click is judged in: a dialog of the app's own over the point is read for it (T21).
        judged_in: tuple[str, tuple[CuaElement, ...]] = (_title_of(window), shot.elements)
        if action in _DONE and aim is None and point is not None:
            control, over = self._judge_click(session, window, shot, point)
            judged_in = over or judged_in
        parsed_keys: tuple[tuple[str, ...], str] | None = None
        if action == "key":
            parsed_keys = policy.parse_keys(keys)
            if parsed_keys is None:
                raise ComputerError(f'"{keys}" isn\'t a key Row-Bot can press.', code="input",
                                    fix="Use one key or chord: enter, tab, escape, ctrl+s, cmd+shift+t.")
            refused = policy.refused_keys(*parsed_keys)
            if refused:
                raise ComputerError(refused, code="not_allowed")
        if (action == "type" or (parsed_keys is not None and _picks_an_item(*parsed_keys))) and aim is None:
            self._check_menu_keys(session, window, shot)
        if session.maybe_own and ((control is not None and policy.approval_control(control.label))
                                  or (parsed_keys is not None and policy.approves_by_key(*parsed_keys))):
            # A Row-Bot page whose address couldn't be read may be this Row-Bot: its cards are the person's (R15).
            raise ComputerError(policy.OWN_WINDOW_REFUSAL, code="not_allowed")
        terminal = policy.is_terminal(window.app)
        if terminal and (policy.terminal_paste(action, parsed_keys)
                         or (items and items[-1].casefold().startswith("paste"))):
            raise ComputerError(policy.TERMINAL_PASTE_REFUSAL, code="not_allowed", fix="Use action=type.")
        field = aim.control if aim is not None and action == "type" else session.last_control
        if action == "type":
            if not text:
                raise ComputerError("There's nothing to type.", code="input", fix="Put the words in text.")
            if len(text) > MOST_TYPED_CHARS:  # Never a part of what was asked for, or of what the person approved.
                raise ComputerError(
                    f"That's {len(text):,} characters, and Row-Bot types at most {MOST_TYPED_CHARS:,} at a time, so "
                    "nothing was typed.", code="input",
                    fix=("Put the command in a script file and run that." if terminal else "Type it in parts."))
            secret = ("password" if field and field.password else
                      policy.secret_field(field.role, field.label, clicked=True) if field else "")
            if secret:
                raise ComputerError(policy.SECRET_REFUSAL[secret], code="secret")
            if terminal and not approved:
                self._check_command(session, window, text)
        self._check_takes_input(session, window, shot, aim, point, action)

        consequence = policy.classify(
            "click" if items else action, app=window.app,
            window=policy.window_facts(_title_of(window), shot.labels(),
                                       folder_confirms=policy.folder_picker(*judged_in)),
            control=control if action != "type" else field, keys=parsed_keys, text=text,
            # No controls read at all: an unknown click asks, as a Send does. A terminal's commands have their own check.
            unread=not shot.elements and not terminal,
        )
        if consequence is not None:
            consequence = replace(consequence, app=window.asked_as)
            if consequence.kind == "send":  # The card says who it goes to and what it says (S18).
                consequence = replace(consequence, **policy.what_is_sent(
                    window.app, shot.elements, typed=text if action == "type" else "", field=field,
                    title=_title_of(window), texts=shot.loose))
            elif consequence.kind == "folder":  # The card names the app that gets the folder, and the folder (T21).
                consequence = replace(consequence, app=self._picker_app(session, window),
                                      **policy.folder_chosen(judged_in[1]))
            if not approved:  # *approved*: the type this one stands in for was asked about already.
                self._ask_first(session, consequence, point)
        if aim is not None and action == "type" and (not aim.token or "\n" in text):
            raise _NoValue()  # Clicked, then typed: setting a value never presses the Enter that sends it.

        arguments: dict[str, Any] = {"pid": window.pid, "window_id": window.window_id, "delivery_mode": "foreground"}
        ahead = ""
        # By id with no point: Cua acts on the control itself (UI Automation), wherever it is and with no focus change.
        by_token = aim is not None and bool(aim.token) and (point is None or action == "type")
        if by_token and action == "click":
            assert aim is not None
            tool = "click"
            arguments = {"pid": window.pid, "window_id": window.window_id, **aim.token}
            label = aim.control.label[:60]
            done = f'Clicked "{label}" ([{aim.index}], outside the picture).'
            shown, ahead = f'Clicked "{label}"', f'Clicking "{label}"'
        elif by_token and action == "type":
            assert aim is not None
            tool = "set_value"
            arguments = {"pid": window.pid, "window_id": window.window_id, **aim.token, "value": text}
            done = f'Set "{aim.control.label[:60]}" to {len(text)} characters.'
            shown = f'Setting "{aim.control.label[:60]}"'
        elif items:
            tool = "invoke_menu"
            arguments["path"] = list(items)
            done = f"Chose {' > '.join(items)} from {window.shown}'s menu."
            shown, ahead = f'Chose "{items[-1]}"', f'Choosing "{items[-1]}"'
        elif action in _DONE:
            tool = action
            arguments.update(zip(("x", "y"), shot.to_cua(*point)))
            name = f' ({control.label[:60]})' if control and control.label else ""
            done = f"{_DONE[action]} at {round(point[0])},{round(point[1])}{name}."
            shown = (f'{_DONE[action]} "{control.label[:60]}"' if control and control.label
                     else f"{_DONE[action]} in the window")
            ahead = (f'{_AHEAD[action]} "{control.label[:60]}"' if control and control.label
                     else f"{_AHEAD[action]} here")
        elif action == "drag":
            tool = "drag"
            (from_x, from_y), (end_x, end_y) = shot.to_cua(*point), shot.to_cua(*end)
            arguments.update(from_x=from_x, from_y=from_y, to_x=end_x, to_y=end_y)
            done = f"Dragged from {round(point[0])},{round(point[1])} to {round(end[0])},{round(end[1])}."
            shown = "Dragged in the window"
        elif action == "type":
            tool = "type_text"
            arguments["text"] = text
            done = f"Typed {len(text)} characters."
            shown = done[:-1]  # Never the words themselves.
        elif action == "key":
            modifiers, key = parsed_keys
            tool = "hotkey" if modifiers else "press_key"
            if modifiers:
                arguments["keys"] = [*modifiers, key]
            else:
                arguments["key"] = key
            done = f"Pressed {policy.key_words(modifiers, key)}."
            if key == "f" and set(modifiers) & {"ctrl", "cmd"} and policy.is_browser(window.app):
                # Edge's Find bar and its count can't be read through Cua: "couldn't read the field back" (S8, I5).
                done += (" A browser's Find bar and its match count can't be read here: to search the page, use find, "
                         "which looks through the page's controls and scrolls the match into view.")
            shown = done[:-1]
        elif action == "scroll":
            direction, amount = _scroll(scroll)
            tool = "scroll"
            arguments.update(direction=direction, amount=amount)
            if point is not None:
                arguments.update(zip(("x", "y"), shot.to_cua(*point)))
            done = f"Scrolled {direction} {amount}."
            shown = f"Scrolled {direction}"
            ahead = f"Scrolling {direction}"
        else:
            raise ComputerError(f'"{action}" isn\'t an action.', code="input", fix=f"Use one of: {', '.join(ACTIONS)}.")

        done_behind = ""
        with self._acting:
            behind = False
            if not by_token:  # UI Automation needs no window in front, and raising one closes its open flyout.
                behind = self._front_for_input(session, window, lambda: self._may_go_behind(
                    session, window, shot, action, point, parsed_keys))
                if behind:
                    arguments["delivery_mode"] = "background"
                    front = self._in_front_now(session)
                    logger.info("Computer use: Windows kept %s behind %s; the input goes in Cua's background "
                                "delivery", window.shown, front or "another window")
                    if front:  # Its pictures never show the window in front.
                        done_behind = f" {front} is in front, so this went to {window.shown} behind it."
            self._check_stop_shows(session)
            bar = self._bar(session)
            if point is not None:
                bar.avoid(shot.to_screen(*point))
            with self._lock:
                session.doing = shown
                self._revision += 1
            self._think(session, False)
            self._announce(session, action, shot, point, end, text, ahead)
            self._wait_for_the_pill()  # Before busy: Esc must still be heard meanwhile.
            bar.busy(True)
            try:
                if before_input is not None:
                    before_input(shot, point)
                self._no_input_while_asking(session)
                if pressed is not None and shot.scaling is not None:
                    self._check_window_at(session, window, shot.to_screen(*pressed), bar)
                if parsed_keys is not None and _closes_a_window(*parsed_keys):
                    self._check_closes_only(session, window, parsed_keys)
                session.typed_in_list = ""
                if not by_token and not behind and self._sends_itself(action, shot, window, terminal, point):
                    self._send_itself(session, window, shot, action, point, end, text, bar, parsed_keys,
                                      (arguments["direction"], arguments["amount"]) if action == "scroll" else None)
                    response = None
                else:
                    response = self._call(session, tool, arguments)
                    if behind and response.is_error and _background_refused(response):
                        # Cua knows this window drops input sent behind (Chromium, a canvas); nothing was sent.
                        self._raise_after_a_pause(session, window)
                        arguments["delivery_mode"], done_behind = "foreground", ""
                        response = self._call(session, tool, arguments)
                    if (parsed_keys is not None and not terminal and shot.scaling is not None and response.is_error
                            and _NO_SHORTCUT in response.text.casefold() and self._in_front(window)
                            and self._real_input.press_keys(*parsed_keys)):
                        response = None  # Notepad and other newer apps take Ctrl+A as real keys only.
            finally:
                bar.busy(False)
            if response is not None and response.is_error and response.error_code == "stale_revision":
                raise ComputerError("The window changed since the picture that id came from, so nothing was done.",
                                    code="stale_id", fix="Take a screenshot and use an id from its list.")
            if response is not None and response.is_error and tool == "set_value":
                raise _NoValue()  # A field that takes only keys: clicked and typed into instead (outside the lock).
            if (response is not None and response.is_error and tool == "invoke_menu"
                    and not _refused_foreground(response)):
                # Cua names the items that are there ("Items there: New, Open…"): the model's next try.
                said = " ".join(response.text.split())[:400]
                raise ComputerError(
                    f"{window.shown}'s menu has no {' > '.join(items)} that can be chosen now: an item is missing, "
                    f"named twice or greyed out, so nothing was done. Cua Driver says: {said}", code="input",
                    fix="Use the names exactly as the menu shows them.")
            if response is not None:
                went = _clicked_anyway(response)
                refused = response.is_error and _refused_foreground(response) and not went
                if refused and any(item.window_id == window.window_id for item in self.windows(session)):
                    raise _no_foreground(window, *self._front_named(session))
                if response.is_error and response.error_code == "screenshot_context_missing":
                    # Cua had no picture to map the point by and refused before any input. Its words name its own
                    # tools, which the model doesn't have.
                    raise ComputerError(f"Row-Bot's picture of {window.shown} is out of date, so nothing was done.",
                                        code="stale_id", fix="Take a screenshot and try again.")
                # Refused, but the window closed since: the input went through (a Close button, K3).
                if response.is_error and not refused and not went:
                    raise ComputerError(f"That didn't go through: {response.text[:200] or 'Cua Driver refused it'}.",
                                        code="driver", fix="Take a screenshot and try again.")
                if action in _DONE and point is not None and shot.scaling is not None and not refused:
                    self._check_pointer(window, shot, point, arguments, response)
            if point is not None and end is None:  # The spark settles: what it said it would do is done.
                self._publish(presence.point(*shot.to_screen(*point), why=shown, rect=shot.control_box(*point),
                                             done=True))
            if action in {"click", "double_click"}:
                with self._lock:
                    session.last_control = control
                    session.last_point = shot.to_screen(*point) if point is not None else None
                    session.last_box = shot.control_box(*point) if point is not None else None
            acted = self._clock()
            self._pause(self.FIRST_LOOK_SECONDS, "settle")
            try:
                note, after = self._after(session, window)
                late = acted + self.SETTLE_SECONDS - self._clock()
                if not note and late > 0 and _unchanged(shot, after):
                    self._pause(late, "settle")  # The app may not have answered yet: one more look.
                    note, after = self._after(session, window)
                if action == "scroll" and not note and _unchanged(shot, after):
                    done = _stood_still(arguments["direction"], point)
            except ComputerError as exc:
                if exc.code not in {"no_picture", "not_responding"}:
                    raise
                # The action itself happened: without that, the model does it again.
                raise ComputerError(f"{done} But then: {exc}", code=exc.code, fix=exc.fix) from exc
        self._arm(session)
        self._think(session, True)
        if action == "type" and after is not None and after.window.window_id == window.window_id:
            read, after = self._read_back(session, shot, after, text, field)
            if read == _FIELD_UNREAD and session.typed_in_list:
                read = _TYPED_IN_A_LIST if session.typed_in_list == "list" else _PERHAPS_IN_A_LIST
            done += read
        if (action == "click" and control is not None and policy.role_of(control.role) == "combobox"
                and shot.scaling is not None and after is not None and after.window.window_id == window.window_id
                and (opened := self._open_list(session, window)) and not self._list_read(opened, after.elements)):
            logger.info("Computer use: a dropdown's list opened in %s that Row-Bot can't read", window.app)
            done += _LIST_OPENED_UNREAD
        return done + done_behind + note, after

    def ids_now(self) -> "_Ids":
        """Where the model's ids come from now: the latest picture, and the find after it (a batch's steps keep it)."""

        session = self._current()
        return _Ids(session.shot, session.found)

    def _aim(self, session: _Session, shot: Shot, action: str, index: int, ids_from: "_Ids | None") -> "_Aim":
        """The control an id names (S2): one the latest picture shows, or one the find after it found. Cua keeps a
        control's index from read to read while the window doesn't change, and refuses an action planned on a read
        older than a change it has seen (the revision). A batch's later step aims by the id the model saw before
        the batch: only while the window's latest read has the same control there."""

        if action not in BY_ID:
            raise ComputerError(f"{action} doesn't take an id.", code="input",
                                fix="Only click, double_click, right_click and type take an id; give x and y instead.")
        origin = ids_from or _Ids(shot, session.found)
        found = origin.found
        element: Any = None
        revision = None
        if found is not None and origin.shot is not None and found.window_id == origin.shot.window.window_id:
            element = next((item for item in found.elements if item.index == index), None)
            revision = found.revision
        if element is None and origin.shot is not None:
            element = origin.shot.element(index)
            if element is not None and origin.shot.centre(element) is None:
                element = None  # Off the picture, and no find has named it: the model can't have seen it.
            revision = origin.shot.revision
        if element is None:
            raise ComputerError(f"There's no control [{index}] in the latest picture or find.", code="stale_id",
                                fix="Take a screenshot, or use find, and use an id from what it lists.")
        if origin.shot is not shot:  # A batch's later step: the window has been read since the model saw the id.
            now = shot.element(index)
            if now is None or (now.role, now.label) != (element.role, element.label):
                raise ComputerError(f"[{index}] isn't the control it was in the picture before these steps, so "
                                    "nothing was done.", code="stale_id",
                                    fix="Use an id from the latest picture's list.")
            element, revision = now, shot.revision
        latest = session.snapshots.get(shot.window.window_id, "")
        token: dict[str, Any] = {}
        # Cua 0.20 has neither: the id is aimed at by its middle. So is an item of a dropdown's list Row-Bot read itself.
        if latest and revision is not None and index < _LIST_IDS:
            token = {"element_token": f"{latest}:{index}", "ui_tree_revision": revision}
        centre = shot.centre(element)
        if centre is None and (action in {"double_click", "right_click"} or not token and action != "type"):
            raise ComputerError(f"[{index}] is outside the picture.", code="input",
                                fix=f"Click it by its id to press it, or scroll until it shows, then {action} it.")
        return _Aim(index, element, policy.Control(element.role, element.label, element.password), centre, token)

    def find_controls(self, words: str) -> str:
        """Controls in the whole window whose names hold *words* (``a|b`` for either), with their ids: the ones the
        picture leaves out or the list had no room for, such as "Show more" at the end of a long page (S2)."""

        from row_bot.computer_use.screen import role_words

        words = " ".join(str(words or "").split())[:120]
        if not words:
            raise ComputerError("Say what to find.", code="input", fix='Put words in text, e.g. "Show more".')
        session = self._current()
        window = self._require_window(session)
        shot = session.shot
        if shot is None:
            raise ComputerError("Take a screenshot first.", code="input", fix="Call screenshot.")
        # With a picture, never shown: Cua 0.64 on Windows maps a point by its latest read's picture and keeps none
        # after a read without one, so every click at a point after a find was refused (T28, 23 Dec).
        response = self._call(session, "get_window_state", {
            "pid": window.pid, "window_id": window.window_id, "include_screenshot": True,
            "tree_format": "elements", "query": words,
        })
        if response.is_error:
            raise ComputerError(f"Row-Bot couldn't read {window.shown}'s controls.", code="driver",
                                fix="Take a screenshot and try again.")
        parts = [part.casefold() for part in words.split("|") if part.strip()]
        matches = [element for element in response.elements if element.label and policy.role_of(element.role)
                   and any(part.strip() in element.label.casefold() for part in parts)]
        with self._lock:
            session.found = _Found(window.window_id, _revision_of(response.structured), tuple(matches))
            if snapshot := str(response.structured.get("snapshot_id") or ""):
                session.snapshots[window.window_id] = snapshot
        if not matches:
            return f'Nothing in {window.shown} is called "{words}".'
        rows = []
        for element in matches[:MOST_FOUND]:
            label = " ".join(element.label.split())[:60].replace('"', "'")
            centre = shot.centre(element)
            where = f" {centre[0]},{centre[1]}" if centre else " (outside the picture)"
            rows.append(f"[{element.index}] {role_words(element.role)} \"{label}\"{where}")
        more = f"; {len(matches) - MOST_FOUND} more" if len(matches) > MOST_FOUND else ""
        return (f'Found {len(matches)} for "{words}": ' + "; ".join(rows) + more
                + ". Click one by its id, even outside the picture; type into a field by its id.")

    def zoom(self, x: float | None, y: float | None, to_x: float | None, to_y: float | None) -> tuple[str, bytes]:
        """A closer look at a part of the latest picture, at the window's full size (S2)."""

        session = self._current()
        shot = session.shot
        if shot is None:
            raise ComputerError("Take a screenshot first.", code="input", fix="Call screenshot.")
        if None in (x, y, to_x, to_y):
            raise ComputerError("Say which part to look at.", code="input",
                                fix="Give x, y and to_x, to_y: two corners in the latest picture.")
        try:
            picture = shot.zoom(float(x), float(y), float(to_x), float(to_y))  # type: ignore[arg-type]
        except ValueError:
            raise ComputerError("That part of the picture is empty.", code="input",
                                fix="Give two corners at least a few points apart, inside the picture.") from None
        return (f"A closer look at {round(float(x))},{round(float(y))} to {round(float(to_x))},{round(float(to_y))}"
                " of the latest picture. Its points aren't the window's: aim by the screenshot's x,y or an id."), picture

    def _read_back(self, session: _Session, before: Shot, after: Shot, text: str,
                   field: policy.Control | None = None) -> tuple[str, Shot]:
        """After a type: the field shows the words (nothing to add), shows something else (an error), or can't be
        read back (said so), and the latest picture. Cua's type can say done when the app dropped or changed the
        keys; a busy app may still be taking them when its window is first read (YouTube Studio's description box,
        Edge's file dialog, 21 Dec), so a changed field is read again until it holds the words or stops changing.
        *field*: the control typed into; a dropdown no one can type in (no field of its own) takes letters as a
        choice of item, so what it shows now is said instead."""

        def words(value: str) -> str:
            return " ".join(value.split())

        typed = words(text)
        if not typed:
            return "", after
        unread = _FIELD_UNREAD
        if field is not None and policy.role_of(field.role) == "combobox" and not field.password:
            chosen = _fixed_dropdown(after, field.label)
            if chosen is not None:
                value = words(chosen.value)
                if typed in value:
                    return "", after
                label = " ".join(field.label.split())[:60].replace('"', "'")
                shown = value[:60].replace('"', "'")
                return (f' The "{label}" dropdown now shows "{shown}".' if shown else unread), after
        earlier = {(element.role, element.label, element.value) for element in before.elements}
        until = self._clock() + self.READ_BACK_SECONDS
        last: tuple[str, ...] | None = None
        while True:
            fields = [element for element in after.elements if policy.role_of(element.role) in _HOLDS_WORDS]
            # A long text that didn't change may hold the same words somewhere else: that shows nothing.
            if any(typed in words(element.value) for element in fields
                   if len(element.value or "") < MAX_FIELD_CHARS
                   or (element.role, element.label, element.value) not in earlier):
                return "", after
            # A field whose value changed, and surely whole: a longer one may have been cut on its way.
            changed = tuple(element.value for element in fields if element.value
                            and (element.role, element.label, element.value) not in earlier
                            and len(element.value) < MAX_FIELD_CHARS)
            if not changed:
                return unread, after
            if changed == last:
                raise ComputerError(
                    f"Typed {len(text)} characters, but the field shows something else: the app dropped or changed "
                    "some of the keys.",
                    code="driver",
                    fix="Take a screenshot to see what the field holds, then put it right before going on.")
            if self._clock() >= until:
                return (" The app was still taking the keys when Row-Bot last read the field, so take a screenshot to "
                        "see that all the words are there before going on."), after
            last = changed
            self._pause(self.READ_BACK_STEP, "read back")
            try:
                after = self._capture(session, window=after.window)
            except ComputerError:
                return unread, after

    def _sends_itself(self, action: str, shot: Shot, window: Window, terminal: bool,
                      point: tuple[float, float] | None = None) -> bool:
        """Windows: Row-Bot drags with real mouse input, and types with real keys into the app in front.

        Cua's drag doesn't move the pointer and its typing posts characters to the window: Paint's canvas and
        a XAML text box take neither (the Paint checks, 17 Dec). A terminal keeps Cua's typing, which never
        presses Enter.

        While a window of the app's own is in front (a flyout, S16), a click inside it and a key go in as real
        input too: Cua's input first makes the app's window the one in front, which closes the flyout, and its
        click then lands on what was under it. So do a click in, and a key for, a menu of the app in front
        (S17), which Cua's input would ask to make the window in front, and Windows refuses.
        """

        if shot.scaling is None:
            return False
        if action == "drag" or (action == "scroll" and point is not None):
            return True  # A turn of the wheel there scrolls what is there, not the page behind a dialog (S19).
        if action in {"click", "double_click", "right_click", "key"} and not terminal:
            front = self._real_input.foreground()
            popup = self._own_popup(window, front) or (window.window_id if self._popup_of_front(window, front)
                                                       else 0)
            if popup and action == "key":
                return True
            if popup and point is not None:  # Only where the click lands in that very popup.
                found = self._real_input.window_at(*shot.to_screen(*point))
                return found is not None and found[0] == popup
            if action == "click" and point is not None and self._session is not None:
                # An item of the app's own dropdown list that Cua can't see: a real click, where the person's would go.
                found = self._real_input.window_at(*shot.to_screen(*point))
                if (found is not None and found[0] != window.window_id and found[1] == window.pid
                        and self._dropdown_list(self._session, found[0])):
                    return True
        if action != "type" or terminal:
            return False
        return self._in_front(window)

    def _judge_click(self, session: _Session, window: Window, shot: Shot, point: tuple[float, float]
                     ) -> tuple[policy.Control | None, tuple[str, tuple[CuaElement, ...]] | None]:
        """The control a click at *point* is judged by before any input (T3): never a click Row-Bot can't tell; and
        when it is in another window of the app's own over the point, that window's title and controls.

        The control under the point; else the nearest one within ``_HIT_SLOP``, which the click may well press (a
        card when it deletes, sends or pays); else, outside a menu, whatever is under the point (a canvas, a
        document). A click on no item of a menu, or on nothing Row-Bot read, is refused with a fresh picture. On
        Windows a window of the app's own over the point (a menu, a flyout) is read and judged, not the one behind.
        A window whose read gave no controls at all is left to the card that asks first (``unread``)."""

        if not shot.elements:
            return shot.control_at(*point), None
        elements, menu, dropdown = None, False, False
        over: tuple[str, tuple[CuaElement, ...]] | None = None
        if shot.scaling is not None:
            menu = self._real_input.is_popup(window.window_id) and _reads_as_menu(shot.elements)
            at = self._real_input.window_at(*shot.to_screen(*point))
            if at is not None and at[0] != window.window_id and at[1] == window.pid:
                elements = self._controls_of(session, at)
                if not elements and self._dropdown_list(session, at[0]):
                    # A dropdown's open list (Office's REListBox20W), which Cua can't read: its items by Windows'
                    # own list box messages, or as the window's own read has them.
                    elements, dropdown = self._list_read(at[0], shot.elements), True
                    if not elements:
                        logger.info("Computer use: a click on %s's unreadable dropdown list; nothing was sent",
                                    window.app)
                        raise ComputerError(_LIST_UNREAD, code="input", fix=_LIST_KEYS)
                if not elements:
                    raise ComputerError(
                        f"A window of {window.shown}'s own (a menu or a panel) is over that point, and Row-Bot "
                        "couldn't read what's there, so nothing was clicked.", code="input",
                        fix="Take a screenshot and aim again. To close a menu press Escape.")
                menu = dropdown or (self._real_input.is_popup(at[0]) and _reads_as_menu(elements))
                if not dropdown:
                    over = (self._real_input.window_title(at[0]), elements)
        hit = shot.hit(*point, _HIT_SLOP, elements)
        if hit.on is not None or hit.near is not None:
            return hit.on or hit.near, over
        if hit.under is not None and not menu:
            return hit.under, over
        if not menu and not any(policy.role_of(element.role) in _OPEN_MENU_ROLES
                                for element in (shot.elements if elements is None else elements)):
            # The window's own client area with nothing Cua read there and no control within the slop (a canvas
            # Cua reports nothing for, a page's blank space, a game): the click runs, as no menu is open to take it.
            return None, over
        x, y = round(point[0]), round(point[1])
        nearest = ""
        if hit.nearest is not None:
            label, (near_x, near_y) = hit.nearest
            nearest = f' (the nearest is "{label}" at {near_x},{near_y})'
        logger.info("Computer use: a click at %s,%s in %s is on no %s; nothing was sent", x, y, window.app,
                    "menu item" if menu else "control")
        self._no_input_while_asking(session)  # A parallel step while a card waits: no new picture either.
        fresh = self._capture(session, window=window)  # Its own errors (frozen, closed) say what is true now.
        if dropdown:
            raise ComputerError(f"Nothing clickable is at {x},{y}{nearest}: that point isn't on any item of the "
                                "dropdown's list, so nothing was clicked.", code="input", shot=fresh,
                                fix="Click an item by its x,y or id, or choose by keys: press Down or Up until the "
                                    "dropdown shows the item, then Enter. To close the list press Escape.")
        if menu:
            raise ComputerError(f"Nothing clickable is at {x},{y}{nearest}: that point isn't on any item of the menu, "
                                "so nothing was clicked.", code="input", shot=fresh,
                                fix="Click an item by its x,y or id. To close the menu press Escape or click the "
                                    "app's own window.")
        raise ComputerError(f"Nothing clickable is at {x},{y}{nearest}, so nothing was clicked.", code="input",
                            shot=fresh, fix="Aim at a control from the list, by its x,y or id.")

    def _picker_app(self, session: _Session, window: Window) -> str:
        """The app a folder picker gives the folder to, by the name the person knows: Windows' own picker
        (PickerHost) shows it for the app whose window it belongs to."""

        owner = session.dialog_of
        if owner is not None and owner.window_id != window.window_id and (
                owner.pid == window.pid or _key(window.process) in _PICKER_HOSTS):
            # The window the picker waits over: its app's name, not the picker's own title ("Select Folder").
            return owner.asked_as
        return window.asked_as

    def _controls_of(self, session: _Session, at: tuple[int, int]) -> tuple[CuaElement, ...]:
        """The controls of another window (a menu or flyout of the app's), none when they can't be read."""

        response = self._call(session, "get_window_state", {
            "pid": at[1], "window_id": at[0], "include_screenshot": False, "tree_format": "elements",
            "max_elements": 1500, "max_depth": 25,
        })
        return () if response.is_error else response.elements

    def _dropdown_list(self, session: _Session, window_id: int) -> bool:
        """Windows: whether a window of the app's own that Cua can't read is a dropdown's open list: its class says
        so (``display.dropdown_kind``), or it is a popup or tool window without a title bar right next to the dropdown
        Row-Bot clicked last."""

        kind = self._real_input.dropdown_list_kind(window_id)
        if kind == "list":
            return True
        control, box = session.last_control, session.last_box
        if kind != "popup" or control is None or box is None or policy.role_of(control.role) != "combobox":
            return False
        facts = self._window_display(window_id)
        if facts is None:
            return False
        left, top, right, bottom = facts.frame
        x, y, width, height = box
        across = left < x + width and x < right
        return across and (abs(top - (y + height)) <= _LIST_GAP or abs(bottom - y) <= _LIST_GAP)

    def _open_list(self, session: _Session, window: Window) -> int:
        """Windows: the app's own dropdown list Cua can't see, open next to the dropdown Row-Bot clicked last (under
        it, or over it near the screen's foot), or 0."""

        control, box = session.last_control, session.last_box
        if control is None or box is None or policy.role_of(control.role) != "combobox":
            return 0
        x, y, width, height = box
        for probe in ((x + width / 2, y + height + _LIST_PROBE), (x + width / 2, y - _LIST_PROBE)):
            at = self._real_input.window_at(*probe)
            if (at is not None and at[0] != window.window_id and at[1] == window.pid
                    and self._dropdown_list(session, at[0])):
                return at[0]
        return 0

    def _list_read(self, list_id: int, elements: tuple[CuaElement, ...]) -> tuple[CuaElement, ...]:
        """The items a dropdown's open list shows, with their places on screen: those the window's own read has
        there (Excel's Sort dialog has them), else Windows' own read of a list box, given ids of Row-Bot's own
        (``_LIST_IDS``); none when neither reads."""

        facts = self._window_display(list_id)
        if facts is not None:
            left, top, right, bottom = facts.frame
            read = tuple(element for element in elements
                         if policy.role_of(element.role) in _LIST_ITEM_ROLES and element.label
                         and left <= element.bounds[0] + element.bounds[2] / 2 < right
                         and top <= element.bounds[1] + element.bounds[3] / 2 < bottom)
            if read:
                return read
        items = self._real_input.list_items(list_id) or []
        return tuple(CuaElement(index=_LIST_IDS + number, role="ListItem", label=" ".join(text.split())[:200],
                                value="", bounds=(float(item_left), float(item_top), float(item_right - item_left),
                                                  float(item_bottom - item_top)), enabled=True, in_dialog=True)
                     for number, (text, (item_left, item_top, item_right, item_bottom)) in enumerate(items)
                     if text.strip() and item_right > item_left and item_bottom > item_top)

    def _check_menu_keys(self, session: _Session, window: Window, shot: Shot) -> None:
        """Windows: Enter, Space, a letter or typed words in a menu pick an item Row-Bot can't see (the highlighted
        one, or one by its access key), never checked as a click on it is: refused before any input while the menu
        holds an item that would ask first (Delete, Send, Pay). The menu is the window itself, or one of the app's
        own in front of it."""

        if shot.scaling is None or policy.is_terminal(window.app):
            return
        if self._real_input.is_popup(window.window_id):
            elements = shot.elements
        else:
            front = self._real_input.foreground()
            popup = self._own_popup(window, front)
            if not popup or front is None:
                return
            elements = self._controls_of(session, (popup, front[1]))
            if not elements:
                raise ComputerError(f"A window of {window.shown}'s own (a menu or a panel) is in front, and Row-Bot "
                                    "couldn't read it, so nothing was pressed.", code="input",
                                    fix="Take a screenshot, then click what you need. To close a menu press Escape.")
        facts = policy.window_facts(_title_of(window), [element.label for element in elements if element.label])
        asking = list(dict.fromkeys(
            " ".join(element.label.split())[:60] for element in elements
            if policy.role_of(element.role) == "menuitem" and policy.classify(
                "click", app=window.app, window=facts, control=policy.Control(element.role, element.label))))
        if asking:
            logger.info("Computer use: a key or typing in %s's menu would pick an item unchecked; nothing was sent",
                        window.app)
            named = " and ".join(f'"{label}"' for label in asking[:3])
            raise ComputerError(f"In this menu Enter, Space or a letter picks an item Row-Bot can't check first, and "
                                f"the menu has {named}, so nothing was pressed.", code="input",
                                fix="Click the item itself: one that deletes, sends or pays asks the person first. To "
                                    "close the menu press Escape.")

    def _own_popup(self, window: Window, front: tuple[int, int, int] | None = None) -> int:
        """Windows: the window in front when *window* owns it (a colour picker, a menu, a flyout), else 0."""

        front = front if front is not None else self._real_input.foreground()
        if front is None or front[0] == window.window_id:
            return 0
        owner = front[0]
        for _hop in range(4):  # A flyout of a menu of the window: a short chain of owners.
            owner = self._real_input.owner_of(owner)
            if not owner:
                return 0
            if owner == window.window_id:
                return front[0]
        return 0

    def _popup_of_front(self, window: Window, front: tuple[int, int, int] | None) -> bool:
        """Windows: whether *window* is a menu or other popup of the app in front (its process, or a window it
        belongs to, has the foreground)."""

        if front is None or front[0] == window.window_id or not self._real_input.is_popup(window.window_id):
            return False
        if front[1] == window.pid:
            return True
        owner = window.window_id
        for _hop in range(4):
            owner = self._real_input.owner_of(owner)
            if not owner:
                return False
            if owner == front[0]:
                return True
        return False

    def _closes_only(self, window: Window) -> bool:
        """Windows: whether a key that closes the window in front would close *window* or a window of its own (its
        dialog), checked just before the key: never the person's other app, nor Row-Bot. Off Windows the app was
        just brought to the front, which Cua checks.

        The app's window that *window* belongs to, in front, is its own too: Word's floating "Apply Styles" pane (a
        popup Word's window owns, in Word's process) is never the window in front, Word's window is, and Alt+F4 was
        refused (T8). Never just any window of the same process: that may be the person's other Word document."""

        front = self._real_input.foreground()
        if front is None:
            return platform.system() != "Windows"
        if front[0] == window.window_id or self._own_popup(window, front):
            return True
        return front[1] == window.pid and self._owned_by(window.window_id, front[0])

    def _check_closes_only(self, session: _Session, window: Window, keys: tuple[tuple[str, ...], str]) -> None:
        """Just before a key that closes the window in front: when that isn't the app's (the person clicked
        elsewhere, or Windows kept the app behind), the app is brought to the front once more the usual way
        (Row-Bot's own window may let Cua's raise through; while the person types, after their pause), never
        forced. Still not the app's: nothing is sent, and the window that is in front is named."""

        if self._closes_only(window):
            return
        try:
            self._front(session, window)
        except _KeptBehind:
            self._raise_after_a_pause(session, window)  # Says what is in front when it can't.
        if self._closes_only(window):
            logger.info("Computer use: brought %s back to the front before a key that closes it", window.shown)
            return
        front = self._in_front_now(session)
        logger.info("Computer use: a key that closes a window, with %s in front of %s; nothing was sent",
                    front or "another window", window.shown)
        raise ComputerError(
            f"{policy.key_words(*keys)} closes the window in front, and that isn't {window.shown} or a window of its "
            "own, so nothing was done." + (f" {front} is in front." if front else ""), code="foreground",
            fix=f"Take a screenshot of {window.shown} and try again.")

    def _in_front(self, window: Window) -> bool:
        front = self._real_input.foreground()
        return front is not None and (front[0] == window.window_id or front[1] == window.pid)

    def _send_itself(self, session: _Session, window: Window, shot: Shot, action: str,
                     point: tuple[float, float] | None, end: tuple[float, float] | None, text: str,
                     bar: Any, keys: tuple[tuple[str, ...], str] | None = None,
                     turns: tuple[str, int] | None = None) -> None:
        self._check_cancelled()
        if action == "scroll":
            assert point is not None and turns is not None
            aimed = shot.to_screen(*point)
            with timing.phase("scroll"):
                result = self._real_input.wheel(aimed, *turns, lambda: self._covering(window, aimed, bar) is None)
            if result == "not_pressed":
                self._check_window_at(session, window, aimed, bar)
                raise ComputerError("A window came over that point as the scroll began, so nothing was done.",
                                    code="foreground", fix=f"Take a screenshot of {window.shown} and try again.")
            if result != "done":
                raise ComputerError(f"Windows didn't take the scroll in {window.shown}, so it may not have happened.",
                                    code="driver", fix="Take a screenshot to see what happened before going on.")
            return
        if action in {"click", "double_click", "right_click"}:
            assert point is not None
            aimed = shot.to_screen(*point)
            with timing.phase(action):
                result = self._real_input.click(aimed, 2 if action == "double_click" else 1,
                                                "right" if action == "right_click" else "left",
                                                lambda: self._covering(window, aimed, bar) is None)
            if result == "not_pressed":
                self._check_window_at(session, window, aimed, bar)
                raise ComputerError("A window came over that point as the click began, so nothing was done.",
                                    code="foreground", fix=f"Take a screenshot of {window.shown} and try again.")
            if result != "done":
                raise ComputerError(f"Windows didn't take the click in {window.shown}, so it may not have happened.",
                                    code="driver", fix="Take a screenshot to see what happened before going on.")
            return
        if action == "key":
            assert keys is not None
            if not self._real_input.press_keys(*keys):
                raise ComputerError(f"Windows didn't take {policy.key_words(*keys)} in {window.shown}.",
                                    code="driver", fix="Take a screenshot to see what happened before going on.")
            return
        if action == "drag":
            assert point is not None and end is not None
            start, aimed = shot.to_screen(*point), shot.to_screen(*end)
            with timing.phase("drag"):
                # Asked again with the pointer at the start, just before the press: a window may have come over.
                result = self._real_input.drag(start, aimed, lambda: self._covering(window, start, bar) is None)
            if result == "not_pressed":
                self._check_window_at(session, window, start, bar)
                raise ComputerError("A window came over that point as the drag began, so nothing was done.",
                                    code="foreground", fix=f"Take a screenshot of {window.shown} and try again.")
            pointer = self._cursor_position()
            if result != "done" or (pointer is not None and math.dist(pointer, aimed) > _POINTER_SLACK):
                where = f"ended at {pointer[0]},{pointer[1]}" if pointer else "didn't move"
                raise ComputerError(
                    f"Windows didn't take the whole drag: the pointer {where}, not at the drag's end in "
                    f"{window.shown} ({round(aimed[0])},{round(aimed[1])}), so the drag may not have happened.",
                    code="driver", fix="Take a screenshot to see what happened before going on.")
            return
        # Real keys go to whatever has the keyboard: before each batch, the same window and control still must.
        first = self._real_input.foreground()
        session.typed_in_list = self._real_input.list_kind(first[2]) if first is not None else ""
        moved: list[tuple[int, int, int] | None] = []

        def same_field() -> bool:
            if self._cancel.is_set():
                return False
            now = self._real_input.foreground()
            if now != first:
                moved.append(now)
                return False
            return True

        characters = display.typed_characters(text)
        with timing.phase("type_text"):
            typed = self._real_input.type_text(characters, same_field)
        # The keyboard can move inside a batch, the last one too: then its end went elsewhere.
        if typed >= len(characters) and same_field():
            return
        self._check_cancelled()
        if moved:
            now = moved[0]
            held = self._held(session, window, characters, typed)
            if typed >= len(characters) and held in {None, typed}:
                return  # All of it arrived, or the typing itself moved the keyboard on (Enter sent it).
            if now is not None and first is not None and now[:2] == first[:2]:
                where, there = f"the keyboard moved to another control in {window.shown}", "that control"
            else:
                there = (self._app_of(session, now[1]) if now else "") or "another window"
                where = f"{there} took the keyboard"
            logger.info("Computer use: stopped typing in %s after %d characters (%s arrived)", window.app, typed,
                        "unknown" if held is None else held)
            if held is None:
                arrived = (f"{typed} of {len(characters)} characters were typed, and up to the last "
                           f"{min(typed, display.CHARACTERS_PER_BATCH)} of them may have gone to {there}.")
            elif held < typed:
                arrived = (f"{window.shown} has the first {held} of {len(characters)} characters; the next "
                           f"{typed - held} went to {there}, so tell the person.")
            else:
                arrived = f"{window.shown} has the first {held} of {len(characters)} characters."
            raise ComputerError(f"Stopped typing: {where}. {arrived}", code="foreground",
                                fix=f"Take a screenshot of {window.shown} to see what the field holds, then type the "
                                    "rest.")
        raise ComputerError(f"Windows didn't take all of the typing in {window.shown}: {typed} of {len(characters)} "
                            "characters went in.", code="driver",
                            fix="Take a screenshot to see what the field holds, then put it right.")

    def _held(self, session: _Session, window: Window, characters: str, typed: int) -> int | None:
        """How many of the typed characters one of the window's fields holds, when the last batches may have
        gone elsewhere; None when no field can be read back."""

        try:
            shot = self._capture(session, window=window)
        except ComputerError:
            return None

        def plain(value: str) -> str:
            return re.sub(r"\s+", " ", value)

        held = [plain(element.value) for element in shot.elements
                if policy.role_of(element.role) in _HOLDS_WORDS and element.value]
        for count in range(typed, max(0, typed - 2 * display.CHARACTERS_PER_BATCH), -1):
            words = plain(characters[:count])
            if words.strip() and any(words in value for value in held):
                # A field that drops a space or a line break at its end still got the words.
                return count if characters[count:typed].strip() else typed
        return None

    def _covering(self, window: Window, screen: tuple[float, float], bar: Any) -> tuple[int, int] | None:
        """The window real mouse input at a screen point lands in, when it isn't the app's (or None)."""

        found = self._real_input.window_at(*screen)
        if found is None:
            return None
        window_id, pid = found
        # The Stop bar moves off the point by itself (``avoid``).
        if window_id == window.window_id or pid in {window.pid, getattr(bar, "pid", 0)}:
            return None
        front = self._real_input.foreground()
        if self._session is not None and (self._owned_by(window_id, window.window_id)
                                          or (front is not None and front[0] == window_id)):
            # Maybe a dialog of the app's own that another process shows (its file picker): the app's, as in _after.
            item = next((item for item in self.windows(self._session) if item.window_id == window_id), None)
            if item is not None and self._dialog_of(item, window):
                return None
        return found

    def _app_of(self, session: _Session, pid: int) -> str:
        """An app's name by its process, for saying which window is in the way ("" when unknown)."""

        if pid == os.getpid():
            return "Row-Bot"
        return next((item.shown for item in self.windows(session) if item.pid == pid), "")

    def _check_window_at(self, session: _Session, window: Window, screen: tuple[float, float], bar: Any) -> None:
        """Real mouse input lands in the window at the point: refuse it there when that isn't the app's."""

        found = self._covering(window, screen, bar)
        if found is None:
            return
        app = self._app_of(session, found[1])
        cover = f"A {app} window" if app else "Another window"
        logger.info("Computer use: %s is over the point in %s; nothing was done", app or "another window", window.app)
        raise ComputerError(f"{cover} is over that point, in front of {window.shown}, so the mouse would land on it. "
                            "Nothing was done.",
                            code="foreground", fix=f"Take a screenshot of {window.shown} and try again; if the same "
                                                   "window is still in the way, ask the person to move it.")

    def _check_stop_shows(self, session: _Session) -> None:
        """macOS: no input on a desktop where neither the pill nor the Stop bar shows (an app in full screen has its
        own). The bar comes there by itself; this waits for it."""

        if platform.system() != "Darwin":
            return
        bar, deadline, looked = self._bar(session), self._clock() + self.STOP_START_SECONDS, False
        while bar.reach is not True:
            if bar.reach is False and not looked:
                looked, deadline = True, self._clock() + self.STOP_WAIT_SECONDS
            if self._clock() >= deadline:
                if not looked:
                    logger.warning("Computer use: the Stop bar didn't start within %g s", self.STOP_START_SECONDS)
                    raise ComputerError("Row-Bot's Stop button didn't start, so nothing was done.", code="stop",
                                        fix="Try once more. If it happens again, tell the person, and that "
                                            "restarting Row-Bot may help.")
                app = self._require_window(session).shown
                raise ComputerError(f"Row-Bot can't show its Stop button on the desktop {app} is on, so nothing was "
                                    "done there.", code="stop",
                                    fix=f'End your answer by asking the person: "Please take {app} out of full screen '
                                        'or move it to your main desktop, then tell me to carry on."')
            self._pause(0.1, "stop_bar")

    def _dialog_of(self, item: Window, window: Window) -> bool:
        """Whether *item* is a dialog of *window* that another process shows: Edge and Chrome show the file dialogs
        that way, and a Store app shows Windows' own file picker (PickerHost) so, when the picker belongs to the
        app's window or took the front from it with Row-Bot's last action. Never another app's: that one the person
        hasn't allowed."""

        if item.pid == window.pid or item.minimized or item.hosted:
            return False
        if item.app == window.app:
            return self._real_input.owner_of(item.window_id) == window.window_id
        if _key(item.process) not in _PICKER_HOSTS:
            return False
        if self._owned_by(item.window_id, window.window_id):
            return True
        if self._real_input.owner_of(item.window_id):
            return False  # Another window's picker.
        session, front = self._session, self._real_input.foreground()
        return (session is not None and session.window is not None and session.window.window_id == window.window_id
                and item.window_id not in session.seen and front is not None and front[0] == item.window_id)

    def _owned_by(self, window_id: int, owner: int) -> bool:
        """Windows: whether *owner* is the window *window_id* belongs to, through a short chain of owners."""

        for _hop in range(4):
            window_id = self._real_input.owner_of(window_id)
            if not window_id:
                return False
            if window_id == owner:
                return True
        return False

    def _waiting_dialog(self, session: _Session, window: Window) -> Window | None:
        """The dialog that keeps *window* from taking input, or took the front from it when another process shows
        it. Also one of the app's own process: Photos' "Select folder" (T21) is a window of Photos itself, which
        opened after the click's picture; Photos' window took no input meanwhile, and 30 clicks on it did nothing."""

        front = self._real_input.foreground()
        takes = self._real_input.takes_input(window.window_id)
        if takes and (front is None or front[1] in {0, window.pid} or not self._owned_by(front[0], window.window_id)):
            return None
        listed = self.windows(session)
        found = next((item for item in listed if self._dialog_of(item, window)), None)
        if found is None and not takes and platform.system() != "Darwin":  # A Mac's sheet is part of its window.
            found = self._own_dialog(window, listed, front)
        if found is None or policy.unusable_app(found.app, found.title, ours=found.pid not in self._other_instances()):
            return None
        return found

    def _check_takes_input(self, session: _Session, window: Window, shot: Shot, aim: "_Aim | None",
                           point: tuple[float, float] | None, action: str) -> None:
        """Windows: a window that takes no input (a dialog of its own waits, and Row-Bot couldn't find that dialog
        among the open windows) gets nothing: a click on it does nothing, and was said to be done 30 times (T21).
        Input still goes where it lands in another window of the app's own (the dialog, over the point), and to a
        control of a dialog read inside the window, by its id.

        macOS: the same while another window of the app is modal (Accessibility's AXModal: keys and clicks go to
        it, or nowhere). A sheet is part of its window: its controls read inside the window take clicks by id, and
        keys go to it as the window's own; only input at a point is refused, which lands behind the sheet."""

        in_dialog = aim is not None and bool(aim.token) and getattr(aim.element, "in_dialog", False)
        if platform.system() == "Darwin":
            waits = self._real_input.mac_waits_for(window.pid, window.window_id)
            if not waits or (waits == "sheet" and (point is None or in_dialog)):
                return
        elif self._real_input.takes_input(window.window_id):
            return
        elif in_dialog and (point is None or action == "type"):
            return
        elif point is not None and shot.scaling is not None:
            at = self._real_input.window_at(*shot.to_screen(*point))
            if at is not None and at[0] != window.window_id and at[1] == window.pid:
                return
        logger.info("Computer use: %s takes no input while a window of its own waits; nothing was sent", window.app)
        raise ComputerError(f"{window.shown} is waiting for another of its windows (a dialog) to be answered, so it "
                            f"takes no clicks or keys now and nothing was done in {window.shown}.",
                            code="foreground",
                            fix=f"Act in that window: use its controls by their ids if the list shows them. If it "
                                f"doesn't, ask the person to answer or close {window.shown}'s open dialog, then take "
                                "a screenshot.")

    def _own_dialog(self, window: Window, listed: list[Window], front: tuple[int, int, int] | None) -> Window | None:
        """A window of *window*'s own process that keeps it from taking input: one it owns (the last of a chain,
        a dialog's own prompt, takes input where the others don't), else the app's other window in front."""

        mine = [item for item in listed if item.pid == window.pid and item.window_id != window.window_id
                and not item.minimized]
        owned = [item for item in mine if self._owned_by(item.window_id, window.window_id)]
        if owned:
            return next((item for item in owned if self._real_input.takes_input(item.window_id)), owned[0])
        if window.hosted or front is None or front[1] != window.pid:
            return None  # A Store app's process shows other apps' windows too: only one that belongs to it.
        return next((item for item in mine if item.window_id == front[0]), None)

    def _to_waiting_dialog(self, session: _Session, window: Window) -> tuple[Window, Shot] | None:
        """When a dialog keeps *window* from taking input: that dialog and its picture, and Row-Bot's actions go to
        it from now on (what the picture and its controls are of is where input goes). None otherwise."""

        dialog = self._waiting_dialog(session, window)
        if dialog is None:
            return None
        pictured = self._capture(session, window=dialog)
        with self._lock:
            session.owner, session.dialog_of = window.window_id, window
        logger.info("Computer use: %s waits for its dialog; the picture and the next actions are the dialog's",
                    window.shown)
        return dialog, pictured

    def _behind_tooltip(self, session: _Session, window: Window, shot: Shot) -> Window | None:
        """Windows: the app's own window when the one Row-Bot works in is a tooltip of it (a popup whose picture has
        nothing to act on, or a tiny one that has closed since), else None."""

        if platform.system() == "Darwin" or shot.window.window_id != window.window_id:
            return None
        popup = self._real_input.is_popup(window.window_id)  # False once it has closed.
        if not (popup or max(window.bounds[2:]) < _TOOLTIP_SIDE) or not _only_words(shot):
            return None
        listed = self.windows(session)
        if not popup and any(item.window_id == window.window_id for item in listed):
            return None
        owner = self._real_input.owner_of(window.window_id) or session.owner
        left = [item for item in listed if item.pid == window.pid and item.window_id != window.window_id
                and not item.minimized and not self._real_input.is_popup(item.window_id)]
        return next((item for item in left if item.window_id == owner), left[0] if left else None)

    def _after(self, session: _Session, window: Window) -> tuple[str, Shot | None]:
        """After an action: what changed among the app's windows, and the picture of the one to use next.

        On Windows a menu, a submenu or a Save As dialog is a window of its own (K3, R24): when one opens, the
        picture is of it and later actions go to it. A window that closed after the action (Save, Close) is
        what the action did, not an error: Row-Bot goes on with the app's front window, or says none is open.
        A Store or Python app's windows share one process with other apps, so there only the window itself
        counts. A window of another app that opened meanwhile is named, never pictured in its place (F2).
        """

        listed = self.windows(session)
        others = self._others_opened(session, window, listed)
        same = [item for item in listed if item.pid == window.pid and not item.minimized
                and (not window.hosted or item.window_id == window.window_id) or self._dialog_of(item, window)]
        new = [item for item in same if item.window_id not in session.seen]
        tooltips: list[int] = []
        for target in new:
            reason = policy.unusable_app(target.app, target.title, ours=target.pid not in self._other_instances())
            if reason:
                with self._lock:
                    session.window = session.shot = None
                    self._revision += 1
                raise ComputerError(reason, code="not_allowed")
            popup = target.pid == window.pid and self._real_input.is_popup(target.window_id)
            shot = self._capture(session, window=target, listed=listed, popup=popup)
            if popup and _only_words(shot):
                # A tooltip (Paint's "Edit colours" shows one): never the window the next actions go to.
                logger.info("Computer use: a popup with nothing to act on opened in %s; not followed", window.shown)
                with self._lock:
                    session.seen |= {target.window_id}
                tooltips.append(target.window_id)
                continue
            dialog = target.pid != window.pid  # A dialog of the app's that another process shows.
            if dialog:
                with self._lock:
                    session.owner, session.dialog_of = window.window_id, window  # What is left once it closes.
            return (f' A new {(window if dialog else target).shown} window opened: "{_title_of(target)[:60]}". The '
                    "picture is of it, and your next actions go to it." + others), shot
        if tooltips and any(item.window_id == window.window_id for item in listed):
            # Its window isn't read right after a tooltip: Paint froze for good both times that was done, 1.3 s and
            # 5.5 s after the click (18 Dec). The model looks when it needs to.
            return (f" Take a screenshot to see what that did in {window.shown}; your next actions still go to it."
                    + others), None
        if any(item.window_id == window.window_id for item in listed):
            before = session.shot
            shot = self._capture(session, window=window, listed=listed)
            menu = menu_change(before, shot)
            if menu:
                logger.info("Computer use: a menu inside the window %s in %s (%d items listed first)",
                            "closed" if not shot.opened else "opened", window.shown, len(shot.opened))
            return menu + others, shot
        closed = f' The "{_title_of(window)[:60]}" window closed'
        # A file dialog of Edge's, or Windows' file picker, has a process of its own: what's left is the window it
        # belonged to.
        same = same or [item for item in listed if item.window_id == session.owner
                        and (item.app == window.app or _key(window.process) in _PICKER_HOSTS)]
        for left in (item for item in same if item.window_id not in tooltips):
            popup = self._real_input.is_popup(left.window_id)
            shot = self._capture(session, window=left, listed=listed, popup=popup)
            if not (popup and _only_words(shot)):  # Never a tooltip that is all that's left in front of the app.
                return f'{closed}; this is "{_title_of(left)[:60]}" now.{others}', shot
        with self._lock:
            session.window = session.shot = None
            self._revision += 1
        return f"{closed}; no {window.shown} window is open now.{others}", None

    def _others_opened(self, session: _Session, window: Window, listed: list[Window], *, in_front: bool = False) -> str:
        """Windows: a window of another app that opened since the last picture, in words ("" for none). Windows'
        "Pick an app" opens so after a double click on a file no app is set to open (T3): the model never knew,
        and its input went in behind it. Named, so the model can choose it; it isn't pictured in the app's place.
        *in_front*: only the window in front (a screenshot's look). Also one in front that Cua doesn't list,
        by Windows' own title and program (F9's "Pick an app" after "Choose another app"); each is named once."""

        if platform.system() == "Darwin":
            return ""
        front = self._real_input.foreground()
        program = self._real_input.process_name(front[1]) if front is not None and front[1] else ""
        for item in listed:
            if (item.window_id not in session.seen and item.window_id not in session.told
                    and item.pid != window.pid and self._stands_in_for_front(item, front, listed, program)):
                # Cua lists only a hidden, minimized window of the program whose own window is in front ("Pick an
                # app"): choosing it would picture that, not the dialog, so it is named as one Row-Bot can't use.
                named = self._unlisted_front(session, front) or _named_window(item)
                logger.info("Computer use: %s's window Cua doesn't list came in front of %s", item.shown, window.shown)
                with self._lock:
                    session.told |= {item.window_id, front[0]}
                    session.blocker = (front[0], named)
                return (f" A new window opened in front: {named}. Row-Bot can't use it, and your next actions still "
                        f"go to {window.shown}; if it is in the way, ask the person to answer or close it.")
            if (item.window_id in session.seen or item.window_id in session.told or item.pid == window.pid
                    or (in_front and (front is None or front[0] != item.window_id)) or self._dialog_of(item, window)
                    or policy.unusable_app(item.app, item.title, ours=item.pid not in self._other_instances())):
                continue
            where = (" in front" if front is not None and front[0] == item.window_id
                     else " minimized" if item.minimized else "")
            logger.info("Computer use: a %s window opened%s after the action in %s", item.shown, where, window.shown)
            with self._lock:
                session.told |= {item.window_id}
            return (f" A new window opened{where}: {_named_window(item)}. Your next actions still go to "
                    f'{window.shown}; to use it, call screenshot with app="{item.shown}".')
        if (front is None or front[0] in session.told or front[1] in {0, window.pid}
                or any(item.window_id == front[0] for item in listed) or self._owned_by(front[0], window.window_id)):
            return ""
        named = self._unlisted_front(session, front)
        if not named:  # Row-Bot's own, or the shell's: nothing to tell.
            return ""
        logger.info("Computer use: a window Cua doesn't list came in front of %s", window.shown)
        with self._lock:
            session.told |= {front[0]}
            session.blocker = (front[0], named)
        # One with no title anywhere yet ("Pick an app" stays untitled while it is in front, 23 Dec) is still named
        # by its program: a look that said nothing left the model acting on the window behind it.
        came = (f"A new window opened in front: {named}" if named.startswith('"')
                else f"{named} with no title came in front")
        return (f" {came}. Row-Bot can't use it, and your next actions still go to {window.shown}; if it is in the "
                "way, ask the person to answer or close it.")

    @staticmethod
    def _stands_in_for_front(item: Window, front: tuple[int, int, int] | None, listed: list[Window],
                             program: str) -> bool:
        """Whether *item* is a minimized window Cua lists for the program whose unlisted window is in front: the same
        process, or another of the same program (Windows' "Pick an app" dialog came in front in another OpenWith
        process than the one whose hidden window Cua lists, 23 Dec)."""

        same = item.pid == front[1] if front is not None else False
        if not same and _key(program) and _key(program) not in _SHELL_PROCESSES | _FRAME_HOSTS | _PICKER_HOSTS | {
                "explorer"}:  # A program that shows many apps' windows is never matched by its name.
            same = _key(item.process) == _key(program)
        return (front is not None and item.minimized and same and item.window_id != front[0]
                and not any(other.window_id == front[0] for other in listed))

    def _in_front_now(self, session: _Session) -> str:
        """The window in front, as the model knows it ('"Pick an app" (OpenWith)', 'File Explorer "folder"'), or ""
        when Windows doesn't say (``_front_named``)."""

        return self._front_named(session)[0]

    def _front_named(self, session: _Session) -> tuple[str, bool]:
        """The window in front, as the model knows it, and whether it is one Cua doesn't list, named by Windows' own
        title and program (F9): Row-Bot can't choose it. ("", False) when Windows doesn't say, or for the shell's
        own or Row-Bot's own other windows. A window of another app named here isn't named again as a new one."""

        front = self._real_input.foreground() if platform.system() != "Darwin" else None
        if front is None:
            return "", False
        if front[1] == os.getpid():
            return "Row-Bot", False
        item = next((item for item in self.windows(session) if item.window_id == front[0]), None)
        named = _named_window(item) if item is not None else self._unlisted_front(session, front)
        if named:
            with self._lock:
                session.told |= {front[0]}
                if item is None:  # Row-Bot can't use it: counted while it stays in front (``still_blocked``).
                    session.blocker = (front[0], named)
        return named, bool(named) and item is None

    def _unlisted_front(self, session: _Session, front: tuple[int, int, int]) -> str:
        """Windows: the window in front that Cua doesn't list, by its own title and its process's program
        ('"Pick an app" (OpenWith)', or 'A window of OpenWith' when it has no title); "" for Row-Bot's own, the
        shell's (the taskbar, Start), or when Windows says neither."""

        if front[1] == os.getpid() or (session.bar is not None and front[1] == session.bar.pid) or (
                self._row_bot_in_front(front)):
            return ""
        title = " ".join(self._real_input.window_title(front[0]).split())[:60]
        process = self._real_input.process_name(front[1])
        if not title:  # Windows' root window of "Pick an app" has no title; the program's own window does: the one
            # Cua lists for it (a hidden, minimized "Pick an app", maybe in another of its processes), else the first
            # visible one Windows gives.
            listed = self.windows(session)
            own = next((item.title for item in listed
                        if item.title and (item.pid == front[1] or self._stands_in_for_front(item, front, listed,
                                                                                               process))), "")
            title = " ".join((own or self._real_input.titled_window_of(front[1])).split())[:60]
        if title.casefold() in _SHELL_TITLES or _key(process) in _SHELL_PROCESSES:
            return ""
        program = re.sub(r"\.(?:exe|app)$", "", process, flags=re.IGNORECASE)[:60]
        if not title:
            return f"A window of {program}" if program else ""
        return f'"{title}" ({program})' if program and _key(program) != _key(title) else f'"{title}"'

    def show(self, shape: str, *, x: float | None = None, y: float | None = None, to_x: float | None = None,
             to_y: float | None = None, text: str = "") -> tuple[str, Shot | None]:
        """Teach mode: mark a place in the chosen window on Buddy's stage for the person. No input is sent:
        the person does the step themselves, and may be using the computer meanwhile. The window was asked for
        first, as for any use.

        The mark goes where the control is now, if the window moved or scrolled since the model's picture. When
        it isn't there any more, nothing is marked and a fresh picture comes back.
        """

        session = self._current()
        window = self._require_window(session)
        shot = session.shot
        if shot is None:
            raise ComputerError("Take a screenshot first.", code="input", fix="Call screenshot.")
        shape = str(shape or "circle").strip().casefold()
        if shape not in SHOW_SHAPES:
            raise ComputerError(f'"{shape}" isn\'t a mark.', code="input", fix=f"Use one of: {', '.join(SHOW_SHAPES)}.")
        if shape == "clear":
            self._forget_marks()
            self._publish(presence.clear())
            return "Cleared the marks.", None
        point = self._point(shot, x, y)
        end = self._point(shot, to_x, to_y) if shape == "arrow" or (to_x is not None and to_y is not None) else None
        words = " ".join(str(text or "").split())[:40]
        mark = _Mark(shot, shape, point, end, words)
        with self._acting:
            self._front(session, window, strict=False)  # Behind another window, the mark would be on that one.
            now = self._capture(session, keep=False)
            drawn = mark.on(now)
            if drawn is None:
                return (f"{window.shown} changed since your last picture and that place isn't where it was, so "
                        "nothing was marked. This is the window now: mark it from this picture."), self._capture(session)
            event, place, target = drawn
            view = self._real_input.window_in_view(window.window_id, window.pid, [place])
        if view is not None and (view.box is None or view.covered_by is not None):
            raise ComputerError(f"{_in_the_way(window, view)}, so nothing was marked.", code="foreground",
                                fix=f"Ask the person to bring {window.shown} to the front, then show it again.")
        self._show(session, f"Showing you in {window.shown}")
        self._publish(event)
        self._keep_mark(session, mark, place, view)
        named = f' "{target.label[:60]}"' if target is not None and target.label else ""
        return (f"Showed the person{named} with a {shape}{f' ({words})' if words else ''}. Nothing was clicked: "
                "they do the step; take a screenshot to see what they did."), None

    # ── Teach mode's marks, once drawn ───────────────────────────────────────

    def _keep_mark(self, session: _Session, mark: _Mark, place: tuple[float, float],
                   view: display.InView | None) -> None:
        """Remember a mark just drawn: it goes when its window changes, and "Show again" draws it afresh."""

        with self._lock:
            taught = self._taught
            if (taught is not None and not taught.lapsed and taught.window.window_id == session.window.window_id
                    and view is not None and _same_box(taught.box, view.box)):
                taught.marks = [*taught.marks, mark][-presence.MARKS:]
                taught.places = [*taught.places, place][-presence.MARKS:]
                return
            if taught is not None:
                taught.over.set()
            taught = self._taught = _Taught(session.thread_id, session.window, [mark], [place],
                                            view.box if view is not None else None)
        self._spawn(lambda: self._watch_marks(taught))

    def _forget_marks(self) -> None:
        with self._lock:
            taught, self._taught = self._taught, None
        if taught is not None:
            taught.over.set()

    def _watch_marks(self, taught: _Taught) -> None:
        """Take the marks away as soon as their window moves, changes size, closes or is covered: they would point
        at the wrong place. Once the run has ended, they and the window are forgotten after a while."""

        while not taught.over.is_set():
            if taught.ended is not None and self._clock() - taught.ended > self.MARKS_KEPT_SECONDS:
                with self._lock:
                    if self._taught is taught:
                        self._taught = None
                return
            if taught.box is not None and not taught.lapsed and not taught.again:
                view = self._real_input.window_in_view(taught.window.window_id, taught.window.pid, taught.places)
                if view is not None and (view.covered_by is not None or not _same_box(taught.box, view.box)):
                    with self._lock:
                        if self._taught is taught and not taught.again:
                            taught.lapsed = True
                            self._publish(presence.lapse())
            taught.over.wait(self.MARKS_LOOK_SECONDS)

    def show_again(self, thread_id: str) -> bool:
        """"Show again" on the stage, once the run is over: bring the window forward and draw the marks where their
        controls are now, or say in one line why not. No input is sent. Whether they were drawn."""

        with self._lock:
            taught = self._taught
            if self._session is not None or taught is None or taught.thread_id != thread_id or taught.again:
                return False
            taught.again = True
            self._cancel.clear()
        window = taught.window
        session = _Session(thread_id, "", window=window, apart=True)
        drawn: list[tuple[dict[str, Any], tuple[float, float], Any]] = []
        why = ""
        view: display.InView | None = None
        try:
            with self._acting:
                self._front(session, window, strict=False)
                now = self._capture(session, keep=False)
                found = [mark.on(now) for mark in taught.marks]
                if None in found:
                    why = f"{window.shown} has changed, so the marks don't fit it any more"
                else:
                    drawn = [item for item in found if item is not None]
                    view = self._real_input.window_in_view(window.window_id, window.pid, [item[1] for item in drawn])
                    if view is not None and (view.box is None or view.covered_by is not None):
                        why = _in_the_way(window, view)
        except ComputerError as error:
            why = {"no_window": f"The {window.shown} window is closed",
                   "space": f"{window.shown} is on another desktop"}.get(
                       error.code, f"Row-Bot couldn't bring {window.shown} to the front")
        except concurrent.futures.CancelledError:
            return False  # A new run began, or Row-Bot is closing.
        finally:
            taught.again = False
            if session.client is not None:
                session.client.close(graceful=False)
        with self._lock:
            if self._session is not None or self._taught is not taught:
                return False
            taught.ended = self._clock()
            if why:
                taught.lapsed = True
                self._publish(presence.lapse(f"{why}."))
                return False
            taught.places, taught.box = [item[1] for item in drawn], view.box if view is not None else None
            taught.lapsed = False
            for event in (presence.clear(), *(item[0] for item in drawn), presence.replay()):
                self._publish(event)
        return True

    def _check_pointer(self, window: Window, shot: Shot, point: tuple[float, float], arguments: dict[str, Any],
                       response: CuaResponse) -> None:
        """A click went where it aimed (Windows): Cua clicked at the screen point the model's point is.

        Cua maps the point itself; a click that landed elsewhere must not read as done. Cua 0.64 puts the pointer
        back where it was after a click, so the pointer can't tell: the point Cua says it clicked at can.
        """

        aimed = shot.to_screen(*point)
        clicked = _clicked_at(response)
        if logger.isEnabledFor(logging.DEBUG):
            facts = self._window_display(window.window_id)
            logger.debug("Click in %s: model %s → screen (%.1f, %.1f) → Cua (%s, %s); Cua clicked at %s; Cua: %s; %s",
                         window.app, point, *aimed, arguments.get("x"), arguments.get("y"), clicked,
                         response.text[:160], facts.words() if facts else "no display facts")
        if clicked is None or math.dist(clicked, aimed) <= _POINTER_SLACK:
            return
        raise ComputerError(
            f"Cua Driver clicked at {round(clicked[0])},{round(clicked[1])} on the screen, not at the point Row-Bot "
            f"aimed at in {window.shown} ({round(aimed[0])},{round(aimed[1])}), so the click may have landed "
            "somewhere else.", code="driver", fix="Take a screenshot to see what happened before going on.")

    @staticmethod
    def _point(shot: Shot, x: float | None, y: float | None) -> tuple[float, float]:
        if x is None or y is None:
            raise ComputerError("This action needs x and y.", code="input",
                                fix=f"Use a point in the latest screenshot ({shot.size[0]}×{shot.size[1]}).")
        if not shot.contains(float(x), float(y)):
            raise ComputerError(f"{x},{y} is outside the screenshot ({shot.size[0]}×{shot.size[1]}).", code="input",
                                fix="Use x and y from the latest screenshot.")
        return float(x), float(y)

    # ── What the chat shows ──────────────────────────────────────────────────

    def status_snapshot(self) -> dict[str, Any]:
        with self._lock:
            session = self._session
            window = session.window if session and not session.asking else None
            using = session is not None and session.state != "aside"
            return {
                "engine": "computer",
                # Set aside, the session isn't using the computer: the chat shows it as it does after the turn.
                "active": using,
                "holds": session is not None,
                "thread_id": session.thread_id if session else "",
                "generation_id": session.generation_id if session else "",
                "state": session.state if using else "ready",
                "app": session.asking if session and session.asking else window.shown if window else "",
                "window": _title_of(window)[:200] if window else "",
                "doing": session.doing if session else "",
                "has_thumbnail": bool(session and session.live and not session.asking),
                "revision": self._revision,
            }

    def ephemeral_picture(self) -> tuple[bytes, str, int] | None:
        """The latest small picture of the window (memory only): a ring marks where an action waits for an OK.

        Hidden while the person has the computer (a pause, or a step Row-Bot asked them to do). While
        nothing else is going on, the picture is taken again every ``LIVE_PICTURE_SECONDS``.
        """

        with self._lock:
            session = self._session
            if session is None or session.state in {"paused", "waiting_person"} or session.live is None or session.asking:
                return None
            if session.state == "waiting_approval" and session.mark is not None and session.shot is not None:
                return session.shot.thumbnail(session.mark), "image/jpeg", self._revision
            stale = self._clock() - session.live[1] >= self.LIVE_PICTURE_SECONDS and session.state == "working"
        if stale and self._acting.acquire(blocking=False):
            try:
                self._capture(session, controls=False)
            except Exception:
                logger.debug("The live picture wasn't taken", exc_info=True)
            finally:
                self._acting.release()
        with self._lock:
            live = session.live
            return (live[0], "image/jpeg", self._revision) if live and self._session is session else None

    def note_problem(self, thread_id: str, error: ComputerError | None, generation_id: str = "") -> None:
        """What kept computer use from starting in a chat's turn (None: it worked), for its step to show."""

        with self._lock:
            if error is None:
                self._problems.pop(thread_id, None)
            else:
                self._problems.pop(thread_id, None)  # The latest problem goes last.
                self._problems[thread_id] = (error, generation_id)
            self._revision += 1

    def problem(self, thread_id: str) -> tuple[ComputerError, str] | None:
        """The chat's last problem and the turn that hit it."""

        with self._lock:
            return self._problems.get(thread_id)

    def waiting_for_setup(self) -> str:
        """The chat whose computer use most recently stopped at setup ("" for none)."""

        with self._lock:
            waiting = [thread for thread, (error, _turn) in self._problems.items() if error.code.startswith("setup")]
            return waiting[-1] if waiting else ""


def _spawn(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True, name="row-bot-computer-pause").start()


def _title_of(window: Window) -> str:
    """A window's title without the app's name it ends with ("Inbox - Microsoft Edge" → "Inbox")."""

    for name in (window.shown, window.app):
        for dash in (" - ", " – ", " — "):
            if window.title.endswith(dash + name):
                return window.title[: -len(dash + name)]
    return window.title


def _named_window(window: Window) -> str:
    """A window as the model knows it: 'File Explorer "folder"', or '"Pick an app" (OpenWith)' when its title is
    the app's name, with the program that shows it."""

    title = _title_of(window)[:60]
    if title and _key(title) != _key(window.shown):
        return f'{window.shown} "{title}"'
    program = re.sub(r"\.(?:exe|app)$", "", window.process, flags=re.IGNORECASE)
    shown = f'"{window.shown}"'
    return f"{shown} ({program})" if program and not window.hosted and _key(program) != _key(window.shown) else shown


class _KeptBehind(Exception):
    """Windows didn't let Cua bring the window to the front for input."""


class _NoValue(Exception):
    """Cua couldn't set the field's value: it takes only keys."""


@dataclass(frozen=True)
class _Aim:
    """The control an id names (S2): where its middle is in the picture (None outside it) and Cua's handle."""

    index: int
    element: Any
    control: policy.Control
    centre: tuple[int, int] | None
    token: dict[str, Any]


@dataclass(frozen=True)
class _Ids:
    """Where the model's ids came from: a picture and the find after it."""

    shot: Shot | None
    found: "_Found | None"


@dataclass(frozen=True)
class _Found:
    """What a find in a window answered with (S2)."""

    window_id: int
    revision: int | None
    elements: tuple[Any, ...]


_TYPED_IN_ROLES = frozenset({"edit", "textfield", "textbox", "textarea", "searchfield", "document"})


def _fixed_dropdown(shot: Shot, label: str) -> CuaElement | None:
    """The dropdown named *label* in *shot* when no one can type in it: no field of its own lies in its box (Word's
    "Font" has one; Excel's "Sort by" doesn't). None when it isn't there, or takes typing like a field (a search box)."""

    name = " ".join(label.split()).casefold()
    found = next((element for element in shot.elements if policy.role_of(element.role) == "combobox"
                  and " ".join(element.label.split()).casefold() == name), None)
    if found is None:
        return None
    left, top, width, height = found.bounds
    for element in shot.elements:
        if policy.role_of(element.role) in _TYPED_IN_ROLES:
            x, y = element.bounds[0] + element.bounds[2] / 2, element.bounds[1] + element.bounds[3] / 2
            if left <= x < left + width and top <= y < top + height:
                return None
    return found


def _items(shot: Shot, most: int = 16) -> str:
    """A menu's items for the model: ``[3] "PNG picture", [4] "JPEG picture"``, the ones a click acts on."""

    from row_bot.computer_use.screen import role_words

    rows = [f'[{element.index}] "{" ".join(element.label.split())[:60].replace(chr(34), chr(39))}"'
            for element in shot.elements
            if element.label and element.enabled is not False and role_words(element.role) != "control"]
    return ", ".join(rows[:most]) + (f", and {len(rows) - most} more" if len(rows) > most else "")


def _revision_of(structured: dict[str, Any]) -> int | None:
    try:
        return int(structured["ui_tree_revision"])
    except (KeyError, TypeError, ValueError):
        return None


def _background_refused(response: CuaResponse) -> bool:
    """Cua can't deliver this input behind the window in front, and sent nothing."""

    return response.error_code == "background_unavailable" or "background_unavailable" in response.text


def _refused_foreground(response: CuaResponse) -> bool:
    """Windows kept another window in front (a locked screen, or the focus held elsewhere)."""

    return response.error_code == "foreground_unavailable" or "foreground_unavailable" in response.text


def _same_box(one: tuple[float, ...] | None, other: tuple[float, ...] | None) -> bool:
    return one is not None and other is not None and all(abs(a - b) <= 1 for a, b in zip(one, other))


def _in_the_way(window: Window, view: display.InView) -> str:
    """Why a mark on *window* would be on something else, as the start of a sentence."""

    if view.box is None:
        return f"The {window.shown} window isn't on this desktop"
    cover = f"A {view.covered_by}" if view.covered_by else "Another"
    return f"{cover} window is over that place, in front of {window.shown}"


# Cua's answer to real input: "Sent click via SendInput to pid 1234 at (274,302) (delivery_mode:foreground)".
_CLICKED_AT = re.compile(r"\bat \((-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)\)")


def _clicked_at(response: CuaResponse) -> tuple[float, float] | None:
    """The screen point Cua says its click went to, or None when its answer names none."""

    found = _CLICKED_AT.search(response.text or "")
    return (float(found.group(1)), float(found.group(2))) if found else None


def _picks_an_item(modifiers: tuple[str, ...], key: str) -> bool:
    """Whether a key picks a menu's item: Enter and Space pick the highlighted one, a letter the item it is the
    access key of (with Shift or Alt too)."""

    return (key in {"return", "space"} and not modifiers) or (len(key) == 1 and set(modifiers) <= {"shift", "alt"})


def _clicked_anyway(response: CuaResponse) -> bool:
    """Cua clicked, then found another window in front than it wanted: a submenu the click opened (Paint's File,
    Save as). Every other refusal comes before any input."""

    return response.is_error and "after the click" in response.text and _refused_foreground(response)


def _no_foreground(window: Window, front: str = "", unlisted: bool = False) -> ComputerError:
    """Nothing was done: the window couldn't come to the front. *front*: the window in front, as the model knows it;
    *unlisted*: it is one Cua doesn't list, which the model can't choose (F9's "Pick an app")."""

    # Named only where it is that system's doing; never "Windows" on a Mac.
    said = (f"Windows didn't let Row-Bot bring {window.shown} to the front" if platform.system() == "Windows"
            else f"Row-Bot couldn't bring {window.shown} to the front")
    fix = (f"Row-Bot can't use that window: ask the person to answer or close it, or to click {window.shown} once, "
           "then try again." if front and unlisted else
           f"Row-Bot needs {window.shown} in front: ask the person to click its window once, or to leave the keyboard "
           "for a moment, then try again. If the screen is locked, unlock it.")
    return ComputerError(f"{said}, so nothing was done." + (f" {front} is in front." if front else ""),
                         code="foreground", fix=fix)


# Cua's words when a newer (XAML) app offers no such shortcut to press for it; nothing was sent then.
_NO_SHORTCUT = "acceleratorkey"


# How much of a web address a card shows before "…" (the reviewer's request carries all of it).
_SHOWN_ADDRESS = 300


def web_address(url: str) -> str:
    """*url* when it is a plain web address (http or https, a host, no name or password in it), else a
    ``ComputerError`` before any input: file:, javascript:, data:, ms-settings: and other apps' schemes, and
    UNC paths, never open."""

    text = str(url or "").strip()
    parts = urllib.parse.urlsplit(text)
    if (not text or len(text) > 2048 or any(character <= " " or character == "\\" for character in text)
            or parts.scheme.casefold() not in {"http", "https"} or not parts.hostname):
        raise ComputerError("open_url opens only web addresses that start with http:// or https://.", code="input",
                            fix='For example url="https://example.com/page".')
    if "@" in parts.netloc:
        raise ComputerError("That address has a name or password in it, so Row-Bot won't open it.",
                            code="not_allowed", fix="Use the address without the part before @.")
    return text


# The Settings pages settings_page opens, by the names people use: Windows' ms-settings: page and the Mac's
# System Settings pane. Only these: the model names a page, never an address.
_SETTINGS_PAGES: dict[str, tuple[str, str]] = {
    "display": ("display", "com.apple.Displays-Settings.extension"),
    "sound": ("sound", "com.apple.Sound-Settings.extension"),
    "bluetooth": ("bluetooth", "com.apple.BluetoothSettings"),
    "wifi": ("network-wifi", "com.apple.wifi-settings-extension"),
    "network": ("network", "com.apple.Network-Settings.extension"),
    "notifications": ("notifications", "com.apple.Notifications-Settings.extension"),
    "focus": ("quiethours", "com.apple.Focus-Settings.extension"),
    "battery": ("batterysaver", "com.apple.Battery-Settings.extension"),
    "date and time": ("dateandtime", "com.apple.Date-Time-Settings.extension"),
    "language and region": ("regionlanguage", "com.apple.Localization-Settings.extension"),
    "keyboard": ("typing", "com.apple.Keyboard-Settings.extension"),
    "mouse": ("mousetouchpad", "com.apple.Mouse-Settings.extension"),
    "printers": ("printers", "com.apple.Print-Scan-Settings.extension"),
    "default apps": ("defaultapps", "com.apple.Desktop-Settings.extension"),
    "storage": ("storagesense", "com.apple.settings.Storage"),
    "accessibility": ("easeofaccess", "com.apple.Accessibility-Settings.extension"),
    "wallpaper": ("personalization-background", "com.apple.Wallpaper-Settings.extension"),
    "updates": ("windowsupdate", "com.apple.Software-Update-Settings.extension"),
}
_SETTINGS_SAID = {"wi-fi": "wifi", "wireless": "wifi", "do not disturb": "focus", "power": "battery",
                  "date": "date and time", "time": "date and time", "language": "language and region",
                  "region": "language and region", "trackpad": "mouse", "touchpad": "mouse", "printer": "printers",
                  "background": "wallpaper", "update": "updates", "software update": "updates",
                  "windows update": "updates", "displays": "display", "screen": "display"}


def settings_address(page: str, *, mac: bool) -> str:
    """The address that opens Settings at *page* (one of Row-Bot's own list), or a ``ComputerError`` naming them."""

    said = " ".join(str(page or "").casefold().replace("&", "and").split())
    found = _SETTINGS_PAGES.get(_SETTINGS_SAID.get(said, said))
    if found is None:
        raise ComputerError(f'"{page}" isn\'t a Settings page Row-Bot opens.', code="input",
                            fix=f"Use one of: {', '.join(_SETTINGS_PAGES)}; or open_app Settings and look.")
    return f"x-apple.systempreferences:{found[1]}" if mac else f"ms-settings:{found[0]}"


def _menu_items(menu: str) -> tuple[str, ...]:
    """A menu path such as "File > Export > PDF" as its items, or a ``ComputerError`` before any input: the Mac's
    Apple menu (Shut Down, Log Out, Force Quit) is never used."""

    items = tuple(" ".join(item.split()) for item in str(menu or "").split(">"))
    if not str(menu or "").strip() or not all(items) or len(items) > 8 or any(len(item) > 100 for item in items):
        raise ComputerError("menu needs the menu's items in order, from the menu bar.", code="input",
                            fix='For example path="File > Export > PDF".')
    if items[0].casefold() in {"apple", "\uf8ff"}:
        raise ComputerError("Row-Bot doesn't use the Apple menu (Shut Down, Log Out, Force Quit).",
                            code="not_allowed", fix="Ask the person to do that themselves.")
    return items


def _closes_a_window(modifiers: tuple[str, ...], key: str) -> bool:
    """Alt+F4, Ctrl+W and Ctrl+F4: keys that close whatever window or document is in front."""

    return (set(modifiers) == {"alt"} and key == "f4") or (set(modifiers) == {"ctrl"} and key in {"w", "f4"})


_EDGES = {"down": "bottom", "up": "top", "left": "left edge", "right": "right edge"}


def _stood_still(direction: str, point: tuple[float, float] | None) -> str:
    """What a scroll that moved nothing says (S19): the picture and the controls just as before. A list that swaps
    its items in place changes its controls, so it counts as moved."""

    edge = _EDGES.get(direction, "end")
    if point is None:
        return (f"The view didn't move: it may already be at the {edge}, or the scroll went to another part of "
                "the window. Give x and y on the list or page to scroll.")
    return (f"The view didn't move: it may already be at the {edge}, or nothing at {round(point[0])},"
            f"{round(point[1])} scrolls. Aim at the list or page itself, or use keys such as Page Down or End.")


def _scroll(value: str) -> tuple[str, int]:
    parts = str(value or "down").strip().casefold().split()
    direction = parts[0] if parts and parts[0] in {"up", "down", "left", "right"} else ""
    if not direction or len(parts) > 2:
        raise ComputerError(f'"{value}" isn\'t a scroll.', code="input", fix='Use "down", "up 3", "left" or "right".')
    try:
        amount = int(parts[1]) if len(parts) == 2 else 5
    except ValueError:
        raise ComputerError(f'"{value}" isn\'t a scroll.', code="input", fix='Use "down", "up 3", "left" or "right".') from None
    return direction, max(1, min(amount, 30))


def _take_screen() -> Any:
    from row_bot.computer_use import screen_lock

    return screen_lock.take()


_SERVICE: ComputerUseService | None = None
_SERVICE_LOCK = threading.Lock()


def get_computer_use_service() -> ComputerUseService:
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None:
            _SERVICE = ComputerUseService()
        return _SERVICE


def person_step(thread_id: str, step: str | None, *, answered: bool = True) -> None:
    """Row-Bot asked the person something in this chat (*step*, its chip), or the question is over (None): a
    computer use session there waits for them meanwhile, then goes on, from a fresh picture when they
    *answered*."""

    service = _SERVICE
    if service is None:
        return
    if step is None:
        service.person_answered(thread_id, answered=answered)
    else:
        service.waiting_for_person(thread_id, step)


def shutdown_computer_use() -> None:
    if _SERVICE is not None:
        _SERVICE.stop()
