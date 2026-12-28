"""Shared GitHub account/auth helpers for Row-Bot features."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from email.message import Message
from typing import Any

import row_bot.api_keys as api_keys
import row_bot.secret_store as secret_store

GITHUB_TOKEN_ENV = "GITHUB_TOKEN"
GH_TOKEN_ENV = "GH_TOKEN"
GITHUB_API_ROOT = "https://api.github.com"
USER_AGENT = "Row-Bot-GitHub/1.0"
_TOKEN_CACHE_TTL_SECONDS = 300
_STATUS_CACHE_TTL_SECONDS = 300
# One slot per kind of lookup (with or without the GitHub CLI), so a lookup that skips the CLI never
# evicts what the CLI said, which costs a ~2 s process start to learn again.
_token_cache: dict[bool, tuple[float, "GitHubToken"]] = {}
_status_cache: tuple[float, str, "GitHubAccountStatus"] | None = None
# The last verified status and the credential it was for: what Accounts and
# Monitor both show (B118). Unlike the probe cache it does not expire.
_last_verified: tuple[str, "GitHubAccountStatus"] | None = None

GITHUB_STATE_NOT_CONFIGURED = "not_configured"
logger = logging.getLogger(__name__)

GITHUB_STATE_CONFIGURED_UNCHECKED = "configured_unchecked"
GITHUB_STATE_CONNECTED = "connected"
GITHUB_STATE_ANONYMOUS = "anonymous"
GITHUB_STATE_INVALID_TOKEN = "invalid_token"
GITHUB_STATE_RATE_LIMITED = "rate_limited"
GITHUB_STATE_SECONDARY_LIMITED = "secondary_limited"
GITHUB_STATE_OFFLINE = "offline"


@dataclass(frozen=True)
class GitHubToken:
    value: str = ""
    source: str = ""
    fingerprint: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.value)


@dataclass(frozen=True)
class GitHubRateLimit:
    limit: int = 0
    remaining: int = 0
    used: int = 0
    reset_epoch: int = 0
    resource: str = ""
    retry_after_seconds: int = 0
    limited: bool = False
    secondary: bool = False

    @property
    def reset_display(self) -> str:
        if not self.reset_epoch:
            return ""
        return datetime.fromtimestamp(self.reset_epoch, tz=timezone.utc).astimezone().strftime("%H:%M")


@dataclass(frozen=True)
class GitHubAccountStatus:
    connected: bool
    source: str = ""
    user: str = ""
    gh_installed: bool = False
    gh_authenticated: bool = False
    gh_path: str = ""
    message: str = ""
    fingerprint: str = ""
    rate_limit: GitHubRateLimit | None = None
    state: str = GITHUB_STATE_CONFIGURED_UNCHECKED
    authenticated: bool = False
    anonymous_ok: bool = False
    token_valid: bool = False
    token_limited: bool = False
    anonymous_rate_limit: GitHubRateLimit | None = None
    last_checked: float = 0.0
    action_label: str = ""
    settings_message: str = ""


def no_account(status: GitHubAccountStatus) -> bool:
    """Nobody signed in to GitHub: the check found no credential, only whether public GitHub answers."""
    if status.state in {GITHUB_STATE_NOT_CONFIGURED, GITHUB_STATE_ANONYMOUS}:
        return True
    return not getattr(status, "source", "") and status.state in {
        GITHUB_STATE_RATE_LIMITED, GITHUB_STATE_SECONDARY_LIMITED, GITHUB_STATE_OFFLINE}


def resolve_github_token(*, include_cli: bool = True, use_cache: bool = True) -> GitHubToken:
    """Return the best available GitHub token without logging or exposing it. In a sandbox: one saved in it, else the
    one the person lends it, never the GitHub CLI's on this computer."""
    now = time.time()
    if use_cache:
        cached = _token_cache.get(include_cli)
        if cached is not None and now - cached[0] < _TOKEN_CACHE_TTL_SECONDS:
            return cached[1]
        other = _token_cache.get(False)
        if include_cli and other is not None and now - other[0] < _TOKEN_CACHE_TTL_SECONDS and other[1].configured:
            return other[1]  # A saved token comes before the CLI's anyway.

    from row_bot import github_sign_in, sandbox_places, sandboxes

    inside = sandboxes.is_sandbox()
    env_value = os.environ.get(GITHUB_TOKEN_ENV) or os.environ.get(GH_TOKEN_ENV) or ""
    if env_value and env_value != sandbox_places.NOT_LENT:
        token = GitHubToken(env_value, "environment", secret_store.fingerprint(env_value))
    elif signed_in := github_sign_in.saved_token():  # Sign in with GitHub (GH1): the person's latest choice.
        token = GitHubToken(signed_in, "github_sign_in", secret_store.fingerprint(signed_in))
    elif saved := api_keys.get_key(GITHUB_TOKEN_ENV):
        token = GitHubToken(saved, "keyring", secret_store.fingerprint(saved))
    elif inside:  # Asked for again each time: the person may lend it, or take it back, while it runs.
        lent = sandbox_places.lent_github()
        return GitHubToken(lent, "lent", secret_store.fingerprint(lent)) if lent else GitHubToken()
    elif include_cli and (gh_token := _github_cli_token()):
        token = GitHubToken(gh_token, "github_cli", secret_store.fingerprint(gh_token))
    else:
        token = GitHubToken()
    _token_cache[include_cli] = (now, token)
    return token


def github_api_headers(*, user_agent: str = USER_AGENT, include_cli: bool = True) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": user_agent,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = resolve_github_token(include_cli=include_cli)
    if token.value:
        headers["Authorization"] = f"Bearer {token.value}"
    return headers


def github_public_api_headers(*, user_agent: str = USER_AGENT, include_cli: bool = True) -> dict[str, str]:
    """Return headers for public GitHub reads, omitting unusable auth.

    A revoked or exhausted token can make public GitHub endpoints fail even when
    anonymous access still has quota. Public callers such as Skills Hub should
    therefore include Authorization only after the token has been verified.
    """
    headers = _base_headers(user_agent)
    if not include_cli:
        return headers
    status = get_verified_github_account_status(use_cache=True)
    if status.connected:
        token = resolve_github_token(include_cli=True)
        if token.value:
            headers["Authorization"] = f"Bearer {token.value}"
    return headers


def _legacy_discovery_status() -> GitHubAccountStatus:
    """Return discovery status, or verified API status when requested.

    Discovery alone must not be presented as connected. A token or CLI account
    can exist while the API token is revoked, expired, or currently exhausted.
    """
    token = resolve_github_token(include_cli=False)
    gh_status = _github_cli_status()
    cli_token = resolve_github_token(include_cli=True) if not token.configured else token
    source = token.source or (cli_token.source if cli_token.configured else "")
    fingerprint = token.fingerprint or cli_token.fingerprint
    if not source:
        state = GITHUB_STATE_NOT_CONFIGURED
        message = "Not connected. Use GitHub CLI login or save a token."
        action = "Connect GitHub"
    else:
        state = GITHUB_STATE_CONFIGURED_UNCHECKED
        message = f"GitHub credential discovered via {source.replace('_', ' ')}. Check GitHub to verify access."
        action = "Check GitHub"
    return GitHubAccountStatus(
        connected=False,
        source=source,
        user=gh_status.user,
        gh_installed=gh_status.installed,
        gh_authenticated=gh_status.authenticated,
        gh_path=gh_status.path,
        message=message,
        fingerprint=fingerprint,
        state=state,
        action_label=action,
        settings_message=message,
    )


def get_verified_github_account_status(*, use_cache: bool = True, timeout: int = 10) -> GitHubAccountStatus:
    """Return GitHub API status after verifying the selected credential."""
    global _status_cache, _last_verified
    token = resolve_github_token(include_cli=True, use_cache=use_cache)
    gh_status = _github_cli_status()
    cache_key = _token_key(token)
    now = time.time()
    if (
        use_cache
        and _status_cache is not None
        and _status_cache[1] == cache_key
        and now - _status_cache[0] < _STATUS_CACHE_TTL_SECONDS
    ):
        return _status_cache[2]

    if token.value:
        status = check_github_token_access(token, timeout=timeout)
        status = _merge_cli_status(status, gh_status)
        if not status.connected:
            anonymous = check_github_anonymous_access(timeout=timeout)
            status = _with_anonymous_fallback(status, anonymous)
    else:
        anonymous = check_github_anonymous_access(timeout=timeout)
        status = _merge_cli_status(anonymous, gh_status)
    _status_cache = (now, cache_key, status)
    if _last_verified is None or _last_verified[1].state != status.state:
        from row_bot.integrations import builtin
        builtin.changed()  # Apps shows the GitHub account as this check found it.
    _last_verified = (cache_key, status)
    return status


def _token_key(token: GitHubToken) -> str:
    return f"{token.source}:{token.fingerprint}:{bool(token.value)}"


def shared_github_status() -> GitHubAccountStatus:
    """One GitHub status for Settings › Apps, Apps and Monitor (B118).

    The last verified result (Monitor's check, the start-up check or an
    explicit Check) while it is for the credential in use now; otherwise what
    Row-Bot holds itself (environment or keychain) as not yet checked. Never
    contacts GitHub or starts the GitHub CLI: a CLI sign-in is known only from
    the last check that asked it, and an installed CLI not yet checked reads as
    "Check GitHub". Captures stay passive.
    """
    from row_bot.docs_capture import is_docs_capture

    if is_docs_capture():
        return get_passive_github_account_status()
    token = resolve_github_token(include_cli=False, use_cache=True)
    remembered = _last_verified
    if remembered is not None and (remembered[0] == _token_key(token)
                                   or (not token.configured and remembered[1].source == "github_cli")):
        return remembered[1]
    if not token.configured and _github_cli_installed():
        from row_bot.hosting import on_server
        message = f"The GitHub CLI is {on_server()}. Check GitHub to see whether Row-Bot can use its sign-in."
        return GitHubAccountStatus(
            connected=False,
            source="github_cli",
            gh_installed=True,
            message=message,
            state=GITHUB_STATE_CONFIGURED_UNCHECKED,
            action_label="Check GitHub",
            settings_message=message,
        )
    if token.configured:
        found = ("Signed in with GitHub" if token.source == "github_sign_in"
                 else "Lent by your own Row-Bot" if token.source == "lent"
                 else f"GitHub credential found via {token.source.replace('_', ' ')}")
        message = f"{found}. Check GitHub to verify access."
        return GitHubAccountStatus(
            connected=False,
            source=token.source,
            message=message,
            fingerprint=token.fingerprint,
            state=GITHUB_STATE_CONFIGURED_UNCHECKED,
            action_label="Check GitHub",
            settings_message=message,
        )
    from row_bot import sandbox_places, sandboxes

    message = (sandbox_places.HOW_TO_LEND if sandboxes.is_sandbox()
               else "Not connected. Use GitHub CLI login or save a token.")
    return GitHubAccountStatus(
        connected=False,
        message=message,
        state=GITHUB_STATE_NOT_CONFIGURED,
        action_label="Connect GitHub",
        settings_message=message,
    )


def remember_sign_in(login: str) -> None:
    """GitHub has just issued the signed-in token and said who it belongs to (Sign in with GitHub): Settings and
    Apps show it connected, as a check would, without asking GitHub again."""
    global _last_verified
    clear_github_caches()
    token = resolve_github_token(include_cli=False, use_cache=False)
    if token.source != "github_sign_in":
        return  # A token from the environment still comes first; its own check says how it is.
    message = "GitHub API access OK."
    _last_verified = (_token_key(token), GitHubAccountStatus(
        connected=True, source=token.source, user=login, message=message, fingerprint=token.fingerprint,
        state=GITHUB_STATE_CONNECTED, authenticated=True, token_valid=True, last_checked=time.time(),
        action_label="Connected", settings_message=message))
    from row_bot.integrations import builtin
    builtin.changed()


def get_passive_github_account_status() -> GitHubAccountStatus:
    """Describe saved GitHub configuration without CLI or network probes."""
    token = resolve_github_token(include_cli=False, use_cache=True)
    if token.configured:
        message = "GitHub credential is configured; live verification is suppressed during capture."
        return GitHubAccountStatus(
            connected=False,
            source=token.source,
            message=message,
            fingerprint=token.fingerprint,
            state=GITHUB_STATE_CONFIGURED_UNCHECKED,
            action_label="Check GitHub",
            settings_message=message,
        )
    message = "No saved GitHub token is configured; live checks are suppressed during capture."
    return GitHubAccountStatus(
        connected=False,
        message=message,
        state=GITHUB_STATE_NOT_CONFIGURED,
        action_label="Connect GitHub",
        settings_message=message,
    )


def _no_answer(exc: BaseException) -> str:
    """Why GitHub couldn't be checked, in plain words; the error itself goes to the log."""
    logger.info("GitHub couldn't be checked: %s", exc)
    if isinstance(exc, urllib.error.HTTPError):
        return f"GitHub isn't answering right now (HTTP {exc.code}). Try again in a few minutes."
    return "Row-Bot couldn't reach GitHub. Check your internet connection, then try again."


def check_github_token_access(token: GitHubToken | str, source: str = "", timeout: int = 10) -> GitHubAccountStatus:
    """Verify an explicit GitHub token against the public API."""
    token_obj = token if isinstance(token, GitHubToken) else GitHubToken(str(token or ""), source, secret_store.fingerprint(str(token or "")))
    source = source or token_obj.source or "token"
    headers = _base_headers(USER_AGENT)
    if token_obj.value:
        headers["Authorization"] = f"Bearer {token_obj.value}"
    now = time.time()
    try:
        payload, rate = _fetch_github_json(f"{GITHUB_API_ROOT}/rate_limit", headers=headers, timeout=timeout)
        if _rate_exhausted(rate):
            return GitHubAccountStatus(
                connected=False,
                source=source,
                message=rate_limit_message(rate),
                fingerprint=token_obj.fingerprint,
                rate_limit=rate,
                state=GITHUB_STATE_SECONDARY_LIMITED if rate.secondary else GITHUB_STATE_RATE_LIMITED,
                authenticated=True,
                token_valid=True,
                token_limited=True,
                last_checked=now,
                action_label="Use anonymous or wait",
                settings_message=rate_limit_message(rate),
            )
        user = _user_from_rate_limit_payload_bytes(payload)
        if not user:
            user = _fetch_authenticated_user(headers, timeout=timeout)
        message = "GitHub API access OK."
        return GitHubAccountStatus(
            connected=True,
            source=source,
            user=user,
            message=message,
            fingerprint=token_obj.fingerprint,
            rate_limit=rate,
            state=GITHUB_STATE_CONNECTED,
            authenticated=True,
            token_valid=True,
            last_checked=now,
            action_label="Connected",
            settings_message=message,
        )
    except urllib.error.HTTPError as exc:
        body = _safe_error_body(exc)
        rate = rate_limit_from_headers(exc.headers, status_code=exc.code, body=body)
        if exc.code == 401:
            message = "GitHub token is invalid or expired. Sign in again to GitHub."
            state = GITHUB_STATE_INVALID_TOKEN
            action = "Sign in again to GitHub"
            token_valid = False
            token_limited = False
        elif rate.limited:
            message = rate_limit_message(rate)
            state = GITHUB_STATE_SECONDARY_LIMITED if rate.secondary else GITHUB_STATE_RATE_LIMITED
            action = "Use anonymous or wait"
            token_valid = True
            token_limited = True
        else:
            message = _no_answer(exc)
            state = GITHUB_STATE_OFFLINE
            action = "Check GitHub"
            token_valid = False
            token_limited = False
        return GitHubAccountStatus(
            connected=False,
            source=source,
            message=message,
            fingerprint=token_obj.fingerprint,
            rate_limit=rate,
            state=state,
            authenticated=token_valid,
            token_valid=token_valid,
            token_limited=token_limited,
            last_checked=now,
            action_label=action,
            settings_message=message,
        )
    except Exception as exc:
        message = _no_answer(exc)
        return GitHubAccountStatus(
            connected=False,
            source=source,
            message=message,
            fingerprint=token_obj.fingerprint,
            state=GITHUB_STATE_OFFLINE,
            last_checked=now,
            action_label="Check GitHub",
            settings_message=message,
        )


def check_github_anonymous_access(timeout: int = 10) -> GitHubAccountStatus:
    """Check anonymous public GitHub API availability."""
    now = time.time()
    headers = _base_headers(USER_AGENT)
    try:
        payload, rate = _fetch_github_json(f"{GITHUB_API_ROOT}/rate_limit", headers=headers, timeout=timeout)
        if _rate_exhausted(rate):
            message = rate_limit_message(rate) or "Anonymous GitHub API limit reached."
            return GitHubAccountStatus(
                connected=False,
                message=message,
                rate_limit=rate,
                state=GITHUB_STATE_RATE_LIMITED,
                anonymous_ok=False,
                anonymous_rate_limit=rate,
                last_checked=now,
                action_label="Connect GitHub",
                settings_message=message,
            )
        message = "Using anonymous GitHub public access."
        return GitHubAccountStatus(
            connected=False,
            message=message,
            rate_limit=rate,
            state=GITHUB_STATE_ANONYMOUS,
            anonymous_ok=True,
            anonymous_rate_limit=rate,
            last_checked=now,
            action_label="Connect GitHub",
            settings_message=message,
        )
    except urllib.error.HTTPError as exc:
        body = _safe_error_body(exc)
        rate = rate_limit_from_headers(exc.headers, status_code=exc.code, body=body)
        state = GITHUB_STATE_SECONDARY_LIMITED if rate.secondary else GITHUB_STATE_RATE_LIMITED if rate.limited else GITHUB_STATE_OFFLINE
        message = rate_limit_message(rate) if rate.limited else _no_answer(exc)
        return GitHubAccountStatus(
            connected=False,
            message=message,
            rate_limit=rate,
            state=state,
            anonymous_ok=False,
            anonymous_rate_limit=rate,
            last_checked=now,
            action_label="Connect GitHub",
            settings_message=message,
        )
    except Exception as exc:
        message = _no_answer(exc)
        return GitHubAccountStatus(
            connected=False,
            message=message,
            state=GITHUB_STATE_OFFLINE,
            anonymous_ok=False,
            last_checked=now,
            action_label="Check GitHub",
            settings_message=message,
        )


def get_github_account_status(*, check_rate_limit: bool = False) -> GitHubAccountStatus:
    return get_verified_github_account_status(use_cache=True) if check_rate_limit else _legacy_discovery_status()


def check_github_access(timeout: int = 10) -> GitHubAccountStatus:
    clear_github_status_cache()
    return get_verified_github_account_status(use_cache=False, timeout=timeout)


def rate_limit_from_headers(
    headers: Message | dict[str, str] | None,
    *,
    status_code: int = 0,
    body: str = "",
) -> GitHubRateLimit:
    header_get = headers.get if headers is not None else lambda _key, _default=None: _default
    remaining = _int_header(header_get("x-ratelimit-remaining"))
    retry_after = _int_header(header_get("retry-after"))
    body_lower = (body or "").lower()
    secondary = "secondary rate limit" in body_lower or "abuse" in body_lower
    limited = status_code in {403, 429} and (
        remaining == 0
        or retry_after > 0
        or "rate limit" in body_lower
        or secondary
    )
    return GitHubRateLimit(
        limit=_int_header(header_get("x-ratelimit-limit")),
        remaining=remaining,
        used=_int_header(header_get("x-ratelimit-used")),
        reset_epoch=_int_header(header_get("x-ratelimit-reset")),
        resource=str(header_get("x-ratelimit-resource") or ""),
        retry_after_seconds=retry_after,
        limited=limited,
        secondary=secondary,
    )


def rate_limit_from_exception(exc: BaseException) -> GitHubRateLimit | None:
    import httpx
    if isinstance(exc, httpx.HTTPStatusError):
        rate = rate_limit_from_headers(exc.response.headers, status_code=exc.response.status_code)
        return rate if rate.limited else None
    if isinstance(exc, urllib.error.HTTPError):
        body = _safe_error_body(exc)
        rate = rate_limit_from_headers(exc.headers, status_code=exc.code, body=body)
        return rate if rate.limited else None
    return None


def rate_limit_message(rate: GitHubRateLimit | None) -> str:
    if rate is None:
        return ""
    exhausted = bool(rate.limit and rate.remaining <= 0)
    if not rate.limited and not exhausted:
        return ""
    if rate.secondary:
        wait = f" Retry after {rate.retry_after_seconds}s." if rate.retry_after_seconds else ""
        return "GitHub secondary rate limit reached." + wait
    reset = f" Resets at {rate.reset_display}." if rate.reset_display else ""
    return "GitHub rate limit reached. Connect GitHub in Settings › Apps for a higher limit." + reset


def _base_headers(user_agent: str = USER_AGENT) -> dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "User-Agent": user_agent,
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _fetch_github_json(url: str, *, headers: dict[str, str], timeout: int) -> tuple[bytes, GitHubRateLimit]:
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - explicit GitHub API probe
        body = response.read(20_000)
        status_code = int(getattr(response, "status", 200) or 200)
        return body, rate_limit_from_headers(response.headers, status_code=status_code)


def _rate_exhausted(rate: GitHubRateLimit | None) -> bool:
    if rate is None:
        return False
    if rate.limited or rate.secondary:
        return True
    return bool(rate.limit and rate.remaining <= 0)


def _user_from_rate_limit_payload_bytes(body: bytes) -> str:
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except Exception:
        return ""
    if isinstance(data, dict):
        login = data.get("login")
        if login:
            return str(login)
    return ""


def _fetch_authenticated_user(headers: dict[str, str], *, timeout: int) -> str:
    if "Authorization" not in headers:
        return ""
    try:
        body, _rate = _fetch_github_json(f"{GITHUB_API_ROOT}/user", headers=headers, timeout=timeout)
    except Exception:
        return ""
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("login") or "")


def _merge_cli_status(status: GitHubAccountStatus, gh_status: Any) -> GitHubAccountStatus:
    user = status.user or getattr(gh_status, "user", "")
    return replace(
        status,
        user=user,
        gh_installed=bool(getattr(gh_status, "installed", False)),
        gh_authenticated=bool(getattr(gh_status, "authenticated", False)),
        gh_path=str(getattr(gh_status, "path", "") or ""),
    )


def _with_anonymous_fallback(
    token_status: GitHubAccountStatus,
    anonymous_status: GitHubAccountStatus,
) -> GitHubAccountStatus:
    message = token_status.message
    settings_message = token_status.settings_message or token_status.message
    if anonymous_status.anonymous_ok:
        fallback = " Public GitHub reads will use anonymous access until auth is repaired."
        message = (message + fallback).strip()
        settings_message = (settings_message + fallback).strip()
    return replace(
        token_status,
        anonymous_ok=anonymous_status.anonymous_ok,
        anonymous_rate_limit=anonymous_status.anonymous_rate_limit or anonymous_status.rate_limit,
        message=message,
        settings_message=settings_message,
    )


def _github_cli_status():
    try:
        from row_bot import sandboxes
        from row_bot.developer.github import GhStatus, get_gh_status

        if sandboxes.is_sandbox():  # Its sign-in is the person's, not the sandbox's.
            return GhStatus(False, False, message="")
        return get_gh_status(timeout=4)
    except Exception:
        try:
            from row_bot.developer.github import GhStatus

            return GhStatus(False, False, message="Unable to check GitHub CLI.")
        except Exception:
            @dataclass(frozen=True)
            class _FallbackGhStatus:
                installed: bool = False
                authenticated: bool = False
                version: str = ""
                user: str = ""
                message: str = "Unable to check GitHub CLI."
                path: str = ""

            return _FallbackGhStatus()


def _github_cli_installed() -> bool:
    """Whether the GitHub CLI, and so its sign-in, is here to use: a path lookup, never a process. Never in a sandbox."""
    from row_bot import sandboxes

    if sandboxes.is_sandbox():
        return False
    try:
        from row_bot.developer.executables import resolve_github_cli

        return bool(resolve_github_cli())
    except Exception:
        return False


def _github_cli_token(timeout: int = 6) -> str:
    # Like the keychain, the GitHub CLI's own sign-in is real user state that test mode never reads.
    if str(os.environ.get("ROW_BOT_TEST_MODE") or "").strip().lower() in {"1", "true", "yes", "on"}:
        return ""
    try:
        from row_bot.developer.executables import resolve_github_cli

        gh_path = resolve_github_cli()
        if not gh_path:
            return ""
        proc = subprocess.run(
            [gh_path, "auth", "token"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except Exception:
        return ""
    if proc.returncode != 0:
        return ""
    return (proc.stdout or "").strip()


def _user_from_rate_limit_payload(body: bytes) -> str:
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except Exception:
        return ""
    resources = data.get("resources") if isinstance(data, dict) else None
    core = resources.get("core") if isinstance(resources, dict) else None
    return str(core.get("resource") or "") if isinstance(core, dict) else ""


def _safe_error_body(exc: urllib.error.HTTPError) -> str:
    try:
        return exc.read(20_000).decode("utf-8", errors="replace")
    except Exception:
        return ""


def _int_header(value: object) -> int:
    try:
        return int(str(value or "0"))
    except Exception:
        return 0


def clear_github_token_cache() -> None:
    _token_cache.clear()


def clear_github_status_cache() -> None:
    global _status_cache, _last_verified
    _status_cache = None
    _last_verified = None


def clear_github_caches() -> None:
    clear_github_token_cache()
    clear_github_status_cache()


def _clear_token_cache_for_tests() -> None:
    clear_github_caches()
