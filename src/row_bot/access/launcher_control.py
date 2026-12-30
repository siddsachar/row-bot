"""Authenticated loopback control channel between app and owning launcher."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from enum import StrEnum
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
import json
import os
import re
import secrets
import socket
import threading
import time
from typing import Callable, Mapping
import urllib.error
import urllib.request

from row_bot.environment_secrets import take_secret

LAUNCH_SECRET_ENV = "ROW_BOT_LAUNCH_SECRET"
LAUNCHER_CONTROL_PORT_ENV = "ROW_BOT_LAUNCHER_CONTROL_PORT"
LAUNCHER_CONTROL_NONCE_HEADER = "X-Row-Bot-Control-Nonce"
_NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{22,128}$")
_MAX_REPLAY_NONCES = 256
_NONCE_TTL_SECONDS = 300.0
_MAX_LINK_BODY = 8192
# How long an answered connection waits for the rest of its request, in seconds.
_LAST_READ_S = 1.0
_MAX_PID_BODY = 64
_MAX_PID = 0xFFFFFFFF
_launch_secret = ""


def take_launch_secret() -> None:
    """The server's first step: the key its launcher (or ``sandboxes``) started it with leaves its environment, so
    no program it starts inherits it, and stays in this process's memory."""
    global _launch_secret
    _launch_secret = take_secret(LAUNCH_SECRET_ENV) or ""


def launch_secret() -> str:
    """The key this server shares with its launcher; "" for a server started without one."""
    return _launch_secret


class LauncherControlStatus(StrEnum):
    ACCEPTED = "accepted"
    UNAVAILABLE = "unavailable"
    REJECTED = "rejected"
    # The launcher has read an install link and won't open it: asking again changes nothing (U150).
    LINK_REFUSED = "link_refused"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class LauncherControlResult:
    status: LauncherControlStatus
    restart_required: bool

    @property
    def accepted(self) -> bool:
        return self.status is LauncherControlStatus.ACCEPTED


def _is_loopback(value: object) -> bool:
    try:
        return ip_address(str(value or "")).is_loopback
    except ValueError:
        return False


class LauncherControlServer:
    """Small launcher-owned server exposing only guarded launcher operations.

    Restart, relaunch and shutdown need the launch secret, which only the
    server child holds. Relaunch quits the whole launcher with exit code 75 so
    the native launcher starts the active version again (an update switch).
    Opening the window (a second start of Row-Bot on the same data folder)
    needs its own token, published in the data folder's launcher state and
    good for nothing else; the macOS menu-bar app's Open in Browser uses it
    too, for a signed-in tab only the launcher can make (R31). Quitting (``row-bot --quit``, or Windows closing
    Row-Bot.exe politely) has a token of its own the same way (VF8). An install link (EC-M1) a second start was
    opened with goes with the open token too, as the one body this server reads; it is checked here and again
    by the window that shows it. For one Row-Bot doesn't open, ``open_link`` is called with "", never the link:
    the window comes forward and says so.
    """

    def __init__(
        self,
        restart_child: Callable[[], None],
        *,
        shutdown_launcher: Callable[[], None] | None = None,
        open_window: Callable[[], bool] | None = None,
        open_browser: Callable[[], bool] | None = None,
        open_link: Callable[[str], bool] | None = None,
        relaunch_launcher: Callable[[], None] | None = None,
        quit_launcher: Callable[[], None] | None = None,
        stage: Callable[[bool], bool] | None = None,
        layers: Callable[[bool], bool] | None = None,
        allow_foreground: Callable[[int], bool] | None = None,
        secret: str | None = None,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self.restart_child = restart_child
        self.shutdown_launcher = shutdown_launcher
        self.open_window = open_window
        self.open_browser = open_browser
        self.open_link = open_link
        self.relaunch_launcher = relaunch_launcher
        self.quit_launcher = quit_launcher
        # Buddy's stage windows (WP2): the server opens them while computer use runs, with the secret.
        self.stage = stage
        # Computer use (Windows): the app window's layers leave copies of the screen for a moment (True), or come back,
        # with the secret (``computer_use.captures``).
        self.layers = layers
        # Computer use (Windows): the app window, while it is the one in front, lets Cua Driver's process bring
        # the app Row-Bot works in forward; with the secret, and only for a process the server started.
        self.allow_foreground = allow_foreground
        self.secret = secret or secrets.token_urlsafe(32)
        self.open_token = secrets.token_urlsafe(32)
        self.quit_token = secrets.token_urlsafe(32)
        self._now = now
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._used_nonces: OrderedDict[str, float] = OrderedDict()
        self._nonce_lock = threading.Lock()

    @property
    def port(self) -> int | None:
        if self._httpd is None:
            return None
        return int(self._httpd.server_address[1])

    def child_environment(self) -> dict[str, str]:
        port = self.port
        if port is None:
            return {}
        return {
            LAUNCH_SECRET_ENV: self.secret,
            LAUNCHER_CONTROL_PORT_ENV: str(port),
        }

    def _consume_nonce(self, nonce: str) -> bool:
        if not _NONCE_RE.fullmatch(nonce):
            return False
        now = self._now()
        cutoff = now - _NONCE_TTL_SECONDS
        with self._nonce_lock:
            while self._used_nonces:
                _oldest, created = next(iter(self._used_nonces.items()))
                if created > cutoff:
                    break
                self._used_nonces.popitem(last=False)
            if nonce in self._used_nonces:
                return False
            if len(self._used_nonces) >= _MAX_REPLAY_NONCES:
                self._used_nonces.popitem(last=False)
            self._used_nonces[nonce] = now
        return True

    def start(self) -> int:
        if self._httpd is not None:
            assert self.port is not None
            return self.port

        controller = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "RowBotLauncherControl/1"
            sys_version = ""

            def log_message(self, _format: str, *_args: object) -> None:
                return

            def _respond(self, status: int, payload: Mapping[str, object]) -> None:
                body = json.dumps(dict(payload), separators=(",", ":")).encode(
                    "utf-8"
                )
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def finish(self) -> None:
                """Close once the rest of the request is in: a refusal answers before it reads all of it, and a
                connection closed with that still arriving is reset, which on Windows drops the answer too."""
                until = time.monotonic() + _LAST_READ_S
                try:
                    self.connection.shutdown(socket.SHUT_WR)
                    while (left := until - time.monotonic()) > 0:
                        self.connection.settimeout(left)
                        if not self.connection.recv(4096):
                            break
                except OSError:
                    pass
                super().finish()

            def do_POST(self) -> None:  # noqa: N802
                if not _is_loopback(self.client_address[0]):
                    self._respond(403, {"ok": False, "error": "loopback_required"})
                    return
                # Only Row-Bot's own processes call this; a web page posting to loopback
                # always carries an Origin, and is never let in (VF8).
                if self.headers.get("Origin") is not None:
                    self._respond(403, {"ok": False, "error": "browser_refused"})
                    return
                routes = {
                    "/v1/restart-child": (controller.restart_child, controller.secret),
                    "/v1/shutdown-launcher": (
                        controller.shutdown_launcher,
                        controller.secret,
                    ),
                    "/v1/open-window": (controller.open_window, controller.open_token),
                    # The macOS menu-bar app's Open in Browser: a signed-in tab only this launcher can make.
                    "/v1/open-browser": (controller.open_browser, controller.open_token),
                    # A row-bot://add-app link from a second start: Add from link or file, filled in.
                    "/v1/open-link": (controller.open_link, controller.open_token),
                    "/v1/relaunch": (controller.relaunch_launcher, controller.secret),
                    "/v1/quit": (controller.quit_launcher, controller.quit_token),
                    "/v1/stage-show": (
                        (lambda: controller.stage(True)) if controller.stage else None,
                        controller.secret,
                    ),
                    "/v1/stage-hide": (
                        (lambda: controller.stage(False)) if controller.stage else None,
                        controller.secret,
                    ),
                    "/v1/layers-leave": (
                        (lambda: controller.layers(True)) if controller.layers else None,
                        controller.secret,
                    ),
                    "/v1/layers-back": (
                        (lambda: controller.layers(False)) if controller.layers else None,
                        controller.secret,
                    ),
                    "/v1/allow-foreground": (controller.allow_foreground, controller.secret),
                }
                callback, token = routes.get(self.path, (None, ""))
                if callback is None:
                    self._respond(404, {"ok": False, "error": "not_found"})
                    return
                authorization = str(self.headers.get("Authorization") or "")
                expected = f"Bearer {token}"
                if not hmac.compare_digest(authorization, expected):
                    self._respond(403, {"ok": False, "error": "invalid_control"})
                    return
                nonce = str(
                    self.headers.get(LAUNCHER_CONTROL_NONCE_HEADER) or ""
                ).strip()
                if not controller._consume_nonce(nonce):
                    self._respond(409, {"ok": False, "error": "replay_rejected"})
                    return
                try:
                    content_length = int(self.headers.get("Content-Length") or "0")
                except ValueError:
                    self._respond(400, {"ok": False, "error": "invalid_request"})
                    return
                if self.path == "/v1/open-link":
                    self._open_link(content_length)
                    return
                if self.path == "/v1/allow-foreground":
                    self._allow_foreground(content_length)
                    return
                if content_length not in {0}:
                    self._respond(400, {"ok": False, "error": "body_not_allowed"})
                    return
                if self.path in {"/v1/open-window", "/v1/open-browser"}:
                    # Quick and answered in place: a launcher that is quitting
                    # says so, and the second start waits to take over.
                    if callback():
                        self._respond(202, {"ok": True, "accepted": True})
                    else:
                        self._respond(409, {"ok": False, "error": "launcher_quitting"})
                    return
                if self.path in {"/v1/stage-show", "/v1/stage-hide"}:
                    # Answered in place: no app window (or one that can't show the stage) means
                    # computer use keeps its own Stop bar.
                    if callback():
                        self._respond(202, {"ok": True, "accepted": True})
                    else:
                        self._respond(409, {"ok": False, "error": "stage_unavailable"})
                    return
                if self.path in {"/v1/layers-leave", "/v1/layers-back"}:
                    if callback():
                        self._respond(202, {"ok": True, "accepted": True})
                    else:
                        self._respond(409, {"ok": False, "error": "layers_unavailable"})
                    return
                self._respond(202, {"ok": True, "accepted": True})
                threading.Thread(
                    target=callback,
                    daemon=True,
                    name={
                        "/v1/shutdown-launcher": "row-bot-launcher-shutdown",
                        "/v1/relaunch": "row-bot-launcher-relaunch",
                        "/v1/quit": "row-bot-launcher-quit",
                    }.get(self.path, "row-bot-child-restart"),
                ).start()

            def _open_link(self, content_length: int) -> None:
                # Imported here: this module loads before the profile restore, which loads nothing else.
                from row_bot.integrations.install_link import InstallLinkRefused, parse_install_link

                if not 0 < content_length <= _MAX_LINK_BODY:
                    self._respond(400, {"ok": False, "error": "invalid_request"})
                    return
                try:
                    payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
                    link = payload["link"] if isinstance(payload, dict) and set(payload) == {"link"} else None
                except (UnicodeDecodeError, ValueError):
                    link = None
                if not isinstance(link, str):
                    self._respond(400, {"ok": False, "error": "invalid_request"})
                    return
                try:
                    parse_install_link(link)
                except InstallLinkRefused:
                    link = ""
                assert controller.open_link is not None
                if controller.open_link(link):
                    self._respond(202, {"ok": True, "accepted": True})
                else:
                    self._respond(409, {"ok": False, "error": "launcher_quitting"})

            def _allow_foreground(self, content_length: int) -> None:
                # Exactly {"pid": <a process id>}, nothing else; answered in place.
                pid = None
                if 0 < content_length <= _MAX_PID_BODY:
                    try:
                        payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
                    except (UnicodeDecodeError, ValueError):
                        payload = None
                    value = payload.get("pid") if isinstance(payload, dict) and set(payload) == {"pid"} else None
                    if type(value) is int and 0 < value <= _MAX_PID:
                        pid = value
                if pid is None:
                    self._respond(400, {"ok": False, "error": "invalid_pid"})
                    return
                assert controller.allow_foreground is not None
                if controller.allow_foreground(pid):
                    self._respond(202, {"ok": True, "accepted": True})
                else:
                    self._respond(409, {"ok": False, "error": "foreground_refused"})

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            daemon=True,
            name="row-bot-launcher-control",
        )
        self._thread.start()
        assert self.port is not None
        return self.port

    def stop(self) -> None:
        server, thread = self._httpd, self._thread
        self._httpd = None
        self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)


def request_launcher_restart(
    *,
    environ: Mapping[str, str] | None = None,
    timeout: float = 3.0,
) -> LauncherControlResult:
    """Ask the owning launcher to restart its child, or request manual restart."""
    return _request_launcher("/v1/restart-child", environ=environ, timeout=timeout)


def request_launcher_relaunch(
    *,
    environ: Mapping[str, str] | None = None,
    timeout: float = 3.0,
) -> LauncherControlResult:
    """Ask the owning launcher to quit and be started again (exit code 75).

    The native launcher then starts whatever ``state.json`` makes active, so
    this is how a switched update takes effect without the person quitting.
    """
    return _request_launcher("/v1/relaunch", environ=environ, timeout=timeout)


def request_allow_foreground(
    pid: int,
    *,
    environ: Mapping[str, str] | None = None,
    timeout: float = 1.0,
) -> LauncherControlResult:
    """Ask the owning launcher to have the app window, while it is the one in front, let process *pid* (Cua
    Driver's) set the foreground window once (Windows' ``AllowSetForegroundWindow``). Refused (``REJECTED``) when
    the window isn't in front or *pid* isn't a process the server started; ``UNAVAILABLE`` with no launcher."""
    body = json.dumps({"pid": int(pid)}, separators=(",", ":")).encode("utf-8")
    return _request_launcher("/v1/allow-foreground", environ=environ, timeout=timeout, body=body)


def _request_launcher(
    path: str,
    *,
    environ: Mapping[str, str] | None,
    timeout: float,
    body: bytes = b"",
) -> LauncherControlResult:
    env = os.environ if environ is None else environ
    secret = launch_secret() if environ is None else str(env.get(LAUNCH_SECRET_ENV) or "")
    raw_port = str(env.get(LAUNCHER_CONTROL_PORT_ENV) or "")
    if len(secret) < 32:
        return LauncherControlResult(LauncherControlStatus.UNAVAILABLE, True)
    try:
        port = int(raw_port)
    except ValueError:
        return LauncherControlResult(LauncherControlStatus.UNAVAILABLE, True)
    if not 1 <= port <= 65535:
        return LauncherControlResult(LauncherControlStatus.UNAVAILABLE, True)
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {secret}",
            LAUNCHER_CONTROL_NONCE_HEADER: secrets.token_urlsafe(24),
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=max(0.1, min(timeout, 10.0))) as response:
            accepted = int(getattr(response, "status", 0)) == 202
    except urllib.error.HTTPError:
        return LauncherControlResult(LauncherControlStatus.REJECTED, True)
    except (OSError, urllib.error.URLError, TimeoutError):
        return LauncherControlResult(LauncherControlStatus.ERROR, True)
    return LauncherControlResult(
        LauncherControlStatus.ACCEPTED if accepted else LauncherControlStatus.ERROR,
        not accepted,
    )


def request_stage(
    show: bool,
    *,
    environ: Mapping[str, str] | None = None,
    timeout: float = 3.0,
) -> LauncherControlResult:
    """Ask the owning launcher to open (or close) Buddy's stage windows in the app window's process."""
    return _request_launcher(
        "/v1/stage-show" if show else "/v1/stage-hide", environ=environ, timeout=timeout
    )


def request_layers(
    leave: bool,
    *,
    environ: Mapping[str, str] | None = None,
    timeout: float = 1.0,
) -> LauncherControlResult:
    """Ask the owning launcher to have the app window's layers leave copies of the screen for a moment, or come back.
    They come back by themselves too (``computer_use.captures.OUT_SECONDS``)."""
    return _request_launcher("/v1/layers-leave" if leave else "/v1/layers-back", environ=environ, timeout=timeout)


def request_open_window(
    port: int, token: str, *, timeout: float = 3.0
) -> LauncherControlStatus:
    """Ask the launcher that owns this data folder to show Row-Bot."""
    return _request_with_token("/v1/open-window", port, token, timeout)


def request_open_browser(
    port: int, token: str, *, timeout: float = 3.0
) -> LauncherControlStatus:
    """Ask the launcher that owns this data folder to open Row-Bot in the browser, signed in (R31)."""
    return _request_with_token("/v1/open-browser", port, token, timeout)


def request_open_link(
    port: int, token: str, link: str, *, timeout: float = 3.0
) -> LauncherControlStatus:
    """Ask the launcher that owns this data folder to open an install link (EC-M1) in its window; "" for one that
    was refused, which the window says. A launcher from before that answers ``LINK_REFUSED`` and shows nothing."""
    body = json.dumps({"link": link}, separators=(",", ":")).encode("utf-8")
    return _request_with_token("/v1/open-link", port, token, timeout, body)


def request_quit(port: int, token: str, *, timeout: float = 3.0) -> LauncherControlStatus:
    """Ask the launcher that owns this data folder to quit, as the tray's Quit does (VF8)."""
    return _request_with_token("/v1/quit", port, token, timeout)


def _request_with_token(
    path: str, port: int, token: str, timeout: float, body: bytes = b""
) -> LauncherControlStatus:
    headers = {
        "Authorization": f"Bearer {token}",
        LAUNCHER_CONTROL_NONCE_HEADER: secrets.token_urlsafe(24),
    }
    if body:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        f"http://127.0.0.1:{int(port)}{path}",
        data=body,
        method="POST",
        headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=max(0.1, min(timeout, 10.0))) as response:
            accepted = int(getattr(response, "status", 0)) == 202
    except urllib.error.HTTPError as error:
        if error.code == 400 and path == "/v1/open-link":
            return LauncherControlStatus.LINK_REFUSED
        return (
            LauncherControlStatus.UNAVAILABLE
            if error.code == 404
            else LauncherControlStatus.REJECTED
        )
    except (OSError, ValueError, urllib.error.URLError, TimeoutError):
        return LauncherControlStatus.ERROR
    return LauncherControlStatus.ACCEPTED if accepted else LauncherControlStatus.ERROR


__all__ = [
    "LAUNCHER_CONTROL_NONCE_HEADER",
    "LAUNCHER_CONTROL_PORT_ENV",
    "LAUNCH_SECRET_ENV",
    "LauncherControlResult",
    "LauncherControlServer",
    "LauncherControlStatus",
    "request_allow_foreground",
    "request_launcher_relaunch",
    "request_layers",
    "request_launcher_restart",
    "request_open_link",
    "request_open_window",
    "request_quit",
    "request_stage",
    "launch_secret",
    "take_launch_secret",
]
