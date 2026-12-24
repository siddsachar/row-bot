"""Explicit subscription account actions over the retained provider auth owners."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    import httpx

import asyncio
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import logging
import threading
import time
from typing import Any
from urllib.parse import urlparse
import uuid

from row_bot.providers.config import load_provider_config, provider_config_revision, ProviderConfigError
from row_bot.runtime import admissions

# ChatGPT's two ways in (C1): the Codex sign-in first, then OpenAI's official programme.
PROVIDERS = ("codex", "chatgpt_siwc", "xai_oauth")
# The loopback sign-ins: the browser returns to 127.0.0.1, or the person pastes the address it ended on.
LOOPBACK = frozenset({"chatgpt_siwc", "xai_oauth"})
ACTIONS = frozenset({"start", "check", "submit", "cancel", "disconnect", "restore", "acknowledge"})
# A second Start from the same window picks up its waiting sign-in (the same page and code) while it has at
# least this long left; with less, a new one replaces it (V3).
REUSE_SECONDS = 60
logger = logging.getLogger(__name__)


class SubscriptionError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class SubscriptionAccountSnapshot:
    provider_id: str
    revision: str
    saved_state: str
    credential_storage: str
    has_recovery: bool
    expires_at: str | None
    runtime_state: str = "unknown"
    notice: str | None = None


@dataclass(frozen=True)
class SubscriptionAccountsSnapshot:
    schema_version: int
    revision: str
    accounts: tuple[SubscriptionAccountSnapshot, ...]


def offered() -> tuple[str, ...]:
    """The sign-ins this Row-Bot offers: ChatGPT's official route is off on a managed host (C1, ``hosting``)."""
    from row_bot.hosting import official_chatgpt_sign_in

    return PROVIDERS if official_chatgpt_sign_in() else tuple(p for p in PROVIDERS if p != "chatgpt_siwc")


def _provider(provider_id: str) -> None:
    if provider_id not in offered():
        raise SubscriptionError("not_found")


def _connection_changed(provider_id: str, *, connected: bool = True) -> None:
    """A sign-in was saved, removed or restored: runtimes forget the old one, Settings › Models shows it (B411)."""
    from row_bot.application.client_diagnosis import recheck_sign_ins
    from row_bot.application.provider_settings_commands import invalidate_provider_runtime
    from row_bot.providers.model_catalog_cache import provider_connection_changed
    invalidate_provider_runtime()
    provider_connection_changed(provider_id, connected=connected)
    recheck_sign_ins()  # Monitor's kept sign-in check follows at once (W18).
    if provider_id == "codex" and connected:
        _default_image_model_to_chatgpt()


def _default_image_model_to_chatgpt() -> None:
    """A ChatGPT plan makes images too: with no image model chosen yet, it becomes ChatGPT's, switched on."""
    from row_bot.providers.codex_media import CODEX_IMAGE_MODEL, codex_images_plan_note
    from row_bot.tools import registry as tool_registry
    try:
        if tool_registry.get_tool_config("image_gen", "model", None) or codex_images_plan_note():
            return
        tool_registry.set_tool_config("image_gen", "model", f"codex/{CODEX_IMAGE_MODEL}")
        # "Make me a picture" then just works, with no "Turn on Image Generation?" first.
        tool_registry.set_enabled("image_gen", True)
    except Exception:
        logger.warning("Could not default the image model to ChatGPT", exc_info=True)


def _expiry(value: Any) -> str | None:
    try:
        if not isinstance(value, str) or len(value) > 80:
            return None
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc).isoformat() if parsed.tzinfo else None
    except ValueError:
        return None


def _account(provider_id: str, cfg: dict, revision: str) -> SubscriptionAccountSnapshot:
    entry = cfg.get("providers", {}).get(provider_id, {})
    configured = entry.get("configured")
    state = "metadata_only" if configured is True and entry.get("source") == "external_cli" else "disconnected" if not entry or configured is False or entry.get("oauth_bundle_ref") == {"cleared": True} else "saved" if configured is True else "unavailable"
    storage = entry.get("secret_storage")
    return SubscriptionAccountSnapshot(provider_id, revision, state,
        "durable" if storage in {"keyring", "encrypted_file"} else "session" if storage == "session" else "unknown",
        isinstance(entry.get("oauth_bundle_previous"), dict), _expiry(entry.get("expires_at")),
        notice=_notice(entry, state) if provider_id == "chatgpt_siwc" else None)


def _notice(entry: dict, state: str) -> str | None:
    """What the official ChatGPT route says beside its sign-in, most pressing first (C1)."""
    if state != "saved":
        return "sign_out_unconfirmed" if entry.get("sign_out_unconfirmed") else None
    if entry.get("not_eligible"):
        return "not_eligible"
    if not entry.get("plan_usage"):
        return "plan_usage_off"
    from row_bot.providers.chatgpt_siwc import usage_paused
    if usage_paused():
        return "usage_limited"
    return None if entry.get("notice_seen") else "plan_notice"


def read_accounts(*, validate: Callable[[], None] = lambda: None) -> SubscriptionAccountsSnapshot:
    validate()
    cfg = load_provider_config(strict=True)
    revision = provider_config_revision(cfg)
    result = SubscriptionAccountsSnapshot(1, revision, tuple(_account(provider, cfg, revision) for provider in offered()))
    validate()
    return result


def _value(operation: str, value: Any) -> str | None:
    if operation != "submit":
        if value is not None:
            raise SubscriptionError("invalid_command")
        return None
    try:
        if type(value) is not str or not value.strip() or len(value.encode("utf-8")) > 16384 or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError
    except (ValueError, UnicodeError):
        raise SubscriptionError("invalid_command") from None
    return value


def review_action(provider_id: str, provider_revision: str, operation: str, value: str | None = None, *,
                  flow_id: str | None = None, server_epoch: str | None = None, validate: Callable[[], None]) -> dict:
    _provider(provider_id)
    if operation not in ACTIONS:
        raise SubscriptionError("invalid_command")
    value = _value(operation, value)
    if operation in {"check", "submit", "cancel"}:
        if not isinstance(flow_id, str) or len(flow_id) != 36 or not isinstance(server_epoch, str) or len(server_epoch) != 36:
            raise SubscriptionError("invalid_command")
    elif flow_id is not None or server_epoch is not None:
        raise SubscriptionError("invalid_command")
    snapshot = read_accounts(validate=validate)
    if snapshot.revision != provider_revision:
        raise SubscriptionError("revision_conflict")
    intent = {"provider_id": provider_id, "provider_revision": provider_revision, "operation": operation, "value": value,
              "flow_id": flow_id, "server_epoch": server_epoch}
    return {key: intent[key] for key in ("provider_id", "provider_revision", "operation", "flow_id", "server_epoch")} | {"action_digest": admissions.keyed_digest(intent)}


@dataclass(frozen=True)
class SubscriptionFlowSnapshot:
    flow_id: str
    server_epoch: str
    provider_id: str
    provider_revision: str
    state: str
    method: str
    authorization_url: str | None
    device_code: str | None
    expires_at: str | None
    quiescent: bool


class _BoundedClient:
    """Provider-compatible bounded requests; owns cancellation through completion."""
    def __init__(self, validate: Callable[[], None]):
        self.validate = validate
        self.lock = threading.Lock()
        self.loop = None
        self.task = None
        self.closed = False

    def close(self) -> None:
        with self.lock:
            self.closed = True
            if self.loop is not None and self.task is not None:
                try:
                    self.loop.call_soon_threadsafe(self.task.cancel)
                except RuntimeError:
                    # A request may have finished closing its loop immediately
                    # before its synchronous finally clears these references.
                    pass

    def _request(self, method, url, **kwargs):
        import httpx
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.username or parsed.password:
            raise SubscriptionError("subscription_endpoint_invalid")
        async def receive() -> httpx.Response:
            with self.lock:
                if self.closed:
                    raise SubscriptionError("subscription_cancelled")
                self.loop, self.task = asyncio.get_running_loop(), asyncio.current_task()
            self.validate()
            timeout = min(30.0, float(kwargs.pop("timeout", 30)))
            headers = {**kwargs.pop("headers", {}), "Accept-Encoding": "identity"}
            async with asyncio.timeout(timeout):
                async with httpx.AsyncClient(follow_redirects=False) as client:
                    async with client.stream(method, url, headers=headers, timeout=timeout, **kwargs) as response:
                        if response.headers.get("content-encoding", "identity").lower() not in {"identity", ""}:
                            raise SubscriptionError("subscription_response_invalid")
                        data = bytearray()
                        async for chunk in response.aiter_raw():
                            self.validate()
                            if len(data) + len(chunk) > 256 * 1024:
                                raise SubscriptionError("subscription_response_invalid")
                            data.extend(chunk)
                        self.validate()
                        content_type = response.headers.get("content-type", "application/json")
                        content_type = "text/event-stream" if content_type.startswith("text/event-stream") else "application/json"
                        return httpx.Response(response.status_code, content=bytes(data), headers={"content-type": content_type}, request=response.request)
        try:
            return asyncio.run(receive())
        except asyncio.CancelledError:
            raise SubscriptionError("subscription_cancelled") from None
        finally:
            with self.lock:
                self.loop = self.task = None

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self._request("POST", url, **kwargs)

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self._request("GET", url, **kwargs)


@dataclass
class _Flow:
    flow_id: str
    owner_id: str
    provider_id: str
    revision: str
    deadline: float
    state: str = "starting"
    method: str = "authorization_code"
    flow: Any = None
    authorization: Any = None
    pending_tokens: Any = None
    pending_command: str | None = None
    start_command: str | None = None
    active: bool = False
    listening: bool = False
    cancel: threading.Event = field(default_factory=threading.Event)
    listener_stop: threading.Event = field(default_factory=threading.Event)
    client: Any = None
    thread: threading.Thread | None = None
    listener_error: bool = False
    published: bool = False
    command_finished: bool = False
    operation_kind: str = "signin"
    probe_result: dict | None = None


class SubscriptionFlows:
    """Host-injected bounded lifecycle; all provider effects require explicit calls."""
    def __init__(self, *, client_factory: Callable = _BoundedClient, clock: Callable[[], float] = time.monotonic,
                 listener: Callable | None = None):
        self.server_epoch = str(uuid.uuid4())
        self._client_factory, self._clock, self._listener = client_factory, clock, listener
        self._lock = threading.RLock()
        self._flows: dict[str, _Flow] = {}
        self._closed = False

    def _lookup(self, owner_id: str, flow_id: str, epoch: str) -> _Flow:
        with self._lock:
            flow = self._flows.get(flow_id)
            if self._closed or epoch != self.server_epoch or flow is None or flow.owner_id != owner_id or flow.operation_kind != "signin":
                raise SubscriptionError("subscription_flow_unavailable")
            return flow

    def _snapshot(self, flow: _Flow) -> SubscriptionFlowSnapshot:
        with self._lock:
            public = flow.flow if not flow.cancel.is_set() and flow.state not in {"connected", "uncertain", "expired"} else None
            state = "connected" if flow.published else "draining" if flow.cancel.is_set() and (flow.active or flow.listening) else "cancelled" if flow.cancel.is_set() else "expired" if self._clock() >= flow.deadline and flow.state != "connected" else flow.state
            return SubscriptionFlowSnapshot(flow.flow_id, self.server_epoch, flow.provider_id, flow.revision, state, flow.method,
                getattr(public, "verification_uri", None) or getattr(public, "authorization_url", None),
                getattr(public, "user_code", None), _expiry(getattr(public, "expires_at", None)), not flow.active and not flow.listening)

    def read(self, *, owner_id: str, flow_id: str, server_epoch: str, validate: Callable[[], None]) -> SubscriptionFlowSnapshot:
        validate()
        result = self._snapshot(self._lookup(owner_id, flow_id, server_epoch))
        validate()
        return result

    def _guard(self, flow: _Flow, validate: Callable[[], None]):
        validate()
        if self._closed or flow.cancel.is_set():
            raise SubscriptionError("subscription_cancelled")
        if self._clock() >= flow.deadline:
            raise SubscriptionError("subscription_expired")
        if provider_config_revision(load_provider_config(strict=True)) != flow.revision:
            raise SubscriptionError("revision_conflict")
        if flow.pending_command:
            command = admissions.read_command_metadata(flow.owner_id, flow.pending_command)
            if command is not None and command["status"] == "rejected":
                raise SubscriptionError("subscription_cancelled")
        validate()
        if flow.cancel.is_set() or self._closed:
            raise SubscriptionError("subscription_cancelled")

    def _cancel(self, flow: _Flow):
        with self._lock:
            flow.cancel.set()
            flow.listener_stop.set()
            client = flow.client
            if not flow.active:
                flow.pending_tokens = flow.authorization = flow.flow = None
        if client is not None:
            client.close()

    def _replace_waiting(self, provider_id: str, command_id: object) -> None:
        """A new Start replaces an earlier sign-in that only waits for the person (the newest wins).

        A page closed or reloaded mid-sign-in (a phone switching tabs to the provider's page, a
        first run opened again) leaves its sign-in waiting for up to ten minutes, bound to a window
        that is gone; starting again replaces it instead of reading "busy", as Claude's sign-in
        does. Every signed-in window is the owner's. A sign-in whose check, exchange or save is
        running is never touched: that Start still reads "busy".
        """
        with self._lock:
            stale = [item for item in self._flows.values()
                     if item.provider_id == provider_id
                     and item.start_command != command_id and not item.active and not item.published
                     and not item.cancel.is_set() and item.pending_tokens is None and item.state == "waiting"]
        for item in stale:
            self._cancel(item)
            if item.thread is not None and item.thread is not threading.current_thread():
                item.thread.join(2)

    def _waiting_for(self, owner_id: str, provider_id: str, command_id: object) -> _Flow | None:
        """This window's sign-in to this provider that only waits for the person, with time left (V3)."""
        with self._lock:
            return next((item for item in reversed(tuple(self._flows.values()))
                         if item.owner_id == owner_id and item.provider_id == provider_id
                         and item.operation_kind == "signin" and item.start_command != command_id
                         and item.state == "waiting" and item.flow is not None and not item.active
                         and not item.published and not item.cancel.is_set() and item.pending_tokens is None
                         and item.deadline - self._clock() >= REUSE_SECONDS), None)

    def _start_again(self, owner_id: str, key: str, command: dict, flow: _Flow, validate: Callable[[], None],
                     validate_review: Callable[[dict], None]) -> dict:
        """A Start answered with the window's waiting sign-in: nothing new is asked of the provider, so the page
        already open, and the code on it, stay the ones that finish it (V3)."""
        payload = command["payload"]
        try:
            replay = admissions.claim_command(owner_id, key, command, f"subscription:{flow.provider_id}")
        except admissions.AdmissionError as exc:
            raise SubscriptionError(str(exc)) from None
        if replay is not None:
            validate()
            return {**replay, "flow": asdict(self._snapshot(flow))}
        try:
            validate_review(review_action(flow.provider_id, payload.get("provider_revision"), "start",
                                          payload.get("value"), validate=validate))
        except Exception:
            admissions.reject_command(owner_id, key, "subscription_review_invalid")
            raise SubscriptionError("subscription_review_invalid") from None
        result = self._result(command["command_id"], flow)
        admissions.complete_command(owner_id, key, self._durable(result))
        validate()
        return result

    def revoke_owner(self, owner_id: str) -> bool:
        with self._lock:
            retained = list(self._flows.values())
        for flow in retained:
            if flow.owner_id == owner_id:
                self._cancel(flow)
        with self._lock:
            return not any(flow.owner_id == owner_id and (flow.active or flow.listening) for flow in self._flows.values())

    def dispose(self) -> bool:
        with self._lock:
            self._closed = True
            retained = list(self._flows.values())
        for flow in retained:
            self._cancel(flow)
        return not self.has_pending()

    def has_pending(self) -> bool:
        with self._lock:
            return any(flow.active or flow.listening or (not flow.cancel.is_set() and flow.state not in {"connected", "expired"}) for flow in self._flows.values())

    @contextmanager
    def probe_operation(self, *, owner_id: str, command_id: str, provider_id: str,
                        revision: str, validate: Callable[[], None]) -> Iterator[tuple[_Flow, Callable[[], None]]]:
        """Share sign-in exclusion and shutdown with one explicit reviewed probe."""
        validate()
        _provider(provider_id)
        if not isinstance(command_id, str) or not command_id or len(command_id) > 128:
            raise SubscriptionError("invalid_command")
        with self._lock:
            if self._closed:
                raise SubscriptionError("subscription_flow_unavailable")
            if any(item.provider_id == provider_id and (item.active or item.listening or
                (not item.cancel.is_set() and item.state not in {"connected", "expired", "uncertain"})) for item in self._flows.values()):
                raise SubscriptionError("subscription_busy")
            if len(self._flows) >= 32:
                disposable = next((item for item in self._flows.values() if not item.active and not item.listening and
                    (item.cancel.is_set() or item.state == "connected")), None)
                if disposable is None:
                    raise SubscriptionError("subscription_capacity")
                self._flows.pop(disposable.flow_id)
            flow = _Flow(str(uuid.uuid4()), owner_id, provider_id, revision, self._clock() + 90,
                state="checking", active=True, pending_command=command_id, operation_kind="probe")
            self._flows[flow.flow_id] = flow
        try:
            yield flow, lambda: self._guard(flow, validate)
        except BaseException:
            flow.state = "uncertain"
            raise
        finally:
            try:
                if flow.client is not None:
                    flow.client.close()
            finally:
                with self._lock:
                    flow.active, flow.client = False, None
                    if flow.probe_result is not None:
                        flow.state = "connected"

    def probe_status(self, *, owner_id: str, command_id: str, validate: Callable[[], None]) -> dict | None:
        validate()
        with self._lock:
            flow = next((item for item in reversed(tuple(self._flows.values())) if item.operation_kind == "probe" and
                item.owner_id == owner_id and item.pending_command == command_id), None)
            if flow is None:
                return None
            result = {"command_id": command_id, "provider_id": flow.provider_id,
                "state": "completed" if flow.probe_result is not None else "draining" if flow.active and flow.cancel.is_set()
                    else "running" if flow.active else "cancelled" if flow.cancel.is_set() else "uncertain",
                "quiescent": not flow.active, "result": dict(flow.probe_result) if flow.probe_result is not None else None}
        validate()
        return result

    def cancel_probe(self, *, owner_id: str, command_id: str, validate: Callable[[], None]) -> dict:
        validate()
        with self._lock:
            flow = next((item for item in reversed(tuple(self._flows.values())) if item.operation_kind == "probe" and
                item.owner_id == owner_id and item.pending_command == command_id), None)
            if flow is None:
                raise SubscriptionError("subscription_flow_unavailable")
        self._cancel(flow)
        result = self.probe_status(owner_id=owner_id, command_id=command_id, validate=validate)
        return result

    def cancel_start(self, *, owner_id: str, command_id: str, validate: Callable[[], None]) -> SubscriptionFlowSnapshot:
        """Cancel the exact admitted Start even before its public handle returns."""
        validate()
        metadata = admissions.read_command_metadata(owner_id, command_id)
        if metadata is None or metadata["type"] != "provider.subscription.start" or metadata["target"] not in {f"subscription:{provider}" for provider in PROVIDERS}:
            raise SubscriptionError("subscription_flow_unavailable")
        provider_id = metadata["target"].removeprefix("subscription:")
        validate()
        with self._lock:
            flow = next((item for item in self._flows.values() if item.owner_id == owner_id and item.start_command == command_id), None)
            if flow is None:
                # The durable rejection fences an admitted Start still waiting
                # to reserve its in-memory flow; no parallel cancellation store.
                admissions.reject_command(owner_id, metadata["key"], "subscription_cancelled")
                if len(self._flows) >= 32:
                    raise SubscriptionError("subscription_capacity")
                flow = _Flow(str(uuid.uuid4()), owner_id, provider_id,
                    provider_config_revision(load_provider_config(strict=True)), self._clock(), state="cancelled",
                    start_command=command_id)
                self._flows[flow.flow_id] = flow
        self._cancel(flow)
        if not flow.published:
            admissions.reject_command(owner_id, metadata["key"], "subscription_cancelled")
        validate()
        return self._snapshot(flow)

    @staticmethod
    def _module(provider_id):
        from row_bot.providers import chatgpt_siwc, codex, xai_oauth
        return {"codex": codex, "chatgpt_siwc": chatgpt_siwc, "xai_oauth": xai_oauth}[provider_id]

    def _start(self, flow: _Flow, validate, proof: dict):
        module = self._module(flow.provider_id)
        def guard() -> None:
            self._guard(flow, validate)
        guard()
        if flow.provider_id == "codex":
            flow.method = "device_code"
            flow.flow = module.start_codex_device_flow(http_client=flow.client)
        elif flow.provider_id == "chatgpt_siwc":
            # OpenAI's official route returns only to 127.0.0.1 and has no device code: another device (a phone, a
            # hosted Row-Bot) finishes by pasting the address its browser ended on, bound by state and PKCE.
            flow.method = "loopback"
            flow.flow = module.start_chatgpt_siwc_flow(http_client=flow.client)
        else:
            # Loopback from every device, unlike Google and X (client_account_oauth): Row-Bot's
            # shared xAI client redirects to 127.0.0.1, and only xAI registers that client's
            # addresses, so no installation's own public callback can be added to it. Another
            # device finishes by pasting the address its browser ends on ("submit"); the flow's
            # state and PKCE verifier bind that code to this sign-in.
            flow.method = "loopback"
            flow.flow = module.start_xai_oauth_flow(http_client=flow.client, persist_discovery=False)
        guard()
        url = getattr(flow.flow, "verification_uri", None) or getattr(flow.flow, "authorization_url", "")
        parsed = urlparse(url)
        if len(url) > 8192 or parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise SubscriptionError("subscription_response_invalid")
        if len(getattr(flow.flow, "user_code", "") or "") > 128:
            raise SubscriptionError("subscription_response_invalid")
        if flow.provider_id in LOOPBACK:
            captured = flow.flow
            ready = threading.Event()
            listener = self._listener or getattr(module, f"wait_for_{flow.provider_id}_loopback_authorization")
            def listen() -> None:
                try:
                    authorization = listener(captured, open_browser=False, cancel_event=flow.listener_stop,
                        ready_callback=ready.set, timeout_seconds=max(0.05, flow.deadline - self._clock()), receive_timeout=1.0)
                    guard()
                    with self._lock:
                        if not flow.cancel.is_set():
                            flow.authorization = authorization
                except BaseException:
                    with self._lock:
                        flow.listener_error = True
                finally:
                    with self._lock:
                        flow.listening = False
                        if flow.cancel.is_set():
                            flow.authorization = flow.flow = None
            with self._lock:
                flow.listening = True
                flow.thread = threading.Thread(target=listen, name="subscription-loopback", daemon=True)
            try:
                flow.thread.start()
            except BaseException:
                flow.listening = False
                raise
            if not ready.wait(5):
                self._cancel(flow)
                raise SubscriptionError("subscription_listener_unavailable")
        flow.state = "waiting"
        if flow.provider_id == "codex":
            self._check_until_done(flow, proof, validate)

    def _check_until_done(self, flow: _Flow, proof: dict, validate) -> None:
        """Check a device code on the server until it is approved, expires or is cancelled, so the sign-in
        finishes whether or not a page is open (B342). Each check holds the flow like a Check command, so it
        never overlaps one; an approved code is saved under the Start command the person gave."""
        interval = float(getattr(flow.flow, "interval_seconds", 5) or 5)

        def check() -> None:
            while not flow.listener_stop.wait(interval):
                with self._lock:
                    if self._closed or flow.cancel.is_set() or flow.published:
                        if not flow.published:
                            logger.info("A ChatGPT sign-in checked on the server stopped: it was cancelled")
                        return
                    if flow.active:
                        continue
                    flow.active = True
                try:
                    flow.client = self._client_factory(lambda: self._guard(flow, validate))
                    self._finish(flow, "check", None, proof, validate)
                    if flow.published:
                        logger.info("A ChatGPT sign-in checked on the server finished: connected")
                except SubscriptionError as exc:
                    # A code nobody approved in time ends this sign-in and frees the provider for a new
                    # one (U6); cancelled or changed meanwhile, the page says so.
                    if self._clock() >= flow.deadline:
                        flow.state = "expired"
                    elif flow.state == "checking":
                        flow.state = "waiting"
                    # Only the reason's code: never a token or the device code (R22).
                    logger.info("A ChatGPT sign-in checked on the server stopped: %s", exc.code)
                    return
                except Exception:
                    if flow.state != "checking":  # The exchange or save may have happened: never repeat it.
                        flow.state = "uncertain"
                        logger.warning("A ChatGPT sign-in checked on the server did not finish", exc_info=True)
                        return
                    flow.state = "waiting"  # Not reached this time; the next check tries again.
                finally:
                    try:
                        if flow.client is not None:
                            flow.client.close()
                    finally:
                        with self._lock:
                            flow.client, flow.active = None, False

        flow.thread = threading.Thread(target=check, name="subscription-device-code", daemon=True)
        flow.thread.start()

    def _publish(self, flow, tokens, proof, validate):
        from row_bot.secret_store import SecretStoreError
        module = self._module(flow.provider_id)
        name = "save_xai_oauth_tokens" if flow.provider_id == "xai_oauth" else f"save_{flow.provider_id}_oauth_tokens"
        if flow.provider_id == "chatgpt_siwc":
            from row_bot.providers.chatgpt_siwc import clear_usage_pause
            clear_usage_pause()
        try:
            getattr(module, name)(tokens, expected_revision=flow.revision,
                validate=lambda: self._guard(flow, validate), command_proof=proof)
        except SecretStoreError:
            # The keychain refused the tokens, so nothing was saved: this sign-in ends here, and never
            # reads as connected or blocks another one (B370).
            flow.pending_tokens = flow.authorization = flow.flow = None
            flow.cancel.set()
            raise SubscriptionError("subscription_storage_unavailable") from None
        flow.published = True
        _connection_changed(flow.provider_id)
        flow.pending_tokens = flow.authorization = flow.flow = None
        flow.state = "connected"
        # The loopback listener has already returned before Check can consume it.

    def _finish(self, flow, operation, value, proof, validate):
        if flow.published:
            return  # Already finished on the server: nothing to check (B342).
        module = self._module(flow.provider_id)
        def guard() -> None:
            self._guard(flow, validate)
        guard()
        if flow.pending_tokens is None:
            if flow.provider_id == "codex":
                if operation != "check":
                    raise SubscriptionError("invalid_command")
                flow.state = "checking"
                authorization = module.poll_codex_device_authorization(flow.flow, http_client=flow.client)
                guard()
                if authorization is None:
                    flow.state = "waiting"
                    return
            else:
                if operation == "submit":
                    # Never race the automatic callback consumer with a pasted code.
                    if flow.listening:
                        flow.listener_stop.set()
                        flow.thread.join(1.5)
                        if flow.listening:
                            raise SubscriptionError("subscription_listener_active")
                    guard()
                    from row_bot.providers.chatgpt_siwc import SIWCError
                    from row_bot.providers.xai_oauth import XAIOAuthError
                    try:
                        authorization = getattr(module, f"authorization_from_{flow.provider_id}_callback")(
                            flow.flow, value)
                    except (XAIOAuthError, SIWCError) as exc:
                        # Another device finishes by pasting (H5): an address that isn't this
                        # sign-in's, or xAI's refusal, says so and nothing was exchanged.
                        raise SubscriptionError(
                            "subscription_denied" if exc.kind == "authorization_failed"
                            else "subscription_callback_invalid"
                        ) from None
                else:
                    if flow.listening or flow.authorization is None:
                        flow.state = "waiting"
                        return
                    authorization = flow.authorization
            guard()
            flow.state = "exchanging"
            name = "exchange_codex_device_authorization" if flow.provider_id == "codex" else f"exchange_{flow.provider_id}_authorization"
            flow.pending_tokens = getattr(module, name)(authorization, http_client=flow.client)
            guard()
        flow.state = "publishing"
        self._publish(flow, flow.pending_tokens, proof, validate)

    def _result(self, command_id, flow=None):
        result = {"command_id": command_id, "status": "completed", "accounts": asdict(read_accounts())}
        if flow is not None:
            result["flow"] = asdict(self._snapshot(flow))
        return result

    @staticmethod
    def _durable(result):
        safe = {**result}
        if "flow" in safe:
            safe["flow"] = {**safe["flow"], "authorization_url": None, "device_code": None}
        return safe

    def execute(self, *, owner_id: str, key: str, command: dict, validate: Callable[[], None],
                validate_review: Callable[[dict], None]) -> dict:
        """Reserve Start lifecycle before any admission or policy wait."""
        validate()
        flow = None
        result = None
        if command.get("type") == "provider.subscription.start":
            payload = command.get("payload")
            if not isinstance(payload, dict):
                raise SubscriptionError("invalid_command")
            provider_id = payload.get("provider_id")
            _provider(provider_id)
            if not isinstance(command.get("command_id"), str) or not 1 <= len(command["command_id"]) <= 128:
                raise SubscriptionError("invalid_command")
            from row_bot import secret_store
            if not secret_store.is_available():  # A locked keychain: say so before any sign-in begins (B370).
                raise SubscriptionError("subscription_storage_unavailable")
            waiting = self._waiting_for(owner_id, provider_id, command.get("command_id"))
            if waiting is not None:
                return self._start_again(owner_id, key, command, waiting, validate, validate_review)
            self._replace_waiting(provider_id, command.get("command_id"))
            with self._lock:
                if self._closed:
                    raise SubscriptionError("subscription_flow_unavailable")
                flow = next((item for item in self._flows.values() if item.owner_id == owner_id and item.start_command == command.get("command_id")), None)
                if flow is not None and flow.active:
                    raise SubscriptionError("subscription_busy")
                if any(item is not flow and item.provider_id == provider_id and (item.active or item.listening or
                    (not item.cancel.is_set() and item.state not in {"connected", "expired", "uncertain"})) for item in self._flows.values()):
                    raise SubscriptionError("subscription_busy")
                if flow is None:
                    if len(self._flows) >= 32:
                        disposable = next((item for item in self._flows.values() if not item.active and not item.listening and (item.cancel.is_set() or item.state == "connected")), None)
                        if disposable is None:
                            raise SubscriptionError("subscription_capacity")
                        self._flows.pop(disposable.flow_id)
                    flow = _Flow(str(uuid.uuid4()), owner_id, provider_id, payload.get("provider_revision"), self._clock() + 600,
                        start_command=command.get("command_id"), pending_command=command.get("command_id"))
                    self._flows[flow.flow_id] = flow
                flow.active = True
        try:
            result = self._execute(owner_id=owner_id, key=key, command=command, validate=validate,
                validate_review=validate_review, _reserved=flow)
            return result
        finally:
            if flow is not None:
                with self._lock:
                    flow.active = False
                    if flow.state == "starting":
                        flow.cancel.set()
                    if result is not None and "flow" in result:
                        result["flow"] = asdict(self._snapshot(flow))

    def _execute(self, *, owner_id: str, key: str, command: dict, validate: Callable[[], None],
                 validate_review: Callable[[dict], None], _reserved: _Flow | None = None) -> dict:
        """Run one explicitly reviewed action; original identity never changes."""
        validate()
        payload = command.get("payload")
        operation = str(command.get("type", "")).removeprefix("provider.subscription.")
        if not isinstance(payload, dict) or operation not in ACTIONS or command.get("type") != f"provider.subscription.{operation}":
            raise SubscriptionError("invalid_command")
        provider_id = payload.get("provider_id")
        _provider(provider_id)
        value = _value(operation, payload.get("value"))
        command_id = command.get("command_id")
        if not isinstance(command_id, str) or len(command_id) > 128:
            raise SubscriptionError("invalid_command")
        proof = {"owner_id": owner_id, "key": key, "command_id": command_id}
        target = f"subscription:{provider_id}"
        flow = _reserved
        if operation in {"check", "submit", "cancel"}:
            flow = self._lookup(owner_id, payload.get("flow_id"), payload.get("server_epoch"))
            if flow.provider_id != provider_id:
                raise SubscriptionError("subscription_flow_unavailable")
        with self._lock:
            if self._closed:
                raise SubscriptionError("subscription_flow_unavailable")
            if operation != "cancel" and flow is not None and flow.active and flow is not _reserved:
                raise SubscriptionError("subscription_busy")
            if operation in {"start", "disconnect", "restore", "acknowledge"}:
                existing = next((item for item in self._flows.values() if item is not _reserved and item.provider_id == provider_id and
                    (item.active or item.listening or (not item.cancel.is_set() and item.state not in {"connected", "expired", "uncertain"}))), None)
                if existing is not None:
                    if existing.owner_id == owner_id and existing.pending_command == command_id and not existing.active and operation == "start":
                        flow = existing
                    else:
                        raise SubscriptionError("subscription_busy")
        # Claim only after the non-effectful owner checks, before any provider I/O.
        try:
            replay = admissions.claim_command(owner_id, key, command, target)
        except admissions.AdmissionError as exc:
            if str(exc) != "operation_uncertain":
                raise SubscriptionError(str(exc)) from None
            cfg = load_provider_config(strict=True)
            if cfg.get("providers", {}).get(provider_id, {}).get("oauth_bundle_command") == proof:
                validate()
                _connection_changed(provider_id)
                if flow is not None:
                    flow.pending_tokens = flow.authorization = flow.flow = None
                    flow.state = "connected"
                result = self._result(command_id, flow)
                admissions.complete_command(owner_id, key, self._durable(result))
                return result
            if flow is None or flow.pending_command != command_id or (flow.pending_tokens is None and not flow.command_finished):
                raise SubscriptionError("subscription_uncertain") from None
            replay = None
            if flow.command_finished:
                result = self._result(command_id, flow)
                admissions.complete_command(owner_id, key, self._durable(result))
                validate()
                return result
        if replay is not None:
            validate()
            if flow is not None:
                replay["flow"] = asdict(self._snapshot(flow))
            return replay
        try:
            reviewed = review_action(provider_id, payload.get("provider_revision"), operation, value,
                flow_id=payload.get("flow_id"), server_epoch=payload.get("server_epoch"), validate=validate)
            validate_review(reviewed)
        except Exception:
            admissions.reject_command(owner_id, key, "subscription_review_invalid")
            raise SubscriptionError("subscription_review_invalid") from None
        if operation == "cancel":
            self._cancel(flow)
            result = self._result(command_id, flow)
            admissions.complete_command(owner_id, key, self._durable(result))
            validate()
            return result
        if operation in {"start", "disconnect", "restore", "acknowledge"} and flow is None:
            with self._lock:
                # Repeat reservations after the durable admission wait.
                if any(item.provider_id == provider_id and (item.active or item.listening or (not item.cancel.is_set() and item.state not in {"connected", "expired", "uncertain"})) for item in self._flows.values()):
                    admissions.reject_command(owner_id, key, "subscription_busy")
                    raise SubscriptionError("subscription_busy")
                if len(self._flows) >= 32:
                    disposable = next((item for item in self._flows.values() if not item.active and not item.listening and (item.cancel.is_set() or item.state == "connected")), None)
                    if disposable is None:
                        raise SubscriptionError("subscription_capacity")
                    self._flows.pop(disposable.flow_id)
                flow = _Flow(str(uuid.uuid4()), owner_id, provider_id, payload["provider_revision"], self._clock() + 600)
                if operation == "start":
                    flow.start_command = command_id
                self._flows[flow.flow_id] = flow
        if flow is not None:
            with self._lock:
                if flow.cancel.is_set() or self._closed:
                    raise SubscriptionError("subscription_cancelled")
                if flow.active and flow is not _reserved:
                    raise SubscriptionError("subscription_busy")
                if flow.state == "uncertain" and flow.pending_tokens is None:
                    raise SubscriptionError("subscription_uncertain")
                flow.active, flow.pending_command = True, command_id
                flow.command_finished = False
        result = None
        try:
            flow.client = self._client_factory(lambda: self._guard(flow, validate))
            if operation == "start":
                self._start(flow, validate, proof)
            elif operation in {"check", "submit"}:
                self._finish(flow, operation, value, proof, validate)
            else:
                self._account_action(provider_id, payload["provider_revision"], operation, value, proof,
                    lambda: self._guard(flow, validate))
                flow.state = "connected"
            flow.command_finished = True
            result = self._result(command_id, flow if operation in {"start", "check", "submit"} else None)
            admissions.complete_command(owner_id, key, self._durable(result))
            validate()
            return result
        except BaseException as exc:
            if isinstance(exc, SubscriptionError) and exc.code in {"subscription_cancelled", "subscription_storage_unavailable"} \
                    and flow is not None and not flow.published:
                admissions.reject_command(owner_id, key, exc.code)
            if isinstance(exc, SubscriptionError) and exc.code in {"invalid_command", "subscription_listener_active",
                    "subscription_callback_invalid", "subscription_denied"} and flow is not None and flow.state == "waiting":
                admissions.reject_command(owner_id, key, exc.code)
            if flow is not None and flow.state not in {"connected", "waiting"}:
                flow.state = "uncertain"
            code = exc.code if isinstance(exc, (SubscriptionError, ProviderConfigError)) else "subscription_uncertain"
            if code == "subscription_uncertain" and not isinstance(exc, SubscriptionError):
                logger.warning("A %s %s ended uncertain: %s", provider_id, operation, type(exc).__name__)
            raise SubscriptionError(code) from None
        finally:
            if flow is not None:
                try:
                    if flow.client is not None:
                        flow.client.close()
                finally:
                    with self._lock:
                        flow.client, flow.active = None, False
                        if flow.cancel.is_set():
                            flow.pending_tokens = flow.authorization = flow.flow = None
                        if result is not None and "flow" in result:
                            result["flow"] = asdict(self._snapshot(flow))

    def _account_action(self, provider_id, revision, operation, value, proof, validate):
        from row_bot.providers import auth_store
        module = self._module(provider_id)
        def guard() -> None:
            validate()
            if self._closed:
                raise SubscriptionError("subscription_cancelled")
            if provider_config_revision(load_provider_config(strict=True)) != revision:
                raise SubscriptionError("revision_conflict")
        guard()
        if operation == "acknowledge":
            if provider_id != "chatgpt_siwc":
                raise SubscriptionError("invalid_command")
            module.mark_notice_seen(expected_revision=revision, validate=guard)
            return  # Nothing about the sign-in itself changed.
        if operation == "disconnect":
            getattr(module, f"disconnect_{provider_id}_metadata")(expected_revision=revision, validate=guard, command_proof=proof)
        elif operation == "restore":
            from row_bot.providers.config import provider_config_transaction
            with provider_config_transaction():
                guard()
                previous = load_provider_config(strict=True).get("providers", {}).get(provider_id, {}).get("oauth_bundle_previous")
                if not isinstance(previous, dict) or not isinstance(previous.get("metadata"), dict):
                    raise SubscriptionError("subscription_recovery_unavailable")
                reference = previous.get("reference")
                values = {name: auth_store._get_provider_secret_value(provider_id, name) for name in auth_store.OAUTH_SECRET_NAMES} if reference == {"legacy": True} else auth_store._oauth_bundle_values(provider_id, reference)
                if not values.get("access_token"):
                    raise SubscriptionError("subscription_recovery_unavailable")
                auth_store.replace_provider_oauth_bundle(provider_id, values,
                    update_metadata=lambda cfg: cfg.setdefault("providers", {}).__setitem__(provider_id, dict(previous["metadata"])),
                    expected_revision=revision, validate=guard, command_proof=proof)
        else:
            raise SubscriptionError("invalid_command")
        _connection_changed(provider_id, connected=operation == "restore")


def read_receipt(*, provider_id: str, owner_id: str, command_id: str, validate: Callable[[], None]) -> dict | None:
    _provider(provider_id)
    validate()
    metadata = admissions.read_command_metadata(owner_id, command_id)
    if metadata is None or metadata["target"] != f"subscription:{provider_id}" or metadata["type"] not in {f"provider.subscription.{action}" for action in ACTIONS}:
        return None
    cfg = load_provider_config(strict=True)
    published = cfg.get("providers", {}).get(provider_id, {}).get("oauth_bundle_command") == {"owner_id": owner_id, "key": metadata["key"], "command_id": command_id}
    result = {"command_id": command_id, "status": "completed" if metadata["status"] == "completed" or published else "rejected" if metadata["status"] == "rejected" else "uncertain",
        "published": published, "accounts": asdict(read_accounts(validate=validate))}
    validate()
    return result
