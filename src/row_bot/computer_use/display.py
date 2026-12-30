"""How a window sits on its display, from Windows itself (Windows only); and the main display's size (Windows and
macOS), for placing what is done on a screen recording (C9).

Cua Driver works in physical pixels. A Row-Bot process isn't DPI aware by
default, so Windows would answer it in scaled ("logical") pixels; every call
here runs with the calling thread set to per-monitor DPI awareness (v2), the
way Cua and the Stop bar see the screen, and puts the thread back after.
"""

from __future__ import annotations

import io
import logging
import re
import sys
import threading
import time
import unicodedata
from pathlib import Path
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from row_bot.computer_use import captures
from row_bot.computer_use.screen import Scaling

logger = logging.getLogger(__name__)

_PER_MONITOR_AWARE_V2 = -4
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_MONITOR_DEFAULTTONEAREST = 2
_SMTO_ABORTIFHUNG = 2
_ERROR_TIMEOUT = 1460


@dataclass(frozen=True)
class WindowDisplay:
    """A window's rectangle and frame on screen (physical pixels) and its DPI against its monitor's."""

    rect: tuple[int, int, int, int]  # left, top, right, bottom, invisible border included
    frame: tuple[int, int, int, int]  # left, top, right, bottom as drawn (DWM's extended frame)
    window_dpi: int
    monitor_dpi: int

    @property
    def scaling(self) -> Scaling:
        scale = self.monitor_dpi / self.window_dpi if self.window_dpi > 0 and self.monitor_dpi > 0 else 1.0
        return Scaling(scale=scale, border=(float(self.frame[0] - self.rect[0]), float(self.frame[1] - self.rect[1])))

    def words(self) -> str:
        return (f"rect {self.rect}, frame {self.frame}, window DPI {self.window_dpi}, "
                f"monitor DPI {self.monitor_dpi} (scale {self.scaling.scale:g})")


@contextmanager
def _physical() -> Iterator[object]:
    import ctypes

    user32 = ctypes.windll.user32
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    previous = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(_PER_MONITOR_AWARE_V2))
    try:
        yield user32
    finally:
        if previous:
            user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(previous))


def window_display(window_id: int) -> WindowDisplay | None:
    """The window's rectangle, frame and DPIs, or None (not Windows, or no such window)."""

    if sys.platform != "win32" or not window_id:
        return None
    import ctypes
    from ctypes import wintypes

    try:
        with _physical() as user32:
            hwnd = wintypes.HWND(window_id)
            if not user32.IsWindow(hwnd):
                return None
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return None
            frame = wintypes.RECT()
            if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(frame),
                                                          ctypes.sizeof(frame)) != 0:
                frame = rect
            user32.MonitorFromWindow.restype = wintypes.HMONITOR
            monitor = user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
            dpi_x, dpi_y = ctypes.c_uint(), ctypes.c_uint()
            if ctypes.windll.shcore.GetDpiForMonitor(monitor, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) != 0:
                return None
            window_dpi = int(user32.GetDpiForWindow(hwnd))
    except (AttributeError, OSError):
        logger.debug("Windows didn't say how window %s sits on its display", window_id, exc_info=True)
        return None
    return WindowDisplay((rect.left, rect.top, rect.right, rect.bottom),
                         (frame.left, frame.top, frame.right, frame.bottom), window_dpi, int(dpi_x.value))


def answers(window_id: int, wait_ms: int = 250) -> bool:
    """Whether the window's app takes messages now: an app that is busy or frozen doesn't. True off Windows, and
    when Windows can't say. Windows itself says "not responding" only after five seconds."""

    if sys.platform != "win32" or not window_id:
        return True
    import ctypes
    from ctypes import wintypes

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        hwnd, reply = wintypes.HWND(window_id), ctypes.c_size_t()
        ctypes.set_last_error(0)
        if user32.SendMessageTimeoutW(hwnd, 0, 0, 0, _SMTO_ABORTIFHUNG, wait_ms, ctypes.byref(reply)):
            return True
        return ctypes.get_last_error() != _ERROR_TIMEOUT and not user32.IsHungAppWindow(hwnd)
    except (AttributeError, OSError):
        logger.debug("Windows didn't say whether window %s answers", window_id, exc_info=True)
        return True


def main_display_size() -> tuple[float, float] | None:
    """The main display's size, in the screen's own coordinates (Cua's): physical pixels on Windows, points on
    macOS; it starts at 0, 0. None elsewhere, or when the system doesn't say. A screen recording is of this display."""

    if sys.platform == "win32":
        try:
            with _physical() as user32:
                width, height = int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
        except (AttributeError, OSError):
            return None
        return (float(width), float(height)) if width > 0 and height > 0 else None
    if sys.platform == "darwin":
        import ctypes

        class _Rect(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double), ("width", ctypes.c_double),
                        ("height", ctypes.c_double)]

        try:
            graphics = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            graphics.CGMainDisplayID.restype = ctypes.c_uint32
            graphics.CGDisplayBounds.restype = _Rect
            graphics.CGDisplayBounds.argtypes = [ctypes.c_uint32]
            bounds = graphics.CGDisplayBounds(graphics.CGMainDisplayID())
        except (AttributeError, OSError):
            return None
        return (float(bounds.width), float(bounds.height)) if bounds.width > 0 and bounds.height > 0 else None
    return None


@dataclass(frozen=True)
class InView:
    """A window as the person sees it now: its box (left, top, width, height; None when it's closed, minimized or on
    another desktop) and the app whose window lies over one of the places asked about ("" when it has no name, None
    when nothing does)."""

    box: tuple[float, float, float, float] | None
    covered_by: str | None = None


# Buddy and its stage lie over every app, let clicks through and move out of the way: they cover nothing.
_OWN_LAYERS = captures.OWN_LAYERS


def window_in_view(window_id: int, pid: int, places: Iterable[tuple[float, float]]) -> InView | None:
    """Where an app's window is, and what lies over *places* in it (screen units). None: the system doesn't say."""

    if sys.platform == "win32":
        return _window_in_view_windows(window_id, pid, list(places))
    if sys.platform == "darwin":
        try:
            import Quartz

            rows = Quartz.CGWindowListCopyWindowInfo(
                Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, 0)
        except Exception:
            logger.debug("macOS didn't list its windows", exc_info=True)
            return None
        return mac_window_in_view(rows or (), window_id, pid, list(places))
    return None


def mac_window_in_view(rows: Iterable[Any], window_id: int, pid: int, places: list[tuple[float, float]]) -> InView:
    """``window_in_view`` from macOS's windows on the desktop in view, front to back."""

    covered: str | None = None
    for row in rows:
        bounds = row.get("kCGWindowBounds") or {}
        box = tuple(float(bounds.get(key) or 0) for key in ("X", "Y", "Width", "Height"))
        if int(row.get("kCGWindowNumber") or 0) == window_id:
            return InView(box, covered)
        # Layer 0: the apps' windows. Buddy's stage, the menu bar and the Dock are above it.
        if (covered is None and not row.get("kCGWindowLayer") and int(row.get("kCGWindowOwnerPID") or 0) != pid
                and float(row.get("kCGWindowAlpha", 1) or 0) > 0
                and any(0 <= x - box[0] < box[2] and 0 <= y - box[1] < box[3] for x, y in places)):
            covered = " ".join(str(row.get("kCGWindowOwnerName") or "").split())[:60]
    return InView(None)


def _window_in_view_windows(window_id: int, pid: int, places: list[tuple[float, float]]) -> InView | None:
    import ctypes
    from ctypes import wintypes

    try:
        user32 = ctypes.WinDLL("user32")
        for ask in (user32.IsWindow, user32.IsWindowVisible, user32.IsIconic):
            ask.argtypes = [wintypes.HWND]
        if not user32.IsWindow(window_id) or not user32.IsWindowVisible(window_id) or user32.IsIconic(window_id):
            return InView(None)
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    except (AttributeError, OSError):
        return None
    here = window_display(window_id)
    if here is None:
        return None
    left, top, right, bottom = here.frame
    box = (float(left), float(top), float(right - left), float(bottom - top))
    for place in places:
        found = window_at(*place)
        if found is None or found[0] == window_id or found[1] == pid:
            continue
        title = ctypes.create_unicode_buffer(200)
        user32.GetWindowTextW(found[0], title, 200)
        if title.value.casefold() not in _OWN_LAYERS:
            return InView(box, app_name(found[1]))
    return InView(box)


def window_at(x: float, y: float) -> tuple[int, int] | None:
    """The top-level window real mouse input at a screen point (physical pixels) lands in, and its process id.

    Windows skips a window that lets clicks through (a click-through overlay), as the mouse does. None off
    Windows, or when Windows doesn't say.
    """

    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    try:
        with _physical():
            user32 = ctypes.WinDLL("user32")  # Its own function objects: their types touch no other caller.
            user32.WindowFromPoint.restype = wintypes.HWND
            user32.WindowFromPoint.argtypes = [wintypes.POINT]
            user32.GetAncestor.restype = wintypes.HWND
            user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
            hit = user32.WindowFromPoint(wintypes.POINT(round(x), round(y)))
            root = user32.GetAncestor(hit, 2) if hit else None  # GA_ROOT
            if not root:
                return None
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            user32.GetWindowThreadProcessId(root, ctypes.byref(pid))
    except (AttributeError, OSError):
        return None
    return int(root), int(pid.value)


# Windows' own apps whose files don't say the name people know.
_KNOWN_NAMES = {"mspaint": "Paint", "notepad": "Notepad", "explorer": "File Explorer", "cmd": "Command Prompt",
                "powershell": "Windows PowerShell", "pwsh": "PowerShell", "windowsterminal": "Windows Terminal",
                "msedge": "Microsoft Edge", "systemsettings": "Settings", "snippingtool": "Snipping Tool"}
# What a file says when it names its framework or its host, not the app.
_NOT_A_NAME = frozenset({"electron", "application", "application frame host"})


def known_name(app: str) -> str:
    """The name people know one of Windows' own apps by, for its program's name ("mspaint"), else *app*."""

    return _KNOWN_NAMES.get(re.sub(r"\.exe$", "", app.strip().casefold()), app)


def is_known_name(name: str) -> bool:
    """Whether *name* is one that only Windows' own programs go by here."""

    plain = " ".join(unicodedata.normalize("NFKC", name).casefold().split())
    return plain in {known.casefold() for known in _KNOWN_NAMES.values()}


def owner_of(window_id: int) -> int:
    """Windows: the window another one belongs to (a dialog's own app window), whatever process shows it; 0 for
    none, and on a Mac."""

    if sys.platform != "win32":
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        user32.GetWindow.restype = wintypes.HWND
        user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
        return int(user32.GetWindow(window_id, 4) or 0)  # GW_OWNER
    except Exception:
        logger.debug("Could not read a window's owner", exc_info=True)
        return 0


def is_popup(window_id: int) -> bool:
    """Windows: whether a window is a popup without a title bar (a menu, a flyout), which Windows doesn't make the
    window in front; False for any other window, and off Windows."""

    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        style = user32.GetWindowLongW(window_id, -16) & 0xFFFFFFFF  # GWL_STYLE
    except Exception:
        logger.debug("Could not read a window's style", exc_info=True)
        return False
    caption = 0x00C00000  # WS_CAPTION
    return bool(style & 0x80000000) and style & caption != caption  # WS_POPUP


# A dropdown's open list, by its window class: Windows' own combo box list ("ComboLBox"), a list box an app shows as
# one (Office's "REListBox20W", style LBS_COMBOBOX), or a class that says it ("…DropDown…").
_LIST_CLASS = re.compile(r"listbox|combolbox|dropdown", re.IGNORECASE)
_WS_POPUP, _WS_CAPTION, _WS_EX_TOOLWINDOW = 0x80000000, 0x00C00000, 0x00000080


def dropdown_kind(class_name: str, style: int, ex_style: int) -> str:
    """What a top-level window may be to a dropdown: "list" when its class says it is a list (a dropdown's open
    list), "popup" when it is a popup or tool window without a title bar (which may be one, as anything else an app
    shows next to a control), else ""."""

    if _LIST_CLASS.search(class_name or ""):
        return "list"
    if style & _WS_CAPTION != _WS_CAPTION and (style & _WS_POPUP or ex_style & _WS_EX_TOOLWINDOW):
        return "popup"
    return ""


def dropdown_list_kind(window_id: int) -> str:
    """Windows: ``dropdown_kind`` of a window, from its class and styles; "" off Windows and when Windows can't say."""

    if sys.platform != "win32" or not window_id:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        name = ctypes.create_unicode_buffer(256)
        if not user32.GetClassNameW(window_id, name, 256):
            return ""
        style = user32.GetWindowLongW(window_id, -16) & 0xFFFFFFFF  # GWL_STYLE
        ex_style = user32.GetWindowLongW(window_id, -20) & 0xFFFFFFFF  # GWL_EXSTYLE
    except Exception:
        logger.debug("Could not read a window's class", exc_info=True)
        return ""
    return dropdown_kind(name.value, style, ex_style)


# Windows' own lists and trees, which take no text: letters typed there only pick an item, and a new name gets an "Edit"
# of its own. File Explorer's file list is a DirectUIHWND, but Windows can also draw a text box inside one with no window
# of its own (a search box), so that class only makes a list likely.
_LISTS = frozenset({"syslistview32", "systreeview32", "listbox"})


def list_class(class_name: str) -> str:
    """What a control's window class says: "list" (or a tree) takes no text, "maybe" is likely one, "" isn't one."""

    name = class_name.casefold()
    return "list" if name in _LISTS else "maybe" if name == "directuihwnd" else ""


def list_kind(window_id: int) -> str:
    """Windows: whether a control is a list, as list_class says it; "" off Windows and when Windows can't say."""

    if sys.platform != "win32" or not window_id:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        name = ctypes.create_unicode_buffer(256)
        return list_class(name.value) if user32.GetClassNameW(window_id, name, 256) else ""
    except Exception:
        logger.debug("Could not read a control's class", exc_info=True)
        return ""


# List box messages (below WM_USER, so Windows itself carries them and their text and rectangles between processes).
_LB_GETTEXT, _LB_GETTEXTLEN, _LB_GETCOUNT, _LB_GETTOPINDEX, _LB_GETITEMRECT = 0x0189, 0x018A, 0x018B, 0x018E, 0x0198
_LBS_OWNERDRAW, _LBS_HASSTRINGS = 0x0030, 0x0040
_LIST_WAIT_MS = 200
_MOST_LIST_ITEMS = 60


def list_items(window_id: int) -> list[tuple[str, tuple[int, int, int, int]]] | None:
    """Windows: the items a dropdown's open list shows now (a list box: Windows' own, or Office's), each with its
    rectangle on screen (left, top, right, bottom, physical pixels), top to bottom; None when the window isn't a
    list box that answers with items, holds no words (an owner-drawn list without strings), or doesn't answer within
    ``_LIST_WAIT_MS`` a message; and off Windows. Nothing escapes: any failure is None."""

    if sys.platform != "win32" or not window_id:
        return None
    import ctypes
    from ctypes import wintypes

    try:
        with _physical():
            user32 = ctypes.WinDLL("user32")  # Its own function objects: their types touch no other caller.
            user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
            user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p,
                                                   ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]
            user32.GetWindowLongW.restype = ctypes.c_long
            user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            user32.MapWindowPoints.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_void_p, ctypes.c_uint]
            hwnd = wintypes.HWND(window_id)

            def send(message: int, wparam: int = 0, lparam: Any = None) -> int | None:
                out = ctypes.c_size_t()
                if not user32.SendMessageTimeoutW(hwnd, message, wparam, lparam, _SMTO_ABORTIFHUNG, _LIST_WAIT_MS,
                                                  ctypes.byref(out)):
                    return None
                return ctypes.c_ssize_t(out.value).value

            style = user32.GetWindowLongW(hwnd, -16) & 0xFFFFFFFF
            if style & _LBS_OWNERDRAW and not style & _LBS_HASSTRINGS:
                return None  # Its items are the app's data, not words.
            count, top = send(_LB_GETCOUNT), send(_LB_GETTOPINDEX)
            client = wintypes.RECT()
            if not count or top is None or count < 0 or top < 0 or not user32.GetClientRect(hwnd,
                                                                                                 ctypes.byref(client)):
                return None
            items: list[tuple[str, tuple[int, int, int, int]]] = []
            for index in range(top, min(count, top + _MOST_LIST_ITEMS)):
                rect = wintypes.RECT()
                if send(_LB_GETITEMRECT, index, ctypes.cast(ctypes.byref(rect), ctypes.c_void_p)) in {None, -1}:
                    return None
                if rect.top >= client.bottom:
                    break  # Past the part that shows.
                length = send(_LB_GETTEXTLEN, index)
                if length is None or length < 0:
                    return None
                text = ctypes.create_unicode_buffer(min(length, 1024) + 1)
                if length > 1024 or send(_LB_GETTEXT, index, ctypes.cast(text, ctypes.c_void_p)) in {None, -1}:
                    return None
                corners = (wintypes.POINT * 2)(wintypes.POINT(rect.left, rect.top),
                                               wintypes.POINT(rect.right, min(rect.bottom, client.bottom)))
                user32.MapWindowPoints(hwnd, None, ctypes.cast(corners, ctypes.c_void_p), 2)
                items.append((text.value, (corners[0].x, corners[0].y, corners[1].x, corners[1].y)))
    except Exception:
        logger.debug("Could not read a dropdown's list", exc_info=True)
        return None
    return items


def takes_input(window_id: int) -> bool:
    """Windows: whether a window takes the mouse and keyboard; it doesn't while a dialog of its own waits."""

    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        user32.IsWindow.argtypes = user32.IsWindowEnabled.argtypes = [wintypes.HWND]
        return bool(user32.IsWindowEnabled(window_id)) or not user32.IsWindow(window_id)
    except Exception:
        logger.debug("Could not read whether a window takes input", exc_info=True)
        return True


def mac_waits_for(pid: int, window_id: int) -> str:
    """macOS: what keeps a window from taking clicks, as Accessibility tells it: "modal" while another window of its
    app is modal (an app-modal panel or alert: AXModal), "sheet" while a sheet is open on it. "" when nothing does,
    off a Mac, and when Accessibility can't say (not allowed, the window not found): the window is taken to take
    input, as Windows' check does when Windows doesn't say."""

    if sys.platform != "darwin" or pid <= 0 or not window_id:
        return ""
    try:
        return _mac_waits_for(pid, window_id)
    except Exception:
        logger.debug("Could not read whether a Mac window takes input", exc_info=True)
        return ""


def _mac_waits_for(pid: int, window_id: int) -> str:  # pragma: no cover  # needs a Mac
    """The app's own windows (AXWindows) only, not the element scan ``_mac_window`` does: it runs before every
    action. A window on another desktop isn't listed there, so it is taken to take input."""

    import ctypes
    import ctypes.util

    pointer, number = ctypes.c_void_p, ctypes.c_uint32
    ax = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation"))
    ax.AXIsProcessTrusted.restype = ctypes.c_bool
    if not ax.AXIsProcessTrusted():
        return ""
    ax.AXUIElementCreateApplication.restype, ax.AXUIElementCreateApplication.argtypes = pointer, [ctypes.c_int32]
    ax.AXUIElementSetMessagingTimeout.restype = ctypes.c_int32
    ax.AXUIElementSetMessagingTimeout.argtypes = [pointer, ctypes.c_float]
    ax.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
    ax.AXUIElementCopyAttributeValue.argtypes = [pointer, pointer, ctypes.POINTER(pointer)]
    ax._AXUIElementGetWindow.restype = ctypes.c_int32
    ax._AXUIElementGetWindow.argtypes = [pointer, ctypes.POINTER(number)]
    cf.CFStringCreateWithCString.restype, cf.CFStringCreateWithCString.argtypes = pointer, [pointer, ctypes.c_char_p,
                                                                                            number]
    cf.CFRelease.argtypes = [pointer]
    cf.CFGetTypeID.restype, cf.CFGetTypeID.argtypes = ctypes.c_ulong, [pointer]
    cf.CFArrayGetTypeID.restype = cf.CFBooleanGetTypeID.restype = ctypes.c_ulong
    cf.CFArrayGetCount.restype, cf.CFArrayGetCount.argtypes = ctypes.c_long, [pointer]
    cf.CFArrayGetValueAtIndex.restype, cf.CFArrayGetValueAtIndex.argtypes = pointer, [pointer, ctypes.c_long]
    cf.CFBooleanGetValue.restype, cf.CFBooleanGetValue.argtypes = ctypes.c_bool, [pointer]
    cf.CFEqual.restype, cf.CFEqual.argtypes = ctypes.c_bool, [pointer, pointer]
    held: list[Any] = []  # Everything created or copied here, released at the end.

    def text(value: str) -> Any:
        made = cf.CFStringCreateWithCString(None, value.encode(), 0x08000100)  # UTF-8
        held.append(made)
        return made

    def copy(element: Any, name: str) -> Any:
        value = pointer()
        if ax.AXUIElementCopyAttributeValue(element, text(name), ctypes.byref(value)) != 0 or not value.value:
            return None
        held.append(value.value)
        return value.value

    def items(array: Any) -> list[Any]:  # Borrowed from the array, which is held.
        if array is None or cf.CFGetTypeID(array) != cf.CFArrayGetTypeID():
            return []
        return [cf.CFArrayGetValueAtIndex(array, index) for index in range(min(cf.CFArrayGetCount(array), 64))]

    def flag(element: Any, name: str) -> bool:
        value = copy(element, name)
        return value is not None and cf.CFGetTypeID(value) == cf.CFBooleanGetTypeID() and cf.CFBooleanGetValue(value)

    app = ax.AXUIElementCreateApplication(pid)
    if not app:
        return ""
    held.append(app)
    try:
        ax.AXUIElementSetMessagingTimeout(app, 0.5)  # A hung app doesn't hold the action for long.
        target, modal = None, False
        for element in items(copy(app, "AXWindows")):
            found = number(0)
            if ax._AXUIElementGetWindow(element, ctypes.byref(found)) == 0 and found.value == window_id:
                target = element
            elif flag(element, "AXModal") and not flag(element, "AXMinimized"):
                modal = True
        if target is None:
            return ""
        if modal:
            return "modal"
        sheet = text("AXSheet")
        if items(copy(target, "AXSheets")) or any(
                cf.CFEqual(role, sheet) for role in (copy(child, "AXRole") for child in items(copy(target, "AXChildren")))
                if role is not None):
            return "sheet"
        return ""
    finally:
        for value in reversed(held):
            cf.CFRelease(value)


def app_name(pid: int) -> str:
    """The name a process's own file gives its app ("Microsoft Edge" for msedge.exe), or "" when it says none
    (and off Windows)."""

    if sys.platform != "win32":
        return ""
    import ctypes
    from ctypes import wintypes

    try:
        kernel32, version = ctypes.WinDLL("kernel32"), ctypes.WinDLL("version")
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                        ctypes.POINTER(wintypes.DWORD)]
        process = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not process:
            return ""
        path, length = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        try:
            if not kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(length)):
                return ""
        finally:
            kernel32.CloseHandle(process)
        size = version.GetFileVersionInfoSizeW(path.value, None)
        data = ctypes.create_string_buffer(size) if size else None
        if data is None or not version.GetFileVersionInfoW(path.value, 0, size, data):
            return ""
        value, count = ctypes.c_void_p(), wintypes.UINT()
        if not (version.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(value), ctypes.byref(count))
                and count.value >= 4):
            return ""
        language, codepage = (ctypes.c_uint16 * 2).from_address(value.value)
        where = f"\\StringFileInfo\\{language:04x}{codepage:04x}\\FileDescription"
        if not (version.VerQueryValueW(data, where, ctypes.byref(value), ctypes.byref(count)) and count.value):
            return ""
        said = " ".join(ctypes.wstring_at(value.value, count.value).split("\0")[0].split())
    except (AttributeError, OSError, ValueError):
        return ""
    if len(said) > 40 or said.casefold() in _NOT_A_NAME or said.casefold().endswith((".exe", ".dll")):
        return ""
    return said


def foreground() -> tuple[int, int, int] | None:
    """The foreground window (its top-level window), its process id and the window that has the keyboard focus
    in it (0 when Windows doesn't say), or None off Windows."""

    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    try:
        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetAncestor.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        window = user32.GetForegroundWindow()
        root = user32.GetAncestor(window, 2) if window else None  # GA_ROOT
        if not root:
            return None
        pid = wintypes.DWORD()
        thread = user32.GetWindowThreadProcessId(root, ctypes.byref(pid))

        class _GuiThreadInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                        ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND),
                        ("hwndMenuOwner", wintypes.HWND), ("hwndMoveSize", wintypes.HWND),
                        ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]

        info = _GuiThreadInfo(cbSize=ctypes.sizeof(_GuiThreadInfo))
        focus = int(info.hwndFocus or 0) if user32.GetGUIThreadInfo(thread, ctypes.byref(info)) else 0
    except (AttributeError, OSError):
        return None
    return int(root), int(pid.value), focus


def window_title(window_id: int) -> str:
    """Windows: a window's title; "" when it has none, and off Windows."""

    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        text = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(window_id, text, len(text))
        return text.value
    except (AttributeError, OSError):
        return ""


def titled_window_of(pid: int) -> str:
    """Windows: the title of process *pid*'s first visible top-level window that has one; "" when none, and off
    Windows. Never raises."""

    if sys.platform != "win32" or pid <= 0:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        found: list[str] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(hwnd: int, _lparam: int) -> bool:
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid and user32.IsWindowVisible(hwnd):
                text = ctypes.create_unicode_buffer(256)
                if user32.GetWindowTextW(hwnd, text, len(text)) and text.value.strip():
                    found.append(text.value)
                    return False
            return True

        user32.EnumWindows(visit, 0)
        return found[0] if found else ""
    except (AttributeError, OSError, ValueError):
        return ""


def process_name(pid: int) -> str:
    """A process's program ("pythonw.exe"); "" when it can't be told."""

    try:
        import psutil

        return str(psutil.Process(pid).name())
    except Exception:
        return ""


def idle_seconds() -> float | None:
    """Windows: seconds since the last mouse or keyboard input on this desktop (``GetLastInputInfo``), anyone's;
    None off Windows, or when Windows doesn't say."""

    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class _LastInput(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    try:
        user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        kernel32.GetTickCount.restype = wintypes.DWORD
        info = _LastInput(cbSize=ctypes.sizeof(_LastInput))
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        return ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000  # Both wrap after 49.7 days.
    except (AttributeError, OSError):
        return None


# SendInput: real input, as a hand on the mouse and keyboard gives it (the Stop bar knows it as injected).
_MOVE, _LEFT_DOWN, _LEFT_UP, _ABSOLUTE, _VIRTUAL_DESK = 0x0001, 0x0002, 0x0004, 0x8000, 0x4000
_KEY_UP, _UNICODE = 0x0002, 0x0004
_VK_RETURN, _VK_TAB = 0x0D, 0x09
# Moves between a drag's press and release, and the time between them: an app that draws from the pointer's
# path (Paint's canvas) sees a stroke, which a press and a release alone, or posted messages, don't make.
DRAG_STEPS = 20
DRAG_STEP_SECONDS = 0.015
# Characters go in batches; before each, the caller checks that the same field still has the keyboard (and
# that the person hasn't pressed Stop): real keys go to whatever is in front.
CHARACTERS_PER_BATCH = 16


def _send(events: list[tuple[str, tuple[int, ...]]]) -> bool:
    """Send ``("mouse", (dx, dy, flags[, wheel]))`` and ``("key", (vk, scan, flags))`` events; True when Windows
    took all."""

    import ctypes
    from ctypes import wintypes

    class _Mouse(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _Key(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _Union(ctypes.Union):
        _fields_ = [("mi", _Mouse), ("ki", _Key)]

    class _Input(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _Union)]

    batch = (_Input * len(events))()
    for item, (kind, values) in zip(batch, events):
        if kind == "mouse":
            wheel = values[3] if len(values) > 3 else 0
            item.type, item.u.mi = 0, _Mouse(values[0], values[1], wheel & 0xFFFFFFFF, values[2], 0, 0)
        else:
            item.type, item.u.ki = 1, _Key(values[0], values[1], values[2], 0, 0)
    user32 = ctypes.WinDLL("user32")
    user32.SendInput.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_int]
    return user32.SendInput(len(events), batch, ctypes.sizeof(_Input)) == len(events)


def drag(start: tuple[float, float], end: tuple[float, float], before_press: Callable[[], bool] = lambda: True,
         sleep: Callable[[float], None] = time.sleep) -> str:
    """A real left-button drag between screen points (physical pixels): the pointer to the start, press, move
    there in steps, release. ``"done"`` when Windows took every event, ``"not_pressed"`` when *before_press*
    (asked with the pointer at the start) said no, else ``"refused"`` (and off Windows)."""

    if sys.platform != "win32":
        return "refused"
    try:
        with _physical() as user32:
            left, top = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)  # the virtual screen
            width, height = max(user32.GetSystemMetrics(78), 2), max(user32.GetSystemMetrics(79), 2)

            def mouse(point: tuple[float, float], flags: int) -> list[tuple[str, tuple[int, ...]]]:
                x = round((point[0] - left) * 65535 / (width - 1))
                y = round((point[1] - top) * 65535 / (height - 1))
                return [("mouse", (x, y, flags | _MOVE | _ABSOLUTE | _VIRTUAL_DESK))]

            if not _send(mouse(start, 0)):
                return "refused"
            if not before_press():
                return "not_pressed"
            if not _send(mouse(start, _LEFT_DOWN)):
                return "refused"
            took = True
            for step in range(1, DRAG_STEPS + 1):
                sleep(DRAG_STEP_SECONDS)
                fraction = step / DRAG_STEPS
                took = _send(mouse((start[0] + (end[0] - start[0]) * fraction,
                                    start[1] + (end[1] - start[1]) * fraction), 0)) and took
            # The button always goes up, so a refused move never leaves it held.
            return "done" if _send(mouse(end, _LEFT_UP)) and took else "refused"
    except (AttributeError, OSError):
        logger.debug("Windows didn't take a drag", exc_info=True)
        return "refused"


_RIGHT_DOWN, _RIGHT_UP = 0x0008, 0x0010
# Between the clicks of a double click: well inside Windows' double-click time.
DOUBLE_CLICK_GAP_SECONDS = 0.05


def click(point: tuple[float, float], count: int = 1, button: str = "left",
          before_press: Callable[[], bool] = lambda: True, sleep: Callable[[float], None] = time.sleep) -> str:
    """A real click at a screen point (physical pixels), *count* times: the pointer there, then press and release,
    without making any window the one in front first (an app's open flyout stays open). ``"done"`` when Windows
    took every event, ``"not_pressed"`` when *before_press* (asked with the pointer there) said no, else
    ``"refused"`` (and off Windows)."""

    if sys.platform != "win32":
        return "refused"
    down, up = (_RIGHT_DOWN, _RIGHT_UP) if button == "right" else (_LEFT_DOWN, _LEFT_UP)
    try:
        with _physical() as user32:
            left, top = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)  # the virtual screen
            width, height = max(user32.GetSystemMetrics(78), 2), max(user32.GetSystemMetrics(79), 2)
            x = round((point[0] - left) * 65535 / (width - 1))
            y = round((point[1] - top) * 65535 / (height - 1))
            if not _send([("mouse", (x, y, _MOVE | _ABSOLUTE | _VIRTUAL_DESK))]):
                return "refused"
            if not before_press():
                return "not_pressed"
            for done in range(count):
                if done:
                    sleep(DOUBLE_CLICK_GAP_SECONDS)
                if not _send([("mouse", (0, 0, down)), ("mouse", (0, 0, up))]):
                    return "refused"
            return "done"
    except (AttributeError, OSError):
        logger.debug("Windows didn't take a click", exc_info=True)
        return "refused"


_WHEEL, _HWHEEL, _WHEEL_CLICK = 0x0800, 0x01000, 120


def wheel(point: tuple[float, float], direction: str, amount: int,
          before_press: Callable[[], bool] = lambda: True) -> str:
    """*amount* real clicks of the mouse wheel at a screen point (physical pixels): the pointer there, then the
    turns. Windows gives them to the window under the pointer and the app to the innermost area there that
    scrolls: a dialog's list, not the page behind it (S19). ``"done"`` when Windows took every event,
    ``"not_pressed"`` when *before_press* (asked with the pointer there) said no, else ``"refused"`` (and off
    Windows)."""

    if sys.platform != "win32":
        return "refused"
    flags = _HWHEEL if direction in {"left", "right"} else _WHEEL
    turn = _WHEEL_CLICK if direction in {"up", "right"} else -_WHEEL_CLICK
    try:
        with _physical() as user32:
            left, top = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)  # the virtual screen
            width, height = max(user32.GetSystemMetrics(78), 2), max(user32.GetSystemMetrics(79), 2)
            x = round((point[0] - left) * 65535 / (width - 1))
            y = round((point[1] - top) * 65535 / (height - 1))
            if not _send([("mouse", (x, y, _MOVE | _ABSOLUTE | _VIRTUAL_DESK))]):
                return "refused"
            if not before_press():
                return "not_pressed"
            return "done" if _send([("mouse", (0, 0, flags, turn))] * max(1, amount)) else "refused"
    except (AttributeError, OSError):
        logger.debug("Windows didn't take a turn of the wheel", exc_info=True)
        return "refused"


def typed_characters(text: str) -> str:
    """The characters real typing sends: a line break of any kind is one Enter."""

    return text.replace("\r\n", "\n").replace("\r", "\n")


def type_text(text: str, before_batch: Callable[[], bool] = lambda: True,
              sleep: Callable[[float], None] = time.sleep) -> int:
    """Type *text* with real keyboard input into the window in front: each character as itself (Unicode), a
    line break as Enter and a tab as Tab, ``CHARACTERS_PER_BATCH`` at a time, each batch only when
    *before_batch* says yes. How many characters of ``typed_characters(text)`` Windows took (0 off Windows)."""

    if sys.platform != "win32":
        return 0
    characters = typed_characters(text)
    done = 0
    try:
        while done < len(characters):
            if not before_batch():
                return done
            batch = characters[done:done + CHARACTERS_PER_BATCH]
            events: list[tuple[str, tuple[int, ...]]] = []
            for character in batch:
                vk = {"\n": _VK_RETURN, "\t": _VK_TAB}.get(character)
                if vk is not None:
                    events += [("key", (vk, 0, 0)), ("key", (vk, 0, _KEY_UP))]
                    continue
                encoded = character.encode("utf-16-le")
                for unit in (int.from_bytes(encoded[at:at + 2], "little") for at in range(0, len(encoded), 2)):
                    events += [("key", (0, unit, _UNICODE)), ("key", (0, unit, _UNICODE | _KEY_UP))]
            if not _send(events):
                return done
            done += len(batch)
            sleep(0.01)
    except (AttributeError, OSError):
        logger.debug("Windows didn't take typing", exc_info=True)
    return done


_KEYS = {"return": 0x0D, "escape": 0x1B, "tab": 0x09, "delete": 0x2E, "backspace": 0x08, "space": 0x20, "up": 0x26,
         "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
         "insert": 0x2D, "ctrl": 0x11, "shift": 0x10, "alt": 0x12}
# Keys Windows wants marked as the ones beside the number pad, not on it.
_EXTENDED = frozenset({"delete", "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "insert"})


def press_keys(modifiers: tuple[str, ...], key: str) -> bool:
    """Press one key or chord with real keyboard input in the window in front; whether Windows took it (False off
    Windows, and for a key it can't name, with nothing pressed)."""

    if sys.platform != "win32":
        return False
    codes: list[tuple[int, int]] = []
    for name in (*modifiers, key):
        code = _KEYS.get(name)
        if code is None and re.fullmatch(r"[a-z0-9]", name):
            code = ord(name.upper())
        elif code is None and re.fullmatch(r"f([1-9]|1\d|2[0-4])", name):
            code = 0x6F + int(name[1:])
        if code is None:
            return False
        codes.append((code, 0x0001 if name in _EXTENDED else 0))
    try:
        return _send([("key", (code, 0, flag)) for code, flag in codes]
                     + [("key", (code, 0, flag | _KEY_UP)) for code, flag in reversed(codes)])
    except (AttributeError, OSError):
        logger.debug("Windows didn't take the keys", exc_info=True)
        return False


def activate_app(pid: int) -> bool:
    """Make a running Mac app the active one, as a click on it in the Dock does: macOS then switches to the desktop
    its windows are on. Whether macOS was asked (False off a Mac, and for a program that isn't an app)."""

    if sys.platform != "darwin":
        return False
    import subprocess

    try:
        found = subprocess.run(["/bin/ps", "-o", "comm=", "-p", str(int(pid))], capture_output=True, text=True, timeout=5)
        app = re.match(r"(/.+?\.app)/", found.stdout.strip())
        return app is not None and subprocess.run(
            ["/usr/bin/open", app[1]], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError, ValueError):
        logger.debug("macOS didn't bring the app forward", exc_info=True)
        return False


def restore_window(window_id: int) -> bool:
    """Windows: show a minimized window again at its size and place, without making it the window in front (which
    Windows leaves to whoever is using the keyboard). Whether it was minimized and Windows took the request; False
    off Windows."""

    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
        if not user32.IsIconic(window_id):
            return False
        return bool(user32.ShowWindowAsync(window_id, 4))  # SW_SHOWNOACTIVATE
    except Exception:
        logger.debug("Could not restore a minimized window", exc_info=True)
        return False


_raise_failed_said = False


def raise_window(pid: int, window_id: int) -> bool:
    """Raise one Mac window through Accessibility, as a click on it in Mission Control does: macOS switches to its
    desktop (its own, in full screen) even when the app has hidden or minimized windows on this one, where activating
    the app doesn't (M1). Whether macOS was asked: False off a Mac, and when the window isn't found or the private
    call is missing or fails, so the caller goes on to activating the app (said once in the log)."""

    global _raise_failed_said
    if sys.platform != "darwin":
        return False
    try:
        element = _mac_window(pid, window_id)
        if element is not None:
            ax, cf, text = element[1], element[2], element[3]
            try:
                if ax.AXUIElementPerformAction(element[0], text("AXRaise")) == 0:
                    return True
            finally:
                cf.CFRelease(element[0])
        reason = "the window wasn't found" if element is None else "AXRaise failed"
    except Exception as error:  # A private call: whatever it does, activating the app still follows.
        reason = f"{type(error).__name__}: {error}"
    if not _raise_failed_said:
        _raise_failed_said = True
        logger.info("Raising a window through Accessibility didn't work (%s); activating its app instead", reason)
    return False


def _mac_window(pid: int, window_id: int) -> tuple[Any, Any, Any, Callable[[str], Any]] | None:  # pragma: no cover
    # needs a Mac
    """The window's Accessibility element. An app's AXWindows lists only the windows on this desktop, so a window on
    another one (or in full screen) is looked up by its element number, as window switchers do."""

    import ctypes
    import ctypes.util

    pointer, number = ctypes.c_void_p, ctypes.c_uint32
    ax = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    cf = ctypes.CDLL(ctypes.util.find_library("CoreFoundation"))
    cf.CFStringCreateWithCString.restype, cf.CFStringCreateWithCString.argtypes = pointer, [pointer, ctypes.c_char_p,
                                                                                            number]
    cf.CFDataCreate.restype, cf.CFDataCreate.argtypes = pointer, [pointer, ctypes.c_char_p, ctypes.c_long]
    cf.CFRelease.argtypes = [pointer]
    ax.AXUIElementPerformAction.restype, ax.AXUIElementPerformAction.argtypes = ctypes.c_int32, [pointer, pointer]
    ax._AXUIElementGetWindow.restype = ctypes.c_int32
    ax._AXUIElementGetWindow.argtypes = [pointer, ctypes.POINTER(number)]
    ax._AXUIElementCreateWithRemoteToken.restype = pointer
    ax._AXUIElementCreateWithRemoteToken.argtypes = [pointer]

    def text(value: str) -> Any:
        return cf.CFStringCreateWithCString(None, value.encode(), 0x08000100)  # UTF-8

    for element_id in range(2000):
        token = (int(pid).to_bytes(4, "little") + bytes(4) + (0x636F636F).to_bytes(4, "little")
                 + element_id.to_bytes(8, "little"))
        data = cf.CFDataCreate(None, token, len(token))
        element = ax._AXUIElementCreateWithRemoteToken(data)
        cf.CFRelease(data)
        if not element:
            continue
        found = number(0)
        if ax._AXUIElementGetWindow(element, ctypes.byref(found)) == 0 and found.value == window_id:
            return element, ax, cf, text
        cf.CFRelease(element)
    return None


# The apps that open web addresses, by Windows' ProgId for https or a Mac's bundle id, when the app's own name
# can't be read.
_BROWSERS = {"msedgehtm": "Microsoft Edge", "chromehtml": "Google Chrome", "firefoxurl": "Firefox",
             "bravehtml": "Brave", "operastable": "Opera", "com.apple.safari": "Safari",
             "com.google.chrome": "Google Chrome", "com.microsoft.edgemac": "Microsoft Edge",
             "org.mozilla.firefox": "Firefox", "com.brave.browser": "Brave"}


def default_browser() -> str:
    """The name of the app that opens web addresses here (the person's choice for https), or "" when it can't be
    told: Windows' UserChoice and the app's own name, or a Mac's LaunchServices choice (Safari when none)."""

    try:
        if sys.platform == "win32":
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations"
                                r"\UrlAssociations\https\UserChoice") as key:
                prog = str(winreg.QueryValueEx(key, "ProgId")[0])
            try:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog + r"\Application") as key:
                    name = str(winreg.QueryValueEx(key, "ApplicationName")[0])
            except OSError:
                name = ""
            if name and not name.startswith("@"):
                return name
            return _BROWSERS.get(prog.split(".")[0].split("-")[0].casefold(), "")
        if sys.platform == "darwin":
            import plistlib

            secure = Path.home() / "Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist"
            handlers = plistlib.loads(secure.read_bytes()).get("LSHandlers", []) if secure.is_file() else []
            chosen = next((str(item.get("LSHandlerRoleAll") or "") for item in handlers
                           if str(item.get("LSHandlerURLScheme") or "").casefold() == "https"), "")
            return _BROWSERS.get(chosen.casefold(), "") if chosen else "Safari"
    except (OSError, ValueError, AttributeError):
        logger.debug("Couldn't tell the default browser", exc_info=True)
    return ""


def open_uri(uri: str) -> bool:
    """Open a Settings page's address (ms-settings: on Windows, x-apple.systempreferences: on a Mac), or a web
    address open_url checked (http or https), with the system's own handler; whether it was handed over."""

    import os
    import subprocess

    web = uri.startswith(("http://", "https://"))
    try:
        if sys.platform == "win32" and (uri.startswith("ms-settings:") or web):
            os.startfile(uri)  # noqa: S606 - Row-Bot's own ms-settings: addresses, or a checked web address
            return True
        if sys.platform == "darwin" and (uri.startswith("x-apple.systempreferences:") or web):
            return subprocess.run(["/usr/bin/open", uri], check=False, timeout=15).returncode == 0  # noqa: S603
    except (OSError, ValueError, subprocess.SubprocessError):
        logger.info("Couldn't open %s", uri, exc_info=True)
    return False


_MOST_SHORTCUTS = 4000
_SHORTCUT_BYTES = 1 << 16
_LNK_HEADER = b"\x4c\x00\x00\x00\x01\x14\x02\x00\x00\x00\x00\x00\xc0\x00\x00\x00\x00\x00\x00\x46"
_ENVIRONMENT_BLOCK = 0xA0000001


def program_exists(path: str) -> bool:
    """Whether *path* is a program file (.exe) on this computer. Never raises."""

    try:
        return str(path).casefold().endswith(".exe") and Path(path).is_file()
    except (OSError, ValueError):
        return False


def process_path(pid: int) -> str:
    """The full path of process *pid*'s program file; "" when it can't be told (and off Windows). Never raises."""

    if sys.platform != "win32" or pid <= 0:
        return ""
    import ctypes
    from ctypes import wintypes

    try:
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                        ctypes.POINTER(wintypes.DWORD)]
        process = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not process:
            return ""
        path, length = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        try:
            return path.value if kernel32.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(length)) else ""
        finally:
            kernel32.CloseHandle(process)
    except (AttributeError, OSError, ValueError):
        return ""


def start_menu_apps() -> list[tuple[str, str]]:
    """Windows: the Start menu's shortcuts, everyone's and the person's own, as (the name it shows, the path its
    shortcut starts); [] off Windows. A shortcut that can't be read is left out; this never raises."""

    import os

    if sys.platform != "win32":
        return []
    found: list[tuple[str, str]] = []
    try:
        roots = [Path(os.environ[variable]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
                 for variable in ("ProgramData", "APPDATA") if os.environ.get(variable)]
        for root in roots:
            for folder, _folders, files in os.walk(root):
                for file in files:
                    if len(found) >= _MOST_SHORTCUTS:
                        return found
                    if not file.casefold().endswith(".lnk"):
                        continue
                    try:
                        with open(Path(folder) / file, "rb") as shortcut:
                            target = shortcut_target(shortcut.read(_SHORTCUT_BYTES))
                    except OSError:
                        continue
                    name = " ".join(file[:-4].split())
                    if name and target:
                        found.append((name, target))
    except (OSError, ValueError):
        logger.debug("Couldn't read the Start menu", exc_info=True)
    return found


def shortcut_target(data: bytes) -> str:
    """The path a Windows shortcut (.lnk, [MS-SHLLINK]) starts: its local path, else its environment-variable
    path, else its relative path; "" when it has none or isn't a shortcut. Never raises."""

    import os
    import struct

    def u16(at: int) -> int:
        return struct.unpack_from("<H", data, at)[0]

    def u32(at: int) -> int:
        return struct.unpack_from("<I", data, at)[0]

    def text(at: int, wide: bool) -> str:
        if wide:
            end = at
            while end + 1 < len(data) and data[end:end + 2] != b"\0\0":
                end += 2
            return data[at:end].decode("utf-16-le", "replace")
        end = data.find(b"\0", at)
        ansi = data[at:end if end >= 0 else len(data)]
        try:
            return ansi.decode("mbcs", "replace")  # The system's code page (Windows only).
        except LookupError:
            return ansi.decode("latin-1")

    try:
        if data[:20] != _LNK_HEADER:
            return ""
        flags, at, local = u32(0x14), 0x4C, ""
        if flags & 0x1:  # HasLinkTargetIDList
            at += 2 + u16(at)
        if flags & 0x2:  # HasLinkInfo
            size, header, info = u32(at), u32(at + 4), u32(at + 8)
            if info & 0x1:  # VolumeIDAndLocalBasePath
                if header >= 0x24:
                    local = text(at + u32(at + 28), True) + text(at + u32(at + 32), True)
                else:
                    local = text(at + u32(at + 16), False) + text(at + u32(at + 24), False)
            at += size
        relative = ""
        for flag in (0x4, 0x8, 0x10, 0x20, 0x40):  # Name, relative path, working dir, arguments, icon.
            if flags & flag:
                count = u16(at)
                wide = bool(flags & 0x80)  # IsUnicode
                value = data[at + 2:at + 2 + count * (2 if wide else 1)]
                at += 2 + count * (2 if wide else 1)
                if flag == 0x8:
                    relative = value.decode("utf-16-le" if wide else "latin-1", "replace")
        variable = ""
        while at + 8 <= len(data) and u32(at) >= 8:
            if u32(at + 4) == _ENVIRONMENT_BLOCK and u32(at) >= 0x314:
                variable = os.path.expandvars(text(at + 268, True))
                break
            at += u32(at)
        target = local or variable or relative
    except (struct.error, IndexError, ValueError):
        return ""
    return target.strip().strip("\0")[:400] if target.isprintable() else ""


def cursor_position() -> tuple[int, int] | None:
    """Where the pointer is on screen (physical pixels), or None off Windows."""

    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    try:
        with _physical() as user32:
            point = wintypes.POINT()
            if not user32.GetCursorPos(ctypes.byref(point)):
                return None
    except (AttributeError, OSError):
        return None
    return point.x, point.y


# ── Row-Bot's own picture of a window (Windows) ──────────────────────────────
#
# When Cua has no picture of a window (Paint's open File menu: Cua 0.64.4's two captures time out and its screen
# crop refuses a frame partly off-screen), Row-Bot copies the window's part of the screen itself, as Cua's last
# rung does, but only when nothing but the app's own windows can be in it: no other app's pixels, nor the
# person's, ever. Off Windows, and whenever a check fails, there is no picture.

OWN_PICTURE_SECONDS = 0.3  # Longer than this (a busy desktop), and there's no picture.
LAYERS_SECONDS = 0.5  # What Row-Bot's own layers over the window have to leave the copy (``captures``).
_GW_HWNDPREV = 3
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_LWA_ALPHA = 0x2
_DWMWA_CLOAKED = 14
_SRCCOPY = 0x00CC0020
_MOST_ABOVE = 2000


@dataclass(frozen=True)
class Above:
    """A shown top-level window in front of another: its id, process, frame on screen (left, top, right, bottom)
    and title."""

    window_id: int
    pid: int
    frame: tuple[int, int, int, int]
    title: str = field(default="", repr=False)


@dataclass(frozen=True)
class OwnPicture:
    """Row-Bot's own picture of a window, as Cua pictures one: of its frame (left, top, right, bottom) less a
    one-pixel inset, the screen's pixels 1:1 (*size*), black where the screen isn't the app's or isn't there."""

    png: bytes = field(repr=False)
    frame: tuple[int, int, int, int]
    size: tuple[int, int]


def sample_points(box: tuple[int, int, int, int]) -> list[tuple[int, int]]:
    """Nine points across a box (left, top, right, bottom): its corners two pixels in, its edges' middles and its
    middle."""

    left, top, right, bottom = box
    across = (left + 2, (left + right) // 2, right - 3)
    down = (top + 2, (top + bottom) // 2, bottom - 3)
    return [(x, y) for y in down for x in across]


def _overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> tuple[int, int, int, int] | None:
    box = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
    return box if box[2] > box[0] and box[3] > box[1] else None


def _its_own(window_id: int, pid: int, found: tuple[int, int] | None, owner_of: Callable[[int], int]) -> bool:
    """Whether *found* (a window and its process) is the window, a window of its process, or one it owns."""

    if found is None:
        return False
    if found[0] == window_id or found[1] == pid:
        return True
    owner = found[0]
    for _hop in range(4):  # A flyout of a menu of the window: a short chain of owners.
        owner = owner_of(owner)
        if not owner:
            return False
        if owner == window_id:
            return True
    return False


def _only_its_own(window_id: int, pid: int, box: tuple[int, int, int, int], desk: Any,
                  ours: dict[int, bool]) -> list[int] | None:
    """Row-Bot's own layers that reach into *box* when nothing but the app's own windows shows there beside them;
    None when something else may.

    Nine points in *box* land in the window, a window of its process or one it owns, and every window in front of it
    that reaches into *box* is one of those, or one of Row-Bot's own layers (Buddy's stage and pill, the Stop bar): by
    its title *and* its process, Row-Bot's own (``row_bot_process``). Another program's window with that title is
    another app's. *ours* keeps that answer by process for one picture: asking takes Windows about 50 ms."""

    if not all(_its_own(window_id, pid, desk.window_at(*point), desk.owner_of) for point in sample_points(box)):
        logger.info("Row-Bot's own picture: another app's window is where the window is; no picture taken")
        return None
    above = desk.windows_above(window_id)
    if above is None:
        return None
    layers = []
    for item in above:
        if _overlap(item.frame, box) is None:
            continue
        if item.title.casefold() in _OWN_LAYERS:
            if item.pid not in ours:
                ours[item.pid] = desk.row_bot_process(item.pid)
            if ours[item.pid]:
                layers.append(item.window_id)
                continue
        if not _its_own(window_id, pid, (item.window_id, item.pid), desk.owner_of):
            logger.info("Row-Bot's own picture: another app's window lies over the window; no picture taken")
            return None
    return layers


def _under(window_id: int, pid: int, desk: Any) -> tuple[int, int, int, int] | None:
    """The frame of the app's own window a see-through window (a menu, a layered popup) lies over: the first of
    its owners that is the app's and not see-through itself."""

    owner = window_id
    for _hop in range(4):
        owner = desk.owner_of(owner)
        if not owner:
            return None
        if desk.pid_of(owner) != pid:
            return None  # Another app's window: its pixels are never Row-Bot's to copy.
        if desk.see_through(owner):
            continue
        facts = desk.window_display(owner)
        return facts.frame if facts is not None else None
    return None


def out_of_captures(window_id: int) -> bool:
    """Windows: whether a window is out of every copy of the screen now."""

    return captures.is_out(window_id)


def wait_out_of_captures(window_ids: list[int]) -> bool:
    """Windows: wait until all of these windows are out of copies of the screen and it has been drawn since; False
    when they aren't within ``LAYERS_SECONDS``."""

    import ctypes

    until = time.monotonic() + LAYERS_SECONDS
    while not all(out_of_captures(window_id) for window_id in window_ids):
        if time.monotonic() >= until:
            return False
        time.sleep(0.01)
    for _frame in range(2):
        ctypes.windll.dwmapi.DwmFlush()
    return True


def _copy(window_id: int, pid: int, box: tuple[int, int, int, int], desk: Any,
          leave: Callable[[bool], None] | None) -> Any:
    """The screen in *box* when nothing but the app's own windows shows there, before and after the copy; else None.
    Row-Bot's own layers over it leave copies of the screen for that moment (*leave*); if Windows doesn't say that
    every one of them did, nothing is copied."""

    ours: dict[int, bool] = {}
    layers = _only_its_own(window_id, pid, box, desk, ours)
    if layers is None:
        return None
    if layers and leave is None:
        return None
    try:
        if layers:
            leave(True)
            if not desk.wait_out_of_captures(layers):
                logger.info("Row-Bot's own picture: its own layers didn't leave the screen's copy; no picture taken")
                return None
        pixels = desk.grab(box)
        after = _only_its_own(window_id, pid, box, desk, ours)
        if after is None or not all(desk.out_of_captures(layer) for layer in after):
            return None  # It changed while it was copied: another window, or a layer that is in copies again.
        return pixels
    finally:
        if layers:
            leave(False)


def picture_of_its_own(window_id: int, pid: int, desk: Any,
                       leave: Callable[[bool], None] | None = None) -> OwnPicture | None:
    """Row-Bot's own picture of a window of process *pid*, or None. *desk* says where windows are and copies the
    screen: this module on Windows (``own_picture``), a fake desktop in tests.

    The part copied is the window's frame less Cua's one-pixel inset, on its monitor; for a see-through window (a
    menu's popup, whose shadow lets what's under it show), only where it lies over the app's own window. It is
    copied only when nine points across it and every window in front of it reaching into it are the app's own,
    checked again after the copy; the rest of the picture is black. *leave* asks Row-Bot's own layers to leave copies
    of the screen (True) and to come back (False): they are never in the picture."""

    facts = desk.window_display(window_id)
    monitor = desk.monitor_box(window_id)
    if facts is None or monitor is None:
        return None
    left, top, right, bottom = facts.frame
    size = (right - left - 2, bottom - top - 2)
    if min(size) < 4:
        return None
    box = _overlap((left + 1, top + 1, right - 1, bottom - 1), monitor)
    if box is not None and desk.see_through(window_id):
        under = _under(window_id, pid, desk)
        box = _overlap(box, under) if under is not None else None
    if box is None or box[2] - box[0] < 4 or box[3] - box[1] < 4:
        return None
    pixels = _copy(window_id, pid, box, desk, leave)
    if pixels is None:
        return None
    from PIL import Image

    canvas = Image.new("RGB", size, (0, 0, 0))
    canvas.paste(pixels.convert("RGB").crop((0, 0, box[2] - box[0], box[3] - box[1])),
                 (box[0] - left - 1, box[1] - top - 1))
    out = io.BytesIO()
    canvas.save(out, "PNG")
    return OwnPicture(out.getvalue(), facts.frame, size)


def own_picture(window_id: int, pid: int, leave: Callable[[bool], None] | None = None) -> OwnPicture | None:
    """Windows: Row-Bot's own picture of a window that is on screen and not minimized (``picture_of_its_own``),
    within ``OWN_PICTURE_SECONDS`` and what its own layers take to leave; None otherwise, and off Windows."""

    if sys.platform != "win32" or not window_id:
        return None
    done: list[OwnPicture | None] = []

    def work() -> None:
        try:
            with _physical():
                done.append(picture_of_its_own(window_id, pid, sys.modules[__name__], leave)
                            if _shown(window_id) else None)
        except Exception:
            logger.debug("Row-Bot's own picture of a window failed", exc_info=True)
            done.append(None)

    worker = threading.Thread(target=work, name="row-bot-own-picture", daemon=True)
    worker.start()
    worker.join(OWN_PICTURE_SECONDS + LAYERS_SECONDS)
    if worker.is_alive() or not done:
        logger.info("Row-Bot's own picture of a window took too long; none taken")
        return None
    return done[0]


def _user32() -> Any:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")  # Its own function objects: their types touch no other caller.
    for name in ("IsWindow", "IsWindowVisible", "IsIconic"):
        getattr(user32, name).argtypes = [wintypes.HWND]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetLayeredWindowAttributes.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
                                                  ctypes.POINTER(ctypes.c_byte), ctypes.POINTER(wintypes.DWORD)]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.GetDC.restype = wintypes.HDC
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    return user32


def _cloaked(window_id: int) -> bool:
    import ctypes
    from ctypes import wintypes

    cloaked = wintypes.DWORD()
    dwm = ctypes.WinDLL("dwmapi")
    return dwm.DwmGetWindowAttribute(wintypes.HWND(window_id), _DWMWA_CLOAKED, ctypes.byref(cloaked),
                                     ctypes.sizeof(cloaked)) == 0 and bool(cloaked.value)


def _shown(window_id: int) -> bool:
    """Windows: the window is there, shown, not minimized and not cloaked (on another desktop)."""

    user32 = _user32()
    return (bool(user32.IsWindow(window_id)) and bool(user32.IsWindowVisible(window_id))
            and not user32.IsIconic(window_id) and not _cloaked(window_id))


def row_bot_process(pid: int) -> bool:
    """Whether a process is Row-Bot's own: this one or one it started, or, when Row-Bot's launcher started this one
    (it says so: ``ROW_BOT_NATIVE``), the launcher or one it started: its window process shows Buddy's stage and
    pill. Any other process is another app's, whatever its windows are called."""

    import os

    import psutil

    from row_bot.brand import APP_NATIVE_ENV

    roots = {os.getpid()}
    try:
        if os.environ.get(APP_NATIVE_ENV) == "1" and (launcher := psutil.Process().parent()) is not None:
            roots.add(launcher.pid)
        return pid in roots or any(parent.pid in roots for parent in psutil.Process(pid).parents())
    except psutil.Error:
        return False


def pill_grown() -> bool:
    """Whether Buddy's pill is grown now, showing a whole request (``stage_host``): it takes clicks, so nothing is sent
    until it is small again. Its window as the system says it is, not as its page asked for it."""

    from row_bot.buddy.stage_host import PILL_HEIGHT, PILL_TITLE, PILL_WIDTH

    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        try:
            with _physical():
                user32 = ctypes.WinDLL("user32")
                user32.FindWindowExW.restype = wintypes.HWND
                user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
                user32.IsWindowVisible.argtypes = [wintypes.HWND]
                user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
                pill, box = None, wintypes.RECT()
                while pill := user32.FindWindowExW(None, pill, None, PILL_TITLE):
                    if (user32.IsWindowVisible(pill) and user32.GetWindowRect(pill, ctypes.byref(box))
                            and _taller(box.right - box.left, box.bottom - box.top, PILL_WIDTH, PILL_HEIGHT)
                            and row_bot_process(pid_of(pill))):
                        return True
        except (AttributeError, OSError):
            logger.debug("Windows didn't say how tall Buddy's pill is", exc_info=True)
        return False
    if sys.platform == "darwin":
        try:
            import Quartz

            from row_bot.computer_use.control_bar import mac_pill_rect

            rows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0) or ()
        except Exception:
            logger.debug("macOS didn't list its windows", exc_info=True)
            return False
        box = mac_pill_rect(rows, (PILL_WIDTH, PILL_HEIGHT), row_bot_process)
        return box is not None and _taller(box[2] - box[0], box[3] - box[1], PILL_WIDTH, PILL_HEIGHT)
    return False


def _taller(width: float, height: float, small_width: float, small_height: float) -> bool:
    """Whether a window is clearly taller than its small shape, at any display scale."""

    return height * small_width > width * (small_height + 4)


def pid_of(window_id: int) -> int:
    """Windows: the process a window belongs to; 0 when Windows can't say."""

    import ctypes
    from ctypes import wintypes

    try:
        pid = wintypes.DWORD()
        _user32().GetWindowThreadProcessId(window_id, ctypes.byref(pid))
    except (AttributeError, OSError):
        return 0
    return int(pid.value)


def monitor_box(window_id: int) -> tuple[int, int, int, int] | None:
    """Windows: the monitor a window is on, as left, top, right, bottom (physical pixels); None when it can't say."""

    import ctypes
    from ctypes import wintypes

    class _MonitorInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]

    try:
        with _physical():
            user32 = _user32()
            user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MonitorInfo)]
            monitor = user32.MonitorFromWindow(window_id, _MONITOR_DEFAULTTONEAREST)
            info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
            if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                return None
    except (AttributeError, OSError):
        return None
    rect = info.rcMonitor
    return rect.left, rect.top, rect.right, rect.bottom


def see_through(window_id: int) -> bool:
    """Windows: a window whose see-through parts show what's under it: a popup (a menu) or a layered window."""

    try:
        style = _user32().GetWindowLongW(window_id, _GWL_EXSTYLE) & 0xFFFFFFFF
    except (AttributeError, OSError):
        return True
    return bool(style & _WS_EX_LAYERED) or is_popup(window_id)


def windows_above(window_id: int) -> list[Above] | None:
    """Windows: the shown top-level windows in front of a window, nearest first; None when Windows can't say."""

    import ctypes
    from ctypes import wintypes

    try:
        with _physical():
            user32 = _user32()
            rows: list[Above] = []
            hwnd = user32.GetWindow(window_id, _GW_HWNDPREV)
            for _step in range(_MOST_ABOVE):
                if not hwnd:
                    return rows
                if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd) and not _cloaked(hwnd) \
                        and not _invisible_layer(user32, hwnd):
                    frame = _frame(user32, hwnd)
                    if frame is not None:
                        pid = wintypes.DWORD()
                        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                        title = ctypes.create_unicode_buffer(200)
                        user32.GetWindowTextW(hwnd, title, 200)
                        rows.append(Above(int(hwnd), int(pid.value), frame, title.value))
                hwnd = user32.GetWindow(hwnd, _GW_HWNDPREV)
    except (AttributeError, OSError):
        logger.debug("Windows didn't list the windows in front of one", exc_info=True)
    return None  # Too many to have been the real list, or Windows didn't say.


def _frame(user32: Any, hwnd: Any) -> tuple[int, int, int, int] | None:
    """A window's frame as drawn (DWM's, its rectangle when DWM doesn't say), or None when it has no size."""

    import ctypes
    from ctypes import wintypes

    rect = wintypes.RECT()
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect),
                                                  ctypes.sizeof(rect)) != 0 \
            and not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    return (rect.left, rect.top, rect.right, rect.bottom) if rect.right > rect.left and rect.bottom > rect.top \
        else None


def _invisible_layer(user32: Any, hwnd: Any) -> bool:
    """A layered window drawn fully transparent: nothing of it shows."""

    import ctypes
    from ctypes import wintypes

    if not user32.GetWindowLongW(hwnd, _GWL_EXSTYLE) & _WS_EX_LAYERED:
        return False
    alpha, flags = ctypes.c_byte(), wintypes.DWORD()
    return bool(user32.GetLayeredWindowAttributes(hwnd, None, ctypes.byref(alpha), ctypes.byref(flags))
                and flags.value & _LWA_ALPHA and alpha.value == 0)


def grab(box: tuple[int, int, int, int]) -> Any:
    """Windows: a copy of the screen in a box (left, top, right, bottom; physical pixels), as a PIL image; None
    when Windows doesn't give one."""

    import ctypes
    from ctypes import wintypes

    from PIL import Image

    class _Header(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    left, top, right, bottom = box
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        return None
    gdi32 = ctypes.WinDLL("gdi32")
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC,
                             ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p,
                                ctypes.POINTER(_Header), ctypes.c_uint]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    with _physical():
        user32 = _user32()
        screen = user32.GetDC(None)
        if not screen:
            return None
        memory = gdi32.CreateCompatibleDC(screen)
        bitmap = gdi32.CreateCompatibleBitmap(screen, width, height) if memory else None
        try:
            if not bitmap:
                return None
            before = gdi32.SelectObject(memory, bitmap)
            copied = gdi32.BitBlt(memory, 0, 0, width, height, screen, left, top, _SRCCOPY)
            gdi32.SelectObject(memory, before)
            if not copied:
                return None
            header = _Header(biSize=ctypes.sizeof(_Header), biWidth=width, biHeight=-height, biPlanes=1,
                             biBitCount=32, biCompression=0)
            pixels = ctypes.create_string_buffer(width * height * 4)
            if gdi32.GetDIBits(memory, bitmap, 0, height, pixels, ctypes.byref(header), 0) != height:
                return None
        finally:
            if bitmap:
                gdi32.DeleteObject(bitmap)
            if memory:
                gdi32.DeleteDC(memory)
            user32.ReleaseDC(None, screen)
    return Image.frombuffer("RGB", (width, height), pixels.raw, "raw", "BGRX", 0, 1)
