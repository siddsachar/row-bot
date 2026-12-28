"""An earlier Row-Bot that is still open when a newly installed one starts (U39).

Installing over an open Row-Bot (a new app dragged into Applications, ``install.sh``) leaves the earlier one
running. A start of the new version used to only bring the earlier one's window forward; on macOS that one even ran
on the new version's files, and its chats and settings failed. Now the new version says so, and with the person's
yes it quits the earlier one, as its icon's Quit does, and starts.

Only a Row-Bot of this same install counts: a program of an earlier version in this install's folder, or one of
this app whose own file is no longer the one at its path. Anything else (another copy on the same data folder, the
same version) is left alone, as before. The earlier version can't say what it is doing (5.5 has no way to), so the
person is always asked.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from row_bot import install_layout
from row_bot.brand import APP_DISPLAY_NAME
from row_bot.install_layout import InstallLayout

logger = logging.getLogger(__name__)

# How long the question stays on a Mac's screen when nobody answers: then the earlier Row-Bot is shown, as before.
_ASK_SECONDS = 600


@dataclass(frozen=True)
class OlderRunning:
    """The earlier Row-Bot that runs; ``version`` is "" when only its replaced files give it away."""

    version: str = ""

    @property
    def name(self) -> str:
        return f"{APP_DISPLAY_NAME} {self.version}" if self.version else f"An earlier {APP_DISPLAY_NAME}"


def _program_file(pid: int) -> str:
    """The file a process runs, where it is now; "" when it is gone or the system doesn't say."""
    if sys.platform == "darwin":
        # psutil falls back to the command line's path when the file is gone, which is what must be seen here.
        import ctypes

        path = ctypes.create_string_buffer(4096)
        length = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidpath(int(pid), path, len(path))
        return os.fsdecode(path.value) if length > 0 else ""
    import psutil

    try:
        return psutil.Process(pid).exe()
    except psutil.Error:
        return ""


def _command_line(pid: int) -> list[str]:
    import psutil

    try:
        return psutil.Process(pid).cmdline()
    except psutil.Error:
        return []


def _version_in(paths: Iterable[str], versions: Path) -> str:
    """The version whose folder in *versions* one of *paths* is in, or ""."""
    folder = os.path.normcase(os.path.realpath(versions)) + os.sep
    for path in paths:
        if not os.path.isabs(path):
            continue
        for spelled in {os.path.normcase(os.path.normpath(path)), os.path.normcase(os.path.realpath(path))}:
            if spelled.startswith(folder):
                name = spelled[len(folder):].split(os.sep, 1)[0]
                if install_layout.is_valid_version_name(name) and re.match(r"\d+\.", name):
                    return name
    return ""


def find(pid: int, layout: InstallLayout) -> OlderRunning | None:
    """The earlier Row-Bot of this install that process *pid* (the running launcher) is, or None."""
    if not layout.self_updating or layout.version is None or layout.versions_dir is None:
        return None
    command = _command_line(pid)
    if not command:
        return None
    program = _program_file(pid)
    version = _version_in([program, *command], layout.versions_dir)
    if version:
        older = install_layout.compare_versions(version, layout.version) < 0
        return OlderRunning(version) if older else None
    if layout.seed and layout.version_root is not None:
        # The Mac app itself: its path is the same for every version, so its file tells.
        contents = os.path.realpath(layout.version_root.parent) + os.sep
        started_as = os.path.realpath(command[0]) if os.path.isabs(command[0]) else ""
        if started_as.startswith(contents) and not _same_file(program, started_as):
            return OlderRunning()
    return None


def _same_file(program: str, path: str) -> bool:
    try:
        return os.path.samefile(program, path)
    except OSError:
        return False


def question(older: OlderRunning, version: str) -> str:
    return (f"{older.name} is still open. Restart to use {version}?\n\n"
            "Restarting stops a reply, workflow or other work it is doing now. Your chats, memories and settings stay.")


def _windows_box(text: str, flags: int) -> int:
    import ctypes

    foreground_and_on_top = 0x10000 | 0x40000
    return int(ctypes.windll.user32.MessageBoxW(None, text, APP_DISPLAY_NAME, flags | foreground_and_on_top))


def _mac_dialog(text: str, buttons: list[str]) -> str | None:
    """The button pressed (the last one is the default), "" when nobody answered, None when it couldn't be shown."""
    script = ("on run argv\n"
              "set shown to display dialog (item 1 of argv) with title (item 2 of argv) "
              "buttons (items 3 thru -1 of argv) default button (count of argv) - 2 "
              f"with icon note giving up after {_ASK_SECONDS}\n"
              "return button returned of shown\n"
              "end run")
    result = subprocess.run(["/usr/bin/osascript", "-e", script, text, APP_DISPLAY_NAME, *buttons],
                            capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def _linux_dialog(text: str, yes: str = "", no: str = "") -> bool | None:
    """A question with *yes* and *no*, or a message without them; None when no dialog program can show it."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    if program := shutil.which("zenity"):
        kind = ["--question", f"--ok-label={yes}", f"--cancel-label={no}"] if yes else ["--info"]
        command = [program, *kind, "--no-markup", f"--title={APP_DISPLAY_NAME}", f"--text={text}"]
    elif program := shutil.which("kdialog"):
        kind = ["--yes-label", yes, "--no-label", no, "--yesno"] if yes else ["--msgbox"]
        command = [program, "--title", APP_DISPLAY_NAME, *kind, text]
    else:
        return None
    code = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode
    return code == 0 if code in {0, 1} else None


def ask(older: OlderRunning, version: str) -> bool | None:
    """Whether to restart into *version*; None when this computer can't show the question."""
    text = question(older, version)
    try:
        if sys.platform == "win32":
            yes_no_question, yes = 0x4 | 0x20, 6
            return _windows_box(text, yes_no_question) == yes
        if sys.platform == "darwin":
            pressed = _mac_dialog(text, ["Not Now", "Restart"])
            return None if pressed is None else pressed == "Restart"
        return _linux_dialog(text, "Restart", "Not now")
    except Exception:
        logger.debug("Could not ask whether to restart", exc_info=True)
        return None


def tell(text: str) -> None:
    """Say *text* in a window where there is one; it is always in the log too."""
    logger.warning("%s", text)
    try:
        if sys.platform == "win32":
            _windows_box(text, 0x40)
        elif sys.platform == "darwin":
            _mac_dialog(text, ["OK"])
        else:
            _linux_dialog(text)
    except Exception:
        logger.debug("Could not show a message", exc_info=True)
