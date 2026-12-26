"""Row-Bot's private connection to Cua Driver, with a hard tool allowlist.

Cua Driver (the reviewed, opt-in integration) does the input and the
accessibility reading on Windows and macOS. Row-Bot calls only the tools
listed here: windows, a window's picture and controls, bringing a window to
the front, and real mouse and keyboard input. Recording runs on a client of
its own (``call_recording``); configuration, updates, desktop-wide capture,
clipboard and process control are never reachable.
"""

from __future__ import annotations

import base64
import binascii
import io
import logging
import math
import os
import platform
import re
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from row_bot.mcp_client.results import RawCallResult, raw_call_result
from row_bot.mcp_client.runtime import PrivateMcpSession

logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_DIMENSION = 4096
MAX_ELEMENTS = 2_000
MAX_FIELD_CHARS = 512
# What a field holds, such as the message a Send is about: the approval card shows it whole, or says how long it is
# (``policy._cut``), so it is kept to a length no message has.
MAX_VALUE_CHARS = 1_000_000
MAX_GEOMETRY_ABS = 1_000_000.0
ALLOWED_IMAGE_MIME = frozenset({"image/png", "image/jpeg"})

# What a computer action may call: reading windows and controls, and real input.
ACTION_TOOLS = frozenset({
    "list_apps",
    "list_windows",
    "launch_app",
    "get_window_state",
    "bring_to_front",
    "click",
    "double_click",
    "right_click",
    "type_text",
    "set_value",
    "press_key",
    "hotkey",
    "scroll",
    "drag",
    "invoke_menu",
})
INTERNAL_TOOLS = frozenset({"health_report", "check_permissions", "start_session", "end_session"})
# Reading windows has a deadline of its own: with Paint's colour dialog open, Cua's get_window_state didn't answer
# for over two minutes (21 Dec), where it otherwise answers in a second or gives up on an app itself after 4 s.
READ_TOOLS = frozenset({"list_apps", "list_windows", "get_window_state"})
READ_TIMEOUT_SECONDS = 30.0
# Screen recording (F2) runs only through ``CuaClient.call_recording`` on a client of its own.
RECORDING_TOOLS = frozenset({"start_recording", "stop_recording", "get_recording_state"})


class CuaTransport(Protocol):
    def open(self) -> None: ...
    def call_raw(self, tool_name: str, arguments: dict[str, Any] | None = None, *,
                 timeout: float | None = None) -> Any: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class CuaElement:
    """One control in a window's accessibility tree; ``bounds`` are screen coordinates."""

    index: int
    role: str
    label: str
    value: str = field(repr=False)
    bounds: tuple[float, float, float, float]
    enabled: bool | None = None
    in_web_content: bool = False
    # In a dialog open inside the window (a XAML app's "Save your work?", a Mac sheet), or listed after it: Cua
    # leaves unnamed containers out, so where the dialog ends doesn't always show.
    in_dialog: bool = False
    # Cua marks a password field itself (``is_password``), whatever its label says.
    password: bool = False


@dataclass(frozen=True)
class CuaLaunchProfile:
    argv: tuple[str, ...]
    permission_identity: str


def cua_launch_profile() -> CuaLaunchProfile:
    """The reviewed private MCP process profile for this host."""

    if platform.system().casefold() == "darwin":
        return CuaLaunchProfile(argv=("mcp", "--direct"), permission_identity="row_bot_host")
    return CuaLaunchProfile(argv=("mcp",), permission_identity="interactive_windows_session")


@dataclass(frozen=True)
class CuaResponse:
    text: str = ""
    structured: dict[str, Any] = field(default_factory=dict)
    image_bytes: bytes | None = field(default=None, repr=False)
    image_mime: str = ""
    image_width: int = 0
    image_height: int = 0
    elements: tuple[CuaElement, ...] = ()
    # What a dialog, or a small window such as a message box, says: its plain text, which Cua names only in its tree.
    says: str = field(default="", repr=False)
    # Plain words that may say who a message goes to ("+3 more", "Cc: Sam Example"), each with the index of the
    # element before it.
    loose: tuple[tuple[int, str], ...] = field(default=(), repr=False)
    # The window holds only a tooltip, nothing to act on: WinUI apps show one in a window of its own ("Pop-upHost"),
    # in front of the app's window.
    tooltip: bool = False
    is_error: bool = False
    error_code: str = ""


# Cua's own arrow on screen moves in a short fixed glide and doesn't pause after a click (S4). Its default
# ("steady", at least 600 ms a move, then an 80 ms dwell) was most of the 2.3 s each click took on Windows:
# Cua's click waits for the glide to land. Buddy's spark already shows where Row-Bot will click before it does.
QUICK_CURSOR = {"timing": "fixed", "glide_duration_ms": 150, "dwell_after_click_ms": 0}

# Cua's own usage reporting and update check are always off (5.6): set after the copy below, so neither the
# person's own environment nor Cua's global setting turns them back on. DO_NOT_TRACK wins over Cua's other switches.
CUA_TELEMETRY_OFF = {
    "CUA_DRIVER_RS_TELEMETRY_ENABLED": "false",
    "DO_NOT_TRACK": "1",
    "CUA_DRIVER_RS_UPDATE_CHECK": "0",
}


def build_cua_environment(
    session_id: str, environ: dict[str, str] | None = None, *, path_prefix: str = "",
) -> dict[str, str]:
    """The deliberately small child environment for Cua.

    ``path_prefix`` puts one folder first on PATH: the folder holding only the ffmpeg Row-Bot
    downloaded, which Cua's screen recording needs on Windows (F3).
    """

    source = dict(os.environ if environ is None else environ)
    common = {"PATH", "Path", "HOME", "USERPROFILE", "TMP", "TEMP", "TMPDIR", "LANG", "LC_ALL"}
    windows = {"SystemRoot", "WINDIR", "COMSPEC", "APPDATA", "LOCALAPPDATA", "SESSIONNAME"}
    desktop = {"DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"}
    allowed = common | windows | desktop
    result = {key: str(value) for key, value in source.items() if key in allowed and value is not None}
    result.update(CUA_TELEMETRY_OFF)
    result["ROW_BOT_CUA_SESSION_ID"] = str(session_id)
    if path_prefix:
        key = next((name for name in ("PATH", "Path") if name in result), "PATH")
        result[key] = path_prefix + (os.pathsep + result[key] if result.get(key) else "")
    return result


def _trim(value: Any, most: int = MAX_FIELD_CHARS) -> str:
    text = str(value or "")
    return text[:most]


def _bounds(frame: Any) -> tuple[float, float, float, float] | None:
    source = frame if isinstance(frame, dict) else {}
    try:
        values = (
            float(source.get("x") or 0),
            float(source.get("y") or 0),
            float(source.get("w") or source.get("width") or 0),
            float(source.get("h") or source.get("height") or 0),
        )
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(value) and abs(value) <= MAX_GEOMETRY_ABS for value in values):
        return None
    if values[2] < 0 or values[3] < 0:
        return None
    return values


def _decode_image(data: str, mime: str) -> tuple[bytes, int, int]:
    if mime not in ALLOWED_IMAGE_MIME:
        raise ValueError(f"Unsupported Cua image type: {mime or 'missing'}")
    try:
        decoded = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Cua returned a malformed image") from exc
    if len(decoded) > MAX_IMAGE_BYTES:
        raise ValueError("Cua's screenshot is larger than 8 MiB")
    magic = b"\x89PNG\r\n\x1a\n" if mime == "image/png" else b"\xff\xd8\xff"
    if not decoded.startswith(magic):
        raise ValueError("Cua's screenshot type and content don't agree")
    from PIL import Image

    with Image.open(io.BytesIO(decoded)) as image:
        width, height = image.size
        if (image.format or "").upper() != ("PNG" if mime == "image/png" else "JPEG"):
            raise ValueError("Cua's screenshot type and content don't agree")
    if width <= 0 or height <= 0 or max(width, height) > MAX_IMAGE_DIMENSION:
        raise ValueError("Cua's screenshot size is out of range")
    return decoded, int(width), int(height)


def _flag(item: dict[str, Any], name: str) -> bool | None:
    return bool(item[name]) if name in item and item[name] is not None else None


_TREE_LINE = re.compile(r"^(?P<indent> *)- (?:\[(?P<index>\d+)\] )?(?P<role>\w+)")
_DIALOG_ROLES = frozenset({"window", "dialog", "sheet", "alert"})
_PLAIN_TEXT = frozenset({"text", "statictext"})
_TOOLTIP_ROLES = frozenset({"tooltip", "helptag"})


_TEXT_LINE = re.compile(r'^(?:\[\d+\] )?(?:AXStaticText|Text)(?: =)? "(?P<words>.*?)"(?:$| [=\[(])', re.DOTALL)
# A window with more controls than this isn't a message box: its text is the app's own pages.
_MESSAGE_CONTROLS = 12
_SAYS_CHARS = 300


def _tree_rows(tree: Any) -> list[str]:
    """Cua's text tree, a control a row: a name of several lines (a message's) stays with its control."""

    rows: list[str] = []
    for line in str(tree or "").splitlines():
        if rows and _TREE_LINE.match(line) is None:
            rows[-1] += "\n" + line
        else:
            rows.append(line)
    return rows


def _read_dialogs(rows: list[str]) -> tuple[set[int], list[str]]:
    """The elements from a dialog open inside the window on, and what it says: only Cua's text tree names what
    holds them. The first row is the window itself; a Store app's window holds one more of the same name."""

    found: set[int] = set()
    says: list[str] = []
    dialog = -1  # the open dialog's indent
    window, *lines = rows or [""]
    for line in lines:
        match = _TREE_LINE.match(line)
        if match is None:
            continue
        indent = len(match["indent"])
        if dialog >= 0 and indent <= dialog:
            dialog = -1
        if dialog < 0 and match["role"].casefold().removeprefix("ax") in _DIALOG_ROLES and line.strip() != window:
            dialog = indent
        elif dialog >= 0:
            if match["index"]:
                found.add(int(match["index"]))
            says.append(line)
    return found, says


_ADDRESSED = re.compile(r"(?:to|cc|bcc):\s*\S", re.IGNORECASE)


def _loose(rows: list[str]) -> tuple[tuple[int, str], ...]:
    """The plain words that may count what a window leaves out ("+3 more") or name a message's recipients ("Cc: Sam
    Example"), which Cua gives only in its tree."""

    found: list[tuple[int, str]] = []
    before = -1
    for row in rows:
        line = _TREE_LINE.match(row)
        if line is not None and line["index"]:
            before = int(line["index"])
            continue
        match = _TEXT_LINE.match(row.lstrip(" ").removeprefix("- "))
        words = " ".join(match["words"].split()) if match else ""
        if _ADDRESSED.match(words) or (len(words) <= 40 and any(character.isdigit() for character in words)):
            found.append((before, words))
    return tuple(found)


def _says(rows: list[str], labels: set[str]) -> str:
    """The plain text among *rows*, less what a control's own name says already (a button's holds its label)."""

    words: list[str] = []
    for row in rows:
        match = _TEXT_LINE.match(row.lstrip(" ").removeprefix("- "))
        text = " ".join(match["words"].split()) if match else ""
        if text and text not in words and text.casefold() not in labels:
            words.append(text)
    said = " ".join(words)
    return said if len(said) <= _SAYS_CHARS else said[:_SAYS_CHARS - 1].rstrip() + "…"


def parse_cua_result(result: Any) -> CuaResponse:
    raw = result if isinstance(result, RawCallResult) else raw_call_result(result)
    texts: list[str] = []
    image_bytes: bytes | None = None
    image_mime = ""
    width = height = 0
    for block in raw.content:
        if block.kind == "image" or block.data:
            if image_bytes is None:
                image_bytes, width, height = _decode_image(block.data, block.mime_type)
                image_mime = block.mime_type
        elif block.text:
            texts.append(_trim(block.text))
    structured = raw.structured_content if isinstance(raw.structured_content, dict) else {}
    elements: list[CuaElement] = []
    seen: set[int] = set()
    rows = structured.get("elements") if isinstance(structured.get("elements"), list) else []
    tree = _tree_rows(structured.get("tree_markdown"))
    in_dialogs, dialog_rows = _read_dialogs(tree)
    for item in rows[:MAX_ELEMENTS]:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("element_index"))
        except (TypeError, ValueError):
            continue
        bounds = _bounds(item.get("frame"))
        if index < 0 or index in seen or bounds is None:
            continue
        seen.add(index)
        elements.append(CuaElement(
            index=index,
            role=_trim(item.get("role")),
            label=_trim(item.get("label")),
            value=_trim(item.get("value"), MAX_VALUE_CHARS),
            bounds=bounds,
            enabled=_flag(item, "enabled"),
            in_web_content=bool(item.get("in_web_content")),
            in_dialog=index in in_dialogs,
            password=item.get("is_password") is True,
        ))
    controls = [element for element in elements if element.role.casefold().removeprefix("ax") not in _PLAIN_TEXT]
    if not dialog_rows and len(controls) <= _MESSAGE_CONTROLS and not any(item.in_web_content for item in elements):
        dialog_rows = tree  # A message box is a window of its own on Windows.
    error = structured.get("error") if isinstance(structured.get("error"), dict) else {}
    error_code = str(error.get("code") or structured.get("error_code")
                     or (structured.get("code") if raw.is_error else "") or "")
    return CuaResponse(
        text="\n".join(texts),
        structured=dict(structured),
        image_bytes=image_bytes,
        image_mime=image_mime,
        image_width=width,
        image_height=height,
        elements=tuple(elements),
        says=_says(dialog_rows, {" ".join(element.label.split()).casefold() for element in controls}),
        loose=_loose(tree),
        tooltip=not controls and any(
            (match := _TREE_LINE.match(row)) is not None and match["role"].casefold().removeprefix("ax") in _TOOLTIP_ROLES
            for row in tree),
        is_error=bool(raw.is_error),
        error_code=error_code.strip().casefold().replace("-", "_"),
    )


# Cua's log line: "<time> WARN|ERROR <target>: <message>", coloured when it thinks it writes to a terminal.
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")
_CUA_LOG_LINE = re.compile(r"^\S+\s+(WARN|ERROR)\s+([A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z0-9_]+)*):")
# Lines kept for each target from one Cua process; then one line that the rest were left out.
MOST_CUA_LOG_LINES = 5
_WORD = {"WARN": "warning", "ERROR": "error"}


def cua_log_line(line: str) -> tuple[str, str] | None:
    """A Cua stderr line's level and the code that wrote it, if it is a warning or an error.

    The message is never kept: it can name a window or hold what is on the screen."""

    found = _CUA_LOG_LINE.match(_COLOUR.sub("", line).strip())
    if found is None or len(found.group(2)) > 100:
        return None
    return found.group(1), found.group(2)


class CuaLog:
    """Cua's own warnings and errors in Row-Bot's log (S12): ``stream`` is Cua's stderr.

    Only the level and the code that wrote each line are logged, never its text, and at most
    ``MOST_CUA_LOG_LINES`` lines for each from one Cua process."""

    def __init__(self) -> None:
        read_end, write_end = os.pipe()
        self.stream = os.fdopen(write_end, "w", encoding="utf-8")
        self.thread = threading.Thread(target=self._read, args=(os.fdopen(read_end, encoding="utf-8",
                                                                          errors="replace"),),
                                       name="cua-log", daemon=True)
        self.thread.start()

    @staticmethod
    def _read(source: Any) -> None:
        counts: dict[tuple[str, str], int] = {}
        with source:
            for line in source:
                kept = cua_log_line(line)
                if kept is None:
                    continue
                level, target = kept
                counts[kept] = counts.get(kept, 0) + 1
                severity = logging.ERROR if level == "ERROR" else logging.WARNING
                if counts[kept] <= MOST_CUA_LOG_LINES:
                    logger.log(severity, "Cua Driver %s in %s", _WORD[level], target)
                elif counts[kept] == MOST_CUA_LOG_LINES + 1:
                    logger.log(severity, "Cua Driver: further %ss in %s are not logged", _WORD[level], target)


class _LoggedCuaSession:
    """A Cua connection whose stderr goes to a ``CuaLog``."""

    def __init__(self, session: Any) -> None:
        self._session = session

    def open(self) -> None:
        log = CuaLog()
        self._session.errlog = log.stream
        try:
            self._session.open()
        finally:
            # Cua holds its own copy: closing Row-Bot's end now ends the reader when Cua exits.
            self._session.errlog = None
            log.stream.close()

    def call_raw(self, tool_name: str, arguments: dict[str, Any] | None = None, *,
                 timeout: float | None = None) -> Any:
        return self._session.call_raw(tool_name, arguments, timeout=timeout)

    def close(self) -> None:
        self._session.close()


class CuaClient:
    """One private Cua MCP connection with a hard tool allowlist."""

    def __init__(
        self,
        executable: str | Path,
        *,
        session_id: str | None = None,
        transport_factory: Callable[[str, str, dict[str, str]], CuaTransport] | None = None,
        contract_version: str = "0.64.4",
    ) -> None:
        self.executable = str(Path(executable))
        self.session_id = session_id or f"row-bot-{uuid.uuid4().hex}"
        self._transport_factory = transport_factory or self._default_transport
        self.launch_profile = cua_launch_profile()
        self.contract_version = str(contract_version)
        self._transport: CuaTransport | None = None
        self._pid = 0
        # A folder to put first on Cua's PATH (the screen recording's ffmpeg); empty for every other client.
        self.path_prefix = ""

    def _default_transport(self, executable: str, _session_id: str, env: dict[str, str]) -> CuaTransport:
        return _LoggedCuaSession(PrivateMcpSession(command=executable, args=list(self.launch_profile.argv), env=env,
                                                   timeout=120.0))

    @property
    def started(self) -> bool:
        return self._transport is not None

    def start(self) -> None:
        if self._transport is not None:
            return
        transport = self._transport_factory(
            self.executable, self.session_id, build_cua_environment(self.session_id, path_prefix=self.path_prefix),
        )
        transport.open()
        self._transport = transport
        try:
            self.call_internal("start_session", {"session": self.session_id, "cursor_motion": QUICK_CURSOR})
        except BaseException:
            self.close()
            raise

    def process_id(self) -> int:
        """The Cua Driver process this client started (Windows lets it bring a window forward when Row-Bot's own
        window allows it): a process this one started, running this executable with this client's session in its
        environment; 0 when there is none, or it can't be told."""

        if self._transport is None:
            return 0
        if self._pid:
            return self._pid
        try:
            import psutil

            executable = os.path.normcase(os.path.realpath(self.executable))
            for child in psutil.Process().children(recursive=True):
                try:
                    if (os.path.normcase(os.path.realpath(child.exe())) == executable
                            and child.environ().get("ROW_BOT_CUA_SESSION_ID") == self.session_id):
                        self._pid = int(child.pid)
                        break
                except psutil.Error:
                    continue
        except Exception as exc:
            logger.debug("Couldn't find Cua Driver's process (%s)", type(exc).__name__)
        return self._pid

    def close(self, *, graceful: bool = True) -> None:
        transport = self._transport
        self._transport = None
        self._pid = 0
        if transport is None:
            return
        if graceful:
            try:
                transport.call_raw("end_session", {"session": self.session_id})
            except Exception:
                pass
        transport.close()

    def _call(self, tool_name: str, arguments: dict[str, Any]) -> CuaResponse:
        if self._transport is None:
            self.start()
        assert self._transport is not None
        if tool_name in READ_TOOLS:  # A read that doesn't answer in time raises TimeoutError.
            return parse_cua_result(self._transport.call_raw(tool_name, arguments, timeout=READ_TIMEOUT_SECONDS))
        return parse_cua_result(self._transport.call_raw(tool_name, arguments))

    def call(self, tool_name: str, arguments: dict[str, Any] | None = None) -> CuaResponse:
        """One reviewed window, picture or input tool."""

        if tool_name not in ACTION_TOOLS:
            raise PermissionError(f"Cua tool is not allowlisted: {tool_name}")
        safe = dict(arguments or {})
        safe.setdefault("session", self.session_id)
        return self._call(tool_name, safe)

    def call_internal(self, tool_name: str, arguments: dict[str, Any] | None = None) -> CuaResponse:
        if tool_name not in INTERNAL_TOOLS:
            raise PermissionError(f"Cua internal tool is not allowlisted: {tool_name}")
        return self._call(tool_name, dict(arguments or {}))

    def call_recording(self, tool_name: str, arguments: dict[str, Any] | None = None) -> CuaResponse:
        """Service-only screen recording (F2), on a client of its own.

        Starting always records video into one folder the recording service
        chose; stopping and reading the state take no arguments.
        """

        if tool_name not in RECORDING_TOOLS:
            raise PermissionError(f"Cua recording tool is not approved: {tool_name}")
        if tool_name == "start_recording":
            args = dict(arguments or {})
            output_dir = args.get("output_dir")
            if set(args) != {"output_dir"} or not isinstance(output_dir, str) or not Path(output_dir).is_absolute():
                raise PermissionError("Cua recording needs exactly one absolute output folder")
            safe: dict[str, Any] = {"output_dir": output_dir, "record_video": True}
        else:
            safe = {}
        return self._call(tool_name, safe)


def default_client() -> CuaClient:
    """A client for the installed, reviewed Cua Driver; raises ``RuntimeError`` with the reason."""

    from row_bot.computer_use.readiness import ReadinessCode, load_cua_manifest, readiness

    state = readiness(enabled=True)
    if state.code not in {ReadinessCode.READY, ReadinessCode.DEGRADED}:
        raise RuntimeError(state.message)
    return CuaClient(state.executable, contract_version=str(load_cua_manifest()["version"]))
