"""Connect Trace Engine: its app on this computer hands Row-Bot a key once the person approves it there.

Trace Engine runs AI models on whichever of a person's own computers is free, or online when they set that up in
it, behind one OpenAI-compatible address on 127.0.0.1. Connecting is OAuth's device flow against that address:
Row-Bot shows a short code, the person approves the same code in Trace Engine, and the address and key are saved
as one of their servers. Only 127.0.0.1 is asked, without a proxy and without following a redirect, and only once
the person starts it.

Its address is on this computer, but where a message goes from there is Trace Engine's choice, so it is saved as
"remote" (Over the internet): Row-Bot never takes its models for private ones unless the person says so in Edit,
and connecting again keeps what they chose.

What answers on its port is not trusted: it can be anything that took the port since. Answers are small, checked
and never logged, as one of them holds the key.

Cancel works at every step. A window that closed stops asking how it went, which cancels too (``GONE_SECONDS``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit
import uuid

from row_bot.application.client_platform import ClientPlatformError

logger = logging.getLogger(__name__)

ENDPOINT_ID = "trace-engine"
SCHEME = "traceengine"
OPEN_URL = f"{SCHEME}://connect"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
START_SECONDS = 20  # How long Trace Engine may take to start.
GONE_SECONDS = 15  # The window asks every second or so; one silent for this long has closed.
ANSWER_BYTES = 16 * 1024  # Its answers are a few hundred bytes.
ANSWER_SECONDS = 25  # It holds a token request open for up to ten.
INTERVAL_SECONDS = (1.0, 5.0, 30.0)  # Between two questions: least, when it doesn't say, most.
EXPIRY_SECONDS = (30.0, 300.0, 900.0)  # A code's life: least, when it doesn't say, most.
_KEEP_SECONDS = 600
_WAITING = {"starting", "waiting"}
_USER_CODE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 -]{0,30}[A-Za-z0-9])?")
_SECRET = re.compile(r"[\x21-\x7e]{1,1024}")  # What a request header can carry.
_PATH = re.compile(r"(?:/[A-Za-z0-9._-]{1,64}){0,4}/?")
# Why a connection ended: its phase, and what the person reads.
_ENDINGS = {
    "missing": ("missing", "Row-Bot couldn't open Trace Engine on this computer. Get it, or open it yourself, "
                           "then connect again."),
    "silent": ("missing", "Trace Engine didn't answer. Check that it's open and has finished starting, then "
                          "connect again."),
    "denied": ("denied", "The request was declined in Trace Engine. Connect again for a new code."),
    "expired": ("expired", "The code ran out of time. Connect again for a new one."),
    "busy": ("failed", "Trace Engine has too many requests waiting. Decline the old ones there, or wait five "
                       "minutes, then connect again."),
    "odd": ("failed", "Trace Engine gave an answer Row-Bot can't use. Update Trace Engine, then connect again."),
    "lost": ("failed", "Trace Engine closed or stopped answering. Open it, then connect again."),
    "unsaved": ("failed", "Row-Bot couldn't save the connection. Connect again."),
    "cancelled": ("cancelled", ""),
}
_NO_MODELS = ("Trace Engine is connected, but it listed no models. Add a model in Trace Engine, then press "
              "Refresh next to Trace Engine under Your servers.")


class _Ended(Exception):
    """Why a connection ended: a key of ``_ENDINGS``."""


@dataclass
class _Flow:
    owner_id: str
    flow_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    phase: str = "starting"
    message: str = ""
    user_code: str = ""
    model_count: int | None = None
    execution_location: str | None = None
    seen: float = field(default_factory=time.monotonic)
    stopped: threading.Event = field(default_factory=threading.Event)


@dataclass(frozen=True)
class _Request:
    """A request waiting in Trace Engine for the person's answer."""

    port: int
    device_code: str = field(repr=False)
    user_code: str
    interval: float
    expires_in: float


_FLOWS: dict[str, _Flow] = {}
_LOCK = threading.RLock()
_SAVING = threading.Lock()  # Two windows approved at once are saved one after the other.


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
            "user_code": flow.user_code if flow.phase == "waiting" else None, "message": flow.message,
            "model_count": flow.model_count, "execution_location": flow.execution_location}


def _cancel(flow: _Flow) -> None:
    if flow.phase in _WAITING:
        flow.phase = "cancelled"
        flow.stopped.set()


def _go_on(flow: _Flow, phase: str = "") -> None:
    """Still wanted? Then move to *phase*; after Cancel, or once its window has gone, end here."""
    with _LOCK:
        if flow.phase in _WAITING and time.monotonic() - flow.seen > GONE_SECONDS:
            _cancel(flow)
            flow.message = "Row-Bot's window was away too long, so nothing was connected. Connect again."
        if flow.phase not in _WAITING:
            raise _Ended("cancelled")
        flow.phase = phase or flow.phase


def _run(flow: _Flow) -> None:
    try:
        request = _find(flow)
        key, base_url = _wait_for_key(flow, request)
        _go_on(flow, "saving")  # From here Cancel is too late: the key is being saved.
        try:
            with _SAVING:
                flow.model_count, flow.execution_location = _save(base_url, key)
        except Exception as exc:
            logger.warning("Trace Engine's connection couldn't be saved: %s", type(exc).__name__)
            raise _Ended("unsaved") from None
        phase, message = "done", "" if flow.model_count else _NO_MODELS
    except _Ended as ended:
        phase, message = _ENDINGS[str(ended)]
    except Exception as exc:  # noqa: BLE001 - said to the person; only its kind is logged, never an answer
        logger.warning("Connecting to Trace Engine didn't finish: %s", type(exc).__name__)
        phase, message = _ENDINGS["odd"]
    with _LOCK:
        if flow.phase != "cancelled":
            flow.phase, flow.message = phase, message


def _find(flow: _Flow) -> _Request:
    """The request made in a Trace Engine that answers, opening its app when none does.

    The port it wrote down can be left over from a Trace Engine that ended, or be something else's by now: only
    one that answers as Trace Engine counts."""
    request = _ask(flow)
    if request is not None:
        return request
    if not _open_app():
        raise _Ended("missing")
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline:
        flow.stopped.wait(0.5)
        _go_on(flow)
        request = _ask(flow)
        if request is not None:
            return request
    raise _Ended("silent")


def _ask(flow: _Flow) -> _Request | None:
    """Ask the Trace Engine whose port is written down for a code; None when it isn't one that runs."""
    import httpx
    from row_bot.sandboxes import is_sandbox

    port = _read_port()
    _go_on(flow)
    if port is None:
        return None
    # Trace Engine keeps one approval per name: a sandbox asks as itself, so it never ends Row-Bot's own.
    name = "Row-Bot sandbox" if is_sandbox() else "Row-Bot"
    try:
        status, answer = _post(port, "/oauth/device_authorization", {"client_name": name}, seconds=5)
    except (httpx.HTTPError, ValueError):
        status, answer = 0, {}
    _go_on(flow)  # After Cancel, Trace Engine isn't opened either.
    if status == 429 and answer.get("error") == "slow_down":
        raise _Ended("busy")
    if status != 200 or not {"device_code", "user_code"} <= answer.keys():
        return None
    if not _is(_USER_CODE, answer["user_code"]) or not _is(_SECRET, answer["device_code"]):
        raise _Ended("odd")
    return _Request(port, answer["device_code"], answer["user_code"],
                    _within(answer.get("interval"), INTERVAL_SECONDS), _within(answer.get("expires_in"), EXPIRY_SECONDS))


def _wait_for_key(flow: _Flow, request: _Request) -> tuple[str, str]:
    """The key and the address, once the person approved the code in Trace Engine."""
    import httpx

    flow.user_code = request.user_code
    _go_on(flow, "waiting")
    interval = request.interval
    deadline = time.monotonic() + request.expires_in
    while time.monotonic() < deadline:
        try:
            status, answer = _post(request.port, "/oauth/token",
                                   {"grant_type": DEVICE_GRANT, "device_code": request.device_code})
        except httpx.HTTPError:
            _go_on(flow)
            raise _Ended("lost") from None
        except ValueError:
            _go_on(flow)
            raise _Ended("odd") from None
        _go_on(flow)
        if status == 200:
            if not _is(_SECRET, answer.get("access_token")):
                raise _Ended("odd")
            return answer["access_token"], _checked_address(answer.get("base_url"), request.port)
        error = answer.get("error")
        if error == "access_denied":
            raise _Ended("denied")
        if error in ("expired_token", "invalid_grant"):  # Forgotten there: too old, or it was started again.
            raise _Ended("expired")
        if error == "slow_down":
            interval = min(interval + 5, INTERVAL_SECONDS[2])
        elif error != "authorization_pending":
            raise _Ended("odd")
        flow.stopped.wait(interval)
        _go_on(flow)
    raise _Ended("expired")


def _post(port: int, path: str, body: dict[str, str], *, seconds: float = ANSWER_SECONDS) -> tuple[int, dict[str, Any]]:
    """Ask 127.0.0.1 and read a small JSON object. ``ValueError`` for anything else, never with its text."""
    import httpx

    ends = time.monotonic() + seconds
    data = b""
    with httpx.Client(timeout=httpx.Timeout(seconds, connect=3), trust_env=False, follow_redirects=False) as client:
        with client.stream("POST", f"http://127.0.0.1:{port}{path}", json=body,
                           headers={"Accept": "application/json", "Accept-Encoding": "identity"}) as response:
            for chunk in response.iter_raw(4096):
                data += chunk
                if len(data) > ANSWER_BYTES:
                    raise ValueError("answer_too_large")
                if time.monotonic() > ends:
                    raise ValueError("answer_too_slow")
    try:
        answer = json.loads(data)
    except (ValueError, RecursionError):
        raise ValueError("answer_not_json") from None
    if not isinstance(answer, dict):
        raise ValueError("answer_not_an_object")
    return response.status_code, answer


def _is(pattern: re.Pattern[str], value: Any) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _within(value: Any, limits: tuple[float, float, float]) -> float:
    least, usual, most = limits
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (
            isinstance(value, float) and not math.isfinite(value)):
        return usual
    return float(min(max(value, least), most))


def _checked_address(value: Any, port: int) -> str:
    """Its address for apps: only the Trace Engine that was asked, never another computer or port."""
    try:
        address = urlsplit(value if isinstance(value, str) and len(value) <= 256 else "")
        same = (address.scheme, address.netloc) == ("http", f"127.0.0.1:{port}")
    except ValueError:
        same = False
    if not same or address.query or address.fragment or not _PATH.fullmatch(address.path):
        raise _Ended("odd")
    return f"http://127.0.0.1:{port}{address.path.rstrip('/')}"


def _save(base_url: str, key: str) -> tuple[int, str]:
    """Save it as one of the person's servers; how many models it lists, and where the person has it run.

    Connected again, only its address and key are new: its name, where it runs and the rest stay as the person
    set them."""
    from row_bot.application.live_updates import publish
    from row_bot.application.provider_settings_commands import invalidate_provider_runtime
    from row_bot.providers import custom
    from row_bot.providers.config import provider_config_transaction

    with provider_config_transaction():  # What the person changes meanwhile isn't put back.
        endpoint_id, saved = _saved_endpoint()
        endpoint = saved or {"id": endpoint_id, "name": "Trace Engine", "profile": "generic_openai",
                             "execution_location": "remote"}
        custom.save_custom_endpoint({**endpoint, "base_url": base_url, "auth_required": True, "enabled": True,
                                     "api_key": key})
    invalidate_provider_runtime()  # A chat's client holds the key it was made with.
    try:
        models = len(custom.refresh_custom_endpoint_models(endpoint_id))
    except Exception as exc:  # noqa: BLE001 - connected; Refresh in Settings asks again
        logger.warning("Trace Engine's models couldn't be listed: %s", type(exc).__name__)
        models = 0
    publish("models")
    return models, str(endpoint["execution_location"])


def _saved_endpoint() -> tuple[str, dict[str, Any] | None]:
    """The id Trace Engine has, or gets, among the person's servers, and what is saved under it. A server of
    theirs somewhere else that has this name is never written over."""
    from row_bot.browser.addresses import url_host_kind
    from row_bot.providers import custom

    for number in range(1, 100):
        endpoint_id = ENDPOINT_ID if number == 1 else f"{ENDPOINT_ID}-{number}"
        saved = custom.get_custom_endpoint(endpoint_id)
        if saved is None or url_host_kind(str(saved.get("base_url") or "")) == "this_computer":
            return endpoint_id, saved
    raise ValueError("no_free_endpoint_id")


def _state_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "TraceEngine"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home()) / "TraceEngine"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "TraceEngine"


def _read_port() -> int | None:
    """The port Trace Engine wrote down when it started, or None. It can be out of date: ``_ask`` finds out."""
    try:
        with (_state_dir() / "gateway.json").open("rb") as file:
            port = json.loads(file.read(ANSWER_BYTES))["port"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    return port if type(port) is int and 1024 <= port <= 65535 else None


def _open_app() -> bool:
    """Open Trace Engine by its link; False when no app here takes it. Only once the person pressed Connect.

    Asked first whether an app takes the link: else Windows opens its own window to look for one, and
    ``xdg-open`` a browser."""
    try:
        if sys.platform == "win32":
            import winreg

            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{SCHEME}\shell\open\command"))
            os.startfile(OPEN_URL)
            return True
        if sys.platform == "darwin":
            return _hand_over(["/usr/bin/open", OPEN_URL])
        taken = subprocess.run(["xdg-mime", "query", "default", f"x-scheme-handler/{SCHEME}"],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=False)
        return bool(taken.stdout.strip()) and _hand_over(["xdg-open", OPEN_URL])
    except (OSError, subprocess.SubprocessError):
        return False


def _hand_over(command: list[str]) -> bool:
    """Run the system's opener. ``xdg-open`` can stay for as long as the app it opened runs, so one still
    running has done its work: it is neither waited for nor ended."""
    opener = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        return opener.wait(timeout=5) == 0
    except subprocess.TimeoutExpired:
        return True
