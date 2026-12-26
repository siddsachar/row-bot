"""The desktop pet's OS adapter on this machine: it loads, reads the cursor and
lists other apps' windows as bare frames (read-only), and on macOS lets the
click that brings Row-Bot forward reach the pet and its window go where it is
put. No window is shown."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import math
import sys
import threading
from types import SimpleNamespace

import pytest

from row_bot.buddy.pet import OtherWindow
from row_bot.buddy.pet_native import pet_native

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="the desktop pet is Windows and macOS only")
def test_the_adapter_reads_the_cursor_and_other_windows_frames_here():
    native = pet_native()
    assert native is not None

    point = native.cursor()
    assert point is None or (len(point) == 2 and all(math.isfinite(value) for value in point))

    windows = native.windows()
    assert len(windows) <= 32
    for window in windows:
        assert isinstance(window, OtherWindow)
        assert window.id > 0  # a real window number/handle, read with the right type
        assert window.frame.width >= 120 and window.frame.height >= 80

    front = native.foreground()
    assert front is None or (isinstance(front, OtherWindow) and front.frame.width >= 120)


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit's first click is macOS's")
def test_on_macos_one_click_reaches_the_pet_while_other_windows_keep_webkits_answer():
    """With another app active, AppKit asks the clicked view whether the click that brings
    Row-Bot forward may act too. The pet's web view says yes, so one click opens its bubble;
    the main window's keeps WebKit's own answer. No window is shown."""
    import AppKit
    import objc
    from webview.platforms.cocoa import BrowserView

    def window_with_web_view():
        rect = AppKit.NSMakeRect(0, 0, 200, 200)
        window = BrowserView.WindowHost.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, AppKit.NSWindowStyleMaskBorderless, AppKit.NSBackingStoreBuffered, False)
        window.focus = True
        view = BrowserView.WebKitHost.alloc().initWithFrame_(rect)
        window.setContentView_(view)
        return window, view

    def click_on(view):
        return AppKit.NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
            AppKit.NSEventTypeLeftMouseDown, AppKit.NSMakePoint(100, 100), 0, 0, view.window().windowNumber(), None, 0,
            1, 1.0)

    def first_click(view):  # through the Objective-C runtime, as AppKit asks
        return view.methodForSelector_(b"acceptsFirstMouse:")(view, click_on(view))

    pet, pet_view = window_with_web_view()
    _main, main_view = window_with_web_view()
    native = pet_native()
    assert native.prepare(SimpleNamespace(native=pet))
    assert native.prepare(SimpleNamespace(native=pet))  # safe to repeat

    assert first_click(pet_view) is True
    webkit = objc.lookUpClass("WKWebView").instanceMethodForSelector_(b"acceptsFirstMouse:")
    assert first_click(main_view) == webkit(main_view, click_on(main_view))


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit's menu-bar rule is macOS's")
def test_on_macos_the_pets_window_goes_where_it_is_put_even_past_the_menu_bar():
    """AppKit keeps a titled window (pywebview's frameless ones are) below the menu bar. The pet's window has
    empty room above Buddy, so that pushed Buddy off the window it sits on. No window is shown."""
    import AppKit
    from webview.platforms.cocoa import BrowserView

    def window():
        return BrowserView.WindowHost.alloc().initWithContentRect_styleMask_backing_defer_(
            AppKit.NSMakeRect(0, 0, 200, 200), AppKit.NSWindowStyleMaskTitled, AppKit.NSBackingStoreBuffered, False)

    pet, main = window(), window()
    assert pet_native().prepare(SimpleNamespace(native=pet))
    screen = AppKit.NSScreen.screens()[0]
    above = AppKit.NSMakeRect(40, screen.frame().size.height - 100, 200, 200)  # half of it over the top edge

    assert pet.constrainFrameRect_toScreen_(above, screen).origin.y == above.origin.y
    assert main.constrainFrameRect_toScreen_(above, screen).origin.y < above.origin.y


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit's panels are macOS's")
def test_on_macos_the_stage_and_pill_are_panels_that_dont_activate_row_bot(monkeypatch):
    """macOS shows no ordinary window of a Dock app over another app in full screen: the pill, with its Stop, was
    missing there (T26). Only windows with the stage's titles are panels. No window is shown."""
    import AppKit
    from webview.platforms.cocoa import BrowserView

    from row_bot.buddy import pet_native as module

    def make(self, window):  # as pywebview makes its windows
        self.window = BrowserView.WindowHost.alloc().initWithContentRect_styleMask_backing_defer_(
            AppKit.NSMakeRect(0, 0, 200, 200), AppKit.NSWindowStyleMaskTitled, AppKit.NSBackingStoreBuffered, False)

    monkeypatch.setattr(BrowserView, "__init__", make)
    module._made_as_panels.cache_clear()
    pet_native().float_over_apps(("Row-Bot pill",))
    try:
        pill = BrowserView(SimpleNamespace(title="Row-Bot pill")).window
        main = BrowserView(SimpleNamespace(title="Row-Bot")).window
    finally:
        module._made_as_panels.cache_clear()

    assert pill.isKindOfClass_(AppKit.NSPanel) and pill.styleMask() & AppKit.NSWindowStyleMaskNonactivatingPanel
    assert not pill.hidesOnDeactivate() and not pill.canBecomeKeyWindow()
    assert not main.isKindOfClass_(AppKit.NSPanel)


@pytest.mark.skipif(sys.platform != "win32", reason="how pywebview's WinForms windows take the focus")
def test_on_windows_opening_the_stage_and_pill_leaves_the_focus_where_it_is(monkeypatch):
    """pywebview activates a window as it is built, shown and loaded, focus=False or not, so the pill could take the
    keyboard from the app Row-Bot works in. On a desktop of its own: no window is seen."""
    import clr

    clr.AddReference("System.Windows.Forms")
    from System import Windows
    from webview.platforms.winforms import BrowserView

    from row_bot.buddy import pet_native as module
    from row_bot.buddy.stage_host import PILL_TITLE, STAGE_TITLE

    user32 = ctypes.WinDLL("user32")
    user32.CreateDesktopW.restype = ctypes.c_void_p
    user32.CreateDesktopW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                      ctypes.c_uint, ctypes.c_void_p]
    user32.SetThreadDesktop.argtypes = [ctypes.c_void_p]
    user32.CloseDesktop.argtypes = [ctypes.c_void_p]
    user32.GetActiveWindow.restype = ctypes.c_void_p
    user32.SetActiveWindow.argtypes = [ctypes.c_void_p]
    user32.WindowFromPoint.restype = ctypes.c_void_p
    user32.WindowFromPoint.argtypes = [ctypes.wintypes.POINT]

    class Form(Windows.Forms.Form):  # What pywebview's own window does (webview/platforms/winforms.py).
        def __init__(self, window, _cache):
            super().__init__()
            self.TopMost = window.on_top
            self.Shown += self.on_shown

        def on_shown(self, *_args):
            page = Windows.Forms.TextBox()
            self.Controls.Add(page)
            page.Focus()

    def settle():
        for _ in range(8):
            Windows.Forms.Application.DoEvents()

    def open_as_pywebview_does(title, native, on_top):
        window = SimpleNamespace(title=title, on_top=on_top, events=SimpleNamespace(shown=threading.Event()))
        form = window.native = BrowserView.BrowserForm(window, None)
        window.show = lambda: (form.Show(), form.Activate())
        form.Opacity = 0
        form.Show()
        form.Hide()
        form.Opacity = 1
        settle()
        window.show()  # Its page starts to load.
        settle()
        assert native.prepare(window)
        native.set_click_through(window, False)
        native.reveal(window)
        settle()
        return form

    found = {}

    def run():
        try:
            assert desktop and user32.SetThreadDesktop(desktop)
            native = pet_native()
            native.float_over_apps((STAGE_TITLE, PILL_TITLE))
            in_use = Windows.Forms.Form()
            in_use.Show()
            for title, on_top in ((STAGE_TITLE, False), (PILL_TITLE, False), ("Row-Bot", True)):
                user32.SetActiveWindow(in_use.Handle.ToInt64())
                form = open_as_pywebview_does(title, native, on_top)
                style = native.user32.GetWindowLongPtrW(ctypes.c_void_p(form.Handle.ToInt64()), native.GWL_EXSTYLE)
                found[title] = {"took the focus": user32.GetActiveWindow() != in_use.Handle.ToInt64(),
                                "a click takes it": not style & native.WS_EX_NOACTIVATE,
                                "seen": form.Visible, "on top": bool(style & 0x8),
                                "takes clicks": user32.WindowFromPoint(
                                    ctypes.wintypes.POINT(form.Left + form.Width // 2, form.Top + form.Height // 2)
                                ) == form.Handle.ToInt64()}
                form.Close()
            in_use.Close()
            settle()
        except BaseException as exc:
            found["failed"] = repr(exc)

    monkeypatch.setattr(BrowserView, "BrowserForm", Form)
    module._made_not_to_activate.cache_clear()
    try:
        desktop = user32.CreateDesktopW("row-bot-test-focus", None, None, 0, 0x10000000, None)
        thread = threading.Thread(target=run)
        thread.start()
        thread.join(30)
        user32.CloseDesktop(desktop)
    finally:
        module._made_not_to_activate.cache_clear()

    beside = {"took the focus": False, "a click takes it": False, "seen": True, "on top": True, "takes clicks": True}
    assert found == {
        STAGE_TITLE: beside,
        PILL_TITLE: beside,
        "Row-Bot": {"took the focus": True, "a click takes it": True, "seen": True, "on top": True,
                    "takes clicks": True},
    }


def test_elsewhere_there_is_no_adapter_and_the_pet_stays_an_ordinary_window():
    assert pet_native("linux") is None


@pytest.mark.skipif(sys.platform != "win32", reason="Win32's own window order")
def test_on_windows_buddy_is_put_above_other_windows_without_moving_it_or_taking_the_keyboard():
    native = pet_native()
    asked: list[tuple] = []
    native.user32 = SimpleNamespace(SetWindowPos=lambda *values: asked.append(values))
    native.keep_on_top(SimpleNamespace(native=SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: 77))))

    (hwnd, after, *_box, flags), = asked
    topmost = 2 ** (8 * ctypes.sizeof(ctypes.c_void_p)) - 1  # HWND_TOPMOST, -1
    assert hwnd.value == 77 and after.value == topmost
    stays, keeps_size, no_focus = 0x0002, 0x0001, 0x0010
    assert flags & stays and flags & keeps_size and flags & no_focus and not flags & 0x0004


@pytest.mark.skipif(sys.platform != "win32", reason="Win32's own monitors")
@pytest.mark.parametrize(("dpis", "mixed"), [([144], False), ([96, 96], False), ([144, 96], True), ([], False)])
def test_on_windows_screens_of_different_scales_are_told_from_screens_of_one(monkeypatch, dpis, mixed):
    native = pet_native()

    class Dpi:
        def __call__(self, monitor, _kind, across, down) -> int:
            across._obj.value = down._obj.value = dpis[monitor - 1]
            return 0

    def monitors(_dc, _clip, visit, _data) -> bool:
        return all(visit(number, None, None, 0) for number in range(1, len(dpis) + 1))

    native.user32 = SimpleNamespace(EnumDisplayMonitors=monitors)
    monkeypatch.setattr(native.ctypes, "windll", SimpleNamespace(shcore=SimpleNamespace(GetDpiForMonitor=Dpi())))
    assert native.mixed_scales() is mixed
