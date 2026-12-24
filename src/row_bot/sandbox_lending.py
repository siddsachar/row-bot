"""The person's ChatGPT or Grok sign-in, as this Row-Bot may lend it to a sandbox (SB4).

Whether there is one to lend is read from the provider settings alone; the sign-in itself is opened only when a
running sandbox borrows it. One that ended is normal: it's said once, in a line that names the provider and never
the account, and isn't tried again until the person signs in again. A fault (secret storage that can't be read,
for example) is logged with its details, once for each cause.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Literal

logger = logging.getLogger(__name__)

# The sign-ins that are lent, never copied, and the kind of sign-in each one is.
LENT = ("codex", "xai_oauth")
_AUTH_METHOD = {"codex": "oauth_device", "xai_oauth": "oauth_pkce"}
_ENDED = "ended"  # Signing in again is the only way on.
_LATER = "later"  # Offline, or the provider is having trouble: the next ask tries again.
_FAULT = "fault"
# How long a sandbox's row says a sign-in couldn't be read "just now".
_JUST_NOW_SECONDS = 5 * 60.0


@dataclass
class _Trouble:
    """Why a sign-in couldn't be lent last time, which sign-in that was, and what the log already says of it."""

    sign_in: str
    kind: str
    at: float = 0.0
    said: set[str] = field(default_factory=set)


_LOCK = threading.Lock()
_TROUBLE: dict[str, _Trouble] = {}


def _settings(provider_id: str) -> dict[str, Any]:
    from row_bot.providers.config import load_provider_config

    entry = (load_provider_config().get("providers") or {}).get(provider_id)
    return entry if isinstance(entry, dict) else {}


def _which(entry: dict[str, Any]) -> str:
    """Tells one sign-in from the next, from its settings: a renewal or a new sign-in changes it."""
    return json.dumps([entry.get(name) for name in ("configured", "auth_method", "fingerprint", "oauth_bundle_ref")],
                      sort_keys=True, default=str)


def _signed_in(provider_id: str, entry: dict[str, Any]) -> bool:
    return bool(entry.get("configured")) and entry.get("auth_method") == _AUTH_METHOD[provider_id] \
        and not entry.get("refused_refresh")


def _trouble(provider_id: str, entry: dict[str, Any]) -> _Trouble | None:
    """What went wrong lending the sign-in it has now; none for one the person has replaced since."""
    with _LOCK:
        trouble = _TROUBLE.get(provider_id)
    return trouble if trouble is not None and trouble.sign_in == _which(entry) else None


def can_lend(provider_id: str) -> bool:
    """Whether the person is signed in to it and that sign-in hasn't ended. One that couldn't be read or renewed is
    still theirs to lend: the next ask tries again. Opens no secret."""
    entry = _settings(provider_id)
    trouble = _trouble(provider_id, entry)
    return _signed_in(provider_id, entry) and not (trouble is not None and trouble.kind == _ENDED)


def why_not(provider_id: str) -> Literal["", "ended", "unread"]:
    """What a sandbox it was lent to says of it: it "ended", so the person signs in again, or it was "unread" just
    now, when secret storage couldn't be read; "" when there's nothing to say. Opens no secret."""
    if not can_lend(provider_id):
        return "ended"
    trouble = _trouble(provider_id, _settings(provider_id))
    recent = trouble is not None and trouble.kind == _FAULT and time.monotonic() - trouble.at < _JUST_NOW_SECONDS
    return "unread" if recent else ""


def _kind(error: Exception) -> str:
    import httpx

    from row_bot.providers.codex import CodexRenewalError
    from row_bot.providers.config import ProviderConfigError
    from row_bot.providers.xai_oauth import XAIOAuthError

    if isinstance(error, CodexRenewalError):
        return _ENDED if error.ended else _LATER
    if isinstance(error, XAIOAuthError):
        return {"reconnect_required": _ENDED, "missing_refresh_token": _ENDED, "entitlement_denied": _ENDED,
                "transient_refresh_failure": _LATER}.get(error.kind, _FAULT)
    if isinstance(error, httpx.HTTPError) or isinstance(error, ProviderConfigError) and str(error) == "revision_conflict":
        return _LATER  # Offline, or signed in again just now.
    return _FAULT


def _note(provider_id: str, kind: str, error: Exception | None = None) -> None:
    from row_bot.providers.selection import provider_display_label

    sign_in, cause = _which(_settings(provider_id)), f"{type(error).__name__}: {error}" if kind == _FAULT else kind
    with _LOCK:
        trouble = _TROUBLE.get(provider_id)
        if trouble is None or trouble.sign_in != sign_in:
            trouble = _TROUBLE[provider_id] = _Trouble(sign_in, kind)
        trouble.kind, trouble.at = kind, time.monotonic()
        if cause in trouble.said:
            return
        trouble.said.add(cause)
    name = provider_display_label(provider_id)
    if kind == _FAULT:
        logger.warning("The saved %s sign-in couldn't be read to lend it to a sandbox", name, exc_info=error)
    elif kind == _ENDED:
        logger.info("The %s sign-in has ended, so a sandbox can't use it until the person signs in again", name)
    else:
        logger.info("The %s sign-in couldn't be renewed just now, so a sandbox can't use it yet", name)


def current(provider_id: str) -> dict[str, Any] | None:
    """The sign-in as a sandbox may have it now: the access token and who it's for, and when it ends, never the
    refresh or ID token. It's renewed first when it's about to end; only this Row-Bot does. None when it can't be
    used now, or has ended and is still the same sign-in."""
    entry = _settings(provider_id)
    trouble = _trouble(provider_id, entry)
    if trouble is not None and trouble.kind == _ENDED:
        return None
    if not _signed_in(provider_id, entry):
        _note(provider_id, _ENDED)
        return None
    try:
        if provider_id == "codex":
            from row_bot.providers import codex as provider

            found: Any = provider.codex_runtime_credentials(refresh_if_needed=True)
            values = {"access_token": found.access_token, "account": found.account_id}
            metadata: dict[str, Any] = {"expires_at": found.expires_at, "plan_type": found.plan_type}
        else:
            from row_bot.providers import xai_oauth as provider

            found = provider.xai_oauth_runtime_credentials(refresh_if_needed=True)
            values = {"access_token": found.access_token, "user_id": found.user_id, "account": found.account_id}
            metadata = {"expires_at": found.expires_at, "scopes": list(found.scopes)}
        over = provider._expires_soon(found.expires_at, skew_seconds=0)  # Past its end, with nothing to renew it.
    except Exception as error:
        _note(provider_id, _kind(error), error)
        return None
    if not found.access_token or over:
        _note(provider_id, _ENDED)
        return None
    with _LOCK:
        _TROUBLE.pop(provider_id, None)
    return {"values": values, "metadata": metadata}
