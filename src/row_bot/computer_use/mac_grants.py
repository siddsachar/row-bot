"""The two macOS permissions computer use needs: Accessibility and Screen Recording (CU-MAC-GRANTS).

Row-Bot runs Cua Driver as its own child (``mcp --direct``), so macOS counts both grants against
Row-Bot, and in that mode Cua never raises the system prompts itself (Cua 0.20.0,
``host_owns_permission_ux``). Row-Bot asks, on the person's press: the prompts also put Row-Bot
in each list, so there is only a switch to turn on.

A process that started without a grant can keep reading it as off: Screen Recording from macOS's
per-process cache, and Accessibility too on macOS 27. A fresh child process reads each grant as it
is now, so the setup step ticks it as soon as it lands; while this run of Row-Bot still reads one
as off, it needs a restart to use it.
Asking for Screen Recording needs a fresh process too: from the app's own, macOS 27 showed no
prompt and left Row-Bot out of the list, most likely because it had already read the grant there
and macOS caches that answer.
Nothing here runs anywhere but macOS.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

GRANTS = ("accessibility", "screen_recording")
PANE_URLS = {
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "screen_recording": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
}
# Privacy & Security itself, when a pane's own link doesn't open (a macOS that renamed it).
PRIVACY_URL = "x-apple.systempreferences:com.apple.preference.security"
# A chat waiting for the restart carries on only when Row-Bot comes back soon after.
RESUME_WITHIN_SECONDS = 30 * 60
RESUME_KEY = "resume_after_restart"
ASKED_KEY = "mac_permissions_asked"

_FRAMEWORKS = "/System/Library/Frameworks"
# Read in a child process: its Screen Recording answer isn't the cached one of this process.
_PROBE = (
    "import ctypes,json\n"
    f"ax=ctypes.CDLL('{_FRAMEWORKS}/ApplicationServices.framework/ApplicationServices')\n"
    f"cg=ctypes.CDLL('{_FRAMEWORKS}/CoreGraphics.framework/CoreGraphics')\n"
    "ax.AXIsProcessTrusted.restype=ctypes.c_bool\n"
    "cg.CGPreflightScreenCaptureAccess.restype=ctypes.c_bool\n"
    "print(json.dumps({'accessibility':bool(ax.AXIsProcessTrusted()),"
    "'screen_recording':bool(cg.CGPreflightScreenCaptureAccess())}))\n"
)
# Asked by a child process that hasn't read the grant first (see above).
_ASK_SCREEN_RECORDING = (
    "import ctypes\n"
    f"cg=ctypes.CDLL('{_FRAMEWORKS}/CoreGraphics.framework/CoreGraphics')\n"
    "cg.CGRequestScreenCaptureAccess.restype=ctypes.c_bool\n"
    "cg.CGRequestScreenCaptureAccess()\n"
)


@dataclass(frozen=True)
class MacPermissions:
    accessibility: bool
    screen_recording: bool
    # A grant is on, but this run of Row-Bot, started without it, can't use it: a restart finishes it.
    restart_needed: bool = False

    @property
    def missing(self) -> tuple[str, ...]:
        return tuple(name for name in GRANTS if not getattr(self, name))


def on_mac() -> bool:
    return platform.system().casefold() == "darwin"


def _framework(name: str) -> Any:
    import ctypes

    return ctypes.CDLL(f"{_FRAMEWORKS}/{name}.framework/{name}")


def _here() -> dict[str, bool]:
    """This process's own answers (Screen Recording's is cached from when it started)."""

    import ctypes

    ax = _framework("ApplicationServices")
    cg = _framework("CoreGraphics")
    ax.AXIsProcessTrusted.restype = ctypes.c_bool
    cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
    return {
        "accessibility": bool(ax.AXIsProcessTrusted()),
        "screen_recording": bool(cg.CGPreflightScreenCaptureAccess()),
    }


def _fresh() -> dict[str, bool] | None:
    """The grants as they are now, read by a new child process; None when it can't say."""

    try:
        completed = subprocess.run(  # noqa: S603 - this Python, a fixed probe
            [sys.executable, "-I", "-S", "-c", _PROBE],
            capture_output=True, text=True, timeout=10, check=False,
        )
        answer = json.loads(completed.stdout.strip().splitlines()[-1])
        return {name: answer[name] is True for name in GRANTS}
    except Exception:  # noqa: BLE001 - the step then shows this run's own answers
        logger.debug("The macOS permission probe didn't answer", exc_info=True)
        return None


def missing_here() -> tuple[str, ...]:
    """The grants this run of Row-Bot can't use (cheap: for readiness); () off macOS."""

    if not on_mac():
        return ()
    try:
        here = _here()
    except Exception:  # noqa: BLE001 - diagnostics still say what's wrong
        logger.debug("Could not read the macOS permissions", exc_info=True)
        return ()
    return tuple(name for name in GRANTS if not here[name])


def status() -> MacPermissions | None:
    """Each grant as it is now, and whether a restart finishes them; None off macOS."""

    if not on_mac():
        return None
    try:
        here = _here()
    except Exception:  # noqa: BLE001
        logger.debug("Could not read the macOS permissions", exc_info=True)
        return None
    now = _fresh() or here
    return MacPermissions(
        accessibility=now["accessibility"],
        screen_recording=now["screen_recording"],
        restart_needed=any(now[name] and not here[name] for name in GRANTS),
    )


def ask(grant: str) -> bool:
    """Ask macOS for one grant with its own prompt, which also puts Row-Bot in that list.

    macOS may show a prompt only once, so asking again also opens the grant's pane. True when it did."""

    if grant not in GRANTS:
        raise ValueError(f"Unknown macOS permission: {grant}")
    if not on_mac():
        raise RuntimeError("macOS permissions exist only on a Mac")
    before = asked()
    (_prompt_accessibility if grant == "accessibility" else _prompt_screen_recording)()
    _save({ASKED_KEY: [name for name in GRANTS if name == grant or name in before]})
    if grant not in before:
        return False
    open_pane(grant)
    return True


def _prompt_accessibility() -> None:
    """``AXIsProcessTrustedWithOptions`` with the prompt option."""

    import ctypes

    cf = _framework("CoreFoundation")
    ax = _framework("ApplicationServices")
    key = ctypes.c_void_p.in_dll(ax, "kAXTrustedCheckOptionPrompt")
    true = ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue")
    keys = (ctypes.c_void_p * 1)(key.value)
    values = (ctypes.c_void_p * 1)(true.value)
    cf.CFDictionaryCreate.restype = ctypes.c_void_p
    cf.CFDictionaryCreate.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long,
                                      ctypes.c_void_p, ctypes.c_void_p]
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    options = cf.CFDictionaryCreate(
        None, keys, values, 1,
        ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryKeyCallBacks")),
        ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryValueCallBacks")),
    )
    ax.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
    ax.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
    try:
        ax.AXIsProcessTrustedWithOptions(options)
    finally:
        cf.CFRelease(options)


def _prompt_screen_recording() -> None:
    """``CGRequestScreenCaptureAccess``, from a new child of Row-Bot, so macOS counts it against Row-Bot."""

    try:
        subprocess.run(  # noqa: S603 - this Python, a fixed request
            [sys.executable, "-I", "-S", "-c", _ASK_SCREEN_RECORDING],
            capture_output=True, timeout=10, check=True,
        )
    except subprocess.TimeoutExpired:
        logger.debug("macOS's Screen Recording prompt is still waiting for its answer")


def asked() -> tuple[str, ...]:
    """The grants Row-Bot has asked macOS for."""

    saved = _settings().get(ASKED_KEY)
    return tuple(name for name in GRANTS if isinstance(saved, list) and name in saved)


def open_pane(grant: str) -> None:
    """Open the exact Privacy & Security pane for one grant, else Privacy & Security itself."""

    try:
        url = PANE_URLS[grant]
    except KeyError as exc:
        raise ValueError(f"Unknown macOS permission: {grant}") from exc
    for target in (url, PRIVACY_URL):
        completed = subprocess.run(  # noqa: S603 - fixed executable and fixed links
            ["open", target], capture_output=True, timeout=15, check=False,
        )
        if completed.returncode == 0:
            return
    raise RuntimeError("macOS didn't open Privacy & Security")


def app_bundle(environ: dict[str, str] | None = None) -> Path | None:
    """Row-Bot.app: the app the macOS host runs as, else the one this Python is inside."""

    env = os.environ if environ is None else environ
    for start in (env.get("ROW_BOT_HOST_EXECUTABLE", ""), sys.executable):
        if not start:
            continue
        for parent in Path(start).parents:
            if parent.suffix.casefold() == ".app":
                return parent
    return None


def other_copy() -> str:
    """Another Row-Bot.app on this Mac with this one's bundle id ("" for none).

    macOS keeps one grant per bundle id, for the copy that was allowed: switching Row-Bot on in the
    list can allow the other copy, and this one still reads as off."""

    global _OTHER_COPY
    if _OTHER_COPY is None:
        _OTHER_COPY = _find_other_copy()
    return _OTHER_COPY


_OTHER_COPY: str | None = None


def _find_other_copy() -> str:
    import plistlib

    bundle = app_bundle()
    if bundle is None:
        return ""
    try:
        with (bundle / "Contents" / "Info.plist").open("rb") as handle:
            identifier = str(plistlib.load(handle).get("CFBundleIdentifier") or "")
        if not identifier or not all(part.isalnum() or part in ".-" for part in identifier):
            return ""
        found = subprocess.run(  # noqa: S603 - fixed executable; the id is checked above
            ["mdfind", f"kMDItemCFBundleIdentifier == '{identifier}'"],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except Exception:  # noqa: BLE001 - the hint is only a hint
        logger.debug("Could not look for another copy of Row-Bot", exc_info=True)
        return ""
    here = bundle.resolve()
    copies = [Path(line.strip()) for line in found.stdout.splitlines() if line.strip()]
    copies = [path for path in copies if path.suffix.casefold() == ".app" and path.resolve() != here]
    # The installed copy is the one a person most likely allowed (a Mac can hold old downloads too).
    installed = [path for path in copies if path.parent in (Path("/Applications"), Path.home() / "Applications")]
    return str((installed or copies or [""])[0])


def show_app() -> None:
    """Show Row-Bot.app in Finder, to drag into a list the prompt didn't add it to."""

    bundle = app_bundle()
    if bundle is None or not bundle.is_dir():
        raise RuntimeError("Row-Bot isn't running from its app here")
    subprocess.run(  # noqa: S603 - fixed executable, the app's own path
        ["open", "-R", str(bundle)], capture_output=True, timeout=15, check=True,
    )


def can_restart(environ: dict[str, str] | None = None) -> bool:
    """Whether the macOS app restarts Row-Bot when asked (a source run has nothing to start it again)."""

    env = os.environ if environ is None else environ
    return on_mac() and env.get("ROW_BOT_NATIVE_TRAY_HOST") == "1"


def restart(conversation_id: str = "", revision: str = "", *, now: float | None = None) -> None:
    """Restart Row-Bot to finish the grants; the chat waiting for computer use then carries on, if it
    is still as it was (*revision*, its latest saved state when the person pressed Restart)."""

    from row_bot.access.launcher_control import request_launcher_relaunch

    if not can_restart():
        raise RuntimeError("Nothing here restarts Row-Bot")
    _save({RESUME_KEY: {"conversation_id": conversation_id, "revision": revision,
                        "at": time.time() if now is None else now}})
    if not request_launcher_relaunch().accepted:
        _save({RESUME_KEY: None})
        raise RuntimeError("Row-Bot's launcher didn't take the restart")


def take_resume(*, now: float | None = None) -> tuple[str, str]:
    """The chat to carry on after a restart for the grants and its revision then (("", "") for none);
    read once."""

    found = waiting_resume(now=now)
    if RESUME_KEY in _settings():
        _save({RESUME_KEY: None})
    return found


def restarted_to_finish(*, now: float | None = None) -> bool:
    """Whether the person pressed Restart to finish moments ago (asked before ``take_resume``)."""

    marker = _settings().get(RESUME_KEY)
    at = marker.get("at") if isinstance(marker, dict) else None
    return isinstance(at, (int, float)) and 0 <= (time.time() if now is None else now) - at <= RESUME_WITHIN_SECONDS


def waiting_resume(*, now: float | None = None) -> tuple[str, str]:
    """What ``take_resume`` would give, left in place: the launcher opens the window on that chat."""

    marker = _settings().get(RESUME_KEY)
    if not isinstance(marker, dict):
        return "", ""
    at = marker.get("at")
    elapsed = (time.time() if now is None else now) - (at if isinstance(at, (int, float)) else 0)
    conversation_id = marker.get("conversation_id")
    revision = marker.get("revision")
    if (not isinstance(conversation_id, str) or not isinstance(revision, str)
            or not 0 <= elapsed <= RESUME_WITHIN_SECONDS):
        return "", ""
    return conversation_id, revision


def _settings() -> dict[str, Any]:
    from row_bot.computer_use.readiness import _read_json, _settings_path

    return _read_json(_settings_path())


def _save(values: dict[str, Any]) -> None:
    from row_bot.computer_use.readiness import _read_json, _settings_path, _write_settings

    settings = _read_json(_settings_path())
    for key, value in values.items():
        if value is None:
            settings.pop(key, None)
        else:
            settings[key] = value
    _write_settings(settings)
