"""The desktop pet's OS adapter on this machine: it loads, reads the cursor and
lists other apps' windows as bare frames (read-only), and on macOS lets the
click that brings Row-Bot forward reach the pet and its window go where it is
put. No window is shown."""

from __future__ import annotations

import ctypes
import math
import sys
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
