"""What the desktop pet asks of Windows and macOS, and nothing more.

Transparency with real per-pixel alpha, click-through outside Buddy's
silhouette, the cursor position, and the frames of other apps' windows (their
position and size only: never a title, a process name, contents or pixels).
Coordinates come back as physical pixels on Windows and as points on macOS;
the host converts them. Every call is cheap and safe to repeat; failures are
reported as None/False and the pet degrades (an opaque, clickable window).
"""

from __future__ import annotations

import functools
import logging
import os
import sys
from typing import Any, Protocol

from .pet import OtherWindow, Rect, window_in_use

logger = logging.getLogger(__name__)


class PetNative(Protocol):
    def prepare(self, window: Any) -> bool: ...
    def set_click_through(self, window: Any, through: bool) -> bool: ...
    def mixed_scales(self) -> bool:
        """The connected screens have different scales: a page's own coordinates jump between them."""
        ...

    def keep_on_top(self, window: Any) -> None:
        """Above the other apps' windows again, without moving it or taking the keyboard."""

    def float_over_apps(self, titles: tuple[str, ...]) -> None:
        """Before they are made: windows with these titles never take the focus from the app in use, and can show
        over a Mac app in full screen."""
        ...
    def on_every_space(self, window: Any) -> None:
        """Show the window on every desktop of a Mac, an app in full screen's own included."""
        ...
    def reveal(self, window: Any) -> None:
        """Show a window made hidden, the app in use staying in front."""
        ...
    def place(self, window: Any, frame: Rect) -> bool: ...
    def cursor(self) -> tuple[float, float] | None: ...
    def frame(self, window: Any) -> Rect | None: ...
    def scale(self, window: Any) -> float: ...
    def windows(self) -> list[OtherWindow]: ...
    def foreground(self) -> OtherWindow | None: ...
    def full_screen(self) -> bool:
        """Another app has the whole screen: a video, a game or a presentation."""
        ...
    def show(self, window: Any, shown: bool) -> None:
        """Show (without taking the keyboard from the app in use) or hide the pet's window."""
        ...


class _Windows:
    """Win32 through ctypes. Frames are physical pixels (the process is per-monitor-v2 aware)."""

    GWL_EXSTYLE = -20
    WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = 0x80000, 0x20, 0x80, 0x40000
    WS_EX_NOACTIVATE = 0x8000000
    LWA_ALPHA = 2
    SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
    #: RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW | RDW_FRAME
    RDW_REPAINT = 0x1 | 0x4 | 0x80 | 0x100 | 0x400
    DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14

    def __init__(self) -> None:
        import ctypes
        import ctypes.wintypes as wt

        self.ctypes, self.wt = ctypes, wt
        self.user32 = ctypes.windll.user32
        self.dwmapi = ctypes.windll.dwmapi
        u = self.user32
        u.GetWindowLongPtrW.restype = ctypes.c_longlong
        u.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
        u.SetWindowLongPtrW.restype = ctypes.c_longlong
        u.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_longlong]
        u.GetForegroundWindow.restype = wt.HWND
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u.GetDpiForWindow.argtypes = [wt.HWND]
        u.GetDpiForWindow.restype = ctypes.c_uint
        self.shell32 = ctypes.windll.shell32
        self.shell32.SHQueryUserNotificationState.argtypes = [ctypes.POINTER(ctypes.c_int)]
        self.pid = os.getpid()

    def _hwnd(self, window: Any):
        return self.wt.HWND(int(window.native.Handle.ToInt64()))

    def prepare(self, window: Any) -> bool:
        """Real per-pixel alpha (D11): no colour key, DWM glass behind the page. Clicks pass through until
        ``set_click_through`` says otherwise."""
        try:
            import System
            from System.Drawing import Color

            def apply() -> None:
                window.native.TransparencyKey = Color.Empty
                window.native.BackColor = Color.Black

            window.native.Invoke(System.Action(apply))
            hwnd = self._hwnd(window)
            style = self.user32.GetWindowLongPtrW(hwnd, self.GWL_EXSTYLE)
            style = (style | self.WS_EX_LAYERED | self.WS_EX_TOOLWINDOW | self.WS_EX_TRANSPARENT) & ~self.WS_EX_APPWINDOW
            self.user32.SetWindowLongPtrW(hwnd, self.GWL_EXSTYLE, style)
            self.user32.SetLayeredWindowAttributes(hwnd, 0, 255, self.LWA_ALPHA)

            class MARGINS(self.ctypes.Structure):
                _fields_ = [(name, self.ctypes.c_int) for name in ("l", "r", "t", "b")]

            self.dwmapi.DwmExtendFrameIntoClientArea(hwnd, self.ctypes.byref(MARGINS(-1, -1, -1, -1)))
            return True
        except Exception:
            logger.warning("Buddy pet: transparent window setup failed", exc_info=True)
            return False

    def mixed_scales(self) -> bool:
        found: set[int] = set()
        try:
            dpi = self.ctypes.windll.shcore.GetDpiForMonitor
            dpi.argtypes = [self.wt.HMONITOR, self.ctypes.c_int, self.ctypes.POINTER(self.wt.UINT),
                            self.ctypes.POINTER(self.wt.UINT)]
            callback_type = self.ctypes.WINFUNCTYPE(self.wt.BOOL, self.wt.HMONITOR, self.wt.HDC,
                                                    self.ctypes.POINTER(self.wt.RECT), self.wt.LPARAM)

            def visit(monitor, *_):
                across, down = self.wt.UINT(), self.wt.UINT()
                if dpi(monitor, 0, self.ctypes.byref(across), self.ctypes.byref(down)) == 0:
                    found.add(across.value)
                return True

            self.user32.EnumDisplayMonitors(None, None, callback_type(visit), 0)
        except Exception:
            logger.debug("Buddy pet: the screens' scales can't be read", exc_info=True)
        return len(found) > 1

    def keep_on_top(self, window: Any) -> None:
        # HWND_TOPMOST with SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS
        try:
            self.user32.SetWindowPos(self._hwnd(window), self.wt.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x4000)
        except Exception:
            logger.debug("Buddy pet: it couldn't be kept on top", exc_info=True)

    def float_over_apps(self, titles: tuple[str, ...]) -> None:
        try:
            _made_not_to_activate(titles)
        except Exception:
            logger.warning("Buddy's stage may take the focus as it opens", exc_info=True)

    def reveal(self, window: Any) -> None:
        window.show()  # It was made never to take the focus (float_over_apps).
        self.keep_on_top(window)  # WinForms' own way activates the window as it is shown, so it wasn't made on top.

    def on_every_space(self, window: Any) -> None:
        """Windows keeps an always-on-top window over an app in full screen by itself."""

    def set_click_through(self, window: Any, through: bool) -> bool:
        try:
            hwnd = self._hwnd(window)
            style = self.user32.GetWindowLongPtrW(hwnd, self.GWL_EXSTYLE)
            wanted = (style | self.WS_EX_TRANSPARENT) if through else (style & ~self.WS_EX_TRANSPARENT)
            if wanted != style:
                self.user32.SetWindowLongPtrW(hwnd, self.GWL_EXSTYLE, wanted)
            return True
        except Exception:
            return False

    def place(self, window: Any, frame: Rect) -> bool:
        """Move and size in one step (physical pixels), without activating or reordering."""
        try:
            flags = 0x0004 | 0x0010 | 0x4000  # SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS
            return bool(self.user32.SetWindowPos(self._hwnd(window), None, round(frame.x), round(frame.y),
                                                 round(frame.width), round(frame.height), flags))
        except Exception:
            return False

    def cursor(self) -> tuple[float, float] | None:
        point = self.wt.POINT()
        return (point.x, point.y) if self.user32.GetCursorPos(self.ctypes.byref(point)) else None

    def _bounds(self, hwnd) -> Rect | None:
        rect = self.wt.RECT()
        if self.dwmapi.DwmGetWindowAttribute(hwnd, self.DWMWA_EXTENDED_FRAME_BOUNDS, self.ctypes.byref(rect),
                                             self.ctypes.sizeof(rect)) != 0:
            if not self.user32.GetWindowRect(hwnd, self.ctypes.byref(rect)):
                return None
        return Rect(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)

    def frame(self, window: Any) -> Rect | None:
        try:
            return self._bounds(self._hwnd(window))
        except Exception:
            return None

    def scale(self, window: Any) -> float:
        try:
            return max(1.0, self.user32.GetDpiForWindow(self._hwnd(window)) / 96)
        except Exception:
            return 1.0

    def _other(self, hwnd) -> OtherWindow | None:
        """An ordinary visible top-level window of another app, or None."""
        u = self.user32
        if not hwnd or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd) or u.IsZoomed(hwnd):
            return None
        pid = self.wt.DWORD()
        u.GetWindowThreadProcessId(hwnd, self.ctypes.byref(pid))
        if pid.value == self.pid:
            return None
        style = u.GetWindowLongPtrW(hwnd, self.GWL_EXSTYLE)
        if style & self.WS_EX_TOOLWINDOW or style & 0x8:  # tool windows, always-on-top
            return None
        cloaked = self.ctypes.c_int(0)
        self.dwmapi.DwmGetWindowAttribute(hwnd, self.DWMWA_CLOAKED, self.ctypes.byref(cloaked), 4)
        if cloaked.value:
            return None
        frame = self._bounds(hwnd)
        if frame is None or frame.width < 120 or frame.height < 80:
            return None
        return OtherWindow(int(hwnd.value if hasattr(hwnd, "value") else hwnd), frame)

    def foreground(self) -> OtherWindow | None:
        try:
            return self._other(self.user32.GetForegroundWindow())
        except Exception:
            return None

    def windows(self) -> list[OtherWindow]:
        found: list[OtherWindow] = []
        try:
            callback_type = self.ctypes.WINFUNCTYPE(self.wt.BOOL, self.wt.HWND, self.wt.LPARAM)

            def visit(hwnd, _):
                window = self._other(self.wt.HWND(hwnd) if isinstance(hwnd, int) else hwnd)
                if window is not None:
                    found.append(window)
                return len(found) < 32

            self.user32.EnumWindows(callback_type(visit), 0)  # top of the z-order first
        except Exception:
            logger.debug("Buddy pet: window list unavailable", exc_info=True)
        return found

    #: SHQueryUserNotificationState: a full-screen app, a Direct3D full-screen game, presentation mode,
    #: a full-screen Store app. The shell's own answer, as for its notifications.
    _FULL_SCREEN_STATES = frozenset({2, 3, 4, 7})

    def show(self, window: Any, shown: bool) -> None:
        # Not pywebview's show, which activates the window: that took the keyboard from the app
        # Row-Bot or the person was typing in. Painted afresh once shown: the transparent window
        # could come back with stale opaque patches until something moved it.
        import System

        hwnd = self._hwnd(window)

        def apply() -> None:
            self.user32.ShowWindow(hwnd, self.SW_SHOWNOACTIVATE if shown else self.SW_HIDE)
            if shown:
                self.keep_on_top(window)
                self.user32.RedrawWindow(hwnd, None, None, self.RDW_REPAINT)

        window.native.Invoke(System.Action(apply))

    def full_screen(self) -> bool:
        state = self.ctypes.c_int(0)
        try:
            if self.shell32.SHQueryUserNotificationState(self.ctypes.byref(state)) != 0:
                return False
        except Exception:
            return False
        return state.value in self._FULL_SCREEN_STATES


@functools.cache
def _made_not_to_activate(titles: tuple[str, ...]) -> None:
    """pywebview makes its windows with these *titles* so that opening or showing them leaves the focus where it is.

    pywebview's own ``focus=False`` only marks the window for clicks. Its show() activates the window all the same, it
    activates a transparent one again as its page starts to load, and WinForms loses the mark when a window made hidden
    turns opaque. Windows lets an app in the background do that once nobody has used the PC for a while, which is when
    Row-Bot works.
    """
    import ctypes

    from webview.platforms.winforms import BrowserView

    user32 = ctypes.WinDLL("user32")
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_longlong
    user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.SetWindowLongPtrW.restype = ctypes.c_longlong
    user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_longlong]
    ordinary = BrowserView.BrowserForm

    def make(window: Any, *args: Any) -> Any:
        form = ordinary(window, *args)
        if window.title not in titles:
            return form
        show = form.Show

        def show_beside() -> None:
            hwnd = form.Handle.ToInt64()
            style = user32.GetWindowLongPtrW(hwnd, _Windows.GWL_EXSTYLE)
            user32.SetWindowLongPtrW(hwnd, _Windows.GWL_EXSTYLE, style | _Windows.WS_EX_NOACTIVATE)
            user32.ShowWindow(hwnd, _Windows.SW_SHOWNOACTIVATE)
            show()  # Visible already, so WinForms only does the rest of its own work.

        form.Show = show_beside
        form.Activate = lambda: None
        # pywebview gives the page the keyboard once the window is up.
        form.Shown -= form.on_shown
        form.Shown += lambda *_args: window.events.shown.set()
        return form

    BrowserView.BrowserForm = make


class _Mac:
    """AppKit for the window and cursor; CoreGraphics (ctypes) for other windows' bounds, in points."""

    def __init__(self) -> None:
        import ctypes
        import ctypes.util

        self.ctypes = ctypes
        self.cg = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreGraphics"))
        self.cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation"))
        cf, cg = self.cf, self.cg
        cg.CGWindowListCopyWindowInfo.restype = ctypes.c_void_p
        cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        cf.CFDictionaryGetValue.restype = ctypes.c_void_p
        cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        cf.CFNumberGetValue.restype = ctypes.c_bool
        cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        cf.CFRelease.argtypes = [ctypes.c_void_p]

        class CGRect(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double), ("w", ctypes.c_double), ("h", ctypes.c_double)]

        self.CGRect = CGRect
        cg.CGRectMakeWithDictionaryRepresentation.restype = ctypes.c_bool
        cg.CGRectMakeWithDictionaryRepresentation.argtypes = [ctypes.c_void_p, ctypes.POINTER(CGRect)]
        self.keys = {name: ctypes.c_void_p.in_dll(cg, name).value
                     for name in ("kCGWindowLayer", "kCGWindowOwnerPID", "kCGWindowBounds", "kCGWindowNumber",
                                  "kCGWindowAlpha")}
        self.pid = os.getpid()
        from PyObjCTools import AppHelper

        self.on_main = AppHelper.callAfter

    def prepare(self, window: Any) -> bool:
        """pywebview's Cocoa window is already transparent and takes clicks: none until
        ``set_click_through`` says so, the first one counts, and the window goes where it is put."""
        try:
            _pet_windows_where_marked()
            setattr(window.native, _PET_WINDOW, True)
            return self.set_click_through(window, True)
        except Exception:
            logger.warning("Buddy pet: window setup failed", exc_info=True)
            return False

    def float_over_apps(self, titles: tuple[str, ...]) -> None:
        try:
            _made_as_panels(titles)
        except Exception:
            logger.warning("Buddy's stage won't show over an app in full screen", exc_info=True)

    def reveal(self, window: Any) -> None:
        # Not pywebview's show(): that brings all of Row-Bot in front of the app Row-Bot is using.
        self.on_main(window.native.orderFrontRegardless)

    def on_every_space(self, window: Any) -> None:
        try:
            # NSWindowCollectionBehavior: can join all Spaces, beside an app in full screen too, and stays out of
            # the window cycle.
            self.on_main(window.native.setCollectionBehavior_, (1 << 0) | (1 << 6) | (1 << 8))
        except Exception:
            logger.warning("Buddy's stage stays on one desktop", exc_info=True)

    def set_click_through(self, window: Any, through: bool) -> bool:
        try:
            self.on_main(window.native.setIgnoresMouseEvents_, bool(through))
            return True
        except Exception:
            return False

    def place(self, window: Any, frame: Rect) -> bool:
        try:
            from AppKit import NSMakeRect, NSScreen

            height = NSScreen.screens()[0].frame().size.height
            rect = NSMakeRect(frame.x, height - frame.y - frame.height, frame.width, frame.height)
            self.on_main(window.native.setFrame_display_, rect, True)
            return True
        except Exception:
            return False

    def cursor(self) -> tuple[float, float] | None:
        try:
            from AppKit import NSEvent, NSScreen

            point = NSEvent.mouseLocation()
            height = NSScreen.screens()[0].frame().size.height
            return float(point.x), float(height - point.y)
        except Exception:
            return None

    def frame(self, window: Any) -> Rect | None:
        try:
            from AppKit import NSScreen

            frame = window.native.frame()
            height = NSScreen.screens()[0].frame().size.height
            return Rect(frame.origin.x, height - frame.origin.y - frame.size.height, frame.size.width,
                        frame.size.height)
        except Exception:
            return None

    def mixed_scales(self) -> bool:
        return False  # points are the same on every screen: the page's own coordinates hold

    def keep_on_top(self, window: Any) -> None:
        return None  # pywebview's floating level holds

    def scale(self, window: Any) -> float:
        return 1.0  # AppKit frames are already points, as pywebview's moves are

    def _number(self, dictionary, key: str) -> float | None:
        value = self.cf.CFDictionaryGetValue(dictionary, self.keys[key])
        if not value:
            return None
        out = self.ctypes.c_double()
        # 13: kCFNumberDoubleType, matching the buffer; CoreFoundation converts the integer keys exactly.
        return out.value if self.cf.CFNumberGetValue(value, 13, self.ctypes.byref(out)) else None

    def _listed(self, limit: int) -> list[tuple[int, OtherWindow]]:
        """Ordinary windows (layer 0) front to back, with their owner's pid, Row-Bot's own included."""
        found: list[tuple[int, OtherWindow]] = []
        array = self.cg.CGWindowListCopyWindowInfo(1 | 16, 0)  # on screen only, no desktop elements
        if not array:
            return found
        try:
            for index in range(min(self.cf.CFArrayGetCount(array), 200)):  # front to back
                info = self.cf.CFArrayGetValueAtIndex(array, index)
                if self._number(info, "kCGWindowLayer") != 0:
                    continue
                if (self._number(info, "kCGWindowAlpha") or 0) <= 0:
                    continue
                rect = self.CGRect()
                bounds = self.cf.CFDictionaryGetValue(info, self.keys["kCGWindowBounds"])
                if not bounds or not self.cg.CGRectMakeWithDictionaryRepresentation(bounds, self.ctypes.byref(rect)):
                    continue
                if rect.w < 120 or rect.h < 80:
                    continue
                found.append((int(self._number(info, "kCGWindowOwnerPID") or 0),
                              OtherWindow(int(self._number(info, "kCGWindowNumber") or 0),
                                          Rect(rect.x, rect.y, rect.w, rect.h))))
                if len(found) >= limit:
                    break
        finally:
            self.cf.CFRelease(array)
        return found

    def windows(self) -> list[OtherWindow]:
        return [window for pid, window in self._listed(48) if pid != self.pid][:32]

    def full_screen(self) -> bool:
        # A full-screen app's own Space holds no other app's windows, Buddy's included.
        return False

    def show(self, window: Any, shown: bool) -> None:
        (window.show if shown else window.hide)()

    def foreground(self) -> OtherWindow | None:
        return window_in_use(self._listed(1), self.pid)


_PET_WINDOW = "row_bot_pet_window"  # set on the pet's NSWindow


@functools.cache
def _pet_windows_where_marked() -> None:
    """Two AppKit answers of pywebview's windows, changed in marked windows only.

    Its web view acts on the click that activates Row-Bot: WebKit says no, so a
    click on an inactive window only brings it forward. And the window stays
    where it is put: AppKit moves a window with a title bar (pywebview's
    frameless ones have a hidden one) below the menu bar, which would push Buddy
    down when the bubble's empty room above it reaches off the screen. Every
    unmarked window (the main one) keeps both answers. The methods are added to
    pywebview's classes once: swapping a live web view's class instead crashed
    macOS 27, as WebKit observes its views.
    """
    import objc
    from webview.platforms.cocoa import BrowserView

    host = BrowserView.WebKitHost

    def acceptsFirstMouse_(self, event):
        if getattr(self.window(), _PET_WINDOW, False):
            return True
        return objc.super(host, self).acceptsFirstMouse_(event)

    frame_host = BrowserView.WindowHost

    def constrainFrameRect_toScreen_(self, frame, screen):
        if getattr(self, _PET_WINDOW, False):
            return frame
        return objc.super(frame_host, self).constrainFrameRect_toScreen_(frame, screen)

    objc.classAddMethods(host, [acceptsFirstMouse_])
    objc.classAddMethods(frame_host, [constrainFrameRect_toScreen_])


@functools.cache
def _made_as_panels(titles: tuple[str, ...]) -> None:
    """pywebview makes its windows with these *titles* as panels that don't activate Row-Bot.

    Over another app in full screen, macOS shows no ordinary window of an app that has a Dock icon, whatever
    its collection behaviour; a panel of this kind it does. Clicking one leaves the app in use in front too.
    A window can't become a panel later, so this is settled as pywebview makes it.
    """
    import AppKit
    import objc
    from webview.platforms.cocoa import BrowserView

    class RowBotFloatingPanel(AppKit.NSPanel):
        def initWithContentRect_styleMask_backing_defer_(self, rect, mask, backing, defer):
            panel = objc.super(RowBotFloatingPanel, self).initWithContentRect_styleMask_backing_defer_(
                rect, mask | (1 << 7), backing, defer)  # NSWindowStyleMaskNonactivatingPanel
            if panel is not None:
                panel.setHidesOnDeactivate_(False)
            return panel

        def canBecomeKeyWindow(self):
            return False

        def constrainFrameRect_toScreen_(self, frame, screen):
            return frame  # The stage covers the menu bar too.

    ordinary, make = BrowserView.WindowHost, BrowserView.__init__

    def __init__(self, window):
        BrowserView.WindowHost = RowBotFloatingPanel if window.title in titles else ordinary
        try:
            make(self, window)
        finally:
            BrowserView.WindowHost = ordinary

    BrowserView.__init__ = __init__


def pet_native(platform: str | None = None) -> PetNative | None:
    """The pet's OS adapter here, or None (Linux, or the OS refused): the pet then stays opaque."""

    name = (platform or sys.platform).lower()
    try:
        if name == "win32":
            return _Windows()
        if name == "darwin":
            return _Mac()
    except Exception:
        logger.warning("Buddy pet: native helpers unavailable", exc_info=True)
    return None
