"""The Stop bar on screen while Row-Bot uses the computer, and the person's own input.

While a computer use session runs, a slim always-on-top bar says "Row-Bot is
using Microsoft Edge" with Stop (Esc). Esc or Stop ends the run at once. When
the person moves the mouse, clicks, scrolls or types, Row-Bot pauses ("Paused
while you use the computer") and goes on by itself once they stop.

The bar runs in a small helper process (``python -m
row_bot.computer_use.control_bar``) so its window and the input watch never
run inside the server, and Tk keeps the main thread it needs on macOS. The
server talks to it over stdin and stdout, one JSON object per line:

- to the helper: ``{"words": "...", "near": [x, y, w, h]}``, ``{"avoid": [x, y]}``,
  ``{"busy": true}`` (Row-Bot's own input is under way), ``{"bar": false}`` (Buddy's pill shows
  instead: the bar hides while Esc and the person's input are still watched), ``{"copies": false}`` (the bar leaves
  copies of the screen for a moment: ``captures``), ``{"quit": true}``;
- from the helper: ``{"event": "ready"}``, ``{"event": "stop", "by": "esc" | "button"}``,
  ``{"event": "input", "kind": "mouse" | "key"}``, ``{"event": "reach", "stop": true}`` (macOS: whether the
  pill or the bar shows on the desktop in view; the bar comes by itself where the pill doesn't show).

Windows: low-level mouse and keyboard hooks see every event with the flag
Windows sets on injected input, so Row-Bot's own input (Cua Driver's) is told
apart from the person's exactly. macOS: the HID system's idle time and key
state are polled (``HidPoll``), and input while Row-Bot's own action is under
way is not counted.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Iterable

from row_bot.computer_use.captures import OutOfCaptures

logger = logging.getLogger(__name__)

# Mouse travel (pixels, summed) before it counts as the person's: a nudged desk isn't.
MOVE_THRESHOLD = 12
# The helper reports the person's input at most this often.
REPORT_INTERVAL = 0.25
ESC_VK = 0x1B
LLMHF_INJECTED = 0x01
LLKHF_INJECTED = 0x10
WM_KEYDOWN, WM_SYSKEYDOWN = 0x0100, 0x0104
WM_MOUSEMOVE = 0x0200
_MOUSE_BUTTONS = frozenset({0x0201, 0x0204, 0x0207, 0x020B, 0x020A, 0x020E})  # downs and wheels


class InputWatch:
    """Tells the person's own mouse and keyboard from Row-Bot's (pure: the OS glue feeds it)."""

    def __init__(self, emit: Callable[[dict[str, Any]], None], clock: Callable[[], float] = time.monotonic,
                 on_pill: Callable[[int, int], bool] | None = None) -> None:
        self._emit = emit
        self._clock = clock
        # Whether a point is on Buddy's pill: going to its Stop (or Deny, Approve) isn't taking over.
        self._on_pill = on_pill
        self._last: tuple[int, int] | None = None
        self._travel = 0
        self._reported = -1e9
        self.busy = False

    def activity(self, kind: str = "mouse") -> None:
        """The person used the mouse or keyboard (reported at most every ``REPORT_INTERVAL``)."""

        now = self._clock()
        if now - self._reported >= REPORT_INTERVAL:
            self._reported = now
            self._emit({"event": "input", "kind": kind})

    def mouse(self, message: int, x: int, y: int, injected: bool) -> None:
        if injected:
            self._last = None  # Row-Bot moved the pointer: measure the person's travel from where it is now.
            return
        if self._on_pill is not None and self._on_pill(x, y):
            self._last, self._travel = (x, y), 0
            return
        if message == WM_MOUSEMOVE:
            if self._last is not None:
                self._travel += abs(x - self._last[0]) + abs(y - self._last[1])
            self._last = (x, y)
            if self._travel < MOVE_THRESHOLD:
                return
            self._travel = 0
        elif message not in _MOUSE_BUTTONS:
            return
        self.activity("mouse")

    def key(self, message: int, vk: int, injected: bool) -> None:
        if injected or message not in {WM_KEYDOWN, WM_SYSKEYDOWN}:
            return
        if vk == ESC_VK:
            self._emit({"event": "stop", "by": "esc"})
            return
        self.activity("key")


class HidPoll:
    """macOS: the person's input from the HID system's idle time and Esc's key state, polled (pure).

    The person is active while the last HID event is newer than ``ACTIVE_SECONDS`` (or the idle time
    dropped since the last poll), so steady use keeps reporting, not just its first movement. Input while
    Row-Bot's own action is under way, and for ``QUIET_SECONDS`` after, is Row-Bot's.
    """

    ACTIVE_SECONDS = 0.1
    QUIET_SECONDS = 0.4

    def __init__(self, watch: InputWatch) -> None:
        self._watch = watch
        self._previous: float | None = None
        self._quiet_until = 0.0
        self._escape_down = False

    def step(self, now: float, since: float, escape: bool, *, keys_since: float = 0.0, on_pill: bool = False) -> None:
        """One poll: *since* is the HID idle time in seconds, *escape* whether Esc is held. With the pointer *on_pill*
        only the keyboard counts (*keys_since*, its own idle time): going to its Stop isn't taking over."""

        if on_pill:
            since = keys_since
        if self._watch.busy:
            self._quiet_until = now + self.QUIET_SECONDS
        fresh = since < self.ACTIVE_SECONDS or (self._previous is not None and since + 0.02 < self._previous)
        self._previous = since
        if now < self._quiet_until:
            self._escape_down = escape
            return
        if escape and not self._escape_down:
            self._watch.key(WM_KEYDOWN, ESC_VK, False)
        elif fresh and not escape:
            self._watch.activity("mouse")
        self._escape_down = escape


class StopReach:
    """macOS has several desktops, and an app in full screen its own: a Stop must show on the one in view (pure).

    The bar shows where the pill doesn't, though the pill's page is up. The pill gets ``FIRST`` seconds to come,
    and ``AWAY`` seconds to follow to another desktop.
    """

    FIRST = 2.0
    AWAY = 0.6

    def __init__(self) -> None:
        self._seen = False
        self._since: float | None = None

    def bar(self, now: float, *, wanted: bool, pill: bool) -> bool:
        """Whether the bar should show: Row-Bot asked for it, or the pill isn't in view."""

        if pill:
            self._seen, self._since = True, None
            return wanted
        if self._since is None:
            self._since = now
        return wanted or now - self._since >= (self.AWAY if self._seen else self.FIRST)


# ── The server side ──────────────────────────────────────────────────────────


class ControlBar:
    """The helper process for one session: show the bar, move it, hear Stop and the person's input."""

    BUSY_WAIT = 0.5

    def __init__(
        self,
        *,
        on_stop: Callable[[str], None],
        on_input: Callable[[str], None],
        launch: Callable[[], subprocess.Popen] | None = None,
        acked: bool = sys.platform == "darwin",
    ) -> None:
        self._on_stop = on_stop
        self._on_input = on_input
        self._launch = launch or _launch_helper
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.pid = 0
        # macOS: whether a Stop shows on the desktop in view, once the helper has looked.
        self.reach: bool | None = None
        # macOS: Row-Bot's own Esc must never read as the person's, so busy waits until the helper has it.
        self._acked, self._busy_heard = acked, threading.Event()

    def _send(self, message: dict[str, Any]) -> None:
        with self._lock:
            process = self._process
            if process is None and not message.get("quit"):
                try:
                    process = self._process = self._launch()
                except Exception:
                    logger.warning("The computer use Stop bar couldn't start", exc_info=True)
                    return
                self.pid = int(getattr(process, "pid", 0) or 0)
                threading.Thread(target=self._read, args=(process,), daemon=True,
                                 name="row-bot-stop-bar").start()
            if process is None or process.stdin is None:
                return
            try:
                process.stdin.write(json.dumps(message) + "\n")
                process.stdin.flush()
            except (OSError, ValueError):
                logger.debug("The Stop bar went away", exc_info=True)

    def show(self, words: str, near: tuple[float, float, float, float] | None = None) -> None:
        self._send({"words": str(words)[:120], "near": list(near) if near else None})

    def busy(self, flag: bool) -> None:
        self._busy_heard.clear()
        self._send({"busy": bool(flag)})
        if flag and self._acked and self._process is not None and not self._busy_heard.wait(self.BUSY_WAIT):
            self._acked = False  # A helper that doesn't answer doesn't slow every step.
            logger.warning("The Stop bar didn't confirm Row-Bot's own input in %g s", self.BUSY_WAIT)

    def avoid(self, point: tuple[float, float]) -> None:
        """Move the bar if it covers the point Row-Bot is about to click."""

        self._send({"avoid": [round(point[0]), round(point[1])]})

    def bar(self, shown: bool) -> None:
        """Show or hide the bar itself; Esc and the person's input are watched either way."""

        self._send({"bar": bool(shown)})

    def leave_copies(self, leave: bool) -> None:
        """The bar leaves copies of the screen for a moment (True), or comes back (False)."""

        if self._process is not None:  # No helper, no bar.
            self._send({"copies": not leave})

    def close(self) -> None:
        with self._lock:
            process, self._process = self._process, None
        if process is None:
            return
        try:
            if process.stdin is not None:
                process.stdin.write(json.dumps({"quit": True}) + "\n")
                process.stdin.close()
            process.wait(timeout=2)
        except Exception:
            process.kill()

    def _read(self, process: subprocess.Popen) -> None:
        for line in process.stdout or ():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            try:
                if event.get("event") == "stop":
                    self._on_stop(str(event.get("by") or "button"))
                elif event.get("event") == "input":
                    self._on_input(str(event.get("kind") or "mouse"))
                elif event.get("event") == "busy":
                    self._busy_heard.set()
                elif event.get("event") == "reach":
                    self.reach = event.get("stop") is True
            except Exception:
                logger.warning("The Stop bar's event wasn't handled", exc_info=True)


def _launch_helper() -> subprocess.Popen:
    from row_bot import with_code_on_path

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(  # noqa: S603 - this interpreter, a fixed module, no shell
        [sys.executable, "-m", "row_bot.computer_use.control_bar"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        creationflags=flags,
        env=with_code_on_path({**os.environ, "PYTHONIOENCODING": "utf-8"}),
    )


# ── The helper process ───────────────────────────────────────────────────────

_BACKGROUND = "#171C25"
_BORDER = "#3A4352"
_TEXT = "#E8EBF0"
_MUTED = "#98A2B1"
_ACCENT = "#78B8F2"
_STOP_BACKGROUND = "#491F29"
_STOP_HOVER = "#5E2733"
_STOP_TEXT = "#F4AFB8"


def take_busy(command: dict[str, Any], watch: InputWatch, output: Callable[[dict[str, Any]], None]) -> None:
    """The helper hears that Row-Bot's own input starts or ends, as the line comes in (not on Tk's next turn), and says
    so after: the server sends the input only then."""

    if "busy" in command:
        watch.busy = bool(command["busy"])
        output({"event": "busy", "busy": watch.busy})


def take_copies(command: dict[str, Any], layers: OutOfCaptures) -> bool:
    """Whether a line was about copies of the screen: done as it comes in, not on Tk's next turn."""

    if "copies" not in command:
        return False
    if command["copies"] is False:
        layers.leave()
    else:
        layers.back()
    return True


class _Output:
    def __init__(self) -> None:
        self._lock = threading.Lock()

    def __call__(self, message: dict[str, Any]) -> None:
        with self._lock:
            try:
                sys.stdout.write(json.dumps(message) + "\n")
                sys.stdout.flush()
            except (OSError, ValueError):
                pass


class _PillArea:  # pragma: no cover - needs a real Windows desktop
    """Windows: whether a point (physical pixels) is on Buddy's pill, its window found by title (looked up at
    most every ``EVERY`` seconds, since the hook sees every mouse move)."""

    EVERY = 0.25

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        import ctypes
        from ctypes import wintypes

        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        self._user32.FindWindowW.restype = wintypes.HWND
        self._user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self._user32.IsWindowVisible.argtypes = [wintypes.HWND]
        self._rect_type, self._byref = wintypes.RECT, ctypes.byref
        from row_bot.buddy.stage_host import PILL_TITLE

        self._title = PILL_TITLE
        self._clock = clock
        self._looked = -1e9
        self._rect: tuple[int, int, int, int] | None = None

    def __call__(self, x: int, y: int) -> bool:
        now = self._clock()
        if now - self._looked >= self.EVERY:
            self._looked, self._rect = now, None
            hwnd = self._user32.FindWindowW(None, self._title)
            box = self._rect_type()
            if hwnd and self._user32.IsWindowVisible(hwnd) and self._user32.GetWindowRect(hwnd, self._byref(box)):
                self._rect = (box.left, box.top, box.right, box.bottom)
        rect = self._rect
        return rect is not None and rect[0] <= x < rect[2] and rect[1] <= y < rect[3]


def mac_pill_rect(windows: Iterable[Any], size: tuple[float, float], ours: Callable[[int], bool],
                  ) -> tuple[float, float, float, float] | None:
    """Where Buddy's pill is among macOS's windows: one of this Row-Bot's own (*ours*, by its process), of the
    pill's width and at least its height (it grows while it asks for an OK), floating above the apps'. Window
    titles would need a permission."""

    for window in windows:
        box = window.get("kCGWindowBounds") or {}
        if (window.get("kCGWindowLayer") and box.get("Width") == size[0] and (box.get("Height") or 0) >= size[1]
                and ours(int(window.get("kCGWindowOwnerPID") or 0))):
            return box["X"], box["Y"], box["X"] + box["Width"], box["Y"] + box["Height"]
    return None


def same_row_bot() -> Callable[[int], bool]:
    """Whether a process is this Row-Bot's own window process: Row-Bot's launcher starts the server (which
    started this helper) and the windows, side by side."""

    import psutil

    try:
        launcher = psutil.Process(os.getppid()).ppid()
    except psutil.Error:
        launcher = 0

    def ours(pid: int) -> bool:
        try:
            return launcher > 1 and pid > 0 and psutil.Process(pid).ppid() == launcher
        except psutil.Error:
            return False

    return ours


class _MacPillArea:  # pragma: no cover - needs a Mac
    """macOS: whether the pointer is on Buddy's pill."""

    EVERY = 0.25

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        import Quartz

        from row_bot.buddy.stage_host import PILL_HEIGHT, PILL_WIDTH

        self._quartz, self._size, self._clock = Quartz, (PILL_WIDTH, PILL_HEIGHT), clock
        self._looked = -1e9
        self._ours = same_row_bot()
        self._rect: tuple[float, float, float, float] | None = None

    def look(self) -> tuple[bool, bool]:
        """Whether the pill, and this process's own bar, show on the desktop in view."""

        rows = self._quartz.CGWindowListCopyWindowInfo(self._quartz.kCGWindowListOptionOnScreenOnly, 0) or ()
        self._looked, self._rect = self._clock(), mac_pill_rect(rows, self._size, self._ours)
        own = any(row.get("kCGWindowLayer") and int(row.get("kCGWindowOwnerPID") or 0) == os.getpid() for row in rows)
        return self._rect is not None, own

    def __call__(self) -> bool:
        if self._clock() - self._looked >= self.EVERY:
            self.look()
        if self._rect is None:
            return False
        point = self._quartz.CGEventGetLocation(self._quartz.CGEventCreate(None))
        return self._rect[0] <= point.x < self._rect[2] and self._rect[1] <= point.y < self._rect[3]


def _watch_windows(watch: InputWatch) -> None:  # pragma: no cover - needs a real Windows desktop
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    lresult = ctypes.c_ssize_t
    hookproc = ctypes.WINFUNCTYPE(lresult, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

    class Keyboard(ctypes.Structure):
        _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class Mouse(ctypes.Structure):
        _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, hookproc, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = lresult
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    def on_key(code: int, message: int, data: int) -> int:
        if code >= 0:
            event = ctypes.cast(data, ctypes.POINTER(Keyboard)).contents
            watch.key(int(message), int(event.vkCode), bool(event.flags & LLKHF_INJECTED))
        return user32.CallNextHookEx(None, code, message, data)

    def on_mouse(code: int, message: int, data: int) -> int:
        if code >= 0:
            event = ctypes.cast(data, ctypes.POINTER(Mouse)).contents
            watch.mouse(int(message), int(event.pt.x), int(event.pt.y), bool(event.flags & LLMHF_INJECTED))
        return user32.CallNextHookEx(None, code, message, data)

    keyboard, mouse = hookproc(on_key), hookproc(on_mouse)
    module = kernel32.GetModuleHandleW(None)
    hooks = [user32.SetWindowsHookExW(13, keyboard, module, 0), user32.SetWindowsHookExW(14, mouse, module, 0)]
    if not all(hooks):
        return
    message = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        pass


def _watch_macos(watch: InputWatch, stop: threading.Event, graphics: Any = None, interval: float = 0.05) -> None:
    """macOS: poll CoreGraphics (*graphics*) for the person's input and Esc until *stop*."""

    import ctypes
    import ctypes.util

    if graphics is None:  # pragma: no cover - needs a Mac
        path = (ctypes.util.find_library("CoreGraphics")
                or "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        graphics = ctypes.CDLL(path)
    graphics.CGEventSourceSecondsSinceLastEventType.argtypes = [ctypes.c_int32, ctypes.c_uint32]
    graphics.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
    graphics.CGEventSourceKeyState.argtypes = [ctypes.c_int32, ctypes.c_uint16]
    graphics.CGEventSourceKeyState.restype = ctypes.c_bool
    # Esc from a remote desktop (DeskIn, Screen Sharing) shows in the session's key state only, not the HID system's.
    session, hid, any_input, key_down, escape = 0, 1, 0xFFFFFFFF, 10, 53
    poll = HidPoll(watch)
    try:
        on_pill = _MacPillArea()
    except Exception:
        logger.debug("The pill's place can't be read", exc_info=True)
        on_pill = None
    while not stop.wait(interval):
        poll.step(time.monotonic(), graphics.CGEventSourceSecondsSinceLastEventType(hid, any_input),
                  bool(graphics.CGEventSourceKeyState(hid, escape) or graphics.CGEventSourceKeyState(session, escape)),
                  keys_since=graphics.CGEventSourceSecondsSinceLastEventType(hid, key_down),
                  on_pill=on_pill is not None and on_pill())


def _monitor_area(near: list[float] | None) -> tuple[int, int, int, int, float] | None:
    """The work area (left, top, right, bottom) and scale of the monitor holding *near*, or the main one (Windows)."""

    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class MonitorInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]

    user32 = ctypes.windll.user32
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    centre = wintypes.POINT(int(near[0] + near[2] / 2), int(near[1] + near[3] / 2)) if near else wintypes.POINT(0, 0)
    monitor = user32.MonitorFromPoint(centre, 2 if near else 1)  # nearest, or the main monitor
    info = MonitorInfo()
    info.cbSize = ctypes.sizeof(MonitorInfo)
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    scale = 1.0
    try:
        dpi_x, dpi_y = ctypes.c_uint(), ctypes.c_uint()
        ctypes.windll.shcore.GetDpiForMonitor(monitor, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
        scale = max(1.0, dpi_x.value / 96)
    except Exception:
        pass
    work = info.rcWork
    return work.left, work.top, work.right, work.bottom, scale


def _on_every_mac_desktop() -> None:  # pragma: no cover - needs a Mac
    """The bar shows on every desktop, over an app in full screen too: its Stop must always be in reach."""

    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSApplication

        for window in NSApplication.sharedApplication().windows():
            if not window.isVisible():  # Tk keeps an empty window of its own.
                continue
            # NSWindowCollectionBehavior: joins all Spaces, stays out of the window cycle, beside full screen.
            window.setCollectionBehavior_((1 << 0) | (1 << 6) | (1 << 8))
            window.setLevel_(25)  # NSStatusWindowLevel, as Buddy's pill: Tk's "-topmost" leaves it among the apps'.
            window.orderFrontRegardless()
    except Exception:
        logger.debug("The Stop bar stays on one desktop", exc_info=True)


class _MacFront:  # pragma: no cover - needs a Mac
    """Tk makes its process the app in front as it starts: hand that back to the app Row-Bot is using."""

    def __init__(self) -> None:
        from AppKit import NSWorkspace

        self._workspace, self._app = NSWorkspace.sharedWorkspace(), None
        self.keep()

    def keep(self) -> None:
        from AppKit import NSApplication

        front = self._workspace.frontmostApplication()
        if front is None:
            return
        if front.processIdentifier() != os.getpid():
            self._app = front
        elif self._app is not None:
            ours = NSApplication.sharedApplication()
            if ours.respondsToSelector_("yieldActivationToApplication:"):  # macOS 14 and later ask for this first.
                ours.yieldActivationToApplication_(self._app)
            self._app.activateWithOptions_(0)


def main() -> None:  # pragma: no cover - the helper process; exercised by the platform smoke
    # The window in front (the app Row-Bot is about to use): Tk makes its own window the foreground one,
    # hidden, as it creates it, and the bar hands the foreground straight back before it shows.
    in_front = 0
    if sys.platform == "win32":
        import ctypes

        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
        except Exception:
            pass
        in_front = ctypes.windll.user32.GetForegroundWindow()
    mac_front: _MacFront | None = None
    if sys.platform == "darwin":
        try:
            mac_front = _MacFront()
        except Exception:
            logger.debug("The app in front can't be read", exc_info=True)
    import tkinter as tk

    output = _Output()
    commands: queue.Queue[dict[str, Any]] = queue.Queue()
    watch = InputWatch(output, on_pill=_PillArea() if sys.platform == "win32" else None)
    stopping = threading.Event()
    layers = OutOfCaptures()

    def read() -> None:
        for line in sys.stdin:
            try:
                command = json.loads(line)
            except ValueError:
                continue
            if isinstance(command, dict) and not take_copies(command, layers):
                take_busy(command, watch, output)
                commands.put(command)
        commands.put({"quit": True})

    root = tk.Tk()
    root.withdraw()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.title("Row-Bot computer use")
    root.configure(background=_BORDER)
    if sys.platform == "darwin":
        try:
            root.tk.call("::tk::unsupported::MacWindowStyle", "style", root._w, "help", "noActivates")
            from AppKit import NSApplication

            NSApplication.sharedApplication().setActivationPolicy_(1)  # no Dock icon
        except Exception:
            pass
    family = "Segoe UI" if sys.platform == "win32" else "Helvetica"
    point = root.winfo_fpixels("1p")  # Sizes in points, so the bar is the same size at any display scale.
    body = tk.Frame(root, background=_BACKGROUND, padx=round(10 * point), pady=round(5 * point))
    body.pack(fill="both", expand=True, padx=1, pady=1)
    size = round(7 * point)
    dot = tk.Canvas(body, width=size, height=size, background=_BACKGROUND, highlightthickness=0)
    dot.create_oval(1, 1, size - 1, size - 1, fill=_ACCENT, outline="")
    dot.pack(side="left", padx=(0, round(8 * point)))
    words = tk.Label(body, text="Row-Bot is using your computer", background=_BACKGROUND, foreground=_TEXT,
                     font=(family, 10))
    words.pack(side="left")
    tk.Label(body, text="Esc to stop", background=_BACKGROUND, foreground=_MUTED,
             font=(family, 9)).pack(side="left", padx=round(10 * point))

    def press_stop(_event: Any = None) -> None:
        output({"event": "stop", "by": "button"})

    stop = tk.Label(body, text="Stop", background=_STOP_BACKGROUND, foreground=_STOP_TEXT, cursor="hand2",
                    font=(family, 10, "bold"), padx=round(10 * point), pady=round(2 * point))
    stop.pack(side="left")
    stop.bind("<Button-1>", press_stop)
    stop.bind("<Enter>", lambda _e: stop.configure(background=_STOP_HOVER))
    stop.bind("<Leave>", lambda _e: stop.configure(background=_STOP_BACKGROUND))

    state: dict[str, Any] = {"near": None, "top": False, "rect": (0, 0, 0, 0), "shown": False, "bar": True, "told": False}
    # macOS: the bar also shows on a desktop where the pill doesn't.
    desktops: _MacPillArea | None = None
    reach, reached = StopReach(), None
    if sys.platform == "darwin":
        try:
            desktops = _MacPillArea()
        except Exception:
            logger.debug("The desktop in view can't be read", exc_info=True)
            output({"event": "reach", "stop": False})

    def place() -> None:
        root.update_idletasks()
        width, height = root.winfo_reqwidth(), root.winfo_reqheight()
        area = _monitor_area(state["near"])
        if area is None:
            left, top, right, bottom, scale = 0, 0, root.winfo_screenwidth(), root.winfo_screenheight(), 1.0
        else:
            left, top, right, bottom, scale = area
        margin = round(20 * scale)
        x = left + (right - left - width) // 2
        y = top + margin if state["top"] else bottom - height - margin
        root.geometry(f"{width}x{height}+{x}+{y}")
        state["rect"] = (x, y, x + width, y + height)

    def style_window() -> None:
        if sys.platform != "win32":
            return
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        exstyle = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, exstyle | 0x08000000 | 0x00000080 | 0x00000008)  # no-activate, tool, top
        try:
            preference = ctypes.c_int(2)  # rounded corners on Windows 11
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(preference), 4)
        except Exception:
            pass

    def show_bar(shown: bool) -> None:
        if shown and not state["shown"]:
            root.deiconify()
            _on_every_mac_desktop()
            root.update_idletasks()
            place()
            output({"event": "ready", "pid": os.getpid(), "rect": list(state["rect"])})
        elif not shown and state["shown"]:
            root.withdraw()
        state["shown"] = shown

    def look() -> None:
        """macOS: bring the bar where the pill isn't in view, and say whether a Stop is."""

        nonlocal reached
        if stopping.is_set():
            return
        try:
            pill, bar = desktops.look()
        except Exception:
            logger.debug("The desktop in view can't be read", exc_info=True)
            pill = bar = False
        if mac_front is not None:
            mac_front.keep()
        if state["told"]:
            show_bar(reach.bar(time.monotonic(), wanted=state["bar"], pill=pill))
            if state["shown"] and not bar:
                _on_every_mac_desktop()
        now = pill or (state["shown"] and bar)
        if now is not reached:
            reached = now
            output({"event": "reach", "stop": now})
        root.after(200, look)

    def poll() -> None:
        while True:
            try:
                command = commands.get_nowait()
            except queue.Empty:
                break
            if command.get("quit"):
                stopping.set()
                root.destroy()
                return
            if "bar" in command:
                state["bar"] = bool(command["bar"])
                if not state["bar"] and desktops is None:
                    show_bar(False)
            if "words" in command:
                words.configure(text=str(command.get("words") or "")[:120])
                state["near"] = command.get("near") or state["near"]
                state["told"] = True
                place()
            if state["bar"] and state["told"]:
                show_bar(True)
            if command.get("avoid"):
                px, py = command["avoid"]
                x0, y0, x1, y1 = state["rect"]
                if x0 - 16 <= px <= x1 + 16 and y0 - 16 <= py <= y1 + 16:
                    state["top"] = not state["top"]
                    place()
        root.after(40, poll)

    # Tk makes the bar's frame window now; it is styled never to activate and gives the foreground back.
    root.update_idletasks()
    style_window()
    if sys.platform == "win32" and in_front:
        import ctypes

        user32 = ctypes.windll.user32
        if user32.GetForegroundWindow() == (user32.GetParent(root.winfo_id()) or root.winfo_id()):
            user32.SetForegroundWindow(in_front)
    threading.Thread(target=read, daemon=True).start()
    if sys.platform == "win32":
        threading.Thread(target=_watch_windows, args=(watch,), daemon=True).start()
    elif sys.platform == "darwin":
        threading.Thread(target=_watch_macos, args=(watch, stopping), daemon=True).start()
    root.after(0, poll)
    if desktops is not None:
        root.after(0, look)
    root.mainloop()


if __name__ == "__main__":  # pragma: no cover
    main()
