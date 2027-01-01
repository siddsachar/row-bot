"""Isolated MCP server runtime and dynamic LangChain tool wrappers."""

from __future__ import annotations

import asyncio
import collections
import concurrent.futures
import contextvars
import copy
import contextlib
import datetime as _dt
import hashlib
import json
import logging
import os
import re
import threading
import time
import traceback
import uuid
from pathlib import Path
from contextlib import AsyncExitStack
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable, Iterable
from urllib.parse import urlsplit

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ConfigDict, Field, create_model

from row_bot.application.live_updates import publish as _publish_live
from row_bot.cancellation import current_cancellation_scope, never_began
from row_bot.mcp_client import config as mcp_config
from row_bot.mcp_client.logging import log_event, redact
from row_bot.windows_start_paths import check_start
from row_bot.mcp_client.requirements import apply_managed_runtime_env, missing_command_message, resolve_command
from row_bot.mcp_client.results import normalize_call_result
from row_bot.integrations import permissions
from row_bot.integrations.presets import locked as recorded_locked
from row_bot.mcp_client.safety import (asks_first, classify_tool_effect, hints, is_destructive_tool, moves_money,
                                       prefixed_tool_name, saved_hints,
                                       sanitize_name_component, saved_schema_digest, schema_digest, server_title)

logger = logging.getLogger(__name__)

# The MCP SDK, bound by _load_sdk below; None while it isn't loaded.
ClientSession: Any = None
StdioServerParameters: Any = None
stdio_client: Any = None
streamablehttp_client: Any = None
sse_client: Any = None
_SDK_SESSION: Any = None
_AppsSession: Any = None
# Why the installed SDK didn't import (a start-up race on a slow disk, RM4), and when: it's tried again on use.
_sdk_failure: BaseException | None = None
_sdk_failed_at = 0.0
_SDK_RETRY_SECONDS = 30.0
_sdk_lock = threading.Lock()
# The SDK logs each server's session id at INFO; ids stay out of Row-Bot's logs.
logging.getLogger("mcp.client.streamable_http").setLevel(logging.WARNING)


class _TransportLog(logging.Filter):
    """The SDK's own transport errors carry the request URL, which can hold a key the person gave for
    the address: only that something failed is logged. Row-Bot's own failure line is redacted."""
    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING and not getattr(record, "row_bot_withheld", False):
            record.row_bot_withheld = True
            kind = record.exc_info[0].__name__ if record.exc_info and record.exc_info[0] else ""
            record.msg = "MCP transport error" + (f" ({kind})" if kind else "") + "; details withheld."
            record.args, record.exc_info, record.exc_text = (), None, None
        return True


for _name in ("mcp.client.streamable_http", "mcp.client.sse"):
    if not any(type(item).__name__ == "_TransportLog" for item in logging.getLogger(_name).filters):  # Once, even reloaded.
        logging.getLogger(_name).addFilter(_TransportLog())


@dataclass
class McpToolInfo:
    server_name: str
    name: str
    prefixed_name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    enabled: bool = False
    destructive: bool = False
    requires_approval: bool = False
    source: dict[str, Any] = field(default_factory=dict)
    effect: str = ""
    title: str = ""  # The tool's own readable title, when the server gives one.
    ui: str = ""  # The ``ui://`` view it declares (MCP Apps), if any.
    visibility: tuple[str, ...] = ("model", "app")  # Who may call it: the agent ("model"), its view ("app").
    locked: bool = False  # Asks every time in every approval mode: destructive, unknown effect, or recorded so.
    annotations: dict[str, bool] = field(default_factory=dict)  # Its readOnlyHint/destructiveHint, kept with its catalog.
    spends: str = ""  # What using it costs, in words, when its app's reviewed way says it uses credits.
    says: str = ""  # What its card says about credits: ``spends``, or that it may use them (no rule follows from that).
    once: bool = False  # It asks only about those credits, so a yes covers it for the rest of the chat.


@dataclass(frozen=True)
class Cost:
    """How an app tool that uses the account's credits asks: ``says`` on its card, ``once`` in each chat or every
    time, and whether it also ``changes`` something there."""
    says: str
    once: bool = False
    changes: bool = False


@dataclass
class McpServerStatus:
    name: str
    enabled: bool = False
    status: str = "disabled"
    transport: str = "stdio"
    tool_count: int = 0
    enabled_tool_count: int = 0
    destructive_tool_count: int = 0
    last_error: str = ""
    last_connected_at: str = ""
    last_discovered_at: str = ""
    source: dict[str, Any] = field(default_factory=dict)
    # How the tools differ from the accepted ones ({"added", "removed", "changed"} counts); empty when they don't.
    tools_changed: dict[str, int] = field(default_factory=dict)
    # When the server offers more tools than Row-Bot reads (_list_pages' bounds): how many it read.
    tools_more: int = 0
    title: str = ""  # What the server calls itself, cleaned; only ever a name to show.
    start_problem: str = ""  # Why its last start ended, when Row-Bot knows (START_PROBLEMS).
    untried: bool = False  # Turned on since this was written, and not started again yet: an old failure says nothing.


# Its files aren't as reviewed; one couldn't be read; checking them took too long; the person stopped it; it
# didn't answer in time.
START_PROBLEMS = {"files_changed", "files_unreadable", "check_too_long", "check_stopped", "no_answer", "settings_left_out"}
_loop: asyncio.AbstractEventLoop | None = None
_thread: threading.Thread | None = None
_runtime_lock = threading.RLock()
_servers: dict[str, "McpServerRuntime"] = {}
_catalog: dict[str, dict[str, McpToolInfo]] = {}
# Local app programs this runtime starts are recorded (pid and creation time) so that a later Row-Bot,
# after a crash, stops the ones it provably owned (owned_processes).
APP_PROCESSES = "app-processes.json"
_spawning: contextvars.ContextVar["McpServerRuntime | None"] = contextvars.ContextVar("mcp_spawning", default=None)
# Every chat tool name this runtime gave an agent -> (server, the server's own tool or helper name). Which
# app a step belongs to is read only from here or the discovered catalog, never guessed from a name.
_issued: dict[str, tuple[str, str]] = {}
_statuses: dict[str, McpServerStatus] = {}
_stderr_tails: dict[str, list[str]] = {}  # What a server that failed to start last wrote, secrets masked (F22).


# A web app that had connected and lost its connection (U193) is connected again when it is next used, and once by
# itself some minutes later. Tries are spaced, each wait twice the last, so an app that stays away or drops every call
# never loops; after a few that failed the person is told. Nothing here ever repeats a call.
_RECONNECT_FIRST_WAIT, _RECONNECT_LONGEST_WAIT = 30.0, 600.0
_RECONNECT_BY_ITSELF = 300.0
_RECONNECT_STEADY = 600.0  # Connected this long, its next loss is a new one.
_RECONNECT_TOLD_AFTER = 3
_WEB_TRANSPORTS = {"streamable_http", "http", "streamable-http", "sse"}
_reconnect_clock = time.monotonic


@dataclass
class _Lost:
    """One app's lost connection: which one, how often it was tried again, and when it may be next."""
    runtime: "McpServerRuntime"
    tries: int = 0
    failed: int = 0  # In a row.
    next_at: float = 0.0


_lost: dict[str, _Lost] = {}  # Kept while its new connection is up, so that one lost soon again still waits.


class _StderrTail:
    """The last lines a stdio program writes to stderr, so a failed start can say why (F22)."""

    def __init__(self) -> None:
        read_fd, write_fd = os.pipe()
        self.stream = os.fdopen(write_fd, "w")  # The program's stderr; this process never writes to it.
        self._lines: collections.deque[str] = collections.deque(maxlen=40)
        self._thread = threading.Thread(target=self._read, args=(os.fdopen(read_fd, "rb"),), daemon=True,
                                        name="mcp-stderr")
        self._thread.start()

    def _read(self, pipe) -> None:
        with pipe, contextlib.suppress(OSError, ValueError):
            while chunk := pipe.readline(4096):  # A line without an end is read in bounded pieces.
                self._lines.append(chunk.decode("utf-8", "replace").rstrip()[:300])

    def release(self) -> None:
        """The program holds its own copy; closing this one lets the program's exit end the tail."""
        with contextlib.suppress(OSError):
            self.stream.close()

    def lines(self, wait: float = 0.0) -> list[str]:
        self._thread.join(wait)
        return list(self._lines)


def _launch_values(cfg: dict) -> list[str]:
    """What a server starts with that may be a key: every variable and header value, and each argument that
    looks like one or follows (or is given to) a flag named like one, since a key can go on a command line."""
    from row_bot.integrations.inputs import secret_segment, secretish
    values = [str(value) for field in ("env", "headers") for value in (cfg.get(field) or {}).values()]
    flag = ""
    for arg in map(str, cfg.get("args") or []):
        name, given, value = arg.partition("=")
        if secretish(flag.lstrip("-")) or (given and secretish(name.lstrip("-"))) or secret_segment(value or name):
            values.append(value if given else arg)
        flag = arg if arg.startswith("-") and not given else ""
    return [value for value in values if len(value) >= 4]


def stderr_tails() -> dict[str, list[str]]:
    """By server name: what each server that failed to start last wrote, its secrets masked."""
    with _runtime_lock:
        return {name: list(lines) for name, lines in _stderr_tails.items()}


def _failure(exc: BaseException) -> str:
    """An error's text, including what failed inside a task group (a refused sign-in often does)."""
    parts, pending = [], [exc]
    while pending and len(parts) < 8:
        current = pending.pop(0)
        parts.append(str(current) if current is exc else type(current).__name__ + ": " + str(current))
        pending += list(getattr(current, "exceptions", ()))
    return " | ".join(parts)[:2000] or ("It didn't answer in time" if isinstance(exc, TimeoutError) else type(exc).__name__)


def _start_problem(exc: BaseException) -> str:
    """Which of START_PROBLEMS ended a start, or "" for any other error."""
    from row_bot.mcp_client import package_check
    from row_bot.mcp_client.recipe_values import LEFT_OUT
    code = str(exc) if isinstance(exc, ValueError) else ""
    if isinstance(exc, TimeoutError):
        return "no_answer"
    if code == package_check.CHANGED or code.startswith("package_") or code == "unsafe_package_path":
        return "files_changed"
    return {LEFT_OUT: "settings_left_out", package_check.UNREADABLE: "files_unreadable", package_check.TOO_LONG: "check_too_long"}.get(code, "")


def _get_effective_config() -> dict[str, Any]:
    cfg = mcp_config.get_config()
    try:
        from row_bot.plugins.mcp import with_plugin_mcp_servers

        return with_plugin_mcp_servers(cfg)
    except Exception as exc:
        logger.debug("Plugin MCP overlay skipped: %s", exc, exc_info=True)
        return cfg


def _get_effective_server_config(name: str) -> dict[str, Any]:
    servers = _get_effective_config().get("servers", {})
    server = servers.get(name, {}) if isinstance(servers, dict) else {}
    return dict(server) if isinstance(server, dict) else {}


class McpStdioCommandNotFound(RuntimeError):
    pass


class PrivateMcpSession:
    """Dedicated stdio MCP connection that never enters the MCP catalog.

    This is for reviewed internal adapters such as Computer Use.  It reuses
    Row-Bot's MCP loop and SDK transport while deliberately skipping config,
    discovery, status, dynamic tool wrapping, and generic model exposure.
    """

    def __init__(
        self,
        *,
        command: str,
        args: list[str] | tuple[str, ...] = (),
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout: float = 120.0,
        errlog: Any = None,
    ) -> None:
        self.command = str(command)
        self.args = tuple(str(arg) for arg in args)
        self.env = dict(env or {})
        self.cwd = cwd
        self.timeout = float(timeout)
        # Where the server's stderr goes (a file the child inherits); None: Row-Bot's own stderr.
        self.errlog = errlog
        self._session: Any = None
        self._exit_stack: AsyncExitStack | None = None
        self._session_lock: asyncio.Lock | None = None

    async def _open_async(self) -> None:
        if not sdk_available() or StdioServerParameters is None or stdio_client is None:
            raise RuntimeError(sdk_problem() or "Python package 'mcp' with stdio support is not installed")
        if self._session is not None:
            return
        check_start("this MCP server", program=self.command, folder=self.cwd)
        stack = AsyncExitStack()
        try:
            params = StdioServerParameters(
                command=self.command,
                args=list(self.args),
                env=dict(self.env),
                cwd=self.cwd,
            )
            client = stdio_client(params) if self.errlog is None else stdio_client(params, errlog=self.errlog)
            read_stream, write_stream = await stack.enter_async_context(client)
            session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
            await asyncio.wait_for(session.initialize(), timeout=min(self.timeout, 30.0))
        except BaseException:
            with contextlib.suppress(Exception):
                await stack.aclose()
            raise
        self._exit_stack = stack
        self._session = session
        self._session_lock = asyncio.Lock()

    def open(self) -> None:
        _schedule(self._open_async()).result(timeout=min(self.timeout, 35.0))

    async def _call_raw_async(self, tool_name: str, arguments: dict[str, Any], *,
                              deadline: float | None = None) -> Any:
        if self._session is None or self._session_lock is None:
            raise RuntimeError("Private MCP session is not connected")
        deadline = deadline if deadline is not None else time.monotonic() + self.timeout
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("MCP deadline expired")
        async with asyncio.timeout(remaining):
            async with self._session_lock:
                if time.monotonic() >= deadline:
                    raise TimeoutError("MCP deadline expired")
                if self._session is None:
                    raise RuntimeError("Private MCP session is not connected")
                return await self._session.call_tool(str(tool_name), dict(arguments or {}))

    def call_raw(self, tool_name: str, arguments: dict[str, Any] | None = None, *,
                 timeout: float | None = None) -> Any:
        """Return the SDK CallToolResult without generic text normalization. *timeout*: this call's own
        deadline in seconds, instead of the session's."""

        scope = current_cancellation_scope()
        if scope is not None and scope.is_cancelled():
            raise concurrent.futures.CancelledError()
        deadline = time.monotonic() + (self.timeout if timeout is None else float(timeout))
        future = _schedule(self._call_raw_async(tool_name, dict(arguments or {}), deadline=deadline))
        unregister = scope.register(self.close, "private_mcp.close") if scope is not None else None
        try:
            while True:
                if scope is not None and scope.is_cancelled():
                    future.cancel()
                    raise concurrent.futures.CancelledError()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    future.cancel()
                    raise concurrent.futures.TimeoutError()
                try:
                    return future.result(timeout=min(0.1, remaining))
                except concurrent.futures.TimeoutError:
                    continue
        finally:
            if unregister is not None:
                unregister()

    async def _close_async(self) -> None:
        self._session = None
        self._session_lock = None
        stack = self._exit_stack
        self._exit_stack = None
        if stack is not None:
            with contextlib.suppress(Exception):
                await stack.aclose()

    def close(self) -> None:
        if self._session is None and self._exit_stack is None:
            return
        future = _schedule(self._close_async())
        with contextlib.suppress(Exception):
            future.result(timeout=5.0)


class _GenericArgs(BaseModel):
    """Fallback for complex schemas: accept a JSON object as kwargs."""

    model_config = ConfigDict(extra="allow")


class _ResourceReadArgs(BaseModel):
    uri: str = Field(description="Resource URI to read from the MCP server.")


class _PromptGetArgs(BaseModel):
    name: str = Field(description="Prompt name to retrieve from the MCP server.")
    arguments: dict[str, Any] | None = Field(default=None, description="Optional prompt arguments.")


def _now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


def _load_sdk() -> None:
    """Import the MCP SDK. Not installed: MCP stays off. Installed but failing: logged, and tried again on use."""
    global ClientSession, StdioServerParameters, stdio_client, streamablehttp_client, sse_client
    global _SDK_SESSION, _AppsSession, _sdk_failure, _sdk_failed_at
    try:
        from mcp import ClientSession as session, StdioServerParameters as stdio_parameters
        from mcp.client.sse import sse_client as sse
        from mcp.client.stdio import stdio_client as stdio
        from mcp.client.streamable_http import streamablehttp_client as streamable_http
    except Exception as exc:
        _sdk_failure, _sdk_failed_at = (exc if _sdk_installed() else None), time.monotonic()
        if _sdk_failure is not None:
            logger.warning("The MCP SDK is installed but didn't load; it is tried again when used", exc_info=exc)
        return
    StdioServerParameters, stdio_client, streamablehttp_client, sse_client = stdio_parameters, stdio, streamable_http, sse
    _SDK_SESSION, _AppsSession, _sdk_failure = session, _apps_session_type(session), None
    ClientSession = session


def _sdk_installed() -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec("mcp") is not None
    except (ImportError, ValueError):
        return False


def _retry_sdk() -> bool:
    """Import again an installed SDK that failed to load; whether this call loaded it."""
    with _sdk_lock:
        if ClientSession is not None or _sdk_failure is None:
            return False
        _load_sdk()
        return ClientSession is not None


def sdk_available() -> bool:
    """Whether the MCP SDK is loaded. One installed that failed to load is tried again, every 30 s at most;
    once it loads, the enabled servers start as they would have at start-up."""
    if ClientSession is None and _sdk_failure is not None and time.monotonic() - _sdk_failed_at >= _SDK_RETRY_SECONDS:
        if _retry_sdk():
            logger.info("The MCP SDK loaded on a later try; starting the enabled servers")
            threading.Thread(target=discover_enabled_servers, name="mcp-sdk-loaded", daemon=True).start()
    return ClientSession is not None


def sdk_state() -> str:
    """The SDK is available, failed (installed but didn't load) or missing (not installed, and only then)."""
    if sdk_available():
        return "available"
    return "failed" if _sdk_failure is not None else "missing"


def sdk_problem() -> str:
    """Why MCP can't run, in the words its state allows; empty while it can."""
    return {"failed": "The MCP SDK didn't load. Restart Row-Bot to try again",
            "missing": "Python package 'mcp' is not installed"}.get(sdk_state(), "")


def _resolve_stdio_command(command: str, env: dict[str, str]) -> tuple[str, dict[str, str], bool]:
    """The program to start, the environment it was found with, and whether Row-Bot downloaded it (its Node.js or uv)
    rather than finding it on this computer. *env* itself stays as it is."""
    expanded = os.path.expandvars(os.path.expanduser(command.strip()))
    if not expanded:
        raise RuntimeError("stdio MCP server requires a command")
    resolved, resolved_env, missing = resolve_command(expanded, env)
    if resolved:
        return resolved, dict(resolved_env), resolved_env is not env
    raise McpStdioCommandNotFound(missing_command_message(command, missing))


def _ensure_loop() -> asyncio.AbstractEventLoop:
    global _loop, _thread
    with _runtime_lock:
        if _loop is not None:
            if _thread is not None and _thread.is_alive() and not _loop.is_closed():
                return _loop
            if _servers:
                raise RuntimeError("MCP runtime cleanup is incomplete")
        loop = _loop = asyncio.new_event_loop()

        def _run() -> None:
            asyncio.set_event_loop(loop)
            loop.run_forever()

        _thread = threading.Thread(target=_run, name="Row-Bot-MCP-Runtime", daemon=True)
        _thread.start()
        return _loop


def _schedule(coro: Any) -> concurrent.futures.Future:
    return asyncio.run_coroutine_threadsafe(coro, _ensure_loop())


def _future_result_with_generation_cancellation(
    future: concurrent.futures.Future,
    *,
    timeout: float,
    stopped_message: str,
    label: str,
) -> str:
    scope = current_cancellation_scope()
    if scope is None:
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise
    if scope.is_cancelled():
        future.cancel()
        return stopped_message
    unregister = scope.register(future.cancel, label)
    try:
        deadline = time.monotonic() + timeout
        while True:
            if scope.is_cancelled():
                future.cancel()
                return stopped_message
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                future.cancel()
                raise concurrent.futures.TimeoutError()
            try:
                return future.result(timeout=min(0.1, remaining))
            except concurrent.futures.TimeoutError:
                continue
            except concurrent.futures.CancelledError:
                if scope.is_cancelled():
                    return stopped_message
                raise
    finally:
        unregister()


def _problem(status: McpServerStatus) -> tuple:
    """What an app's Monitor and Apps problems are read from: on, its state, why it failed, changed tools."""
    return status.enabled, status.status, status.last_error, status.untried, dict(status.tools_changed)


_FAILURES = {"failed", "error", "sdk_missing", "dependency_missing"}


def _told(status: McpServerStatus, *, on: bool = True) -> dict[str, Any]:
    """An app's last status as it is told now: one that failed before it was turned off, or on again, hasn't failed
    since. What it left running (``cleanup_incomplete``) is still said."""
    told = status.__dict__.copy()
    if (told.get("untried") or not on) and str(told.get("status")) in _FAILURES:
        told.update(status="not_started" if on else "disabled", last_error="", start_problem="")
    return told


def turned_on(names: Iterable[str] = (), *, plugin_id: str = "") -> None:
    """The person turned these apps (or this package's) on: how they failed before no longer counts. This takes no
    lock: the one saving holds the settings' or the packages' lock, and the runtime's comes before those."""
    wanted = set(names)
    for name, status in list(_statuses.items()):
        if name in wanted or (plugin_id and status.source.get("plugin_id") == plugin_id):
            status.untried = True


# A list (tools, resources, prompts) a server pages with nextCursor is read to its end, within these bounds: the
# SDK reads one page a call. Past them Row-Bot keeps what it read, and an app's page says so.
_LIST_PAGES = 50
_LIST_ITEMS = 1000  # As many tools as accepting an app's tools takes.
_LIST_TEXT = 384 * 1024  # Their names and descriptions, so that what was read always fits what is accepted.
_CURSOR_CHARS = 2048


class McpListError(RuntimeError):
    """A server's list Row-Bot can't read to its end."""


async def _list_pages(list_page: Callable[..., Awaitable[Any]], kind: str) -> tuple[list[Any], int, bool]:
    """Every page of a server's list of *kind*: (items, pages read, whether it offers more than was read).

    The caller's timeout covers all the pages. A repeated or oversized cursor is an error: half a list is
    never passed off as all of it."""
    items: list[Any] = []
    pages, text, seen = 0, 0, set()
    params: dict[str, Any] = {}
    while True:
        result = await list_page(**params)
        pages += 1
        for item in result if isinstance(result, list) else getattr(result, kind, None) or []:
            text += len(json.dumps([str(_tool_attr(item, key, default="") or "") for key in ("name", "description")]))
            if len(items) >= _LIST_ITEMS or text > _LIST_TEXT:
                return items, pages, True
            items.append(item)
        cursor = None if isinstance(result, list) else getattr(result, "nextCursor", None)
        if not cursor:
            return items, pages, False
        if not isinstance(cursor, str) or len(cursor) > _CURSOR_CHARS or cursor in seen:
            raise McpListError(f"Its list of {kind} doesn't end properly (after page {pages}), so Row-Bot stopped "
                               "reading it. The app's publisher needs to fix this.")
        if pages >= _LIST_PAGES:
            return items, pages, True
        seen.add(cursor)
        from mcp import types
        params = {"params": types.PaginatedRequestParams(cursor=cursor)}


def _update_status(name: str, **updates: Any) -> None:
    with _runtime_lock:
        status = _statuses.get(name)
        before = _problem(status) if status else None
        if not status:
            server = _get_effective_server_config(name)
            status = McpServerStatus(
                name=name,
                enabled=bool(server.get("enabled")),
                transport=str(server.get("transport", "stdio")),
                source=dict(server.get("source") or {}),
            )
            _statuses[name] = status
        if "status" in updates:
            status.untried = False
        for key, value in updates.items():
            if hasattr(status, key):
                setattr(status, key, value)
        moved = _problem(status) != before
    if moved:
        _publish_live("monitor")  # An app connected, failed or stopped: Monitor reads its problems again.


def _tool_attr(tool: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if isinstance(tool, dict) and name in tool:
            return tool.get(name)
        if hasattr(tool, name):
            return getattr(tool, name)
    return default


UI_EXTENSION = "io.modelcontextprotocol/ui"
VIEW_MEDIA_TYPE = "text/html;profile=mcp-app"
MAX_VIEW_BYTES = 1024 * 1024


def _view_meta(tool: Any) -> tuple[str, tuple[str, ...]]:
    """A tool's MCP Apps view (``_meta.ui.resourceUri``, or the older flat ``ui/resourceUri``) and who may
    call it (``_meta.ui.visibility``: ``model``, ``app``); anything malformed means no view, callable by both."""
    meta = _tool_attr(tool, "meta", "_meta", default=None)
    if not isinstance(meta, dict):
        return "", ("model", "app")
    ui = meta.get("ui") if isinstance(meta.get("ui"), dict) else {}
    uri = ui.get("resourceUri", meta.get("ui/resourceUri"))
    view = uri if isinstance(uri, str) and uri.startswith("ui://") and len(uri) <= 512 and uri.isprintable() else ""
    raw = ui.get("visibility")
    visibility = tuple(v for v in ("model", "app") if isinstance(raw, list) and v in raw) or ("model", "app")
    return view, visibility


def _apps_session_type(session_type: Any) -> Any:
    class _AppsSession(session_type):  # type: ignore[misc, valid-type]
        """Says, when it connects, that Row-Bot can show an app's views (the MCP Apps extension), so a server
        may describe them. Whether a view is shown is still Row-Bot's and the person's choice."""

        async def send_request(self, request: Any, result_type: Any, *args: Any, **kwargs: Any) -> Any:
            from mcp import types
            root = getattr(request, "root", None)
            if isinstance(root, types.InitializeRequest) and _views_offered():
                capabilities = types.ClientCapabilities(**root.params.capabilities.model_dump(exclude_none=True),
                                                        extensions={UI_EXTENSION: {"mimeTypes": [VIEW_MEDIA_TYPE]}})
                request = types.ClientRequest(root.model_copy(
                    update={"params": root.params.model_copy(update={"capabilities": capabilities})}))
            return await super().send_request(request, result_type, *args, **kwargs)

    return _AppsSession


_load_sdk()


def _views_offered() -> bool:
    try:
        from row_bot.integrations import views
        return views.enabled()
    except Exception:
        return False


def _annotation_title(tool: Any) -> str:
    annotations = _tool_attr(tool, "annotations", default=None)
    return str(_tool_attr(annotations, "title", default="") or "") if annotations is not None else ""


def _accepted_tool_matches(server_cfg: dict, info: McpToolInfo) -> bool:
    """A previously accepted catalog never grants a newly deployed capability."""
    accepted = server_cfg.get("tools", {}).get("catalog")
    if not isinstance(accepted, dict):
        return True  # Existing legacy configurations retain their owner semantics.
    names = server_cfg.get("tools", {}).get("accepted_names", list(accepted))
    if type(names) is not list or info.name not in names:
        return False
    old = accepted.get(info.name)
    if not (isinstance(old, dict) and old.get("description") == info.description
            and saved_schema_digest(old) == schema_digest(info.input_schema)):
        return False
    # The server says exactly what it said then, so only Row-Bot's own reading of the tool may differ (an update taught
    # it GitLab's merge requests): the same tool. Today's reading and what was recorded both still make it ask.
    return old.get("effect") == info.effect or saved_hints(old.get("annotations", {})) == info.annotations


def _gate(server_cfg: dict, info: McpToolInfo, effect: str) -> None:
    """Whether one tool asks under its saved policy: every time whatever the access (``locked``), at all, or once in
    each chat for the credits it uses. One Row-Bot couldn't place stops asking every time only once the person
    accepted it as one that uses credits; a change that uses them follows both rules."""
    tools_cfg = server_cfg.get("tools", {}) if isinstance(server_cfg.get("tools"), dict) else {}
    recorded = (tools_cfg.get("catalog") or {}).get(info.name)
    recorded = recorded if isinstance(recorded, dict) else {}
    costs = bool(info.spends) and effect == "mutation"
    agreed = bool(info.spends) and not costs and (effect != "unknown" or recorded.get("spends") is True)
    approvals, allowed = set(tools_cfg.get("require_approval") or []), set(tools_cfg.get("run_without_asking") or [])
    allowed |= set(tools_cfg.get("credits_ask_first") or [])  # Allowed too, but for its credits.
    locked = (info.destructive or (effect == "unknown" and not agreed)
              or (bool(recorded) and recorded_locked({**recorded, "spends": agreed})))
    requires = asks_first(info.name, info.destructive, effect, approvals, allowed, spends=agreed, costs=costs,
                          credits_allowed=set(tools_cfg.get("credits_without_asking") or []))
    info.locked, info.requires_approval = locked, requires or locked  # Locked asks in Ask too.
    # A change whose own rule asks as well (it isn't allowed to run) asks every time.
    info.once = requires and not locked and (agreed or costs and info.name in allowed - approvals)


def _normalize_tools(server_name: str, server_cfg: dict[str, Any], tools: list[Any]) -> dict[str, McpToolInfo]:
    tool_cfg = server_cfg.get("tools", {}) if isinstance(server_cfg, dict) else {}
    saved_enabled = dict(tool_cfg.get("enabled") or {})
    include = set(tool_cfg.get("include") or [])
    exclude = set(tool_cfg.get("exclude") or [])
    normalized: dict[str, McpToolInfo] = {}
    for tool in tools:
        tool_name = str(_tool_attr(tool, "name", default="") or "").strip()
        if not tool_name:
            continue
        if include and tool_name not in include:
            continue
        if tool_name in exclude:
            continue
        description = str(_tool_attr(tool, "description", default="") or "")
        title = _tool_attr(tool, "title", default="") or _annotation_title(tool)
        view, visibility = _view_meta(tool)
        schema = _tool_attr(tool, "inputSchema", "input_schema", default={}) or {}
        destructive = is_destructive_tool(tool_name, description, tool)
        effect = classify_tool_effect(tool_name, description, tool)
        enabled = bool(saved_enabled.get(tool_name, True))
        normalized[tool_name] = info = McpToolInfo(
            server_name=server_name,
            name=tool_name,
            prefixed_name=prefixed_tool_name(server_name, tool_name),
            description=description or f"MCP tool {tool_name} from {server_name}",
            input_schema=schema if isinstance(schema, dict) else {},
            enabled=enabled,
            destructive=destructive,
            source=dict(server_cfg.get("source") or {}),
            effect=effect,
            title=" ".join(str(title or "").split())[:96],
            ui=view,
            visibility=visibility,
            annotations=hints(tool),
            spends="" if destructive else permissions.spending(server_cfg, tool_name, effect),
        )
        info.says = info.spends or ("" if destructive else permissions.said(server_cfg, tool_name, effect))
        _gate(server_cfg, info, effect)
    for info in normalized.values():
        info.enabled = info.enabled and _accepted_tool_matches(server_cfg, info)
    return normalized


def _sync_catalog_from_config(config: dict[str, Any] | None = None) -> None:
    cfg = config or _get_effective_config()
    servers_cfg = cfg.get("servers", {}) if isinstance(cfg.get("servers"), dict) else {}
    with _runtime_lock:
        for server_name, tools in _catalog.items():
            server_cfg = servers_cfg.get(server_name, {}) if isinstance(servers_cfg.get(server_name, {}), dict) else {}
            tools_cfg = server_cfg.get("tools", {}) if isinstance(server_cfg.get("tools"), dict) else {}
            enabled_map = dict(tools_cfg.get("enabled") or {})
            for info in tools.values():
                effect = info.effect or classify_tool_effect(info.name, info.description)
                info.enabled = bool(enabled_map.get(info.name, True)) and _accepted_tool_matches(server_cfg, info)
                _gate(server_cfg, info, effect)
            status = _statuses.get(server_name)
            if status:
                status.tool_count = len(tools)
                status.enabled_tool_count = sum(1 for info in tools.values() if info.enabled)
                status.destructive_tool_count = sum(1 for info in tools.values() if info.destructive)


def _json_schema_type(schema: dict[str, Any]) -> Any:
    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        schema_type = next((item for item in schema_type if item != "null"), None)
    if schema_type == "integer":
        return int
    if schema_type == "number":
        return float
    if schema_type == "boolean":
        return bool
    if schema_type == "array":
        items = schema.get("items")
        item_type = _json_schema_type(items) if isinstance(items, dict) else Any
        return list[item_type]
    if schema_type == "object":
        return dict[str, Any]
    return str if schema_type == "string" else Any


def _schema_to_model(tool_info: McpToolInfo) -> type[BaseModel]:
    schema = tool_info.input_schema or {}
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return _GenericArgs
    required = set(schema.get("required") or [])
    fields: dict[str, tuple[Any, Any]] = {}
    for field_name, spec in properties.items():
        if not isinstance(spec, dict) or not str(field_name).isidentifier():
            return _GenericArgs
        field_type = _json_schema_type(spec)
        default = ... if field_name in required else spec.get("default", None)
        fields[str(field_name)] = (field_type, Field(default, description=str(spec.get("description") or "")))
    try:
        return create_model(f"{tool_info.prefixed_name}_Args", **fields)
    except Exception:
        return _GenericArgs


def _leave_run_folder(directory: Path) -> Callable[..., Any]:
    """For a connection's exit stack, below its program: delete that run's folder once the program has ended. When the
    end isn't sure (an error closing it), the folder stays for a later start."""
    async def leave(kind: type[BaseException] | None, *_error: Any) -> bool:
        if kind is None:
            from row_bot.plugins import worker_runs
            await asyncio.to_thread(worker_runs.remove, directory)
        return False
    return leave


def _own_folder(server_name: str) -> str:
    """Where a server that names no folder starts: one of its own in the data folder, made when first needed. Never
    the install, where what it writes would land, nor the home folder, which a server given "." would then serve.

    It is named after the server, as in 5.5, so that both versions find what the server wrote there. From a deep data
    folder its name is 12 digits, short so that Windows can start the server in it."""
    from row_bot.data_paths import get_row_bot_data_dir
    from row_bot.mcp_client.safety import sanitize_name_component
    from row_bot.windows_start_paths import leaves_room, short_name

    root = get_row_bot_data_dir() / "mcp_servers"
    # Two names can read the same once simplified; the digest keeps their folders apart.
    digest = hashlib.sha256(server_name.encode()).hexdigest()[:8]
    named = root / f"{sanitize_name_component(server_name)[:40]}-{digest}"
    folder = root / short_name("mcp-server", server_name)
    if named.is_dir() or (not folder.is_dir() and leaves_room(named)):
        folder = named
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder)


class McpSignInEnded(RuntimeError):
    """A service stopped accepting the sign-in or key an app was connected with."""

    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(f"{name} no longer accepts the saved sign-in or key, so this wasn't done. The person can sign in "
                         "again, or change the key, on its page in Settings > Apps.")


def _session_gone(exc: BaseException | None) -> bool:
    """Whether a web app's connection is over though it still looks open: the service doesn't know its session (HTTP
    404), or its stream has closed (SSE). Every later call would get the same answer."""
    error = getattr(exc, "error", None)
    return ((getattr(error, "code", None), getattr(error, "message", "")) in {
                (32600, "Session terminated"), (-32000, "Connection closed")}
            or type(exc).__name__ in {"ClosedResourceError", "BrokenResourceError"})


class McpServerRuntime:
    def __init__(self, name: str, cfg: dict[str, Any]) -> None:
        self.name = name
        self.cfg = cfg
        self.line: object = object()  # Shared with the connection that takes over when this one is lost.
        self._again = False  # It takes over from a lost one.
        self._up_at: float | None = None  # When it was ready for use.
        self._loss_noted = False
        self._redact: tuple[str, ...] = ()  # Secret values this connection was given, never shown in its errors.
        self._stderr: _StderrTail | None = None
        self.runtime_id = str(uuid.uuid4())
        self.state = "not_started"
        self.session: Any = None
        self.exit_stack: AsyncExitStack | None = None
        self.stop_event: asyncio.Event | None = None
        self._session_lock = asyncio.Lock()
        self._start_task: asyncio.Task | None = None
        self._start_admitted = False
        self._started = asyncio.Event()
        self._stop_requested = threading.Event()
        self._stop_future: concurrent.futures.Future | None = None
        self.cleanup_complete = False
        self._cleanup_failed = False
        self._cancel_requested = False
        self._launch_validate: Callable[[], None] | None = None
        self._launch_future: concurrent.futures.Future | None = None
        self._ready = threading.Event()
        self._finished = threading.Event()
        self._connected_admitted = False
        self._probe_result: dict[str, Any] | None = None
        self.title = ""  # What the server calls itself, once it has opened.
        self._before_release: Callable[["McpServerRuntime"], None] | None = None
        self._release_confirmed = True
        self._release_inflight = False
        self._release_epoch = 0
        self._child_pid: int | None = None  # The local program this connection started, if any.
        self._noting: asyncio.Task | None = None  # Writes down what that program turns into while it connects.
        self._exit_error: Exception | None = None  # How the connection ended, when it ended with an error.
        self._ending, self._ended = asyncio.Event(), asyncio.Event()  # Its session is over; its close has finished.
        self.checking: tuple[int, int] | None = None  # While its files are checked: how many of how many are done.
        self._answer_limit: asyncio.Timeout | None = None  # How long it may take to start and answer.

    def _confirm_release(self) -> bool:
        """Persist exact completion before forgetting a client-owned transport."""
        with _runtime_lock:
            if not self.cleanup_complete:
                return False
            if self._before_release is None or self._release_confirmed:
                return True
            if self._release_inflight:
                return False
            self._release_inflight = True
            epoch = self._release_epoch
        try:
            self._before_release(self)
            with _runtime_lock:
                self._release_confirmed = self._release_epoch == epoch
                return self._release_confirmed
        except Exception:
            return False  # Transport is closed; only its durable receipt needs retry.
        finally:
            with _runtime_lock:
                self._release_inflight = False

    def _validate_launch(self) -> None:
        if self._stop_requested.is_set():
            raise asyncio.CancelledError
        with _runtime_lock:
            if self._start_admitted and _servers.get(self.name) is not self:
                raise RuntimeError("MCP runtime reservation changed")
        if self._launch_validate is not None:
            self._launch_validate()

    def _status(self, **updates: Any) -> None:
        if "status" in updates:
            self.state = updates["status"]
        with _runtime_lock:
            current = _servers.get(self.name)
            if current is not None and current is not self:
                return
            _update_status(self.name, **updates)

    async def start(self) -> None:
        self._start_task = asyncio.current_task()
        self._started.set()
        self.stop_event = asyncio.Event()
        try:
            if self._stop_requested.is_set():
                return
            if not sdk_available():
                self._status(status="failed" if _sdk_failure else "dependency_missing", last_error=sdk_problem())
                return
            self._status(status="connecting", enabled=True, transport=self.cfg.get("transport", "stdio"), last_error="",
                         start_problem="")
            self._forget_stderr()
            async with asyncio.timeout(float(self.cfg.get("connect_timeout", 30))) as self._answer_limit:
                self._validate_launch()
                await self._connect()
                self._validate_launch()
                await self._discover_tools()
                self._validate_launch()
            self._connected_admitted = True
            self._up_at = _reconnect_clock()
            with _runtime_lock:
                if self._again and (lost := _lost.get(self.name)) is not None:
                    lost.failed = 0
            self._ready.set()
            await self.stop_event.wait()
        except asyncio.CancelledError:
            raise
        except McpStdioCommandNotFound as exc:
            self._note_loss(exc)
            self._status(status="dependency_missing", last_error=redact(str(exc), self._redact))
            log_event("mcp.server.dependency_missing", level=logging.WARNING, server=self.name, error=redact(str(exc), self._redact))
        except Exception as exc:
            self._note_loss(exc)
            self._status(status="failed", last_error=redact(_failure(exc), self._redact), start_problem=_start_problem(exc))
            await self._keep_stderr()
            log_event("mcp.server.failed", level=logging.WARNING, server=self.name, error=redact(_failure(exc), self._redact),
                      traceback=redact(traceback.format_exc(), self._redact))
        finally:
            try:
                await self.close()
            finally:
                self._ended.set()
            released = self._confirm_release()
            with _runtime_lock:
                if released and self._release_confirmed and _servers.get(self.name) is self:
                    _servers.pop(self.name, None)
            self._finished.set()
            self._ready.set()

    def _note_loss(self, exc: BaseException | None) -> None:
        """How this connection ended, before its status says so: whether it may be connected again. Only a web app's
        that was ready for use may (a local program is never started again by itself), and not after a refused sign-in,
        while its changed tools wait for the person, or when it was stopped."""
        refused = exc is not None and any(code in _failure(exc) for code in (*_SIGN_IN_FAILURES, "403 Forbidden"))
        if (self._loss_noted and not refused) or not (self._up_at is not None or self._again):
            return
        self._loss_noted = True
        with _runtime_lock:
            if _servers.get(self.name) not in (None, self):
                return
            status = _statuses.get(self.name)
            if (refused or self._stop_requested.is_set() or (status is not None and status.tools_changed)
                    or str(self.cfg.get("transport") or "stdio") not in _WEB_TRANSPORTS):
                _lost.pop(self.name, None)
                return
            lost = _lost.get(self.name)
            if self._up_at is None:  # A try that didn't open.
                if lost is not None:
                    lost.failed += 1
                return
            if lost is not None and self._again and _reconnect_clock() - self._up_at < _RECONNECT_STEADY:
                lost.runtime = self
                return
            lost = _lost[self.name] = _Lost(self)
        with contextlib.suppress(RuntimeError):  # Once by itself; without a loop here (a test) only when used.
            loop = asyncio.get_running_loop()
            loop.call_later(_RECONNECT_BY_ITSELF, lambda: loop.run_in_executor(None, _reconnect_by_itself, self.name, lost))

    async def _check_files(self) -> None:
        """Read a reviewed package's files again, as the last thing before its program starts: only the right to
        start is looked at after it. It runs on threads of its own, so other apps go on meanwhile, and its time isn't
        the program's: that one still has all of its time to answer. When it is stopped, the few reads under way
        end first, so that the folder can be deleted."""
        from row_bot.mcp_client import package_check, packages
        ends, over = time.monotonic() + package_check.LIMIT, threading.Event()

        def check() -> None:
            if over.is_set() or self._stop_requested.is_set():
                raise package_check.Stopped
            if time.monotonic() > ends:
                raise ValueError(package_check.TOO_LONG)

        def progress(done: int, total: int) -> None:
            self.checking = done, total

        def work() -> float:
            packages.check_launch(self.cfg, check=check, progress=progress)
            return time.monotonic()
        loop, limit = asyncio.get_running_loop(), self._answer_limit
        if limit is not None:
            limit.reschedule(None)
        self.checking = 0, 0
        try:
            while True:
                checked = asyncio.wrap_future(package_check.apart(work))
                try:
                    await asyncio.wait({checked})
                except asyncio.CancelledError:
                    over.set()
                    await asyncio.wait({checked}, timeout=2)
                    if checked.done():
                        checked.exception()
                    raise
                try:
                    finished = checked.result()
                except package_check.Stopped:
                    raise asyncio.CancelledError from None
                if time.monotonic() - finished < 0.5:  # Held up on the way back, it is out of date: check again.
                    break
        finally:
            self.checking = None
            if limit is not None and not limit.expired():
                limit.reschedule(loop.time() + float(self.cfg.get("connect_timeout", 30)))

    def _environment_here(self, env: dict[str, str], launch_cfg: dict[str, Any]) -> dict[str, str]:
        """What this server's program, found on this computer, gets of *env*."""
        from row_bot import sandbox_places
        from row_bot.mcp_client.launch_environment import for_this_computers_program
        inherited = {str(name).upper() for name in self.cfg.get("inherit_env") or ()}
        env, left_out = for_this_computers_program(
            env, own={*map(str, launch_cfg.get("env") or {}), *sandbox_places.kept(os.environ)}, inherited=inherited)
        # What it asked for may be a key: out of its errors, like its own variables.
        self._redact += tuple(value for name, value in env.items() if name.upper() in inherited and len(value) >= 4)
        if left_out:
            log_event("mcp.server.proxy_left_out", level=logging.WARNING, server=self.name, variables=len(left_out))
        return env

    async def _connect(self) -> None:
        from row_bot.mcp_client.auth import transport_options
        launch_cfg, auth_options = transport_options(self.name, self.cfg, validate=self._validate_launch)
        self._redact = tuple(launch_cfg.pop("_redact", ()))  # Kept out of every error this connection reports.
        transport = str(self.cfg.get("transport") or "stdio")
        self.exit_stack = AsyncExitStack()
        if transport == "stdio":
            if StdioServerParameters is None or stdio_client is None:
                raise RuntimeError("MCP stdio transport is unavailable")
            command = str(self.cfg.get("command") or "").strip()
            if not command:
                raise RuntimeError("stdio MCP server requires a command")
            from row_bot.plugins.mcp import resolve_prepared_plugin_mcp_launch
            launch = resolve_prepared_plugin_mcp_launch(self.name, self.cfg,
                for_setup=getattr(self, "_temporary_setup", False) and self._launch_validate is not None)
            self._prepared_plugin_launch = launch
            if launch is not None:
                from row_bot.plugins.worker import _run_directory, _worker_environment
                directory = _run_directory()
                self.exit_stack.push_async_exit(_leave_run_folder(directory))
                env = _worker_environment(directory)
                env.update(launch.declared_env)
            else:
                from row_bot import sandbox_places
                from row_bot.api_keys import child_environment
                # Row-Bot's saved keys stay out unless this server names them in inherit_env, its own secrets always;
                # a key it needs is normally given explicitly, in its own variables.
                env = ({**{key: value for key, value in os.environ.items() if key.upper() in
                           {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "LANG", "LC_ALL"}},
                        **sandbox_places.kept(os.environ)}
                       if self.cfg.get("environment_mode") == "minimal"
                       else child_environment(keep=self.cfg.get("inherit_env") or ()))
                # The connection's variables with its declared inputs and saved keys filled in, for this launch only.
                env.update({str(k): str(v) for k, v in dict(launch_cfg.get("env") or {}).items()})
                env = apply_managed_runtime_env(self.cfg, env)
                if self.cfg.get("plugin_data"):
                    from row_bot.data_paths import get_row_bot_data_dir
                    from row_bot.package_files import contained_path
                    plugin_id = self.cfg.get("source", {}).get("plugin_id", "")
                    data = contained_path(get_row_bot_data_dir(create=False), "plugin_data/" + plugin_id)
                    if str(data) != self.cfg["plugin_data"]:
                        raise RuntimeError("plugin_data_owner_changed")
                    data.mkdir(parents=True, exist_ok=True)
            args = [str(arg) for arg in launch_cfg.get("args") or []]
            package_launch = None
            if self.cfg.get("environment_mode") == "minimal" or self.cfg.get("managed_launch"):
                # A locked package runs from its reviewed private folder; it is never fetched now.
                from row_bot.mcp_client import packages
                if packages.kind(self.cfg):
                    package_launch = packages.launch_command(self.cfg, args=packages.arguments(launch_cfg))
            if package_launch:
                command, args = package_launch
                env = packages.launch_environment(self.cfg, env)
                if packages.kind(self.cfg) in {"pypi", "mcpb"}:
                    env["PYTHONDONTWRITEBYTECODE"] = "1"  # The reviewed folder stays exactly as it was checked.
                if packages.kind(self.cfg) == "mcpb":
                    root = packages.bundle_root(self.cfg)
                    env = {key: value.replace("{bundle}", root) for key, value in env.items()}
            else:
                command, env, downloaded = _resolve_stdio_command(command, env)
                if launch is None and not downloaded and self.cfg.get("environment_mode") != "minimal":
                    env = self._environment_here(env, launch_cfg)
            if launch is not None:
                # Prepared workers retain their isolated HOME and runtime paths.
                # Only explicitly reviewed credential bindings augment that environment.
                secret_env = {item["name"] for item in self.cfg.get("auth", {}).get("bindings", [])
                    if item.get("kind") == "env"}
                env.update({str(k): str(v) for k, v in launch_cfg.get("env", {}).items() if k in secret_env})
            cwd = self.cfg.get("cwd") or _own_folder(self.name)
            # Windows refuses a long program or folder path with its own words; these say what to do.
            check_start("this MCP server", program=command, folder=cwd)
            params = StdioServerParameters(
                command=command,
                args=args,
                env=env,
                cwd=cwd,
            )
            spawning = _spawning.set(self)  # The program the SDK starts now is this connection's.
            self._stderr = _StderrTail()
            self.exit_stack.callback(self._stderr.release)
            try:
                if package_launch:
                    await self._check_files()
                    self._validate_launch()
                read_stream, write_stream = await self.exit_stack.enter_async_context(
                    stdio_client(params, errlog=self._stderr.stream))
            finally:
                _spawning.reset(spawning)
                self._stderr.release()
        elif transport in {"streamable_http", "http", "streamable-http"}:
            if streamablehttp_client is None:
                raise RuntimeError("MCP Streamable HTTP transport is unavailable")
            url = str(launch_cfg.get("url") or "").strip()
            if not url:
                raise RuntimeError("HTTP MCP server requires a URL")
            read_stream, write_stream, _ = await self.exit_stack.enter_async_context(
                streamablehttp_client(url, headers=dict(launch_cfg.get("headers") or {}), **auth_options)
            )
        elif transport == "sse":
            if sse_client is None:
                raise RuntimeError("MCP SSE transport is unavailable")
            url = str(launch_cfg.get("url") or "").strip()
            if not url:
                raise RuntimeError("SSE MCP server requires a URL")
            read_stream, write_stream = await self.exit_stack.enter_async_context(
                sse_client(url, headers=dict(launch_cfg.get("headers") or {}), **auth_options)
            )
        else:
            raise RuntimeError(f"Unsupported MCP transport: {transport}")
        # The SDK's own session says it can show app views; any other (a test's fake) is used as it is.
        session_type = _AppsSession if ClientSession is _SDK_SESSION and _AppsSession is not None else ClientSession
        self.session = await self.exit_stack.enter_async_context(session_type(read_stream, write_stream))
        opened = await asyncio.wait_for(self.session.initialize(), timeout=float(self.cfg.get("connect_timeout", 30)))
        await self._note_program()  # It answered, so what the program became and started is all there now.
        said = getattr(opened, "serverInfo", None)
        self.title = server_title(getattr(said, "title", None)) or server_title(getattr(said, "name", None))
        self._status(status="connected", last_connected_at=_now(), last_error="", title=self.title)
        with _runtime_lock:
            _stderr_tails.pop(self.name, None)
        host = ""  # Only where it connected: an address's path, query or sign-in, or an argument, can hold a key.
        with contextlib.suppress(ValueError):
            address = urlsplit(str(self.cfg.get("url") or ""))
            host = f"{address.scheme}://{address.hostname}" if address.hostname else ""
        log_event("mcp.server.connected", server=self.name, transport=transport, host=host,
                  args=len(self.cfg.get("args") or []))

    async def _note_program(self) -> None:
        """Write down again what the program this connection started is now, and what it started itself."""
        self._stop_noting()
        if self._child_pid is not None:
            from row_bot import owned_processes
            await asyncio.to_thread(owned_processes.note, owned_processes.ledger_path(APP_PROCESSES), self._child_pid)

    async def _note_while_connecting(self, path: Path, pid: int) -> None:
        """A script becomes its interpreter within moments, and a download can keep its connection waiting for minutes:
        a Row-Bot that ends meanwhile leaves a record of what runs, not of what was started."""
        from row_bot import owned_processes
        wait = 0.02
        while True:
            await asyncio.sleep(wait)
            await asyncio.to_thread(owned_processes.note, path, pid)
            wait = min(wait * 2, 1.0)

    def _stop_noting(self) -> None:
        if self._noting is not None:
            self._noting.cancel()
            self._noting = None

    async def _discover_tools(self) -> None:
        if not self.session:
            return
        session = self.session
        tools, pages, more = await asyncio.wait_for(_list_pages(session.list_tools, "tools"),
                                                    timeout=float(self.cfg.get("connect_timeout", 30)))
        if self._launch_validate is not None:
            self._validate_launch()
        normalized = _normalize_tools(self.name, self.cfg, tools)
        with _runtime_lock:
            if (self.session is not session or (self.stop_event is not None and self.stop_event.is_set())
                    or _servers.get(self.name, self) is not self):
                return  # An old discovery callback cannot revive a replaced runtime.
            _catalog[self.name] = normalized
            for name in [name for name, (server, tool) in _issued.items() if server == self.name and tool not in _HELPER_TITLES]:
                del _issued[name]  # Its tools are read from the new catalog; a gone one names no app.
        accepted = self.cfg.get("tools", {}).get("catalog")
        options = self.cfg.get("tools", {})
        expected = {name for name in options.get("accepted_names", list(accepted)) if name not in options.get("exclude", []) and (not options.get("include") or name in options["include"])} if isinstance(accepted, dict) else set(normalized)
        redefined = [name for name, info in normalized.items() if name in expected and not _accepted_tool_matches(self.cfg, info)]
        difference = {"added": len(set(normalized) - expected), "removed": len(expected - set(normalized)),
                      "changed": len(redefined)} if isinstance(accepted, dict) else {}
        changed = any(difference.values())
        self._status(
            tools_changed={key: count for key, count in difference.items() if count},
            status="error" if changed else "connected",
            tool_count=len(normalized),
            enabled_tool_count=sum(1 for info in normalized.values() if info.enabled),
            destructive_tool_count=sum(1 for info in normalized.values() if info.destructive),
            tools_more=len(tools) if more else 0,
            last_discovered_at=_now(),
            last_error="Tool catalog changed. Test and accept the current tools before using changed capabilities." if changed else "",
        )
        log_event("mcp.tools.discovered", server=self.name, tools=len(normalized), pages=pages, more=more)
        mcp_config.clear_agent_cache_if_loaded()

    async def _answer(self, request: Any) -> Any:
        """A request's answer, or why there won't be one. When a service refuses a request (a sign-in that ended),
        the SDK ends the session without telling a request that is still waiting: it would wait for its whole
        timeout, holding up every other call, and then say nothing."""
        asking, ending = asyncio.ensure_future(request), asyncio.ensure_future(self._ending.wait())
        try:
            await asyncio.wait({asking, ending}, return_when=asyncio.FIRST_COMPLETED)
            if asking.done() and (asking.cancelled() or asking.exception() is None or not self._ending.is_set()):
                if (asking.cancelled() or not _session_gone(asking.exception())
                        or str(self.cfg.get("transport") or "stdio") not in _WEB_TRANSPORTS):
                    return asking.result()
                # After a night asleep, or the service's own restart: this connection is over too.
                if self.stop_event is not None:
                    self.stop_event.set()
        finally:
            for task in (asking, ending):
                task.cancel()
        await self._why_it_ended()

    async def _why_it_ended(self) -> None:
        """Raise what a request that got no answer says, once the connection has closed."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._ended.wait(), timeout=5)  # Why it ended is known once it has closed.
        failure = _failure(self._exit_error) if self._exit_error is not None else ""
        if any(code in failure for code in _SIGN_IN_FAILURES):
            raise McpSignInEnded(self.name)
        raise RuntimeError(f"The connection to {self.name} ended before it answered. If this was a change, check whether "
                           "it was made before trying again.")

    async def call_tool(self, tool_name: str, arguments: dict[str, Any], *,
                        deadline: float | None = None,
                        validate: Callable[[], None] | None = None) -> str:
        deadline = deadline if deadline is not None else time.monotonic() + float(self.cfg.get("tool_timeout", 120))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("MCP deadline expired")
        async with asyncio.timeout(remaining):
            async with self._session_lock:
                if validate is not None:
                    validate()
                if deadline <= time.monotonic():
                    raise TimeoutError("MCP deadline expired")
                if not self.session:
                    raise RuntimeError(f"MCP server '{self.name}' is not connected")
                log_event("mcp.tool.call", server=self.name, tool=tool_name)
                result = await self._answer(self.session.call_tool(tool_name, arguments or {}))
                # Whole: the caller shows the model up to the server's output_limit, with a handle to the rest.
                return normalize_call_result(result, output_limit=0)

    async def read_view(self, uri: str, *, deadline: float) -> dict[str, Any]:
        """One ``ui://`` view's HTML and its ``_meta.ui`` (CSP, border), from this connection only."""
        import base64
        async with asyncio.timeout(max(0.0, deadline - time.monotonic())):
            async with self._session_lock:
                if not self.session:
                    raise RuntimeError(f"MCP server '{self.name}' is not connected")
                result = await self._answer(self.session.read_resource(uri))
        for item in getattr(result, "contents", None) or []:
            if getattr(item, "mimeType", None) != VIEW_MEDIA_TYPE or str(getattr(item, "uri", "")) != uri:
                continue
            text = getattr(item, "text", None)
            data = text.encode("utf-8") if isinstance(text, str) else base64.b64decode(getattr(item, "blob", "") or "",
                                                                                      validate=True)
            if not data or len(data) > MAX_VIEW_BYTES:
                raise ValueError("view_too_large")
            meta = getattr(item, "meta", None) or {}
            return {"html": data.decode("utf-8"), "meta": meta.get("ui") if isinstance(meta.get("ui"), dict) else {}}
        raise ValueError("view_unavailable")

    async def call_tool_for_view(self, tool_name: str, arguments: dict[str, Any], *, deadline: float,
                                 validate: Callable[[], None] | None = None) -> dict[str, Any]:
        """A tool call for an app's own view: its result as the view expects it (content, structured content).
        ``validate`` runs just before the call, under the session lock: the access the call was decided under."""
        async with asyncio.timeout(max(0.0, deadline - time.monotonic())):
            async with self._session_lock:
                if not self.session:
                    raise RuntimeError(f"MCP server '{self.name}' is not connected")
                if validate is not None:
                    validate()
                log_event("mcp.tool.call", server=self.name, tool=tool_name, initiator="view")
                result = await self._answer(self.session.call_tool(tool_name, arguments or {}))
        dumped = result.model_dump(mode="json", by_alias=True, exclude_none=True)
        found = {key: dumped[key] for key in ("content", "structuredContent", "isError") if key in dumped}
        if len(json.dumps(found, default=str)) > MAX_VIEW_BYTES:
            return {"content": [{"type": "text", "text": "The result was too large to show here."}], "isError": True}
        return found

    async def list_resources(self) -> str:
        if not self.session:
            raise RuntimeError(f"MCP server '{self.name}' is not connected")
        if not hasattr(self.session, "list_resources"):
            return "This MCP server/session does not expose resource listing."
        resources, _pages, more = await asyncio.wait_for(self._answer(_list_pages(self.session.list_resources, "resources")),
                                                         timeout=float(self.cfg.get("tool_timeout", 120)))
        if not resources:
            return "No MCP resources found."
        lines = ["MCP resources:"]
        for resource in resources:
            uri = getattr(resource, "uri", "")
            name = getattr(resource, "name", "") or uri
            description = getattr(resource, "description", "") or ""
            lines.append(f"- {name}: {uri}" + (f" — {description}" if description else ""))
        if more:
            lines.append(f"(The server has more resources; these are the first {len(resources)}.)")
        return "\n".join(lines)

    async def read_resource(self, uri: str) -> str:
        if not self.session:
            raise RuntimeError(f"MCP server '{self.name}' is not connected")
        result = await asyncio.wait_for(self._answer(self.session.read_resource(uri)), timeout=float(self.cfg.get("tool_timeout", 120)))
        contents = list(getattr(result, "contents", []) or [])
        if not contents:
            return "MCP resource returned no content."
        parts: list[str] = []
        for item in contents:
            text = getattr(item, "text", None)
            if text is not None:
                parts.append(str(text))
            else:
                mime = getattr(item, "mimeType", "") or getattr(item, "mime_type", "") or "binary"
                parts.append(f"[MCP resource content omitted: {mime}]")
        # Whole: the caller shows the model up to the server's output_limit, with a handle to the rest.
        return "\n\n".join(parts)

    async def list_prompts(self) -> str:
        if not self.session:
            raise RuntimeError(f"MCP server '{self.name}' is not connected")
        if not hasattr(self.session, "list_prompts"):
            return "This MCP server/session does not expose prompt listing."
        prompts, _pages, more = await asyncio.wait_for(self._answer(_list_pages(self.session.list_prompts, "prompts")),
                                                       timeout=float(self.cfg.get("tool_timeout", 120)))
        if not prompts:
            return "No MCP prompts found."
        lines = ["MCP prompts:"]
        for prompt in prompts:
            name = getattr(prompt, "name", "")
            description = getattr(prompt, "description", "") or ""
            lines.append(f"- {name}" + (f": {description}" if description else ""))
        if more:
            lines.append(f"(The server has more prompts; these are the first {len(prompts)}.)")
        return "\n".join(lines)

    async def get_prompt(self, name: str, arguments: dict[str, Any] | None = None) -> str:
        if not self.session:
            raise RuntimeError(f"MCP server '{self.name}' is not connected")
        result = await asyncio.wait_for(self._answer(self.session.get_prompt(name, arguments or {})), timeout=float(self.cfg.get("tool_timeout", 120)))
        messages = list(getattr(result, "messages", []) or [])
        description = getattr(result, "description", "") or ""
        parts = [description] if description else []
        for message in messages:
            role = getattr(message, "role", "message")
            content = getattr(message, "content", "")
            text = getattr(content, "text", None) if content is not None else None
            parts.append(f"[{role}] {text if text is not None else content}")
        return "\n\n".join(parts) or "MCP prompt returned no messages."

    async def _keep_stderr(self) -> None:
        """Keep what a program that failed to start last wrote, its secrets masked, for the person to read."""
        if self._stderr is not None:
            lines = await asyncio.to_thread(self._stderr.lines, 1.0)  # Its last words, once it has exited.
            masked = (*self._redact, *_launch_values(self.cfg))
            with _runtime_lock:
                _stderr_tails[self.name] = [redact(line, masked) for line in lines]

    def _forget_stderr(self) -> None:
        """A new start: an earlier failure's lines never describe it."""
        with _runtime_lock:
            _stderr_tails.pop(self.name, None)

    async def close(self) -> None:
        if self._start_task is not None and self._start_task is not asyncio.current_task() and not self._start_task.done():
            await self.stop()
            return
        if self.cleanup_complete or self._cleanup_failed:
            return
        self._connected_admitted = False
        self.session = None
        self._ending.set()
        self._stop_noting()
        if self.exit_stack:
            try:
                await self.exit_stack.aclose()
            except Exception as exc:
                # A task group raises its tasks' errors only once every task has finished, so without a
                # program of its own this is how the connection ended, and it is closed (the SDK raises a
                # refused key's HTTP error this way). Any other error, or a program, stays unconfirmed.
                if not isinstance(exc, ExceptionGroup) or self._child_pid is not None:
                    self._cleanup_failed = True
                    self._status(status="cleanup_incomplete", last_error="MCP transport cleanup is unconfirmed")
                    return
                self._exit_error = exc
                self._note_loss(exc)
                if not self._stop_requested.is_set():  # Stopped on request, it is stopped, not failed.
                    self._status(status="failed", last_error=redact(_failure(exc), self._redact))
            except asyncio.CancelledError:
                # Interrupted: the transport may still be open. Calling it again cannot prove it closed.
                self._cleanup_failed = True
                self._status(status="cleanup_incomplete", last_error="MCP transport cleanup is unconfirmed")
                return
        self.exit_stack = None
        self.cleanup_complete = True
        if self._child_pid is not None:  # The SDK has ended the program and its tree.
            from row_bot import owned_processes
            owned_processes.forget(owned_processes.ledger_path(APP_PROCESSES), self._child_pid)
            self._child_pid = None
        self._note_loss(None)
        with _runtime_lock:
            current_status = _statuses.get(self.name)
            preserve_status = current_status and current_status.status in {"failed", "dependency_missing"}
        if not preserve_status:
            self._status(status="stopped")

    async def stop(self) -> None:
        self._stop_requested.set()
        if self.cleanup_complete:
            self._confirm_release()
            return
        if not self.cleanup_complete and not self._cleanup_failed:
            self._status(status="stopping")
        if self.stop_event and not self.stop_event.is_set():
            self.stop_event.set()
        if self._start_admitted and self._start_task is None:
            await self._started.wait()
        task = self._start_task
        if task is not None and task is not asyncio.current_task() and not task.done():
            if not self._cancel_requested:
                self._cancel_requested = True
                task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(task)
            return
        await self.close()


def _record_app_processes() -> None:
    """Note each local app program the MCP SDK starts for a connection (its pid and creation time), so a
    later Row-Bot can stop it if this one dies without ending it."""
    try:
        from mcp.client import stdio as sdk_stdio
    except Exception:
        return
    original = getattr(sdk_stdio, "_create_platform_compatible_process", None)
    if original is None or getattr(original, "row_bot_records", False):
        return

    async def create(*args: Any, **kwargs: Any) -> Any:
        process = await original(*args, **kwargs)
        server, pid = _spawning.get(), getattr(process, "pid", None)
        if server is not None and isinstance(pid, int):
            from row_bot import owned_processes
            server._child_pid = pid
            path = owned_processes.ledger_path(APP_PROCESSES)
            if owned_processes.record(path, pid, server=server.name):
                server._noting = asyncio.create_task(server._note_while_connecting(path, pid))
            else:
                log_event("mcp.server.unrecorded_process", level=logging.WARNING, server=server.name)
        return process
    create.row_bot_records = True  # type: ignore[attr-defined]
    sdk_stdio._create_platform_compatible_process = create


def cleanup_app_processes() -> int:
    """Stop local app programs (with their process trees) that a Row-Bot which has since ended started and
    recorded; nothing else. Returns how many were stopped."""
    from row_bot import owned_processes
    stopped = owned_processes.cleanup(owned_processes.ledger_path(APP_PROCESSES), tree=True)
    if stopped:
        log_event("mcp.server.orphans_stopped", count=stopped)
    return stopped


_record_app_processes()


def discover_enabled_servers() -> None:
    """Start or refresh enabled MCP servers without blocking startup."""
    cfg = _get_effective_config()
    if not cfg.get("enabled"):
        with _runtime_lock:
            running_names = list(_servers)
        for name in running_names:
            stop_server(name)
        with _runtime_lock:
            _catalog.clear()
            for name, server_cfg in cfg.get("servers", {}).items():
                if name not in _servers:
                    _statuses[name] = McpServerStatus(name=name, enabled=bool(server_cfg.get("enabled")), status="global_disabled")
        return
    _retry_sdk()  # Starting the servers is a use: an SDK that failed to load is tried again now.
    if not sdk_available():
        log_event("mcp.sdk_failed" if _sdk_failure else "mcp.dependency_missing", level=logging.WARNING, package="mcp")
        for name, server_cfg in cfg.get("servers", {}).items():
            if server_cfg.get("enabled"):
                _update_status(name, enabled=True, status="failed" if _sdk_failure else "dependency_missing",
                               last_error=sdk_problem())
        return
    desired = {name: server for name, server in cfg.get("servers", {}).items() if server.get("enabled")}
    with _runtime_lock:
        existing = set(_servers)
    for stale in existing - set(desired):
        stop_server(stale)
    for name, server_cfg in desired.items():
        with _runtime_lock:
            running = name in _servers
            status = _statuses.get(name)
            failed_until_refresh = status is not None and status.status == "failed" and not status.untried
            if failed_until_refresh or running or (name in _lost and not (status is not None and status.untried)):
                continue  # A lost one is connected again when it is used (_connected).
            _lost.pop(name, None)
            runtime = McpServerRuntime(name, server_cfg)
            runtime._start_admitted = True
            _servers[name] = runtime
            _statuses[name] = McpServerStatus(
                name=name,
                enabled=True,
                status="connecting",
                transport=str(server_cfg.get("transport", "stdio")),
                source=dict(server_cfg.get("source") or {}),
            )
        coroutine = runtime.start()
        try:
            _schedule(coroutine)
        except Exception:
            coroutine.close()
            runtime._stop_requested.set()
            runtime._status(status="cleanup_incomplete", last_error="MCP start admission is unconfirmed")


def stop_server(name: str) -> None:
    _stop_server(name, expected_runtime_id=None, wait_seconds=5)


def disconnect_plugin_servers(plugin_id: str) -> None:
    """Withdraw only this package's live MCP owners, preserving cleanup proof."""
    with _runtime_lock:
        owned = [(name, server.runtime_id) for name, server in _servers.items()
                 if server.cfg.get("source", {}).get("kind") == "plugin"
                 and server.cfg["source"].get("plugin_id") == plugin_id]
    for name, runtime_id in owned:
        result = stop_server_owned(name, runtime_id)
        if result["state"] != "stopped":
            raise RuntimeError("plugin_mcp_cleanup_incomplete")


def _stop_server(name: str, *, expected_runtime_id: str | None, wait_seconds: float) -> McpServerRuntime | None:
    with _runtime_lock:
        runtime = _servers.get(name)
        if expected_runtime_id is not None and (runtime is None or runtime.runtime_id != expected_runtime_id):
            raise ValueError("mcp_runtime_identity_changed")
        _catalog.pop(name, None)
        _lost.pop(name, None)  # Stopped, it stays stopped.
        if runtime is None:
            return
        runtime._stop_requested.set()
        if not runtime.cleanup_complete and not runtime._cleanup_failed:
            runtime._status(status="stopping")
        future = runtime._stop_future
        if future is None or future.done():
            coroutine = runtime.stop()
            try:
                future = runtime._stop_future = _schedule(coroutine)
            except Exception:
                coroutine.close()
                runtime._status(status="cleanup_incomplete", last_error="MCP stop admission is unconfirmed")
                return runtime
    try:
        future.result(timeout=wait_seconds)
    except Exception:
        runtime._status(status="cleanup_incomplete", last_error="MCP cleanup has not returned")
    with _runtime_lock:
        if runtime.cleanup_complete and runtime._release_confirmed and _servers.get(name) is runtime:
            _servers.pop(name, None)
    return runtime


def stop_server_owned(name: str, expected_runtime_id: str, *, wait_seconds: float = 5) -> dict[str, Any]:
    """Stop only the exact saved owner; timeout never discards its reservation."""
    if type(wait_seconds) not in (int, float) or not 0 <= wait_seconds <= 5:
        raise ValueError("invalid_mcp_cleanup_wait")
    runtime = _stop_server(name, expected_runtime_id=expected_runtime_id, wait_seconds=wait_seconds)
    assert runtime is not None
    quiesced = runtime.cleanup_complete and (runtime._finished.is_set() or not runtime._start_admitted)
    return {"runtime_id": expected_runtime_id,
            "state": "stopped" if quiesced and runtime._release_confirmed else "cleanup_incomplete",
            "session_quiesced": quiesced, "receipt_confirmed": runtime._release_confirmed}


def stop_start_owned(name: str, expected_runtime_id: str) -> bool:
    """End one start that isn't up yet, because the person said so; a connection that opened meanwhile is left as it
    is. The app then waits for them, as one that failed does, and doesn't start again by itself."""
    with _runtime_lock:
        runtime = _servers.get(name)
        if (runtime is None or runtime.runtime_id != expected_runtime_id or runtime._connected_admitted
                or runtime._finished.is_set()):
            return False
    stopped = stop_server_owned(name, expected_runtime_id)["state"] == "stopped"
    if stopped and not getattr(runtime, "_temporary_setup", False):
        with _runtime_lock:
            if name not in _servers:
                _update_status(name, status="failed", last_error="Stopped before it started", start_problem="check_stopped")
    return stopped


def get_server_lifecycle(name: str, *, expected_runtime_id: str | None = None) -> dict[str, Any]:
    """Passive exact-owner metadata; absence alone does not prove prior cleanup."""
    with _runtime_lock:
        runtime = _servers.get(name)
        if runtime is None:
            return {"runtime_id": None, "state": "missing", "session_quiesced": None}
        if expected_runtime_id is not None and runtime.runtime_id != expected_runtime_id:
            raise ValueError("mcp_runtime_identity_changed")
        status = _statuses.get(name)
        states = {"connecting", "connected", "stopping", "stopped", "failed", "dependency_missing", "cleanup_incomplete"}
        state = status.status if status and type(status.status) is str and status.status in states else "connecting"
        if runtime.cleanup_complete and not runtime._release_confirmed:
            state = "cleanup_incomplete"
        return {"runtime_id": runtime.runtime_id, "state": state,
                "session_quiesced": runtime.cleanup_complete and runtime._finished.is_set()}


def launch_server_owned(name: str, cfg: dict[str, Any], *, before_start: Callable[[str], None],
                        validate: Callable[[], None], temporary: bool = False,
                        before_release: Callable[[McpServerRuntime], None] | None = None) -> McpServerRuntime:
    """Reserve, checkpoint, then schedule one owner without holding locks over IO."""
    validate()
    runtime = McpServerRuntime(name, copy.deepcopy(cfg))
    runtime._launch_validate = validate
    runtime._temporary_setup = temporary
    runtime._before_release = before_release
    runtime._release_confirmed = before_release is None
    with _runtime_lock:
        if name in _servers:
            raise ValueError("mcp_runtime_busy")
        _lost.pop(name, None)
        runtime._start_admitted = True
        _servers[name] = runtime
        runtime._status(status="connecting", enabled=bool(cfg.get("enabled", False)), transport=str(cfg.get("transport", "stdio")))
    try:
        before_start(runtime.runtime_id)
        validate()
        if runtime._stop_requested.is_set():
            raise ValueError("mcp_runtime_cancelled")
        with _runtime_lock:
            if _servers.get(name) is not runtime:
                raise ValueError("mcp_runtime_identity_changed")
    except BaseException:
        # No coroutine was scheduled: this reservation cannot have connected.
        runtime._stop_requested.set()
        runtime.cleanup_complete = True
        runtime._confirm_release()  # Its command ends here too: nothing can start it later.
        runtime._finished.set()
        runtime._ready.set()
        runtime._started.set()
        with _runtime_lock:
            if _servers.get(name) is runtime:
                _servers.pop(name, None)
        raise
    coroutine = probe_server_async(name, runtime.cfg, _runtime=runtime) if temporary else runtime.start()
    try:
        runtime._launch_future = _schedule(coroutine)
    except Exception:
        coroutine.close()
        runtime._stop_requested.set()
        runtime._status(status="cleanup_incomplete", last_error="MCP launch admission is unconfirmed")
        raise
    return runtime


def reconcile_server_release_owned(name: str, expected_runtime_id: str) -> dict[str, Any]:
    """Retry only the original completion receipt; never connect or close again."""
    with _runtime_lock:
        runtime = _servers.get(name)
        if runtime is None or runtime.runtime_id != expected_runtime_id:
            raise ValueError("mcp_runtime_identity_changed")
    confirmed = runtime._confirm_release()
    with _runtime_lock:
        if confirmed and runtime._release_confirmed and runtime._finished.is_set() and _servers.get(name) is runtime:
            _servers.pop(name, None)
        confirmed = confirmed and runtime._release_confirmed
    return {"runtime_id": expected_runtime_id, "receipt_confirmed": confirmed,
            "session_quiesced": runtime.cleanup_complete and runtime._finished.is_set()}


def shutdown() -> None:
    """Stop MCP child sessions and runtime loop. Safe to call repeatedly."""
    global _loop, _thread
    with _runtime_lock:
        names = list(_servers)
        _lost.clear()
        for runtime in _servers.values():
            runtime._stop_requested.set()  # Every start under way ends now, not one after another.
    for name in names:
        stop_server(name)
    with _runtime_lock:
        if _servers:
            log_event("mcp.runtime.shutdown_incomplete", level=logging.WARNING)
            return
        loop, thread = _loop, _thread
    if loop and loop.is_running():
        loop.call_soon_threadsafe(loop.stop)
    if thread and thread is not threading.current_thread():
        thread.join(timeout=5)
    with _runtime_lock:
        if thread and thread.is_alive():
            log_event("mcp.runtime.shutdown_incomplete", level=logging.WARNING)
            return
        if _loop is loop and _thread is thread:
            _loop = None
            _thread = None
    if loop and not loop.is_running() and not loop.is_closed():
        loop.close()
    log_event("mcp.runtime.shutdown")


async def probe_server_async(name: str, server_cfg: dict[str, Any], *,
                             _runtime: McpServerRuntime | None = None) -> dict[str, Any]:
    """Connect to a server temporarily and return discovered tools/status."""
    runtime = _runtime or McpServerRuntime(name, server_cfg)
    with _runtime_lock:
        if name in _servers and _servers[name] is not runtime:
            return {"ok": False, "error": "MCP server already has an active or draining connection", "tools": []}
        runtime._start_admitted = True
        runtime._start_task = asyncio.current_task()
        runtime._started.set()
        _servers[name] = runtime
    outcome, cancelled = None, False
    try:
        runtime._forget_stderr()
        runtime._status(start_problem="")
        async with asyncio.timeout(float(server_cfg.get("connect_timeout", 30))) as runtime._answer_limit:
            runtime._validate_launch()
            await runtime._connect()
            runtime._validate_launch()
            tools, pages, more = await _list_pages(runtime.session.list_tools, "tools")
            runtime._validate_launch()
        normalized = _normalize_tools(name, server_cfg, tools)
        runtime._status(tools_more=len(tools) if more else 0)  # Its Access says so, while the person reviews it.
        log_event("mcp.tools.discovered", server=name, tools=len(normalized), pages=pages, more=more, probe=True)
        outcome = {
            "ok": True,
            "tools": [info.__dict__ for info in normalized.values()],
            "tool_count": len(normalized),
            "destructive_tool_count": sum(1 for info in normalized.values() if info.destructive),
        }
    except asyncio.CancelledError:
        if runtime._stop_requested.is_set():
            raise
        cancelled = True  # The SDK cancels this task when its connection fails; closing says how.
    except Exception as exc:
        outcome = {"ok": False, "error": redact(_failure(exc), getattr(runtime, "_redact", ())), "tools": []}
        runtime._status(start_problem=_start_problem(exc))
        await runtime._keep_stderr()
    finally:
        await runtime.close()
        if outcome is None and runtime._exit_error is not None:
            outcome = {"ok": False, "error": redact(_failure(runtime._exit_error), runtime._redact), "tools": []}
        runtime._probe_result = outcome
        released = runtime._confirm_release()
        with _runtime_lock:
            if released and runtime._release_confirmed and _servers.get(name) is runtime:
                _servers.pop(name, None)
        runtime._finished.set()
        runtime._ready.set()
    if not runtime.cleanup_complete:
        return {"ok": False, "error": "MCP transport cleanup is unconfirmed", "tools": []}
    if cancelled and outcome is None:
        raise asyncio.CancelledError
    return outcome


def probe_server(name: str, server_cfg: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
    if not sdk_available():
        return {"ok": False, "error": sdk_problem(), "tools": []}
    future = _schedule(probe_server_async(name, server_cfg))
    wait_seconds = timeout or float(server_cfg.get("connect_timeout", 30)) + 5
    try:
        return future.result(timeout=wait_seconds)
    except concurrent.futures.CancelledError:
        return {
            "ok": False,
            "error": "MCP connection ended before the server completed its handshake.",
            "tools": [],
        }
    except concurrent.futures.TimeoutError:
        future.cancel()
        return {
            "ok": False,
            "error": f"MCP connection timed out after {wait_seconds:g} seconds.",
            "tools": [],
        }


@dataclass(frozen=True)
class _BoundAuthority:
    runtime: Any
    revision: str


def _authority_revision(server_name: str, cfg: dict[str, Any], tool_name: str = "") -> str:
    """Private digest only; a bound schema/approval decision cannot adopt edits."""
    info = _catalog.get(server_name, {}).get(tool_name) if tool_name else None
    value = {
        "global": {key: value for key, value in cfg.items() if key != "servers"},
        "server": cfg.get("servers", {}).get(server_name, {}),
        "tool": asdict(info) if info is not None else None,
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def _bind_authority(server_name: str, tool_name: str = "") -> _BoundAuthority:
    cfg = _get_effective_config()
    with _runtime_lock:
        lost = _lost.get(server_name)
        return _BoundAuthority(_servers.get(server_name) or (lost.runtime if lost is not None else object()),
                               _authority_revision(server_name, cfg, tool_name))


def _validate_bound_runtime(server_name: str, expected: Any, *, tool_name: str = "",
                            feature: str = "") -> None:
    cfg = _get_effective_config()
    server_cfg = cfg.get("servers", {}).get(server_name, {})
    if not cfg.get("enabled") or not server_cfg.get("enabled"):
        raise RuntimeError("MCP capability was revoked")
    from row_bot.plugins.mcp import resolve_prepared_plugin_mcp_launch
    prepared = resolve_prepared_plugin_mcp_launch(server_name, server_cfg)
    with _runtime_lock:
        bound_runtime = expected.runtime if isinstance(expected, _BoundAuthority) else expected
        current = _servers.get(server_name)
        if (isinstance(expected, _BoundAuthority) and isinstance(bound_runtime, McpServerRuntime)
                and isinstance(current, McpServerRuntime) and current.line is bound_runtime.line):
            bound_runtime = current  # It took over from the one bound; the policy and tool below must still be the same.
        if (isinstance(bound_runtime, McpServerRuntime) and bound_runtime._start_admitted
                and (not bound_runtime._connected_admitted or bound_runtime._stop_requested.is_set()
                     or bound_runtime._cleanup_failed)):
            raise RuntimeError("MCP connection is not admitted for execution")
        if _servers.get(server_name) is not bound_runtime:
            raise RuntimeError("MCP registration was replaced")
        if getattr(bound_runtime, "_prepared_plugin_launch", None) != prepared:
            raise RuntimeError("MCP plugin environment changed; reconnect before execution")
        if tool_name:
            info = _catalog.get(server_name, {}).get(tool_name)
            options = server_cfg.get("tools", {})
            if (info is None or not _accepted_tool_matches(server_cfg, info) or tool_name in options.get("exclude", [])
                    or (options.get("include") and tool_name not in options["include"])
                    or not options.get("enabled", {}).get(tool_name, True)):
                raise RuntimeError("MCP capability was revoked")
        if feature and not server_cfg.get("tools", {}).get(feature):
            raise RuntimeError("MCP capability was revoked")
        if (isinstance(expected, _BoundAuthority)
                and _authority_revision(server_name, cfg, tool_name) != expected.revision):
            raise RuntimeError("MCP policy changed; refresh the capability before execution")


# Room for the notice and markers a shortened result gains, so it stays within the agent's own cap.
_NOTICE_ROOM = 1_000


def _bounded_for_model(text: str, cfg: dict[str, Any], source: str) -> str:
    """An MCP result as the model sees it: whole up to the server's ``output_limit``, else its head
    and tail plus a handle (WP D2). The full text is saved in the conversation's tool outputs, and
    ``read_tool_output`` pages through it; reading it back is fenced, as MCP results are."""
    from row_bot.tool_outputs import RESULT_CAP_CHARS, bounded

    from row_bot.mcp_client.results import ERROR_PREFIX

    try:
        limit = int(cfg.get("output_limit", 24000) or 24000)
    except (TypeError, ValueError):
        limit = 24000
    # The agent caps every result at RESULT_CAP_CHARS too; one handle per result, not two.
    limit = max(1, min(limit, RESULT_CAP_CHARS - _NOTICE_ROOM))
    text = str(text)
    if len(text) <= limit:
        return text
    # A shortened error still leads with the error flag the model and the app's view read.
    prefix = ERROR_PREFIX if text.startswith(ERROR_PREFIX) else ""
    body = text[len(prefix):]
    return prefix + bounded(body, tool_name=source, max_chars=max(1, limit - len(prefix)), external=True)


def _same_app(one: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether two configurations reach the same address with the same account."""
    from row_bot.mcp_client.auth import binding
    one, other = (mcp_config.normalize_server_config("", cfg) for cfg in (one, other))
    return (binding("", one) == binding("", other)
            and all((one.get(key) or {}) == (other.get(key) or {}) for key in ("auth", "headers")))


def _reconnect(name: str, *, by_itself: _Lost | None = None) -> McpServerRuntime | None:
    """Connect a lost app again as at any start, from what is saved now; None when it isn't lost, isn't on any more,
    or was tried too short a while ago. An app that is connected or connecting is left as it is."""
    cfg = _get_effective_config()
    server_cfg = cfg.get("servers", {}).get(name) if cfg.get("enabled") else None
    with _runtime_lock:
        if name in _servers:
            return _servers[name]
        lost = _lost.get(name)
        if lost is None or (by_itself is not None and lost is not by_itself):
            return None
        if not isinstance(server_cfg, dict) or not server_cfg.get("enabled") or not _same_app(server_cfg, lost.runtime.cfg):
            _lost.pop(name, None)
            return None
        now = _reconnect_clock()
        if now < lost.next_at and by_itself is None:
            return None
        lost.next_at = now + min(_RECONNECT_FIRST_WAIT * 2 ** min(lost.tries, 10), _RECONNECT_LONGEST_WAIT)
        lost.tries += 1
        runtime = McpServerRuntime(name, copy.deepcopy(server_cfg))
        runtime.line, runtime._again, runtime._start_admitted = lost.runtime.line, True, True

        def still_on() -> None:  # Turned off (or changed) while it connects, it never opens.
            if runtime._up_at is not None:
                return
            current = _get_effective_config()
            saved = current.get("servers", {}).get(name) if current.get("enabled") else None
            if not isinstance(saved, dict) or not saved.get("enabled") or not _same_app(saved, runtime.cfg):
                raise RuntimeError("It was turned off or changed while it was connecting")
        runtime._launch_validate = still_on
        _servers[name] = runtime
        runtime._status(status="connecting", enabled=True)
    log_event("mcp.server.reconnecting", server=name, attempt=lost.tries, by_itself=by_itself is not None)
    coroutine = runtime.start()
    try:
        _schedule(coroutine)
    except Exception:
        coroutine.close()
        runtime._stop_requested.set()
        runtime._status(status="cleanup_incomplete", last_error="MCP start admission is unconfirmed")
        return None
    return runtime


def _reconnect_by_itself(name: str, lost: _Lost) -> None:
    try:
        _reconnect(name, by_itself=lost)
    except Exception:
        logger.warning("An app that lost its connection couldn't be connected again", exc_info=True)


class _UseStopped(Exception):
    """The person stopped the turn while the app was being connected again."""


def _connected(server_name: str) -> McpServerRuntime:
    """The connection to use now, connecting a lost app again first. Nothing was asked of the app yet."""
    with _runtime_lock:
        runtime = _servers.get(server_name)
        ending = isinstance(runtime, McpServerRuntime) and runtime._ending.is_set()
    if ending:  # Lost a moment ago: it is let go once it has closed.
        runtime._finished.wait(5)
    runtime = _reconnect(server_name) if ending or runtime is None else runtime
    if isinstance(runtime, McpServerRuntime) and runtime._again and not runtime._ready.is_set():
        scope = current_cancellation_scope()
        ends = time.monotonic() + float(runtime.cfg.get("connect_timeout", 30)) + 10
        while not runtime._ready.wait(0.1) and time.monotonic() < ends:
            if scope is not None and scope.is_cancelled():
                raise _UseStopped
    with _runtime_lock:
        current, lost = _servers.get(server_name), server_name in _lost
    if current is not None and (current is not runtime or not getattr(current, "_again", False) or current._ready.is_set()):
        return current
    if get_passive_server_statuses((server_name,)).get(server_name, {}).get("sign_in_failed"):
        raise McpSignInEnded(server_name)  # It ended at an earlier call, or since.
    if lost:
        raise RuntimeError(f"Row-Bot lost its connection to {server_name} and couldn't connect again just now, so this wasn't "
                           "done. It tries again when the app is used a little later.")
    raise RuntimeError(f"MCP server '{server_name}' is not running")


def _call_tool_sync(server_name: str, tool_name: str, kwargs: dict[str, Any], *, expected: Any = None) -> str:
    try:
        runtime = _connected(server_name)
    except _UseStopped:
        never_began()
        return "MCP tool call stopped by user."
    timeout = float(runtime.cfg.get("tool_timeout", 120))
    deadline = time.monotonic() + timeout
    validate = None
    if expected is not None:
        validate = lambda: _validate_bound_runtime(server_name, expected, tool_name=tool_name)
        validate()
    first = threading.Lock()  # Calls go out one at a time. Taken as this one goes, or to call it off while it waits.
    scope = current_cancellation_scope()

    def leaves() -> None:
        if scope is not None and scope.is_cancelled():  # The call before it was ended first, which made room for this one.
            raise asyncio.CancelledError
        if validate is not None:
            validate()
        if not first.acquire(blocking=False):
            raise InterruptedError("called_off")
    future = _schedule(runtime.call_tool(tool_name, kwargs, deadline=deadline, validate=leaves))
    result = _future_result_with_generation_cancellation(
        future,
        timeout=max(0, deadline - time.monotonic()),
        stopped_message="MCP tool call stopped by user.",
        label=f"mcp_tool.{server_name}.{tool_name}.cancel",
    )
    if first.acquire(blocking=False):
        never_began()
    # Bounded here, on the agent's side, where the conversation the handle belongs to is known.
    return _bounded_for_model(result, runtime.cfg, prefixed_tool_name(server_name, tool_name))


def _make_tool_func(server_name: str, tool_name: str, *, enforce_policy: bool = False) -> Callable[..., str]:
    expected = _bind_authority(server_name, tool_name) if enforce_policy else None
    def _run(**kwargs: Any) -> str:
        # An optional argument the model left out arrives as None; an app gets only what was given, since many
        # refuse a null where their schema says string (an explicit None can't pass a typed field anyway).
        given = {key: value for key, value in kwargs.items() if value is not None}
        try:
            return _call_tool_sync(server_name, tool_name, given, expected=expected)
        except McpSignInEnded as ended:  # In a chat, its card has the button.
            raise RuntimeError(f"{ended} If you have suggest_apps, call it with the need \"{server_name}\": it shows the "
                               "person a card to do that here.") from None

    return _run


async def _authorized_operation(server_name: str, expected: Any, feature: str,
                                operation: Callable[[], Any], deadline: float) -> str:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("MCP deadline expired")
    async with asyncio.timeout(remaining):
        if expected is not None:
            _validate_bound_runtime(server_name, expected, feature=feature)
        return await operation()


def _make_resource_list_func(server_name: str, *, enforce_policy: bool = False) -> Callable[[], str]:
    expected = _bind_authority(server_name) if enforce_policy else None
    def _run() -> str:
        try:
            runtime = _connected(server_name)
        except _UseStopped:
            return "MCP resource listing stopped by user."
        deadline = time.monotonic() + float(runtime.cfg.get("tool_timeout", 120))
        future = _schedule(_authorized_operation(server_name, expected, "resources_enabled", runtime.list_resources, deadline))
        return _future_result_with_generation_cancellation(
            future,
            timeout=max(0, deadline - time.monotonic()),
            stopped_message="MCP resource listing stopped by user.",
            label=f"mcp_resources.{server_name}.cancel",
        )
    return _run


def _make_resource_read_func(server_name: str, *, enforce_policy: bool = False) -> Callable[..., str]:
    expected = _bind_authority(server_name) if enforce_policy else None
    def _run(uri: str) -> str:
        try:
            runtime = _connected(server_name)
        except _UseStopped:
            return "MCP resource read stopped by user."
        deadline = time.monotonic() + float(runtime.cfg.get("tool_timeout", 120))
        future = _schedule(_authorized_operation(server_name, expected, "resources_enabled", lambda: runtime.read_resource(uri), deadline))
        result = _future_result_with_generation_cancellation(
            future,
            timeout=max(0, deadline - time.monotonic()),
            stopped_message="MCP resource read stopped by user.",
            label=f"mcp_resource.{server_name}.cancel",
        )
        return _bounded_for_model(result, runtime.cfg, prefixed_tool_name(server_name, "read_resource"))
    return _run


def _make_prompt_list_func(server_name: str, *, enforce_policy: bool = False) -> Callable[[], str]:
    expected = _bind_authority(server_name) if enforce_policy else None
    def _run() -> str:
        try:
            runtime = _connected(server_name)
        except _UseStopped:
            return "MCP prompt listing stopped by user."
        deadline = time.monotonic() + float(runtime.cfg.get("tool_timeout", 120))
        future = _schedule(_authorized_operation(server_name, expected, "prompts_enabled", runtime.list_prompts, deadline))
        return _future_result_with_generation_cancellation(
            future,
            timeout=max(0, deadline - time.monotonic()),
            stopped_message="MCP prompt listing stopped by user.",
            label=f"mcp_prompts.{server_name}.cancel",
        )
    return _run


def _make_prompt_get_func(server_name: str, *, enforce_policy: bool = False) -> Callable[..., str]:
    expected = _bind_authority(server_name) if enforce_policy else None
    def _run(name: str, arguments: dict[str, Any] | None = None) -> str:
        try:
            runtime = _connected(server_name)
        except _UseStopped:
            return "MCP prompt read stopped by user."
        deadline = time.monotonic() + float(runtime.cfg.get("tool_timeout", 120))
        future = _schedule(_authorized_operation(server_name, expected, "prompts_enabled", lambda: runtime.get_prompt(name, arguments), deadline))
        return _future_result_with_generation_cancellation(
            future,
            timeout=max(0, deadline - time.monotonic()),
            stopped_message="MCP prompt read stopped by user.",
            label=f"mcp_prompt.{server_name}.cancel",
        )
    return _run


def _allow_names_set(allow_names: Iterable[str] | None) -> set[str] | None:
    if allow_names is None:
        return None
    return {str(name) for name in allow_names if str(name or "").strip()}


def _mcp_runtime_name_allowed(name: str, allow: set[str] | None) -> bool:
    return allow is None or "mcp" in allow or str(name or "") in allow


def _source_plugin_allowed(info: McpToolInfo, plugin_id: str | None) -> bool:
    if plugin_id is None:
        return True
    source = info.source or {}
    return source.get("kind") == "plugin" and source.get("plugin_id") == plugin_id


def _server_source_plugin_allowed(server_cfg: dict[str, Any], plugin_id: str | None) -> bool:
    if plugin_id is None:
        return True
    source = server_cfg.get("source", {}) if isinstance(server_cfg, dict) else {}
    return source.get("kind") == "plugin" and source.get("plugin_id") == plugin_id


def get_langchain_tools(
    allow_names: Iterable[str] | None = None,
    *,
    source_plugin_id: str | None = None,
    refresh: bool = True,
) -> list[StructuredTool]:
    cfg = _get_effective_config()
    if not cfg.get("enabled"):
        return []
    allow = _allow_names_set(allow_names)
    if refresh:
        discover_enabled_servers()
    _sync_catalog_from_config(cfg)
    wrappers: list[StructuredTool] = []
    with _runtime_lock:
        infos = [
            info for tools in _catalog.values() for info in tools.values()
            if info.enabled and _source_plugin_allowed(info, source_plugin_id)
        ]
    # By server, then tool name: the order servers happened to connect in (or a server listed its
    # tools in) never reorders a chat's tools, which would be a new prompt for every provider cache.
    infos.sort(key=lambda info: (info.server_name.casefold(), info.server_name, info.name))
    issued: dict[str, tuple[str, str]] = {}
    for info in infos:
        if not _mcp_runtime_name_allowed(info.prefixed_name, allow) or "model" not in info.visibility:
            continue  # A tool only its own view may call is never the agent's.
        issued[info.prefixed_name] = (info.server_name, info.name)
        try:
            wrappers.append(StructuredTool.from_function(
                func=_make_tool_func(info.server_name, info.name, enforce_policy=True),
                name=info.prefixed_name,
                description=f"External MCP tool from server '{info.server_name}'. {info.description}",
                args_schema=_schema_to_model(info),
            ))
        except Exception as exc:
            log_event("mcp.tool.wrap_failed", level=logging.WARNING, server=info.server_name, tool=info.name, error=str(exc))
    for server_name, server_cfg in sorted(cfg.get("servers", {}).items(),
                                          key=lambda item: (str(item[0]).casefold(), str(item[0]))):
        if not _server_source_plugin_allowed(server_cfg, source_plugin_id):
            continue
        if server_name not in _servers and not (server_name in _lost and server_cfg.get("enabled")):
            continue
        tools_cfg = server_cfg.get("tools", {})
        safe_server = sanitize_name_component(server_name)
        for helper in (("list_resources", "read_resource") if tools_cfg.get("resources_enabled") else ()) + (
                ("list_prompts", "get_prompt") if tools_cfg.get("prompts_enabled") else ()):
            if _mcp_runtime_name_allowed(f"mcp_{safe_server}_{helper}", allow):
                issued[f"mcp_{safe_server}_{helper}"] = (server_name, helper)
        if tools_cfg.get("resources_enabled"):
            list_name = f"mcp_{safe_server}_list_resources"
            read_name = f"mcp_{safe_server}_read_resource"
            if _mcp_runtime_name_allowed(list_name, allow):
                wrappers.append(StructuredTool.from_function(
                    func=_make_resource_list_func(server_name, enforce_policy=True),
                    name=list_name,
                    description=f"List resources exposed by MCP server '{server_name}'.",
                ))
            if _mcp_runtime_name_allowed(read_name, allow):
                wrappers.append(StructuredTool.from_function(
                    func=_make_resource_read_func(server_name, enforce_policy=True),
                    name=read_name,
                    description=f"Read a resource URI from MCP server '{server_name}'.",
                    args_schema=_ResourceReadArgs,
                ))
        if tools_cfg.get("prompts_enabled"):
            list_name = f"mcp_{safe_server}_list_prompts"
            get_name = f"mcp_{safe_server}_get_prompt"
            if _mcp_runtime_name_allowed(list_name, allow):
                wrappers.append(StructuredTool.from_function(
                    func=_make_prompt_list_func(server_name, enforce_policy=True),
                    name=list_name,
                    description=f"List prompts exposed by MCP server '{server_name}'.",
                ))
            if _mcp_runtime_name_allowed(get_name, allow):
                wrappers.append(StructuredTool.from_function(
                    func=_make_prompt_get_func(server_name, enforce_policy=True),
                    name=get_name,
                    description=f"Get a prompt from MCP server '{server_name}'.",
                    args_schema=_PromptGetArgs,
                ))
    with _runtime_lock:
        _issued.update(issued)
    return wrappers


def _candidates(name: str) -> set[tuple[str, str]]:
    """Every (server, tool or helper) a chat tool name could come from: two apps can share one ("acme" +
    "files_delete" and "acme files" + "delete")."""
    with _runtime_lock:
        return {(info.server_name, info.name) for tools in _catalog.values() for info in tools.values()
                if info.prefixed_name == name} | ({_issued[name]} if name in _issued else set())


def _issued_tool(name: str) -> tuple[str, str] | None:
    """(server, its own tool or helper name) for a chat tool name this runtime issued or discovered; None
    when two apps' tools share that name."""
    found = _candidates(name)
    return found.pop() if len(found) == 1 else None


def issued_tool(name: str) -> tuple[str, str] | None:
    """(server, its own tool name) for a chat tool name this runtime issued; None for a look-alike or a
    name two apps share. Never connects."""
    return _issued_tool(name)


def servers_for_tool(name: str) -> set[str]:
    """Every server a chat tool's name could come from, so leaving an app out leaves out a shared name too."""
    return {server for server, _ in _candidates(name)}


def tools_named(name: str) -> list[tuple[McpToolInfo | None, dict[str, Any]]]:
    """Every tool a chat tool's name could be, each with its server's settings; None in place of a tool for the resource
    and prompt helpers this runtime adds. Never connects."""
    return [(tool_info(server, tool), _get_effective_server_config(server)) for server, tool in sorted(_candidates(name))]


def tool_names(server_name: str) -> list[str]:
    """The tools one server has, as discovered; never connects."""
    with _runtime_lock:
        return list(_catalog.get(server_name) or {})


def tool_info(server_name: str, tool_name: str) -> McpToolInfo | None:
    """A discovered tool of one server, as known now; never connects."""
    with _runtime_lock:
        info = (_catalog.get(server_name) or {}).get(tool_name)
        return copy.copy(info) if info is not None else None


def view_operation(server_name: str, operation: Callable[["McpServerRuntime", float], Any], *, timeout: float = 60) -> Any:
    """Run one view operation (read its HTML, call one of its tools) on that server's own connection."""
    try:
        runtime = _connected(server_name)
    except _UseStopped:
        return "Stopped."
    if runtime.session is None:
        raise RuntimeError("server_not_running")
    deadline = time.monotonic() + timeout
    return _future_result_with_generation_cancellation(_schedule(operation(runtime, deadline)), timeout=timeout + 1,
                                                       stopped_message="Stopped.", label=f"mcp_view.{server_name}.cancel")


def server_for_tool(name: str) -> str | None:
    """The server a chat tool's runtime name comes from: one of its discovered tools, or a resource
    or prompt helper this runtime gave the agent for it. A look-alike name has none. Never connects."""
    found = _issued_tool(name)
    return found[0] if found else None


_HELPER_TITLES = {"list_resources": "List resources", "read_resource": "Read a resource",
                  "list_prompts": "List prompts", "get_prompt": "Get a prompt"}


def tool_title(name: str) -> str:
    """A chat tool's readable title within its app; "" for a name this runtime never issued."""
    found = _issued_tool(name)
    return title_of(*found) if found else ""


def title_of(server: str, tool: str) -> str:
    """One server's tool (or helper) in words: the server's own title, else its own name in words
    ("delete_page" -> "Delete page"). A view names its own app's tool this way, never by a shared name."""
    with _runtime_lock:
        info = (_catalog.get(server) or {}).get(tool)
    if info is not None and info.title:
        return info.title
    if tool in _HELPER_TITLES and info is None:
        return _HELPER_TITLES[tool]
    words = " ".join(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", tool).replace("_", " ").replace("-", " ").split())
    return (words[:1].upper() + words[1:].lower())[:96]


def get_plugin_langchain_tools(
    plugin_id: str,
    allow_names: Iterable[str] | None = None,
    *,
    refresh: bool = True,
) -> list[StructuredTool]:
    return get_langchain_tools(
        allow_names=allow_names,
        source_plugin_id=plugin_id,
        refresh=refresh,
    )


def get_destructive_tool_names(
    allow_names: Iterable[str] | None = None,
    *,
    source_plugin_id: str | None = None,
) -> set[str]:
    """App tools whose access says ask (and every locked one): they need approval at every level but Block,
    which leaves them out (the person under Ask, the reviewer first under Auto, the level itself under Hands-off)."""
    allow = _allow_names_set(allow_names)
    _sync_catalog_from_config()
    with _runtime_lock:
        return {
            info.prefixed_name
            for tools in _catalog.values()
            for info in tools.values()
            if (
                info.enabled
                and info.requires_approval
                and _source_plugin_allowed(info, source_plugin_id)
                and _mcp_runtime_name_allowed(info.prefixed_name, allow)
            )
        }


def info_moves_money(info: McpToolInfo) -> bool:
    """Whether this app tool moves money (PAY0): the one rule for the agent's tools and an app view's calls."""
    return moves_money(info.name, info.destructive)


def get_money_tool_names() -> set[str]:
    """App tools that move money (PAY0): only the person approves them, at every level, Hands-off too."""
    _sync_catalog_from_config()
    with _runtime_lock:
        return {info.prefixed_name for tools in _catalog.values() for info in tools.values()
                if info_moves_money(info)}


def get_spending_tools() -> dict[str, Cost]:
    """App tools that ask and use the account's credits, or may, by name: what their card says about that, and whether
    a yes covers the rest of the chat or that call alone."""
    _sync_catalog_from_config()
    with _runtime_lock:
        return {info.prefixed_name: Cost(info.says, info.once, info.effect == "mutation" or not info.spends)
                for tools in _catalog.values() for info in tools.values()
                if info.enabled and info.says and info.requires_approval}


def get_plugin_destructive_tool_names(
    plugin_id: str,
    allow_names: Iterable[str] | None = None,
) -> set[str]:
    return get_destructive_tool_names(allow_names=allow_names, source_plugin_id=plugin_id)


def get_plugin_tool_records(plugin_id: str) -> list[dict[str, Any]]:
    _sync_catalog_from_config()
    with _runtime_lock:
        infos = [
            info for tools in _catalog.values() for info in tools.values()
            if info.enabled and _source_plugin_allowed(info, plugin_id)
        ]
    records: list[dict[str, Any]] = []
    for info in infos:
        source = dict(info.source or {})
        records.append({
            "runtime_name": info.prefixed_name,
            "parent_name": source.get("server_id") or info.server_name,
            "plugin_id": plugin_id,
            "plugin_name": source.get("plugin_name") or plugin_id,
            "tags": ["mcp"],
            "label": info.name,
            "description": info.description,
            "destructive": info.requires_approval,
            "source": "mcp",
            "server_name": info.server_name,
        })
    return records


def get_catalog_snapshot() -> dict[str, list[dict[str, Any]]]:
    _sync_catalog_from_config()
    with _runtime_lock:
        return {
            server: [info.__dict__.copy() for info in tools.values()]
            for server, tools in _catalog.items()
        }


def get_passive_tool_records() -> list[dict[str, Any]]:
    """Project cached discovery and current known toggles without synchronizing.

    No configuration loading, plugin overlay/secret resolution, connection or
    discovery occurs. Unknown configuration yields unknown enablement. These
    descriptors are observations, never dispatch authorization.
    """
    import sys
    from itertools import islice

    state = sys.modules.get("row_bot.plugins.state")
    plugins = state.get_cached_plugin_enablement() if state is not None else None
    with _runtime_lock:
        infos = [(info.server_name, info.name, info.prefixed_name, info.destructive,
                  info.effect or classify_tool_effect(info.name, info.description),
                  info.source.get("plugin_id") if type(info.source) is dict else None, info.enabled,
                  bool(info.spends) and (info.effect == "mutation" or not info.locked))
                 for info in islice((info for tools in _catalog.values() for info in tools.values()), 10001)]
    requested: dict[str, list[str]] = {}
    for server_name, name, *_ in infos:
        requested.setdefault(server_name, []).append(name)
    config = mcp_config.get_cached_enablement({server: tuple(names) for server, names in requested.items()})
    records = []
    for server_name, name, identity, destructive, effect, plugin_id, runtime_enabled, spends in infos:
        enabled = None
        configured = None
        requires = True if destructive is True or effect in {"unknown", "mutation"} or spends else None
        if type(plugin_id) is str and plugin_id:
            # Overlay tool toggles cannot be resolved without plugin declarations;
            # cached disabled owners are definitive, enabled owners are not enough.
            if plugins is not None and plugins.get(plugin_id, False) is False:
                enabled = False
        elif config is not None:
            server = config["servers"].get(server_name)
            configured = server is not None
            if server is None or config["enabled"] is False or server["enabled"] is False:
                enabled = False
            elif config["enabled"] is True and server["enabled"] is True and type(destructive) is bool:
                enabled = server["tools"].get(name, True)
            if server is not None and type(destructive) is bool:
                requires = asks_first(name, destructive, effect, server["require_approval"], server["run_without_asking"],
                                      spends=spends and effect != "mutation", costs=spends and effect == "mutation",
                                      credits_allowed=server["credits_without_asking"])
        if runtime_enabled is False:
            enabled = False
        records.append({"id": identity, "label": name, "server_name": server_name,
                        "plugin_id": plugin_id, "destructive": destructive,
                        "requires_approval": requires, "enabled": enabled,
                        "configured": configured})
    return records


# A refresh that failed (or a token that stopped working) leaves the SDK wanting a browser it doesn't have.
_SIGN_IN_FAILURES = ("mcp_sign_in_required", "mcp_credentials_unavailable", "mcp_credentials_endpoint_changed",
                     "401 Unauthorized", "invalid_grant", "No redirect handler", "Token exchange failed", "OAuthFlowError",
                     "OAuthTokenError")


def _comes_back(name: str) -> bool:
    """Whether an app's lost connection is expected back by itself, so that it is nothing to act on yet."""
    lost = _lost.get(name)
    return lost is not None and name not in _servers and lost.failed < _RECONNECT_TOLD_AFTER


def get_passive_server_statuses(names: tuple[str, ...]) -> dict[str, dict[str, Any]]:
    """Read bounded instantiated status only, without refreshing its authority."""
    if len(names) > 50:
        raise ValueError("too_many_servers")
    states = {"disabled", "global_disabled", "not_started", "connecting", "connected",
              "error", "stopped", "disconnected", "sdk_missing", "failed", "dependency_missing",
              "stopping", "cleanup_incomplete"}
    with _runtime_lock:
        result = {}
        for name in names:
            status = _statuses.get(name)
            if status is None:
                continue
            count, changed = status.tool_count, getattr(status, "tools_changed", None)
            told = _told(status)
            result[name] = {
                "status": told["status"] if type(told["status"]) is str and told["status"] in states else "unknown",
                "tool_count": count if type(count) is int and 0 <= count <= 10000 else None,
                "connection_present": name in _servers,
                "reconnects": _comes_back(name),
                # A refused or expired account; the error text itself never leaves.
                "sign_in_failed": any(code in str(told.get("last_error", "")) for code in _SIGN_IN_FAILURES),
                "tools_changed": {key: min(value, 10000) for key, value in changed.items()
                                  if key in {"added", "removed", "changed"} and type(value) is int and value > 0}
                                 if type(changed) is dict else {},
                "tools_more": more if type(more := getattr(status, "tools_more", 0)) is int and 0 < more <= 10000 else 0,
                "title": server_title(getattr(status, "title", "")),
                "checking": getattr(_servers.get(name), "checking", None),
                "start_problem": problem if (problem := told.get("start_problem", "")) in START_PROBLEMS else "",
            }
        return result


def get_status_summary() -> dict[str, Any]:
    cfg = _get_effective_config()
    _sync_catalog_from_config(cfg)
    with _runtime_lock:
        # A status outlives its app being turned off or removed. Whether an app is on is what's saved now, and one
        # that was removed is listed only while it still runs.
        configured = cfg.get("servers", {})
        on = {name for name, server in configured.items() if server.get("enabled")}
        statuses = {name: {**_told(status, on=name in on), "enabled": name in on, "reconnects": _comes_back(name)}
                    for name, status in _statuses.items()
                    if name in configured or name in _servers or name in _catalog}
        catalog = {
            server: [info.__dict__.copy() for info in tools.values()]
            for server, tools in _catalog.items()
        }
    for name, server_cfg in cfg.get("servers", {}).items():
        statuses.setdefault(name, McpServerStatus(
            name=name,
            enabled=bool(server_cfg.get("enabled")),
            status="disabled" if not server_cfg.get("enabled") else "not_started",
            transport=str(server_cfg.get("transport", "stdio")),
            source=dict(server_cfg.get("source") or {}),
        ).__dict__.copy())
    return {
        "enabled": bool(cfg.get("enabled")),
        "sdk_available": sdk_available(),
        "sdk_state": sdk_state(),
        "server_count": len(cfg.get("servers", {})),
        "enabled_server_count": sum(1 for server in cfg.get("servers", {}).values() if server.get("enabled")),
        "connected_server_count": sum(1 for status in statuses.values() if status.get("status") == "connected"),
        "tool_count": sum(len(tools) for tools in catalog.values()),
        "enabled_tool_count": sum(1 for tools in catalog.values() for info in tools if info.get("enabled")),
        "destructive_tool_count": sum(1 for tools in catalog.values() for info in tools if info.get("requires_approval")),
        "servers": statuses,
        "tools": catalog,
    }
