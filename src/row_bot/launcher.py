"""Row-Bot launcher: system-tray process that manages the Row-Bot server.

Responsibilities:
    • Splash screen while the server starts (tkinter — no extra deps)
    • Branded system-tray icon with running/stopped state feedback
    • Launch  ``python app.py``  as a headless server subprocess
    • Open a pywebview native window pointing at the server
    • Closing the window keeps the server (and tasks/channels) alive
    • Detect an already-running instance and just open a window
    • Graceful shutdown on Quit
"""

from __future__ import annotations

import atexit
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import io
import json
import logging
import os
import secrets
import signal
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from pathlib import Path
from urllib.parse import quote
from typing import TYPE_CHECKING, Callable

from row_bot.app_port import (
    DEFAULT_APP_PORT,
    ROW_BOT_HOST_ENV,
    ROW_BOT_PORT_ENV,
    parse_app_port,
)
from row_bot.access.launcher_control import (
    LAUNCH_SECRET_ENV,
    LauncherControlServer,
    LauncherControlStatus,
    request_open_link,
    request_open_window,
    request_quit,
)
from row_bot.integrations.install_link import (
    REFUSED_PAGE,
    InstallLinkRefused,
    parse_install_link,
)
from row_bot.access.access_routes import (
    AccessRouteConfigStore,
    resolve_listen_host,
)
from row_bot.brand import (
    APP_AUTO_START_OLLAMA_ENV,
    APP_BRAND_ACCENT,
    APP_DISPLAY_NAME,
    APP_NATIVE_ENV,
    APP_PING_ID,
    APP_STARTUP_TIMEOUT_ENV,
    DEFAULT_DATA_DIR_NAME,
    LAUNCHER_APP_LOG_FILENAME,
    default_data_dir,
)
from row_bot.data_folder_lock import IN_USE_MESSAGE, RESET_IN_USE_MESSAGE, FolderInUse, alone
from row_bot.data_paths import (
    describe_data_paths,
    get_access_db_path,
    get_memory_db_path,
    get_tasks_db_path,
    get_threads_db_path,
    get_row_bot_data_dir,
    use_real_data_folder,
)
from row_bot import install_layout, start_folder
from row_bot.console_logging import route_console_by_level
from row_bot.runtime_paths import app_icon_path, app_root, static_dir
from row_bot.window_foreground import TOKEN_HEADER as _WINDOW_TOKEN_HEADER

if TYPE_CHECKING:
    from PIL import Image as _PILImage

# ── Setup logging ────────────────────────────────────────────────────────────
# On stderr, so a command's own output (``row-bot access doctor --json``) has stdout to itself. Only
# ``row-bot serve`` in Row-Bot's image splits it by level (F2, ``route_console_by_level``).
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)
_LAUNCH_STARTED = time.perf_counter()
_LAUNCH_FILE_LOGGING = False
_LAUNCH_SESSION_ID = os.environ.get("ROW_BOT_LAUNCH_SESSION_ID") or uuid.uuid4().hex
_EARLY_SPLASH_PROC: subprocess.Popen | None = None

# ── Constants ────────────────────────────────────────────────────────────────
_PORT = DEFAULT_APP_PORT
_OLLAMA_PORT = 11434  # Ollama default API port
_STARTUP_GRACE = 15  # seconds to wait for the server before opening browser
_STARTUP_TIMEOUT_ENV = APP_STARTUP_TIMEOUT_ENV
_ICON_SIZE = 64  # px for generated tray icons
_APP_ICON_PATH = app_icon_path()
_APP_GLYPH_PATH = static_dir() / "row_bot_glyph_256.png"
_APP_FAVICON_PATH = static_dir() / "favicon.ico"
_ACTIVE_TRAY: "RowBotTray | None" = None
_OLLAMA_AUTOSTART_ENV = APP_AUTO_START_OLLAMA_ENV
_GRACEFUL_SHUTDOWN_REQUEST_TIMEOUT = 3.0
_GRACEFUL_SHUTDOWN_EXIT_TIMEOUT = 30.0
_QUIT_WATCHDOG_TIMEOUT = 75.0
_LAUNCHER_STATE_FILENAME = "launcher_state.json"
_INSTANCE_LOCK_FILENAME = "launcher.lock"
# Held while a start asks whether to replace an earlier Row-Bot that is still open: one question at a time.
_RESTART_QUESTION_LOCK_FILENAME = "restart_question.lock"
# How long a second start waits for the running launcher to answer or to finish
# quitting (an update relaunch starts the new launcher before the old one exits).
_INSTANCE_WAIT_SECONDS = 30.0
# How long a window that an older Row-Bot just opened gets to come up, and then to load the page that hears what it
# is asked, before it can say that an install link was refused.
_NEW_WINDOW_SECONDS = 20.0
_NEW_WINDOW_PAGE_SECONDS = 5.0
_held_instance_locks: dict[Path, "_InstanceLock"] = {}
# Set by quit_for_relaunch() in direct mode; main() exits with this code.
_EXIT_REQUESTED = threading.Event()
_requested_exit_code = 0
# Set by the macOS host (installer/macos/RowBotTrayHost.m) for the launcher it starts.
_NATIVE_HOST_ENV = "ROW_BOT_NATIVE_TRAY_HOST"
# A macOS host from 5.6 names a claim file here when it asks its launcher to draw the menu-bar item (S13). Whoever
# creates the file first, this launcher or the host, draws the item; the other never does.
_HOST_MENU_CLAIM_ENV = "ROW_BOT_HOST_MENU_CLAIM"
# The macOS window exits with this when Row-Bot is quit from it (its app menu, the
# Dock, System Settings' "Quit & Reopen"): all of Row-Bot quits, not just the window.
_WINDOW_QUIT_EXIT_CODE = 77
_APP_QUIT_REQUESTED = threading.Event()
# The app window says it has loaded its page within this long, or the browser opens instead: a window
# that dies or hangs while starting never leaves Row-Bot running with nothing on screen.
_WINDOW_READY_TIMEOUT = 20.0
_WINDOW_READY_ENV = "ROW_BOT_WINDOW_READY_FILE"
# Processes this launcher ended itself: a window among them didn't fail.
_ENDED_HERE: set[int] = set()
# A window that fails after it opened opens the browser once, not again and again.
_BROWSER_AFTER_WINDOW_FAILED = threading.Event()
_LEGACY_RUNTIME_ENV_VARS = frozenset(
    {
        "THOTH_AUTO_START_OLLAMA",
        "THOTH_DATA_DIR",
        "THOTH_HOST",
        "THOTH_NATIVE",
        "THOTH_PORT",
        "THOTH_STARTUP_TIMEOUT",
        "THOTH_WEBVIEW_STORAGE_PATH",
    }
)


# ── Ollama auto-start ────────────────────────────────────────────────────────


def _is_ollama_running() -> bool:
    """Return True if Ollama's API is reachable on its default port."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", _OLLAMA_PORT)) == 0


def _row_bot_data_dir() -> Path:
    return get_row_bot_data_dir()


def _tray_title(state: str) -> str:
    """The tray icon's tooltip: "Row-Bot — running", naming the profile (its data folder) when it isn't the
    default one, so several Row-Bots side by side can be told apart."""
    data = get_row_bot_data_dir(create=False)
    try:
        default = data.resolve() == default_data_dir().resolve()
    except OSError:
        default = False
    name = APP_DISPLAY_NAME if default or not data.name else f"{APP_DISPLAY_NAME} ({data.name})"
    return f"{name} — {state}"


# S4: launcher.log starts afresh once it passes this size, the last copies kept as launcher.log.1 (newest) on.
LAUNCHER_LOG_BYTES = 5 * 1024 * 1024
LAUNCHER_LOG_COPIES = 3


def _rotate_launcher_log(path: Path) -> None:
    """Turned over before this launch opens it, so no rename races a writer; one still held open (another launch
    writing) stays as it is until a later launch."""
    try:
        if path.stat().st_size < LAUNCHER_LOG_BYTES:
            return
        for number in range(LAUNCHER_LOG_COPIES - 1, 0, -1):
            older = path.with_name(f"{path.name}.{number}")
            if older.exists():
                os.replace(older, path.with_name(f"{path.name}.{number + 1}"))
        os.replace(path, path.with_name(f"{path.name}.1"))
    except OSError:
        return


def _ensure_launcher_file_logging() -> None:
    global _LAUNCH_FILE_LOGGING
    if _LAUNCH_FILE_LOGGING:
        return
    try:
        log_dir = _row_bot_data_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        _rotate_launcher_log(log_dir / "launcher.log")
        handler = logging.FileHandler(log_dir / "launcher.log", encoding="utf-8")
        from row_bot.log_redaction import protect

        protect(handler)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        _LAUNCH_FILE_LOGGING = True
    except Exception:
        logger.debug("Could not enable launcher file logging", exc_info=True)


def _launch_event(event: str, **fields) -> None:
    _ensure_launcher_file_logging()
    elapsed_ms = (time.perf_counter() - _LAUNCH_STARTED) * 1000.0
    trace = os.environ.get("ROW_BOT_LAUNCH_TRACE") == "1"
    compact = {
        key: value
        for key, value in fields.items()
        if trace
        or key
        in {
            "port",
            "host",
            "pid",
            "mode",
            "duration_ms",
            "exit_code",
            "status",
            "session",
            "log",
            "backend",
            "requested",
            "selected",
            "visible",
            "reason",
            "control_port",
            "window_pid",
            "bytes_before",
            "bytes_after",
            "removed",
        }
    }
    compact.setdefault("session", _LAUNCH_SESSION_ID)
    suffix = " ".join(f"{key}={value}" for key, value in compact.items())
    logger.info(
        "launcher.%s elapsed_ms=%.1f%s%s",
        event,
        elapsed_ms,
        " " if suffix else "",
        suffix,
    )


def _read_json_file(path: Path) -> dict:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        logger.debug("Could not read launcher settings from %s", path, exc_info=True)
    return {}


def _launcher_state_path() -> Path:
    return _row_bot_data_dir() / _LAUNCHER_STATE_FILENAME


class _InstanceLock:
    """One launcher per data folder: an OS file lock the system drops when the process ends."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.handle = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        try:
            handle.seek(0)
            if handle.read(1) == b"":
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self.handle = handle
        return True

    def release(self) -> None:
        handle, self.handle = self.handle, None
        if handle is None:
            return
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()


def _claim_instance() -> bool:
    """Hold this data folder's launcher lock; True when this process holds it."""
    path = _row_bot_data_dir() / _INSTANCE_LOCK_FILENAME
    if path in _held_instance_locks:
        return True
    lock = _InstanceLock(path)
    if not lock.acquire():
        return False
    _held_instance_locks[path] = lock
    return True


def _hand_off_to_running_instance(args: argparse.Namespace) -> int | None:
    """Another launcher holds this data folder: show it, or wait for it to quit.

    Returns the exit code for this start, or None once the other launcher has
    quit and this one holds the lock. Never starts a second server.
    """
    wants_server = bool(args.server or args.no_open)
    # An install link (EC-M1) waits for a launcher that is still starting, so the link isn't lost.
    link = getattr(args, "open_link", None) if not wants_server else None
    link_page = _install_link_page(link)
    if link_page == REFUSED_PAGE:
        link = ""  # The running launcher says it was refused; the link itself, maybe with a key in it, goes no further.
    if getattr(args, "compact_chats", False):
        print(IN_USE_MESSAGE)
        return 1
    if args.reset_tasks_db or args.reset_db or args.restore_data is not None:
        print(RESET_IN_USE_MESSAGE)
        return 1
    _launch_event("instance_already_running", mode="server" if wants_server else "desktop")
    asked = wants_server
    deadline = time.monotonic() + _INSTANCE_WAIT_SECONDS
    while True:
        state = _read_json_file(_launcher_state_path()) or {}
        try:
            alive = int(state.get("pid") or 0) > 0 and _pid_alive(int(state["pid"]))
        except (TypeError, ValueError):
            alive = False
        phase = str(state.get("phase") or "")
        if alive and wants_server and phase in {"starting", "running"}:
            break
        if alive and not wants_server and phase == "starting" and link is None:
            logger.info("%s is starting; its window opens when it is ready.", APP_DISPLAY_NAME)
            return 0
        if alive and not asked and phase == "running":
            asked = True
            replaced = _replace_older_instance(int(state["pid"]))
            if replaced is not None:
                # Nothing failed: the native launcher must not count this as a failed start and try again.
                return None if replaced else 0
        if alive and not wants_server and phase == "running":
            try:
                control_port, open_token = int(state["control_port"]), str(state["open_token"])
                answer = (request_open_window(control_port, open_token) if link is None
                          else request_open_link(control_port, open_token, link))
                port = int(state.get("port") or _PORT)
            except (KeyError, TypeError, ValueError):
                answer, port = LauncherControlStatus.ERROR, _PORT
            if answer is LauncherControlStatus.ACCEPTED:
                logger.info("%s is already running; showing it.", APP_DISPLAY_NAME)
                return 0
            if answer is LauncherControlStatus.UNAVAILABLE:
                _open_in_browser(port, link_page)
                return 0
            if answer is LauncherControlStatus.LINK_REFUSED:
                # A Row-Bot from before U150, or one that doesn't know this link: it shows nothing itself.
                _say_link_refused(port, control_port, open_token)
                return 0
        if _claim_instance():
            return None
        if time.monotonic() >= deadline:
            break
        time.sleep(0.25)
    if wants_server:
        logger.error("%s is already running on this data folder; quit it before starting a server.",
                     APP_DISPLAY_NAME)
    else:
        logger.error("%s is already running on this data folder but did not answer; quit it and try again.",
                     APP_DISPLAY_NAME)
    return 1


def _say_link_refused(port: int, control_port: int, open_token: str) -> None:
    """Have a running Row-Bot whose launcher only refuses an install link say so (U150): its window, opened first
    when there is none, or else the browser."""
    logger.info("%s is already running and refused the install link; showing that.", APP_DISPLAY_NAME)

    def shown() -> bool:
        state = _read_json_file(_launcher_state_path()) or {}
        try:
            window = int(state.get("window_control_port") or 0)
        except (TypeError, ValueError):
            return False
        return _ask_window(window, "/main/add-app?page=" + quote(REFUSED_PAGE))

    if shown():
        return
    if request_open_window(control_port, open_token) is LauncherControlStatus.ACCEPTED:
        deadline, answered = time.monotonic() + _NEW_WINDOW_SECONDS, False
        while time.monotonic() < deadline:
            time.sleep(0.5)
            if shown() and not answered:
                # It answers before its page listens: asked a few times more, which changes nothing once it has.
                answered, deadline = True, time.monotonic() + _NEW_WINDOW_PAGE_SECONDS
        if answered:
            return
    _open_in_browser(port, REFUSED_PAGE)


def _replace_older_instance(pid: int) -> bool | None:
    """The launcher that runs may be an earlier version of this install, left open by an install (U39).

    True once the person chose to restart and it has quit: this start goes on. False when it wouldn't quit, or
    another start is asking already. None when there is nothing to replace, or the person keeps it: it is shown, as
    any running Row-Bot is.
    """
    from row_bot import older_running

    layout = install_layout.detect()
    older = older_running.find(pid, layout)
    if older is None or layout.version is None:
        return None
    _launch_event("older_version_running", pid=pid, status=older.version or "files_replaced")
    question = _InstanceLock(_row_bot_data_dir() / _RESTART_QUESTION_LOCK_FILENAME)
    if not question.acquire():
        logger.info("Another start is asking whether to restart %s.", APP_DISPLAY_NAME)
        return False
    try:
        wanted = older_running.ask(older, layout.version)
    finally:
        question.release()
    if not wanted:
        logger.warning("%s is still open. Quit it, then open %s again to use %s.", older.name, APP_DISPLAY_NAME,
                       layout.version)
        return None
    if _quit_running_instance() == 0:
        return True
    older_running.tell(f"{older.name} is still open. Quit it from its own icon, then open {APP_DISPLAY_NAME} again "
                       f"to use {layout.version}.")
    return False


def _quit_from_control() -> None:
    """Quit as the tray's Quit does: `row-bot --quit`, or Windows closing Row-Bot.exe (VF8). It quits the
    whole app, so the macOS menu-bar host goes too, as after the window's Quit (R20)."""
    _APP_QUIT_REQUESTED.set()
    _EXIT_REQUESTED.set()
    tray = _ACTIVE_TRAY
    if tray is not None:
        tray._on_quit()


def _quit_running_instance() -> int:
    """`--quit`: ask the launcher holding this data folder to quit, and wait until it has."""
    if _claim_instance():
        logger.info("%s isn't running on this data folder.", APP_DISPLAY_NAME)
        return 0
    state = _read_json_file(_launcher_state_path()) or {}
    try:
        answer = request_quit(int(state["control_port"]), str(state["quit_token"]))
    except (KeyError, TypeError, ValueError):
        answer = LauncherControlStatus.ERROR
    if answer is not LauncherControlStatus.ACCEPTED:
        logger.error("%s is running but didn't answer; quit it from the tray.", APP_DISPLAY_NAME)
        return 1
    # The tray's Quit is forced after its watchdog; wait a little past that.
    deadline = time.monotonic() + _QUIT_WATCHDOG_TIMEOUT + 5.0
    while time.monotonic() < deadline:
        if _claim_instance():
            logger.info("%s has quit.", APP_DISPLAY_NAME)
            return 0
        time.sleep(0.25)
    logger.error("%s is still quitting.", APP_DISPLAY_NAME)
    return 1


def _pid_alive(pid: int) -> bool:
    try:
        import psutil

        return psutil.pid_exists(pid)
    except Exception:
        return True


# struct proc_bsdinfo (sys/proc_info.h): it ends with the start's seconds and microseconds.
_PROC_PIDTBSDINFO = 3
_PROC_BSDINFO_SIZE = 136


def _start_macos_keeps(pid: int) -> str | None:
    """When process *pid* started, as macOS keeps it; None off the Mac or when it is gone.

    The Mac app compares it word for word before it signals a process launcher_state.json names (RowBotStartOf in
    RowBotTrayHost.m). psutil's ``create_time`` won't do: it moves with the clock on a Mac."""
    if sys.platform != "darwin":
        return None
    import ctypes
    import struct

    try:
        info = ctypes.create_string_buffer(_PROC_BSDINFO_SIZE)
        read = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo(
            ctypes.c_int(pid), _PROC_PIDTBSDINFO, ctypes.c_uint64(0), info, _PROC_BSDINFO_SIZE)
        if read != _PROC_BSDINFO_SIZE:
            return None
        seconds, microseconds = struct.unpack_from("=QQ", info, _PROC_BSDINFO_SIZE - 16)
        return f"{seconds}.{microseconds:06d}"
    except (OSError, AttributeError):
        logger.debug("Could not read when process %s started", pid, exc_info=True)
        return None


def _write_launcher_state(
    *,
    port: int,
    mode: str,
    owns_server: bool,
    window_control_port: int | None = None,
    window_pid: int | None = None,
    requested_mode: str | None = None,
    selected_mode: str | None = None,
    opened_mode: str | None = None,
    window_authorized: bool | None = None,
    fallback_reason: str | None = None,
    phase: str = "running",
    launcher_control: LauncherControlServer | None = None,
) -> None:
    path = _launcher_state_path()
    payload = {
        "app": APP_PING_ID,
        "pid": os.getpid(),
        "port": int(port),
        "mode": mode,
        "phase": phase,
        "owns_server": bool(owns_server),
        "session": _LAUNCH_SESSION_ID,
        "updated_at": time.time(),
        "requested_mode": requested_mode or mode,
        "selected_mode": selected_mode or mode,
        "opened_mode": opened_mode or mode,
        "window_authorized": bool(window_authorized),
        "fallback_reason": fallback_reason,
    }
    if window_control_port:
        payload["window_control_port"] = int(window_control_port)
    if window_pid:
        payload["window_pid"] = int(window_pid)
    for name in ("pid", "window_pid"):
        if name in payload and (start := _start_macos_keeps(payload[name])):
            payload[f"{name}_start"] = start
    if launcher_control is not None and launcher_control.port:
        # How a second start of Row-Bot asks this launcher to show itself.
        payload["control_port"] = int(launcher_control.port)
        payload["open_token"] = launcher_control.open_token
        # How `row-bot --quit` (or Windows closing Row-Bot.exe) asks it to quit (VF8).
        payload["quit_token"] = launcher_control.quit_token

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp")
        # It holds the open and quit tokens: readable by this account only.
        handle = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, sort_keys=True))
        os.chmod(tmp, 0o600)
        tmp.replace(path)
        _launch_event(
            "launcher_state_written",
            port=port,
            mode=mode,
            control_port=int(window_control_port or 0),
            window_pid=int(window_pid or 0),
        )
    except Exception:
        logger.debug("Could not write launcher state to %s", path, exc_info=True)


def _clear_launcher_state() -> None:
    path = _launcher_state_path()
    state = _read_json_file(path)
    if state and state.get("session") not in {None, _LAUNCH_SESSION_ID}:
        return
    try:
        path.unlink(missing_ok=True)
        _launch_event("launcher_state_cleared")
    except Exception:
        logger.debug("Could not clear launcher state at %s", path, exc_info=True)


def _model_ref_requires_ollama(model_name: str | None) -> bool:
    """Return True when a saved model selection needs the Ollama daemon.

    This is intentionally lightweight and import-free: the launcher must not
    construct provider/model runtime state just to decide whether to start.
    """
    value = str(model_name or "").strip()
    if not value:
        return False

    if value.startswith("model:"):
        parts = value.split(":", 2)
        if len(parts) >= 3:
            provider_id = parts[1].strip().lower()
            return provider_id in {"ollama", "local"}
        return False

    lowered = value.lower()
    if lowered.startswith("gpt-oss"):
        return True

    cloud_prefixes = (
        "gpt-",
        "o1",
        "o3",
        "o4",
        "chatgpt-",
        "claude",
        "gemini",
        "grok",
        "minimax",
    )
    if lowered.startswith(cloud_prefixes):
        return False

    cloud_provider_slugs = (
        "openai/",
        "anthropic/",
        "google/",
        "google-ai/",
        "xai/",
        "x-ai/",
        "minimax/",
        "openrouter/",
        "codex/",
        "chatgpt/",
    )
    if lowered.startswith(cloud_provider_slugs):
        return False

    # Bare legacy selections are local Ollama model names.
    return True


def _should_auto_start_ollama() -> bool:
    """Return True when persisted settings indicate an Ollama runtime is active."""
    override = os.environ.get(_OLLAMA_AUTOSTART_ENV)
    if override is not None:
        return override.strip().lower() in {"1", "true", "yes", "on"}

    data_dir = _row_bot_data_dir()
    model_settings = _read_json_file(data_dir / "model_settings.json")
    if _model_ref_requires_ollama(model_settings.get("model")):
        return True

    vision_settings_path = data_dir / "vision_settings.json"
    if vision_settings_path.exists():
        vision_settings = _read_json_file(vision_settings_path)
        if _model_ref_requires_ollama(vision_settings.get("model")):
            return True

    return False


def _maybe_start_ollama(*, no_ollama: bool = False) -> None:
    """Best-effort Ollama startup, only when a saved local runtime needs it."""
    if no_ollama:
        logger.info("Skipping Ollama auto-start (--no-ollama)")
        return
    if not _should_auto_start_ollama():
        logger.info(
            "Skipping Ollama auto-start; no saved local Ollama runtime selected"
        )
        return
    _start_ollama()


def _start_ollama() -> None:
    """Auto-start Ollama if it is installed but not already running."""
    if _is_ollama_running():
        logger.info("Ollama already running on port %s", _OLLAMA_PORT)
        return

    # --- Windows: prefer the GUI app (tray icon) for better UX ---
    if sys.platform == "win32":
        app_exe = (
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Programs"
            / "Ollama"
            / "ollama app.exe"
        )
        if app_exe.exists():
            logger.info("Starting Ollama (Windows app)...")
            subprocess.Popen(
                [str(app_exe)],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            _wait_for_ollama()
            return

    # --- macOS / Linux (and Windows fallback): use `ollama serve` ---
    ollama_bin = shutil.which("ollama")
    if ollama_bin is None:
        # macOS: Homebrew may not be on PATH in a GUI launch context
        for candidate in ("/usr/local/bin/ollama", "/opt/homebrew/bin/ollama"):
            if os.path.isfile(candidate):
                ollama_bin = candidate
                break

    if ollama_bin is None:
        logger.warning(
            "Ollama not found — install it from https://ollama.com/download  "
            "Ollama is only needed when using local Ollama models."
        )
        return

    logger.info("Starting Ollama (%s)...", ollama_bin)
    subprocess.Popen(
        [ollama_bin, "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,  # detach from launcher's process group
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    _wait_for_ollama()


def _wait_for_ollama(timeout: float = 15.0) -> None:
    """Block until Ollama's API port is reachable, or until *timeout*."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _is_ollama_running():
            logger.info("Ollama is ready")
            return
        time.sleep(0.5)
    logger.warning("Ollama did not become reachable within %.0fs", timeout)


# ── Tray icon generation (branded Pillow image for pystray) ──────────────────


def _make_status_dot_icon(colour: str) -> _PILImage.Image:
    """Create a solid circle icon with the given colour on a transparent bg."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (_ICON_SIZE, _ICON_SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    margin = 4
    draw.ellipse(
        [margin, margin, _ICON_SIZE - margin, _ICON_SIZE - margin],
        fill=colour,
    )
    return img


def _tray_icon_candidate_paths() -> tuple[Path, ...]:
    return (_APP_GLYPH_PATH, _APP_ICON_PATH, _APP_FAVICON_PATH)


def _normalize_tray_icon(image: _PILImage.Image) -> _PILImage.Image:
    from PIL import Image

    resampling = getattr(Image, "Resampling", Image).LANCZOS
    icon = image.convert("RGBA")
    alpha_bbox = icon.getchannel("A").getbbox()
    if alpha_bbox:
        icon = icon.crop(alpha_bbox)
    icon.thumbnail((_ICON_SIZE, _ICON_SIZE), resampling)
    canvas = Image.new("RGBA", (_ICON_SIZE, _ICON_SIZE), (0, 0, 0, 0))
    left = (_ICON_SIZE - icon.width) // 2
    top = (_ICON_SIZE - icon.height) // 2
    canvas.alpha_composite(icon, (left, top))
    return canvas


_tray_base_icon_loaded = False
_tray_base_icon: _PILImage.Image | None = None
_icons: dict[str, _PILImage.Image] = {}


def _load_tray_base_icon() -> _PILImage.Image | None:
    """Load the branded tray base icon, falling back gracefully on failures."""
    global _tray_base_icon_loaded, _tray_base_icon
    if _tray_base_icon_loaded:
        return _tray_base_icon

    from PIL import Image

    _tray_base_icon_loaded = True
    for path in _tray_icon_candidate_paths():
        try:
            if not path or not Path(path).exists():
                continue
            with Image.open(path) as image:
                _tray_base_icon = _normalize_tray_icon(image)
                return _tray_base_icon
        except Exception:
            logger.debug("Could not load tray icon asset %s", path, exc_info=True)
    _tray_base_icon = None
    return None


def _draw_status_badge(image: _PILImage.Image, state: str) -> None:
    from PIL import ImageDraw

    colour = "#22c55e" if state == "running" else "#6b7280"
    draw = ImageDraw.Draw(image)
    badge_size = max(14, _ICON_SIZE // 4)
    margin = max(3, _ICON_SIZE // 16)
    left = _ICON_SIZE - badge_size - margin
    top = _ICON_SIZE - badge_size - margin
    bbox = [left, top, left + badge_size, top + badge_size]
    outline_width = max(2, _ICON_SIZE // 32)
    draw.ellipse(bbox, fill=colour, outline=(15, 23, 42, 230), width=outline_width)


def _use_branded_tray_icon() -> bool:
    if sys.platform == "darwin":
        return os.environ.get("ROW_BOT_BRANDED_TRAY_ICON", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    return True


def _get_icon(state: str) -> _PILImage.Image:
    """Return the icon for a launcher state string."""
    cache_key = "running" if state == "running" else "stopped"
    if cache_key not in _icons:
        base_icon = _load_tray_base_icon() if _use_branded_tray_icon() else None
        if base_icon is not None:
            icon = base_icon.copy()
            _draw_status_badge(icon, cache_key)
        else:
            icon = _make_status_dot_icon(
                "#22c55e" if cache_key == "running" else "#6b7280"
            )
        _icons[cache_key] = icon
    return _icons[cache_key]


@dataclass(frozen=True)
class _TrayMenuEntry:
    label: str = ""
    callback: Callable[..., None] | None = None
    default: bool = False
    separator: bool = False
    # Shown only while this returns True (pystray re-reads it on update_menu()).
    visible: Callable[[], bool] | None = None


def _tray_separator() -> _TrayMenuEntry:
    return _TrayMenuEntry(separator=True)


def _build_tray_menu_entries(tray: "RowBotTray") -> tuple[_TrayMenuEntry, ...]:
    return (
        _TrayMenuEntry(f"Open {APP_DISPLAY_NAME}", tray._on_open, default=True),
        _TrayMenuEntry("Open in Browser", tray._on_open_browser),
        _TrayMenuEntry(
            "Restart to Update",
            tray._on_restart_to_update,
            visible=tray._update_ready_visible,
        ),
        _tray_separator(),
        _TrayMenuEntry("Show Buddy", tray._on_show_buddy),
        _TrayMenuEntry("Hide Buddy", tray._on_hide_buddy),
        _tray_separator(),
        _TrayMenuEntry("Quit", tray._on_quit),
    )


class _PystrayTrayBackend:
    """Thin wrapper around pystray so platform-specific backends share an API."""

    def __init__(self, menu_entries: tuple[_TrayMenuEntry, ...]) -> None:
        import pystray

        self.backend_name = "pystray"
        self._pystray = pystray
        self._icon = pystray.Icon(
            name=APP_DISPLAY_NAME,
            icon=_get_icon("stopped"),
            title=_tray_title("stopped"),
            menu=self._build_menu(menu_entries),
        )
        _launch_event("tray_backend_ready", backend=self.backend_name)

    def _build_menu(self, menu_entries: tuple[_TrayMenuEntry, ...]):
        items = []
        for entry in menu_entries:
            if entry.separator:
                items.append(self._pystray.Menu.SEPARATOR)
            elif entry.callback is not None:
                shown = entry.visible
                items.append(
                    self._pystray.MenuItem(
                        entry.label,
                        entry.callback,
                        default=entry.default,
                        visible=(lambda _item, shown=shown: shown()) if shown else True,
                    )
                )
        return self._pystray.Menu(*items)

    def update_menu(self) -> None:
        self._icon.update_menu()

    def notify(self, message: str) -> None:
        try:
            self._icon.notify(message, APP_DISPLAY_NAME)
        except Exception:
            logger.debug("Tray notification unavailable", exc_info=True)

    @property
    def icon(self):
        return self._icon.icon

    @icon.setter
    def icon(self, value) -> None:
        self._icon.icon = value

    @property
    def title(self) -> str:
        return self._icon.title

    @title.setter
    def title(self, value: str) -> None:
        self._icon.title = value

    @property
    def visible(self) -> bool:
        return self._icon.visible

    @visible.setter
    def visible(self, value: bool) -> None:
        self._icon.visible = value

    def run(self, setup: Callable[[object], None] | None = None) -> None:
        if sys.platform == "darwin" and setup is not None:

            def _setup(_icon) -> None:
                self.visible = True
                _launch_event(
                    "pystray_visible_set", backend=self.backend_name, visible=True
                )
                setup(self)

            self._icon.run(setup=_setup)
            return
        self._icon.run(setup=setup)

    def stop(self) -> None:
        self._icon.stop()


_MAC_MENU_ITEM_SELECTOR = b"activateMenuItem:"
_MAC_STATUS_ITEM_DELEGATE_CLASS = None
_MAC_STATUS_ITEM_FALLBACK_TITLE = "RB"
_MAC_STATUS_ITEM_MIN_LENGTH = 44.0


def _mac_status_item_delegate_class(Foundation, objc):
    global _MAC_STATUS_ITEM_DELEGATE_CLASS
    if _MAC_STATUS_ITEM_DELEGATE_CLASS is not None:
        return _MAC_STATUS_ITEM_DELEGATE_CLASS

    class _MacStatusItemDelegate(Foundation.NSObject):
        @objc.namedSelector(_MAC_MENU_ITEM_SELECTOR)
        def activate_menu_item(self, sender):
            self.backend._activate_menu_item(sender)

    _MAC_STATUS_ITEM_DELEGATE_CLASS = _MacStatusItemDelegate
    return _MAC_STATUS_ITEM_DELEGATE_CLASS


class _MacStatusItemBackend:
    """Native macOS menu-bar backend using AppKit NSStatusItem."""

    def __init__(self, menu_entries: tuple[_TrayMenuEntry, ...]) -> None:
        try:
            import AppKit
            import Foundation
            import objc
            from PyObjCTools import AppHelper
        except ImportError:
            raise
        except Exception as exc:
            raise ImportError(
                f"could not import macOS AppKit tray dependencies: {exc}"
            ) from exc

        self.backend_name = "appkit"
        self._AppKit = AppKit
        self._Foundation = Foundation
        self._AppHelper = AppHelper
        self._app = AppKit.NSApplication.sharedApplication()
        self._status_bar = AppKit.NSStatusBar.systemStatusBar()
        self._status_item = self._status_bar.statusItemWithLength_(
            _MAC_STATUS_ITEM_MIN_LENGTH
        )
        if self._status_item is None:
            raise RuntimeError("AppKit did not return an NSStatusItem")
        self._button = self._status_item.button()
        if self._button is None:
            raise RuntimeError("AppKit status item has no button")

        delegate_class = _mac_status_item_delegate_class(Foundation, objc)
        self._delegate = delegate_class.alloc().init()
        self._delegate.backend = self
        self._callbacks: list[Callable[..., None]] = []
        self._menu = self._create_menu(menu_entries)
        self._nsimage = None
        self._icon = _get_icon("stopped")
        self._title = _tray_title("stopped")

        try:
            activation_policy = getattr(
                AppKit, "NSApplicationActivationPolicyAccessory", 1
            )
            self._app.setActivationPolicy_(activation_policy)
        except Exception:
            logger.debug("Could not set macOS tray activation policy", exc_info=True)

        self._status_item.setMenu_(self._menu)
        self._set_status_item_length_on_main()
        self._set_button_fallback_title_on_main()
        self._set_icon_on_main(self._icon)
        self._set_title_on_main(self._title)
        self._set_visible_on_main(False)
        _launch_event(
            "tray_status_item_created",
            backend=self.backend_name,
            visible=False,
            status="text_fallback",
        )
        _launch_event("tray_backend_ready", backend=self.backend_name)

    def _create_menu(self, menu_entries: tuple[_TrayMenuEntry, ...]):
        menu = self._AppKit.NSMenu.alloc().initWithTitle_(APP_DISPLAY_NAME)
        if hasattr(menu, "setAutoenablesItems_"):
            menu.setAutoenablesItems_(False)
        for entry in menu_entries:
            if entry.visible is not None:
                # Installed macOS apps use the native tray host's menu instead.
                continue
            if entry.separator:
                item = self._AppKit.NSMenuItem.separatorItem()
            else:
                item = (
                    self._AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                        entry.label,
                        _MAC_MENU_ITEM_SELECTOR,
                        "",
                    )
                )
                item.setTarget_(self._delegate)
                item.setTag_(len(self._callbacks))
                item.setEnabled_(entry.callback is not None)
                if entry.callback is not None:
                    self._callbacks.append(entry.callback)
            menu.addItem_(item)
        return menu

    def _activate_menu_item(self, sender) -> None:
        tag = int(sender.tag())
        callback = self._callbacks[tag]
        callback(self, sender)

    def _schedule_on_main(self, func: Callable[..., None], *args) -> None:
        if threading.current_thread() is threading.main_thread():
            func(*args)
            return
        self._AppHelper.callAfter(func, *args)

    def _status_icon_size(self) -> tuple[int, int]:
        try:
            thickness = int(round(float(self._status_bar.thickness())))
        except Exception:
            thickness = 22
        thickness = max(18, min(32, thickness))
        return (thickness, thickness)

    def _status_item_length(self) -> float:
        width, _height = self._status_icon_size()
        return max(_MAC_STATUS_ITEM_MIN_LENGTH, float(width + 22))

    def _to_nsimage(self, image):
        from PIL import Image as PILImage

        size = self._status_icon_size()
        source = image.convert("RGBA")
        if source.size != size:
            source = source.resize(size, PILImage.LANCZOS)
        buffer = io.BytesIO()
        source.save(buffer, "png")
        data = self._Foundation.NSData(buffer.getvalue())
        return self._AppKit.NSImage.alloc().initWithData_(data)

    def _set_icon_on_main(self, image) -> None:
        self._nsimage = self._to_nsimage(image)
        self._button.setImage_(self._nsimage)
        if hasattr(self._button, "setImagePosition_"):
            image_left = getattr(self._AppKit, "NSImageLeft", 2)
            self._button.setImagePosition_(image_left)

    def _set_button_fallback_title_on_main(self) -> None:
        if hasattr(self._button, "setTitle_"):
            self._button.setTitle_(_MAC_STATUS_ITEM_FALLBACK_TITLE)

    def _set_status_item_length_on_main(self) -> None:
        if hasattr(self._status_item, "setLength_"):
            self._status_item.setLength_(self._status_item_length())

    def _set_title_on_main(self, value: str) -> None:
        if hasattr(self._button, "setToolTip_"):
            self._button.setToolTip_(value)
        elif hasattr(self._status_item, "setToolTip_"):
            self._status_item.setToolTip_(value)

    def _set_visible_on_main(self, visible: bool) -> None:
        if hasattr(self._status_item, "setVisible_"):
            self._status_item.setVisible_(visible)
        elif hasattr(self._button, "setHidden_"):
            self._button.setHidden_(not visible)

    @property
    def icon(self):
        return self._icon

    @icon.setter
    def icon(self, value) -> None:
        self._icon = value
        self._schedule_on_main(self._set_icon_on_main, value)

    @property
    def title(self) -> str:
        return self._title

    @title.setter
    def title(self, value: str) -> None:
        self._title = value
        self._schedule_on_main(self._set_title_on_main, value)

    def run(self, setup: Callable[[object], None] | None = None) -> None:
        self._set_status_item_length_on_main()
        self._set_button_fallback_title_on_main()
        self._set_visible_on_main(True)
        _launch_event(
            "tray_status_item_visible", backend=self.backend_name, visible=True
        )
        if setup is not None:
            threading.Thread(
                target=lambda: setup(self), daemon=True, name="mac-tray-setup"
            ).start()
        self._app.run()

    def stop(self) -> None:
        self._schedule_on_main(self._stop_on_main)

    def _stop_on_main(self) -> None:
        if self._status_item is not None:
            try:
                self._status_bar.removeStatusItem_(self._status_item)
            except Exception:
                logger.debug("Could not remove macOS status item", exc_info=True)
            self._status_item = None
        try:
            self._app.stop_(self._app)
        except Exception:
            logger.debug("Could not stop macOS AppKit loop", exc_info=True)
        self._post_stop_event()

    def _post_stop_event(self) -> None:
        try:
            event_factory = getattr(
                self._AppKit.NSEvent,
                "otherEventWithType_"
                "location_"
                "modifierFlags_"
                "timestamp_"
                "windowNumber_"
                "context_"
                "subtype_"
                "data1_"
                "data2_",
            )
            event = event_factory(
                self._AppKit.NSApplicationDefined,
                self._AppKit.NSPoint(0, 0),
                0,
                0.0,
                0,
                None,
                0,
                0,
                0,
            )
            self._app.postEvent_atStart_(event, False)
        except Exception:
            logger.debug("Could not post macOS AppKit stop event", exc_info=True)


def _mac_tray_backend_request() -> str:
    requested = os.environ.get("ROW_BOT_MAC_TRAY_BACKEND", "auto").strip().lower()
    if requested in {"", "auto"}:
        return "auto"
    if requested in {"native", "appkit", "nsstatusitem"}:
        return "appkit"
    if requested == "pystray":
        return "pystray"
    logger.warning("Unknown ROW_BOT_MAC_TRAY_BACKEND=%r; using auto", requested)
    return "auto"


def _create_tray_backend(menu_entries: tuple[_TrayMenuEntry, ...]):
    if sys.platform == "darwin":
        requested = _mac_tray_backend_request()
        selected = "pystray" if requested == "pystray" else "appkit"
        _launch_event("tray_backend_select", requested=requested, selected=selected)
        if requested != "pystray":
            try:
                return _MacStatusItemBackend(menu_entries)
            except Exception as exc:
                logger.warning(
                    "Native macOS tray backend unavailable; falling back to pystray: %s",
                    exc,
                )
                if isinstance(exc, ImportError):
                    _launch_event(
                        "tray_backend_import_failed",
                        backend="appkit",
                        requested=requested,
                        reason=type(exc).__name__,
                    )
                _launch_event(
                    "tray_backend_fallback",
                    backend="pystray",
                    requested=requested,
                    reason=type(exc).__name__,
                )
        return _PystrayTrayBackend(menu_entries)

    _launch_event("tray_backend_select", requested="pystray", selected="pystray")
    return _PystrayTrayBackend(menu_entries)


# ── Port check ───────────────────────────────────────────────────────────────


def _is_port_in_use(port: int = _PORT) -> bool:
    """Return True if something is already listening on *port*."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _url_for_port(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def _client_url_for_port(port: int) -> str:
    return _url_for_port(port) + "/app-v2/"


# The launch secret of each server this launcher started, by port. Only these servers
# give the launcher a sign-in for the windows and browsers it opens.
_LAUNCH_SECRETS: dict[int, str] = {}


def _signed_in_client_url(port: int, page: str = "") -> str:
    """The client's address (on *page*) with a one-time sign-in, for a window or browser the launcher opens.

    On this computer only a signed-in window or browser may change anything, so a program
    Row-Bot starts can't act as the person. Without a sign-in (another launcher's server,
    or the server not answering) the page opens view-only and says how to sign in.
    """
    token = _window_sign_in(port)
    address = _client_url_for_port(port) + page
    return address + "#sign-in=" + token if token else address


def _install_link_page(link: str | None) -> str:
    """The page an install link (EC-M1) opens: Add from link or file with its address filled in, or empty and
    saying so for a link Row-Bot doesn't open. "" without a link. The link itself is never logged."""
    if link is None:
        return ""
    try:
        return parse_install_link(link).page()
    except InstallLinkRefused as refused:
        logger.warning("Row-Bot didn't open an install link (%s).", refused.code)
        return REFUSED_PAGE


def _window_sign_in(port: int) -> str:
    """A one-time sign-in from this launcher's server, quoted for an address; "" without one."""
    secret = _LAUNCH_SECRETS.get(int(port), "")
    if not secret:
        return ""
    request = urllib.request.Request(
        f"{_url_for_port(port)}/api/launcher/sign-in",
        data=b"",
        method="POST",
        headers={"Authorization": f"Bearer {secret}"},
    )
    # Loopback with the launch secret: never through a configured proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=5) as response:
            answer = json.loads(response.read(4096).decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        logger.warning("Could not get a sign-in for the window; it opens view-only")
        return ""
    token = str(answer.get("invitation") or "") if isinstance(answer, dict) else ""
    return quote(token, safe="") if token else ""


def _warn_deprecated_client_flags(args: object) -> None:
    """``--legacy-ui`` and ``--client-v2`` only keep old scripts working."""
    for flag, name in (("--legacy-ui", "legacy_ui"), ("--client-v2", "client_v2")):
        if getattr(args, name, False):
            logger.warning(
                "%s is deprecated and does nothing: %s opens its React app.",
                flag,
                APP_DISPLAY_NAME,
            )


def _resolve_launch_host(cli_host: object) -> str:
    """Resolve CLI > environment > durable Remote Access > safe default."""
    explicit = str(cli_host).strip() if cli_host is not None else ""
    return resolve_listen_host(
        explicit_host=explicit or None,
        environ=os.environ,
        config=AccessRouteConfigStore().load_or_default(),
    ).host


def _has_display_server() -> bool:
    """Return True when a Linux/Unix GUI display appears available."""
    if sys.platform in ("win32", "darwin"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _is_row_bot_server(
    port: int,
    timeout: float = 0.25,
    *,
    launch_secret: str | None = None,
) -> bool:
    """Return True if *port* is serving this app."""
    url = f"http://127.0.0.1:{port}/api/launcher-ping"
    headers = {"Authorization": f"Bearer {launch_secret}"} if launch_secret else {}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if getattr(response, "status", 200) != 200:
                return False
            data = response.read(512).decode("utf-8", errors="replace")
    except (OSError, urllib.error.URLError, TimeoutError):
        return False
    return f'"app":"{APP_PING_ID}"' in data.replace(" ", "").lower()


def _find_free_port(start: int = _PORT, max_tries: int = 50) -> int:
    """Return the first free localhost port at or above *start*."""
    for port in range(start, start + max_tries):
        if not _is_port_in_use(port):
            return port
    raise RuntimeError(
        f"No free {APP_DISPLAY_NAME} app port found in {start}-{start + max_tries - 1}"
    )


def _startup_failure_hints(
    log_text: str, python_executable: str | None = None
) -> list[str]:
    """Return user-actionable recovery hints for known startup crashes."""
    text = (log_text or "").lower()
    python = python_executable or sys.executable
    hints: list[str] = []
    if "torchcodec" in text and (
        "libtorchcodec" in text
        or "could not load this library" in text
        or "could not find module" in text
    ):
        site_packages = Path(python).resolve().parent / "Lib" / "site-packages"
        hints.extend(
            [
                f"Detected a broken optional TorchCodec install in {APP_DISPLAY_NAME}'s embedded Python.",
                f"{APP_DISPLAY_NAME} does not require TorchCodec for built-in TTS.",
                f'Recovery: close {APP_DISPLAY_NAME} and run "{python}" -m pip uninstall -y torchcodec',
                f"If pip cannot remove it, delete torchcodec and torchcodec-*.dist-info from {site_packages}.",
            ]
        )
    if (
        "cv2" in text
        or "opencv" in text
        or "libgl.so" in text
        or "libglib" in text
        or "libgthread" in text
        or "xcb" in text
    ):
        hints.extend(
            [
                "Detected a likely OpenCV/Linux native dependency failure during startup.",
                f"Camera and screenshot capture are optional; {APP_DISPLAY_NAME} should still start without them after the Linux startup hardening fix.",
                "Recovery on Debian/Ubuntu: sudo apt-get install -y libgl1 libegl1 libglib2.0-0 libxcb-cursor0",
                f"Then restart {APP_DISPLAY_NAME} and check ~/{DEFAULT_DATA_DIR_NAME}/"
                f"{LAUNCHER_APP_LOG_FILENAME} if startup still fails.",
            ]
        )
    if (
        "numpy.dtype size changed" in text
        or "numpy.core.multiarray failed to import" in text
        or "numpy was built with baseline optimizations" in text
        or "x86_v2" in text
    ):
        hints.extend(
            [
                "Detected a NumPy/native wheel startup failure.",
                "On older x86_64 CPUs this can happen if the packaged NumPy wheel requires x86-64-v2 instructions.",
                f"Recovery: install a {APP_DISPLAY_NAME} Linux build that pins NumPy below the x86-64-v2 wheel line, or rebuild the Linux tarball from this checkout.",
            ]
        )
    return hints


def _startup_timeout(default: float = 120.0) -> float:
    raw = os.environ.get(_STARTUP_TIMEOUT_ENV, "")
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value >= 5 else default


def _read_log_tail(log_path: Path | None, max_lines: int = 80) -> str:
    if not log_path or not log_path.exists():
        return ""
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return ""
    return "\n".join(lines[-max(1, max_lines) :])


def _log_app_log_tail(log_path: Path | None, *, max_lines: int = 80) -> None:
    tail = _read_log_tail(log_path, max_lines=max_lines)
    if not tail:
        logger.error("No app startup log tail available at %s", log_path)
        return
    logger.error("--- last %d line(s) of %s ---", max_lines, log_path)
    for line in tail.splitlines():
        logger.error("  %s", line)
    logger.error("--- end app startup log tail ---")


def _log_startup_failure_context(
    server: "_RowBotProcess", port: int, reason: str
) -> None:
    exit_code = server.returncode
    logger.error(
        "%s server failed to become ready on port %s: %s",
        APP_DISPLAY_NAME,
        port,
        reason,
    )
    if exit_code is not None:
        logger.error("%s app process exited with code %s", APP_DISPLAY_NAME, exit_code)
    logger.error("Python executable: %s", sys.executable)
    logger.error("App log: %s", server._log_file)
    _log_app_log_tail(server._log_file)
    tail = _read_log_tail(server._log_file, max_lines=200)
    if tail:
        _log_startup_failure_hints(server._log_file, python_executable=sys.executable)


def _refusal(server: "_RowBotProcess | None") -> str:
    """What the server said as it ended without starting ("Row-Bot didn't start: …"), or "": starting it again
    at once would only end the same way."""
    if server is None or server.is_alive:
        return ""
    for line in reversed(_read_log_tail(getattr(server, "_log_file", None), max_lines=20).splitlines()):
        if line.startswith(f"{APP_DISPLAY_NAME} didn't start: "):
            return line.strip()
    return ""


def _log_startup_failure_hints(
    log_path: Path | None, python_executable: str | None = None
) -> None:
    if not log_path or not log_path.exists():
        return
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return
    hints = _startup_failure_hints(text, python_executable=python_executable)
    if not hints:
        return
    logger.error("--- startup recovery hints ---")
    for hint in hints:
        logger.error("  %s", hint)
    logger.error("--- end recovery hints ---")


def _select_app_port(preferred: int = _PORT, max_tries: int = 50) -> int:
    """The app's port: the first free one at or above *preferred*. A port in use is never taken over: its
    server answers only the launcher that started it (#300) and may be another profile's, and a second start
    on this data folder is handed to its running launcher before this (``_hand_off_to_running_instance``)."""
    return _find_free_port(preferred, max_tries)


# ── Server subprocess management ───────────────────────────────────────────


def _keep_link_handler(layout: install_layout.InstallLayout) -> None:
    """Windows: row-bot:// install links reach this install, after background updates too (F14).

    Setup registers them; an install updated in the background since before install links never ran Setup again.
    ``link_handler`` writes Setup's own command for this install's Row-Bot.exe, and only when no handler works.
    """
    if layout.kind is not install_layout.InstallKind.WINDOWS or layout.root is None:
        return
    try:
        from row_bot import link_handler

        link_handler.keep(layout.root / "Row-Bot.exe")
    except Exception:
        logger.debug("Could not register row-bot:// install links", exc_info=True)


def _verify_install(layout: install_layout.InstallLayout, port: int, alive: Callable[[], bool]) -> None:
    """Verify this version once it is ready; then Windows' Apps list names it, after a background update too."""
    install_layout.verify_when_ready(layout, port, alive=alive)
    if layout.kind is not install_layout.InstallKind.WINDOWS or layout.root is None or layout.version is None:
        return
    state = install_layout.read_state(layout.root)
    if state is not None and state.active == layout.version and not state.pending_verification:
        from row_bot.updates import apps_entry

        apps_entry.keep(layout.root, layout.version)


def _verify_install_when_ready(port: int, server: object) -> threading.Thread | None:
    """Clear the install's ``pending_verification`` once this server answers ``/readyz``.

    The native launcher counts unverified launches after a switch and goes back
    to the previous version after two; a version that becomes ready is kept,
    however long its start takes. The watch ends when the server stops.
    """
    try:
        layout = install_layout.detect()
    except Exception:
        logger.debug("Could not read the install layout", exc_info=True)
        return None
    if not layout.self_updating:
        return None
    _keep_link_handler(layout)
    thread = threading.Thread(
        target=_verify_install,
        args=(layout, port, lambda: bool(getattr(server, "is_alive", False))),
        daemon=True,
        name="row-bot-install-verify",
    )
    thread.start()
    return thread


def _process_tree(pid: int) -> set[int]:
    """A process and its descendants, as far as they can be read."""
    try:
        import psutil

        root = psutil.Process(pid)
        return {pid, *(child.pid for child in root.children(recursive=True))}
    except Exception:
        return {pid}


_SERVER_JOB: int | None = None  # Windows: the job that ends this launcher's servers and window with it


def _end_with_this_launcher(proc: subprocess.Popen) -> bool:
    """On Windows, end *proc* when this launcher ends, however it ends.

    A launcher that is killed, crashes or is ended by its quit watchdog never runs
    ``_RowBotProcess.stop()``, and Windows doesn't end a child with its parent: the
    server ran on with no launcher, and the next start adopted it, so quitting that
    one left it running. The job ends its processes when its last handle closes,
    which this process holds until it exits. What the server itself starts breaks
    away silently, so those programs keep the server's own stop and clean-up."""
    global _SERVER_JOB
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class _Basic(ctypes.Structure):
            _fields_ = [("user_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
                        ("flags", wintypes.DWORD), ("minimum", ctypes.c_size_t), ("maximum", ctypes.c_size_t),
                        ("active_limit", wintypes.DWORD), ("affinity", ctypes.c_size_t),
                        ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]

        class _Extended(ctypes.Structure):
            _fields_ = [("basic", _Basic), ("io", ctypes.c_ulonglong * 6),
                        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                        ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t)]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel.SetInformationJobObject.restype = wintypes.BOOL
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        if _SERVER_JOB is None:
            job = kernel.CreateJobObjectW(None, None)  # not inheritable: only this process holds it
            if not job:
                return False
            limits = _Extended()
            limits.basic.flags = 0x2000 | 0x1000  # KILL_ON_JOB_CLOSE | SILENT_BREAKAWAY_OK
            if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                kernel.CloseHandle(job)
                return False
            _SERVER_JOB = job
        return bool(kernel.AssignProcessToJobObject(_SERVER_JOB, int(proc._handle)))  # type: ignore[attr-defined]
    except Exception:
        logger.debug("Could not tie the server to this launcher", exc_info=True)
        return False


def _set_process_launch_environment(
    process: object,
    values: dict[str, str],
) -> None:
    setter = getattr(process, "set_launch_environment", None)
    if callable(setter):
        setter(values)


class _RowBotProcess:
    """Wraps the Row-Bot server subprocess."""

    def __init__(self, port: int = _PORT, host: str | None = None) -> None:
        self._proc: subprocess.Popen | None = None
        self._log_file: Path | None = None
        self._log_handle = None
        self._launch_environment: dict[str, str] = {}
        self.port = port
        self.host = _resolve_launch_host(host)

    def set_launch_environment(self, values: dict[str, str]) -> None:
        """Set ephemeral launcher-to-child values that are never persisted."""
        self._launch_environment.update(
            {
                str(key): str(value)
                for key, value in values.items()
                if str(key) and str(value)
            }
        )
        secret = self._launch_environment.get(LAUNCH_SECRET_ENV, "")
        if secret:
            _LAUNCH_SECRETS[int(self.port)] = secret

    def start(self, port: int | None = None, host: str | None = None) -> None:
        """Launch ``python app.py`` as a headless server.

        The server runs without ``--native`` so it stays alive
        independently of any UI window.  The launcher opens a
        separate pywebview window to display the UI.
        """
        app_dir = app_root()
        app_py = app_dir / "app.py"
        if port is not None:
            self.port = port
        if host is not None:
            self.host = _resolve_launch_host(host)
        secret = self._launch_environment.get(LAUNCH_SECRET_ENV, "")
        if secret:
            _LAUNCH_SECRETS[int(self.port)] = secret

        # The same Python that's running this launcher, as Row-Bot Server.exe where an install has it (B355).
        from row_bot.runtime_paths import server_python

        cmd = [server_python(), str(app_py)]

        # Log file for diagnosing startup crashes.
        log_dir = _row_bot_data_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        self._log_file = log_dir / LAUNCHER_APP_LOG_FILENAME

        # Rotate previous log so crash evidence survives a restart
        if self._log_file.exists():
            prev = self._log_file.with_suffix(".log.prev")
            try:
                self._log_file.replace(prev)
                logger.info("Previous log rotated to %s", prev)
            except OSError as exc:
                logger.warning("Could not rotate log: %s", exc)

        self._close_log_handle()
        self._log_handle = open(self._log_file, "w", encoding="utf-8", buffering=1)  # noqa: SIM115

        # Isolate from any system-wide Python site-packages
        # Force UTF-8 I/O so emoji in print() never crash on cp1252 consoles
        # ROW_BOT_NATIVE=1 tells the app it's behind a pywebview window.
        # (used by _save_export to write to ~/Downloads on macOS WebKit)
        env = {
            key: value
            for key, value in os.environ.items()
            if key not in _LEGACY_RUNTIME_ENV_VARS
        }
        env.update(
            {
                "PYTHONNOUSERSITE": "1",
                "PYTHONIOENCODING": "utf-8",
                "ROW_BOT_LAUNCH_SESSION_ID": _LAUNCH_SESSION_ID,
                APP_NATIVE_ENV: "1",
                ROW_BOT_PORT_ENV: str(self.port),
            }
        )
        env[ROW_BOT_HOST_ENV] = self.host
        env.update(self._launch_environment)
        # The secret-store key `row-bot serve` took out of its own environment: for its server
        # alone, which takes it out of its environment at start (H2).
        from row_bot.secret_store import server_child_environment

        env.update(server_child_environment())

        try:
            self._proc = subprocess.Popen(
                cmd,
                cwd=str(app_dir),
                env=env,
                stdout=self._log_handle,
                stderr=self._log_handle,
                # On Windows, CREATE_NO_WINDOW prevents a visible console
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            self._close_log_handle()
            raise
        if not _end_with_this_launcher(self._proc) and sys.platform == "win32":
            logger.warning("%s server isn't tied to this launcher; it may outlive it", APP_DISPLAY_NAME)
        logger.info(
            "%s server started on %s:%s (PID %s, log=%s)",
            APP_DISPLAY_NAME,
            self.host,
            self.port,
            self._proc.pid,
            self._log_file,
        )

    def _close_log_handle(self) -> None:
        if self._log_handle is None:
            return
        try:
            self._log_handle.close()
        except Exception:
            logger.debug(
                "Could not close %s app log handle", APP_DISPLAY_NAME, exc_info=True
            )
        finally:
            self._log_handle = None

    def _request_graceful_shutdown(
        self, timeout: float = _GRACEFUL_SHUTDOWN_REQUEST_TIMEOUT
    ) -> bool:
        """Ask the app to run cleanup before the launcher falls back to killing it."""
        if self._proc is None or self._proc.poll() is not None:
            return True
        url = f"http://127.0.0.1:{self.port}/api/launcher-shutdown"
        secret = self._launch_environment.get(LAUNCH_SECRET_ENV, "")
        req = urllib.request.Request(
            url,
            data=b"",
            method="POST",
            headers={"Authorization": f"Bearer {secret}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                status = getattr(response, "status", 200)
                return 200 <= status < 300
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            # Only the kind of failure and its status, never the request or its secret.
            logger.info("%s shutdown request failed: %s %s", APP_DISPLAY_NAME, type(exc).__name__,
                        getattr(exc, "code", "") or "")
            return False

    @staticmethod
    def _terminate_process(
        proc: subprocess.Popen | None,
        *,
        label: str,
        timeout: float = 5.0,
        kill_tree: bool = False,
    ) -> None:
        if proc is None or proc.poll() is not None:
            return
        _ENDED_HERE.add(proc.pid)
        try:
            proc.terminate()
            proc.wait(timeout=timeout)
            return
        except subprocess.TimeoutExpired:
            logger.warning("%s did not exit after terminate; killing", label)
        except Exception:
            logger.debug("%s terminate failed; killing", label, exc_info=True)

        if kill_tree and sys.platform == "win32":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True,
                    timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                logger.debug("%s taskkill fallback failed", label, exc_info=True)
        try:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)
        except Exception:
            logger.debug("%s kill fallback failed", label, exc_info=True)

    def stop(self) -> None:
        """Terminate the server process."""
        if self._proc is None:
            self._close_log_handle()
            return
        proc = self._proc
        # The server and its children (a venv python.exe runs the real
        # interpreter as a child), named before anything is stopped.
        server_tree = _process_tree(proc.pid)
        stopped_gracefully = False
        shutdown_started = time.monotonic()
        # Outside Windows terminate() is SIGTERM, the server's own graceful stop: it first waits up to 5 s for
        # open browser connections (uvicorn's timeout_graceful_shutdown), then cleans up. Killing it at 5 s cut
        # that clean-up off whenever a browser tab was connected (RM6).
        terminate_wait = 5.0
        try:
            if proc.poll() is None:
                graceful = self._request_graceful_shutdown()
                if not graceful and sys.platform != "win32":
                    terminate_wait = _GRACEFUL_SHUTDOWN_EXIT_TIMEOUT
                if graceful:
                    try:
                        proc.wait(timeout=_GRACEFUL_SHUTDOWN_EXIT_TIMEOUT)
                        stopped_gracefully = True
                    except subprocess.TimeoutExpired:
                        logger.warning(
                            "%s graceful shutdown exceeded %.0fs; forcing stop",
                            APP_DISPLAY_NAME,
                            _GRACEFUL_SHUTDOWN_EXIT_TIMEOUT,
                        )
                    else:
                        logger.info(
                            "%s graceful shutdown completed in %.1fs",
                            APP_DISPLAY_NAME,
                            time.monotonic() - shutdown_started,
                        )
                else:
                    logger.warning(
                        "%s graceful shutdown request failed; forcing stop",
                        APP_DISPLAY_NAME,
                    )
                self._terminate_process(
                    proc,
                    label=f"{APP_DISPLAY_NAME} server",
                    timeout=terminate_wait,
                    kill_tree=True,
                )
        finally:
            self._close_log_handle()
            if not stopped_gracefully:
                # A forced stop skips the server's own cleanup: stop the
                # ngrok agent it recorded, and only that one (B104).
                try:
                    from row_bot.tunnel import cleanup_owned_agents

                    cleanup_owned_agents(dead_owner=server_tree)
                except Exception:
                    logger.debug("Owned tunnel cleanup after a forced stop failed", exc_info=True)
                # Its sandboxes too: each is a second Row-Bot it started, recorded with its process.
                try:
                    from row_bot import sandboxes

                    sandboxes.end_left_overs()
                except Exception:
                    logger.debug("Sandbox cleanup after a forced stop failed", exc_info=True)
        logger.info(
            "%s stopped%s",
            APP_DISPLAY_NAME,
            " gracefully" if stopped_gracefully else "",
        )
        self._proc = None

    @property
    def is_alive(self) -> bool:
        if self._proc is None:
            return False
        return self._proc.poll() is None

    @property
    def returncode(self) -> int | None:
        if self._proc is None:
            return None
        return self._proc.poll()


def _helper_artifact_path(name: str, suffix: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)
    return _row_bot_data_dir() / f"launcher-{_LAUNCH_SESSION_ID}-{safe}.{suffix}"


def _delete_if_exists(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except Exception:
        logger.debug(
            "Could not remove stale launcher helper artifact %s", path, exc_info=True
        )


def _launcher_helper_tail(log_path: Path, max_lines: int = 20) -> str:
    return _read_log_tail(log_path, max_lines=max_lines).replace("\n", " | ")[:1000]


#: Set by the macOS host to its own program, which runs Python as Row-Bot (``--run-python``).
_HOST_EXECUTABLE_ENV = "ROW_BOT_HOST_EXECUTABLE"


def _gui_python() -> list[str]:
    """The command that runs Python for a process that opens windows (the app window, the splash).

    Under the macOS host it is the host itself, so the Dock, Cmd-Tab and Force Quit show Row-Bot
    with its icon, not the bundled Python (B385); anywhere else, and under a host older than 5.3,
    this Python."""
    if sys.platform == "darwin":
        host = os.environ.get(_HOST_EXECUTABLE_ENV, "")
        if host and os.path.isfile(host) and os.access(host, os.X_OK):
            return [host, "--run-python", sys.base_prefix]
    return [sys.executable]


def _start_launcher_helper(
    *,
    name: str,
    source: str,
    args: list[str],
    ready_marker: Path,
    log_path: Path,
    ready_timeout: float,
    env: dict[str, str] | None = None,
) -> subprocess.Popen | None:
    """Start a launcher UI helper and require an explicit ready marker."""
    _delete_if_exists(ready_marker)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    command = [*_gui_python(), "-c", source, *args, str(ready_marker)]
    _launch_event(
        "helper_spawn",
        status=name,
        log=str(log_path),
        command=f"{Path(sys.executable).name} -c <{name}>",
    )
    try:
        with open(log_path, "w", encoding="utf-8") as log_fh:  # noqa: SIM115
            proc = subprocess.Popen(
                command,
                env=env,
                stdout=log_fh,
                stderr=log_fh,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except Exception as exc:
        logger.warning("Could not start %s helper: %s (log=%s)", name, exc, log_path)
        _launch_event("helper_spawn_failed", status=name, log=str(log_path))
        return None

    _launch_event("helper_started", status=name, pid=proc.pid, log=str(log_path))
    deadline = time.monotonic() + ready_timeout
    while time.monotonic() < deadline:
        if ready_marker.exists():
            _launch_event("helper_ready", status=name, pid=proc.pid)
            return proc
        exit_code = proc.poll()
        if exit_code is not None:
            tail = _launcher_helper_tail(log_path)
            logger.warning(
                "%s helper exited before ready (code %s, log=%s): %s",
                name,
                exit_code,
                log_path,
                tail,
            )
            _launch_event(
                "helper_exited_before_ready",
                status=name,
                exit_code=exit_code,
                log=str(log_path),
            )
            return None
        time.sleep(0.05)

    logger.warning(
        "%s helper did not report ready within %.1fs; terminating (log=%s)",
        name,
        ready_timeout,
        log_path,
    )
    _launch_event(
        "helper_ready_timeout",
        status=name,
        pid=proc.pid,
        duration_ms=round(ready_timeout * 1000.0, 1),
        log=str(log_path),
    )
    _RowBotProcess._terminate_process(
        proc, label=f"{name} helper", timeout=1.0, kill_tree=True
    )
    return None


def _stop_launcher_helper(proc: subprocess.Popen | None, *, name: str) -> None:
    if proc is None or proc.poll() is not None:
        return
    _RowBotProcess._terminate_process(
        proc, label=f"{name} helper", timeout=1.0, kill_tree=True
    )


def _claim_early_splash() -> subprocess.Popen | None:
    global _EARLY_SPLASH_PROC
    proc = _EARLY_SPLASH_PROC
    _EARLY_SPLASH_PROC = None
    return proc


# ── Splash screen (subprocess to avoid Tcl/pystray conflicts) ────────────────

# Tkinter GUI splash — tried first.
_SPLASH_TK = r"""
import os, sys, socket, time

py_dir = os.path.dirname(sys.executable)
os.environ['PATH'] = py_dir + os.pathsep + os.environ.get('PATH', '')
if os.name == 'nt':
    if hasattr(os, 'add_dll_directory'):
        os.add_dll_directory(py_dir)
    for d in ('tcl/tcl8.6', 'tcl/tk8.6'):
        p = os.path.join(py_dir, d)
        if os.path.isdir(p):
            os.environ['TCL_LIBRARY' if 'tcl8' in d else 'TK_LIBRARY'] = p
    import ctypes
    for dll in ('tcl86t.dll', 'tk86t.dll'):
        p = os.path.join(py_dir, dll)
        if os.path.exists(p):
            try: ctypes.CDLL(p, winmode=0)
            except OSError: pass
import tkinter as tk

PORT, TIMEOUT = int(sys.argv[1]), float(sys.argv[2])
GLYPH_PATH = sys.argv[3] if len(sys.argv) > 3 else ""
ICON_PATH = sys.argv[4] if len(sys.argv) > 4 else ""
BRAND_BLUE = sys.argv[5] if len(sys.argv) > 5 else "#4F78A4"
READY_MARKER = sys.argv[6] if len(sys.argv) > 6 else ""
def port_ready():
    try:
        s = socket.socket(); s.settimeout(0.3)
        s.connect(("127.0.0.1", PORT)); s.close(); return True
    except OSError: return False

BG = "#1e1e1e"
root = tk.Tk(); root.overrideredirect(True); root.attributes("-topmost", True)
root.configure(bg=BG)
try:
    if ICON_PATH and os.path.isfile(ICON_PATH):
        root.iconbitmap(ICON_PATH)
except Exception:
    pass
sx, sy = root.winfo_screenwidth(), root.winfo_screenheight()
root.geometry(f"500x300+{(sx-500)//2}+{(sy-300)//2}")
try:
    logo = tk.PhotoImage(file=GLYPH_PATH)
    max_side = max(int(logo.width()), int(logo.height()), 1)
    factor = max(1, round(max_side / 128))
    if factor > 1:
        logo = logo.subsample(factor, factor)
    root._row_bot_logo = logo
    tk.Label(root, image=logo, bg=BG).pack(pady=(34,0))
except Exception:
    tk.Label(root, text="RB", font=("Segoe UI", 36, "bold"), fg=BRAND_BLUE, bg=BG).pack(pady=(52,0))
tk.Label(root, text="Row-Bot", font=("Segoe UI", 28, "bold"), fg=BRAND_BLUE, bg=BG).pack(pady=(0,10))
lbl = tk.Label(root, text="Loading.", font=("Segoe UI", 12), fg="#aaaaaa", bg=BG); lbl.pack()
try:
    root.update_idletasks()
    root.update()
    if READY_MARKER:
        with open(READY_MARKER, "w", encoding="utf-8") as fh:
            fh.write(f"ready pid={os.getpid()} time={time.time()}\n")
except Exception:
    pass
STATUS = READY_MARKER[:-len("ready")] + "status" if READY_MARKER.endswith(".ready") else ""
def _status():
    try:
        with open(STATUS, encoding="utf-8") as fh: return fh.read().strip()[:80]
    except OSError: return ""
_start, _d = [time.monotonic()], [0]
def _check():
    _d[0] = (_d[0] % 3) + 1
    note = _status() if STATUS else ""
    if note: _start[0] = time.monotonic()  # Work the launcher names (S9) keeps the window open.
    lbl.configure(text=note or "Loading" + "." * _d[0])
    if time.monotonic() - _start[0] > TIMEOUT or port_ready(): root.destroy(); return
    root.after(500, _check)
root.after(500, _check); root.mainloop()
"""

# Console fallback — used when tkinter is unavailable.
_SPLASH_CONSOLE = r"""
import sys, socket, time, os
PORT, TIMEOUT = int(sys.argv[1]), float(sys.argv[2])
if os.name == 'nt':
    os.system('title Row-Bot')
def port_ready():
    try:
        s = socket.socket(); s.settimeout(0.3)
        s.connect(("127.0.0.1", PORT)); s.close(); return True
    except OSError: return False
print("\n  Row-Bot — Starting...\n")
_start, _d = time.monotonic(), 0
while time.monotonic() - _start < TIMEOUT:
    if port_ready(): break
    _d = (_d % 3) + 1
    print(f"\r  Loading{'.' * _d}{'   '}", end="", flush=True)
    time.sleep(0.5)
print("\r  Ready!       ")
time.sleep(0.6)
"""


def _show_splash(port: int = _PORT, timeout: float = 60.0) -> subprocess.Popen | None:
    """Launch a splash screen subprocess.  Tries tkinter first; falls back
    to a simple console window if tkinter is unavailable."""
    _launch_event(
        "splash_start",
        port=port,
        tcl=os.environ.get("TCL_LIBRARY", ""),
        tk=os.environ.get("TK_LIBRARY", ""),
        python=sys.executable,
    )
    log_dir = _row_bot_data_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    splash_log = log_dir / "splash.log"
    ready_marker = _helper_artifact_path("splash", "ready")

    try:
        # --- Attempt 1: tkinter GUI splash ---
        proc = _start_launcher_helper(
            name="splash_tk",
            source=_SPLASH_TK,
            args=[
                str(port),
                str(timeout),
                str(_APP_GLYPH_PATH),
                str(_APP_ICON_PATH),
                APP_BRAND_ACCENT,
            ],
            ready_marker=ready_marker,
            log_path=splash_log,
            ready_timeout=3.0,
        )
        if proc is not None and proc.poll() is None:
            _launch_event("splash_tk_running", port=port, pid=proc.pid)
            return proc  # tkinter splash is running
        _launch_event(
            "splash_tk_exited", port=port, status=_launcher_helper_tail(splash_log)
        )
        if (
            sys.platform == "win32"
            and os.environ.get("ROW_BOT_SPLASH_CONSOLE_FALLBACK") != "1"
        ):
            logger.info("Tk splash exited; skipping Windows console splash fallback")
            return None
        # Tkinter often unavailable on macOS — silently fall back
        logger.debug("Tkinter splash exited, using console fallback")

        # --- Attempt 2: console fallback ---
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NEW_CONSOLE
        proc = subprocess.Popen(
            [sys.executable, "-c", _SPLASH_CONSOLE, str(port), str(timeout)],
            creationflags=flags,
        )
        return proc
    except Exception as exc:
        logger.warning("Could not show splash screen: %s", exc)
        return None


# ── Native window (pywebview subprocess) ─────────────────────────────────────

# The app window's own key for what only this launcher may ask of it (``/main/allow-foreground``); piped to the
# window with its script, never on a command line.
_WINDOW_TOKEN = secrets.token_urlsafe(32)

_WINDOW_SCRIPT = r'''
import sys
import time
import os
import json
import tempfile
import urllib.error
import urllib.request

# macOS: ensure the subprocess registers as a full GUI app so it can
# receive mouse/keyboard events.  Without this, a window re-opened from
# pystray renders but doesn't respond to input.
if sys.platform == "darwin":
    try:
        from AppKit import NSApplication, NSApp
        NSApplication.sharedApplication()
        NSApp.setActivationPolicy_(0)           # Regular (Dock) app
        NSApp.activateIgnoringOtherApps_(True)  # Bring to front
    except Exception:
        pass
    # Run by a macOS host older than 5.3 this is the bundled Python, not the Row-Bot
    # app, so at least the Dock shows Row-Bot's icon (B385).
    try:
        from AppKit import NSImage
        from Foundation import NSBundle

        if NSBundle.mainBundle().bundleIdentifier() is None and len(sys.argv) > 5 and os.path.isfile(sys.argv[5]):
            _ICON = NSImage.alloc().initWithContentsOfFile_(sys.argv[5])
            if _ICON is not None:
                NSApp.setApplicationIconImage_(_ICON)
    except Exception:
        pass
    # Quitting Row-Bot here (the app menu, the Dock, System Settings' "Quit & Reopen")
    # quits all of it: the launcher sees this exit code (B382). Closing the window
    # only ends pywebview's run loop, so it never posts this notification.
    try:
        from AppKit import NSApplicationWillTerminateNotification
        from Foundation import NSNotificationCenter, NSOperationQueue

        _QUIT_OBSERVER = NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
            NSApplicationWillTerminateNotification, None, NSOperationQueue.mainQueue(),
            lambda _notification: os._exit(77),
        )
    except Exception:
        pass

import webview
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from row_bot.webview_csp import install_csp_safe_bridge
# macOS's WebKit holds pywebview's bridge to the shell's policy (no eval).
install_csp_safe_bridge()
from urllib.parse import parse_qs, quote, urlparse
from row_bot.buddy.config import get_buddy_config, save_buddy_config
from row_bot.buddy.native_host import (
    OVERLAY_ROUTE,
    BuddyWindowHost,
    buddy_overlay_url,
    pet_callback,
    placement_callback,
)
from row_bot.buddy.pet_native import pet_native
from row_bot.buddy.stage_host import StageHost, stage_callback
from row_bot.window_foreground import TOKEN_HEADER as _WINDOW_TOKEN_HEADER, grant_foreground, own_token
from row_bot.computer_use.captures import OutOfCaptures
from row_bot.buddy.overlay import (
    apply_placement_state,
    enable_windows_per_monitor_dpi,
    placement_state_from_config,
    placement_state_for_app_startup,
    screen_areas_from_native,
)

_NAMED_WINDOWS = {}
# Operations the desktop Buddy's document may use: nothing else.
_BUDDY_CAPABILITIES = frozenset({"buddy_placement", "buddy_follow", "buddy_pet", "main_window"})
# Buddy's stage and pill pages: only their own show, move and close requests.
_STAGE_CAPABILITIES = frozenset({"buddy_pet"})

def _save_buddy_state(state, *, x=None, y=None):
    config = apply_placement_state(get_buddy_config(), state)
    overlay = dict(config.get("overlay") or {})
    if x is not None:
        overlay["x"] = int(x)
    if y is not None:
        overlay["y"] = int(y)
    config["overlay"] = overlay
    return save_buddy_config(config)

def _reset_buddy_placement_for_startup():
    config = get_buddy_config()
    current = placement_state_from_config(config)
    startup = placement_state_for_app_startup(config)
    if startup == current:
        return False
    _save_buddy_state(startup)
    _buddy_window_log("startup reset Buddy to the main dock")
    return True

def _screen_areas():
    try:
        return screen_areas_from_native(list(getattr(webview, "screens", []) or []))
    except Exception:
        return []

def _screen_scale():
    # The factor pywebview itself applies when it creates or moves a window.
    if sys.platform != "win32":
        return 1.0
    try:
        import ctypes
        return max(1.0, ctypes.windll.shcore.GetScaleFactorForDevice(0) / 100)
    except Exception:
        return 1.0

def _install_windows_app_icon():
    if sys.platform != "win32" or not (_ICON_PATH and os.path.isfile(_ICON_PATH)):
        return False
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ai.row-bot.desktop")
    except Exception:
        pass
    try:
        import webview.platforms.winforms as winforms
        from System.Drawing import Icon

        original_init = winforms.BrowserView.BrowserForm.__init__
        if getattr(original_init, "__row_bot_icon_patch__", False):
            return True

        def _row_bot_browser_form_init(self, window, cache_dir):
            original_init(self, window, cache_dir)
            try:
                self.Icon = Icon(_ICON_PATH)
            except Exception:
                pass

        _row_bot_browser_form_init.__row_bot_icon_patch__ = True
        winforms.BrowserView.BrowserForm.__init__ = _row_bot_browser_form_init
        return True
    except Exception as exc:
        try:
            print(f"Window icon patch failed: {exc}", file=sys.stderr, flush=True)
        except Exception:
            pass
        return False

def _port_from_url(url):
    try:
        parsed = urlparse(url)
        return int(parsed.port or (443 if parsed.scheme == "https" else 80))
    except Exception:
        return 8080

def _buddy_overlay_url(port):
    # The React overlay (its own small Vite entry).
    return buddy_overlay_url(port)

def _buddy_window_log(message):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [buddy.window] {message}"
    try:
        data_dir = os.environ.get("ROW_BOT_DATA_DIR") or os.path.join(os.path.expanduser("~"), ".row-bot")
        log_dir = os.path.join(data_dir, "logs")
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "row_bot_window.log"), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass
    try:
        print(f"Buddy overlay lifecycle: {message}", file=sys.stderr, flush=True)
    except Exception:
        pass

def _on_loaded(window):
    try:
        # run_js, not evaluate_js: macOS's WebKit refuses evaluate_js's eval()
        # under the shell's Content Security Policy.
        (getattr(window, "run_js", None) or window.evaluate_js)("""
            (function() {
                var retries = 0;
                function check() {
                    if (retries >= 20) return;
                    var body = document.body;
                    if (!body || body.innerHTML.trim() === "") {
                        retries++;
                        setTimeout(function() { location.reload(); }, 1500);
                    }
                }
                setTimeout(check, 2000);
            })();
        """)
    except Exception:
        pass

def _add_mac_edit_and_window_menus():
    # pywebview's menu bar has only the app and View menus. Its own key handling makes Cmd-C/V/X/A/Z
    # work, but a Mac person looks for them under Edit, and for Minimize under Window (U35). Added on the
    # main thread once pywebview has built its menu; each item goes to whatever has focus.
    from AppKit import NSApp, NSEventModifierFlagCommand, NSEventModifierFlagShift, NSMenu, NSMenuItem
    from PyObjCTools import AppHelper

    def menu(bar, title, entries, index):
        submenu = NSMenu.alloc().initWithTitle_(title)
        for entry in entries:
            if entry is None:
                submenu.addItem_(NSMenuItem.separatorItem())
                continue
            name, action, key, shifted = entry
            item = submenu.addItemWithTitle_action_keyEquivalent_(name, action, key)
            if shifted:
                item.setKeyEquivalentModifierMask_(NSEventModifierFlagCommand | NSEventModifierFlagShift)
        holder = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, None, "")
        holder.setSubmenu_(submenu)
        bar.insertItem_atIndex_(holder, min(index, bar.numberOfItems()))
        return submenu

    def build():
        bar = NSApp.mainMenu()
        if bar is None or bar.itemWithTitle_("Edit") is not None:
            return
        menu(bar, "Edit", [("Undo", "undo:", "z", False), ("Redo", "redo:", "z", True), None,
                           ("Cut", "cut:", "x", False), ("Copy", "copy:", "c", False),
                           ("Paste", "paste:", "v", False), ("Select All", "selectAll:", "a", False)], 1)
        NSApp.setWindowsMenu_(menu(bar, "Window", [("Minimize", "performMiniaturize:", "m", False),
                                                   ("Zoom", "performZoom:", "", False)], bar.numberOfItems()))

    AppHelper.callAfter(build)

def _on_main_window_closing():
    return _BUDDY.main_closing()

def _install_main_window_buddy_events(window):
    try:
        window.events.closing += _on_main_window_closing
        _buddy_window_log("main-window native event sync installed")
        return True
    except Exception as exc:
        _buddy_window_log(f"main-window native event sync failed: {exc}")
        return False

def _start_control_server(control_port):
    try:
        control_port = int(control_port or 0)
    except Exception:
        control_port = 0
    if control_port <= 0:
        return

    class _ControlHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _send(self, ok):
            self.send_response(200 if ok else 409)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(("{\"ok\":true}" if ok else "{\"ok\":false}").encode("utf-8"))

        def do_GET(self):
            path = str(getattr(self, "path", ""))
            parsed = urlparse(path)
            qs = parse_qs(parsed.query or "")
            manual = str((qs.get("manual") or ["1"])[0]).lower() not in {"0", "false", "no"}
            if parsed.path.startswith("/buddy/show"):
                self._send(_BUDDY.show(manual))
            elif parsed.path.startswith("/buddy/hide"):
                self._send(_BUDDY.hide(manual))
            elif parsed.path.startswith("/buddy/close"):
                self._send(_BUDDY.close())
            elif parsed.path.startswith("/main/show"):
                self._send(_BUDDY.show_main(None))
            elif parsed.path == "/main/add-app":
                # Checked again by the host: only an install link's page (EC-M1).
                self._send(_BUDDY.show_main(None, None, str((qs.get("page") or [""])[0])))
            elif parsed.path == "/main/allow-foreground":
                # Computer use (Windows): this window, while in front, lets Cua Driver's process bring the app
                # forward. Only with the token the launcher piped to this window; nothing is raised here.
                self._send(grant_foreground(str((qs.get("pid") or [""])[0]),
                                            str(self.headers.get(_WINDOW_TOKEN_HEADER) or ""),
                                            str(globals().get("WINDOW_TOKEN") or "")))
            elif parsed.path.startswith("/stage/show"):
                self._send(_STAGE.show())
            elif parsed.path.startswith("/stage/hide"):
                self._send(_STAGE.hide())
            elif parsed.path in {"/layers/leave", "/layers/back"}:
                # Computer use (Windows) is about to copy the screen itself, or has: only with this window's token.
                self._send(own_token(self.headers.get(_WINDOW_TOKEN_HEADER), globals().get("WINDOW_TOKEN"))
                           and (_LAYERS.leave() if parsed.path == "/layers/leave" else _LAYERS.back()))
            else:
                self.send_response(404)
                self.end_headers()

    try:
        server = ThreadingHTTPServer(("127.0.0.1", control_port), _ControlHandler)
    except Exception:
        return
    threading.Thread(target=server.serve_forever, daemon=True, name="buddy-window-control").start()

url, title = sys.argv[1], sys.argv[2]
# The launcher's one-time sign-in comes in this script's pipe, not on the command line (R5).
if globals().get("SIGN_IN"):
    url += ("&" if "#" in url else "#") + "sign-in=" + SIGN_IN  # Beside a page's own place ("#browser-computer-use").
_APP_PORT = _port_from_url(url)
w, h = int(sys.argv[3]), int(sys.argv[4])
_ICON_PATH = sys.argv[5] if len(sys.argv) > 5 else ""
_CONTROL_PORT = int(sys.argv[6]) if len(sys.argv) > 6 else 0
_NATIVE_INSTANCE = {}

def _native_instance_id():
    # Every window's bridge binds to the server's process identity.
    if "id" not in _NATIVE_INSTANCE:
        _NATIVE_INSTANCE["id"] = str(_native_json("/api/v1/native/bootstrap")["instance_id"])
    return _NATIVE_INSTANCE["id"]

_BUDDY = BuddyWindowHost(
    create_window=webview.create_window,
    load_config=get_buddy_config,
    save_config=save_buddy_config,
    screens=_screen_areas,
    main_window=lambda: _NAMED_WINDOWS.get("main"),
    attach=lambda window: _attach_client_v2(window, _native_instance_id(), role="buddy"),
    port=_APP_PORT,
    log=_buddy_window_log,
    scale=_screen_scale,
    pet_native=pet_native(sys.platform),
)
_STAGE = StageHost(
    create_window=webview.create_window,
    screens=lambda: list(_screen_areas()),
    attach=lambda window: _attach_client_v2(window, _native_instance_id(), role="stage"),
    port=_APP_PORT,
    native=pet_native(sys.platform),
    log=_buddy_window_log,
    pet=_BUDDY.pet,
)
_LAYERS = OutOfCaptures()
enable_windows_per_monitor_dpi(sys.platform)
_install_windows_app_icon()
_reset_buddy_placement_for_startup()
_start_control_server(_CONTROL_PORT)

_NATIVE_ORIGIN = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
_NATIVE_AUTHORITIES = {}

def _native_json(path, payload=None):
    body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
    request = urllib.request.Request(
        _NATIVE_ORIGIN + path,
        data=body,
        method="GET" if body is None else "POST",
        headers={
            "Origin": _NATIVE_ORIGIN,
            "Accept": "application/json",
            **({"Content-Type": "application/json"} if body is not None else {}),
        },
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        data = response.read(65537)
        if len(data) > 65536 or getattr(response, "status", 200) != 200:
            raise ValueError("invalid_native_response")
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("invalid_native_response")
    return value

# PowerShell reads and writes the Windows clipboard as UTF-8 here, so text
# with accents, symbols or other scripts survives Copy and Paste (the console
# code page would not carry it, and clip.exe reads its input in that code page).
_WINDOWS_CLIPBOARD_READ = [
    "powershell", "-NoProfile", "-NonInteractive", "-Command",
    "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false; "
    "$text = Get-Clipboard -Raw; if ($text) { [Console]::Out.Write($text) }",
]
_WINDOWS_CLIPBOARD_WRITE = [
    "powershell", "-NoProfile", "-NonInteractive", "-Command",
    "[Console]::InputEncoding = New-Object System.Text.UTF8Encoding $false; "
    "Set-Clipboard -Value ([Console]::In.ReadToEnd())",
]


def _windows_clipboard_text(output: bytes) -> str:
    return output.decode("utf-8", errors="replace").lstrip("\ufeff")


def _native_clipboard_read():
    import subprocess as _sp
    try:
        if sys.platform == "darwin":
            return _sp.check_output(["pbpaste"], timeout=2).decode("utf-8", errors="replace")
        if sys.platform == "win32":
            output = _sp.check_output(_WINDOWS_CLIPBOARD_READ, timeout=3,
                                      creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0))
            return _windows_clipboard_text(output)
        for command in (["wl-paste", "--no-newline"], ["xclip", "-selection", "clipboard", "-o"]):
            try:
                return _sp.check_output(command, timeout=2).decode("utf-8", errors="replace")
            except Exception:
                pass
        return None
    except Exception:
        return None


def _native_clipboard_write(text):
    if not isinstance(text, str) or len(text.encode("utf-8")) > 65536:
        return False
    import subprocess as _sp
    try:
        flags = 0
        if sys.platform == "darwin":
            command = ["pbcopy"]
        elif sys.platform == "win32":
            command = _WINDOWS_CLIPBOARD_WRITE
            flags = getattr(_sp, "CREATE_NO_WINDOW", 0)
        else:
            command = ["wl-copy"]
        return _sp.run(command, input=text.encode("utf-8"), timeout=3, check=False,
                       creationflags=flags).returncode == 0
    except Exception:
        return False

def _attach_client_v2(window, instance_id, role="main"):
    # Roles: "main" (the workspace and managed shell windows) and "buddy"
    # (the desktop Buddy, bound to exactly its own document).
    from row_bot.native_client import (
        NativeDocumentAuthority,
        PyWebViewDriver,
        attach_native_client,
    )
    from row_bot.voice_hotkey import window_hotkey

    def authenticate(attestation, context):
        value = _native_json("/api/v1/native/attest", {
            "attestation": attestation,
            "instance_id": context.instance_id,
            "window_id": context.window_id,
            "window_epoch": context.epoch,
        })
        authority = NativeDocumentAuthority(
            str(value["session_id"]),
            str(value["policy_revision"]),
            str(value["authority_grant"]),
        )
        _NATIVE_AUTHORITIES[str(context.window_id)] = authority
        _NATIVE_AUTHORITIES[str(context.window_id) + ":context"] = context
        return authority

    def authorize(authority, context):
        try:
            value = _native_json("/api/v1/native/authorize", {
                "session_id": authority.session_id,
                "policy_revision": authority.policy_revision,
                "authority_grant": authority.authority_grant,
                "instance_id": context.instance_id,
                "window_id": context.window_id,
                "window_epoch": context.epoch,
            })
            return value.get("ok") is True
        except Exception:
            return False

    def register_selection(request, authority, selected):
        value = _native_json("/api/v1/native/selections/complete", {
            "session_id": authority.session_id,
            "policy_revision": authority.policy_revision,
            "authority_grant": authority.authority_grant,
            "instance_id": authority.instance_id,
            "window_id": authority.window_id,
            "window_epoch": authority.window_epoch,
            "selection_kind": request.selection_kind,
            "intent_id": request.intent_id,
            "intent": request.intent,
            "conversation_id": request.conversation_id,
            "destination": request.destination,
            "path": str(selected),
        })
        if value.get("kind") != request.selection_kind:
            raise ValueError("invalid_native_selection")
        return str(value["reference"])

    def revoke(authority, context):
        try:
            _native_json("/api/v1/native/revoke", {
                "session_id": authority.session_id,
                "policy_revision": authority.policy_revision,
                "authority_grant": authority.authority_grant,
                "instance_id": context.instance_id,
                "window_id": context.window_id,
                "window_epoch": context.epoch,
            })
        except Exception:
            pass
        finally:
            _NATIVE_AUTHORITIES.pop(str(context.window_id), None)
            _NATIVE_AUTHORITIES.pop(str(context.window_id) + ":context", None)

    def save_reference(reference, target):
        from row_bot.application.attachments import MAX_ATTACHMENT_BYTES

        authority = _NATIVE_AUTHORITIES.get(str(window.uid))
        if authority is None:
            return False
        payload = json.dumps({
            "session_id": authority.session_id,
            "policy_revision": authority.policy_revision,
            "authority_grant": authority.authority_grant,
            "instance_id": instance_id,
            "window_id": str(window.uid),
            "window_epoch": getattr(authority, "window_epoch", None),
        }, separators=(",", ":")).encode("utf-8")
        # The document epoch is owned by the bridge rather than the compact
        # authority DTO. Preserve it beside the authority after authentication.
        context = _NATIVE_AUTHORITIES.get(str(window.uid) + ":context")
        if context is None:
            return False
        body = json.loads(payload)
        body["window_epoch"] = context.epoch
        request = urllib.request.Request(
            _NATIVE_ORIGIN + "/api/v1/native/attachments/" + quote(reference, safe=""),
            data=json.dumps(body, separators=(",", ":")).encode("utf-8"),
            method="POST",
            headers={"Origin": _NATIVE_ORIGIN, "Content-Type": "application/json"},
        )
        temporary = None
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                data = response.read(MAX_ATTACHMENT_BYTES + 1)
            if not data or len(data) > MAX_ATTACHMENT_BYTES:
                return False
            target = os.path.abspath(str(target))
            directory = os.path.dirname(target)
            with tempfile.NamedTemporaryFile(delete=False, dir=directory, prefix=".row-bot-save-") as stream:
                temporary = stream.name
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            temporary = None
            return True
        except Exception:
            return False
        finally:
            if temporary:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass

    def open_terminal(authority, conversation_id):
        value = _native_json("/api/v1/native/terminal/open", {
            "session_id": authority.session_id,
            "policy_revision": authority.policy_revision,
            "authority_grant": authority.authority_grant,
            "instance_id": authority.instance_id,
            "window_id": authority.window_id,
            "window_epoch": authority.window_epoch,
            "conversation_id": conversation_id,
        })
        return str(value["terminal_id"])

    def open_external_terminal(authority, conversation_id):
        # The server resolves the folder and starts the person's terminal app.
        try:
            value = _native_json("/api/v1/native/terminal/external", {
                "session_id": authority.session_id,
                "policy_revision": authority.policy_revision,
                "authority_grant": authority.authority_grant,
                "instance_id": authority.instance_id,
                "window_id": authority.window_id,
                "window_epoch": authority.window_epoch,
                "conversation_id": conversation_id,
            })
        except Exception:
            return False
        return value.get("ok") is True

    def open_managed(route):
        if not isinstance(route, str) or not route.startswith("/app-v2/"):
            return False
        if route.rstrip("/") == OVERLAY_ROUTE:
            # Only the host opens the desktop Buddy, with its own role.
            return False
        key = "client-v2:" + route
        existing = _NAMED_WINDOWS.get(key)
        if existing is not None:
            try:
                existing.show()
                return True
            except Exception:
                _NAMED_WINDOWS.pop(key, None)
        child = webview.create_window("Row-Bot", _NATIVE_ORIGIN + route, width=1280, height=900,
                                      text_select=True)
        _NAMED_WINDOWS[key] = child
        _attach_client_v2(child, instance_id)
        return True

    if role == "stage":
        # Buddy's stage and pill: they show, move and close themselves; nothing else.
        driver = PyWebViewDriver(window, buddy_pet=stage_callback(_STAGE, window), allowed=_STAGE_CAPABILITIES)
        return attach_native_client(
            window,
            instance_id=instance_id,
            origin=_NATIVE_ORIGIN,
            driver=driver,
            authenticate_document=authenticate,
            authorize_document=authorize,
            revoke_document=revoke,
            shell_path=OVERLAY_ROUTE,
        )
    if role == "buddy":
        # The desktop Buddy may only place itself, read the conversation to
        # follow and bring the main window forward: no pickers, clipboard,
        # saves, external links, managed windows or terminals.
        driver = PyWebViewDriver(
            window,
            buddy_placement=placement_callback(_BUDDY, "buddy"),
            read_buddy_target=_BUDDY.target,
            show_main_window=_BUDDY.show_main,
            buddy_pet=pet_callback(_BUDDY),
            allowed=_BUDDY_CAPABILITIES,
        )
        return attach_native_client(
            window,
            instance_id=instance_id,
            origin=_NATIVE_ORIGIN,
            driver=driver,
            authenticate_document=authenticate,
            authorize_document=authorize,
            revoke_document=revoke,
            shell_path=OVERLAY_ROUTE,
        )
    driver = PyWebViewDriver(
        window,
        open_window=open_managed,
        read_clipboard=_native_clipboard_read,
        write_clipboard=_native_clipboard_write,
        save_reference=save_reference,
        buddy_placement=placement_callback(_BUDDY, "main"),
        publish_buddy_target=_BUDDY.publish_target,
        # Hold-to-talk on a desktop hotkey (Windows), armed by the page only during push-to-talk voice.
        voice_hotkey=window_hotkey(window),
    )
    return attach_native_client(
        window,
        instance_id=instance_id,
        origin=_NATIVE_ORIGIN,
        driver=driver,
        authenticate_document=authenticate,
        authorize_document=authorize,
        register_selection=register_selection,
        revoke_document=revoke,
        open_terminal=open_terminal,
        open_external_terminal=open_external_terminal,
    )

# pywebview blocks text selection unless asked (body { user-select: none }),
# so messages could not be selected or copied; the app window works like the
# browser app instead (parity row 14).
main_window = webview.create_window(title, url, width=w, height=h, text_select=True)
_NAMED_WINDOWS["main"] = main_window
_READY_FILE = os.environ.get("ROW_BOT_WINDOW_READY_FILE") or ""
_READY_SENT = []

def _report_ready(*_args):
    # The launcher waits for this before it counts the window as open; without it the browser opens.
    if not _READY_FILE or _READY_SENT:
        return
    _READY_SENT.append(True)
    try:
        with open(_READY_FILE, "w", encoding="utf-8") as fh:
            fh.write(f"ready pid={os.getpid()}\n")
    except Exception:
        pass

main_window.events.loaded += _report_ready

try:
    _attach_client_v2(main_window, _native_instance_id())
    _buddy_window_log("client-v2 native bridge ready; terminal capability registered")
except Exception as exc:
    _buddy_window_log(f"client-v2 native bridge unavailable: {exc}")
_install_main_window_buddy_events(main_window)
_DATA_DIR = os.environ.get("ROW_BOT_DATA_DIR") or os.path.join(os.path.expanduser("~"), ".row-bot")
_WEBVIEW_STORAGE_PATH = os.environ.get("ROW_BOT_WEBVIEW_STORAGE_PATH") or os.path.join(
    _DATA_DIR,
    "browser_profile",
    "pywebview",
)
try:
    os.makedirs(_WEBVIEW_STORAGE_PATH, exist_ok=True)
except Exception:
    pass
def _on_started():
    if sys.platform == "darwin":
        try:
            _add_mac_edit_and_window_menus()
        except Exception as exc:
            _buddy_window_log(f"Edit and Window menus unavailable: {exc}")
    _on_loaded(main_window)

webview.start(
    func=_on_started,
    private_mode=False,
    storage_path=_WEBVIEW_STORAGE_PATH,
    icon=_ICON_PATH if _ICON_PATH and os.path.isfile(_ICON_PATH) else None,
)
'''


def _load_window_mode() -> str:
    """The window mode saved in app_config.json: ``'native'`` (the default) or ``'browser'``.

    ``'ask'``, the default before 5.4, reads as ``'native'``: the app window opens first, and the browser
    opens instead when it can't (``_open_window``)."""
    config_path = _row_bot_data_dir() / "app_config.json"
    try:
        import json

        cfg = json.loads(config_path.read_text(encoding="utf-8-sig"))  # Notepad may add a BOM.
        if cfg.get("window_mode") == "browser":
            return "browser"
    except Exception:
        pass
    return "native"


def _open_in_browser(port: int = _PORT, page: str = "") -> None:
    """Open the Row-Bot UI in the default system browser, on *page* of the client."""
    webbrowser.open(_signed_in_client_url(port, page))
    logger.info("Opened %s in system browser on port %s", APP_DISPLAY_NAME, port)


def _open_window(
    port: int = _PORT,
    control_port: int | None = None,
    page: str = "",
) -> subprocess.Popen | None:
    """Open a pywebview native window pointing at the running server, on *page* of the client.

    Returns the subprocess handle, or None on failure.
    The window is a standalone process — closing it does NOT
    affect the server.
    """
    if not _has_display_server():
        logger.warning(
            "No display server detected; opening browser instead of native window"
        )
        webbrowser.open(_signed_in_client_url(port))
        return None
    proc = None
    try:
        # The one-time sign-in goes in the script's pipe, never on the command line, where any account on
        # this computer could read it while the window starts (R5).
        sign_in = _window_sign_in(port)
        args = [
            *_gui_python(),
            "-",
            _client_url_for_port(port) + page,
            APP_DISPLAY_NAME,
            "1280",
            "900",
            str(_APP_ICON_PATH),
        ]
        if control_port:
            args.append(str(int(control_port)))
        else:
            args.append("0")
        # The window imports Row-Bot's Buddy modules. The macOS app's bundled
        # interpreter has no path file for them (Windows' has), so the window
        # gets the package's folder itself.
        env = dict(os.environ)
        ready_file = _helper_artifact_path("window", "ready")
        _delete_if_exists(ready_file)
        env[_WINDOW_READY_ENV] = str(ready_file)
        env["PYTHONPATH"] = os.pathsep.join(
            path
            for path in (str(Path(__file__).resolve().parents[1]), env.get("PYTHONPATH", ""))
            if path
        )
        proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            text=True,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        # Ended with the launcher, however it ends: a window left alone shows a dead app.
        _end_with_this_launcher(proc)
        if proc.stdin is None:
            raise RuntimeError("Native window script pipe is unavailable")
        proc.stdin.write(f"SIGN_IN = {sign_in!r}\nWINDOW_TOKEN = {_WINDOW_TOKEN!r}\n" + _WINDOW_SCRIPT)
        proc.stdin.close()
        failure = _wait_for_window_ready(proc, ready_file)
        if failure:
            code = proc.returncode
            _RowBotProcess._terminate_process(proc, label=f"{APP_DISPLAY_NAME} window", timeout=3, kill_tree=True)
            logger.warning("Native window %s (code %s); opening the browser instead", failure.replace("_", " "), code)
            _launch_event("native_window_fallback", port=port, fallback_reason=failure)
            webbrowser.open(_signed_in_client_url(port))
            return None
        logger.info("Native window opened (PID %s, port %s)", proc.pid, port)
        _open_browser_if_window_fails(proc, port)
        return proc
    except Exception as exc:
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        logger.warning(
            "Could not open native window: %s — falling back to browser", exc
        )
        webbrowser.open(_signed_in_client_url(port))
        return None


def _wait_for_window_ready(proc: subprocess.Popen, ready_file: Path) -> str:
    """Wait until the window has loaded its page: ``''``, else ``exited_while_starting`` or ``did_not_load``."""
    deadline = time.monotonic() + _WINDOW_READY_TIMEOUT
    try:
        while True:
            if ready_file.exists():
                return ""
            if proc.poll() is not None:
                return "exited_while_starting"
            if time.monotonic() >= deadline:
                return "did_not_load"
            time.sleep(0.1)
    finally:
        _delete_if_exists(ready_file)


def _open_browser_if_window_fails(window: subprocess.Popen, port: int) -> threading.Thread:
    """A window that crashes after it opened opens the browser, once: closing or quitting it doesn't.

    The Mac's Quit asks the window to end (SIGTERM) before this launcher hears of it: that is no crash either."""

    def watch() -> None:
        code = window.wait()
        if (code in (0, _WINDOW_QUIT_EXIT_CODE, -signal.SIGTERM) or window.pid in _ENDED_HERE or _EXIT_REQUESTED.is_set()
                or _BROWSER_AFTER_WINDOW_FAILED.is_set()):
            return
        _BROWSER_AFTER_WINDOW_FAILED.set()
        logger.warning("Native window ended unexpectedly (code %s); opening the browser", code)
        _launch_event("native_window_fallback", port=port, fallback_reason="window_ended_unexpectedly")
        webbrowser.open(_signed_in_client_url(port))

    thread = threading.Thread(target=watch, daemon=True, name="row-bot-window-watch")
    thread.start()
    return thread


def _wait_for_server(
    port: int = _PORT,
    timeout: float | None = None,
    server: _RowBotProcess | None = None,
) -> bool:
    """Block until the server is reachable, or *timeout* expires."""
    deadline = time.monotonic() + (
        timeout if timeout is not None else _startup_timeout()
    )
    while time.monotonic() < deadline:
        if server is not None and not server.is_alive:
            return False
        launch_secret = (
            server._launch_environment.get(LAUNCH_SECRET_ENV)
            if server is not None
            else None
        )
        if _is_row_bot_server(port, launch_secret=launch_secret):
            return True
        time.sleep(0.3)
    return False


# ── Tray application ────────────────────────────────────────────────────────


class RowBotTray:
    """System-tray icon that manages the shared server and selected client."""

    def __init__(
        self,
        *,
        preferred_port: int = _PORT,
        host: str | None = None,
        preferred_mode: str | None = None,
        no_splash: bool = False,
        no_ollama: bool = False,
        no_open: bool = False,
        first_page: str = "",
    ) -> None:
        self._preferred_port = preferred_port
        # The page the first window or browser opens on: an install link's (EC-M1), else Home.
        self._first_page = first_page
        self._port = preferred_port
        self._explicit_host = host
        self._host = _resolve_launch_host(host)
        self._preferred_mode = preferred_mode
        # --no-open: start in the tray only, opening no window or browser (R6).
        self._no_open = no_open
        self._no_splash = no_splash or no_open
        self._no_ollama = no_ollama
        self._server = _RowBotProcess(self._port, host=self._host)
        _set_process_launch_environment(
            self._server, {"ROW_BOT_DEPLOYMENT_MODE": "desktop"}
        )
        self._owns_server = False  # True if *we* started it
        self._restart_lock = threading.Lock()
        self._crash_restarts = _CrashRestarts()
        self._launcher_control: LauncherControlServer | None = None
        self._window_proc: subprocess.Popen | None = None
        self._window_control_port: int | None = None
        self._stop_event = threading.Event()
        self._quitting = False
        self._update_ready: str | None = None

        self._icon = _create_tray_backend(_build_tray_menu_entries(self))

    # ── Helpers ──────────────────────────────────────────────────────────

    def _is_window_alive(self) -> bool:
        return self._window_proc is not None and self._window_proc.poll() is None

    def _ensure_window_control_port(self) -> int:
        if self._window_control_port is None:
            self._window_control_port = _find_free_port(
                self._port + 10000, max_tries=50
            )
        return self._window_control_port

    def _launch_window(self, page: str = "") -> subprocess.Popen | None:
        return _open_window(self._port, self._ensure_window_control_port(), page)

    def _take_first_page(self) -> str:
        page, self._first_page = self._first_page, ""
        return page

    def _ensure_launcher_control(self) -> None:
        if self._launcher_control is not None:
            return
        control = LauncherControlServer(
            self._restart_child_from_control,
            shutdown_launcher=self._on_quit,
            open_window=self._open_for_second_start,
            open_browser=self._open_browser_from_control,
            open_link=self._open_link_for_second_start,
            relaunch_launcher=quit_for_relaunch,
            quit_launcher=_quit_from_control,
            stage=lambda show: self._is_window_alive()
            and self._send_window_command("stage-show" if show else "stage-hide"),
            layers=lambda leave: self._is_window_alive() and _ask_layers(leave, self._window_control_port),
            allow_foreground=lambda pid: self._is_window_alive()
            and _let_window_allow_foreground(pid, self._server._proc, self._window_control_port),
        )
        control.start()
        self._launcher_control = control
        _set_process_launch_environment(
            self._server,
            control.child_environment(),
        )
        atexit.register(control.stop)

    def _open_browser_from_control(self) -> bool:
        """The macOS menu-bar app's Open in Browser (R31): as the tray's own; refused while quitting."""
        if self._quitting:
            return False
        threading.Thread(target=self._on_open_browser, daemon=True, name="row-bot-open-browser").start()
        return True

    def _open_for_second_start(self) -> bool:
        """Show Row-Bot for a second start (a shortcut); refuse while quitting."""
        if self._quitting:
            return False
        threading.Thread(target=self._on_open, daemon=True, name="row-bot-open-window").start()
        return True

    def _open_link_for_second_start(self, link: str) -> bool:
        """Show Row-Bot on Add from link or file for an install link (EC-M1); refuse while quitting."""
        if self._quitting:
            return False
        page = _install_link_page(link)
        threading.Thread(target=self._open_page, args=(page,), daemon=True, name="row-bot-open-link").start()
        return True

    def _open_page(self, page: str) -> None:
        if self._is_window_alive():
            if not _ask_window(self._window_control_port, "/main/add-app?page=" + quote(page)):
                self._on_open()  # a window that won't take the page is brought forward, as the tray's Open
            return
        if self._owns_server and not self._server.is_alive and not self._server_back():
            logger.warning("Server did not restart; cannot open the link")
            return
        if _load_window_mode() == "browser":
            _open_in_browser(self._port, page)
            return
        self._window_proc = self._launch_window(page)

    def _restart_child_from_control(self) -> None:
        """Restart only the child owned by this launcher."""
        if not self._owns_server:
            return
        if not self._restart_lock.acquire(blocking=False):
            return
        try:
            self._server.stop()
            deadline = time.monotonic() + 10.0
            while _is_port_in_use(self._port) and time.monotonic() < deadline:
                time.sleep(0.1)
            if _is_port_in_use(self._port):
                logger.error("Launcher-controlled restart timed out waiting for port")
                return
            self._host = _resolve_launch_host(self._explicit_host)
            self._server.start(self._port, self._host)
            if not _wait_for_server(self._port, server=self._server):
                logger.error("Launcher-controlled child restart failed readiness")
        except Exception:
            logger.exception("Launcher-controlled child restart failed")
        finally:
            self._restart_lock.release()

    def _server_back(self) -> bool:
        """The server this launcher owns, answering: started again only if its process has stopped, never
        over a live one (a busy server can miss a quick ping), and never twice: a start already under way (the
        watchdog's) is waited for, and the watchdog skips while this one holds the lock (R27)."""
        if not self._restart_lock.acquire(timeout=60.0):
            return False
        try:
            if not self._server.is_alive:
                logger.info("Server not running — starting it again")
                self._server.stop()
                deadline = time.monotonic() + 10.0
                while _is_port_in_use(self._port) and time.monotonic() < deadline:
                    time.sleep(0.1)
                if _is_port_in_use(self._port):
                    logger.error("Restart timed out waiting for port")
                    return False
                self._host = _resolve_launch_host(self._explicit_host)
                self._server.start(self._port, self._host)
            return _wait_for_server(self._port, server=self._server)
        finally:
            self._restart_lock.release()

    def _send_window_command(self, action: str, timeout: float = 1.5) -> bool:
        path = ("/main/show" if action == "main-show" else f"/stage/{action[6:]}" if action.startswith("stage-")
                else f"/buddy/{action}")
        return _ask_window(self._window_control_port, path, timeout=timeout)

    def _ensure_native_window_for_buddy(self) -> bool:
        if self._is_window_alive():
            return True
        # Its own server is asked with its secret (a ping without one is always refused, R27).
        if self._owns_server:
            if not self._server_back():
                return False
        elif not _is_row_bot_server(self._port):
            return False
        self._window_proc = self._launch_window()
        if not self._is_window_alive():
            return False
        time.sleep(0.7)
        return True

    # ── Menu callbacks ───────────────────────────────────────────────────

    def _on_open(self, icon=None, item=None) -> None:  # noqa: ARG002
        """Open (or re-open) the native window."""
        if self._is_window_alive():
            if self._send_window_command("main-show"):
                logger.info("Restored existing hidden %s window", APP_DISPLAY_NAME)
                return
            # Window is running but may be behind other apps.  Try to bring
            # it to the foreground WITHOUT killing it — killing drops the
            # event stream and makes in-flight turns appear failed.
            _brought = False
            if sys.platform == "darwin":
                try:
                    subprocess.run(
                        [
                            "osascript",
                            "-e",
                            'tell application "System Events" to set '
                            "frontmost of every process whose unix id is "
                            f"{self._window_proc.pid} to true",
                        ],
                        timeout=3,
                        capture_output=True,
                    )
                    _brought = True
                except Exception:
                    pass
            elif sys.platform == "win32":
                try:
                    import ctypes

                    hwnd = ctypes.windll.user32.FindWindowW(None, APP_DISPLAY_NAME)
                    if hwnd:
                        SW_RESTORE = 9
                        ctypes.windll.user32.ShowWindow(hwnd, SW_RESTORE)
                        ctypes.windll.user32.SetForegroundWindow(hwnd)
                        _brought = True
                except Exception:
                    pass
            else:
                # Linux / other — try wmctrl
                try:
                    subprocess.run(
                        ["wmctrl", "-a", APP_DISPLAY_NAME],
                        timeout=3,
                        capture_output=True,
                    )
                    _brought = True
                except Exception:
                    pass

            if _brought:
                logger.info(
                    "Brought existing window to front (pid %s)", self._window_proc.pid
                )
                return  # keep the existing event stream alive

            # Platform trick failed — kill and spawn fresh window.
            _RowBotProcess._terminate_process(
                self._window_proc,
                label=f"{APP_DISPLAY_NAME} window",
                timeout=3,
                kill_tree=True,
            )
            self._window_proc = None

        if self._owns_server and not self._server.is_alive:
            self._server_back()

        if not self._owns_server and not _is_row_bot_server(self._port):
            # External server died — just open browser and hope
            _launch_event("server_ready_timeout", port=self._port, duration_ms=0.0)
            webbrowser.open(
                _signed_in_client_url(self._port)
            )
            return

        logger.info("Opening %s window", APP_DISPLAY_NAME)
        self._window_proc = self._launch_window()

    def _on_open_browser(self, icon=None, item=None) -> None:  # noqa: ARG002
        """Open the Row-Bot UI in the default system browser."""
        # Only a server whose process has stopped starts again: a busy one that misses a ping keeps running.
        if self._owns_server and not self._server.is_alive and not self._server_back():
            logger.warning("Server did not restart — cannot open browser")
            return
        _open_in_browser(self._port)
        _launch_event("browser_opened", port=self._port, mode="browser")

    def _on_show_buddy(self, icon=None, item=None) -> None:  # noqa: ARG002
        """Show the desktop Buddy overlay from the system tray."""
        if self._ensure_native_window_for_buddy() and self._send_window_command("show"):
            logger.info("Buddy overlay shown from tray")
        else:
            logger.warning("Could not show Buddy overlay from tray")

    def _on_hide_buddy(self, icon=None, item=None) -> None:  # noqa: ARG002
        """Hide the desktop Buddy overlay from the system tray."""
        if self._send_window_command("hide"):
            logger.info("Buddy overlay hidden from tray")
        else:
            logger.info("Buddy overlay was not open")

    def _update_ready_visible(self) -> bool:
        return bool(self._update_ready)

    def _refresh_update_ready(self) -> None:
        """Show "Restart to Update" while a staged version waits (state.json)."""
        ready = _ready_update_version() if self._owns_server else None
        if ready == self._update_ready:
            return
        self._update_ready = ready
        update_menu = getattr(self._icon, "update_menu", None)
        if callable(update_menu):
            try:
                update_menu()
            except Exception:
                logger.debug("Could not refresh the tray menu", exc_info=True)

    def _on_restart_to_update(self, icon=None, item=None) -> None:  # noqa: ARG002
        """Ask the app to apply the ready update (it waits for running work)."""
        threading.Thread(
            target=self._restart_to_update, daemon=True, name="row-bot-restart-to-update"
        ).start()

    def _restart_to_update(self) -> None:
        answer = _request_update_apply(self._port, self._server) if self._server.is_alive else "unreachable"
        notify = getattr(self._icon, "notify", None)
        if answer == "deferred":
            if callable(notify):
                notify(f"{APP_DISPLAY_NAME} will restart to update when its current work finishes.")
            return
        if answer == "restarting":
            return
        if answer != "unreachable":
            # The app answered (busy, or not ready): its restart guard decides.
            if callable(notify):
                notify(f"{APP_DISPLAY_NAME} can't restart to update right now. Try again from Settings.")
            return
        # The app's server is gone: nothing can be interrupted, switch here.
        if _switch_to_ready_update():
            self._on_quit(exit_code=install_layout.RELAUNCH_EXIT_CODE)

    def _on_quit(self, icon=None, item=None, *, exit_code: int = 0) -> None:  # noqa: ARG002
        logger.info("Quit requested%s", f" (exit code {exit_code})" if exit_code else "")
        if self._quitting:
            logger.info("Quit already in progress")
            return
        self._quitting = True
        self._stop_event.set()
        quit_done = threading.Event()

        def _quit_watchdog() -> None:
            if quit_done.wait(_QUIT_WATCHDOG_TIMEOUT):
                return
            logger.warning("Quit watchdog forcing launcher exit after timeout")
            os._exit(exit_code)

        def _quit_worker() -> None:
            try:
                if self._is_window_alive():
                    _RowBotProcess._terminate_process(
                        self._window_proc,
                        label=f"{APP_DISPLAY_NAME} window",
                        timeout=3,
                        kill_tree=True,
                    )
                    self._window_proc = None
                if self._owns_server:
                    self._server.stop()
                    _apply_ready_update_on_quit()
                if self._launcher_control is not None:
                    self._launcher_control.stop()
                _clear_launcher_state()
            finally:
                try:
                    self._icon.stop()
                except Exception:
                    logger.debug("Could not stop tray icon during quit", exc_info=True)
                logger.info("Launcher quit complete")
                quit_done.set()
                os._exit(exit_code)

        threading.Thread(
            target=_quit_watchdog, daemon=True, name="quit-watchdog"
        ).start()
        threading.Thread(target=_quit_worker, daemon=False, name="quit-worker").start()
        try:
            self._icon.stop()
        except Exception:
            logger.debug("Could not stop tray icon immediately", exc_info=True)

    # ── Background poller ────────────────────────────────────────────────

    def _poll_loop(self) -> None:
        """Periodically check if the server is alive and update icon."""
        _POLL_INTERVAL = 3.0  # seconds
        _crash_logged = False
        while not self._stop_event.is_set():
            self._refresh_update_ready()
            if self._owns_server and self._server.is_alive:
                self._icon.icon = _get_icon("running")
                self._icon.title = _tray_title("running")
                _crash_logged = False
            elif not self._owns_server and _is_row_bot_server(self._port):
                self._icon.icon = _get_icon("running")
                self._icon.title = _tray_title("running")
            else:
                self._icon.icon = _get_icon("stopped")
                self._icon.title = _tray_title("stopped")
                # Log once when the server process dies unexpectedly
                if self._owns_server and not _crash_logged:
                    _crash_logged = True
                    rc = self._server._proc.returncode if self._server._proc else "?"
                    log_path = self._server._log_file or "?"
                    logger.error(
                        "%s server exited (code %s). Check %s for details.",
                        APP_DISPLAY_NAME,
                        rc,
                        log_path,
                    )
                    if self._server._log_file and self._server._log_file.exists():
                        try:
                            log_text = self._server._log_file.read_text(
                                encoding="utf-8", errors="replace"
                            )
                            tail = log_text.strip().splitlines()[-10:]
                            if tail:
                                logger.error("--- last lines of log ---")
                                for line in tail:
                                    logger.error("  %s", line)
                                logger.error("--- end of log ---")
                        except Exception:
                            pass
                        _log_startup_failure_hints(self._server._log_file)
                if (self._owns_server and not self._quitting and not self._restart_lock.locked()
                        and (refusal := _refusal(self._server))):
                    self._say_why_and_quit(refusal)
                    return
                # A server that stopped on its own starts again, so the window reconnects (G2).
                if (self._owns_server and not self._quitting and not self._restart_lock.locked()
                        and self._crash_restarts.allow()):
                    logger.warning("%s server stopped on its own; starting it again", APP_DISPLAY_NAME)
                    threading.Thread(target=self._restart_child_from_control, daemon=True,
                                     name="row-bot-server-again").start()

            self._stop_event.wait(_POLL_INTERVAL)

    def _say_why_and_quit(self, refusal: str) -> None:
        """The server didn't start and said why: that shows in a window, then Row-Bot closes."""
        from row_bot import older_running

        older_running.tell(refusal)
        self._on_quit()

    # ── Entry point ──────────────────────────────────────────────────────

    def _run_startup_sequence(self) -> None:
        """Start server/window work once the tray backend is ready."""
        splash_proc: subprocess.Popen | None = _claim_early_splash()
        ollama_started = time.perf_counter()
        # Best-effort local runtime convenience. Provider-only and custom
        # endpoint setups should not pay an Ollama startup penalty.
        _maybe_start_ollama(no_ollama=self._no_ollama)
        _launch_event(
            "ollama_gate_done",
            duration_ms=round((time.perf_counter() - ollama_started) * 1000.0, 1),
        )

        self._port = _select_app_port(self._preferred_port)
        self._server.port = self._port

        server_started = time.perf_counter()
        self._ensure_launcher_control()
        self._server.start(self._port, self._host)
        _launch_event(
            "server_spawned",
            port=self._port,
            host=self._host,
            pid=self._server._proc.pid if self._server._proc else 0,
            duration_ms=round((time.perf_counter() - server_started) * 1000.0, 1),
        )
        self._owns_server = True
        _verify_install_when_ready(self._port, self._server)
        # Register cleanup in case launcher crashes
        atexit.register(self._server.stop)

        # Show splash screen while the server starts up
        if splash_proc is None and not self._no_splash and _has_display_server():
            splash_started = time.perf_counter()
            splash_proc = _show_splash(self._port)
            _launch_event(
                "splash_requested",
                port=self._port,
                duration_ms=round(
                    (time.perf_counter() - splash_started) * 1000.0, 1
                ),
            )

        # Start the status-polling thread
        poller = threading.Thread(target=self._poll_loop, daemon=True, name="tray-poll")
        poller.start()

        # Wait for server to be ready, then open UI in the preferred mode
        wait_started = time.perf_counter()
        if _wait_for_server(self._port, server=self._server):
            _launch_event(
                "server_ready",
                port=self._port,
                duration_ms=round((time.perf_counter() - wait_started) * 1000.0, 1),
            )
            requested_mode = self._preferred_mode or "saved"
            mode = self._preferred_mode or _load_window_mode()
            _stop_launcher_helper(splash_proc, name="splash_tk")
            if self._no_open:
                _write_launcher_state(
                    port=self._port,
                    mode="server",
                    owns_server=self._owns_server,
                    requested_mode="server",
                    selected_mode="server",
                    opened_mode="server",
                    launcher_control=self._launcher_control,
                )
            elif mode == "browser":
                _open_in_browser(self._port, self._take_first_page())
                _write_launcher_state(
                    port=self._port,
                    mode="browser",
                    owns_server=self._owns_server,
                    requested_mode=requested_mode,
                    selected_mode="browser",
                    opened_mode="browser",
                    launcher_control=self._launcher_control,
                )
            else:
                self._window_proc = self._launch_window(self._take_first_page())
                if self._window_proc is None:
                    self._window_control_port = None
                opened_mode = "native" if self._window_proc else "browser"
                fallback_reason = (
                    None if self._window_proc else "native_window_start_failed"
                )
                _launch_event(
                    "native_window_requested",
                    port=self._port,
                    pid=self._window_proc.pid if self._window_proc else 0,
                    requested_mode=requested_mode,
                    selected_mode=mode,
                    opened_mode=opened_mode,
                    authorized=bool(self._window_proc and self._window_control_port),
                    fallback_reason=fallback_reason or "",
                )
                _write_launcher_state(
                    port=self._port,
                    mode=opened_mode,
                    owns_server=self._owns_server,
                    window_control_port=self._window_control_port,
                    window_pid=self._window_proc.pid if self._window_proc else None,
                    requested_mode=requested_mode,
                    selected_mode=mode,
                    opened_mode=opened_mode,
                    window_authorized=bool(
                        self._window_proc and self._window_control_port
                    ),
                    fallback_reason=fallback_reason,
                    launcher_control=self._launcher_control,
                )
        elif _refusal(self._server):
            _stop_launcher_helper(splash_proc, name="splash_tk")  # The poller says why and quits.
        elif not self._no_open:
            logger.warning("Server did not start in time — opening browser as fallback")
            webbrowser.open(
                _signed_in_client_url(self._port)
            )

        logger.info("%s tray startup complete", APP_DISPLAY_NAME)

    def run(self) -> None:
        """Start the tray icon, the server, and a native window."""
        _launch_event(
            "tray_run_start",
            port=self._preferred_port,
            mode=self._preferred_mode or "auto",
        )

        if sys.platform == "darwin":
            logger.info("Starting macOS tray run loop before launcher startup")

            def _setup(_icon) -> None:
                try:
                    self._run_startup_sequence()
                except Exception:
                    logger.exception("macOS tray startup failed")
                    try:
                        self._icon.stop()
                    except Exception:
                        logger.debug(
                            "Could not stop macOS tray after startup failure",
                            exc_info=True,
                        )

            self._icon.run(setup=_setup)
            return

        self._run_startup_sequence()
        self._icon.run()


# ── Direct / headless launcher mode ─────────────────────────────────────────


class _CrashRestarts:
    """Starts of the server after it stopped on its own (a crash): at most ``LIMIT`` within ``WINDOW`` seconds, so a
    server that fails at once isn't started over and over (G2: the window sat on "Connection interrupted")."""

    LIMIT, WINDOW = 3, 600.0

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._times: list[float] = []

    def allow(self) -> bool:
        now = self._clock()
        self._times = [when for when in self._times if now - when < self.WINDOW]
        if len(self._times) >= self.LIMIT:
            return False
        self._times.append(now)
        return True


def _block_until_interrupted(
    server: _RowBotProcess | None,
    owns_server: bool,
    *,
    restart_in_progress: Callable[[], bool] | None = None,
    restart: Callable[[], None] | None = None,
    refused: Callable[[str], None] | None = None,
) -> None:
    """Until a stop. A server that stopped on its own is started again (*restart*), but for one that said why it
    didn't start: *refused* tells the person and ends."""
    stop_requested = threading.Event()
    previous_handlers: dict[int, object] = {}

    def _request_stop(_signum, _frame) -> None:
        stop_requested.set()

    if threading.current_thread() is threading.main_thread():
        for signal_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            signal_value = getattr(signal, signal_name, None)
            if signal_value is None:
                continue
            try:
                previous_handlers[signal_value] = signal.getsignal(signal_value)
                signal.signal(signal_value, _request_stop)
            except (OSError, ValueError):
                continue
    crashes = _CrashRestarts()
    try:
        while not stop_requested.wait(1.0) and not _EXIT_REQUESTED.is_set():
            if owns_server and server is not None and not server.is_alive:
                if restart_in_progress is not None and restart_in_progress():
                    continue
                if refused is not None and (refusal := _refusal(server)):
                    refused(refusal)
                if restart is not None and crashes.allow():
                    logger.warning("%s server stopped on its own; starting it again", APP_DISPLAY_NAME)
                    restart()
                    continue
                raise RuntimeError(f"{APP_DISPLAY_NAME} server exited unexpectedly")
    except KeyboardInterrupt:
        logger.info("Interrupted — shutting down")
    finally:
        try:
            if owns_server and server is not None:
                server.stop()
                _clear_launcher_state()
        finally:  # Only now: a second stop while the server closes would end this process and leave the server.
            for signal_value, previous in previous_handlers.items():
                try:
                    signal.signal(signal_value, previous)
                except (OSError, ValueError):
                    pass


@contextmanager
def _stop_signals_stop_the_server():
    """A stop while the server still starts ends Python itself (atexit stops the server), and a second one changes
    nothing: ended by the signal, this process left its server running alone."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous: dict[int, object] = {}

    def stop(_signum, _frame) -> None:
        for signal_value in previous:
            signal.signal(signal_value, signal.SIG_IGN)
        raise SystemExit(0)

    for signal_value in (signal.SIGINT, signal.SIGTERM):
        previous[signal_value] = signal.signal(signal_value, stop)
    try:
        yield
    finally:
        for signal_value, handler in previous.items():
            if signal.getsignal(signal_value) is stop:
                signal.signal(signal_value, handler)


def _ask_window(control_port: int | None, path: str, *, timeout: float = 1.5,
                headers: dict[str, str] | None = None) -> bool:
    """Ask the app window, through its control port, to do *path* (``/main/show``, ``/buddy/show``)."""
    if not control_port:
        return False
    url = f"http://127.0.0.1:{int(control_port)}{path}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=timeout) as response:
            body = response.read(64).decode("utf-8", errors="replace").lower()
            return getattr(response, "status", 200) == 200 and "true" in body
    except (OSError, urllib.error.URLError, TimeoutError):
        return False


def _ask_layers(leave: bool, control_port: int | None) -> bool:
    """The app window's layers (Buddy, its stage and pill) leave copies of the screen for a moment, or come back."""
    return _ask_window(control_port, "/layers/leave" if leave else "/layers/back", timeout=0.5,
                       headers={_WINDOW_TOKEN_HEADER: _WINDOW_TOKEN})


def _started_by(pid: int, ancestor: int) -> bool:
    """Whether process *pid* was started by process *ancestor*, itself or through the processes it started."""
    try:
        import psutil

        return pid != ancestor and any(parent.pid == ancestor for parent in psutil.Process(pid).parents())
    except Exception:
        return False


def _let_window_allow_foreground(pid: int, server_proc: subprocess.Popen | None, control_port: int | None) -> bool:
    """Computer use is about to bring an app forward while Row-Bot's window may be in front (Windows): the window,
    then the process in front, lets *pid* (Cua Driver's) set the foreground window, Microsoft's own rule for it.
    Only a process this launcher's own server started; the window says no unless it is the one in front."""
    if server_proc is None or server_proc.poll() is not None or not _started_by(pid, server_proc.pid):
        logger.info("Refused to let a process this Row-Bot's server didn't start bring a window forward")
        return False
    return _ask_window(control_port, f"/main/allow-foreground?pid={int(pid)}", timeout=1.0,
                       headers={_WINDOW_TOKEN_HEADER: _WINDOW_TOKEN})


def _native_host_pid() -> int | None:
    """The macOS host that started this launcher, while it is still the parent."""
    if os.name != "posix" or os.environ.get(_NATIVE_HOST_ENV) != "1":
        return None
    parent = os.getppid()
    return parent if parent > 1 else None


def _stop_when_host_quits(host: int | None, *, interval: float = 1.0) -> threading.Thread | None:
    """Quit (stopping the server and the window) once the macOS host has gone (B382).

    macOS can end the host alone ("Quit & Reopen" after granting a permission, a
    crash); the launcher then belongs to launchd, and a reopened Row-Bot would find
    it still holding the data folder."""
    if host is None:
        return None

    def watch() -> None:
        while not _EXIT_REQUESTED.wait(interval):
            if os.getppid() != host:
                logger.warning("The %s app quit without stopping its launcher; quitting", APP_DISPLAY_NAME)
                _EXIT_REQUESTED.set()
                return

    thread = threading.Thread(target=watch, daemon=True, name="row-bot-host-watch")
    thread.start()
    return thread


def _quit_app_when_window_quits(window: subprocess.Popen) -> threading.Thread:
    """Row-Bot quit from its window quits all of Row-Bot; closing the window doesn't (B382)."""

    def watch() -> None:
        if window.wait() == _WINDOW_QUIT_EXIT_CODE:
            logger.info("%s was quit from its window; quitting", APP_DISPLAY_NAME)
            _APP_QUIT_REQUESTED.set()
            _EXIT_REQUESTED.set()

    thread = threading.Thread(target=watch, daemon=True, name="row-bot-window-quit")
    thread.start()
    return thread


def _end_native_host(host: int | None) -> None:
    """After Row-Bot was quit from its window, the macOS host quits too (its menu-bar item goes)."""
    if host is None or not _APP_QUIT_REQUESTED.is_set() or os.getppid() != host:
        return
    try:
        os.kill(host, signal.SIGTERM)
    except OSError:
        logger.debug("Could not end the macOS host %s", host, exc_info=True)


def _page_after_restart(host: int | None) -> str:
    """The page the first window opens on: after Restart to finish, the chat that waits for a macOS permission, or
    Computer use in Settings, where the person pressed it; else Home."""
    if host is None:
        return ""
    try:
        from row_bot.computer_use.mac_grants import restarted_to_finish, waiting_resume

        conversation_id, _revision = waiting_resume()
        finishing = restarted_to_finish()
    except Exception:
        logger.debug("Could not read the chat waiting for the restart", exc_info=True)
        return ""
    if conversation_id:
        return f"conversations/{quote(conversation_id, safe='')}"
    return "settings/system#browser-computer-use" if finishing else ""


# ── The macOS menu-bar item, drawn for the host (S13) ────────────────────────
#
# From 5.6 the macOS host asks its launcher to draw the menu-bar item, so fixes to the menu come with background
# updates, which replace this launcher but never the signed app. The host names a claim file
# (_HOST_MENU_CLAIM_ENV) and waits a few seconds: whoever creates the file first draws the item, the other never
# does, so there is never a second item. A launcher that claimed it but can't draw it deletes the file, and the
# host draws its own. An older host names no file and draws its own: this launcher then draws nothing.


def _take_host_menu_claim(platform: str | None = None) -> Path | None:
    """The claim file the macOS host named for this launcher, if any. Taken out of the environment in any case, so
    the server, the window and every other program this launcher starts never see it."""
    value = os.environ.pop(_HOST_MENU_CLAIM_ENV, "")
    if (platform or sys.platform) != "darwin" or not value or os.environ.get(_NATIVE_HOST_ENV) != "1":
        return None
    path = Path(value)
    return path if path.is_absolute() else None


def _forget_host_python(platform: str | None = None) -> None:
    """The Mac app runs a launcher that draws its menu-bar item as Row-Bot (``row-bot --run-python``), so macOS
    names the item Row-Bot, not python3. That way of running sets PYTHONHOME and PYTHONEXECUTABLE to Row-Bot's own
    Python, which only its start needed: they go, so no program this launcher starts (the server, a person's shell
    command and the Python it runs) is pointed at Row-Bot's Python by them."""
    if (platform or sys.platform) != "darwin" or os.environ.get(_NATIVE_HOST_ENV) != "1":
        return
    home = os.environ.get("PYTHONHOME")
    if home and os.path.realpath(home) == os.path.realpath(sys.base_prefix):
        os.environ.pop("PYTHONHOME", None)
        os.environ.pop("PYTHONEXECUTABLE", None)


def _claim_menu_bar(claim: Path) -> bool:
    """Claim the menu-bar item: True when this launcher created the claim file first, and so draws the item."""
    try:
        handle = os.open(claim, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError:
        logger.info("The %s app drew its own menu-bar item; this launcher draws none", APP_DISPLAY_NAME)
        return False
    except OSError:
        logger.warning("Could not claim the menu-bar item; the %s app draws its own", APP_DISPLAY_NAME, exc_info=True)
        return False
    try:
        os.write(handle, f"launcher {os.getpid()}\n".encode("ascii"))
    except OSError:
        logger.debug("Could not write the menu-bar claim", exc_info=True)  # the file is the claim
    finally:
        os.close(handle)
    return True


def _give_back_menu_bar(claim: Path) -> None:
    """Give the claimed item back: the host sees the file go and draws its own."""
    try:
        claim.unlink()
    except OSError:
        logger.warning("Could not give the menu-bar item back to the %s app", APP_DISPLAY_NAME, exc_info=True)


@dataclass(frozen=True)
class _MenuBarActions:
    """What the menu-bar item does once Row-Bot runs: direct mode's own ways to show it (_run_direct)."""

    open_window: Callable[[], object]
    open_browser: Callable[[], object]
    buddy: Callable[[bool], object]
    restart_to_update: Callable[[], str]
    update_ready: Callable[[], str | None]


# The host's menu (installStatusItem in RowBotTrayHost.m), entry for entry: (what it does, its title, its key).
# None is a separator. "update" is shown only while a staged update waits.
_MENU_BAR_ENTRIES: tuple[tuple[str, str, str] | None, ...] = (
    ("open", f"Open {APP_DISPLAY_NAME}", ""),
    ("browser", "Open in Browser", ""),
    ("update", "Restart to Update", ""),
    None,
    ("show_buddy", "Show Buddy", ""),
    ("hide_buddy", "Hide Buddy", ""),
    None,
    ("quit", "Quit", "q"),
)
_MENU_BAR_TITLE = "RB"
_MENU_BAR_TICK_SECONDS = 0.5
_MENU_BAR_TARGET_CLASS = None


def _menu_bar_target_class(Foundation, objc):
    """The Objective-C object the menu's items, the menu itself and the loop's timer call (one class a process)."""
    global _MENU_BAR_TARGET_CLASS
    if _MENU_BAR_TARGET_CLASS is not None:
        return _MENU_BAR_TARGET_CLASS

    class _RowBotMenuBarTarget(Foundation.NSObject):
        @objc.namedSelector(b"activateMenuBarItem:", signature=b"v@:@")
        def activate_item(self, sender):
            self.menu_bar._activate(sender)

        @objc.namedSelector(b"menuNeedsUpdate:", signature=b"v@:@")
        def menu_needs_update(self, _menu):
            self.menu_bar._refresh_update_item()

        @objc.namedSelector(b"stopMenuBarLoop:", signature=b"v@:@")
        def stop_loop(self, _sender):
            self.menu_bar._stop_on_main()

        @objc.namedSelector(b"tick:", signature=b"v@:@")
        def tick(self, _timer):
            pass  # Python runs on the main thread here, so a stop signal's handler runs while AppKit holds it.

    _MENU_BAR_TARGET_CLASS = _RowBotMenuBarTarget
    return _MENU_BAR_TARGET_CLASS


class _HostMenuBar:
    """The macOS menu-bar item a 5.6 host asks its launcher to draw: the host's own menu, made and answered on the
    main thread, which runs AppKit's loop while Row-Bot starts and runs on a worker (_run_beside_menu_bar)."""

    def __init__(self, AppKit, Foundation, objc, claim: Path) -> None:
        """Everything but the item itself, so nothing can fail once it is claimed."""
        self._AppKit = AppKit
        self._Foundation = Foundation
        self._claim = claim
        self._app = AppKit.NSApplication.sharedApplication()
        self._app.setActivationPolicy_(getattr(AppKit, "NSApplicationActivationPolicyAccessory", 1))
        self._target = _menu_bar_target_class(Foundation, objc).alloc().init()
        self._target.menu_bar = self
        self._menu = AppKit.NSMenu.alloc().initWithTitle_(APP_DISPLAY_NAME)
        self._keys: list[str] = []
        self._items: dict[str, object] = {}
        for entry in _MENU_BAR_ENTRIES:
            if entry is None:
                self._menu.addItem_(AppKit.NSMenuItem.separatorItem())
                continue
            key, title, shortcut = entry
            item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                title, b"activateMenuBarItem:", shortcut
            )
            item.setTarget_(self._target)
            item.setTag_(len(self._keys))
            self._keys.append(key)
            self._items[key] = item
            self._menu.addItem_(item)
        self._items["update"].setHidden_(True)
        self._menu.setDelegate_(self._target)
        self._status_bar = AppKit.NSStatusBar.systemStatusBar()
        self._status_item = None
        self._timer = None
        self._actions: _MenuBarActions | None = None
        self._deferred: str | None = None  # the update the app restarts into once its work is done
        self._stopped = False

    @classmethod
    def draw(cls, claim: Path, modules: tuple | None = None) -> "_HostMenuBar | None":
        """The item, drawn, when this launcher wins the claim; else None, and the host draws its own."""
        try:
            if modules is None:
                import AppKit
                import Foundation
                import objc

                modules = (AppKit, Foundation, objc)
            menu_bar = cls(*modules, claim)
        except Exception:
            logger.warning("Could not make the menu-bar item; the %s app draws its own", APP_DISPLAY_NAME,
                           exc_info=True)
            return None
        if not _claim_menu_bar(claim):
            return None
        try:
            menu_bar._show()
        except Exception:
            logger.warning("Could not draw the menu-bar item; the %s app draws its own", APP_DISPLAY_NAME,
                           exc_info=True)
            menu_bar._remove_item()
            _give_back_menu_bar(claim)
            return None
        logger.info("Drew the menu-bar item for the %s app", APP_DISPLAY_NAME)
        _launch_event("menu_bar_drawn", owner="launcher")
        return menu_bar

    def _show(self) -> None:
        item = self._status_bar.statusItemWithLength_(getattr(self._AppKit, "NSVariableStatusItemLength", -1.0))
        if item is None:
            raise RuntimeError("AppKit did not return an NSStatusItem")
        self._status_item = item
        button = item.button()
        button.setTitle_(_MENU_BAR_TITLE)
        button.setToolTip_(APP_DISPLAY_NAME)
        item.setMenu_(self._menu)

    @property
    def ready(self) -> bool:
        """Whether Row-Bot runs, so the items open it; until then only Quit does anything."""
        return self._actions is not None

    def set_actions(self, actions: _MenuBarActions) -> None:
        """Called by the start once Row-Bot runs (from its worker thread)."""
        try:
            actions.update_ready()  # The first check loads what it needs here, not on the main thread.
        except Exception:
            logger.debug("Could not check for a ready update", exc_info=True)
        self._actions = actions

    def _refresh_update_item(self) -> None:
        """Before the menu opens: "Restart to Update (X)" while a staged update waits, as the host showed it."""
        ready = None
        if self._actions is not None:
            try:
                ready = self._actions.update_ready()
            except Exception:
                logger.debug("Could not check for a ready update", exc_info=True)
        item = self._items["update"]
        item.setHidden_(not ready)
        if ready:
            label = "Restarting When Idle" if ready == self._deferred else "Restart to Update"
            item.setTitle_(f"{label} ({ready})")

    def _activate(self, sender) -> None:
        key = self._keys[int(sender.tag())]
        if key == "quit":
            self._quit()
            return
        actions = self._actions
        if actions is None:
            logger.info("%s is still starting; the menu-bar item opens it once it runs", APP_DISPLAY_NAME)
            return
        work: Callable[[], object] = {
            "open": actions.open_window,
            "browser": actions.open_browser,
            "show_buddy": lambda: actions.buddy(True),
            "hide_buddy": lambda: actions.buddy(False),
            "update": self._restart_to_update,
        }[key]
        # Never on the main thread: the menu bar stays responsive while a window opens or the app answers.
        threading.Thread(target=self._run_action, args=(key, work), daemon=True, name=f"row-bot-menu-{key}").start()

    @staticmethod
    def _run_action(key: str, work: Callable[[], object]) -> None:
        try:
            work()
        except Exception:
            logger.warning("The menu-bar item's %s failed", key, exc_info=True)

    def _restart_to_update(self) -> None:
        actions = self._actions
        if actions is None:
            return
        ready = actions.update_ready()
        if actions.restart_to_update() == "deferred":
            self._deferred = ready

    def _quit(self) -> None:
        """Quit, as `row-bot --quit` does (R20): the item goes now, Row-Bot stops, and the host follows."""
        logger.info("Quit chosen from the menu-bar item")
        _quit_from_control()
        self._remove_item()
        self.stop()

    def _remove_item(self) -> None:
        if self._status_item is None:
            return
        try:
            self._status_bar.removeStatusItem_(self._status_item)
        except Exception:
            logger.debug("Could not remove the menu-bar item", exc_info=True)
        self._status_item = None

    def give_back(self) -> None:
        """The item goes and the host draws its own (the loop could not run)."""
        self._remove_item()
        _give_back_menu_bar(self._claim)

    def run(self) -> None:
        """AppKit's loop on the main thread, until stop()."""
        if self._stopped:
            return
        Foundation = self._Foundation
        self._timer = Foundation.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            _MENU_BAR_TICK_SECONDS, self._target, b"tick:", None, True
        )
        Foundation.NSRunLoop.currentRunLoop().addTimer_forMode_(self._timer, Foundation.NSRunLoopCommonModes)
        self._app.run()

    def stop(self) -> None:
        """End the loop, from any thread; before it runs, it never starts."""
        self._stopped = True
        if threading.current_thread() is threading.main_thread():
            self._stop_on_main()
        else:
            self._target.performSelectorOnMainThread_withObject_waitUntilDone_(b"stopMenuBarLoop:", None, False)

    def _stop_on_main(self) -> None:
        self._remove_item()
        if self._timer is not None:
            self._timer.invalidate()
            self._timer = None
        try:
            self._app.stop_(None)
        except Exception:
            logger.debug("Could not stop the menu-bar loop", exc_info=True)
        # stop: takes effect after the next event: post one, so the loop ends now.
        try:
            AppKit = self._AppKit
            event = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(  # noqa: E501
                getattr(AppKit, "NSEventTypeApplicationDefined", 15), (0.0, 0.0), 0, 0.0, 0, None, 0, 0, 0
            )
            self._app.postEvent_atStart_(event, False)
        except Exception:
            logger.debug("Could not post the menu-bar loop's stop event", exc_info=True)


def _menu_bar_for_the_host(claim: Path | None, args: argparse.Namespace, *, direct: bool) -> _HostMenuBar | None:
    """The menu-bar item, drawn here, when the macOS host asked for it and this start is its desktop app: never
    without the host's claim file (an older host draws its own), and never for a server or a maintenance run."""
    if claim is None or not direct or args.server:
        return None
    if args.reset_tasks_db or args.reset_db or args.compact_chats or args.restore_data is not None:
        return None
    return _HostMenuBar.draw(claim)


def _run_beside_menu_bar(menu_bar: _HostMenuBar, start: Callable[[], None]) -> None:
    """Run START (the whole start of Row-Bot) on a worker while the main thread runs the menu-bar item's loop:
    AppKit draws and answers on the main thread only. Ends as START ends, with its exit code or error; a stop
    signal stops Row-Bot as it would without the item."""
    outcome: list[BaseException] = []
    finished = threading.Event()

    def work() -> None:
        try:
            start()
        except BaseException as exc:  # noqa: BLE001 - the main thread ends with it
            outcome.append(exc)
        finally:
            finished.set()
            menu_bar.stop()

    def stop(_signum, _frame) -> None:
        _EXIT_REQUESTED.set()
        menu_bar.stop()

    previous = {number: signal.signal(number, stop) for number in (signal.SIGINT, signal.SIGTERM)}
    threading.Thread(target=work, daemon=True, name="row-bot-start").start()
    try:
        menu_bar.run()
    except Exception:
        logger.warning("The menu-bar item's loop failed; the %s app draws its own", APP_DISPLAY_NAME, exc_info=True)
        menu_bar.give_back()
        # The item failing never stops Row-Bot: it runs on as without one, and a stop signal still ends it.
        while not finished.wait(0.5):
            pass
    if not finished.is_set():
        if not menu_bar.ready:
            # Stopped (a stop signal, or Quit) while Row-Bot still starts: it ends now, as a stop at this point
            # always has (_stop_signals_stop_the_server). The server stops at exit; a second stop changes nothing.
            for number in previous:
                signal.signal(number, signal.SIG_IGN)
            _end_native_host(_native_host_pid())
            raise SystemExit(0)
        _EXIT_REQUESTED.set()
        finished.wait()
    for number, handler in previous.items():
        if handler is not None:
            signal.signal(number, handler)
    if outcome:
        raise outcome[0]


def _restart_to_update_from_menu_bar(port: int, server: "_RowBotProcess") -> str:
    """The menu-bar item's Restart to Update, as the tray's: the app restarts now, or once its work is done; with no
    app to ask, the switch happens here and Row-Bot starts again (exit 75). Returns the app's answer."""
    answer = _request_update_apply(port, server) if server.is_alive else "unreachable"
    if answer == "unreachable":
        if _switch_to_ready_update():
            quit_for_relaunch()
    elif answer not in {"restarting", "deferred"}:
        logger.info("%s can't restart to update right now (%s); Settings › Updates can", APP_DISPLAY_NAME, answer)
    return answer


def _run_direct(args: argparse.Namespace, menu_bar: _HostMenuBar | None = None) -> None:
    """Run Row-Bot without a tray icon, for Linux/browser/server modes."""
    host_input = getattr(args, "_dynamic_host_input", args.host)
    resolved_host = _resolve_launch_host(host_input)
    _launch_event("direct_run_start", port=args.port, host=resolved_host, mode="direct")
    ollama_started = time.perf_counter()
    _maybe_start_ollama(no_ollama=args.no_ollama)
    _launch_event(
        "ollama_gate_done",
        duration_ms=round((time.perf_counter() - ollama_started) * 1000.0, 1),
    )

    preferred = parse_app_port(args.port, default=_PORT)
    port = _select_app_port(preferred)
    server = _RowBotProcess(port, host=resolved_host)
    _set_process_launch_environment(
        server,
        {"ROW_BOT_DEPLOYMENT_MODE": ("server" if bool(args.server) else "desktop")},
    )
    owns_server = False
    restart_lock = threading.Lock()
    launcher_control: LauncherControlServer | None = None
    splash_proc: subprocess.Popen | None = _claim_early_splash()
    native_host = _native_host_pid()
    _stop_when_host_quits(native_host)
    # Read before the server starts: the server takes the mark when it carries the chat on.
    install_page = getattr(args, "install_page", "")
    first_page = install_page or _page_after_restart(native_host)
    window_lock = threading.Lock()
    window_control_port: int | None = None
    window_proc: subprocess.Popen | None = None
    native_window = False  # Row-Bot opened its own window (not the browser)

    def _start_window(page: str = "") -> None:
        nonlocal window_control_port, window_proc
        window_control_port = window_control_port or _find_free_port(port + 10000, max_tries=50)
        window_proc = _open_window(port, window_control_port, page)
        if window_proc is None:
            window_control_port = None
        else:
            _quit_app_when_window_quits(window_proc)

    def _show_window() -> None:
        # The app window when Row-Bot opened one: shown again, or opened anew when it
        # has gone (closed, or ended by macOS); otherwise the client in the browser (B382).
        nonlocal window_proc
        with window_lock:
            if not native_window:
                _open_in_browser(port)
                return
            if window_proc is not None and window_proc.poll() is None:
                if _ask_window(window_control_port, "/main/show"):
                    return
                _RowBotProcess._terminate_process(window_proc, label=f"{APP_DISPLAY_NAME} window",
                                                  timeout=3, kill_tree=True)
            logger.info("Opening the %s window again", APP_DISPLAY_NAME)
            _start_window()
            publish_state()

    def _show_again() -> bool:
        threading.Thread(target=_show_window, daemon=True, name="row-bot-open-again").start()
        return True

    def _open_page(page: str) -> None:
        nonlocal window_proc
        with window_lock:
            if not native_window:
                _open_in_browser(port, page)
                return
            if window_proc is not None and window_proc.poll() is None:
                if _ask_window(window_control_port, "/main/add-app?page=" + quote(page)):
                    return
                _RowBotProcess._terminate_process(window_proc, label=f"{APP_DISPLAY_NAME} window",
                                                  timeout=3, kill_tree=True)
            _start_window(page)
            publish_state()

    def _open_link_again(link: str) -> bool:
        # An install link from a second start (EC-M1); refused while quitting.
        if _EXIT_REQUESTED.is_set():
            return False
        threading.Thread(target=_open_page, args=(_install_link_page(link),), daemon=True,
                         name="row-bot-open-link").start()
        return True

    def _browser_again() -> bool:
        # Signed in: only this launcher holds the server's secret (R31). Refused while quitting.
        if _EXIT_REQUESTED.is_set():
            return False
        threading.Thread(target=_open_in_browser, args=(port,), daemon=True,
                         name="row-bot-open-browser").start()
        return True

    def _restart_direct_child() -> None:
        if not owns_server or not restart_lock.acquire(blocking=False):
            return
        try:
            server.stop()
            deadline = time.monotonic() + 10.0
            while _is_port_in_use(port) and time.monotonic() < deadline:
                time.sleep(0.1)
            if _is_port_in_use(port):
                logger.error("Launcher-controlled restart timed out waiting for port")
                return
            server.start(port, _resolve_launch_host(host_input))
            if not _wait_for_server(port, server=server):
                logger.error("Launcher-controlled child restart failed readiness")
        except Exception:
            logger.exception("Launcher-controlled child restart failed")
        finally:
            restart_lock.release()

    def _end_refused(refusal: str) -> None:
        """The server didn't start and said why: on a desktop that shows in a window, for `row-bot serve` it is the
        last line and the exit is an error."""
        if args.server or args.no_open:
            raise SystemExit(refusal)
        from row_bot import older_running

        older_running.tell(refusal)
        raise SystemExit(0)  # Said already: no error exit, which an updated version is started again after.

    server_started = time.perf_counter()
    launcher_control = LauncherControlServer(
        _restart_direct_child,
        open_window=None if (args.server or args.no_open) else _show_again,
        open_browser=None if args.server else _browser_again,
        open_link=None if (args.server or args.no_open) else _open_link_again,
        relaunch_launcher=quit_for_relaunch,
        quit_launcher=_quit_from_control,
        stage=lambda show: native_window and window_proc is not None and window_proc.poll() is None
        and _ask_window(window_control_port, "/stage/show" if show else "/stage/hide"),
        layers=lambda leave: native_window and window_proc is not None and window_proc.poll() is None
        and _ask_layers(leave, window_control_port),
        allow_foreground=lambda pid: native_window and window_proc is not None and window_proc.poll() is None
        and _let_window_allow_foreground(pid, server._proc, window_control_port),
    )
    launcher_control.start()
    _set_process_launch_environment(server, launcher_control.child_environment())
    atexit.register(server.stop)
    server.start(port, resolved_host)
    _launch_event(
        "server_spawned",
        port=port,
        host=resolved_host,
        pid=server._proc.pid if server._proc else 0,
        duration_ms=round((time.perf_counter() - server_started) * 1000.0, 1),
    )
    owns_server = True
    _verify_install_when_ready(port, server)
    if (
        splash_proc is None
        and not args.no_splash
        and _has_display_server()
        and not args.server
    ):
        splash_started = time.perf_counter()
        splash_proc = _show_splash(port)
        _launch_event(
            "splash_requested",
            port=port,
            duration_ms=round((time.perf_counter() - splash_started) * 1000.0, 1),
        )

    wait_started = time.perf_counter()
    if not _wait_for_server(port, server=server):
        if launcher_control is not None:
            launcher_control.stop()
        _stop_launcher_helper(splash_proc, name="splash_tk")
        _launch_event(
            "server_ready_timeout",
            port=port,
            duration_ms=round((time.perf_counter() - wait_started) * 1000.0, 1),
        )
        reason = (
            "app process exited before readiness"
            if owns_server and not server.is_alive
            else "readiness probe timed out"
        )
        _log_startup_failure_context(server, port, reason)
        if refusal := _refusal(server):
            _clear_launcher_state()
            _end_refused(refusal)
        raise RuntimeError(
            f"{APP_DISPLAY_NAME} server did not become ready on port {port}"
        )
    _launch_event(
        "server_ready",
        port=port,
        duration_ms=round((time.perf_counter() - wait_started) * 1000.0, 1),
    )
    _stop_launcher_helper(splash_proc, name="splash_tk")

    explicit_native = bool(getattr(args, "native", False))
    explicit_browser = bool(getattr(args, "browser", False))
    requested_mode = (
        "server"
        if args.server or args.no_open
        else "native"
        if explicit_native
        else "browser"
        if explicit_browser
        else "saved"
    )
    selected_mode = "server" if args.server or args.no_open else "browser"
    if not args.server and not args.no_open:
        if explicit_native:
            selected_mode = "native"
        elif explicit_browser:
            selected_mode = "browser"
        else:
            selected_mode = _load_window_mode()
    mode_for_state = selected_mode
    opened_mode = "server" if args.server or args.no_open else "browser"
    fallback_reason: str | None = None

    if not args.no_open:
        if selected_mode == "native" and _has_display_server():
            with window_lock:
                _start_window(first_page)
                native_window = window_proc is not None
            if window_proc is None:
                mode_for_state = "browser"
                opened_mode = "browser"
                fallback_reason = "native_window_start_failed"
            else:
                opened_mode = "native"
            _launch_event(
                "native_window_requested",
                port=port,
                pid=window_proc.pid if window_proc else 0,
                requested_mode=requested_mode,
                selected_mode=selected_mode,
                opened_mode=opened_mode,
                authorized=bool(window_proc and window_control_port),
                fallback_reason=fallback_reason or "",
            )
        elif selected_mode == "native":
            mode_for_state = "browser"
            opened_mode = "browser"
            fallback_reason = "display_server_unavailable"
            _open_in_browser(port, install_page)
            _launch_event(
                "native_window_fallback",
                port=port,
                requested_mode=requested_mode,
                selected_mode=selected_mode,
                opened_mode=opened_mode,
                fallback_reason=fallback_reason,
            )
        elif _has_display_server() or not args.server:
            mode_for_state = "browser"
            opened_mode = "browser"
            _open_in_browser(port, install_page)
            _launch_event("browser_opened", port=port, mode="browser")
        else:
            logger.info("%s is running at %s", APP_DISPLAY_NAME, _url_for_port(port))
    else:
        logger.info("%s is running at %s", APP_DISPLAY_NAME, _url_for_port(port))

    def publish_state() -> None:
        _write_launcher_state(
            port=port,
            mode=mode_for_state,
            owns_server=owns_server,
            window_control_port=window_control_port,
            window_pid=window_proc.pid if window_proc else None,
            requested_mode=requested_mode,
            selected_mode=selected_mode,
            opened_mode=opened_mode,
            window_authorized=bool(window_proc and window_control_port),
            fallback_reason=fallback_reason,
            launcher_control=launcher_control,
        )

    publish_state()

    def _buddy_from_menu_bar(show: bool) -> bool:
        # As the host's Buddy items: the window's Buddy, opening Row-Bot first when the window has gone.
        if not show:
            return _ask_window(window_control_port, "/buddy/hide")
        if _ask_window(window_control_port, "/buddy/show"):
            return True
        _show_window()
        return _ask_window(window_control_port, "/buddy/show")

    if menu_bar is not None:
        menu_bar.set_actions(_MenuBarActions(
            open_window=_show_again,
            open_browser=_browser_again,
            buddy=_buddy_from_menu_bar,
            restart_to_update=lambda: _restart_to_update_from_menu_bar(port, server),
            update_ready=_ready_update_version,
        ))

    if owns_server:
        try:
            _block_until_interrupted(
                server,
                owns_server=True,
                restart_in_progress=restart_lock.locked,
                restart=_restart_direct_child,
                refused=_end_refused,
            )
        finally:
            with window_lock:
                native_window = False  # a request arriving now opens nothing
                if window_proc is not None:
                    _RowBotProcess._terminate_process(
                        window_proc,
                        label=f"{APP_DISPLAY_NAME} window",
                        timeout=3,
                        kill_tree=True,
                    )
            if launcher_control is not None:
                launcher_control.stop()
            _apply_ready_update_on_quit()
            _end_native_host(native_host)

def _timestamp() -> str:
    """When, for a recovery folder's name, and a few letters so that two made in one second are two folders."""
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"


# A database, and what SQLite keeps beside it: moved together, or its last writes end up in the database that
# takes its place.
_DATABASE_FILES = ("", "-wal", "-shm", "-journal")


def _backup_family(path: Path, backup_dir: Path) -> list[tuple[Path, Path]]:
    backup_dir.mkdir(parents=True, exist_ok=True)
    moved: list[tuple[Path, Path]] = []
    for suffix in _DATABASE_FILES:
        src = Path(str(path) + suffix)
        if not src.exists():
            continue
        dst = backup_dir / src.name
        shutil.move(str(src), str(dst))
        moved.append((src, dst))
    return moved


def _data_folder_alone(databases: list[Path]):
    """``--reset-db``, ``--reset-tasks-db`` and ``--restore-data`` replace databases: never under a server (W6)."""
    return alone(_row_bot_data_dir(), databases, message=RESET_IN_USE_MESSAGE)


def _reset_tasks_db() -> int:
    data_dir = _row_bot_data_dir()
    tasks_db = get_tasks_db_path()
    backup_dir = data_dir / "recovery" / f"tasks-db-reset-{_timestamp()}"
    try:
        with _data_folder_alone([tasks_db]):
            moved = _backup_family(tasks_db, backup_dir)
            from row_bot.tasks import ensure_task_schema

            result = ensure_task_schema(repair=True, force=True)
    except FolderInUse as exc:
        print(exc)
        return 1
    logger.info("Data dir: %s", data_dir)
    logger.info("Tasks DB: %s", tasks_db)
    if moved:
        for src, dst in moved:
            logger.info("Backed up %s -> %s", src, dst)
    else:
        logger.info("No existing task DB files found to back up")
    logger.info("Task schema recovery result: %s", result.get("status"))
    print(f"Data dir: {data_dir}")
    print(f"Tasks DB: {tasks_db}")
    print(f"Backup dir: {backup_dir if moved else '(none; no files existed)'}")
    print(f"Task schema: {result.get('status')}")
    return 0


def _reset_all_local_dbs() -> int:
    data_dir = _row_bot_data_dir()
    backup_dir = data_dir / "recovery" / f"local-db-reset-{_timestamp()}"
    dbs = [
        get_tasks_db_path(),
        get_memory_db_path(),
        get_threads_db_path(),
        get_access_db_path(),
    ]
    moved: list[tuple[Path, Path]] = []
    try:
        with _data_folder_alone(dbs):
            for db_path in dbs:
                moved.extend(_backup_family(db_path, backup_dir))
            from row_bot.tasks import ensure_task_schema

            result = ensure_task_schema(repair=True, force=True)
    except FolderInUse as exc:
        print(exc)
        return 1
    logger.info("Data paths: %s", describe_data_paths())
    if moved:
        for src, dst in moved:
            logger.info("Backed up %s -> %s", src, dst)
    else:
        logger.info("No known local SQLite files found to back up")
    print(f"Data dir: {data_dir}")
    print(f"Backup dir: {backup_dir if moved else '(none; no files existed)'}")
    for db_path in dbs:
        print(f"Reset target: {db_path}")
    print(f"Task schema: {result.get('status')}")
    print("Memory, thread, and access databases will be recreated on next app startup.")
    return 0


def _size_words(size: int) -> str:
    """A file's size in the unit that fits it (W9): "20.0 GB", "3.4 MB", "512 KB"."""

    for unit, scale in (("GB", 1024 ** 3), ("MB", 1024 ** 2)):
        if size >= scale:
            return f"{size / scale:.1f} {unit}"
    return f"{max(1, round(size / 1024))} KB"


def _compact_chats_at_start() -> None:
    """A chat database left large by an older version gives its space back once, before the server opens it
    (S9); the start-up window says what it's doing, and launcher.log what came of it (T1)."""
    from row_bot import chat_compact, profile_restore

    if profile_restore.pending(_row_bot_data_dir()) is not None:
        # The server restores a backup first, or finishes one that was stopped: these aren't the chats it opens.
        _launch_event("compact_chats", status="skipped", reason="restore_pending")
        return
    status = _helper_artifact_path("splash", "status")

    def say() -> None:
        try:
            status.write_text("Making your chat history smaller (one time)…", encoding="utf-8")
        except OSError:
            pass

    started = time.perf_counter()
    try:
        result = chat_compact.compact_at_start(get_threads_db_path(), on_start=say)
    finally:
        _delete_if_exists(status)
    if "skipped" in result:
        _launch_event("compact_chats", status="skipped", reason=result["skipped"])
        return
    _launch_event("compact_chats", status="compacted", bytes_before=result["before"], bytes_after=result["after"],
                  removed=result["checkpoints"], duration_ms=round((time.perf_counter() - started) * 1000.0, 1))


def _compact_chats() -> int:
    """``--compact-chats``: threads.db made small again, the old file kept beside it (R13)."""
    import sqlite3

    from row_bot import chat_compact

    try:
        result = chat_compact.compact(get_threads_db_path())
    except FolderInUse as exc:
        print(exc)
        return 1
    except OSError as exc:
        print(f"The chat database wasn't compacted: {exc.strerror or exc}")
        return 1
    except (RuntimeError, sqlite3.Error) as exc:
        print(f"The chat database wasn't compacted: {exc}")
        return 1
    # The space can come back with no saved state removed: the copy leaves out unused pages (M13).
    removed = result["checkpoints"]
    what = f"{removed:,} old saved states removed" if removed else "unused space given back"
    print(f"Chat database: {_size_words(result['before'])} -> {_size_words(result['after'])} ({what}).")
    print(f"The old file is kept as threads.db{chat_compact.KEPT_SUFFIX} beside it: delete it once Row-Bot "
          "opens your chats as before.")
    return 0


def _restore_data(selector: str | None = None) -> int:
    data_dir = _row_bot_data_dir()
    recovery_root = data_dir / "recovery"
    if not recovery_root.exists():
        print(f"No restorable backup found under {recovery_root}")
        return 1
    if selector and selector != "latest":
        # A backup's name in the recovery folder, or the path of one as it was typed.
        source_dir = recovery_root / selector
        if not source_dir.exists():
            source_dir = Path(start_folder.typed_path(selector))
    else:
        candidates = [p for p in recovery_root.iterdir() if p.is_dir()]
        source_dir = (
            max(candidates, key=lambda p: p.stat().st_mtime) if candidates else None
        )
    if not source_dir or not source_dir.exists():
        print(f"No restorable backup found under {recovery_root}")
        return 1

    pre_restore = recovery_root / f"pre-restore-{_timestamp()}"
    try:
        with _data_folder_alone([data_dir / name for name in _RESTORED_DATABASES]):
            return _restore_from(source_dir, data_dir, pre_restore)
    except FolderInUse as exc:
        print(exc)
        return 1


_RESTORED_DATABASES = ("tasks.db", "memory.db", "threads.db", "mobile.db", "usage.db")


def _restore_from(source_dir: Path, data_dir: Path, pre_restore: Path) -> int:
    restored: list[tuple[Path, Path]] = []
    for name in _RESTORED_DATABASES:
        if not (source_dir / name).exists():
            continue
        if any((data_dir / f"{name}{suffix}").exists() for suffix in _DATABASE_FILES):
            _backup_family(data_dir / name, pre_restore)
        for suffix in _DATABASE_FILES:
            src, dst = source_dir / f"{name}{suffix}", data_dir / f"{name}{suffix}"
            if src.exists():
                shutil.copy2(src, dst)
                restored.append((src, dst))
    if not restored:
        print(f"No SQLite backup files found in {source_dir}")
        return 1
    print(f"Data dir: {data_dir}")
    print(f"Restored from: {source_dir}")
    if pre_restore.exists():
        print(f"Previous current files backed up to: {pre_restore}")
    for src, dst in restored:
        print(f"Restored {src} -> {dst}")
    if any(dst.name == "tasks.db" for _, dst in restored):
        from row_bot.tasks import ensure_task_schema

        result = ensure_task_schema(repair=True, force=True)
        print(f"Task schema after restore: {result.get('status')}")
    return 0


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=f"Launch {APP_DISPLAY_NAME}")
    from row_bot.version import __version__

    # Printed during parsing: nothing is loaded, logged or written first.
    parser.add_argument("--version", action="version", version=f"{APP_DISPLAY_NAME} {__version__}")
    subparsers = parser.add_subparsers(dest="command")
    from row_bot.access.cli import add_remote_access_subcommands

    add_remote_access_subcommands(subparsers)
    from row_bot.headless.cli import add_run_subcommand

    add_run_subcommand(subparsers)

    # Handled before anything else in main (row_bot.editors.bridge); listed here for --help.
    mcp_parser = subparsers.add_parser("mcp", help="Serve Row-Bot to an editor over MCP (stdio)")
    mcp_parser.add_argument("--editor", help="The connected editor this runs for")
    plugins_parser = subparsers.add_parser("plugins", help="Plugin developer utilities")
    plugin_sub = plugins_parser.add_subparsers(dest="plugins_command", required=True)
    validate_parser = plugin_sub.add_parser(
        "validate", help="Validate a plugin directory"
    )
    validate_parser.add_argument("path", type=start_folder.typed_path)
    link_parser = plugin_sub.add_parser("link", help="Link a local plugin directory")
    link_parser.add_argument("path", type=start_folder.typed_path)
    reload_parser = plugin_sub.add_parser(
        "reload", help="Reload one linked or installed plugin"
    )
    reload_parser.add_argument("plugin_id")
    doctor_parser = plugin_sub.add_parser(
        "doctor", help="Validate setup and required config for a plugin"
    )
    doctor_parser.add_argument("plugin")

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--browser",
        action="store_true",
        help=f"Open {APP_DISPLAY_NAME} in the system browser",
    )
    mode.add_argument(
        "--native",
        action="store_true",
        help=f"Open {APP_DISPLAY_NAME} in a pywebview native window",
    )
    parser.add_argument(
        "--tray", action="store_true", help="Force the system tray launcher"
    )
    parser.add_argument(
        "--no-tray", action="store_true", help="Run without a system tray icon"
    )
    parser.add_argument(
        "--server", action="store_true", help="Run the server without tray integration"
    )
    parser.add_argument(
        "--no-open", action="store_true", help="Do not open a browser or native window"
    )
    parser.add_argument(
        "--client-v2",
        action="store_true",
        help="Deprecated; does nothing (Row-Bot always opens its React app)",
    )
    parser.add_argument(
        "--legacy-ui",
        action="store_true",
        help="Deprecated; does nothing (Row-Bot always opens its React app)",
    )
    parser.add_argument(
        "--no-splash", action="store_true", help="Skip the launcher splash screen"
    )
    parser.add_argument(
        "--no-ollama", action="store_true", help="Do not try to auto-start Ollama"
    )
    parser.add_argument(
        "--open-link",
        metavar="LINK",
        default=None,
        help="Open a row-bot://add-app link from a web page: Add from link or file, filled in, for you to review",
    )
    parser.add_argument(
        "--quit",
        action="store_true",
        help=f"Quit the {APP_DISPLAY_NAME} running on this data folder, as the tray's Quit does",
    )
    parser.add_argument(
        "--reset-tasks-db",
        action="store_true",
        help="Back up and recreate tasks.db before launch",
    )
    parser.add_argument(
        "--reset-db",
        action="store_true",
        help="Back up known local SQLite DBs before launch",
    )
    parser.add_argument(
        "--compact-chats",
        action="store_true",
        help="Make the chat database small again (with the app closed); the old file is kept beside it",
    )
    parser.add_argument(
        "--restore-data",
        nargs="?",
        const="latest",
        default=None,
        help="Restore known SQLite DBs from a recovery backup directory or latest backup",
    )
    parser.add_argument(
        "--port", type=int, default=_PORT, help=f"Preferred app port (default: {_PORT})"
    )
    parser.add_argument(
        "--host", default=None, help="Host/interface for the server"
    )
    return parser


def quit_for_relaunch() -> None:
    """Stop Row-Bot gracefully, then exit with ``RELAUNCH_EXIT_CODE`` (75).

    The native launcher (``Row-Bot.exe``, the macOS tray host or the Linux
    ``row-bot`` wrapper) then reads ``state.json`` again and starts the active
    version with the same arguments. Nothing persisted asks for the relaunch,
    so it cannot loop.
    """
    global _requested_exit_code
    _requested_exit_code = install_layout.RELAUNCH_EXIT_CODE
    _EXIT_REQUESTED.set()
    tray = _ACTIVE_TRAY
    if tray is not None:
        tray._on_quit(exit_code=install_layout.RELAUNCH_EXIT_CODE)


def _ready_update_version() -> str | None:
    """The staged update waiting in this install's state.json, if any."""
    try:
        from row_bot.updates import switcher
        from row_bot.updates.external import external_mode

        if external_mode():
            return None  # the host applies updates (D11)
        return switcher.ready_version(install_layout.detect())
    except Exception:
        logger.debug("Could not read the install's ready update", exc_info=True)
        return None


def _switch_to_ready_update() -> bool:
    try:
        from row_bot.updates import switcher

        # The tray relaunches right away (exit 75): a restart Row-Bot made (D4).
        layout = install_layout.detect()
        return switcher.switch_to_ready_locked(layout, restart_reason="update") is not None
    except Exception:
        logger.warning("Could not switch to the ready update", exc_info=True)
        return False


def _apply_ready_update_on_quit() -> None:
    """Quitting applies a ready update: the next start runs the new version."""
    try:
        from row_bot.updates import switcher

        applied = switcher.apply_on_quit()
    except Exception:
        logger.debug("Could not apply the ready update on quit", exc_info=True)
        return
    if applied:
        logger.info("%s %s starts next time", APP_DISPLAY_NAME, applied)


def _request_update_apply(port: int, server: "_RowBotProcess") -> str:
    """Ask the app to restart into its ready update.

    ``restarting`` or ``deferred`` as the app answers; ``unreachable`` only
    when nothing listens (connection refused); ``unavailable`` for any other
    answer, error or timeout, so the launcher never bypasses the app's guard.
    """
    secret = server._launch_environment.get(LAUNCH_SECRET_ENV, "")
    request = urllib.request.Request(
        f"http://127.0.0.1:{int(port)}/api/launcher-apply-update",
        data=b"",
        method="POST",
        headers={"Authorization": f"Bearer {secret}"},
    )
    # Loopback with the launch secret: never through a configured proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=10) as response:
            answer = json.loads(response.read(4096).decode("utf-8"))
    except urllib.error.HTTPError:
        return "unavailable"
    except urllib.error.URLError as error:
        return "unreachable" if isinstance(error.reason, ConnectionRefusedError) else "unavailable"
    except ConnectionRefusedError:
        return "unreachable"
    except (OSError, ValueError, TimeoutError):
        return "unavailable"
    status = answer.get("status") if isinstance(answer, dict) else None
    return status if status in {"restarting", "deferred"} else "unavailable"


# ── Main ─────────────────────────────────────────────────────────────────────


# What may come with an install link: how the window opens, which the macOS menu-bar app passes to its launcher.
_BESIDE_A_LINK = frozenset({"--no-tray", "--native", "--browser"})


def _only_the_link(argv: list[str]) -> list[str]:
    """An install link comes alone (EC-M1): the system starts Row-Bot with ``--open-link <link>``, and a link that
    broke out of its quotes could add options of its own (``--reset-db``). With anything beside it but how the
    window opens, the link is refused and nothing else is done."""
    links = [index for index, arg in enumerate(argv) if arg == "--open-link" or arg.startswith("--open-link=")]
    if not links:
        return argv
    index = links[0]
    taken = 2 if argv[index] == "--open-link" else 1
    rest = argv[:index] + argv[index + taken:]
    if len(links) == 1 and index + taken <= len(argv) and set(rest) <= _BESIDE_A_LINK:
        return argv
    return ["--open-link="]


def main(argv: list[str] | None = None) -> None:
    # First: no child this process starts (the server, the window, a `run`) inherits the host's claim file.
    menu_claim = _take_host_menu_claim()
    _forget_host_python()
    start_folder.adopt()
    args = _build_arg_parser().parse_args(_only_the_link(list(sys.argv[1:] if argv is None else argv)))
    if getattr(args, "command", "") == "run":
        # Headless (``row-bot run``): before anything below touches a data folder, writes launcher.log or
        # becomes another user. It picks its own data folder and starts no server, tray or window.
        from row_bot.headless.cli import dispatch_run_command

        raise SystemExit(dispatch_run_command(args))
    # A host that starts the container as root (Railway): the data folder becomes the image user's, and
    # Row-Bot becomes that user for good, before it writes anything, reads a secret or starts a program.
    from row_bot.container_user import ContainerUserError, run_as_container_user

    try:
        run_as_container_user()
    except ContainerUserError as exc:
        raise SystemExit(f"Row-Bot didn't start: {exc}") from None
    raw_arguments = list(sys.argv[1:] if argv is None else argv)
    if raw_arguments[:1] == ["mcp"]:
        # An editor's stdio bridge (E4): stdout is its protocol, so nothing else runs or prints first.
        from row_bot.editors.bridge import main as editor_bridge

        raise SystemExit(editor_bridge(raw_arguments[1:]))

    # Never as root, above: a link in the container's volume must not choose what root gives away.
    use_real_data_folder()
    _ensure_launcher_file_logging()
    if getattr(args, "command", "") in {"access", "plugins"}:
        # Its output is for the person (an invitation, a report): launch lines go to launcher.log only.
        from row_bot.console_logging import quiet_console_below_warning

        quiet_console_below_warning()
    _launch_event(
        "process_start",
        pid=os.getpid(),
        python=sys.executable,
        prefix=sys.prefix,
        cwd=os.getcwd(),
        frozen=getattr(sys, "frozen", False),
    )
    if getattr(args, "command", "") == "access":
        from row_bot.access.cli import dispatch_access_command

        raise SystemExit(dispatch_access_command(args))
    if getattr(args, "command", "") == "plugins":
        from row_bot.plugins import devtools as plugin_devtools

        raise SystemExit(plugin_devtools.run_cli(args))
    _warn_deprecated_client_flags(args)
    if getattr(args, "quit", False):
        raise SystemExit(_quit_running_instance())
    if getattr(args, "command", "") == "serve":
        # The container's main process: its console is the host's log, so INFO goes to stdout there (F2).
        route_console_by_level()
        from row_bot.access.access_routes import AccessRouteConfigStore
        from row_bot.access.cli import resolve_serve_options, serve_startup_lines

        saved_routes = AccessRouteConfigStore().load_or_default()
        durable = {"host": ("0.0.0.0" if saved_routes.lan_enabled else "127.0.0.1")}
        try:
            serve_options = resolve_serve_options(
                args,
                durable=durable,
            )
        except ValueError as exc:
            raise SystemExit(f"row-bot serve: {exc}") from exc
        os.environ.update(serve_options.to_environment())
        for line in serve_startup_lines(serve_options):
            logger.info("%s", line)
        args.host = serve_options.host
        args.port = serve_options.port
        args.server = True
        args.no_open = True
        args.no_tray = True
        args.tray = False
        args.no_splash = True
        args.no_ollama = not serve_options.auto_start_ollama
        args.browser = False
        args.native = False
        args.reset_tasks_db = False
        args.reset_db = False
        args.restore_data = None
        args.compact_chats = False
    if not _claim_instance():
        handed_off = _hand_off_to_running_instance(args)
        if handed_off is not None:
            raise SystemExit(handed_off)
    # The page this start's first window or browser opens on: an install link's (EC-M1), else Home.
    args.install_page = "" if args.server else _install_link_page(args.open_link)
    if getattr(args, "server", False):
        # `row-bot serve` or the older `--server`, before any program starts: the host's
        # secret-store key and setup code leave the environment, the key must open the saved
        # secrets (H2), and an unclaimed server prints its code (H1).
        from row_bot.access.setup_code import prepare_setup_code_at_start
        from row_bot.environment_secrets import keep_environment_private
        from row_bot.secret_store import SecretStoreError, prepare_server_store_at_start

        # The environment this process started with keeps both secrets: only root may read it.
        keep_environment_private()
        try:
            prepare_server_store_at_start()
        except SecretStoreError as exc:
            raise SystemExit(f"Row-Bot didn't start: {exc}") from None
        prepare_setup_code_at_start()
    args._dynamic_host_input = args.host
    args.host = _resolve_launch_host(args.host)
    preferred_mode = "browser" if args.browser else "native" if args.native else None
    linux_default_direct = sys.platform.startswith("linux") and not args.tray
    direct = args.server or args.no_tray or linux_default_direct
    menu_bar = _menu_bar_for_the_host(menu_claim, args, direct=direct)
    if menu_bar is None:
        _start_the_app(args, direct=direct, preferred_mode=preferred_mode)
        return
    _run_beside_menu_bar(
        menu_bar,
        lambda: _start_the_app(args, direct=direct, preferred_mode=preferred_mode, menu_bar=menu_bar),
    )


def _start_the_app(
    args: argparse.Namespace,
    *,
    direct: bool,
    preferred_mode: str | None,
    menu_bar: "_HostMenuBar | None" = None,
) -> None:
    """A start that holds the data folder: the splash, the one-time chat compaction, then Row-Bot in direct or
    tray mode. On the main thread, or on a worker beside the macOS menu-bar item's AppKit loop (S13)."""
    global _ACTIVE_TRAY, _EARLY_SPLASH_PROC
    can_show_early_splash = (
        not args.no_splash
        and not args.server
        and not args.no_open
        and not args.reset_tasks_db
        and not args.reset_db
        and not args.compact_chats
        and args.restore_data is None
        and _has_display_server()
    )
    if can_show_early_splash:
        splash_started = time.perf_counter()
        _EARLY_SPLASH_PROC = _show_splash(parse_app_port(args.port, default=_PORT))
        _launch_event(
            "early_splash_requested",
            port=parse_app_port(args.port, default=_PORT),
            duration_ms=round((time.perf_counter() - splash_started) * 1000.0, 1),
            mode=preferred_mode or ("direct" if direct else "auto"),
        )
    if args.reset_tasks_db:
        raise SystemExit(_reset_tasks_db())
    if args.reset_db:
        raise SystemExit(_reset_all_local_dbs())
    if args.restore_data is not None:
        raise SystemExit(_restore_data(args.restore_data))
    if args.compact_chats:
        raise SystemExit(_compact_chats())
    _compact_chats_at_start()

    # Until the app is up, a second start leaves opening the window to this one.
    _write_launcher_state(
        port=parse_app_port(args.port, default=_PORT),
        mode="starting",
        owns_server=False,
        phase="starting",
    )
    try:
        if direct:
            if sys.platform.startswith("linux") and preferred_mode is None:
                args.browser = True
            with _stop_signals_stop_the_server():
                if menu_bar is None:
                    _run_direct(args)
                else:
                    _run_direct(args, menu_bar=menu_bar)
            if _requested_exit_code:
                raise SystemExit(_requested_exit_code)
            return
        tray = RowBotTray(
            preferred_port=parse_app_port(args.port, default=_PORT),
            host=args.host,
            preferred_mode=preferred_mode,
            no_splash=args.no_splash,
            no_ollama=args.no_ollama,
            no_open=args.no_open,
            first_page=args.install_page,
        )
        _ACTIVE_TRAY = tray
        tray.run()
    except ImportError as exc:
        logger.warning(
            "System tray unavailable (%s); falling back to direct launch mode", exc
        )
        args.no_tray = True
        with _stop_signals_stop_the_server():
            _run_direct(args)
        if _requested_exit_code:
            raise SystemExit(_requested_exit_code)
    except KeyboardInterrupt:
        logger.info("Interrupted — shutting down")


if __name__ == "__main__":
    main()
