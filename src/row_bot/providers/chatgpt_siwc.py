"""OpenAI's official "Sign in with ChatGPT" (SIWC) plan usage: the second way into ChatGPT (C1).

The Codex sign-in (``codex.py``) stays ChatGPT's main route: chat and pictures on every plan, Free included. This one
is OpenAI's own programme for open-source apps (developers.openai.com/siwc/token-sharing-open-source): chat on Go,
Plus, Pro and Business, through ``api.openai.com/v1/responses``. It has no pictures, so pictures keep using Codex.

What OpenAI's pages require, and where it happens here:

- The first sign-in registers Row-Bot with ``client_id=dynamic_agent_client`` and ``agent_name_hint=Row-Bot``; the
  callback returns the issued ``oaiapp_…`` client, which is saved for this profile and reused for every later sign-in.
  ``dynamic_agent_client`` is never saved and never used to exchange a code.
- Every sign-in names this install's host, a random ``urn:uuid`` kept beside ``providers.json`` (never an email or an
  account). It reaches OpenAI only in a sign-in to this route.
- PKCE, ``state`` and ``nonce``; the loopback is ``http://127.0.0.1:<port>/auth/callback``. The ID token is checked
  against OpenAI's signing keys (issuer, audience = the issued client, expiry, nonce), and the granted scope must hold
  ``chatgpt.tokens.use.direct`` before any request uses the plan.
- Refreshes are serialised (``sign_in_renewal``): OpenAI's refresh tokens rotate.
- Sign-out revokes the refresh token, then clears the sign-in, and says so when OpenAI didn't confirm the revoke.
- Tokens live only in Row-Bot's secret store; nothing here logs them or puts them in a URL.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import pathlib
import re
import secrets
import socket
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import row_bot.secret_store as secret_store

from row_bot.providers.models import AuthMethod, ModelInfo, ProviderHealth
from row_bot.providers.oauth import expiry_from_seconds

logger = logging.getLogger(__name__)

CHATGPT_SIWC_PROVIDER_ID = "chatgpt_siwc"
CHATGPT_SIWC_LABEL = "ChatGPT (official)"
SIWC_ISSUER = "https://auth.openai.com"
SIWC_AUTHORIZE_URL = f"{SIWC_ISSUER}/api/accounts/authorize"
SIWC_TOKEN_URL = f"{SIWC_ISSUER}/api/accounts/oauth/token"
SIWC_JWKS_URL = f"{SIWC_ISSUER}/.well-known/jwks.json"
SIWC_DISCOVERY_URL = f"{SIWC_ISSUER}/.well-known/openid-configuration"
SIWC_RESOURCE = "https://api.openai.com/v1"
SIWC_BASE_URL = SIWC_RESOURCE
SIWC_MODELS_URL = f"{SIWC_BASE_URL}/models"
SIWC_REGISTRATION_CLIENT_ID = "dynamic_agent_client"
SIWC_AGENT_NAME = "Row-Bot"
SIWC_PLAN_SCOPE = "chatgpt.tokens.use.direct"
SIWC_SCOPES = ("openid", "profile", "email", "offline_access", "resource.invoke", SIWC_PLAN_SCOPE)
SIWC_REDIRECT_HOST = "127.0.0.1"
SIWC_REDIRECT_PATH = "/auth/callback"
SIWC_TIMEOUT_SECONDS = 10 * 60
SIWC_USAGE_URL = "https://chatgpt.com/settings/usage"
HOST_ID_FILENAME = "chatgpt-host-id"
# A refresh token OpenAI will never take again (errors-and-recovery): sign in again.
_UNUSABLE_REFRESH = frozenset({
    "invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
    "refresh_token_invalidated", "refresh_token_reused",
})
_ISSUED_CLIENT_ID = re.compile(r"^oaiapp_[A-Za-z0-9_-]{1,200}$")
_REVOKE_WAITS_S = (1.0, 3.0)

SIGN_IN_AGAIN = "Your official ChatGPT sign-in ended. Sign in again in Settings › Models › ChatGPT."
PLAN_USAGE_OFF = ("Row-Bot can't use your ChatGPT plan: it wasn't allowed at sign-in. "
                  "Sign in again with the official route and allow plan usage, or use the ChatGPT (Codex) sign-in.")
NOT_ELIGIBLE = ("OpenAI says this ChatGPT account or workspace can't use its plan in other apps. "
                "The ChatGPT (Codex) sign-in works on every plan, Free included.")
USAGE_LIMIT = ("You've reached your ChatGPT plan's usage limit, so Row-Bot paused requests on the official route. "
               f"See or manage your usage at {SIWC_USAGE_URL}.")
# How long new requests wait after a usage limit (429). OpenAI gives no reset time and asks apps not to guess one;
# this only stops Row-Bot (a workflow, a goal) asking again at once.
USAGE_LIMIT_PAUSE_S = 10 * 60
_paused_until = 0.0


class SIWCError(RuntimeError):
    """A sign-in step failed; ``kind`` is the reason's code, never a token."""

    def __init__(self, message: str, *, kind: str = "", status_code: int = 0) -> None:
        super().__init__(message)
        self.kind = kind
        self.status_code = int(status_code or 0)


@dataclass(frozen=True)
class SIWCFlow:
    authorization_url: str
    code_verifier: str
    state: str
    nonce: str
    redirect_uri: str
    expires_at: str
    client_id: str  # The issued client on a returning sign-in; ``dynamic_agent_client`` on the first.

    @property
    def registering(self) -> bool:
        return self.client_id == SIWC_REGISTRATION_CLIENT_ID


@dataclass(frozen=True)
class SIWCAuthorization:
    authorization_code: str
    code_verifier: str
    redirect_uri: str
    client_id: str  # Always an issued ``oaiapp_…`` client.
    nonce: str


@dataclass(frozen=True)
class SIWCTokenSet:
    access_token: str
    refresh_token: str = ""
    id_token: str = ""
    expires_at: str = ""
    client_id: str = ""
    subject: str = ""
    scopes: tuple[str, ...] = ()

    @property
    def plan_usage(self) -> bool:
        return SIWC_PLAN_SCOPE in self.scopes


@dataclass(frozen=True)
class SIWCTokenHealth:
    status: str
    detail: str
    credentials: SIWCTokenSet = SIWCTokenSet(access_token="")

    @property
    def runnable(self) -> bool:
        return self.status in {"valid", "refreshed", "refresh_due"} and bool(
            self.credentials.access_token and self.credentials.plan_usage)


# --- this install's host ----------------------------------------------------------------------------------------


def _host_id_path() -> pathlib.Path:
    from row_bot.providers import config

    return config.CONFIG_PATH.with_name(HOST_ID_FILENAME)


def host_id() -> str:
    """This install's opaque host for OpenAI (``urn:uuid:…``), made once and kept; never an email or an account."""
    path = _host_id_path()
    try:
        saved = path.read_text(encoding="utf-8").strip()
    except OSError:
        saved = ""
    if re.fullmatch(r"urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", saved):
        return saved
    made = f"urn:uuid:{uuid.uuid4()}"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    temporary.write_text(made, encoding="utf-8")
    temporary.replace(path)
    return made


# --- signing in ---------------------------------------------------------------------------------------------------


def saved_client_id(entry: dict[str, Any] | None = None) -> str:
    """The issued client saved for this profile, or ``""`` before the first sign-in."""
    if entry is None:
        from row_bot.providers.config import load_provider_config

        entry = load_provider_config().get("providers", {}).get(CHATGPT_SIWC_PROVIDER_ID, {})
    value = str((entry or {}).get("client_id") or "")
    return value if _ISSUED_CLIENT_ID.match(value) else ""


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((SIWC_REDIRECT_HOST, 0))
        return int(probe.getsockname()[1])


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return verifier, challenge


def start_chatgpt_siwc_flow(*, http_client: Any | None = None, port: int | None = None) -> SIWCFlow:
    """The authorization page for one sign-in. Nothing is saved: the host was made before, the client after."""
    client_id = saved_client_id() or SIWC_REGISTRATION_CLIENT_ID
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(24)
    redirect_uri = f"http://{SIWC_REDIRECT_HOST}:{int(port or _free_loopback_port())}{SIWC_REDIRECT_PATH}"
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": " ".join(SIWC_SCOPES),
        "resource": SIWC_RESOURCE,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "ext_agent_host_id": host_id(),
    }
    if client_id == SIWC_REGISTRATION_CLIENT_ID:
        query["agent_name_hint"] = SIWC_AGENT_NAME
    return SIWCFlow(
        authorization_url=f"{SIWC_AUTHORIZE_URL}?{urlencode(query)}",
        code_verifier=verifier,
        state=state,
        nonce=nonce,
        redirect_uri=redirect_uri,
        expires_at=expiry_from_seconds(SIWC_TIMEOUT_SECONDS),
        client_id=client_id,
    )


def authorization_from_chatgpt_siwc_callback(flow: SIWCFlow, callback_value: str) -> SIWCAuthorization:
    """The authorization in the address the browser ended on (the loopback's, or one the person pasted)."""
    raw = str(callback_value or "").strip()
    parsed = urlparse(raw)
    if not (parsed.scheme or parsed.netloc or raw.startswith("?")):
        raise SIWCError("Paste the whole address the browser ended on.", kind="callback_invalid")
    values = parse_qs(parsed.query if (parsed.scheme or parsed.netloc) else raw.lstrip("?"))
    if any(len(values.get(name, ())) > 1 for name in ("code", "state", "client_id", "error")):
        raise SIWCError("The sign-in address was not valid.", kind="callback_invalid")
    state = (values.get("state") or [""])[0]
    if not state or not hmac.compare_digest(state, flow.state):
        raise SIWCError("That address belongs to another sign-in.", kind="callback_invalid")
    error = (values.get("error") or [""])[0]
    if error:
        raise SIWCError("ChatGPT sign-in was declined." if error == "access_denied" else "ChatGPT sign-in failed.",
                        kind="authorization_failed")
    code = (values.get("code") or [""])[0]
    if not code:
        raise SIWCError("The sign-in address has no code.", kind="callback_invalid")
    returned = (values.get("client_id") or [""])[0]
    if flow.registering:
        # A new registration returns the issued client; without it, registration didn't finish.
        if not _ISSUED_CLIENT_ID.match(returned):
            raise SIWCError("ChatGPT didn't finish registering Row-Bot. Sign in again.", kind="callback_invalid")
        client_id = returned
    else:
        if returned and returned != flow.client_id:
            raise SIWCError("ChatGPT returned another app's registration.", kind="callback_invalid")
        client_id = flow.client_id
    return SIWCAuthorization(code, flow.code_verifier, flow.redirect_uri, client_id, flow.nonce)


def wait_for_chatgpt_siwc_loopback_authorization(flow: SIWCFlow, **kwargs: Any) -> SIWCAuthorization:
    """Wait for the browser on 127.0.0.1, as xAI's sign-in does (``subscription_controls`` runs it)."""
    from row_bot.providers.loopback import wait_for_loopback_callback

    return wait_for_loopback_callback(
        flow, authorization_from_chatgpt_siwc_callback, path=SIWC_REDIRECT_PATH, label="ChatGPT",
        error=lambda message, kind: SIWCError(message, kind=kind), default_timeout=SIWC_TIMEOUT_SECONDS, **kwargs)


def _post_form(client: Any, url: str, data: dict[str, str]) -> Any:
    return client.post(url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded",
                                                 "Accept": "application/json"})


def _new_http_client(timeout: float = 30.0) -> Any:
    import httpx

    return httpx.Client(timeout=timeout, follow_redirects=False)


def _json(response: Any) -> dict[str, Any]:
    try:
        payload = response.json()
    except Exception:
        payload = None
    return payload if isinstance(payload, dict) else {}


def _oauth_error(response: Any) -> str:
    error = _json(response).get("error")
    if isinstance(error, dict):
        error = error.get("code") or error.get("type")
    return str(error or "")[:80]


def verify_id_token(id_token: str, *, client_id: str, nonce: str | None, http_client: Any) -> dict[str, Any]:
    """The ID token's claims, once its signature, issuer, audience, expiry and nonce are OpenAI's and this sign-in's."""
    import jwt

    response = http_client.get(SIWC_JWKS_URL, headers={"Accept": "application/json"})
    keys = _json(response) if 200 <= int(getattr(response, "status_code", 0) or 0) < 300 else {}
    if not isinstance(keys.get("keys"), list):
        raise SIWCError("ChatGPT's signing keys could not be read. Sign in again.", kind="identity_invalid")
    try:
        header = jwt.get_unverified_header(id_token)
        key_set = jwt.PyJWKSet.from_dict(keys)
        key = next((item for item in key_set.keys if item.key_id == header.get("kid")), None)
        if key is None:
            raise jwt.InvalidTokenError("unknown key")
        claims = jwt.decode(id_token, key=key.key, algorithms=["RS256"], audience=client_id, issuer=SIWC_ISSUER,
                            options={"require": ["iss", "aud", "sub", "exp", "iat"]}, leeway=60)
    except (jwt.PyJWTError, ValueError) as exc:
        raise SIWCError("ChatGPT's sign-in identity could not be verified. Sign in again.",
                        kind="identity_invalid") from exc
    if nonce is not None and not hmac.compare_digest(str(claims.get("nonce") or ""), nonce):
        raise SIWCError("ChatGPT's sign-in identity could not be verified. Sign in again.", kind="identity_invalid")
    if claims.get("azp") not in (None, client_id):
        raise SIWCError("ChatGPT's sign-in identity could not be verified. Sign in again.", kind="identity_invalid")
    return claims


def _token_set(payload: dict[str, Any], *, client_id: str, nonce: str | None, http_client: Any,
               previous: SIWCTokenSet | None = None) -> SIWCTokenSet:
    access_token = str(payload.get("access_token") or "")
    refresh_token = str(payload.get("refresh_token") or (previous.refresh_token if previous else ""))
    id_token = str(payload.get("id_token") or (previous.id_token if previous else ""))
    if not access_token or not refresh_token or not id_token or str(payload.get("token_type") or "").lower() != "bearer":
        raise SIWCError("ChatGPT didn't return a complete sign-in. Sign in again.", kind="exchange_failed")
    if payload.get("id_token") or previous is None:
        subject = str(verify_id_token(id_token, client_id=client_id, nonce=nonce, http_client=http_client)["sub"])
    else:
        subject = previous.subject
    if previous is not None and previous.subject and subject != previous.subject:
        raise SIWCError("The ChatGPT account changed during a renewal. Sign in again.", kind="reconnect_required")
    scope = payload.get("scope")
    if isinstance(scope, str):
        scopes = tuple(scope.split())
    elif previous is not None:
        scopes = previous.scopes
    else:
        raise SIWCError("ChatGPT didn't say what it allowed. Sign in again.", kind="exchange_failed")
    try:
        lifetime = max(0, int(payload.get("expires_in") or 3600))
    except (TypeError, ValueError):
        lifetime = 3600
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=lifetime)).isoformat()
    return SIWCTokenSet(access_token, refresh_token, id_token, expires_at, client_id, subject, scopes)


def exchange_chatgpt_siwc_authorization(authorization: SIWCAuthorization, *, http_client: Any | None = None
                                        ) -> SIWCTokenSet:
    client = http_client or _new_http_client()
    try:
        response = _post_form(client, SIWC_TOKEN_URL, {
            "grant_type": "authorization_code",
            "client_id": authorization.client_id,
            "code": authorization.authorization_code,
            "code_verifier": authorization.code_verifier,
            "redirect_uri": authorization.redirect_uri,
            "resource": SIWC_RESOURCE,
        })
        status = int(getattr(response, "status_code", 0) or 0)
        if not 200 <= status < 300:
            raise SIWCError(f"ChatGPT sign-in failed (HTTP {status}). Sign in again.",
                            kind="exchange_failed", status_code=status)
        return _token_set(_json(response), client_id=authorization.client_id, nonce=authorization.nonce,
                          http_client=client)
    finally:
        if http_client is None:
            client.close()


def save_chatgpt_siwc_oauth_tokens(token_set: SIWCTokenSet, *, expected_revision: str | None = None,
                                   validate: Any = lambda: None, command_proof: dict | None = None) -> dict[str, Any]:
    """Keep the tokens in the secret store and the issued client, scope and expiry in ``providers.json``."""
    from row_bot.providers.auth_store import replace_provider_oauth_bundle

    if not token_set.access_token or not _ISSUED_CLIENT_ID.match(token_set.client_id):
        raise ValueError("incomplete_sign_in")

    def _update(cfg: dict[str, Any]) -> None:
        entry = cfg.setdefault("providers", {}).setdefault(CHATGPT_SIWC_PROVIDER_ID, {})
        subject_hash = secret_store.fingerprint(token_set.subject)
        if entry.get("subject_hash") and entry.get("subject_hash") != subject_hash:
            entry.pop("notice_seen", None)  # Another account: its first sign-in shows the plan notice again.
        entry.update({
            "provider_id": CHATGPT_SIWC_PROVIDER_ID,
            "auth_method": AuthMethod.OAUTH_PKCE.value,
            "source": AuthMethod.OAUTH_PKCE.value,
            "configured": True,
            "health": ProviderHealth.CONNECTED.value,
            "client_id": token_set.client_id,
            "subject_hash": subject_hash,
            "fingerprint": secret_store.fingerprint(token_set.access_token),
            "expires_at": token_set.expires_at,
            "scope": " ".join(token_set.scopes),
            "plan_usage": token_set.plan_usage,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "last_error": "",
        })
        for stale in ("refused_refresh", "not_eligible", "sign_out_unconfirmed"):
            entry.pop(stale, None)

    return replace_provider_oauth_bundle(
        CHATGPT_SIWC_PROVIDER_ID,
        {"access_token": token_set.access_token, "refresh_token": token_set.refresh_token,
         "id_token": token_set.id_token, "user_id": token_set.subject},
        update_metadata=_update, expected_revision=expected_revision, validate=validate, command_proof=command_proof)


# --- using the sign-in -------------------------------------------------------------------------------------------


def _scopes(entry: dict[str, Any]) -> tuple[str, ...]:
    return tuple(str(entry.get("scope") or "").split())


def _refused(entry: dict[str, Any], refresh_token: str) -> bool:
    marked = str(entry.get("refused_refresh") or "")
    return bool(marked and refresh_token and hmac.compare_digest(marked, secret_store.fingerprint(refresh_token)))


def chatgpt_siwc_runtime_credentials(*, refresh_if_needed: bool = True, http_client: Any | None = None,
                                     _snapshot: tuple | None = None) -> SIWCTokenSet:
    from row_bot.hosting import official_chatgpt_sign_in
    from row_bot.providers.auth_store import read_provider_oauth_bundle_snapshot

    if not official_chatgpt_sign_in():
        return SIWCTokenSet(access_token="")  # Not offered on a managed host: nothing there uses it (C1).
    values, entry, _revision = _snapshot if _snapshot is not None else read_provider_oauth_bundle_snapshot(
        CHATGPT_SIWC_PROVIDER_ID)
    if entry.get("auth_method") != AuthMethod.OAUTH_PKCE.value or _refused(entry, values.get("refresh_token", "")):
        return SIWCTokenSet(access_token="")
    current = SIWCTokenSet(values.get("access_token", ""), values.get("refresh_token", ""), values.get("id_token", ""),
                           str(entry.get("expires_at") or ""), saved_client_id(entry), values.get("user_id", ""),
                           _scopes(entry))
    if refresh_if_needed and current.refresh_token and (not current.access_token or _expires_soon(current.expires_at)):
        return refresh_saved_chatgpt_siwc(current.refresh_token, http_client=http_client)
    return current


def _expires_soon(expires_at: str, *, skew_seconds: int = 120) -> bool:
    try:
        moment = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
    except ValueError:
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment <= datetime.now(timezone.utc) + timedelta(seconds=skew_seconds)


def refresh_chatgpt_siwc_token(current: SIWCTokenSet, *, http_client: Any | None = None) -> SIWCTokenSet:
    if not current.refresh_token or not _ISSUED_CLIENT_ID.match(current.client_id):
        raise SIWCError(SIGN_IN_AGAIN, kind="reconnect_required")
    client = http_client or _new_http_client()
    try:
        response = _post_form(client, SIWC_TOKEN_URL, {
            "grant_type": "refresh_token",
            "client_id": current.client_id,
            "refresh_token": current.refresh_token,
            "resource": SIWC_RESOURCE,
        })
        status = int(getattr(response, "status_code", 0) or 0)
        if not 200 <= status < 300:
            error = _oauth_error(response)
            if error in _UNUSABLE_REFRESH or status == 401:
                _mark(refused_refresh=secret_store.fingerprint(current.refresh_token), last_error=SIGN_IN_AGAIN)
                raise SIWCError(SIGN_IN_AGAIN, kind="reconnect_required", status_code=status)
            if error == "invalid_client":
                raise SIWCError("OpenAI didn't accept Row-Bot's registration. Sign in again.",
                                kind="reconnect_required", status_code=status)
            raise SIWCError(f"Renewing the official ChatGPT sign-in failed (HTTP {status}); it's tried again later.",
                            kind="transient_refresh_failure", status_code=status)
        return _token_set(_json(response), client_id=current.client_id, nonce=None, http_client=client,
                          previous=current)
    finally:
        if http_client is None:
            client.close()


def refresh_saved_chatgpt_siwc(stale_refresh_token: str, *, http_client: Any | None = None) -> SIWCTokenSet:
    """Renew and save the sign-in, one renewal at a time across threads and processes (its refresh tokens rotate).

    When the saved refresh token is no longer ``stale_refresh_token``, another caller renewed it meanwhile and that
    sign-in is returned without asking OpenAI again.
    """
    from row_bot.providers.auth_store import read_provider_oauth_bundle_snapshot, save_renewed_sign_in
    from row_bot.providers.config import ProviderConfigError, sign_in_renewal

    try:
        with sign_in_renewal(CHATGPT_SIWC_PROVIDER_ID):
            captured = read_provider_oauth_bundle_snapshot(CHATGPT_SIWC_PROVIDER_ID)
            current = chatgpt_siwc_runtime_credentials(refresh_if_needed=False, _snapshot=captured)
            if current.access_token and current.refresh_token and current.refresh_token != stale_refresh_token:
                return current
            if _refused(captured[1], captured[0].get("refresh_token", "")):
                raise SIWCError(SIGN_IN_AGAIN, kind="reconnect_required")
            refreshed = refresh_chatgpt_siwc_token(current, http_client=http_client)
            save_renewed_sign_in(CHATGPT_SIWC_PROVIDER_ID,
                                 lambda revision: save_chatgpt_siwc_oauth_tokens(refreshed, expected_revision=revision),
                                 spent=current.refresh_token, revision=captured[2])
    except ProviderConfigError as exc:
        if str(exc) != "sign_in_renewal_busy":
            raise
        raise SIWCError("The official ChatGPT sign-in is being renewed; try again in a moment.",
                        kind="transient_refresh_failure") from None
    return refreshed


def check_chatgpt_siwc_token_health(*, refresh_if_needed: bool = True, http_client: Any | None = None
                                    ) -> SIWCTokenHealth:
    from row_bot.providers.auth_store import read_provider_oauth_bundle_snapshot

    try:
        captured = read_provider_oauth_bundle_snapshot(CHATGPT_SIWC_PROVIDER_ID)
    except Exception:
        return SIWCTokenHealth("error", "Could not read the official ChatGPT sign-in.")
    values, entry, _revision = captured
    if _refused(entry, values.get("refresh_token", "")):
        return SIWCTokenHealth("expired", SIGN_IN_AGAIN)
    credentials = chatgpt_siwc_runtime_credentials(refresh_if_needed=False, _snapshot=captured)
    if not credentials.access_token and not credentials.refresh_token:
        return SIWCTokenHealth("missing", "Sign in to ChatGPT (official) in Settings › Models.", credentials)
    if not credentials.plan_usage:
        return SIWCTokenHealth("plan_usage_off", PLAN_USAGE_OFF, credentials)
    if entry.get("not_eligible"):
        return SIWCTokenHealth("not_eligible", NOT_ELIGIBLE, credentials)
    if refresh_if_needed and credentials.refresh_token and (
            not credentials.access_token or _expires_soon(credentials.expires_at)):
        try:
            return SIWCTokenHealth("refreshed", "Renewed.", refresh_saved_chatgpt_siwc(
                credentials.refresh_token, http_client=http_client))
        except SIWCError as exc:
            status = "expired" if exc.kind == "reconnect_required" else "error"
            return SIWCTokenHealth(status, str(exc), credentials if status == "error" else SIWCTokenSet(""))
    if _expires_soon(credentials.expires_at, skew_seconds=0):
        if credentials.refresh_token:
            return SIWCTokenHealth("refresh_due", "Renews when it's next used.", credentials)
        return SIWCTokenHealth("expired", SIGN_IN_AGAIN, credentials)
    return SIWCTokenHealth("valid", "Signed in.", credentials)


def chatgpt_siwc_runtime_available(*, refresh_if_needed: bool = True) -> bool:
    try:
        return check_chatgpt_siwc_token_health(refresh_if_needed=refresh_if_needed).runnable
    except Exception:
        return False


def _mark(**fields: Any) -> None:
    """Note a state on the saved sign-in (refused renewal, not eligible), keeping everything else."""
    from row_bot.providers.config import update_provider_config

    def _update(cfg: dict[str, Any]) -> None:
        entry = cfg.get("providers", {}).get(CHATGPT_SIWC_PROVIDER_ID)
        if isinstance(entry, dict) and entry.get("configured"):
            entry.update(fields)

    try:
        update_provider_config(_update)
    except Exception:
        logger.warning("Could not note the official ChatGPT sign-in's state", exc_info=True)


def mark_not_eligible() -> None:
    _mark(not_eligible=True, last_error=NOT_ELIGIBLE)


def pause_for_usage_limit(*, now: float | None = None) -> None:
    global _paused_until
    _paused_until = (time.monotonic() if now is None else now) + USAGE_LIMIT_PAUSE_S


def usage_paused(*, now: float | None = None) -> bool:
    return (time.monotonic() if now is None else now) < _paused_until


def clear_usage_pause() -> None:
    global _paused_until
    _paused_until = 0.0


def mark_notice_seen(*, expected_revision: str | None = None, validate: Any = lambda: None) -> None:
    """The one-time "You're using your ChatGPT plan" notice was read: it never shows again for this account."""
    from row_bot.providers.config import ProviderConfigError, provider_config_revision, update_provider_config

    def _update(cfg: dict[str, Any]) -> None:
        validate()
        if expected_revision is not None and provider_config_revision(cfg) != expected_revision:
            raise ProviderConfigError("revision_conflict")
        entry = cfg.get("providers", {}).get(CHATGPT_SIWC_PROVIDER_ID)
        if isinstance(entry, dict) and entry.get("configured"):
            entry["notice_seen"] = True

    update_provider_config(_update)


# --- signing out -------------------------------------------------------------------------------------------------


def revoke_chatgpt_siwc_token(refresh_token: str, client_id: str, *, http_client: Any | None = None) -> bool:
    """Ask OpenAI to end the sign-in; True only when it confirmed (HTTP 200). Network failures and 5xx are retried
    a little; anything else is not confirmed."""
    if not refresh_token or not _ISSUED_CLIENT_ID.match(client_id):
        return False
    client = http_client or _new_http_client(10.0)
    try:
        endpoint = ""
        try:
            discovery = client.get(SIWC_DISCOVERY_URL, headers={"Accept": "application/json"})
            candidate = str(_json(discovery).get("revocation_endpoint") or "")
            parsed = urlparse(candidate)
            if parsed.scheme == "https" and parsed.hostname == "auth.openai.com":
                endpoint = candidate
        except Exception:
            endpoint = ""
        if not endpoint:
            return False
        for wait in (*_REVOKE_WAITS_S, None):
            try:
                response = _post_form(client, endpoint, {
                    "token": refresh_token, "token_type_hint": "refresh_token", "client_id": client_id})
                status = int(getattr(response, "status_code", 0) or 0)
                if status == 200:
                    return True
                if status < 500:
                    return False
            except Exception:
                logger.info("Revoking the official ChatGPT sign-in didn't reach OpenAI; trying again")
            if wait is None:
                return False
            time.sleep(wait)
        return False
    finally:
        if http_client is None:
            client.close()


def disconnect_chatgpt_siwc_metadata(*, expected_revision: str | None = None, validate: Any = lambda: None,
                                     command_proof: dict | None = None, http_client: Any | None = None) -> bool:
    """Sign out: revoke the refresh token at OpenAI, then delete every token Row-Bot kept (no earlier copy to restore:
    a revoked sign-in can't come back). Keeps the issued client, which later sign-ins reuse, and notes whether OpenAI
    confirmed the revoke so Settings can say so. Returns whether it was confirmed."""
    from row_bot.providers.auth_store import forget_provider_oauth_credentials, read_provider_oauth_bundle_snapshot
    from row_bot.providers.config import (
        ProviderConfigError, load_provider_config, provider_config_revision, provider_config_transaction)

    values, entry, _revision = read_provider_oauth_bundle_snapshot(CHATGPT_SIWC_PROVIDER_ID)
    confirmed = revoke_chatgpt_siwc_token(values.get("refresh_token", ""), saved_client_id(entry),
                                          http_client=http_client)
    with provider_config_transaction():
        validate()
        cfg = load_provider_config(strict=True)
        if expected_revision is not None and provider_config_revision(cfg) != expected_revision:
            raise ProviderConfigError("revision_conflict")
        existing = cfg.get("providers", {}).get(CHATGPT_SIWC_PROVIDER_ID) or {}
        kept: dict[str, Any] = {"provider_id": CHATGPT_SIWC_PROVIDER_ID, "configured": False,
                                "health": ProviderHealth.MISSING_AUTH.value}
        if saved_client_id(existing):
            kept.update(client_id=existing["client_id"], subject_hash=existing.get("subject_hash") or "",
                        notice_seen=bool(existing.get("notice_seen")))
        if not confirmed and values.get("refresh_token"):
            kept["sign_out_unconfirmed"] = True
        if command_proof is not None:
            kept["oauth_bundle_command"] = dict(command_proof)
        forget_provider_oauth_credentials(CHATGPT_SIWC_PROVIDER_ID, entry=kept)
    clear_usage_pause()
    return confirmed


# --- models ------------------------------------------------------------------------------------------------------


def _model_info(item: dict[str, Any]) -> ModelInfo | None:
    from row_bot.providers import codex
    from row_bot.providers.reasoning import reasoning_metadata_for_catalog

    if not isinstance(item, dict) or item.get("visibility") != "list":
        return None
    slug = str(item.get("slug") or "").strip()
    if not slug or len(slug) > 200:
        return None
    info = codex._codex_model_info_from_live_item({**item, "slug": slug})
    if info is None:
        return None
    reasoning = info.reasoning if "reasoning" in info.capabilities else reasoning_metadata_for_catalog(
        CHATGPT_SIWC_PROVIDER_ID, slug, {})
    context_window = info.context_window or next(
        (known.context_window for known in codex.list_codex_model_infos_for_status() if known.model_id == slug), 0)
    return replace(info, provider_id=CHATGPT_SIWC_PROVIDER_ID, source="chatgpt_siwc_live_catalog",
                   source_confidence="live_chatgpt_siwc_catalog", reasoning=reasoning, context_window=context_window)


def fetch_chatgpt_siwc_model_infos(*, http_client: Any | None = None) -> list[ModelInfo]:
    """The models this account may use on the official route (``GET /v1/models``, ``visibility == "list"``)."""
    credentials = chatgpt_siwc_runtime_credentials(refresh_if_needed=True, http_client=http_client)
    if not credentials.access_token or not credentials.plan_usage:
        return []
    client = http_client or _new_http_client(10.0)
    try:
        response = client.get(SIWC_MODELS_URL, headers={"Authorization": f"Bearer {credentials.access_token}",
                                                        "Accept": "application/json"})
    finally:
        if http_client is None:
            client.close()
    if not 200 <= int(getattr(response, "status_code", 0) or 0) < 300:
        return []
    rows = _json(response).get("models")
    infos: list[ModelInfo] = []
    for row in rows if isinstance(rows, list) else []:
        info = _model_info(row)
        if info is not None and all(known.model_id != info.model_id for known in infos):
            infos.append(info)
    return infos


def _save_catalog_cache(infos: list[ModelInfo]) -> None:
    from row_bot.providers import codex
    from row_bot.providers.config import update_provider_config

    def _update(cfg: dict[str, Any]) -> None:
        entry = cfg.get("providers", {}).get(CHATGPT_SIWC_PROVIDER_ID)
        if isinstance(entry, dict) and entry.get("configured"):
            entry["catalog_cache"] = {"fetched_at": datetime.now(timezone.utc).isoformat(),
                                      "models": [codex._codex_model_cache_row(info) for info in infos]}

    update_provider_config(_update)


def list_chatgpt_siwc_model_infos_for_status() -> list[ModelInfo]:
    """The account's own models as last fetched; none before the first fetch (no guessed list)."""
    from row_bot.providers import codex
    from row_bot.providers.config import load_provider_config

    entry = load_provider_config().get("providers", {}).get(CHATGPT_SIWC_PROVIDER_ID, {})
    cache = entry.get("catalog_cache") if isinstance(entry, dict) and entry.get("configured") else None
    infos: list[ModelInfo] = []
    for row in (cache or {}).get("models") or []:
        info = codex._codex_model_info_from_cache_row(row) if isinstance(row, dict) else None
        if info is not None:
            infos.append(replace(info, provider_id=CHATGPT_SIWC_PROVIDER_ID))
    return infos


def list_chatgpt_siwc_model_infos(*, force_refresh: bool = False, http_client: Any | None = None) -> list[ModelInfo]:
    if force_refresh or http_client is not None:
        try:
            live = fetch_chatgpt_siwc_model_infos(http_client=http_client)
        except Exception:
            logger.warning("Could not list the official ChatGPT route's models", exc_info=False)
            live = []
        if live:
            _save_catalog_cache(live)
            return live
    return list_chatgpt_siwc_model_infos_for_status()
