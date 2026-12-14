"""Hold a desktop hotkey to talk (push to talk), in the Windows and macOS desktop apps.

Off by default. The page arms it only while a push-to-talk voice session is
open in a desktop window and the person chose a key on this computer; the
session ending, the page loading again and the window closing disarm it. So
it works only while Row-Bot runs, and only then takes that key from other
apps.

Windows: ``RegisterHotKey`` for exactly the chosen combination, on its own
thread with its own message queue (no keyboard hook, so no other keystroke is
ever seen), then ``GetAsyncKeyState`` of that one key until it is released.

macOS: Carbon's ``RegisterEventHotKey`` for exactly that combination, which
needs no permission and sees no other keystroke. It is registered on the app's
main run loop (where Carbon delivers it), and its pressed and released events
say when the key is held.
"""

from __future__ import annotations

import json
import logging
import queue
import sys
import threading
import time
from typing import Any, Callable, Protocol

logger = logging.getLogger(__name__)

_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_NOREPEAT = 0x4000
_VK_SPACE = 0x20
_VK_F13 = 0x7C
_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012
_HOTKEY_ID = 0x5242  # "RB"

# The keys the person can choose (the client lists the same three).
HOTKEYS: dict[str, tuple[int, int]] = {
    "ctrl+alt+space": (_MOD_CONTROL | _MOD_ALT, _VK_SPACE),
    "ctrl+shift+space": (_MOD_CONTROL | _MOD_SHIFT, _VK_SPACE),
    "f13": (0, _VK_F13),
}
# How often a held key is checked for release, and how long arming waits for the system.
POLL_SECONDS = 0.02
ARM_WAIT_SECONDS = 2.0


class HotkeySystem(Protocol):
    """The operating system's side, one listening thread at a time."""

    def register(self, modifiers: int, key: int) -> bool: ...
    def wait_pressed(self) -> bool: ...
    def is_down(self, key: int) -> bool: ...
    def unregister(self) -> None: ...
    def wake(self) -> None: ...


class _Windows:
    """user32 through ctypes: the hotkey's message queue, and the one key's state."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._wintypes = wintypes
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                             wintypes.UINT]
        self._user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                              wintypes.UINT, wintypes.UINT]
        self._user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        self._user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        self._user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM,
                                                    wintypes.LPARAM]
        self._user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self._user32.GetAsyncKeyState.restype = ctypes.c_short
        self._thread = 0

    def register(self, modifiers: int, key: int) -> bool:
        message = self._wintypes.MSG()
        # Give this thread its message queue first, so a wake can always reach it.
        self._user32.PeekMessageW(self._ctypes.byref(message), None, 0, 0, 0)
        self._thread = self._kernel32.GetCurrentThreadId()
        return bool(self._user32.RegisterHotKey(None, _HOTKEY_ID, modifiers | _MOD_NOREPEAT, key))

    def wait_pressed(self) -> bool:
        message = self._wintypes.MSG()
        while True:
            got = self._user32.GetMessageW(self._ctypes.byref(message), None, 0, 0)
            if got in (0, -1):
                return False
            if message.message == _WM_HOTKEY and message.wParam == _HOTKEY_ID:
                return True

    def is_down(self, key: int) -> bool:
        return bool(self._user32.GetAsyncKeyState(key) & 0x8000)

    def unregister(self) -> None:
        self._user32.UnregisterHotKey(None, _HOTKEY_ID)

    def wake(self) -> None:
        if self._thread:
            self._user32.PostThreadMessageW(self._thread, _WM_QUIT, 0, 0)


# macOS: the same keys as Carbon key codes and modifier flags.
_MAC_KEYS = {_VK_SPACE: 49, _VK_F13: 105}
_MAC_MODIFIERS = ((_MOD_CONTROL, 0x1000), (_MOD_ALT, 0x0800), (_MOD_SHIFT, 0x0200))
_MAC_PRESSED = 5  # kEventHotKeyPressed
_MAC_RELEASED = 6  # kEventHotKeyReleased


class Carbon(Protocol):
    """The few Carbon calls a hotkey needs (``_CarbonLibrary``, or a fake in tests)."""

    def install(self, on_event: Callable[[int], None]) -> Any: ...
    def register(self, code: int, modifiers: int) -> Any: ...
    def unregister(self, hotkey: Any) -> None: ...
    def remove(self, handler: Any) -> None: ...


class _MacOS:
    """A Carbon hotkey: registered on the main run loop, its pressed and released events queued here."""

    def __init__(self, on_main: Callable[[Callable[[], Any]], Any], carbon: Carbon | None = None) -> None:
        self._on_main = on_main
        self._carbon = carbon if carbon is not None else _CarbonLibrary()
        self._events: queue.Queue[str] = queue.Queue()
        self._down = False
        self._handler: Any = None
        self._hotkey: Any = None

    def _heard(self, kind: int) -> None:
        if kind == _MAC_PRESSED:
            self._events.put("pressed")
        elif kind == _MAC_RELEASED:
            self._events.put("released")

    def register(self, modifiers: int, key: int) -> bool:
        code = _MAC_KEYS.get(key)
        if code is None:
            return False
        flags = sum(mac for windows, mac in _MAC_MODIFIERS if modifiers & windows)

        def work() -> bool:
            self._handler = self._carbon.install(self._heard)
            self._hotkey = self._carbon.register(code, flags)
            if self._hotkey is None:
                self._carbon.remove(self._handler)
                self._handler = None
            return self._hotkey is not None

        return bool(self._on_main(work))

    def wait_pressed(self) -> bool:
        while True:
            event = self._events.get()
            if event == "wake":
                return False
            if event == "pressed":
                self._down = True
                return True

    def is_down(self, key: int) -> bool:
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                return self._down
            if event == "released":
                self._down = False
            elif event == "wake":
                self._events.put("wake")
                return False

    def unregister(self) -> None:
        hotkey, handler = self._hotkey, self._handler
        self._hotkey = self._handler = None

        def work() -> None:
            if hotkey is not None:
                self._carbon.unregister(hotkey)
            if handler is not None:
                self._carbon.remove(handler)

        self._on_main(work)

    def wake(self) -> None:
        self._events.put("wake")


class _CarbonLibrary:
    """Carbon through ctypes (macOS only; checked on a Mac, not in the deterministic lanes)."""

    _KEYBOARD = 0x6B657962  # 'keyb'
    _SIGNATURE = 0x52424F54  # 'RBOT'

    def __init__(self) -> None:
        import ctypes

        self._ctypes = ctypes
        self._lib = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")

        class EventTypeSpec(ctypes.Structure):
            _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]

        class EventHotKeyID(ctypes.Structure):
            _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]

        self._spec = EventTypeSpec
        self._id = EventHotKeyID
        self._callback_type = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        self._lib.GetApplicationEventTarget.restype = ctypes.c_void_p
        self._lib.GetEventKind.argtypes = [ctypes.c_void_p]
        self._lib.GetEventKind.restype = ctypes.c_uint32
        self._lib.InstallEventHandler.argtypes = [ctypes.c_void_p, self._callback_type, ctypes.c_ulong,
                                                  ctypes.POINTER(EventTypeSpec), ctypes.c_void_p,
                                                  ctypes.POINTER(ctypes.c_void_p)]
        self._lib.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, EventHotKeyID, ctypes.c_void_p,
                                                  ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        self._lib.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
        self._lib.RemoveEventHandler.argtypes = [ctypes.c_void_p]
        self._callbacks: dict[int, Any] = {}

    def install(self, on_event: Callable[[int], None]) -> Any:
        ctypes = self._ctypes

        def handle(_call: Any, event: Any, _data: Any) -> int:
            try:
                on_event(int(self._lib.GetEventKind(event)))
            except Exception:
                logger.debug("Voice hotkey event failed", exc_info=True)
            return 0

        callback = self._callback_type(handle)
        specs = (self._spec * 2)(self._spec(self._KEYBOARD, _MAC_PRESSED), self._spec(self._KEYBOARD, _MAC_RELEASED))
        handler = ctypes.c_void_p()
        status = self._lib.InstallEventHandler(self._lib.GetApplicationEventTarget(), callback, 2, specs, None,
                                               ctypes.byref(handler))
        if status != 0:
            return None
        self._callbacks[handler.value or 0] = callback  # Kept alive while installed.
        return handler.value

    def register(self, code: int, modifiers: int) -> Any:
        ctypes = self._ctypes
        hotkey = ctypes.c_void_p()
        status = self._lib.RegisterEventHotKey(code, modifiers, self._id(self._SIGNATURE, 1),
                                               self._lib.GetApplicationEventTarget(), 0, ctypes.byref(hotkey))
        return hotkey.value if status == 0 else None

    def unregister(self, hotkey: Any) -> None:
        self._lib.UnregisterEventHotKey(hotkey)

    def remove(self, handler: Any) -> None:
        if handler is not None:
            self._lib.RemoveEventHandler(handler)
            self._callbacks.pop(handler, None)


def _on_cocoa_main(work: Callable[[], Any]) -> Any:
    """Run *work* on the app's main thread (Cocoa's run loop) and return what it returned."""

    from Foundation import NSThread  # type: ignore[import-not-found]
    from PyObjCTools import AppHelper  # type: ignore[import-not-found]

    if NSThread.isMainThread():
        return work()
    done = threading.Event()
    result: dict[str, Any] = {}

    def run() -> None:
        try:
            result["value"] = work()
        except Exception:
            logger.warning("Voice hotkey could not be set on the main thread", exc_info=True)
        finally:
            done.set()

    AppHelper.callAfter(run)
    return result.get("value") if done.wait(ARM_WAIT_SECONDS) else None


class HoldHotkey:
    """One hold-to-talk hotkey for this process, armed by one window at a time."""

    def __init__(self, system: Callable[[], HotkeySystem], *, poll: float = POLL_SECONDS,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._system = system
        self._poll = poll
        self._sleep = sleep
        self._lock = threading.Lock()
        self._armed: tuple[str, str] | None = None
        self._stop: threading.Event | None = None
        self._live: HotkeySystem | None = None
        self._thread: threading.Thread | None = None

    @property
    def armed(self) -> tuple[str, str] | None:
        """The key and the window that armed it, or None."""

        return self._armed

    def arm(self, key: str, owner: str, on_hold: Callable[[bool], None]) -> bool:
        """Listen for *key* for *owner*; False when the key is unknown or another app holds it."""

        if key not in HOTKEYS:
            return False
        with self._lock:
            if self._armed == (key, owner):
                return True
        self.disarm()
        modifiers, code = HOTKEYS[key]
        system = self._system()
        stop = threading.Event()
        registered = threading.Event()
        result = {"ok": False}

        def listen() -> None:
            try:
                result["ok"] = system.register(modifiers, code)
            except Exception:
                logger.warning("Voice hotkey could not be registered", exc_info=True)
            registered.set()
            if not result["ok"]:
                return
            try:
                while not stop.is_set() and system.wait_pressed():
                    if stop.is_set():
                        break
                    on_hold(True)
                    while not stop.is_set() and system.is_down(code):
                        self._sleep(self._poll)
                    on_hold(False)
            except Exception:
                logger.warning("Voice hotkey stopped", exc_info=True)
            finally:
                system.unregister()

        thread = threading.Thread(target=listen, name="row-bot-voice-hotkey", daemon=True)
        thread.start()
        if not registered.wait(ARM_WAIT_SECONDS) or not result["ok"]:
            stop.set()
            return False
        with self._lock:
            self._armed = (key, owner)
            self._stop = stop
            self._live = system
            self._thread = thread
        return True

    def disarm(self, owner: str | None = None) -> bool:
        """Stop listening (only *owner*'s hotkey when given); True when nothing is left armed by it."""

        with self._lock:
            if self._armed is None or (owner is not None and self._armed[1] != owner):
                return True
            stop, system, thread = self._stop, self._live, self._thread
            self._armed = self._stop = self._live = self._thread = None
        if stop is not None:
            stop.set()
        if system is not None:
            system.wake()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        return True


_SHARED: HoldHotkey | None = None


def supported() -> bool:
    return sys.platform in {"win32", "darwin"}


def shared_hotkey() -> HoldHotkey | None:
    """The process's hotkey on Windows and macOS; None where it isn't offered."""

    global _SHARED
    if not supported():
        return None
    if _SHARED is None:
        _SHARED = HoldHotkey(_Windows if sys.platform == "win32" else (lambda: _MacOS(_on_cocoa_main)))
    return _SHARED


def window_hotkey(window: Any, hotkey: HoldHotkey | None = None) -> Callable[[str | None], bool] | None:
    """The bridge's ``voice_hotkey`` for one desktop window: arm a key, or disarm with None.

    A press and a release reach the window's page as a ``row-bot-voice-hotkey``
    event (``detail.held``). The window loading another page or closing
    disarms it.
    """

    hotkey = hotkey if hotkey is not None else shared_hotkey()
    if hotkey is None:
        return None
    owner = str(window.uid)

    def deliver(held: bool) -> None:
        script = ("window.dispatchEvent(new CustomEvent('row-bot-voice-hotkey', "
                  "{ detail: { held: " + json.dumps(bool(held)) + " } }));")
        try:
            (getattr(window, "run_js", None) or window.evaluate_js)(script)
        except Exception:
            pass

    def act(key: str | None) -> bool:
        if key is None:
            return hotkey.disarm(owner)
        return hotkey.arm(key, owner, deliver)

    def release(*_args: Any) -> None:
        hotkey.disarm(owner)

    window.events.before_load += release
    window.events.closed += release
    return act
