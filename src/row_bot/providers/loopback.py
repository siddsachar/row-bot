"""One browser sign-in's callback on 127.0.0.1, shared by the sign-ins that redirect there (xAI Grok, ChatGPT's
official route)."""
from __future__ import annotations

import html
import io
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse


def wait_for_loopback_callback(
    flow: Any,
    authorize: Callable[[Any, str], Any],
    *,
    path: str,
    label: str,
    error: Callable[[str, str], Exception],
    default_timeout: float,
    open_browser: bool = True,
    browser_open: Any | None = None,
    ready_callback: Any | None = None,
    cancel_event: Any | None = None,
    timeout_seconds: float | None = None,
    receive_timeout: float | None = None,
) -> Any:
    """Serve ``flow.redirect_uri`` until one callback arrives, and return ``authorize(flow, address)``.

    ``error(message, kind)`` makes the provider's own exception; ``authorize`` raises it for an address that isn't
    this sign-in's. The listener binds only 127.0.0.1, and a slow or oversized request can't hold it.
    """
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from socketserver import TCPServer
    import webbrowser

    parsed_redirect = urlparse(flow.redirect_uri)
    port = int(parsed_redirect.port or 0)
    if parsed_redirect.hostname != "127.0.0.1" or (parsed_redirect.path or "") != path or not port:
        raise error(f"The {label} sign-in must return to 127.0.0.1{path}.", "loopback_invalid_redirect")
    result: dict[str, Any] = {}
    redirect_base = f"http://127.0.0.1:{port}{path}"

    def _write_page(handler: BaseHTTPRequestHandler, status_code: int, title: str, detail: str) -> None:
        body = (
            "<!doctype html><html><head><meta charset=\"utf-8\"><title>"
            f"{html.escape(title)}</title></head><body>"
            f"<h1>{html.escape(title)}</h1><p>{html.escape(detail)}</p>"
            "</body></html>"
        ).encode("utf-8")
        handler.send_response(status_code)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Referrer-Policy", "no-referrer")
        handler.end_headers()
        handler.wfile.write(body)

    class _BoundedCallbackReader(io.RawIOBase):
        """Strict clients cannot hold the listener with a trickled header."""

        def __init__(self, connection: Any):
            self.connection = connection
            self.deadline = time.monotonic() + max(0.05, min(1.0, float(receive_timeout)))

        def readable(self) -> bool:
            return True

        def readinto(self, buffer: Any) -> int:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0 or (cancel_event is not None and cancel_event.is_set()):
                raise TimeoutError("Sign-in callback receive ended.")
            self.connection.settimeout(remaining)
            size = self.connection.recv_into(buffer)
            if time.monotonic() >= self.deadline or (cancel_event is not None and cancel_event.is_set()):
                raise TimeoutError("Sign-in callback receive ended.")
            return size

    class _CallbackHandler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            super().setup()
            if receive_timeout is not None:
                self.rfile.close()
                self.rfile = io.BufferedReader(_BoundedCallbackReader(self.connection))

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
            return

        def do_GET(self) -> None:  # noqa: N802 - stdlib callback
            if receive_timeout is not None and (len(self.path.encode("utf-8")) > 16384 or (
                    cancel_event is not None and cancel_event.is_set())):
                _write_page(self, 400, "Sign-in unavailable", "Return to Row-Bot to continue.")
                return
            request = urlparse(self.path)
            if request.path != path:
                result["error"] = error(f"The {label} sign-in returned to an unexpected path.", "loopback_bad_path")
                _write_page(self, 404, f"{label} sign-in failed", "This callback path is not accepted by Row-Bot.")
                return
            callback_value = f"{redirect_base}?{request.query}" if request.query else redirect_base
            try:
                result["authorization"] = authorize(flow, callback_value)
            except Exception as exc:
                result["error"] = exc
                _write_page(self, 400, f"{label} sign-in failed", str(exc))
                return
            _write_page(self, 200, f"{label} connected", "You can close this browser tab and return to Row-Bot.")

    class _LoopbackHTTPServer(HTTPServer):
        allow_reuse_address = True

        def get_request(self):
            connection, address = super().get_request()
            if receive_timeout is not None:
                connection.settimeout(max(0.05, min(1.0, receive_timeout)))
            return connection, address

        def server_bind(self) -> None:
            TCPServer.server_bind(self)
            host, bound = self.socket.getsockname()[:2]
            self.server_name = str(host)
            self.server_port = int(bound)

    try:
        server = _LoopbackHTTPServer(("127.0.0.1", port), _CallbackHandler)
    except OSError as exc:
        raise error(f"The {label} sign-in's port {port} is unavailable. Close the process using it and try again.",
                    "loopback_port_unavailable") from exc

    deadline = time.monotonic() + float(timeout_seconds or default_timeout)
    try:
        if callable(ready_callback):
            ready_callback()
        if open_browser:
            try:
                (browser_open or webbrowser.open)(flow.authorization_url)
            except Exception as exc:
                raise error(f"Could not open the {label} sign-in page: {exc}", "browser_open_failed") from exc
        while time.monotonic() < deadline:
            if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
                raise error(f"The {label} sign-in was cancelled.", "loopback_cancelled")
            remaining = max(0.0, deadline - time.monotonic())
            server.timeout = min(remaining, 0.25) if cancel_event is not None else remaining
            server.handle_request()
            if result.get("authorization") is not None or result.get("error") is not None:
                break
    finally:
        server.server_close()

    if result.get("authorization") is not None:
        return result["authorization"]
    if result.get("error") is not None:
        raise result["error"]
    raise error(f"Timed out waiting for the {label} sign-in in the browser.", "loopback_timeout")
