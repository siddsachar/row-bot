"""Connect Trace Engine: its app on this computer hands Row-Bot a key once the person approves it there.

Trace Engine runs AI models on whichever of a person's own computers is free, behind one OpenAI-compatible
address on 127.0.0.1. Connecting is OAuth's device flow against that address: Row-Bot shows a short code, the
person approves the same code in Trace Engine, and the address and key are saved as one of their servers.
Only 127.0.0.1 is asked, without a proxy and without following a redirect, and only once the person starts it.

Cancel works at every step. A window that closed stops asking how it went, which cancels too (``GONE_SECONDS``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from urllib.parse import urlparse
import uuid

from row_bot.application.client_platform import ClientPlatformError

logger = logging.getLogger(__name__)

ENDPOINT_ID = "trace-engine"
OPEN_URL = "traceengine://connect"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
START_SECONDS = 20  # How long Trace Engine may take to start.
GONE_SECONDS = 15  # The window asks every second or so; one silent for this long has closed.
_KEEP_SECONDS = 600
_WAITING = {"starting", "waiting"}
_MESSAGES = {
    "missing": "Trace Engine isn't open on this computer. Open it, then connect again.",
    "denied": "The request was declined in Trace Engine.",
    "failed": "Connecting to Trace Engine didn't finish. Try again.",
}


class _Ended(Exception):
    """Why a connection ended: a key of ``_MESSAGES``, or ``cancelled``."""


@dataclass
class _Flow:
    owner_id: str
    flow_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    phase: str = "starting"
    user_code: str = ""
    seen: float = field(default_factory=time.monotonic)
    stopped: threading.Event = field(default_factory=threading.Event)


_FLOWS: dict[str, _Flow] = {}
_LOCK = threading.RLock()


def start(*, owner_id: str) -> dict:
    """Start connecting, in place of this window's earlier try."""
    flow = _Flow(owner_id)
    with _LOCK:
        for item in list(_FLOWS.values()):
            if item.owner_id == owner_id:
                _cancel(item)
            if item.phase not in _WAITING and time.monotonic() - item.seen > _KEEP_SECONDS:
                del _FLOWS[item.flow_id]
        _FLOWS[flow.flow_id] = flow
    threading.Thread(target=_run, args=(flow,), daemon=True, name="row-bot-trace-engine").start()
    return _snapshot(flow)


def read(*, owner_id: str, flow_id: str) -> dict:
    with _LOCK:
        flow = _owned(owner_id, flow_id)
        flow.seen = time.monotonic()
        return _snapshot(flow)


def cancel(*, owner_id: str, flow_id: str) -> dict:
    with _LOCK:
        flow = _owned(owner_id, flow_id)
        _cancel(flow)
        return _snapshot(flow)


def _owned(owner_id: str, flow_id: str) -> _Flow:
    flow = _FLOWS.get(flow_id)
    if flow is None or flow.owner_id != owner_id:
        raise ClientPlatformError("not_found")
    return flow


def _snapshot(flow: _Flow) -> dict:
    return {"schema_version": 1, "flow_id": flow.flow_id, "phase": flow.phase,
            "user_code": flow.user_code if flow.phase == "waiting" else None,
            "message": _MESSAGES.get(flow.phase, "")}


def _cancel(flow: _Flow) -> None:
    if flow.phase in _WAITING:
        flow.phase = "cancelled"
        flow.stopped.set()


def _go_on(flow: _Flow, phase: str = "") -> None:
    """Still wanted? Then move to *phase*; after Cancel, or once its window has gone, end here."""
    with _LOCK:
        if time.monotonic() - flow.seen > GONE_SECONDS:
            _cancel(flow)
        if flow.phase not in _WAITING:
            raise _Ended("cancelled")
        flow.phase = phase or flow.phase


def _run(flow: _Flow) -> None:
    try:
        base_url, key = _ask(flow, _find_port(flow))
        _go_on(flow, "saving")  # From here Cancel is too late: the key is being saved.
        _save(base_url, key)
        phase = "done"
    except _Ended as ended:
        phase = str(ended)
    except Exception as exc:  # noqa: BLE001 - said to the person as "didn't finish"
        logger.warning("Connecting to Trace Engine didn't finish: %s", type(exc).__name__)
        phase = "failed"
    with _LOCK:
        if flow.phase != "cancelled":
            flow.phase = phase


def _ask(flow: _Flow, port: int) -> tuple[str, str]:
    """The address and key, once the person approved the code in Trace Engine."""
    import httpx

    # Trace Engine holds a token request open for up to ten seconds.
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30, trust_env=False,
                      follow_redirects=False) as client:
        response = client.post("/oauth/device_authorization", json={"client_name": "Row-Bot"})
        if response.status_code != 200:
            raise _Ended("failed")
        asked = response.json()
        flow.user_code = str(asked["user_code"])[:32]
        _go_on(flow, "waiting")
        interval = float(asked.get("interval", 1))
        deadline = time.monotonic() + float(asked.get("expires_in", 300))
        while time.monotonic() < deadline:
            response = client.post("/oauth/token", json={"grant_type": DEVICE_GRANT,
                                                         "device_code": asked["device_code"]})
            _go_on(flow)
            answer = response.json()
            if response.status_code == 200:
                address = urlparse(answer["base_url"])
                if address.scheme != "http" or address.hostname != "127.0.0.1" or not answer["access_token"]:
                    raise _Ended("failed")
                return answer["base_url"], answer["access_token"]
            if answer.get("error") == "access_denied":
                raise _Ended("denied")
            if answer.get("error") == "slow_down":
                interval += 1
            elif answer.get("error") != "authorization_pending":
                break
            flow.stopped.wait(interval)
            _go_on(flow)
    raise _Ended("failed")


def _save(base_url: str, key: str) -> None:
    from row_bot.application.live_updates import publish
    from row_bot.providers import custom

    custom.save_custom_endpoint({
        "id": ENDPOINT_ID, "name": "Trace Engine", "base_url": base_url, "profile": "generic_openai",
        "execution_location": "local", "auth_required": True, "api_key": key,
    })
    try:
        custom.refresh_custom_endpoint_models(ENDPOINT_ID)
    except Exception:  # noqa: BLE001 - connected; Refresh models in Settings asks again
        logger.warning("Trace Engine's models couldn't be listed", exc_info=True)
    publish("models")


def _find_port(flow: _Flow) -> int:
    port = _read_port()
    _go_on(flow)  # After Cancel, Trace Engine isn't opened.
    if port is None and _open_app():
        deadline = time.monotonic() + START_SECONDS
        while port is None and time.monotonic() < deadline:
            flow.stopped.wait(0.5)
            _go_on(flow)
            port = _read_port()
    _go_on(flow)
    if port is None:
        raise _Ended("missing")
    return port


def _state_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "TraceEngine"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home()) / "TraceEngine"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "TraceEngine"


def _read_port() -> int | None:
    """The port Trace Engine wrote down when it started, or None."""
    try:
        return int(json.loads((_state_dir() / "gateway.json").read_text("utf-8"))["port"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _open_app() -> bool:
    """Open Trace Engine by its link; False when no app here takes it."""
    try:
        if sys.platform == "win32":
            os.startfile(OPEN_URL)
            return True
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        return subprocess.run([opener, OPEN_URL], capture_output=True, timeout=10, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
