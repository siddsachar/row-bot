"""A fake desktop behind a fake Cua Driver, for computer use tests.

Windows have a frame on the screen (physical pixels, any monitor, negative
coordinates included) and controls inside it. The fake answers Cua Driver
0.20.0's tools the way the real one does on Windows:

- ``get_window_state`` pictures the window's client bitmap (its frame less a
  one-pixel inset), scaled down to at most 1568 pixels like Cua's default,
  and lists the controls with screen-coordinate frames;
- pointer input takes window-local picture coordinates and maps them back to
  the screen with the ratio of the last picture of that process, plus the
  inset (Cua's ``bitmap_to_screen``);
- foreground input lands in whichever window is in front, so a click on a
  window Row-Bot didn't bring forward goes astray, as it would for real.

A window Windows scales for its display (a DPI-unaware app: ``window_dpi``
below its ``monitor_dpi``) draws itself at its own smaller size into the
top-left corner of Cua's bitmap, the rest black, while Cua still maps picture
points 1:1 from the frame: that is what Cua Driver 0.20.0 does with a Tk
window at 150 %. Its controls' boxes are where it drew them in that bitmap.

Every input is recorded with the screen point it reached; the pointer stays
where the last click put it.
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass, field
from typing import Any, Callable

from row_bot.computer_use import display
from row_bot.computer_use.display import CHARACTERS_PER_BATCH, Above, InView, OwnPicture, WindowDisplay
from row_bot.mcp_client.results import RawCallContent, RawCallResult

CUA_MAX_DIMENSION = 1568
INSET = 1


@dataclass
class FakeControl:
    role: str
    label: str
    box: tuple[float, float, float, float]  # x, y, width, height where the window drew it in Cua's bitmap
    on_click: Callable[["FakeDesktop", "FakeWindow"], None] | None = None
    value: str = ""
    dialog: bool = False  # in a dialog open inside the window
    colour: tuple[int, int, int] | None = None  # filled with it in the picture, for a test to find it by eye
    password: bool = False  # Cua marks it ``is_password``
    keys_only: bool = False  # it has no UI Automation value: set_value is refused
    # How far past the box it reports a click still lands on it (Cua's hit test counts the box's edges and rounds
    # to whole pixels, and an app's own hit region can be larger): Explorer's menu in T3 (23 Dec).
    reach: float = 0.0
    class_name: str = ""  # the window class Windows reports while it has the keyboard

    def centre(self) -> tuple[int, int]:
        x, y, width, height = self.box
        return x + width // 2, y + height // 2

    def takes(self, local: tuple[float, float]) -> bool:
        """Whether a click at *local* (in the window's bitmap) lands on it."""

        x, y, width, height = self.box
        return (x - self.reach <= local[0] < x + width + self.reach
                and y - self.reach <= local[1] < y + height + self.reach)


@dataclass
class FakeScrollArea:
    """An area of a window that scrolls: a page, or a list in a dialog over it. A turn of the wheel at a point
    scrolls the innermost area there; Cua's scroll (WM_VSCROLL to the window) scrolls the window's page only."""

    box: tuple[float, float, float, float]  # where the window drew it in Cua's bitmap
    rows: list[FakeControl] = field(default_factory=list)  # its controls, which move as it scrolls
    end: int = 10  # how far it scrolls, in steps
    position: int = 0
    page: bool = False  # the window's own page: what Cua's scroll moves
    swaps: bool = False  # a virtualised list: its rows keep their places and get the next items' names
    step: int = 20

    def scroll(self, direction: str, amount: int) -> None:
        if direction not in {"up", "down"}:
            return
        moved = max(0, min(self.end, self.position + (amount if direction == "down" else -amount))) - self.position
        self.position += moved
        for row in self.rows:
            if self.swaps:
                row.label = f"Item {int(row.label.rsplit(' ', 1)[1]) + moved}"
            else:
                x, y, width, height = row.box
                row.box = (x, y - moved * self.step, width, height)

    def holds(self, local: tuple[float, float]) -> bool:
        x, y, width, height = self.box
        return x <= local[0] < x + width and y <= local[1] < y + height


def of_no_process(pid: int) -> int:
    """*pid*, which no process here can have: Row-Bot tells its own windows by its process id, and a test worker with
    the fake Notepad's id (3001, in CI) took Notepad for itself. Linux gives no id over 2**22, macOS none over 99999,
    Windows only multiples of 4."""

    if pid <= 2**22 or pid % 4 == 0:
        raise ValueError(f"A process here could have the id {pid}: write {pid}_0001")
    return pid


@dataclass
class FakeWindow:
    pid: int
    window_id: int
    process: str
    title: str
    bounds: tuple[int, int, int, int]  # the frame on screen: x, y, width, height
    controls: list[FakeControl] = field(default_factory=list)
    scroll_areas: list[FakeScrollArea] = field(default_factory=list)
    # What a key or chord does in this window, by its keys joined with "+" ("ctrl+shift+s", "return").
    on_keys: dict[str, Callable[["FakeDesktop", "FakeWindow"], None]] = field(default_factory=dict)
    # Its menu bar's commands by path ("File > Export > PDF"): what each does, or None when it is greyed out.
    menu: dict[str, Callable[["FakeDesktop", "FakeWindow"], None] | None] = field(default_factory=dict)
    owner: int = 0  # the window it is a modal dialog of, which takes no input meanwhile
    # macOS: Accessibility says it is modal (AXModal: an app-modal panel or alert), so its app's other windows
    # take no clicks or keys meanwhile. A sheet open on a Mac window is an AXSheet among its own controls.
    modal: bool = False
    # A flyout of its owner (a colour picker, a menu): its owner still takes input, and it closes as soon as
    # another window comes to the front.
    light_dismiss: bool = False
    listed: bool = True  # False: Cua's list_windows leaves it out (a XAML popup, Paint's colour picker)
    # A menu or other popup: on top of every other window, and never the one in front (Cua's raise of it, and its
    # input asking for the foreground, are refused).
    popup: bool = False
    minimized: bool = False
    frozen: bool = False  # the app has stopped answering
    # Cua's read itself leaves the app stuck, and says it ran out of time (Paint with its colour picker open, 22 Dec).
    freezes_on_read: bool = False
    hangs: bool = False  # Cua itself never answers a read of it (Paint with its colour dialog open, 21 Dec)
    busy: int = 0  # how many more times it doesn't answer
    # Windows' own capture fails for it (Paint with a menu just opened, 23 Dec): Cua crops the screen instead, and
    # gives no picture while another window lies over it.
    wgc_fails: bool = False
    # Every way Cua has of picturing it fails (Paint's open File menu, Cua 0.64.4, 23 Dec): it says so beside the
    # tree it read.
    capture_fails: bool = False
    # On another desktop of a Mac (an app in full screen has its own): only activating the app shows it.
    elsewhere: bool = False
    # In full screen on a Mac: Cua says it couldn't raise the window, though the app is in front.
    full_screen: bool = False
    # Windows' class of the window ("REListBox20W": a dropdown's list), and whether it is a tool window.
    window_class: str = ""
    tool_window: bool = False
    # Cua neither lists nor reads it ("No window with window_id … exists"): Office's dropdown list, 23 Dec.
    unreadable: bool = False
    # A list box that answers Windows' list box messages: its ListItem controls are its items.
    list_box: bool = False
    window_dpi: int = 96
    monitor_dpi: int = 96
    border: tuple[int, int] = (0, 0)  # the invisible border: the frame's origin less the window rectangle's

    def __post_init__(self) -> None:
        of_no_process(self.pid)

    @property
    def scale(self) -> float:
        return self.monitor_dpi / self.window_dpi

    def screen_point(self, local: tuple[float, float]) -> tuple[float, float]:
        """Where a point the window drew at *local* in Cua's bitmap really is on screen."""

        left, top = self.bounds[0] - self.border[0], self.bounds[1] - self.border[1]
        return (left + (local[0] + self.border[0] + INSET) * self.scale,
                top + (local[1] + self.border[1] + INSET) * self.scale)

    def local_point(self, screen: tuple[float, float]) -> tuple[float, float]:
        left, top = self.bounds[0] - self.border[0], self.bounds[1] - self.border[1]
        return ((screen[0] - left) / self.scale - self.border[0] - INSET,
                (screen[1] - top) / self.scale - self.border[1] - INSET)

    def cua_screen_point(self, local: tuple[float, float]) -> tuple[float, float]:
        """Where Cua sends a point of its bitmap: the frame's origin, the inset, then 1:1."""

        return self.bounds[0] + INSET + local[0], self.bounds[1] + INSET + local[1]

    def drawn_size(self) -> tuple[float, float]:
        """How much of Cua's bitmap the window drew."""

        width, height = self.bitmap_size()
        return (min(width, (self.bounds[2] + self.border[0]) / self.scale - self.border[0] - INSET),
                min(height, (self.bounds[3] + self.border[1]) / self.scale - self.border[1] - INSET))

    def bitmap_size(self) -> tuple[int, int]:
        return self.bounds[2] - 2 * INSET, self.bounds[3] - 2 * INSET

    def control(self, label: str) -> FakeControl:
        return next(control for control in self.controls if control.label == label)


@dataclass
class FakeDesktop:
    windows: list[FakeWindow] = field(default_factory=list)
    apps: dict[int, str] = field(default_factory=dict)  # pid → the name list_apps gives it
    file_names: dict[int, str] = field(default_factory=dict)  # pid → the name its program's file gives it
    launchable: dict[str, Callable[["FakeDesktop"], FakeWindow]] = field(default_factory=dict)
    # Apps installed but not running, as list_apps lists them: name → launch_path.
    installed: dict[str, str] = field(default_factory=dict)
    # The Start menu's shortcuts: (the name it shows, the path the shortcut starts).
    start_menu: list[tuple[str, str]] = field(default_factory=list)
    # The program files that exist (None: every .exe path does), and each process's program file.
    programs: set[str] | None = None
    process_paths: dict[int, str] = field(default_factory=dict)
    # Windows whose own title Windows gives as "" (the root window in front, as "Pick an app"'s is).
    untitled_roots: set[int] = field(default_factory=set)
    permission_denied: bool = False
    # Windows keeps another window in front (a locked screen): no window comes forward, no input is sent.
    foreground_refused: bool = False
    # Windows' foreground lock: Cua's raise of a window that isn't in front, and its foreground input to one, are
    # refused while the desktop's last input (``idle``) is younger than this many seconds (math.inf: always).
    foreground_lock: float = 0.0
    # Seconds since the last mouse or keyboard input on the desktop, anyone's (Windows' GetLastInputInfo).
    idle: Callable[[], float] = lambda: 600.0
    # Cua's background delivery: this window drops input sent behind (Chromium, a canvas), so nothing is sent.
    background_refused: bool = False
    # Cua Driver's own process: the one the window in front may let set the foreground window, past the lock.
    driver_pid: int = 5100_0001
    # The click goes through, then Cua says another window is in front than it wanted (a Close button that closed its
    # window, a menu item that opened a submenu).
    refused_after_input: bool = False
    # Windows over every app's (always on top), that real mouse input lands in: (window_id, pid, screen rect).
    overlays: list[tuple[int, int, tuple[int, int, int, int]]] = field(default_factory=list)
    # An app that takes Cua's typed keys wrongly (raw WM_CHAR to a XAML editor): what the field gets instead.
    garble: Callable[[str], str] | None = None
    # Real typing: after this many batches another window (its window_id) comes to the front.
    switch_front: tuple[int, int] | None = None
    # ... and this many characters of the batch before it went to that window already.
    stray: int = 0
    # Cua finds no such shortcut in a newer (XAML) app, and sends nothing.
    no_shortcut: bool = False
    # The app that opens web addresses, as Windows' https choice names it; and the addresses launch_app opened.
    browser: str = "Microsoft Edge"
    opened_urls: list[str] = field(default_factory=list)
    # macOS switches to an app's desktop when the app is activated.
    switches_space: bool = True
    # ... and to a window's when it is raised through Accessibility (None: the window isn't found).
    raises_window: bool | None = None
    # Real drag: a window (window_id, pid, screen rect) comes over the start as the pointer gets there.
    cover_on_press: tuple[int, int, tuple[int, int, int, int]] | None = None
    # A busy app takes real keys from Windows' queue at its own pace: each read of a window finds only this many more
    # of them in the field (0: all of them at once).
    slow_keys: int = 0
    # A driver that sends its tree but no elements (as Cua 0.64 did for Row-Bot's call before it asked for them),
    # or a remote desktop's picture: Row-Bot reads no controls in the window.
    drops_elements: bool = False
    # Row-Bot's own copy of the screen works here (Windows' BitBlt): off unless a test turns it on.
    screen_copies: bool = False
    # The monitor every window is on: left, top, right, bottom.
    monitor: tuple[int, int, int, int] = (0, 0, 1920, 1080)
    # Windows of other apps under every window (the desktop, a window behind): (window_id, pid, screen rect).
    beneath: list[tuple[int, int, tuple[int, int, int, int]]] = field(default_factory=list)
    # Window titles by window_id, for windows the list above has no title for (an overlay).
    titles: dict[int, str] = field(default_factory=dict)
    # The processes that are Row-Bot's own (its server, its launcher's window process).
    row_bot_pids: set[int] = field(default_factory=set)
    # Row-Bot's own layers out of copies of the screen now, those that never leave, and what they were asked.
    left_out: set[int] = field(default_factory=set)
    stuck_layers: set[int] = field(default_factory=set)
    layer_asks: list[bool] = field(default_factory=list)
    # Windows shows a minimized window again, not in front (ShowWindowAsync); False: it stays minimized.
    restores: bool = True
    # The system this fake answers as, for ``platform.system()``: its window in front, popups, owners and windows a
    # dialog keeps from input are Windows' (a Mac's display answers none of them). The computer use suite's
    # ``computer`` fixture pins it, so a test runs the same branches on every host; a Mac test sets "Darwin".
    system: str = "Windows"

    def __post_init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.deadlines: dict[str, float | None] = {}  # tool → the deadline its last call was given
        self.inputs: list[dict[str, Any]] = []
        self.typed: list[tuple[int, str]] = []
        self.activated: list[int] = []
        self.raised: list[int] = []
        self.restored: list[int] = []
        self.ratios: dict[int, float] = {}
        self.focused: FakeControl | None = None
        self.queued: list[tuple[FakeControl, str]] = []  # Keys Windows holds for a busy app's field.
        self.pointer: tuple[int, int] | None = None
        # Where the pointer ends up past the point Cua sent it to (a driver that scales points itself).
        self.pointer_drift: tuple[int, int] = (0, 0)
        self.opened = False
        self.closed = False
        # The process the window in front allowed to set the foreground window (AllowSetForegroundWindow), until
        # it next does.
        self.allowed = 0
        self.front = self.windows[0].window_id if self.windows else 0
        # As Cua 0.64 has it: every read of a window is a new snapshot, whose tokens name its controls until the
        # next read; the tree's revision moves only when a read sees the window changed.
        self.reads = 0
        self.snapshots: dict[int, tuple[str, list[FakeControl]]] = {}
        self.revisions: dict[int, tuple[int, tuple[Any, ...]]] = {}
        # Windows whose latest read had no screenshot: Cua 0.64 on Windows keeps no picture for them, and refuses a
        # point in them before any input, as it has nothing to map the point by.
        self.no_frame: set[int] = set()

    # ── The transport ────────────────────────────────────────────────────────

    def open(self) -> None:
        self.opened = True

    def close(self) -> None:
        self.closed = True

    def window(self, window_id: int) -> FakeWindow:
        return next(window for window in self.windows if window.window_id == window_id)

    def front_window(self) -> FakeWindow:
        return self.window(self.front)

    def open_window(self, window: FakeWindow) -> None:
        """An app opens a window (a menu, a dialog): it comes to the front."""

        self.windows.append(window)
        if not window.popup:
            self.front = window.window_id

    def bring_forward(self, window_id: int) -> None:
        """Another window comes to the front: a flyout in front closes."""

        if self.front != window_id and any(window.window_id == self.front and window.light_dismiss
                                           for window in self.windows):
            self.close_window(self.front)
        self.front = window_id

    def close_window(self, window_id: int) -> None:
        """A window closes; the front goes to the newest window left."""

        self.windows = [window for window in self.windows if window.window_id != window_id]
        if self.front == window_id:
            self.front = self.windows[-1].window_id if self.windows else 0

    # ── What Windows says (``display``) ──────────────────────────────────────

    def window_display(self, window_id: int) -> WindowDisplay | None:
        window = next((window for window in self.windows if window.window_id == window_id), None)
        if window is None:
            return None
        left, top, width, height = window.bounds
        border_x, border_y = window.border
        return WindowDisplay(rect=(left - border_x, top - border_y, left + width + border_x, top + height + border_x),
                             frame=(left, top, left + width, top + height),
                             window_dpi=window.window_dpi, monitor_dpi=window.monitor_dpi)

    def cursor_position(self) -> tuple[int, int] | None:
        return self.pointer

    def window_at(self, x: float, y: float) -> tuple[int, int] | None:
        """The window real mouse input at a screen point lands in: an overlay, else the front window, else
        the others in order."""

        def inside(rect: tuple[int, int, int, int]) -> bool:
            return rect[0] <= x < rect[0] + rect[2] and rect[1] <= y < rect[1] + rect[3]

        for window_id, pid, rect in self.overlays:
            if inside(rect):
                return window_id, pid
        # The front window, then the window it belongs to (an owner sits right under its popups), then the rest.
        owner = self.owner_of(self.front)
        order = sorted(self.windows, key=lambda window: (not window.popup, window.window_id != self.front,
                                                         window.window_id != owner))
        return next(((window.window_id, window.pid) for window in order
                     if not window.minimized and inside(window.bounds)),
                    next(((window_id, pid) for window_id, pid, rect in self.beneath if inside(rect)), None))

    def owner_of(self, window_id: int) -> int:
        return next((window.owner for window in self.windows if window.window_id == window_id), 0)

    # ── Row-Bot's own copy of the screen (Windows) ───────────────────────────

    def _z_order(self) -> list[tuple[int, int, tuple[int, int, int, int], FakeWindow | None]]:
        """Front to back, as ``window_at`` finds them: overlays, popups, the front window and its owner, the rest,
        then what lies under every window."""

        owner = self.owner_of(self.front)
        order = sorted((window for window in self.windows if not window.minimized),
                       key=lambda window: (not window.popup, window.window_id != self.front,
                                           window.window_id != owner))
        return ([(window_id, of_no_process(pid), rect, None) for window_id, pid, rect in self.overlays]
                + [(window.window_id, window.pid, window.bounds, window) for window in order]
                + [(window_id, of_no_process(pid), rect, None) for window_id, pid, rect in self.beneath])

    def own_picture(self, window_id: int, pid: int,
                    leave: Callable[[bool], None] | None = None) -> OwnPicture | None:
        if not self.screen_copies or not any(window.window_id == window_id and not window.minimized
                                             for window in self.windows):
            return None
        return display.picture_of_its_own(window_id, pid, self, leave)

    def leave_copies(self, leave: bool) -> None:
        """Row-Bot's own layers leave copies of the screen, or come back; those in ``stuck_layers`` never leave."""

        self.layer_asks.append(leave)
        self.left_out = ({window_id for window_id, pid, _rect in self.overlays if pid in self.row_bot_pids}
                         - self.stuck_layers) if leave else set()

    def out_of_captures(self, window_id: int) -> bool:
        return window_id in self.left_out

    def wait_out_of_captures(self, window_ids: list[int]) -> bool:
        return all(map(self.out_of_captures, window_ids))

    def monitor_box(self, _window_id: int) -> tuple[int, int, int, int] | None:
        return self.monitor

    def see_through(self, window_id: int) -> bool:
        return self.is_popup(window_id)

    def row_bot_process(self, pid: int) -> bool:
        return pid in self.row_bot_pids

    def pid_of(self, window_id: int) -> int:
        return next((pid for found, pid, _rect, _window in self._z_order() if found == window_id), 0)

    def windows_above(self, window_id: int) -> list[Above] | None:
        above = []
        for found, pid, (x, y, width, height), window in self._z_order():
            if found == window_id:
                return above
            title = window.title if window is not None else self.titles.get(found, "")
            above.append(Above(found, pid, (x, y, x + width, y + height), title))
        return None

    def grab(self, box: tuple[int, int, int, int]) -> Any:
        """What the screen shows in a box: every window's picture where it is, back to front; another app's window
        under or over them a solid magenta, so a test sees whether any of it got in."""

        from PIL import Image

        left, top, right, bottom = box
        screen = Image.new("RGB", (right - left, bottom - top), (0, 0, 0))
        for found, _pid, (x, y, width, height), window in reversed(self._z_order()):
            if x >= right or y >= bottom or x + width <= left or y + height <= top or min(width, height) <= 2:
                continue  # Not in the box, or nothing of it shows.
            if found in self.left_out:
                continue  # Windows copies what is behind it.
            if window is None:
                screen.paste((255, 0, 255), (x - left, y - top, x - left + width, y - top + height))
                continue
            with Image.open(io.BytesIO(self.picture(window))) as picture:
                screen.paste(picture.convert("RGB"), (x + INSET - left, y + INSET - top))
        return screen

    def dropdown_list_kind(self, window_id: int) -> str:
        window = next((window for window in self.windows if window.window_id == window_id), None)
        if window is None:
            return ""
        style = 0x80000000 if window.popup else 0x00C00000
        return display.dropdown_kind(window.window_class, style, 0x80 if window.tool_window else 0)

    def list_items(self, window_id: int) -> list[tuple[str, tuple[int, int, int, int]]] | None:
        """Windows' list box messages: the items that show, with their rectangles on screen."""

        window = next((window for window in self.windows if window.window_id == window_id), None)
        if window is None or not window.list_box:
            return None
        items = []
        for control in window.controls:
            x, y, width, height = control.box
            if control.role != "ListItem" or y < 0 or y + height > window.bitmap_size()[1]:
                continue
            left, top = window.screen_point((x, y))
            right, bottom = window.screen_point((x + width, y + height))
            items.append((control.label, (int(left), int(top), int(right), int(bottom))))
        return items

    def is_popup(self, window_id: int) -> bool:
        return any(window.window_id == window_id and window.popup for window in self.windows)

    def takes_input(self, window_id: int) -> bool:
        return all(window.owner != window_id or window.light_dismiss or window.popup for window in self.windows)

    def mac_waits_for(self, pid: int, window_id: int) -> str:
        """macOS' Accessibility: "modal" while another window of the app is modal, "sheet" while a sheet is open on
        the window, else ""."""

        window = next((window for window in self.windows if window.window_id == window_id), None)
        if window is None:
            return ""
        if any(other.pid == pid and other.window_id != window_id and other.modal and not other.minimized
               for other in self.windows):
            return "modal"
        return "sheet" if any(control.role == "AXSheet" for control in window.controls) else ""

    def app_name(self, pid: int) -> str:
        return self.file_names.get(pid, "")

    def window_title(self, window_id: int) -> str:
        if window_id in self.untitled_roots:
            return ""
        return next((window.title for window in self.windows if window.window_id == window_id), "")

    def titled_window_of(self, pid: int) -> str:
        # Windows' first visible titled window of the process: OpenWith's minimized "Pick an app" isn't visible yet
        # when its dialog comes in front (23 Dec), so a minimized window doesn't count here.
        return next((window.title for window in self.windows
                     if window.pid == pid and window.title and not window.minimized), "")

    def process_name(self, pid: int) -> str:
        return next((window.process for window in self.windows if window.pid == pid), "")

    def allow_set_foreground(self, caller: int, pid: int) -> bool:
        """Process *caller* asks Windows to let *pid* set the foreground window: only the process in front may."""

        self.calls.append(("allow_set_foreground", {"caller": caller, "pid": pid}))
        if self.foreground() is None or self.foreground()[1] != caller:
            return False
        self.allowed = pid
        return True

    def window_in_view(self, window_id: int, pid: int, places: list[tuple[float, float]]) -> InView:
        window = next((window for window in self.windows if window.window_id == window_id), None)
        if window is None or window.minimized or window.elsewhere:
            return InView(None)
        box = tuple(float(value) for value in window.bounds)
        for place in places:
            found = self.window_at(*place)
            if found is not None and found[0] != window_id and found[1] != pid:
                return InView(box, self.apps.get(found[1], ""))
        return InView(box)

    # Buddy's pill: whether it is still grown at this look (it shows a whole request while one waits).
    pill: Callable[[], bool] = lambda: False

    def pill_grown(self) -> bool:
        return self.pill()

    # ── Row-Bot's own real input (Windows) ───────────────────────────────────

    def answers(self, window_id: int) -> bool:
        window = next((window for window in self.windows if window.window_id == window_id), None)
        if window is None or not window.busy:
            return window is None or not window.frozen
        window.busy -= 1
        return False

    def start_menu_apps(self) -> list[tuple[str, str]]:
        return list(self.start_menu)

    def program_exists(self, path: str) -> bool:
        return path.casefold().endswith(".exe") if self.programs is None else path in self.programs

    def process_path(self, pid: int) -> str:
        return self.process_paths.get(pid, "")

    def default_browser(self) -> str:
        return self.browser

    def open_uri(self, uri: str) -> bool:
        """The system's handler: a web address opens in the default browser as a link does (a new tab in its
        window in front, whose title becomes the page's, or its first window); a Settings address, the Settings
        window at that page."""

        self.opened_urls.append(uri)
        if uri.startswith(("http://", "https://")):
            make = self.launchable.get(self.browser)
            if make is None:
                return False
            title = f"{uri.split('://', 1)[1]} - {self.browser}"
            process = make(self).process
            open_already = [window for window in self.windows if window.process == process]
            if open_already:  # Like Edge: the last window in front gets the tab.
                window = max(open_already, key=lambda each: each.window_id == self.front)
                window.title = title
            else:
                window = make(self)
                window.title = title
                self.windows.append(window)
            self.bring_forward(window.window_id)
            return True
        make = self.launchable.get("Settings")
        if make is None:
            return False
        window = make(self)
        window.title = f"Settings - {uri.split(':', 1)[1]}"
        self.windows.append(window)
        self.bring_forward(window.window_id)
        return True

    def foreground(self) -> tuple[int, int, int] | None:
        window = next((window for window in self.windows if window.window_id == self.front), None)
        return (window.window_id, window.pid, id(self.focused) if self.focused else 0) if window else None

    def list_kind(self, window_id: int) -> str:
        """Whether the control with the keyboard is a list, which takes no text, by its window's class."""

        return display.list_class(self.focused.class_name) if self.focused and window_id == id(self.focused) else ""

    def drag(self, start: tuple[float, float], end: tuple[float, float], before_press: Callable[[], bool]) -> str:
        """A real drag: it goes to the window at its start, and leaves the pointer at its end."""

        if self.cover_on_press is not None:
            self.overlays.append(self.cover_on_press)  # A window comes over the point as the pointer gets there.
        if not before_press():
            return "not_pressed"
        at = self.window_at(*start)
        self.pointer = (int(end[0] + self.pointer_drift[0]), int(end[1] + self.pointer_drift[1]))
        self.inputs.append({"kind": "drag", "screen": start, "end": end, "window_id": at[0] if at else 0,
                            "delivery": "real"})
        return "done"

    def type_text(self, text: str, before_batch: Callable[[], bool]) -> int:
        """Real keys, a batch at a time as Windows gets them; ``switch_front`` brings another window to the front
        after that many batches (the person clicked it, or a notification took the focus)."""

        done, target = 0, self.front  # Every key sent went to the window in front when its batch was let go.
        while done < len(text):
            if self.switch_front is not None and done >= self.switch_front[0] * CHARACTERS_PER_BATCH:
                self.front, self.focused = self.switch_front[1], None
            if not before_batch():
                break
            batch = text[done:done + CHARACTERS_PER_BATCH]
            keep = len(batch)
            if self.stray and self.switch_front is not None and done + keep >= min(
                    len(text), self.switch_front[0] * CHARACTERS_PER_BATCH):
                keep -= self.stray
            if self.focused is not None:
                keys = self.garble(batch[:keep]) if self.garble else batch[:keep]
                if self.slow_keys:
                    self.queued.append((self.focused, keys))
                else:
                    self.focused.value += keys
            done += len(batch)
            if keep < len(batch) and self.switch_front is not None:
                self.front, self.focused = self.switch_front[1], None  # It took the keyboard inside this batch.
        if done:
            self.typed.append((target, text[:done]))
            self.inputs.append({"kind": "type", "window_id": target, "delivery": "real"})
        return done

    def click(self, point: tuple[float, float], count: int, button: str, before_press: Callable[[], bool]) -> str:
        """A real click: it goes to the window at the point, and makes no window the one in front."""

        if not before_press():
            return "not_pressed"
        self.pointer = (int(point[0]), int(point[1]))
        at = self.window_at(*point)
        target = self.window(at[0]) if at else None
        local = target.local_point(point) if target else (0, 0)
        hit = next((control for control in (target.controls if target else []) if control.takes(local)), None)
        kind = {"right": "right_click"}.get(button, "double_click" if count == 2 else "click")
        self.inputs.append({"kind": kind, "screen": point, "window_id": at[0] if at else 0,
                            "control": hit.label if hit else "", "delivery": "real"})
        if hit is not None and target is not None:
            self.focused = hit
            if hit.on_click is not None and kind in {"click", "double_click"}:
                hit.on_click(self, target)
        return "done"

    def wheel(self, point: tuple[float, float], direction: str, amount: int, before_press: Callable[[], bool]) -> str:
        """Real turns of the wheel: they go to the window at the point, whose innermost area there scrolls."""

        if not before_press():
            return "not_pressed"
        self.pointer = (int(point[0]), int(point[1]))
        at = self.window_at(*point)
        target = self.window(at[0]) if at else None
        if target is not None:
            local = target.local_point(point)
            areas = [area for area in target.scroll_areas if area.holds(local)]
            if areas:
                min(areas, key=lambda area: area.box[2] * area.box[3]).scroll(direction, amount)
        self.inputs.append({"kind": "scroll", "screen": point, "direction": direction, "amount": amount,
                            "window_id": at[0] if at else 0, "delivery": "real"})
        return "done"

    def press_keys(self, modifiers: tuple[str, ...], key: str) -> bool:
        self.inputs.append({"kind": "key", "keys": [*modifiers, key], "window_id": self.front, "delivery": "real"})
        self._keys_did([*modifiers, key])
        return True

    def _keys_did(self, keys: list[Any]) -> None:
        """What the window in front does with a key or chord it has a use for."""

        window = next((window for window in self.windows if window.window_id == self.front), None)
        does = window.on_keys.get("+".join(str(key).casefold() for key in keys)) if window else None
        if does is not None:
            does(self, window)

    def raise_window(self, pid: int, window_id: int) -> bool:
        if self.raises_window is None:
            return False
        self.raised.append(window_id)
        window = self.window(window_id)
        if self.raises_window and window.pid == pid:
            window.elsewhere, self.front = False, window_id
        return True

    def restore_window(self, window_id: int) -> bool:
        window = next((window for window in self.windows if window.window_id == window_id), None)
        if window is None or not window.minimized or not self.restores:
            return False
        window.minimized = False
        self.restored.append(window_id)
        return True

    def idle_seconds(self) -> float | None:
        return self.idle()

    def activate_app(self, pid: int) -> bool:
        self.activated.append(pid)
        if self.switches_space:
            for window in self.windows:
                if window.pid == pid:
                    window.elsewhere, self.front = False, window.window_id
        return True

    def _not_verified(self, window: FakeWindow) -> RawCallResult:
        """Cua 0.20.0's answer on a Mac when it can't prove it raised the window."""

        front = self.front_window()
        return RawCallResult((RawCallContent(kind="text", text="bring_to_front: not verified as frontmost"),), {
            "status": "partial", "code": "bring_to_front_exact_window_unverified", "activated": False,
            "process_activated": front.pid == window.pid,
            "exact_window_effect": {"verified": False, "focused": front is window, "frontmost_ordinary": False,
                                    "target_visible_ordinary": not (window.elsewhere or window.minimized)},
        }, True)

    def call_raw(self, name: str, arguments: dict[str, Any] | None = None, *,
                 timeout: float | None = None) -> RawCallResult:
        args = dict(arguments or {})
        recorded = {key: ("<typed>" if key in {"text", "value"} else value) for key, value in args.items()}
        self.calls.append((name, recorded))
        self.deadlines[name] = timeout
        if self.permission_denied and name not in {"start_session", "end_session"}:
            return self._error("permission_denied", "Accessibility permission is missing")
        if "element_token" in args:  # UI Automation on the control itself: no foreground needed.
            return self._by_token(name, args)
        if self.foreground_refused and name in {"bring_to_front", "click", "double_click", "right_click", "drag",
                                                "type_text", "press_key", "hotkey", "scroll"}:
            return self._error("foreground_unavailable", f"{name}: Windows kept foreground on another window")
        allowed = name == "bring_to_front" and self.allowed == self.driver_pid
        if name == "bring_to_front":
            self.allowed = 0  # Allowed once.
        if self.idle() < self.foreground_lock and args.get("window_id") != self.front and not allowed and (
                name == "bring_to_front" or args.get("delivery_mode") == "foreground"):
            return self._error("foreground_unavailable", f"{name}: Windows did not activate exact target HWND")
        if self.background_refused and args.get("delivery_mode") == "background":
            return self._error("background_unavailable", f"{name}: posted input is dropped by this window")
        if (name == "bring_to_front" or args.get("delivery_mode") == "foreground") and self.is_popup(
                int(args.get("window_id") or 0)):
            return self._error("foreground_unavailable", f"{name}: Windows did not activate exact target HWND")
        handler = getattr(self, f"_{name}", None)
        if handler is None:
            return self._error("unsupported", f"unknown tool {name}")
        window_id = int(args.get("window_id") or 0)
        if window_id in self.no_frame and (name in {"click", "double_click", "right_click", "drag"}
                                           or (name == "scroll" and "x" in args)):
            pid = next((window.pid for window in self.windows if window.window_id == window_id), 0)
            return RawCallResult((RawCallContent(kind="text", text=(
                f"No screenshot frame for window {window_id}: its latest read had no screenshot and the window "
                "changed size since the last one (or it was never captured). Call "
                f"get_window_state(pid:{pid}, window_id:{window_id}) with the default screenshot and take x,y from "
                "that image.")),), {"code": "screenshot_context_missing", "reason": "no_screenshot", "pid": pid,
                                    "window_id": window_id}, True)
        result = handler(args)
        if self.refused_after_input and name in {"click", "double_click", "right_click"}:
            return self._error("", "foreground_unavailable: exact target HWND 0x13ee or a verified same-process "
                                   "post-action window was not foreground after the click")
        return result

    @staticmethod
    def _result(structured: dict[str, Any], *, text: str = "ok", image: bytes | None = None) -> RawCallResult:
        content = [RawCallContent(kind="text", text=text)]
        if image is not None:
            content.append(RawCallContent(kind="image", data=base64.b64encode(image).decode("ascii"),
                                          mime_type="image/png"))
        return RawCallResult(tuple(content), structured, False)

    @staticmethod
    def _error(code: str, message: str) -> RawCallResult:
        return RawCallResult((RawCallContent(kind="text", text=message),), {"error": {"code": code}}, True)

    # ── Session and windows ──────────────────────────────────────────────────

    def _start_session(self, args: dict[str, Any]) -> RawCallResult:
        return self._result({"session": args.get("session"), "ok": True})

    def _end_session(self, args: dict[str, Any]) -> RawCallResult:
        return self._result({"session": args.get("session"), "ok": True})

    def _list_apps(self, _args: dict[str, Any]) -> RawCallResult:
        return self._result({"apps": [
            {"pid": pid, "name": name, "running": True, "active": any(
                window.pid == pid and window.window_id == self.front for window in self.windows)}
            for pid, name in self.apps.items()
        ] + [{"pid": 0, "name": name, "running": False, "active": False, "launch_path": launch_path}
             for name, launch_path in self.installed.items()]})

    def _list_windows(self, args: dict[str, Any]) -> RawCallResult:
        order = sorted(self.windows, key=lambda window: window.window_id != self.front)
        rows = []
        for index, window in enumerate(order):
            if (args.get("pid") and window.pid != args["pid"]) or not window.listed:
                continue
            x, y, width, height = window.bounds
            rows.append({
                "window_id": window.window_id, "pid": window.pid, "app_name": window.process, "title": window.title,
                "bounds": {"x": x, "y": y, "width": width, "height": height}, "layer": 0,
                "z_index": len(order) - index, "is_on_screen": not (window.minimized or window.elsewhere),
                "minimized": window.minimized,
            })
        return self._result({"windows": rows})

    def _launch_app(self, args: dict[str, Any]) -> RawCallResult:
        make = self.launchable.get(str(args.get("name") or ""))
        if make is None:
            return self._error("not_found", "no such app")
        self.opened_urls.extend(str(url) for url in args.get("urls") or [])
        window = make(self)
        self.windows.append(window)
        return self._result({"pid": window.pid, "name": window.process, "windows": []})

    def _bring_to_front(self, args: dict[str, Any]) -> RawCallResult:
        if not any(window.window_id == args.get("window_id") for window in self.windows):
            return self._error("not_found", "no such window")
        window = self.window(args["window_id"])
        if window.elsewhere or window.full_screen:
            return self._not_verified(window)
        window.minimized = False
        self.bring_forward(window.window_id)
        return self._result({"now_fg_hwnd": window.window_id})

    # ── Pictures ─────────────────────────────────────────────────────────────

    def picture(self, window: FakeWindow) -> bytes:
        from PIL import Image, ImageDraw

        image = Image.new("RGB", window.bitmap_size(), (0, 0, 0))
        draw = ImageDraw.Draw(image)
        drawn_width, drawn_height = window.drawn_size()
        draw.rectangle((0, 0, drawn_width - 1, drawn_height - 1), fill=(250, 250, 250))
        draw.text((10, 10), window.title, fill=(20, 20, 20))
        for control in window.controls:
            x, y, width, height = control.box
            draw.rectangle((x, y, x + width, y + height), outline=(40, 90, 160), width=2, fill=control.colour)
            draw.text((x + 6, y + 6), control.label, fill=(20, 20, 20))
        out = io.BytesIO()
        image.save(out, "PNG")
        return out.getvalue()

    def _get_window_state(self, args: dict[str, Any]) -> RawCallResult:
        if not any(window.window_id == args.get("window_id") for window in self.windows):
            return self._error("not_found", f"No window with window_id {args.get('window_id')} exists.")
        window = self.window(args["window_id"])
        if window.unreadable:
            return self._error("not_found", f"No window with window_id {window.window_id} exists. Call "
                                            f"`list_windows({{\"pid\": {window.pid}}})` for candidates.")
        taken = self.slow_keys
        while self.queued and taken > 0:
            control, keys = self.queued.pop(0)
            control.value += keys[:taken]
            if keys[taken:]:
                self.queued.insert(0, (control, keys[taken:]))
            taken -= len(keys)
        if window.minimized:
            return self._error("minimized", "screenshot unavailable: minimized window")
        if window.freezes_on_read:
            window.frozen = True
            return self._error("failed", "timeout budget ran out after 0 nodes; screenshot unavailable: window "
                                         "capture did not finish within 4s")
        if window.hangs:
            raise TimeoutError()  # As the MCP session does once the call's deadline passes.
        if window.frozen:
            return self._error("failed", "get_window_state timed out after 4s (UIA provider unresponsive on hwnd "
                                         f"0x{window.window_id:x}, class 'MSPaintApp'). Fallback options: …")
        from PIL import Image

        png = self.picture(window)
        width, height = window.bitmap_size()
        scale = min(1.0, CUA_MAX_DIMENSION / max(width, height))
        if scale < 1.0:
            with Image.open(io.BytesIO(png)) as source:
                resized = source.resize((round(width * scale), round(height * scale)))
            out = io.BytesIO()
            resized.save(out, "PNG")
            png = out.getvalue()
            self.ratios[window.pid] = width / resized.width
            width, height = resized.size
        else:
            self.ratios.pop(window.pid, None)
        query = [part.strip().casefold() for part in str(args.get("query") or "").split("|") if part.strip()]
        limit = 5000 if query else int(args.get("max_elements") or 5000)
        elements = []
        # As Cua has it: an open dialog is a window inside the window, its controls first. Cua leaves unnamed
        # containers out, so the window's own controls look as if they were in the dialog too.
        controls = sorted(window.controls, key=lambda control: not control.dialog)[:limit]
        self.reads += 1
        snapshot = f"s{self.reads:08x}"
        self.snapshots[window.window_id] = (snapshot, controls)
        if args.get("include_screenshot", True):
            self.no_frame.discard(window.window_id)
        else:
            self.no_frame.add(window.window_id)
        seen = tuple((c.role, c.label, c.value, c.box, c.dialog) for c in window.controls)
        revision, before = self.revisions.get(window.window_id, (1, seen))
        self.revisions[window.window_id] = (revision + (seen != before), seen)
        tree = [f'- Window "{window.title}"', *(['      - Window "Dialog"'] if any(c.dialog for c in controls) else [])]
        for index, control in enumerate(controls):
            if control.role in ("Text", "ToolTip"):  # Cua names these in its tree alone: nothing acts on them.
                tree.append(f'        - {control.role} "{control.label}"')
                continue
            if query and not any(part in control.label.casefold() for part in query):
                continue  # A query keeps the matches, with the indices of the whole read.
            tree.append(f'        - [{index}] {control.role} "{control.label}"')
            x, y = window.screen_point(control.box[:2])
            elements.append({
                "element_index": index, "element_token": f"{snapshot}:{index}", "role": control.role,
                "label": control.label, "depth": 1, "frame": {"x": x, "y": y, "w": control.box[2] * window.scale,
                                                             "h": control.box[3] * window.scale}, "enabled": True,
                **({"value": control.value} if control.value and not control.password else {}),
                **({"is_password": control.password} if control.role == "Edit" else {}),
            })
        # As Cua 0.64 has it: the Markdown tree alone unless the call asks for the elements too.
        shape = str(args.get("tree_format") or "markdown")
        structured = {"pid": window.pid, "window_id": window.window_id,
                      **({"elements": elements} if shape in {"elements", "both"} and not self.drops_elements else {}),
                      **({"tree_markdown": "\n".join(tree)} if shape in {"markdown", "both"} else {}),
                      "snapshot_id": snapshot, "ui_tree_revision": self.revisions[window.window_id][0]}
        if window.capture_fails:
            never = ("WGC TryGetNextFrame returned no frame within 1500 ms — DWM may not be compositing this window "
                     "(cloaked / not actually rendered). Fall through to screen-region BitBlt.")
            said = (f"Windows.Graphics.Capture fallback failed: hardware WGC failed: {never}; software WGC failed: "
                    f"{never}; desktop-region fallback failed: screen-region fallback: window is partly off-screen; "
                    "bring it fully on-screen first")
            return self._result({**structured, "screenshot_error": said}, text=f"screenshot unavailable: {said}")
        if window.wgc_fails and self.occluded(window):
            # Cua 0.64.4's answer (capture.rs, get_window_state.rs): the tree it read, and why there's no picture.
            said = (f"cannot capture occluded window 0x{window.window_id:x}: screen-region fallback contains "
                    "covering-window pixels. Call bring_to_front with this window_id and take a fresh snapshot, or "
                    "use get_desktop_state.")
            return self._result({**structured, "screenshot_error": said}, text=f"screenshot unavailable: {said}")
        return self._result({**structured, "screenshot_width": width, "screenshot_height": height},
                            image=png if args.get("include_screenshot", True) else None)

    def occluded(self, window: FakeWindow) -> bool:
        """Cua's check before it crops the screen: another window is where two of the window's middle and corners
        are."""

        x, y, width, height = window.bounds
        points = [(x + 2, y + 2), (x + width - 3, y + 2), (x + 2, y + height - 3), (x + width - 3, y + height - 3),
                  (x + width // 2, y + height // 2)]
        return sum((self.window_at(*point) or (window.window_id,))[0] != window.window_id for point in points) >= 2

    # ── Input ────────────────────────────────────────────────────────────────

    def seen_changed(self, window_id: int) -> None:
        """A read of Cua's own (another client's, say) has seen the window change since Row-Bot's last read."""

        revision, seen = self.revisions[window_id]
        self.revisions[window_id] = (revision + 1, seen)

    def _by_token(self, name: str, args: dict[str, Any]) -> RawCallResult:
        """An action on a control of the window's latest read (UI Automation, as Cua 0.64 does it on Windows): no
        pointer, no focus change, whichever window is in front, and refused once a read has seen the window change
        since the read it was planned on."""

        window_id = int(args.get("window_id") or 0)
        snapshot, index = str(args["element_token"]).split(":")
        latest = self.snapshots.get(window_id)
        if latest is None or latest[0] != snapshot:
            return self._error("stale_element_token", f"element_token {args['element_token']} is not in the "
                                                      "window's latest snapshot")
        if "ui_tree_revision" in args and args["ui_tree_revision"] != self.revisions[window_id][0]:
            return self._error("stale_revision", "the window's tree changed since that read")
        control = latest[1][int(index)]
        if name == "set_value":
            if control.keys_only or control.role not in {"Edit", "ComboBox", "Document", "AXTextField"}:
                return self._error("pattern_unavailable", "the element has no UIA ValuePattern")
            control.value = str(args.get("value") or "")
        elif name in {"click", "double_click", "right_click"}:
            if control.on_click is not None:
                control.on_click(self, self.window(window_id))
        else:
            return self._error("unsupported", f"{name} by element_token")
        self.inputs.append({"kind": name, "token": True, "window_id": window_id, "control": control.label,
                            "delivery": None})
        return self._result({"effect": "invoked"})

    def _to_screen(self, args: dict[str, Any], x_key: str = "x", y_key: str = "y") -> tuple[float, float]:
        window = self.window(args["window_id"])
        ratio = self.ratios.get(window.pid, 1.0)
        # Cua truncates the scaled point to whole pixels before mapping it.
        return window.cua_screen_point((int(float(args[x_key]) * ratio), int(float(args[y_key]) * ratio)))

    def _land(self, kind: str, screen: tuple[float, float], args: dict[str, Any]) -> RawCallResult:
        """Real input lands in the front window, at a screen point (the pointer goes there first)."""

        screen = (screen[0] + self.pointer_drift[0], screen[1] + self.pointer_drift[1])
        # Cua 0.64 puts the pointer back where it was once its input is done: it says where it clicked instead.
        self._activate(args)
        target = self.window(self._target(args))
        local = target.local_point(screen)
        hit = next((control for control in target.controls if control.takes(local)), None)
        self.inputs.append({"kind": kind, "screen": screen, "window_id": target.window_id,
                            "control": hit.label if hit else "", "delivery": args.get("delivery_mode")})
        if hit is not None:
            self.focused = hit
            if hit.on_click is not None and kind in {"click", "double_click"}:
                hit.on_click(self, target)
        return self._result({"effect": "unverifiable"},
                            text=f"Sent, effect not verified: Sent {kind.replace('_', ' ')} via SendInput to pid "
                                 f"{target.pid} at ({int(screen[0])},{int(screen[1])}) "
                                 f"(delivery_mode:{args.get('delivery_mode') or 'background'}).")

    def _target(self, args: dict[str, Any]) -> int:
        """Foreground input goes to the window in front; Cua's background delivery to the window it names."""

        return int(args["window_id"]) if args.get("delivery_mode") == "background" else self.front

    def _activate(self, args: dict[str, Any]) -> None:
        """Cua's foreground input first makes its window the one in front (an open flyout of it closes)."""

        if args.get("delivery_mode") == "foreground" and any(
                window.window_id == self.front and window.light_dismiss for window in self.windows):
            self.bring_forward(int(args["window_id"]))

    def _click(self, args: dict[str, Any]) -> RawCallResult:
        return self._land("click", self._to_screen(args), args)

    def _double_click(self, args: dict[str, Any]) -> RawCallResult:
        return self._land("double_click", self._to_screen(args), args)

    def _right_click(self, args: dict[str, Any]) -> RawCallResult:
        return self._land("right_click", self._to_screen(args), args)

    def _drag(self, args: dict[str, Any]) -> RawCallResult:
        start, end = self._to_screen(args, "from_x", "from_y"), self._to_screen(args, "to_x", "to_y")
        self.inputs.append({"kind": "drag", "screen": start, "end": end, "window_id": self.front,
                            "delivery": args.get("delivery_mode")})
        return self._result({"effect": "unverifiable"})

    def _type_text(self, args: dict[str, Any]) -> RawCallResult:
        self.typed.append((self._target(args), str(args.get("text") or "")))
        if self.focused is not None:
            text = str(args.get("text") or "")
            self.focused.value += self.garble(text) if self.garble else text
        self.inputs.append({"kind": "type", "window_id": self._target(args), "delivery": args.get("delivery_mode")})
        return self._result({"effect": "unverifiable"})

    def _press_key(self, args: dict[str, Any]) -> RawCallResult:
        self._activate(args)
        self.inputs.append({"kind": "key", "keys": [args.get("key")], "window_id": self._target(args),
                            "delivery": args.get("delivery_mode")})
        self._keys_did([args.get("key")])
        return self._result({"effect": "unverifiable"})

    def _invoke_menu(self, args: dict[str, Any]) -> RawCallResult:
        window = self.window(args["window_id"])
        path = " > ".join(args.get("path") or [])
        if window.menu.get(path) is None:
            # As Cua 0.64.4 says it on a Mac (recorded 21 Dec), with no error code.
            there = ", ".join(dict.fromkeys(f'"{item.split(" > ")[1]}"' for item in window.menu if " > " in item))
            return RawCallResult((RawCallContent(kind="text", text=f'invoke_menu: path segment 1 was not found. '
                                                 f'Items there: {there}'),), {}, True)
        self._activate(args)
        self.inputs.append({"kind": "menu", "path": list(args["path"]), "window_id": window.window_id})
        does = window.menu[path]
        assert does is not None
        does(self, window)
        return self._result({"invoked": True})

    def _hotkey(self, args: dict[str, Any]) -> RawCallResult:
        if self.no_shortcut:
            return self._error("failed", "could not find a UIA AcceleratorKey matching " + "+".join(args.get("keys") or []))
        self._activate(args)
        self.inputs.append({"kind": "key", "keys": list(args.get("keys") or []), "window_id": self._target(args),
                            "delivery": args.get("delivery_mode")})
        self._keys_did(list(args.get("keys") or []))
        return self._result({"effect": "unverifiable"})

    def _scroll(self, args: dict[str, Any]) -> RawCallResult:
        window = next((window for window in self.windows if window.window_id == self._target(args)), None)
        for area in window.scroll_areas if window else []:
            if area.page:  # The page, even where a dialog over it was aimed at (the Studio run, 21 Dec).
                area.scroll(str(args.get("direction")), int(args.get("amount") or 1))
        self.inputs.append({"kind": "scroll", "direction": args.get("direction"), "amount": args.get("amount"),
                            "window_id": self._target(args), "delivery": args.get("delivery_mode")})
        return self._result({"effect": "unverifiable"})


class FakeClock:
    """Computer use's clock and waits: a wait moves time on at once (``meanwhile`` hears each one), and the
    watch that ends a pause by itself is kept to run when a test says so."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now
        self.meanwhile: Callable[[float], None] | None = None
        self.cancelled = False
        self.watches: list[Callable[[], None]] = []

    def __call__(self) -> float:
        return self.now

    def wait(self, seconds: float) -> bool:
        self.now += seconds
        if self.meanwhile is not None:
            self.meanwhile(self.now)
        return self.cancelled

    def spawn(self, work: Callable[[], None]) -> None:
        self.watches.append(work)


class FakeBar:
    """The Stop bar without a window: what it was told, and the person's hand on the mouse."""

    instances: list["FakeBar"] = []

    def __init__(self, *, on_stop: Callable[[str], None], on_input: Callable[[str], None],
                 leave_copies: Callable[[bool], None] = lambda _leave: None) -> None:
        self.on_stop, self.on_input, self.leave_copies = on_stop, on_input, leave_copies
        self.shown: list[str] = []
        self.avoided: list[tuple[float, float]] = []
        self.busy_flags: list[bool] = []
        self.closed = False
        self.pid = 0
        self.reach: bool | None = True  # A Stop shows on the desktop in view.
        FakeBar.instances.append(self)

    def show(self, words: str, near: Any = None) -> None:
        self.shown.append(words)

    def busy(self, flag: bool) -> None:
        self.busy_flags.append(flag)

    def avoid(self, point: tuple[float, float]) -> None:
        self.avoided.append(point)

    def close(self) -> None:
        self.closed = True

    def person_moves_the_mouse(self) -> None:
        self.on_input("mouse")

    def press(self, by: str = "button") -> None:
        self.on_stop(by)
