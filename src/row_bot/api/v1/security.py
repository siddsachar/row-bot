"""Bounded presentation sessions, nonce proofs and authenticated replay cursors.

This is ephemeral transport state. AccessService remains the credential owner;
the application runtime owns admissions, approvals and the replay journal.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import secrets
import threading
import time
import sys
from typing import Callable
from uuid import uuid4

from row_bot.access.request_context import AccessContext


def current_policy_snapshot() -> dict:
    """Read existing policy owners only when issuing/checking an approval.

    This private snapshot is HMACed, never returned or persisted. No provider,
    plugin tool construction, network discovery or per-SSE scan is performed.
    """
    from row_bot.tools import registry as tool_registry
    from row_bot.plugins import registry as plugin_registry, state as plugin_state
    from row_bot.mcp_client import runtime as mcp_runtime
    native = tool_registry.read_policy_snapshot()
    plugins = [(manifest.id, str(manifest.version), plugin_state.is_plugin_enabled(manifest.id),
                plugin_state.get_all_plugin_config(manifest.id))
               for manifest in plugin_registry.get_loaded_manifests()]
    loader = sys.modules.get("row_bot.plugins.loader")
    registrations = []
    if loader is not None:
        with loader._registration_lock:
            registrations = sorted((name, id(api), bool(api._registration_revoked))
                                   for name, api in loader._registrations.items())
    config = mcp_runtime._get_effective_config()
    with mcp_runtime._runtime_lock:
        mcp = {"enabled": bool(config.get("enabled")),
               "servers": [(name, bool(value.get("enabled")), value.get("tools", {}))
                           for name, value in sorted(config.get("servers", {}).items())],
               "registrations": sorted((name, id(runtime)) for name, runtime in mcp_runtime._servers.items()),
               "effects": sorted((server, info.name, info.destructive, info.requires_approval)
                                 for server, catalog in mcp_runtime._catalog.items() for info in catalog.values())}
    return {"native": native,
            "plugins": plugins, "registrations": registrations, "mcp": mcp}


class ProtocolError(Exception):
    def __init__(self, code: str, status: int = 409, *, revision: str | None = None):
        self.code = code
        self.status = status
        self.revision = revision
        super().__init__(code)


@dataclass
class ClientSession:
    id: str
    group_id: str
    binding: str
    csrf: str
    expires: float
    buckets: dict[str, tuple[float, float]] = field(default_factory=dict)
    used: float = 0.0  # Last authenticated request: the least recently used gives way at the cap.
    worker_validation: Callable[[], None] | None = field(default=None, repr=False, compare=False)
    # The live topics' revisions as the window signed in, before any of its screens read: its first live frame
    # reads again what moved on since (a change between a screen's read and that frame was lost).
    live_baseline: dict | None = field(default=None, repr=False, compare=False)


@dataclass
class Subscription:
    id: str
    session_id: str
    conversation_id: str
    epoch: str
    acknowledged: int = 0
    delivered: int = 0
    streaming: bool = False
    # The window deleted it: to follow something new, or as it closed (S10).
    released: bool = False


class ClientSecurity:
    def __init__(self, instance_id: str, *, clock: Callable[[], float] = time.monotonic,
                 policy: Callable[[], dict] | None = None):
        self.instance_id = instance_id
        self.clock = clock
        self._key = secrets.token_bytes(32)
        self._lock = threading.RLock()
        self._sessions: dict[str, ClientSession] = {}
        self._subscriptions: dict[str, Subscription] = {}
        # Open app-wide live streams and long polls, per session (B407).
        self._live: dict[str, int] = {}
        self._local_group = str(uuid4())
        self._nonces: dict[str, tuple] = {}
        self._native_attestations: dict[str, tuple[str, float, str]] = {}
        self._native_grants: dict[str, tuple[str, str, str, int, float, str]] = {}
        self._policy = policy
        self._policy_revision = "1"

    @property
    def policy_revision(self) -> str:
        return self._policy_revision_of()

    @property
    def policy_but_memory(self) -> str:
        """The revision of everything but the memory switch, for reading documents: turning memory off is no reason
        to fail one that is being read. It stops there by itself, and ends as only made searchable."""
        return self._policy_revision_of(leave_out=("memory", "saved_revision", "tool_configs", "global_config"))

    def _policy_revision_of(self, leave_out: tuple[str, ...] = ()) -> str:
        if self._policy is None:
            return self._policy_revision
        try:
            policy = self._policy()
            # Of what the tools say. "but_memory" stands for the saved file, and so for the two loaded from it,
            # which can change with nothing saved: a reload drops defaults that were filled in only in memory.
            for name in leave_out:
                policy.get("native", {}).pop(name, None)
            snapshot = json.dumps(policy, sort_keys=True, separators=(",", ":")).encode()
        except Exception:
            raise ProtocolError("dependency_unavailable", 503) from None
        return str(int.from_bytes(hmac.new(self._key, snapshot, hashlib.sha256).digest()[:8], "big"))

    def _mcp_policy_digest(self, server_id: str, runtime_id: str | None = None) -> str:
        """Normalize only this admitted connection's registration/discovery.

        Saved server/tool policy and every unrelated capability remain covered.
        A launch discovers tools; it does not authorize calling discovered tools.
        """
        from row_bot.application.capability_configuration_controls import _server_id
        if len(server_id) != 64 or any(char not in "0123456789abcdef" for char in server_id):
            raise ProtocolError("invalid_command", 422)
        owned_registration = None
        if runtime_id is not None:
            runtime = sys.modules.get("row_bot.mcp_client.runtime")
            if runtime is None:
                raise ProtocolError("approval_expired", 409)
            with runtime._runtime_lock:
                if len(runtime._servers) > 10000:
                    raise ProtocolError("approval_expired", 409)
                matches = [(name, owner) for name, owner in runtime._servers.items() if _server_id(name) == server_id]
                if len(matches) != 1 or matches[0][1].runtime_id != runtime_id:
                    raise ProtocolError("approval_expired", 409)
                owned_registration = (matches[0][0], id(matches[0][1]))
        try:
            # A private detached snapshot prevents normalization from mutating
            # the canonical policy owner. Only its keyed digest is retained.
            snapshot = json.loads(json.dumps(self._policy() if self._policy else {"revision": self._policy_revision}))
            mcp = snapshot.get("mcp")
            if mcp is not None:
                mcp["effects"] = [item for item in mcp["effects"] if _server_id(item[0]) != server_id]
                if owned_registration is not None:
                    exact = list(owned_registration)
                    if mcp["registrations"].count(exact) != 1:
                        raise ProtocolError("approval_expired", 409)
                    mcp["registrations"] = [item for item in mcp["registrations"] if item != exact]
            encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
            return hmac.new(self._key, encoded, hashlib.sha256).hexdigest()
        except ProtocolError:
            raise
        except Exception:
            raise ProtocolError("dependency_unavailable", 503) from None

    @policy_revision.setter
    def policy_revision(self, value: str) -> None:
        self._policy = None
        self._policy_revision = value

    def _binding(self, context: AccessContext) -> str:
        if not context.authenticated:
            raise ProtocolError("authentication_required", 401)
        return ("local:" + context.origin if context.is_local_owner
                else "session:" + str(context.session_id) + ":" + context.origin)

    def _prune(self) -> None:
        now = self.clock()
        self._sessions = {k: v for k, v in self._sessions.items() if v.expires > now}
        self._subscriptions = {k: v for k, v in self._subscriptions.items() if v.session_id in self._sessions}
        self._nonces = {k: v for k, v in self._nonces.items() if v[4] > now and v[0] in self._sessions}
        self._native_attestations = {
            key: value
            for key, value in self._native_attestations.items()
            if value[1] > now and value[0] in self._sessions
        }
        self._native_grants = {
            key: value
            for key, value in self._native_grants.items()
            if value[4] > now and value[0] in self._sessions
        }

    def issue_native_attestation(self, session: ClientSession) -> str:
        """Issue a short-lived one-shot exchange token for a local native document."""
        with self._lock:
            self._prune()
            if self._sessions.get(session.id) is not session or not session.binding.startswith("local:"):
                raise ProtocolError("action_denied", 403)
            if len(self._native_attestations) >= 256:
                raise ProtocolError("rate_limited", 429)
            token = secrets.token_urlsafe(32)
            self._native_attestations[token] = (
                session.id,
                self.clock() + 60,
                self.policy_revision,
            )
            return token

    def exchange_native_attestation(
        self,
        token: str,
        *,
        instance_id: str,
        window_id: str,
        window_epoch: int,
    ) -> tuple[ClientSession, str, str]:
        """Consume a one-shot token and bind a revocable grant to one document."""
        with self._lock:
            self._prune()
            value = self._native_attestations.pop(token, None)
            if (
                value is None
                or instance_id != self.instance_id
                or value[2] != self.policy_revision
            ):
                raise ProtocolError("action_denied", 403)
            session = self._sessions.get(value[0])
            if session is None or not session.binding.startswith("local:"):
                raise ProtocolError("session_expired", 401)
            grant = secrets.token_urlsafe(32)
            self._native_grants[grant] = (
                session.id,
                window_id,
                instance_id,
                window_epoch,
                min(session.expires, self.clock() + 1800),
                value[2],
            )
            return session, value[2], grant

    def authorize_native_grant(
        self,
        grant: str,
        *,
        session_id: str,
        policy_revision: str,
        instance_id: str,
        window_id: str,
        window_epoch: int,
    ) -> bool:
        """Revalidate session, policy and exact native document at every effect."""
        with self._lock:
            self._prune()
            value = self._native_grants.get(grant)
            expected = (
                session_id,
                window_id,
                instance_id,
                window_epoch,
            )
            if (
                value is None
                or value[:4] != expected
                or value[5] != policy_revision
                or policy_revision != self.policy_revision
            ):
                self._native_grants.pop(grant, None)
                return False
            session = self._sessions.get(session_id)
            if session is None or not session.binding.startswith("local:"):
                self._native_grants.pop(grant, None)
                return False
            return True

    def revoke_native_grant(
        self,
        grant: str,
        *,
        session_id: str,
        instance_id: str,
        window_id: str,
        window_epoch: int,
    ) -> bool:
        """Revoke exactly one native document grant without affecting peers."""
        with self._lock:
            self._prune()
            value = self._native_grants.get(grant)
            if value is None or value[:4] != (
                session_id,
                window_id,
                instance_id,
                window_epoch,
            ):
                return False
            del self._native_grants[grant]
            return True

    def handshake(self, context: AccessContext, *, session_id: str | None = None,
                  group_id: str | None = None) -> ClientSession:
        with self._lock:
            self._prune()
            binding = self._binding(context)
            if session_id:
                session = self._sessions.get(session_id)
                if session is None or session.binding != binding:
                    raise ProtocolError("session_expired", 401)
                if group_id and session.group_id != group_id:
                    raise ProtocolError("action_denied", 403)
                return session
            if group_id:
                raise ProtocolError("action_denied", 403)
            if len(self._sessions) >= 256:
                # At the cap the least recently used session gives way (the same caller's first), and its
                # tab signs in again if it comes back. Refusing instead locked every new window out for hours.
                own = [item for item in self._sessions.values() if item.binding == binding]
                del self._sessions[min(own or self._sessions.values(), key=lambda item: item.used).id]
                self._prune()
            session = ClientSession(str(uuid4()), self._local_group if context.is_local_owner else str(uuid4()),
                                    binding, secrets.token_urlsafe(32), self.clock() + 12 * 3600, used=self.clock())
            self._sessions[session.id] = session
            return session

    def session(self, context: AccessContext, session_id: str, csrf: str) -> ClientSession:
        with self._lock:
            self._prune()
            session = self._sessions.get(session_id)
            if session is None or session.binding != self._binding(context):
                raise ProtocolError("session_expired", 401)
            if not csrf or not hmac.compare_digest(csrf, session.csrf):
                raise ProtocolError("origin_rejected", 403)
            session.used = self.clock()
            return session

    def rate(self, session: ClientSession, lane: str) -> None:
        # View navigation and observing a run must not consume its Stop/approval
        # reserve. Each lane is still bounded; subscription and stream ownership
        # additionally retain their independent concurrent admission limits.
        # The desktop terminal sends each typed key and reads its echo about
        # once a frame, so it has its own lane (B248).
        # A screen's pictures (frames, thumbnails, photos) come many at once as it opens: their own lane, so
        # they never use up the view lane a card's read needs.
        capacity, per_minute = {"query": (30, 120), "mutation": (10, 60), "control": (20, 20),
                               "view": (60, 240), "media": (120, 1500), "observation": (120, 600),
                               "acknowledgement": (30, 180), "terminal": (240, 7200)}[lane]
        with self._lock:
            now = self.clock()
            tokens, then = session.buckets.get(lane, (float(capacity), now))
            tokens = min(float(capacity), tokens + max(0, now - then) * per_minute / 60)
            if tokens < 1:
                raise ProtocolError("rate_limited", 429)
            session.buckets[lane] = (tokens - 1, now)

    def bind_worker_validation(self, current: ClientSession, callback: Callable[[], None]) -> None:
        """Retain trusted current-auth validation in the existing session owner.

        The route supplies its bounded synchronous middleware/loop bridge. A
        later request in the same session does not replace active authority.
        """
        if not callable(callback):
            raise ProtocolError("authentication_required", 401)
        with self._lock:
            self._prune()
            if self._sessions.get(current.id) is not current:
                raise ProtocolError("session_expired", 401)
            if current.worker_validation is None:
                current.worker_validation = callback

    def validate_worker(self, owner_id: str) -> None:
        """Revalidate a live session without holding its lock across auth I/O."""
        with self._lock:
            self._prune()
            current = self._sessions.get(owner_id)
            callback = current.worker_validation if current is not None else None
            if callback is None:
                raise ProtocolError("session_expired", 401)
        # This may wait for the request loop; no security/registry lock may be
        # held. Missing or stopped loops are rejected by the trusted callback.
        if callback() is not None:
            raise ProtocolError("authentication_required", 401)
        with self._lock:
            self._prune()
            if (self._sessions.get(owner_id) is not current
                    or current.worker_validation is not callback):
                raise ProtocolError("session_expired", 401)

    def clear_worker_validations(self) -> None:
        """Revoke worker authority on shutdown, including in-flight checks."""
        with self._lock:
            for current in self._sessions.values():
                current.worker_validation = None

    def subscribe(self, session: ClientSession, conversation: str, epoch: str) -> Subscription:
        with self._lock:
            if len(self._subscriptions) >= 1024 or sum(v.session_id == session.id for v in self._subscriptions.values()) >= 32:
                raise ProtocolError("rate_limited", 429)
            sub = Subscription(str(uuid4()), session.id, conversation, epoch)
            self._subscriptions[sub.id] = sub
            return sub

    def subscription(self, session: ClientSession, subscription_id: str) -> Subscription:
        with self._lock:
            sub = self._subscriptions.get(subscription_id)
            if sub is None or sub.session_id != session.id:
                raise ProtocolError("not_found", 404)
            return sub

    def cursor(self, sub: Subscription, revision: str) -> str:
        body = json.dumps([self.instance_id, sub.id, sub.session_id, sub.conversation_id,
                           sub.epoch, str(revision)], separators=(",", ":")).encode()
        with self._lock:
            sub.delivered = max(sub.delivered, int(revision))
        return base64.urlsafe_b64encode(body).decode().rstrip("=") + "." + hmac.new(self._key, body, hashlib.sha256).hexdigest()

    def decode_cursor(self, sub: Subscription, cursor: str) -> str:
        try:
            if len(cursor) > 2048:
                raise ValueError()
            token, signature = cursor.split(".")
            body = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            if not hmac.compare_digest(signature, hmac.new(self._key, body, hashlib.sha256).hexdigest()):
                raise ValueError()
            value = json.loads(body)
            if value[:5] != [self.instance_id, sub.id, sub.session_id, sub.conversation_id, sub.epoch]:
                raise ValueError()
            revision = value[5]
            if not isinstance(revision, str) or not revision.isdecimal() or int(revision) > sub.delivered:
                raise ValueError()
            return revision
        except (ValueError, IndexError, TypeError):
            raise ProtocolError("cursor_expired", 410) from None

    def acknowledge(self, sub: Subscription, cursor: str) -> None:
        revision = int(self.decode_cursor(sub, cursor))
        with self._lock:
            sub.acknowledged = max(sub.acknowledged, revision)

    def enter_stream(self, sub: Subscription) -> None:
        with self._lock:
            active = [v for v in self._subscriptions.values() if v.streaming]
            if sub.streaming:
                raise ProtocolError("subscription_in_use", 409)
            if len(active) >= 32 or sum(v.session_id == sub.session_id for v in active) >= 4:
                raise ProtocolError("rate_limited", 429)
            sub.streaming = True

    def leave_stream(self, sub: Subscription) -> None:
        with self._lock:
            sub.streaming = False

    def enter_live(self, session: ClientSession) -> None:
        """Admit one app-wide live stream or long poll: a few per window's session."""
        with self._lock:
            if self._live.get(session.id, 0) >= 4 or sum(self._live.values()) >= 64:
                raise ProtocolError("rate_limited", 429)
            self._live[session.id] = self._live.get(session.id, 0) + 1

    def leave_live(self, session: ClientSession) -> None:
        with self._lock:
            left = self._live.get(session.id, 0) - 1
            if left > 0:
                self._live[session.id] = left
            else:
                self._live.pop(session.id, None)

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            sub.streaming = False
            sub.released = True
            self._subscriptions.pop(sub.id, None)

    def approval_nonce(self, session: ClientSession, approval_id: str, revision: str,
                       action_digest: str, *, ttl: float = 300, mcp_server_id: str | None = None) -> str:
        with self._lock:
            self._prune()
            if len(self._nonces) >= 1024:
                raise ProtocolError("rate_limited", 429)
            nonce = secrets.token_urlsafe(32)
            self._nonces[hashlib.sha256(nonce.encode()).hexdigest()] = (
                session.id, approval_id, revision, action_digest,
                self.clock() + max(0, min(ttl, 300)), self.policy_revision, None,
                *(((mcp_server_id, self._mcp_policy_digest(mcp_server_id), None),) if mcp_server_id is not None else ()))
            return nonce

    def consume_nonce(self, session: ClientSession, approval_id: str, revision: str,
                      action_digest: str, nonce: str, command_id: str) -> None:
        key = hashlib.sha256(nonce.encode()).hexdigest()
        with self._lock:
            value = self._nonces.get(key)
            if (value is None or value[:4] != (session.id, approval_id, revision, action_digest)
                    or value[4] <= self.clock() or value[5] != self.policy_revision):
                raise ProtocolError("approval_expired", 409)
            if value[6] is not None and value[6] != command_id:
                raise ProtocolError("approval_already_resolved", 409)
            self._nonces[key] = (*value[:6], command_id, *value[7:])

    def consume_admitted_mcp_nonce(self, session: ClientSession, approval_id: str, revision: str,
            action_digest: str, nonce: str, command_id: str, *, server_id: str, runtime_id: str) -> None:
        """Recheck a previously authorized launch after its exact reservation."""
        with self._lock:
            value = self._nonces.get(hashlib.sha256(nonce.encode()).hexdigest())
            if (value is None or len(value) != 8 or value[:4] != (session.id, approval_id, revision, action_digest)
                    or value[4] <= self.clock() or value[6] != command_id or value[7][0] != server_id
                    or value[7][2] not in (None, runtime_id)
                    or self._sessions.get(session.id) is not session or session.expires <= self.clock()):
                raise ProtocolError("approval_expired", 409)
            if not hmac.compare_digest(value[7][1], self._mcp_policy_digest(server_id, runtime_id)):
                raise ProtocolError("approval_expired", 409)
            self._nonces[hashlib.sha256(nonce.encode()).hexdigest()] = (*value[:7], (*value[7][:2], runtime_id))
